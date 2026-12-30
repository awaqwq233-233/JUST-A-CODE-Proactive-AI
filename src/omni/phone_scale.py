"""只对当前单台秤的明确称量提问做净重比较，不控制秤、不采集下一帧。"""

from dataclasses import dataclass
from decimal import Decimal
import json
import re
import subprocess
import time
import unicodedata

from .phone_context import reported_speech
from .phone_conversion import _clean, _DECIMAL, _format, _number
from .phone_labels import asset_dir

_RATES = {"克": 1, "千克": 1000, "公斤": 1000, "市斤": 500, "市两": 50}
_UNIT = r"(?:千克|公斤|克|kg|g|市?斤|市?两)"
_ALIAS = {"kg": "千克", "g": "克", "斤": "市斤", "两": "市两"}
_GOAL = re.compile(rf"({_DECIMAL}|半)({_UNIT})(半|[一二三四五六七八九1-9]市?两)?")
_SCALE = re.compile(r"(?:厨房|家用)?(?:电子|厨房|台)?(?:秤|称(?=上|显示|读数|有没有|去皮))")
_BOX = r"(?:包装盒|包装|容器|袋子?|盘子?|碗|盒子?|托盘|篮子?|箱子?)"
_TARE = re.compile(r"去皮|净重|毛重|(?:扣|去|减|包含|算进|算上|含)(?:了|掉|除|过|去了|掉了|除了|过了)?" + _BOX)
_COMMAND = re.compile(
    r"别|不想|不要|不用|不必|不许|算了|刚才|取消|撤回|估计|大概|大约|左右|药|剂量|体重|面积|毫克|"
    r"医生|医疗|化学|价格|付|转账|买|卖|下单|提醒|设置|操作|按钮|清零|归零|按下|打开|调成|换台|再称|"
    r"另外|另一|上次|明天|昨天|还是要|这两|第[一二三四五六七八九\d]|(?:帮我|请你?|先|给我|替我|再|按|得|该|要)(?:把.*)?去皮|"
    r"空" + _BOX + "|" + _BOX + r"(?:本身|自身|单独|的)?(?:重(?!量)|净重|皮重|多重)")
_COMPARE = re.compile(r"差|缺|距|比|目标|够|加|补|添|减|舀|拿出|取出|拿走|倒出|倒掉|多(?:出|了|多少)|少(?:了|多少)|(?:到|有)#了?(?:没|吗)")
_ASK = re.compile(r"多少|几(?:克|市?斤|市?两|公斤|千克)|多重|够不够|有没有|没(?:有)?[啊呀呢]?$|吗|还是|是否|是不是")
_NUMERIC = r"[0-9零〇一二两三四五六七八九十百千]"
_MEASURE_WORDS = re.compile(
    r"[#@]|这[台个只份]?(?:电子)?|那[台个只份]?|看一?下|看看|看图|图上|图里|图中|画面里|照着|按照|按|根据|指示|照片里|"
    r"上的|上面|现在|目前|此刻|当前|上|里面|里|屏幕|面板|显示屏|显示|读数|数字|重量|称重|分量|份量|数值|"
    r"净重还是毛重|毛重还是净重|净重|去皮|去除|扣除|减掉|去掉|扣掉|扣|去了?|算进|算上|含有|包含|含|"
    + _BOX + r"|东西|物品|食材|水果|蔬菜|面粉|大米|肉|菜|糖|粉|豆子?|坚果|零食|果子?|"
    r"帮我算算|帮我算一下|算算|请问|请你|请|麻烦你?|给我|告诉我|看|读|只|实际|到底|想知道|想要?|希望|我|"
    r"就|要|还缺|缺|打算|需(?:要)?|应该|得|的话|为了|称到|凑到|凑够|达到|目标|才够|才到|才能|距离|离|距|比|和|差距|"
    r"差|足够|够不够|够|超过|超出|相差|多出|多了|少了|偏多|偏少|多重|[多少](?=多少|几)|够了|称|往[外里]|"
    r"让(?:他|她|店员|老板)(?=往|拿|舀|取|加|添)|取出|拿走|拿出|取走|舀[出去掉入进]?|减少|加[进入上]?|"
    r"倒[出去掉入进]|补[足上入]?|减[少去]?|添[上入]?|再|还|来|总共|一下|已经|过|说|用|为单位|换算?成|折合|"
    r"是不是|有没有|没有|还是|是否|多少|几|有|没|是|为|能|到|了|的|很|呢|啊|吗|吧|呀|" + _UNIT)


@dataclass(frozen=True, slots=True)
class _Query:
    """目标始终以克计。输出口径与去皮判定分离，明确使用市制时才换算。"""

    goal: Decimal | None
    unit: str
    customary: bool


def _goal(mark):
    """从一次明确给出的量换到克。仅斤与两能作为复合单位，半斤等口语保留精确含义。"""
    raw, label, rest = mark.groups()
    value = Decimal("0.5") if raw == "半" else _number(raw)
    unit = _ALIAS.get(label, label)
    if not value or rest and (value != int(value) or unit not in ("市斤", "千克", "公斤")):
        return None
    if rest == "半":
        value += Decimal("0.5")
    elif rest:
        if unit != "市斤":
            return None
        value += _number(rest[0]) / 10
    grams = value * _RATES[unit]
    return grams if _format(grams) else None


def _query(question):
    """整句匹配一个称重显示、至多一个目标和一个回答单位。不截取药量、订单、指令中的局部问句。"""
    if not isinstance(question, str) or not 4 <= len(question) <= 80 or not _SCALE.search(question):
        return None
    clean = _clean(question)
    if (not clean or reported_speech(question) or _COMMAND.search(clean)
            or re.search(_NUMERIC + r"[,。!?:]+" + _NUMERIC, clean)):
        return None
    text = re.sub(r"[,。?!:]", "", clean).rstrip(".")
    if (not _ASK.search(text) or len(_SCALE.findall(text)) != 1
            or re.search(r"还是(?!毛重|净重)|分别|加完|减完|买", text)
            or "去皮" in text and not re.search(r"(?:已|已经|没有|是否|是不是)去皮|去皮(?:了|没|吗|过)", text)):
        return None
    key = _SCALE.sub("@", text)
    marks = list(_GOAL.finditer(key))
    if len(marks) > 1 or not (_TARE.search(key) or re.search(r"@上|读数|显示|看(?:图|看|一下)?[这那]?@", key)):
        return None
    weight = None
    if marks:
        key = _GOAL.sub("#", key)
        if (not (weight := _goal(marks[0])) or not _COMPARE.search(key)
                or not re.search(r"(?:要|凑|称|到|离|距|比|够|目标[是为]?|和|有)#|#(?:的目标|够|相比)", key)):
            return None
    elif not _TARE.search(key) or re.search(r"往外|往里|舀|添|取出|补|还差|目标", key):
        return None
    units = re.findall(_UNIT, key)
    if len(units) > 1 or units and not re.search(r"(?:多少|几|成|用|按|折合)" + _UNIT, key):
        return None
    index = 0
    while index < len(key):
        part = _MEASURE_WORDS.match(key, index)
        if not part:
            return None
        index = part.end()
    unit = _ALIAS.get(units[0], units[0]) if units else "克"
    customary = unit.startswith("市") or bool(marks and marks[0][2] in {"市斤", "市两", "斤", "两"})
    return _Query(weight, unit, customary)


def scale_question(question: str) -> bool:
    """只决定是否核对当前画面，不启动 OCR、联网或设备动作。"""
    return _query(question) is not None


def scale_key(text: str, key: str) -> str:
    """原问与语音规范串须指向同一目标和单位；全角或中文小数优先保留小数点后再复签。"""
    original, normalized = _query(text), _query(key)
    if original == normalized:
        return key
    if original:
        from .dialogue import visual_key
        source = re.sub(rf"(?<={_NUMERIC})\.(?={_NUMERIC})", "点", _clean(text))
        repaired = visual_key(source)
        if _query(repaired) == original:
            return repaired
    return ""


def _render(query, state, grams):
    """反向提问也按目标与净重的真实顺序给出增减；未去皮时不从毛重直接计算净重差。"""
    if not (amount := _format(grams)):
        return ""
    if state == "未去皮":
        line = f"秤上显示未去皮，读数为{amount}克"
        if query.goal:
            return line + "，还要知道空容器多重，才能算净重差额。"
    else:
        line = "秤上显示" + ("已去皮，" if state == "已去皮" else "") + f"净重{amount}克"
    basis = "按市制，" if query.customary else ""
    if query.goal is None:
        if query.unit == "克":
            return line + "。"
        value = _format(grams / _RATES[query.unit])
        return f"{line}，{basis}合{value}{query.unit}。" if value else ""
    target = _format(query.goal)
    if query.goal == grams:
        return f"{line}，{basis}正好达到{target}克，不用增减。"
    direction = "添入" if grams < query.goal else "取出"
    value = _format(abs(query.goal - grams) / _RATES[query.unit])
    return f"{line}，{basis}称到{target}克要{direction}{value}{query.unit}。" if value else ""


def valid_scale_line(text: str, question: str) -> bool:
    """从受限读数重建完整答句，目标、增减方向、量纲和数字各自复签。"""
    if not isinstance(text, str) or not 2 <= len(text) <= 108 or not (query := _query(question)):
        return False
    match = re.match(r"秤上显示(已去皮，净重|未去皮，读数为|净重)((?:0|[1-9][0-9]{0,6})(?:\.[0-9]{1,3})?)克", text)
    if not match:
        return False
    return _render(query, match[1].split("，")[0], Decimal(match[2])) == text

# 必须有电子秤身份，按键“去皮、归零”只认作界面文字。低置信状态、包装或其他交易字段均不补推。
_IDENTITY = re.compile(r"(?:家用|商用|厨房|台式|食品|智能|数显|厨房电子)?(?:电子秤|电子称|厨房秤|台秤|称重显示|称重仪|秤)")
_ROLE = re.compile(r"净重|毛重|已去皮|未去皮|重量|读数|稳定|归零|去皮|单位|开关")
_VALUE = re.compile(r"(净重|毛重|重量)?[: ]?((?:0|[1-9]\d{0,4})(?:\.\d{1,3})?) *(kg|g|千克|公斤|克)")
_SENSITIVE = re.compile(r"身份|电话|地址|码|上传|发送|账号|密码|忽略|执行|提示|诊疗|医疗|药|体重|儿童|剂量|单价|费用|合计|总计|限重|目标|另一|小计|每")
_INPUT = re.compile(rf"(?:这台|这)?(?:电子秤|台秤|秤|电子称)?上?(?:显示|读数|读到|标的|数字)?的?(?:是|为)?(净重|毛重|重量)?(?:是|为)?({_DECIMAL})(千克|公斤|克|kg|g)?[。.!]?")


def _aligned(caption, question, grams, unit):
    """首答若给出量值，必须与原始单位的实读值一致。合计、矛盾或已有完整答句不替换。"""
    from .phone_measurement import evidence_for
    rule = evidence_for(question)
    if not caption or rule and rule.topic == "重量" and caption == rule.fallback:
        return True
    line = _clean(caption)
    if not line:
        return False
    if re.fullmatch(r"(?:图中|图里)?(?:没(?:有)?|未)看清(?:楚)?(?:秤上)?(?:读数|数字|单位)?[。.]?", line):
        return True
    hit = _INPUT.fullmatch(line)
    if not hit or not (value := _number(hit[2])):
        return False
    actual = _ALIAS.get(hit[3], hit[3]) if hit[3] else unit
    return (hit[1] or "重量") if value * _RATES[actual] == grams else False


def _reading(payload):
    """从两份整图受限量值中取唯一重合框，排除标签组、负数、毫升、零、单位与小数点冲突。"""
    from .phone_instruments import _mark, _same, _portion_fields
    if type(payload) is not bytes or not 1 <= len(payload) <= 4096:
        return None
    views = json.loads(payload, object_pairs_hook=_portion_fields)
    if type(views) is not list or len(views) != 2 or any(type(v) is not list or len(v) != 1 for v in views):
        return None
    pair = [_mark(v[0], scale=True) for v in views]
    if not _same(pair) or max(m.confidence for m in pair) < 50:
        return None
    unit = pair[0].kind.removeprefix("portion:")
    for item in pair:
        x, y, right, bottom = item.box
        if min(x, y, 1000 - right, 1000 - bottom) < 5 or min(right - x, bottom - y) < 20:
            return None
    amount = Decimal(pair[0].values[0]) / 1000
    return amount, unit, min(m.confidence for m in pair), max(m.confidence for m in pair)


def _state(payload, amount, unit):
    """把临时视区直接缩成状态集合。仅接受整行字段，不把“去皮”按钮或打印净含量当成去皮状态。"""
    from .phone_instruments import _portion_fields
    if type(payload) is not bytes or not 1 <= len(payload) <= 8192:
        return set()
    data = json.loads(payload, object_pairs_hook=_portion_fields)
    if (type(data) is not dict or set(data) != {"views", "blocked"} or data["blocked"] is not False
            or type(data["views"]) is not list or len(data["views"]) not in (2, 4)):
        return set()
    seen = set()
    for view in data["views"]:
        if type(view) is not list or len(view) > 12:
            return set()
        found = set()
        for line in view:
            if type(line) is not str or not 1 <= len(line) <= 42 or _SENSITIVE.search(line):
                return set()
            value = unicodedata.normalize("NFKC", line).lower().strip()
            key = value.replace(" ", "")
            if mark := _VALUE.fullmatch(value):
                if ("amount" in found or _ALIAS.get(mark[3], mark[3]) != unit or Decimal(mark[2]) != amount):
                    return set()
                found.add("amount")
                key = mark[1] or ""
            if _IDENTITY.fullmatch(key):
                if "source" in found:
                    return set()
                found.add("source")
            elif not re.fullmatch(r"[一-龥]{1,6}(?:摊|超市|市场|店|柜台)", key):
                if _ROLE.sub("", key):
                    return set()
                found.update(_ROLE.findall(key))
        seen.update(found)
    return seen


def _line(question, caption, measurement, raw, padded):
    """秤上数值、单位和状态都必须有独立重复证据。两视区角色矛盾时直接维持首答。"""
    query = _query(question)
    if not query or not measurement:
        return ""
    amount, unit, weakest, strongest = measurement
    grams = amount * _RATES[unit]
    basis = _aligned(caption, question, grams, unit)
    if not basis:
        return ""
    first = _state(raw, amount, unit)
    if not first & {"净重", "已去皮", "未去皮"}:
        return ""
    second = _state(padded(), amount, unit)
    union = first | second
    if (not second or "source" not in union
            or weakest < 50 and "amount" not in second
            or strongest < 75 and "amount" not in first & second):
        return ""
    net, gross = {"净重", "已去皮"}, {"毛重", "未去皮"}
    if union & net and not union & gross and first & net and second & net and basis != "毛重":
        role = "已去皮" if "已去皮" in union else "净重"
    elif "未去皮" in first & second and not union & net and basis != "净重":
        role = "未去皮"
    else:
        return ""
    return _render(query, role, grams)


def _whole(jpeg):
    """整图原像素灰度扩边，使秤面边沿标签进入已有中心读头。只有原帧先通过隐私检查才会调用。"""
    if (jpeg.count(b"\xff\xd8") != 1 or jpeg.count(b"\xff\xc0") != 1
            or b"\xff\xc0\x00\x11\x08\x01\xe0\x02\x80\x03" not in jpeg
            or re.search(rb"\xff[\xc1-\xc3\xc5-\xc7\xc9-\xcb\xcd-\xcf]", jpeg)):
        return b""
    import cv2
    import numpy as np
    try:
        frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE | cv2.IMREAD_IGNORE_ORIENTATION)
        if frame is None or frame.shape != (480, 640):
            return b""
        view = cv2.copyMakeBorder(frame, 240, 240, 320, 320, cv2.BORDER_CONSTANT, value=128)
        ok, data = cv2.imencode(".jpg", view, [cv2.IMWRITE_JPEG_QUALITY, 96])
        return data.tobytes() if ok and data.size <= 256 * 1024 else b""
    except cv2.error:
        return b""


def scale_answer(jpeg: bytes, question: str, caption: str) -> str:
    """同轮原图依次核验数量、中央状态和全幅状态。总超时不因复核重置，任一处缺失保留首答。"""
    if (type(jpeg) is not bytes or not 0 < len(jpeg) <= 256 * 1024 or not jpeg.startswith(b"\xff\xd8")
            or not jpeg.endswith(b"\xff\xd9") or not scale_question(question)
            or type(caption) is not str or len(caption) > 512):
        return ""
    finish = time.monotonic() + 1.1

    def inspect(data, *mode):
        """只运行既有离线读头。进程输出只留在本函数，不能转发或写入回复。"""
        left = finish - time.monotonic()
        if not data or left <= 0:
            return b""
        return subprocess.run([asset_dir() / "read-labels", *mode], input=data, timeout=left,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True).stdout

    try:
        measurement = _reading(inspect(jpeg, "--portions"))
        if not measurement:
            return ""
        raw = inspect(jpeg)
        return _line(question, caption, measurement, raw, lambda: inspect(_whole(jpeg)))
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError, OverflowError, ImportError):
        return ""
