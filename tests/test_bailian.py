"""百炼适配器的离线协议、授权和双路隔离检查。无外部请求或真实设备。"""

import asyncio
import base64
import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import cv2
import numpy as np
import pytest
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

from src.omni import bailian_client as cloud, bailian_config, bailian_protocol as protocol, bailian_voice
from src.omni import desktop_runtime, gateway_cli
from src.omni.bailian_config import BailianConfig, MODEL
from src.omni.dialogue import playback_stop
from src.omni.media import LiveDevices
from src.omni.phone_media import PhoneDevices
from src.omni.voice_client import GatewayCallbacks
from src.utils.config import Config

CONFIG = BailianConfig("llm-unit.cn-beijing.maas.aliyuncs.com", "offline-credential")


@pytest.fixture
def private_path(monkeypatch, tmp_path):
    """隔离本机密钥路径，不接触开发者的真实配置。"""
    path = tmp_path / "secrets" / "bailian.json"
    monkeypatch.setattr(bailian_config, "CONFIG_PATH", path)
    return path


def test_secret_location_and_wss(private_path, monkeypatch):
    """私有文件可更新，连接凭据只在鉴权头中出现，不写入 URL 或日志。"""
    assert BailianConfig.load() == BailianConfig()
    CONFIG.save()
    assert BailianConfig.load() == CONFIG
    assert CONFIG.api_key not in repr(CONFIG)
    if sys.platform != "win32":
        assert private_path.stat().st_mode & 0o077 == 0
    second = BailianConfig("llm-unit.ap-southeast-1.maas.aliyuncs.com", "replacement")
    second.save()
    assert BailianConfig.load() == second
    monkeypatch.setattr(cloud, "connect", lambda url, **options: (url, options))
    url, options = cloud.open_socket(CONFIG)
    assert url == f"wss://{CONFIG.api_host}/api-ws/v1/realtime?model={MODEL}"
    assert options["host"] == CONFIG.api_host and options["proxy"] is None
    assert options["additional_headers"] == {"Authorization": "Bearer " + CONFIG.api_key}
    assert not options["logger"].isEnabledFor(10)
    private_path.write_text("{" + CONFIG.api_key, encoding="utf-8")
    with pytest.raises(ValueError, match="JSON") as error:
        BailianConfig.load()
    assert CONFIG.api_key not in str(error.value)


@pytest.mark.parametrize("host", [
    "", "dashscope.aliyuncs.com", "trial.cn-beijing.maas.aliyuncs.com",
    "https://" + CONFIG.api_host, CONFIG.api_host + ".invalid",
    "user@" + CONFIG.api_host, CONFIG.api_host + "/path", "x.cn-hongkong.maas.aliyuncs.com",
])
def test_reject_non_workspace_destinations(host):
    """只允许指定地域的百炼专属域名，拒绝 URL、公共域名和越界目标。"""
    with pytest.raises(ValueError, match="API Host"):
        BailianConfig(host, CONFIG.api_key).validate()


@pytest.mark.parametrize("key", ["", "one\r\ntwo", "Bearer token", "中文"])
def test_reject_invalid_credentials(key):
    """错误凭据在联网前失败，提示不拼接输入内容。"""
    with pytest.raises(ValueError, match="API Key"):
        BailianConfig(CONFIG.api_host, key).validate()


def test_audio_clock_and_gateway_packet():
    """两种输入保留本地一秒节拍，云端 100ms 跨块拼接和时钟连续。"""
    samples = np.linspace(-1, 1, 16000, dtype="<f4")
    for cls in (LiveDevices, PhoneDevices):
        live = cls(input_device=None, output_device=None, camera=0, streaming=True)
        live._publish_audio(samples[:1000], 10.0625)
        assert live.audio.empty()
        live._publish_audio(samples[1000:], 11.)
        blocks, stamps = zip(*(live.audio.get_nowait() for _ in range(10)))
        np.testing.assert_array_equal(np.concatenate(blocks), samples)
        np.testing.assert_allclose(stamps, np.arange(101, 111) / 10)
        local = cls(input_device=None, output_device=None, camera=0)
        local.history.extend([(10.4, b"first"), (10.8, b"second")])
        local._publish_audio(samples, 11.)
        packet = local.audio.get_nowait()
        if cls is PhoneDevices:
            packet, jpeg = packet
            assert jpeg == b"first"
        np.testing.assert_array_equal(packet, samples)
    chunk = np.resize(np.array([-1, 0, .25, 1], dtype="<f4"), 1600)
    encoded = protocol.encode_audio(chunk)
    raw = base64.b64decode(encoded)
    assert len(raw) == 3200
    np.testing.assert_array_equal(np.frombuffer(raw, "<i2")[:4], [-32768, 0, 8192, 32767])
    np.testing.assert_allclose(protocol.decode_audio(encoded), chunk, atol=1 / 32768)
    for malformed in ("", "AA==", "invalid!", None):
        with pytest.raises(protocol.BailianError):
            protocol.decode_audio(malformed)
    assert protocol.encode_image(b"\xff\xd8" + bytes(192 * 1024) + b"\xff\xd9") is None


class SyntheticDevices(LiveDevices):
    """保留真实分块和播放回调，硬件输入换成合成波形与两帧模拟画面。"""

    def start(self):
        """两段可触发 WebRTC 的扫频，中间静音一秒，每段都有独立的开口图。"""
        self.now = 0.
        self._clock = lambda: self.now
        self.first = self.publish_frame(np.full((480, 640, 3), 20, np.uint8), stamp=10.)
        self.second = self.publish_frame(np.full((480, 640, 3), 180, np.uint8), stamp=11.5)
        self.publish_frame(np.full((480, 640, 3), 240, np.uint8), stamp=11.6)
        samples = np.zeros(80000, dtype="<f4")
        t = np.arange(8000) / 16000
        samples[:8000] = samples[24000:32000] = .15 * np.sin(2 * np.pi * (140 + 310 * t) * t)
        self._publish_audio(samples, 15.)

    def enqueue_task_output(self, samples, cancellation):
        """模拟第一轮预缓冲，第二轮时调用真实输出回调核对打断效果。"""
        super().enqueue_task_output(samples, cancellation)
        if samples[0] > 0:
            self.now += .3
            self.rendered = np.zeros((4, 1), "<f4")
            self.speaker_callback(self.rendered, 4, None, False)


@pytest.mark.parametrize("cloned", [False, True])
def test_duplex_on_loopback_uses_onset_and_cancels_stale_audio(monkeypatch, private_path, cloned):
    """用回环 WS 传输两个连续话轮，核对图片时刻、打断、用量、字幕和退出。"""
    voice = "Tina"
    if cloned:
        CONFIG.save()
        voice = f"qwen-omni-vc-{bailian_voice._name(CONFIG)}-voice-20261217-abcd"
        bailian_voice._save(CONFIG, bailian_voice.Selection(voice, True))
    monkeypatch.setattr(bailian_voice, "reference_wav", lambda: pytest.fail("实时语音读取了复刻模板"))
    monkeypatch.setattr(bailian_voice, "_post", lambda *_: pytest.fail("实时语音触发了音色操作"))
    captured, inits, packets, transcripts, states = [], [], [], [], []
    callbacks = GatewayCallbacks()
    callbacks.on_state = lambda state, info=None: states.append(state)
    callbacks.on_user_transcript = transcripts.append

    def factory(**options):
        """记录设备构造时机，确保服务配置确认先于采集。"""
        assert inits and options["streaming"]
        captured.append(SyntheticDevices(**options))
        return captured[-1]

    async def handler(ws):
        """模拟百炼服务事件顺序，插话后故意发送带旧 ID 的语音和字幕。"""
        async def send(kind, **details):
            """写入一条模拟百炼服务端 JSON 事件。"""
            await ws.send(json.dumps({"type": kind, **details}))

        async def collect_until(kind, count):
            """按收包序列推进模拟时钟，确认语音持续上行且开口图先于提交到达。"""
            while sum(p["type"] == kind for p in packets) < count:
                packets.append(json.loads(await asyncio.wait_for(ws.recv(), 2)))

        await send("session.created", session={"id": "one", "model": MODEL})
        init = json.loads(await ws.recv())
        inits.append(init)
        await send("session.updated", session=init["session"])
        first = json.loads(await ws.recv())
        packets.append(first)
        await send("input_audio_buffer.speech_started", item_id="a", audio_start_ms=50)
        await collect_until("input_image_buffer.append", 1)
        await send("input_audio_buffer.speech_stopped", item_id="a")
        await send("conversation.item.input_audio_transcription.completed", transcript="这是什么")
        await send("response.created", response={"id": "old"})
        negative = base64.b64encode(np.full(4, -1000, "<i2").tobytes()).decode()
        await send("response.audio.delta", response_id="old", delta=negative)
        await collect_until("input_audio_buffer.append", 16)
        await send("input_audio_buffer.speech_started", item_id="b", audio_start_ms=1550)
        await collect_until("input_image_buffer.append", 2)
        await send("input_audio_buffer.speech_stopped", item_id="b")
        await send("response.created", response={"id": "new"})
        await send("response.done", response={"id": "old", "status": "cancelled"})
        await send("response.audio.delta", response_id="old", delta=negative)
        await send("response.audio_transcript.delta", response_id="old", delta="过期")
        await send("conversation.item.input_audio_transcription.completed", item_id="a", transcript="过期")
        await send("conversation.item.input_audio_transcription.completed", item_id="b", transcript="这又是什么")
        await send("response.audio_transcript.delta", response_id="new", delta="杯子")
        await send("response.text.delta", response_id="new", delta="杯子")
        await send("response.audio_transcript.done", response_id="new", transcript="杯子")
        positive = base64.b64encode(np.full(4, 8192, "<i2").tobytes()).decode()
        await send("response.audio.delta", response_id="new", delta=positive)
        await send("response.done", response={"id": "new", "status": "completed",
                   "usage": {"input_tokens": 10, "output_tokens": 4, "total_tokens": 14, "private": "skip"}})
        async for message in ws:
            packets.append(json.loads(message))

    client = cloud.BailianClient(settings=CONFIG, consent_devices=True, consent_cloud=True, phone_usb=True,
                                 callbacks=callbacks, device_factory=factory, session_seconds=5, retry_limit=0)

    async def scenario():
        """隔离目标为随机本机端口，服务和客户端退出后直接释放。"""
        async with serve(handler, "127.0.0.1", 0) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            monkeypatch.setattr(cloud, "open_socket", lambda settings: connect(url, proxy=None))
            await client.run(max_sessions=1)

    asyncio.run(scenario())
    assert states == ["connecting", "ready", "closed"]
    assert inits[0]["type"] == "session.update"
    assert inits[0]["session"]["audio"]["output"]["voice"] == voice
    assert "base64," not in str(inits)
    assert not {"tools", "ref_audio_base64", "system_prompt"} & inits[0]["session"].keys()
    assert packets[0]["type"] == "input_audio_buffer.append"
    assert len(base64.b64decode(packets[0]["audio"])) == 3200
    assert [base64.b64decode(p["image"]) for p in packets if "image" in p] == [captured[0].first, captured[0].second]
    assert len(packets) == 52
    assert transcripts == ["这是什么", "这又是什么"] and client.get_reply_text() == "杯子"
    assert captured[0].stop_event.is_set()
    np.testing.assert_allclose(captured[0].rendered[:, 0], [.25] * 4)
    stats = client.stats()
    assert stats["total_tokens"] == 14 and stats["played_audio_samples"] == 4 and stats["cloud_audio_samples"] == 8
    assert stats["cleanup_failures"] == 0 and stats["images_sent"] == 2
    assert all(value not in str(stats) for value in ("private", "这是什么", "杯子", CONFIG.api_key, voice))


@pytest.mark.parametrize("consent_devices,consent_cloud", [(False, False), (True, False), (False, True)])
def test_cloud_requires_both_consents(monkeypatch, consent_devices, consent_cloud):
    """两项授权均须显式提供，否则不进行握手、不访问设备。"""
    monkeypatch.setattr(cloud, "open_socket", lambda *_: pytest.fail("没有许可却创建了连接"))
    client = cloud.BailianClient(settings=CONFIG, consent_devices=consent_devices, consent_cloud=consent_cloud)
    with pytest.raises(ValueError, match="云端传输"):
        asyncio.run(client.run(max_sessions=1))


class ScriptedSocket:
    """内存服务回执，用于验证失败清理、重连和纯语音。"""

    def __init__(self, *events):
        """首条事件模拟服务端开放会话，后续按传入顺序投递。"""
        self.events = iter([{"type": "session.created", "session": {"id": "s", "model": MODEL}}, *events])
        self.sent = []
        self.closed = False

    async def __aenter__(self):
        """进入模拟连接。"""
        return self

    async def __aexit__(self, *args):
        """记录退出，异常照常传播。"""
        self.closed = True

    async def recv(self):
        """回执耗尽后模拟无消息等待，允许接收任务被取消。"""
        event = next(self.events, None)
        if isinstance(event, Exception):
            raise event
        if event is None:
            await asyncio.Future()
        return json.dumps(event)

    async def send(self, message):
        """仅暂存合成的事件，不读写开发者数据。"""
        self.sent.append(json.loads(message))


def test_phone_cloud_onset_sends_one_frame_with_evidence_instructions():
    """以真实语音时钟取回开口前的清晰帧，既不多发候选也不发送转身后的新物品。"""
    client = cloud.BailianClient(settings=CONFIG, phone_usb=True)
    devices = PhoneDevices(**client.device_kwargs)
    devices.origin = 0.
    clear = np.full((480, 640, 3), 180, dtype=np.uint8)
    cv2.putText(clear, "TEST LABEL", (165, 240), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (0, 0, 0), 3, cv2.LINE_AA)
    blurred = cv2.GaussianBlur(clear, (0, 0), 2.)
    devices._receive_video(SimpleNamespace(time=1., to_ndarray=lambda format: clear))
    first = devices.latest_video()
    for stamp, image in ((1.067, blurred), (1.133, blurred), (1.20, np.zeros_like(clear))):
        devices._receive_video(SimpleNamespace(time=stamp, to_ndarray=lambda format: image))
    assert first != devices.latest_video()
    socket = ScriptedSocket({"type": "session.updated", "session": protocol.session_options()})
    session = cloud._Conversation(client, socket, devices)
    session.sent_ms, session.last_stamp = 1500, 1.5
    session.onsets.record(1150)

    async def conversation():
        """确认真实会话配置，重复开口事件不可重复发送图片。"""
        await protocol.initialize(socket, phone_usb=True)
        for _ in range(2):
            await session._speech_started({"item_id": "one", "audio_start_ms": 1150})
        await client._stop_devices(devices)

    asyncio.run(conversation())
    assert [ev["type"] for ev in socket.sent] == ["session.update", "input_image_buffer.append"]
    instructions = socket.sent[0]["session"]["instructions"]
    assert all(key in instructions for key in ("型号", "官方配色", "本轮可读", "无法确定", "不用旧图", "续播", "以图搜图"))
    assert "续播" not in protocol.session_options()["instructions"]
    assert base64.b64decode(socket.sent[1]["image"]) == first
    stats = client.stats()
    assert stats["onset_sharper_frames"] == stats["onset_frames"] == stats["images_sent"] == 1
    assert stats["onset_max_age_ms"] == pytest.approx(150.)


@pytest.mark.parametrize("mode", protocol.VAD_MODES)
def test_vad_handshake_requires_selected_mode(mode):
    """三种 VAD 只改变检测方式，保留句末时间，拒绝静默切换和强制抢断。"""
    options = protocol.session_options(vad_mode=mode)
    socket = ScriptedSocket({"type": "session.updated", "session": options})
    asyncio.run(protocol.initialize(socket, vad_mode=mode))
    assert socket.sent[0]["session"]["turn_detection"] == {
        "type": mode, "silence_duration_ms": 600, "create_response": True, "interrupt_response": False}
    assert protocol.session_options()["turn_detection"]["type"] == "server_vad"
    for wrong in ({"type": "other"}, {"type": mode}, {"type": mode, "interrupt_response": False},
                  dict(options["turn_detection"], interrupt_response=True),
                  dict(options["turn_detection"], create_response=False), ["unexpected"]):
        socket = ScriptedSocket({"type": "session.updated", "session": {**options, "turn_detection": wrong}})
        with pytest.raises(protocol.BailianError):
            asyncio.run(protocol.initialize(socket, vad_mode=mode))
    with pytest.raises(ValueError):
        cloud.BailianClient(settings=CONFIG, vad_mode="unrecognized")


class AudioReplay:
    """同一百炼话轮状态机和真实输出回调，事件、时钟、波形均由测试提供。"""

    def __init__(self, *, phone=False):
        """不连接网络和音频设备，仅准备有界缓冲与回调记录。"""
        self.now = 1.
        self.clock_ms = 0
        self.tasks, self.transcripts = [], []
        callbacks = GatewayCallbacks()
        callbacks.on_task_event = lambda state, detail: self.tasks.append(state)
        callbacks.on_user_transcript = self.transcripts.append
        self.client = cloud.BailianClient(settings=CONFIG, callbacks=callbacks, video_enabled=phone, phone_usb=phone)
        self.devices = LiveDevices(**self.client.device_kwargs, clock=lambda: self.now)
        self.session = cloud._Conversation(self.client, None, self.devices)

    def feed(self, *events, image=False):
        """逐批通过协议接收器处理事件，批间允许模拟声卡回调和网络迟到。"""
        self.session.ws = ScriptedSocket(*events, EOFError())
        with pytest.raises(EOFError):
            asyncio.run(self.session.receive())
        assert [p["type"] for p in self.session.ws.sent] == (["input_image_buffer.append"] if image else [])

    def turn(self, item, start=0):
        """提供映射到虚拟时钟的开口时刻，用不同帧标记核对每次发图归属。"""
        self.session.sent_ms = 1200
        self.session.last_stamp = 1.2
        if self.session.onsets:
            # 每次 turn 独立提供音频时钟偏移，既保持虚拟设备时刻也不倒退累计采样。
            self.session.last_stamp = start / 1000 + .6
            jpeg = b"\xff\xd8" + str(item).encode("utf-8") + b"\xff\xd9"
            self.devices.history.append((start / 1000 - .01, jpeg))
            start += self.clock_ms
            self.session.sent_ms = start + 600
            self.clock_ms = self.session.sent_ms + 100
            self.session.onsets.record(start)
        self.feed({"type": "input_audio_buffer.speech_started", "item_id": item, "audio_start_ms": start},
                  {"type": "input_audio_buffer.committed", "item_id": item}, image=bool(self.session.onsets))
        if self.session.onsets:
            assert base64.b64decode(self.session.ws.sent[0]["image"]) == jpeg == self.session.phone.frame

    def render(self, time):
        """取 50 ms 声卡输出，不经过操作系统或耳机。"""
        self.now = time
        block = np.empty((1200, 1), dtype="<f4")
        self.devices.speaker_callback(block, 1200, None, False)
        return block[:, 0]


def transcript(item, text):
    """生成带用户话轮标识的最终转写。"""
    return {"type": "conversation.item.input_audio_transcription.completed", "item_id": item, "transcript": text}


def audio_chunk(rid, value=8192, count=7680):
    """生成带响应标识和确定音量的 24 kHz 单声道合成块。"""
    data = base64.b64encode(np.full(count, value, "<i2").tobytes()).decode()
    return {"type": "response.audio.delta", "response_id": rid, "delta": data}


def test_phone_onsets_require_sustained_sound_and_match_once():
    """100 ms 取包与 30 ms 切句跨边界，回填起点并只给同一开口放行一次。"""
    detector = SimpleNamespace(is_speech=lambda pcm, rate: True)
    onsets = cloud.PhoneOnsets(detector)
    samples = np.zeros(16000, np.float32)
    samples[4800:9600] = .1
    seen = []
    for index, block in enumerate(samples.reshape(-1, 1600), start=1):
        onset = onsets.measure(block, index * 100)
        onsets.record(onset)
        if onset is not None:
            seen.append((index, onset))
    assert seen == [(6, 300)]
    assert not onsets.take(801) and onsets.take(800) and not onsets.take(300)
    onsets.record(1800)
    onsets.record(2650)
    assert onsets.take(2300) and not onsets.take(1800)


@pytest.mark.parametrize("video", [True, False])
def test_non_phone_video_unchanged(video):
    """纯语音不启动发图检测器。桌面摄像头按原协议立即送图。"""
    client = cloud.BailianClient(settings=CONFIG, video_enabled=video)
    devices = LiveDevices(**client.device_kwargs)
    devices.history.append((.5, b"\xff\xd8desk\xff\xd9"))
    s = cloud._Conversation(client, ScriptedSocket(), devices)
    s.sent_ms, s.last_stamp = 800, .8
    asyncio.run(s._speech_started({"item_id": "a", "audio_start_ms": 500}))
    assert s.onsets is None and len(s.ws.sent) == int(video)


def test_late_phone_confirmation_keeps_the_original_image():
    """云端先开口，等到本机确认时已经转身。只允许最初选中的图片，不得复用同一起点。"""
    replay = AudioReplay(phone=True)
    s = replay.session
    s.ws = ScriptedSocket()
    s.sent_ms, s.last_stamp = 1200, 1.2
    first = b"\xff\xd8first\xff\xd9"
    replay.devices.history.append((.89, first))

    async def deliver():
        """模拟两个异步任务先后触发发图和相邻的第二次开口。"""
        await s._speech_started({"item_id": "a", "audio_start_ms": 900})
        assert s.pending_image and not s.ws.sent and s.phone.frame is None
        replay.devices.history.clear()
        replay.devices.history.append((1.1, b"\xff\xd8next\xff\xd9"))
        s.sent_ms, s.last_stamp = 1500, 1.5
        s.onsets.record(1190)
        await asyncio.gather(s._try_image(), s._try_image())
        assert s.phone.frame == first
        s.speaking = False
        await s._speech_started({"item_id": "b", "audio_start_ms": 1400})
        assert s.phone.frame is None and s.pending_image
        s.sent_ms = 2500
        s.onsets.record(1410)
        await s._try_image()

    asyncio.run(deliver())
    assert s.pending_image is None and len(s.ws.sent) == 1
    assert base64.b64decode(s.ws.sent[0]["image"]) == first
    stats = replay.client.stats()
    assert stats["phone_images_no_onset"] == stats["phone_images_delayed"] == 1
    assert stats["phone_image_wait_ms"] == 300


@pytest.mark.parametrize("terminal", ["speech_stopped", "committed", "transcript"])
def test_phone_unconfirmed_image_expires_before_commit(terminal):
    """已提交、结束和已转写的语音都不允许迟到确认补发。旧轮事件不关闭本轮。"""
    replay = AudioReplay(phone=True)
    s = replay.session
    s.sent_ms, s.last_stamp = 900, .9
    replay.devices.history.append((.2, b"\xff\xd8unused\xff\xd9"))
    replay.feed({"type": "input_audio_buffer.speech_started", "item_id": "a", "audio_start_ms": 250},
                {"type": "input_audio_buffer.speech_stopped", "item_id": "older"})
    assert s.pending_image and s.speaking
    event = (transcript("a", "左边还有人") if terminal == "transcript" else
             {"type": "input_audio_buffer." + terminal, "item_id": "a", "audio_end_ms": 750})
    replay.feed(event)
    s.onsets.record(300)
    asyncio.run(s._try_image())
    assert not s.ws.sent and s.pending_image is None
    assert replay.client.stats()["phone_images_no_onset"] == 1
    if terminal != "transcript":
        assert not s.onsets.take(760)
        s.onsets.record(800)
        assert s.onsets.take(820)
    assert cloud._Conversation(replay.client, ScriptedSocket(), replay.devices).onsets.take(250) is False


@pytest.mark.parametrize("phrase,action", [
    ("对面有人", "background"), ("你在吗", "chat"), ("停一下", "stop"),
    ("这是什么", "retry"), ("型号是什么", "retry"), ("请描述整个画面", "retry"),
])
def test_cloud_absent_onset_never_plays_a_visual_guess(monkeypatch, phrase, action):
    """开口未经确认时，闲谈静默、停词有效、语音问题正常、视觉问句仅播放同音色重问提示。"""
    from src.omni import phone_cloud
    replay = AudioReplay(phone=True)
    monkeypatch.setattr(replay.client, "prompt_audio", AsyncMock(return_value=np.full(1200, .5, np.float32)))
    s = replay.session
    s.sent_ms, s.last_stamp = 800, .8
    replay.devices.history.append((.1, b"\xff\xd8old\xff\xd9"))
    replay.feed({"type": "input_audio_buffer.speech_started", "item_id": "a", "audio_start_ms": 150},
                {"type": "input_audio_buffer.committed", "item_id": "a"},
                {"type": "response.created", "response": {"id": "r"}},
                audio_chunk("r", count=1200),
                {"type": "response.audio_transcript.delta", "response_id": "r", "delta": "提前回答"})
    assert not replay.render(1.3).any() and not replay.client.get_reply_text()

    async def finish():
        """字幕、音频和计费回执即使迟到也接受同一条判定。"""
        s._transcription(transcript("a", phrase))
        if s.phone.check:
            await s.phone.check
        s._output(audio_chunk("r", count=1200))
        s._response_done({"id": "r", "status": "completed", "usage": {"input_tokens": 3, "output_tokens": 1}})

    asyncio.run(finish())
    stats = replay.client.stats()
    assert stats["phone_images_no_onset"] == stats["usage_priced"] == 1
    assert "images_sent" not in stats
    if action == "retry":
        assert stats["phone_visual_no_frame"] == 1 and replay.client.get_reply_text() == phone_cloud.NO_FRAME_CUE
        np.testing.assert_array_equal(replay.render(2.), .5)
        assert not replay.render(2.1).any()
    elif action == "chat":
        assert replay.client.get_reply_text() == "提前回答"
        np.testing.assert_array_equal(replay.render(2.), .25)
    else:
        assert stats["playback_stops" if action == "stop" else "phone_background_ignored"] == 1
        assert not replay.render(2.).any() and not replay.client.get_reply_text()


@pytest.mark.parametrize("order", ["before", "after_text", "after_audio", "after_done"])
def test_silent_stop_is_scoped_to_current_turn(order):
    """用户最终转写可先到或迟到，停词撤销排队音频，重复回执和旧响应不影响下一问。"""
    replay = AudioReplay()
    replay.turn("a")
    stop = transcript("a", "停一下。")
    created = {"type": "response.created", "response": {"id": "one"}}
    caption = {"type": "response.audio_transcript.delta", "response_id": "one", "delta": "确认"}
    done = {"type": "response.done", "response": {"id": "one", "status": "completed", "usage": {"total_tokens": 7}}}
    if order == "before":
        replay.feed(stop)
    replay.feed(created)
    if order != "after_done":
        replay.feed(caption)
    if order == "after_text":
        replay.feed(stop)
    replay.feed(*[audio_chunk("one") for _ in range(4)])
    if order == "after_done":
        replay.feed(done)
    assert not replay.render(1.05).any()
    replay.feed(stop, stop, caption, audio_chunk("one"))
    if order != "after_done":
        replay.feed(done)
    assert not replay.session.awaiting_reply
    assert not replay.render(1.25).any()
    assert replay.client.get_reply_text() == ""
    assert replay.tasks == ["playback_stopped"] and replay.transcripts == ["停一下。"]
    assert replay.client.stats()["playback_stops"] == 1
    assert replay.client.stats()["total_tokens"] == 7
    replay.turn("b")
    replay.feed(transcript("b", "三加五"), {"type": "response.created", "response": {"id": "two"}},
                stop, caption, audio_chunk("one", -8192),
                {"type": "response.text.delta", "response_id": "two", "delta": "八"},
                audio_chunk("two", count=1200),
                {"type": "response.done", "response": {"id": "two", "status": "completed"}})
    np.testing.assert_array_equal(replay.render(1.3), .25)
    assert replay.client.get_reply_text() == "八" and replay.tasks == ["playback_stopped"]


@pytest.mark.parametrize("failed", [False, True])
def test_early_caption_resumes_without_blocking_audio(failed):
    """转写晚于回复或转写失败时，普通话轮的字幕只补发一次，音频不延长等待。"""
    replay = AudioReplay()
    replay.turn("a")
    replay.feed({"type": "response.created", "response": {"id": "one"}},
                {"type": "response.text.delta", "response_id": "one", "delta": "早"},
                audio_chunk("one"))
    assert not replay.client.get_reply_text()
    np.testing.assert_array_equal(replay.render(1.15), .25)
    if failed:
        replay.feed({"type": "conversation.item.input_audio_transcription.failed", "item_id": "a"})
        assert replay.tasks == ["transcription_rejected"]
    else:
        replay.feed(transcript("a", "你好"))
    replay.feed({"type": "response.text.delta", "response_id": "one", "delta": "上好"})
    assert replay.client.get_reply_text() == "早上好"


def test_stop_homophone_requires_playback_overlap():
    """合成停词误转成「听一下」仅在播报重叠时静默，其他话语不改写。"""
    for phrase in ["停", "停一下，停一下！", "先停一下", "别说了", "停止播报"]:
        assert playback_stop(phrase)
    for phrase in ["听一下音乐", "停一下是什么意思", "不要停一下", "先停一下然后继续", "嗯", ""]:
        assert not playback_stop(phrase, interrupting=True)
    assert not playback_stop("听一下。") and not playback_stop("聽一下。")
    replay = AudioReplay()
    replay.turn("a")
    replay.feed(transcript("a", "听一下。"), {"type": "response.created", "response": {"id": "one"}},
                audio_chunk("one"), *[audio_chunk("one", -8192) for _ in range(3)])
    np.testing.assert_array_equal(replay.render(1.), .25)
    replay.turn("b", 1020)
    replay.feed(transcript("b", "听一下。"), {"type": "response.created", "response": {"id": "two"}},
                audio_chunk("two"))
    assert not replay.render(1.25).any() and replay.tasks == ["playback_stopped"]
    assert replay.transcripts == ["听一下。", "听一下。"]


def test_prebuffer_release_does_not_carry_to_next_turn():
    """前一轮提前起播不会放行下一轮单块，确认前后每个采样都与首包阈值一致。"""
    replay = AudioReplay()
    replay.turn("a")
    replay.feed(transcript("a", "请回答"), {"type": "response.created", "response": {"id": "one"}},
                *[audio_chunk("one", -8192) for _ in range(4)])
    replay.feed({"type": "response.done", "response": {"id": "one", "status": "completed"}})
    for _ in range(4 * 7680 // 1200):
        np.testing.assert_array_equal(replay.render(1.), -.25)
    np.testing.assert_array_equal(replay.render(1.1), np.r_[np.full(720, -.25), np.zeros(480)])
    replay.turn("b", 650)
    replay.feed(transcript("b", "你在吗"), {"type": "response.created", "response": {"id": "two"}},
                audio_chunk("two"))
    assert not replay.render(1.15).any() and not replay.tasks
    np.testing.assert_array_equal(replay.render(1.26), .25)


@pytest.mark.parametrize("arrivals,first_ms", [
    ((0, 0, 0, 0), 0), ((0, 10, 20, 40), 50), ((0, 420, 420, 420), 150),
    ((0, 0, 700, 700), 150), ((0, 0, 0, 1050), 150),
])
def test_cloud_playback_starts_by_original_deadline(arrivals, first_ms):
    """快包达到阈值就放行，慢包只等原有上限，验证音量、顺序和句中连续性。"""
    replay = AudioReplay()
    replay.turn("a")
    replay.feed(transcript("a", "请回答"), {"type": "response.created", "response": {"id": "one"}})
    levels = [.25, -.25, .5, -.5]
    blocks = []
    for ms in range(0, 1500, 10):
        replay.now = 1 + ms / 1000
        for arrival, level in zip(arrivals, levels):
            if ms == arrival:
                replay.feed(audio_chunk("one", int(level * 32768)))
        if ms % 50 == 0:
            blocks.append(replay.render(replay.now))
    pcm = np.concatenate(blocks)
    start = first_ms * 24
    expected = np.repeat(levels, 7680)
    assert not pcm[:start].any() and not pcm[start + len(expected):].any()
    np.testing.assert_array_equal(pcm[start:start + len(expected)], expected)
    assert replay.devices.playback_resume_gap_events == 0
    assert replay.devices.played_samples == len(expected)


@pytest.mark.parametrize("event", [
    {"type": "error", "error": {"code": "InvalidApiKey", "message": CONFIG.api_key}},
    {"type": "session.updated", "session": {**protocol.session_options(), "model": "other"}},
    {"type": "session.updated", "session": {**protocol.session_options(), "audio": {
        "output": {"format": {"type": "wav"}}}}},
    {"type": "session.updated", "session": {**protocol.session_options(), "turn_detection": None}},
])
def test_rejected_handshake_never_opens_devices(event, monkeypatch):
    """凭据错误或协议不符应明确终止，不重试、不打印原始服务报文。"""
    socket = ScriptedSocket(event)
    calls = []
    monkeypatch.setattr(cloud, "open_socket", lambda *_: calls.append(1) or socket)
    client = cloud.BailianClient(settings=CONFIG, consent_devices=True, consent_cloud=True,
                                 device_factory=lambda **kw: pytest.fail("协议未确认即开启设备"))
    with pytest.raises(protocol.BailianError) as error:
        asyncio.run(client.run(max_sessions=1))
    assert CONFIG.api_key not in str(error.value) and socket.closed and len(calls) == 1


def test_reconnect_no_video_and_no_replay(monkeypatch):
    """断开后先释放设备再建会话，纯语音不发图片或跨轮注入历史对话。"""
    ready = {"type": "session.updated", "session": protocol.session_options(vad_mode="semantic_vad_ec")}
    first = ScriptedSocket(ready, ConnectionError("中断"))
    second = ScriptedSocket(ready, {"type": "input_audio_buffer.speech_started", "audio_start_ms": 0},
                            {"type": "input_audio_buffer.speech_stopped"},
                            {"type": "response.created", "response": {"id": "good"}},
                            {"type": "response.done", "response": {"id": "good", "status": "completed"}})
    devices = []

    def open_session(settings):
        """第二次握手时旧连接和设备必须已回收。"""
        if not devices:
            return first
        assert len(devices) == 1 and devices[0].stop_event.is_set() and first.closed
        return second

    def factory(**kwargs):
        """每一代独立构造合成采集队列。"""
        devices.append(SyntheticDevices(**kwargs))
        return devices[-1]

    monkeypatch.setattr(cloud, "open_socket", open_session)
    client = cloud.BailianClient(settings=CONFIG, consent_cloud=True, consent_devices=True, retry_limit=1,
                                 device_factory=factory, session_seconds=5, video_enabled=False, vad_mode="semantic_vad_ec")
    asyncio.run(client.run(max_sessions=1))
    assert first.sent[0]["session"] == second.sent[0]["session"]
    assert first.sent[0]["session"]["turn_detection"]["type"] == "semantic_vad_ec"
    assert len(second.sent) == 51 and all("image" not in message for message in second.sent)
    assert second.closed and client.stats()["sessions_started"] == 2
    assert all(d.stop_event.is_set() for d in devices)


@pytest.mark.parametrize("args", [
    ["--backend", "bailian", "--consent-devices"],
    ["--backend", "bailian", "--consent-cloud"],
    ["--backend", "bailian", "--consent-cloud", "--consent-devices"],
    ["--backend", "bailian", "--consent-cloud", "--input-file", "never-read.wav"],
    ["--consent-cloud", "--consent-devices"],
    ["--bailian-vad", "semantic_vad", "--consent-devices"],
    ["--backend", "bailian", "--gui", "--bailian-vad", "semantic_vad"],
])
def test_cli_rejects_unsafe_options_before_camera(private_path, monkeypatch, args):
    """终端未授权、缺少配置、冲突参数均不能触发摄像头探测或网络。"""
    monkeypatch.setattr(gateway_cli, "request_camera_permission", lambda *_: pytest.fail("意外访问摄像头"))
    monkeypatch.setattr(cloud, "open_socket", lambda *_: pytest.fail("意外访问百炼"))
    with pytest.raises(SystemExit) as result:
        gateway_cli.main(args)
    assert result.value.code == 2


def test_cli_and_desktop_choose_only_cloud(private_path, monkeypatch, tmp_path):
    """终端和桌面共用百炼配置与设备参数，云端无引用音、记忆和任务回调。"""
    CONFIG.save()
    options = []

    class Stub:
        """替换实际云连接，仅记录入口传参。"""
        def __init__(self, **kwargs):
            """保留选中的设备选项。"""
            options.append(kwargs)

        def start(self, timeout):
            """模拟桌面启动确认。"""
            return True

        def stop(self):
            """模拟完整停止。"""

        async def run(self, max_sessions):
            """模拟终端启动并结束。"""

        def stats(self):
            """仅回传数值使用量。"""
            return {"total_tokens": 2}

    for module in (gateway_cli, desktop_runtime):
        monkeypatch.setattr(module, "BailianClient", Stub)
        monkeypatch.setattr(module, "GatewayClient", lambda **kw: pytest.fail("同时启动了本地服务"))
    report = tmp_path / "usage.json"
    assert gateway_cli.main(["--backend", "bailian", "--consent-cloud", "--consent-devices",
        "--phone-usb", "--output-device", "7", "--bailian-vad", "semantic_vad", "--report", str(report)]) == 0
    data = report.read_text(encoding="utf-8")
    assert CONFIG.api_key not in data and CONFIG.api_host not in data
    assert json.loads(data)["backend"] == "bailian" and "m0_acceptance" not in data
    assert json.loads(data)["vad_mode"] == options[0]["vad_mode"] == "semantic_vad"
    runtime = desktop_runtime.DesktopRuntime()
    cfg = Config(omni_backend="bailian", gateway_phone_usb=True, gateway_consent_devices=True,
                 gateway_output_device=7, omni_ref_audio="missing.wav")
    with pytest.raises(ValueError, match="同意"):
        runtime.start(cfg)
    cfg.bailian_consent = True
    runtime.start(cfg)
    runtime._memory_changed(1, True)
    runtime.stop()
    assert len(options) == 2
    for selected in options:
        assert selected["settings"] == CONFIG and selected["consent_cloud"]
        assert selected["phone_usb"] and selected["output_device"] == 7
        assert not {"memory_provider", "ref_audio_path", "context_provider", "task_submitter", "brain_url"} & selected.keys()


@pytest.mark.parametrize("echo", [None, "Tina", "different"])
def test_clone_confirmation_before_devices(private_path, monkeypatch, echo):
    """专属声音必须由服务端原样确认，否则拒绝开启采集及回落其他音色。"""
    CONFIG.save()
    ident = f"qwen-omni-vc-{bailian_voice._name(CONFIG)}-voice-20261217-abcd"
    bailian_voice._save(CONFIG, bailian_voice.Selection(ident, True))
    options = protocol.session_options()
    if echo is None:
        del options["audio"]["output"]["voice"]
    else:
        options["audio"]["output"]["voice"] = echo
    socket = ScriptedSocket({"type":"session.updated", "session":options})
    monkeypatch.setattr(cloud, "open_socket", lambda *_: socket)
    client = cloud.BailianClient(settings=CONFIG, consent_devices=True, consent_cloud=True,
                                 device_factory=lambda **kw: pytest.fail("音色未确认即启动设备"))
    with pytest.raises(protocol.BailianError, match="音色") as error:
        asyncio.run(client.run(max_sessions=1))
    assert ident not in str(error.value)
    assert socket.closed and socket.sent[0]["session"]["audio"]["output"]["voice"] == ident


@pytest.mark.parametrize("region,expected", [("cn-beijing", .003225), ("ap-southeast-1", .0036348)])
def test_omni_price_uses_region_and_token_modalities(region, expected):
    """分别对图片文字、输入音频、输出文字和语音定价，拒绝回执中的额外隐私字段。"""
    cfg = BailianConfig(f"llm-test.{region}.maas.aliyuncs.com", "offline")
    client = cloud.BailianClient(settings=cfg)
    session = cloud._Conversation(client, None, None)
    session._response_done({"id": "late", "status": "cancelled", "usage": {
        "input_tokens": 1000, "output_tokens": 100, "total_tokens": 1100,
        "input_tokens_details": {"audio_tokens": 200, "text_tokens": 400, "image_tokens": 400, "secret": "skip"},
        "output_tokens_details": {"text_tokens": 50, "audio_tokens": 50},
    }})
    stats = client.stats()
    assert stats["usage_priced"] == 1 and stats["input_audio_tokens"] == 200
    assert stats["input_non_audio_tokens"] == 800 and stats["output_text_tokens"] == 50
    assert stats["omni_cny_min"] == stats["omni_cny_max"] == pytest.approx(expected)
    assert all(value not in str(stats) for value in ("secret", "late", "skip", cfg.api_host, cfg.api_key))


def test_omni_price_combines_partial_split_and_cancelled_usage():
    """逐轮处理混合明细，旧话轮迟到的已计费用量不应丢失，也不影响当前回应。"""
    from src.omni.bailian_usage import cost_note
    replay = AudioReplay()
    replay.turn("x")
    replay.feed({"type": "response.created", "response": {"id": "active"}},
                {"type": "response.done", "response": {"id": "past", "status": "cancelled", "usage": {
                    "input_tokens": 100, "output_tokens": 25,
                    "input_tokens_details": {"audio_tokens": 40},
                    "output_tokens_details": {"text_tokens": 25}}}})
    assert replay.session.response_id == "active"
    replay.feed({"type": "response.done", "response": {"id": "past", "status": "cancelled",
                 "usage": {"input_tokens": 100, "output_tokens": 25}}})
    replay.feed({"type": "response.done", "response": {"id": "active", "status": "completed",
                 "usage": {"input_tokens": 200, "output_tokens": 50, "total_tokens": 250}}})
    stats = replay.client.stats()
    assert stats["usage_priced"] == 2
    assert stats["input_unsplit_tokens"] == 200 and stats["output_unsplit_tokens"] == 50
    assert stats["omni_cny_min"] == pytest.approx((60 * 1.5 + 40 * 6 + 25 * 4.5 + 200 * 1.5 + 50 * 4.5) / 1e6)
    assert stats["omni_cny_max"] == pytest.approx((60 * 1.5 + 40 * 6 + 25 * 4.5 + 200 * 6 + 50 * 12) / 1e6)
    assert "估算" in cost_note(stats) and "–" in cost_note(stats)


@pytest.mark.parametrize("usage", [None, [], {"total_tokens": 7}, {"input_tokens": True, "output_tokens": 2},
                                  {"input_tokens": 10, "output_tokens": 2, "total_tokens": 15}])
def test_unpriceable_receipt_does_not_claim_free_usage(usage):
    """只有总数、损坏或缺失的回执不能当成零元，也不能覆盖已有估算。"""
    from src.omni.bailian_usage import cost_note
    replay = AudioReplay()
    replay.session._response_done({"id": "stale", "usage": usage})
    stats = replay.client.stats()
    assert stats["usage_missing"] == 1 and "omni_cny_max" not in stats
    assert "未知" in cost_note(stats)
    replay.session._response_done({"id": "new", "usage": {"input_tokens": 100, "output_tokens": 10,
                                  "input_tokens_details": {"audio_tokens": 101}}})
    assert replay.client.stats()["input_unsplit_tokens"] == 100
    assert "1 个响应未计价" in cost_note(replay.client.stats())


def complete_phone_reply(replay, *, status="completed", count=2400):
    """完成一次手机物品问答的生成，先交付 1200 个标记采样，余量由测试控制。"""
    replay.turn("a")
    replay.feed(transcript("a", "这是什么"), {"type": "response.created", "response": {"id": "old"}},
                audio_chunk("old", count=count))
    np.testing.assert_array_equal(replay.render(1.2), .25)
    replay.feed({"type": "response.done", "response": {"id": "old", "status": status}})


def preview_event(stash, *, text="", item="b", event_id="p1"):
    """服务端的中间转写是完整快照，文字始终随输入项和事件 ID 传递。"""
    return {"type": "conversation.item.input_audio_transcription.delta", "event_id": event_id,
            "item_id": item, "content_index": 0, "text": text, "stash": stash}


def preview_turn(*, scene="same"):
    """生成一条已播一半的视觉答复和下一句开口，取景不变时两次 JPEG 仍各不相同。"""
    replay = AudioReplay(phone=True)
    view = object()
    devices, s = replay.devices, replay.session
    devices.opening_at = lambda stamp: (devices.frame_at(stamp), view)
    complete_phone_reply(replay)
    if scene == "changed":
        view = object()
    elif scene == "unknown":
        view = None
    elif scene == "expired":
        np.testing.assert_array_equal(replay.render(1.25), .25)
        s.phone.last_visual -= 4
    s.sent_ms, s.last_stamp = 1200, 1.62
    devices.history.append((1.21, b"\xff\xd8opening\xff\xd9"))
    replay.feed({"type": "input_audio_buffer.speech_started", "item_id": "b", "audio_start_ms": 800})
    devices.history.append((1.5, b"\xff\xd8later\xff\xd9"))
    assert s.pending_image and s.phone.frame is None
    return replay


def advance_image(replay, ms, *, onset=False, send=False):
    """模拟下一批音频到达，并发的两次尝试必须至多发出同一张开口图。"""
    s = replay.session
    s.sent_ms = ms
    s.ws = ScriptedSocket()
    if onset:
        s.onsets.record(1010)

    async def deliver():
        """让收包与发包任务争用同一个候选。"""
        await asyncio.gather(s._try_image(), s._try_image())

    asyncio.run(deliver())
    assert len(s.ws.sent) == int(send)
    if send:
        assert base64.b64decode(s.ws.sent[0]["image"]) == s.phone.frame == b"\xff\xd8opening\xff\xd9"


@pytest.mark.parametrize("confirmed", [True, False])
@pytest.mark.parametrize("phrase,expected", [("左边有人在走", .25), ("别说了", 0), ("请算一加一", -.25)])
def test_phone_preview_can_skip_an_image_but_never_decide_playback(confirmed, phrase, expected):
    """已确认文字或相邻两包的一致草稿可省图。播放仍等整句决定，最终的语音问题也能出声。"""
    replay = preview_turn()
    s = replay.session
    replay.feed(preview_event("讲" if confirmed else "不用停", text="不用停，继续" if confirmed else ""))
    advance_image(replay, 1400, onset=True)
    assert not s.onsets.take(1010)
    np.testing.assert_array_equal(replay.render(1.7), .25)
    if not confirmed:
        s.sent_ms = 1500
        replay.feed(preview_event("不用停，继续说", event_id="p2"))
    advance_image(replay, 1600)
    assert s.pending_image
    advance_image(replay, 1800)
    assert not s.pending_image and s.phone.frame is None and not replay.render(1.9).any()
    assert replay.transcripts == ["这是什么"] and not replay.tasks
    replay.feed(preview_event("这是什么", event_id="late"),
                {"type": "input_audio_buffer.committed", "item_id": "b"},
                {"type": "response.created", "response": {"id": "new"}}, audio_chunk("new", -8192, 1200),
                transcript("b", phrase), {"type": "response.done", "response": {"id": "new", "status": "completed"}})
    np.testing.assert_array_equal(replay.render(2.), min(0, expected))
    assert not replay.render(2.05).any()
    stats = replay.client.stats()
    assert stats["phone_images_same_view"] == stats["phone_images_preview_seen"] == 1
    assert stats["images_sent"] == stats["phone_images_filtered"] == stats["images_skipped"] == 1
    assert stats.get("playback_stops", 0) == int(not expected)
    assert "phone_images_no_onset" not in stats and "phone_background_images_sent" not in stats
    assert "phone_images_filter_misses" not in stats and "不用停" not in str(stats)


@pytest.mark.parametrize("scene", ["changed", "unknown", "expired"])
def test_phone_new_view_or_unprotected_reply_ignores_preview(scene):
    """换物、仅有预览历史和已过保护期时，已有明确旁白词头也不推迟发图。"""
    replay = preview_turn(scene=scene)
    replay.feed(preview_event("", text="今天早上"))
    advance_image(replay, 1400, onset=True, send=True)
    assert "phone_images_same_view" not in replay.client.stats()


@pytest.mark.parametrize("events", [
    [], [preview_event("明天", item="a")], [preview_event("别说了")],
    [preview_event("停一下")], [preview_event("这是什么牌子", text="我说")],
    [preview_event("", text="我说")], [preview_event("你听我说")], [preview_event("我在后面")],
    [preview_event("请问")], [preview_event("明天", text=None)],
    [dict(preview_event("明天"), content_index=False)], [preview_event("今天" * 50)],
])
def test_phone_preview_missing_unrelated_or_uncertain_never_holds_image(events):
    """缺少本轮证据、明确要看东西、停词开头或无效快照均沿用原发图时间。"""
    replay = preview_turn()
    replay.feed(*events)
    advance_image(replay, 1400, onset=True, send=True)
    replay.feed(preview_event("", text="明天早上", event_id="late"))
    assert replay.transcripts == ["这是什么"] and not replay.tasks
    stats = replay.client.stats()
    assert stats["phone_images_same_view"] == 1 and "phone_images_preview_delayed" not in stats


@pytest.mark.parametrize("revised", ["这是什么", "今天看到的是什么", "明天这台是什么型号", "停一下"])
def test_phone_revised_preview_releases_only_original_frame(revised):
    """纠正临时草稿或后接视觉线索时立即发原图，忽略上一句与重复事件。"""
    replay = preview_turn()
    s = replay.session
    replay.feed(preview_event("明天"))
    advance_image(replay, 1400, onset=True)
    s.sent_ms = 1500
    replay.feed(preview_event("明天早", event_id="p2"), preview_event("这是什么", item="a", event_id="p3"))
    assert s.pending_image
    np.testing.assert_array_equal(replay.render(1.6), .25)
    replay.feed(preview_event(revised, event_id="p4"), preview_event("明天", event_id="p2"), image=True)
    assert base64.b64decode(s.ws.sent[0]["image"]) == b"\xff\xd8opening\xff\xd9"
    assert replay.transcripts == ["这是什么"] and not replay.tasks and not replay.render(1.7).any()
    advance_image(replay, 1700)
    stats = replay.client.stats()
    assert stats["phone_images_preview_delayed"] == 1 and stats["phone_image_preview_wait_ms"] == 100
    assert stats["phone_image_wait_ms"] == 300 and "phone_images_filtered" not in stats


@pytest.mark.parametrize("repeated", ["duplicate_id", "same_packet", "different_prefix", "single"])
def test_phone_preview_requires_independent_agreement(repeated):
    """重复事件、同包多次、互相改写的词头和单一草稿都不能当成两次独立证据。"""
    replay = preview_turn()
    replay.feed(preview_event("明天早"))
    if repeated == "same_packet":
        replay.feed(preview_event("明天早", event_id="p2"))
    advance_image(replay, 1400, onset=True)
    if repeated == "duplicate_id":
        replay.feed(preview_event("明天早"))
    elif repeated == "different_prefix":
        replay.feed(preview_event("今天早", event_id="p2"))
    advance_image(replay, 1800, send=True)
    assert replay.client.stats()["phone_image_preview_wait_ms"] == 400


def test_phone_preview_cannot_replace_or_extend_onset_confirmation():
    """有草稿仍须本机确认。距一秒不足一包时，有疑问立即发图，不等到过期。"""
    replay = preview_turn()
    replay.feed(preview_event("明天"))
    advance_image(replay, 1600)
    assert replay.session.pending_image and not replay.session.phone.frame
    advance_image(replay, 1750, onset=True, send=True)
    assert "phone_images_preview_delayed" not in replay.client.stats()


def test_phone_preview_releases_candidate_before_network_wait():
    """证据被改写后发图，发送等待期间的新音频与迟到草稿不得重复发送或挪用开口图。"""
    replay = preview_turn()
    replay.feed(preview_event("我没有"))
    advance_image(replay, 1400, onset=True)
    s = replay.session

    async def race():
        """将一次模拟发送挂起到另一个协程完成取音处理。"""
        sending, release = asyncio.Event(), asyncio.Event()
        socket = s.ws = ScriptedSocket(preview_event("我没有看清", event_id="p2"), EOFError())
        send = socket.send

        async def slow_send(message):
            """在模拟写入内存之前主动让出事件循环。"""
            sending.set()
            await release.wait()
            await send(message)

        socket.send = slow_send
        s.sent_ms = 1500
        receiver = asyncio.create_task(s.receive())
        await asyncio.wait_for(sending.wait(), 1)
        assert s.pending_image is None
        s.sent_ms = 1600
        await s._try_image()
        release.set()
        with pytest.raises(EOFError):
            await receiver

    asyncio.run(race())
    assert len(s.ws.sent) == 1 and base64.b64decode(s.ws.sent[0]["image"]) == b"\xff\xd8opening\xff\xd9"
    assert replay.client.stats()["phone_image_preview_wait_ms"] == 100


@pytest.mark.parametrize("opening,revised,skip", [
    ("明天", "明天要用的", False), ("今天", "今天", False), ("明天", "明天早上", True),
    ("你先", "你先走", True), ("我没", "我没有", False), ("我没", "我没有说", True),
    ("你別", "你別停", True), ("请各位", "请各位看这边", False), ("我已经", "我已经把标签", False),
])
def test_phone_preview_needs_a_specific_phrase_and_no_visual_clue(opening, revised, skip):
    """常见开头不能单独排除后半句追问。跨包对齐后还要核对当前完整快照。"""
    replay = preview_turn()
    replay.feed(preview_event(opening))
    advance_image(replay, 1400, onset=True)
    s = replay.session
    s.sent_ms = 1500
    early = not skip and revised not in ("今天", "我没有")
    replay.feed(preview_event(revised, event_id="updated"), image=early)
    advance_image(replay, 1800, send=not skip and not early)
    assert (s.phone.frame is None) == skip
    assert replay.client.stats().get("phone_images_filtered", 0) == int(skip)


@pytest.mark.parametrize("terminal", ["speech_stopped", "committed", "stop", "expired"])
def test_phone_preview_never_extends_original_window(terminal):
    """已确认开口后关闭或超时单独记账，不算未匹配或节省的图片。"""
    replay = preview_turn()
    replay.feed(preview_event("今天"))
    s = replay.session
    advance_image(replay, 1400, onset=True)
    if terminal == "stop":
        replay.client._stop.set()
    elif terminal != "expired":
        replay.feed({"type": "input_audio_buffer." + terminal, "item_id": "b"})
    advance_image(replay, 1900 if terminal == "expired" else 1500)
    assert not s.pending_image and not s.onsets.take(1010)
    replay.feed(preview_event("这是什么", event_id="new"))
    stats = replay.client.stats()
    assert stats["phone_images_preview_expired"] == stats["images_skipped"] == 1
    assert "phone_images_no_onset" not in stats and "phone_images_filtered" not in stats


@pytest.mark.parametrize("phrase", ["这是什么", "我说的是这台手机，它是什么颜色？"])
def test_phone_filtered_visual_question_needs_retry(monkeypatch, phrase):
    """直到提交后才识别出追问时单列误挡，不交付早到或迟到的缺图猜测。"""
    from src.omni import phone_cloud
    replay = preview_turn()
    monkeypatch.setattr(replay.client, "prompt_audio", AsyncMock(return_value=np.full(1200, .5, np.float32)))
    replay.feed(preview_event("", text="你先走"))
    advance_image(replay, 1600, onset=True)
    advance_image(replay, 1800)
    replay.feed({"type": "input_audio_buffer.committed", "item_id": "b"},
                {"type": "response.created", "response": {"id": "r"}}, audio_chunk("r", -8192, 1200))
    s = replay.session

    async def finish():
        """缺图提示和旧回复共用同一套取消保护。"""
        s._transcription(transcript("b", phrase))
        await s.phone.check
        s._output(audio_chunk("r"))
        s._response_done({"id": "r", "status": "completed"})

    asyncio.run(finish())
    assert replay.client.get_reply_text() == phone_cloud.NO_FRAME_CUE
    np.testing.assert_array_equal(replay.render(1.9), .25)
    np.testing.assert_array_equal(replay.render(2.), .5)
    assert not replay.render(2.1).any()
    stats = replay.client.stats()
    assert stats["phone_visual_no_frame"] == stats["phone_images_filter_misses"] == stats["phone_images_filtered"] == 1


@pytest.mark.parametrize("phrase,expected", [
    ("对面往前冲了", .25), ("右边还有人", .25), ("停一下", 0), ("这是什么", -.25),
    ("请你不要停一下", .25), ("停一下这个词怎么写", .25), ("停止播報", 0),
    ("别说了，停", 0), ("停，别说了", 0), ("六加七呢？", -.25),
    ("这是一个什么东西", -.25), ("你看到的是什么", -.25),
    ("请描述整个画面", -.25), ("你在吗", -.25),
])
@pytest.mark.parametrize("early", [False, True])
def test_phone_bailian_keep_playing_while_deciding(phrase, expected, early):
    """先到的新声音不能提前交付，旧声在后台判断期间按原速播完。"""
    replay = AudioReplay(phone=True)
    complete_phone_reply(replay)
    replay.turn("b", 1190)
    np.testing.assert_array_equal(replay.render(1.3), .25)
    replay.feed({"type": "response.created", "response": {"id": "new"}})
    caption = "十三。" if phrase == "六加七呢？" else "新回答"
    new = [audio_chunk("new", -8192, 1200), {"type": "response.audio_transcript.delta",
                                          "response_id": "new", "delta": caption}]
    if early:
        replay.feed(*new)
        assert not replay.render(1.6).any() and not replay.client.get_reply_text()
    async def finish():
        """以同一个事件循环交付最终转写和回执，算式必须完整核验语音字幕后才能出声。"""
        session = replay.session
        done = {"id": "new", "status": "completed", "usage": {"input_tokens": 16, "output_tokens": 4}}
        session.ws = ScriptedSocket(transcript("b", phrase), *([] if early else new),
                                    {"type": "response.done", "response": done}, EOFError())
        with pytest.raises(EOFError):
            await session.receive()
        assert not session.ws.sent
        if session.turn.check:
            await session.turn.check

    asyncio.run(finish())
    np.testing.assert_array_equal(replay.render(2.), min(0, expected))
    assert replay.client.get_reply_text() == (caption if expected < 0 else "")
    assert replay.client.stats()["usage_priced"] == 1
    assert replay.client.stats().get("playback_stops", 0) == int(expected == 0)
    if expected > 0:
        assert replay.devices.phone_pause_events == replay.devices.phone_resume_events == 0
        assert replay.transcripts == ["这是什么"]
    assert not replay.render(2.1).any()


def test_cloud_phone_cancelled_audio_is_never_restarted():
    """服务端只生成了一部分就取消时，不续播断句，也不播放偶发环境应声。"""
    replay = AudioReplay(phone=True)
    complete_phone_reply(replay, status="cancelled")
    replay.turn("b")
    replay.feed(transcript("b", "我过去了"), {"type": "response.created", "response": {"id": "other"}},
                audio_chunk("other", -8192, 1200))
    assert not replay.render(3.).any()
    assert "phone_interrupt_resumed" not in replay.client.stats()


@pytest.mark.parametrize("old_first", [True, False])
@pytest.mark.parametrize("phrase,start,stop", [
    ("停一下", 1190, True), ("听一下", 1220, True), ("听一下", 1190, False),
    ("不要停一下", 1220, False), ("这个是什么牌子", 1220, False),
])
def test_cloud_phone_pending_stop_keeps_its_own_overlap(old_first, phrase, start, stop):
    """前一句转写与后一句旁白乱序到达。旧项只许停掉原答，不借用后一句的重叠或回复。"""
    replay = AudioReplay(phone=True)
    complete_phone_reply(replay, count=4800)
    replay.turn("b", start)
    replay.feed({"type": "response.created", "response": {"id": "b-reply"}},
                audio_chunk("b-reply", -8192, 1200), {"type": "response.audio_transcript.delta",
                                                      "response_id": "b-reply", "delta": "早到字幕"})
    old = replay.session.phone
    assert old.audio and old.frame and old.spoken
    replay.turn("c", 1240 if start == 1190 else 1500)
    assert old.audio and old.frame == b"\xff\xd8b\xff\xd9" and old.spoken
    replay.feed({"type": "response.created", "response": {"id": "c-reply"}},
                audio_chunk("c-reply", -8192))
    events = [transcript("b", phrase), transcript("c", "对面往前冲了")]
    if not old_first:
        events.reverse()
    replay.feed(events[0])
    np.testing.assert_array_equal(replay.render(1.7), 0 if stop and old_first else .25)
    replay.feed(events[1], transcript("b", "停一下"), audio_chunk("c-reply"),
                {"type": "response.done", "response": {"id": "c-reply", "status": "completed"}},
                {"type": "response.done", "response": {"id": "b-reply", "status": "completed"}})
    for i in range(2):
        np.testing.assert_array_equal(replay.render(2. + .05*i), 0 if stop else .25)
    question = phrase == "这个是什么牌子"
    np.testing.assert_array_equal(replay.render(2.1), -.25 if question else 0)
    assert not replay.render(2.2).any()
    assert replay.client.get_reply_text() == ("早到字幕" if question else "")
    assert replay.transcripts == (["这是什么", phrase] if stop or question else ["这是什么"])
    assert replay.tasks == (["playback_stopped"] if stop else [])
    stats = replay.client.stats()
    assert stats.get("playback_stops", 0) == stats.get("phone_interrupt_confirmed", 0) == int(stop)
    assert stats["phone_interrupt_candidates"] == 2
    assert stats["phone_background_ignored"] == stats["phone_background_images_sent"] == 2 - int(stop or question)
    assert stats["images_sent"] == 3 and not replay.session.turns and replay.devices.phone_pause_events == 0


@pytest.mark.parametrize("old_first", [True, False])
def test_cloud_phone_old_stop_never_cancels_new_question(old_first):
    """迟到停词只撤销它之前的声音，新问即使先确认也能在停词后正常出声。"""
    replay = AudioReplay(phone=True)
    complete_phone_reply(replay)
    replay.turn("b", 1220)
    old, timer = replay.session.phone, replay.session.phone.deadline
    replay.turn("c", 1500)
    replay.feed({"type": "response.created", "response": {"id": "previous"}},
                {"type": "response.created", "response": {"id": "new"}}, audio_chunk("new", -8192, 2400))
    events = [transcript("b", "停一下"), transcript("c", "请描述整个画面")]
    replay.feed(*(events if old_first else reversed(events)),
                {"type": "response.done", "response": {"id": "new", "status": "completed"}})
    assert timer.cancelled() and replay.client.stats()["phone_interrupt_confirmed"] == 1
    np.testing.assert_array_equal(replay.render(2.), -.25)
    replay.turn("d", 2020)
    replay.session._missing_transcript(old)
    replay.feed(transcript("b", "停一下"), transcript("d", "右边有人"))
    np.testing.assert_array_equal(replay.render(2.4), -.25)
    assert replay.tasks == ["playback_stopped"]


@pytest.mark.parametrize("resolution", ["timeout", "late", "failed", "close"])
def test_cloud_phone_pending_stop_obeys_original_deadline(resolution):
    """旧停词到期后一律无效。等待期间持续说话，断开直接取消。"""
    replay = AudioReplay(phone=True)
    complete_phone_reply(replay, count=3600)
    replay.turn("b", 1220)
    replay.feed({"type": "response.created", "response": {"id": "early"}},
                {"type": "response.done", "response": {"id": "early", "status": "completed"}})
    old, timer = replay.session.phone, replay.session.phone.deadline
    replay.turn("c", 1500)
    replay.feed(transcript("c", "对面往前冲了"))
    assert not timer.cancelled()
    np.testing.assert_array_equal(replay.render(1.7), .25)
    if resolution == "timeout":
        replay.session._missing_transcript(old)
    elif resolution == "late":
        async def delayed_transcript():
            """模拟事件循环忙到截止时间之后，先处理迟到消息，计时回调还未执行。"""
            loop = asyncio.get_running_loop()
            loop.time = lambda: timer.when() + .1
            replay.session._transcription(transcript("b", "停一下"))

        asyncio.run(delayed_transcript())
    elif resolution == "failed":
        replay.feed({"type": "conversation.item.input_audio_transcription.failed", "item_id": "b"})
    else:
        replay.session._cancel_turns()
    assert timer.cancelled() and not replay.session.turns
    replay.feed(transcript("b", "停一下"))
    np.testing.assert_array_equal(replay.render(2.), 0 if resolution == "close" else .25)
    assert not replay.tasks and replay.transcripts == ["这是什么"]


def test_cloud_phone_bounded_pending_stops_transfer_once():
    """密集开口只保留最近八个旧项。重复开口不替换最新输入，任何一次有效停播都清空旧项。"""
    replay = AudioReplay(phone=True)
    complete_phone_reply(replay)
    timers = []
    for index in range(10):
        replay.turn(str(index), 1220 + index * 100)
        timers.append(replay.session.phone.deadline)
    assert timers[0].cancelled() and len(replay.session.turns) == 9
    replay.feed({"type": "input_audio_buffer.speech_started", "item_id": "1"},
                transcript("9", "右边有人"), transcript("0", "停一下"), transcript("8", "左边有人"))
    assert replay.session.item_id == "9" and not replay.tasks
    np.testing.assert_array_equal(replay.render(2.3), .25)
    replay.feed(transcript("7", "停一下"), transcript("2", "停一下"))
    assert replay.tasks == ["playback_stopped"] and not replay.render(2.4).any()
    assert all(timer.cancelled() for timer in timers) and not replay.session.turns


@pytest.mark.parametrize("done_first", [False, True])
@pytest.mark.parametrize("done_at,expiry", [(.8, 1.2), (2.95, 3.)])
@pytest.mark.parametrize("stop", [False, True])
def test_phone_completed_response_caps_wait_in_both_orders(monkeypatch, done_first, done_at, expiry, stop):
    """完成回执与下一次开口乱序时沿用最早截止时间。旧停词仅在截止前有效。"""
    replay = AudioReplay(phone=True)
    complete_phone_reply(replay, count=3600)
    s = replay.session

    async def feed(*events):
        """同一事件循环推进模拟时钟，使真实超时回调有机会执行。"""
        s.ws = ScriptedSocket(*events, EOFError())
        with pytest.raises(EOFError):
            await s.receive()
        assert not s.ws.sent

    async def run():
        """计时从第一句提交算起，后一句的响应和转写有独立归属。"""
        loop = asyncio.get_running_loop()
        now = start = loop.time()
        with monkeypatch.context() as clock:
            clock.setattr(loop, "time", lambda: now)
            await feed({"type": "input_audio_buffer.speech_started", "item_id": "b"},
                       {"type": "input_audio_buffer.speech_stopped", "item_id": "b"},
                       {"type": "response.created", "response": {"id": "b-reply"}})
            old = s.phone
            now = start + done_at
            done = {"type": "response.done", "response": {"id": "b-reply", "status": "completed",
                                                          "usage": {"input_tokens": 7, "output_tokens": 2}}}
            if done_first:
                await feed(done)
            await feed({"type": "input_audio_buffer.speech_started", "item_id": "c"},
                       {"type": "input_audio_buffer.committed", "item_id": "c"},
                       {"type": "response.created", "response": {"id": "c-reply"}})
            current = s.phone.deadline
            await feed(done, done)
            assert s.response_id == "c-reply" and s.phone.deadline is current and not current.cancelled()
            assert old.deadline.when() - start == pytest.approx(expiry)
            await feed(transcript("c", "对面冲过来了"))
            assert current.cancelled()
            np.testing.assert_array_equal(replay.render(1.4), .25)
            now = start + expiry - .01
            if stop:
                await feed(transcript("b", "停一下"))
            now = start + expiry + .01
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert not s.turns and old.deadline is None
            await feed(transcript("b", "停一下"), audio_chunk("b-reply", -8192))
            np.testing.assert_array_equal(replay.render(1.4 + expiry), 0 if stop else .25)
            assert replay.tasks == (["playback_stopped"] if stop else [])
            assert replay.client.stats()["usage_priced"] == 1
            assert replay.devices.phone_pause_events == replay.devices.phone_resume_events == 0
            assert replay.devices.phone_resume_ms == 0

    asyncio.run(run())


@pytest.mark.parametrize("rid,status", [("other", "completed"), (None, "completed"), ("early", "cancelled")])
def test_phone_only_matched_completion_shortens_pending_stop(rid, status):
    """无关、缺少标识或被取消的旧回执不能替代整句转写，也不能缩短待判期限。"""
    replay = AudioReplay(phone=True)
    complete_phone_reply(replay)
    replay.turn("b", 1220)
    replay.feed({"type": "response.created", "response": {"id": "early"}})
    old = replay.session.phone
    timer = old.deadline
    replay.turn("c", 1500)
    replay.feed(transcript("c", "左边有人"), {"type": "response.done", "response": {"id": rid, "status": status}})
    assert old.deadline is timer and not timer.cancelled()
    np.testing.assert_array_equal(replay.render(1.6), .25)
    replay.feed(transcript("b", "停一下"))
    assert timer.cancelled() and not replay.render(2.).any()
    assert replay.tasks == ["playback_stopped"]


def test_cloud_phone_missing_transcript_stale_timer_and_cleanup():
    """迟到的超时回调不影响下一问。断开连接时排队中的采样不能遗留。"""
    replay = AudioReplay(phone=True)
    complete_phone_reply(replay)
    replay.turn("b")
    old = replay.session.phone
    replay.turn("c")
    replay.session._missing_transcript(old)
    assert replay.session.phone.waiting
    np.testing.assert_array_equal(replay.render(1.6), .25)
    replay.session._missing_transcript(replay.session.phone)
    assert not replay.session.turns and not replay.devices.phone_pause_events
    replay.turn("d")
    replay.session._cancel_turns()
    assert not replay.render(2.).any()


@pytest.mark.parametrize("labels,caption,verified", [
    ({"model": "PX-42"}, "型号是 PX-42。", True),
    ({"model": "PX-42"}, "型号是PX-42，配色为蓝色。", False),
    ({}, "型号是 PX-42。", False), ({"model": "T-18"}, "型号是 PX-42。", False),
    ({}, "看不清型号。", True), ({}, "", False),
])
@pytest.mark.parametrize("late", [False, True])
def test_cloud_phone_label_voice_waits_for_evidence(monkeypatch, labels, caption, verified, late):
    """音频先到或转写在完成后才到均核对语音字幕。其他文字通道和旧帧不能证明读数。"""
    from src.omni import phone_cloud
    selected = []
    monkeypatch.setattr(phone_cloud, "read_labels", lambda frame: selected.append(frame) or labels)
    replay = AudioReplay(phone=True)
    replay.turn("q")
    session = replay.session
    session.phone.frame = b"opening"

    async def prompt(text, cancelled):
        """分别给不确定提示和证据句打上可从输出回调辨认的测试波形。"""
        return np.full(1200, .5 if text == phone_cloud.CUE else -.5, np.float32)

    monkeypatch.setattr(replay.client, "prompt_audio", prompt)

    async def finish():
        """整句与核验使用同一事件循环，中途检查原声和字幕没有泄露。"""
        if not late:
            session._transcription(transcript("q", "型号是什么"))
        session._response_created({"id": "r"})
        session._output({"type": "response.text.delta", "response_id": "r", "delta": "看不清型号。"})
        session._output(audio_chunk("r", count=1200))
        session._output({"type": "response.audio_transcript.delta", "response_id": "r", "delta": caption})
        assert not replay.render(1.7).any() and not replay.client.get_reply_text()
        session._response_done({"id": "r", "status": "completed", "usage": {"input_tokens": 30, "output_tokens": 5}})
        if late:
            session._transcription(transcript("q", "型号是什么"))
        await session.phone.check

    asyncio.run(finish())
    assert selected == [b"opening"] and session.phone.frame is None
    expected = "标识上写着型号" + labels["model"] + "。" if labels else phone_cloud.CUE
    assert replay.client.get_reply_text() == (caption if verified else expected)
    np.testing.assert_array_equal(replay.render(2.), .25 if verified else -.5 if labels else .5)
    assert replay.client.stats()["phone_label_verified" if verified else "phone_label_blocked"] == 1
    assert replay.client.stats()["usage_priced"] == 1


@pytest.mark.parametrize("stop", [False, True])
def test_cloud_phone_late_label_waits_for_explicit_resume(monkeypatch, stop):
    """先交付插话和确认问题，迟到的查图结果必须等同意。明确停播则同时撤销。"""
    from src.omni import phone_cloud
    from src.omni.phone_interrupt import RESUME_CUES
    monkeypatch.setattr(phone_cloud, "read_labels", lambda _: {"model": "T3"})
    replay = AudioReplay(phone=True)
    replay.client.resume_audio["search"] = np.full(1200, .125, np.float32)
    replay.turn("first")

    async def replace():
        """在核对任务开始前插入新开口与完整转写。"""
        session = replay.session
        session._transcription(transcript("first", "这是什么型号"))
        session._response_created({"id": "r"})
        session._output(audio_chunk("r"))
        session._output({"type": "response.audio_transcript.done", "response_id": "r", "transcript": "T3"})
        session._response_done({"id": "r", "status": "completed"})
        check = session.phone.check
        await session._speech_started({"item_id": "second"})
        session._committed({})
        session._transcription(transcript("second", "停一下" if stop else "你在吗"))
        session._response_created({"id": "new"})
        session._output(audio_chunk("new", -8192, 1200))
        session._response_done({"id": "new", "status": "completed"})
        np.testing.assert_array_equal(replay.render(1.5), 0 if stop else -.25)
        await asyncio.gather(check, return_exceptions=True)
        np.testing.assert_array_equal(replay.render(1.55), 0 if stop else .125)
        assert not replay.render(1.6).any()
        if not stop:
            assert replay.client.get_reply_text() == RESUME_CUES["search"]
            await session._speech_started({"item_id": "yes"})
            session._committed({})
            session._transcription(transcript("yes", "继续查"))

    asyncio.run(replace())
    assert replay.client.get_reply_text() == ("" if stop else RESUME_CUES["search"] + "T3")
    rendered = np.concatenate([replay.render(2 + i/20) for i in range(8)])
    expected = np.concatenate((np.full(7680, .25), np.zeros(1920)))
    np.testing.assert_array_equal(rendered, 0 if stop else expected)


def test_cloud_phone_staging_is_bounded():
    """转写之前大量输出时清空暂存，残句不会被放出。"""
    replay = AudioReplay(phone=True)
    replay.turn("q")
    replay.feed({"type": "response.created", "response": {"id": "r"}},
                *(audio_chunk("r", count=10) for _ in range(129)))
    assert replay.session.phone.overflow and not replay.session.phone.audio
    replay.feed(transcript("q", "这是什么"))
    assert not replay.render(2.).any()


@pytest.mark.parametrize("ignored", ["background", "expired", "overflow"])
def test_cloud_phone_late_response_keeps_its_original_slot(ignored):
    """先后提交多问，乱序输出和迟到创建不能把旧语音、字幕或回执送给新问题。"""
    replay = AudioReplay(phone=True)
    complete_phone_reply(replay)
    session = replay.session
    total = 10 if ignored == "overflow" else 2
    for index in range(total):
        replay.turn(f"q{index}", 1230 + index * 120)
    if ignored == "expired":
        session._missing_response(session.turns[0])
    for index in range(total - 1):
        replay.feed(transcript(f"q{index}", "旁边有人在说话"))
    replay.feed(transcript(f"q{total - 1}", "你在吗"))
    for index in range(total):
        session._response_created({"id": f"r{index}"})
    assert len(session.turns) == 1 and session.turns[0].response_id == f"r{total - 1}"
    for index in reversed(range(total)):
        rid = f"r{index}"
        session._output(audio_chunk(rid, -8192, count=1200))
        session._output({"type": "response.audio_transcript.delta", "response_id": rid, "delta": rid})
        session._response_done({"id": rid, "status": "completed"})
    assert not session.turns and not session._unbound
    assert replay.client.get_reply_text().endswith(f"r{total - 1}")
    assert "r0" not in replay.client.get_reply_text()
    assert replay.client.stats()["responses_done"] == total + 1
    assert replay.transcripts == ["这是什么", "你在吗"]


def test_cloud_phone_unavailable_selected_voice_preserves_label_text(monkeypatch):
    """同音色补句不可用时保留标签说明并报告缺音，绝不能放行原来的猜测。"""
    from src.omni import phone_cloud
    monkeypatch.setattr(phone_cloud, "read_labels", lambda _: {"model": "A3"})
    replay = AudioReplay(phone=True)
    monkeypatch.setattr(replay.client, "prompt_audio", AsyncMock(return_value=None))
    replay.turn("q")
    session = replay.session

    async def finish():
        """让原声和不符的字幕先抵达，等待受控回退。"""
        session._transcription(transcript("q", "这是什么型号"))
        session._response_created({"id": "r"})
        session._output(audio_chunk("r"))
        session._output({"type": "response.audio_transcript.done", "response_id": "r", "transcript": "B3"})
        session._response_done({"id": "r", "status": "completed"})
        await session.phone.check

    asyncio.run(finish())
    assert replay.client.get_reply_text() == "标识上写着型号A3。"
    assert not replay.render(2.).any() and replay.tasks == ["reply_audio_failed"]
    assert replay.client.stats()["phone_evidence_failed"] == 1
