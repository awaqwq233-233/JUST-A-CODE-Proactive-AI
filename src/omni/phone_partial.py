"""同一件实物的保守外观答案。只能补充本轮已经过筛查的名词，不产生检索词和型号。"""

from dataclasses import dataclass
import json
import re
import unicodedata

from .phone_evidence import searchable
from .phone_fallback import (_UNSAFE, appearance_hint, category_answer, category_choices, competing_category,
                             hint_subject, similar_brand, valid_brand_hint, visual_hint)
from .phone_family_hint import caption_shape, common_detail
from .phone_gallery_support import BrandSupport
from .phone_labels import CUE
from .phone_products import BRANDS, TYPES, blocked_view, matches, product_kind
from .phone_target import _MULTIPLE


# 只对新增的交叉确认生效。画中画、展示品和配件不能用来推翻原先的粗分类。
_INDIRECT = re.compile(
    r"绘制|描绘|画(?:中|的是|了|着)|印[有在着]|印刷|示意|图中|图片|画报|插画|配图|照片|视频|屏幕|屏上|"
    r"配件|广告|图案|保护|纹身|仿制|外观像|类似于|分别|"
    r"底座|托盘|套|手办|盒|海报|玩具|模型|贴纸|维修|背景|前方|后方|背后|旁|第[一二三]|"
    r"\b(?:photo|picture|model|toy|repair|poster|screen|background|box)\b", re.I)


def _multiple(caption):
    """复用目标定位的多件检查，归一化数字、空白和常见繁体量词。"""
    text = "".join(unicodedata.normalize("NFKC", caption).split())
    text = text.translate(str.maketrans("兩個臺隻塊條", "两个台只块条"))
    return bool(_MULTIPLE.search(text) or re.search(r"(?:[几二两三四五六七八九十2-9]条|(?:十|\d{2,})[台款部只件种把个副块辆双条])", text))


def _subject(caption):
    """先用原有隐私、单主体及厂商检查，再要求首个短句完整地以物体类别收尾。"""
    name = hint_subject(appearance_hint(caption))
    item = product_kind(name)
    if not item or _multiple(caption) or _INDIRECT.search(caption):
        return "", ""
    first = unicodedata.normalize("NFKC", caption).partition(",")[0].rstrip("。 .")
    if not first.endswith(item):
        return "", ""
    return item, next(iter(matches(BRANDS, name)), "")


def _reviewed(review, kind):
    """只接受本机严格单厂商核对已签发的字段。只读结果，不触发第二次模型推理。"""
    if (not kind or type(review) is not dict or review.keys() - {"kind", "brand", "model", "shape"}
            or any(type(value) is not str or len(value) > 48 for value in review.values())):
        return False
    from .phone_review import product_hint
    return product_hint(json.dumps(review, ensure_ascii=False), kind, require_single_brand=True) == review


def disputed_kinds(labels, caption, review, prior):
    """无印字、无其他分类的争议图上，两路观察各指向一种实物时，不把首答当成胜者。"""
    if (not searchable(labels) or labels.brand or labels.category or labels.hint
            or labels.product.brand or labels.product.kind or labels.product.code or labels.product.family
            or labels.product.feature or getattr(labels, "category_hint", "") or type(review) is not dict):
        return ""
    other = review.get("kind")
    if type(other) is not str or other not in TYPES[0].values() or not _reviewed(review, other):
        return ""
    item = product_kind(hint_subject(appearance_hint(caption)))
    if not item or item == other or prior != visual_hint(item):
        return ""
    # 主句末尾必须直接指向一个物品。允许规范别名，后续可说明机身状态，不能借用另一个物品。
    first, _, rest = unicodedata.normalize("NFKC", caption).partition(",")
    first = first.rstrip("。 .")
    tokens = list(TYPES[1].finditer(first))
    if (len(tokens) != 1 or tokens[0].end() != len(first) or product_kind(first) != item
            or _multiple(caption) or _INDIRECT.search(first) or matches(TYPES, rest) or matches(BRANDS, rest)
            or _INDIRECT.search(rest.removeprefix("屏幕"))):
        return ""
    return category_choices(item, other)


def _gallery(labels):
    """拒绝有明确主体限制、原始机身代码、失效标签或未经独立核对的类别。"""
    if (not searchable(labels) or not category_answer(labels)
            or getattr(labels, "category_hint_source", "") not in {"siglip+search", "siglip+vision"}
            or any(x != "" for x in (labels.hint, labels.product.kind, labels.product.family,
                                     labels.product.code, labels.product.feature))
            or labels.category != "" and labels.category not in TYPES[0].values()):
        return ""
    return labels.category_hint


def model_detail(labels, caption, review, ambiguous, prior):
    """说明原答案中双方都看见的结构，或从两路一致的分类中恢复被粗分类冲突抹掉的品类。"""
    item = _gallery(labels)
    if not item or labels.category_hint_source != "siglip+search":
        return ""
    target, brand = _subject(caption)
    if not target or review is not None and not _reviewed(review, item):
        return ""
    gallery = getattr(labels, "category_hint_brand", "")
    marks = (labels.brand, labels.product.brand)
    if any(x != "" and x not in BRANDS[0].values() for x in (*marks, gallery)):
        return ""
    if any(marks):
        if (not brand or any(x and x != brand for x in (*marks, gallery))
                or review and review["brand"] != brand):
            return ""
    if prior:
        # 原答案已有厂商。两个观察还须独立说出同一结构，不能用猜测的代号反推系列或形状。
        if (target == item and not brand and review and gallery == review["brand"]
                and labels.category in ("", item) and prior == visual_hint(gallery + item)
                and review.get("shape") and caption_shape(item, caption) == review["shape"]):
            value = common_detail(gallery, item, caption, dict(review, model=""))
            if value and hint_subject(value) == hint_subject(prior):
                return value
        return ""
    if labels.category and labels.category != item and target == item:
        # 印字必须由同图短答复述。其余冲突只保留类别。
        return visual_hint((brand if any(marks) and not ambiguous else "") + item)
    if ambiguous and target != item and review and not any(marks) and labels.category in ("", item):
        return visual_hint(item)
    return ""


@dataclass(frozen=True, repr=False)
class BrandView:
    """只在本轮品牌问答中传递的受限词。既不传入检索器，也不持有图像、字幕或机型代号。"""

    kind: str
    maker: str
    checked: str
    missing: bool
    single_guess: bool


def brand_view(caption, review=None, *, prior=""):
    """把本地复核与第一观察分开。中心颜色不能说明厂商或类别，已有明确主语则保持原答。"""
    if type(caption) is not str or len(caption) > 100 or _multiple(caption):
        return None
    kind, maker = _subject(caption)
    if not kind and caption:
        # 不把未通过单主体检查的文字当成空观察。只有原来就未认出物品的泛化描述可由图库补足。
        line = unicodedata.normalize("NFKC", caption)
        if (_INDIRECT.search(line) or _UNSAFE.search(line) or blocked_view(((line,),))
                or matches(BRANDS, line) or matches(TYPES, line)):
            return None
    if review is not None and not _reviewed(review, kind):
        return None
    checked = review["brand"] if review else ""
    missing = type(prior) is str and (prior in ("", CUE)
                                     or prior.startswith("画面中央以") and valid_brand_hint(prior))
    single = bool(checked and not maker and prior == f"从外形看更像{checked}的{kind}。")
    return BrandView(kind, maker, checked, missing, single)


def brand_detail(labels, view, votes, status):
    """仅从争议或无匹配的同图证据中提炼品牌短答。输出仍须由联网品牌授权控制。"""
    item = _gallery(labels)
    if (not item or type(votes) is not BrandSupport or item != votes.kind or labels.brand
            or labels.product.brand or type(view) is not BrandView):
        return ""
    if status == "miss":
        uncertain = view.missing and view.kind in ("", item)
        disputed = (view.single_guess and view.kind == item and view.checked in votes.close
                    and not getattr(labels, "category_hint_brand", ""))
        if (votes.rivals is True and not labels.category and labels.category_hint_source == "siglip+search"
                and (uncertain or disputed)):
            return competing_category(item)
        return ""
    if status != "ambiguous" or view.kind != item:
        return ""
    if labels.category and labels.category != item:
        if labels.category_hint_source == "siglip+search":
            return competing_category(item)
        return ""
    maker = getattr(labels, "category_hint_brand", "")
    if (maker and maker == votes.stable and maker in BRANDS[0].values()
            and {view.maker, view.checked} - {""} == {maker}):
        return similar_brand(maker + item, kind=item)
    return ""
