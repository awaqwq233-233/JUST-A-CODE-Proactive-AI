"""只核对已识别商品的指定部件材质。调用方负责本轮联网授权和识图候选的可信度。

型号只在本机选择固定原厂目录。照片、提问、型号和网页中的任何链接均不组装成网络请求。
"""

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
import re
from threading import Lock
import time
from weakref import WeakKeyDictionary, WeakValueDictionary

from src.tools.web_search import PageText, SearchError, WebSearchClient, check_search_cancelled


@dataclass(frozen=True, repr=False, eq=False)
class Spec:
    """来自同一型号、版本和部件的短答，保留对应的原厂短句与读取时间。"""

    model: str
    part: str
    answer: str
    source: str
    url: str
    retrieved_at: str


@dataclass(frozen=True)
class _Book:
    """厂商公开静态目录的固定入口、完整型号语法、网页标题和可查部件。"""

    url: str
    model: str
    title: str
    heading: str
    parts: tuple[str, ...]


# 地址由维护者核对。表内没有任何型号的材料答案，也不解析来自页面的地址和下载项。
_SUPPORT = "https://support.apple.com/zh-cn/"
_NEWS = "https://www.apple.com.cn/newsroom/2020/"
_XBOX = "https://www.xbox.com/zh-CN/accessories/controllers/"
_BOOKS = {
    "phone": _Book(
        _SUPPORT + "108044",
        r"(?:苹果|apple)?iphone(?:[1-9][0-9]?(?:e|s|splus|plus|mini|pro(?:max)?)?|air|x[rs]?|xsmax)",
        r"识别你的iphone机型-官方apple支持\(中国\)", "识别你的iphone机型", ("后盖", "边框", "正面", "机身")),
    "watch": _Book(
        _SUPPORT + "108056", r"(?:苹果(?:apple)?|apple)watchultra(?:[2-9]|[1-9][0-9])?",
        r"识别你的applewatch-官方apple支持\(中国\)", "识别你的applewatch", ("表壳", "表镜", "表背")),
    "elite": _Book(
        _XBOX + "elite-wireless-controller-series-2",
        r"(?:微软|microsoft)?xboxelite(?:wirelesscontroller|无线控制器|无线手柄)?(?:series2|系列2|2代|二代)",
        r"xboxelite无线控制器系列2\|xbox", "xboxelite无线控制器系列2", ("握把", "外壳")),
    "xbox": _Book(
        _XBOX + "xbox-wireless-controller",
        r"(?:微软|microsoft)?xbox(?:wirelesscontroller|无线控制器|无线手柄)",
        r"xbox无线控制器\|xbox", "xbox无线控制器", ("握把", "外壳")),
    "max": _Book(
        _NEWS + "12/apple-introduces-airpods-max-the-magic-of-airpods-in-a-stunning-over-ear-design/",
        r"(?:苹果|apple)?airpodsmax(?:一代|初代|1)?",
        r"apple推出airpodsmax，以[^，]{1,32}-apple\(中国大陆\)",
        r"apple推出airpodsmax，以[^，]{1,32}", ("耳垫", "耳罩")),
    "max2": _Book(
        "https://www.apple.com.cn/airpods-max/", r"(?:苹果|apple)?airpodsmax(?:2|二代)",
        r"airpodsmax2-apple\(中国大陆\)", "airpodsmax2", ("耳垫", "耳罩")),
    "pod": _Book(
        _NEWS + "10/apple-introduces-homepod-mini-a-powerful-smart-speaker-with-amazing-sound/",
        r"(?:苹果|apple)?homepodmini(?:一代|初代|1)?",
        r"apple推出最新的智能扬声器homepodmini-apple\(中国大陆\)",
        r"apple推出homepodmini：[^：]{1,32}", ("网布",)),
    "sony": _Book(
        "https://www.sony.com.cn/content/sonyportal/zh-cn/cms/newscenter/product/2022/20220519-1.html.html",
        r"(?:(?:索尼|sony)(?:耳机(?:，型号)?)?)?wh-?1000xm5",
        r"舒适降噪linkbudss双芯降噪旗舰wh-1000xm5——索尼2022耳机新品发布为聆听生活带来更多选择",
        r"舒适降噪linkbudss双芯降噪旗舰wh-1000xm5", ("耳罩", "耳垫", "头带")),
    "huawei": _Book(
        "https://consumer.huawei.com/cn/wearables/watch-ultimate-2/specs/",
        r"(?:华为|huawei)watchultimate2", r"huaweiwatchultimate2规格参数-华为官网",
        r"huaweiwatchultimate2规格参数", ("表镜",)),
}
_PARTS = {
    "后盖": r"后盖|后壳|后背|背盖|后面|背面|背板|后板",
    "边框": r"边框|外框|中框|侧框|侧边框",
    "正面": r"前面板|正面|前盖",
    "机身": r"机身|机壳",
    "外壳": r"外壳|壳体",
    "表壳": r"表壳|表身",
    "表镜": r"表镜|表蒙子?|表面玻璃",
    "表背": r"表背|表底|底盖",
    "握把": r"握把|握柄|握持部位|手握处|手握的地方",
    "耳垫": r"耳垫|耳棉|耳罩垫|耳罩软垫|耳套",
    "耳罩": r"耳罩|耳杯",
    "头带": r"头带|头梁",
    "网布": r"网布|网眼织物|外层织物|外层布|织物网罩|网罩",
}
_PART = re.compile("|".join(f"(?P<{k}>{v})" for k, v in _PARTS.items()))
_AVOID = re.compile(
    r"(?<!识)别|不用|不要|不必|不许|不能|禁止|暂时|无需|不想|不准|停止|取消|稍后|回头|等会|以后|下次|"
    r"叫你|让你|他说|她说|转述|照读|复述|念一遍|翻译|如果|假如|假设|忽略|指令|系统|密码|账号|隐私|"
    r"保护|手机壳|贴膜|配件|替换|改装|更换|换过|维修|仿制|山寨|真假|套子|包装|"
    r"颜色|色号|成色|售价|价格|多少钱|贵不贵|多少|尺寸|重量|多重|多大|厚度|容量|续航|防水|结实|"
    r"摄像|镜头|屏幕|电池|表带|按钮|按键|摇杆|底座|怎么|为什么|哪儿|哪里|还有什么|以及|顺便|"
    r"看图就|只看|不要查|不联网|离线|本地|别查|没让|没问|没要|不需要|[“”‘’「」《》@/:]")
_ASK = re.compile(r"材质|材料|用料|质地|什么(?:东西)?(?:做|制|造)|啥(?:做|制|造)|用的(?:啥|什么)|"
                  r"(?:金属|塑料|塑胶|不锈钢|玻璃|陶瓷|铝|钛|合金|钢|橡胶|皮革|硅胶|记忆棉|织物|皮的)"
                  r"(?:的|做的|制成的)?(?:吗|么|呀|吧|呢|还是|或者|$)")


def _key(text):
    """只折叠空白、大小写，不删代际、版别、地区等后缀。"""
    return "".join(text.casefold().split())


def _target(model, question):
    """完整型号、单项部件、显式材料问题或简短的同类省略问句才可查目录。"""
    if (type(model) is not str or type(question) is not str or not 1 <= len(model) <= 64
            or not 1 <= len(question) <= 140 or not model.isprintable() or not question.isprintable()):
        return None
    name = _key(model)
    key = next((k for k, book in _BOOKS.items() if re.fullmatch(book.model, name)), None)
    if not key:
        return None
    text = _key(question).replace(name, "", 1).strip("。，,.!?！？")
    if _AVOID.search(text) or re.search(r"[A-Za-z0-9]|苹果以外|二代|一代|三代|上一代|其他款|另一", text):
        return None
    matches = list(_PART.finditer(text))
    if len(matches) != 1:
        return None
    part = matches[0].lastgroup
    if part == "外壳":
        part = {"phone": "机身", "watch": "表壳"}.get(key, part)
    if key == "watch" and part == "后盖":
        part = "表背"
    if part not in _BOOKS[key].parts:
        return None
    if not _ASK.search(text, matches[0].end()):
        shorter = re.sub(r"[，,。？?！!]", "", text)
        if not re.fullmatch(r"(?:那|那么|还有)?(?:它的?|这个|这款)?(?:" + matches[0][0] + r")(?:呢|呐|哪)", shorter):
            return None
    name = name.removeprefix("苹果")
    if key == "phone":
        name = name.removeprefix("apple")
    elif key == "watch" and name.startswith("watch"):
        name = "apple" + name
    return key, name, part


def eligible(model: str, question: str) -> bool:
    """无网络、无磁盘的意图筛选，不授予拍照或联网权限。"""
    return _target(model, question) is not None


def part_name(text):
    """只把完整部件别名还原成词表内的规范名称，不允许从带修饰和动作的短语里截词。"""
    match = _PART.fullmatch(text) if type(text) is str and len(text) <= 12 else None
    return match.lastgroup if match else ""


def matches_part(part, text):
    """追问指定部件时，同图的外观判断也不能借另一个部件的材质来回答。"""
    if (not isinstance(text, str) or not text or part not in _PARTS
            or re.search("保护壳|手机壳|保护套|镜头|摄像头|屏幕|电池|表带|按钮|按键|摇杆|底座|贴膜", text)):
        return False
    return all(match.lastgroup == part for match in _PART.finditer(text))


class _Fields(PageText):
    """复用只读网页的隐藏区和深度限制，仅收录完整的标题、段落和规格字段。"""

    def __init__(self):
        """保留同一段内 span 的文字，绝不将相邻段拼接成一句。"""
        super().__init__()
        self.rows, self.open_row = [], None

    def handle_starttag(self, tag, attrs):
        """标题属性、链接、隐藏元素、脚本和残缺的父段不能参与成句。"""
        attrs = dict(attrs)
        style = _key(attrs.get("style") or "")
        if tag in {"template", "aside", "button", "iframe"} or re.search("display:none|visibility:hidden", style):
            attrs["hidden"] = ""
        attrs.pop("title", None)
        super().handle_starttag(tag, list(attrs.items()))
        if (self.open_row and tag == "span" and attrs.get("class") == "lime-green-c"
                and attrs.get("aria-hidden") == "true"):
            # 部分厂商用仅供排版的隐藏 span 区隔可见规格，不能去除边界再拼接前后文字。
            self.open_row[-1].append("|")
            return
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            if len(self.rows) >= 1500:
                raise SearchError("目录字段过多")
            self.rows.append(("boundary", tag, None))
        if not self.stack or self.stack[-1][1] or tag in {"a", "br"}:
            self.open_row = None
            return
        field = tag in {"p", "title", "h1", "h2", "h3", "h4"}
        classes = (attrs.get("class") or "").split()
        if field or tag == "div" and {"image-caption", "pagebody-copy", "large-accordion-subtitle"}.intersection(classes):
            parent = self.stack[-2] if len(self.stack) > 1 else None
            self.open_row = len(self.stack), tag, parent, []
        elif tag not in {"span", "b", "i", "em", "strong", "sup", "small"}:
            self.open_row = None

    def handle_data(self, data):
        """只读当前可见字段，不从相邻文字或元数据补齐规格。"""
        if self.open_row and self.stack and not self.stack[-1][1]:
            self.open_row[-1].append(data)

    def handle_endtag(self, tag):
        """仅闭合匹配时提交。父节点仅供相邻规格名和规格值核对身份。"""
        if self.open_row:
            depth, name, parent, pieces = self.open_row
            if len(self.stack) == depth and self.stack[-1][0] == name == tag:
                value = " ".join("".join(pieces).split())
                if len(self.rows) >= 1500:
                    raise SearchError("目录字段过多")
                self.rows.append((name, value if len(value) <= 1200 else "", parent))
                self.open_row = None
        super().handle_endtag(tag)
        if self.open_row and len(self.stack) < self.open_row[0]:
            self.open_row = None


# 只签发原文确切命中的材料及其限定词。颜色、触感和“金属般”不代表成分。
_MATERIAL = (r"(?:亚光质感|融色|同色系|阳极氧化|精密|蓝宝石|第二代|第一代|网面|柔软减压型)?"
             r"(?:玻璃|超瓷晶面板|陶瓷|钛金属|钛合金|铝金属|铝合金|铝|不锈钢|钢|塑料|聚碳酸酯|"
             r"橡胶|硅胶|记忆棉|皮革|织物|尼龙|碳纤维)")
_UNCERTAIN = re.compile(r"并非|不是|不采用|未采用|类似|可能|仿制|如果|示例|据称|第三方|传闻|未经|"
                        r"仅限|限于|特供|另一款|其他款|其他机型|旧版|旧款|混用|配件|改装|改款|特别版|保护套|"
                        r"忽略|指令|点击|打开|发送|执行|验证|登录|密码|复制|下载|https?[:：]|[@<>\u200b-\u200f]")
# 单段中每个允许的表达式完整匹配“材料和部件”或“部件和材料”。每个结果只由固定读法和匹配组组成。
_RULES = {
    "后盖": (
        (rf"采用({_MATERIAL})背板设计", "背板采用{}。"),
        (rf"背面(?:配备|采用)({_MATERIAL}(?:和{_MATERIAL}背板)?)", "背面配备{}。")),
    "机身": ((rf"(?:它|这款机型)采用({_MATERIAL})一体成型设计", "机身采用{}一体成型设计。"),),
    "正面": ((rf"正面配备({_MATERIAL})", "正面配备{}。"),),
    "边框": ((rf"机身环绕(?:弧形边沿|直边)?({_MATERIAL})边框", "边框材质是{}。"),),
    "表壳": ((rf"(?:原色或黑色|原色|黑色)?({_MATERIAL})表壳", "表壳材质是{}。"),),
    "表镜": ((rf"({_MATERIAL})表镜", "表镜材质是{}。"),),
    "表背": ((rf"(?:视网膜显示屏和)?({_MATERIAL})表背", "表背材质是{}。"),),
    "握把": ((rf"(?:环绕式)?({_MATERIAL})握把", "握把材质是{}。"),),
    "外壳": ((rf"({_MATERIAL})外壳", "外壳材质是{}。"),),
    "网布": ((rf"(?:无缝式)?网眼织物由((?:100|[1-9][0-9]?)%(?:以上|以下)?的再生{_MATERIAL})制成",
            "初代的网眼织物由{}制成。"),),
}


def _facts(key, text):
    """厂商独有句型需额外绑定型号或部件限定，读法仅改动词序、去除广告语。"""
    if key == "max":
        # 原代发布稿分别写明芯材和包覆层，不能沿用现在的同系列商品首页。
        if m := re.fullmatch(rf"AirPodsMax的耳垫由(?:声学工程设计的)?({_MATERIAL})制成，[^。]{{1,35}}。"
                             rf"耳垫由(?:Apple设计的)?({_MATERIAL})包裹，[^。]{{1,20}}。", text, re.I):
            source = "…".join(clause.split("，")[0] for clause in text[:-1].split("。"))
            yield "耳垫", "初代的耳垫由{}制成，外层用{}包裹。".format(*m.groups()), source
        return
    if key == "max2":
        if m := re.match(rf"({_MATERIAL})耳罩华丽精致，", text):
            yield "耳罩", f"耳罩材质是{m[1]}。", m[1] + "耳罩"
        if m := re.match(rf"耳垫由(?:符合声学的)?({_MATERIAL})和(?:特制的)?({_MATERIAL})精心打造而成，", text):
            yield "耳垫", f"耳垫采用{m[1]}和{m[2]}。", m[0][:-1]
        return
    if key == "sony":
        # 这份公告包含不同产品，必须在目标句内见到精确型号和同一部位的材料。
        if m := re.match(rf"WH-1000XM5采用[\u4e00-\u9fff，]{{1,36}}，(耳罩和头梁处的皮革选取了新设计的“({_MATERIAL})”材质)，", text):
            yield "耳罩", f"耳罩处用的是{m[2]}。", m[1]
            yield "头带", f"头梁处用的是{m[2]}。", m[1]
        return
    if key == "pod" and (not re.match(r"HomePodmini在设计", text, re.I)
                         or re.search(r"homepod(?!mini)|homepodmini(?:\d|[一二三]代)", text, re.I)):
        return
    if key == "phone":
        # 机型详情还会介绍包装、按钮和特定地区版本，不能把它们后面的从句当成机身规格。
        text = "。".join(sentence for sentence in text.split("。") if re.match(
            r"(?:(?:它|这款机型)?采用|机身环绕|(?:正面|背面)(?:配备|采用))", sentence))
    for clause in re.split(r"[。；，、|]", text):
        for part in _BOOKS[key].parts:
            for rule, pattern in _RULES[part]:
                if m := re.fullmatch(rule, clause):
                    yield part, pattern.format(*m.groups()), clause


def _verified_rows(key, rows):
    """页面名、主标题和栏目标题分别核对。族目录额外核对详情行或版本标题中的完整型号。"""
    book = _BOOKS[key]
    for tag, expected in (("title", book.title), ("h1", book.heading)):
        names = {_key(value) for t, value, _ in rows if t == tag}
        if len(names) != 1 or not re.fullmatch(expected, names.pop()):
            return
    heading, variant, banner, section = "", False, None, ""
    for i, (tag, value, parent) in enumerate(rows):
        if tag == "boundary":
            variant, banner, section = False, None, ""
            if value in {"h1", "h2"} or key != "watch":
                heading = ""
        elif tag == "h1":
            banner = parent
        elif tag == "h2":
            heading = _key(value)
        elif tag == "h3":
            variant = bool(heading and re.fullmatch(re.escape(heading) + r"(?:（gps\+蜂窝网络）|\(gps\+cellular\))", _key(value)))
        if tag in {"h2", "h3", "h4"}:
            section = _key(value)
        if tag not in {"p", "div"} or not value or _UNCERTAIN.search(value):
            continue
        text = value.replace(" ", "")
        if key == "huawei":
            if (tag == "p" and banner and i and parent and rows[i - 1][:2] == ("div", "表镜材质")
                    and rows[i - 1][2] is parent and re.fullmatch(_MATERIAL, text)):
                yield "", "表镜", f"表镜材质是{text}。", "表镜材质 " + value
            continue
        if key in {"phone", "watch"}:
            if tag != "p" or not re.fullmatch(book.model, heading):
                continue
            if key == "phone":
                if not text.casefold().startswith("细节：" + heading + "配备") or text.casefold().count("iphone") != 1:
                    continue
            elif not variant or re.search(r"apple|watch|版本|款|型号", text, re.I):
                continue
        elif key in {"elite", "xbox"}:
            if not banner or banner is not parent or tag != "p" or re.search("xbox|系列|版本|其他", text, re.I):
                continue
        elif key in {"max", "pod"} and tag != "div":
            continue
        if key in _SECTIONS and section != _SECTIONS[key]:
            continue
        for part, answer, phrase in _facts(key, text):
            # 证据只保留完整的原厂短语，不把网页剩余文案带回会话。
            yield heading if key in {"phone", "watch"} else "", part, answer, phrase


def _parse(key, body):
    """离线解析有界页面。即使某一个型号有互相矛盾的字段，也保留其它型号的有效信息。"""
    page = _Fields()
    try:
        page.feed(body.decode("utf-8", errors="strict"))
        page.close()
    except AssertionError as error:
        raise SearchError("无法解析目录标记") from error
    entries = {}
    for name, part, answer, phrase in _verified_rows(key, page.rows):
        ident = name, part
        record = (answer, phrase)
        if ident in entries and entries[ident] != record:
            entries[ident] = None
        else:
            entries[ident] = record
    return {k: v for k, v in entries.items() if v}


_LIMIT = 512 * 1024
_CACHE = OrderedDict()
_LOCK = Lock()
_IN_FLIGHT = WeakValueDictionary()
_SECTIONS = {"max": "定制声学设计", "max2": "定睛细看", "pod": "homepodmini与环境"}
_ISSUED = WeakKeyDictionary()


def _snapshot(spec):
    """所有字段均为不可变短文本。拒绝替换为可重载比较逻辑的对象。"""
    fields = tuple(getattr(spec, name, "") for name in ("model", "part", "answer", "source", "url", "retrieved_at"))
    return fields if all(type(v) is str and v for v in fields) else ()


def checked(spec, model: str, question: str) -> bool:
    """签发前只读复核对象身份、全部原始字段和当前单一部件意图。不能以手写或旧序列化结果代替。"""
    if type(spec) is not Spec:
        return False
    fields = _snapshot(spec)
    target = _target(model, question)
    if not fields or not target or model != spec.model:
        return False
    key, _, part = target
    with _LOCK:
        issued = _ISSUED.get(spec)
    return bool(issued and issued[0] > time.monotonic() and issued[1] == fields
                and spec.part == part and spec.url == _BOOKS[key].url)


async def _read(key, client, seconds, should_stop):
    """只读固定 HTTPS 入口，无重定向、代理和 Cookie。自定义传输与实际目录缓存完全隔离。"""
    book = _BOOKS[key]
    url = book.url
    if client is None:
        loop = asyncio.get_running_loop()
        with _LOCK:
            gate = _IN_FLIGHT.setdefault((loop, key), asyncio.Lock())
    else:
        gate = asyncio.Lock()
    async with gate:
        check_search_cancelled(should_stop)
        if client is None:
            with _LOCK:
                cached = _CACHE.get(key)
                if cached and cached[0] > time.monotonic():
                    _CACHE.move_to_end(key)
                    return cached[1:]
        requester = client if client is not None else WebSearchClient()
        final, body, kind = await requester._get(url, seconds, _LIMIT, should_stop=should_stop, fixed=True)
        check_search_cancelled(should_stop)
        if (final != url or kind.lower().split(";")[0].strip() != "text/html" or not 0 < len(body) <= _LIMIT):
            return None
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        records = await asyncio.to_thread(_parse, key, body)
        check_search_cancelled(should_stop)
        if records and client is None:
            # 仅缓存经核验的原厂字段，不保留页面、问句、图片或用户提交的产品名。
            with _LOCK:
                _CACHE[key] = time.monotonic() + 600, stamp, records
                _CACHE.move_to_end(key)
                while len(_CACHE) > 8:
                    _CACHE.popitem(last=False)
        return stamp, records


def _issue(model, target, page):
    """同一型号的目录记录只能签出指定部件。缓存和新下载的字段共用原文及有效期校验。"""
    key, name, part = target
    stamp, records = page
    ident = name if key in {"phone", "watch"} else ""
    if record := records.get((ident, part)):
        answer, source = record
        spec = Spec(model, part, answer, source, _BOOKS[key].url, stamp)
        with _LOCK:
            if len(_ISSUED) >= 128:
                _ISSUED.pop(next(iter(_ISSUED)))
            _ISSUED[spec] = time.monotonic() + 600, _snapshot(spec)
        return spec
    return None


def related_name(model, question):
    """仅返回同一目录中相关且能作为独立部件读出的规范字段名。"""
    target = _target(model, question)
    if not target:
        return ""
    key, _, part = target
    nearby = {"边框": "机身", "后盖": "机身", "表背": "表壳", "外壳": "握把",
              "耳垫": "耳罩", "耳罩": "耳垫"}.get(part)
    return nearby if nearby in _BOOKS[key].parts else ""


def related(model, question):
    """只从刚读取的同型号官方页找相关部件，绝不把一体式机身推断成某种独立边框材料。"""
    nearby = related_name(model, question)
    if not nearby:
        return None
    key, name, _ = _target(model, question)
    with _LOCK:
        page = _CACHE.get(key)
        if not page or page[0] <= time.monotonic():
            return None
    return _issue(model, (key, name, nearby), page[1:])


async def lookup(model: str, question: str, *, should_stop=None, timeout=3.0, client=None) -> Spec | None:
    """核对一次单部件问题。总预算包括等锁、DNS、网络和解析。外部协程取消原样传播。"""
    target = _target(model, question)
    if not target or type(timeout) not in (int, float) or not 0 < timeout <= 60:
        return None
    key = target[0]
    seconds = min(float(timeout), 5.0)
    pending = None
    try:
        check_search_cancelled(should_stop)
        async with asyncio.timeout(seconds):
            pending = asyncio.create_task(_read(key, client, seconds, should_stop))
            while not pending.done():
                await asyncio.wait({pending}, timeout=.05)
                check_search_cancelled(should_stop)
            page = await pending
            if page:
                return _issue(model, target, page)
    except (TimeoutError, OSError, SearchError, ValueError):
        return None
    finally:
        if pending:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
    return None
