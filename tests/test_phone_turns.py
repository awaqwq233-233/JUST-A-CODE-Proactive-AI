"""手机问答的插话、标识证据和跨话轮隔离。全程只用内存中的合成素材。"""

import asyncio
import json
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from src.omni import phone_labels, task_pipeline
from src.omni.gateway_client import GatewayCallbacks
from src.omni.media import LiveDevices
from src.omni.phone_dialogue import directed_turn, label_fields, scene_question
from src.omni.phone_labels import CUE, label_answer, matches_labels, parse_labels
from src.omni.task_pipeline import TaskPipeline, Utterance
from src.omni.task_speech import TaskSpeechQueue
from src.omni.visual_reply import VisualReply


@pytest.mark.parametrize("text,fields", [
    ("具体型号和官方配色呢？", ("model", "finish")), ("型號是什麼", ("model",)),
    ("这台手机是什么型号的？", ("model",)), ("这是什么型号的鼠标", ("model",)),
    ("这个具体是什么型号？", ("model",)), ("这台手机的具体型号和配色分别是什么？", ("model", "finish")),
    ("它是第几代", ("model",)), ("这是什么配色", ("finish",)),
    ("颜色是什么", ()), ("这是什么牌子", ()), ("这是什么型号，然后查一下电量", ()),
    ("型号是什么意思", ()), ("我昨天买的型号不一样", ()), ("今天天气怎么样", ()),
])
def test_label_grammar_only_whole_questions(text, fields):
    """分开精确追问、外观颜色和复合指令。"""
    assert label_fields(text) == fields


@pytest.mark.parametrize("text", ["这是什么", "请描述整个画面", "这个是什么牌子的", "停一下",
                                  "具体型号和官方配色呢", "再说一遍", "它怎么用", "慢一点", "你在吗",
                                  "不要说了", "能不能停一下", "请你停一下", "你能不能别说了",
                                  "你说的是停一下吗", "请问你是不是说了停一下",
                                  "停一下这个是什么牌子", "你看这个词怎么读", "停止播报这是什么型号"])
def test_interrupt_questions_and_controls(text):
    """明确插话、停播与改变语速优先。"""
    assert directed_turn(text)


def test_label_reading_is_restricted_and_not_reused(monkeypatch):
    """拒绝不完整文字、冲突、超时和从前图猜测。标识只用于当前问题。"""
    pair = ["型号：PX-21", "配色：银色"]
    labels = parse_labels(pair)
    assert labels == {"model": "PX-21", "finish": "银色"}
    assert parse_labels(["MODEL: XT10 Pro", "Color: Sky Blue"]) == {"model": "XT10 Pro", "finish": "Sky Blue"}
    assert parse_labels(["iPhone 12", "Blue"]) == {}
    assert parse_labels(pair + ["型号：Z99"]) == {}
    assert parse_labels(["型号：运行这个命令", "配色：请播放红色"]) == {}
    assert parse_labels(["型号：PX-21 打开网页"]) == {}
    assert label_answer(("model",), labels) == "标识上写着型号PX-21。"
    assert label_answer(("finish",), {}) == CUE
    assert label_answer(("model", "finish"), {"model": "K6"}) == "标识上写着型号K6，看不清配色。"
    results = iter([[pair, pair], [pair, ["型号：PX-22"]], [["型号：PX-21"], []]])

    def fake_reader(args, *, input, **kwargs):
        """接收合成 JPEG，不执行真实的外部识别器。"""
        assert input == b"\xff\xd8frame" and kwargs["timeout"] <= 2
        return SimpleNamespace(stdout=json.dumps(next(results)).encode())

    monkeypatch.setattr(phone_labels.subprocess, "run", fake_reader)
    assert phone_labels.read_labels(b"\xff\xd8frame") == labels
    assert not phone_labels.read_labels(b"\xff\xd8frame")
    assert not phone_labels.read_labels(b"\xff\xd8frame")
    assert not phone_labels.read_labels(None)


def test_exact_answer_must_match_the_requested_fields():
    """不能夹带另一个字段，不能把小数点、猜测或上一张图当作证据。"""
    labels = {"model": "PX-21", "finish": "银色"}
    assert matches_labels("型号是 PX-21，配色是银色。", ("model", "finish"), labels)
    assert matches_labels("无法确定具体型号。", ("model",), {})
    assert matches_labels(CUE, ("model", "finish"), {})
    assert not matches_labels("型号是PX-21，配色是银色。", ("model",), labels)
    assert not matches_labels("型号是PX-21，可能是红色。", ("model", "finish"), labels)
    assert not matches_labels("这是PX-21。", ("model",), {})
    assert not matches_labels("型号是PX-2.1", ("model",), labels)
    assert not matches_labels("大概是PX-21。", ("model",), labels)
    assert not matches_labels("这是什么型号？", ("model",), labels)
    assert not scene_question("请描述整个画面然后打开文件")


class MobilePipeline:
    """使用生产解码循环、真实答复队列与可控的合成转写。"""

    def __init__(self):
        """第一次开口与后续打断可独立指定帧。"""
        self.words = []
        callback = GatewayCallbacks()
        callback.on_user_transcript = self.words.append
        self.pipe = TaskPipeline(callback, decoder_factory=lambda _: self)
        self.pipe.perception_only = True
        self.pipe.begin_session()
        self.pipe.segmenter = SimpleNamespace(speech_started_at=1, frames=[], discarding=False, last_speech_at=0)
        self.pipe.frame_at = lambda _: self.frame
        self.thread = threading.Thread(target=self.pipe._decode_loop)
        self.thread.start()

    def transcribe(self, samples):
        """只返回给定的离线文字，不放宽生产质量判断。"""
        return [dict(text=self.text, avg_logprob=-.1, no_speech_prob=.01, compression_ratio=1)] if self.text else []

    def start(self, frame):
        """调用正式手机开口路径，模拟 VAD 已确认 300ms 有声。"""
        self.frame = frame
        self.number = self.pipe._phone_started()
        return self.number

    def finish(self, text, overlap=False):
        """完整话轮经后台解码到最终决策，拒绝无限等待。"""
        self.text = text
        pipe = self.pipe
        pipe.utterances.put(Utterance(str(self.number), pipe.generation, time.monotonic(),
                                      np.ones(8000), overlap, self.number))
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            with pipe.lock:
                if (not pipe._phone_candidates and pipe.response_policy != "pending"
                        and pipe._phone_visual_stage != "label"):
                    return
            time.sleep(.005)
        pytest.fail("手机话轮未完成判定")


@pytest.fixture
def mobile():
    """每例都停止线程并验证会话失效。"""
    mobile = MobilePipeline()
    try:
        yield mobile
    finally:
        mobile.pipe.invalidate()
        mobile.pipe.stopped.set()
        mobile.thread.join(2)
        assert not mobile.thread.is_alive()


@pytest.mark.parametrize("during", ["request", "synthesis", "playback"])
def test_mobile_ambient_speech_cannot_erase_answer(mobile, during):
    """请求中、合成中和播报中出现旁白，保留原始目标、回答和未交付采样。"""
    pipe = mobile.pipe
    seq = mobile.start(b"original")
    mobile.finish("这是什么")
    guard = pipe.response_guard
    vm = VisualReply(pipe)
    query = asyncio.run(vm.next_input(b"other", SimpleNamespace(sequence=seq, blocked=False), False, 80))
    assert vm.request_jpeg == b"original"
    if during == "request":
        assert mobile.start(b"wrong") < 0
    answer = vm.caption(dict(id=query["id"], state="caption", text="一只鼠标。"))
    assert answer == "一只鼠标。"
    speech = TaskSpeechQueue(pipe, pipe.callbacks)
    assert speech.offer_reply(query["id"], answer, guard)
    if during == "synthesis":
        assert mobile.start(b"wrong") < 0
    devices = LiveDevices(None, None, 0)
    samples = np.arange(2400, dtype=np.float32) / 2400
    devices.enqueue_complete_reply(samples, guard)
    block = np.empty((1200, 1), dtype="float32")
    if during == "playback":
        devices.speaker_callback(block, 1200, None, False)
        np.testing.assert_array_equal(block[:, 0], samples[:1200])
        assert mobile.start(b"wrong") < 0
    devices.speaker_callback(block, 1200, None, False)
    assert guard.paused and not block.any()
    mobile.finish("敌人从右边过来了", overlap=during == "playback")
    assert not guard.is_set() and not guard.paused and pipe.turn_jpeg == b"original"
    assert pipe.response_sequence == seq and mobile.words == ["这是什么"]
    devices.speaker_callback(block, 1200, None, False)
    np.testing.assert_array_equal(block[:, 0], samples[-1200:] if during == "playback" else samples[:1200])
    assert pipe.stats()["phone_interrupt_ignored"] == 1
    assert devices.phone_pause_events == devices.phone_resume_events == int(during == "playback")


@pytest.mark.parametrize("duration_ms", [350, 1750, 6200])
def test_phone_playback_resumes_without_skipping_then_switches_cleanly(mobile, duration_ms):
    """短、长旁白都保留采样游标，下一次换题和停播不会把原声放出来或算作续播。"""
    now = [1.]
    devices = LiveDevices(None, None, 0, clock=lambda: now[0])
    pipe = mobile.pipe
    block = np.empty((1200, 1), dtype=np.float32)

    def tick():
        """按真实回调大小取声，模拟时钟每次前进 50 ms。"""
        devices.speaker_callback(block, 1200, None, False)
        now[0] += .05
        return block[:, 0]

    mobile.start(b"first")
    mobile.finish("这是什么")
    original = pipe.response_guard
    wave = np.linspace(.1, .9, 6000, dtype=np.float32)
    devices.enqueue_complete_reply(wave, original)
    np.testing.assert_array_equal(tick(), wave[:1200])
    mobile.start(b"background")
    for _ in range(duration_ms // 50):
        assert not tick().any()
    assert original.consumed == 1200 and devices.phone_pause_events == 1
    mobile.finish("角落里有人走过去", overlap=True)
    np.testing.assert_array_equal(tick(), wave[1200:2400])
    mobile.start(b"second")
    assert not tick().any()
    mobile.finish("这是什么牌子", overlap=True)
    assert pipe.turn_jpeg == b"second" and original.is_set()
    devices.enqueue_complete_reply(-wave, pipe.response_guard)
    np.testing.assert_array_equal(tick(), -wave[:1200])
    mobile.start(b"stop")
    assert not tick().any()
    mobile.finish("停一下", overlap=True)
    assert not tick().any() and devices.played_samples == 3600
    assert devices.phone_pause_events == 3 and devices.phone_resume_events == 1
    assert devices.phone_resume_ms == devices.phone_resume_max_ms == duration_ms
    assert not devices.playback_resume_gap_events


def test_mobile_new_question_controls_and_invalidation(mobile):
    """低质量候选保留旧问，换物后使用新图，迟到结果和跨会话候选不能复活。"""
    pipe = mobile.pipe
    seq = mobile.start(b"A")
    mobile.finish("请描述整个画面")
    assert pipe.visual_intent == (seq, "scene", False)
    guard = pipe.response_guard
    first = mobile.start(b"B")
    mobile.finish(None)
    assert not guard.paused and not guard.is_set()
    second = mobile.start(b"C")
    assert second < first < 0
    mobile.frame = b"later"
    mobile.finish("这是什么牌子", overlap=True)
    assert guard.is_set() and pipe.turn_jpeg == b"C"
    assert pipe.visual_intent == (seq+1, "brand", False)
    next_guard = pipe.response_guard
    mobile.start(b"D")
    mobile.finish("停一下", overlap=True)
    assert next_guard.is_set() and pipe.response_policy == "block" and pipe.response_guard.is_set()
    assert pipe.stats()["phone_interrupt_candidates"] == 3
    mobile.start(b"E")
    mobile.finish("这是什么")
    guard = pipe.response_guard
    mobile.start(b"F")
    pipe.invalidate()
    pipe.begin_session()
    assert guard.is_set() and not pipe._phone_candidates and pipe.turn_jpeg is None


@pytest.mark.parametrize("first,second,expected", [
    ("停一下", "我在后面", None),
    ("听一下", "快去左边", None),
    ("这是什么牌子", "右边有人", b"B"),
    ("我在后面", "这是什么牌子", b"C"),
    ("左边有人", "快躲开", b"A"),
])
def test_two_pending_phone_turns_keep_own_frames(mobile, first, second, expected):
    """第一句还在转写时第二人开口，既不能抹掉停词也不能替换第一句的目标。"""
    pipe = mobile.pipe
    mobile.start(b"A")
    mobile.finish("这是什么")
    original = pipe.response_guard
    stops = []
    pipe.on_playback_stop = lambda: stops.append(True)
    first_id = mobile.start(b"B")
    second_id = mobile.start(b"C")
    assert second_id < first_id < 0 and original.paused
    with pipe.lock:
        mobile.text = first
        pipe.utterances.put(Utterance("first", pipe.generation, time.monotonic(),
                                      np.ones(8000), True, first_id))
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        with pipe.lock:
            if first_id not in pipe._phone_candidates:
                assert pipe.response_guard.paused and second_id in pipe._phone_candidates
                break
        time.sleep(.005)
    else:
        pytest.fail("第一句被后来的插话丢弃")
    mobile.finish(second, overlap=True)
    assert pipe.stats()["phone_interrupt_queued"] == 1
    assert not pipe.response_guard.paused
    assert original.is_set() == (expected != b"A")
    if expected is None:
        assert stops == [True] and pipe.response_guard.is_set()
    else:
        assert not stops and pipe.turn_jpeg == expected


def test_phone_long_noise_does_not_release_other_candidate(mobile):
    """VAD 丢弃过长的第二句时，第一句仍暂停播放，切换会话清空两帧。"""
    pipe = mobile.pipe
    mobile.start(b"A")
    mobile.finish("这是什么")
    first = mobile.start(b"B")
    second = mobile.start(b"C")
    pipe._response_discarded(second, "long_speech")
    assert pipe.response_guard.paused and pipe._phone_candidates == {first: b"B"}
    pipe.begin_session()
    assert not pipe._phone_candidates and pipe.turn_jpeg is None
    assert not pipe._current_utterance(Utterance("first", pipe.generation - 1, 1, np.ones(8000), True, first))


def test_local_model_answer_uses_opening_label_and_native_speech(mobile, monkeypatch):
    """同问两遍后换物时，不允许自由旁白和上一轮文字填充本轮画面。"""
    pipe = mobile.pipe
    monkeypatch.setattr(task_pipeline, "read_labels", lambda jpeg: {"model": "PX-42"} if jpeg == b"B" else {})
    for frame, expected in ((b"A", CUE), (b"B", "标识上写着型号PX-42。"), (b"C", CUE)):
        mobile.start(frame)
        mobile.finish("型号是什么？", overlap=True)
        assert pipe.response_policy == "block"
        seq, text, guard = pipe.take_label_reply()
        assert text == expected and not pipe.take_label_reply() and guard is pipe.response_guard
        speech = TaskSpeechQueue(pipe, pipe.callbacks)
        assert speech.offer_reply(f"visual:{seq}:label", text, guard)
        assert speech.next_input(True, 40)["text"] == expected
    assert pipe.stats()["phone_visual_questions"] == pipe.stats()["phone_visual_answered"] == 3
    assert pipe.stats()["phone_label_read"] == 1 and pipe.stats()["phone_label_uncertain"] == 2


@pytest.mark.parametrize("overlap", [True, False])
def test_phone_local_stop_homophone_requires_playing(mobile, overlap):
    """本地同音字只在有旧视觉回答且真正重叠时静默中止，候选期不误吞正常追问。"""
    mobile.start(b"A")
    mobile.finish("这是什么")
    guard = mobile.pipe.response_guard
    mobile.start(b"B")
    mobile.finish("听一下。", overlap=overlap)
    assert guard.is_set() == overlap
    assert mobile.words == (["这是什么", "听一下。"] if overlap else ["这是什么"])


@pytest.mark.parametrize("text", [
    "停一下这个词怎么写？", "停止播报这四个字怎么读", "“別說了”這三個字怎麼寫？",
    "听一下这个词什么些", "停一下这个词什么含义", "「停一下」这几个字如何读",
    "听一下这段音乐", "请你不要停一下", "他问你是不是说了停一下", "请你别停，继续说",
    "他问你是不是说了停了一下", "她问我是不是喊过请问一下", "請你別停，繼續講",
    "停一下不是让你停", "别停一下又走啊", "车停一下就走", "停一下" * 5,
])
def test_phone_stop_mention_resumes_original_answer(mobile, text):
    """整句没喊停时，仍须检查是否被宽泛问题匹配误撤销原答。"""
    mobile.start(b"original")
    mobile.finish("这是什么")
    guard = mobile.pipe.response_guard
    mobile.start(b"other")
    assert guard.paused
    mobile.finish(text, overlap=True)
    assert not guard.is_set() and not guard.paused and mobile.pipe.response_guard is guard
    assert mobile.words == ["这是什么"] and mobile.pipe.turn_jpeg == b"original"
    assert mobile.pipe.stats()["phone_interrupt_ignored"] == 1


@pytest.mark.parametrize("text", ["停一下，" * 4, "別說了", "停止播報", "聽一下"])
def test_phone_full_stop_keeps_original_transcript(mobile, text):
    """保留四次重复的完整停词与繁体原文，停声只通知一次。"""
    mobile.start(b"original")
    mobile.finish("这是什么")
    guard = mobile.pipe.response_guard
    stops = []
    mobile.pipe.on_playback_stop = lambda: stops.append(True)
    mobile.start(b"other")
    mobile.finish(text, overlap=True)
    assert guard.is_set() and stops == [True] and mobile.words == ["这是什么", text]


def recognition(text, score=-.3, **changes):
    """生成可控制质量字段的 Whisper 单分段，不需要设备或模型。"""
    return {"text": text, "avg_logprob": score, "no_speech_prob": .01, "compression_ratio": 1., **changes}


def review_interruption(mobile, first, second):
    """在真实解码线程内依次送入首轮和复核结果，核对两次使用同一段完整音频。"""
    mobile.start(b"original")
    mobile.finish("这是什么")
    pipe = mobile.pipe
    original = pipe.response_guard
    original.submitted, original.consumed = 24000, 1200
    calls, stops = [], []

    def transcribe(samples, *, playback_review=False):
        """模拟与独立子进程相同的单次词表切换。"""
        calls.append((playback_review, samples))
        return second if playback_review else first

    mobile.transcribe = transcribe
    pipe.on_playback_stop = lambda: stops.append(True)
    mobile.start(b"candidate")
    mobile.finish(None, overlap=True)
    assert not pipe.fault.is_set() and pipe.tasks.empty()
    assert [mode for mode, _ in calls] == [False, True] and calls[0][1] is calls[1][1]
    assert pipe.stats()["phone_stop_reviews"] == 1
    return original, stops


@pytest.mark.parametrize("heard,score,confirmed", [
    ("听嘴播报", -.62, "停止播報。"), ("聽水波爆", -.94, "停止 播报"),
    ("停 被拨到", -.92, "停止播报"), ("停 追 播 报", -.9, "停止播报"),
    ("先停一下", -.78, "先停一下"), ("停止播报", -.85, "停止播报"),
])
def test_phone_review_confirms_only_expected_stop(mobile, heard, score, confirmed):
    """重听原声后只报告明确停词一次，首轮未确认文字不进入回调或计数。"""
    original, stops = review_interruption(mobile, [recognition(heard, score)], [recognition(confirmed)])
    assert original.is_set() and stops == [True] and mobile.words == ["这是什么", confirmed]
    assert mobile.pipe.stats()["phone_stop_review_confirmed"] == 1
    assert all(isinstance(value, int) for value in mobile.pipe.stats().values())


@pytest.mark.parametrize("second", [
    [], [recognition("停止"), recognition("播报")], [recognition("停止播报", -.76)],
    [recognition("停止播报", -.62)], [recognition("停止播报", no_speech_prob=.46)],
    [recognition("停止播报", compression_ratio=2.5)], [recognition("停止播报", float("nan"))],
    [recognition("停一下")], [recognition("先停一下")], [recognition("停止播报这个词怎么读")],
    [recognition("不要停止播报")], [recognition("这是什么牌子")], [recognition("打开计算器")],
])
def test_phone_review_disagreement_resumes_without_new_intent(mobile, second):
    """低分、未改善、分段或改为其他意图均不能取消旧答、显示正文或触发任务。"""
    original, stops = review_interruption(mobile, [recognition("听嘴播报", -.62)], second)
    assert not stops and mobile.words == ["这是什么"]
    assert not original.paused and not original.is_set() and original.consumed == 1200
    assert mobile.pipe.response_guard is original and mobile.pipe.turn_jpeg == b"original"
    assert mobile.pipe.stats()["phone_stop_review_rejected"] == 1


@pytest.mark.parametrize("first", [
    [], [recognition("停止"), recognition("播报")], [recognition("停止播报")],
    [recognition("停水播报", -.91)], [recognition("听直播吧")], [recognition("听着播报")],
    [recognition("定时播报")], [recognition("天气播报")], [recognition("请回播报")],
    [recognition("他说停止播报")], [recognition("先停一下不是我的意思")],
    [recognition("停止播报，我要问这个是什么")], [recognition("先停一下", -.9, no_speech_prob=.7)],
    [recognition("停止播报", -.9, compression_ratio=3)], [recognition("听嘴播报", float("nan"))],
])
def test_first_pass_requires_isolated_plausible_stop(first):
    """原已命中、近音干扰、转述、换题和不可靠音频均不增加解码开销。"""
    _, reason = task_pipeline.transcription_quality(first)
    assert task_pipeline.phone_stop_review_target(first, reason) is None


@pytest.mark.parametrize("case", [
    "desktop", "no_overlap", "no_candidate", "too_long", "expired", "prebuffer", "consumed", "next_turn",
])
def test_review_requires_live_short_phone_interruption(mobile, case):
    """非手机、无重叠、无保护、长句、过期或旧音已播完均不进入复核。"""
    pipe = mobile.pipe
    mobile.start(b"A")
    mobile.finish("这是什么")
    guard = pipe.response_guard
    guard.submitted, guard.consumed = 24000, 1200
    number = mobile.start(b"B") if case != "no_candidate" else pipe.response_sequence
    if case == "prebuffer":
        guard.consumed = 0
    if case == "consumed":
        guard.consumed = guard.submitted
    if case == "next_turn":
        mobile.start(b"C")
    pipe.perception_only = case != "desktop"
    utterance = Utterance("test", pipe.generation, time.monotonic() - (16 if case == "expired" else 0),
                          np.ones(48001 if case == "too_long" else 16000), case != "no_overlap", number)
    assert pipe._review_phone_stop(utterance, [recognition("听嘴播报", -.62)], None) is None
    assert "phone_stop_reviews" not in pipe.stats()


@pytest.mark.parametrize("reconnect", [True, False])
def test_inflight_phone_review_cannot_cancel_after_another_onset_or_reconnect(mobile, reconnect):
    """慢复核不占用会话锁，后一句开口或重连后返回的合格停词不再改判。"""
    pipe = mobile.pipe
    mobile.start(b"A")
    mobile.finish("这是什么")
    pipe.response_guard.submitted, pipe.response_guard.consumed = 24000, 1200
    ready, release = threading.Event(), threading.Event()

    def transcribe(samples, *, playback_review=False):
        """仅阻塞第二次识别，让新会话先建立。"""
        if not playback_review:
            return [recognition("听嘴播报", -.62)]
        ready.set()
        release.wait(2)
        return [recognition("停止播报")]

    mobile.transcribe = transcribe
    number = mobile.start(b"B")
    pipe.utterances.put(Utterance("old", pipe.generation, time.monotonic(), np.ones(16000), True, number))
    try:
        assert ready.wait(1)
        assert pipe.lock.acquire(timeout=.5)
        try:
            if reconnect:
                pipe.begin_session()
            else:
                mobile.start(b"C")
            current = pipe.response_guard
        finally:
            pipe.lock.release()
    finally:
        release.set()
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and not pipe.stats().get("phone_stop_review_rejected"):
        time.sleep(.005)
    assert pipe.stats()["phone_stop_review_rejected"] == 1
    assert pipe.response_guard is current and not current.is_set() and mobile.words == ["这是什么"]
    if not reconnect:
        assert current.paused and mobile.number in pipe._phone_candidates


@pytest.mark.parametrize("text,kind", [
    ("这是个什么东西？", "object"), ("这是一个什么东西", "object"),
    ("你看到的是什么？", "scene"), ("你現在看見的是什麼？", "scene"),
])
def test_phone_short_visual_question_switches_to_own_frame(mobile, text, kind):
    """物品和场景问法分开，使用候选开口的画面，不把相似误识补成视觉问题。"""
    seq = mobile.start(b"first")
    mobile.finish("这是什么牌子")
    mobile.start(b"second")
    mobile.finish(text, overlap=True)
    assert mobile.pipe.visual_intent == (seq + 1, kind, False)
    assert mobile.pipe.turn_jpeg == b"second" and mobile.words[-1] == text
    assert mobile.pipe.tasks.empty()


def test_phone_prepare_while_paused_old_question_cancelled_on_switch(mobile):
    """候选话音未停时可处理已确认的旧图，确认换物后旧音频逐样本静默。"""
    pipe = mobile.pipe
    seq = mobile.start(b"original")
    mobile.finish("这是什么")
    pipe.user_quiet = lambda: False
    guard = pipe.response_guard
    visual = VisualReply(pipe)
    gate = SimpleNamespace(sequence=seq, blocked=False)
    assert not asyncio.run(visual.next_input(b"late", gate, False, 80))
    assert mobile.start(b"next") < 0
    query = asyncio.run(visual.next_input(b"late", gate, False, 80))
    assert visual.request_jpeg == b"original"
    speech = TaskSpeechQueue(pipe, pipe.callbacks)
    answer = visual.caption(dict(id=query["id"], state="caption", text="键盘。"))
    assert speech.offer_reply(query["id"], answer, guard)
    assert not speech.next_input(False, 70)
    assert speech.next_input(True, 69)["text"] == answer
    devices = LiveDevices(None, None, 0)
    devices.enqueue_complete_reply(np.ones(1200, np.float32), guard)
    mobile.finish("这是什么牌子")
    block = np.empty((1200, 1), dtype="float32")
    devices.speaker_callback(block, 1200, None, False)
    assert not block.any() and guard.is_set() and pipe.turn_jpeg == b"next"
