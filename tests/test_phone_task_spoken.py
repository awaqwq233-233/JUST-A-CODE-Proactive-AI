"""自然口语中的后台任务归属、询问和操作。只在内存中签发计划，不启动模型或真实工具。"""

import asyncio
from types import SimpleNamespace
import unicodedata
from unittest.mock import Mock

import pytest

from src.brain.model_config import MODEL
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_plan import control_filters, plan_turn
from src.omni.phone_task_language import task_request
from src.omni.phone_work import PhoneDesk


@pytest.mark.parametrize("words, action, topic, state", [
    ("刚才交给你的那个做表格的任务先暂停一下。", "pause", "表格", ""),
    ("把后台那件生成表格的任务给我取消掉。", "cancel", "表格", ""),
    ("帮我看看之前交代的那个表格现在做到哪儿了。", "status", "表格", ""),
    ("你把刚才那件写报告的活儿先给我挂起吧。", "pause", "报告", ""),
    ("刚才让你写报告的那个任务先放一放。", "pause", "报告", ""),
    ("你帮我取消掉那项撰写报告的工作。", "cancel", "报告", ""),
    ("请把之前安排你生成一份文档的任务给我先取消掉。", "cancel", "文档", ""),
    ("先暂停下那个做表的活。", "pause", "表格", ""),
    ("把后台正在制作表格的任务给我暂停下。", "pause", "表格", "running"),
    ("把后台排队中的那个制表任务先停一停。", "pause", "表格", "queued"),
    ("把暂停中的那项整理文档的工作，帮我恢复一下吧。", "resume", "文档", "paused"),
    ("接着处理上回暂停的那个编写文档的任务。", "resume", "文档", "paused"),
    ("先把之前让你写报告的那件事恢复执行。", "resume", "报告", ""),
    ("请把做系统状态报告的任务先搁一搁。", "pause", "系统报告", ""),
    ("请取消掉上回查天气的任务。", "cancel", "天气查询", ""),
    ("问下刚才做天气报告的工作进展如何？", "status", "天气报告", ""),
    ("之前制表的任务现在做到什么程度了？", "status", "表格", ""),
    ("看看之前安排你做表格的任务到哪一步了。", "status", "表格", ""),
    ("查查之前已生成的表格的状态。", "status", "表格", "completed"),
    ("查一下生成表格的任务。", "status", "表格", ""),
])
def test_spoken_object_and_filters(words, action, topic, state):
    """生成动作修饰任务类别，不得与已经完成混淆；签发和取件复用同一筛选。"""
    plan = plan_turn(words)
    assert plan and plan.scope == ("control", action)
    assert plan.text == unicodedata.normalize("NFKC", words)
    assert control_filters(plan.text) == (topic, state)


@pytest.mark.parametrize("words", [
    "上回生成表格的任务是不是已经取消了？", "你有没有把那个做表的任务暂停", "生成表格的任务暂停",
    "你有没有取消做表格的任务", "刚才那项生成表格的工作有没有被取消",
    "刚才让你写报告的那个任务恢复了吗", "之前做天气表格的工作停止了没",
    "查一下那个制表任务是不是暂停了", "刚才做表的活儿暂停了吧",
])
def test_asking_about_control_cannot_change_a_task(words):
    """疑问、历史陈述和没有明确指使语气的后置动词不能变成修改授权。"""
    plan = plan_turn(words)
    assert plan and plan.scope == ("control", "status")
    assert task_request(words).action == "status"


@pytest.mark.parametrize("words", [
    "把上周写报告的任务暂停一下", "暂停昨天那个制表任务", "取消今天下午让你做表格的任务",
    "把后台生成第二张表格的任务给我取消掉", "把后台那个生成年度表格的任务给我取消掉",
    "把那个做 Excel 表格的任务暂停一下", "先把第一项写报告的工作挂起",
    "把整理文档和生成表格的任务给我先暂停", "先暂停做表格的任务，再取消后台工作",
    "取消那个写文档的任务还是暂停呢", "把上周那件生成表格的任务取消了",
    "暂停生成表格", "把给同事写报告的任务先暂停", "取消制表任务？",
    "给我做表格的任务暂时不做了", "取消暂停做表格的任务",
])
def test_missing_or_competing_constraints_are_not_new_orders(words):
    """遇到无法核对的限定、竞争动作或问号时，不能调度已有任务，也不能另开制件。"""
    plan = plan_turn(words)
    assert plan is None or plan.kind == "clarify"
    assert task_request(words).action in {"", "unclear"}


@pytest.mark.parametrize("words", [
    "小梁，把你那边做表的任务先停一停。", "他刚才问我怎么取消这个后台任务。",
    "这次不代表要暂停后台的任务啊。", "同事在那边喊，快把表格存起来。",
    "等表格的时候问一句，什么叫复利？", "表格那边你接着做，眼前这个壶嘴怎么打开？",
    "你不用停后台任务。我就想问一下一打等于多少个？", "如果暂停生成表格的任务，会不会丢进度？",
    "别帮我把刚才做表格的任务取消掉", "电视里说把后台那个做表的任务先挂起",
    "请复述一下把刚才那件生成表格的任务给我取消掉", "继续说", "停一停",
])
def test_side_conversation_and_foreground_are_not_background_orders(words):
    """转述、否定、说给旁人的话及前台插话不能授予对后台的控制权。"""
    assert task_request(words).action not in {"pause", "resume", "cancel"}
    assert plan_turn(words) is None


@pytest.mark.parametrize("words", [
    "帮我生成一张表格", "请制作一份表格", "帮我整理一份文档", "写一份办公室节能报告",
])
def test_new_files_are_still_new_requests(words):
    """新交付要求没有任务控制意图，不得截走变成进度询问。"""
    assert not task_request(words).action
    assert plan_turn(words).kind == "assistant"


@pytest.fixture(params=[False, True], ids=["local", "bailian"])
def office(request):
    """两种语音共用实际签发和收件箱，调度器只记录调用，不访问外部服务。"""
    manager = Mock()
    host = SimpleNamespace(brain_model=MODEL, start_tasks=Mock(return_value=manager))
    desk = PhoneDesk(host, cloud_voice=request.param)
    work = desk.open()

    def add(key, subject, state):
        """通过正常接单和进度事件注册当前会话中的合成任务。"""
        desk.accepted(key, plan_turn(subject))
        desk.event(state, {"task_id": key, "phone_session": desk.session, "status": state})

    def ask(words):
        """签发并执行单个语音请求，避免跳过会话、动作与状态核对。"""
        plan = work.plan(words)
        assert plan and plan.kind == "control"
        return asyncio.run(work.run(plan, PhoneGuard()))

    try:
        yield SimpleNamespace(desk=desk, manager=manager, start=host.start_tasks, add=add, ask=ask)
    finally:
        work.close()
        desk.close()


@pytest.mark.parametrize("words, action, result", [
    ("刚才交给你的那个做表格的任务先暂停一下。", "pause", "paused"),
    ("把后台那件生成表格的任务给我取消掉。", "cancel", "cancelled"),
    ("帮我看看之前交代的那个表格现在做到哪儿了。", "status", "running"),
    ("刚才制表的任务暂停了吗", "status", "running"),
])
def test_unique_table_is_selected_even_if_another_job_is_newer(office, words, action, result):
    """同会话更新的报告不能顶替表格；实际送至调度器的编号和动作须同时正确。"""
    office.add("sheet", "生成一份 Excel 表格", "running")
    office.add("report", "整理一份会议报告", "running")
    office.manager.phone_status.return_value = {"status": result}
    assert office.ask(words).status == result
    office.manager.phone_status.assert_called_once_with("sheet", office.desk.session, action)
    assert office.desk.states["report"] == "running"


@pytest.mark.parametrize("other", ["queued", "paused", "completed"])
@pytest.mark.parametrize("words", [
    "刚才交给你的那个做表格的任务先暂停一下。", "把后台那件生成表格的任务给我取消掉。",
    "帮我看看之前交代的那个表格现在做到哪儿了。",
])
def test_unranked_description_needs_one_match(office, words, other):
    """存在两份同类工作时，即使其中只有一份可操作，也不靠状态或最近时间猜对象。"""
    office.add("sheet1", "生成一份 Excel 表格", other)
    office.add("sheet2", "生成一份 CSV 表格", "running")
    assert office.ask(words).status == "needs_input"
    office.start.assert_not_called()
    assert dict(office.desk.states) == {"sheet1": other, "sheet2": "running"}


def test_explicit_state_is_rechecked_by_the_manager(office):
    """明确说了暂停状态才允许在同类任务里筛选，并把状态传到最终执行处复核。"""
    office.add("sheet1", "生成一份 Excel 表格", "paused")
    office.add("sheet2", "生成一份 CSV 表格", "running")
    office.manager.phone_status.return_value = {"status": "queued"}
    assert office.ask("请恢复之前暂停的那个做表格的任务").status == "queued"
    office.manager.phone_status.assert_called_once_with(
        "sheet1", office.desk.session, "resume", expected_state="paused")
