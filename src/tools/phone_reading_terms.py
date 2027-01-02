"""将明确的本机读数口语还原为有原文位置的证据。只用封闭词义，不生成数字或新指标。"""

from dataclasses import dataclass
import re
import unicodedata

from .phone_measures import _DIGITS, _HOST, _VALUE, _amount, spoken_integer


@dataclass(frozen=True, slots=True)
class Term:
    """词元的语法角色、口径和在连续转写中的左右边界。"""

    kind: str
    value: object
    start: int
    end: int


# 只对应单一语义。先识别最长术语，避免把“外接电源”拆成设备或把“机子”当成另一个主语。
_EQUIVALENT = {
    "单位用": "换算成 都换算成 统一换成 换成 折算成", "从": "自打 打从 自从", "到现在": "到今天 到此刻 到目前为止 至今",
    "开机": "开起来 运行起来 开始运行 连续跑了 运行时间", "上次": "上回 最近一次 那会儿", "小时": "钟头",
    "已用": "吃 吃了 存满 吃掉 用去 耗掉 用出去 花掉 花了 消耗掉", "使用率": "繁忙程度 忙碌程度 已用百分数",
    "空闲": "闲着 空闲的", "可用": "还能用 还能匀出 还能拨出 还可以用 能用的 可以用 余下的 能存 还能存 还能放",
    "总量": "整块 总共装了 总共装", "占": "占到 能占", "超过": "超", "达到": "用到 够到 达到了",
    "启动盘": "启动卷 系统卷 启动数据盘", "时间": "机器时间 时刻", "几天": "多少天",
    "放得下": "塞得进 能塞进 能装进 能装得下 能存进去", "充电": "充 在充 充着 充进去",
    "电池供电": "耗自己的电池 靠电池 靠电池供电 用电池供电 吃电池的电 用电池 在耗电池",
    "供电": "外接供电 接上电源 接电 插电", "电量": "电池剩的 电池剩余",
    "物理核心": "物理核 物理内核", "循环次数": "循环数 累计循环 电池循环", "连接着": "连着网 联着 已经连上 连好了",
    "开着没": "开的 开着的 关着的 关的", "还是": "或者", "在": "调在",
    "和": "同 以及 顺带 接着说说 另外再", "哪个": "哪项 哪一个", "几个": "能数出几个 几颗 几回",
    "多少": "多少个 多大个 多高了", "多久": "多少时间 多久了 多久啦", "高": "高点 更高些 更大 比较大 大一些",
    "怎么样": "啥状态 啥颜色", "显示": "设的 识别出 检测到", "外接显示器": "外接屏幕 外接屏",
}
_ALIASES = {alias: name for name, aliases in _EQUIVALENT.items() for alias in aliases.split()}
# 这些词没有提问、许可、指标或数值语义。不得忽略未列明文字。
_FILL = set((
    "这一刻 此时此刻 这边 这儿 我这儿 这里 我这里 我这边 现在就是 就是 那个 哎 嗯 你替我 您 您好 劳烦 按照 照 来着 "
    "快 差 那部分 这部分 的地方 相比 同时 记录的 数据 所装 指的是 它 它的 跟你对话的 真 "
    "我就 我只 就想 我得 我指的是 眼下 现下 这么 那么 大概的量 实际数 "
    "点儿 来 折合 加起来 算起来 算起 手上 手里 手边 分开念 各自 两个数字 一声 "
    "实际的 实际上 单纯 累计 里头 里面 里的 上的 在跑 目前的 整个 占到整个盘的 就成"
).split())
# 叠词、趋向和量词独立于指标位置，“瞄一眼”和“瞄瞄”都表示要求看一次。
_VERB = re.compile(r"([瞧瞄瞅看读念查讲报说])(?:一?\1|一?眼|一?下|一声|个数|出来的?)|确认下|检查一下|讲个|给个数|算一下")
_DEICTIC = re.compile(r"[这那]一?[个颗块片根]")
_NUMBER = re.compile(_DIGITS)
_SITUATION = re.compile(
    r"(?:我|我这里|我这边)(?:今天|这会儿|现在|正|在|又|已经|得|要|刚|马上|先|想|把|准备|刚刚|等会){0,5}"
    r"(?:(?:记|填|整理了?|统计|抄|盯着|核对|对)(?:一轮|一下|一份|个)?(?:日子|表格?|秒表|时间|日期|文件|信息|运行时长|环境|配置)"
    r"|(?:项目)?(?:编译|渲染|剪片|开会|出差|出(?:一趟)?门|开工|接上线|整理文件)"
    r"|都?把?(?:日期|日子|时间)(?:过混|弄混|记错)|(?:担心|怕)(?:突然)?(?:出声|太响|卡顿|开多))"
    r"(?:起来|完|好|有一会儿?|之前|前|了|呢|啦){0,3}|(?:怕|担心)(?:卡顿|太响|开多)了|省得我(?:自己|戴眼镜)(?:看|读)")
_WATCH = re.compile(
    r"(?:我|我这边|我的)?(?:手表|闹钟|墙上的钟|挂钟|钟表|时钟)(?:好像|看着|似乎|可能)?"
    r"(?:走得?|有点|有些)?(?:不准|快|慢|停)(?:了|啦)?")
_SOURCE = re.compile(r"本机|电脑|笔记本|计算机|主机|mac(?!os)|机器|机子|这[台部]本|系统时钟")
_MARKS = re.compile(r"[\s,。;、!?]+")


def words(lexicon):
    """从现行只读词表建立一次最长匹配索引，别名必须能回到既有词义。"""
    if not _EQUIVALENT.keys() <= lexicon.keys():
        raise ValueError("缺少本机读数的标准词义")
    values = lexicon.keys() | _ALIASES.keys() | _FILL | {"这台本", "这部本", "这台本子", "报时", "报个时"}
    return re.compile("|".join(map(re.escape, sorted(values, key=lambda w: (-len(w), w)))))


def surface(text):
    """去停顿前先查数字边界。手表快慢仅作对表缘由，不准把别的设备作为查询对象。"""
    key = unicodedata.normalize("NFKC", text).lower().replace("苹果本", "苹果电脑")
    if not _SOURCE.search(key) or re.search(r"[\d零一二两三四五六七八九十百][\s,。;、!?]+[\d零一二两三四五六七八九十百]", key):
        return "", False
    key = _MARKS.sub("", key).replace("机子", "机器")
    key = re.sub(r"(?<=mac)电脑", "", key)
    key = re.sub(r"(电脑|本机|mac)那(?=内存|硬盘|磁盘|数据盘)", r"\1的", key)
    key = re.sub(r"(?<=开机)那天(?=几月|几号|是几)", "的", key)
    key = re.sub(r"(?<=还剩)几格(?!电)", "几格电", key)
    key = re.sub(r"(?<=日期)还有(?=(?:当前|现在|系统)?时间)", "和", key)
    key = re.sub(r"(?<=几点了)按它的(?:系统)?时间(?:说|报|念)$", "", key)
    # 一整小时与一小时同义。只去掉紧邻单位的“整”，不把间断数字拼接成数量。
    key = re.sub(r"(?<=[零一二两三四五六七八九十0-9个])整(?=小时|分钟|天)", "", key)
    key = re.sub(r"半夜(?:(?:十二|12|零|0)点(?:整|钟)?)?(?=还|有|差|[吗没呢]|$)", "午夜", key)
    key = re.sub(r"(?<=过了)整点(?=(?:几|多少)分钟)", "本小时", key)
    clock = False
    for reason in (_WATCH, _SITUATION):
        for m in reason.finditer(key):
            if not m.start() or m.end() == len(key):
                key = key[m.end():] if not m.start() else key[:m.start()]
                clock |= reason is _WATCH
                break
    return key, clock


def tokenize(key, lexicon, form, moment, moment_value):
    """从左到右核对全部词。数值在别名之前单独识别，不能拆掉未知成分后重新拼装。"""
    result, pos = [], 0
    while pos < len(key):
        if match := _HOST.match(key, pos):
            kind, word = "host", ""
        elif match := _VALUE.match(key, pos):
            if not (word := _amount(match)):
                return ()
            kind = "value"
        elif match := moment.match(key, pos):
            if not (word := moment_value(match)):
                return ()
            kind = "instant"
        elif match := _VERB.match(key, pos):
            kind, word = "ask", "看看"
        elif match := _DEICTIC.match(key, pos):
            kind, word = "filler", match[0]
        elif match := form.match(key, pos):
            word = _ALIASES.get(match[0], match[0])
            if word in ("这台本", "这部本", "这台本子"):
                kind, word = "host", ""
            elif word in ("报时", "报个时"):
                result.append(Term("ask", "告诉我", pos, match.end() - 1))
                kind, word, pos = "clock", "时间", match.end() - 1
            elif word == "系统时钟":
                kind = "clock_source"
            else:
                kind = "filler" if word == "算" else lexicon.get(word, "filler")
        elif match := _NUMBER.match(key, pos):
            kind, word = "number", spoken_integer(match[0])
        else:
            return ()
        result.append(Term(kind, word, pos, match.end()))
        pos = match.end()
    return tuple(result)


def _condition(key, terms):
    """只有原文中相邻的问句和有界比较才能补足口语单位。不从别处借用指标。"""
    roles = {t.kind for t in terms}
    if "number" in roles:
        # 只有“电量到多少了没”这一类电量问句允许省略百分号。充电、容量和健康度均不能借用。
        allowed = {"host", "soft", "polite", "ask", "tail", "battery", "yes", "end", "now", "number",
                   "free", "min", "high", "low", "cmp", "filler"}
        if not (roles <= allowed and roles & {"yes", "end"} and any(t.value == "电量" for t in terms)
                and all(t.value in {"电量", "电池", "剩余电量"} for t in terms if t.kind == "battery")):
            return ()
        places = [i for i, t in enumerate(terms) if t.kind == "number"]
        at = places[0]
        if len(places) != 1 or not at or not 0 <= terms[at].value <= 100:
            return ()
        if terms[at - 1].value not in {"到", "到了", "超过", "达到", "低于"}:
            return ()
        pairs = [(t.kind, t.value) for t in terms]
        if terms[at - 1].value in {"到", "到了"}:
            pairs[at - 1] = ("min", "达到")
        pairs[at] = ("value", (terms[at].value, "%"))
    else:
        pairs = [(t.kind, t.value) for t in terms]
        if "value" in roles and roles & {"yes", "end"}:
            for i, t in enumerate(terms[:-1]):
                if terms[i + 1].kind != "value":
                    continue
                if t.value in {"到", "到了"} and roles & {"memory", "battery", "disk", "system_disk", "cpu"}:
                    pairs[i] = ("min", "达到")
                elif "memory" in roles and t.value == "可用" and key[t.start:t.end].startswith("还能"):
                    # “还能匀出…吗”要求判断能否达到。匹配只跨当前量词，不借另一处的数字。
                    pairs.insert(i + 1, ("min", "达到"))
                break
    return tuple(pair for pair in pairs if pair[0] != "filler")


def bind(key, terms, ask):
    """同一指标的别名依原文先后组合，只有明确共用谓词时才允许两项读数共用一个条件。"""
    pairs = list(_condition(key, terms))
    if not pairs or not (ask.search(key) or ("ask", "看看") in pairs
                         or any(k == "value" for k, _ in pairs) and ("yes", "没") in pairs
                         or key.endswith("不") and any(k == "value" for k, w in pairs)):
        return ()
    roles, labels = zip(*pairs)
    tags, names = set(roles), set(labels)
    if key.endswith("不") and not tags & {"number", "value", "fits"}:
        return ()
    if "如何" in names and "ask" in roles[labels.index("如何") + 1:]:
        return ()
    if "clock_source" in tags:
        clock = ("soft", "本地") if tags & {"weekday", "calendar"} else ("clock", "系统时钟")
        pairs = [clock if k == "clock_source" else (k, w) for k, w in pairs]
        if "host" not in tags:
            pairs.insert(0, ("host", ""))
    if "process_count" in tags and "跑了" in names and names & {"多少", "几个"}:
        pairs = [p for p in pairs if p[1] != "跑了"]
    if {"space", "fits", "file", "value"} <= tags and not tags & {"memory", "disk", "system_disk"}:
        pairs.insert(0, ("disk", "数据盘"))
    if "instant" in tags:
        pairs = [("cmp", "到") if w == "过了" else (k, w) for k, w in pairs]
    if "boot" in tags and "instant" not in tags:
        pairs = [("since", "从") if w == "离" else (k, w) for k, w in pairs]
    if {"cpu", "memory"} <= tags and "join" not in tags and {"各", "分别"} & names:
        pos = [i for i, (k, w) in enumerate(pairs) if k in {"cpu", "memory"}]
        if len(pos) == 2 and pos[1] == pos[0] + 1:
            pairs.insert(pos[1], ("join", "和"))
    # “现在几成了，我这台电脑的”可后置唯一所属主机；不消费其他词尾。
    if roles[-2:] == ("host", "soft") and labels[-1] == "的" and roles.count("host") == 1:
        pairs.pop()
    if labels[-1] == "说" and len(pairs) > 2 and labels[-2] == "跟我":
        pairs[-1] = ("ask", "说一下")
    if "units" in tags:
        index = next(i for i, (k, _) in enumerate(pairs) if k == "units")
        if all(k in {"ask", "tail", "soft", "polite"} for k, w in pairs[index + 2:]):
            pairs = pairs[:index + 2]
    return tuple(pairs)
