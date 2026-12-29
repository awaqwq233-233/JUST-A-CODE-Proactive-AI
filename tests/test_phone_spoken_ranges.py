"""用模拟开口、字幕和音频队列验证手机前台数列和口语控制。无设备、云连接或推理。"""

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest

from src.omni import bailian_client, phone_cloud
from src.omni.phone_dialogue import (
    COUNT_LIMIT, LONG_COUNT_THRESHOLD, PhoneGuard, canonical_count, corroborated_count,
    count_hint, count_review_key, number_answer, number_key,
)
from src.omni.phone_interrupt import PhoneInterruption, continuation
from src.omni.task_pipeline import Utterance
from src.omni.voice_activity import VadSegmenter
from test_bailian_prompt import answer, ask, forbidden, hear, phone as cloud_phone, replay
from test_phone_suspend import heard, phone as local_phone, poll, say


@pytest.mark.parametrize(("text", "start", "end", "slow"), [
    ("请按顺序给我从三念到二十九。", 3, 29, False),
    ("我想听你依次从九十倒数到六十五。", 90, 65, False),
    ("帮我报一下数，从二数起，一直数到三十五为止。", 2, 35, False),
    ("先慢点，从零读到四十九，中间不要漏数。", 0, 49, True),
    ("你放慢速度，由八十往回念到三十一就好。", 80, 31, True),
    ("麻煩你幫我從兩唸到三十。", 2, 30, False),
    ("麻烦你一个一个地从１５报到４２。", 15, 42, False),
    ("我想让你帮我数个数，从七开始念到三十六，别跳号。", 7, 36, False),
    ("由十二读到零。", 12, 0, False),
    ("请从零数到零。", 0, 0, False),
])
def test_spoken_ranges_keep_order_and_pace(text, start, end, slow):
    """礼貌词、起句方式、语速与顺序相互独立。核对两端和所有中间数字。"""
    result = number_answer(text)
    step = 1 if start <= end else -1
    assert canonical_count(result) == tuple(range(start, end + step, step))
    assert ("，" in result) == slow
    assert number_answer(number_key(text)) == result


@pytest.mark.parametrize("text", [
    "从1数到51", "由五十一报到一", "慢慢从零数到五十", "从100数到95", "由九十九数到一百",
    "不要按顺序从十念到二十", "老师让我从3报到9", "你们自己一个个从三数到七",
    "同事，请从三数到七", "我没说请帮我从六念到八", "从二读到六是什么意思", "请给我从七念到一再查天气",
    "从八往回报到十五", "先从十二往上数到四", "从五倒着数到五", "从四数到二，改成九",
    "我想听你从一数到3 2", "请从三念到二、十", "帮我从一点五读到三", "从2报到4.0", "从五读到七……",
    "从二念到十\n", "请慢慢从第三页读到第十页", "从五数起，数到一半停一下", "背诵从二到二十",
])
def test_do_not_recover_unrequested_or_invalid_ranges(text):
    """无权从残句、转述、否定、冲突方向和混合动作中摘出数列。"""
    assert not number_answer(text)


@pytest.mark.parametrize(("start", "end"), [(0, 49), (98, 49), (21, 70), (50, 99), (50, 1)])
def test_fifty_items_require_unambiguous_first_hearing(start, end):
    """只有明确首遍能扩大到五十项，同音字、弱音重听和提示校验仍不扩大。"""
    key = f"从{start}数到{end}"
    scores = [.996] * len(key)
    assert COUNT_LIMIT == 50 and LONG_COUNT_THRESHOLD == 20
    assert len(canonical_count(number_answer(key))) == COUNT_LIMIT
    assert not count_hint(key, scores, key, scores)
    assert not count_review_key(key.replace("数到", "树到"))
    assert not corroborated_count(key.replace("数到", "塑胶"), key)


@pytest.mark.parametrize("bad", [
    None, 1, "1、2、4。", "0、01。", "1，2、3。", "20、19、20。", "1、2、2。", "9。后面继续。",
    "一、二。", "9、10", "99、100。", "、".join(str(n) for n in range(51)) + "。",
])
def test_canonical_count_only_accepts_program_output(bad):
    """共享校验只允许程序生成的规范字幕，不把普通文字当作长数列。"""
    assert canonical_count(bad) == ()


def reviewing(topic="count"):
    """把一个已播完首包的受保护任务冻结在新开口处。"""
    flow = PhoneInterruption(lambda **stats: None)
    old = PhoneGuard()
    old.topic = topic
    if topic == "count":
        old.mark_number(number_answer("由四念到三十"))
    old.submitted, old.consumed = 24000, 1200
    flow.begin("voice", [old])
    return flow, old


@pytest.mark.parametrize("text", [
    "读到这里先歇一会儿，等我回来再继续", "请暂停播报", "你先暂停一下你正在念的那段，之后再说",
    "先暂停，等我说继续", "先停一下等我说继续再数", "请你先歇一歇，稍后再念",
    "麻烦你先暂停一下，等我说可以再继续数", "停在这儿，稍后再念",
])
def test_pause_is_a_hold_not_a_question_or_a_cancellation(text):
    """临时暂停保留原样本，等候明确请求才接回，不自行提示或接受未被询问的肯定。"""
    flow, old = reviewing()
    assert not flow.playback_action("other", text)
    assert flow.playback_action("voice", text) == "pause"
    flow.resolve("voice", question=True)
    assert flow.saved == (old,) and old.suspended and old.paused and not old.is_set()
    assert not flow.prompt and not flow.answer and not flow.control("好的")
    assert flow.control("接着数到三十") == "resume"
    flow.decide("resume")
    assert old.consumed == 1200 and not old.paused and not old.suspended and not old.is_set()


@pytest.mark.parametrize(("text", "action"), [
    ("嗯，就从之前打住的地方往后数吧", "resume"),
    ("要的呀，没念完的数字请接下去", "resume"),
    ("行啊，还是接着你之前的那一段往后念", "resume"),
    ("算啦，余下这些数字都不用念了", "decline"),
    ("刚刚叫你念的别读了，直接结束吧", "decline"),
    ("我改主意了，不用继续刚刚那个数列了", "decline"),
    ("不需要接着说啦，讲到这儿就挺好", "decline"),
    ("剩下那些数我不想听了，就到这里为止", "decline"),
])
def test_natural_decisions_leave_the_cursor_intact(text, action):
    """确认之后整句只能给出一个决定。恢复不改起点，拒绝不带出尾音。"""
    flow, old = reviewing()
    flow.resolve("voice", question=True)
    answer_guard = PhoneGuard()
    answer_guard.consumed = answer_guard.submitted = 2000
    flow.bind(answer_guard)
    _, prompt = flow.offer(answer_guard)
    prompt.submitted = prompt.consumed = 1600
    assert flow.control(text) == action
    flow.decide(action)
    assert old.consumed == 1200 and old.is_set() == (action == "decline")
    assert not old.paused and not old.suspended and not flow.saved and prompt.is_set()


@pytest.mark.parametrize("text", [
    "我不数了", "我不念了", "我就不讲了", "小李，请先暂停播报", "老师说先歇一歇等我说了再念",
    "不要暂停", "别继续暂停", "请继续暂停然后播放歌曲", "等一下，刚刚暂停的地方有什么问题",
    "算了，后面不要读了，还是接着说吧", "是不是先歇一下", "暂停一下这个词怎么写",
    "立刻暂停查询", "请暂停一下后台正在做的事", "请暂停一下那个表格任务", "你先停一下，那个牌子怎么读",
    "把那段录音暂停一下", "你先歇一下等我再说，然后发邮件", "不用接着念了，不过继续吧", "数到这里先歇一下……",
])
def test_unrelated_speech_never_controls_playback(text):
    """旁人、背景、反问、引语、改口和有名后台工作均不能决定播放。"""
    flow, old = reviewing()
    assert not flow.playback_action("voice", text)
    assert not continuation(text, True)
    flow.resolve("voice")
    assert not flow.saved and not old.is_set() and not old.paused


@pytest.mark.parametrize("topic", ["reply", "search"])
def test_decline_only_targets_the_named_kind_of_speech(topic):
    """数字拒听不得撤销普通回答或型号查询，这个限制同时适用播放与确认阶段。"""
    flow, old = reviewing(topic)
    text = "算啦，剩下的这些数字就不用再读了"
    assert not flow.playback_action("voice", text)
    flow.resolve("voice", question=True)
    assert not flow.control(text)
    assert not old.is_set() and old.suspended


_START = "我想听你按顺序从二念到九。"
_PAUSE = "数到这里先歇一会儿，等我说可以再念。"
_RESUME = "从刚才打住的地方继续往后数。"
_ABANDON = "刚才叫你读的就不用再念了，直接结束吧。"


@pytest.mark.parametrize("mode", ["resume", "decline", "abandon"])
def test_local_pause_and_decision_preserve_audio(mode):
    """本地通过真实网关调度和声卡回调，听到暂停后应静音，只有明确恢复才能听到下一块。"""
    async def run():
        """旧播报的首包和余音用不同振幅，避免重头播也被当成接对。"""
        client, pipe, devices = local_phone()
        samples = np.repeat(np.array([.125] + [.25] * 9, np.float32), 1200)
        client._native.count_audio = lambda text: (samples, ())
        say(pipe, _START)
        old = pipe.response_guard
        await poll(client, devices)
        heard(devices, .125)
        assert old.topic == "count" and old.consumed == 1200
        if mode != "abandon":
            say(pipe, _PAUSE)
            await poll(client, devices, 2)
            assert old.suspended and not old.is_set() and not pipe.interruption.prompt
            heard(devices, 0)
        say(pipe, _RESUME if mode == "resume" else _ABANDON)
        await poll(client, devices)
        heard(devices, .25 if mode == "resume" else 0)
        assert not pipe.interruption.saved and old.is_set() == (mode != "resume")
        assert old.consumed == (2400 if mode == "resume" else 1200)
        assert not pipe.tasks.qsize() and not pipe._phone_questions

    asyncio.run(run())


@pytest.mark.parametrize(("frames", "text", "action"), [
    (5, "继续", "resume"), (7, "接着数", "resume"), (9, "别数了", "decline"),
    (4, "继续", ""), (7, "好", ""), (7, "行", ""), (6, "嗯", ""), (8, None, ""),
    (8, "我继续", ""), (6, "继续输", ""), (9, "查同款", ""), (8, "三加五是多少", ""),
    (8, "暂停刚才的后台任务", ""), (7, "打开日历", ""),
])
def test_brief_control_after_explicit_pause_only_operates_on_suspended_audio(frames, text, action):
    """短‘继续’可接回纯暂停。噪声、含糊肯定、算式和工具请求均不得取图、作答或派发。"""
    async def run():
        """用真实移动端 VAD 帧数门槛、模拟判声和转写检查原声游标。"""
        client, pipe, devices = local_phone()
        samples = np.repeat(np.array([.125] + [.25] * 9, np.float32), 1200)
        client._native.count_audio = lambda _: (samples, ())
        say(pipe, _START)
        old = pipe.response_guard
        await poll(client, devices)
        heard(devices, .125)
        say(pipe, _PAUSE)
        assert old.suspended and not pipe.interruption.prompt
        pipe.frame_at = lambda _: pytest.fail("极短控制不能取图")
        vad = VadSegmenter(detector=SimpleNamespace(is_speech=lambda *_: True), mobile=True,
                           on_brief=pipe._phone_brief)
        audio = np.r_[np.zeros(4800), np.full(frames * 480, .05), np.zeros(9600)]
        results = vad.feed(audio)
        if frames < 5:
            assert not results and not vad.completed_sequences
        else:
            token, = vad.completed_sequences
            (samples, overlap, end), = results
            speech = Utterance("short", pipe.generation, end, samples, overlap, token)
            with pipe.lock:
                pipe._decide_phone(speech, text, None if text else "no_speech")
        await poll(client, devices, 2)
        heard(devices, .25 if action == "resume" else 0)
        assert old.is_set() == (action == "decline") and old.suspended == (not action)
        assert old.consumed == (2400 if action == "resume" else 1200)
        assert not pipe._phone_candidates and not pipe._phone_questions and not pipe.tasks.qsize()

    asyncio.run(run())


@pytest.mark.parametrize("state", ["pending", "newer", "expired", "revoked", "consumed", "receipt", "busy"])
def test_brief_control_requires_a_single_current_paused_voice(state):
    """续问尚未生成、新开口待判、授权撤回或旧答作废时，不得开启短句控制。"""
    _, pipe, _ = local_phone()
    flow, old = reviewing()
    flow.resolve("voice", question=True)
    pipe.interruption, pipe.response_guard = flow, old
    if state == "pending":
        flow.bind(PhoneGuard())
    elif state == "newer":
        pipe.response_guard = PhoneGuard()
    elif state == "expired":
        flow.deadline = time.monotonic() - 1
    elif state == "revoked":
        old.set()
    elif state == "consumed":
        old.consumed = old.submitted
    elif state == "receipt":
        old.receipt_only = True
    else:
        pipe._phone_started()
    assert pipe._phone_brief() is None


@pytest.mark.parametrize("mode", ["resume", "decline", "abandon"])
def test_cloud_pause_and_decision_preserve_audio(monkeypatch, mode):
    """云端使用独立输入号和两包模拟原声，不生成续问、杂音或重播已听内容。"""
    monkeypatch.setattr(bailian_client, "open_socket", forbidden)
    monkeypatch.setattr(phone_cloud, "identify", forbidden)
    from test_bailian_long_reply import chunk, finish

    async def run():
        """即使控制句的过期响应到达，也不能插到旧播报的余音之前。"""
        session = replay(cloud_phone())
        session.client.prompt_audio = AsyncMock(side_effect=forbidden)
        original = await ask(session, "count", _START)
        chunk(session, "count", 4096, 1200)
        chunk(session, "count", 8192, 10800)
        finish(session, "count", "二、三、四、五、六、七、八、九。")
        np.testing.assert_array_equal(hear(session), .125)
        assert original.guard.topic == "count" and original.guard.consumed == 1200
        if mode != "abandon":
            await ask(session, "pause", _PAUSE)
            answer(session, "pause", "不应播放。", -8192, 1200)
            np.testing.assert_array_equal(hear(session), 0)
            assert original.guard.suspended and not original.guard.is_set() and not session.interruption.prompt
        await ask(session, "choose", _RESUME if mode == "resume" else _ABANDON)
        answer(session, "choose", "没有额外提问。", -8192, 1200)
        np.testing.assert_array_equal(hear(session), .25 if mode == "resume" else 0)
        assert not session.interruption.saved and original.guard.is_set() == (mode != "resume")
        assert original.guard.consumed == (2400 if mode == "resume" else 1200)
        session._cancel_turns()

    asyncio.run(run())
