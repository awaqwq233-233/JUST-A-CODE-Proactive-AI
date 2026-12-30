"""只为已核实的厂商品类补一个相似款或系列。此处不查网页、不签发产品身份。"""

import math
import re

from src.tools.web_search import bing_thumbnail_id
from .phone_catalog import catalog_item, series_message
from .phone_equipment_titles import CatalogItem, equipment_family, line_identity, visual_seed
from .phone_labels import valid_evidence
from .phone_products import BRANDS, _RESERVED, matches, product_code


def _source(row, articles):
    """逐张核对原站、反搜归并后的主域、文章和图号。精确补查页不能为自身作证。"""
    image = bing_thumbnail_id(row.url)
    if (row.targeted or row.specific or not row.site or not image
            or type(row.signature) is not bytes or len(row.signature) != 32):
        return ()
    origin = articles.get(row.signature, row.site)
    return (row.site, origin, row.signature, image) if origin else ()


def _different(first, second):
    """同时满足不同站、不同文章和不同图片。空字段不算独立。"""
    return bool(first and second and not set(first[:2]).intersection(second[:2])
                and first[2] != second[2] and first[3] != second[3])


def _series(ranked, seed, line):
    """跨代意见只取共同产品线。按正式目录逐字还原各款，不能从相似的字母前缀拼出系列。"""
    (first, best), (second, other) = ranked[:2]
    if (best < .84 or other < .75 or len({first.model, second.model, seed.name}) < 2
            or equipment_family(seed.name) != line or line_identity(seed.name) != seed
            or line_identity(line, series=True) != CatalogItem(line, seed.brand, seed.kind)):
        return False
    for row, score in ranked:
        if score >= min(other, .84) or score + .035 >= best:
            if (row.brand != seed.brand or equipment_family(row.model) != line
                    or line_identity(row.model) != CatalogItem(row.model, seed.brand, seed.kind)):
                return False
    return valid_evidence(series_message(line))


def _code(photo, ranked, articles, votes):
    """只有竞争品牌的实图也参与比对时才保留两站同款。短码只准本机读出，不放开查询词表。"""
    (first, best), (second, other) = ranked[:2]
    name, maker = first.model, first.brand
    if (not name or best < .75 or other < .69 or second.model != name or _RESERVED.search(name)
            or not (product_code(name) or re.fullmatch(r"[A-Z]{1,3}[0-9][A-Z]?", name))
            or catalog_item(f"{maker} {name} {photo.kind}", photo.kind, infer=True)
            != CatalogItem(name, maker, photo.kind)):
        return ""
    queried = set().union(*(matches(BRANDS, term) for term in photo.queries))
    if maker not in queried or len(queried) < 2:
        return ""
    competing = False
    for row, score in ranked[2:]:
        if row.model == name and row.brand != maker:
            return ""
        if (row.model, row.brand) != (name, maker) and (score >= other or score + .07 >= best):
            return ""
        if row.brand != maker and row.brand in queried:
            source = _source(row, articles)
            if all(_different(source, other_source) for other_source in votes):
                competing = True
    value = f"{maker}{photo.kind}，型号{name}"
    if competing and valid_evidence(f"搜到的相似款是{value}，仅凭外形还不能确认。"):
        return value
    return ""


def visual_reference(photo, result, pairs, sources, seed, checked):
    """限同帧单厂商复核，读数和网页只可否决。缺少当前回合的明确意见时照原样返回品牌。"""
    if (result[1] != "photo_brand" or photo.vector is None or photo.bar or photo.kind in {"", "手机", "手柄"}
            or type(seed) is not CatalogItem or not seed.brand or seed.kind != photo.kind
            or result[0] != seed.brand + seed.kind or type(checked) is not dict
            or checked.get("brand") != seed.brand or checked.get("kind") != seed.kind
            or visual_seed(checked, photo.kind) != seed or checked.get("shape", "") != seed.shape
            or not seed.name and checked.get("model")
            or sources.rows or sources.hint or sources.products or sources.signed_products or sources.suggestion.name
            or sources.suggestion.brand not in {"", seed.brand} or sources.suggestion.kind not in {"", seed.kind}
            or any((b, k) != (seed.brand, seed.kind) for b, k, _ in sources.categories)):
        return result
    if len(pairs) < 2 or any(type(score) not in (int, float) or not math.isfinite(score)
                             or not -1.001 <= score <= 1.001 for _, score in pairs):
        return result
    ranked = sorted(pairs, key=lambda pair: -pair[1])
    first, second = ranked[0][0], ranked[1][0]
    if not first.model or first.brand != seed.brand or second.brand != seed.brand:
        return result
    articles = dict(sources.articles)
    votes = _source(first, articles), _source(second, articles)
    if not _different(*votes):
        return result
    if line := equipment_family(first.model):
        if _series(ranked, seed, line):
            return line, "photo_series"
    elif value := _code(photo, ranked, articles, votes):
        return value, "appearance"
    return result
