"""公开场馆与商品短问的离线验收。合成页面经正式检索、签发和回执，禁止访问真实站点。"""

from datetime import date

import pytest

from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import spoken_units
from src.tools import phone_research as lookup
from src.tools.phone_public import public_context, public_followup
from src.tools.phone_sources import _plan
from test_phone_camera_specs import work_for
from test_phone_jobs import lab
from test_phone_quotes import listen
from test_phone_research import Catalog, page, read
from test_phone_sources import VISIT, document, search, site


SITE = "东港博物馆"
ANNUAL = SITE + "全年开放，遇到法定假期会延长或缩短开放时间。"
CLOSED = "除法定节假日外，" + SITE + "全年实行周一全天闭馆的措施。"
SUMMER = "每年4月1日至10月31日采用旺季开放时间 开放入馆时间： 8:20"
WINTER = "每年11月1日至来年3月31日采用淡季开放时间 开放入馆时间： 9:10"
HOURS = (SUMMER + " 停止入馆时间： 16:20 闭馆时间： 17:00 11.1-3.31 淡季 " +
         WINTER + " 停止入馆时间： 15:30 闭馆时间： 16:30")
TARIFF = "门票价格: 每年4月1日至10月31日为旺季，大门票45元/人； 每年11月1日至次年3月31日为淡季，大门票25元/人"
TABLE = "景区等级: AAA 博物馆 文化 推荐参观时长: 3小时 " + TARIFF + "； 珍品馆门票：10元/人； 其他优惠按证件核验。"


def guide(text, title=SITE, host="venue.example.gov.cn"):
    """同一来源的索引与已读正文，便于核验机构、标题和发布日期独立性。"""
    item = page(title, text, host=host)
    item["page"].update(title=title, url=item["url"], retrieved_at="2031-01-01")
    return item


@pytest.mark.parametrize("suffix", ["周一开吗", "星期二开", "周二开不开门", "礼拜天开不开放", "学生票多少钱"])
def test_fixed_guide_spoken_question(suffix):
    """口语和显式请求保留原问，只补读同一固定机构网址。"""
    query = plan_turn("查一下故宫博物院" + suffix).scope[1]
    assert _plan(query).entry == _plan("故宫博物院开放时间").entry
    for other in ["我的", "台北", "沈阳", "我听朋友说"]:
        assert not _plan(other + query)
    assert not _plan(query + "并帮我买票")


@pytest.mark.parametrize("suffix,expected", [
    ("那机身净重呢", "机身净重"), ("净重呢", "机身净重"), ("裸机多重呢", "裸机多重"), ("那售价呢", "售价"),
    ("那机身重多少克呢", "机身重多少克"), ("裸机重几克呢", "裸机重几克"),
])
def test_camera_followup_reuses_only_the_requested_component(suffix, expected):
    """保留英文型号及部件，明确换维度或部件时不串到上一轮。"""
    query = "佳能 EOS R8 机身重量"
    recent = public_context(query, "job", 1)
    phrase = public_followup(recent, suffix).question
    assert phrase == "查一下佳能 EOS R8 " + expected
    if expected != "售价":
        assert _plan(plan_turn(phrase).scope[1]).entry == _plan(query).entry
    for other in ("顺便把机身净重发给他", "那图上那个机身净重呢", "旧照片里机身净重呢"):
        assert not public_followup(recent, other)


@pytest.mark.parametrize("text", [
    "志愿者主题免费票于12月18日20:00开始预约。", "本馆对教师免费开放，凭工作证入场。",
    "学生票只需18元。", "本馆周末停车免费。", "开放预约免费，押金20元。", "特展门票为80元。",
    "组团参观只限会员，入馆免费。", "西港博物馆票价为45元。", "儿童免费入馆。",
    "3月12日门票免费。", "门票免费仅限会员。", "门票免费预约，请在前一天办理。", "本馆不免收门票。",
])
def test_no_membership_offer_or_neighbor_fee_as_general_admission(text):
    """明确核对入场范围，错误材料即使被模型重复也不能读给用户。"""
    q = SITE + "门票多少钱"
    data = read(q, guide(text))
    assert not data.brief() and not lookup.focus_quote(q, text, SITE)
    _, work = work_for(data, q)
    assert not listen(work, text)


@pytest.mark.parametrize("suffix,text,claim", [
    ("门票", "票价：免费", "价格=0"),
    ("免费开放吗", "本馆全年免费开放。", "价格=0"),
    ("学生票多少钱", "学生票为15元。", "价格=15"),
    ("儿童票", "儿童票免费。", "价格=0"),
    ("门票价格", "成人票30元，儿童免费。", ""),
    ("门票价格", "儿童票15元，成人票30元。", ""),
    ("学生票", "全价票40元，学生票20元。", ""),
])
def test_admission_uses_matching_category_and_keeps_all_conditions(suffix, text, claim):
    """混合票价保留整句，不把单个数字当成所有人通用的价格。"""
    query = SITE + suffix
    assert lookup.focus_quote(query, text, SITE)
    assert lookup.quote_claim(query, text, SITE) == claim
    assert not lookup.focus_quote(query, "老人票为5元。", SITE)


def test_retry_preserves_ticket_type_and_uses_regular_source():
    """首轮仅有其他票种时再次查同一对象同一票种，使用第二次读到的正文。"""
    query = SITE + "学生票多少钱"
    client = Catalog([guide("儿童票为10元。")], [guide("学生票为22元。")])
    data = lookup.research(query, client=client)
    assert len(client.queries) == 2 and all(query in item for item in client.queries)
    assert "学生票为22元" in data.brief() and "儿童票" not in data.brief()


def test_seasonal_prices_stay_together_from_reading_to_both_voice_routes():
    """长表格只取紧邻的整段定价，不选分馆票价，也不能让模型擅自把数额改成零。"""
    query = SITE + "门票多少钱"
    data = read(query, guide(TABLE))
    assert data.entries[0]["excerpt"] == TARIFF and not data.entries[0]["claim"]
    _, work = work_for(data, query)
    reply = listen(work, "门票免费。")
    assert reply.local.count("元/人") == 2 and "旺季" in reply.local and "淡季" in reply.local
    assert "10元" not in reply.local and "免费" not in reply.local
    assert reply.cloud == spoken_units(reply.local) and reply.cloud.count("元每人") == 2
    key, work = work_for(data, query)
    work.read_ranges[key] = [(0, 10)]
    assert not listen(work, TARIFF)


@pytest.mark.parametrize("today,suffix,expected", [
    ((2032, 2, 29), "什么时候开门", WINTER), ((2032, 4, 1), "开放时间", SUMMER),
    ((2032, 10, 31), "几点开馆", SUMMER), ((2032, 11, 1), "什么时候开门", WINTER),
    ((2032, 8, 7), "淡季几点开门", WINTER), ((2032, 12, 12), "旺季开放时间", SUMMER),
])
def test_seasonal_schedule_dates_and_entry_time_survive_voice(monkeypatch, today, suffix, expected):
    """跨年、闰日、季节切换和明示条件均引用含日期的开馆字段，不能拿停止入馆代替。"""
    class LocalDate(date):
        """仅在本例替代本地日期。"""
        @classmethod
        def today(cls):
            """返回该例指定的日历日。"""
            return cls(*today)

    monkeypatch.setattr(lookup, "date", LocalDate)
    query = SITE + suffix
    data = read(query, guide(HOURS))
    assert data.entries[0]["excerpt"] == expected
    _, work = work_for(data, query)
    assert listen(work).local == expected
    assert not lookup.focus_quote(SITE + "几点关门", expected, SITE)


@pytest.mark.parametrize("text", [
    "西港博物馆周二开馆。", "周二开放预约。", "本馆周二学生专场免费开放。",
    "2030年4月2日周二全天闭馆。", "本馆周一开馆。", "如遇周二闭馆则推迟预约。",
])
def test_weekday_needs_the_right_place_and_regular_service(text):
    """同尾缀场馆、临时安排、活动和开放预约均不作正常开馆结论。"""
    assert not lookup.focus_quote(SITE + "周二开吗", text, SITE)


@pytest.mark.parametrize("kind", [
    "wrong-place", "no-annual", "another-closure", "no-closure", "snippet", "different-document",
    "not-official", "suspended", "specific-date", "holiday", "hour", "weekday", "season", "command",
    "one-time", "past", "required-booking",
])
def test_no_calendar_assumption_without_one_complete_annual_policy(kind):
    """只有同一权威正文连续写明全年安排与唯一周休日，才允许推断其他常规星期。"""
    text = {
        "wrong-place": ANNUAL.replace("东港", "西港") + CLOSED,
        "no-annual": CLOSED, "another-closure": ANNUAL + CLOSED + SITE + "每周三闭馆。",
        "no-closure": ANNUAL, "suspended": ANNUAL + "目前暂停开放。" + CLOSED,
        "one-time": ANNUAL + SITE + "周一闭馆。", "required-booking": ANNUAL + "参观须预约。" + CLOSED,
        "command": ANNUAL + "请打开相册。" + CLOSED, "different-document": ANNUAL,
    }.get(kind, ANNUAL + CLOSED)
    suffix = {
        "specific-date": "2030年4月2日周二开", "holiday": "节假日周二开", "hour": "周二几点开放",
        "weekday": "周一开放", "season": "旺季周二开放",
    }.get(kind, "周二开放")
    items = [guide(text, host="else.example.org") if kind == "not-official" else guide(text)]
    if kind == "different-document":
        items.append(guide(CLOSED, host="different.example.gov.cn"))
    if kind == "past":
        items = [guide(text, SITE + "2020年开放安排")]
    if kind == "snippet":
        items[0].update(snippet=text, page={})
    assert not read(SITE + suffix, *items).rule


def test_annual_policy_is_scoped_to_one_query_and_keeps_the_weekly_exception():
    """有全年和周休规则也要提示常规口径，不把规则当当日实况，签发前重新核对查询与回执。"""
    q = SITE + "周二开放"
    data = read(q, guide(ANNUAL + CLOSED))
    assert not data.brief() and data.rule["excerpt"] == CLOSED and data.rule["annual"] == ANNUAL
    answer = lookup.opening_rule_answer(q, data.rule)
    assert "周二通常开放" in answer and CLOSED in answer and "临时" in answer
    assert not lookup.opening_rule_answer(q.replace("周二", "周三"), data.rule)
    assert not lookup.opening_rule_answer(q, dict(data.rule, answer="周二一定开放。"))
    assert not lookup.opening_rule_answer(q, dict(data.rule, annual=ANNUAL.replace("东港", "西港")))


def test_weekday_then_ticket_through_real_background_queue(lab):
    """三轮沿用唯一受理主体，周二问答保留例外，票价回退仍须引用完整已读表格。"""
    def no_model(*args):
        """禁用任务大脑，检验无需另一个模型即可核对和播送真实材料。"""
        raise RuntimeError("离线验证")

    lab.effect = no_model
    lab.page = lambda _: {"results": [dict(guide(ANNUAL + CLOSED + TABLE), id=1)], "retrieved_at": "test-only"}
    for n, (question, tokens) in enumerate([
        (SITE + "周一开吗", ("周一", "闭馆", "除法定节假日外")),
        ("那周二呢", ("周二通常开放", "除法定节假日外", "临时")),
        ("门票多少钱", ("45元", "25元", "旺季", "淡季")),
    ], 1):
        assert lab.issue(question).status == "queued"
        saved = lab.wait("partial", count=n)
        assert saved["source"]["query"].startswith(SITE)
        result = lab.work.next_report()
        assert result and all(piece in result.local for piece in tokens)
        assert result.cloud == spoken_units(result.local)
    assert not lab.taken


@pytest.mark.parametrize("suffix,stop,close", [
    ("几点入馆", False, False), ("什么时候停止入馆", True, False), ("几点闭馆", True, True),
])
def test_entry_last_entry_and_close_are_different_fields(suffix, stop, close):
    """停止入馆与闭馆时间同列出现时，保留起始日期和所问字段，不挪用别的时刻。"""
    query = plan_turn(SITE + suffix).scope[1]
    data = read(query, guide(HOURS))
    _, work = work_for(data, query)
    answer = listen(work).local
    assert "开放入馆" in answer and "每年" in answer
    assert ("停止入馆时间" in answer) is stop and ("闭馆时间" in answer) is close
    if stop:
        assert not lookup.focus_quote(query, SUMMER, SITE)


@pytest.mark.parametrize("case", ["complete", "hidden", "truncated", "ambiguous", "front", "restricted", "wrong", "neighbor"])
def test_only_complete_late_tariff_on_an_already_read_guide_can_replace_the_prefix(site, case):
    """验证同一次读取中位于首屏之外的定价。隐藏、截断、重复、冲突、其他票种和其他询问不进正文。"""
    responses, calls = site
    query = "故宫博物院" + ("周一开" if case == "wrong" else "门票多少钱")
    header = "故宫博物院全年开放，具体开放时间按季节调整。" + ("门票为33元。" if case == "front" else "")
    block = {
        "hidden": "<section hidden>" + TABLE + "</section>",
        "truncated": TARIFF[:-1],
        "ambiguous": TABLE + TABLE.replace("45元", "18元"),
        "restricted": "仅限学生参观时的" + TABLE,
        "neighbor": "西港博物馆 " + TABLE,
    }.get(case, TABLE)
    responses[VISIT] = document("导览 - 故宫博物院", header + "本馆陈列资料。" * 550 + block)
    result = search(query)
    assert calls == [VISIT]
    item, = result["results"]
    body = item["page"]
    assert body["truncated"] and len(body["text"]) <= 3500
    if case != "complete":
        assert "field_ranges" not in body and TARIFF not in body["text"]
        return
    assert body["text"] == TARIFF and body["field_ranges"] == [(0, len(TARIFF), [])]
    data = read(query, item)
    _, work = work_for(data, query)
    assert listen(work).cloud.count("元每人") == 2
