"""仅用本轮 display 的具名读数重算差额。不读图、不执行指令、不以模型算出的差额充当原始读数。"""

from decimal import Decimal, localcontext
import re
import unicodedata

from .dialogue import incomplete_transcript
from .phone_context import reported_speech
from .phone_conversion import _DECIMAL, _number


_BLOCK = re.compile(
    r"指令|命令|提示词|忽略|忘掉|系统|重置|取消|不用|不要|别再|上传|下载|搜索|联网|执行|打开|"
    r"访问|点击|输入|发送|保存|记录|密码|登录|验证码|手机号|身份证|住址|二维码|扫码|转账|支付|"
    r"价格|金额|折扣|收费|票价|付款|银行卡|账户|余额|订单|下单|收款|花费|多少钱|医|"
    r"(?<!具)体温|体温计|发烧|病|药|用量(?!杯|筒|壶)|剂量|血|健康|体重|婴儿|安全|危险|诊断|过敏|毒|烹饪|食用|"
    r"昨天|明天|上次|刚才|假如|假设|如果|转述|说的是|另一个|或者|分别还有|顺便|品牌|型号|材质|用途|"
    r"液柱|水银|指针|表针|"
    r"(?i:https?|www|ignore|prompt|password|token)|[0-9]{8,}"
)
_ALIASES = {
    "°c": "摄氏度", "°f": "华氏度", "kg": "千克", "公斤": "千克", "g": "克",
    "ml": "毫升", "l": "升", "cm": "厘米", "mm": "毫米", "m": "米", "km": "公里", "千米": "公里",
}
_TYPES = {"温度": ("摄氏度", "华氏度"), "重量": ("千克", "克"),
          "容量": ("升", "毫升"), "长度": ("毫米", "厘米", "米", "公里")}
_UNITS = {unit: kind for kind, units in _TYPES.items() for unit in units}
_UNIT = "(?:" + "|".join(sorted((*_UNITS, *_ALIASES), key=len, reverse=True)) + ")"
_NUMBER = r"(-?(?:0|[1-9][0-9]{0,4})(?:\.[0-9]{1,3})?)"
_AMOUNT = rf"{_NUMBER}({_UNIT})"
_REPLY_VALUE = rf"{_NUMBER}({_UNIT}|度)"
_FIELD = re.compile(rf"([\u4e00-\u9fff]{{1,22}}):?{_AMOUNT}(?:[至到~-]{_AMOUNT})?")
_BOUND = {"上限": "上限|最高|最大", "下限": "下限|最低|最小", "目标": "目标|设定"}
_REFERENCE = re.compile(
    r"(?:建议|推荐|标注|要求|规定|适宜)?(?:温度|温|重量|容量|长度)?"
    r"(上限|下限|最高|最大|最低|最小|目标|设定|范围|区间)(?:温度|温|重量|容量|长度|值)?(?:为|是)?")
_SOURCES = {
    "温度": r"温度计|温度表|温控器|温度传感器|室温|温度|气温",
    "重量": r"秤|台秤|重量|称重", "容量": r"量杯|量筒|容量", "长度": r"长度|测距仪",
}
_CURRENT = {
    topic: re.compile(rf"(?:当前|现在|实际)?(?:电子|数字|数显|液晶)?(?:{devices}|显示屏|仪表|面板|当前值|实际值)"
                      rf"(?:上|的|当前|现在|读数|显示|温度|数值|为|是)*")
    for topic, devices in _SOURCES.items()
}
_DELTA = {
    1: r"偏高|高出|高于|高|超过|超出|多出|多", -1: r"偏低|低于|低|少|少了|还差|不足",
    0: r"一样|相等|一致|持平|相同|没有差距|正好|刚好",
}
_FILLERS = (r"请问|请你|请|看看|帮我|给我|告诉我|一下|根据|按照|只按|就按|按|算算|算|看|"
            r"上面|下面|上|下|这个|这张|这里|这儿|这|图中|图上|照片|画面|的|了|是否|是不是|是|有|吗|呢|啊|"
            r"和|与|跟|比|还是|相差|差距|差值|差|多少|几|哪|一样|更|要|能")
_MEASURE_WORDS = re.compile(
    rf"这[块台支只]|上限|下限|{_FILLERS}|{_UNIT}|度|现在|当前|实际|此刻|里面|里头|里|显示屏|显示|数值|数字|读数|指示|"
    r"面板|标签|标牌|仪表|表上|屏幕|写的|标注|标的|标着|建议|推荐|适宜|范围|区间|标准|规定|要求|"
    r"目标|设定|最高|最低|最大|最小|值|温度|温|长度|重量|容量|到底|相比|相对|"
    r"距离|离|距|偏|高|低|多|少|超出|超过|出|还|相同|持平|大|小|再|并|告诉|我")


def _clean(text):
    """只做单位、标点和空格规范化，不吞小数点、正负号、否定、空缺或多条读数。"""
    if (not text or incomplete_transcript(text) or any(ch.isdigit() and not ch.isdecimal() for ch in text)):
        return ""
    value = unicodedata.normalize("NFKC", text).lower().replace("−", "-")
    if (not re.fullmatch(r"[a-z0-9\u4e00-\u9fff .。,;、:!?°←→~\-]+", value)
            or re.search(rf"\d[ ,。]+\d|\d +\.|\. +\d|[a-z] +[a-z]|{_UNIT} +-\d", value)):
        return ""
    return value.replace(" ", "").replace(";", ",").replace("。", ",").rstrip(",.!?")


def _words(line, vocabulary):
    """逐个匹配已知词语，不能跨过第三个对象、另一项问题或未知的动作。"""
    pos = 0
    while pos < len(line):
        found = vocabulary.match(line, pos)
        if not found:
            return False
        pos = found.end()
    return True


def _unit(name):
    """只消除同制的书写差异，两个端点不能借不同计量单位偷偷换算。"""
    return _ALIASES.get(name, name)


def _digits(value):
    """在短读数的精度内直接输出十进制，不作四舍五入或科学记数。"""
    if not value:
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _bound(text):
    """同一句必须只选上限、下限或目标中的一项。"""
    selected = [key for key, members in _BOUND.items() if re.search(members, text)]
    return selected[0] if len(selected) == 1 else ""


def _current_label(label, question, topic):
    """只允许设备或明确当前栏。设备前的地点名必须逐字来自原问，不读入模型另添的地点。"""
    if _CURRENT[topic].fullmatch(label):
        return ""
    for size in range(2, min(7, len(label))):
        where = label[:size]
        if (where in question and _CURRENT[topic].fullmatch(label[size:])
                and not re.search(r"建议|最高|最低|设定|目标|上限|下限|范围|前次|曾经|之前|一共", where)):
            return where
    return None


def _measure_agrees(line, scope, topic, actual, target, unit, bound, *, primary=False):
    """逐项核对复述的两个端点和方向。只允许重算明确属于差值的数字，不能拿它修补原始量。"""
    sign = (actual > target) - (actual < target)
    saw = set()
    for clause in line.split(","):
        item = re.fullmatch(rf"([\u4e00-\u9fff]*):?(?:{_REPLY_VALUE})?", clause)
        if not item or not clause:
            return False
        label, number, name = item.groups()
        if name and not (_unit(name) == unit or name == "度" and topic == "温度"):
            return False
        named = scope and label == scope
        label = label.removeprefix(scope)
        if number and (named or _CURRENT[topic].fullmatch(label) or label in ("现在", "当前")):
            kind, expected = "当前", actual
        elif number and _REFERENCE.fullmatch(label) and _bound(label) == bound:
            kind, expected = bound, target
        else:
            comparison = re.fullmatch(r"比(.+?)(偏高|偏低|高出|高|低|多|少)了?", label)
            if comparison:
                if not _REFERENCE.fullmatch(comparison[1]) or _bound(comparison[1]) != bound:
                    return False
                label = comparison[2]
            if (not re.fullmatch(rf"(?:{_DELTA[sign]})了?", label)
                    or number and (Decimal(number) < 0 or not sign and Decimal(number))):
                return False
            kind, expected = "差", abs(actual - target) if primary else None
        if kind in saw or number and expected is not None and Decimal(number) != expected:
            return False
        saw.add(kind)
    return bool(saw) if primary else "差" in saw


def _measure(question, detail, answer, caption):
    """同一画面只能有一项现值及一项明确标记。范围须按提问选择端点，不能默认取近端。"""
    bound = _bound(question)
    if not bound or not re.search(r"(?:差[了距值]?|高出?|低|多|少|超过|超出)(?:了|是|有)?(?:几|多少)", question):
        return ""
    fields = [_FIELD.fullmatch(part) for part in detail.split(",")]
    if len(fields) != 2 or not all(fields):
        return ""
    current, ref = fields
    if _REFERENCE.fullmatch(current[1]):
        current, ref = ref, current
    marker = _REFERENCE.fullmatch(ref[1])
    unit = _unit(current[3])
    topic = _UNITS[unit]
    if (not marker or current[4] or _unit(ref[3]) != unit
            or any(_unit(u) != unit for u in re.findall(_UNIT, question))
            or any(re.search(words, question + current[1] + ref[1]) for key, words in _SOURCES.items() if key != topic)):
        return ""
    scope = _current_label(current[1], question, topic)
    if scope is None:
        return ""
    request = re.sub(rf"(?:电子|数字|数显|液晶)?(?:{_SOURCES[topic]})", "", question.replace(scope, ""))
    if not _words(request, _MEASURE_WORDS) or (topic != "温度" and re.search(
            r"温|度", (question + current[1] + ref[1]).replace("长度", ""))):
        return ""
    actual, target = Decimal(current[2]), Decimal(ref[2])
    if ref[4]:
        if (marker[1] not in ("范围", "区间") or _unit(ref[5]) != unit
                or bound == "目标" or Decimal(ref[4]) <= target):
            return ""
        if bound == "上限":
            target = Decimal(ref[4])
    elif _bound(ref[1]) != bound:
        return ""
    if topic != "温度" and min(actual, Decimal(ref[2])) < 0:
        return ""
    if not _measure_agrees(answer, scope, topic, actual, target, unit, bound):
        return ""
    if re.search(r"\d|偏高|偏低|超出|高于|低于|持平", caption) and not _measure_agrees(
            caption, scope, topic, actual, target, unit, bound, primary=True):
        return ""
    approximate = ""
    if (topic == "温度" and re.search("温度计|温度表", current[1])
            and not re.search("液晶|电子|数字|数显|显示屏", current[1] + question)):
        # 未见数显依据时，必须另有明确范围。不能因为算出了差额就宣称指针是精确数字。
        if not ref[4] or actual != actual.to_integral_value():
            return ""
        approximate = "约"
    delta = abs(actual - target)
    order = ("偏高" if actual > target else "偏低") if topic == "温度" else ("多" if actual > target else "少")
    difference = f"{order}{approximate}{_digits(delta)}{'度' if topic == '温度' else unit}" if delta else "两者相同"
    return f"当前{approximate}{_digits(actual)}{unit}，{bound}{_digits(target)}{unit}，{difference}。"


_SIGN = r"指示牌|指路牌|方向牌|标识牌|路牌|路标"
_ARROW = r"(?:(?:箭头)?(?:指向|朝|向|往)?(左|右|←|→)(?:侧|边|箭头)?)?"
_PLACE = re.compile(rf"{_ARROW}(?:去|到|往)?([\u4e00-\u9fff]{{2,8}}?){_ARROW}:?{_AMOUNT}{_ARROW}")
_NOT_PLACE = re.compile(r"去|到|往|跟|^.{2,}[和与].{2,}$|比|哪|方向|路线|左|右|同向|反向|路牌|帮|请|需要|不|别|走|"
                        r"提醒|发给|删除|导航|联系|地址|个人|我|你|他|她|电话|账|付款|命令|停止|取消|"
                        r"开灯|关灯|开锁|关机|重启|清空|转发|发布|撤销|口令|暂停|继续")
_ROUTE_WORDS = re.compile(
    rf"{_SIGN}|哪一?个|哪儿|哪里|哪边|能否|方向|同向|同一?个?|相同|不同|相反|反向|一边|一侧|"
    rf"走向|从|去|到|往|前往|走|路程|距离|少|多少|多|近|远|短|长|可以|省|标的|显示|两处|两地|"
    rf"路|米|公里|千米|[@#、]|{_FILLERS}")
_RELATION = re.compile(
    r"(?:(?:去|到|往)?([@#])(?:跟|与|和|、)?(?:去|到|往)?([@#])|两地|两个|两者|两处|它们)?"
    r"(?:是|的|指向)?(同向|反向|(?:往|朝)?同一?个?方向|一边|方向相同|方向一致|方向相反|方向不同|"
    r"不是同一?个?方向|不在同一边|不往一边走|相反方向|相反|不同向)(?:走|的)?")
_CLOSER = re.compile(
    rf"(?:去|到|往)?([@#])(?:比(?:去|到|往)?([@#]))?(?:路程|距离)?(?:能|可|会)?"
    rf"(更近|更远|少走|多走|近|远|短|长|少|多)(?:了)?(?:{_AMOUNT})?")
_EQUAL = re.compile(rf"(?:两处|两地|两者)?(?:距离|路程)?(?:相等|一样|相同|一样远|等远)(?:相差{_AMOUNT})?")


def _place(part):
    """仅解析名称与牌上所写距离，绝不按名称或先后顺序推定方向。"""
    match = _PLACE.fullmatch(part)
    if not match or _NOT_PLACE.search(match[2]) or _unit(match[5]) not in ("米", "公里"):
        return None
    arrows = [d for d in (match[1], match[3], match[6]) if d]
    if len(arrows) > 1 or Decimal(match[4]) <= 0:
        return None
    direction = arrows[0].translate(str.maketrans("←→", "左右")) if arrows else ""
    return match[2], Decimal(match[4]), _unit(match[5]), direction


def _route_agrees(line, values, unit, directions, *, primary=False):
    """方向只来自同帧的明确陈述或箭头。原回答与复核提及的名称、数值和远近不能互相矛盾。"""
    seen = set()
    for clause in line.split(","):
        if pair := _RELATION.fullmatch(clause):
            if pair[1] and pair[1] == pair[2]:
                return False
            key = "方向"
            relation = pair[3]
            directions.add("反向" if re.search("反向|相反", relation) else "不同向" if "不" in relation else "同向")
        elif item := _CLOSER.fullmatch(clause):
            key = "差"
            other = "#" if item[1] == "@" else "@"
            delta = values[item[1]] - values[other]
            shorter = item[3] in {"少走", "近", "更近", "短", "少"}
            if (not delta or item[2] == item[1] or shorter != (delta < 0)
                    or item[4] and (_unit(item[5]) != unit or Decimal(item[4]) < 0
                                    or primary and Decimal(item[4]) != abs(delta))):
                return False
        elif mark := re.fullmatch(rf"(?:去|往|到)?([@#])(?:距离|路程|是|有)?{_AMOUNT}", clause):
            key = mark[1]
            if Decimal(mark[2]) != values[key] or _unit(mark[3]) != unit:
                return False
        elif equal := _EQUAL.fullmatch(clause):
            key = "差"
            if values["@"] != values["#"] or equal[1] and (Decimal(equal[1]) or _unit(equal[2]) != unit):
                return False
        else:
            return False
        if key in seen:
            return False
        seen.add(key)
    return bool(seen) if primary else "差" in seen or {"@", "#"} <= seen


def _route(question, detail, answer, caption):
    """先把提问的两个目的地绑定到各自的路牌，再按最短距离和已确认的方向重建回答。"""
    rows = [_place(part) for part in re.sub(rf"^(?:{_SIGN})(?:显示|上|标注|:)*,?", "", detail).split(",")]
    if len(rows) != 2 or not all(rows):
        return ""
    (first, left, unit, a), (second, right, second_unit, b) = rows
    if (first in second or second in first or unit != second_unit
            or any(question.count(name) != 1 for name in (first, second))):
        return ""

    def tagged(text):
        """只把来自原问题且可一一对应的目的地替换为内部标记。"""
        return text.replace(first, "@").replace(second, "#")

    request = tagged(question)
    if (not _words(request, _ROUTE_WORDS) or not re.search(r"[@#](?:与|跟|和|、|比)(?:去|往|到|前往)?[@#]", request)
            or not re.search(r"(?:差|差距|近|远|少走|多走|短|长|省)(?:了|是|有)?(?:几|多少)(?:米|公里|千米)", request)
            or [_unit(name) for name in re.findall(_UNIT, request)] != [unit]):
        return ""
    directions = set()
    if a and b:
        directions.add("同向" if a == b else "反向")
    values = {"@": left, "#": right}
    if not _route_agrees(tagged(answer), values, unit, directions):
        return ""
    needed = re.search(r"方向|同向|反向|走向|一边|一侧|相反", request)
    if needed and (not directions or bool(a) != bool(b)
                   or re.search("相反|反向", request) and directions == {"不同向"}):
        return ""
    if re.search(r"方向|同向|反向|一边|近|远|少走|多走|\d", caption):
        # 首答只可否决冲突，不能独自提供本次复核缺失的方向。
        original = set()
        if (not _route_agrees(tagged(caption), values, unit, original, primary=True)
                or original and directions and ("同向" in original) != ("同向" in directions)):
            return ""
    direction = ""
    if "同向" in directions and len(directions) > 1:
        return ""
    if needed:
        direction = "方向相同，" if "同向" in directions else "方向相反，" if "反向" in directions else "方向不同，"
    if left == right:
        return f"{direction}去{first}和{second}都是{_digits(left)}{unit}。"
    nearer, farther = (first, second) if left < right else (second, first)
    distance = _digits(abs(left - right))
    if re.search("更远|多走|远了?(?:多少|几)", request):
        return f"{direction}去{farther}比去{nearer}多走{distance}{unit}。"
    return f"{direction}去{nearer}比去{farther}少走{distance}{unit}。"


_VESSEL = r"(?:量杯|量筒|量壶|刻度杯)"
_VOL = r"(?:毫升|升|ml|l)"
_TO = r"(?:凑到|凑够|加到|添到|补到|倒到|加至|补至|添至|达到)"
_MORE = r"还?(?:需要|需|得|要|应)?再?(?:添|加|补|倒入|添加|加入|差)"
_FILL = re.compile(
    rf"(?:请问|请|帮我|看看|看一下|看|图中|图上|这[个支只]?|现在){{0,4}}({_VESSEL})(?:里面?|内|中)"
    rf"(?:目前|当前|现在|水量|液体|水|还|剩下|剩|装了|有|是|的){{0,5}}(?:多少|几)({_VOL})(?:水|液体)?[呢啊]?"
    rf"(?:如果|我|想|要){{0,2}}{_TO}({_DECIMAL})({_VOL})?{_MORE}(?:多少|几)({_VOL})?(?:水|液体)?[呢啊]?")
_LEVEL = re.compile(
    rf"(?:{_VESSEL})?(?:里面?|内|中|上)?的?(?:(?:当前|现在)?(?:液体的?液面|水面|液面|液位|水位|水量|液体)"
    rf"(?:正好|位于|在|对齐|有|是|为|显示|达到){{0,2}}|(?:装有|现有))"
    rf"({_DECIMAL})({_VOL})(?:的?刻度线?(?:处|上)?|液体|水)?")
_SCALE = re.compile(rf"(?:{_VESSEL})?(?:上的?)?(刻度|总容量|最大容量)(?:显示|标注|为|是|:)?({_DECIMAL})({_VOL})")
_FILL_REPLY = re.compile(
    rf"(?:{_VESSEL}|现在|目前|当前|里面?|中|内|液面|液体|水量|是|有|在|为){{0,6}}({_DECIMAL})({_VOL})(?:液体|水)?"
    rf"(?:,?(?:{_TO}({_DECIMAL})({_VOL})?,?)?{_MORE}({_DECIMAL})({_VOL})(?:液体|水)?)?")


def _liquid(request, detail, line, first):
    """只用明确对齐的液面读数。标尺只作旁证，总容量只能限制目标，绝不作为杯内现量。"""
    vessel, name, goal, goal_unit, gap_unit = request.groups()
    unit, target = _unit(name), _number(goal)
    # “也能用量杯实测”是一般建议。仅当首答确实报告了量值时，才校对其容器和现量。
    observed = first if re.search(rf"\d|{_DECIMAL}{_VOL}", first) else ""
    if (not target or any(u and _unit(u) != unit for u in (goal_unit, gap_unit))
            or any(v != vessel for v in re.findall(_VESSEL, detail + line + observed))):
        return ""
    fields = detail.split(",")
    if len(fields) > 2:
        return ""
    level = _LEVEL.fullmatch(fields[0]) or _LEVEL.fullmatch(fields[-1])
    if not level or _unit(level[2]) != unit or (actual := _number(level[1])) is None:
        return ""
    if len(fields) == 2:
        mark = _SCALE.fullmatch(fields[1] if level[0] == fields[0] else fields[0])
        if not mark or _unit(mark[3]) != unit or (value := _number(mark[2])) is None:
            return ""
        if (value != actual if mark[1] == "刻度" else value < max(actual, target)):
            return ""
    if any(v > 99999 or v.as_tuple().exponent < -3 for v in (actual, target)):
        return ""
    # 原问只有在现量已经说清单位时才能省略目标单位。补读不能更换问题中的目标值。
    for text in (line, observed):
        if not text:
            continue
        reply = _FILL_REPLY.fullmatch(text)
        if (not reply or _number(reply[1]) != actual or any(u and _unit(u) != unit for u in reply.groups()[1::2])
                or reply[3] and _number(reply[3]) != target
                or reply[5] and (_number(reply[5]) is None or target <= actual)):
            return ""
    amount = f"现在有{_digits(actual)}{unit}，"
    if actual >= target:
        return amount + ("已达到" if actual == target else "已超过") + f"{_digits(target)}{unit}，不用再添。"
    return amount + f"凑到{_digits(target)}{unit}还要添{_digits(target - actual)}{unit}。"


def difference_answer(question: str, row: dict, caption: str = "") -> str:
    """严格接收本轮已解析的三字段 display。没有对应标注、比较冲突或另有要求时保留原有问答流程。"""
    if (type(question) is not str or not 1 <= len(question) <= 80 or type(caption) is not str or len(caption) > 180
            or type(row) is not dict or set(row) != {"basis", "detail", "answer"}
            or any(type(value) is not str or not 1 <= len(value) <= 88 for value in row.values())
            or row["basis"] != "display" or not re.search("差|少走|多走|近|远|超|高|低|多|少|几升|几毫升", question)):
        return ""
    query, detail, line, first = map(_clean, (question, row["detail"], row["answer"], caption))
    if (not query or not detail or not line or caption and not first or reported_speech(question)
            or re.search(r"[？?]|约|看不|不明|模糊|估算|猜测|可能|大概|好像|疑似|不确定|不清楚|无法判断",
                         row["detail"] + row["answer"])
            or any(_BLOCK.search(text) for text in (query, detail, line, first))):
        return ""
    query = re.sub(r"[,?!]", "", query)
    with localcontext() as context:
        context.prec = 20
        if fill := _FILL.fullmatch(query):
            return _liquid(fill, detail, line, first)
        if any("刻度" in text for text in (query, detail, line, first)):
            return ""
        if re.search(_SIGN, query):
            return _route(query, detail, line, first)
        return _measure(query, detail, line, first)
