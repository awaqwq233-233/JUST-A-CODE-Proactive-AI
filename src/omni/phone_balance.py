"""仅用已获准的单帧交叉核对支点、横杆和两端，回答空孔数或等臂天平的轻重。"""

from dataclasses import dataclass
from math import dist
import re
import struct

import numpy as np


_HUES = {"红": (-7, 6), "蓝": (98, 121), "绿": (41, 76), "黄": (23, 34),
         "橙": (10, 16), "紫": (130, 149)}
_TONE = "[" + "".join(_HUES) + "]"
_BEAM = re.compile(
    rf"(?:图[上里中]|看图|看(?:看)?)?(?:这[个根只架张]|那[根个])?"
    rf"(?:(?:小|大|彩色)?(?:树形?|木制|儿童|挂件|吊饰|平衡|跷跷板|天平)?(?:玩具|架子|挂架|天平)的?)?"
    rf"(?P<color>{_TONE})色?的?(?:横杆|横梁|杆子|杆|平衡杆|木杆|杠杆)"
    r"哪一?[边头端侧](?:压得|压的|挂得|看着|看起来|位置|是)?"
    r"(?:比较|更|较)?(?P<height>低|高)(?:一些|一点|些|的)?"
    r"(?:压得|挂得)?(?:较|更|比较)?(?P<target>低|高)的?[那这]一?[边头端侧]"
    r"(?:上面?)?还?(?:空着|留着|有|剩(?:下)?|空|有空着的|空了)"
    r"(?:几个|多少个)(?P<feature>白色的?小?圆?[孔洞])(?:是空的|没挂东西|空着)?[呢啊呀]?")
_WEIGHT = re.compile(
    r"(?:看(?:看)?|按|根据)?(?:图[上里中]?|这张图[上里中]?|画面[上里中]|两次称重|(?:这|那)?[几两三四]架天平[上中]?|天平图[上中]?)"
    r"(?:的|这|这儿的)?(?P<n>[三四五3-5])种(?:不同颜色的?|不同的|彩色的?)?"
    r"(?P<item>积木|小球|砝码|物体|物件|方块|玩具|东西)"
    r"哪一?[种个块只颗](?P=item)?(?:分量|重量|质量)?最(?P<first>重|轻)"
    r"(?:和|又|又是|那)?哪一?[种个块只颗](?P=item)?(?:分量|重量|质量)?最(?P<second>轻|重)[啊呢呀]?")
_SHAPE = (480, 640, 3)
_SOF = b"\xff\xc0\x00\x11\x08" + struct.pack(">HHB", *_SHAPE)


@dataclass(frozen=True)
class _Request:
    """仅保存已明确的比较目标或带颜色的横杆。"""
    mode: str
    first: str
    color: str = ""
    feature: str = ""
    count: int = 0


def _request(question):
    """仅接收完整双问，拒绝指令、转述、引号、控制字符和含糊对象。"""
    if (not isinstance(question, str) or not 10 <= len(question) <= 80 or "。。" in question
            or not re.fullmatch(r"[一-龥3-5３-５ ，,。？?、！!]+", question)):
        return None
    key = re.sub(r"[ ，,。？?、！!]", "", question)
    key = key.translate(str.maketrans("３４５", "345"))
    if key and len(key) % 2 == 0 and key[:len(key) // 2] == key[len(key) // 2:]:
        key = key[:len(key) // 2]
    if ((m := _BEAM.fullmatch(key)) and m["height"] == m["target"]
            and ("空" in key or "没挂东西" in key)):
        return _Request("beam", m["height"], m["color"], m["feature"].replace("的", ""))
    if (m := _WEIGHT.fullmatch(key)) and m["first"] != m["second"]:
        count = int(m["n"]) if m["n"].isascii() else "零一二三四五".index(m["n"])
        return _Request("scale", m["first"], count=count)
    return None


def wants_balance(question: str) -> bool:
    """仅作已获准视觉话轮的分派条件，不开启摄像头或调用任何工具。"""
    return _request(question) is not None


def valid_balance(text: str, question: str) -> bool:
    """只接受同向、同一字段的固定短句。拒绝重复颜色、附言和命令。"""
    req = _request(question)
    if not req or not isinstance(text, str) or len(text) > 60:
        return False
    if req.mode == "beam":
        return bool(re.fullmatch(rf"[左右]端更{req.first}，这一端还空着[0-5]个{req.feature}。", text))
    other = "轻" if req.first == "重" else "重"
    m = re.fullmatch(rf"按天平低的一端更重，({_TONE})色最{req.first}，({_TONE})色最{other}。", text)
    return bool(m and m[1] != m[2])


def _line(xs, ys):
    """以实际横向样本拟合中心线，返回斜率、截距与垂直残差的九成分位。"""
    x = np.asarray(xs, dtype=float)
    y = np.asarray(ys, dtype=float)
    dx = x - x.mean()
    if not dx.any():
        raise ValueError("没有足够的水平跨度")
    slope = float(np.dot(dx, y - y.mean()) / np.dot(dx, dx))
    intercept = float(y.mean() - slope * x.mean())
    return slope, intercept, float(np.quantile(abs(y - (slope * x + intercept)), .90))


def _lower(left, right, pivot, xs, ys, roll=0.0):
    """横杆拟合与两端高差独立测量，两侧杆臂相近且均明确指向同一低端才通过。"""
    x1, y1 = left
    x2, y2 = right
    span = x2 - x1
    if (span < 110 or abs(roll) > .075 or abs((x1 + x2) / 2 - pivot) > .062 * span
            or len(xs) < .25 * span or min(xs) > x1 + .32 * span or max(xs) < x2 - .32 * span):
        return ""
    slope, _, residual = _line(xs, ys)
    ends = (y2 - y1) / span
    if (residual > .023 * span or abs(ends - slope) > .042
            or not .085 <= abs(ends - roll) <= .47 or not .08 <= abs(slope - roll) <= .47):
        return ""
    return "右" if ends > roll else "左"


def _rod_mask(cv, hsv, color, cutoff):
    """用指名颜色隔离横杆，保留完整且明显宽于其他同色块的单个主体。"""
    low, high = _HUES[color]
    mask = cv.inRange(hsv, (max(0, low), cutoff, 62), (high, 255, 255))
    if low < 0:
        mask |= cv.inRange(hsv, (180 + low, cutoff, 62), (179, 255, 255))
    if np.count_nonzero(mask[:, 1:] != mask[:, :-1]) > 12500:
        return None
    contours, _ = cv.findContours(mask, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)
    if len(contours) > 160:
        return None
    large = [c for c in contours if cv.boundingRect(c)[2] > mask.shape[1] * .27]
    if len(large) != 1:
        return None
    x, y, w, h = cv.boundingRect(large[0])
    if (not 214 <= w <= 600 or not .13 < h / w < .62 or min(x, y, mask.shape[1] - x - w, mask.shape[0] - y - h) < 8
            or not .045 < cv.contourArea(large[0]) / (w * w) < .215):
        return None
    surface = np.zeros_like(mask)
    cv.drawContours(surface, large, -1, 255, -1)
    return cv.bitwise_and(mask, surface), (x, y, w, h)


def _post(cv, rod, gray, bounds):
    """用独立于横杆的纵向支撑核对中点和画面倾角，避开悬挂玩具的短色块。"""
    x, y, w, h = bounds
    dark = cv.inRange(gray, 0, 150)
    dark[rod > 0] = 0
    stem = cv.morphologyEx(dark, cv.MORPH_OPEN, np.ones((int(w * .22) | 1, 1), np.uint8))
    cs, _ = cv.findContours(stem, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)
    boxes = [cv.boundingRect(c) for c in cs if cv.contourArea(c) > w * w * .006]
    if len(boxes) != 1:
        return None
    a, b, c, d = boxes[0]
    center = a + c / 2
    if (abs(center - x - w / 2) > .066 * w or not .035 < c / w < .23 or d < .29 * w or d < 3 * c
            or b < y - .04 * w or b >= y + h or b + d < y + h + .085 * w or b + d > gray.shape[0] - 5):
        return None
    strip = stem[b + d // 5:b + 4 * d // 5, a:a + c] > 0
    if not strip.any(axis=1).all():
        return None
    centers = (strip.argmax(axis=1) + c - 1 - strip[:, ::-1].argmax(axis=1)) / 2
    roll, _, residual = _line(np.arange(len(centers)), centers)
    return (center, b, -roll) if abs(roll) < .07 and residual < .022 * w else None


def _holes(cv, mask, width):
    """记录清晰的圆孔内轮廓，拒绝细碎杂物、异常形变和尺度不一致。"""
    contours, tree = cv.findContours(mask, cv.RETR_CCOMP, cv.CHAIN_APPROX_SIMPLE)
    if tree is None or len(contours) > 80:
        return None
    holes = []
    for index, c in enumerate(contours):
        if tree[0, index, 3] < 0 or cv.contourArea(c) < .00015 * width * width:
            continue
        x, y, w, h = cv.boundingRect(c)
        if (not .025 * width < min(w, h) <= max(w, h) < .11 * width
                or min(w, h) / max(w, h) < .65 or not .60 < cv.contourArea(c) / (w * h) < .86):
            return None
        holes.append((x + w / 2, y + h / 2, (w + h) / 4))
    return sorted(holes)


def _occupancy(hsv, mask, closed, site, step, empty):
    """同时检查白孔中心、下缘是否有挂钩穿越、孔下是否实际出现悬挂物。"""
    x, y, r = (round(val) for val in site)
    half = round(.33 * step)
    depth = round(1.01 * step)
    if y < round(2.5 * r) or y + depth >= hsv.shape[0] or x - half < 0 or x + half >= hsv.shape[1]:
        return False
    dy, dx = np.ogrid[-r:r + 1, -r:r + 1]
    core = hsv[y - r:y + r + 1, x - r:x + r + 1][dx * dx + dy * dy < (.58 * r)**2]
    if ((core[:, 1] < 60) & (core[:, 2] > 200)).mean() < .80:
        return False
    if not empty:
        # 被占用的孔必须有穿过下侧的窄缝，不能仅因侧面或上方缺损就认作挂钩。
        below = np.s_[y + r:y + round(2.5 * r), x - r:x + r]
        above = np.s_[y - round(2.5 * r):y - r, x - r:x + r]
        lower_gap = (closed[below] > 0) & (mask[below] == 0)
        upper_gap = (closed[above] > 0) & (mask[above] == 0)
        if (lower_gap.sum() < .055 * r * r or (lower_gap.sum(axis=1) >= 2).sum() < .18 * r
                or lower_gap.sum() <= upper_gap.sum()):
            return False
    roi = np.s_[y + round(1.6 * r):y + depth, x - half:x + half + 1]
    patch = hsv[roi]
    payload = (patch[:, :, 1] >= 106) & (patch[:, :, 2] > 80) & (mask[roi] == 0)
    return payload.mean() < .025 if empty else payload.mean() > .15


def _one_rod(cv, hsv, gray, req, cutoff):
    """从闭孔及闭合细缝后的孔列重建等距挂位，再用支撑杆和两端独立确认方向。"""
    found = _rod_mask(cv, hsv, req.color, cutoff)
    if found is None:
        return None
    mask, (x, y, w, h) = found
    post = _post(cv, mask, gray, (x, y, w, h))
    if not post:
        return None
    pivot, top, roll = post
    free = _holes(cv, mask, w)
    size = (round(1.04 * np.median([hole[2] for hole in free])) if free else round(.028 * w)) | 1
    closed = cv.morphologyEx(mask, cv.MORPH_CLOSE, cv.getStructuringElement(cv.MORPH_ELLIPSE, (size, size)))
    sites = _holes(cv, closed, w)
    if not sites or free is None or len(sites) % 2 or not 4 <= len(sites) <= 10:
        return None
    half = len(sites) // 2
    xs, ys, radii = np.array(sites).T
    gaps = np.diff(np.insert(xs, half, pivot))
    step = float(np.median(gaps))
    slope, intercept, error = _line(xs, ys)
    if (min(gaps) < .79 * step or max(gaps) > 1.24 * step or max(radii) > 1.42 * min(radii)
            or not 3.4 * max(radii) < step < 8 * min(radii) or error > .12 * step
            or not .30 * step < xs[0] - x < 1.18 * step or not .30 * step < x + w - xs[-1] < 1.18 * step
            or not - .18 * step < slope * pivot + intercept - top < 1.4 * step):
        return None
    band = closed[y:y + h, x:x + w] > 0
    columns = np.arange(x, x + w)
    bottom = y + h - 1 - band[::-1].argmax(axis=0)
    valid = (band.sum(axis=0) > .053 * w) & (abs(columns - pivot) > .115 * w)
    low = _lower((xs[0], ys[0]), (xs[-1], ys[-1]), pivot, columns[valid], bottom[valid], roll)
    if not low:
        return None
    vacant = []
    for site in sites:
        empty = any(dist(site[:2], hole[:2]) < .30 * site[2] for hole in free)
        if not _occupancy(hsv, mask, closed, site, step, empty):
            return None
        vacant.append(empty)
    if sum(vacant) != len(free) or all(vacant):
        return None
    return low, vacant, sites


def _beam(cv, image, req):
    """比较两组色阈值下的支点、孔列、空位与杆端，再只数指定半边。"""
    hsv = cv.cvtColor(image, cv.COLOR_BGR2HSV)
    gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY)
    first = _one_rod(cv, hsv, gray, req, 65)
    if not first:
        return ""
    check = _one_rod(cv, hsv, gray, req, 84)
    if (not check or first[:2] != check[:2] or any(dist(a, b) > 3.2 for a, b in zip(first[2], check[2]))):
        return ""
    side, vacant, _ = first
    if req.first == "高":
        side = "右" if side == "左" else "左"
    count = sum(vacant[:len(vacant) // 2] if side == "左" else vacant[len(vacant) // 2:])
    return f"{side}端更{req.first}，这一端还空着{count}个{req.feature}。"


def _bars(cv, gray, cutoff):
    """用水平开运算提取分离的托盘和底座，排除整页标题、边框和较短的积木。"""
    dark = cv.inRange(gray, 0, cutoff)
    if cv.countNonZero(dark) > .41 * dark.size:
        return []
    kernel = np.ones((1, round(gray.shape[1] * .132) | 1), np.uint8)
    long = cv.morphologyEx(dark, cv.MORPH_OPEN, kernel)
    cs, _ = cv.findContours(long, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)
    bars = []
    for c in cs:
        x, y, w, h = cv.boundingRect(c)
        if w > gray.shape[1] * .63 or cv.contourArea(c) < 95:
            continue
        if (not 84 <= w <= 243 or not 6 <= h <= 27 or w < 5 * h
                or min(x, y, gray.shape[1] - x - w, gray.shape[0] - y - h) < 6
                or cv.contourArea(c) < .68 * w * h):
            return []
        # 斜杆偶尔与盘沿末端相接。只认横向开运算后具有盘体厚度的连续核心。
        full = np.flatnonzero((long[y:y + h, x:x + w] > 0).sum(axis=0) >= .74 * h)
        if len(full) < .72 * w or np.diff(full).max(initial=0) > 2:
            return []
        bars.append((x + int(full[0]), y, int(full[-1] - full[0] + 1), h))
    return sorted(bars, key=lambda a:a[1])


def _roll(gray, bars):
    """从每个独立底座的下缘拟合桌面方向，底座不平行时不把相机倾角当称量结果。"""
    slopes = []
    for x, y, w, h in bars[2::3]:
        section = gray[y:y + h + 8, x + w // 8:x + w - w // 8] < 145
        if not section.any(axis=0).all():
            return None
        bottom = section.shape[0] - section[::-1].argmax(axis=0)
        slope, _, noise = _line(np.arange(len(bottom)), bottom)
        if noise > 1.45 or abs(slope) > .075:
            return None
        slopes.append(slope)
    if max(slopes) - min(slopes) > .016:
        return None
    return float(np.median(slopes))


def _lever(gray, bars):
    """成对的托盘、居中底座、立柱和连续斜杆必须同时成立。"""
    (a, b, w, h), (x, y, W, H) = sorted(bars[:2])
    p, q, u, _ = bars[2]
    x1, y1 = a + w / 2, b + h / 2
    x2, y2 = x + W / 2, y + H / 2
    px, py = p + u / 2, (y1 + y2) / 2
    d = x2 - x1
    if (not 1.92 * w < d < 4.2 * w or abs(w - W) > .08 * w or abs(h - H) > 3
            or not .53 * w < u < 1.24 * w or abs((x1 + x2) / 2 - px) > .022 * d
            or not .035 * d < q - max(y1, y2) < .30 * d or not .115 * d < q - py < .34 * d):
        return None
    support = gray[round(py + .05 * d):q, p:p + u] < 160
    if (support.size == 0 or not support[:, int(.44 * u):int(.56 * u)].any(axis=1).all()
            or np.mean(support[:, :round(.18 * u)]) > .08 or np.mean(support[:, -round(.18 * u):]) > .08):
        return None
    # 两端向内扫到支点。可见斜杆必须连续且附着在托盘附近，不能只靠物体高度判断轻重。
    xs = np.arange(round(x1), round(x2))
    prediction = y1 + (y2 - y1) * (xs - x1) / d
    dy = max(8, round(.037 * d))
    rows = np.rint(prediction)[None, :].astype(int) + np.arange(-dy, dy + 1)[:, None]
    if rows.min() < 0 or rows.max() >= gray.shape[0]:
        return None
    ink = gray[rows, xs[None, :]] < 163
    clear = abs(xs - px) > .045 * d
    if not ink[:, clear].any(axis=0).all():
        return None
    interior = (xs > a + w + 2) & (xs < x - 2) & clear
    ys = (rows * ink).sum(axis=0) / np.maximum(ink.sum(axis=0), 1)
    if (not interior.any() or np.mean(abs(ys[interior] - prediction[interior])) > d * .014
            or np.max(ink[:, interior].sum(axis=0)) > .052 * d):
        return None
    return _lower((x1, y1), (x2, y2), px, xs[interior], ys[interior]) or None


@dataclass(frozen=True)
class _Load:
    """一只托盘上的主色、形状与尺度，只在本帧内用于核认反复称量的对象。"""
    hsv: tuple
    ratio: float
    size: float
    outline: np.ndarray


def _load(cv, hsv, mask, bar):
    """仅接收一件在托盘上居中并与托盘接触、轮廓封闭且有清晰主色的物体。"""
    x, y, w, _ = bar
    above = max(0, y - round(.58 * w))
    roi = mask[above:y, x:x + w]
    contours, _ = cv.findContours(roi, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)
    if len(contours) > 60:
        return None
    objects = []
    for c in contours:
        if cv.contourArea(c) < .0008 * w * w:
            continue
        a, b, u, v = cv.boundingRect(c)
        # 斜杆在低侧托盘上缘仅露出短而扁的尾端，单独的其他色块不能排除。
        if min(a, w - a - u) < 3 and v < .082 * w and u > 3.1 * v and b + v > roi.shape[0] - 3:
            continue
        if (not .19 < min(u, v) / w <= max(u, v) / w < .53 or min(u, v) < .69 * max(u, v)
                or b < 3 or abs(a + u / 2 - w / 2) > .075 * w or roi.shape[0] - b - v > 3
                or cv.contourArea(c) < .60 * u * v or cv.contourArea(c) < .91 * cv.contourArea(cv.convexHull(c))):
            return None
        objects.append(c)
    if len(objects) != 1:
        return None
    c = objects[0]
    a, b, u, v = cv.boundingRect(c)
    samples = hsv[above + b:above + b + v, x + a:x + a + u][roi[b:b + v, a:a + u] > 0].astype(float)
    samples[samples[:, 0] > 166, 0]-=180
    median = np.median(samples, axis=0)
    if median[1] < 118 or (abs(samples[:, 0] - median[0]) > 9).mean() > .06:
        return None
    blank = np.zeros_like(roi)
    cv.drawContours(blank, objects, -1, 255, -1)
    if cv.countNonZero(cv.subtract(blank, roi)) > .11 * cv.contourArea(c):
        return None
    patch = blank[b:b + v, a:a + u]
    silhouette = cv.resize(patch, (32, 32), interpolation=cv.INTER_AREA) > 127
    return _Load(tuple(median), u / v, u / w, silhouette)


def _similar(a, b):
    """主色足够接近时，外形、长宽比和相对托盘尺度也要相符。"""
    return (all(abs(x - y) <= tol for x, y, tol in zip(a.hsv, b.hsv, (4.5, 38, 40)))
            and abs(a.ratio - b.ratio) < .12 and abs(a.size - b.size) < .05
            and np.logical_xor(a.outline, b.outline).mean() < .078)


def _identity(existing, load):
    """同色异形或同一读数接近两个对象时拒绝，不把相似外观强行视作同一积木。"""
    near = [i for i, o in enumerate(existing) if abs(load.hsv[0] - o.hsv[0]) < 10]
    if not near:
        existing.append(load)
        return len(existing) - 1
    if len(near) == 1 and _similar(existing[near[0]], load):
        return near[0]
    return None


def _extremes(edges, n):
    """每次只移除唯一没有更重前驱的顶点，环、断链和无法唯一排序都返回空。"""
    todo, order = set(range(n)), []
    while todo:
        light = {b for a, b in edges if a in todo and b in todo}
        candidates = todo - light
        if len(candidates) != 1:
            return None
        top = candidates.pop()
        order.append(top)
        todo.remove(top)
    return order[0], order[-1]


def _weight(cv, image, req):
    """根据相同颜色、外观和多次称量建立有向关系，不由高度直接推断不同天平的轻重。"""
    gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY)
    bars = _bars(cv, gray, 145)
    if not 6 <= len(bars) <= 12 or len(bars) % 3:
        return ""
    roll = _roll(gray, bars)
    if roll is None:
        return ""
    if abs(roll) > .005:
        h, w = gray.shape
        correction = cv.getRotationMatrix2D((w / 2, h / 2), float(np.degrees(np.arctan(roll))), 1)
        image = cv.warpAffine(image, correction, (w, h), borderValue=(255, 255, 255))
        gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY)
        rectified = _bars(cv, gray, 145)
        if len(rectified) != len(bars):
            return ""
        bars = rectified
    hsv = cv.cvtColor(image, cv.COLOR_BGR2HSV)
    alt = _bars(cv, gray, 163)
    if len(alt) != len(bars) or any(dist(a, b) > 4 for a, b in zip(bars, alt)):
        return ""
    b, g, r = cv.split(image)
    masks = (cv.inRange(hsv, (0, 100, 90), (179, 255, 255)),
             cv.inRange(cv.subtract(hsv[:, :, 2], cv.min(cv.min(b, g), r)), 65, 255))
    # 在所有托盘以外复查遗漏的大色块，避免漏算另一次称量或另一个物件。
    remaining = cv.inRange(hsv, (0, 144, 100), (179, 255, 255))
    existing, edges = [], []
    for i in range(0, len(bars), 3):
        low = _lever(gray, bars[i:i + 3])
        if not low or low != _lever(gray, alt[i:i + 3]):
            return ""
        labels = []
        pivot_x = bars[i + 2][0] + bars[i + 2][2] // 2
        pivot_y = round(np.mean([a[1] + a[3] / 2 for a in bars[i:i + 2]]))
        cv.circle(remaining, (pivot_x, pivot_y), round(.15 * bars[i][2]), 0, -1)
        for bar in sorted(bars[i:i + 2]):
            first, other = (_load(cv, hsv, m, bar) for m in masks)
            if first is None or other is None or not _similar(first, other):
                return ""
            idx = _identity(existing, first)
            if idx is None or idx in labels:
                return ""
            labels.append(idx)
            x, y, w, _ = bar
            remaining[max(0, y - round(.58 * w)):y, x:x + w] = 0
        edges.append(tuple(labels if low == "左" else labels[::-1]))
    if cv.countNonZero(remaining) > remaining.size * .05:
        return ""
    extra, _ = cv.findContours(remaining, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)
    if len(extra) > 180 or any(cv.contourArea(c) > .016 * bars[0][2]**2 for c in extra):
        return ""
    if len(existing) != req.count or not (ends := _extremes(edges, req.count)):
        return ""
    names = []
    for idx in ends:
        hue = existing[idx].hsv[0]
        names.append(next((name for name, (start, end) in _HUES.items() if start <= hue <= end), ""))
    if not all(names) or len(set(names)) != 2:
        return ""
    facts = {"重": names[0] + "色最重", "轻": names[1] + "色最轻"}
    other = "轻" if req.first == "重" else "重"
    return f"按天平低的一端更重，{facts[req.first]}，{facts[other]}。"


def balance_answer(jpeg: bytes, question: str) -> str:
    """仅接受已获准的原问与同帧基线 JPEG。不能确认时返回空串。"""
    req = _request(question)
    if (not req or type(jpeg) is not bytes or not 256 <= len(jpeg) <= 256 * 1024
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
        if image is None or image.shape != _SHAPE:
            return ""
        answer = _beam(cv2, image, req) if req.mode == "beam" else _weight(cv2, image, req)
        return answer if valid_balance(answer, question) else ""
    except (cv2.error, ArithmeticError, ValueError):
        return ""
