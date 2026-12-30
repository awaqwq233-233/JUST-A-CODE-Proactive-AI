"""只解析公开产品卡的有限名称。与本机印字、视觉描述和用户话语的外发许可分开。"""

from dataclasses import dataclass, field, replace
import re

from .phone_product_shapes import cleaner_brand, shape_token
from .phone_products import BRANDS, TYPES, matches, product_code, title_codes


@dataclass(frozen=True, repr=False)
class CatalogItem:
    """只传递规范的名称、品牌和类别。品牌或类别缺失不能消除已有冲突。"""

    name: str = ""
    brand: str = ""
    kind: str = ""
    # 本机结构词不能充当商品身份，也不应影响与公开页面中的已知型号核对。
    shape: str = field(default="", compare=False)

    def lookup(self):
        """新一页只准发送词表中的品牌、类别及可重新解析的完整公开型号，不能夹带标题。"""
        if not self.brand or self.brand not in BRANDS[0].values() or self.kind not in TYPES[0].values():
            return ""
        if not self.name:
            return f"{self.brand}{self.kind} 实拍"
        if not (equipment_family(self.name) or product_code(self.name)):
            return ""
        prefix = "" if self.name.startswith(self.brand + " ") else self.brand + " "
        query = f"{prefix}{self.name} {self.kind}"
        if len(query) <= 48 and equipment_item(query, self.kind) == self:
            return query
        return ""

    def signed_lookup(self):
        """仅供本轮网页与图像一致的候选。保留已知版本尾缀，不扩充印字或语音的外发词表。"""
        if query := self.lookup():
            return query
        part = _SEGMENTED.fullmatch(self.name)
        if (not part or self.name != f"{part[1]}{part[2]}-{part[3]}".upper()
                or not product_code(part[1] + part[2]) or self.brand not in BRANDS[0].values()
                or self.kind not in TYPES[0].values()):
            return ""
        query = f"{self.brand} {self.name} {self.kind}"
        return query if len(query) <= 48 and equipment_item(query, self.kind) == self else ""


# 同名数字在不同产品线意义不同。系列词只提供语法和消歧，不能自己决定某代产品。
_LINES = (
    ("罗技", "鼠标", ("MX Master", "MX Anywhere")),
    ("罗技", "键盘", ("MX Keys", "MX Mechanical")),
    ("大疆", "无人机", ("Mini", "Mavic", "Mavic Air", "Air", "Avata", "Inspire", "Phantom")),
    ("大疆", "相机", ("Osmo Action", "Osmo Pocket")),
    ("大疆", "麦克风", ("Mic",)),
    ("JBL", "音箱", ("Flip", "Charge", "Pulse", "Go", "Xtreme", "PartyBox", "Boombox", "Clip")),
    ("Bose", "音箱", ("SoundLink",)),
    ("Bose", "耳机", ("QuietComfort", "QC")),
    ("佳能", "相机", ("EOS", "PowerShot")),
    ("理光", "相机", ("GR",)),
    ("松下", "相机", ("Lumix",)),
    ("GoPro", "相机", ("HERO",)),
    ("苹果", "耳机", ("AirPods", "AirPods Pro")),
    ("苹果", "手表", ("Watch Series", "Watch Ultra")),
    ("苹果", "平板", ("iPad", "iPad Mini", "iPad Air", "iPad Pro")),
    ("华为", "耳机", ("FreeBuds", "FreeBuds Pro")),
    ("三星", "耳机", ("Galaxy Buds",)),
    ("戴森", "吸尘器", ("V",)),
    ("佳明", "手表", ("Forerunner", "Fenix")),
    ("Blue", "麦克风", ("Yeti",)),
)
LINE_MAKERS = frozenset((brand, kind) for brand, kind, _ in _LINES)
_PLAIN = frozenset(("MX Keys", "MX Mechanical", "Yeti"))
_NAMES = {name.replace(" ", "").lower(): (brand, kind, name)
          for brand, kind, names in _LINES for name in names}
_EDITIONS = ("Pro", "Max", "Mini", "Plus", "Ultra", "Lite", "SE", "Black", "Silver", "Classic",
             "Cine", "Enterprise", "Zoom", "Nano", "HERO", "Lightspeed", "Super", "Ti", "X", "S")
_SUFFIXES = {word.lower(): word for word in _EDITIONS}
_ROMAN = r"(?:VIII|VII|VI|IV|III|II|IX|V)"
_EDITION = rf"(?:(?:Mark|MK)\s*{_ROMAN}|{_ROMAN}|{'|'.join(_EDITIONS)})"
# 允许中英标题省略空格或使用短横线。代号结尾必须完整，不能截出基础版。
_NAME = "|".join(re.escape(name).replace(r"\ ", r"[\s-]*")
                 for _, _, name in sorted(_NAMES.values(), key=lambda item: -len(item[2])))
_FAMILY = re.compile(rf"(?<![a-z0-9.])({_NAME})[\s-]*([a-z]?\d{{1,4}}[a-z]?)?"
                     rf"((?:[\s-]*{_EDITION}){{0,2}})(?![a-z0-9]|\.\d)", re.I | re.ASCII)
_REST = re.compile(rf"^\s*(?:[/+]|-[a-z0-9]|-?\s*(?:{_EDITION}|V\d+|Gen|Mark|MK|[a-z]|\d{{1,2}})(?![a-z0-9])|"
                   r"第?[一二三四五六七八九十\d]+代|青春版|标准版|精英版|升级版|增强版|限定版|特别版)", re.I)
_JOINED = re.compile(r"(?<![a-z0-9])(jbl|dji|sony|canon|nikon|logitech|gopro|dyson|bose|fujifilm)"
                     r"(?=[a-z]{1,12}[\s-]*\d)", re.I | re.ASCII)
_CODE_WORD = re.compile(r"(?<![a-z0-9.])([a-z]{1,4}(?:-[a-z]{0,3})?\d{2,5}"
                        r"(?:[a-z]{1,3}\d{0,2})?)(?![a-z0-9]|\.\d)", re.I | re.ASCII)
# 单数字的短款名只有公开标题同时含厂商和类别时可在本机比对，不把印字或新短词开放给检索。
_SHORT_CODE = re.compile(r"(?<![a-z0-9.-])([a-z]{1,3}\d[a-z]?)(?:[\s-]+(Pro|Max|Plus|Ultra|Mini|SE))?"
                         r"(?![a-z0-9]|\.\d)", re.I | re.ASCII)
_NOT_CODE = re.compile(r"^(?:[a-z]\d$|[a-z]{1,4}(?:-[a-z]{0,3})?\d{1,5}(?:mm|cm|hz|gb|kg|mah|mp)$|"
                       r"(?:ipx?|bt|ble|usb|wi|id|uid|sn|otp|pin|rgb|mac|cat|iso|hdmi|mic|tel|"
                       r"www|pwd|key|sim|vin|url|cmd|sku|lot|sd|aux|pwm|lan|led|ev|ac|dc|mah|db|hz)(?:\d|-|$))", re.I)
# 工具和设备的后缀通常是版本的一部分。仅在厂商、品类齐备时合并常见分隔，不吞掉后缀。
_SEGMENTED = re.compile(r"(?<![a-z0-9.-])([a-z]{2,4})[\s-]*(\d{2,5})[\s-]+(LI|BL|XR|BR|LP)"
                        r"(?![a-z0-9]|\.\d)", re.I | re.ASCII)
_NOISE = re.compile(r"套餐|套装|配套|套件|说明书|参数对照|适合|可用[于於]|同款|磁吸壳|充电盒|保护膜|"
                    r"遥控器|硅胶|转接头|镜头盖|延长线|替换件|收纳包|脚架|备用|配件|评测合集|拆机|"
                    r"耳机套|耳套|耳棉|头梁|海绵套|防摔|数据线|按键板|鼠标垫|键帽|镜头膜|"
                    r"验证码|电话|账号|邮箱|身份|令牌|密钥|地址|订单号|货号|点击|打开|删除|播放|上传|发送|"
                    r"传闻|爆料|疑似|猜测|网传|或将|有望|试产|仿冒|山寨|外观对照|续航对照|将推出|发布在即|"
                    r"(?:https?://|www\.|@)|\d+(?:st|nd|rd|th)\s*gen|(?:gen|generation)\s*\d|"
                    r"\b(?:parts?|mount|protector|cushions?|earpads?|adapter|"
                    r"accessor(?:y|ies)|battery pack|bundle|repairs?|strap|replacements?|comparison|"
                    r"cmd|open|click|order|sku|imei|ssid|pin|otp|private|rumou?rs?|leak(?:s|ed)?|"
                    r"versus|comparison|compatible|preview|unconfirmed|prototype)\b", re.I)

# 同一相机的地区名称需厂商明确列为同一条记录，不由外观近似推断其它代。
# https://global.canon/en/c-museum/product/dcc497.html
_REGIONAL = {"DIGITAL IXUS II S": "IXY DIGITAL 30a", "POWERSHOT SD110 DIGITAL ELPH": "IXY DIGITAL 30a",
             "IXY DIGITAL 30A": "IXY DIGITAL 30a"}
_COMPACT = re.compile(r"(?:佳能|CANON) +((?:DIGITAL IXUS (?:[1-9][0-9]{0,2}|I{1,3}|IV|VI{0,3}|IX|X)(?: S| IS| HS)?|"
                      r"IXY DIGITAL [1-9][0-9]{0,2}[A-Z]?|POWERSHOT SD[1-9][0-9]{1,3} DIGITAL ELPH))"
                      r"(?: (?:数码)?相机|_百度百科)?", re.I | re.ASCII)
_COMPACT_LINES = ("佳能 DIGITAL IXUS", "佳能 IXY DIGITAL", "佳能 PowerShot SD")


def _compact_camera(title):
    """只接纳完整相机名称及版本。官方同款异名仅合并匹配键，仍须走独立图源核验。"""
    match = _COMPACT.fullmatch(title.strip())
    if not match:
        return None
    name = match[1].upper()
    name = _REGIONAL.get(name, name.replace("POWERSHOT", "PowerShot"))
    return CatalogItem("佳能 " + name, "佳能", "相机")


def _versions(words, line):
    """统一版本大小写及代际写法。相机 Mark II 和 II 可互证，不得和无后缀款合并。"""
    result = []
    for item in re.findall(_EDITION, words, re.I | re.ASCII):
        value = _SUFFIXES.get(item.lower())
        if not value:
            roman = re.sub("^(?:mark|mk) *", "", item, flags=re.I).upper()
            value = "Mark " + roman if line == "EOS" else roman
        result.append(value)
    return result


def _line_item(match, brands, kind):
    """限制通用词必须附带正确的厂商。非数字专名也必须具有完整的产品线。"""
    raw, number, suffix = match.groups()
    brand, expected, line = _NAMES[re.sub(r"[\s-]+", "", raw.lower())]
    if expected != kind or (brand not in brands and not (brand == "Blue" and re.search(
            r"(?<![a-z0-9])blue\s*yeti", match.string, re.I))):
        return None
    if not number and line not in _PLAIN and not (line == "GR" and suffix):
        return None
    words = _versions(suffix, line)
    if len(set(words)) != len(words) or _REST.match(match.string[match.end():]):
        return None
    if brand == "Bose" and line == "QC":
        line = "QuietComfort"
    code = " ".join(filter(None, (brand, line, (number or "").upper(), *words)))
    return CatalogItem(code, brand, kind)


def _compact(code):
    """公开网页同一个代号的连写、分隔和大小写归一，保留全部数字和版本。"""
    parts = code.split()
    first = re.sub(r"^(WH|WF)-?(?=\d{3,4}XM\d)", r"\1-", parts[0].upper())
    return " ".join((first, *(_SUFFIXES.get(part.lower(), part) for part in parts[1:])))


def _short_names(text):
    """字母数字短款须保留末尾规格。过短易混的裸编号、单字母等级和接口版本不参与互证。"""
    for match in _SHORT_CODE.finditer(text):
        raw, edition = match.groups()
        if _NOT_CODE.match(raw) and not (edition and re.fullmatch("[KkXxZzRr][0-9]", raw)):
            continue
        if _REST.match(text[match.end():]):
            continue
        yield raw.upper() + (" " + _SUFFIXES[edition.lower()] if edition else "")


def _kind_from_family(text, brands):
    """没有类别词时，仅当厂商与产品线共同决定唯一类别才允许补全。"""
    kinds = set()
    for match in _FAMILY.finditer(text):
        brand, expected, _ = _NAMES[re.sub(r"[\s-]+", "", match[1].lower())]
        if brand in brands and _line_item(match, brands, expected):
            kinds.add(expected)
    return next(iter(kinds)) if len(kinds) == 1 else ""


def equipment_item(title, kind, *, infer=False):
    """只在品类一致且页面只描述一款时取名。未知类别的反搜须依靠网页本身的类别证据。"""
    if _NOISE.search(title):
        return CatalogItem()
    if (kind == "相机" or not kind and infer) and (camera := _compact_camera(title)):
        return camera
    clean = _JOINED.sub(r"\1 ", title)
    clean = re.sub(r"(?i)\b(WH|WF)\s*[-‐‑–—−]?\s*(?=\d{3,4}XM\d)", r"\1-", clean)
    brands, kinds = matches(BRANDS, clean), matches(TYPES, clean)
    if not kind and infer and len(kinds) == 1:
        kind, = kinds
    if short := cleaner_brand(clean, kind, title=True):
        brands.add(short)
    text = BRANDS[1].sub(" ", clean)
    if not kind and infer and not kinds and len(brands) == 1:
        kind = _kind_from_family(text, brands)
    if (kind not in TYPES[0].values() or kind in {"手机", "手柄"} or len(brands) > 1
            or (kinds and kinds != {kind})):
        return CatalogItem()
    # 先取有厂商和产品线的完整名称，划去已消费的文字，防止再次把 R100 等当另一型号。
    # 先划掉品牌，避免把 GoPro 的前半段读成另一品牌的 Go 系列。
    models, rest = set(), list(text)
    for match in _FAMILY.finditer(text):
        if item := _line_item(match, brands, kind):
            models.add(item)
            rest[match.start():match.end()] = " " * len(match[0])
        elif match[2] and _NAMES[re.sub(r"[\s-]+", "", match[1].lower())][0] in brands:
            return CatalogItem()
    if len(brands) == 1 and kinds == {kind}:
        for match in _SEGMENTED.finditer("".join(rest)):
            if (_NOT_CODE.match(match[1]) or _REST.match(text[match.end():])
                    or not product_code((match[1] + match[2]).upper())):
                return CatalogItem()
            code = f"{match[1]}{match[2]}-{match[3]}".upper()
            models.add(CatalogItem(code, next(iter(brands)), kind))
            rest[match.start():match.end()] = " " * len(match[0])
    remainder = "".join(rest)
    if brands:
        remainder = _CODE_WORD.sub(lambda m: m[0].upper(), remainder)
    # 新型号不必预登记。通用裸代号至少需要完整类别词，原有印字核对规则完全独立。
    for code in title_codes(remainder):
        if _NOT_CODE.match(code):
            continue
        if not kinds or not product_code(code):
            return CatalogItem()
        if any(_REST.match(remainder[m.end():]) or re.search(r"[a-z0-9]-$", remainder[:m.start()], re.I)
               for m in re.finditer(re.escape(code), remainder)):
            return CatalogItem()
        models.add(CatalogItem(_compact(code), next(iter(brands), ""), kind))
    if len(brands) == 1 and kinds == {kind}:
        models.update(CatalogItem(name, next(iter(brands)), kind) for name in _short_names(remainder))
    if not models and infer and len(brands) == 1 and kinds == {kind}:
        return CatalogItem("", next(iter(brands)), kind)
    return next(iter(models)) if len(models) == 1 else CatalogItem()


def equipment_family(name):
    """只给明确带厂商、产品线的规范名降为系列，拒绝拼接相似数字或保留外部标题。"""
    if name in _COMPACT_LINES:
        return name
    if name.startswith(_COMPACT_LINES) and _compact_camera(name):
        return next(prefix for prefix in _COMPACT_LINES if name.startswith(prefix))
    families = (f"{brand} {line}" for brand, _, line in _NAMES.values())
    return max((prefix for prefix in families if name.startswith(prefix + " ") or name == prefix),
               key=len, default="")


def line_identity(name, *, series=False):
    """从完整规范名反查唯一厂商和品类。系列和具体款分开核对，不给外部标题或未知代号补词。"""
    line = equipment_family(name)
    if not line:
        return CatalogItem()
    owners = {(brand, kind) for brand, kind, names in _LINES
              if any(line == f"{brand} {word}" for word in names)}
    if line in _COMPACT_LINES:
        owners.add(("佳能", "相机"))
    if len(owners) != 1:
        return CatalogItem()
    owner = CatalogItem(name, *next(iter(owners)))
    if series:
        return owner if name == line else CatalogItem()
    return owner if equipment_item(name, owner.kind) == owner else CatalogItem()


def visual_seed(data, kind):
    """只接纳短字段和可选闭集结构词。型号仅作公开候选的匹配键，不能用它生成查询或证据。"""
    if type(data) is not dict or not data or data.keys() - {"kind", "brand", "model", "shape"}:
        return None
    if any(value is not None and (type(value) is not str or len(value) > 48) for value in data.values()):
        return None
    category, maker, model = ((data.get(key) or "").strip() for key in ("kind", "brand", "model"))
    selected = TYPES[0].get(category.casefold()) if category else kind
    if (not selected or selected in {"手柄", "手机"} or selected not in TYPES[0].values()
            or kind and kind != selected):
        return None
    brand = BRANDS[0].get(maker.casefold(), "") or cleaner_brand(maker, selected)
    if maker and not brand or kind and not brand:
        return None
    shape = shape_token(selected, data.get("shape"))
    if data.get("shape") and not shape:
        return None
    if brand and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9 -]{0,39}", model):
        item = equipment_item(f"{brand} {model} {selected}", selected)
        if item.name and item.brand == brand:
            return replace(item, shape=shape)
    return CatalogItem("", brand, selected, shape)
