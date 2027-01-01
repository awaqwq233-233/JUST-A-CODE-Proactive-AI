"""离线验证本机短答与报告共用同次证据，设备、时钟和系统工具使用固定替身。"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.brain.agent import phone_jobs
from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import receipt, spoken_units
from src.omni.phone_spoken import local_parts
from src.tools import phone_device as device, phone_status as status
from src.tools.phone_followups import followup, status_context


_BATTERY = "电池电量：72%（已接入电源）"
_MEMORY = "内存：共 32.0 GiB，估算可用约 10.25 GiB，其中空闲约 8.00 GiB"
_DISK = f"磁盘字节数 {128 * 1024**3} {70 * 1024**3} {40 * 1024**3}"


@pytest.fixture(autouse=True)
def readings(monkeypatch):
    """没有替身的读取立即失败。估算可用大于空闲，保留空间不计入已用或可用。"""
    data = {"battery": _BATTERY, "memory": _MEMORY, "cpu": "", "time": "当前时间：2026-03-16 17:30:09"}
    probe = Mock(side_effect=lambda opts: data[opts["info_type"]] + "\n无关回显 445566")
    blocked = Mock(side_effect=AssertionError("禁止在测试中读取设备"))
    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device.c, "CDLL", blocked)
    monkeypatch.setattr(device.subprocess, "run", blocked)
    monkeypatch.setattr(status, "get_system_info", probe)
    monkeypatch.setattr(status, "_load_snapshot", lambda field: "CPU usage: 85% idle" if field == "cpu" else "")
    monkeypatch.setattr(status, "_disk", Mock(return_value=status.Reading(
        "系统数据卷共约128.0G，已用约70.0G，可用约40.0G。", _DISK, "completed")))
    return SimpleNamespace(data=data, probe=probe)


def _reply(text):
    """通过真实话轮字段签发和回执检查；不驱动音频或云端引擎。"""
    plan = plan_turn(text)
    assert plan and plan.kind == "system"
    result = status.read_requested(plan.scope, plan.text)
    assert "445566" not in result.answer + result.evidence
    if result.status == "completed":
        assert receipt(result.status, result.answer, public=True).cloud == spoken_units(result.answer)
    return result


def test_task_evidence_and_announcement_use_same_values(monkeypatch, readings):
    """模拟后台任务链。报告按原顺序保留完整依据，通知只报所问的数值并能单段播完。"""
    text = "替我把这部笔记本的电量和内存占用情况整理成一份报告"
    plan = plan_turn(text)
    assert plan and plan.background and plan.scope == ("battery", "memory")
    stamp = SimpleNamespace(astimezone=lambda: SimpleNamespace(isoformat=lambda **kwargs: "2026-03-16T18:00:00+08:00"))
    monkeypatch.setattr(phone_jobs, "datetime", SimpleNamespace(now=lambda: stamp))
    monkeypatch.setattr(phone_jobs, "time", SimpleNamespace(time=lambda: 1.0))
    materials = SimpleNamespace(add=Mock(return_value="T1"), read=Mock(return_value={"text": "已核对"}))
    record = {"source": {"job": "system", "fields": list(plan.scope)}, "budget": {"used_calls": 0}, "stage": 0}
    tools = SimpleNamespace(task=plan.text, task_id="demo", record=record, trace=[], stage_calls=0, check=Mock(),
                            materials=materials, _record_read=lambda block: block, finished=None, save=Mock(), on_tool_result=None)
    assert phone_jobs.prepare(tools)
    answer = tools.finished["answer"]
    assert tools.finished["status"] == "completed" and tools.finished["citations"] == ["T1"]
    assert record["phone_summary"]["answer"] == answer == "电量百分之72。内存占用约百分之75，含缓存。"
    assert len(local_parts(answer)) == 1
    assert [call.args[0]["info_type"] for call in readings.probe.call_args_list] == ["battery", "memory"]
    assert record["budget"]["used_calls"] == 1 and len(tools.trace) == 1
    assert materials.add.call_args.args[1] == _BATTERY + "\n" + _MEMORY
    assert _reply("笔记本的电量和内存占用情况").answer == answer


@pytest.mark.parametrize("text,expected", [
    ("本机内存占用率", "内存占用约百分之75，含缓存。"),
    ("这台电脑的内存已经用了多少", "内存已占用约24.0G，含缓存。"),
    ("我电脑可用内存多少", "内存估算可用约10.2G。"),
    ("电脑的内存现在空闲多少", "内存空闲约8.0G。"),
    ("电脑内存总共配了多少G", "物理内存共32G。"),
    ("本机内存一共有多大", "物理内存共32G。"),
    ("我电脑内存多少G", "物理内存共32G。"),
    ("本机内存已用了多少GB", "内存已占用约25.77GB，含缓存。"),
    ("电脑系统盘还剩多少", "系统数据卷可用约40G。"),
    ("我电脑的启动盘用了多少", "系统数据卷已用约70G。"),
    ("这台 Mac 系统盘可用空间有多少GB", "系统数据卷可用约42.95GB。"),
    ("给我做一份本机电量和磁盘空间的报告", "电量百分之72。本机数据盘可用约40G。"),
    ("把本机内存占用量和电量做成一份报告", "内存已占用约24.0G，含缓存。电量百分之72。"),
    ("把本机电量和内存已用多少GB整理成报告", "电量百分之72。内存已占用约25.77GB，含缓存。"),
    ("查下本机电量和CPU空闲率", "电量百分之72。最近一秒CPU空闲约百分之85。"),
])
def test_precise_scope_in_one_part(text, expected):
    """每个口径仅用本次数据，保留单位、估算说明与 CPU 采样时长。"""
    value = _reply(text)
    assert value.status == "completed" and value.answer == expected
    assert len(local_parts(value.answer)) == 1
    if "内存" in text:
        assert _MEMORY in value.evidence
    if "盘" in text:
        assert _DISK in value.evidence


@pytest.mark.parametrize("text,required", [
    ("生成本机内存和处理器的占用情况报告", ["已占用约24.0G", "约占百分之75", "CPU占用约百分之15"]),
    ("看看本机内存", ["物理内存共32G", "估算可用约10.2G"]),
    ("本机的电量和内存", ["电量百分之72", "估算可用约10.2G"]),
    ("我的电脑电量低于五成吗", ["百分之72", "高于百分之50"]),
    ("电脑的内存占用率是否超过百分之七十", ["高于百分之70", "含缓存"]),
    ("查一下本机数据盘可用空间是否达到40GiB", ["正好等于40GIB"]),
    ("本机CPU和内存的占用率哪个高", ["内存占用率更高", "CPU占用约百分之15", "物理内存占用约百分之75", "含缓存"]),
    ("读一下这台 Mac 的系统盘总容量和可用空间分别多大", ["128.0G", "可用约40.0G"]),
    ("电脑目前内存可用量和硬盘剩余容量分别多少单位统一用GB", ["11.01GB", "42.95GB"]),
    ("把本机电量降到三成以下、内存占用率和 CPU 的占用情况整理成报告", ["高于百分之30", "百分之75", "占用约百分之15"]),
])
def test_comparisons_remain_explicit(text, required):
    """比较、时长、单位与多问顺序均不能受精简影响。"""
    value = _reply(text)
    assert value.status == "completed"
    assert all(token in value.answer for token in required), value.answer
    assert [value.answer.index(token) for token in required] == sorted(value.answer.index(token) for token in required)


def test_incomplete_samples_keep_their_qualification(readings):
    """缺列时只交代真正可核对的字段，不能把估算值、负载或零代作问句需要的读数。"""
    readings.data["memory"] = "内存：活跃与有线页合计约 7.0 GiB / 共 32.0 GiB"
    reply = _reply("查一下本机可用内存")
    assert reply.status == "partial" and "无法估算" in reply.answer and "7.0G" in reply.answer
    result = _reply("电脑正在充电吗")
    assert result.status == "partial" and "没有说明是否正在充电" in result.answer
    assert "已充满" not in result.answer


@pytest.mark.parametrize("percent,state,expected", [
    (98, "charged", "系统报告内置电池已充满。"),
    (85, "charging", "电池充电中，系统没有提示已充满。"),
    (99, "finishing charge", "电池充电中，系统没有提示已充满。"),
    (100, "not charging", "电池未充电，系统没有提示已充满。"),
    (100, "AC attached", ""), (100, "unknown", ""), (101, "charged", ""),
])
def test_full_battery_depends_on_an_explicit_mark(monkeypatch, readings, percent, state, expected):
    """充满只看明确标记。接入电源、当前百分比均不能代替它，禁止再采一次。"""
    line = f"Now drawing from 'AC Power'\n -InternalBattery-0 (id=334455) {percent}%; {state}; (no estimate) present: true\n"
    run = Mock(return_value=SimpleNamespace(stdout=line))
    monkeypatch.setattr(device.subprocess, "run", run)
    result = _reply("本机电池现在充满了吗")
    assert run.call_count == 1 and run.call_args.args[0] == ["/usr/bin/pmset", "-g", "batt"]
    assert not readings.probe.called and "334455" not in result.answer + result.evidence
    if expected:
        assert result.status == "completed" and result.answer == expected
    else:
        assert result.status == "no_answer" and not result.evidence


def test_short_followups_switch_between_level_charge_and_full_without_reusing_values():
    """复查同一台电脑不同的电池口径必须重新获取对应授权，不能沿用前值。"""
    before = status_context(("battery",), "电脑电量还有多少", None, 0)
    check = followup(before, "那现在充满了吗")
    assert plan_turn(check.question).scope == ("battery_full",)
    context = status_context(("battery_full",), check.question, None, 0)
    for phrase, word in (("那还在充电吗", "充电"), ("还有几成电", "电量"), ("还剩多少电", "电量")):
        next_one = followup(context, phrase)
        assert word in next_one.question and plan_turn(next_one.question).scope == ("battery",)
    for phrase in ("我手机充满了吗", "别查充满了没", "他说充满了吗", "然后停掉充电"):
        assert followup(context, phrase) is None


@pytest.mark.parametrize("text", [
    "本机电池已经充满了吗，还是还在充电", "这台笔记本电池正在充电还是已经充满了",
])
def test_charge_choice_uses_a_single_flag(monkeypatch, readings, text):
    """同一问题的两种状态只通过一个快照回答，不把充电中说成充满。"""
    line = "Now drawing from 'AC Power'\n -InternalBattery-0 98%; charging; 0:04 remaining present: true"
    run = Mock(return_value=SimpleNamespace(stdout=line))
    monkeypatch.setattr(device.subprocess, "run", run)
    value = _reply(text)
    assert run.call_count == 1 and not readings.probe.called
    assert value.answer == "电池充电中，系统没有提示已充满。"


@pytest.mark.parametrize("status,expected", [
    ("AC attached; not charging present: true", "已接入电源，未充电"),
    ("AC attached; not charging; (no estimate) present: true", "已接入电源，未充电"),
    ("AC attached;   not charging; present: true", "已接入电源，未充电"),
    ("not charging; (no estimate) present: true", "已接入电源，未充电"),
    ("finishing charge; 0:02 remaining present: true", "充电中"),
    ("charging; (no estimate) present: true", "充电中"),
])
def test_charging_and_full_status_share_the_internal_battery_state(monkeypatch, status, expected):
    """多分号是系统真实状态。只解析一次，不把接电、满电和充电三者互相代用。"""
    from src.tools import system_info
    raw = "Now drawing from 'AC Power'\n -InternalBattery-0 (id=3691) 76%; " + status
    one = Mock(return_value=SimpleNamespace(stdout=raw))
    monkeypatch.setattr(system_info.subprocess, "run", one)
    monkeypatch.setattr(system_info.platform, "system", lambda: "Darwin")
    answer = system_info.get_system_info({"info_type": "battery"})
    one.assert_called_once()
    assert answer == f"电池电量：76%（{expected}）"
    sample = system_info.internal_battery(raw)
    assert sample.confirmed and sample.percent == 76 and "3691" not in repr(sample)
    assert sample.state != "charged"


@pytest.mark.parametrize("line", [
    "80%; charging; present: false", "80%; AC attached; not charging present: false",
    "101%; charged; present: true", "80%; charging; present: true\n -InternalBattery-1 82%; discharging; present: true",
    "0x10%; charging; present: true", "invalid status",
])
def test_reject_invalid_internal_battery_samples(line):
    """损坏、多块和未安装电池不提供可信读数，避免意外报出外置设备的状态。"""
    from src.tools.system_info import internal_battery
    value = "Now drawing from 'AC Power'\n -ExternalBattery-0 100%; charged; present: true\n -InternalBattery-0 " + line
    assert internal_battery(value) is None


@pytest.mark.parametrize("source,detail", [
    ("Battery Power", "charging; 2:00 remaining present: true"),
    ("Battery Power", "AC attached; not charging present: true"),
    ("AC Power", "charging today; present: true"), ("AC Power", "not charging tomorrow; present: true"),
])
def test_unrecognized_state_never_fills_in_a_charge_direction(source, detail):
    """电量可辨而状态矛盾时只保留百分比，不能猜正在充电或把额外文本读给用户。"""
    from src.tools.system_info import internal_battery
    value = f"Now drawing from '{source}'\n -InternalBattery-0 75%; " + detail
    sample = internal_battery(value)
    assert sample.percent == 75 and not sample.state and not sample.minutes and not sample.confirmed
