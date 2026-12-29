"""隔离 USB 容量断流、错误类型、重连和末包保护。不启动真实进程、模型、设备或网络。"""

import asyncio
from contextlib import nullcontext
import io
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import numpy as np
import pytest

from src.omni import bailian_client, gateway_client, phone_media
from src.omni.bailian_protocol import BailianError
from test_bailian_prompt import VOICE, forbidden, phone, replay
from test_bailian_work import live


def _decoder(monkeypatch, cause):
    """模拟私有管道和解码器。每个包一秒，持续六秒时触发原有五秒队列上限。"""
    fake = SimpleNamespace(stdout=io.BytesIO(), poll=lambda: 0, wait=lambda **kwargs: 0)
    monkeypatch.setattr(phone_media, "subprocess", SimpleNamespace(
        Popen=lambda *a, **kw: fake, PIPE=None, TimeoutExpired=TimeoutError))
    monkeypatch.setattr(phone_media, "select", SimpleNamespace(select=lambda *a: ([fake.stdout], [], [])))
    monkeypatch.setattr(phone_media, "os", SimpleNamespace(fdopen=lambda *a, **kw: nullcontext(None),
                                                          close=lambda *a: None))

    def frames(stream):
        """只生成格式正确的单声道零样本，另行抛出坏帧错误作为拒绝重试对照。"""
        for index in range(6 if cause == "full" else 1):
            yield 1234., index, np.zeros(16000, np.float32)
        if cause == "malformed":
            raise ValueError("测试格式错误")

    monkeypatch.setattr(phone_media.phone_decoder, "frames", frames)


@pytest.mark.parametrize("cloud", [False, True])
@pytest.mark.parametrize("cause", ["full", "eof", "malformed"])
@pytest.mark.parametrize("retry", [0, 2])
def test_usb_backlog_uses_only_existing_bounded_retry(monkeypatch, cloud, cause, retry):
    """真解码入口到两端重试循环。EOF 与容量溢出重建一代，坏数据立即退出，零重试仍然生效。"""
    _decoder(monkeypatch, cause)
    monkeypatch.setattr(bailian_client, "open_socket", forbidden)
    monkeypatch.setattr(bailian_client, "selected_voice", lambda _: VOICE)
    monkeypatch.setattr(gateway_client, "connect", forbidden)
    monkeypatch.setattr(gateway_client.protocol, "load_reference", lambda _: b"")
    monkeypatch.setattr(gateway_client.NativeVoice, "load", lambda _: SimpleNamespace(ready=True, lookup=lambda _: None))
    backoff = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", backoff)
    client = phone() if cloud else gateway_client.GatewayClient(
        consent_devices=True, phone_usb=True, transcription_enabled=True)
    client.retry_limit = retry
    client._warm_labels = AsyncMock()
    attempts = []

    async def session(*args, **kwargs):
        """每次连接都新建生产缓冲。首次走实际设备启动等待，下一次只检查旧数据隔离。"""
        device = phone_media.PhoneDevices(input_device=None, output_device=None, camera=0, streaming=cloud)
        assert device.audio.empty() and device.test_frame() is None
        attempts.append(device)
        if len(attempts) == 1:
            device.start = lambda: device._decode(None, None)
            await client._start_devices(device)

    client._session = session
    run = client.run if cloud else client._run_sessions
    recovered = bool(retry and cause != "malformed")
    if recovered:
        asyncio.run(run(max_sessions=1))
    else:
        error = BailianError if cloud else (RuntimeError if cause == "malformed" else ConnectionError)
        with pytest.raises(error):
            asyncio.run(run(max_sessions=1))
    assert len(attempts) == 1 + recovered and backoff.await_count == int(recovered)
    assert attempts[0].disconnected is (cause != "malformed")
    if cause == "full":
        assert attempts[0].audio.full() and attempts[0].audio.qsize() == (50 if cloud else 5)


async def _receive(*args, **kwargs):
    """模拟独立接收协程只等待取消，不建立服务连接。"""
    await asyncio.Event().wait()


def test_cloud_disconnection_during_read_discards_last_audio(monkeypatch):
    """解码线程在取包等待期间断开，最后拿到的包也不能发给百炼。"""
    s = replay(phone())
    live(s)
    s.receive = _receive
    monkeypatch.setattr(bailian_client.protocol, "send", forbidden)

    def end(_):
        """模拟等待线程刚取到旧声音，同时采集端告知已断流。"""
        s.devices.disconnected = True
        s.devices.error = "模拟断流"
        return np.zeros(1600, np.float32), 1., None

    s._read_audio = end
    with pytest.raises(ConnectionError):
        asyncio.run(s.stream())
    assert s.sent_ms == 0 and s.client._phone_session is None


def test_local_disconnection_during_pacing_discards_last_audio(monkeypatch):
    """本地端等待上行节拍时断流，在构造输入前结束本代且触发可重连的错误。"""
    client = gateway_client.GatewayClient(consent_devices=True, phone_usb=True, drain_seconds=0)
    device = phone_media.PhoneDevices(input_device=None, output_device=None, camera=0)
    device.audio.put_nowait((np.zeros(16000, np.float32), b"old"))
    device.finish_input = Mock()
    client.device_factory = lambda **kwargs: device
    client._receive = _receive
    client._start_devices = client._stop_devices = client._close_session = AsyncMock()
    client._init_message = AsyncMock(return_value={"type": "session.init"})
    ws = SimpleNamespace(send=AsyncMock())
    monkeypatch.setattr(gateway_client, "connect", lambda *a, **kw: nullcontext(ws))
    monkeypatch.setattr(gateway_client.protocol, "receive_until", AsyncMock(
        return_value={"mode": "full_duplex", "session_id": "offline"}))
    monkeypatch.setattr(gateway_client.protocol, "require_voice_condition", Mock())
    monkeypatch.setattr(gateway_client.protocol, "build_input", forbidden)

    async def end(_):
        """模拟旧包已从队列取出，节拍结束前收到断流信号。"""
        device.disconnected = True
        device.error = "模拟断流"

    monkeypatch.setattr(asyncio, "sleep", end)
    with pytest.raises(ConnectionError):
        asyncio.run(client._session(b""))
    assert ws.send.await_count == 1 and device.audio.empty()
