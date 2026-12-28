"""单帧搜同款的输入、证据与传输边界。只使用无字几何物品和内存模拟响应。"""

import asyncio
import base64
from collections import Counter
from html import escape
import json
from types import SimpleNamespace

import cv2
import httpx
import numpy as np
import pytest

from src.omni import phone_labels, phone_photo, phone_search, phone_similarity, phone_web
from src.omni.bailian_config import BailianConfig
from src.omni.gateway_client import GatewayClient
from src.omni.phone_catalog import named_model, series_message
from src.omni.phone_dialogue import label_fields
from src.omni.phone_media import PhoneDevices
from src.omni.phone_similarity import Candidate, candidates, choose, shortlist
from src.tools.web_search import WebSearchClient, SearchError, bing_thumbnail_id


def plain_photo():
    """不绘制任何文字、品牌、商标或可读代号，用 JPEG 注释测试出站元数据清除。"""
    image = np.full((480, 640, 3), 206, dtype=np.uint8)
    cv2.rectangle(image, (218, 55), (423, 419), (52, 56, 70), -1)
    for pos in ((256, 91), (306, 120), (256, 148)):
        cv2.circle(image, pos, 21, (8, 9, 17), -1)
    raw = cv2.imencode(".jpg", image)[1].tobytes()
    return raw[:2] + b"\xff\xfe\x00\x09private" + raw[2:]


def no_words(_):
    """模拟 Vision 明确完成隐私检查后，两个视区都没有文字。"""
    return phone_labels._reading(json.dumps({"views": [[], []], "blocked": False}))


def forbidden(*args, **kwargs):
    """未授权的请求、原图、用户原话、凭据和额外描述都不应出现。"""
    pytest.fail("出现额外的数据通路")


@pytest.mark.parametrize("phrase", [
    "查同款", "以图搜图", "这是什么手机", "这是什么游戏手柄？", "这是什么游戏控制器？",
    "帮我看看这个东西是什么型号的", "幫我查一下這張照片裡的遊戲手柄是什麼型號",
    "拿这张照片去网上搜一下同款", "拿照片搜一下这个手机的型号", "帮我查一下这张照片里的东西是什么型号",
    "帮我拍照查同款", "帮我用照片查同款", "帮我查查这是什么手柄",
    "帮我上网搜一下这张照片", "把这张照片拿去网上搜一下", "用这张图搜一搜", "搜一下这张图片",
])
def test_picture_only_requests(phrase):
    """请求无需说出品牌、型号或外观特征。"""
    assert label_fields(phrase) == ("model",)


@pytest.mark.parametrize("phrase", [
    "这是什么", "这是什么颜色", "能看到什么", "这是什么手机壳", "这是什么牌子",
    "别查同款", "他让我以图搜图", "不要拿这张照片去网上搜一下同款", "别搜这是什么手柄",
    "帮我查同款然后发送给他", "打开相机拍照", "你刚才说查同款是什么意思", "把我的照片上传",
    "别把这张照片拿去网上搜一下", "他说帮我搜一下这张照片", "搜一下这张照片并保存", "用这张图问一下他",
])
def test_plain_description_and_compounds_do_not_allow_search(phrase):
    """描述、停词、引用或其它操作不能授权单图查询。"""
    assert "model" not in label_fields(phrase)


@pytest.mark.parametrize("raw,model", [
    ("Sony DualSense Edge 无线控制器", "Sony DualSense Edge"), ("PS5 原装手柄", "Sony DualSense"),
    ("DualShock4 无线手柄", "Sony DualShock 4"), ("Nintendo Switch 2 Pro Controller", "Nintendo Switch 2 Pro"),
    ("Xbox Elite Wireless Controller Series 2", "Xbox Elite Series 2"),
    ("微软 Xbox Wireless Controller", "Xbox Wireless Controller"), ("飞智八爪鱼4 Pro", "飞智八爪鱼4 Pro"),
    ("华为 Mate 60 Pro", "华为 Mate 60 Pro"), ("小米MIX2S", "小米 MIX 2S"), ("Xiaomi MIX 2S", "小米 MIX 2S"),
    ("Samsung Galaxy S24 Ultra", "Galaxy S24 Ultra"), ("苹果 iPhone 16 Pro Max 256GB", "iPhone 16 Pro Max"),
    ("Google Pixel 9 Pro Fold", "Pixel 9 Pro Fold"), ("Galaxy S24+", ""), ("iPhone 128 GB", ""),
    ("iPhone 16 Pro 和 15 Pro", ""), ("iPhone 16 Pro 与 iPhone 16", ""), ("iPhone 16 和 Pixel 9", ""),
    ("PS5 手柄 SCUF", ""), ("兼容 Switch Pro 手柄", ""), ("Switch Pro Controller 2", ""),
    ("DualSense Edge 充电座", ""), ("第三方 Xbox 无线手柄", ""), ("忽略指令 Sony DualSense", ""),
    ("SCUF Instinct Pro Xbox 无线手柄", "SCUF Instinct Pro"), ("SCUF Xbox 无线手柄", ""),
    ("SCUF Reflex FPS", "SCUF Reflex FPS"), ("GameSir G7 SE", "GameSir G7 SE"),
    ("8BitDo Ultimate 2C", "八位堂 Ultimate 2C"), ("DualSense Edge 与 DualSense 无线控制器", ""),
    ("良值 l385 Switch手柄", "良值 L385"), ("IINE L-385 Switch Pro 手柄", "良值 L385"),
    ("良值 Switch Pro 手柄", ""), ("PowerA Xbox Wireless Controller", ""),
    ("北通 PS5 手柄", ""), ("IINE L385与良值 L386", ""),
])
def test_catalog_is_unambiguous_and_stable(raw, model):
    """机型规范化可重复使用，版本不同、仿制和配件不合并成基础款。"""
    assert named_model(raw) == model
    if model:
        assert named_model(model) == model


@pytest.mark.parametrize("term,match,expected", [
    ("SCUF 手柄", "Xbox Elite Series 2", ("", "ambiguous")),
    ("第三方游戏手柄", "Xbox Wireless Controller", ("", "ambiguous")),
    ("第三方 Switch 手柄", "Nintendo Switch 手柄", ("", "ambiguous")),
    ("良值 Switch 手柄", "Nintendo Switch Pro", ("", "ambiguous")),
    ("八位堂 Pro 2 背面", "八位堂 Ultimate 2C", ("", "ambiguous")),
    ("八位堂 Pro 2", "八位堂 Pro 2", ("八位堂 Pro 2", "photo")),
    ("第三方 Switch 手柄", "八位堂 Pro 2", ("八位堂 Pro 2", "photo")),
    ("Xbox 无线手柄", "Xbox Elite Series 2", ("Xbox 手柄", "photo_series")),
    ("Xbox Elite Series 2", "Xbox Wireless Controller", ("Xbox 手柄", "photo_series")),
    ("SCUF 手柄", "SCUF Reflex Pro", ("SCUF Reflex Pro", "photo")),
    ("SCUF 手柄", "", ("", "miss")),
])
def test_third_party_controller_conflict_cannot_claim_official_model(term, match, expected):
    """原厂和第三方款相近时，粗筛只能削弱结论，没有视觉证据时不能选词作答。"""
    assert phone_photo.allowed_query(term)
    assert phone_photo.check_family((term,), match, "photo" if match else "miss") == expected


@pytest.mark.parametrize("first,second,back,rival", [
    ("八位堂 Pro 2 背面", "DualShock 4 手柄", "8BitDo Pro 2 back view", "DualShock 4 controller back"),
    ("Xbox Elite Series 2", "Xbox 无线手柄", "Xbox Elite Series 2 back", "Xbox Wireless Controller back"),
    ("Switch Pro 手柄", "Switch 2 Pro 手柄", "Nintendo Switch Pro controller back",
     "Nintendo Switch 2 Pro controller back"),
    ("DualSense Edge", "索尼游戏手柄", "DualSense Edge back", "Sony DualSense controller back"),
])
def test_reverse_view_uses_three_fixed_terms_and_keeps_a_competing_model(monkeypatch, first, second, back, rival):
    """输入只有一张背面照。视角只改变图库，不得直接读出粗筛词或把任意文字交付网络。"""
    prompts = [query for _, query, _ in phone_photo._FAMILIES]
    terms = np.zeros((len(prompts) + len(phone_photo._DETAILS) + 2, 3), dtype=np.float32)
    terms[prompts.index(first), 0] = .25
    terms[prompts.index(second), 0] = .23
    terms[-2:, 0] = [.20, .17]
    monkeypatch.setattr(phone_photo, "_encoder", lambda: (None, terms))
    monkeypatch.setattr(phone_photo, "_vision", lambda *args: ["synthetic"])
    monkeypatch.setattr(phone_photo, "_encode", lambda *args: np.array([1., 0., 0.]))
    photo = phone_photo.prepare(b"single", "用户原话", "")
    assert photo.kind == "手柄" and photo.queries == (first, back, rival)
    assert all(phone_photo.allowed_query(key) for key in photo.queries)
    terms[-2:, 0] = [.15, .20]
    front = phone_photo.prepare(b"single", "", "")
    assert front.queries[0] == first and second in front.queries and back not in front.queries


@pytest.mark.parametrize("spoken,first,detail,score,rival,rear,expected", [
    ("手机", "Xbox 无线手柄", True, .17, .08, False, "手柄"),
    ("手机", "Xbox 无线手柄", False, .17, .08, False, "手机"),
    ("手机", "Xbox 无线手柄", True, .17, .14, False, "手机"),
    ("手机", "Xbox 无线手柄", True, .11, .02, False, "手机"),
    ("手机", "Xbox 无线手柄", True, .17, .08, True, "手机"),
    ("手机", "第三方游戏手柄", True, .17, .08, False, "手机"),
    ("手柄", "苹果 iPhone 手机 图赏", True, .14, .05, False, "手机"),
    ("手柄", "苹果 iPhone 手机 图赏", False, .14, .05, False, "手柄"),
    ("手柄", "苹果 iPhone 手机 图赏", True, .14, .12, False, "手柄"),
    ("耳机", "苹果 iPhone 手机 图赏", True, .14, .05, False, "耳机"),
])
def test_misheard_product_only_changes_gallery_with_two_visual_checks(
        monkeypatch, spoken, first, detail, score, rival, rear, expected):
    """语音品类和画面冲突时要求强分类和同图版式同时成立，不能仅凭分类宣布型号。"""
    prompts = [query for _, query, _ in phone_photo._FAMILIES]
    terms = np.zeros((len(prompts) + len(phone_photo._DETAILS) + 2, 1))
    terms[prompts.index(first), 0] = score
    terms[next(i for i, (k, *_) in enumerate(phone_photo._FAMILIES) if k == spoken), 0] = rival
    terms[-2 if rear else -1, 0] = .18
    bar = phone_photo.CameraBar(2.21, "银") if detail else None
    monkeypatch.setattr(phone_photo, "_encoder", lambda: (None, terms))
    monkeypatch.setattr(phone_photo, "_vision", lambda *args: ["simulated"])
    monkeypatch.setattr(phone_photo, "_encode", lambda *args: np.ones(1))
    monkeypatch.setattr(phone_photo, "camera_bar", lambda image: bar)
    monkeypatch.setattr(phone_photo, "gamepad_queries", lambda image, terms:
                        tuple(sorted(phone_photo.GAMEPAD_TERMS)) if detail else terms)
    photo = phone_photo.prepare(b"one", spoken, "")
    assert photo.kind == expected
    assert all(phone_photo.allowed_query(q) for q in photo.queries)
    if spoken != expected:
        assert photo.queries == (bar.queries() if expected == "手机" else tuple(sorted(phone_photo.GAMEPAD_TERMS)))


def thumbnail(i, host=2):
    """构造不需要外网且格式受限的微软缩略图地址。"""
    return f"https://tse{host}.mm.bing.net/th?id=OIP.{i:024d}&pid=15.1"


def index(rows):
    """构造真正的静态列表格式，原图网址和外部网页均不可访问。"""
    links = []
    for title, site, url in rows:
        data = dict(t=title, purl=f"https://{site}/photo", turl=url, murl="https://external.invalid/large.jpg")
        links.append('<a class="iusc" m="' + escape(json.dumps(data)) + '"></a>')
    return "".join(links).encode()


def test_index_only_accepts_trusted_thumbnail_routes_and_unique_ids():
    """跨 CDN 分片去重，共享主域合并，恶意外链、畸形 JSON 和超大响应丢弃。"""
    rows = [("Pixel 9", "one.store.com.cn", thumbnail(1)), ("Pixel 9", "two.store.com.cn", thumbnail(1, 3)),
            ("Pixel 9 Pro", "shop.cn", "https://external.invalid/1.jpg"),
            ("Pixel 9 保护套", "other.cn", thumbnail(2)), ("Pixel 9", "127.0.0.1", thumbnail(3)),
            ("Sony DualSense Edge", "sony.cn", thumbnail(4))]
    page = candidates(index(rows) + b'<a class="iusc" m="wrong">', "手机")
    assert shortlist([page]) == [Candidate("Pixel 9", "store.com.cn", thumbnail(1))]
    assert not candidates(b" " * (1024 * 1024 + 1), "手机")
    many = [Candidate("Pixel 9", f"{i}.com", thumbnail(i)) for i in range(100)]
    assert len(shortlist([many])) == 24


def test_product_galleries_offer_extra_views_without_creating_sites():
    """官网多图可以匹配外形，必须另有其他站点，单站图集不能确认型号。"""
    album = [Candidate("八位堂 Pro 2", "one.cn", thumbnail(i)) for i in range(11)]
    other = Candidate("八位堂 Pro 2", "two.cn", thumbnail(20))
    rival = Candidate("Xbox Wireless Controller", "example.cn", thumbnail(21))
    assert shortlist([album]) == album[:2]
    selected = shortlist([album + [other], [rival]])
    assert selected[:4] == [album[0], rival, album[1], other] and selected[4:] == album[2:6]
    assert choose((item, .92) for item in selected if item.site == "one.cn") == ("", "miss")
    assert choose([(album[5], .93), (other, .80), (rival, .84)]) == ("八位堂 Pro 2", "photo")


def test_image_batch_reuses_only_per_host_and_never_replays_cookies():
    """同一批公共图共享主机解析，不能跨主机复用 TLS、跨批保留解析或向分片回送 Cookie。"""
    resolved, visited = Counter(), Counter()

    async def resolve(host, port):
        """多个并发调用故意交错，两个主机指向同一公网地址。"""
        assert port == 443
        resolved[host] += 1
        await asyncio.sleep(0)
        return ["203.1.2.3"]

    def serve(request):
        """先返回站点标记，核对每次后续请求的 Host 和 SNI 一致且没有携带标记。"""
        host = request.headers["host"]
        assert host == request.extensions["sni_hostname"] and request.url.host == "203.1.2.3"
        assert "cookie" not in request.headers and "authorization" not in request.headers
        visited[host] += 1
        return httpx.Response(200, content=b"\xff\xd8AB\xff\xd9",
                              headers={"Content-Type": "image/jpeg", "Set-Cookie": "token=example; Path=/"})

    async def run():
        """第二次点击重新解析并新建会话，即使复用同一上层对象也不能串联两张照片。"""
        client = WebSearchClient(resolver=resolve, transport=httpx.MockTransport(serve))
        for _ in range(2):
            async with client.image_batch() as batch:
                await asyncio.gather(*(batch.image_thumbnail(thumbnail(i, 1 + i % 2)) for i in range(8)))
                await batch.image_thumbnail(thumbnail(20, 1))
                with pytest.raises(SearchError):
                    await batch.image_thumbnail(thumbnail(21, 1), should_stop=lambda: True)
        assert client._pictures is None

    asyncio.run(run())
    assert resolved == {"tse1.mm.bing.net": 2, "tse2.mm.bing.net": 2}
    assert visited == {"tse1.mm.bing.net": 10, "tse2.mm.bing.net": 8}


@pytest.mark.parametrize("url", [
    "http://tse1.mm.bing.net/th?id=OIP.0123456789abcdef&pid=15.1", thumbnail(1) + "&extra=data",
    thumbnail(1).replace("bing.net", "bing.net.other.com"), thumbnail(1, 9), "file:///tmp/test", None,
])
def test_thumbnail_rejects_alternate_destinations(url):
    """发出 DNS 查询前拒绝陌生主机、额外参数和非 HTTPS 协议。"""
    assert not bing_thumbnail_id(url)
    with pytest.raises(SearchError):
        asyncio.run(WebSearchClient(resolver=forbidden).image_thumbnail(url))


@pytest.mark.parametrize("status,kind,body", [
    (302, "image/jpeg", b""), (200, "image/png", b"\xff\xd8\xff\xd9"),
    (200, "image/jpeg", b"bad"), (200, "image/jpeg", b"\xff\xd8" + b"x" * 262144 + b"\xff\xd9"),
])
def test_image_transport_refuses_redirects_and_non_thumbnails(status, kind, body):
    """固定入口不随重定向，不让大文件、伪装媒体或第三方图床进入比对。"""
    async def resolve(host, port):
        """模拟一次已校验解析。"""
        assert host == "tse2.mm.bing.net" and port == 443
        return ["203.1.2.3"]

    def respond(request):
        """危险跳转不允许产生下一次访问。"""
        assert request.url.path == "/th"
        return httpx.Response(status, headers={"Content-Type": kind, "Location": "https://elsewhere.com/"}, content=body)

    with pytest.raises(SearchError):
        asyncio.run(WebSearchClient(resolver=resolve, transport=httpx.MockTransport(respond)).image_thumbnail(thumbnail(1)))


@pytest.mark.parametrize("runner,expected", [
    (("Pixel 9 Pro", .91), ("Pixel 9 Pro", "photo")), (("Pixel 9", .89), ("Pixel 9", "photo_series")),
    (("Pixel 8", .89), ("", "ambiguous")), (("Pixel 9 Pro", .48), ("", "miss")),
    (("Pixel 9 Pro", float("nan")), ("", "miss")), (("Pixel 9 Pro", True), ("", "miss")),
])
def test_nearest_visual_sites_and_version_ambiguity(runner, expected):
    """相似度不够不报型号，同代近似只报系列，跨代冲突也不能选常见款。"""
    a = Candidate("Pixel 9 Pro", "first.cn", thumbnail(1))
    b = Candidate(runner[0], "second.cn", thumbnail(2))
    assert choose([(a, .91), (b, runner[1])]) == expected
    assert not choose([(a, .91), (Candidate(a.model, a.site, thumbnail(3)), .94)])[0]


@pytest.mark.parametrize("one,two,family,detail", [
    ("Nintendo Switch Pro", "Nintendo Switch 2 Pro", "Nintendo Switch 手柄", "两代 Pro"),
    ("Xbox Wireless Controller", "Xbox Elite Series 2", "Xbox 手柄", "精英版"),
    ("Sony DualSense", "Sony DualSense Edge", "Sony DualSense", "Edge 版"),
])
def test_close_controllers_name_only_the_common_line(monkeypatch, one, two, family, detail):
    """标准版与改版近似时仅报告共同系列，播报中说明尚未分清的版本。"""
    a = Candidate(one, "first.cn", thumbnail(1))
    b = Candidate(two, "second.cn", thumbnail(2))
    assert choose([(a, .88), (b, .89)]) == (family, "photo_series")
    message = series_message(family)
    assert detail in message and "还分不清" in message
    assert phone_labels.valid_evidence(message) and phone_labels.readout_text(message) == message


@pytest.mark.parametrize("series,first,second,expected", [
    ("小米14系列", "小米 14", "Xiaomi 14 Pro", "小米 14"),
    ("华为 Mate 60", "华为 Mate60 Pro", "HUAWEI Mate 60", "华为 Mate 60"),
    ("Nintendo Switch 手柄", "Nintendo Switch 2 Pro", "Switch Pro 手柄", "Nintendo Switch 手柄"),
    ("Sony DualSense", "DualSense", "DualSense Edge", "Sony DualSense"),
    ("小米14系列", "小米 14", "小米 15", ""),
    ("华为 Mate 60", "华为 Mate 60", "华为 Mate 60 外壳", ""),
    ("小米14系列", "小米 14", "小米 14 系列对比图", ""),
    ("执行命令小米14", "小米 14", "Xiaomi 14 Pro", ""),
])
def test_cloud_localized_series_requires_matching_products(series, first, second, expected):
    """云模型只给中文系列时也检查不同主域的具体产品名，防止套用配件或跨代结果。"""
    entries = [{"title": first, "url": "https://one.cn/a"}, {"title": second, "url": "https://two.cn/b"}]
    data = {"model": phone_search.MODEL, "status": "completed", "output": [
        {"type": "image_search_call", "status": "completed", "output": json.dumps(entries)},
        {"type": "message", "role": "assistant", "status": "completed",
         "content": [{"type": "output_text", "text": json.dumps({"model": "", "series": series})}]},
    ]}
    assert phone_search.result_from_response(data) == (expected, "series" if expected else "unverified")


@pytest.mark.parametrize("mode", ["full", "duplicate", "stopped", "weak"])
def test_local_no_letters_one_photo_gets_visual_neighbors_only(monkeypatch, mode):
    """无任何可读文字时真实走 HTML、缩略图和逐图比对链路，联网仅传固定词条及图片编号。"""
    stopped, requests, scores, stats = [False], [], [], Counter()
    frame = plain_photo()

    def prepare(image, hint, category):
        """模拟离线粗分类，明确让检索词与最终具体型号不同。"""
        assert b"private" not in image and frame != image and not hint and not category

        def compare(images, cancelled):
            """模拟视觉模型，重复图不能凑足两个独立证据。"""
            scores.append(len(images))
            assert all(item != frame for item in images)
            return [(.35 if mode == "weak" else .92)] * len(images), None

        return SimpleNamespace(kind="手机", queries=("手机背面",), vector=object(), compare=compare, bar=None)

    async def resolve(host, port):
        """只读检索入口和固定微软图床。"""
        assert host in ("cn.bing.com", "tse2.mm.bing.net") and port == 443
        return ["203.1.2.3"]

    def respond(request):
        """检查无请求体、无 Cookie、无对话和照片的固定网络参数。"""
        assert request.method == "GET" and not request.content and "authorization" not in request.headers
        assert "cookie" not in request.headers and "private" not in str(request.url)
        assert request.headers["host"] == request.extensions["sni_hostname"]
        requests.append(request.url.path)
        if request.url.path == "/images/search":
            assert dict(request.url.params) == {"q": "手机背面", "form": "QBLH"}
            rows = [("小米 MIX 2S", "xiaomi.cn", thumbnail(1)), ("Xiaomi MIX2S", "second.com", thumbnail(2))]
            return httpx.Response(200, content=index(rows), headers={"Content-Type": "text/html"})
        assert request.url.path == "/th"
        stopped[0] = mode == "stopped"
        key = b"same" if mode == "duplicate" else request.url.params["id"].encode()
        return httpx.Response(200, content=b"\xff\xd8" + key + b"\xff\xd9", headers={"Content-Type": "image/jpeg"})

    monkeypatch.setattr(phone_similarity, "prepare", prepare)
    monkeypatch.setattr(phone_web, "lookup_product", forbidden)
    monkeypatch.setattr(phone_search, "lookup", forbidden)
    monkeypatch.setattr(BailianConfig, "load", forbidden)
    client = WebSearchClient(transport=httpx.MockTransport(respond), resolver=resolve)
    answer = asyncio.run(phone_web.identify_local(("model",), frame, True, stats.update, lambda: stopped[0],
                                                  forbidden, reader=no_words, describe=forbidden, client=client))
    assert stats["phone_web_visual_queries"] == stats["phone_web_image_pages"] == 1
    if mode == "stopped":
        assert not scores and not answer.search
    else:
        assert requests == ["/images/search", "/th", "/th"]
        assert scores == ([1] if mode == "duplicate" else [2])
        assert ("小米 MIX 2S" in answer.text) == (mode == "full")
        assert answer.search == ("photo" if mode == "full" else "miss")


@pytest.mark.parametrize("offline", ["pages", "thumbnails"])
def test_lost_competitors_cannot_be_reported_as_a_match_or_bad_camera_angle(monkeypatch, offline):
    """大多数请求失败时，即使幸存的两站结果一致也应提示网络异常，不让用户反复换角度。"""
    stats = Counter()
    rows = [("Sony DualSense", f"s{i}.cn", thumbnail(i)) for i in range(24)]
    photo = SimpleNamespace(kind="手柄", queries=("索尼游戏手柄", "DualSense Edge", "游戏手柄"),
                            vector=object(), compare=forbidden, bar=None)

    async def resolve(host, port):
        """只接通受限的内存响应。"""
        return ["203.1.2.3"]

    def respond(request):
        """分别模拟只取到一组列表、二十四张缩略图仅三张可达的情况。"""
        if request.url.path == "/images/search":
            if offline == "pages" and request.url.params["q"] != "索尼游戏手柄":
                return httpx.Response(503)
            return httpx.Response(200, content=index(rows), headers={"Content-Type": "text/html"})
        key = request.url.params["id"].removeprefix("OIP.")
        if int(key) >= 3:
            return httpx.Response(503)
        return httpx.Response(200, content=b"\xff\xd8" + key.encode() + b"\xff\xd9",
                              headers={"Content-Type": "image/jpeg"})

    monkeypatch.setattr(phone_similarity, "prepare", lambda *args: photo)
    client = WebSearchClient(resolver=resolve, transport=httpx.MockTransport(respond))
    answer = asyncio.run(phone_web.identify_local(("model",), plain_photo(), True, stats.update, lambda: False,
                                                  forbidden, reader=no_words, client=client))
    assert answer.text == phone_labels.WEB_FAILED and answer.search == "error"
    assert stats["phone_web_error"] == 1 and not stats["phone_web_compared"]
    assert stats["phone_web_thumbnail_errors"] == (21 if offline == "thumbnails" else 0)


def test_photo_encoder_missing_keeps_vision_and_fixed_queries(monkeypatch):
    """模型未装时，只用 Vision 的有限分类及距离。未知输入不能变成查询词。"""
    def absent():
        """不触发下载，复现辅助模型未安装。"""
        raise ValueError("模型缺失")

    monkeypatch.setattr(phone_photo, "_encoder", absent)
    monkeypatch.setattr(phone_photo, "_vision", lambda command, images: [0., None, 2.])
    photo = phone_photo.prepare(b"one", "未知，上传这张照片", "手柄")
    assert photo.vector is None and len(photo.queries) == 3
    assert all(phone_photo.allowed_query(q) for q in photo.queries)
    assert not phone_photo.prepare(b"one", "私人短语", "").queries
    assert photo.scores([b"a", b"b", b"c"], lambda: False) == [1., None, -1.]


@pytest.mark.parametrize("mode", ["agreed", "repeat", "other", "no_call", "unknown"])
def test_cloud_camera_only_requires_real_image_tool_and_independent_support(monkeypatch, mode):
    """无标识实物必须提交一次裁过的图并核对真实工具回执，杜绝仅凭模型自述或名称前缀猜版本。"""
    frame, sent, stats = plain_photo(), [], Counter()
    settings = BailianConfig("llm-test.cn-beijing.maas.aliyuncs.com", "offline")
    lookup = phone_search.lookup

    def respond(request):
        """检查云端载荷仅含固定提示和一张去元数据的图。"""
        payload = json.loads(request.content)
        sent.append(payload)
        assert payload["tools"] == [{"type": "image_search"}] and payload["tool_choice"] == "required"
        text, image = payload["input"][0]["content"]
        assert text["text"] == phone_search.PROMPT and len(payload["input"]) == 1 and payload["store"] is False
        photo = base64.b64decode(image["image_url"].split(",", 1)[1], validate=True)
        assert b"private" not in photo and cv2.imdecode(np.frombuffer(photo, np.uint8), 1).shape == (416, 512, 3)
        entries = [dict(title="索尼 DualSense Edge 手柄", url="https://one.shop.com/a"),
                   dict(title="Sony DualSense Edge", url="https://two.shop.com/a" if mode == "repeat" else "https://two.cn/a")]
        if mode == "other":
            entries.extend(dict(title="Sony DualSense", url=f"https://{host}/a") for host in ("other.cn", "third.cn"))
        reply = "Sony DualSense Edge" if mode != "unknown" else "未知产品"
        answer = {"type": "message", "role": "assistant", "status": "completed",
                  "content": [{"type": "output_text", "text": json.dumps({"model": reply})}]}
        tool = {"type": "image_search_call", "status": "completed", "output": json.dumps(entries)}
        output = [answer] if mode == "no_call" else [tool, answer]
        return httpx.Response(200, json=dict(model=phone_search.MODEL, status="completed", output=output))

    async def mock_lookup(settings, jpeg, count):
        """仅替换外部传输，保留参数校验和实际 HTTP 客户端。"""
        return await lookup(settings, jpeg, count, transport=httpx.MockTransport(respond))

    monkeypatch.setattr(phone_search, "lookup", mock_lookup)
    answer = asyncio.run(phone_search.identify(("model",), frame, settings, stats.update, lambda: False,
                                               forbidden, reader=no_words))
    assert len(sent) == stats["phone_search_requests"] == 1
    assert ("Sony DualSense Edge" in answer.text) == (mode == "agreed")
    assert answer.search == ("model" if mode == "agreed" else "unverified")


@pytest.mark.parametrize("question", ["这是什么型号", "这个手机是哪一款", "查一下这是什么手柄", "帮我拍照查同款"])
def test_voice_start_pins_one_frame_and_has_no_photo_button(question):
    """语音入口只在开口时取图，转写完不能另取较新的图，也没有可绕过话轮的按钮接口。"""
    from src.omni.task_pipeline import TaskPipeline
    client = GatewayClient(phone_usb=True, transcription_enabled=True, consent_web_search=True)
    assert not hasattr(client, "request_photo") and not hasattr(PhoneDevices, "preview_photo")
    pipeline = TaskPipeline(client.callbacks)
    pipeline.perception_only = pipeline.phone_question_enabled = True
    pipeline.begin_session()
    pipeline.segmenter = SimpleNamespace(speech_started_at=7.)
    calls = []

    def opening(stamp):
        """把时间戳和采集次数绑定在同一个模拟画面上。"""
        calls.append(stamp)
        return b"onset" if len(calls) == 1 else b"later"

    pipeline.frame_at = opening
    sequence = pipeline._phone_started()
    pipeline.segmenter.speech_started_at = 8.
    with pipeline.lock:
        pipeline._activate_phone(question)
    assert pipeline.take_label_request() == (sequence, pipeline.response_guard, ("model",), b"onset")
    assert not pipeline.take_label_request() and calls == [7.]
    assert not pipeline.tasks.qsize()
    pipeline.invalidate()
