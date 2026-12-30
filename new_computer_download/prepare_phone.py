"""在项目缓存中准备已验证的 macOS arm64 scrcpy 包；安装不打开设备。"""

import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
LOCK = json.loads((ROOT / "phone.lock.json").read_text(encoding="utf-8"))
BUNDLE = LOCK["bundle"]
URL = LOCK["url"]
ARCHIVE_SHA = LOCK["sha256"]
FILES = LOCK["files"]
DEST = ROOT / ".cache/phone" / BUNDLE


def prepare_reverse(mirror, *, dry_run=False):
    """只复用锁定的 Playwright 和浏览器，不构建桌面操作组件、不申请权限或打开外部网页。"""
    if dry_run:
        print("依据 actions.lock.json 与 requirements-actions.txt 安装独立 Playwright 和 Chrome 或 Chromium。")
        return
    if __package__:
        from .prepare_actions import install_python
    else:
        from prepare_actions import install_python
    install_python(mirror)
    directory = ROOT / ".cache/actions"
    versions = json.loads((ROOT / "actions.lock.json").read_text(encoding="utf-8"))["packages"]
    expected = {item["name"]: item["version"] for item in versions}
    probe = subprocess.run([directory / "venv/bin/python", "-I", "-B", "-c",
                            "import json,sys,playwright.async_api; from importlib.metadata import version; "
                            "print(json.dumps({key: version(key) for key in sys.argv[1:]}))", *expected],
                           check=True, capture_output=True, timeout=20)
    if json.loads(probe.stdout) != expected:
        raise ValueError("浏览器依赖版本与 actions.lock.json 不符")
    print("手机查图浏览器依赖已就绪，未打开用户浏览器或联网查图")


def prepare_voice(*, dry_run=False):
    """从已配置的本地后端生成固定词表，只有云端配置时不拉起任何本地模型。"""
    if dry_run:
        print("已有本地后端配置时，校验或预制手机复刻原声，仅读当前参考音和固定短句。")
        return
    python = ROOT / ".cache/m0/venv/bin/python"
    subprocess.run([python, Path(__file__).with_name("prepare_phone_voice.py"), "--if-configured"],
                   cwd=ROOT, check=True)


def prepare_labels():
    """编译锁定的本机 Vision 源码快照，校验合成图片、各类字段和线路图输入。"""
    sys.path.insert(0, str(ROOT))
    try:
        from src.omni.phone_labels import asset_dir, reader_digest, reader_sources
    finally:
        sys.path.pop(0)
    sources = reader_sources()
    if reader_digest(sources) != LOCK["label_reader_sha256"]:
        raise ValueError("手机标识识别器源码哈希不符")
    target = asset_dir(sources=sources)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as work:
        binary = Path(work) / "read-labels"
        files = []
        for name, content in sources:
            module = Path(work) / name
            module.write_bytes(content)
            files.append(module)
        subprocess.run(["/usr/bin/xcrun", "--sdk", "macosx", "swiftc", "-swift-version", "5",
                        "-target", "arm64-apple-macosx14.0",
                        "-module-cache-path", target.parent / "modules", *files, "-o", binary],
                       check=True, timeout=120)
        probe = subprocess.run([binary], input=b"", capture_output=True, timeout=8)
        if probe.returncode != 2 or probe.stdout:
            raise ValueError("手机标识识别器自检失败")
        try:
            positive = subprocess.run([binary, "--self-test"], stdin=subprocess.DEVNULL,
                                      capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            raise ValueError("Vision 合成图识别超时，请检查 macOS 图像服务后重试手机安装") from None
        if positive.returncode or not positive.stdout:
            raise ValueError(f"Vision 合成图或字段自检失败，识别器退出码 {positive.returncode}")
        target.mkdir(exist_ok=True, mode=0o700)
        binary.replace(target / binary.name)
    print("手机标识识别器已准备")


def verify(folder):
    """离线核对客户端、ADB 和手机端服务，并检查可执行程序版本。"""
    for name, digest in FILES.items():
        if hashlib.sha256((folder / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"手机桥接组件哈希不符：{name}")
    subprocess.run([folder / "scrcpy", "--version"], check=True)
    subprocess.run([folder / "adb", "version"], check=True)


def install(dry_run=False):
    """校验官方或离线归档，在同一文件系统内一次性发布完整安装。"""
    if dry_run:
        print(f"手机桥接 5.0.1（macOS arm64）→ {DEST}；SHA256 {ARCHIVE_SHA}")
        print("swiftc 在本机构建 Vision 识别器，用合成图和固定字段自检型号、尺寸、营业时段、取件时间、编号状态、图表、面板和线路图。")
        return
    if (platform.system(), platform.machine()) != ("Darwin", "arm64"):
        raise SystemExit("手机桥接当前支持 macOS Apple Silicon")
    if DEST.exists():
        verify(DEST)
        prepare_labels()
        return
    DEST.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DEST.parent) as work:
        archive = Path(work) / "bundle.tar.gz"
        offline = os.environ.get("JAC_SCRCPY_ARCHIVE")
        if offline:
            shutil.copyfile(offline, archive)
        else:
            with urlopen(URL, timeout=90) as response, archive.open("wb") as output:
                shutil.copyfileobj(response, output)
        if hashlib.sha256(archive.read_bytes()).hexdigest() != ARCHIVE_SHA:
            raise ValueError("scrcpy 归档 SHA256 不符")
        stage = Path(work) / BUNDLE
        stage.mkdir()
        with tarfile.open(archive) as package:
            for name in (*FILES, "LICENSE"):
                target = stage / name
                with package.extractfile(f"{BUNDLE}/{name}") as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)
                target.chmod(0o755 if name in {"scrcpy", "adb"} else 0o644)
        verify(stage)
        try:
            stage.rename(DEST)
        except OSError:
            if not DEST.is_dir():
                raise
            verify(DEST)
    prepare_labels()
