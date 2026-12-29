"""公开资料的适用时段。检索时间、网页发布时间、公报期号都不代替事项发生时间。"""

from dataclasses import dataclass
from datetime import date, datetime
import re
import unicodedata
from urllib.parse import urlsplit


_DIGITS = str.maketrans("〇零一二三四五六七八九", "00123456789")
_YEAR = r"(?:19|20)\d{2}"
_YEARS = re.compile(
    rf"(?<![a-zA-Z\d])({_YEAR})(?!\d)(?=\s*(?:年|的|[./-]\d{{1,2}}\b|(?:至|到|和|与|、|,|~|—|-)\s*{_YEAR}|"
    r"节假日|假期|放假|中国|全国|日历|年度|第[一二三四1-4]季度|$))")
_RANGE = re.compile(rf"(?<!\d)({_YEAR})\s*年?\s*(?:至|到|~|—|-)\s*({_YEAR})(?!\d)")
_PAIR = re.compile(rf"(?<![a-zA-Z\d])({_YEAR})\s*年?\s*(?:和|与|及|、|,|对比|比较|vs)\s*({_YEAR})(?!\d)", re.I)
_ISO = re.compile(rf"(?<!\d)({_YEAR})[./-](\d{{1,2}})(?:[./-](\d{{1,2}}))?(?!\d)")
_MONTH = re.compile(r"(?<!\d)(1[0-2]|0?[1-9])月\s*(?:(3[01]|[12]\d|0?[1-9])[日号])?")
_MONTHS = re.compile(r"(?<!\d)(1[0-2]|0?[1-9])月?\s*(?:至|到|~|—|-)\s*(1[0-2]|0?[1-9])月")
_DAYS = re.compile(r"(?<!\d)(1[0-2]|0?[1-9])月\s*(3[01]|[12]\d|0?[1-9])[日号]?(?:\([^()]{1,18}\))?"
                   r"\s*(?:至|到|~|—|-)\s*(?:\1月)?(3[01]|[12]\d|0?[1-9])[日号]")
_DAY = re.compile(r"(?<!\d)(3[01]|[12]\d|0?[1-9])日")
_QUARTER = re.compile(r"第?([1-4一二三四])季度|(?<=年)q([1-4])(?!\d)", re.I)
_DATED = re.compile(r"(?:(?P<m>\d{1,2})月|(?P<tail>至|到|[-—~]))(?P<d>\d{1,2})[日号]"
                    r"(?:\s*[（(]?(?:农历[^()（）\n]{0,10}[、,，])?(?:星期|周|礼拜)([一二三四五六日天]))?")
_PUBLICATION = re.compile(
    rf"(?:发布日期|发布时间|更新时间|更新日期|成文日期|发文日期|印发日期|刊登日期|来源日期)\s*[:：]?\s*{_YEAR}"
    rf"(?:[年./-]\d{{1,2}}(?:[月./-]\d{{1,2}}日?)?)?|{_YEAR}\s*年\s*第\s*\d+\s*(?:期|号|\.{{2,}})|"
    rf"(?:\[{_YEAR}\]|〔{_YEAR}〕|【{_YEAR}】)\s*\d*号?")
_YEAR_SHIFT = {"前年": -2, "去年": -1, "今年": 0, "本年度": 0, "明年": 1, "后年": 2}
_RELATIVE = re.compile("|".join(_YEAR_SHIFT) + r"|上个?月|这个?月|本月|下个?月")
_OFFICIAL = (".gov.cn", ".edu.cn", ".gov", ".edu", ".int", ".ac.cn")
_SCHEDULE = re.compile(r"放假|假期|节假日|补班|调休|日程|安排|时间表|赛程|日历|校历|班次|计划表")
_LOCAL = re.compile(r"(?:省|市|区)人民政府|学校|校历|寒假|暑假")
_HOLIDAYS = re.compile(
    rf"^(?:中国|我国|全国|大陆|国家)?{_YEAR}年?(?:的)?(?:中国|全国|国家|我国|国务院办公厅)?"
    r"(?:全年|部分|法定|国家法定|公共)?(?:假期|节假日|放假|假日)(?:全年|放假|调休|补班|日期|时间表?|安排|通知|一览表|有哪些)*(?:国务院办公厅)?$")


def _normalized(value):
    """统一中英文日期符号和中文数字，保留原始资料用于展示和核对。"""
    text = unicodedata.normalize("NFKC", value).replace("節", "节").replace("曆", "历")
    text = re.sub(rf"(?<![a-z0-9])(?:GB(?:/T)?|ISO|IEC|EN|DIN|JIS)\s*\d+(?:\.\d+)?\s*[-:]\s*{_YEAR}(?!\d)", "",
                  text, flags=re.I)
    text = re.sub(rf"(?<![a-z\d])({_YEAR})\s*q([1-4])(?!\d)", r"\1年第\2季度", text, flags=re.I)
    text = re.sub(r"(?<=\d)\s+(?=年|月|日|号)|(?<=年)\s+(?=q[1-4])", "", text, flags=re.I)
    text = re.sub(r"[一二][〇零一二三四五六七八九]{3}(?=\s*年)", lambda m: m[0].translate(_DIGITS), text)
    text = re.sub(r"(?<!\d)([一二三四五六七八九]?)(十?)([一二三四五六七八九]?)(?=[月日号])",
                  _month_day, text)
    return _ISO.sub(lambda m: f"{m[1]}年{m[2]}月" + (m[3] + "日" if m[3] else ""), text)


def _month_day(match):
    """月份或日号中的十按十位解析，不把每月、每日等无数值用法变成具体日期。"""
    first, tens, last = (part.translate(_DIGITS) for part in match.groups())
    return str(int(first or 1) * 10 + int(last or 0)) if tens else first + last


def absolute_query(query, created_at=None):
    """将明确的相对年份或月份绑定到签发当地时间，任务跨年恢复时仍按原问题查找。"""
    if not _RELATIVE.search(query):
        return query
    when = datetime.fromtimestamp(created_at) if created_at is not None else datetime.now()

    def resolve(match):
        """分别处理多段时间表达，避免把去年和今年合并到同一个年份。"""
        word = match[0]
        if word in _YEAR_SHIFT:
            return f"{when.year + _YEAR_SHIFT[word]}年"
        offset = {"上": -1, "下": 1}.get(word[0], 0)
        year, month = divmod(when.year * 12 + when.month - 1 + offset, 12)
        return f"{year}年{month + 1}月"

    return _RELATIVE.sub(resolve, query)


def bound_query(query, original, created_at):
    """模型二次改词遗漏签发的年份时补回；比较任务可分别检索任一目标年份。"""
    original = absolute_query(original, created_at)
    current = absolute_query(query, created_at)
    target, actual = period(original), period(current)
    if not target or target.matches(actual):
        return current
    # 若整条变成另一个年份，退回已经批准公开的完整原题，不拼接其他日期或私人任务描述。
    if (actual.years and target.years and not actual.years <= target.years
            or target.months and not actual.months <= target.months
            or target.days and not actual.days <= target.days or len(target.years) > 2):
        return original
    prefix = "" if actual.years else "和".join(f"{year}年" for year in sorted(target.years))
    if target.months and (not actual.months or target.days and not actual.days):
        detail = re.search(r"(?:\d{1,2}月(?:\s*\d{1,2}[日号])?|第?[1-4一二三四]季度)", _normalized(original))
        if not detail or len(target.months) > 1 and "季度" not in detail[0]:
            return original
        prefix += detail[0]
    return prefix + current


def subject_title(title):
    """去掉双下划线后附加的公报刊期，保留事项标题本身的所有年份。"""
    main = re.split(rf"__+\s*{_YEAR}\s*年\s*第", title, maxsplit=1)[0]
    return _PUBLICATION.sub("", main).strip(" _|｜")


def period_subject(text):
    """年份、月日、比较词不能拿来替代问题对象，尤其是同月不同场馆的价格或日程。"""
    text = _normalized(text)
    text = _RANGE.sub(" ", _PAIR.sub(" ", text))
    text = re.sub(rf"(?<![a-zA-Z\d]){_YEAR}年(?:度|款)?", " ", text)
    text = _YEARS.sub(" ", text)
    for pattern in (_QUARTER, _DAYS, _MONTHS, _MONTH):
        text = pattern.sub(" ", text)
    return re.sub(r"(?:比较|对比|相较|时间表|日程|赛程|计划表|安排)", "", text).strip(" 的与和及、,至到")


@dataclass(frozen=True)
class Period:
    """结构化时段，支持同一问题要求比较多个年份、月份或具体日期。"""

    years: frozenset
    months: frozenset
    days: frozenset
    ranges: tuple = ()

    def __bool__(self):
        """无可核对年月时沿用普通检索，不额外调整排序和证据范围。"""
        return bool(self.years or self.months)

    def matches(self, observed):
        """每次只接纳能归属到目标时段的条目，跨年比较允许一页只提供其中一年。"""
        if self.years and (not observed.years or not observed.years <= self.years):
            return False
        if self.months and (not observed.months or not observed.months <= self.months):
            return False
        if not self.days or observed.days and observed.days <= self.days:
            return True
        return any(any((month, day) in self.days for day in range(first, last + 1))
                   for month, first, last in observed.ranges)

    def rows(self, raw, title, *, clipped=False):
        """逐句跟踪所属年份，先看完整上下文再筛选，防止把下一年小节的无年日期归给上一年。"""
        header = active = period(subject_title(title))
        parts = re.split(r"(?<=[。！？!?])|[\r\n]+", raw)
        if clipped and parts and not parts[-1].endswith(("。", "！", "!")):
            parts.pop()
        for chunk in parts:
            if not (part := chunk.strip()):
                continue
            clean = _PUBLICATION.sub("", _normalized(part))
            if not clean.strip(" .。:：|｜"):
                continue
            direct = _period(clean)
            if direct.years and not direct.months and direct.years == header.years and header.months:
                active = header
            elif direct.years:
                active = direct
            elif direct.months:
                active = Period(active.years, direct.months, direct.days, direct.ranges)
            elif self.days and len(active.months) == 1 and (days := _DAY.findall(clean)):
                month = next(iter(active.months))
                active = Period(active.years, active.months, frozenset((month, int(day)) for day in days))
            if not self.matches(active):
                continue
            if len(active.years) > 1 and not direct.years:
                continue
            if len(active.years) == 1 and not _valid_dates(clean, next(iter(active.years))):
                continue
            yield part


def _valid_dates(text, year):
    """同一条目中出现明确日期和星期时校验实际公历，月内范围的末日可以省略月份。"""
    month = None
    for match in _DATED.finditer(text):
        if match["m"]:
            month = int(match["m"])
        if not month or "农历" in text[max(0, match.start() - 3):match.start()]:
            continue
        try:
            day = date(year, month, int(match["d"]))
        except ValueError:
            return False
        if match[4] and "一二三四五六日"[day.weekday()] != match[4].replace("天", "日"):
            return False
    return True


def _period(text):
    """解析明确的年月日与季度，限制连续年份的展开，不把产品代号或金额当成年份。"""
    years = set(map(int, _YEARS.findall(text)))
    for first, second in _PAIR.findall(text):
        years.update((int(first), int(second)))
    for start, end in _RANGE.findall(text):
        if 0 < int(end) - int(start) <= 20:
            years.update(range(int(start), int(end) + 1))
    months, days = set(), set()
    for m, d in _MONTH.findall(text):
        months.add(int(m))
        if d:
            days.add((int(m), int(d)))
    for first, last in _MONTHS.findall(text):
        months.update(range(int(first), int(last) + 1))
    spans = tuple(tuple(map(int, values)) for values in _DAYS.findall(text))
    for month, first, last in spans:
        days.update((month, day) for day in range(first, last + 1))
    for q, tag in _QUARTER.findall(text):
        end = 3 * int((q or tag).translate(_DIGITS))
        months.update(range(end - 2, end + 1))
    return Period(frozenset(years), frozenset(months), frozenset(days), spans)


def period(text):
    """忽略发布时间、公报期号和文号，返回正文或检索词的适用期。"""
    return _period(_PUBLICATION.sub("", _normalized(text)))


def annual_schedule(query):
    """仅对没有境外、地方、机构等其他限定的全国性假日查询补充发布机关关键词。"""
    text = re.sub(r"\s+", "", _normalized(query))
    return bool(_HOLIDAYS.fullmatch(text))


def national_result(title):
    """地方或机构的专用日历不能直接代替全国日程。"""
    return bool(re.search(r"假期|放假|调休|节假日|假日", title) and not _LOCAL.search(title))


def schedule(query):
    """区分日程清单和单项数值，使日程类正文能保留连续条目及补充日期。"""
    return bool(_SCHEDULE.search(query))


def prioritize(query, items):
    """在固定网页读取配额内先排同年同主题的原始来源，保留可用于核实的其他候选。"""
    requested = period(query)
    if not requested:
        return items
    national = annual_schedule(query)
    words = re.sub(r"[\d\s年月日的及和与]+|安排|发布|关于|通知|官方|国务院办公厅", " ", query)
    terms = {word[i:i + 2] for word in words.split() for i in range(len(word) - 1)}

    def score(item):
        """年份与主题优先于机构域名，不让仅在公报期号中命中年份的网页靠前。"""
        title = subject_title(item["title"])
        snippet = item.get("snippet", "")
        host = urlsplit(item["url"]).hostname or ""
        topics = period(title)
        preview = period(snippet)
        explicit = topics.years or preview.years
        if requested.years and explicit and requested.years.isdisjoint(explicit):
            return -1
        haystack = title + " " + snippet
        relevant = sum(word in haystack for word in terms)
        if national:
            relevant = int(bool(re.search(r"假期|放假|调休|节假日|假日", haystack)))
        authority = 5 if host in ("www.gov.cn", "gov.cn") else 3 if host.endswith(_OFFICIAL) else 0
        if national and not national_result(title):
            return 0
        return (10 * int(relevant > 0) + min(3, relevant) + 8 * int(requested.matches(topics))
                + 3 * int(requested.matches(preview)) + authority)

    return sorted(items, key=score, reverse=True)
