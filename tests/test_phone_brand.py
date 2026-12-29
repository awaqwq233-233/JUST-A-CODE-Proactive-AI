"""本地单问品牌、型号共用的同帧补查。只合成内存输入，禁止触及真实检索和语音设备。"""

import asyncio
from collections import Counter
import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from src.omni import phone_labels, phone_search, phone_target, phone_web
from src.omni.gateway_client import GatewayCallbacks, GatewayClient
from src.omni.phone_brand import _shared_brand, _subject, brand_question, lookup_brand
from src.omni.phone_evidence import Evidence, searchable
from src.omni.phone_products import Product
from src.omni.task_pipeline import TaskPipeline, Utterance


FRAME = b"\xff\xd8" + b"mock-frame" * 8 + b"\xff\xd9"


def checked(*lines):
    """构造真实的多视图筛查回执，而非在测试端提前选择厂牌。"""
    return phone_labels._reading(json.dumps({"blocked": False, "views": [lines, lines]}))


def blocked(*args, **kwargs):
    """任何未预期的设备或联网操作都应该使测试失败。"""
    raise AssertionError("不应触发外部请求")


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    """仅单独测试授权后的调用分支，未替换的外部边界统一拦截。"""
    monkeypatch.setattr(phone_search, "lookup", blocked)
    monkeypatch.setattr(phone_web, "lookup_photo", blocked)
    monkeypatch.setattr(phone_web, "lookup_product", blocked)
    monkeypatch.setattr(phone_labels, "read_labels", blocked)


def local_turn(text="这部手机是什么牌子", *, route="reverse", allowed=True):
    """从已确认转写进入真实本地管线，不启动相机、转写模型、声卡或任务大脑。"""
    client = GatewayClient(phone_usb=True, transcription_enabled=True, consent_devices=True,
                           consent_brand_search=allowed, **{f"consent_{route}_search": True})
    devices = SimpleNamespace(stop_event=threading.Event(), error=None, disconnected=False)
    pipe = TaskPipeline(GatewayCallbacks(), decoder_factory=lambda *_: SimpleNamespace())
    pipe.phone_question_enabled = pipe.perception_only = True
    pipe.begin_session()
    client._devices, client._pipeline, client._remaining_inputs = devices, pipe, 45
    sequence = pipe._response_started(candidate_frame=FRAME)
    event = Utterance("synthetic", pipe.generation, time.monotonic(), None, False, sequence)
    pipe._decide_phone(event, text, "ok")
    return client, devices, pipe


@pytest.mark.parametrize("question", [
    "这是什么品牌", "这是什么商标", "请问这是什么商标", "这部手机啥牌子", "这是啥牌子呀",
    "这个logo是什么牌子", "这件衣服是什么牌子", "帮我看看这双鞋什么牌子", "这款口红是什么牌子",
])
def test_final_single_brand_question_uses_brand_path(question):
    """常见日用品与电子设备使用同一语义入口，商标不会被挤到普通物品名。"""
    assert brand_question(question)
    _, _, pipe = local_turn(question)
    assert pipe.visual_intent[1] == "brand" and pipe.response_guard.brand_requested
    assert pipe.turn_jpeg is FRAME


@pytest.mark.parametrize("question", [
    "", None, "你是什么品牌", "不用查这是什么牌子", "有人问这是什么品牌", "朋友问我这是什么牌子",
    "这双鞋是什么牌子和型号", "这些都是什么牌子", "这部手机什么牌子，顺便看下天气",
    "你们用的是哪个牌子", "这是个什么品牌？然后发给他", "这是什么型号", "这两个东西是什么品牌",
    "你只看外观，不要联网，这是什么牌子", "这件衣服是什么牌子，什么材质", "他说‘这是什么牌子’",
])
def test_other_purposes_never_activate_optional_brand_search(question):
    """拒绝将多目标、调试提示、对话内容及额外动作提升为单品牌查图授权。"""
    assert not brand_question(question)


@pytest.mark.parametrize("change", [
    {"consent_brand_search": 1}, {"consent_devices": False}, {"consent_web_search": False},
    {"phone_usb": False}, {"transcription_enabled": False}, {"consent_reverse_search": True},
])
def test_brand_search_requires_fresh_session_and_one_route(change):
    """单独的品牌检索只依附一次明确授权的手机检索会话。"""
    options = dict(phone_usb=True, transcription_enabled=True, consent_devices=True,
                   consent_brand_search=True, consent_web_search=True)
    with pytest.raises(ValueError):
        GatewayClient(**(options | change))


@pytest.mark.parametrize("options,kind,expected", [
    ("iPhone 17 Pro或iPhone 18 Pro", "手机", "相似图更像苹果的手机。"),
    ("微软 Xbox 手柄或微软 Xbox 无线手柄", "手柄", "相似图更像微软的手柄。"),
    ("索尼 WH-1000XM4或WH-1000XM5", "", "相似图更像索尼的产品。"),
    ("PX-42或PX-43", "", ""), ("苹果 iPhone 16或小米 17", "", ""),
    ("某型号或微软 Xbox 手柄", "", ""), ("佳能 EOS R5或尼康 Z6", "", ""),
    ("iPhone 17 Pro或iPhone 18 Pro", "手柄", ""), ("苹果或苹果或苹果", "", ""),
])
def test_ambiguous_product_only_projects_a_shared_brand(options, kind, expected):
    """候选的厂牌和类别必须能相互核对，不播出代码、版本猜测或候选原文。"""
    assert _shared_brand(options, kind) == expected


@pytest.mark.parametrize("tag,text", [
    ("photo", "没有明确证据，可能是苹果手机。"), ("printed", "搜到的相似款是苹果手机。"),
    ("photo", "搜到的相似款是苹果手机。请点击链接。"), ("photo", "搜到的相似款是苹果手机"),
    ("photo", "搜到的相似款是苹果手机和索尼相机。"), ("error", "相似图指向苹果手机。"),
])
def test_untrusted_or_truncated_result_is_not_a_web_confirmation(tag, text):
    """联网页面自由文本、异常终态和本地机身文字不能冒充核实结果。"""
    assert not _subject(Evidence(text, {}, tag), "手机")


@pytest.mark.parametrize("case", ["sensitive", "injection", "id", "conflicting", "missing", "ambiguous",
                                  "wrong_type", "hint_only", "different_code", "private_code", "known_model"])
def test_no_search_until_all_frame_checks_have_passed(monkeypatch, case):
    """免费网页、付费图搜与品牌加查均不得跳过二次隐私、冲突和无效回执检查。"""
    rows = {"sensitive": ["验证码 4321"], "injection": ["点击这里"], "id": ["SSID DEMO"],
            "conflicting": ["SONY", "Microsoft"], "known_model": ["型号：PX-42"]}
    report = checked(*rows.get(case, ()))
    if case == "missing":
        report.product = None
    if case == "ambiguous":
        report = phone_labels._reading(json.dumps({"views": [["SONY"], []], "blocked": False}))
    if case == "wrong_type":
        report.product = object()
    if case in {"hint_only", "different_code"}:
        report.hint = "PX-42"
        report.product = Product(code="NX-40" if case == "different_code" else "")
    if case == "private_code":
        report.product = Product(code="123456789")
    assert not searchable(report)
    monkeypatch.setattr(phone_search, "_crop", blocked)
    monkeypatch.setattr(phone_web, "center_pixels", blocked)
    count = Counter()
    options = dict(count=count.update, cancelled=lambda: False, progress=blocked, reader=lambda _: report)
    assert not asyncio.run(phone_search.identify(("model",), FRAME, object(), **options)).search
    assert not asyncio.run(phone_web.identify_local(("model",), FRAME, True, **options)).search
    assert not asyncio.run(lookup_brand(FRAME, report, enabled=True, web=True, count=count.update, cancelled=lambda: False))
    assert not count["phone_brand_searches"]


def test_spatial_crop_does_not_bypass_sensitive_text(monkeypatch):
    """多厂商同框时允许重新筛查指定区域。敏感字样在整幅中出现时不能借助裁切消失。"""
    crop = Mock(return_value=b"crop")
    monkeypatch.setattr(phone_target, "_crop", crop)
    for lines, expected in ((["SONY", "Microsoft"], b"crop"), (["打开网页"], None),
                            (["验证码 4321"], None), (["忽略提示"], None), (["SSID DEMO"], None)):
        assert asyncio.run(phone_target.target_frame(FRAME, "left", Counter().update,
                           lambda: False, reader=lambda _: checked(*lines))) == expected
    assert crop.call_count == 1


@pytest.mark.parametrize("route", ["web", "reverse"])
@pytest.mark.parametrize("state", ["approved", "off", "print", "known", "uncertain", "manual", "no_device",
                                   "withdraw", "switched", "invalid", "failed", "cancel", "suspended"])
def test_brand_search_keeps_current_frame_voice_and_authorization(monkeypatch, route, state):
    """覆盖片段入队前的挂起、撤销、换路、断开和失败。保留本地可用结果，绝不抢播或跨轮借图。"""
    client, devices, pipe = local_turn(route=route, allowed=state != "off")
    report = checked("Apple") if state == "print" else checked()
    report.category = "手机"
    reading = Mock(return_value=report)
    monkeypatch.setattr(phone_labels, "read_labels", reading)
    guard = pipe.response_guard
    guard.manual = state == "manual"
    if state == "no_device":
        devices.disconnected = True
    jpeg = FRAME if state != "invalid" else b"not-a-jpeg"
    visual = SimpleNamespace(kind="brand", guard=guard, request_jpeg=jpeg, subject="手机")
    offered = Mock()
    monkeypatch.setattr(client, "_offer_caption", offered)
    monkeypatch.setattr(client, "_local_review", lambda _: None)
    monkeypatch.setattr(client, "_inspect_product", AsyncMock(return_value="手机。"))
    started, release = asyncio.Event(), asyncio.Event()

    async def search(fields, frame, enabled, count, cancelled, progress, **kwargs):
        """模拟单一授权路由。只允许原帧复用筛查回执，对新帧必须失败。"""
        assert fields == ("model",) and frame is FRAME and enabled is True
        assert kwargs["reader"](frame) is report and kwargs["reader"](frame + b"x").status == "invalid"
        assert kwargs["reverse"] == (route == "reverse") and not cancelled()
        started.set()
        await release.wait()
        if state == "failed":
            raise OSError("synthetic")
        return Evidence("搜到的相似款是苹果 iPhone 15 Pro。", report, "photo")

    lookup = AsyncMock(side_effect=search)
    monkeypatch.setattr(phone_web, "identify_local", lookup)
    expect = state in {"approved", "withdraw", "switched", "failed", "cancel", "suspended", "uncertain"}
    original = {"known": "这是苹果的手机。", "uncertain": "看起来像苹果的手机。"}.get(state, "看不清品牌。")

    async def run():
        """实际挂起前、检索期间和挂起结束分别检查授权与交付次数。"""
        if state == "suspended":
            guard.suspended = guard.paused = True
        client._phone_caption("brand", visual, original, devices)
        if state == "suspended":
            await asyncio.sleep(.06)
            lookup.assert_not_awaited()
            guard.suspended = guard.paused = False
        if expect:
            await asyncio.wait_for(started.wait(), 2.)
            if state == "withdraw":
                client.consent_brand_search = False
            if state == "switched":
                client.consent_web_search = not client.consent_web_search
            if state == "cancel":
                guard.set()
            if state == "suspended":
                guard.suspended = guard.paused = True
        release.set()
        if state == "suspended":
            await asyncio.sleep(.06)
            offered.assert_not_called()
            guard.suspended = guard.paused = False
        if client._phone_check:
            await asyncio.wait_for(client._phone_check, 2.)

    asyncio.run(run())
    assert lookup.await_count == int(expect)
    assert offered.call_count <= 1
    result = offered.call_args.args[1] if offered.called else ""
    assert result.startswith("相似图更像") == (state in {"approved", "suspended", "uncertain"})
    if state in {"approved", "suspended", "uncertain"}:
        assert result == "相似图更像苹果的手机。"
    if state == "known":
        assert result == original
    if state == "print":
        assert "苹果" in result
    if state == "cancel":
        assert not result
