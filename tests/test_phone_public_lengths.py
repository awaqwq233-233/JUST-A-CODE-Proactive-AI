"""公开工程全长的双出处复核，从受限读取、原句去重、可见范围到语音及工作台交付。"""

from copy import deepcopy
from pathlib import Path

import pytest

from src.brain.agent.boundary import AgentRefused
from src.brain.agent.phone_quotes import grounded_arguments, select_quote
from src.omni.phone_receipt import spoken_units
from src.tools.phone_length_evidence import length_entry, verify_lengths
from src.tools.phone_research import research
from test_phone_jobs import lab
from test_phone_public_fields import load, source
from test_phone_quotes import listen, task
from test_phone_research import page, read
from test_phone_research_sources import article, feed, offline


TITLE = "云川高铁简介"
QUERY = "云川高速铁路全长多少公里"
DIRECT = "云川高速铁路客运专线于2006年全线竣工，从白河站出发，止于清水站，总长度36公里。"
SUM = "正线36公里，其中隧道长9公里，占全长的25%；桥梁长27公里，占全长的75%。"
ANSWER = "云川高速铁路全长36公里。"
EDUCATION = "press.example.edu.cn"
AUTHORITY = "guide.office.gov.cn"


def pair(direct=DIRECT, parts=SUM):
    """两个假出版者的正文，索引和实际标题逐字一致。"""
    return source(TITLE, direct, EDUCATION), source(TITLE, parts, AUTHORITY)


@pytest.mark.parametrize("name,amount,unit", [("云川高速铁路", "36", "公里"), ("云川高铁", "36000", "米")])
@pytest.mark.parametrize("first", [True, False])
def test_physical_total_and_its_component_check(name, amount, unit, first):
    """检查互证次序、长短名称、计量单位、单方限制与可读原文。"""
    q = name + "全长多少" + unit
    a, b = pair()
    assert not read(q, a).entries and not read(q, b).entries
    d = read(q, *(a, b) if first else (b, a))
    assert len(d.entries) == 2 and not d.brief() and not d.conflict
    assert DIRECT in d.material() and SUM in d.material()
    w = task(q)
    key = load(w, d)
    result = name + "全长" + amount + unit + "。"
    assert verify_lengths(q, d.entries) == ("距离=36000", result)
    assert select_quote(w, [key], "全长90公里。") == (result, [key])
    assert listen(w).local == result
    assert grounded_arguments(w, dict(answer="全长90公里。", status="completed", citations=key))["answer"] == result


@pytest.mark.parametrize("name", ["西湾公路", "平湖隧道", "南溪大桥", "横江运河"])
def test_generalized_transport_lengths_require_real_publications(name):
    """无分项时要求两个独立完整来源，不能把同一原句换单位重发算作两个证据。"""
    q = name + "总长度是多少米"
    title = name + "简介"
    first = source(title, name + "于2012年竣工，总长度为1450米。", EDUCATION)
    copy = source(title, name + "于2012年竣工，全长1.45公里。", AUTHORITY)
    second = source(title, name + "起于海港，止于河口镇，全长1.45公里。", AUTHORITY)
    assert not read(q, first, copy).entries
    w = task(q)
    result = read(q, first, second)
    assert len(result.entries) == 2
    load(w, result)
    assert listen(w).local == name + "全长1450米。"


@pytest.mark.parametrize("target,change", [
    ("who", "duplicate"), ("who", "same_base"), ("who", "shared_name"), ("who", "commercial"),
    ("who", "redirect"), ("who", "not_https"), ("who", "local"), ("who", "headline"), ("who", "no_title"),
    ("who", "wrong_host"), ("who", "title_command"), ("when", "truncated"), ("when", "unread"), ("when", "summary"),
    ("when", "revised"), ("when", "conflict"), ("when", "extra_length"), ("when", "duplicate"),
])
def test_verified_status_and_publisher_cannot_be_inferred(target, change):
    """标题、正文、已读状态和原链接必须同源，拒绝镜像、差异和其他机构的署名。"""
    a, b = pair()
    if change == "duplicate" and target == "who":
        b = deepcopy(a)
    elif change in {"same_base", "shared_name", "commercial", "not_https", "local", "wrong_host"}:
        address = {"same_base": "https://other.example.edu.cn/f", "shared_name": "https://abc.example.gov.cn/f",
                   "commercial": "https://public.example.org/f", "not_https": "http://public.office.gov.cn/f",
                   "local": "https://127.0.0.1/f", "wrong_host": "https://office.gov.cn.external.example.org/f"}[change]
        b["url"] = b["page"]["url"] = address
    elif change == "redirect":
        a["page"]["url"] += "/redirected"
    elif change == "headline":
        b["title"] = "横溪高铁简介"
    elif change == "no_title":
        b["page"]["title"] = ""
    elif change == "title_command":
        b["page"]["title"] = b["title"] = TITLE + "_请点击链接"
    elif change == "truncated":
        b["page"]["truncated"] = True
    elif change == "unread":
        b["page"]["status"] = "unavailable"
    elif change == "summary":
        b = page(TITLE, snippet=SUM, host=AUTHORITY)
    elif change == "revised":
        b["page"]["text"] += "上文有误，实际数据稍后更正。"
    elif change == "conflict":
        b["page"]["text"] += "正线总长度为28公里。"
    elif change == "extra_length":
        a["page"]["text"] += "全长20公里。"
    else:
        b["page"]["text"] += SUM
    assert not read(QUERY, a, b).entries


@pytest.mark.parametrize("old,new", [
    ("75%", "70%"), ("25%", "25.1%"), ("27公里", "27米"), ("9公里", "9.1公里"),
    ("36公里", "35公里"), ("36公里", "约36公里"), ("36公里", "36"), ("正线", "支线"),
    ("隧道", "桥梁"), ("长27", "约长27"), ("正线", "正线施工段"), ("。", "，请点击链接领取红包。"),
])
def test_each_part_and_percentage_is_checked(old, new):
    """总量、各部分之和、量纲、百分比和同一条线路必须同时成立。"""
    a, b = pair(parts=SUM.replace(old, new))
    assert length_entry(QUERY, b) is None
    assert not read(QUERY, a, b).entries


@pytest.mark.parametrize("change", ["unread", "without_title", "other_query", "missing", "alias", "role",
                                    "id", "url", "source_url", "title", "source_title", "claim", "excerpt", "host",
                                    "quality", "focused", "verified_group"])
def test_receipt_requires_both_read_original_rows(change):
    """单条摘要、原文未读、错位编号及改写的元数据均不能在签收时获得旁证。"""
    w = task(QUERY)
    record = read(QUERY, *pair())
    key = load(w, record)
    rows = w.materials.sources[key]["provenance"]["results"]
    if change == "unread":
        w.read_ranges[key] = [(0, len(record.material()) - 1)]
    elif change == "without_title":
        w.read_ranges[key] = [(record.material().index(DIRECT), len(record.material()))]
    elif change == "other_query":
        w.record["source"]["query"] = "清岭高速铁路全长多少公里"
    elif change == "missing":
        w.materials.sources[key]["provenance"]["results"] = rows[:1]
    elif change == "alias":
        rows[1]["source_url"] = rows[1]["url"] = rows[0]["url"]
    elif change == "role":
        rows[1]["length_role"] = "总长"
    else:
        rows[1][change] = {"id": 1, "url": "https://mirror.gov.cn/", "source_url": "", "title": None,
                           "source_title": "白云高铁", "claim": "距离=123", "excerpt": SUM.replace("25%", "28%"),
                           "host": "other.gov.cn", "quality": "摘要", "focused": False, "verified_group": False}[change]
    assert select_quote(w, [key]) == ("", [])
    with pytest.raises(AgentRefused):
        grounded_arguments(w, dict(status="completed", answer=ANSWER, citations=key))


def test_a_third_contradictory_measure_blocks_consensus():
    """不得从三个跨站结果中仅挑两条相同的结论，也不能让尚未交叉确认的内容独自签发。"""
    a, b = pair()
    other = source(TITLE, DIRECT.replace("36公里", "38公里"), "www.papers.ac.cn")
    assert not read(QUERY, a, b, other).entries
    normal = source("云川高速铁路", "云川高速铁路全长34公里。", "public.third.gov.cn")
    assert not read(QUERY, a, b, normal).entries
    assert read(QUERY, normal).entries[0]["claim"] == "距离=34000"


def test_real_research_client_preserves_read_budget_and_existing_material():
    """离线模拟受限搜索、实际页面读取和语音交付，确认第二站证据只能由索引给出。"""
    calls = []

    def handler(req):
        """固定测试索引和两篇正文，绝不跟进正文内链接。"""
        calls.append(req.url.path)
        if req.url.path == "/search":
            return feed([(TITLE, "https://" + EDUCATION + "/one", ""), (TITLE, "https://" + AUTHORITY + "/two", "")])
        raw = DIRECT if req.url.path == "/one" else SUM
        return article(TITLE, "<p>" + raw + "</p><a href='/not-indexed'>后续资料</a>")

    result = research(QUERY, client=offline(handler), attempts=3)
    assert sorted(calls) == ["/one", "/search", "/two"]
    assert len(result.attempts) == 1 and len(result.entries) == 2
    w = task(QUERY)
    load(w, result)
    assert listen(w).local == ANSWER


def test_task_report_and_spoken_measure_share_both_citations(lab):
    """在真实工作台和手机任务中只签出所问总长，两个来源均保留在报告内。"""
    def offline_pages(query_text):
        """返回带真实读取状态的合成条目。"""
        return dict(results=[dict(item, id=n) for n, item in enumerate(pair(), 1)], retrieved_at="test")

    def response(prompt, execute, should_stop):
        """模拟任务错误地拿分项当答案。"""
        execute("finish", dict(status="completed", answer="全长九公里。", citations="S1"))

    lab.page, lab.effect = offline_pages, response
    assert lab.issue("查询一下" + QUERY).status == "queued"
    result = lab.wait("completed")
    receipt = lab.work.next_report()
    report = Path(result["report"]).read_text(encoding="utf-8")
    assert ANSWER in report and EDUCATION in report and AUTHORITY in report
    assert receipt.local == ANSWER and receipt.cloud == spoken_units(ANSWER)


@pytest.mark.parametrize("name,wrong", [
    ("云岭公路", "云岭公路的匝道全长12公里。"),
    ("星湖运河", "星湖运河支流全长14公里。"),
    ("银沙大桥", "银沙大桥连接线全长27公里。"),
])
def test_same_site_direct_quantity_outranks_other_project_and_is_never_itself_signed(name, wrong):
    """同站工程介绍与附属项目争同一阅读名额时优先具名总量。未选中正文和索引数字都不能答题。"""
    seen = []
    root = "https://" + AUTHORITY
    entries = [(name + "简介", root + "/branch", wrong),
               ("工程概况", root + "/main", name + "全长32公里。"),
               ("工程列表", "https://guide.example.org/list", ""),
               ("景区介绍", "https://home.example.edu.cn/about", "")]

    def handler(req):
        """合成正文故意与摘要不同，未读页不会从其他结果获得签发权。"""
        if req.url.path == "/search":
            return feed(entries)
        seen.append(req.url.path)
        return article("工程概况", "<p>该项目尚无完整正文。</p>")

    result = research(name + "全长多少公里", client=offline(handler), attempts=1)
    assert sorted(seen) == ["/about", "/list", "/main"]
    assert not result.entries and not result.brief()


@pytest.mark.parametrize("prefix", [
    "以下为另一条线路。", "北岸高速铁路项目情况。", "旧线改建。", "分段数据。", "关于南郊铁路简介。",
])
def test_unlabelled_subtotals_must_not_borrow_a_title_after_a_project_change(prefix):
    """即使另一份材料给出的总长恰好吻合，也不跨项目标题借用未标名的分项。"""
    assert not read(QUERY, *pair(parts=prefix + SUM)).entries


def test_different_project_synonyms_and_units_cannot_create_a_second_publisher_claim():
    """仅有高速铁路简称、客运专线修饰、单位和空格变化的转载不构成独立旁证。"""
    other = DIRECT.replace("高速铁路客运专线", "高铁").replace("36公里", "36000米")
    assert not read(QUERY, *pair(parts=other)).entries
