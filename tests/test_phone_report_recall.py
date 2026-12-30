"""两路手机语音只复听实际出声的后台回执。合成采样、临时任务库，不打开设备或请求外部服务。"""

import asyncio
from dataclasses import replace
from unittest.mock import Mock

import numpy as np
import pytest

from src.brain.agent.task_manager import TaskManager
from src.brain.agent.task_store import TaskStore
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import receipt, valid_cloud_line
from src.omni.phone_work import PhoneDesk
from test_bailian_prompt import ask, forbidden, hear
from test_bailian_work import drain
from test_phone_frame_permissions import speak
from test_phone_report_overlap import _interrupt
from test_phone_report_reconnect import route


_REPEAT = ("control", "repeat_report")
_QUESTION = "刚刚那条后台任务结果我没听清，再说一遍"
_ANSWER = "彩虹由阳光在水滴中折射和反射形成。"
_OTHER = "第二项是绿萝养护。"


@pytest.fixture
def inbox(route, tmp_path):
    """实际调度器只登记临时任务和发出事件。禁止启动线程、受理新任务或从磁盘载入记录。"""
    desk = route.desk
    manager = TaskManager(TaskStore(tmp_path / "synthetic"), runner=object(), on_event=desk.event)
    manager.phone_status = Mock(wraps=manager.phone_status)
    manager.start = manager.submit = manager.control = manager.resume = forbidden
    manager.store.load = Mock(wraps=manager.store.load)
    manager.delete = Mock(wraps=manager.delete)
    desk.host.tasks = manager
    desk.host.start_tasks = desk.host.take_phone_inputs = forbidden
    route.work = route.session.work if route.cloud else route.pipe.phone_work
    yield manager
    # 只有用户在工作台删除合成记录时才会核验磁盘状态，复听本身不能加载它。
    assert manager.store.load.call_args_list == manager.delete.call_args_list


def register(route, manager, *, state="completed", answer=_ANSWER, private=False):
    """以与手机派单相同的来源登记编号，先排队再通知，不让自动线程接触任何任务。"""
    source = {"kind": "phone_voice", "job": "assistant", "session": route.desk.session}
    record = manager.store.create("合成任务的私有标题", source=source)
    manager.records[record["task_id"]] = record
    manager.emit("queued", record, first_enqueue=True)
    if state:
        record.update(status=state, answer=answer)
        if not private:
            record["phone_summary"] = {"kind": "public_search", "answer": answer}
        manager.store.save(record)
        manager.emit(state, record)
    return record


async def request_audio(route, question):
    """经过真实转写分流与只读任务播报。云端模拟取消自动响应，本机整句合成仅用固定波形。"""
    if route.cloud:
        turn = await ask(route.session, "repeat", question)
        assert turn.plan and turn.plan.scope == _REPEAT and not turn.plan.view
        route.session._response_done({"id": "repeat", "status": "cancelled"})
        await turn.check
        line = route.prompt.await_args.args[0]
        assert valid_cloud_line(line)
        return turn.guard, line

    def render(identifier, text, guard):
        """前台重新合成的音频不领取后台回执，也不能使用本次打开的镜头。"""
        assert identifier.endswith(":task") and text
        route.client._deliver_output("audio", np.full(12000, -.5, np.float32), route.session.devices, guard, complete=True)
        guard.generating = False
        return True

    route.client._speech.offer_reply = Mock(side_effect=render)
    guard = speak(route.pipe, question)
    dispatch = route.pipe.take_phone_work()
    assert dispatch and dispatch[3].scope == _REPEAT and not dispatch[3].view and not dispatch[4]
    await route.client._phone_task(dispatch, route.session.devices)
    return guard, route.client._speech.offer_reply.call_args.args[1]


async def repeat(route, *, plan=None, work=None, guard=None):
    """按签发票据执行一次复听，不消费新的后台通知。"""
    work = work or route.work
    item = plan or work.plan(_QUESTION)
    assert item and item.scope == _REPEAT
    return await work.run(item, guard or PhoneGuard())


@pytest.mark.parametrize("question", [
    "你刚才说哪个任务完成了", _QUESTION, "上个后台任务的结果再说一遍",
    "刚才你说哪项后台任务完成了", "刚才那条后台回执我没听清", "请把上一个后台任务的结果再念一下",
    "我刚才没听清，请再说一遍上个后台任务的结果",
])
def test_interrupted_report_repeats_by_sample_not_enqueue_order(route, inbox, question):
    """第二项已经受理。第一项播到一半被插问截断，主动复听仍只能得到第一项的原始摘要。"""
    async def run():
        """真实声卡队列先交付部分样本，再完整播放插问答复和一次用户指定的复听。"""
        first = register(route, inbox)
        second = register(route, inbox, answer=_OTHER)
        guard = await route.poll()
        assert guard.report_claim.identifier == first["task_id"]
        np.testing.assert_array_equal(hear(route.session, 1200), -.5)
        assert guard.consumed == 1200 and guard.report_claim.delivered
        await _interrupt(route, 1, guard)
        replay, text = await request_audio(route, question)
        assert text == _ANSWER and replay.report_claim is None
        np.testing.assert_array_equal(hear(route.session, 12000), -.5)
        assert replay.consumed == 12000 and route.desk.last_heard() is guard.report_claim
        assert list(route.desk.reports) == [second["task_id"]]
        inbox.phone_status.assert_called_once_with(first["task_id"], route.desk.session, "status", expected_state="completed")

    asyncio.run(run())


def test_repeat_itself_can_interrupt_the_original_notice(route, inbox):
    """正在听的通知被复听命令直接打断时，不能自动续读原片段或额外询问是否继续。"""
    async def run():
        """不经过第三个问题，确认新话轮拿到原结果并且原余音不再进入声卡。"""
        register(route, inbox)
        original = await route.poll()
        hear(route.session, 1200)
        replay, text = await request_audio(route, _QUESTION)
        assert original.is_set() and text == _ANSWER
        np.testing.assert_array_equal(hear(route.session, 12000), -.5)
        assert replay.consumed == 12000 and original.consumed == 1200
        interruption = route.session.interruption if route.cloud else route.pipe.interruption
        assert not interruption.saved and not interruption.prompt and not hear(route.session).any()

    asyncio.run(run())


@pytest.mark.parametrize("when", ["before", "during", "after"])
def test_reissued_same_status_and_text_cannot_reuse_a_previous_version(route, inbox, when):
    """相同任务重新排队又返回相同提示，旧签发须在查询前、查询中和播出前分别失效。"""
    async def run():
        """用实际事件更改版本。第二次通知保留到用户空闲，不由复听回执认领。"""
        row = register(route, inbox, state="needs_input")
        original = await route.poll()
        hear(route.session, 12000)
        drain(route.session)
        plan = route.work.plan(_QUESTION)
        assert plan.heard_report is original.report_claim

        def reissue():
            """模拟工作台补充资料后，调度器重新给出同样的状态。"""
            for state in ("queued", "running", "needs_input"):
                row["status"] = state
                inbox.emit(state, row)

        def change_during_read(*args, **kwargs):
            """故意让查询拿到旧结果之后才收到新版本。"""
            result = TaskManager.phone_status(inbox, *args, **kwargs)
            reissue()
            return result

        if when == "before":
            reissue()
        elif when == "during":
            inbox.phone_status.side_effect = change_during_read
        guard = PhoneGuard()
        result = await repeat(route, plan=plan, guard=guard)
        if when == "after":
            assert result.cloud == original.report_claim.line and not guard.is_set()
            reissue()
            assert guard.is_set()
        else:
            assert "没有可复听" in result.local
        assert route.desk.last_heard() is None and list(route.desk.reports) == [row["task_id"]]
        assert inbox.phone_status.call_count == int(when != "before")

    asyncio.run(run())


def test_completion_question_does_not_mislabel_a_different_state(route, inbox):
    """明确问哪个任务完成时，上条仅为待补资料就不猜另一个已完成任务。"""
    async def run():
        """先播放完成通知，再播放待补资料通知，两次查询都只按真实交付顺序解释。"""
        for state in ("completed", "needs_input"):
            register(route, inbox, state=state)
            await route.poll()
            hear(route.session, 12000)
            drain(route.session)
        plan = route.work.plan("你刚才说哪个任务完成了")
        assert "没有可复听" in (await repeat(route, plan=plan)).local
        inbox.phone_status.assert_not_called()
        assert (await repeat(route)).cloud == receipt("needs_input").cloud
        assert inbox.phone_status.call_count == 1

    asyncio.run(run())


@pytest.mark.parametrize("case", ["none", "queued", "submitted", "issued_before_sound", "changed", "expired",
                                   "deleted", "replaced", "session", "missing", "status", "foreign"])
def test_never_retargets_a_missing_or_revoked_receipt(route, inbox, case):
    """尚未出声、签发后换目标、删除或过期都应拒绝，不用当前队尾或较早的另一条回执代替。"""
    async def run():
        """只在指定位置操作合成记录。会话和当前版本由真实调度器与收件箱各自核验。"""
        plan = work = None
        if case != "none":
            row = register(route, inbox)
        if case not in {"none", "queued"}:
            guard = await route.poll()
            if case == "issued_before_sound":
                plan = route.work.plan(_QUESTION)
            if case != "submitted":
                hear(route.session, 12000)
                drain(route.session)
                plan = plan or route.work.plan(_QUESTION)
            if case == "changed":
                row["phone_summary"]["answer"] = _OTHER
            elif case == "expired":
                guard.report_claim.when -= 241
            elif case == "deleted":
                inbox.delete(row["task_id"])
            elif case == "replaced":
                register(route, inbox)
                next_guard = await route.poll()
                assert next_guard.report_claim is not guard.report_claim
                hear(route.session)
            elif case == "session":
                work = PhoneDesk(route.desk.host, cloud_voice=route.cloud).open()
                plan = None
            elif case == "missing":
                del inbox.records[row["task_id"]]
            elif case == "status":
                row["status"] = "running"
            elif case == "foreign":
                row["source"]["session"] = "different"
        result = await repeat(route, plan=plan, work=work)
        assert result.status == "needs_input" and valid_cloud_line(result.cloud)
        assert all(value not in result.local + result.cloud for value in (_ANSWER, _OTHER, "私有标题"))
        if case not in {"changed", "missing", "status", "foreign"}:
            inbox.phone_status.assert_not_called()

    asyncio.run(run())


def test_private_receipt_uses_only_original_voice_projection(route, inbox):
    """云语音整次只拿到受限句，私有内容在本机才能按原回执复听，复听不延时。"""
    async def run():
        """完整播出后复听同一项，原始签发时间和待播队列均不变。"""
        register(route, inbox, private=True)
        first = await route.poll()
        issued = first.report_claim.when
        hear(route.session, 12000)
        drain(route.session)
        replay, text = await request_audio(route, _QUESTION)
        assert text == (receipt("completed").cloud if route.cloud else _ANSWER)
        if route.cloud:
            assert _ANSWER not in repr(route.prompt.await_args_list)
        assert not route.desk.reports and first.report_claim.when == issued
        first.report_claim.when -= 241
        assert replay.is_set() and not hear(route.session).any()

    asyncio.run(run())


def test_same_text_deleted_last_never_falls_back_or_plays_a_late_block(route, inbox):
    """两份同文通知实际播放后删除最近那项，不允许复听未播余音或自动退到第一项。"""
    async def run():
        """正在播放的复听逐块复核原始有效期和状态。"""
        for _ in range(2):
            latest = register(route, inbox)
            guard = await route.poll()
            hear(route.session, 12000)
            assert guard.report_claim.delivered
            drain(route.session)
        replay, text = await request_audio(route, _QUESTION)
        assert text == _ANSWER
        assert hear(route.session).any()
        inbox.delete(latest["task_id"])
        assert replay.is_set() and not hear(route.session).any()
        assert (await repeat(route)).status == "needs_input"
        inbox.phone_status.assert_called_once_with(latest["task_id"], route.desk.session, "status", expected_state="completed")

    asyncio.run(run())


def test_same_authorization_reconnect_and_once_only_ticket(route, inbox):
    """同一工作台短断允许重新询问，复制计划、再次执行同一票据或换会话都无效。"""
    async def run():
        """短断不重新提交后台任务，原来已播的通知也不再自动入队。"""
        register(route, inbox)
        await route.poll()
        hear(route.session)
        route.disconnect()
        route.open()
        work = route.session.work if route.cloud else route.pipe.phone_work
        plan = work.plan(_QUESTION)
        assert (await repeat(route, plan=replace(plan), work=work)).status == "failed"
        assert (await repeat(route, plan=plan, work=work)).local == _ANSWER
        assert (await repeat(route, plan=plan, work=work)).status == "failed"
        assert not route.desk.reports and inbox.phone_status.call_count == 1

    asyncio.run(run())


@pytest.mark.parametrize("text", [
    "再说一遍", "刚刚说的我没听清", "把上个答案再说一遍", "再说一遍那个型号", "继续", "接着说",
    "我刚才说哪个任务完成了", "他刚才说哪个任务完成了", "我跟同事说上个后台任务的结果再说一遍",
    "电视里说刚才那个任务的结果再说一遍", "我在自言自语，刚才那条后台回执我没听清",
    "上个后台任务的结果再说一遍，然后打开微信", "不要把上个后台任务的结果再说一遍",
    "把上个后台任务的验证码再说一遍", "复述后台任务的全部内容", "上个后台任务结果发给别人",
    "复述第一项和第二项任务", "昨天后台任务的结果再说一遍", "上一份报告再说一遍", "后台任务怎么样了",
    "上次后台任务的结果再说一遍", "刚才的工作结果再说一遍", "你刚才说哪个任务完成了，然后帮我上传",
])
def test_only_explicit_recent_report_speech_is_eligible(text):
    """复听必须点明刚才的任务播报，普通前台复述、停播、控制和其他资料不共用这一条路径。"""
    plan = plan_turn(text)
    assert not plan or plan.scope != _REPEAT
