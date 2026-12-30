"""日常天气和供电的连续问答。仅用合成预报、模拟系统输出与内存声卡。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import numpy as np
import pytest

from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import valid_cloud_line
from src.omni.phone_work import PhoneDesk
from src.tools import phone_status, phone_weather as weather, system_info
from test_bailian_prompt import answer, ask, forbidden, hear, phone, replay
from test_phone_followups import bench
from test_phone_interrupt import decide, local_phone
from test_phone_spoken_status import measured
from test_phone_weather import _breeze, network


@pytest.mark.parametrize("initial, continuation, period, wet", [
    ("上海明天下午五点下雨吗", "六点呢", "明天18点", True),
    ("上海明天下午五点下雨吗", "那六点会下雨吗", "明天18点", True),
    ("上海明天下午五点下雨吗", "六点半呢", "明天18点到19点", True),
    ("上海明天下午五点下雨吗", "六点到九点呢", "明天18点到21点", True),
    ("上海明天下午五点下雨吗", "那到六点呢", "明天17点到18点", False),
    ("上海明天下午天气如何", "18:30 呢", "明天18点到19点", True),
    ("上海明天下午天气如何", "06:30 呢", "明天6点到7点", False),
    ("上海明天下午天气如何", "明早六点呢", "明天6点", False),
    ("上海明天下午天气如何", "后天六点呢", "后天6点", False),
    ("上海明天上午天气如何", "六点呢", "明天6点", False),
    ("上海明天下午天气如何", "早上六点呢", "明天6点", False),
    ("上海明天晚上天气如何", "七点以后会下雨吗", "明天19点到24点", False),
    ("上海明天晚上天气如何", "那六点之后呢", "明天18点到24点", True),
    ("上海明天晚上天气如何", "那七点半以后会下雨吗", "明天19点到24点", False),
    ("上海明天晚上天气如何", "十二点呢", "后天0点", False),
    ("上海明天晚上天气如何", "12:00 呢", "明天12点到13点", False),
    ("上海明天晚上天气如何", "那夜里十二点半呢", "后天0点到1点", False),
    ("上海明天晚上天气如何", "中午十二点呢", "明天12点", False),
    ("上海明天中午有雨吗", "一点呢", "明天13点", False),
    ("上海明天晚上十点到后天早上六点天气如何", "六点呢", "明天6点", False),
])
def test_implicit_clock_is_grounded_in_the_previous_period(measured, network, initial, continuation, period, wet):
    """六点与十八点的合成天气相反。检查出网参数和取回后播报的结论，不能仅看路由。"""
    calls = network(lambda req: httpx.Response(200, json=_breeze(req)))
    measured.issue(initial, "web")
    assert measured.work.follows(continuation)
    measured.issue(continuation, "web")
    request, source = measured.jobs[-1]
    assert request == source["query"] and request.startswith("上海" + period)
    reply = weather.forecast(request)
    assert reply.status == "completed" and "上海" in reply.answer
    assert ("82%" in reply.answer) == wet and ("0%" in reply.answer) != wet
    assert calls and not measured.reads


@pytest.mark.parametrize("phrase, expected", [
    ("明天北京最高温是多少", "最高14度"),
    ("北京明天最低温多少度", "最低10度"),
    ("北京明天最高温和最低温各多少", "最高14度，最低10度"),
    ("北京明天的最低温与最高温分别是几度", "最低10度，最高14度"),
    ("北京明天最高温最低温是多少", "最高14度，最低10度"),
    ("最高气温和最低气温各多少", "最高14度，最低10度"),
])
def test_extreme_temperatures_are_spoken_in_the_requested_order(measured, network, phrase, expected):
    """高温、低温、倒序双问都对应同一城市和指定日期。"""
    network(lambda req: httpx.Response(200, json=_breeze(req)))
    if "北京" not in phrase:
        measured.issue("北京明天会下雨吗", "web")
    measured.issue(phrase, "web")
    request = measured.jobs[-1][0]
    assert weather.weather_request(request) == ("web", request)
    answer = weather.forecast(request).answer
    assert expected in answer and "降水概率" not in answer


@pytest.mark.parametrize("phrase", ["我这儿呢", "那我这边呢", "我现在的位置呢", "那我现在这个地方的天气呢"])
def test_private_location_is_never_inferred_from_a_previous_city(measured, phrase):
    """日期和时段可以继续用，换成当前位置必须等用户说出城市。"""
    measured.issue("北京明天下午五点天气如何", "web")
    info = measured.issue(phrase, "clarify")
    assert info.status == "needs_input" and "城市" in info.local and len(measured.jobs) == 1
    measured.issue("上海", "web")
    new = measured.jobs[-1][1]["query"]
    assert new.startswith("上海明天17点") and "北京" not in new and "我" not in new


def test_place_names_and_explicit_two_city_comparison(measured):
    """承接词不能吞掉那曲的首字，指名两地比较时保留时间及两座城市。"""
    measured.issue("上海明天下午天气如何", "web")
    measured.issue("那曲呢", "web")
    assert measured.jobs[-1][1]["query"] == "那曲明天下午天气如何"
    measured.issue("那上海和北京哪个更暖和", "web")
    assert measured.jobs[-1][1]["query"] == "上海和北京明天下午哪个更暖和"


def test_local_place_clarification_is_bound_to_the_prior_task(measured):
    """普通“我这儿呢”不能触发天气查询，依赖历史的补问在撤回后同样失效。"""
    assert not plan_turn("我这儿呢")
    measured.issue("北京明天晚上有雨吗", "web")
    pending = measured.work.plan("我这儿呢")
    assert pending and pending.kind == "clarify"
    measured.desk.event("cancelled", {"phone_session": measured.desk.session, "task_id": "1"})
    assert asyncio.run(measured.work.run(pending, PhoneGuard())).status == "failed"
    assert not measured.work.plan("广州") and len(measured.jobs) == 1


@pytest.mark.parametrize("phrase", [
    "那明天下雨", "他说那六点会下雨吗", "我这边住址", "这张图里七点以后", "那七点呢然后发消息",
    "那六点呢，算了", "别查上海了", "七点以后关机", "那就不用查天气了", "这个电池的最高温是多少",
])
def test_negative_conversational_or_non_weather_queries_remain_outside_the_forecast(measured, phrase):
    """承接不能把陈述、转述、动作和无关信息重新包装成城市天气。"""
    measured.issue("上海明天下午五点下雨吗", "web")
    assert not measured.work.follows(phrase)
    picked = measured.work.plan(phrase)
    assert not picked or not picked.lookup
    assert len(measured.jobs) == 1 and not measured.reads


@pytest.mark.parametrize("phrase", ["还剩百分之几", "还有百分之多少啊", "还有几成", "还剩几成电", "百分之多少呢", "剩几成了"])
def test_battery_percent_after_runtime_uses_a_new_measurement(measured, phrase):
    """剩余时间与剩余百分比不能互相比，也不能复述旧的采样。"""
    assert "1小时10分钟" in measured.issue("电脑还能用多久").local
    measured.values.charge = 57
    line = measured.issue(phrase)
    assert "百分之57" in line.local and "分钟" not in line.local
    assert measured.estimates == ["battery"] and measured.reads == ["battery", "battery"]


def _supply(monkeypatch, source, state):
    """注入单次系统采样。外接电池行和硬件编号不允许流入语音。"""
    calls = []

    def read(cmd, **options):
        """只允许一次已有的电池命令，不开新的进程查电源。"""
        assert cmd == ["pmset", "-g", "batt"]
        calls.append(cmd)
        return SimpleNamespace(stdout=source + "\n -ExternalBattery-0 (id=9876) 31%; charged; present: true\n"
                               f" -InternalBattery-0 (id=1234) 73%; {state}; 2:00 remaining present: true\n")

    monkeypatch.setattr(system_info.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(system_info.subprocess, "run", read)
    monkeypatch.setattr(phone_status, "get_system_info", system_info.get_system_info)
    return calls


@pytest.mark.parametrize("source, state, phrase, detail, status", [
    ("Now drawing from 'Battery Power'", "discharging", "电源接上没", "目前由电池供电", "completed"),
    ("Now drawing from 'AC Power'", "discharging", "电源接上没", "目前由外接电源供电", "completed"),
    ("Now drawing from 'AC Power'", "charging", "我的电脑靠什么供电", "外接电源供电", "completed"),
    ("Now drawing from 'AC Power'", "not charging", "那电源接上没有", "已接入电源，未充电", "completed"),
    ("Now drawing from 'AC Power'", "charging", "正在充电没", "充电中", "completed"),
    ("Now drawing from 'AC Power'", "charging", "充上没", "充电中", "completed"),
    ("Now drawing from 'AC Power'", "charging", "还充着吗", "充电中", "completed"),
    ("Now drawing from 'AC Power'", "charging", "充电了吗", "充电中", "completed"),
    ("Now drawing from 'AC Power'", "AC attached", "还在充吗", "没有说明是否正在充电", "partial"),
    ("Now drawing from 'AC Power'", "not charging", "在充电吗", "已接入电源，未充电", "completed"),
    ("", "unknown", "还在充吗", "没有说明是否正在充电", "partial"),
    ("", "discharging", "充电器接上没", "没有说明是否已接入电源", "partial"),
    ("Now drawing from 'UPS'", "discharging", "接上了吗", "没有说明是否已接入电源", "partial"),
    ("Now drawing from 'Battery Power'\nNow drawing from 'AC Power'", "discharging",
     "电源插上没", "没有说明是否已接入电源", "partial"),
    ("Now drawing from 'Battery Power'\n  Now drawing from 'AC Power'", "discharging",
     "电源插上没", "没有说明是否已接入电源", "partial"),
    ("Now drawing from 'Battery Power'", "charging", "接上没", "没有说明是否已接入电源", "partial"),
])
def test_supply_and_charging_use_their_own_evidence(measured, monkeypatch, source, state, phrase, detail, status):
    """外接电源但未充电、放电仍接电、来源缺失或互相矛盾，各自保留可读的电量。"""
    calls = _supply(monkeypatch, source, state)
    initial = measured.issue("我电脑还剩多少电")
    assert "供电" not in initial.local and "小时" not in initial.local
    result = measured.issue(phrase)
    assert len(calls) == 2 and result.status == status
    assert detail in result.local and "百分之73" in result.local and result.local == result.cloud
    assert not any(term in result.local for term in ("1234", "9876", "31", "Internal", "External", "小时"))
    assert not measured.jobs


@pytest.mark.parametrize("phrase", ["还在充吗", "正在充电没", "还有几成", "还剩百分之几", "插上没"])
def test_short_battery_followup_cannot_switch_from_another_subject(measured, phrase):
    """有歧义的省略句只允许接电池话题，换题后不能读取状态。"""
    measured.issue("现在几点")
    assert not measured.work.follows(phrase)
    assert not measured.work.plan(phrase)
    assert measured.reads == ["time"]


@pytest.mark.parametrize("phrase", ["正在充电", "还在充", "他说正在充电没", "手机还在充吗", "我的耳机还剩几成", "不用看电源了"])
def test_battery_followup_rejects_other_devices_and_statements(measured, phrase):
    """即使上一条是电量，陈述、转述、撤回和其他设备也不自动重新采样。"""
    measured.issue("电脑还能用多久")
    assert not measured.work.follows(phrase)
    assert not measured.work.plan(phrase)
    assert measured.reads == ["battery"] and not measured.jobs


def test_recheck_keeps_the_requested_power_state_and_uses_one_new_snapshot(measured, monkeypatch):
    """供电来源与充电状态都按问法复测，不把它们改成两次电量百分比相减。"""
    first = _supply(monkeypatch, "Now drawing from 'Battery Power'", "discharging")
    assert "由电池供电" in measured.issue("电脑电源接上了没").local
    next_source = _supply(monkeypatch, "Now drawing from 'AC Power'", "charging")
    assert "由外接电源供电" in measured.issue("现在呢").local
    assert "充电中" in measured.issue("还在充吗").local
    plugged = _supply(monkeypatch, "Now drawing from 'AC Power'", "not charging")
    assert "未充电" in measured.issue("现在呢").local
    assert list(map(len, (first, next_source, plugged))) == [1, 2, 1]


def test_supply_on_non_macos_never_starts_a_subprocess(monkeypatch):
    """非 Mac 平台保留原有不可用说明，不能启动 pmset。"""
    monkeypatch.setattr(system_info.platform, "system", lambda: "Windows")
    monkeypatch.setattr(system_info.subprocess, "run", forbidden)
    result = phone_status.read_status("battery", "电源接上没")
    assert result.status == "no_answer" and "电量" in result.answer


@pytest.mark.parametrize("initial, question, expected", [
    ("上海明天下午五点下雨吗", "那六点会下雨吗", ("web", "上海明天18点会下雨吗")),
    ("广州明天晚上天气如何", "七点以后会下雨吗", ("web", "广州明天19点到24点会下雨吗")),
    ("北京明天有雨吗", "我这儿呢", ()),
    ("电脑还能用多久", "还剩百分之几", ("battery",)),
    ("我电脑还剩多少电", "电源接上没", ("battery",)),
    ("我电脑还剩多少电", "正在充电没", ("battery",)),
    ("我电脑还剩多少电", "还在充吗", ("battery",)),
])
@pytest.mark.parametrize("cloud", [False, True])
def test_followup_enters_the_same_authorized_tool_on_both_voice_paths(measured, initial, question, expected, cloud):
    """经两路最终转写入口，第二问不应误进取图、闲聊或无城市的网页搜索。"""
    if cloud:
        async def check_cloud():
            """使用内存事件和可区分的合成语音，核对实际选中的工具和短回执。"""
            desk = PhoneDesk(measured.host, cloud_voice=True)
            client = phone(phone_work_factory=desk.open)
            client.prompt_audio = AsyncMock(return_value=np.full(1200, -.5, np.float32))
            session = replay(client)
            client._devices, client._phone_session = session.devices, session
            try:
                for number, text in enumerate((initial, question)):
                    key = f"item{number}"
                    turn = await ask(session, key, text)
                    answer(session, key, "普通主回答。", size=1200)
                    assert turn.plan and turn.check
                    await asyncio.wait_for(turn.check, 2)
                    hear(session, 2400)
                assert turn.plan.scope == expected
                lines = [call.args[0] for call in client.prompt_audio.await_args_list]
                assert len(lines) == 2 and all(valid_cloud_line(line) and "画面" not in line for line in lines)
            finally:
                session._cancel_turns()
                desk.close()

        asyncio.run(check_cloud())
    else:
        _, pipe, _ = local_phone()
        pipe.frame_at = lambda _: None
        pipe.phone_work = measured.work
        try:
            for text in (initial, question):
                decide(pipe, pipe._phone_started(), text)
                _, guard, work, plan, evidence = pipe.take_phone_work()
                assert not evidence
                result = asyncio.run(work.run(plan, guard))
                assert result.status in {"queued", "completed", "partial", "needs_input"}
                guard.generating = False
                guard.consumed = guard.submitted
            assert plan.scope == expected
        finally:
            pipe.invalidate()
    assert len(measured.jobs) == (0 if expected == ("battery",) else 2 if expected else 1)
    assert measured.reads == (["battery", "battery"] if expected == ("battery",) else [])
