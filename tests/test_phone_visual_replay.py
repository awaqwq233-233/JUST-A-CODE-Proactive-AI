"""同一次授权中才准复述完整听过的视觉回答，不能拿当前物件替过去的物件。"""

import asyncio
import time

import numpy as np
import pytest

from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_playback_history import HeardReply, PlaybackHistory
from src.omni.phone_plan import plan_turn
from test_bailian import transcript
from test_bailian_prompt import answer, hear
from test_bailian_work import bridge, begin, _PHOTO
from test_phone_interrupt import decide, local_phone, render

_IDENTIFY = "我手里反光的这个工具叫什么名字？"
_SWITCH = "好了，我拿起来另一个了。你说这个用来干啥？"
_FIRST = "是一个金属开瓶器。"
_NEXT = "这是一个打蛋器。"
_RECALL = "第一件那个银色的工具叫什么来着，别给我说现在这件。"


def remember_local(pipe, devices, question, reply, value):
    """经过话轮、音频队列和真实声卡回调，跳过引擎生成。"""
    decide(pipe, pipe._phone_started(), question)
    guard = pipe.response_guard
    assert guard.answer_copy is not None and guard.view_question
    pcm = np.full(3600, value, np.float32)
    devices.enqueue_complete_reply(pcm, guard)
    guard.answer_copy.append(pcm)
    pipe.remember_playback(guard, reply)
    guard.generating = False
    np.testing.assert_array_equal(render(devices, 3600), value)
    return guard


def test_only_previously_heard_item_replayed_on_same_phone():
    """询问第一件时无需取新图、调模型、重新合成或创建任务。"""
    client, pipe, devices = local_phone(web=True)
    first = remember_local(pipe, devices, _IDENTIFY, _FIRST, .125)
    remember_local(pipe, devices, _SWITCH, _NEXT, .25)
    held = pipe.playback_history.find(_RECALL)
    assert held and held.caption == _FIRST and first.is_set()
    decide(pipe, pipe._phone_started(), _RECALL)
    assert pipe.visual_intent is None and pipe.response_guard.replay_copy is held
    assert not pipe.take_phone_work() and not pipe.take_label_request()
    client._poll_phone(devices)
    np.testing.assert_array_equal(render(devices, 3600), .125)
    assert not render(devices).any()
    pipe.begin_session()
    assert not pipe.playback_history.find(_RECALL)
    assert not held.available and not held.chunks and not held.caption


def test_idle_expiry_also_drops_older_guard_audio(monkeypatch):
    """两个原话轮仍有外部引用时，长时间无人发问也必须清除两者的波形和字幕。"""
    _, pipe, devices = local_phone()
    clock = [time.monotonic()]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    first = remember_local(pipe, devices, _IDENTIFY, _FIRST, .125).answer_copy
    clock[0] += 2
    recent = remember_local(pipe, devices, _SWITCH, _NEXT, .25).answer_copy
    history = pipe.playback_history
    assert first.chunks and recent.chunks
    clock[0] += 88
    history.expire()
    assert not first.available and not first.chunks and not first.caption
    assert recent.current() and history.latest is recent
    clock[0] += 2
    history.expire()
    assert not recent.chunks and not recent.caption and not recent.available and history.latest is None


@pytest.mark.parametrize("early", [False, True])
def test_cloud_replays_old_voice_ignoring_new_automatic_answer(monkeypatch, early):
    """自动回复已到和未到均不影响复述。云端不增加一次补读或发送旧图。"""
    async def run():
        """用三种不同波形区分过往正确答案、当前物件和迟到的云端错误猜测。"""
        session, work, prompt = bridge(monkeypatch)
        work.plan.side_effect = plan_turn
        for index, words, line in [(1, _IDENTIFY, _FIRST), (2, _SWITCH, _NEXT)]:
            item = str(index)
            old = await begin(session, item)
            old.frame = _PHOTO
            session._transcription(transcript(item, words))
            answer(session, item, line, value=index * 4096, size=3600)
            np.testing.assert_array_equal(hear(session, 3600), index * .125)
            assert old.guard.answer_copy and old.guard.answer_copy.current()
        turn = await begin(session, "3")
        turn.frame = b"new-picture"
        if early:
            answer(session, "3", "这是个坏猜测。", value=16384, size=3600)
        session._transcription(transcript("3", _RECALL))
        if not early:
            answer(session, "3", "这是个坏猜测。", value=16384, size=3600)
        assert turn.guard.replay_copy is not None
        np.testing.assert_array_equal(hear(session, 3600), .125)
        assert not hear(session).any()
        assert "坏猜测" not in session.client.get_reply_text()
        prompt.assert_not_awaited()
        work.run.assert_not_awaited()
        session._cancel_turns()
        assert not session.playback_history.find(_RECALL)
    asyncio.run(run())


@pytest.mark.parametrize("reject", ["cut", "permission", "timeout", "cancel", "invalid", "empty", "sensitive", "silent", "long"])
def test_hearing_and_permission_are_both_required(reject):
    """避免重放未听完、超时、含个人信息、撤权或非声数据。"""
    history = PlaybackHistory()
    permitted = [True]
    for index, (question, answer) in enumerate([(_IDENTIFY, _FIRST), (_SWITCH, _NEXT)]):
        guard = PhoneGuard()
        clip = guard.answer_copy = HeardReply()
        guard.bind_validity(lambda: permitted[0])
        n = 13 * 24000 if not index and reject == "long" else 2400
        pcm = np.full(n, .2, np.float32)
        if not index:
            if reject == "sensitive":
                answer = "首件工具是开瓶器，密码一二三四五六。"
            elif reject == "empty":
                answer = ""
            elif reject == "cancel":
                guard.set()
            elif reject == "invalid":
                pcm[-1] = np.nan
            elif reject == "silent":
                pcm[:] = 0
        clip.append(pcm)
        guard.submitted = n
        history.remember(guard, question, answer)
        clip.played = n - 1 if not index and reject == "cut" else n
        if not index and reject == "timeout":
            clip.until = time.monotonic() - 1
    if reject == "permission":
        permitted[0] = False
    assert history.find(_RECALL) is None


def test_nameless_brand_requires_the_previous_object_and_never_confirms_search(monkeypatch):
    """只有刚看过确切物件才补全短问。补出的主语没有触网许可。"""
    async def run():
        """云端原声可以回答品牌，但补查器不能接收补全后的问题。"""
        session, work, prompt = bridge(monkeypatch, consent_reverse_search=True, consent_brand_search=True)
        work.plan.side_effect = plan_turn
        previous = await begin(session, "p")
        previous.frame = _PHOTO
        session._transcription(transcript("p", "看前面柜台上靠右的那个黑盒子，能说出是做啥的吗？"))
        answer(session, "p", "右边看着是一台投影仪。", size=2400)
        np.testing.assert_array_equal(hear(session, 2400), .25)
        assert session.playback_history.brand_reference("谁家产的呀")
        next_turn = await begin(session, "q")
        next_turn.frame = _PHOTO
        session._transcription(transcript("q", "谁家产的呀"))
        assert next_turn.visual and not next_turn.brand_search
        answer(session, "q", "上面是明亮牌的标志。", size=2400)
        if next_turn.check:
            await next_turn.check
        work.run.assert_not_awaited()
        prompt.assert_not_awaited()
        session._cancel_turns()
    asyncio.run(run())
