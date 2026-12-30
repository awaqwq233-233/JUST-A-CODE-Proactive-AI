"""口语预报的组合解析。每个字必须属于有限词表，模型建议不能跳过地点、时段、量纲与请求核对。"""

from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
import re

from .search_query import normalized_query


@dataclass(frozen=True)
class Slots:
    """只保存公开地名、规范时间和已知气象运算；短问句可重新进入原签发和调度流程。"""

    place: str
    when: str
    slot: str
    topic: str
    calculation: str = ""
    comparison: str = ""
    value: int = 0
    window: str = ""  # 仅限后台取样；原始的独立时刻保留在 slot，用于重放、比较和追问。

    @property
    def query(self):
        """回放串只有规范地点和天气属性，不能携带原句、出行目的或私人信息。"""
        return self.place + self.when + self.slot + self.topic


# 一个词允许多种表述。词义必须在后续约束中消费，不以任意前缀、任意后缀匹配问句。
_LEXEMES = {
    "polite": "你 请 请你 给我 帮我 替我 麻烦 麻烦你 帮忙 我主要想 我还想 主要想 麻烦帮我",
    "request": "查 查下 查一下 查查 查询 查一查 看看 看下 看一下 就看 看一看 讲讲 说说 报 报下 报一下 播报 报给我 "
               "问一下 想知道 我想知道 告诉我 说一下 讲一下 主要想知道 想问 我想问",
    "suffix": "就好 就行 就可以 就够了 吧 啊 呀 呢 嘛 哦 呗 哈 一下",
    "link": "的 里 是 有 能 预计 会 正在 正 大约 大概 大致 左右 前后 这边 那边 当地 那里 那儿 "
            "外头 外边 外面 户外 室外 都 都是 还 在 的话 还是 以及 和 跟 与 又",
    "question": "几 多少 多高 多低 多大 多强 多热 多冷 怎么样 什么样 如何 怎样 咋样 怎么说 怎么说的 好不好 "
                "有没有 会不会 下不下 大不大 大吗 小不小 高不高 多不多 多吗 冷不冷 热不热 什么 啥 哪种 吗 么 是否",
    "correct": "不对 说错了 改成 改查 换成",
    "repeat": "我问的是 我指的是 那天 当天 那一天",
    "compare": "对比 对比一下 比较 比较一下 比一比 比比",
    "rank": "哪天 哪一天 哪日",
    "list": "哪几天 哪些天 哪几日 哪些日子",
    "daily": "按天 按天说 按天报 每天 每一天 逐日 分天 分别 一天一天说",
    "whole": "一整天 整天 全天",
    "booked": "我订了 我买了 我已经订了 我已经买了 我们订了 我们买了",
    "move": "去 前往 到 飞往 到达 我去 我们去 我到",
    "ticket": "票 车票 高铁票 火车票 机票",
    "horizon": "从今天起 从今天开始 算上今天 往后 接下来 未来",
    "days": "天 日",
    "unit:度": "度 摄氏度 ℃ °C",
    "unit:级": "级 风级",
    "unit:%": "% 百分之 百分比",
    "unit:米每秒": "米每秒 米/秒 每秒多少米 每秒几米",
    "unit:公里每小时": "公里每小时 千米每小时 公里/小时 每小时多少公里 每小时几公里",
    "field:天气": "天气 天儿 天气情况",
    "forecast": "预报 天气预报 气象预报",
    "field:温度": "气温 温度 空气温度",
    "field:体感": "体感 体感温度 体感气温",
    "field:湿度": "湿度 相对湿度 空气湿度",
    "field:云量": "云量 云 云层 云彩",
    "field:风": "风 风力 风速 刮风",
    "field:风向": "风向",
    "direction": "刮 刮的 吹 吹的",
    "field:降雨": "雨 下雨 降雨 有雨 下着雨 还下雨",
    "field:降水": "降水",
    "field:降雪": "雪 降雪 下雪 下着雪 有雪",
    "field:晴": "晴 晴天 晴朗",
    "field:阴": "阴 阴天",
    "field:多云": "多云",
    "field:伞": "要不要带伞 需不需要带伞 需要带伞 带伞 带雨伞 要不要带雨伞",
    "probability": "概率 几率 可能性",
    "high": "最高 最高温 最高气温 最高温度 最大 峰值",
    "low": "最低 最低温 最低气温 最低温度 最小",
    "range": "高低温 高低气温 最高和最低温 最低和最高温",
    "spread": "温差 气温差",
    "am_pm": "早晚 早上和晚上",
    "warm": "热 更热 暖和",
    "cold": "冷 更冷",
    "minus": "零下 负 -",
    "bound:至少": "达到 达 能到 能上 上到 至少 不低于 升至 升到 以上",
    "bound:超过": "超过 超 高于 大于 突破",
    "bound:低于": "低于 低过 跌破 小于 不到",
    "bound:至多": "不超过 至多 不高于 跌到 跌至 降到 降至 以下",
}
_NUMBER = re.compile(r"(?:[0-9]{1,2}|[一二三四五六七八九]?十[一二三四五六七八九]?|[零一二三四五六七八九两])")
FORECAST_SUFFIX = re.compile(r"(?:天气|气象)?预报(?:里)?怎么说(?:的)?[啊呢呀]?[?？。！!\s]*$")
_TODAY = {"此刻": "现在", "当前": "现在", "此时": "现在", "这会儿": "现在", "眼下": "现在",
          "过两天": "后天", "明儿": "明天", "今儿": "今天", "今日": "今天", "明日": "明天"}
_TIMES = {"今晚上": "今晚", "明晚上": "明晚", "今夜": "今晚", "明夜": "明晚"}


@lru_cache(maxsize=1)
def _lexicon():
    """按首字和长度索引既有城市别名。地名仅取白名单，绝不查地址、GPS、联系人或用户记忆。"""
    from . import phone_weather as w

    choices = {word: spec for spec, words in _LEXEMES.items() for word in words.split()}
    for alias, city in w._CITIES.items():
        if alias not in w._AMBIGUOUS and alias not in w._REGIONS and city.name not in w._AMBIGUOUS:
            choices[alias] = "place:" + city.name
    choices.update({word: "day:" + day for word, day in _TODAY.items()})
    choices.update({name: "part:" + name for name in w._HOURS if name})
    choices.update({"夜里": "part:晚上", "夜晚": "part:晚上", "后半夜": "part:后半夜", "清晨": "part:早晨",
                    "午后": "part:下午"})
    groups = defaultdict(set)
    for word in choices:
        groups[word[0]].add(len(word))
    return choices, {first: sorted(widths, reverse=True) for first, widths in groups.items()}


def _tokens(text):
    """完整消费转写。只有时间和有界整数使用形式语法，未知词、引语、否定和额外动作直接失败。"""
    from . import phone_weather as w

    query = normalized_query(text).translate(w._SIMPLIFIED).replace(" ", "")
    for phrase, canonical in _TIMES.items():
        query = query.replace(phrase, canonical)
    choices, lengths = _lexicon()
    tokens = []
    pos = 0
    while pos < len(query):
        if query[pos] in ",?!。":
            pos += 1
            continue
        alternative = next((query[pos:pos+n] for n in lengths.get(query[pos], ())
                            if query[pos:pos+n] in choices), "")
        day = w._DAY.match(query, pos)
        clock = w._SPAN.match(query, pos)
        if clock and len(clock[0]) >= len(alternative):
            tokens.append(("clock", clock[0]))
            pos = clock.end()
        elif day and len(day[0]) > len(alternative):
            tokens.append(("day", day[0]))
            pos = day.end()
        elif alternative:
            tag, _, value = choices[alternative].partition(":")
            if tag == "unit" and ("几" in alternative or "多少" in alternative):
                tokens.append(("question", "多少"))
            tokens.append((tag, value or alternative))
            pos += len(alternative)
        elif num := _NUMBER.match(query, pos):
            if query.startswith("几", num.end()):
                return []
            value = w._calendar_number(num).replace("零", "0")
            tokens.append(("number", value))
            pos = num.end()
        else:
            return []
    return tokens


def _context(tokens):
    """去掉已订票的旅行背景或明确撤回的首个日期。保留出行地点和日期与后文交叉验证。"""
    kinds = [k for k, _ in tokens]
    if "correct" in kinds:
        i = kinds.index("correct")
        if tokens[i][1] in {"不对", "说错了"} and tokens[i+1:i+2] == [("correct", "改查")]:
            tokens[i+1] = ("request", "改查")
            kinds[i+1] = "request"
        if kinds[:i] not in (["place", "day"], ["day", "place"]) or kinds.count("correct") != 1:
            return []
        tokens = [entry for entry in tokens[:i] if entry[0] == "place"] + tokens[i+1:]
        if not any(k in {"day", "horizon"} for k, _ in tokens[1:]):
            return []
    action = [(k, v) for k, v in tokens if (k, v) != ("link", "的")]
    kinds = [k for k, _ in action]
    if "booked" in kinds or "ticket" in kinds:
        if kinds[:5] != ["booked", "day", "move", "place", "ticket"]:
            return []
        action = [action[1], action[3], *action[5:]]
    elif "move" in kinds:
        if kinds[:3] != ["day", "move", "place"]:
            return []
        action = [action[0], *action[2:]]
    return action


def _quantity(token):
    """数值和询问数量的词都可附带温度单位或正负号。"""
    return token[0] == "number" or token in {("question", "几"), ("question", "多少")}


def _terms(tokens):
    """在汇总指标前先绑定相邻限定词。天数、温度与符号分属不同的数值，不能任意互换。"""
    terms = []
    i = 0
    while i < len(tokens):
        kind, value = tokens[i]
        if kind == "horizon":
            if [k for k, _ in tokens[i + 1:i + 3]] != ["number", "days"]:
                return []
            count = int(tokens[i + 1][1])
            if not 1 <= count <= 14:
                return []
            terms.append(("day", f"未来{count}天"))
            i += 3
            continue
        if kind == "days":
            return []
        if kind == "minus" and (i + 1 == len(tokens) or not _quantity(tokens[i + 1])):
            return []
        if kind == "unit" and value == "度" and (not i or not _quantity(tokens[i - 1])):
            return []
        if value in {"和", "跟", "还是", "以及", "与"} and (not i or i + 1 == len(tokens)):
            return []
        terms.append((kind, value))
        i += 1
    return terms


def _calendar(values):
    """同句多处引用日期必须一致。后半夜相对夜晚跨到次日，钟点沿用已验证的时段规则。"""
    from . import phone_weather as w

    days, slots = set(), set(values["part"])
    for literal in values["day"]:
        period = w._period(literal)
        if not period or period[0]:
            return None
        _, day, slot = period
        if day:
            days.add(day)
        if slot:
            slots.add(slot)
    if "后半夜" in slots:
        if len(days) != 1 or slots - {"晚上", "后半夜"}:
            return None
        previous = days.pop()
        if previous not in w._NEXT_DAY:
            return None
        days, slots = {w._NEXT_DAY[previous]}, {"凌晨"}
    if len(days) > 1 or len(slots) > 1 or len(values["clock"]) > 1:
        return None
    day, slot = next(iter(days), ""), next(iter(slots), "")
    if values["clock"]:
        period = w._period(day + slot + values["clock"][0])
        if not period or period[0]:
            return None
        _, day, slot = period
    if day == "现在" and slot or values["whole"] and (slot or day == "现在"):
        return None
    return day, slot


def _metric(values):
    """将同义或互补字段合并为一个可计算目标，排斥跨量纲拼接和多个不相关委托。"""
    fields, units = set(values["field"]), set(values["unit"])
    if len(units) > 1:
        return ""
    if fields == {"天气", "温度"} and not any(values[k] for k in ("high", "low", "range", "spread", "number", "unit")):
        fields = {"天气"}
    elif len(fields) > 1:
        fields.discard("天气")
    if any("温" in name for name in values["high"] + values["low"]):
        fields.add("温度")
    if values["spread"] or values["range"] or (values["high"] and values["low"]):
        fields.add("温度")
    if not fields:
        if "度" in units:
            fields.add("温度")
        elif values["forecast"]:
            fields.add("天气")
    if fields <= {"晴", "阴", "多云"} and len(fields) > 1 and not values["list"]:
        fields = {"天气"}
    if len(fields) != 1:
        return ""
    field = fields.pop()
    asks_direction = any(v in ("啥", "什么", "哪种") for v in values["question"])
    if asks_direction and field not in {"风", "风向"}:
        return ""
    if values["direction"] or field == "风" and asks_direction:
        if field != "风":
            return ""
        if asks_direction:
            field = "风向"
    if values["probability"] and field not in {"降雨", "降水"}:
        return ""
    if values["am_pm"] and not values["spread"]:
        return ""
    allowed = {"风": {"级", "米每秒", "公里每小时"}, "湿度": {"%"}, "温度": {"度"}, "体感": {"度"}}
    if units and not (units <= ({"%"} if values["probability"] else allowed.get(field, set()))):
        return ""
    if (values["high"] or values["low"]) and field != "温度" and not (field == "风" and not values["low"]):
        return ""
    if (values["high"] and "多低" in values["question"] or values["low"] and "多高" in values["question"]):
        return ""
    return field


def _topic(values, when, slot):
    """将操作符、单位与属性编译成对应的规范问题。没有可核对字段时不生成通用联网查询。"""
    field = _metric(values)
    if not field:
        return None
    unit = next(iter(values["unit"]), "")
    high, low = values["high"], values["low"]
    modes = sum(bool(values[k]) for k in ("list", "rank", "daily", "spread"))
    compare = bool(values["compare"] or values["warm"] or values["cold"])
    if modes > 1 or compare and not values["rank"]:
        return None
    if (values["minus"] or values["number"] or values["bound"]) and (
            modes or field != "温度" or values["range"] or high and low):
        return None
    if values["list"]:
        if field not in {"晴", "阴", "多云", "降雨", "降雪"} or values["probability"] or not when:
            return None
        if field in ("降雨", "降雪"):
            return ("哪几天有" + field[-1],)
        return "哪几天是" + field, "sky"
    if values["daily"] and values["probability"] and when and when != "现在":
        return "每天降水概率多少", "chance"
    if field == "温度":
        if when == "现在" and (high or low or values["range"]):
            return None
        if values["spread"]:
            if slot or when == "现在":
                return None
            if values["range"] or high and low:
                return ("早晚温差和高低温多少" if values["am_pm"] else "温差和高低温多少", "spread")
            return ("早晚温差大不大" if values["am_pm"] else "温差大不大",)
        if values["range"] or high and low:
            return ("最高温和最低温各多少度",)
        target = "最高温" if high else "最低温" if low else "气温"
        if values["rank"]:
            if not when or not (high or low):
                return None
            return ("哪天" + target,)
        if values["daily"]:
            return "每天" + target + "几度", "daily"
        if values["number"] or values["bound"] or values["minus"]:
            if len(values["minus"]) > 1:
                return None
            if not values["number"] and values["minus"] and len(values["bound"]) <= 1:
                return (target + "能到零下多少度", "below") if high or low else None
            if len(set(values["bound"])) != 1 or len(values["number"]) != 1:
                return None
            bound = values["bound"][0]
            if not (high or low) and when != "现在":
                # “下午会超过二十度吗”问有没有时段越界；“都超过”则要看另一端极值。
                above = bound in {"至少", "超过"}
                every = "都" in values["link"] or "都是" in values["link"]
                target = "最高温" if above != every else "最低温"
            number = int(values["number"][0]) * (-1 if values["minus"] else 1)
            if not -95 <= number <= 65:
                return None
            degree = ("零下" if number < 0 else "") + str(abs(number))
            return target + bound + degree + "度吗", "limit", bound, number
        return (target + "多少度",)
    if modes or values["range"]:
        return None
    if field == "风":
        if unit in {"米每秒", "公里每小时"}:
            return "风速多少" + unit, "wind", unit
        return ("风力几级",)
    if values["probability"]:
        return ("降水概率多少",)
    topic = {"天气": "天气怎么样", "体感": "体感温度多少度", "湿度": "相对湿度多少", "云量": "云量多少",
             "风向": "风向如何", "降雨": "有没有雨", "降雪": "有没有雪", "降水": "有没有降水",
             "伞": "要不要带伞", "晴": "是不是晴天", "阴": "是不是阴天", "多云": "是不是多云"}
    return (topic[field],)


def parse_slots(text):
    """所有有效词都要有去向；地点必须明确、时间无冲突、指标和单位受支持，还得是当前查询。"""
    if (not isinstance(text, str) or not 4 <= len(text) <= 96 or re.search(r"[\x00-\x1f\x7f]", text)
            or re.search("什么是|啥是|是啥意思|是什么意思", text)):
        return None
    if "怎么说" in text and (not FORECAST_SUFFIX.search(text) or text.count("怎么说") != 1):
        return None
    tokens = _terms(_context(_tokens(text)))
    # 只有一个局部时段夹在两项极值之间时，两项并不必然共享该时段。
    extremes = [i for i, (k, _) in enumerate(tokens) if k in {"high", "low"}]
    if len(extremes) > 1 and any(k in {"part", "clock"} for k, _ in tokens[extremes[0]:extremes[-1]]):
        return None
    values = defaultdict(list)
    for kind, value in tokens:
        values[kind].append(value)
    if "怎么说" in text and not values["field"]:
        return None
    choices = "还是" in values["link"] and len(set(values["field"])) >= 2
    if not (values["request"] or values["question"] or values["rank"] or values["list"] or choices or "要不要" in text
            or any(v.endswith(("报", "说")) for v in values["daily"]) or text.rstrip().endswith(("?", "？"))):
        return None
    if (len(set(values["place"])) != 1 or any(values[k] for k in ("move", "booked", "ticket", "correct"))
            or values["repeat"] and not values["day"]):
        return None
    period = _calendar(values)
    if not period:
        return None
    topic = _topic(values, *period)
    return Slots(values["place"][0], *period, *topic) if topic else None
