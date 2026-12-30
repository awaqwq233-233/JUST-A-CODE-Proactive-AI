"""中性图库的系列判断，使用构造的签名、图库及版本，不访问网络、相机与模型。"""

import asyncio
from collections import Counter
from dataclasses import replace
from itertools import permutations

import pytest

from src.omni import phone_similarity, phone_web
from src.omni.phone_catalog import series_message
from src.omni.phone_equipment_titles import CatalogItem
from src.omni.phone_identity import verified_name
from src.omni.phone_labels import valid_evidence
from src.omni.phone_match import Sources, reconcile
from src.omni.phone_photo import Photo
from src.omni.phone_series import broad_series
from src.omni.phone_similarity import choose
from test_phone_equipment import Gallery, card
from test_phone_photo import forbidden, no_words, plain_photo


def camera():
    """前两页含品牌和普通搜索，未指定产品线。"""
    return Photo(b"", "相机", ("数码相机", "佳能相机"), vector=object())


def samples(names=("佳能 EOS R9", "佳能 EOS R9", "佳能 EOS R8", "佳能 PowerShot 30"),
            makers=("佳能",) * 4, scores=(.89, .85, .78, .73)):
    """前三家支持两个版本，最后一张图是同一品类内的对照。"""
    return [(card(name, f"site{i}.cn", i, maker, title=f"第{i}份独立产品评测附图包含不同使用场景展示"), score)
            for i, (name, maker, score) in enumerate(zip(names, makers, scores))]


def result(photo, pairs, sources=Sources()):
    """重放生产图源合并。"""
    return reconcile(photo, *choose(pairs), pairs, sources)


def test_a_more_precise_original_receipt_still_wins():
    """强图形证据可保留具体款。系列补充只能发生在已有的品牌结果上。"""
    pairs = samples(scores=(.94, .86, .78, .73))
    assert result(camera(), pairs) == ("佳能 EOS R9", "photo")


@pytest.mark.parametrize("scores,accepted", [
    ((.86, .80, .75, .50), True), ((.85999, .80, .75, .50), False),
    ((.86, .79999, .75, .50), False), ((.86, .80, .74999, .50), False),
    ((.89, .85, .78, .82), False), ((.89, .85, .78, .81999), True),
])
def test_each_site_must_reach_its_own_threshold(scores, accepted):
    """测试三家独立分数和异系距离，包含浮点舍入可能造成的错误放行。"""
    line = broad_series(camera(), ("佳能相机", "photo_brand"), samples(scores=scores), Sources())
    assert line == ("佳能 EOS" if accepted else "")


@pytest.mark.parametrize("kind,query,line,names,rival", [
    ("相机", "佳能相机", "佳能 EOS", ("R9", "R8"), "佳能 PowerShot 30"),
    ("音箱", "JBL 蓝牙音箱", "JBL Charge", ("12", "11"), "JBL Flip 12"),
    ("手表", "佳明手表", "佳明 Forerunner", ("930", "920"), "佳明 Fenix 8"),
    ("鼠标", "罗技鼠标", "罗技 MX Master", ("9", "8"), "罗技 MX Anywhere 8"),
    ("无人机", "大疆航拍无人机", "大疆 Phantom", ("8", "8 Pro"), "大疆 Mavic 6"),
])
def test_multiple_kinds_keep_the_line_but_do_not_assume_the_most_common_version(kind, query, line, names, rival):
    """同厂不同系列提供外观对照。改变到达顺序不影响语音结论，也不授予按型号取参数的权限。"""
    photo = Photo(b"", kind, (kind, query), vector=object())
    pairs = samples([*(f"{line} {v}" for v in (names[0], names[0], names[1])), rival], (line.split()[0],) * 4)
    for ordered in permutations(pairs):
        assert result(photo, ordered) == (line, "photo_series")
    text = series_message(line)
    assert valid_evidence(text) and not verified_name(text)


@pytest.mark.parametrize("copy", [False, True])
def test_unmarked_product_gets_a_line_from_existing_pages_only(monkeypatch, copy):
    """模拟一次无文字查图。不能追加第四次检索、调用描述模型、上传原图或照读标题。"""
    photo = Photo(b"", "音箱", ("便携音箱", "JBL 蓝牙音箱"), vector=object())
    rows = [(f"JBL {model} 音箱 第{i}份外观评测附图包含不同场景展示", f"site{i}.cn")
            for i, model in enumerate(("Charge 12", "Charge 12", "Charge 11", "Flip 9"))]
    gallery = Gallery(rows, same_bytes=copy)
    monkeypatch.setattr(phone_similarity, "prepare", lambda *_: photo)
    monkeypatch.setattr(phone_similarity, "_reverse", forbidden)
    monkeypatch.setattr(phone_web, "lookup_product", forbidden)

    def compare(self, images, cancelled):
        """按图床标识提供合成相似度，字节相同的图片由正式下载逻辑排重。"""
        known = {item.url.encode(): score for item, score in samples()}
        return [known.get(image, .89) for image in images], None

    monkeypatch.setattr(Photo, "compare", compare)
    stats = Counter()
    receipt = asyncio.run(phone_web.identify_local(
        ("model",), plain_photo(), True, stats.update, lambda: False, forbidden,
        reader=no_words, describe=forbidden, client=gallery))
    assert set(gallery.queries) == set(photo.queries) and len(gallery.queries) == 2
    assert len(gallery.images) == 4 and stats["phone_web_queries"] == 1
    if copy:
        assert receipt.search != "photo_series"
    else:
        assert receipt.search == "photo_series" and receipt.text == series_message("JBL Charge")
        assert valid_evidence(receipt.text) and not verified_name(receipt.text)


@pytest.mark.parametrize("queries", [
    (), ("佳能相机", "佳能相机 实拍"), ("尼康相机", "数码相机"),
    ("佳能 EOS 相机", "数码相机"), ("数码相机", "佳能eos相机"),
    ("数码相机", "佳能相机", "佳能 R9 相机"), ("佳能相机", "尼康相机", "数码相机"),
])
def test_prompts_and_selected_model_terms_cannot_vote_for_a_line(queries):
    """定向图库、无普通对照页与早期厂商冲突均不得触发补答。"""
    assert result(replace(camera(), queries=queries), samples())[1] != "photo_series"


@pytest.mark.parametrize("field,value", [
    ("hint", "佳能 EOS R7"), ("rows", (("佳能 EOS R9", "other.cn"),)),
    ("products", (CatalogItem("佳能 EOS R9", "佳能", "相机"),)),
    ("suggestion", CatalogItem("佳能 EOS R8", "佳能", "相机")),
    ("suggestion", CatalogItem("", "尼康", "相机")), ("suggestion", CatalogItem("", "佳能", "镜头")),
    ("categories", (("佳能", "镜头", "album.cn"),)), ("categories", (("尼康", "相机", "album.cn"),)),
    ("signed_products", ((CatalogItem("佳能 EOS R7", "佳能", "相机"), "page.cn", b"tag"),)),
])
def test_conflicting_or_more_specific_reverse_sources_stay_with_original_resolver(field, value):
    """原有反搜带有具体候选时不绕开原先的冲突判定。"""
    assert not broad_series(camera(), ("佳能相机", "photo_brand"), samples(), replace(Sources(), **{field: value}))


@pytest.mark.parametrize("status", ["photo", "appearance", "photo_options", "photo_series", "ambiguous", "miss", "error"])
def test_new_evidence_gate_only_refines_a_verified_brand(status):
    """不降低已有候选和版本，也不绕开无结果或搜索失败。"""
    assert not broad_series(camera(), ("佳能相机", status), samples(), Sources())


@pytest.mark.parametrize("score", [.74999, 0, float("nan"), float("inf"), -9, 1.1, True, "0.81", None])
def test_bad_or_insufficient_third_score_cannot_help(score):
    """拒绝不支持第三家来源的证据。"""
    assert result(camera(), samples(scores=(.89, .85, score, .70)))[1] != "photo_series"


@pytest.mark.parametrize("case", [
    "same_site", "same_title", "same_image", "copy_site", "ambiguous_origin", "copy_chain", "no_signature", "no_site",
    "no_image", "same_version", "targeted", "specific", "incomplete", "unknown_brand", "other_kind",
    "rival_copied", "rival_missing", "rival_weak", "rival_close", "rival_bare", "no_vector", "near_tie",
])
def test_three_sites_and_a_real_unambiguous_comparison_are_all_necessary(case):
    """签名、地址、原域、图床编号各自独立。未命名或接近的对照图不可形成系列共识。"""
    photo, pairs, sources = camera(), samples(), Sources()
    first, second, third, rival = (r for r, _ in pairs)
    changes = {
        "same_site": dict(site=first.site), "same_title": dict(signature=first.signature),
        "same_image": dict(url=first.url.replace("tse1", "tse2")), "no_signature": dict(signature=b""),
        "no_site": dict(site=""), "no_image": dict(url=""), "same_version": dict(model=first.model),
        "targeted": dict(targeted=True), "specific": dict(specific=True),
        "incomplete": dict(model="佳能 EOS R9 错误后缀"), "unknown_brand": dict(brand="未知"),
        "other_kind": dict(model="索尼 H990"),
    }
    if case in changes:
        pairs[2] = replace(third, **changes[case]), .78
    elif case == "copy_site":
        sources = Sources(articles=((third.signature, second.site),))
    elif case == "ambiguous_origin":
        pairs[2] = replace(third, site=second.site), .78
        sources = Sources(articles=((third.signature, "syndication.cn"),))
    elif case == "copy_chain":
        sources = Sources(articles=((first.signature, second.site), (second.signature, "syndication.cn")))
    elif case == "rival_copied":
        pairs[3] = replace(rival, signature=third.signature), .7
    elif case == "rival_missing":
        pairs.pop()
    elif case == "rival_weak":
        pairs[3] = rival, .499
    elif case == "rival_close":
        pairs[3] = rival, .83
    elif case == "rival_bare":
        pairs[3] = replace(rival, model="X91"), .70
    elif case == "no_vector":
        photo = replace(photo, vector=None)
    elif case == "near_tie":
        pairs.append((card("X91", "second.cn", 12, "索尼"), .83))
    assert not broad_series(photo, ("佳能相机", "photo_brand"), pairs, sources)
