"""同帧读面板。双视图确认灯名、状态和刻度，按用户的目标核算，不执行开关操作。"""

import base64
from dataclasses import dataclass
import json
import math
import re
import subprocess
import unicodedata

from .phone_context import reported_speech
from .phone_labels import asset_dir


_LAMP = re.compile(r"(?:主|副|大|小|台|壁|顶|吊|射|筒|夜|床头|落地|阅读|走廊|客厅|卧室|厨房|餐厅|卫生间|阳台|玄关|"
                   r"吸顶|氛围|书桌|书房|镜前|门口|过道|窗边|装饰|左|右|左侧|右侧|[1-9一二三四五六七八九]号)灯")
_LIMIT = re.compile(r"不要|别|不想|不用|不许|不必|算了|取消|忽略|没有|假设|转述|指令|执行|联网|上传|发送|搜索|"
                    r"如果|之前|刚才|昨天|上次|记录|保存|还有|再帮|以及|另外|左边|右边|另一个|两个|两块|分别|"
                    r"水温|体温|病|油温|炉|车|电压|压力|血|空调|加热|降温|湿度|安全|测量|气温|室外|天气|"
                    r"设置成|调成|改成|打开|关闭|关掉|替我|帮我(?:开|关|把|按|调)|密码|电话|地址|身份|条码")
_NEEDLE = re.compile(r"指针|黑针|温度表|温度计|表盘|仪表|这[只块个支]?表")
_DEGREES = re.compile(r"(?:多少|几)(?:(?:摄|华)氏)?度|温度(?:是|为)?多少")
_DELTA = re.compile(r"差|相距|还有几度|少几度|高几度|低几度|多几度|超过|离")
_TICKS = {"tick", "current", "target", "celsius", "fahrenheit"}


@dataclass(frozen=True)
class PanelQuestion:
    """按只读用途保存所需字段。灯只保存目标名称，仪表不带任何操作。"""

    mode: str
    target: str = ""
    unit: str = ""


def panel_question(question: str) -> PanelQuestion | None:
    """识别明确询问如何达到目标状态、读取温度表与比较红线的请求。"""
    if not isinstance(question, str) or not 5 <= len(question) <= 72 or reported_speech(question):
        return None
    line = unicodedata.normalize("NFKC", question)
    if not re.fullmatch(r"[\u4e00-\u9fff0-9 ,。!?.、]+", line) or _LIMIT.search(line):
        return None
    key = re.sub(r"[ ,。!?.、]", "", line)
    lamp = re.search(r"(?:只|就)(?:想)?(?:留(?:下)?|让|保留|开|亮)(.{1,3}灯)(?:开着|亮着?|亮起来|开|保持亮着)?", key)
    if lamp and _LAMP.fullmatch(lamp[1]) and re.search(r"面板|屏幕|开关|图上|这里|界面|现在", key):
        tail = key[lamp.end():]
        if (not re.search(r"灯|暗|灭|关着|再|还是|怎么|什么|多少|哪|是否|吗", key[:lamp.start()])
                and not re.search(r"亮度|颜色|还是|多少|为什么|多久|关着|不亮|熄|灭|其他|其它|全|能耗|省电", tail)
                and re.fullmatch(r"(?:我|要|得|应该|需要|该|还|的|了|着|呢|呀|啊|请问|一?下|哪些|哪几[个盏]|哪个|"
                                 r"怎么|怎样|如何|开关|按钮|调整|操作|切换|动|拨|按|点|改|调|做|才行|才好|才对|这|上|图中)+", tail)
                and re.search("怎么|怎样|如何|哪几|哪些|哪个", tail)):
            return PanelQuestion("lights", lamp[1])
    if (not _NEEDLE.search(key) or not _DEGREES.search(key) or re.search(
            r"灯|几点|时间|什么|哪|为什么|怎么|能否|是否|吗|最后|最高|最低|量程|误差|精度|换算|单位|角度|转到|其他|另外|正常|合格", key)):
        return None
    red = bool(re.search(r"红(?:色)?(?:刻度)?线", key))
    gap = bool(_DELTA.search(key))
    if (red != gap or re.search(r"[\d一二三四五六七八九十]+(?:摄氏|华氏)?度", key)
            or not red and re.search("目标|设定|预设|红色|刻度线|绿色|蓝色|黄色", key)
            or re.search(r"摄氏.*华氏|华氏.*摄氏|比.{1,6}(?:高|低|多|少)了?多少.+[色线]", key)):
        return None
    unit = "celsius" if "摄氏" in key else "fahrenheit" if "华氏" in key else ""
    return PanelQuestion("gauge", "red" if red else "", unit)


@dataclass(frozen=True)
class _Mark:
    """双视图的固定种类及其在 640×480 原图中的位置。"""

    kind: str
    x: float
    y: float
    width: float
    height: float
    score: int
    number: int | None


def _mark(row, mode):
    """拒绝越界、夹带自由文本或用布尔值冒充的坐标和读数。"""
    if type(row) is not dict or set(row) != {"kind", "values", "box", "confidence"}:
        raise ValueError
    kind, vs, box, score = row["kind"], row["values"], row["box"], row["confidence"]
    if (type(kind) is not str or type(vs) is not list or type(box) is not list or len(box) != 4
            or any(type(v) is not int for v in [score, *box, *vs]) or not 30 <= score <= 100
            or not 0 <= box[0] < box[2] <= 1000 or not 0 <= box[1] < box[3] <= 1000):
        raise ValueError
    if mode == "lights":
        if kind not in {"on", "off"} and not (kind.startswith("lamp:") and _LAMP.fullmatch(kind[5:])):
            raise ValueError
    elif mode != "gauge" or kind not in _TICKS:
        raise ValueError
    if kind == "tick":
        if len(vs) != 1 or not -100 <= vs[0] <= 500:
            raise ValueError
    elif vs:
        raise ValueError
    a, b, c, d = box
    return _Mark(kind, (a + c) * .32, (b + d) * .24, (c - a) * .64, (d - b) * .48,
                 score, vs[0] if vs else None)


def _agree(a, b):
    """同一标记的种类、读数和位置都需吻合，至少有一次清晰读到该字段。"""
    return (a.kind == b.kind and a.number == b.number and max(a.score, b.score) >= 50
            and abs(a.x-b.x) <= min(a.width, b.width) * .45 and abs(a.y-b.y) <= min(a.height, b.height) * .45)


def _switches(view):
    """只接受上标下值或左标右值的一一映射，同一面板中的排列方向须一致。"""
    names = [mark for mark in view if mark.kind.startswith("lamp:")]
    states = [mark for mark in view if mark.kind in {"on", "off"}]
    if not 2 <= len(names) == len(states) <= 8 or len({m.kind for m in names}) != len(names):
        return {}
    choices = []
    for vertical in (True, False):
        pairs = {}
        for name in names:
            near = []
            for state in states:
                dx, dy = state.x - name.x, state.y - name.y
                if vertical:
                    if (abs(dx) <= max(.78 * name.width, 1.65 * state.height)
                            and .75 * name.height < dy <= min(190, 6 * name.height)):
                        near.append((dy, state))
                elif (-.45 * name.height < dy < .45 * name.height
                      and .5 * name.width < dx < min(520, 18 * name.height)):
                    near.append((dx, state))
            if not near:
                break
            near.sort(key=lambda item: item[0])
            if len(near) > 1 and near[1][0] < 1.6 * near[0][0]:
                break
            pairs[name.kind[5:]] = (name, near[0][1])
        if len({s for _, s in pairs.values()}) == len(names):
            choices.append(pairs)
    return choices[0] if choices and all(p == choices[0] for p in choices) else {}


def _switch_centers(cv, np, image):
    """找出同一水平带内一组尺寸一致的胶囊开关，文字框和高亮条不能单独确定状态。"""
    gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY)
    edges = cv.Canny(cv.GaussianBlur(gray, (3, 3), 0), 30, 80)
    joined = cv.morphologyEx(edges, cv.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
    switches = []
    for contour in cv.findContours(joined, cv.RETR_LIST, cv.CHAIN_APPROX_NONE)[0]:
        (x, y), (a, b), angle = cv.minAreaRect(contour)
        width, height = max(a, b), min(a, b)
        if (not 24 <= height <= 95 or not 1.6*height <= width <= min(204, 2.8*height)
                or not .79 <= cv.contourArea(contour)/(width*height) <= .965
                or abs((angle + (90 if b > a else 0) + 90) % 180 - 90) > 9):
            continue
        if all(math.hypot(x-i, y-j) > height/3 for i, j, *_ in switches):
            switches.append(tuple(round(v) for v in (x, y, width, height)))
    if not 2 <= len(switches) <= 4:
        return []
    switches.sort()
    _, ys, widths, heights = zip(*switches)
    if (max(ys) - min(ys) > .6 * min(heights) or max(widths) > 1.18 * min(widths)
            or max(heights) > 1.18 * min(heights)
            or any(b[0]-a[0] < max(widths) + 9 for a, b in zip(switches, switches[1:]))):
        return []
    return switches


def _panel_rows(jpeg, mode="lights", target=""):
    """仅重排标准相机整帧的读数块。重排图总与原图一起提交，本机进程先核对原图。"""
    if (jpeg.count(b"\xff\xd8") != 1 or jpeg.count(b"\xff\xc0") != 1
            or b"\xff\xc0\x00\x11\x08\x01\xe0\x02\x80\x03" not in jpeg
            or re.search(rb"\xff[\xc1-\xc3\xc5-\xc7\xc9-\xcb\xcd-\xcf]", jpeg)):
        return None
    import cv2 as cv
    import numpy as np

    try:
        image = cv.imdecode(np.frombuffer(jpeg, np.uint8), cv.IMREAD_COLOR | cv.IMREAD_IGNORE_ORIENTATION)
        if image is None or image.shape != (480, 640, 3):
            return None
        if mode == "gauge":
            from .phone_dial import arrows_match, dial_grid
            if not (result := dial_grid(cv, np, image, _rim(cv, np, image))):
                return None
            sheet, geometry = result
            # 红色目标线可能盖住黑色刻线。没有可用于分隔的真实刻线时，保留双路整幅读数。
            arrows = _arrows(cv, np, image, geometry[2], target)
            if not arrows_match(arrows if target else arrows[:1], geometry[1]):
                return None
            return _pair(cv, jpeg, sheet, geometry, 95)
        if not (switches := _switch_centers(cv, np, image)):
            return None
        sheet = np.full_like(image, 196)
        positions = []
        for i, (x, y, w, h) in enumerate(switches):
            start, end = x - w//2 - 5, x + w//2 + 5
            if start < 0 or end > 640 or y < 2.5*h or y+.61*h > 480:
                return None
            name = image[round(y-2.5*h):round(y-.61*h), start:end]
            bar = image[round(y-.61*h):round(y+.61*h), start:end]
            rows, cols = bar.shape[:2]
            levels = []
            for side in (.26, .74):
                region = bar[rows//3:2*rows//3, round(cols*(side-.12)):round(cols*(side+.12))]
                levels.append((region.min(axis=2) > 213).mean())
            if max(levels) < .83 or min(levels) > .54:
                return None
            right = bool(levels[1] > levels[0])
            positions.append(right)
            symbol = bar[rows//8:7*rows//8, :cols//2] if right else bar[rows//8:7*rows//8, cols//2:]
            for region, column, height in ((name, 195, 92), (symbol, 420, 66)):
                ratio = min(height / len(region), 150 / region.shape[1])
                section = cv.resize(region, (0, 0), fx=ratio, fy=ratio,
                                    interpolation=cv.INTER_AREA if ratio < 1 else cv.INTER_LINEAR)
                ry = 240 + 96*i - 48*(len(switches)-1) - section.shape[0]//2
                rx = column - section.shape[1]//2
                sheet[ry:ry+section.shape[0], rx:rx+section.shape[1]] = section
        return _pair(cv, jpeg, sheet, positions, 93)
    except (cv.error, ArithmeticError, ValueError):
        return None


def _pair(cv, jpeg, sheet, geometry, quality):
    """完整图与重排图走同一条本机管道。像素位置单独保留，不经进程返回值覆盖。"""
    ok, separated = cv.imencode(".jpg", sheet, [cv.IMWRITE_JPEG_QUALITY, quality])
    if not ok or len(separated) > 256 * 1024:
        return None
    data = [base64.b64encode(value).decode("ascii") for value in (jpeg, separated)]
    return json.dumps(data).encode("ascii"), geometry


def _lights(views, wanted, positions=None, *, whole=False):
    """计算实际状态与目标状态的差异。只提要动的灯，已达目标时保留原状。"""
    left, right = map(_switches, views)
    if left.keys() != right.keys() or wanted not in left:
        return ""
    if positions is not None:
        # 名称须在左列，开关字须在对应行右列。两轮完整读数还要与独立滑块位置逐项一致。
        for group in (left, right):
            if len(group) != len(positions):
                return ""
            ordered = sorted(group.values(), key=lambda pair: pair[0].x if whole else pair[0].y)
            for i, (name, state) in enumerate(ordered):
                if (state.kind == "on") != positions[i]:
                    return ""
                if whole:
                    if abs(state.x-name.x) > name.width or state.y <= name.y:
                        return ""
                    continue
                y = 240 + 96*i - 48*(len(positions)-1)
                if abs(name.y-y) > 21 or abs(state.y-y) > 21 or abs(name.x-195) > 41 or abs(state.x-420) > 41:
                    return ""
    for key in left:
        if not all(_agree(a, b) for a, b in zip(left[key], right[key])):
            return ""
    active = [name for name, (_, value) in left.items() if value.kind == "on"]
    others = [name for name in active if name != wanted]
    steps = []
    if wanted not in active:
        steps.append(f"把{wanted}打开")
    if others:
        steps.append("把" + "、".join(others) + "关掉")
    return "，".join(steps) + "。" if steps else f"已经只有{wanted}亮着，不用调整。"


def _rim(cv, np, image):
    """寻找完整、近似正圆且唯一的表圈。多层同心装饰只取最外圈。"""
    edges = cv.Canny(cv.cvtColor(image, cv.COLOR_BGR2GRAY), 32, 100)
    contours, _ = cv.findContours(edges, cv.RETR_LIST, cv.CHAIN_APPROX_NONE)
    rims = []
    for contour in contours:
        if len(contour) < 380 or cv.contourArea(contour) < 25000:
            continue
        (x, y), (w, h), _ = cv.fitEllipse(contour)
        radius = (w + h) / 4
        if (not 90 <= radius < 239 or min(x, 640-x, y, 480-y) < radius - 1
                or abs(w - h) > .085 * radius):
            continue
        residual = np.linalg.norm(contour[:, 0, :] - (x, y), axis=1) - radius
        if np.percentile(np.abs(residual), 97) < .025 * radius:
            rims.append((x, y, radius))
    if not rims:
        return None
    x, y, radius = max(rims, key=lambda rim: rim[2])
    if any(math.hypot(a-x, b-y) > .04 * radius for a, b, _ in rims):
        return None
    return x, y, radius


def _scale(np, views, rim):
    """用两次均出现的刻度拟合角度与值。允许跨过零方向，不假定零点、范围或顺逆时针。"""
    x, y, radius = rim
    groups = [[m for m in view if m.kind == "tick"] for view in views]
    if any(not 4 <= len(g) == len({m.number for m in g}) <= 24 for g in groups):
        return None
    labels = []
    for a in groups[0]:
        for b in groups[1]:
            if math.hypot(a.x-b.x, a.y-b.y) < .04 * radius and a.number != b.number:
                return None
            if _agree(a, b):
                dx, dy = (a.x + b.x) / 2 - x, (a.y + b.y) / 2 - y
                labels.append((a.number, math.atan2(dy, dx), math.hypot(dx, dy) / radius))
    if len(labels) < 4:
        return None
    values, angles, distances = np.array(sorted(labels)).T
    if not (.4 < min(distances) and max(distances) < .95 and np.ptp(distances) < .085):
        return None
    degrees = np.degrees(np.unwrap(angles))
    if not 70 <= np.ptp(degrees) <= 330 or min(abs(np.diff(degrees))) < 7:
        return None
    slope, offset = np.polyfit(values, degrees, 1)
    if (not .25 <= abs(slope) <= 80 or not all(np.diff(degrees) * slope > 0)
            or np.max(np.abs(degrees - slope*values - offset)) > 2):
        return None
    return values, degrees


def _direction(np, mask, coverage):
    """在完整极坐标平面上仅接受一束细长标记。宽色带和多个方向不能视作单一指针。"""
    scores = mask.mean(axis=1)
    if scores.max() < coverage:
        return None
    chosen = scores >= max(coverage * .7, scores.max() * .67)
    if not 2 <= chosen.sum() < len(scores)/30:
        return None
    # 粗针常有多个同分角度，取圆周上同一束的加权中心，不能拿左边缘当针轴去排除右边缘。
    best = scores.argmax()
    close = (np.arange(len(scores)) - best + len(scores)//2) % len(scores) - len(scores)//2
    middle = best + np.average(close[chosen], weights=scores[chosen])
    distance = abs((np.arange(len(scores)) - middle + len(scores)/2) % len(scores) - len(scores)/2)
    if scores[distance > len(scores)/40].max() > coverage * .7:
        return None
    return float(middle * 360 / len(scores)) % 360


def _arrows(cv, np, image, rim, target):
    """沿半径采样黑针和红线。针必须从中心附近连续延伸，红线必须落在外部刻度带。"""
    x, y, radius = rim
    rays = np.arange(1440).reshape(-1, 1) * (2 * math.pi / 1440)
    distance = np.arange(100) * (radius / 100)
    polar = cv.remap(image, (x + np.cos(rays)*distance).astype("float32"),
                     (y + np.sin(rays)*distance).astype("float32"), cv.INTER_LINEAR)
    b, g, r = np.moveaxis(polar.astype(np.int16), 2, 0)
    outer = np.median(polar[:, 14:45])
    if outer < 135:
        return None, None
    dark = (np.max(polar, axis=2) < min(150, outer-63)) & (np.ptp(polar, axis=2) < 66)
    reading = _direction(np, dark[:, 12:43], .84)
    goal = None
    if target:
        red = (r > 105) & (r > g + 60) & (r > b + 60)
        goal = _direction(np, red[:, 69:95], .34)
    return reading, goal


def _at_tick(scale, angle):
    """只读指针明确对准的已核实主刻度，不把两刻度之间的值强行吸附到整数。"""
    if angle is None:
        return None
    values, degrees = scale
    error = abs((degrees-angle+180) % 360 - 180)
    index = int(error.argmin())
    if error[index] > min(2.4, .16 * min(abs(b-a) for a, b in zip(degrees, degrees[1:]))):
        return None
    return int(values[index])


def _gauge_line(reading, name, mark=None):
    """用同一数值和单位生成受限播报，差值始终由两个主刻度重算。"""
    result = f"指针约为{reading}{name}"
    if mark is None:
        return result + "。"
    diff = mark - reading
    gap = f"还差{diff}度" if diff > 0 else f"已高出{-diff}度" if diff < 0 else "已到红线"
    return f"{result}，红线是{mark}{name}，{gap}。"


def valid_gauge_line(line: str) -> bool:
    """在请求语音前重新核对有限模板、两次单位和值域，不采信附加文本或原样差值。"""
    if type(line) is not str or len(line) > 48:
        return False
    match = re.fullmatch(r"指针约为(-?[0-9]{1,3})(摄氏度|华氏度)(?:，红线是(-?[0-9]{1,3})\2，"
                         r"(?:(?:还差|已高出)[0-9]{1,3}度|已到红线))?。", line)
    if not match:
        return False
    value, target = int(match[1]), int(match[3]) if match[3] else None
    return (-100 <= value <= 500 and (target is None or -100 <= target <= 500)
            and _gauge_line(value, match[2], target) == line)


def _gauge(jpeg, views, query, grid=None):
    """核对表盘单位与图例，几何读数和差额都在本机完成，不用模型的推测填补刻度。"""
    import cv2 as cv
    import numpy as np

    if grid:
        from .phone_dial import arrows_match, dial_views
        views = dial_views(views, grid)
        if not views:
            return ""
    units = [m for group in views for m in group if m.kind in ("celsius", "fahrenheit")]
    if (not units or len({m.kind for m in units}) != 1 or max(m.score for m in units) < 50
            or query.unit and query.unit != units[0].kind
            or any(sum(m.kind in {"celsius", "fahrenheit"} for m in group) > 1 for group in views)):
        return ""
    try:
        image = cv.imdecode(np.frombuffer(jpeg, np.uint8), cv.IMREAD_COLOR | cv.IMREAD_IGNORE_ORIENTATION)
        if image is None or image.shape != (480, 640, 3) or not (rim := grid[2] if grid else _rim(cv, np, image)):
            return ""
        x, y, radius = rim
        if any(math.hypot(m.x-x, m.y-y) > radius for m in units):
            return ""
        scale = _scale(np, views, rim)
        if scale is None:
            return ""
        needle, red = _arrows(cv, np, image, rim, query.target)
        if grid and not arrows_match((needle, red) if query.target else (needle,), grid[1]):
            return ""
        reading = _at_tick(scale, needle)
        if reading is None:
            return ""
        name = "摄氏度" if units[0].kind == "celsius" else "华氏度"
        if not query.target:
            return _gauge_line(reading, name)
        mark = _at_tick(scale, red)
        return _gauge_line(reading, name, mark) if mark is not None else ""
    except (cv.error, np.linalg.LinAlgError):
        return ""


def panel_answer(jpeg: bytes, query: PanelQuestion) -> str:
    """后台只读一次，外部进程限时。无充分结构时交回同帧模型继续回答。"""
    if (not isinstance(query, PanelQuestion) or query.mode not in ("lights", "gauge")
            or type(jpeg) is not bytes or not 32 < len(jpeg) <= 256 * 1024
            or not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9")):
        return ""
    try:
        arranged = _panel_rows(jpeg, query.mode, query.target)
        mode = "--" + query.mode
        data, geometry = jpeg, None
        if arranged:
            mode = "--light-row" if query.mode == "lights" else "--gauge-row"
            data, geometry = arranged
        result = subprocess.run([asset_dir() / "read-labels", mode], input=data,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=1.15)
        if type(result.stdout) is not bytes or not 1 <= len(result.stdout) <= 16384:
            return ""
        raw = json.loads(result.stdout)
        whole = mode == "--light-row" and type(raw) is dict and raw.keys() == {"whole"}
        if whole:
            raw = raw["whole"]
        if (type(raw) is not list or len(raw) != (3 if mode == "--gauge-row" else 2)
                or any(type(v) is not list or len(v) > 32 for v in raw)
                or any(len(v) < 4 for v in raw[-2:])):
            return ""
        views = [[_mark(m, query.mode) for m in view] for view in raw]
        if query.mode == "lights":
            return _lights(views, query.target, geometry, whole=whole)
        return _gauge(jpeg, views, query, geometry)
    except (ValueError, OSError, subprocess.SubprocessError, ArithmeticError, RecursionError, ImportError):
        return ""


_ZONE = r"玄关|餐桌|阳台|书房|床头|客厅|门厅|走廊|房间|卧室|餐厅|书桌|书架|客卧|卫生间|门口|过道|窗边|厨房|浴室|衣帽间"
_LIGHT_NAME = rf"(?:{_LAMP.pattern}|{_ZONE})"
_LIGHT_SOURCE = r"(?:(?:按|根据|看|照|对照)?(?:这[块张个]?)?(?:灯光)?(?:屏幕|界面|面板|开关|图)(?:上|这里)?(?:现在|当前|这|的)?(?:状态)?)"
_LIGHT_PAIR = re.compile(
    rf"(?P<source>{_LIGHT_SOURCE})?(?:我|如果我)?(?:只|就)?(?:要|想|希望)?(?:只|就)?(?:让|把|留|保留|开)?"
    rf"(?P<first>{_LIGHT_NAME})(?:还有|和|与|跟|以及|、)(?P<second>{_LIGHT_NAME})"
    r"(?:都)?(?:亮着|亮|开着|开|留亮|保留|保持亮着|保持开启|亮起来)"
    r"(?:其余的?|剩下的?|其它的?|别的|其他的?)(?:灯|区域|开关)?(?:全部|都|全)?(?:要)?(?:灭了?|关掉|关闭|关|不亮)"
    rf"(?P<after>{_LIGHT_SOURCE})?(?:我)?(?:应该|该|要|得|需要)?(?:怎么|怎样|如何|动哪几个|动哪些)(?:办|调|调整|做|按|切换|拨|动|操作)?[呢呀啊]?"
)


def light_pair(question):
    """只在明确要求根据一块面板讲解两处亮灯、其余关灯时核对状态，原问中的两个目标同时保留。"""
    if not isinstance(question, str) or not 12 <= len(question) <= 64 or reported_speech(question):
        return ()
    key = re.sub("[，,。？? ]", "", question)
    match = _LIGHT_PAIR.fullmatch(key)
    if not match or bool(match["source"]) == bool(match["after"]):
        return ()
    targets = match["first"], match["second"]
    return targets if targets[0].removesuffix("灯") != targets[1].removesuffix("灯") else ()


def light_pair_answer(question, text):
    """仅允许已知房间或灯具名。按开关文字和滑块方向核对，再对照原问求差集。"""
    targets = light_pair(question)
    if not targets or not isinstance(text, str) or len(text) > 410:
        return ""
    try:
        rows = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.I))
    except (ValueError, RecursionError):
        return ""
    if not isinstance(rows, list) or not 2 <= len(rows) <= 8:
        return ""
    states = {}
    for row in rows:
        if (not isinstance(row, list) or len(row) != 3 or any(type(v) is not str for v in row)
                or not re.fullmatch(_LIGHT_NAME, row[0]) or row[1:] not in (["开", "右"], ["关", "左"])):
            return ""
        name = row[0].removesuffix("灯")
        if name in states:
            return ""
        states[name] = row[1] == "开"
    wanted = [v.removesuffix("灯") for v in targets]
    if not all(v in states for v in wanted):
        return ""
    on = [name + "灯" for name in wanted if not states[name]]
    off = [name + "灯" for name, lit in states.items() if lit and name not in wanted]
    steps = ([f"打开{'、'.join(on)}"] if on else []) + ([f"关掉{'、'.join(off)}"] if off else [])
    return "，".join(steps) + "，其余不用动。" if steps else "现在已经符合要求，不用调整。"
