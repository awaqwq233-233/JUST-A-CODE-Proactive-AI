"""已确认长数列的本机与百炼口播。仅使用内存波形、假连接和声卡回调。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from src.omni import bailian_client, phone_native
from src.omni.media import LiveDevices
from src.omni.phone_dialogue import PhoneGuard, number_answer
from test_bailian_long_reply import choose, chunk, dialogue, finish, interrupt
from test_bailian_prompt import VOICE, ask, forbidden, hear
from test_phone_native import finish as finish_group
from test_phone_native import queue_client, render_sequence, voice, waveform


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """禁止测试连接真实服务或加载语音模型。"""
    from src.omni import phone_short
    monkeypatch.setattr(phone_short, "ShortSpeech", forbidden)
    monkeypatch.setattr(bailian_client, "open_socket", forbidden)
    monkeypatch.setattr(bailian_client, "selected_voice", forbidden)


@pytest.mark.parametrize("first,step,size", [(0, 1, 21), (99, -1, 21), (0, 1, 50), (99, -1, 50)])
def test_cached_words_and_last_interruption_have_exact_offsets(voice, first, step, size):
    """每个数字取合法最长一秒的原声，慢速整列可超过一分钟。靠近尾部打断仍按原词界恢复。"""
    client, pipe, queue = queue_client()
    client._native = voice
    numbers = tuple(first + i * step for i in range(size))
    text = number_answer(f"请慢慢从{first}数到{numbers[-1]}")
    for number in numbers:
        voice.clips[phone_native.NUMBERS[number]] = np.tile(waveform(number), 5)
    output = LiveDevices(None, None, 0)
    guard = pipe.response_guard
    guard.mark_number(text)
    asyncio.run(client._speak_count((1, text, guard), output))
    assert not queue.pending and guard.long_count and len(guard.number_clips) == size
    pcm = voice.lookup(text)
    assert guard.submitted == len(pcm) == 960 + size * 24000 + (size - 1) * 8400 + 1920
    assert client._playback_drain_seconds() > len(pcm) / 24000
    for index, (start, clip) in enumerate(guard.number_clips):
        assert start == 960 + index * (24000 + 8400)
        assert clip is voice.clips[phone_native.NUMBERS[numbers[index]]]
    point = guard.number_clips[-2][0]
    np.testing.assert_array_equal(render_sequence(output, point + 5300), pcm[:point + 5300])
    pipe.interruption.begin(1, [guard])
    pipe.interruption.resolve(1, question=True)
    assert guard.suspended and not render_sequence(output, 2400).any()
    pipe.interruption.decide("resume")
    np.testing.assert_array_equal(render_sequence(output, len(pcm) - point), pcm[point:])
    assert guard.number_replayed == 5300 and guard.consumed == guard.submitted
    assert client._playback_drain_seconds() == 28 and not render_sequence(output, 2400).any()


def test_native_long_count_reviews_every_group_and_discards_failed_audio():
    """十组各重试两次，最终保留五十秒、三百包已核验原声，任何前组迟到回执均无效。"""
    client, pipe, queue = queue_client()
    guard = pipe.response_guard
    text = number_answer("请慢慢从九十九数到五十")
    guard.mark_number(text)
    pipe.response_sequence = int("1" * 58)
    asyncio.run(client._speak_count((pipe.response_sequence, text, guard), None))
    assert guard.long_count and queue.pending.long_count
    identities, expected = set(), []
    for group in range(10):
        words = phone_native.NUMBERS[50:100][::-1][5 * group:5 * group + 5]
        for attempt in range(3):
            row = queue.next_input(True, 80)
            key = row["id"]
            assert len(key) <= 80 and key not in identities
            if identities:
                assert not queue.text_delta(next(iter(identities)), row["text"])
            identities.add(key)
            assert row["text"] == ("。", "，", "、")[attempt].join(words) + "。"
            assert queue.text_delta(key, row["text"])
            packet = waveform(3 * group + attempt)[:4000]
            for _ in range(30):
                queue.audio(key, packet)
            event = dict(id=key, state="completed", audio_samples=30 * 4000)
            review = queue.count_audio(event)
            assert review and len(review[1]) == 30
            heard = "".join(words if attempt == 2 else words[:-1])
            client._count_listener = SimpleNamespace(readback=lambda _: (heard, []))
            accurate = client._verify_count(*review)
            assert accurate == (attempt == 2)
            result = queue.event(event, accurate=accurate)
            if group < 9 or attempt != 2:
                assert result is None and not guard.submitted
        expected.extend([packet] * 30)
    assert result and result.cancellation is guard and result.buffered == 50 * 24000
    assert len(identities) == 30 and queue.stats()["count_retries"] == 20
    np.testing.assert_array_equal(np.concatenate(result.pcm), np.concatenate(expected))
    output = LiveDevices(None, None, 0)
    client._deliver_output("audio", np.concatenate(result.pcm), output, guard, complete=True)
    assert client._playback_drain_seconds() >= 50
    np.testing.assert_array_equal(render_sequence(output, 50 * 24000), np.concatenate(expected))


@pytest.mark.parametrize("case", ["manual", "wrong", "unbound", "desktop", "visual", "report", "broken", "stale"])
def test_long_count_requires_a_real_matching_local_turn(voice, case):
    """即使外部文本看似数列，也不得借用其他话轮、手动触发或工具入口的合成额度。"""
    client, pipe, queue = queue_client()
    text = number_answer("从一数到五十")
    guard = PhoneGuard() if case == "unbound" else pipe.response_guard
    guard.mark_number(number_answer("从五十数到一") if case == "wrong" else text)
    guard.manual = case == "manual"
    pipe.perception_only = case != "desktop"
    if case == "stale":
        pipe.response_sequence += 1
    identifier = {"report": "visual:1:report", "visual": "visual:1:1"}.get(case, "visual:1:short")
    if case == "broken":
        text = text.replace("、17、", "、18、")
    assert not queue.offer_reply(identifier, text, guard)
    if case not in ("report", "visual", "broken"):
        client._native = voice
        asyncio.run(client._speak_count((1, text, guard), LiveDevices(None, None, 0)))
    assert not guard.long_count and not guard.submitted and queue.pending is None
    assert client._playback_drain_seconds() == 28


@pytest.mark.parametrize("before,decision", [(True, "resume"), (False, "resume"), (False, "decline")])
def test_interrupted_long_count_cannot_overtake_the_foreground(before, decision):
    """已转写的旧问题刚交给后台或合成到第七组时插话，旧进度保留，先应答，再遵从用户决定。"""
    client, pipe, queue = queue_client()
    old = pipe.response_guard
    old.interruptible = True
    old.protect()
    text = number_answer("从一数到五十")
    old.mark_number(text)
    if not before:
        asyncio.run(client._speak_count((1, text, old), None))
        for index in range(6):
            assert finish_group(queue, queue.next_input(True, 90), index) is None
        current_group = queue.next_input(True, 80)
    pipe._phone_playing.append(old)
    old.paused = old.suspended = True
    pipe.response_guard = current = PhoneGuard()
    pipe.response_sequence = 2
    pipe.interruption.saved = (old,)
    pipe.interruption.bind(current)
    assert queue.offer_reply("visual:2", "等于八。", current)
    if before:
        asyncio.run(client._speak_count((1, text, old), None))
    else:
        assert finish_group(queue, current_group, 6) is None
    assert old.long_count
    side = queue.next_input(True, 70)
    assert side["text"] == "等于八。"
    assert finish_group(queue, side).cancellation is current
    assert queue.next_input(True, 65) is None
    pipe.interruption.decide(decision)
    if decision == "resume":
        for index in range(0 if before else 7, 10):
            row = queue.next_input(True, 60)
            assert row["text"].startswith(phone_native.NUMBERS[index * 5 + 1] + "。")
            result = finish_group(queue, row, index)
        assert result.cancellation is old and len(result.pcm) == 10
        np.testing.assert_array_equal(np.concatenate(result.pcm), np.concatenate(list(map(waveform, range(10)))))
    else:
        assert old.is_set() and queue.next_input(True, 60) is None
    queue.cancel()


@pytest.mark.parametrize("case", ["packets", "duration", "rotation", "cancel", "short"])
def test_group_limits_and_ordinary_count_limits_remain_enforced(case):
    """长列每组仍有独立包数、时长和上行余量限制，普通计数不扩容。"""
    _, pipe, queue = queue_client()
    guard = pipe.response_guard
    text = number_answer("从一数到二十" if case == "short" else "从一数到五十")
    guard.mark_number(text)
    assert queue.offer_reply("visual:1", text, guard)
    assert guard.long_count == (case != "short")
    if case == "rotation":
        assert queue.next_input(True, 13) is None
    else:
        row = queue.next_input(True, 90)
        if case == "cancel":
            queue.cancel()
        elif case == "duration":
            queue.audio(row["id"], np.ones(12 * 24000 + 1, np.float32))
        elif case == "short":
            assert queue.active.sample_limit == 26 * 24000
            for _ in range(4):
                assert queue.text_delta(row["id"], row["text"])
                queue.audio(row["id"], np.ones(7 * 24000, np.float32))
                assert queue.event(dict(id=row["id"], state="completed", audio_samples=7 * 24000)) is None
                row = queue.next_input(True, 80)
        else:
            for _ in range(129):
                queue.audio(row["id"], waveform()[:12])
    assert guard.is_set() and not guard.submitted and not queue.active and not queue.pending


@pytest.mark.parametrize("pause", ["no", "resume", "cancel"])
def test_cloud_many_packets_interrupt_and_continue_from_exact_sample(pause):
    """百炼已确认五十项时，模拟超过一分钟的密集小包。插话、续问、决定都不得让旧音频串播。"""
    async def run():
        """每个数字使用独立音量，实际声卡交付的每一段都和原响应核对。"""
        session, _ = dialogue()
        session.client.resume_audio["count"] = session.client.resume_audio.pop("reply")
        text = "请慢慢从九十九数到五十"
        old = await ask(session, "count", text)
        assert old.guard.long_count and old.streaming_reply
        assert old.guard.count_sequence == number_answer(text).replace("，", "、")
        chunk(session, "count", 8192, 48000)
        np.testing.assert_array_equal(hear(session), .25)
        assert session._has_count_tail() and not old.complete
        old.watchdog.cancel()
        session._missing_response(old)
        assert old.watchdog.when() > asyncio.get_running_loop().time() and not old.complete
        samples = np.repeat(np.arange(99, 49, -1) * 100, 13)
        for index, value in enumerate(samples):
            if pause != "no" and index == 164:
                await interrupt(session)
                assert old.guard.suspended and not session._has_count_tail()
            chunk(session, "count", value, 2400)
        finish(session, "count", number_answer(text))
        assert not old.overflow and not old.truncated and len(old.audio) < 32
        if pause != "no":
            assert not hear(session).any() and old.guard.consumed == 1200
            await choose(session, "继续数" if pause == "resume" else "不用继续数了")
        if pause == "cancel":
            assert old.guard.is_set() and not hear(session).any() and old.guard.consumed == 1200
        else:
            assert session._has_count_tail()
            np.testing.assert_array_equal(hear(session, 46800), .25)
            expected = np.repeat(samples.astype(np.float32) / 32768, 2400)
            np.testing.assert_array_equal(hear(session, len(expected)), expected)
            assert old.guard.consumed == old.guard.submitted == 48000 + len(expected)
        assert not session._has_count_tail() and not session.turns and not session.interruption.saved
        assert session.devices.playback_queue_max < session.devices.playback.maxsize
        session.client.prompt_audio.assert_not_called()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("case", ["short", "pending", "unbound", "partial", "early", "late_id", "reply"])
def test_long_count_only_after_final_matching_cloud_transcript(case):
    """无项号的旧版协议仍可普通应答，缺少最终转写、正式提交或响应归属时不能提前扩容。"""
    async def run():
        """按不同顺序给主连接注入提交、响应和转写，检查每道保护独立生效。"""
        session, _ = dialogue()
        await session._speech_started({"item_id": "a"})
        turn = session.turn
        if case != "early":
            session._committed({"item_id": "a"})
            if case != "late_id":
                session._response_created({"id": "a", "voice": VOICE})
        text = {"short": "从一数到二十", "reply": "讲一个故事"}.get(case, "从一数到二十一")
        event = {"type": "conversation.item.input_audio_transcription.completed", "transcript": text}
        if case != "unbound":
            event["item_id"] = "a"
        if case == "partial":
            event["partial"] = True
        if case != "pending":
            session._transcription(event)
        assert turn.guard.long_count == (case == "late_id")
        if case == "late_id":
            assert not turn.streaming_reply
            session._response_created({"id": "a", "voice": VOICE})
            assert turn.streaming_reply
        elif case == "reply":
            assert turn.streaming_reply and not session._has_count_tail()
        else:
            assert not turn.streaming_reply
            assert turn.waiting == (case in ("early", "pending", "partial"))
            packets = 128 if turn.waiting else 384
            for _ in range(packets):
                turn.stage(waveform()[:24])
            assert not turn.overflow
            turn.stage(waveform()[:24])
            assert turn.overflow and not turn.audio
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("case", ["complete", "cancel", "stall", "short"])
def test_natural_cloud_rotation_drains_only_authorized_long_tail(monkeypatch, case):
    """快进真实轮换循环的单调时钟，原有四十八秒预算之外也能交付末尾，停止或声卡卡死有界退出。"""
    async def run():
        """停止采集后每次让出执行权推进四秒的模拟声卡回调，不打开设备和网络。"""
        session, clock = dialogue()
        question = "从一数到二十" if case == "short" else "从一数到五十"
        turn = await ask(session, "long", question)
        for _ in range(35):
            chunk(session, "long", 8192, 2 * 24000)
        finish(session, "long", number_answer(question))
        entered = clock[0]
        session.sent_ms = session.client.session_seconds * 1000

        async def receive():
            """轮换期间连接保持空闲，退出时应被取消。"""
            await asyncio.Event().wait()

        async def advance(_):
            """停播时不再拉取样本。声卡停滞场景只推进时钟。"""
            clock[0] += 4
            if case == "cancel" and clock[0] - entered >= 8:
                session.client._stop.set()
            elif case != "stall":
                hear(session, 4 * 24000)
            await asyncio.sleep(0)

        session.receive = receive
        monkeypatch.setattr(bailian_client, "time", SimpleNamespace(monotonic=lambda: clock[0]))
        loop = Mock(wraps=asyncio)
        loop.sleep = advance
        monkeypatch.setattr(bailian_client, "asyncio", loop)
        await session.stream(rotating=True)
        elapsed = clock[0] - entered
        if case == "complete":
            assert turn.guard.consumed == turn.guard.submitted == 70 * 24000
            assert 70 <= elapsed < 80
        elif case == "cancel":
            assert elapsed == 8 and turn.guard.consumed == 4 * 24000
        elif case == "stall":
            assert 120 <= elapsed <= 125 and turn.guard.consumed == 0
        else:
            assert elapsed == 48 and turn.guard.consumed == 48 * 24000
        assert turn.guard.is_set() and not hear(session).any()

    asyncio.run(run())


def test_pending_long_count_survives_an_empty_playback_queue():
    """声卡先清完已提交的六十四包时，采集已结束也必须排空最后被限流暂存的一包。"""
    async def run():
        """压满队列水位后精确读空，确认后台仍能察觉未提交尾音。"""
        session, _ = dialogue()
        turn = await ask(session, "count", "从一数到五十")
        for _ in range(65):
            chunk(session, "count", 8192, 2400)
        assert turn.samples == 2400
        np.testing.assert_array_equal(hear(session, turn.guard.submitted), .25)
        assert turn.guard.consumed == turn.guard.submitted and session.devices.playback.empty()
        assert session._has_count_tail()
        session._pump()
        np.testing.assert_array_equal(hear(session, 2400), .25)
        assert not session._has_count_tail()
        session._cancel_turns()

    asyncio.run(run())
