"""本机回答尾部交接，真实队列与 VAD 切句，不启动识别模型、音频设备或工具。"""

from types import SimpleNamespace
import time
from unittest.mock import Mock

import numpy as np
import pytest

from src.omni.phone_dialogue import number_answer
from src.omni.phone_interrupt import RESUME_CUES
from src.omni.task_pipeline import TaskPipeline, Utterance
from src.omni.voice_activity import VadSegmenter


def signal(frames, *, speech=True):
    """合成给固定检测器的 30 ms 话音或静音块。"""
    return np.full(frames * 480, .08 if speech else 0., np.float32)


def segmenter(mobile=True, token=7):
    """只有 WebRTC 固定为有声。切句、窗口对齐、静音和开口令牌均走生产实现。"""
    detector = SimpleNamespace(is_speech=lambda *args: True)
    return VadSegmenter(detector=detector, mobile=mobile, on_start=lambda: token)


@pytest.mark.parametrize(("overlap", "alone", "confirmed", "mobile", "expect"), [
    (1, 10, True, True, True), (9, 10, True, True, True), (10, 10, True, True, False),
    (10, 11, True, True, True), (30, 12, True, True, False), (5, 9, True, True, False),
    (10, 22, False, True, False), (10, 12, None, True, False),
    (3, 22, True, False, False), (0, 22, True, True, False), (15, 0, True, True, False),
])
def test_tail_requires_enough_independent_voice(overlap, alone, confirmed, mobile, expect):
    """干净语音至少十帧且多于重叠语音，二次人声检测必须来自保护期结束之后。"""
    v = segmenter(mobile)
    windows = []
    end = 5.
    tail = end + .03 * alone

    def confirm(left, right):
        """区分开口时检测到的声音与尾部单独检测的声音。"""
        windows.append((left, right))
        return left < end or confirmed

    if confirmed is not None:
        v.playback_confirm = confirm
    if overlap:
        assert not v.feed(signal(overlap), True, end)
    assert not v.feed(signal(alone), False, tail)
    (pcm, blocked, _), = v.feed(signal(20, speech=False), False, tail + .6)
    assert blocked is bool(overlap) and len(pcm) == (overlap + alone + 20) * 480
    assert v.completed_sequences == [7] and v.completed_tails == [expect]
    if expect:
        assert windows[-1] == pytest.approx((end + .064, tail))


def test_unvoiced_trailing_overlap_and_session_reset():
    """后续播报重新覆盖句尾、旧会话的确认、前一条结果均不能给下一句补证。"""
    v = segmenter()
    v.playback_confirm = lambda *args: True
    v.feed(signal(2), True, 1.)
    v.feed(signal(22), False, 1.66)
    v.feed(signal(1, speech=False), True, 1.69)
    assert v.feed(signal(19, speech=False), False, 2.26)
    assert v.completed_tails == [False]
    v.feed(signal(3), True, 3.)
    v.feed(signal(20), False, 3.6)
    v.reset()
    assert not v.completed_tails
    assert v.feed(np.concatenate([signal(11), signal(20, speech=False)]), False, 5.)
    assert v.completed_tails == [False]
    v.feed(signal(4), True, 5.12)
    pair = np.concatenate([signal(15), signal(20, speech=False), signal(17), signal(20, speech=False)])
    assert len(v.feed(pair, False, 5.12 + len(pair) / 16000)) == 2
    assert v.completed_tails == [True, False] and v.completed_sequences == [7, 7]


def open_turn():
    """开口遇上前句最后一点声音，等 VAD 确认时前句已经交付，没有可供暂停的旧任务。"""
    heard = []
    callbacks = SimpleNamespace(on_user_transcript=heard.append, on_task_event=lambda *args: None)
    pipe = TaskPipeline(callbacks)
    pipe.perception_only = pipe.phone_question_enabled = True
    pipe.begin_session()
    pipe.frame_at = lambda _time: b"synthetic frame"
    pipe.segmenter = segmenter()
    pipe.segmenter.playback_confirm = lambda *args: True
    pipe.segmenter.on_start = pipe._phone_started
    pipe._response_started(candidate_frame=None)
    pipe._activate_phone("从一数到二十")
    old = pipe.take_prepared_reply()[2]
    old.generating = False
    old.submitted, old.consumed = 297240, 296880
    start = time.monotonic()
    pipe.segmenter.feed(signal(6), True, start - 1.35)
    old.consumed = old.submitted
    pipe.segmenter.feed(signal(25), False, start - .6)
    (pcm, blocked, ended), = pipe.segmenter.feed(signal(20, speech=False), False, start)
    assert pipe.segmenter.completed_tails == [True] and blocked
    seq, = pipe.segmenter.completed_sequences
    assert seq > 0 and not pipe._phone_candidates and old.is_set()
    turn = Utterance("test", pipe.generation, ended, pcm, blocked, seq, True)
    return pipe, turn, heard


@pytest.mark.parametrize("question", [
    "从一数到二十", "请帮我从二十倒数到一", "3加5等于多少", "九乘八等于几",
    "为什么水会结冰", "地球为什么会有四季", "帮我想一个名字", "多阅读有什么好处",
])
def test_heard_after_delivery(question):
    """可回答的清晰问句直接占用新的话轮，不派发工具，不重置成续播询问。"""
    pipe, turn, heard = open_turn()
    plan = Mock(side_effect=AssertionError("尾音不能发出工作指令"))
    pipe.phone_work = SimpleNamespace(plan=plan)
    with pipe.lock:
        pipe._decide_phone(turn, question, None)
    assert heard == [question] and not pipe.interruption.saved and not pipe.interruption.prompt
    assert pipe.counters["phone_playback_tail_questions"] == 1 and not plan.called
    assert not pipe.tasks.qsize() and not pipe.take_label_request()
    if answer := number_answer(question):
        _, prepared, guard = pipe.take_prepared_reply()
        assert answer == prepared and not guard.is_set()
    else:
        assert pipe.visual_subject and pipe.visual_intent[1] == "question"


@pytest.mark.parametrize("question", [
    "请把选中的文件做成报告", "打开微信", "帮我查一下明天上海的天气", "帮我查一下电量",
    "请你帮我打开计算器", "帮我在网上查一下北京的天气", "他问我3加5等于多少", "它为我3加5等于多少",
    "他为我三加五等于多少", "继续数", "你还要继续吗", "要不要继续数数呢", "要我接着说下去吗",
    "好", "已生成表格共三条记录", "三加五等于八", "我在想吃什么", *RESUME_CUES.values(),
])
def test_feedback_never_reaches_tools(question):
    """转述、播报回采、近音和系统动作没有干净语音任务权限。"""
    pipe, turn, heard = open_turn()
    plan = Mock(side_effect=AssertionError("尾音不应进入工作台"))
    pipe.phone_work = SimpleNamespace(plan=plan)
    with pipe.lock:
        pipe._decide_phone(turn, question, None)
    assert not heard and not plan.called and not pipe.take_prepared_reply()
    assert not pipe.take_label_request() and not pipe.visual_intent and not pipe.interruption.saved


@pytest.mark.parametrize("case", ["too_old", "no_voice", "low_quality", "no_text"])
def test_suppression_survives_missing_evidence(case):
    """尾部判定不能放行缺少语音证据、转写失败或过时的请求。"""
    pipe, turn, heard = open_turn()
    if case == "too_old":
        turn.ended_at -= 21
    turn.clean_tail = case != "no_voice"
    text = "从一数到二十" if case not in {"low_quality", "no_text"} else None
    with pipe.lock:
        pipe._decide_phone(turn, text, "low_confidence" if case == "low_quality" else "no_speech")
    assert not heard and not pipe.take_prepared_reply() and not pipe.tasks.qsize()
