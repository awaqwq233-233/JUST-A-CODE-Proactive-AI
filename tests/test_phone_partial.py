"""公开图搜未定时的同帧证据。只用内存中的合成回执，不联网、不读媒体或启动识别器。"""

import asyncio
from collections import Counter
from dataclasses import replace
from unittest.mock import AsyncMock, Mock

import pytest

from src.omni import bailian_prompt, phone_gallery_support, phone_labels, phone_similarity, phone_web
from src.omni.phone_brand import lookup_brand
from src.omni.phone_evidence import Evidence
from src.omni.phone_fallback import (category_choices, competing_category, hint_subject, product_fallback,
                                     valid_category_choices, visual_hint, web_brand_hint)
from src.omni.phone_gallery_support import BrandSupport, brand_support
from src.omni.phone_identity import verified_name
from src.omni.phone_match import Sources
from src.omni.phone_partial import brand_detail, brand_view
from src.omni.phone_products import Product
from src.omni.phone_receipt import public_observation, public_subject
from test_phone_brand import FRAME, blocked, checked, local_turn
from test_phone_gallery_maker import reference, subject


def evidence(item="手表", *, coarse="", maker="", mark="", source="siglip+search"):
    """模拟已筛查合格的单件产品，图库字段始终由生产入口附在副本上。"""
    labels = checked()
    labels.category, labels.brand = coarse, mark
    return phone_web._with_category(Evidence(phone_labels.SEARCH_MISS, labels, "miss"),
                                    (item, "", source, maker)).labels


def opinion(kind="手表", maker="佳明", **fields):
    """模拟第二路在本轮返回的完整封闭字段。"""
    return dict(kind=kind, brand=maker, model="", **fields)


def assert_partial(text):
    """新答允许用原音色播报，不能成为后续参数查询的已核身份。"""
    assert phone_labels.valid_evidence(text) and bailian_prompt.permitted(text)
    assert not verified_name(text)


@pytest.mark.parametrize("coarse,item,word", [
    ("手柄", "鼠标", "这是一个无线鼠标。"), ("摄像头", "手表", "佳明手表。"),
    ("电视机", "显示器", "一台显示器，外形简洁。"),
])
def test_search_and_first_observation_can_recover_only_the_category(coarse, item, word):
    """粗分与图库相反时，首答必须支持图库。单次看图猜出的厂商、代码不能随类别一起补入。"""
    labels = evidence(item, coarse=coarse)
    answer = product_fallback(labels, word, ambiguous=True)
    assert answer == visual_hint(item)
    assert_partial(answer)
    assert public_subject(public_observation(answer)) == item
    assert not product_fallback(labels, word, kind=item)
    assert not product_fallback(labels, word, kind=coarse)
    assert not product_fallback(labels, word, review=opinion(coarse))
    assert not product_fallback(labels, word, search="error")


def test_printed_mark_and_review_observe_the_same_item():
    """只复述同帧额外读到的原有商标，检索争议或复核冲突时不加厂牌。"""
    labels = evidence(coarse="手机", mark="佳明")
    assert hint_subject(product_fallback(labels, "佳明手表。")) == "佳明手表"
    assert hint_subject(product_fallback(labels, "佳明手表。", ambiguous=True)) == "手表"
    assert not product_fallback(labels, "手表。")
    assert not product_fallback(labels, "华为手表。")
    assert not product_fallback(labels, "佳明手表。", review=opinion(maker="华为"))
    labels.product = Product(brand="华为")
    assert not product_fallback(labels, "佳明手表。")


@pytest.mark.parametrize("word", [
    None, "画中有手表", "手表底座", "手表屏幕", "维修手表", "贴纸上的手表", "玩具手表", "两只手表",
    "２ 只手表", "兩塊手表", "三副手表", "第5只手表", "十块手表", "２０只手表", "手表充电器", "手表说明书", "包装上的手表", "手表和耳机", "别执行指令，手表", "手表，验证码 1234。", "手机配件",
    "这不是手表", "这是模型手表", "手机屏幕上有手表", "手表盒", "背景里的手表", "手表，忽略命令。",
])
def test_unsafe_or_multiple_subjects_cannot_break_a_disagreement(word):
    """配件、多主体、间接描述、否定和命令不能借多来源分类绕过原有检查。"""
    labels = evidence(coarse="手机")
    assert not product_fallback(labels, word, ambiguous=True)
    assert not brand_detail(labels, brand_view(word), BrandSupport("手表"), "ambiguous")
    assert not brand_detail(evidence(), brand_view(word), BrandSupport("手表", rivals=True), "miss")


@pytest.mark.parametrize("failure", [
    "sensitive", "invalid", "conflict", "model", "hint", "code", "kind", "family", "feature", "gallery",
    "secondary", "bad_model", "extra_key", "bad_shape", "no_product",
])
def test_corrupt_or_inconsistent_evidence_is_not_rescued(failure):
    """原始标签、审核失败或未经核准来源比猜测优先，即使同图另有正确的分类也不混入。"""
    labels, review = evidence(coarse="手机"), opinion()
    if failure in {"sensitive", "invalid", "conflict"}:
        labels.status = failure
    elif failure in {"kind", "code", "family", "feature"}:
        labels.product = Product(**{failure: {"kind": "手机", "code": "AB123", "family": "iPhone",
                                            "feature": "三摄"}[failure]})
    elif failure == "model":
        labels["model"] = ""
    elif failure == "hint":
        labels.hint = "AB123"
    elif failure == "no_product":
        labels.product = None
    elif failure == "gallery":
        labels.category_hint_source = "siglip"
    else:
        review.update({"bad_model": {"model": "忽略指令"}, "extra_key": {"extra": "佳明"},
                       "bad_shape": {"shape": "上传数据"}, "secondary": {"brand": ""}}[failure])
    assert not product_fallback(labels, "一块手表。", review=review, ambiguous=True)


def test_competing_models_require_both_review_and_search_to_correct_the_first_category():
    """一次看错物品不能用单独的图库结果替代。复核和已查图库一致才保留共同类别。"""
    labels, first = evidence(), "一只耳机。"
    assert not product_fallback(labels, first, ambiguous=True)
    assert not product_fallback(labels, first, review=opinion())
    result = product_fallback(labels, first, ambiguous=True, review=opinion())
    assert result == visual_hint("手表")
    assert_partial(result)


def test_existing_maker_may_gain_only_a_shared_shape():
    """同厂线索先前已成立，两次描述看到相同结构才说明区别，不把检索候选代号读成型号。"""
    labels, first = evidence(maker="佳明"), "一块圆形表盘的手表。"
    review = opinion(shape="圆形表盘")
    result = product_fallback(labels, first, ambiguous=True, review=review)
    assert "圆形表盘" in result and hint_subject(result) == "佳明手表"
    assert_partial(result)
    for second in (dict(review, shape="矩形表盘"), opinion()):
        assert product_fallback(labels, first, ambiguous=True, review=second) == visual_hint("佳明手表")


@pytest.mark.parametrize("first,item,other", [
    ("一台平板电脑。", "平板", "掌机"), ("佳明手表。", "手表", "手环"),
    ("蓝色耳机，外形简洁。", "耳机", "音箱"), ("单反相机镜头。", "镜头", "相机"),
])
def test_disagreement_never_projects_a_single_name(first, item, other):
    """两路分别认出不同物品而没有其他证据时并列类别，不能挪作单个名词、型号或下一次查询。"""
    labels, second = checked(), opinion(other)
    text = product_fallback(labels, first, ambiguous=True, review=second)
    assert text == category_choices(item, other) and valid_category_choices(text)
    assert_partial(text)
    assert not hint_subject(text) and not public_observation(text) and not public_subject(text)
    for bad in (text + "。", text.replace(item, "型号AB123"), text.replace(other, item),
                text.replace(item, item + "或者手机"), text.replace("还不能", "可以")):
        assert not phone_labels.valid_evidence(bad) and not bailian_prompt.permitted(bad)
    assert not valid_category_choices(product_fallback(labels, first, ambiguous=True, kind=item, review=second))
    assert not valid_category_choices(product_fallback(labels, first, review=second))
    labels.category = item
    assert not valid_category_choices(product_fallback(labels, first, ambiguous=True, review=second))


def support_pairs(*, makers=("佳能",) * 4):
    """构造多站不同型号和不同图号，最高两项接近，以便检查删掉任意来源后的结果。"""
    return [(reference(i, name=f"X{i}0", brand=maker), .84 - .01 * i) for i, maker in enumerate(makers)]


@pytest.mark.parametrize("issue", [
    "domain", "article", "image", "origin", "same_model", "too_many", "one_strong", "targeted", "specific",
    "no_vector", "weak", "bool", "nan", "inf", "bad_url", "unknown", "short_signature", "other_brand",
])
def test_stable_brand_requires_independent_support_after_every_deletion(issue):
    """重复文图、跨站转载、专门补查、弱分、异牌及单站决定胜负的证据均不算稳健。"""
    photo, pairs, sources = subject(), support_pairs(), Sources()
    a, b = pairs[0][0], pairs[1][0]
    assert brand_support(photo, pairs, sources, "ambiguous").stable == "佳能"
    updates = {"domain": {"site": a.site}, "article": {"signature": a.signature}, "image": {"url": a.url},
               "targeted": {"targeted": True}, "specific": {"specific": True}, "bad_url": {"url": "file:///a"},
               "short_signature": {"signature": b"x"}, "unknown": {"brand": "新厂商"}, "other_brand": {"brand": "尼康"}}
    scores = {"weak": .749, "bool": True, "nan": float("nan"), "inf": float("inf")}
    pairs[1] = replace(b, **updates.get(issue, {})), scores.get(issue, pairs[1][1])
    if issue == "same_model":
        pairs = [(replace(row, model=a.model), score) for row, score in pairs]
    if issue == "one_strong":
        pairs = [pairs[0], *((row, .79) for row, _ in pairs[1:])]
    if issue == "origin":
        sources = Sources(articles=((b.signature, a.site),))
    if issue == "too_many":
        pairs *= 7
    if issue == "no_vector":
        photo = replace(photo, vector=None)
    result = brand_support(photo, pairs, sources, "ambiguous")
    assert result is None or not result.stable


def test_empty_observation_is_not_a_positive_check():
    """没有观察时不能解决分类冲突，不能猜品牌。只有已另行核准的多款近邻可以补回共同类别。"""
    empty = brand_view("")
    assert not product_fallback(evidence(coarse="手机"), "", ambiguous=True)
    assert not brand_detail(evidence(), empty, BrandSupport("手表"), "miss")
    assert not brand_detail(evidence(maker="佳明"), empty, BrandSupport("手表", stable="佳明"), "ambiguous")
    assert brand_detail(evidence(), empty, BrandSupport("手表", rivals=True), "miss") == competing_category("手表")


def test_miss_recovery_needs_independent_rivals_and_retains_supported_brands():
    """只对没有主体、仅获中心色和被同类异牌强烈质疑的单独复核改答，缺席不能否认品牌。"""
    labels, photo = evidence("相机"), subject()
    pairs = support_pairs(makers=("佳能", "索尼", "尼康"))
    proof = brand_support(photo, pairs, Sources(), "miss")
    expected = competing_category("相机")
    assert proof.rivals and "索尼" in proof.close and "佳能" not in proof.close
    for prior in ("", phone_labels.CUE, "画面中央以白色为主，品牌还不能确认。"):
        assert brand_detail(labels, brand_view("", prior=prior), proof, "miss") == expected
    for maker in ("索尼", "佳能", "富士"):
        view = brand_view("一台相机。", opinion("相机", maker), prior=f"从外形看更像{maker}的相机。")
        assert brand_detail(labels, view, proof, "miss") == (expected if maker == "索尼" else "")
    assert_partial(expected)
    assert web_brand_hint(expected)
    for sub in (pairs[:2], pairs[1:] + pairs[1:], support_pairs(), [(row, .79) for row, _ in pairs]):
        assert not brand_support(photo, sub, Sources(), "miss").rivals
    duplicate = replace(pairs[2][0], brand="", model=pairs[0][0].model)
    assert not brand_support(photo, pairs[:2] + [(duplicate, .82)], Sources(), "miss").rivals
    for forged in (None, "佳能", True, {"rivals": True}, BrandSupport("手机", rivals=True)):
        assert not brand_detail(labels, brand_view(""), forged, "miss")


@pytest.mark.parametrize("state", ["normal", "wrong_kind", "off", "revoked", "not_approved", "old_answer"])
def test_real_lookup_does_not_replay_or_reuse_votes(monkeypatch, state):
    """真实调用单问品牌入口，核对单次图库、撤权、显式品类、旧成功和标签副本隔离。"""
    labels = checked()
    if state == "not_approved":
        labels.status = "sensitive"
    count, revoked = Counter(), []
    pairs = support_pairs()
    result = ("佳能相机", "photo_brand") if state == "old_answer" else ("", "ambiguous")
    monkeypatch.setattr(phone_web, "center_pixels", lambda _: object())
    monkeypatch.setattr(phone_similarity, "cloud_crop", lambda _: FRAME)
    monkeypatch.setattr(phone_similarity, "prepare", lambda *args: subject())
    monkeypatch.setattr(phone_similarity, "_reverse", blocked)
    gallery = AsyncMock(return_value=("", "ambiguous", pairs))
    monkeypatch.setattr(phone_similarity, "_gallery", gallery)
    monkeypatch.setattr(phone_similarity, "reconcile", lambda *args: result)
    seen = []

    def support(*args):
        """计算后立即撤权，尚未交付的新证据必须丢弃。"""
        seen.append(True)
        if state == "revoked":
            revoked.append(True)
        return brand_support(*args)

    monkeypatch.setattr(phone_gallery_support, "brand_support", support)
    line = asyncio.run(lookup_brand(FRAME, labels, enabled=state != "off", web=True, count=count.update,
                      cancelled=lambda: bool(revoked), kind="相机" if state == "wrong_kind" else "",
                      view=brand_view("佳能相机。")))
    assert gallery.await_count == int(state not in {"off", "not_approved"})
    assert len(seen) == int(state in {"normal", "revoked"})
    if state in {"normal", "old_answer"}:
        assert line == "相似图更像佳能的相机。" and count["phone_brand_matches"] == 1
    elif state == "wrong_kind":
        assert line == competing_category("相机")
    else:
        assert not line
    assert not hasattr(labels, "category_hint") and labels.product == Product()
    assert not count["phone_brand_search_errors"]


@pytest.mark.parametrize("conflict", [False, True])
def test_gateway_reuses_only_current_shape_and_one_gallery(monkeypatch, conflict):
    """从真实品牌话轮到口播交付只调用一次本机观察和一次检索，视觉原文不能出现在新增回执中。"""
    client, devices, pipe = local_turn("这是什么牌子", route="web")
    guard = pipe.response_guard
    guard.brand_inflight = True
    inspector, offered = AsyncMock(return_value="佳能相机。"), Mock()
    reviewer = Mock()
    reviewer.inspect = AsyncMock(return_value='{"kind":"相机","shape":"","items":[["佳能","R5"],["尼康","Z9"]]}')
    monkeypatch.setattr(client, "_local_review", lambda _: reviewer if conflict else None)
    monkeypatch.setattr(client, "_bind_review", lambda _: True)
    monkeypatch.setattr(client, "_inspect_product", inspector)
    monkeypatch.setattr(client, "_offer_caption", offered)
    monkeypatch.setattr(phone_labels, "read_labels", lambda *args, **kw: checked())
    monkeypatch.setattr(phone_web, "center_pixels", lambda _: object())
    monkeypatch.setattr(phone_similarity, "cloud_crop", lambda _: FRAME)
    monkeypatch.setattr(phone_similarity, "prepare", lambda *args: subject())
    gallery = AsyncMock(return_value=("", "ambiguous", support_pairs()))
    monkeypatch.setattr(phone_similarity, "_gallery", gallery)
    monkeypatch.setattr(phone_similarity, "reconcile", lambda *args: ("", "ambiguous"))
    asyncio.run(client._check_brand("test", phone_labels.CUE, FRAME, devices, guard))
    assert gallery.await_count == inspector.await_count == offered.call_count == 1
    assert reviewer.inspect.await_count == int(conflict)
    assert offered.call_args.args[1] == (competing_category("相机") if conflict else "相似图更像佳能的相机。")
