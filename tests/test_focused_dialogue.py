"""短答、识别噪声、插话及完整 PCM 交付回归。所有媒体均为合成样本。"""
import asyncio
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from src.omni.dialogue import focused_question, greeting_answer, short_caption, visual_question_key, voice_event
from src.omni.gateway_client import GatewayCallbacks, GatewayClient
from src.omni.media import LiveDevices
from src.omni.realtime_protocol import load_audio, load_reference
from src.omni.response_gate import ResponseGate
from src.omni.task_pipeline import TaskPipeline, Utterance, VadSegmenter, route_task, transcription_quality
from src.omni.task_speech import TaskSpeechQueue
from src.omni.visual_reply import VisualReply


def segment(text, score=-.2):
    """构造一段通过或未通过声学门槛的文字。"""
    return [dict(text=text, avg_logprob=score, no_speech_prob=.01, compression_ratio=1)]


@pytest.mark.parametrize("question, expected", [
    ("这是什么？", ("object", "")), ("这个是什么东西", ("object", "")),
    ("這是一個什麼東西？", ("object", "")), ("这是个啥？", ("object", "")),
    ("这是一个什么东西，打开文件", None), ("这是个什么任务", None),
    ("究竟是什么", None), ("叫的是什么", None),
    ("这是什么呀", ("object", "")), ("这个是什么牌子的啊", ("brand", "")),
    ("這是什麼鼠標？", ("object", "鼠标")), ("这是什么牌子的鞋", ("brand", "鞋")),
    ("你看到了什么牌子的咖啡豆？", ("brand", "咖啡豆")),
    ("这只鼠标是什么牌子的", ("brand", "鼠标")), ("这是什么品牌", ("brand", "")),
    ("你看到什么", None), ("这是什么，打开文件", None), ("这是什么牌子，帮我搜索", None),
    ("这是什么意思", None), ("这是什么型号的电脑然后查一下电量", None),
])
def test_complete_visual_intent(question, expected):
    """物品、牌子、全景、附加动作分开，只发送短目标名。"""
    assert focused_question(question) == expected
    if expected:
        assert route_task(question) is None


@pytest.mark.parametrize("text", [
    "你看到的是什么，顺便查一下电量", "你看到的是什么文件", "究竟是什么", "叫的是什么",
    "请描述一下你看见的是什么然后打开它", "这是一个什么东西，帮我删除",
])
def test_short_visual_phrases_cannot_rewrite_unrelated_speech(text):
    """不能从错听的句子推断物品，也不能截取复合指令中的疑问部分。"""
    assert visual_question_key(text) is None


@pytest.mark.parametrize("raw,kind,subject,expected", [
    ("一包luckin coffee咖啡豆。背景有窗户。", "brand", "咖啡豆", "瑞幸咖啡。"),
    ("这是一只白色的鼠标，后面是一台电视。", "brand", "鼠标", "看不清品牌。"),
    ("上面有字母G。", "brand", "鼠标", "看不清品牌。"),
    ("牌子是 Aster。画面里还有一本书。", "brand", "书", "Aster。"),
    ("中这是一只白色的鼠标。镜头移动了。", "object", "鼠标", "这是一只白色的鼠标。"),
    ("这是蓝色的茶杯，旁边有书。", "object", "", "这是蓝色的茶杯。"),
    ("桌上有书，窗边有花。", "scene", "", "桌上有书，窗边有花。"),
])
def test_question_limits_entire_spoken_answer(raw, kind, subject, expected):
    """依据实际文字裁掉无关旁白，不凭单个图案猜品牌。"""
    assert short_caption(raw, kind, subject) == expected


@pytest.mark.parametrize("text", ["订阅 订阅 订阅 订阅", "訂閱，訂閱。", "感谢观看", "字幕字幕字幕字幕"])
def test_confident_noise_never_becomes_a_turn(text):
    """高置信度片尾幻听也无法写入原话或派发任务。"""
    assert transcription_quality(segment(text)) == (None, "noise_transcription")
    for real in ("帮我订阅新闻", "关注", "停停停停", "停一下，" * 4, "谢谢"):
        assert transcription_quality(segment(real)) == (real, None)


def test_mobile_noise_floor_keeps_first_syllable():
    """模拟误判成语音的持续底噪，近讲开始后仍保留全部前导帧。"""
    started = []
    vad = VadSegmenter(SimpleNamespace(is_speech=lambda *_: True), mobile=True,
                       on_start=lambda: started.append(1))
    assert not vad.feed(np.full(480 * 50, .007)) and not started
    vad.feed(np.full(480 * 12, .05))
    samples = vad.feed(np.zeros(480 * 20))[0][0]
    assert started == [1] and len(samples) == (10 + 12 + 20) * 480


@pytest.mark.parametrize("text,overlap,kind", [
    ("你在吗", False, "greeting"), ("你在吗", True, None), ("订阅 订阅 订阅", False, None),
    ("这是什么牌子的茶杯", True, "brand"), ("查一下电池", True, None),
])
def test_phone_routes_without_tools_or_spurious_rejections(text, overlap, kind):
    """运行真正的解码分支，问候只接话，视觉插话绑定原帧，播放回采保持安静。"""
    events, transcripts = [], []
    callback = GatewayCallbacks()
    callback.on_user_transcript = transcripts.append
    callback.on_task_event = lambda *args: events.append(args)
    decoder = SimpleNamespace(transcribe=lambda pcm: segment(text))
    pipe = TaskPipeline(callback, decoder_factory=lambda path: decoder)
    pipe.perception_only = True
    pipe.begin_session()
    gate = ResponseGate(pipe, callback)
    assert not gate.offer("text", "环境旁白")
    seq = pipe._response_started()
    pipe.turn_jpeg = b"first"
    assert not gate.offer("text", "模型抢答")
    pipe.utterances.put(Utterance("test:1", pipe.generation, time.monotonic(), np.ones(8000), overlap, seq))
    thread = threading.Thread(target=pipe._decode_loop)
    thread.start()
    try:
        deadline = time.monotonic() + 2
        while pipe.response_state()[1] == "pending" and time.monotonic() < deadline:
            time.sleep(.01)
        assert pipe.response_state()[1] != "pending"
        assert transcripts == ([text] if kind else [])
        assert not events and pipe.tasks.empty()
        if kind == "greeting":
            assert pipe.take_greeting()[:2] == (seq, greeting_answer(text))
            assert not pipe.take_greeting() and gate.poll() == []
            assert greeting_answer("你在吗，查一下时间") is None
        elif kind:
            visual = VisualReply(pipe)
            assert pipe.stats()["phone_visual_questions"] == 1
            assert gate.poll(suppress=visual.suppress_ordinary()) == []
            pipe.user_quiet = lambda: True
            query = asyncio.run(visual.next_input(b"late", gate, False, 90))
            assert query["kind"] == kind and query["subject"] == "茶杯"
            assert visual.request_jpeg == b"first"
            visual.caption(dict(id=query["id"], state="empty"))
            assert visual.suppress_ordinary()
            pipe._response_started()
            assert pipe.stats()["phone_visual_superseded_no_caption"] == 1
        else:
            assert gate.poll() == [] and not pipe.take_greeting()
    finally:
        pipe.stopped.set()
        thread.join(2)


@pytest.mark.parametrize("state, next_kind", [("rejected", "object"), ("caption", "brand")])
def test_uninformative_object_retries_on_identical_frame_once(state, next_kind):
    """第一次只重复用户说过的品类时重读品牌，镜头移开也不能换帧或多答。"""
    pipe = TaskPipeline(GatewayCallbacks())
    pipe.begin_session()
    seq = pipe._response_started()
    pipe.user_quiet = lambda: True
    pipe.visual_intent = (seq, "object", False)
    pipe.visual_subject, pipe.turn_jpeg = "鼠标", b"opening"
    pipe.response_policy = "allow"
    gate = SimpleNamespace(sequence=seq, blocked=False)
    now = [0.]
    visual = VisualReply(pipe, clock=lambda: now[0])
    first = asyncio.run(visual.next_input(b"current", gate, False, 90))
    assert first["kind"] == "object" and visual.request_jpeg == b"opening"
    assert not visual.caption(dict(id=first["id"], state=state, text="这是一只鼠标。"))
    now[0] += 1.1
    second = asyncio.run(visual.next_input(b"other", gate, False, 89))
    assert second["kind"] == next_kind and second["subject"] == "鼠标"
    assert visual.request_jpeg == b"opening"
    assert visual.caption(dict(id=second["id"], state="caption", text="罗技鼠标。")) == (
        "罗技。" if next_kind == "brand" else "罗技鼠标。")
    now[0] += 6
    assert not asyncio.run(visual.next_input(b"other", gate, False, 83))


def test_suppressed_narration_does_not_prevent_missing_reply_notice():
    """专用请求没返回时提示一次，绝不把已有的无关旁白当作已经回答。"""
    events = []
    now = [0.]
    callback = GatewayCallbacks()
    callback.on_task_event = lambda state, detail: events.append(state)
    pipe = TaskPipeline(callback)
    pipe.begin_session()
    seq = pipe._response_started()
    gate = ResponseGate(pipe, callback, clock=lambda: now[0])
    assert not gate.offer("text", "旁白")
    pipe.response_policy, pipe.confirmed_ordinary_sequence = "allow", seq
    assert not gate.poll(suppress=True)
    now[0] += 12
    assert not gate.poll(suppress=True) and not gate.poll(suppress=True)
    assert events == ["conversation_waiting"]


def test_acoustic_recheck_preserves_object_and_intent():
    """低置信度品牌问句必须连续两次复核同一物品，不能改目标。"""
    question = "这是什么牌子的鼠标"
    other = "这是什么牌子的键盘"
    pipe = TaskPipeline(GatewayCallbacks())
    pipe.begin_session()
    seq = pipe._response_started()
    utterance = Utterance("test:1", pipe.generation, time.monotonic(), np.ones(12000), False, seq)
    for second in (question, other):
        answers = iter((question, second))
        pipe.decoder = SimpleNamespace(transcribe=lambda pcm: segment(next(answers)))
        recovered = pipe._retry_visual_question(utterance, segment(question, -.9), "low_confidence")
        assert recovered == (question if second == question else None)


@pytest.mark.parametrize("cancel,bad_count", [(False, False), (True, False), (False, True)])
def test_short_reply_delivered_once_after_final_pcm_check(cancel, bad_count):
    """两块间隔两秒，收齐前不响，收齐后连续，无效计数或插话时一律静音。"""
    callbacks = GatewayCallbacks()
    pipe = TaskPipeline(callbacks)
    pipe.begin_session()
    pipe.user_quiet = lambda: True
    now = [5.]
    q = TaskSpeechQueue(pipe, callbacks, clock=lambda: now[0])
    guard = pipe.response_guard
    assert q.offer_reply("visual:1", "茶杯。", guard)
    assert q.next_input(True, 90)["text"] == "茶杯。"
    q.text_delta("visual:1", "茶杯。")
    pcm = [np.full(9600, value, dtype="<f4") for value in (.1, .2)]
    assert q.audio("visual:1", pcm[0]) is None
    now[0] += 2
    assert q.audio("visual:1", pcm[1]) is None
    if cancel:
        pipe._response_started()
    job = q.event(dict(id="visual:1", state="completed", audio_samples=19200 + bad_count))
    if cancel or bad_count:
        assert not job
        return
    device = LiveDevices(None, None, 0, clock=lambda: now[0])
    GatewayClient()._deliver_output("audio", np.concatenate(job.pcm), device, guard, complete=True)
    assert not device.playing_at(now[0], .02)
    out = np.empty((19200, 1), dtype="<f4")
    device.speaker_callback(out, len(out), None, None)
    assert device.playing_at(now[0] + .1, .02)
    np.testing.assert_array_equal(out[:, 0], np.concatenate(pcm))
    assert not device.playback_resume_gap_events and not device.playback_prebuffer_waits
    assert q.event(dict(id="visual:1", state="completed", audio_samples=19200)) is None


def test_reference_silence_only_changes_conditioning_copy(tmp_path):
    """仅参考模板处理长空白，原文件、语速、音量和有效音节不改变。"""
    path = tmp_path / "tone.wav"
    raw = np.concatenate([np.zeros(16000), np.full(16000, .2), np.zeros(16000),
                          np.full(16000, -.2), np.zeros(16000)]).astype("<f4")
    sf.write(path, raw, 16000, subtype="FLOAT")
    clean = load_reference(path)
    np.testing.assert_array_equal(load_audio(path), raw)
    np.testing.assert_array_equal(clean[clean != 0], raw[raw != 0])
    assert len(clean) < len(raw)
    assert voice_event("rejected", {"code": "playback_overlap"})
    assert not voice_event("running", {})
