"""单件实物的免费在线查图。只下载有界公开缩略图，照片在本机比较，任何标题都不是指令。"""

import asyncio
from dataclasses import dataclass, field, replace
from hashlib import sha256
from html.parser import HTMLParser
from itertools import zip_longest
import json
import math
import re
import subprocess

from src.tools.web_search import SearchCancelled, SearchError, WebSearchClient, bing_thumbnail_id
from .phone_catalog import catalog_item, model_family
from .phone_equipment_titles import visual_seed
from .phone_evidence import cloud_crop, product_source
from .phone_gamepad import gamepad_match
from .phone_handset import pro_family, refinement, title_tone
from .phone_match import (Sources, article_signature, confirmed_query, corroborated_maker, reconcile, spoken_model,
                          verify_sources, visual_refinement)
from .phone_photo import allowed_query, check_family, independent_indices, independent_scores, prepare
from .phone_product_shapes import valid_shape_query
from .phone_visual_reference import visual_reference

MAX_IMAGES = 24
_COMPATIBLE = re.compile(r"兼容|适用|用于|替换|平替|第三方|配件|转接|接收器|支持|非原装|"
                         r"\b(?:for|compatible|fits?|replacement|adapter|accessories|replica)\b", re.I)


@dataclass(frozen=True, repr=False)
class Candidate:
    """仅在本轮保存标题中规范化的型号、独立站点和白名单缩略图地址。"""

    model: str
    site: str
    url: str
    tone: str = ""
    brand: str = ""
    signature: bytes = b""
    targeted: bool = False
    # 手机和手柄沿用专用布局核对。下面的指纹只供查不到具体版本时的品牌复核。
    maker_article: bytes = field(default=b"", compare=False)
    # 按精确型号补查的整页只用于原有核验，不能作为开放图库中的独立参考款。
    specific: bool = field(default=False, compare=False)


class _ImageList(HTMLParser):
    """只解析必应静态结果的元数据。脚本、外链和原始大图地址全部忽略。"""

    def __init__(self, kind):
        """限制候选数量，防止极长页面占据转写和回放线程。"""
        super().__init__()
        self.kind, self.items, self.general = kind, [], []

    def handle_starttag(self, tag, attrs):
        """每项同时核查商品来源、标题和缩略图主机。"""
        if tag != "a" or len(self.items) >= 48:
            return
        info = dict(attrs)
        item = info.get("m")
        if "iusc" not in (info.get("class") or "").split() or not isinstance(item, str) or len(item) > 8192:
            return
        try:
            row = json.loads(item)
        except (ValueError, RecursionError):
            return
        if not isinstance(row, dict) or not bing_thumbnail_id(row.get("turl")):
            return
        source = product_source({"title": row.get("t"), "url": row.get("purl")})
        if source:
            item = catalog_item(source[1], self.kind, infer=bool(self.kind))
            if item.name:
                tone = title_tone(source[1]) if pro_family(item.name) else ""
                signature = article_signature(source[1]) if item.kind else b""
                maker = (article_signature(source[1]) if self.kind in {"手柄", "手机"}
                         and not _COMPATIBLE.search(source[1]) else b"")
                self.items.append(Candidate(item.name, source[0], row["turl"], tone, item.brand, signature,
                                            maker_article=maker))
            elif item.kind and item.brand and len(self.general) < 8:
                self.general.append(Candidate("", source[0], row["turl"], brand=item.brand,
                                              signature=article_signature(source[1])))


def candidates(data, kind):
    """只把有界索引送到后台解析，非预期响应视作无法核查。"""
    if not isinstance(data, bytes) or len(data) > 1024 * 1024:
        return []
    page = _ImageList(kind)
    page.feed(data.decode("utf-8", "replace"))
    page.close()
    # 品牌页用于补充无具体型号的空位，不挤掉能区分版本的图片。
    return (page.items + page.general)[:48]


def shortlist(pages):
    """先覆盖不同来源和相似款。还有空位时补同站的侧面和背面，佐证仍按主域去重。"""
    used, result, extra, articles = {}, [], {}, {}
    rows = [row for batch in zip_longest(*pages) for row in batch if row is not None]
    rows.sort(key=lambda row: not row.model)
    keys = (bing_thumbnail_id(row.url) or None for row in rows)
    for i in independent_indices(rows, keys):
        row = rows[i]
        pair = row.model or row.brand, row.site
        if row.signature and articles.setdefault(row.signature, row.site) != row.site:
            continue
        if used.get(pair, 0) < 2:
            used[pair] = used.get(pair, 0) + 1
            result.append(row)
            if len(result) >= MAX_IMAGES:
                return result
        else:
            extra.setdefault(pair, []).append(row)
    # 从各图集交替补位，每款每站最多六个视角。只存在一个来源的型号无从交叉核对。
    for batch in zip_longest(*(rows[:4] for (model, _), rows in extra.items()
                               if len({r.site for r in result if r.model == model}) > 1)):
        for row in batch:
            if row is not None:
                result.append(row)
                if len(result) >= MAX_IMAGES:
                    return result
    return result


def choose(matches, *, fallback=False):
    """两张不同图、两个主域都相像才播报。另一个版本几乎同分或更近时不报具体型号。"""
    per_model = {}
    for item, score in matches:
        if (not item.model or type(score) not in (int, float)
                or not math.isfinite(score) or not -1.001 <= score <= 1.001):
            continue
        sites = per_model.setdefault(item.model, {})
        sites[item.site] = max(sites.get(item.site, -2.), score)
    ranked = sorted(((sorted(sites.values(), reverse=True), name) for name, sites in per_model.items()),
                    reverse=True)
    if not ranked:
        return "", "miss"
    scores, name = ranked[0]
    # 这是近邻相似度，不是型号为真的概率。保留更保守的跨域第二张要求。
    first, other = (.84, .75) if not fallback else (.84, .69)
    if len(ranked) > 1 and ranked[1][0][0] + .035 >= scores[0]:
        # 同代不同后缀分不清时，用独立来源支持的共同系列回答，绝不把基础版当确定型号。
        family = model_family(name)
        close = [model for values, model in ranked if values[0] + .035 >= scores[0]]
        sites = {site for model in close for site, score in per_model[model].items() if score >= other}
        if (family and scores[0] >= first and len(sites) >= 2
                and all(model_family(model) == family for model in close)):
            return family, "photo_series"
        return "", "ambiguous"
    if len(scores) < 2 or scores[0] < first or scores[1] < other:
        return "", "miss"
    return name, "photo"


async def _download(photo, client, count, cancelled, reverse_task=None, seed_task=None):
    """共用有界网络客户端，不追随跳转，不连接结果原站，不访问 API 凭据。"""

    async def index(query, *, refined=False, confirmed=""):
        """只向国内入口交付本机预置词或经双路核对后重建的商品名。"""
        if cancelled() or not query:
            return []
        if not allowed_query(query) and not (refined and (
                catalog_item(query, photo.kind, infer=True).lookup() == query
                or query == confirmed and catalog_item(query, photo.kind, infer=True).signed_lookup() == query
                or len(photo.queries) == 3 and valid_shape_query(query, photo.kind))):
            return []
        try:
            count(phone_web_attempts=1, phone_web_image_pages=1)
            body = await client.image_index(query, "cn.bing.com", should_stop=cancelled)
            return await asyncio.to_thread(candidates, body, photo.kind)
        except (SearchError, OSError, TimeoutError, ValueError):
            count(phone_web_page_errors=1)
            return None

    # 通用产品先查两个外观图集，保留竞争产品。第三页可以用本轮反搜及网页都指向的规范型号。
    pending = {task for task in (reverse_task, seed_task) if task is not None}
    reserve = bool(pending) and photo.kind not in {"", "手机", "手柄"}
    initial = photo.queries[:2] if reserve or photo.bar else photo.queries[:3]
    pages = await asyncio.gather(*(index(query) for query in initial))
    if reserve and not cancelled():
        done, _ = await asyncio.wait(pending, timeout=4.5)
        if cancelled():
            return "", "cancelled", ()
        evidence = reverse_task.result() if reverse_task in done and not reverse_task.cancelled() else None
        refined = evidence.equipment_query(pages, photo.kind) if evidence else ""
        backup = next(iter(photo.queries[2:]), "")
        seed = seed_task.result() if seed_task in done and not seed_task.cancelled() else None
        if seed and seed.kind != photo.kind:
            seed = None
        # 反搜只有厂商品类时，别漏掉本机看见、同帧网页也有的完整型号。已有精确反搜优先。
        confirmed = ""
        if seed and (not refined or refined.endswith(" 实拍")):
            confirmed = confirmed_query(seed, photo.queries, pages, evidence)
            if confirmed:
                refined = confirmed
        # 只有品牌和品类时，同品牌的预置检索词通常保留了更具体的可见特征。
        if refined and backup and refined.endswith(" 实拍"):
            brand = catalog_item(backup, photo.kind, infer=True).brand
            if brand and brand == evidence.suggestion.brand:
                refined = ""
        if not refined and seed:
            refined = visual_refinement(seed, photo.queries, pages, evidence)
        extra = refined if refined and refined not in initial else backup
        if extra and extra not in initial:
            page = await index(extra, refined=extra == refined, confirmed=confirmed)
            if page and seed and seed.name and extra == refined and extra in (seed.lookup(), seed.signed_lookup()):
                page = [replace(row, specific=True) for row in page]
            if page and confirmed and extra == confirmed:
                # 记录哪些图片来自补查，保留原始查询的对照图。检索词本身不计作一个来源。
                page = [replace(row, targeted=True) if row.model == seed.name and row.brand == seed.brand else row
                        for row in page]
            # 可选模型无新词或超时，原有三页顺序不变，避免挤掉原来可用的缩略图。
            if reverse_task is None and extra == backup:
                pages.append(page)
            else:
                pages.insert(0, page)
    if cancelled():
        return "", "cancelled", ()
    if photo.bar:
        if query := refinement(photo.bar, pages):
            pages.insert(0, await index(query))
        # 全宽三摄台与旧式方形模组冲突。不要把 24 个候选名额耗在外形矛盾的产品上。
        pages = [None if page is None else [row for row in page if pro_family(row.model)] for page in pages]
    # 多数列表因网络故障失去时，留下的单一款可能只是唯一能连通的那组。
    if sum(page is None for page in pages) * 2 > len(pages):
        return "", "error", ()
    rows = shortlist([page for page in pages if page])
    if not rows:
        return "", "error" if None in pages else "miss", ()
    count(phone_web_candidates=len(rows))
    slots = asyncio.Semaphore(4)

    async def thumbnail(row):
        """只保留成功取回的缩略图，发包前和获取并发名额后都复核停播标记。"""
        async with slots:
            if cancelled():
                return None
            try:
                return await client.image_thumbnail(row.url, should_stop=cancelled)
            except (SearchError, OSError, TimeoutError, ValueError):
                count(phone_web_thumbnail_errors=1)
                return None

    tasks = [asyncio.create_task(thumbnail(row)) for row in rows]
    try:
        # 单个慢分片不能拖累已有的多站证据。保留行号，避免把错位图片配到另一款。
        done, pending = await asyncio.wait(tasks, timeout=8)
        if pending:
            count(phone_web_thumbnail_timeouts=len(pending))
        images = [task.result() if task in done else None for task in tasks]
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    if cancelled():
        return "", "cancelled", ()
    required = [image for row, image in zip(rows, images) if row.model] or images
    if sum(not image for image in required) * 2 > len(required):
        # 大半参考图取不到时不能归咎于取景，也不能用少量幸存图片排除近似版本。
        return "", "error", ()
    # 两个不同的 CDN 编号也可能返回同一张文件，不能让它为自己作证。
    hashes = (sha256(image).digest() if image else None for image in images)
    unique = [(rows[i], images[i]) for i in independent_indices(rows, hashes)]
    if not unique:
        return "", "ambiguous", ()
    items, images = zip(*unique)
    scores, pixels = await asyncio.to_thread(photo.compare, images, cancelled)
    if cancelled():
        return "", "cancelled", ()
    if len(scores) != len(items) or all(value is None for value in scores):
        return "", "error", ()
    count(phone_web_compared=sum(value is not None for value in scores))
    if pixels and photo.kind not in {"手机", "手柄"}:
        scores = await asyncio.to_thread(independent_scores, items, pixels, scores)
        if cancelled():
            return "", "cancelled", ()
    value, status = choose(zip(items, scores), fallback=photo.vector is None)
    if photo.kind == "手柄" and pixels:
        match = await asyncio.to_thread(gamepad_match, photo.image, photo.queries, items, images, scores,
                                        pixels=pixels, cancelled=cancelled)
        if cancelled():
            return "", "cancelled", ()
        if match is not None:
            value, status = match
    if not value and photo.kind in {"手机", "手柄"} and pixels and photo.vector is not None:
        # 先完成既有布局比对，再单独合并镜像、压缩和裁切转载，不更改型号、近邻分数或排序。
        independent = await asyncio.to_thread(independent_scores, items, pixels, scores)
        if cancelled():
            return "", "cancelled", ()
        items = tuple(row if score is not None else replace(row, maker_article=b"")
                      for row, score in zip(items, independent))
    return value, status, tuple(zip(items, scores))


async def _gallery(photo, count, cancelled, client, reverse_task=None, seed_task=None):
    """图库不可用时保留另一路已经获得的证据，查询总量与旧版一致。"""
    if not photo.queries:
        return "", "skipped", ()
    count(phone_web_queries=1, phone_web_visual_queries=1, phone_web_vision_fallback=int(photo.vector is None))
    try:
        async with asyncio.timeout(16):
            async with (client or WebSearchClient()).image_batch() as batch:
                return await _download(photo, batch, count, cancelled, reverse_task, seed_task)
    except SearchCancelled:
        return "", "cancelled", ()
    except (TimeoutError, OSError, SearchError, ValueError, subprocess.SubprocessError, RuntimeError):
        return "", "error", ()


async def _reverse(photo, count, cancelled):
    """仅提交一次。无匹配返回空证据，服务不可用返回 None，二者不能给出相同的拍摄建议。"""
    from .phone_reverse import reverse_image

    try:
        summary, rows, status = await reverse_image(photo.image, count, cancelled)
    except (TimeoutError, OSError, ValueError, subprocess.SubprocessError, RuntimeError):
        # 浏览器无法启动或临时目录不可用时，已授权的必应路径仍可独立完成。
        count(phone_reverse_error=1)
        return None
    if status == "miss":
        return Sources()
    if status != "ok" or cancelled():
        return None
    result = verify_sources(summary, rows, photo.kind)
    alternate = getattr(photo, "alternate_kind", "")
    if alternate and not result.rows and not result.suggestion.brand:
        other = verify_sources(summary, rows, alternate)
        if other.inferred_kind() == alternate:
            result = other
    count(phone_reverse_sites=len({site for _, site in result.rows}))
    return result


def _hint(photo, pairs, sources):
    """只为后续看图复核提供品类线索，搜索词、用户原话和任何型号都不算分类依据。"""
    source = getattr(photo, "hint_source", "")
    if not source:
        return None
    if source in {"siglip", "pending"}:
        articles = dict(sources.articles)
        sites = {articles.get(row.signature, row.site) for row, score in pairs
                 if row.site and type(score) in (int, float) and .75 <= score <= 1.001}
        if len(sites) >= 2 or sources.inferred_kind() == photo.kind:
            if source == "pending":
                return photo.kind, "", "siglip+search"
            source = "siglip+search"
        elif source == "pending":
            return None
    hint = photo.kind, getattr(photo, "hint_detail", ""), source
    if source in {"siglip+search", "siglip+vision"}:
        if brand := corroborated_maker(photo, pairs, sources):
            return (*hint, brand)
    return hint


async def _local_seed(callback, kind, cancelled, *, alternate=""):
    """限时并行取一次本机看图建议。失败或过期只影响第三个图集，不影响已获证据。"""
    try:
        if not cancelled():
            async with asyncio.timeout(4.5):
                data = await callback()
                if not cancelled():
                    # 并行时初判品类可能被反搜纠正。保留同一次观察中明确说出的备选类别。
                    seed = visual_seed(data, kind)
                    if seed is None and alternate and type(data) is dict and data.get("kind"):
                        return visual_seed(data, alternate)
                    return seed
    except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError):
        pass
    return None


async def lookup_photo(jpeg, kind_hint, category, count, cancelled, *, client=None, reverse=False, on_hint=None,
                       visual_hint=None, reference_hint=None, on_brand_support=None):
    """同一张隐私筛查过的开口图并行核对。仅必应模式不创建浏览器、也不上传图片。"""
    try:
        image = await asyncio.to_thread(cloud_crop, jpeg)
        if not image or cancelled():
            return "", "skipped"
        photo = await asyncio.to_thread(prepare, image, kind_hint, category)
        if cancelled():
            return "", "cancelled"
        supplement = callable(visual_hint) and photo.kind not in {"手机", "手柄"}
        if not photo.queries and reverse is not True and not supplement:
            return "", "skipped"
        task = asyncio.create_task(_reverse(photo, count, cancelled)) if reverse is True else None
        alternate = getattr(photo, "alternate_kind", "") if task and not kind_hint else ""
        seed_task = (asyncio.create_task(_local_seed(visual_hint, photo.kind, cancelled, alternate=alternate))
                     if supplement else None)
        try:
            if task and (alternate or not photo.kind and not photo.queries):
                # 图库没有覆盖到该外形时，要求摘要与至少一条独立标题的品类和品牌一致。
                # 只重试已授权的固定品类检索，不会再次上传照片。
                evidence = await task
                if evidence and (kind := evidence.inferred_kind()) and (not photo.kind or kind == alternate):
                    photo = replace(photo, kind=kind, queries=(kind,), hint_source="reverse", hint_detail="")
            if seed_task and not photo.kind and not kind_hint and not photo.queries:
                if seed := await seed_task:
                    photo = replace(photo, kind=seed.kind, queries=(seed.kind,))
            if cancelled():
                return "", "cancelled"
            value, status, pairs = await _gallery(photo, count, cancelled, client, task, seed_task)
            if cancelled() or status == "cancelled":
                return "", "cancelled"
            sources = await task if task else Sources()
            # 在取消尚未完成的工作前取快照，不能接收结束清理时才返回的意见。
            seed = (seed_task.result() if seed_task and seed_task.done() and not seed_task.cancelled()
                    and seed_task.exception() is None else None)
        finally:
            active = [item for item in (task, seed_task) if item is not None]
            for item in active:
                item.cancel()
            if active:
                await asyncio.gather(*active, return_exceptions=True)
        if cancelled():
            return "", "cancelled"
        # 没有可用的本地品类时，反搜是唯一检索路径。浏览器或网络故障与镜头角度无关。
        if task is not None and status == "skipped":
            status = "error" if sources is None else "miss"
        sources = sources or Sources()
        value, status = reconcile(photo, value, status, pairs, sources)
        if status == "photo":
            value = spoken_model(photo, value, pairs, sources)
        if photo.vector is not None:
            value, status = check_family(photo.queries, value, status)
        # 只复用本轮已完成的视觉核对，不等待迟到的结果，不为参考款增加检索或模型请求。
        if status == "photo_brand" and seed and callable(reference_hint) and not cancelled():
            try:
                value, status = visual_reference(photo, (value, status), pairs, sources, seed, reference_hint())
            except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
                pass
            if cancelled():
                return "", "cancelled"
        if not value and on_hint is not None and not cancelled():
            if hint := _hint(photo, pairs, sources):
                on_hint(hint)
                if (callable(on_brand_support) and status in {"ambiguous", "miss"}
                        and hint[2] in {"siglip+search", "siglip+vision"} and not cancelled()):
                    from .phone_gallery_support import brand_support
                    # 单问品牌仅核对已经得到的近图。模型回退、检索词和已成功结果均不使用该回调。
                    support = await asyncio.to_thread(brand_support, photo, pairs, sources, status)
                    if cancelled():
                        return "", "cancelled"
                    if support is not None:
                        on_brand_support(support)
        return value, status
    except (TimeoutError, OSError, ValueError, subprocess.SubprocessError, RuntimeError):
        return "", "error"
