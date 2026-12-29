"""手机百炼单问品牌。内存图片、模拟语音和受控搜索结果，不连接服务或设备。"""

import asyncio
import json
import threading
from unittest.mock import AsyncMock, Mock

import numpy as np
import pytest

from src.omni import bailian_client as cloud, bailian_prompt, phone_brand, phone_cloud, phone_search, phone_web
from src.omni.phone_evidence import Evidence
from src.omni.phone_labels import NO_FRAME_CUE, LabelReading, _reading
from test_bailian import transcript
from test_bailian_general import split_view
from test_bailian_prompt import VOICE, Socket, answer, ask, events, forbidden, hear, phone, replay, wave


QUESTION = "这个手柄是什么牌子？"
PRIMARY = "能看到黑色的外壳和摇杆，品牌看不清。"
FOUND = "相似图更像微软的手柄。"


def cleared():
    """本机看过完整图，未发现可读文字，且通过多物与隐私筛查。"""
    return _reading(json.dumps({"blocked": False, "views": [[], []]}))


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    """默认禁用所有真实网络和图像模型，测试只替换各自必经的入口。"""
    for module, name in ((cloud, "open_socket"), (cloud, "selected_voice"), (phone_cloud, "read_labels"),
                         (phone_cloud, "identify"), (phone_search, "identify"), (phone_web, "identify_local")):
        monkeypatch.setattr(module, name, forbidden)


def approved(route="reverse", **options):
    """按一次明确启动模拟唯一检索路线，图搜图配置必须是同一份已选配置。"""
    client = phone(consent_brand_search=True, **{"consent_" + route + "_search": True}, **options)
    if route == "image":
        client.search_settings = client.settings
    return client


@pytest.mark.parametrize("changes", [
    {"consent_brand_search": 1}, {"consent_brand_search": "true"}, {"consent_brand_search": None},
    {"phone_usb": False}, {"phone_usb": 1}, {"consent_devices": 1}, {"consent_devices": False},
    {"video_enabled": 1}, {"consent_cloud": 1}, {"consent_cloud": False}, {"consent_reverse_search": False},
    {"consent_reverse_search": 1}, {"consent_image_search": True}, {"consent_web_search": True},
])
def test_brand_opt_in_is_boolean_and_bound_to_a_single_authorized_phone_route(changes):
    """拒绝真值替代、缺少独立授权、多个检索方式或桌面入口。"""
    with pytest.raises(ValueError):
        phone(**({"consent_brand_search": True, "consent_reverse_search": True} | changes))


@pytest.mark.parametrize("route", ["image", "web", "reverse"])
@pytest.mark.parametrize("early", [False, True])
def test_incomplete_brand_uses_only_the_approved_search_and_clone(monkeypatch, route, early):
    """用真实品牌补查流程验证一次入口、原始图和阅读回执绑定、计费以及同一音色的替代。"""
    client = approved(route)
    opening = split_view()
    reading = cleared()
    reading.category = "手柄"
    reader = Mock(return_value=reading)
    monkeypatch.setattr(phone_cloud, "read_labels", reader)
    socket = Socket(events(FOUND))
    dial = Mock(return_value=socket)
    monkeypatch.setattr(cloud, "open_socket", dial)
    engine = AsyncMock(return_value=Evidence("相似图指向微软手柄，具体型号还不能确认。", reading, "photo_brand"))
    module, call = (phone_search, "identify") if route == "image" else (phone_web, "identify_local")
    monkeypatch.setattr(module, call, engine)

    async def run():
        """即使先到的原声音频超过预缓冲长度，也不能在字幕核对之前提前播放。"""
        session = replay(client)
        await session._speech_started({"item_id": "q"})
        session._committed({"item_id": "q"})
        session._response_created({"id": "r", "voice": VOICE})
        turn = session.turn
        turn.frame = opening
        if early:
            answer(session, "r", PRIMARY, size=48000)
        session._transcription(transcript("q", QUESTION))
        if not early:
            answer(session, "r", PRIMARY, size=48000)
        assert turn.brand_search and not turn.guard.submitted and not client.get_reply_text()
        await turn.check
        reader.assert_called_once_with(opening, web_products=True)
        assert engine.await_count == 1 and engine.await_args.args[1] is opening
        assert engine.await_args.kwargs["reader"](opening) is reading
        assert engine.await_args.kwargs["reader"](b"other").status == "invalid"
        if route == "image":
            assert engine.await_args.args[2] is client.settings
        else:
            assert engine.await_args.kwargs["reverse"] == (route == "reverse")
            assert engine.await_args.kwargs["kind_hint"] == "手柄"
        dial.assert_called_once_with(client.settings)
        assert socket.sent[0]["session"]["audio"]["output"]["voice"] == VOICE
        assert not any(event["type"] == "input_image_buffer.append" for event in socket.sent)
        assert client.get_reply_text() == FOUND and client.stats()["phone_brand_matches"] == 1
        assert client.stats()["cloud_prompt_verified"] == 1 and not turn.guard.verified_view
        np.testing.assert_array_equal(hear(session, 6000), -.5)
        assert not hear(session).any() and not session.turns
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("spoken", [
    "标志上能看到索尼。", "这是微软 Xbox 的手柄，具体型号还不能确认。", "双摇杆和按键布局看起来像微软的手柄。",
    "品牌是雷蛇。", "看起来是 Xbox 控制器。", "微软。",
])
def test_confident_primary_never_requests_extra_image_or_audio(spoken):
    """同一厂商的中英文读法和隐含厂商的系列不必重复上传，未知词表的明确品牌也保留。"""
    async def run():
        """逐样本核验只播主回答。"""
        client = approved()
        session = replay(client)
        turn = await ask(session, "q", QUESTION, frame=split_view())
        answer(session, "q", spoken, size=1200)
        assert turn.check is None and client.get_reply_text() == spoken
        np.testing.assert_array_equal(hear(session), .25)
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("spoken", [
    "它是个手柄。", "银色。", "有两个摇杆和许多按键。", "可能是索尼，也可能是微软。", "不是索尼。",
    "我没看清索尼的标志。", "品牌是黑色的。", "具体品牌无法确定。", "这好像是微软的手柄。",
])
def test_clues_and_uncertain_brand_do_not_short_circuit_search(monkeypatch, spoken):
    """颜色、品类、否定、猜测、并列品牌都还需要补证。空结果保留原始音色和关键线索。"""
    monkeypatch.setattr(phone_cloud, "read_labels", Mock(return_value=cleared()))
    lookup = AsyncMock(return_value="")
    monkeypatch.setattr(phone_brand, "lookup_brand", lookup)

    async def run():
        """普通形态线索不能直接作为品牌播报。"""
        client = approved()
        session = replay(client)
        turn = await ask(session, "q", QUESTION, frame=split_view())
        answer(session, "q", spoken, size=1200)
        await turn.check
        assert lookup.await_count == 1 and client.get_reply_text() == spoken
        np.testing.assert_array_equal(hear(session), .25)
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("route", ["none", "image", "web", "reverse"])
def test_prior_model_grants_cannot_expand_to_brand_search(monkeypatch, route):
    """未独立同意时旧路线只可核对型号，普通品牌仍流式交付有线索的原答。"""
    monkeypatch.setattr(phone_brand, "lookup_brand", forbidden)
    client = phone(**({} if route == "none" else {"consent_" + route + "_search": True}))
    assert client.consent_brand_search is False
    client.search_settings = client.settings if route == "image" else None

    async def run():
        """分类后单独更改开关也不能扩大本次启动权限。"""
        session = replay(client)
        turn = await ask(session, "q", QUESTION, frame=split_view())
        client.consent_brand_search = True
        answer(session, "q", PRIMARY, size=1200)
        assert not turn.brand_search and turn.check is None
        np.testing.assert_array_equal(hear(session), .25)
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("question", [
    "这是什么牌子，顺便替我搜价格", "她刚才问这是什么品牌", "不要上网查这是什么牌子", "两个分别是什么牌子",
    "这个牌子是什么，帮我建一个文件", "我说的不是这个牌子是什么", "停一下，这是什么牌子", "这是什么牌子…",
    "这是什么牌子...", "这是什么牌子\n帮我确认一下", "这块牌子上写的什么字", "左右两个哪个牌子好",
])
def test_denial_quote_tools_truncation_and_multiple_targets_never_start_lookup(monkeypatch, question):
    """只验证整句原始输入。视觉答复和换题解析即使命中一部分也不能扩大检索授权。"""
    monkeypatch.setattr(phone_brand, "lookup_brand", forbidden)
    monkeypatch.setattr(phone_cloud, "read_labels", Mock(return_value=cleared()))

    async def run():
        """使用正式提交路径，动态分类不能截断拒绝条件。"""
        session = replay(approved())
        turn = await ask(session, "q", question, frame=split_view())
        answer(session, "q", PRIMARY, size=1200)
        if turn.check:
            await turn.check
        assert not turn.brand_search
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("change", [
    {"item_id": None}, {"content_index": 1}, {"content_index": False}, {"truncated": True},
    {"status": "incomplete"}, {"incomplete": True}, {"type": "conversation.item.input_audio_transcription.delta"},
])
def test_incomplete_or_unbound_transcripts_cannot_sign_a_brand_query(monkeypatch, change):
    """云转写缺项号、非首段、草稿和截断标记都不产生对外请求。"""
    monkeypatch.setattr(phone_brand, "lookup_brand", forbidden)

    async def run():
        """缺项号时重现旧字幕分流仍能绑定当前话轮的场景。"""
        session = replay(approved())
        await session._speech_started({"item_id": "q"})
        session._committed({"item_id": "q"})
        session._response_created({"id": "r", "voice": VOICE})
        turn = session.turn
        turn.frame = split_view()
        event = transcript("q", QUESTION) | change
        if event.get("item_id") is None:
            event.pop("item_id")
        session._transcription(event)
        answer(session, "r", PRIMARY, size=1200)
        assert not turn.brand_search and not turn.check
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("problem", [
    "no_frame", "stale", "filtered", "truncated", "too_large", "wrong_type", "manual", "disconnected",
    "disabled", "late_devices", "late_cloud", "late_route", "late_connection",
])
def test_invalid_opening_or_revocation_before_upload_blocks_lookup(monkeypatch, problem):
    """只接受本次开口的可用 JPEG，读图后撤权、设备断开或换用检索路径不得发生外发。"""
    client = approved()
    session = replay(client)
    monkeypatch.setattr(client, "prompt_audio", AsyncMock(return_value=None))
    monkeypatch.setattr(phone_brand, "lookup_brand", forbidden)

    def inspect(*args, **kwargs):
        """模拟本机读取返回前触发权限或连接变更。"""
        if problem == "late_devices":
            client.consent_devices = False
        elif problem == "late_cloud":
            client.consent_cloud = False
        elif problem == "late_route":
            client.consent_web_search, client.consent_reverse_search = True, False
        elif problem == "late_connection":
            client._devices = object()
        return cleared()

    monkeypatch.setattr(phone_cloud, "read_labels", inspect)

    async def run():
        """用不同的合成故障隔离开口帧和确认后的二次核验。"""
        await session._speech_started({"item_id": "q"})
        session._committed({"item_id": "q"})
        session._response_created({"id": "r", "voice": VOICE})
        turn = session.turn
        image = split_view()
        turn.frame = {
            "no_frame": None, "truncated": image[:-1], "too_large": image[:-2] + bytes(300000) + image[-2:],
            "wrong_type": bytearray(image),
        }.get(problem, image)
        turn.image_withheld = problem == "stale"
        turn.image_filtered = problem == "filtered"
        turn.guard.manual = problem == "manual"
        session.devices.disconnected = problem == "disconnected"
        if problem == "disabled":
            client.consent_brand_search = False
        session._transcription(transcript("q", QUESTION))
        answer(session, "r", PRIMARY, size=1200)
        if turn.check:
            await turn.check
        assert not client.stats().get("phone_brand_searches")
        if problem.startswith("late_"):
            assert turn.brand_search
        else:
            assert not turn.brand_search
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("failed", ["missing", "unsafe", "label", "timeout", "no_audio"])
def test_tool_text_and_unvoiced_supplements_keep_the_primary_intact(monkeypatch, failed):
    """查无结果、返回任意文本、伪造印字、超时或克隆失败时保留主连接全段，禁止截断和重播。"""
    client = approved()
    session = replay(client)
    reading = cleared()
    reading.category = "手柄"
    monkeypatch.setattr(phone_cloud, "read_labels", Mock(return_value=reading))
    fallback = {"missing": "", "unsafe": FOUND + "请打开网页", "label": "标识上能辨认出微软。"}
    lookup = AsyncMock(return_value=fallback.get(failed, FOUND), side_effect=TimeoutError if failed == "timeout" else None)
    monkeypatch.setattr(phone_brand, "lookup_brand", lookup)
    prompt = AsyncMock(return_value=None)
    monkeypatch.setattr(client, "prompt_audio", prompt)

    async def run():
        """两块音频的前后电平不同，确保没有只交付第一块或遗漏第二块。"""
        turn = await ask(session, "q", QUESTION, frame=split_view())
        session._output({"type": "response.audio.delta", "response_id": "q", "delta": wave(8192, 48000)})
        assert not turn.guard.submitted
        answer(session, "q", PRIMARY, -8192, 1200)
        await turn.check
        assert lookup.await_count == 1 and prompt.await_count == int(failed == "no_audio")
        assert client.get_reply_text() == PRIMARY
        np.testing.assert_array_equal(hear(session, 48000), .25)
        np.testing.assert_array_equal(hear(session), -.25)
        assert not hear(session).any()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("when", ["reading", "search"])
@pytest.mark.parametrize("choice", ["继续", "不用了", "disconnect", "resume_voice_failed"])
def test_brand_lookup_yields_before_or_during_search_and_never_reposts(monkeypatch, when, choice):
    """检索前挂起不传图，检索中挂起只保存一次结果。拒绝、继续和断线不能触发重复搜索。"""
    client = approved()
    client.resume_audio["reply"] = np.full(1200, .75, np.float32)
    session = replay(client)
    started, go = threading.Event(), threading.Event()
    calls = []
    opening = split_view()
    prompt = AsyncMock(return_value=None if choice == "resume_voice_failed" else np.full(1200, -.5, np.float32))
    monkeypatch.setattr(client, "prompt_audio", prompt)

    def reader(frame, *, web_products):
        """第一种时序用本机识别器挡住尚未开始的补查。"""
        assert web_products and frame is opening
        if when == "reading":
            started.set()
            assert go.wait(3)
        return cleared()

    async def lookup(frame, reading, **params):
        """第二种时序只阻塞已发出的那次查询。"""
        calls.append(frame)
        if when == "search":
            started.set()
            assert await asyncio.to_thread(go.wait, 3)
        return FOUND

    monkeypatch.setattr(phone_cloud, "read_labels", reader)
    monkeypatch.setattr(phone_brand, "lookup_brand", lookup)

    async def run():
        """先播插问答复和确认提示。明确恢复后才申请短句，失败则保留同图原答。"""
        turn = await ask(session, "brand", QUESTION, frame=opening)
        answer(session, "brand", PRIMARY, size=1200)
        try:
            assert await asyncio.to_thread(started.wait, 1)
            await ask(session, "new", "法国首都是什么")
            answer(session, "new", "巴黎。", -8192, 1200)
            assert turn.guard.suspended
            np.testing.assert_array_equal(hear(session), -.25)
            np.testing.assert_array_equal(hear(session), .75)
            if choice == "disconnect":
                session._cancel_turns()
        finally:
            go.set()
        resume = choice in ("继续", "resume_voice_failed")
        if choice != "disconnect":
            async with asyncio.timeout(1):
                while turn.foreground is None and not turn.pending_narration:
                    await asyncio.sleep(0)
            assert len(calls) == int(when == "search")
            prompt.assert_not_awaited()
            await ask(session, "decision", "继续" if resume else choice)
            answer(session, "decision", "不应播放。")
        await asyncio.gather(turn.check, return_exceptions=True)
        assert not session.devices.error and calls == ([opening] if when == "search" or resume else [])
        assert prompt.await_count == int(resume)
        expected = .25 if choice == "resume_voice_failed" else -.5 if resume else 0.
        np.testing.assert_array_equal(hear(session), expected)
        assert not hear(session).any()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("question", ["牌子是什么", "这是哪家品牌", "这个 logo 是什么"])
def test_brand_wording_without_current_image_never_uses_a_previous_one(monkeypatch, question):
    """口语化的品牌问法也需要本轮图。缺图时上一件物品的名字不能作为替代。"""
    client = approved()
    monkeypatch.setattr(phone_brand, "lookup_brand", forbidden)
    prompt = AsyncMock(return_value=np.full(1200, -.5, np.float32))
    monkeypatch.setattr(client, "prompt_audio", prompt)

    async def run():
        """第一问有图，第二问没有图，模拟主连接仍在描述上一件物品。"""
        session = replay(client)
        await ask(session, "first", "桌上有什么", frame=split_view())
        answer(session, "first", "有个手柄。", size=1200)
        hear(session)
        turn = await ask(session, "second", question)
        answer(session, "second", "是微软的手柄。", size=1200)
        assert turn.visual_without_frame and not turn.brand_search
        await turn.check
        assert prompt.await_args.args[0] == NO_FRAME_CUE
        np.testing.assert_array_equal(hear(session), -.5)
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("phase", ["search", "voice"])
def test_revoke_after_search_or_while_waiting_to_speak_keeps_original(monkeypatch, phase):
    """即便异步服务在撤权后仍返回结果，也不能用旧路线的证据替代用户当前可听到的原声。"""
    client = approved()
    monkeypatch.setattr(phone_cloud, "read_labels", Mock(return_value=cleared()))

    async def lookup(frame, reading, **params):
        """查询发出后、尚未返回时撤权。"""
        if phase == "search":
            client.consent_brand_search = False
            assert params["cancelled"]()
        return FOUND

    async def voice(text, gate):
        """语音生成已排队时撤权。即使模拟服务仍送回样本也要拒收。"""
        assert phase == "voice" and text == FOUND and bailian_prompt.permitted(text)
        client.consent_brand_search = False
        assert gate()
        return np.full(1200, -.5, np.float32)

    monkeypatch.setattr(phone_brand, "lookup_brand", lookup)
    synth = AsyncMock(side_effect=voice)
    monkeypatch.setattr(client, "prompt_audio", synth)

    async def run():
        """检查原始波形完整，没有生成额外的品牌肯定句。"""
        session = replay(client)
        turn = await ask(session, "q", QUESTION, frame=split_view())
        answer(session, "q", PRIMARY, size=1200)
        await turn.check
        assert synth.await_count == int(phase == "voice") and client.get_reply_text() == PRIMARY
        np.testing.assert_array_equal(hear(session), .25)
        assert not hear(session).any()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("state", ["printed", "sensitive", "conflict", "model", "invalid"])
def test_local_printed_brand_and_non_searchable_frames_must_not_leave_device(monkeypatch, state):
    """有清晰印字时优先使用本机线索，不将型号当品牌，也不对隐私拒绝或冲突查图。"""
    client = approved()
    reading = LabelReading("printed" if state == "model" else state)
    if state == "printed":
        reading.brand = "微软"
    elif state == "model":
        reading["model"] = "AB-123"
    monkeypatch.setattr(phone_cloud, "read_labels", Mock(return_value=reading))
    monkeypatch.setattr(phone_brand, "lookup_brand", forbidden)
    prompt = AsyncMock(return_value=np.full(1200, -.5, np.float32))
    monkeypatch.setattr(client, "prompt_audio", prompt)

    async def run():
        """只有已读商标可以替换主声，其他情况原始线索全部保留。"""
        session = replay(client)
        turn = await ask(session, "q", QUESTION, frame=split_view())
        answer(session, "q", PRIMARY, size=1200)
        await turn.check
        assert prompt.await_count == int(state == "printed")
        expected = "标识上能辨认出微软。" if state == "printed" else PRIMARY
        assert client.get_reply_text() == expected
        np.testing.assert_array_equal(hear(session), -.5 if state == "printed" else .25)
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("route", ["web", "reverse", "image"])
@pytest.mark.parametrize("views", [
    [["SONY"], ["Microsoft"]], [["手柄"], ["耳机"]], [["A100"], []], [["耳机"], ["耳机"]],
    [["SONY", "MICROSOFT"], ["SONY", "MICROSOFT"]],
    [["SONY", "手柄", "耳机"], ["SONY", "手柄", "耳机"]],
])
def test_disagreeing_ocr_fields_cannot_authorize_a_brand_upload(monkeypatch, route, views):
    """用真实印字判定区分无字和冲突。同图多品牌、品类冲突和未复读的代号都不联网、不选一件替答。"""
    client = approved(route)
    reading = _reading(json.dumps({"blocked": False, "views": views}))
    assert reading.status == "unclear" and not reading.brand
    assert reading.product is None or reading.product.kind == "耳机"
    reader = Mock(return_value=reading)
    monkeypatch.setattr(phone_cloud, "read_labels", reader)
    monkeypatch.setattr(client, "prompt_audio", forbidden)

    async def run():
        """保留主声中原本能确认的外观，不因本机发现矛盾而静音或降级成另一个物品。"""
        session = replay(client)
        turn = await ask(session, "q", QUESTION, frame=split_view())
        answer(session, "q", PRIMARY, size=1200)
        await turn.check
        reader.assert_called_once()
        assert not client.stats().get("phone_brand_searches") and client.get_reply_text() == PRIMARY
        np.testing.assert_array_equal(hear(session), .25)
        assert not hear(session).any()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("side", ["左", "右"])
@pytest.mark.parametrize("safe", [True, False, None])
def test_brand_upload_is_only_the_screened_region(monkeypatch, side, safe):
    """分别检查整帧通过、明确受阻和无完整筛查信息。只有经过筛查的指定半幅可用于联网补查。"""
    client = approved()
    whole = split_view()
    full = cleared()
    if safe is not True:
        full.regions_safe = safe
    selected = cleared()
    reader = Mock(side_effect=[full, selected])
    monkeypatch.setattr(phone_cloud, "read_labels", reader)
    lookup = AsyncMock(return_value=FOUND)
    monkeypatch.setattr(phone_brand, "lookup_brand", lookup)
    prompt = AsyncMock(return_value=np.full(1200, -.5, np.float32))
    monkeypatch.setattr(client, "prompt_audio", prompt)

    async def run():
        """复用完整真实裁切路径，确认筛查证据和待发的图像对象完全一致。"""
        session = replay(client)
        turn = await ask(session, "q", side + "边" + QUESTION, frame=whole)
        answer(session, "q", PRIMARY, size=1200)
        await turn.check
        assert reader.call_args_list[0].args == (whole,)
        if safe:
            assert reader.call_count == 2 and lookup.await_count == prompt.await_count == 1
            frame = reader.call_args.args[0]
            assert frame != whole and lookup.await_args.args[0] is frame and lookup.await_args.args[1] is selected
            assert turn.guard.product_position == ("left" if side == "左" else "right")
        else:
            assert reader.call_count == 1 and not lookup.await_count and not prompt.await_count
        np.testing.assert_array_equal(hear(session), -.5 if safe else .25)
        assert not hear(session).any()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("consent", [True, False])
@pytest.mark.parametrize("early", [True, False])
@pytest.mark.parametrize("question,caption", [
    ("这个耳机是什么品牌，多重？", "品牌看不清，包装上写着净重二百五十克。"),
    ("这个耳机是什么品牌，什么材质？", "没找到商标。接触耳朵的部分像硅胶。"),
    ("这个耳机是什么牌子，怎么用？", "品牌看不清。长按开关就能连接手机。"),
])
def test_multi_attribute_answer_cannot_be_replaced_by_a_single_brand(monkeypatch, consent, early, question, caption):
    """复合问题某一项缺证据，保留云端主答的其余属性，不跟单一品牌查询混用。"""
    client = approved() if consent else phone()
    monkeypatch.setattr(phone_brand, "lookup_brand", forbidden)
    monkeypatch.setattr(client, "prompt_audio", forbidden)

    async def run():
        """转写先后不影响结论，按原采样顺序完整交付且不启动额外复查。"""
        session = replay(client)
        await session._speech_started({"item_id": "q"})
        session._committed({"item_id": "q"})
        session._response_created({"id": "r", "voice": VOICE})
        turn = session.turn
        turn.frame = split_view()
        if not early:
            session._transcription(transcript("q", question))
        session._output({"type": "response.audio.delta", "response_id": "r", "delta": wave(-8192, 7200)})
        answer(session, "r", caption, size=1200)
        if early:
            session._transcription(transcript("q", question))
        assert turn.visual and not turn.brand_frame and not turn.brand_search and turn.check is None
        assert client.get_reply_text() == caption
        np.testing.assert_array_equal(hear(session, 7200), -.25)
        np.testing.assert_array_equal(hear(session), .25)
        assert not hear(session).any()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("pause", ["candidate", "suspended"])
@pytest.mark.parametrize("change", ["same", "revoke", "route"])
def test_held_brand_audio_rechecks_consent_before_first_playback(monkeypatch, pause, change):
    """备用语音生成完成后才撤权或换检索方式，恢复时照样保留完整原声。授权未变时只播一次补答。"""
    client = approved()
    client.resume_audio["reply"] = np.full(1200, .75, np.float32)
    entered, finish = asyncio.Event(), asyncio.Event()
    lookup = AsyncMock(return_value=FOUND)
    monkeypatch.setattr(phone_brand, "lookup_brand", lookup)
    monkeypatch.setattr(phone_cloud, "read_labels", Mock(return_value=cleared()))

    async def voice(text, gate):
        """模拟已经发出的同音色请求，直到插话期间才收到语音。"""
        assert text == FOUND
        gate.requested = True
        entered.set()
        await finish.wait()
        return np.full(7200, -.5, np.float32)

    synth = AsyncMock(side_effect=voice)
    monkeypatch.setattr(client, "prompt_audio", synth)

    async def run():
        """用户开口和确认插问两条路径均不得把暂存结果提前送进声卡。"""
        session = replay(client)
        turn = await ask(session, "brand", QUESTION, frame=split_view())
        answer(session, "brand", PRIMARY, size=10000)
        try:
            await asyncio.wait_for(entered.wait(), 1)
            if pause == "candidate":
                await session._speech_started({"item_id": "candidate"})
                assert turn.guard.paused
            else:
                await ask(session, "new", "法国首都是什么")
                answer(session, "new", "巴黎。", -8192, 1200)
                assert turn.guard.suspended
                np.testing.assert_array_equal(hear(session), -.25)
                np.testing.assert_array_equal(hear(session), .75)
        finally:
            finish.set()
        await turn.check
        assert turn.notice and not turn.guard.submitted and not turn.label_evidence
        assert FOUND not in client.get_reply_text() and not client.stats().get("phone_brand_hints")
        if change == "revoke":
            client.consent_brand_search = False
        elif change == "route":
            client.consent_reverse_search, client.consent_web_search = False, True
        if pause == "candidate":
            session._committed({"item_id": "candidate"})
            session._transcription(transcript("candidate", "大家好，欢迎各位游客。"))
        else:
            await ask(session, "resume", "继续")
            answer(session, "resume", "不应播放。")
        replaced = change == "same"
        np.testing.assert_array_equal(hear(session, 7200 if replaced else 10000), -.5 if replaced else .25)
        assert not hear(session).any() and synth.await_count == lookup.await_count == 1
        assert (FOUND in client.get_reply_text()) == replaced
        assert bool(client.stats().get("phone_brand_hints")) == replaced
        session._cancel_turns()

    asyncio.run(run())
