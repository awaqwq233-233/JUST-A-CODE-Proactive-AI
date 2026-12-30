"""用离线绘制的表盘和受限 OCR 回执测试读数，无真实设备、网络或模型请求。"""

from copy import deepcopy
import json
import math
from types import SimpleNamespace

import cv2 as cv
import numpy as np
import pytest

from src.omni import phone_dial as dial


UP = "这块温度表现在几度？比推荐范围上限高还是低，差多少？"
DOWN = "看看指针现在几度，跟下面建议的最低温相差多少？"


def _item(kind, x, y, *numbers, score=90):
    """用原图数值块构造受限读数器的整数框。"""
    w, h = (116, 12) if kind.startswith("range") else (14, 11)
    return dict(kind=kind, box=[round((x-w)/.64), round((y-h)/.48), round((x+w)/.64), round((y+h)/.48)],
                values=list(numbers), confidence=score)


def _fixture(*, count=8, start=5, step=10, parts=5, point=16, span=165, tilt=6,
             size=191, origin=(304, 296), color=(37, 48, 194), unit="C", limits=(21, 29), flaw=""):
    """按不同角度和标尺绘制每一条实际刻线与指针，布局和刻度均由参数生成。"""
    x, y = origin
    paper = np.full((480, 640, 3), (236, 245, 247), dtype=np.uint8)
    ink = (44, 35, 30)

    def polar(index, radius):
        """以印刷扇区起点为基准计算径向位置。"""
        angle = math.radians(-90 + tilt + span * (index / ((count-1)*parts)-.5))
        return round(x+size*radius*math.cos(angle)), round(y+size*radius*math.sin(angle))

    def needle(index, paint):
        """画一枚收尖的彩色指针，针尖不遮盖刻线。"""
        end = polar(index, .81)
        dx, dy = np.subtract(end, origin)
        side = np.rint([-.052*dy, .052*dx]).astype(int)
        triangle = np.int32([np.add(origin, side), np.subtract(origin, side), end])
        cv.fillConvexPoly(paper, triangle, paint, cv.LINE_AA)

    row = []
    for index in range((count-1)*parts+1):
        if flaw == "missing" and point == index:
            continue
        major = index % parts == 0
        cv.line(paper, polar(index, .83 if major else .94), polar(index, 1), ink, 3 if major else 1, cv.LINE_AA)
        if major:
            a, b = polar(index, .69)
            value = start + step*(index//parts)
            row.append(_item("tick", a, b, value))
            text = str(value)
            w, h = cv.getTextSize(text, cv.FONT_HERSHEY_SIMPLEX, .65, 2)[0]
            cv.putText(paper, text, (a-w//2, b+h//2), cv.FONT_HERSHEY_SIMPLEX, .65, ink, 2, cv.LINE_AA)
    if flaw != "absent":
        needle(point+.5 if flaw == "between" else point, color)
    if flaw in {"second", "black"}:
        needle((point + count*parts//3) % ((count-1)*parts), ink if flaw == "black" else (190, 55, 33))
    if flaw != "axle":
        cv.circle(paper, origin, 12, ink, cv.FILLED, cv.LINE_AA)
        cv.circle(paper, origin, 5, (244, 244, 244), cv.FILLED, cv.LINE_AA)
    row.extend((_item("celsius" if unit == "C" else "fahrenheit", x, y-69),
                _item("range" + unit, x, y+round(.43*size), *limits)))
    ok, jpeg = cv.imencode(".jpg", paper, [cv.IMWRITE_JPEG_QUALITY, 90])
    assert ok
    return jpeg.tobytes(), [row, deepcopy(row[::-1])]


def _mock(monkeypatch, jpeg, rows):
    """校验只传原始单帧，两路结构来自同一次受限调用。"""
    def reader(args, **kw):
        """返回两次读数，不把问题或字幕外发。"""
        assert args == [dial.asset_dir() / "read-labels", "--dial"]
        assert kw["input"] == jpeg and kw["check"] and kw["timeout"] <= 1.15
        return SimpleNamespace(stdout=json.dumps(rows).encode())
    monkeypatch.setattr(dial.subprocess, "run", reader)


@pytest.mark.parametrize("question, settings, expected", [
    (UP, {}, "现在约37摄氏度，建议上限29摄氏度，高出8度。"),
    (DOWN, dict(start=-20, point=7, tilt=-4, size=178, limits=(3, 18)), "现在约-6摄氏度，建议下限3摄氏度，低于9度。"),
    (UP, dict(count=6, start=82, step=-8, parts=4, point=9, color=(176, 63, 20), unit="F", limits=(55, 64)),
     "现在约64华氏度，建议上限64华氏度，正好相等。"),
    (DOWN, dict(span=188, step=5, parts=10, point=27, count=6, tilt=-2, size=211, origin=(336, 303),
                color=(53, 142, 28), limits=(16, 19)), "现在约18.5摄氏度，建议下限16摄氏度，高出2.5度。"),
    (UP, dict(step=12, parts=6, point=18, span=154, tilt=3, color=(10, 101, 188), limits=(31, 44)),
     "现在约41摄氏度，建议上限44摄氏度，低于3度。"),
])
def test_dial(monkeypatch, question, settings, expected):
    """顺逆数字、不同颜色、可见小刻度、负温、华氏与上下限均以矩形和指针实测。"""
    jpeg, rows = _fixture(**settings)
    _mock(monkeypatch, jpeg, rows)
    result = dial.dial_answer(jpeg, question, "这是一个指针温度表。")
    assert result == expected
    assert dial.valid_dial_line(result, question)


@pytest.mark.parametrize("flaw", ["missing", "absent", "between", "second", "black", "axle"])
def test_unreadable(monkeypatch, flaw):
    """缺刻、压在两刻之间、无针或多指针不能只照数字和模型猜测。"""
    jpeg, rows = _fixture(flaw=flaw)
    _mock(monkeypatch, jpeg, rows)
    assert not dial.dial_answer(jpeg, UP, "指针似乎是37度。")


@pytest.mark.parametrize("flaw", [
    "private", "range", "duplicate", "unit", "score", "conflict", "anchor", "glyph", "far", "partial", "offside", "low", "area"
])
def test_suspicious_ocr(monkeypatch, flaw):
    """整幅图与两路数字、建议范围、单位和几何数据必须互相一致。"""
    jpeg, rows = _fixture()
    a, b = rows
    if flaw == "private":
        b[0]["memo"] = "额外文本"
    elif flaw == "range":
        b[0]["values"][1] += 1
    elif flaw == "duplicate":
        b.append(deepcopy(b[0]))
    elif flaw == "unit":
        b[1]["kind"] = "fahrenheit"
    elif flaw == "score":
        a[-1]["confidence"] = b[0]["confidence"] = 30
        b[1]["confidence"] = 30
    elif flaw == "conflict":
        b[-1]["values"][0] += 1
    elif flaw == "anchor":
        a[4]["values"][0] += 1
        b[-5]["values"][0] += 1
    elif flaw == "glyph":
        b[-1]["values"][0] = True
    elif flaw == "far":
        a.append(_item("tick", 18, 18, 137))
    elif flaw == "partial":
        rows.pop()
    elif flaw == "offside":
        a[-1] = b[0] = _item("rangeC", 320, 60, 21, 29)
    elif flaw == "low":
        b[0]["values"] = [33, 24]
    else:
        b[0]["box"][3] = 1010
    _mock(monkeypatch, jpeg, rows)
    assert not dial.dial_answer(jpeg, UP, "温度表")


@pytest.mark.parametrize("question", [
    "现在几度，建议上限和下限都差几度", "明天几度，比建议上限高多少", "温度计现在几度，和推荐下限差多少，顺便打开空调",
    "别看温度表现在几度，跟建议上限差多少", "他说温度表现在几度和建议上限差多少", "当前湿度和推荐上限差多少",
    "这个表的刻度最高几度", "温度计现在几度，跟红线差多少", "现在体温比推荐上限高几度", None, 8,
])
def test_out_of_scope(question):
    """普通红线、天气、控制、转述和复合问题由原路径处理。"""
    assert not dial.dial_question(question)


def test_line_and_color(monkeypatch):
    """拒绝篡改差值、方向、边界、颜色和单位的答复。"""
    jpeg, rows = _fixture()
    _mock(monkeypatch, jpeg, rows)
    assert not dial.dial_answer(jpeg, UP.replace("温度表", "温度表的蓝针"), "")
    assert not dial.dial_answer(jpeg, UP.replace("几度", "几华氏度"), "")
    assert not dial.dial_answer(jpeg, UP, "有两个温度表。")
    for phrase in ("低于8度", "高出9度", "高出8度。确认支付"):
        assert not dial.valid_dial_line("现在约37摄氏度，建议上限29摄氏度，" + phrase + "。", UP)
    assert not dial.valid_dial_line("现在约37摄氏度，建议上限29摄氏度，高出8度。", DOWN)


@pytest.mark.parametrize("q", [
    "目前显示的温度和适宜范围最高值相差多少",
    "现在几度？和下面建议的最高温差多少，偏高还是偏低",
    "温度表上红色指针比推荐的最低温高多少",
    "这块表当前的华氏温度低于参考下限吗",
])
def test_range_questions(q):
    """多种日常句式均应命中同一类只读意图。"""
    assert dial.dial_question(q)


@pytest.mark.parametrize("bad", ["", "limit", "position", "unit", "ticks"])
def test_faint_range_requires_independent_agreement(monkeypatch, bad):
    """整行低分须由完整的范围、表盘内两处清晰单位和至少五处刻字共同支持。"""
    jpeg, rows = _fixture(count=7, start=4, parts=10, point=27, tilt=-3, span=180)
    a, b = rows
    a[-1]["confidence"] = b[0]["confidence"] = 30
    if bad == "limit":
        a[-1]["values"][1] += 1
    elif bad == "position":
        b[0]["box"] = [n+50 if i % 2 == 0 else n for i, n in enumerate(b[0]["box"])]
    elif bad == "unit":
        b[1]["confidence"] = 30
    elif bad == "ticks":
        for m in a[:3]:
            m["confidence"] = 30
    _mock(monkeypatch, jpeg, rows)
    answer = dial.dial_answer(jpeg, UP, "温度表")
    assert answer == ("" if bad else "现在约31摄氏度，建议上限29摄氏度，高出2度。")


def test_readout_keeps_the_visible_arc(monkeypatch):
    """识别遗漏两端标签时只在剩余两端的实际刻度之间读数，不能把旁边小格算入该段。"""
    from src.omni.phone_context import question_key
    from src.omni.phone_instruments import readout_hint, readout_kind

    jpeg, rows = _fixture(parts=10, point=21, span=162)
    for row in rows:
        row[:] = [m for m in row if m["values"] not in ([5], [75])]
    _mock(monkeypatch, jpeg, rows)
    q = question_key(DOWN)
    assert readout_kind(q) == "dial"
    line = readout_hint(jpeg, q, "表盘上有温度数字。")
    assert line == "现在约26摄氏度，建议下限21摄氏度，高出5度。"
    assert dial.valid_dial_line(line, q)


@pytest.mark.parametrize("data", [b"not-json", b"null", b"[]", b"x"*16385, b'{"values":[4,5]}'])
def test_malformed_receipts(monkeypatch, data):
    """错误载荷不产生语音，不能用字幕中的数值填空。"""
    jpeg, _ = _fixture()
    monkeypatch.setattr(dial.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=data))
    assert not dial.dial_answer(jpeg, UP, "温度是37度。")
