"""真实收件箱接收两项通知，波形用内存替身。验证误开口、余音、任务撤销与播放竞争。"""

import asyncio
from types import SimpleNamespace

import numpy as np
import pytest

from src.omni import bailian_client, bailian_idle
from test_bailian_prompt import forbidden
from test_phone_interrupt import cloud_start, cloud_done, render, transcribe
from test_phone_report_overlap import _interrupt, _voices
from test_phone_report_reconnect import _Phone, route
from test_phone_suspend import poll, say


@pytest.fixture
def cloud_route(monkeypatch):
    """仅对到达百炼之前的本地起音信号安排事件。禁用真实连接和音色消耗。"""
    monkeypatch.setattr(bailian_client, "open_socket", forbidden)
    monkeypatch.setattr(bailian_client, "selected_voice", forbidden)
    device = _Phone(monkeypatch, True)
    try:
        yield device
    finally:
        device.disconnect()
        device.desk.close()


async def _report(route, length, heard):
    """第一笔通知已经实际出声，第二笔进入收件箱，不能覆盖前一条游标。"""
    calls = _voices(route, length)
    route.post("a", "completed")
    first = await route.poll()
    assert first.submitted == length
    route.post("b", "completed")
    np.testing.assert_array_equal(render(route.session.devices, heard), -.5)
    assert first.consumed == heard and first.report_claim.identifier == "a"
    return first, calls


def _final(session, which):
    """终稿不含可执行指令或明确要求停播。转写失败同样要释放本次临时暂停。"""
    if which == "failed":
        session._transcription({"item_id": "speech", "type": "conversation.item.input_audio_transcription.failed"})
    else:
        transcribe(session, "speech", which)
    cloud_done(session, "speech", "")


@pytest.mark.parametrize("text", ["他说停一下", "failed", "别播了"])
@pytest.mark.parametrize("heard", [1200, 8599, 67340])
def test_report_releases_exact_unplayed_audio(route, text, heard):
    """一条报告只合成一次。哪怕只有一个样本未播，也要在确定本次开口用途之后再处理。"""
    async def run():
        """实际渲染暂停中、裁决后和下一条，分别检查样本、任务编号与合成次数。"""
        first, calls = await _report(route, 67341, heard)
        session, dev = route.session, route.session.devices
        if route.cloud:
            await cloud_start(session, "speech")
        else:
            token = route.pipe._phone_started()
        assert not render(dev, 1243).any() and first.consumed == heard
        if route.cloud:
            _final(session, text)
        else:
            say(route.pipe, "" if text == "failed" else text, token)
            await poll(route.client, dev, 3)
        length = 0 if text == "别播了" else 67341 - heard
        np.testing.assert_array_equal(render(dev, length + 311), np.r_[np.full(length, -.5), np.zeros(311)])
        assert first.consumed == heard + length and len(calls) == 1
        dev.playback_active_until = 0
        route.client._last_assistant_output = -10
        second = await route.poll()
        assert second.report_claim.identifier == "b" and len(calls) == 2
        np.testing.assert_array_equal(render(dev, 67341), .5)

    asyncio.run(run())


@pytest.mark.parametrize("event", ["noise", "server", "delete", "revoke"])
def test_unpaired_local_onset_does_not_cancel_audible_notice(cloud_route, event, monkeypatch):
    """没有云端确认的瞬态只冻结游标。云端确认后改按终稿决定，期间撤权和删除仍有效。"""
    async def run():
        """只前移本地静音判定时钟，无等待，也不以超时解除真实的云端待决输入。"""
        route = cloud_route
        first, calls = await _report(route, 48000, 8721)
        session, dev = route.session, route.session.devices
        now = bailian_idle.time.monotonic()
        monkeypatch.setattr(bailian_idle, "time", SimpleNamespace(monotonic=lambda: now))
        session.local_speech = True
        session.idle.poll(session, onset=500)
        now += 3
        session.idle.poll(session)
        assert not render(dev, 1200).any() and first.consumed == 8721
        session.local_speech = False
        if event == "server":
            await cloud_start(session, "speech")
        elif event == "delete":
            route.desk.event("deleted", dict(task_id="a", phone_session=route.desk.session))
        elif event == "revoke":
            route.client.consent_devices = False
        now += 2
        session.idle.poll(session)
        if event == "server":
            assert not render(dev, 801).any()
            _final(session, "他说停一下")
        length = 48000 - 8721 if event in {"noise", "server"} else 0
        np.testing.assert_array_equal(render(dev, length + 401), np.r_[np.full(length, -.5), np.zeros(401)])
        assert len(calls) == 1 and first.consumed == 8721 + length

    asyncio.run(run())


def test_real_interruption_does_not_replay_partially_delivered_notification(route):
    """明确的前台提问打断报告后不再自动重读旧摘要，后台任务保留原终态。"""
    async def run():
        """确认下一次空闲直接使用第二份原始回执，没有把通知放进普通续播队列。"""
        first, calls = await _report(route, 48000, 2500)
        await _interrupt(route, "different", first)
        route.session.devices.playback_active_until = 0
        route.client._last_assistant_output = -10
        second = await route.poll()
        assert second.report_claim.identifier == "b" and len(calls) == 2
        assert first.consumed == 2500 and route.desk.states["a"] == "completed"

    asyncio.run(run())
