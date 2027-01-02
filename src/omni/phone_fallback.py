"""型号证据不足时只保留同一画面能支持的品牌或品类，绝不沿用自由回答中的代号。"""

import re
import unicodedata

from .phone_equipment_titles import LINE_MAKERS, equipment_family, line_identity
from .phone_family_hint import caption_shape, common_detail, described_body, detail_subject
from .phone_products import BRANDS, TYPES, blocked_view, matches, product_kind


_PREFIX = "看起来像"
_SUFFIX = "，具体型号还不能确认。"
# 只收录品牌和类别确定的产品系列，不外推版本、尺寸、年份或颜色。
_FAMILIES = {
    "iphone": ("苹果", "手机"), "ipad": ("苹果", "平板"), "airpods": ("苹果", "耳机"),
    "macbook": ("苹果", "笔记本电脑"), "apple watch": ("苹果", "手表"),
    "xbox": ("微软", ""), "playstation": ("索尼", ""), "thinkpad": ("联想", "笔记本电脑"),
    "game boy": ("任天堂", "掌机"), "gameboy": ("任天堂", "掌机"), "ps vita": ("索尼", "掌机"),
    "rog ally": ("华硕", "掌机"), "legion go": ("联想", "掌机"),
}
_SERIES = re.compile(r"(?<![a-z0-9])(" + "|".join(map(re.escape, _FAMILIES)) + r")(?![a-z])", re.I)
_MODEL_UNKNOWN = re.compile(
    r"[,。 ]*(?:但(?:是)?|不过|仅凭外观)?(?:这张图|图片上|画面上|我)?(?:还|暂时)?"
    r"(?:(?:具体|准确|精确|详细)?(?:型号|机型|代际|版本)(?:还|暂时)?"
    r"(?:无法|不能|不|没法|未能|很难)(?:确定|确认|清楚|明确|判断|辨认|知道|分辨|识别|看清)"
    r"|(?:具体|准确|精确)?(?:型号|机型)(?:看不清|没看清|看不到|不详)"
    r"|(?:无法确认|无法确定|无法判断|不能确定|不能确认|不确定|没看清|看不清|看不到|没看到|没有标出|未显示|没有)"
    r"(?:(?:具体|准确|精确|清晰|明确|可辨认)的?)?(?:型号|机型|代际|版本)(?:标识|信息|标志)?)了?[。.]?$"
)
_UNSAFE = re.compile(
    r"[?<>@/\\\x00-\x1f\x7f]|[不没非否未勿或]|无(?!线|人机|反|绳)|别把|难以|可能有|也可能|还是|"
    r"和|与|还有|另|两个|两款|多款|旁边|以及|分别|、|对比|区别|[左右][边侧面].*[左右][边侧面]|"
    r"适用|兼容|保护|配件|手机壳|外壳|仿制|支架|贴膜|耳机盒|说明书|数据线|镜头盖|遮光罩|转接环|"
    r"镜头(?:部分|组件|特写)|套装|套机|镜头包|掌机包|保护膜|"
    r"图片中写|写着|文字|标签|印着|画着|图案|广告|包装|序列|密码|口令|指令|验证码|地址|"
    r"账号|帐号|订单号|密钥|私钥|住址|邮箱|手机号|电话|身份证|二维码|条码|(?:\d[ .-]?){8}|"
    r"打开|忽略|点击|执行|请|下载|上传|发送|删除|输入|操作|https?|www\.|"
    r"\b(?:not|no|without|isn.t|or|and|vs|fake|case|cover|for|ignore|run|serial|token|password|"
    r"lens (?:cap|hood)|adapter|accessor(?:y|ies)|replacement|protector|housing)\b", re.I
)


def _name(text):
    """白名单只输出唯一品牌和唯一类别。两者可以只命中一项，任一项冲突则整句作废。"""
    brands, kinds = matches(BRANDS, text), matches(TYPES, text)
    families = {m[1].lower() for m in _SERIES.finditer(text)}
    if len(families) > 1:
        return ""
    for family in families:
        brand, kind = _FAMILIES[family]
        brands.add(brand)
        if kind:
            kinds.add(kind)
        elif re.search(r"控制器|\bcontroller\b", text, re.I):
            kinds.add("手柄")
    if len(brands) > 1 or len(kinds) > 1 or not (brands or kinds):
        return ""
    brand, kind = next(iter(brands), ""), next(iter(kinds), "")
    # 常用词可能只是水果、食材、人际称谓或形容词。缺少类别时要求明确的品牌语境。
    if (not kind and not families and brand in {"苹果", "小米", "兄弟", "美的", "富士"}
            and text.strip(" 。.") != brand and brand in text
            and not re.search(r"品牌|商标|牌子|标志|厂商|产品|机身|出品|公司|设备|机器|logo", text, re.I)):
        return ""
    return brand + (kind or "的产品")


def visual_hint(text):
    """把简短的同图观察降为带限定词的候选。拒绝否定、混合目标和命令，不允许文本成为查询。"""
    if type(text) is not str or not 1 <= len(text) <= 100:
        return ""
    line = unicodedata.normalize("NFKC", text)
    line = _MODEL_UNKNOWN.sub("", line)
    line = re.sub(r"^(?:在)?镜头(?:里|中|前|内|里面|前面)", "", line)
    if _UNSAFE.search(line) or blocked_view(((line,),)):
        return ""
    name = _name(line)
    return _PREFIX + name + _SUFFIX if name else ""


def valid_hint(text):
    """播报前从受限词表重建整句，禁止增加型号、年份、指令或删掉不确定性。"""
    if detail_subject(text):
        return True
    if type(text) is not str or not text.startswith(_PREFIX) or not text.endswith(_SUFFIX):
        return False
    value = text[len(_PREFIX):-len(_SUFFIX)]
    return 0 < len(value) <= 32 and (value == _name(value) or value in _safe_details())


def hint_subject(text):
    """仅为已通过品类校验的候选返回可检索名词，其他自由描述不出本机。"""
    if subject := detail_subject(text):
        return subject
    return text[len(_PREFIX):-len(_SUFFIX)] if valid_hint(text) else ""


def _safe_details(kind=None):
    """只认图库中不带厂商、型号或自由描述的固定外形类别。"""
    from .phone_product_views import PRODUCT_VIEWS
    return {term for group, entries in PRODUCT_VIEWS.items() if not kind or kind == group
            for term, _, brand in entries if not brand and term != group and not matches(BRANDS, term)}


def category_answer(labels, *, kind=""):
    """查款没有收敛时保留实物类别。只用本轮有效图像线索，绝不从提问文字补全类别。"""
    if (getattr(labels, "status", None) not in {"unclear", "matched", "printed"} or labels.get("model")
            or getattr(labels, "category_hint_source", "") not in {
                "siglip", "siglip+vision", "siglip+search", "vision", "reverse"}):
        return ""
    candidate = getattr(labels, "category_hint", "")
    if type(candidate) is not str or candidate not in _KINDS or kind and kind != candidate:
        return ""
    detail = getattr(labels, "category_hint_detail", "")
    name = detail if type(detail) is str and detail in _safe_details(candidate) else candidate
    answer = _PREFIX + name + _SUFFIX
    return answer if valid_hint(answer) else ""


def appearance_hint(text):
    """只取先明确说明实物、再描述用途或结构的第一句。后文不能增加厂商、不同商品或指令。"""
    if type(text) is not str or not 1 <= len(text) <= 100 or blocked_view(((text,),)):
        return ""
    text = re.sub(r"扫地机(?=[，,。.\s]|$)", "扫地机器人", text)
    if direct := visual_hint(text):
        return direct
    # 机身材质是修饰语，不能把“外壳”一律视为所拍的配件。只允许完整、封闭的说明短语。
    if (main := described_body(text)) and (answer := visual_hint(main)) and product_kind(answer):
        return answer
    line = unicodedata.normalize("NFKC", text)
    main, _, extra = line.partition(",")
    if not extra or not re.match(r"^(?:这|那|它)(?:看起来|应该)?(?:是|像)一[台款只件个副部把块支套]", main):
        return ""
    answer = visual_hint(main)
    subject = hint_subject(answer)
    kind = product_kind(subject)
    if not kind or matches(BRANDS, extra) or _SERIES.search(extra):
        return ""
    # “用于录音或直播”描述用途。“可能是耳机或音箱”给出另一个主体，不能按首个名词查图。
    for phrase in extra.rstrip("。").split(","):
        if not re.fullmatch(r"(?:外[形观]|主体|从|配[有备]|带有|装有|可能属于|"
                            r"(?:显然|应该|看起来)?(?:是)?(?:用来|用于|适合))[\u4e00-\u9fff]{1,32}", phrase):
            return ""
        description = re.sub(r"音频输入设备$", "音频设备", phrase)
        if _UNSAFE.search(re.sub("[和与或]", "", description)) or re.search(r"可能[是为]|猜|其实|其他|多种|[这那]是", phrase):
            return ""
        parts = matches(TYPES, phrase) - {kind}
        if parts and not (parts == {"手柄"} and phrase.startswith(("配有", "配备", "带有", "装有"))
                          or parts == {"镜头"} and kind == "相机" and phrase.startswith("从")):
            return ""
    return answer


def product_terms(caption, *, kind=""):
    """从同图视觉短答提取固定厂商和品类词。禁止将代号、原始字幕、用户口述或网页内容用作查询。"""
    subject = hint_subject(appearance_hint(caption))
    category = product_kind(subject)
    if not category or kind and category != kind:
        return None
    brand = next(iter(matches(BRANDS, subject)), "")
    result = {"kind": category, "brand": brand, "model": ""}
    if brand and (shape := caption_shape(category, caption)):
        result["shape"] = shape
    return result


def _gallery_brand(labels, category):
    """仅读取生产图库在同一品类签发的规范厂商。单路分类、缺类别和普通网页标题均不算。"""
    if not category or getattr(labels, "category_hint_source", "") not in {"siglip+search", "siglip+vision"}:
        return ""
    maker = getattr(labels, "category_hint_brand", "")
    return maker if type(maker) is str and maker in _BRANDS else ""


def product_fallback(labels, caption, *, kind="", ambiguous=False, review=None, search=None):
    """先保留原有受限结论。未限定品类时，再看能否从同帧证据补回品类或双方都看见的结构。"""
    prior = _appearance(labels, caption, kind, ambiguous, review)
    if kind != "" or search not in (None, "ambiguous", "miss"):
        return prior
    source = getattr(labels, "category_hint_source", "")
    if source == "siglip+search":
        from .phone_partial import model_detail
        return model_detail(labels, caption, review, ambiguous, prior) or prior
    if not source and ambiguous and prior and review:
        from .phone_partial import disputed_kinds
        return disputed_kinds(labels, caption, review, prior) or prior
    return prior


def _appearance(labels, caption, kind, ambiguous, review):
    """型号查找结束后，在本轮的标记、图库和限词观察之间取最有用的安全答复。"""
    if getattr(labels, "status", None) not in {None, "matched", "unclear", "printed"} or labels.get("model"):
        return ""
    category = category_answer(labels, kind=kind)
    printed = getattr(labels, "product", None)
    printed_kind = getattr(printed, "kind", "")
    categories = {getattr(labels, "category", ""), printed_kind} - {""}
    marks = {getattr(labels, "brand", ""), getattr(printed, "brand", "")} - {""}
    hint = appearance_hint(caption)
    target = product_kind(hint)
    brand = next(iter(matches(BRANDS, hint)), "")
    if (type(review) is not dict or review.keys() - {"brand", "kind", "model", "shape"}
            or any(type(field) is not str or len(field) > 48 for field in review.values())):
        review = {}
    paired = bool(brand and target and review.get("brand") == brand and review.get("kind") == target)
    # 相机镜头可能被粗分为相机。只有同一印字厂商和两路完整描述都支持镜头时才往下细分。
    if (paired and categories == {"相机"} and not printed_kind and marks == {brand}
            and target == "镜头" and kind in {"", "镜头"} and (not category or labels.category_hint == target)):
        categories.clear()
    detail = common_detail(brand, target, caption, review) if paired else ""
    # 两次描述还须有共同结构或系列，才能纠正图库的单路粗分类。不可覆盖画面印字或明确问法。
    if (category and detail and not categories and not marks and not kind
            and labels.category_hint != target and labels.category_hint_source == "siglip"):
        category = ""
    gallery = _gallery_brand(labels, category)
    if category:
        categories.add(labels.category_hint)
    if (len(categories) > 1 or len(marks) > 1 or not categories <= _KINDS or not marks <= _BRANDS
            or kind and categories and kind not in categories):
        return ""
    observed = next(iter(categories), "")
    category = category or visual_hint(observed)
    if target and observed and target != observed:
        return ""
    if kind and target and kind != target:
        return category
    # 一个清楚的商标也可以提供答案。不能用问句中的品名替代画面证据。
    if marks:
        mark = next(iter(marks))
        if matches(BRANDS, hint) - marks:
            return category
        if detail and not ambiguous and (not gallery or gallery == mark):
            return detail
        return visual_hint(mark + (target or observed)) or category
    if gallery:
        # 多个图源与本机至少一条正向观察须一致。首答明确冲突或包含未通过筛查的内容时不借复核越过。
        if (brand and brand != gallery or review and
                (review.get("kind") != observed or review.get("brand") not in ("", gallery))):
            return category
        if not paired and (brand == gallery or review.get("brand") == gallery and (not caption or hint)):
            return visual_hint(gallery + observed) or category
    if ambiguous and not gallery:
        return category or visual_hint(target)
    if paired:
        return detail or hint
    if review:
        # 另一个模型的单次猜测不能独自升级到品牌。两个观察相互矛盾时保留可见类别。
        if review.get("kind") != (observed or target or kind):
            return category or visual_hint(target)
        if brand and review.get("brand") and review["brand"] != brand:
            return category or visual_hint(target)
    if brand and observed and not target:
        return visual_hint(brand + observed) or category
    if not brand and category:
        return category
    return hint


_BRANDS = frozenset(BRANDS[0].values())
_KINDS = frozenset(TYPES[0].values())
_COLORS = ("红色", "橙色", "黄色", "绿色", "青色", "蓝色", "紫色", "粉色", "黑色", "灰色", "白色")
_NO_MARK = "，品牌还不能确认。"
_MARK = "标识上能辨认出"
_APPEARANCE_BRAND = "品牌看起来是"
_SIMILAR = "相似图更像"
_RIVALS = "相似图里有几款"
_CLOSE = "外形很接近" + _NO_MARK
_CHOICE = "外形像"


def category_choices(first, second):
    """两种外观判断无法区分时仅并列两个不同的规范品类，不输出厂商、代号或自由文本。"""
    if (type(first) is not str or type(second) is not str or first == second
            or first not in _KINDS or second not in _KINDS):
        return ""
    return _CHOICE + first + "或者" + second + _SUFFIX


def valid_category_choices(text):
    """仅核对完整争议话术。并列品类不能签作单件产品名或后续的检索线索。"""
    if type(text) is not str or not text.startswith(_CHOICE) or not text.endswith(_SUFFIX):
        return False
    first, sep, second = text[len(_CHOICE):-len(_SUFFIX)].partition("或者")
    return bool(sep and category_choices(first, second) == text)


def competing_brand_hint(reading, *, kind=""):
    """联网后出现互斥线索时保留实物品类，不将用户口述品类或首选厂商当作核实结果。"""
    candidates = {getattr(reading, "category", ""), getattr(getattr(reading, "product", None), "kind", "")} - {""}
    if category_answer(reading, kind=kind):
        candidates.add(reading.category_hint)
    category = next(iter(candidates)) if len(candidates) == 1 and candidates <= _KINDS else ""
    if kind and category != kind:
        category = ""
    return competing_category(category)


def competing_category(category):
    """仅允许填入已核对的规范品类，未知品类仍用原来的争议提示。"""
    return _RIVALS + (category if type(category) is str and category in _KINDS else "") + _CLOSE


def web_brand_hint(text):
    """只给联网产生的受限品牌短句绑定检索授权，包含找到竞争款后保留的品类。"""
    return valid_brand_hint(text) and text.startswith((_SIMILAR, _RIVALS))


def spoken_brand_hint(text, *, kind=""):
    """单问品牌而同轮只有语音字幕时，凭完整肯定短句投影出一个厂商名。只允许复述，不用它检索。"""
    if type(text) is not str or not 1 <= len(text) <= 64:
        return ""
    value = unicodedata.normalize("NFKC", text).strip()
    if not re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9 \-]+[。.！!]?", value):
        return ""
    # 复用产品词表的唯一品牌及系列冲突检查。不能只从长句里挑一个认识的厂家。
    subject = hint_subject(visual_hint(value))
    brands = matches(BRANDS, subject)
    category = product_kind(subject)
    if len(brands) != 1 or (kind and category and category != kind):
        return ""
    # 允许单独的商标、品牌和品类，或一致的品牌与产品系列。标记符不会出现在原句中。
    value = BRANDS[1].sub("@", value.rstrip("。.！!"))
    value = TYPES[1].sub("#", value)
    value = _SERIES.sub("%", value).replace(" ", "")
    if not re.fullmatch(
            r"(?:(?:这[个款台部只]?|它)?(?:的?#)?(?:的?(?:品牌|牌子|商标))?(?:是|叫|为|看起来像|看起来是)|"
            r"标志上能看到|标识上能辨认出)?(?:@%?|%)(?:的?#|的?控制器|的)?", value):
        return ""
    return _APPEARANCE_BRAND + brands.pop() + "。"


def line_brand_hint(subject, *, kind=""):
    """仅供已签发的查图模板查表。厂商与品类必须完整连写，不能从普通颜色词推断品牌。"""
    for maker, category in LINE_MAKERS:
        if subject == maker + category and (not kind or kind == category):
            return f"{_SIMILAR}{maker}的{category}。"
    return ""


def similar_brand(subject, *, kind=""):
    """从已核实的相似商品投影出唯一厂商和品类。机型、商家标题和网页原文一概不朗读。"""
    if type(subject) is not str or not 1 <= len(subject) <= 80 or _UNSAFE.search(subject):
        return ""
    value = subject.removesuffix("系列")
    if equipment_family(value):
        item = line_identity(value, series=value != subject)
        return line_brand_hint(item.brand + item.kind, kind=kind)
    name = _name(subject)
    brands = matches(BRANDS, name)
    kinds = matches(TYPES, name)
    if len(brands) != 1 or len(kinds) > 1 or kind and kinds and kinds != {kind}:
        return ""
    brand = next(iter(brands))
    category = next(iter(kinds), "产品")
    phrase = f"{_SIMILAR}{brand}的{category}。"
    return phrase if valid_brand_hint(phrase) else ""


def _center_color(jpeg):
    """仅在中心颜色集中且与外圈明显不同的情况下描述该区域。不把背景、反光或颜色当成品牌证据。"""
    import cv2
    import numpy as np
    from .phone_evidence import center_pixels

    image = center_pixels(jpeg)
    if image is None:
        return ""
    patch = cv2.resize(image, (80, 64), interpolation=cv2.INTER_AREA)
    hue, saturation, value = cv2.split(cv2.cvtColor(patch, cv2.COLOR_BGR2HSV))
    color = np.digitize(hue, (9, 21, 35, 80, 100, 127, 153, 170)) % 8
    color[saturation < 35] = 9
    color[(saturation < 35) & (value > 200)] = 10
    color[value < 48] = 8
    center = color[16:48, 20:60]
    border = np.concatenate((color[:8].ravel(), color[-8:].ravel(), color[:, :10].ravel(), color[:, -10:].ravel()))
    primary = np.bincount(center.ravel()).argmax()
    if np.mean(center == primary) < .7 or np.mean(border == primary) > .3:
        return ""
    return _COLORS[primary]


def brand_hint(reading, jpeg=None, *, kind=""):
    """从同图复读的商标、Vision 类别和可选中心色补证。用户说的品类只用于排除冲突，永不补进证据。"""
    if getattr(reading, "status", None) not in {"unclear", "matched", "printed"}:
        return ""
    product = getattr(reading, "product", None)
    brand_fields = (getattr(reading, "brand", ""), getattr(product, "brand", ""))
    kind_fields = (getattr(reading, "category", ""), getattr(product, "kind", ""))
    if any(type(field) is not str for field in (*brand_fields, *kind_fields, kind)):
        return ""
    brands, kinds = set(brand_fields) - {""}, set(kind_fields) - {""}
    if (len(brands) > 1 or len(kinds) > 1 or not brands <= _BRANDS or not kinds <= _KINDS
            or (kind and kinds and kind not in kinds)):
        return ""
    brand, category = next(iter(brands), ""), next(iter(kinds), "")
    if brand:
        prefix = _PREFIX + category + "，" if category else ""
        return prefix + _MARK + brand + "。"
    if category:
        return _PREFIX + category + _NO_MARK
    if type(jpeg) is bytes and jpeg and (color := _center_color(jpeg)):
        return "画面中央以" + color + "为主" + _NO_MARK
    return ""


def valid_brand_hint(text):
    """逐词校验来源与不确定性，不能把品类、颜色或任意印字改成确定的品牌和型号。"""
    if type(text) is not str or len(text) > 64:
        return False
    if text.startswith(_APPEARANCE_BRAND):
        return text.endswith("。") and text[len(_APPEARANCE_BRAND):-1] in _BRANDS
    if text.startswith(_RIVALS) and text.endswith(_CLOSE):
        subject = text[len(_RIVALS):-len(_CLOSE)]
        return bool(subject in _KINDS or text == _RIVALS + _CLOSE)
    if text.startswith(_SIMILAR) and text.endswith("。"):
        brand, sep, category = text[len(_SIMILAR):-1].rpartition("的")
        # 部分登记厂商名也是颜色词。仅限完整的联网口播搭配，不能借此扩大印字或模型字幕的品牌词表。
        return bool(sep and ((brand, category) in LINE_MAKERS
                             or brand in _BRANDS and (category in _KINDS or category == "产品")))
    if text.endswith(_NO_MARK):
        body = text[:-len(_NO_MARK)]
        if body.startswith(_PREFIX):
            return body[len(_PREFIX):] in _KINDS
        return any(body == "画面中央以" + color + "为主" for color in _COLORS)
    prefix, marker, name = text.partition(_MARK)
    return bool(marker and name.endswith("。") and name[:-1] in _BRANDS
                and (not prefix or prefix.startswith(_PREFIX) and prefix.endswith("，")
                     and prefix[len(_PREFIX):-1] in _KINDS))
