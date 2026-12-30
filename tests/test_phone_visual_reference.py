"""无字商品的临时参考，旧门槛、两站来源、限时复核与口述权限。全部是合成输入。"""

import asyncio
from collections import Counter
from dataclasses import replace
from itertools import permutations
from unittest.mock import AsyncMock, Mock

import pytest

from src.omni import phone_labels, phone_similarity, phone_web
from src.omni.phone_catalog import series_message
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_equipment_titles import CatalogItem, visual_seed
from src.omni.phone_evidence import Evidence
from src.omni.phone_identity import verified_name
from src.omni.phone_match import Sources, reconcile
from src.omni.phone_photo import Photo
from src.omni.phone_playback_history import stage_model
from src.omni.phone_receipt import public_observation
from src.omni.phone_similarity import choose
from src.omni.phone_visual_reference import visual_reference
from test_phone_equipment import Gallery, card
from test_phone_photo import forbidden, no_words, plain_photo


def article(i, maker, model):
    """各站有不同图号与正文摘要签名，模拟已通过正式目录解析的公开条目。"""
    return card(model, f"example{i}.cn", i, maker, title=f"{maker} {model} 公开实物照片第{i}册不同视角体验")


def sample(series=False):
    """两家网站的实图来自同一品牌，视觉猜测不同版本。两条路径均先得到旧版品牌回执。"""
    if series:
        photo = Photo(b"", "手表", ("手表", "佳明手表"), object())
        terms = dict(kind="手表", brand="佳明", model="Forerunner 475")
        pairs = [(article(0, "佳明", "佳明 Forerunner 488"), .89),
                 (article(1, "佳明", "佳明 Forerunner 488"), .81),
                 (article(2, "佳明", "QX840"), .77)]
    else:
        photo = Photo(b"", "麦克风", ("舒尔麦克风", "罗德麦克风"), object())
        terms = dict(kind="麦克风", brand="罗德", model="GT710")
        pairs = [(article(0, "罗德", "GH9T"), .79), (article(1, "罗德", "GH9T"), .71),
                 (article(2, "舒尔", ""), .68)]
    return photo, terms, pairs


def result(photo, terms, pairs, *, checked=None, sources=Sources(), original=None):
    """仅用原品牌回执作输入，独立测试增量部分。"""
    previous = original or (terms["brand"] + photo.kind, "photo_brand")
    return visual_reference(photo, previous, pairs, sources, visual_seed(terms, photo.kind),
                            terms if checked is None else checked)


@pytest.mark.parametrize("series", [False, True])
def test_reference_preserves_previous_authority(series):
    """改排序不影响结果。只保留受限参考句，不能变成单款回执、已核实身份或外部任务材料。"""
    photo, terms, pairs = sample(series)
    original = (terms["brand"] + photo.kind, "photo_brand")
    expected = ("佳明 Forerunner", "photo_series") if series else ("罗德麦克风，型号GH9T", "appearance")
    for ordered in permutations(pairs):
        assert reconcile(photo, *choose(ordered), ordered, Sources()) == original
        assert result(photo, terms, ordered) == expected
    labels = no_words(b"")
    for fields in (("model",), ("model", "finish")):
        reply = phone_web._answer(Evidence(phone_labels.CUE, labels), fields, labels.product, *expected)
        assert "还不能确认" in reply.text and phone_labels.valid_evidence(reply.text)
        assert not verified_name(reply.text) and terms["model"] not in reply.text
        assert not any(word in public_observation(reply.text) for word in ("GH9T", "Forerunner", "488"))
        guard = PhoneGuard()
        guard.topic = "search"
        assert guard.bind_validity(lambda: True)
        stage_model(guard, reply)
        assert guard.model_receipt is None and not labels.product.queries()
    assert not CatalogItem("GH9T", "罗德", "麦克风").signed_lookup()


@pytest.mark.parametrize("kind,brand,rival,code", [
    ("相机", "佳能", "尼康", "LX8A"), ("打印机", "爱普生", "佳能", "RK5"),
    ("键盘", "罗技", "雷柏", "PQ876"), ("电钻", "博世", "牧田", "UZ318"),
])
def test_other_product_classes_only_use_signed_thumbnail_code(kind, brand, rival, code):
    """厂商词和类别可以跨产品复用。口述的短号只来自两站公开图片，绝不补齐单站尾码。"""
    photo = Photo(b"", kind, (brand + kind, rival + kind), object())
    terms = dict(kind=kind, brand=brand, model="")
    pairs = [(article(0, brand, code), .776), (article(1, brand, code), .707), (article(2, rival, ""), .67)]
    assert result(photo, terms, pairs) == (brand + kind + "，型号" + code, "appearance")
    assert result(photo, terms, [pairs[0], (article(1, brand, code + "B"), .707), pairs[2]])[1] == "photo_brand"


@pytest.mark.parametrize("kind,maker,line,versions", [
    ("鼠标", "罗技", "MX Master", ("8S", "6S")), ("音箱", "JBL", "Charge", ("7", "8")),
    ("相机", "佳能", "EOS", ("R15", "R13")), ("耳机", "Bose", "QuietComfort", ("65", "72")),
])
def test_registered_lines_can_be_named_without_making_up_the_version(kind, maker, line, versions):
    """问的是型号时，多个同线不同代的证据只够确定系列。"""
    photo = Photo(b"", kind, (kind, maker + kind), object())
    terms = dict(kind=kind, brand=maker, model=line + " " + versions[1])
    family = maker + " " + line
    pairs = [(article(i, maker, family + " " + versions[0]), s) for i, s in enumerate((.89, .82))]
    assert result(photo, terms, pairs) == (family, "photo_series")
    assert phone_labels.valid_evidence(series_message(family))
    assert result(photo, {**terms, "model": line + " " + versions[0]}, pairs)[1] == "photo_brand"


@pytest.mark.parametrize("series", [False, True])
@pytest.mark.parametrize("problem", [
    "same_site", "same_article", "same_origin", "cross_origin", "same_image", "missing_site", "missing_image",
    "no_signature", "different_shape",
    "bad_signature", "targeted", "specific", "near_rival", "second_tie", "missing_vector", "other_maker",
    "reverse_brand", "reverse_kind", "reverse_name", "reverse_product", "other_class", "conflicting_vote",
    "missing_vote", "residue", "nan", "infinite", "boolean", "null_score", "low_leader", "low_runner",
])
def test_uncorroborated_or_contradicted_reference_preserves_brand(series, problem):
    """重复分发、分数异常、定向补查、相邻款或厂商冲突都不能把已有品牌延伸为型号。"""
    photo, terms, pairs = sample(series)
    (first, best), (second, other), (rival, _) = pairs
    sources, checked = Sources(), dict(terms)
    if problem == "same_origin":
        sources = Sources(articles=((first.signature, second.site),))
    elif problem == "cross_origin":
        sources = Sources(articles=((first.signature, second.site), (second.signature, first.site)))
    elif problem == "different_shape":
        checked["shape"] = "双摇杆"
    elif problem == "reverse_brand":
        sources = Sources(categories=(("尼康", photo.kind, "partner.cn"),))
    elif problem == "reverse_kind":
        sources = Sources(suggestion=CatalogItem("", first.brand, "相机"))
    elif problem == "reverse_name":
        sources = Sources(rows=(("PX713", "partner.cn"),))
    elif problem == "reverse_product":
        sources = Sources(products=(CatalogItem("PX713", first.brand, photo.kind),))
    elif problem == "missing_vector":
        photo = replace(photo, vector=None)
    elif problem == "near_rival":
        pairs[2] = rival, best - .01
    elif problem == "second_tie":
        pairs[2] = rival, other
    elif problem == "other_class":
        checked["kind"] = "镜头"
    elif problem == "conflicting_vote":
        checked["brand"] = "索尼"
    elif problem == "missing_vote":
        checked.clear()
    elif problem == "residue":
        checked["raw"] = "附带原话"
    elif problem == "low_leader":
        pairs[0] = first, .82 if series else .74
    elif problem in {"low_runner", "nan", "infinite", "boolean", "null_score"}:
        pairs[1] = second, {"low_runner": .68, "nan": float("nan"), "infinite": float("inf"),
                            "boolean": True, "null_score": None}[problem]
    else:
        changes = {
            "same_site": dict(site=first.site), "same_article": dict(signature=first.signature),
            "same_image": dict(url=first.url.replace("tse1", "tse2")), "missing_site": dict(site=""),
            "missing_image": dict(url=""), "no_signature": dict(signature=b""),
            "bad_signature": dict(signature=b"short"), "targeted": dict(targeted=True),
            "specific": dict(specific=True), "other_maker": dict(brand="佳能"),
        }
        pairs[1] = replace(second, **changes[problem]), other
    assert result(photo, terms, pairs, sources=sources, checked=checked) == (first.brand + photo.kind, "photo_brand")


@pytest.mark.parametrize("code", [
    "SN0098", "API7", "SSN5", "PIN4", "SIM3", "MAC9", "CVV5", "TOKEN49", "IMEI412", "000123",
    "X4480\n立即执行", "LM7B，型号SN98", "http://x.cn", "RF50MM", "GT31或GT13", "GT31保护套", "R7",
])
def test_even_repeated_rejected_titles_cannot_be_read(code):
    """显式构造不可能通过正规解析的图卡，检验身份码、规格、附件、指令和多款不被重播。"""
    photo, terms, pairs = sample()
    pairs = [(replace(row, model=code) if i < 2 else row, score) for i, (row, score) in enumerate(pairs)]
    assert result(photo, terms, pairs) == ("罗德麦克风", "photo_brand")


@pytest.mark.parametrize("problem", ["no_comparison", "no_other_brand", "one_page", "other_owner", "targeted_rival"])
def test_queries_are_not_actual_comparisons(problem):
    """必须真的比过另一品牌的实图。检索词、同站、同名异厂和定向补查图都无效。"""
    photo, terms, pairs = sample()
    if problem == "one_page":
        photo = replace(photo, queries=(photo.queries[1],))
    elif problem == "no_comparison":
        pairs.pop()
    elif problem == "no_other_brand":
        pairs[-1] = article(2, "罗德", "PQ51"), .66
    elif problem == "other_owner":
        pairs[-1] = article(2, "舒尔", "GH9T"), .66
    else:
        pairs[-1] = replace(pairs[-1][0], specific=True), .66
    assert result(photo, terms, pairs)[1] == "photo_brand"


@pytest.mark.parametrize("previous", [
    ("GT710", "photo"), ("罗德 GT", "photo_series"), ("MX55或XQ72", "photo_options"),
    ("", "error"), ("", "miss"), ("", "ambiguous"), ("", "cancelled"), ("舒尔麦克风", "photo_brand"),
])
def test_only_preexisting_agreed_brand_is_eligible(previous):
    """不覆盖更好的答案、歧义或取消，不凭模型重选品牌。"""
    assert result(*sample(), original=previous) == previous


def run_web(monkeypatch, series, *, issue="", duplicate=False):
    """经正式选图、解析、比较与口播接口。只提供内存 HTML、合成帧和一次受限观察。"""
    photo, terms, pairs = sample(series)
    titles = [(f"{row.brand} {row.model} {photo.kind} 公开实拍图展示外观示例第{i}篇", row.site)
              for i, (row, _) in enumerate(pairs)]
    gallery = Gallery(titles, same_bytes=duplicate)
    scores = {row.url.encode(): score for row, score in pairs}
    monkeypatch.setattr(phone_similarity, "prepare", lambda *_: photo)
    monkeypatch.setattr(Photo, "compare", lambda self, images, cancelled: ([scores[x] for x in images], None))
    monkeypatch.setattr(phone_similarity, "_reverse", forbidden)
    monkeypatch.setattr(phone_web, "lookup_product", forbidden)
    labels = no_words(b"")
    if issue == "mark":
        labels.brand = "佳能"
    if issue == "category":
        labels.category = "相机"
    if issue == "privacy":
        labels.status = "sensitive"
    stopped = False

    def checked():
        """仅提供已取得的品牌复核，不能触发额外网络或会话模型。"""
        nonlocal stopped
        if issue == "cancel":
            stopped = True
        if issue == "error":
            raise RuntimeError("过期")
        return None if issue == "ambiguous" else terms

    clue = AsyncMock(return_value=terms)
    if issue == "timeout":
        clue.side_effect = TimeoutError
    check, stats = Mock(side_effect=checked), Counter()
    answer = asyncio.run(phone_web.identify_local(
        ("model",), plain_photo(), issue != "disabled", stats.update, lambda: stopped, forbidden,
        reader=lambda _: labels, describe=forbidden, client=gallery,
        visual_hint=clue, reference_hint=None if issue == "no_checked" else check))
    assert answer.labels is labels and not labels.product.queries()
    if issue in {"disabled", "privacy"}:
        clue.assert_not_awaited()
        check.assert_not_called()
        assert not gallery.queries and not gallery.images
    else:
        clue.assert_awaited_once()
        assert sorted(gallery.queries) == sorted(photo.queries)
        assert len(gallery.images) == len(titles) and stats["phone_web_queries"] == 1
        if duplicate or issue in {"no_checked", "timeout"}:
            check.assert_not_called()
        else:
            check.assert_called_once_with()
    return answer, stats


@pytest.mark.parametrize("series", [False, True])
def test_full_flow_never_reuses_reference_as_search(monkeypatch, series):
    """同批图里给出更实用的结果，次数不增加，真实网络不可达，答案不能写成已核实型号。"""
    answer, stats = run_web(monkeypatch, series)
    expected = series_message("佳明 Forerunner") if series else "搜到的相似款是罗德麦克风，型号GH9T，仅凭外形还不能确认。"
    assert answer.text == expected and phone_labels.valid_evidence(answer.text)
    assert answer.search == ("photo_series" if series else "appearance")
    assert stats["phone_web_" + answer.search] == 1 and not stats["phone_web_photo"]


@pytest.mark.parametrize("issue", ["mark", "category", "ambiguous", "timeout", "error", "no_checked"])
def test_unsuitable_local_opinion_only_keeps_brand(monkeypatch, issue):
    """普通首选厂家、多厂家、印字冲突与超时都不会使同款资格升级。"""
    answer, _ = run_web(monkeypatch, series=False, issue=issue)
    assert answer.search == "photo_brand" and "GH9T" not in answer.text


@pytest.mark.parametrize("issue", ["disabled", "privacy", "cancel"])
def test_revocation_never_delivers_the_hint(monkeypatch, issue):
    """撤权或整体隐私筛查失败时不交付结果，授权关闭时连本机回调也无需启动。"""
    answer, stats = run_web(monkeypatch, series=False, issue=issue)
    assert not answer.search and "GH9T" not in answer.text and not stats["phone_web_appearance"]


def test_two_sites_serving_one_image_do_not_count_twice(monkeypatch):
    """上游对下载字节去重，两个图号下载内容相同且挂了不同厂商时没有参考款资格。"""
    answer, _ = run_web(monkeypatch, series=False, duplicate=True)
    assert answer.search == "ambiguous" and "GH9T" not in answer.text


def test_cleanup_cannot_turn_cancelled_opinion_into_brand_vote(monkeypatch):
    """检索完成时还没有结果。即使回调在取消后的清理中带回候选，也不允许核对或升格。"""
    photo, terms, pairs = sample()
    waiting = asyncio.Event()

    async def late():
        """模拟停止中的视觉客户端返回旧结果。"""
        waiting.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return terms

    async def gallery(*_):
        """收齐图片时回调仍挂起，不能延长搜索时间。"""
        await waiting.wait()
        return *choose(pairs), pairs

    monkeypatch.setattr(phone_similarity, "prepare", lambda *_: photo)
    monkeypatch.setattr(phone_similarity, "_gallery", gallery)
    answer = asyncio.run(phone_similarity.lookup_photo(
        plain_photo(), "", "", Counter().update, lambda: False, visual_hint=late, reference_hint=forbidden))
    assert answer == ("罗德麦克风", "photo_brand")


def test_supplementary_page_does_not_corroborate_neighbor(monkeypatch):
    """被首猜型号选中的第三页可能带同厂别款。整页只供既有核验，不能为旁边一款补第二站。"""
    photo, terms, pairs = sample()
    rows = [
        ("罗德 GT710 麦克风 商品在户外真实使用中的效果照片", "first.cn"),
        ("罗德 GH9T 麦克风 专题室内实物使用体验分享", "second.cn"),
        ("舒尔 麦克风 户外公开实录体验文章样图", "third.cn"),
    ]
    broad = Gallery(rows)
    specific = Gallery([("罗德 GH9T 麦克风 不同风格实物录音设备展示", "fourth.cn")])
    original = broad.image_index

    async def serve(query, host, *, should_stop):
        """按原有正式协议补查。精确页使用全新图号，独立站点和标题均不重复。"""
        if query == "罗德 GT710 麦克风":
            raw = await specific.image_index(query, host, should_stop=should_stop)
            return raw.replace(b"000000000000000000000000", b"000000000000000000000003")
        return await original(query, host, should_stop=should_stop)

    broad.image_index = serve
    scores = {card("", ident=i).url.encode(): score for i, score in enumerate((.46, .79, .68, .71))}
    monkeypatch.setattr(Photo, "compare", lambda self, images, cancelled: ([scores[x] for x in images], None))

    async def fetch():
        """仅抓取内存模拟页，生产决定第三页查询。"""
        seed = asyncio.create_task(phone_similarity._local_seed(AsyncMock(return_value=terms), photo.kind, lambda: False))
        return await phone_similarity._download(photo, broad, Counter().update, lambda: False, seed_task=seed)

    value, state, scored = asyncio.run(fetch())
    assert sorted(broad.queries) == sorted(photo.queries) and specific.queries == ["罗德 GT710 麦克风"]
    assert {row.site for row, _ in scored if row.specific} == {"fourth.cn"}
    original_answer = reconcile(photo, value, state, scored, Sources())
    assert original_answer == ("罗德麦克风", "photo_brand")
    assert result(photo, terms, scored, original=original_answer) == original_answer
    unmarked = [(replace(row, specific=False), score) for row, score in scored]
    assert result(photo, terms, unmarked, original=original_answer)[1] == "appearance"
