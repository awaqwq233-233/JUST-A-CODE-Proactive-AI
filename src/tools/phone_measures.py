"""把明确指向本机的口语分解为主体、读数、口径和可核验的比较条件。整句识别，不从句中摘取动作。"""

from dataclasses import dataclass
import re
import unicodedata


@dataclass(frozen=True, slots=True)
class Limit:
    """保留原来问的是上限还是下限，计量单位不随口语省略而推断。"""

    op: str
    value: int
    unit: str


@dataclass(frozen=True, slots=True, repr=False)
class SpokenReading:
    """只保存已验证的读数范围和规范问法，不把原始请求传给采集接口。"""

    fields: tuple[str, ...]
    clauses: tuple[str, ...]
    bound: Limit | None = None
    unit: str = ""

    def clause(self, field):
        """规范问法只能用于这条请求明示的指标。"""
        return self.clauses[self.fields.index(field)]


# 词元按最长优先。未知词一律退出，不吞掉图片、其他设备、未来计划、转述、否定、账号或控制动作。
_WORDS = {
    "ask": "查一下 查下 查查 查一查 查个数值 查个数 查个准数 查看 查询 瞅瞅 看一下 看下 看看 看一眼 核对一下 判断一下 确认一下 确认下 "
           "我想知道 我想问问 想知道 请问 告诉我 给我说一下 说一下 说说 读一下 读下 读出来 读取 报一下 报下 报个数 念一下 念下 播报 报到",
    "polite": "请你 麻烦你 麻烦 劳驾 帮我 帮忙 给我 麻烦帮我 替我 请 你能不能 你能 能不能 能否 可以 先 就 直接 一下",
    "point": "我面前 我眼前 面前 眼前",
    "source": "从系统里 从系统 从本机系统 从系统信息里 从系统信息 用系统数据 系统里 系统中",
    "now": "现在 此时 眼下 这会儿 这会 当前 目前 此刻 当下 实时 如今",
    "today": "今天 今儿",
    "basis": "以 按 根据",
    "reference": "为准 为标准 为基准",
    "purpose": "我想对个表 我想对一下表 我要对个表 我想对下时间 我在对表 我想核对时间",
    "soft": "的 是 有 把 上 在 就行 就好 即可 准数 具体 准确 实际 分别 还 一共 总共 合计 共 已经 这一回 这次 真正 挺 都 已 了 只要",
    "tail": "啊 吧 呀 呗 谢谢 啦 嘛",
    "yes": "吗 呢 么 有没有 是不是 是否 有没",
    "end": "没 没有",
    "join": "跟 和 与 以及 及",
    "count": "多少 几个 几 多少个 多大 多高",
    "cpu": "cpu 处理器 中央处理器",
    "memory": "运行内存 内存 统一内存 物理内存 运存 ram",
    "disk": "硬盘 磁盘 数据盘 数据卷 本地磁盘 本地硬盘",
    "system_disk": "系统盘 启动盘 启动数据卷 系统数据卷",
    "battery": "电池 电量 电池电量 剩余电量 电",
    "charge": "在充电 正在充电 充电中 充着电",
    "supply": "插着电源 接着电源 接上电源了 已接入电源 连着电源 接着充电器 插着充电器 接上充电器了",
    "state": "状态 情况 怎么样 如何",
    "busy": "忙不忙 忙 多忙 负载高不高 高不高",
    "used": "占用 占了 使用 用了 使用了 已用 用量 已用量 使用量 占用量 占着 用掉 用掉了 消耗 负载",
    "free": "剩下 剩 空着 还有 还剩下 还剩 剩余量 剩余 可用 空闲 空余 余量 富余 空闲量 剩下的 空着的",
    "total": "总容量 总量 总空间",
    "space": "容量 空间 大小 存储空间",
    "rate": "占用率 利用率 使用率 占比 比例 空闲率 百分比 百分之几 百分之多少 几成",
    "size": "g gb gib 吉 个g 个gb 个gib m mb mib 兆 t tb tib",
    "fits": "能装下 装得下 能放下 放得下 能存下 存得下 能容下 容得下 够不够放下 够不够装下",
    "file": "文件 照片 视频 压缩包 数据文件",
    "article": "一个 一份 个",
    "clock": "系统时钟 系统时间 时钟 本地时间 时间 几点 几点钟 几点几分 几时",
    "calendar": "日期 几月几号 几月几日 几号 月日 年月日",
    "weekday": "星期几 礼拜几 周几",
    "second": "秒 精确到秒 具体到秒 几点几分几秒",
    "show": "显示 显示的",
    "boot": "开机 上次重启 上一次重启 没重启 没有重启 连续运行 持续运行 开着 运行了 开了机 启动以来 上次启动 上回启动",
    "since": "从 自从 自 上一次 上回 上次 本次 这回 最后一次 最近一次 至今 到现在 以来 之后 后 到此刻 连续",
    "elapsed": "过了 经过 已经过了 已过去 过去 持续 时长",
    "duration": "多久 多长时间 多长",
    "unit": "天 小时 分钟",
    "high": "超过 高于 多于 大于 过",
    "low": "低于 不到 小于 少于",
    "min": "至少 达到 满 以上 大于等于 不低于",
    "max": "以下 不超过 不高于 小于等于",
    "fall": "掉到 降到 跌到",
}
_HOST = re.compile(
    r"(?:我(?:的|正?在用的|现在用的|用的|这边的)?|咱们的?|正?在用的|现在用的)?"
    r"(?:这台|这部|这个|这)?(?:本机(?:的)?(?:macbook(?:air|pro)?|mac(?!os)|电脑)?|"
    r"苹果(?:笔记本(?:电脑)?|电脑)|macbook(?:air|pro)?|mac(?!os)|电脑|笔记本(?:电脑)?|计算机|主机|机器)")
# 动态数值与提问词分离。“几个小时”是时长单位，“二十四小时”是有界数值。
_DIGITS = r"(?:[1-9]\d{0,4}|0|一?百|[一二两三四五六七八九]?十[一二两三四五六七八九]?|[零一二两三四五六七八九])"
_VALUE = re.compile(
    rf"百分之(?P<percent>{_DIGITS})|(?P<pct>{_DIGITS})%|(?P<tenth>{_DIGITS})成(?P<half>半)?|"
    rf"(?P<middle>一半|半(?=了|吗|没|$))|(?P<number>{_DIGITS})个?(?P<unit>分钟|小时|天|[gmt](?:ib|b)?|吉|兆)")
_LITERALS = {word: key for key, words in _WORDS.items() for word in words.split()}
_LOOKUP = re.compile("|".join(map(re.escape, sorted(_LITERALS, key=len, reverse=True))))
_DURATIONS = {"天": 86400, "小时": 3600, "分钟": 60}
_OPS = {"high": "gt", "min": "ge", "low": "lt", "max": "le"}


def spoken_integer(value):
    """转换已由单位语法校验过的中文或阿拉伯整数。不自行取整或丢掉小数点。"""
    if value in {"一百", "百"}:
        return 100
    digits = value.translate(str.maketrans("零一二两三四五六七八九", "01223456789"))
    if "十" not in digits:
        return int(digits)
    high, _, low = digits.partition("十")
    return int(high or 1) * 10 + int(low or 0)


def _amount(match):
    """只接受内置换算器支持的整数单位。不能把百分之两百、零字节或日期误作比较条件。"""
    if match["number"]:
        n, unit = spoken_integer(match["number"]), match["unit"]
        return (n, unit) if n else None
    if match["middle"]:
        value = 50
    elif match["tenth"]:
        value = spoken_integer(match["tenth"]) * 10 + (5 if match["half"] else 0)
    else:
        value = spoken_integer(match["percent"] or match["pct"])
    return (value, "%") if value <= 100 else None


def _tokens(text):
    """从开头单向扫描到结尾。所有标点之外的字符必须被语法覆盖，不识别的数字不拼接。"""
    if not isinstance(text, str) or not 4 <= len(text) <= 108 or re.search(r"\d\s+\d", text):
        return ()
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).lower()
    if re.search(r"[\d零一二两三四五六七八九十百][,。.:、][\d零一二两三四五六七八九十百]", text):
        return ()
    text = re.sub("[,。?!;、]", "", text)
    if not re.search(r"本机|苹果|电脑|笔记本|计算机|mac|机器|主机", text):
        return ()
    return measure_tokens(text, _LOOKUP, _LITERALS)


def measure_tokens(text, lookup, literals):
    """按封闭词表从左至右分词。本机和数值共享同一套匹配规则，未知字符不跳过。"""
    result, index = [], 0
    while index < len(text):
        if token := _HOST.match(text, index):
            key, value = "host", ""
        elif token := _VALUE.match(text, index):
            key, value = "value", _amount(token)
            if value is None:
                return ()
        elif token := lookup.match(text, index):
            key, value = literals[token[0]], token[0]
            # “如何查看”询问方法。“读数如何”中的如何位于指标之后，没有新的取数动词。
            if (key == "ask" and value.startswith(("查", "看", "读", "测", "核对", "确认", "判断", "核实"))
                    and ("state", "如何") in result):
                return ()
            if key == "source" and "本机" in value:
                result.append(("host", ""))
        else:
            return ()
        result.append((key, value))
        index = token.end()
    return tuple(result)


def _limit(keys, tokens):
    """条件只能绑定一个同单位的数，前置方向和后置上下限不可冲突。"""
    operators = [k for k in keys if k in _OPS]
    if "value" not in keys:
        return None if not operators and "fall" not in keys else False
    if keys.count("value") != 1 or len(operators) > 1 or not {"ask", "yes", "end", "fits"}.intersection(keys):
        return False
    at = keys.index("value")
    n, unit = tokens[at][1]
    if unit not in _DURATIONS and unit != "%":
        return Limit("ge", n, unit) if "fits" in keys and not operators and "fall" not in keys else False
    if len(operators) != 1:
        return False
    which = keys.index(operators[0])
    if abs(at - which) != 1 or (which > at) != (tokens[which][1] in {"以上", "以下"}):
        return False
    if "fall" in keys and (keys.index("fall") != at - 1 or operators[0] != "max"):
        return False
    return Limit(_OPS[operators[0]], n, unit)


def _bound_question(question, bound):
    """输出受限的比较口径，不把口头附加说明带入系统命令。"""
    direction = {"gt": "超过", "ge": "达到", "lt": "低于", "le": "不超过"}
    return question + (f"是否{direction[bound.op]}百分之{bound.value}" if bound else "")


def _format(field, markers, words, bound):
    """每种字段只接受自己的单位和口径。多个字段共享读数动词时仍分别检查。"""
    if "rate" in markers or bound and bound.unit == "%":
        if "total" in markers or {"used", "free"} <= markers or "size" in markers:
            return ""
    if field == "time" and markers <= {"calendar", "clock", "weekday", "second", "purpose", "show", "today"}:
        date = "年月日" if "年月日" in words else "日期" if "calendar" in markers else "星期几" if "weekday" in markers else ""
        clock = "时间" if "clock" in markers or "second" in markers and not date else ""
        return "本机" + date + clock + ("精确到秒" if "second" in markers else "")
    if field == "boot" and markers <= {"boot", "since", "elapsed", "duration", "unit", "clock", "used"}:
        if "used" in markers and not {"用了", "使用了"}.intersection(words):
            return ""
        if not markers.intersection({"elapsed", "duration", "unit", "clock"}) and not bound:
            return ""
        if bound:
            direction = {"gt": "超过", "ge": "达到", "lt": "低于", "le": "不超过"}[bound.op]
            return f"本机开机是否{direction}{bound.value}{bound.unit}"
        if "unit" in markers:
            unit = next(word for word in words if word in _DURATIONS)
            return "本机开机到现在有多少" + unit
        return "本机开机多久"
    if field == "battery" and markers <= {"battery", "supply", "charge", "state", "free", "rate"}:
        if {"supply", "charge"} <= markers or bound and markers.intersection({"supply", "charge"}):
            return ""
        if "supply" in markers:
            return "本机接着电源吗"
        if "charge" in markers:
            return "本机正在充电吗"
        return _bound_question("本机电量", bound)
    if field == "cpu" and markers <= {"cpu", "busy", "free", "used", "state", "rate"}:
        idle = "free" in markers or "空闲率" in words
        if idle and ("used" in markers or {"使用率", "占用率", "利用率"}.intersection(words)):
            return ""
        return _bound_question("本机CPU" + ("空闲" if idle else "占用率"), bound)
    if field == "memory" and markers <= {"memory", "free", "used", "total", "space", "rate", "state", "size"}:
        if "free" in markers and ("rate" in markers or bound):
            return ""
        if "rate" in markers or bound:
            return _bound_question("本机内存占用率", bound)
        if "state" in markers and "free" not in markers:
            return "本机内存占用情况"
        if "used" in markers:
            return "本机内存已用量"
        if "free" in markers:
            return "本机空闲内存" if "空闲" in words else "本机可用内存"
        return "本机内存总量"
    if field == "disk" and markers <= {"disk", "system_disk", "total", "free", "used", "space", "rate", "state",
                                        "size", "fits", "file", "article"}:
        volume = "本机系统盘" if "system_disk" in markers else "本机数据盘"
        if markers.intersection({"fits", "file", "article"}):
            if not bound or bound.unit in _DURATIONS or bound.unit == "%" or "fits" not in markers:
                return ""
            return volume + f"放得下{bound.value}{bound.unit}的文件吗"
        total = "total" in markers or {"总共", "一共", "多大", "容量"}.intersection(words)
        if total and not markers.intersection({"free", "used", "rate"}):
            return volume + "总容量"
        what = "已用" if "free" not in markers and markers.intersection({"used", "rate"}) else "可用"
        return _bound_question(volume + what + ("比例" if "rate" in markers or bound else "空间"), bound)
    return ""


_HEADS = {"clock": "time", "calendar": "time", "weekday": "time", "second": "time", "boot": "boot",
          "memory": "memory", "disk": "disk", "system_disk": "disk", "cpu": "cpu",
          "battery": "battery", "charge": "battery", "supply": "battery"}
_COMMON = {"host", "point", "source", "basis", "reference", "soft", "polite", "ask", "now", "count", "tail", "yes",
           "end", "join", "high", "low", "min", "max", "fall", "value"}


def _direct(keys, words, tags):
    """检查本机归属、指向、时间及请求语气，拒绝未完问句、未来开机和续航能力讨论。"""
    if keys.count("host") != 1 or "point" in tags and "source" not in tags:
        return False
    if ("basis" in tags) != ("reference" in tags) or "basis" in tags and not (
            keys.index("basis") < keys.index("host") < keys.index("reference")):
        return False
    if not tags.intersection({"ask", "yes", "count", "duration", "end"}) and not any(
            isinstance(word, str) and re.search(r"几|多少|忙不忙|够不够|高不高|怎么样|如何|多忙", word) for word in words):
        return False
    if keys[-1] in {"join", "source", "basis", "since", "article", "polite", "point"}:
        return False
    if words[-1] in {"的", "是", "有", "把", "在", "上", "是否", "是不是", "有没有", "有没", "分别", "报到"}:
        return False
    if "end" in tags and any(key not in {"tail", "soft"} for key in keys[keys.index("end") + 1:]):
        return False
    if "boot" in tags:
        if {"能否", "能不能", "可以"}.intersection(words) and "ask" not in tags:
            return False
        if {"unit", "duration"}.intersection(keys[:keys.index("boot")]) and not {"没重启", "没有重启"}.intersection(words):
            return False
    return True


def _pair(fields, heads, keys, words):
    """只有明确并列的资源读数共享谓语。两个指标各有口径时，先分段再重建问题。"""
    if set(fields) != {"cpu", "memory"} or len(heads) != 2 or "join" not in keys[heads[0][0]+1:heads[1][0]]:
        return None
    cut = keys.index("join")
    left, right = set(keys[:cut]) - _COMMON, set(keys[cut+1:]) - _COMMON
    left_words, right_words = words[:cut], words[cut+1:]
    if not left - {"busy", fields[0]}:
        # “CPU 和内存的占用率”可共享占用率，“CPU 空闲率和内存已用量”则必须各算各的。
        left |= right - {fields[1]}
        left_words += right_words
    first = _format(fields[0], left, left_words, None)
    second = _format(fields[1], right, right_words, None)
    return SpokenReading(fields, (first, second)) if first and second else None


ZONE_CLAUSE = "本机当前时区"
CPU_PAIR_CLAUSE = "本机CPU占用率和空闲率"
_VOLUME_UNIT = r"(?:[gmt](?:ib|b)?|兆|吉)"
_CAPACITY_LIMIT = re.compile(
    rf"查一下本机((?:系统盘|数据盘)可用空间|可用内存|内存已用量)是否(超过|不超过|低于|达到)([1-9][0-9]{{0,4}})({_VOLUME_UNIT})")
_CLOCK_POINT = r"((?:[01][0-9]|2[0-3])点[0-5][0-9]分)"
_CLOCK_RULES = {
    "until": re.compile(rf"本机时间离{_CLOCK_POINT}还有多久"),
    "until_minutes": re.compile(rf"本机时间离{_CLOCK_POINT}还有几分钟"),
    "reached": re.compile(rf"本机时间是否已到{_CLOCK_POINT}"),
    "window": re.compile(rf"本机时间是否在{_CLOCK_POINT}到{_CLOCK_POINT}之间"),
    "elapsed": re.compile("本机本小时已经过了几分钟"),
}


def clock_rule(clause):
    """仅从完整规范问法重建当天时钟条件，分钟以本机午夜为起点，不推断提醒、时区或日期。"""
    for name, pattern in _CLOCK_RULES.items():
        if match := pattern.fullmatch(clause):
            times = tuple(60 * int(t[:2]) + int(t[3:5]) for t in match.groups())
            return (name, *times) if len(set(times)) == len(times) else ()
    return ()


def _paired_clause(body):
    """两个独立口径重新分别签名，只有明确的同类数值才可共享单位或比较高低。"""
    if body.count("和") != 1:
        return None
    mode = ""
    if body.endswith("哪个高"):
        body = body.removesuffix("哪个高")
        if set(body.split("和")) != {"cpu占用率", "内存占用率"}:
            return None
        mode = "compare_usage"
    elif suffix := re.search(rf"单位用({_VOLUME_UNIT})$", body):
        body, mode = body[:suffix.start()], suffix[1]
        parts = set(body.split("和"))
        if not parts & {"空闲内存", "可用内存"} or not parts & {"系统盘可用空间", "数据盘可用空间"}:
            return None
    elif not any(clock_rule("本机" + part) or re.fullmatch(r"开机到现在有多少(?:分钟|小时|天)", part)
                 for part in body.split("和")):
        return None
    questions = tuple("查一下本机" + part for part in body.split("和"))
    fields = []
    for question in questions:
        item = spoken_reading(question)
        if not item or len(item.fields) != 1 or item.fields[0] in fields:
            return None
        fields.append(item.fields[0])
    return SpokenReading(tuple(fields), questions, unit=mode)


def _current_clause(text):
    """对新增时间、同一采样双比例和精确容量条件独立验签，只有单项完整规范问句可用。"""
    if not isinstance(text, str) or not 6 <= len(text) <= 108 or "查" not in text or re.search(r"\d\s+\d", text):
        return None
    # 语音入口有时保留原问的全角数字、单位前空格和结尾标点，不能因此换成其他时间或用量口径。
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).strip("。?!;,")
    if not text.startswith("查一下本机"):
        return None
    if text == "查一下" + ZONE_CLAUSE:
        return SpokenReading(("time",), (ZONE_CLAUSE,))
    if text.lower() == "查一下" + CPU_PAIR_CLAUSE.lower():
        return SpokenReading(("cpu",), (CPU_PAIR_CLAUSE,))
    clause = text.removeprefix("查一下")
    from .phone_quantity import detail_field
    if field := detail_field(clause.removeprefix("本机")):
        return SpokenReading((field,), (clause.replace("cpu", "CPU"),))
    if clock_rule(clause):
        return SpokenReading(("time",), (clause,))
    if match := _CAPACITY_LIMIT.fullmatch(text.lower()):
        field = "memory" if match[1] in {"可用内存", "内存已用量"} else "disk"
        op = {"超过": "gt", "不超过": "le", "低于": "lt", "达到": "ge"}[match[2]]
        bound = Limit(op, int(match[3]), match[4])
        return SpokenReading((field,), (clause,), bound)
    return _paired_clause(clause.removeprefix("本机").lower())


def spoken_reading(text):
    """只认可带本机主语和完整读数语气的问句。每个非公共词都必须由所问的字段解释。"""
    if current := _current_clause(text):
        return current
    tokens = _tokens(text)
    if not tokens:
        return None
    keys, words = zip(*tokens)
    tags = set(keys)
    if not _direct(keys, words, tags):
        return None
    heads = [(index, _HEADS[key]) for index, key in enumerate(keys)
             if key in _HEADS and not ("boot" in tags and key == "clock" and words[index] == "时间")]
    fields = tuple(dict.fromkeys(field for _, field in heads))
    bound = _limit(keys, tokens)
    if not fields or bound is False or {"disk", "system_disk"} <= tags:
        return None
    if any(keys.count(key) > 1 for key in ("cpu", "memory", "disk", "system_disk")):
        return None
    if bound and ((bound.unit in _DURATIONS) != (fields == ("boot",)) or fields == ("time",)):
        return None
    if bound and bound.unit not in _DURATIONS and bound.unit != "%" and fields != ("disk",):
        return None
    markers = tags - _COMMON
    if "join" in keys:
        cut = keys.index("join")
        labels = set(_HEADS) | {"total", "free", "used"}
        if keys.count("join") != 1 or not labels.intersection(keys[:cut]) or not labels.intersection(keys[cut + 1:]):
            return None
    if len(fields) > 1:
        return None if bound else _pair(fields, heads, keys, words)
    unit = next((word for kind, word in tokens if kind == "unit"), "")
    if keys.count("unit") > 1 or unit and bound or keys.count("size") > 1:
        return None
    clause = _format(fields[0], markers, words, bound)
    return SpokenReading(fields, (clause,), bound, unit) if clause else None


_MAKE = r"(?:生成|写|出|制作|做|整理)成?(?:一?个|一?份)?"
_REPORT_FIRST = re.compile(
    rf"^(?:请你?|麻烦你?|帮我|给我|替我|你能不能|能否){{0,3}}{_MAKE}(?:关于)?(?P<subject>.+?)的?(?:读数)?报告$")
_REPORT_LAST = re.compile(
    rf"^(?P<subject>.+?)(?:[,。;?!])?(?:然后|再|并且|并|顺便)?(?:请你?|帮我|给我)?{_MAKE}(?:读数|状态|情况)?报告$")
_REPORT_JOIN = re.compile(r"[,、;]|以及|还有|[跟和与]")


def spoken_report(text):
    """只有明确要求制成报告才可组成后台读数。开头必须声明本机，各项分别校验，不可混入其他任务。"""
    if not isinstance(text, str) or not 6 <= len(text) <= 108 or "报告" not in text:
        return None
    compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).lower().strip("。?!")
    match = _REPORT_FIRST.fullmatch(compact) or _REPORT_LAST.fullmatch(compact)
    if not match:
        return None
    subject = match["subject"]
    if request := spoken_reading("读取" + subject):
        return request
    parts = _REPORT_JOIN.split(subject)
    if not 2 <= len(parts) <= 3 or not all(parts):
        return None
    fields, clauses = [], []
    for index, part in enumerate(parts):
        item = spoken_reading(("读取本机" if index else "读取") + part)
        if not item or len(item.fields) != 1 or item.fields[0] in fields:
            return None
        fields.extend(item.fields)
        clauses.extend(item.clauses)
    return SpokenReading(tuple(fields), tuple(clauses))


def scoped_reading(fields, question, *, require_match=False):
    """复用规范问法前核对完整授权和字段顺序，旧计划、其他字段和多意图不得套用。"""
    spec = spoken_reading(question) or spoken_report(question)
    if spec and tuple(fields) != spec.fields:
        if require_match:
            raise ValueError("当前授权的读数范围与原问不一致")
        return None
    return spec


def uptime_wording(seconds, request):
    """用一次内核时钟样本比较，先比较再取整，按所问分钟、小时或天播报，包含休眠间隔。"""
    unit = request.unit if request else ""
    days, mins = divmod(int(seconds // 60), 1440)
    if unit in {"分钟", "小时"}:
        mins += days * 1440
        days = 0
    hours, mins = (0, mins) if unit == "分钟" else divmod(mins, 60)
    elapsed = (f"{days}天" if days else "") + (f"{hours}小时" if hours else "")
    elapsed += f"{mins}分钟" if mins else "" if elapsed else "不到一分钟"
    if request and (bound := request.bound):
        limit = bound.value * _DURATIONS[bound.unit]
        if seconds == limit:
            direction = "刚好达到"
        elif seconds > limit:
            direction = "已超过"
        else:
            direction = "还不到"
        elapsed += f"，{direction}{bound.value}{bound.unit}"
    return elapsed
