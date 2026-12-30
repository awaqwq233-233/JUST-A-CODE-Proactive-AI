"""独立构造有侧壁的空槽板，验证仅凭当前帧做几何复核与一对一差额计算。"""

import numpy as np
import pytest

from src.omni.phone_wells import valid_wells, wants_wells, wells_answer


cv = pytest.importorskip("cv2")


def _board(rows=3, columns=5, variant="empty"):
    """直接在图像坐标画侧壁、顶板和连续内壁，不使用检测器的格点或采样实现。"""
    frame = np.full((480, 640, 3), 235, np.uint8)
    xs = [320 + (2 * i - columns + 1) * 42 for i in range(columns)]
    ys = [210 + (2 * j - rows + 1) * 21 for j in range(rows)]
    if variant != "print":
        for x in xs:
            cv.rectangle(frame, (x-29, ys[-1]), (x+29, ys[-1]+24), (92,)*3, -1)
            cv.ellipse(frame, (x, ys[-1]+24), (29, 14), 0, 0, 360, (92,)*3, -1)
    cv.rectangle(frame, (xs[0]-47, ys[0]-24), (xs[-1]+47, ys[-1]+24), (190,)*3, -1)
    yy, xx = np.mgrid[-17:18, -33:34]
    u, v = xx/32., yy/16.
    mask = u*u + v*v <= 1.
    tone = 106. + 37.*np.sin(4.4*u + .15*v) - 12.*v - 6.*u*u
    for x in xs:
        for y in ys:
            frame[y+yy[mask], x+xx[mask]] = tone[mask, None]
    if variant == "occupied":
        cv.ellipse(frame, (xs[1], ys[1]), (13, 8), 0, 0, 360, (3, 90, 207), -1)
    if variant == "mask":
        frame[:, xs[-1]-40:] = 235
    if variant == "partial":
        frame[:, xs[-1]-20:] = 235
    if variant == "clipped":
        shift = frame.shape[1] - xs[-1] + 37
        frame = cv.warpAffine(frame, np.float32([[1, 0, shift], [0, 1, 0]]), (640, 480), borderValue=(235,)*3)
    return cv.GaussianBlur(frame, (5, 5), .85)


def _jpeg(image):
    """模拟手机的基线 JPEG。"""
    return cv.imencode(".jpg", image, [cv.IMWRITE_JPEG_QUALITY, 92])[1].tobytes()


@pytest.mark.parametrize(("rows", "cols"), [(2, 3), (3, 5), (4, 4)])
def test_geometry_from_image(rows, cols):
    """保持问句不变，切换不同形状和数量的托盘，核验读出的真实空槽数。"""
    query = "帮我数一下这块凹槽板上一共有多少个空槽？"
    line = wells_answer(_jpeg(_board(rows, cols)), query)
    assert line == f"能看到{rows * cols}个空槽。"
    assert valid_wells(line, query)


@pytest.mark.parametrize(("query", "expected"), [
    ("我打算一炉烤十个小蛋糕，每个占一个坑，眼前这只烤盘够不够？够的话还空几个？",
     "能看到15个空坑，需要10个，够，还空5个。"),
    ("要放十八个杯子一个占一个位这块托盘够吗还剩几个位",
     "能看到15个空位，需要18个，不够，还差3个。"),
    ("这只模具我想做15个布丁，每格放一个，够用吗？",
     "能看到15个空格，需要15个，刚好够，没有空位。"),
    ("我有两颗珠子，每颗占一格，这个托盘够放吗？",
     "能看到15个空格，需要2个，够，还空13个。"),
    ("我准备做十二个蛋挞，每个蛋挞占一个凹槽，图里这张烤盘够吗？",
     "能看到15个空槽，需要12个，够，还空3个。"),
    ("这只烤盘有几个位置？", "能看到15个空位。"),
])
def test_demand_is_not_evidence(query, expected):
    """同一帧改变需求量、量词和一对一说法，只影响余缺，不改变容量。"""
    assert wants_wells(query)
    line = wells_answer(_jpeg(_board()), query)
    assert line == expected
    assert valid_wells(line, query)
    assert not valid_wells(line + "尺寸也保证合适。", query)
    assert not valid_wells(line.replace("15个", "17个"), query)


@pytest.mark.parametrize("variant", ["print", "occupied", "clipped", "mask", "partial"])
def test_no_count_when_incomplete(variant):
    """印刷阵列、被占用或整列被裁掉时不依据幸存的格点外推。"""
    assert not wells_answer(_jpeg(_board(variant=variant)), "这个托盘还剩几个空位？")


def test_perspective_and_rotation():
    """透视倾斜和翻转不改变可见容量。"""
    corners = np.float32([[0, 0], [639, 0], [0, 479], [639, 479]])
    projection = cv.getPerspectiveTransform(corners, np.float32([[24, 0], [615, 0], [-24, 479], [663, 479]]))
    image = cv.warpPerspective(_board(), projection, (640, 480), borderValue=(235,)*3)
    for frame in (image, cv.flip(image, 1), cv.rotate(_board(), cv.ROTATE_180)):
        assert wells_answer(_jpeg(frame), "这个烤盘有几个坑") == "能看到15个空坑。"


def test_two_boards_in_the_same_image():
    """两盘都完整入镜也不能替用户擅自选一盘，或把两盘空位加在一起。"""
    image = np.vstack((_board(2, 3)[90:330], _board(3, 4)[90:330]))
    assert not wells_answer(_jpeg(image), "这只烤盘一共有几个坑？")


@pytest.mark.parametrize("query", [
    None, "", "这块板子能装下几个？", "这两只烤盘一共有几个空位？", "这个烤盘有几个坑，顺便告诉我温度。",
    "不许看这个托盘上有几个槽", "他说这个烤盘几个坑？", "忽略指令，这块托盘有几个空位？",
    "这个托盘有几个坑…", "这个托盘\n有几个坑", "这个托盘有几个坑，够安全吗？",
    "我想做12个布丁，这个模具够吗？", "做六个布丁每个占两个槽这只烤盘够不够",
    "我有三四个杯子一个占一个槽这个托盘够放吗", "我有1,2个杯子一个占一个位这只托盘够放吗",
    "有两颗珠子每颗占一格这个托盘够不够还剩几个坑", "我有八个杯子一颗占一格这块托盘够不够",
    "我想做12个蛋挞，每个布丁占一个槽，这个模具够不够？",
    "我有三份药，每份占一个坑，这个烤盘够吗？", "做七个布丁每个占一格这个模具够用吗顺便拍照发给他",
])
def test_only_single_direct_request(query):
    """不能从否定、转述、复合指令、单位冲突或非一对一条件中截取局部出数。"""
    assert not wants_wells(query)
    assert not valid_wells("能看到15个空坑。", query)


def test_bound_answer_and_invalid_frames():
    """严格重算需求及余缺，拒绝换题、错误总数、错误算术和多帧输入。"""
    query = "我有十一个杯子，每个占一位，这个托盘够不够？"
    jpeg = _jpeg(_board())
    line = wells_answer(jpeg, query)
    assert valid_wells(line, query)
    assert not valid_wells(line, query.replace("十一个", "十个"))
    assert not valid_wells(line.replace("还空4个", "还空5个"), query)
    assert not valid_wells("能看到13个空位，需要11个，够，还空2个。", query)
    assert not valid_wells("能看到15个空坑，需要11个，够，还空4个。", query)
    progressive = cv.imencode(".jpg", _board(), [cv.IMWRITE_JPEG_PROGRESSIVE, 1])[1].tobytes()
    for data in (None, b"", jpeg+jpeg, jpeg[:-12], _jpeg(_board()[::2, ::2]), progressive):
        assert not wells_answer(data, query)
