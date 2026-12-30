"""俯拍手柄的局部比对。检索和型号证据分开，不读取品牌、型号印字或按钮字母。"""

import base64
from itertools import combinations
import math

import cv2
import numpy as np

from .phone_catalog import model_family

# 同时检索浅、深两种配色，使亮桌面或黑背景不会把竞争款完全挤出图库。
_GALLERIES = ("Xbox Wireless Controller black", "Xbox Elite Series 2", "Xbox Series X Wireless Controller white")
GAMEPAD_TERMS = frozenset((_GALLERIES[0], _GALLERIES[2]))
# 整颗彩色键帽只用来挑选竞争图库，不能复用标准款的型号证明或手机纠偏通道。
_CLASSIC = ("Xbox 360 controller", "Xbox 无线手柄", "第三方游戏手柄")
_PARALLEL = ("Logitech gamepad", "八位堂手柄", "第三方游戏手柄")
# 对称双摇杆、中央两对小横键的近似款一起查，保留另一家同类图库，共用原有三页。
_LIGHT_PANEL = ("Logitech Wireless Gamepad F710", "Logitech Gamepad F310", "八位堂手柄")
_BLUE_PANEL = (_LIGHT_PANEL[1], _LIGHT_PANEL[0], _LIGHT_PANEL[2])
GAMEPAD_LAYOUT_TERMS = frozenset((_CLASSIC[0], _PARALLEL[0], *_LIGHT_PANEL[:2]))
_STANDARD = "Xbox Wireless Controller"
_REFERENCE_SIZE = 224
_PIXEL_BYTES = _REFERENCE_SIZE * _REFERENCE_SIZE * 4


def _ellipses(frame, extra=()):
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
    for plane in planes + extra:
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


def _layout(frame, extra=()):
    """以下排两个大圆件为横轴归一化，核对左上圆件和右侧四键菱形。此处尚不能区分摇杆与方向键。"""
    points, sizes = _ellipses(frame, extra)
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


def _local_frame(image):
    """只接收 cloud_crop 在本机重编码的中央图，外部图片不走 OpenCV 解码。"""
    if not isinstance(image, bytes) or not image.startswith(b"\xff\xd8") or len(image) > 256 * 1024:
        return None
    frame = cv2.imdecode(np.frombuffer(image, np.uint8), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
    return frame if frame is not None and frame.shape == (416, 512, 3) else None


def _standard_view(frame):
    """缩图排除纹理，原图保留弱光小按键。两次都只使用原来的标准款检查。"""
    return _standard_layout(cv2.resize(frame, (384, 312))) or _standard_layout(frame)


def _local_layout(image):
    """只有标准款布局可以在既有外部独立图源条件下用作型号证据。"""
    frame = _local_frame(image)
    return frame is not None and _standard_view(frame)


def _screen_or_touchpad(frame, center, span):
    """两组按键间有明显的矩形区域时，不把带屏掌机或触控板手柄分入彩键图库。"""
    gray = cv2.GaussianBlur(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (3, 3), 1)
    contours, _ = cv2.findContours(cv2.Canny(gray, 28, 80), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    for contour in contours:
        if cv2.contourArea(contour) < .075 * span ** 2:
            continue
        quad = cv2.approxPolyDP(contour, .035 * cv2.arcLength(contour, True), True)
        if len(quad) != 4 or not cv2.isContourConvex(quad):
            continue
        (x, y), size, _ = cv2.minAreaRect(quad)
        if abs(complex(x, y) - center) < .29 * span and min(size) > .16 * span and max(size) > .30 * span:
            return True
    return False


_RADIUS = np.hypot(*np.mgrid[-6:7, -6:7])


def _colored_caps(frame, keys):
    """从键帽外侧估计色偏。检查键帽靠边一圈的色序，避开字母和小面积彩色印刷。"""
    dx, dy = keys[2] - keys[0], keys[3] - keys[1]
    if not (.55 < abs(dy / dx) < 1.4 and abs((dy / dx).real) < .52):
        return False
    tiles = _patches(frame, keys, .36 * dx, .36 * dy)
    shell = np.median(tiles[:, _RADIUS > 5], axis=(0, 1))
    gain = np.clip(shell.mean() / np.maximum(shell, 25), .55, 2.6)
    ring = tiles[:, (_RADIUS >= 2.3) & (_RADIUS <= 3.3)] * gain
    blue, green, red = ring.transpose(2, 0, 1)
    colors = (blue[0] - np.maximum(red[0], green[0]), np.minimum(red[1], green[1]) - blue[1],
              red[2] - np.maximum(blue[2], green[2]), green[3] - np.maximum(red[3], blue[3]))
    levels = np.median(colors, axis=1)
    return levels.min() > 3 and levels.mean() > 24 and np.count_nonzero(levels > 13) >= 3


def _center_controls(frame, left, keys, vertical):
    """在方向键与四键之间核对两列小横键。面板色只调换近似款顺序或否决冲突，不补报品牌。"""
    span = keys.mean() - left
    # 依方向键至四键的距离和菱形的纵向透视拉正。一个采样格约占标准间距的百分之一。
    y, x = np.mgrid[-.18:.14:33j, -.27:.27:55j]
    grid = left + (.5 + x) * span + y * vertical
    panel = cv2.remap(frame, grid.real.astype(np.float32), grid.imag.astype(np.float32), cv2.INTER_LINEAR)
    gray = cv2.cvtColor(panel, cv2.COLOR_BGR2GRAY)
    level = np.median(gray)
    if level < 82:
        return _PARALLEL
    mask = gray < .67 * level
    count, _, boxes, centers = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    columns = [[], []]
    for i in range(1, count):
        x, y = centers[i] - (27, 18)
        _, _, w, h, area = boxes[i]
        if 8 < abs(x) < 23 and 5 <= w <= 14 and 3 <= h <= 9 and w > h and area >= 14:
            columns[int(x > 0)].append((y, abs(x)))
    if not all(len(column) == 2 for column in columns):
        return _PARALLEL
    # 左右两列要近乎对称，下排略向内收。单个商标、横排一列或矩形四角都不满足。
    a, b = np.array([sorted(column) for column in columns])
    if np.max(np.abs(a - b)) > 4:
        return _PARALLEL
    (top, outer), (bottom, inner) = (a + b) / 2
    if not (-13 <= top <= -1 and 0 <= bottom <= 10 and 8 <= bottom - top <= 17 and 1 < outer - inner < 8):
        return _PARALLEL
    blue, green, red = np.median(panel[~mask], axis=0)
    if level >= 95 and max(blue, green, red) - min(blue, green, red) < 26:
        return _LIGHT_PANEL
    # 亮的中性色在冷光下也会偏蓝，保留原图库。
    if level < 123 and blue > max(green, red) + 24 and blue > red * 1.36:
        return _BLUE_PANEL
    return _PARALLEL


def _colored_gallery(frame):
    """比较左上或左下圆件与右摇杆的环形亮度分布，用中央大圆键独立核对偏置布局。"""
    # 部分彩键在灰度图里与机身等亮，补入饱和度轮廓。仍须找齐三个大圆件和四颗键。
    saturation = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)[:, :, 1]
    extra = tuple(cv2.threshold(saturation, t, 255, cv2.THRESH_BINARY)[1] for t in (65, 115))
    layout = _layout(frame, extra)
    if layout is None:
        return ()
    pad, axis, keys, points, widths = layout
    if not _colored_caps(frame, keys):
        return ()
    upper = np.argmin(abs(points + .23 + .31j))
    indices = [upper, np.argmin(abs(points)), np.argmin(abs(points - .51))]
    diameters = widths[indices]
    if diameters.min() <= .15 or diameters.max() >= .42:
        return ()
    center = (points[upper] + (keys.mean() - pad) / axis) / 2
    if _screen_or_touchpad(frame, pad + center * axis, abs(axis)):
        return ()
    # 摇杆顶面、外缘和基座各自采样。两个位置都很像或都不像时，保留原图库。
    vertical = (keys[3] - keys[1]) / .26
    discs = _patches(frame, pad + axis * points[indices], axis * .146, vertical * .146)
    gray = discs.mean(axis=3)
    profiles = np.stack([np.median(gray[:, np.rint(_RADIUS) == r], axis=1) for r in range(1, 7)], axis=1)
    errors = np.abs(profiles[:2] - profiles[2]).mean(axis=1)
    stick = int(errors.argmin())
    best, other = errors[stick], errors[1 - stick]
    if not (profiles[:, 0].max() < 135 and .68 < diameters[stick] / diameters[2] < 1.47
            and best < 30 and best + 7 < other and best < .75 * other):
        return ()
    guide = np.any((abs(points - center) < .08) & (widths > .16) & (widths < .27))
    if stick == 0 and guide:
        return _CLASSIC
    if stick == 1 and not guide:
        return _center_controls(frame, pad + axis * points[upper], keys, vertical)
    return ()


def gamepad_queries(image, queries):
    """仅在通用词或同类手柄外观一致时换图库，保留其他明确厂牌、机型和原有标准款分流。"""
    if not queries or queries[0] not in ("游戏手柄", "Xbox 无线手柄", "第三方游戏手柄"):
        return queries
    frame = _local_frame(image)
    if frame is None:
        return queries
    if queries[0] == "Xbox 无线手柄" and _standard_view(frame):
        return _GALLERIES
    views = {_colored_gallery(frame), _colored_gallery(cv2.resize(frame, (384, 312)))}
    views.discard(())
    if views == {_CLASSIC} and queries[0] != "第三方游戏手柄":
        return _CLASSIC
    if views and _CLASSIC not in views and queries[0] != "Xbox 无线手柄":
        # 缩小后看不清中键时允许原图细分。两种尺寸对镜头色调判断相反则只用通用图库。
        views.discard(_PARALLEL)
        return views.pop() if len(views) == 1 else _PARALLEL
    return queries


def gamepad_family_guard(queries, value, status):
    """仅限新版式图库，拦住排布冲突的候选。旧式外观至多支持已由其他来源证实的系列。"""
    if not value or status not in {"photo", "photo_series"}:
        return value, status
    if queries == _CLASSIC:
        if value in {"Xbox 360", _STANDARD, "Xbox Elite Series 2"}:
            return "Xbox 手柄", "photo_series"
        if value.startswith(("Sony ", "Nintendo ", "罗技 F")):
            return "", "ambiguous"
    if queries in (_PARALLEL, _LIGHT_PANEL, _BLUE_PANEL) and value.startswith(("Xbox ", "Sony ", "Nintendo ")):
        return "", "ambiguous"
    if ((queries == _LIGHT_PANEL and value == "罗技 F310 手柄")
            or (queries == _BLUE_PANEL and value == "罗技 F710 手柄")):
        return "罗技 F 手柄", "photo_series"
    return value, status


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


def _panel_guard(items, scores, pixels, cancelled):
    """定向双款图库仅可否决。缺竞争款、同文转载、同图翻转均不能据此确认具体型号。"""
    rows = [(item, score, raw) for item, score, raw in zip(items, scores, pixels)
            if item.model and type(score) in (int, float) and -1.001 <= score <= 1.001]
    high = max((score for _, score, _ in rows), default=-1.)
    close = {item.model for item, score, _ in rows if score + .035 >= high}
    if high < .84:
        return None
    paired = all(model_family(name) == "罗技 F 手柄" for name in close)
    sources, rivals = [], set()
    for item, score, raw in rows:
        if cancelled():
            return None
        frame = _reference(raw)
        if frame is None:
            continue
        if paired and model_family(item.model) == "罗技 F 手柄":
            rivals.add(item.model)
        if item.model not in close or score < .75:
            continue
        # 即使另一厂商也使用彩键，最接近的图若清楚显示偏置摇杆，仍不能覆盖目标的对称布局。
        if score >= .84 and _colored_gallery(frame) == _CLASSIC:
            return "", "ambiguous"
        article = getattr(item, "maker_article", b"")
        if not paired or not item.site or type(article) is not bytes or len(article) != 32:
            continue
        preview = cv2.resize(frame, (32, 32), interpolation=cv2.INTER_AREA)
        sources.append(((item.site, score, preview), article))
    if not paired:
        return None
    # 页面失败不能拿仅存的一种型号当胜出。这里只收紧既有的近邻选择。
    if len(rivals) >= 2:
        for (first, a), (second, b) in combinations(sources, 2):
            site, score, image = second
            if (a != b and max(first[1], score) >= .84
                    and _independent(first, second) and _independent(first, (site, score, image[:, ::-1]))):
                return None
    return "", "ambiguous"


def gamepad_match(image, queries, items, images, scores, *, pixels=None, cancelled=lambda: False):
    """目标与两个独立站点须都满足几何和配色，分值沿用通用双站门槛。"""
    if not pixels or cancelled():
        return None
    if not (len(items) == len(images) == len(scores) == len(pixels)):
        return None
    if queries in (_LIGHT_PANEL, _BLUE_PANEL):
        return _panel_guard(items, scores, pixels, cancelled)
    if queries != _GALLERIES or not _local_layout(image):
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
