"""补充出行场景中的口语预报。先绑定原句中的城市、日期、时段和明确问法，再核对完整指标。"""

from functools import lru_cache
import re
import unicodedata

from . import phone_weather as w
from . import phone_weather_flexible as flexible
from .phone_weather_fields import spoken_fields
from .phone_weather_slots import Slots
from .phone_weather_windows import daily_request, window_request


_TRIGGER = re.compile(r"天[气况儿]|气温|温度|温差|体感|湿度|最高|最低|度|降水|风|云|雨|雪|雾|太阳|阳光|日[照出落]|晴|阴天|冰点|冷|热|凉|暖|紫外线|能见度|零[上下]|冻手|晒|伞|野餐|短袖|围巾|空气质量|花粉|气压|外套|淋")
_BLOCK = re.compile(
    r"取消|算了|作废|收回|撤回|停下|停一|我自己查|忘了|当我|先放|用不着|不要|不想|不查|不必|不用|(?<!分)别|禁止|拒绝|"
    r"不需要|不许|不准|没有让|问过|刚说|听说|转述|翻译|假如|例如|如果|复述|朗读|演示|台词|念一遍|"
    r"他说|她说|我说|我是说|我问了|有人问|问我|问他|问她|让你|叫你|谁说|同事说|朋友说|(?<!老)人家|你猜|为什么|"
    r"画面|照片|图上|截屏|截图|屏幕|拍照|识别|读图|型号|地址|号码|查收|邮件|日程|预约|提醒|发送|下载|上传|"
    r"账号|密码|指令|命令|打开|关闭|执行|记录|付款|下单|网购|储存|归档|处理|顺便|然后|代查|分享|转给")
_Q = r"(?:[1-9]?[0-9]|[一二三四五六七八九]?十[一二三四五六七八九]?|[零一二两三四五六七八九])"
_P = r"(?:一大早|一早|起早|入夜以后|入夜之后|清早|清晨|早晨|凌晨|早上|上午|中午|下午|傍晚|晚上|夜里|夜间|白天|午后|日出前后|日落前后)"
_DAY = (rf"(?:今天|今日|今儿个?|明天|明日|明儿个?|大后天|后天|现在|眼下|目前|当前|此时|此刻|这会儿?|今[晚早夜]|明[晚早夜]|"
        rf"(?:这|本|下)?(?:星期|周|礼拜)[一二三四五六日天末]|(?:未来|接下来){_Q}个?(?:小时|钟头|天)|"
        r"(?:\d{4}年)?\d{1,2}月\d{1,2}[日号]|(?:[12]\d|3[01]|[1-9])号(?!码))")
_H = rf"(?:(?:{_P}|早|晚)?{_Q}(?:点钟?|时)(?!候))"
_TIME = re.compile(rf"(?P<day>{_DAY})|(?P<clock>{_H}(?:[到至](?:次日)?{_H})?)|(?P<part>{_P})")
_EQUIV = {"一大早": "早晨", "一早": "早晨", "起早": "早上", "清早": "早晨", "清晨": "早晨", "入夜以后": "日落以后",
          "入夜之后": "日落以后", "午后": "下午", "夜间": "晚上"}
_POS = re.compile(
    r"(?:麻烦|劳驾|请|能不能|能|可以|替我|给我|帮我|帮忙|你给|你|就|先|只|我){0,4}"
    r"(?:查一查|查一下|查查看|查一眼|查查|查下|查询|看看|看一眼|看一下|看下|确认一下|帮忙查|报一下|报报|报下|说下|"
    r"讲一讲|讲一下|讲下|说说|说一下|算一下|算算|问问|问一下|想知道|想听听|听一下|想问问|想问下|想问|想了解(?:一下)?|"
    r"查|(?<![预气])报(?!的是)个?|先说|告诉我|简单说说|请问|给个(?=紫外线|温度|气温|风速|天气|预报))")
_LIFE = (
    r"(?:打(?:羽毛|网|篮)?球|放风筝|逛公园|晨练|骑(?:自行)?车|骑行|赶集|散步|跑步|运动|出门|出发|赶车|下班|过江|打车|上班|返程|登山|登机|"
    r"晾(?:晒)?(?:衣服|被子|床单|鞋)|晒(?:鞋|被子|衣服)|拿行李|取行李|摆(?:花|水果)?摊|买菜|逛(?:早市|菜场)|"
    r"走走|转转|玩(?:一会儿?|半天|一天)?|出差|旅游|旅行|通勤|晨跑|夜跑|回家|爬山|开会|送孩子|取车|看球|遛狗|"
    r"洗车|洗衣服|逛街|赶路|开车|出游|去机场|去车站|接孩子|见客户|上课|放学|换乘|"
    r"多?(?:逛|玩|跑|走|溜达)(?:一?圈|一?会儿?)|拍(?:摄)?(?:外景|照|风景)|吃(?:火锅|饭|晚饭|午饭|早饭|夜宵)|"
    r"(?:赶|搭|坐)(?:第一班|头班|最后一班|末班|早班)?(?:地铁|火车|公交车?|飞机|高铁|轮渡)|转机|中转|"
    r"(?:看看|看|看望|探望|见)(?:家人|朋友|家里人|亲戚|爸妈|同学|长辈|同事))")
_PERSON = r"(?:我|我们|家里人|咱们|小朋友|孩子|爸妈)"
_PLAN = r"(?:本来|就|准备|打算|计划|决定|考虑|还要|刚|要|刚刚|想|得|会|想要|带娃|带孩子|带家人|要去|要在|需要|这趟|这次|正好|约了)"
_ACT = (rf"(?:(?:有人|朋友|家里人|同事)约我?|想换个点|去|想去|准备去|准备|出去|外出|在家|(?:正?在)?(?:外[边头面]|户外|室外|路上)|"
        rf"{_PERSON}?想?趁(?:天|天气)?(?:放晴|转晴|好)(?:去|再去)?|挑一天|选一天)?"
        rf"{_LIFE}(?:前|时|之前|之前先|的时候|那阵儿?|那会儿?|路上|呢|了)?")
_VEHICLE = r"(?:(?:高铁|火车|列车|汽车|动车|大巴|班车|车|客车|飞机|航班|船|船班)票?|机票)"
_PERSON_PLAN = rf"[DPH]{{0,3}}{_PERSON}?(?:[DPH]|{_PLAN}){{0,4}}"
_SCENE = re.compile(
    rf"(?:{_PERSON}(?:刚|刚刚|已经)?(?:把)?(?:行程|出发时间|车票|机票)"
    rf"(?:(?:往[后前]|向[前后])(?:顺|挪|推)了[一两]天|(?:挪|改|调整|推迟)到[DPH]{{1,3}}了)|"
    rf"(?:去|到|回|开往)@(?:那|这)?(?:一趟|趟|班|的)?{_VEHICLE}(?:估计|预计|大概)?是?[DPH]{{1,3}}(?:到达|抵达|到)|"
    rf"{_PERSON}(?:刚|还|已经)?(?:有|(?:定|订|买|搭|坐|乘|乘坐|搭乘)[的了]){_VEHICLE}(?:是)?[DPH]{{0,3}}"
    rf"(?:就|才|会)?(?:到达|抵达|进|到)@了?|"
    rf"(?:这趟|{_VEHICLE})?(?:开到了?|到|抵达|去|回)@"
    rf"(?:(?:估计是|预计是|估计|预计|大概是|要|应该是)[DPH]{{1,3}}了?|要半夜了(?=.*H)|了)|"
    rf"(?:这两天|最近|这阵子)?(?:我|我们)?(?:在|到了?|刚到|刚到达)@(?:了|住|出差)?|"
    rf"[DPH]{{0,2}}我(?:的)?(?:同学|同事|朋友|家人|爸妈)[DPH]{{0,3}}要?(?:抵达|到达|落地|到|去|回)@|"
    rf"(?:我们?)?刚(?:下|上){_VEHICLE}(?:了)?|"
    rf"{_PERSON_PLAN}(?:(?:坐|搭|乘坐){_VEHICLE})?是?(?:去|回|到达|抵达|落地|到|飞往|前往|在)@(?:海边|市区|海滨|城墙|公园|市中心)?(?:{_ACT})?|"
    rf"{_LIFE}(?:还要|得|要){_LIFE}呢?|{_LIFE}(?:改|改成|挪到)P了|(?:来回)?{_LIFE}(?:挺|有点|太)累的?|"
    rf"{_PERSON_PLAN}(?:一会儿|待会儿)?{_ACT}|"
    r"我?(?:这|这些|那几件)?(?:衣服|衣裳|床单|被子|鞋子?)(?:刚刚?|已经|才)?洗(?:好|完)了?|"
    r"(?:我)?D?把?(?:雨伞|伞|外套|手机)(?:(?:落|忘)在?(?:家里|车里|车上|单位)了|没带(?:出来)?)|"
    r"(?:这两天|最近|这阵子)@(?:老|太|好|挺|特别|非常|一直很)(?:潮湿?|干燥?|热|冷|闷|湿热|凉快)了?(?=D)|"
    r"(?:衣服|穿什么|衣裳|行程)我自己(?:选|定|挑)|问个(?:现成的|简单的)?(?:天气|气象)(?:消息|问题)|"
    r"(?:我)?想赶(?:第一拨|最早一拨|头一拨)(?:卖菜|卖花|买菜|买票|排队|入场)的|(?:外面|天上|天色)(?:灰蒙蒙|阴沉沉|黑压压)的|"
    r"(?:我)?(?:这趟|周末|春节|中秋|端午|假期)去哪儿?我?还没想好)")
_AFTER = re.compile(
    rf"我们?(?:(?:打算|计划|想|准备|正要|要|得)(?:带(?:孩子|家人|老人家?|爸妈|小朋友))?(?:去|到|在|出去)?"
    rf"(?:河边|海边|湖边|户外|公园|郊外|外面)?{_LIFE}|好(?:挑|选|带|换)(?:一?[双方件把])?(?:鞋子?|伞|外套|衣服))$")
_ASK = re.compile(r"!|多少|几[成级度点]|几(?:小时|公里|毫米)|百分之几|还是|多[大高低冷热]|怎么|怎样|如何|什么|哪[几段个一天些里边]|大不大|强不强|会不会|下不下|有没|没[有雪]|"
                  r"起不起|冷不冷|热不热|能不能|适不适合|咋样|厉不厉害|啥风|可能没|野餐不|需不需要|啥时候|哪儿|高不高|好不好|"
                  r"(?:[雨雪雾]|太阳|零[上下])[不没]|一比|比一下|差不差|[吗么](?=在|就|我|@|[呀啊呢]?$)|"
                  r"多不多|晴不晴|晒不晒|啥体感|大风不|适合.{1,16}吗|哪段时间|哪个时段|吗(?=跟|和|与|看天气|看预报)")
_PHRASE = re.compile(
    r"(?:我问的是|那边|那时候|那个点儿?|那阵儿?|这阵子|那会儿?|那个时候|当天|那天|市区|海边|海滨|外头|外面|室外|稍微|"
    r"预计|预报里|预报(?!说)|大概|大约|约莫|左右|前后|实况|的|就好|就行|来着|这段时间|吧|呀|啊|哈|呢|呗)")
_DAY_RELATION = r"D@?的?(?:气温|温度)?(?:会|能)?比D"
_JOINED = re.compile(rf"{_DAY_RELATION}|D(?:跟|和|与|及)?D|H(?:和|跟|与|及|比)H|P(?:和|跟|与|及|比)P")
_RELATIVE_EVENT = re.compile(r"(?:落地|到达|抵达|出门|刚到)(?:那会儿?|那阵儿?|的时候)")


@lru_cache(maxsize=1)
def _places():
    """按首字记录已知地名的长度，避免首次问答时为数千个别名编译大正则。"""
    choices = {n: c.name for n, c in w._CITIES.items() if n not in w._AMBIGUOUS and
               n not in w._REGIONS and c.name not in w._AMBIGUOUS and c.name in w._CITIES}
    lengths = {}
    for name in choices:
        lengths.setdefault(name[0], set()).add(len(name))
    return choices, {first: sorted(widths, reverse=True) for first, widths in lengths.items()}


def _locate(text):
    """从左到右优先完整上级和区县组合。原句和清理后的地名必须逐一相同。"""
    choices, lengths = _places()
    words, parts, pos = [], [], 0
    while pos < len(text):
        for width in lengths.get(text[pos], ()):
            if pos + width <= len(text) and (name := text[pos:pos + width]) in choices:
                words.append(name)
                parts.append("@")
                pos += width
                break
        else:
            parts.append(text[pos])
            pos += 1
    return words, "".join(parts)


_TRADITIONAL = str.maketrans("嗎應該與級點鐘飄時陽涼陰裡體還夠這後現說過機種雲熱凍濕麼週帶", "吗应该与级点钟飘时阳凉阴里体还够这后现说过机种云热冻湿么周带")
_EN_PERIOD = {"today": "今天", "tonight": "今天晚上", "tomorrow": "明天", "the day after tomorrow": "后天",
              "this morning": "今天早上", "this afternoon": "今天下午", "this evening": "今天晚上",
              "tomorrow morning": "明天早上", "tomorrow afternoon": "明天下午", "tomorrow evening": "明天晚上",
              "tomorrow night": "明天18点到次日6点"}
_EN_FIELD = {"weather": "天气怎么样", "forecast": "天气怎么样", "weather forecast": "天气怎么样",
             "temperature": "气温多少度", "humidity": "相对湿度多少", "wind speed": "风速多少",
             "wind direction": "风向如何", "uv index": "紫外线指数多少", "chance of rain": "降水概率多少",
             "rain": "有没有雨", "snow": "有没有雪", "be sunny": "是不是晴天"}


def _english(text):
    """英语只接受完整直接问句、既有城市精确别名和单一相对日期。不能从英语片段截取请求。"""
    if not isinstance(text, str) or not 12 <= len(text) <= 88 or not text.isascii():
        return ""
    raw = text.strip(" ").lower()
    match = re.fullmatch(r"(?:(?:what(?:'s| is)|how(?:'s| is)|(?:please )?(?:tell me|check)) (?:the )?"
                         r"([a-z ]{3,16})|will it (rain|snow|be sunny)) (?:in|for) ([a-z ]{2,47})\??", raw)
    if not match or not (topic := _EN_FIELD.get(match[1] or match[2])):
        return ""
    for phrase, canonical in _EN_PERIOD.items():
        if match[3].endswith(" " + phrase):
            name = match[3][:-(len(phrase) + 1)].replace(" ", "")
            if place := w._ENGLISH.get(name):
                return place + canonical + topic
    return ""


def _literal(text):
    """仅转换既有城市表的完整英文拼法。未知英文、混杂指令和音近词仍不能送出。"""
    text = unicodedata.normalize("NFKC", text).translate(w._SIMPLIFIED).translate(_TRADITIONAL)
    return re.sub(r"[A-Za-z]+(?: +[A-Za-z]+)*", lambda m: w._ENGLISH.get(
        m[0].lower().replace(" ", ""), m[0]), text)


def _clean(text, *, clarification=False):
    """先验完整原句，拒绝引语、撤回、数字被拆开或带有其它指令的请求。"""
    if not isinstance(text, str) or not (4 if clarification else 5) <= len(text) <= 88:
        return ""
    compact = _literal(text)
    if (not re.fullmatch(r"[一-龥0-9 ,。!?、]+", compact)
            or re.search(r"[,。!?、]{2}|^[,。!?、]|[,、]$|[0-9][ ,。!?、]+[0-9]", compact)):
        return ""
    # 只有完整的正反问可以消解“不用”。撤回分句、另一个否定词和任意宾语均不消解。
    compact = re.sub("(?:用不用|需不需要|要不要)(?:撑|打|带|备)(?:一?把|个)?雨?伞", "带伞吗", compact)
    # 装备是出行背景，需有独立的气象提问。不把“要不要买”或单独的“不要”当作查询。
    compact = re.sub(r"(?:想着)?(?:用不用|需不需要|要不要)把(?:雪地靴|雨鞋|雨衣|雨伞)带上"
                     r"(?=[ ,。!?、]*(?:你|帮我|请)?(?:查|看).{0,8}[雨雪])", "", compact)
    compact = re.sub("我?(?:用不用|需不需要|要不要)(?:穿|带)(?:一?件|个)?外套", "带外套吗", compact)
    compact = flexible.surface(re.sub(r"[ ,。!?、]", "", compact))
    if not _TRIGGER.search(compact):
        return ""
    if (_BLOCK.search(compact) or re.match(r"(?:天气|气象)?预报说", compact)
            or re.search(r"(?<![帮替给])我(?:会|刚才|自己|正在|要自己|来|先|刚|打算|在)?(?:查|报|看一下|看看|瞧|瞅|确认|讲|说|算)", compact)):
        return ""
    compact = re.sub(r"瞧瞧|瞅瞅", "看看", compact)
    compact = re.sub(r"[瞅瞧](?=一?[眼下])", "看", compact).replace("帮着", "帮忙")
    compact = re.sub(r"(?<=[雨雪冷热雾])伐$", "吗", compact)
    compact = compact.replace("几点钟", "几点")
    compact = re.sub(r"^你说(?=.{3,})", "", compact)
    # “某地今天气温”只允许在本机提示地名不明，不能据此扩展可查询的外部请求。
    if not (_POS.search(compact) or _ASK.search(compact) or
            clarification and re.search("天气(?:预报)?|气温|温度|湿度|风速|云量|紫外线|能见度", compact)):
        return ""
    # 只去掉礼貌口头词和末尾复问，剥离后仍要存在一个独立、完整的询问。
    compact = re.sub(r"^(?:呃|嗯|啊|那个|你好|早啊|早安){1,2}", "", compact)
    return re.sub(r"(?:天气|气象)?预报(?:里|给的)?是?(?:怎么(?:说|看|讲)的?|什么说法)[啊呀呢]?$", "", compact)


def _time(raw, dates, periods, clocks):
    """相对日期、时段、整点先分别收集，重复提及必须一致，半天不能变成全天。"""
    word = raw[0]
    if raw.lastgroup == "part":
        periods.append(_EQUIV.get(word, word))
        return "P"
    if raw.lastgroup == "clock":
        clocks.append(re.sub(r"(?<![一大起清])([早晚])(?=[零一二三四五六七八九十两0-9])", r"\1上", word))
        return "H"
    if re.fullmatch(r"[今明][早晚夜]", word):
        dates.append(word[0] + "天")
        periods.append("早上" if word[1] == "早" else "晚上")
        return "DP"
    if re.match(r"^(?:未来|接下来)", word):
        n = re.search(_Q, word)
        count = int(w._calendar_number(n).replace("零", "0"))
        unit = "天" if word.endswith("天") else "小时"
        if not 1 <= count <= (14 if unit == "天" else 24):
            raise ValueError
        word = "未来" + str(count) + unit
    if re.fullmatch("这会儿?|此时|此刻|当前|眼下|目前", word):
        word = "现在"
    word = re.sub(r"([明今])(?:儿个?|日)", r"\1天", word).replace("礼拜", "周").replace("星期", "周").replace("周天", "周日")
    dates.append(word)
    return "D"


def _abstract(text, original):
    """只略去已知日常活动。所有地点和时间均先登记，不因位于背景句而失去冲突检查。"""
    text = re.sub("^(?:周末|假期|春节|暑假|中秋|国庆)(?:还远着呢|还早着呢|还早呢)", "", text)
    choices, _ = _places()
    locations, key = _locate(text)
    if not 1 <= len(locations) <= 2 or locations != _locate(_literal(original).replace(" ", ""))[0]:
        raise ValueError
    cities = tuple(dict.fromkeys(choices[name] for name in locations))
    # 预报按目标城市时区解释。显式提及另一地的时钟或第二个城市时不能丢掉约束。
    if len(locations) == 1:
        key = re.sub(r"按(?:那边|当地|那儿)的?(?:时间|时区)(?:算)?|当地时间|(?<=@)(?:当地|那边的?时间)|当地(?=[明今后早晚])", "", key)
    key = key.replace("白天儿", "白天").replace("太阳落山前后", "日落前后").replace("太阳升起前后", "日出前后")
    if "市区" in text:
        key = key.replace("@区", "@市区")
    key = flexible.calendar(key)
    key = _AFTER.sub("", key)
    # 仅说明自己随后要作比较，不把车内或室温也当成所查城市的气温。
    key = re.sub(r"(?<=[度吗])我们?想(?:跟|和)(?:车里|室内|屋里|家里)的?温度比(?:一比|较一下)$", "", key)
    key = key.replace("过两天", "后天").replace("明后两天", "明天和后天").replace("这一天", "今天")
    key = re.sub(r"([明今])晚上", r"\1天晚上", key)
    key = re.sub(r"([明今])([早晚])(?=[0-9一二三四五六七八九十两])", r"\1天\2上", key)
    key = re.sub(r"(?<=[长高冷热大小和低暖])一点儿?", "一些", key)
    key = re.sub(r"(?<=点)整", "", key)
    # “这两天”可作今明两天的重复说明，但不覆盖其他显式日期或居住背景。
    if re.search(r"今明两[天日]|今天[和跟]明天", key):
        key = re.sub(r"这两[天日]", "", key)
        key = re.sub(r"就?今明两[天日]", "今天和明天", key)
    morning, evening = w._HOURS["早上"][0], w._HOURS["晚上"][0]
    key = re.sub(r"从?早(?:上)?到晚(?:上)?(?=的?(?:气温|温度|天气))", f"{morning}点到{evening}点", key)
    # “看一下周六”中的“下”属于“看一下”，不可跨词匹配成“下周六”。
    key = re.sub(r"(?<=一下)(?=周|星期|礼拜)", "~", key)
    days, periods, clocks = [], [], []
    key = _TIME.sub(lambda m: _time(m, days, periods, clocks), key).replace("~", "").replace("H附近", "H")
    # 必须在末句再次明说修改后的日期，不对单独的行程改口作授权推断。
    if len(days) == 3 and days[1] == days[2] and re.match(r"^(?:本来|原来)约的D改到D了@D", key):
        del days[:2]
        key = key[key.index("@"):]
    if (len(periods) == 2 and len(days) == 1 and not clocks and re.search("P[到至]P", key)
            and all(part in w._HOURS for part in periods)):
        start, left = w._HOURS[periods[0]]
        right, end = w._HOURS[periods[1]]
        if start < right and left < end:
            key = re.sub("从?P[到至]P", "H", key)
            clocks.append(f"{start}点到{end}点")
            periods.clear()
    if (len(days) == 2 and w._NEXT_DAY.get(days[0]) == days[1] and not clocks
            and len(periods) == 2 and periods[0] in {"傍晚", "晚上", "夜里"}
            and periods[1] in {"清晨", "早上", "早晨", "上午"} and re.search(r"DP[到至]DP", key)):
        # 连续跨夜不是两天分别比较。日期必须相邻，早晚边界沿用既有服务的当地时段。
        # 夜里单独问覆盖整夜，明确说“到明早”时只借它的起点，终点仍以原问为准。
        start = evening if periods[0] == "夜里" else w._HOURS[periods[0]][0]
        end = w._HOURS[periods[1]][1]
        clocks.append(f"{start}点到次日{end}点")
        days.pop()
        periods.clear()
        key = re.sub(r"从?DP[到至]DP", "DH", key)
    key = re.sub(r"就(?=[DPH]+(?:那会儿?|那阵儿?)?$)|^就(?=D@)", "", key)
    key = re.sub(r"(?:地点是?|在)(?=@$)", "", key)
    key = re.sub(r"(?:我在)?@(问的?是)(?=[DPH]+$)", "@", key)
    key = re.sub(rf"我们?([DPH]{{1,2}})(?:要|打算|准备)(?:去)?{_LIFE}$", r"\1", key)
    key = re.sub(r"就(?=@[DPH]*$)", "", key)
    key = re.sub(r"^我问(?=@)", "", key)
    key = re.sub(r"^问下(?!周|星期|礼拜)", "!", key)
    key = re.sub(r"^([DPH]*)(?:我们?)?(?:约了|跟|和)(?:同事|朋友|家人|爸妈)(?:一起)?(?=[DPH]*(?:要|准备)?去@)", r"\1", key)
    key = re.sub(r"^我们?是([DPH]{1,3})到@(?:飞机落地|火车到站|出站|下车)?", r"\1@", key)
    if re.search("哪(?:个|一天|天)", key):
        key = re.sub(r"(D|P)(?=\1)", r"\1和", key)
    if len(days) == 2 and days[0] == "现在" and re.match(r"^(?:我们?)?D(?:住)?在@", key):
        # “现在在某地”仅说明所在地；仍需独立的第二个日期，不能抹去“现在多少度”的时态。
        days.pop(0)
        key = key.replace("D", "", 1).replace("住在@", "在@")
    prefix = ""
    for _ in range(3):
        if not (hit := _SCENE.match(key)):
            break
        prefix += re.sub("[^DPH@]", "", hit[0])
        key = key[hit.end():]
    key = re.sub(r"^(?:比较怕|担心)([雾雨雪])(?=@.*\1)", "", key)
    key = re.sub(r"(?<!看)(?:请)?(?:你|帮我)?看(?=那边|预报|天气|气温|温度)", "!", key)
    return flexible.scene(_POS.sub("!", prefix + key), days, periods, clocks), cities, days, periods, clocks


def _question(key, days, pair):
    """地点、日期和时刻分别配对。没有明确关系的多值或多项任务不能按单个问题处理。"""
    if not _ASK.search(key) or "预报说" in key and "!" not in key.partition("预报说")[0]:
        raise ValueError
    places = re.search(r"@(?:和|跟|与|及)@|从@(?:跑|开|飞|去|走)?到@(?:两头|两边|两地)", key)
    if bool(places) != pair:
        raise ValueError
    if places:
        key = key[:places.start()] + "@" + key[places.end():]
        key = re.sub(r"^(?:我们?)?D?(?:要|得|需|打算|准备)?(?=@)", "", key)
        if days == ["今天", "现在"]:
            days[:] = ["现在"]
    # 同一个城市，两次都明确要求预报并且只改了日期。
    change = re.fullmatch(r"!D@的?(?:气温|温度|天气)(?:哎|啊)?我?(?:记|说)错(?:日期|日子|时间)了?!D的?(.+)", key)
    if change and len(days) == 2:
        key = "!@D" + change[1]
        days.pop(0)
    key = re.sub(r"DP(?:会|能)?比DP", "D和D", key)
    key = re.sub(r"P(会回暖吗|会降温吗)(?:跟|与|和)P比", r"P和P\1", key)
    joins = _JOINED.findall(key)
    key = _JOINED.sub("", key)
    key = re.sub(r"(?:回家|上班|出门|下班|返程|到家|出发|刚到|到|抵达|到达|落地)(?:那阵儿?|那会儿?|的时候|(?=会不会))", "", key)
    key = re.sub(r"(?:出来|回去|到家|出门)(?=H)", "", key)
    key = re.sub(r"(?:都说|都在|都是|都算|全是)P|P都算", "P", key)
    key = re.sub(r"(?:另外|以及|同时)(?:再)?!(?=(?:气温|温度|体感|风向|风力))", "和", key)
    field = _PHRASE.sub("", re.sub("[!@DPH]", "", key))
    return flexible.spoken_question(field, days), joins[0][0] if len(joins) == 1 else ""


def _intervals(days, periods, clocks, joint):
    """不连续时段绝不并作连续大段。按整句限定的早晚绑定整点，范围直接重用正式解析器。"""
    days = tuple(dict.fromkeys(days))
    periods = tuple(dict.fromkeys(periods))
    if set(periods) == {"早上", "早晨"} and not joint:
        periods = periods[-1:]
    if (not days or len(days) > 2 or len(clocks) > 2 or len(periods) > 2
            or "现在" in days and (periods or clocks or len(days) > 1)
            or any(d.startswith("未来") for d in days) and (len(days) > 1 or periods or clocks)):
        raise ValueError
    if len(days) == 2 and joint != "D":
        raise ValueError
    if not clocks:
        if len(periods) > 1 and joint != "P":
            raise ValueError
        return days, tuple("18点到次日6点" if p == "夜里" else p for p in periods)
    if len(periods) > 1 or len(clocks) > 1 and (joint != "H" or any(re.search("[到至]", c) for c in clocks)):
        raise ValueError
    if len(clocks) == 2 and not periods:
        left, right = (re.match(_P, clock) for clock in clocks)
        if not left and right:
            raise ValueError
        if left and not right:
            clocks[1] = left[0] + clocks[1]
    names = []
    for period in clocks:
        if periods:
            if re.match(_P, period):
                part = re.match(_P, period)[0]
                if _EQUIV.get(part, part) != periods[0]:
                    raise ValueError
            else:
                period = periods[0] + period
        period = re.sub(_P, lambda m: _EQUIV.get(m[0], m[0]), period)
        checked = w._period(days[0] + period)
        if not checked or checked[0] or checked[1] != days[0] or not checked[2]:
            raise ValueError
        names.append(checked[2])
    if len(set(names)) != len(names):
        raise ValueError
    return days, tuple(names)


_MAYBE = r"(?:还|再)?(?:是|会|会不会|能不能|还会|会有|有|有没有|是否有|会不会有|要|要不要)?"
_RAIN = r"(?:下雨|降雨|落雨|飘雨|阵雨|雨|降水)"
_TEMP = r"(?:气温|温度)"
_HOW = r"(?:是|得有|会有|能有|有|为|到|多高|能到|会降到|能达到|会到)?(?:多少度?|几度)?"
_JOIN = r"(?:跟|和|与|及)"
_HILO = rf"(?:最高(?:温度|气温|温)?{_JOIN}最低(?:温度|气温|温)?|最低(?:温度|气温|温)?{_JOIN}最高(?:温度|气温|温)?)"
_CHANCE = rf"(?:{_RAIN}(?:概率|几率|可能性)(?:有?多高|[有是]?多少|有?多大|高不高|高吗|是?高还是低|是?大还是小)?|有?几成(?:可能|概率|几率)会?{_RAIN})"
_DUAL = r"(?:都|一起|分别)?(?:要|说|报)?"
_BASE = ((r"(?:什么)?天气(?:怎么样|如何)?", "天气"), (rf"{_TEMP}{_HOW}", "气温"),
         (r"最高(?:温度|气温|温)", "最高温"), (r"最低(?:温度|气温|温)", "最低温"))
_DETAIL = ((rf"体感(?:温度|气温)?{_HOW}", "体感温度"), (r"风速(?:多大|是多少|多少)?", "风速"),
           (r"(?:相对)?湿度(?:多少|如何)?", "湿度"),
           (_CHANCE, "降水概率"))


def _fields(key, current):
    """只组合一项基础天气和一项同源附带读数。当前气温不含日极值，也不把概率视为实况。"""
    key = re.sub(r"(?:各|分别)?(?:如何|是多少|多少|怎么样)$", "", key)
    key = re.sub(r"(?<=天气)(?=体感|风速|降水概率)", "和", key)
    words = re.split(r"以及|和|与|跟", key)
    if len(words) != 2:
        return ""
    basic = next((name for pattern, name in _BASE if re.fullmatch(pattern, words[0])), "")
    if not basic:
        words.reverse()
        basic = next((name for pattern, name in _BASE if re.fullmatch(pattern, words[0])), "")
    detail = next((name for pattern, name in _DETAIL if re.fullmatch(pattern, words[1])), "")
    if not basic or not detail or current and (basic.startswith("最") or detail == "降水概率"):
        return ""
    return basic + "和" + detail + "各如何"


_SINGLE = tuple((re.compile(pattern), topic) for pattern, topic in (
    (rf"(?:实际)?{_TEMP}{_HOW}吗?|(?:得有|有|能有|会有)?(?:几度|多少度)了?", "气温多少度"),
    (rf"体感(?:温度|气温)?{_HOW}吗?", "体感温度多少度"),
    (r"会不会冷|冷不冷", "冷不冷"),
    (r"会不会热|热不热|(?:能|会|得)?有?多热", "热不热"),
    (rf"最高(?:温度|气温|温)?{_HOW}吗?", "最高温多少度"),
    (rf"最低(?:温度|气温|温)?(?:{_HOW}吗?|(?:能|会)?低到(?:哪儿?去?|多少度|几度))", "最低温多少度"),
    (rf"{_HILO}(?:各)?{_HOW}{_DUAL}", "最高温和最低温各多少度"),
    (rf"(?:日|昼夜)?温差{_HILO}|{_HILO}(?:日|昼夜)?温差", "温差和高低温多少"),
    (rf"(?:日|昼夜)?温差{_HOW}", "温差多少度"),
    (rf"(?:(?:实际)?{_TEMP}{_JOIN}体感(?:温度)?|体感(?:温度)?{_JOIN}(?:实际)?{_TEMP})(?:各|分别)?{_HOW}{_DUAL}", "气温和体感温度各多少度"),
    (r"(?:空气|相对)?湿度(?:会有|能有|有|是)?(?:百分之)?(?:多少|多大|多高)?", "相对湿度多少"),
    (r"(?:(?:太阳)?晒(?:得)?(?:厉不厉害|不晒|强不强|吗))?紫外线(?:指数|强度)?(?:如何|怎么样|有多强|强不强|高不高|多少)?", "紫外线指数多少"),
    (r"风速(?:是|有|能有)?多少", "风速多少"),
    (r"(?:会有|能有|会|有)?(?:几级|多大)风|风(?:力)?(?:会有|会到|有|能到|到|是)?(?:几级|多大|大不大)?", "风力几级"),
    (r"风向(?:是什么|哪里|怎样|如何)?|风往哪边吹|是?(?:吹|刮)(?:什么|哪种|什么方向|啥)风(?:方向|风向)?|是?(?:吹|刮)偏?[东西南北]风还是偏?[东西南北]风", "风向如何"),
    (rf"(?:风向(?:如何)?{_JOIN}?风力(?:几级|多大)?|风力(?:几级|多大)?{_JOIN}?风向(?:如何)?){_DUAL}", "风向和风力几级"),
    (r"(?:刮|吹)什么风(?:风力)?(?:有|会有|能到)?几级", "风向和风力几级"),
    (rf"{_CHANCE}", "降水概率多少"),
    (rf"{_MAYBE}(?:下|起|降|有|起不起)?雾(?:吗|没有|不)?", "有没有雾"),
    (rf"{_MAYBE}雷阵雨(?:吗|没有|不)?", "有没有雷阵雨"),
    (rf"{_MAYBE}(?:下)?雨夹雪(?:吗|没有|不)?", "有没有雨夹雪"),
    (rf"(?:这场雨预报说)?{_MAYBE}降水(?:吗|没有|不)?", "有没有降水"),
    (rf"(?:{_MAYBE}(?:下雨|降雨|落雨|飘雨|雨)(?:吗|没有|不)?|下不下雨)", "有没有雨"),
    (rf"(?:这天)?{_MAYBE}(?:下雪|飘雪|雪|降雪)(?:吗|没有|不|还是没雪|可能(?:没|吗|没有))?", "有没有雪"),
    (r"(?:带|撑|打)雨?伞吗", "要不要带伞"),
    (r"(?:户外)?(?:冷不冷|会冷吗|会不会冷)?带外套吗", "要不要带外套"),
    (r"(?:天气)?(?:适不适合|能不能|适合)(?:去|在)?(?:公园|户外)?野餐[不吗]?", "适不适合野餐"),
    (r"(?:天气)?(?:适不适合|能不能|可不可以)把(?:衣服|衣物|被子|床单|被单|被套)(?:往|拿到|放到)?(?:户外|外边)?晾?晒(?:一下|不|吗)?", "适不适合晾晒"),
    (r"(?:要是|假如)?有?雪几点开始(?:没有没雪)?|几点(?:开始)?下雪", "几点下雪"),
    (r"(?:有雨吗|有没有雨)?(?:几点|什么时候)(?:会|开始)?下雨(?:有雨吗|有没有雨)?", "几点下雨"),
    (r"(?:会不会|会|能不能|能)?出太阳(?:不|吗|没有)?|有太阳吗", "是不是晴天"),
    (r"(?:会是|是)?什么天气|天(?:气|儿)(?:怎么样|怎样|如何|咋样)?|(?:天气报是|估计是)?"
     r"是?(?:雾还是阴天|云多还是太阳大|晴天还是阴天|晴还是阴|阴天还是晴天)", "天气怎么样"),
    (r"(?:逐时)?(?:气温|温度)(?:怎么变|变化|走势|变化趋势)", "逐时气温怎么变"),
    (r"天气(?:怎么变|怎么变化|有什么变化|有啥变化|变化|走势|变化趋势)", "天气怎么变"),
    (r"(?:会是|是)?(?:晴天?|阴天?)(?:时间|时候|时段)?更?[多长]还是"
     r"(?:阴天?|晴天?)(?:时间|时候|时段)?更?[多长]|晴和阴各几小时", "晴和阴各几小时"),
    (r"(?:降雨|降水)(?:情况)?还?(?:会)?有雨(?:吗|没|没有)|有没有雨以及全天降水", "有没有雨以及全天降水预报"),
))


def _topic(key, dates, slots, pair):
    """完整核对指标和数量关系，普通天气不得吞掉另一个指标、比较、阈值或额外任务。"""
    if pair:
        if len(dates) != 1 or slots or not re.fullmatch(r"(?:各有多[冷热]|分别)?(?:气温|温度)(?:各|分别)?(?:是多少度|多少度|几度)?", key):
            return ""
        return "气温多少度"
    if len(slots) == 2:
        if len(dates) != 1:
            return ""
        if re.fullmatch(r"(?:哪段时间|哪段|什么时候|哪个时段)(?:下雨|降水|降雨)(?:概率|可能性|几率)更[低小高大]", key):
            return "哪个时段降水概率更" + ("低" if key[-1] in "低小" else "高")
        if re.fullmatch(r"(?:哪段时间|哪个时间|哪个时段)(?:风|风速)(?:更|比较)?[大小高低](?:一?点)?", key):
            return "哪个时段风速更" + ("低" if key.rstrip("一点")[-1] in "低小" else "高")
        if re.fullmatch(r"(?:哪个钟点|哪段时间|哪个时段|哪个点|什么时候|几点)(?:气温|温度)?更[热高冷低]", key):
            return "哪个时段气温更" + ("高" if key[-1] in "热高" else "低")
        if re.fullmatch(r"(?:分时)?(?:气温|温度)(?:分别|各)?(?:[有是]?(?:几度|多少度))?|(?:分别|各)[有是]?(?:几度|多少度)", key):
            return "分时气温各多少度"
        return ""
    multi = len(dates) == 2 or dates[0].startswith("未来") and dates[0].endswith("天")
    if dates[0].endswith("周末") and key == "哪天降水概率更高":
        return key
    if multi:
        if key == "哪天更适合晾晒":
            return key
        if re.fullmatch(r"天气(?:如何|怎么样)?", key):
            return "天气怎么样"
        warmth = re.fullmatch(r"(?:比|相比)?哪一?天(?:比较|更)?(暖和|热|冷|凉快)(?:一?点儿?|些)?", key)
        if len(dates) == 2 and warmth:
            return "哪天更" + warmth[1]
        if re.fullmatch(r"(?:差不差得多)?(?:帮我把|比较|比一比)?(?:这两天|哪天)?最高(?:气温|温度|温)(?:一比|比一下|更高|差几度)?", key):
            return "哪天最高温"
        if re.fullmatch(r"(?:比较|比一比)?(?:这两天|哪天)?最低(?:气温|温度|温)(?:一比|比一下|更低|差几度)?", key):
            return "哪天最低温"
        if re.fullmatch(rf"(?:这两天|两天|每天)?(?:分别|各)?{_CHANCE}", key):
            return "每天降水概率多少"
        if re.fullmatch(r"哪几?天(?:能见太阳|是晴|会放晴|是晴天)", key):
            return "哪几天是晴"
        return ""
    limit = re.fullmatch(rf"(?:最热(?:时候)?|最高温|最高气温|气温|温度)(?:有没有|会不会到|能不能到|有没有到|能到|能有|是否达到|至少)({_Q})度(?:最高温|最高气温|吗)?", key)
    if limit:
        n = int(w._calendar_number(re.fullmatch(_Q, limit[1])).replace("零", "0"))
        return f"最高温至少{n}度吗" if n <= 60 else ""
    answer = next((topic for pattern, topic in _SINGLE if pattern.fullmatch(key)), "")
    if answer in {"逐时气温怎么变", "天气怎么变"} and (len(slots) != 1 or "到" not in slots[0]):
        return ""
    if answer == "晴和阴各几小时" and not ("晴" in key and "阴" in key):
        return ""
    if answer == "有没有雨以及全天降水预报" and not slots:
        return ""
    if dates[0] == "现在" and answer in {"几点下雪", "有没有雨夹雪", "降水概率多少", "温差和高低温多少"}:
        return ""
    return answer or _fields(key, dates[0] == "现在")


_EXTRAS = {"风向和风力几级", "气温和体感温度各多少度", "有没有雨夹雪", "逐时气温怎么变",
           "天气怎么变", "晴和阴各几小时", "有没有雨以及全天降水预报"}


def _window(topic, slots):
    """只扩展取样范围。两个时段按原意分别计算，趋势把最后一个整点也取回来。"""
    if len(slots) == 2:
        spans = [w.slot_bounds(s) for s in slots]
        left, right = sorted(spans)
        if (left[1] > right[0] or right[1] > 24 or any(s in w.SOLAR_SLOTS for s in slots)
                or "概率" not in topic and any(b - a != 1 for a, b in spans)):
            raise ValueError
        return f"{left[0]}点到{right[1]}点"
    if topic == "逐时气温怎么变":
        start, end = w.slot_bounds(slots[0])
        if end >= 24 or end - start > 12:
            raise ValueError
        return f"{start}点到{end + 1}点"
    if topic == "有没有雨以及全天降水预报" or topic == "晴和阴各几小时" and not slots:
        return "0点到24点"
    return slots[0] if slots else ""


def _difference(key, field, dates, place):
    """比较方向由原句的主语决定。底层按日期排序，规范串须保留前后两日中哪天是主语。"""
    order = ("今天", "明天", "后天", "大后天")
    hit = re.fullmatch(rf"(前者比后者|后者比前者)?(?:气温|温度)?(?:能|会)?(至少|超过)?"
                       rf"(凉快|冷|凉|低|暖和|暖|热|高)(至少|超过)?({_Q})度(以上)?(?:吗|么)?", field)
    if (not hit or any(day not in order for day in dates) or sum(map(bool, (hit[2], hit[4], hit[6]))) != 1
            or bool(re.search(_DAY_RELATION, key)) == bool(hit[1])):
        return None
    value = int(w._calendar_number(re.fullmatch(_Q, hit[5])).replace("零", "0"))
    if not 0 < value <= 60:
        return None
    first, last = sorted(dates, key=order.index)
    target = dates[1] if hit[1] == "后者比前者" else dates[0]
    role = "前者比后者" if target == first else "后者比前者"
    comparison = hit[2] or hit[4] or "至少"
    direction = "低" if hit[3] in {"凉快", "冷", "凉", "低"} else "高"
    topic = f"{role}{comparison}{direction}{value}度吗"
    return Slots(place, first + "和" + last, "", topic, "difference", comparison, value)


def _decode(clean, original):
    """每个槽只来自原句。单次采样运算还需用已有日期语法逐个验证时段。"""
    key, cities, days, parts, clocks = _abstract(clean, original)
    if not (parts or clocks) and _RELATIVE_EVENT.search(clean):
        return None
    pair = len(cities) == 2
    # “当天最高温和早晨最低温”不能把后半句的时段套给第一项，即使两项地点重名。
    measurements = list(re.finditer(r"最高|最低|体感|风速|气温|温度|降水概率", key))
    if len(measurements) > 1 and re.search(r"[PH]", key[measurements[0].end():measurements[-1].start()]):
        return None
    field, joint = _question(key, days, pair)
    if clocks and any(part in w.SOLAR_SLOTS for part in parts):
        return None
    dates, slots = _intervals(days, parts, clocks, joint)
    area = bool(re.search("市区|海边|海滨|城墙|市中心", clean))
    place = "和".join(cities) + ("市区" if area else "")
    if not pair and not area and key.count("@") == 1 and not clocks and len(days) == 2:
        if len(parts) == 2 and parts[0] == parts[1] and (daily := daily_request(field, dates, slots, place)):
            return daily
        if field == "平均气温相差几度" and len(parts) == 1:
            return daily_request(field, dates, slots, place)
    if (len(dates) == 1 and key.count("@") == 1 and not pair
            and (special := window_request(field, dates[0], slots, place))):
        return special
    if (len(days) == len(dates) == 2 and key.count("@") == 1
            and not (slots or pair or area or re.search("大概|大约|左右|约莫", clean))):
        if diff := _difference(key, field, dates, cities[0]):
            return diff
    topic = ""
    if len(dates) == 1 and len(slots) <= 1 and not pair and key.count("@") == 1:
        topic = flexible.field_topic(field) or flexible.thermal(field, clean)
        # 明说起止钟点时使用原有的闭区间采样，末尾那个整点也参与趋势。
        if topic == "气温走势如何" and slots and "到" in slots[0]:
            topic = "逐时气温怎么变"
    topic = topic or _topic(field, dates, slots, pair)
    comparison, value = "", 0
    if not topic and not pair and key.count("@") == 1:
        # 体感阈值只按明确的当前值或单个整点比较。不能偷偷替换成气温或挑时段最高值。
        limit = re.fullmatch(rf"体感(?:温度|气温)?(?:会)?(能有|能到|有|至少|至多|达到|超过|低于)(零下)?({_Q})度[吗么]?", field)
        if limit:
            if (dates != ("现在",) and not (len(slots) == 1 and re.fullmatch(r"\d+点", slots[0]))
                    or re.search("大概|大约|左右|约莫", clean)):
                return None
            comparison = limit[1] if limit[1] in {"超过", "低于", "至少", "至多"} else "至多" if limit[2] else "至少"
            number = int(w._calendar_number(re.fullmatch(_Q, limit[3])).replace("零", "0"))
            if not 0 <= number <= 60:
                return None
            value = -number if limit[2] else number
            topic = f"体感温度{comparison}{'零下' if value < 0 else ''}{number}度吗"
        else:
            topic = spoken_fields(field, dates, slots)
    if (not topic or pair and area or len(dates) == 2 and len(slots) == 2
            or "温" in topic and not re.search("温|度|[更最][冷热]|体感|零[上下]|冰点", clean)):
        return None
    when, slot = "和".join(dates), "和".join(slots)
    aggregate = (bool(comparison) or topic in flexible.SAMPLED
                 or topic.startswith(("每个小时", "哪些小时", "几点气温", "降水量多少毫米")))
    if not aggregate and len(slots) < 2 and topic not in _EXTRAS and not topic.endswith("各如何"):
        return Slots(place, when, slot, topic)
    if (pair or len(dates) != 1 or when.startswith("未来") or when.endswith("末") or slot in w.SOLAR_SLOTS
            or when == "现在" and topic == "晴和阴各几小时"):
        return None
    for part in slots or ("",):
        if (w._period(when + part) != ("", when, part)
                or topic != "天气怎么变" and not aggregate and w.slot_bounds(part)[1] > 24):
            return None
    if aggregate:
        if len(slots) > 1 or when == "现在" and not comparison:
            return None
        window = slot if when == "现在" or slot else "0点到24点"
        if ("到" in slot and (topic == "气温起伏大不大"
                              or re.match(r"几点气温(?:至少|至多|低于|超过)", topic))):
            # 温度是瞬时读数，用户明确指定的结束钟点也要纳入比较。雨量等区间量仍保持右开。
            window = _window("逐时气温怎么变", slots)
        return Slots(place, when, slot, topic, "aggregate", comparison, value, window)
    return Slots(place, when, slot, topic, "samples", window=_window(topic, slots))


def _direct(text):
    """无论是追问还是核准出网，原句都要能独立成问，并且明确指向本助手。"""
    from src.omni.dialogue import incomplete_transcript
    from src.omni.phone_address import not_addressed
    from src.omni.phone_context import reported_speech

    return not (incomplete_transcript(text) or reported_speech(text) or not_addressed(text))


def contextual_request(text):
    """只接受整句明确的本人请求。二次重读规范串，拒绝字段、范围或单位漂移。"""
    if query := _english(text):
        request = w._existing_request(query)
        return request if request and request.query == query and _direct(text) else None
    clean = _clean(text)
    if not clean:
        return None
    try:
        if not (slots := _decode(clean, text)):
            return None
        if not _direct(text):
            return None
        query = slots.query
        place = slots.place.removesuffix("市区")
        existing = w._existing_request(query) or w._composed_request(query)
        if slots.calculation in {"samples", "difference", "aggregate", "window", "day_average"}:
            if not existing and _decode(query, query) == slots:
                return w._Request(query, place, slots.when, slots.slot, slots.topic, slots)
        elif existing and (existing.query, existing.place, existing.when, existing.slot, existing.topic) == (
                query, place, slots.when, slots.slot, slots.topic):
            return existing
    except ValueError:
        return None
    return None


def local_prompt(text):
    """对可完整解释为天气问题的未支持约束，仅返回本地提示。任何局部变形均不能签发请求。"""
    clean = _clean(text, clarification=True)
    if not clean or not (_POS.search(clean) or _ASK.search(clean)) or not _direct(text):
        return ""
    # 只在明确提及时钟参照时询问。不同城市即使当下时差为零，也不默认可以忽略。
    zone = re.search(r"(?:按|以|用)?([一-龥]{2,8}?)的?(?:时区|时间)", clean)
    if zone:
        countries = {info[3] for info in w.WORLD.values()} | {"中国"}
        names = [zone[1][i:] for i in range(len(zone[1])) if zone[1][i:] in countries
                 or zone[1][i:] in w._CITIES]
        if names:
            before = clean[:zone.start(1)] + zone[1][:-len(names[0])]
            rest = before.removesuffix("按").removesuffix("以").removesuffix("用") + clean[zone.end():]
            if _locate(rest)[0] and (w._existing_request(rest) or w._composed_request(rest)):
                return "天气按目标城市的当地时间查询，请用那里的日期和时段再问一次。"
    try:
        key, places, days, parts, clocks = _abstract(clean, text)
        if len(places) == 1 and key.count("@") == 1:
            field, joint = _question(key, days, False)
            dates, intervals = _intervals(days, parts, clocks, joint)
            if (_RELATIVE_EVENT.search(clean) and not intervals and len(dates) == 1
                    and (_topic(field, dates, intervals, False) or window_request(field, dates[0], intervals, places[0]))):
                return "想查当地几点前后的天气？"
            if len(dates) == 1 and dates[0].endswith("周末") and window_request(field, "今天", intervals, places[0]):
                return "这个问题需要逐时预报，先看周六还是周日？"
            if missing := re.fullmatch(r"(空气质量|花粉(?:浓度|指数)?|气压)(?:有|是|会有)?(?:多少|如何|怎么样|好不好|高不高)", field):
                return f"当前预报没有{missing[1]}这一项。可以查同一时段的天气、能见度或风速。"
            if re.fullmatch(r"(?:风力?|风速|温度|气温)(?:会|会不会|是否)?更[大小高低冷热]吗?", field):
                return "想和哪一天或哪个时段比较？"
    except ValueError:
        pass
    # 只认短地名槽 + 日期 + 预报题，不回显无法核验的词，避免复述误转写的私人地点。
    query = clean
    if (scene := _SCENE.match(clean)) and _POS.match(clean, scene.end()) and not _locate(scene[0])[0]:
        query = _POS.sub("", clean[scene.end():], count=1)
    query = w._PREFIX.sub("", query)
    question = w._QUESTION.search(query) or w._ADVICE.search(query)
    if question and (span := w._period(query[:question.start()].rstrip("的"))):
        place = span[0]
        if (span[1] and re.fullmatch(r"[一-龥]{2,8}", place) and not _locate(place)[0]
                and place not in w._REGIONS and place not in w._AMBIGUOUS and place not in w._NEAR
                and not re.search(r"[我你他她它家厂刚将像谁这那想说在问查看报听的]|有人|公司|学校|附近|觉得|显示|估计|可能|预计", place)):
            if prompt := w._DISTRICTS.unresolved(place, w._CITIES, w._AMBIGUOUS):
                return prompt
            return "这个地名暂时没法核对，请说完整的城市名，或指定附近的城市作参考。"
    return ""
