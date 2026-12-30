"""手机百炼分包、复述和失声收尾回归。只用内存协议与真实声卡回调，不打开设备或端口。"""

import asyncio
import base64
from unittest.mock import Mock

import numpy as np
import pytest

from src.omni import bailian_client, bailian_prompt, phone_cloud, phone_labels, phone_web
from src.omni.phone_plan import plan_turn
from src.omni.phone_playback_history import HeardReply
from test_bailian import transcript
from test_bailian_long_reply import chunk
from test_bailian_prompt import VOICE, Socket, answer, ask, events, forbidden, hear
from test_bailian_work import _PHOTO, begin, bridge
from test_phone_visual_replay import _FIRST, _IDENTIFY, _NEXT, _RECALL, _SWITCH


_QUESTION = "法国的首都是哪座城市？"
_REPLY = "法国的首都是巴黎。"
_NOTICE = "这句没播好。"


@pytest.fixture
def call(monkeypatch):
    """禁用真机、外网、模型和系统合成。保留两级转写、任务分类、真实声卡回调及断点。"""
    for module, name in ((bailian_client, "open_socket"), (bailian_client, "selected_voice"),
                         (phone_cloud, "identify"), (phone_cloud, "read_labels"), (phone_web, "identify_local")):
        monkeypatch.setattr(module, name, forbidden)
    for name in ("_synthesize", "cue_samples", "spoken_evidence", "spoken_calculation", "resume_audio"):
        monkeypatch.setattr(phone_labels, name, forbidden, raising=False)
    session, work, voice = bridge(monkeypatch)
    work.plan.side_effect = plan_turn
    session.callbacks.on_task_event = Mock()
    return session, work, voice


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize("packets,size", [(1, 115200), (128, 900), (129, 893), (240, 480), (600, 480), (601, 480)])
def test_visual_replay_keeps_samples_in_order(call, late, packets, size):
    """核对不同分包下逐包原声、播放位置和缓存复述。超时只允许原本已开始的流式回答。"""
    session, work, voice = call

    async def run():
        """两件物品后明确回问第一件，不重新发图，也不允许第三次自动回答覆盖原音。"""
        turn = await begin(session, "1")
        turn.frame = _PHOTO
        if not late:
            session._transcription(transcript("1", _IDENTIFY))
        expected = np.repeat(np.arange(4096, 4096 + packets, dtype=np.float32) / 32768, size)
        for index in range(packets):
            chunk(session, "1", 4096 + index, size)
            if late:
                assert len(turn.audio) < 24 and not turn.guard.submitted
            else:
                np.testing.assert_array_equal(hear(session, size), expected[index * size:(index + 1) * size])
        session._output(dict(type="response.audio_transcript.done", response_id="1", transcript=_FIRST))
        session._response_done(dict(id="1", status="completed"))
        if late:
            session._transcription(transcript("1", _IDENTIFY))
            np.testing.assert_array_equal(hear(session, len(expected)), expected if packets <= 600 else 0)
        clip = turn.guard.answer_copy
        assert not hear(session).any()
        if packets > 600:
            assert not clip or not clip.current()
            assert turn.overflow == late
            if late:
                session.callbacks.on_task_event.assert_called_once_with(
                    "reply_audio_failed", {"code": "response_buffer_full"})
        else:
            assert clip.current() and len(clip.chunks) < 24
            second = await begin(session, "2")
            second.frame = _PHOTO
            session._transcription(transcript("2", _SWITCH))
            answer(session, "2", _NEXT, size=3600)
            np.testing.assert_array_equal(hear(session, 3600), .25)
            third = await begin(session, "3")
            third.frame = _PHOTO
            session._transcription(transcript("3", _RECALL))
            answer(session, "3", "这句外来回答不应该播放。", value=-8192, size=3600)
            np.testing.assert_array_equal(hear(session, len(expected)), expected)
            assert not hear(session).any()
            voice.assert_not_called()
            work.run.assert_not_called()
            session.callbacks.on_task_event.assert_not_called()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("bad", ["tiny", "too_many", "more", "dtype", "shape", "nan", "empty"])
def test_short_reply_limits_are_independent_of_compaction(bad):
    """合并不能重置累计额度。拒绝碎包洪泛、额外样本、错误布局和非有限值。"""
    clip = HeardReply()
    if bad in ("tiny", "too_many", "more"):
        count, size = {"tiny": (128, 10), "too_many": (128, 120), "more": (2400, 120)}[bad]
        for _ in range(count):
            clip.append(np.full(size, .5, np.float32))
        assert clip.available and len(clip.chunks) < 24 and clip.samples == count * size
        clip.append(np.zeros(1, np.float32))
    else:
        clip.append({"dtype": np.ones(100), "shape": np.ones((24, 1), np.float32),
                     "nan": np.array([np.nan], np.float32), "empty": np.array([], np.float32)}[bad])
    assert not clip.available and not clip.chunks


async def _pause_count(session):
    """让第一段数列先真正播放半秒，保留可逐样本核对的四秒半余音。"""
    old = await ask(session, "count", "从一数到二十")
    answer(session, "count", "数列。", size=120000)
    np.testing.assert_array_equal(hear(session, 12000), .25)
    return old.guard


async def _flush(session):
    """等内部短句任务收尾。额外刷新与重复完成事件均不能触发第二次请求。"""
    if session._checks:
        finished = await asyncio.gather(*session._checks, return_exceptions=True)
        assert all(item is None or isinstance(item, asyncio.CancelledError) for item in finished)
    session._pump()
    assert not session.turns


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize("control", ["继续数", "不用继续数了"])
@pytest.mark.parametrize("mode", ["silent", "low", "text", "empty", "incomplete", "cut"])
def test_failed_answer_never_sounds_like_a_resume_offer(call, late, control, mode):
    """静音、仅字幕和不完整主答各报一次。失败提示是同音色固定句，旧断点按用户明示处理。"""
    session, work, voice = call

    async def run():
        """将完成回执与转写交换次序，确保先前听过的声音不重播、未听完的坏音频不串入。"""
        old = await _pause_count(session)
        turn = await begin(session, "q")
        if not late:
            session._transcription(transcript("q", _QUESTION))
        if mode in ("silent", "low", "cut"):
            chunk(session, "q", {"silent": 0, "low": 1, "cut": 8192}[mode], 12000)
            if not late:
                np.testing.assert_array_equal(hear(session), .25 if mode == "cut" else 0)
        if mode != "empty":
            session._output(dict(type="response.audio_transcript.done", response_id="q", transcript=_REPLY))
        status = "incomplete" if mode in ("cut", "incomplete") else "completed"
        session._response_done(dict(id="q", status=status))
        if late:
            assert not turn.guard.submitted
            voice.assert_not_called()
            session._transcription(transcript("q", _QUESTION))
        session._response_done(dict(id="q", status="completed"))
        await _flush(session)
        assert session.interruption.saved == (old,) and old.suspended and not session.interruption.prompt
        assert voice.await_count == 1 and voice.await_args.args[0] == _NOTICE
        work.run.assert_not_called()
        session.callbacks.on_task_event.assert_called_once_with(
            "reply_audio_failed", {"code": "response_audio_missing"})
        if status == "completed" and mode != "empty":
            assert session.client.get_reply_text().count(_REPLY) == 1
        assert _NOTICE not in session.client.get_reply_text()
        np.testing.assert_array_equal(hear(session), -.5)
        assert not hear(session).any() and not turn.guard.heard_relation(session.interruption.clock())
        await ask(session, "choice", control)
        assert not session.interruption.saved
        np.testing.assert_array_equal(hear(session, 108000), .25 if control == "继续数" else 0)
        assert not hear(session).any() and voice.await_count == 1
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("late", [True, False])
@pytest.mark.parametrize("prefix,per_packet", [(1200, 120), (30720, 480), (30721, 30721),
                                                (216000, 4800), (120000, 120000)])
def test_only_remove_excessive_initial_digital_silence(call, late, prefix, per_packet):
    """相同前导空白不受转写和切包影响。短静音保留原长，长静音保留辅音之前的起音区。"""
    session, _, voice = call

    async def run():
        """开头静音之后是极弱波形和完整句间停顿。首个有效采样之后禁止缩短任何停顿。"""
        turn = await begin(session, "a")
        if not late:
            session._transcription(transcript("a", _QUESTION))
        for _ in range(prefix // per_packet):
            chunk(session, "a", 0, per_packet)
        assert not turn.guard.submitted
        if not late:
            assert turn.samples <= phone_cloud.PREBUFFER_SAMPLES
        chunk(session, "a", 6, 600)
        chunk(session, "a", -8, 1200)
        chunk(session, "a", 0, 36000)
        chunk(session, "a", 10, 1200)
        session._response_done(dict(id="a", status="completed"))
        if late:
            session._transcription(transcript("a", _QUESTION))
        keep = prefix if prefix <= 30720 else 3600
        expected = np.repeat(np.array([0, 6, -8, 0, 10], dtype=np.float32) / 32768,
                             [keep, 600, 1200, 36000, 1200])
        assert turn.audible and turn.guard.submitted == len(expected)
        np.testing.assert_array_equal(hear(session, len(expected)), expected)
        assert not hear(session).any() and not turn.guard.heard_relation(session.interruption.clock())
        voice.assert_not_called()
        session.callbacks.on_task_event.assert_not_called()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("count", [True, False])
def test_long_stream_gaps_do_not_erase_following_audio(call, count):
    """长静音前缀不占满普通回答预算。数数保留拍点，主答首音之后连整包静音都不得删掉。"""
    session, _, voice = call

    async def run():
        """合成超过九十秒的纯静音和紧贴同包最后一个采样的起音，确认随后正文未触发截尾。"""
        turn = await ask(session, "q", "从一数到二十" if count else _QUESTION)
        if not count:
            for _ in range(50):
                chunk(session, "q", 0, 48000)
            assert not turn.guard.submitted and turn.samples == 3600
        mixed = np.zeros(39001, "<i2")
        mixed[-1] = 4096
        session._output(dict(type="response.audio.delta", response_id="q",
                             delta=base64.b64encode(mixed.tobytes()).decode()))
        chunk(session, "q", 8192, 1200)
        chunk(session, "q", 0, 48000)
        chunk(session, "q", -8192, 1200)
        session._response_done(dict(id="q", status="completed"))
        expected = np.repeat(np.array([0, .125, .25, 0, -.25]), [39000 if count else 3600, 1, 1200, 48000, 1200])
        assert not turn.truncated and not turn.overflow and turn.guard.submitted == len(expected)
        np.testing.assert_array_equal(hear(session, len(expected)), expected)
        voice.assert_not_called()
        session.callbacks.on_task_event.assert_not_called()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("defect", ["", "silent", "different", "timeout", "wrong_voice", "closed", "overlong"])
def test_missing_reply_only_uses_fixed_preapproved_voice(call, monkeypatch, defect):
    """固定提示通过原百炼协议逐字、逐音色验证，禁止转发原字幕、现场帧和原问。失败不重复也不降级。"""
    session, _, _ = call
    client = session.client
    monkeypatch.delattr(client, "prompt_audio")
    messages = events("多余的说明。" if defect == "different" else _NOTICE,
                      value=0 if defect == "silent" else -16384, size=72001 if defect == "overlong" else 6000)
    if defect == "wrong_voice":
        messages[-1]["response"]["voice"] = "another"
    socket = Socket([] if defect == "timeout" else messages)
    opened = Mock(return_value=socket, side_effect=OSError if defect == "closed" else None)
    monkeypatch.setattr(bailian_client, "open_socket", opened)

    async def run():
        """第二次失声只能复用本次启动内同音色已验证短句。任何错误仅保留原字幕和一个失败事件。"""
        assert bailian_prompt.permitted(_NOTICE) and not bailian_prompt.permitted(_NOTICE + _REPLY)
        assert bailian_prompt.prompt_timeout(_NOTICE) == 3
        for i in range(1 if defect else 2):
            await ask(session, str(i), _QUESTION, frame=b"private-frame")
            session._output(dict(type="response.text.delta", response_id=str(i), delta=_REPLY))
            session._response_done(dict(id=str(i), status="completed"))
            await _flush(session)
            np.testing.assert_array_equal(hear(session, 6000), 0 if defect else -.5)
            assert not hear(session).any()
            assert session.callbacks.on_task_event.call_count == i + 1
            assert client.get_reply_text().count(_REPLY) == i + 1
        assert opened.call_count == 1
        assert all(value not in repr(socket.sent) for value in (_QUESTION, _REPLY, "private-frame"))
        if socket.sent:
            options = socket.sent[0]["session"]
            assert options["instructions"].endswith(_NOTICE) and not options["enable_search"]
            assert options["audio"]["output"]["voice"] == VOICE and not options.get("tools")
            assert all(item["type"] != "input_image_buffer.append" for item in socket.sent)
        assert bool(client._prompt_cache) == (not defect)
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("reason", ["voice", "device", "cloud", "switch", "disconnect", "speaker"])
@pytest.mark.parametrize("queued", [True, False])
def test_failed_voice_notice_obeys_permission_even_in_queue(call, reason, queued):
    """同音色失声提示也必须保持同一设备、主会话、音色和云端许可。声卡取样时仍有效验。"""
    session, _, voice = call

    async def run():
        """排队前撤权不生成，排队后撤权不出声，恢复一个开关不能重播已撤销语音。"""
        turn = await ask(session, "q", _QUESTION)
        if queued:
            session._response_done(dict(id="q", status="completed"))
            await _flush(session)
        if reason == "voice":
            session.client.voice = "other"
        elif reason == "device":
            session.client.consent_devices = False
        elif reason == "cloud":
            session.client.consent_cloud = False
        elif reason == "switch":
            session.client._phone_session = object()
        elif reason == "disconnect":
            session.devices.stop_event.set()
        else:
            session.devices.error = "error"
        if not queued:
            session._response_done(dict(id="q", status="completed"))
            await _flush(session)
        assert voice.await_count == int(queued)
        assert not hear(session).any() and turn.guard.is_set()
        session.client.consent_cloud = True
        session.client.voice = VOICE
        assert not hear(session).any()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("resolution", ["stop", "answer", "background", "decline", "resume"])
def test_failed_voice_notice_cannot_hold_up_user_or_replace_breakpoint(call, resolution):
    """短句尚未生成期间，停播和新插问可随时抢占。背景声只暂缓，明确决定直接使用原断点。"""
    session, _, voice = call

    async def run():
        """模拟原请求已经发出但尚未收到波形，确认状态和乱序返回均只结算一次。"""
        ready = asyncio.Event()
        release = asyncio.Event()

        async def delayed(text, gate):
            """仅准备一次提示，正常问题的原声不走此连接。"""
            assert text == _NOTICE
            gate.requested = True
            ready.set()
            await release.wait()
            return np.full(1200, -.5, np.float32)

        voice.side_effect = delayed
        old = await _pause_count(session)
        await ask(session, "a", _QUESTION)
        session._response_done(dict(id="a", status="completed"))
        await asyncio.wait_for(ready.wait(), 1)
        newer = await begin(session, "b")
        assert not hear(session).any()
        session.client.resume_audio["count"] = np.full(1200, .75, np.float32)
        text = dict(stop="停止播放", answer="水星是行星吗", background="我们一起去吃饭吧",
                    decline="不用继续数了", resume="继续数")[resolution]
        session._transcription(transcript("b", text))
        if resolution == "answer":
            answer(session, "b", "是行星。", size=2400)
        release.set()
        await _flush(session)
        if resolution == "answer":
            np.testing.assert_array_equal(hear(session, 2400), .25)
            np.testing.assert_array_equal(hear(session), .75)
            assert newer.guard.submitted == 2400 and session.interruption.saved == (old,)
        elif resolution == "background":
            np.testing.assert_array_equal(hear(session), -.5)
            assert session.interruption.saved == (old,) and not session.interruption.prompt
        elif resolution == "resume":
            np.testing.assert_array_equal(hear(session, 108000), .25)
            assert not session.interruption.saved
        else:
            assert old.is_set() and not session.interruption.saved
        assert not hear(session).any() and voice.await_count == 1
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["timeout", "late", "revoke", "cancelled", "canceled", "invalid", "side"])
def test_only_the_current_accepted_direct_answer_can_warn(call, mode):
    """仅有效普通答复报失声。超时后迟到的回复、撤回、残句、旁白无法重新申请短句。"""
    session, _, voice = call

    async def run():
        """分别模拟服务已接单或尚无回复、字幕迟到和明确撤权。迟到的真实波形也不得复活。"""
        old = await _pause_count(session)
        if mode == "late":
            await session._speech_started({"item_id": "q"})
            session._committed({"item_id": "q"})
            turn = session.turn
        else:
            turn = await begin(session, "q")
        if mode == "invalid":
            session._transcription(dict(transcript("q", _QUESTION), partial=True))
            session._missing_transcript(turn)
        else:
            session._transcription(transcript("q", "我们一起出去吃饭吧" if mode == "side" else _QUESTION))
        if mode == "revoke":
            turn.guard.set()
        if mode in ("timeout", "late"):
            session._missing_response(turn)
            if mode == "late":
                session._response_created(dict(id="q"))
            answer(session, "q", "已经超时的回答。", value=16384)
        else:
            status = mode if mode in ("canceled", "cancelled") else "completed"
            session._response_done(dict(id="q", status=status))
        await _flush(session)
        if mode in ("timeout", "late"):
            assert voice.await_count == 1 and voice.await_args.args[0] == _NOTICE
            session.callbacks.on_task_event.assert_called_once_with(
                "reply_audio_failed", {"code": "response_audio_missing"})
            np.testing.assert_array_equal(hear(session), -.5)
            assert old.suspended and not session.interruption.prompt
        else:
            voice.assert_not_called()
            assert not any(c.args[0] == "reply_audio_failed" for c in session.callbacks.on_task_event.call_args_list)
        assert "已经超时" not in session.client.get_reply_text()
        assert not np.any(hear(session) == .5)
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("decision", ["继续数", "不用继续数了"])
def test_real_answer_after_leading_silence_still_offers_the_same_breakpoint(call, decision):
    """插问收到前导空白、正文和中途静音后，只给一次同音色续问，继续与不继续使用原游标。"""
    session, _, voice = call

    async def run():
        """用不同波形逐段检查正文、静音、尾音、提示和原数列的先后顺序，不允许混在一起。"""
        old = await _pause_count(session)
        await ask(session, "a", _QUESTION)
        chunk(session, "a", 0, 2400)
        chunk(session, "a", 16384, 12000)
        chunk(session, "a", 0, 3600)
        answer(session, "a", _REPLY, value=4096, size=1200)
        await _flush(session)
        assert session.interruption.saved == (old,) and session.interruption.prompt
        assert voice.await_count == 1 and voice.await_args.args[0] == bailian_client.RESUME_CUES["count"]
        expected = np.repeat([0, .5, 0, .125, -.5], [2400, 12000, 3600, 1200, 1200])
        np.testing.assert_array_equal(hear(session, len(expected)), expected)
        assert not hear(session).any()
        await ask(session, "b", decision)
        np.testing.assert_array_equal(hear(session, 108000), .25 if decision == "继续数" else 0)
        assert not hear(session).any() and not session.interruption.saved
        if decision == "继续数":
            session.callbacks.on_task_event.assert_not_called()
        else:
            session.callbacks.on_task_event.assert_called_once_with("playback_stopped", {})
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("status", ["completed", "incomplete", "cancelled"])
def test_system_receipt_is_not_the_missing_automatic_reply(call, status):
    """插问系统状态时，只读任务自己的可信回执加原断点提示，空白自动主声不能另插失声提示。"""
    session, work, voice = call

    async def run():
        """合成系统时间回执，不访问本机时钟；完成、截断与撤销自动响应的结果应一致。"""
        old = await _pause_count(session)
        session.client.resume_audio["count"] = np.full(1200, .75, np.float32)
        turn = await ask(session, "status", "现在几点了？")
        session._response_done(dict(id="status", status=status))
        await _flush(session)
        assert turn.handles_task and turn.guard.receipt_only
        assert work.run.await_count == voice.await_count == 1
        assert voice.await_args.args[0] != _NOTICE
        np.testing.assert_array_equal(hear(session), -.5)
        np.testing.assert_array_equal(hear(session), .75)
        assert session.interruption.saved == (old,) and not hear(session).any()
        session.callbacks.on_task_event.assert_not_called()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("status", ["empty", "partial", "timeout"])
@pytest.mark.parametrize("phase", ["candidate", "confirmed", "offered"])
def test_broken_original_is_never_offered_as_a_resumable_answer(call, status, phase):
    """挂起的原答后来确认无声或截断，应撤销它的余音和续问，保留正常插答。"""
    session, _, voice = call

    async def run():
        """原答可以在候选、确认或续问已排队后失败，用户明确继续也不能重放已撤销的声音。"""
        session.client.resume_audio["reply"] = np.full(1200, .75, np.float32)
        old = await ask(session, "story", "讲一个海洋故事")
        if status == "partial":
            chunk(session, "story", 4096, 48000)
            np.testing.assert_array_equal(hear(session), .125)
        await begin(session, "side")
        if phase != "candidate":
            session._transcription(transcript("side", _QUESTION))
            assert old.guard.suspended
        if phase == "offered":
            answer(session, "side", _REPLY, size=2400)
            assert session.interruption.prompt
        if status == "timeout":
            session._missing_response(old)
        else:
            session._response_done(dict(id="story", status="completed" if status == "empty" else "incomplete"))
        if phase == "candidate":
            session._transcription(transcript("side", _QUESTION))
        if phase != "offered":
            answer(session, "side", _REPLY, size=2400)
        await _flush(session)
        assert old.guard.is_set() and not session.interruption.saved and not session.interruption.prompt
        np.testing.assert_array_equal(hear(session, 2400), .25)
        assert not hear(session).any()
        session.callbacks.on_task_event.assert_called_once_with(
            "reply_audio_failed", {"code": "response_audio_missing"})
        voice.assert_not_called()
        session._cancel_turns()

    asyncio.run(run())
