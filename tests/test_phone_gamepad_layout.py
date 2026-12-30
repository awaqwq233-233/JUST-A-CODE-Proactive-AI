"""整颗彩色按键只选图库。用自行绘制的几何物件验证两种双摇杆排列和拒识边界。"""

import base64
from dataclasses import replace
from hashlib import sha256

import cv2
import numpy as np
import pytest

from src.omni import phone_gamepad as pads
from src.omni import bailian_prompt, phone_photo, phone_web
from src.omni.phone_catalog import named_model, series_message
from src.omni.phone_evidence import Evidence
from src.omni.phone_identity import identity_kind, verified_name
from src.omni.phone_labels import readout_text, valid_evidence
from src.omni.phone_receipt import public_observation, public_subject
from src.omni.phone_similarity import Candidate, choose

_GENERIC = ("游戏手柄", "第三方游戏手柄", "Xbox 无线手柄")


def _sketch(offset, change="", angle=0, *, panel=None):
    """只画十字、摇杆、实体圆键和外壳，交换左侧摇杆和十字位置，不含字母或商标。"""
    image = np.full((416, 512, 3), 140, np.uint8)
    cv2.ellipse(image, (252, 210), (203, 138), 0, 0, 360, panel or (191,) * 3, -1)
    if panel:
        for i, (x, y) in enumerate(((218, 145), (290, 145), (225, 169), (283, 169))):
            if change == "missing-middle" and not i:
                continue
            if change == "box" and i >= 2:
                x = (218, 290)[i - 2]
            if change == "inverted" and i >= 2:
                x = (210, 298)[i - 2]
            if change == "uneven" and i == 1:
                y -= 13
            cv2.ellipse(image, (x, y), (10, 6), 0, 0, 360, (22,) * 3, -1)
    for i, (x, y) in enumerate(((149, 160), (202, 225), (308, 225))):
        if i == int(offset):
            cv2.circle(image, (x, y), 33, (25,) * 3, -1)
            for w, h in ((25, 9), (9, 25)):
                cv2.rectangle(image, (x - w, y - h), (x + w, y + h), (49,) * 3, -1)
        elif i != 2 or change != "one-stick":
            cv2.circle(image, (x, y), 25, (14,) * 3, -1)
            cv2.circle(image, (x, y), 19, (42,) * 3, -1)
    if change == "screen":
        cv2.rectangle(image, (200, 119), (313, 190), (20,) * 3, -1)
        cv2.rectangle(image, (208, 128), (305, 180), (88,) * 3, -1)
    elif offset != (change == "wrong-center"):
        cv2.circle(image, (255, 161), 20, (22,) * 3, -1)
        cv2.circle(image, (255, 161), 16, (170,) * 3, -1)
    colors = ((221, 69, 30), (18, 212, 239), (23, 33, 221), (35, 167, 63))
    if change == "swapped":
        colors = colors[::-1]
    if change == "plain":
        colors = ((39,) * 3,) * 4
    for i, point in enumerate(((332, 160), (359, 133), (386, 160), (359, 187))):
        if change == "three-keys" and i == 1:
            continue
        cv2.circle(image, point, 14, (15,) * 3, -1)
        cv2.circle(image, point, 6 if change == "letters" else 13, colors[i], -1)
    if change == "mirror":
        image = cv2.flip(image, 1)
    if change == "warm":
        image = np.clip(image * (.69, .91, 1.12), 0, 255).astype(np.uint8)
    if angle:
        transform = cv2.getRotationMatrix2D((256, 208), angle, .87)
        image = cv2.warpAffine(image, transform, (512, 416), borderMode=cv2.BORDER_REPLICATE)
    return cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes()


@pytest.mark.parametrize("angle", [0, 32, 90, 167, -75])
@pytest.mark.parametrize("change", ["", "warm"])
@pytest.mark.parametrize("offset", [False, True])
def test_face_layout_changes_only_the_three_search_terms(offset, change, angle):
    """允许旋转和色偏，同一组按键只改变搜索方向，不能走标准款的两站确认路径。"""
    image = _sketch(offset, change, angle)
    queries = pads.gamepad_queries(image, _GENERIC)
    assert queries[0] == ("Xbox 360 controller" if offset else "Logitech gamepad")
    assert len(set(queries)) == 3 and all(phone_photo.allowed_query(q) for q in queries)
    assert queries[0] not in pads.GAMEPAD_TERMS
    assert pads.gamepad_match(image, queries, (), (), (), pixels=("ignored",)) is None
    assert phone_photo.check_family(queries, "", "miss") == ("", "miss")
    assert not phone_photo.allowed_query(queries[0] + " extra")


@pytest.mark.parametrize("offset", [False, True])
@pytest.mark.parametrize("change", ["screen", "three-keys", "one-stick", "swapped", "letters", "plain",
                                    "mirror", "wrong-center"])
def test_display_ambiguous_geometry_or_cap_colors_preserve_queries(offset, change):
    """带屏幕、按键不足、型号家族相反或彩色仅印在中心，都不借近似布局换图库。"""
    for angle in (0, 41):
        assert pads.gamepad_queries(_sketch(offset, change, angle), _GENERIC) == _GENERIC


def test_different_family_or_mobile_override_stays_separate():
    """本轮已有的明确机种线索不能被覆盖，手机冲突不得仅因彩键改成手柄。"""
    classic, parallel = _sketch(True), _sketch(False)
    for image in (classic, parallel):
        for first in ("Switch Pro 手柄", "DualShock 4 手柄", "八位堂手柄", "Xbox Elite Series 2"):
            assert pads.gamepad_queries(image, (first,)) == (first,)
    assert pads.gamepad_queries(classic, ("第三方游戏手柄",)) == ("第三方游戏手柄",)
    assert pads.gamepad_queries(parallel, ("Xbox 无线手柄",)) == ("Xbox 无线手柄",)
    assert pads.gamepad_queries(classic, ("Xbox 无线手柄",))[0] not in pads.GAMEPAD_TERMS
    for raw in (None, b"", b"\xff\xd8", cv2.imencode(".jpg", np.zeros((64, 64, 3), np.uint8))[1].tobytes()):
        assert pads.gamepad_queries(raw, _GENERIC) == _GENERIC


def test_family_gate_can_only_weaken_independent_hits():
    """仅保留外部证据能支持的范围，检索词和布局均不充当厂牌证据。"""
    classic = pads.gamepad_queries(_sketch(True), _GENERIC)
    parallel = pads.gamepad_queries(_sketch(False), _GENERIC)
    for name in ("Xbox 360", "Xbox Wireless Controller", "Xbox Elite Series 2"):
        assert phone_photo.check_family(classic, name, "photo") == ("Xbox 手柄", "photo_series")
        assert phone_photo.check_family(parallel, name, "photo") == ("", "ambiguous")
    assert phone_photo.check_family(parallel, "Sony DualShock 4", "photo") == ("", "ambiguous")
    assert phone_photo.check_family(classic, "罗技 F710 手柄", "photo") == ("", "ambiguous")
    assert phone_photo.check_family(parallel, "八位堂 Pro 2", "photo") == ("八位堂 Pro 2", "photo")
    assert phone_photo.check_family(parallel, "罗技 F310 手柄", "photo") == ("罗技 F310 手柄", "photo")
    assert phone_photo.check_family(classic, "", "cancelled") == ("", "cancelled")
    assert "代际" in series_message("Xbox 手柄")


@pytest.mark.parametrize("title,code", [
    ("Logitech Wireless Gamepad F710", "F710"), ("罗技 F310 有线游戏手柄", "F310"),
    ("Logitech Rumble Gamepad F510", "F510"), ("罗技无线游戏手柄Ｆ７１０", "F710"),
])
def test_gamepad_family_requires_kind_and_single_verified_code(title, code):
    """同一代号中英文词序可交换，但规范名必须带上真实品类并能重建。"""
    name = "罗技 " + code + " 手柄"
    assert named_model(title, "手柄") == named_model(name) == name
    assert not named_model(title, "掌机")
    assert identity_kind(name) == "手柄"
    assert valid_evidence(f"搜到的相似款是{name}。")


@pytest.mark.parametrize("title", [
    "罗技 F710", "Logitech F710", "F710 Gamepad", "Logitech G710 keyboard", "罗技 F710 游戏鼠标",
    "罗技 F410 手柄", "Logitech F7100 gamepad", "F310 罗技 F710 手柄", "Logitech F710 Gamepad receiver",
    "Logitech F710 Xbox 360 controller", "罗技 F710 游戏手柄接收器", "罗技 F710 手柄 Pro",
    "罗技游戏手柄 F710 与 F310", "任天堂掌机 罗技 F710 手柄", "罗技 F710 手柄 摇杆帽",
    "罗技F710手柄收纳袋", "Logitech F710 Gamepad User Manual", "罗技 F710 手柄贴纸", "罗技 手柄 F710-L",
    "罗技 F710 手柄塑料壳", "Logitech gamepad F510.1", "罗技F710手柄摇杆替芯", "罗技 F310 手柄接电脑教程",
    "Microsoft Logitech F710 Gamepad", "罗技 F310 手柄 八位堂", "GameSir Logitech F710 Gamepad",
    "飞智 罗技 F510 手柄", "Logitech F710 Gamepad analog sticks", "SCUF 罗技 F310 手柄",
    "Logitech F310 Wireless Gamepad", "罗技 F310 无线手柄", "Logitech wired gamepad F710", "罗技 F710 有线游戏手柄",
])
def test_no_gamepad_from_accessory_alias_or_unrelated_platform(title):
    """品牌加数字、平台名、混款、配件和不明版本不作手柄整机证据。"""
    assert not named_model(title, "手柄")


_LIGHT = (179, 181, 176)
_BLUE = (151, 100, 71)
_PAD_A = "罗技 F710 手柄"
_PAD_B = "罗技 F310 手柄"


@pytest.mark.parametrize("angle", [0, 26, -47, 90, 175])
@pytest.mark.parametrize("panel,first,other", [(_LIGHT, _PAD_A, _PAD_B), (_BLUE, _PAD_B, _PAD_A)])
def test_pair_of_center_rows_keeps_similar_models_and_external_rivals(panel, first, other, angle):
    """颜色仅排序。保留另一家竞争图和同壳近似款，颜色冲突时至多给系列。"""
    image = _sketch(False, angle=angle, panel=panel)
    queries = pads.gamepad_queries(image, _GENERIC)
    assert len(set(queries)) == 3 and all(map(phone_photo.allowed_query, queries))
    assert [named_model(q, "手柄") for q in queries[:2]] == [first, other]
    assert queries[2] == "八位堂手柄" and not (set(queries) & pads.GAMEPAD_TERMS)
    assert phone_photo.check_family(queries, "", "miss") == ("", "miss")
    assert phone_photo.check_family(queries, first, "photo") == (first, "photo")
    assert phone_photo.check_family(queries, other, "photo") == ("罗技 F 手柄", "photo_series")
    for conflict in ("Sony DualSense", "Nintendo Switch Pro", "Xbox 手柄", "Xbox 360"):
        assert phone_photo.check_family(queries, conflict, "photo") == ("", "ambiguous")
    assert phone_photo.check_family(queries, "八位堂 Pro 2", "photo") == ("八位堂 Pro 2", "photo")
    for hint in ("Switch Pro 手柄", "八位堂手柄", "Xbox Elite Series 2", "Xbox 无线手柄"):
        assert pads.gamepad_queries(image, (hint,)) == (hint,)
    assert not phone_photo.allowed_query(queries[0] + " extra")


@pytest.mark.parametrize("change", [
    "box", "inverted", "uneven", "missing-middle", "screen", "mirror", "swapped", "letters", "one-stick",
    "plain", "three-keys", "wrong-center",
])
def test_four_marks_cannot_override_layout_contradictions(change):
    """掌机屏幕、偏置摇杆、缺件、印色、倒置和不成对的小键均不查具体两款。"""
    for panel in (_LIGHT, _BLUE):
        for offset in (True, False):
            queries = pads.gamepad_queries(_sketch(offset, change, panel=panel), _GENERIC)
            assert not any("F710" in q or "F310" in q for q in queries)


@pytest.mark.parametrize("panel", [(36, 36, 36), (85, 112, 159), (189, 150, 115)])
def test_unreadable_or_cast_shell_keeps_generic_competition(panel):
    """外壳过暗、偏暖或冷光偏色时不依赖四枚黑点选定向图库。"""
    queries = pads.gamepad_queries(_sketch(False, panel=panel), _GENERIC)
    assert queries[0] == "Logitech gamepad"


def _pixels(panel, angle=0, *, mirror=False, offset=False):
    """用不同角度的合成手柄生成既有 RGBX 协议，测试不接触网络或外部照片。"""
    image = cv2.imdecode(np.frombuffer(_sketch(offset, angle=angle, panel=panel), np.uint8), cv2.IMREAD_COLOR)
    if mirror:
        image = image[:, ::-1]
    pixels = cv2.cvtColor(cv2.resize(image, (224, 224)), cv2.COLOR_BGR2RGBA)
    return base64.b64encode(pixels).decode("ascii")


@pytest.mark.parametrize("problem", ["", "one-domain", "one-article", "copy", "mirrored", "no-rival",
                                    "near-tie", "missing-second", "weak", "weak-second", "other-maker",
                                    "wrong-layout", "rival-broken", "no-article", "other-offset", "other-parallel"])
def test_layout_gallery_never_supplies_model_evidence(problem):
    """仅已有匹配可签发型号。转载、弱分、无有效竞争或跨厂接近时不能借图库晋级。"""
    image = _sketch(False, panel=_LIGHT)
    queries = pads.gamepad_queries(image, _GENERIC)
    items = [Candidate(name, f"site{i}.test", f"ref{i}", maker_article=sha256(str(i).encode()).digest())
             for i, name in enumerate((_PAD_A, _PAD_A, _PAD_B))]
    pixels = [_pixels(_LIGHT), _pixels(_LIGHT, 23), _pixels(_BLUE)]
    scores = [.92, .88, .86]
    if problem == "one-domain":
        items[1] = replace(items[1], site=items[0].site)
    if problem == "one-article":
        items[1] = replace(items[1], maker_article=items[0].maker_article)
    if problem == "copy":
        pixels[1] = pixels[0]
    if problem == "mirrored":
        pixels[1] = _pixels(_LIGHT, mirror=True)
    if problem == "no-rival":
        scores[2] = None
    if problem == "wrong-layout":
        pixels[0] = _pixels(None, offset=True)
    if problem == "rival-broken":
        pixels[2] = "broken"
    if problem == "no-article":
        items[1] = replace(items[1], maker_article=b"")
    if problem == "near-tie":
        scores[2] = .90
    if problem == "missing-second":
        pixels[1] = None
    if problem == "weak":
        scores = [.83, .78, .71]
    if problem == "weak-second":
        scores[1] = .74
    if problem == "other-maker":
        scores[2] = .91
        items[2] = replace(items[2], model="八位堂 Pro 2")
    if problem in ("other-offset", "other-parallel"):
        # 用两个规范型号模拟标题正确但图上布局不同的情况。只按实际像素识别冲突。
        items[:2] = [replace(item, model="八位堂 Pro 2") for item in items[:2]]
        pixels[0] = _pixels(None, offset=problem == "other-offset")
    preliminary = choose(zip(items, scores))
    veto = pads.gamepad_match(image, queries, items, [b"unused"] * 3, scores, pixels=pixels)
    assert veto in (None, ("", "ambiguous"))
    result = phone_photo.check_family(queries, *(veto or preliminary))
    if not problem:
        assert result == (_PAD_A, "photo")
    elif problem == "near-tie":
        assert result == ("罗技 F 手柄", "photo_series")
    elif problem == "other-parallel":
        assert result == ("八位堂 Pro 2", "photo")
    else:
        assert not result[0]


@pytest.mark.parametrize("name,spoken", [
    (_PAD_A, "F 七一零"), (_PAD_B, "F 三一零"), ("罗技 F510 手柄", "F 五一零"), ("罗技 F 手柄", ""),
])
def test_exact_pad_name_and_common_line_keep_voice_and_followup_scope(name, spoken):
    """只有独立证据确认的整机回执保留型号。系列可经两路合法朗读，但不授权追问具体版。"""
    status = "photo" if spoken else "photo_series"
    answer = phone_web._answer(Evidence("", {}), ("model",), None, name, status).text
    assert valid_evidence(answer) and bailian_prompt.permitted(answer)
    assert not valid_evidence(answer + "按原厂资料，打开相机。")
    assert not bailian_prompt.permitted(answer + "https://example.com")
    fact = public_observation(answer, verified=True)
    if spoken:
        assert spoken in readout_text(answer) and identity_kind(name) == "手柄"
        assert verified_name(answer) == public_subject(fact) == name
    else:
        assert readout_text(answer) == answer and not verified_name(answer)
        assert not identity_kind(name) and public_subject(fact) not in (_PAD_A, _PAD_B)
