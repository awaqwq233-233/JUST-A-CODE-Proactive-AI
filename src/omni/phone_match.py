"""合并以图搜图的独立出处、公开缩略图近邻与本机布局。任何一行搜索摘要都不能独自决定型号。"""

from collections import defaultdict
from dataclasses import dataclass, field
from hashlib import sha256
from itertools import combinations
import math
import re

from src.tools.web_search import bing_thumbnail_id
from .phone_catalog import catalog_item, model_family
from .phone_equipment_titles import CatalogItem, equipment_family, line_identity
from .phone_evidence import product_source
from .phone_handset import pro_family
from .phone_product_shapes import shape_query
from .phone_products import BRANDS, matches, product_code
from .phone_series import broad_series

_FINISH = r"(?:冰川蓝|冰蓝|浅蓝|天蓝|深蓝|藏蓝|酒红|樱桃红|[红黄橙绿青蓝紫灰白银金黑])色?"
_FINISH_PAIR = re.compile(rf"{_FINISH}\s*[和与、]\s*{_FINISH}\s*(?:对比|比较)")
_SPECULATION = re.compile(r"爆料|猜测|传闻|预测|疑似|试产|网传|或将|有望|rumou?r|leak", re.I)


def article_signature(title):
    """用本轮摘要指纹合并图库和反搜中的同文转载，不保留网页内容。"""
    main = re.split(r"(?:\s+-\s+|[_|])", title.casefold(), maxsplit=1)[0]
    text = re.sub(r"[\W_]+", "", main)
    return sha256(text.encode()).digest() if len(text) >= 16 else b""


@dataclass(frozen=True, repr=False)
class Sources:
    """只保留已规范的候选及站点，不向下一轮、提示词或统计传递标题。"""

    hint: str = ""
    rows: tuple = ()
    products: tuple = ()
    suggestion: CatalogItem = CatalogItem()
    categories: tuple = ()
    articles: tuple = ()
    # 逐条关联。不能把同域不同文章的厂商、型号、指纹拼接成一条来源。
    signed_products: tuple = field(default=(), compare=False)

    def inferred_kind(self):
        """本机没有合适图库时，须由反搜摘要和产品来源共同支持同一品牌、品类。"""
        identity = self.suggestion.brand, self.suggestion.kind
        if not all(identity):
            return ""
        stated = {(brand, kind) for brand, kind, _ in self.categories}
        return self.suggestion.kind if stated == {identity} else ""

    def equipment_query(self, pages, kind):
        """摘要只能挑选另一条公开标题中实际出现的候选，不能单独生成查询或定论。"""
        if not kind or kind in {"手机", "手柄"}:
            return ""
        if not self.hint:
            # 空型号的通用图不应与空摘要相等，更不能把图库里碰巧出现的厂商当作摘要线索。
            return CatalogItem("", self.suggestion.brand, kind).lookup() if self.suggestion.kind == kind else ""
        items = {item for item in self.products if item.name == self.hint}
        items.update(CatalogItem(row.model, row.brand, kind) for page in pages for row in page or ()
                     if row.model == self.hint)
        branded = {item for item in items if item.brand}
        if not branded and self.suggestion.kind == kind:
            # 未获另一出处支持时只许补通用的品牌品类词，绝不能把引擎猜测的代号发出去。
            return CatalogItem("", self.suggestion.brand, kind).lookup()
        if len(branded) != 1:
            return ""
        item, = branded
        if self.suggestion.brand and item.brand != self.suggestion.brand:
            return ""
        if item.kind != kind:
            return ""
        return item.lookup() or CatalogItem("", item.brand, kind).lookup()


def verify_sources(summary, rows, kind):
    """区分搜索引擎猜测和独立网页，同站重复、无来源卡片、同文转载不能充当多站。"""
    guess = (catalog_item(summary, kind, infer=True)
             if isinstance(summary, str) and len(summary) <= 96 and not _SPECULATION.search(summary) else CatalogItem())
    if not isinstance(rows, (list, tuple)) or len(rows) > 48:
        return Sources(guess.name, suggestion=guess)
    result, products, categories, articles, signed, used = [], [], [], [], [], set()
    for row in rows:
        source = product_source(row)
        if not source:
            continue
        site, title = source
        # 只讨论一个规范产品的同机型颜色对照，不能用型号间的对比、爆料和机壳顶替实机。
        title = _FINISH_PAIR.sub("配色", title)
        signature = article_signature(title)
        key = signature or re.sub(r"[\W_]+", "", title.casefold())
        if key in used or _SPECULATION.search(title):
            continue
        item = catalog_item(title, kind, infer=True)
        if not item.kind and not item.name and re.search(r"拆解|拆机", title):
            # 拆机文章可以佐证物品的大类，不能拿零件图去说明设备的确切版本。
            general = catalog_item(re.sub(r"拆解|拆机", "", title), kind, infer=True)
            item = CatalogItem("", general.brand, general.kind)
        if item.name or item.kind and item.brand:
            used.add(key)
        if item.kind and item.brand:
            categories.append((item.brand, item.kind, site))
        if item.kind and signature:
            articles.append((signature, site))
        if item.name:
            result.append((item.name, site))
            if item.brand or item.kind:
                products.append(item)
            if item.brand and item.kind and signature:
                signed.append((item, site, signature))
    return Sources(guess.name, tuple(result), tuple(products), guess, tuple(categories), tuple(articles), tuple(signed))


def _brand_in_gallery(brand, pages):
    """至少两个不同站点、不同文章和不同缩略图编号才为新厂商腾出已有图集，不能据此口述。"""
    references = []
    for page in pages:
        for row in page or ():
            if row.brand != brand or not row.site or not row.signature:
                continue
            if not (image := bing_thumbnail_id(row.url)):
                continue
            if any(row.site != site and row.signature != article and image != key for site, article, key in references):
                return True
            references.append((row.site, row.signature, image))
    return False


def _only_neutral_page(queries, pages):
    """当原定的第三页是唯一不指定厂商的图库时，保留对照样本。"""
    return (len(queries) >= 3 and not matches(BRANDS, queries[2])
            and not any(page and not matches(BRANDS, term) for term, page in zip(queries[:2], pages)))


def confirmed_query(seed, queries, pages, sources):
    """从同帧公开记录重建精确词，只用于补查一页。相同代号有不同品牌或品类时不替换。"""
    if (not seed or not seed.name or not seed.brand or not seed.kind or seed.kind in {"手柄", "手机"}
            or _only_neutral_page(queries, pages)):
        return ""
    found = None
    if sources:
        if (sources.hint and sources.hint != seed.name
                or sources.suggestion.brand and sources.suggestion.brand != seed.brand
                or sources.suggestion.kind and sources.suggestion.kind != seed.kind
                or any((b, k) != (seed.brand, seed.kind) for b, k, _ in sources.categories)
                or any(p.name == seed.name and p.brand and p != seed for p in sources.products)):
            return ""
        found = next((p for p, site, signature in sources.signed_products if p == seed and site and signature), None)
    for page in pages:
        for row in page or ():
            if row.model != seed.name or not row.brand or not row.site:
                continue
            if row.brand != seed.brand:
                return ""
            if row.signature and bing_thumbnail_id(row.url):
                found = CatalogItem(row.model, row.brand, seed.kind)
    return found.signed_lookup() if found else ""


def visual_refinement(seed, queries, pages, sources):
    """本机线索只能选已有的公开商品或受限厂商品类词。反搜与网页版意见冲突时不改搜索。"""
    if not seed or not seed.brand or seed.kind in {"手柄", "手机"}:
        return ""
    if sources and (sources.suggestion.brand and sources.suggestion.brand != seed.brand
                    or sources.hint and sources.hint != seed.name):
        return ""
    # 两张带厂商的图集不能检验本机猜的厂商是否正确。保留唯一可用的不带牌子检索页。
    if _only_neutral_page(queries, pages):
        return ""
    if seed.name:
        public = [CatalogItem(row.model, row.brand, seed.kind) for page in pages for row in page or ()
                  if row.model == seed.name and row.site and row.brand]
        if sources:
            public.extend(item for item in sources.products if item.name == seed.name and item.brand)
        if public and set(public) == {seed}:
            # 严格从已规范化的网页候选重建请求，无任何来自回调的自由字符串。
            if query := public[0].lookup():
                return query
    # 未经网页复核的型号不能外发。原有第三页只是普通图库时，优先寻找同结构的商品。
    if len(queries) == 3 and seed.shape and not (sources and (sources.hint or sources.rows)):
        if query := shape_query(seed.kind, seed.brand, seed.shape):
            return query
    makers = [matches(BRANDS, query) for query in queries]
    if any(seed.brand in group for group in makers):
        return ""
    # 没有型号或结构证据的猜测可用空位或重复厂商页，不能凭单篇标题挤掉原有竞争厂商。
    if len(makers) >= 3 and makers[2] - makers[0] - makers[1] and not _brand_in_gallery(seed.brand, pages):
        return ""
    return CatalogItem("", seed.brand, seed.kind).lookup()


def _similar(pairs, minimum=.75):
    """清除无效分数，跨站弱证据沿用保守的第二近邻下限。"""
    return [(row, score) for row, score in pairs
            if type(score) in (float, int) and math.isfinite(score) and minimum <= score <= 1.001]


_KNOWN_MAKERS = frozenset(BRANDS[0].values())
_PAD_MAKERS = {
    "Xbox 360": "微软", "Xbox Wireless Controller": "微软", "Xbox Elite Series 2": "微软",
    "Sony DualSense": "索尼", "Sony DualSense Edge": "索尼", "Sony DualShock 4": "索尼",
    "Nintendo Switch Pro": "任天堂", "Nintendo Switch 2 Pro": "任天堂",
    **{f"罗技 F{n} 手柄": "罗技" for n in (310, 510, 710)},
}


def _publisher(name, kind, brand=""):
    """只从登记的整机规范名和设备厂商字段取值，不能通过匹配标题子串推断品牌。"""
    if type(name) is not str or type(brand) is not str:
        return ""
    if kind == "手柄":
        owner = _PAD_MAKERS.get(name, "")
    elif kind == "手机":
        first = name.partition(" ")[0]
        owner = {"iPhone": "苹果", "Galaxy": "三星", "Redmi": "小米"}.get(first, first)
        if not name or not first or catalog_item(name, kind).name != name:
            return ""
    else:
        owner = brand
    return owner if owner in _KNOWN_MAKERS and brand in ("", owner) else ""


def corroborated_maker(photo, pairs, sources):
    """仅为同帧二次核对保留一个厂商。至少两站、两篇、两幅独立近图，检索词和补查不能投票。"""
    kind = photo.kind
    if not kind or getattr(photo, "vector", None) is None:
        return ""
    articles, choices, peaks = dict(sources.articles), [], {}
    for row, score in _similar(pairs):
        maker = _publisher(row.model, kind, row.brand)
        peaks[maker] = max(peaks.get(maker, 0), score)
        signature = getattr(row, "maker_article", b"") if kind in {"手机", "手柄"} else row.signature
        image = bing_thumbnail_id(row.url)
        if (not maker or not row.site or row.targeted or not image
                or type(signature) is not bytes or len(signature) != 32):
            continue
        choices.append((maker, score, row.site, articles.get(signature, row.site), signature, image))
    if not choices:
        return ""
    winner = max(peaks, key=peaks.get)
    best = peaks[winner]
    if not winner or best < .80 or any(value + .025 >= best for key, value in peaks.items() if key != winner):
        return ""
    # 不能让同图或同文转载借反搜域名重复计票，不能以定向第三页抬高独立证据的上限。
    votes = [item for item in choices if item[0] == winner and item[1] >= max(.75, best - .075)]
    if not any(max(a[1], b[1]) >= .80 and all(x != y for x, y in zip(a[2:], b[2:]))
               for a, b in combinations(votes, 2)):
        return ""
    if any(brand != winner or category != kind for brand, category, _ in sources.categories):
        return ""
    for item in (sources.suggestion, *sources.products):
        if item.kind and item.kind != kind or item.brand and item.brand != winner:
            return ""
    if kind in {"手机", "手柄"}:
        names = [sources.hint, *(name for name, _ in sources.rows)]
        if any(name and _publisher(name, kind) != winner for name in names):
            return ""
    return winner


def _bar_choices(bar, leaders, best, editions):
    """尺寸和两个代际各有多站支持时只列相近两款。不能区分时保留有依据的系列范围。"""
    ranked = sorted(leaders, key=lambda name: (-best[name], name))
    if len(ranked) == 2:
        suffix = " Max" if bar.edition == "Pro Max" else ""
        models = [family + suffix for family in ranked]
        if bar.edition and all(len(editions[model]) >= 2 for model in models):
            return "或".join(models), "photo_options"
        return "或".join(family + "系列" for family in ranked), "photo_options"
    return "iPhone Pro", "photo_series"


def _bar_match(bar, pairs, sources, fallback):
    """先看相机台、配色与跨站图片能否锁定代际，再用间距核对版本，不抄摘要里的 Max。"""
    sites, shades, direct, strong = (defaultdict(set) for _ in range(4))
    moderate = set()
    best, editions = {}, defaultdict(set)
    for row, score in pairs:
        family = pro_family(row.model)
        if not family:
            continue
        sites[family].add(row.site)
        if score >= .84:
            strong[family].add(row.site)
        if score >= .80:
            moderate.add(row.site)
        editions[row.model].add(row.site)
        best[family] = max(best.get(family, 0), score)
        if bar.tone and row.tone == bar.tone:
            shades[family].add(row.site)
    for name, site in sources.rows:
        if family := pro_family(name):
            direct[family].add(site)
            editions[name].add(site)
    supported = {family for family in direct if len(direct[family]) >= 2}
    peak = max(best.values(), default=0)
    # 强近邻仍需 .84。对几乎同分且配色或反搜有两站佐证的竞争款保留比较，避免轻微旋转翻转结论。
    leaders = {name for name in sites if len(sites[name]) >= 2 and (
        best[name] >= .84 or (peak >= .84 and best[name] + .035 >= peak
                              and (len(shades[name]) >= 2 or name in supported)))}
    colored = {name for name in leaders if bar.tone not in ("银", "黑") and len(shades[name]) >= 2
               and best[name] + .035 >= peak}
    # 没有强近邻时也须有两个独立反搜图源。任何单个搜索引擎的首条猜测都不算出处。
    if len(supported) == 1:
        family, = supported
        if (leaders and family not in leaders) or (colored and family not in colored):
            return "", "ambiguous"
    else:
        # 银白、黑色有多代同色，不能靠它们单独消除冲突。明显不同的机身色也需跨域图片证据。
        if len(colored) == 1 and not supported:
            family, = colored
        elif len(leaders) == 1 and not supported:
            family, = leaders
            # 出处较少的竞争款反而最像时，图库的收录数量不足以证明另一个代际。
            if best[family] < peak:
                return _bar_choices(bar, leaders, best, editions)
        elif (len(leaders) > 1 and not supported
              and (min(best[name] for name in leaders) + .035 >= peak
                   or bar.tone in {"", "银", "黑"} and any(len(strong[name]) >= 3 for name in leaders))):
            return _bar_choices(bar, leaders, best, editions)
        elif not supported and not leaders and bar.edition and len(moderate) >= 3:
            # 仅凭镜头间距和三站中等相似的实物无法确定代际，但可说明共同的系列。
            return "iPhone Pro", "photo_series"
        else:
            return ("", "ambiguous") if leaders or supported else ("", fallback if fallback == "error" else "miss")
    edition = bar.edition
    model = family + (" Max" if edition == "Pro Max" else "")
    if bar.tone in {"", "银", "黑"} and len(best) == 1 and not supported:
        # 同色同壳的多代产品，只有一代进入图库时不能把收录数量视为排除其他代的证据。
        nearest = model if edition and len(editions[model]) >= 2 else family + "系列"
        return nearest, "photo_options"
    if edition and len(editions[model]) >= 2:
        return model, "photo"
    return family, "photo_series"


def _brand_match(photo, sources, pairs, articles):
    """型号不确定时尝试回答品牌。需要跨站佐证，或反搜、离线外观和强近邻三方一致。"""
    brand = sources.suggestion.brand
    if not photo.kind or sources.suggestion.kind not in {"", photo.kind}:
        return ""
    claims = {(maker, kind) for maker, kind, _ in sources.categories}
    if not brand:
        # 搜索摘要不认识物品时，仅在跨站同品牌强近邻上恢复厂商。图库检索词不算证据。
        leaders = {row.brand for row, score in pairs if row.brand and score >= .84}
        best = max((score for _, score in pairs), default=0)
        if not leaders and best >= .80 and photo.queries:
            # 纯本机比图时，三站以上一致的厂商、不同型号和本机外形可以共同支撑较粗的品牌答案。
            local = matches(BRANDS, photo.queries[0])
            owners = {row.brand for row, _ in pairs if row.brand}
            sites = {articles.get(row.signature, row.site) for row, _ in pairs if row.brand}
            models = {row.model for row, _ in pairs if row.brand and row.model}
            if len(local) == 1 and local == owners and len(sites) >= 3 and len(models) >= 2 and not claims:
                return next(iter(local)) + photo.kind
        if len(leaders) != 1 or best < .88:
            return ""
        brand, = leaders
    if claims - {(brand, photo.kind)}:
        return ""
    direct = {site for _, _, site in sources.categories}
    near = {articles.get(row.signature, row.site) for row, score in pairs
            if row.brand == brand and score >= .84}
    strong = max((score for row, score in pairs if row.brand == brand), default=0)
    rival = max((score for row, score in pairs if row.brand and row.brand != brand), default=0)
    if rival >= .84 and (rival > strong or rival + .035 >= strong and len(direct) < 2):
        return ""
    local = matches(BRANDS, photo.queries[0]) if photo.queries else set()
    if len(direct | near) >= 2 or (near and sources.suggestion.brand == brand
                                   and local == {brand} and strong >= .88):
        return brand + photo.kind
    # 外形不足以判定版本时，要求反搜摘要、品牌标题和不同站点的多张同品牌实物共同支持。
    related = {articles.get(row.signature, row.site) for row, _ in pairs if row.brand == brand}
    other = {articles.get(row.signature, row.site) for row, _ in pairs if row.brand and row.brand != brand}
    if (sources.suggestion.brand == brand and direct and strong > rival
            and len(related) >= len(other) + 2 and len(related | direct) >= 3):
        return brand + photo.kind
    return ""


def _competing_brands(photo, pairs, sources):
    """多品牌图库的前两张来自不同站、同款同牌，且明显领先其他品牌时只说品牌品类。"""
    if not photo.kind or sources.suggestion.brand or sources.categories or sources.hint:
        return ""
    queried = set().union(*(matches(BRANDS, query) for query in photo.queries))
    if len(queried) < 2:
        return ""
    ranked = sorted(_similar(pairs, minimum=.69), key=lambda pair: -pair[1])
    if len(ranked) < 2 or ranked[0][1] < .75:
        return ""
    first, best = ranked[0]
    if not first.model or first.brand not in queried:
        return ""
    sites = set()
    for row, score in ranked:
        if row.model == first.model and row.brand == first.brand:
            sites.add(row.site)
        elif len(sites) < 2 or score + .07 >= best or row.model == first.model:
            return ""
    return first.brand + photo.kind if len(sites) >= 2 else ""


def _series_from_views(pairs, sources, articles):
    """多家近邻给出多个不同版本但同属一条产品线时保留系列，不能让单张高分决定版本。"""
    if not any(score >= .84 and row.model for row, score in pairs):
        return ""
    near = [row for row, score in pairs if score >= .80]
    sites = {articles.get(row.signature, row.site) for row in near if row.site}
    if len(sites) < 3 or len({row.model for row in near if row.model}) < 3:
        return ""
    makers = {row.brand for row in near} | {maker for maker, _, _ in sources.categories}
    families = {model_family(row.model) for row in near}
    families.update(model_family(name) for name, _ in sources.rows)
    if sources.suggestion.brand:
        makers.add(sources.suggestion.brand)
    if sources.hint:
        families.add(model_family(sources.hint))
    if len(makers) == 1 and "" not in makers and len(families) == 1:
        return next(iter(families))
    return ""


def _separate_versions(cells, count):
    """不同版本必须能分别落在不同主域上。一篇集中盘点加几篇同款转载不算多方佐证。"""
    if len({site for site, _ in cells}) < count:
        return False
    return any(len({site for site, _ in group}) == len({model for _, model in group}) == count
               for group in combinations(cells, count))


def _shared_line(photo, result, pairs, sources):
    """多代近邻只补充已登记的产品线。只写厂商的图不能充当版本，裸码相同的前缀也不能推断系列。"""
    value, status = result
    if (status not in {"photo_brand", "miss", "ambiguous"} or not photo.kind or getattr(photo, "vector", None) is None
            or sources.rows or sources.hint or sources.products or sources.suggestion.name):
        return ""
    near = _similar(pairs)
    named = [(row, score) for row, score in near if row.model]
    if len({row.model for row, _ in named}) < 3:
        return ""
    first = named[0][0]
    line, maker = equipment_family(first.model), first.brand
    if (not maker or not line.startswith(maker + " ") or value and value != maker + photo.kind
            or sources.suggestion.brand not in {"", maker} or sources.suggestion.kind not in {"", photo.kind}
            or any((brand, kind) != (maker, photo.kind) for brand, kind, _ in sources.categories)):
        return ""
    # 检索词不能证明产品线。若本机外形首先偏向另一厂商，不能仅因另一家图库收录更多就改报。
    local = matches(BRANDS, photo.queries[0]) if photo.queries else set()
    if local - {maker}:
        return ""
    articles, images, cells, sites = dict(sources.articles), {}, {}, set()
    for row, score in near:
        image = bing_thumbnail_id(row.url)
        if not image or image in images or not row.site:
            return ""
        images[image] = row.brand
        site = articles.setdefault(row.signature, row.site) if row.signature else row.site
        if row.brand == maker:
            sites.add(site)
        if row.model:
            if (row.brand != maker or equipment_family(row.model) != line
                    or line_identity(row.model) != CatalogItem(row.model, maker, photo.kind)):
                return ""
            key = site, row.model
            cells[key] = max(score, cells.get(key, 0))
    # 有竞争检索词不代表真正拿到了另一家的图片。只比过同一厂商、同一条线时不新增系列。
    compared = _similar(pairs, minimum=-1.001)
    if len(sites) < 3 or not any(row.site and row.brand and row.brand != maker
                                 and (key := bing_thumbnail_id(row.url)) and images.get(key) != maker
                                 for row, _ in compared):
        return ""
    peak = max(cells.values())
    if any(score + .07 >= peak and (
            row.brand != maker or row.model and equipment_family(row.model) != line) for row, score in compared):
        return ""
    if status == "photo_brand" and peak >= .80:
        # 反搜和独立图片均已核实品牌时，可由两站提供三种版本，第三站仍须有该品牌的图片。
        confirmed = peak >= .84 and (sources.suggestion.brand, sources.suggestion.kind) == (maker, photo.kind)
        return line if _separate_versions(cells, 2 if confirmed else 3) else ""
    # 较弱近邻只有在多个版本几乎同分、三站一致且还检索了其他厂商或中性词时才保留系列。
    alternatives = any(maker not in matches(BRANDS, word) for word in photo.queries[1:])
    close = {pair for pair, score in cells.items() if score + .035 >= peak}
    if (local == {maker} and alternatives and all(row.brand == maker for row, _ in near)
            and len({model for _, model in close}) >= 4 and _separate_versions(close, 3)):
        return line
    return ""


def spoken_model(photo, name, pairs, sources):
    """型号只有一串代号时，补上至少两个独立来源一致标注的品牌和物品类别。"""
    if not name or not photo.kind or photo.kind in {"手柄", "手机"} or model_family(name):
        return name
    owners = defaultdict(set)
    articles = dict(sources.articles)
    for row, _ in _similar(pairs):
        if row.model == name and row.brand:
            owners[row.brand].add(articles.get(row.signature, row.site))
    direct = {site for model, site in sources.rows if model == name}
    for brand, kind, site in sources.categories:
        if site in direct and kind == photo.kind:
            owners[brand].add(site)
    if len(owners) == 1:
        brand, sites = next(iter(owners.items()))
        if len(sites) >= 2:
            return f"{brand}{photo.kind}，型号{name}"
    return name


def _visual_lead(name, pairs, articles, makers):
    """无原图出处时，两家独立图片都须领先其他型号，避免孤立高分压过同壳异款。"""
    rival = max((score for row, score in pairs if row.model and row.model != name
                 or row.brand and makers and row.brand not in makers), default=0)
    leaders = {articles.get(row.signature, row.site) for row, score in pairs
               if row.model == name and score > rival + .035}
    return len(leaders) >= 2


def _bare_options(candidates):
    """只有不含厂商或产品线前缀的独立代号，才能在厂商有分歧时保留两项候选。"""
    return all(product_code(name) and product_code(name.partition(" ")[0]) for name in candidates)


def _disputed_brand(owners, pairs, best):
    """只标牌子的近邻也可否决厂商。不能因某一方标题写了型号就忽略另一方的同形商品。"""
    return len(owners) == 1 and any(
        not row.model and row.brand and row.brand not in owners and score >= .84 and score + .035 >= best
        for row, score in pairs)


def _option_owner(photo, candidates, pairs, sources, articles, near):
    """两款均有独立的同厂出处才共用品牌。只放宽品牌的证据组合，不改变型号或候选门槛。"""
    owners = {row.brand for row, score in pairs if row.model in candidates and score >= .84}
    if len(owners) != 1:
        return ""
    owner, = owners
    # product_code 还接受带厂商语义的产品线全名，不能把它当另一款的裸代号。
    if (owner not in BRANDS[0].values() or sources.suggestion.brand not in {"", owner}
            or not _bare_options(candidates)):
        return ""
    if all(len(near[name]) >= 2 for name in candidates):
        return owner
    # 同厂的第二张实物图可能角度较偏。每一款仍须有两站明确写出厂商，整体再过独立品牌核验。
    sites = defaultdict(set)
    for row, _ in pairs:
        if row.model in candidates and row.brand == owner and row.site:
            sites[row.model].add(articles.get(row.signature, row.site))
    if (all(len(sites[name]) >= 2 for name in candidates)
            and _brand_match(photo, sources, pairs, articles) == owner + photo.kind):
        return owner
    return ""


def _equipment_match(photo, value, status, pairs, sources):
    """区分真实反搜图源、相似缩略图和单条摘要。外形相近的跨代产品优先退到共同范围。"""
    direct, near, visual, brands, kinds = (defaultdict(set) for _ in range(5))
    articles = dict(sources.articles)
    peak = {}
    for name, site in sources.rows:
        direct[name].add(site)
    for item in (*sources.products, sources.suggestion):
        if item.brand:
            brands[item.name].add(item.brand)
        if item.kind:
            kinds[item.name].add(item.kind)
    for row, score in pairs:
        if not row.model:
            continue
        site = articles.get(row.signature, row.site)
        visual[row.model].add(site)
        if row.brand:
            brands[row.model].add(row.brand)
        peak[row.model] = max(peak.get(row.model, 0), score)
        if score >= .84:
            near[row.model].add(site)

    def consistent(name):
        """两个品牌、两类商品可以使用同一串短型号，不能让它们相互作证。"""
        return len(brands[name]) <= 1 and len(kinds[name]) <= 1

    # 多站反搜冲突不能由首页摘要打破平局，即使相似产品中只有一款进入图库。
    verified = {name for name, sites in direct.items() if len(sites) >= 2}
    supported = set()
    for name, sites in direct.items():
        if not consistent(name) or not (photo.kind or kinds[name]):
            continue
        if name == sources.hint:
            if len(sites | near[name]) >= 2 and (photo.kind or brands[name]):
                supported.add(name)
        elif name in verified and near[name]:
            supported.add(name)
    # 仅凭大类搜索得到的两张同形产品很可能分属不同代。无反搜证据时提高首张要求。
    if (status == "photo" and value and consistent(value) and len(visual[value]) >= 2
            and _visual_lead(value, pairs, articles, brands[value])
            and (value == sources.hint and near[value] or peak.get(value, 0) >= .90 and len(near[value]) >= 2)):
        supported.add(value)
    best = max(peak.values(), default=0)
    close = {name for name, score in peak.items() if score + .035 >= best} if best >= .84 else set()
    if len(supported) == 1:
        name, = supported
        competitors = close - {name}
        if name in verified and name == sources.hint and near[name]:
            # 多个独立图源、反搜与最高分实物相符时，较弱且未获双站支持的邻居不构成跨代冲突。
            competitors = {other for other in competitors if peak[other] >= .84}
        disagreement = (sources.hint and sources.hint != name) or (verified - {name})
        if sources.suggestion.brand and brands[name] and sources.suggestion.brand not in brands[name]:
            disagreement = True
        if not competitors and not disagreement and not _disputed_brand(brands[name], pairs, peak.get(name, 0)):
            return name, "photo"
    # 引擎摘要不提供额外票数。型号不足时，只保留多个来源共同支持的系列或厂商品类。
    candidates = close | supported | verified
    if any(not consistent(name) for name in candidates):
        return "", "ambiguous" if value or supported else status
    sites = {site for name in candidates for site in visual[name]}
    sites.update(site for name, site in sources.rows if name in candidates)
    if len(sites) >= 2 and best >= .84:
        families = {model_family(name) for name in candidates}
        owners = set().union(*(brands[name] for name in candidates))
        rival = _disputed_brand(owners, pairs, best)
        if (len(candidates) == 2 and (not sources.hint or sources.hint in candidates)
                and all(near[name] and len(direct[name] | visual[name]) >= 2 for name in candidates)
                and len(owners) <= 1 and (not rival or _bare_options(candidates))):
            # 只列两项均有独立图源、外形接近的选择，不把引擎单独猜测的名字放入候选。
            options = "或".join(sorted(candidates, key=lambda name: (-len(direct[name]), -peak.get(name, 0), name)))
            owner = "" if rival else _option_owner(photo, candidates, pairs, sources, articles, near)
            if owner and len(owner) + len(options) < 52:
                options = f"{owner} {options}"
            if len(options) <= 52:
                return options, "photo_options"
        if (not rival and len(candidates) > 1 and len(families) == 1 and "" not in families
                and (not sources.hint or model_family(sources.hint) in families)):
            return next(iter(families)), "photo_series"
        makers = {row.brand for row, _ in pairs if row.model in candidates}
        makers.update(owners)
        if (not rival and len(makers) == 1 and "" not in makers and photo.kind
                and (not sources.suggestion.brand or sources.suggestion.brand in makers)):
            return next(iter(makers)) + photo.kind, "photo_brand"
    if series := _series_from_views(pairs, sources, articles):
        return series, "photo_series"
    if brand := _brand_match(photo, sources, pairs, articles):
        return brand, "photo_brand"
    return "", "ambiguous" if value or supported else status


def _similar_product(photo, result, pairs, sources):
    """已核实厂商时，补报有独立实物图的参考款。不能当成确切型号写入产品记录。"""
    if result[1] != "photo_brand" or getattr(photo, "vector", None) is None:
        return ""
    names = {(row.model, row.brand) for row, _ in pairs if getattr(row, "targeted", False)}
    if len(names) != 1:
        return ""
    name, brand = names.pop()
    item = CatalogItem(name, brand, photo.kind)
    if (not name or not brand or result[0] != brand + photo.kind or sources.suggestion.brand != brand
            or sources.suggestion.kind != photo.kind or sources.hint not in {"", name}
            or not item.signed_lookup() or model_family(name)):
        return ""
    # 只接受表述该厂商与品类的反搜。其他来源已经共同指向另一款时不能补报。
    original = {(b, k) for b, k, _ in sources.categories}
    if original != {(brand, photo.kind)} or len({site for model, site in sources.rows if model != name}) >= 2:
        return ""
    articles = dict(sources.articles)
    by_site, signed, rival, other_brands = {}, set(), 0., {}
    for row, score in pairs:
        if row.model == name and row.brand == brand:
            site = articles.get(row.signature, row.site)
            if site and bing_thumbnail_id(row.url):
                by_site[site] = max(by_site.get(site, 0), score)
                if row.signature and score >= .80:
                    signed.add(site)
        elif row.model:
            rival = max(rival, score)
        elif row.brand and row.brand != brand:
            site = articles.get(row.signature, row.site)
            other_brands[site] = max(score, other_brands.get(site, 0))
    if len(by_site) < 2 or max(by_site.values()) <= rival + .035:
        return ""
    # 只有厂牌的竞争图不含可比较的代号。多站竞争、强图或超过任一佐证图都要保留原答。
    if other_brands:
        other = max(other_brands.values())
        if len(other_brands) > 1 or other >= .80 or len(signed) < 3:
            return ""
    # 两条独立路径。反搜同款需有强近邻和第二站。反搜仅知品牌时，须有三站实物图一致。
    direct = {site for product, site, sig in sources.signed_products if product == item and sig}
    if direct:
        if max(by_site.values()) < .90 or not (by_site.keys() - direct):
            return ""
    elif (sources.rows or len(signed) < 3 or rival + .035 >= .80
          or not any(not row.targeted and row.model == name and row.brand == brand
                     and row.signature and score >= .80 for row, score in pairs)):
        return ""
    return f"{brand}{photo.kind}，型号{name}"


def reconcile(photo, value, status, pairs, sources):
    """只有跨域证据能提升结论。有原始图源冲突时保留共同系列或放弃具体断言。"""
    valid = _similar(pairs)
    if photo.bar:
        return _bar_match(photo.bar, valid, sources, status)
    if photo.kind not in {"手机", "手柄"} and (photo.kind or sources.products):
        result = _equipment_match(photo, value, status, valid, sources)
        if candidate := _similar_product(photo, result, valid, sources):
            return candidate, "appearance"
        if line := _shared_line(photo, result, pairs, sources):
            return line, "photo_series"
        if line := broad_series(photo, result, pairs, sources):
            return line, "photo_series"
        if not result[0] and (maker := _competing_brands(photo, pairs, sources)):
            return maker, "photo_brand"
        return result
    if not sources.rows:
        return value, status
    if photo.kind == "手柄" and status in ("photo_series", "ambiguous"):
        # 不允许一条“Xbox 无线手柄”摘要覆盖标准版、精英版或第三方的版式竞争。
        return value, status
    direct, near = defaultdict(set), defaultdict(set)
    for name, site in sources.rows:
        direct[name].add(site)
    for item, score in valid:
        if score >= .84:
            near[item.model].add(item.site)
    reliable = {name for name in direct if len(direct[name]) >= 2 or
                (name == sources.hint and near[name] and len(direct[name] | near[name]) >= 2)}
    if not reliable:
        return value, status
    if value and status == "photo":
        reliable.add(value)
    if len(reliable) == 1:
        name, = reliable
        if value and value != name and value != model_family(name):
            return "", "ambiguous"
        if value and status == "photo_series" and name not in near:
            return value, status
        # 手柄精英版和标准版高度近似，只有局部布局或本机高分近邻支持才晋级。
        if photo.kind == "手柄" and not value and name not in near:
            family = model_family(name)
            return (family, "photo_series") if family else ("", "ambiguous")
        return name, "photo"
    families = {model_family(model) for model in reliable}
    if len(families) == 1 and "" not in families:
        return next(iter(families)), "photo_series"
    return "", "ambiguous"
