"""百炼手机连续交互。只在内存连接、授权替身和声卡回调中比对原声与断点。"""

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import numpy as np
import pytest

from src.omni import bailian_client, phone_cloud, phone_dialogue, phone_web
from src.omni.phone_evidence import Evidence
from src.omni.phone_interrupt import MAX_HOLD, RESUME_CUES, RESUME_WINDOW
from src.omni.phone_receipt import valid_cloud_line
from test_bailian_prompt import answer, ask, forbidden, hear, phone, replay, wave
from test_bailian_work import desk_session


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """禁止连接服务、读取真实素材和运行图像模型。各项只安装必要的模拟入口。"""
    for module, name in ((bailian_client, "open_socket"), (bailian_client, "selected_voice"),
                         (phone_cloud, "identify"), (phone_cloud, "read_labels"), (phone_web, "identify_local")):
        monkeypatch.setattr(module, name, forbidden)


def dialogue():
    """以同一单调模拟时钟驱动断点与声卡。正值大振幅为独立续问，负值为插话答复。"""
    session = replay(phone())
    session.client.resume_audio["reply"] = np.full(1200, .75, np.float32)
    session.client.prompt_audio = AsyncMock(side_effect=forbidden)
    clock = [500.]
    session.interruption.clock = session.devices._clock = lambda: clock[0]
    return session, clock


def chunk(session, item, value, size):
    """给指定响应号发送一包真正的 PCM16 协议数据，不调用音频输入设备。"""
    session._output({"type": "response.audio.delta", "response_id": item, "delta": wave(value, size=size)})


def finish(session, item, text="海边有一座古老的灯塔。"):
    """前台已切换时，迟到的字幕、完成标记和用量仍属于原始响应。"""
    session._output({"type": "response.audio_transcript.done", "response_id": item, "transcript": text})
    session._response_done({"id": item, "status": "completed", "usage": {"input_tokens": 4, "output_tokens": 2}})


async def interrupt(session):
    """插话时回答一个短问并正常播放独立的续问。"""
    await ask(session, "side", "法国的首都是哪座城市？")
    answer(session, "side", "巴黎。", -8192, 1200)
    np.testing.assert_array_equal(hear(session), -.25)
    np.testing.assert_array_equal(hear(session), .75)
    assert not hear(session).any()


async def choose(session, text, item="choice"):
    """续播或停止的自动回复只能计量，不能抢占已经核准的声卡游标。"""
    await ask(session, item, text)
    answer(session, item, "不该被读出的控制词回复。", -1024, 1200)


@pytest.mark.parametrize("pause", ["none", "before", "during"])
@pytest.mark.parametrize(("packets", "size"), [(385, 480), (301, 2400), (150, 6000), (480, 2400)])
def test_reordered_stream_never_loses_samples_from_a_confirmed_story(pause, packets, size):
    """覆盖小包突发、超过三十秒的暂停积压及队列繁忙时插话。样本内容与顺序都必须一致。"""
    async def run():
        """首块立刻可以取样，之后每个包使用不同的数值以检查合并时有无错序。"""
        session, _ = dialogue()
        old = await ask(session, "old", "给我讲一个一分钟的故事")
        chunk(session, "old", 8192, 48000)
        assert old.guard.submitted == 48000 and not old.complete
        np.testing.assert_array_equal(hear(session), .25)
        if pause == "before":
            await interrupt(session)
        for index in range(packets):
            if pause == "during" and index == 112:
                await interrupt(session)
            chunk(session, "old", 4096 + index, size)
        finish(session, "old")
        assert not old.overflow and not old.truncated and len(old.audio) < 32
        if pause != "none":
            assert old.guard.suspended and not hear(session).any()
            await choose(session, "接着刚才的内容继续讲")
        expected = np.repeat(np.arange(4096, 4096 + packets, dtype=np.float32) / 32768, size)
        np.testing.assert_array_equal(hear(session, 46800), .25)
        np.testing.assert_array_equal(hear(session, len(expected)), expected)
        assert old.guard.consumed == old.guard.submitted == 48000 + len(expected)
        assert not hear(session).any() and not session.devices._parked and not session.turns
        assert session.devices.playback_queue_max < session.devices.playback.maxsize
        session.client.prompt_audio.assert_not_called()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("parked", [False, True])
@pytest.mark.parametrize("reason", ["buffer", "duration", "wall", "idle"])
def test_stream_limits_keep_the_received_prefix_and_reject_the_rest(monkeypatch, parked, reason):
    """按较小的模拟额度触发各条边界。继续只听已核准的前缀，后到字幕不接入，费用不重复。"""
    async def run():
        """进展续期只重建一个定时器；本地封口不向共享连接发送全局取消。"""
        session, _ = dialogue()
        notified = session.callbacks.on_task_event = Mock()
        old = await ask(session, "a", "讲一个很长的故事")
        chunk(session, "a", 8192, 12000)
        np.testing.assert_array_equal(hear(session), .25)
        if parked:
            await interrupt(session)
        old.watchdog.cancel()
        session._missing_response(old)
        assert old.watchdog.when() > asyncio.get_running_loop().time() and not old.complete
        take = 1200
        if reason == "buffer":
            monkeypatch.setattr(phone_cloud, "MAX_UNHEARD_SAMPLES", 12000)
        elif reason == "duration":
            monkeypatch.setattr(phone_cloud, "MAX_REPLY_SECONDS", 1)
            take = 12000
        elif reason == "wall":
            old.response_limit = time.monotonic() - 1
            take = 0
        if reason == "idle":
            chunk(session, "a", 4096, take)
            old.last_audio = time.monotonic() - 31
            session._missing_response(old)
        else:
            chunk(session, "a", 4096, 12711)
        assert old.truncated and old.complete and old.watchdog.cancelled()
        assert "a" not in session._outstanding
        notified.assert_called_once_with("reply_audio_failed", {"code": "response_tail_truncated"})
        previous = session.client.stats().get("responses_done", 0)
        chunk(session, "a", 1024, 1200)
        finish(session, "a", "被截断的后文。")
        finish(session, "a", "第二次完成。")
        assert session.client.stats()["responses_done"] == previous + 1
        if parked:
            await choose(session, "继续讲")
        np.testing.assert_array_equal(hear(session, 10800), .25)
        if take:
            np.testing.assert_array_equal(hear(session, take), .125)
        assert not hear(session).any() and old.guard.consumed == 12000 + take
        assert "被截断" not in session.client.get_reply_text() and not session.turns
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("inline", [True, False])
@pytest.mark.parametrize("first_packet", ["before", "while"])
@pytest.mark.parametrize("decision", ["continue", "expire", "absolute"])
def test_long_side_answer_gives_time_to_listen_and_answer(inline, first_packet, decision):
    """新答长过旧判定窗口时，独立续问和同一段原声里的续问都要留得住。"""
    async def run():
        """按声卡交付时间推进。实际接回时再插话一次，第二次从新游标开始。"""
        session, now = dialogue()
        old = await ask(session, "story", "讲一个很长的故事")
        if first_packet == "before":
            answer(session, "story", "从前有座山。", size=48000)
            np.testing.assert_array_equal(hear(session), .25)
        side = await ask(session, "explain", "能详细解释为什么天空是蓝色的吗？")
        if first_packet == "while":
            answer(session, "story", "从前有座山。", size=48000)
            assert old.guard.preparing() and old.guard._until - time.monotonic() > 60
        for _ in range(48):
            chunk(session, "explain", -8192, 24000)
        finish(session, "explain", "因为散射。" + (RESUME_CUES["reply"] if inline else ""))
        assert old.guard.suspended and (session.interruption.prompt is side.guard) == inline
        np.testing.assert_array_equal(hear(session, 46 * 24000), -.25)
        now[0] += MAX_HOLD if decision == "absolute" else 46
        session._pump()
        assert not side.guard.is_set()
        assert not session.interruption.control("好")
        if decision != "absolute":
            assert session.interruption.control("接着讲") == "resume"
        np.testing.assert_array_equal(hear(session, 48000), -.25)
        if decision == "absolute":
            assert old.guard.is_set() and not session.interruption.saved and not hear(session).any()
        else:
            now[0] += 2
            if not inline:
                np.testing.assert_array_equal(hear(session), .75)
            now[0] = session.interruption.prompt.last_played_at + RESUME_WINDOW - .01
            session._pump()
            assert old.guard.suspended and not old.guard.is_set()
            assert session.interruption.control("好") == "resume"
            if decision == "expire":
                now[0] += .02
                session._pump()
                assert old.guard.is_set() and not hear(session).any()
            else:
                await choose(session, "接着刚才没讲完的故事讲")
                np.testing.assert_array_equal(hear(session), .25)
                previous = old.guard.consumed
                await interrupt(session)
                assert old.guard.consumed == previous
                await choose(session, "继续说", item="again")
                np.testing.assert_array_equal(hear(session, 48000 - previous), .25)
                assert old.guard.consumed == 48000
        assert not session.interruption.saved and not session.interruption._hold_until
        assert not session.interruption.prompt and not hear(session).any() and not session.turns
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("decision", ["接着刚才没讲完的故事讲", "先不要现在播", "暂时别继续，等我说"])
@pytest.mark.parametrize("completed", ["early", "late"])
def test_photo_then_job_then_question_does_not_steal_or_duplicate_the_old_reply(monkeypatch, decision, completed):
    """讲故事时插问同款，转交后台任务，再问算式。只续最初的故事，后台终态独立等空闲交付。"""
    session, manager, desk, prompt = desk_session(monkeypatch)
    session.client.resume_audio["reply"] = np.full(1200, .75, np.float32)
    label = "标识上写着型号Q8。"
    search = AsyncMock(return_value=Evidence(label, {"model": "Q8"}))
    monkeypatch.setattr(phone_cloud, "identify", search)
    receipts = []

    async def voice(line, gate):
        """只接受同机身印字与本次任务签发的回执，按波形区分接单与最终交付。"""
        assert not gate()
        gate.requested = True
        if line == label:
            return np.full(12000, .125, np.float32)
        assert valid_cloud_line(line)
        receipts.append(line)
        return np.full(12000, -.5 if len(receipts) == 1 else -.75, np.float32)

    def complete():
        """重复送达同一后台完成事件，最终结果只应报告一次。"""
        for _ in range(2):
            desk.event("completed", {"task_id": "mock-job", "phone_session": desk.session,
                                     "answer": "测试报告已经完成。"})

    def poll():
        """模拟安静期已到，保留实时任务、断点及队列的实际状态。"""
        session.devices.playback_active_until = 0
        session.idle.quiet_since = -10
        session.idle.poll(session)

    async def run():
        """从第一问到第三次插话不改变最早游标。任何被抢占的中间回执都不能漏回声卡。"""
        old = await ask(session, "story", "给我讲个长故事")
        answer(session, "story", "从前有一座山。", size=48000)
        np.testing.assert_array_equal(hear(session), .25)
        photo = await ask(session, "photo", "帮我查同款", frame=b"synthetic-opening")
        answer(session, "photo", "猜出来的型号。")
        await photo.check
        assert session.interruption.saved == (old.guard,)
        np.testing.assert_array_equal(hear(session), .125)
        job = await ask(session, "job", "帮我在后台整理一份报告")
        answer(session, "job", "猜出来的文件名。")
        await job.check
        manager.submit.assert_called_once()
        assert job.guard.receipt_only and session.interruption.saved == (old.guard,)
        np.testing.assert_array_equal(hear(session), -.5)
        if completed == "early":
            complete()
        math = await ask(session, "math", "三加五等于多少？")
        answer(session, "math", "八。", -8192, 1200)
        await math.check
        assert session.interruption.saved == (old.guard,) and old.guard.consumed == 1200
        np.testing.assert_array_equal(hear(session), -.25)
        np.testing.assert_array_equal(hear(session), .75)
        assert not hear(session).any()
        poll()
        assert not session.idle.reply and len(receipts) == 1
        await choose(session, decision)
        assert not session.interruption.saved and not session.interruption.prompt
        if completed == "late":
            complete()
        resume = decision.startswith("接着")
        np.testing.assert_array_equal(hear(session, 46800), .25 if resume else 0)
        assert old.guard.consumed == (48000 if resume else 1200)
        assert not hear(session).any()
        poll()
        assert session.idle.reply
        await session.idle.reply.check
        np.testing.assert_array_equal(hear(session, 12000), -.75)
        assert not hear(session).any()
        poll()
        poll()
        assert len(receipts) == 2 and not session.idle.reply and not session.interruption.saved
        assert search.await_count == 1 and manager.submit.call_count == 1
        manager.phone_status.assert_not_called()
        assert "猜出来" not in session.client.get_reply_text()

    prompt.side_effect = voice
    try:
        asyncio.run(run())
    finally:
        session._cancel_turns()
        desk.close()


@pytest.mark.parametrize("weather", ["查查天气", "查一下上海天气"])
@pytest.mark.parametrize("granted", [False, True])
def test_weather_after_a_stop_never_opens_a_work_channel(monkeypatch, weather, granted):
    """终止前台播报并改问天气。仅已有授权的连接能签发天气任务，城市澄清不再要求续听。"""
    if granted:
        session, manager, desk, prompt = desk_session(monkeypatch)
    else:
        session, _ = dialogue()

    async def run():
        """真实的语音计划、城市追问和任务收件流程，最终提交目标由假任务中心检查。"""
        story = await ask(session, "story", "请讲一个故事")
        answer(session, "story", "从前有一座山。", size=48000)
        np.testing.assert_array_equal(hear(session), .25)
        first = await ask(session, "weather", "先别播，" + weather)
        answer(session, "weather", "自动编造的天气。")
        assert story.guard.is_set() and not session.interruption.saved
        if not granted:
            assert not session.work and not first.check and not first.plan
            assert not hear(session).any()
            session.client.prompt_audio.assert_not_called()
            return
        await first.check
        np.testing.assert_array_equal(hear(session), -.5)
        if weather == "查查天气":
            manager.submit.assert_not_called()
            assert first.plan.kind == "clarify" and first.guard.receipt_only
            city = await ask(session, "city", "上海")
            answer(session, "city", "另一段自动编造的天气。")
            await city.check
            assert first.guard.is_set()
        manager.submit.assert_called_once()
        assert manager.submit.call_args.kwargs["source"]["query"] == "上海天气"
        assert all(valid_cloud_line(call.args[0]) for call in prompt.await_args_list)
        assert "编造的天气" not in session.client.get_reply_text()
        assert not session.interruption.saved and not session.interruption.prompt

    try:
        asyncio.run(run())
    finally:
        session._cancel_turns()
        if granted:
            desk.close()


@pytest.mark.parametrize(("prefix", "keep"), [
    ("先等下，我要问你", True), ("等一下，我问你，", True), ("稍等一下我想问你", True),
    ("先别播，", False), ("先不要现在播，", False), ("先停一下，", False),
])
def test_cloud_interjection_and_echo_preserve_only_the_right_answer(prefix, keep):
    """插话才询问是否恢复。本人声音的固定续问回采不能形成问答循环。"""
    async def run():
        """用户真正说继续后按首问的断点接回，所有多余的自动回答只计量。"""
        session, _ = dialogue()
        old = await ask(session, "story", "请讲一个故事")
        answer(session, "story", "从前有座山。", size=48000)
        np.testing.assert_array_equal(hear(session), .25)
        math = await ask(session, "math", prefix + "三加五等于几")
        answer(session, "math", "八。", -8192, 1200)
        await math.check
        np.testing.assert_array_equal(hear(session), -.25)
        assert old.guard.suspended is keep and old.guard.is_set() is not keep
        np.testing.assert_array_equal(hear(session), .75 if keep else 0)
        if keep:
            await choose(session, RESUME_CUES["reply"], item="echo")
            assert not hear(session).any() and session.client.stats()["phone_resume_offers"] == 1
            await choose(session, "继续")
            np.testing.assert_array_equal(hear(session, 46800), .25)
        assert not hear(session).any() and not session.interruption.saved and not session.turns
        assert session.client.stats()["responses_done"] == (4 if keep else 2)
        assert "不该被读出" not in session.client.get_reply_text()
        session._cancel_turns()

    asyncio.run(run())


def test_interruption_between_two_late_stream_packets(monkeypatch):
    """已交付样本和已提交样本相等不代表整段结束。长答后半段的间隙仍能响应插话。"""
    session, now = dialogue()
    clock = SimpleNamespace(monotonic=lambda: now[0], monotonic_ns=lambda: int(now[0] * 1e9))
    monkeypatch.setattr(phone_dialogue, "time", clock)
    monkeypatch.setattr(phone_cloud, "time", clock)
    monkeypatch.setattr(bailian_client, "time", clock)

    async def run():
        """只推进语音标记使用的单调时钟，连续六十五秒后精确在两包间插问。"""
        old = await ask(session, "long", "讲一个长故事")
        for _ in range(65):
            chunk(session, "long", 8192, 24000)
            np.testing.assert_array_equal(hear(session, 24000), .25)
            now[0] += 1
        assert old.guard.submitted == old.guard.consumed
        await interrupt(session)
        assert old.guard.suspended
        chunk(session, "long", 4096, 24000)
        finish(session, "long")
        assert not hear(session).any()
        await choose(session, "接着说")
        np.testing.assert_array_equal(hear(session, 24000), .125)
        assert not session.turns and not hear(session).any()
        session._cancel_turns()

    asyncio.run(run())
