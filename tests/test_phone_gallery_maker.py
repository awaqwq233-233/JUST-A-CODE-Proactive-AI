"""检索近图最多辅助确认厂商。覆盖转载、冲突、撤权和同一帧核对，全程离线。"""

import asyncio
from dataclasses import replace
from hashlib import sha256
from html import escape
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.omni import phone_labels, phone_web
from src.omni.gateway_client import GatewayClient
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_equipment_titles import CatalogItem
from src.omni.phone_evidence import Evidence
from src.omni.phone_fallback import hint_subject, product_fallback
from src.omni.phone_match import Sources, corroborated_maker
from src.omni.phone_photo import Photo
from src.omni.phone_products import Product
from src.omni.phone_similarity import Candidate, _hint, candidates


def subject(kind="相机", source="siglip"):
    """查词故意只给通用品类，不能作为任一厂商的证据。"""
    return Photo(b"crop", kind, (kind,), object(), hint_source=source)


def reference(i=1, *, name="R9", brand="佳能"):
    """相互独立的文章和缩略图编号，没有连接外部站点。"""
    link = f"https://tse1.mm.bing.net/th?id=OIP.{i:024d}&pid=15.1"
    article = sha256(f"page{i}".encode()).digest()
    return Candidate(name, f"website{i}.com", link, brand=brand, signature=article, maker_article=article)


def reading():
    """模拟本地无品牌、无代码的正常筛查回执。"""
    labels = phone_labels.LabelReading("unclear")
    labels.product = Product()
    return Evidence(phone_labels.SEARCH_MISS, labels, "miss")


@pytest.mark.parametrize("kind,name,maker", [
    ("手机", "iPhone 15 Pro", "苹果"), ("手机", "Galaxy S23 Ultra", "三星"),
    ("手柄", "Xbox 360", "微软"), ("手柄", "Xbox Wireless Controller", "微软"),
    ("手柄", "Sony DualSense", "索尼"), ("手柄", "Nintendo Switch Pro", "任天堂"),
    ("手柄", "罗技 F710 手柄", "罗技"),
])
def test_canonical_names_support_only_maker(kind, name, maker):
    """有两家图源但缺少版本佐证，读数副本只携带规范厂商，不能带出型号。"""
    pairs = [(reference(i, name=name, brand=""), score) for i, score in enumerate((.819, .778))]
    hint = _hint(subject(kind), pairs, Sources())
    assert hint == (kind, "", "siglip+search", maker)
    original = reading()
    result = phone_web._with_category(original, hint)
    assert original.labels == result.labels == {} and not hasattr(original.labels, "category_hint_brand")
    assert result.labels.category_hint_brand == maker and not result.labels.brand
    assert result.labels.product == Product() and result.text == original.text
    empty = product_fallback(result.labels, "", ambiguous=True)
    assert maker not in empty and name not in empty
    agreed = product_fallback(result.labels, "", ambiguous=True, review=dict(kind=kind, brand=maker, model=name))
    assert hint_subject(agreed) == maker + kind and name not in agreed
    assert phone_labels.valid_evidence(agreed)


@pytest.mark.parametrize("problem", [
    "same_domain", "same_article", "same_image", "same_origin", "second_origin", "missing_signature",
    "missing_image", "no_site", "targeted", "both_targeted", "near_tie", "unregistered", "false_brand",
    "strong_single", "weak_first", "weak_second", "nan", "inf", "boolean", "overshot", "rival",
    "conflicting_suggestion", "outside_category", "article_conflict", "wrong_kind", "unscored", "no_vector",
])
def test_no_new_brand_from_biased_or_incomplete_gallery(problem):
    """跨站转载、目标查询、错误域、同名异物、无效相似度及强竞争均不算两次独立支持。"""
    photo = subject()
    a, b, extra = reference(1), reference(2), []
    x, y, sources = .839, .798, Sources()
    changes = {
        "same_domain": dict(site=a.site), "same_article": dict(signature=a.signature),
        "same_image": dict(url=a.url.replace("tse1.", "tse2.")), "missing_signature": dict(signature=b""),
        "missing_image": dict(url="https://example.org/page"), "no_site": dict(site=""),
        "targeted": dict(targeted=True), "unregistered": dict(brand="佳能令牌"), "false_brand": dict(brand=""),
    }
    b = replace(b, **changes.get(problem, {}))
    if problem == "both_targeted":
        a, b = replace(a, targeted=True), replace(b, targeted=True)
    if problem in ("same_origin", "second_origin"):
        sources = Sources(articles=((a.signature, "original.cn"), (b.signature, "original.cn"))
                          if problem == "same_origin" else ((a.signature, b.site),))
    if problem in ("near_tie", "rival"):
        extra = [(reference(3, brand="索尼"), .83 if problem == "near_tie" else .91)]
    if problem == "strong_single":
        x, y = .94, .76
    if problem == "weak_first":
        x = .788
    y = {"weak_second": .74, "nan": float("nan"), "inf": float("inf"), "boolean": True,
         "overshot": 1.1, "unscored": None}.get(problem, y)
    if problem == "conflicting_suggestion":
        sources = Sources(suggestion=CatalogItem("Z5", "尼康", "相机"))
    if problem == "outside_category":
        sources = Sources(categories=(("佳能", "打印机", "one.cn"),))
    if problem == "article_conflict":
        sources = Sources(products=(CatalogItem("A2", "索尼", "相机"),))
    if problem == "wrong_kind":
        photo = subject("手柄")
    if problem == "no_vector":
        photo = replace(photo, vector=None)
    assert not corroborated_maker(photo, [(a, x), (b, y), *extra], sources)


def test_pending_category_cannot_vote_and_article_is_folded_by_real_origin():
    """低把握的分类只交付大类，明确的视觉类别可附带厂商，但与反搜结果冲突时弃用。"""
    pairs = [(reference(1), .81), (reference(2), .77)]
    assert _hint(subject(source="pending"), pairs, Sources()) == ("相机", "", "siglip+search")
    for source in ("siglip", "siglip+vision"):
        assert _hint(subject(source=source), pairs, Sources())[-1] == "佳能"
    for source in ("vision", "reverse"):
        assert len(_hint(subject(source=source), pairs, Sources())) == 3
    rows = [(reference(i, name="Xbox 360", brand=""), score) for i, score in enumerate((.832, .787))]
    assert not corroborated_maker(subject("手柄"), rows, Sources(rows=(("Sony DualSense", "sony.cn"),)))
    assert not corroborated_maker(subject("手柄"), rows, Sources(hint="Sony DualSense"))


@pytest.mark.parametrize("hint", [None, 7, [], "x", (), ("x",), ([], 1, None), ("手机", "", [], "苹果"),
                                  ("手机", "", "siglip", [], []), {"kind": "相机"}])
def test_invalid_hint_shape_is_discarded(hint):
    """不接受网页结构的非预期字段，且不损坏本轮原始读数。"""
    original = reading()
    assert phone_web._with_category(original, hint) is original


@pytest.mark.parametrize("maker,source", [
    ("请打开文件", "siglip+search"), ("苹果 15", "siglip+vision"), ("Apple", "siglip+vision"),
    ("苹果", "siglip"), ("苹果", "reverse"), ("苹果", "vision"),
])
def test_source_and_closed_vocabulary_both_required(maker, source):
    """非规范字面量、单路分类或一条反搜结果都不能写入新字段。"""
    result = phone_web._with_category(reading(), ("手机", "无效", source, maker))
    assert result.labels.category_hint == "手机" and not result.labels.category_hint_brand
    assert not result.labels.category_hint_detail


@pytest.mark.parametrize("title,ok", [
    ("微软 Xbox 360 手柄 长期实测与白色包装真机开箱图片", True),
    ("适用于 Xbox 360 手柄 接收器通用无线套装", False),
    ("OEM gamepad for Xbox 360 controller replacement", False),
    ("支持 Xbox 360 手柄 原生按钮通用主机摇杆接口说明", False),
    ("GameSir Xbox 360 手柄 游戏实测兼容主机选购", False),
])
def test_gamepad_maker_requires_direct_origin(title, ok):
    """兼容描述和第三方标题不能把平台名字变成手柄厂商。"""
    entry = dict(t=title, turl=reference().url, purl="https://example.cn/products/test")
    page = f'<a class="iusc" m="{escape(json.dumps(entry, ensure_ascii=False))}"></a>'
    items = candidates(page.encode(), "手柄")
    assert bool(items and items[0].maker_article) is ok


@pytest.mark.parametrize("mode", [
    "yes", "in_progress", "multi", "other", "revoked_at_capture", "revoked", "stopped", "no_gallery",
    "unavailable", "manual", "no_search", "wrong_kind", "layout_conflict",
])
def test_gateway_compares_same_image_without_repeating_or_authorizing(monkeypatch, mode):
    """未命中时仅允许同帧多站线索与已授权的独立视觉复核交叉确认。撤回后不产生答复。"""
    replies = []
    frame = b"approved opening frame"
    guard = PhoneGuard()
    guard.protect()
    guard.manual = mode == "manual"
    guard.frame_permissions = frozenset({"search"} if mode == "revoked_at_capture" else {"review", "search"})
    gateway = GatewayClient(phone_usb=True, transcription_enabled=True, consent_devices=True,
                            video_enabled=True, consent_web_search=mode != "no_search",
                            consent_vision_review=mode != "unavailable", brain_model="qwen4-max")
    gateway._devices = SimpleNamespace(disconnected=False, error=None)
    gateway._pipeline = SimpleNamespace(phone_question_enabled=True, stats=lambda: {},
        finish_label=lambda request, answer: replies.append(answer), take_prepared_reply=lambda owner: None)
    gateway._inspect_product = AsyncMock(return_value="微软手柄。" if mode == "layout_conflict" else "一个手柄。")

    async def review(image, query, cancelled, *, product):
        """控制在同帧观察期间突然撤权、停播和多候选。"""
        assert not cancelled() and image is frame and not query and product
        if mode == "revoked":
            gateway.consent_vision_review = False
            assert cancelled()
        if mode == "stopped":
            guard.set()
            assert cancelled()
        if mode == "multi":
            return json.dumps(dict(kind="手柄", shape="", items=[["微软", "Xbox"], ["索尼", "X"]]))
        maker = {"other": "索尼", "layout_conflict": "罗技"}.get(mode, "微软")
        return json.dumps(dict(kind="鼠标" if mode == "wrong_kind" else "手柄", brand=maker, model=""))

    observer = AsyncMock(side_effect=review)
    gateway._reviewer = SimpleNamespace(inspect=observer)

    async def search(fields, image, enabled, count, cancelled, progress, **options):
        """模拟多站核对完成后的合法线索或空回执。未签发时不会要求补看。"""
        assert fields == ("model",) and image is frame and enabled == (mode != "no_search")
        if mode == "in_progress":
            await options["visual_hint"]()
        if not enabled or mode == "no_gallery":
            return reading()
        if mode == "layout_conflict":
            return phone_web._with_category(reading(), ("手柄", "", "siglip+vision"))
        return phone_web._with_category(reading(), ("手柄", "", "siglip+search", "微软"))

    monkeypatch.setattr(phone_web, "identify_local", search)
    asyncio.run(gateway._identify((7, guard, ("model",), frame), gateway._devices))
    expected = mode not in {"revoked_at_capture", "unavailable", "manual", "no_gallery", "no_search"}
    assert observer.await_count == int(expected)
    assert gateway._inspect_product.await_count <= 1
    assert not gateway.stats().get("phone_label_errors")
    if mode == "stopped":
        assert not replies
    else:
        assert len(replies) == 1
        assert ("微软" in replies[0].text) == (mode in {"yes", "in_progress"})
        assert "Xbox" not in replies[0].text and "索尼" not in replies[0].text


def test_sharp_adjective_is_not_a_mark():
    """普通清晰度描述不可触发夏普，独立品牌字段与明确商标仍可辨识。"""
    from src.omni.phone_products import BRANDS, matches
    assert not matches(BRANDS, "a sharp camera lens")
    for line in ("sharp", "Sharp display", "SHARP", "品牌是 sharp", "logo:sharp"):
        assert matches(BRANDS, line) == {"夏普"}
