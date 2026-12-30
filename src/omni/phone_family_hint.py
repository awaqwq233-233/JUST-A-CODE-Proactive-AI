"""同一件实物的描述与独立复核只取交集。结构、系列和厂商均不签发具体型号。"""

import re
import unicodedata

from .phone_equipment_titles import equipment_family, line_identity, visual_seed
from .phone_product_shapes import observed_shape, shape_token
from .phone_products import BRANDS, TYPES, product_code


# 仅在完整主语后允许材料和控件描述。不能把“手机外壳”“相机配件”截成设备本身。
_SHELL = re.compile(
    r"(?:采用|使用|具有|配有|带有|为)?(?:[黑白银灰蓝红金绿]色)?"
    r"(?:塑料|金属|铝合金|玻璃|橡胶|硅胶|碳纤维|木质)(?:纹理|材质)?的?外壳"
)
_CONTROLS = re.compile(
    r"(?:(?:数字)?按键区?|键盘区?)(?:和|与)(?:显示屏|屏幕|显示区)(?:上下)?分(?:开|离)(?:式|设计)?"
)
_BRANDS = frozenset(BRANDS[0].values())
_KINDS = frozenset(TYPES[0].values())
_SUFFIX = "，具体型号还不能确认。"
_BROAD = {("苹果", "手机"): "iPhone", ("苹果", "笔记本电脑"): "MacBook",
          ("联想", "笔记本电脑"): "ThinkPad", ("三星", "手机"): "Galaxy"}
_GENERIC = frozenset({"Go", "Air", "Mini", "Mic", "V", "GR", "QC"})


def described_body(text):
    """只消费句尾的纯描述成分。任何一项不合规则整段交回原有冲突和配件筛查。"""
    main, *parts = unicodedata.normalize("NFKC", text).rstrip("。").split(",")
    if (parts and all(_SHELL.fullmatch(item) or _CONTROLS.fullmatch(item) for item in parts)
            and re.match(r"^(?:这|那|它)(?:看起来|应该)?(?:是|像)一[台款只件个副部把块支]", main)):
        return main
    return ""


def caption_shape(kind, caption):
    """从通过主体筛查的同帧短答挑一个固定结构词。不从型号数字、焦距、颜色推导结构。"""
    text = unicodedata.normalize("NFKC", caption).rstrip("。").replace(",", "，").replace(" ", "，")
    return observed_shape(kind, text)


def _known_line(brand, kind, line):
    """只接纳品牌与类目都确定的登记产品线。常用形容词、单字母和代际不能作为系列理由。"""
    if not line or line in _GENERIC:
        return False
    return (_BROAD.get((brand, kind)) == line
            or line_identity(f"{brand} {line}", series=True).kind == kind)


def _common_line(brand, kind, caption, model):
    """复核型号只用于在本机取已登记的上位系列，还需首答独立点明该系列。"""
    if type(model) is not str or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9 -]{0,39}", model):
        return ""
    line = _BROAD.get((brand, kind), "")
    if line:
        if not product_code(model) or not model.casefold().startswith(line.casefold() + " "):
            return ""
    else:
        seed = visual_seed(dict(brand=brand, kind=kind, model=model), kind)
        line = equipment_family(seed.name).removeprefix(brand + " ") if seed and seed.name else ""
    if not _known_line(brand, kind, line):
        return ""
    pattern = re.escape(line).replace(r"\ ", r"[\s-]*")
    return line if re.search(rf"(?<![a-z0-9]){pattern}(?![a-z])", caption, re.I | re.ASCII) else ""


def _render(brand, kind, shape, line):
    """组装短答，仅有双方均提到的外形才说出结构依据。"""
    prefix = f"从{shape}设计看，像" if shape else "看起来像"
    series = f" {line} 系列" if line else ""
    return f"{prefix}{brand}{series}{kind}{_SUFFIX}"


def detail_subject(text):
    """签发和复读都用闭集重建整句。给检索或后续任务仅返回厂商与品类，不携带结构和系列。"""
    if type(text) is not str or len(text) > 80 or not text.endswith(_SUFFIX):
        return ""
    body = text[:-len(_SUFFIX)]
    shape, sep, name = body.partition("设计看，像")
    if sep and shape.startswith("从"):
        shape = shape[1:]
    elif not sep and body.startswith("看起来像"):
        shape, name = "", body.removeprefix("看起来像")
    else:
        return ""
    if " 系列" in name:
        label, _, kind = name.partition(" 系列")
        brand, _, line = label.partition(" ")
        if not _known_line(brand, kind, line):
            return ""
    elif shape:
        brand, line = "", ""
        kind = next((key for key in _KINDS if name.endswith(key) and name.removesuffix(key) in _BRANDS), "")
        if kind:
            brand = name.removesuffix(kind)
    else:
        return ""
    if (brand not in _BRANDS or kind not in _KINDS or shape_token(kind, shape) != shape
            or _render(brand, kind, shape, line) != text):
        return ""
    return brand + kind


def common_detail(brand, kind, caption, review):
    """两路独立观察的品牌和类目一致后才允许补充共同系列和结构。缺任一项时由上层原路降级。"""
    if (not brand or not kind or type(review) is not dict or review.get("brand") != brand
            or review.get("kind") != kind or review.keys() - {"brand", "kind", "model", "shape"}):
        return ""
    shape = shape_token(kind, review.get("shape"))
    if shape and shape != caption_shape(kind, caption):
        shape = ""
    line = _common_line(brand, kind, caption, review.get("model"))
    answer = _render(brand, kind, shape, line)
    return answer if detail_subject(answer) == brand + kind else ""
