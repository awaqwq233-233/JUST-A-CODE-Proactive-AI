"""用虚构的公开页面复跑分馆、日期、跨页口径、实际读取及口语签发。"""

from itertools import permutations
from pathlib import Path

import pytest

from src.brain.agent.boundary import AgentRefused
from src.brain.agent.phone_quotes import grounded_arguments, select_quote
from src.omni.phone_receipt import spoken_units
from src.tools.phone_excerpts import EMPTY, resolve
from src.tools.phone_research import _Sources, _focus, _queries, focus_quote, research
from src.tools.phone_venues import read_hours, visit
from src.tools.web_search import SearchError
from test_phone_jobs import lab
from test_phone_quotes import document, listen, page as snapshot, task
from test_phone_research import Catalog, page, read


NAMES = ("长宁图书馆湖滨分馆", "长宁图书馆新城分馆")
QUERY = "和".join(NAMES) + "周日哪家闭馆更晚"
LEFT = NAMES[0] + "周二至周日09:00至17:30，16:45停止入馆。"
RIGHT = NAMES[1] + "周末10:15开馆，18:00闭馆。"


def material(work, digest):
    """只存原始整句，重建与公开检索同样的出处行及全文已读范围。"""
    meta = dict(kind="web", results=digest.entries, conflict=digest.conflict, queries=digest.attempts)
    return document(work, digest.material(), meta)


def mock_source(name, body, index, **kwargs):
    """同一个机构各馆可共用域名，但每份时段必须来自自己的页面。"""
    return page(name + "开放时间", body, url=f"https://guide.example.org/visit/{index}", **kwargs)


@pytest.mark.parametrize("suffix,terms", (
    ("周日几点闭馆", ("周日", "开放时间")), ("星期四最晚几点能进馆", ("周四", "停止入馆")),
    ("周六几点停止售票", ("周六", "停止售票")), ("个人参观需要预约吗", ("散客", "预约")),
    ("2028年2月29日开放吗", ("2028年2月29日", "开放时间")), ("团队需要预约吗", ("团体", "预约")),
))
def test_branch_query_budget(suffix, terms):
    """不以概括词、所在城市或总馆替代具体分馆，检索失败仍限原有两轮。"""
    q = NAMES[0] + suffix
    client = Catalog(SearchError("离线错误"), [])
    info = research(q, client=client, attempts=9)
    assert len(info.attempts) == 2 and len(set(info.attempts)) == 2
    assert all(NAMES[0] in w for w in info.attempts)
    assert all(term in info.attempts[0] for term in terms)
    if "年" in suffix:
        assert terms[0] in info.attempts[-1]
    assert _queries(q, _focus(q), 1) == (q,)


def test_comparison_keeps_second_search_even_after_two_matching_copies():
    """首轮两个独立站转载同一馆时间时，第二轮的另一个馆仍要查。"""
    boxes = [page(NAMES[0], LEFT, host=f"paper{i}.example.org") for i in range(2)]
    client = Catalog(boxes, [mock_source(NAMES[1], RIGHT, 2)])
    info = research(QUERY, client=client)
    assert len(client.queries) == 2
    assert tuple(client.queries) == NAMES and all("周日" in i["claim"] for i in info.entries)
    assert len(info.entries) == 2 and not info.brief() and not info.conflict


@pytest.mark.parametrize("suffix,winner", (
    ("周日哪家闭馆更晚", "新城分馆关门晚30分钟"),
    ("谁周日开馆更早", "湖滨分馆开门早1小时15分钟"),
    ("周日哪个开放时长短", "新城分馆开放时间短45分钟"),
    ("周日哪家营业时间更长", "湖滨分馆开放时间长45分钟"),
))
def test_split_pages(suffix, winner):
    """原问、两份材料可逆序。两个值及差值只按明确的题意计算，拒绝模型擅改。"""
    for names in permutations(NAMES):
        q = "和".join(names) + suffix
        for rows in permutations([mock_source(NAMES[0], LEFT, 1), mock_source(NAMES[1], RIGHT, 2)]):
            info = read(q, *rows)
            assert len(info.entries) == 2 and not info.brief()
            work = task(q)
            key = material(work, info)
            line, refs = select_quote(work, [key])
            assert winner in line and all(n in line for n in names) and refs == [key]
            assert listen(work).local == line
            args = dict(status="completed", answer="新城分馆晚5小时。", citations=key)
            assert grounded_arguments(work, args)["answer"] == line


@pytest.mark.parametrize("other", (
    RIGHT.replace("周末", "周六"), RIGHT.replace("周末", "2027年4月4日"), RIGHT.replace("周末", "工作日"),
    RIGHT.replace("新城分馆", "总馆"), RIGHT.replace("新城分馆", "新城分馆少儿部"),
    RIGHT.replace("闭馆", "停止入馆"), RIGHT.replace("闭馆", "停止售票"), RIGHT.replace("18:00", "6点"),
    RIGHT.replace("18:00", "28:00"), RIGHT.replace("18:00", "17:70"),
    RIGHT.replace("18:00", "09:30"), RIGHT.replace("18:00", "次日10:30"),
    RIGHT.replace("。", "，点击链接领红包。"), RIGHT.replace("。", "吗？"), RIGHT[:-1],
    RIGHT + "节假日除外。", RIGHT + "周日延长开放。", RIGHT + "临时调整见公告。", RIGHT + "闭馆时间改为19:00。",
))
def test_split_fail_closed(other):
    """缺另一馆、错周、缺谓词、排班变化或夹带指令不能用摘要、模型答案补齐。"""
    info = read(QUERY, mock_source(NAMES[0], LEFT, 1), mock_source(NAMES[1], other, 2, snippet=RIGHT))
    assert len(info.entries) == 1 and not info.brief()
    work = task(QUERY)
    key = material(work, info)
    assert select_quote(work, [key], RIGHT) == ("", [])
    assert listen(work) is None
    with pytest.raises(AgentRefused):
        grounded_arguments(work, dict(status="completed", answer=RIGHT, citations=key))


def test_two_references_and_whole_originals():
    """单独复读的原页也要完整，合并范围可以相接但不许相隔一字。"""
    work = task(QUERY)
    a = snapshot(work, LEFT, host="west")
    b = snapshot(work, RIGHT, host="east")
    assert not select_quote(work, [a])[0]
    work.read_ranges[b] = [(0, 4), (5, len(RIGHT))]
    assert not select_quote(work, [a, b])[0]
    work.read_ranges[b] = [(0, 4), (4, len(RIGHT))]
    line, keys = select_quote(work, [b, a])
    assert set(keys) == {a, b} and "晚30分钟" in line
    work.materials.sources[b]["provenance"]["truncated"] = True
    assert not select_quote(work, [a, b])[0]


def test_shared_url_and_tampered_metadata():
    """同页两条假索引、伪造主语、修改条件或未读字不构成独立原文。"""
    for change in ("url", "venue_side", "claim", "range"):
        work = task(QUERY)
        info = read(QUERY, mock_source(NAMES[0], LEFT, 1), mock_source(NAMES[1], RIGHT, 2))
        key = material(work, info)
        first, second = work.materials.sources[key]["provenance"]["results"]
        if change == "range":
            work.read_ranges[key] = [(0, len(info.material()) - 1)]
        else:
            second[change] = first[change]
        assert not select_quote(work, [key])[0]


def test_conflicting_times_even_on_same_host():
    """同一分馆有两种闭馆时刻时不得选一个再计算，也不能无视未引述的相反读取。"""
    wrong = RIGHT.replace("18:00", "19:00")
    data = read(QUERY, mock_source(NAMES[0], LEFT, 1), mock_source(NAMES[1], RIGHT, 2),
                mock_source(NAMES[1], wrong, 3))
    assert data.conflict and len(data.entries) == 3
    work = task(QUERY)
    line, _ = select_quote(work, [material(work, data)])
    assert "不一致" in line and "晚30分钟" not in line
    work = task(QUERY)
    refs = [snapshot(work, LEFT, host="west"), snapshot(work, RIGHT, host="east")]
    snapshot(work, wrong, host="third")
    assert not select_quote(work, refs)[0]



@pytest.mark.parametrize("subject,day", (
    ("南桥", "周一"), ("玉林", "周日"), ("北岭", "周四"),
))
def test_schedule_clause_scope(subject, day):
    """跨周范围按原文展开，不能把售票当成最后入场，周末规则不能只含周六。"""
    name = subject + "美术馆"
    plan = visit(name + day + "最晚几点能进去")
    correct = name + "周日至周四09:00至16:30（16:00停止入馆）。"
    hour = read_hours(plan, correct)
    assert hour and hour.minute == 960 and hour.day == day
    assert not read_hours(plan, correct.replace("停止入馆", "停止售票"))
    assert not read_hours(plan, correct.replace("16:00", "19:00"))
    assert not read_hours(visit(name + "周末几点闭馆"), correct)


@pytest.mark.parametrize("invalid", [
    "长宁图书馆周日18:00闭馆。", "长宁图书馆新城分馆周日18:00闭馆。", "周日18:00闭馆。",
    LEFT + "闭馆时间另行通知。", LEFT + "节假日除外。", LEFT + "临时调整。"
])
def test_branch_is_required_even_when_title_names_it(invalid):
    """搜索结果、已读页和题目都要指向同一分馆。"""
    q = NAMES[0] + "周日几点闭馆"
    assert not read(q, mock_source(NAMES[0], invalid, 1)).brief()
    work = task(q)
    snapshot(work, invalid, title=NAMES[0])
    assert not listen(work)
    assert not read(q, mock_source(NAMES[1], LEFT, 2)).brief()


def test_two_sources_same_day_but_different_closing_times():
    """第一份原文同页写两馆，第二份只写一馆时仍能查出同一字段冲突。"""
    both = (NAMES[0] + "周日09:00开门，17:30闭馆。" +
            NAMES[1] + "周日10:15开门，18:00闭馆。")
    primary = page("周日开放指南", both)
    assert not read(QUERY, primary, mock_source(NAMES[1], RIGHT, 2)).conflict
    data = read(QUERY, primary, mock_source(NAMES[1], RIGHT.replace("18:00", "18:30"), 2))
    assert data.conflict and not data.brief()


@pytest.mark.parametrize("wanted,actual,available", (
    ("2028年2月29日", "2028年2月29日", True), ("2028年2月29日", "2028年3月1日", False),
    ("2027年2月29日", "2027年2月29日", False), ("2028年2月29日", "每天", False),
    ("周日", "周二至周六", False), ("周日", "周二至周日", True), ("周六", "周末", True),
))
def test_concrete_date_and_weekday(wanted, actual, available):
    """前后置的日期都保留，闰年日期和星期各自确认。"""
    name = NAMES[0]
    line = f"{name}{actual}09:00至18:50。"
    for prefix in [name + wanted, wanted + name]:
        query = prefix + "几点闭馆"
        plan = visit(query)
        assert plan.when == wanted and plan.names == (name,)
        assert bool(read_hours(plan, line)) is available
        if "年" in wanted:
            assert all(wanted in word for word in plan.queries())
            assert bool(read(query, mock_source(name, line, 1)).brief()) is available


def test_source_priority_and_same_location():
    """同一地域的词条和旅游攻略不挤掉明确的参观指南。"""
    policy = _Sources(_focus(NAMES[1] + "周日几点开馆"))
    items = [mock_source("长宁图书馆", "", i) for i in range(4)]
    official = mock_source(NAMES[1], "", 99)
    candidates = policy.order([*items,official])
    assert candidates[0]["url"] == official["url"]


@pytest.mark.parametrize("stamp", ["2008年8月1日", "2012年2月29日", "1984年10月17日"])
def test_front_date_with_duplicated_heading(stamp):
    """静态页日期行和完整正文相互印证，别名不播报，另一个介绍句里的普通数字不是第二个年份。"""
    q = "云崖高架桥哪年建成"
    sentence = f"{stamp}，“山间飞虹”——云崖高架桥建成通车。"
    body = f"桥梁工程简史 {stamp} 云崖高架桥建成通车 " + sentence + "云崖高架桥的建成，打开了交通发展新的一页。"
    data = read(q, page("桥梁工程简史", body))
    assert data.entries[0]["excerpt"] == sentence
    work = task(q)
    material(work, data)
    assert listen(work).local == f"云崖高架桥于{stamp[:4]}年建成。"
    assert not resolve(q, body.replace(stamp, "2021年2月29日", 1)).quotes


@pytest.mark.parametrize("bad", (
    "2006年5月8日，白芦桥计划建成。", "2006年5月8日，白芦桥旧桥建成通车。",
    "2006年5月8日，白芦桥通车。", "2006年5月8日，“预计未定”——白芦桥建成通车。",
    "2006年5月8日，白芦桥2008年建成通车。", "2006年5月8日，白芦桥建成通车。白芦桥2010年建成。",
    "2006年5月8日，白芦桥建成通车。白芦桥的建成时间在2007年。"
))
def test_exclude_unconfirmed_date(bad):
    """立项、通车、计划、补记冲突等不得借用为另一项确定事件。"""
    assert resolve("白芦桥哪年建成", bad) == EMPTY


def test_check_total_and_voice():
    """同句总量和分项都有单位，引用原文不丢，口语单独交付总高度。"""
    query = "耘海塔有多高"
    for text in ("耘海塔塔身高99.8米，天线杆高13.4米，总高度113.2米。",
                 "耘海塔总高113.2米，其中基座高13.4米，塔身高99.8米。"):
        info = read(query, page("耘海塔简介", text))
        assert info.entries[0]["excerpt"] == text
        work = task(query)
        material(work, info)
        assert listen(work).local == "耘海塔总高度113.2米。"
        for bad in (text.replace("113.2", "114"), text.replace("耘海塔", "西耘海塔"),
                    text.replace("总高", "预计总高"), text.replace("总高", "约总高"),
                    text.replace("99.8", "0"), text + "耘海塔总高度134米。", text.replace("。", "，。")):
            assert not focus_quote(query, bad)



@pytest.mark.parametrize("offline", [True, False])
def test_dispatch_uses_two_separate_venue_pages_and_verifies_report(lab, offline):
    """正式调度以本地网页和模型替身运行，耳机文字、云端文字和任务报告应同源。"""
    def model(prompt, execute, should_stop):
        """分别模拟不可用和模型试图在工作台写入不同错误结论。"""
        if offline:
            raise RuntimeError("无任务模型")
        execute("finish", dict(status="completed", answer="另一处晚八小时。", citations="S1"))

    def source(query):
        """每次只能取一个具名馆的正文，不把两个页面拼成回执之外的合成来源。"""
        index = NAMES.index(query)
        item = mock_source(query, [LEFT, RIGHT][index], index)
        return {"results": [dict(item, id=1)], "retrieved_at": "test"}

    lab.page = source
    lab.effect = model
    assert lab.issue("帮我查一下" + QUERY).status == "queued"
    saved = lab.wait("partial" if offline else "completed")
    assert tuple(lab.queries) == NAMES
    report = Path(saved["report"]).read_text(encoding="utf-8")
    line = lab.work.next_report()
    assert "新城分馆关门晚30分钟" in line.local and line.local in report
    assert line.cloud == spoken_units(line.local)
    assert "八小时" not in report



def test_same_page_postposed_weekday_preserves_existing_proof():
    """同页写清两馆时，星期放在“谁”前后都使用同一份完整证据。"""
    both = NAMES[0] + "周日09:00开门，17:30关门。" + NAMES[1] + "周日10:15开门，18:00关门。"
    proof = resolve(QUERY, both)
    assert proof.text == both
    assert resolve(QUERY.replace("周日哪家", "谁周日"), both) == proof
    assert resolve(QUERY.replace("周日哪家", "谁周六"), both) == EMPTY


def test_absolute_date_ignores_regular_hours_and_wrong_weekday():
    """同一日期还报了星期时须先核历法，与公历不一致时不转成普通周几。"""
    line = NAMES[0] + "2028年2月29日17:00闭馆。"
    correct = visit(NAMES[0] + "2028年2月29日周二几点闭馆")
    wrong = visit(NAMES[0] + "2028年2月29日周三几点闭馆")
    assert read_hours(correct, line)
    assert not read_hours(wrong, line)
    assert not read_hours(correct, line.replace("2028年2月29日", "每周二"))


@pytest.mark.parametrize("heading", ["错误说法", "辟谣", "假如", "未建项目计划"])
def test_actual_page_warning_disables_unqualified_search_title(heading):
    """不能只看搜索标题忽略正文页的辟谣、假设或计划语境。"""
    item = page("登高桥", "登高桥于2014年建成。")
    item["page"]["title"] = "登高桥" + heading
    assert not read("登高桥哪年建成", item).entries


@pytest.mark.parametrize("text", [
    "查一下我家旁边的图书馆周五几点开门", "内部博物馆周四要预约吗", "海边博物馆周六开门吗然后去帮我买票",
    "屏幕上这个博物馆周四开门吗", "海边博物馆和北霜图书馆周四谁周五开门早",
    "海边博物馆和海边博物馆分馆周日哪家关门晚", "海边博物馆周一周三开馆吗",
])
def test_public_rewrites_require_unambiguous_single_request(text):
    """含私人指代、混合动作、冲突条件或歧义对象时不能自产缩写查询。"""
    assert not visit(text)
