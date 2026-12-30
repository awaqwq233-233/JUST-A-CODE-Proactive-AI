"""固定 BGE 编码器，在本机用仓库内公开合成语料拟合话题与旁白两组小型线性分类参数。"""

import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def digest(raw):
    """一律使用完整字节的 SHA-256，不允许从网络更新训练语料或参数摘要。"""
    return hashlib.sha256(raw).hexdigest()


def samples(spec):
    """只用版本锁定的手写和组合语料。真实会话、测试结果及用户记忆都没有入口。"""
    from new_computer_download.phone_intent_corpus import corpus
    from src.omni.phone_semantic import TOPICS
    raw = Path(__file__).with_name("phone_intent_examples.jsonl").read_text(encoding="utf-8").encode("utf-8")
    generated = corpus()
    data = json.dumps(generated, ensure_ascii=False, separators=(",", ":")).encode()
    if digest(raw) != spec["examples_sha256"] or digest(data) != spec["synthetic_sha256"]:
        raise ValueError("口语训练语料与安装清单不符")
    manual = [(row["intent"], row["text"]) for row in map(json.loads, raw.splitlines())]
    for group, weight in ((manual, 8.), (generated, 1.)):
        for topic, text in group:
            if topic not in TOPICS or not isinstance(text, str) or not 2 <= len(text) <= 120:
                raise ValueError("口语训练语料条目无效")
            yield text, TOPICS.index(topic), weight


def solve(features, labels, weights):
    """中心化加权岭回归。不惩罚常数项，显式核验正规方程残差，避免输出异常浮点结果。"""
    import numpy as np
    center = np.average(features, axis=0, weights=weights)
    mean = np.average(labels, axis=0, weights=weights)
    x = features - center
    # macOS Accelerate 的矩阵乘法可能遗留浮点标记。只对这两次运算单独改用有限值和残差核对。
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        gram = (x.T * weights) @ x + np.eye(x.shape[1]) * 2.
        right = (x.T * weights) @ (labels - mean)
    if not (np.isfinite(gram).all() and np.isfinite(right).all()):
        raise ValueError("口语特征矩阵含异常数值")
    solution = np.linalg.solve(gram, right)
    error = np.max(np.abs(np.einsum("ij,jk->ik", gram, solution) - right))
    if not np.isfinite(error) or error > 1e-7:
        raise ValueError("口语拟合未通过残差检查")
    return np.vstack([solution, mean - np.einsum("i,ij->j", center, solution)])


def train(folder, spec):
    """分别拟合请求所属领域和是否撤回或转述。词表与编码器不更新，生成定长小端整数。"""
    import numpy as np
    from src.omni.phone_semantic import Encoder, SCALE, TOPICS
    rows = list(samples(spec))
    encoder = Encoder(folder)
    x = np.stack([encoder.features(text) for text, _, _ in rows])
    topics = np.asarray([label for _, label, _ in rows])
    weights = np.asarray([weight for _, _, weight in rows])
    labels = np.eye(len(TOPICS))[topics]
    other = TOPICS.index("abstain")
    matrix = solve(x, labels, weights * (topics != other))
    matrix[:, other:other + 1] = solve(x, labels[:, other:other + 1], weights)
    quantized = np.rint(matrix * SCALE)
    if not np.isfinite(quantized).all() or np.max(np.abs(quantized)) > 32767:
        raise ValueError("口语分类参数超出定长范围")
    return quantized.astype("<i2").tobytes()


def role_samples(entry):
    """校验全量自编片段和顺序。脚本不接收外部语料、转写、记忆或用户数据路径。"""
    from new_computer_download.phone_role_corpus import phrases
    rows = list(phrases())
    raw = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if digest(raw) != entry["synthetic_sha256"]:
        raise ValueError("口语片段语料与锁不一致")
    return rows


def train_roles(folder, spec):
    """按批累积词元岭回归的正规方程。冻结原编码器与整句话题参数，不保留训练特征。"""
    import numpy as np
    from src.omni.dialogue import visual_key
    from src.omni.phone_roles import ROLES, tokens
    from src.omni.phone_semantic import Encoder, WIDTH, SCALE

    rows = role_samples(spec["roles"])
    encoder = Encoder(folder)
    gram = np.zeros((WIDTH + 1, WIDTH + 1), dtype=np.float64)
    right = np.zeros((WIDTH + 1, len(ROLES)), dtype=np.float64)
    features, labels = [], []

    def accumulate():
        """只在小批量内拼接向量。加常数列允许每类截距独立，末列不加正则。"""
        x = np.concatenate(features)
        y = np.eye(len(ROLES))[labels]
        with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
            gram[:] += x.T @ x
            right[:] += x.T @ y
        features.clear()
        labels.clear()

    for index, row in enumerate(rows):
        parts = [(tag, visual_key(value)) for tag, value in row]
        key = "".join(word for _, word in parts)
        if len(key) < 5:
            continue
        truth = [ROLES.index(tag) for tag, word in parts for _ in word]
        encoded, offsets = encoder.encode(key)
        values, spans = tokens(encoded[0], offsets, len(key))
        features.append(np.column_stack((values, np.ones(len(spans)))))
        labels.extend(truth[start] for start, _ in spans)
        if index % 256 == 0:
            accumulate()
    if features:
        accumulate()
    gram[:-1, :-1] += np.eye(WIDTH) * 3
    if not np.isfinite(gram).all() or not np.isfinite(right).all():
        raise ValueError("口语片段特征矩阵含异常数值")
    matrix = np.linalg.solve(gram, right)
    error = np.max(np.abs(np.einsum("ij,jk->ik", gram, matrix) - right))
    quantized = np.rint(matrix * SCALE)
    if not np.isfinite(error) or error > 1e-7 or np.max(np.abs(quantized)) > 32767:
        raise ValueError("口语片段拟合未通过残差或定长检查")
    return quantized.astype("<i2").tobytes()


def _write_parameters(path, raw):
    """所有待更新参数都核验通过后，用同目录内的私有临时文件原子替换每一份。"""
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        scratch = Path(temp) / path.name
        scratch.write_bytes(raw)
        scratch.chmod(0o600)
        os.replace(scratch, path)


def prepare(folder, spec):
    """核验固定编码器后才训练，参数必须与发布摘要一致才能原子替换。"""
    from new_computer_download.prepare_phone_models import verified
    from src.omni.phone_models import MODEL_ROOT
    if (folder.is_symlink() or folder.resolve().parent != MODEL_ROOT.resolve()
            or folder.name != spec["directory"] or folder.resolve().is_relative_to(ROOT)):
        raise ValueError("手机语义模型目录无效")
    for filename in ("tokenizer.json", "model_int8.onnx"):
        if not verified(folder / filename, spec["files"][filename]):
            raise ValueError("本机语义编码器未通过校验")
    from src.omni.phone_roles import FILENAME
    outputs = [("intent.i16", spec["files"]["intent.i16"], train)]
    if "roles" in spec:
        outputs.append((FILENAME, spec["roles"], train_roles))
    pending = []
    for filename, entry, fit in outputs:
        path = folder / filename
        if path.is_symlink():
            raise ValueError("手机意图参数不能是软链接")
        if not verified(path, entry):
            raw = fit(folder, spec)
            if len(raw) != entry["bytes"] or digest(raw) != entry["sha256"]:
                raise ValueError("语义分类参数未复现。请核对系统、Python 3.11、NumPy 和 ONNX Runtime 版本。")
            pending.append((path, raw))
    for path, raw in pending:
        _write_parameters(path, raw)


if __name__ == "__main__":
    from src.omni.phone_models import MODEL_ROOT, model_spec
    active = model_spec("phone_intent")
    prepare(MODEL_ROOT / active["directory"], active)
