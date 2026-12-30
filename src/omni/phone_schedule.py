"""本机营业时间表和到场时刻复核。只处理已绑定画面的受限字段，不接触原图、工具或会话状态。"""

from dataclasses import dataclass
from datetime import date
from itertools import combinations
import json
import re
import unicodedata


_VENUE = (r"店|商店|商场|书店|咖啡馆|餐厅|阅览室|阅读室|图书馆|游泳馆|展览馆|博物馆|博物院|艺术馆|美术馆|"
          r"科技馆|体育馆|水族馆|文化馆|公园|景区|活动室|服务中心")
_SIGN = r"营业时间表|开放时间表|时间表|日历|表格|表|牌子|牌|招牌|告示牌|告示|图|图片|照片"
_SCENE = (
    rf"(?:这里|这儿|这(?:家|个|座)(?:{_VENUE})|"
    rf"(?:这[张个块份]?)?(?:{_SIGN})(?:上面|上|里|中)(?:标注的|写的|标的|显示的)?|"
    rf"这[张个块份]?(?:{_SIGN}))"
)
_LOOK = r"(?:看一下|看下|看看|看|瞧瞧|读一下)"
_PREFIX = rf"(?:请你|请问|请|你|麻烦你|帮我|帮忙)?(?:{_LOOK}|告诉我|按|根据)?"
_WEEK = r"(?:周|星期|礼拜)[一二三四五六日天]|周末|工作日|平日"
_MONTH_DAY = r"(?:[0-9]{1,2}|[一二三四五六七八九十]{1,3})"
_DATE = rf"(?:(?:[0-9]{{4}}|[〇零一二三四五六七八九]{{4}})年)?{_MONTH_DAY}月{_MONTH_DAY}[日号]"
_REQUEST = re.compile(
    _PREFIX + rf"(?P<before>{_SCENE}的?)?(?P<day>{_WEEK}|{_DATE})(?P<after>{_SCENE})?"
    r"的?(?P<part>上午|下午|早上|晚上|中午|凌晨)?(?:是)?(?P<ask>.+?)[呢呀啊]?"
)
_ENTER = r"(?:进馆|入馆|进场|入场|进园|入园|进去|进)"
_CUTOFF = (
    rf"(?:最晚)?(?:几点|什么时候|几时)(?:起|后|以后|之后)?(?:就)?(?:停止|截止|不能再?|不让|不准){_ENTER}(?:了)?|"
    rf"最晚(?:到)?几点(?:还能|可以|能)?{_ENTER}|(?:停止|截止|最后){_ENTER}(?:的?时间)?(?:是)?(?:几点|什么时候)"
)
_LEAD = rf"(?:闭馆|闭园|关门|打烊)前(?:几|多少)分钟(?:停止|截止){_ENTER}"
_TIME_DIGITS = r"[0-9零〇一二三四五六七八九十两]"
_ARRIVAL = re.compile(
    rf"(?P<hour>{_TIME_DIGITS}{{1,3}})(?::(?P<clock>[0-5]\d)|[点时]"
    rf"(?P<minutes>半|一刻|三刻|{_TIME_DIGITS}{{1,3}}分?|整)?)"
    r"(?:赶到|到达|到场|到|过去|来|去)(?:这里|现场|门口|那里)?(?:的话)?"
    rf"(?:(?:还)?(?:来得及|赶得上|让|能|可以|有时间){_ENTER}(?:了)?[吗嘛么不]|"
    rf"(?:还)?(?:能不能|来不来得及|能否|可不可以|是否还能|让不让){_ENTER}(?:吗)?)"
    rf"(?:[?。]?(?:{_CUTOFF}))?"
)
_INTENTS = {
    "begin": r"(?:几点|几时|什么时候|什么时间)(?:开门|开店|开馆|开始营业|开放|营业|开始开放)|"
             r"(?:开门|开馆|开始营业)(?:时间(?:是什么)?|(?:时间)?是?几点)",
    "end": r"(?:几点|几时|什么时候|什么时间)(?:关门|闭馆|闭店|打烊|歇业|结束营业|停止营业|结束开放)|"
           r"(?:营业|开放)到几点|(?:关门|闭馆|打烊)(?:时间(?:是什么)?|(?:时间)?是?几点)",
    "range": r"(?:营业|开放|服务)(?:时间|时段)(?:是什么|是多少|是?从?几点到几点)?|从?几点到几点(?:营业|开放)?",
    "status": r"(?:开门|开店|开馆|营业|开放|休息|闭馆|开)吗|开不开门|开不开馆|开不开|有没有营业",
}
_WEEK_MASK = dict(zip("一二三四五六日天", (1, 2, 4, 8, 16, 32, 64, 64)))
_WEEK_MASK.update(工作日=31, 平日=31, 周末=96)
_DAYS = {"date", "md", "days"}
_DIGITS = "零一二三四五六七八九"
_YEAR = str.maketrans(_DIGITS + "〇", "01234567890")


def _require(condition):
    """只有完整且无歧义的字段可替代原答，其余情况统一交回原对话。"""
    if not condition:
        raise ValueError


def _number(text):
    """只解读日期中的一至三十一，拒绝缺位、叠读和无效的中文数词。"""
    if text.isascii():
        return int(text)
    if len(text) == 1 and text in _DIGITS:
        return _DIGITS.index(text)
    match = re.fullmatch(r"([二三])?十([一二三四五六七八九])?", text)
    _require(match)
    return _DIGITS.index(match[1] or "一") * 10 + _DIGITS.index(match[2] or "零")


def _day_key(text):
    """周几用七位掩码，月日和完整年月日分开保留，绝不推断当前年份或节假日。"""
    if "月" not in text:
        return (_WEEK_MASK[text] if text in _WEEK_MASK else _WEEK_MASK[text[-1]],)
    year, _, md = text[:-1].rpartition("年")
    month, day = map(_number, md.split("月"))
    number = int(year.translate(_YEAR)) if year else 2000
    _require(1900 <= number <= 2099 and date(number, month, day))
    return (number, month, day) if year else (month, day)


def _time_number(text):
    """解析时分，支持两点、零五分、四十等常见转写，不把叠读或超过两位的数字默认为时刻。"""
    if text.isascii():
        _require(len(text) <= 2)
        return int(text)
    text = text.replace("〇", "零")
    if text == "两":
        return 2
    if re.fullmatch(r"零?[零一二三四五六七八九]", text):
        return _DIGITS.index(text[-1])
    match = re.fullmatch(r"([二三四五])?十([一二三四五六七八九])?", text)
    _require(match)
    return 10 * _DIGITS.index(match[1] or "一") + _DIGITS.index(match[2] or "零")


def _arrival_minutes(match, part):
    """统一为当日零点起算的分钟数，拒绝上午和下午矛盾或模糊的十二小时制问法。"""
    hour = _time_number(match["hour"])
    fraction = match["clock"] or match["minutes"] or "整"
    marks = {"整": 0, "半": 30, "一刻": 15, "三刻": 45}
    minute = marks[fraction] if fraction in marks else _time_number(fraction.removesuffix("分"))
    _require(0 <= hour < 24 and 0 <= minute < 60)
    if part in ("凌晨", "早上", "上午"):
        _require(hour < 12)
    elif part == "中午":
        hour = 13 if hour == 1 else hour
        _require(11 <= hour <= 13)
    elif part in ("下午", "晚上"):
        _require(hour and not (part == "晚上" and hour == 12))
        if hour < 12:
            hour += 12
    else:
        displayed = match["hour"].isascii() and len(match["hour"]) == 2 and len(fraction.removesuffix("分")) == 2
        _require(hour == 0 or hour >= 12 or match["hour"].startswith("0") or displayed)
    return hour * 60 + minute


def _normalized(text):
    """保留时分和问题边界，统一数字星期及常见繁简语音转写，仍须后续整句核验。"""
    text = unicodedata.normalize("NFKC", text).replace(" ", "")
    text = text.translate(str.maketrans("禮週點時還讓趕進場館嗎鐘幾閉兩", "礼周点时还让赶进场馆吗钟几闭两"))
    return re.sub(r"(周|星期|礼拜)([1-7])", lambda m: m[1] + "一二三四五六日"[int(m[2]) - 1], text)


def _request(question):
    """只接单个日期。普通时间问题须明确指图；到场问题须有时刻及入场疑问，可连问同一截止时间。"""
    if type(question) is not str or not 1 <= len(question) <= 80:
        return None
    text = _normalized(question)
    text = re.sub(r"[?。!]$", "", text)
    if text.startswith(",") or text.endswith(",") or ",," in text:
        return None
    text = text.replace(",", "")
    # “看牌子”本身指定了视图，单说“周几开门”或一般性的店铺信息不算。
    text = re.sub(rf"({_LOOK})(?={_SIGN})", r"\1这", text)
    personal = re.match(r"^我(?=周|星期|礼拜|[零〇一二三四五六七八九十0-9])", text)
    match = _REQUEST.fullmatch(text[personal.end():] if personal else text)
    if not match or match["before"] and match["after"]:
        return None
    try:
        day, part, ask = _day_key(match["day"]), match["part"], match["ask"]
        if arrival := _ARRIVAL.fullmatch(ask):
            return day, None, "arrival", _arrival_minutes(arrival, part)
        if personal or not (match["before"] or match["after"]) or part in ("凌晨", "中午"):
            return None
        if not part and re.fullmatch(_CUTOFF, ask):
            return day, None, "cutoff"
        if not part and re.fullmatch(_LEAD, ask):
            return day, None, "lead"
        intents = [name for name, pattern in _INTENTS.items() if re.fullmatch(pattern, ask)]
        if len(intents) == 1:
            return day, part, intents[0]
    except ValueError:
        return None


def schedule_question(text: str) -> bool:
    """给视图路由和本机读数共用的纯判断，不授予操作、搜索、查历史或重新拍照的权限。"""
    return _request(text) is not None


def schedule_key(text: str) -> str:
    """只对已通过整句校验的现场时段问题去标点，让时分冒号不被上层吞成一串数字。"""
    if not schedule_question(text):
        return ""
    key = _normalized(text).replace("〇", "零")
    key = re.sub(r"(\d{1,2}):([0-5]\d)", r"\1点\2分", key)
    key = re.sub(r"[ ,。!?]", "", key)
    return key if len(key) <= 64 and schedule_question(key) else ""


@dataclass(frozen=True)
class _Cell:
    """只保留有限小整数、已知类别、千分位边界框和识别评分。"""

    kind: str
    values: tuple[int, ...]
    box: tuple[int, ...]
    score: int

    @property
    def x(self):
        """文字框的水平中心。"""
        return (self.box[0] + self.box[2]) / 2

    @property
    def y(self):
        """文字框的纵向中心，原点在左上角。"""
        return (self.box[1] + self.box[3]) / 2

    @property
    def height(self):
        """用相对字高限制上下行分组。"""
        return self.box[3] - self.box[1]


def _cell(raw):
    """严格校验工具协议、日期、星期、时段、坐标和置信度，拒绝任何附加文字。"""
    _require(type(raw) is dict and set(raw) == {"kind", "values", "box", "confidence"})
    kind, values, box, score = raw["kind"], raw["values"], raw["box"], raw["confidence"]
    _require(type(kind) is str and type(values) is list and len(values) <= 5 and type(box) is list and len(box) == 4)
    _require(all(type(v) is int for v in (*values, *box, score)) and 30 <= score <= 100)
    _require(0 <= box[0] < box[2] <= 1000 and 0 <= box[1] < box[3] <= 1000 and box[3] - box[1] >= 10)
    if kind == "date":
        _require(len(values) == 3 and 1900 <= values[0] <= 2099 and date(*values))
    elif kind == "md":
        _require(len(values) == 2 and date(2000, *values))
    elif kind == "clock":
        _require(len(values) == 1 and 0 <= values[0] < 1440)
    elif kind == "entryLead":
        _require(len(values) == 1 and 1 <= values[0] <= 240)
    elif kind == "entryCut":
        _require(not values or len(values) == 1 and 0 <= values[0] < 1440)
    elif kind in ("days", "restDays"):
        _require(len(values) == 1 and 0 < values[0] < 128)
    elif kind in ("slots", "daySlots"):
        if kind == "daySlots":
            _require(len(values) in (3, 5) and 0 < values[0] < 128)
        times = values[1:] if kind == "daySlots" else values
        _require(len(times) in (2, 4) and all(0 <= n < 1440 for n in times))
    else:
        _require(kind in ("venue", "sched", "bilingual", "axis", "rest", "begin", "end", "shut", "cut") and not values)
    return _Cell(kind, tuple(values), tuple(box), score)


def _same(first, second):
    """两次必须同值、同位置，短小文字框也要在两轴各至少重叠自身的一半。"""
    if (first.kind != second.kind or first.values != second.values or abs(first.x - second.x) > 25
            or abs(first.y - second.y) > 23 or max(abs(a - b) for a, b in zip(first.box, second.box)) > 40):
        return False
    a, b = first.box, second.box
    for i in (0, 1):
        overlap = min(a[i + 2], b[i + 2]) - max(a[i], b[i])
        if 2 * overlap < min(a[i + 2] - a[i], b[i + 2] - b[i]):
            return False
    return True


def _views(payload):
    """两份完整表必须一一对应，双低分的时刻和双语标题还须通过第三次同值同框确认。"""
    _require(type(payload) is bytes and len(payload) <= 4096)
    views = json.loads(payload)
    _require(type(views) is list and len(views) in (2, 3)
             and all(type(v) is list and 2 <= len(v) <= 12 for v in views[:2]))
    first, second = ([_cell(raw) for raw in view] for view in views[:2])
    checks = []
    if len(views) == 3:
        _require(type(views[2]) is list and 1 <= len(views[2]) <= len(first))
        checks = [_cell(raw) for raw in views[2]]
    pool = list(second)
    for item in first:
        matches = [other for other in pool if _same(item, other)]
        _require(len(matches) == 1)
        if max(item.score, matches[0].score) < 50:
            _require(item.kind in ("bilingual", "slots", "clock"))
            votes = [c for c in checks if c.score >= 50 and _same(c, item) and _same(c, matches[0])]
            _require(len(votes) == 1)
            checks.remove(votes[0])
        pool.remove(matches[0])
    _require(not pool and not checks)
    return first, second


def _rows(view, slope):
    """按一个小角度矫正中心位置，再用字高判同行。交叉、重叠、缺表头均不采信。"""
    ordered = sorted(((cell.y - slope * cell.x, cell) for cell in view), key=lambda pair: pair[0])
    groups = []
    for position, item in ordered:
        if groups:
            origin, anchor = groups[-1][0]
            if position - origin <= min(34, .55 * min(anchor.height, item.height)):
                groups[-1].append((position, item))
                continue
            _require(position - groups[-1][-1][0] >= max(34, .62 * max(anchor.height, item.height)))
        groups.append([(position, item)])
    lines = []
    for group in groups:
        row = sorted((cell for _, cell in group), key=lambda cell: cell.x)
        _require(all(b.box[0] >= a.box[2] - 8 for a, b in zip(row, row[1:])))
        lines.append(row)
    if len(lines[0]) == 1 and lines[0][0].kind == "venue":
        lines = lines[1:]
    _require(len(lines) >= 2 and len(lines[0]) == 1 and lines[0][0].kind in ("sched", "bilingual"))
    return lines[1:]


def _grid(lines):
    """用表头确定横竖方向和列含义。旧 cut 包含停止售票，不能用于判断能否进场。"""
    header = lines[0]
    _require(len(header) >= 3 and len(lines) >= 2 and all(len(row) == len(header) for row in lines))
    _require(all(abs(a.x - b.x) <= 60 for row in lines[1:] for a, b in zip(header, row)))
    if all(cell.kind in _DAYS for cell in header[1:]):
        lines = list(zip(*lines))
        header = lines[0]
    fields = ["end" if v.kind == "shut" else v.kind for v in header[1:]]
    _require(all(not v.values for v in header[1:]) and len(fields) == len(set(fields)))
    _require(set(fields) in ({"begin", "end"}, {"end", "cut"}, {"begin", "end", "cut"},
                             {"end", "entryCut"}, {"begin", "end", "entryCut"}))
    for row in lines[1:]:
        _require(row[0].kind in _DAYS and all(v.kind == "clock" for v in row[1:]))
        times = {key: v.values[0] for key, v in zip(fields, row[1:])}
        begin, end = times.get("begin", -1), times["end"]
        if "cut" in times:
            _require(begin < times["cut"] <= end)
        yield row[0].values, (begin, end), times.get("entryCut")


def _entries(lines):
    """支持整行、分列和多时段。只有明确写休息或闭馆才按当天不开放处理。"""
    if lines[0][0].kind == "axis":
        yield from _grid(lines)
        return
    for row in lines:
        key = row[0]
        if key.kind in ("daySlots", "restDays"):
            _require(len(row) == 1)
            yield key.values[:1], key.values[1:], None
        else:
            _require(key.kind in _DAYS and len(row) >= 2)
            if len(row) == 2 and row[1].kind in ("rest", "shut"):
                yield key.values, (), None
            else:
                _require(all(item.kind == "slots" for item in row[1:]))
                yield key.values, tuple(t for item in row[1:] for t in item.values), None


def _table(lines):
    """合并同日分段，拒绝星期重叠、多类日期、跨日、休息和开放冲突以及相交的时段。"""
    table, cutoffs = {}, {}
    lead = absolute = None
    footer = lines[-1]
    tag = footer[0]
    transposed = lines[0][0].kind == "axis" and all(v.kind in _DAYS for v in lines[0][1:])
    if tag.kind == "entryLead" or (tag.kind in ("entryCut", "cut") and not transposed):
        # 不允许在日期行中间碰到提示就把它套用到其他日期。
        _require(len(lines) > 1)
        lines = lines[:-1]
        _require(not any(cell.kind in {"entryCut", "cut"} for row in lines for cell in row))
        if tag.kind == "entryLead":
            _require(len(footer) == 1)
            lead, = tag.values
        elif tag.values:
            _require(len(footer) == 1)
            absolute, = tag.values
        else:
            _require(len(footer) == 2 and footer[1].kind == "clock")
            if tag.kind == "entryCut":
                absolute, = footer[1].values
    for day, periods, cutoff in _entries(lines):
        _require(day not in table or (table[day] and periods))
        if cutoff is not None:
            _require(day not in cutoffs)
            cutoffs[day] = cutoff
        spans = list(zip(periods[::2], periods[1::2]))
        _require(all(begin < end for begin, end in spans))
        table.setdefault(day, []).extend(spans)
    _require(len({len(day) for day in table}) == 1)
    if len(next(iter(table))) == 1:
        _require(all(not (x[0] & y[0]) for x, y in combinations(table, 2)))
    for day, spans in table.items():
        spans.sort()
        _require(len(spans) <= 3 and all(a[1] < b[0] for a, b in zip(spans, spans[1:])))
        if spans:
            begin, end = spans[-1]
            cutoff = end - lead if lead is not None else cutoffs.get(day, absolute)
            if cutoff is not None:
                _require(0 <= cutoff <= end and cutoff > begin)
                cutoffs[day] = cutoff
    return tuple(sorted((day, tuple(spans), cutoffs.get(day)) for day, spans in table.items()))


def _unique(view):
    """在约正负五度内尝试分行，所有有效排列必须还原同一张表。"""
    tables = set()
    for step in range(-5, 6):
        try:
            tables.add(_table(_rows(view, step / 40)))
        except ValueError:
            continue
    _require(len(tables) == 1)
    return tables.pop()


def _lookup(table, day):
    """周末和工作日要全覆盖且各日一致。只问月日时，跨年同日不得擅自选一年。"""
    if len(day) > 1:
        matches = [row for row in table if row[0] == day or (len(day) == 2 and row[0][-2:] == day)]
        _require(len(matches) == 1)
        key, spans, cutoff = matches[0]
        year = f"{key[0]}年" if len(key) == 3 else ""
        return f"{year}{key[-2]}月{key[-1]}日", spans, cutoff
    _require(len(table[0][0]) == 1)
    mask = day[0]
    matches = [row for row in table if row[0][0] & mask]
    _require(sum(row[0][0] & mask for row in matches) == mask and len({row[1:] for row in matches}) == 1)
    label = "周末" if mask == 96 else "工作日" if mask == 31 else "周" + "一二三四五六日"[mask.bit_length() - 1]
    return label, *matches[0][1:]


def _clock(value):
    """视觉短答直接口播时也能区分时分和比例，不把缺失的开门列当成零点。"""
    _require(0 <= value < 1440)
    hour, minute = divmod(value, 60)
    fraction = ("零" if minute < 10 else "") + f"{minute}分" if minute else ""
    return f"{hour}点{fraction}"


def _sentence(table, day, part, intent, arrival=None):
    """按用户问的开始、结束或完整时段生成短句，不引用图中自由文字。"""
    label, spans, cutoff = _lookup(table, day)
    prefix = f"表上写着，{label}"
    if not spans:
        return prefix + "不开放。"
    if intent in ("arrival", "cutoff", "lead"):
        _require(cutoff is not None)
        rule = f"{label}{_clock(cutoff)}停止入场。"
        if intent == "lead":
            gap = spans[-1][1] - cutoff
            return rule + (f"比闭馆提前{gap}分钟。" if gap else "和闭馆时间相同。")
        if intent == "cutoff":
            return "按表上安排，" + rule
        if arrival >= cutoff:
            return "来不及了，" + rule
        _require(spans[0][0] >= 0)
        if any(begin <= arrival < end for begin, end in spans):
            return "按表上安排来得及，" + rule
        opens = next(begin for begin, _ in spans if begin > arrival)
        return f"到时还不能进，{_clock(opens)}开始开放，" + rule
    if part:
        if part in ("上午", "早上"):
            spans = [(x, y) for x, y in spans if x >= 0 and y <= 720]
        elif part == "下午":
            spans = [(x, y) for x, y in spans if 720 <= x < 1080]
        else:
            spans = [(x, y) for x, y in spans if x >= 1080]
        _require(len(spans) == 1)
    if intent == "begin":
        return prefix + _clock(spans[0][0]) + "开始开放。"
    if intent == "end":
        return prefix + _clock(spans[-1][1]) + "结束开放。"
    hours = "、".join(_clock(x) + "到" + _clock(y) for x, y in spans)
    return prefix + "的开放时段是" + hours + "。"


def schedule_answer(payload: bytes, question: str) -> str:
    """只有整句、两个视图及全表布局同时成立才输出答案，任何失败都保留原答。"""
    request = _request(question)
    if not request:
        return ""
    try:
        first, second = (_unique(view) for view in _views(payload))
        _require(first == second)
        return _sentence(first, *request)
    except (ValueError, OverflowError, RecursionError):
        return ""
