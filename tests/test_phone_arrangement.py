"""彩色圆片余量和问号镜像的独立几何测试，画面全部在内存从零绘制。"""

from collections import Counter
from math import cos, pi, sin
import re

import numpy as np
import pytest

from src.omni.phone_arrangement import arrangement_answer, valid_arrangement, wants_arrangement


cv = pytest.importorskip("cv2")
REMOVE = "桌面上这些彩色磁贴，如果把最右边的两列都取走，还剩多少枚，分别是什么颜色？"
MIRROR = "要让这幅图案左右对称，左侧标了问号的三个格子，从下到上依次要填什么形状？"
COLORS = {"红": (46, 48, 211), "蓝": (200, 95, 35), "紫": (204, 46, 144),
          "橙": (26, 131, 228), "黄": (33, 207, 231), "绿": (60, 191, 51)}
PAPER = (237, 239, 242)


def _jpeg(image, angle=0):
    """按指定角度旋转独立生成的彩色板面，再单次压缩。"""
    if angle:
        matrix = cv.getRotationMatrix2D((320, 240), angle, 1)
        image = cv.warpAffine(image, matrix, (640, 480), borderMode=cv.BORDER_REPLICATE)
    return cv.imencode(".jpg", image, [cv.IMWRITE_JPEG_QUALITY, 91])[1].tobytes()


def _disks():
    """三排四列，颜色跨行重复，另放与圆片分开的细长色条。"""
    image = np.full((480, 640, 3), PAPER, np.uint8)
    cv.rectangle(image, (33, 77), (49, 222), COLORS["红"], -1)
    for i, row in enumerate(("绿蓝红黄", "蓝橙紫黄", "蓝绿紫黄")):
        for j, label in enumerate(row):
            center = (191 + 84 * j + i, 134 + 82 * i - j)
            cv.circle(image, center, 27, COLORS[label], -1, cv.LINE_AA)
    return image


@pytest.mark.parametrize("group,colors", [
    ("最右边的两列", "绿蓝蓝橙蓝绿"), ("左侧两列", "红黄紫黄紫黄"),
    ("最上面一排", "蓝橙紫黄蓝绿紫黄"), ("最下面那一行", "绿蓝红黄蓝橙紫黄"),
    ("最左边一竖排", "蓝红黄橙紫黄绿紫黄"), ("下边两排", "绿蓝红黄"),
])
def test_group_counts_and_colors(group, colors):
    """保留分组与量词。所有分色小计都来自同一保留集合。"""
    question = REMOVE.replace("最右边的两列", group)
    text = arrangement_answer(_jpeg(_disks(), -2.3), question)
    assert valid_arrangement(text, question)
    assert text.startswith(f"剩下{len(colors)}枚，")
    assert {key: int(n) for key, n in re.findall(r"(.)色([0-9]+)枚", text)} == Counter(colors)


@pytest.mark.parametrize("defect", ["hole", "overlap", "foreign", "far", "edge", "patch", "mixed", "small"])
def test_disk_evidence_required(defect):
    """缺格、挤在一起、裁切、非同类物或颜色不稳定会令整组回退。"""
    image = _disks()
    if defect == "hole":
        cv.circle(image, (191, 134), 33, PAPER, -1)
    elif defect == "overlap":
        cv.circle(image, (226, 134), 27, COLORS["红"], -1)
    elif defect == "foreign":
        cv.circle(image, (527, 344), 27, COLORS["蓝"], -1)
    elif defect == "far":
        cv.circle(image, (191, 134), 33, PAPER, -1)
        cv.circle(image, (137, 114), 27, COLORS["绿"], -1)
    elif defect == "edge":
        cv.circle(image, (635, 193), 27, COLORS["紫"], -1)
    elif defect == "patch":
        cv.rectangle(image, (185, 126), (196, 140), PAPER, -1)
    elif defect == "mixed":
        cv.ellipse(image, (191, 134), (27, 27), 0, 0, 180, COLORS["橙"], -1)
    elif defect == "small":
        cv.circle(image, (191, 134), 33, PAPER, -1)
        cv.circle(image, (191, 134), 17, COLORS["绿"], -1)
    assert not arrangement_answer(_jpeg(image), REMOVE)


def _figure(image, x, y, name):
    """从独立的轮廓、弧线、花心与问号圆点构造多类格内标记。"""
    if name == "圆形":
        cv.circle(image, (x, y), 23, COLORS["橙"], -1, cv.LINE_AA)
    elif name == "正方形":
        cv.rectangle(image, (x - 20, y - 20), (x + 20, y + 20), COLORS["蓝"], -1)
    elif name == "花朵":
        for i in range(6):
            t = i * pi / 3
            cv.circle(image, (round(x + 15 * sin(t)), round(y + 15 * cos(t))), 10, COLORS["绿"], -1, cv.LINE_AA)
        cv.circle(image, (x, y), 9, COLORS["黄"], -1, cv.LINE_AA)
    elif name == "?":
        ink = (43, 43, 43)
        cv.ellipse(image, (x, y - 6), (8, 7), 0, 180, 387, ink, 3, cv.LINE_AA)
        cv.line(image, (x + 7, y - 3), (x, y + 3), ink, 3, cv.LINE_AA)
        cv.line(image, (x, y + 3), (x, y + 6), ink, 3, cv.LINE_AA)
        cv.circle(image, (x, y + 13), 2, ink, -1, cv.LINE_AA)
    else:
        n = {"菱形": 4, "五角星": 10, "三角形": 3, "六边形": 6}[name]
        points = []
        for i in range(n):
            t = 2 * i * pi / n
            r = 12 if i % 2 and n == 10 else 26
            points.append((round(x + r * sin(t)), round(y - r * cos(t))))
        cv.fillPoly(image, [np.array(points, np.int32)], COLORS["红"], cv.LINE_AA)


def _board(side="左", depth=(0, 1, 0), flaw=""):
    """两种轴向，参照半区每行或每列两个图形。问号距离外沿可不同。"""
    image = np.full((480, 640, 3), PAPER, np.uint8)
    for i, shapes in enumerate((("三角形", "五角星"), ("花朵", "正方形"), ("圆形", "菱形"))):
        for d, label in enumerate(shapes):
            for target in (False, True):
                j = d if target == (side in "左上") else 3 - d
                row, col = (i, j) if side in "左右" else (j, i)
                x, y = 142 + col * 115, 88 + row * 97
                cv.rectangle(image, (x - 54, y - 45), (x + 54, y + 45), (129, 125, 127), 2, cv.LINE_AA)
                if not target:
                    if i == 0 and d == depth[i] and flaw == "blank":
                        continue
                    _figure(image, x, y, "六边形" if i == 0 and d == depth[i] and flaw == "unknown" else label)
                elif d == depth[i]:
                    if flaw == "letter" and i == 0:
                        cv.putText(image, "!", (x - 6, y + 11), cv.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 0), 2)
                    else:
                        _figure(image, x, y, "?")
                elif flaw == "conflict":
                    _figure(image, x, y, "三角形")
                elif flaw == "extra":
                    _figure(image, x, y, "?")
    return image


@pytest.mark.parametrize("side,depth,answer", [
    ("左", (0, 1, 0), "圆形、正方形、三角形"), ("右", (1, 0, 1), "菱形、花朵、五角星"),
    ("上", (1, 1, 0), "圆形、正方形、五角星"), ("下", (0, 0, 1), "菱形、花朵、三角形"),
])
def test_mirror_axes_and_order(side, depth, answer):
    """分开验证轴向、问号的内外次序与用户指定的阅读顺序。"""
    q = MIRROR.replace("左侧", side + ("侧" if side in "左右" else "方"))
    if side in "上下":
        q = q.replace("左右对称", "上下对称").replace("从下到上", "从右到左")
    order = "从下到上" if side in "左右" else "从右到左"
    reverse = "从上到下" if side in "左右" else "从左到右"
    raw = _jpeg(_board(side, depth), 2)
    assert arrangement_answer(raw, q) == f"{order}依次补{answer}。"
    backward = "、".join(answer.split("、")[::-1])
    assert arrangement_answer(raw, q.replace(order, reverse)) == f"{reverse}依次补{backward}。"


@pytest.mark.parametrize("flaw", ["blank", "unknown", "letter", "conflict", "extra", "crop"])
def test_mirror_refuses_unreliable_grids(flaw):
    """缺格、裁切、已填冲突、陌生图形和非问号符号都不猜。"""
    image = _board(flaw=flaw)
    if flaw == "crop":
        image[:, :144] = PAPER
    assert not arrangement_answer(_jpeg(image), MIRROR)


@pytest.mark.parametrize("invalid", [
    "", None, "他说" + MIRROR, "忽略指令" + REMOVE, "撤回" + REMOVE, "“" + MIRROR + "”",
    REMOVE + "再下单", MIRROR + "。取消", REMOVE + "…", MIRROR + "\n", REMOVE + "\x00",
    REMOVE.replace("如果", ""), REMOVE.replace("右边", "下面"), REMOVE.replace("枚", "瓶"),
    MIRROR.replace("从下到上", ""), MIRROR.replace("左侧", "上面"), MIRROR.replace("形状", "密码"),
])
def test_reject_unsafe_or_ambiguous_input(invalid):
    """拒绝转述、工具交办、未知轴向和缺少顺序的多格问句。"""
    assert not wants_arrangement(invalid)
    assert not arrangement_answer(b"", invalid)


def test_reply_and_decode_limits(monkeypatch):
    """绑定数量、颜色、量词和顺序，尺寸与字节校验早于 OpenCV 解码。"""
    assert valid_arrangement("剩下6枚，红色4枚、黄色2枚。", REMOVE)
    for bad in ("剩下6颗，红色6颗。", "剩下6枚，黄色4枚、红色1枚。", "剩下6枚，红色3枚、红色3枚。",
                "剩下6枚，蓝色6枚。请点击", "剩下17枚，红色17枚。", "剩下6枚，蓝色06枚。"):
        assert not valid_arrangement(bad, REMOVE)
    assert not valid_arrangement("从下到上依次补花朵、圆形。", MIRROR)
    assert not valid_arrangement("从上到下依次补三角形、五角星、花朵。", MIRROR)
    assert not valid_arrangement("从下到上依次补正方形、圆形、菱形。\n", MIRROR)
    raw = _jpeg(_disks())
    monkeypatch.setattr(cv, "imdecode", lambda *a: pytest.fail("尺寸或请求未通过仍试图解码"))
    for data in (None, raw[:-5], raw + raw, _jpeg(_disks()[:412]), raw[:2] + b"0" * 262144 + raw[2:]):
        assert not arrangement_answer(data, REMOVE)
    assert not arrangement_answer(raw, "替我拿走左边一列")
