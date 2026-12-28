"""单件实物的免费在线查图。只下载有界公开缩略图，照片在本机比较，任何标题都不是指令。"""

import asyncio
from dataclasses import dataclass
from hashlib import sha256
from html.parser import HTMLParser
from itertools import zip_longest
import json
import math
import subprocess

from src.tools.web_search import SearchCancelled, SearchError, WebSearchClient, bing_thumbnail_id
from .phone_catalog import model_family, named_model
from .phone_evidence import cloud_crop, product_source
from .phone_gamepad import gamepad_match
from .phone_handset import pro_family, refinement, title_tone
from .phone_match import Sources, reconcile, verify_sources
from .phone_photo import allowed_query, check_family, prepare

MAX_IMAGES = 24


@dataclass(frozen=True, repr=False)
class Candidate:
    """仅在本轮保存标题中规范化的型号、独立站点和白名单缩略图地址。"""

    model: str
    site: str
    url: str
    tone: str = ""


class _ImageList(HTMLParser):
    """只解析必应静态结果的元数据。脚本、外链和原始大图地址全部忽略。"""

    def __init__(self, kind):
        """限制候选数量，防止极长页面占据转写和回放线程。"""
        super().__init__()
        self.kind, self.items = kind, []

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
        if source and (name := named_model(source[1], self.kind)):
            self.items.append(Candidate(name, source[0], row["turl"], title_tone(source[1]) if pro_family(name) else ""))


def candidates(data, kind):
    """只把有界索引送到后台解析，非预期响应视作无法核查。"""
    if not isinstance(data, bytes) or len(data) > 1024 * 1024:
        return []
    page = _ImageList(kind)
    page.feed(data.decode("utf-8", "replace"))
    page.close()
    return page.items


def shortlist(pages):
    """先覆盖不同来源和相似款。还有空位时补同站的侧面和背面，佐证仍按主域去重。"""
    seen, used, result, extra = set(), {}, [], {}
    for batch in zip_longest(*pages):
        for row in batch:
            if row is None:
                continue
            key = bing_thumbnail_id(row.url)
            pair = row.model, row.site
            if not key or key in seen:
                continue
            seen.add(key)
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
        if type(score) not in (int, float) or not math.isfinite(score) or not -1.001 <= score <= 1.001:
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


async def _download(photo, client, count, cancelled):
    """共用有界网络客户端，不追随跳转，不连接结果原站，不访问 API 凭据。"""
    async def index(query):
        """只向国内入口交付本机预置的产品词，不把问题或模型自由文本传出。"""
        if cancelled() or not allowed_query(query):
            return []
        try:
            count(phone_web_attempts=1, phone_web_image_pages=1)
            body = await client.image_index(query, "cn.bing.com", should_stop=cancelled)
            return await asyncio.to_thread(candidates, body, photo.kind)
        except (SearchError, OSError, TimeoutError, ValueError):
            count(phone_web_page_errors=1)
            return None

    pages = await asyncio.gather(*(index(query) for query in photo.queries))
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
    if sum(not image for image in images) * 2 > len(images):
        # 大半参考图取不到时不能归咎于取景，也不能用少量幸存图片排除近似版本。
        return "", "error", ()
    # 两个不同的 CDN 编号也可能返回同一张文件，不能让它为自己作证。
    unique, conflicts = {}, set()
    for row, image in zip(rows, images):
        if image:
            digest = sha256(image).digest()
            if unique.setdefault(digest, (row, image))[0].model != row.model:
                conflicts.add(digest)
    for digest in conflicts:
        unique.pop(digest)
    if not unique:
        return "", "error", ()
    items, images = zip(*unique.values())
    scores, pixels = await asyncio.to_thread(photo.compare, images, cancelled)
    if cancelled():
        return "", "cancelled", ()
    if len(scores) != len(items) or all(value is None for value in scores):
        return "", "error", ()
    count(phone_web_compared=sum(value is not None for value in scores))
    value, status = choose(zip(items, scores), fallback=photo.vector is None)
    if photo.kind == "手柄" and pixels:
        match = await asyncio.to_thread(gamepad_match, photo.image, photo.queries, items, images, scores,
                                        pixels=pixels, cancelled=cancelled)
        if cancelled():
            return "", "cancelled", ()
        if match is not None:
            value, status = match
    return value, status, tuple(zip(items, scores))


async def _gallery(photo, count, cancelled, client):
    """图库不可用时保留另一路已经获得的证据，查询总量与旧版一致。"""
    if not photo.queries:
        return "", "skipped", ()
    count(phone_web_queries=1, phone_web_visual_queries=1, phone_web_vision_fallback=int(photo.vector is None))
    try:
        async with asyncio.timeout(16):
            async with (client or WebSearchClient()).image_batch() as batch:
                return await _download(photo, batch, count, cancelled)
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
    count(phone_reverse_sites=len({site for _, site in result.rows}))
    return result


async def lookup_photo(jpeg, kind_hint, category, count, cancelled, *, client=None, reverse=False):
    """同一张隐私筛查过的开口图并行核对。仅必应模式不创建浏览器、也不上传图片。"""
    try:
        image = await asyncio.to_thread(cloud_crop, jpeg)
        if not image or cancelled():
            return "", "skipped"
        photo = await asyncio.to_thread(prepare, image, kind_hint, category)
        if cancelled():
            return "", "cancelled"
        if not photo.queries and reverse is not True:
            return "", "skipped"
        task = asyncio.create_task(_reverse(photo, count, cancelled)) if reverse is True else None
        try:
            value, status, pairs = await _gallery(photo, count, cancelled, client)
            if cancelled() or status == "cancelled":
                return "", "cancelled"
            sources = await task if task else Sources()
        finally:
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        if cancelled():
            return "", "cancelled"
        # 没有可用的本地品类时，反搜是唯一检索路径。浏览器或网络故障与镜头角度无关。
        if task is not None and status == "skipped":
            status = "error" if sources is None else "miss"
        value, status = reconcile(photo, value, status, pairs, sources or Sources())
        return check_family(photo.queries, value, status) if photo.vector is not None else (value, status)
    except (TimeoutError, OSError, ValueError, subprocess.SubprocessError, RuntimeError):
        return "", "error"
