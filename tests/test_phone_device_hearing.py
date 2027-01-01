"""完整手机录音的单一近音校验。只用构造的转写和波形，不访问设备或服务。"""

from collections import Counter
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from src.omni import transcription_worker as worker
from src.omni.phone_hearing import proposed_reading
from src.omni.phone_plan import plan_turn
from src.omni.task_pipeline import TaskPipeline


def _recheck(first, second, *, overlap=False, allowed=True, mobile=True, quality=-.32, size=76000):
    """模拟固定模型的第二次输出，并核对单句线程只拿原 PCM，未访问设备或给子进程候选正文。"""
    pipeline = TaskPipeline.__new__(TaskPipeline)
    pipeline.perception_only = True
    pipeline.phone_work = object() if allowed else None
    pipeline.counters = Counter()
    audio = np.linspace(-.2, .2, size, dtype=np.float32)
    before = audio.copy()
    sentence = SimpleNamespace(samples=audio, overlap=overlap)
    decoder = pipeline.decoder = worker.WhisperProcess(worker.DEFAULT_MODEL_DIR)
    decoder.mobile = mobile
    segment = dict(text=second, avg_logprob=quality, no_speech_prob=.07, compression_ratio=1.2)
    decoder._decode = Mock(return_value={"segments": [segment]})
    result = pipeline._verify_homophone(sentence, first)
    np.testing.assert_array_equal(audio, before)
    if decoder._decode.called:
        [(args, kwargs)] = decoder._decode.call_args_list
        assert len(args) == 1 and args[0] is audio
        assert [k for k, v in kwargs.items() if v] == ["device_review"]
    assert pipeline.counters["phone_device_review_confirmed"] == int(result != first)
    return result, decoder._decode.called


@pytest.mark.parametrize("first,heard,fields", [
    ("帮我把本积电量和内存占用情况整理成报告", "帮我把本机电量和内存占用情况整理成报告。", ("battery", "memory")),
    ("这台电脑电量和内存站用情况怎么样?", "这台电脑电量和内存占用情况怎么样", ("battery", "memory")),
    ("查一下本鸡开机多久了", "查一下本机开机多久了", ("boot",)),
    ("本积系统是什么版本", "本机系统是什么版本？", ("os_version",)),
    ("本机内存站用超过百分之70吗", "本机 内存占用超过百分之70吗？", ("memory",)),
    ("查询本积的电池电量", "查询本机的电池电量。", ("battery",)),
    ("本机点持现在充满了吗?", "本机 电池 现在充满了吗?", ("battery_full",)),
])
def test_verify_one_device_homophone_on_identical_audio(first, heard, fields):
    """只有原句一个近音字位不同，范围、数字和交付方式由两次完整问题共同决定。"""
    actual, checked = _recheck(first, heard)
    assert checked and actual == heard
    assert plan_turn(actual).scope == fields


@pytest.mark.parametrize("first", [
    "查询本机的电池电量", "查一下掌机电量", "查一下相机电量", "本季度用电量怎么查询",
    "给我找电池同款", "本积电量别查了", "查一下这台手机的内存站用",
    "别查本积电量", "我同事问本积电量剩多少", "我妈问本积电量你帮我查一下",
    "查一下本积电量然后把文件发给他", "查本积电量再查天气", "查一下本积内存站用情况",
    "如何查询本积电量", "查本积系统密码", "我只是念一句查一下本积内存", "你问他本积电量有多少",
    "本积电量是个例子", "查本积电量“要读出来”", "查本积电量……", "查本积电量\n关机",
    "查本积电量然后重启", "本机内存站用超过百分之7 0吗", "这就是本级电量这个词",
    "插一下本机的内存还剩多少", "查一下私人的本积内存", "帮我把本积电量报告存到我的私人文件夹",
])
def test_ordinary_or_other_device_not_rewritten(first):
    """不能猜动词、操作、其他主机、议论、残句和多项修改。"""
    assert not proposed_reading(first, overlap=False)
    assert _recheck(first, "查一下本机电量") == (first, False)


@pytest.mark.parametrize("second", [
    "帮我把本机电量和内存占用情况整理成报告再发出去",
    "帮我把本机电量和硬盘占用情况整理成报告",
    "帮我把本机内存占用情况和电量整理成报告", "本机电量和内存占用情况", "",
    "刚才说的是本机电量和内存占用情况整理成报告", "帮我把本积电量和内存占用情况整理成报告",
    "帮我把本机电量和内存占用情况整理成报告？不对。", "打开浏览器",
])
def test_second_pass_cannot_add_or_reorder_fields(second):
    """同音不等于授权整句纠错。二次确认不能增加新的动作、字段或省略报告权限。"""
    first = "帮我把本积电量和内存占用情况整理成报告"
    assert _recheck(first, second) == (first, True)


@pytest.mark.parametrize("change", [{"overlap": True}, {"allowed": False}, {"mobile": False},
                                     {"size": 4700}, {"size": 144001}, {"quality": -.9}])
def test_recheck_stays_in_its_original_privilege_and_budget(change):
    """重叠语音不凭近音建单，缺少工作授权、输入超时或复听低置信度均不纠正。"""
    first = "帮我把本积电量和内存占用情况整理成报告"
    assert _recheck(first, first.replace("积", "机"), **change) == (first, "quality" in change)


def test_threshold_must_survive_without_rounding_or_joining():
    """即便查的都是内存，不得把阈值或小数点偷换成其他数字。"""
    first = "本机内存站用超过百分之70吗"
    for amount in ("7", "70.0", "7.0", "7 0", "700"):
        assert _recheck(first, "本机内存占用超过百分之" + amount + "吗") == (first, True)


def test_device_hotwords_do_not_change_first_pass_or_combine_with_counting():
    """固定词表独立于首轮、停词、查图及计数，不向非手机解码开放。"""
    model = Mock()
    model.transcribe.return_value = ([], None)
    for mobile in (False, True):
        worker.decode_segments(model, object(), mobile=mobile)
        expected = worker.PHONE_VOCABULARY if mobile else worker.TRANSCRIPTION_VOCABULARY
        assert model.transcribe.call_args.kwargs["hotwords"] == expected
    worker.decode_segments(model, object(), mobile=True, device_review=True)
    assert model.transcribe.call_args.kwargs["hotwords"] == worker.PHONE_DEVICE_VOCABULARY
    with pytest.raises(ValueError):
        worker.decode_segments(model, object(), device_review=True)
    for conflict in ("number_review", "control_review", "product_review", "playback_review"):
        with pytest.raises(ValueError):
            worker.decode_segments(model, object(), mobile=True, device_review=True, **{conflict: True})


_QUESTION = "本机的内存还剩多少"


@pytest.mark.parametrize("rest", [_QUESTION, "这台电脑的电量还有多少", "笔记本硬盘还剩多少空间"])
def test_quantity_recheck_requires_independent_transcripts(rest):
    """首遍已有完整口径，只允许两个本机解码器对同段音频达成一致。"""
    audio = np.linspace(-.2, .2, 74200, dtype=np.float32)
    turns = TaskPipeline.__new__(TaskPipeline)
    turns.perception_only, turns.phone_work, turns.counters = True, object(), Counter()
    decoder = turns.decoder = worker.WhisperProcess(worker.DEFAULT_MODEL_DIR)
    decoder.mobile = decoder.phone_short = True
    before, after = "插一下" + rest, "查一下" + rest
    item = SimpleNamespace(samples=audio, overlap=False)
    segment = dict(text="查一下 " + rest + "？", avg_logprob=-.15, no_speech_prob=.02, compression_ratio=1.1)
    decoder._decode = Mock(return_value={"segments": [segment], "question": after})
    assert turns._verify_homophone(item, before) == segment["text"]
    assert turns.counters == {"phone_device_question_confirmed": 1}
    decoder._decode.assert_called_once_with(audio, query_review=True)
    decoder._decode.reset_mock()
    item.overlap = True
    assert turns._verify_homophone(item, before) == before
    decoder._decode.assert_not_called()


@pytest.mark.parametrize("rest", [
    "电脑电源", "本机的内存", "本机的内存还剩多少然后发出去", "手机的内存还剩多少",
    "相机的电量还有多少", "本机的内存还剩多少生成报告", "别查本机电量",
    "本机的内存条", "那台电脑的电量还剩多少", "我说的这句话", "本机的内存和电量还剩多少",
    "本机的内存还剩多少，算了", "本机电池还剩三成吗", "服务端磁盘还剩多少",
])
def test_question_cannot_supply_an_action_or_scope(rest):
    """片段、插拔、转述、带任务、另一个设备及多个读数都无补动词资格。"""
    from src.omni.phone_hearing import quantity_question
    assert quantity_question("插一下" + rest) == ""


@pytest.mark.parametrize("change", ["no_ctc", "not_query", "low", "average", "first", "bad_length", "nan", "missing"])
def test_query_requires_confidence_for_every_character(change):
    """CTC 丢失或个别字不可靠时不让竞争词表单独决定。"""
    text = "查一下" + _QUESTION
    scores = [1.] * len(text)
    reader = Mock()
    reader.readback.return_value = text, scores
    assert worker._read_question(reader, object()) == text
    if change == "no_ctc":
        reader = None
    elif change == "not_query":
        reader.readback.return_value = "插一下" + _QUESTION, scores
    elif change == "average":
        scores[1:] = [.9] * (len(scores) - 1)
    elif change == "first":
        scores[0] = .95
    elif change == "bad_length":
        scores.pop()
    elif change == "missing":
        reader.readback.side_effect = ValueError()
    else:
        scores[3] = .8 if change == "low" else float("nan")
    assert worker._read_question(reader, object()) == ""


@pytest.mark.parametrize("other", ["", "插一下本机的内存还剩多少", "查一下本机的电量还剩多少",
                                   "查一下本机内存是多少", "别查一下本机的内存还剩多少"])
def test_no_majority_vote_over_the_original_question(other):
    """原声、竞争词表和独立观测有一处不符就保留首遍，不以多数表决覆盖。"""
    from src.omni.phone_hearing import same_quantity_question
    exact = "查一下" + _QUESTION
    assert not same_quantity_question(_QUESTION, exact, other)
    assert not same_quantity_question(_QUESTION, other, exact)
