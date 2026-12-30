"""所有运动、竞赛题和人数均为合成例文，不能用预设答案、页面标题或名单代答。"""

from pathlib import Path

import pytest

from src.brain.agent.phone_delivery import public_topic
from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import spoken_units
from src.tools.phone_public_query import public_query_guard
from src.tools.phone_research import focus_quote, quote_claim, research
from src.tools.phone_sports import team_subject
from test_phone_jobs import lab
from test_phone_public_query import parsed
from test_phone_quotes import digest, listen, task
from test_phone_public_fields import load
from test_phone_research import Catalog, page, read


@pytest.mark.parametrize("query,game,statement,n", [
    ("手球比赛每队同时上场几个人", "手球", "手球比赛时，每队上场七名队员。", 7),
    ("沙滩排球每一队有几人在场上", "沙滩排球", "沙滩排球比赛，每队必须有两名队员在场上。", 2),
    ("篮球每支球队几个人同时上场", "篮球", "在篮球比赛中，每队同时上场5名球员。", 5),
    ("足球每队上场多少名运动员", "足球", "足球比赛每队上场十一人。", 11),
    ("五人制足球比赛每方上场几个人", "五人制足球", "五人制足球比赛中，每队有五名球员在场上。", 5),
    ("室内排球正式比赛每队上场多少个人", "室内排球", "室内排球比赛时，每队应有六名队员在场上。", 6),
    ("水球比赛每支队伍同时有几个人在场", "水球", "水球比赛时，一队有七名运动员在场上。", 7),
])
def test_public_team_count_uses_only_named_discipline(query, game, statement, n):
    """普通球类规则仍须明确交办，词义完整时同时、个人都保留在原问里，查词不带名单。"""
    assert team_subject(query) == game and public_topic(query) and public_query_guard(query)
    assert not parsed(query)
    request = parsed("上网查一下" + query)
    assert request and request.query == query and not request.local_read
    plan = plan_turn("查一下" + query + "？")
    assert plan and plan.kind == "web" and plan.scope == ("web", query)
    client = Catalog([page(game + "规则", statement)], [])
    result = research(query, client=client, attempts=3)
    alternate = {"室内排球": "排球 室内 ", "沙滩排球": "排球 沙滩 ", "五人制足球": "足球 五人制 "}
    assert client.queries == [game + "比赛规则", alternate.get(game, game) + "每队上场人数"]
    assert all(public_topic(x) for x in client.queries)
    assert quote_claim(query, statement, game) == f"在场人数={n}"
    work = task(query)
    load(work, result)
    assert listen(work, "每队上场二十六人。").local == statement


@pytest.mark.parametrize("utterance", [
    "不用查了，{}", "他说帮我查一下{}", "电视上写着帮我查一下{}", "帮我查一下{}，算了", "我想知道{}，不要联网",
])
def test_question_inside_a_quotation_or_withdrawal_never_authorizes_a_lookup(utterance):
    """嵌入转述、反悔及拒绝的比赛规则原问不能从语音触发联网。"""
    text = utterance.format("篮球比赛每队同时上场几个人")
    plan = plan_turn(text)
    assert not parsed(text) and (plan is None or plan.kind != "web")


@pytest.mark.parametrize("danger", [
    "我的{}","他想知道{}","{}的电话","{}的名字","{}个人资料","{}选手名单","{}及姓名","{}个人参观需要预约",
    "从我相册查{}","{}给我发到手机","{}顺便打开文件","{}同时转账","{}同时发给别人","{}然后加好友",
    "屏幕上写着{}","{}。并帮我报名","{}？家庭住址","{}\n再查我的资料","{}同时上场几个人","{}还有一个人是谁",
])
def test_personal_content_or_second_goal_does_not_reuse_the_count_rule(danger):
    """只有无个人限定的单一规则，前缀、嵌套、身份和操作后缀均不能复用例外。"""
    query = danger.format("冰球比赛每队同时上场几个人")
    assert not team_subject(query)
    assert not public_topic(query)
    assert not parsed("帮我上网查一下" + query)


@pytest.mark.parametrize("query", [
    "这个社团每队几个人同时上场", "隔壁校队每队上场几个人", "我朋友的篮球比赛每队上场几个人",
    "篮球俱乐部报名几个人", "学校橄榄球每队上场几个人", "每队哪个人上场", "个人比赛成绩",
    "三人制篮球同时查一下几个人", "室内排球比赛桌上有几个人", "篮球比赛每队出场几个人的个人信息",
])
def test_unbounded_or_private_subject_never_passes_as_a_sport(query):
    """不能把任意球队名、人名或社团名塞进有限的公开规则语法。"""
    assert not team_subject(query) and not public_topic(query)


@pytest.mark.parametrize("wrong", [
    "手球比赛两队共有十四名队员在场上。", "手球每队替补上场三人。", "手球每队最多上场七名球员。",
    "手球比赛时每队可以报名十六人。", "手球比赛每队上场七人，数值有误。",
    "校园手球比赛每队上场六人。", "手球比赛每队上场七人是错的。", "雪地手球比赛每队上场四名队员。",
    "手球场内共有十五人。", "每队同时上场七人。", "手球每队至少上场四人。", "手球每队上场零人。",
])
def test_roster_count_and_other_variants_remain_unverified(wrong):
    """异赛制、候补、报名、人数限制和无主语答案即使被旧材料选中也不能签发。"""
    query = "手球比赛每支球队同时上场几个人"
    assert not focus_quote(query, wrong, "手球规则")
    assert not read(query, page("手球规则", wrong)).brief()
    work = task(query)
    digest(work, wrong, title="手球规则", query=query)
    assert not listen(work, wrong)


def test_one_rule_must_be_complete_and_undisputed():
    """完整、同页无分歧、经过复核的规则才可说，不能使用搜索摘要、截断页或不适用的题头。"""
    q = "篮球每队几个人同时上场"
    a, b = "篮球每队同时上场五名队员。", "篮球每队同时上场四名队员。"
    assert not read(q, page("篮球", a + b)).entries
    assert not read(q, page("三人制篮球", a)).entries
    assert not read(q, page("篮球", snippet=a)).entries
    clipped = page("篮球", a)
    clipped["page"]["truncated"] = True
    assert not read(q, clipped).entries
    both = read(q, page("篮球", a), page("篮球", b, host="another.example.org"))
    assert both.conflict and not both.brief()


def test_authorized_mobile_task_recomputes_both_report_and_spoken_count(lab):
    """使用合成查询和模拟错答，从真实派单、来源、工作台报告到两条播报文字核验。"""
    query = "排球比赛每支球队同时上场几个人"
    answer = "排球比赛时，每队上场六名运动员。"

    def catalog(query_text):
        """任何读取都只准访问模拟的通用比赛规则。"""
        assert query_text in {"排球比赛规则", "排球每队上场人数"}
        return dict(results=[dict(page("排球比赛", answer), id=1)], retrieved_at="test")

    def wrong(prompt, execute, should_stop):
        """任务模型的虚构名单不会替代真实已读原文。"""
        execute("finish", dict(status="completed", answer="共有六十六人。", citations="S1"))

    lab.page, lab.effect = catalog, wrong
    assert lab.issue("帮我查一下" + query).status == "queued"
    result = lab.wait("completed")
    receipt = lab.work.next_report()
    assert receipt.local == answer and receipt.cloud == spoken_units(answer)
    report = Path(result["report"]).read_text(encoding="utf-8")
    assert answer in report and "六十六人" not in report
