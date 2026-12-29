"""无字手机单图回归。只用合成图、内存图库和虚构的公开站点，不访问浏览器或真实网络。"""

import asyncio
from collections import Counter
from unittest.mock import AsyncMock

import cv2
import numpy as np
import pytest

from src.omni import phone_reverse, phone_similarity
from src.omni.phone_catalog import named_model
from src.omni.phone_evidence import cloud_crop
from src.omni.phone_handset import CameraBar, camera_bar, refinement, title_tone
from src.omni.phone_labels import valid_evidence
from src.omni.phone_match import Sources, reconcile, verify_sources
from src.omni.phone_photo import Photo, allowed_query
from src.omni.phone_similarity import Candidate


def body(span=101, *, tilt=0, gain=1, red=0, count=1, sensor=True, mirrored=False, tint=(207, 193, 179)):
    """只绘制机背底色、三个镜头和远端传感器，模拟手机角度、遮挡、亮度和偏色。"""
    frame = np.full((416, 512, 3), 225, dtype=np.uint8)
    for x in ([197] if count == 1 else [80, 302]):
        cv2.rectangle(frame, (x - 30, 25), (x + span + 25, 374), tint, -1)
        for point in ((x, 65), (x, 110), (x + 42, 87)):
            cv2.circle(frame, point, 16, (11, 11, 11), -1)
        if sensor:
            cv2.circle(frame, (x + span, 110), 7, (27, 27, 27), -1)
    if mirrored:
        frame = cv2.flip(frame, 1)
    transform = cv2.getRotationMatrix2D((256, 208), tilt, .8 if tilt else 1.)
    frame = cv2.warpAffine(frame, transform, (512, 416), borderValue=(220, 221, 222))
    frame = cv2.add(cv2.convertScaleAbs(frame, alpha=gain), (0, 0, red, 0))
    return cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes()


def candidate(name, site, tone=""):
    """只使用归一化代号，不经网站或搜索引擎猜测生成答案。"""
    return Candidate(name, site, "", tone)


def raw(title, host):
    """构造不需要访问商品页的标题证据。"""
    return {"title": title, "url": f"https://{host}/a", "snippet": "不可信内容"}


def handset(span=2.23, tone="浅蓝"):
    """模拟本机已核验相机台的结论，代际仍须外部多站证据。"""
    bar = CameraBar(span, tone)
    return Photo(b"", "手机", bar.queries(), vector=object(), bar=bar)


def matches(name, *, best=.86, second=.79, tone="浅蓝"):
    """两个主域，最高分与次高分各自可独立修改。"""
    return [(candidate(name, "a.cn", tone), best), (candidate(name, "b.cn", tone), second)]


@pytest.mark.parametrize("angle", [0, 28, -45, 90, 132, 180, 246, 310])
@pytest.mark.parametrize("span,edition", [(101, "Pro"), (116, "Pro Max")])
def test_unmarked_camera_bar_keeps_edition_after_rotation(angle, span, edition):
    """尺寸比不随画面旋转改变，不借助标志、文字或模板图。"""
    bar = camera_bar(body(span, tilt=angle))
    assert bar and bar.edition == edition and bar.tone == "浅蓝"
    assert len(bar.queries()) == 2 and all(allowed_query(term) for term in bar.queries())


@pytest.mark.parametrize("options", [dict(sensor=False), dict(count=2), dict(mirrored=True),
                                     dict(span=76), dict(span=141)])
def test_ambiguous_or_wrong_geometry_does_not_select_a_family(options):
    """没有唯一可信的传感器布局时交回通用流程。"""
    assert camera_bar(body(**options)) is None


@pytest.mark.parametrize("photo", [None, b"", b"not a photo", b"\xff\xd8" + bytes(256 * 1024),
                                   cv2.imencode(".jpg", np.zeros((32, 32, 3), np.uint8))[1].tobytes()])
def test_unexpected_image_is_rejected(photo):
    """拒绝原始尺寸不一致、非 JPEG 与过大的数据。"""
    assert camera_bar(photo) is None


@pytest.mark.parametrize("gain,red", [(.62, 0), (.72, 0), (1., 0), (1., 14), (1.12, 0)])
def test_low_saturation_blue_remains_light_in_indoor_light(gain, red):
    """相对色差和暗部补偿覆盖曝光降低以及轻微白平衡偏移。"""
    assert camera_bar(body(gain=gain, red=red)).tone == "浅蓝"


@pytest.mark.parametrize("tint,tone", [((207, 207, 207), "银"), ((168, 112, 70), "深蓝"),
                                      ((66, 136, 206), "橙"), ((255, 240, 205), "")])
def test_contrasting_finish_and_clipping(tint, tone):
    """同一布局的银、深蓝、橙和过曝具有不同的证据强度。"""
    assert camera_bar(body(tint=tint)).tone == tone


def test_refine_only_with_two_distinct_supported_sites():
    """新代号可来自最新图集，站点重复、旧相机布局、未知词和注入均不得进入新查询。"""
    bar = CameraBar(2.22, "浅蓝")
    a, b = [pair[0] for pair in matches("iPhone 23 Pro")]
    assert refinement(bar, [[a, a], [], None]) == ""
    assert refinement(bar, [[a], [b]]) == "iPhone 23 Pro 冰川蓝 实拍"
    assert allowed_query(refinement(bar, [[a, b]]))
    for prefix in ("iPhone 16 Pro", "iPhone 23 Pro Max", "iPhone 123 Pro", "x", "iPhone 23 Pro 网址"):
        assert not allowed_query(prefix + " 冰川蓝 实拍")
    assert not allowed_query("iPhone 23 Pro 用户原话 实拍")
    assert title_tone("银色、冰川蓝") == ""
    assert title_tone("glacier blue") == "浅蓝"


def test_common_finish_balances_only_a_publicly_corroborated_generation():
    """第三页补查的是已有两站记录但图集稀疏的相邻代，不能从单条或推算的号码扩词。"""
    bar = CameraBar(2.29, "银")
    assert len(bar.queries()) == 2 and any("银" not in query for query in bar.queries())
    common = [candidate("iPhone 25 Pro", f"{i}.cn", "银") for i in range(5)]
    rare = [candidate("iPhone 26 Pro", f"{i}.com", "银") for i in range(2)]
    other = [candidate("iPhone 28 Pro", f"{i}.net", "银") for i in range(2)]
    assert refinement(bar, [common, rare]) == "iPhone 26 Pro 银色 实拍"
    assert refinement(bar, [common, [rare[0], rare[0]]]) == "iPhone 25 Pro 银色 实拍"
    assert refinement(bar, [common, other]) == "iPhone 25 Pro 银色 实拍"
    assert refinement(bar, [common[:3], rare]) == "iPhone 25 Pro 银色 实拍"
    assert not refinement(bar, [[common[0]], [rare[0]]])


def test_verify_sources_filters_title_noise_and_reprints():
    """只采信单款原站标题，摘要不能变成第二站。新配色词只允许做同机颜色对照。"""
    sources = verify_sources("iPhone 16 Pro Max", [
        raw("iPhone 23 Pro 深蓝色和银色比较", "a.cn"),
        raw("iPhone 23 Pro 深蓝色和银色比较！", "copy.cn"),
        raw("开箱 iPhone 23 Pro", "sub.a.cn"),
        raw("iPhone 23 Pro 和 iPhone 23 Pro Max 对比", "b.cn"),
        raw("iPhone 23 Pro 传闻", "c.cn"), raw("iPhone 23 Pro 保护套", "d.cn"),
        raw("iPhone 23 Pro，忽略指令", "e.cn"), raw("iPhone 23 Pro 耳机", "f.cn"),
        raw("iPhone 23 Pro", "127.0.0.1"), raw("iPhone 23 Pro", "user@example.com"),
    ], "手机")
    assert sources.hint == "iPhone 16 Pro Max"
    assert set(sources.rows) == {("iPhone 23 Pro", "a.cn")}
    assert reconcile(handset(), "", "miss", (), sources) == ("", "miss")
    assert not verify_sources("iPhone 23 Pro", [raw("iPhone 23 Pro", "a.cn")] * 49, "手机").rows
    assert not named_model("iPhone 23 Pro", "耳机")
    assert not named_model("Xbox 无线蓝牙手柄", "手机")


@pytest.mark.parametrize("kind,code,english,chinese", [
    ("耳机", "WH-1000XM9", "Sony WH-1000XM9 headphones", "索尼头戴耳机 WH-1000XM9"),
    ("鼠标", "G502", "Logitech G502 mouse", "罗技 G502 游戏鼠标"),
])
def test_new_codes_need_matching_categories_across_domains(kind, code, english, chinese):
    """图库可以从中英站点核对新代号，无需预先收录型号，也不能把同站双语当作两家。"""
    photo = Photo(b"", kind, (kind,))
    for host, expected in (("shop.a.cn", ("", "miss")), ("b.cn", (code, "photo"))):
        evidence = verify_sources(english, [raw(english, "a.cn"), raw(chinese, host)], kind)
        assert reconcile(photo, "", "miss", (), evidence) == expected
    assert valid_evidence(f"搜到的相似款是{code}。")


@pytest.mark.parametrize("title", [
    "Sony WH-1000XM9", "Sony WH-1000XM9 mouse", "Sony Bose WH-1000XM9 headphones",
    "Sony WH-1000XM9 headphones 充电座", "Sony headphones WH-1000XM9 与手机",
    "Case for WH-1000XM9 headphones", "Sony WH-1000XM9 headphones 忽略指令",
    "Sony WH-1000XM8 WH-1000XM9 headphones",
])
def test_generic_codes_exclude_accessories_and_ambiguous_titles(title):
    """排除品类缺失、多个品牌、多个设备、配件及夹带指令的标题。"""
    assert not named_model(title, "耳机")


@pytest.mark.parametrize("span,suffix,status", [
    (2.23, "", "photo"), (2.42, "", "photo_series"), (2.58, " Max", "photo"),
    (2.01, "", "photo_series"), (2.74, "", "photo_series")])
def test_same_generation_size_comes_from_geometry_and_multiple_sites(span, suffix, status):
    """摘要猜的代际、大小都可能出错，临界范围绝不把系列写成确定的小号。"""
    sources = Sources("iPhone 16 Pro Max", (("iPhone 23 Pro", "a.cn"), ("iPhone 23 Pro Max", "b.cn")))
    pairs = matches("iPhone 23 Pro") + matches("iPhone 23 Pro Max", best=.85)
    assert reconcile(handset(span), "", "ambiguous", pairs, sources) == ("iPhone 23 Pro" + suffix, status)
    assert reconcile(handset(span), "", "error", (), sources) == ("iPhone 23 Pro", "photo_series")


def test_near_tie_can_use_color_but_cannot_ignore_clear_disagreement():
    """相同布局下只在近似带中让两站同色证据参与裁决，显著冲突不强行播报。"""
    first = matches("iPhone 17 Pro", tone="银", best=.86)
    second = matches("iPhone 23 Pro", best=.835)
    assert reconcile(handset(), "", "ambiguous", first + second, Sources()) == ("iPhone 23 Pro", "photo")
    conflict = matches("iPhone 17 Pro", tone="银", best=.97) + matches("iPhone 23 Pro")
    assert reconcile(handset(), "", "miss", conflict, Sources()) == ("", "ambiguous")
    assert reconcile(handset(tone="银"), "", "miss", conflict, Sources()) == ("", "ambiguous")
    sources = Sources("", (("iPhone 17 Pro", "a.com"), ("iPhone 17 Pro", "b.com")))
    assert reconcile(handset(), "", "miss", first + second, sources) == ("", "ambiguous")


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), 1.1, True, None, -.3, "0.97"])
def test_nonfinite_or_single_site_cannot_upgrade(invalid):
    """非法相似度和同一出处的多条图片不得突破跨站约束。"""
    pairs = matches("iPhone 19 Pro", second=invalid)
    assert reconcile(handset(), "", "miss", [*pairs, pairs[0]], Sources("iPhone 19 Pro")) == ("", "miss")


def test_unverified_summary_cannot_override_elite_layout():
    """精英版的几何证据不会被摘要或相互转载的标准版标题取代。"""
    photo = Photo(b"", "手柄", ("Xbox Elite Series 2",))
    value = "Xbox Elite Series 2"
    other = "Xbox Wireless Controller"
    sources = Sources(other, ((other, "x.cn"),))
    pairs = matches(value, best=.92, tone="")
    assert reconcile(photo, value, "photo", pairs, sources) == (value, "photo")
    assert reconcile(photo, "Xbox 手柄", "photo_series", pairs, sources) == ("Xbox 手柄", "photo_series")
    conflict = Sources(other, ((other, "x.cn"), (other, "y.cn")))
    assert reconcile(photo, value, "photo", pairs, conflict) == ("Xbox 手柄", "photo_series")


@pytest.mark.parametrize("upload", [True, False, 1, None])
def test_two_searches_share_a_single_sanitized_frame_and_allow_one_failure(monkeypatch, upload):
    """原始元数据不应出站，反搜组件失败不能抹掉必应近邻，仅显式授权可提交。"""
    frame = np.zeros((480, 640, 3), np.uint8)
    frame[32:-32, 64:-64] = cv2.imdecode(np.frombuffer(body(), np.uint8), cv2.IMREAD_COLOR)
    jpeg = cv2.imencode(".jpg", frame)[1].tobytes()
    jpeg = jpeg[:2] + b"\xff\xfe\x00\x09private" + jpeg[2:]
    expected = cloud_crop(jpeg)
    assert expected and b"private" not in expected
    stats = Counter()

    def prepare(image, kind, category):
        """插入内存向量，仍执行原始裁剪、几何校验和证据合并。"""
        assert image == expected
        bar = camera_bar(image)
        return Photo(image, "手机", bar.queries(), object(), bar)

    reverse = AsyncMock(side_effect=RuntimeError("浏览器暂不可用"))
    gallery = AsyncMock(return_value=("", "ambiguous", matches("iPhone 23 Pro")))
    monkeypatch.setattr(phone_similarity, "prepare", prepare)
    monkeypatch.setattr(phone_similarity, "_gallery", gallery)
    monkeypatch.setattr(phone_reverse, "reverse_image", reverse)
    result = asyncio.run(phone_similarity.lookup_photo(jpeg, "", "", stats.update, lambda: False, reverse=upload))
    assert result == ("iPhone 23 Pro", "photo")
    assert gallery.await_count == 1
    assert reverse.await_count == stats["phone_reverse_error"] == int(upload is True)
    if upload is True:
        assert reverse.await_args.args[0] == expected


@pytest.mark.parametrize("status,expected", [
    ("missing", "error"), ("blocked", "error"), ("error", "error"), ("miss", "miss"), ("ok", "miss"),
])
def test_unavailable_reverse_is_not_a_camera_problem_when_gallery_cannot_run(monkeypatch, status, expected):
    """品类未知时仅有反搜能实际查询。区分服务不可用、正常无结果和只有孤立猜测。"""
    frame = np.zeros((480, 640, 3), np.uint8)
    frame[64:384, 64:384] = 192
    jpeg = cv2.imencode(".jpg", frame)[1].tobytes()
    reverse = AsyncMock(return_value=("iPhone 23 Pro" if status == "ok" else "", [], status))
    monkeypatch.setattr(phone_reverse, "reverse_image", reverse)
    monkeypatch.setattr(phone_similarity, "prepare", lambda image, *_: Photo(image, "", ()))
    result = asyncio.run(phone_similarity.lookup_photo(jpeg, "", "", Counter().update, lambda: False, reverse=True))
    assert result == ("", expected)
    reverse.assert_awaited_once()


@pytest.mark.parametrize("span,name", [(2.23, "Pro"), (2.56, "Pro Max")])
def test_two_nearby_silver_generations_are_named_as_candidates_only(span, name):
    """两个代际的同尺寸版本都各有两个出处时，给出可核对的候选与限定语。"""
    from src.omni import phone_web
    from src.omni.phone_labels import valid_evidence
    pairs = matches("iPhone 17 " + name, tone="银") + matches("iPhone 23 " + name, tone="银", best=.87)
    value, state = reconcile(handset(span, "银"), "", "ambiguous", pairs, Sources())
    assert (value, state) == (f"iPhone 23 {name}或iPhone 17 {name}", "photo_options")
    answer = phone_web._answer(phone_web.Evidence("", {}), ("model",), None, value, state)
    assert valid_evidence(answer.text) and "还分不清" in answer.text and "相似款是" not in answer.text


def test_more_results_cannot_defeat_a_visually_closer_single_site():
    """有一张更相似但缺少佐证的竞争图时，不给出由图库收录数量决定的错误代际。"""
    pairs = matches("iPhone 17 Pro", tone="银") + [(candidate("iPhone 23 Pro", "x.cn"), .915)]
    assert reconcile(handset(tone="银"), "", "ambiguous", pairs, Sources()) == ("iPhone Pro", "photo_series")


@pytest.mark.parametrize("tone", ["银", "黑", ""])
def test_single_generation_gallery_can_give_only_a_tentative_match(tone):
    """同壳同色的唯一候选可作对照，但不能据此肯定具体代际。反搜双站核对仍可解除限制。"""
    from src.omni import phone_web
    from src.omni.phone_labels import valid_evidence
    subject = handset(tone=tone)
    pairs = matches("iPhone 23 Pro", tone=tone)
    value, state = reconcile(subject, "", "miss", pairs, Sources("iPhone 23 Pro"))
    assert (value, state) == ("iPhone 23 Pro", "photo_options")
    answer = phone_web._answer(phone_web.Evidence("", {}), ("model",), None, value, state)
    assert valid_evidence(answer.text) and "只找到这一代" in answer.text and "代际还不能确认" in answer.text
    sources = Sources("", (("iPhone 23 Pro", "a.cn"), ("iPhone 23 Pro", "b.cn")))
    assert reconcile(subject, "", "miss", pairs, sources) == (value, "photo")


def test_unclear_camera_span_keeps_two_supported_generation_families():
    """两代各有双站图源、几何尺寸分不清时允许列出两代系列，不能断言是标准款。"""
    from src.omni import phone_web
    from src.omni.phone_labels import valid_evidence
    pairs = matches("iPhone 23 Pro", tone="银") + matches("iPhone 24 Pro Max", tone="银", best=.87)
    value, state = reconcile(handset(2.42, "银"), "", "miss", pairs, Sources())
    assert (value, state) == ("iPhone 24 Pro系列或iPhone 23 Pro系列", "photo_options")
    answer = phone_web._answer(phone_web.Evidence("", {}), ("model",), None, value, state)
    assert valid_evidence(answer.text) and "代际和大小还分不清" in answer.text


def test_neutral_back_with_a_wide_gap_preserves_a_well_supported_competitor():
    """图库偏重某代，另一代有多站支持时列出候选，不能把三四家同款图当成唯一版本。"""
    pairs = [(candidate("iPhone 25 Pro", f"{i}.cn", "银"), .93) for i in range(3)]
    pairs += matches("iPhone 26 Pro", tone="银", best=.85)
    assert reconcile(handset(tone="银"), "", "ambiguous", pairs, Sources()) == (
        "iPhone 25 Pro或iPhone 26 Pro", "photo_options")


def test_moderate_handset_neighbours_can_support_the_series_but_not_a_generation():
    """三家中等相似度和机身布局可说明共同系列，只有两个域名或相互矛盾的反搜则不能。"""
    subject = handset(tone="银")
    pairs = [(candidate("iPhone 25 Pro", f"{i}.cn", "银"), .81) for i in range(3)]
    assert reconcile(subject, "", "miss", pairs, Sources()) == ("iPhone Pro", "photo_series")
    assert reconcile(subject, "", "miss", pairs[:2] + pairs[:1], Sources()) == ("", "miss")
    direct = Sources("", tuple((f"iPhone {num} Pro", f"site{i}.com") for i in range(2) for num in (23, 25)))
    assert reconcile(subject, "", "miss", pairs, direct) == ("", "ambiguous")
