"""局部几何核验的共享入口。只读已绑定的图像，不接受动态注册或调用外部服务。"""

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Geometry:
    """同一算法绑定问法、计算和答句校验，保证本机与云端走同样的约束。"""

    kind: str
    solve: Callable[[bytes, str], str]
    valid: Callable[[str, str], bool]


KINDS = frozenset(("match", "arrangement", "balance", "wells"))


def geometry(question: str) -> Geometry | None:
    """接收线程只辨认完整问句。几何计算在复核线程读图后才进行。"""
    if not isinstance(question, str) or not 1 <= len(question) <= 80:
        return None
    from . import phone_arrangement as layout, phone_token_match as token, phone_balance as balance, phone_wells as wells
    if token.wants_token_match(question):
        return Geometry("match", token.token_match_answer, token.valid_token_match)
    if layout.wants_arrangement(question):
        return Geometry("arrangement", layout.arrangement_answer, layout.valid_arrangement)
    if balance.wants_balance(question):
        return Geometry("balance", balance.balance_answer, balance.valid_balance)
    if wells.wants_wells(question):
        return Geometry("wells", wells.wells_answer, wells.valid_wells)
    return None


def geometry_answer(kind: str, jpeg: bytes, question: str) -> str:
    """计算前重新核对原问和算法。无解、格式有误时保留原视觉路径。"""
    request = geometry(question)
    if not request or request.kind != kind:
        return ""
    result = request.solve(jpeg, question)
    return result if request.valid(result, question) else ""


def valid_geometry(kind: str, text: str, question: str) -> bool:
    """云端复读前再次按当轮问题复核类型、内容和约束。"""
    request = geometry(question)
    return bool(request and request.kind == kind and request.valid(text, question))
