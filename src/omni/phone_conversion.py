"""按同帧原答中的一个明确读数换算。只校验单位和算术，不读图、不复核称重事实。"""

from dataclasses import dataclass
from decimal import Decimal, DecimalException, Inexact, localcontext
import re
import unicodedata

from .dialogue import incomplete_transcript
from .phone_context import reported_speech


# 每类分别以克、毫升、毫米为基准。斤、两、寸、盎司、加仑等没有明确制式时不猜。
_SCALES = {
    "重量": {"千克": "1000", "公斤": "1000", "克": "1", "毫克": ".001", "市斤": "500"},
    "容量": {"升": "1000", "公升": "1000", "毫升": "1"},
    "长度": {"米": "1000", "厘米": "10", "公分": "10", "毫米": "1", "英寸": "25.4", "英尺": "304.8"},
}
_RATES = {unit: Decimal(scale) for table in _SCALES.values() for unit, scale in table.items()}
_ALIAS = {"kg": "千克", "g": "克", "mg": "毫克", "l": "升", "ml": "毫升",
          "m": "米", "cm": "厘米", "mm": "毫米", "in": "英寸", "ft": "英尺"}
_UNIT = "(?:" + "|".join(sorted((*_RATES, *_ALIAS), key=len, reverse=True)) + ")"
_DIGITS = "零一二三四五六七八九"
_DECIMAL = rf"(?:[0-9]{{1,7}}|[{_DIGITS}〇两十百千]{{1,8}}?)(?:[点.](?:[0-9]{{1,6}}|[{_DIGITS}〇]{{1,6}}))?"
_AMOUNT = rf"({_DECIMAL})({_UNIT})"
_CONVERT = r"(?:换算?[成为]|转(?:换)?[成为]|折算?[成为]|折合成?|相当于|等于)"
_TRIGGER = re.compile(r"换|转|折|多少|几|用|以|按|相当于|等于")
_END = re.compile(
    rf"(?:{_CONVERT}(?:是|有)?(?:多少|几)?|多少|几)({_UNIT})(?:为单位|表示|是多少|有多少|告诉我|报给我)?"
    rf"|(?:用|以|按)({_UNIT})(?:为单位(?:表示|回答|告诉我|报给我)?|来?(?:表示|告诉我|回答|报给我|说|算|报|读))")
_ANSWER = re.compile(
    rf"([\u4e00-\u9fff,:。]{{0,48}}?){_AMOUNT}(?:[,。](?:是|为|属于)?(净重|毛重))?"
    rf"(?:[,。]?(?:{_CONVERT}|也就是|即|换算后[是为]?){_AMOUNT})?[。.!]?")
_WEIGHT = {"净重", "毛重", "重量"}
_VOLUME = {"容量", "容积", "体积"}
_LENGTH = {"长度", "宽度", "高度", "厚度", "直径", "内径", "外径"}
_FIELD = {"长": "长度", "宽": "宽度", "高": "高度", "厚": "厚度", "多长": "长度",
          "多宽": "宽度", "多高": "高度", "多重": "重量"}
_SOURCE = {
    "秤上显示": r"厨房电子秤|电子秤|电子称|厨房秤|台秤|秤|称(?=上|显示|读数)",
    "标签标注": r"标签|铭牌|标牌|吊牌",
    "包装标注": (r"外?包装(?:盒|袋|罐|瓶|箱)?|瓶身|罐身|瓶底|纸盒|盒子|袋子|瓶子|罐子|"
               r"[瓶罐盒袋包](?:矿泉水|水|牛奶|果汁|饮料|大?米|面粉)|瓶|罐|盒|袋"),
    "量杯显示": r"量杯", "量筒显示": r"量筒", "尺上显示": r"卷尺|直尺|标尺|刻度尺|尺子|尺",
}
_ORIGIN = re.compile("|".join(f"({pattern})" for pattern in _SOURCE.values()))
_TOKEN = re.compile(
    r"(?P<field>净重还是毛重|毛重还是净重|净含量|净重|毛重|重量|容量|容积|体积|长度|宽度|高度|厚度|"
    r"直径|外径|内径|多长|多宽|多高|多重|长|宽|高|厚)"
    r"|(?P<image>图[中上里]|画面[中上里]|照片[中上里]|眼前|面前|镜头[里中前])"
    r"|(?P<mark>显示屏|显示|数值|数字|读数|标明|标注|标着|标的|写着|写的|印着|印的|刻度)"
    r"|(?P<point>[这那]一?[台张个只件把支]?)"
    r"|(?P<join>上面|上|里|中|的|所|为|是|有|着|出|了|当前|现在)"
    r"|(?P<ask>请问|请你?|麻烦你?|帮我|给我|告诉我|能不能|可以|直接|看看|看一下|看|读一下|"
    r"读一读|读出|读|把它?|将它?|按照|根据|按|多少|到底|究竟|呢|呀|啊)"
)


@dataclass(frozen=True)
class _Subject:
    """只保存受限来源和题目字段，不保留输入句或原始视觉回答。"""

    source: str
    field: str


def _clean(text):
    """保留小数点，拒绝截断、跨空格拼数字、分组逗号、百分比、引语及控制字符。"""
    if type(text) is not str or not 2 <= len(text) <= 112 or incomplete_transcript(text):
        return ""
    if any(ch.isdigit() and not ch.isdecimal() for ch in text):
        return ""
    value = unicodedata.normalize("NFKC", text).lower()
    if (not re.fullmatch(r"[a-z0-9\u4e00-\u9fff ,.。!?:]+", value)
            or re.search(r"[0-9零〇一二两三四五六七八九十百千][ ,。:]+[0-9零〇一二两三四五六七八九]|"
                         r"[0-9] +[.点]|[.点] +[0-9]|[a-z] +[a-z]", value)):
        return ""
    return value.replace(" ", "")


def _subject(text, *, asking):
    """整句逐词接纳。只有一个画面目标和一个字段，不能跳过品牌、动作、药量等未识别内容。"""
    key = re.sub(r"[,。?!:]", "", text)
    key = re.sub(r"(?:外?包装(?:袋|瓶|盒)?|瓶身)(?:上面?)?的?标签", "标签", key)
    key = re.sub(r"(净重|毛重)量", r"\1", key)
    if asking:
        key = re.sub(r"(?:到底|究竟)(?=是净重还是毛重|是毛重还是净重)", "", key)
    key = re.sub(r"重量(?:是|指的是|为)(?=净重|毛重)", "", key)
    source = field = ""
    seen = set()
    offset = 0
    while offset < len(key):
        if origin := _ORIGIN.match(key, offset):
            if source:
                return None
            source = tuple(_SOURCE)[origin.lastindex - 1]
            offset = origin.end()
            continue
        token = _TOKEN.match(key, offset)
        if not token or (token.lastgroup == "ask" and not asking):
            return None
        category, word = token.lastgroup, token[0]
        if category in ("field", "point", "image") and category in seen:
            return None
        if category == "field":
            if not asking and word.startswith("多"):
                return None
            field = _FIELD.get(word, word)
        seen.add(category)
        offset = token.end()
    if asking and not (source or "image" in seen):
        return None
    if (asking and source in {"秤上显示", "尺上显示", "标签标注"} and "mark" not in seen
            and not re.search(r"(?:秤|称|尺子?|标签|铭牌|标牌|吊牌)上", key)):
        # “这台秤有多重”可能是在问秤本身，“这台秤上显示多重”才问当前称量。
        return None
    if not (field or "mark" in seen):
        return None
    return _Subject(source, field)


def _compatible(subject, dimension):
    """净含量可按质量或体积标注。秤、量杯和直尺各自只能提供本量纲的读数。"""
    source, field = subject.source, subject.field
    required = {"秤上显示": "重量", "量杯显示": "容量", "量筒显示": "容量", "尺上显示": "长度"}.get(source)
    if required and required != dimension:
        return False
    if not field:
        return bool(source and required)
    if field == "净含量":
        return dimension in ("重量", "容量")
    if "还是" in field:
        return dimension == "重量"
    return field in {"重量": _WEIGHT, "容量": _VOLUME, "长度": _LENGTH}[dimension]


def _request(question):
    """从完整问句结尾取唯一目标单位，明确的净重或毛重二选一仍是同一字段。"""
    if type(question) is not str or not 2 <= len(question) <= 80 or not _TRIGGER.search(question):
        return None
    text = _clean(question)
    if not text or re.search(r"[0-9]|[,、:]$", text):
        return None
    text = re.sub(r"(?:就好|就行|即可)?[啊呢呀吗吧]?[。!?.]?$", "", text)
    end = _END.search(text)
    if (not end or end.end() != len(text) or not (subject := _subject(text[:end.start()], asking=True))
            or reported_speech(question)):
        return None
    name = next(group for group in end.groups() if group)
    unit = _ALIAS.get(name, name)
    dimension = next(kind for kind, rates in _SCALES.items() if unit in rates)
    return (subject, dimension, unit) if _compatible(subject, dimension) else None


def wants_conversion(question: str) -> bool:
    """仅接明示画面、明确目标单位的单项读数，不接通用算术或多项操作。"""
    return _request(question) is not None


def _number(text):
    """要求完整中文整数读法或普通数字，逐位还原小数，拒绝省位以及未说明的小数缩写。"""
    whole, _, fraction = text.replace("点", ".").replace("〇", "零").partition(".")
    if whole.isascii():
        if len(whole) > 1 and whole.startswith("0"):
            return None
    else:
        from .phone_native import numeral
        if whole != "两" and re.search(r"两(?![百千])", whole):
            return None
        whole = whole.replace("两", "二")
        total = digit = 0
        for char in whole:
            if char in _DIGITS:
                digit = _DIGITS.index(char)
            else:
                total += (digit or 1) * {"十": 10, "百": 100, "千": 1000}[char]
                digit = 0
        total += digit
        if total >= 10000 or numeral(total) != whole:
            return None
        whole = str(total)
    fraction = fraction.translate(str.maketrans(_DIGITS, "0123456789"))
    return Decimal(whole + "." + fraction)


def _format(number):
    """只输出短的十进制读数，不转科学计数法、不静默四舍五入，也不构造长号段。"""
    value = format(number, "f")
    if "." in value:
        value = value.rstrip("0").rstrip(".")
    return value if 0 < number and len(value.replace(".", "")) <= 7 else ""


def convert_reading(question: str, caption: str) -> str:
    """核算原答唯一量值；允许纠正明确的换算尾句，不在相互矛盾的两项标注中挑数字。"""
    request = _request(question)
    match = _ANSWER.fullmatch(_clean(caption))
    if not request or not match:
        return ""
    reading = _subject(match[1], asking=False) if match[1] else _Subject("", "")
    if not reading:
        return ""
    asked, dimension, target = request
    if match[4]:
        if reading.field not in ("", "重量"):
            return ""
        reading = _Subject(reading.source, match[4])
    source = reading.source or asked.source
    if asked.source and reading.source and asked.source != reading.source:
        if {asked.source, reading.source} != {"包装标注", "标签标注"}:
            return ""
    if not _compatible(_Subject(source, reading.field), dimension) or "还是" in reading.field:
        return ""
    if "还是" in asked.field:
        if reading.field not in {"净重", "毛重"}:
            return ""
    elif asked.field == "重量":
        if reading.field not in _WEIGHT and not (source == "秤上显示" and not reading.field):
            return ""
    elif asked.field and asked.field != reading.field:
        return ""
    unit = _ALIAS.get(match[3], match[3])
    if unit not in _SCALES[dimension] or _RATES[unit] == _RATES[target]:
        return ""
    amount = _number(match[2])
    if not amount or not (original := _format(amount)):
        return ""
    try:
        with localcontext() as context:
            context.prec = 24
            context.traps[Inexact] = True
            converted = amount * _RATES[unit] / _RATES[target]
    except DecimalException:
        return ""
    if not (result := _format(converted)):
        return ""
    if match[5]:
        derived = _ALIAS.get(match[6], match[6])
        stated = _number(match[5])
        if (derived not in _SCALES[dimension] or _RATES[derived] != _RATES[target]
                or stated is None or stated == converted):
            return ""
    return f"{source or '图中显示'}{reading.field}{original}{unit}，换算成{result}{target}。"


def valid_conversion_line(text: str, question: str) -> bool:
    """只签由同一提问、同一字段与原量值完整重建的规范短句，目标数值必须逐字复算一致。"""
    if type(text) is not str or not 1 <= len(text) <= 96:
        return False
    original, separator, _ = text.partition("，换算成")
    return bool(separator and convert_reading(question, original) == text)
