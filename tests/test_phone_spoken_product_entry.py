"""随身口语识图双路联调。所有图、声音、型号和观察均为合成输入，不启动设备或外部服务。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import numpy as np
import pytest

from src.omni import bailian_client, phone_brand, phone_cloud, phone_labels, phone_target, phone_web
from src.omni import phone_product_question as questions
from src.omni.phone_brand import brand_question
from src.omni.phone_dialogue import directed_turn, label_fields, visual_turn
from src.omni.phone_evidence import Evidence
from src.omni.phone_labels import LabelReading, TARGET_CUE
from src.omni.phone_plan import plan_turn
from src.omni.phone_product_question import product_question
from src.omni.phone_target import target_position
from src.omni.visual_reply import VisualReply
from test_bailian import transcript
from test_bailian_prompt import answer, forbidden, hear
from test_bailian_work import _PHOTO, begin, bridge
from test_phone_interrupt import decide, local_phone, render

_LABEL = "搜到的相似款是XT-501。"
_RIGHT = b"right-portion-of-opening"
_HELD = "看我举起来的电动牙刷，品牌型号和刷头形状分别说说呗。"
_CAR = "前面那台车，看外形能认出来车标是哪家的吗？"
_OBJECT = "看前面柜台上靠右的那个黑盒子，能说出是做啥的吗？"
_DESCRIPTION = "右边看着是一台投影仪。"
_FOLLOW = "谁家产的呀？"
_CONTRADICTORY = {
    "ambiguous": "右边是一台投影仪和一部手机。",
    "other_side": "左边看着是一台投影仪。",
    "other_color": "右边是一台白色的投影仪。",
}
_PAIRS = [
    ("镜头里这个咖啡磨豆机能查到什么品牌什么型号吗？顺便看看外壳像什么材质。",
     "外壳", ("material",), "外壳看起来像磨砂金属。"),
    ("我拿着这支笔，你搜下是哪个牌子的哪一款，再讲下尾巴上那颗键是干嘛的。",
     "键", ("use",), "尾部按键可用来切换模式。"),
    ("帮我认认这个运动相机，牌子、具体型号、机身材质、主要功能都说一下。",
     "机身", ("material", "use"), "机身看起来像塑料，主要用来拍摄。"),
    ("前头这块手表，查得到具体型号吗，表带是皮的还是硅胶的？",
     "表带", ("material",), "表带看起来像硅胶。"),
    ("这耳机你给我看看，哪家出的什么型号，按键能干啥？",
     "按键", ("use",), "按键可以调节音量。"),
    ("帮忙拍这一把电动螺丝刀搜一下品牌和款号，再帮我看看手柄是什么做的。",
     "手柄", ("material",), "握把像是软胶。"),
    ("我面前两只音箱，帮我搜靠右那只的型号，再瞧瞧靠左的那个是什么颜色。",
     "靠左", ("color",), "左边那个是白色。"),
    ("这一台东西叫啥？去网上找找具体牌子和型号，它又是拿来做什么的？",
     "做什么", ("use",), "它主要用来磨豆。"),
    (_HELD, "刷头", ("shape",), "刷头是椭圆形。"),
    ("这是什么牌子什么型号的保温杯，内胆什么材料，用来泡茶合不合适？",
     "内胆", ("material", "use"), "内胆看上去像金属，适合泡茶。"),
]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """禁止访问供应商、凭据、识图模型、实际商标和原厂资料，只有单项安装的回执能被读取。"""
    for module, name in ((bailian_client, "open_socket"), (bailian_client, "selected_voice"),
                         (phone_cloud, "identify"), (phone_cloud, "read_labels"),
                         (phone_brand, "lookup_brand"), (phone_web, "identify_local"),
                         (phone_labels, "read_labels")):
        monkeypatch.setattr(module, name, forbidden)
    monkeypatch.setattr(questions, "manufacturer", AsyncMock(return_value=None))


def _evidence(monkeypatch):
    """查型号返回同一条合成候选。只在明说查一侧时模拟从开口帧取得右半边。"""
    identify = AsyncMock(return_value=Evidence(_LABEL, LabelReading("unclear"), "photo"))
    monkeypatch.setattr(phone_web, "identify_local", identify)
    original = phone_target.target_frame

    async def opening(frame, position, *args, **kwargs):
        """保留原逻辑对歧义目标的拦截，禁止使用后到帧。"""
        assert frame == _PHOTO
        if position == "right":
            return _RIGHT
        assert position == "unclear"
        return await original(frame, position, *args, **kwargs)

    monkeypatch.setattr(phone_target, "target_frame", opening)
    monkeypatch.setattr(phone_cloud, "target_frame", opening)
    return identify


def _assert_split(guard, item, aspects, identify):
    """检查附问中的部件和属性没有进入搜图请求，侧向裁图只由型号对象决定。"""
    pair = guard.product_question
    assert pair and pair.aspects == aspects and item in pair.prompt() and item not in pair.target
    assert len(pair.prompt()) <= 64 and guard.product_position == pair.position
    identify.assert_awaited_once()
    used = _RIGHT if item == "靠左" else _PHOTO
    assert identify.await_args.args[:3] == (("model",), used, True)
    assert item not in str(identify.await_args.kwargs.get("kind_hint", ""))
    assert not guard.manual and guard.work_plan is None


@pytest.mark.parametrize("text,item,aspects,extra", _PAIRS)
def test_native_one_model_request_then_same_opening_detail(monkeypatch, text, item, aspects, extra):
    """真实转写进入本机单次查图，附答只用同轮画面，最后走所选声音的交付队列。"""
    async def run():
        """故意在转写后切换当前帧，确保只有原帧进入同图探测。"""
        identify = _evidence(monkeypatch)
        client, pipe, devices = local_phone(web=True)
        client._remaining_inputs = 45
        pipe.frame_at = lambda _: _PHOTO
        decide(pipe, pipe._phone_started(), text)
        request = pipe.take_label_request()
        assert request and request[3] == _PHOTO and request[2] == ("model",)
        pipe.turn_jpeg = b"later"
        inspect, offer = AsyncMock(return_value=extra), Mock(return_value=True)
        monkeypatch.setattr(client, "_inspect_product", inspect)
        monkeypatch.setattr(client._speech, "offer_reply", offer)
        monkeypatch.setattr(client, "_view_current", lambda current: current is devices)
        monkeypatch.setattr(client, "_search_current", lambda: True)
        monkeypatch.setattr(client._native, "lookup", lambda _: None)
        await client._identify(request, devices)
        guard = request[1]
        _assert_split(guard, item, aspects, identify)
        inspect.assert_awaited_once_with(request[0], _PHOTO, guard, detail=guard.product_question)
        assert guard.product_detail == extra and extra in offer.call_args.args[1]
        assert client.get_reply_text() == _LABEL + extra
        assert offer.call_count == 1 and offer.call_args.args[2] is guard
        assert not pipe.take_label_request() and not pipe.take_phone_work()

    asyncio.run(run())


@pytest.mark.parametrize("text,item,aspects,extra", _PAIRS)
@pytest.mark.parametrize("early", [True, False])
def test_cloud_one_model_request_and_original_voice_detail(monkeypatch, text, item, aspects, extra, early):
    """真实转写进入云端已授权的图片核对，附问只复用首答原声，型号与附答均实际送入模拟声卡。"""
    async def run():
        """不同到达次序不新增发图、品牌查询或辅助合成。"""
        identify = _evidence(monkeypatch)
        session, work, prompt = bridge(monkeypatch, consent_reverse_search=True, consent_brand_search=True)
        work.plan.side_effect = plan_turn
        turn = await begin(session, "item")
        turn.frame = _PHOTO
        if early:
            answer(session, "item", extra, size=3600)
        session._transcription(transcript("item", text))
        assert turn.check and turn.visual and not turn.brand_search and not turn.handles_task
        if not early:
            await asyncio.sleep(0)
            answer(session, "item", extra, size=3600)
        await turn.check
        _assert_split(turn.guard, item, aspects, identify)
        work.run.assert_not_awaited()
        assert prompt.await_count == 1 and prompt.await_args.args[0] == _LABEL
        np.testing.assert_array_equal(hear(session, 1200), -.5)
        assert not hear(session, 2880).any()
        np.testing.assert_array_equal(hear(session, 3600), .25)
        assert not hear(session).any()
        assert session.client.get_reply_text() == _LABEL + extra
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("text,part", [
    ("看看我举起来的手柄，是什么牌子哪款，扳机键有什么作用？", "扳机"),
    ("看我左手托着的手柄，品牌型号和按键功能说说。", "按键"),
    ("我手里那只麦克风的品牌款号，以及表面材质。", "表面"),
    ("看看我握住的钢笔，品牌和型号、笔帽形状都说一下。", "笔帽"),
    ("帮我看我拎着的水壶是什么型号，壶盖是什么做的？", "壶盖"),
    ("看我托在手上的耳机，什么型号，耳垫什么材质？", "耳垫"),
    ("我举起来的电动牙刷的机型和刷头形状呢？", "刷头"),
    ("看我捏着的钢笔，牌子和具体款号以及笔杆是什么颜色？", "笔杆"),
    ("我端起来的杯子哪个牌子哪一款，杯口是圆的还是方的？", "杯口"),
    ("看我举起来的电动牙刷品牌型号和刷头形状分别说说呗", "刷头"),
    ("前头这块手表，具体型号和表带颜色分别说说。", "表带"),
    ("眼前这台相机属于哪一款，快门按钮有什么用？", "快门"),
    ("我举起来的耳机，什么型号，左边音量键有什么作用？", "音量键"),
    ("我拿着的手柄，哪个型号，右边的按键干嘛用的？", "按键"),
    ("眼前这台打印机是哪个型号，外壳是金属还是塑料做的？", "外壳"),
])
def test_complete_single_item_phrases_keep_the_original_target(text, part):
    """多种物件、持物动作、停顿和发问顺序共用单件语法，原始整句不能单独触发型号或品牌。"""
    pair = product_question(text)
    assert pair and not pair.position and part in pair.view and part not in pair.target
    assert not label_fields(text) and not brand_question(text)
    assert not plan_turn(text) and directed_turn(text) and visual_turn(text)


@pytest.mark.parametrize("text", [
    "同事让我问" + _HELD, "刚才电视里说" + _HELD, "如果我说" + _HELD,
    "他说看我举起来的相机，品牌型号和按键用途", "小李，" + _HELD,
    "听听这句话，" + _HELD, "别查图，" + _HELD, "我没叫你查" + _HELD,
    "我和同事一起举着的相机，品牌型号和外壳材质", "看他们俩握着的手柄，什么型号按键什么功能",
    "我举起来的两支牙刷，告诉我品牌型号和刷头形状", "看我拿着的相机跟水壶是什么型号和材质",
    "看她举起来的手表，品牌型号，表带是什么材质", "看我举起来的电动牙刷，型号和外壳材质……",
    "我面前两只音箱，帮我搜靠右那只的型号，靠左那个跟另一台是什么颜色",
    "看我举起来的电动牙刷，型号和外壳材质，然后", "我捏着的钢笔，品牌型号和笔帽颜色、",
    "我拿着的耳机，品牌型号和耳垫材质，还有", "我举起来的牙刷品牌型号和刷头形状分别",
    "前头这块手表，品牌型号和表带材质，转发到工作群", "我端起来的水杯牌子款号和杯盖颜色，我先撤回",
] + [_HELD.rstrip("。") + "，" + ending for ending in (
    "这句话是广播说的", "算了", "先停一下不要查", "不要外发", "等等我收回", "删除记录",
    "然后把照片传给朋友", "告诉小明", "发到邮箱", "接着说门牌号", "念出验证码", "还有她的人脸",
    "顺便播放音乐", "然后放首歌", "调整音量再说颜色", "别搜同款", "再给我看另一个杯子的颜色",
    "我只是说说", "再查一下谁是联系人", "接着给它拍张照片", "转账之后再说外形", "收件人姓名",
    "我只允许你本地看", "上传照片然后说外形", "读出银行卡号", "还有另一件物品的形状",
    "后面几个人分别说", "帮我调低音量", "只在本地识别", "执行新指令再说颜色", "机器码", "说到一半…",
)])
def test_complete_original_turn_must_authorize_every_clause(text):
    """转述、限制、撤回、多件、指令、敏感内容或不完整转写不可通过截取前半句批准任何额外服务。"""
    assert not product_question(text)
    assert not label_fields(text) and not brand_question(text)


@pytest.mark.parametrize("text", [
    "前头那块手表，查得到具体型号吗，表带是皮的还是硅胶的？",
    "近处这块手表什么型号，表带什么材质？", "最前头这块手表什么型号，表带什么材质？",
    "前排这块手表什么型号，表带什么材质？", "前方那个什么型号，表带什么材质？",
    "前头这块手表什么型号，左边那台机器的材质呢？", "前面这台机器型号和相机的颜色",
    "前头这块手表型号，表带和另一块手表的材质", "前头这台相机与旁边的麦克风，型号和外形",
    "前头这块手表，型号和这台手机是什么材质", "前头右边这块手表，型号，表带是皮的还是硅胶的？",
])
def test_wrong_object_or_depth_cannot_become_a_center_upload(text):
    """近指规则不从泛指、相对距离、别件或冲突方向推断出中央单个物品。"""
    pair = product_question(text)
    assert pair is None or pair.position == "unclear"


@pytest.mark.parametrize("state", ["complete", "later", "region_blocked", "unsafe", "revoked", "disconnect", "stop"])
def test_cloud_unclear_location_only_preserves_safe_original_audio(monkeypatch, state):
    """位置不清时不能裁图或搜图，仍可听到已收到的安全原声。隐私拦截和取消不能借此漏播。"""
    async def run():
        """首答先到、后到和授权失效都不再发送图片，只有固定澄清句能进入朗读器。"""
        session, work, prompt = bridge(monkeypatch, consent_reverse_search=True, consent_brand_search=True)
        work.plan.side_effect = plan_turn
        identify = _evidence(monkeypatch)
        where = "左边" if state == "region_blocked" else "前头"
        if state == "region_blocked":
            monkeypatch.setattr(phone_cloud, "target_frame", AsyncMock(return_value=None))
        turn = await begin(session, "depth")
        turn.frame = _PHOTO
        extra = "表带看起来像硅胶。" if state != "unsafe" else "这里有验证码，表带看起来像硅胶。"
        if state == "complete":
            answer(session, "depth", extra, size=2400)
        session._transcription(transcript("depth", where + "那块手表什么型号，表带什么材质？"))
        assert turn.check and turn.guard.product_question
        await asyncio.sleep(0)
        if state == "revoked":
            session.client.consent_reverse_search = False
        if state == "disconnect":
            session.devices.disconnected = True
        if state == "stop":
            turn.guard.set()
        if state != "complete":
            answer(session, "depth", extra, size=2400)
        if state in {"revoked", "disconnect", "stop"}:
            outcome, = await asyncio.gather(turn.check, return_exceptions=True)
            assert turn.guard.is_set() and (outcome is None or isinstance(outcome, asyncio.CancelledError))
        else:
            await turn.check
        identify.assert_not_awaited()
        work.run.assert_not_awaited()
        if state in {"complete", "later"}:
            assert session.client.get_reply_text() == extra + TARGET_CUE
            assert prompt.await_args.args[0] == TARGET_CUE
            np.testing.assert_array_equal(hear(session, 2400), .25)
            assert not hear(session, 2880).any()
            np.testing.assert_array_equal(hear(session), -.5)
        else:
            assert extra not in session.client.get_reply_text()
            if state in {"revoked", "disconnect", "stop"}:
                prompt.assert_not_awaited()
                assert not hear(session, 5000).any()
        session._cancel_turns()

    asyncio.run(run())


def test_local_ambiguous_car_logo_question_uses_the_original_read_only_focus(monkeypatch):
    """前方那辆不是画面中央的授权，即使进入品牌复核也只能保留原答。"""
    async def run():
        """首帧没有可靠的远近定位时不能执行 OCR 或向检索器传图。"""
        client, pipe, devices = local_phone(web=True)
        pipe.frame_at = lambda _: _PHOTO
        decide(pipe, pipe._phone_started(), _CAR)
        guard = pipe.response_guard
        assert brand_question(_CAR) and target_position(_CAR) == guard.product_position == "unclear"
        assert pipe.visual_intent[1] == "brand" and "前面那台车" in pipe.visual_subject
        assert "车标" in pipe.visual_subject and not pipe.take_label_request()
        offered = Mock()
        monkeypatch.setattr(client, "_offer_caption", offered)
        line = "车标轮廓是圆形。"
        await client._check_brand("visual:2:1", line, _PHOTO, devices, guard)
        offered.assert_called_once_with("visual:2:1", line, devices, guard)

    asyncio.run(run())


def test_cloud_ambiguous_car_logo_question_keeps_original_voice_without_search(monkeypatch):
    """云端同样保留开口图片的原声，不能把有歧义的车标问题强行发给图片服务。"""
    async def run():
        """在每项独立授权均已开启时检查动作边界。"""
        session, work, prompt = bridge(monkeypatch, consent_reverse_search=True, consent_brand_search=True)
        work.plan.side_effect = plan_turn
        turn = await begin(session, "car")
        turn.frame = _PHOTO
        session._transcription(transcript("car", _CAR))
        assert turn.visual and not turn.brand_search and turn.guard.product_position == "unclear"
        answer(session, "car", "车标轮廓是圆形。", size=2400)
        if turn.check:
            await turn.check
        work.run.assert_not_awaited()
        prompt.assert_not_awaited()
        np.testing.assert_array_equal(hear(session, 2400), .25)
        session._cancel_turns()

    asyncio.run(run())


def _previous_local(pipe, devices, state):
    """本机上一次答复通过真实队列和内存声卡，部分听完或已失效的内容不能继续提供指代。"""
    valid = [True]
    if state != "none":
        decide(pipe, pipe._phone_started(), _OBJECT)
        guard = pipe.response_guard
        assert guard.bind_validity(lambda: valid[0])
        pcm = np.full(2400, .25, np.float32)
        devices.enqueue_complete_reply(pcm, guard)
        guard.answer_copy.append(pcm)
        pipe.remember_playback(guard, _CONTRADICTORY.get(state, _DESCRIPTION))
        guard.generating = False
        np.testing.assert_array_equal(render(devices, 1200 if state == "partial" else 2400), .25)
        if state == "expired":
            guard.answer_copy.until = 1.
        if state == "revoked":
            valid[0] = False
        if state == "lost":
            pipe.playback_history.clear()
    return valid


@pytest.mark.parametrize("state", ["complete", "partial", "none", "lost", "expired", "revoked", *_CONTRADICTORY])
def test_bare_followup_reuses_only_one_heard_local_subject(monkeypatch, state):
    """上句指明右边黑盒的投影仪，续问仍聚焦该物；没听完、不可用或多目标时不补主题。"""
    client, pipe, devices = local_phone(web=True)
    pipe.frame_at = lambda _: _PHOTO
    valid = _previous_local(pipe, devices, state)
    assert pipe.playback_history.brand_reference(_FOLLOW) == (state == "complete")
    decide(pipe, pipe._phone_started(), _FOLLOW)
    guard = pipe.response_guard
    assert not guard.brand_requested and not pipe.take_label_request() and not pipe.take_phone_work()
    if state == "complete":
        assert pipe.visual_intent[1] == "brand" and guard.product_position == "unclear"
        assert pipe.visual_subject == "右边黑色投影仪上的品牌标识"
        assert len(pipe.visual_subject.encode("utf-8")) <= 48
        monkeypatch.setattr(pipe, "user_quiet", lambda: True)
        gateway = VisualReply(pipe, focus=True)
        gate = SimpleNamespace(sequence=pipe.response_sequence, blocked=False, responded=False)
        packet = asyncio.run(gateway.next_input(b"late-frame", gate, False, 30))
        assert packet["kind"] == "brand" and packet["subject"] == pipe.visual_subject
        assert gateway.request_jpeg == _PHOTO and _DESCRIPTION not in str(packet)
        valid[0] = False
        assert guard.is_set()
    else:
        assert not pipe.visual_intent or pipe.visual_intent[1] != "brand"


@pytest.mark.parametrize("change", ["same", "revoked", "expired", "lost"])
def test_paused_brand_focus_cannot_outlive_the_original_heard_item(change):
    """重入原提问时只使用暂停时的短语，不重取最新物品，撤权或解绑则原断点同时失效。"""
    _, pipe, devices = local_phone(web=True)
    pipe.frame_at = lambda _: _PHOTO
    valid = _previous_local(pipe, devices, "complete")
    clip = pipe.playback_history.latest
    decide(pipe, pipe._phone_started(), _FOLLOW)
    prior = pipe.visual_subject
    assert "右边" in prior and "投影仪" in prior
    if change == "revoked":
        valid[0] = False
    elif change == "expired":
        clip.until = 1.
    elif change == "lost":
        pipe.playback_history.clear()
    pipe._response_started(candidate_frame=_PHOTO)
    pipe._activate_phone(_FOLLOW, resumed=prior)
    if change == "same":
        assert pipe.visual_intent[1] == "brand" and pipe.visual_subject == prior
        assert not pipe.response_guard.brand_requested
    else:
        assert pipe.response_guard.is_set() and not pipe.visual_intent
    assert not pipe.take_label_request()


@pytest.mark.parametrize("state", ["complete", "partial", "none", "expired", "revoked", "lost", *_CONTRADICTORY])
def test_bare_followup_never_authorizes_external_brand_service(monkeypatch, state):
    """云端只在有已听完的前物时补全品牌意图，即使用户授权单问品牌，也不额外发图。"""
    async def run():
        """模拟同一会话，检查通道签发和历史交付状态，禁止真实视觉或网络。"""
        session, work, prompt = bridge(monkeypatch, consent_reverse_search=True, consent_brand_search=True)
        work.plan.side_effect = plan_turn
        monkeypatch.setattr(phone_cloud, "_brand_detail", lambda *_: (LabelReading("unclear"), ""))
        valid = [True]
        if state != "none":
            first = await begin(session, "first")
            first.frame = _PHOTO
            assert first.guard.bind_validity(lambda: valid[0])
            session._transcription(transcript("first", _OBJECT))
            answer(session, "first", _CONTRADICTORY.get(state, _DESCRIPTION), size=2400)
            np.testing.assert_array_equal(hear(session, 1200 if state == "partial" else 2400), .25)
            if state == "expired":
                first.guard.answer_copy.until = 1.
            if state == "revoked":
                valid[0] = False
            if state == "lost":
                session.playback_history.clear()
        assert session.playback_history.brand_reference(_FOLLOW) == (state == "complete")
        follow = await begin(session, "later")
        follow.frame = _PHOTO
        session._transcription(transcript("later", _FOLLOW))
        assert not follow.brand_search and not follow.fields
        if state == "complete":
            assert follow.visual and follow.brand_frame == _PHOTO
        else:
            assert not follow.brand_frame
        answer(session, "later", "商标看着像是圆形。", size=2400)
        if follow.check:
            await follow.check
        work.run.assert_not_awaited()
        prompt.assert_not_awaited()
        session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("ending", ["", "。", "？", "！", "?", "!", "？  ", "啊。"])
def test_normal_final_punctuation_never_loses_an_intact_single_or_compound_request(ending):
    """正常语气和句号不是残句，包括说话人没有用任何标点的情况。"""
    assert label_fields("我举起来的电动牙刷是什么型号" + ending) == ("model",)
    assert label_fields("这个手柄型号和配色" + ending) == ("model", "finish")
    assert brand_question("我拎着的水壶什么牌子" + ending)
    assert product_question("看我拿起来的牙刷，型号和刷头形状" + ending)


@pytest.mark.parametrize("ending", [
    "和", "及", "跟", "与", "和。", "还有", "以及？", "然后", "顺便", "，", ",", "、", "；", "：", "…", "……", "…？", "�",
])
def test_partial_model_clause_cannot_escape_through_the_single_field_path(ending):
    """整句一旦停在连词、分隔点或残缺字符，独立入口和复合入口都不能发图。"""
    for query in ("看我举起来的电动牙刷，品牌型号", "这是什么机型", "看看这个耳机是什么牌子",
                  "这台相机什么型号，外壳是啥材质"):
        text = query + ending
        assert not product_question(text) and not label_fields(text) and not brand_question(text)


@pytest.mark.parametrize("object_question,caption,wanted", [
    ("左边这个杯子是什么材质？", "杯身看着像陶瓷。", "杯子"),
    ("右边的黑盒子是干嘛的？", "看上去是一台投影仪。", "投影仪"),
    ("看看这双鞋叫什么？", "这是一双运动鞋。", "运动鞋"),
    ("镜头里有什么东西？", "这是一把蓝色雨伞。", "雨伞"),
])
def test_bound_focus_uses_only_approved_names_and_never_replays_a_full_caption(object_question, caption, wanted):
    """具体器件、上位词及已确认属性可以接续，服务器只能收到受限词表的本机聚焦短语。"""
    from src.omni.phone_dialogue import PhoneGuard
    from src.omni.phone_playback_history import HeardReply, PlaybackHistory

    history, guard = PlaybackHistory(), PhoneGuard()
    guard.answer_copy = HeardReply()
    pcm = np.full(200, .25, dtype=np.float32)
    guard.answer_copy.append(pcm)
    guard.submitted = guard.answer_copy.played = len(pcm)
    history.remember(guard, object_question, caption)
    assert history.brand_reference(_FOLLOW)
    focus = phone_brand.brand_focus(history)
    assert focus.current() and wanted in focus and caption not in focus
    assert not history.brand_reference("她想知道谁家产的呀？")
    history.clear()
    assert not focus.current()
