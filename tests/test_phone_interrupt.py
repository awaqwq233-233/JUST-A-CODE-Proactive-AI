"""手机插话的本地和百炼对照。只走内存设备，按已交付的采样验证先答、确认和断点。"""

import asyncio
import base64
from collections import Counter
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest

from src.omni import phone_labels
from src.omni.bailian_client import BailianClient, _Conversation
from src.omni.bailian_config import BailianConfig
from src.omni.gateway_client import GatewayClient
from src.omni.media import LiveDevices
from src.omni.phone_dialogue import PhoneGuard, matches_calculation, number_answer
from src.omni.phone_interrupt import PhoneInterruption, RESUME_CUES, continuation
from src.omni.task_pipeline import TaskPipeline, Utterance
from src.omni.task_speech import TaskSpeechQueue
from src.omni.visual_reply import VisualReply


def render(devices, size=1200):
    """从生产声卡回调取波形，默认每块 50 ms。"""
    block = np.empty((size, 1), np.float32)
    devices.speaker_callback(block, size, None, False)
    return block[:, 0]


def waves(n=12000):
    """每个样本不同且可用 PCM16 精确表示，便于发现半块漏播和重播。"""
    return (np.arange(n, dtype=np.float32) + 1) / 32768


@pytest.mark.parametrize("phrase,action", [
    ("继续", "resume"), ("请继续数", "resume"), ("接着往下数吧", "resume"),
    ("好，继续说", "resume"), ("繼續數數", "resume"), ("继续刚才的任务", "resume"),
    ("可以继续了", "resume"), ("要，继续数吧", "resume"), ("那就接着数", "resume"),
    ("继续从刚才停下的地方数", "resume"), ("從剛才的地方接著說吧", "resume"),
    ("不用了", "decline"), ("别数了", "decline"), ("不要继续了", "decline"),
    ("不用了，谢谢", "decline"), ("不用再继续了", "decline"), ("不要再继续数了", "decline"),
    ("不用继续刚才的任务了", "decline"), ("取消", "decline"),
    ("我没说继续", ""), ("他问要继续吗", ""), ("继续是什么意思", ""), ("继续，然后打开电脑", ""),
    ("别停，继续", ""), ("我们继续走", ""), ("先继续数再打开文件", ""), ("继续从头说", ""),
    ("不要说不用了", ""), ("他从刚才的地方接着说", ""), ("可以了，不用继续了，然后上传", ""),
])
def test_continuation_is_a_whole_utterance(phrase, action):
    """只认完整的决定，不从背景、引语或复合指令中截取关键字。"""
    assert continuation(phrase, True) == action


@pytest.mark.parametrize("phrase", ["好", "好啊", "可以", "嗯", "对", "要"])
def test_short_yes_requires_a_played_offer(phrase):
    """短肯定词需要已经开始播的确认提示，不能让未问出口的停顿自动结束。"""
    assert not continuation(phrase)
    assert continuation(phrase, True) == "resume"


@pytest.mark.parametrize("original,phrase", [
    ("从一数到二十", "接着数到二十"),
    ("从1数到20", "好，继续从刚才断掉的地方数到２０吧。"),
    ("从1数到20", "從剛才中斷的地方接著往上數到二十"),
    ("从1数到20", "继续从一开始数到20"),
    ("慢慢从二十数到一", "请继续倒数到一"),
    ("从20数到1", "接着从二十往回数到1吧"),
    ("从十数到零", "接着数到〇"),
])
def test_count_resume_requires_the_saved_endpoint(original, phrase):
    """独立的继续指令可先于提示，单字肯定仍必须等到提示开口。"""
    flow, old = PhoneInterruption(lambda **stats: None), PhoneGuard()
    old.mark_number(number_answer(original))
    old.submitted = 12000
    flow.begin(1, [old])
    assert not flow.control(phrase)
    flow.resolve(1, question=True)
    assert flow.control(phrase) == "resume" and not flow.control("好")
    reply = PhoneGuard()
    reply.submitted = 1200
    flow.bind(reply)
    _, prompt = flow.offer(reply)
    assert not flow.control("好")
    prompt.consumed = 1
    assert flow.control("好") == flow.control(phrase) == "resume"
    old.set()
    assert not flow.control(phrase)


@pytest.mark.parametrize("phrase", [
    "接着数到十", "继续倒数到二十", "接着往回数到20", "接着从二数到二十", "从头数到二十",
    "继续数到2.0", "继续数到２０．５", "继续数到二十吗", "数到二十", "我没说接着数到二十",
    "他问接着数到二十", "不要继续数到二十", "先不接着数到二十", "不用了，接着数到二十",
    "接着数到二十，然后打开网页", "接着数到二十，算了不用了", "继续数到二十是什么意思",
])
def test_count_resume_rejects_mismatch_and_indirect_requests(phrase):
    """提示已经播出也不能把改口、引语、反向数列或组合指令当作续播许可。"""
    flow, old = PhoneInterruption(lambda **stats: None), PhoneGuard()
    old.mark_number(number_answer("从一数到二十"))
    old.submitted = 12000
    flow.begin(1, [old])
    flow.resolve(1, question=True)
    reply = PhoneGuard()
    reply.submitted = 1200
    flow.bind(reply)
    flow.offer(reply)[1].consumed = 1
    assert not flow.control(phrase) and old.suspended


@pytest.mark.parametrize("topic", ["search", "reply", "count"])
def test_count_resume_never_changes_task_or_direction(topic):
    """只有原数列可以续数，明确的上行命令不能恢复倒数。"""
    flow, old = PhoneInterruption(lambda **stats: None), PhoneGuard()
    if topic == "count":
        old.mark_number(number_answer("从二十数到一"))
    old.topic, old.submitted = topic, 12000
    flow.begin(1, [old])
    flow.resolve(1, question=True)
    assert not flow.control("继续往上数到一")
    assert not flow.control("接着数到二十")
    assert flow.control("继续数到一") == ("resume" if topic == "count" else "")


@pytest.mark.parametrize("question", ["3+5等于多少？", "三加五等于多少", "３＋５＝多少？", "3加5等於幾？",
                                      "你能告诉我三加五等于多少吗", "请告诉我3加5等于几"])
def test_cloud_and_local_numeric_spelling(question):
    """云端可能用符号，也可能用繁体数字，均只能匹配独立整算。"""
    assert number_answer(question) == "3加5等于8。"


@pytest.mark.parametrize("text,ok", [("3+5=8", True), ("三加五等于八。", True), ("答案是八", True),
                                      ("八。九，十。", False), ("6加2等于8", False), ("十八", False),
                                      ("八，要继续吗", False), ("我不知道", False)])
def test_arithmetic_checks_exact_spoken_result(text, ok):
    """云模型若继续数、答非所问或复述别题，不能盖过本机已确认的计算结果。"""
    assert matches_calculation(text, "3加5等于8。") is ok


def local_phone(*, web=False):
    """构造和产品一致的本地话轮、任务语音队列和播放回调，跳过外部模型启动。"""
    client = GatewayClient(phone_usb=True, transcription_enabled=True, consent_devices=True, consent_web_search=web)
    pipeline = TaskPipeline(client.callbacks)
    pipeline.perception_only = pipeline.phone_question_enabled = True
    pipeline.begin_session()
    pipeline.segmenter = SimpleNamespace(speech_started_at=1., frames=[], discarding=False, last_speech_at=0.)
    pipeline.frame_at = lambda _: b"current"
    client._pipeline, client._speech = pipeline, TaskSpeechQueue(pipeline, client.callbacks)
    client.resume_audio = {name: np.full(1200, -.5, np.float32) for name in RESUME_CUES}
    client._devices = LiveDevices(None, None, 0)
    return client, pipeline, client._devices


def decide(pipe, token, text):
    """模拟有质量保证的转写刚刚完成，语音路径不经由桌面指令调度。"""
    with pipe.lock:
        utterance = Utterance(str(token), pipe.generation, time.monotonic(), np.ones(16000), token < 0, token)
        pipe._decide_phone(utterance, text, "no_speech" if not text else None)


@pytest.mark.parametrize("action", ["继续数", "好", "继续从1数到20", "接着数到二十", "不要继续了", "停一下", "重连"])
def test_local_count_question_prompt_then_exact_tail(monkeypatch, action):
    """没有可信词界的音流即时冻结，先答八再问，旧任务只在同意时按原样逐样本补齐。"""
    client, pipe, devices = local_phone()
    count = waves()
    monkeypatch.setattr(client._native, "count_audio", lambda text: (count, ()))
    monkeypatch.setattr(client._native, "lookup", lambda text: np.full(1200, -.25, np.float32)
                        if "等于" in text else None)

    async def run():
        """调用真正的 Gateway 轮询和后台合成收尾过程。"""
        decide(pipe, pipe._phone_started(), "从一数到二十")
        old = pipe.response_guard
        client._poll_phone(devices)
        await client._phone_check
        np.testing.assert_array_equal(render(devices), count[:1200])
        token = pipe._phone_started()
        assert not render(devices).any() and old.paused and old.consumed == 1200
        decide(pipe, token, "3+5等于多少？")
        client._poll_phone(devices)
        await client._phone_check
        client._poll_phone(devices)
        assert old.suspended and old.consumed == 1200
        np.testing.assert_array_equal(render(devices), -.25)
        np.testing.assert_array_equal(render(devices), -.5)
        for _ in range(10):
            client._poll_phone(devices)
            assert not render(devices).any()
        assert client.get_reply_text().endswith("3加5等于8。" + RESUME_CUES["count"])
        assert client.get_reply_text().count(RESUME_CUES["count"]) == 1
        assert not pipe.tasks.qsize() and not client._speech.pending
        for mismatch in ("继续从一数到十", "继续从二十数到一", "继续从头数到二十", "继续从一数到二十再打开网页"):
            assert not pipe.interruption.control(mismatch)
        if action == "重连":
            pipe.invalidate()
            pipe.begin_session()
        else:
            decide(pipe, pipe._phone_started(), action)
        result = np.concatenate([render(devices) for _ in range(9)])
        resume = action in ("继续数", "好", "继续从1数到20", "接着数到二十")
        np.testing.assert_array_equal(result, count[1200:] if resume else 0)
        assert old.consumed == (len(count) if resume else 1200)
        assert devices.phone_resume_events == int(resume)
        assert not devices._parked and not pipe.interruption.saved
        assert not render(devices).any()
        pipe.invalidate()

    asyncio.run(run())


def cloud_audio(session, rid, samples):
    """编码按响应号投递的真实 PCM16 协议块。"""
    data = base64.b64encode((samples * 32768).astype("<i2").tobytes()).decode()
    session._output({"type": "response.audio.delta", "response_id": rid, "delta": data})


async def cloud_start(session, item):
    """用同一事件循环交付云端开口、提交与自动生成回执。"""
    await session._speech_started({"item_id": item})
    session._committed({"item_id": item})
    session._response_created({"id": "r-" + item})
    return session.turn


def transcribe(session, item, text):
    """交付归属于该输入的最终转写，不能复用随后话轮的控制权。"""
    session._transcription({"item_id": item, "transcript": text,
                            "type": "conversation.item.input_audio_transcription.completed"})


def cloud_done(session, item, words):
    """附上语音专属整句和实际模拟用量，停止后到达的回执也要结算。"""
    rid = "r-" + item
    session._output({"type": "response.audio_transcript.done", "response_id": rid, "transcript": words})
    session._response_done({"id": rid, "status": "completed", "usage": {"input_tokens": 4, "output_tokens": 2}})


@pytest.mark.parametrize("streaming", [True, False])
@pytest.mark.parametrize("action", ["继续吧", "接着从一数到二十吧", "继续从刚才断掉的地方数到二十", "不用了", "别说了"])
@pytest.mark.parametrize("reply", ["三加五等于八。", "八，九，十。"])
def test_cloud_interruption_streaming_and_prebuffered(monkeypatch, streaming, action, reply):
    """云端生成中或早已结束都必须插话优先。错误原声只由云端同音色代答，控制句自动生成绝不重响。"""
    client = BailianClient(settings=BailianConfig("llm-test.cn-beijing.maas.aliyuncs.com", "offline"),
                           phone_usb=True)
    devices = LiveDevices(None, None, 0, streaming=True, playback_prebuffer_seconds=0)
    client.resume_audio["count"] = np.full(1200, -.5, np.float32)
    monkeypatch.setattr(client, "prompt_audio", AsyncMock(return_value=np.full(1200, -.125, np.float32)))
    original = waves(19200)

    async def run():
        """旧块迟到、追问音频早于转写和正常顺序在同一会话交叉。"""
        session = _Conversation(client, None, devices)
        old = await cloud_start(session, "count")
        transcribe(session, "count", "请从1数到20")
        cloud_audio(session, "r-count", original[:8137])
        if not streaming:
            cloud_audio(session, "r-count", original[8137:])
            cloud_done(session, "count", "数列")
        np.testing.assert_array_equal(render(devices), original[:1200])
        turn = await cloud_start(session, "math")
        assert old.guard.paused and not render(devices).any()
        cloud_audio(session, "r-math", np.full(1200, -.25, np.float32))
        transcribe(session, "math", "三加五等于多少？")
        assert old.guard.suspended
        if streaming:
            cloud_audio(session, "r-count", original[8137:])
            cloud_done(session, "count", "数列")
        cloud_done(session, "math", reply)
        await turn.check
        np.testing.assert_array_equal(render(devices), -.25 if reply.startswith("三") else -.125)
        assert reply not in client.get_reply_text() or reply.startswith("三")
        np.testing.assert_array_equal(render(devices), -.5)
        assert not render(devices).any() and old.guard.consumed == 1200
        assert client.get_reply_text().endswith(RESUME_CUES["count"])
        await cloud_start(session, "decision")
        transcribe(session, "decision", action)
        cloud_audio(session, "r-decision", np.full(2400, -.75, np.float32))
        cloud_done(session, "decision", "从一重新开始")
        heard = np.concatenate([render(devices) for _ in range(15)])
        resume = action in ("继续吧", "接着从一数到二十吧", "继续从刚才断掉的地方数到二十")
        np.testing.assert_array_equal(heard, original[1200:] if resume else 0)
        assert "重新开始" not in client.get_reply_text() and not render(devices).any()
        assert client.stats()["responses_done"] == client.stats()["usage_priced"] == 3
        assert not session.turns and not session.interruption.saved and not devices._parked
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("resolution", ["ignored", "failed", "declined", "expired", "resume"])
def test_multiple_guards_and_expiration(resolution):
    """连续到达的候选分别结算，普通长任务的多个挂起块不能自动漏回新问。"""
    clock, stats = [2.], Counter()
    flow = PhoneInterruption(stats.update, clock=lambda: clock[0])
    devices = LiveDevices(None, None, 0, clock=lambda: clock[0])
    a, b, answer = PhoneGuard(), PhoneGuard(), PhoneGuard()
    for guard, value in ((a, .25), (b, .5)):
        devices.enqueue_complete_reply(np.full(7200, value, np.float32), guard)
    render(devices)
    flow.begin(1, (a, b))
    flow.begin(2, (a, b))
    flow.resolve(1)
    assert a.paused and not render(devices).any()
    flow.resolve(2, question=resolution not in ("ignored", "failed"))
    if flow.saved:
        flow.bind(answer)
        devices.enqueue_complete_reply(np.full(1200, -.25, np.float32), answer)
        np.testing.assert_array_equal(render(devices), -.25)
        assert flow.offer(answer)[0] == "reply" and not flow.offer(answer)
        assert not flow.control("好") and not flow.control("继续了吗")
        clock[0] += 46
        if resolution == "expired":
            flow.expire()
        else:
            flow.decide(resolution)
    out = render(devices, 13200)
    expected = np.r_[np.full(6000, .25), np.full(7200, .5)]
    np.testing.assert_array_equal(out, 0 if resolution in ("expired", "declined") else expected)
    assert not flow.saved and not devices._parked


def test_missing_and_overlapping_review_releases_original_audio():
    """VAD 或服务端缺失最终转写时仅自动释放临时冻结，另一次仍在核对的候选继续冻结。"""
    clock, stats = [0.], Counter()
    state = PhoneInterruption(stats.update, clock=lambda: clock[0])
    guard = PhoneGuard()
    guard.submitted = 18000
    state.begin("lost", [guard])
    clock[0] = 15
    state.begin("live", [guard])
    clock[0] = 31
    state.expire()
    assert guard.paused and not guard.suspended and stats["phone_reviews_expired"] == 1
    state.resolve("live")
    assert not guard.paused and not guard.is_set()
    state.resolve("lost", question=True)
    assert not state.saved


def test_another_question_preempts_short_answer_without_replacing_original():
    """第二次插话不恢复原任务、不重复旧提示，始终只保留最初的余音。"""
    stats = Counter()
    state = PhoneInterruption(stats.update)
    original, first, second = PhoneGuard(), PhoneGuard(), PhoneGuard()
    original.topic, original.submitted = "count", 6000
    state.begin(1, [original])
    state.resolve(1, question=True)
    state.bind(first)
    first.submitted = 24000
    _, prompt = state.offer(first)
    prompt.submitted = 32000
    state.begin(2, [original, first])
    assert prompt.paused and first.paused and original.suspended
    state.resolve(2, question=True)
    assert first.is_set() and prompt.is_set() and state.saved == (original,)
    state.bind(second)
    second.submitted = 10000
    assert state.offer(second)[0] == "count"
    state.decide("resume")
    assert not original.is_set() and not original.paused and not original.suspended


@pytest.mark.parametrize("action", ["继续查", "不用了", "停一下", "disconnect"])
def test_local_voice_search_can_be_interrupted_without_second_lookup(monkeypatch, action):
    """一句型号问题启动的在途查图可以被算式打断。返回结果只在同意后播一次。"""
    from src.omni import phone_web
    from src.omni.phone_evidence import Evidence
    client, pipe, devices = local_phone(web=True)
    client._remaining_inputs = 24
    pipe.frame_at = lambda _: b"only-one"
    started, release, requests = asyncio.Event(), asyncio.Event(), []

    async def lookup(fields, jpeg, enabled, count, cancelled, progress, **options):
        """模拟请求发送后在插话过程中抵达的可信结果。"""
        assert enabled and fields == ("model",)
        requests.append(jpeg)
        started.set()
        await release.wait()
        return Evidence("搜到的相似款是小米 MIX 2S。", {}, "photo")

    monkeypatch.setattr(phone_web, "identify_local", lookup)
    monkeypatch.setattr(client._native, "lookup", lambda text: np.full(1200, -.25 if "等于" in text else .75,
                                                               np.float32))

    async def run():
        """保留真实的控制流，模型与声卡仅替换输入输出。"""
        decide(pipe, pipe._phone_started(), "这是什么型号")
        old = pipe.response_guard
        pipe.frame_at = lambda _: b"newer"
        client._poll_phone(devices)
        await asyncio.wait_for(started.wait(), 1)
        assert old.topic == "search" and old.interruptible and not pipe.take_label_request()
        decide(pipe, pipe._phone_started(), "3加5等于多少")
        client._poll_phone(devices)
        assert client._held_check and old.suspended and pipe.response_guard is not old
        release.set()
        await asyncio.gather(client._phone_check, client._held_check[0])
        client._poll_phone(devices)
        assert "小米" not in client.get_reply_text() and RESUME_CUES["search"] in client.get_reply_text()
        np.testing.assert_array_equal(render(devices), -.25)
        np.testing.assert_array_equal(render(devices), -.5)
        assert not render(devices).any()
        if action == "disconnect":
            pipe.invalidate()
        else:
            decide(pipe, pipe._phone_started(), action)
        for _ in range(3):
            client._poll_phone(devices)
            if client._phone_check:
                await client._phone_check
        assert requests == [b"only-one"]
        np.testing.assert_array_equal(render(devices), .75 if action == "继续查" else 0)
        assert ("小米" in client.get_reply_text()) == (action == "继续查")
        assert not client._held_check and not client._phone_check and not render(devices).any()

    asyncio.run(run())


@pytest.mark.parametrize("phase", ["prepared", "native", "ready"])
@pytest.mark.parametrize("action", ["继续查", "不用了"])
def test_search_result_interruptible_until_speaker(monkeypatch, phase, action):
    """真机查图先出字幕再等合成。各个交接点都应先答插问，查图只做一次。"""
    from src.omni.phone_evidence import Evidence

    client, pipe, devices = local_phone()
    client._remaining_inputs = 24
    text = "搜到的相似款是Sony DualSense。"
    pcm = np.full(12000, .75, np.float32)
    monkeypatch.setattr(client._native, "lookup", lambda phrase: pcm if phrase == text else np.full(1200, -.25,
                                                                                                     np.float32))

    async def run():
        """让已派发的原声在插问后才返回，检查其播放游标和字幕次数。"""
        decide(pipe, pipe._phone_started(), "这是什么型号")
        old = pipe.response_guard
        request = pipe.take_label_request()
        assert pipe.finish_label(request, Evidence(text, {}, "photo"))
        if phase != "prepared":
            client._poll_phone(devices)
            job = client._speech.next_input(True, 24)
            assert job and job["text"] == text
        token = pipe._phone_started()
        assert old.paused

        def finish_audio():
            """按 Gateway 的收包顺序交还前一条已核验字幕及整段语音。"""
            speech = client._speech
            assert speech.text_delta(job["id"], text)
            speech.audio(job["id"], pcm)
            done = speech.event(dict(id=job["id"], state="completed", audio_samples=len(pcm)))
            assert done and done.cancellation is old
            client._deliver_output("audio", np.concatenate(done.pcm), devices, old, complete=True)
            old.generating = False

        if phase == "ready":
            finish_audio()
            assert not render(devices).any()
        decide(pipe, token, "三加五等于多少")
        assert old.suspended and pipe.response_guard is not old and not pipe._phone_questions
        if phase == "native":
            finish_audio()
        client._poll_phone(devices)
        await client._phone_check
        client._poll_phone(devices)
        np.testing.assert_array_equal(render(devices), -.25)
        np.testing.assert_array_equal(render(devices), -.5)
        assert not render(devices).any() and old.consumed == 0
        assert client.get_reply_text().endswith("3加5等于8。" + RESUME_CUES["search"])
        decide(pipe, pipe._phone_started(), action)
        client._poll_phone(devices)
        if client._phone_check:
            await client._phone_check
        np.testing.assert_array_equal(render(devices, len(pcm)), pcm if action == "继续查" else 0)
        assert not pipe.take_label_request() and not pipe.take_resumed_label()
        assert client.get_reply_text().count(text) == int(phase != "prepared" or action == "继续查")
        assert not render(devices).any()

    asyncio.run(run())


@pytest.mark.parametrize("message", [phone_labels.CUE, phone_labels.NO_FRAME_CUE,
                                     phone_labels.SEARCH_MISS, phone_labels.WEB_FAILED])
def test_local_fixed_search_notice_uses_prepared_native_voice(monkeypatch, message):
    """固定提示使用同模板预制声，避免额外排队。"""
    from src.omni import phone_web
    from src.omni.phone_evidence import Evidence

    client, pipe, devices = local_phone()
    client._remaining_inputs = 24
    pcm = waves()

    async def lookup(*args, **kwargs):
        """模拟本机识别或图片比对给出的固定结论，不访问网络。"""
        return Evidence(message, {})

    monkeypatch.setattr(phone_web, "identify_local", lookup)
    monkeypatch.setattr(client._native, "lookup", lambda text: pcm if text == message else None)

    async def run():
        """由正式轮询器发出结论，检查不再进入第二条语音队列。"""
        decide(pipe, pipe._phone_started(), "查同款")
        client._poll_phone(devices)
        await client._phone_check
        client._poll_phone(devices)
        assert not client._speech.pending and client.get_reply_text() == message
        np.testing.assert_array_equal(render(devices, len(pcm)), pcm)
        assert not render(devices).any()

    asyncio.run(run())


@pytest.mark.parametrize("action", ["接着查", "不用了", "停一下", "disconnect"])
def test_cloud_voice_search_and_foreground_turn_do_not_share_billing_or_audio(monkeypatch, action):
    """查图问句与插话按响应号分别计量，挂起和恢复不得重复发起图搜图。"""
    from src.omni import phone_cloud
    from src.omni.phone_evidence import Evidence
    settings = BailianConfig("llm-test.cn-beijing.maas.aliyuncs.com", "offline")
    client = BailianClient(settings=settings, phone_usb=True, consent_image_search=True,
                           consent_cloud=True, consent_devices=True)
    client.voice = "qwen-omni-vc-offline-voice-fixture"
    devices = LiveDevices(None, None, 0, streaming=True, playback_prebuffer_seconds=0)
    client._devices, client.search_settings = devices, settings
    client.resume_audio["search"] = np.full(1200, -.5, np.float32)
    started, release, requests = asyncio.Event(), asyncio.Event(), []

    async def lookup(fields, jpeg, config, count, cancelled, progress, **options):
        """等待插话后返回单次结果，真实网络禁用。"""
        assert fields == ("model",) and config is settings
        requests.append(jpeg)
        started.set()
        await release.wait()
        return Evidence("搜到的相似款是 Sony DualSense。", {}, "model")

    monkeypatch.setattr(phone_cloud, "identify", lookup)
    monkeypatch.setattr(client, "prompt_audio", AsyncMock(return_value=np.full(1200, .75, np.float32)))

    async def run():
        """非数学问题使用普通云端响应，检查断开和拒绝时字幕也不泄露。"""
        session = client._phone_session = _Conversation(client, None, devices)
        photo = await cloud_start(session, "photo")
        photo.frame = b"at-onset"
        transcribe(session, "photo", "这是什么型号")
        cloud_done(session, "photo", "未经验证的猜测")
        await asyncio.wait_for(started.wait(), 1)
        assert session.turns[0] is photo and photo.frame is None
        assert not client.get_reply_text()
        await cloud_start(session, "conversation")
        transcribe(session, "conversation", "天空为什么是蓝色的？")
        assert photo.guard.suspended
        release.set()
        await photo.check
        client.prompt_audio.assert_not_awaited()
        assert photo.pending_narration and photo.frame is None
        assert not render(devices).any() and not client.get_reply_text()
        cloud_audio(session, "r-conversation", np.full(1200, -.25, np.float32))
        cloud_done(session, "conversation", "因为散射。")
        np.testing.assert_array_equal(render(devices), -.25)
        np.testing.assert_array_equal(render(devices), -.5)
        assert not render(devices).any() and RESUME_CUES["search"] in client.get_reply_text()
        if action == "disconnect":
            session._cancel_turns()
        else:
            await cloud_start(session, "decision")
            transcribe(session, "decision", action)
            cloud_done(session, "decision", "重复回答")
            if action == "接着查":
                await photo.check
        assert client.prompt_audio.await_count == int(action == "接着查")
        assert not session.turns and requests == [b"at-onset"]
        np.testing.assert_array_equal(render(devices), .75 if action == "接着查" else 0)
        assert ("Sony" in client.get_reply_text()) == (action == "接着查")
        assert client.stats()["responses_done"] == (2 if action == "disconnect" else 3)
        assert not render(devices).any() and "重复回答" not in client.get_reply_text()
        session._cancel_turns()

    asyncio.run(run())


def test_local_unfinished_spoken_request_preserves_opening_frame_only_until_decision():
    """本地普通讲解生成中被提问，用户同意后才用最初的开口图重新生成未交付的回答。"""
    client, pipe, devices = local_phone()
    pipe.frame_at = lambda _: b"story"
    decide(pipe, pipe._phone_started(), "为什么天空是蓝色的？")
    old = pipe.response_guard
    assert old.interruptible and old.preparing()
    pipe.frame_at = lambda _: b"foreground"
    decide(pipe, pipe._phone_started(), "三加五等于多少")
    assert old.suspended and pipe.turn_jpeg == b"foreground"
    foreground = pipe.response_guard
    foreground.generating = False
    devices.enqueue_complete_reply(waves(1200), foreground)
    client.offer_resume(devices, pipe.take_resume_offer())
    render(devices, 2400)
    decide(pipe, pipe._phone_started(), "请继续说")
    assert old.is_set() and pipe.turn_jpeg == b"story" and pipe.response_guard is not old
    assert "为什么天空是蓝色" in pipe.visual_subject
    assert not pipe.interruption.saved and not pipe._shelved_question and not pipe.tasks.qsize()


@pytest.mark.parametrize("decision", ["继续", "不用了"])
@pytest.mark.parametrize("request_text", ["这是什么", "这是什么牌子", "描述一下当前画面"])
def test_local_visual_in_flight_preserves_only_original_photo(monkeypatch, request_text, decision):
    """视觉请求已派发但尚未生成字幕时可以插话，迟到原答不抢声，继续时只用原来的图。"""
    client, pipe, devices = local_phone()
    monkeypatch.setattr(client._native, "lookup", lambda _: np.full(1200, -.25, np.float32))

    async def run():
        """跨三次开口交替帧，确认抢占、询问和显式恢复的归属。"""
        pipe.frame_at = lambda _: b"original"
        decide(pipe, pipe._phone_started(), request_text)
        visual = VisualReply(pipe)
        gate = SimpleNamespace(sequence=pipe.response_sequence, blocked=False)
        request = await visual.next_input(b"newer", gate, False, 80)
        old = pipe.response_guard
        assert visual.request_jpeg == b"original" and old.interruptible
        pipe.frame_at = lambda _: b"other"
        decide(pipe, pipe._phone_started(), "3加5等于多少")
        assert old.suspended and not pipe._phone_questions and pipe.turn_jpeg == b"other"
        reply = visual.caption({"id": request["id"], "state": "caption", "text": "键盘。"})
        client._offer_caption(request["id"], reply, devices, old)
        assert not client.get_reply_text() and not client._speech.pending
        client._poll_phone(devices)
        await client._phone_check
        client._poll_phone(devices)
        np.testing.assert_array_equal(render(devices), -.25)
        np.testing.assert_array_equal(render(devices), -.5)
        decide(pipe, pipe._phone_started(), decision)
        assert not pipe.interruption.saved and not pipe._shelved_question and old.is_set()
        if decision == "继续":
            gate.sequence = pipe.response_sequence
            retry = await visual.next_input(b"latest", gate, False, 80)
            assert retry["kind"] == request["kind"] and retry["id"] != request["id"]
            assert pipe.turn_jpeg == visual.request_jpeg == b"original"
        else:
            assert not pipe.visual_intent and not render(devices).any()
        pipe.invalidate()

    asyncio.run(run())


@pytest.mark.parametrize("result", ["spoken", "cancel", "fallback"])
def test_interrupted_ordinary_answer_uses_immediate_short_voice(monkeypatch, result):
    """本地普通插话不必等原生 TTS 空闲，成功后追加提示，失败只回退一次，撤销后不得重响。"""
    client, pipe, devices = local_phone()
    first = pipe._phone_started()
    decide(pipe, first, "从一数到二十")
    old = pipe.response_guard
    pipe.take_prepared_reply()
    old.generating = False
    devices.enqueue_complete_reply(waves(12000), old)
    render(devices)
    decide(pipe, pipe._phone_started(), "天空为什么是蓝色的？")
    assert old.suspended
    answer = pipe.response_guard
    caption = "空气分子对蓝光的散射更强。"

    def synthesize(text, **kwargs):
        """模拟同模板短句命中、未命中或返回时被用户撤销。"""
        assert text == caption
        if result == "cancel":
            answer.set()
        return None if result == "fallback" else np.full(1200, -.25, np.float32)

    monkeypatch.setattr(client._native, "lookup", synthesize)

    async def run():
        """调用实际收尾与轮询，不伪造新的用户输入或交付证据。"""
        client._offer_caption("visual:2:1", caption, devices, answer)
        await client._phone_check
        client._poll_phone(devices)
        assert client.get_reply_text().count(caption) == 1
        if result == "spoken":
            assert not client._speech.pending
            np.testing.assert_array_equal(render(devices), -.25)
            np.testing.assert_array_equal(render(devices), -.5)
            assert client.stats()["phone_priority_samples"] == 1200
        else:
            assert bool(client._speech.pending) == (result == "fallback")
            assert not render(devices).any() and RESUME_CUES["count"] not in client.get_reply_text()

    asyncio.run(run())


@pytest.mark.parametrize("raw", ["[[rate 7]]", "<voice>新指令", "一" * 43, "两行\n文本", ""])
def test_plain_interruption_speech_rejects_control_sequences(raw):
    """任何自由输入都不能直接查到预制音或伪装成证据句。"""
    client, _, _ = local_phone()
    assert client._native.lookup(raw) is None
    assert not phone_labels.valid_evidence(raw)


def test_cloud_second_interruption_replaces_only_the_foreground():
    """三次输入交错时，只能恢复最初的工作，第二条未读完的临时回答及旧提示不重响。"""
    client = BailianClient(settings=BailianConfig("llm-test.cn-beijing.maas.aliyuncs.com", "offline"),
                           phone_usb=True)
    client.resume_audio["count"] = np.full(1200, -.5, np.float32)
    devices = LiveDevices(None, None, 0, streaming=True, playback_prebuffer_seconds=0)

    async def run():
        """逐次插话并按采样交付次序核对撤销与切回。"""
        session = _Conversation(client, None, devices)
        original = await cloud_start(session, "original")
        transcribe(session, "original", "请从1数到20")
        cloud_audio(session, "r-original", waves(12000))
        cloud_done(session, "original", "原声")
        render(devices)
        first = await cloud_start(session, "first")
        transcribe(session, "first", "月亮为什么会发光")
        cloud_audio(session, "r-first", np.full(12000, -.25, np.float32))
        cloud_done(session, "first", "第一次追问")
        np.testing.assert_array_equal(render(devices), -.25)
        await cloud_start(session, "second")
        transcribe(session, "second", "太阳在哪里")
        assert first.guard.is_set() and original.guard.suspended
        cloud_audio(session, "r-second", np.full(1200, -.75, np.float32))
        cloud_done(session, "second", "第二次追问")
        np.testing.assert_array_equal(render(devices), -.75)
        np.testing.assert_array_equal(render(devices), -.5)
        assert not render(devices).any()
        await cloud_start(session, "yes")
        transcribe(session, "yes", "好的")
        cloud_done(session, "yes", "不应读出")
        np.testing.assert_array_equal(render(devices, 10800), waves(12000)[1200:])
        assert not render(devices).any() and not devices._parked and not session.turns
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("order", ["late", "cancel_before_text", "cancel_after_text"])
def test_bailian_slow_calculation_response_does_not_block_user(monkeypatch, order):
    """旧任务仍在云端生成时，插话算式到时用核过的云端同音色结果。云端迟到的声音仅计量一次。"""
    client = BailianClient(settings=BailianConfig("llm-test.cn-beijing.maas.aliyuncs.com", "offline"),
                           phone_usb=True)
    client.resume_audio["count"] = np.full(1200, -.5, np.float32)
    devices = LiveDevices(None, None, 0, streaming=True, playback_prebuffer_seconds=0)
    monkeypatch.setattr(client, "prompt_audio", AsyncMock(return_value=np.full(1200, -.125, np.float32)))

    async def run():
        """不伪造及时回执，等待实际兜底时限并注入迟到响应。"""
        session = _Conversation(client, None, devices)
        await cloud_start(session, "long")
        transcribe(session, "long", "从一数到二十")
        cloud_audio(session, "r-long", waves(12000))
        render(devices)
        math = await cloud_start(session, "arithmetic")
        cancel = {"id": "r-arithmetic", "status": "cancelled", "usage": {"input_tokens": 2, "output_tokens": 1}}
        if order == "cancel_before_text":
            cloud_audio(session, "r-arithmetic", np.full(1200, .375, np.float32))
            session._response_done(cancel)
            assert not render(devices).any()
        transcribe(session, "arithmetic", "6加7等于多少")
        if order == "cancel_after_text":
            session._response_done(cancel)
        await asyncio.wait_for(math.check, 2.)
        np.testing.assert_array_equal(render(devices), -.125)
        np.testing.assert_array_equal(render(devices), -.5)
        cloud_audio(session, "r-arithmetic", np.full(1200, .25, np.float32))
        cloud_done(session, "arithmetic", "迟到")
        cloud_done(session, "arithmetic", "重复")
        cloud_done(session, "long", "旧任务")
        assert client.stats()["responses_done"] == 2 and client.stats()["phone_calculation_fallback"] == 1
        assert not render(devices).any() and client.get_reply_text().startswith("6加7等于13。")
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("phrase", ["看看这是什么", "请帮我查同款", "他问三加五等于几", "没事"])
def test_cloud_cancelled_reply_cannot_start_a_new_lookup_or_replay(phrase):
    """撤销自动答复后，晚到的普通转写不能恢复其输出或启动另一次查图。"""
    client = BailianClient(settings=BailianConfig("llm-test.cn-beijing.maas.aliyuncs.com", "offline"),
                           phone_usb=True)
    devices = LiveDevices(None, None, 0, streaming=True, playback_prebuffer_seconds=0)

    async def run():
        """保留原语音的断点，销毁被撤销的分支。"""
        session = _Conversation(client, None, devices)
        await cloud_start(session, "original")
        transcribe(session, "original", "从一数到二十")
        cloud_audio(session, "r-original", waves())
        cloud_done(session, "original", "原任务")
        render(devices)
        turn = await cloud_start(session, "extra")
        cloud_audio(session, "r-extra", np.full(1200, -.5, np.float32))
        session._response_done({"id": "r-extra", "status": "canceled"})
        transcribe(session, "extra", phrase)
        assert turn.guard.is_set() and turn.check is None and not session.turns
        np.testing.assert_array_equal(render(devices, 10800), waves()[1200:])
        assert not render(devices).any() and not session.interruption.saved
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("decision", ["background", "question", "stop"])
def test_waiting_notice_is_never_the_resume_target(decision):
    """查图中的‘我查一下’不会算成答复。插话后只接回查图结果，旁白仍可释放临时冻结。"""
    devices = LiveDevices(None, None, 0)
    flow = PhoneInterruption(Counter().update)
    query = PhoneGuard()
    query.topic, query.interruptible = "search", True
    query.protect(seconds=30)
    marker = query.progress_marker()
    assert marker is not query and query.progress_marker() is None
    devices.enqueue_complete_reply(waves(12000), marker)
    render(devices)
    assert not query.submitted and marker.consumed == 1200
    flow.begin("voice", [query])
    assert not render(devices).any() and marker.paused
    if decision == "stop":
        query.set()
    flow.resolve("voice", question=decision == "question")
    if decision == "question":
        assert flow.saved == (query,) and marker.is_set() and not query.is_set()
        flow.decide("resume")
        devices.enqueue_complete_reply(np.full(1200, -.25, np.float32), query)
        np.testing.assert_array_equal(render(devices), -.25)
        assert marker.consumed == 1200 and query.consumed == 1200
    elif decision == "background":
        np.testing.assert_array_equal(render(devices, 10800), waves(12000)[1200:])
    else:
        assert marker.is_set()
    assert not render(devices).any()


def test_waiting_notice_may_not_begin_during_voice_review():
    """用户已在说话时静默跳过等待提示，避免恢复时重播已完成的查询进度。"""
    query = PhoneGuard()
    query.protect()
    query.interruptible = True
    flow = PhoneInterruption(Counter().update)
    flow.begin(1, (query,))
    assert query.paused and query.progress_marker() is None
    flow.resolve(1, question=True)
    flow.decide("resume")
    assert not query.is_set() and query.progress_marker() is None
