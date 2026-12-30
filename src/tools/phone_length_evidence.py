"""全长证据的双来源核对。只接受本次完整读到的机构正文，不借摘要、相邻项目或页面链接补充数字。"""

from decimal import Decimal
from itertools import combinations
import re
from urllib.parse import urlsplit

from .phone_landmarks import landmark
from .phone_research import _fold, _spoken, can_relay
from .web_search import public_url, SearchError


_LENGTH = r"([1-9]\d{0,5}(?:\.\d{1,4})?|0\.\d{1,4})(千米|公里|km|米|m)"
_PROJECT = r"(?:公路|铁路|高铁|运河|隧道|大桥)"
_SECTION = re.compile(rf"(桥梁|隧道|路基)(?:达|长|为|[1-9]\d{{0,3}}座,)?{_LENGTH},占全长的(\d{{1,3}}(?:\.\d{{1,2}})?)%")
_ROUTE = (r"(?:于?\d{4}年(?:[1-9]月|1[0-2]月)?(?:全线)?(?:开工|竣工|建成|通车)|"
          r"(?:从|自|起自|起于|终止于|止于|经由|经过|到|至)[一-龥]{1,10}(?:站|港|市|县|镇|区|村|桥|路|省)(?:出发)?)")
_DENY = re.compile(r"不实|错误|有误|更正|作废|否认|争议|传闻|传言|说法|已过时|谣言|推翻|假设|示例|举例|"
                   r"改为|延长至|新数据|以.{1,32}为准|参考答案|旧数据|调整为|变更为|更新为|重新测量|修正")
_OTHER = re.compile(r"支线|复线|[一二三四\d](?:期|线|标段)|分段|施工段|改造|旧线|延长|对比|方案|"
                    r"计划|预计|设计值|拟建|近似|约|超过|不足|仅|不到|假如|如果|[?？]")
_TOTAL = re.compile(r"(?:正线|全长|总长度?)(?:为|达|是|约|共|约为)?\d")


def _publisher(url):
    """只在已知机构后缀下比较登记域名。两条不同链接、同一机构的分站均不能算互证。"""
    if not isinstance(url, str) or not url.startswith("https://"):
        return ""
    try:
        if public_url(url) != url:
            return ""
        host = urlsplit(url).hostname or ""
    except (SearchError, TypeError, ValueError):
        return ""
    match = re.search(r"(?:^|\.)([a-z0-9-]+\.(?:gov|org|edu|ac)\.cn)$", host)
    return match[1] if match else ""


def _metres(number, unit):
    """公制单位转为十进制米，同一原文及跨站比较均不做近似舍入。"""
    return Decimal(number) * (1 if unit in {"米", "m"} else 1000)


def _sum(text):
    """正线部分必须同时标明总长、各项长度和占比。只作佐证，不能自行代表一条线路的全长。"""
    row = re.fullmatch(rf"正线(?:全长)?{_LENGTH},其中(.+)", text)
    if not row:
        return None
    total, parts = _metres(row[1], row[2]), {}
    for part in row[3].split(";"):
        item = _SECTION.fullmatch(part)
        if not item or item[1] in parts:
            return None
        value, percentage = _metres(item[2], item[3]), Decimal(item[4])
        precision = Decimal(1).scaleb(percentage.as_tuple().exponent)
        if not 0 < percentage < 100 or abs(value * 100 / total - percentage) > precision / 2:
            return None
        parts[item[1]] = value
    return total if len(parts) >= 2 and sum(parts.values()) == total else None


def _evidence(site, title, raw, official):
    """单个出版者必须给出具名全长或可复算的正线合计。标题只能校验身份，不提供数值。"""
    if not raw.endswith("。") or not can_relay(raw) or _OTHER.search(_fold(raw)):
        return None
    names = {_fold(site.name)}
    if site.name.endswith(("高速铁路", "高铁")):
        stem = _fold(site.name.removesuffix("高速铁路").removesuffix("高铁"))
        if len(stem) >= 2:
            names.update({stem + "高速铁路", stem + "高铁"})
    subject = "(?:" + "|".join(sorted(names)) + ")"
    heading = _fold(title)
    if not re.search(rf"(?:^|[:|_—-])\s*{subject}(?:简介|工程概况|概况)?(?:[-_—|]|$)", heading):
        return None
    # 网页解析可重复收录同一题头。只删核对副本中的逐字题头，原始连续引文不变。
    text = re.sub(r"\s+", "", _fold(raw.removeprefix(title + " ")))[:-1]
    rail = "(?:客运专线)?" if site.name.endswith(("铁路", "高铁")) else ""
    direct = re.fullmatch(
        rf"(?:项目概况|项目简介|工程简介|成果简介)?{subject}{rail},?(?:{_ROUTE},){{0,4}}(?:总长度?|全长)(?:为)?{_LENGTH}", text)
    if direct:
        return "总长", _metres(*direct.groups())
    if (official and site.name.endswith(("铁路", "高铁", "公路"))
            and re.fullmatch(rf"{subject}(?:简介|工程概况|概况)(?:[-_—|].+)?", heading) and (value := _sum(text))):
        return "分项", value
    return None


def length_entry(question, item):
    """仅为原有规则无法单独签发的完整页面保留一条待互证引文，不复制全文或访问新来源。"""
    site = landmark(question)
    if not site or site.field != "全长" or not re.search(_PROJECT + "$", site.name):
        return None
    page = item.get("page") or {}
    text, title, url = page.get("text"), page.get("title"), page.get("url")
    if (page.get("status") != "read" or page.get("truncated") or not isinstance(text, str)
            or not 0 < len(text) < 3500 or item.get("title") != title or not can_relay(title)
            or len(title) > 44 or item.get("url") != url or not (publisher := _publisher(url))
            or _DENY.search(_fold(text)) or _DENY.search(title) or _OTHER.search(_fold(title))):
        return None
    matches = []
    for sentence in re.split(r"(?<=[。！？!?])|[\r\n]+", text.removeprefix(title + " ")):
        raw = sentence.strip()
        if result := _evidence(site, title, raw, publisher.endswith(".gov.cn")):
            matches.append((raw, *result))
        elif _TOTAL.search(normalized := re.sub(r"\s+", "", _fold(raw))):
            # 长线路介绍里的具名桥梁、隧道是附属项目。其余无归属总长、第二总量或改口整页放弃。
            if not (site.name.endswith(("高铁", "铁路", "公路")) and site.name not in raw
                    and re.search(r"(?:大桥|特大桥|隧道),?全长\d", normalized) and len(_TOTAL.findall(normalized)) == 1):
                return None
    if len(matches) != 1:
        return None
    raw, role, metres = matches[0]
    if text.count(raw) != 1:
        return None
    if role == "分项":
        # 省略主语的正线分项不能跨过另一个项目名或改造、分段、对比的标题借用页面主题。
        context = re.sub(r"\s+", "", _fold(text.partition(raw)[0]))
        project = _fold(site.name).replace("高速铁路", "高铁")
        context = context.replace("高速铁路", "高铁").replace(project, "")
        if re.search(r"其他|另一|另有|对比|比较|以下为|二期|改建|复线|支线|旧线|延长线|分段|"
                     r"(?:^|[。:,]|关于|新建|修建)[一-龥]{2,10}(?<!的)(?:高铁|铁路|公路|客运专线)"
                     r"(?:[。:,]|工程|简介|概况|项目|建设|$)", context):
            return None
    return dict(score=218, host=urlsplit(url).hostname, title=title, source_title=title, url=url, source_url=url,
                excerpt=raw, quality="正文", focused=True, verified_group=True, length_role=role,
                claim=f"距离={float(metres):.12g}", retrieved_at=page.get("retrieved_at", ""),
                date_metadata=page.get("date_metadata", {}))


def _independent(a, b):
    """至少一份具名整句、一份政务来源。拒绝同根机构、同一句在换网址或换标点后重复。"""
    left, right = _publisher(a.get("url")), _publisher(b.get("url"))
    if (not left or not right or left.split(".")[0] == right.split(".")[0]
            or not any(x.endswith(".gov.cn") for x in (left, right))
            or "总长" not in (a.get("length_role"), b.get("length_role"))
            or not all(can_relay(r.get("title")) and can_relay(r.get("excerpt")) for r in (a, b))):
        return False
    fields = []
    for row in (a, b):
        folded = _fold(row["excerpt"].removeprefix(row["title"] + " ")).replace("高速铁路", "高铁")
        folded = folded.replace("高铁客运专线", "高铁")
        stripped = re.sub(r"^(?:项目概况|项目简介|工程简介|成果简介)\s*", "", folded)
        stripped = re.sub(rf"(?:总长度?|全长)(?:为)?{_LENGTH}", "全长", re.sub(r"\s+", "", stripped))
        fields.append(re.sub(r"[\W_]+", "", stripped))
    return fields[0] != fields[1]


def paired_rows(candidates):
    """在排序前成对取证。单站线索不占原材料名额，已有独立直接结论优先，矛盾时不新增答案。"""
    candidates = tuple(candidates)
    pending = [row for row in candidates if row.get("length_role")]
    if not pending:
        return candidates
    regular = [row for row in candidates if not row.get("length_role")]
    direct = {row["claim"] for row in regular if row.get("focused") and row.get("claim")}
    if direct:
        if len(direct) == 1 and any(row["claim"] not in direct and row["length_role"] == "总长" for row in pending):
            return []
        return regular
    if len({row["claim"] for row in pending}) == 1:
        for a, b in combinations(pending, 2):
            if _independent(a, b):
                return [a, b, *regular]
    return regular


def verify_lengths(question, rows):
    """签收前在本条已读材料中逐字复算两侧原句，校验标题、链接、域名、口径、单位及同值。"""
    if (len(rows) != 2 or not _independent(*rows) or rows[0].get("id") == rows[1].get("id")
            or not all(type(row.get("id")) is int and 1 <= row["id"] <= 3 for row in rows)):
        return None
    site = landmark(question)
    if not site or site.field != "全长" or not re.search(_PROJECT + "$", site.name):
        return None
    values = set()
    for row in rows:
        title, url = row.get("title"), row.get("url")
        if (row.get("verified_group") is not True or row.get("focused") is not True or row.get("quality") != "正文"
                or not can_relay(title) or len(title) > 44 or title != row.get("source_title")
                or url != row.get("source_url") or urlsplit(url).hostname != row.get("host")
                or _OTHER.search(_fold(title)) or _DENY.search(title) or _DENY.search(row["excerpt"])):
            return None
        item = _evidence(site, title, row["excerpt"], _publisher(url).endswith(".gov.cn"))
        if not item or row.get("length_role") != item[0] or row.get("claim") != f"距离={float(item[1]):.12g}":
            return None
        values.add(item[1])
    if len(values) != 1:
        return None
    metres, = values
    value = metres if site.unit == "米" else metres / 1000
    answer = f"{site.name}全长{format(value.normalize(), 'f')}{site.unit}。"
    if _spoken(answer, "正文"):
        return f"距离={float(metres):.12g}", answer
    return None
