"""图像提示、独立商品页和反搜证据必须同帧且不能互相代替。"""

import asyncio
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from src.omni import bailian_prompt, phone_identity, phone_labels, phone_similarity, phone_web
from src.omni.phone_catalog import catalog_item
from src.omni.phone_equipment_titles import CatalogItem, visual_seed
from src.omni.phone_evidence import Evidence
from src.omni.phone_match import Sources, confirmed_query, reconcile, verify_sources
from src.omni.phone_photo import Photo, allowed_query
from src.omni.phone_products import Product, product_code
from test_phone_equipment import Gallery, card, row, search


_MAKER = "博世"
_KIND = "电钻"
_NAME = "ABC392-BL"
_ITEM = CatalogItem(_NAME, _MAKER, _KIND)
_QUERY = f"{_MAKER} {_NAME} {_KIND}"
_WORDS = ("电钻",)
_HEAD = "博世电钻"
_ARTICLE = "博世电钻 ABC 392-BL 单机版外观细节和使用体验"
_BROAD = "博世电钻机身外观和侧面结构详细开箱体验"


def _frame():
    """保留已授权的本机特征比较，避免测试误走平台向量回退。"""
    return Photo(b"masked", _KIND, _WORDS, object())


def _views(*values, targeted=True):
    """每个值对应不同站点、不同缩略图和不同文章。"""
    rows = []
    for i, score in enumerate(values):
        image = card(_NAME, f"shop{i}.cn", i + 1, _MAKER, title=f"独立来源{i}记录的电钻的外观与整体表现")
        assert image.signature
        rows.append((replace(image, targeted=targeted), score))
    return rows


@pytest.mark.parametrize("suffix", ["LI", "BL", "XR", "BR", "LP"])
@pytest.mark.parametrize("space", ["", " ", "-"])
def test_public_suffix_must_be_reconstructed_from_a_complete_source(space, suffix):
    """合并型号内的分隔，仅在两路一致时保留整个版本号，印字和普通查询仍然拒绝。"""
    item = replace(_ITEM, name=f"ABC392-{suffix}")
    text = f"博世电钻 ABC{space}392-{suffix} 机身的正反面设计介绍"
    sources = verify_sources(_HEAD, [row(text)], _KIND)
    hint = visual_seed(dict(brand="Bosch", kind=_KIND, model=item.name), _KIND)
    assert hint == item and not item.lookup()
    query = confirmed_query(hint, _WORDS, [], sources)
    assert query == f"博世 {item.name} 电钻"
    assert catalog_item(query, _KIND) == hint
    assert not allowed_query(query) and not product_code(item.name)
    assert not confirmed_query(None, _WORDS, [], sources)
    assert not confirmed_query(hint, _WORDS, [], Sources(suggestion=item))


@pytest.mark.parametrize("prefix", [
    "SN", "ID", "SSN", "CVV", "CVC", "API", "AUTH", "PWD", "HASH", "SIM", "IMEI", "IPV", "TOTP",
    "BANK", "CARD", "USER", "ADDR", "PIN", "MAC", "OTP", "VIN", "KEY", "CMD", "PASS", "UUID", "USB",
])
def test_private_identifiers_stay_out_of_all_query_forms(prefix):
    """即便图像提示、标题和摘要重复同一私号，也不能充当商品或触发后续检索。"""
    for suffix in ("", "-LI"):
        name = prefix + "392" + suffix
        text = f"博世电钻 {name} 外观设计和使用感受详细介绍"
        assert not product_code(name) and not replace(_ITEM, name=name).signed_lookup()
        assert not catalog_item(text, _KIND).name
        assert not confirmed_query(replace(_ITEM, name=name), _WORDS, [],
                                   verify_sources(text, [row(text)], _KIND))


@pytest.mark.parametrize("name", [
    "ABC392", "ABC392-LP", "ABC392-PRO", "ABC392-BL-2", "ABC392-BL ", "ABC392-BL\n",
    "abc392-BL", "ABC392-BL配件", "ABC392-BL AB457", "ABC392-BL/XY22", "ABC392-BL.2",
])
def test_suffix_variants_or_user_strings_are_not_public_authority(name):
    """单个版本不授权基础版、其他后缀、拼接词或其他输入形式。"""
    sources = verify_sources(_HEAD, [row(_ARTICLE)], _KIND)
    assert not confirmed_query(replace(_ITEM, name=name), _WORDS, [], sources)


def test_article_ownership_is_not_a_domain_join():
    """同站短标题认出型号，另一条长标题给出指纹，不能拼成可信商品。"""
    mixed = verify_sources(_HEAD, [row(_QUERY), row(_BROAD)], _KIND)
    assert mixed.products and mixed.articles and mixed.categories and not mixed.signed_products
    assert not confirmed_query(_ITEM, _WORDS, [], mixed)
    real = verify_sources(_HEAD, [row(_ARTICLE)], _KIND)
    assert real.signed_products[0][0] == _ITEM
    assert confirmed_query(_ITEM, _WORDS, [], real) == _QUERY
    assert _ARTICLE not in repr(real)


def test_refinement_protects_baseline_and_conflicting_claims():
    """同码跨厂商冲突、摘要推另一代和唯一无厂牌对照图库都阻止替换。"""
    first, _ = _views(.86)[0]
    info = verify_sources(_HEAD, [row(_BROAD)], _KIND)
    assert confirmed_query(_ITEM, _WORDS, [[first]], info) == _QUERY
    assert not confirmed_query(_ITEM, _WORDS, [[first, replace(first, brand="牧田")]], info)
    assert not confirmed_query(_ITEM, _WORDS, [[first]], replace(info, hint="ABC391-BL"))
    assert not confirmed_query(_ITEM, _WORDS, [[first]], replace(info, categories=(("牧田", _KIND, "one.cn"),)))
    for bad in (replace(first, url="http://example.org/"), replace(first, signature=b""), replace(first, site="")):
        assert not confirmed_query(_ITEM, _WORDS, [[bad]], info)
    assert not confirmed_query(_ITEM, ("博世电钻 实拍", "牧田电钻 实拍", _KIND), [[first], []], info)


def test_signed_public_refinement_precedes_brand_and_stays_bounded(monkeypatch):
    """已有的反搜品牌词不能遮住有首屏支持的完整型号。保留现成控制组。"""
    gallery = Gallery([(_ARTICLE, "first.cn")])
    hint = AsyncMock(return_value=dict(kind=_KIND, brand=_MAKER, model=_NAME))
    value, _ = search(monkeypatch, _frame(), (_HEAD, [row(_BROAD)], "ok"), gallery, visual_hint=hint)
    assert not value.startswith(_NAME)
    assert gallery.queries == [*_WORDS, _QUERY]
    hint.assert_awaited_once_with()


def test_same_frame_category_correction_keeps_just_the_authorized_observation(monkeypatch):
    """视觉首选品类与反搜不符时，只有明确备选和同一帧共识才允许使用这次观察。"""
    photo = replace(_frame(), kind="相机", queries=("数码相机",), alternate_kind=_KIND)
    for explicit, expected in (("", [_KIND, _QUERY]), ("相机", ["数码相机"])):
        gallery = Gallery([(_ARTICLE, "first.cn")])
        hint = AsyncMock(return_value=dict(kind=_KIND, brand=_MAKER, model=_NAME))
        search(monkeypatch, photo, (_HEAD, [row(_BROAD)], "ok"), gallery, visual_hint=hint, hint=explicit)
        assert gallery.queries == expected
        hint.assert_awaited_once_with()


def test_alternate_requires_explicit_kind_and_active_callback():
    """备选品类不能由缺失品类、撤权或不同物品给出。"""
    async def run():
        """回调结果仅在本轮有效，调用次数保持为一。"""
        for data in (dict(brand=_MAKER), dict(brand=_MAKER, kind="键盘")):
            seed = await phone_similarity._local_seed(AsyncMock(return_value=data), "相机", lambda: False, alternate=_KIND)
            assert seed is None or seed.kind != _KIND
        stop = iter([False, True])
        assert not await phone_similarity._local_seed(AsyncMock(return_value=dict(kind=_KIND, brand=_MAKER)),
                                                     "相机", lambda: next(stop), alternate=_KIND)

    asyncio.run(run())


@pytest.mark.parametrize("path", ["direct", "reference"])
def test_reference_name_is_spoken_as_an_example_without_upgrading_identity(path):
    """反搜同款和三站原图均可提供参考。不能用作下次查询的商品身份、工具事实或待执行指令。"""
    if path == "direct":
        sources = verify_sources(_HEAD, [row(_ARTICLE)], _KIND)
        pairs = _views(.93, .78)
    else:
        sources = verify_sources(_HEAD, [row(_BROAD)], _KIND)
        pairs = _views(.81, .82, .83)
        pairs[1] = replace(pairs[1][0], targeted=False), pairs[1][1]
    value, status = reconcile(_frame(), "", "miss", pairs, sources)
    assert (value, status) == (f"{_HEAD}，型号{_NAME}", "appearance")
    reading = Evidence(phone_labels.CUE, phone_labels.LabelReading("matched", {}))
    reply = phone_web._answer(reading, ("model",), Product(), value, status)
    assert reply.search == "appearance" and reply.text.endswith("仅凭外形还不能确认。")
    assert phone_labels.valid_evidence(reply.text) and bailian_prompt.permitted(reply.text)
    assert not phone_identity.verified_name(reply.text)
    assert not bailian_prompt.permitted(reply.text + "顺便购买。")


@pytest.mark.parametrize("case", [
    "low", "repost", "brand", "no_hint", "different_hint", "reverse_conflict", "web_only", "fallback",
    "third_same_site", "all_steered", "low_third", "blank_article", "different_code", "unseen", "foreign",
    "foreign_twice", "no_surface", "unspecified", "not_registered",
])
def test_biased_or_incomplete_search_cannot_relabel_a_maker_as_a_specific_example(case):
    """补查页的重复命中、无关品牌、带错版本的强邻居和旧型号冲突都不能生成新提示。"""
    photo = _frame()
    sources = verify_sources(_HEAD, [row(_BROAD)], _KIND)
    a, b, c = (image for image, _ in _views(.81, .82, .83))
    b = replace(b, targeted=False)
    pairs = [(a, .81), (b, .82), (c, .83)]
    if case == "low":
        pairs = [(a, .78), (b, .75)]
    elif case == "repost":
        pairs = [(a, .93), (replace(b, site=a.site), .81)]
        sources = verify_sources(_HEAD, [row(_ARTICLE)], _KIND)
    elif case == "brand":
        sources = verify_sources("牧田电钻", [row(_BROAD)], _KIND)
    elif case == "no_hint":
        sources = replace(sources, suggestion=CatalogItem())
    elif case == "different_hint":
        sources = replace(sources, hint="ABC391-LI")
    elif case == "reverse_conflict":
        sources = replace(sources, rows=(("DEF289", "one.cn"), ("DEF289", "two.cn")))
    elif case == "web_only":
        pairs = [(replace(r, targeted=False), s) for r, s in pairs]
    elif case == "fallback":
        photo = replace(photo, vector=None)
    elif case == "third_same_site":
        pairs[2] = replace(c, site=b.site), .83
    elif case == "all_steered":
        pairs[1] = replace(b, targeted=True), .82
    elif case == "low_third":
        pairs[2] = c, .79
    elif case == "blank_article":
        pairs[1] = replace(b, signature=b""), .82
    elif case == "different_code":
        pairs.append((card("ABC392-LI", "peer.cn", 12, _MAKER), .809))
    elif case == "unseen":
        pairs[1] = replace(b, url="https://example.org/reference"), .83
    elif case == "foreign":
        pairs.append((card("", "other.cn", 5, "牧田"), .81))
    elif case == "foreign_twice":
        pairs.extend([(card("", "other.cn", 5, "牧田"), .78), (card("", "another.cn", 6, "牧田"), .79)])
    elif case == "no_surface":
        sources = replace(sources, categories=())
    elif case == "unspecified":
        pairs[0] = replace(a, model=""), .85
    elif case == "not_registered":
        pairs = [(replace(item, model="ABC392-BL X"), score) for item, score in pairs]
    assert reconcile(photo, "", "miss", pairs, sources)[1] != "appearance"


def test_cancel_while_waiting_for_the_other_source_does_not_issue_a_third_page():
    """反搜和本机识图等待中被中断时，不发起可选补页、不取缩略图。"""
    async def run():
        """用两路 Future 保留生产取图的真正先后顺序。"""
        flag = asyncio.Event()
        requests = Gallery([(_ARTICLE, "shop.cn")])
        answer = asyncio.Future()
        task = asyncio.create_task(phone_similarity._download(
            _frame(), requests, lambda **_: None, flag.is_set, reverse_task=answer))
        async with asyncio.timeout(2):
            while not requests.queries:
                await asyncio.sleep(0)
        flag.set()
        answer.set_result(verify_sources(_HEAD, [row(_BROAD)], _KIND))
        assert await task == ("", "cancelled", ())
        assert requests.queries == [_KIND] and not requests.images

    asyncio.run(run())
