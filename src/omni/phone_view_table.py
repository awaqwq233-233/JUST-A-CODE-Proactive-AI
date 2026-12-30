"""手机开口帧的双列表格复核。只供本机已授权的制件使用，不提供检索词或可执行内容。"""

from collections import Counter
from datetime import date
import json
import re
import subprocess
import time
import unicodedata

from .dialogue import incomplete_transcript, visual_key
from .phone_labels import asset_dir
from .phone_products import blocked_view
from .phone_receipt import everyday_object, observation, public_observation


_PLACE = (r"(?:(?:这张|这个)?(?:图|图片|照片|画面)(?:里边|里面|里|中|上面|上)?|"
          r"(?:镜头|相机)(?:前面|里|中|前|下|对着|拍到|看到)|(?:我)?(?:眼前|面前|手上|手里))的?")
_PAIR = (r"(?:(?:每一?|各)(?:道|种|个|项|件|款)?)?(?:菜名|菜品|菜|商品名称|商品|饮品|物品|品名|名称)"
         r"(?:的|和|与|及)?(?:价格|单价|数量|价钱|售价)|日期(?:和|与|及)?(?:场次|时间|开场时间)")
_SUBJECT = (
    r"(?:菜单|菜谱|餐单|饮品单|价目表|价格表|商品清单|购物清单|物品清单|商品列表|清单|表格|"
    rf"排期表|场次表|场次安排|时间表|排片表|{_PAIR})"
)
_REQUEST = re.compile(
    r"(?:贾维斯|助手|jac)?(?:请问|麻烦|请|你|帮我|替我|给我|可不可以|能不能|能否|可以|能){0,5}"
    r"(?:把|将|按|按照|根据|看看|看一下|识别一下|读一下|识别|读出)?"
    rf"(?:{_PLACE}(?:这[个张份]?)?|这[个张份]){_SUBJECT}"
    rf"(?:上面|上|里面|里|中)?(?:的?(?:内容|信息|数据|文字|{_PAIR}))?"
    r"(?:然后|并|再)?(?:帮我|给我|替我)?(?:(?:整理|汇总|转|转换|写|做|制)(?:为|成)|生成|制作|做)"
    r"(?:一?[个张份])?(?:excel表格?|word文档|电子表格|表格|文档|excel|word|xlsx|docx|csv|"
    r"(?:价格|价目|报价|单价|物品|商品|物料|库存|盘点|清点|场次|排期|时刻)?表)"
    r"(?:文件)?(?:吧|好吗|可以吗|吗)?(?:谢谢你?)?"
)
_PRICE = r"(?:单价|价格|售价)(?:\(元\))?"
_HEADER = re.compile(rf"(品名|名称|商品名称|商品|物品|菜名|菜品|饮品|项目)({_PRICE}|数量)")
_SESSION = re.compile(r"(日期)(场次|时间|开场时间|开始时间)")
_TITLES = {
    "菜单": ("品名", "价格"), "价目表": ("品名", "价格"), "价格表": ("品名", "价格"),
    "饮品单": ("饮品", "价格"), "商品清单": ("商品", "数量"), "物品清单": ("物品", "数量"),
    "场次表": ("日期", "场次"), "排片表": ("日期", "场次"), "时间表": ("日期", "时间"),
}
# 只有固定商品词能成为单元格，任意汉字串（人名、指令、密钥等）均不透传。
_GOODS = re.compile(
    r"(?:大杯|中杯|小杯|冰|热|原味|鲜榨|手工|招牌)?(?:"
    r"(?:红|绿|乌龙|茉莉|柠檬|奶|水果|鲜奶|珍珠奶|抹|花|普洱)茶|"
    r"(?:美式|意式|浓缩|黑|拿铁|摩卡|冰)?咖啡|美式|拿铁|摩卡|卡布奇诺|可乐|雪碧|"
    r"酸奶|牛奶|豆浆|矿泉水|纯净水|气泡水|苏打水|苹果|(?:橙|西瓜|芒果|苹果|葡萄|果)汁|"
    r"米饭|白饭|馒头|花卷|包子|饺子|水饺|馄饨|豆腐|粥|小米粥|烧饼|蛋挞|三明治|汉堡|沙拉|"
    r"红烧肉|宫保鸡丁|鱼香肉丝|(?:番茄|西红柿)炒(?:鸡)?蛋|(?:酸辣)?土豆丝|"
    r"(?:红烧|清蒸|糖醋|香煎|清炒)?(?:排骨|豆腐|鸡翅|牛肉|青菜|西兰花|鱼)|"
    r"(?:鸡蛋|牛肉|海鲜|蛋|虾仁|扬州)?(?:炒饭|炒面|面|面条)|(?:紫菜|番茄|西红柿)?蛋花汤|"
    r"纸巾|抽纸|卷纸|洗衣液|牙膏|牙刷|肥皂|洗手液|铅笔|中性笔|圆珠笔|橡皮|笔记本|胶带|便签|文件夹)"
)
_AMOUNT = re.compile(r"([\u4e00-\u9fff]{2,10})(¥?)([0-9]{1,4}(?:\.[0-9]{1,2})?)([元件个杯袋包盒条本份瓶支把张块套箱斤双罐卷]?)")
_WHEN = re.compile(r"(((?:19|20)[0-9]{2}年)?([0-9]{1,2})月([0-9]{1,2})日)((?:[01]?[0-9]|2[0-3]):[0-5][0-9])")


def table_request(text) -> bool:
    """整句限定当前实景、表格对象和制作目的。它不授予读图、制件、工具或外发权限。"""
    from .phone_view_work import inventory_request
    return bool(isinstance(text, str) and 1 <= len(text) <= 128 and not incomplete_transcript(text)
                and _REQUEST.fullmatch(visual_key(text)) and not inventory_request(text))


def _require(condition):
    """证据缺项、矛盾或超限时丢弃整张表，不留可被误用的部分行。"""
    if not condition:
        raise ValueError


def _runs(active, gap=0):
    """按连续空白找半开区间，不假定等高、等宽或固定列位置。"""
    import numpy as np
    indices = np.flatnonzero(active)
    if not indices.size:
        return []
    return [(int(group[0]), int(group[-1]) + 1)
            for group in np.split(indices, np.flatnonzero(np.diff(indices) > gap + 1) + 1)]


def _layout(jpeg):
    """白底或暗底的短双列表。拒绝切边、缺格、错列、多栏和穿过文字的表格线。"""
    import cv2
    import numpy as np
    gray = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE | cv2.IMREAD_IGNORE_ORIENTATION)
    _require(gray is not None and gray.shape == (480, 640))
    bg = int(np.median(gray))
    delta = np.abs(gray.astype(np.int16) - bg)
    _require(np.mean(delta > 25) < .22)
    ink = (delta >= 80).astype(np.uint8)
    _require(not (ink[:6].any() or ink[-6:].any() or ink[:, :6].any() or ink[:, -6:].any()))
    # 弱笔画可能是价格里的点、负号或另一行。仅容忍已知轮廓边缘的抗锯齿和零星压缩噪声。
    outline = cv2.dilate(ink, np.ones((3, 3), np.uint8))
    _require(np.count_nonzero((delta >= 35) & (outline == 0)) < 4)
    # 只移除足够长且窄的连续直线，短横、负号、小数点不能以去噪名义删除。
    rules, original = [], ink.copy()
    for axis, shape in ((1, (1, 283)), (0, (133, 1))):
        line = cv2.morphologyEx(original, cv2.MORPH_OPEN, np.ones(shape, np.uint8))
        bars = _runs(line.any(axis))
        _require(all(b - a <= 4 for a, b in bars))
        rules.append(bars)
        ink[line != 0] = 0
    bands = _runs(ink.any(1), 4)
    _require(3 <= len(bands) <= 5)
    height = max(b - a for a, b in bands)
    _require(17 <= height <= 56 and min(b - a for a, b in bands) >= .62 * height)
    _require(all(c - b >= .32 * height for (_, b), (c, _) in zip(bands, bands[1:])))
    rows = []
    for first, last in bands:
        columns = _runs(ink[first:last].any(0), round(.86 * (last - first)))
        _require(len(columns) == 2 or (not rows and len(columns) == 1))
        cells, centers = [], []
        for left, right in columns:
            ys = np.flatnonzero(ink[first:last, left:right].any(1))
            _require(ys[0] + last - first - 1 - ys[-1] <= .32 * (last - first))
            centers.append((ys[0] + ys[-1]) / 2)
            cells.append((left, right, first, last))
        _require(max(centers) - min(centers) <= .15 * (last - first))
        rows.append(cells)
    paired = [row for row in rows if len(row) == 2]
    _require(min(row[1][0] for row in paired) - max(row[0][1] for row in paired) >= .8 * height)
    for column in zip(*paired):
        # 允许按左端、右端或中心对齐，禁止把错开的一列硬塞到另一行。
        anchors = [(a, b, (a + b) / 2) for a, b, _, _ in column]
        _require(min(max(v) - min(v) for v in zip(*anchors)) <= .5 * height)
    for bars, bounds in zip(rules, (bands, [cell[:2] for row in rows for cell in row])):
        _require(all(b + 2 <= start or end + 2 <= a for a, b in bars for start, end in bounds))
    return bg, [[(gray[top:bottom, left:right], ink[top:bottom, left:right])
                 for left, right, top, bottom in row] for row in rows]


def _compact(bg, rows):
    """原像素等比例排列到同一中心视区，每条物理行一次成行，绝不按 OCR 的跨列次序配对。"""
    import cv2
    import numpy as np
    canvas = np.full((480, 640), bg, dtype=np.uint8)
    # 两视区都保留上下余量，并限制大字高，避免首末行被默认中心视区截掉。
    step = min(58, 174 // (len(rows) - 1))
    for i, cells in enumerate(rows):
        h = cells[0][0].shape[0]
        gap = min(5, round(h * .17))
        strip = np.full((h, sum(cell.shape[1] for cell, _ in cells) + gap * (len(cells) - 1)), bg, np.uint8)
        x = 0
        for cell, _ in cells:
            strip[:, x:x+cell.shape[1]] = cell
            x += cell.shape[1] + gap
        scale = min(1., 32 / h, .70 * step / h, 324 / strip.shape[1])
        _require(scale * h >= 17)
        if scale < 1:
            strip = cv2.resize(strip, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        h, w = strip.shape
        x = (640 - w) // 2
        y = round(240 + (i - (len(rows) - 1) / 2) * step) - h // 2
        canvas[y:y+h, x:x+w] = strip
    ok, result = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, 97])
    _require(ok and result.nbytes <= 256 * 1024)
    return result.tobytes()


def _token(line):
    """保留所有数值边界和符号，拒绝把分开的数字、上标或控制字符粘成新读数。"""
    _require(isinstance(line, str) and re.fullmatch(r"[ \u3000\u4e00-\u9fff0-9０-９¥￥()（）.:：．]{1,40}", line))
    value = unicodedata.normalize("NFKC", line)
    _require(not re.search(r"[0-9] +[0-9]", value))
    return value.replace(" ", "")


def _inspect(jpeg, remaining):
    """仅调用已安装的本机默认命令。整幅有敏感项、任意视区畸形时都不使用其中任何一行。"""
    result = subprocess.run([asset_dir() / "read-labels"], input=jpeg, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=remaining, check=True)
    _require(len(result.stdout) <= 8192)
    data = json.loads(result.stdout)
    _require(isinstance(data, dict) and set(data) == {"blocked", "views"} and data["blocked"] is False)
    views = data["views"]
    _require(isinstance(views, list) and len(views) in (2, 4))
    _require(all(isinstance(lines, list) and len(lines) <= 12 for lines in views))
    views = [tuple(_token(line) for line in lines) for lines in views]
    _require(not blocked_view(views))
    return views


def _digits(mask, value):
    """数字、冒号与小数点还要跟真实字形数、标点位置相符，不能把点号漏读成十倍百倍价格。"""
    height = mask.shape[0]
    parts = _runs(mask.any(0))
    _require(len(parts) == len(value))
    for char, (left, right) in zip(value, parts):
        spans = _runs(mask[:, left:right].any(1))
        top, bottom = spans[0][0], spans[-1][1]
        if char == ".":
            _require(len(spans) == 1 and top >= .60 * height and bottom - top <= .28 * height)
        elif char == ":":
            _require(len(spans) == 2 and top < .5 * height < bottom and right - left <= .3 * height)
        elif char.isdigit():
            _require(len(spans) == 1 and bottom - top >= .62 * height and right - left <= .84 * height)
        else:
            _require(bottom - top >= .5 * height)


def _fields(line, headers, cells=None):
    """只接受标价、数量或有效日历时刻。保留原始数字精度，不补年份、单位和缺失值。"""
    if cells is not None:
        left, right = (mask for _, mask in cells)
    if headers[0] == "日期":
        when = _WHEN.fullmatch(line)
        _require(when)
        day, year, month, number, clock = when.groups()
        date(int(year[:-1]) if year else 2000, int(month), int(number))
        if cells is not None:
            _digits(left, day)
            _digits(right, clock)
        return day, clock
    amount = _AMOUNT.fullmatch(line)
    _require(amount)
    name, symbol, number, unit = amount.groups()
    _require(everyday_object(name) or _GOODS.fullmatch(name))
    if cells is not None:
        _require(.72 * len(name) <= left.shape[1] / left.shape[0] <= 1.44 * len(name))
    _require(not re.match("0[0-9]", number))
    if headers[1] == "数量":
        _require(not symbol and unit != "元" and "." not in number)
    else:
        _require((symbol, unit) in {("¥", ""), ("", "元")} or (not symbol and not unit and "(元)" in headers[1]))
    value = symbol + number + unit
    if cells is not None:
        _digits(right, value)
    return name, value


def _consistent(headers, fields, explicit):
    """同一个日期可有不同场次，商品各占一行；价格单位必须统一。"""
    if headers[0] == "日期":
        _require(len(set(fields)) == len(fields))
    else:
        _require(len({key for key, _ in fields}) == len(fields))
        if headers[1] == "数量":
            _require(explicit or all(not value.isdigit() for _, value in fields))
        else:
            _require(len({re.sub(r"[0-9.]", "", value) for _, value in fields}) == 1)


def rows_from_view(task, text):
    """仅还原本机已复核表的原行列。此处做内容校验，任务调度方另验来源和文件授权。"""
    if (type(text) is not str or not 1 <= len(text) <= 100 or not text.endswith("。") or not table_request(task)
            or observation(text) != text or public_observation(text)):
        return []
    rows = [line.split("、") for line in text[:-1].split("。")]
    if not 3 <= len(rows) <= 5 or any(len(row) != 2 for row in rows):
        return []
    headers = tuple(rows[0])
    match = _HEADER.fullmatch("".join(headers)) or _SESSION.fullmatch("".join(headers))
    if not match or match.groups() != headers:
        return []
    key = visual_key(task)
    asks_price = re.search(r"菜单|菜谱|餐单|饮品单|价格|单价|价钱|售价|价目|报价", key)
    asks_amount = re.search(r"数量|库存|盘点|清点", key)
    asks_time = re.search(r"日期|场次|时间|排片|排期|时刻", key)
    if ((asks_time and headers[0] != "日期") or (asks_amount and headers[1] != "数量")
            or (asks_price and not re.fullmatch(_PRICE, headers[1]))):
        return []
    try:
        fields = [_fields("".join(row), headers) for row in rows[1:]]
        _consistent(headers, fields, True)
    except ValueError:
        return []
    return rows if fields == list(map(tuple, rows[1:])) else []


def _table(rows, original, compact):
    """每行须双视区逐字相同，原图已认出的任何单元格也不得与紧凑图冲突。"""
    lines = compact[0]
    _require(len(lines) == len(rows) and all(view == lines for view in compact))
    title = _TITLES.get(lines[0]) if len(rows[0]) == 1 else None
    first = int(bool(title))
    match = _HEADER.fullmatch(lines[first]) or _SESSION.fullmatch(lines[first])
    _require(match or title)
    if match:
        _require(len(rows[first]) == 2)
        headers = match.groups()
        if title:
            _require((title[0] == "日期") == (headers[0] == "日期"))
            _require((title[1] == "数量") == (headers[1] == "数量"))
        first += 1
    else:
        headers = title
    _require(first >= 1 and len(lines) - first >= 2)
    fields = [_fields(line, headers, cells) for line, cells in zip(lines[first:], rows[first:])]
    _consistent(headers, fields, match)
    allowed = Counter(lines)
    if match:
        allowed.update(headers)
    for pair in fields:
        allowed.update(pair)
    _require(all(not (Counter(view) - allowed) for view in original))
    text = "".join(f"{key}、{value}。" for key, value in [headers, *fields])
    _require(observation(text) == text and not public_observation(text))
    return text


def read_view_table(jpeg: bytes, *, cancelled=None) -> str:
    """后台限时读取同一张开口帧。未确认结构、超时、取消或命令不可用均返回空值走既有路径。"""
    try:
        import cv2
    except ImportError:
        return ""
    deadline = time.monotonic() + 2.

    def remaining():
        """每个阶段前后都检查本轮是否仍有效，两次识别共用总时限。"""
        _require(cancelled is None or callable(cancelled) and cancelled() is False)
        left = deadline - time.monotonic()
        _require(left > 0)
        return left

    try:
        remaining()
        _require(isinstance(jpeg, bytes) and 0 < len(jpeg) <= 256 * 1024
                 and jpeg.startswith(b"\xff\xd8") and jpeg.endswith(b"\xff\xd9"))
        # 手机使用 640×480 基线 JPEG。解码前拒绝其他尺寸、多图和渐进图。
        _require(jpeg.count(b"\xff\xd8") == jpeg.count(b"\xff\xc0") == 1 and b"\xff\xc2" not in jpeg
                 and re.search(rb"\xff\xc0\x00[\x0b\x11]\x08\x01\xe0\x02\x80", jpeg))
        bg, rows = _layout(jpeg)
        original = _inspect(jpeg, remaining())
        remaining()
        packed = _compact(bg, rows)
        compact = _inspect(packed, remaining())
        text = _table(rows, original, compact)
        remaining()
        return text
    except (ImportError, OSError, ValueError, RuntimeError, cv2.error, subprocess.SubprocessError):
        return ""
