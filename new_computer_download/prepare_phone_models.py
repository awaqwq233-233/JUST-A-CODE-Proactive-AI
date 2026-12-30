"""安装手机的本机图像检索和短句模型，所有权重和校验文件放在仓库外。"""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import getproxies

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.omni.phone_models import MODEL_ROOT, model_files, model_spec


def verified(path, entry):
    """按大小和流式 SHA256 复核，拒绝软链接，已有合格文件可完全离线复用。"""
    if path.is_symlink() or not path.is_file() or path.stat().st_size != entry["bytes"]:
        return False
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest() == entry["sha256"]


def download(path, entry, urls):
    """优先用已配置的 HTTPS 代理或国内镜像，保留官方源，验证前不替换原文件。"""
    if verified(path, entry):
        return
    proxy = getproxies().get("https")
    with tempfile.TemporaryDirectory(dir=path.parent) as work:
        part = Path(work) / "asset"
        for url in urls:
            env = os.environ.copy()
            if proxy and "hf-mirror.com/" not in url:
                env["HTTPS_PROXY"] = proxy
            try:
                subprocess.run(["/usr/bin/curl", "--disable", "--fail", "--silent", "--location",
                                "--proto", "=https", "--proto-redir", "=https", "--max-redirs", "6",
                                "--connect-timeout", "12", "--max-time", "900", "--speed-time", "30",
                                "--speed-limit", "8192", "--max-filesize", str(entry["bytes"]),
                                "--output", str(part), url], check=True, timeout=920, env=env)
                if verified(part, entry):
                    part.chmod(0o600)
                    part.replace(path)
                    return
            except (OSError, subprocess.SubprocessError):
                pass
    raise RuntimeError(f"{path.name} 下载或校验失败。可按 phone.lock.json 预置文件后重试。")


def install_vision(root):
    """按同一上游提交下载两个 ONNX 模型及词表，不执行模型仓库的任何脚本。"""
    spec = model_spec("visual_match")
    target = root / spec["directory"]
    if target.is_symlink():
        raise ValueError("本机图像模型目录不能是软链接")
    target.mkdir(mode=0o700, exist_ok=True)
    for name, entry in spec["files"].items():
        route = f"{spec['repository']}/resolve/{spec['revision']}/{entry['path']}"
        download(target / name, entry, [f"https://{host}/{route}" for host in ("hf-mirror.com", "huggingface.co")])
    model_files("visual_match", root=root)


def unpack_speech(archive, root, spec):
    """仅解出清单中精确匹配的普通文件，不允许压缩包选择写入路径或操作已有链接。"""
    target = root / spec["directory"]
    if target.is_symlink() or not verified(archive, spec):
        raise ValueError("短句识别归档校验失败")
    target.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as work, tarfile.open(archive, "r:bz2") as source:
        for name, entry in spec["files"].items():
            member = source.getmember(spec["directory"] + "/" + name)
            if not member.isfile() or member.size != entry["bytes"]:
                raise ValueError("短句识别归档内容不符")
            path = Path(work) / name
            with source.extractfile(member) as incoming, path.open("wb") as outgoing:
                shutil.copyfileobj(incoming, outgoing)
            if not verified(path, entry):
                raise ValueError("短句识别模型校验失败")
            path.chmod(0o600)
        for name in spec["files"]:
            (Path(work) / name).replace(target / name)


def install_speech(root):
    """支持直接预置已展开文件或官方归档，安装后只读本机文件。"""
    spec = model_spec("short_speech")
    try:
        model_files("short_speech", root=root)
        return
    except (OSError, ValueError):
        pass
    archive = root / (spec["directory"] + ".tar.bz2")
    download(archive, spec, [spec["url"]])
    unpack_speech(archive, root, spec)
    model_files("short_speech", root=root)


def install_intent(root, python):
    """复用通过发布摘要校验的 BGE 公共文件，不读取记忆数据。仅在缺少锁定文件时下载。"""
    spec = model_spec("phone_intent")
    target = root / spec["directory"]
    if target.is_symlink() or target.resolve().parent != root.resolve() or target.resolve().is_relative_to(ROOT):
        raise ValueError("手机语义目录必须位于仓库外的模型目录")
    target.mkdir(mode=0o700, exist_ok=True)
    cache = ROOT / ".cache/memory/models/bge-small-zh-v1.5"
    for name in ("model_int8.onnx", "tokenizer.json"):
        entry = spec["files"][name]
        source = cache / entry["path"]
        destination = target / name
        if destination.is_symlink():
            raise ValueError("手机语义资源不能是软链接")
        if not verified(destination, entry) and verified(source, entry):
            with tempfile.TemporaryDirectory(dir=target) as work:
                temp = Path(work) / name
                shutil.copyfile(source, temp)
                temp.chmod(0o600)
                if verified(temp, entry):
                    temp.replace(destination)
        if not verified(destination, entry):
            route = f"{spec['repository']}/resolve/{spec['revision']}/{entry['path']}"
            download(destination, entry, [f"https://{host}/{route}" for host in ("hf-mirror.com", "huggingface.co")])
    script = ROOT / "new_computer_download/prepare_phone_intent.py"
    subprocess.run([python, "-I", "-B", script], cwd=ROOT, timeout=240, check=True)
    model_files("phone_intent", root=root)


def self_check():
    """真实运行白名单图像编码、手机中文短句和确认逻辑，不开设备或访问联网接口。"""
    import cv2
    import numpy as np
    from src.omni.phone_photo import prepare
    from src.omni.phone_short import ShortSpeech, allowed_short
    from src.omni.phone_interrupt import continuation
    from src.omni.phone_dialogue import label_fields
    from src.omni.phone_voice_gate import PlaybackSpeech
    from src.omni.phone_semantic import propose
    from src.tools.phone_weather import clarify_weather_region, weather_request
    from src.tools.phone_regions import SHA256, TABLE
    if (not TABLE.is_file() or hashlib.sha256(TABLE.read_bytes()).hexdigest() != SHA256
            or not weather_request("杭州市西湖区明天天气") or not clarify_weather_region("鼓楼区天气怎么样")):
        raise RuntimeError("手机天气区县表校验失败，请恢复仓库中的 src/tools/phone_regions.tsv")
    picture = np.full((416, 512, 3), 210, dtype=np.uint8)
    cv2.rectangle(picture, (160, 40), (350, 370), (20, 40, 80), thickness=-1)
    jpeg = cv2.imencode(".jpg", picture)[1].tobytes()
    photo = prepare(jpeg, "手机", "")
    if photo.vector is None or not photo.queries or photo.scores([jpeg], lambda: False)[0] < .99:
        raise RuntimeError("手机图像模型离线比对失败")
    tone = .025 * np.sin(np.arange(16000, dtype=np.float32) * .05)
    gate = PlaybackSpeech()
    gate.feed(np.zeros(16000, dtype=np.float32), 1.)
    if gate.confirms(0., 1.):
        raise RuntimeError("手机播放期间的静音判定失败")
    if (ShortSpeech().decode(tone, controls=True) or not allowed_short("三加五等于多少", False)
            or continuation("不用继续了") != "decline" or label_fields("查同款") != ("model",)):
        raise RuntimeError("手机短句自检失败")
    result = propose("镜头前的相机有些年头了，你能帮我看看具体是什么型号吗")
    if result is None or result.topic != "model" or not result.references:
        raise RuntimeError("手机口语意图自检失败")


def install(dry_run=False):
    """在已有 Gateway 的 Python 3.11 环境自检，不变更系统 Python 或用户正在运行的会话。"""
    if dry_run:
        size = sum(row["bytes"] for row in model_spec("visual_match")["files"].values())
        size += model_spec("short_speech")["bytes"]
        size += sum(row["bytes"] for row in model_spec("phone_intent")["files"].values())
        print(f"SigLIP 2、SenseVoiceSmall 和 BGE 话题与片段分类 → {MODEL_ROOT}，首次下载约 {size / 1e6:.0f} MB，核对锁文件并离线自检。")
        return
    python = ROOT / ".cache/m0/venv/bin/python"
    if not python.is_file():
        raise RuntimeError("请先安装 gateway 阶段的 Python 3.11 环境")
    root = MODEL_ROOT.expanduser().resolve()
    if root.is_relative_to(ROOT):
        raise ValueError("手机模型必须存放在仓库外")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    install_vision(root)
    install_speech(root)
    install_intent(root, python)
    subprocess.run([python, Path(__file__).resolve(), "--check"], cwd=ROOT, timeout=90, check=True)
    print("已核对本地 SigLIP 2 查图、SenseVoiceSmall 短句识别及 BGE 口语分类")


if __name__ == "__main__" and sys.argv[1:] == ["--check"]:
    self_check()
