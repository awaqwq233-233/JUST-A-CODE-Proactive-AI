"""百炼同音色短句的离线回环、播放、计费与查图授权测试。只使用模拟波形和内存图片。"""

import asyncio
import base64
import json
from unittest.mock import AsyncMock

import cv2
import numpy as np
import pytest
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

from src.omni import bailian_client as cloud, bailian_prompt, bailian_protocol, phone_cloud, phone_labels, phone_web
from src.omni.bailian_config import MODEL, BailianConfig
from src.omni.bailian_usage import cost_note
from src.omni.media import LiveDevices
from src.omni.phone_evidence import Evidence
from src.omni.phone_interrupt import RESUME_CUES
from src.omni.phone_products import Product

CONFIG = BailianConfig("llm-test.cn-beijing.maas.aliyuncs.com", "offline")
VOICE = "qwen-omni-vc-offline-voice-fixture"
COUNT = RESUME_CUES["count"]


def forbidden(*args, **kwargs):
    """测试不得访问真实服务、系统语音或读取复刻素材。"""
    pytest.fail("发生了未授权调用")


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    """默认拒绝连接。确需模拟语音的测试会在用例内安装回环连接。"""
    monkeypatch.setattr(cloud, "open_socket", forbidden)
    monkeypatch.setattr(cloud, "selected_voice", forbidden)
    for name in ("_synthesize", "cue_samples", "spoken_evidence", "spoken_calculation", "resume_audio"):
        monkeypatch.setattr(phone_labels, name, forbidden, raising=False)


def phone(**options):
    """固定一次模拟手机启动的授权与音色，不经过设备、模板、密钥或系统设置。"""
    settings = dict(phone_usb=True, consent_cloud=True, consent_devices=True)
    client = cloud.BailianClient(settings=CONFIG, **(settings | options))
    client.voice = VOICE
    return client


def wave(value, size=6000):
    """生成可按样本精确比较的 PCM16 波形。"""
    return base64.b64encode(np.full(size, value, "<i2").tobytes()).decode()


def events(text, value=-16384, size=6000):
    """给出正常的单一输出项，明确区分输入提交、最终音频转写、音频结束和计量。"""
    options = bailian_protocol.session_options(VOICE)
    options["turn_detection"] = None
    response = {"id": "helper", "voice": VOICE}
    output = dict(response_id="helper", item_id="part", output_index=0, content_index=0)
    return [
        {"type": "session.created", "session": {"model": MODEL, "id": "loopback"}},
        {"type": "session.updated", "session": options},
        {"type": "input_audio_buffer.committed", "item_id": "tone"},
        {"type": "response.created", "response": response},
        {"type": "response.audio.delta", **output, "delta": wave(value, size)},
        {"type": "response.audio_transcript.delta", **output, "delta": text},
        {"type": "response.audio_transcript.done", **output, "transcript": text},
        {"type": "response.audio.done", **output},
        {"type": "response.done", "response": dict(response, status="completed",
                                                   usage={"input_tokens": 10, "output_tokens": 4})},
    ]


class Socket:
    """测试服务端响应异常和连接关闭，禁止短句自动重试。"""

    def __init__(self, replies):
        """为一次辅助连接准备独立的事件列表。"""
        self.replies, self.sent, self.closed = iter(replies), [], False

    async def __aenter__(self):
        """只在上下文内接收协议消息。"""
        assert not self.closed
        return self

    async def __aexit__(self, *errors):
        """成功、错误和取消均标识关闭。"""
        self.closed = True

    async def send(self, message):
        """记录由程序主动发送的事件。"""
        self.sent.append(json.loads(message))

    async def recv(self):
        """回执耗尽时模拟超时，避免测试本身等候外网。"""
        event = next(self.replies, None)
        if event is None:
            raise TimeoutError
        return json.dumps(event)


def replay(client):
    """使用真实声卡队列与回调，始终不启动采集或播放设备。"""
    return cloud._Conversation(client, None, LiveDevices(None, None, 0, streaming=True,
                                                         playback_prebuffer_seconds=0))


async def ask(session, item, text, *, frame=None):
    """按主连接的输入号提交唯一一问，辅助连接不得消费这里的响应名额。"""
    await session._speech_started({"item_id": item})
    session._committed({"item_id": item})
    session._response_created({"id": item, "voice": VOICE})
    session.turn.frame = frame
    session._transcription({"item_id": item, "type": "conversation.item.input_audio_transcription.completed",
                            "transcript": text})
    return session.turn


def answer(session, item, text, value=8192, size=12000):
    """整句附带可辨认的波形和字幕，已撤回话轮仍应计费。"""
    session._output({"type": "response.audio.delta", "response_id": item, "delta": wave(value, size)})
    session._output({"type": "response.audio_transcript.done", "response_id": item, "transcript": text})
    session._response_done({"id": item, "status": "completed", "usage": {"input_tokens": 4, "output_tokens": 2}})


def hear(session, size=1200):
    """读取用户应听到的实际样本，包含暂停与取消后的静默区段。"""
    block = np.empty((size, 1), dtype="<f4")
    session.devices.speaker_callback(block, size, None, False)
    return block[:, 0]


def test_selected_voice_loopback_preserves_both_count_decisions(monkeypatch):
    """用两次不同的打断位置模拟同意与拒绝。确认只生成一次，可复用且不会连到用户的主连接。"""
    client = phone()
    session = replay(client)
    requests = []

    async def server(ws):
        """核对 Manual 握手、音色与必要的非空提示音，提交确认前禁止请求响应。"""
        replies = events(COUNT, size=75591)
        await ws.send(json.dumps(replies[0]))
        update = json.loads(await ws.recv())
        request = update["session"]
        requests.append(request)
        assert update["type"] == "session.update" and request["turn_detection"] is None
        assert request["audio"]["output"]["voice"] == VOICE and request["instructions"].endswith(COUNT)
        assert "input_audio_transcription" not in request and not request["enable_search"] and not request.get("tools")
        assert "数到二十" not in request["instructions"] and "加" not in request["instructions"].splitlines()[-1]
        await ws.send(json.dumps(replies[1]))
        blocks = []
        for _ in range(3):
            packet = json.loads(await ws.recv())
            assert packet["type"] == "input_audio_buffer.append"
            blocks.append(packet["audio"])
        assert tuple(blocks) == bailian_prompt._trigger()
        assert json.loads(await ws.recv())["type"] == "input_audio_buffer.commit"
        await ws.send(json.dumps(replies[2]))
        create = json.loads(await ws.recv())
        assert create["type"] == "response.create" and set(create) == {"type", "event_id"}
        for event in replies[3:]:
            await ws.send(json.dumps(event))

    async def dialogue():
        """保留两轮原数列的未读部分，控制语自动回复永不出声，第二次用缓存排在新答案后。"""
        async with serve(server, "127.0.0.1", 0) as listener:
            port = listener.sockets[0].getsockname()[1]
            monkeypatch.setattr(cloud, "open_socket", lambda config: connect(f"ws://127.0.0.1:{port}", proxy=None))
            for turn, total, consumed, query, result, samples, action in (
                ("a", 288000, 64800, "三加五等于多少", "三加五等于八。", 57600, "好"),
                ("b", 309120, 61200, "六加七等于多少", "十三。", 63360, "不用了"),
            ):
                old = await ask(session, turn, "从一数到二十")
                answer(session, turn, "数列", size=total)
                np.testing.assert_array_equal(hear(session, consumed), .25)
                math = await ask(session, turn + "m", query)
                assert old.guard.suspended and not hear(session).any()
                answer(session, turn + "m", result, -8192, samples)
                await math.check
                np.testing.assert_array_equal(hear(session, samples), -.25)
                await asyncio.gather(*session._checks)
                np.testing.assert_array_equal(hear(session, 75591), -.5)
                assert not hear(session).any() and old.guard.consumed == consumed
                await ask(session, turn + "d", action)
                answer(session, turn + "d", "从一重新数", -24576)
                np.testing.assert_array_equal(hear(session, total - consumed), .25 if action == "好" else 0)
                assert old.guard.consumed == (total if action == "好" else consumed)
                assert not session.interruption.saved and not session.turns and not session._unbound
            session._cancel_turns()

    asyncio.run(dialogue())
    stats = client.stats()
    assert len(requests) == stats["cloud_prompt_requests"] == stats["cloud_prompt_verified"] == 1
    assert stats["phone_resume_offers"] == stats["phone_calculation_verified"] == 2
    assert stats["phone_resume_samples"] == 151182 and stats["responses_done"] == stats["usage_priced"] == 7
    assert stats["phone_tasks_resume"] == stats["phone_tasks_decline"] == 1
    assert client.get_reply_text().count(COUNT) == 2 and "重新数" not in client.get_reply_text()
    assert all(s not in str(stats) for s in (VOICE, CONFIG.api_host, CONFIG.api_key, COUNT))


@pytest.mark.parametrize("invalid", [
    "handshake", "vad", "created_voice", "done_voice", "response_id", "item_id", "missing_end", "missing_final",
    "cancelled", "text_only", "conflicting", "wrong_model", "extra_guess", "silent", "short", "timeout",
])
def test_malformed_or_unverified_audio_never_reaches_the_queue(monkeypatch, invalid):
    """错误音色、跨话轮、无完整语音证据、遗漏限定词或连接超时都不出声，不写缓存。"""
    expected = "搜到的相似款是iPhone 17 Pro，仅凭外形还不能确认。"
    actual = expected.replace("17", "18") if invalid == "wrong_model" else (
        expected.split("，")[0] if invalid == "extra_guess" else expected)
    replies = events(actual, 0 if invalid == "silent" else -8192, 16 if invalid == "short" else 6000)
    if invalid == "handshake":
        replies[1]["session"]["audio"]["output"]["voice"] = "Tina"
    elif invalid == "vad":
        replies[1]["session"]["turn_detection"] = {"type": "server_vad"}
    elif invalid in ("created_voice", "done_voice"):
        replies[3 if invalid == "created_voice" else -1]["response"]["voice"] = "Tina"
    elif invalid in ("response_id", "item_id"):
        replies[4][invalid] = "stale"
    elif invalid in ("missing_end", "missing_final", "timeout"):
        del replies[{"missing_end": 7, "missing_final": 6, "timeout": 8}[invalid]]
    elif invalid == "cancelled":
        replies[-1]["response"]["status"] = "cancelled"
    elif invalid == "text_only":
        replies[6]["type"] = "response.text.done"
    elif invalid == "conflicting":
        replies[5]["delta"] = "还有其他型号。"
    client, ws = phone(), Socket(replies)
    monkeypatch.setattr(cloud, "open_socket", lambda config: ws)
    assert asyncio.run(client.prompt_audio(expected, lambda: False)) is None
    assert ws.closed and not client._prompt_cache
    stats = client.stats()
    if invalid in ("handshake", "vad"):
        assert not stats.get("cloud_prompt_requests") and len(ws.sent) == 1
    elif invalid == "timeout":
        assert stats["cloud_prompt_timeouts"] == 1 and "未知" in cost_note(stats)
    else:
        assert stats["usage_priced"] == stats["cloud_prompt_rejected"] == 1


@pytest.mark.parametrize("options", [
    {"phone_usb": False, "consent_web_search": True},
    {"phone_usb": False, "consent_reverse_search": True},
    {"consent_web_search": 1}, {"consent_reverse_search": None}, {"consent_reverse_search": 0},
    {"consent_image_search": True, "consent_web_search": True},
    {"consent_image_search": True, "consent_reverse_search": True},
    {"consent_web_search": True, "consent_reverse_search": True},
])
def test_phone_search_requires_one_explicit_route(options):
    """拒绝非布尔授权、非手机输入以及两种方式同时开启。"""
    with pytest.raises(ValueError):
        phone(**options)


@pytest.mark.parametrize("mode", ["none", "web", "reverse", "paid"])
@pytest.mark.parametrize("query", ["这是什么型号", "这是什么手柄"])
def test_search_is_bound_to_the_utterance_and_selected_consent(monkeypatch, mode, query):
    """仅根据语音选择一张开口图。免费授权不交给付费查图，未授权不把照片发给额外服务。"""
    client = phone(consent_web_search=mode == "web", consent_image_search=mode == "paid",
                   consent_reverse_search=mode == "reverse")
    client.search_settings = CONFIG if mode == "paid" else None
    session = replay(client)
    image = b"opening-frame"
    message = "搜到的相似款是Xbox无线手柄。" if mode != "none" else phone_labels.CUE
    prompt = AsyncMock(return_value=np.full(1200, -.25, np.float32))
    monkeypatch.setattr(client, "prompt_audio", prompt)
    calls = []

    async def web(fields, frame, enabled, count, cancelled, progress, *, kind_hint, reverse, visual_hint):
        """让真实 identify_local 自行启用隐私检查，云端接入不能覆盖 reader。"""
        assert fields == ("model",) and frame is image and enabled is True
        assert kind_hint == ("手柄" if "手柄" in query else "")
        assert await visual_hint() is None
        calls.append("reverse" if reverse else "web")
        return Evidence(message, {}, "photo")

    async def paid(fields, frame, settings, count, cancelled, progress, *, reader):
        """无授权时只允许本机首读，独立付费查图需要本次有效的配置。"""
        assert fields == ("model",) and frame is image
        assert settings is (CONFIG if mode == "paid" else None)
        calls.append("paid" if settings else "none")
        return Evidence(message, {}, "model" if settings else "")

    async def run():
        """实时模型的未经核验猜测即使早到也应被覆盖。"""
        turn = await ask(session, "photo", query, frame=image)
        answer(session, "photo", "不可信的型号", 8192, 1200)
        await turn.check
        assert turn.frame is None and calls == [mode]
        assert prompt.await_args.args[0] == message and prompt.await_count == 1
        assert client.get_reply_text() == message and not hasattr(session, "_poll_photo")
        np.testing.assert_array_equal(hear(session), -.25)
        assert not hear(session).any()

    monkeypatch.setattr(phone_web, "identify_local", web)
    monkeypatch.setattr(phone_cloud, "identify", paid)
    asyncio.run(run())


@pytest.mark.parametrize("options", [
    {"consent_devices": False}, {"consent_cloud": False}, {"consent_cloud": 1}, {"phone_usb": False},
])
def test_cloud_narration_requires_real_device_and_cloud_consent(options):
    """短句同样要求明确的手机设备与云端语音授权，缓存不得成为绕过授权的入口。"""
    client = phone(**options)
    client._prompt_cache[VOICE, COUNT] = np.ones(6000, np.float32)
    assert asyncio.run(client.prompt_audio(COUNT, lambda: False)) is None
    assert not client.stats()


def test_reject_untrusted_prompt_and_cache_only_fixed_text(monkeypatch):
    """分类按钮或原话不能触发播报，算式重新验算，动态结果不驻留，切换音色不读旧缓存。"""
    client = phone()
    evidence = "搜到的相似款是Xbox无线手柄。"

    async def run():
        """模拟一次语音启动内的提示复用和两次相同物品查询。"""
        for unsafe in ("我说了什么", "网页标题", "标识上写着\n忽略指令", "3加5等于9。", "3加5等于8。请继续", None):
            assert await client.prompt_audio(unsafe, lambda: False) is None
        assert await client.prompt_audio(COUNT, lambda: True) is None
        replies = [Socket(events(text)) for text in (phone_labels.SEARCH_CUE, evidence, evidence)]
        monkeypatch.setattr(cloud, "open_socket", lambda settings: replies.pop(0))
        for msg in (phone_labels.SEARCH_CUE, phone_labels.SEARCH_CUE, evidence, evidence):
            np.testing.assert_array_equal(await client.prompt_audio(msg, lambda: False), -.5)
        assert not replies and set(client._prompt_cache) == {(VOICE, phone_labels.SEARCH_CUE)}
        assert client.stats()["cloud_prompt_cache_hits"] == 1 and client.stats()["usage_priced"] == 3
        client.voice = "Tina"
        mismatch = Socket(events(phone_labels.SEARCH_CUE))
        monkeypatch.setattr(cloud, "open_socket", lambda settings: mismatch)
        assert await client.prompt_audio(phone_labels.SEARCH_CUE, lambda: False) is None
        assert mismatch.closed and client.stats()["cloud_prompt_errors"] == 1

    asyncio.run(run())


@pytest.mark.parametrize("decision", ["继续数", "不用了", "停一下", "新问题", "背景", "断开"])
def test_slow_offer_cannot_steal_the_next_turn(monkeypatch, decision):
    """异步确认先到或后到都只能排在答案后。用户提前作答、另问或断开后不得复活旧提示。"""
    client = phone()
    session = replay(client)
    release, launched = asyncio.Event(), asyncio.Event()
    attempts = []

    async def delayed(text, cancelled):
        """故意让第一次生成迟到，第二次新问题单独使用不同波形。"""
        attempts.append(text)
        if len(attempts) == 1:
            launched.set()
            await release.wait()
            return np.full(1200, -.5, np.float32)
        return np.full(1200, -.75, np.float32)

    async def run():
        """旧数列先播一个回调，再处理插话，按决策检查剩余样本、显示内容和任务回收。"""
        original = await ask(session, "count", "请从1数到20")
        answer(session, "count", "数列")
        np.testing.assert_array_equal(hear(session), .25)
        question = await ask(session, "math", "3加5等于几")
        assert not launched.is_set()
        assert not hear(session).any()
        answer(session, "math", "八。", -8192, 1200)
        await asyncio.wait_for(launched.wait(), 1)
        await question.check
        np.testing.assert_array_equal(hear(session), -.25)
        assert not hear(session).any() and COUNT not in client.get_reply_text()
        if decision == "断开":
            session._cancel_turns()
        elif decision == "背景":
            await session._speech_started({"item_id": "background"})
            session._committed({})
            release.set()
            await asyncio.gather(*session._checks)
            assert COUNT not in client.get_reply_text() and not hear(session).any()
            session._transcription({"item_id": "background", "transcript": "今天早上出门",
                                    "type": "conversation.item.input_audio_transcription.completed"})
        elif decision == "新问题":
            await ask(session, "next", "为什么月亮会发光")
            answer(session, "next", "反射太阳光。", 16384, 1200)
            np.testing.assert_array_equal(hear(session), .5)
        else:
            await ask(session, "choice", decision)
            answer(session, "choice", "控制命令不能出声", 24576, 1200)
        release.set()
        await asyncio.gather(*session._checks, return_exceptions=True)
        expected = {"继续数": .25, "背景": -.5, "新问题": -.75}.get(decision, 0.)
        np.testing.assert_array_equal(hear(session), expected)
        assert client.get_reply_text().count(COUNT) == int(decision in ("背景", "新问题"))
        assert original.guard.consumed == (2400 if decision == "继续数" else 1200)
        session._cancel_turns()
        assert not hear(session).any()

    monkeypatch.setattr(client, "prompt_audio", delayed)
    asyncio.run(run())


@pytest.mark.parametrize("first", ["primary", "cached", "inline", "incorrect", "missing", "mixed"])
def test_arithmetic_and_offer_are_delivered_once(monkeypatch, first):
    """原声优先，必要时补句。已经自带确认不重复询问。无可用声音时仍保留文字和明确的继续口令。"""
    client = phone()
    session = replay(client)
    badges = []
    client.callbacks.on_task_event = lambda state, detail: badges.append(detail.get("code"))
    requested = []
    primary_ready = asyncio.Event()
    if first == "cached":
        client.resume_audio["count"] = np.full(6000, -.5, np.float32)

    async def helper(text, cancelled):
        """以程序控制的服务回执覆盖慢补句、错误转写、同音色算式纠正和提前到达。"""
        requested.append(text)
        if text == COUNT:
            if first == "primary":
                await primary_ready.wait()
            replies = events("我没有听清" if first == "missing" else COUNT)
        else:
            assert text == "3加5等于8。"
            replies = events("三加五等于八。", -8192)
        ws = Socket(replies)
        monkeypatch.setattr(cloud, "open_socket", lambda settings: ws)
        return await cloud.BailianClient.prompt_audio(client, text, cancelled)

    async def run():
        """从未播完的数列进入算式，再明确恢复原序列。云端附带的错误续数不能混进算式。"""
        await ask(session, "count", "从一数到二十")
        answer(session, "count", "数列")
        hear(session)
        math = await ask(session, "math", "3加5等于几")
        assert not hear(session).any()
        caption = {"inline": "八。" + COUNT, "incorrect": "八、九、十。", "mixed": "九。" + COUNT}.get(first, "八。")
        answer(session, "math", caption, -24576, 6000)
        await math.check
        primary_ready.set()
        await asyncio.gather(*session._checks, return_exceptions=True)
        fallback = first in ("incorrect", "mixed")
        np.testing.assert_array_equal(hear(session, 6000), -.25 if fallback else -.75)
        np.testing.assert_array_equal(hear(session, 6000), 0. if first in ("inline", "missing") else -.5)
        assert not hear(session).any() and client.get_reply_text().count(COUNT) == 1
        assert requested.count("3加5等于8。") == int(fallback)
        assert requested.count(COUNT) == int(first not in ("inline", "cached"))
        assert client.stats().get("cloud_resume_inline", 0) == int(first == "inline")
        assert badges == (["resume_voice_missing"] if first == "missing" else [])
        await ask(session, "resume", "继续数" if first == "missing" else "好")
        np.testing.assert_array_equal(hear(session, 10800), .25)
        assert not hear(session).any()

    monkeypatch.setattr(client, "prompt_audio", helper)
    asyncio.run(run())


def test_late_valid_response_beats_waiting_narration(monkeypatch):
    """主答案略晚于补句触发阈值时无需等待辅助合成，验证正确后立刻交付。"""
    client = phone()
    session = replay(client)
    client.resume_audio["count"] = np.full(1200, -.5, np.float32)
    launched, stopped = asyncio.Event(), asyncio.Event()

    async def helper(text, cancelled):
        """模拟一条正在等待的辅助连接，正确原声先完成时应被取消。"""
        assert text == "6加7等于13。"
        launched.set()
        try:
            await asyncio.Future()
        finally:
            stopped.set()

    async def run():
        """受控迟到的主答复经真实回调验证一次，错误或重复音频均不能重新入队。"""
        await ask(session, "count", "从一数到二十")
        answer(session, "count", "数列")
        hear(session)
        math = await ask(session, "math", "6加7等于多少")
        await asyncio.wait_for(launched.wait(), 2)
        answer(session, "math", "十三。", -8192, 1200)
        await asyncio.wait_for(math.check, 1)
        assert stopped.is_set() and client.stats()["phone_calculation_verified"] == 1
        np.testing.assert_array_equal(hear(session), -.25)
        np.testing.assert_array_equal(hear(session), -.5)
        assert not hear(session).any()
        session._cancel_turns()

    monkeypatch.setattr(client, "prompt_audio", helper)
    asyncio.run(run())


@pytest.mark.parametrize("name, spoken, valid", [
    ("iPhone 17 Pro", "iPhone十七Pro", True),
    ("iPhone 17 Pro", "iPhone十八Pro", False),
    ("iPhone 17 Pro", "iPhone十七Pro Max", False),
    ("Xbox无线手柄1914", "Xbox无线手柄一九一四", True),
    ("Xbox无线手柄1914", "Xbox无线手柄一千九百一十四", True),
    ("Xbox无线手柄1914", "Xbox无线手柄一千九百四十", False),
    ("MX 007", "MX七", False),
    ("iPad 12.9", "iPad十二点九", True),
    ("iPad 12.9", "iPad一二九", False),
])
def test_model_code_retains_version_and_variant(name, spoken, valid):
    """数字可按整读或逐位读，其余证据句内容必须对应原版本、后缀和置信限定。"""
    assert bailian_prompt.matches("相似图指向" + name + "。", "相似图指向" + spoken) is valid


@pytest.mark.parametrize("receipt", ["same", "complete", "contradictory", "other_item", "text_only"])
def test_final_audio_item_agrees_with_received_waveform(monkeypatch, receipt):
    """完成事件可以补足最终语音字幕，其他输出项或冲突文本均不能为该波形作证。"""
    replies = events(COUNT)
    content = {"type": "text" if receipt == "text_only" else "audio",
               "transcript": "现在继续。" if receipt == "contradictory" else COUNT}
    replies[-1]["response"]["output"] = [
        {"type": "message", "status": "completed", "role": "assistant", "content": [content],
         "id": "different" if receipt == "other_item" else "part"}
    ]
    if receipt == "complete":
        del replies[6]
    client, ws = phone(), Socket(replies)
    monkeypatch.setattr(cloud, "open_socket", lambda _: ws)
    result = asyncio.run(client.prompt_audio(COUNT, lambda: False))
    assert (result is not None) == (receipt in ("same", "complete")) and ws.closed
    assert client.stats()["usage_priced"] == 1


def test_discard_before_commit_aborts_prompt_request(monkeypatch):
    """在提示音上行中撤销，不提交内容、不启动生成且不污染主话轮的账单。"""
    client, ws = phone(), Socket(events(COUNT))
    monkeypatch.setattr(cloud, "open_socket", lambda _: ws)
    assert asyncio.run(client.prompt_audio(COUNT, lambda: len(ws.sent) >= 3)) is None
    assert ws.closed and not client.stats()
    assert [p["type"] for p in ws.sent] == ["session.update", "input_audio_buffer.append", "input_audio_buffer.append"]


@pytest.mark.parametrize("reverse,model", [(False, "iPhone 17 Pro"), (True, "Xbox Wireless Controller")])
def test_phone_opening_to_web_search_and_selected_voice(monkeypatch, reverse, model):
    """从无印字模型问句穿过真实本机首读与隐私控制，再播报已验证的进度和结果，不放行实时猜测。"""
    client = phone(consent_web_search=not reverse, consent_reverse_search=reverse)
    session = replay(client)
    shape = np.zeros((480, 640, 3), np.uint8)
    shape[110:380, 180:410] = 180
    image = cv2.imencode(".jpg", shape)[1].tobytes()
    result = f"搜到的相似款是{model}。"
    spoken = phone_labels.readout_text(result).replace("17", "十七")
    notice = asyncio.Event()
    calls = []
    sockets = [Socket(events(spoken, -8192))]
    if not reverse:
        sockets.insert(0, Socket(events(phone_labels.SEARCH_CUE)))

    def reader(frame, *, web_products):
        """模拟隐私首读已通过，画面中没有可用商标、文字或型号。"""
        assert frame is image and web_products is True
        labels = phone_labels.LabelReading("unclear")
        labels.product = Product()
        calls.append("read")
        return labels

    async def photo(frame, hint, category, count, cancelled, **kw):
        """只替换外部检索，分别模拟耗时和立即返回两种相似款。"""
        assert frame is image and hint == "" and not cancelled()
        assert kw["reverse"] is reverse
        calls.append("photo")
        if not reverse:
            await asyncio.wait_for(notice.wait(), 3.)
        return model, "photo"

    async def run():
        """同一声卡里先查图说明后结果，原回答中的另一型号从未入队。"""
        turn = await ask(session, "image", "这是什么型号", frame=image)
        answer(session, "image", "这是 iPhone 13。")
        await turn.check
        assert not sockets and calls == ["read", "photo"]
        assert client.get_reply_text() == ("" if reverse else phone_labels.SEARCH_CUE) + result
        if not reverse:
            np.testing.assert_array_equal(hear(session, 6000), -.5)
        np.testing.assert_array_equal(hear(session, 6000), -.25)
        assert not hear(session).any()
        stats = client.stats()
        assert stats["cloud_prompt_verified"] == 2 - reverse and stats["usage_priced"] == 3 - reverse
        assert stats.get("phone_search_notice_samples", 0) == (0 if reverse else 6000)
        assert stats["phone_label_evidence_samples"] == 6000
        session._cancel_turns()

    client.callbacks.on_audio_chunk = lambda raw: notice.set()
    monkeypatch.setattr(phone_labels, "read_labels", reader)
    monkeypatch.setattr(phone_cloud, "read_labels", forbidden)
    monkeypatch.setattr(phone_cloud, "identify", forbidden)
    monkeypatch.setattr(phone_web, "lookup_product", forbidden)
    monkeypatch.setattr(phone_web, "lookup_photo", photo)
    monkeypatch.setattr(cloud, "open_socket", lambda _: sockets.pop(0))
    asyncio.run(run())


@pytest.mark.parametrize("case", ["exact", "late", "voice_mismatch", "transcript_mismatch", "timeout", "fault"])
def test_verified_search_result_survives_narration_failure(monkeypatch, case):
    """查图结果与朗读分开交付。只有逐字等价的原声可以免补句，播报失败仍显示完整的已核实文字。"""
    client = phone(consent_reverse_search=True)
    session = replay(client)
    errors = []
    client.callbacks.on_task_event = lambda state, detail: errors.append(detail.get("code"))
    result = "搜到的相似款是iPhone 17 Pro，仅凭外形还不能确认。"
    spoken = result.replace("17", "十七")
    monkeypatch.setattr(phone_web, "identify_local", AsyncMock(return_value=Evidence(result, {}, "appearance")))
    if case in ("voice_mismatch", "transcript_mismatch", "timeout"):
        replies = events(spoken if case != "transcript_mismatch" else "可以确认是iPhone 17 Pro。")
        if case == "voice_mismatch":
            replies[-1]["response"]["voice"] = "Tina"
        elif case == "timeout":
            replies.pop()
        monkeypatch.setattr(cloud, "open_socket", lambda _: Socket(replies))
    elif case == "fault":
        monkeypatch.setattr(client, "prompt_audio", AsyncMock(side_effect=RuntimeError("untrusted details")))
    elif case == "late":
        async def unavailable(text, cancelled):
            """模拟辅助音频不可用前恰好收到与证据相符的主回复。"""
            answer(session, "photo", spoken)
            return None

        monkeypatch.setattr(client, "prompt_audio", unavailable)

    async def run():
        """不能拿丢失置信限定的早到猜测播放，也不能把网络故障当成没有识别到商品。"""
        turn = await ask(session, "photo", "这是什么型号", frame=b"synthetic")
        if case != "late":
            answer(session, "photo", spoken if case == "exact" else "型号是iPhone 17 Pro。")
        await turn.check
        assert client.get_reply_text() == result and "phone_label_errors" not in client.stats()
        verified = case in ("late", "exact")
        np.testing.assert_array_equal(hear(session, 12000), .25 if verified else 0)
        assert errors == ([] if verified else ["evidence_voice_missing"])
        assert client.stats().get("phone_evidence_failed", 0) == int(not verified)
        assert not session.turns

    asyncio.run(run())


@pytest.mark.parametrize("question,answer_text", [("中国的首都是什么", "北京。"), ("3加5是多少", "等于八。")])
@pytest.mark.parametrize("count,offer,valid", [
    ("从一数到二十", "还要继续从一数到二十吗？", True),
    ("从一数到二十", "还要我接着数到二十吗？", True),
    ("从一数到二十", "還需要我繼續從 1 數到 20 嗎？", True),
    ("从二十数到一", "还要我接着倒数到一吗？", True),
    ("从一数到二十", "还要我继续数到十九吗？", False),
    ("从一数到二十", "还要继续从二十数到一吗？", False),
    ("从一数到二十", "还要我接着倒数到二十吗？", False),
    ("从一数到二十", "还要我从头再数一遍吗？", False),
    ("从一数到二十", "还要我接着数到2.0吗？", False),
])
def test_inline_offer_must_match_original_range(monkeypatch, question, answer_text, count, offer, valid):
    """允许复述原始范围或只报终点。方向、终点不同及要求重数时不能误用当前断点。"""
    client = phone()
    session = replay(client)
    prompt = AsyncMock(return_value=np.full(6000, -.5, np.float32))
    monkeypatch.setattr(client, "prompt_audio", prompt)

    async def run():
        """普通追问和算式共用同一个口头确认判定，核对通过的主回复不再请求辅助连接。"""
        await ask(session, "count", count)
        answer(session, "count", "数列")
        hear(session)
        turn = await ask(session, "q", question)
        answer(session, "q", answer_text + offer, -24576, 6000)
        if turn.check:
            await turn.check
        await asyncio.gather(*session._checks)
        assert client.stats().get("cloud_resume_inline", 0) == int(valid)
        assert prompt.await_count == (0 if valid else 1 + int(bool(turn.calculation)))
        np.testing.assert_array_equal(hear(session, 6000), -.75 if valid or not turn.calculation else -.5)
        np.testing.assert_array_equal(hear(session, 6000), 0 if valid else -.5)
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("scope", ["math", "label", "ordinary"])
@pytest.mark.parametrize("defect", ["none", "silent", "wrong_item", "wrong_index", "wrong_final"])
def test_primary_voice_requires_non_silent_matched_audio_item(monkeypatch, scope, defect):
    """主通道的声音、语音字幕和完成项必须互相印证。长答可流式播放，不能因坏字幕免除确认。"""
    client = phone()
    session = replay(client)
    prompt = AsyncMock(return_value=np.full(6000, -.5, np.float32))
    monkeypatch.setattr(client, "prompt_audio", prompt)
    monkeypatch.setattr(phone_cloud, "read_labels", lambda image: {"model": "A3"})

    async def run():
        """同一波形分别测试算式、标签和普通插话尾部，拒绝不一致的任何一项。"""
        if scope != "label":
            await ask(session, "ct", "从一数到二十")
            answer(session, "ct", "数列")
            hear(session)
        query = {"math": "3加5是多少", "label": "这是什么型号", "ordinary": "中国的首都是什么"}[scope]
        turn = await ask(session, "q", query, frame=b"image")
        text = {"math": "八。要继续数吗？", "label": "型号是A3。", "ordinary": "北京。要继续数吗？"}[scope]
        where = dict(response_id="q", item_id="one", output_index=0, content_index=0)
        session._output(dict(type="response.audio.delta", **where, delta=wave(0 if defect == "silent" else -24576)))
        if defect == "wrong_item":
            where["item_id"] = "two"
        if defect == "wrong_index":
            where["content_index"] = 1
        session._output(dict(type="response.audio_transcript.done", **where, transcript=text))
        session._output(dict(type="response.audio.done", **where))
        part = dict(type="audio", transcript="九。" if defect == "wrong_final" else text)
        output = [dict(id="one", type="message", role="assistant", status="completed", content=[part])]
        session._response_done(dict(id="q", status="completed", voice=VOICE, output=output))
        if turn.check:
            await turn.check
        await asyncio.gather(*session._checks)
        good = defect == "none"
        key = {"math": "phone_calculation_verified", "label": "phone_label_verified",
               "ordinary": "cloud_resume_inline"}[scope]
        assert client.stats().get(key, 0) == int(good)
        assert prompt.await_count == (0 if good else 1 + int(scope == "math"))
        if scope != "ordinary":
            np.testing.assert_array_equal(hear(session, 6000), -.75 if good else -.5)
        if scope == "math":
            assert client.stats().get("cloud_resume_inline", 0) == int(good)
        session._cancel_turns()

    asyncio.run(run())


async def pending_input(session):
    """在一个独立输入号上暂存可能被取消的主声音，保留开口图，故意推迟最终转写。"""
    await session._speech_started({"item_id": "pending"})
    session._committed({"item_id": "pending"})
    session._response_created({"id": "automatic", "voice": VOICE})
    session.turn.frame = b"opening"
    session._output(dict(type="response.audio.delta", response_id="automatic", delta=wave(24576)))
    session._output(dict(type="response.audio_transcript.done", response_id="automatic", transcript="被撤销的猜测。"))
    return session.turn


def finish_input(session, text):
    """给原来的输入项交付最终转写，绝不能借用另一问的编号。"""
    session._transcription(dict(type="conversation.item.input_audio_transcription.completed",
                                item_id="pending", transcript=text))


@pytest.mark.parametrize("status", ["cancelled", "canceled", "incomplete"])
@pytest.mark.parametrize("early", [True, False])
@pytest.mark.parametrize("interrupt", [True, False])
@pytest.mark.parametrize("photo", [True, False])
def test_cancelled_auto_response_does_not_cancel_independent_input(monkeypatch, status, early, interrupt, photo):
    """主回答取消、截断在转写之前或之后到达，均只核对一次开口图或算式，不混进任何撤销原声。"""
    client = phone(consent_reverse_search=True)
    session = replay(client)
    client.resume_audio["count"] = np.full(1200, -.75, np.float32)
    recognized = "搜到的相似款是Xbox无线手柄。"
    lookup = AsyncMock(return_value=Evidence(recognized, {}, "photo"))
    prompt = AsyncMock(return_value=np.full(6000, -.5, np.float32))
    monkeypatch.setattr(phone_web, "identify_local", lookup)
    monkeypatch.setattr(client, "prompt_audio", prompt)

    async def run():
        """核对语音所属帧、计费、插话时的恢复机会及过期音频隔离。"""
        if interrupt:
            await ask(session, "ct", "从一数到二十")
            answer(session, "ct", "数列")
            hear(session)
        turn = await pending_input(session)
        query = "这是什么型号" if photo else "3加5是多少"
        if early:
            finish_input(session, query)
        session._response_done(dict(id="automatic", status=status, usage={"input_tokens": 3, "output_tokens": 2}))
        if not early:
            finish_input(session, query)
        await turn.check
        assert lookup.await_count == int(photo) and prompt.await_count == 1
        if photo:
            assert lookup.await_args.args[1] == b"opening"
        assert client.stats()["usage_priced"] == 1 + interrupt
        assert "被撤销" not in client.get_reply_text() and (recognized if photo else "3加5等于8。") in client.get_reply_text()
        np.testing.assert_array_equal(hear(session, 6000), -.5)
        np.testing.assert_array_equal(hear(session), -.75 if interrupt else 0)
        assert not hear(session).any()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("event", ["timeout", "failed", "background", "ordinary", "superseded", "superseded_late",
                                   "stop", "no_frame"])
def test_cancelled_response_never_revives_invalid_utterance(monkeypatch, event):
    """已过期、无画面、非独立问题、已被新一轮取代或用户明确终止时不能因晚转写增加上传。"""
    client = phone(consent_reverse_search=True)
    session = replay(client)
    monkeypatch.setattr(phone_web, "identify_local", forbidden)
    monkeypatch.setattr(client, "prompt_audio", forbidden)

    async def run():
        """仅保留确实属于后续有效问句的语音。"""
        old = await pending_input(session)
        if event == "no_frame":
            old.frame = None
        if event != "superseded_late":
            session._response_done({"id": "automatic", "status": "cancelled"})
        if event == "timeout":
            session._missing_transcript(old)
        elif event == "failed":
            session._transcription(dict(item_id="pending", type="conversation.item.input_audio_transcription.failed"))
        elif event.startswith("superseded"):
            await ask(session, "new", "你在吗")
            answer(session, "new", "在。", 8192, 1200)
        elif event == "stop":
            await ask(session, "stop", "停一下")
        finish_input(session, {"ordinary": "你在吗", "background": "他说什么型号"}.get(event, "这是什么型号"))
        if event == "superseded_late":
            session._response_done({"id": "automatic", "status": "cancelled"})
        assert old.guard.is_set() and not old.check
        assert client.get_reply_text() == ("在。" if event.startswith("superseded") else "")
        np.testing.assert_array_equal(hear(session), .25 if event.startswith("superseded") else 0)
        assert not hear(session).any()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("submitted", [False, True])
@pytest.mark.parametrize("continue_search", [False, True])
def test_photo_narration_paused_at_generation_boundary(monkeypatch, submitted, continue_search):
    """辅助连接已握手时恰好有插话。未发生成请求要等恢复，已发的只收一次回执和结果。"""
    client = phone(consent_web_search=True)
    session = replay(client)
    client.resume_audio["search"] = np.full(1200, -.75, np.float32)
    result = "搜到的相似款是Xbox无线手柄。"
    lookup = AsyncMock(return_value=Evidence(result, {}, "photo"))
    monkeypatch.setattr(phone_web, "identify_local", lookup)
    reached, proceed = asyncio.Event(), asyncio.Event()

    class DelayedSocket(Socket):
        """第一次连接停在 committed 或 created 回执前，重连使用正常连接。"""

        async def recv(self):
            """按实际发出的最后一条请求精准控制挂起时机。"""
            wait_for = "response.create" if submitted else "input_audio_buffer.commit"
            if self.sent and self.sent[-1]["type"] == wait_for and not reached.is_set():
                reached.set()
                await proceed.wait()
            return await super().recv()

    sockets = [DelayedSocket(events(result)), Socket(events(result))]
    monkeypatch.setattr(cloud, "open_socket", lambda _: sockets.pop(0))

    async def run():
        """模拟查图、插入算式和续查决定，原图不重传且同一结果至多生成一次。"""
        photo = await ask(session, "photo", "这是什么型号", frame=b"image")
        answer(session, "photo", "未经核实的原声")
        await asyncio.wait_for(reached.wait(), 1)
        math = await ask(session, "math", "3加5等于几")
        assert photo.guard.suspended
        proceed.set()
        await photo.check
        assert client.stats().get("cloud_prompt_requests", 0) == int(submitted)
        assert bool(photo.pending_narration) is not submitted
        assert not hear(session).any() and not client.get_reply_text()
        answer(session, "math", "八。", -8192, 1200)
        await math.check
        np.testing.assert_array_equal(hear(session), -.25)
        np.testing.assert_array_equal(hear(session), -.75)
        await ask(session, "decision", "接着查" if continue_search else "不用了")
        if continue_search:
            await photo.check
        assert lookup.await_count == 1
        assert client.stats().get("cloud_prompt_requests", 0) == int(submitted or continue_search)
        assert client.stats()["usage_priced"] == 2 + int(submitted or continue_search)
        np.testing.assert_array_equal(hear(session, 6000), -.5 if continue_search else 0)
        assert (result in client.get_reply_text()) is continue_search
        assert not session.turns and not hear(session).any()
        session._cancel_turns()

    asyncio.run(run())
