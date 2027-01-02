"""两种手机语音共用的免费网页核对。必应只收受限产品词，候选图在本机比对。"""

import asyncio
from collections import defaultdict
from copy import copy
from functools import partial
import re

from src.tools.web_search import BING_HOSTS, SearchCancelled, SearchError, WebSearchClient
from . import phone_labels
from .phone_catalog import series_message
from .phone_evidence import Evidence, center_pixels, first_read, mentions, product_source
from .phone_match import article_signature
from .phone_product_views import PRODUCT_VIEWS
from .phone_products import BRANDS, FEATURES, TYPES, Product, matches, title_codes
from .phone_similarity import lookup_photo

WEB_CONSENT = ("语音问型号、问“这是什么手柄”等具体产品或在测试工具中查型号时，若本机没有可靠型号，向必应发送"
               "受限的品类、候选产品词或机身代号，取回公开缩略图在 Mac 上比对。"
               "同问部件材质时，可读取原厂公开资料，在本机按候选型号核对。"
               "识别可能有误，请避开私密标识。不向必应上传图片、语音或对话。此检索免费，百炼语音另计。")
REVERSE_CONSENT = ("语音问型号或在测试工具中查型号时，若本机没有可靠型号，会把开口时或点击测试时一张照片的中央区域"
                   "去除元数据后发给百度识图，还会向必应发送受限产品词或机身代号，在 Mac 比对公开缩略图。"
                   "同问部件材质时，可读取原厂公开资料，在本机按候选型号核对。"
                   "百度不可用时仍可用必应核对。照片可能含旁人或私人物品，请避开私密内容。"
                   "不向搜索引擎发送语音或对话。识别可能有误，百炼语音另计。")
_UNSUITABLE = re.compile(r"对比|区别|通用|适配|电池盖|更换|外壳|贴膜|耳垫|平替|仿制|同款|保护|"
                         r"忽略|指令|执行|下载|密码|序列号|验证码|点击|打开|预测|传闻|爆料|渲染图|概念图|[\x00-\x1f<>]|"
                         r"\b(?:vs|versus|fake|skin|pad|strap|ignore|execute|token|serial|password|"
                         r"rumou?rs?|leaks?)\b", re.I)


def web_search_note(stats):
    """仅汇总调用和匹配次数，不输出查询词、代号、来源地址或语音。"""
    hits = sum(stats.get("phone_web_" + kind, 0) for kind in (
        "model", "series", "appearance", "photo", "photo_series", "photo_options", "photo_brand"))
    reverse = stats.get("phone_reverse_attempts", 0)
    detail = (f"百度识图尝试 {reverse} 次，有结果 {stats.get('phone_reverse_ok', 0)} 次，"
              f"需验证 {stats.get('phone_reverse_blocked', 0)} 次，缺组件 {stats.get('phone_reverse_missing', 0)} 次，"
              if reverse else "")
    return (f"[免费网页搜索] {detail}必应查询 {stats.get('phone_web_queries', 0)} 次，"
            f"比对 {stats.get('phone_web_compared', 0)} 张公开图片，"
            f"匹配 {hits} 次，网络或接口异常 {stats.get('phone_web_error', 0)} 次。网页核对未调用付费图搜图。")


def _corroborated(rows, vocabulary):
    """只补充至少两个站点均提及、且没有相反标注的品牌或品类。"""
    votes = defaultdict(set)
    for host, title in rows:
        for value in matches(vocabulary, title):
            votes[value].add(host)
    if len(votes) == 1:
        word, sites = next(iter(votes.items()))
        if len(sites) >= 2:
            return word
    return ""


def _spoken_product(brand, kind, code):
    """先报品类，再单独读代号，避免短数字和紧邻的汉字连读。"""
    return f"{brand}{kind}，型号{code}" if kind else f"{brand}{code}"


def _matching_titles(product, results):
    """拒绝配件、指令、比较页和混淆品牌。只使用标题，不读取摘要或打开网页。"""
    articles = set()
    for item in results:
        source = product_source(item)
        if not source:
            continue
        host, title = source
        if _UNSUITABLE.search(title):
            continue
        brands = matches(BRANDS, title)
        kinds = matches(TYPES, title)
        if len(brands) > 1 or (product.brand and brands and brands != {product.brand}):
            continue
        if product.kind and kinds and kinds != {product.kind}:
            continue
        if product.code:
            # 标签可能省略英文前缀与数字之间的横线，保留所有数字与版本尾码。
            code = re.sub(r"^([A-Z]{1,4})(?=\d)", r"\1-", product.code)
            if not mentions(code, title):
                continue
        elif product.family:
            if product.brand not in brands or not mentions(product.family, title, series=True):
                continue
        elif (product.brand not in brands or product.kind not in kinds
              or product.feature not in matches(FEATURES, title)):
            continue
        signature = article_signature(title)
        if signature:
            if signature in articles:
                continue
            articles.add(signature)
        yield host, title


def verify_titles(product: Product, results):
    """机身代号、系列和纯外观各用独立证据门槛。网页不能把系列猜成某个版本。"""
    if not product.queries():
        return "", "miss"
    rows = list(_matching_titles(product, results))
    if len({host for host, _ in rows}) < 2:
        return "", "miss"
    if product.code:
        known_brands = set().union(*(matches(BRANDS, title) for _, title in rows))
        known_kinds = set().union(*(matches(TYPES, title) for _, title in rows))
        if (product.brand and product.brand not in known_brands) or len(known_kinds) > 1 or len(known_brands) > 1:
            return "", "miss"
        brand = product.brand or _corroborated(rows, BRANDS)
        kind = product.kind or _corroborated(rows, TYPES)
        # 不同物品可以共用短代号，存在明显歧义时只保留画面原读数。
        if not (brand or kind or " " in product.code):
            return "", "miss"
        return _spoken_product(brand, kind, product.code), "model"
    if product.family:
        return f"{product.brand}{product.family}", "series"
    votes = defaultdict(set)
    for host, title in rows:
        for code in title_codes(title):
            if mentions(code, title):
                votes[code].add(host)
    if len(votes) != 1:
        return "", "miss"
    code, sites = next(iter(votes.items()))
    if len(sites) < 2:
        return "", "miss"
    return _spoken_product(product.brand, product.kind, code), "appearance"


async def lookup_product(product: Product, count, cancelled, *, client=None):
    """最多两个有界候选列表，首选国内入口。每次只传一次规范化的关键词，不合并薄弱来源。"""
    queries = product.queries()
    if not queries or cancelled():
        return "", "skipped"
    client = client or WebSearchClient()
    count(phone_web_queries=1)
    got_results = False
    for host, query in zip(BING_HOSTS, queries):
        if cancelled():
            return "", "cancelled"
        try:
            count(phone_web_attempts=1)
            results = await client.rss_results(query, host, seconds=4, should_stop=cancelled, titles_only=True)
        except SearchCancelled:
            return "", "cancelled"
        except (SearchError, OSError, TimeoutError, ValueError):
            continue
        if cancelled():
            return "", "cancelled"
        got_results = True
        value, kind = await asyncio.to_thread(verify_titles, product, results)
        if value:
            return value, kind
    return "", "miss" if got_results else "error"


def _answer(initial, fields, product, value, kind):
    """所有可朗读内容由白名单产品词和本机固定句式组成，失败时保留可信印字与配色。"""
    if value:
        if kind == "photo_options":
            if "或" not in value:
                text = f"相似图指向{value}，只找到这一代的对照图，代际还不能确认。"
            elif value.startswith("iPhone "):
                detail = "代际和大小还分不清" if value.endswith("系列") else "两代外形接近，代际还分不清"
                text = f"相似图指向{value}，{detail}。"
            else:
                text = f"相似图指向{value}，这两款还分不清。"
        elif kind == "photo_brand":
            text = f"相似图指向{value}，具体型号还不能确认。"
        elif kind == "photo_series":
            text = series_message(value)
        elif kind == "series":
            text = f"网页资料指向{value}系列，具体型号还不能确认。"
        elif kind == "appearance":
            text = f"搜到的相似款是{value}，仅凭外形还不能确认。"
        else:
            text = f"搜到的相似款是{value}。"
    elif initial.text != phone_labels.CUE:
        return Evidence(initial.text, initial.labels, kind)
    elif product.code or (product.brand and product.family):
        text = f"画面上读到{product.brand}{product.code or product.family}，还不能确认型号。"
    else:
        text = phone_labels.WEB_FAILED if kind == "error" else phone_labels.SEARCH_MISS
    if value and "finish" in fields:
        text += (phone_labels.label_answer(("finish",), initial.labels)
                 if initial.labels.get("finish") else "看不清配色。")
    return Evidence(text, initial.labels, kind)


def _with_category(initial, hint):
    """线索只附在本轮读数副本的属性中，禁止混入已读标签、固定口播、日志或下一次检索。"""
    if type(hint) is not tuple or len(hint) not in (3, 4) or any(type(item) is not str for item in hint):
        return initial
    kind, detail, source = hint[:3]
    if (not isinstance(initial.labels, phone_labels.LabelReading) or kind not in TYPES[0].values()
            or source not in {"siglip", "siglip+vision", "siglip+search", "vision", "reverse"}):
        return initial
    valid = {term for term, _, brand in PRODUCT_VIEWS.get(kind, ()) if not brand and term != kind}
    labels = copy(initial.labels)
    labels.category_hint = kind
    labels.category_hint_detail = detail if detail in valid else ""
    labels.category_hint_source = source
    labels.category_hint_brand = (hint[3] if len(hint) == 4 and source in {"siglip+search", "siglip+vision"}
                                  and hint[3] in BRANDS[0].values() else "")
    return Evidence(initial.text, labels, initial.search)


async def identify_local(fields, jpeg, enabled, count, cancelled, progress, *, describe=None, reader=None, client=None,
                         kind_hint="", reverse=False, visual_hint=None, reference_hint=None, on_brand_support=None):
    """隐私筛查通过后，无字照片直接做视觉检索。已确认的机身代号保留原网页核对能力。"""
    if reader is None:
        reader = phone_labels.read_labels
        if enabled is True and "model" in fields:
            reader = partial(reader, web_products=True)
    initial = await first_read(fields, jpeg, count, cancelled, reader)
    if enabled is not True or not initial.needs_model(fields) or cancelled():
        return initial
    labels = initial.labels
    printed = labels.product
    if await asyncio.to_thread(center_pixels, jpeg) is None or cancelled():
        count(phone_web_skipped=1)
        return initial
    handle = asyncio.get_running_loop().call_later(1.5, progress)
    hints = []
    try:
        product = printed
        if (reverse is not True and printed.brand and not product.queries()
                and not (kind_hint or labels.category or printed.kind) and describe is not None):
            caption = await describe()
            if cancelled():
                return initial
            product = printed.with_caption(caption) or printed
        if reverse is not True and product.queries():
            value, kind = await lookup_product(product, count, cancelled, client=client)
        else:
            callback = visual_hint if initial.text == phone_labels.CUE and not printed.code else None

            def checked_reference():
                """同帧印字和已点名的品类可否决参考款，不能把原始视觉首猜当作单厂商复核。"""
                if not callback or not callable(reference_hint) or printed.family or cancelled():
                    return None
                clue = reference_hint()
                if (type(clue) is dict and all(not maker or maker == clue.get("brand")
                                                for maker in (labels.brand, printed.brand))
                        and all(not kind or kind == clue.get("kind")
                                for kind in (kind_hint, labels.category, printed.kind))):
                    return clue
                return None

            value, kind = await lookup_photo(jpeg, kind_hint or printed.kind, labels.category, count, cancelled,
                                             client=client, reverse=reverse is True, on_hint=hints.append,
                                             visual_hint=callback, reference_hint=checked_reference if reference_hint else None,
                                             on_brand_support=on_brand_support)
    finally:
        handle.cancel()
    if cancelled() or kind == "cancelled":
        return initial
    if reverse is True and value and printed.code and not mentions(printed.code, value):
        count(phone_web_conflict=1)
        return Evidence(initial.text, labels, "conflict")
    count(**{"phone_web_" + kind: 1})
    if not value and hints and not printed.code and initial.text == phone_labels.CUE:
        initial = _with_category(initial, hints[-1])
    if kind == "skipped":
        return initial
    return _answer(initial, fields, printed, value, kind)
