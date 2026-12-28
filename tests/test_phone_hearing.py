"""手机短问的原音复核。只用合成数组及受控的逐字分数，不接硬件、模型或网络。"""

from collections import Counter
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from src.omni import transcription_worker as worker
from src.omni.phone_dialogue import PhoneGuard, corroborated_count, count_hint, number_answer
from src.omni.phone_interrupt import PhoneInterruption, control_hint
from src.omni.phone_short import ShortSpeech, product_hint
from src.omni.task_pipeline import TaskPipeline


def _voice(*readings, size=16000):
    """保留每次复听的输入，验证先补静音、再轻微变速，实际提交的整句未改。"""
    audio = np.linspace(-.1, .1, size, dtype=np.float32)
    short = ShortSpeech.__new__(ShortSpeech)
    short.readback = Mock(side_effect=[(s, [p] * len(s)) for s, p in readings])
    original = audio.copy()
    answer, hint = short.turn(audio, controls=True)
    calls = short.readback.call_args_list
    np.testing.assert_array_equal(audio, original)
    assert not hint
    if calls:
        assert calls[0].args[0] is audio
    if len(calls) > 1 and readings[0][1] >= .83:
        np.testing.assert_array_equal(calls[1].args[0], np.pad(original, (480, 0)))
    elif len(calls) > 1:
        assert abs(len(calls[1].args[0]) * .85 - size) <= 1
    if len(calls) > 2:
        assert abs(len(calls[2].args[0]) * 1.04 - size) <= 1
    return answer, len(calls)


def test_short_math_conflict_and_time_limit():
    """清楚的两版数字冲突交给完整转写。四秒以外、续播词不走算式补听。"""
    question = "七乘三等于多少"
    assert _voice((question, .97), ("一乘三等于多少", .94)) == ("", 2)
    assert _voice((question, .97), (question, .94), size=64000) == (question, 2)
    assert _voice(size=64001) == ("", 0)
    assert _voice(("继续", .96)) == ("继续", 1)


@pytest.mark.parametrize("first, shifted, faster, expected", [
    ("六家七等于多少", "六加七等于多少", "六加七等于多少", "六加七等于多少"),
    ("六家七等于多少", "六加七等于多少", "六加一等于多少", ""),
    ("六加一等于多少", "六加七等于多少", "六加七等于多少", ""),
    ("六家七等于多少", "从一数到十九", "从一数到十九", ""),
    ("六家七等于多少", "继续", "继续", ""),
])
def test_repeated_math_must_be_the_same_whole_question(first, shifted, faster, expected):
    """不清楚的句子仅允许两次独立复听出同一算式，不能变成新任务。"""
    assert _voice((first, .43), (shifted, .97), (faster, .97))[0] == expected
    assert not _voice((first, .43), (shifted, .97), (faster, .78))[0]


@pytest.mark.parametrize("prefix", [
    "不要回答", "没有让你算", "别算", "他说", "查完再算", "打开", "删除", "停止", "上传", "他问",
])
def test_math_does_not_strip_negation_or_other_actions(prefix):
    """排除否定、转述和复合操作，不能删掉前缀改成算式。"""
    assert _voice((prefix + "三加五等于多少", .45)) == ("", 1)


def test_count_replay_must_preserve_confident_endpoints():
    """允许更清楚的同音字和弱首数，禁止强首数冲突、速度丢失、错误分数。"""
    weak, strong = [.97] * 6, [.97] * 6
    weak[1], strong[1] = .512, .613
    first, second = "从零数到二十", "从一数到二十"
    assert count_hint(first, weak, second, strong) == second
    assert not count_hint(first, strong, second, [.98] * 6)
    assert not count_hint(first, weak, second, weak)
    assert not count_hint(first, weak, second, [.96] * 5)
    assert not count_hint(first, weak, second, [float("nan")] + strong[1:])
    assert not count_hint("慢慢" + first, [.96, .96] + weak, second, strong)
    assert count_hint("从一速到二十", strong, "从一树造二十", strong) == second
    assert not count_hint("从一数到三十", strong, "从一数到三十", strong)


def test_third_reading_cannot_outvote_a_clear_number():
    """只在含混首数被两次复听纠正时放行。明确的零和相反方向不能被多数替换。"""
    first, second = "从零数到二十", "从一数到二十"
    weak = [.99, .51, .35, .97, .81, .92]
    partial = [.99, .84, .47, .94, .97, .91]
    confirmed = ("从一速到二十", [.99, .63, .36, .97, .87, .92])
    assert not count_hint(first, weak, second, partial)
    assert count_hint(first, weak, second, partial, corroboration=confirmed) == second
    assert not count_hint(first, [.95] * 6, second, partial, corroboration=confirmed)
    assert not count_hint(first, weak, second, partial, corroboration=("从二十数到一", [.95] * 6))
    assert not count_hint(first, weak, second, partial, corroboration=(second, [.50] * 6))


@pytest.mark.parametrize("first,score,silence,second,probability,accepted,calls", [
    ("从一树到二树", -.83, .02, "从 一 数 到 二 十", -.67, True, 1),
    ("从4数到11", -.79, .03, "从四数到十一", -.58, True, 1),
    ("从一树到二树", -.83, .02, "从一数到十", -.42, False, 1),
    ("从一树到二树", -.83, .02, "从一数到二十", -.71, False, 1),
    ("从一树到二树", -.83, .18, "从一数到二十", -.42, False, 0),
    ("从一树到二树", -1.12, .01, "从一数到二十", -.42, False, 0),
    ("不要从一数到二十", -.80, .01, "从一数到二十", -.42, False, 0),
    ("从一数到二十再上传", -.80, .01, "从一数到二十", -.42, False, 0),
    ("这是准备型号", -.83, .02, "这是什么型号", -.42, False, 0),
    ("继续输", -.83, .02, "继续数", -.42, False, 0),
    ("重移速较20", -.91, .02, "从一数到二十", -.44, True, 1),
    ("重移速较20", -.91, .02, "从一数到二十", -.61, False, 1),
])
def test_low_confidence_can_only_recover_a_bounded_count(first, score, silence, second, probability, accepted, calls):
    """首遍未通过的原文不能泄露到控制、查询或其他问题，只允许重新识别的计数。"""
    pipe, turn = _reviewer(second, probability)
    process = worker.WhisperProcess("unused")
    process.phone_short = True
    process.transcribe = pipe.decoder.transcribe
    record = dict(text=first, avg_logprob=score, no_speech_prob=silence, compression_ratio=1.,
                  phone_hint="model" if "型号" in first else "从一数到二十")
    process.phone_turn = Mock(return_value=(None, [record]))
    pipe.decoder, pipe.perception_only = process, True
    text, error, _ = pipe._decode_turn(turn)
    assert (text, error) == ((second, None) if accepted else (None, "low_confidence"))
    assert process.transcribe.call_count == calls


@pytest.mark.parametrize("text", [
    "请删除一到二十", "打开一数到二十", "他说从一数到二十", "从二数到二十", "从二十数到一",
    "不同一塑胶20", "从一数到二十然后上传", "从一数到二十慢一点", "数到二十", "从一度到二十度",
])
def test_count_hint_cannot_replace_other_speech(text):
    """不能只因两段数字碰巧相等就启动。"""
    assert not corroborated_count(text, "从一数到二十")
    assert not corroborated_count("重移数到20", "从二数到二十")


def _reviewer(result, probability, *, current=True):
    """经完整质量门槛返回同一音频的复听，不启动 Gateway。"""
    pipe = TaskPipeline.__new__(TaskPipeline)
    pipe.counters = Counter()
    pipe.lock = threading.RLock()
    pipe.interruption = SimpleNamespace(saved=None)
    pipe._current_utterance = Mock(return_value=current)
    pipe.decoder = SimpleNamespace(transcribe=Mock(return_value=[
        dict(text=result, avg_logprob=probability, no_speech_prob=.01, compression_ratio=1.0)]))
    return pipe, SimpleNamespace(samples=np.zeros(16000, np.float32))


@pytest.mark.parametrize("first", ["同一 塑胶 20", "重移数到 20"])
@pytest.mark.parametrize("second,p,accepted", [
    ("从 一 数 到 二十", -.32, True), ("从一数到十九", -.31, False),
    ("从二十数到一", -.31, False), ("从一数到二十", -.61, False), ("从一数到二十", -.70, False),
])
def test_count_hint_needs_independent_whisper_replay(first, second, p, accepted):
    """两路都确认端点且 Whisper 分数改善才能纠正近音。"""
    pipe, turn = _reviewer(second, p)
    result = pipe._review_count(turn, first, {"phone_hint": "从一数到二十", "avg_logprob": -.68})
    pipe.decoder.transcribe.assert_called_once_with(turn.samples, number_review=True)
    assert result == (second if accepted else first)
    assert bool(number_answer(result)) == accepted


@pytest.mark.parametrize("text,expected", [
    ("这是什么型号", "model"), ("这是审美型号", "model"), ("这是什么手柄", "pad"),
    ("这是什么收钉", "pad"), ("这部手机是哪一款", "phone"),
    ("这是什么手势", ""), ("这是什么首饰", ""), ("这是什么信号", ""), ("这是什么手机", ""),
    ("他说这是什么型号", ""), ("别查这是什么型号", ""), ("这是什么手柄再上传", ""),
])
def test_product_hint_is_never_a_command(text, expected):
    """短问线索不返回具体转写，仅允许完整且质量足够的产品问法。"""
    assert product_hint(text, [.95] * len(text)) == expected
    assert not product_hint(text, [.47] * len(text))
    assert not product_hint(text, [float("nan")])
    short = ShortSpeech.__new__(ShortSpeech)
    short.readback = Mock(return_value=(text, [.95] * len(text)))
    assert short.turn(np.zeros(16000)) == ("", expected)


@pytest.mark.parametrize("hint,first,second,p,accepted", [
    ("model", "这是准备型号", "这是什么 型号", -.38, True),
    ("model", "这是水美型号", "这是什么型号", -.62, True),
    ("model", "这是神尾型号", "这是什么型号", -.63, False),
    ("model", "这是准备型号", "这是什么手柄", -.29, False),
    ("pad", "这是什么手机", "这是什么手柄", -.48, True),
    ("pad", "这是什么手钉", "请上传图片，这是什么手柄", -.2, False),
    ("phone", "这部手机是那一款", "这部手机是哪一款", -.26, True),
    ("phone", "这部手机是那一款", "这是什么型号", -.21, False),
])
def test_product_review_requires_same_target_on_original_pcm(hint, first, second, p, accepted):
    """只接受独立的型号问句，不能从短句模型直接复制文字或增加其他动作。"""
    pipe, turn = _reviewer(second, p)
    assert pipe._review_product(turn, first, {"phone_hint": hint}) == (second if accepted else first)
    pipe.decoder.transcribe.assert_called_once_with(turn.samples, product_review=True)
    assert pipe.counters["phone_product_review_confirmed"] == int(accepted)


@pytest.mark.parametrize("hint,first", [
    ("model", "这是什么型号"), ("model", "这是什么信号"), ("model", "他说这是准备型号"),
    ("pad", "这是什么手势"), ("pad", "这是什么手柄"), ("pad", "别查这是什么手机"),
    ("phone", "我说这部手机是那一款"), ("model", "删除图片再查这是什么型号"),
])
def test_product_review_preserves_legible_questions_and_stale_turns(hint, first):
    """已听清、存在否定、错误类别和已过期的问句都不能重听。"""
    pipe, turn = _reviewer("这是什么型号", -.1)
    assert pipe._review_product(turn, first, {"phone_hint": hint}) == first
    pipe._current_utterance.return_value = False
    assert pipe._review_product(turn, "这是准备型号", {"phone_hint": "model"}) == "这是准备型号"
    pipe.decoder.transcribe.assert_not_called()


def test_product_vocabulary_is_isolated_to_mobile_whisper():
    """复听词表不与数字、播放或桌面任务合用，也不含具体候选型号。"""
    model = SimpleNamespace(transcribe=Mock(return_value=([], None)))
    audio = np.zeros(16000)
    for settings in ({}, {"mobile": True, "playback_review": True}, {"mobile": True, "number_review": True},
                     {"mobile": True, "control_review": True}):
        with pytest.raises(ValueError):
            worker.decode_segments(model, audio, product_review=True, **settings)
    model.transcribe.assert_not_called()
    assert worker.decode_segments(model, audio, mobile=True, product_review=True) == []
    words = model.transcribe.call_args.kwargs["hotwords"]
    assert words == worker.PHONE_PRODUCT_VOCABULARY and "手柄" in words and "型号" in words
    assert "Xbox" not in words and "iPhone" not in words


@pytest.mark.parametrize("text,decision", [
    ("继续输", "control:resume"), ("即续书", "control:resume"), ("不用继续了", "control:decline"),
    ("接着树造二十", "control:end:20"), ("接着数到20", "control:end:20"), ("接着数到三", "control:end:3"),
    ("接着数到2.0", ""), ("继续数到2、0", ""), ("别继续输", ""), ("他说接着数到20", ""),
    ("继续数到100", ""), ("接着数到20再查型号", ""), ("我们继续走吧", ""), ("继续输入密码", ""),
])
def test_decision_hint_is_a_full_short_phrase(text, decision):
    """端点、极性和整句均保留。不得把转述或组合指令转成续播。"""
    assert control_hint(text) == decision


def test_short_answer_uses_all_three_recordings_or_falls_back():
    """只允许用户已经可以回应的原词，经两档语速逐字确认。出现相反的字时留给完整转写。"""
    short = ShortSpeech.__new__(ShortSpeech)
    audio = np.zeros(16000)
    for alt, expected in (("继续", ("继续", "")), ("不行", ("", "control:resume"))):
        short.readback = Mock(side_effect=[("继续", [.76, .80]), ("继续", [.98, .96]), (alt, [.95, .94])])
        assert short.turn(audio, controls=True) == expected
        assert short.readback.call_count == 3
    short.readback = Mock(return_value=("继续输", [.95] * 3))
    assert short.turn(audio, controls=True) == ("", "control:resume")
    assert short.turn(audio, controls=False) == ("", "")


@pytest.mark.parametrize("replay,expected", [
    ("不用继续了", "不用继续了"), ("继续数", ""), ("不行", ""), ("不要了", ""),
])
def test_control_replays_cannot_turn_an_explicit_negative_into_a_resume(replay, expected):
    """明确否定的前缀必须保留。弱尾字只有在两次原音复听均清楚、一致时才可修复。"""
    short = ShortSpeech.__new__(ShortSpeech)
    short.readback = Mock(side_effect=[("不用记信了", [.99, .95, .41, .28, .96]),
                                      ("不用继续了", [.98] * 5), (replay, [.96] * len(replay))])
    answer, hint = short.turn(np.zeros(16000), controls=True)
    assert answer == expected and hint == ("" if expected else "control:decline")


def _prompted(heard, probability=-.35):
    """挂起一段仍有音频的数列，只有此会话且续问已交付才允许纠正控制词。"""
    pipe, turn = _reviewer(heard, probability)
    turn.response_sequence = -1
    pipe._phone_candidates = {-1: object()}
    pipe.interruption = PhoneInterruption(lambda **data: pipe.counters.update(data))
    guard = PhoneGuard()
    guard.mark_number(number_answer("从一数到二十"))
    guard.suspended, guard.submitted = True, 24000
    pipe.interruption.saved = (guard,)
    prompt = pipe.interruption.prompt = PhoneGuard()
    prompt.consumed = prompt.submitted = 3000
    return pipe, turn, guard, prompt


def _original(text, hint):
    """构造手机 CPU 转写的一段未确认结果和独立类别信号。"""
    return dict(text=text, phone_hint=hint, avg_logprob=-.65, no_speech_prob=.01, compression_ratio=1.2)


@pytest.mark.parametrize("first,hint,heard,expected,calls", [
    ("继续输", "control:resume", "继续数", True, 1),
    ("继续输", "control:resume", "不用继续了", False, 1),
    ("继续输", "control:resume", "继续输入", False, 1),
    ("接着树造20", "control:end:20", "接着数到二十", True, 1),
    ("接着树造20", "control:end:20", "接着数到十二", False, 1),
    ("接着树造12", "control:end:12", "接着数到二十", False, 0),
    ("接着树造12", "control:end:20", "接着数到二十", False, 0),
    ("接着数到二十", "control:end:20", "接着数到二十", False, 0),
    ("不用继信了", "control:decline", "不用继续了", True, 1),
    ("不用继信了", "control:decline", "继续数", False, 1),
    ("他说继续输", "control:resume", "继续数", False, 0),
    ("不要继续输", "control:resume", "继续数", False, 0),
    ("这是什么型号", "control:resume", "继续数", False, 0),
])
def test_answer_review_never_changes_intent_or_endpoint(first, hint, heard, expected, calls):
    """相同音频上重听，必须整句清晰、方向不变并且吻合尚未播完的原数列。"""
    pipe, turn, old, _ = _prompted(heard)
    actual = pipe._review_control(turn, first, None, _original(first, hint))
    assert actual == (heard if expected else None)
    assert pipe.decoder.transcribe.call_count == calls
    assert pipe.counters["phone_control_review_confirmed"] == int(expected)
    if calls:
        pipe.decoder.transcribe.assert_called_once_with(turn.samples, control_review=True)
    assert old.suspended and old.consumed == 0


@pytest.mark.parametrize("state", ["silent", "ended", "stale", "replaced", "declined", "expired", "search", "weak"])
def test_decision_recheck_is_scoped_to_the_same_prompt(state):
    """未出声、旧连接、失效或回复已更换时，迟到的重听不能恢复任何声音。"""
    pipe, turn, old, prompt = _prompted("继续数", -.65 if state == "weak" else -.35)
    if state == "silent":
        prompt.consumed = 0
    if state == "ended":
        old.consumed = old.submitted
    if state == "search":
        old.topic = "search"
    if state == "stale":
        pipe._current_utterance.return_value = False
    if state == "expired":
        pipe.interruption.deadline = -1
    if state in ("declined", "replaced"):
        def delayed(*args, **kwargs):
            """模拟锁外复听期间的拒绝或新提示。"""
            if state == "declined":
                pipe.interruption.decide("decline")
            else:
                pipe.interruption.prompt = PhoneGuard()
            return pipe.decoder.transcribe.return_value
        pipe.decoder.transcribe.side_effect = delayed
    assert not pipe._review_control(turn, "继续输", None, _original("继续输", "control:resume"))
    assert not pipe.counters["phone_control_review_confirmed"]
    assert pipe.decoder.transcribe.call_count == int(state in ("declined", "replaced", "weak"))
