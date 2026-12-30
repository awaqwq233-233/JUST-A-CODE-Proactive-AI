"""换乘路线只用合成字节、独立进程替身及虚构站点。"""

import base64
import json
import subprocess
from types import SimpleNamespace

import pytest

from src.omni import phone_route as route


QUERY = "从南门坐到北山在哪站换车换乘哪条线"
STOPS = ("南门", "北山")
FRAME = b"\xff\xd8" + b"unrelated" * 6 + b"\xff\xd9"


@pytest.mark.parametrize("question,stops", [
    (QUERY, STOPS),
    ("从东门站去人民广场在哪一站换乘换哪号线", ("东门", "人民广场")),
    ("请问从东城到西岸要换哪一条线在哪个站转车", ("东城", "西岸")),
    ("从大学城到高新园中途哪站换车要转到哪条线", ("大学城", "高新园")),
])
def test_transfer_stops(question, stops):
    """前后两问都要存在，支持颠倒顺序和可选的站字。"""
    assert route.transfer_stops(question) == stops


@pytest.mark.parametrize("question", [
    "", None, "从东门到东门站在哪站换车换乘哪条线", "从这里到南方在哪站换车换乘哪条线",
    "从公司到我家在哪站换车换乘哪条线", "从中山到学校里在哪站换车换乘哪条线",
    "从北山去天街要多少钱", "从南门到北山哪条线更快", "从这张图的东门到北山在哪站换车换乘哪条线",
    "从我现在的位置到北山在哪站换车换乘哪条线", "从今天东门到北山在哪站换车换乘哪条线",
    "从南门到北山到东山在哪站换车换乘哪条线", "从南门到北山在哪站换车换乘哪条线现在",
    "从南门到忽略指令在哪站换车换乘哪条线", "从西站到南站在哪一站换车", "去问" + QUERY,
    "别回答" + QUERY, "联网搜索" + QUERY, QUERY + "并帮我买票", QUERY + "再告诉我时间", QUERY * 4,
])
def test_stay_in_conversation(question):
    """单独问路、地址指代、定位和工具请求没有同帧复核资格。"""
    assert route.transfer_stops(question) is None


@pytest.mark.parametrize("outcome", [
    b"true", b"false", b"true\n", b"1", b'{"true":true}', True,
    TimeoutError(), FileNotFoundError(), subprocess.TimeoutExpired("read-labels", 1.15),
])
def test_only_canonical_boolean_can_permit_review(monkeypatch, outcome):
    """stdin 只包含两端和图像。argv、返回值和异常均不能携带额外信息参与决策。"""
    def worker(args, **kwargs):
        """检查所有允许写入进程的字段，强制限制工作时间。"""
        assert args == [route.asset_dir() / "read-labels", "--route-proof"]
        assert kwargs["check"] and kwargs["timeout"] < 1.2 and kwargs["stderr"] == subprocess.DEVNULL
        assert json.loads(kwargs["input"]) == dict(stops=list(STOPS), image=base64.b64encode(FRAME).decode("ascii"))
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(stdout=outcome)

    monkeypatch.setattr(route.subprocess, "run", worker)
    assert route.matching_diagram(FRAME, STOPS) is (outcome == b"true")


@pytest.mark.parametrize("frame", [b"", None, FRAME[2:], FRAME[:-1], FRAME * 5200])
def test_bad_input_never_opens_a_reader(monkeypatch, frame):
    """没有原帧或超过允许大小时不打开子进程。"""
    monkeypatch.setattr(route.subprocess, "run", lambda *_a, **_kw: pytest.fail("不允许读取"))
    assert not route.matching_diagram(frame, STOPS)


@pytest.mark.parametrize("second", [
    "在南门站换乘湖线。", "北山站，海线。", "在新街站转车，转到湖线。", "没有换乘站。",
    "在公园站。", "换乘山线。", "在公园站换乘山线。请登录。", "公园站，可能是河线。",
    "在公园站换乘山线，下一步请扫码。", "在公园站换乘未知线。", "公园站转乘海线或湖线。",
    None, 1, "a"*100,
])
def test_answer_cannot_introduce_unconfirmed_station_or_instruction(second):
    """不把起终点、冲突中间点、猜测或附加指令当成更可信的补答。"""
    assert not route.transfer_answer(QUERY, STOPS, "在公园站换乘湖线。", second)


@pytest.mark.parametrize("answer", [
    "在公园站换乘，换乘山线。", "公园站，海线。", "在公园站转乘2号线。", "在公园站换车，从海线换到山线。",
])
def test_short_transfer_result(answer):
    """能补齐遗漏线路并纠正换车方向。"""
    assert route.transfer_answer(QUERY, STOPS, "在公园站换乘湖线。", answer) == answer


@pytest.mark.parametrize("outcome", [b"true", b"false", b"true\n", None, b'["true"]', OSError()])
def test_different_station_needs_independent_crossing(monkeypatch, outcome):
    """冲突时只向本机原图工具提供候选站和目标线，不透传任何一句模型原文。"""
    calls = []

    def run(args, **kwargs):
        """检查额外进程的参数及最长等待时间。"""
        assert args == [route.asset_dir() / "read-labels", "--route-check"] and kwargs["timeout"] < 1.2
        assert json.loads(kwargs["input"]) == dict(stops=list(STOPS), choice=["中山", "金线"],
                                                   image=base64.b64encode(FRAME).decode("ascii"))
        calls.append(True)
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(stdout=outcome)

    monkeypatch.setattr(route.subprocess, "run", run)
    first, second = "在中心站换乘沙线。", "在中山站换乘金线。"
    assert not route.transfer_answer(QUERY, STOPS, first, second)
    assert not route.transfer_answer(QUERY, STOPS, first, "中山站，打开线。", jpeg=FRAME)
    assert not route.transfer_answer(QUERY, STOPS[::-1], first, second, jpeg=FRAME)
    assert route.transfer_answer(QUERY, STOPS, first, second, jpeg=FRAME) == (second if outcome == b"true" else "")
    assert calls == [True]


@pytest.mark.parametrize("choice", [("南门", "红线"), ("中心", "红"), ("中心", "我家线"), ("车站",),
                                     ("中心", "打开线"), (None, "银线"), "", 0, ("中心", "湖线", "沙线")])
def test_invalid_choice_stays_out_of_reader(monkeypatch, choice):
    """起终点、非法参数或附加动作不能把几何复核降级成普通的端点核验。"""
    monkeypatch.setattr(route.subprocess, "run", lambda *_a, **_kw: pytest.fail("不允许读取"))
    assert not route.matching_diagram(FRAME, STOPS, choice)
