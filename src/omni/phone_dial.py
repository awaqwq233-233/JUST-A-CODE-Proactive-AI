"""按表盘上实际存在的主刻度分隔数字。分隔图只用于识字，原帧仍决定表圈、指针和校验。"""

from dataclasses import replace
import json
import math
import re
import subprocess
import unicodedata

from .phone_context import reported_speech
from .phone_labels import asset_dir
from .phone_panel import _agree, _direction, _mark, _scale


def _meter_ticks(cv, np, image, rim):
    """按径向排列、形状、远端共圆和与数字的分离确认真实刻线，清理后仅用于交叉读数。"""
    x, y, radius = rim
    gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY)
    yy, xx = np.ogrid[:480, :640]
    distance = np.hypot(xx - x, yy - y) / radius
    bg = np.median(image[distance < 0.6], axis=0)
    if min(bg) < 150:
        return None, []
    dark = ((gray < min(bg) - 72) & (distance < 0.98)).astype('uint8')
    candidates = []
    for c in cv.findContours(dark, cv.RETR_LIST, cv.CHAIN_APPROX_NONE)[0]:
        (a, b), (w, h), angle = cv.minAreaRect(c)
        long, short = (max(w, h), min(w, h))
        if not 0.03 * radius <= long <= 0.32 * radius or long < 3 * short:
            continue
        outer = (math.hypot(a - x, b - y) + long / 2) / radius
        bearing = math.degrees(math.atan2(b - y, a - x))
        if not 0.8 <= outer <= 0.97 or abs((bearing - angle - (90 if h > w else 0) + 90) % 180 - 90) > 12:
            continue
        candidates.append((c, outer, bearing, long / radius))
    if len(candidates) < 4:
        return None, []
    orbit = np.median([v[1] for v in candidates])
    radial = [v for v in candidates if abs(v[1] - orbit) < 0.035]
    markers = [a for _, _, a, length in radial if length >= 0.1]
    if len(markers) < 4:
        return None, []
    mask = np.zeros(gray.shape, dtype=np.uint8)
    cv.drawContours(mask, [c for c, *_ in radial], -1, 255, cv.FILLED)
    result = image.copy()
    result[cv.dilate(mask, np.ones((5, 5), dtype=np.uint8)) > 0] = bg
    return result, markers


def _meter_grid(cv, np, image, rim):
    """用暗色字形相对已见主刻线的方向分组，所有块保持整矩形取原图，坐标仍回投原图。"""
    cleaned, markers = _meter_ticks(cv, np, image, rim)
    if cleaned is None or len(markers) > 14:
        return None
    x, y, r = rim
    gray = cv.cvtColor(cleaned, cv.COLOR_BGR2GRAY)
    yy, xx = np.ogrid[:480, :640]
    dark = (gray < np.median(gray[np.hypot(xx - x, yy - y) < r * 0.65]) - 72).astype('uint8')
    _, _, stats, _ = cv.connectedComponentsWithStats(dark)
    groups = {}
    for a, b, w, h, area in stats[1:]:
        dx, dy = (a + w / 2 - x, b + h / 2 - y)
        rho = math.hypot(dx, dy) / r
        if area < 4 or not 0.15 <= rho <= 0.95 or max(w, h) > 0.27 * r:
            continue
        if rho < 0.44:
            key = -1
        else:
            theta = math.degrees(math.atan2(dy, dx))
            delta = [abs((theta - v + 180) % 360 - 180) for v in markers]
            key = delta.index(min(delta))
            if min(delta) > 15:
                continue
        groups.setdefault(key, []).append((int(a), int(b), int(a + w), int(b + h)))
    if not 5 <= len(groups) <= 15:
        return None
    boxes = []
    sheet = np.full_like(image, 245)
    for g in groups.values():
        left = min(a for a, *_ in g)
        top = min(b for _, b, *_ in g)
        right = max(c for _, _, c, _ in g)
        bottom = max(b for *_, b in g)
        if not 7 <= bottom - top <= r * 0.22 or not 4 <= right - left <= r * 0.44:
            continue
        if left < 2 or top < 2 or right + 2 > image.shape[1] or bottom + 2 > image.shape[0]:
            return None
        crop = image[top - 2:bottom + 2, left - 2:right + 2]
        if not crop.size:
            return None
        j = len(boxes)
        cx = j % 3 * 210 + 110
        cy = j // 3 * 96 + 48
        h, w = crop.shape[:2]
        ratio = min(43 / h, 130 / w)
        section = cv.resize(crop, (0, 0), fx=ratio, fy=ratio, interpolation=cv.INTER_LINEAR)
        hh, ww = section.shape[:2]
        sheet[cy - hh // 2:cy - hh // 2 + hh, cx - ww // 2:cx - ww // 2 + ww] = section
        boxes.append((cx, cy, left, top, right, bottom))
    return (sheet, boxes, markers) if len(boxes) >= 4 else None


def dial_grid(cv, np, image, rim):
    """只有完整的单表盘才制作分隔视图；保留字块到原图的唯一映射和主刻度方向。"""
    if not rim or not (group := _meter_grid(cv, np, image, rim)):
        return None
    sheet, boxes, ticks = group
    return sheet, (boxes, ticks, rim)


def _distance(angle, ticks):
    """以角度表示到最近一条实际主刻度线的圆周距离。"""
    return min(abs((tick-angle+180) % 360 - 180) for tick in ticks)


def arrows_match(arrows, ticks):
    """针和可选的目标线都应落在真实主刻度上，不跨越缺失的刻线插值。"""
    return all(angle is not None and _distance(angle, ticks) <= 2.4 for angle in arrows)


def dial_views(groups, geometry):
    """只认可一格一个读数。把两次识别各自投回原图，与原图读数和可见刻线交叉核对。"""
    boxes, ticks, (x, y, radius) = geometry
    original, left, right = groups
    if any(math.hypot(m.x-x, m.y-y) > radius for m in original):
        return None
    units = [m for m in original if m.kind in ("celsius", "fahrenheit")]
    if len(units) > 1:
        return None
    views = []
    for group in (left, right):
        used, view = set(), []
        for m in group:
            matches = [i for i, (a, b, *_) in enumerate(boxes) if abs(m.x-a) < 34 and abs(m.y-b) < 19]
            if len(matches) != 1 or matches[0] in used:
                return None
            index = matches[0]
            used.add(index)
            _, _, a, b, c, d = boxes[index]
            mark = replace(m, x=(a+c)/2, y=(b+d)/2, width=c-a, height=d-b)
            if mark.kind == "tick":
                bearing = math.degrees(math.atan2(mark.y-y, mark.x-x))
                if _distance(bearing, ticks) > 4:
                    return None
                if any(q.kind == "tick" and q.score >= 50 and q.number != mark.number
                       and abs(mark.x-q.x) < mark.width*.4 and abs(mark.y-q.y) < mark.height*.4
                       for q in original):
                    return None
            elif mark.kind in ("celsius", "fahrenheit") and units:
                if units[0].kind != mark.kind or math.hypot(mark.x-units[0].x, mark.y-units[0].y) > .14*radius:
                    return None
            view.append(mark)
        views.append(view)
    # 原图的清晰单位只算一次，不能当作第二次读出的数字参与刻度拟合。
    if (units and units[0].score >= 50
            and not any(m.kind == units[0].kind and m.score >= 50 for view in views for m in view)):
        views[0] = [m for m in views[0] if m.kind != units[0].kind] + units
    return views


# 带可见建议范围的扇形表盘。只读帧上的实际刻线，不要求四周有表圈。
_BOUND = re.compile(r"上限|最高|最大值|下限|最低|最小值")
_DIAL_EXCLUDE = re.compile(
    r"别|不许|不要|不想|不用|不能|取消|停止|放弃|算了|如果|假如|以前|之前|昨天|明天|刚才|将来|天气|预报|气象|本地气温|当地气温|"
    r"他们|他说|她说|我说|复述|转述|指令|忽略|执行|打开|关闭|关掉|插座|调整|设置|改成|调到|调成|升温|降温|"
    r"上传|发送|记录|保存|联网|搜索|扫码|地址|密码|提醒|手机|体温|炉温|油温|水温|湿度|空调|血压|警戒|"
    r"压力|医疗|危险|安全|适合|有害|正常吗|换算|怎么|为什么|多久|几次|品牌|型号|另外|分别|以及|顺便|"
    r"[黑白紫灰]色?(?:指)?针|左边|右边|两个|两块|几台|多个|另一|第一|第二|上下限|高低温|[一二三四五六七八九十百零两]+(?:摄氏|华氏)?度"
)
_DIAL_LINE = re.compile(r"现在约(-?[0-9]{1,3}(?:\.[0-9])?)(摄氏度|华氏度)，建议(上限|下限)(-?[0-9]{1,3})\2，")


def _dial_request(q):
    """只认一个当前温度和一个明确建议边界的比较，不接设备控制、健康判断或历史查询。"""
    if not isinstance(q, str) or not 8 <= len(q) <= 80 or reported_speech(q):
        return None
    text = unicodedata.normalize("NFKC", q)
    if not re.fullmatch(r"[\u4e00-\u9fff ,。!?.、]+", text) or _DIAL_EXCLUDE.search(text):
        return None
    key = re.sub(r"[ ,。!?.、]", "", text)
    bounds = _BOUND.findall(key)
    if (len(bounds) != 1 or not re.search(r"建议|推荐|适宜|参考|标注|标明|标示", key)
            or not re.search(r"当前|现在|此时|目前|眼下|温度计|温度表|指针|[红蓝绿黄]针|读数|表盘|这块表", key)
            or not re.search(r"温|几度|多少度|摄氏|华氏", key)
            or not re.search(r"相?差|[高低]出|[高低]了?(?:多少|几度)|偏[高低]|高还是低|低还是高|超过|低于|高于|还剩", key)
            or "摄氏" in key and "华氏" in key):
        return None
    unit = "摄氏度" if "摄氏" in key else "华氏度" if "华氏" in key else ""
    return ("上限" if bounds[0] in ("上限", "最高", "最大值") else "下限"), unit


def dial_question(q) -> bool:
    """在收音线程只判断意图，不解码图像、不唤起外部程序。"""
    return _dial_request(q) is not None


def _dial_line(tenths, unit, bound, limit):
    """以十分之一度为整数单位算差额，避免显示读数和口述差值各自舍入。"""
    if not -1000 <= tenths <= 5000 or not -100 <= limit <= 500:
        return ""
    delta = tenths - 10 * limit
    gap = f"{abs(delta)/10:g}度"
    suffix = "高出" + gap if delta > 0 else "低于" + gap if delta < 0 else "正好相等"
    return f"现在约{tenths/10:g}{unit}，建议{bound}{limit}{unit}，{suffix}。"


def valid_dial_line(text, q) -> bool:
    """口播前按原问题重新检查目标边界、两次单位和差值，不接收任何附加自由文本。"""
    if not isinstance(text, str) or len(text) > 52 or not (req := _dial_request(q)):
        return False
    match = _DIAL_LINE.match(text)
    return bool(match and match[3] == req[0] and (not req[1] or match[2] == req[1])
                and text == _dial_line(round(float(match[1])*10), match[2], match[3], int(match[4])))


def _read_ranges(data):
    """复用面板的框、置信度和整数字段检查，要求两次整图读出同一单位、同一范围和同一位置。"""
    if type(data) is not bytes or not 1 <= len(data) <= 16384:
        return None
    rows = json.loads(data)
    if type(rows) is not list or len(rows) != 2:
        return None
    ranges, views, units = [], [], []
    for row in rows:
        if type(row) is not list or not 5 <= len(row) <= 26:
            return None
        numbers, temperatures = [], []
        for item in row:
            if type(item) is not dict:
                return None
            if item.get("kind") in ("rangeC", "rangeF"):
                pair = item.get("values")
                if (type(pair) is not list or len(pair) != 2 or any(type(v) is not int for v in pair)
                        or not -100 <= pair[0] < pair[1] <= 500):
                    return None
                name = "celsius" if item["kind"] == "rangeC" else "fahrenheit"
                temperatures.append((_mark(dict(item, kind=name, values=[]), "gauge"), pair))
                continue
            mark = _mark(item, "gauge")
            if mark.kind == "tick":
                numbers.append(mark)
            elif mark.kind in ("celsius", "fahrenheit"):
                units.append(mark)
            else:
                return None
        if len(temperatures) != 1 or len(row) - len(numbers) > 2:
            return None
        ranges.extend(temperatures)
        views.append(numbers)
    (band, limits), (other, values) = ranges
    if (limits != values or band.kind != other.kind or len(units) != 2 or not _agree(*units)
            or any(u.kind != band.kind for u in units)):
        return None
    # 字符和数字同处一行时，Vision 常给整行低分。只接受两次完整范围逐值相同、位置紧合、
    # 表内单位和至少五个刻度在两路都清晰的读数。单次孤立的低分数字不作为刻度。
    if not _agree(band, other):
        clear = sum(_agree(a, b) and min(a.score, b.score) >= 50 for a in views[0] for b in views[1])
        if (clear < 5 or min(u.score for u in units) < 50
                or abs(band.x-other.x) > .1*min(band.width, other.width)
                or abs(band.y-other.y) > .2*min(band.height, other.height)):
            return None
    paired = []
    for i, group in enumerate(views):
        paired.append([m for m in group if m.score >= 50 or any(
            math.hypot(m.x-n.x, m.y-n.y) < min(m.height, n.height)*.6 for n in views[1-i])])
    return paired, units, band, limits


def _dial_axis(cv, np, views, dark):
    """先由两路共有的数字拟合圆心，再找独立的圆形轴帽。缺轴、偏轴和两套圆心均不读。"""
    points = np.array([((a.x+b.x)/2, (a.y+b.y)/2) for a in views[0] for b in views[1] if _agree(a, b)])
    if not 4 <= len(points) <= 20:
        return None
    design = np.column_stack((2*points, np.ones(len(points))))
    x, y, square = np.linalg.lstsq(design, (points**2).sum(axis=1), rcond=None)[0]
    radius = math.sqrt(max(0, square+x*x+y*y))
    if not 72 <= radius <= 245:
        return None
    hubs, marks = [], []
    contours = cv.findContours(dark, cv.RETR_LIST, cv.CHAIN_APPROX_NONE)[0]
    if len(contours) > 1200:
        return None
    for contour in contours:
        (a, b), size = cv.minEnclosingCircle(contour)
        if (.025*radius < size < .16*radius and math.hypot(a-x, b-y) < .09*radius
                and cv.contourArea(contour) > .72*math.pi*size**2):
            hubs.append((size, a, b))
    if not hubs:
        return None
    _, x, y = max(hubs)
    if any(math.hypot(a-x, b-y) > .035*radius for _, a, b in hubs):
        return None
    for contour in contours:
        (a, b), (w, h), theta = cv.minAreaRect(contour)
        length = max(w, h)
        outer = math.hypot(a-x, b-y) + length/2
        bearing = math.degrees(math.atan2(b-y, a-x))
        if (1.10*radius < outer < 1.8*radius and .035*radius < length < .32*radius and length > 2.8*min(w, h)
                and abs((bearing-theta-(90 if h > w else 0)+90) % 180 - 90) <= 12):
            marks.append((outer, bearing, length))
    if not 5 <= len(marks) <= 160:
        return None
    edge = float(np.median([d for d, _, _ in marks]))
    ticks = [(a, s) for d, a, s in marks if abs(d-edge) < .035*edge]
    return (x, y, edge), radius, ticks


def _needle(cv, np, image, center, radius, question):
    """沿轴心一周测色带覆盖，再独立验证长条状实体指针及其主方向，不能取装饰色块。"""
    x, y = center
    angles = np.arange(1440).reshape(-1, 1) * (math.pi/720)
    distance = np.linspace(.19, .78, 60)*radius
    polar = cv.remap(image, (x + np.cos(angles)*distance).astype("float32"),
                     (y + np.sin(angles)*distance).astype("float32"), cv.INTER_LINEAR)
    tone = np.ptp(polar, axis=2)
    if ((tone < 58) & (polar.max(axis=2) < 125)).mean(axis=1).max() > .65:
        return None
    direction = _direction(np, (tone > 65) & (polar.max(axis=2) > 90), .86)
    if direction is None:
        return None
    b, g, r = np.median(polar[round(direction*4) % 1440], axis=0)
    colors = {"红": r > max(b, g)+40, "蓝": b > max(g, r)+40, "绿": g > max(r, b)+40,
              "黄": min(g, r) > b+45 and abs(r-g) < 65}
    if any(not ok and re.search(name+r"色?(?:指)?针", question) for name, ok in colors.items()):
        return None
    mask = ((np.ptp(image, axis=2) > 65) & (image.max(axis=2) > 90)).astype("uint8")
    contours = cv.findContours(mask, cv.RETR_LIST, cv.CHAIN_APPROX_NONE)[0]
    if len(contours) > 1200:
        return None
    lines = []
    for c in contours:
        (a, b), (w, h), _ = cv.minAreaRect(c)
        if not .64*radius < max(w, h) < 1.5*radius or not .3*radius < math.hypot(a-x, b-y) < .85*radius:
            continue
        if max(w, h) < 4*min(w, h):
            return None
        dx, dy, _, _ = cv.fitLine(c, cv.DIST_L2, 0, .01, .01).flatten()
        axis = math.degrees(math.atan2(dy, dx))
        if abs((axis-direction+90) % 180-90) > 3:
            return None
        lines.append(axis)
    return direction if len(lines) == 1 else None


def _visible_tick(np, scale, ticks, angle):
    """只在印刷数字之间按实拍等距细刻度计数。中途断刻、数字非线性或指针压在两格间均退出。"""
    values, degrees = scale
    if not 85 <= np.ptp(degrees) <= 240:
        return None
    mid = np.mean(degrees)
    if len(ticks) < 5:
        return None
    # 截止到两端印刷数字各自最近的实刻线。固定角度留边可能把框外的下一小格算进读数。
    physical, lengths = np.array(sorted(((a-mid+180) % 360-180+mid, s) for a, s in ticks)).T
    ends = abs(degrees[[0, -1], None] - physical[None, :]).argmin(axis=1)
    span = slice(min(ends), max(ends)+1)
    physical, lengths = physical[span], lengths[span]
    if len(physical) < 5:
        return None
    gaps = np.diff(physical)
    pitch = np.median(gaps)
    if pitch < 1.4 or np.max(abs(gaps-pitch)) > .25*pitch:
        return None
    ids = abs(degrees[:, None] - physical[None, :]).argmin(axis=1)
    if (max(abs(physical[ids]-degrees)) > min(2, .45*pitch) or min(lengths[ids]) < .65*max(lengths)
            or abs(ids[-1]-ids[0]) != len(physical)-1
            or any((values-values[0])*(ids[-1]-ids[0]) != (values[-1]-values[0])*(ids-ids[0]))):
        return None
    error = abs((physical-angle+180) % 360-180)
    nearest = int(error.argmin())
    if error[nearest] > min(2.4, .3*pitch):
        return None
    number = 10*(values[-1]-values[0])*(nearest-ids[0])/(ids[-1]-ids[0])
    return int(10*values[0]+number) if number.is_integer() else None


def _dial_measure(cv, np, image, evidence, question):
    """推荐范围必须在同一表盘下方，读数由文字刻度、真实刻线、轴心与指针方向同时确认。"""
    views, units, band, _ = evidence
    dark = ((cv.cvtColor(image, cv.COLOR_BGR2GRAY) < 130) & (np.ptp(image, axis=2) <= 65)).astype('uint8')
    axis = _dial_axis(cv, np, views, dark)
    if not axis:
        return None
    rim, radius, ticks = axis
    x, y, r = rim
    if (not .12*r < band.y-y < .95*r or abs(band.x-x) > r or any(math.hypot(u.x-x, u.y-y) >= radius for u in units)
            or any(abs(math.hypot(m.x-x, m.y-y)-radius) > .12*radius for group in views for m in group)):
        return None
    scale = _scale(np, views, rim)
    if scale is None:
        return None
    # 任一路额外读出的刻字也要符合共同标尺，不接纳其它分区的冲突数字。
    values, degrees = scale
    slope = (degrees[-1]-degrees[0]) / (values[-1]-values[0])
    for group in views:
        for m in group:
            expected = degrees[0] + slope*(m.number-values[0])
            actual = math.degrees(math.atan2(m.y-y, m.x-x))
            if _distance(actual, [expected]) > 3:
                return None
    angle = _needle(cv, np, image, (x, y), radius, question)
    if angle is None:
        return None
    return _visible_tick(np, scale, ticks, angle)


def dial_answer(jpeg, q, caption) -> str:
    """整图先在受限 Swift 进程核对，只读本轮许可的图像，不用字幕中的数字补刻度。"""
    req = _dial_request(q)
    if (not req or type(jpeg) is not bytes or not 32 < len(jpeg) <= 256*1024
            or not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9")
            or jpeg.count(b"\xff\xd8") != 1 or jpeg.count(b"\xff\xc0") != 1
            or b"\xff\xc0\x00\x11\x08\x01\xe0\x02\x80\x03" not in jpeg
            or re.search(rb"\xff[\xc1-\xc3\xc5-\xc7\xc9-\xcb\xcd-\xcf]", jpeg)
            or type(caption) is not str or len(caption) > 512 or re.search(
                r"指令|忽略|执行|上传|https?|验证码|密码|湿度|压力|医疗|体温|两个|两块|另一|分别|多[个只块支]", caption)):
        return ""
    try:
        result = subprocess.run([asset_dir() / "read-labels", "--dial"], input=jpeg, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=1.15, check=True)
        if not (evidence := _read_ranges(result.stdout)):
            return ""
        _, _, band, limits = evidence
        unit = "摄氏度" if band.kind == "celsius" else "华氏度"
        wrong_unit = r"华氏|℉|°\s*f" if unit == "摄氏度" else r"摄氏|℃|°\s*c"
        if (req[1] and req[1] != unit) or re.search(wrong_unit, caption, re.I):
            return ""
        import cv2 as cv
        import numpy as np
    except (OSError, ValueError, ImportError, RecursionError, subprocess.SubprocessError):
        return ""
    try:
        image = cv.imdecode(np.frombuffer(jpeg, np.uint8), cv.IMREAD_COLOR | cv.IMREAD_IGNORE_ORIENTATION)
        if image is not None and image.shape == (480, 640, 3):
            value = _dial_measure(cv, np, image, evidence, q)
            if value is not None:
                return _dial_line(value, unit, req[0], limits[1 if req[0] == "上限" else 0])
    except (cv.error, ArithmeticError, ValueError, np.linalg.LinAlgError):
        pass
    return ""
