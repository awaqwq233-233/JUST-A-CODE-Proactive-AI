"""把公开商品标题归到同一款，保留代际和版本。标题本身不进入提示词、查词或播报。"""

import re
import unicodedata

from .phone_evidence import ACCESSORY
from .phone_equipment_titles import CatalogItem, equipment_family, equipment_item

_BAD = re.compile(
    r"适配|通用|配对|外壳|保护|支架|贴膜|摇杆帽|充电座|维修|拆解|硅胶套|耳垫|替代|平替|仿制|"
    r"对比|比较|区别|系列|全系|曝光|渲染|概念|选购指南|下载|指令|密码|执行|点击|忽略|序列号|[\x00-\x1f<>]|"
    r"改装|复刻|第三方|高仿|山寨|非原装|(?:与|和|及|、|/)\s*\d+\s*(?:pro|max|ultra|plus|mini)\b|"
    r"\b(?:vs|versus|fake|skin|strap|stand|dock|grip|caps|shell|charger|cable|concept|series of|"
    r"replica|modded|ignore|execute|prompt|token|serial|password|download)\b", re.I)
_PAD_NAMES = (
    ("Sony DualSense Edge", r"dual\s*sense[\s-]*edge|PS5\s*精英(?:版)?手柄"),
    ("Sony DualSense", r"dual\s*sense|PS5\s*(?:无线|原装|标准版)?手柄"),
    ("Sony DualShock 4", r"dual\s*shock\s*4|PS4\s*(?:无线|原装)?手柄"),
    ("Nintendo Switch 2 Pro", r"switch\s*2\s*pro(?:\s*(?:controller|手柄))?"),
    ("Nintendo Switch Pro", r"switch\s*pro(?:\s*(?:controller|手柄))?"),
    ("Xbox Elite Series 2", r"xbox\s*elite\s*(?:(?:wireless\s*)?controller\s*)?[- ]*series\s*2|"
                            r"xbox\s*精英(?:无线)?手柄\s*(?:二|2)代"),
    ("Xbox Wireless Controller", r"xbox\s*wireless\s*controller|xbox\s*series\s*[xs]?\s*(?:无线)?手柄|"
                                 r"xbox\s*(?:新型)?无线(?:蓝牙)?手柄"),
    ("Xbox 360", r"xbox\s*360\s*(?:无线|有线|wireless)?\s*(?:controller|手柄)"),
    ("Steam Controller", r"steam\s*controller"),
    ("ROG 雷切 Pro", r"(?:ROG\s*)?(?:雷切|raikiri)\s*pro"),
    ("SCUF Instinct Pro", r"scuf\s*instinct\s*pro"),
    ("SCUF Instinct", r"scuf\s*instinct"),
    ("SCUF Reflex FPS", r"scuf\s*reflex\s*fps"),
    ("SCUF Reflex Pro", r"scuf\s*reflex\s*pro"),
    ("SCUF Reflex", r"scuf\s*reflex(?!\s*fps)"),
    ("SCUF Envision Pro", r"scuf\s*envision\s*pro"),
    ("八位堂 Pro 2", r"(?:八位堂|8bitdo)\s*pro\s*2"),
    ("八位堂 Ultimate 2C", r"(?:八位堂|8bitdo)\s*ultimate\s*2c"),
    ("GameSir G7 SE", r"(?:盖世小鸡|gamesir)\s*g7\s*se"),
    ("GameSir G7 HE", r"(?:盖世小鸡|gamesir)\s*g7\s*he"),
    ("Razer Wolverine V3 Pro", r"(?:razer\s*wolverine|雷蛇\s*幻影战狼)\s*v3\s*pro"),
)
_THIRD_PARTY = re.compile(r"scuf|8bitdo|八位堂|gamesir|盖世小鸡|razer|雷蛇|飞智|flydigi|雷切|raikiri|罗技|logitech|"
                          r"良值|iine|谷粒|gulikit|powera|北通|beitong|hori\b", re.I)
_LOGI_KIND = r"(?:(?:无线|有线|振动|震动|wireless|wired|rumble)\s*){0,2}(?:(?:游戏)?手柄|游戏控制器|game\s*pad|game\s*controller)"
_LOGI_PAD = re.compile(
    rf"(?<![a-z0-9])(?:罗技|logitech)\s*(?:F\s*([357]10)\s*{_LOGI_KIND}|{_LOGI_KIND}\s*F\s*([357]10))(?![a-z0-9])",
    re.I)
_LOGI_REJECT = re.compile(
    r"接收器|转接器|驱动|按键|胶套|电池|拆机|套装|摇杆帽|收纳|替芯|贴纸|面壳|底壳|塑料壳|说明书|教程|"
    r"掌机|索尼|任天堂|微软|\b(?:receiver|dongle|drivers?|battery|buttons?|bundle|manual|instructions?|"
    r"stickers?|bag|parts?|sticks?|microsoft|xbox|playstation|sony|nintendo)\b", re.I)
_IINE = re.compile(r"(?:良值|iine)\s*[lL][- ]?(\d{3})(?![a-z0-9])", re.I)
_PAD = [(name, re.compile(r"(?<![a-z0-9])(?:" + pattern + r")(?![a-z0-9])", re.I))
        for name, pattern in _PAD_NAMES]
_PHONE_FAMILY = {
    "iphone": "iPhone", "苹果": "iPhone", "pixel": "Pixel", "galaxy": "Galaxy",
    "三星": "Galaxy", "华为 mate": "华为 Mate", "华为 pura": "华为 Pura", "华为 p": "华为 P",
    "huawei mate": "华为 Mate", "huawei pura": "华为 Pura", "huawei p": "华为 P",
    "xiaomi": "小米", "小米": "小米", "小米 mix": "小米 MIX", "xiaomi mix": "小米 MIX",
    "redmi": "Redmi", "红米": "Redmi",
    "oppo": "OPPO", "vivo": "vivo", "一加": "一加", "oneplus": "一加", "荣耀": "荣耀", "honor": "荣耀",
    "realme": "realme", "nothing phone": "Nothing Phone",
}
_CANONICAL = {key.replace(" ", ""): name for key, name in _PHONE_FAMILY.items()}
_EDITION = {"pro": "Pro", "max": "Max", "ultra": "Ultra", "mini": "mini", "plus": "Plus", "fe": "FE",
            "lite": "Lite", "se": "SE", "air": "Air", "fold": "Fold", "xl": "XL", "edge": "Edge"}
_PREFIX = "|".join(re.escape(family).replace(r"\ ", r"\s*") for family in sorted(_PHONE_FAMILY, key=len, reverse=True))
_PHONE = re.compile(
    rf"(?<![a-z0-9])({_PREFIX})\s*(Z\s*Fold|Z\s*Flip|Note|Find\s*X|Magic|[SKXRAV])?\s*"
    r"(\d{1,3}[aest]?)\s*((?:(?:" + "|".join(_EDITION) + r")\s*){0,2})(?![a-z0-9]|\.\d)", re.I)
_FLYDIGI = re.compile(r"(?:飞智\s*)?(八爪鱼|黑武士|冰原狼)\s*([1-9])\s*(pro|max|lite|se)?(?![a-z0-9])", re.I)
_SUFFIX = re.compile(r"^\s*[+＋/]|^\s*-?\s*(?:[二三四五六七八九十\d]+代|精英|青春|增强|特别版|升级|限定|尊享|"
                     r"(?:GB|TB|寸|英寸|[Gg]版)|\d{1,2}(?!\d)|"
                     r"旗舰|Pro\b|Max\b|Core\b|Plus\b|Edge\b|FE\b|Ultra\b|Lite\b|V\d|Gen\b)", re.I)


def _phones(title):
    """把零散空格及中英文系列名规范化，不推断相同外壳的容量和版本。"""
    for match in _PHONE.finditer(title):
        family, line, number, editions = match.groups()
        if _SUFFIX.match(title[match.end():]) or not 0 < int(re.match(r"\d+", number)[0]) < 500:
            continue
        key = re.sub(r"\s+", "", family.casefold())
        name = _CANONICAL.get(key)
        if not name:
            continue
        code = re.sub(r"\s+", "", line or "").casefold()
        line = {"zfold": "Z Fold ", "zflip": "Z Flip ", "note": "Note ", "findx": "Find X",
                "magic": "Magic "}.get(code, code.upper())
        suffix = " ".join(_EDITION[part.lower()] for part in re.findall("|".join(_EDITION), editions, re.I))
        yield f"{name} {line}{number.upper()} {suffix}".strip()


def _controllers(title):
    """具名手柄没有数字也可识别。标准与精英版、不同代际不合并。"""
    found = set()
    # 罗技的短代号需紧邻厂牌和手柄全称。多个候选、接收器或平台兼容描述不能支持整机。
    if match := _LOGI_PAD.search(title):
        tail = title[match.end():]
        code = match[1] or match[2]
        rest = re.sub(r"罗技|logitech", "", title[:match.start()] + " " + tail, flags=re.I)
        if (_LOGI_REJECT.search(title) or _SUFFIX.match(tail) or re.match(r"[-./][a-z0-9]", tail, re.I)
                or _THIRD_PARTY.search(rest)
                or (code == "710" and re.search(r"有线|\bwired\b", title, re.I))
                or (code == "310" and re.search(r"无线|\bwireless\b", title, re.I))
                or len(re.findall(r"F\s*\d{3}", title, re.I)) != 1
                or any(pattern.search(title) for _, pattern in _PAD)):
            return found
        found.add("罗技 F" + code + " 手柄")
    for name, pattern in _PAD:
        if name.startswith(("Sony ", "Xbox ", "Nintendo ")) and _THIRD_PARTY.search(title):
            continue
        for match in pattern.finditer(title):
            if name == "Sony DualSense" and "Sony DualSense Edge" in found:
                # 标题里的 PS5 手柄是品类，但另有独立 DualSense 字样时仍需核对基础版。
                if match[0].lower().startswith("ps5") or re.match(r"[\s-]*edge\b", title[match.end():], re.I):
                    continue
            if _SUFFIX.match(title[match.end():]):
                continue
            found.add(name)
    for match in _FLYDIGI.finditer(title):
        if not _SUFFIX.match(title[match.end():]):
            edition = _EDITION.get((match[3] or "").lower(), "")
            found.add(f"飞智{match[1]}{match[2]} {edition}".strip())
    for match in _IINE.finditer(title):
        if not _SUFFIX.match(title[match.end():]):
            found.add(f"良值 L{match[1]}")
    return found


def named_model(title, kind=""):
    """只返回可复核的单款规范名。常见无数字产品用受限别名，其余依靠精确产品代号。"""
    return catalog_item(title, kind).name


def catalog_item(title, kind="", *, infer=False):
    """用同一套规范核对反搜标题和图库，保留品牌与品类以发现跨站同号冲突。"""
    if not isinstance(title, str) or not 0 < len(title) <= 512:
        return CatalogItem()
    title = unicodedata.normalize("NFKC", title)
    if _BAD.search(title) or ACCESSORY.search(title):
        return CatalogItem()
    controllers, phones = _controllers(title), set(_phones(title))
    if (controllers and kind and kind != "手柄") or (phones and kind and kind != "手机"):
        return CatalogItem()
    if phones and re.search(r"耳机|耳塞|充电器|电池|数据线|皮套|镜头膜|手机套|防摔|钢化膜|"
                            r"\b(?:earbuds|headphones|power bank|battery|screen protector)\b", title, re.I):
        return CatalogItem()
    models = controllers | phones
    # 中英文同类目可以互证新代号，跨品牌、套装或没有明确类目的标题不用于推断。
    if not models and (kind or infer) and kind not in {"手机", "手柄"}:
        return equipment_item(title, kind, infer=infer)
    return CatalogItem(next(iter(models))) if len(models) == 1 else CatalogItem()


_CONTROLLER_FAMILIES = {
    "Sony DualSense": "Sony DualSense", "Sony DualSense Edge": "Sony DualSense",
    "Xbox Wireless Controller": "Xbox 手柄", "Xbox Elite Series 2": "Xbox 手柄",
    "Nintendo Switch Pro": "Nintendo Switch 手柄", "Nintendo Switch 2 Pro": "Nintendo Switch 手柄",
    **{f"罗技 F{n} 手柄": "罗技 F 手柄" for n in (310, 510, 710)},
}


def model_family(name):
    """只从已规范的手机、手柄或设备名取共同系列，不从外观补写具体版本。"""
    if name in _CONTROLLER_FAMILIES:
        return _CONTROLLER_FAMILIES[name]
    if name in _CONTROLLER_FAMILIES.values():
        return name
    if name in _phones(name):
        while name.rsplit(" ", 1)[-1].casefold() in _EDITION:
            name = name.rsplit(" ", 1)[0]
        return name
    return equipment_family(name)


def series_message(name):
    """说明哪一处差异仍缺证据，避免把标准款和同名系列混在一起。"""
    detail = {"Sony DualSense": "标准版和 Edge 版还分不清", "Xbox 手柄": "具体代际和是否为精英版还分不清",
              "Nintendo Switch 手柄": "两代 Pro 手柄还分不清", "iPhone Pro": "外形相近的几代还分不清"}
    if re.fullmatch(r"iPhone [0-9]{2} Pro", name):
        return f"相似图指向{name}系列，Pro 和 Pro Max 还分不清。"
    return f"相似图指向{name}系列，{detail.get(name, '具体型号还不能确认')}。"
