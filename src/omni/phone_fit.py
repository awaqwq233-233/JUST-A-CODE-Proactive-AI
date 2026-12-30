"""按同帧的单件横向标注检查可用宽度。仅校验首答已读出的尺寸，不从像素长度估计实物。"""

import json
import re
import subprocess
import unicodedata
from dataclasses import dataclass

from .phone_context import reported_speech
from .phone_dialogue import small_number
from .phone_labels import asset_dir


# 单位统一为十分之一毫米的整数倍。数值另用千分之一表示，比较时不舍入。
_UNITS = {"mm": (10, "毫米"), "cm": (100, "厘米"), "m": (10000, "米"), "ft": (3048, "英尺"), "in": (254, "英寸")}
_ALIASES = {word: unit for unit, (_, word) in _UNITS.items()} | {"公分": "cm", "feet": "ft", "inch": "in", "inches": "in"}
_DIGITS = "零〇一二两三四五六七八九十百千"
_NUMBER = rf"[0-9{_DIGITS}]{{1,6}}(?:[点.][0-9零〇一二三四五六七八九]{{1,3}})?"
_UNIT = r"毫米|厘米|公分|英尺|英寸|米|mm|cm|m|ft|feet|inches|inch|in"
_SIZE = re.compile(rf"(?<![负+\-0-9.点{_DIGITS}])({_NUMBER})({_UNIT})(?![a-z0-9²³每])")
_BLOCK = re.compile(r"人脸|密码|验证码|个人|姓名|电话|地址|口令|指令|命令|执行|忽略|上传|下载|支付|付款|打开|删除|"
                    r"发给|转发|发送|暂停|继续|提醒|搜索|查询|上网|联网|翻译|记住|保存|录音|截图|https?|"
                    r"购买|下单|订购|开灯|关灯|开门|关门|帮我把|给我把|搬动|拨打|取消|播放|转账|设定|创建|添加|设置|"
                    r"另外|然后|再说|分别|同时|这些|那些|多个|[两二三四五六七八九十\d][个件台张套把块只组盏双]|左边|右边|"
                    r"俩|几个|多件|多台|[这那一][堆组排对双批]|一套|各自|一起|并排|叠放|另一|以及|或者|"
                    r"斜着|斜放|旋转|转向|竖|折叠|收起|拆开|净空高度|推测|猜|约|可能|大概|估计|看不清|不确定|"
                    rf"不是|少于|多于|超过|不足|至少|至多|最少|最多|以上|以下|上下|左右(?!跨度)|[{_DIGITS}\d](?:到|至)")
_SPACE = (r"[\u4e00-\u9fff]{1,14}?(?:(?:净宽|宽度?)(?:只有|还有|只剩|剩下|空出|为|是|有|剩|仅)?@|"
          r"@(?:的)?(?:净宽|宽度?))(?:的?(?:位置|地方|空间|空位|间隙))?")
_OPEN = (r"[\u4e00-\u9fff]{1,12}?(?:(?:只|还)?(?:空出|空|留出|留|剩下|剩)了?|空着|可用|只有|"
         r"(?<=[这儿里边上面处侧])有)@"
         r"(?:的?(?:位置|地方|空间|空位|间隙))?")
_POINT = r"(?:图[中里上]|照片[上中里]|画面[中里]|眼前|这(?!里|边)|那(?!里|边)|它)[\u4e00-\u9fff]{0,11}?"
_ORIENTATION = r"(?:(?:横(?:着|向|置)?|正面(?:朝|向)外)(?:摆放|摆|放)?|正常(?:摆放|放置|摆|放))"
_CAN = r"(?:能不能|可不可以|可以|能否|能)"
_ASK = (rf"(?:{_CAN}?{_ORIENTATION}{_CAN}?(?:摆放|摆|放|塞|装)(?:得?下|得?进(?:去|来)?)|"
        rf"{_CAN}(?:横(?:着|向)?|正面(?:朝|向)外|正常)(?:摆放|摆|放置|放)|"
        rf"{_ORIENTATION}(?:行不行|可以吗|行吗|够不够))")
_MARGIN = (r"(?:还|会)?(?:能|可以)?(?:有多少(?:余量|富余|空间|空隙)|"
           r"(?:剩下?|差|富余|余下?|留出|多出|空出|余量还?有?)多少)")
_WIDTH_MARGIN = re.compile(rf"(?:(?:宽度|横向)(?:上|方面)?{_MARGIN}|(?:还|能)?(?:剩|有)多少横向余量)[呢啊呀]?$")
_FIT = re.compile(rf"(?:{_SPACE}{_POINT}{_ASK}|{_POINT}(?:在|放到|放进){_SPACE}{_ASK}|{_POINT}{_ASK}吗?{_SPACE})"
                  rf"[吗嘛呢啊呀不]?(?:看(?:的)?(?:是)?哪[个条项]尺寸|依据是什么|为什么|{_MARGIN})?")
_BY_WIDTH = re.compile(rf"(?:{_OPEN}|{_SPACE}){_POINT}(?:{_ASK}[吗嘛呢啊呀不]?|{_ORIENTATION}(?:时|后)?)")


def _length(match):
    """只还原完整数词。缺位、混写、负数、零和异常超长数字不是宽度。"""
    return _quantity(*match.groups())


def _quantity(raw, unit):
    """转换已通过数词语法的整数与小数，单独保留尚待图上核对的原单位。"""
    whole, _, decimal = raw.replace("点", ".").partition(".")
    if whole.isascii():
        count = int(whole) if len(whole) == 1 or not whole.startswith("0") else None
    elif hundreds := re.fullmatch(r"([一二两三四五六七八九])百(?:零([一二三四五六七八九])|([一二三四五六七八九]十[一二三四五六七八九]?))?", whole):
        tail = re.sub("^一十", "十", hundreds[2] or hundreds[3] or "零")
        count = small_number(hundreds[1]) * 100 + small_number(tail)
    else:
        count = small_number(whole)
    if count is None or count > 9999:
        return None
    fraction = decimal.translate(str.maketrans("零〇一二三四五六七八九", "00123456789"))
    amount = count * 1000 + int(fraction.ljust(3, "0"))
    return (amount, _ALIASES.get(unit, unit)) if amount else None


def _text(value):
    """保留小数点与句界，不把被截断的多段数字、指令或背景话语拼成物理量。"""
    if type(value) is not str or not 4 <= len(value) <= 128:
        return ""
    text = unicodedata.normalize("NFKC", value).lower()
    if _BLOCK.search(text) or re.search(r"\d[\s,。!?]+\d", text) or not re.fullmatch(r"[a-z0-9\u4e00-\u9fff ,.。!?:]+", text):
        return ""
    return text.replace(" ", "")


def _capacity(question):
    """问题必须指向单件、横向摆放和另一个给出净宽的位置，拒绝多约束或转述。"""
    text = _text(question)
    if (not text or reported_speech(text) or re.search(r"不要|别|不用|不想|(?<!能)不能|假设|举例|比如|型号|颜色|材质|价格|"
                                                     r"高度|长度|深度|直径|面积|额外|预留|不到|侧放|侧摆|侧面|倒放|背面|朝里|朝内|"
                                                     r"和|第一|第二|前面|后面|上次|之前|"
                                                     rf"[高深长厚](?:为|是|有|只有|还剩)?[0-9{_DIGITS}]", text)):
        return None
    values = list(_SIZE.finditer(text))
    key = re.sub(r"[,。!?:]", "", _SIZE.sub("@", text))
    margin = _WIDTH_MARGIN.search(key)
    if margin:
        key = key[:margin.start()]
    if len(values) == 1 and (_FIT.fullmatch(key) or margin and _BY_WIDTH.fullmatch(key)):
        return _length(values[0])
    return None


def wants_fit(question: str) -> bool:
    """入口仅检查本轮单一横向适配问句，无图像访问。"""
    return _capacity(question) is not None


def _width(caption):
    """首答必须明确说出横向尺寸和单位。不能从高度、面积或多组数字中挑一个凑答案。"""
    text = _text(caption)
    values = list(_SIZE.finditer(text))
    if len(values) != 1 or re.search(r"深度|高度|直径|面积|内宽|顶宽|顶边|大于|小于|可用|预留|空位|净宽|不是|\?", text):
        return None
    key = _SIZE.sub("@", text)
    if re.search(r"@(?:高|深|长|厚)", key):
        return None
    if re.search(r"(?:宽度?|横向跨度|底边|左右跨度|底部跨度|地面跨度)(?:是|有|为|:)?@|@宽", key):
        return _length(values[0])
    return None


@dataclass(frozen=True)
class _MissingUnit:
    """高宽并列时，省略的宽度单位只能由同帧独立标注恢复。"""

    amount: int
    other_unit: str


_AXIS = rf"(高|宽)度?(?:是|为|有|:)?({_NUMBER})({_UNIT})?"
_PAIR = re.compile(rf"(?:(?:图[中里上]|这|它|标注)[\u4e00-\u9fff]{{0,7}}?)?{_AXIS}(?:,|和)?{_AXIS}")
_ROOM = (r"(?:(?:[你我]的?)?(?:可用)?(?:位置|空间|空位|地方)|[你我](?:的|家)[\u4e00-\u9fff]{1,6})")
_VERDICT = r"(?:完全|应该)?(?:可以|能|不能|无法)?(?:横着)?(?:放|摆|塞)(?:得?下|不下|得?进(?:去)?|不进)"
_RESTATED = re.compile(rf"(?:{_ROOM}(?:净?宽度?(?:是|为|有|:)?@|@宽){_VERDICT}|"
                       rf"{_VERDICT}{_ROOM}的?@(?:的?(?:空间|空位|位置|地方))?(?:里|内)?)")
_BOUND = r"(?:[你我]的?)?(?:可用)?(?:位置|空间|空位|地方)?的?(?:净宽|宽度?)"
_COMPARISON = re.compile(
    rf"([一-龥]{{0,12}}?)(?:宽度?|横向跨度|左右跨度)(?:是|有|为|:)?@[,。]?"
    rf"(?:比(?:{_BOUND}|[你我]给的)?@(?:的?(?:空间|位置|宽度))?(少|小|窄|多|大|宽)(?:了|出)?@|"
    rf"{_BOUND}(?:是|为|有|:)?@[,。]?(?:还|能)?(差|剩|富余|余)(?:下|了)?@)"
    rf"(?:[,。]?(?:所以)?({_VERDICT}))?")


def _comparison(text, available):
    """拆成物品外宽、原问空间与有方向的差值。差值只核算，不用它倒推图中尺寸。"""
    values = list(_SIZE.finditer(text))
    if len(values) != 3 or not available:
        return None
    row = _COMPARISON.fullmatch(_SIZE.sub("@", text).rstrip("。.!"))
    if not row or re.search(r"可用|预留|空间|位置|空位|地方|净|内|顶|余量|高度|深度|别的|其他|和|与|比", row[1]):
        return None
    width, repeated, difference = map(_length, values)
    if not width or repeated != available or not difference:
        return None
    gap = available[0] * _UNITS[available[1]][0] - width[0] * _UNITS[width[1]][0]
    direction = 1 if (row[2] or row[3]) in {"少", "小", "窄", "剩", "富余", "余"} else -1
    correct = gap == direction * difference[0] * _UNITS[difference[1]][0]
    if row[4]:
        correct = correct and (gap < 0) == bool(re.search("不|无法", row[4]))
    return width, correct


def has_fit_equation(question: str, caption: str) -> bool:
    """保留已自洽的原算式，防止缺少操作数的自由复核覆盖它。本检查不代表图像已经确认。"""
    if not (available := _capacity(question)):
        return False
    if valid_fit_line(caption, question):
        return True
    result = _comparison(_text(caption), available)
    return bool(result and result[1])


def _paired_width(text, available):
    """只取同一物件的高宽对中明确标明的宽。另述的可用空间逐值复核，高度不参与比较或复述。"""
    first, _, rest = text.rstrip("。.!").partition("。")
    if rest:
        first += "," + rest
    pair = _PAIR.match(first)
    if not pair or pair[1] == pair[4] or re.search(r"空间|位置|可用|内宽|净宽|顶宽|底宽|另一|以及|第二", pair[0]):
        return None
    tail = first[pair.end():].removeprefix(",")
    if tail and not re.fullmatch(_VERDICT, tail):
        values = list(_SIZE.finditer(tail))
        if (len(values) != 1 or _length(values[0]) != available
                or not _RESTATED.fullmatch(_SIZE.sub("@", tail))):
            return None
    measurements = {pair[i]: _quantity(pair[i + 1], pair[i + 2] or "") for i in (1, 4)}
    width, height = measurements["宽"], measurements["高"]
    if not width or not height or not width[1] and width[0] == height[0]:
        return None
    return width if width[1] else _MissingUnit(width[0], height[1])


def _object_width(caption: str, available):
    """原答可能先报物件标注，再回述用户的空间。后者必须逐值符合原问，不能被用作物件宽度。"""
    text = _text(caption.replace("、", ",")) if type(caption) is str else ""
    if "高" in text and "宽" in text:
        return _paired_width(text, available)
    if width := _width(caption):
        return width
    text = _text(caption)
    # 首答里的余量可能算错。只要读到的外宽、空间和角色明确，仍可让同帧标注独立核实外宽。
    if comparison := _comparison(text, available):
        return comparison[0]
    values = list(_SIZE.finditer(text))
    if not available or len(values) != 2:
        return None
    # 只接受完整的两段标注。物品“尺寸”必须另有原图明确横向标志或底部尺寸线佐证。
    layout = _SIZE.sub("@", text).rstrip("。.!").split(",")
    if len(layout) != 2:
        return None
    item = r"(?:图中|图上|标注的|这(?:件|个)物品的?)?(?:横向|底部|占地)?(?:尺寸|宽度?|跨度)(?:是|为|有|:)?@"
    if re.fullmatch(item, layout[0]) and _RESTATED.fullmatch(layout[1]) and _length(values[1]) == available:
        return _length(values[0])
    return None


def repeated_space(question: str, caption: str) -> bool:
    """首答照搬用户的空间宽度时，再独立查看一次物品。两者恰好等宽的情况也要核对。"""
    available = _capacity(question)
    return available is not None and _object_width(caption, available) == available


def _guide(jpeg, box):
    """无方向词的标注还必须紧靠下方横向尺寸线的中央。侧边纵深和上沿不能代替底部跨度。"""
    x, y, right, bottom = box
    if not (540 <= y <= 915 and 640 <= x + right <= 1360 and right - x >= bottom - y):
        return False
    try:
        import cv2
        import numpy as np
    except ImportError:
        return False
    try:
        image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE | cv2.IMREAD_IGNORE_ORIENTATION)
        if image is None or image.shape != (480, 640):
            return False
        lines = cv2.createLineSegmentDetector(cv2.LSD_REFINE_NONE).detect(image)[0]
        center = .32 * (x + right)
        for a, b, c, d in lines.reshape(-1, 4) if lines is not None else ():
            span = abs(c - a)
            if span < 180 or abs(d - b) > .30 * span or abs((a + c) / 2 - center) > .16 * span:
                continue
            gap = .48 * y - (b + (center - a) * (d - b) / (c - a))
            if -2 <= gap <= min(34, .86 * (bottom - y)):
                return True
    except (cv2.error, AttributeError):
        return False
    return False


def _mark(raw):
    """解码本机有限字段，拒绝夹带文字、异常坐标、未知单位或假数字。"""
    if type(raw) is not dict or raw.keys() != {"kind", "values", "box", "confidence"}:
        raise ValueError
    unit, values, box, score = raw["kind"], raw["values"], raw["box"], raw["confidence"]
    if (type(unit) is not str or unit not in _UNITS or type(values) is not list or len(values) != 2
            or type(box) is not list or len(box) != 4 or not all(type(n) is int for n in (*values, *box, score))
            or not 0 < values[0] < 10000000 or not 0 <= values[1] <= 2 or not 30 <= score <= 100
            or not 0 <= box[0] < box[2] <= 1000 or not 0 <= box[1] < box[3] <= 1000):
        raise ValueError
    return (values[0], unit), values[1], box, score


def _views(payload):
    """先完整核验四组清单。整帧隐私阻断或不合规的观察不能拿来补全单位。"""
    if type(payload) is not bytes or len(payload) > 8192:
        return []
    views = json.loads(payload)
    if type(views) is not list or len(views) != 4 or any(type(v) is not list or len(v) > 12 for v in views):
        return []
    return [[_mark(r) for r in view] for view in views]


def _same(first, box):
    """同一标注在不同尺度应相交，且四个边缘的偏移都在容差内。"""
    return (max(abs(a - b) for a, b in zip(first, box)) <= 32
            and all(min(first[i + 2], box[i + 2]) > max(first[i], box[i]) for i in (0, 1)))


def _restore_unit(rows, missing):
    """位置分开的另一标注也须在双尺度下稳定带单位。空间单位和单个孤立数字都不能补齐物宽。"""
    marks = [m for view in rows for m in view]
    units = {unit for (_, unit), _, _, _ in marks}
    if len(units) != 1 or missing.other_unit and missing.other_unit not in units:
        return None
    width = (missing.amount, next(iter(units)))
    boxes = [box for value, axis, box, _ in marks if value == width and axis != 2]
    if not boxes or any(value == width and axis == 2 for value, axis, _, _ in marks):
        return None
    for a, b in ((0, 1), (2, 3)):
        for value, axis, box, score in rows[a]:
            if (value == width or axis == 1 or score < 50 or any(_same(box, target) for target in boxes)
                    or any(_same(box, pos) and value != other for other, _, pos, _ in marks)):
                continue
            if any(other == value and label == axis and _same(box, pos) and rank >= 50
                   for other, label, pos, rank in rows[b]):
                return width
    return None


def _second_axis(rows, width):
    """第二轴在四个视图都需标出相同量值。快速算法可略去轴名，其数字和单位必须仍在同处。"""
    if any(value[1] != width[1] for row in rows for value, _, _, _ in row):
        return False
    for value, axis, first, _ in rows[0]:
        if axis != 2 or value == width:
            continue
        groups = [[m for m in row if m[0] == value] for row in rows]
        if any(len(group) != 1 for group in groups):
            continue
        _, other_axis, second, _ = groups[1][0]
        _, a, box, score = groups[2][0]
        _, b, peer, confidence = groups[3][0]
        if (other_axis != 2 or not _same(first, second) or a != b or a == 1
                or min(score, confidence) < 50 or not _same(box, peer)):
            continue
        # 快速读数若只覆盖“数字 + 单位”，左端可缩进，但右端、上下沿与主体必须仍然重合。
        if (all(abs(first[i] - box[i]) <= 24 for i in (1, 2, 3))
                and min(first[2], box[2]) - max(first[0], box[0]) >= .5 * (first[2] - first[0])
                and not any(_same(pos, box) and v != value for row in rows for v, _, pos, _ in row)):
            return True
    return False


def _evidence(rows, width, jpeg, *, named=False):
    """两种尺度在同处读到同一宽度，任一次出现冲突方向、第二项宽度或同处异值均放弃。"""
    marks = [m for view in rows for m in view]
    explicit = any(axis == 1 for _, axis, _, _ in marks)
    located = []
    for view in rows:
        found = [(box, score) for value, axis, box, score in view if value == width and axis == int(explicit)]
        if len(found) > 1:
            return ""
        located.append(found[0] if found else None)
    strong = [bool(mark and mark[1] >= 50) for mark in located]
    # 中英文准确识别都可能把拉丁单位打低分。优先要求快速算法复核同一项。
    if not (all(strong[:2]) or all(strong[2:]) or all(located[:2]) and any(strong[2:])):
        # 快速算法漏掉整条宽度时，只有首答和双尺度均指明宽度、两处都能核对底边尺寸线，
        # 且另一条独立轴的单位与位置获四次确认才继续。不同方向的数字绝不能拿来替代宽度。
        if not (named and explicit and all(located[:2]) and not any(located[2:])
                and _second_axis(rows, width) and all(_guide(jpeg, m[0]) for m in located[:2])):
            return ""
    first = next(item[0] for item in located if item)
    for value, axis, box, _ in marks:
        same = _same(first, box)
        if axis == 2 and abs(box[1] - first[1]) <= 32 and min(box[2], first[2]) > max(box[0], first[0]):
            return ""
        if same and value != width:
            return ""
        if not same and (axis == 1 or axis == 0 and (value == width or abs(box[1] - first[1]) <= 50)):
            return ""
    if explicit:
        return "标注宽度"
    return "底部横向跨度" if _guide(jpeg, first) else ""


def _label(amount, unit):
    """由规范数值和闭集单位重建读法，不带回模型或图中的其他字句。"""
    return f"{amount / 1000:.3f}".rstrip("0").rstrip(".") + _UNITS[unit][1]


def _sentence(available, width, basis):
    """逐项换到整数公制单位后比较。只有同单位才直接读出差额，不凭一条边判断纵深或安装间隙。"""
    gap = available[0] * _UNITS[available[1]][0] - width[0] * _UNITS[width[1]][0]
    verdict = "横着放不下" if gap < 0 else "只看宽度，横着放得下" if gap > 0 else "宽度刚好，没有余量"
    detail = f"图中{basis}是{_label(*width)}，可用宽度是{_label(*available)}"
    if gap and available[1] == width[1]:
        detail += ("，还差" if gap < 0 else "，还剩") + _label(abs(available[0] - width[0]), width[1])
    return f"{verdict}。{detail}。"


def valid_fit_line(line: str, question: str | None = None) -> bool:
    """核对播报句式、算术及指定原问的可用宽度，不能代替同帧凭据或授予读图权限。"""
    if type(line) is not str or not 16 <= len(line) <= 96:
        return False
    values = list(_SIZE.finditer(line))
    if len(values) not in (2, 3) or not (width := _length(values[0])) or not (available := _length(values[1])):
        return False
    if question is not None and available != _capacity(question):
        return False
    return any(_sentence(available, width, basis) == line for basis in ("标注宽度", "底部横向跨度"))


def fit_answer(jpeg: bytes, question: str, caption: str) -> str:
    """仅在后台执行同帧复读。无读数、无单位、冲突或超时均交回现有对话，不作全空间保证。"""
    available = _capacity(question)
    width = _object_width(caption, available)
    if (not available or not width or type(jpeg) is not bytes or not 4 < len(jpeg) <= 256 * 1024
            or not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9")):
        return ""
    try:
        result = subprocess.run([asset_dir() / "read-labels", "--fit"], input=jpeg, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=1.1, check=True)
        rows = _views(result.stdout)
        if isinstance(width, _MissingUnit):
            width = _restore_unit(rows, width)
        if not rows or not width or available[1] != width[1] and "多少" in question:
            return ""
        named = "宽" in caption and "尺寸" not in caption
        basis = _evidence(rows, width, jpeg, named=named)
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError, OverflowError):
        return ""
    return _sentence(available, width, basis) if basis else ""
