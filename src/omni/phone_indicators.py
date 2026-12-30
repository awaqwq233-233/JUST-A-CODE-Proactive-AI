"""只在同一现场画面关联短编号与状态。无动作、网络、跨帧跟踪或可复用凭证。"""

import json
import re
import subprocess

from .phone_schedule import _Cell, _cell, _normalized, _require, _same


_STATES = {
    "meal": {"ready": "可以取餐了", "making": "还在制作中，暂时不能取", "collected": "已经取走"},
    "ticket": {"called": "已经叫到这个号", "waiting": "还在等候中", "missed": "这个号已经过号"},
}
_LAMPS = {"return", "repair", "fault", "busy"}
_ALLOWED = re.compile(
    r"请问|麻烦你|请你|请|帮我|帮忙|看看|看一下|看下|看着|看|对照|根据|按|读一下|读下|"
    r"手里|手上|上面|这里|这边|眼前|画面|图中|图上|我|的|这|那|一张|张|个|有|是|上|里|和|跟|现在|已经|还要|还没|"
    r"大屏幕?|屏幕|屏上|叫号屏|显示屏|显示|叫号牌|看板|小票|票据|票根|取餐|领餐|餐|单子?|排队|等位|号码?|票|"
    r"轮到|到|叫到|叫|过号|等候|做好|可以|可不可以|能不能|能否|能|去|领|拿|取|多少|几|哪|"
    r"两个|两|另外|另|一个|还车点|还车站|共享单车|单车|自行车|车|空桩|桩|指示灯|灯|往|在哪|还|什么情况|什么状态|怎么|状态|了|吗|么|呢|啊|呀"
)


def _topic(key):
    """要求有本次票面和现场叫号屏，或明确询问还车桩号。其余问法交回原对话。"""
    if key and not _ALLOWED.sub("", key) and re.search(r"多少|几|哪|能否|能不能|可不可以|吗|么", key):
        if ("桩" in key and "车" in key and "还" in key and re.search("哪|几号", key)
                and re.search("看|图|这|灯|空桩|眼前|画面", key) and not re.search("票|餐|排队|等位|哪个还车点", key)):
            return "dock"
        if re.search("叫号牌|屏|看板", key) and re.search("票|取餐单|排队单|等位单", key) and "桩" not in key:
            meal = re.search("取餐|领餐", key) and re.search("拿|领|可以|能|做好|状态|叫到|到我", key)
            queue = not re.search("取餐|领餐", key) and re.search("排队|等位|叫号", key) and re.search("到我|叫到|叫我|过号|等候|状态", key)
            if bool(meal) != bool(queue):
                return "meal" if meal else "ticket"
    return ""


def indicator_key(text):
    """只接受完整、当前、只读的口头询问，排除转述、取消和附带动作。"""
    if type(text) is not str or not 7 <= len(text) <= 84:
        return ""
    key = re.sub("[,。?!、]", "", _normalized(text))
    plain = re.sub(r"^(?:请问|麻烦你|请你|请)?(?:帮我|帮忙)?(?=看|读|对照|根据|按)", "", key)
    if (not 7 <= len(key) <= 64 or not _topic(key)
            or re.search(r"帮|麻烦|请(?!问)|还要|还没|两(?:个号|张|个票)|我的车票|还车票|取餐.*(?:排队|等位)|(?:排队|等位).*取餐", plain)):
        return ""
    from .phone_context import reported_speech
    return "" if reported_speech(text) or reported_speech(key) else key


def _spoken(role, number, state, other=""):
    """只报当前票面对应的状态，或由同图图例证实的还车桩。"""
    if role == "dock":
        extra = {"": "", "repair": f"，{other}号桩在检修", "fault": f"，{other}号桩显示故障"}
        return f"{number}号桩可以还车{extra[state]}。"
    label = "取餐号" if role == "meal" else "排队号"
    return f"{label}是{number}，屏幕显示{_STATES[role][state]}。"


def valid_indicator_line(text, question):
    """按同一问题重建封闭短句，不接受补述、长期凭证、链接或同一个桩的冲突状态。"""
    if type(text) is not str or len(text) > 52 or not (key := indicator_key(question)):
        return False
    role = _topic(key)
    codes = re.findall(r"[A-Z]{0,2}[0-9]+", text)
    if not codes or any(len(c) > 4 or not re.fullmatch(r"[A-Z]{0,2}[0-9]{1,3}", c) for c in codes):
        return False
    if role == "dock":
        if any(not c.isdigit() or not int(c) for c in codes) or len(set(map(int, codes))) != len(codes):
            return False
        if "另" in key:
            return len(codes) == 2 and any(text == _spoken(role, codes[0], s, codes[1]) for s in ("repair", "fault"))
        return len(codes) == 1 and text == _spoken(role, codes[0], "")
    return len(codes) == 1 and any(text == _spoken(role, codes[0], s) for s in _STATES[role])


def _mark(raw):
    """复用营业表的位置协议。短号保留字母前缀、数字和位数，前导零不得丢弃。"""
    _require(type(raw) is dict and type(raw.get("kind")) is str)
    kind, values = raw["kind"], raw.get("values")
    point = _cell(dict(raw, kind="axis", values=[]))
    _require(type(values) is list and all(type(n) is int for n in values)
             and min(*point.box[:2], 1000 - point.box[2], 1000 - point.box[3]) >= 4)
    if kind == "short":
        prefix, n, digits = values
        _require(0 <= prefix <= 702 and 1 <= digits <= 3 and 0 <= n < 10**digits and (prefix <= 26 or digits < 3))
    else:
        _require(not values)
    return _Cell(kind, tuple(values), point.box, point.score)


def _code(cell):
    """用完整识别字段生成短号，绝不转换易混淆的 O/0 或 I/1。"""
    prefix, n, digits = cell.values
    letters = ""
    while prefix:
        prefix, letter = divmod(prefix - 1, 26)
        letters = chr(65 + letter) + letters
    return letters + str(n).zfill(digits)


def _queue(view, role):
    """单票在屏幕下方，逐条校验屏幕分栏。只用票号和唯一匹配的那一栏作答。"""
    states = _STATES[role]
    _require(all(m.kind in {role, "short", "notice", "shop"} or m.kind in states for m in view))
    (paper,) = [m for m in view if m.kind == role]
    heads = sorted((m for m in view if m.kind in states), key=lambda m: m.x)
    _require(2 <= len(heads) == len({m.kind for m in heads}) and all(
        b.x - a.x >= 1.6*max(a.height, b.height) and abs(b.y-a.y) <= min(a.height, b.height)
        for a, b in zip(heads, heads[1:])))
    (mine,) = [m for m in view if m.kind == "short" and m.y >= paper.y]
    _require(paper.box[0] <= mine.x <= paper.box[2] and mine.box[0] <= paper.x <= mine.box[2]
             and .6*mine.height < mine.y-paper.y < 3*max(mine.height, paper.height))
    entries = {}
    edges = [0] + [(a.x+b.x)/2 for a, b in zip(heads, heads[1:])] + [1000]
    for item in view:
        if item.kind != "short" or item == mine:
            continue
        (group,) = [h for h, left, right in zip(heads, edges, edges[1:]) if left < item.box[0] and item.box[2] < right]
        _require(group.y + .8*group.height < item.y < paper.y - .65*paper.height and item.values not in entries)
        entries[item.values] = (item, group)
    _require({h for _, h in entries.values()} == set(heads) and mine.values in entries
             and sum(code[:2] == mine.values[:2] for code in entries) == 1)
    exact, head = entries[mine.values]
    return _spoken(role, _code(mine), head.kind), [paper, mine, exact, *heads]


def _circles(jpeg, cv2):
    """找均色圆面及周围对比边界，不假定任何颜色的含义。"""
    import numpy as np
    image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
    _require(image is not None and image.shape == (480, 640, 3))
    edges = cv2.Canny(cv2.GaussianBlur(image, (3, 3), 0), 30, 65)
    lamps = []
    for c in cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]:
        (x, y), r = cv2.minEnclosingCircle(c)
        if not 7 <= r <= 24 or cv2.contourArea(c) < .74*np.pi*r**2:
            continue
        if any(np.hypot(x-a, y-b) < r/2 for a, b, *_ in lamps):
            continue
        w, cx, cy = int(np.ceil(1.5*r)), round(x), round(y)
        roi = image[cy-w:cy+w+1, cx-w:cx+w+1]
        if roi.shape[:2] != (2*w+1,)*2:
            continue
        dy, dx = np.ogrid[-w:w+1, -w:w+1]
        d = (dy+cy-y)**2 + (dx+cx-x)**2
        center = roi[d<(.64*r)**2].astype(float)
        rim = roi[(d>(1.15*r)**2)&(d<(1.42*r)**2)].astype(float)
        color = np.median(center, axis=0)
        if center.std(axis=0).max() <= 18 and np.percentile(np.linalg.norm(rim-color, axis=1), 20) >= 50:
            lamps.append((x, y, r, color))
    _require(4 <= len(lamps) <= 13)
    # 边框旁额外的灯可能无法形成封闭轮廓，按同色连通块独立交叉检查。
    for _, _, radius, label in lamps:
        mask = cv2.inRange(image, label-26, label+26)
        _, _, stats, centers = cv2.connectedComponentsWithStats(mask)
        for (_, _, width, height, area), (cx, cy) in zip(stats[1:], centers[1:]):
            if .6*radius**2 < area < 6*radius**2 and .65 <= width/height <= 1.5 and area > width*height/2:
                _require(any(np.hypot(cx-x, cy-y) < r for x, y, r, _ in lamps))
    return lamps


def _row(labels, lights):
    """整行逐一匹配相邻灯和标签。偏侧、纵向或间距冲突时不能补齐。"""
    side, clean = set(), []
    for mark, (x, y, r, _) in zip(labels, lights, strict=True):
        left, right = mark.box[0]*.64, mark.box[2]*.64
        side.add(x > mark.x*.64)
        _require(abs(y-mark.y*.48) <= 1.2*r and abs(x-mark.x*.64) > r
                 and max(0, left-x-r, x-right-r) <= mark.height*.48)
        # 只在整行都同侧、而且文字与自己的灯之间没有另一盏灯或文字时关联。
        start, end = sorted((x, mark.x*.64))
        _require(not any(start < other.x*.64 < end for other in labels))
        _require(not any(start < cx < end for cx, _, _, _ in lights))
        if mark.kind == "short":
            # 短号本身也须跨读同位置；框里若含有相邻灯，裁去实测圆面后再比。
            if x < mark.x*.64:
                left = max(left, x+r)
            else:
                right = min(right, x-r)
            _require(right-left > r)
            box = (round(left/.64), mark.box[1], round(right/.64), mark.box[3])
        else:
            # 图例可能被 OCR 合并或拆开，真实的锚点是同一色圆。
            box = (round((x-r)/.64), round((y-r)/.48), round((x+r)/.64), round((y+r)/.48))
        clean.append(_Cell(mark.kind, mark.values, box, mark.score))
    _require(len(side) == 1)
    return clean


def _dock(view, lights, other):
    """用同图完整图例分配每盏灯，拒绝重复、色差太小、多处候选和缺失编号。"""
    import numpy as np
    for icon in (m for m in view if m.kind == "lamp"):
        _require(sum(np.hypot(x-.64*icon.x, y-.48*icon.y) <= r for x, y, r, _ in lights) == 1)
    _require(all(m.kind in _LAMPS | {"dock", "short", "lamp"} for m in view))
    (title,) = [m for m in view if m.kind == "dock"]
    legend = sorted((m for m in view if m.kind in _LAMPS), key=lambda m: m.x)
    ids = sorted((m for m in view if m.kind == "short"), key=lambda m: m.x)
    _require(2 <= len(legend) == len({m.kind for m in legend}) and 2 <= len(ids) <= 10
             and len(lights) == len(ids)+len(legend) and all(not m.values[0] and m.values[1] for m in ids)
             and len({m.values[1] for m in ids}) == len(ids) and title.y < min(m.y for m in legend)
             and max(m.y for m in legend) < min(m.box[1] for m in ids))
    order = sorted(lights, key=lambda p: p[1])
    top, bottom = sorted(order[:len(legend)], key=lambda p: p[0]), sorted(order[len(legend):], key=lambda p: p[0])
    legend = _row(legend, top)
    ids = _row(ids, bottom)
    palette = np.array([p[3] for p in top])
    _require(all(np.linalg.norm(a-b) > 60 for i, a in enumerate(palette) for b in palette[i+1:]))
    states = []
    for light in bottom:
        gaps = np.linalg.norm(palette-light[3], axis=1)
        first, second = gaps.argsort()[:2]
        _require(gaps[first] < 28 and gaps[second] - gaps[first] > 35)
        states.append(legend[first].kind)
    (target,) = [m for m, s in zip(ids, states) if s == "return"]
    evidence = [title, *legend, *ids]
    if not other:
        return _spoken("dock", _code(target), ""), evidence
    (blocked,) = [(m, s) for m, s in zip(ids, states) if s in ("repair", "fault")]
    return _spoken("dock", _code(target), blocked[1], _code(blocked[0])), evidence


def _result(payload, key, jpeg, cv2):
    """两份全图各自解出相同状态，目标、票面和栏目都须同值同位置。第三读只复核低分中文词。"""
    from .phone_instruments import _portion_fields
    _require(type(payload) is bytes and 1 <= len(payload) <= 8192)
    views = json.loads(payload, object_pairs_hook=_portion_fields)
    _require(type(views) is list and len(views) == 3 and all(type(v) is list and 0 <= len(v) <= 32 for v in views)
             and min(len(views[0]), len(views[1])) >= 5 and len(views[2]) <= 5)
    one, two, proof = ([_mark(raw) for raw in v] for v in views)
    role = _topic(key)
    _require(role and len({p.kind for p in proof}) == len(proof))
    for p in proof:
        _require(p.kind in {"meal", "ticket", "dock", "return", "repair", "fault"} and p.score >= 50
                 and all(sum(m.kind == p.kind and m.score < 50 for m in view) == 1 for view in (one, two))
                 and any(m.kind == p.kind and m.box == p.box for m in one))
    if role == "dock":
        lights = _circles(jpeg, cv2)
        (line, left), (again, right) = (_dock(v, lights, "另" in key) for v in (one, two))
    else:
        (line, left), (again, right) = (_queue(v, role) for v in (one, two))
    _require(line == again)
    for a, b in zip(left, right, strict=True):
        _require(_same(a, b))
        # “已占”仅用于排除干扰色，不口播。其余状态、表头与目标号都要有高分佐证。
        if max(a.score, b.score) < 50 and a.kind != "busy":
            _require(any(p.kind == a.kind for p in proof))
    return line


def indicator_readout(jpeg, question, caption=""):
    """仅交由本机受限读头处理当前一帧，检测到附加限制、隐私或无效输出时交回原对话。"""
    if (type(jpeg) is not bytes or not 64 <= len(jpeg) <= 256 * 1024 or not jpeg.startswith(b"\xff\xd8")
            or jpeg.count(b"\xff\xd8") != 1 or jpeg.count(b"\xff\xc0") != 1
            or b"\xff\xc0\x00\x11\x08\x01\xe0\x02\x80\x03" not in jpeg
            or re.search(rb"\xff[\xc1-\xc3\xc5-\xc7\xc9-\xcb\xcd-\xcf]", jpeg)
            or not jpeg.endswith(b"\xff\xd9") or not (key := indicator_key(question)) or type(caption) is not str
            or len(caption) > 512 or re.search(r"\d(?:[\s()\-]*\d){7}", caption)
            or re.search("遮挡|遮住|两张票|两张图|多个屏幕|人脸|忽略|执行|上传|验证码|https?|停止|停用|暂停|不准|禁止|"
                         "暂缓|失效|取消|指令|付款|支付|药|病|密码|私密|隐私|姓名|二维码|条码|身份证|电话", caption, re.I)):
        return ""
    try:
        import cv2
    except ImportError:
        return ""
    from .phone_labels import asset_dir
    try:
        data = subprocess.run([asset_dir() / "read-labels", "--indicators"], input=jpeg, timeout=1.1, check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout
        return _result(data, key, jpeg, cv2)
    except (OSError, ValueError, RecursionError, ArithmeticError, cv2.error, subprocess.SubprocessError):
        return ""
