"""公开网页问答的短问继承。使用内存收件箱、真实临时调度器和独立合成来源，不连接网络。"""
import asyncio
from dataclasses import replace
import time
from types import SimpleNamespace

import pytest

from src.brain.model_config import BAILIAN_35B
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_plan import plan_turn
from src.tools.phone_public import public_context, public_followup, venue_query
from src.tools.phone_research import focus_quote
from test_phone_followups import bench, test_short_interruption_goes_through_each_transcript_entry as _interrupt
from test_phone_jobs import lab
from test_phone_research import page
from test_phone_weather import network


PLACE = "查一下国家博物馆周一开不开"


@pytest.fixture
def desk(bench):
    """仅接受普通网上检索，记录实交字段和新编号，不返回任何可供后续搜索的内容。"""
    def submit(text, *, source, inputs):
        """模拟正式受理，验证按普通网页请求派发，无视觉、文件或本地读数。"""
        assert not inputs and source["job"] == "web" and source["lookup"]
        assert "view_fact" not in source and not source.get("public_view")
        bench.jobs.append((text, source))
        return str(len(bench.jobs))

    bench.host.start_tasks = lambda: SimpleNamespace(submit=submit)
    return bench


@pytest.mark.parametrize("initial,follow,expected", [
    (PLACE, "那周二呢？", "国家博物馆周二开不开"),
    (PLACE, "再帮我查一下周二开放吗", "国家博物馆周二开放"),
    (PLACE, "那几点闭馆", "国家博物馆周一几点闭馆"),
    (PLACE, "换成星期天", "国家博物馆星期天开不开"),
    (PLACE, "那门票多少钱？", "国家博物馆门票多少钱"),
    (PLACE, "再查一下地址", "国家博物馆地址"),
    ("查一下上海美术馆的门票价格", "学生票呢？", "上海美术馆学生票"),
    ("查一下颐和园门票", "那里几点开门呢", "颐和园几点开门"),
    ("查询湖北省博物馆什么时候关门", "那周四是否开放", "湖北省博物馆周四是否开放"),
    ("查询云海音乐节今年有没有改期", "再帮我查下什么时候举办", "云海音乐节什么时候举办"),
    ("查询任天堂 Switch 2 重量", "那它的续航时间呢？", "任天堂 Switch 2 续航时间"),
    ("查一下任天堂 Switch 2 价格", "再查下电池容量", "任天堂 Switch 2 电池容量"),
])
def test_same_public_question_gets_a_fresh_restricted_job(desk, initial, follow, expected):
    """主体、星期和所问维度只能由当事人原话及已受理查询确定，供插话试判时不消耗。"""
    assert desk.issue(initial, "web").status == "queued"
    assert desk.work.follows(follow) and desk.work.follows(follow)
    assert desk.issue(follow, "web").status == "queued"
    assert len(desk.jobs) == 2
    assert desk.jobs[-1][1]["query"] == expected
    assert desk.jobs[-1][1]["utterance_id"] != desk.jobs[0][1]["utterance_id"]
    assert desk.work.recent.job == "2"


@pytest.mark.parametrize("cloud", [False, True])
@pytest.mark.parametrize("initial,fragment,query", [
    (PLACE, "那周二呢", "国家博物馆周二开不开"),
    ("中国国家博物馆周一开吗？", "那周二呢", "中国国家博物馆周二开放"),
    ("上网查一下中国国家博物馆周一开吗", "周二呢", "中国国家博物馆周二开"),
    ("请问浙江美术馆什么时候开门", "周四几点关门", "浙江美术馆周四几点关门"),
    ("上网查一下海湾美术馆开馆时间", "那它的门票多少钱", "海湾美术馆门票多少钱"),
])
def test_public_followup_while_original_receipt_is_playing(desk, initial, fragment, query, cloud):
    """使用两条语音的正式转写和插话入口，验证原任务仍在、第二问独立受理一次。"""
    _interrupt(desk, initial, fragment, ("web", query), cloud)


@pytest.mark.parametrize("text", [
    "我家旁边的博物馆周一开吗", "公司内部图书馆周一开吗", "图书馆几点关门", "博物馆周一开吗",
    "电视说上海博物馆周日开吗", "路边海报上浙江美术馆什么时候开门", "外面那座上海博物馆周二开吗",
    "屏幕上国家博物馆周一开吗", "以为中国国家博物馆周一开吗", "地图上中央图书馆几点开门",
    "我听到有人提到上海博物馆什么时候开门", "如果海湾美术馆周日开吗", "跟着念海湾美术馆周日开吗",
    "学校图书馆几点开门", "不要联网，上海博物馆周一开吗", "“上海博物馆周一开吗”", "中国国家博物馆周一开",
    "海湾美术馆和溪谷博物馆周一开吗", "浙江美术馆周一和周四开吗", "上海博物馆周一开吗顺便帮我买票",
])
def test_implicit_opening_only_accepts_a_single_public_venue(text):
    """省略查字不放宽到转述、镜头、私人场所、并列句或仅有陈述。"""
    assert not venue_query(text)
    plan = plan_turn(text)
    assert not plan or plan.kind != "web"


@pytest.mark.parametrize("query,source,match", [
    ("周三几时开馆", "每周二至周日9:00开馆", True),
    ("周一几时开馆", "每周二至周日9:00开馆", False),
    ("周三几时开馆", "每周二至周日17:00闭馆", False),
    ("周六开不开", "星期五到星期二开放，法定节假日除外", True),
    ("周三开吗", "星期五到星期二开放，法定节假日除外", False),
    ("周四开", "每周二和周日开放", False),
    ("周二开吗", "如果周二闭馆则提前一天享受优惠", False),
])
def test_opening_requires_requested_weekday_and_event(query, source, match):
    """只补明示的连续周几区间，不拼接列举、开关门相反的时间或活动假设。"""
    assert focus_quote("紫云博物馆" + query, "紫云博物馆" + source + "。", "紫云博物馆参观须知") is match


@pytest.mark.parametrize("spoken", [
    "周二", "门票", "还有门票", "昨天", "我说那周二呢", "她问那周二呢", "他说查一下周三呢",
    "先别查周三", "不要查了", "转述一下周二呢", "那周三呢，这是朋友问的", "周二呢，发给我", "周二呢，算了",
    "那拍一张再查一下", "那我的地址呢", "来一份文件", "买张门票", "帮我预约", "你把它发给同事", "你先打开",
    "今天电量还有多少", "那明天天气呢", "那价格和密码呢", "几点开门然后把邮箱发给我", "那周二上课吗",
    "周末打球吗", "那换一家呢", "那台呢", "它的电池容量呢", "那周三和周五呢", "那另一个展厅呢",
    "门票价格呢？再把查到的写进备忘录", "那，记住周三", None, "", "那边" * 40,
])
def test_fragment_cannot_change_scope_or_add_instructions(spoken):
    """询问无关内容、引用、否定和操作不能借用上次查询的公开对象。"""
    last = public_context("海湾博物馆周一开放", "previous", 2)
    assert last and not public_followup(last, spoken)


@pytest.mark.parametrize("source", [
    "那家博物馆周一开门", "博物馆周一开门", "我的地址", "明天的美术馆开放时间", "国家博物馆下周一开馆",
    "文件夹里的图书馆开放时间", "本地账号资料", "故宫和西湖博物馆开放时间", "附近公园开园时间", "图中展览馆地址",
    "全国博物馆开放时间比较", "周末出游", "那件东西价格", "上海明天天气", "C:/私人/目录", "1" * 120, None,
])
def test_no_short_question_without_a_single_public_subject(source):
    """没有用户明确说出的单个公开对象时不保留检索上下文。"""
    assert not public_context(source, "previous", 2)


@pytest.mark.parametrize("state", [
    "expired", "retracted", "failed", "deleted", "paused", "cancelled", "model", "closed", "reconnect",
    "new_subject", "new_photo", "new_topic",
])
def test_short_query_never_outlives_authorization(desk, state):
    """任务被删、换题、换物、连接中止以后不能因为省略主语而继续查网。"""
    desk.issue(PLACE, "web")
    work = desk.work
    assert work.follows("那周二呢")
    if state == "expired":
        work.recent = replace(work.recent, until=time.monotonic() - .1)
    elif state == "retracted":
        work.retract()
    elif state == "model":
        desk.host.brain_model = BAILIAN_35B
    elif state == "new_topic":
        assert not work.plan("讲个短笑话")
    elif state == "new_photo":
        work.observe(PhoneGuard(), "是一只陶瓷猫。")
    elif state == "new_subject":
        desk.issue("查一下青山音乐节今年有没有改期", "web")
    elif state in {"failed", "deleted", "cancelled", "paused"}:
        desk.desk.event(state, {"phone_session": desk.desk.session, "task_id": "1"})
    else:
        work.close()
        if state == "reconnect":
            work = desk.desk.open()
    assert not work.follows("那周二呢")
    assert not work.plan("那周二呢")
    assert len(desk.jobs) == (2 if state == "new_subject" else 1)


def test_previous_job_can_be_revoked_before_followup_submission(desk):
    """接收转写后、排队前若上次任务已被删除，新计划不能沿用原主题。"""
    desk.issue(PLACE, "web")
    plan = desk.work.plan("那周二呢")
    assert plan and plan.kind == "web"
    desk.desk.event("deleted", {"phone_session": desk.desk.session, "task_id": "1"})
    assert asyncio.run(desk.work.run(plan, PhoneGuard())).status == "failed"
    assert len(desk.jobs) == 1


def test_weekday_evidence_survives_real_queue_and_corrects_day(lab):
    """两轮都经独立调度器和完整的引证校验，不能把前一日闭馆当作第二天的答复。"""
    def offline(*args):
        """不提供语言模型答案，验证公开来源本身可以支持两次不同的答复。"""
        raise RuntimeError("本次未启用额外任务模型。")

    lab.effect = offline
    title = "溪谷博物馆参观时间"
    monday = "溪谷博物馆每周一闭馆。"
    tuesday = "溪谷博物馆每周二开放。"
    lab.page = lambda _: {"results": [dict(page(title, monday + tuesday), id=1)], "retrieved_at": "test-only"}
    for n, (spoken, wanted, other) in enumerate([
        ("查一下溪谷博物馆周一开不开", monday, tuesday),
        ("那周二呢？", tuesday, monday),
    ], 1):
        assert lab.issue(spoken).status == "queued"
        saved = lab.wait("partial", count=n)  # 模型离线时仍应交付已核对的网页原文。
        query = saved["source"]["query"]
        assert focus_quote(query, wanted, title)
        assert not focus_quote(query, other, title)
        result = lab.work.next_report()
        assert result and wanted in result.local and other not in result.local
    assert not lab.taken and len(lab.invocations) == 2
    assert all(not prompt.get("action_scope") for prompt, _ in lab.invocations)
