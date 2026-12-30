"""前台整句范围、改口与进程名称的端到端回执。只使用内存模拟，不读取个人设备。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.brain.model_config import BAILIAN_35B, MODEL
from src.omni.phone_address import not_addressed
from src.omni.phone_cloud import CloudReply
from src.omni.phone_dialogue import PhoneGuard, directed_turn
from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import valid_cloud_line
from src.omni.phone_work import PhoneDesk
from src.tools import phone_status


def _program():
    """确认为操作系统单项，不允许退到系统全量报告或后台执行。"""
    return "这台电脑现在内存占用最高的进程是哪个"


@pytest.mark.parametrize("cloud_voice", [False, True])
@pytest.mark.parametrize("model", [MODEL, BAILIAN_35B])
@pytest.mark.parametrize("field,name_query", [
    ("process_memory", _program()), ("process_cpu", "这台电脑现在哪个程序最占 CPU"),
])
def test_private_receipt_requires_both_local(cloud_voice, model, field, name_query, monkeypatch):
    """两端皆选本机时才能取应用名，任何情况下构造的云语音都不得包含应用名。"""
    host = SimpleNamespace(brain_model=model, phone_event=Mock())
    desk = PhoneDesk(host, cloud_voice=cloud_voice)
    work = desk.open()
    seen = []

    def probe(fields, question, *, local_process=False):
        """将是否要求读取原名与是否向云端披露分开断言。"""
        assert fields == (field,) and question == name_query
        seen.append(local_process)
        name = "预览" if local_process else "占用最大的进程"
        metric = "使用了2G内存" if field == "process_memory" else "占用 CPU 25%"
        return phone_status.Reading(f"{name}{metric}。", "不应流转的字段", "completed")

    monkeypatch.setattr(phone_status, "read_requested", probe)
    try:
        plan = work.plan(name_query)
        assert plan and plan.scope == (field,) and not plan.background
        status = asyncio.run(work.run(plan, PhoneGuard()))
        assert status.status == "completed" and valid_cloud_line(status.cloud)
        expected = model == MODEL and not cloud_voice
        assert seen == [expected] and ("预览" in status.local) == expected
        assert "预览" not in status.cloud
        assert "不应流转" not in status.local and "不应流转" not in status.cloud
        assert "预览" not in str(work.recent)
        assert "预览" not in str(work.prior)
        assert asyncio.run(work.run(plan, PhoneGuard())).status == "failed"
        assert len(seen) == 1
    finally:
        work.close()
        desk.close()


def test_switch_during_admission_never_runs_process_reader(monkeypatch):
    """签发后切换大脑，旧任务不能在新会话查询应用名或峰值。"""
    host = SimpleNamespace(brain_model=MODEL, phone_event=Mock())
    desk = PhoneDesk(host)
    work = desk.open()
    probe = Mock(side_effect=AssertionError)
    monkeypatch.setattr(phone_status, "read_requested", probe)
    try:
        plan = work.plan(_program())
        assert plan and plan.kind == "system"
        host.brain_model = BAILIAN_35B
        assert asyncio.run(work.run(plan, PhoneGuard())).status == "failed"
        probe.assert_not_called()
    finally:
        work.close()
        desk.close()


@pytest.mark.parametrize("question,desired", [
    ("先别重启电脑，我问的是这台电脑的电量还有多少", ("battery",)),
    ("别拍屏幕，直接读取本机状态，看看CPU占用是不是过半。", ("cpu",)),
    ("不要设置天气提醒，帮我查查杭州明天空气温度。", ("web",)),
    ("不是查杭州，改查宁波明天的天气", ("web",)),
])
def test_correction_uses_same_plan_in_protected_cloud_turn(question, desired):
    """云语音不能在整句计划之前把取消另一项操作误当作撤回。"""
    client = SimpleNamespace(phone_usb=True, count=Mock())
    work = SimpleNamespace(plan=plan_turn)
    turn = CloudReply(client, SimpleNamespace(disconnected=False), None, "item", True, work=work)
    assert directed_turn(question) and not not_addressed(question)
    turn.plan_task(question)
    assert turn.handles_task and turn.plan.scope[:1] == desired
    assert not turn.plan.view and not turn.plan.fields and not turn.plan.prior
    if desired == ("web",):
        assert "提醒" not in turn.plan.text and "改查" not in turn.plan.text
        assert not turn.plan.local_read


@pytest.mark.parametrize("outer", [
    "这句台词是{}", "他说{}", "不要联网，{}", "等我确认以后再{}", "请朗读“{}”", "{}，转发给同事", "{}，再存到文件", "{}……",
])
@pytest.mark.parametrize("words", [
    "不是查杭州，改查宁波明天的天气", "别拍屏幕，直接读取本机状态，看看CPU占用是不是过半",
])
def test_correction_preserves_full_scope(words, outer):
    """改口例外不变成去掉前半句、忽略后半句或从引语签发查询的通道。"""
    plan = plan_turn(outer.format(words))
    assert not plan or plan.kind == "clarify"
