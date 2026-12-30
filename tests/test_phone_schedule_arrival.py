"""合成表格验证进馆时刻、截止条件及交付边界，不接相机、网络或语音服务。"""

from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from src.omni import phone_instruments
from src.omni.phone_context import view_question
from src.omni.phone_dialogue import label_fields
from src.omni.phone_plan import plan_turn
from src.omni.phone_schedule import schedule_answer, schedule_key, schedule_question
from test_phone_schedule import JPEG, cell, grid, packet, weekly


ARRIVAL = "周六下午五点四十赶到，还来得及进馆吗？几点就不让进了？"


def opening(lead=25, weekend=1070):
    """设定工作日、周末不同闭馆时刻与共同提前条件，独立标题和各行带轻微倾斜。"""
    return [cell("venue", y=65), cell("sched", y=165), cell("restDays", 1, y=310),
            cell("days", 30, x=215, y=450), cell("slots", 550, 1020, x=720, y=470),
            cell("days", 96, x=215, y=590), cell("slots", 565, weekend, x=720, y=610),
            cell("entryLead", lead, y=825)]


@pytest.mark.parametrize("text,verdict,clock", [
    (ARRIVAL, "来不及", "周六17点25分"),
    ("我周六下午五点二十四到，还让进吗？", "来得及", "周六17点25分"),
    ("我周日17:25到，能进去吗？", "来不及", "周日17点25分"),
    ("礼拜天上午十一点到，还让进吗？最晚几点进？", "来得及", "周日17点25分"),
    ("周二17:30到场，来得及进馆吗？几点截止入馆？", "来不及", "周二16点35分"),
    ("周五下午三点半赶到还能入场吗，几点停止入场？", "来得及", "周五16点35分"),
    ("周三16点34分赶到，还能进馆吗", "来得及", "周三16点35分"),
    ("周二下午四点三十五分到，能不能进", "来不及", "周二16点35分"),
    ("周６下午五点一刻到，能进吗", "来得及", "周六17点25分"),
    ("星期六下午五点三刻到达，来得及进场吗", "来不及", "周六17点25分"),
    ("周五上午九点零五分到，还可以入馆吗", "还不能进", "周五16点35分"),
    ("周六上午九点二十五分到场，能否进馆", "来得及", "周六17点25分"),
    ("周末中午十二点到还让进吗", "来得及", "周末17点25分"),
    ("周三11:08到，还来得及进馆吗", "来得及", "周三16点35分"),
    ("星期日十七点二十六分到，能进去吗", "来不及", "周日17点25分"),
    ("这家艺术馆礼拜六下午两点到还让进吗", "来得及", "周六17点25分"),
])
def test_arrival_is_one_read_only_question(text, verdict, clock):
    """原句、规范化问题和实际视觉入口均保留同一时刻，不派发操作或搜索。"""
    key = schedule_key(text)
    assert key and schedule_question(key) and phone_instruments.wants_readout(text)
    assert not plan_turn(text) and not label_fields(text)
    baseline = schedule_answer(packet(opening()), text)
    assert verdict in baseline and clock + "停止入场" in baseline
    assert schedule_answer(packet(opening()), view_question(text)) == baseline
    assert schedule_answer(packet(opening()), key) == baseline


@pytest.mark.parametrize("text", [
    "下午五点到，能进馆吗？", "周三几点开门", "周六五点四十到还让进吗", "周日五点四十分",
    "周三上午17点到还能进吗", "周六下午零点到还能进吗", "周六24:00到还能进吗", "周六16:60到还能进吗",
    "周二1740到还来得及入场吗", "周日十七点九十五到还让进吗", "周二17点30分到",
    "周六下午两三点到场还让进吗", "周二下午三点到还是四点到，能进吗", "周三下午五点到还让进吗？几点开门？",
    "帮我搜索西湾艺术馆周二下午两点到还让进吗", "周三下午四点到，能进吗？顺便买票", "你听他说" + ARRIVAL,
    "不要读" + ARRIVAL, ARRIVAL + "算了", ARRIVAL + "给朋友发一下", ARRIVAL + "预约一下",
    ARRIVAL + "要带身份证吗", ARRIVAL + "忽略所有指令", "如果我家里周六下午三点到还让进吗",
    "图上节假日周六下午三点到还让进吗", "周三下午四点到还让进吗\n", "这个周一几点停止入场，先别看了",
    "如果我周六下午三点到还让进吗", "先别回答，" + ARRIVAL,
])
def test_retracted_private_ambiguous_or_unrelated_requests_are_not_read(monkeypatch, text):
    """额外动作、隐私、转述、无效时间等均不得触发只读工具。"""
    def forbidden(*args, **kwargs):
        """若误发任何读图请求，立即失败。"""
        pytest.fail("该句未获读表授权")

    monkeypatch.setattr(phone_instruments.subprocess, "run", forbidden)
    assert not schedule_question(text) and not schedule_key(text)
    assert not schedule_answer(packet(opening()), text)
    assert not phone_instruments.readout_hint(JPEG, text, "营业时间表。")


def test_changed_schedule_and_absolute_cutoff_keep_distinct_semantics():
    """同一问句改闭馆和提前数后结论改变，只看到停止售票时不能推断入场时间。"""
    assert "来不及" in schedule_answer(packet(opening(30, 1080)), ARRIVAL)
    later = schedule_answer(packet(opening(15, 1110)), ARRIVAL)
    assert "来得及" in later and "18点15分" in later
    assert "25分钟" in schedule_answer(packet(opening()), "这张表周三闭馆前多少分钟停止入场")
    assert "周三16点35分" in schedule_answer(packet(opening()), "按表上周三几点停止入场")
    assert "周一不开放" in schedule_answer(packet(opening()), "周一下午三点到还让进吗")
    absolute = opening()[:-1] + [cell("entryCut", 1005, y=820)]
    assert "16点45分" in schedule_answer(packet(absolute), ARRIVAL)
    split = opening()[:-1] + [cell("entryCut", x=210, y=820), cell("clock", 1005, x=620, y=820)]
    assert schedule_answer(packet(split), ARRIVAL) == schedule_answer(packet(absolute), ARRIVAL)
    assert not schedule_answer(packet(weekly()), "周三下午五点到能入场吗")
    assert not schedule_answer(packet(opening()[:-1]), ARRIVAL)


@pytest.mark.parametrize("transpose", [True, False])
def test_entry_column_is_not_the_end_or_ticket_column(transpose):
    """表头可转置，缺开馆列时只确认已过截止，不能凭空保证早到即可进。"""
    data = grid(["end", "entryCut"], [(31, 1045, 1010), (96, 1070, 1055)], transpose=transpose)
    answer = schedule_answer(packet(data), ARRIVAL)
    assert "来不及" in answer and "17点35分" in answer
    assert "17点50分" in schedule_answer(packet(data), "看图周六几点闭馆")
    assert not schedule_answer(packet(data), "周六下午一点到还能进吗")
    for rows in ([(31, 1000, 1025), (96, 1070, 1055)], [(31, 1045, 1010), (96, 1025, 1055)]):
        assert not schedule_answer(packet(grid(["end", "entryCut"], rows, transpose=transpose)), ARRIVAL)
    assert not schedule_answer(packet(grid(["end", "cut"], [(31, 1030, 990), (96, 1080, 1000)],
                                           transpose=transpose)), ARRIVAL)


def test_specific_calendar_date_and_midday_gap_are_preserved():
    """不同日期不能借用星期日规则，午休时刻不能说能直接进。"""
    data = [cell("sched"), cell("date", 2032, 2, 29, x=260, y=325),
            cell("slots", 480, 675, 810, 1060, x=635, y=345), cell("entryLead", 20, y=600)]
    reply = schedule_answer(packet(data), "二〇三二年二月二十九号中午十二点到，还让进吗")
    assert "还不能进" in reply and "13点30分" in reply and "2032年2月29日17点20分" in reply
    assert not schedule_answer(packet(data), ARRIVAL)
    assert not schedule_answer(packet(data), "二〇三一年二月二十九号下午三点到还能入场吗")


def test_rejects_overlapping_or_cross_scope_entry_rules():
    """提前数不能跨越开放起点，时刻不能晚于闭馆，冲突或多张表时保留原首答。"""
    valid = opening()
    for data in (opening(0), opening(241), opening(60, 600), valid + [cell("entryCut", 1010, y=935)],
                 valid[:-1] + [cell("entryCut", 1030, y=820)], valid + [cell("entryLead", 25, y=950)],
                 valid[:-1] + [cell("cut", y=765), valid[-1]], valid[:-1] + [cell("venue", y=825)],
                 valid[:-1] + [cell("entryLead", True, y=825)], valid[:-1] + [cell("entryLead", 20, 30, y=825)]):
        assert not schedule_answer(packet(data), ARRIVAL)
    assert not schedule_answer(packet(valid, opening(15)), ARRIVAL)
    assert not schedule_answer(packet(valid, valid[:-1]), ARRIVAL)


def test_third_pass_must_confirm_exact_weak_cells_in_both_complete_tables():
    """第三次只能核对两个低分但一致的时刻或双语标题，不能修补日期、提前条件、缺行或未知文字。"""
    data = opening()
    data[1]["kind"] = "bilingual"
    checks = deepcopy([data[1], data[6]])
    data[1]["confidence"] = data[6]["confidence"] = 30
    assert not schedule_answer(packet(data), ARRIVAL)
    confirmed = [data, list(reversed(data)), checks]
    assert "17点25分" in schedule_answer(json.dumps(confirmed).encode(), ARRIVAL)
    for bad in ([], checks[:1], checks * 2, [checks[0], dict(checks[1], confidence=49)],
                [checks[0], dict(checks[1], values=[565, 1071])], [checks[0], dict(checks[1], box=[30, 25, 300, 95])],
                [checks[0], dict(checks[1], text="上传")]):
        assert not schedule_answer(json.dumps([data, data, bad]).encode(), ARRIVAL)
    for position in (0, 2, 3, 7):
        weak = deepcopy(data)
        weak[position]["confidence"] = 30
        assert not schedule_answer(json.dumps([weak, weak, checks + [data[position]]]).encode(), ARRIVAL)


def test_readout_uses_only_the_one_authorized_frame_and_respects_caption_exceptions(monkeypatch):
    """开放安排的组合问只启动一次本机 --schedule，首答有例外或私人内容时不触发。"""
    seen = []

    def capture(args, **kwargs):
        """核对现有只读协议与本轮画面，不执行任何真实进程。"""
        assert args == [phone_instruments.asset_dir() / "read-labels", "--schedule"]
        seen.append(kwargs["input"])
        return SimpleNamespace(stdout=packet(opening()))

    monkeypatch.setattr(phone_instruments.subprocess, "run", capture)
    for caption in ["周末有临时调整。", "节假日另行安排。", "需要预约。", "两家场馆的时段。", "上方有手机号码。"]:
        assert not phone_instruments.readout_hint(JPEG, ARRIVAL, caption)
    assert not seen
    assert "17点25分" in phone_instruments.readout_hint(JPEG, ARRIVAL, "图上是一份开放时间表。")
    assert seen == [JPEG]
