"""只根据已授权的公开问句区分场馆、分馆、所问时段，不从候选网页构造新的查询。"""

from dataclasses import dataclass
import re
from urllib.parse import urlsplit

from .phone_public import _AMBIGUOUS
from .phone_research import _VENUE, _fold, can_relay, safe_query


_NAME = rf"[一-龥]{{2,16}}?(?:{_VENUE.pattern}|体育馆|游泳馆|音乐厅|游乐场)(?:[一-龥]{{1,8}}?(?:馆区|院区|分馆|馆|园区))?"
_WEEK = r"周[一二三四五六日末]|工作日"
_DATE = r"(?:\d{4}年(?:\d{1,2}月(?:\d{1,2}[日号])?)?|\d{1,2}月\d{1,2}[日号]|今[天日]|明天|后天)"
_WHEN = rf"(?:(?:{_DATE})?(?:{_WEEK})?|(?:法定)?节假日(?:的周[一二三四五六日])?)"
_PAIR = re.compile(
    rf"({_NAME})(?:和|与|跟|、)({_NAME})(?:的)?({_WHEN})(?:谁|哪[家个座边])({_WHEN})"
    r"(开门|开馆|开园|闭馆|关门|闭园|开放时间|营业时间|开放时长|营业时长)(?:更|比较|要)?([早晚长短])(?:一点|些|呢)?")
_SINGLE = re.compile(
    rf"({_NAME})(?:在|的|每)?({_WHEN})(?:的|还|都)?"
    r"((?:(?:散客|个人(?:参观|入馆|入场)?|团队|团体)?(?:是否|需不需要|需要|要不要|用不用|需|要)?(?:提前)?预约)|"
    r"(?:几点|几时|何时|什么时候|是否|还)?(?:闭馆|关门|闭园|开馆|开园|开放|开门|休馆|开不开(?:馆|门)?|开不开放|开|"
    r"停止入[馆园场]|停止售票|营业|营不营业)(?:时间)?|"
    r"最[晚迟](?:到)?几点(?:还)?(?:能|可以)?(?:进[去馆园场]|入[馆园场]|[买购]票))(?:吗|呢|嘛|呀)?")
_VENUE_HINT = re.compile(r"开放时间|开闭馆时间|开馆时间|参观须知|读者须知|入馆须知|参观指南|入馆时间|预约须知|"
                         r"参观服务|馆服务|服务时间|参观导览|开放安排|服务指南")
_VISIT_PATH = re.compile(r"/(?:visit|guide|opening|service|hours|cgb|cgsj|kfsj)", re.I)


@dataclass(frozen=True)
class Visit:
    """单个或两个明确的机构名、适用日期和时间字段，比较方向和检索词分别保存。"""

    names: tuple[str, ...]
    when: str
    field: str
    direction: str = ""

    @property
    def parent(self):
        """分馆全名中逐字出现的单个上级机构，不能拿地名或泛称当机构。"""
        if len(self.names) == 1 and (kind := _VENUE.search(self.names[0])):
            return self.names[0][:kind.end()]
        return ""

    def queries(self):
        """同一机构补查时保留地域、分馆和日期，双机构各分一轮，检索词绝不取自网页。"""
        topic = {"预约": "参观预约", "散客": "散客预约", "团体": "团体预约"}.get(self.field, "开放时间")
        suffix = {"入场": "停止入馆", "售票": "停止售票", "预约": "预约须知",
                  "散客": "散客预约", "团体": "团体预约"}.get(self.field, "开放时间")
        weekly = re.fullmatch(_WEEK, self.when)
        if self.direction:
            words = (self.names if weekly or not self.when else
                     tuple(f'"{name}" {topic} {self.when}' for name in self.names))
        else:
            name, = self.names
            # 用完整馆名补查官方导览，核验时始终用原问。具体日期、人群、预约条件不省略。
            guide = (weekly or not self.when) and self.field in {"开门", "闭门", "入场", "售票", "开闭"}
            words = (f"{name}{self.when} {suffix}", name if guide else f'"{name}" {topic} {self.when}'.strip())
            if weekly and self.field == "开闭" and self.parent and self.parent != name:
                # 普通周休规则允许补看所属机构，未列分馆名的规则只能标为待核对。
                words = (name, self.parent)
        return words if all(safe_query(w) and can_relay(w) for w in words) else ()

    def priority(self, title, url, preview):
        """读页前只按名称与栏目相关性排序，不把标题、域名或摘要当成参观规则。"""
        heading = re.sub(r"\s+", "", title)
        explicit = any(name in heading for name in self.names)
        if not explicit and self.parent and self.parent in heading:
            # “东馆服务 - 某市图书馆”与“某市图书馆东馆”都可排到前面读，取证仍要检查实际标题。
            explicit = self.names[0][len(self.parent):] in heading
        if not explicit:
            if self.parent and self.parent in heading:
                return 6 + 8 * int(bool(_VENUE_HINT.search(heading)))
            return 0 if any(name in preview for name in self.names) else -10
        exact = any(heading.startswith(name) and heading[len(name):] in ("", "官网", "官方网站") for name in self.names)
        points = 16 + 13 * int(exact) + 18 * int(bool(_VENUE_HINT.search(heading)))
        points += 15 * int(bool(_VISIT_PATH.search(urlsplit(url).path)))
        points -= 15 * int(bool(re.search(r"攻略|打卡|游记|推荐|百科|问答|排行榜|馆藏|书目|讲解", heading)))
        return points


def visit(query):
    """只拆完整的具名场馆短问，日期、地点或比较维度存在歧义时保持原路径。"""
    if (not isinstance(query, str) or len(query) > 90 or not re.search(r"[馆院园区场厅館園區場廳]", query)
            or not safe_query(query) or not can_relay(query)):
        return None
    text = re.sub(r"\s+", "", _fold(query)).strip("?。!")
    leading = re.match(rf"^({_DATE}|{_WEEK}),?", text)
    if leading:
        text = text[leading.end():]
    if matched := _PAIR.fullmatch(text):
        first, second, before, after, action, direction = matched.groups()
        names, when = (first, second), before or after
        if first in second or second in first or before and after:
            return None
        field = "时长" if action.endswith(("时间", "时长")) else "开门" if action.startswith("开") else "闭门"
        if (field == "时长") != (direction in "长短"):
            return None
    elif matched := _SINGLE.fullmatch(text):
        name, when, action = matched.groups()
        names, direction = (name,), ""
        if action.endswith("预约"):
            field = "散客" if action.startswith(("个人", "散客")) else "团体" if action.startswith(("团队", "团体")) else "预约"
        elif re.search("售票|买票|购票", action):
            field = "售票"
        elif re.search("停止入|最晚|最迟", action):
            field = "入场"
        elif re.search("几点|几时|何时|什么时候", action):
            field = "闭门" if re.search("闭|关", action) else "开门"
        else:
            field = "开闭"
    else:
        return None
    if leading:
        if when:
            return None
        when = leading[1]
    if any(_AMBIGUOUS.search(n) or not can_relay(n) or len(_VENUE.findall(n)) > 1
           or re.search(r"查|搜索|是否|停[止业]|预约|参观|上传|私人|手机号|身份证|屏幕|电视|镜头|图片|海报|"
                        r"[这那哪][个座家幢]|[年月]周|周[一二三四五六日末]", n) for n in names):
        return None
    return Visit(names, when, field, direction)


_RANGE = r"周[一二三四五六日](?:至|到|[-—~])周[一二三四五六日]"
_SPAN = rf"{_RANGE}|{_WEEK}|每天|每日|\d{{4}}年\d{{1,2}}月\d{{1,2}}[日号]"
_EXCEPTION = re.compile(
    r"休息|午休|调整|除外|节假|假日|假期|季节|旺季|淡季|暂停|休馆|不开放|临时|专场|延长|延时|延迟|"
    r"闭馆日|提前|推迟|顺延|例外|分时|另行|试行|试运行|截止日期|以.{1,8}为准|如遇|改为|不再|更正|作废|辟谣|传言")
_SUBJECT = re.compile(r"本馆|分馆|馆区|院区|园区|[东西南北]馆|新馆|旧馆|老馆")


def matches_scope(plan, text, title):
    """分馆不能只靠总馆名称补齐，明确指定的年月日不借用常规星期。"""
    if not plan or plan.direction:
        return True
    name, = plan.names
    kind = _VENUE.search(name)
    heading = re.sub(r"\s+", "", _fold(title or ""))
    raw = re.sub(r"\s+", "", _fold(text))
    if plan.when and plan.field in {"开门", "闭门", "入场", "售票"} and _EXCEPTION.search(heading + raw):
        return False
    if kind and kind.end() < len(name):
        if name not in raw or _SUBJECT.search(heading.replace(name, "")):
            return False
        if _VENUE.search(heading) and name not in heading:
            return False
    elif _SUBJECT.search(heading.replace(name, "")) or re.search(name + r"(?:[东西南北新旧老]馆|分馆|馆区|院区)", raw):
        return False
    if requested := re.match(r"\d{4}年\d{1,2}月\d{1,2}[日号]", plan.when):
        if not _applies(plan.when, requested[0]) or requested[0].replace("号", "日") not in raw.replace("号", "日"):
            return False
    return True


@dataclass(frozen=True)
class Hours:
    """由一个具名馆的完整原句独立计算所问时刻，以原问中的位置区分两个比较对象。"""

    text: str
    index: int
    day: str
    minute: int
    field: str

    @property
    def claim(self):
        """在同一个问题内，只有同一侧时刻不同才是分歧。"""
        return f"场馆{self.index}{self.field}={self.day}/{self.minute}"


def _applies(request, actual):
    """不能把普通星期迁到指定年月日，周末、工作日须覆盖完整范围。"""
    from datetime import date
    from .phone_research import _facets
    if not request:
        return actual in {"每天", "每日"}
    if match := re.fullmatch(r"(\d{4})年(\d{1,2})月(\d{1,2})[日号](周[一二三四五六日])?", request):
        try:
            day = date(*map(int, match.groups()[:3]))
        except ValueError:
            return False
        if match[4] and match[4] != "周" + "一二三四五六日"[day.weekday()]:
            return False
        return actual.replace("号", "日") == request.removesuffix(match[4] or "").replace("号", "日")
    if not re.fullmatch(_WEEK, request) or not re.fullmatch(rf"{_WEEK}|{_RANGE}|每日|每天", actual):
        return False
    if actual in {"每天", "每日"} or actual == request:
        return True
    if "工作日" in (request, actual):
        return False
    required = {"周六", "周日"} if request == "周末" else {request}
    return required <= _facets(actual)["星期"]


def _values(clause):
    """标注明确的起止区间和入场、售票各自解析，不把闭馆当作停止入场。"""
    from .phone_excerpts import _CLOCK, _minutes, _times
    clause = re.sub(r"^(?:开放时间|营业时间|开闭馆时间)(?:为|是|:)?", "", clause)
    if span := re.fullmatch(rf"({_CLOCK})(?:-|—{{1,2}}|~|至|到)({_CLOCK})(?:\(([^()]+)\)|,(.+))?", clause):
        start, end = _minutes(span[1]), _minutes(span[2])
        tail = span[3] or span[4]
        extra = _times(tail) if tail else {}
        if start is None or end is None or start >= end or tail and not extra:
            return {}
        if extra.keys() - {"入场", "售票"} or any(not start <= at <= end for at in extra.values()):
            return {}
        return {"开门": start, "闭门": end, **extra}
    return _times(clause)


def read_hours(plan, body, title="", *, clipped=False):
    """仅接收单一对象、日期、时段和完整句子。网页标题、页内导航与摘要不能单独提供主语。"""
    from .phone_excerpts import _CLOCK, _text
    if not plan or plan.field not in {"开门", "闭门", "时长", "入场", "售票"}:
        return None
    if (clipped or not isinstance(body, str) or not 0 < len(body) < 3500
            or title and not can_relay(title) or _EXCEPTION.search(_text(title + body))):
        return None
    heading = _text(title)
    if any(not _applies(plan.when, span) for span in re.findall(_SPAN, heading)):
        return None
    if re.search(r"\d{1,4}[年月日号]", re.sub(_SPAN, "", heading)):
        return None
    found = None
    for segment in re.split(r"(?<=[。！？!?])|[\r\n]+", body):
        raw = segment.strip()
        text = _text(raw)
        if not re.search(_CLOCK, text):
            continue
        if (found or not raw.endswith("。") or not can_relay(raw) or body.count(raw) != 1
                or re.search(r"[,，、:：]。$", raw)):
            return None
        for index, name in enumerate(plan.names):
            row = re.fullmatch(
                rf"{name}(?:的)?(?:(?:开放时间|营业时间)(?:为|是|:)?)?(?:在|每|逢)?({_SPAN})[:,]?(.+)", text)
            if row:
                break
        else:
            return None
        if not _applies(plan.when, row[1]):
            return None
        # 不能以总馆页或另一分馆的标题补足未写明的场馆。完整主语也须与标题中的具体分馆相符。
        if (_SUBJECT.search(heading.replace(name, "")) or
                _VENUE.search(heading) and name not in heading or
                any(other != name and other in heading for other in plan.names)):
            return None
        values = _values(row[2])
        if plan.field == "时长" and values.keys() >= {"开门", "闭门"}:
            minute = values["闭门"] - values["开门"]
        elif plan.field in values:
            minute = values[plan.field]
        else:
            return None
        found = Hours(raw, index, plan.when or "每日", minute, plan.field)
    return found


def compare(plan, left, right):
    """限同一问句、同一天和同一时间维度，逐分计算并回报两个原始值。"""
    from .phone_excerpts import _delta
    if (not plan or not plan.direction or not left or not right or left.index != 0 or right.index != 1
            or left.day != right.day or left.field != right.field or left.field != plan.field):
        return ""
    verb = {"闭门": "关门", "开门": "开门", "时长": "开放时间"}[plan.field]
    gap = left.minute - right.minute
    winner = plan.names[0 if (gap > 0) == (plan.direction in "晚长") else 1]
    result = f"{winner}{verb}{plan.direction}{_delta(gap)}" if gap else f"两处{verb}相同"
    details = []
    for name, entry in zip(plan.names, (left, right)):
        hour, minute = divmod(entry.minute, 60)
        clock = f"{hour}点" + (f"{minute}分" if minute else "")
        details.append(name + ("开放" + _delta(entry.minute) if plan.field == "时长" else clock + verb))
    return f"{left.day}，{result}。" + "，".join(details) + "。"


def inconsistent(left, right):
    """把同页两馆原文和单馆独立原文投到相同的日期、对象和时间维度再比较。"""
    if left.startswith("比较="):
        left, right = right, left
    part = re.fullmatch(r"场馆([01])(开门|闭门|时长)=([^/]+)/(\d{1,4})", left)
    if not part or not right.startswith("比较="):
        return False
    rows = right[3:].split("/")
    if len(rows) != 2:
        return False
    match = re.fullmatch(r"([^,]+),(\d{1,4}),(\d{1,4})", rows[int(part[1])])
    if not match or match[1] != part[3]:
        return False
    start, end = int(match[2]), int(match[3])
    return int(part[4]) != {"开门": start, "闭门": end, "时长": end - start}[part[2]]
