"""手机天气问答。地点、时间和发给预报服务的参数均在本机确定。"""

import asyncio
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import re
from zoneinfo import ZoneInfo

from .phone_regions import load_regions
from .phone_weather_detail import DETAIL_TOPIC, FREEZING, RAIN_END, RAIN_RANK, TEMP_RANK, detail_answer
from .phone_weather_fields import CLOUD_SHARE, cloud_tenths
from .phone_weather_language import (OVERRIDE_MARKER, REPLACEMENT, RETRACTION, TRANSFER, isolated_request,
                                     spoken_conditions, spoken_periods)
from .phone_weather_slots import FORECAST_SUFFIX, Slots, parse_slots
from . import phone_weather_current
from .province_forecast import PROVINCES
from .search_query import ACTION, PREFIX, normalized_query
from .weather_places import REGIONS, WORLD


_UNAVAILABLE = "这次没拿到对应日期的有效预报，请稍后再查。"
_FILE_UNAVAILABLE = "这次没拿到对应日期的有效预报，文件没有生成。"
_NEW_DAY = "查询期间当地日期已改变，需要重新指定预报日期。"
_FILE_NEW_DAY = "查询期间当地日期已改变，文件没有生成。请重新指定预报日期。"
FORECAST_FAILURES = frozenset((_UNAVAILABLE, _FILE_UNAVAILABLE, _NEW_DAY, _FILE_NEW_DAY))


@dataclass(frozen=True)
class WeatherReply:
    """语音短句不含链接；精确请求、署名和取数时间供本机任务详情核查。"""

    answer: str
    sources: tuple[str, ...] = ()
    status: str = "completed"
    retrieved_at: str = ""
    attribution: str = ""
    dates: tuple[str, ...] = ()
    day_changed: bool = False


@dataclass(frozen=True)
class City:
    """预先核对的城市或行政区代表点；不使用 GPS、IP 定位或任意输入的坐标。"""

    name: str
    lat: float
    lon: float
    zone: str = "Asia/Shanghai"


@dataclass(frozen=True)
class _Request:
    """仅代表用户在这一句中明确指定的地名、时段和问题。"""

    query: str
    place: str
    when: str
    slot: str
    topic: str
    calculation: Slots | None = None


# 同一地点的全称、简称共用坐标，不用模糊匹配，也不从语音识别结果猜同音字。
_PROVINCES = {re.sub(r"省$|(?:壮族|回族|维吾尔)?自治区$", "", name): name for name in PROVINCES}
_PROVINCES["台湾"] = "台湾省"
_REGIONS = {key: short for short, full in _PROVINCES.items() for key in (short, full)}


def _aliases():
    """索引合法的省市组合，避免将“海南州”或“河南河北”拆成省名。"""
    aliases = {}
    for region, points in REGIONS.items():
        for name, point in points.items():
            city = City(name, *point)
            parents = ("", region, _PROVINCES.get(region, region + "市")) if name != region or region in _PROVINCES else ("",)
            for parent in parents:
                for suffix in ("", "市"):
                    aliases[parent + name + suffix] = city
    for name, (lat, lon, zone, country) in WORLD.items():
        for prefix in ("", country):
            aliases[prefix + name] = aliases[prefix + name + "市"] = City(name, lat, lon, zone)
    for alias, name in (("香港特别行政区", "香港"), ("澳门特别行政区", "澳门"), ("三藩市", "旧金山"),
                        ("澳洲悉尼", "悉尼"), ("重庆市万州区", "万州")):
        aliases[alias] = aliases[name]
    return aliases


_CITIES = _aliases()
_AMBIGUOUS = {
    "吉林": "你想查吉林市，还是吉林省几个城市的天气？",
    "朝阳": "你指的是辽宁朝阳市，还是某个城市的朝阳区？",
    "朝阳区": "你指的是北京还是长春的朝阳区？",
    "海南州": "你想查青海海南州的哪个城市？",
    "青海海南州": "你想查青海海南州的哪个城市？",
}
_DISTRICTS = load_regions(City, _CITIES.keys() | _AMBIGUOUS.keys() | _REGIONS.keys())
_CITIES.update(_DISTRICTS.points)
_NEAR = {"", "我这里", "我这儿", "我这边", "这边", "这里", "这儿", "我这", "本地", "当地", "附近", "外面",
         "所在城市", "我所在的城市", "当前位置", "我现在的位置", "我现在这个地方", "我所在的地方"}
_SEPARATOR = re.compile(r"和|跟|与|还有|以及|、|,")
_PREFIX = re.compile(
    r"^" + PREFIX + r"(?:请问|问一下|问问|问|你?能不能|你?可以|你?能(?!见度)|我?想(?:知道|听听|听|看看|了解|问一下|问问|问)|你知道|告诉我|"
    r"你?(?:帮我|给我|替我|帮忙|帮着)|请你|麻烦你|麻烦|再(?=请你|帮我|查|看|报)|"
    r"(?:在)?(?:互联)?网上|上网|联网|在线|你?(?:看一下|看一看|看下|看看|看|查一查|查查|搜一搜|搜搜|"
    r"(?:播报|报|说|念|读|瞧|瞅)(?:一?下|一遍)|说说|播报|查个|查(?=下(?:周|星期|礼拜))|" + ACTION + r")){0,5}",
    re.I,
)
_TEMPERATURE = r"(?:室外)?(?:气温|温度)"
_ESTIMATE = r"(?:大约|大概|预计|估计|可能)?(?:会|能|可以)?"
_QUESTION = re.compile(
    r"(?:天气(?:预报|情况|状况|预报情况)?(?:怎么样|如何|怎样|是什么|好不好|咋样|好吗|情况如何|会怎么样|咋样了)?|"
    rf"{DETAIL_TOPIC}|{CLOUD_SHARE}|"
    r"(?:天气|气温)?(?:会不会|会|要|有没有|是否会|是不是会)?(?:降温|升温|变冷|变热|回暖|降低|升高)(?:吗|么|了|多少度?)?|"
    r"(?:最高|最低)(?:气温|温度|温)?(?:和|跟|与|以及|、|,)?(?:最高|最低)(?:气温|温度|温)?"
    r"(?:分别|各自|各)?(?:是|有|为|会有|能到)?(?:多少度?|几度)|"
    # “多高”也能问建筑高度，必须和气温词连用。升到与降到的方向不能互换。
    rf"(?:最高(?:气温|温度|温)|{_TEMPERATURE}(?:最高)?){_ESTIMATE}(?:(?:有|是|到|达到|升到)?多高|升到(?:几度|多少度))|"
    rf"(?:最低(?:气温|温度|温)|{_TEMPERATURE}(?:最低)?){_ESTIMATE}(?:(?:有|是|到|达到|降到)?多低|降到(?:几度|多少度))|"
    rf"(?:天气|外面)?{_ESTIMATE}有?多[冷热]|"
    rf"(?:最高|最低){_ESTIMATE}(?:有|是|到|达到)?(?:几度|多少度)|"
    rf"(?:(?:最高|最低)(?:气温|温度|温)|{_TEMPERATURE}(?:最高|最低)?)"
    rf"(?:{_ESTIMATE}(?:有|是|为|到|达到)?(?:几度|多少度?)|高不高|低不低|怎么样|如何)?|"
    r"(?:气温|温度)?(?:有|是|大概|大约|会有|(?:能|会|可能)?(?:升到|降到|达到|暖到|冷到))?(?:几度|多少度)|"
    r"(?:天气|外面)?(?:会|是不是)?(?:冷不冷|热不热|冷吗|热吗)|"
    r"(?:出门|室外|外面|天气)?(?:到底)?(?:下不下(?:雨|雪)|"
    r"(?:会不会|会|要|是否会|是不是会|有没有|有|正在|(?<!现)在|还会)?(?:突然|又|还)?(?:下|降|有)?(?:雨|雪|降水)(?:吗|么|不|没有)?)|"
    r"(?:大概)?(?:几点|什么时候)(?:会|开始|会开始)?(?:下雨|下雪|有雨|降水)|"
    r"(?:是不是|会不会|会是|是)(?:阴天|晴天|雨天|多云|晴)(?:吗)?|"
    r"(?:下雨|降雨|降水|下雪)(?:的)?(?:概率|几率)(?:是|有)?(?:多少|多大|高吗)?|"
    r"(?:雨|雪|雨量|降雨量|降水量|降雪量)(?:大不大|多大|有多大|大吗|多吗|多少|是多少|有多少|怎么样)|"
    r"(?:风|风力|风速)(?:有多大|多大|多少|有多少|大不大|大吗|怎么样|如何|是多少|[是有]?几级|多少级|的?预报|情况|会有多大)|"
    r"(?:有|刮)?几级风|"
    r"刮不刮风|(?:会不会|有没有|是否会)(?:刮|有)?大?风|(?:会|有|会有)(?:刮)?大?风吗)"
    r"(?:呢|呀|啊|吧|吗|嘛)?$"
)
_CARRY = r"(?:带(?:上)?(?:一?把|个)?(?:雨)?伞|打伞|(?:穿|带)(?:上)?(?:一?件)?(?:雨衣|外套))"
_GEAR = re.compile("伞|雨衣")
_CLOTHES = re.compile("外套|穿什么|穿啥|怎么穿|穿厚|穿薄")
_ACTIVITY = (r"(?:(?:户外|室外|露天)?(?:跑步|跑个步|慢跑|晨跑|夜跑|运动|锻炼|散步|遛狗|骑行|骑(?:自行)?车|洗个?车|"
             r"(?:晾晒?|晒)(?:衣服|衣物|被子|被褥|床单|被单|被套)|晾晒|野餐)|户外活动)")
_ADVICE = re.compile(
    r"(?:(?:会不会|会|有)?(?:下|降)?雨吗?[,?。]?)?(?:天气(?:情况)?)?(?:我(?:要)?)?"
    r"(?:出门|出去|外出|通勤|上班|下班|上学|放学|赶车|去机场|去车站|回家)?(?:"
    rf"(?:要不要|需不需要|用不用|该不该|是否需要|要|需要|用|该|得){_CARRY}|[带打穿]不{_CARRY}|{_CARRY}(?:吗|么|不)|"
    r"(?:要不要|需不需要|用不用|该不该|要|需要|该|得)?穿(?:厚|薄)(?:一?点|一些|些)?(?:吗|么|不)|"
    r"(?:穿什么|穿啥|怎么穿)(?:衣服)?(?:合适|比较好|好)?|"
    rf"(?:(?:哪一?天|几点|什么时候)(?:最|更|比较)?)?(?:适不适合|适不适宜|能不能|可不可以|是否适合|适合|适宜|可以|能)(?:去|出去|出门|在)?{_ACTIVITY}|"
    rf"(?:去)?{_ACTIVITY}(?:合适吗|合不合适|适合吗|行吗|可以吗|怎么样))"
    r"(?:吗|么|呢|呀|啊|吧|嘛|不)?$"
)
_OUTDOOR = re.compile(_ACTIVITY)
_TRIP_SKY = re.compile(
    rf"(?:在)?(?:{_ACTIVITY}|出门|通勤|上班|下班|上学|放学|返程|回家)(?:时|的时候|途中|的?路上)?"
    r"(?:会不会|是否会|有没有|会|还会|要|下不下)(?:碰到|赶上|遇上|遇到)?(?:下|降|有)?(?:雨|雪|雨雪|降水)(?:吗|么|呢|呀)?$"
)
_ONE_DAY = r"(?:大后天|今天|明天|后天|今日|明日|后日|(?:这|下|本)?(?:周|星期|礼拜)[一二三四五六日天])"
_TWO_DAYS = re.compile(rf"{_ONE_DAY}和{_ONE_DAY}")
_ROLLING = re.compile(r"(?:未来|接下来)\d{1,2}小时")
_DAY = re.compile(
    rf"{_TWO_DAYS.pattern}|{_ROLLING.pattern}|今明两天|今明天|今天明天|明天后天|大后天|今天|明天|后天|今日|明日|后日|"
    r"此时|现在|当前|此刻|今晚|明晚|今早|明早|"
    r"(?:这|下|本)?(?:周|星期|礼拜)[一二三四五六日天末]|(?:本周|这周|下周)|"
    r"(?:未来|接下来)(?:\d{1,2}|[一二三四五六七两])天|(?:\d{4}年)?\d{1,2}月\d{1,2}[日号]|"
    r"(?<![\d月])(?:[12]\d|3[01]|[1-9])号(?!码)"
)
_DATE_SPAN = re.compile(rf"({_DAY.pattern})(?:至|到)({_DAY.pattern})")
_HOURS = {
    "": (0, 24), "白天": (6, 18), "凌晨": (0, 6), "早晨": (6, 9), "早上": (6, 9),
    "上午": (6, 12), "中午": (11, 14), "下午": (12, 18), "傍晚": (17, 20), "晚些时候": (0, 24),
    "晚上": (18, 24), "夜间": (18, 24),
}
SOLAR_SLOTS = {"日出前后": "早晨", "日落前后": "傍晚", "日落以后": "晚上"}
_SLOT = re.compile("|".join((*filter(None, _HOURS), *SOLAR_SLOTS)))
_COMPARE_DAYS = re.compile(
    rf"({_ONE_DAY})({_SLOT.pattern})?(?:和|跟|与|还是)({_ONE_DAY})({_SLOT.pattern})?(?:相比|比起来)?[,?]?"
    r"(?=(?:[\u4e00-\u9fff]{2,8})?哪(?:一|几)?天)"
)
_TRIP = (
    rf"(?:出差|出游|旅游|旅行|度假|办事|开会|玩|摆摊|露营|野餐|爬山|踏青|赶集|徒步|钓鱼|逛街|上班|通勤|"
    rf"(?:参加|举办|开|办)?(?:运动会|比赛|球赛|马拉松|音乐节|演出|演唱会|聚会|婚礼)|"
    rf"(?:拍(?:摄)?|看)(?:日出|日落|外景|风景|夜景)|出发|启程|中转|转车|下车|过夜|住(?:一|两|几)晚|{_ACTIVITY})"
)
_TRAVEL_PLAN = r"(?:打算|准备|计划|想|考虑|就要|要|得|会)"
_COMPANION = r"(?:带(?:着|上)?|跟|和)(?:家里人|家人|孩子|小朋友|朋友|同事|爸妈|父母)(?:一起)?"
_TRAVEL_HEAD = rf"(?:我们?|咱们)?(?:接下来|在)?{_TRAVEL_PLAN}?(?:{_COMPANION}|一起)?"
_DESTINATION = re.compile(
    rf"^{_TRAVEL_HEAD}(?P<period>(?:{_DAY.pattern})?(?:{_SLOT.pattern})?){_TRAVEL_HEAD}"
    rf"(?P<verb>去|前往|到达|到|飞往|飞|在|从)(?P<target>.{{3,}})$"
)
_TRAVEL_ACTIVITY = re.compile(rf"(?P<trip>{_TRIP})?了?[,。]?")
_ARRIVAL = re.compile(
    rf"{_TRAVEL_HEAD}(?:去|到|飞往)([\u4e00-\u9fff]{{2,12}}?)((?:得|需要|要不要|要)?(?:穿|带)(?:一?件)?"
    rf"(?:厚衣服|厚衣物|厚外套|厚衣裳|外套)[吗不么]?)[?。,]?"
    rf"(?:我|我们)?({_ONE_DAY})(?:到|抵达|到达)(?:那边)?[,。]?(?:想听|想知道|查查|帮我查一下)(?:当天|那天)的?(?:气温|温度|天气)(?:预报)?"
)
_CITY_AREA = re.compile(r"(.+?)(?:[东西南北]?(?:火车|高铁)?站|机场|码头|海边|海滨|湾(?:海边)?|沿海|市区)(?:附近|那边|一带)?")
_CLOCK_POINT = r"(?:凌晨|早上|早晨|上午|中午|下午|傍晚|晚上|夜里)?(?:\d{1,2}|[零一二两三四五六七八九十]{1,3})(?:点钟?|时)(?:整)?"
_SPAN = re.compile(rf"(?:从)?(?P<start>{_CLOCK_POINT})(?:[至到~\-](?P<next>次日)?(?P<end>{_CLOCK_POINT}))?(?:左右|前后)?")
_MINUTES = re.compile(r"(?:半|[一三]刻|[0-5]?\d分)(?:左右|前后)?")
_NEXT_DAY = {"": "明天", "今天": "明天", "今日": "明天", "明天": "后天", "明日": "后天", "后天": "大后天", "后日": "大后天"}
_PAIR = re.compile(r"(?:天气|气温|温度)?(?:哪个(?:地方|城市)?|哪边|哪儿|哪里|谁|哪一天|哪天)(?:天气|气温|温度)?"
                   r"(?:比较|更|最|会)?(?:冷|热|暖和?|凉快|高|低|容易下雨|可能下雨|风大|风更大|"
                   r"(?:下雨|降雨|降水)的?(?:概率|几率)(?:更)?(?:高|大))(?:一?点|一些|些)?(?:呢|吗|呀)?$")
_DIGITS = str.maketrans("一二三四五六七两", "12345672")
_SIMPLIFIED = str.maketrans("臺現溫傘會東廣門龍蘇寧瀋華慶灣區長風號幾陣帶適戶騎車曬動",
                           "台现温伞会东广门龙苏宁沈华庆湾区长风号几阵带适户骑车晒动")
_TREND = re.compile(r"降温|升温|变冷|变热|回暖|降低|升高")
_STATEMENT = re.compile(
    r"(?:天气|气温|温度|出门|室外|外面)?(?:会|要|有|在|正在|还会|会有|可能有|可能会|能)?"
    r"(?:(?:下|降)?(?:雨|雪|降水|雷雨|雷阵雨|雷暴)|起?雾|霜冻|降温|升温|变冷|变热|回暖|降低|升高|"
    rf"{FREEZING})"
)
_ENGLISH = {
    "beijing": "北京", "shanghai": "上海", "guangzhou": "广州", "shenzhen": "深圳", "chengdu": "成都",
    "hongkong": "香港", "tokyo": "东京", "osaka": "大阪", "singapore": "新加坡", "sydney": "悉尼",
    "paris": "巴黎", "london": "伦敦", "berlin": "柏林", "newyork": "纽约", "losangeles": "洛杉矶",
    "sanfrancisco": "旧金山", "seattle": "西雅图", "boston": "波士顿", "toronto": "多伦多",
    "sapporo": "札幌", "kyoto": "京都", "seoul": "首尔", "busan": "釜山", "bangkok": "曼谷",
    "chiangmai": "清迈", "hanoi": "河内", "hochiminhcity": "胡志明", "kualalumpur": "吉隆坡",
    "jakarta": "雅加达", "newdelhi": "新德里", "mumbai": "孟买", "dubai": "迪拜",
    "edinburgh": "爱丁堡", "manchester": "曼彻斯特", "dublin": "都柏林", "lyon": "里昂",
    "munich": "慕尼黑", "frankfurt": "法兰克福", "amsterdam": "阿姆斯特丹", "brussels": "布鲁塞尔",
    "zurich": "苏黎世", "geneva": "日内瓦", "rome": "罗马", "milan": "米兰", "madrid": "马德里",
    "barcelona": "巴塞罗那", "lisbon": "里斯本", "vienna": "维也纳", "stockholm": "斯德哥尔摩",
    "oslo": "奥斯陆", "helsinki": "赫尔辛基", "copenhagen": "哥本哈根", "moscow": "莫斯科",
    "saintpetersburg": "圣彼得堡", "vancouver": "温哥华", "montreal": "蒙特利尔", "ottawa": "渥太华",
    "chicago": "芝加哥", "washingtondc": "华盛顿", "lasvegas": "拉斯维加斯", "houston": "休斯敦",
    "sandiego": "圣迭戈", "mexicocity": "墨西哥城", "saopaulo": "圣保罗", "riodejaneiro": "里约热内卢",
    "buenosaires": "布宜诺斯艾利斯", "melbourne": "墨尔本", "brisbane": "布里斯班", "perth": "珀斯",
    "canberra": "堪培拉", "auckland": "奥克兰", "wellington": "惠灵顿", "cairo": "开罗", "capetown": "开普敦",
}


def _calendar_number(match):
    """将口述的中文月份、日号转成数字，保留地点中的数字字形。"""
    literal = match[0].translate(_DIGITS).replace("八", "8").replace("九", "9")
    if "十" not in literal:
        return literal
    tens, _, ones = literal.partition("十")
    return (tens or "1") + (ones or "0")


def _names(place):
    """先认完整地名，避免将呼和浩特、和平县中的“和”误拆成两个地点。"""
    if place in _CITIES or place in _REGIONS:
        return [place]
    parts = _SEPARATOR.split(place)
    if len(parts) > 2 and "和" in place:
        pairs = [[place[:m.start()], place[m.end():]] for m in _SEPARATOR.finditer(place)
                 if place[:m.start()] in _CITIES and place[m.end():] in _CITIES]
        if len(pairs) == 1 and not all(name in _CITIES for name in parts):
            return pairs[0]
    return parts


def _point(text, start=None):
    """将明确的中文、数字整点换为二十四小时制。同一下午的后一个整点可省略下午。"""
    match = re.fullmatch(r"([一-龥]*?)(\d{1,2}|[零一二两三四五六七八九十]{1,3})(?:点钟?|时)整?", text)
    part, value = match.groups()
    if not value.isdecimal():
        if not re.fullmatch(r"零|[一二两三四五六七八九]|[一二]?十[一二三四五六七八九]?", value):
            return None
        value = _calendar_number(re.match(r".+", value)) if value != "零" else "0"
    hour = int(value)
    if part:
        if hour > 12:
            return None
        if part in {"下午", "傍晚", "晚上", "夜里"}:
            if not hour:
                return None
            return 24 if hour == 12 and part in {"晚上", "夜里"} else (hour % 12) + 12
        if part == "中午" and 1 <= hour <= 3:
            return hour + 12
        if part == "凌晨" and hour == 12:
            return 0
    elif start is not None and 12 <= start < 24 and 0 < hour < 12 and hour + 12 > start:
        return hour + 12
    return hour if 0 <= hour <= 24 else None


def slot_bounds(slot):
    """明确时刻按该小时取样，范围使用左闭右开区间。跨夜的结束时刻可超过二十四。"""
    if slot in SOLAR_SLOTS:
        # 这里只检查日界。数据返回后由当地的日出日落时间定出实际计算时段。
        return 0, 24
    if slot in _HOURS:
        return _HOURS[slot]
    match = re.fullmatch(r"(\d{1,2})点(?:到(次日)?(\d{1,2})点)?", slot)
    if not match:
        raise ValueError("无效的逐时时段")
    start = int(match[1])
    end = int(match[3]) + (24 if match[2] else 0) if match[3] else start + 1
    if not 0 <= start < 24 or not start < end <= start + 24:
        raise ValueError("时刻超出范围")
    return start, end


def _period(where, *, previous=None):
    """只认完整日期、时段或一个连续区间。无法顺序解释的时刻不得落回全天预报。"""
    # “我现在的位置”里的“现在”修饰地点，不能剥掉后把其余字误当成城市。
    where = where.replace("我现在这个地方", "我这里").replace("我现在的位置", "我这里")
    where = re.sub(r"(?:今天晚上|今晚)(?:至|到)(?:明早|明天早上)(?!\d|[一二三四五六七八九十])", "今天18点到次日9点", where)
    where = re.sub(r"(?:明天晚上|明晚)(?:至|到)后天早上(?!\d|[一二三四五六七八九十])", "明天18点到次日9点", where)
    where = where.replace("今晚", "今天晚上").replace("明晚", "明天晚上").replace("今早", "今天早上").replace("明早", "明天早上")
    where = re.sub(r"(?:早上|早晨)(?=日出前后)|(?:晚上|傍晚)(?=日落(?:前后|以后))", "", where)
    if not (day := _DAY.search(where)) or day[0] in {"今天", "今日"} or where[:day.start()].endswith("点到"):
        where = re.sub(r"(?<=点)到明天(?=(?:早上|上午|凌晨|早晨))", "到次日", where)
    elif day[0] in {"明天", "明日"}:
        where = re.sub(r"(?<=点)到后天(?=(?:早上|上午|凌晨|早晨))", "到次日", where)
    dates = _DAY.findall(where)
    if len(dates) == 2 and (span := _DATE_SPAN.search(where)):
        dates = [span[0]]
        where = where[:span.start()] + where[span.end():]
    elif len(dates) > 1:
        return None
    where = _DAY.sub("", where)
    explicit_clock = bool(re.search(r"(?<!\d)\d{2}:\d{2}(?!\d)", where))
    where = re.sub(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)", r"\1点\2分", where)
    # “明晚上海六点”与“上海明晚六点”同义。只移动已知城市，绝不从地址或用户指代取地点。
    if (part := _SLOT.match(where)) and (clock := _SPAN.search(where, part.end())):
        city = where[part.end():clock.start()]
        if city in _CITIES:
            where = city + part[0] + where[clock.start():]
    slot = ""
    if span := _SPAN.search(where):
        start = _point(span["start"])
        if start is None:
            return None
        # 下午五点之后追问“六点呢”指同一天下午。明确换日、早晨、补零的时刻和跨夜均不沿用。
        if (not explicit_clock and previous and previous.slot and "和" not in previous.slot
                and (not dates or dates[0] == previous.when)
                and 1 <= start <= 12
                and re.fullmatch(r"(?:[1-9]\d?|[一二两三四五六七八九十]{1,2})(?:点钟?|时)整?", span["start"])):
            lower, upper = slot_bounds(previous.slot)
            if (12 <= lower < upper <= 24 and (start < 12 or lower >= 18)) or previous.slot == "中午" and start <= 3:
                start += 12
        if start == 24:
            # 夜里十二点在次日。无法从一个简单相对日期推出次日时保留澄清，不拿当天中午的数据作答。
            when = dates[0] if dates else previous.when if previous else ""
            if (span["end"] or when not in _NEXT_DAY
                    or not re.fullmatch(r"(?:晚上|夜里)?(?:十二|12)(?:点钟?|时)整?", span["start"])):
                return None
            dates, start = [_NEXT_DAY[when]], 0
        slot = f"{start}点"
        end_offset = span.end()
        if span["end"]:
            end = _point(span["end"], None if span["next"] else start)
            if end is None or end > 24 or end == 24 and span["next"]:
                return None
            cross = bool(span["next"] or span["end"].startswith("凌晨") and start >= 18)
            slot += ("到次日" if cross else "到") + f"{end}点"
            try:
                slot_bounds(slot)
            except ValueError:
                return None
        else:
            # 数据只有整小时分辨率。分钟问题报明覆盖区间，“以后”截至当日午夜。
            if minutes := _MINUTES.match(where, end_offset):
                end_offset = minutes.end()
            if where[end_offset:] in {"以后", "之后"}:
                slot += "到24点"
                end_offset = len(where)
            elif minutes:
                slot += f"到{start + 1}点"
        where = where[:span.start()] + where[end_offset:]
    slots = _SLOT.findall(where)
    if len(slots) + bool(slot) > 1:
        return None
    return _SLOT.sub("", where).strip("的,"), (dates[0] if dates else ""), slot or (slots[0] if slots else "")


def _nearby_hours(match):
    """“晚上七八点”取七点和八点两个小时。非连续或无效时刻不擅自校正。"""
    part, a, b = match.groups()
    start = _point((part or "") + a + "点")
    end = _point((part or "") + b + "点")
    if start is None or end != start + 1 or end >= 24:
        return match[0]
    return f"{start}点到{end + 1}点"


def _paired_hours(match):
    """两个日期只有在时段相同或共用时段时才合并，避免把上午误算成下午。"""
    left, a, right, b = match.groups()
    if a and b and a != b:
        return match[0]
    return left + "和" + right + (a or b or "")


def _spoken_hours(match):
    """把连续小时数换成可复查的数字。无效组合如“一二三”保持原样。"""
    if not re.fullmatch(r"(?:[一二两三四五六七八九]|[一二]?十[一二三四五六七八九]?)", match[1]):
        return match[0]
    return "未来" + _calendar_number(re.match(r".+", match[1])) + "小时"


def _city_area(where):
    """仅取用户明说且可验证的城市。车站、海边按城市范围参考，不推测坐标或解析私人地址。"""
    if (where not in _CITIES and (area := _CITY_AREA.fullmatch(where))
            and area[1] in _CITIES and area[1] not in _AMBIGUOUS):
        return area[1]
    return ""


def _travel_conditions(query):
    """区分行程和所问时段；明确问“现在”时行程时间无效。个人计划与同行人不进入天气任务。"""
    if (arrival := _ARRIVAL.fullmatch(query)) and (arrival[1] in _CITIES or _city_area(arrival[1])):
        return arrival[1] + arrival[3] + arrival[2]
    trip = _DESTINATION.fullmatch(query)
    if not trip:
        return query
    # 转写可能没有停顿。先匹配最长的公开地点，再完整解析其他成分，不能靠逗号截取尾句授权。
    target = trip["target"]
    city = next((target[:n] for n in range(min(12, len(target) - 1), 1, -1)
                 if target[:n] in _CITIES or _city_area(target[:n])), "")
    if not city:
        return query
    activity = _TRAVEL_ACTIVITY.match(target, len(city))
    if trip["verb"] == "从" and activity["trip"] not in {"出发", "启程"}:
        return query
    fragment = re.sub(r"^要不(?:然)?(?=帮我|给我|请|你|看看|查)", "", target[activity.end():])
    question = _PREFIX.sub("", fragment).strip(",")
    if question == fragment and not re.search(
            r"吗|么|不|没|怎么|怎样|咋样|如何|什么|哪|多[少高低大冷热]|几[点时度级]|是否", question):
        return query
    question = re.sub(r"^(?:下(?:火车|飞机|高铁|车)|到站|抵达)(?:时|以后|之后|那时|那阵子|的时候)?", "", question)
    question = re.sub(r"^(?:那(?:边儿?|里|时|天)|当天|到时候|届时)的?", "", question)
    period = "" if re.match(r"^(?:此时|此刻|现在|当前)", question) else trip["period"]
    if activity["trip"] and _TRIP_SKY.fullmatch(activity["trip"] + question):
        question = activity["trip"] + question
    return city + period + question


def _spoken_forecast(query):
    """提取地区和出行条件。只去掉已识别的口语说明，剩下的每个字仍须通过地点与预报语法。"""
    query = spoken_periods(query).replace("空气温度", "气温")
    query = re.sub(r"[,?。]?(?:按(?:天气)?预报说(?:就行)?|(?:看看|查查|查一下)(?:天气)?预报)$", "", query)
    query = re.sub(rf"^我?(?:想|打算|准备|计划)(?:安排|去)?(?:个|一次)?{_TRIP}[,。]", "", query)
    query = re.sub(rf"[,?。]我?(?:想|打算|准备|计划|要)(?:去)?{_TRIP}(?:回家|回去|上班|出门)?$", "", query)
    query = spoken_conditions(_travel_conditions(query))
    query = _COMPARE_DAYS.sub(_paired_hours, query)
    query = re.sub(r"有(雨|雪|雾|雷雨|大风)没(?:有)?([呀啊呢]?)$", r"有没有\1\2", query)
    query = re.sub(r"(?:天气|气象)?预报(?:说|显示)?(?=会不会|有没有|是否|会有|会下|下不下|有雨|有雪|有雾)", "", query)
    # “周五六点”中五是星期，六才是时刻。连续时刻必须完整地落在日期之后。
    query = re.sub(r"(?<!周)(?<!星期)(?<!礼拜)(?<![一二三四五六七八九十])(早上|早晨|上午|下午|傍晚|晚上|夜里)?([一二三四五六七八两])([二三四五六七八九])点",
                   _nearby_hours, query)
    query = re.sub(r"(?:户外|室外)的?(?=(?:气温|温度|体感|相对湿度|湿度|能见度))", "", query)
    query = re.sub(r"(?:户外|室外)(?=有?(?:多少度|几度))", "气温", query)
    query = re.sub(r"(概率|几率)(?:能不能查到|能查到吗|有数据吗|查得到吗)$", r"\1是多少", query)
    query = re.sub(r"(未来|接下来)的(?=[一二三四五六七八九十两\d]{1,3}小时)", r"\1", query)
    query = re.sub(r"(?:未来|接下来)([一二三四五六七八九十两]{1,3})小时", _spoken_hours, query)
    query = re.sub(r"[,?。](?:查查|看看|查一下)(?:接下来|未来)几个小时的(?:天气)?预报$", "", query)
    query = re.sub(r",?(?:你|请你?|麻烦你?)?(?:能不能|能|可以)?(?:帮我|给我|替我|帮忙)?(?:看一?下|看看|查一?下|查一查|查查|搜一?下)"
                   r"(?:(?:当地的?)?天气(?:预报)?)?(?:吧|啊|呗|好吗|谢谢|吗)?$", "", query)
    query = re.sub(r",?(?:(?:给我|帮我)?(?:播报|念|读|说|报)(?:一?下|一遍)|告诉我(?:一?下)?)(?:吧|呗|好吗|谢谢)?$", "", query)
    query = re.sub(r"(?:还会不会|会不会(?:再|又|还)|还会不会(?:再|又)|能不能)(?=下雨|下雪|降雨|降雪|降水|有雨|有雪)", "会不会", query)
    query = query.replace("后半天", "12点到24点")
    query = re.sub(r"(?:稍晚些?|晚点儿?)(?:时候)?(?=还?会|下不下|有没)", "晚些时候", query)
    query = re.sub(r"天儿(?=怎么|如何|咋样|好不好)", "天气", query)
    query = re.sub(r"(要不要|需不需要|用不用|该不该|需要)(?=雨伞|雨衣|外套)", r"\1带", query)
    if day := _DAY.match(query):
        # 仅当日期被明确排除并另给完整日期时移除前半句。地点、人物和其他操作不能这样截断。
        if skipped := re.match(r"(?:的不算|不算|不看|不查),?(?:请|帮我)?(?:查一?下|查|搜一?下|搜)(.+)", query[day.end():]):
            replacement = skipped[1]
            dates = _DAY.findall(replacement)
            if len(dates) == 1 and dates[0] != day[0]:
                query = replacement
    query = re.sub(r"^我(?:人)?(?:现在|目前|这会儿)?(?:在|到了)(?=.{2,12}(?:,|今天|明天|今晚|早上|下午|中午|晚上))",
                   "", query)
    query = re.sub(r"(?<!风速)(?<!风力)(?<!气温)(?<!风)的预报$", "的天气预报", query)
    query = re.sub(r"(?<=天气),?我(?:想|要|准备|打算|计划)(?:去|到)(?:山上|山里|海边|湖边|河边|公园|郊外|户外|野外|景区)"
                   r"(?:玩一?下|散步|走走|玩|看看|转转)?[啊呀]?$", "", query)
    query = re.sub(r"天气(?:如何|怎么样|咋样|怎样|好不好),?(?=(?:适合|适不适合|能不能|可以|要不要|需不需要))",
                   "天气", query)
    if _OUTDOOR.search(query):
        for start, end in (("上午", "下午"), ("下午", "晚上")):
            # 只合并边界相接的两个备选时段。两段不相连时不可把中间时段也当作用户的空档。
            query = re.sub(rf"{start}(?:和|还是|跟){end},?(?:哪(?:个时)?段(?:时间)?)?(?:更|比较)?(?=适合)",
                           f"{_HOURS[start][0]}点到{_HOURS[end][1]}点", query)
    return query


def _existing_request(text):
    """只消费完整问句；去掉日期和动作后必须仅剩已知地名或待澄清的地区。"""
    if not isinstance(text, str) or not 1 <= len(text) <= 96 or re.search(r"[\x00-\x1f\x7f]", text):
        return None
    asking = text.rstrip().endswith(("?", "？"))
    text = normalized_query(text).translate(_SIMPLIFIED).replace(" ", "")
    text = text.replace("今儿个", "今天").replace("今儿", "今天").replace("明儿个", "明天").replace("明儿", "明天")
    text = re.sub(r"([这下])个(?=周|礼拜|星期)", r"\1", text)
    # “周二日落”中的“二日”不是日号；签发后的同一问题还要能原样再次验证。
    text = re.sub(r"(?<!周)(?<!星期)(?<!礼拜)[一二三四五六七八九十]{1,3}(?=[月日号])", _calendar_number, text)
    text = re.sub(r"(?:未来|接下来)(?:一|1)(?:个)?(?:周|星期)", "未来7天", text)
    if shift := re.match(r"^(?:那么?|还有),?", text):
        # 去掉明确承接词后再区分问题和陈述。不能因为多了一个“那”就把“明天下雨”视作查询。
        rest = text[shift.end():]
        if (_SPAN.match(rest) or _SLOT.match(rest) or _DAY.match(rest) or re.match(r"\d{1,2}:\d{2}", rest)
                or any(rest.startswith(place) for place in _NEAR if place)):
            text = rest
    prefix = _PREFIX.match(text)[0]
    query = text[len(prefix):].strip(",")
    if re.fullmatch(r"(?:请你?|你|麻烦你?|帮我|给我|替我){1,4}", prefix):
        # “我准备去拍照”可以是背景，“请你去拍照”是另一项委托，不能删掉后只查询天气。
        trip = _DESTINATION.fullmatch(query)
        if ((trip and not query.startswith(("我", "咱们")) and (trip["verb"] != "在" or re.search(_TRIP, trip["target"])))
                or re.match(rf"^(?:准备|计划)(?:个|一次)?{_TRIP}", query)):
            return None
    query = _spoken_forecast(query)
    query = re.sub(r"明天(?:会)?比今天(?:更)?(冷|热|暖和|凉快)(?:一?点|一些)?吗$",
                   lambda m: "明天" + ("降温吗" if m[1] in ("冷", "凉快") else "升温吗"), query)
    query = re.sub(r"^(?:网上|网络|互联网)(?:的)?", "", query)
    if not _QUESTION.fullmatch(query):
        query = re.sub(r"^天气预报,?(.+)$", r"\1天气预报", query)
    if asking and re.search(_CARRY + r"$", query) and not _ADVICE.search(query):
        query += "吗"
    question = (TEMP_RANK.search(query) or _PAIR.search(query) or _TRIP_SKY.search(query)
                or _QUESTION.search(query) or _ADVICE.search(query))
    if not question:
        return None
    topic = question[0]
    if topic != "云量占几成" and re.fullmatch(CLOUD_SHARE, topic):
        topic = "云量占几成"
        query = query[:question.start()] + topic
    advice_statement = question.re is _ADVICE and not re.search("不|是否|吗|么|呢|嘛|啥|几点|哪一?天|什么时候", topic)
    trip_statement = question.re is _TRIP_SKY and not re.search("不|是否|吗|么|呢|有没有", topic)
    if _STATEMENT.fullmatch(topic) or advice_statement or trip_statement:
        # 仅去掉“我在某地”或出行背景不表示授权。陈述句必须带问号或明确的查询动作。
        requested = _PREFIX.match(text)[0] or re.search("哪(?:个时)?段", text) or re.search(
            r"(?:查一?下|查查|看看|看一?下|搜一?下)(?:天气)?(?:预报)?(?:吧|啊|呗|好吗|谢谢|吗)?$", text)
        if not (asking or requested):
            return None
        query += "吗"
        topic += "吗"
    where = query[:question.start()].rstrip("的,")
    if not (span := _period(where)):
        return None
    where, when, slot = span
    if (re.search("湿度|云量|紫外线|能见度|风向", topic) and re.search("几度|多少度", topic)
            or when in {"当前", "现在", "此时", "此刻"} and re.search("最高|最低", topic) and not slot):
        return None
    if question.re in {_ADVICE, _TRIP_SKY}:
        where = re.sub(r"^我(?:想|要|打算|计划|准备)?(?=在|去|到|$)", "", where)
    where = re.sub(r"^(?:在|去|到)(?=..)", "", where).rstrip("的,")
    where = _ENGLISH.get(where.lower(), where)
    if city := _city_area(where):
        where = city
        query = city + "市区" + when + slot + topic
    if where not in _NEAR:
        where = re.sub(r"(?:这边|那边|当地|市区)$", "", where)
    names = _names(where)
    if question.re is TEMP_RANK and (where not in _CITIES or not when):
        return None
    if question.re is _PAIR and (where in _NEAR or not (
            len(names) == 2 and all(name in _CITIES for name in names)
            or len(names) == 1 and (_TWO_DAYS.fullmatch(when) or when in {"今明两天", "今明天", "今天明天", "明天后天"}
                                    or when and RAIN_RANK.search(topic)))):
        return None
    if where not in _NEAR and not all(name and (
            name in _CITIES or name in _REGIONS or name in _AMBIGUOUS) for name in names):
        return None
    # “几度”“冷不冷”单独出现也可能在问设备或室温。
    if not where and not when and not slot and not re.search("天气|气温|雨|雪|雾|霜冻|降水|伞|外面|紫外线|风向|云量|体感温度|能见度", question[0]):
        return None
    if not slot and re.search("晨跑|夜跑", topic):
        slot = "早上" if "晨跑" in topic else "晚上"
    return _Request(query, where, when, slot, topic)


def _composed_request(text):
    """把组合语义编回可重放的天气请求；通用话题分类器不能增加任何授权。"""
    slots = parse_slots(text)
    if not slots:
        return None
    if not slots.calculation:
        standard = _existing_request(slots.query)
        if standard and (standard.place, standard.when, standard.slot) == (slots.place, slots.when, slots.slot):
            return standard
    elif parse_slots(slots.query) == slots and not _existing_request(slots.query):
        return _Request(slots.query, slots.place, slots.when, slots.slot, slots.topic, slots)
    return None


def _parse(text):
    """优先保留旧的查询契约。并列询问天气和一个附加项时，防止把天气当成泛指而漏答。"""
    # “预报告诉我”是转述的开头，不能把其中的“告诉我”重新解释为当前指令。
    if isinstance(text, str) and re.match(r"\s*(?:刚才|刚刚)?(?:天气|气象)?预报(?:里)?(?:告诉我|提到|显示)", text):
        return None
    request = _existing_request(text) or _composed_request(text)
    if not request:
        return phone_weather_current.contextual_request(text)
    if ("天气" in text and "天气" not in request.topic and re.search("体感|风速|概率|几率", text)
            or "体感" in text and len(re.findall(r"几度|多少度", text)) == 2
            or "至多0度" in request.topic and re.search("[零0]度以下", text)):
        combined = phone_weather_current.contextual_request(text)
        if (combined and combined.topic.startswith(("天气和", "气温和体感温度", "最低温低于0度"))
                and (combined.place, combined.when, combined.slot) == (request.place, request.when, request.slot)):
            return combined
    return request


def current_weather(text, proposal=None):
    """严格重放当前天气请求。提议只匹配原话，不提供地名、日期、授权或可发送的背景文字。"""
    if proposal is not None and (getattr(proposal, "source", None) != text
                                 or getattr(proposal, "topic", "") != "weather"):
        return ""
    if not (request := phone_weather_current.contextual_request(text)):
        return ""
    query = request.query
    return query if weather_request(text) == weather_request(query) == ("web", query) else ""


def spoken_weather_suggestion(text, proposal=None):
    """同源话题或明确的预报后缀可优先解析。任何建议都不能绕开原句与规范串双重校验。"""
    if not isinstance(text, str) or not 4 <= len(text) <= 96:
        return ""
    if proposal is not None and getattr(proposal, "source", "") != text:
        return ""
    if not FORECAST_SUFFIX.search(text) and getattr(proposal, "topic", "") != "weather":
        return ""
    if not (request := _composed_request(text)):
        # “明早有没有雾，天气预报怎么说”中的前半句本身必须构成完整请求。
        return current_weather(text, proposal) if FORECAST_SUFFIX.search(text) else ""
    verified = ("web", request.query)
    return request.query if weather_request(text) == weather_request(request.query) == verified else ""


def weather_place(text: str) -> str:
    """只从已核准的预报问题中复核明示地点。无地点、附近、跨城市问题均不能凭地名撤回。"""
    request = _parse(text)
    if (not request or not isinstance(request.place, str) or request.place in _NEAR
            or len(_names(request.place)) != 1):
        return ""
    return request.place


def weather_request(text: str) -> tuple[str, ...] | None:
    """在语音路由热路径只做本地语法识别，不查网、不读时区文件、不初始化模型。"""
    request = _parse(text)
    if request is None:
        return None
    return ("weather_city",) if request.place in _NEAR else ("web", request.query)


_ASK_AGAIN = re.compile(
    r"^\s*(?:我(?:妈妈?|爸爸?|姐姐?|妹妹?|哥哥?|弟弟?|家人|同事|朋友)|家里人|同事|朋友)"
    r"(?:刚才|刚刚)?(?:问我?|想知道)\s*[,，]?\s*"
    r"(?P<question>[\u4e00-\u9fff0-9A-Za-z .:：-]{4,45}?)\s*[,，?？。]?\s*"
    r"(?:现在)?(?:麻烦|请)?你(?:帮我|替我|给我)(?:查一?下|看一?下|查一?查|看一?看)(?:预报|天气预报)?(?:吧|好吗|吗|呀|啊)?[?？。!]?\s*$"
)


def requested_forecast(text: str) -> str:
    """转述须另有明确指向助手的代查请求，只签出一个已知地点的规范天气问句。"""
    if not isinstance(text, str) or not 12 <= len(text) <= 88 or "你" not in text:
        return ""
    match = _ASK_AGAIN.fullmatch(text)
    if not match:
        return ""
    raw = match["question"].strip()
    if re.search(r"你|我|[他她它]|别|不要|不用|不想|取消|撤[回销]|算了|再说|传|发给|搜|查|帮|念|问|说|写|记录|报告|提醒|手机|电脑", raw):
        return ""
    candidate = _parse(raw)
    if (not candidate or candidate.place in _NEAR or len(_names(candidate.place)) != 1
            or weather_request(candidate.query) != ("web", candidate.query)
            or weather_place(candidate.query) != candidate.place):
        return ""
    return candidate.query


def weather_purpose_query(text: str) -> str:
    """只分开天气疑问尾词“不”和第一人称目的“想”。原句、独立问句、签发串必须各自签出同一范围。"""
    if not isinstance(text, str) or not 8 <= len(text) <= 88:
        return ""
    raw = phone_weather_current._literal(text).strip(" ,。!?")
    if not (question := phone_weather_current.flexible.purpose_question(raw)):
        return ""
    query = current_weather(text)
    return query if query and current_weather(question) == query and weather_request(question) == ("web", query) else ""


def clarify_weather_conditions(text: str) -> str:
    """未签发天气请求时，在普通搜索和看图前检查能否本地澄清。不会推测地点或启动查询。"""
    prompt = phone_weather_current.local_prompt(text)
    return prompt if prompt and not weather_request(text) else ""


def clarify_weather_region(text: str) -> str:
    """仅在完整天气问题中澄清未匹配的区县。不给转述、否定、其他任务或正常城市查询另签指令。"""
    if not isinstance(text, str) or not 4 <= len(text) <= 88:
        return ""
    query = phone_weather_current._clean(text, clarification=True)
    if not query:
        return ""
    query = _PREFIX.sub("", query).replace("这会儿", "现在")
    question = _PAIR.search(query) or _QUESTION.search(query) or _ADVICE.search(query)
    if not question or not (span := _period(query[:question.start()].rstrip("的"))):
        return ""
    where = re.sub("^(?:我们?)?(?:在|去|到)", "", _PREFIX.sub("", span[0]))
    where = re.sub(phone_weather_current._POS.pattern + "$", "", where)
    if where in _CITIES or where in _REGIONS or where in _AMBIGUOUS or where in _NEAR or _city_area(where):
        return ""
    if prompt := _DISTRICTS.unresolved(where, _CITIES, _AMBIGUOUS):
        return prompt
    names = _names(where)
    if 1 < len(names) <= 3:
        prompts = [_DISTRICTS.unresolved(n, _CITIES, _AMBIGUOUS) for n in names if n not in _CITIES]
        if prompts and all(prompts):
            return prompts[0]
    return ""


def spoken_weather_override(text: str) -> str:
    """只认取消提醒或不看实物后的独立天气问题，以及明说的新城市。禁网、引用和多动作没有例外。"""
    if (not isinstance(text, str) or not 8 <= len(text) <= 96 or not OVERRIDE_MARKER.search(text)
            or re.search(r"[\x00-\x1f\x7f“”‘’「」『』\x22\x60<>]", text)):
        return ""
    query = normalized_query(text).translate(_SIMPLIFIED).replace(" ", "")
    if "不对" in query and (request := _composed_request(query)):
        return request.query
    if fragment := isolated_request(query):
        candidate = _parse(fragment)
        name = candidate.place if candidate else ""
    elif change := (REPLACEMENT.fullmatch(query) or RETRACTION.fullmatch(query) or TRANSFER.fullmatch(query)):
        # “不是甲，改成乙”与“查乙，不是甲”必须分别核对两个地名；多余的地点或其他动作不能消失。
        candidate = _parse(change[2])
        if not candidate or not change[2].startswith(candidate.place) or change[1] not in _CITIES:
            return ""
        if candidate.place not in _CITIES or _CITIES[candidate.place] == _CITIES[change[1]]:
            return ""
        name = change[1] if change.re is RETRACTION else candidate.place
    else:
        return ""
    if not candidate or name not in _CITIES or name in _AMBIGUOUS:
        return ""
    safe = name + ("市区" if "市区" in candidate.query else "") + candidate.when + candidate.slot + candidate.topic
    return safe if weather_request(safe) == ("web", safe) else ""


def forecast_choices(key):
    """专用预报未能分开两个条件时只补问差异，禁止把两句原话拼进通用网页。时事、科普和预警另走资料检索。"""
    if (not re.search(r"查|搜|预报", key) or re.search(
            r"预警|原因|科普|记录|新闻|历史|往年|统计|文章|资料|公告|原文|来源|为什么|怎么形成|解释|是什么意思", key)):
        return ""
    weather = r"(?:晴天?|阴天?|降水|气温|下雨|有雨|降雨|天气|温度|风力|风速|湿度|下雪|能见度|空气质量)"
    if re.search(rf"({weather}(?:时间|的?时候|时段|天数)?(?:多|长|少|短|高|低|大|小))还是\1[呢嘛呀吗]?$", key):
        return "两边听到的是同一个条件，你想和哪种情况比？"
    # 地区、日期和气象指标分别出现两回。只有专门的解析器能确定各自对应关系。
    periods = list(_DAY.finditer(key))
    if len(periods) < 2:
        return ""
    term = re.compile(weather)
    if (term.search(key, periods[0].end(), periods[1].start())
            and term.search(key, periods[1].end())):
        return "听到了两个时段，想先查哪个城市、哪一天的预报？"
    return ""


def unclear_period(text):
    """识别时刻不成立或多个非连续区间的预报问句，只在本机补问，不把原话转交通用检索。"""
    if not isinstance(text, str) or not 2 <= len(text) <= 96:
        return False
    query = _PREFIX.sub("", normalized_query(text).translate(_SIMPLIFIED).replace(" ", ""))
    match = _PAIR.search(query) or _ADVICE.search(query) or _QUESTION.search(query)
    if not match:
        return False
    head = query[:match.start()].strip("的,")
    if not (_SPAN.search(head) or re.search(r"\d+:\d+", head)
            or len(_DAY.findall(head)) > 1 or len(_SLOT.findall(head)) > 1):
        return False
    rest = _DAY.sub("", head)
    rest = _MINUTES.sub("", _SPAN.sub("", rest))
    rest = _SLOT.sub("", re.sub(r"\d+:\d+", "", rest)).strip("从至到和的,")
    return rest in _NEAR or rest in _CITIES or rest in _REGIONS


def corrected_weather(before, after):
    """更正地点时沿用原问题的日期和天气要素。重述中所有地点必须一致，不把撤回部分传给服务。"""
    original = _parse(before)
    if not original or original.place in _NEAR or len(_names(original.place)) != 1:
        return ""
    parts = normalized_query(after).translate(_SIMPLIFIED).replace(" ", "").split(",")
    if not 1 <= len(parts) <= 2 or not all(parts):
        return ""
    requested = ""
    result = None
    for part in parts:
        part = re.sub(r"^(?:是|改为|改成|换成|换到|应该是|我说的是)", "", part)
        current = _parse(part)
        if current is None:
            bare = _PREFIX.sub("", part).removesuffix("的")
            if not bare:
                return ""
            period = "" if _DAY.search(bare) else original.when
            hours = "" if _SLOT.search(bare) or _DAY.search(bare) else original.slot
            current = _parse(bare + period + hours + original.topic)
        if (not current or current.place in _NEAR or len(_names(current.place)) != 1
                or requested and current.place != requested):
            return ""
        requested, result = current.place, current.query
    return result


def weather_followup(text: str, location: str) -> str | None:
    """缺地点的原问句只能用下一轮明确地点补全，保留时段及降雨、升降温等原意。"""
    request = _parse(text)
    if not request or request.place not in _NEAR or not isinstance(location, str) or len(location) > 32:
        return None
    name = normalized_query(location).translate(_SIMPLIFIED).replace(" ", "")
    name = re.sub(r"^(?:就查|查一下|我说的是|我在|就|查)|(?:吧|啊|呀)$", "", name)
    name = _ENGLISH.get(name.lower(), name)
    if name not in _CITIES and name not in _REGIONS and name not in _AMBIGUOUS:
        return None
    query = name + request.when + request.slot + request.topic
    return query if weather_request(query) == ("web", query) else None


def _needs(text):
    """缺少地区或日期时给出具体补问，不触发通用网页搜索。"""
    return WeatherReply(text, status="needs_input")


def _cities(place):
    """省级按具名城市取样，多城至多三个，无法分配地区时先询问。"""
    if place in _NEAR:
        return _needs("想查哪个城市的天气？")
    names = _names(place)
    for name in names:
        if name in _AMBIGUOUS:
            return _needs(_AMBIGUOUS[name])
        if name in _REGIONS:
            if len(names) > 1:
                return _needs("请分别说出想比较的城市名。")
            points = REGIONS[_REGIONS[name]]
            return tuple(_CITIES[item] for item in tuple(points)[:3])
    cities = tuple(dict.fromkeys(_CITIES[name] for name in names))
    if len(cities) > 3:
        return _needs("先比较哪三个城市的天气？")
    return cities


def _days(when, today):
    """按目标城市的当地日历计算日期，保留跨年、周末和明确指定的年月日。"""
    if re.fullmatch(r"\d{1,2}号", when):
        # 语音只给日号时就在已支持的当地十四天内找。不会把二月三十日挪成三月二日。
        return tuple(d for i in range(14) if (d := today + timedelta(days=i)).day == int(when[:-1]))
    if _TWO_DAYS.fullmatch(when):
        parts = tuple(_days(day, today) for day in when.split("和"))
        if len(parts) != 2 or any(len(part) != 1 for part in parts):
            return ()
        dates = tuple(part[0] for part in parts)
        return tuple(sorted(dates)) if dates[0] != dates[1] else ()
    if interval := _DATE_SPAN.fullmatch(when):
        starts, ends = _days(interval[1], today), _days(interval[2], today)
        if len(starts) != 1 or len(ends) != 1:
            return ()
        length = (ends[0] - starts[0]).days + 1
        if not 1 <= length <= 14:
            return ()
        return tuple(starts[0] + timedelta(days=offset) for offset in range(length))
    if "月" in when:
        *year, month, day = map(int, re.findall(r"\d+", when))
        year = year[0] if year else today.year + ((month, day) < (today.month, today.day))
        start = date(year, month, day)
        return (start,)
    if when.startswith(("未来", "接下来")):
        count = int(re.search(r"\d+", when.translate(_DIGITS))[0])
        start = today
    elif re.search("周|星期|礼拜", when):
        monday = today - timedelta(days=today.weekday())
        if when.startswith("下"):
            monday += timedelta(days=7)
        if when[-1] in "周末":
            start = max(today, monday + timedelta(days=5 if when.endswith("末") else 0))
            count = (monday - start).days + 7
        else:
            weekday = "一二三四五六日".index(when[-1].replace("天", "日"))
            start = monday + timedelta(days=weekday)
            if start < today and not when.startswith(("这", "本")):
                start += timedelta(days=7)
            count = 1
    else:
        offset = {"明天": 1, "明日": 1, "后天": 2, "后日": 2, "大后天": 3, "明天和后天": 1, "明天后天": 1}.get(when, 0)
        start = today + timedelta(days=offset)
        count = 2 if when in {"今天和明天", "明天和后天", "今明两天", "今明天", "今天明天", "明天后天"} else 1
    return tuple(start + timedelta(days=i) for i in range(count))


def _now():
    """每次任务固定一个参考时刻，防止在网络请求过程中跨日后重解相对日期。"""
    return datetime.now(timezone.utc)


def forecast_failure(document=False, *, new_day=False):
    """预报缺失和日期变化都有固定的真实回执，不能借远端网页错误向云语音发送自由文本。"""
    if new_day:
        return WeatherReply(_FILE_NEW_DAY if document else _NEW_DAY, status="no_answer", day_changed=True)
    return WeatherReply(_FILE_UNAVAILABLE if document else _UNAVAILABLE, status="no_answer")


def forecast_day_changed(query, created_at):
    """恢复旧任务时逐个检查目的地当地日期，避免跨日重查把原来的明天移到别的日期。"""
    request = _parse(query)
    cities = _cities(request.place) if request else None
    if not isinstance(cities, tuple):
        return False
    created = datetime.fromtimestamp(created_at, timezone.utc)
    now = datetime.now(timezone.utc)
    return any(created.astimezone(ZoneInfo(city.zone)).date() != now.astimezone(ZoneInfo(city.zone)).date()
               for city in cities)


def _degrees(value):
    """口语表达负温，不把负号交给不同的语音引擎自行解释。"""
    n = round(value)
    return ("零下" if n < 0 else "") + str(abs(n))


def _change(before, after):
    """以同一来源同一口径的日温度对比，微小差异用持平表达。"""
    delta = round(after - before)
    if not delta:
        return "基本持平"
    return ("升" if delta > 0 else "降") + f"{abs(delta)}度"


def _clock(t):
    """按当地时钟读出整点或半小时，避免将有半小时时差的城市说错。"""
    return f"{t.hour}点" + (f"{t.minute}分" if t.minute else "")


def _at(report, moment):
    """跨午夜时标出次日，避免把凌晨的降水时间误听成同一天。"""
    return ("次日" if moment.date() > report.day else "") + _clock(moment)


def _temperature(low, high):
    """把相同的整度读成一个数，保留负温区间。"""
    first, last = _degrees(low), _degrees(high)
    return (first if first == last else first + "到" + last) + "度"


def _temperature_limits(topic, low, high):
    """保留显式高低温的询问顺序，把“有多热”“降到几度”对应到所问时段的极值。"""
    keys = tuple(dict.fromkeys(re.findall(r"最高|最低", topic)))
    if not keys:
        if re.search(r"多[高热]|升到|暖到", topic):
            keys = ("最高",)
        elif re.search(r"多[低冷]|降到|冷到", topic):
            keys = ("最低",)
    values = {"最高": high, "最低": low}
    return "，".join(f"{name}{_degrees(values[name])}度" for name in keys)


def _wind(speed, current=False, scale=False):
    """风速只对应近地面的逐时样本，不作阵风或官方预警推断。"""
    if speed is None:
        return "缺少风速预报"
    value = round(speed)
    phrase = ("风速约" if current else "逐时风速最高约") + f"每小时{value}公里"
    if scale:
        # 香港天文台蒲福氏表使用平均风速。这里仅以样本风速近似换算，不充当正式风力预报。
        grade = sum(value >= limit for limit in (2, 7, 13, 20, 31, 41, 52, 63, 76, 88, 104, 118))
        phrase += f"，按风速换算约{grade}级"
    return phrase


def _label(report):
    """境外地点说清是当地日期，时段来自实际落入计算的小时。"""
    local = "当地" if report.city.name in WORLD else ""
    pause = "，" if report.period.startswith(("日出", "日落")) else ""
    return f"{report.city.name}{local}{report.day.month}月{report.day.day}日{pause}{report.period}"


def _period_label(reports, slot):
    """区分连续预报和非连续两日比较，不能把未查询的中间日期纳入结论。"""
    first, last = reports[0], reports[-1]
    join = "和" if len(reports) == 2 and last.day - first.day > timedelta(days=1) else "到"
    return _label(first).removesuffix(first.period) + f"{join}{last.day.month}月{last.day.day}日{slot}"


def _clothes(low, high):
    """只基于该时段预报的气温给穿衣参考，不猜个人耐寒程度。"""
    if low < 10:
        return "偏冷时可以穿保暖外套"
    if low < 20 or high - low >= 10:
        return "怕冷可以备件薄外套"
    return "单看气温，一般不用厚外套"


def _gear(topic):
    """区分问雨衣和问带伞的用户。"""
    return "雨衣" if "雨衣" in topic else "伞"


def _wet(report):
    """逐时结果使用未结束的降水时刻。整日预报只能说明哪天有雨雪，不能编造具体降水时刻。"""
    return bool(report.wet_at or report.night and re.search("雨|雪|冰雹", report.sky + report.night))


def _for_trip(topic):
    """出行用途仅使用未结束的预报时段。"""
    return bool(_OUTDOOR.search(topic) or _GEAR.search(topic) or _CLOTHES.search(topic))


def _outing(request, reports, activity):
    """同一地点按出行目的筛选未来时段。单日给天气依据，多日优先推荐具体的一段。"""
    first = reports[0]
    wet = [r for r in reports if r.wet_at]
    summary = _label(first)
    if len(reports) == 1:
        summary += f"{first.sky}，{_temperature(first.low, first.high)}"
        summary += f"，{_at(first, first.wet_at)}前后有降水风险" if wet else "，预计无明显降水"
    else:
        summary = _period_label(reports, request.slot)
        summary += f"，有{len(wet)}天可能有降水" if wet else "，预计无明显降水"
    wash = activity.endswith(("洗车", "洗个车"))
    choices = [r.window for r in reports if r.window and not (wash and r.wet_at)]
    if choices:
        choice = min(choices, key=lambda w: w.rank())
        start = choice.start
        day = f"{start.month}月{start.day}日" if len(reports) > 1 or start.date() != first.day else ""
        period = day + _clock(start) + "到" + _clock(choice.end)
        details = []
        if wet:
            details.append("这段时间预计无明显降水")
        if len(reports) > 1 or (choice.low, choice.high) != (first.low, first.high):
            details.append(_temperature(choice.low, choice.high))
        details.append(_wind(choice.wind))
        return f"{summary}。单看天气，{activity}可考虑{period}，" + "，".join(details) + "。"
    speed = max(r.wind for r in reports) if all(r.wind is not None for r in reports) else None
    if wash and len(wet) == len(reports):
        advice = "建议等降水过后再洗车"
    else:
        advice = f"没找到天气适合{activity}的连续两小时"
    return f"{summary}，{_wind(speed)}。{advice}。"


def _compare(request, reports, activity):
    """多地分别按当地日期评价，不能把某地的适宜时段套用给其他城市。"""
    parts = []
    for r in reports:
        if activity:
            if r.window and not ("洗" in activity and r.wet_at):
                value = f"可考虑{_at(r, r.window.start)}到{_clock(r.window.end)}"
            else:
                value = "有降水风险" if r.wet_at else "暂无合适时段"
        elif _GEAR.search(request.topic):
            value = ("建议带" if _wet(r) else "通常不用带") + _gear(request.topic)
        elif _CLOTHES.search(request.topic):
            value = _temperature(r.low, r.high)
        else:
            value = _wind(r.wind, r.period == "当前预估")
        parts.append(_label(r) + "，" + value)
    prefix = f"按预报看{activity}时段，" if activity else ""
    return prefix + "。".join(parts) + "。"


def _pair(request, reports):
    """在两个城市同一时段或同城两个日期间比较；缺概率或温度区间交错时只说明可核实的差别。"""
    left, right = reports
    cities = left.city != right.city
    names = (left.city.name, right.city.name) if cities else (f"{left.day.day}日", f"{right.day.day}日")
    prefix = _label(left) + "、" + _label(right)
    if "雨" in request.topic or "降水" in request.topic:
        if left.chance is None or right.chance is None:
            return f"{_label(left)}{left.sky}，{_label(right)}{right.sky}。缺少可比较的逐时降水概率。"
        first, second = left.chance, right.chance
        values = f"最高降水概率分别为{first}%和{second}%"
        adjective = "降水概率更高"
    elif "风" in request.topic:
        if left.wind is None or right.wind is None:
            return f"{_label(left)}，{_wind(left.wind)}。{_label(right)}，{_wind(right.wind)}。"
        first, second = round(left.wind), round(right.wind)
        values = f"最高风速分别约为每小时{first}和{second}公里"
        adjective = "风更大"
    else:
        values = f"气温分别为{_temperature(left.low, left.high)}和{_temperature(right.low, right.high)}"
        low, high = round(left.low) - round(right.low), round(left.high) - round(right.high)
        if low * high < 0:
            return f"{prefix}，{values}。{names[0 if low < 0 else 1]}最低温更低，最高温也更高。"
        cold = re.search("冷|低|凉", request.topic)
        first, second = (-(low + high) if cold else low + high), 0
        adjective = "气温更低" if cold else "气温更高"
    conclusion = "两者基本持平" if first == second else names[int(second > first)] + adjective
    return f"{prefix}，{values}。{conclusion}。"


def _voice(request, reports):
    """将数值与已知天气类型组成短句，不让远端字段成为可播报的自由文本。"""
    if request.calculation:
        from .phone_weather_values import measured_answer
        return measured_answer(request.calculation, reports)
    if _PAIR.fullmatch(request.topic) and len(reports) == 2 and not TEMP_RANK.fullmatch(request.topic):
        return _pair(request, reports)
    if answer := detail_answer(request, reports):
        return cloud_tenths(answer) if request.topic == "云量占几成" else answer
    if _TREND.search(request.topic) and len(reports) == 2:
        before, after = reports
        return (f"{after.city.name}{after.day.month}月{after.day.day}日{after.period}预计{after.sky}，"
                f"{_temperature(after.low, after.high)}。相比{before.day.month}月{before.day.day}日，"
                f"最高温{_change(before.high, after.high)}，最低温{_change(before.low, after.low)}。")
    single = len(reports) == 1
    action = _OUTDOOR.search(request.topic)
    activity = action[0].replace("洗个车", "洗车").replace("跑个步", "跑步") if action else ""
    if (_for_trip(request.topic) and not _TRIP_SKY.fullmatch(request.topic)) or "风" in request.topic:
        if reports[0].city != reports[-1].city:
            return _compare(request, reports, activity)
        if activity:
            return _outing(request, reports, activity)
        if not single:
            span = _period_label(reports, request.slot)
            if _GEAR.search(request.topic):
                risky = [f"{r.day.day}日" for r in reports if _wet(r)]
                suggestion = "建议" + "、".join(risky) + "带" if risky else "通常不用带"
                return f"{span}，{suggestion}{_gear(request.topic)}。"
            if _CLOTHES.search(request.topic):
                low, high = min(r.low for r in reports), max(r.high for r in reports)
                return f"{span}，{_temperature(low, high)}，{_clothes(low, high)}。"
            speed = max(r.wind for r in reports) if all(r.wind is not None for r in reports) else None
            return f"{span}，{_wind(speed, scale=True)}。"
    if len(reports) > 3:
        span = _period_label(reports, request.slot)
        low, high = min(r.low for r in reports), max(r.high for r in reports)
        if limits := _temperature_limits(request.topic, low, high):
            return f"{span}，{limits}。"
        wet = [r for r in reports if r.water or re.search("雨|雪|冰雹", r.sky + r.night)]
        rain = f"有{len(wet)}天预计有降水" if wet else "预计无明显降水"
        return f"{span}，{_temperature(low, high)}，{rain}。"
    parts = []
    for report in reports:
        # 当前值只有一个采样点，不能把它说成全天极值。只问气温也不用额外播报最高降水概率。
        if report.period != "当前预估" and (detail := _temperature_limits(request.topic, report.low, report.high)):
            parts.append(_label(report) + detail)
            continue
        if report.night:
            daily = (f"{_label(report)}白天{report.sky}，最高{_degrees(report.high)}度，"
                     f"夜间{report.night}，最低{_degrees(report.low)}度")
            if _GEAR.search(request.topic):
                daily += ("，建议带" if _wet(report) else "，按日预报一般不用带") + _gear(request.topic)
            elif _CLOTHES.search(request.topic) or single and "冷" in request.topic:
                daily += "，" + _clothes(report.low, report.high)
            parts.append(daily)
            continue
        temperature = _temperature(report.low, report.high)
        phrase = f"{_label(report)}{report.sky}，{temperature}"
        if report.samples and request.topic in {"有没有雨", "有没有雪"} and not any(
                request.topic[-1] in row.sky for _, row in report.samples):
            phrase += f"，预报没有{request.topic[-1]}"
        if "风" in request.topic:
            phrase += "，" + _wind(report.wind, report.period == "当前预估", scale=True)
        elif single and report.period != "当前预估":
            if report.chance is not None:
                phrase += f"，最高降水概率{report.chance}%"
            elif re.search("概率|几率", request.topic):
                phrase += "，没有分时降水概率"
            if report.water:
                phrase += f"，预计降水{report.water:g}毫米"
            elif report.water == 0 and not report.wet_at:
                phrase += "，预计无明显降水"
            if _GEAR.search(request.topic):
                if report.wet_at:
                    phrase += f"，{_at(report, report.wet_at)}前后可能有降水，建议带{_gear(request.topic)}"
                else:
                    phrase += "，通常不用带雨衣" if "雨衣" in request.topic else "，通常不用带雨伞"
            elif _CLOTHES.search(request.topic) or "冷" in request.topic:
                phrase += "，" + _clothes(report.low, report.high)
            elif re.search("几点|什么时候", request.topic):
                # 干燥时段的高概率只用于出行建议，不是开始下雨的具体时刻。降水量也不能区分雨雪。
                kind = "雪" if "雪" in request.topic else "雨" if "雨" in request.topic else "降水"
                if kind == "降水":
                    first = next((t for t, row in report.samples if row.water or re.search("雨|雪|冰雹", row.sky)), None)
                else:
                    first = next((t for t, row in report.samples if kind in row.sky), None)
                if first:
                    phrase += f"，最早{_at(report, first)}前后可能有{kind}"
                else:
                    event = kind if kind == "降水" else "下" + kind
                    phrase += f"，逐时预报没有明确的{event}时间"
            elif report.wet_at and (_TRIP_SKY.fullmatch(request.topic) or "次日" in report.period):
                phrase += f"，最早{_at(report, report.wet_at)}前后可能有降水"
        parts.append(phrase)
    prefix = request.place + "部分城市预报，" if request.place in _REGIONS else ""
    return prefix + "。".join(parts) + "。"


def forecast(query: str, should_stop=lambda: False) -> WeatherReply | None:
    """由任务线程同步调用。天气数据与一般网页检索分离，不以模型常识填补缺失预报。"""
    request = _parse(query)
    if request is None:
        return None
    cities = _cities(request.place)
    if isinstance(cities, WeatherReply):
        return cities
    when, slot = request.when, request.slot
    if request.calculation and request.calculation.window:
        slot = request.calculation.window
    if RAIN_END.search(request.topic) and when in {"现在", "当前", "此时", "此刻"} and not slot:
        when = "未来6小时"
    if when in {"现在", "当前", "此时", "此刻"} and not slot and not _for_trip(request.topic):
        slot = "当前预估"
    now = _now()
    if _ROLLING.fullmatch(when):
        duration = int(re.search(r"\d+", when)[0])
        if not 1 <= duration <= 24 or slot or len({city.zone for city in cities}) > 1:
            return _needs("想查哪个城市接下来一到二十四小时的天气？")
        # 逐时预报覆盖当前所在小时，不把明日凌晨丢在“今天”的边界外。
        start = now.astimezone(ZoneInfo(cities[0].zone)).hour
        end = start + duration
        slot = f"{start}点到次日{end - 24}点" if end > 24 else f"{start}点到{end}点"
        when = "今天"
    if slot == "晚些时候":
        # 只解释今天尚未过去的时段，不能把早先一场雨误播成稍后还会下。
        if when not in {"", "今天", "今日"} or len({city.zone for city in cities}) > 1:
            return _needs("想查当地哪一天、几点之后的天气？")
        hour = now.astimezone(ZoneInfo(cities[0].zone)).hour
        slot = f"{hour}点到24点"
    jobs = []
    for city in cities:
        local_now = now.astimezone(ZoneInfo(city.zone))
        today = local_now.date()
        try:
            days = _days(when, today)
        except ValueError:
            return _needs("请再说一遍要查的日期。")
        crosses = slot != "当前预估" and slot_bounds(slot)[1] > 24
        if not days or days[0] < today or days[-1] > today + timedelta(days=13 - crosses):
            return _needs("可以查从今天起十四天内的预报，想看哪一天？")
        if len(days) > 1 and len(cities) > 1:
            return _needs("想比较同一天的几个城市，还是看一个城市的多天预报？")
        if (days[0] == today and slot != "当前预估" and local_now.hour >= slot_bounds(slot)[1]
                and (_for_trip(request.topic) or slot not in _HOURS)):
            days = days[1:]
            if not days:
                return _needs(f"{city.name}今天{slot}已经过了，想查哪一天的预报？")
        if _TREND.search(request.topic):
            if len(days) > 1 or len(cities) > 1 or slot == "当前预估":
                return _needs("想比较哪个城市哪一天与前一天的气温？")
            days = (days[0] - timedelta(days=1), days[0])
        jobs.append((city, days))
    if should_stop():
        return WeatherReply("天气查询已停止。", status="no_answer")
    from .weather_data import collect
    reports = asyncio.run(collect(jobs, now, slot, request.topic, should_stop))
    if should_stop():
        return WeatherReply("天气查询已停止。", status="no_answer")
    final = _now()
    if any(now.astimezone(ZoneInfo(city.zone)).date() != final.astimezone(ZoneInfo(city.zone)).date()
           for city in cities):
        return forecast_failure(new_day=True)
    if not reports:
        return forecast_failure()
    if request.calculation and request.calculation.calculation in {"samples", "aggregate", "window"}:
        # 只读同一城市和当地日期的这一份回执。不能从不同来源拼出两次采样。
        if len(reports) != 1 or jobs != [(reports[0].city, (reports[0].day,))]:
            return forecast_failure()
    if request.calculation and request.calculation.calculation in {"difference", "day_average"}:
        # 只有同一次查询、同一来源的两个完整预报日才可比较高低温差。
        if (len(reports) != 2 or jobs != [(reports[0].city, tuple(r.day for r in reports))]
                or any(r.city != reports[0].city or r.period != request.calculation.window
                       or r.provider != reports[0].provider for r in reports)):
            return forecast_failure()
    missing = [city.name for city in cities if all(r.city != city for r in reports)]
    answer = _voice(request, reports)
    if not answer:
        return forecast_failure()
    if "市区" in request.query:
        answer = "按市区预报作参考，" + answer
    if missing:
        answer += "、".join(missing) + "的预报暂时没取到。"
    sources = tuple(dict.fromkeys(r.url for r in reports))
    providers = tuple(dict.fromkeys(r.provider for r in reports))
    homepage = {"Open-Meteo": "https://open-meteo.com/", "MET Norway": "https://api.met.no/"}
    sources += tuple(homepage[name] for name in providers if name in homepage)
    if "按风速换算" in answer:
        sources += ("https://www.hko.gov.hk/sc/education/beaufort.htm",)
    attribution = ""
    if hourly := [name for name in providers if name in homepage]:
        sources += ("https://www.geonames.org/", "https://creativecommons.org/licenses/by/4.0/")
        attribution = "、".join(hourly) + " 预报，GeoNames 城市坐标。中文摘译与汇总，CC BY 4.0。"
        if any(r.city.name in _DISTRICTS.points for r in reports):
            attribution += "区县按 GeoNames 行政代表点取样，坐标保留两位小数，名称与 yescallop/areacodes 2025 核对。"
    if "中国天气网" in providers:
        issued = dict.fromkeys(r.city.name + " " + r.issued.isoformat(timespec="minutes") for r in reports if r.issued)
        attribution += "中国天气网文字预报，发布时间 " + "、".join(issued) + "。"
    if "按风速换算" in answer:
        if "阵风" in request.topic:
            attribution += "阵风仅按香港天文台蒲福氏风级表对照其速度，不代表平均风力等级。"
        else:
            attribution += "风级仅按香港天文台蒲福氏风级表折算作参考，不代表阵风或正式风力预报。"
    stamp = min(r.fetched for r in reports).isoformat(timespec="seconds")
    # 两点之间只是取样范围，不能在任务详情或文档里冒充用户要比较的整段时间。
    if (request.calculation and request.calculation.window and request.calculation.window != request.slot
            and request.slot and "全天" not in request.topic):
        dates = (f"{reports[0].city.name} {reports[0].day.isoformat()} {request.slot}",)
    else:
        dates = tuple(dict.fromkeys(r.city.name + " " + r.day.isoformat() +
                                   (" " if r.period[:1].isdecimal() else "") + r.period for r in reports))
    return WeatherReply(answer, sources, "completed", stamp, attribution, dates)
