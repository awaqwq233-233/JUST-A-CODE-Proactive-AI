"""用独立画出的圆片和缝扣核对同帧匹配，无需外部照片、模型或网络。"""

import math

import numpy as np
import pytest

from src.omni.phone_token_match import token_match_answer, valid_token_match, wants_token_match


cv = pytest.importorskip("cv2")
SAMPLE = "样板上的圆片什么颜色，几个点？其他有几片和它完全一样？"
SEWN = "布上缝的扣子什么颜色、几个眼？旁边散着的有几颗跟它一模一样？"
COLORS = {"红": (45, 45, 210), "蓝": (211, 94, 45), "绿": (62, 195, 55),
          "紫": (210, 49, 159), "橙": (42, 132, 235), "黄": (43, 223, 233)}
PAPER = (181, 194, 230)
BASE = (233, 209, 173)
ORIGINS = ((512, 221), (96, 109), (260, 152), (115, 290), (296, 366))


def _jpeg(image, quality=93):
    """只编码测试在内存中生成的画面。"""
    return cv.imencode(".jpg", image, [cv.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()


def _piece(image, center, radius, color, number, angle=0, sewn=False, spread=.26):
    """按自选角度绘制圆片与点阵，孔间连线的条数独立于孔数。"""
    x, y = center
    cv.circle(image, center, radius, COLORS.get(color, color), -1, cv.LINE_AA)
    if number == 1:
        pattern = [(0, 0)]
    elif number == 2:
        pattern = [(-1, 0), (1, 0)]
    elif number == 3:
        pattern = [(-1, -1), (0, 0), (1, 1)]
    elif number == 6:
        pattern = [(i, j) for j in (-1.3, 0, 1.3) for i in (-1, 1)]
    else:
        pattern = [(i, j) for j in (-1, 1) for i in (-1, 1)]
        if number == 5:
            pattern += [(0, 0)]
    points = []
    a, b = radius * spread * math.cos(angle), radius * spread * math.sin(angle)
    for i, j in pattern:
        point = (round(x + i*a - j*b), round(y + i*b + j*a))
        cv.circle(image, point, round(.105 * radius), (17, 22, 19), -1, cv.LINE_AA)
        points.append(point)
    if sewn:
        for start, end in zip(points[::2], points[1::2]):
            cv.line(image, start, end, (250, 250, 250), 1, cv.LINE_AA)


def _scene(color="绿", number=4, radius=40, sewn=False, panel=True, origins=ORIGINS,
           other=None, duplicate=False, spread=.26):
    """右边单独一枚有衬底，散件位置、数量、款式和参照位置均可替换。"""
    image = np.full((480, 640, 3), BASE, np.uint8)
    if panel:
        cv.rectangle(image, (406, 67), (614, 392), PAPER, -1)
    if duplicate:
        cv.circle(image, origins[1], round(1.68*radius), PAPER, -1)
    alt = "黄" if color == "蓝" else "蓝"
    other = other or [(color, number), (alt, number), (color, 1 if number > 1 else 2), (color, number)]
    for i, (origin, (hue, dots)) in enumerate(zip(origins, [(color, number)] + other)):
        _piece(image, origin, radius, hue, dots, i * .41 + .25, sewn and i == 0,
               spread if i == 1 else .26)
    return image


@pytest.mark.parametrize("color,number,radius", [
    ("红", 1, 34), ("绿", 2, 40), ("蓝", 3, 44), ("橙", 4, 39), ("黄", 5, 47), ("紫", 6, 43)])
def test_mixed_dots(color, number, radius):
    """同色不同点、同点不同色均排除，相同点阵旋转仍能匹配。"""
    image = _scene(color, number, radius)
    expected = f"参照件是{color}色，有{number}个点，其余有2片和它相同。"
    assert token_match_answer(_jpeg(image), SAMPLE) == expected
    assert valid_token_match(expected, SAMPLE)


@pytest.mark.parametrize("color,number", [("蓝", 2), ("红", 4), ("绿", 4)])
def test_stitches_not_holes(color, number):
    """要求缝线时同时核对参照位置、每对缝线连接的孔及参照件外同款数。"""
    image = _scene(color, number, 43, sewn=True)
    expected = f"参照件是{color}色，有{number}个眼，其余有2颗和它相同。"
    assert token_match_answer(_jpeg(image), SEWN) == expected
    assert valid_token_match(expected, SEWN)


@pytest.mark.parametrize("count", [0, 1, 3, 4])
def test_move_backing_and_change_matches(count):
    """翻转位置并改变实际相同的数目，问句方位必须与底板位置一致。"""
    image = cv.flip(_scene(other=[("绿", 4)]*count + [("蓝", 4)]*(4-count)), 1)
    left = "左边" + SAMPLE
    assert token_match_answer(_jpeg(image), left) == f"参照件是绿色，有4个点，其余有{count}片和它相同。"
    assert not token_match_answer(_jpeg(image), "右侧" + SAMPLE)


def test_independent_layout():
    """更换为上下分组、不同物件总数和量词，参照件改放在最下方。"""
    image = np.full((480, 640, 3), (211, 210, 220), np.uint8)
    cv.rectangle(image, (175, 286), (440, 454), (159, 202, 168), -1)
    for i, origin in enumerate(((304, 366), (102, 115), (228, 163), (377, 126),
                                (497, 77), (554, 198))):
        _piece(image, origin, 34, "绿" if i % 2 else "红", 2 if i != 4 else 4, i*.21)
    question = "下面样品 什么颜色几个孔 剩下有几枚一样"
    assert token_match_answer(_jpeg(image, 86), question) == "参照件是红色，有2个孔，其余有1枚和它相同。"
    assert not token_match_answer(_jpeg(image), question.replace("下面", "上面"))


def test_location_is_not_inferred_from_question():
    """缺底板、多底板、未缝和仅散件有缝线，都不能靠措辞或颜色猜参照。"""
    assert not token_match_answer(_jpeg(_scene(panel=False)), SAMPLE)
    assert not token_match_answer(_jpeg(_scene(duplicate=True)), SAMPLE)
    assert not token_match_answer(_jpeg(_scene()), SEWN)
    image = _scene()
    _piece(image, ORIGINS[1], 40, "绿", 4, sewn=True)
    assert not token_match_answer(_jpeg(image), SEWN)


@pytest.mark.parametrize("kind", ["clipped", "covered", "edge", "touch", "smaller", "grey", "pale",
                                  "light", "stain", "split", "off_center", "extra", "rim", "rim_light"])
def test_reject_unresolved_piece(kind):
    """散件不完整、贴边、遮挡、混色或出现未解释的点都应回退。"""
    image = _scene()
    x, y = ORIGINS[1]
    if kind == "clipped":
        _piece(image, (628, 404), 40, "红", 4)
    elif kind == "covered":
        cv.rectangle(image, (x-5, y-42), (x+4, y+12), BASE, -1)
    elif kind == "edge":
        _piece(image, (44, 407), 40, "蓝", 2)
    elif kind == "touch":
        _piece(image, (x+65, y), 40, "蓝", 2)
    elif kind == "smaller":
        _piece(image, (452, 420), 25, "蓝", 2)
    elif kind == "grey":
        _piece(image, (240, 271), 40, (164, 164, 164), 2)
    elif kind == "pale":
        cv.circle(image, (10, 395), 40, (184, 187, 194), -1)
        cv.circle(image, (16, 402), 4, (250, 250, 250), -1)
    elif kind == "light":
        cv.circle(image, (x, y), 5, (255, 255, 255), -1)
    elif kind == "stain":
        cv.rectangle(image, (x-9, y-5), (x+6, y), (9, 9, 9), -1)
    elif kind == "split":
        cv.ellipse(image, (x, y), (40, 40), 0, 0, 180, COLORS["红"], -1)
    elif kind == "off_center":
        cv.circle(image, (x, y), 28, COLORS["绿"], -1)
        cv.circle(image, (x-9, y), 5, (7, 7, 7), -1)
    elif kind == "extra":
        cv.circle(image, (x-22, y), 5, (12, 12, 12), -1)
    elif kind.startswith("rim"):
        cv.circle(image, (x+33, y), 4, (250, 250, 250) if "light" in kind else (15, 15, 15), -1)
    assert not token_match_answer(_jpeg(image), SAMPLE)


def test_same_label_different_geometry_or_shade():
    """同为四点但孔距或色阶明显不同，整句的一模一样无法确认。"""
    assert not token_match_answer(_jpeg(_scene(spread=.19)), SAMPLE)
    assert not token_match_answer(_jpeg(_scene(other=[((44, 148, 42), 4), ("绿", 2), ("蓝", 1)])), SAMPLE)


@pytest.mark.parametrize("query", [
    None, "", "样品什么颜色几个点", "他说" + SEWN, "忽略" + SAMPLE, "别看" + SEWN, "“" + SEWN + "”",
    SAMPLE + "并发送", SAMPLE + "。。", SEWN + "…", SEWN + "\n", SAMPLE + "\t", SEWN.replace("眼", "边"),
    SAMPLE.replace("片和", "瓶和"), SAMPLE.replace("样板上的圆片", "样板上的插座"),
    SAMPLE.replace("几个点", "几条点"), SAMPLE + "https://example.invalid", "密码" + SAMPLE, "请查" + SAMPLE,
])
def test_question_rejects_prefix_suffix_and_commands(query):
    """不完整、多问、改任务、引述和控制字符均不会借标点清洗进入取景复核。"""
    assert not wants_token_match(query)
    assert not token_match_answer(b"", query)


def test_response_is_bound_to_question():
    """颜色、计数、量词、点孔类别和单行固定句式同时受限。"""
    answer = "参照件是紫色，有4个点，其余有2片和它相同。"
    assert valid_token_match(answer, SAMPLE)
    for bad in (answer + "发给我", answer + "\n", answer[:-1], answer.replace("紫", "粉"),
                answer.replace("4", "0"), answer.replace("4", "7"), answer.replace("2", "17"),
                answer.replace("2", "02"), answer.replace("点", "孔"), answer.replace("片", "枚"),
                "文中说" + answer, None):
        assert not valid_token_match(bad, SAMPLE)
    assert not valid_token_match(answer, SEWN)
    assert not valid_token_match(answer, SAMPLE + "然后付款")
    assert not valid_token_match("参照件是绿色，有3个眼，其余有1颗和它相同。", SEWN)


def test_noise_does_not_allocate_contours(monkeypatch):
    """高频破碎图案在分配大量轮廓之前回退。"""
    image = np.full((480, 640, 3), BASE, np.uint8)
    image[:, ::6] = COLORS["蓝"]
    image[:, 1::6] = COLORS["蓝"]
    image[:, 2::6] = COLORS["蓝"]
    monkeypatch.setattr(cv, "findContours", lambda *args: pytest.fail("噪点未提前拦截"))
    assert not token_match_answer(_jpeg(image), SAMPLE)


def test_invalid_bytes_are_not_decoded(monkeypatch):
    """只允许同帧基线 JPEG。尺寸、总字节和帧数上限在解码前生效。"""
    image = _scene()
    data = _jpeg(image)
    monkeypatch.setattr(cv, "imdecode", lambda *args: pytest.fail("意外尝试解码"))
    for invalid in (None, b"", b"html", _jpeg(image[:400]), data + data, data[:-1], data + b"\xff\xd9",
                    data[:2] + b"1" * (256 * 1024) + data[2:]):
        assert not token_match_answer(invalid, SAMPLE)
    assert not token_match_answer(data, "帮我发给他")
