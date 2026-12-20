"""可选的合成语音分离实验。仅显式安装时联网，Torch 只在独立解释器内加载。"""

import hashlib
import io
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".cache/phone-separation/venv/bin/python"
LOCK = json.loads((ROOT / "phone.lock.json").read_text(encoding="utf-8"))["offline_separation"]
WEIGHTS = Path.home() / ".cache/jac/models" / Path(LOCK["url"]).name


def verified_bytes(path):
    """验证长度与哈希，模型只从已核验的同一份字节加载。"""
    with path.open("rb") as file:
        data = file.read(LOCK["bytes"] + 1)
    if len(data) != LOCK["bytes"] or hashlib.sha256(data).hexdigest() != LOCK["sha256"]:
        raise ValueError("离线分离模型校验失败")
    return data


def prepare_weights():
    """复用已验证资源，支持离线归档。校验失败不覆盖已有权重。"""
    if WEIGHTS.exists():
        verified_bytes(WEIGHTS)
        return
    WEIGHTS.parent.mkdir(parents=True, exist_ok=True)
    local = os.environ.get("JAC_SEPARATION_ARCHIVE")
    with tempfile.TemporaryDirectory(dir=WEIGHTS.parent) as tmp:
        path = Path(tmp) / WEIGHTS.name
        if local:
            path.write_bytes(verified_bytes(Path(local).expanduser()))
        else:
            with urlopen(LOCK["url"], timeout=60) as response:
                path.write_bytes(response.read(LOCK["bytes"] + 1))
            verified_bytes(path)
        path.replace(WEIGHTS)


def install(*, mirror, dry_run=False):
    """仅在手动选择 separation 时创建独立环境，安装锁定的 macOS arm64 轮子并做推理自检。"""
    if dry_run:
        print(f"可选离线分离实验：独立 Python 3.11 → {PYTHON}，模型 → {WEIGHTS}，SHA256 {LOCK['sha256']}")
        return
    if (platform.system(), platform.machine()) != ("Darwin", "arm64"):
        raise RuntimeError("离线分离实验目前仅支持 Apple Silicon Mac")
    if not PYTHON.exists():
        interpreter = sys.executable if sys.version_info[:2] == (3, 11) else shutil.which("python3.11")
        if not interpreter:
            raise RuntimeError("离线分离实验需要 Python 3.11")
        subprocess.run([interpreter, "-m", "venv", PYTHON.parents[1]], check=True, timeout=90)
    subprocess.run([PYTHON, "-I", "-c", "import sys; sys.exit(sys.version_info[:2] != (3, 11))"], check=True)
    pip = [PYTHON, "-I", "-m", "pip", "--disable-pip-version-check", "--no-cache-dir"]
    cmd = pip + ["install", "--only-binary=:all:", "--require-hashes", "-r",
                 Path(__file__).with_name("requirements-separation.txt"), "--retries", "1", "--index-url"]
    try:
        subprocess.run(cmd + [mirror], check=True, timeout=300)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        if mirror == "https://pypi.org/simple":
            raise
        subprocess.run(cmd + ["https://pypi.org/simple"], check=True, timeout=300)
    subprocess.run(pip + ["check"], check=True, timeout=30)
    prepare_weights()
    subprocess.run([PYTHON, "-I", __file__, "--self-test"], check=True, timeout=60)


def restore_scale(mixture, sources):
    """按混音对两路之和做最小二乘投影，校正共同极性和增益，保留两路相对音量。"""
    import numpy as np

    if sources.shape != (2, len(mixture)) or not np.isfinite(sources).all():
        raise ValueError("分离模型输出无效")
    total = sources.sum(axis=0, dtype=np.float64)
    power = np.dot(total, total)
    if power <= 1e-12:
        raise ValueError("分离信号不可用")
    restored = sources * np.float32(np.dot(mixture, total) / power)
    peak = np.max(np.abs(restored))
    if not np.isfinite(peak) or peak < 1e-8:
        raise ValueError("分离信号幅度异常")
    return restored / max(1., float(peak) / .99)


def separate(model, samples):
    """只对一条有界的完整句或独立开头窗口分离，重采样后保持原始长度。"""
    import numpy as np
    import soxr
    import torch

    if (samples.ndim != 1 or samples.dtype != np.float32 or not 4800 <= len(samples) <= 192000
            or not np.isfinite(samples).all()):
        raise ValueError("需要 0.3 至 12 秒的 16 kHz 单声道语音")
    low = soxr.resample(samples, 16000, 8000)
    with torch.inference_mode():
        stems = model(torch.from_numpy(low)[None, None])[0].numpy()
    return restore_scale(samples, soxr.resample(stems.T, 8000, 16000).T[:, :len(samples)])


def worker(check):
    """离线处理一组合成波形，管道中只传无对象的 NumPy 数组，不接收参考音或预期答案。"""
    import numpy as np
    import torch
    import torchaudio

    torch.set_num_threads(2)
    model = torchaudio.models.conv_tasnet_base(num_sources=2)
    model.load_state_dict(torch.load(io.BytesIO(verified_bytes(WEIGHTS)), map_location="cpu", weights_only=True))
    model.eval()
    probe = np.sin(np.arange(8000) * .1).astype("float32") * .05
    separate(model, probe)
    if check:
        print("离线双人分离 CPU 自检通过，未打开设备。")
        return
    results = {}
    with np.load(io.BytesIO(sys.stdin.buffer.read()), allow_pickle=False) as batch:
        for key in batch.files:
            samples = batch[key]
            start = time.perf_counter()
            results[key] = separate(model, samples)
            results[key + "_ms"] = 1000 * (time.perf_counter() - start)
    np.savez(sys.stdout.buffer, **results)


if __name__ == "__main__":
    if sys.argv[1:] not in (["--self-test"], ["--batch"]):
        raise SystemExit("请使用 setup_new_computer.py --only separation 或 verify_phone_separation.py")
    worker(sys.argv[1] == "--self-test")
