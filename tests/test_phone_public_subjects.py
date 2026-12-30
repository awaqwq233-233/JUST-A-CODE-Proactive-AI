"""合成公开资料核验因果宾语、日期阶段、测量对象和地理位置，覆盖选段与真实签发。"""

from pathlib import Path

import pytest

from src.brain.agent.boundary import AgentRefused
from src.brain.agent.phone_quotes import grounded_arguments, select_quote
from src.omni.phone_receipt import spoken_units
from src.tools.phone_research import focus_quote, quote_claim, research
from test_phone_jobs import lab
from test_phone_public_fields import load, source
from test_phone_quotes import digest, listen, page as snapshot, task
from test_phone_research import page, read
from test_phone_research_sources import article, feed, offline


LAKE = "青林山明镜湖海拔多少米"
GUIDE = "青林山游览：明镜湖、流云谷"
LEVEL = "明镜湖湖面海拔1376.5米，面积4平方千米，平均深度36米。"
RANGE = "明镜湖周围有多座海拔2200米以上的山峰。"
RAIL = "青河铁路哪年全线建成"
THROUGH = "2015年，青河铁路全线贯通，开创了沿线交通新局面。"
CAUSE = "河雾是怎么形成的"
CHANGE = "气流运动和气温上升，可能导致河雾的浓度变化。"
GEO = "秋水遗址在哪里"
DIG = "秋水遗址平面图 在2012年发掘工作启动后，摸清了遗迹分布和格局。"
WHERE = "秋水遗址位于云川省晴山市的南部。"


@pytest.mark.parametrize("query,title,other,target", [
    (LAKE, GUIDE, RANGE, LEVEL),
    (RAIL, "青河铁路建设历史", THROUGH, "青河铁路于2018年全线建成通车。"),
    (CAUSE, "河雾成因", CHANGE, "水汽在近水面处凝结成小水滴，形成了河雾。"),
    (GEO, "秋水遗址", DIG, WHERE),
])
def test_end_to_end_offline_page_reranking(query, title, other, target):
    """真实页面解析器丢弃同页的错误句，下游显式引用错误句也不改变结果。"""
    calls = []

    def respond(req):
        """正文只可来自本次模拟索引唯一列出的网页。"""
        calls.append(req.url.path)
        if req.url.path == "/search":
            return feed([(title, "https://guide.example.org/item", "")])
        return article(title, "<p>" + other + "</p><p>" + target + "</p>")

    result = research(query, client=offline(respond), attempts=1)
    assert calls == ["/search", "/item"]
    row, = result.entries
    assert row["focused"] and row["quality"] == "正文" and row["excerpt"] == target
    work = task(query)
    load(work, result)
    assert listen(work, other).local == target


@pytest.mark.parametrize("query,title,line", [
    (RAIL, "青河铁路", THROUGH),
    (RAIL, "青河铁路", "青河铁路于2008年全线开工。"),
    (RAIL, "青河铁路", "青河铁路于2010年建成。"),
    (RAIL, "青河铁路", "青河铁路于2011年全线通车。"),
    (RAIL, "青河铁路", "青河铁路西段于2011年全线建成。"),
    (RAIL, "青河铁路", "青河铁路预计于2029年全线建成。"),
    (RAIL, "青河铁路", "青河铁路于2019年2月29日全线建成。"),
    (CAUSE, "河雾成因", CHANGE),
    (CAUSE, "河雾成因", "河雾的浓度变化主要是因为水汽遇冷凝结。"),
    (CAUSE, "河雾成因", "当水汽凝结成河雾后，气温继续下降。"),
    (CAUSE, "河雾成因", "气温上升产生的对流，导致河雾逐渐消失。"),
    (CAUSE, "河雾成因", "河雾会导致温度下降，水汽在路边凝结形成小水滴。"),
    (CAUSE, "河雾成因", "河雾的产生时间受气温上升影响，因此会改变。"),
    (LAKE, GUIDE, RANGE),
    (LAKE, "青林山与北岭明镜湖", LEVEL),
    (LAKE, "青林山周边：明镜湖", LEVEL),
    (LAKE, GUIDE, "青林山明镜湖上方的缆车站海拔1200米。"),
    (LAKE, GUIDE, "明镜湖海拔约1300米以上。"),
    (LAKE, GUIDE, "明镜湖海拔1376米的说法存疑。"),
    (LAKE, GUIDE, "明镜湖海拔1376米，更正为1370米。"),
    (LAKE, GUIDE, "明镜湖海拔1376米，也有资料记载为1120米。"),
    (LAKE, GUIDE, "明镜湖海拔2360米，附近山峰海拔2900米。"),
    (LAKE, GUIDE, "明镜湖海拔2360光年。"),
    (GEO, "秋水遗址", DIG),
    (GEO, "秋水遗址", "秋水遗址发掘区的北门位于遗址东侧。"),
    (GEO, "秋水遗址", "秋水遗址在市区开展考古展览。"),
    (GEO, "秋水遗址", "秋水遗址并非位于云川省晴山市。"),
    (GEO, "秋水遗址", "秋水遗址处于修复阶段。"),
    (GEO, "秋水遗址", "秋水遗址位于何处仍有争议。"),
])
def test_bad_subject_never_reenters_via_an_old_preferred_quote(query, title, line):
    """索引中的首选和既有资料中的焦点均不可冒充当次原问的直接证据。"""
    assert not focus_quote(query, line, title)
    assert not quote_claim(query, line, title)
    assert not read(query, source(title, line)).brief()
    work = task(query)
    key = digest(work, line, title=title, query=query)
    assert not listen(work, line)
    with pytest.raises(AgentRefused):
        grounded_arguments(work, dict(status="completed", answer=line, citations=key))


@pytest.mark.parametrize("ask", ["哪年全线建成", "全线哪一年建成", "全线建成于哪年", "全线何时完工"])
@pytest.mark.parametrize("line", [
    "青河铁路于2014年全线建成并通车。", "2014年，青河铁路全线正式竣工。", "青河铁路全线于2014年建成。",
])
def test_year_and_scope_may_swap_positions(ask, line):
    """取证时允许年份状语换位，引用和签发仍保留完整阶段原文。"""
    query = "青河铁路" + ask
    assert quote_claim(query, line) == "全线建成=2014"
    result = read(query, source("青河铁路", THROUGH + line))
    work = task(query)
    load(work, result)
    assert listen(work).local == line
    assert not read(query, page("青河铁路", snippet=line)).brief()


@pytest.mark.parametrize("ask", ["在哪里", "在哪", "在什么地方", "位于哪里", "所在位置", "的地理位置"])
def test_location_requires_a_location_predicate_and_prefers_complete_detail(ask):
    """查询地名时，语序变化不影响直接定位，同类摘要优先保留准确行政区划。"""
    query = "秋水遗址" + ask
    assert not focus_quote(query, DIG, "秋水遗址")
    result = read(query, source("秋水遗址", DIG),
                  page("秋水遗址", snippet="秋水遗址位于清江南岸的山谷中。", host="west.example.org"),
                  page("秋水遗址", snippet=WHERE, host="east.example.org"))
    work = task(query)
    key = load(work, result)
    assert listen(work).local == "搜索摘要提到，" + WHERE
    work.read_ranges[key] = [(0, 4)]
    assert select_quote(work, [key], WHERE) == ("", [])


@pytest.mark.parametrize("query,title,line", [
    ("为何会产生回音", "回音", "声波遇到障碍物后发生反射，于是产生回音。"),
    ("河雾的成因", "河雾", "河雾的形成主要是由于水汽在低温下液化。"),
    ("风沙如何形成", "风沙", "风沙是由风力带动沙粒运动形成的。"),
    ("孤月潭海拔多少米", "孤月潭", "孤月潭海拔1.56千米，水深37米。"),
    ("绿岛公园雪谷海拔多少米", "绿岛公园：雪谷、山亭", "雪谷海拔1821米。"),
    ("早竹分布在哪里", "早竹", "早竹主要分布在亚热带地区。"),
    ("秋水遗址在哪里", "秋水遗址", "地处云川省晴山市。"),
    ("秋水遗址在哪里", "秋水遗址", "位于云川省晴山市的秋水遗址，是新发现的古城遗址。"),
])
def test_correct_verbal_roles_remain_usable(query, title, line):
    """保留因果两种语序、行政区和自然区、本体全名以及标题印证的子项。"""
    assert focus_quote(query, line, title)
    work = task(query)
    load(work, read(query, source(title, line)))
    assert listen(work).local == line


@pytest.mark.parametrize("actual", ["", "西山：明镜湖", "青林山与北岭明镜湖", "青林山明镜湖的错误说法"])
def test_abbreviated_place_must_match_actual_page_title(actual):
    """网页标题缺失或与索引范围不同，不能从同名子项中认领数字。"""
    assert not read(LAKE, source(actual, LEVEL, heading=GUIDE)).brief()


def test_task_and_speech_reject_a_wrong_measurement(lab):
    """使用模拟查询与模拟错误建议，核对正式任务报告及本机、云端文本保持一致。"""
    def answer(prompt, execute, should_stop):
        """模拟任务返回同页的错误数字，不调用真实模型。"""
        execute("finish", dict(status="completed", answer=RANGE, citations="S1"))

    def catalog(words):
        """只返回同页包含两种尺寸的合成页面。"""
        return dict(results=[dict(source(GUIDE, RANGE + LEVEL), id=1)], retrieved_at="test")

    lab.page = catalog
    lab.effect = answer
    assert lab.issue("帮我查一下" + LAKE).status == "queued"
    result = lab.wait("completed")
    assert len(lab.queries) <= 2
    receipt = lab.work.next_report()
    assert receipt.local == LEVEL and receipt.cloud == spoken_units(LEVEL)
    report = Path(result["report"]).read_text(encoding="utf-8")
    assert LEVEL in report and RANGE not in report


@pytest.mark.parametrize("query", [
    "河雾是怎么形成的，还有哪些危害", "河雾有哪些危害和成因", "青河铁路哪年全线建成工期多长",
    "秋水遗址在哪里并介绍相关历史", "青林山明镜湖海拔多少米平均有多深", "秋水遗址在哪里再写成文档",
])
def test_multiple_requirements_keep_the_original_task_answer(query):
    """无标点多问与追加任务保留完整调研途径，不让一个子项直接替换整个报告。"""
    work = task(query)
    key = digest(work, WHERE, title="秋水遗址", query=query)
    args = dict(status="partial", answer="尚有第二项没有完成。", citations=key)
    assert grounded_arguments(work, args) is args


@pytest.mark.parametrize("excluded", ["file", "artifact", "assistant"])
def test_other_task_types_keep_their_review_path(excluded):
    """文件交付、已有产物和其他任务不能覆盖成单条网页问答。"""
    work = task(GEO)
    key = digest(work, WHERE, title="秋水遗址", query=GEO)
    if excluded == "file":
        work.task = "帮我把秋水遗址在哪里做成一份演示文稿"
    elif excluded == "artifact":
        work.artifacts["A1"] = {}
    else:
        work.record["source"]["job"] = "assistant"
    args = dict(status="partial", answer="已完成原定报告。", citations=key)
    assert grounded_arguments(work, args) is args


def test_raw_page_and_summary_are_both_checked_against_read_ranges():
    """重读网页和摘要不能互换来源，未覆盖的优选句也不能写回报告。"""
    work = task(GEO)
    key = snapshot(work, DIG + WHERE, title="秋水遗址")
    args = dict(status="completed", answer=DIG, citations=key)
    assert grounded_arguments(work, args)["answer"] == WHERE
    work.read_ranges[key] = [(0, len(DIG))]
    with pytest.raises(AgentRefused):
        grounded_arguments(work, args)
    alt = digest(work, WHERE, title="秋水遗址", query=GEO, quality="摘要")
    assert grounded_arguments(work, dict(args, citations=alt))["answer"] == "搜索摘要提到，" + WHERE
