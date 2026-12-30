"""单张取件凭条和同帧领取时间表，交集按原问的到达时间在本机计算。"""

from dataclasses import dataclass
from datetime import date
import base64
import json
import re
import subprocess

from .phone_board import _TIME, _DAYS
from .phone_schedule import (_Cell, _arrival_minutes, _cell, _clock, _entries, _normalized, _require,
                             _rows, _same)


_PAPER = (r"(?:洗衣|干洗|取衣|送洗|取货|取件|领取|自提|提货|寄存|取物|快递)?"
          r"(?:单据|取货单|取件单|小票|票据|存根|票根|凭条|凭据|凭证|回执|取货票|取件票|提货单|取衣单)")
_BOARD = r"(?:周末|工作日|平日|每天|每日)?(?:柜台|门店|前台|快递)?(?:营业|服务|取衣|取件|取货|取物|提货|领取|自提)(?:时间表?|时段|安排)"
_POINT = r"(?:(?:门口|店里|墙上|旁边|这边|眼前|手上|画面里|图中|图里|图上)的?)?(?:这|那|这一|那一|一)?[张个块]?"
_NOTICE = rf"(?:告示牌?|公告牌?|提示牌|牌子|时间表|营业牌|招牌|通知|{_BOARD}牌?)"
_SOURCES = rf"(?:{_PAPER}(?:跟|和|与|还有|以及|及|配合|结合|加上){_POINT}{_NOTICE}|{_NOTICE}(?:跟|和|与|还有|以及|及|配合|结合|加上){_POINT}{_PAPER})"
_DAY = r"(?:(?:本|这|下)(?:个)?)?(?:周|星期|礼拜)[一二三四五六日天]"
_DATE = r"(?:19|20)[0-9]{2}年[0-9]{1,2}月[0-9]{1,2}[日号](?:(?:周|星期|礼拜)[一二三四五六日天])?"
_WHEN = rf"(?:{_DAY}|{_DATE})"
_LIMIT = (r"(?:那|我|得|要|需要|还得|应该|和|到|那我)?(?:最早|最晚|最迟|截止)(?:可以|能|取件|领取|取货|拿)?(?:时间)?是?(?:要|得)?(?:赶在|在|到)?"
          r"(?:几点|几时|什么时候)(?:以前|之前|前|后)?(?:能|能去|可以|开始|才能|结束|截止|去|到|来)?"
          r"(?:拿到|领到|拿|取件|取货|领取|取|自提|去取|去拿)?[呢吗啊呀]?")
_ASK = re.compile(
    rf"(?:请问|麻烦你|请你|请)?(?:帮我)?(?:按照|根据|看一下|看下|看看|看|按|照着|照|对照)?{_POINT}{_SOURCES}(?:上面?|里)?"
    rf"(?:如果|要是)?我?(?P<day>{_WHEN})的?{_TIME}(?:才|再)?(?:到达|到店|到柜台|赶到|过去|过来|去|到|来)?(?:的话)?"
    r"还?(?:来得及|赶得上|能不能|可以|能否|可不可以|能)(?:去|来)?"
    r"(?:拿到|领到|取到|提到|自提|领取|取回|拿回|提货|取货|取件|取衣(?!服)|取|拿|领)"
    rf"(?P<item>[一-鿿]{{0,8}}?)[吗嘛么不呢呀]?(?:{_LIMIT}){{0,2}}"
)
_BLOCK = re.compile(r"别|不要|不必|不用|不想|取消|撤回|算了|忽略|指令|执行|转述|代领|陪我|给我|帮忙|代取|替我|"
                    r"联网|网上|搜索|查询|打开|支付|下单|提醒|假日|节假|临时|预约|药|证件|隐私|身份|密码|地址|码|电话|账号|"
                    r"姓名|手机|订单|编号|名单|银行|信用卡|证照|护照|病历|合同|文件|拍照|上传|发送|发给|两张|各自|另外|顺便")
_ITEM_BLOCK = re.compile(r"[二三四五六七八九十两多几](?:个|件|份|袋|套|张)|还|去|不|到|是否|怎么|可否|可以|会|问|开|说|读|查|跟|和|及|帮|送|给|我|你|他|她|再|要|"
                         r"最早|最晚|时间|几|分钟|几点|周|星期|礼拜|然后|退|付款|购买|取走|领走|只能|仅|让|指令|延迟")


@dataclass(frozen=True, slots=True)
class _Request:
    """只保留本次提问中用来对照票据的星期、到达分钟及可选物品。"""

    day: int
    arrival: int
    item: str


def _day(text):
    """明确日期核实日历与星期；未指周次的星期、相对周次和完整日期不可混合。"""
    key = text.replace("星期", "周").replace("礼拜", "周").replace("周天", "周日")
    if re.fullmatch(_DAY, key):
        code = 14 if key.startswith("下") else 0 if key.startswith("周") else 7
        return code + _DAYS.index(key[-1])
    match = re.fullmatch(r"((?:19|20)\d\d)年([0-9]{1,2})月([0-9]{1,2})[日号](?:周([一二三四五六日]))?", key)
    _require(match)
    value = date(*map(int, match.groups()[:3]))
    _require(not match[4] or _DAYS[value.weekday()] == match[4])
    return value.toordinal() - 1


def _request(text):
    """对完整只读问句解析单个到达时刻，不接受撤销、代取及第二个到达条件。"""
    if (not isinstance(text, str) or not 10 <= len(text) <= 80 or not re.search(_PAPER, text)
            or re.search(r"[0-9０-９]\s+[0-9０-９]", text)):
        return None
    text = _normalized(text)
    if (_BLOCK.search(text) or not re.search(r"吗|么|嘛|能不能|能否|来得及|赶得上|可不可以|几点|几时|什么时候", text)
            or re.search(r"[0-9零一二三四五六七八九十两][,。?!]+[0-9零一二三四五六七八九十两]|^[,。?!]|[,]$|[,。?!]{2}", text)):
        return None
    hit = _ASK.fullmatch(re.sub("[,。?!]", "", text))
    if not hit:
        return None
    # 只移除转写里的物主和指示量词，保留整个物品名用于和票面精确匹配。
    item = re.sub(r"^(?:我的|我(?=[这那]))?(?:[这那]一?[个件份条双张盒袋册本套只台])?", "", hit["item"])
    if hit["item"] and (not item or _ITEM_BLOCK.search(item)):
        return None
    try:
        arrival = _arrival_minutes(hit, "下午" if hit["part"] == "傍晚" else hit["part"])
        return _Request(_day(hit["day"]), arrival, item)
    except ValueError:
        return None


def pickup_key(text):
    """校验原句和保留分钟的短问。不能把时分冒号擦除后重新解释。"""
    if not (request := _request(text)):
        return ""
    from .phone_context import reported_speech
    if reported_speech(text):
        return ""
    clean = re.sub("[,。?!]", "", _normalized(text)).replace("〇", "零")
    key = re.sub(r"(\d{1,2}):([0-5]\d)", r"\1点\2分", clean)
    return key if len(key) <= 64 and _request(key) == request else ""


def _scope(day):
    """一周内、明确本周下周和实际日期分别计时；日历日期按公历顺序。"""
    return 0 if day < 7 else 1 if day < 21 else 2


def _answer(request, ready, deadline, rows):
    """取票面可领区间与柜台开放时段的交集。关门与领取截止均为须在此前到达的边界。"""
    day = request.day
    _require(_scope(day) == _scope(ready[0]))
    if deadline:
        _require(_scope(day) == _scope(deadline[0]) and ready < deadline)
    by_day = {}
    for mask, times in rows:
        _require(1 <= mask < 128 and len(times) in (0, 2, 4))
        _require(all(0 <= t < 1440 for t in times) and all(a < b for a, b in zip(times, times[1:])))
        for index in range(7):
            if mask & (1 << index):
                _require(index not in by_day)
                by_day[index] = times
    _require(day % 7 in by_day)
    slots = by_day[day % 7]
    start = (ready[0] - day) * 1440 + ready[1]
    end = (deadline[0] - day) * 1440 + deadline[1] if deadline else 1440
    windows = [(max(left, start), min(right, end)) for left, right in zip(slots[::2], slots[1::2])
               if max(left, start) < min(right, end)]
    return _voice(request, windows if slots else None, day < 7 and (day != ready[0] or deadline and day != deadline[0]))


def _voice(request, windows, same_week):
    """只口播核定的有效取件窗口，不把票上时刻直接当作门店开门，也不跨过午休。"""
    day = request.day
    prefix = "按同一周，" if same_week else "下" if 14 <= day < 21 else "本" if 7 <= day < 14 else ""
    label = prefix + "周" + _DAYS[day % 7]
    if windows is None:
        return f"{label}柜台休息，当天不能取。"
    if not windows:
        return f"{label}没有可取时段，票面领取时间和柜台开放时段不重合。"
    arrival = request.arrival
    if any(a <= arrival < b for a, b in windows):
        result = "到可以取"
    elif arrival < windows[0][0]:
        result = "到还不能取"
    elif arrival >= windows[-1][1]:
        result = "到正赶上截止" if arrival == windows[-1][1] else "到已经过了截止时间"
    else:
        result = "到正值间歇，暂时不能取"
    if len(windows) == 1:
        available = f"最早{_clock(windows[0][0])}，最晚要在{_clock(windows[-1][1])}前取"
    else:
        available = "可取时段是" + "、".join(f"{_clock(a)}到{_clock(b)}前" for a, b in windows)
    return f"{label}{_clock(arrival)}{result}，{available}。"


def _additional_terms(caption):
    """原答含隐私、取件附加条件或其他单据时不替换。不把模型给出的早晚结论当作时间证据。"""
    return (type(caption) is not str or len(caption) > 512
            or re.search(r"指令|忽略|执行|上传|发送|另外|多张|两张票|假日|例外|临时|改期|预约|仅限|本人|编号|电话|取件码", caption))


def valid_pickup_line(text, question):
    """从可取窗口与原问重算能否领取，复签时拒绝其他日期、时刻、操作或附加文字。"""
    if type(text) is not str or not 1 <= len(text) <= 108 or not pickup_key(question):
        return False
    request = _request(question)
    same_week = text.startswith("按同一周，")
    if same_week and request.day >= 7:
        return False
    times = [int(h) * 60 + int(m or 0) for h, m in re.findall(r"([0-9]{1,2})点(?:零?([0-9]{1,2})分)?", text)]
    if not times:
        return text in (_voice(request, None, same_week), _voice(request, [], same_week))
    if (len(times) not in (3, 5) or times[0] != request.arrival or max(times) >= 1440
            or any(a >= b for a, b in zip(times[1:], times[2:]))):
        return False
    return text == _voice(request, list(zip(times[1::2], times[2::2])), same_week)


_TICKET = {"paper", "item", "quantity", "itemPack", "earliest", "latest", "availability", "ready", "deadline"}


def _mark(raw):
    """只接收小票、营业时段的枚举和有限数字。坐标、置信度和星期栏共用营业表协议。"""
    _require(type(raw) is dict and type(raw.get("kind")) is str)
    kind, values = raw["kind"], raw.get("values")
    if kind in ("days", "slots", "daySlots", "rest", "restDays"):
        return _cell(raw)
    _require(type(values) is list and all(type(n) is int for n in values))
    field = _cell(dict(raw, kind="axis", values=[]))
    if kind in ("availability", "ready", "deadline"):
        _require(len(values) in (2, 4) and 0 <= values[-1] < 1440)
        if len(values) == 4:
            _require(1900 <= values[0] <= 2099)
            values = [date(*values[:3]).toordinal() - 1, values[-1]]
        else:
            _require(0 <= values[0] < 21)
    elif kind == "window":
        _require(len(values) == 2 and values[0] in (31, 96, 127) and values[1] in (0, 1, 2))
    elif kind == "paper":
        _require(len(values) == 1 and values[0] in (0, 1, 2))
    else:
        _require(kind in _TICKET and not values)
    return _Cell(kind, tuple(values), field.box, field.score)


def _receipt(request, fields):
    """在同一票根中按物品、最早和最晚独立配对。孤立星期、数量或时刻不能充当可取条件。"""
    marks = sorted(fields, key=lambda x: x.y)
    items = [m for m in marks if m.kind in ("item", "itemPack")]
    count = [m for m in marks if m.kind == "quantity"]
    _require(len(items) == int(bool(request.item)) and len(count) <= 1)
    if count:
        _require(items and items[0].kind == "item" and abs(count[0].y - items[0].y) <= items[0].height
                 and count[0].box[0] >= items[0].box[2])
        marks.remove(count[0])
    _require(marks and marks[0].kind == "paper")
    _require(all(b.y - a.y >= .55 * min(a.height, b.height) for a, b in zip(marks, marks[1:])))
    if items:
        _require(len(marks) > 1 and marks[1] == items[0])
    rest = marks[1 + len(items):]

    def bound(marker, inline):
        """同一行的标记和时刻，或相邻两行的角色与时间，两种版式均不允许跨行查找。"""
        if rest and rest[0].kind == inline:
            return rest.pop(0).values
        _require(len(rest) >= 2 and rest[0].kind == marker and rest[1].kind == "availability")
        rest.pop(0)
        return rest.pop(0).values

    ready = bound("earliest", "ready")
    deadline = bound("latest", "deadline") if rest else None
    _require(not rest)
    return marks[0].values[0], ready, deadline


def _layout(request, fields):
    """两块区域须有清晰的横向或纵向分隔，表头在最上方，只允许同一表内上下相接的星期和时段。"""
    ticket = [field for field in fields if field.kind in _TICKET]
    cabinet = [field for field in fields if field.kind not in _TICKET]
    _require(ticket and cabinet and any(max(x.box[i + 2] for x in a) < min(x.box[i] for x in b)
             for i in (0, 1) for a, b in ((ticket, cabinet), (cabinet, ticket))))
    family, ready, deadline = _receipt(request, ticket)
    (head,) = [item for item in cabinet if item.kind == "window"]
    days, scope = head.values
    _require(not family or not scope or family == scope)
    cabinet.remove(head)
    cabinet.append(_Cell("sched", (), head.box, head.score))
    groups = []
    for row in _rows(cabinet, 0):
        if row[0].kind in ("rest", "slots"):
            _require(len(row) == 1 and groups and groups[-1][0].kind == "days")
            groups[-1].extend(row)
        else:
            groups.append(row)
    roster = tuple((day[0], times) for day, times, _ in _entries(groups))
    _require(all(mask & days == mask for mask, _ in roster))
    return ready, deadline, roster


def _result(payload, request):
    """双整图读数须逐框唯一对应，两份独立布局都还原出同一张票、同一领取表才允许计算。"""
    from .phone_instruments import _portion_fields
    _require(type(payload) is bytes and 1 <= len(payload) <= 4096)
    views = json.loads(payload, object_pairs_hook=_portion_fields)
    _require(type(views) is list and len(views) in (2, 3)
             and all(type(v) is list and 4 <= len(v) <= 12 for v in views[:2]))
    first, second = ([_mark(raw) for raw in view] for view in views[:2])
    _require(all(min(x.box[0], x.box[1], 1000 - x.box[2], 1000 - x.box[3]) >= 5 for x in first + second))
    proof = None
    if len(views) == 3:
        _require(type(views[2]) is list and len(views[2]) == 1 and len(request.item) >= 2)
        row = views[2][0]
        _require(type(row) is dict and row.get("kind") == "itemCheck")
        proof = _mark(dict(row, kind="itemPack"))
        _require(proof.score >= 50)
    other = list(second)
    for field in first:
        (match,) = [candidate for candidate in other if _same(field, candidate)]
        if max(match.score, field.score) < 50:
            # 独立短词只证明这一行的物品名，不能替低分时刻、条件、范围或票面角色担保。
            _require(field.kind == "itemPack" and proof and _same(field, proof) and _same(match, proof))
            proof = None
        other.remove(match)
    _require(not other and proof is None)
    plan = _layout(request, first)
    _require(plan == _layout(request, second))
    return _answer(request, *plan)


def pickup_readout(jpeg, question, caption=""):
    """仅向已安装的本机受限读头提交同一张图和原问物品名，不触发联网、操作或下一帧采集。"""
    if (type(jpeg) is not bytes or not 1 <= len(jpeg) <= 256 * 1024 or not jpeg.startswith(b"\xff\xd8")
            or not jpeg.endswith(b"\xff\xd9") or not pickup_key(question) or _additional_terms(caption)):
        return ""
    from .phone_labels import asset_dir
    request = _request(question)
    ticket = json.dumps(dict(image=base64.b64encode(jpeg).decode("ascii"), item=request.item)).encode()
    try:
        data = subprocess.run([asset_dir() / "read-labels", "--pickup"], input=ticket, timeout=1.1, check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout
        return _result(data, request)
    except (OSError, ValueError, RecursionError, OverflowError, subprocess.SubprocessError):
        return ""
