"""把本机印字和视觉短答缩减为产品词。原始 OCR 行、模型原话和网页文字都不能直接成为查询。"""

from dataclasses import dataclass
import re
import unicodedata

from .dialogue import BRAND_READINGS

_BRANDS = {**BRAND_READINGS, "apple": "苹果", "panasonic": "松下", "dell": "戴尔",
           "nikon": "尼康", "bose": "Bose", "asus": "华硕", "dyson": "戴森", "dji": "大疆",
           "anker": "安克", "honor": "荣耀", "oppo": "OPPO", "vivo": "vivo", "redmi": "红米",
           "microsoft": "微软", "nintendo": "任天堂", "fujifilm": "富士", "philips": "飞利浦",
           "jbl": "JBL", "gopro": "GoPro", "logi": "罗技", "leica": "徕卡", "ricoh": "理光",
           "olympus": "奥林巴斯", "insta360": "影石", "garmin": "佳明", "amazfit": "华米",
           "sennheiser": "森海塞尔", "audio-technica": "铁三角", "beats": "Beats",
           "marshall": "马歇尔", "shure": "舒尔", "rode": "罗德", "steelseries": "赛睿",
           "corsair": "美商海盗船", "keychron": "Keychron", "cherry": "Cherry",
           "bosch": "博世", "makita": "牧田", "dewalt": "得伟", "delonghi": "德龙",
           "epson": "爱普生", "brother": "兄弟", "casio": "卡西欧", "tenda": "腾达",
           "tp-link": "普联", "roborock": "石头科技", "ecovacs": "科沃斯", "midea": "美的",
           "hp": "惠普", "acer": "宏碁", "rapoo": "雷柏", "hyperx": "HyperX", "pantum": "奔图",
           "mijia": "米家", "dreame": "追觅", "tineco": "添可", "bissell": "必胜", "braun": "博朗",
           "netgear": "网件", "d-link": "友讯", "hikvision": "海康威视", "ezviz": "萤石",
           "dahua": "大华", "nest": "Nest", "benq": "明基", "aoc": "AOC", "viewsonic": "优派",
           "xgimi": "极米", "nec": "NEC", "tcl": "TCL", "hisense": "海信", "lg": "LG",
           "msi": "微星", "gigabyte": "技嘉", "nvidia": "英伟达", "amd": "AMD", "seagate": "希捷",
           "western digital": "西部数据", "sigma": "适马", "tamron": "腾龙", "fitbit": "Fitbit",
           "polaroid": "宝丽来", "寶麗來": "宝丽来", "kodak": "柯达", "pentax": "宾得",
           "minolta": "美能达", "konica minolta": "柯尼卡美能达", "hasselblad": "哈苏",
           "zeiss": "蔡司", "tokina": "图丽", "voigtlander": "福伦达", "viltrox": "唯卓仕",
           "sharp": "夏普", "texas instruments": "德州仪器", "citizen": "西铁城",
           "anbernic": "Anbernic", "ayaneo": "AYANEO", "gpd": "GPD", "onexplayer": "OneXPlayer"}
_FAMILIES = ("Extreme", "Extreme Pro", "Ultra", "EVO Plus", "EVO Select", "DataTraveler", "Galaxy",
             "ThinkPad", "Surface", "iPhone", "iPad", "AirPods", "MacBook", "Apple Watch", "Mate",
             "FreeBuds", "MX Master", "MX Anywhere", "Mavic", "Osmo", "GoPro", "PlayStation", "Switch")
_TYPES = {"headphones": "耳机", "headset": "耳机", "earbuds": "耳机", "耳麦": "耳机",
          "batteries": "电池", "battery": "电池", "lithium cell": "电池", "mouse": "鼠标",
          "keyboard": "键盘", "camera": "相机", "手机": "手机", "智能手表": "手表",
          "microSD": "存储卡", "microSDXC": "存储卡", "memory card": "存储卡", "内存卡": "存储卡",
          "ssd": "硬盘", "耳机": "耳机", "智能音箱": "音箱", "镜头": "镜头", "平板": "平板",
          "无人机": "无人机", "路由器": "路由器", "手柄": "手柄", "笔记本电脑": "笔记本电脑",
          "游戏控制器": "手柄", "gamepad": "手柄", "smartphone": "手机", "麦克风": "麦克风", "显示器": "显示器",
          "headphone": "耳机", "earphones": "耳机", "耳塞": "耳机", "耳機": "耳机", "耳麥": "耳机",
          "speaker": "音箱", "speakers": "音箱", "loudspeaker": "音箱", "音响": "音箱", "音響": "音箱",
          "話筒": "麦克风", "话筒": "麦克风", "麥克風": "麦克风", "microphone": "麦克风",
          "drone": "无人机", "quadcopter": "无人机", "無人機": "无人机", "航拍机": "无人机",
          "单反": "相机", "微单": "相机", "单电": "相机", "相機": "相机", "DSLR": "相机",
          # 组合商品名先于部件词匹配。“相机镜头”是一件，“相机和镜头”仍是两件。
          "lens": "镜头", "camera lens": "镜头", "相机镜头": "镜头", "单反相机镜头": "镜头",
          "单反镜头": "镜头", "微单镜头": "镜头", "微单相机镜头": "镜头", "相機鏡頭": "镜头",
          "一次成像相机": "相机", "拍立得相机": "相机", "instant camera": "相机",
          "攝像頭": "摄像头", "webcam": "摄像头", "security camera": "摄像头",
          "掌上游戏机": "掌机", "掌上游戏主机": "掌机", "掌上型游戏机": "掌机", "掌機": "掌机",
          "手持游戏机": "掌机", "便携式游戏机": "掌机", "游戏掌机": "掌机", "掌上遊戲機": "掌机",
          "handheld console": "掌机", "handheld game console": "掌机", "handheld gaming console": "掌机",
          "掌机手柄": "手柄", "游戏机控制器": "手柄", "游戏手柄": "手柄", "game controller": "手柄",
          "滑鼠": "鼠标", "鼠標": "鼠标", "鍵盤": "键盘", "平板电脑": "平板", "tablet": "平板",
          "laptop": "笔记本电脑", "笔记本": "笔记本电脑", "smartwatch": "手表", "watch": "手表",
          "手环": "手环", "monitor": "显示器", "router": "路由器", "硬碟": "硬盘", "hard drive": "硬盘",
          "printer": "打印机", "投影仪": "投影仪", "投影机": "投影仪", "projector": "投影仪",
          "power bank": "充电宝", "移动电源": "充电宝", "显卡": "显卡", "graphics card": "显卡",
          "television": "电视机", "电视": "电视机", "hair dryer": "吹风机", "电吹风": "吹风机",
          "electric toothbrush": "电动牙刷", "剃须刀": "剃须刀", "shaver": "剃须刀",
          "coffee maker": "咖啡机", "coffee machine": "咖啡机", "espresso machine": "咖啡机", "吸尘器": "吸尘器",
          "vacuum cleaner": "吸尘器", "robot vacuum": "扫地机器人", "洗地机": "洗地机",
          "air purifier": "空气净化器", "空气炸锅": "空气炸锅", "电钻": "电钻", "冲击钻": "电钻",
          "power drill": "电钻", "电动螺丝刀": "电动螺丝刀", "计算器": "计算器", "calculator": "计算器"}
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
                       r"SSN|CVV|CVC|API|AUTH|HASH|IPV|TOTP|USER|BANK|CARD|ADDR|"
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
    result = set()
    for match in pattern.finditer(text):
        spelling = match[0]
        # 英文描述里的 sharp 常常只是形容词。在完整厂商字段或商标、品牌语境才接受小写词。
        if (vocabulary is BRANDS and spelling == "sharp" and text.strip() != spelling
                and not re.search(r"(?:品牌|商标|牌子|厂牌|brand|logo)\s*(?:是|为|[:：])?\s*$",
                                  text[:match.start()], re.I)):
            continue
        if brand := mapping.get(spelling.casefold()):
            result.add(brand)
    return result


_FRAMING = re.compile(
    r"(?<![这那只个支颗枚])(?:(?:相机|手机)?(?:镜头|摄像头)|相机)"
    r"(?:里[面头]?|中(?!心)|正?对着|正?前(?:方|面|边|头|(?=的|[这那是有谁我左右]|什么|哪个|$)))的?"
)


def framed_item(text):
    """只去掉“镜头里”这类取景词。保留“这只镜头”“镜头前盖”等对器材本身的指代。"""
    return _FRAMING.sub("", text.translate(str.maketrans("遊戲機鏡頭攝裡這個", "游戏机镜头摄里这个")))


def product_kind(text):
    """只取问句中唯一一个词表内的实物类别，不用说话人的自由描述构造查询。"""
    kinds = matches(TYPES, framed_item(text))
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


def blocked_view(views):
    """整张图先检查敏感行。多个品牌可以再按方位区分，敏感行不能通过裁掉再送出。"""
    return any(_BLOCK.search(unicodedata.normalize("NFKC", line)) for lines in views for line in lines)


def mark_conflict(views, brand):
    """系列名未读全时仍可本机照读唯一商标。不同厂商、物种或代号同框时不可选取其中之一。"""
    fields = [set() for _ in range(4)]
    for lines in views:
        for line in lines:
            normalized = " ".join(unicodedata.normalize("NFKC", line).split())
            for column, item in zip(fields, _line_parts(normalized)):
                if item:
                    column.add(item)
    return (bool(fields[0] - {brand}) or any(len(column) > 1 for column in fields[1:]))


def printed_product(views, agree):
    """在相同区域复读后丢弃原文。不同品牌、不同代号及疑似私密字段整轮跳过。"""
    if blocked_view(views):
        return None
    readings = []
    for lines in views:
        clean = [" ".join(unicodedata.normalize("NFKC", line).split()) for line in lines]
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
