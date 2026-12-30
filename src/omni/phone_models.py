"""手机本地增强模型。只读仓库外已锁定的资源，运行中不联网、不补下载。"""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODEL_ROOT = Path.home() / ".cache/jac/models"


def model_spec(name):
    """安装、自检与运行共用同一组来源、文件大小和散列值。"""
    return json.loads((ROOT / "phone.lock.json").read_text(encoding="utf-8"))[name]


def model_files(name, *, root=MODEL_ROOT):
    """用有限内存逐项验证模型，拒绝仓库内文件、软链接及不完整的安装。"""
    spec = model_spec(name)
    folder = root / spec["directory"]
    if folder.is_symlink() or folder.resolve().is_relative_to(ROOT) or not folder.resolve().is_relative_to(root.resolve()):
        raise ValueError("手机模型必须在仓库外的模型目录")
    for filename, entry in spec["files"].items():
        path = folder / filename
        if path.is_symlink() or not path.is_file() or path.stat().st_size != entry["bytes"]:
            raise ValueError(f"手机本地模型缺少完整文件 {filename}")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != entry["sha256"]:
            raise ValueError(f"手机本地模型摘要不符 {filename}")
    return folder


def cpu_session(path, *, threads=4):
    """普通后台 CPU 推理不争用 MiniCPM 的 Metal 队列，空闲时不让线程自旋。"""
    import onnxruntime as ort
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
