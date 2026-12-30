"""只为本机手机任务生成朗读副本。原始回执、来源、界面文字和云端签发内容保持不变。"""

from datetime import date
import re

from .phone_native import DIGITS, numeral
from .phone_receipt import spoken_units


_SINGLE = str.maketrans("0123456789", DIGITS)
_UNITS = {
    "℃": "摄氏度", "°C": "摄氏度", "°F": "华氏度", "°": "度", "Hz": "赫兹", "kHz": "千赫兹",
    "GHz": "吉赫兹", "MHz": "兆赫兹", "W": "瓦", "kW": "千瓦", "Wh": "瓦时", "kWh": "千瓦时",
    "V": "伏", "mV": "毫伏", "A": "安", "mA": "毫安", "mAh": "毫安时", "Ah": "安时",
    "kg": "千克", "g": "克", "mg": "毫克", "km": "千米", "cm": "厘米", "mm": "毫米",
    "ml": "毫升", "mL": "毫升", "L": "升", "MB": "兆字节", "GB": "吉字节", "TB": "太字节",
}
_UNIT = re.compile(r"(?<=\d)\s*(" + "|".join(_UNITS) + r")(?![a-zA-Z0-9/_²³])")
_MODEL = re.compile(r"(?<![a-zA-Z0-9.-])([A-Z]{1,5})(-?)([0-9]{1,6})([A-Z]{0,4})([0-9]{0,4})"
                    r"(?![a-zA-Z0-9-]|\.[a-zA-Z0-9])")
_NUMBER = re.compile(r"(?<![a-zA-Z0-9.])([0-9]+)(?:\.([0-9]+))?(\s*%)?(?![0-9]|\.[0-9])")
_DATE = re.compile(r"(?<![0-9A-Za-z-])([0-9]{4})-([0-9]{2})-([0-9]{2})(?![0-9A-Za-z-])")
_CLOCK = re.compile(r"(?<![0-9:])([01]?[0-9]|2[0-3]):([0-5][0-9])(?::([0-5][0-9]))?(?![0-9:])")
_GROUPED = re.compile(r"(?<![0-9.,])([1-9][0-9]{0,2}(?:,[0-9]{3})+)(?=\.[0-9]|\s*[元美项人辆台个克毫千米瓦])")
_RANGE = re.compile(r"(?<![0-9A-Za-z.])([0-9]+(?:\.[0-9]+)?)\s*-\s*"
                    r"(?=-?[0-9]+(?:\.[0-9]+)?\s*(?:摄氏度|华氏度|小时|分钟|千米|公里|毫|厘米|[度米克元伏瓦%]))")
_STOP = "。！？!?"
_PAUSE = "，,：:、"
_NUMBER_CHARS = DIGITS + "十百千万亿"
_PROTECTED = re.compile(
    rf"(?:[A-Z] ){{1,5}}(?:横杠)?[{DIGITS}]+(?:，[A-Z](?: [A-Z]){{0,3}})?(?: [{DIGITS}]+)?|"
    r"[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*|《[^》]{1,28}》|（[^）]{1,28}）|\([^)]{1,28}\)|"
    rf"(?:百分之|负|正负|零下|不低于|不超过)?[{_NUMBER_CHARS}]+(?:点[{_NUMBER_CHARS}]+)?"
    r"(?:千米每小时|米每秒|毫安时|安时|毫升|千克|公斤|千米|厘米|毫米|摄氏度|分钟|小时|元|米|克|分|秒|点)?")
_LONG = "这条结果较长，完整内容请在本机任务中心查看。"


def _integer(digits):
    """万以下沿用数数的读法，更长的普通量值补万位，编号的前导零逐位保留。"""
    if digits.startswith("0") or len(digits) > 8:
        return digits.translate(_SINGLE)
    high, low = divmod(int(digits), 10000)
    if not high:
        return numeral(low)
    prefix = numeral(high) + "万"
    if not low:
        return prefix
    return prefix + ("零" if low < 1000 else "") + ("一" if 10 <= low < 20 else "") + numeral(low)


def _value(match):
    """分开量值与年份、编号，小数点后的零和百分号按原精度逐位读出。"""
    digits, fraction, percent = match.groups()
    before, after = match.string[:match.start()], match.string[match.end():]
    by_digit = (len(digits) == 4 and after.startswith("年")
                or re.search(r"(?:编号|型号|代号|序号|分机|尾号|号码)[为是：:]?\s*$", before))
    number = digits.translate(_SINGLE) if by_digit else _integer(digits)
    if fraction:
        number += "点" + fraction.translate(_SINGLE)
    return ("百分之" if percent else "") + number


def _model(match):
    """完整字母数字代号逐位读。不能把数字当作容量、截掉连字符或丢失末尾版号。"""
    prefix, dash, digits, suffix, tail = match.groups()
    start = " ".join(prefix) + (" 横杠" if dash else " ")
    end = "，" + " ".join(suffix) if suffix else ""
    return (start + digits.translate(_SINGLE) + end + " " + tail.translate(_SINGLE)).strip()


def _calendar(match):
    """仅把有效的完整日历日期改为年月日，不将带横杠的编号改成日期。"""
    try:
        day = date.fromisoformat(match[0])
    except ValueError:
        return match[0]
    return match[1].translate(_SINGLE) + "年" + numeral(day.month) + "月" + numeral(day.day) + "日"


def _clock(match):
    """时分格式读成整点或精确到分，保留不足十分钟的零和原有的秒数。"""
    words = numeral(int(match[1])) + "点"
    if match[2] == "00" and match[3] in (None, "00"):
        return words + "整"
    words += ("零" if match[2] == "00" else _integer(match[2])) + "分"
    return words + _integer(match[3]) + "秒" if match[3] not in (None, "00") else words


def _literal(text):
    """用已有计量单位规则打底，再处理本机模型易漏读的代号、量值与空白。"""
    text = spoken_units(text)
    text = re.sub(r"(表格文件《[^《》]+)\.xlsx(?=》)", r"\1", text, flags=re.I)
    text = _MODEL.sub(_model, text)
    text = _UNIT.sub(lambda m: _UNITS[m[1]], text)
    text = _GROUPED.sub(lambda m: m[1].replace(",", ""), text)
    text = _DATE.sub(_calendar, text)
    if not re.search(r"比例|配比|比分|比值", text):
        text = _CLOCK.sub(_clock, text)
    text = _RANGE.sub(r"\1到", text)
    text = re.sub(r"(?<![0-9A-Za-z])[-−](?=[0-9])", "负", text)
    text = re.sub(r"(?<![0-9A-Za-z])\+(?=[0-9])", "正", text)
    text = _NUMBER.sub(_value, text)
    return re.sub(r"(?<=[\u4e00-\u9fff，。])\s+(?=[\u4e00-\u9fff])", "", text).strip()


def _cost(text, split):
    """句号和自然分句优先。保住前后限定、否定和单位，没有标点时才在连接词前停顿。"""
    if split == len(text):
        return 0
    last, following = text[split - 1], text[split]
    if last in _STOP:
        return 0
    if last in _PAUSE:
        return 15 if last == "、" else 4
    if following in _STOP + _PAUSE + "）)》." or last in "不没未非无仅并别第负（(《":
        return float("inf")
    if following in "而但且则是由在为已当" or last == " ":
        return 22
    return 80


def local_parts(text):
    """按整条回执选停顿，避免一段过长或末尾只剩几个字。极密的编号只引导查看原文，不截半句。"""
    if not isinstance(text, str) or not 0 < len(text) <= 128:
        return (_LONG,)
    line = _literal(text)
    if not line or len(line) > 160:
        return (_LONG,)
    return _partition(line, 31) or (_LONG,)


def conversation_parts(text):
    """普通回答尽量在同一段合成。超长时按语义断开，不能用任务中心的回执占位。"""
    if not isinstance(text, str) or not 0 < len(text) <= 112 or re.search(r"[<>\x00-\x1f\x7f]", text):
        return ()
    line = _literal(text)
    if not line or len(line) > 144:
        return ()
    return _partition(line, 72, ideal=48)


def _partition(line, limit, *, ideal=24):
    """按标点和连词选取停顿，不拆开计量单位、型号和日期。"""
    if len(line) <= limit:
        return (line,)
    blocked = {i for span in _PROTECTED.finditer(line) for i in range(span.start() + 1, span.end())}
    best = {0: (0, ())}
    for end in range(1, len(line) + 1):
        if end in blocked:
            continue
        pause = _cost(line, end)
        if pause == float("inf"):
            continue
        for start in range(max(0, end - limit), end):
            if start not in best:
                continue
            score, parts = best[start]
            cost = score + 30 + pause + (ideal - (end - start)) ** 2 / 12
            if end not in best or cost < best[end][0]:
                best[end] = cost, (*parts, line[start:end].strip())
    return best.get(len(line), (0, ()))[1]
