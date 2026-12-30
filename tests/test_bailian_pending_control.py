"""任务提交与百炼终稿不同时到达，依据用户开口的顺序判断权限。只使用虚拟音频与内存任务。"""

import asyncio

import pytest

from src.omni import bailian_client
from test_bailian_prompt import forbidden
from test_bailian_work import desk_session, drain
from test_phone_interrupt import cloud_start, cloud_done, transcribe


@pytest.fixture
def conversation(monkeypatch):
    """禁止语音连接。在同一收件箱内保留一条已受理的同类天气任务。"""
    monkeypatch.setattr(bailian_client, "open_socket", forbidden)
    monkeypatch.setattr(bailian_client, "selected_voice", forbidden)
    session, manager, desk, speak = desk_session(monkeypatch)
    manager.submit.side_effect = ["first", "second"]
    try:
        yield session, manager, desk, speak
    finally:
        session._cancel_turns()
        desk.close()


async def _settle(session, item, question):
    """走完整语音输入提交和模拟自动语音结束，用时受限的本机调度保留真实调用顺序。"""
    turn = await cloud_start(session, item)
    transcribe(session, item, question)
    cloud_done(session, item, "")
    if turn.check and not turn.check.cancelled():
        await asyncio.wait_for(asyncio.shield(turn.check), 2)
    session._pump()
    drain(session)
    return turn


@pytest.mark.parametrize("order", ["active", "unclaimed", "both_open", "reversed"])
@pytest.mark.parametrize("command,verb", [
    ("取消刚才的查询", "cancel"), ("取消这次天气查询", "cancel"), ("暂停刚才的查询", "pause"),
])
def test_task_control_never_uses_an_unrelated_older_job(conversation, order, command, verb):
    """新的查询尚未签收时不能回落到旧编号。若新查询已签收，则只允许控制它。"""
    async def run():
        """以开口顺序为基准，分别推迟第一笔终稿、任务领取和服务端语音结束。"""
        session, manager, desk, speak = conversation
        await _settle(session, "initial", "请查一下北京今天的天气")
        assert manager.submit.call_count == 1 and "first" in desk.states
        manager.phone_status.return_value = {"status": "cancelled" if verb == "cancel" else "paused"}
        text = "请查一下南京今天的天气"
        if order == "active":
            await _settle(session, "active", text)
            await _settle(session, "action", command)
            assert manager.submit.call_count == 2
            manager.phone_status.assert_called_once_with("second", desk.session, verb)
            return
        new = await cloud_start(session, "new")
        if order == "unclaimed":
            transcribe(session, "new", text)
        control = await cloud_start(session, "control")
        if order == "both_open":
            transcribe(session, "new", text)
        if order != "reversed":
            cloud_done(session, "new", "")
        transcribe(session, "control", command)
        if order == "reversed":
            transcribe(session, "new", text)
            cloud_done(session, "new", "")
        cloud_done(session, "control", "")
        if control.check:
            await asyncio.wait_for(asyncio.shield(control.check), 2)
        session._pump()
        assert not session.interruption.saved and not session.interruption.prompt
        assert not session.interruption.reviews
        assert control.plan and control.plan.kind == ("clarify" if order == "reversed" else "control")
        if order == "unclaimed":
            assert new.guard.is_set() and session.work.withdrawn(new.plan)
        assert speak.await_count == 2
        drain(session)
        await _settle(session, "late", "好")
        assert manager.submit.call_count == 1 and tuple(desk.states) == ("first",)
        manager.phone_status.assert_not_called()

    asyncio.run(run())


@pytest.mark.parametrize("reason", ["我说错了，先别查了。", "刚才那条不用查了", "你先别查南京的天气了", "这次天气查询不用查了"])
@pytest.mark.parametrize("before", [True, False])
def test_correct_unsubmitted_query_only(conversation, reason, before):
    """不包含正式后台动词的自我纠正只撤同一份查询。两笔回执文字相同也不按内容猜目标。"""
    async def run():
        """使后问的开口在前问的转写前后穿过，始终不发操作历史任务的请求。"""
        session, manager, desk, speak = conversation
        await _settle(session, "previous", "请查一下北京今天的天气")
        original = await cloud_start(session, "draft")
        if before:
            change = await cloud_start(session, "edit")
        transcribe(session, "draft", "请查一下南京今天的天气")
        cloud_done(session, "draft", "")
        if not before:
            change = await cloud_start(session, "edit")
        assert original.guard.paused and not original.guard.is_set()
        transcribe(session, "edit", reason)
        cloud_done(session, "edit", "")
        assert change.plan and change.plan.scope == ("control", "withdraw")
        await asyncio.wait_for(asyncio.shield(change.check), 2)
        assert original.guard.is_set() and session.work.withdrawn(original.plan)
        assert not session.interruption.saved and not session.interruption.prompt and not session.interruption.reviews
        assert speak.await_count == 2 and len(desk.states) == manager.submit.call_count == 1
        manager.phone_status.assert_not_called()

    asyncio.run(run())


@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("noise", ["他问我要不要吃饭", "他们刚才说要取消查询", "她说刚才那条不用查了"])
def test_rejected_later_audio_keeps_a_bound_public_query(conversation, first, noise):
    """第二个开口只是背景。无论两段先后次序，原本完整的公共查询仅提交一次。"""
    async def run():
        """两句均有确切项号，新句未判定前阻断接单和一切额外播报。"""
        session, manager, desk, speak = conversation
        query = await cloud_start(session, "query")
        await cloud_start(session, "noise")
        if not first:
            transcribe(session, "noise", noise)
        transcribe(session, "query", "请查一下南京今天的天气")
        cloud_done(session, "query", "")
        if first:
            await asyncio.sleep(0)
            assert query.guard.paused and not manager.submit.called and not speak.called
            transcribe(session, "noise", noise)
        cloud_done(session, "noise", "")
        assert query.check and not query.check.cancelled()
        await asyncio.wait_for(asyncio.shield(query.check), 2)
        assert not session.interruption.saved and not session.interruption.reviews
        assert speak.await_count == manager.submit.call_count == len(desk.states) == 1
        manager.phone_status.assert_not_called()

    asyncio.run(run())
