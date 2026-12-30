"""把手机公开查询的完整已读原句交给耳机。核对目标、引用范围、分歧及签发后的口语长度。"""
from __future__ import annotations

from dataclasses import dataclass
import re
from urllib.parse import urlsplit

from src.omni.phone_receipt import receipt, spoken_units
from src.tools import phone_camera_specs
from src.tools.phone_excerpts import resolve
from src.tools.phone_length_evidence import verify_lengths
from src.tools.phone_public_fields import indexed_parent, read_field, verified_field
from src.tools.phone_research import can_relay, claims_disagree, focus_quote, quote_claim, subject_question
from src.tools.phone_venues import Hours, compare, matches_scope, read_hours, visit
from src.tools.web_search import SearchError, public_url
from .action_policy import scope
from .boundary import AgentRefused
from .phone_delivery import delivery_query, needs_file, public_topic


_CONFLICT = re.compile(r"互相矛盾|相互矛盾|有分歧|相冲突|(?:数据|来源|说法|结果|资料|数字|参数).{0,6}(?:不同|不一|冲突|矛盾|有出入)")
_ABSTAIN = re.compile(r"缺乏|(?:证据|资料|依据|信息)不足|[查找搜]不到|(?:没[有能]?|未能?)[查找搜]到|"
                      r"(?:无法|不能|没法|未能?|不[能敢]?)(?:确认|确定|核实|证实)")
_PREFIX = re.compile(r"^(?:根据(?:公开|官网|网页|搜索|已读|相关)?(?:资料|原文|结果)|核对结果为|"
                     r"(?:搜索|网页)?(?:结果|摘要|资料)(?:表明|显示|提到)|查到的(?:结果|资料)是|"
                     r"(?:我)?查到|(?:原文|官网|网页)(?:说|显示|提到))[,，:： ]*")
_CAUTION = "不同来源的说法不一致，相关资料已放在任务详情里。"
_END = re.compile(r"[。！？!?]|\.(?=\s+[A-Z])|[\r\n]+|\Z")
_REPEATED_SPEC = re.compile(
    r"(?P<value>(?:约|最长|可达|至少|不超过)?\s*\d{1,3}(?:\.\d{1,2})?\s*(?:小时|分钟))\s+"
    r"(?P<field>电池续航|续航时间|连续播放时间|播放时间|通话时间)\s+"
    r"(?P<condition>(?:开启|关闭)(?:主动)?降噪(?:功能)?|(?:主动)?降噪(?:开启|关闭))\s+(?P=field)[。.]?"
)
_HEADLINE = re.compile(r"^[一-龥]{2,8}[：:]\s*[一-龥]{2,18}\s+[一-龥]{2,}|(?:\[\d{1,3}\]\s*){2,}")
_CROSS_REFERENCE = re.compile(
    r"(?:详?见|参阅|参考|请看|如)(?:[上下]文|[上下]图|[上下]表|附图|附表)|"
    r"(?:[上下]文|[上下]图|[上下]表)(?:将|会|已|中)?(?:详细)?(?:讲解|详解|说明|解释|提到|所示|所述)")
_STORE = r"(?:防潮|防霉|避光)?(?:保存|储存|贮存|存放|储藏)"
_STORAGE_ASK = re.compile(
    r"(?P<name>[一-龥]{2,12}?)(?:开封后|开袋后|拆封后)?(?:应当?|要|该)?(?:如何|怎么|怎样|的)?"
    + _STORE + r"(?:方法|要点|技巧|好|呢)?|(?:如何|怎么|怎样)" + _STORE + r"(?P<after>[一-龥]{2,12})")
_OPTIONAL_COLD = re.compile(
    r"(?:若|如(?:果)?)(?:需(?:要)?|希望|想要?)(?:短期|临时|短时)(?:保鲜|保存|储存|存放)"
    r"(?:（(?:不超过|最多|至多)?\d{1,3}(?:小时|天|周|个月)）)?，(?:也)?可(?:以|选择|考虑)?"
    r"(?:密封后|密封再)?(?P<mode>冷冻|冷藏)(?:（-?\d{1,2}(?:℃|°C)(?:以下|以上)?）)?"
    r"(?:，(?:但|同时)?(?:需|要|应)?注意：(?P=mode)(?P<notes>[^；;。]+))?。")
_COLD_NOTES = re.compile(
    r"(?:仅|只能|可(?:以)?)(?:延缓|减缓|减慢|减少|延长|降低|抑制)[一-龥]{2,12}"
    r"(?:，(?:仍)?(?:无法|难以)(?:完全)?(?:阻止|避免|防止|消除)[一-龥]{2,12})?"
    r"(?:，(?:且|并)?(?:取出|解冻|取用)后[一-龥]{2,24}(?:，(?:减少|防止|避免|减轻)[一-龥]{2,14})?)?")
_MEASURE = r"(?:海拔高(?:度)?|海拔|高程|高度|长度|宽度|里程|面积|容量|重量|总长|总面积)"
_MEASURE_ASK = re.compile(_MEASURE + r"|多高|多长|多宽|多大|多重|多少(?:米|公里|千米|吨)")
_CREDIT = re.compile(r"谁|何人|哪[个家方些]|单位|来源|日期|哪天|何时|什么时候|机构|作者|出处|署名|发布方|报道者|记者")
_PUBLISHED = re.compile(
    r"(?P<byline>[一-龥]{2,4}[：:]\s*(?:[一-龥]{1,4}(?:认可|公布|发布|宣布|确认)\s+)?)"
    rf"(?P<subject>[一-龥]{{2,12}}?)(?P<field>{_MEASURE})(?:包括|包含)(?P<scope>[一-龥]{{2,12}})\s+"
    r"而?(?P<when>(?:此次|本次|这次|本轮|最新)(?:公布|发布|测定|测量|披露)的)"
    rf"(?P=subject)(?P<metric>{_MEASURE})(?:数据|数值)?"
    r"(?P<value>(?:约|接近|超过|不足|不超过)?\s*\d+(?:\.\d+)?\s*(?:厘米|千米|公里|平方米|公顷|米|升|千克|吨))"
    r"是(?P<detail>(?:包含|包括)[一-龥]{2,30}(?:[，,](?:并非|不是|不含|不包括)[一-龥]{2,20})?。)"
)
_ALIASES = re.compile(
    r"(?P<name>[一-龥]{2,12})，(?:又称|又叫|俗称|亦称)[一-龥、（）]{1,24}，(?:简称[一-龥]{1,8}，)?"
    r"(?P<reason>是[^，。]{2,22}，(?:当|因为|由于|在|其形成原因)[^。]{8,90}。)"
)
_CAUSAL = re.compile(r"(?:为什么|为何)(?:会|能)?(?:出现|产生|形成)?|(?:是)?(?:如何|怎么)形成的?|形成原因|形成原理")
_ENUMERATION = re.compile(
    r"(?P<lead>(?:(?:由|从)[一-龥]{1,5}(?:至|到)[一-龥]{1,5})?(?:呈|分为|包括|具有))"
    r"(?P<items>[一-龥]{1,6}(?:、[一-龥]{1,6}){2,8})\s*"
    r"(?P<count>[三四五六七八九3-9])种(?P<kind>颜色|形态|类型|样式|形状|形式)。"
)
_UNCERTAIN = re.compile(r"假|拟|暂|计划|预|网传|曾|旧|仅|限|如果|除非|可能|据说|否认|误|未|非|不|谣|传言|"
                        r"初步|演示|模拟|示例|测试|估计|猜测|待定|推测|保留|怀疑|争议|质疑|尚|过去|提醒|风险|广告|"
                        r"季|时段|地区|部分|周末|年度?|节日|适用|版本|模式|范围|条件")


def _measurement(match):
    """只合并重复报道的标题和正文。主题、测量口径、范围说明必须在正式公布的原话里再次出现。"""
    if _UNCERTAIN.search(match["byline"]):
        return ""
    heights = {"海拔高", "海拔高度", "海拔", "高程", "高度"}
    if match["field"] != match["metric"] and not {match["field"], match["metric"]} <= heights:
        return ""
    scope = re.split("[，,]", match["detail"], maxsplit=1)[0].replace("的", "")
    if match["scope"] not in scope or _UNCERTAIN.search(scope):
        return ""
    amount = match["value"].strip()
    if amount.startswith("约"):
        amount = "约为" + amount[1:].lstrip()
    elif amount[0].isdecimal():
        amount = "为" + amount
    return f'{match["when"]}{match["subject"]}{match["metric"]}{amount}，{match["detail"]}'


def _reason(line, query):
    """单独问成因才略过别名和结尾的分类举例，分类须有可逐项比对的原文总数，数量、方向照读。"""
    name = _CAUSAL.sub("", query).strip(" ？?。")
    if not re.fullmatch(r"[一-龥]{2,12}", name) or not line.startswith(name):
        return line
    if (alias := _ALIASES.fullmatch(line)) and name == alias["name"]:
        if not _UNCERTAIN.search(line[:alias.start("reason")]):
            line = name + alias["reason"]
    cause, _, tail = line.rpartition("，")
    if not re.search(r"形成|产生|导致|造成|引起", cause) or _UNCERTAIN.search(tail):
        return line
    if group := _ENUMERATION.fullmatch(tail):
        entries = group["items"].split("、")
        count = group["count"]
        size = int(count) if count.isdecimal() else "零一二三四五六七八九".index(count)
        if len(entries) == len(set(entries)) == size:
            return f'{cause}，{group["lead"]}{count}种{group["kind"]}。'
    return line


def _storage_step(line, query, preview):
    """仅在常规保存建议过长时，略去自带条件和操作的可选低温方案。原句、后段和保留段须分别核验。"""
    head, _, tail = line.partition("；")
    full = ("搜索摘要提到，" if preview else "") + line
    if not tail or len(spoken_units(full)) <= 112:
        return line
    ask = _STORAGE_ASK.fullmatch(re.sub(r"\s+", "", query).strip("。？?"))
    name = (ask["name"] or ask["after"]) if ask else ""
    if not name or name not in head or re.search(r"冷[藏冻]|保鲜|多久|[长短]期|期限|温度|冰箱|几天", query):
        return line
    if (not re.fullmatch(r"[一-龥、， ]+", head)
            or not re.search(r"(?:应|宜|建议|需要|最好|要)[^，]{0,18}(?:密封|避光|阴凉|干燥)", head)
            or _UNCERTAIN.search(head) or re.search(r"若|虽然|冷冻|冷藏|说法|冰箱", head)):
        return line
    branch = _OPTIONAL_COLD.fullmatch(tail.replace(" ", ""))
    if not branch or not _spoken(tail):
        return line
    if notes := branch["notes"]:
        # 只接受描述低温方案效果和取出后处理的说明。不能省掉对前一个方案的修正或限制。
        if (not _COLD_NOTES.fullmatch(notes) or name in notes
                or re.search(r"上述|以上|前[者述文面]|常温|密封|干燥|阴凉|避光|例外|除非|否则|不|必须|禁止|才可|限于|风险", notes)):
            return line
    return head + "。"


def _narration(text, query, title, claim, *, preview=False):
    """只对原文已通过的确定句式整理排版，再以同一问题、标题和结论复核，不接受模型提供的新文字。"""
    line = re.sub(r"(?<=[，；：])\s+(?=[一-龥])", "", text)
    measured = ""
    if _MEASURE_ASK.search(query) and not _CREDIT.search(query) and (report := _PUBLISHED.fullmatch(line)):
        measured = _measurement(report)
        line = measured or line
    elif _CAUSAL.search(query):
        line = _reason(line, query)
    elif not claim and "；" in line:
        line = _storage_step(line, query, preview)
    elif re.search(r"实行(?:每)?(?:周|星期)[一二三四五六日天末](?:全天|上午|下午)?"
                   r"(?:闭馆|闭园|休馆|闭市|休市|开放)的措施。$", line):
        line = line.removesuffix("的措施。") + "。"
    if line == text or not focus_quote(query, line, title) or quote_claim(query, line, title) != claim:
        return text, claim
    if measured and not claim:
        # “不是另一种口径”不会否定前面的测量数值。仅用于发现矛盾，永远不能单独播出这个片段。
        claim = quote_claim(query, measured.partition("，")[0] + "。", title)
    return line, claim


def _spec_sentence(text):
    """只重排完整匹配且表头重复的单个规格值，不改数字、限定词、条件及原始引文。"""
    spec = _REPEATED_SPEC.fullmatch(text)
    if not spec:
        return text
    value = re.sub(r"\s", "", spec["value"])
    return f'{spec["condition"]}时，{spec["field"]}{value}。'


def _spoken(line):
    """本机保留原句，云端只允许签发器的等义单位读法。前缀、比较符和尾音需要同时容纳。"""
    if not can_relay(line):
        return ""
    spoken = spoken_units(line)
    if not can_relay(spoken):
        return ""
    result = receipt("partial", line, public=True)
    return line if result.local == line and result.cloud == spoken else ""


@dataclass(frozen=True, repr=False)
class Quote:
    """保留原始摘录、证据编号和来源类型，网页标题与模型回答都不能替代摘录。"""

    key: str
    text: str
    preview: bool
    preferred: bool = False
    focused: bool = False
    query: str = ""
    claim: str = ""
    host: str = ""
    narration: str = ""
    side: Hours | None = None
    url: str = ""
    partial_field: bool = False

    def speak(self, *, direct=False):
        """有原问题且已核对的正文可以直接作答。搜索摘要始终标记来源，保留未经整理的原始引文。"""
        if self.side:
            return ""
        line = self.text
        if self.focused and self.query:
            line = _spec_sentence(self.narration or line)
            direct = direct and not _HEADLINE.search(line)
        prefix = "搜索摘要提到，" if self.preview else "" if direct else "网页提到，"
        return _spoken(prefix + line)


def _covered(start, end, ranges):
    """允许跨相邻已读页的完整原句，存在一个未读字也不能视作全句。"""
    for left, right in sorted(ranges):
        if left > start:
            break
        start = max(start, right)
        if start >= end:
            return True
    return False


def public_lookup(tools, citations=None):
    """只准公开查询和读全本次候选资料的公开视觉查询。笔记、私有输入及制件不会进入这里。"""
    return (not tools.artifacts and not needs_file(tools.task)
            and public_evidence(tools, citations))


def public_evidence(tools, citations=None, *, published=False):
    """检查能否检索或引用公开来源。要求制件时仍须生成并验证文件，不能仅靠检索代交。"""
    source = tools.record["source"]
    if (tools.allow_web is not True or scope(tools.record) or any(tools.record["inputs"].values())
            or source.get("memory_refs") or tools.record.get("notes") or getattr(tools.materials, "paths", {})
            or any(row.get("provenance", {}).get("kind") in {"wechat", "file", "text", "user_text", "supplement"}
                   for row in tools.materials.sources.values())):
        return False
    if source.get("job") == "web":
        return True
    fact = source.get("view_fact")
    if not fact and published and citations and source.get("job") == "assistant":
        # 公开制件只能在已发布时引用。这个分支不授予首查、补查或大脑离线时直接交付的权限。
        return bool(source.get("lookup") is True and tools.artifacts and tools.record.get("report")
                    and tools.record.get("verification", {}).get("passed") is True
                    and delivery_query(tools.task) and public_topic(source.get("query", ""))
                    and all(row.get("provenance", {}).get("kind") in {"web", "web_page"}
                            for row in tools.materials.sources.values()))
    view = tools.materials.sources.get("V1", {})
    return bool(source.get("job") == "assistant" and source.get("public_view") is True
                and source.get("lookup") is True and fact and view.get("text") == fact
                and view.get("provenance", {}).get("kind") == "phone_view"
                and _covered(0, len(fact), tools.read_ranges.get("V1", ()))
                and (citations is None or "V1" in citations))


def _query(tools, meta):
    """改词后仍以用户原问或受限视觉首查为准。缺少首查时，仅从该条检索或网页的父检索取问题。"""
    source = tools.record["source"]
    original = source.get("view_query" if source.get("view_fact") else "query")
    if original:
        return original
    if meta["kind"] == "web_page":
        parents = meta.get("inputs", ())
        if len(parents) == 1:
            meta = tools.materials.sources.get(parents[0], {}).get("provenance", {})
    attempts = meta.get("queries", ())
    return attempts[0] if attempts else ""


def _origin(meta):
    """同一站点的摘要和正文不能冒充两个独立来源。只比较域名，不访问地址。"""
    try:
        return (urlsplit(meta.get("url", "")).hostname or meta.get("host", "")).lower().removeprefix("www.")
    except (TypeError, ValueError, AttributeError):
        return ""


def _excerpt_read(raw, ranges, item):
    """按检索材料的完整行核对，不能从标题或另一行的型号、否定词中间截取相同子串。"""
    text = item["excerpt"]
    heading = f"{item.get('id', '')} {item['quality']} {item.get('title', '')[:44]}  "
    indexed = item.get("page_field") or item.get("length_role") or item.get("science_article")
    allowed = (heading + text,) if indexed else (text, heading + text)
    for line in re.finditer(r"[^\r\n]+", raw):
        if line[0] in allowed and _covered(line.start(), line.end(), ranges):
            return True
    return False


def _sentences(raw):
    """先按快照中的完整句界定位偏移。小数点和代号中的点保留，句首空白不算未读字。"""
    start = 0
    for boundary in _END.finditer(raw):
        part = raw[start:boundary.end()]
        if text := part.strip():
            left = start + len(part) - len(part.lstrip())
            yield left, left + len(text), text
        start = boundary.end()


def _candidate(key, text, title, query, meta, *, preview=False, preferred=False):
    """按原问复核。旧记录缺少查询词时，只允许已有焦点标记、首选简摘或明确引用的完整原句。"""
    if not can_relay(text) or re.search(r"…|\.{3}|[?？]", text) or (title and not can_relay(title)):
        return None
    if meta.get("page_field"):
        if preview or not (field := verified_field(query, meta)):
            return None
        return Quote(key, text, False, False, True, query, field.claim, _origin(meta),
                     narration=field.answer, partial_field=field.partial)
    if "field_offset" in meta:
        if (preview or not can_relay(meta.get("title")) or not can_relay(meta.get("source_excerpt"))
                or not phone_camera_specs.verified_quote(query, meta)):
            return None
        return Quote(key, text, False, preferred, True, query, meta["claim"], _origin(meta))
    narration = ""
    if meta.get("science_article"):
        from src.tools.phone_public_science import science_article
        if (preview or meta.get("verified_group") is not True or meta.get("source_title") != title
                or meta.get("url") != meta.get("source_url")
                or not science_article(query, title, meta.get("index_url"), meta.get("url"))
                or meta.get("host") != urlsplit(meta["url"]).hostname):
            return None
    proof = resolve(query, text, title) if query else None
    plan = visit(query)
    if not matches_scope(plan, text, title):
        return None
    if meta.get("venue_hours") or meta.get("venue_side"):
        hours = read_hours(plan, text, title)
        if (not hours or hours.text != text or preview or not meta.get("verified_group")
                or meta.get("claim") != hours.claim
                or meta.get("venue_side") != (plan.names[hours.index] if plan.direction else None)):
            return None
        try:
            url = public_url(meta.get("url") or "").split("#", 1)[0]
        except SearchError:
            return None
        return Quote(key, text, False, preferred, True, query, hours.claim, _origin(meta),
                     side=hours if plan.direction else None, url=url)
    if plan and plan.direction and not (proof and proof.text):
        return None
    if meta.get("verified_group") and (not proof or proof.claim != meta.get("claim")):
        return None
    if proof is not None:
        if preview or proof.text != text:
            return None
        return Quote(key, text, False, preferred, True, query, proof.claim, _origin(meta),
                     proof.narration or proof.derived + text)
    if query:
        if not focus_quote(query, text, title):
            return None
        narration, claim = _narration(text, query, title, quote_claim(query, text, title), preview=preview)
    else:
        if not text.endswith(("。", "！", "!", ".")) and meta.get("focused") is not True:
            return None
        claim = meta.get("claim", "") if isinstance(meta.get("claim"), str) else ""
    return Quote(key, text, preview, preferred, bool(query or meta.get("focused") is True),
                 query, claim, _origin(meta), narration)


def _lines(key, row, ranges, query, *, sources):
    """先在原文分句再检查读取范围。网页有截断标记时，末尾不完整的字段不能当作已读规格。"""
    meta, raw = row["provenance"], row["text"]
    if meta["kind"] == "web":
        items = meta.get("results", ())
        lengths = [item for item in items if item.get("length_role")]
        # 两侧的标题与原文都必须在本次已读范围内。不允许未读的旁证或另一任务的页面补齐。
        if (lengths and (checked := verify_lengths(query, lengths))
                and all(_excerpt_read(raw, ranges, field) for field in lengths)):
            main = next(field for field in lengths if field["length_role"] == "总长")
            yield Quote(key, main["excerpt"], preview=False, focused=True, query=query, claim=checked[0],
                        host=_origin(main), narration=checked[1])
        for item in items:
            text, quality = item.get("excerpt"), item.get("quality")
            if (item.get("length_role") or not isinstance(text, str) or not text or quality not in ("正文", "摘要")
                    or item.get("focused", True) is not True
                    or not _excerpt_read(raw, ranges, item)):
                continue
            prefix = "网页提到，" if quality == "正文" else "搜索摘要提到，"
            if quote := _candidate(key, text, item.get("title", "")[:44], query, item,
                                   preview=quality == "摘要", preferred=prefix + text == meta.get("brief")):
                yield quote
    elif meta["kind"] == "web_page":
        url = meta.get("url")
        if phone_camera_specs.valid_page(url) and url == phone_camera_specs.target_url(query):
            # 单独引用复读页，必须以这次打开的正文和实际已读范围为准，不能借用上次检索的数字。
            inputs = meta.get("inputs") or ()
            index = sources.get(inputs[0], {}).get("provenance", {}) if len(inputs) == 1 else {}
            if index.get("kind") != "web" or not any(
                    item.get("id") == meta.get("result_id") and phone_camera_specs.verified_quote(query, item)
                    for item in index.get("results", ())):
                return
            title = row.get("title", "")
            field = phone_camera_specs.locate(url, title, raw, truncated=bool(meta.get("truncated")))
            if (field and can_relay(title) and can_relay(field.excerpt)
                    and _covered(field.start, field.start + len(field.source), ranges)):
                yield Quote(key, field.excerpt, False, False, True, query,
                            phone_camera_specs.claim(field.excerpt), _origin(meta))
            return
        # 先核同一份正文的全部条件，再验证每个字的读取范围。不能拿已读的第一句代替未读例外。
        title = row.get("title", "")
        clipped = bool(meta.get("truncated"))
        # 复读页的换行是文本块分隔符，每个换行只替换成一个空格，以保留原始字符范围。
        if field := read_field(query, raw, title, clipped=clipped):
            offset = raw.replace("\n", " ").find(field.text)
            if (indexed_parent(query, title, meta, sources)
                    and raw.startswith(title + "\n") and _covered(0, len(title), ranges)
                    and offset > len(title) and _covered(offset, offset + len(field.text), ranges)):
                yield Quote(key, field.text, False, False, True, query, field.claim, _origin(meta),
                            narration=field.answer, partial_field=field.partial)
            return
        proof = resolve(query, raw, title, clipped=clipped)
        plan = visit(query)
        if not matches_scope(plan, raw, title):
            return
        if plan and not (proof and proof.text):
            if hour := read_hours(plan, raw, title, clipped=clipped):
                offset = raw.find(hour.text)
                info = dict(meta, verified_group=True, venue_hours=True, claim=hour.claim,
                            venue_side=plan.names[hour.index] if plan.direction else None)
                if offset >= 0 and _covered(offset, offset + len(hour.text), ranges):
                    if quote := _candidate(key, hour.text, title, query, info):
                        yield quote
                return
            if plan.direction:
                return
        if proof is not None:
            offset = raw.find(proof.text)
            if proof.text and offset >= 0 and _covered(offset, offset + len(proof.text), ranges):
                if quote := _candidate(key, proof.text, row.get("title", ""), query, meta):
                    yield quote
            return
        cutoff = len(raw.rstrip()) if meta.get("truncated") else None
        for start, end, text in _sentences(raw):
            if not _covered(start, end, ranges):
                continue
            if end == cutoff and not text.endswith(("。", "！", "!")):
                continue
            if quote := _candidate(key, text, row.get("title", ""), query, meta):
                yield quote


def _dispute(quotes, attributed=()):
    """独立来源中只比较同题的数值或相反判断。同站不声称有两个来源，等值换算不算分歧。"""
    same_site = ()
    for index, left in enumerate(quotes):
        if not left.claim and left.text not in attributed:
            continue
        for right in quotes[index + 1:]:
            if left.query != right.query or left.text == right.text:
                continue
            if (left.host or left.key) == (right.host or right.key):
                if claims_disagree(left.claim, right.claim):
                    same_site = left, right
            elif claims_disagree(left.claim, right.claim):
                return left, right
            elif (not left.claim or not right.claim) and left.text in attributed and right.text in attributed:
                # 没有可比数值的叙述性分歧，模型也必须明确引用两条完整原句。
                return left, right
    return same_site


def _conflicts(quotes):
    """两条原句和分歧说明均可完整签发才同时播报。超长、非公开或未读全时绝不只念一方。"""
    a, b = quotes
    if (a.host or a.key) == (b.host or b.key):
        return "同一来源的说法不一致，需要先核对适用条件。"
    if a.preview != b.preview:
        a, b = (b, a) if a.preview else (a, b)
        intro, other = "两处说法不一致。网页提到，", "搜索摘要提到，"
    else:
        intro, other = ("搜索摘要有分歧。" if a.preview else "两处来源说法不一致。"), ""
    pause = "" if a.text.endswith(("。", "！", "!")) else "。"
    return _spoken(intro + a.text + pause + other + b.text) or _CAUTION


def _omitted_dispute(tools, cited, quotes):
    """模型漏引了同题的另一条已读结论时，只否决单边播报，不从未引用的材料中补读任何内容。"""
    claims = {}
    for quote in quotes:
        if quote.query and quote.claim:
            claims.setdefault(quote.query, set()).add(quote.claim)
    if not claims:
        return False
    for key, ranges in tools.read_ranges.items():
        if key in cited or not ranges:
            continue
        row = tools.materials.sources.get(key)
        if not row or row["provenance"].get("kind") not in {"web", "web_page"}:
            continue
        query = _query(tools, row["provenance"])
        if query in claims:
            for other in _lines(key, row, ranges, query, sources=tools.materials.sources):
                if any(claims_disagree(value, other.claim) for value in claims[query]):
                    return True
    return False


def _spoken_choices(quotes, first):
    """先选离开网页仍听得懂的完整句。同等条件下保留模型引用的原句，再按来源和检索首选排序。"""
    choices = []
    for quote in quotes:
        exact = bool(first and first in (quote.text, spoken_units(quote.text)))
        if not (exact or quote.preferred or quote.focused):
            continue
        text = quote.narration or quote.text
        rank = (quote.partial_field, bool(_CROSS_REFERENCE.search(text)), not exact, quote.preview,
                bool(_HEADLINE.search(text)), not quote.preferred, len(text) > 54)
        choices.append((rank, quote, exact))
    for _, quote, exact in sorted(choices, key=lambda choice: choice[0]):
        if line := quote.speak(direct=exact or bool(quote.query)):
            yield quote, line


def _choose_quote(tools, citations, answer=""):
    """优先回答所问的事，保留已核对的数字、条件和否定。只选已引用的整句，不能截掉前后缀。"""
    quotes, conflict = [], []
    cited = dict.fromkeys(citations)
    subject = ""
    source = tools.record["source"]
    if source.get("job") == "assistant" and "V1" in cited and public_lookup(tools, cited):
        # 只从本轮完整读过并引用的画面候选重建物名。网页、转写和模型都不能替用户指认物品。
        from src.omni.phone_receipt import public_subject
        subject = public_subject(source.get("view_fact", ""))
    for key in cited:
        row = tools.materials.sources.get(key)
        if not row or key not in tools.read_ranges:
            continue
        meta = row["provenance"]
        if meta.get("kind") not in {"web", "web_page"}:
            continue
        query = _query(tools, meta)
        if subject and query != subject and not query.startswith(subject + " "):
            continue
        found = list(_lines(key, row, tools.read_ranges[key], query, sources=tools.materials.sources))
        if meta.get("conflict") and found:
            conflict.append(key)
        quotes.extend(found)
    first = re.split(r"(?<=[。！？])|\n", answer.strip(), maxsplit=1)[0].strip()
    first = _PREFIX.sub("", first)
    disputed = _CONFLICT.search(first)
    attributed = {_PREFIX.sub("", text) for _, _, text in _sentences(answer)} if disputed else ()
    pair = _dispute(quotes, attributed)
    if pair:
        return _conflicts(pair), list(dict.fromkeys(q.key for q in pair)), False
    if conflict:
        return _CAUTION, conflict, False
    if disputed or _ABSTAIN.search(first) or _omitted_dispute(tools, cited, quotes):
        return "", [], False
    for left in quotes:
        if not left.side or left.side.index != 0 or not left.url:
            continue
        for right in quotes:
            if (right.side and left.query == right.query and right.url and left.url != right.url
                    and (line := _spoken(compare(visit(left.query), left.side, right.side)))):
                return line, list(dict.fromkeys((left.key, right.key))), False
    for quote, line in _spoken_choices(quotes, first):
        # 听到异步回执时画面可能已变。省略主语的养护、用法、参数都要带上原物名，一起核验口语长度。
        if subject and subject not in line:
            line = _spoken("看起来像" + subject + "。" + line)
        if line:
            return line, [quote.key], quote.partial_field
    return "", [], False


def select_quote(tools, citations, answer=""):
    """向语音回执保留原有的正文、引用编号接口，适用条件缺项已经写进口语。"""
    line, keys, _ = _choose_quote(tools, citations, answer)
    return line, keys


def grounded_arguments(tools, args):
    """结构化公开直答在交付前重算，报告与口语共用相同的已读、引用和分歧检查。"""
    source = tools.record.get("source", {})
    if (args.get("status") not in {"completed", "partial"} or source.get("job") != "web"
            or not source.get("query") or not public_lookup(tools)):
        return args
    cited = [part.strip() for part in args.get("citations", "").split(",") if part.strip()]
    single = subject_question(source["query"])
    for key in cited:
        row = tools.materials.sources.get(key)
        if not row:
            continue
        meta = row["provenance"]
        if meta.get("kind") == "web":
            if not single and not any(item.get("verified_group") for item in meta.get("results", ())):
                continue
        elif meta.get("kind") == "web_page":
            plan = visit(source["query"])
            if (not single and not (plan and plan.direction)
                    and not read_field(source["query"], row["text"], row.get("title", ""),
                                       clipped=bool(meta.get("truncated"))) and
                    resolve(source["query"], row["text"], row.get("title", ""), clipped=bool(meta.get("truncated"))) is None):
                continue
        else:
            continue
        answer, selected, partial = _choose_quote(tools, cited)
        if not answer or not selected:
            raise AgentRefused("请先完整核对并引用原问对应的正文和适用条件")
        return {**args, "answer": answer, "status": "partial" if partial else args["status"]}
    return args


def public_summary(tools):
    """用已引用的公开整句签发播报。即使核对失败，也禁止将未经核对的自由答案直接读给用户。"""
    if (tools.record.get("phone_summary") or tools.finished["status"] not in {"completed", "partial"}
            or not public_lookup(tools, tools.finished.get("citations", []))):
        return
    answer, _ = select_quote(tools, tools.finished.get("citations", []), tools.finished["answer"])
    tools.record["phone_summary"] = {"kind": "public_search", "answer": answer}
