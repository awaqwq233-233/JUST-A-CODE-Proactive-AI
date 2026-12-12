"""在项目缓存中准备已验证的 macOS arm64 scrcpy 包；安装不打开设备。"""

import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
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
        return
    if (platform.system(), platform.machine()) != ("Darwin", "arm64"):
        raise SystemExit("手机桥接当前支持 macOS Apple Silicon")
    if DEST.exists():
        verify(DEST)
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
