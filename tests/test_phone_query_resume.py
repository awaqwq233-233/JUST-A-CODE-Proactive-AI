"""前台语音断点与后台查询控制的离线交叉验证。任务只写入 pytest 临时目录。"""
import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import numpy as np
import pytest

from src.brain.agent.task_manager import TaskManager
from src.brain.agent.task_store import TaskStore
from src.brain.model_config import MODEL
from src.omni import bailian_client
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_interrupt import PhoneInterruption
from src.omni.phone_plan import plan_turn
from src.omni.phone_work import PhoneDesk
from src.omni.task_pipeline import TaskPipeline, Utterance
from test_bailian_prompt import answer, ask, forbidden, phone, replay


def suspend(flow, topic):
    """模拟有未听完的原答、用户插话和已实际开始播放的续播提示。"""
    original, reply = PhoneGuard(), PhoneGuard()
    original.topic = topic
    original.submitted, original.consumed = 48000, 7200
    flow.begin("first", [original])
    flow.resolve("first", question=True)
    reply.submitted = reply.consumed = 4800
    flow.bind(reply)
    _, prompt = flow.offer(reply)
    prompt.submitted, prompt.consumed = 12000, 2400
    assert flow.saved == (original,) and original.suspended and original.paused
    return original, prompt


@pytest.fixture
def jobs(tmp_path):
    """建立本次语音授权的受理类别，不启动工作线程。可同时放入其他会话的不可见任务。"""
    host = SimpleNamespace(brain_model=MODEL)
    desk = PhoneDesk(host)
    manager = TaskManager(TaskStore(tmp_path / "history"), runner=object(), on_event=desk.event)
    host.start_tasks = Mock(return_value=manager)
    work = desk.open()

    def create(text, status="queued", *, owned=True):
        """按真实工作类别接单，临时会话外的任务只发无权查看的通知。"""
        plan = plan_turn(text)
        assert plan and plan.background
        source = {"kind": "phone_voice", "session": desk.session if owned else "unrelated", "job": plan.kind}
        row = manager.store.create(text, source=source)
        row["status"] = status
        manager.store.save(row)
        manager.records[row["task_id"]] = row
        manager.emit(status, row)
        if owned:
            desk.accepted(row["task_id"], plan)
        return row

    try:
        yield SimpleNamespace(host=host, create=create, work=work, desk=desk)
    finally:
        work.close()
        desk.close()


@pytest.mark.parametrize("words,expected", [
    ("继续查询", "resume"), ("请替我恢复刚才的查询", "resume"), ("刚才的查询继续吧", "resume"),
    ("取消查询", "decline"), ("取消刚才的查询", "decline"), ("把查询取消吧", "decline"),
    ("好，取消刚才的查询", "decline"), ("嗯，继续查询", "resume"), ("好的，恢复查询，谢谢", "resume"),
])
def test_bare_query_controls_only_matching_foreground_search(words, expected):
    """同一句在不同断点上有明确边界，歧义不得静默变成别的操作。"""
    flow = PhoneInterruption(lambda **_: None)
    assert not flow.control(words)
    original, prompt = suspend(flow, "search")
    assert flow.control(words) == expected
    flow.decide(expected)
    assert not flow.saved and prompt.is_set() and original.consumed == 7200
    assert original.is_set() == (expected == "decline")
    other, _ = suspend(flow, "count")
    assert flow.control(words) == "clarify" and flow.saved == (other,) and other.suspended


@pytest.mark.parametrize("words", ["接上刚才那个查询", "续上刚才的查询", "把刚才的查询查完"])
def test_speech_only_query_words_are_limited_to_matching_search(words):
    """只可用于前台的续播词不覆盖已有的后台澄清策略，且不影响无关的断点。"""
    flow = PhoneInterruption(lambda **_: None)
    suspend(flow, "search")
    assert flow.control(words) == "resume"
    flow.decide("resume")
    original, prompt = suspend(flow, "reply")
    assert not flow.control(words) and flow.saved == (original,) and not prompt.is_set()
    plan = plan_turn(words)
    assert not plan or plan.kind == "clarify"


@pytest.mark.parametrize("words", [
    "恢复后台查询", "继续后台的查询", "取消后台查询", "继续天气查询", "取消查询任务",
    "取消暂停的查询", "恢复之前提交的查询", "暂停刚才的查询", "取消刚才的查询？", "取消第3个查询",
])
def test_qualified_requests_and_questions_do_not_decide_a_search(words):
    """工作限定或问句优先留给既有任务解析器，无法定位的编号要澄清。"""
    flow = PhoneInterruption(lambda **_: None)
    original, _ = suspend(flow, "search")
    assert not flow.control(words) and flow.saved == (original,)
    plan = plan_turn(words)
    assert plan.kind == ("clarify" if "？" in words or "3" in words else "control")


@pytest.mark.parametrize("words", [
    "取消刚才的查询…", "继续查询...", "恢复查询\n", "暂停报告⋯", "取消后台查询。。", "恢复刚才的查询\ufffd",
])
def test_partial_query_never_changes_anything(words):
    """转写残缺时，前台和后台都不能从剥掉截断符的片段取得控制权。"""
    flow = PhoneInterruption(lambda **_: None)
    original, _ = suspend(flow, "search")
    assert not flow.control(words) and not plan_turn(words)
    assert original.suspended and original.consumed == 7200


@pytest.mark.parametrize("words", [
    "好，取消刚才的查询？", "我听见有人问，可以继续查询吗", "取消查询是不是会丢失进度", "请不要取消查询",
])
def test_questions_and_reported_actions_cannot_cancel_a_breakpoint(words):
    """有关控制的反问和引语必须在去掉问号与口头应答之前保留。"""
    flow = PhoneInterruption(lambda **_: None)
    original, _ = suspend(flow, "search")
    assert not flow.control(words) and flow.saved == (original,)
    plan = plan_turn(words)
    assert not plan or plan.kind == "clarify" or plan.scope == ("control", "status")


@pytest.mark.parametrize("words", ["取消查询", "取消刚才的查询", "把后台查询取消吧"])
def test_query_without_a_breakpoint_never_cancels_documents(jobs, words):
    """网页查证后生成文件只归制件类别，不能因标题或检索步骤相似被取消。"""
    unrelated = [jobs.create("根据选中的资料查询关键词并制成文件", "running"),
                 jobs.create("搜索耳机参数并保存成 Excel"),
                 jobs.create("查上海天气并把结果做成报告"),
                 jobs.create("查询北京今日天气", owned=False)]
    plan = jobs.work.plan(words)
    assert plan.scope == ("control", "cancel") and jobs.desk.target(plan) is None
    assert asyncio.run(jobs.work.run(plan, PhoneGuard())).status == "needs_input"
    jobs.host.start_tasks.assert_not_called()
    query = jobs.create("查询南京今日天气")
    second = jobs.work.plan(words)
    assert jobs.desk.target(second) == query["task_id"]
    assert asyncio.run(jobs.work.run(second, PhoneGuard())).status == "cancelled"
    assert query["status"] == "cancelled"
    assert [row["status"] for row in unrelated] == ["running", "queued", "queued", "queued"]
    assert not any(row.get("control") for row in unrelated)


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("topic", ["count", "search"])
@pytest.mark.parametrize("words", ["继续查询", "取消刚才的查询"])
def test_local_barge_in_cannot_act_on_an_unrelated_background_query(jobs, words, topic, enabled):
    """由实际本地转写入口处理冲突，启用任务时只签出澄清，关闭时保留已有断点与提示。"""
    row = jobs.create("上网搜索西湖景点", "paused" if words.startswith("继续") else "queued")
    pipe = TaskPipeline(SimpleNamespace(on_task_event=lambda *_: None, on_user_transcript=lambda _: None))
    pipe.perception_only = pipe.phone_question_enabled = True
    pipe.begin_session()
    pipe.phone_work = jobs.work if enabled else None
    pipe._response_started(candidate_frame=b"earlier")
    original, prompt = suspend(pipe.interruption, topic)
    token = pipe._phone_started()
    assert token < 0
    event = Utterance("sample", pipe.generation, time.monotonic(), np.zeros(16000, np.float32), True, token)
    with pipe.lock:
        pipe._decide_phone(event, words, None)
    task = pipe.take_phone_work()
    if topic == "search":
        assert not task and not pipe.interruption.saved and prompt.is_set()
        assert original.is_set() == words.startswith("取消")
    else:
        assert pipe.interruption.saved == (original,) and original.suspended
        if enabled:
            _, guard, work, plan, evidence = task
            assert plan.kind == "clarify" and not evidence and pipe.turn_jpeg is None
            reply = asyncio.run(work.run(plan, guard))
            assert reply.status == "needs_input" and "后台查询" in reply.local
            assert asyncio.run(work.run(plan, guard)).status == "failed"
        else:
            assert not task and not prompt.is_set() and not prompt.paused
    jobs.host.start_tasks.assert_not_called()
    assert not row.get("control") and original.consumed == 7200


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("topic", ["count", "search"])
@pytest.mark.parametrize("words", ["继续查询", "取消刚才的查询"])
def test_cloud_transcript_cannot_redirect_a_prompt_to_the_background(jobs, words, topic, enabled, monkeypatch):
    """提交号绑定后的百炼入口沿用同一决定，歧义只读受控澄清，压掉未核实的主声回答。"""
    monkeypatch.setattr(bailian_client, "open_socket", forbidden)
    row = jobs.create("上网搜索景点资料", "paused" if words.startswith("继续") else "queued")
    client = phone(phone_work_factory=jobs.desk.open if enabled else None)
    voice = AsyncMock(return_value=np.full(6000, -.5, np.float32))
    monkeypatch.setattr(client, "prompt_audio", voice)

    async def run():
        """在内存中模拟一次已听见续播提示后的口头答复，不启动麦克风或真实服务。"""
        session = replay(client)
        original, prompt = suspend(session.interruption, topic)
        turn = await ask(session, "reply", words, frame=b"unused")
        if topic == "search":
            assert not turn.handles_task and not session.interruption.saved
            assert prompt.is_set() and original.is_set() == words.startswith("取消")
        else:
            assert session.interruption.saved == (original,) and original.suspended
            if enabled:
                assert turn.plan.kind == "clarify" and turn.check
                answer(session, "reply", "已经操作好了。")
                await turn.check
                assert "后台查询" in client.get_reply_text() and "已经操作好了" not in client.get_reply_text()
                assert voice.await_count >= 1
            else:
                assert not turn.handles_task and not prompt.is_set() and not prompt.paused
        assert original.consumed == 7200 and not row.get("control")
        jobs.host.start_tasks.assert_not_called()
        session._cancel_turns()

    asyncio.run(run())
