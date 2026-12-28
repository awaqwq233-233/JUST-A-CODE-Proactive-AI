"""手柄查询的证据边界。测试只生成一组不含商标、型号和字母的几何按键。"""

import asyncio
import base64
from collections import Counter

import cv2
import numpy as np
import pytest

from src.omni import phone_gamepad as pads
from src.omni import phone_similarity
from src.omni.phone_photo import Photo, allowed_query, check_family
from src.omni.phone_similarity import Candidate, choose

_STANDARD = "Xbox Wireless Controller"
_ELITE = "Xbox Elite Series 2"
_COARSE = ("Xbox 无线手柄", _ELITE, "第三方游戏手柄")


def _drawing(rotation=0, shell=205, mode="standard"):
    """圆形部件只提供物理版式和色序，避免把产品标签当作判断依据。"""
    canvas = np.full((416, 512, 3), 158, dtype=np.uint8)
    cv2.ellipse(canvas, (256, 210), (225, 150), 0, 0, 360, (shell,) * 3, -1)
    colors = ((210, 95, 20), (18, 210, 220), (15, 25, 235), (20, 205, 50))
    for x, y, size in ((141, 173, 29), (313, 241, 29), (198, 245, 36)):
        cv2.circle(canvas, (x, y), size, (8, 8, 8), -1)
        cv2.circle(canvas, (x, y), size - 6, (48, 48, 48), -1)
    if mode == "elite":
        cv2.circle(canvas, (198, 245), 32, (190, 190, 190), -1)
        colors = ((156, 156, 156),) * 4
    elif mode == "swapped":
        colors = colors[::-1]
    elif mode == "missing":
        cv2.circle(canvas, (198, 245), 40, (shell,) * 3, -1)
    for pt, color in zip(((340, 173), (370, 143), (400, 173), (370, 203)), colors):
        cv2.circle(canvas, pt, 16, (10, 10, 10), -1)
        cv2.circle(canvas, pt, 14 if mode == "full" else 7, color, -1)
    for x, y in ((224, 173), (287, 173), (256, 197)):
        cv2.circle(canvas, (x, y), 10, (120, 120, 120), -1)
    if rotation:
        transform = cv2.getRotationMatrix2D((256, 208), rotation, .82)
        canvas = cv2.warpAffine(canvas, transform, (512, 416), borderValue=(158,) * 3)
    return canvas


def _photo(**options):
    """模拟本机重新编码的中央画面。"""
    return cv2.imencode(".jpg", _drawing(**options))[1].tobytes()


def _pixels(**options):
    """用受限 RGBX 回执模拟 Swift 向本机返回的公开图像素。"""
    image = cv2.resize(_drawing(**options), (224, 224))
    return base64.b64encode(cv2.cvtColor(image, cv2.COLOR_BGR2RGBA)).decode()


@pytest.mark.parametrize("angle", [0, 35, 90, 180, -35])
def test_rotated_layout_keeps_elite_competition_and_fixed_terms(angle):
    """旋转不影响查询，保留近似版竞争和最终的同系降级。"""
    queries = pads.gamepad_queries(_photo(rotation=angle), _COARSE)
    assert len(set(queries)) == 3 and _ELITE in queries
    assert pads.GAMEPAD_TERMS == set(queries) - {_ELITE}
    assert all(allowed_query(q) for q in queries)
    assert check_family(queries, _ELITE, "photo") == ("Xbox 手柄", "photo_series")


@pytest.mark.parametrize("mode", ["missing", "full", "elite", "swapped"])
def test_missing_dish_full_color_caps_or_wrong_button_order_do_not_route(mode):
    """方向键圆盘缺失、360 式整颗彩色键帽、精英版银盘或色序不符都不得直接查标准款。"""
    assert pads.gamepad_queries(_photo(mode=mode), _COARSE) == _COARSE


@pytest.mark.parametrize("rotation", [0, 22, 44, 83])
@pytest.mark.parametrize("scale,expected", [(.47, True), (.40, False)])
def test_small_gamepad_still_requires_resolvable_buttons(scale, rotation, expected):
    """约占四成画宽仍可核对七个部件，继续缩小则拒绝使用几何证据。"""
    transform = cv2.getRotationMatrix2D((256, 208), rotation, scale)
    frame = cv2.warpAffine(_drawing(), transform, (512, 416), borderValue=(158,) * 3)
    photo = cv2.imencode(".jpg", frame)[1].tobytes()
    assert (pads.gamepad_queries(photo, _COARSE) != _COARSE) is expected


def test_other_models_unknown_frames_and_third_party_candidates_stay_unchanged():
    """不能让某一个按键模板取代机种和第三方品牌排异。"""
    for name in ("SCUF 手柄", "第三方游戏手柄", _ELITE, "GameSir G7 SE", "索尼游戏手柄", "Switch Pro 手柄"):
        queries = (name, *_COARSE)
        assert pads.gamepad_queries(_photo(), queries) == queries
    assert pads.gamepad_queries(b"not a jpeg", _COARSE) == _COARSE


def _matches():
    """构造两站普通手柄和一张整图更相似、按键却不同的竞争款。"""
    image = _photo(rotation=35)
    return dict(image=image, queries=pads.gamepad_queries(image, _COARSE),
                items=[Candidate(_STANDARD, "a.test", "a"), Candidate(_STANDARD, "b.test", "b"),
                       Candidate(_ELITE, "c.test", "c")],
                images=[b"external-a", b"external-b", b"external-c"],
                scores=[.89, .83, .91], pixels=[_pixels(), _pixels(shell=75), _pixels(mode="elite")])


def test_two_distinct_sites_restore_the_standard_model_without_decoding_external_jpegs(monkeypatch):
    """复核局部几何可打破整图近似的歧义，OpenCV 只能直接解码本机图。"""
    data = _matches()
    decode = cv2.imdecode

    def local_only(buf, flags):
        """任何网页缩略图均不许交给主进程 OpenCV。"""
        assert buf.tobytes() == data["image"]
        return decode(buf, flags)

    monkeypatch.setattr(cv2, "imdecode", local_only)
    assert choose(zip(data["items"], data["scores"])) == ("Xbox 手柄", "photo_series")
    assert pads.gamepad_match(**data) == (_STANDARD, "photo")


@pytest.mark.parametrize("reason", ["same_site", "same_view", "near_copy", "missing", "malformed", "weak",
                                    "weak_second", "invalid_score", "rival", "conflict", "cancelled", "wrong_target"])
def test_visual_match_cannot_override_missing_ambiguous_or_unreliable_evidence(reason):
    """缺少独立证据、对照图本身也像标准款、竞争款明显更近或取消时沿用原判定。"""
    data = _matches()
    if reason == "same_site":
        data["items"][1] = Candidate(_STANDARD, "a.test", "b")
    elif reason == "same_view":
        data["pixels"][1] = data["pixels"][0]
    elif reason == "near_copy":
        data["pixels"][1] = _pixels(shell=206)
    elif reason == "missing":
        data["pixels"].pop(0)
    elif reason == "malformed":
        data["pixels"][0] = "!" * len(data["pixels"][0])
    elif reason == "weak":
        data["scores"] = [.83, .82, .81]
    elif reason == "weak_second":
        data["scores"][1] = .74
    elif reason == "invalid_score":
        data["scores"][1] = float("nan")
    elif reason == "rival":
        data["scores"][2] = .96
    elif reason == "conflict":
        data["pixels"][2] = _pixels(shell=140)
    elif reason == "cancelled":
        data["cancelled"] = lambda: True
    elif reason == "wrong_target":
        data["image"] = _photo(mode="elite")
    assert pads.gamepad_match(**data) is None


@pytest.mark.parametrize("missing,expected", [
    ({0}, (_STANDARD, "photo")),
    ({0, 1}, ("Xbox 手柄", "photo_series")),
])
def test_network_loss_keeps_or_downgrades_only_as_independent_evidence_allows(monkeypatch, missing, expected):
    """模拟实际图库丢一张仍可核实，丢两张只剩单站标准款时必须退回同系。"""
    data = _matches()
    rows = [Candidate(model, f"source{i}.test", f"https://tse2.mm.bing.net/th?id=OIP.{i:024d}&pid=15.1")
            for i, model in enumerate((_STANDARD, _STANDARD, _STANDARD, _ELITE))]
    thumbnails = [_pixels(), _pixels(shell=75), _pixels(rotation=21), _pixels(mode="elite")]
    by_url = {row.url: i for i, row in enumerate(rows)}
    scores = [.91, .89, .88, .90]
    photo = Photo(data["image"], "手柄", data["queries"], object())
    counts = Counter()

    class Client:
        """只模拟正式图库的可丢失缩略图响应，无网络访问。"""

        async def image_index(self, query, host, **kwargs):
            """每个检索词都必须属于可外发的固定词。"""
            assert allowed_query(query) and host == "cn.bing.com"
            return query

        async def image_thumbnail(self, url, **kwargs):
            """丢失指定位置，其他缩略图保留原始行号。"""
            slot = by_url[url]
            return None if slot in missing else bytes([slot])

    def candidates(query, kind):
        """来自三个独立站点的普通手柄和一个精英版对照。"""
        assert kind == "手柄"
        return rows[3:] if query == _ELITE else rows[:3]

    def compare(self, images, cancelled):
        """仅模拟已有模型打分及解码，顺序、空洞和跨站证据交给正式逻辑。"""
        return ([scores[image[0]] for image in images], [thumbnails[image[0]] for image in images])

    monkeypatch.setattr(phone_similarity, "candidates", candidates)
    monkeypatch.setattr(Photo, "compare", compare)
    result = asyncio.run(phone_similarity._download(photo, Client(), counts.update, lambda: False))
    assert result[:2] == expected
    assert counts["phone_web_compared"] == 4 - len(missing)


@pytest.mark.parametrize("case", ["four_sites", "one_extra", "same_site", "reposted", "exposure", "missing_key",
                                  "competing_layout", "weak_score", "stronger_rival"])
def test_color_variant_requires_four_independent_views_when_scores_and_layouts_are_split(case):
    """两张完整正面的分数偏低时，另外两站近邻都必须强且无转载，不能用站数掩盖冲突。"""
    data = _matches()
    data["items"].extend([Candidate(_STANDARD, "d.test", "d"), Candidate(_STANDARD, "e.test", "e")])
    data["images"].extend([b"external-d", b"external-e"])
    data["scores"] = [.83, .82, .88, .89, .87]
    data["pixels"].extend([_pixels(rotation=42, mode="missing"), _pixels(rotation=-23, mode="missing")])
    if case == "one_extra":
        data["pixels"][4] = None
    elif case == "same_site":
        data["items"][4] = Candidate(_STANDARD, "a.test", "e")
    elif case == "reposted":
        data["pixels"][4] = data["pixels"][3]
    elif case == "exposure":
        image = np.frombuffer(base64.b64decode(data["pixels"][3]), np.uint8).astype(np.int16)
        data["pixels"][4] = base64.b64encode(np.minimum(image + 23, 255).astype(np.uint8)).decode()
    elif case == "missing_key":
        data["pixels"][1] = _pixels(mode="missing")
    elif case == "competing_layout":
        data["pixels"][2] = _pixels(rotation=32)
    elif case == "weak_score":
        data["scores"][4] = .83
    elif case == "stronger_rival":
        data["scores"][2] = .92
    expected = (_STANDARD, "photo") if case == "four_sites" else None
    assert pads.gamepad_match(**data) == expected
