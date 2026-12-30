"""原生探针的验收边界：错误归属、丢音、重复完成不能成为通过结果。"""

import numpy as np
import pytest

from src.omni import realtime_protocol as protocol
from verify_native_reliability import NativeObserver, SIDE_ID, STORY, STORY_ID


def prepared():
    """构造已接受的固定任务，不访问设备或后端。"""
    observer = NativeObserver()
    observer.add("probe-1", "测试。")
    observer.accept(dict(type="task.speech", id="probe-1", state="accepted"))
    observer.accept(dict(type="response.output.delta", task_speech_id="probe-1", kind="text", text="测试。"))
    return observer


def audio_event(samples):
    """生成带正确任务标识的协议音频增量。"""
    return dict(type="response.output.delta", task_speech_id="probe-1", kind="audio",
                audio=protocol.encode_pcm(samples))


@pytest.mark.parametrize("samples,declared", [(np.zeros(10), 10), (np.ones(10) * .1, 11)])
def test_silence_and_missing_audio_cannot_pass(samples, declared):
    """静音或样本丢失即使后端声称完成也必须失败。"""
    observer = prepared()
    observer.accept(audio_event(samples))
    with pytest.raises(ValueError, match="不匹配"):
        observer.accept(dict(type="task.speech", id="probe-1", state="completed", audio_samples=declared))


def test_wrong_identity_and_wrong_text_are_rejected():
    """其他任务输出或被改写的文字不能证明本测试句已播报。"""
    observer = prepared()
    with pytest.raises(ValueError, match="不属于"):
        observer.accept(dict(type="task.speech", id="other", state="completed", audio_samples=0))
    with pytest.raises(ValueError, match="偏离"):
        observer.accept(dict(type="response.output.delta", task_speech_id="probe-1", kind="text", text="额外文字"))


def test_completed_is_unique_and_report_contains_no_pcm():
    """有效技术结果仅完成一次，报告不泄漏缓存的波形。"""
    observer = prepared()
    observer.accept(audio_event(np.ones(10) * .1))
    completed = dict(type="task.speech", id="probe-1", state="completed", audio_samples=10)
    observer.accept(completed)
    assert observer.report()["jobs"][0]["done"] is True
    assert "pcm" not in observer.report()["jobs"][0]
    with pytest.raises(ValueError, match="重复终态"):
        observer.accept(completed)
    with pytest.raises(ValueError, match="生命周期"):
        observer.accept(audio_event(np.ones(10) * .1))


def test_failed_backend_is_not_a_finished_test():
    """原生失败立即中止，不能仅凭收到音频而判为通过。"""
    observer = prepared()
    with pytest.raises(ValueError, match="失败"):
        observer.accept(dict(type="task.speech", id="probe-1", state="error", code="busy"))
    assert not observer.report()["jobs"][0]["done"]


def started_story():
    """模拟真实原声在首包到达前已经回传完整文本。"""
    observer = NativeObserver()
    assert observer.start_story() == {"id": STORY_ID, "text": STORY}
    observer.accept(dict(type="task.speech", id=STORY_ID, state="accepted"))
    observer.accept(dict(type="response.output.delta", task_speech_id=STORY_ID, kind="text", text=STORY))
    return observer


def packet(observer):
    """用一秒内存波形模拟原声流。"""
    event = audio_event(np.full(24000, .2, np.float32))
    event["task_speech_id"] = STORY_ID
    observer.accept(event)


def complete_story(observer):
    """终态样本数使用实际送入内存的总数。"""
    observer.accept(dict(type="task.speech", id=STORY_ID, state="completed",
                         audio_samples=observer.jobs[STORY_ID]["samples"]))


def test_overlap_probe_uses_independent_ids_and_redacts_transcript():
    """验证长答和插入答案交错，报告只保留固定长答及时间、计数。"""
    observer = started_story()
    with pytest.raises(ValueError, match="期间"):
        observer.side_question()
    packet(observer)
    request = observer.side_question()
    assert request["id"] == SIDE_ID and request["kind"] == "explain"
    observer.accept(dict(type="visual.reply", id=SIDE_ID, state="accepted"))
    packet(observer)
    observer.accept(dict(type="visual.reply", id=SIDE_ID, state="caption", text="首都是巴黎。"))
    for _ in range(5):
        packet(observer)
    complete_story(observer)
    observer.overlap["verified"] = observer.check_overlap()
    report = observer.report()
    assert report["overlap"]["packets"] == 7
    assert report["overlap"]["samples_at_question"] == 24000
    assert report["overlap"]["samples_at_answer"] == 48000
    assert "巴黎" not in str(report)


@pytest.mark.parametrize("fault", ["late", "same", "no_ack", "empty", "twice", "wrong", "missing_tail", "short"])
def test_overlap_probe_detects_late_wrong_and_incomplete_answers(fault):
    """旧声音已经结束、丢失尾音、插话无效或标识错用均不可通过。"""
    observer = started_story()
    for _ in range(1 if fault == "short" else 5):
        packet(observer)
    observer.side_question()
    if fault != "no_ack":
        observer.accept(dict(type="visual.reply", id=SIDE_ID, state="accepted"))
    if fault == "late":
        complete_story(observer)
    answer = dict(type="visual.reply", id=STORY_ID if fault == "same" else SIDE_ID,
                  state="caption", text={"empty": "", "wrong": "伦敦"}.get(fault, "巴黎"))
    with pytest.raises(ValueError, match="插话|交错"):
        observer.accept(answer)
        if fault == "twice":
            observer.accept(answer)
        if fault != "missing_tail":
            packet(observer)
        complete_story(observer)
        observer.check_overlap()
