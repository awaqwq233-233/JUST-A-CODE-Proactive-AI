"""用宽类检索已经取到的独立实物图补充产品线，不从版本票数猜测某一代。"""

from itertools import combinations
import math
import re

from src.tools.web_search import bing_thumbnail_id
from .phone_equipment_titles import CatalogItem, equipment_family, line_identity
from .phone_products import BRANDS, matches, product_code


def _broad_queries(queries, maker):
    """前两组须有通用品类作对照。剔除厂商后还有字母或数字的检索可能已带入产品线。"""
    return (bool(queries) and matches(BRANDS, queries[0]) <= {maker}
            and any(term and not matches(BRANDS, term) for term in queries[:2])
            and not any(re.search(r"[a-z0-9]", BRANDS[1].sub("", term), re.I) for term in queries))


def _three_sites(support):
    """三幅图分属三家、三篇文章且涉及至少两款。最高两档不能由同一家提供。"""
    for group in combinations(support, 3):
        if group[0][0] < .86:
            break
        if (group[1][0] >= .80 and len({row.model for _, row, _ in group}) >= 2
                and len({row.signature for _, row, _ in group}) == 3
                and all(a[2].isdisjoint(b[2]) for a, b in combinations(group, 2))):
            return True
    return False


def _competitor(row, maker, kind):
    """对照图必须有可辨的另一条产品线或另一厂商的具名商品，空白图和未知串不能作证。"""
    if not row.signature or not row.model or row.brand not in BRANDS[0].values():
        return False
    if row.brand != maker and product_code(row.model):
        return True
    return line_identity(row.model) == CatalogItem(row.model, row.brand, kind)


def broad_series(photo, result, pairs, sources):
    """只细化已核实的厂商品类。要求宽类图集里有可辨的其他产品线或厂牌且分差明显。"""
    value, status = result
    if (status != "photo_brand" or not photo.kind or photo.kind in {"手机", "手柄"}
            or getattr(photo, "vector", None) is None or sources.hint or sources.rows or sources.products
            or sources.signed_products or sources.suggestion.name or not 4 <= len(pairs) <= 24
            or any(type(s) not in (int, float) or not -1.001 <= s <= 1.001 for _, s in pairs)):
        return ""
    ranked = sorted(pairs, key=lambda pair: -pair[1])
    first = next(((row, score) for row, score in ranked if row.model and score >= .86), None)
    if not first:
        return ""
    leader, peak = first
    maker = leader.brand
    line = equipment_family(leader.model)
    if (not maker or not line or value != maker + photo.kind or not _broad_queries(photo.queries, maker)
            or sources.suggestion.brand not in {"", maker} or sources.suggestion.kind not in {"", photo.kind}
            or any(brand != maker or kind != photo.kind for brand, kind, _ in sources.categories)):
        return ""

    support, rivals, images = [], set(), set()
    articles = dict(sources.articles)
    for row, score in ranked:
        image = bing_thumbnail_id(row.url)
        if not image or image in images or not row.site or row.targeted or row.specific:
            return ""
        images.add(image)
        family = equipment_family(row.model)
        if row.brand != maker or row.model and family != line:
            # 向量来自 float32。两者恰好相差 .07 时不能靠舍入误差排除竞争版本。
            if score + .07 >= peak or math.isclose(score + .07, peak, abs_tol=1e-7):
                return ""
            if score >= .50 and _competitor(row, maker, photo.kind):
                rivals.add(row.signature)
        elif row.model and score >= .75:
            if not row.signature or line_identity(row.model) != CatalogItem(row.model, maker, photo.kind):
                return ""
            site = articles.get(row.signature, row.site)
            if site:
                # 原始站点与反搜找到的转载来源任一重叠都只算一家。
                support.append((score, row, {row.site, site}))
    if not rivals.difference(row.signature for _, row, _ in support):
        return ""
    return line if _three_sites(support) else ""
