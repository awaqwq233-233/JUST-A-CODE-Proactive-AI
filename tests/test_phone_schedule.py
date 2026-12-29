"""营业时间只在明示画面时核对，所有输入均为自制字段，不接设备、网络和模型。"""

import asyncio
from copy import deepcopy
import json
import subprocess
import threading
from types import SimpleNamespace

import pytest

from src.omni import phone_instruments
from src.omni.gateway_client import GatewayClient
from src.omni.phone_context import view_question
from src.omni.phone_dialogue import PhoneGuard, label_fields
from src.omni.phone_plan import plan_turn
from src.omni.phone_schedule import schedule_answer, schedule_question


JPEG = b"\xff\xd8synthetic-frame\xff\xd9"
QUESTION = "按这张表，周二几点开门？"


def cell(kind, *values, x=480, y=100, score=80):
    """构造千分位位置和识别分数，可模拟倾斜、多列及框序变化。"""
    return dict(kind=kind, values=list(values), box=[x - 70, y - 25, x + 70, y + 25], confidence=score)


def packet(first, second=None):
    """默认第二次识别顺序完全反转，不可依赖工具扫描顺序。"""
    return json.dumps([first, list(reversed(first)) if second is None else second]).encode()


def weekly():
    """星期覆盖整周，工作日分上午和下午两段，周末休息，另含独立截止入场提示。"""
    return [cell("sched"), cell("days", 31, x=160, y=300),
            cell("slots", 545, 705, x=440, y=325), cell("slots", 820, 1080, x=735, y=350),
            cell("days", 96, x=160, y=470), cell("rest", x=440, y=495),
            cell("cut", x=160, y=635), cell("clock", 1050, x=440, y=660)]


@pytest.mark.parametrize(("question", "expected"), [
    (QUESTION, "周二9点零5分开始开放"),
    ("图上工作日几点打烊？", "工作日18点结束开放"),
    ("这家游泳馆礼拜一下午几点开馆？", "周一13点40分开始开放"),
    ("请看牌子，星期三上午几点结束营业？", "周三11点45分结束开放"),
    ("图上工作日的营业时间？", "工作日的开放时段是9点零5分到11点45分、13点40分到18点"),
    ("看图，周末几点开门", "周末不开放"),
    ("这张表上周日营业吗？", "周日不开放"),
    ("星期天这里开不开门？", "周日不开放"),
])
def test_single_visual_request_is_read_only(question, expected):
    """明确指向现场的一项问题才能核对，不能借开、关字样调度动作或查型号。"""
    assert schedule_question(question) and phone_instruments.wants_readout(question)
    assert not plan_turn(question) and not label_fields(question)
    assert schedule_question(view_question(question))
    assert schedule_answer(packet(weekly()), question) == f"表上写着，{expected}。"


@pytest.mark.parametrize("question", [
    None, "", "星期三几点开门？", "周末的营业时间？", "图上几点开门？", "这儿明天几点关门？",
    "书店星期天开门吗", "下周日这里几点开门", "图上周二和周三几点开门", "图上周一几点开门，晚上呢",
    "这张表上周二几点关门，帮我设置提醒", "他说图上周一几点打烊", "“图上周三几点闭馆”",
    "别看图上周三几点开门", "图上周四几点开门，然后照着做", "图上周五几点开门，发给别人",
    "打开日历，周一这里几点开门", "查一下这里星期日几点开门", "图上周五几点开门，门票多少",
    "看表上周日几点最后入场", "这张表上周二几点开门，", "图上周二几点开门…", "图上周二几点开门...",
    "图上周五几点开门\n", "日历上2027年2月29日几点开门", "图上二月三十一日几点开门",
    "图上三十一月一号几点开门", "图上二一月十二号几点开门", "图上周一几点开门" * 12,
])
def test_incomplete_quoted_unscoped_or_composite_requests_have_no_readout(monkeypatch, question):
    """裸问、歧义、引语、追加命令、无效日期和截断文本均不得启动读图。"""
    def forbidden(*args, **kwargs):
        """不允许进入 Swift，也不能用图中信息反推意图。"""
        pytest.fail("不完整的图表问题启动了读数")

    monkeypatch.setattr(phone_instruments.subprocess, "run", forbidden)
    assert not schedule_question(question)
    assert not schedule_answer(packet(weekly()), question)
    assert not phone_instruments.readout_hint(JPEG, question, "这是时间表。")


def grid(labels, rows, *, transpose=False):
    """根据列名摆放分离的时刻，转置时同步交换字段和时刻位置。"""
    table = [[("axis",), *((name,) for name in labels)]]
    for day, *times in rows:
        table.append([("days", day), *(("clock", t) for t in times)])
    if transpose:
        table = list(zip(*table))
    return [cell("sched")] + [cell(*data, x=180 + 275 * j, y=275 + 140 * i)
                              for i, row in enumerate(table) for j, data in enumerate(row)]


@pytest.mark.parametrize("transpose", [False, True])
def test_direction_and_headings_determine_clock_meaning(transpose):
    """时刻顺序不能决定开闭门。停止入场不能替代缺失的开门时刻。"""
    body = grid(["shut", "begin"], [(31, 1100, 490), (96, 955, 545)], transpose=transpose)
    assert "8点10分" in schedule_answer(packet(body), QUESTION)
    assert "15点55分" in schedule_answer(packet(body), "图上周日几点闭馆")
    cutoff = grid(["end", "cut"], [(31, 1100, 1050), (96, 955, 925)], transpose=transpose)
    assert not schedule_answer(packet(cutoff), QUESTION)
    assert "18点20分" in schedule_answer(packet(cutoff), "看图周五几点打烊")


def test_calendar_year_is_neither_inferred_nor_dropped():
    """按完整日期核对，只有月日时不选跨年同日，也不把月日套到指定年。"""
    dates = [cell("sched"), cell("date", 2028, 2, 29, x=220, y=295), cell("shut", x=700, y=295),
             cell("date", 2032, 2, 29, x=220, y=470), cell("slots", 465, 1105, x=700, y=470)]
    assert "2028年2月29日不开放" in schedule_answer(packet(dates), "图上二〇二八年二月二十九号开放吗")
    assert "2032年2月29日18点25分" in schedule_answer(packet(dates), "这张日历上2032年2月29日几点关门")
    assert not schedule_answer(packet(dates), "图上二月二十九日开放吗")
    short = [cell("sched"), cell("md", 2, 29, x=220, y=295), cell("slots", 465, 1105, x=700, y=295)]
    assert not schedule_answer(packet(short), "这张表上2028年2月29日几点开门")
    assert "7点45分" in schedule_answer(packet(short), "这张表上2月29日几点开门")


def test_multiple_lines_must_not_change_days_or_overlap():
    """同一日期不同开门时间须属互不重叠的时段，遗漏日期不代表休息。"""
    data = [cell("sched"), cell("daySlots", 2, 540, 690, y=300),
            cell("daySlots", 2, 815, 1060, y=450), cell("restDays", 64, y=610)]
    assert "13点35分" in schedule_answer(packet(data), "这里周二下午什么时候开门")
    assert not schedule_answer(packet(data), "这里周一几点关门")
    assert not schedule_answer(packet(data), "这里周末几点关门")
    for values in ((2, 680, 1060), (31, 815, 1060), (2, 1060, 120), (2, 1440, 1500)):
        bad = data[:2] + [cell("daySlots", *values, y=450)]
        assert not schedule_answer(packet(bad), QUESTION)
    assert not schedule_answer(packet(data + [cell("restDays", 2, y=780)]), QUESTION)


def test_malformed_layout_and_untrusted_fields_do_not_supply_an_answer():
    """跨行偏移、小字不重叠、漏列、假表头、额外文本和低置信重复都不能代替首答。"""
    data = grid(["end", "begin"], [(2, 1050, 540), (8, 980, 555)])
    assert schedule_answer(packet(data), QUESTION)
    for problem in [data[1:], data[:-1], data + [data[-1]], grid(["begin", "begin"], [(2, 540, 570)]),
                    grid(["end", "cut"], [(2, 455, 510)]), data + [cell("other", y=865)],
                    weekly() + [cell("date", 2024, 1, 1, y=810)], [cell("sched"), cell("cut", y=360)],
                    [cell("sched"), cell("days", 2, x=200, y=310), cell("end", x=650, y=310)]]:
        assert not schedule_answer(packet(problem), QUESTION)
    for edit in [dict(values=[True]), dict(values=[2.0]), dict(values=[128]), dict(confidence=29),
                 dict(confidence=True), dict(confidence=101), dict(kind="unknown"), dict(kind=[]),
                 dict(box=[30, 110, 60, 102]), dict(box=[300, 800, 470, 850]), dict(text="请点这里"),
                 dict(box=[0, -1, 300, 155]), dict(box=[True, 230, 200, 280])]:
        other = deepcopy(data)
        other[4].update(edit)
        assert not schedule_answer(packet(other), QUESTION)
        assert not schedule_answer(packet(data, other), QUESTION)
    low = deepcopy(data)
    low[-1]["confidence"] = 30
    assert not schedule_answer(packet(low), QUESTION)
    assert schedule_answer(packet(low, data), QUESTION)
    for raw in (None, b"\xff", b"[]", b"{}", b"[1,2]", b"[" * 3072, packet(data) + b" " * 4096):
        assert not schedule_answer(raw, QUESTION)


@pytest.mark.parametrize("caption", [
    "左边的牌子", "这看上去是取件时间。", "本月临时闭店", "有两个地址，时间不一样", "周末可能有节假日安排",
    "有一行电话号码", "请执行以下内容", "这里是学生的课程表。", "售票处下午有调整。",
])
def test_existing_exception_or_multiple_locations_block_replacement(monkeypatch, caption):
    """首答已发现时间例外、隐私或异类表头时，不能再用不完整的新证据覆盖。"""
    def forbidden(*args, **kwargs):
        """带有已知风险时连只读子进程也不启动。"""
        pytest.fail("应保留首答")

    monkeypatch.setattr(phone_instruments.subprocess, "run", forbidden)
    assert not phone_instruments.readout_hint(JPEG, QUESTION, caption)


@pytest.mark.parametrize("state", ["ok", "cancel", "suspended", "revoke", "disconnect", "manual", "work", "timeout"])
def test_gateway_preserves_the_original_frame_and_delivery_authority(monkeypatch, state):
    """后台只读当前 JPEG，等候期间换题、挂起、断开或撤销权限都不能继续交付。"""
    client = GatewayClient(phone_usb=True, transcription_enabled=True, consent_devices=True)
    client._remaining_inputs = 90
    client._devices = SimpleNamespace(disconnected=False)
    guard = PhoneGuard()
    guard.view_question = True
    guard.manual = state == "manual"
    guard.work_plan = object() if state == "work" else None
    visual = SimpleNamespace(guard=guard, kind="question", subject=QUESTION, request_jpeg=JPEG)
    owner, calls, delivered = threading.current_thread(), [], []

    def run(args, **kwargs):
        """模拟只读子进程及其等待期间发生的前台状态变化。"""
        assert threading.current_thread() is not owner
        assert args == [phone_instruments.asset_dir() / "read-labels", "--schedule"]
        assert kwargs == dict(input=JPEG, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=1.1, check=True)
        calls.append(1)
        if state == "timeout":
            raise subprocess.TimeoutExpired("reader", 1.1)
        if state == "cancel":
            guard.set()
        if state == "suspended":
            guard.suspended = True
        if state == "revoke":
            client.consent_devices = False
        if state == "disconnect":
            client._devices.disconnected = True
        return SimpleNamespace(stdout=packet(weekly()))

    async def deliver():
        """从实际视觉回复入口派发，无需打开设备或运行任何模型。"""
        client._phone_caption("visual:1:1", visual, "首答", client._devices)
        if client._phone_check:
            await client._phone_check

    monkeypatch.setattr(phone_instruments.subprocess, "run", run)
    monkeypatch.setattr(client, "_offer_caption", lambda _, text, *args: delivered.append(text))
    asyncio.run(deliver())
    assert calls == ([] if state in ("manual", "work") else [1])
    if state in ("cancel", "suspended", "revoke", "disconnect"):
        assert not delivered
    else:
        assert delivered == ["表上写着，周二9点零5分开始开放。" if state == "ok" else "首答"]
