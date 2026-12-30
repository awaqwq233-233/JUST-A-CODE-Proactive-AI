"""本地手机原声。只用可区分的合成波形、内存队列和伪 WS，不开启设备或后端。"""

import asyncio
from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from new_computer_download import prepare_phone_voice as installer
from src.omni import phone_native as native
from src.omni import realtime_protocol as protocol
from src.omni.gateway_client import GatewayClient
from src.omni.media import LiveDevices
from src.omni.phone_dialogue import PhoneGuard, number_answer
from src.omni.phone_interrupt import PhoneInterruption, RESUME_CUES
from src.omni.phone_labels import CUE
from src.omni.task_speech import TaskSpeechQueue


def waveform(i=0):
    """各项波形高度唯一，能直接在拼接后的实际样本里检出错位和漏项。"""
    return np.full(4800, (i + 1) / 120, dtype="<f4")


@pytest.fixture
def voice():
    """仅在内存中建立完整的模拟词表。"""
    cache = native.NativeVoice()
    cache.clips.update((word, waveform(i)) for i, word in enumerate(native.VOCABULARY))
    return cache


def test_template_and_item_identity(tmp_path):
    """换模板、挪错数字、截断和软链都不能命中。未命中时也不借用内置模板。"""
    reference = waveform(1)
    cache = native.NativeVoice.load(reference, tmp_path)
    for i in range(4):
        cache.save(native.NUMBERS[i], waveform(i))
    assert not cache.ready and not native.NativeVoice.load(waveform(2), tmp_path).clips
    first = cache.folder / "0.pcm"
    (cache.folder / "1.pcm").write_bytes(first.read_bytes())
    (cache.folder / "2.pcm").write_bytes(b"truncated")
    (cache.folder / "3.pcm").unlink()
    (cache.folder / "3.pcm").symlink_to(first)
    loaded = native.NativeVoice.load(reference.copy(), tmp_path)
    assert list(loaded.clips) == ["零"]
    assert loaded.lookup("0、1。") is None
    assert first.stat().st_mode & 0o077 == 0
    np.testing.assert_array_equal(loaded.clips["零"], waveform())


@pytest.mark.parametrize("word,pcm", [
    ("刚才用户说的话", waveform()), ("零", np.zeros(4800, dtype="<f4")),
    ("零", np.full(4800, np.nan, dtype="<f4")), ("零", np.tile(waveform(), 6)),
    (CUE, waveform().astype("float64")), (CUE, waveform()[:, None]),
])
def test_cache_only_accepts_fixed_bounded_audio(tmp_path, word, pcm):
    """内容或 PCM 不合规时不向缓存写任何文件。"""
    cache = native.NativeVoice.load(waveform(), tmp_path)
    with pytest.raises(ValueError):
        cache.save(word, pcm)
    assert not cache.folder.exists()


def test_every_twenty_item_sequence(voice):
    """穷举所有二十项升降数列，逐项验证源样本和间隔，慢速不能只延长尾部。"""
    assert voice.ready
    for first in range(81):
        for start, end, step in ((first, first+19, 1), (first+19, first, -1)):
            for mode, gap in (("", 3360), ("慢慢", 8400)):
                text = number_answer(f"请{mode}从{start}数到{end}")
                pcm = voice.lookup(text)
                assert pcm.dtype == np.float32 and len(pcm) < 26 * 24000
                cursor = 960
                for i in range(start, end + step, step):
                    source = voice.clips[native.NUMBERS[i]]
                    assert np.array_equal(pcm[cursor:cursor+len(source)], source)
                    cursor += len(source)
                    delay = gap if i != end else 1920
                    if i == 10 and step == -1 and i != end:
                        delay = max(delay, 4800)
                    assert not pcm[cursor:cursor+delay].any()
                    cursor += delay
                assert cursor == len(pcm)


def test_separate_ten_from_the_next_digit(voice):
    """只延长连读歧义处，边界索引和慢速倒数都仍由实际样本决定。"""
    for line, delays in [("11、10、9、8。", (140, 200, 140)), ("11，10，9，8。", (350, 350, 350)),
                         ("9、10、11。", (140, 140)), ("11、10。", (140,))]:
        pcm, offsets = voice.count_audio(line)
        assert len(offsets) == len(delays) + 1
        for ((begin, clip), (end, _)), gap in zip(zip(offsets, offsets[1:]), delays):
            assert end - begin - len(clip) == gap * 24
            np.testing.assert_array_equal(pcm[begin:begin + len(clip)], clip)
        start, clip = offsets[-1]
        assert len(pcm) - start - len(clip) == 80 * 24


@pytest.mark.parametrize("text", [
    "0、2。", "01、2。", "0、1，2。", "2、2。", "1、2、1。", "收到1、2。",
    "、".join(map(str, range(51))) + "。", "99、100。", "3加5等于9。", "7除以2等于3。",
    "型号等于8。", "3加5等于8。继续。", "等于", "一", "搜到的相似款是手机。",
])
def test_no_arbitrary_phrase_or_invalid_answer(voice, text):
    """不能从用户话语、错误算式或未授权的数列拼出原声。"""
    assert voice.lookup(text) is None


@pytest.mark.parametrize("invalid", [None, "等于八。", "三加五等于八。", "3加5等于8。", "1、2、3、5。"])
def test_count_positions_require_an_entire_verified_sequence(voice, invalid):
    """算式、跳号和未经预制的词不能向续播逻辑提供伪造的词界。"""
    assert voice.count_audio(invalid) == (None, ())
    del voice.clips["十七"]
    assert voice.count_audio(number_answer("从一数到二十")) == (None, ())


def test_verified_calculations_use_actual_result(voice):
    """同一个有界算法覆盖结果 0–99，负数和大数交给同会话实时中文读法。"""
    for n in range(100):
        pcm = voice.lookup(number_answer(f"{n}加零等于多少"))
        np.testing.assert_array_equal(pcm[960:5760], voice.clips["等于"])
        np.testing.assert_array_equal(pcm[-9360:-4560], voice.clips[native.NUMBERS[n]])
    for text, expected in (("3减5等于负2。", "负二"), ("99乘99等于9801。", "九千八百零一"),
                           ("99加11等于110。", "一百一十")):
        assert native.calculation_word(text) == expected
        assert voice.lookup(text) is None
    assert native.spoken_equation("3加5等于8。") == "三加五等于八。"
    assert native.spoken_equation("3减5等于负2。") == "三减五等于负二。"
    assert not native.spoken_equation("3加5等于9。")


def test_installer_requires_both_directions_and_clear_gaps():
    """任务回执成功仍有可能少念、连念或切错，复听未通过时整组拒收。"""
    group = ("一", "二", "三")
    valid = np.concatenate([np.pad(waveform(i), 3000) for i in (5, 6, 7)])
    for forward, reverse, pcm, success in (
        ("一二三", "三二一", valid, True), ("一三", "三二一", valid, False),
        ("一二三", "三一二", valid, False), ("一二三", "三二一", waveform(7), False),
    ):
        answers = iter([forward, reverse])
        model = SimpleNamespace(readback=lambda _: (next(answers), []))
        clips = installer.split_group(model, group, pcm)
        assert bool(clips) == success
        for clip in clips.values():
            assert .15 * 24000 <= len(clip) <= 24000 and clip[0] == clip[-1] == 0.


@pytest.mark.parametrize("problem", ["", "wrong_text", "wrong_count", "backend"])
def test_installer_validates_real_ws_receipts(problem):
    """使用正式消息结构，只留完全匹配的固定语料，损坏的字面回执或半截语音不可复用。"""
    class Socket:
        """逐条响应合成任务。"""

        async def send(self, packet):
            """确认没有传图或真实音频，然后模拟唯一 ID 的返回。"""
            items = json.loads(packet)["input"]
            assert not protocol.decode_pcm(items["audio"]).any() and "video_frames_b64" not in items
            task = items["task_speech"]
            identity = task["id"]
            assert identity.startswith("visual:") and task["text"] == CUE
            self.events = iter([
                dict(type="task.speech", id=identity, state="accepted"),
                dict(type="response.output.delta", task_speech_id=identity, kind="text",
                     text=CUE if problem != "wrong_text" else "其它"),
                dict(type="response.output.delta", task_speech_id=identity, kind="audio",
                     audio=protocol.encode_pcm(waveform(9))),
                dict(type="task.speech", id=identity, state="error" if problem == "backend" else "completed",
                     audio_samples=1 if problem == "wrong_count" else 4800),
            ])

        async def recv(self):
            """逐项交付 JSON 事件。"""
            return json.dumps(next(self.events))

    if problem in ("wrong_text", "wrong_count"):
        with pytest.raises(ValueError):
            asyncio.run(installer.synthesize(Socket(), CUE))
    else:
        clip = asyncio.run(installer.synthesize(Socket(), CUE))
        if problem == "backend":
            assert clip is None
        else:
            np.testing.assert_array_equal(clip, waveform(9))


def queue_client():
    """独立建立本地手机的话轮、代次和广播队列，不加载模型。"""
    client = GatewayClient(phone_usb=True, transcription_enabled=True)
    client._pipeline = pipe = SimpleNamespace(
        generation=1, current=lambda rev: rev == 1, lock=threading.RLock(), user_quiet=lambda: True,
        response_guard=PhoneGuard(), perception_only=True, _phone_playing=[], response_sequence=1,
        interruption=PhoneInterruption(client.count))
    client._speech = queue = TaskSpeechQueue(pipe, client.callbacks)
    return client, pipe, queue


def queued_sequence(voice, question):
    """由正式 Gateway 组成数列，十七使用非恒定波形，能区分半个数和从头念完整的数。"""
    client, pipe, _ = queue_client()
    client._native = voice
    voice.clips["十七"] = np.linspace(.01, .39, 13440, dtype=np.float32)
    output = LiveDevices(None, None, 0)
    text = number_answer(question)
    guard = pipe.response_guard
    guard.mark_number(text)
    asyncio.run(client._speak_count((1, text, guard), output))
    position, = (pos for pos, clip in guard.number_clips if clip is voice.clips["十七"])
    return output, pipe.interruption, guard, voice.lookup(text), position


def render_sequence(output, size):
    """按实际声卡格式读取任意尺寸的样本，包含跨数字和跨前缀的回调。"""
    block = np.empty((size, 1), dtype=np.float32)
    output.speaker_callback(block, size, None, False)
    return block[:, 0]


@pytest.mark.parametrize("text", native.WORK_NOTICES)
def test_task_status_clips_play_once_without_waiting_for_a_model(voice, text):
    """固定工作回执只提交一次，下一次声卡回调即能发声。取消后余音不可继续交付。"""
    client, pipe, queue = queue_client()
    client._native = voice
    guard = pipe.response_guard
    guard.protect()
    speaker = LiveDevices(None, None, 0)
    assert client._work_voice("visual:1:task", text, guard, speaker)
    assert not guard.generating and not queue.pending
    assert not client._work_voice("visual:1:task", text, guard, speaker)
    np.testing.assert_array_equal(render_sequence(speaker, 1200), voice.clips[text][:1200])
    guard.set()
    assert not render_sequence(speaker, 1200).any()


@pytest.mark.parametrize("mode", ["dynamic", "missing", "withdraw", "superseded", "stopped"])
def test_work_voice_never_substitutes_another_response(voice, mode):
    """未预制的回执只交给原会话，撤权或过期时连模型请求也不能重发。"""
    client, pipe, queue = queue_client()
    client._native = voice
    guard = pipe.response_guard
    guard.protect()
    text = native.WORK_NOTICES[0]
    if mode == "missing":
        del voice.clips[text]
    elif mode == "dynamic":
        text = "上海明天下午有小雨。"
    elif mode == "withdraw":
        guard.bind_validity(lambda: False)
    elif mode == "superseded":
        pipe.response_guard = PhoneGuard()
    else:
        client._stop.set()
    speaker = LiveDevices(None, None, 0)
    allowed = mode in {"dynamic", "missing"}
    assert client._work_voice("visual:1:task", text, guard, speaker) is allowed
    assert not guard.submitted and bool(queue.pending) is allowed
    assert not render_sequence(speaker, 1200).any()


def test_appending_work_status_clips_keeps_previous_numbers_bound_to_their_voice(tmp_path):
    """增量补装时旧数字不需重制。新增音频也要绑定原词及模板。"""
    reference = waveform(1)
    cache = native.NativeVoice.load(reference, tmp_path)
    assert native.VOCABULARY[:len(native._BASE_VOCABULARY)] == native._BASE_VOCABULARY
    cache.save("十七", waveform(3))
    text, other = native.WORK_NOTICES[:2]
    cache.save(text, waveform(4))
    first = cache.folder / f"{native.VOCABULARY.index(text)}.pcm"
    second = cache.folder / f"{native.VOCABULARY.index(other)}.pcm"
    second.write_bytes(first.read_bytes())
    readback = native.NativeVoice.load(reference, tmp_path)
    assert set(readback.clips) == {"十七", text}
    assert not native.NativeVoice.load(waveform(2), tmp_path).clips


@pytest.mark.parametrize("question", ["从一数到二十", "慢慢从二十数到一"])
@pytest.mark.parametrize("inside,replay", [
    (-300, False), (0, False), (21, True), (6401, True), (11520, True),
    (11521, False), (13439, False), (13440, False), (13940, False)])
def test_interrupted_number_resumes_as_one_intelligible_word(voice, question, inside, replay):
    """确认时只重读未说完的数。数字之间和最后 80 毫秒的尾音不触发整词重播。"""
    output, flow, guard, pcm, start = queued_sequence(voice, question)
    point = start + inside
    np.testing.assert_array_equal(render_sequence(output, point), pcm[:point])
    flow.begin(1, [guard])
    assert not render_sequence(output, 121).any()
    flow.resolve(1, question=True)
    assert not render_sequence(output, 122).any()
    flow.decide("resume")
    want = pcm[start if replay else point:]
    heard = np.concatenate([render_sequence(output, 1199), render_sequence(output, len(want) - 1199)])
    np.testing.assert_array_equal(heard, want)
    assert guard.number_replayed == output.phone_count_replayed_samples == (inside if replay else 0)
    assert output.played_samples == len(pcm) + guard.number_replayed
    assert guard.submitted == guard.consumed == len(pcm)
    assert guard.number_prefix is None and not render_sequence(output, 1200).any()
    assert output.phone_resume_events == 1 and not output._parked


@pytest.mark.parametrize("resolution", ["resume", "decline", "expired", "reset", "noise"])
def test_interrupting_the_replayed_prefix_keeps_original_cursor(voice, resolution):
    """补读途中再次插话时，拒绝或超时清空余音，噪声释放不再重读，明确续播仍从同一数字开始。"""
    output, flow, guard, pcm, start = queued_sequence(voice, "从一数到二十")
    point = start + 6401
    render_sequence(output, point)
    flow.begin(1, [guard])
    flow.resolve(1, question=True)
    flow.decide("resume")
    np.testing.assert_array_equal(render_sequence(output, 1200), pcm[start:start + 1200])
    assert guard.consumed == point and guard.number_replayed == 1200
    flow.begin(2, [guard])
    flow.resolve(2, question=resolution != "noise")
    if resolution != "noise":
        assert not render_sequence(output, 1200).any()
        if resolution == "reset":
            flow.reset()
        else:
            flow.decide(resolution)
    if resolution in {"decline", "expired", "reset"}:
        assert not render_sequence(output, len(pcm)).any() and not output._parked
        assert guard.consumed == point and guard.number_replayed == 1200
    else:
        want = pcm[start + (1200 if resolution == "noise" else 0):]
        np.testing.assert_array_equal(render_sequence(output, len(want)), want)
        assert guard.consumed == guard.submitted == len(pcm)
        assert guard.number_replayed == 6401 + (0 if resolution == "noise" else 1200)


def test_noise_mid_number_keeps_sample_exact_continuity(voice):
    """只暂停核对的杂音、旁白不能重置数字起点或增加样本。"""
    output, flow, guard, pcm, start = queued_sequence(voice, "从一数到二十")
    point = start + 6401
    before = render_sequence(output, point)
    flow.begin(1, [guard])
    assert not render_sequence(output, 1200).any()
    flow.resolve(1)
    np.testing.assert_array_equal(np.concatenate((before, render_sequence(output, len(pcm) - point))), pcm)
    assert output.played_samples == guard.consumed == len(pcm) and not guard.number_replayed


def finish(queue, request, index=0, *, error=False):
    """用真实语音队列的事件顺序返还一组样本及正确或错误的终态。"""
    identity = request["id"]
    queue.event(dict(id=identity, state="accepted"))
    assert queue.text_delta(identity, request["text"])
    assert queue.audio(identity, waveform(index)) is None
    return queue.event(dict(id=identity, state="completed", audio_samples=4799 if error else 4800))


@pytest.mark.parametrize("caption,literal", [
    ("3加5等于8。", "三加五等于八。"), ("99乘99等于9801。", "九十九乘九十九等于九千八百零一。"),
    ("3加5等于9。", None),
])
def test_uncached_calculation_sends_only_verified_equations(caption, literal):
    """未预制时仍由当前参考音的 WS 回答，只接受已核算的整句。"""
    client, pipe, queue = queue_client()
    asyncio.run(client._speak_priority("visual:1", caption, pipe.response_guard, None, calculation=True))
    request = queue.next_input(True, 30)
    if literal:
        assert request["text"] == literal
    else:
        assert request is None


@pytest.mark.parametrize("bad", [True, False])
def test_uncached_template_collects_all_count_groups_or_none(bad):
    """缺少该模板缓存时分组合成，各组均有独立 ID，任一组失败绝不播半截数列。"""
    client, pipe, queue = queue_client()
    guard = pipe.response_guard
    text = number_answer("从九十九数到八十")
    guard.mark_number(text)
    asyncio.run(client._speak_count((1, text, guard), None))
    ids = set()
    for i in range(4):
        row = queue.next_input(True, 80)
        assert row["id"] not in ids
        ids.add(row["id"])
        words = native.NUMBERS[80:100][::-1][i*5:i*5+5]
        assert row["text"] == "。".join(words) + "。"
        result = finish(queue, row, i, error=bad and i == 3)
        if i < 3 or bad:
            assert result is None
    if bad:
        assert guard.is_set()
    else:
        assert result.cancellation is guard
        np.testing.assert_array_equal(np.concatenate(result.pcm), np.concatenate([waveform(i) for i in range(4)]))
    assert not queue.active and not queue.pending


def test_recovered_search_and_prompt_never_bypass_guard():
    """只允许当前连接已恢复的旧查图和固定续播问句，拒绝借旧标记朗读其他内容。"""
    client, pipe, queue = queue_client()
    old = PhoneGuard()
    old.topic, old.interruptible, old.suspended = "search", True, True
    old.protect()
    state = pipe.interruption
    pipe._phone_playing.append(old)
    state.saved, state.answer = (old,), pipe.response_guard
    state.answer.submitted = 123
    assert not queue.offer_reply("visual:1", CUE, old)
    offer = state.offer(state.answer)
    pipe.take_resume_offer = lambda: offer
    assert not queue.offer_reply("visual:resume:1", "其他", state.prompt)
    client._offer_phone_resume(None)
    prompt = queue.next_input(True, 30)
    assert prompt["text"] == RESUME_CUES["search"]
    assert finish(queue, prompt).cancellation is state.prompt
    state.decide("resume")
    assert not queue.offer_reply("visual:1", "任意字幕", old)
    assert queue.offer_reply("visual:1", CUE, old)
    assert finish(queue, queue.next_input(True, 30)).cancellation is old
    old.submitted = 123
    assert not queue.offer_reply("visual:1", CUE, old)


@pytest.mark.parametrize("active", [True, False])
@pytest.mark.parametrize("resume", [True, False])
def test_parked_uncached_count_yields_to_question(active, resume):
    """旧模板在排队或已发出首组后被打断时，前台可先答，拒绝继续则不再取下一组。"""
    client, pipe, queue = queue_client()
    old = pipe.response_guard
    text = number_answer("从一数到二十")
    old.mark_number(text)
    assert queue.offer_reply("visual:1", text, old)
    first = queue.next_input(True, 80) if active else None
    old.suspended = old.paused = True
    pipe.response_guard = current = PhoneGuard()
    pipe.interruption.saved = (old,)
    pipe.interruption.bind(current)
    assert queue.offer_reply("visual:2", "等于八。", current)
    if first:
        assert not finish(queue, first)
    row = queue.next_input(True, 70)
    assert row["text"] == "等于八。"
    assert finish(queue, row).cancellation is current
    assert queue.next_input(True, 65) is None
    pipe.interruption.decide("resume" if resume else "decline")
    row = queue.next_input(True, 60)
    if resume:
        assert row["text"].startswith("六。" if active else "一。")
    else:
        assert row is None
    queue.cancel()
    assert not queue.pending and not queue.active and not queue._held


@pytest.mark.parametrize("handoff", ["pending", "held"])
def test_repeated_stop_does_not_interrupt_worker_cleanup(handoff):
    """连续轮询停止时只取消一次，让识图协程的子进程清理完整跑完。"""
    async def exercise():
        """模拟第一次取消后仍需异步等待的进程，覆盖前台和暂停中的两条路径。"""
        client, pipe, _ = queue_client()
        pipe.advance_phone = pipe.take_resume_offer = pipe.take_prepared_reply = lambda: None
        pipe.take_resumed_label = pipe.take_label_request = lambda: None
        started, cleaning, released = asyncio.Event(), asyncio.Event(), asyncio.Event()
        completed = []

        async def worker():
            """清理点必须可以让出事件循环，不允许第二次取消穿透。"""
            try:
                started.set()
                await asyncio.Future()
            finally:
                cleaning.set()
                await released.wait()
                completed.append(True)

        task = asyncio.create_task(worker())
        await started.wait()
        guard = pipe.response_guard
        if handoff == "pending":
            client._phone_check, client._phone_guard = task, guard
        else:
            client._held_check = task, guard
        guard.set()
        client._poll_phone(None)
        await asyncio.wait_for(cleaning.wait(), 1)
        for _ in range(4):
            client._poll_phone(None)
            await asyncio.sleep(0)
        assert task.cancelling() == 1 and not task.done()
        released.set()
        await asyncio.gather(task, return_exceptions=True)
        client._poll_phone(None)
        assert completed == [True] and not client._phone_check and not client._held_check

    asyncio.run(exercise())


@pytest.mark.parametrize("outcome", ["retry", "missing", "exhausted", "cancelled"])
def test_cold_verification_never_keeps_inaccurate_audio(outcome):
    """假设回执完整但少念了一个数，验证重试只替换错误组，超限或取消则不留任何可播半句。"""
    client, pipe, queue = queue_client()
    guard = pipe.response_guard
    text = number_answer("从一数到十")
    guard.mark_number(text)
    assert queue.offer_reply("visual:1", text, guard)
    first = queue.next_input(True, 50)
    assert finish(queue, first, 1) is None
    seen = {first["id"]}
    for attempt in range(3):
        row = queue.next_input(True, 45)
        identity = row["id"]
        assert identity not in seen
        seen.add(identity)
        assert queue.text_delta(identity, row["text"])
        queue.audio(identity, waveform(2 + attempt))
        receipt = dict(id=identity, state="completed", audio_samples=4800)
        review = queue.count_audio(receipt)
        assert review[0] == row["text"] and len(review[1]) == 1
        good = outcome == "retry" and attempt == 1
        client._count_listener = SimpleNamespace(readback=lambda _: ("六七八九十" if good else "六七八十", []))
        accurate = client._verify_count(*review)
        assert accurate is good
        if outcome == "cancelled":
            queue.cancel()
        result = queue.event(receipt, accurate=None if outcome == "missing" else accurate)
        if good:
            np.testing.assert_array_equal(np.concatenate(result.pcm), np.concatenate([waveform(1), waveform(3)]))
            assert not guard.is_set() and queue.stats()["count_retries"] == 1
            break
        assert result is None
        if outcome in {"missing", "cancelled"}:
            break
    assert not queue.pending and not queue.active
    assert guard.is_set() == (outcome != "retry")


@pytest.mark.parametrize("caption,literal", [
    ("搜到的相似款是Xbox Wireless Controller。", "搜到的相似款是微软 Xbox 无线手柄。"),
    ("搜到的相似款是iPhone 18 Pro。", "搜到的相似款是iPhone 18 Pro。"),
    ("打开应用并拨号", None),
])
def test_visual_evidence_speaking_keeps_original_display(caption, literal):
    """完整证据才可派发。字幕保留原文，发往后端的内容按核验后的型号读法处理。"""
    client, pipe, queue = queue_client()
    guard = pipe.response_guard
    guard.topic = "search"
    guard.protect()
    pipe.advance_phone = pipe.take_resume_offer = pipe.take_resumed_label = pipe.take_label_request = lambda: None
    pipe.take_prepared_reply = lambda: (1, caption, guard)
    client._poll_phone(None)
    request = queue.next_input(True, 40)
    if literal:
        assert request["text"] == literal and client.get_reply_text() == caption
    else:
        assert request is None and not guard.generating and not client.get_reply_text()


def test_installer_distinguishes_unconfigured_and_invalid_paths(monkeypatch, tmp_path):
    """只允许未配置本地后端的云端用户跳过，非空错误目录不能用已有缓存掩盖。"""
    from src.omni import backend_control
    profile = {"demo_dir": "", "engine_dir": "", "model_dir": ""}
    monkeypatch.setattr(backend_control, "load_profile", lambda: profile)
    assert not installer.configured_backend()
    profile.update(dict.fromkeys(profile, str(tmp_path)))
    with pytest.raises(ValueError, match="本地后端"):
        installer.configured_backend()


def test_installer_retries_joined_words_individually(monkeypatch, tmp_path):
    """整组重复连读时转为逐词复核，数字和等于前缀不应混淆。"""
    cache = native.NativeVoice.load(waveform(), tmp_path)
    cache.save("等于", waveform(1))
    events = []

    async def synthesize(_, text):
        """模拟前四次组读没有明显停顿，逐项生成后再检查。"""
        events.append(text)
        return waveform()

    def split_group(model, words, pcm):
        """只有等于加单词的两段通过。"""
        return {word: waveform(i + 5) for i, word in enumerate(words)} if words[0] == "等于" else {}

    monkeypatch.setattr(installer, "synthesize", synthesize)
    monkeypatch.setattr(installer, "split_group", split_group)
    responses = iter(["等于一", "等于二"])
    model = SimpleNamespace(readback=lambda _: (next(responses), []))
    asyncio.run(installer.prepare_group(None, model, cache, ("一", "二")))
    assert len(events) == 6 and set(cache.clips) == {"一", "二", "等于"}
    np.testing.assert_array_equal(cache.clips["等于"], waveform(1))


def test_missing_short_model_refuses_unverified_count_and_explains_repair(monkeypatch):
    """跳过手机模型后，不能把字幕正确当作已经听全，桌面要解释如何补装。"""
    from src.omni import phone_short
    from src.omni.dialogue import voice_notice
    client, pipe, queue = queue_client()
    messages = []
    client.callbacks.on_task_event = lambda state, detail: messages.append(voice_notice(state, detail))
    guard = pipe.response_guard
    text = number_answer("从一数到二十")
    guard.mark_number(text)
    asyncio.run(client._speak_count((1, text, guard), None))
    request = queue.next_input(True, 60)
    identity = request["id"]
    queue.event({"id": identity, "state": "accepted"})
    queue.text_delta(identity, request["text"])
    queue.audio(identity, waveform())
    receipt = dict(id=identity, state="completed", audio_samples=len(waveform()))

    def missing():
        """模拟选择 --skip-phone-models 后没有安装短句复听模型。"""
        raise ValueError("未安装短句模型")

    monkeypatch.setattr(phone_short, "ShortSpeech", missing)
    review = client._verify_count(*queue.count_audio(receipt))
    assert review is None and queue.event(receipt, accurate=review) is None
    assert guard.is_set() and not queue.active and not queue.pending
    assert len(messages) == 1 and "短句" in messages[0] and "--skip-phone-models" in messages[0]
    assert "预制" in voice_notice("reply_audio_failed", {"code": "count_review_failed"})


@pytest.mark.parametrize("reference,explicit", [
    ("voices/local.wav", None), ("/tmp/local.wav", None), ("voices/one.wav", "voices/two.wav"),
])
def test_installer_defaults_to_desktop_reference(monkeypatch, reference, explicit):
    """默认相对路径以项目为基准，绝对路径照用，明确给出的模板高于环境配置。"""
    from src.utils.config import Config
    seen = []

    async def install(path, *, check):
        """只捕获参数，不打开模板、设备或后端。"""
        seen.append((path, check))

    monkeypatch.setenv("OMNI_REF_AUDIO", reference)
    monkeypatch.setattr(installer, "configured_backend", lambda: True)
    monkeypatch.setattr(installer, "install", install)
    arguments = ["prepare_phone_voice.py", "--if-configured"]
    if explicit:
        arguments.extend(["--reference", explicit])
    monkeypatch.setattr(sys, "argv", arguments)
    installer.main()
    expected = Path(explicit) if explicit else installer.ROOT / Path(Config.load().omni_ref_audio)
    assert seen == [(expected, False)]


def test_voice_key_tracks_short_model_and_ignores_unrelated_phone_changes(monkeypatch, tmp_path):
    """复听模型及其散列一旦变化，旧语料失效。图像、浏览器字段与 JSON 排版不影响声音。"""
    patch = tmp_path / "new_computer_download/patches/engine-loopback-native-voice.patch"
    patch.parent.mkdir(parents=True)
    patch.write_bytes(b"patch")
    (tmp_path / "backend.lock.json").write_text("{}", encoding="utf-8")
    phone = tmp_path / "phone.lock.json"
    monkeypatch.setattr(native, "ROOT", tmp_path)
    short = dict(directory="v1", files={"tokens.txt": {"sha256": "aa"}})
    phone.write_text(json.dumps(dict(short_speech=short, image=1)), encoding="utf-8")
    original = native.voice_key(waveform())
    phone.write_text(json.dumps(dict(image=2, short_speech=short), sort_keys=True, indent=2), encoding="utf-8")
    assert native.voice_key(waveform()) == original
    short["files"]["tokens.txt"]["sha256"] = "bb"
    phone.write_text(json.dumps(dict(short_speech=short)), encoding="utf-8")
    assert native.voice_key(waveform()) != original


@pytest.mark.parametrize("case", ["reuse", "replace", "missing", "incompatible", "interrupted"])
def test_repair_checks_exact_join_and_all_retained_digits(monkeypatch, tmp_path, case):
    """续装时复听真正会播放的前缀和数字。前缀改变须重验旧数字，失败时保留旧组合。"""
    cache = native.NativeVoice.load(waveform(), tmp_path)
    if case == "missing":
        cache.save("零", waveform(8))
    else:
        cache.save("等于", waveform(1))
    cache.save("一", waveform(4))
    cache.save("二", waveform(5))
    examined = []

    async def synthesize(_, text):
        """不走服务，返回可分辨的固定新前缀和零。"""
        return waveform()

    def review(_, pcm):
        """从组合后的实际 PCM 判断前缀与数字的来源，拒绝不匹配的拼接。"""
        prefix, number = (round(float(pcm[i]) * 120) - 1 for i in (960, -4561))
        examined.append((prefix, number))
        if prefix == 1 and case != "reuse" or number == 5 and case == "incompatible":
            return "听错"
        return "等于" + {3: "零", 8: "零", 4: "一", 5: "二"}[number]

    save = cache.save

    def interrupted(word, pcm):
        """模拟前缀已提交，零的原子替换却因关机中断。"""
        if word == "零":
            raise OSError("模拟中断")
        save(word, pcm)

    monkeypatch.setattr(installer, "synthesize", synthesize)
    monkeypatch.setattr(installer, "split_group", lambda *_: {"等于": waveform(2), "零": waveform(3)})
    monkeypatch.setattr(installer, "readback", review)
    if case == "interrupted":
        monkeypatch.setattr(cache, "save", interrupted)
    job = installer.prepare_group(None, None, cache, ("等于", "零"))
    if case in ("incompatible", "interrupted"):
        with pytest.raises(OSError if case == "interrupted" else ValueError):
            asyncio.run(job)
    else:
        asyncio.run(job)
    actual = native.NativeVoice.load(waveform(), tmp_path)
    kept = case in ("reuse", "incompatible")
    np.testing.assert_array_equal(actual.clips["等于"], waveform(1 if kept else 2))
    if not kept:
        assert {(2, 4), (2, 5)}.issubset(examined)
    if case in ("incompatible", "interrupted"):
        assert "零" not in actual.clips
    else:
        assert (1 if kept else 2, 8 if case == "missing" else 3) in examined
        assert review(None, actual.lookup("0加0等于0。")) == "等于零"


@pytest.mark.parametrize("case", ["no_cache", "ssl", "camp", "tokens", "wrong_hash", "wrong_gguf", "ok"])
def test_configured_backend_checks_build_and_voice_frontend(monkeypatch, tmp_path, case):
    """所有路径都填好也须核对 CMake、GGUF 和音色前端的锁定文件，不探测任何端口。"""
    from src.omni import backend_control, voice_conditioning
    project = tmp_path / "repo"
    project.mkdir()
    demo, engine, models = (tmp_path / part for part in ("demo", "engine", "models"))
    voice = models / "voice-frontend"
    profile = dict(demo_dir=str(demo), engine_dir=str(engine), model_dir=str(models))
    monkeypatch.setattr(backend_control, "load_profile", lambda: profile)
    monkeypatch.setattr(installer, "ROOT", project)
    monkeypatch.setattr(voice_conditioning, "ROOT", project)
    for path in (demo / "worker.py", demo / "gateway.py", engine / "build/bin/llama-omni-server"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    if case != "no_cache":
        flag = "ON" if case == "ssl" else "OFF"
        (engine / "build/CMakeCache.txt").write_text(f"LLAMA_OPENSSL:BOOL={flag}\n", encoding="utf-8")
    voice.mkdir(parents=True)
    (models / "model.gguf").write_bytes(b"stub" if case == "wrong_gguf" else b"GGUF")
    files = {"campplus.onnx": hashlib.sha256(b"camp").hexdigest(),
             "speech_tokenizer_v2_25hz.onnx": hashlib.sha256(b"tokens").hexdigest()}
    if case != "camp":
        (voice / "campplus.onnx").write_bytes(b"camp" if case != "wrong_hash" else b"other")
    if case != "tokens":
        (voice / "speech_tokenizer_v2_25hz.onnx").write_bytes(b"tokens")
    lock = {"model": {"files": {"model.gguf": ""}},
            "voice_frontend": {"relative_dir": voice.name, "files": files}}
    (project / "backend.lock.json").write_text(json.dumps(lock), encoding="utf-8")
    if case != "ok":
        with pytest.raises(ValueError):
            installer.configured_backend()
    else:
        assert installer.configured_backend()


def test_cache_check_does_not_claim_live_service(monkeypatch, voice, capsys):
    """命中已有缓存只检查本地文件，不探测服务或声称已验证运行中的后端。"""
    monkeypatch.setattr(installer.protocol, "load_reference", lambda _: waveform())
    monkeypatch.setattr(native.NativeVoice, "load", lambda _: voice)
    monkeypatch.setattr(installer, "local_backend", lambda: pytest.fail("不能打开本地服务"))
    asyncio.run(installer.install(Path("unused")))
    report = capsys.readouterr().out
    assert "缓存" in report and "参考音" in report and "锁定" in report and "后端" not in report


@pytest.mark.parametrize("word,budget", [("九", 6), ("等于", 4), (CUE, 3)])
@pytest.mark.parametrize("recover", [False, True])
def test_installer_retries_only_missing_once(monkeypatch, tmp_path, voice, word, budget, recover):
    """模拟 109 项通过的断点。复试能补九、前缀或一句提示，持续有错也只尝试两轮。"""
    voice.folder = tmp_path / "voice"
    del voice.clips[word]
    retained = voice.clips.copy()
    calls = []

    async def synthesize(_, text):
        """首轮整组和逐字核验都失败，次轮按测试情形恢复一次。"""
        calls.append(text)
        assert word in text
        return waveform(9) if recover and len(calls) > budget else None

    def split(_, words, pcm):
        """整组通过时返回与旧片段可区分的波形，未缺失的项不应被替换。"""
        return {w: waveform(9) for w in words} if pcm is not None else {}

    def review(_, pcm):
        """允许目标词和每个保留数字组成的正确短句。"""
        if word == CUE:
            return CUE.translate(str.maketrans("", "", "，。？、"))
        value = round(float(pcm[-4561]) * 120) - 1
        return "等于" + native.NUMBERS[value]

    monkeypatch.setattr(installer, "synthesize", synthesize)
    monkeypatch.setattr(installer, "split_group", split)
    monkeypatch.setattr(installer, "readback", review)
    job = installer.prepare(None, None, voice)
    if not recover and word == "等于":
        with pytest.raises(installer.PrefixReviewError):
            asyncio.run(job)
    else:
        asyncio.run(job)
    assert len(calls) == budget + (1 if recover else budget)
    assert voice.ready == recover
    assert all(voice.clips[w] is pcm for w, pcm in retained.items())


def test_installer_retry_shares_existing_deadline(monkeypatch, voice):
    """自动补试不能重置总计时，也不能吞掉超时异常后继续占用服务。"""
    from src.omni import phone_short
    del voice.clips["九"]
    deadlines, rounds = [], []
    timeout = asyncio.timeout

    def immediate_timeout(seconds):
        """用真实的 asyncio 取消逻辑在下一次让出事件循环时触发超时。"""
        deadlines.append(seconds)
        return timeout(0)

    async def stalled(*args):
        """首轮留下缺项，模拟补试时服务无响应。"""
        rounds.append(True)
        if len(rounds) == 2:
            await asyncio.Future()

    monkeypatch.setattr(installer.protocol, "load_reference", lambda _: waveform())
    monkeypatch.setattr(native.NativeVoice, "load", lambda _: voice)
    monkeypatch.setattr(phone_short, "ShortSpeech", object)
    monkeypatch.setattr(installer, "local_backend", nullcontext)
    monkeypatch.setattr(installer, "native_session", nullcontext)
    monkeypatch.setattr(installer, "prepare_missing", stalled)
    monkeypatch.setattr(asyncio, "timeout", immediate_timeout)
    with pytest.raises(TimeoutError):
        asyncio.run(installer.install(Path("unused")))
    assert deadlines == [240] and len(rounds) == 2
