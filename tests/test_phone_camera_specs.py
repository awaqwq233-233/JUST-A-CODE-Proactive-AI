"""国内相机规格的离线构造、权限、长页定位和实读口答回归。示例质量均为合成数字。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.brain.agent.materials import Materials
from src.brain.agent.phone_jobs import public_summary, web_fallback
from src.brain.agent.phone_quotes import select_quote
from src.omni.phone_receipt import spoken_units, valid_cloud_line
from src.omni.phone_work import _brief
from src.tools import phone_camera_specs as specs, phone_research as research, phone_sources as sources
from src.tools.web_search import SearchCancelled, SearchError, WebSearchClient


SONY = "https://www.sonystyle.com.cn/products/ilc/ilce_7rm4/ilce_7rm4.html"
CANON = "https://www.canon.com.cn/product/r8/"
ASK = "索尼 ILCE-7RM4 机身净重"
EOS = "佳能 EOS R8 机身重量"
TITLE = "索尼ILCE-7RM4_Sony ILCE-7RM4_微单™/单电数码相机|报价,价格,配置,详情-索尼中国在线商城"
CANON_TITLE = "EOS专微相机-EOS R8 - 佳能（中国）"
RAW = "重量 约456g（仅主机）"
EXPECTED = "重量约456克（仅主机）。"
PAIR = "包含电池、存储卡在内，机身仅重约451克（白色约453克）；不包含电池、存储卡，机身仅重约387克（白色约389克）"
TABLE = "重量 约670克（含电池、存储卡）/约568克（仅机身）"
PREFACE = "外形尺寸约126.8×91.5×67.3毫米 "
AFTER = " 工作环境 温度范围 0℃至40℃ 工作湿度范围 不超过85％。"


def html(line=RAW, title=TITLE, *, padding=1000, before=PREFACE, after=AFTER):
    """模拟官网静态页面。前部填充与实际字段无关，末尾保留下一列标题。"""
    return (f"<title>{title}</title><article>{'产品详情。' * padding}{before}"
            f"{line}{after}</article>").encode()


@pytest.fixture
def channel(monkeypatch):
    """在类级替换公网出口，保留真实检索客户端、授权检查、页面解析和摘录排序。"""
    calls = []
    pages = {SONY: html(), CANON: html(TABLE, CANON_TITLE)}

    async def get(self, url, seconds, limit=512 * 1024, rss=False, should_stop=None, *, fixed=False, jpeg=False):
        """不允许跳转、其他主机、图片或带认证数据的通道。"""
        assert fixed and not jpeg and not rss and 0 < seconds <= 8
        assert self.transport is None and self._pictures is None
        calls.append(url)
        value = pages[url]
        if isinstance(value, Exception):
            raise value
        if isinstance(value, tuple):
            return value
        return url, value, "text/html; charset=utf-8"

    def search(self, query, *, should_stop=None):
        """普通搜索没有可核验正文，允许首轮余量继续固定来源。"""
        return {"results": []}

    monkeypatch.setattr(WebSearchClient, "_get", get)
    monkeypatch.setattr(WebSearchClient, "search", search)
    return calls, pages


def lookup(query=ASK, **kwargs):
    """只发起一次有完整原始授权预算的公开资料问题。"""
    return research.research_public(query, attempts=3, **kwargs)


def work_for(digest, query=ASK):
    """建立可核对引用偏移的真实资料，模拟已读摘要和语音公开任务。"""
    record = {"source": {"kind": "phone_voice", "job": "web", "query": query}, "inputs": {}}
    materials = Materials()
    key = materials.add("公开检索 " + query, digest.material(),
                        {"kind": "web", "results": list(digest.entries), "queries": list(digest.attempts),
                         "brief": digest.brief(), "conflict": digest.conflict})
    return key, SimpleNamespace(task=query, allow_web=True, materials=materials,
                                read_ranges={key: [(0, len(digest.material()))]}, record=record,
                                artifacts={}, finished=None, check=Mock(), save=Mock())


@pytest.mark.parametrize("query,url", [
    (ASK, SONY), ("请问 Sony ILCE7RM4 相机的机身有多重？", SONY),
    ("佳能 EOS R8 机身重量是多少克", CANON), ("Canon EOS R8 裸机多重", CANON),
    ("索尼 ILCE-6600 机身重量", SONY.replace("7rm4", "6600")),
    ("佳能 EOS R100 机身净重", CANON.replace("r8", "r100")),
])
def test_body_only_families_build_a_single_canonical_address(query, url):
    """公司、系列和机身属性共同决定公开入口，不发送整句到机构。"""
    assert specs.target_url(query) == url and sources.valid_article(url, url)
    assert sources._plan(query).entry == url


@pytest.mark.parametrize("query", [
    "索尼 ILCE-7RM4K 机身净重", "佳能 EOS R8 Mark II 机身重量", "佳能 EOS R8 V 机身重量",
    "佳能 EOS R8 和 R6 机身重量", "EOS R8 机身重量", "佳能 R8 机身重量", "索尼 ILCE-7RM4 套机重量",
    "ILCE-7RM4 电池重量", "索尼 ILCE-7RM4 镜头重量", "索尼 EOS R8 机身重量", "佳能 EOS R8 电池容量",
    "佳能 EOS R8 机身重量并下载说明书", "我说了不要查索尼 ILCE-7RM4 机身净重", "索尼 ILCE-7RM4 天气",
    "这张照片里是什么型号", "客户李四 佳能 EOS R8 机身重量", "佳能 EOS R8 海外版机身重量",
    "佳能 EOS R8# 机身重量", "佳能 EOS R8\n机身重量", "佳能 EOS R８ 机身重量", "佳能 EOS R8 机身净重 1234",
])
def test_nearby_models_user_information_and_unrelated_intents_send_nothing(channel, query):
    """缺厂商、带版本或外部命令均不得截短后访问。"""
    assert not specs.target_url(query)
    result = asyncio.run(sources.public_sources(WebSearchClient(), query, authorized=True))
    assert not result and not channel[0]


@pytest.mark.parametrize("index,url", [
    (SONY, CANON), (SONY, SONY.replace("7rm4", "7m4")), (CANON, CANON + "?ssid=test"),
    (SONY, SONY.replace("7rm4", "7m4", 1)), (CANON, CANON + "../r10/"),
    (CANON, "https://www.canon.com/product/r8/"), (CANON, CANON.replace("www.", "www.bad.")),
    (SONY, SONY.replace("https://", "http://")), (SONY, SONY + "#test"),
])
def test_reopen_checks_host_model_path_and_index_before_transport(channel, index, url):
    """换域、换型号、追加参数、非加密路径必须在二次访问前拒绝。"""
    assert not sources.valid_article(index, url)
    assert not sources.valid_article(url, url) or specs.valid_page(url)
    with pytest.raises(SearchError):
        WebSearchClient().read_article(index, url)
    assert not channel[0]


@pytest.mark.parametrize("mode", ["other", "subclass", "client", "limited", "opt_out", "already_seen", "stopped"])
def test_supplement_respects_public_scope_and_query_budget(channel, mode):
    """授权只在正式随身公开首查生效，不重复冲击已尝试的网址。"""
    if mode == "other":
        assert not research.research(ASK, attempts=3).entries
    elif mode == "client":
        assert not lookup(client=WebSearchClient()).entries
    elif mode == "limited":
        assert not research.research_public(ASK, attempts=2).entries
    elif mode == "stopped":
        with pytest.raises(SearchCancelled):
            lookup(should_stop=lambda: True)
    else:
        client = type("Stub", (WebSearchClient,), {})() if mode == "subclass" else WebSearchClient()
        result = asyncio.run(sources.public_sources(client, ASK, authorized=mode != "opt_out",
                                                   excluded={SONY} if mode == "already_seen" else ()))
        assert not result
    assert not channel[0]


@pytest.mark.parametrize("mode", ["timeout", "denied", "moved", "wrong_kind", "invalid_bytes", "oversized", "cancelled"])
def test_unusable_site_does_not_force_a_manufacturer_answer(channel, mode):
    """来源未读成时回到原检索，取消绝不可吞。"""
    calls, pages = channel
    pages[SONY] = {"timeout": TimeoutError(), "denied": html(title="请完成安全验证"),
                   "moved": (CANON, html(), "text/html"), "wrong_kind": (SONY, html(), "application/json"),
                   "invalid_bytes": html() + b"\xff", "oversized": html() + b"x" * (512 * 1024),
                   "cancelled": SearchCancelled("取消")}[mode]
    if mode == "cancelled":
        with pytest.raises(SearchCancelled):
            lookup()
    else:
        assert not lookup().entries
    assert calls == [SONY]


@pytest.mark.parametrize("changed", ["7RM5", "7RM4K", "7RM4 II", "7RM4-K", "7RM4 套机", "7RM4与ILCE-7M3"])
def test_title_and_format_must_independently_identify_the_same_model(channel, changed):
    """同一固定网址被替换为新版或配件页时，标题不足即拒绝。"""
    channel[1][SONY] = html(title=TITLE.replace("7RM4", changed))
    assert not lookup().entries


@pytest.mark.parametrize("raw,before,after", [
    (RAW, "并非 ", AFTER), (RAW, "上代索尼ILCE-7M3。", AFTER),
    (RAW, "索尼ILCE-7RM3。" + "产品结构。" * 200, AFTER),
    (RAW, "索尼ILCE-7RM4 Mark II。" + "产品结构。" * 200, AFTER),
    (RAW, "索尼ILCE-7RM4 套机。" + "产品结构。" * 200, AFTER),
    (RAW, PREFACE, "。上述参数有误。"),
    (RAW, PREFACE, "，仅限海外版本。"), (RAW, PREFACE, "，不是这款产品的参数。"),
    ("重量 约421g（含电池）", PREFACE, AFTER), ("重量 约428g", PREFACE, AFTER),
    ("重量 约470g（仅主机）/约481克（套机）", PREFACE, AFTER),
    (TABLE.replace("568", "869"), PREFACE, AFTER), (PAIR.replace("白色", "黑色", 1), "说明。", "。"),
    (RAW + "。" + RAW.replace("456", "457"), PREFACE, AFTER),
    ("<script>" + RAW + "</script>", PREFACE, AFTER), ("<p hidden>" + RAW + "</p>", PREFACE, AFTER),
    ("<div style='display: none'>" + RAW + "</div>", PREFACE, AFTER),
])
def test_field_cannot_escape_conditions_negation_or_hidden_markup(channel, raw, before, after):
    """数字和单位正确也需同代、同口径、无冲突且可见。"""
    channel[1][SONY] = html(raw, before=before, after=after)
    assert not lookup().entries


@pytest.mark.parametrize("query,url,title,raw,before,after,expected", [
    (ASK, SONY, TITLE, RAW, PREFACE, AFTER, EXPECTED),
    (EOS, CANON, CANON_TITLE, TABLE, PREFACE, AFTER, "重量约670克（含电池、存储卡），约568克（仅机身）。"),
    (EOS, CANON, CANON_TITLE, PAIR, "机身体积缩小。", "。", PAIR + "。"),
])
@pytest.mark.parametrize("model", [False, True])
def test_long_page_reaches_read_receipt_with_all_qualifiers(channel, query, url, title, raw, before, after, expected, model):
    """超出普通摘要窗口的真实字段必须带着同页附带条件进入签发器。模型的错误数字不能抢答。"""
    calls, pages = channel
    pages[url] = html(raw, title, padding=2200, before=before, after=after)
    digest = lookup(query)
    assert calls == [url] and digest.brief() == "网页提到，" + expected
    entry, = digest.entries
    assert entry["index_url"] == entry["url"] == url
    assert entry["field_offset"] > 10000 and entry["source_excerpt"] == raw and entry["excerpt"] == expected
    assert len(digest.material()) <= 200
    key, work = work_for(digest, query)
    if model:
        work.finished = {"status": "completed", "answer": "机身净重是999克。", "citations": [key]}
        public_summary(work)
    else:
        assert web_fallback(work)
    result = _brief(work.finished["status"], work.record)
    assert result.local == expected and result.cloud == spoken_units(expected) and valid_cloud_line(result.cloud)


@pytest.mark.parametrize("dimensions", [
    "约130.3mm x 79.7mm x 61.1mm ", "119 毫米 × 83 毫米 × 51 毫米 ",
    "125 x 78 x 48 mm ", "119×79×51 ", "84毫米X90毫米X140毫米 ",
])
def test_dimension_units_may_repeat_across_three_axes(channel, dimensions):
    """规格表会在每一轴标注单位，重量依旧只取之后的明确机身列。"""
    channel[1][SONY] = html("重量 约456g(仅主机）", before="其他 外形尺寸 " + dimensions)
    digest = lookup()
    entry, = digest.entries
    assert entry["source_excerpt"] == "重量 约456g(仅主机）"
    assert entry["claim"] == "重量=456"
    key, work = work_for(digest)
    assert select_quote(work, [key])[0].endswith("克(仅主机）。")


@pytest.mark.parametrize("before", [
    "外形尺寸 120mm × 90 × 60mm ", "重 360g 深 60mm ", "120cm × 90mm × 60mm ",
    "10650×80×40mm ", "70×50mm ", "套机外形尺寸 120mm x 90mm x 60mm ",
])
def test_broken_dimensions_and_kits_are_not_spec_boundaries(channel, before):
    """疑似破损尺寸、混写单位、套机都不能让字段错归到裸机。"""
    channel[1][SONY] = html(before=before)
    assert not lookup().entries


@pytest.mark.parametrize("comma", ["，", "；"])
def test_kit_lens_heading_does_not_mask_a_new_body_paragraph(channel, comma):
    """搭配镜头是上一个标题，另起的同机型段落明确给出两种称重条件时保留原文。"""
    line = PAIR.replace("；", comma)
    channel[1][CANON] = html(line, CANON_TITLE, before="和新款套机镜头配合出行便利 EOS R8握持轻巧。", after="。")
    digest = lookup(EOS)
    entry, = digest.entries
    key, work = work_for(digest, EOS)
    assert entry["source_excerpt"] == line and entry["claim"] == "重量=387,389"
    assert select_quote(work, [key])[0] == line + "。"


@pytest.mark.parametrize("prefix", [
    "与新套机镜头搭配效果好 EOS R9机身便于携带。",
    "与新套机镜头搭配效果好 机身便于携带。",
    "与新套机镜头搭配效果好 EOS R8套机版便于携带。",
    "与新套机镜头搭配效果好 EOS R8 仅限海外版。",
    "与新套机镜头搭配效果好 EOS R8 Mark II 机身易携带。",
    "对比其他套机，与套机镜头搭配出行轻便 EOS R8握持轻巧。",
])
def test_comparison_or_other_model_never_becomes_a_bare_body_claim(channel, prefix):
    """重新出现的型号须完全一致，前后保留的版本限定和套装提示依然有效。"""
    channel[1][CANON] = html(PAIR.replace("；", "，"), CANON_TITLE, before=prefix, after="。")
    assert not lookup(EOS).entries


@pytest.mark.parametrize("mode", ["skip", "query", "raw", "origin", "missing", "offset", "preview"])
def test_eventual_narration_requires_a_full_untampered_read(channel, mode):
    """修改模型、起点、来源、原始字段，或少读末尾一个字，都不能签发旧规格。"""
    digest = lookup()
    key, work = work_for(digest)
    row = work.materials.sources[key]
    entry = row["provenance"]["results"][0]
    assert select_quote(work, [key])[0] == EXPECTED
    if mode == "skip":
        work.read_ranges[key] = [(0, len(row["text"]) - 1)]
    elif mode == "query":
        work.record["source"]["query"] = EOS
    else:
        entry.update({"raw": {"source_excerpt": RAW.replace("456", "457")}, "origin": {"url": CANON},
                      "missing": {"source_excerpt": ""}, "offset": {"field_offset": -1},
                      "preview": {"quality": "摘要"}}[mode])
    assert select_quote(work, [key]) == ("", [])


def test_reopen_retains_only_new_read_ranges_and_the_current_field(channel):
    """模型只引用复读页时，前一次取到的字段不作为这次读过的证据。"""
    key, work = work_for(lookup())
    current = RAW.replace("456", "430")
    channel[1][SONY] = html(current)
    opened = WebSearchClient().read_article(SONY, SONY)
    page = work.materials.add(opened["title"], opened["text"], {"kind": "web_page", "url": opened["url"],
                             "inputs": [key], "result_id": 1, "truncated": opened["truncated"]})
    left = opened["text"].index(current)
    work.read_ranges[page] = [(0, left + len(current) - 1)]
    assert select_quote(work, [page]) == ("", [])
    work.read_ranges[page] = [(0, len(opened["text"]))]
    assert select_quote(work, [page]) == ("", [])
    assert "同一来源" in select_quote(work, [page, key])[0]
    work.read_ranges[key] = [(0, 4)]
    line, cited = select_quote(work, [page])
    assert cited == [page] and "430克" in line and "456克" not in line
    work.materials.sources[page]["provenance"]["result_id"] = 2
    assert select_quote(work, [page]) == ("", [])


def test_long_page_hard_cap_and_clipped_boundaries_remain_strict(channel):
    """长页定位仍有绝对上限，截断恰好落在重量字段之后也不能作答。"""
    channel[1][SONY] = html(padding=5000)
    assert not lookup().entries
    assert not specs.locate(SONY, TITLE, RAW, truncated=True)
    assert not specs.locate(SONY, TITLE, "无关。" * 7000 + RAW + "。")


@pytest.mark.parametrize("mode", ["direct", "timeout", "different", "hidden", "cancel", "ordinary", "limited"])
def test_existing_search_hit_uses_same_evidence_without_second_site_visit(monkeypatch, mode):
    """搜索已读过的 URL 只能请求一次，仍需核对长文尾部、固定来源和已授权调用范围。"""
    touched, stopped = [], []

    async def rss(self, query, host, **kwargs):
        """模拟普通检索提供了规范厂商网址，但搜索摘要误报了重量。"""
        return [dict(id=1, url=SONY, title=TITLE, snippet="索尼 ILCE-7RM4 机身净重为123克。")]

    async def fetch(self, url, seconds, *args, **kwargs):
        """只接受被索引命中的厂商网址，绝不访问真实网络。"""
        assert url == SONY
        touched.append(kwargs.get("fixed", False))
        if mode == "timeout":
            raise SearchError("超时")
        if mode == "cancel":
            stopped.append(True)
        if mode == "hidden":
            return url, html("<div style='visibility:hidden'>" + RAW + "</div>"), "text/html"
        return CANON if mode == "different" else url, html(), "text/html; charset=utf-8"

    monkeypatch.setattr(WebSearchClient, "rss_results", rss)
    monkeypatch.setattr(WebSearchClient, "_get", fetch)
    if mode == "cancel":
        with pytest.raises(SearchCancelled):
            lookup(should_stop=lambda: bool(stopped))
    elif mode in {"ordinary", "limited"}:
        routine = research.research if mode == "ordinary" else research.research_public
        output = routine(ASK, attempts=3 if mode == "ordinary" else 1)
        assert touched == [False] and all("field_offset" not in item for item in output.entries)
        return
    else:
        output = lookup()
        assert output.brief() == ("网页提到，" + EXPECTED if mode == "direct" else "")
    assert touched == [True]


@pytest.mark.parametrize("untrusted", [
    "<div style='display:none'>重量 约678g（仅主机）</div>",
    "<template>重量 约678g（仅主机）</template>",
    "<iframe>重量 约678g（仅主机）</iframe>",
    "<p aria-hidden='true'>重量 约678g（仅主机）</p>",
    "<span title='重量 约678g（仅主机）'></span>",
])
def test_reopened_page_cannot_reintroduce_hidden_fields(channel, untrusted):
    """按编号复读时，隐藏正文、嵌套页面和悬停提示都不能当成已见的规格。"""
    channel[1][SONY] = html(untrusted + RAW)
    opened = WebSearchClient().read_article(SONY, SONY)
    assert "678g" not in opened["text"] and RAW in opened["text"]


def test_reopened_different_camera_is_rejected_at_source(channel):
    """换了型号的正文不得挂在原题名下。"""
    channel[1][SONY] = html(title=CANON_TITLE)
    with pytest.raises(SearchError):
        WebSearchClient().read_article(SONY, SONY)
