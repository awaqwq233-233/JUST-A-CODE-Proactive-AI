"""已知相机系列的国内规格链接与原文定位。纯解析，不接收会话、图片或网络客户端。"""

from __future__ import annotations

from dataclasses import dataclass
import re


# 型号与目录一一对应。没有覆盖的版本与后缀交回普通检索，不截取为旧款。
_ILCE = r"(?:[1-9][0-9]{2,3}|[1-9](?:r|s|c|cr)?(?:m[1-9])?)"
_EOS = r"r[1-9][0-9]{0,2}"
_SONY = "https://www.sonystyle.com.cn/products/ilc/"
_CANON = "https://www.canon.com.cn/product/"
_SONY_PAGE = re.compile(re.escape(_SONY) + rf"(ilce_({_ILCE}))/\1\.html")
_CANON_PAGE = re.compile(re.escape(_CANON) + rf"({_EOS})/")
_NAME = re.compile(
    rf"(?:索尼|sony)ilce-?({_ILCE})|(?:佳能|canon)eos({_EOS})", re.ASCII | re.I)
_ASK = re.compile(
    r"(?:请问|请查一下|查询|查一下)?(?P<name>[a-zA-Z0-9索尼佳能-]{5,24})(?:微单相机|数码相机|相机|微单)?"
    r"(?:官方|官网|原厂)?的?(?:机身|裸机)的?(?:净重|重量|有?多重|重多少|重几克)(?:是?多少)?克?[呢啊]?[。?？]?")


def target_url(query):
    """仅从单一厂商、完整系列代号和明确机身称重问题构造固定 HTTPS 网址。"""
    if type(query) is not str or not 5 <= len(query) <= 96:
        return ""
    ask = _ASK.fullmatch(query.replace(" ", ""))
    if not ask or not (model := _NAME.fullmatch(ask["name"])):
        return ""
    if model[1]:
        slug = "ilce_" + model[1].lower()
        return _SONY + f"{slug}/{slug}.html"
    return _CANON + model[2].lower() + "/"


def valid_page(url):
    """禁止用户拼接的路径、编码变体、重定向参数和同族不同代号之间的互认。"""
    return bool(type(url) is str and (_SONY_PAGE.fullmatch(url) or _CANON_PAGE.fullmatch(url)))


_PRODUCT = re.compile(
    r"(?<![a-z0-9])(?:ilce[-_ ]?|eos\s*)([a-z]*[0-9][a-z0-9]*(?:-[a-z0-9]+|\+[a-z0-9]*)?)", re.I | re.ASCII)
_OTHER = re.compile(r"套机|套装|国[际外]版|海外版|对比|比较|适用于|适配|保护套|镜头盖|限定版|特别版|二代|三代|"
                    r"\b(?:mark\s*[iv0-9]+|kit|vs)\b|(?<![a-z])ii+(?![a-z])", re.I | re.ASCII)


def matching_title(url, title):
    """独立核对完整网页标题的厂商、型号、系列、版本。标题截断前就要排除相似款。"""
    if not valid_page(url) or type(title) is not str or not 4 <= len(title) <= 145 or _OTHER.search(title):
        return False
    if model := _SONY_PAGE.fullmatch(url):
        if not re.search(r"索尼|sony", title, re.I) or re.search(r"佳能|canon|eos\s*r\d", title, re.I):
            return False
        expected = model[2]
    else:
        if not re.search(r"佳能|canon", title, re.I) or re.search(r"索尼|sony|ilce", title, re.I):
            return False
        expected = _CANON_PAGE.fullmatch(url)[1]
    return {code.lower() for code in _PRODUCT.findall(title)} == {expected}


_MASS = r"约?\s*[1-9][0-9]{1,3}(?:\.[0-9]{1,2})?\s*(?:g|克)\s*"
_COLOR = rf"(?:[（(](?:白色|黑色|银色|灰色|红色|蓝色|金色){_MASS}[）)])?"
_CELLS = rf"重量\s*[:：]?\s*(?:{_MASS}[（(]含电池、存储卡[）)]\s*[/、，]\s*)?{_MASS}[（(]仅(?:主机|机身)[）)]"
_PAIR = (rf"包含电池、存储卡(?:在内)?，机身仅?重{_MASS}{_COLOR}[；，]"
         rf"不包含电池、存储卡，机身仅?重{_MASS}{_COLOR}")
_FIELD = re.compile(rf"(?:{_CELLS}|{_PAIR})")
_AXIS = r"[0-9]{1,3}(?:\.[0-9]+)?"
_DIMENSION = re.compile(rf"(?<![\d.]){_AXIS}\s*(?P<unit>mm|毫米)?"
                        rf"\s*[x×X]\s*{_AXIS}\s*(?(unit)(?P=unit))"
                        rf"\s*[x×X]\s*{_AXIS}\s*(?(unit)(?P=unit)|(?:mm|毫米)?)\s+$")
_LENS_HEADING = re.compile(r"(?:与|和)(?:新款?)?套机镜头(?:搭配|配合)[\u4e00-\u9fff]{0,12}\s+")
_NEXT = re.compile(r"\s+(?:操作温度|工作温度|工作环境|操作环境|使用环境|上市时间|备注|产品尺寸|外形尺寸)")
_PROMO = re.compile(r"，是(?:目前)?[A-Za-z ]{0,20}系列(?:机型|相机)中最(?:轻|小)(?:的|的一款)。")
_CORRECTION = re.compile(r"有误|误写|更正|已过时|作废|不适用|待核|错误示例|仅限|不含本款|其[他它]机型")
_GRAMS = re.compile(r"([0-9]+(?:\.[0-9]+)?)(?:克|g)")


@dataclass(frozen=True)
class Field:
    """同时保留可朗读的完整参数、未经改写的原文和其在可见正文中的字符位置。"""

    excerpt: str
    source: str
    start: int


def render(raw):
    """只转读完整参数中的克和并列分隔符，保留近似、颜色、电池和存储卡条件。"""
    if type(raw) is not str or len(raw) > 140 or not _FIELD.fullmatch(raw):
        return ""
    line = re.sub(r"\s+", "", raw)
    colors = re.findall(r"[白黑银灰红蓝金]色", line)
    if colors and (len(colors) != 2 or colors[0] != colors[1]):
        return ""
    grams = [float(value) for value in _GRAMS.findall(line)]
    half = len(grams) // 2
    if len(grams) > 1 and any(total <= net for total, net in zip(grams, grams[half:])):
        return ""
    return line.replace("g", "克").replace("/", "，") + "。"


def claim(line):
    """只比较同口径的机身重量，颜色附值必须同时匹配；语音依然保留全行和约数。"""
    grams = _GRAMS.findall(line)
    return "重量=" + ",".join(f"{float(value):g}" for value in grams[len(grams) // 2:])


def windows(text, pattern, *, radius=96):
    """只在前两万可见字符内找连续字段，同时返回两侧原文供各参数检查边界和适用条件。"""
    text = text[:20000]
    for match in pattern.finditer(text):
        yield match, text[max(0, match.start() - radius):match.start()], text[match.end():match.end() + radius]


def _other_product(left, code, raw):
    """区分前段的镜头搭配标题与真正的套机重量。后面须重新标出本机型并有独立的双口径句。"""
    if raw.startswith("包含电池") and left.rstrip().endswith("。"):
        heading = _LENS_HEADING.search(left)
        model = _PRODUCT.match(left, heading.end()) if heading else None
        if model and model[1].lower() == code:
            left = left[:heading.start()] + left[heading.end():]
    return bool(_OTHER.search(left))


def locate(url, title, text, *, truncated=False):
    """定位完整机身称重字段。型号冲突、同页多值冲突、表格边界不清或读到半句均放弃。"""
    if not matching_title(url, title):
        return None
    code = _PRODUCT.search(title)[1].lower()
    clipped = truncated or len(text) > 20000
    text = text[:20000]
    # 对照表及多款同页时，不能让前一个标题越过后续产品段落。只向前扫描一次。
    mentions = _PRODUCT.finditer(text)
    pending = next(mentions, None)
    current = code
    found = None
    for match, left, right in windows(text, _FIELD):
        while pending and pending.start() < match.start():
            suffix = text[pending.end():pending.end() + 24].lstrip()
            current = "" if _OTHER.match(suffix) else pending[1].lower()
            pending = next(mentions, None)
        if current != code or _other_product(left, code, match[0]) or _CORRECTION.search(left + right):
            continue
        if left.startswith(title) and len(left) == match.start():
            left = left[len(title):]
        if left.strip() and not (left.rstrip().endswith(("。", "！", "？")) or _DIMENSION.search(left)):
            continue
        if not (right.lstrip().startswith("。") or _NEXT.match(right) or _PROMO.match(right)
                or not right.strip() and not clipped and match.end() + len(right) == len(text)):
            continue
        raw = match[0]
        if not (line := render(raw)) or found and found.excerpt != line:
            return None
        found = Field(line, raw, match.start())
    return found


def verified_quote(query, entry):
    """签发前重建获准地址并逐项核对正文、题名和原始字段。模型改写或不完整引用均不能代入。"""
    url = target_url(query)
    raw = entry.get("source_excerpt")
    start = entry.get("field_offset")
    return bool(url and entry.get("url") == entry.get("index_url") == url and entry.get("quality") == "正文"
                and matching_title(url, entry.get("title")) and type(start) is int and 0 <= start < 20000
                and (line := render(raw)) and start + len(raw) <= 20000 and entry.get("excerpt") == line
                and entry.get("claim") == claim(line))
