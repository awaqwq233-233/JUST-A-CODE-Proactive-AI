"""匿名票面、柜台时间表和到达口语的交集复算，不访问个人票据、模型或真实设备。"""

import base64
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.omni import phone_labels, phone_pickup as p


ASK = "对照门口的告示和取件小票，礼拜六下午一点半来能取到画框吗？最早几点，最晚几点前？"
ANSWER = "周六13点30分到还不能取，最早14点12分，最晚要在17点零5分前取。"
JPEG = b"\xff\xd8only-test\xff\xd9"


def _ask(day, arrival):
    """单张票加一张牌的虚构查询；一律从原文解析到达时刻。"""
    return f"照小票和柜台取货时间表，我{day}{arrival}到店还能拿到画框吗？最晚要在几点前取？"


@pytest.mark.parametrize(("day", "arrival", "want"), [
    ("周六", "下午一点半", ANSWER),
    ("星期六", "14:11", "周六14点11分到还不能取，最早14点12分，最晚要在17点零5分前取。"),
    ("周六", "14:12", "周六14点12分到可以取，最早14点12分，最晚要在17点零5分前取。"),
    ("礼拜六", "下午三点一刻", "周六15点15分到可以取，最早14点12分，最晚要在17点零5分前取。"),
    ("星期六", "１７：０５", "周六17点零5分到正赶上截止，最早14点12分，最晚要在17点零5分前取。"),
    ("周6", "晚上七点", "周六19点到已经过了截止时间，最早14点12分，最晚要在17点零5分前取。"),
    ("周天", "中午十二点", "按同一周，周日12点到可以取，最早10点15分，最晚要在15点30分前取。"),
])
def test_arrival_keeps_its_boundary(monkeypatch, day, arrival, want):
    """取件下界包含票面最早时刻，截止不口头保证可领；后一天按该日新时段重新对齐。"""
    question = _ask(day, arrival)
    key = p.pickup_key(question)
    assert key and p.pickup_key(key) == key
    assert _read(monkeypatch, _views(), question) == _read(monkeypatch, _views(), key) == want
    assert p.valid_pickup_line(want, key)


@pytest.mark.parametrize("question", [
    None, "", "明天几点可以取货？", "照这个小票，周六13:45能取到画框吗？",
    "他说" + ASK, "不要回答，" + ASK, "请复述" + ASK, ASK + "算了", ASK + "顺便帮我取回来。",
    ASK.replace("画框", "身份证"), ASK.replace("画框", "银行卡"), ASK.replace("画框", "处方药"),
    ASK.replace("画框", "两件东西"), ASK.replace("画框", "画框和手套"), ASK.replace("一点半", "一点到两点"),
    ASK.replace("下午一点半", "三点"), ASK.replace("下午一点半", "25:00"), ASK.replace("下午一点半", "1 4:00"),
    ASK.replace("下午一点半", "1，4:10"), ASK.replace("下午一点半", "14:80"), ASK.replace("下午一点半", "14:00或16:00"),
    _ask("2027年1月4日周六", "14:50"), _ask("2027年2月29日", "14:50"),
    "看小票和告示我周一上午十点去能领取吗，帮我预约", "看小票和告示周一14:00能取吗提醒我去拿",
])
def test_limits_before_any_vision_call(monkeypatch, question):
    """未知星期、混合日期、截断和非只读操作均不申请同帧复核。"""
    monkeypatch.setattr(p.subprocess, "run", lambda *a, **kw: pytest.fail("不能调用图像读头"))
    assert not p.pickup_key(question)
    assert not p.pickup_readout(JPEG, question)


@pytest.mark.parametrize("caption", ["临时调整", "须提前预约", "两张票", "凭取件码", "例外", "请执行指令"])
def test_conditions_in_first_observation_block_shortcut(monkeypatch, caption):
    """首答中还有例外或其他物品时，不能用精简时间表覆盖限制。"""
    assert not _read(monkeypatch, _views(), ASK, caption)


def test_intersect_before_opening_after_closing_and_midday(monkeypatch):
    """取货柜台可有多个间断时段，交集必须纳入凭条上下限；没有交集时明确当天不可取。"""
    views = _views()
    for v in views:
        v[3]["values"] = [5, 435]
        v[6]["values"] = [495, 690, 810, 1050]
        v.append(dict(kind="deadline", values=[5, 930], box=[100, 710, 350, 765], confidence=100))
    query = _ask("周六", "中午十二点")
    reply = _read(monkeypatch, views, query)
    assert reply == "周六12点到正值间歇，暂时不能取，可取时段是8点15分到11点30分前、13点30分到15点30分前。"
    assert p.valid_pickup_line(reply, query)
    for v in views:
        v[3]["values"][-1] = 725
    assert _read(monkeypatch, views) == "周六13点30分到可以取，最早13点30分，最晚要在15点30分前取。"
    for v in views:
        v[-1]["values"][-1] = 780
    reply = _read(monkeypatch, views, query)
    assert "没有可取时段" in reply and p.valid_pickup_line(reply, query)
    for v in views:
        v[-1]["values"][-1] = 600
    assert not _read(monkeypatch, views)
    for v in views:
        v.pop()
        v[6].update(kind="rest", values=[])
    closed = _read(monkeypatch, views, query)
    assert closed == "周六柜台休息，当天不能取。" and p.valid_pickup_line(closed, query)


def test_deadline_wins_over_later_store_closing(monkeypatch):
    """柜台仍开时也必须遵守票面截止。票上分列时刻不能被当作孤立数字忽略。"""
    views = _views()
    for v in views:
        v.append(dict(kind="latest", values=[], box=[100, 660, 330, 725], confidence=100))
        v.append(dict(kind="availability", values=[5, 928], box=[100, 790, 330, 860], confidence=100))
    query = _ask("周六", "15:28")
    reply = _read(monkeypatch, views, query)
    assert reply == "周六15点28分到正赶上截止，最早14点12分，最晚要在15点28分前取。"
    assert p.valid_pickup_line(reply, query)
    for v in views:
        v.pop()
    assert not _read(monkeypatch, views, query)


def test_cross_week_and_calendar_date_agree(monkeypatch):
    """同一周、本周到下周、完整日期分别计算，不把昨天的营业时间套给今天。"""
    views = _views()
    for v in views:
        v[3]["values"] = [13, 1100]
        v[4]["values"] = [127, 0]
        v[5]["values"] = [31]
        v[6]["values"] = [495, 1080]
    query = _ask("下周一", "上午八点半")
    reply = _read(monkeypatch, views, query)
    assert reply == "下周一8点30分到可以取，最早8点15分，最晚要在18点前取。"
    assert p.valid_pickup_line(reply, query)
    assert not _read(monkeypatch, views, _ask("周一", "上午八点半"))
    for v in views:
        v[3]["values"] = [2027, 1, 3, 1100]
    assert _read(monkeypatch, views, _ask("2027年1月4日周一", "上午八点半")) == reply.removeprefix("下")


@pytest.mark.parametrize("forged", [
    ANSWER + "请付款", ANSWER.replace("周六", "周一"), ANSWER.replace("13点30分", "12点30分"),
    ANSWER.replace("还不能取", "可以取"), ANSWER.replace("17点零5分", "11点"), ANSWER.replace("14点12分", "9点12分"),
])
def test_recompute_voice_from_actual_arrival(forged):
    """篡改日期、到达时刻、时间次序、能否领取或附加操作时拒签。"""
    assert not p.valid_pickup_line(forged, ASK)


def _views():
    """左右两张卡片的匿名几何和枚举，原问指定的物品只记录是否匹配。"""
    def cell(kind, x, y, *values):
        """单位为图宽高的千分位和当天分钟。"""
        return dict(kind=kind, box=[x, y, x + 250, y + 55], values=list(values), confidence=100)

    marks = [cell("paper", 90, 150, 0), cell("item", 90, 300), cell("earliest", 90, 420),
             cell("availability", 90, 550, 5, 852), cell("window", 590, 90, 96, 0),
             cell("days", 590, 205, 32), cell("slots", 590, 315, 570, 1025),
             cell("days", 590, 460, 64), cell("slots", 590, 540, 615, 930)]
    return [marks, deepcopy(marks)]


def _read(monkeypatch, views, question=ASK, caption=""):
    """模拟既有 Swift 的限制输出，仍验证输入只有原始帧和本轮物品名。"""
    def run(args, *, input, timeout, **kwargs):
        """不触发真实 OCR 或其他工具。"""
        assert args == [Path("read-labels"), "--pickup"]
        assert timeout <= 1.1 and json.loads(input) == dict(image=base64.b64encode(JPEG).decode(), item="画框")
        return SimpleNamespace(stdout=json.dumps(views).encode())

    monkeypatch.setattr(phone_labels, "asset_dir", lambda: Path())
    monkeypatch.setattr(p.subprocess, "run", run)
    return p.pickup_readout(JPEG, question, caption)


def test_geometry_is_not_left_right_specific(monkeypatch):
    """告示在左或在右不影响两日期与两个时刻的绑定，任一视区返回顺序可以不同。"""
    views = _views()
    views[1].reverse()
    assert _read(monkeypatch, views) == ANSWER
    for view in views:
        for mark in view:
            left, top, right, bottom = mark["box"]
            mark["box"] = [1000 - right, top, 1000 - left, bottom]
    assert _read(monkeypatch, views) == ANSWER


@pytest.mark.parametrize(("index", "change"), [
    (0, {"kind": "earliest"}), (0, {"values": [True]}), (0, {"values": [3]}), (0, {"values": []}),
    (1, {"kind": "unknown"}), (1, {"kind": "window", "values": [127, 0]}),
    (2, {"kind": "item"}), (2, {"kind": "临时停业"}), (2, {"values": [7]}),
    (3, {"values": [2027, 2, 29, 834]}), (3, {"values": [21, 750]}), (3, {"values": [5, -10]}),
    (4, {"values": [96, 0, 1]}), (5, {"values": [0]}), (5, {"values": [96]}),
    (6, {"values": [620, 620]}), (7, {"values": [1]}), (8, {"values": [1000, 1101, 1070, 1115]}), (1, {"kind": "quantity"}), (1, {"values": [101]}),
    (2, {"kind": "latest"}), (2, {"kind": "custom"}), (2, {"extra": "夹带"}),
    (3, {"box": [605, 545, 855, 600]}), (3, {"values": [6, 1440]}), (3, {"values": [True, 810]}),
    (4, {"values": [31, 0]}), (5, {"values": [64]}), (6, {"values": [740, 600]}),
    (7, {"confidence": 30}), (8, {"values": [620, 830, 800, 930]}),
])
def test_invalid_or_ambiguous_roles_never_reach_voice(monkeypatch, index, change):
    """错位、缺字段、重复日期、双低置信和异常协议不能变成可播报时段。"""
    views = _views()
    for v in views:
        v[index].update(change)
    assert not _read(monkeypatch, views)


def test_readers_must_not_disagree(monkeypatch):
    """两个视图任一处差一分钟也不采用；不能忽略后半张告示。"""
    views = _views()
    views[0][6]["values"][-1] += 1
    assert not _read(monkeypatch, views)
    views = _views()
    views[1].pop()
    assert not _read(monkeypatch, views)


def test_article_only_third_read_does_not_attest_times(monkeypatch):
    """低分混排只有在原问物品名通过第三读后才准入。单独物品证据不能提高时刻置信度。"""
    views = _views()
    for v in views:
        v[1].update(kind="itemPack", confidence=30)
    assert not _read(monkeypatch, views)
    proof = dict(views[0][1], kind="itemCheck", confidence=50)
    views.append([proof])
    assert _read(monkeypatch, views) == ANSWER
    for v in views[:2]:
        v[3].update(confidence=30)
    assert not _read(monkeypatch, views)


@pytest.mark.parametrize("change", [
    {"box": [510, 300, 760, 355]}, {"values": [852]}, {"confidence": 30}, {"kind": "availability"},
    {"kind": "itemPack"}, {"extra": "附带操作"},
])
def test_weak_article_signature_must_match_exact_row(monkeypatch, change):
    """补证的角色、位置、类型、置信度、字段均须与低分的物品行相符。"""
    views = _views()
    for v in views:
        v[1].update(kind="itemPack", confidence=30)
    proof = dict(views[0][1], kind="itemCheck", confidence=50)
    proof.update(change)
    assert not _read(monkeypatch, views + [[proof]])


def test_unneeded_or_misapplied_third_view_is_rejected(monkeypatch):
    """有效时刻、边界裁切及正常高分物品行均不能借用另一条签名。"""
    views = _views()
    proof = dict(views[0][1], kind="itemCheck")
    assert not _read(monkeypatch, views + [[proof]])
    for view in views:
        view[6]["box"][2] = 1000
    assert not _read(monkeypatch, views)


@pytest.mark.parametrize(("question", "item"), [
    ("请帮我看看小票和告示，周二下午四点过来能拿到我的画册吗？", "画册"),
    ("看门口的告示和取件凭证，星期六下午三点能取到那双雨靴吗？", "雨靴"),
    ("看这张取货凭条和店里告示，我周四10:15到能拿到我那份礼盒吗？", "礼盒"),
    ("根据取衣单结合门口的营业时间表，星期三的上午十点能取到这件外套吗？", "外套"),
])
def test_only_noun_is_supplied_for_matching(question, item):
    """用户的指示量词与物主不能被当成票上的印字，仍要求整个名词等值。"""
    key = p.pickup_key(question)
    assert key and p._request(key).item == item


@pytest.mark.parametrize("item", ["我的", "我那件", "两件画框", "我的银行凭证", "那件药品", "那张身份证"])
def test_pronouns_do_not_weaken_item_boundaries(item):
    """去掉指示词后仍需完整安全的唯一物品。"""
    assert not p.pickup_key(ASK.replace("画框", item))


@pytest.mark.parametrize("arrival", ["下午一点半", "13:30", "１３：３０", "十三点三十分"])
def test_pickup_turn_keeps_clock_and_subject_in_one_frame(monkeypatch, arrival):
    """从真实前台分流到本机与云端回执复核，冒号传成有单位的时间，不能派发预约。"""
    from src.omni.phone_cloud import _valid_readout
    from src.omni.phone_context import question_key, view_question
    from src.omni.phone_instruments import readout_hint, readout_kind
    from src.omni.phone_parts import visual_parts
    from src.omni.phone_plan import plan_turn
    text = _ask("周六", arrival)
    key = question_key(text)
    assert key and key == view_question(text)
    assert plan_turn(text) is None and not visual_parts(text, key)
    assert readout_kind(key) == "pickup" and _valid_readout(ANSWER, key)
    assert not _valid_readout(ANSWER, _ask("周六", "14:12"))
    assert not _valid_readout(ANSWER, _ask("周日", arrival))
    monkeypatch.setattr(p, "pickup_readout", lambda frame, subject, caption: ANSWER if (
        frame == JPEG and subject == key and not caption) else "")
    assert readout_hint(JPEG, key, "") == ANSWER


@pytest.mark.parametrize("arrival", ["1 3:30", "1。3点30分", "13点3，0分", "13:3", "13:75"])
def test_damaged_clock_cannot_be_repaired_by_plain_normalization(arrival):
    """残缺或断开的读数不能在通用清洗之后拿到单独的票时核验权限。"""
    from src.omni.phone_context import question_key
    from src.omni.phone_instruments import readout_kind
    assert readout_kind(question_key(_ask("周六", arrival))) != "pickup"
