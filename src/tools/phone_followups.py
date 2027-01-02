"""仅承接最近一次已受理的天气或本机读数。这里不选择工具、不访问设备、不记录对话。"""

from dataclasses import dataclass
from datetime import datetime, time, timedelta
import re
from zoneinfo import ZoneInfo

from . import phone_weather as weather
from .phone_measures import ZONE_CLAUSE
from .phone_readings import percentage_limit
from .phone_status import Sample
from .search_query import normalized_query


@dataclass(frozen=True, repr=False)
class Recent:
    """一个连接只留一个短时语境。地点须来自已授权的公开预报，指标只存归一值。"""

    until: float
    question: str
    job: str = ""
    field: str = ""
    sample: Sample | None = None
    other: str = ""
    other_job: str = ""


@dataclass(frozen=True, repr=False)
class Continuation:
    """只把重新构造的有限问句送回正常计划器，不从知识模型接收补全或授权。"""

    question: str
    recent: Recent
    mode: str = ""


_FRAGMENT = re.compile(r"^[a-zA-Z0-9一-龥，,。？?！!、：:~％% \-]{1,44}$")
_SHIFT = re.compile(r"^(?:那么?|还有|再(?:给我)?(?:查查|看看|看一下|查一下)|改成|改到|换成|换到|换个城市查|再问下|再问一下),?")
_STATUS = {
    "cpu": "查看本机CPU占用率", "memory": "查看本机可用内存", "battery": "本机电量还剩多少",
    "disk": "查看本机硬盘空间", "boot": "本机开机多久了", "all": "查看本机系统状态", "time": "现在几点",
    "os_version": "本机系统版本是多少", "battery_cycles": "本机电池循环多少次",
    "swap": "本机交换空间用了多少", "low_power": "本机现在开没开低电量模式",
    "thermal": "本机热状态如何", "pressure": "本机内存压力怎么样",
    "chip": "本机用的是什么芯片", "cpu_cores": "本机有几个CPU核心",
    "muted": "本机现在是不是静音", "external_display": "本机现在有没有接着外置显示器",
    "battery_health": "本机电池健康度怎么样", "process_count": "本机现在有几个进程",
    "active_displays": "本机有几个活动显示器", "volume": "本机输出音量是多少",
    "core_types": "本机性能核和能效核各有几个", "model_id": "本机机型标识符是什么",
    "wifi": "本机连着无线网吗", "bluetooth": "本机蓝牙开没开",
    "battery_elapsed": "电脑拔掉电源后用了多久",
    "wifi_power": "查一下本机无线网络电源开关状态", "model_family": "查一下本机通用机型名称",
    "brightness": "本机内建屏幕亮度是多少",
    "os_build": "查一下本机系统构建号", "screen_pixels": "查一下本机内建屏当前模式像素尺寸",
    "builtin_input": "查一下本机默认声音输入是否内建", "builtin_output": "查一下本机默认声音输出是否内建",
    "battery_full": "查一下本机电池是否充满",
}
_SUBJECT = {
    "cpu": "cpu", "处理器": "cpu", "内存": "memory", "运行内存": "memory", "ram": "memory",
    "电量": "battery", "电池": "battery", "磁盘": "disk", "硬盘": "disk", "系统盘": "disk",
    "开机时间": "boot", "开机时长": "boot", "时间": "time", "时钟": "time",
}
_CHANGE = re.compile(
    r"(?:(?:现在|这会儿?)?(?:跟|和|比)(?:刚才|之前|上次|刚刚|前一次)(?:相比|比起?来?)?)?"
    r"(?:有(?:没有)?变化|变了多少|差(?:了)?多少|相差多少|变多了还是变少了|多了还是少了|高了还是低了|"
    r"(?:多|少|升高|降低|涨|降|高|低|掉|减少|增加)了?(?:多少|几点|几个百分点)|"
    r"有什么变化|变化(?:了)?多少|(?:变|更)?(?:高|低|多|少)了(?:吗|没)|怎么样)"
)


def weather_context(original, job, now, previous=None):
    """只保留完整预报请求中的城市、时段和天气要素。跨当地午夜即失效，时区读取在任务线程内。"""
    parsed = weather._parse(original)
    if not parsed or parsed.place in weather._NEAR or parsed.place in weather._REGIONS:
        return None
    places = weather._names(parsed.place)
    if not 1 <= len(places) <= 3 or not all(p in weather._CITIES and p not in weather._AMBIGUOUS for p in places):
        return None
    now_utc = weather._now()
    until = now + 45
    for name in places:
        try:
            zone = ZoneInfo(weather._CITIES[name].zone)
        except (KeyError, ValueError, OSError):
            return None
        tomorrow = now_utc.astimezone(zone).date() + timedelta(days=1)
        midnight = datetime.combine(tomorrow, time.min, zone)
        until = min(until, now + midnight.timestamp() - now_utc.timestamp())
    question = parsed.place + parsed.when + parsed.slot + parsed.topic
    if not weather.weather_request(question):
        return None
    # 仅“换到另一座城市”建立临时比较对。独立新问不会与上次城市自动配对。
    if previous and len(places) == 1 and (old := weather._parse(previous.question)):
        if old.place in weather._CITIES and weather._CITIES[old.place] != weather._CITIES[places[0]]:
            return Recent(min(until, previous.until), question, job=job, other=old.place, other_job=previous.job)
    return Recent(until, question, job=job)


def status_context(fields, text, sample, now):
    """仅复测上一项明确读数。问占用与问可用是不同口径，不能沿用上一轮用户的任意后缀。"""
    if len(fields) != 1:
        # 多指标后只接受明确点名下一项，含混的“现在呢”不能从局部读数升级成系统总览。
        return Recent(now + 45, "", field="multi")
    field = fields[0]
    question = _STATUS.get(field, "")
    if field == "all" and re.search("慢|卡", text):
        question = "这台电脑为什么这么慢"
    if field == "cpu" and re.search("空闲|余量|还剩|富余", text):
        question = "查看本机CPU空闲"
    if field == "cpu_cores" and "逻辑" in text:
        question = "本机有几个CPU逻辑核心"
    if field == "swap" and sample and sample.label == "已分配交换空间可用":
        question = "本机交换空间还剩多少"
    if field == "thermal" and re.search("警告|提示|告警|警报|降频|限频|性能限制", text):
        question = "本机有没有过热警告"
    if field == "time" and "秒" in text:
        question = "现在几点几分几秒"
    if field == "battery" and re.search("多久|多长时间|几个?小时|多少(?:个?小时|分钟)", text):
        # 估计剩余时间不能跟电量百分比相减。“现在呢”要重新询问同样的时长。
        question = "这台电脑还要多久充满" if "充" in text else "这台电脑还能用多久"
        sample = None
    elif field == "battery" and re.search("供电|电源|充电器", text):
        question, sample = "这台电脑接上电源了吗", None
    elif field == "battery" and re.search("在充|充上|充电", text):
        question, sample = "这台电脑还在充电吗", None
    if field == "disk" and sample:
        if sample.percent:
            question = "本机硬盘可用比例是多少" if "可用" in sample.label else "本机硬盘占用率是多少"
        elif sample.label.endswith("已用"):
            question = "本机硬盘用了多少"
        elif sample.label.endswith("总容量"):
            question = "本机硬盘总容量有多大"
        if sample.label.startswith("系统数据卷"):
            question = question.replace("硬盘", "系统盘")
    if field == "memory":
        if sample and sample.label == "物理内存总量":
            question = "本机内存总量"
        elif (sample and sample.percent) or re.search("占用率|使用率|百分之|占比|用了几成", text):
            question = "查看本机内存占用率"
        elif re.search("占用|用量|已用|用了|占了|使用情况|用掉|用到|占掉", text):
            question = "本机内存用了多少"
        elif "空闲" in text:
            question = "查看本机空闲内存"
    # 限定口径优先于同类默认项。容量、提示状态与时区偏移都没有可用于比较的连续采样。
    if field == "time" and "时区" in text:
        question, sample = "查一下" + ZONE_CLAUSE, None
    elif field == "time" and re.search("日期|几号|星期几|周几|礼拜几", text) and not re.search("时间|几点|几秒", text):
        question, sample = "查一下本机日期", None
    if field == "boot" and "开机日期" in text:
        question, sample = "查一下本机开机日期", None
    if field == "battery_cycles" and (match := re.fullmatch(r"查一下本机电池循环次数是否达到([1-9][0-9]{0,4})次", text)):
        question, sample = f"查一下本机电池循环次数是否达到{int(match[1])}次", None
    if field == "disk" and (match := re.fullmatch(r"查一下本机(系统|数据)盘总容量按(GB|GIB)", text)):
        question, sample = f"查一下本机{match[1]}盘总容量按{match[2]}", None
    if field == "disk" and "内置硬盘总容量" in text:
        question, sample = "查一下本机内置硬盘总容量", None
    if field == "battery_health" and "正常" in text:
        question, sample = "查一下本机电池健康状态正常吗", None
    from .phone_quantity import detail_field
    if text.startswith("查一下本机") and detail_field(text.removeprefix("查一下本机")) == field:
        # 只保留复核过的封闭口径，下次“现在呢”不能把一项换成另一项或改变单位。
        question = text
    return Recent(now + 45, question, field=field, sample=sample) if question else None


def _system(recent, key, marked):
    """只识别明确承接语，不把‘多少钱、哪个、怎么用’等跨领域省略句误签成本机读取。"""
    field = recent.field
    topic = re.sub(r"(?:来着|呢|啊|呀){1,2}$", "", key)
    if marked and topic in _SUBJECT:
        if topic == "系统盘":
            return Continuation("查看本机系统盘空间", recent)
        return Continuation(_STATUS[_SUBJECT[topic]], recent)
    if field == "time" and topic.removesuffix("了") in {"星期几", "礼拜几", "周几", "几号", "几月几日", "日期", "哪一年"}:
        return Continuation("今天" + topic.removesuffix("了"), recent)
    if field in {"battery", "memory", "cpu", "disk"} and recent.sample and recent.sample.percent:
        base, limit = percentage_limit(key)
        if not base and limit is not None:
            # 用户省去主语追问阈值时，必须有同口径的百分比历史，不把可用 G 数解释成占用率。
            return Continuation(recent.question + key, recent)
    if re.fullmatch(r"为什么这么(?:卡|慢)|怎么这么(?:卡|慢)|怎么突然(?:卡|慢)了", topic):
        return Continuation("这台电脑为什么这么慢", recent)
    if field in {"battery", "memory", "cpu", "disk", "volume", "battery_health", "swap"}:
        if re.fullmatch(r"(?:刚才|刚刚|上次)(?:的读数)?(?:是|有|还剩|还剩下)?多少(?:来着)?", topic):
            return Continuation(recent.question, recent, "previous")
        if _CHANGE.fullmatch(topic) and topic != "怎么样":
            return Continuation(recent.question, recent, "compare")
    if recent.question and re.fullmatch(r"(?:再|重新)(?:测|查|读|看)(?:一下|下|一遍|一次)|现在呢|这会儿?呢", key):
        return Continuation(recent.question, recent, "compare" if recent.sample else "")
    if field in {"battery", "battery_full"}:
        # 询问时长后改问百分比必须重新读取。保留“插上电源”和“正在充电”的区别。
        power = re.sub(r"^(?:现在|这会儿?|目前|此刻)", "", topic)
        if re.fullmatch(r"(?:电池)?(?:已(?:经)?|有没有|是否|是不是)?充满电?了?(?:没(?:有)?|吗|么|嘛)", power):
            return Continuation(_STATUS["battery_full"], recent)
        if re.fullmatch(r"(?:还剩下?|还有|剩下?|有|是|剩余)?(?:百分之(?:几|多少)|几成电?|几格电?|多少个百分点|多少电量?)了?", power):
            return Continuation(_STATUS["battery"], recent)
        charging = re.fullmatch(r"(?:还|已经)?(?:是不是|是否|有没有|有没|有|是)?(?:还|已经)?(?:在|正在|正)?"
                                r"(?:充电(?:中)?|充着|充上|充)了?(?:没(?:有)?|吗|么|嘛)?", power)
        if ((charging and (marked or re.search(r"没|吗|么|嘛|是否|是不是", power)))
                or re.fullmatch(r"充电状态(?:怎么样|如何)?", power)):
            return Continuation("这台电脑还在充电吗", recent)
        if re.fullmatch(r"(?:电源|充电器)?(?:还|已经)?(?:接|插|连)(?:上|着|好|通)了?(?:没(?:有)?|吗|么|嘛)", power):
            return Continuation("这台电脑接上电源了吗", recent)
    if field == "battery" and re.fullmatch(r"(?:还|大概)?(?:能|可以|要|需要)?(?:用|撑|坚持|续航|充电?)?"
                                           r"(?:多久|多长时间|几个?小时|多少(?:个?小时|分钟))(?:能|才能)?(?:充满)?", topic):
        return Continuation("这台电脑还要多久充满" if "充" in topic else "这台电脑还能用多久", recent)
    # 追问不同口径也要保留前一轮的磁盘。只有明确指定另一块盘才切换。
    drive = "系统盘" if "系统盘" in recent.question else "硬盘"
    if field == "disk" and re.fullmatch(r"总容量|一共多大|总共多少个?g|容量有多大", topic):
        return Continuation("本机" + drive + "总容量有多大", recent)
    if field in {"battery", "memory", "cpu", "disk"} and re.fullmatch(
            r"(?:还剩|剩下|剩|还有|还可用|空闲)(?:了)?多少(?:个?g|百分比)?|剩余(?:的)?|可用的?", topic):
        if field == "disk":
            return Continuation("本机" + drive + ("可用比例是多少" if "百分比" in topic else "还剩多少"), recent)
        return Continuation("查看本机CPU空闲" if field == "cpu" else _STATUS[field], recent)
    if field in {"cpu", "memory", "disk"} and re.fullmatch(r"(?:占用|用了?|用掉|占)(?:了)?多少|已用的?|占用率", topic):
        value = {"cpu": "CPU占用率", "disk": drive + ("占用率是多少" if "率" in topic else "用了多少"),
                 "memory": "内存占用率" if "率" in topic else "内存用了多少"}[field]
        return Continuation("查看本机" + value, recent)
    return None


def _weather(recent, key, marked):
    """只允许明确替换时间、城市及天气要素，‘我这里’始终补问地点，不推测用户位置。"""
    old = weather._parse(recent.question)
    if not old:
        return None
    key = re.sub(r"^还(?=需不需要|要不要|用不用|需要|用|要)", "", key)
    key = re.sub(r"^(?:两地|两边|这?两个地方|这?两(?:座|个)城市)(?=哪|谁)", "", key)
    key = {"风呢": "风大吗", "风力呢": "风力几级", "气温呢": "气温多少", "温度呢": "温度多少",
           "降水概率呢": "降水概率是多少", "下雨概率呢": "下雨概率是多少", "雨呢": "会下雨吗"}.get(key, key)
    topic = weather._PAIR.search(key) or weather._QUESTION.search(key) or weather._ADVICE.search(key)
    if not topic and not marked:
        return None
    prefix = key[:topic.start()] if topic else key.removesuffix("呢").removesuffix("的")
    if (old.slot and re.fullmatch(r"到" + weather._CLOCK_POINT, prefix)
            and re.fullmatch(r"\d{1,2}点", old.slot)):
        prefix = old.slot + prefix
    parts = weather._period(prefix.strip("的,"), previous=old)
    if parts is None:
        return None
    place, day, slot = parts
    compare = bool(topic and weather._PAIR.fullmatch(topic[0]) and len(weather._names(place)) == 2
                   and all(name in weather._CITIES and name not in weather._AMBIGUOUS for name in weather._names(place)))
    if place and place not in weather._NEAR and not compare and (
            place not in weather._CITIES or place in weather._AMBIGUOUS):
        return None
    if not (place or day or slot or topic):
        return None
    if topic and (weather._STATEMENT.fullmatch(topic[0]) or not marked and topic[0] in {"气温", "温度"}):
        return None
    when = day or old.when
    hours = slot or ("" if day and topic or day in {"现在", "当前", "此刻", "此时"} else old.slot)
    if slot and not day and old.when in {"现在", "当前", "此刻", "此时"}:
        when = "今天"
    question = topic[0] if topic else old.topic
    if weather._PAIR.fullmatch(question) and place and not compare:
        question = "天气怎么样"
    elif weather._PAIR.fullmatch(question) and not place and recent.other and not re.search("哪一?天", question):
        place = recent.other + "和" + old.place
    result = (place or old.place) + when + hours + question
    if place and place in weather._NEAR and weather.weather_request(result) == ("weather_city",):
        # “我这儿呢”仅承接日期和天气问题，主动去掉旧地名，等待用户给出新的地点。
        return Continuation(result, recent, "location")
    if weather.weather_request(result) == ("web", result):
        return Continuation(result, recent)
    return None


def followup(recent, text):
    """热路径仅作有界的完整口语匹配，引用、隐私片段、否定、画面与复合操作都不能借用历史授权。"""
    if not isinstance(text, str) or not _FRAGMENT.fullmatch(text):
        return None
    key = normalized_query(text).translate(weather._SIMPLIFIED).replace(" ", "").lower()
    marked = bool((_SHIFT.match(key) and not key.startswith(("那", "还有"))) or key.endswith("呢")
                  or text.rstrip().endswith(("?", "？")))
    if key.removesuffix("呢") not in weather._CITIES:
        key = _SHIFT.sub("", key, count=1)
    if not key:
        return None
    return _weather(recent, key, marked) if recent.job else _system(recent, key, marked)
