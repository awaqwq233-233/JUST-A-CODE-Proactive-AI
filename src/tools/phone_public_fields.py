"""核对已读公开页面里的具名事实与连续时段字段。检索摘要和标题均不能提供数值。"""

from dataclasses import dataclass
import re
from urllib.parse import urlsplit

from .phone_landmarks import landmark
from .phone_research import _VENUE, _fold, _spoken, can_relay
from .phone_venues import _WEEK, _applies, _values, visit
from .web_search import public_url, SearchError


@dataclass(frozen=True)
class Field:
    """保留静态原字段、可比数值、口语读法和未核实的适用范围。"""

    text: str
    claim: str
    answer: str
    partial: bool = False


_CLOCK = r"(?:[01]?\d|2[0-3])[:：][0-5]\d"
_WEEKDAY = r"(?:周|星期|礼拜)[一二三四五六日天]"
_DAY = rf"(?:{_WEEKDAY}(?:\s*(?:到|至|[-—~～])\s*{_WEEKDAY})?|周末|每日|每天)"
_SEPARATOR = r"\s*[:：]?\s+"
_WHOLE = re.compile(
    rf"(?<!\S)(?:开放时间|服务时间|营业时间){_SEPARATOR}(?:每)?({_DAY}){_SEPARATOR}"
    rf"({_CLOCK})\s*(?:到|至|[-—~～])\s*({_CLOCK})\s+"
    r"(?:开放)?全馆(?:[（(]含[一-龥]{1,12}[）)])?(?=\s|$|。)")
_COLUMNS = re.compile(
    rf"(?<!\S)(?:({_DAY}){_SEPARATOR})?({_CLOCK})\s+开馆时间\s+"
    rf"({_CLOCK})\s+(停止入馆|停止售票)\s+({_CLOCK})\s+闭馆时间(?=\s|$|。)")
_INTERVAL = re.compile(
    rf"(?<!\S)(?:开放时间|开馆时间|营业时间)[：:\s]+(?:每)?({_DAY})[：:\s]+"
    rf"({_CLOCK}\s*(?:到|至|[-—~～])\s*{_CLOCK}"
    rf"(?:\s*[（(]\s*{_CLOCK}\s*停止(?:入馆|入场|售票)\s*[）)])?)(?=$|。)")
_WEEKLY = re.compile(
    rf"(?<!\S)每({_WEEKDAY})闭馆[（(](?:国家)?法定节假日除外[）)](?=\s|$|。)")
_SPECIAL = re.compile(r"延长|延时|另行|缩短|调整|暂停|临时|例外|节假日|假期|暑期|寒假|[冬夏旺淡]季|特例|分时段|专场|"
                      r"取消|试行|除外|部分开放|限时|仅限|曾经|原定|恢复|以.{1,6}为准")
_INVALID = re.compile(r"例题|举例|示例|样例|已失效|作废|更正|错误|辟谣|不实|假设|并非|不适用|仅作参考|时间有误|不再执行")
_CONTEXT = re.compile(r"分馆|馆区|[东西南北]馆|[一二三四五六七八九十]楼|讲解|书库|展厅|展览|"
                      r"阅览室|自修室|自习室|大厅|借还|暑期|寒假|[冬夏旺淡]季|\d{1,4}[年月日]")
_TITLE_ROLE = r"参观服务|服务时间|开放时间|开馆时间|服务指南|读者服务|参观指南|网站首页|首页|官方网站|官网"
_EVENTS = {"开门": "开馆时间", "闭门": "闭馆时间", "入场": "停止入馆", "售票": "停止售票"}


def _minutes(raw):
    """只接纳带明确分隔符的 24 小时制，不猜上午或下午。"""
    hour, minute = map(int, _fold(raw).split(":"))
    return hour * 60 + minute


def _clock(minute):
    """只省略为零的分钟，不改变时段。"""
    hour, minute = divmod(minute, 60)
    return f"{hour}点" + (f"{minute}分" if minute else "")


def _subject(title, name):
    """题头必须是所问机构或它的明确服务栏目，不能只以名称子串匹配。"""
    labels = re.split(r"\s*[-_—|·]+\s*", _fold(title))
    return name in labels and all(word == name or re.fullmatch(_TITLE_ROLE, word) for word in labels)


def _other_ranges(raw, match):
    """早晚局部服务不改变全馆时间。另一个未标范围的时刻、另一组全馆时段均不能忽略。"""
    if re.search(_CLOCK, raw[:match.start()]):
        return True
    remaining = raw[match.end():]
    remaining = re.sub(
        rf"(?<!\S){_CLOCK}\s*(?:到|至|[-—~～])\s*{_CLOCK}\s+(?:仅|只)?开放"
        r"(?:\d+[Ff]|[一二三四五六七八九十][楼层])[一-龥、]{0,20}(?=\s|$|。)", "", remaining)
    return bool(re.search(_CLOCK, remaining))


def _schedule(plan, raw, title):
    """逐项确认星期、全馆范围、开闭与最后入场，缺星期时只说明页面字段及缺项。"""
    name, = plan.names
    if _INVALID.search(_fold(raw)):
        return None
    if plan.field == "开闭" and plan.parent and plan.parent != name and _subject(title, plan.parent):
        # 仅在有明文节假日例外时转述上级网页的规则。不能替某个分馆认定日期。
        rules = [m for m in _WEEKLY.finditer(raw) if _fold(m[1]) == plan.when]
        if rules and len({m[0] for m in rules}) == 1:
            rest = _fold(raw.replace(rules[0][0], ""))
            context = _fold(raw[max(0, rules[0].start()-42):rules[0].start()]).replace(plan.parent, "")
            if (_CONTEXT.search(context) or _VENUE.search(context)
                    or re.search(rf"{plan.when}.{{0,12}}(?:闭|开放|休馆|开馆)|(?:临时|调整|试行).{{0,10}}{plan.when}", rest)):
                return None
            branch = name[len(plan.parent):]
            return Field(rules[0][0], "常规周休=" + plan.when,
                         f"{plan.parent}网页写着每{plan.when}闭馆，法定节假日除外。还没核实是否适用于{branch}。", True)
    if plan.field not in _EVENTS or not _subject(title, name):
        return None
    entries = list(_WHOLE.finditer(raw))
    columns = list(_COLUMNS.finditer(raw))
    intervals = list(_INTERVAL.finditer(raw))
    if len(entries) + len(columns) + len(intervals) != 1:
        return None
    row, = entries or columns or intervals
    context = _fold(raw[max(0, row.start()-64):row.start()]).replace(name, "")
    if plan.parent and plan.parent != name:
        branch = name[len(plan.parent):]
        # 独立的栏目题头可截断更早的导航。另一分馆、日期和例外仍要单独核对。
        earlier, anchor, rest = context.rpartition("关于" + branch)
        context = (rest if anchor and not rest.strip() and not _CONTEXT.search(earlier)
                   else context.replace(branch, ""))
    remainder = _fold(raw[:row.start()] + " " + raw[row.end():])
    if (_VENUE.search(context) or _CONTEXT.search(context)
            or re.search(rf"{plan.when}.{{0,20}}(?:不开放|休馆|仅开放|闭馆|调整|暂停|例外)", remainder)):
        return None
    if intervals:
        day, interval = row.groups()
        if (_SPECIAL.search(raw) or _other_ranges(raw, row) or _CONTEXT.search(remainder)
                or not _applies(plan.when, re.sub(r"\s", "", _fold(day)))):
            return None
        values = _values(re.sub(r"\s", "", _fold(interval)))
        if plan.field not in values:
            return None
        minute = values[plan.field]
        answer = f"{name}{plan.when}{_EVENTS[plan.field]}是{_clock(minute)}。"
    elif entries:
        day, start, end = row.groups()
        if (plan.field not in {"开门", "闭门"} or _SPECIAL.search(raw) or _other_ranges(raw, row)
                or not _applies(plan.when, re.sub(r"\s", "", _fold(day)))):
            return None
        begin, finish = _minutes(start), _minutes(end)
        if begin >= finish:
            return None
        minute = begin if plan.field == "开门" else finish
        verb = "开馆" if plan.field == "开门" else "闭馆"
        answer = f"{name}{plan.when}全馆{_clock(minute)}{verb}。"
    else:
        day, start, cutoff, event, end = row.groups()
        minute_map = {"开门": _minutes(start), "入场" if event == "停止入馆" else "售票": _minutes(cutoff),
                      "闭门": _minutes(end)}
        if (not _minutes(start) < _minutes(cutoff) <= _minutes(end) or plan.field not in minute_map
                or len(re.findall(_CLOCK, raw)) != 3
                or day and not _applies(plan.when, re.sub(r"\s", "", _fold(day)))):
            return None
        minute = minute_map[plan.field]
        answer = f"{name}{plan.when}{_EVENTS[plan.field]}是{_clock(minute)}。"
        if not day:
            if re.search(r"周[一二三四五六日末]|假日|临时|专场|暂停|不开放|调整", context):
                return None
            return Field(row[0], f"未明星期{plan.field}={minute}",
                         f"{name}网页列的{_EVENTS[plan.field]}是{_clock(minute)}。还没核实{plan.when}是否适用。", True)
        if _SPECIAL.search(raw):
            return None
    return Field(row[0], f"场馆0{plan.field}={plan.when}/{minute}", answer)


def read_field(question, raw, title, *, clipped=False):
    """索引和签收共用同一解析。只接受已完整取回的静态页面或逐字可核的已读字段。"""
    if (clipped or not isinstance(raw, str) or not 0 < len(raw) <= 20000 or not can_relay(title)
            or len(title) > 44):
        return None
    # 复读页以整行标题开头。字符块换行每处只替换成一个空格，不能把标题并进首句补主语。
    raw = raw.removeprefix(title + "\n").replace("\n", " ")
    result = None
    if plan := visit(question):
        if not plan.direction and re.fullmatch(_WEEK, plan.when):
            result = _schedule(plan, raw, title)
    elif (site := landmark(question)) and (title.strip() == site.name or site.peak(title)):
        if (value := site.measure(raw, title)) and site.name not in value[0]:
            result = Field(*value)
    if result and can_relay(result.text) and _spoken(result.answer, "正文"):
        return result
    return None


def _indexed(question, title, source_title):
    """实读标题和原始索引都须指向同一具名事实，原题不能从页面文字补写。"""
    if not can_relay(source_title) or not can_relay(title):
        return False
    indexed = _fold(source_title)
    if plan := visit(question):
        if plan.direction:
            return False
        name, = plan.names
        if name in indexed:
            return True
        if plan.parent and plan.parent != name:
            branch = name[len(plan.parent):]
            labels = re.split(r"\s*[-_—|·]+\s*", indexed)
            if plan.parent in labels and any(re.fullmatch(rf"{branch}(?:服务|{_TITLE_ROLE})?", word) for word in labels):
                return _subject(title, name)
        return bool(plan.parent and plan.parent in indexed and plan.field == "开闭"
                    and _subject(title, plan.parent)
                    and not re.search(r"分馆|馆区|[东西南北]馆", indexed.replace(plan.parent, "")))
    site = landmark(question)
    return bool(site and (site.name == source_title.strip() and site.name == title.strip()
                          or site.peak(title) and source_title.strip() == title.strip()))


def indexed_field(question, item):
    """只从本次已返回且无换址的读页抽取字段，交付后可据索引号、页题、原文与原问复算。"""
    page = item.get("page") or {}
    title = page.get("title")
    source_title = item.get("title")
    body = page.get("text", "")
    if (page.get("status") != "read" or not isinstance(body, str) or page.get("truncated")
            or len(body) >= 3500 or not _indexed(question, title, source_title)
            or page.get("url") != item.get("url")):
        return None
    try:
        url = public_url(page.get("url"))
    except SearchError:
        return None
    field = read_field(question, body.removeprefix(title + " "), title)
    if not field or field.text not in body:
        return None
    return dict(score=172 if field.partial else 225, host=urlsplit(url).hostname, title=title,
                excerpt=field.text, quality="正文", url=url, focused=True, verified_group=True, page_field=True,
                source_title=source_title, partial_field=field.partial, claim=field.claim,
                retrieved_at=page.get("retrieved_at", ""), date_metadata=page.get("date_metadata", {}))


def verified_field(question, item):
    """签收时不用检索排序分或缓存答案，逐字重算同一原文字段及未核实条件。"""
    try:
        if public_url(item.get("url")) != item["url"]:
            return None
    except SearchError:
        return None
    if (item.get("page_field") is not True or item.get("verified_group") is not True
            or item.get("quality") != "正文" or item.get("focused") is not True
            or not _indexed(question, item.get("title"), item.get("source_title"))):
        return None
    result = read_field(question, item["excerpt"], item["title"])
    if (result and result.text == item["excerpt"] and result.claim == item.get("claim")
            and result.partial is item.get("partial_field")):
        return result
    return None


def indexed_parent(question, title, page, sources):
    """复读时校验原始结果编号、原始网址和索引题头。实际正文的读取范围须另外检查。"""
    parents = page.get("inputs") or ()
    index = sources.get(parents[0], {}).get("provenance", {}) if len(parents) == 1 else {}
    if index.get("kind") != "web" or type(page.get("result_id")) is not int:
        return False
    try:
        url = public_url(page.get("url"))
    except SearchError:
        return False
    return any(row.get("id") == page["result_id"] and row.get("url") == url
               and _indexed(question, title, row.get("source_title") or row.get("title"))
               for row in index.get("results", ()))
