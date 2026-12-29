"""型号与附问使用同一开口画面。只核对确定的目标，未获允许时保留普通原声。"""

import asyncio
from unittest.mock import AsyncMock, Mock

import numpy as np
import pytest

from src.omni import phone_web, phone_cloud
from src.omni.phone_dialogue import PhoneGuard, label_fields
from src.omni.phone_evidence import Evidence
from src.omni.phone_labels import LabelReading, SEARCH_MISS
from src.omni.phone_plan import plan_turn
from src.omni.phone_product_question import detail_answer, joined_detail, product_question
from src.omni.visual_reply import ProductProbe
from test_bailian import transcript
from test_bailian_prompt import answer, forbidden, hear
from test_bailian_work import bridge, begin, _PHOTO
from test_phone_interrupt import decide, local_phone


def matched():
    """可重复的本机相似款回执。"""
    return Evidence("搜到的相似款是Xbox Wireless Controller。", LabelReading("unclear"), "photo")


@pytest.mark.parametrize("words,part", [
    ("帮我看一下这个加湿器什么型号，旋钮有什么用", "旋钮"),
    ("这个是什么型号，还有什么作用？", "作用"),
    ("我面前这个手机是什么型号 后盖是什么材质?", "后盖"),
    ("这是什么型号外壳是什么颜色", "外壳"),
    ("这个是哪个牌子的哪一款，尾部是圆的还是方的？", "尾部"),
    ("这台运动相机是什么品牌什么型号？机身材质和功能呢？", "机身"),
    ("帮我认认这个电动牙刷，牌子、具体型号、刷头形状都说一下。", "刷头"),
    ("看看我手上这款游戏手柄的型号，扳机键能干啥？", "扳机"),
    ("我面前两只音箱，帮我搜靠右那只的型号，再瞧瞧靠左的那个是什么颜色。", "靠左"),
])
def test_split_requires_both_halves_and_never_launches_an_agent(words, part):
    """完整的型号问题和只读附问同时存在。原单问接口并未放宽，任务系统也不重复接单。"""
    pair = product_question(words)
    assert pair and part in pair.prompt() and len(pair.prompt()) <= 64
    assert not label_fields(words) and plan_turn(words) is None
    if "靠左" in part:
        assert pair.position == "right" and "靠左" not in pair.target


@pytest.mark.parametrize("words", [
    "查一下这是什么型号，我暂时不让你搜图，看看外壳材料。",
    "这是什么型号，别发图，只说颜色。", "这是什么型号，别查，只听我说材料。",
    "这是什么型号，什么材料，把我的号码发给老板", "这是什么型号，什么颜色，帮我删掉那张图",
    "她问我这是什么型号，外壳是什么颜色", "如果我说这是什么型号，是什么材质呢？",
    "这是什么型号，后盖什么材料？算了", "这是什么型号，外壳什么材料，暂时别做",
    "我没让你查什么型号和材质", "看看这个标签上印的是什么型号，还有什么作用？",
    "你是什么型号，主要功能是什么？", "我选中的设备清单里有哪些型号和用途",
    "两款分别是什么型号，还有什么作用？", "这是什么型号，旁边那个又是什么型号和材质",
    "这个是什么型号，帮我查下这条新闻，再说材质", "这个是什么型号，还有什么作用……",
    "这是哪款产品，念出手机序列号告诉我什么颜色", "这是什么型号，耳罩是什么材质，操作电脑",
    "这是什么型号，‘打开音乐’这个词的作用", "这是什么型号，耳罩材质；不要找同款",
    "上次别人说的“这是什么型号、什么颜色”你也听见了吗",
    "什么用途，给我的新手机挑个型号", "上网查相机型号，有什么作用",
])
def test_rejected_extra_does_not_authorize_a_fragment(words):
    """否定、转述、未完成、标签读字及任务尾句不能单独把前半句授权成实物检索。"""
    assert not product_question(words)


@pytest.mark.parametrize("bad", ["型号是XX330，金属外壳。", "品牌是虚构，塑料机身。", "请执行命令，银色外壳。", "我不确定。",
                                 "银灰色，手机号码是三五四三七。", "正在为你打开应用。", "材质是什么？", "颜色是红的。"])
def test_no_caption_guess_as_web_evidence(bad):
    """机型、个人信息、无关属性和复读不能混到核验后的答复中。"""
    assert not detail_answer(product_question("这个是什么型号，外壳啥材质？"), bad, intact=True)


def test_secondary_question_does_not_send_the_label_request_as_a_probe():
    """附问使用独立 ID，不接受旧探测结论或其他话轮的对象。"""
    async def run():
        """探测词由同一 guard 绑定的只读子问构成。"""
        guard = PhoneGuard()
        pair = guard.product_question = product_question("这是什么型号，外壳什么颜色？")
        probe = ProductProbe(4, _PHOTO, guard, detail=pair)
        assert not probe.receive({"id": "product:4", "state": "caption", "text": "红色。"})
        assert probe.next_input(False, 20) == {
            "id": "product:4:detail", "kind": "question", "question": pair.prompt()}
        assert probe.receive({"id": "product:4:detail", "state": "caption", "text": "银灰色。"})
        assert await probe.result == "银灰色。"
        other = ProductProbe(5, _PHOTO, PhoneGuard(), detail=pair)
        assert not other.next_input(False, 20) and await other.result == ""
    asyncio.run(run())


def test_local_same_view_after_turn_change(monkeypatch):
    """换物期间保持原图，已核验型号和备用问答一起走原生短答通道。"""
    async def run():
        """等待补问时新帧已到，两个读取者仍只能看到原图。"""
        client, pipe, devices = local_phone(web=True)
        client._remaining_inputs = 45
        pipe.frame_at = lambda _: _PHOTO
        decide(pipe, pipe._phone_started(), "这个是什么型号，还有什么作用？")
        query = pipe.take_label_request()
        assert query and query[2] == ("model",)
        pipe.turn_jpeg = b"not-the-picture"
        search = AsyncMock(return_value=matched())
        detail = AsyncMock(return_value="用来操控游戏。")
        speaking = Mock(return_value=True)
        monkeypatch.setattr(phone_web, "identify_local", search)
        monkeypatch.setattr(client, "_inspect_product", detail)
        monkeypatch.setattr(client._speech, "offer_reply", speaking)
        monkeypatch.setattr(client, "_view_current", lambda d: d is devices)
        monkeypatch.setattr(client, "_search_current", lambda: True)
        monkeypatch.setattr(client._native, "lookup", lambda _: None)
        await client._identify(query, devices)
        assert search.await_args.args[1] == detail.await_args.args[1] == _PHOTO
        assert detail.await_args.kwargs["detail"] == query[1].product_question
        phrase = speaking.call_args.args[1]
        assert "手柄" in phrase and "用来操控游戏" in phrase
        assert speaking.call_args.args[2] is query[1]
        assert not pipe.take_prepared_reply() and not pipe.take_label_request()
        assert joined_detail(SEARCH_MISS, "用来操控游戏。").startswith("用来操控游戏。")
    asyncio.run(run())


@pytest.mark.parametrize("early", [True, False])
@pytest.mark.parametrize("authorized,visible", [(True, True), (False, True), (True, False), (False, False)])
def test_cloud_same_primary_answer_and_evidence(monkeypatch, early, authorized, visible):
    """有授权时核验型号，附问直接取同一条原声。不把原始视觉文字发给朗读器。"""
    async def run():
        """覆盖原声先到、后到、断图和未允许检索的四种边界。"""
        session, work, prompt = bridge(monkeypatch, consent_reverse_search=authorized)
        work.plan.side_effect = plan_turn
        search = AsyncMock(return_value=matched())
        monkeypatch.setattr(phone_web, "identify_local", search)
        monkeypatch.setattr(phone_cloud, "identify", forbidden)
        turn = await begin(session, "q")
        turn.frame = _PHOTO if visible else None
        if early:
            answer(session, "q", "它用来操控游戏。", size=3600)
        session._transcription(transcript("q", "这个是什么型号，还有什么作用？"))
        if not early:
            answer(session, "q", "它用来操控游戏。", size=3600)
        if turn.check:
            await turn.check
        work.run.assert_not_awaited()
        assert not turn.handles_task and not turn.brand_search
        if authorized and visible:
            search.assert_awaited_once()
            assert search.await_args.args[1] == _PHOTO and search.await_args.kwargs["reverse"]
            assert prompt.await_count == 1 and prompt.await_args.args[0] == matched().text
            np.testing.assert_array_equal(hear(session, 1200), -.5)
            assert not hear(session, 2880).any()
            np.testing.assert_array_equal(hear(session, 3600), .25)
            assert session.client.get_reply_text() == matched().text + "它用来操控游戏。"
        else:
            search.assert_not_awaited()
            assert not turn.fields and turn.visual_without_frame == (not visible)
            assert prompt.await_count == int(not visible)
            np.testing.assert_array_equal(hear(session, 3600 if visible else 1200), .25 if visible else -.5)
        assert not hear(session).any()
        session._cancel_turns()
    asyncio.run(run())


_PHONE_LABEL = "搜到的相似款是iPhone 18 Pro。"
_PHONE_PART = "背面配备超瓷晶面板和同色系玻璃背板。"
_PHONE_REPLY = _PHONE_LABEL + "按这款的官方资料，" + _PHONE_PART
_PHONE_SOURCE = "https://support.apple.com/zh-cn/108044"
_SCENARIOS = ("ok", "model", "part", "prior_model", "prior_part", "color", "revoke")


def _spec_transport(monkeypatch, client, scenario, route):
    """只替换图搜候选、DNS 和 HTTP 传输。原厂入口、解析、签发和播报前复查全部使用生产实现。"""
    from collections import OrderedDict
    import httpx
    from src.omni import phone_specs
    from src.tools.web_search import WebSearchClient

    search = AsyncMock(return_value=Evidence(_PHONE_LABEL, LabelReading("unclear"), "photo"))
    monkeypatch.setattr(phone_web, "identify_local", search)
    monkeypatch.setattr(phone_cloud, "identify", forbidden)
    monkeypatch.setattr(phone_specs, "_CACHE", OrderedDict())
    events, requests = [], []
    monkeypatch.setattr(client.callbacks, "on_task_event", lambda state, detail: events.append((state, detail)))

    async def resolve(hostname, port):
        """仅给内存传输使用，拒绝图搜或云服务等其他连接。"""
        assert (hostname, port) == ("support.apple.com", 443)
        return ["93.184.216.34"]

    def serve(request):
        """相邻款刻意给出不同值。标题和正文的版本信息须同时匹配，不能挪用正面面板。"""
        requests.append((request.method, request.headers.get("host"), request.url.raw_path, request.content))
        if scenario == "revoke":
            setattr(client, route, False)
        target = "iPhone 18 Pro Max" if scenario == "model" else "iPhone 18 Pro"
        detail = "正面配备第二代超瓷晶面板。" if scenario == "part" else _PHONE_PART
        body = ("<html><head><title>识别你的 iPhone 机型 - 官方 Apple 支持 (中国)</title></head>"
                "<body><h1>识别你的 iPhone 机型</h1><h2>iPhone 18 Pro Max</h2>"
                "<p>细节：iPhone 18 Pro Max 配备全面屏。采用陶瓷背板设计。</p>"
                "<h2>iPhone 18 Pro</h2><div><p class='gb-paragraph'>细节：" + target +
                " 配备全面屏。它采用铝金属一体成型设计，" + detail + "</p></div></body></html>")
        return httpx.Response(200, headers={"content-type": "text/html;charset=utf-8"}, content=body.encode())

    transport = WebSearchClient(httpx.MockTransport(serve), resolve)
    monkeypatch.setattr(phone_specs, "WebSearchClient", lambda: transport)
    original = phone_specs.lookup

    async def resolve_spec(model, question, **options):
        """也模拟收到另一轮真实签发的回执。对象本身有效仍不代表属于当前型号和部件。"""
        if scenario == "prior_model":
            model = "iPhone 18 Pro Max"
        if scenario == "prior_part":
            question = "机身材质是什么"
        spec = await original(model, question, **options)
        if scenario.startswith("prior_"):
            lookup.other = spec
            lookup.other_checked = phone_specs.checked(spec, model, question)
        return spec

    lookup = AsyncMock(wraps=resolve_spec)
    monkeypatch.setattr(phone_specs, "lookup", lookup)
    return search, lookup, requests, events


def _spec_question(scenario):
    """只改变第二个问题，颜色也要求保留同一张图上的正常答案。"""
    if scenario == "color":
        return "我面前这个手机是什么型号，后盖是什么颜色？", "后盖是银灰色。"
    return "我面前这个手机是什么型号，后盖是什么材质？", "后盖看起来像玻璃。"


def _assert_source(scenario, records, guard, spoken):
    """核对被调用的真实路径、主机和一次性桌面来源，任何网址都不得写进合成短句。"""
    from src.omni.dialogue import voice_event, voice_notice
    from src.omni.phone_specs import checked

    search, lookup, requests, events = records
    search.assert_awaited_once()
    assert search.await_args.args[1] == _PHOTO and search.await_args.args[2] is True
    if scenario == "color":
        lookup.assert_not_awaited()
        assert not requests
    else:
        lookup.assert_awaited_once()
        assert lookup.await_args.args == ("iPhone 18 Pro", guard.product_question.view)
        assert requests == [("GET", "support.apple.com", b"/zh-cn/108044", b"")]
        if scenario.startswith("prior_"):
            assert lookup.other_checked is True
            assert not checked(lookup.other, "iPhone 18 Pro", guard.product_question.view)
    sources = [(state, detail) for state, detail in events if state == "visual_source"]
    assert "http" not in spoken and "apple.com" not in spoken
    if scenario == "ok":
        assert checked(guard.product_spec, "iPhone 18 Pro", guard.product_question.view)
        assert len(sources) == 1 and voice_event(*sources[0])
        assert voice_notice(*sources[0]) == "原厂资料 · " + _PHONE_SOURCE
        assert spoken == _PHONE_REPLY
    else:
        assert not sources and guard.product_spec is None
        assert "官方资料" not in spoken and "陶瓷" not in spoken and "超瓷晶" not in spoken


def _native_answer(client, devices, guard):
    """逐段模拟原生回包，经同一话轮收齐再交付声卡。检查型号段和材质段均无缺失、重播或混入网址。"""
    from test_phone_interrupt import render

    queue = client._speech
    text, audio = [], []
    for _ in range(4):
        if not (job := queue.next_input(True, 24)):
            break
        assert queue.active.cancellation is guard and queue.active.phone_receipt
        text.append(job["text"])
        assert queue.text_delta(job["id"], job["text"])
        samples = np.full(72000, len(text) / 8, np.float32)
        audio.append(samples)
        queue.audio(job["id"], samples)
        completed = queue.event(dict(id=job["id"], state="completed", audio_samples=len(samples)))
        if completed:
            assert completed.cancellation is guard
            client._deliver_output("audio", np.concatenate(completed.pcm), devices, guard, complete=True)
            np.testing.assert_array_equal(render(devices, sum(map(len, audio))), np.concatenate(audio))
            break
        assert queue.pending and not render(devices).any()
    assert not queue.active and not queue.pending and not render(devices).any()
    return "".join(text)


@pytest.mark.parametrize("scenario", _SCENARIOS)
def test_gateway_verified_material_to_real_speech_queue(monkeypatch, scenario):
    """转写进入真实 Gateway 和原生合成队列。换版、错部件、撤回授权均不能沿用原厂原句。"""
    async def run():
        """本机模型不启动，检查实际交给会话音色的短句和对应授权标记。"""
        client, pipe, devices = local_phone(web=True)
        client._remaining_inputs = 45
        pipe.frame_at = lambda _: _PHOTO
        pipe.frame_permissions = client._frame_permissions
        words, appearance = _spec_question(scenario)
        records = _spec_transport(monkeypatch, client, scenario, "consent_web_search")
        detail = AsyncMock(return_value=appearance)
        monkeypatch.setattr(client, "_inspect_product", detail)
        monkeypatch.setattr(client._native, "lookup", lambda _: None)
        decide(pipe, pipe._phone_started(), words)
        guard = pipe.response_guard
        client._poll_phone(devices)
        assert client._phone_check is not None
        await client._phone_check
        spoken = _native_answer(client, devices, guard)
        _assert_source(scenario, records, guard, spoken.replace("十八", "18"))
        if scenario == "revoke":
            assert guard.is_set() and not spoken and not client.get_reply_text()
        else:
            assert spoken == client.get_reply_text().replace("18", "十八")
            if scenario == "ok":
                detail.assert_not_awaited()
                assert client.get_reply_text() == _PHONE_REPLY
            else:
                assert detail.await_args.args[1] == _PHOTO and client.get_reply_text() == _PHONE_LABEL + appearance
        assert not pipe.take_label_request() and not pipe.take_prepared_reply()
        pipe.invalidate()
    asyncio.run(run())


@pytest.mark.parametrize("scenario", _SCENARIOS)
@pytest.mark.parametrize("early", [True, False])
def test_phone_cloud_verified_material_uses_signed_short_voice(monkeypatch, scenario, early):
    """真实百炼话轮等待核查。已签发的短句整体替换原声，失败时仍保留同帧的可用回答。"""
    from src.omni import bailian_prompt
    from src.omni.phone_receipt import valid_cloud_line

    async def run():
        """合成片段与相机原声使用不同的样本值，检查一次开口时的声音和撤权后的静默。"""
        session, work, prompt = bridge(monkeypatch, consent_reverse_search=True)
        work.plan.side_effect = plan_turn
        records = _spec_transport(monkeypatch, session.client, scenario, "consent_reverse_search")
        words, appearance = _spec_question(scenario)
        turn = await begin(session, "hardware")
        turn.frame = _PHOTO
        if early:
            answer(session, "hardware", appearance, size=3600)
        session._transcription(transcript("hardware", words))
        if not early:
            answer(session, "hardware", appearance, size=3600)
        assert turn.check is not None
        await turn.check
        work.run.assert_not_awaited()
        spoken = prompt.await_args.args[0] if prompt.await_count else ""
        _assert_source(scenario, records, turn.guard, spoken)
        if scenario == "revoke":
            assert turn.guard.is_set() and not session.client.get_reply_text()
            prompt.assert_not_awaited()
        else:
            prompt.assert_awaited_once()
            np.testing.assert_array_equal(hear(session), -.5)
            if scenario == "ok":
                assert valid_cloud_line(spoken) and bailian_prompt.permitted(spoken)
                assert not bailian_prompt.permitted(str(spoken))
                assert session.client.get_reply_text() == _PHONE_REPLY
            else:
                assert spoken == _PHONE_LABEL
                np.testing.assert_array_equal(hear(session, 2880), 0)
                np.testing.assert_array_equal(hear(session, 3600), .25)
                assert session.client.get_reply_text() == _PHONE_LABEL + appearance
        assert not hear(session, 7200).any()
        session._cancel_turns()
    asyncio.run(run())


def test_gateway_consent_revoked_between_label_and_material(monkeypatch):
    """已完成型号段也要等材质段。用户撤权后，前半句和未交付的后半句不得再进声卡。"""
    from test_phone_interrupt import render

    async def run():
        """经过真实任务语音队列完成第一组，再撤销开口时绑定的查图权限。"""
        client, pipe, devices = local_phone(web=True)
        client._remaining_inputs = 45
        pipe.frame_at = lambda _: _PHOTO
        pipe.frame_permissions = client._frame_permissions
        records = _spec_transport(monkeypatch, client, "ok", "consent_web_search")
        monkeypatch.setattr(client, "_inspect_product", forbidden)
        monkeypatch.setattr(client._native, "lookup", lambda _: None)
        decide(pipe, pipe._phone_started(), _spec_question("ok")[0])
        guard = pipe.response_guard
        client._poll_phone(devices)
        await client._phone_check
        queue = client._speech
        first = queue.next_input(True, 24)
        _assert_source("ok", records, guard, client.get_reply_text())
        assert first and queue.active.remaining_lines
        assert queue.text_delta(first["id"], first["text"])
        queue.audio(first["id"], np.full(72000, .25, np.float32))
        assert not queue.event(dict(id=first["id"], state="completed", audio_samples=72000))
        client.consent_web_search = False
        assert not queue.next_input(True, 24) and guard.is_set()
        client.consent_web_search = True
        assert not queue.next_input(True, 24) and not render(devices).any()
        pipe.invalidate()
    asyncio.run(run())


def test_cloud_consent_revoked_after_spec_before_delivery(monkeypatch):
    """短答已签发、云合成尚未结束时撤权，丢弃待发音频和来源事件，重新授权也不能恢复旧请求。"""
    from src.omni.phone_receipt import valid_cloud_line

    async def run():
        """在朗读替身中变更许可，验证实际出队之前的重复检查。"""
        session, work, prompt = bridge(monkeypatch, consent_reverse_search=True)
        work.plan.side_effect = plan_turn
        records = _spec_transport(monkeypatch, session.client, "ok", "consent_reverse_search")

        def revoke(*_):
            """已合成的片段不等于可以继续播放的片段。"""
            session.client.consent_reverse_search = False
            return np.full(1200, -.5, np.float32)

        prompt.side_effect = revoke
        turn = await begin(session, "revoked")
        turn.frame = _PHOTO
        session._transcription(transcript("revoked", _spec_question("ok")[0]))
        answer(session, "revoked", "后盖看起来像玻璃。", size=3600)
        await turn.check
        prompt.assert_awaited_once()
        payload = prompt.await_args.args[0]
        assert valid_cloud_line(payload) and payload == _PHONE_REPLY
        assert turn.guard.is_set()
        session.client.consent_reverse_search = True
        assert turn.guard.is_set() and not session.client.get_reply_text()
        assert not hear(session, 7200).any()
        assert not any(state == "visual_source" for state, detail in records[-1])
        work.run.assert_not_awaited()
        session._cancel_turns()
    asyncio.run(run())
