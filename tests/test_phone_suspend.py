"""本地手机插话在领取请求和原声缓存交接时的边界，只用内存播放和合成回执。"""

import asyncio
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from src.omni import phone_web
from src.omni.gateway_client import GatewayClient
from src.omni.media import LiveDevices
from src.omni.phone_dialogue import number_answer
from src.omni.phone_evidence import Evidence
from src.omni.phone_interrupt import RESUME_CUES
from src.omni.phone_labels import SEARCH_MISS
from src.omni.task_pipeline import TaskPipeline, Utterance
from src.omni.task_speech import TaskSpeechQueue

COUNT = "从一数到二十"
SEARCH = "这是什么型号"
QUESTION = "三加五等于多少"


def phone():
    """保留生产队列和声卡回调，不启动设备、模型或 WebSocket。"""
    client = GatewayClient(phone_usb=True, transcription_enabled=True, consent_devices=True)
    pipe = TaskPipeline(client.callbacks)
    pipe.perception_only = pipe.phone_question_enabled = True
    pipe.begin_session()
    pipe.segmenter = SimpleNamespace(speech_started_at=1., frames=[], discarding=False, last_speech_at=0.)
    pipe.frame_at = lambda _: b"original"
    client._pipeline, client._speech = pipe, TaskSpeechQueue(pipe, client.callbacks)
    client.resume_audio = {topic: np.full(1200, -.5, np.float32) for topic in RESUME_CUES}
    client._native.lookup = lambda text: np.full(1200, -.25 if "等于" in text else .75, np.float32)
    client._native.count_audio = lambda text: (client._native.lookup(text), ())
    client._devices = LiveDevices(None, None, 0)
    return client, pipe, client._devices


def say(pipe, text, token=None):
    """让开口与听清内容可以跨过不同的接收线程轮询。"""
    if token is None:
        token = pipe._phone_started()
    utterance = Utterance(str(token), pipe.generation, time.monotonic(), np.ones(16000), token < 0, token)
    with pipe.lock:
        pipe._decide_phone(utterance, text, None if text else "no_speech")


async def poll(client, devices, rounds=1):
    """等前台一次派发完成，后台挂起任务不应拖住前台。"""
    for _ in range(rounds):
        client._poll_phone(devices)
        if client._phone_check:
            await asyncio.wait_for(asyncio.shield(client._phone_check), 2)


def heard(devices, value):
    """逐样本验证下一块是算式、确认、原答或静音。"""
    block = np.empty((1200, 1), np.float32)
    devices.speaker_callback(block, len(block), None, False)
    np.testing.assert_array_equal(block, value)


@pytest.mark.parametrize("original", [COUNT, SEARCH])
@pytest.mark.parametrize("claim", [False, True])
@pytest.mark.parametrize("action", ["继续", "不用了", "停一下", "重连"])
def test_opening_precedes_first_gateway_poll(monkeypatch, original, claim, action):
    """VAD 早于首次领取。转写结果在领取前或之后到达，均须优先回答且不能重复查图。"""
    client, pipe, devices = phone()
    requests = []

    async def run():
        """只有恢复未领取任务时才可新发一次，已在途的查图必须复用结果。"""
        started, release = asyncio.Event(), asyncio.Event()

        async def identify(fields, jpeg, *args, **kwargs):
            """用阻塞的假查图证明插问无需等待，也不会误取第二句的画面。"""
            requests.append(jpeg)
            started.set()
            await release.wait()
            return Evidence(SEARCH_MISS, {})

        monkeypatch.setattr(phone_web, "identify_local", identify)
        say(pipe, original)
        old = pipe.response_guard
        topic = old.topic
        pipe.frame_at = lambda _: b"other"
        token = pipe._phone_started()
        assert old.paused
        if claim:
            client._poll_phone(devices)
            if original == SEARCH:
                await asyncio.wait_for(started.wait(), 2)
            else:
                await client._phone_check
                heard(devices, 0)
        say(pipe, QUESTION, token)
        await poll(client, devices, 2)
        assert old.suspended and not pipe._phone_questions and not old.consumed
        assert client.get_reply_text().endswith(number_answer(QUESTION) + RESUME_CUES[topic])
        heard(devices, -.25)
        heard(devices, -.5)
        heard(devices, 0)
        release.set()
        if client._held_check:
            await client._held_check[0]
        if action == "重连":
            pipe.invalidate()
            pipe.begin_session()
        else:
            say(pipe, action)
        await poll(client, devices, 3)
        resume = action == "继续"
        heard(devices, .75 if resume else 0)
        heard(devices, 0)
        assert requests == ([b"original"] if original == SEARCH and (claim or resume) else [])
        assert not pipe.interruption.saved and not pipe._shelved_question
        assert not pipe._phone_questions and not devices._parked and not pipe.tasks.qsize()
        pipe.invalidate()

    asyncio.run(run())


def complete(client, devices, request, value):
    """把一组匹配的模型回执交还正式任务队列，只有完整终态可以在声卡出现。"""
    speech = client._speech
    key = request["id"]
    speech.event(dict(id=key, state="accepted"))
    assert speech.text_delta(key, request["text"])
    speech.audio(key, np.full(1200, value, np.float32))
    result = speech.event(dict(id=key, state="completed", audio_samples=1200), accurate=True)
    if result:
        client._deliver_output("audio", np.concatenate(result.pcm), devices, result.cancellation, complete=True)
        result.cancellation.generating = False


@pytest.mark.parametrize("original", [COUNT, SEARCH])
@pytest.mark.parametrize("stage", ["pending", "active", "decided"])
@pytest.mark.parametrize("action", ["继续", "不用了", "停一下"])
def test_cold_lookup_interrupted_before_native_queue(monkeypatch, original, stage, action):
    """原模板查缓存迟到时，不能吞掉前台算式、提示或经过核验而尚未交付的首组。"""
    client, pipe, devices = phone()
    client.resume_audio.clear()
    speech = client._speech
    entered, release = threading.Event(), threading.Event()
    searches = []

    def lookup(text):
        """用事件停在缓存查询返回前，整套模板均未预制。"""
        if text in (number_answer(COUNT), SEARCH_MISS):
            entered.set()
            assert release.wait(4)
        return None

    async def identify(fields, jpeg, *args, **kwargs):
        """首次查图只产生一个固定结果，后续交接均不再查。"""
        searches.append(jpeg)
        return Evidence(SEARCH_MISS, {})

    monkeypatch.setattr(phone_web, "identify_local", identify)
    monkeypatch.setattr(client._native, "lookup", lookup)

    async def run():
        """分别在新答待发、已发和作出续播决定之后才放行旧模板的缓存结果。"""
        say(pipe, original)
        old = pipe.response_guard
        client._poll_phone(devices)
        task = client._phone_check
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            say(pipe, QUESTION)
            await poll(client, devices)
            assert old.suspended and speech.pending and client._held_check[0] is task
            if stage == "pending":
                release.set()
                await task
            answer = speech.next_input(True, 80)
            assert answer["text"] == "三加五等于八。"
            if stage == "active":
                release.set()
                await task
            complete(client, devices, answer, -.25)
            await poll(client, devices)
            prompt = speech.next_input(True, 80)
            assert prompt["text"] == RESUME_CUES[old.topic]
            complete(client, devices, prompt, -.5)
            heard(devices, -.25)
            heard(devices, -.5)
            heard(devices, 0)
            assert speech.next_input(True, 80) is None
            say(pipe, action)
        finally:
            release.set()
        await task
        await poll(client, devices, 2)
        if action == "继续":
            expected = (["一。二。三。四。五。", "六。七。八。九。十。", "十一。十二。十三。十四。十五。",
                         "十六。十七。十八。十九。二十。"] if original == COUNT else [SEARCH_MISS])
            for index, words in enumerate(expected):
                request = speech.next_input(True, 80)
                assert request["text"] == words
                complete(client, devices, request, (index + 1) / 8)
                if index + 1 < len(expected):
                    heard(devices, 0)
            for index in range(len(expected)):
                heard(devices, (index + 1) / 8)
        assert not speech.next_input(True, 80) and not speech._held and not speech.active
        assert searches == ([b"original"] if original == SEARCH else [])
        assert client.get_reply_text().count(number_answer(COUNT) if original == COUNT else SEARCH_MISS) == 1
        heard(devices, 0)
        pipe.invalidate()

    asyncio.run(run())


@pytest.mark.parametrize("original", [COUNT, SEARCH])
def test_deferred_speech_requires_exact_saved_owner(original):
    """拒绝普通旧答、篡改过的数列和未经查图核验的文字，不保留跨连接任务。"""
    client, pipe, _ = phone()
    say(pipe, original)
    old = pipe.response_guard
    if original == COUNT:
        pipe.take_prepared_reply()
    else:
        pipe.take_label_request()
    key = f"visual:{pipe.response_sequence}:short"
    say(pipe, QUESTION)
    assert old.suspended and old in pipe.interruption.saved
    correct = number_answer(COUNT) if original == COUNT else SEARCH_MISS
    wrong = number_answer("从二十数到一") if original == COUNT else "打开电脑"
    queue = client._speech
    assert not queue.offer_reply(key, correct, old)
    assert not queue.offer_reply(key, wrong, old, handoff=True)
    assert not queue.offer_reply("visual:resume:1", correct, old, handoff=True)
    pipe.invalidate()
    pipe.begin_session()
    assert not queue.offer_reply(key, correct, old, handoff=True)
    assert not queue._held and not queue.pending
    pipe.invalidate()


@pytest.mark.parametrize("original", [COUNT, SEARCH])
def test_overlapping_noise_before_claim_releases_original_once(monkeypatch, original):
    """两个候选开口都未构成指令时，必须等最后一个候选释放，不能误挂起或多问一句。"""
    client, pipe, devices = phone()
    requests = []

    async def identify(fields, jpeg, *args, **kwargs):
        """仅记录本次原帧，复用固定反馈。"""
        requests.append(jpeg)
        return Evidence(SEARCH_MISS, {})

    monkeypatch.setattr(phone_web, "identify_local", identify)

    async def run():
        """确认一条拒识和一条转述不会改变原查询的播放位置。"""
        say(pipe, original)
        old = pipe.response_guard
        a, b = pipe._phone_started(), pipe._phone_started()
        await poll(client, devices)
        say(pipe, None, a)
        assert old.paused and not old.suspended
        heard(devices, 0)
        say(pipe, "他说停一下", b)
        await poll(client, devices, 2)
        assert not old.paused and not old.suspended and not pipe.interruption.saved
        assert not any(text in client.get_reply_text() for text in RESUME_CUES.values())
        heard(devices, .75)
        heard(devices, 0)
        assert requests == ([b"original"] if original == SEARCH else [])
        pipe.invalidate()

    asyncio.run(run())


def test_interrupted_before_claim_then_again_during_resumed_count(monkeypatch):
    """未领取前挂起并连续回答两问。领取后再打断，只从播放游标接回，不重发数列。"""
    client, pipe, devices = phone()
    calls = []

    def lookup(text):
        """原声音片按声卡块可辨，区分每次回答、重新起播和正常接回。"""
        calls.append(text)
        if text == number_answer(COUNT):
            return np.repeat(np.array([.25, .5, .75], np.float32), 1200)
        return np.full(1200, -.25 if text == number_answer(QUESTION) else -.75, np.float32)

    monkeypatch.setattr(client._native, "lookup", lookup)

    async def run():
        """短算式不重排，最初的断点一直保留到用户明确确认。"""
        for query in (COUNT, QUESTION, "六加七等于几"):
            say(pipe, query)
        await poll(client, devices, 4)
        for value in (-.25, -.75, -.5, 0):
            heard(devices, value)
        say(pipe, "继续数")
        await poll(client, devices, 2)
        heard(devices, .25)
        say(pipe, QUESTION)
        await poll(client, devices, 2)
        for value in (-.25, -.5, 0):
            heard(devices, value)
        say(pipe, "继续数")
        await poll(client, devices, 2)
        for value in (.5, .75, 0):
            heard(devices, value)
        assert calls.count(number_answer(COUNT)) == 1
        assert client.get_reply_text().count(RESUME_CUES["count"]) == 2
        assert not pipe.interruption.saved and not devices._parked
        pipe.invalidate()

    asyncio.run(run())
