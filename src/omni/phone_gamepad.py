"""俯拍手柄的局部比对。检索和型号证据分开，不读取品牌、型号印字或按钮字母。"""

import base64
from itertools import combinations
import math

import cv2
import numpy as np

# 同时检索浅、深两种配色，使亮桌面或黑背景不会把竞争款完全挤出图库。
_GALLERIES = ("Xbox Wireless Controller black", "Xbox Elite Series 2", "Xbox Series X Wireless Controller white")
GAMEPAD_TERMS = frozenset((_GALLERIES[0], _GALLERIES[2]))
_STANDARD = "Xbox Wireless Controller"
_REFERENCE_SIZE = 224
_PIXEL_BYTES = _REFERENCE_SIZE * _REFERENCE_SIZE * 4


def _ellipses(frame):
    """在局部增强、弱边和强边三种条件下找圆形部件，允许俯拍透视造成的椭圆。"""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    enhanced = cv2.createCLAHE(clipLimit=2, tileGridSize=(8, 8)).apply(gray)
    enhanced = cv2.GaussianBlur(enhanced, (3, 3), .65)
    base = cv2.GaussianBlur(gray, (3, 3), .8)
    width = gray.shape[1]
    planes = (cv2.Canny(enhanced, 45, 110), cv2.Canny(base, 18, 50), cv2.Canny(base, 80, 128),
              cv2.adaptiveThreshold(enhanced, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 15, 8))
    # 黑色键帽在压缩图里边缘常断开。用暗部的两个亮度截面补轮廓，仍须通过完整几何检查。
    if width == _REFERENCE_SIZE:
        planes += tuple(cv2.threshold(base, level, 255, cv2.THRESH_BINARY_INV)[1] for level in (28, 48))
    parts = {}
    for plane in planes:
        contours, _ = cv2.findContours(plane, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
        if len(contours) > 3000:
            continue
        for contour in contours:
            if not .065 * width < len(contour) < 1.45 * width:
                continue
            area = cv2.contourArea(contour)
            if not .00042 * width ** 2 < area < .05 * width ** 2:
                continue
            (x, y), (a, b), _ = cv2.fitEllipse(contour)
            if (.02 * width < a <= b < .32 * width and a > b * .46
                    and area > .72 * math.pi * a * b / 4):
                parts[round(x), round(y), round(a)] = math.sqrt(a * b), complex(x, y)
    # 同一摇杆的中心和外圈只占一个位置，限定下面两两配对的工作量。
    centers, sizes = [], []
    for size, center in sorted(parts.values(), key=lambda item: -item[0])[:72]:
        if all(abs(center - other) >= width * .018 for other in centers):
            centers.append(center)
            sizes.append(size)
    return np.array(centers), np.array(sizes)


def _layout(frame):
    """以方向键圆盘到右摇杆为横轴，归一化旋转和大小。还须吻合左摇杆、右侧四键菱形。"""
    points, sizes = _ellipses(frame)
    if len(points) < 7:
        return None
    # 以下长度以左摇杆到四键中心间距为 1。方向键圆盘到右摇杆约占一半。
    axes = (points[None, :] - points[:, None]) / .51
    span = np.abs(axes)
    width = frame.shape[1]
    # 本机 384/512 像素的画面中，物体约占四成宽时仍可分离全部七个部件。
    # 公开缩略图只有 224 像素，保留原下限，避免把小图的压缩块当成独立按键。
    minimum = .20 if width >= 384 else .226
    possible = ((span > minimum * width) & (span < .72 * width)
                & (sizes[:, None] > .23 * span) & (sizes[:, None] < .46 * span)
                & (sizes[None, :] > .11 * span) & (sizes[None, :] < .39 * span))
    result, best = None, .26
    for pad, stick in zip(*np.nonzero(possible)):
        axis = axes[pad, stick]
        p = (points - points[pad]) / axis
        w = sizes / abs(axis)
        left = ((p.real > -.40) & (p.real < -.10) & (p.imag > -.67)
                & (p.imag < -.16) & (w > .135) & (w < .42))
        if not left.any():
            continue
        joystick = p[np.argmin(np.where(left, abs(p + .23 + .33j), np.inf))]
        panel = np.flatnonzero((p.real > .535) & (p.real < 1.02) & (p.imag < -.02)
                               & (p.imag > -.91) & (w > .05) & (w < .24))
        # 排除密集纹理。小的印刷图案和按键边缘可能会产生多余候选。
        if not 4 <= len(panel) <= 6:
            continue
        for group in combinations(panel, 4):
            keys = p[list(group)]
            ordered = [keys.real.argmin(), keys.imag.argmin(), keys.real.argmax(), keys.imag.argmax()]
            if len(set(ordered)) < 4:
                continue
            keys = keys[ordered]
            west, north, east, south = keys
            horizontal, vertical = east - west, south - north
            center = keys.mean()
            if not (.18 < horizontal.real < .355 and .12 < vertical.imag < .60
                    and abs(horizontal.imag) < .50 * horizontal.real and abs(vertical.real) < .52 * vertical.imag
                    and .622 < center.real < .90 and -.66 < center.imag < -.128
                    and -.215 < joystick.imag - center.imag < .145):
                continue
            # 两条对角线的中点应该重合。保留最接近整体版式的一组。
            error = (abs(west + east - north - south) + abs(horizontal.real - .26)
                     + abs(center.real - .754) + abs(joystick.real + .23))
            if error < best:
                best = error
                result = points[pad], axis, points[pad] + axis * keys, p, w
    return result


def _patches(frame, centers, x_axis, y_axis):
    """按局部方向从原图重采样，避免混入旁边的按键或桌面。"""
    y, x = np.mgrid[-1:1:13j, -1:1:13j]
    z = np.asarray(centers).reshape(-1, 1, 1) + x * x_axis + y * y_axis
    coords = np.stack([z.real, z.imag], axis=-1).reshape(-1, 13, 2).astype(np.float32)
    return cv2.remap(frame, coords, None, cv2.INTER_LINEAR).reshape(-1, 13, 13, 3).astype(np.float32)


def _standard_layout(frame):
    """区分标准款的深色键帽、按键配色与特殊版布局。无足够细节时留给原有近邻判断。"""
    layout = _layout(frame)
    if layout is None:
        return False
    pad, axis, keys, points, widths = layout
    vertical = (keys[3] - keys[1]) / .26
    caps = _patches(frame, keys, axis * .062, vertical * .062)
    # 360 等机型是整颗彩色键帽，中间还有与菜单键等高的大圆键。
    if (np.quantile(caps.max(axis=3), .2) >= 78
            or np.any((abs(points - (.26 - .27j)) < .09) & (widths > .16))):
        return False
    blue, green, red = caps.transpose(3, 0, 1, 2)
    colors = (blue[0] - np.maximum(red[0], green[0]), np.minimum(red[1], green[1]) - blue[1],
              red[2] - np.maximum(blue[2], green[2]), green[3] - np.maximum(red[3], blue[3]))
    strength = np.quantile(colors, .90, axis=(1, 2))
    if np.count_nonzero(strength > 8) >= 3 and strength.mean() > 15 and np.median(colors) < 40:
        return True
    # 单色按键的彩壳款还须有两颗菜单键和下方的分享键，且方向键圆盘比金属精英版暗。
    marks = (.13 - .30j, .41 - .30j, .26 - .20j)
    if not all(np.any((abs(points - mark) < .055) & (widths > .06) & (widths < .14)) for mark in marks):
        return False
    shell = _patches(frame, pad + .25 * axis - .18 * vertical, .06 * axis, .055 * vertical)
    dish = _patches(frame, pad, .10 * axis, .10 * vertical)
    return bool(np.ptp(np.median(shell, axis=(0, 1, 2))) > 35 and np.quantile(dish.mean(axis=3), .70) < 85)


def _local_layout(image):
    """只接收 cloud_crop 在本机重编码的中央图，外部图片不走 OpenCV 解码。"""
    if not isinstance(image, bytes) or not image.startswith(b"\xff\xd8") or len(image) > 256 * 1024:
        return False
    frame = cv2.imdecode(np.frombuffer(image, np.uint8), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
    if frame is None or frame.shape != (416, 512, 3):
        return False
    # 缩图能消除高频纹理。弱光小按键可能被重采样抹掉，再用本机原分辨率复核。
    return _standard_layout(cv2.resize(frame, (384, 312))) or _standard_layout(frame)


def gamepad_queries(image, queries):
    """仅在手柄家族与按键布局一致时换图库，保留精英版竞争，其他机型和背面沿用原路。"""
    if queries and queries[0] == "Xbox 无线手柄" and _local_layout(image):
        return _GALLERIES
    return queries


def _reference(raw):
    """外部缩略图只接收 Swift 隔离解码后的定长 RGBX，不能打开原始文件。"""
    if not isinstance(raw, str) or len(raw) != 4 * ((_PIXEL_BYTES + 2) // 3):
        return None
    try:
        data = base64.b64decode(raw, validate=True)
    except ValueError:
        return None
    if len(data) != _PIXEL_BYTES:
        return None
    rgbx = np.frombuffer(data, np.uint8).reshape(_REFERENCE_SIZE, _REFERENCE_SIZE, 4)
    return cv2.cvtColor(rgbx, cv2.COLOR_RGBA2BGR)


def _independent(first, second):
    """除主流程的文件和 CDN 去重，还排除跨站轻微重压缩或只改变亮度的转载图。"""
    site, _, a = first
    other, _, b = second
    if not site or not other or site == other or cv2.absdiff(a, b).mean() < 4:
        return False
    return cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED)[0, 0] < .995


def _supported(layouts, strong, rival, conflict):
    """几何与整图可由同一对来源证实。若两者分散，另需两个不同站点分别给出强近邻。"""
    for first, second in combinations(layouts, 2):
        high = max(first[1], second[1])
        if conflict + .035 >= high or not _independent(first, second):
            continue
        if high >= .84 and rival <= high + .035:
            return True
        # 彩色款与精英版的整图距离可能更近。其他两站也须分别达到强匹配且未明显落后。
        other = [row for row in strong if rival <= row[1] + .035
                 and _independent(row, first) and _independent(row, second)]
        if any(_independent(a, b) for a, b in combinations(other, 2)):
            return True
    return False


def gamepad_match(image, queries, items, images, scores, *, pixels=None, cancelled=lambda: False):
    """目标与两个独立站点须都满足几何和配色，分值沿用通用双站门槛。"""
    if queries != _GALLERIES or not pixels or cancelled():
        return None
    if not (len(items) == len(images) == len(scores) == len(pixels)) or not _local_layout(image):
        return None
    layouts, strong, rival, conflict = [], [], -1., -1.
    for item, raw, score in zip(items, pixels, scores):
        if cancelled():
            return None
        if type(score) not in (int, float) or not .75 <= score <= 1.001:
            continue
        frame = _reference(raw)
        if frame is None:
            continue
        if item.model != _STANDARD:
            rival = max(rival, score)
            if _standard_layout(frame):
                conflict = max(conflict, score)
            continue
        preview = cv2.resize(frame, (32, 32), interpolation=cv2.INTER_AREA)
        row = item.site, score, preview
        if score >= .84:
            strong.append(row)
        if _standard_layout(frame):
            layouts.append(row)
    if not cancelled() and _supported(layouts, strong, rival, conflict):
        return _STANDARD, "photo"
    return None
