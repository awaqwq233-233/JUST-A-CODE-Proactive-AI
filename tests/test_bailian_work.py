"""手机百炼与本机任务的离线联调。只用虚拟声卡、一次性任务替身和受控回执。"""

import asyncio
import base64
import subprocess
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import numpy as np
import pytest

from src.omni import bailian_client as cloud, bailian_idle, bailian_prompt, phone_cloud, phone_labels, phone_web
from src.omni.phone_evidence import Evidence
from src.omni.phone_fallback import valid_hint, visual_hint
from src.omni.phone_interrupt import RESUME_CUES
from src.omni.phone_labels import CUE, NO_FRAME_CUE
from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import failure, receipt, valid_cloud_line
from test_bailian import transcript
from test_bailian_prompt import CONFIG, VOICE, Socket, answer, ask, events, forbidden, hear, phone, replay, wave


_COMMAND = "打开计算器"
_PUBLIC = receipt("completed", "现在是上午九点。", public=True)
_PRIVATE = receipt("completed", "工单地址为甲乙丙。")
_PLAN = SimpleNamespace(view="", fields=())
_MATERIAL = SimpleNamespace(view="这个瓶子是什么材质", fields=())
_MODEL = SimpleNamespace(view="这台手机是什么型号", fields=("model",))
_PHOTO = b"\xff\xd8click-frame\xff\xd9"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """真实付费、凭据和取景一律不可用，单项测试只放行明确安装的替身。"""
    monkeypatch.setattr(cloud, "open_socket", forbidden)
    monkeypatch.setattr(cloud, "selected_voice", forbidden)
    monkeypatch.setattr(phone_cloud, "identify", forbidden)
    monkeypatch.setattr(phone_cloud, "read_labels", forbidden)
    monkeypatch.setattr(phone_web, "identify_local", forbidden)


def bridge(monkeypatch, plan=_PLAN, response=_PUBLIC, **options):
    """模拟本次授权。记录分类、任务执行和朗读，分别核对用户指令和工具证据。"""
    work = SimpleNamespace(plan=Mock(side_effect=lambda text: plan if text == _COMMAND else None),
                           run=AsyncMock(return_value=response), observe=Mock(), close=Mock())
    factory = Mock(return_value=work)
    client = phone(phone_work_factory=factory, **options)
    prompt = AsyncMock(return_value=np.full(1200, -.5, np.float32))
    monkeypatch.setattr(client, "prompt_audio", prompt)
    session = replay(client)
    factory.assert_called_once_with()
    return session, work, prompt


async def begin(session, item):
    """模拟自动会话的开口、提交和响应号。转写和回复的到达次序由用例控制。"""
    await session._speech_started({"item_id": item})
    session._committed({"item_id": item})
    session._response_created({"id": item, "voice": VOICE})
    return session.turn


def assert_observation(work, guard, accepted=""):
    """确认视觉问题立即清空旧指代，只有成功核对的画面才可以再写入一次。"""
    expected = [call(guard, "")]
    if accepted:
        expected.append(call(guard, accepted))
    assert work.observe.call_args_list == expected


@pytest.mark.parametrize("mobile,factory", [(False, Mock()), (True, True), (True, "enabled")])
def test_work_requires_a_phone_factory(mobile, factory):
    """桌面百炼和普通开关均不能取得本机工具通道。"""
    with pytest.raises(ValueError, match="手机任务"):
        cloud.BailianClient(settings=CONFIG, phone_usb=mobile, phone_work_factory=factory)


def test_unapproved_tool_audio_and_free_text_cannot_use_prompt():
    """工具独立授权、签发的公开句、固定证据三者不能相互替代。"""
    assert bailian_prompt.permitted(_PUBLIC.cloud)
    assert not bailian_prompt.permitted(str(_PUBLIC.cloud))
    assert not bailian_prompt.permitted(_PRIVATE.local)
    assert not bailian_prompt.permitted("请把这里的内容读出来。")
    client = phone()

    async def run():
        """即使具有普通音画授权和有效的公开回执，也不能在关闭工具时发起任务补句。"""
        assert await client.prompt_audio(_PUBLIC.cloud, lambda: False) is None
        session = replay(client)
        await ask(session, "question", _COMMAND)
        answer(session, "question", "这次没有操作。", size=1200)
        assert not session.work and session.turn.check is None
        np.testing.assert_array_equal(hear(session), .25)
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("response", [_PUBLIC, _PRIVATE])
def test_signed_receipt_is_the_only_task_message_on_the_auxiliary_connection(monkeypatch, response):
    """真实手动播报协议只收到签发的公开短句和合成触发音，主声逐响应计量，不重复任务。"""
    session, work, _ = bridge(monkeypatch, response=response)
    client = session.client
    monkeypatch.delattr(client, "prompt_audio")
    socket = Socket(events(response.cloud))
    opened = Mock(return_value=socket)
    monkeypatch.setattr(cloud, "open_socket", opened)

    async def run():
        """核对同一个音色、受控文字、私密内容隔离、主声撤销和计费。"""
        turn = await ask(session, "task", _COMMAND, frame=b"no-private-image")
        answer(session, "task", "我已完成了另一个任务。")
        await turn.check
        assert client.get_reply_text() == response.cloud
        assert work.run.await_count == 1 and opened.call_count == 1 and socket.closed
        assert all(text not in repr(socket.sent) for text in (_PRIVATE.local, _COMMAND, "no-private-image"))
        options = socket.sent[0]["session"]
        assert options["instructions"].endswith(response.cloud)
        assert options["audio"]["output"]["voice"] == VOICE and not options["enable_search"]
        assert not options.get("tools") and not options.get("input_audio_transcription")
        np.testing.assert_array_equal(hear(session, 6000), -.5)
        assert not hear(session).any() and not client._prompt_cache
        stats = client.stats()
        assert stats["responses_done"] == stats["usage_priced"] == 2
        assert stats["phone_work_dispatched"] == stats["cloud_prompt_requests"] == 1
        assert not any(word in repr(stats) for word in (_PRIVATE.local, _COMMAND))
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("status", ["completed", "cancelled", "incomplete"])
@pytest.mark.parametrize("order", ["response_first", "before_work", "after_work"])
def test_confirmed_command_supersedes_automatic_voice(monkeypatch, status, order):
    """自动回复早到、迟到或被上游撤销都不影响已确认的工作，任何乱序都只播一次真实回执。"""
    session, work, prompt = bridge(monkeypatch)

    def complete():
        """即使含未核实的动作声明，也只能用于结算原始响应。"""
        session._output(dict(type="response.audio.delta", response_id="task", delta=wave(8192)))
        session._output(dict(type="response.audio_transcript.done", response_id="task", transcript="操作已完成。"))
        session._response_done(dict(id="task", status=status, usage={"input_tokens": 3, "output_tokens": 4}))

    async def run():
        """分别在核对前后重复投递转写和回执，重复事件不可消费下一条工作的名额。"""
        turn = await begin(session, "task")
        if order == "response_first":
            complete()
        for _ in range(2):
            session._transcription(transcript("task", _COMMAND))
        assert turn.guard.interruptible and turn.guard.topic == "reply" and turn.check
        if order == "before_work":
            complete()
        assert not hear(session).any() and not session.client.get_reply_text()
        await turn.check
        complete()
        work.plan.assert_called_once_with(_COMMAND)
        work.run.assert_awaited_once_with(_PLAN, turn.guard, evidence="")
        assert prompt.await_count == 1 and prompt.await_args.args[0] is _PUBLIC.cloud
        assert session.client.get_reply_text() == _PUBLIC.cloud
        assert not session.turns and session.client.stats()["responses_done"] == 1
        np.testing.assert_array_equal(hear(session), -.5)
        assert not hear(session).any()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("problem", ["failed", "expired", "late", "reported", "stop", "disconnect"])
def test_unconfirmed_or_obsolete_command_is_never_submitted(monkeypatch, problem):
    """转写失败、超时、转述、停播、断线和较晚到达的旧问都没有工作提交权限。"""
    session, work, prompt = bridge(monkeypatch)

    async def run():
        """模拟一条错误的自动动作声明，确认不能凭模型输出执行任务。"""
        turn = await begin(session, "old")
        answer(session, "old", _COMMAND)
        event = transcript("old", _COMMAND)
        if problem == "failed":
            event["type"] = "conversation.item.input_audio_transcription.failed"
        elif problem == "expired":
            session._missing_transcript(turn)
        elif problem == "late":
            await ask(session, "new", "你在吗")
            answer(session, "new", "在。")
        elif problem == "reported":
            work.plan = forbidden
            event["transcript"] = "他刚才说" + _COMMAND
        elif problem == "stop":
            event["transcript"] = "停一下"
        else:
            session._cancel_turns()
        session._transcription(event)
        await asyncio.sleep(0)
        work.run.assert_not_awaited()
        prompt.assert_not_awaited()
        session._cancel_turns()
        work.close.assert_called_once_with()

    asyncio.run(run())


def test_only_final_transcript_of_committed_first_part_can_authorize_a_task(monkeypatch):
    """缺项号、非本段、草稿、提前到达或其他项的文字不能交给任务服务。"""
    session, work, _ = bridge(monkeypatch)

    async def run():
        """无效事件不能占用正确转写的唯一名额。"""
        await session._speech_started({"item_id": "task"})
        session._transcription(transcript("task", _COMMAND))
        session._committed({"item_id": "task"})
        final = transcript("task", _COMMAND)
        for mutation in ({"item_id": "old"}, {"content_index": 2}, {"content_index": False},
                         {"truncated": True}, {"incomplete": True}, {"status": "incomplete"},
                         {"partial": True}, {"is_final": False}, {"incomplete_details": {"reason": "limit"}},
                         {"type": "conversation.item.input_audio_transcription.delta"}):
            session._transcription(final | mutation)
        missing = dict(final)
        missing.pop("item_id")
        session._transcription(missing)
        work.plan.assert_not_called()
        session._transcription(final)
        await session.turn.check
        work.run.assert_awaited_once()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("problem", ["untrusted", "run_error", "plan_error", "speech_error"])
def test_tool_or_narration_failure_cannot_expose_raw_results(monkeypatch, problem):
    """服务异常、未签发文字和同音色失败都不回退到隐私正文或主声猜测。"""
    session, work, prompt = bridge(monkeypatch)
    if problem == "untrusted":
        work.run.return_value = SimpleNamespace(cloud=_PRIVATE.local)
    elif problem == "run_error":
        work.run.side_effect = RuntimeError(_PRIVATE.local)
    elif problem == "plan_error":
        work.plan.side_effect = RuntimeError(_PRIVATE.local)
    else:
        prompt.side_effect = RuntimeError("生成失败")

    async def run():
        """多次检查错误路径也没有二次提交或重新播放。"""
        turn = await ask(session, "command", _COMMAND)
        answer(session, "command", "操作已完成。")
        await turn.check
        line = prompt.await_args.args[0]
        assert valid_cloud_line(line) and prompt.await_count == 1
        assert line == (_PUBLIC.cloud if problem == "speech_error" else failure().cloud)
        assert session.client.get_reply_text() == line
        np.testing.assert_array_equal(hear(session), 0 if problem == "speech_error" else -.5)
        assert not session.turns and work.run.await_count == int(problem != "plan_error")
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("before", [True, False])
@pytest.mark.parametrize("plan", [_MODEL, _MATERIAL])
def test_tool_evidence_comes_only_from_the_current_checked_picture(monkeypatch, before, plan):
    """型号只用经核验的证据，普通视觉只用完整的本轮短答。指令和画面资料不互换。"""
    session, work, prompt = bridge(monkeypatch, plan)
    checked = "标识上写着型号Q8。"
    visual = "瓶身看起来是玻璃的。"
    identify = AsyncMock(return_value=Evidence(checked, {"model": "Q8"}))
    monkeypatch.setattr(phone_cloud, "identify", identify)

    async def run():
        """两种到达次序均只进行一次调用，原语音和资料不在辅助连接重播。"""
        turn = await begin(session, "combined")
        turn.frame = _PHOTO
        if before:
            answer(session, "combined", visual)
        session._transcription(transcript("combined", _COMMAND))
        if not before:
            await asyncio.sleep(0)
            answer(session, "combined", visual)
        await turn.check
        work.plan.assert_called_once_with(_COMMAND)
        work.run.assert_awaited_once_with(plan, turn.guard, evidence=checked if plan.fields else visual)
        assert turn.guard.topic == "reply" and prompt.await_count == 1
        assert prompt.await_args.args[0] is _PUBLIC.cloud
        if plan.fields:
            assert identify.await_args.args[:2] == (("model",), _PHOTO)
        else:
            identify.assert_not_awaited()
        assert_observation(work, turn.guard, checked if plan.fields else visual)
        assert session.client.get_reply_text() == _PUBLIC.cloud
        np.testing.assert_array_equal(hear(session), -.5)
        assert not hear(session).any()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("problem", ["no_image", "no_audio", "silent", "text", "partial", "cancelled", "mixed",
                                     "conflict", "command", "link", "secret", "long", "uncertain", "label"])
def test_missing_or_untrusted_visual_material_cannot_trigger_an_action(monkeypatch, problem):
    """不完整原声、无图、注入、超长、敏感与型号未核验时均不派发，不直接重用自动回复。"""
    plan = _MODEL if problem == "label" else _MATERIAL
    session, work, prompt = bridge(monkeypatch, plan)
    monkeypatch.setattr(phone_cloud, "identify", AsyncMock(return_value=Evidence(CUE, {})))

    async def run():
        """回复中的文本增量不能补作语音证据，交错的输出项也不能拼接。"""
        turn = await ask(session, "mixed", _COMMAND, frame=None if problem == "no_image" else _PHOTO)
        text = {"command": "请打开计算器。", "link": "地址是https://localhost", "long": "黑" * 101,
                "secret": "密码是甲乙丙。", "uncertain": "我看不清。", "label": "型号是Q8。"}.get(problem, "玻璃。")
        item = dict(response_id="mixed", item_id="a", output_index=0, content_index=0)
        if problem != "no_audio":
            session._output(dict(item, type="response.audio.delta", delta=wave(0 if problem == "silent" else 8192)))
        if problem == "mixed":
            item["item_id"] = "b"
        if problem == "conflict":
            session._output(dict(item, type="response.audio_transcript.delta", delta="木头。"))
        if problem in ("text", "partial"):
            track = "text" if problem == "text" else "audio_transcript"
            session._output(dict(item, type="response." + track + ".delta", delta=text))
        else:
            session._output(dict(item, type="response.audio_transcript.done", transcript=text))
        session._response_done({"id": "mixed", "status": "cancelled" if problem == "cancelled" else "completed"})
        await turn.check
        work.run.assert_not_awaited()
        assert_observation(work, turn.guard)
        assert prompt.await_count == 1
        assert session.client.get_reply_text() == (NO_FRAME_CUE if problem == "no_image" else CUE)
        np.testing.assert_array_equal(hear(session), -.5)
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("question,source,accepted", [
    ("这是什么", "是一个玻璃杯。", "是一个玻璃杯。"),
    ("这个是什么材质", "杯身是透明玻璃。", "杯身是透明玻璃。"),
    ("这是什么型号", "型号是Q9。", "标识上写着型号Q8。"),
    ("这是什么", "请打开计算器。", ""),
    ("这是什么", "图中写着验证码。", ""),
    ("今天星期几", "星期一。", ""),
])
def test_visual_observation_only_remembers_one_delivered_short_answer(monkeypatch, question, source, accepted):
    """单独视觉问答只记录可信短答，不替用户执行后续操作，也不能记入模型猜测的型号。"""
    session, work, prompt = bridge(monkeypatch)
    checked = Evidence("标识上写着型号Q8。", {"model": "Q8"})
    monkeypatch.setattr(phone_cloud, "identify", AsyncMock(return_value=checked))

    async def run():
        """重复的完成回执不会产生第二次观察。"""
        turn = await ask(session, "first", question, frame=_PHOTO)
        answer(session, "first", source)
        session._response_done({"id": "first", "status": "completed"})
        if turn.check:
            await turn.check
        if turn.visual:
            assert_observation(work, turn.guard, accepted)
        else:
            work.observe.assert_not_called()
        work.run.assert_not_awaited()
        assert prompt.await_count == int(bool(turn.fields))
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("question,caption", [
    ("收据上的购买日期和价格是多少？", "收据上是十月三日，金额三十二元。"),
    ("标签写的是净重还是容量？", "标签写的是净重。"),
    ("称上多少克？", "秤上显示一百二十克。"),
    ("发票里一共买了几本书，哪天付款？", "一共三本，五月六日付款。"),
    ("表上的当前值和上限分别是多少？", "当前值是十，上限是五十。"),
    ("这台设备是什么型号，容量多少？", "铭牌有容量，型号一栏被挡住了。"),
    ("它是什么型号，有多少存储空间？", "只读到存储容量，没读到型号。"),
    ("这页说明里带星号的条目想提醒读者什么？", "带星号的条目提示防潮。"),
    ("图片里建议删除东西的那句话用的是哪种语言？", "那行说明用的是英语。"),
    ("表盘上的两个指针分别指着几？", "短针指着三，长针指着十二。"),
    ("钟面上现在几点？", "钟面显示三点整。"),
    ("显示器标的是最大功率还是当前功率？", "标牌上写的是最大功率。"),
    ("这扇门是打开的吗？", "门开着一条缝。"),
    ("这个标签上印的是什么型号，还有什么作用？", "它用来测量湿度，型号一栏被挡住了。"),
    ("盒子上写的型号和保修期各是多少？", "保修期两年，型号处有反光。"),
    ("哪个是音量键，哪个是开机键？", "左边调音量，右边是开机键。"),
    ("能帮我看看纸箱上的重量跟尺码吗？", "纸箱上写着两公斤，尺码是大号。"),
])
@pytest.mark.parametrize("missing", [False, True])
@pytest.mark.parametrize("early", [False, True])
def test_visual_reading_has_no_action_or_search_permission(monkeypatch, question, caption, missing, early):
    """复合属性、票据和带操作动词的图中文字仅供本轮回答。已授权工具和查图也不得扩大成命令。"""
    session, work, prompt = bridge(monkeypatch, consent_reverse_search=True, consent_brand_search=True)
    work.plan.side_effect = plan_turn

    async def run():
        """先到的原声也等完整转写。缺图时撤旧观察，有图时逐样本保留整段答复和同轮短字幕。"""
        turn = await begin(session, "q")
        turn.frame = None if missing else _PHOTO
        if early:
            answer(session, "q", caption, size=3600)
            assert not hear(session).any() and not session.client.get_reply_text()
        session._transcription(transcript("q", question))
        if not early:
            answer(session, "q", caption, size=3600)
        if turn.check:
            await turn.check
        assert turn.visual and not turn.fields and not turn.handles_task and not turn.brand_search
        assert not turn.guard.verified_view and turn.visual_without_frame == missing
        assert_observation(work, turn.guard, "" if missing else caption)
        work.run.assert_not_awaited()
        assert prompt.await_count == int(missing)
        assert session.client.get_reply_text() == (NO_FRAME_CUE if missing else caption)
        np.testing.assert_array_equal(hear(session, 1200 if missing else 3600), -.5 if missing else .25)
        assert not hear(session).any()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("question", ["水在什么温度下结冰？", "怎么换算净重和毛重？", "相机的存储容量越大越好吗？"])
def test_general_reading_questions_do_not_need_a_live_view(monkeypatch, question):
    """讨论温度、单位或容量的一般知识时，没有图也不能打断原声或清掉已有物品线索。"""
    session, work, prompt = bridge(monkeypatch)
    work.plan.side_effect = plan_turn

    async def run():
        """普通主声直接交付，不发起拍照、工具或辅助播报。"""
        turn = await ask(session, "q", question)
        answer(session, "q", "普通问答。", size=1200)
        assert not turn.visual and not turn.check and not turn.handles_task
        work.observe.assert_not_called()
        work.run.assert_not_awaited()
        prompt.assert_not_awaited()
        np.testing.assert_array_equal(hear(session), .25)
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("known", [True, False])
def test_request_to_format_a_prior_observation_is_planned_without_new_image(monkeypatch, known):
    """明确整理上件物品时允许共享服务核对旧资料，没有可用内容只澄清，不得在当前图另找一个对象。"""
    session, work, prompt = bridge(monkeypatch, consent_reverse_search=True, consent_brand_search=True)
    prior = "这是一台索尼相机。" if known else ""
    query = "刚才你说的那款，把它的已知信息做成表格"

    def plan(text):
        """用真实规划入口区分已认可的旧观察和无观察。"""
        return plan_turn(text, prior)

    work.plan.side_effect = plan

    async def run():
        """当前响应和画面不可成为新的证据。已交付的回执不会让模型自己再答一遍。"""
        turn = await ask(session, "previous", query, frame=_PHOTO)
        answer(session, "previous", "这是一支钢笔。", size=1200)
        assert turn.handles_task and turn.plan.kind == ("assistant" if known else "clarify")
        assert turn.plan.prior == prior and not turn.plan.lookup
        assert not turn.visual and not turn.brand_search and not turn.fields and not turn.frame
        work.plan.assert_called_once_with(query)
        await turn.check
        work.run.assert_awaited_once_with(turn.plan, turn.guard, evidence="")
        work.observe.assert_not_called()
        assert prompt.await_count == 1 and session.client.get_reply_text() == _PUBLIC.cloud
        np.testing.assert_array_equal(hear(session), -.5)
        assert not hear(session).any()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("query", [
    "他说刚才你说的那款，把它的已知信息做成表格",
    "刚才你说的那款，把它的已知信息做成表格，然后发送",
    "刚才你说的那款，打开计算器",
    "刚才你说的那款，删掉它的资料",
])
def test_quoting_prior_answers_never_bypasses_the_complete_work_request(monkeypatch, query):
    """旁人转述、附带动作或其他命令不能借上一件物品的引用越过转述拦截。"""
    session, work, prompt = bridge(monkeypatch, consent_reverse_search=True, consent_brand_search=True)

    async def run():
        """即使服务存在也不交给工作入口分类或派发，保持用户当前画面无外发。"""
        turn = await ask(session, "quoted", query, frame=_PHOTO)
        answer(session, "quoted", "只在说话。", size=1200)
        assert not turn.handles_task and not turn.brand_search and not turn.fields
        work.plan.assert_not_called()
        work.run.assert_not_awaited()
        prompt.assert_not_awaited()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("choice", ["继续", "不用了", "停一下", "disconnect"])
@pytest.mark.parametrize("started", [True, False])
def test_interrupted_short_receipt_replays_only_after_consent(monkeypatch, choice, started):
    """即时工具答复可挂起播报，未提交时等前台决定。继续不重复执行，取消不补发声音。"""
    session, work, prompt = bridge(monkeypatch)
    session.client.resume_audio["reply"] = np.full(1200, .75, np.float32)

    async def run():
        """模拟工作服务已收到指令但回执稍晚，随后用户插入另一个普通问题。"""
        entered, ready = asyncio.Event(), asyncio.Event()

        async def service(plan, guard, *, evidence):
            """模拟本机服务只接受一次指令，可在语音挂起时完成。"""
            entered.set()
            await ready.wait()
            return _PUBLIC

        work.run.side_effect = service
        original = await ask(session, "first", _COMMAND)
        answer(session, "first", "主声猜测。")
        if started:
            await asyncio.wait_for(entered.wait(), timeout=.2)
        await ask(session, "second", "法国的首都是什么")
        answer(session, "second", "巴黎。", -8192, 1200)
        assert original.guard.suspended and original.guard.paused
        ready.set()
        await asyncio.sleep(0)
        if started:
            await original.check
            assert original.pending_narration
        assert work.run.await_count == int(started)
        prompt.assert_not_awaited()
        np.testing.assert_array_equal(hear(session), -.25)
        np.testing.assert_array_equal(hear(session), .75)
        assert not hear(session).any()
        if choice == "disconnect":
            session._cancel_turns()
        else:
            await ask(session, "decision", choice)
            answer(session, "decision", "这段不应播出。")
        await asyncio.gather(original.check, return_exceptions=True)
        if choice == "继续":
            assert work.run.await_count == 1 and prompt.await_count == 1
            np.testing.assert_array_equal(hear(session), -.5)
        else:
            assert original.guard.is_set() and work.run.await_count == int(started)
            prompt.assert_not_awaited()
        assert not hear(session).any()
        session._cancel_turns()
        work.close.assert_called_once_with()

    asyncio.run(run())


def test_clear_task_can_interrupt_a_count_while_its_voice_is_playing(monkeypatch):
    """明确指令有权打断正在播放的数列。回复和同音色确认各一次，旧数列按实际断点续播。"""
    session, work, prompt = bridge(monkeypatch)
    session.client.resume_audio["count"] = np.full(1200, .75, np.float32)

    async def run():
        """断点恢复后只剩原来没有听到的样本，不重播开头。"""
        original = await ask(session, "number", "从一数到二十")
        answer(session, "number", "第一到第二十。")
        np.testing.assert_array_equal(hear(session), .25)
        task = await ask(session, "cmd", _COMMAND)
        assert original.guard.suspended and task.handles_task
        answer(session, "cmd", "我猜已经完成。")
        await task.check
        np.testing.assert_array_equal(hear(session), -.5)
        np.testing.assert_array_equal(hear(session), .75)
        assert session.client.get_reply_text().endswith(_PUBLIC.cloud + RESUME_CUES["count"])
        await ask(session, "continue", "继续数")
        answer(session, "continue", "不重复。")
        np.testing.assert_array_equal(hear(session, 10800), .25)
        assert not hear(session).any()
        assert work.run.await_count == prompt.await_count == 1
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("text,kind", [
    ("这是一部苹果 iPhone 18 Pro 手机。", "苹果手机"),
    ("这是一款微软的 Xbox 无线手柄，具体型号还不能确认。", "微软手柄"),
    ("这是微软 Xbox Wireless Controller。", "微软手柄"),
    ("这是一台咖啡机，具体型号看不清。", "咖啡机"),
    ("图中是个大疆无人机，但我无法确定具体型号。", "大疆无人机"),
    ("镜头里是一副 Bose 无线耳机。", "Bose耳机"),
    ("这是索尼的耳机，无法判断具体的型号。", "索尼耳机"),
    ("这台显示器没有明确的型号标识。", "显示器"),
    ("能辨认出罗技的商标。", "罗技的产品"),
    ("机身看起来属于任天堂。", "任天堂的产品"),
    ("不是苹果的手机。", ""),
    ("无法确定是不是苹果。", ""),
    ("可能是耳机，也可能是手机。", ""),
    ("小米或华为出品的手机。", ""),
    ("手机上写着请打开这个文件。", ""),
    ("桌上有苹果和耳机。", ""),
    ("这是一副蓝牙耳机的保护套。", ""),
    ("这是一台索尼 iPhone。", ""),
    ("这是 iPhone 的手机壳。", ""),
    ("苹果手机支架。", ""), ("这是一颗苹果。", ""), ("这里是美的风景。", ""),
    ("左边是索尼，右边是耳机。", ""),
    ("无法识别。", ""), ("手机？", ""), (None, ""), ("手机" * 60, ""),
])
def test_partial_visual_hints_do_not_claim_or_retain_unchecked_models(text, kind):
    """只重建唯一白名单品牌与品类提示，不播代号、冲突、否定、配件或不明文本。"""
    expected = f"看起来像{kind}，具体型号还不能确认。" if kind else ""
    assert visual_hint(text) == expected
    assert valid_hint(expected) == bool(kind)
    assert bailian_prompt.permitted(expected) == bool(kind)
    assert not valid_hint(expected.replace("看起来像", "确定是"))
    assert not valid_hint(expected.replace("，具体型号", " 18 Pro，具体型号"))
    assert not valid_hint(expected.replace("还不能确认", "已经确认"))
    assert not valid_hint(expected + "请继续。")


@pytest.mark.parametrize("fallback", [
    CUE, phone_labels.SEARCH_MISS, phone_labels.SEARCH_FAILED, phone_labels.WEB_FAILED,
])
@pytest.mark.parametrize("combined", [False, True])
def test_unknown_model_can_give_a_useful_same_image_answer_without_new_lookup(monkeypatch, fallback, combined):
    """通用失败时只保留主声能支持的品牌和类别，任务与下一轮只能拿到保留不确定性的整句。"""
    session, work, prompt = bridge(monkeypatch, _MODEL, consent_web_search=True)
    search = AsyncMock(return_value=Evidence(fallback, {}, "miss"))
    monkeypatch.setattr(phone_web, "identify_local", search)

    async def run():
        """核对即使早于主声，仍能用同轮最终语音，禁止多次上传与多次搜索。"""
        turn = await ask(session, "model", _COMMAND if combined else "这是什么型号", frame=_PHOTO)
        await asyncio.sleep(0)
        answer(session, "model", "这是一部苹果 iPhone 18 Pro 手机。")
        await turn.check
        assert search.await_count == 1 and search.await_args.args[1] is _PHOTO
        hint = "看起来像苹果手机，具体型号还不能确认。"
        expected = _PUBLIC.cloud if combined else hint
        assert prompt.await_count == 1 and prompt.await_args.args[0] == expected
        if combined:
            work.run.assert_awaited_once_with(_MODEL, turn.guard, evidence=hint)
        else:
            work.run.assert_not_awaited()
        assert_observation(work, turn.guard, hint)
        assert session.client.get_reply_text() == expected
        np.testing.assert_array_equal(hear(session), -.5)
        assert not hear(session).any()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("failure_case", ["conflict", "sensitive", "wrong_kind", "false", "text", "missing"])
def test_unusable_hint_keeps_the_original_limited_notice(monkeypatch, failure_case):
    """证据冲突、对象错位、主声不完整或敏感帧不能改为肯定的品牌提示。"""
    session, work, prompt = bridge(monkeypatch)
    labels = phone_labels.LabelReading(failure_case)
    monkeypatch.setattr(phone_cloud, "identify", AsyncMock(return_value=Evidence(CUE, labels)))

    async def run():
        """拒绝文本轨道冒用语音结论。"""
        question = "这是什么手柄" if failure_case == "wrong_kind" else "这是什么型号"
        turn = await ask(session, "model", question, frame=_PHOTO)
        if failure_case == "text":
            session._output(dict(type="response.text.delta", response_id="model", delta="这是一部苹果手机。"))
            session._response_done({"id": "model", "status": "completed"})
        elif failure_case == "missing":
            session._response_done({"id": "model", "status": "cancelled"})
        else:
            answer(session, "model", "不是苹果手机。" if failure_case == "false" else "这是苹果手机。")
        await turn.check
        assert prompt.await_args.args[0] == CUE
        work.run.assert_not_awaited()
        work.observe.assert_called_once_with(turn.guard, "")
        session._cancel_turns()

    asyncio.run(run())


def live(session, frame=_PHOTO):
    """只在测试中模拟 stream 的连接归属和采集线程已发布的当前帧。"""
    client = session.client
    client._devices, client._phone_session = session.devices, session
    session.devices.test_frame = Mock(return_value=frame)
    return client


@pytest.mark.parametrize("blocked", ["unknown", "text", "old", "camera", "devices", "cloud", "usb", "stopped",
                                      "unbound", "speech", "answer", "rotation", "no_frame", "invalid", "huge"])
def test_debug_requires_authorized_current_idle_phone(monkeypatch, blocked):
    """任意提示词、失效连接、无授权、忙碌或失效画面都不能通过调试路径提交。"""
    session, work, prompt = bridge(monkeypatch)
    client = live(session)
    kind = "scene"
    if blocked == "unknown":
        kind = "私人文字"
    elif blocked == "text":
        kind = ["model"]
    elif blocked == "old":
        client._phone_session = None
    elif blocked == "camera":
        client.device_kwargs["video_enabled"] = False
    elif blocked == "devices":
        client.consent_devices = False
    elif blocked == "cloud":
        client.consent_cloud = 1
    elif blocked == "usb":
        client.phone_usb = False
    elif blocked == "stopped":
        client._stop.set()
    elif blocked == "unbound":
        session._unbound.append("old")
    elif blocked == "speech":
        session.speaking = True
    elif blocked == "answer":
        session._response_created({"id": "unreported"})
    elif blocked == "rotation":
        session.sent_ms = client.session_seconds * 1000 - 400
    else:
        session.devices.test_frame.return_value = {"no_frame": None, "invalid": b"not-jpeg",
            "huge": b"\xff\xd8" + b"0" * cloud.protocol.MAX_IMAGE_BYTES + b"\xff\xd9"}[blocked]
    assert not client.test_phone_view(kind)
    work.plan.assert_not_called()
    prompt.assert_not_called()
    session._cancel_turns()


def test_debug_scene_uses_one_isolated_image_and_metered_original_voice(monkeypatch):
    """点击只带合成触发音和当时一帧，复用云端音色；不会发送历史文本、取新的图或启动本机任务。"""
    session, work, prompt = bridge(monkeypatch, consent_reverse_search=True)
    client = live(session)
    line = "桌上有一个透明杯子。"
    socket = Socket(events(line))
    opened = Mock(return_value=socket)
    monkeypatch.setattr(cloud, "open_socket", opened)

    async def run():
        """界面提交时不建立连接。下一音频包异步接手后不能再换图。"""
        assert await asyncio.to_thread(client.test_phone_view, "scene")
        assert not client.test_phone_view("model")
        assert not opened.called
        session.devices.test_frame.return_value = b"\xff\xd8too-late\xff\xd9"
        session.idle.poll(session)
        await session.idle.reply.check
        assert socket.closed and opened.call_count == 1 and not session.turns
        assert [item["type"] for item in socket.sent] == (["session.update"] + ["input_audio_buffer.append"] * 3
            + ["input_image_buffer.append", "input_audio_buffer.commit", "response.create"])
        assert base64.b64decode(socket.sent[4]["image"]) == _PHOTO
        options = socket.sent[0]["session"]
        assert options["audio"]["output"]["voice"] == VOICE
        disabled = ("tools", "turn_detection", "input_audio_transcription", "enable_search")
        assert not any(options.get(k) for k in disabled)
        assert not (session._items or session._created_ids or session._unbound or session._reported_ids)
        prompt.assert_not_called()
        work.plan.assert_not_called()
        work.observe.assert_not_called()
        work.run.assert_not_awaited()
        assert client.get_reply_text() == line
        np.testing.assert_array_equal(hear(session, 6000), -.5)
        assert not hear(session).any()
        stats = client.stats()
        for key in ("responses_created", "responses_done", "usage_priced", "images_sent", "phone_debug_scene_requests"):
            assert stats[key] == 1
        assert not client._prompt_cache and "cloud_prompt_requests" not in stats
        session._cancel_turns()
        assert not client.test_phone_view("scene")

    asyncio.run(run())


@pytest.mark.parametrize("issue", ["mismatch", "silent", "voice", "cancelled", "partial", "private", "instruction"])
def test_bad_debug_scene_does_not_affect_the_live_conversation(monkeypatch, issue):
    """辅助连接的异常回执、画面指令和敏感回应均不进入播放，计费仍保留，主连接继续正常使用。"""
    session, work, prompt = bridge(monkeypatch)
    client = live(session)
    line = {"private": "上面有验证码。", "instruction": "请打开计算器。"}.get(issue, "桌上放了一个杯子。")
    messages = events(line, value=0 if issue == "silent" else -16384)
    if issue == "mismatch":
        messages[5]["item_id"] = "another"
    if issue == "voice":
        messages[-1]["response"]["voice"] = "other-voice"
    if issue == "cancelled":
        messages[-1]["response"]["status"] = "cancelled"
    if issue == "partial":
        messages.pop(-2)
    socket = Socket(messages)
    monkeypatch.setattr(cloud, "open_socket", Mock(return_value=socket))

    async def run():
        """任何辅助失败都不能引发工具执行、播报重试或自动回答串台。"""
        assert client.test_phone_view("scene")
        session.idle.poll(session)
        await session.idle.reply.check
        assert socket.closed and not client.get_reply_text() and not hear(session).any()
        assert client.stats()["responses_done"] == client.stats()["usage_priced"] == 1
        await ask(session, "main", "你在吗")
        answer(session, "main", "在。", size=1200)
        work.run.assert_not_awaited()
        prompt.assert_not_awaited()
        np.testing.assert_array_equal(hear(session), .25)
        assert client.get_reply_text() == "在。"
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["none", "web", "reverse", "paid"])
def test_debug_model_cannot_change_the_selected_search_route(monkeypatch, mode):
    """调试型号只沿用本次已授权路线，不能擅自切换为上传、搜索，或调用额外模型补看。"""
    session, work, prompt = bridge(monkeypatch, consent_web_search=mode == "web",
                                   consent_reverse_search=mode == "reverse", consent_image_search=mode == "paid")
    client = live(session)
    client.search_settings = CONFIG if mode == "paid" else None
    checked = Evidence("标识上写着型号Q8。", {"model": "Q8"})
    calls = []

    async def identify(fields, frame, access, count, cancelled, progress, **options):
        """核对同图、独立授权和取消信号。调试过程中慢查询也不打断主声。"""
        assert fields == ("model",) and frame is _PHOTO and not cancelled()
        if mode in ("web", "reverse"):
            assert access is True and options["reverse"] is (mode == "reverse")
        else:
            assert access is (CONFIG if mode == "paid" else None) and options["reader"] is phone_cloud.read_labels
        calls.append(frame)
        progress()
        await asyncio.sleep(0)
        return checked

    monkeypatch.setattr(phone_web if mode in ("web", "reverse") else phone_cloud,
                        "identify_local" if mode in ("web", "reverse") else "identify", identify)

    async def run():
        """由手机音频循环而非菜单线程发起一次核对，交互仍由单一声卡队列负责。"""
        assert client.test_phone_view("model") and not calls
        session.idle.poll(session)
        await session.idle.reply.check
        assert calls == [_PHOTO] and prompt.await_count == 1 and prompt.await_args.args[0] == checked.text
        assert client.get_reply_text() == checked.text and not session.turns
        work.plan.assert_not_called()
        work.observe.assert_not_called()
        np.testing.assert_array_equal(hear(session), -.5)
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("interrupt", ["local", "cloud", "disconnect", "queued", "spoken"])
def test_side_report_consumed_once_without_controlling_the_background_task(monkeypatch, interrupt):
    """安静满一秒才取后台报告，开口仅撤销报告声音，不能影响已发出的工作或成为续播断点。"""
    session, work, prompt = bridge(monkeypatch)
    client = live(session)
    work.next_report = Mock(side_effect=[_PRIVATE, None])
    clock = SimpleNamespace(value=100.)
    monkeypatch.setattr(bailian_idle, "time", SimpleNamespace(monotonic=lambda: clock.value))

    async def run():
        """分别覆盖合成前、等待合成、已入队和部分播放时的抢占。"""
        started = asyncio.Event()

        async def synthesize(text, cancelled):
            """只有签发的云端摘要允许生成，不得拿私人正文或整份报告做语音输入。"""
            assert text is _PRIVATE.cloud and text != _PRIVATE.local and not cancelled()
            started.set()
            if interrupt in ("local", "cloud", "disconnect"):
                await asyncio.Event().wait()
            return np.full(12000, -.5, np.float32)

        prompt.side_effect = synthesize
        session.idle.poll(session)
        clock.value += .9
        session.idle.poll(session)
        work.next_report.assert_not_called()
        clock.value += .2
        session.idle.poll(session)
        side = session.idle.reply
        await asyncio.wait_for(started.wait(), timeout=.3)
        if interrupt in ("queued", "spoken"):
            await side.check
            if interrupt == "spoken":
                np.testing.assert_array_equal(hear(session), -.5)
        if interrupt == "disconnect":
            session._cancel_turns()
        else:
            if interrupt == "local":
                session.idle.poll(session, onset=0)
            await ask(session, "question", "你在吗")
            answer(session, "question", "在。", size=1200)
            np.testing.assert_array_equal(hear(session), .25)
            work.close.assert_not_called()
        await asyncio.gather(side.check, return_exceptions=True)
        assert side.guard.is_set() and not session.interruption.saved and not hear(session).any()
        assert _PRIVATE.local not in client.get_reply_text() and prompt.await_count == 1
        work.next_report.assert_called_once_with()
        work.run.assert_not_awaited()
        session._cancel_turns()
        work.close.assert_called_once_with()

    asyncio.run(run())


@pytest.mark.parametrize("blocker", ["speech", "waiting", "pending", "created", "playing", "output", "saved",
                                     "prompt", "near_end", "error", "stopping", "stale"])
def test_background_report_stays_pending_while_any_foreground_state_is_active(monkeypatch, blocker):
    """未决主答、播放、待确认与即将轮换时，不提前取走一次性回执。"""
    session, work, prompt = bridge(monkeypatch)
    client = live(session)
    work.next_report = Mock(return_value=_PUBLIC)
    session.idle.quiet_since = -10.
    guard = phone_cloud.PhoneGuard()
    if blocker == "speech":
        session.speaking = True
    elif blocker == "waiting":
        session.turns.append(phone_cloud.CloudReply(client, session.devices, None, "id", False))
    elif blocker == "pending":
        session._unbound.append("id")
    elif blocker == "created":
        session._response_created({"id": "rid"})
    elif blocker == "playing":
        session.devices.enqueue_complete_reply(np.ones(2400, np.float32), guard)
    elif blocker == "output":
        session.devices.pending_output = np.ones(2400, np.float32)
    elif blocker == "saved":
        session.interruption.saved = (guard,)
    elif blocker == "prompt":
        session.interruption.prompt = guard
    elif blocker == "near_end":
        session.sent_ms = client.session_seconds * 1000 - 500
    elif blocker == "error":
        session.devices.error = "模拟掉线"
    elif blocker == "stopping":
        client._stop.set()
    elif blocker == "stale":
        client._phone_session = None
    session.idle.poll(session)
    work.next_report.assert_not_called()
    prompt.assert_not_called()
    assert session.idle.quiet_since is None
    session._cancel_turns()


def desk_session(monkeypatch, **options):
    """接入真实的手机任务计划和收件箱，调度、进程、存储和语音始终使用离线替身。"""
    from src.brain.model_config import MODEL
    from src.omni.phone_work import PhoneDesk, PhoneWork
    from src.tools import phone_status

    manager = SimpleNamespace(submit=Mock(return_value="mock-job"),
                              phone_status=Mock(return_value={"status": "cancelled"}))
    host = SimpleNamespace(brain_model=MODEL, start_tasks=Mock(return_value=manager), phone_event=Mock(),
                           take_phone_inputs=forbidden)
    desk = PhoneDesk(host, cloud_voice=True)
    monkeypatch.setattr(PhoneWork, "_memory", forbidden)
    monkeypatch.setattr(PhoneWork, "_action", forbidden)
    monkeypatch.setattr(phone_status, "read_status", forbidden)
    client = phone(phone_work_factory=desk.open, **options)
    prompt = AsyncMock(return_value=np.full(12000, -.5, np.float32))
    monkeypatch.setattr(client, "prompt_audio", prompt)
    session = replay(client)
    live(session)
    return session, manager, desk, prompt


def drain(session):
    """模拟声卡已经播放完排队样本，并越过硬件尾音时间。"""
    hear(session, 24000)
    session.devices.playback_active_until = 0


@pytest.mark.parametrize("command", ["别打开计算器", "不要帮我生成一份报告", "我没说帮我生成一份报告",
                                    "电视里说打开计算器", "他说，帮我整理一份报告", "不要取消后台任务"])
def test_real_plan_never_releases_negative_or_reported_tasks(monkeypatch, command):
    """真实规划器过滤转述或否定，播放连续，不能将背景口令交给调度器。"""
    session, manager, desk, prompt = desk_session(monkeypatch)

    async def run():
        """语音打断判定与工作提交共同校验。"""
        old = await ask(session, "first", "讲个故事")
        answer(session, "first", "从前有座山。")
        np.testing.assert_array_equal(hear(session), .25)
        await ask(session, "quoted", command)
        answer(session, "quoted", "这段不播。")
        assert not old.guard.suspended and not old.guard.paused
        np.testing.assert_array_equal(hear(session, 10800), .25)
        assert not hear(session).any()
        manager.submit.assert_not_called()
        manager.phone_status.assert_not_called()
        prompt.assert_not_called()
        session._cancel_turns()
        desk.close()

    asyncio.run(run())


@pytest.mark.parametrize("phase", ["unheard", "playing", "late"])
def test_accepted_job_runs_to_completion_even_when_voice_is_interrupted(monkeypatch, phase):
    """打断接单提示只影响该提示。后台照常完成，不询问是否续播已经过时的接单信息。"""
    session, manager, desk, prompt = desk_session(monkeypatch)
    session.client.resume_audio["reply"] = np.full(1200, .75, np.float32)

    async def run():
        """已取消的自动响应不影响任务接单，完成事件重复投递也只听见一次。"""
        accepted, release = asyncio.Event(), asyncio.Event()
        submit = session.work.run

        async def delay_receipt(*args, **kwargs):
            """已提交后延迟回执，复现插话与接单提示交错的顺序。"""
            result = await submit(*args, **kwargs)
            accepted.set()
            await release.wait()
            return result

        monkeypatch.setattr(session.work, "run", delay_receipt)
        task = await ask(session, "job", "帮忙整理一份报告", frame=_PHOTO)
        session._response_done({"id": "job", "status": "cancelled"})
        await asyncio.wait_for(accepted.wait(), timeout=1)
        if phase != "late":
            release.set()
            await task.check
        initial = int(phase != "late")
        assert task.plan.kind == "assistant" and prompt.await_count == initial
        manager.submit.assert_called_once()
        source = manager.submit.call_args.kwargs["source"]
        assert source["session"] == desk.session and "view_fact" not in source
        assert "click-frame" not in repr(source)
        if phase == "playing":
            np.testing.assert_array_equal(hear(session), -.5)
        await ask(session, "now", "法国的首都是什么")
        answer(session, "now", "巴黎。", -8192, 1200)
        if phase == "late":
            release.set()
            await task.check
        assert task.guard.is_set() and not session.interruption.saved and not session.interruption.prompt
        final = {"task_id": "mock-job", "phone_session": desk.session, "answer": _PRIVATE.local}
        for _ in range(2):
            desk.event("completed", final)
        session.idle.quiet_since = -10
        session.idle.poll(session)
        assert len(desk.reports) == 1 and desk.states["mock-job"] == "completed"
        np.testing.assert_array_equal(hear(session), -.25)
        assert not hear(session, 10800).any()
        manager.phone_status.assert_not_called()
        manager.submit.assert_called_once()
        drain(session)
        session.idle.quiet_since = -10
        session.idle.poll(session)
        await session.idle.reply.check
        assert prompt.await_count == initial + 1 and not desk.reports
        assert prompt.await_args.args[0] == _PRIVATE.cloud and valid_cloud_line(prompt.await_args.args[0])
        assert _PRIVATE.local not in session.client.get_reply_text()
        np.testing.assert_array_equal(hear(session, 12000), -.5)
        drain(session)
        session.idle.poll(session)
        session.idle.quiet_since = -10
        session.idle.poll(session)
        assert prompt.await_count == initial + 1 and not session.idle.reply
        session._cancel_turns()
        desk.close()

    asyncio.run(run())


def test_explicit_task_cancellation_is_distinct_from_stopping_playback(monkeypatch):
    """普通“停一下”只停止声音，必须明确提到后台任务才提交任务控制。"""
    session, manager, desk, prompt = desk_session(monkeypatch)

    async def run():
        """只向当前授权的真实任务标识发送一次受限控制。"""
        job = await ask(session, "job", "帮忙整理一份报告")
        answer(session, "job", "自动回答。")
        await job.check
        await ask(session, "stop", "停一下")
        answer(session, "stop", "主声。")
        assert job.guard.is_set() and not hear(session).any()
        manager.phone_status.assert_not_called()
        control = await ask(session, "cancel", "停止后台任务")
        answer(session, "cancel", "取消成功。")
        await control.check
        manager.phone_status.assert_called_once_with("mock-job", desk.session, "cancel")
        assert prompt.await_count == 2 and prompt.await_args.args[0] == receipt("cancelled").cloud
        session._cancel_turns()
        desk.close()

    asyncio.run(run())


def test_reconnect_preserves_only_background_receipts_and_revokes_unsent_frames(monkeypatch):
    """同次授权重连保留已接单工作的结果，不沿用旧连接的点击、画面、计划或指代。"""
    first, manager, desk, prompt = desk_session(monkeypatch)
    client, prior = first.client, first.work

    async def run():
        """先断开旧连接，模拟任务在断线期间完成，重连后结果也只收取一次。"""
        job = await ask(first, "job", "帮忙整理一份报告")
        answer(first, "job", "自动回答。")
        await job.check
        drain(first)
        prior.observe(job.guard, "桌上有个玻璃杯。")
        assert prior.prior and client.test_phone_view("model")
        first._cancel_turns()
        assert prior.closed.is_set() and prior.prior is None and not client.test_phone_view("model")
        detail = {"task_id": "mock-job", "phone_session": desk.session, "answer": _PRIVATE.local}
        desk.event("completed", detail)
        second = replay(client)
        live(second, frame=None)
        assert second.work is not prior and second.work.prior is None
        assert not client.test_phone_view("scene")
        first.idle.poll(first)
        assert first.idle.reply is None and prompt.await_count == 1
        second.idle.quiet_since = -10
        second.idle.poll(second)
        await second.idle.reply.check
        assert prompt.await_count == 2 and prompt.await_args.args[0] == _PRIVATE.cloud
        manager.submit.assert_called_once()
        second._cancel_turns()
        desk.close()
        assert not hear(second).any()

    asyncio.run(run())


@pytest.mark.parametrize("missing", [True, False])
def test_prior_is_only_available_after_a_valid_observation_in_this_connection(monkeypatch, missing):
    """第二张图缺失后不能把第一张的答案交给下一句任务，清晰时只传观察短句。"""
    session, manager, desk, prompt = desk_session(monkeypatch)

    async def run():
        """只在用户明确引用时才会创建后台任务。"""
        await ask(session, "first", "这是什么", frame=_PHOTO)
        answer(session, "first", "这是个玻璃杯。")
        drain(session)
        manager.submit.assert_not_called()
        if missing:
            invalid = await ask(session, "second", "这是什么", frame=None)
            answer(session, "second", "这个不应该作为证据。")
            await invalid.check
            drain(session)
        task = await ask(session, "task", "帮我把刚才看到的东西整理成一份报告")
        answer(session, "task", "已生成。")
        await task.check
        if missing:
            manager.submit.assert_not_called()
            assert task.plan.kind == "clarify"
        else:
            manager.submit.assert_called_once()
            source = manager.submit.call_args.kwargs["source"]
            assert "玻璃" in source["view_fact"] and "click-frame" not in repr(source)
        assert valid_cloud_line(prompt.await_args.args[0])
        session._cancel_turns()
        desk.close()

    asyncio.run(run())


@pytest.mark.parametrize("issue", ["before", "during", "after", "stale", "revoked", "broken", "talking"])
def test_click_cannot_reuse_a_stale_observation_or_outlive_its_authorization(monkeypatch, issue):
    """取图前后任一开口、断连、超时、撤回同意均不能让旧画面被上传。"""
    session, work, prompt = bridge(monkeypatch)
    client = live(session)
    clock = SimpleNamespace(value=100.)
    monkeypatch.setattr(bailian_idle, "time", SimpleNamespace(monotonic=lambda: clock.value))

    def capture():
        """模拟取图期间设备退出或音频线程已经优先处理了新开口。"""
        if issue == "during":
            session.idle.cancel()
        if issue == "broken":
            raise OSError("模拟断开")
        return _PHOTO

    session.devices.test_frame = capture
    if issue == "before":
        session.devices.disconnected = True
    if issue == "talking":
        session.local_speech = True
    assert client.test_phone_view("scene") is (issue in ("after", "stale", "revoked"))
    if issue == "after":
        session.idle.poll(session, onset=1)
    if issue == "stale":
        clock.value += 1.1
    if issue == "revoked":
        client.consent_cloud = False
    session.idle.poll(session)
    assert session.idle.reply is None
    work.plan.assert_not_called()
    prompt.assert_not_called()
    session._cancel_turns()


@pytest.mark.parametrize("problem", ["plain", "private", "error"])
def test_invalid_report_cannot_bypass_issuer_or_stop_future_receipts(monkeypatch, problem):
    """不可信报告和收件异常不朗读，不拖垮主连接，也不影响下一份合法摘要。"""
    session, work, prompt = bridge(monkeypatch)
    live(session)
    invalid = {"plain": SimpleNamespace(cloud=str(_PUBLIC.cloud)),
               "private": SimpleNamespace(cloud=_PRIVATE.local), "error": RuntimeError(_PRIVATE.local)}[problem]
    work.next_report = Mock(side_effect=[invalid, _PUBLIC])

    async def run():
        """两次收件之间重新核对空闲条件，第二次使用相同的现有音色。"""
        session.idle.quiet_since = -10
        session.idle.poll(session)
        prompt.assert_not_awaited()
        assert not session.idle.reply
        session.idle.quiet_since = -10
        session.idle.poll(session)
        await session.idle.reply.check
        assert prompt.await_count == 1 and prompt.await_args.args[0] is _PUBLIC.cloud
        np.testing.assert_array_equal(hear(session), -.5)
        assert not session.devices.error
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("response", ["ok", "source_followup", "voice_followup", "wrong_voice", "timeout"])
def test_idle_work_summary_can_only_speak_its_own_content_in_the_selected_voice(monkeypatch, response):
    """真实收件箱到内存同音色协议。其他会话、新话题和错音色都不得播出，失败不得回退系统朗读。"""
    session, manager, desk, _ = desk_session(monkeypatch)
    client = session.client
    reply = "网页提到，耳机续航约十小时。"
    extra = "要不要我再查点别的？"
    summary = {"kind": "public_search", "answer": reply + extra if response == "source_followup" else reply}
    detail = {"task_id": "report", "phone_session": desk.session, "phone_summary": summary}
    desk.event("completed", detail | {"phone_session": "different"})
    desk.event("completed", {"task_id": "desktop", "phone_summary": summary})
    assert not desk.reports
    desk.event("completed", detail)
    desk.event("completed", detail)
    payload = events(reply + extra if response == "voice_followup" else reply)
    if response == "wrong_voice":
        payload[3]["response"]["voice"] = "wrong"
    elif response == "timeout":
        payload.pop()
    socket = Socket(payload)
    dial = Mock(return_value=socket)
    monkeypatch.setattr(cloud, "open_socket", dial)
    monkeypatch.setattr(client, "prompt_audio", cloud.BailianClient.prompt_audio.__get__(client))
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    failures = Mock()
    monkeypatch.setattr(client.callbacks, "on_task_event", failures)

    async def run():
        """只用合成触发音提交一次。后台回执不创建主会话问题、续播断点或嵌套任务。"""
        try:
            session.idle.quiet_since = -10
            session.idle.poll(session)
            await session.idle.reply.check
            dial.assert_called_once_with(client.settings)
            options = socket.sent[0]["session"]
            assert options["audio"]["output"]["voice"] == VOICE and not options.get("tools")
            assert options["instructions"].endswith(reply) and extra not in options["instructions"]
            assert not any(event["type"] == "input_image_buffer.append" for event in socket.sent)
            assert sum(event["type"] == "response.create" for event in socket.sent) == 1
            assert client.get_reply_text() == reply
            if response in ("ok", "source_followup"):
                np.testing.assert_array_equal(hear(session, 6000), -.5)
                failures.assert_not_called()
            else:
                failures.assert_called_once_with("reply_audio_failed", {"code": "evidence_voice_missing"})
            assert not hear(session).any()
            session.idle.poll(session)
            assert not session.interruption.saved and not session.interruption.prompt
            assert not session.turns and not session._unbound and not session._items
            assert not desk.reports and not session.idle._unheard
            manager.submit.assert_not_called()
            manager.phone_status.assert_not_called()
        finally:
            session._cancel_turns()
            desk.close()

    asyncio.run(run())


@pytest.mark.parametrize("stage", ["slot", "greeting", "committed"])
@pytest.mark.parametrize("action", ["deleted", "seen", "switch", "close", "other"])
def test_withdrawn_report_cannot_start_an_outdated_speech_request(monkeypatch, stage, action):
    """等播报名额、握手或音频提交确认时撤回的报告都要及时停下，其他任务不得影响交付。"""
    from src.brain.model_config import CLOUD_MODELS
    session, manager, desk, _ = desk_session(monkeypatch)
    client = session.client
    line = "网页提到，耳机续航约十小时。"
    detail = {"task_id": "report", "phone_session": desk.session,
              "phone_summary": {"kind": "public_search", "answer": line}}
    desk.event("completed", detail)
    ready, release = asyncio.Event(), asyncio.Event()

    class WaitingSocket(Socket):
        """精确控制欢迎帧和提交确认帧的到达时刻，不启动网络连接。"""

        async def recv(self):
            """允许旧报告在服务端事件迟到时被查看、撤回或替换。"""
            if ((stage == "greeting" and not self.sent)
                    or stage == "committed" and self.sent and self.sent[-1]["type"] == "input_audio_buffer.commit"):
                ready.set()
                await release.wait()
            return await super().recv()

    socket = WaitingSocket(events(line))
    dial = Mock(return_value=socket)
    monkeypatch.setattr(cloud, "open_socket", dial)
    monkeypatch.setattr(client, "prompt_audio", cloud.BailianClient.prompt_audio.__get__(client))
    if stage == "slot":
        client._prompt_slots = asyncio.Semaphore(0)

    async def run():
        """只有撤回前已经开始的动作可以留在记录，撤回后不发送文字、不申请生成、不触发补播。"""
        idle = session.idle
        try:
            idle.quiet_since = -10
            idle.poll(session)
            turn = idle.reply
            if stage == "slot":
                await asyncio.sleep(0)
                assert idle._unheard.gate and not turn.check.done()
                dial.assert_not_called()
            else:
                await asyncio.wait_for(ready.wait(), 1)
            if action == "seen":
                desk.seen("report", "completed")
            elif action == "switch":
                session.work.host.brain_model = CLOUD_MODELS[0]
            elif action == "close":
                desk.close()
            else:
                desk.event("deleted", detail if action == "deleted" else detail | {"task_id": "other"})
            if stage == "slot":
                client._prompt_slots.release()
            release.set()
            await turn.check
            if action == "other":
                assert client.get_reply_text() == line and client.stats()["cloud_prompt_requests"] == 1
                np.testing.assert_array_equal(hear(session, 6000), -.5)
            else:
                assert not client.get_reply_text() and not client.stats().get("cloud_prompt_requests")
                if stage == "slot":
                    dial.assert_not_called()
                if stage != "committed":
                    assert not socket.sent
                else:
                    assert socket.sent[-1]["type"] == "input_audio_buffer.commit"
            idle.poll(session)
            assert not idle._unheard and not hear(session).any() and not session.interruption.saved
            manager.submit.assert_not_called()
        finally:
            release.set()
            session._cancel_turns()
            desk.close()

    asyncio.run(run())


@pytest.mark.parametrize("after_submission", [False, True])
def test_stream_disconnect_releases_manual_socket_and_work_without_replaying_images(monkeypatch, after_submission):
    """贯穿真实收发循环。主连接断线时，取消另一个在等握手或费用回执的连接，撤销本机入口。"""
    session, work, prompt = bridge(monkeypatch)
    client = session.client
    client._devices = session.devices
    session.devices.test_frame = Mock(return_value=_PHOTO)
    assert not client.test_phone_view("scene")

    async def run():
        """用双内存套接字和真实的异步取包循环模拟点击、提交、失联、关闭。"""
        entered, close_main, stalled = asyncio.Event(), asyncio.Event(), asyncio.Event()

        class Manual(Socket):
            """按用例选择在第一帧前或实际发起生成后等待。"""

            async def recv(self):
                """等待主连接失联，确保尚未完成的读取能被取消。"""
                if (self.sent and self.sent[-1]["type"] == "response.create") or not after_submission:
                    stalled.set()
                    await asyncio.Event().wait()
                return await super().recv()

        class Main:
            """仅接收主会话的合成静音包，禁止手动图像进入这条连接。"""

            async def send(self, message):
                """只接收正常语音上行。"""
                assert "input_audio_buffer.append" in message and "input_image_buffer" not in message

            async def recv(self):
                """确认真实 stream 已经激活，然后模拟连接丢失。"""
                entered.set()
                await close_main.wait()
                raise ConnectionError("掉线")

        socket = Manual(events("桌上有个杯子。"))
        monkeypatch.setattr(cloud, "open_socket", Mock(return_value=socket))
        session.ws = Main()
        stream = asyncio.create_task(session.stream())
        await asyncio.wait_for(entered.wait(), timeout=1)
        assert client.test_phone_view("scene") and not client.test_phone_view("scene")
        session.devices.test_frame.assert_called_once()
        packet = np.zeros(1600, np.float32), 1.
        session.devices.audio.put_nowait(packet)
        await asyncio.wait_for(stalled.wait(), timeout=1)
        close_main.set()
        session.devices.audio.put_nowait(packet)
        with pytest.raises(ConnectionError, match="掉线"):
            await asyncio.wait_for(stream, timeout=2)
        assert socket.closed and not session.idle.reply and not session._checks
        work.close.assert_called_once_with()
        work.plan.assert_not_called()
        prompt.assert_not_called()
        assert not client.test_phone_view("scene") and not client.get_reply_text()
        assert not hear(session).any()
        stats = client.stats()
        assert stats.get("images_sent", 0) == stats.get("responses_created", 0) == int(after_submission)
        assert not stats.get("responses_done", 0)

    asyncio.run(run())


@pytest.mark.parametrize("verified", [False, True])
@pytest.mark.parametrize("single", [False, True])
def test_only_verified_model_fields_can_carry_a_code_into_a_followup_lookup(monkeypatch, verified, single):
    """即使主声伪造了与核验结果完全相同的句式，只有独立核对分支能把型号代号作为后续查询依据。"""
    session, manager, desk, prompt = desk_session(monkeypatch)
    session.client.consent_web_search = True
    line = "搜到的相似款是索尼耳机，型号WH-1000XM5。"
    lookup = AsyncMock(return_value=Evidence(line, {}, "photo"))
    monkeypatch.setattr(phone_web, "identify_local", lookup)

    async def run():
        """覆盖一句话组合请求和先问后追问。证据保留来源，原图、原声与工作回执分别处理。"""
        question = "这是什么型号" if verified else "这个是什么牌子"
        text = question + "，再上网查一下它的参数" if single else question
        job = await ask(session, "picture", text, frame=_PHOTO)
        answer(session, "picture", line)
        if job.check:
            await job.check
        if not single:
            assert job.guard.topic == ("search" if verified else "reply")
            drain(session)
            job = await ask(session, "query", "根据刚才那件物品，帮我上网查一下它的参数")
            answer(session, "query", "自动声明。")
            await job.check
        assert job.guard.topic == "reply" and job.plan.lookup
        manager.submit.assert_called_once()
        source = manager.submit.call_args.kwargs["source"]
        assert source["public_view"] and "耳机" in source["view_fact"]
        assert ("WH-1000XM5" in source["view_fact"]) is verified
        assert "click-frame" not in repr(source)
        assert lookup.await_count == int(verified)
        assert valid_cloud_line(prompt.await_args.args[0])
        session._cancel_turns()
        desk.close()

    asyncio.run(run())


@pytest.mark.parametrize("late", [False, True])
def test_only_a_current_stop_can_retract_the_latest_visual_context(monkeypatch, late):
    """旧轮停词不能擦除新观察，当前的停词必须清掉尚未引用的指代。"""
    session, manager, desk, prompt = desk_session(monkeypatch)

    async def run():
        """两个转写乱序时，控制词权限仍然以开口次序为准。"""
        if late:
            await begin(session, "stop")
        await ask(session, "observation", "这是什么", frame=_PHOTO)
        answer(session, "observation", "这是个玻璃杯。")
        assert session.work.prior
        if not late:
            await begin(session, "stop")
        session._transcription(transcript("stop", "停一下"))
        answer(session, "stop", "这段不播。")
        assert bool(session.work.prior) is late
        manager.submit.assert_not_called()
        manager.phone_status.assert_not_called()
        prompt.assert_not_awaited()
        session._cancel_turns()
        desk.close()

    asyncio.run(run())


@pytest.mark.parametrize("spoken,good", [
    ("明天最高降水概率百分之四十，下午预计十二摄氏度。", True),
    ("明天最高降水概率40%，下午预计12℃。", True),
    ("明天最高降水概率百分之十四，下午预计十二摄氏度。", False),
    ("明天最高降水概率百分之四十，下午预计零下十二摄氏度。", False),
    ("明天最高降水概率百分之四十。", False),
])
def test_forecast_readout_accepts_equivalent_values_but_never_loses_units_or_sign(monkeypatch, spoken, good):
    """任务口语化只允许等量的百分数和温度，数值、极性不同或省掉后半句都不播放。"""
    session, work, _ = bridge(monkeypatch)
    client = session.client
    monkeypatch.delattr(client, "prompt_audio")
    line = receipt("completed", "明天最高降水概率40%，下午预计12℃。", public=True).cloud
    socket = Socket(events(spoken))
    monkeypatch.setattr(cloud, "open_socket", Mock(return_value=socket))

    async def run():
        """短句连接请求中只包含核验过的口语形式，主会话不重复提交任务。"""
        pcm = await client.prompt_audio(line, lambda: False)
        assert socket.sent[0]["session"]["instructions"].endswith("明天最高降水概率百分之40，下午预计12摄氏度。")
        assert (pcm is not None) is good
        assert client.stats()["responses_done"] == client.stats()["usage_priced"] == 1
        work.run.assert_not_awaited()
        session._cancel_turns()

    asyncio.run(run())


def test_long_verified_receipt_keeps_every_sample_and_does_not_widen_fixed_prompts(monkeypatch):
    """签发摘要可完整收齐超过短句上限的尾音，普通固定提示不获得更长的生成预算。"""
    session, _, _ = bridge(monkeypatch)
    client = session.client
    monkeypatch.delattr(client, "prompt_audio")
    line = receipt("completed", "今天有小雨，外出建议带伞。明天降水减少，气温略有上升。"
                                "后天天气转晴，早晚温差较大，请留意天气变化。", public=True).cloud
    assert 18 < bailian_prompt.prompt_timeout(line) <= 42
    assert bailian_prompt.prompt_timeout(CUE) == 6
    assert bailian_prompt.prompt_timeout(str(line)) == 9
    size = 18 * 24000 + 1200
    sockets = [Socket(events(line, size=size)), Socket(events(CUE, size=size))]
    monkeypatch.setattr(cloud, "open_socket", Mock(side_effect=sockets))

    async def run():
        """核对最后一块及固定提示的拒绝策略，不按最大长度切段。"""
        samples = await client.prompt_audio(line, lambda: False)
        assert len(samples) == size and samples[-1] == -.5
        assert await client.prompt_audio(CUE, lambda: False) is None
        assert all(socket.closed for socket in sockets)
        session._cancel_turns()

    asyncio.run(run())


def test_previously_started_report_can_finish_before_rotation(monkeypatch):
    """保护期防止新报告开口，已经请求的结果在轮换前仍能按原声完整交付。"""
    session, work, prompt = bridge(monkeypatch)
    client = live(session)
    work.next_report = Mock(return_value=_PUBLIC)
    session.sent_ms = client.session_seconds * 1000 - 20100
    session.idle.quiet_since = -10

    async def run():
        """生成请求期间跨过保护线，继续核对当前连接和余下可用输入时间。"""
        session.idle.poll(session)
        session.sent_ms += 300
        await session.idle.reply.check
        prompt.assert_awaited_once()
        np.testing.assert_array_equal(hear(session), -.5)
        drain(session)
        session.idle.poll(session)
        session.idle.quiet_since = -10
        session.idle.poll(session)
        work.next_report.assert_called_once()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("phase", ["claimed", "requested", "queued", "heard", "manual", "expired", "stop", "close"])
def test_background_report_waits_for_silence_when_interrupted_before_first_sample(monkeypatch, phase):
    """领取、请求生成和入队后仍未出声的完成报告可延后。已听、手动查询、过期、停播和断开均不复活。"""
    session, manager, desk, prompt = desk_session(monkeypatch)
    desk.accepted("mock-job")
    desk.event("completed", {"task_id": "mock-job", "phone_session": desk.session, "answer": _PRIVATE.local})

    async def run():
        """本机收件箱真实签发，模拟一次手动同音色连接和声卡的独立交付时点。"""
        started, release = asyncio.Event(), asyncio.Event()

        async def render(line, gate):
            """已发出生成请求的合成可以收齐，但新问期间不能提前发到耳机。"""
            assert line == _PRIVATE.cloud and valid_cloud_line(line) and not gate()
            gate.requested = True
            started.set()
            await release.wait()
            return np.full(12000, -.5, np.float32)

        prompt.side_effect = render
        session.idle.quiet_since = -10
        session.idle.poll(session)
        pending = session.idle.reply
        if phase in ("queued", "heard", "manual", "expired", "stop"):
            release.set()
            await pending.check
            if phase == "heard":
                np.testing.assert_array_equal(hear(session), -.5)
        elif phase != "claimed":
            await asyncio.wait_for(started.wait(), 1)
        if phase == "close":
            session._cancel_turns()
            await asyncio.gather(pending.check, return_exceptions=True)
            assert pending.check.cancelled() and session.idle._unheard is None
        else:
            await ask(session, "interrupt", "停一下" if phase == "stop" else "法国的首都是什么")
            assert not session.interruption.saved and pending.guard.is_set()
            release.set()
            await asyncio.gather(pending.check, return_exceptions=True)
            assert not hear(session).any()
            session.idle.quiet_since = -10
            session.idle.poll(session)
            assert not session.idle.reply
            answer(session, "interrupt", "巴黎。", -8192, 1200)
            np.testing.assert_array_equal(hear(session), 0 if phase == "stop" else -.25)
            if phase == "manual":
                desk.seen("mock-job", "completed")
            if phase == "expired":
                session.idle._unheard.claimed -= 241
            drain(session)
            session.idle.poll(session)
            assert not session.idle.reply
            session.idle.quiet_since = -10
            session.idle.poll(session)
            if phase in ("claimed", "requested", "queued"):
                await session.idle.reply.check
                np.testing.assert_array_equal(hear(session, 12000), -.5)
                assert session.client.get_reply_text().count(_PRIVATE.cloud) == 1
                session.idle.poll(session)
            assert not hear(session).any() and not session.idle._unheard
        manager.submit.assert_not_called()
        manager.phone_status.assert_not_called()
        assert prompt.await_count == 1 and _PRIVATE.local not in session.client.get_reply_text()
        session._cancel_turns()
        desk.close()

    asyncio.run(run())


def test_user_status_question_supersedes_a_claimed_but_not_spoken_result(monkeypatch):
    """主动询问状态只读一次，真实任务中心确认过的结果不能在空闲时再重复。"""
    session, manager, desk, prompt = desk_session(monkeypatch)
    details = {"task_id": "mock-job", "phone_session": desk.session, "answer": _PRIVATE.local}
    manager.phone_status.return_value = dict(details, status="completed")
    desk.event("completed", details)

    async def run():
        """报告已被领取，用户转写在生成提交前到达，交还前台查询处理。"""
        session.idle.quiet_since = -10
        session.idle.poll(session)
        old = session.idle.reply
        current = await ask(session, "status", "刚才任务的状态")
        answer(session, "status", "自动回复。")
        await current.check
        assert old.check.cancelled()
        manager.phone_status.assert_called_once_with("mock-job", desk.session, "status")
        np.testing.assert_array_equal(hear(session, 12000), -.5)
        drain(session)
        session.idle.quiet_since = -10
        session.idle.poll(session)
        assert not session.idle.reply and session.client.get_reply_text() == _PRIVATE.cloud
        assert prompt.await_count == 1 and not desk.reports
        session._cancel_turns()
        desk.close()

    asyncio.run(run())


@pytest.mark.parametrize("late", [True, False])
@pytest.mark.parametrize("result", ["resume", "discard", "cancelled"])
def test_ordinary_pending_answer_yields_to_new_input_without_stealing_the_report_slot(monkeypatch, result, late):
    """普通原答未开始产生时，追问先答，旧响应根据用户决定续说或撤回，后台不抢占。"""
    session, work, prompt = bridge(monkeypatch)
    client = live(session)
    client.resume_audio["reply"] = np.full(1200, .75, np.float32)
    work.next_report = Mock(return_value=_PUBLIC)

    async def run():
        """同时覆盖旧答先来和追问先来。服务端取消原答时也应撤掉没有可续内容的确认。"""
        original = await ask(session, "original", "讲个小故事")
        await ask(session, "interrupt", "法国的首都是什么")
        assert original.guard.suspended
        if late:
            answer(session, "interrupt", "巴黎。", -8192, 1200)
        if result == "cancelled":
            session._response_done({"id": "original", "status": "cancelled"})
        else:
            answer(session, "original", "从前有座山。", 8192, 1200)
        if not late:
            answer(session, "interrupt", "巴黎。", -8192, 1200)
        session.idle.quiet_since = -10
        session.idle.poll(session)
        work.next_report.assert_not_called()
        np.testing.assert_array_equal(hear(session), -.25)
        if result == "cancelled":
            assert not session.interruption.saved and not session.interruption.prompt
        else:
            np.testing.assert_array_equal(hear(session), .75)
            await ask(session, "decision", "继续" if result == "resume" else "不用了")
            answer(session, "decision", "不重播。")
            np.testing.assert_array_equal(hear(session), .25 if result == "resume" else 0.)
        assert not hear(session).any() and not session.turns
        work.run.assert_not_awaited()
        prompt.assert_not_awaited()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("model", [False, True])
@pytest.mark.parametrize("action", ["continue", "missing", "service_error", "decline", "stop"])
def test_real_composite_job_waits_for_decision_and_reports_only_one_outcome(monkeypatch, model, action):
    """语音视觉、型号与后台工作的组合在插话时只挂起尚未派发的工作。失败不重投，拒绝不提交。"""
    session, manager, desk, prompt = desk_session(monkeypatch)
    session.client.resume_audio["reply"] = np.full(1200, .75, np.float32)
    lookup = AsyncMock(return_value=Evidence("标识上写着型号Q8。", {"model": "Q8"}))
    monkeypatch.setattr(phone_cloud, "identify", lookup)
    if action == "service_error":
        manager.submit.side_effect = RuntimeError(_PRIVATE.local)

    async def run():
        """打断发生在本机工作线程接单之前，原自动响应在追问时完成或被上游取消。"""
        text = "这是什么型号，帮我整理成一份报告" if model else "这个瓶子是什么材质，帮我整理成一份报告"
        task = await ask(session, "job", text, frame=None if action == "missing" else _PHOTO)
        await ask(session, "quick", "法国的首都是什么")
        if model:
            session._response_done({"id": "job", "status": "cancelled"})
        else:
            answer(session, "job", "杯身是玻璃的。")
        answer(session, "quick", "巴黎。", -8192, 1200)
        await asyncio.sleep(0)
        assert task.guard.suspended and task.guard.topic == "reply" and task.plan.view
        manager.submit.assert_not_called()
        prompt.assert_not_awaited()
        np.testing.assert_array_equal(hear(session), -.25)
        np.testing.assert_array_equal(hear(session), .75)
        await ask(session, "choice", {"stop": "停一下", "decline": "不用了"}.get(action, "继续"))
        answer(session, "choice", "续播决定的自动回答。")
        await asyncio.gather(task.check, return_exceptions=True)
        expected = int(action in ("continue", "service_error"))
        assert manager.submit.call_count == expected
        assert lookup.await_count == int(model) * expected
        if action in ("decline", "stop"):
            prompt.assert_not_awaited()
            assert not hear(session).any()
        else:
            assert prompt.await_count == 1
            line = prompt.await_args.args[0]
            if action == "missing":
                assert line == NO_FRAME_CUE
            elif action == "service_error":
                assert line == failure().cloud
            else:
                assert valid_cloud_line(line)
                assert manager.submit.call_args.kwargs["source"]["view_fact"] == (
                    "标识上写着型号Q8。" if model else "杯身是玻璃的。")
            np.testing.assert_array_equal(hear(session, 12000), -.5)
        assert _PRIVATE.local not in session.client.get_reply_text()
        session._cancel_turns()
        desk.close()

    asyncio.run(run())


@pytest.mark.parametrize("choice", ["继续", "不用了"])
def test_caption_timeout_during_a_question_does_not_discard_the_late_original(monkeypatch, choice):
    """复合任务等原图说明时先答插话，不能把等用户决定的时间误判为缺图。"""
    session, work, prompt = bridge(monkeypatch, _MATERIAL)
    session.client.resume_audio["reply"] = np.full(1200, .75, np.float32)

    async def run():
        """虚拟原声等待超时点，再送入同 ID 的完整字幕和用户决定。"""
        original = await ask(session, "photo", _COMMAND, frame=_PHOTO)
        entered, expire = asyncio.Event(), asyncio.Event()

        async def deadline():
            """以可控事件模拟计时到达，避免让设备或网络参与测试。"""
            entered.set()
            await expire.wait()
            raise TimeoutError

        monkeypatch.setattr(original.finished, "wait", deadline)
        await asyncio.wait_for(entered.wait(), 1)
        await ask(session, "fast", "法国的首都是什么")
        answer(session, "fast", "巴黎。", -8192, 1200)
        expire.set()
        await asyncio.sleep(0)
        assert original.guard.suspended and not original.check.done()
        answer(session, "photo", "杯身是玻璃的。")
        work.run.assert_not_awaited()
        prompt.assert_not_awaited()
        np.testing.assert_array_equal(hear(session), -.25)
        np.testing.assert_array_equal(hear(session), .75)
        await ask(session, "decision", choice)
        answer(session, "decision", "不重播。")
        await asyncio.gather(original.check, return_exceptions=True)
        if choice == "继续":
            work.run.assert_awaited_once_with(_MATERIAL, original.guard, evidence="杯身是玻璃的。")
            assert prompt.await_args.args[0] is _PUBLIC.cloud
            np.testing.assert_array_equal(hear(session), -.5)
        else:
            work.run.assert_not_awaited()
            prompt.assert_not_awaited()
        assert not hear(session).any()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("case", [
    "cancelled", "unknown", "unspecific", "richer", "brand_conflict", "other_object", "conflict",
    "sensitive", "wrong_kind", "untrusted", "unsafe_detail", "better_result", "manual",
])
def test_authorized_photo_lookup_preserves_the_best_safe_category(monkeypatch, case):
    """网页比对没有精确型号时，保留本次检索得到的品类或同图主声的更具体线索。"""
    session, work, prompt = bridge(monkeypatch, consent_reverse_search=True)
    client = live(session)
    labels = phone_labels.LabelReading("sensitive" if case == "sensitive" else "unclear")
    labels.category_hint = "键盘"
    labels.category_hint_detail = _PRIVATE.local if case == "unsafe_detail" else "机械键盘"
    labels.category_hint_source = "unknown" if case == "untrusted" else "siglip+search"
    if case == "brand_conflict":
        labels.brand = "罗技"
    result = "标识上写着型号Q8。" if case == "better_result" else phone_labels.SEARCH_MISS
    search = AsyncMock(return_value=Evidence(result, labels, "conflict" if case == "conflict" else "miss"))
    monkeypatch.setattr(phone_web, "identify_local", search)

    async def run():
        """自动主声撤销、手动单帧、不同证据来源与冲突只影响补答内容，均不重新取图。"""
        question = "这台手机是什么型号" if case == "wrong_kind" else "这是什么型号"
        if case == "manual":
            assert client.test_phone_view("model")
            session.idle.poll(session)
            turn = session.idle.reply
        else:
            turn = await ask(session, "item", question, frame=_PHOTO)
            if case == "cancelled":
                session._response_done({"id": "item", "status": "cancelled"})
            else:
                line = {"unspecific": "看起来是键盘。", "richer": "这是一把罗技键盘。",
                        "brand_conflict": "这是一把微软键盘。", "other_object": "这是一台苹果手机。",
                        "better_result": "画面中有个键盘。"}.get(case, "具体型号我辨认不出来。")
                answer(session, "item", line)
        await turn.check
        assert search.await_count == 1 and search.await_args.args[1] is _PHOTO
        assert search.await_args.kwargs["reverse"] is True
        if case in {"conflict", "sensitive", "other_object", "wrong_kind", "untrusted", "better_result"}:
            expected = result
        else:
            name = {"unsafe_detail": "键盘", "richer": "罗技键盘"}.get(case, "机械键盘")
            expected = f"看起来像{name}，具体型号还不能确认。"
            assert valid_hint(expected)
        assert bailian_prompt.permitted(expected)
        assert prompt.await_count == 1 and prompt.await_args.args[0] == expected
        assert client.get_reply_text() == expected and _PRIVATE.local not in client.get_reply_text()
        if case == "manual":
            work.observe.assert_not_called()
            work.plan.assert_not_called()
        else:
            assert_observation(work, turn.guard, "" if expected == phone_labels.SEARCH_MISS else expected)
        work.run.assert_not_awaited()
        np.testing.assert_array_equal(hear(session), -.5)
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("prior", [True, False])
def test_real_combined_job_receives_only_a_qualified_category_when_no_model_matches(monkeypatch, prior):
    """真实工作台对本句组合任务与明确引用都只传递有限品类，不接收猜测代号、检索原文或原图。"""
    session, manager, desk, prompt = desk_session(monkeypatch, consent_web_search=True)
    labels = phone_labels.LabelReading("unclear")
    result = phone_web._with_category(Evidence(phone_labels.SEARCH_MISS, labels, "miss"),
                                      ("摄像头", "家用监控摄像头", "vision"))
    search = AsyncMock(return_value=result)
    monkeypatch.setattr(phone_web, "identify_local", search)

    async def run():
        """同一轮完整视觉核验和两轮指代路径都不重复网络请求。"""
        question = "这是什么型号" + ("" if prior else "，帮我整理成一份报告")
        turn = await ask(session, "view", question, frame=_PHOTO)
        answer(session, "view", "型号是Q9。")
        await turn.check
        if prior:
            drain(session)
            turn = await ask(session, "job", "帮我把刚才看到的东西整理成一份报告")
            answer(session, "job", "不采纳。")
            await turn.check
        assert search.await_count == 1
        manager.submit.assert_called_once()
        source = manager.submit.call_args.kwargs["source"]
        assert source["view_fact"] == "看起来像家用监控摄像头，具体型号还不能确认。"
        assert source["public_view"] and "Q9" not in repr(source) and "click-frame" not in repr(source)
        assert prompt.await_count == 1 + int(prior)
        assert "Q9" not in session.client.get_reply_text()
        session._cancel_turns()
        desk.close()

    asyncio.run(run())


@pytest.mark.parametrize("phase", ["paid", "seen", "queued"])
def test_manual_protocol_accounts_for_a_late_background_result_once(monkeypatch, phase):
    """已发送生成请求的同音色连接只结算一次。重排不重发，已读结果即使入队也须撤回。"""
    session, manager, desk, _ = desk_session(monkeypatch)
    client = session.client
    monkeypatch.delattr(client, "prompt_audio")
    detail = {"task_id": "mock-job", "phone_session": desk.session, "answer": _PRIVATE.local}
    desk.event("completed", detail)

    async def run():
        """使用受控的协议握手和费用回执重现真实请求在插话前发出、在插话后收齐的场景。"""
        billed, release = asyncio.Event(), asyncio.Event()

        class Slow(Socket):
            """生成请求发出后，等待用户新问题或状态变化。"""

            async def recv(self):
                """只在提交和回答之间阻塞，握手与收尾均走正常的事件解码。"""
                if self.sent and self.sent[-1]["type"] == "response.create":
                    billed.set()
                    await release.wait()
                return await super().recv()

        socket = Slow(events(_PRIVATE.cloud))
        opened = Mock(return_value=socket)
        monkeypatch.setattr(cloud, "open_socket", opened)
        session.idle.quiet_since = -10
        session.idle.poll(session)
        first = session.idle.reply
        await asyncio.wait_for(billed.wait(), timeout=1)
        if phase != "queued":
            await ask(session, "fast", "法国的首都是什么")
            if phase == "seen":
                desk.seen("mock-job", "completed")
        release.set()
        await first.check
        assert socket.closed and not session._checks
        if phase == "queued":
            assert first.guard.submitted and not first.guard.consumed
            desk.seen("mock-job", "completed")
        else:
            assert first.guard.is_set() and not hear(session).any()
            answer(session, "fast", "巴黎。", -8192, 1200)
            np.testing.assert_array_equal(hear(session), -.25)
            drain(session)
        session.idle.quiet_since = -10
        session.idle.poll(session)
        if phase == "paid":
            await session.idle.reply.check
            np.testing.assert_array_equal(hear(session, 6000), -.5)
        else:
            assert session.idle.reply is None
        assert not hear(session).any()
        stats = client.stats()
        expected = 1 + int(phase != "queued")
        assert stats["usage_priced"] == stats["responses_created"] == stats["responses_done"] == expected
        assert sum(event["type"] == "response.create" for event in socket.sent) == 1
        assert opened.call_count == stats["cloud_prompt_requests"] == 1
        assert _PRIVATE.local not in repr(socket.sent) and _PRIVATE.local not in client.get_reply_text()
        manager.submit.assert_not_called()
        session._cancel_turns()
        desk.close()

    asyncio.run(run())


@pytest.mark.parametrize("case", [
    "model", "miss", "missing_frame", "material", "no_caption", "ordinary_cancel", "forged_caption",
    "tool_error", "plan_error",
])
def test_composite_turn_replaces_the_subject_before_any_result_arrives(monkeypatch, case):
    """先看不锈钢制品，换相机查说明或换材料查保养，再追问尺寸，不能复用上一个物体。"""
    session, manager, desk, prompt = desk_session(monkeypatch, consent_web_search=True)
    steel = "这是一个不锈钢制品。"
    plastic = "这个外壳是塑料材质。"
    camera = "搜到的相似款是佳能 EOS R50。"
    current = {"material": plastic, "model": camera, "forged_caption": camera, "tool_error": camera}.get(case)
    model = case in {"model", "miss", "missing_frame", "tool_error"}
    lookup = AsyncMock(return_value=Evidence(camera, {}, "photo") if current else Evidence(CUE, {}, "miss"))
    monkeypatch.setattr(phone_web, "identify_local", lookup)
    if case == "tool_error":
        manager.submit.side_effect = RuntimeError(_PRIVATE.local)

    async def run():
        """真实地走完转写、交付与第二次语音查询。只由同图型号核验决定是否保留代号。"""
        await ask(session, "first", "这是什么材质", frame=_PHOTO)
        answer(session, "first", steel)
        drain(session)
        assert session.work.prior[1] == steel
        if case == "ordinary_cancel":
            turn = await begin(session, "next")
            turn.frame = _PHOTO
            session._response_done({"id": "next", "status": "cancelled"})
            session._transcription(transcript("next", "这是什么材质"))
        elif case == "plan_error":
            with monkeypatch.context() as patch:
                patch.setattr(session.work, "plan", Mock(side_effect=RuntimeError(_PRIVATE.local)))
                turn = await ask(session, "next", "查一下这台相机的型号，再上网搜使用说明。", frame=_PHOTO)
        else:
            question = "查一下这台相机的型号，再上网搜使用说明。" if model else "这是什么材质？联网搜清洁办法。"
            turn = await ask(session, "next", question, frame=None if case == "missing_frame" else _PHOTO)
        # 这一刻还没有给出任何图像结果，故意追问也不允许拿上一轮的答案发起任务。
        assert session.work.prior is None
        if case == "no_caption":
            session._response_done({"id": "next", "status": "completed"})
        elif case != "ordinary_cancel":
            answer(session, "next", camera if case == "forged_caption" else plastic)
        if turn.check:
            await turn.check
        drain(session)
        assert lookup.await_count == int(model and case != "missing_frame")
        verified = case in {"model", "tool_error"}
        assert turn.guard.verified_view is verified and turn.guard.topic == "reply"
        if current:
            assert session.work.prior[1:] == (current, verified)
        else:
            assert session.work.prior is None
        calls = manager.submit.call_count
        manager.submit.side_effect = None
        follow = await ask(session, "follow", "联网查一下刚才那个型号的尺寸。")
        answer(session, "follow", "不能用自动回答替代任务。")
        await follow.check
        assert follow.plan.prior == (current or "") and follow.plan.verified_prior is verified
        if current:
            assert manager.submit.call_count == calls + 1
            source = manager.submit.call_args.kwargs["source"]
            assert "不锈钢" not in source["view_fact"] and source["public_view"]
            assert ("R50" in source["view_fact"]) is verified
            assert ("塑料" if case == "material" else "佳能") in source["view_fact"]
        else:
            assert follow.plan.kind == "clarify"
            manager.submit.assert_not_called()
        assert _PRIVATE.local not in session.client.get_reply_text()
        assert valid_cloud_line(prompt.await_args.args[0])
        session._cancel_turns()
        desk.close()

    asyncio.run(run())


@pytest.mark.parametrize("second", ["success", "missing", "cancelled"])
def test_resumed_visual_task_cannot_write_back_over_a_newer_image(monkeypatch, second):
    """旧任务只恢复自己的工作。新相机识别成功或失败，指代都不应回到先前的金属物品。"""
    session, manager, desk, _ = desk_session(monkeypatch, consent_web_search=True)
    session.client.resume_audio["reply"] = np.full(1200, .75, np.float32)
    camera = "搜到的相似款是佳能 EOS R50。"
    lookup = AsyncMock(return_value=Evidence(camera, {}, "photo"))
    monkeypatch.setattr(phone_web, "identify_local", lookup)

    async def run():
        """前一份答复在换物后才到达。用户同意其继续后也不应改变下一问的物品。"""
        older = await ask(session, "metal", "这是什么材质？联网搜清洁办法。", frame=_PHOTO)
        assert older.observation_pending
        if second == "cancelled":
            latest = await begin(session, "new")
            latest.frame = _PHOTO
            session._response_done({"id": "new", "status": "cancelled"})
            session._transcription(transcript("new", "这是什么材质"))
        else:
            latest = await ask(session, "new", "这是什么型号", frame=_PHOTO if second == "success" else None)
            answer(session, "new", "不采用型号猜测。")
            await latest.check
        assert not older.observation_pending
        assert bool(session.work.prior) == (second == "success")
        answer(session, "metal", "这是一个不锈钢制品。")
        if second != "cancelled":
            assert older.guard.suspended
            drain(session)
            await ask(session, "continue", "继续")
            answer(session, "continue", "不重复。")
        await asyncio.wait_for(older.check, timeout=1)
        manager.submit.assert_called_once()
        assert "不锈钢" in manager.submit.call_args.kwargs["source"]["view_fact"]
        if second == "success":
            assert session.work.prior[1:] == (camera, True)
        else:
            assert session.work.prior is None
        session._cancel_turns()
        desk.close()

    asyncio.run(run())


@pytest.mark.parametrize("prior", ["", "count", "reply"])
@pytest.mark.parametrize("command", ["联网查询白桦树的生长环境", "帮忙整理一份报告", "生成系统报告",
                                    "这个瓶子是什么材质，帮我整理成一份报告", "这是什么型号，帮我整理成一份报告"])
@pytest.mark.parametrize("stage", ["startup", "submitted"])
@pytest.mark.parametrize("first", ["math", "service"])
def test_interrupt_during_dispatch_preserves_only_a_real_earlier_breakpoint(
        monkeypatch, prior, command, stage, first):
    """调度器准备接单和已接单未返回时都不能再问是否恢复接单，只有更早的答复保留真实断点。"""
    session, manager, desk, prompt = desk_session(monkeypatch)
    client = session.client
    identify = AsyncMock(return_value=Evidence("标识上写着型号Q8。", {"model": "Q8"}))
    monkeypatch.setattr(phone_cloud, "identify", identify)
    client.resume_audio["count"] = np.full(1200, .75, np.float32)
    client.resume_audio["reply"] = np.full(1200, .625, np.float32)

    async def run():
        """先后放行接单线程和算术原声，走转写、仲裁、音频交付及实际恢复游标。"""
        entered, finished, arithmetic, allow_math = (asyncio.Event() for _ in range(4))
        unblock = threading.Event()
        loop = asyncio.get_running_loop()
        execute = session.work._execute

        def delayed(*args, **kwargs):
            """模拟初始化或提交成功后回执卡住，只占用工作线程，不阻塞转写事件循环。"""
            loop.call_soon_threadsafe(entered.set)
            if not unblock.wait(3):
                raise TimeoutError("测试未按时解除接单屏障")
            return manager if stage == "startup" else "mock-job"

        def recorded(*args, **kwargs):
            """即便语音已被打断，也由后台线程独立核准提交结果。"""
            try:
                return execute(*args, **kwargs)
            finally:
                loop.call_soon_threadsafe(finished.set)

        async def calculate(line, gate):
            """只放行一道算式的受控同音色回读，绝不借用接单提示作为算术回复。"""
            arithmetic.set()
            await allow_math.wait()
            return np.full(1200, -.25, np.float32)

        monkeypatch.setattr(session.work, "_execute", recorded)
        if stage == "startup":
            session.work.host.start_tasks.side_effect = delayed
        else:
            manager.submit.side_effect = delayed
        prompt.side_effect = calculate
        try:
            if prior:
                old = await ask(session, "old", "从一数到二十" if prior == "count" else "讲个故事")
                answer(session, "old", "开始了。")
                np.testing.assert_array_equal(hear(session), .25)
                cursor = old.guard.consumed
            job = await ask(session, "dispatch", command, frame=_PHOTO)
            answer(session, "dispatch", "瓶身是玻璃的。" if job.plan.view else "我猜已经完成了。")
            await asyncio.wait_for(entered.wait(), 1)
            assert job.plan.background and job.guard.receipt_only
            question = await ask(session, "math", "三加五等于多少")
            session._response_done({"id": "math", "status": "cancelled"})
            await asyncio.wait_for(arithmetic.wait(), 1)
            assert job.guard.is_set() and not job.guard.suspended
            assert session.interruption.saved == ((old.guard,) if prior else ())
            if first == "math":
                allow_math.set()
                await asyncio.wait_for(question.check, 1)
            unblock.set()
            await asyncio.wait_for(finished.wait(), 1)
            await asyncio.wait_for(job.check, 1)
            if first == "service":
                allow_math.set()
                await asyncio.wait_for(question.check, 1)
            session._pump()
            assert not job.pending_narration and not job.notice
            assert prompt.await_count == 1 and "等于8" in prompt.await_args.args[0]
            assert manager.submit.call_count == int(stage == "submitted")
            assert identify.await_count == int(bool(job.plan.fields))
            assert desk.states.get("mock-job") == ("queued" if stage == "submitted" else None)
            np.testing.assert_array_equal(hear(session), -.25)
            if prior:
                assert old.guard.suspended and old.guard.consumed == cursor
                np.testing.assert_array_equal(hear(session), .75 if prior == "count" else .625)
                await ask(session, "decision", "继续数" if prior == "count" else "继续")
                answer(session, "decision", "忽略这段文字。")
                np.testing.assert_array_equal(hear(session, 12000 - cursor), .25)
                assert not old.guard.suspended and not old.guard.is_set()
            assert not session.interruption.saved and not session.interruption.prompt
            assert not session._pending_offer and not hear(session).any()
            assert client.stats().get("phone_resume_offers", 0) == int(bool(prior))
            manager.phone_status.assert_not_called()
        finally:
            unblock.set()
            allow_math.set()
            session._cancel_turns()
            desk.close()

    asyncio.run(run())


@pytest.mark.parametrize("decision", ["继续", "不用了"])
def test_unconsumed_background_plan_can_still_be_resumed_or_dropped(monkeypatch, decision):
    """尚未进入 run 的一次性计划没有消耗。可以在答完插话后由用户明确决定是否首次接单。"""
    session, manager, desk, prompt = desk_session(monkeypatch)
    session.client.resume_audio["reply"] = np.full(1200, .75, np.float32)

    async def run():
        """在调度协程首次运行前插入问题，验证未用凭据既不会丢失也不会重入。"""
        try:
            original = await ask(session, "job", "上网查一下月球直径")
            answer(session, "job", "自动猜测。")
            await ask(session, "interrupt", "法国的首都是什么")
            answer(session, "interrupt", "巴黎。", -8192, 1200)
            await asyncio.sleep(0)
            assert original.plan.background and not original.guard.receipt_only
            assert original.guard.suspended and session.interruption.saved == (original.guard,)
            manager.submit.assert_not_called()
            prompt.assert_not_awaited()
            np.testing.assert_array_equal(hear(session), -.25)
            np.testing.assert_array_equal(hear(session), .75)
            await ask(session, "choice", decision)
            answer(session, "choice", "忽略。")
            await asyncio.gather(original.check, return_exceptions=True)
            assert manager.submit.call_count == int(decision == "继续") == prompt.await_count
            if decision == "继续":
                assert original.guard.receipt_only and not original.guard.is_set()
                np.testing.assert_array_equal(hear(session, 12000), -.5)
            assert not session.interruption.prompt and not session.interruption.saved and not hear(session).any()
        finally:
            session._cancel_turns()
            desk.close()

    asyncio.run(run())


@pytest.mark.parametrize("first_tick", [False, True])
@pytest.mark.parametrize("action", ["deleted", "cancelled", "running", "seen", "expired", "close", "switch",
                                    "device_consent", "cloud_consent", "check_error", "keep", "other"])
def test_playing_report_revalidates_the_same_receipt_until_the_last_sample(monkeypatch, first_tick, action):
    """已出声的旧提示也能撤回余音，其他任务变化不得截断原音，任何情况都不额外生成或询问续播。"""
    from src.brain.model_config import CLOUD_MODELS
    session, manager, desk, prompt = desk_session(monkeypatch)
    detail = {"task_id": "original", "phone_session": desk.session}
    desk.event("needs_input", detail)

    async def run():
        """分别在声卡已消费后第一次轮询前后切换任务状态，使用生产收件箱和模拟音频回调。"""
        idle = session.idle
        try:
            idle.quiet_since = -10
            idle.poll(session)
            original = idle.reply
            await original.check
            marker = original.guard
            np.testing.assert_array_equal(hear(session, 2400), -.5)
            assert marker.receipt_only and marker.consumed == 2400 and marker.submitted == 12000
            if first_tick:
                idle.poll(session)
                assert not marker.is_set() and idle._unheard.pcm is None
            if action in {"deleted", "cancelled", "running"}:
                desk.event(action, detail)
            elif action == "seen":
                desk.seen("original", "needs_input")
            elif action == "expired":
                idle._unheard.claimed -= 241
            elif action == "close":
                desk.close()
            elif action == "switch":
                session.work.host.brain_model = CLOUD_MODELS[0]
            elif action == "device_consent":
                session.client.consent_devices = False
            elif action == "cloud_consent":
                session.client.consent_cloud = False
            elif action == "check_error":
                monkeypatch.setattr(session.work, "report_current", Mock(side_effect=RuntimeError("失效")))
            elif action == "other":
                other = dict(detail, task_id="second")
                desk.event("needs_input", other)
                assert desk.reports["second"][1].cloud == idle._unheard.line
                assert desk.reports["second"][1].cloud is not idle._unheard.line
                desk.event("deleted", other)
            idle.poll(session)
            revoked = action not in {"keep", "other"}
            assert marker.is_set() is revoked
            np.testing.assert_array_equal(hear(session, 9600), 0. if revoked else -.5)
            assert marker.consumed == (2400 if revoked else 12000)
            idle.poll(session)
            assert idle._unheard is None and idle.reply is None
            session.client.consent_devices = session.client.consent_cloud = True
            session.work.host.brain_model = desk.model
            drain(session)
            idle.quiet_since = -10
            idle.poll(session)
            assert not idle.reply and not session.interruption.saved
            await ask(session, "next", "法国的首都是什么")
            answer(session, "next", "巴黎。", -8192, 1200)
            np.testing.assert_array_equal(hear(session), -.25)
            assert not hear(session).any() and not session.interruption.prompt
            assert not session.client.stats().get("phone_resume_offers")
            assert prompt.await_count == 1 and not desk.reports
            manager.submit.assert_not_called()
            manager.phone_status.assert_not_called()
        finally:
            session._cancel_turns()
            desk.close()

    asyncio.run(run())


def test_replaced_report_with_identical_words_plays_its_own_audio_once(monkeypatch):
    """同任务先后两次补件提示可完全同文，按回执身份撤回第一句，第二句在重新安静后才播。"""
    session, manager, desk, prompt = desk_session(monkeypatch)
    detail = {"task_id": "work", "phone_session": desk.session}
    desk.event("needs_input", detail)
    prompt.side_effect = [np.full(12000, .125, np.float32), np.full(12000, .375, np.float32)]

    async def run():
        """在重新发出相同补件提示的时刻，旧 PCM 不能恢复，单条新回执不得消费两次。"""
        idle = session.idle
        try:
            idle.quiet_since = -10
            idle.poll(session)
            first = idle.reply
            await first.check
            np.testing.assert_array_equal(hear(session), .125)
            idle.poll(session)
            desk.event("running", detail)
            desk.event("needs_input", detail)
            idle.poll(session)
            assert first.guard.is_set() and idle.reply is None
            drain(session)
            idle.poll(session)
            assert idle.reply is None
            idle.quiet_since = -10
            idle.poll(session)
            second = idle.reply
            await second.check
            np.testing.assert_array_equal(hear(session, 12000), .375)
            idle.poll(session)
            left, right = [entry.args[0] for entry in prompt.await_args_list]
            assert left == right and left is not right and second.guard is not first.guard
            assert not idle._unheard and not session.interruption.saved and not hear(session).any()
            manager.submit.assert_not_called()
            manager.phone_status.assert_not_called()
        finally:
            session._cancel_turns()
            desk.close()

    asyncio.run(run())
