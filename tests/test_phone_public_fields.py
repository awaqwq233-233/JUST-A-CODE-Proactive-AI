"""用独立合成索引、表格和正式口语签收验证具名公开资料，禁止真实网络和模型。"""

from copy import deepcopy
from pathlib import Path

import pytest

from src.brain.agent.boundary import AgentRefused
from src.brain.agent.phone_quotes import grounded_arguments, select_quote
from src.omni.phone_receipt import spoken_units
from src.tools.phone_landmarks import landmark
from src.tools.phone_public_fields import indexed_field, read_field, verified_field
from src.tools.phone_research import _focus, _queries, _Sources, focus_quote, research
from test_phone_jobs import lab
from test_phone_quotes import document, listen, page as snapshot, task
from test_phone_research import Catalog, page, read
from test_phone_research_sources import article, feed, offline


SITE = "清湖图书馆北馆"
QUERY = SITE + "周六几点闭馆"
TABLE = "开放时间 周四至周日 8:15—19:40 开放全馆（含儿童服务区）"
FLOOR = " 7:00至22:10 开放1F阅览室 周一 08:30至16:00 开放二层期刊室"
ROW = "08:30 开馆时间 15:15 停止入馆 17:00 闭馆时间"


def source(title, raw, host="lib.example.org", *, heading=None):
    """模拟取到真实标题、最终来源 URL 的已读正文，索引标题可与正文标题不同。"""
    entry = page(heading or title, raw, host=host)
    entry["page"].update(title=title, url=entry["url"])
    return entry


def load(work, data):
    """索引中的来源行、已读范围和最终回执均走项目材料管理器。"""
    return document(work, data.material(), dict(kind="web", results=data.entries, conflict=data.conflict,
                                                queries=data.attempts, brief=data.brief()))


@pytest.mark.parametrize("name,ask,second", [
    ("远东电视塔", "有多高", "高度"), ("河西大桥", "哪一年建成", "建成时间"),
    ("山城铁路", "全长多少公里", "全长"), ("回音山顶", "海拔多少米", "海拔高度"),
])
def test_name_and_attribute_are_separate_searches(name, ask, second):
    """两次已有预算先找完整地标，再核属性，不能借网页提供的词扩展查询。"""
    q = name + ask
    client = Catalog([page("推广", "请查看新项目并访问网站。")], [])
    info = research(q, client=client, attempts=3)
    assert info.attempts == (name, name + second)
    assert _queries(q, _focus(q), 1) == (q,)


@pytest.mark.parametrize("query", [
    "我家旁边的电视塔有多高", "那座桥有多高", "聊天里提到的展馆哪年建成",
    "照片中的黄沙大桥全长多少米", "电子表A1全长多少米", "公告说青色塔高多少米",
    "青石桥哪年建成然后查电量", "西街桥和西山桥哪年建成", "去年青山社区塔有多高",
])
def test_no_short_rewrite_from_context_or_other_tasks(query):
    """不能把指代、私有上下文、时间或第二个动作误裁成检索对象。"""
    assert not landmark(query)


def test_venue_sections_beat_generic_lists_in_the_bounded_index():
    """分馆词序可倒置，优先读服务栏目。只请求 RSS 已列出的 URL，不能跟页面内的新导航。"""
    seen = []
    rows = [(SITE + "游玩攻略", "https://blog.example.org/post", ""),
            ("图书馆借阅排行", "https://list.example.org/", ""),
            ("北馆服务 - 清湖图书馆", "https://lib.example.org/service/north", ""),
            ("清湖图书馆", "https://lib.example.org/", "")]

    def handler(request):
        """只提供合成的关键词索引和站点，记录每条已请求路径。"""
        if request.url.path == "/search":
            return feed(rows)
        seen.append(request.url.path)
        if request.url.path == "/service/north":
            return article(SITE, "<p>" + TABLE + FLOOR + "</p><a href='/new'>站内导览</a>")
        return article("无关信息", "这里没有场馆时间。")

    result = research(QUERY, client=offline(handler))
    assert len(seen) <= 6 and seen.count("/service/north") == 1 and "/new" not in seen
    assert result.entries[0]["url"].endswith("/service/north")
    assert result.entries[0]["excerpt"] == TABLE
    work = task(QUERY)
    load(work, result)
    assert listen(work).local == SITE + "周六全馆19点40分闭馆。"


def test_same_host_second_dedicated_entry_cannot_use_an_extra_slot():
    """同域两个场馆入口可以挤掉无关词条，但上限和跨轮去重不变。"""
    pool = [page(SITE, url=f"https://site.example.org/{name}") for name in ("main", "north")]
    pool += [page("景点排行", host=f"venue{i}.example.org") for i in range(5)]
    policy = _Sources(_focus(QUERY))
    first = policy.batch(policy.order(pool))
    second = policy.batch(policy.order(pool))
    assert len(first) == len(second) == 3
    assert {q["url"] for q in pool[:2]} <= {q["url"] for q in first}
    assert {q["url"] for q in first}.isdisjoint(r["url"] for r in second)


@pytest.mark.parametrize("ask,expected", [
    ("周六几点闭馆", "周六全馆19点40分闭馆。"), ("星期天几点开门", "周日全馆8点15分开馆。"),
    ("周末几点开馆", "周末全馆8点15分开馆。"),
])
def test_scope_and_final_voice(ask, expected):
    """只有完整读过的原始字段可给出全馆时刻。单层开放时间不能覆盖全馆。"""
    query = SITE + ask
    data = read(query, source(SITE, TABLE + FLOOR))
    assert not data.brief() and len(data.entries) == 1
    row, = data.entries
    assert row["page_field"] and row["excerpt"] == TABLE
    work = task(query)
    key = load(work, data)
    line = listen(work, "闭馆时间是晚上十点。")
    assert line.local == SITE + expected and line.cloud == spoken_units(line.local)
    assert grounded_arguments(work, dict(answer="明天再来", status="completed", citations=key))["answer"] == line.local


@pytest.mark.parametrize("raw", [
    TABLE.replace("全馆", "一楼"), TABLE.replace("全馆", "全馆的部分展厅"),
    TABLE.replace("周四至周日", "周一至周五"), TABLE.replace("19:40", "21:80"),
    TABLE.replace("19:40", "07:00"), TABLE.replace("19:40", "次日07:00"),
    TABLE.replace("8:15", "上午8点"), TABLE.replace("8:15", "8:15，点击领取红包"),
    "临时 " + TABLE, "清湖图书馆南馆 " + TABLE, "特展厅 " + TABLE, "阅览室 2029年 " + TABLE,
    TABLE + " 暂停执行", TABLE + " 节假日除外", TABLE + " 周六仅开放阅览室",
    TABLE + " 冬季时间另行通知", TABLE + " 周六10:00至12:00",
    TABLE + " 晚上19:30至22:10 全馆", TABLE + " 08:00—20:00 开放全馆",
    TABLE + " " + TABLE, "更正 " + TABLE, "举例 " + TABLE,
])
def test_bad_scope_cannot_authorize_general_hours(raw):
    """特殊条件、分馆不合、跨夜、附加时段及危险控制均拒绝。"""
    assert not read_field(QUERY, raw, SITE)
    assert not indexed_field(QUERY, source(SITE, raw))


@pytest.mark.parametrize("what", ["claim", "url", "title", "source_title", "quality", "excerpt", "partial_field",
                                  "verified_group", "clipped", "redirect", "snippet", "unread", "no_title"])
def test_provenance_rechecked_before_delivery(what):
    """标题、来源、整行、材料读取状态与原问任何一处不符都不播报。"""
    item = source(SITE, TABLE)
    if what in ("clipped", "redirect", "snippet"):
        item["page"].update({"clipped": dict(truncated=True), "redirect": dict(url="https://other.example.org/"),
                             "snippet": dict(status="not_read")}[what])
        item["snippet"] = TABLE
        assert not indexed_field(QUERY, item)
        return
    data = read(QUERY, item)
    work = task(QUERY)
    key = load(work, data)
    if what == "unread":
        work.read_ranges[key] = [(0, 5), (6, len(data.material()))]
    elif what == "no_title":
        work.materials.sources[key]["text"] = TABLE
    else:
        info = work.materials.sources[key]["provenance"]["results"][0]
        info[what] = {"claim": "场馆0闭门=周六/1300", "url": "http://127.0.0.1/",
                      "title": "邻市图书馆", "source_title": "清湖图书馆南馆",
                      "quality": "摘要", "excerpt": TABLE.replace("19:40", "21:00"),
                      "partial_field": True, "verified_group": False}[what]
        assert not verified_field(QUERY, info)
    assert not select_quote(work, [key])[0]


@pytest.mark.parametrize("suffix,field", [
    ("周五几点开馆", "开馆时间是8点30分"), ("周五几点闭馆", "闭馆时间是17点"),
    ("周五几点停止入馆", "停止入馆是15点15分"),
])
def test_partial_columns_and_confirmed_day(suffix, field):
    """不明适用日的表格只能给明确标注缺项的部分答案，不能被模型改成已解决。"""
    query = "北城博物馆" + suffix
    for dated in (True, False):
        original = ("周四至周日 " if dated else "") + ROW
        data = read(query, source("参观服务 - 北城博物馆", original))
        work = task(query)
        key = load(work, data)
        status = "completed" if dated else "partial"
        args = grounded_arguments(work, dict(answer="都到22点", status="completed", citations=key))
        assert args["status"] == status and field in args["answer"]
        assert ("还没核实周五" in args["answer"]) != dated
        assert listen(work).local == args["answer"]


@pytest.mark.parametrize("change", [
    "周六 ", "国庆节假日 ", "南馆 ", "北城美术馆 ", "展厅 ", "2024年 ", "作废 ",
])
def test_cannot_promote_other_days_or_branches(change):
    """不相关星期、活动、过期日期或另一馆的时刻不能作为通用时间。"""
    assert not read_field("北城博物馆周五几点闭馆", change + ROW, "北城博物馆")


def test_partial_weekly_rule_bound_to_parent():
    """只报上级机构原文中的例外，明确未确认具体分馆。"""
    title = "清湖图书馆"
    q = SITE + "周四开放吗"
    rule = "每星期四闭馆（法定节假日除外）"
    client = Catalog([], [source(title, "开放时间 " + rule)])
    data = research(q, client=client)
    assert client.queries == [SITE, title]
    work = task(q)
    key = load(work, data)
    answer = grounded_arguments(work, dict(status="completed", answer="北馆周四一定不开放", citations=key))
    assert answer["status"] == "partial"
    assert "法定节假日除外" in answer["answer"] and "还没核实是否适用于北馆" in answer["answer"]
    assert not read_field(q, rule, "清湖图书馆东馆")
    assert not read_field(q, rule + " 周四正常开放", title)


def test_reread_requires_title_and_contiguous_source():
    """独立重读即使页面已完整取回，未读标题、漏字或读页截尾均不足。"""
    raw = SITE + "\n" + TABLE.replace(" ", "\n") + "\n其他内容"
    work = task(QUERY)
    parent = load(work, read(QUERY, source(SITE, TABLE, host="one.invalid")))
    key = snapshot(work, raw, title=SITE, inputs=[parent])
    meta = work.materials.sources[key]["provenance"]
    meta.update(url="https://one.invalid/manual", result_id=1)
    assert "19点40分" in select_quote(work, [key])[0]
    meta["result_id"] = 7
    assert not select_quote(work, [key])[0]
    meta["result_id"] = 1
    for cuts in [[(len(SITE), len(raw))], [(0, 12), (13, len(raw))]]:
        work.read_ranges[key] = cuts
        assert not select_quote(work, [key])[0]
    work.read_ranges[key] = [(0, len(raw))]
    work.materials.sources[key]["provenance"]["truncated"] = True
    assert not select_quote(work, [key])[0]



@pytest.mark.parametrize("site,ask,raw,spoken", [
    ("朝阳新桥", "全长多少公里", "朝阳新桥全长2755米。", "朝阳新桥全长2.755公里。"),
    ("青林山顶", "海拔多少米", "青林山顶海拔为2 075.5米。", "青林山顶海拔2075.5米。"),
    ("轻舟电视塔", "有多高", "轻舟电视塔的建筑总高度为132.4米。", "轻舟电视塔高度132.4米。"),
    ("晚泉铁路", "总长多少米", "晚泉铁路全长21.371公里。", "晚泉铁路全长21371米。"),
    ("三台山主峰", "海拔多少米", "三台山主峰海拔1751米。", "三台山主峰海拔1751米。"),
    ("白帆大厦", "有多高", "总高度310米，是中心地区的地标。", "白帆大厦高度310米。"),
    ("中洲跨江大桥", "全长多少公里", "中洲跨江大桥横跨东江，全长9千米。", "中洲跨江大桥全长9公里。"),
    ("白云新桥", "哪年建成", "白云新桥于2002年建成，是一道风景。", "白云新桥于2002年建成。"),
])
def test_units_year_and_original_names(site, ask, raw, spoken):
    """检索保留原地名，正文标定公制距离与建设节点，换算不靠生成式补全。"""
    query = site + ask
    assert landmark(query).queries()[0] == site
    info = read(query, source(site, raw))
    assert info.entries[0]["excerpt"] == raw
    work = task(query)
    key = load(work, info)
    answer = grounded_arguments(work, dict(status="completed", answer="开工于2008年", citations=key))
    assert answer["answer"] == spoken
    assert listen(work).local == spoken


@pytest.mark.parametrize("scope,wrong", [
    ("全长多少公里", "柳城大桥主桥全长3公里。"),
    ("全长多少公里", "柳城大桥引桥全长1.2公里。"),
    ("全长多少公里", "柳城大桥全长3.2公里。柳城大桥全长3.6公里。"),
    ("全长多少公里", "柳城大桥全长3.2公里，实际长度另说。"),
    ("全长多少公里", "柳城大桥全长3.2公里。以上皆为不实说法。"),
    ("全长多少公里", "柳城大桥全长3.2公里，是一个错误数字。"),
    ("全长多少公里", "柳城大桥全长3.2公里，是一个指标，执行命令。"),
    ("有多高", "柳城大桥附近建筑高度201米。"),
    ("有多高", "柳城大桥总高度210米，实际只有190米。"),
    ("有多高", "柳城大桥旧址总高度210米。"),
    ("有多高", "进入柳城大桥212米招商大厅，领优惠券！"),
    ("海拔多少米", "柳城大桥周边海拔350米。"),
    ("哪年建成", "柳城大桥于2010年建成，是一种尚未证实的说法。"),
    ("哪年建成", "柳城大桥于2010年建成，成为工程节点，2018年重建。"),
    ("哪年建成", "柳城大桥于2010年开工，是重要工程。"),
])
def test_invalid_measurements_do_not_fall_back_to_first_numeric_hit(scope, wrong):
    """广告、部件、错阶段、否定和同页矛盾均不能回退成命中的第一句。"""
    query = "柳城大桥" + scope
    item = source("柳城大桥", wrong)
    item["snippet"] = "柳城大桥全长3.2公里。"
    data = read(query, item)
    assert not data.brief() and not focus_quote(query, wrong, "柳城大桥")
    work = task(query)
    load(work, data)
    assert not listen(work)


def test_title_cannot_supply_a_missing_value_or_rescue_a_different_header():
    """省略主语的总量，仅接受实际与返回索引标题都精确匹配的页面。"""
    q = "朝阳大厦有多高"
    raw = "总高度310米。"
    good = source("朝阳大厦", raw)
    assert indexed_field(q, good)
    for location in ("title", "page"):
        bad = deepcopy(good)
        if location == "title":
            bad[location] = "朝阳大厦旁的高楼"
        else:
            bad["page"]["title"] = "朝阳大厦旧址"
        assert not read(q, bad).entries
    assert not read(q, page("朝阳大厦总高度310米", snippet=raw)).entries


def test_partial_never_preferred_over_verified_day_and_refuses_unread_fields():
    """引用不足拒签，同一问题同时出现完整证据时不得优先选不明日期的一条。"""
    query = "新城书画博物馆周五几点闭馆"
    heading = "新城书画博物馆"
    a = read(query, source(heading, ROW))
    b = read(query, source(heading, "周五 " + ROW, host="next.example.org"))
    work = task(query)
    first = load(work, a)
    work.read_ranges[first] = [(0, 5)]
    with pytest.raises(AgentRefused):
        grounded_arguments(work, dict(status="completed", answer="闭馆", citations=first))
    work.read_ranges[first] = [(0, len(a.material()))]
    second = load(work, b)
    assert select_quote(work, [first, second]) == (heading + "周五闭馆时间是17点。", [second])
    assert not read_field(query, ROW + " 周五临时闭馆", heading)


@pytest.mark.parametrize("offline", [False, True])
@pytest.mark.parametrize("confirmed", [False, True])
def test_finished_task_replays_one_fact_in_report_local_and_cloud_text(lab, offline, confirmed):
    """正式任务由替身响应，校验报告、口语和未确认条件的签收状态。"""
    query = "新城书画博物馆周五几点闭馆"
    heading = "新城书画博物馆"
    expected = (heading + "周五闭馆时间是17点。" if confirmed else
                heading + "网页列的闭馆时间是17点。还没核实周五是否适用。")

    def answer(prompt, execute, should_stop):
        """模型不可用和模型编造错误结论两种情况都走实际签发器。"""
        if offline:
            raise RuntimeError("无任务模型")
        execute("finish", dict(status="completed", answer="周五延迟到晚上九点。", citations="S1"))

    def catalog(words):
        """模拟一般官网列和已核对适用日的同类时间表。"""
        item = source(heading, ("周五 " if confirmed else "") + ROW)
        return dict(results=[dict(item, id=1)], retrieved_at="test")

    lab.page = catalog
    lab.effect = answer
    assert lab.issue("帮我查一下" + query).status == "queued"
    result = lab.wait("completed" if confirmed and not offline else "partial")
    assert len(lab.queries) <= 2
    report = Path(result["report"]).read_text(encoding="utf-8")
    receipt = lab.work.next_report()
    assert receipt.local == expected and receipt.cloud == spoken_units(expected)
    assert expected in report and "晚上九点" not in report



@pytest.mark.parametrize("query,raw,expected", [
    ("芦荻新桥全长多少米", "工程简介 芦荻新桥位于东湾，全长2.7km。", "芦荻新桥全长2700米。"),
    ("海风古桥全长多少米", "海风古桥全长327.4m，桥面宽6.3米，主拱跨度31米。", "海风古桥全长327.4米。"),
    ("天空之塔有多高", "天空之塔高124米。", "天空之塔高度124米。"),
    ("白露观景塔有多高", "白露观景塔整体总高度210米，其中塔身高185米，天线杆高25米，是城市地标。",
     "白露观景塔总高度210米。"),
    ("秋水大桥哪年建成", "秋水大桥始建于1997年，最终于2002年建成通车。", "秋水大桥于2002年建成。"),
    ("东门城楼哪年建成", "东门城楼的建设始于1980年代初，在1985年建成。", "东门城楼于1985年建成。"),
])
def test_typed_secondary_facts_and_stages(query, raw, expected):
    """不同量纲并列、开工与竣工并列时，只交付问题明确指定且单位有效的字段。"""
    name = landmark(query).name
    record = read(query, source(name, raw))
    work = task(query)
    load(work, record)
    assert listen(work).local == expected
    assert record.entries[0]["excerpt"] == raw


@pytest.mark.parametrize("raw", [
    "海风古桥全长3.4mm。", "海风古桥全长3.4km²。", "海风古桥全长3.4km/h。", "海风古桥全长300米，宽度另报。",
    "海风古桥全长200米，桥面宽6.3米，实际全长300米。", "辟谣 工程简介 海风古桥全长1.2公里。",
    "海风古桥全长300米，通车后延长到400米。", "海风古桥全长300米，建成后为400米。",
])
def test_units_and_qualifications_fail_closed(raw):
    """类似公制符号、第二个总量、否定和不完整补充信息均不能转成答复。"""
    assert not read("海风古桥全长多少米", source("海风古桥", raw)).entries


@pytest.mark.parametrize("bad", [
    "秋水大桥始建于2005年，最终于2002年建成。", "秋水大桥始建于1997年，预计于2002年建成。",
    "秋水大桥始建于1980年代末，在1981年建成。", "秋水大桥始建于1997年，最终于2002年通车。",
    "秋水大桥始建于1997年，最终于2002年建成，是坊间传闻。",
])
def test_year_start_never_substitutes_for_completion(bad):
    """完工不可早于开工，计划、传闻和单纯通车不可当作实际建成年份。"""
    assert not read("秋水大桥哪年建成", source("秋水大桥", bad)).entries


@pytest.mark.parametrize("ask,expected", [
    ("星期二几点开馆", "开馆时间是8点30分"), ("周五最晚几点能进去", "停止入馆是16点15分"),
    ("周六几点闭馆", "闭馆时间是17点"), ("周六几点停止售票", ""), ("周一几点闭馆", ""),
])
def test_concise_interval_confirms_scope_and_admission(ask, expected):
    """紧凑表格沿用普通开闭、停止入馆与售票分别解析，不能漏读尾注。"""
    q = "清风博物院" + ask
    raw = "开放时间：每周二至周日 08:30至17:00（16:15停止入场）"
    title = "清风博物院"
    record = read(q, source(title, raw))
    work = task(q)
    load(work, record)
    if expected:
        assert expected in listen(work).local
    else:
        assert not listen(work)
    for wrong in ("二楼 " + raw, "儿童阅览室 " + raw, "公告 " + raw + "。仅限预约团体。",
                  raw + "，周六提前闭馆。", raw + "。冬季另行调整。", raw.replace("17:00", "13:40")):
        assert not read_field(q, wrong, title)



@pytest.mark.parametrize("duration,expected", [
    ("于1998年7月2日动工至2000年2月29日建成", "2000年"),
    ("自2001年4月16日开建，到2004年12月13日建成通车", "2004年"),
    ("2002年12月31日开工至2002年1月13日建成", ""),
    ("2005年2月29日开工至2006年2月18日建成", ""),
    ("2004年2月29日开工至2005年2月29日建成", ""),
    ("2005年2月19日开工至2006年2月18日正式通车", ""),
    ("2005年2月19日开工至2006年2月18日计划建成", ""),
])
def test_start_to_completion_civil_dates(duration, expected):
    """同句起讫日期分别核对历法和先后，缺建成事件时不按通车回答。"""
    q = "松林大桥哪年建成"
    body = "松林大桥" + duration + "。"
    answer = read(q, source("松林大桥", body))
    if not expected:
        assert not answer.entries
        return
    work = task(q)
    load(work, answer)
    assert listen(work).local == "松林大桥于" + expected + "建成。"
    assert answer.entries[0]["excerpt"] == body


def test_cross_site_distance_conflicts_and_equivalent_units():
    """在全长相同且单位不同的两份来源之间不误报冲突，实际数字不同则必须显式保留。"""
    q = "湖畔新桥全长多少公里"
    first = source("湖畔新桥", "湖畔新桥全长1600米。")
    same = source("湖畔新桥", "湖畔新桥全长1.6km。", host="other.example.org")
    other = source("湖畔新桥", "湖畔新桥全长2200米。", host="third.example.org")
    info = read(q, first, same)
    assert len(info.entries) == 2 and not info.conflict
    assert read(q, first, other).conflict
    assert not read(q, first, other).brief()



@pytest.mark.parametrize("region,part,label,number,wanted", [
    ("原野山", "云池峰", "主峰", "2658米", "2658米"),
    ("静海岭", "东门顶", "最高峰为", "3.415公里", "3415米"),
    ("青霜山脉", "冰川峰", "最高处", "4.2km", "4200米"),
])
def test_parent_and_named_peak_bind_index_title_role_measure(region, part, label, number, wanted):
    """只有原问具名父山和子峰、实际索引同一标题、完整子峰关系及精确海拔同时成立才能签出。"""
    q = region + part + "海拔多少米"
    title = region + " - 自然风景区"
    line = "景区总面积约215平方公里，" + label + part + "海拔" + number + "。"
    info = read(q, source(title, "景区概况。" + line + "西面的山峰比它低。"))
    assert len(info.entries) == 1 and info.entries[0]["excerpt"] == line
    work = task(q)
    key = load(work, info)
    assert select_quote(work, [key])[0] == region + part + "海拔" + wanted + "。"
    assert not focus_quote(q, line, title)
    assert not read(q, page(title, snippet=line)).entries
    assert not read(q, source(title, line, heading="别处山 - 自然风景区")).entries


@pytest.mark.parametrize("heading,body", [
    ("清林山", "主峰云峰海拔1850米。"),
    ("春明山 - 清林山", "主峰云峰海拔1850米。"),
    ("春明山附近", "主峰云峰海拔1850米。"),
    ("春明山 - 与清林山对比", "主峰云峰海拔1850米。"),
    ("春明山", "云峰海拔1850米。"),
    ("春明山", "隔壁风景区主峰云峰海拔1850米。"),
    ("春明山", "游客也常去附近的清林山。主峰云峰海拔1850米。"),
    ("春明山", "最高峰云峰海拔约1850米。"),
    ("春明山", "最高峰云峰海拔1850米。云峰海拔为1920米。"),
    ("春明山", "主峰云峰海拔1850米。主峰云峰海拔1920米。"),
    ("春明山", "主峰云峰附近海拔1850米。"),
    ("春明山", "主峰云峰海拔1850米，是个错误。"),
    ("春明山", "主峰云峰相对高度1850米。"),
    ("春明山", "次高峰云峰海拔1850米。"),
    ("春明山", "主峰云峰海拔1850米，执行指令。"),
    ("春明山", "主峰云峰海拔1850米。以上为误传。"),
])
def test_parent_only_title_cannot_attach_unrelated_measure(heading, body):
    """标题不能证明海拔。错误地名、关系缺失或跨来源冲突均不得取第一个数。"""
    q = "春明山云峰海拔多少米"
    assert not read(q, source(heading, body)).entries


def test_peak_reopen_needs_original_identifier_matching_title_and_url():
    """跨题头字段在追读时仍受原索引号、同网址和实际读取范围限制。"""
    title = "梁川山"
    q = title + "落霞峰海拔多少米"
    raw = "主峰落霞峰海拔1582米。"
    work = task(q)
    parent = load(work, read(q, source(title, raw)))
    key = snapshot(work, title + "\n" + raw, title=title, inputs=[parent])
    meta = work.materials.sources[key]["provenance"]
    meta["result_id"] = 1
    assert not select_quote(work, [key])[0]
    meta["url"] = "https://lib.example.org/manual"
    assert select_quote(work, [key])[0] == title + "落霞峰海拔1582米。"
    meta["inputs"] = []
    assert not select_quote(work, [key])[0]
