"""同一开口内的公开查询和本机状态。模拟预报、合成聚合值，检查跨任务实际参数。"""

import asyncio
from uuid import UUID

import pytest

from src.brain.agent.phone_delivery import public_topic, spoken_research
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_plan import plan_turn
from src.tools import phone_status
from test_phone_followups import bench
from test_phone_spoken_status import measured
from test_phone_weather import network


@pytest.mark.parametrize("utterance,topic,spoken", [
    ("查查电脑 CPU 和广州明天的天气", "广州明天的天气", "百分之27"),
    ("查下北京今天的天气，顺便看看电脑还有多少电", "北京今天的天气", "百分之63"),
    ("帮我看下本机剩余空间，深圳明天下不下雨？", "深圳明天下不下雨", "41G"),
    ("我这台电脑还剩多少电，顺便查上海明天要不要带伞？", "上海明天要不要带伞", "百分之63"),
    ("查看电脑电量，顺便上网查天津明天的天气", "天津明天的天气", "百分之63"),
])
def test_forecast_never_includes_local_reading(measured, utterance, topic, spoken):
    """后台只拿到天气子句，本机指标由本机独立获取并在受理时播出。"""
    line = measured.issue(utterance, "web")
    assert line.status == "queued" and spoken in line.local and "天气" in line.local
    (query, source), = measured.jobs
    assert (query, source["query"]) == (topic, topic)
    assert public_topic(query) and source["lookup"] and source["job"] == "web"
    # 任意一段随机编号都可能包含 911。严格核对全量字段和两种编号，不对随机数据做子串匹配。
    turn = UUID(hex=source["utterance_id"])
    assert turn.version == 4 and turn.hex != measured.desk.session
    assert source == {"kind": "phone_voice", "session": measured.desk.session, "brain_model": measured.desk.model,
                      "utterance_id": turn.hex, "job": "web", "lookup": True, "query": topic}


def test_missing_local_measurement_does_not_cancel_forecast(measured, monkeypatch):
    """只读工具发生故障时不能谎报读数，已受理查询也不能重发、取消或静默消费。"""
    def interrupted(fields, question):
        """受理后才可能发生的读数失败。"""
        assert len(measured.jobs) == 1
        raise OSError("虚拟仪表故障")

    monkeypatch.setattr(phone_status, "read_requested", interrupted)
    result = measured.issue("查查电脑 CPU 和广州明天的天气", "web")
    assert "没能读到" in result.local and "后台" in result.cloud and len(measured.jobs) == 1


def test_pre_acceptance_turn_must_be_current(measured):
    """会话仍在但当前问题已更换时不能补交被替换的话轮。"""
    plan = measured.work.plan("查查电脑 CPU 和广州明天的天气")
    assert plan.local_read
    answer = asyncio.run(measured.work.run(plan, PhoneGuard(), active=lambda: False))
    assert answer.status == "failed" and not measured.jobs and not measured.reads


@pytest.mark.parametrize("question", [
    "上网查询本机还有多少电和广州的天气", "上网看看 CPU 占用，再查上海天气", "同事让我查电脑电量和北京明天天气",
    "我说查查电脑 CPU 和广州明天的天气", "先别查我电脑 CPU 和广州的天气", "别做表格也别查天气",
    "把之前那张照片里的菜单做成表格", "把刚才拍的菜单做成表格", "把屏幕上的内容整理成一份文档",
    "将电脑桌面上的所有物品做个清单", "把桌面上的文件做成表格", "把上次拍的价格表做成一张表格",
])
def test_unavailable_sources_cannot_start_job(question):
    """过期画面、电脑桌面和上传状态的指令不授权后台任务。"""
    plan = plan_turn(question)
    assert not plan or plan.kind == "clarify" and not plan.view and not plan.lookup


@pytest.mark.parametrize("question,expected", [
    ("帮我上官网确认一下故宫博物院的开放安排", "故宫博物院的开放安排"),
    ("蚕为什么要结茧，去网上查查吧", "蚕为什么要结茧"),
    ("替我搜索一下白露的由来，带上出处", "白露的由来"),
    ("帮我上网查一下珠峰有多高，简单地讲讲", "珠峰有多高"),
])
def test_public_question_ends_before_response_style(question, expected):
    """允许倒装及独立回答风格，任何额外指令不成为查询主题。"""
    plan = plan_turn(question)
    assert plan and plan.kind == "web" and plan.scope == ("web", expected)


@pytest.mark.parametrize("question", [
    "我的住址有多远，去网上查查吧", "把我的文档放到桌面，去网上查查吧", "这是什么牌子，帮我搜一下",
    "手机，去网上查查", "我说蚕为什么要结茧，去网上查查", "白露是什么，去网上查查然后打印",
    "你知道我公司的密码是什么，去网上查查", "查下电脑内存占用", "请问今天几点",
])
def test_search_suffix_does_not_grant_extra_authority(question):
    """二次动词、私密资料和当前画面不能从一个尾句取得公网权限。"""
    assert not spoken_research(question)
