"""百炼普通长答、临时插问和恢复。只用合成协议包和内存声卡，验证同一套本地控制词。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from src.omni import bailian_client, bailian_protocol, phone_cloud, phone_web
from src.omni.phone_dialogue import PhoneGuard, directed_turn, spoken_question
from src.omni.phone_interrupt import PhoneInterruption
from test_bailian_long_reply import choose, chunk, dialogue, finish
from test_bailian_prompt import VOICE, answer, ask, forbidden, hear
from test_phone_defer import local_story
from test_phone_interrupt import decide, render, waves

STORY = "用一分钟讲一个完整的灯塔故事，包含起因、经过和结局。"
EXPLAIN = "请分四步解释潮汐的形成，每步举一个例子。"
SIDE = "谁发现了万有引力？"
RESUME = ("接着讲故事", "继续讲故事", "把刚才的故事讲完", "接着讲完这个故事", "讲完刚才的故事",
          "继续把故事讲完", "请你把刚才那个故事讲下去",
          "从刚才停下的地方接着讲故事", "刚才那个故事往下讲", "把刚才的讲解说完", "继续讲刚才的故事")
CANCEL = ("停止讲故事", "请停止讲这个故事", "取消故事", "取消", "算了", "这个故事就讲到这里")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """所有语音、模型和外部检索入口都不得启动。"""
    for module, name in ((bailian_client, "open_socket"), (bailian_client, "selected_voice"),
                         (phone_cloud, "identify"), (phone_cloud, "read_labels"), (phone_web, "identify_local")):
        monkeypatch.setattr(module, name, forbidden)


@pytest.mark.parametrize("lookup", [False, True])
def test_phone_prompt_allows_complete_requested_answers(lookup):
    """主答不受短句辅助通道的生成限制，保留插问、检索与权限隔离。"""
    options = bailian_protocol.session_options(VOICE, phone_usb=True, phone_lookup=lookup)
    prompt = options["instructions"]
    assert all(rule in prompt for rule in ("简单问题简短直答", "讲到结局", "分步骤", "完整讲完", "逐项回答",
                                            "插话只答新问题", "续播由客户端确认", "不能操作电脑"))
    assert not options["enable_search"] and not options.get("tools") and "max_tokens" not in options
    assert options["turn_detection"]["interrupt_response"] is False


@pytest.mark.parametrize("question", [STORY, EXPLAIN, "为什么有白天和黑夜？南北半球的季节为什么相反？"])
def test_multisentence_audio_is_not_cut_after_the_opening(question):
    """按秒喂入不同振幅的语音，首句字幕先到也不能切掉其后的实际样本。"""
    async def run():
        """超过一分钟仍按响应号逐块收取；末包交付前不提前申请续问。"""
        session, _ = dialogue()
        try:
            old = await ask(session, "long", question)
            assert old.streaming_reply and old.guard.cloud_reply
            session._output({"type": "response.audio_transcript.delta", "response_id": "long",
                             "delta": "第一段。"})
            for index in range(63):
                for _ in range(10):
                    chunk(session, "long", 3000 + index, 2400)
                np.testing.assert_array_equal(hear(session, 24000), (3000 + index) / 32768)
            finish(session, "long", "第一段。还有后面的解释和结尾。")
            assert old.guard.consumed == old.guard.submitted == 63 * 24000
            assert not old.truncated and not old.overflow and not session.turns and not hear(session).any()
            session.client.prompt_audio.assert_not_called()
        finally:
            session._cancel_turns()

    asyncio.run(run())


async def interject(session, name, question=SIDE):
    """新问题只播放一次，播完确认接续后停在原游标。"""
    turn = await ask(session, name, question)
    answer(session, name, "牛顿。", -8192, 1200)
    assert not turn.guard.is_set() and not turn.visual and not turn.handles_task
    np.testing.assert_array_equal(hear(session), -.25)
    np.testing.assert_array_equal(hear(session), .75)
    assert not hear(session).any()


@pytest.mark.parametrize("question", [
    SIDE, "哪位科学家提出相对论？", "换句话解释一下潮汐的成因。", "用通俗的语言给我讲讲潮汐。",
    "帮我写一封道歉信。", "我想听一个故事。", "讲讲潮汐的原理。", "分四步解释潮汐。",
    "依次解释自转和公转。", "从头讲到尾，讲一个完整故事。", "故事的结局呢？", "继续讲另一个故事。",
    "给我推荐一种适合周末的球类运动", "帮我策划一个周末亲子活动", "我想听一句简短的早安问候",
])
def test_direct_question_is_not_ambient_during_a_story(question):
    """本地与云端都要接住有明确对象的插问，不把另一个故事当成从旧游标接回。"""
    assert directed_turn(question) and spoken_question(question)
    _, pipe, devices, old, _ = local_story()
    try:
        decide(pipe, pipe._phone_started(), question)
        assert pipe.response_guard is not old and pipe.interruption.saved == (old,)
        assert pipe.visual_subject == spoken_question(question) and not pipe.take_phone_work()
        assert not render(devices).any()
    finally:
        pipe.invalidate()

    async def run():
        """资料查询和语音助手均不启动，观察实际主答回调。"""
        session, _ = dialogue()
        try:
            old = await ask(session, "long", STORY)
            answer(session, "long", "海面上亮起灯光。", 8192, 24000)
            np.testing.assert_array_equal(hear(session), .25)
            await interject(session, "side", question)
            assert session.interruption.saved == (old.guard,) and old.guard.consumed == 1200
        finally:
            session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("words", RESUME + CANCEL)
def test_local_story_decision_matches_the_position_heard(words):
    """本地插答先于确认，确认后恢复精确原样本或完全放弃。"""
    client, pipe, devices, old, _ = local_story()
    try:
        decide(pipe, pipe._phone_started(), SIDE)
        side = pipe.response_guard
        side.generating = False
        devices.enqueue_complete_reply(np.full(1200, .5, np.float32), side)
        client.offer_resume(devices, pipe.take_resume_offer())
        np.testing.assert_array_equal(render(devices), .5)
        np.testing.assert_array_equal(render(devices), -.5)
        assert old.suspended and not render(devices).any()
        decide(pipe, pipe._phone_started(), words)
        np.testing.assert_array_equal(render(devices, 10800), waves()[1200:] if words in RESUME else 0)
        assert old.is_set() == (words in CANCEL) and not pipe.interruption.saved
        assert not render(devices).any() and not pipe.take_phone_work()
    finally:
        pipe.invalidate()


@pytest.mark.parametrize("when", ["finished", "during", "after"])
@pytest.mark.parametrize("words", RESUME + CANCEL)
def test_tail_before_during_or_after_interruption(when, words):
    """保留晚到的原响应，用户已放弃时则永不复活，也不接受控制词的自动应答。"""
    async def run():
        """原声前后振幅不同，首个断点不在包边界。"""
        session, _ = dialogue()
        try:
            old = await ask(session, "long", STORY)
            chunk(session, "long", 8192, 48000)
            if when == "finished":
                chunk(session, "long", 16384, 24000)
                finish(session, "long")
            np.testing.assert_array_equal(hear(session, 5813), .25)
            await interject(session, "side")
            if when == "during":
                chunk(session, "long", 16384, 24000)
                finish(session, "long")
            assert session.interruption.saved == (old.guard,) and not hear(session).any()
            await choose(session, words)
            if when == "after":
                chunk(session, "long", 16384, 24000)
                finish(session, "long")
            np.testing.assert_array_equal(hear(session, 48000 - 5813), .25 if words in RESUME else 0)
            np.testing.assert_array_equal(hear(session, 24000), .5 if words in RESUME else 0)
            assert old.guard.consumed == (72000 if words in RESUME else 5813)
            assert not session.turns and not session.interruption.saved and not session.devices._parked
            assert not hear(session).any() and not old.truncated
            session.client.prompt_audio.assert_not_called()
        finally:
            session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("words", CANCEL)
def test_explicit_stop_while_story_is_speaking(words):
    """有明确的在播原声时立即终止。对后台任务没有派发控制动作的权限。"""
    _, pipe, devices, old, _ = local_story()
    try:
        decide(pipe, pipe._phone_started(), words)
        assert old.is_set() and not render(devices).any() and not pipe.interruption.saved
        assert pipe.tasks.empty() and not pipe.take_phone_work()
    finally:
        pipe.invalidate()

    async def run():
        """上游仍在发送旧答，客户端收到明确停词立即作废。"""
        session, _ = dialogue()
        try:
            old = await ask(session, "story", STORY)
            chunk(session, "story", 8192, 48000)
            np.testing.assert_array_equal(hear(session), .25)
            await choose(session, words)
            chunk(session, "story", 16384, 24000)
            finish(session, "story")
            assert old.guard.is_set() and not hear(session).any()
            assert not session.turns and not session.interruption.saved
        finally:
            session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("words", [
    "停止讲故事是什么意思", "停止讲故事，然后发送邮件", "停止后台任务", "取消查询任务", "取消那份报告",
    "继续讲一个新的故事", "继续讲另一个故事", "接着讲故事然后上传文件", "继续讲故事吗", "要不要继续讲故事",
    "刚才他说继续讲故事", "我没说接着讲故事", "我只是在复述接着讲故事", "他想把故事讲完", "算了，还是继续讲故事",
    "我没说取消", "不要取消", "别停止讲故事", "接着讲故事……", "取消…", "她刚刚说停止讲故事",
])
def test_ambiguous_or_other_work_never_controls_a_story(words):
    """拒绝反问、否定、改口、引用、残句以及命名的后台动作。"""
    flow, old = PhoneInterruption(lambda **counts: None), PhoneGuard()
    old.submitted, old.consumed = 24000, 1200
    flow.begin(1, [old])
    assert not flow.playback_action(1, words)
    flow.resolve(1, question=True)
    answer_guard = PhoneGuard()
    answer_guard.submitted = answer_guard.consumed = 1200
    flow.bind(answer_guard)
    cue = flow.offer(answer_guard)[1]
    cue.submitted = cue.consumed = 1200
    assert not flow.control(words) and flow.saved == (old,) and old.suspended and not old.is_set()


@pytest.mark.parametrize("topic", ["count", "search"])
def test_story_decisions_cannot_control_a_different_activity(topic):
    """具体指定故事与讲解的操作不能撤销查图或恢复数字播报。"""
    flow, old = PhoneInterruption(lambda **counts: None), PhoneGuard()
    old.topic, old.submitted, old.consumed = topic, 24000, 1200
    flow.begin(1, [old])
    for words in ("停止讲故事", "这个故事就讲到这里", "取消刚才的讲解"):
        assert not flow.playback_action(1, words)
    flow.resolve(1, question=True)
    for words in (*RESUME, "停止讲故事", "这个故事就讲到这里", "取消刚才的讲解"):
        assert not flow.control(words)


@pytest.mark.parametrize("words", ["算了", "取消"])
def test_bare_cancellation_needs_audible_foreground(words):
    """短取消不能终止尚在准备、只入队未播或仅有接单提示的任务。"""
    for receipt, submitted, consumed in ((False, 0, 0), (False, 24000, 0), (True, 24000, 1200)):
        flow, guard = PhoneInterruption(lambda **counts: None), PhoneGuard()
        guard.receipt_only, guard.interruptible = receipt, True
        guard.submitted, guard.consumed = submitted, consumed
        guard.protect()
        flow.begin(1, [guard])
        assert not flow.playback_action(1, words)


def test_repeated_interjections_keep_only_the_first_story_and_latest_question():
    """原答还没有发完，临时答复又被打断三次，每轮恢复都接原始响应号和游标。"""
    async def run():
        """第二次发言抢占临时长答，旧插答的后续字幕与声音均不能迟到重响。"""
        session, _ = dialogue()
        try:
            old = await ask(session, "long", EXPLAIN)
            chunk(session, "long", 8192, 48000)
            for n in range(3):
                np.testing.assert_array_equal(hear(session, 3217), .25)
                await ask(session, f"side{n}", SIDE)
                chunk(session, f"side{n}", -4096, 48000)
                np.testing.assert_array_equal(hear(session), -.125)
                await interject(session, f"new{n}", "哪位科学家提出相对论？")
                chunk(session, f"side{n}", -16384, 6000)
                finish(session, f"side{n}")
                chunk(session, "long", 1000 + n, 2400)
                assert session.interruption.saved == (old.guard,) and not hear(session).any()
                assert old.guard.consumed == (n + 1) * 3217
                await choose(session, "继续刚才的讲解", f"choice{n}")
            finish(session, "long")
            np.testing.assert_array_equal(hear(session, 48000 - 3 * 3217), .25)
            for n in range(3):
                np.testing.assert_array_equal(hear(session, 2400), (1000 + n) / 32768)
            assert not hear(session).any() and not session.turns and not session.interruption.saved
            assert old.guard.consumed == old.guard.submitted == 55200
        finally:
            session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("phrase,inline", [
    ("还要继续吗？", True), ("要不要接着讲故事？", True), ("要不要继续刚才那个故事？", True),
    ("要我接着讲刚才那段讲解吗？", True), ("要接着刚才的内容继续说吗？", True),
    ("不需要我继续吗？", False), ("要不要讲一个新故事？", False), ("要从头讲吗？", False),
    ("要不要继续讲另一个故事？", False), ("还要继续查天气吗？", False),
])
def test_deduplicate_spoken_resume_only_for_the_same_subject(phrase, inline):
    """上游已经真的在答复末尾问过就不再追问，否定和新话题不能阻断正式确认。"""
    async def run():
        """确认说完后用单个“好”应答，旧音频只从准确断点接回一次。"""
        session, _ = dialogue()
        try:
            await ask(session, "story", STORY)
            answer(session, "story", "灯塔亮了。", 8192, 24000)
            np.testing.assert_array_equal(hear(session), .25)
            await ask(session, "side", SIDE)
            answer(session, "side", "牛顿。" + phrase, -8192, 1200)
            np.testing.assert_array_equal(hear(session), -.25)
            np.testing.assert_array_equal(hear(session), 0 if inline else .75)
            assert not hear(session).any()
            await choose(session, "好")
            np.testing.assert_array_equal(hear(session, 22800), .25)
            assert not hear(session).any() and not session.interruption.saved
            session.client.prompt_audio.assert_not_called()
        finally:
            session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("mode,elapsed,played", [
    ("complete", 70, 70), ("cancel", 5, 4), ("stall", 48, 0), ("midstall", 50, 46),
    ("suspended", 1, 0), ("unbound", 48, 48), ("silence", 1, 0),
])
def test_rotation_only_extends_a_confirmed_reply_with_speaker_progress(monkeypatch, mode, elapsed, played):
    """关采集后的正常轮换要保住已确认的长答尾句，停止、挂起与无进展时不能拖慢重连。"""
    async def run():
        """各轮推进一秒回调，使用真实 stream 退出逻辑，不连接设备或服务。"""
        session, clock = dialogue()
        if mode == "silence":
            session.callbacks.on_task_event = Mock()
        if mode == "unbound":
            await session._speech_started({"item_id": "long"})
            session._committed({"item_id": "long"})
            session._response_created({"id": "long", "voice": VOICE})
            session._transcription({"type": "conversation.item.input_audio_transcription.completed",
                                    "transcript": EXPLAIN})
            old = session.turn
        else:
            old = await ask(session, "long", EXPLAIN)
        assert old.guard.cloud_reply == (mode != "unbound")
        for _ in range(35):
            chunk(session, "long", 0 if mode == "silence" else 8192, 48000)
        finish(session, "long")
        if mode == "silence":
            # 全静音曾被当作 70 秒已提交回答，轮换耗完 48 秒。失声只报一次，不排队静音。
            session.callbacks.on_task_event.assert_called_once_with(
                "reply_audio_failed", {"code": "response_audio_missing"})
            assert not old.guard.submitted and session.devices.playback.empty()
        if mode == "suspended":
            await interject(session, "side")
            assert old.guard.suspended
        started = clock[0]
        session.sent_ms = session.client.session_seconds * 1000

        async def quiet():
            """连接保持正常，退出前不产生任何真实消息。"""
            await asyncio.Event().wait()

        async def step(_):
            """播放、卡住或按下停止。模拟时钟同时驱动声卡交付和播放窗口。"""
            clock[0] += 1
            age = clock[0] - started
            if mode == "cancel" and age >= 5:
                session.client._stop.set()
            elif mode != "stall" and not (mode == "midstall" and age > 46):
                hear(session, 24000)
            await asyncio.sleep(0)

        session.receive = quiet
        monkeypatch.setattr(bailian_client, "time", SimpleNamespace(monotonic=lambda: clock[0]))
        loop = Mock(wraps=asyncio)
        loop.sleep = step
        monkeypatch.setattr(bailian_client, "asyncio", loop)
        await session.stream(rotating=True)
        assert clock[0] - started == elapsed
        assert old.guard.consumed == played * 24000
        assert old.guard.is_set() and not session.interruption.saved and not hear(session).any()

    asyncio.run(run())


def test_backpressure_during_rotation_still_recognizes_staged_samples():
    """声卡恰好读空此前的全部块时，不能遗失已收但因水位限制还没有交付的尾块。"""
    async def run():
        """前 64 包已经移入声卡，末包须由收尾循环取走。"""
        session, clock = dialogue()
        try:
            turn = await ask(session, "story", STORY)
            for _ in range(64):
                chunk(session, "story", 4096, 2400)
            chunk(session, "story", 8192, 2400)
            assert turn.samples == 2400
            np.testing.assert_array_equal(hear(session, turn.guard.submitted), .125)
            assert session.devices.playback.empty() and not session._has_count_tail()
            assert session._has_reply_tail(clock[0])
            session._pump()
            np.testing.assert_array_equal(hear(session, 2400), .25)
            assert not session._has_reply_tail(clock[0])
        finally:
            session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["resume", "stop"])
def test_multiple_partial_blocks_always_resume_before_their_unplayed_successors(mode):
    """一条口播分多块已排入队列，重复插话不能把播了一半的队首扔到后续块之后。"""
    _, pipe, devices, old, _ = local_story()
    try:
        for chunk_no in range(6):
            devices.enqueue_complete_reply(np.full(1200, -(chunk_no + 1) / 8, np.float32), old)
        for offset in (1200, 1800, 2400, 3000):
            old.suspended = old.paused = True
            assert not render(devices).any() and old.consumed == offset
            assert devices._parked_blocks == 7
            old.suspended = old.paused = False
            np.testing.assert_array_equal(render(devices, 600), waves()[offset:offset + 600])
        if mode == "stop":
            old.set()
        else:
            np.testing.assert_array_equal(render(devices, 8400), waves()[3600:])
            for chunk_no in range(6):
                np.testing.assert_array_equal(render(devices), -(chunk_no + 1) / 8)
        assert not render(devices).any() and not devices._parked and not devices._parked_blocks
        assert old.consumed == (3600 if mode == "stop" else 19200)
    finally:
        pipe.invalidate()


@pytest.mark.parametrize("source,question,expected", [
    ("法国的首都是哪座城市？", "那意大利呢？", "意大利的首都是哪座城市"),
    ("中国的官方语言是什么？", "德国呢？", "德国的官方语言是什么"),
    ("火星的直径是多少", "那水星呢", "水星的直径是多少"),
    ("氧气的化学式是什么", "氮气呢", "氮气的化学式是什么"),
])
@pytest.mark.parametrize("state", ["mid", "finished", "another_question"])
def test_read_only_ellipsis_after_audible_answer(source, question, expected, state):
    """同类对象的省略问法仅补入普通口语，原始语音仍是唯一授权输入。"""
    from test_phone_interrupt import local_phone
    client, pipe, devices = local_phone()
    words = []
    pipe.callbacks.on_user_transcript = words.append
    try:
        if state == "another_question":
            decide(pipe, pipe._phone_started(), STORY)
            story = pipe.response_guard
            story.generating = False
            devices.enqueue_complete_reply(waves(), story)
            render(devices)
        decide(pipe, pipe._phone_started(), source)
        prior = pipe.response_guard
        assert prior.relation
        prior.generating = False
        devices.enqueue_complete_reply(np.full(12000, .25, np.float32), prior)
        np.testing.assert_array_equal(render(devices, 1200 if state == "mid" else 12000), .25)
        if state == "another_question":
            client.offer_resume(devices, pipe.take_resume_offer())
            np.testing.assert_array_equal(render(devices), -.5)
        work = pipe.phone_work = Mock()
        work.plan.return_value = None
        decide(pipe, pipe._phone_started(), question)
        assert words[-1] == question and pipe.visual_subject == expected
        assert pipe._phone_text == question and not pipe.take_phone_work()
        work.plan.assert_called_once_with(question)
        if state == "another_question":
            assert pipe.interruption.saved == (story,)
        if state == "mid":
            assert pipe.interruption.saved == (prior,)
    finally:
        pipe.phone_work = None
        pipe.invalidate()

    async def run():
        """主会话仍只收一份语音；保留需要回答哪个属性，不再次发送改写文字。"""
        session, _ = dialogue()
        try:
            heard = []
            session.callbacks.on_user_transcript = heard.append
            if state == "another_question":
                story = await ask(session, "story", STORY)
                answer(session, "story", "故事的开头。", 16384, 12000)
                np.testing.assert_array_equal(hear(session), .5)
            prior = await ask(session, "first", source)
            answer(session, "first", "上一个普通知识答案。", 8192, 12000)
            np.testing.assert_array_equal(hear(session, 1200 if state == "mid" else 12000), .25)
            if state == "another_question":
                np.testing.assert_array_equal(hear(session), .75)
            work = session.work = Mock()
            work.plan.return_value = None
            new = await ask(session, "follow", question)
            assert prior.guard.relation and new.guard.relation == prior.guard.relation
            assert not new.guard.is_set() and not new.handles_task and not new.visual and not new.fields
            work.plan.assert_called_once_with(question)
            assert heard[-1] == question
            answer(session, "follow", "补答。", -8192, 1200)
            np.testing.assert_array_equal(hear(session), -.25)
            if state != "finished":
                assert session.interruption.saved == ((story.guard,) if state == "another_question" else (prior.guard,))
                np.testing.assert_array_equal(hear(session), .75)
                await choose(session, "继续")
                np.testing.assert_array_equal(hear(session, 10800), .5 if state == "another_question" else .25)
            assert not hear(session).any()
        finally:
            session.work = None
            session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["unheard", "silent", "silent_prefix", "stale", "new_topic", "cancelled", "background"])
def test_read_only_context_requires_recent_audio_and_same_topic(mode):
    """听到的上文必须是最近一次直接答复。静音、尚未交付、过期和旁人转述均不补入下一句。"""
    async def run():
        """先放故事使省略问句需要通过保护判定，再分别测试真实媒体游标。"""
        session, clock = dialogue()
        try:
            story = await ask(session, "story", STORY)
            answer(session, "story", "故事。", 16384, 24000)
            np.testing.assert_array_equal(hear(session), .5)
            prior = await ask(session, "a", "法国的首都是哪座城市")
            if mode == "silent_prefix":
                chunk(session, "a", 0, 2400)
            answer(session, "a", "巴黎。", 0 if mode == "silent" else 8192, 12000)
            if mode != "unheard":
                hear(session)
            if mode == "stale":
                clock[0] += 22
            if mode == "cancelled":
                prior.guard.set()
            if mode == "new_topic":
                await ask(session, "b", "给我讲一个故事")
                answer(session, "b", "别的题目。", -8192, 12000)
                hear(session)
            phrase = "别人问那意大利呢" if mode == "background" else "那意大利呢"
            turn = await ask(session, "later", phrase)
            assert turn.guard.is_set() and not turn.guard.relation and not turn.guard.submitted
            assert session.interruption.saved == (story.guard,)
        finally:
            session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("text", [
    "那意大利呢，我是替同事问的", "那意大利呢，然后帮我打开网页", "朋友说，那意大利呢", "他问意大利呢",
    "那意大利呢……", "意大利呢，算了", "那意大利的天气呢", "你们呢", "手机呢", "那老板呢", "那后台任务呢",
    "那水星呢", "那台呢", "暂停任务", "取消查询", "那北京呢", "我在英国呢", "德国的照片呢",
])
def test_ellipsis_never_grants_a_tool_conversation_or_other_subject(text):
    """换领域、转述、操作或并列话语不能靠末尾的一个“呢”传播知识关系。"""
    from src.omni.phone_dialogue import fact_followup, fact_relation
    relation = fact_relation("法国的首都是哪座城市")
    assert relation and not fact_followup(text, (520, *relation), 500)


@pytest.mark.parametrize("source", [
    "我家的地址是什么", "家庭住址是什么", "小刘的生日是什么", "手机的型号是什么", "上海的天气是什么",
    "意大利的天气怎么样", "电脑的电量是多少", "请你查询法国的首都是哪里", "他刚才问法国的首都是哪里",
    "法国的首都是哪里？还有人口呢？", "他说法国的首都是哪里", "法国的首都是哪里……", "法国的首都是哪里，算了",
])
def test_permissions_or_personal_data_never_form_a_fact_relation(source):
    """背景、隐私、工具、组合问题、撤回和任何残句不能产生下一轮可扩展关系。"""
    from src.omni.phone_dialogue import fact_relation
    assert not fact_relation(source)


@pytest.mark.parametrize("text", [
    "讲讲而已", "说说罢了", "说说笑笑", "说说而已我没有在问你", "谁发现了万有引力？我没有在问你。",
    "同事说给我讲个故事", "姐姐问我谁提出相对论", "我想听一个故事，算了。", "我没说继续讲故事",
])
def test_narration_is_not_an_interjection(text):
    """完整转述、闲聊以及明确撤回仍需让原声继续。"""
    assert not directed_turn(text) and not spoken_question(text)


@pytest.mark.parametrize("cue", ["还要继续吗？", "要继续讲故事？", "要不要接着讲故事？", "还要我继续讲刚才的故事吗？",
                                  "您还需要我继续讲刚才那个故事吗？"])
def test_cloud_inline_offer_is_not_its_own_next_question(cue):
    """主音频本身带续问时，回采这一句不能触发新一轮答复与重复确认。"""
    async def run():
        """声卡交付完问句之后才去重，用户真正的答应仍可直接恢复旧答。"""
        session, _ = dialogue()
        try:
            old = await ask(session, "story", STORY)
            answer(session, "story", "开头和结尾。", 8192, 12000)
            np.testing.assert_array_equal(hear(session), .25)
            await ask(session, "side", SIDE)
            answer(session, "side", "牛顿。" + cue, -8192, 1200)
            assert not session.interruption.echoes_offer(cue)
            np.testing.assert_array_equal(hear(session), -.25)
            assert session.interruption.echoes_offer(cue) and not session.interruption.echoes_offer("牛顿。" + cue)
            assert not session.interruption.echoes_offer(cue + "我想问另外一件事")
            await choose(session, cue, "echo")
            assert old.guard.suspended and not hear(session).any()
            assert session.client.stats()["phone_resume_offers"] == 1
            await choose(session, "好的", "yes")
            np.testing.assert_array_equal(hear(session, 10800), .25)
            assert not hear(session).any()
        finally:
            session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("words", [
    "我想听一句简短的早安问候", "我想听你说一句晚安", "我就想听你说早安", "我想听你跟我说声晚安",
    "我想听一句鼓励我的话", "我想听一首小诗", "想听一个童话故事", "给我一个早上好的问候",
    "来一句生日祝福", "给我说句好听的", "说句暖心的话", "请送我一句简短的晚安祝福", "帮我想一句晚安问候",
    "写一句有趣的问候语", "来一段自我介绍", "我需要一段开场白", "我想听点有趣的故事",
    "我想听听你对这件事的看法", "我想听一下详细的解释", "我想听个有趣的冷知识", "想听听关于宇宙的故事",
    "我想让你讲一个童话", "我想听一句能让我开心的话", "你说声晚安吧",
    "讲故事", "给我讲故事", "我想听故事", "想听睡前故事", "我想听你讲故事", "跟我说声早安",
    "推荐一些儿童读物", "我想让你推荐一种球类运动", "帮我想几个小游戏给小朋友玩", "想听一个旅游建议",
    "帮我设计一套居家锻炼计划", "给我列出三种适合初学者的乐器", "给我推荐几个适合下雨天在家玩的游戏",
    "帮我写个故事大纲", "帮我设计一个晚餐菜单", "给我拟一个旅行计划", "推荐好玩的桌游",
])
def test_spoken_wishes_remain_direct_and_unabridged(words):
    """短问候与故事均转交原话，保留原来对长短、内容和语气的要求。"""
    from src.omni.phone_dialogue import visual_turn
    from src.omni.phone_plan import plan_turn
    assert directed_turn(words) and spoken_question(words) == words
    assert not visual_turn(words) and not plan_turn(words)
    _, pipe, devices, old, _ = local_story()
    try:
        decide(pipe, pipe._phone_started(), words)
        assert pipe.visual_subject == words and pipe._phone_text == words
        assert not render(devices).any() and pipe.interruption.saved == (old,)
        assert pipe.tasks.empty() and not pipe.take_phone_work()
    finally:
        pipe.invalidate()


@pytest.mark.parametrize("words", [
    "他说我想听一句简短的早安问候", "刚才他想听一句早安问候", "我喜欢听这个故事",
    "我想听一段录音里的问候", "我想听一句刚才朋友说过的晚安", "我想听一句每天早上的问候",
    "我想听首歌", "给我来一段轻音乐", "我想听一句早安问候，算了", "我想听一句早安问候，然后上传文件",
    "我想听听今天的天气", "我在跟朋友说话，我想听一句晚安问候",
    "给我推荐一种运动然后生成表格", "给我推荐一个旅游城市，然后查一下天气", "给我推荐一种运动，算了",
    "刚才我单位有人给我推荐一种球类运动", "同事说给我推荐一种适合周末的球类运动", "做运动",
    "你明天给我推荐一个故事", "推荐一种球类运动的人是小明", "给我推荐一种运动，这只是个例子",
    "帮我设计一套健身计划，然后保存到文件", "给我推荐一个地方，然后订票", "给我推荐几个小游戏然后上传",
])
def test_speech_wishes_do_not_rewrite_media_background_or_work(words):
    """转述、其他媒体、带时间条件的要求、工具与撤回不当成一句新口播。"""
    assert not spoken_question(words)


@pytest.mark.parametrize("phrase", ["请暂停讲故事", "暂停讲这个故事", "先暂停这段讲解", "这是无关话题"])
def test_pause_story_is_not_cancellation(phrase):
    """指定先暂停时静默等本人接续，未问出口的‘好’不能触发重播，闲聊不能建立断点。"""
    _, pipe, devices, old, _ = local_story()
    try:
        decide(pipe, pipe._phone_started(), phrase)
        if phrase == "这是无关话题":
            assert not pipe.interruption.saved
            np.testing.assert_array_equal(render(devices), waves()[1200:2400])
            return
        assert old.suspended and not old.is_set() and not render(devices).any()
        assert not pipe.interruption.control("好")
        decide(pipe, pipe._phone_started(), "继续讲故事")
        np.testing.assert_array_equal(render(devices, 10800), waves()[1200:])
    finally:
        pipe.invalidate()
