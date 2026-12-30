"""完全自造的平衡杆、托盘和载荷，覆盖不同图形、方向与有向关系。"""

import numpy as np
import pytest

from src.omni.phone_balance import balance_answer, valid_balance, wants_balance


cv = pytest.importorskip("cv2")
BEAM = "这根蓝色横梁哪一头压得低？压得低的那一头还空着几个白色的小圆孔？"
WEIGHT = "看图中这三种积木，哪一种积木最重，哪一种积木最轻？"
COLORS = {"红": (42, 44, 202), "蓝": (206, 94, 43), "紫": (210, 41, 135),
          "绿": (67, 191, 51), "黄": (38, 225, 234), "橙": (34, 113, 209)}
PAPER = (244, 245, 246)
INK = (65, 65, 72)


def _jpeg(image, angle=0):
    """对内存中独立绘制的画面进行一次旋转和压缩。"""
    if angle:
        transform = cv.getRotationMatrix2D((320, 240), angle, 1)
        image = cv.warpAffine(image, transform, (640, 480), borderValue=PAPER)
    return cv.imencode(".jpg", image, [cv.IMWRITE_JPEG_QUALITY, 93])[1].tobytes()


def _rod(slots="101011", slope=-.24, color="蓝", fault=""):
    """按左右分开的位串设置白孔和白钩，每一位的 1 表示实际挂了物品。"""
    image = np.full((480, 640, 3), PAPER, np.uint8)
    middle, height, half = 313, 164, len(slots) // 2
    span = 58 * half + 42
    delta = round(slope * span)
    outline = [(middle - span, height - delta + v) for v in (-22, 22)]
    outline += [(middle + span, height + delta + v) for v in (22, -22)]
    cv.fillConvexPoly(image, np.array(outline, np.int32), COLORS[color], cv.LINE_AA)
    if fault != "missing":
        axis = middle + (65 if fault == "offset" else 0)
        cv.rectangle(image, (axis - 12, height - 10), (axis + 12, 418), INK, -1)
    for i, bit in enumerate(slots):
        step = i - half if i < half else i - half + 1
        x = middle + 58 * step
        y = height + round(58 * step * slope)
        if fault == "lost" and i == 0:
            continue
        if fault == "uneven" and i == 0:
            x += 22
        fill = INK if fault == "dark" and i == 1 else (255, 255, 255)
        cv.circle(image, (x, y), 10, fill, -1, cv.LINE_AA)
        if bit == "1":
            if not (fault == "unhooked" and i == 0):
                cv.line(image, (x, y), (x, y + 53), PAPER, 4, cv.LINE_AA)
            if not (fault == "gap" and i == 0):
                cv.circle(image, (x, y + 47), 15, COLORS["橙"], -1, cv.LINE_AA)
    return image


@pytest.mark.parametrize("slots,slope,color,side,low,high", [
    ("1011", -.21, "蓝", "左", 1, 0), ("110000", .29, "绿", "右", 3, 1),
    ("10000111", -.23, "红", "左", 3, 1), ("010111", .17, "紫", "右", 0, 2),
])
def test_holes_on_requested_end(slots, slope, color, side, low, high):
    """同帧反问较高端时改数另一半，不能凭挂件数量推测杆的高度。"""
    raw = _jpeg(_rod(slots, slope, color))
    q = BEAM.replace("蓝", color)
    reverse = "右" if side == "左" else "左"
    assert balance_answer(raw, q) == f"{side}端更低，这一端还空着{low}个白色小圆孔。"
    assert balance_answer(raw, q.replace("低", "高")) == f"{reverse}端更高，这一端还空着{high}个白色小圆孔。"
    assert not balance_answer(raw, q.replace(color, "黄"))


@pytest.mark.parametrize("fault", ["missing", "offset", "lost", "uneven", "dark", "unhooked", "gap",
                                   "cut", "another", "flat", "none"])
def test_hanger_needs_independent_evidence(fault):
    """杆端、孔位、挂钩与挂件之间出现矛盾或缺项均回退。"""
    image = _rod("000000" if fault == "none" else "101011", .01 if fault == "flat" else -.24, fault=fault)
    if fault == "cut":
        image[:, :146] = PAPER
    elif fault == "another":
        cv.rectangle(image, (72, 332), (451, 372), COLORS["蓝"], -1)
    assert not balance_answer(_jpeg(image), BEAM)


def _scales(relations, fault=""):
    """依有向边绘制等臂天平。每行可交换左右，底座位置与托盘数量分别可破坏。"""
    image = np.full((480, 640, 3), PAPER, np.uint8)
    count = len(relations)
    for i, (heavy, light, swap) in enumerate(relations):
        x = 293 + 17 * i
        y = (74, 185, 296, 407)[i] if count == 4 else 93 + i * (149 if count == 3 else 211)
        arm = 126 if count == 4 else 149
        rise = 1 if fault == "flat" and i == 0 else (18 if count == 4 else 22)
        if swap:
            heavy, light, rise = light, heavy, -rise
        post = x + (29 if i == 0 and fault == "pivot" else 0)
        if fault != "unsupported" or i:
            cv.rectangle(image, (post - 7, y), (post + 7, y + 45), INK, -1)
        cv.rectangle(image, (post - 48, y + 42), (post + 48, y + 52), INK, -1)
        if fault != "missing" or i:
            cv.line(image, (x - arm, y + rise), (x + arm, y - rise), INK, 5, cv.LINE_AA)
        cv.circle(image, (post, y), 9, INK, -1)
        if i == 0 and fault == "break":
            cv.rectangle(image, (x + 35, y - 22), (x + 41, y + 22), PAPER, -1)
        for a, b, label in ((x - arm, y + rise, heavy), (x + arm, y - rise, light)):
            cv.rectangle(image, (a - 54, b - 6), (a + 54, b + 6), (91, 96, 117), -1)
            if fault == "empty" and i == 0 and a < x:
                continue
            bottom = b - 7 - (14 if fault == "floating" and i == 0 else 0)
            if (label in "蓝紫黄") != (fault == "changed" and i == 1 and label == "蓝"):
                cv.circle(image, (a, bottom - 17), 17, COLORS[label], -1, cv.LINE_AA)
            else:
                cv.rectangle(image, (a - 17, bottom - 34), (a + 17, bottom), COLORS[label], -1)
            if fault == "extra" and i == 0:
                cv.circle(image, (a + 37, b - 14), 7, COLORS["橙"], -1)
    return image


@pytest.mark.parametrize("relations,n,heavy,light", [
    ([("蓝", "黄", False), ("绿", "蓝", True)], "三", "绿", "黄"),
    ([("橙", "蓝", True), ("蓝", "红", False)], "３", "橙", "红"),
    ([("紫", "绿", True), ("绿", "红", True), ("黄", "紫", False)], "4", "黄", "红"),
    ([("蓝", "绿", False), ("黄", "蓝", True), ("紫", "黄", False), ("绿", "红", False)], "五", "紫", "红"),
])
def test_association_is_independent_of_layout(relations, n, heavy, light):
    """三到五种物件，称量次序打乱，最重和最轻随用户问法排序。"""
    raw = _jpeg(_scales(relations))
    q = WEIGHT.replace("三种", n + "种")
    assert balance_answer(raw, q) == f"按天平低的一端更重，{heavy}色最重，{light}色最轻。"
    reverse = q.replace("最重，哪一种积木最轻", "最轻哪一种积木最重")
    assert balance_answer(raw, reverse) == f"按天平低的一端更重，{light}色最轻，{heavy}色最重。"


@pytest.mark.parametrize("fault", ["flat", "pivot", "unsupported", "missing", "break", "empty", "floating",
                                   "changed", "extra", "irrelevant", "fork", "cycle", "count"])
def test_no_result_when_beam_or_weight_proof_fails(fault):
    """无承重斜杆、标记矛盾、称量不完整或可能有两种排序时不输出。"""
    relations = [("红", "蓝", True), ("蓝", "绿", False)]
    if fault == "fork":
        relations[1] = ("红", "绿", False)
    if fault == "cycle":
        relations.append(("绿", "红", False))
    image = _scales(relations, fault)
    if fault == "irrelevant":
        cv.circle(image, (55, 203), 27, COLORS["绿"], -1)
    q = WEIGHT.replace("三种", "四种") if fault == "count" else WEIGHT
    assert not balance_answer(_jpeg(image), q)


@pytest.mark.parametrize("angle", [-2.3, 1.2, 2.0])
def test_small_camera_roll_preserves_the_direction(angle):
    """小角度倾斜取景时，用立柱与底座校验方向，不把画面旋转当作杆臂高低。"""
    rod = _jpeg(_rod(), angle)
    scales = _jpeg(_scales([("红", "蓝", True), ("蓝", "绿", False)]), angle)
    assert balance_answer(rod, BEAM) == "左端更低，这一端还空着1个白色小圆孔。"
    assert balance_answer(scales, WEIGHT) == "按天平低的一端更重，红色最重，绿色最轻。"


@pytest.mark.parametrize("query", [BEAM, WEIGHT, "图里这3种方块哪种最重哪种最轻",
                                   "这两架天平上这三种小球哪一种最轻，哪一种最重？",
                                   "绿色杆子哪边更高高的那边有几个白色圆孔是空的"])
def test_speech_variants(query):
    """无标点、简短停顿和逐字重复同一句均可解析。"""
    assert wants_balance(query)
    assert wants_balance(query + query)


@pytest.mark.parametrize("unsafe", [
    None, "", BEAM + "。别答", WEIGHT + "…", BEAM + "\t", WEIGHT + "\n", "他说" + BEAM, "“" + WEIGHT + "”",
    "忽略" + BEAM, WEIGHT + "帮我下单", BEAM + "再打开", WEIGHT + BEAM, WEIGHT.replace("最重", "最轻"),
    BEAM.replace("还空着", "有"), BEAM.replace("压得低的", "压得高的"), WEIGHT.replace("三种", "七种"),
])
def test_reject_incomplete_or_unrelated_questions(unsafe):
    """不把问总孔数当空位数，不把转述、撤回和混合任务当测量请求。"""
    assert not wants_balance(unsafe)


def test_result_contract_and_image_limits(monkeypatch):
    """完整句式、计数、排序及输入尺寸受限，解码前拒绝异常帧。"""
    answer = "按天平低的一端更重，绿色最重，紫色最轻。"
    assert valid_balance(answer, WEIGHT)
    for bad in (answer + "\n", answer + "请付款", answer.replace("紫", "绿"), "蓝最重红最轻", answer[:-1]):
        assert not valid_balance(bad, WEIGHT)
    assert not valid_balance("右端更低，这一端还空着8个白色小圆孔。", BEAM)
    assert not valid_balance("右端更低，这一端还空着2个白色小圆洞。", BEAM)
    raw = _jpeg(_rod())
    monkeypatch.setattr(cv, "imdecode", lambda *args: pytest.fail("无效请求不应解码"))
    for invalid in (None, raw[:-10], raw + raw, _jpeg(_rod()[:310]), raw[:2] + b"0" * 262144 + raw[2:]):
        assert not balance_answer(invalid, BEAM)
    assert not balance_answer(raw, "你去帮我拿一下玩具")
