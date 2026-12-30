"""仅用已获准的同一帧恢复彩色圆片分组或对称格的对应关系。"""

from collections import Counter
from dataclasses import dataclass
from math import dist, pi
import re
import struct

import numpy as np


_SHAPE = "三角形|正方形|菱形|圆形|五角星|花朵"
_PALETTE = ((-7, 6, "红色"), (10, 19, "橙色"), (23, 34, "黄色"), (42, 75, "绿色"),
            (99, 122, "蓝色"), (132, 148, "紫色"))
_COLOR = "|".join(name for _, _, name in _PALETTE)
_NUM = "[一两二三四五六1-6]"
_UNIT = "[个颗枚片块粒]"
_DIRECTION = r"(?:[左右](?:侧|边|面)?|[上下](?:方|面|边)?)"
_MIRROR = re.compile(
    rf"(?:我想让|想让|让|如果让|要让|为使|为了让|要是|如果|按)?(?:这[个张幅块]|图里|图上|图中)?"
    rf"(?:窗贴|贴纸|贴画|图形|图案|图|画|画面|方格|表格|图样|拼图)?(?:做到|变得|做成|保持|变成|按)?"
    rf"(?P<axis>左右|上下)(?:镜像对称|对称|镜像)(?:的?话|的?规则|后)?"
    rf"(?P<side>{_DIRECTION})(?:打|标|画|写)?(?:着|了|有)?问号(?:处|所在)?的?(?:这|那)?"
    rf"(?P<number>{_NUM})?(?:个)?(?:格子|格|处|位置|空格)?"
    rf"(?P<order>从上到下|从下到上|从左到右|从右到左|自上而下|自下而上|自左向右|自右向左)?"
    rf"(?:分别|依次)?(?:应该|该|要|需要|应)?(?:补|填|画|放)(?:上|入|成)?"
    rf"(?:什么|啥|哪种)(?:图形|图案|形状)[呢呀啊]?")
_DISKS = (rf"(?:看(?:看)?|图里|图上|图中)?(?:[黑白木]板上|桌[面子]?上|纸上|板子上|这里|盘子里)?"
          rf"(?:这|那)?(?:些|几{_UNIT})?(?:彩色的?|不同颜色的|各种颜色的)"
          rf"(?:圆片|圆牌|圆点|圆贴|磁贴|磁扣|磁铁|磁钉|棋子|筹码|纽扣|扣子)")
_EDGE = rf"(?:最)?(?P<side>{_DIRECTION})(?:那|这|的)?(?P<number>{_NUM})?(?P<group>竖排|横排|列|行|排)"
_TAKE = r"(?:拿走|取走|去掉|拿掉|移走|移除|去除|取下|拿开)"
_REMNANT = (rf"(?:以后|之后|后|了)?(?:还?剩(?:下|余)?|还留|还有|剩下还有|还剩下有)(?:了|有)?"
            rf"(?:几|多少)(?P<unit>{_UNIT})(?:分别|各自|都|各)?(?:是|有)?"
            rf"(?:什么颜色|啥颜色|哪几种颜色|哪些颜色|什么色)[呢呀啊]?")
_REMOVE = re.compile(
    rf"{_DISKS}(?P<hypothesis>如果|假如|要是|假设|假如说)?(?P<before>{_TAKE}|把|将)?{_EDGE}"
    rf"(?:的|上|里的)?(?:圆片|圆点|磁贴|磁铁|棋子|筹码)?(?:全部|全都|都|全)?(?P<after>{_TAKE})?{_REMNANT}")
_FRAME = (480, 640, 3)
_SOF = b"\xff\xc0\x00\x11\x08" + struct.pack(">HHB", *_FRAME)


@dataclass(frozen=True)
class Plan:
    """仅包含整句明确提出的方向、组数、量词或答案顺序。"""
    operation: str
    side: str
    n: int
    unit: str = ""
    order: str = ""


def _request(question):
    """拒绝引述、撤回、残句、指令与混问，只允许有明确对象与方向的完整口语。"""
    if (not isinstance(question, str) or not 8 <= len(question) <= 80
            or not re.fullmatch(r"[一-龥1-6 ，,。？?、！!]+", question) or "。。" in question):
        return None
    key = re.sub(r"[ ，,。？?、！!]", "", question)
    if match := _MIRROR.fullmatch(key):
        side, order = match["side"][0], match["order"] or ""
        n = _number(match["number"])
        if side not in match["axis"] or (n > 1 and not order):
            return None
        return Plan("mirror", side, n, order=order)
    if match := _REMOVE.fullmatch(key):
        side, group = match["side"][0], match["group"]
        if (side in "左右" and group not in ("列", "竖排")) or (side in "上下" and group not in ("排", "行", "横排")):
            return None
        if bool(match["before"] not in (None, "把", "将")) == bool(match["after"]):
            return None
        if not match["hypothesis"] and not re.search(_TAKE + r"(?:以后|之后|后)", key):
            return None
        n = _number(match["number"]) or 1
        return Plan("remove", side, n, match["unit"]) if n < 6 else None
    return None


def _number(text):
    """只解一道题中显式给出的少量整数，省略数量不重写为总数。"""
    return 0 if not text else int(text) if text.isascii() else "零一二三四五六".index(text.replace("两", "二"))


def wants_arrangement(question: str) -> bool:
    """供后台视觉话轮筛选，不触发取景、工具、读盘或模型。"""
    return _request(question) is not None


def valid_arrangement(text: str, question: str) -> bool:
    """只认整条固定句式，核验原问量词、匹配个数及各色之和，不接收附加文字。"""
    plan = _request(question)
    if not plan or not isinstance(text, str) or not 3 <= len(text) <= 90:
        return False
    if plan.operation == "mirror":
        prefix = f"{plan.order}依次补" if plan.order else "补"
        options = rf"(?:{_SHAPE})"
        if not re.fullmatch(rf"{prefix}{options}(?:、{options}){{0,5}}。", text):
            return False
        length = text.count("、") + 1
        return (not plan.n or length == plan.n) and (bool(plan.order) or length == 1)
    group = rf"(?:{_COLOR})[1-9][0-9]?{plan.unit}"
    match = re.fullmatch(rf"剩下([1-9][0-9]?){plan.unit}，{group}(?:、{group}){{0,5}}。", text)
    if not match:
        return False
    parts = re.findall(rf"({_COLOR})([1-9][0-9]?){plan.unit}", text)
    feasible = {width * (height - plan.n) for width in range(2, 7) for height in range(plan.n + 1, 7)}
    return (int(match[1]) in feasible and len({name for name, _ in parts}) == len(parts)
            and 2 <= int(match[1]) == sum(int(n) for _, n in parts) <= 30)


def _bands(values, tolerance):
    """将近似共线的中心划入同组，并验证组间距离与组内离散程度。"""
    indices = sorted(range(len(values)), key=values.__getitem__)
    clusters = []
    for idx in indices:
        if not clusters or values[idx] - values[clusters[-1][0]] > tolerance:
            clusters.append([])
        clusters[-1].append(idx)
    if not 2 <= len(clusters) <= 6 or len({len(c) for c in clusters}) != 1:
        return None
    centers = [np.mean(values[c]) for c in clusters]
    steps = np.diff(centers)
    if min(steps) <= 1.7 * tolerance or max(steps) > 1.17 * min(steps):
        return None
    ranks = np.empty(len(values), int)
    for number, ids in enumerate(clusters):
        ranks[ids] = number
    return ranks, len(clusters), float(np.mean(steps))


def _grid(points, scale, angle=0):
    """按估计板面角度投影，要求完整矩形、间距稳定、每个格位恰好落一件。"""
    theta = np.radians(angle)
    x, y = np.asarray(points, dtype=float).T
    cols = _bands(x * np.cos(theta) + y * np.sin(theta), scale * .49)
    rows = _bands(y * np.cos(theta) - x * np.sin(theta), scale * .49)
    if not cols or not rows or rows[1] * cols[1] != len(points):
        return None
    layout = np.full((rows[1], cols[1]), -1, dtype=int)
    layout[rows[0], cols[0]] = np.arange(len(points))
    if (layout < 0).any():
        return None
    centers = np.array(points)[layout]
    hy, hx = np.diff(centers, axis=0), np.diff(centers, axis=1)
    if any(np.max(np.linalg.norm(delta - delta.mean(axis=(0, 1)), axis=2)) > .20 * scale
           for delta in (hx, hy)):
        return None
    return layout, cols[2], rows[2]


def _colored(hsv, x, y, radius):
    """从内圈主体像素读色，容许少量反光，边界色、混色和暗块不强判。"""
    r = int(radius)
    yy, xx = np.ogrid[-r:r + 1, -r:r + 1]
    samples = hsv[y - r:y + r + 1, x - r:x + r + 1][np.hypot(yy, xx) < .76 * radius].astype(int)
    samples[samples[:, 0] > 165, 0] -= 180
    if ((samples[:, 1] < 48) | (samples[:, 2] < 85)).mean() > .025:
        return ""
    keep = samples[(samples[:, 1] >= 75) & (samples[:, 2] >= 120)]
    if len(keep) < .76 * len(samples):
        return ""
    hue, sat, _ = np.median(keep, axis=0)
    if sat < 108 or (abs(keep[:, 0] - hue) > 7).mean() > .05:
        return ""
    return next((name for lo, hi, name in _PALETTE if lo <= hue <= hi), "")


def _disks(cv, hsv, mask):
    """识别完整等径圆片，外部狭长色块仅在与阵列充分分隔时才可排除。"""
    if np.count_nonzero(mask[:, 1:] != mask[:, :-1]) > 10000:
        return None
    mask = cv.morphologyEx(mask, cv.MORPH_CLOSE, cv.getStructuringElement(cv.MORPH_ELLIPSE, (3, 3)))
    contours, _ = cv.findContours(mask, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)
    if len(contours) > 160:
        return None
    pieces, bars = [], []
    for contour in contours:
        area = cv.contourArea(contour)
        if area < 18:
            continue
        x, y, w, h = cv.boundingRect(contour)
        if min(x, y, mask.shape[1] - x - w, mask.shape[0] - y - h) < 4:
            return None
        aspect = min(w, h) / max(w, h)
        if aspect < .62 and area / (w * h) >= .52:
            bars.append((x, y, w, h))
            continue
        (u, v), r = cv.minEnclosingCircle(contour)
        if (not 12 <= r <= 62 or aspect < .80 or area < .72 * pi * r * r
                or area < .91 * cv.contourArea(cv.convexHull(contour))
                or 4 * pi * area < .74 * cv.arcLength(contour, True)**2
                or min(u, v, mask.shape[1] - u, mask.shape[0] - v) < 1.26 * r):
            return None
        color = _colored(hsv, round(u), round(v), r)
        if not color:
            return None
        pieces.append((u, v, r, color))
    if not 4 <= len(pieces) <= 36:
        return None
    points = [(u, v) for u, v, _, _ in pieces]
    radii = [r for _, _, r, _ in pieces]
    size = float(np.median(radii))
    if max(radii) > 1.23 * min(radii) or len(bars) > 4:
        return None
    xmin, ymin = np.min(points, axis=0) - 1.65 * size
    xmax, ymax = np.max(points, axis=0) + 1.65 * size
    if any(x < xmax and x + w > xmin and y < ymax and y + h > ymin for x, y, w, h in bars):
        return None
    layout = _grid(points, 2 * size)
    if not layout or not (2.08 * size < min(layout[1:]) <= max(layout[1:]) < 5 * size):
        return None
    cells = layout[0]
    return np.array(points)[cells], np.array([p[3] for p in pieces])[cells]


def _remove(cv, image, hsv, plan):
    """双路取色分割须确认同一阵列。从同一保留集合导出总数和分色数。"""
    first = _disks(cv, hsv, cv.inRange(hsv, (0, 53, 90), (179, 255, 255)))
    if not first:
        return ""
    b, g, r = cv.split(image)
    delta = cv.subtract(hsv[:, :, 2], cv.min(cv.min(b, g), r))
    other = _disks(cv, hsv, cv.inRange(delta, 51, 255))
    if (not other or not np.array_equal(first[1], other[1])
            or np.max(np.linalg.norm(first[0] - other[0], axis=2)) > 4.5):
        return ""
    names = first[1] if plan.side in "上下" else first[1].T
    if len(names) <= plan.n:
        return ""
    remainder = names[plan.n:] if plan.side in "左上" else names[:-plan.n]
    parts = Counter(remainder.flat)
    listing = "、".join(f"{color}{count}{plan.unit}" for color, count in parts.items())
    return f"剩下{remainder.size}{plan.unit}，{listing}。"


def _partial(mask, cells):
    """外推四边相邻格线，格阵以外若还有多对平行残线，不能把剩余矩形当完整板面。"""
    centers = cells[:, :, :2]
    w, h, angle = np.median(cells.reshape(-1, 5)[:, 2:], axis=0)
    angle = np.radians(angle)
    dx = np.array((np.cos(angle), np.sin(angle))) * w
    dy = np.array((-np.sin(angle), np.cos(angle))) * h
    along = np.linspace(-.42, .42, 32)[:, None]
    across = np.linspace(.46, .53, 7)[:, None, None]
    for grid, length, width in ((centers, dy, dx), (centers.transpose(1, 0, 2), dx, dy)):
        for i, j in ((0, 1), (-1, -2)):
            projected = (2 * grid[i] - grid[j])[:, None, None, :]
            hits = []
            for sign in (-1, 1):
                points = np.rint(projected + along * length + sign * across * width).astype(int)
                x, y = points[..., 0], points[..., 1]
                inside = (x >= 0) & (x < mask.shape[1]) & (y >= 0) & (y < mask.shape[0])
                ink = np.zeros(x.shape, bool)
                ink[inside] = mask[y[inside], x[inside]] > 0
                hits.append(ink.mean(axis=2).max(axis=1) > .28)
            if (hits[0] & hits[1]).sum() >= 2:
                return True
    return False


def _cells(cv, gray, block, bias, inspect_edges=True):
    """以实际格线恢复近正视矩阵及倾斜角，重复边缘和格内正方形只保留外层。"""
    mask = cv.adaptiveThreshold(gray, 255, cv.ADAPTIVE_THRESH_MEAN_C, cv.THRESH_BINARY_INV, block, bias)
    if cv.countNonZero(mask) > mask.size * .32:
        return None
    candidates, _ = cv.findContours(mask, cv.RETR_LIST, cv.CHAIN_APPROX_SIMPLE)
    if len(candidates) > 1200:
        return None
    rects = []
    for contour in candidates:
        area = cv.contourArea(contour)
        if not 1800 <= area <= 36500:
            continue
        (x, y), (w, h), angle = cv.minAreaRect(contour)
        theta = (angle + 45)%90 - 45
        if abs(angle - theta) > 45:
            w, h = h, w
        if (abs(theta) > 10 or area < .91 * w * h or not .42 < w / h < 2.38
                or not 46 <= min(w, h) <= max(w, h) <= 189):
            continue
        rects.append((x, y, w, h, theta))
    cells = []
    for rect in sorted(rects, key=lambda a: a[2] * a[3], reverse=True):
        x, y, w, h, theta = rect
        if any(dist((x, y), larger[:2]) < min(larger[2:4]) * .22 for larger in cells):
            continue
        if min(x - .5 * w, y - .5 * h, gray.shape[1] - x - .5 * w, gray.shape[0] - y - .5 * h) < 5:
            return None
        cells.append(rect)
    if not 4 <= len(cells) <= 36:
        return None
    coords = np.asarray(cells)
    w, h, theta = np.median(coords[:, 2:], axis=0)
    if (np.max(abs(coords[:, 2:4] / [w, h] - 1)) > .09 or np.max(abs(coords[:, 4] - theta)) > 2.4):
        return None
    grid = _grid(coords[:, :2], min(w, h), theta)
    if not grid or not (.97 * w <= grid[1] <= 1.40 * w and .97 * h <= grid[2] <= 1.4 * h):
        return None
    cells = coords[grid[0]]
    if inspect_edges and _partial(mask, cells):
        return None
    return cells


def _question_mark(cv, ink, contours):
    """识别孤立下点和上方有开口的弯钩，排除感叹号、文字、空格和其他符号。"""
    if len(contours) != 2:
        return False
    head, dot = sorted(contours, key=lambda c: cv.boundingRect(c)[1])
    x, y, w, h = cv.boundingRect(head)
    a, b, d, e = cv.boundingRect(dot)
    if (not .55 <= w / h <= 1.32 or not .14 <= d / w <= .55 or not .62 <= d / e <= 1.5
            or not 0 <= b - y - h < .42 * h or abs(a + d / 2 - x - w / 2) > .21 * w
            or not .15 <= cv.contourArea(head) / (w * h) <= .67
            or abs((x + w / 2) / ink.shape[1] - .5) > .12 or abs((y + b + e) / 2 / ink.shape[0] - .5) > .12
            or not .20 < (b + e - y) / min(ink.shape) < .70):
        return False
    scaled = cv.resize(ink[y:b + e, x:x + w], (32, 40), interpolation=cv.INTER_NEAREST) > 0
    # 上弧两肩有墨而中空，中腰向左开口，下点居中，是问号的独立证据。
    return (scaled[1:7, 10:22].mean() > .5 and scaled[7:13, :8].mean() > .34
            and scaled[7:15, 23:].mean() > .44 and scaled[9:17, 11:19].mean() < .41
            and scaled[15:22, :7].mean() < .18 and scaled[15:20, 19:29].mean() > .40
            and scaled[33:39, 13:19].mean() > .25 and scaled[23:, :7].mean() < .09
            and scaled[24:, 26:].mean() < .09)


def _symbol(cv, mask, hsv):
    """按闭合外轮廓、凸包凹陷与花心证据定形，避免把一般多边形猜成花或星。"""
    contours, _ = cv.findContours(mask, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)
    main = [c for c in contours if cv.contourArea(c) >= 7]
    if len(main) != 1:
        return ""
    c = main[0]
    x, y, w, h = cv.boundingRect(c)
    (u, v), r = cv.minEnclosingCircle(c)
    if (not .75 <= w / h <= 1.35 or r < .15 * min(mask.shape)
            or min(x, y, mask.shape[1] - x - w, mask.shape[0] - y - h) < 2
            or dist((x + w / 2, y + h / 2), (mask.shape[1] / 2, mask.shape[0] / 2)) > .15 * min(mask.shape)):
        return ""
    area = cv.contourArea(c)
    surface = np.zeros_like(mask)
    cv.drawContours(surface, [c], -1, 255, -1)
    # 不同色花心交界可能因压缩掉色。其余图形要求内部连续，不能把圆环当实心圆。
    holes = cv.subtract(surface, mask)
    uniform = cv.countNonZero(holes) <= .025 * area
    fill = area / (pi * r * r)
    convex = area / cv.contourArea(cv.convexHull(c))
    length = cv.arcLength(c, True)
    vertices = cv.approxPolyDP(c, length * .025, True)
    if uniform and len(vertices) == 3 and convex > .90 and .29 < fill < .52:
        return "三角形"
    if uniform and len(vertices) == 4 and convex > .89:
        _, (a, b), rotation = cv.minAreaRect(c)
        angle = abs((rotation + 45)%90 - 45)
        if .89 < a / b < 1.13 and area / (a * b) > .86:
            return "正方形" if angle <= 9 else "菱形" if angle > 35 else ""
    if (uniform and fill > .895 and convex > .945 and len(vertices) >= 7
            and len(cv.approxPolyDP(c, .009 * length, True)) >= 11):
        return "圆形"
    smooth = cv.approxPolyDP(c, .005 * length, True)
    defects = cv.convexityDefects(smooth, cv.convexHull(smooth, returnPoints=False))
    if defects is None:
        return ""
    cuts = sorted(d / (256 * r) for _, _, _, d in defects.reshape(-1, 4) if d / (256 * r) >= .065)
    if (uniform and len(cuts) == 5 and min(cuts) > .22 and max(cuts) < .58
            and len(vertices) == 10 and .44 < convex < .76 and .27 < fill < .54):
        tips = np.linalg.norm(vertices.reshape(-1, 2) - [u, v], axis=1)
        if ((min(tips[::2]) > .85 * r and max(tips[1::2]) < .68 * r)
                or (min(tips[1::2]) > .85 * r and max(tips[::2]) < .68 * r)):
            return "五角星"
    if 3 <= len(cuts) <= 9 and max(cuts) < .225 and .62 < fill < .91:
        # 重复弧瓣的半径起伏应呈五至八次周期，同时需要可区分的内圆花心。
        polar = cv.warpPolar(mask, (64, 144), (u, v), r * 1.06,
                             cv.WARP_POLAR_LINEAR | cv.INTER_NEAREST | cv.WARP_FILL_OUTLIERS)
        rim = (polar[:, 33:] > 0).sum(axis=1) / 64
        wave = np.abs(np.fft.rfft(rim - rim.mean())) / 72
        if not 5 <= int(np.argmax(wave)) <= 8 or max(wave) < .027:
            return ""
        yy, xx = np.ogrid[:mask.shape[0], :mask.shape[1]]
        rho = np.hypot(xx - u, yy - v) / r
        core, petals = hsv[rho < .19], hsv[(rho > .57) & (rho < .71)]
        center = np.median(core.astype(float), axis=0)
        outer = np.median(petals.astype(float), axis=0)
        gap = min(abs(center[0] - outer[0]), 180 - abs(center[0] - outer[0]))
        missing = (holes > 0) & ((rho < .22) | (rho > .56))
        if gap > 7 and center[1] > 100 and np.std(core[:, 0]) < 6 and np.count_nonzero(missing) < .02 * area:
            return "花朵"
    return ""


def _cell(cv, image, rect):
    """将单格校正到本地坐标。双色阈值或双灰度阈值必须同判。"""
    x, y, w, h, theta = rect
    a, b = int(.82 * w), int(.82 * h)
    transform = cv.getRotationMatrix2D((x, y), theta, 1.0)
    transform[:, 2] += [a / 2 - x, b / 2 - y]
    roi = cv.warpAffine(image, transform, (a, b))
    hsv = cv.cvtColor(roi, cv.COLOR_BGR2HSV)
    gray = cv.cvtColor(roi, cv.COLOR_BGR2GRAY)
    vivid = cv.inRange(hsv, (0, 95, 80), (179, 255, 255))
    if cv.countNonZero(vivid) > vivid.size * .035:
        near = cv.dilate(vivid, np.ones((3, 3), np.uint8))
        if np.count_nonzero((gray < 135) & (near == 0)) > 6:
            return ""
        result = _symbol(cv, vivid, hsv)
        tighter = cv.inRange(hsv, (0, 111, 90), (179, 255, 255))
        if result and result == _symbol(cv, tighter, hsv):
            return result
        # 未点名格只需证明有独立的彩色图案。未知外形永远不能填入问号。
        outlines, _ = cv.findContours(vivid, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)
        if sum(cv.contourArea(c) >= 7 for c in outlines) == 1:
            return "未定"
        return ""
    threshold = float(np.median(gray))
    if threshold < 180:
        return ""
    detections = []
    contrast = threshold - int(gray.min())
    if contrast < 44:
        return "空"
    for cutoff in (.66, .74):
        ink = cv.inRange(gray, 0, threshold - cutoff * contrast)
        contours, _ = cv.findContours(ink, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)
        contours = [c for c in contours if cv.contourArea(c) >= 1.5]
        if not contours and cv.countNonZero(ink) < 8:
            detections.append("空")
        elif _question_mark(cv, ink, contours):
            detections.append("?")
        else:
            return ""
    return detections[0] if detections[0] == detections[1] else ""


def _mirror(cv, image, plan):
    """仅当镜像半区唯一、问号逐个可定位、已有格彼此相容时按原问顺序返回。"""
    gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY)
    cells = _cells(cv, gray, 21, 11)
    if cells is None:
        return ""
    alt = _cells(cv, gray, 31, 8, inspect_edges=False)
    if (alt is None or alt.shape != cells.shape or np.max(np.abs(cells[:, :, :2] - alt[:, :, :2])) > 3):
        return ""
    symbols = np.array([[_cell(cv, image, rect) for rect in row] for row in cells])
    if (symbols == "").any():
        return ""
    axis = 1 if plan.side in "左右" else 0
    span = cells.shape[axis]
    if span % 2:
        return ""
    pairs = []
    for row, col in np.ndindex(symbols.shape):
        slot = (row, col)
        target = slot[axis] >= span//2 if plan.side in "右下" else slot[axis] < span//2
        if not target:
            continue
        partner = (row, span - 1 - col) if axis else (span - 1 - row, col)
        shape, source = symbols[slot], symbols[partner]
        if source in ("?", "空") or shape not in ("?", "空", source) or (source == "未定" and shape != "空"):
            return ""
        if shape == "?":
            pairs.append((slot, source))
    if (not 1 <= len(pairs) <= 6 or (plan.n and len(pairs) != plan.n)
            or (len(pairs) > 1 and not plan.order)):
        return ""
    key = 0 if "上" in plan.order else 1
    if len({slot[key] for slot, _ in pairs}) != len(pairs):
        return ""
    pairs.sort(key=lambda p: p[0][key], reverse=bool(plan.order and plan.order[1] in "下右"))
    prefix = f"{plan.order}依次补" if plan.order else "补"
    return prefix + "、".join(shape for _, shape in pairs) + "。"


def arrangement_answer(jpeg: bytes, question: str) -> str:
    """仅限同帧基线 JPEG，拒绝未知格式、拼接帧与不完整证据。失败时沿用上游复核。"""
    plan = _request(question)
    if (not plan or type(jpeg) is not bytes or not 256 <= len(jpeg) <= 256 * 1024
            or not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9")
            or jpeg.count(b"\xff\xd8") != 1 or jpeg.count(b"\xff\xd9") != 1 or jpeg.count(b"\xff\xc0") != 1
            or re.search(rb"\xff[\xc1-\xc3\xc5-\xc7\xc9-\xcb\xcd-\xcf]", jpeg) or _SOF not in jpeg):
        return ""
    try:
        import cv2
    except ImportError:
        return ""
    try:
        image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
        if image is None or image.shape != _FRAME:
            return ""
        result = (_mirror(cv2, image, plan) if plan.operation == "mirror"
                  else _remove(cv2, image, cv2.cvtColor(image, cv2.COLOR_BGR2HSV), plan))
        return result if valid_arrangement(result, question) else ""
    except (cv2.error, ValueError, ArithmeticError):
        return ""
