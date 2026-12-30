"""核对同页相邻的事件、时段和适用条件，保留完整原文供独立复算。"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
import re

from .phone_landmarks import landmark
from .phone_research import _fold, _sentences, _spoken, can_relay, safe_query
from .phone_public_science import principle_excerpt, science_question
from .phone_sports import team_evidence, team_subject


@dataclass(frozen=True)
class Proof:
    """整句原文与本机算式分离，claim 只做来源间对照。"""

    quotes: tuple[str, ...] = ()
    claim: str = ""
    derived: str = ""
    narration: str = ""

    @property
    def text(self):
        """仅在原网页上存在完全相邻的原句时才可用作整体摘录。"""
        return "".join(self.quotes)


EMPTY = Proof()


def _proof(quotes, claim, derived="", *, narration=""):
    """整句原文、组合原文与独立算式均须可公开读回，禁止截短或改写。"""
    rows = tuple(quotes)
    combined = "".join(rows)
    if not rows or not all(row.endswith(("。", "！", "!")) and list(_sentences(row)) == [row] for row in rows):
        return EMPTY
    if not can_relay(combined) or not _spoken(narration or derived + combined, "正文"):
        return EMPTY
    return Proof(rows, claim, derived, narration)


def _text(raw):
    """比较副本适配转写格式，原文单独留存。"""
    return re.sub(r"\s+", "", _fold(raw)).strip("。!?，,")


_METRES = r"(\d{1,5}(?:\.\d{1,3})?)米"
_SECTION = rf"([一-龥]{{1,7}}[座杆架身顶冠体部像])高(?:为|度为?)?{_METRES}"
_TOTAL = rf"(?:整体)?(?:建筑)?总高(?:度)?(?:为|达)?{_METRES}"


def _total_height(query, rows):
    """只回答明确所问的整体高度。原句须逐一标明总量、两个部件及米制单位，并能精确复算。"""
    request = re.fullmatch(r"([一-龥]{2,20}?)(?:有多高|多高|总高(?:度)?(?:是|有)?多少米)", query)
    if not request:
        return None
    subject = request[1]
    options, totals = {}, set()
    for raw, text in rows:
        if subject not in text or "总高" not in text:
            continue
        totals.update(Decimal(n) for n in re.findall(_TOTAL, text))
        if len(re.findall(_METRES, text)) < 3:
            continue
        if re.search(r"不|曾|仅|预计|设计|规划|拟建|约|可能|超过|并非|原高|未|最多|最低|左右|据说|估计|错误|有误|谣言|"
                     r"虚假|传闻|传言|误传|假设|存疑|失实|谣传|更正|反例|典型错误|夸大",
                     text.replace("不仅是", "")):
            return EMPTY
        # 只容许原句末尾的非数值描述，不能从否定、对比或带其他数值的句子中截取高度。
        clean = re.sub(r",(?:不仅是|以)[一-龥、,]{1,46}$", "", text)
        clean = re.sub(r",(?:建成时)?(?:为|是|成为|属于)[一-龥、]{2,40}(?:建筑|高楼|塔|景点|地标)$", "", clean)
        prefix = re.match(rf"^(?:实际上,)?(?:“{subject}”|{subject})", clean)
        if not prefix or text.count(subject) != 1 or re.search(r"[,，、:：]。$", raw):
            return EMPTY
        clean = clean[prefix.end():]
        if pair := re.fullmatch(rf"{_SECTION},{_SECTION},{_TOTAL}", clean):
            a, x, b, y, total = pair.groups()
        elif pair := re.fullmatch(rf"{_TOTAL},其中{_SECTION},{_SECTION}", clean):
            total, a, x, b, y = pair.groups()
        else:
            return EMPTY
        if a in b or b in a or min(Decimal(x), Decimal(y)) <= 0 or Decimal(x) + Decimal(y) != Decimal(total):
            return EMPTY
        options[Decimal(total)] = raw, total
    if not options:
        return None
    if len(options) != 1 or totals != set(options):
        return EMPTY
    raw, total = next(iter(options.values()))
    return _proof((raw,), f"距离={float(total):.12g}", narration=f"{subject}总高度{total}米。")


_EVENT_WORDS = {
    "立项": r"(?:批准|获批|正式)?立项", "奠基": r"(?:正式)?奠基", "开工": r"(?:正式)?(?:开工|动工|开建)",
    "建成": r"(?:正式)?(?:建成|竣工|完工|落成)", "开放": r"正式(?:对外)?(?:开放|开馆|开园)",
    "全线建成": r"(?:正式全线|全线(?:正式)?)(?:建成|竣工|完工)",
    "开业": r"(?:正式)?开业", "启用": r"(?:正式)?启用", "始建": r"始建",
    "成立": r"(?:正式)?(?:成立|创立)", "开幕": r"开幕|开场|开始", "闭幕": r"闭幕|结束",
}
_EVENT = "(?:" + "|".join(_EVENT_WORDS.values()) + ")"
_WHEN = r"哪(?:一|1)?年|何年|什么时间|什么时候|何时|哪(?:一|1)?天|几月几[日号]"
_NAME = r"[a-z0-9\u4e00-\u9fff]{2,27}?"
_ANNUAL = r"(?:\d{4}年)?"
_MONTH_DAY = r"\d{1,2}月(?:\d{1,2}[日号])?"
_DATE = rf"{_ANNUAL}(?:{_MONTH_DAY})?"
_APPOSITION = r"(?:“[一-龥]{2,16}”——)?"


def _event_target(query):
    """分离提问年份、主语和具体里程碑，年度活动另核月份和日期。"""
    match = re.fullmatch(
        rf"({_ANNUAL})({_NAME})({_ANNUAL})(?:的|是|在|是在)?"
        rf"(?:({_WHEN})(?:才)?({_EVENT})|({_EVENT})(?:时间)?(?:是|于|在|的是)?({_WHEN}|年份|时间|日期))(?:的|呢|啊)?", query)
    if not match or match[1] and match[3]:
        return None
    event = match[5] or match[6]
    tag = next(key for key, pattern in _EVENT_WORDS.items() if re.fullmatch(pattern, event))
    if tag in {"开幕", "闭幕"} and (not (match[1] or match[3]) or re.search("放假|假期|调休|安排|上班|补班", match[2])):
        return None
    ask = match[4] or match[7]
    subject = match[2]
    if tag == "建成" and subject.endswith("全线") and len(subject) >= 4:
        subject, tag = subject[:-2], "全线建成"
    return subject, tag, match[1] or match[3], bool(re.search(r"天|月|日期", ask)), "年" in ask


def _completion(subject, event, text):
    """一座建筑的起讫事件成对出现时，校验先后与两个公历日期，只取明确完工的后一个。"""
    if span := re.fullmatch(
            rf"{subject}(?:的)?(?:建设始于|开工于|始建于)(\d{{4}})年(代(?:初|中|末)?)?,"
            rf"(?:最终|后)?(?:于|在)?(\d{{4}})年({event})", text):
        start = int(span[1])
        if not start or span[2] and start % 10:
            return ""
        start += {"代中": 3, "代末": 7}.get(span[2], 0)
        return f"{subject}于{span[3]}年{span[4]}" if start <= int(span[3]) else ""
    day = r"(\d{4})年(\d{1,2})月(\d{1,2})日"
    if span := re.fullmatch(rf"{subject}(?:于|自)?{day}(?:动工|开工|开建),?(?:于|至|到){day}({event})", text):
        try:
            begin = date(*map(int, span.groups()[:3]))
            end = date(*map(int, span.groups()[3:6]))
        except ValueError:
            return ""
        if begin < end:
            return f"{subject}于{end.year}年{span[7]}"
    return ""


def _history(target, rows):
    """同句内的年份、主语、事件须一一对应；拒绝预计、否定、网页更新和无效日期。"""
    subject, tag, year, calendar, annual = target
    event = "(?:" + _EVENT_WORDS[tag] + ")"
    if tag in {"建成", "全线建成"}:
        event += "(?:并?(?:通车|投入使用|投用|通航))?"
    options = {}
    for raw, text in rows:
        if tag == "全线建成":
            # “全线于某年建成”和“于某年全线建成”只在事件核验时同义，签收仍取完整原句。
            text = re.sub(rf"^{subject}全线((?:于|在)?\d{{4}}年(?:{_MONTH_DAY})?)(?=(?:正式)?(?:建成|竣工|完工))",
                          rf"{subject}\g<1>全线", text)
        if subject not in text or not re.search(event, text):
            continue
        # 静态页把文章标题、日期行与首段按空格压平时，只拆重复且逐字印证同一日期的题头。
        if front := re.search(
            rf"(\d{{4}}年{_MONTH_DAY})\s*{subject}({event})\s+(\1[，,]?{_APPOSITION}{subject}\2。)$", raw
        ):
            prior = _text(raw[:front.start()])
            if re.search(r"并非|错误|谣|不实|传言|否认|预计|计划|延迟|未|假设|假如|作废", prior):
                return EMPTY
            raw = front[3]
            text = _text(raw)
        if re.search(r"“[^”]*(?:不|未|拟|计划|暂|预计|疑|谣|取消|假设|误传)[^”]*”", text):
            return EMPTY
        if (f"{subject}的{tag}" in text and
                not re.search(r"\d{3,4}|\d+[年月日号]|并非|未|不实|辟谣|传言|计划|预计|假设|暂|有误|可能", text)):
            continue
        # 只有前一分句已经完整点明建筑、年份和建成事件时，才可不播后续定性描述。
        # 来源仍保留整个句子，第二个年份、否定或其他阶段都不能靠去掉后半句绕过。
        head, comma, tail = text.partition(",")
        described = (tag == "建成" and annual and comma and "建成" in head
                     and re.match(r"(?:是|成为|标志着|连接|位于|为)", tail)
                     and not re.search(r"\d{2}|[年月日]|[?？]|不|未|无|有误|取消|辟谣|错误|实际|"
                                       r"假设|预计|计划|延迟|更正|或许|失实|传闻|谣言|疑问|虚假|谎言|"
                                       r"传说|存疑|错别字|误传|谣传|改为|" + _EVENT, tail))
        if described:
            text = head
        completion = _completion(subject, event, text) if tag == "建成" and annual else ""
        text = completion or text
        matched = re.fullmatch(
            rf"(?:(\d{{4}}年(?:{_MONTH_DAY})?),?{_APPOSITION})?{subject}(?:于|在|的)?"
            rf"(?:({_DATE}){event}|{event}(?:时间)?(?:是|为|于|在)?({_DATE}))", text)
        if not matched:
            return EMPTY
        stamp = (matched[1] or "") + (matched[2] or matched[3] or "")
        if stamp.count("年") > 1 or stamp.count("月") > 1:
            return EMPTY
        parts = re.fullmatch(r"(\d{4})年(?:(\d{1,2})月(?:(\d{1,2})[日号])?)?", stamp)
        if not parts or year and not stamp.startswith(year) or calendar and not parts[3]:
            continue
        try:
            day = date(int(parts[1]), int(parts[2] or 1), int(parts[3] or 1))
        except ValueError:
            return EMPTY
        key = day.isoformat() if calendar else str(day.year)
        # 只对完整的建筑里程碑按年答复。通车单独出现不证明建成，称号也不随回执播出。
        spoken = (f"{subject}于{day.year}年建成。"
                  if tag == "建成" and annual and "建成" in text and ("——" in raw or described or completion) else "")
        options[key] = raw, spoken
    if len(options) != 1:
        return EMPTY
    key, (quote, spoken) = next(iter(options.items()))
    return _proof((quote,), f"{tag}={key}", narration=spoken)


_DAY = r"周[一二三四五六日末]|工作日|每日|每天"
_HOLIDAY = r"(?:法定)?(?:节假日|假日)"
_REGULAR = r"每月第[1-5一二三四五]个?|其余|其他|剩余"
_STATE = {
    "闭": r"闭馆|闭园|闭店|关门|休馆|休园|休息|不开放|暂停开放|停止营业",
    "开": r"(?:照常|正常|仍然)?(?:开馆|开园|开门|开放|营业)",
}
_STATUS = "|".join(_STATE.values())


def _weekly(query, rows):
    """仅同对象、同星期、连续且互补的规则可以组成一份证据。"""
    match = re.fullmatch(
        rf"({_NAME})(?:在|逢)?({_HOLIDAY})?(?:的)?(?:每|逢)?({_DAY})(?:都|还|是否|照常)?"
        rf"(?:开不开(?:门|馆|园)?|开不开放|{_STATUS})(?:吗|么|嘛|呢)?", query)
    if not match:
        return None
    name, holiday, day = match.groups()
    if re.search(r"本月|本周|下周|上周|[年月日号]$", name):
        return None
    if not holiday and not any(re.search(_HOLIDAY + "|" + _REGULAR, t) for _, t in rows):
        return None
    context = rf"(?:逢|遇)?{_HOLIDAY}|{_REGULAR}|每|逢|固定"
    found = {}
    previous = -2
    for i, (raw, text) in enumerate(rows):
        implicit = day not in text and re.fullmatch(rf"(?:{name})?(?:逢|遇)?{_HOLIDAY}(?:全天)?(?:{_STATUS})", text)
        if not implicit and (day not in text or not re.search(_STATUS, text)):
            if found and (re.search(_HOLIDAY, text) or re.search(r"除外|其余|正常开放|调整|特例|例外|另行通知", text)):
                return EMPTY
            continue
        expected_day = "" if implicit else day
        rule = re.fullmatch(rf"({name})?({context})?(?:的)?{expected_day}(?:全天)?({_STATUS})", text)
        if not rule:
            if name in text and found:
                return EMPTY
            continue
        if not rule[1] and i != previous + 1 or found and i != previous + 1:
            return EMPTY
        qualifier = rule[2] or ""
        key = ("假日" if re.search(_HOLIDAY, qualifier) else "指定" if qualifier.startswith("每月")
               else "其余" if re.search(_REGULAR, qualifier) else "平日")
        if key in found:
            return EMPTY
        found[key] = raw, "闭" if re.fullmatch(_STATE["闭"], rule[3]) else "开", qualifier
        previous = i
    if holiday:
        if "假日" not in found or holiday.lstrip("法定") not in found["假日"][2]:
            return EMPTY
        if name in _text(found["假日"][0]):
            found = {"假日": found["假日"]}
    elif set(found) not in ({"假日", "平日"}, {"指定", "其余"}):
        return None if not found or set(found) == {"平日"} else EMPTY
    return _proof([value[0] for value in found.values()],
                  "开闭=" + "/".join(found[key][2] + found[key][1] for key in sorted(found)))


_CLOCK = r"(?:凌晨|清晨|早上|上午|中午|下午|傍晚|晚上)?\d{1,2}(?::\d{2}|[时点](?:半|[0-9一二两三四五六七八九十〇零]{1,3}分)?)"
_ACTIONS = {
    "入场": r"(?:停止|截止)(?:入[馆园场内]|进[馆园场])|(?:入[馆园场内]|进[馆园场])截止|最晚入[场馆园]",
    "售票": r"停止售票|售票截止|停售门票|停止卖票|截止售票",
    "开售": r"开始售票|开始卖票|开始发售门票",
    "开门": r"开门|开放|开馆|开园|开始营业",
    "闭门": r"闭馆|闭园|关门|闭店|打烊|结束营业",
}
_ACTION = "(?:" + "|".join(_ACTIONS.values()) + ")"
_DEADLINE = "(?:" + _ACTIONS["入场"] + "|" + _ACTIONS["售票"] + ")"
_COMPARE = r"开放时长|开放时间|营业时间|营业时长|开门时间|开门|开馆|开园|关门|闭馆|闭园|打烊"


def _minutes(clock):
    """没有上下午标记的十二小时制口语不能直接用于运算。"""
    match = re.fullmatch(
        r"(凌晨|清晨|早上|上午|中午|下午|傍晚|晚上)?(\d{1,2})(?::(\d{2})|[点时](半|[0-9一二两三四五六七八九十〇零]{1,3}分)?)", clock)
    part, hours, colon, minute = match.groups()
    hour = int(hours)
    step = _fold((minute or "0分").replace("分", "分钟"))[:-2]
    if minute != "半" and not step.isdecimal():
        return None
    mins = 30 if minute == "半" else int(colon or step)
    if mins > 59 or hour > 23 or not part and not colon and 1 <= hour <= 12:
        return None
    if part and (hour == 0 or hour > 12):
        return None
    if part == "凌晨" and hour > 5 or part == "傍晚" and hour < 4 or part == "晚上" and hour < 5:
        return None
    if part in ("下午", "傍晚", "晚上"):
        if hour == 12:
            return None
        hour += 12
    elif part == "中午":
        if hour != 12:
            return None
    elif part and hour == 12:
        return None
    return hour * 60 + mins


def _times(schedule):
    """同一句中的起止时刻、票务截止和入场截止分别成列；暂不猜跨夜、午休或特殊场次。"""
    values = {}
    for clause in re.split(r"[,、]", schedule):
        row = re.fullmatch(rf"(?:({_CLOCK})({_ACTION})|({_ACTION})(?:时间)?(?:为|是|:)?({_CLOCK}))", clause)
        if not row:
            return {}
        event = row[2] or row[3]
        key = next(k for k, pattern in _ACTIONS.items() if re.fullmatch(pattern, event))
        minute = _minutes(row[1] or row[4])
        if minute is None or key in values:
            return {}
        values[key] = minute
    order = [values[k] for k in ("开门", "入场", "闭门") if k in values]
    if order != sorted(order) or values.get("开门", -1) >= values.get("闭门", 1440):
        return {}
    return values


def _schedule(name, day, rows):
    """对象和星期必须均由原句明确给出。特殊活动、例外、部分分馆均不能替代普通时段。"""
    found, evidence = {}, []
    if day is None and len({d for _, t in rows for d in re.findall(_DAY, t)}) != 1:
        return "", {}, ()
    for raw, text in rows:
        if re.search(r"休息|午休|调整|除外|节假日|延长|暂停|休馆|不开放|临时|特例|例外|专场|分时段|另行|假日期间|闭馆日|提前|推迟|延迟|顺延", text):
            return "", {}, ()
        if name not in text or not re.search(_ACTION, text):
            continue
        date_field = rf"(?:在|每|逢)?({_DAY})" if day != "" else r"(每日|每天)?"
        match = re.fullmatch(rf"{name}{date_field},?(.+)", text)
        if match and day and match[1] != day:
            continue
        if not match:
            return "", {}, ()
        if day is None:
            day = match[1]
        times = _times(match[2])
        if not times or found.keys() & times.keys():
            return "", {}, ()
        found.update(times)
        evidence.append(raw)
    if found.get("开门", -1) >= found.get("闭门", 1440):
        return "", {}, ()
    if not found.get("开门", -1) <= found.get("入场", found.get("闭门", 1440)) <= found.get("闭门", 1440):
        return "", {}, ()
    return day, found, tuple(evidence)


def _cutoff(query, rows):
    """入场和购票分别绑定各自的截止时刻，未过截止不保证届时有票或准许进入。"""
    match = re.fullmatch(
        rf"({_NAME})({_DAY})?(?:(?:几时|几点|什么时候|何时)({_DEADLINE})|({_DEADLINE})(?:时间)?(?:是)?(?:几点)?|"
        rf"(?:最(?:晚|迟)(?:几点|到几点|什么时间)(?:还)?(?:能|可以)?|"
        rf"({_CLOCK})(?:到|赶到)?(?:还)?(?:来得及|可以|能|赶得上))"
        r"(进(?:去|来|馆|园|场|门)|入(?:场|馆|园|内)|买票|购票))(?:吗|么|呢|嘛)?", query)
    if not match:
        return None
    name, day, before, after, arrival, target = match.groups()
    event = "售票" if target in ("买票", "购票") or re.fullmatch(_ACTIONS["售票"], before or after or "") else "入场"
    # 无明确星期的入馆问题仍由季节和年度开放表处理。
    if not day and event == "入场":
        return None
    if any(re.search(_ACTION, t) and name not in t for _, t in rows):
        return EMPTY
    _, hours, quotes = _schedule(name, day or "", rows)
    if event not in hours:
        return EMPTY
    cutoff = hours[event]
    derived = ""
    if arrival and (at := _minutes(arrival)) is not None and at > cutoff:
        derived = f"按{day + '的' if day else ''}停止{event}时间，已晚了{_delta(at - cutoff)}。"
    relevant = [q for q in quotes if re.search(_ACTIONS[event], _text(q))]
    return _proof(relevant, f"{event}={day or ''}/{cutoff}", derived)


def _delta(minutes):
    """保留分钟精度供比较语音使用。"""
    h, m = divmod(abs(minutes), 60)
    return (f"{h}小时" if h else "") + (f"{m}分钟" if m else "")


def _comparison(query, rows, title):
    """仅推导两个完整同日时段间的差，缺日期、错日、跨夜或同机构多时段均放弃。"""
    from .phone_venues import visit
    plan = visit(query)
    if plan and plan.direction and (not plan.when or re.fullmatch(_DAY, plan.when)):
        # “谁周末”与“周末谁”对齐；来源中的星期仍由下方两处原句独立核验。
        action = {"开门": "开门", "闭门": "关门", "时长": "开放时长"}[plan.field]
        query = "和".join(plan.names) + plan.when + "谁" + action + plan.direction
    matched = re.fullmatch(
        rf"({_NAME})(?:和|跟|与|、)({_NAME})({_DAY})?(?:谁|哪[个家座边])({_COMPARE})(?:更|比较|要)?([早晚长短])(?:些|一点|呢)?", query)
    if not matched:
        return None
    left, right, day, action, op = matched.groups()
    if left in right or right in left or re.search(_DAY, left + right):
        return EMPTY
    duration = action in ("开放时长", "开放时间", "营业时间", "营业时长")
    if duration != (op in "长短"):
        return EMPTY
    focus = "开门" if action.startswith("开") else "闭门"
    if day and re.search(_DAY, title) and day not in title:
        return EMPTY
    if any(re.search(_ACTION, t) and left not in t and right not in t for _, t in rows):
        return EMPTY
    infos, values, quotes = [], [], []
    for name in (left, right):
        actual, hours, evidence = _schedule(name, day, rows)
        if not hours.keys() >= {"开门", "闭门"}:
            return EMPTY
        infos.append((actual, hours["开门"], hours["闭门"]))
        values.append(hours["闭门"] - hours["开门"] if duration else hours[focus])
        quotes.extend(evidence)
    if infos[0][0] != infos[1][0] or not day and set(re.findall(_DAY, title)) != {infos[0][0]}:
        return EMPTY
    difference = values[0] - values[1]
    winner = left if (difference > 0) == (op in "晚长") else right
    verb = "开放时间" if duration else ("开门" if focus == "开门" else "关门")
    label = f"{winner}{verb}{op}{_delta(difference)}" if difference else f"两处{verb}相同"
    original = [raw for raw, _ in rows if raw in quotes]
    key = "/".join(f"{d},{start},{end}" for d, start, end in infos)
    return _proof(original, "比较=" + key, f"{infos[0][0]}，{label}。")



_AUDIENCE = {
    "个人": r"散客|个人(?:参观|游客)?|散客参观", "团体": r"团体(?:参观)?|团队(?:参观)?",
    "常设": r"常设展(?:览)?|基本陈列", "临时": r"临时展(?:览)?|临展|特展|特别展览",
    "成人": r"成人|成年人", "儿童": r"儿童",
}
_GROUP = "(?:" + "|".join(_AUDIENCE.values()) + ")"
_BOOKING = r"(?:无须|无需|不用|免|不需要|需|需要|须|必须)(?:提前)?预约"
_CHARGE = r"免费|免票|(?:每人|门票)?[1-9]\d{0,3}元"


def _audience(value):
    """只折叠明确的对象同义称谓，保留常设展与临展等互斥范围。"""
    return next((key for key, group in _AUDIENCE.items() if re.fullmatch(group, value)), "")


def _admission(query, rows):
    """普通预约或收费问题不由单个优惠范围代答，明示群体时仅采信明确对应的完整原句。"""
    ask = re.fullmatch(rf"({_NAME})({_GROUP})?(?:是否)?(需要预约|要预约|需不需要预约|要不要预约|免费|免票)(?:吗|呢)?", query)
    if not ask:
        return None
    name, group, action = ask.groups()
    topic = _BOOKING if "预约" in action else _CHARGE
    wanted = _audience(group or "")
    matches = {}
    for raw, text in rows:
        if re.search(r"仅限|限于|限时|仅在|时段|除外|调整|另行|临时变更|周[一二三四五六日末]|假日|\d+[天日月岁]|身高|需凭|凭证", text):
            return EMPTY
        if name not in text or not re.search(topic, text):
            continue
        for i, clause in enumerate(text.split(",")):
            prefix = f"(?:{name})?" if i else name
            match = re.fullmatch(rf"{prefix}({_GROUP})({topic})", clause)
            if not match:
                return EMPTY if matches or re.search(_GROUP, text) else None
            key = _audience(match[1])
            if key in matches:
                return EMPTY
            matches[key] = raw, match[2]
    if wanted:
        if wanted not in matches:
            return EMPTY
        matches = {wanted: matches[wanted]}
    elif set(matches) not in ({"个人", "团体"}, {"常设", "临时"}, {"成人", "儿童"}):
        return EMPTY if matches else None
    evidence = tuple(dict.fromkeys(v[0] for v in matches.values()))
    return _proof(evidence, "参观=" + "/".join(k + matches[k][1] for k in sorted(matches)))


def science_proof(query, item):
    """受限栏目只允许原样引用已独立核过的机制句。截断页本身继续保持截断状态。"""
    line = principle_excerpt(query, item)
    return _proof((line,), "") if line else EMPTY


def resolve(query, body, title="", *, clipped=False):
    """显式区分未支持的普通问题与已支持却缺有效证据的问题。仅接纳同页完整公开正文。"""
    if not isinstance(query, str) or not re.search(
            r"年|日|天|月|时|预约|免费|票|周|星期|礼拜|谁|哪|何|週|時|預約|高|长|海拔|队|方|工作原理|平均距离|标准", query):
        return None
    if not safe_query(query) or not isinstance(body, str) or title and not can_relay(title):
        return EMPTY
    q = re.sub(r"^(?:请问|帮我查一下|查一下|想知道)", "", _text(query).replace(",", ""))
    heading = _text(title or "")
    rows = [(row.strip(), _text(row)) for row in re.split(r"(?<=[。！？!?])|[\r\n]+", body[:3500]) if row.strip()]
    event = _event_target(q)
    height = re.search(r"多高$|总高度?(?:是|有)?多少米$", q)
    if (event or height) and re.search(r"辟谣|误传|错误|有误|并非|不实|谣言|传闻|假设|假如|预计|计划|拟建", heading):
        return EMPTY
    if game := team_subject(query):
        fact = team_evidence(game, heading, rows)
        outcome = _proof((fact[0],), fact[1]) if fact else EMPTY
    elif science := science_question(query):
        fact = science.fact(heading, rows)
        outcome = _proof((fact[0],), fact[1], narration=science.narration(query, *fact)) if fact else EMPTY
    elif event:
        outcome = _history(event, rows)
    elif height:
        outcome = _total_height(q, rows)
    else:
        outcome = _cutoff(q, rows)
        if outcome is None:
            outcome = _comparison(q, rows, heading)
        if outcome is None:
            outcome = _weekly(q, rows)
        if outcome is None:
            outcome = _admission(q, rows)
        if outcome and outcome.quotes:
            asked, stated = set(re.findall(_DAY, q)), set(re.findall(_DAY, heading))
            if (re.search(r"临时|假期|季节|专场|试行|\d{1,4}[年月日号]", heading)
                    or asked and stated and asked.isdisjoint(stated)):
                return EMPTY
    if outcome is None and (site := landmark(query)) and site.field != "建成":
        # 普通摘录只能交付带原始主体的整句。省略主语的字段需另外核实实际页面标题及原始索引。
        value = site.measure(body, title)
        if not value or site.name not in value[0]:
            return EMPTY
        line, claim, narration = value
        outcome = _proof((line,), claim, narration=narration)
    if outcome is not None and (clipped or len(body) >= 3500):
        return EMPTY
    if outcome and outcome.text and body.count(outcome.text) != 1:
        return EMPTY
    return outcome
