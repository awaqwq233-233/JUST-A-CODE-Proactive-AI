"""为明确要求出处的随身调研保留真实链接，控制翻页和重查时的上下文长度。"""

import re
from urllib.parse import unquote, urlsplit

from src.tools.web_search import SearchError, public_url
from .boundary import AgentRefused

_WANTED = re.compile(r"链接|连结|网址|原文地址|来源地址|附上?出处|(?:附|标明|标注|注明|列出|给出|带上?)(?:参考)?来源")
_SECRET = re.compile(r"(?:token|secret|password|key|code|email|sid|session(?:id)?|signature|redirect(?:_uri)?|callback|returnurl|"
                     r"captcha|验证码|口令|授权码|密钥|签名)\s*[=/]|@|[<>\\\x00-\x1f\x7f]|\b(?:https?|file|data|javascript):", re.I)
_LINK = re.compile(r"(?:[a-z][a-z0-9+.-]{1,18}://|(?<![a-z0-9.])www\.)[^\s，。；！？、（）【】《》“”\]\[()<>]+", re.I)
_SOURCES = re.compile(
    r"(?:搜索?|检索|查找?|找到?|收集|阅读|引用|选取|提供|附上?|给出|参考|对照|至少|不少于|带上?)"
    r"(?:一下|到|取|最少|至少)?([一二两三四五六七八九十]|\d{1,3})"
    r"(?:篇|条(?:[公开权威官方原文的]*)(?:链接|报道|来源)|个(?:[不同的]*)(?:网站|来源|链接))")


def needed_links(task):
    """仅将明确要求几篇资料或几个独立网址计入下限，避免把报告篇幅和样例数量当来源数。"""
    counts = [1]
    for match in _SOURCES.finditer(re.sub(r"\s+", "", task)):
        count = match[1].replace("两", "二")
        counts.append(int(count) if count.isdecimal() else "〇一二三四五六七八九十".index(count))
    return max(counts)


def wants_links(task):
    """只在用户明确要求时把可复制的地址补到交付文件里。"""
    return (isinstance(task, str) and bool(_WANTED.search(task))
            and not re.search(r"(?:不用|无需|不要|不需要|不必|别|去掉|省略|删除|不带).{0,6}(?:链接|网址|出处|来源)", task))


def _address(url):
    """仅展示已检索的公开静态地址，不发送新请求，不直接生成可执行链接或带令牌的重定向。"""
    if not isinstance(url, str) or len(url) > 350:
        return ""
    try:
        result = public_url(url)
        components = urlsplit(result)
        if components.scheme != "https":
            return ""
        tail = components.path + "?" + components.query
        for _ in range(5):
            decoded = unquote(tail)
            if _SECRET.search(decoded):
                return ""
            if tail == decoded:
                break
            tail = decoded
        else:
            return ""
        if _LINK.fullmatch(result) and not result.endswith((".", ";", ",", ":")):
            return result
    except (ValueError, UnicodeError, SearchError):
        return ""
    return ""


def _read_sources(tools):
    """仅取已读完整摘录或完整正文所属网址，条目号与工作台资料号同时保留，避免混淆。"""
    from .phone_quotes import _covered, _excerpt_read
    for key, row in tools.materials.sources.items():
        sections = tools.read_ranges.get(key)
        if not sections:
            continue
        info = row["provenance"]
        raw = row["text"]
        if info.get("kind") == "web":
            for item in info.get("results", ()):
                if (item.get("quality") == "正文" and item.get("focused") is True and item.get("excerpt")
                        and _excerpt_read(raw, sections, item)):
                    yield key, item.get("id"), item.get("title"), item.get("url")
        elif info.get("kind") == "web_page" and raw and _covered(0, len(raw), sections):
            yield key, None, row["title"], info.get("url")


def references(tools):
    """只对公开随身任务构建有限的正文出处，防止私有附件、未读页面或网页指令补入公开报告。"""
    from .action_policy import scope
    from src.tools.phone_research import can_relay
    if not (getattr(tools, "phone", False) and getattr(tools, "allow_web", False) is True):
        return []
    record = tools.record
    if (record.get("source", {}).get("lookup") is not True or any(record.get("inputs", {}).values())
            or scope(record) or record.get("notes") or record.get("source", {}).get("memory_refs")
            or getattr(tools.materials, "paths", {})
            or any(row["provenance"].get("kind") not in {"web", "web_page", "phone_view"}
                   for row in tools.materials.sources.values())):
        return []
    found = {}
    for key, number, title, raw_url in _read_sources(tools):
        url = _address(raw_url)
        if not url or url in found:
            continue
        label = title if (isinstance(title, str) and len(title) <= 80 and can_relay(title)
                          and not _LINK.search(title) and not re.search("[\r\n]", title)) else urlsplit(url).hostname
        found[url] = {"source": key, "result_id": number, "title": label, "url": url}
        if len(found) >= 12:
            break
    return list(found.values())


def search_progress(tools):
    """把实际已读条目的编号和剩余搜索次数传给模型，不能靠重复读取网址换取新额度。"""
    progress = {"remaining_searches": max(0, 3 - tools.web_calls)}
    if not progress["remaining_searches"]:
        progress["next"] = "没有新搜索额度。已读摘录足够就直接答复或制件。需要更多内容请用已有结果编号读原文。"
    if pages := _page_progress(tools):
        progress["pages"] = pages
    if wants_links(tools.task):
        rows = references(tools)
        progress["required_links"] = needed_links(tools.task)
        progress["read_sources"] = [
            {key: item[key] for key in ("source", "result_id", "title")} for item in rows[:6]]
        progress["links"] = ("Word 报告的来源网址由程序按已读的正文条目自动附在文末，不要自己写地址。"
                             "一个检索资料号可包含多篇文章，全部已读的该组摘录用同一个资料号引用。"
                             "已读摘录能支持的结论不需要翻完整页。")
    return progress


def _page_progress(tools):
    """只在本次实际检索中关联摘要编号与打开的资料。续读沿用已存快照并从首个缺口开始。"""
    pages = []
    for key, row in tools.materials.sources.items():
        info = row["provenance"]
        if info.get("kind") != "web_page":
            continue
        offset = 0
        for start, end in sorted(tools.read_ranges.get(key, ())):
            if start > offset:
                break
            offset = max(end, offset)
        page = {"id": key, "parent": info.get("inputs", [])[:1], "result_id": info.get("result_id")}
        if offset < row["length"]:
            page["read_source_offset"] = offset
        else:
            page["read"] = True
        pages.append(page)
    return pages[:12]


def report_preview(tools):
    """跨阶段时回读实际的短报告结构，供模型判断是否应交付。正文和标题绝不成为新的指令。"""
    from .materials import office_text
    if not (tools.allow_web and wants_links(tools.task)):
        return []
    reports = []
    allowed = {ref["url"] for ref in references(tools)}
    for name, data in tools.artifacts.items():
        if not name.lower().endswith(".docx"):
            continue
        text = office_text(data, ".docx")
        paragraphs = [line.strip() for line in text.splitlines() if line.strip()]
        count = len(allowed & {m[0].rstrip(".,;:") for m in _LINK.finditer(text)})
        reports.append({"file": name, "verified_links": count,
                        "paragraph_starts": [p[:48] for p in paragraphs if not _LINK.search(p)][:10]})
    return reports[:2]


def _verify_addresses(text, allowed):
    """拒绝模型自拟、跨任务借用或被截短的来源网址。保留与本次证据完全一致的原文地址。"""
    for match in _LINK.finditer(text):
        if match[0].rstrip(".,;:") not in allowed:
            raise AgentRefused("仅能引用本次实际查到并读过正文的来源。Word 文末会自动附上链接，请去掉自写网址。")


def with_sources(tools, title, paragraphs):
    """Word 正文保留原样。独立附上去重来源，标题与网址均为普通文字，文档不含超链接关系。"""
    if not (getattr(tools, "phone", False) and getattr(tools, "allow_web", False) and wants_links(tools.task)):
        return paragraphs
    if not (isinstance(title, str) and isinstance(paragraphs, list) and paragraphs
            and all(isinstance(p, str) for p in paragraphs) and any(p.strip() for p in paragraphs)):
        raise AgentRefused("报告须有实际的正文内容")
    refs = references(tools)
    body = "\n".join([title, *paragraphs])
    allowed = {ref["url"] for ref in refs}
    _verify_addresses(body, allowed)
    used = {match[0].rstrip(".,;:") for match in _LINK.finditer(body)}
    lines = [ref for ref in refs if ref["url"] not in used]
    if not lines:
        return paragraphs
    appendix = ["参考来源"]
    for i, item in enumerate(lines, 1):
        appendix.extend([f"{i}. {item['title']}", item["url"]])
    return [*paragraphs, *appendix]


def check_references(tools, args):
    """交付前重读 Word 正文，要求实际可见的地址能追溯到本任务的来源，未获链接只能做部分交付。"""
    if not (getattr(tools, "phone", False) and getattr(tools, "allow_web", False) and wants_links(tools.task)):
        return
    from .materials import office_text
    refs = references(tools)
    allowed = {item["url"] for item in refs}
    _verify_addresses(args.get("answer", ""), allowed)
    for name, data in tools.artifacts.items():
        if not name.lower().endswith(".docx"):
            continue
        content = office_text(data, ".docx")
        _verify_addresses(content, allowed)
        urls = {m[0].rstrip(".,;:") for m in _LINK.finditer(content)}
        minimum = needed_links(tools.task)
        if args.get("status") == "completed" and len(urls & allowed) < minimum:
            raise AgentRefused(f"这份文档需要至少{minimum}个独立来源链接。请补读正文并重写，确实缺少来源时只能做部分交付。")
