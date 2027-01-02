"""单问品牌时核对已有近邻的独立性。只返回受限结论，不保留题图、标题、网址或代号。"""

from dataclasses import dataclass
from itertools import combinations

from src.tools.web_search import bing_thumbnail_id

from .phone_match import _publisher, _similar, corroborated_maker
from .phone_similarity import MAX_IMAGES


@dataclass(frozen=True, repr=False)
class BrandSupport:
    """只在本轮品牌补查结束前使用。普通分类与图库厂牌字符串均不能代替这份交叉核对。"""

    kind: str
    stable: str = ""
    rivals: bool = False
    close: frozenset[str] = frozenset()


@dataclass(frozen=True, repr=False)
class _Peer:
    """一条有出处的有效近邻。同一站、转载、同文或同图有任一重叠都不能重复计票。"""

    score: float
    maker: str
    model: str
    origin: tuple[str, str, bytes, str]


def _article(row, kind):
    """手机和手柄使用剔除配件后的标识，与原有图库厂商核对一致。"""
    return row.maker_article if kind in {"手机", "手柄"} else row.signature


def _peers(kind, pairs, articles):
    """只认合格的非定向近图。文章、主站、原始出处和图号必须齐全。"""
    for row, score in _similar(pairs):
        signature = _article(row, kind)
        if (row.targeted or row.specific or not row.site or type(signature) is not bytes or len(signature) != 32):
            continue
        site = articles.get(signature, row.site)
        image = bing_thumbnail_id(row.url)
        maker = _publisher(row.model, kind, row.brand)
        if site and image and (maker or row.model):
            yield _Peer(score, maker, row.model, (row.site, site, signature, image))


def _independent(group):
    """所有维度同时独立，不能用四站转载同两篇文章凑足来源。"""
    return all(len(set(column)) == len(group) for column in zip(*(item.origin for item in group)))


def _stable(photo, pairs, sources, peers, articles, maker):
    """要求四个独立近邻。去掉任一站、原始出处或型号后，仍须通过原有多站厂商核对。"""
    votes = [peer for peer in peers if peer.maker == maker]
    if len(votes) < 4 or any(len(set(field)) < 4 for field in zip(*(v.origin for v in votes))):
        return False
    if not any(_independent(group) for group in combinations(votes, 4)):
        return False
    # 同一篇转载或同一个商品可能占据多个名额。每种删除结果只重算一次。
    reductions = set()
    for key in (lambda row: row.site, lambda row: articles.get(_article(row, photo.kind), row.site),
                lambda row: row.model):
        values = {key(row) for row, _ in pairs if _publisher(row.model, photo.kind, row.brand) == maker}
        for value in values:
            kept = tuple(i for i, (row, _) in enumerate(pairs) if key(row) != value)
            if kept in reductions:
                continue
            reductions.add(kept)
            if corroborated_maker(photo, [pairs[i] for i in kept], sources) != maker:
                return False
    return True


def _rivals(peers):
    """三个独立实体中至少两家已核厂商，最强图达到 0.80。单一型号的不同角度不算多款。"""
    if len({p.maker or p.model for p in peers}) < 3 or len({p.maker for p in peers if p.maker}) < 2:
        return False
    for group in combinations(peers, 3):
        named = [p.model for p in group if p.model]
        if (group[0].score >= .80 and len({p.maker for p in group if p.maker}) >= 2
                and len({p.maker or p.model for p in group}) == 3 and len(set(named)) == len(named)
                and _independent(group)):
            return True
    return False


def _close_makers(peers):
    """只有已在图库出现并与更近异牌几乎并列的厂商才能否决单路复核，缺席不构成反证。"""
    best = {}
    for peer in peers:
        if peer.maker:
            best.setdefault(peer.maker, peer)
    return frozenset(name for name, item in best.items() if item.score >= .80 and any(
        other.maker and other.maker != name and 0 <= other.score - item.score < .025
        and _independent((item, other)) for other in peers))


def brand_support(photo, pairs, sources, status):
    """复用本次 24 个名额内的分数。成功结果、无向量与越界输入都不产生新的品牌判断。"""
    if (status not in {"ambiguous", "miss"} or not photo.kind or photo.vector is None
            or len(pairs) > MAX_IMAGES):
        return None
    articles = dict(sources.articles)
    peers = sorted(_peers(photo.kind, pairs, articles), key=lambda p: p.score, reverse=True)
    if status == "miss" and _rivals(peers):
        return BrandSupport(photo.kind, rivals=True, close=_close_makers(peers))
    if status == "ambiguous":
        # 定向查询的图片既不能凑齐四站，也不能用来支撑删除一个来源后余下的结论。
        broad = [(row, score) for row, score in pairs if not row.targeted and not row.specific]
        maker = corroborated_maker(photo, broad, sources)
        if maker and _stable(photo, broad, sources, peers, articles, maker):
            return BrandSupport(photo.kind, stable=maker)
    return BrandSupport(photo.kind)
