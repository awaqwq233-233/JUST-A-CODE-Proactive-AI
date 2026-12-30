"""多代相似产品的独立来源回归。合成照片、假图床和虚构代号，不访问设备或真实网络。"""

import asyncio
from collections import Counter
from dataclasses import replace
from itertools import permutations

import pytest

from src.omni import phone_equipment_titles, phone_search, phone_similarity, phone_web
from src.omni.phone_brand import _shared_brand, _subject, lookup_brand
from src.omni.phone_catalog import series_message
from src.omni.phone_equipment_titles import CatalogItem, line_identity
from src.omni.phone_evidence import Evidence
from src.omni.phone_fallback import similar_brand, spoken_brand_hint, valid_brand_hint, web_brand_hint
from src.omni.phone_identity import verified_name
from src.omni.phone_labels import valid_evidence
from src.omni.phone_match import Sources, article_signature, reconcile
from src.omni.phone_photo import Photo
from src.omni.phone_similarity import choose
from test_phone_equipment import Gallery, card
from test_phone_photo import forbidden, no_words, plain_photo


def watch():
    """仅给首选检索词和竞争图库。图片结果独立地提供系列和型号。"""
    return Photo(b"", "手表", ("佳明手表", "华为手表"), vector=object())


def variants():
    """四个不同版本、三家独立网站，各自不足以锁定一代。"""
    return [(card(f"佳明 Forerunner {410 + i}", site, i, "佳明"), score)
            for i, (site, score) in enumerate(zip(
                ("one.cn", "two.cn", "three.cn", "one.cn"), (.787, .778, .771, .763)))]


def watch_result(photo, pairs, sources=Sources()):
    """将明显不同的另一款手表纳入正式缩略图判断，再合并反搜。"""
    pairs = [*pairs, (card("GT82", "other.cn", 20, "华为"), .65)]
    return reconcile(photo, *choose(pairs), pairs, sources)


@pytest.mark.parametrize("copies", [False, True])
def test_no_word_photo_reaches_spoken_line_without_an_extra_query(monkeypatch, copies):
    """无字单图经正式 HTML、图像去重和口播模板。不同域名不能把同一张图当四张。"""
    photo = watch()
    titles = [(item.model + " 智能手表", item.site) for item, _ in variants()]
    gallery = Gallery([*titles, ("华为 GT82 智能手表", "other.cn")], same_bytes=copies)
    monkeypatch.setattr(phone_similarity, "prepare", lambda *_: photo)
    monkeypatch.setattr(phone_similarity, "_reverse", forbidden)
    monkeypatch.setattr(phone_web, "lookup_product", forbidden)

    def scores(self, images, cancelled):
        """按图床编号提供同一组假分数，避免检索顺序影响结果。"""
        known = {item.url.encode(): score for item, score in variants()}
        known[card("", ident=4).url.encode()] = .65
        return [known[image] for image in images], None

    monkeypatch.setattr(Photo, "compare", scores)
    stats = Counter()
    answer = asyncio.run(phone_web.identify_local(
        ("model",), plain_photo(), True, stats.update, lambda: False, forbidden,
        reader=no_words, describe=forbidden, client=gallery))
    assert set(gallery.queries) == set(photo.queries) and len(gallery.queries) == 2
    assert len(gallery.images) == 5 and stats["phone_web_queries"] == 1
    if copies:
        assert answer.search == "ambiguous" and "佳明" not in answer.text
    else:
        assert answer.search == "photo_series" and answer.text == series_message("佳明 Forerunner")
        assert valid_evidence(answer.text) and not any(c.isdigit() for c in answer.text)


def test_all_orders_preserve_the_same_three_site_consensus():
    """图库轮转顺序不能决定当选的系列。"""
    for order in permutations(variants()):
        assert watch_result(watch(), order) == ("佳明 Forerunner", "photo_series")


@pytest.mark.parametrize("kind,line,versions,query,rival", [
    ("相机", "佳能 EOS", ("R16", "R17", "R18"), "佳能 EOS 相机", "尼康"),
    ("耳机", "Bose QuietComfort", ("66", "67", "68"), "Bose 头戴耳机", "索尼"),
    ("音箱", "JBL Charge", ("71", "72", "73"), "JBL 蓝牙音箱", "Bose"),
    ("相机", "GoPro HERO", ("21", "22", "23"), "GoPro Hero 运动相机", "大疆"),
    ("鼠标", "罗技 MX Master", ("7", "8", "9"), "罗技 MX Master 鼠标", "雷蛇"),
])
def test_only_independent_named_product_lines_can_extend_a_brand(kind, line, versions, query, rival):
    """多类新代号依照同一规则处理。没有竞品、进了跨线竞品时都保留原有保守结论。"""
    photo = Photo(b"", kind, (query, kind), vector=object())
    maker = line.split()[0]
    pairs = [(card(line + " " + version, f"site{i}.cn", i, maker), score)
             for i, (version, score) in enumerate(zip(versions, (.89, .844, .777)))]
    assert reconcile(photo, *choose(pairs), pairs, Sources()) == (maker + kind, "photo_brand")
    competing = card("", "rival.cn", 5, rival)
    pairs.append((competing, .66))
    assert reconcile(photo, *choose(pairs), pairs, Sources()) == (line, "photo_series")
    assert valid_evidence(series_message(line))
    pairs[-1] = competing, .755
    assert reconcile(photo, *choose(pairs), pairs, Sources()) == (line, "photo_series")
    pairs[-1] = competing, .825
    assert reconcile(photo, *choose(pairs), pairs, Sources())[1] != "photo_series"


@pytest.mark.parametrize("unseen", [None, float("nan"), float("inf"), -2, 1.2, "0.65"])
def test_competing_query_without_an_actual_competing_picture_is_not_evidence(unseen):
    """另一家的请求被拒、图片损坏或编码异常时，不算已比过竞品。"""
    pairs = variants()
    assert not reconcile(watch(), *choose(pairs), pairs, Sources())[0]
    pairs.append((card("GT82", "other.cn", 99, "华为"), unseen))
    assert not reconcile(watch(), *choose(pairs), pairs, Sources())[0]


def test_other_brand_on_the_same_image_cannot_count_as_a_competitor():
    """其他站点换了标题或图床分片，但没有实际对照图，不能据此提升到系列。"""
    pairs = variants()
    mirror = pairs[0][0].url.replace("tse1", "tse2")
    pairs.append((replace(card("GT82", "other.cn", 99, "华为"), url=mirror), .65))
    assert reconcile(watch(), *choose(pairs), pairs, Sources())[1] != "photo_series"


@pytest.mark.parametrize("queries", [
    (), ("佳明手表",), ("佳明手表", "佳明手表 实拍"), ("华为手表", "佳明手表"), ("手表", "佳明手表"),
])
def test_weak_neighbors_need_visual_agreement_and_a_competing_album(queries):
    """仅一个品牌的检索结果、没有视觉初筛或初筛指向对手时不能自证。"""
    assert watch_result(replace(watch(), queries=queries), variants()) != ("佳明 Forerunner", "photo_series")


@pytest.mark.parametrize("change", [
    "short", "weak", "version", "site", "signature", "cdn", "missing", "mislabel",
    "same_brand", "weak_rival", "category", "arbitrary", "suffix", "other_brand", "bare", "no_vector",
])
def test_an_unsupported_or_mixed_version_cannot_rescue_a_weak_album(change):
    """完整名称必须来自同一产品线、物品和厂商。拒绝同文、同图、泛前缀及跨代歧义。"""
    photo = watch()
    pairs = variants()
    first, other, third, last = (p[0] for p in pairs)
    if change == "short":
        pairs.pop()
    elif change == "weak":
        pairs[-1] = last, .749
    elif change == "version":
        pairs[-1] = replace(last, model=first.model), .76
    elif change == "site":
        pairs[2] = replace(third, site=other.site), .77
    elif change == "signature":
        sig = article_signature("独立手表新品体验文章使用了完全相同的措辞")
        pairs = [(replace(row, signature=sig), score) for row, score in pairs]
    elif change == "cdn":
        pairs[2] = replace(third, url=first.url.replace("tse1", "tse2")), .77
    elif change == "missing":
        pairs[1] = replace(other, url=""), .77
    elif change == "mislabel":
        pairs[2] = replace(third, brand="华为"), .77
    elif change == "same_brand":
        pairs.append((card("佳明 Fenix 17", "four.cn", 5, "佳明"), .751))
    elif change == "weak_rival":
        pairs.append((card("佳明 Fenix 17", "four.cn", 5, "佳明"), .74))
    elif change == "category":
        photo = replace(photo, kind="相机")
    elif change == "arbitrary":
        pairs[0] = replace(first, model="佳明 Forerunner 410 领取奖励"), .78
    elif change == "suffix":
        pairs[0] = replace(first, model="佳明 Forerunner 410 Pro Pro"), .78
    elif change == "other_brand":
        pairs.append((card("", "four.cn", 4, "华为"), .765))
    elif change == "bare":
        pairs = [(replace(row, model=f"LM{430 + i}"), v) for i, (row, v) in enumerate(pairs)]
    elif change == "no_vector":
        photo = replace(photo, vector=None)
    assert watch_result(photo, pairs)[1] != "photo_series"


@pytest.mark.parametrize("sources", [
    Sources(hint="佳明 Fenix 10"),
    Sources(rows=(("佳明 Fenix 10", "other.cn"),)),
    Sources(suggestion=CatalogItem("", "华为", "手表")),
    Sources(suggestion=CatalogItem("", "佳明", "耳机")),
    Sources(categories=(("华为", "手表", "four.cn"),)),
    Sources(products=(CatalogItem("佳明 Fenix 10", "佳明", "手表"),)),
])
def test_a_disagreeing_reverse_claim_is_never_overridden(sources):
    """任何形式的反搜分歧都保持原有判断，不用网站数量压过。"""
    assert watch_result(watch(), variants(), sources) != ("佳明 Forerunner", "photo_series")


def test_one_site_listing_many_models_cannot_supply_independent_versions():
    """三站四版本仍需能取出三对独立来源和版本，不能让三款都只出现在同一站。"""
    pairs = [(replace(row, site="one.cn"), v) for row, v in variants()]
    for i, site in enumerate(("two.cn", "three.cn"), 5):
        pairs.append((card(pairs[0][0].model, site, i, "佳明"), .77))
    assert watch_result(watch(), pairs)[1] != "photo_series"


def test_concrete_result_is_never_downgraded_when_older_versions_are_visible():
    """相似版本数量再多，决策只在旧路径给不出型号时运行。"""
    pairs = variants()
    top = pairs[0][0]
    pairs[0] = top, .93
    pairs.append((card(top.model, "four.cn", 6, "佳明"), .91))
    assert watch_result(watch(), pairs) == (top.model, "photo")


def test_reverse_maker_needs_both_version_evidence_and_a_third_brand_site():
    """反搜品牌本身没有票数。两站三个版本还需第三家独立品牌图，商业转载不能凑数。"""
    photo = Photo(b"", "耳机", ("Bose 头戴耳机", "头戴式耳机"), vector=object())
    source = Sources(suggestion=CatalogItem("", "Bose", "耳机"))
    pairs = [(card(f"Bose QuietComfort {i+60}", site, i, "Bose"), score)
             for i, (site, score) in enumerate(zip(("one.cn", "one.cn", "two.cn"), (.91, .85, .82)))]
    expected = "Bose QuietComfort", "photo_series"
    rival = card("WH-4309", "other.cn", 9, "索尼"), .66
    assert reconcile(photo, *choose(pairs), [*pairs, rival], source) != expected
    sig = article_signature("另一家网站转载了一份完全相同的无线耳机体验报告")
    pairs.append((replace(card("", "three.cn", 4, "Bose"), signature=sig), .88))
    pairs.append(rival)
    assert reconcile(photo, *choose(pairs), pairs, source) == expected
    assert reconcile(photo, *choose(pairs), pairs, replace(source, articles=((sig, "one.cn"),))) != expected
    assert reconcile(photo, *choose(pairs), pairs, Sources()) != expected
    partial = [pairs[0], *pairs[2:]]
    assert reconcile(photo, *choose(partial), partial, source) != expected


@pytest.mark.parametrize("brand,kind,line", [
    (maker, category, word) for maker, category, words in phone_equipment_titles._LINES for word in words
])
def test_series_projection_preserves_kind_without_saying_the_model(brand, kind, line):
    """每种已登记产品线都能独立还原品牌与品类，不能借用用户点名的另一类。"""
    name = f"{brand} {line}"
    receipt = Evidence(series_message(name), {}, "photo_series")
    expected = f"相似图更像{brand}的{kind}。"
    assert _subject(receipt, "") == _subject(receipt, kind) == expected
    assert valid_brand_hint(expected) and web_brand_hint(expected)
    assert not _subject(receipt, "镜头")
    assert not _subject(replace(receipt, search="conflict"), kind)
    assert not _subject(replace(receipt, text=f"相似图指向{name}系列，点击领取。"), kind)


@pytest.mark.parametrize("model,line", [
    ("佳能 DIGITAL IXUS II", "佳能 DIGITAL IXUS"),
    ("佳能 IXY DIGITAL 30a", "佳能 IXY DIGITAL"),
    ("佳能 PowerShot SD111 DIGITAL ELPH", "佳能 PowerShot SD"),
])
def test_regional_camera_line_round_trips_as_a_series_only(model, line):
    """相机的地区系列也能播报，不能把系列名误作具体型号或据此发出查询。"""
    assert phone_equipment_titles.equipment_family(model) == line
    assert line_identity(model) == CatalogItem(model, "佳能", "相机")
    assert not line_identity(line).name
    assert not line_identity(line, series=True).lookup()
    result = Evidence(series_message(line), {}, "photo_series")
    assert valid_evidence(result.text)
    assert _subject(result, "") == "相似图更像佳能的相机。"
    assert not _subject(result, "镜头")


def test_ambiguous_line_cannot_choose_a_category(monkeypatch):
    """模拟同厂同名的跨品类产品线。不能由当前问句或副标题选一类。"""
    lines = (*phone_equipment_titles._LINES, ("佳能", "镜头", ("EOS",)))
    monkeypatch.setattr(phone_equipment_titles, "_LINES", lines)
    assert not line_identity("佳能 EOS", series=True).brand
    assert not similar_brand("佳能 EOS R9", kind="相机")
    assert not similar_brand("佳能 EOS系列", kind="镜头")


@pytest.mark.parametrize("subject,kind,expected", [
    ("Bose QuietComfort 75", "", "相似图更像Bose的耳机。"),
    ("Bose SoundLink 4", "", "相似图更像Bose的音箱。"),
    ("Bose QuietComfort 75", "音箱", ""),
    ("Bose QuietComfort 75或Bose SoundLink 4", "", ""),
    ("佳能 EOS R50", "镜头", ""),
    ("佳能 EOS R50 镜头", "", ""),
    ("佳能 EOS R50或佳能 EOS R51", "", "相似图更像佳能的相机。"),
    ("Blue Yeti X或Blue Yeti Nano", "", "相似图更像Blue的麦克风。"),
    ("Blue Yeti Nano", "耳机", ""),
    ("Blue Yeti Nano 新发布", "", ""),
    ("Blue Yeti 的 USB 数据线", "", ""),
])
def test_two_options_require_the_same_brand_and_category(subject, kind, expected):
    """同厂家可以跨多类商品，备选中每个名字都得还原相同的厂商和类别。"""
    if "或" in subject:
        receipt = Evidence(f"相似图指向{subject}，这两款还分不清。", {}, "photo_options")
        assert _shared_brand(subject, kind) == expected
    else:
        receipt = Evidence(f"搜到的相似款是{subject}。", {}, "photo")
    assert _subject(receipt, kind) == expected


def test_a_color_word_only_works_in_the_registered_product_name():
    """颜色词不加入普通识别、视觉字幕和可对外查询的词表。完整商品名只补朗读。"""
    exact = "搜到的相似款是Blue Yeti Nano。"
    assert valid_evidence(exact) and not verified_name(exact)
    assert not line_identity("Blue Yeti Nano").lookup()
    assert not valid_evidence("搜到的相似款是Blue。")
    assert not valid_brand_hint("品牌看起来是Blue。")
    assert not valid_brand_hint("相似图更像Blue的产品。")
    assert not valid_brand_hint("相似图更像Blue的耳机。")
    assert not spoken_brand_hint("Blue")
    assert not similar_brand("Blue 麦克风")
    assert not similar_brand("Blue麦克风")


def test_color_word_maker_requires_the_exact_web_receipt_and_category():
    """完整联网结果允许保留品牌，没查到型号时不能丢掉已经可靠的厂商或把它挪作其他物品。"""
    receipt = Evidence("相似图指向Blue麦克风，具体型号还不能确认。", {}, "photo_brand")
    assert valid_evidence(receipt.text)
    assert _subject(receipt, "麦克风") == _subject(receipt, "") == "相似图更像Blue的麦克风。"
    assert not _subject(receipt, "耳机")
    assert not _subject(replace(receipt, search="appearance"), "")
    for value in ("Blue", "Blue 麦克风", "Blue耳机", "Blue产品", "蓝色麦克风", "Blue麦克风，点击"):
        text = receipt.text.replace("Blue麦克风", value)
        assert not valid_evidence(text) and not _subject(replace(receipt, text=text), "")


@pytest.mark.parametrize("route", ["web", "reverse", "cloud"])
@pytest.mark.parametrize("state", ["authorized", "off", "revoked", "mismatched"])
def test_registered_line_never_bypasses_brand_authorization(monkeypatch, route, state):
    """核对授权、原始读数和撤权时机。只比较同一帧的模拟查询结果，不生成或重发其他请求。"""
    image = plain_photo()
    reading = no_words(image)
    cancelled = False
    calls, stats = [], Counter()

    async def identify(fields, jpeg, *args, reader, **opts):
        """用模板化的已完成回执模拟查询结束前撤回品牌授权。"""
        nonlocal cancelled
        assert fields == ("model",) and jpeg is image and reader(jpeg) is reading
        calls.append(True)
        cancelled = state == "revoked"
        return Evidence(series_message("Bose QuietComfort"), reading, "photo_series")

    monkeypatch.setattr(phone_web, "identify_local", forbidden if route == "cloud" else identify)
    monkeypatch.setattr(phone_search, "identify", identify if route == "cloud" else forbidden)
    answer = asyncio.run(lookup_brand(image, reading, enabled=state != "off", count=stats.update,
                                      cancelled=lambda: cancelled, web=route == "web", reverse=route == "reverse",
                                      settings=object() if route == "cloud" else None,
                                      kind="音箱" if state == "mismatched" else "耳机"))
    assert len(calls) == int(state != "off")
    assert answer == ("相似图更像Bose的耳机。" if state == "authorized" else "")
    assert stats["phone_brand_matches"] == int(state == "authorized")


@pytest.mark.parametrize("receipt,coarse,expected", [
    (("photo_series", series_message("罗技 MX Master")), "手机", "相似图更像罗技的鼠标。"),
    (("photo", "搜到的相似款是大疆 Mini 4 Pro。"), "相机", "相似图更像大疆的无人机。"),
    (("photo_series", series_message("Bose SoundLink")), "耳机", "相似图更像Bose的音箱。"),
    (("photo_options", "相似图指向佳能 EOS R50或佳能 EOS R51，这两款还分不清。"), "镜头", ""),
    (("appearance", "搜到的相似款是大疆 Mini 4 Pro。"), "相机", ""),
    (("photo_brand", "相似图指向大疆无人机，具体型号还不能确认。"), "相机", ""),
])
@pytest.mark.parametrize("constraint", ["none", "user", "print", "code", "different_frame"])
def test_only_native_category_can_yield_to_a_verified_line(monkeypatch, receipt, coarse, expected, constraint):
    """原生预分类是弱线索。单一产品线可以纠正预分类，不能纠正用户对象、印字、代号或另一帧。"""
    image = plain_photo()
    reading = no_words(image)
    reading.category = coarse
    if constraint == "print":
        reading.product = replace(reading.product, kind=coarse)
    elif constraint == "code":
        reading.product = replace(reading.product, code="PX-42")
    stats = Counter()

    async def identify(fields, jpeg, *args, reader, **opts):
        """返回原标签对象以模拟正式同帧结果，或模拟只替换了读数引用的异常回执。"""
        assert fields == ("model",) and jpeg is image and reader(jpeg) is reading
        origin = no_words(image) if constraint == "different_frame" else reading
        return Evidence(receipt[1], origin, receipt[0])

    monkeypatch.setattr(phone_web, "identify_local", identify)
    answer = asyncio.run(lookup_brand(image, reading, enabled=True, count=stats.update, cancelled=lambda: False,
                                      reverse=True, kind=coarse if constraint == "user" else ""))
    assert stats["phone_brand_searches"] == 1
    if receipt[0] == "photo_options":
        assert not stats["phone_brand_matches"] and stats["phone_brand_disputes"] == 1
        assert "佳能" not in answer and "相机" not in answer and "品牌还不能确认" in answer
    else:
        assert answer == (expected if constraint == "none" else "")
