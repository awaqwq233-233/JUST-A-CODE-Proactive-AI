"""用同一次本机转写编码，检验商品指代、型号和附加意图是否出现在各自的位置。"""

from dataclasses import dataclass
import hashlib

import numpy as np

from .phone_models import model_spec


ROLES = ("story", "target", "direct", "identity", "elsewhere", "private", "additional", "visible", "chat")
FILENAME = "roles.i16"


@dataclass(frozen=True, repr=False)
class References:
    """只保留本轮规整原文中的下标。不携带词向量、补写文本、图像或外部工具参数。"""

    length: int
    target: frozenset[int]
    identity: frozenset[int]

    def agrees(self, text, subject, product):
        """词法命中须各自落在模型判定的实物和型号区。指示词允许随后两个字才出现名词。"""
        return (self.length == len(text)
                and any(self.target.intersection(range(m.start(), m.end() + 2)) for m in subject.finditer(text))
                and any(self.identity.intersection(range(m.start(), m.end())) for m in product.finditer(text)))


def parameters(folder, width, scale):
    """旧安装或局部损坏只关闭额外通道。只接受锁定的定长小端参数，运行时不训练、不下载。"""
    spec = model_spec("phone_intent").get("roles")
    path = folder / FILENAME
    size = (width + 1) * len(ROLES) * 2
    if (not spec or spec.get("bytes") != size or path.is_symlink() or not path.is_file()
            or path.stat().st_size != size):
        return None
    with path.open("rb") as stream:
        raw = stream.read(size + 1)
    if len(raw) != size or hashlib.sha256(raw).hexdigest() != spec.get("sha256"):
        return None
    return np.frombuffer(raw, dtype="<i2").reshape(width + 1, len(ROLES)).astype(np.float64) / scale


def tokens(values, offsets, length):
    """去除两端特殊词元，要求分词偏移连续覆盖原文。合并字母共享一个角色，缺字或错位不猜。"""
    matrix = np.asarray(values, dtype=np.float64)
    if (matrix.ndim != 2 or matrix.shape[0] != len(offsets) or len(offsets) < 3
            or offsets[0] != (0, 0) or offsets[-1] != (0, 0)):
        raise ValueError("词元维度或边界无效")
    cursor = 0
    spans = offsets[1:-1]
    for start, end in spans:
        if start != cursor or not start < end <= length:
            raise ValueError("转写与词元偏移不一致")
        cursor = end
    matrix = matrix[1:-1]
    norm = np.linalg.norm(matrix, axis=1, keepdims=True)
    if cursor != length or not np.isfinite(norm).all() or (norm < 1e-7).any():
        raise ValueError("词元特征无效")
    return matrix / norm, spans


def references(matrix, offsets, length, weights):
    """只有相邻的商品名和身份词都具备支持、没有转述或其他任务的强信号时才给出辅助依据。"""
    values, spans = tokens(matrix, offsets, length)
    scores = np.einsum("ij,jk->ik", values, weights[:-1]) + weights[-1]
    if not np.isfinite(scores).all():
        return None
    peaks = dict(zip(ROLES, scores.max(axis=0)))
    if (min(peaks["target"], peaks["identity"]) < .48
            or max(peaks["elsewhere"], peaks["private"], peaks["additional"]) >= .40):
        return None
    roles = [ROLES[index] for index, (start, end) in zip(scores.argmax(axis=1), spans)
             for _ in range(start, end)]
    adjacent = {left for left, right in zip(roles, roles[1:]) if left == right}
    if (not {"target", "identity"}.issubset(adjacent)
            or adjacent.intersection(("elsewhere", "private", "additional", "visible", "chat"))):
        return None
    return References(length, frozenset(i for i, tag in enumerate(roles) if tag == "target"),
                      frozenset(i for i, tag in enumerate(roles) if tag == "identity"))
