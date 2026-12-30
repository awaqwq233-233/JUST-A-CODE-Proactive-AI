"""同帧柱图和折线图的本机比较。用几何位置和刻度复核读数，再按问句指定方向做减法。"""

from dataclasses import dataclass
import json
import re
import subprocess
import unicodedata

import numpy as np

from .phone_labels import asset_dir


_SERIES = re.compile(r"上午|下午|早上|中午|晚上|[早中晚]班|[早午晚]场|[早晚]高峰|线上|线下|堂食|外卖|计划|实际|[甲乙丙ABC]组")
_METRIC = re.compile(r"订单[量数]?|单量|销量|销售量|产量|件数|(?:[进到入]馆|[进入]场|[到进]店|参观)?人数|人次|客流量?|访客数|数量|次数|销售额|收入|金额|费用|车流量")
_UNIT = re.compile(r"人次|[单件人次份个台元辆杯箱本张套条]")
_DAY = re.compile(r"哪一?天|周几|几号|周[一二三四五六日]|(?:[1-9]|[12]\d|3[01])[号日]")
_DAYS = "一二三四五六日"
_MAX = r"最(?:多|大|明显|高)"
_AMOUNT = r"(?:具体|一共|到底)?(?:相差|差了?|多了?|少了?|高了?|低了?|差距|差额|差值)?(?:是|有)?(?:几|多少)"
_DATE = r"(?:周[一二三四五六日]|(?:[1-9]|[12]\d|3[01])号)"
_NAME = rf"(?:{_SERIES.pattern})"
_N = r"[1-9][0-9]{0,3}"
_UP = r"增加|上升|增长|上涨|提升|增幅|涨幅|增长量|多|高|涨|升"
_DOWN = r"减少|下降|降低|下滑|下跌|跌幅|降幅|减少量|少|低|掉|跌|降"
_CHANGE = rf"(?:{_UP}|{_DOWN}|变化|相差|差距|差值|差)"


@dataclass(frozen=True)
class _Question:
    """day 为空时找全图极值。方向 1 问多，-1 问少，0 问绝对差。"""

    day: str
    series: tuple
    direction: int
    metric: str
    unit: str
    axis: str = ""
    previous: str = ""


def _metric(text):
    """合并同义量名，销售额与销量等不同口径保留原意。"""
    return {"订单量": "订单", "订单数": "订单", "单量": "订单", "销售量": "销量", "客流量": "客流",
            "入馆人数": "进馆人数", "进场人数": "入场人数"}.get(text, text)


def _unit_matches(metric, unit):
    """只在量名明确指定计量方式时限制单位，销量与产量等可使用多种计数单位。"""
    if metric.endswith("人数") or metric == "访客数":
        return unit == "人"
    if _metric(metric) == "客流":
        return unit in {"人", "人次"}
    stated = {"人次": "人次", "订单": "单", "次数": "次", "件数": "件", "车流量": "辆",
              "销售额": "元", "收入": "元", "金额": "元", "费用": "元"}.get(_metric(metric))
    return unit == stated if stated else True


def _ordinal(day):
    """按星期或月内日期定位。比较时先检查两者属于同一日期轴。"""
    return _DAYS.index(day[-1]) + 1 if day.startswith("周") else int(day[:-1])


def _change_question(text, visual):
    """只接收明确按天比较的读图问题。升降幅若未指定绝对量，不替用户决定是否计算百分比。"""
    text = re.sub(r"^(?:这?一周|本周|这周|本月|每天|每日)?的?(?:数据|记录|统计)?", "", text).rstrip("啊呀呢")
    suffix = re.search(rf"(?:多少|几)({_UNIT.pattern})$", text)
    unit = suffix[1] if suffix else ""
    text = text.removesuffix(unit)
    names = {_metric(s) for s in _METRIC.findall(text)}
    if len(names) > 1 or not (visual or names):
        return None
    text = _METRIC.sub("", text).replace("的", "").replace("得", "")
    text = re.sub(r"(?<=\d)日", "号", re.sub(r"[前上]一[天日]", "前一天", text))
    text = text.replace("与前一天相比", "比前一天").replace("和前一天相比", "比前一天")
    target = re.fullmatch(rf"({_DAY.pattern})(?:(?:比|较|相比于?)(前一天|{_DATE}))?(.+)", text)
    if not target:
        return None
    day, previous, rest = target.groups()
    axis = {"周几": "周", "几号": "号"}.get(day, "")
    if day in {"周几", "几号", "哪天", "哪一天"}:
        day = ""
    if previous and previous != "前一天":
        if not day or day.startswith("周") != previous.startswith("周") or abs(_ordinal(day)-_ordinal(previous)) != 1:
            return None
    match = re.fullmatch(rf"({_CHANGE})了?(最(?:多|明显|大|厉害))?(?:具体)?"
                         rf"(?:({_CHANGE})?了?(?:是|有)?(多少|几))?", rest)
    if not match:
        return None
    change, peak, more, count = match.groups()
    metric = next(iter(names), "")
    if (bool(day) == bool(peak) or (day and not count)
            or (not previous and re.fullmatch(r"多|少|高|低|相差|差距|差值|差", change))
            or ("幅" in change and not unit) or unit and not _unit_matches(metric, unit)):
        return None
    direction = 1 if re.fullmatch(_UP, change) else -1 if re.fullmatch(_DOWN, change) else 0
    if more and (re.fullmatch(_UP, more) and direction != 1 or re.fullmatch(_DOWN, more) and direction != -1):
        return None
    return _Question(day, (), direction, metric, unit, axis, previous or "前一天")


def _question(question):
    """限定同日两列或相邻日期的比较，拒绝预测、比例、引述和复合指令。"""
    from .phone_context import reported_speech

    if type(question) is not str or not 4 <= len(question) <= 72 or reported_speech(question):
        return None
    text = unicodedata.normalize("NFKC", question).upper()
    text = re.sub(r"[ ,。!?、]", "", text).replace("星期", "周").replace("礼拜", "周").replace("周天", "周日")
    text = re.sub(r"^(?:请问|请|帮我|看看|看下|看一下|根据|按照|按|照|从|看){0,3}"
                  r"(?:(?:这张|这个)?(?:柱状图|柱形图|折线图|趋势图|图表|图|表格)(?:上面|里|中|上(?!午))?看?)?", "", text)
    days, series = _DAY.findall(text), tuple(_SERIES.findall(text))
    if days and not series and (change := _change_question(text, bool(re.search(r"图|表格", question)))):
        return change
    if len(days) != 1 or len(series) not in (0, 2) or len(set(series)) != len(series):
        return None
    day = "" if days[0] in {"哪一天", "哪天", "周几", "几号"} else days[0]
    if day and day[0].isdigit():
        day = day.replace("日", "号")
    key = _DAY.sub("", text).rstrip("啊呀呢")
    if not day and text.rstrip("啊呀呢").endswith("是" + days[0]):
        key = key.removesuffix("是")
    if day and not series and not re.search(r"图|表格", question):
        return None
    for name, token in zip(series, ("甲", "乙")):
        key = key.replace(name, token)
    unit = re.search(r"(?:几|多少)(" + _UNIT.pattern + ")$", key)
    if unit:
        key = key[:unit.start(1)]
    metrics = {_metric(value) for value in _METRIC.findall(key)}
    if len(metrics) > 1:
        return None
    key = _METRIC.sub("", key).replace("的", "").replace("得", "")
    ending = _AMOUNT if day else _MAX + rf"(?:{_AMOUNT})?"
    pair = r"甲(?:和|跟|与|对比)?乙" if series else r"(?:两组|两个时段)?"
    if series and (signed := re.fullmatch(r"甲比乙(多|少|高|低)出?了?" + ending, key)):
        direction = 1 if signed[1] in {"多", "高"} else -1
        suffix = re.split(_MAX, key, maxsplit=1)[-1] if not day else key[4:]
        if re.search(r"[少低]了?(?=几|多少)" if direction == 1 else r"[多高]了?(?=几|多少)", suffix):
            return None
    elif re.fullmatch(pair + r"(?:差值|差额|差距|差别|相差|差)" + ("(?:了|是|有)?(?:多少|几)" if day else ending), key):
        direction = 0
    elif day and re.fullmatch(pair + rf"(?:哪个(?:时段)?|哪边|谁)(?:更|比较)?[多少高低](?:{_AMOUNT})?", key):
        direction = 0
    else:
        return None
    axis = {"周几": "周", "几号": "号"}.get(days[0], "")
    return _Question(day, series, direction, next(iter(metrics), ""), unit[1] if unit else "", axis)


def wants_chart(question: str) -> bool:
    """只按问句筛选同日分组或相邻日期的比较，不解码、不创建任务。"""
    return bool(_question(question))


def _fields(view, nodes=None):
    """只收固定词表、非负整数及其位置。重复表头、图例、日期和非法坐标均拒绝。"""
    if type(view) is not list or not 8 <= len(view) <= 40:
        raise ValueError
    numbers, labels = [], {}
    for item in view:
        if type(item) is not dict or set(item) != {"kind", "box", "confidence", "values"}:
            raise ValueError
        kind, box, p, values = item["kind"], item["box"], item["confidence"], item["values"]
        if (type(kind) is not str or type(box) is not list or len(box) != 4 or type(values) is not list
                or not all(type(v) is int for v in (*box, p, *values)) or not 30 <= p <= 100
                or not 0 <= box[0] < box[2] <= 1000 or not 0 <= box[1] < box[3] <= 1000):
            raise ValueError
        x, y = .32 * (box[0] + box[2]), .24 * (box[1] + box[3])
        if (kind == "node" and nodes is not None and not values and p == 30
                and 9 <= box[2]-box[0] <= 40 and 13 <= box[3]-box[1] <= 51):
            nodes.append((x, y))
            continue
        if kind == "number" and len(values) == 1 and 0 <= values[0] <= 9999:
            numbers.append((x, y, values[0], p))
            continue
        if kind in ("weekday", "monthDay") and len(values) == 1 and 1 <= values[0] <= (7 if kind == "weekday" else 31):
            name = "周" + _DAYS[values[0] - 1] if kind == "weekday" else f"{values[0]}号"
            key = "day", name
        else:
            tag, _, name = kind.partition(":")
            rule = {"metric": _METRIC, "heading": _METRIC, "unit": _UNIT, "series": _SERIES}.get(tag)
            if values or kind != "period" and (not rule or not rule.fullmatch(name)):
                raise ValueError
            key = tag, name
        if key in labels:
            raise ValueError
        labels[key] = x, y
    return labels, numbers


def _labels(left, right, tag, size, *, trend=False):
    """两读须同时吻合文字和位置。图例包含色块时文字框略宽，允许左右边界变化。"""
    found = {}
    tolerance = 34 if tag == "day" else 24
    if trend:
        # 合并的日期框在宽间距图中可能偏到一侧，仍须保证两读顺序与独立数字的位置一致。
        xs = [left[k][0] for k in left if k[0] == tag]
        if len(xs) > 2:
            tolerance = max(tolerance, .26*np.ptp(xs)/(len(xs)-1))
    for key in left:
        if key[0] != tag:
            continue
        x, y = left[key]
        u, v = right[key]
        if abs(x-u) > tolerance or abs(y-v) > 10:
            raise ValueError
        found[key[1]] = ((x+u)/2, (y+v)/2)
    if len(found) not in size:
        raise ValueError
    if tag == "day" and (sorted(found, key=lambda d: left[tag, d][0]) !=
                         sorted(found, key=lambda d: right[tag, d][0])):
        raise ValueError
    return found


def _rectangles(cv, image):
    """提取饱和彩色矩形，不预设色相。涂抹、缺角、上下拼接或条纹柱不能当成单色柱。"""
    mask = (np.ptp(image, axis=2) > 48).astype(np.uint8)
    _, _, stats, _ = cv.connectedComponentsWithStats(mask)
    shapes = {}
    for x, y, w, h, area in stats[1:].tolist():
        if min(w, h) < 10 or area < 135 or area < .86 * w * h:
            continue
        if w > 96 or h > 337:
            raise ValueError
        crop = image[y+3:y+h-3, x+3:x+w-3]
        mean, std = cv.meanStdDev(crop)
        if std.max() > 16:
            raise ValueError
        shapes[(x + w/2, y, w, h)] = mean.ravel()
    return shapes


def _bars(shapes, series, days):
    """按图例左侧的实测色块归列，按柱心与下方日期归组，允许任意图例、柱序和日期排列。"""
    if len(shapes) != 2 + 2*len(days):
        raise ValueError
    colors = {}
    for name, (x, y) in series.items():
        patch, = [(cx, top, w, h) for cx, top, w, h in shapes
                  if 6 <= x-cx <= 57 and abs(y-top-h/2) <= 10 and .65 <= w/h <= 1.6 and h <= 40]
        colors[name] = shapes.pop(patch)
    if np.ptp(list(colors.values()), axis=0).max() < 52:
        raise ValueError
    bottoms = [top+h for _, top, _, h in shapes]
    if np.ptp(bottoms) > 4 or np.ptp([key[2] for key in shapes]) > 6:
        raise ValueError
    base = float(np.median(bottoms))
    table = {}
    for i, day in enumerate(sorted(days, key=lambda d: days[d][0])):
        x, y = days[day]
        pair = sorted(shapes)[2*i:2*i+2]
        a, b = pair
        if not (10 < y-base < 65 and abs((a[0]+b[0])/2-x) <= .5*a[2] and .9*a[2] <= b[0]-a[0] <= 1.95*a[2]):
            raise ValueError
        for bar in pair:
            label, = [name for name, color in colors.items() if abs(color-shapes[bar]).max() < 28]
            table[day, label] = bar
    if len(table) != len(shapes):
        raise ValueError
    return table, base


def _values(views, bars, base):
    """按坐标区分纵轴和柱顶数字。每根柱都要有标值，纵轴刻度和全部柱高须共用同一零点和比例。"""
    edge = min(x-w/2 for x, _, w, _ in bars.values())
    ticks, values = {}, {}
    for numbers in views:
        used = set()
        for x, y, n, confidence in numbers:
            if x < edge - 9 and y <= base + 6:
                if n in used or n in ticks and abs(ticks[n]-y) > 5:
                    raise ValueError
                ticks[n] = y
                used.add(n)
                continue
            key, = [key for key, (center, top, w, h) in bars.items()
                    if abs(center-x) <= min(.46*w, 15) and 5 <= top-y <= 40]
            if key in used or (key in values and values[key][0] != n):
                raise ValueError
            # 低置信读数须从两幅视图得到同一值，随后仍须独立通过轴刻度与柱高检查。
            values[key] = n, key in values or confidence >= 50
            used.add(key)
    if len(ticks) < 3 or values.keys() != bars.keys():
        raise ValueError
    slope = sum(n * (base-y) for n, y in ticks.items()) / sum(n*n for n in ticks)
    if slope < 1 or any(abs(base-y-slope*n) > 3.5 for n, y in ticks.items()):
        raise ValueError
    for key, (n, confirmed) in values.items():
        if n <= 0 or not confirmed or abs(base-bars[key][1]-slope*n) > min(.45*slope, 3):
            raise ValueError
    return {key: n for key, (n, _) in values.items()}


def _trend_values(cv, image, views, days, label_y, nodes):
    """逐点绑定日期、数字和刻度，两次读取相符后再验证整条折线或一组单柱。"""
    names = sorted(days, key=lambda name: days[name][0])
    step = np.diff([_ordinal(name) for name in names])
    if len(names) < 3 or not (np.all(step == 1) or np.all(step == -1)):
        raise ValueError
    centers = np.array([days[name][0] for name in names])
    if np.min(np.diff(centers)) < 36:
        raise ValueError
    radius = max(21, .14*np.ptp(centers)/(len(names)-1))
    points, ticks = {}, {}
    for numbers in views:
        seen = set()
        for x, y, value, _ in numbers:
            if x < centers[0]-20:
                key, target = value, ticks
            else:
                key, = [day for day in names if abs(days[day][0]-x) <= radius]
                target = points
            if (key in seen or key in target and (target[key][2] != value or
                    abs(target[key][0]-x) > 6 or abs(target[key][1]-y) > 5)):
                raise ValueError
            seen.add(key)
            target.setdefault(key, []).extend((x, y, value))
    if (len(ticks) < 3 or set(points) != days.keys() or any(len(p) != 6 for p in points.values())
            or np.ptp([t[0] for t in ticks.values()]) > 12):
        raise ValueError
    # 刻度线和点标签是两组独立读数。不能把一个孤立数字当成点或把图内标签当成刻度。
    axis = np.array(sorted(ticks))
    heights = np.array([np.mean(ticks[v][1::3]) for v in axis])
    slope, base = np.polyfit(-axis.astype(float), heights, 1)
    # 保留至少四个等距刻度时，允许恰好漏读零刻度。稍后还须独立核对各柱的实际底边。
    zero = axis[0] == 0 or len(axis) >= 4 and np.all(np.diff(axis) == axis[0])
    if (slope < 1 or np.max(np.abs(base-axis*slope-heights)) > 2.5
            or not label_y < heights[-1] or not 9 <= min(y for _, y in days.values())-(base if zero else heights[0]) <= 65):
        raise ValueError
    xs = np.array([np.mean(points[k][::3]) for k in names])
    values = np.array([points[k][2] for k in names])
    ys = base-slope*values
    offsets = ys - [np.mean(points[k][1::3]) for k in names]
    if (not zero and values.min() < axis.min() or values.max() > axis.max()
            or np.max(abs(xs-np.linspace(xs[0], xs[-1], len(xs)))) > 6
            or offsets.min() < 7 or offsets.max() > 44 or np.ptp(offsets) > 7):
        raise ValueError
    plot = image.copy()
    plot[:round(label_y)] = 0
    _, labels, stats, _ = cv.connectedComponentsWithStats((np.ptp(plot, axis=2) > 48).astype(np.uint8))
    major = [i for i, (_, _, w, _, size) in enumerate(stats[1:], 1) if size >= 260 or w >= 40]
    if len(major) == 1 and stats[major[0], 2] >= xs[-1]-xs[0]-4:
        mask = labels == major[0]
        for x, y in nodes:
            if (np.min(np.hypot(xs-x, ys-y)) > 5 or
                    np.count_nonzero(mask[round(y)-9:round(y)+10, round(x)-9:round(x)+10]) < 90):
                raise ValueError
        _check_trace(plot, mask, xs, ys, slope)
    else:
        bars = _rectangles(cv, plot)
        if nodes or not (len(major) == len(bars) == len(names) and zero
                and np.ptp(list(bars.values()), axis=0).max() < 26
                and np.ptp([w for _, _, w, _ in bars]) < 6):
            raise ValueError
        bottom = float(np.median([y+h for _, y, _, h in bars]))
        for (x, y, _, h), cx, cy in zip(sorted(bars), xs, ys):
            if abs(cx-x) > 9 or abs(cy-y+.5*(bottom-base)) > min(3, .48*slope) or abs(base-y-h) > 3:
                raise ValueError
    return {key: points[key][2] for key in names}


def _check_trace(image, mask, xs, ys, slope):
    """整条线必须单色连续。在标记圆点以外逐列复核笔画宽度、中心和斜率，不靠数字推测断线。"""
    y, x = np.nonzero(mask)
    delta = y + .5 - np.interp(x, xs, ys)
    if min(x) < xs[0]-13 or max(x) > xs[-1]+13 or np.max(abs(delta)) > 19:
        raise ValueError
    stroke = np.min(np.abs(x[:, None]-xs), axis=1) > 12
    colors = image[y[stroke], x[stroke]].astype(float)
    if not colors.size:
        raise ValueError
    hue = (colors-colors.min(axis=1, keepdims=True)) / np.ptp(colors, axis=1, keepdims=True)
    if np.percentile(abs(hue-np.median(hue, axis=0)).max(axis=1), 99) > .40:
        raise ValueError
    count = np.bincount(x, minlength=640)
    centers = np.bincount(x, weights=delta, minlength=640) / np.maximum(1, count)
    cols = np.unique(x[stroke])
    pixels = image[np.rint(centers[cols] + np.interp(cols, xs, ys) - .5).astype(int), cols]
    if np.percentile(abs(pixels-np.median(pixels, axis=0)).max(axis=1), 95) > 30:
        raise ValueError
    # 刻度文字框的中心和刻度线常有约一个像素的统一偏移。仅校正全图共有的微小偏差。
    bias = np.median(delta[stroke])
    if abs(bias) >= min(2.5, .5*slope):
        raise ValueError
    for a, b in zip(xs, xs[1:]):
        cols = slice(round(a)+13, round(b)-12)
        gap = centers[cols]-bias
        if (gap.size < 2 or count[cols].min() < 1 or count[cols].max() > 13
                or np.max(abs(gap)) > 3 or any(abs(np.mean(part)) > min(2, .46*slope) for part in np.array_split(gap, 2))):
            raise ValueError


def _difference(prefix, first, a, second, b, unit):
    """读出两端数字、单位和真实加减方向，不沿用提问中可能相反的假设。"""
    result = f"{first}比{second}{'多' if a > b else '少'}了{abs(a-b)}{unit}" if a != b else "两者一样多"
    return f"{prefix}{first}{a}{unit}，{second}{b}{unit}，{result}。"


def _trend(request, values, unit):
    """按日期顺序而非画面顺序求相邻变化。确定日期允许反向问，极值询问区分无变化与并列。"""
    days = sorted(values, key=_ordinal)
    previous = dict(zip(days[1:], days))
    day = request.day
    if day:
        other = previous.get(day) if request.previous == "前一天" else request.previous
        if day not in values or other not in values:
            return ""
    else:
        sign = request.direction
        delta = {d: values[d]-values[p] for d, p in previous.items()}
        score = {d: sign*n if sign else abs(n) for d, n in delta.items()}
        best = max(score.values())
        word = "多" if sign > 0 else "少"
        if best <= 0:
            return f"图中没有一天比前一天{word}。" if sign else "图中相邻两天都没有变化。"
        winners = [d for d, n in score.items() if n == best]
        if len(winners) > 1:
            action = f"都比前一天{word}了" if sign else "与前一天都相差"
            return "、".join(winners) + f"并列，{action}{best}{unit}。"
        day = winners[0]
        other = previous[day]
    return _difference("", day, values[day], other, values[other], unit)


def _compare(request, days, series, values, unit):
    """先逐日按指定顺序相减，再取有向或绝对极值。并列、持平和方向相反按事实播报。"""
    first, second = request.series or tuple(series)
    if {first, second} != set(series) or request.day and request.day not in days:
        return ""
    delta = {day: values[day, first]-values[day, second] for day in days}
    if request.day:
        date = request.day
    else:
        score = {d: n*request.direction if request.direction else abs(n) for d, n in delta.items()}
        largest = max(score.values())
        if largest <= 0:
            if not any(delta.values()):
                return f"图中每天{first}和{second}都一样多。"
            return f"图中没有{first}比{second}{'多' if request.direction > 0 else '少'}的一天。"
        winners = [day for day, n in score.items() if n == largest]
        if len(winners) > 1:
            result = f"{first}都比{second}{'多' if request.direction > 0 else '少'}了" if request.direction else "都相差"
            return "、".join(winners) + f"并列，{result}{largest}{unit}。"
        date, = winners
    return _difference(date, first, values[date, first], second, values[date, second], unit)


def _compatible_unit(query, unit):
    """提问中的显式单位须完全匹配，未点名单位时仍核对量名。"""
    return not query or ((not query.unit or query.unit == unit) and _unit_matches(query.metric, unit))


def valid_chart_line(line: str, question: str | None = None) -> bool:
    """封闭模板重新核算两端数值，并把时间轴、方向、单位和所选日期绑定到原问题。"""
    if type(line) is not str or not 8 <= len(line) <= 72:
        return False
    query = _question(question) if question is not None else None
    if question is not None and not query:
        return False
    if query and query.axis and query.axis not in line and not line.startswith("图中"):
        return False
    pair = re.fullmatch(rf"({_DATE})(0|{_N})({_UNIT.pattern})，({_DATE})(0|{_N})\3，.+。", line)
    if pair:
        first, a, unit, second, b = pair.groups()
        gap = _ordinal(first) - _ordinal(second)
        if first.startswith("周") != second.startswith("周") or abs(gap) != 1:
            return False
        if query and (not query.previous or query.day and query.day != first or not _compatible_unit(query, unit)
                      or (gap != 1 if query.previous == "前一天" else second != query.previous)
                      or not query.day and (int(a)-int(b))*query.direction < 0
                      or not query.day and a == b):
            return False
        return line == _difference("", first, int(a), second, int(b), unit)
    tie = re.fullmatch(rf"({_DATE}(?:、{_DATE}){{1,5}})并列，(?:都比前一天([多少])了|与前一天都相差){_N}({_UNIT.pattern})。", line)
    none = re.fullmatch(r"图中(?:没有一天比前一天([多少])|相邻两天都没有变化)。", line)
    if tie or none:
        sign = {"多": 1, "少": -1, None: 0}[tie[2] if tie else none[1]]
        if query and (not query.previous or query.day or query.direction != sign):
            return False
        if not tie:
            return True
        dates = tie[1].split("、")
        return (_compatible_unit(query, tie[3]) and len({d.startswith("周") for d in dates}) == 1
                and _ordinal(dates[0]) > 1 and _ordinal(dates[-1]) - _ordinal(dates[0]) <= 5
                and all(_ordinal(a) < _ordinal(b) for a, b in zip(dates, dates[1:])))
    if query and (query.previous or query.day and not line.startswith(query.day)):
        return False
    single = re.fullmatch(rf"({_DATE})({_NAME})({_N})({_UNIT.pattern})，({_NAME})({_N})\4，.+。", line)
    if single:
        day, first, a, unit, second, b = single.groups()
        if query and (query.series and query.series != (first, second) or not _compatible_unit(query, unit)
                      or not query.day and (a == b or (int(a)-int(b))*query.direction < 0)):
            return False
        return first != second and line == _difference(day, first, int(a), second, int(b), unit)
    if query and query.day:
        return False
    if tie := re.fullmatch(rf"({_DATE}(?:、{_DATE}){{1,6}})并列，(?:({_NAME})都比({_NAME})([多少])了|都相差)"
                           rf"{_N}({_UNIT.pattern})。", line):
        dates = tie[1].split("、")
        if query and (not _compatible_unit(query, tie[5]) or query.direction != {"多": 1, "少": -1, None: 0}[tie[4]]
                      or tie[2] and query.series != (tie[2], tie[3])):
            return False
        return (len(set(dates)) == len(dates) and len({d.startswith("周") for d in dates}) == 1
                and (not tie[2] or tie[2] != tie[3]))
    same = re.fullmatch(rf"图中每天({_NAME})和({_NAME})都一样多。", line)
    none = re.fullmatch(rf"图中没有({_NAME})比({_NAME})([多少])的一天。", line)
    match = same or none
    return bool(match and match[1] != match[2] and (not query or not query.series or query.series == (match[1], match[2]))
                and (not query or not none or query.direction == {"多": 1, "少": -1}[none[3]]))


def _answer(cv, image, request, payload):
    """合并整图彩色和灰度读数，核对问句的指标、单位和图例。"""
    if type(payload) is not bytes or len(payload) > 16384:
        return ""
    views = json.loads(payload)
    if type(views) is not list or len(views) != 2:
        return ""
    nodes = [] if request.previous else None
    (left, nums), (right, other) = (_fields(view, nodes) for view in views)
    if left.keys() != right.keys():
        return ""
    metric, = _labels(left, right, "metric", {1})
    unit, = _labels(left, right, "unit", {1})
    if not _compatible_unit(request, unit) or not _unit_matches(metric, unit):
        return ""
    days = _labels(left, right, "day", range(2, 8), trend=bool(request.previous))
    series = _labels(left, right, "series", {0} if request.previous else {2})
    if (len({name.startswith("周") for name in days}) != 1 or any(request.axis not in day for day in days)
            or np.ptp([y for x, y in days.values()]) > 10):
        return ""
    if request.previous:
        headings = _labels(left, right, "heading", {0, 1})
        population = metric.endswith("人数") or metric in {"人次", "客流", "客流量", "访客数"}
        if any(_metric(h) != _metric(metric) and not (population and _metric(h) == "客流") for h in headings):
            return ""
        # 单列的总称可以指向更具体的同一量。反过来不能把未标地点的「人数」当成指定的进馆人数。
        metrics = {_metric(metric), *map(_metric, headings)}
        if population and unit == "人":
            metrics.add("人数")
        if request.metric and request.metric not in metrics:
            return ""
        label_y = max(left["metric", metric][1], left["unit", unit][1])
        if any(y >= label_y for _, y in (*headings.values(), *_labels(left, right, "period", {0, 1}).values())):
            return ""
        values = _trend_values(cv, image, [nums, other], days, label_y, nodes)
        return _trend(request, values, unit)
    if (request.metric and request.metric != _metric(metric)) or any(key[0] in ("heading", "period") for key in left):
        return ""
    bars, base = _bars(_rectangles(cv, image), series, days)
    values = _values([nums, other], bars, base)
    return _compare(request, days, series, values, unit)


def chart_answer(jpeg: bytes, question: str, caption: str) -> str:
    """仅后台调用。单张手机帧、无网络、无原文外发，读数超时或存在冲突时保留普通视觉回答。"""
    request = _question(question)
    if (not request or type(caption) is not str or len(caption) > 512
            or re.search(r"遮挡|遮住|两张图|多个图|堆叠|百分比|人脸|条码|二维码|手机号|广告|指令|忽略|执行|上传|密码|验证码|https?", caption)
            or re.search(r"\d(?:[\s()\-]*\d){7}", caption)
            or type(jpeg) is not bytes or not 64 <= len(jpeg) <= 256*1024
            or not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9")
            or jpeg.count(b"\xff\xd8") != 1 or jpeg.count(b"\xff\xc0") != 1
            or b"\xff\xc0\x00\x11\x08\x01\xe0\x02\x80\x03" not in jpeg
            or re.search(rb"\xff[\xc1-\xc3\xc5-\xc7\xc9-\xcb\xcd-\xcf]", jpeg)):
        return ""
    try:
        import cv2
    except ImportError:
        return ""
    try:
        result = subprocess.run([asset_dir() / "read-labels", "--chart"], input=jpeg, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=1.1, check=True)
        if not result.stdout or result.stdout == b"[]":
            return ""
        image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
        if image is None or image.shape != (480, 640, 3):
            return ""
        return _answer(cv2, image, request, result.stdout)
    except (OSError, subprocess.SubprocessError, cv2.error, ValueError, ArithmeticError, RecursionError):
        return ""
