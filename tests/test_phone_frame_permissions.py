"""用内存帧和已确认转写验证开口授权，不启用识别器、网络、麦克风或摄像头。"""

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from src.omni.task_pipeline import TaskPipeline, Utterance
from src.omni.visual_reply import VisualReply


ALL = frozenset({"search", "brand", "review"})
REVIEW = frozenset({"review"})
DENIED = frozenset()


@pytest.fixture
def pipe():
    """只初始化本机话轮，不开启工作线程。回调和真实 Gateway 一样在建连后注入。"""
    pipeline = TaskPipeline(Mock(), decoder_factory=lambda _: None)
    pipeline.perception_only = pipeline.phone_question_enabled = True
    pipeline.begin_session()
    pipeline.segmenter = SimpleNamespace(speech_started_at=1., frames=[], discarding=False,
                                         last_speech_at=time.monotonic() - 5)
    assert pipeline.frame_at is pipeline.frame_permissions is None
    pipeline.frame_at = Mock(return_value=b"opening")
    return pipeline


def speak(pipe, text, token=None):
    """分开模拟开口和收到整句，可以在两个时刻之间切换授权与画面。"""
    with pipe.lock:
        if token is None:
            token = pipe._phone_started()
        turn = Utterance(str(token), pipe.generation, time.monotonic(), np.empty(0), token < 0, token)
        pipe._decide_phone(turn, text, None)
        return pipe.response_guard


def finish_answer(pipe):
    """模拟插问的答复已交付，续播提示开始发声。"""
    _, text, guard = pipe.take_prepared_reply()
    assert text == "3加5等于8。"
    guard.generating = False
    guard.submitted = guard.consumed = 1200
    _, prompt = pipe.take_resume_offer()
    prompt.submitted, prompt.consumed = 1200, 1


@pytest.mark.parametrize("first", [DENIED, REVIEW, ALL])
@pytest.mark.parametrize("switch", ["", "停一下，"])
def test_opening_and_explicit_replacement_share_only_their_own_snapshot(pipe, first, switch):
    """首问与同句换题都在开口时定上限，领取前的权限变更不修改旧图。"""
    pipe.frame_permissions = Mock(return_value=first)
    token = pipe._phone_started()
    pipe.frame_at.return_value = b"later"
    pipe.frame_permissions.return_value = ALL if first != ALL else DENIED
    guard = speak(pipe, switch + "这是什么型号", token)
    _, owner, _, jpeg = pipe.take_label_request()
    assert owner is guard and guard.frame_permissions is first
    assert type(jpeg) is bytes and jpeg == pipe.turn_jpeg == b"opening"
    pipe.frame_permissions.assert_called_once_with()
    pipe.frame_at.assert_called_once_with(1.)


def test_denied_at_start_even_if_frame_source_enables_permission(pipe):
    """取图回调执行中才开启的权限不能倒流到开口时。"""
    pipe.frame_permissions = Mock(return_value=DENIED)

    def frame_at(_):
        """模拟画面返回前用户启用联网。"""
        pipe.frame_permissions.return_value = ALL
        return b"earlier"

    pipe.frame_at = frame_at
    guard = speak(pipe, "这是什么牌子")
    assert guard.frame_permissions is DENIED and pipe.turn_jpeg == b"earlier"
    pipe.frame_permissions.assert_called_once_with()


def test_late_binding_does_not_take_a_new_snapshot_for_an_older_candidate(pipe):
    """兼容入口在拍照时未绑定回调，即使解码结束前已接入也不能重新取授权。"""
    original = speak(pipe, "这是什么型号")
    assert original.frame_permissions is None
    pipe.frame_at.return_value = b"second"
    candidate = pipe._phone_started()
    pipe.frame_permissions = Mock(return_value=ALL)
    current = speak(pipe, "停一下，这是什么型号", candidate)
    assert original.is_set() and current.frame_permissions is None
    assert pipe.take_label_request()[3] == b"second"
    pipe.frame_permissions.assert_not_called()


def test_no_frame_report_does_not_borrow_authority_or_request_a_photo(pipe):
    """后台任务的完成通知即使与手动图使用相同入口也不能取得画面授权。"""
    pipe.frame_permissions = Mock(return_value=ALL)
    pipe.phone_work = Mock()
    pipe.phone_work.next_report.return_value = SimpleNamespace(local="已完成")
    _, report, guard = pipe.side_turn()
    assert report == "已完成" and guard.frame_permissions == DENIED and pipe.turn_jpeg is None
    pipe.frame_at.assert_not_called()
    pipe.frame_permissions.assert_not_called()


def test_queued_candidate_does_not_borrow_rights_from_a_later_noise(pipe):
    """连续开口、倒序丢弃噪声、再推进待答问题，预览仍然只看到被选中帧的 bytes。"""
    pipe.frame_at.side_effect = [b"first", b"second", b"noise"]
    pipe.frame_permissions = Mock(side_effect=[ALL, REVIEW, DENIED])
    first = speak(pipe, "这是什么")
    second, noise = pipe._phone_started(), pipe._phone_started()
    speak(pipe, "", noise)
    speak(pipe, "这是什么牌子", second)
    assert first.frame_permissions is ALL and len(pipe._phone_questions) == 1
    first.generating, first.submitted = False, 12000
    pipe.advance_phone()
    assert pipe.response_guard.frame_permissions is REVIEW
    visual = VisualReply(pipe)
    gate = SimpleNamespace(sequence=pipe.response_sequence, blocked=False)
    assert asyncio.run(visual.next_input(b"latest", gate, False, 90))
    assert type(visual.request_jpeg) is bytes and visual.request_jpeg == pipe.turn_jpeg == b"second"
    assert pipe.frame_at.call_count == pipe.frame_permissions.call_count == 3


@pytest.mark.parametrize("brief", [True, False])
@pytest.mark.parametrize("first", [DENIED, REVIEW, ALL])
def test_resume_before_claim_does_not_reread_rights(pipe, brief, first):
    """领取前被打断，普通‘继续’有自己的新帧，极短确认无帧，二者均不能改变被挂起的图。"""
    pipe.frame_at.side_effect = [b"original", b"math", b"confirmation"]
    pipe.frame_permissions = Mock(side_effect=[first, REVIEW, ALL if first != ALL else DENIED])
    old = speak(pipe, "这是什么型号")
    current = speak(pipe, "三加五等于多少")
    assert old.suspended and current.frame_permissions is REVIEW
    finish_answer(pipe)
    token = pipe._phone_brief() if brief else pipe._phone_started()
    assert token < 0
    resumed = speak(pipe, "继续", token)
    _, owner, _, jpeg = pipe.take_label_request()
    assert resumed is owner and resumed is not old and old.is_set()
    assert jpeg == pipe.turn_jpeg == b"original" and type(jpeg) is bytes
    assert resumed.frame_permissions is old.frame_permissions is first
    assert pipe.frame_at.call_count == pipe.frame_permissions.call_count == (2 if brief else 3)


@pytest.mark.parametrize("compound", [False, True])
def test_resume_after_claim_keeps_the_original_guard_or_evidence(pipe, compound):
    """已领取结果不再请求原图。复合问题只接回文字证据，不把确认时的图带给后续工作。"""
    pipe.frame_permissions = Mock(side_effect=[REVIEW, ALL, DENIED])
    old = speak(pipe, "这是什么型号")
    request = pipe.take_label_request()
    speak(pipe, "三加五等于多少")
    assert not pipe.finish_label(request, SimpleNamespace(text="观察结果"))
    finish_answer(pipe)
    speak(pipe, "继续")
    if compound:
        plan = old.work_plan = object()
        pipe.phone_work = Mock()
        assert pipe.take_resumed_label() is None
        _, owner, _, actual, evidence = pipe.take_phone_work()
        assert actual is plan and evidence == "观察结果" and pipe.turn_jpeg is None
    else:
        _, evidence, owner = pipe.take_resumed_label()
        assert owner is old and evidence == "观察结果"
    assert owner.frame_permissions is REVIEW and not pipe.take_label_request()
    assert pipe.frame_at.call_count == pipe.frame_permissions.call_count == 3


@pytest.mark.parametrize("kind", ["model", "scene"])
def test_manual_frame_accepted_once_and_reconnect_discards_pending_turns(pipe, kind):
    """手动图不读实时帧，忙时拒绝第二次请求。断连清空待审帧和两个回调。"""
    permissions = pipe.frame_permissions = Mock(return_value=REVIEW)
    assert not pipe.side_turn(kind=kind, jpeg=bytearray(b"mutable"))
    assert pipe.side_turn(kind=kind, jpeg=b"manual")
    guard = pipe.response_guard
    assert guard.manual and guard.frame_permissions is REVIEW and pipe.turn_jpeg == b"manual"
    permissions.return_value = ALL
    assert not pipe.side_turn(kind=kind, jpeg=b"next")
    permissions.assert_called_once_with()
    pipe.frame_at.assert_not_called()
    assert pipe._phone_started() < 0
    pipe.invalidate()
    assert guard.is_set() and not pipe._phone_candidates and not pipe.take_label_request()
    assert pipe.turn_jpeg is pipe.frame_permissions is pipe.frame_at is None
    pipe.begin_session()
    pipe.frame_at = lambda _: b"reconnected"
    assert speak(pipe, "这是什么型号").frame_permissions is None
    assert pipe.turn_jpeg == b"reconnected" and permissions.call_count == 2


@pytest.mark.parametrize("bad", [None, {"search"}, ["brand"], "review", ALL | {"unknown"}, RuntimeError()])
def test_broken_permission_source_denies_extra_uses_without_losing_good_photo(pipe, bad):
    """回调异常、无结果、可变集合、非约定字段都不能退到未绑定回调的兼容路径。"""
    pipe.frame_permissions = Mock(side_effect=[bad])
    guard = speak(pipe, "这是什么型号")
    assert guard.frame_permissions == DENIED and pipe.take_label_request()[3] == b"opening"
    pipe.frame_permissions.assert_called_once_with()


@pytest.mark.parametrize("bad", [None, b"", bytearray(b"mutable"), RuntimeError()])
@pytest.mark.parametrize("question", ["三加五等于多少", "为什么天空是蓝色的？", "这是什么型号"])
def test_camera_failure_never_reuses_previous_photo_or_disables_speech(pipe, bad, question):
    """取图失败不能继承先前的画面和权限，也不能阻止一般问答、口算和缺帧提示。"""
    pipe.frame_permissions = Mock(return_value=ALL)
    pipe.frame_at.side_effect = [b"previous", bad]
    pipe._response_started()
    pipe.response_guard.set()
    pipe.response_policy = "block"
    guard = speak(pipe, question)
    assert guard.frame_permissions == DENIED and pipe.turn_jpeg is None
    if "加" in question:
        assert pipe.take_prepared_reply()[1] == "3加5等于8。"
    elif "型号" in question:
        assert pipe.take_label_request()[3] is None
    else:
        assert pipe.response_policy == "allow" and not guard.view_question
    assert pipe.frame_at.call_count == pipe.frame_permissions.call_count == 2
