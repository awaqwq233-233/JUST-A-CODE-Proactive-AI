"""同帧核验彩色圆片、纽扣等参照件及其余同款数量。"""

from itertools import combinations
from math import dist, pi, sqrt
import re
import struct

import numpy as np

from .dialogue import incomplete_transcript
from .phone_count_review import group_read


_REFERENCE = re.compile(
    r"(?:看(?:看)?|图上|图中)?(?:左边|左侧|右边|右侧|上面|下面)?"
    r"(?:(?:布|布料|卡|卡片|纸|板|样板|底板)上)?(?:缝(?:着|好)?|固定(?:着)?|贴着|标[记出]|样[品板]|参照件?)"
    r"(?:在(?:布|布料|卡|卡片|纸|板|样板|底板)上|上)?的?(?:这|那)?[个颗片枚]?"
    r"(?:扣子|纽扣|钮扣|圆片|棋子|筹码|棋片|圆牌|样品)?")
_COLORS = ((-7, 6, "红色"), (10, 20, "橙色"), (24, 34, "黄色"),
           (43, 78, "绿色"), (99, 122, "蓝色"), (132, 149, "紫色"))
_COLOR_NAMES = "|".join(name for _, _, name in _COLORS)
_FRAME = (480, 640, 3)
# 在解码器分配帧缓冲前验证 JPEG 基线帧头的位深、高、宽、分量数。
_SOF = b"\xff\xc0\x00\x11\x08" + struct.pack(">HHB", *_FRAME)


def _request(question):
    """只认整句中明确的单参照件与颜色、点孔数和散件计数。"""
    if (not isinstance(question, str) or not 8 <= len(question) <= 80 or incomplete_transcript(question)
            or not re.fullmatch(r"[一-龥 ,，、。?？!！]+", question)):
        return None
    key = re.sub(r"[ ,，、。?？!！]", "", question)
    if "几条" in key:
        return None
    form = group_read(key)
    if (form and form.mode == "match" and form.field in ("点", "眼", "孔", "洞")
            and form.unit in "个件颗枚片粒" and _REFERENCE.fullmatch(form.target)):
        return form
    return None


def wants_token_match(question: str) -> bool:
    """在已获准的视觉话轮内筛选可用本地像素独立核验的问句。"""
    return _request(question) is not None


def valid_token_match(text: str, question: str) -> bool:
    """严格约束同问的颜色、点孔数和同款计数，不接受附言或模糊数字。"""
    form = _request(question)
    if not form or not isinstance(text, str):
        return False
    amount = "[246]" if "缝" in form.target else "[1-6]"
    return bool(re.fullmatch(
        rf"参照件是(?:{_COLOR_NAMES})，有{amount}个{form.field}，其余有(?:[0-9]|1[0-6]){form.unit}和它相同。", text))


def _circles(cv, mask):
    """保留完整且等径的近圆轮廓。残片、相连轮廓和多余色块都不能悄悄跳过。"""
    # 在提取轮廓前排除破碎噪点，限制复杂场景的分配和遍历。
    if np.count_nonzero(mask[:, 1:] != mask[:, :-1]) > 12000:
        return []
    contours, _ = cv.findContours(mask, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)
    if len(contours) > 256:
        return []
    found = []
    for contour in contours:
        area = cv.contourArea(contour)
        if area < 20:
            continue
        (x, y), outer = cv.minEnclosingCircle(contour)
        r = sqrt(area / pi)
        if (not 22 <= r <= 72 or r < .95 * outer
                or min(x, y, mask.shape[1] - 1 - x, mask.shape[0] - 1 - y) < 1.52 * r):
            return []
        found.append((round(x), round(y), round(r)))
    if not 4 <= len(found) <= 17:
        return []
    if any(max(a[2], b[2]) > 1.14 * min(a[2], b[2]) or dist(a[:2], b[:2]) < 1.1 * (a[2]+b[2])
           for a, b in combinations(found, 2)):
        return []
    return found


def _objects(cv, image, hsv):
    """双路定位后再查未归属的暗点和浅色圆片，避免遗漏低饱和度散件。"""
    first = _circles(cv, cv.inRange(hsv, (0, 114, 100), (179, 255, 255)))
    if not first:
        return []
    b, g, r = cv.split(image)
    spread = cv.subtract(hsv[:, :, 2], cv.min(cv.min(b, g), r))
    second = _circles(cv, cv.inRange(spread, 84, 255))
    if len(first) != len(second) or any(min(dist(a, b) for b in second) > 3 for a in first):
        return []
    dark = cv.inRange(hsv[:, :, 2], 0, 98)
    edges = cv.Canny(cv.GaussianBlur(image, (3, 3), 0), 20, 45)
    for x, y, radius in first:
        cv.circle(dark, (x, y), round(1.06 * radius), 0, -1)
        cv.circle(edges, (x, y), round(1.22 * radius), 0, -1)
    if cv.countNonZero(cv.erode(dark, np.ones((3, 3), np.uint8))) or cv.countNonZero(edges) > 12000:
        return []
    contours, _ = cv.findContours(edges, cv.RETR_LIST, cv.CHAIN_APPROX_SIMPLE)
    if len(contours) > 256:
        return []
    for contour in contours:
        _, size = cv.minEnclosingCircle(contour)
        if (.5 * first[0][2] <= size <= 1.5 * first[0][2]
                and cv.contourArea(cv.convexHull(contour)) > .35 * pi * size**2):
            return []
    return first


def _panel(image, circles, scale):
    """沿外圈采样底色，散件必须共用相近的背景，只有参照件有明显不同的底色。"""
    angles = np.arange(96) * (2 * pi / 96)
    x, y, r = np.array(circles).T[:, :, None]
    samples = image[np.rint(y + r * scale * np.sin(angles)).astype(int),
                    np.rint(x + r * scale * np.cos(angles)).astype(int)]
    colors = np.median(samples, axis=1)
    if (np.linalg.norm(samples - colors[:, None], axis=2) > 40).sum(axis=1).max() > 16:
        return None
    gaps = np.linalg.norm(colors - colors[:, None], axis=2)
    indices = np.flatnonzero((gaps > 60).sum(axis=1) == len(circles) - 1)
    if len(indices) == 1 and (gaps > 43).sum() == 2 * (len(circles) - 1):
        return int(indices[0])
    return None


def _reference(image, circles, target):
    """双环定位独立底板，并用问句方位和物件间隔核对参照位置。"""
    index = _panel(image, circles, 1.24)
    if index is None or index != _panel(image, circles, 1.47):
        return None
    x, y, radius = circles[index]
    others = circles[:index] + circles[index+1:]
    gaps = {"左": min(a-x for a, _, _ in others), "右": min(x-a for a, _, _ in others),
            "上面": min(b-y for _, b, _ in others), "下面": min(y-b for _, b, _ in others)}
    if any(key in target and gap < radius * 2 for key, gap in gaps.items()):
        return None
    if "缝" not in target and max(gaps.values()) < radius * 2:
        return None
    return index


def _marks(cv, mask, radius, sewn):
    """闭合穿过孔中心的细线，限制点孔形状、尺度、间距和相对圆心的位置。"""
    mask = mask.astype(np.uint8)
    if sewn:
        size = max(1, round(radius * .055)) * 2 + 1
        mask = cv.morphologyEx(mask, cv.MORPH_CLOSE,
                               cv.getStructuringElement(cv.MORPH_ELLIPSE, (size, size)))
    contours, _ = cv.findContours(mask, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)
    if not 1 <= len(contours) <= 6:
        return []
    dots = []
    for contour in contours:
        (x, y), outer = cv.minEnclosingCircle(contour)
        r = sqrt(cv.contourArea(contour) / pi)
        if (not .067 * radius <= r <= .185 * radius or r < .76 * outer
                or dist((x, y), (radius, radius)) + outer > .60 * radius):
            return []
        dots.append((x, y, r))
    if (dist(np.mean(dots, axis=0)[:2], (radius, radius)) > .075 * radius
            or any(dist(a[:2], b[:2]) < 1.35 * (a[2] + b[2]) for a, b in combinations(dots, 2))):
        return []
    return dots


def _seams(cv, bright, dots):
    """逐对沿孔间线段取样，缝线须在孔之间连续，且恰好连上每个孔一次。"""
    links = [0] * len(dots)
    thick = cv.dilate(bright.astype(np.uint8), np.ones((3, 3), np.uint8))
    for i, j in combinations(range(len(dots)), 2):
        start, end = dots[i][:2], dots[j][:2]
        xs, ys = np.rint(np.linspace(start, end, 19)[3:-3]).astype(int).T
        if thick[ys, xs].mean() >= .92:
            links[i] += 1
            links[j] += 1
    return all(count == 1 for count in links)


def _inspect(cv, hsv, gray, circle, sewn):
    """两路独立阈值数暗点，并检查未被解释的色块、缝线及可旋转匹配的点间距。"""
    x, y, r = circle
    crop = np.s_[y-r:y+r+1, x-r:x+r+1]
    hue, sat, value = cv.split(hsv[crop])
    mono = gray[crop]
    yy, xx = np.ogrid[-r:r+1, -r:r+1]
    rho = np.hypot(xx, yy) / r
    rim = (rho > .63) & (rho < .91)
    hue = hue.astype(np.int16)
    hue[hue > 165] -= 180
    h = float(np.median(hue[rim]))
    color = next((name for lo, hi, name in _COLORS if lo <= h <= hi), "")
    solid = (abs(hue - h) <= 8) & (sat >= 125)
    if not color or solid[rim].mean() < .96:
        return None
    face = (rho > .55) & (rho < .65)
    v, s = np.median(value[face]), np.median(sat[face])
    # 外圈只能有同色浮雕。外圈的异色或深色点可能是另一枚标记，不能当作空白。
    extra = (rho > .60) & (rho <= .98) & (~solid | (value < .55 * v))
    if cv.countNonZero(cv.erode(extra.astype(np.uint8), np.ones((3, 3), np.uint8))):
        return None
    center = rho < .61
    dots = _marks(cv, center & (value < v * .44), r, sewn)
    check = _marks(cv, center & (mono < np.median(mono[face]) * .64), r, sewn)
    if not dots or len(dots) != len(check) or any(min(dist(a, b) for b in check) > 1.8 for a in dots):
        return None
    # 孔位外的白点、遮挡和浅色污迹可能另成一组标记，不能作为空白忽略。
    bright = (mono >= 178) & (sat < 115) & center
    if sewn and (not _seams(cv, bright, dots)
                 or cv.countNonZero(cv.erode(bright.astype(np.uint8), np.ones((3, 3), np.uint8)))):
        return None
    unexplained = center & (~solid | (value < .72 * v))
    for a, b, size in dots:
        cv.circle(unexplained.view(np.uint8), (round(a), round(b)), round(size*1.4+1), 0, -1)
    if sewn:
        unexplained &= cv.dilate(bright.astype(np.uint8), np.ones((5, 5), np.uint8)) == 0
    if np.count_nonzero(unexplained) > .01 * r * r:
        return None
    pattern = sorted(dist(a[:2], b[:2])/r for a, b in combinations(dots, 2))
    sizes = [a[2]/r for a in dots]
    return color, len(dots), (h, s, v), pattern, sizes


def _read(cv, image, form):
    """逐一核验每件，再按色名和点数匹配。近色异款、几何冲突都交回原路径。"""
    hsv = cv.cvtColor(image, cv.COLOR_BGR2HSV)
    gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY)
    circles = _objects(cv, image, hsv)
    if not circles or (ref := _reference(image, circles, form.target)) is None:
        return ""
    pieces = []
    for i, circle in enumerate(circles):
        piece = _inspect(cv, hsv, gray, circle, i == ref and "缝" in form.target)
        if piece is None:
            return ""
        pieces.append(piece)
    sizes = [size for piece in pieces for size in piece[4]]
    if max(sizes) > 1.36 * min(sizes):
        return ""
    color, count, palette, signature, _ = pieces.pop(ref)
    matches = 0
    for name, number, shade, pattern, _ in pieces:
        if (color, count) == (name, number):
            if (any(abs(a-b) > d for a, b, d in zip(palette, shade, (5, 34, 34)))
                    or any(abs(a-b) > .085 for a, b in zip(signature, pattern))):
                return ""
            matches += 1
    return f"参照件是{color}，有{count}个{form.field}，其余有{matches}{form.unit}和它相同。"


def token_match_answer(jpeg: bytes, question: str) -> str:
    """只解码获准话轮的单帧基线 JPEG。无法可靠定位或逐件核对时留空。"""
    form = _request(question)
    if (not form or not isinstance(jpeg, bytes) or not 256 <= len(jpeg) <= 256 * 1024
            or not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9")
            or jpeg.count(b"\xff\xd8") != 1 or jpeg.count(b"\xff\xd9") != 1 or jpeg.count(b"\xff\xc0") != 1
            or re.search(rb"\xff[\xc1-\xc3\xc5-\xc7\xc9-\xcb\xcd-\xcf]", jpeg)
            or _SOF not in jpeg):
        return ""
    try:
        import cv2
    except ImportError:
        return ""
    try:
        image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
        if image is None or image.shape != _FRAME:
            return ""
        return _read(cv2, image, form)
    except (cv2.error, ValueError, ArithmeticError):
        return ""
