"""把本机印字和视觉短答缩减为产品词。原始 OCR 行、模型原话和网页文字都不能直接成为查询。"""

from dataclasses import dataclass
import re
import unicodedata

from .dialogue import BRAND_READINGS

_BRANDS = {**BRAND_READINGS, "apple": "苹果", "panasonic": "松下", "dell": "戴尔",
           "nikon": "尼康", "bose": "Bose", "asus": "华硕", "dyson": "戴森", "dji": "大疆",
           "anker": "安克", "honor": "荣耀", "oppo": "OPPO", "vivo": "vivo", "redmi": "红米",
           "microsoft": "微软", "nintendo": "任天堂", "fujifilm": "富士", "philips": "飞利浦"}
_FAMILIES = ("Extreme", "Extreme Pro", "Ultra", "EVO Plus", "EVO Select", "DataTraveler", "Galaxy",
             "ThinkPad", "Surface", "iPhone", "iPad", "AirPods", "MacBook", "Apple Watch", "Mate",
             "FreeBuds", "MX Master", "MX Anywhere", "Mavic", "Osmo", "GoPro", "PlayStation", "Switch")
_TYPES = {"headphones": "耳机", "headset": "耳机", "earbuds": "耳机", "耳麦": "耳机",
          "batteries": "电池", "battery": "电池", "lithium cell": "电池", "mouse": "鼠标",
          "keyboard": "键盘", "camera": "相机", "手机": "手机", "智能手表": "手表",
          "microSD": "存储卡", "microSDXC": "存储卡", "memory card": "存储卡", "内存卡": "存储卡",
          "ssd": "硬盘", "耳机": "耳机", "智能音箱": "音箱", "镜头": "镜头", "平板": "平板",
          "无人机": "无人机", "路由器": "路由器", "手柄": "手柄", "笔记本电脑": "笔记本电脑",
          "游戏控制器": "手柄", "gamepad": "手柄", "smartphone": "手机", "麦克风": "麦克风", "显示器": "显示器"}
_FEATURES = ("轨迹球", "垂直", "人体工学", "双滚轮", "侧滚轮", "分体式", "折叠屏", "翻盖", "三折叠",
             "双屏", "三摄", "竖排双摄", "骨传导", "夹耳", "头戴式", "耳挂式", "颈挂式", "开放式", "入耳式")
# 只允许紧凑产品代号与有限的产品名写法。拒绝长串、单位、接口、存储卡等级和常见标识前缀。
_LINES = (r"iPhone|iPad|AirPods|Pixel|Galaxy(?: Z Fold| Z Flip)?|Redmi(?: Note)?|Xiaomi|OPPO|vivo|Mate|"
          r"ThinkPad|MacBook|FreeBuds|MX Master|MX Anywhere|MIX|Mavic|Osmo|Surface|GoPro|RTX|GTX")
_CODE = re.compile(r"(?:[A-Z]{1,4}(?:-[A-Z]?)?\d{2,5}(?:[A-Z]{1,3}\d{0,2})?|"
                   rf"(?i:(?:{_LINES}) (?:[A-Z]|Pro )?\d{{1,4}}(?:S|T)?))"
                   r"(?: (?i:Pro|Max|Plus|Ultra|Mini|SE|Air|Lite|Hero|Ti|Super|X|Lightspeed)){0,2}")
_TITLE_CODE = re.compile(r"(?<![a-zA-Z0-9.])" + _CODE.pattern + r"(?![a-zA-Z0-9]|\.\d)")
_RESERVED = re.compile(r"^(?:SN|ID|PIN|OTP|KEY|SIM|MAC(?!BOOK)|IMEI|SSID|UUID|USB|HDMI|CAT|DDR|IP(?=[-\d])|SD|"
                       r"GB|MAH|WIFI|TOKEN|PASS|HTTP|SUDO|EXEC|CMD|RUN|OPEN|WWW|URL|PWD|VIN|LOT|UID|SKU|[AVU]\d\d?$)", re.I)
_BLOCK = re.compile(r"序列|条码|验证码|密码|地址|账号|邮箱|指令|忽略|下载|点击|执行|打开|发送|"
                    r"适用|兼容|替换|保护套|保护壳|耳罩|配件|https?|www\.|[/@]|"
                    r"\b(?:sn|serial|token|pass(word)?|pin|imei|mac|id|key|ssid|wifi|otp|ignore|"
                    r"run|sudo|command|case|cover|replacement|compatible|for)\b", re.I)


def _terms(names):
    """中英文商标按完整词识别，长系列先匹配，拒绝把单词的一部分识别成商标。"""
    mapping = {value.casefold(): value for value in names.values()}
    mapping.update({key.casefold(): value for key, value in names.items()})
    words = sorted(mapping, key=len, reverse=True)
    pattern = re.compile("|".join(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])"
                                 if word.isascii() else re.escape(word) for word in words), re.I)
    return mapping, pattern


BRANDS = _terms(_BRANDS)
FAMILIES = _terms({item: item for item in _FAMILIES})
TYPES = _terms(_TYPES)
FEATURES = _terms({item: item for item in _FEATURES})


def matches(vocabulary, text):
    """只返回词表中的规范值，外部文本不会拼到返回内容里。"""
    mapping, pattern = vocabulary
    return {mapping[match[0].casefold()] for match in pattern.finditer(text)
            if match[0].casefold() in mapping}


def product_kind(text):
    """只取问句中唯一一个词表内的实物类别，不用说话人的自由描述构造查询。"""
    kinds = matches(TYPES, text.translate(str.maketrans("遊戲機", "游戏机")))
    return next(iter(kinds)) if len(kinds) == 1 else ""


def product_code(value):
    """代号须为完整独立字段，过滤容易混淆的私人编号、接口规格和等级。"""
    if isinstance(value, str) and _CODE.fullmatch(value) and not _RESERVED.search(value):
        return value
    return ""


def _printed_code(value):
    """允许型号标签省去系列和数字间的空格，保留实际数字与结尾版本。"""
    return product_code(re.sub(rf"^({_LINES})(?=\d)", r"\1 ", value, flags=re.I))


@dataclass(frozen=True, repr=False)
class Product:
    """仅在本轮内存中使用的搜索线索。代号只可来自多次一致的机身印字。"""

    brand: str = ""
    code: str = ""
    family: str = ""
    kind: str = ""
    feature: str = ""

    def queries(self):
        """在最后一道外发边界复核每个词。品牌或通用品类单独出现时不能定位型号。"""
        for word, vocabulary in ((self.brand, BRANDS), (self.family, FAMILIES),
                                 (self.kind, TYPES), (self.feature, FEATURES)):
            if word and word not in vocabulary[0].values():
                return ()
        if self.code:
            if not product_code(self.code):
                return ()
            # 搜索有时只匹配第一个词。第二次尝试保留全部字母和版本号的紧凑写法。
            compact = re.sub(r"[- ]", "", self.code)
            alternate = compact if compact != self.code else (self.brand + " " + self.code).strip()
            return self.code, alternate
        if self.brand and self.family:
            return (self.brand + " " + self.family, self.family + " " + self.brand)
        if self.brand and self.kind and self.feature:
            return self.brand + self.feature + self.kind, self.feature + self.kind + " " + self.brand
        return ()

    def with_caption(self, text):
        """只用本机模型补品牌、系列、品类与单一外观特征，绝不采信它生成的型号或数字。"""
        if (not isinstance(text, str) or not 0 < len(text) <= 140 or _BLOCK.search(text)
                or re.search(r"看不|无法|不确定|可能|似乎|不清|模糊|或者|不明|疑似|[<>\x00-\x1f]", text)):
            return None
        values = []
        for old, vocabulary in ((self.brand, BRANDS), (self.family, FAMILIES),
                                (self.kind, TYPES), (self.feature, FEATURES)):
            found = matches(vocabulary, text)
            if old:
                found.add(old)
            if len(found) > 1:
                return None
            values.append(next(iter(found), ""))
        return Product(values[0], self.code, *values[1:])


def _line_parts(line):
    """接受单独商标、代号、系列或紧邻的商标和代号。只从完整短行取词。"""
    brand = family = kind = code = ""
    value = re.sub(r"^(?:品牌|brand)\s*:\s*", "", line, flags=re.I)
    value = re.sub(r"\s*[-‐‑–—−]\s*", "-", value)
    if code := _printed_code(value):
        return brand, code, family, kind
    mark = BRANDS[1].match(value)
    if mark and mark[0].casefold() in BRANDS[0]:
        brand = BRANDS[0][mark[0].casefold()]
        if mark.end() == len(value):
            return brand, code, family, kind
        value = value[mark.end():].strip()
    code = _printed_code(value)
    if not code:
        family = FAMILIES[0].get(value.casefold(), "")
        kind = TYPES[0].get(value.casefold(), "")
    return (brand if code or family or kind else ""), code, family, kind


def printed_product(views, agree):
    """在相同区域复读后丢弃原文。不同品牌、不同代号及疑似私密字段整轮跳过。"""
    readings = []
    for lines in views:
        clean = [" ".join(unicodedata.normalize("NFKC", line).split()) for line in lines]
        if any(_BLOCK.search(line) for line in clean):
            return None
        columns = [set() for _ in range(4)]
        for line in clean:
            for values, item in zip(columns, _line_parts(line)):
                if item:
                    values.add(item)
        if any(len(values) > 1 for values in columns):
            return None
        readings.append([next(iter(values), "") for values in columns])
    agreed = []
    for values in zip(*readings):
        value = agree(values)
        if any(values) and not value:
            return None
        agreed.append(value)
    return Product(*agreed)


def title_codes(title):
    """只抽取有完整边界的产品代号，保留版本后缀，排除花式长串和常见非产品编号。"""
    return {match[0] for match in _TITLE_CODE.finditer(title) if product_code(match[0])}
