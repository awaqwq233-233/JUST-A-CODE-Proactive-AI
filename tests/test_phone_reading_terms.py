"""口语读数的原文绑定、最少授权与两端回执。仅使用合成的本机状态。"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.omni.phone_plan import plan_turn
from src.tools import phone_status as status
from src.tools.phone_current_reading import current_reading
from src.tools.phone_measures import scoped_reading
from src.tools.phone_readings import read_fields
from test_phone_followups import bench
from test_phone_weather import network


@pytest.mark.parametrize("host", ["我的笔记本", "这台机子", "本机", "我手边这台 Mac"])
@pytest.mark.parametrize("verb", ["劳驾瞧瞧", "麻烦您瞄一眼", "请帮我读读"])
@pytest.mark.parametrize("subject, field, metric", [
    ("处理器吃了几成", "cpu", "CPU占用率"),
    ("内存能用的还有多少", "memory", "可用内存"),
    ("启动卷空余空间有多大", "disk", "系统盘可用空间"),
    ("自打启动到此刻跑了几个钟头", "boot", "开机到现在有多少小时"),
    ("电量到了七十五了吗", "battery", "电量是否达到百分之75"),
])
def test_subject_metric_and_question_can_move(host, verb, subject, field, metric):
    """同一条问题中的主语、动词和指标可以换位，提示的其他指标或伪造数字都不能获签。"""
    expected = "查一下本机" + metric
    for text in (verb + host + subject, host + subject + "，你" + verb, verb + subject + "说的是" + host):
        suggestion = SimpleNamespace(source=text, topic="weather", fields=("process_cpu",), value="84")
        assert current_reading(text, suggestion) == (expected, (field,))
        assert current_reading(text, SimpleNamespace(source="不是这句话")) is None
        assert read_fields(expected) == (field,)
        plan = plan_turn(text)
        assert plan and plan.kind == "system" and plan.scope == (field,)
        assert not (plan.background or plan.view or plan.lookup or plan.fields)


@pytest.mark.parametrize("question, metric", [
    ("我手表好像快了，照笔记本上的时间报个时吧", "时间"),
    ("瞧瞧系统时钟，今天是几号，我得填表", "日期"),
    ("这台笔记本正在充电吗，还是靠电池供电", "接着电源吗"),
    ("我接上线有一会了，我电脑电池现在真在充吗", "正在充电吗"),
    ("这台机器有十六个G的启动卷可用空间不", "系统盘可用空间是否达到16G"),
    ("这台电脑的 CPU、内存现在各占几成", "CPU占用率和内存占用率"),
    ("我担心突然出声，电脑静音了没", "是否静音"),
    ("本机内存压力现在啥颜色，瞅瞅", "内存压力"),
    ("麻烦瞄一下这台电脑跑了多少个进程", "进程总数"),
    ("我这里刚整理了文件，电脑的系统卷还空了几吉呢", "系统盘可用空间"),
    ("我马上要开会，本机的蓝牙是开的还是关的", "蓝牙开着吗"),
    ("看看电脑识别出来有外接显示器吗", "是否接了外接显示器"),
    ("这台电脑现在的内存还能拨出四个G吗", "可用内存是否达到4G"),
    ("本机现在的CPU和内存的使用率相比，哪一个高", "CPU占用率和内存占用率哪个高"),
])
def test_complete_question_retains_metric_and_scope(question, metric):
    """说明、提问位置和标点不改变本次要求的读数范围。"""
    canonical = "查一下本机" + metric
    fields = read_fields(canonical)
    assert fields
    assert current_reading(question) == current_reading(question.replace("，", "")) == (canonical, fields)


@pytest.mark.parametrize("side", [
    "我自己正看", "我自己在看", "我正在自己读", "我跟我自己说", "我听说", "我没想查",
    "我才读到", "我刚刚看了", "我没问", "我正核实", "我没有说", "重启这台电脑之后",
    "我是说以后再说", "帮我接电后", "接上电源再", "压缩文件以后", "给我演示如何查",
])
@pytest.mark.parametrize("body", ["本机那颗处理器现在用了几成", "这台电脑电量达到六十了没"])
def test_private_speech_or_an_operation_never_becomes_a_background_clause(side, body):
    """识别原说话人、操作和否定，不把尾部的合法状态词当成完整授权。"""
    text = side + body
    assert current_reading(text, SimpleNamespace(source=text, topic="system")) is None
    plan = plan_turn(text)
    assert not plan or plan.kind != "system"


@pytest.mark.parametrize("query", [
    "我手表快了，电脑电量还有几成", "是不是内存够用，系统时钟顺便核实",
    "读一下这台电脑的现用内存，不", "要不要接入电脑的外接屏幕", "我想知道如何帮我看看本机电量",
    "看看这台笔记本电量到了6 5了吗", "电脑电量到一百二十了没有", "本机处理器用到四十了吗",
    "本机电池健康度达到八十了没有", "我电脑内存用量超过十一了吗", "读本机内存占用率超过8G了吗",
    "电脑电量过了八十并且内存有没有超过八个G", "系统时钟的蓝牙现在是开的吗",
    "本机电量到七十没，现在给我调一下音量", "瞄一眼本机电量到七十没，算了",
    "看看电脑识别出哪一个外接屏幕", "我瞅这台笔记本外接显示器牌子应该是啥",
])
def test_ambiguous_numeric_or_authorization_never_widens(query):
    """数字、单位、能力和主机必须明确，缺项、改口、联网或第二项命令均不得越权。"""
    assert current_reading(query) is None
    turn = plan_turn(query)
    assert not turn or turn.kind != "system"


@pytest.mark.parametrize("utterance, required, excluded", [
    ("本机运存吃掉超过二十一个G了吗", "高于21G", "可用"),
    ("本机运存吃掉超过21个GiB了吗", "高于21GIB", "可用"),
    ("这台电脑运存现在用量到45个G了吗", "低于45G", "可用"),
    ("我电脑内存已用量是否超过45GB", "高于45GB", "可用"),
    ("本机内存用量有没有超过四十四个G", "接近44G", "可用"),
    ("这台笔记本还可以用的内存超过12G吗", "低于12G", "已用量"),
])
def test_live_path_uses_the_requested_quantity_and_unit(bench, utterance, required, excluded):
    """合成总量 48 GiB，空闲 4 GiB，可用 11 GiB。用同一份采样检查二进制和十进制阈值。"""
    text, fields = current_reading(utterance)
    assert fields == read_fields(text) == ("memory",)
    with pytest.raises(ValueError):
        scoped_reading(("cpu",), text, require_match=True)
    reply = bench.issue(utterance)
    assert reply.status == "completed" and required in reply.local and excluded not in reply.local
    assert bench.reads == ["memory"] and not bench.jobs


def test_used_capacity_does_not_guess_from_a_partial_sample(monkeypatch):
    """部分回执只有活跃和有线页时，不能称为含缓存的已用量或直接比较阈值。"""
    monkeypatch.setattr(status, "get_system_info", Mock(return_value="内存：活跃与有线页合计约 9.0 GiB / 共 16.0 GiB"))
    monkeypatch.setattr(status, "_load_snapshot", Mock(return_value=""))
    question, fields = current_reading("本机内存已用量超过8G了吗")
    reply = status.read_requested(fields, question)
    assert reply.status == "partial" and "活跃和有线内存" in reply.answer
    assert all(part not in reply.answer for part in ("高于", "低于", "含缓存", "估算可用"))


def test_capacity_and_fit_are_separate_questions(bench):
    """同一字节边界上先核实剩余容量，再核实文件能否放下，不给单纯容量问题加文件操作。"""
    capacity = bench.issue("这台机子现在数据盘还有四十一个G的空间不")
    assert "正好等于41G" in capacity.local and "文件" not in capacity.local
    fit = bench.issue("现在我这台电脑硬盘放得下一个41G的文件吗")
    assert "文件大小" in fit.local and "正好够" in fit.local and not bench.jobs


@pytest.mark.parametrize("activity, question, asset, field", [
    ("压缩文件之前", "先报下电脑能用的内存还有几吉", "文件", "memory"),
    ("编辑照片前", "只瞅瞅我电脑还有几成电", "照片", "battery"),
    ("整理资料之前", "先核对一下电脑的当前时间", "资料", "time"),
])
def test_only_a_deferred_activity_can_be_removed(activity, question, asset, field):
    """首尾必须是同一对象，中间不得夹带操作，真实计划也不能带上原始材料。"""
    body = activity + question
    suffix = asset + "先放着"
    plan = plan_turn(body + "，" + suffix + "。")
    assert plan and plan.kind == "system" and plan.scope == (field,)
    assert asset not in plan.text and not plan.fields and not plan.background
    for text in (body, body + "视频先放着", body + "再删掉资料" + suffix, body + suffix + "算了"):
        assert current_reading(text) is None
        other = plan_turn(text)
        assert not other or other.kind != "system"
