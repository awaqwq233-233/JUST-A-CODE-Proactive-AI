"""百炼手机联网结果的撤回测试。只在内存里跑事件、播放队列和模拟声卡。"""

import asyncio
from unittest.mock import AsyncMock, Mock

import numpy as np
import pytest

from src.omni import bailian_client, phone_brand, phone_cloud, phone_search, phone_web
from src.omni.phone_evidence import Evidence
from test_bailian_brand import FOUND, PRIMARY, QUESTION, approved, cleared
from test_bailian_general import split_view
from test_bailian_prompt import VOICE, answer, ask, forbidden, hear, replay

MATCH = "搜到的相似款是索尼耳机，型号WH-1000XM5。"
SAMPLES = 12000


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    """只允许每项测试安装的模拟调用，不读取凭据、模型、相册或音色。"""
    for module, name in ((bailian_client, "open_socket"), (bailian_client, "selected_voice"),
                         (phone_cloud, "read_labels"), (phone_cloud, "identify"),
                         (phone_brand, "lookup_brand"), (phone_search, "identify"),
                         (phone_web, "identify_local")):
        monkeypatch.setattr(module, name, forbidden)


async def queued(monkeypatch, mode, route="reverse", *, printed=False):
    """通过真实的已提交话轮或二级调试入口交付一段 PCM。原声为正，补答为负。"""
    client = approved(route)
    session = client._phone_session = replay(client)
    client._devices = session.devices
    frame, reading = split_view(), cleared()
    prompt = AsyncMock(return_value=np.full(SAMPLES, -.5, np.float32))
    monkeypatch.setattr(client, "prompt_audio", prompt)
    if mode == "brand":
        if printed:
            reading.brand = "微软"
        monkeypatch.setattr(phone_cloud, "read_labels", Mock(return_value=reading))
        lookup = AsyncMock(return_value=FOUND)
        monkeypatch.setattr(phone_brand, "lookup_brand", lookup)
    else:
        evidence = Evidence("标识上写着型号Q8。", {"model": "Q8"}) if printed else Evidence(MATCH, reading, "photo")
        lookup = AsyncMock(return_value=evidence)
        module, name = (phone_cloud, "identify") if route == "image" else (phone_web, "identify_local")
        monkeypatch.setattr(module, name, lookup)
    if mode == "debug":
        session.devices.test_frame = Mock(return_value=frame)
        assert client.test_phone_view("model")
        session.idle.poll(session)
        turn = session.idle.reply
    else:
        turn = await ask(session, "first", QUESTION if mode == "brand" else "这是什么型号？", frame=frame)
        answer(session, "first", MATCH if mode == "primary" else PRIMARY, size=SAMPLES)
    await turn.check
    assert lookup.await_count == int(not printed or mode != "brand")
    assert prompt.await_count == int(mode != "primary")
    assert turn.guard.submitted == SAMPLES and not turn.guard.consumed
    return session, turn, lookup


def revoke(change, session, route, reason):
    """真实播放队列已经接收了样本。仅改变相关的运行标志，不发新的事件或主动冲刷队列。"""
    client, devices = session.client, session.devices
    if reason == "route":
        change.setattr(client, "consent_" + route + "_search", False)
    elif reason == "switch":
        change.setattr(client, "consent_" + route + "_search", False)
        change.setattr(client, "consent_" + ("web" if route != "web" else "reverse") + "_search", True)
    elif reason == "video":
        change.setitem(client.device_kwargs, "video_enabled", False)
    elif reason == "usb":
        change.setattr(devices, "disconnected", True, raising=False)
    elif reason == "error":
        change.setattr(devices, "error", "模拟设备错误")
    elif reason == "stop":
        devices.stop_event.set()
    elif reason != "unchanged":
        change.setattr(client, reason, False)


@pytest.mark.parametrize("mode", ["brand", "model", "primary", "debug"])
@pytest.mark.parametrize("heard", [0, 1200])
@pytest.mark.parametrize("reason", [
    "route", "switch", "consent_brand_search", "consent_cloud", "consent_devices", "video", "phone_usb",
    "usb", "stop", "error", "_devices", "_phone_session", "voice", "unchanged",
])
def test_queued_search_rechecks_authorization_at_the_speaker(monkeypatch, mode, heard, reason):
    """授权有效的整段或原声不能误杀，过期结果必须从下一个回调开始静默且不可复活。"""
    async def run():
        """取样前不经过轮询器，以免事件循环替声卡提前发现撤权。"""
        session, turn, lookup = await queued(monkeypatch, mode)
        value = .25 if mode == "primary" else -.5
        if heard:
            np.testing.assert_array_equal(hear(session, heard), value)
        keep = reason == "unchanged" or reason == "consent_brand_search" and mode != "brand"
        with monkeypatch.context() as change:
            revoke(change, session, "reverse", reason)
            np.testing.assert_array_equal(hear(session, SAMPLES - heard), value if keep else 0)
        assert turn.guard.consumed == (SAMPLES if keep else heard)
        assert turn.guard.is_set() is not keep
        assert not hear(session).any() and lookup.await_count == 1
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["brand", "model"])
@pytest.mark.parametrize(("route", "reason"), [
    ("web", "switch"), ("image", "switch"), ("image", "search_settings"),
])
@pytest.mark.parametrize("printed", [False, True])
def test_route_changes_revoke_only_online_evidence(monkeypatch, mode, route, reason, printed):
    """网页和付费查图也绑定原路线。本机印字已足够时，不依赖后续的检索授权。"""
    async def run():
        """撤回发生在首块播完之后，不能让不同来源的回执共享撤权条件。"""
        session, turn, lookup = await queued(monkeypatch, mode, route, printed=printed)
        np.testing.assert_array_equal(hear(session), -.5)
        with monkeypatch.context() as change:
            revoke(change, session, route, reason)
            np.testing.assert_array_equal(hear(session, SAMPLES - 1200), -.5 if printed else 0)
        assert turn.guard.consumed == (SAMPLES if printed else 1200)
        assert lookup.await_count == int(not printed or mode != "brand") and not hear(session).any()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["brand", "model"])
@pytest.mark.parametrize("reason", ["route", "switch", "unchanged"])
def test_parked_search_and_its_resume_prompt_follow_the_original_grant(monkeypatch, mode, reason):
    """插话已答完才撤权时，过期的余音和独立续问都要退出，前台答案和正常断点仍能播放。"""
    async def run():
        """先把查图答复挂进声卡暂停区，再送入一段无关的问答和它后面的续问。"""
        session, turn, lookup = await queued(monkeypatch, mode)
        session.client.resume_audio[turn.guard.topic] = np.full(1200, .75, np.float32)
        np.testing.assert_array_equal(hear(session), -.5)
        await ask(session, "side", "法国的首都是哪座城市？")
        assert turn.guard.suspended
        answer(session, "side", "巴黎。", size=1200)
        assert session.interruption.prompt and session.interruption.prompt.submitted
        np.testing.assert_array_equal(hear(session), .25)
        with monkeypatch.context() as change:
            revoke(change, session, "reverse", reason)
            np.testing.assert_array_equal(hear(session), .75 if reason == "unchanged" else 0)
            session._pump()
        if reason == "unchanged":
            await ask(session, "decision", "继续")
            answer(session, "decision", "多余回答。")
            np.testing.assert_array_equal(hear(session, SAMPLES - 1200), -.5)
        else:
            assert turn.guard.is_set()
        assert not session.interruption.saved and not session.interruption.prompt
        assert lookup.await_count == 1 and not hear(session).any()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("manual", [False, True])
@pytest.mark.parametrize("enabled", [False, True])
def test_switch_during_the_opening_does_not_repurpose_the_frame(monkeypatch, manual, enabled):
    """按下调试按钮或开口后才改成另一条路线，不应拿之前的画面按新路线发送。"""
    client = approved()
    client.consent_reverse_search = enabled
    session = client._phone_session = replay(client)
    client._devices = session.devices
    frame = split_view()
    evidence = Evidence("标识上写着型号Q8。", {"model": "Q8"})
    local = AsyncMock(return_value=evidence)
    web = AsyncMock(return_value=evidence)
    monkeypatch.setattr(phone_cloud, "identify", local)
    monkeypatch.setattr(phone_web, "identify_local", web)
    monkeypatch.setattr(client, "prompt_audio", AsyncMock(return_value=np.full(1200, -.5, np.float32)))

    async def run():
        """刻意把变更放在图片进入会话之后、正式执行前。允许不发图的本机印字。"""
        if manual:
            session.devices.test_frame = Mock(return_value=frame)
            assert client.test_phone_view("model")
        else:
            await session._speech_started({"item_id": "q"})
            session._committed({"item_id": "q"})
            session._response_created({"id": "q", "voice": VOICE})
            session.turn.frame = frame
        client.consent_reverse_search = False
        client.consent_web_search = True
        if manual:
            session.idle.poll(session)
            turn = session.idle.reply
        else:
            session._transcription({"item_id": "q", "type": "conversation.item.input_audio_transcription.completed",
                                    "transcript": "这是什么型号？"})
            answer(session, "q", PRIMARY)
            turn = session.turn
        await turn.check
        web.assert_not_awaited()
        assert local.await_count == 1 and local.await_args.args[2] is None
        np.testing.assert_array_equal(hear(session), -.5)
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("route", ["image", "web", "reverse"])
@pytest.mark.parametrize("restore", ["after_start", "after_commit", "after_transcript"])
def test_restoring_brand_access_cannot_authorize_the_previous_opening(monkeypatch, route, restore):
    """开口时品牌授权关闭，同一轮稍后恢复也不能追溯到旧图。下一次完整开口可以按新状态查。"""
    client = approved(route)
    client.consent_brand_search = False
    session = client._phone_session = replay(client)
    client._devices = session.devices
    lookup = AsyncMock(return_value=FOUND)
    monkeypatch.setattr(phone_brand, "lookup_brand", lookup)
    monkeypatch.setattr(phone_cloud, "read_labels", Mock(return_value=cleared()))
    monkeypatch.setattr(client, "prompt_audio", AsyncMock(return_value=np.full(1200, -.5, np.float32)))

    async def run():
        """用同一条连接和两个明确问题区分授权范围，首条原声不应被撤回或改写。"""
        await session._speech_started({"item_id": "first"})
        if restore == "after_start":
            client.consent_brand_search = True
        session._committed({"item_id": "first"})
        session._response_created({"id": "first", "voice": VOICE})
        first = session.turn
        first.frame = split_view()
        if restore == "after_commit":
            client.consent_brand_search = True
        session._transcription({"item_id": "first", "type": "conversation.item.input_audio_transcription.completed",
                                "transcript": QUESTION})
        client.consent_brand_search = True
        answer(session, "first", PRIMARY, size=1200)
        if first.check:
            await first.check
        lookup.assert_not_awaited()
        assert not first.brand_search
        np.testing.assert_array_equal(hear(session), .25)
        next_frame = split_view()
        second = await ask(session, "second", QUESTION, frame=next_frame)
        answer(session, "second", PRIMARY, size=1200)
        await second.check
        assert lookup.await_count == 1 and lookup.await_args.args[0] is next_frame
        np.testing.assert_array_equal(hear(session), -.5)
        assert not hear(session).any()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("route", ["image", "web", "reverse"])
@pytest.mark.parametrize("stage", ["progress", "narration"])
def test_revocation_while_searching_retires_progress_and_late_audio(monkeypatch, route, stage):
    """查询尚未结束，或已取得结果正等同音色合成。此时撤回也要让已排队的查图提示静默。"""
    client = approved(route)
    session = client._phone_session = replay(client)
    client._devices = session.devices
    prepared, narrating, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    requested = []

    async def lookup(fields, frame, config, count, cancelled, progress, **kwargs):
        """拿到结果前触发一次独立提示，故意在撤权后仍返回一个模拟结果。"""
        progress()
        await prepared.wait()
        if stage == "progress":
            await release.wait()
            assert cancelled()
        return Evidence(MATCH, cleared(), "photo")

    async def prompt(line, gate):
        """诊断音色与内容按正负样本区分，在接口已请求的情况下不假定费用能收回。"""
        requested.append(line)
        gate.requested = True
        if line == MATCH:
            narrating.set()
            await release.wait()
        else:
            prepared.set()
        return np.full(SAMPLES, -.5 if line == MATCH else .25, np.float32)

    async def run():
        """声卡先消费提示的首块。随后不再交付其余提示，也不允许迟到的查图结果上屏或入耳。"""
        turn = await ask(session, "q", "这是什么型号？", frame=split_view())
        answer(session, "q", PRIMARY)
        await asyncio.wait_for(prepared.wait(), 1)
        if stage == "narration":
            await asyncio.wait_for(narrating.wait(), 1)
        marker = turn.guard.progress
        assert marker and marker.submitted == SAMPLES
        np.testing.assert_array_equal(hear(session), .25)
        assert (MATCH in requested) == (stage == "narration")
        setattr(client, "consent_" + route + "_search", False)
        assert not hear(session, SAMPLES).any() and marker.consumed == 1200
        release.set()
        await asyncio.wait_for(turn.check, 1)
        session._pump()
        assert turn.guard.is_set() and not session.turns and not hear(session).any()
        assert MATCH not in client.get_reply_text() and requested.count(MATCH) == int(stage == "narration")
        session._cancel_turns()

    module, name = (phone_cloud, "identify") if route == "image" else (phone_web, "identify_local")
    monkeypatch.setattr(module, name, lookup)
    monkeypatch.setattr(client, "prompt_audio", prompt)
    asyncio.run(run())
