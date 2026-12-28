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


def prepare_labels():
    """构建 Vision 小工具，核对合成型号、品类分类、图像比对和固定尺寸解码。"""
    sys.path.insert(0, str(ROOT))
    try:
        from src.omni.phone_labels import SOURCE, CUE, NO_FRAME_CUE, SEARCH_CUE, asset_dir
        from src.omni.phone_interrupt import RESUME_CUES
    finally:
        sys.path.pop(0)
    if hashlib.sha256(SOURCE.read_bytes()).hexdigest() != LOCK["label_reader_sha256"]:
        raise ValueError("手机标识识别器源码哈希不符")
    target = asset_dir()
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as work:
        binary = Path(work) / "read-labels"
        cues = {Path(work) / "cue.caf": CUE, Path(work) / "no-frame.caf": NO_FRAME_CUE,
                Path(work) / "search.caf": SEARCH_CUE}
        cues.update({Path(work) / f"resume-{topic}.caf": text for topic, text in RESUME_CUES.items()})
        subprocess.run(["/usr/bin/xcrun", "--sdk", "macosx", "swiftc", "-swift-version", "5",
                        "-target", "arm64-apple-macosx14.0",
                        "-module-cache-path", target.parent / "modules", SOURCE, "-o", binary],
                       check=True, timeout=120)
        probe = subprocess.run([binary], input=b"", capture_output=True, timeout=8)
        if probe.returncode != 2 or probe.stdout:
            raise ValueError("手机标识识别器自检失败")
        try:
            positive = subprocess.run([binary, "--self-test"], stdin=subprocess.DEVNULL,
                                      capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            raise ValueError("Vision 合成型号识别超时，请检查 macOS 图像服务后重试手机安装") from None
        if positive.returncode or not positive.stdout:
            raise ValueError(f"Vision 未读对内置测试型号，识别器退出码 {positive.returncode}")
        for cue, phrase in cues.items():
            subprocess.run(["/usr/bin/say", "-v", "Tingting", "-o", cue, "--data-format=LEI16@24000", phrase],
                           check=True, timeout=15)
            if not 9600 < cue.stat().st_size < 256000 or cue.read_bytes()[:4] != b"caff":
                raise ValueError("手机提示音自检失败")
        target.mkdir(exist_ok=True, mode=0o700)
        binary.replace(target / binary.name)
        for cue in cues:
            cue.replace(target / cue.name)
    print("手机标识识别器与本机提示音已准备")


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
        print("本机 swiftc 构建 Vision 识别器，核对合成型号和同图比对，say 生成识物与续播提示音，不录音或播放。")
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
