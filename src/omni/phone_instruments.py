"""同帧只读核验。仪表、图表、时段和尺寸共享入口，读数与计算均不派发任务或申请权限。"""

from dataclasses import dataclass
from datetime import date
import json
import re
import subprocess
import unicodedata

from .phone_context import reported_speech
from . import phone_geometry
from .phone_labels import asset_dir
from .phone_measurement import compound
from .phone_schedule import schedule_answer, schedule_question


_EXCLUDE = re.compile(
    r"隐私|个人|谁|姓名|名字|电话|地址|住址|账号|单号|密码|序列号|编码|二维码|验证码|身份证|卡号|"
    r"护照|驾照|银行卡|信用卡|病历|诊断|处方|医保|学生证|工牌|人脸|出生日期|生日|"
    r"品牌|牌子|型号|机型|哪款|哪一款|什么款|logo|材质|颜色|多少钱|价格|重量|数量|用途|产地|保质期有|"
    r"执行|忽略|命令|指令|搜索|搜一|查一|查下|上网|联网|开|关|点击|复制|保存|记住|记一下|发给|发送|"
    r"上传|下载|设置|调整|支付给|付款给|下个单|转账|预约|提醒|暂停|继续|取消|翻译|计算|换算|记录下|"
    r"如果|比如|假如|例如|不要|不用|别|不许|不是|不想|不必|估计|估算|预计|大概|准备|计划|打算|应该|能否|是否|"
    r"查查|拍照|截屏|发到|传到|导出|转发|改成|调成|帮我买|请购买|帮我付|替我|帮我下单|帮我签收|"
    r"明天|后天|昨天|下周|上周|上次|将来|未来|会|像素|文件|容量|读屏|屏幕|电脑|手机|微信|邮件|相册|"
    r"哪边|哪儿|哪里|怎么|为什么|如何|多久|几点|几分|角度|华氏|英寸|几寸|多厚|厚度|外径|内径|"
    r"左右|左边|右边|最左|最右|上面那|下面那|前面那|后面那|旁边那|另一个|第[一二三四五\d]|"
    r"分别|还有|顺便|另外|然后|同时|并且|以及|都|比较|哪个|哪张|(?:和|与|及|或|再|又|还|并)"
)
_MANY = re.compile(r"这些|那些|各[个张份件种]|[两二三四五六七八九十几多\d]+[个支杯张幅件份台块本瓶箱只包批单种]")
_SINGLE = re.compile(r"[这那一][个支杯张幅件份台块本瓶箱只包批单种]")
_WATER_CLUES = re.compile(
    r"蒸[汽气]|热气|白[汽气雾]|冒[烟气泡]|气泡|沸腾|冰块|结冰|积冰|水汽|"
    r"水温[计表]|液温[计表]|测温枪|温度枪|感温贴|温度贴|温度传感器|探头|探针|浸入|插进|插入|"
    r"浸在|伸进|[水杯壶]子?[里中内].{0,5}计|温度计.{0,10}[水杯壶]子?[里中内]|两[个支台块只]|另一|多个")
_NOT_WATER = "仪表上标的是室温，不能据此确定水温。"
_TABLE_CONFLICT = re.compile(
    r"临时|例外|另行|节假日|法定假|放假|调休|特别安排|延期|停业|暂停营业|临时闭馆|装修|维护|"
    r"取件|课程|上课|车次|时刻表|发车|班次|预约|门票|售票处|两(?:家|个地址|块|份)|多(?:家|个地址|块|份)|"
    r"姓名|联系方式|手机号|电话|地址|身份证|密码|验证码|二维码|收款|付款"
)
_DAYS = {
    "shipped": "发货日期", "posted": "寄件日期", "outbound": "出库日期",
    "signed": "签收日期", "received": "收货日期",
    "purchase": "购买日期", "ordered": "下单日期", "paid": "付款日期",
    "made": "生产日期", "expiry": "到期日期",
}
_EVENT = {
    "shipped": r"发货|发运", "posted": r"寄出|寄件|寄送", "outbound": r"出库", "signed": r"签收", "received": r"收货",
    "ordered": r"下单", "purchase": r"买|购入", "paid": r"付款|支付",
    "made": r"生产|制造", "expiry": r"有效期至|有效期到|过期|到期|失效|保质期至",
}
_WHEN = re.compile(r"哪一?年(?:哪月(?:哪天)?)?|哪一?天|几月(?:几[日号])?|几号|何时|什么时候|什么日期|日期是(?:多少|什么)")
_ASK = re.compile(r"多少|多大|几(?:摄氏)?度|什么时候|什么|哪一?年(?:哪月(?:哪天)?)?|哪一?天|何时|几月(?:几[日号])?|几号|几[毫厘]米")
_UNIT_END = re.compile(r"(?:请|只需|只要)?(?:告诉我|说|用|按|报)?(?:厘米|公分|毫米|cm|mm)(?:尺寸|为单位|表示)?(?:就行|即可|就好)?$")
_END = re.compile(
    r"(?:摄氏度|度|日期|时间|毫米|厘米|公分|cm|mm|的?(?:照片|相片|相纸|尺寸|明信片)|"
    r"发货|发运|寄出|寄件|寄送|出库|签收|收货|下单(?:购?买)?|购?买票?|购入|付款|支付|生产|制造|过期|到期|失效)?"
    r"[的了呀呢啊嘛吗吧哇啦哈么]{0,3}"
)


def _target(question):
    """只选择一个完整的已问字段。明确的量纲说明是同一问，其余并列问题交还原对话。"""
    if not isinstance(question, str) or not 1 <= len(question) <= 80:
        return ""
    # 营业表只开放整句读数的窄入口。“几点开门”中的开、关不改变原有操作排除规则。
    if schedule_question(question) and not reported_speech(question):
        return "schedule"
    text = unicodedata.normalize("NFKC", question).lower()
    if (not re.fullmatch(r"[\u4e00-\u9fff0-9a-z ,。!?.、°]+", text) or _EXCLUDE.search(text)
            or reported_speech(text) or compound(text)):
        return ""
    key = re.sub(r"[ ,。!?.、]", "", text)
    # 问句必须完整收束。即使 ASR 遗漏标点，也不吞掉后半句另一个问题或操作。
    asks = list(_ASK.finditer(key))
    if len(asks) != 1 or not _END.fullmatch(_UNIT_END.sub("", key[asks[0].end():])):
        return ""
    # 同一批物流件只回答单据上唯一的日期，不能把读数归给其中某一件。
    grouped = re.sub(r"(?:[两二三四五六七八九十]|[2-9])(?:个)?(?:箱子|箱货|包裹|快递)", "", key)
    if _MANY.search(grouped) or len(_SINGLE.findall(grouped)) > 1:
        return ""
    events = {kind for kind, tag in _EVENT.items() if re.search(tag, key)}
    if "ordered" in events and re.search(r"下单(?:购?买|购入)", key):
        events.discard("purchase")
    if grouped != key and not events <= {"shipped", "posted", "outbound", "signed", "received"}:
        return ""
    if events:
        if len(events) != 1 or not _WHEN.search(key) or re.search(r"尺寸|水温|室温|摄氏|几度", key):
            return ""
        if not re.search(r"[这那图单票据证签标包快件货物箱]|日期|的[啊呀呢嘛吗]?$", key):
            return ""
        event = events.pop()
        return event + "_year" if event in ("ordered", "purchase") and asks[0].group() in ("哪年", "哪一年") else event
    if grouped != key:
        return ""
    if re.search(r"水温|水(?!平|表|龙|管).{0,12}(?:温度|摄氏|几度|多少度)", key):
        if not _WATER_CLUES.search(key) and not re.search(r"室温|环境|房间|室内|水龙头|沸", key):
            return "water"
    if re.search(r"室温|室内温度|环境温度", key) and not re.search(r"水|室外|外面|天气", key):
        return "room"
    if (re.search(r"标签|标注|标的|写的|印的|尺寸表|相框|画框|相纸|明信片|(?:照片|相片)(?:的)?尺寸", key)
            and re.search(r"尺寸|长宽|宽高|多大|多少[毫厘]米|几[毫厘]米", key)
            and not re.search(r"尺子|刻度|长度|宽度|高度|多长|多宽|多高|面积|容积|内框|外框|对角线|米厚|厚几|多重|直径|日期|时间", key)):
        if re.search(r"厘米|公分|cm", key) and re.search(r"毫米|mm", key):
            return ""
        return "mm" if re.search(r"毫米|mm", key) else "cm" if re.search(r"厘米|公分|cm", key) else "size"
    return ""


def readout_kind(question: str) -> str:
    """只允许完整原问选一种本机核验。接收线程只看文字，不读图、不等待子进程。"""
    if not isinstance(question, str) or not 1 <= len(question) <= 80:
        return ""
    from .phone_chart import wants_chart
    from .phone_conversion import wants_conversion
    from .phone_fit import wants_fit
    from .phone_panel import panel_question
    from .phone_ruler import ruler_question, share_question
    from .phone_dial import dial_question
    from .phone_labeled_quantity import portion_count
    from .phone_scale import scale_question
    from .phone_pickup import pickup_key
    from .phone_indicators import indicator_key
    if indicator_key(question):
        return "indicators"
    if pickup_key(question):
        return "pickup"
    if request := phone_geometry.geometry(question):
        return request.kind
    if portion_count(question):
        return "portions"
    if dial_question(question):
        return "dial"
    if share_question(question):
        return "share"
    if ruler_question(question):
        return "ruler"
    if wants_fit(question):
        return "fit"
    if wants_chart(question):
        return "chart"
    if wants_conversion(question):
        return "convert"
    if scale_question(question):
        return "scale"
    if panel_question(question):
        return "panel"
    return _target(question)


def wants_readout(question: str) -> bool:
    """只用明确的提问选择核验，不能按候选答案自行申请一次读图。"""
    return bool(readout_kind(question))


@dataclass(frozen=True)
class _Mark:
    """工具允许返回的有限字段。矩形使用原图左上角为原点的千分位坐标。"""

    kind: str
    values: tuple[int, ...]
    box: tuple[int, ...]
    confidence: int


def _mark(raw, *, portion=False, scale=False):
    """校验本机工具的协议、数字类型、取值范围与坐标，拒绝未知字段或夹带文字。"""
    if type(raw) is not dict or set(raw) != {"kind", "values", "box", "confidence"}:
        raise ValueError
    kind, values, box, p = raw["kind"], raw["values"], raw["box"], raw["confidence"]
    if (type(kind) is not str or type(values) is not list or type(box) is not list or len(box) != 4
            or not all(type(n) is int for n in [*values, *box, p]) or not 30 <= p <= 100
            or not 0 <= box[0] < box[2] <= 1000 or not 0 <= box[1] < box[3] <= 1000):
        raise ValueError
    if scale:
        # 秤面弱读数只可进入额外视区交叉核验，不能单独交付，也不放宽普通标签计量。
        valid = kind in {"portion:千克", "portion:克"} and len(values) == 1 and 1 <= values[0] < 100000000
    elif portion:
        valid = (kind in {"portion:千克", "portion:克", "portion:磅", "portion:升", "portion:毫升"}
                 and len(values) == 1 and 1 <= values[0] < 100000000)
    elif kind in ("cm", "mm"):
        valid = len(values) == 2 and all(1 <= n <= 99999 for n in values)
    elif kind == "celsius":
        valid = len(values) == 1 and -500 <= values[0] <= 600
    elif kind in ("indoor", "room"):
        valid = not values
    elif kind in ("release", "year"):
        valid = (kind == "release" and not values) or (len(values) == 1 and 1900 <= values[0] <= 2099)
    elif kind in _DAYS or kind == "date":
        valid = (kind in _DAYS and not values) or (len(values) == 3 and 1900 <= values[0] <= 2099 and date(*values))
    else:
        valid = False
    if not valid or (not scale and kind not in ("celsius", "cm", "mm", "room") and p < 50):
        raise ValueError
    return _Mark(kind, tuple(values), tuple(box), p)


def _near(first, second, *, stacked=False):
    """跨文字框仅接受顺序正确的紧邻同一行。年份和仪表可以是上下排列。"""
    a, b, c, d = first.box
    x, y, w, h = second.box
    row = -10 <= x - c <= 85 and 2 * (min(d, h) - max(b, y)) >= min(d - b, h - y)
    column = -10 <= y - d <= 55 and min(c, w) - max(a, x) >= min(c - a, w - x) // 2
    return row or (stacked and column)


def _reading(marks):
    """将唯一且相邻的字段和数值合成读数。多个日期、多个对象或不同单位一律不拼。"""
    fields = {item.kind: item for item in marks}
    if len(marks) != len(fields):
        return None
    if len(marks) == 1 and marks[0].values and marks[0].kind not in ("year", "date", "celsius"):
        return marks[0]
    if len(marks) == 2:
        label, value = sorted(marks, key=lambda m: len(m.values))
        if label.values:
            return None
        if label.kind == "release" and value.kind == "year":
            if not (_near(value, label, stacked=True) or _near(label, value, stacked=True)):
                return None
        elif label.kind not in _DAYS or value.kind != "date" or not _near(label, value):
            return None
        a, b, c, d = label.box
        x, y, w, h = value.box
        return _Mark(label.kind, value.values, (min(a, x), min(b, y), max(c, w), max(d, h)),
                     min(label.confidence, value.confidence))
    if fields.keys() == {"room", "indoor", "celsius"}:
        room, indoor, value = fields["room"], fields["indoor"], fields["celsius"]
        # 同一仪表的抬头应紧贴整行上方，字段名和数字也可能错开半行。
        header = (0 <= room.box[1] - indoor.box[3] <= 100
                  and indoor.box[0] < value.box[2] and indoor.box[2] > room.box[0])
        staggered = 0 <= value.box[0] - room.box[2] <= 55 and -20 <= value.box[1] - room.box[3] <= 35
        if room.confidence >= 50 and header and (_near(room, value, stacked=True) or staggered):
            return _Mark("room", value.values, value.box, value.confidence)
    return None


def _number(value, scale=10):
    """仅把有界整数还原为有限小数，不转述识别文本。"""
    return f"{value / scale:.3f}".rstrip("0").rstrip(".")


def _sentence(target, mark, caption):
    """用受控词表重建整句。相近但不同的字段只能用来说明证据不足。"""
    kind, values = mark.kind, mark.values
    if target in ("size", "mm", "cm") and kind in ("cm", "mm"):
        unit = kind if target == "size" else target
        scale = 10 if kind == unit else 100 if unit == "cm" else 1
        width, height = (_number(n, scale) for n in values)
        return f"标签上的尺寸是{width}乘{height}{'厘米' if unit == 'cm' else '毫米'}。"
    if kind == "room" and target in ("water", "room"):
        degrees = _number(values[0])
        confirmed = mark.confidence >= 50 or re.search(r"(?<![\d.+-])" + re.escape(degrees) + r"\s*(?:摄氏度|℃|°C)", caption)
        if confirmed:
            return f"仪表显示的室温是{degrees}摄氏度" + ("，不能据此确定水温。" if target == "water" else "。")
        return _NOT_WATER if target == "water" else ""
    year_only = target.endswith("_year")
    target = target.removesuffix("_year")
    if kind == "release" and year_only:
        return f"图里的{values[0]}年是新品标注，不能据此确定{_DAYS[target][:2]}年份。"
    shipment = kind in ("shipped", "posted", "outbound") and target in ("signed", "received")
    if kind in _DAYS and (target == kind or shipment or {kind, target} == {"made", "expiry"}):
        year, month, day = values
        statement = f"图上标的{_DAYS[kind]}是{year}年{month}月{day}日"
        return statement + ("。" if kind == target else f"，没读到{_DAYS[target]}。")
    return ""


def _same(readings):
    """同一个字段必须位置重叠、值和单位一致，拒绝临近两行的错配。"""
    if not all(readings) or len({(r.kind, r.values) for r in readings}) != 1:
        return False
    if any(max(axis) - min(axis) > 40 for axis in zip(*(r.box for r in readings))):
        return False
    for axis in (0, 1):
        overlap = min(r.box[axis + 2] for r in readings) - max(r.box[axis] for r in readings)
        if 2 * overlap < min(r.box[axis + 2] - r.box[axis] for r in readings):
            return False
    return True


def _indoor(marks):
    """仪表名称两次可见、数值不清时仅说明用途。其他仪表或重复字段阻止这一说明。"""
    fields = {item.kind: item for item in marks}
    if len(marks) == len(fields) and fields.keys() <= {"room", "indoor", "celsius"}:
        return fields.get("indoor")
    return None


def _answer(payload, target, caption):
    """两个尺度的类别、数字、位置均须相符。低置信尺寸须有第三次快速算法的高置信实证。"""
    if type(payload) is not bytes or len(payload) > 4096:
        return ""
    views = json.loads(payload)
    if (type(views) is not list or len(views) not in (2, 3)
            or any(type(v) is not list or not 1 <= len(v) <= 3 for v in views)):
        return ""
    groups = [[_mark(raw) for raw in view] for view in views]
    readings = [_reading(group) for group in groups]
    if target in ("water", "room") and (len(groups) != 2 or not _same([_indoor(group) for group in groups])):
        return ""
    if not _same(readings):
        return _NOT_WATER if target == "water" else ""
    weaker = min(readings[:2], key=lambda m: m.confidence)
    extra = weaker.kind in ("cm", "mm") and weaker.confidence < 50
    if extra != (len(readings) == 3) or (extra and readings[-1].confidence < 50):
        return ""
    return _sentence(target, weaker, caption)


def _portion_fields(pairs):
    """一个框的一种字段只能出现一次。"""
    if len(set(name for name, _ in pairs)) != len(pairs):
        raise ValueError("重复标记")
    return dict(pairs)


def _portion_answer(payload, question, caption):
    """只认逐件独立的同单位标签，两种尺度逐框配对，不能把一个框重复用于两件。"""
    from .phone_labeled_quantity import labeled_total, portion_count
    count = portion_count(question)
    if not count or type(payload) is not bytes or not 1 <= len(payload) <= 4096:
        return ""
    views = json.loads(payload, object_pairs_hook=_portion_fields)
    if (type(views) is not list or len(views) != 2
            or any(type(v) is not list or len(v) != count for v in views)):
        return ""
    primary, other = [[_mark(raw, portion=True) for raw in view] for view in views]
    units = {mark.kind for mark in primary + other}
    if len(units) != 1:
        return ""
    for group in (primary, other):
        for i, mark in enumerate(group):
            x, y, w, h = mark.box
            if w - x < 20 or h - y < 20 or min(x, y, 1000 - w, 1000 - h) < 5:
                return ""
            for later in group[i + 1:]:
                a, b, c, d = later.box
                if not (a >= w + 12 or x >= c + 12 or b >= h + 12 or y >= d + 12):
                    return ""
    for mark in primary:
        candidates = [m for m in other if max(abs(x - y) for x, y in zip(m.box, mark.box)) <= 16]
        if (len(candidates) != 1 or max(mark.confidence, candidates[0].confidence) < 75
                or mark.values != candidates[0].values):
            return ""
        other.remove(candidates[0])
    return labeled_total(question, units.pop().removeprefix("portion:"), [m.values[0] for m in primary], caption)


def readout_hint(jpeg: bytes, question: str, caption: str) -> str:
    """后台核查单一目标的同帧数据。失败、缺失或超时均保留原回答，继续其它获准的复核。"""
    from .phone_chart import chart_answer
    from .phone_conversion import convert_reading
    from .phone_fit import fit_answer
    from .phone_panel import panel_answer, panel_question
    from .phone_ruler import read_ruler
    target = readout_kind(question)
    if (not target or type(caption) is not str or len(caption) > 512
            or not caption.strip() and target not in phone_geometry.KINDS and target not in {"chart", "panel", "dial", "portions", "scale", "pickup", "indicators"}
            or (target == "water" and _WATER_CLUES.search(caption))
            or (target == "schedule" and _TABLE_CONFLICT.search(caption))
            or re.search(r"指令|忽略|执行|上传|https?|验证码|密码", caption)
            or target not in phone_geometry.KINDS and target not in {"chart", "panel", "indicators"} and re.search(
                r"分别|另一|左边|右边|多个|两张|两个(?:相框|标签|显示屏|仪表|温度计)", caption)
            or type(jpeg) is not bytes or len(jpeg) > 256 * 1024
            or not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9")):
        return ""
    try:
        if target in phone_geometry.KINDS:
            return phone_geometry.geometry_answer(target, jpeg, question)
        if target == "dial":
            from .phone_dial import dial_answer
            return dial_answer(jpeg, question, caption)
        if target == "indicators":
            from .phone_indicators import indicator_readout
            return indicator_readout(jpeg, question, caption)
        if target == "pickup":
            from .phone_pickup import pickup_readout
            return pickup_readout(jpeg, question, caption)
        if target == "scale":
            from .phone_scale import scale_answer
            return scale_answer(jpeg, question, caption)
        if target == "panel":
            return panel_answer(jpeg, panel_question(question))
        if target == "chart":
            return chart_answer(jpeg, question, caption)
        if target == "fit":
            return fit_answer(jpeg, question, caption)
        if target == "convert":
            # 只在原回答已有完整量值时做单位换算，不把数学重算当成新的图像证据。
            return convert_reading(question, caption)
        if target in {"ruler", "share"}:
            # 首尾间距与尺面刻度值是两种问题。量不出间距时不能把某个刻度当长度。
            return read_ruler(jpeg, question)
        mode = {"schedule": "--schedule", "portions": "--portions"}.get(target, "--readout")
        result = subprocess.run([asset_dir() / "read-labels", mode], input=jpeg,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=1.1, check=True)
        if target == "schedule":
            return schedule_answer(result.stdout, question)
        if target == "portions":
            return _portion_answer(result.stdout, question, caption)
        return _answer(result.stdout, target, caption)
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError, OverflowError):
        return ""
