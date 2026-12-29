"""合成天气、本机读数和前台短追问回放。严禁访问预报服务、真实设备或推理后端。"""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import re
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import httpx
import numpy as np
import pytest

from src.brain.model_config import BAILIAN_35B, MODEL
from src.omni import bailian_client
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import receipt, valid_cloud_line
from src.omni.phone_work import PhoneDesk
from src.omni.task_pipeline import TaskPipeline, Utterance
from src.tools import phone_status, phone_weather as weather, system_info
from test_bailian_prompt import answer, ask, forbidden, phone, replay
from test_phone_jobs import lab
from test_phone_weather import _breeze, network


@pytest.fixture
def bench(monkeypatch, network):
    """只使用本测试的虚拟时间、数值和队列，收集真正提交的限定问题。"""
    monkeypatch.setattr(bailian_client, "open_socket", forbidden)
    monkeypatch.setattr(bailian_client, "selected_voice", forbidden)
    jobs, reads = [], []
    values = SimpleNamespace(idle=5, free=4, available=11, charge=63, disk=41)

    def submit(text, *, source, inputs):
        """阻止错误的天气补问进入网页搜索、大脑或文件任务。"""
        assert not inputs and source["job"] == "web" and weather.weather_request(text) == ("web", source["query"])
        jobs.append((text, source))
        return str(len(jobs))

    def info(options):
        """合成已批准的只读聚合字段，额外文本绝不能进入口播。"""
        reads.append(options["info_type"])
        return (f"电池电量：{values.charge}%（放电中）\n"
                f"内存：共 48.0 GiB，估算可用约 {values.available:.1f} GiB，其中空闲约 {values.free:.1f} GiB\n"
                "某个私人字段")

    def load(field):
        """百分比只来自本次读数。"""
        return f"CPU usage: 20.0% user, 5.0% sys, {values.idle:.1f}% idle" if values.idle is not None else ""

    def disk():
        """以 GiB 生成合法卷容量，不枚举本机路径。"""
        return phone_status.Reading(f"数据盘可用约{values.disk}G。",
                                    f"磁盘字节数 {200 << 30} {(200 - values.disk) << 30} {values.disk << 30}", "completed")

    monkeypatch.setattr(phone_status, "get_system_info", info)
    monkeypatch.setattr(phone_status, "_load_snapshot", load)
    monkeypatch.setattr(phone_status, "_disk", disk)
    monkeypatch.setattr(phone_status, "_boot", forbidden)
    host = SimpleNamespace(brain_model=MODEL, start_tasks=lambda: SimpleNamespace(submit=submit),
                           phone_event=Mock(), take_phone_inputs=forbidden)
    desk = PhoneDesk(host)
    work = desk.open()

    def issue(text, expected="system"):
        """经正式计划器签发，每个计划只消费一次。"""
        plan = work.plan(text)
        assert plan and plan.kind == expected, (text, getattr(plan, "kind", None))
        line = asyncio.run(work.run(plan, PhoneGuard()))
        assert line.status != "failed" and line.local == line.cloud and valid_cloud_line(line.cloud), line
        assert "私人" not in line.cloud
        return line

    try:
        yield SimpleNamespace(host=host, work=work, desk=desk, issue=issue, jobs=jobs, reads=reads, values=values)
    finally:
        work.close()
        desk.close()


def test_weather_across_the_actual_scheduler_and_voice_queue(lab, network):
    """连问时间、天气要素和新城市。真实调度器只用内存里的逐时数据，来源日期与播报对应。"""
    calls = network(lambda req: httpx.Response(200, json=_breeze(req)))
    for count, (question, words) in enumerate((
        ("上海今天下午天气如何", ("上海", "12月29日下午")),
        ("那明天呢？", ("上海", "12月30日")),
        ("晚上会下雨吗？", ("上海", "12月30日晚上", "82%")),
        ("风大不大？", ("上海", "12月30日晚上", "风速")),
        ("还用带伞吗", ("上海", "12月30日晚上", "建议带伞")),
        ("那青岛呢", ("青岛", "12月30日晚上", "建议带伞")),
        ("换到苏州", ("苏州", "12月30日晚上", "建议带伞")),
    ), 1):
        assert lab.issue(question).status == "queued"
        saved = lab.wait(count=count)
        spoken = lab.work.next_report()
        assert spoken and spoken.local == spoken.cloud and all(word in spoken.local for word in words)
        assert saved["phone_summary"]["kind"] == "forecast"
        sources = saved["checkpoint"]["sources"]
        assert all(row["provenance"]["kind"] == "forecast" and row["provenance"]["urls"]
                   for row in sources.values())
    assert not lab.invocations and not lab.queries and not lab.taken
    assert calls and all("上海" not in str(req.url) for req in calls)


@pytest.mark.parametrize("interlude", [
    "算了", "不查了", "不要查北京", "我想聊点别的", "这是哪个型号", "给我讲个笑话", "她说那后天呢",
    "朋友说那天津呢", "字幕上写着那后天呢", "我的住址", "别上网", "那明天呢，然后发个消息", "这件外套怎么样",
])
def test_change_of_subject_cannot_leak_a_location(bench, interlude):
    """撤回、转述、换话题和复合操作，都不能拿上一句的地点去请求额外预报。"""
    bench.issue("北京明天下雨吗", "web")
    assert not bench.work.follows(interlude)
    candidate = bench.work.plan(interlude)
    assert not candidate or not candidate.lookup
    assert bench.work.plan("那后天呢") is None and len(bench.jobs) == 1


@pytest.mark.parametrize("scenario", ["expired", "cleared", "removed", "cancelled", "paused", "failed",
                                     "newview", "model", "disconnected", "reconnected", "closed"])
def test_followup_binding_lifetime(bench, scenario):
    """授权撤销、视图切换、任务终止和断线都清除地点权限。"""
    bench.issue("查一下明天重庆天气", "web")
    work = bench.work
    assert work.follows("那后天呢") and work.follows("那后天呢")
    if scenario == "expired":
        work.recent = replace(work.recent, until=time.monotonic() - .1)
    elif scenario == "cleared":
        work.retract()
    elif scenario == "model":
        bench.host.brain_model = BAILIAN_35B
    elif scenario in {"removed", "cancelled", "paused", "failed"}:
        event = "deleted" if scenario == "removed" else scenario
        bench.desk.event(event, {"phone_session": bench.desk.session, "task_id": "1"})
    elif scenario == "newview":
        work.observe(PhoneGuard(), "画面里有一台空调。")
    elif scenario == "closed":
        bench.desk.close()
    else:
        work.close()
        if scenario == "reconnected":
            work = bench.desk.open()
    assert not work.follows("那后天呢") and work.plan("那后天呢") is None
    assert len(bench.jobs) == 1 and not bench.reads


def test_previous_weather_authority_is_checked_again_at_submission(bench):
    """刚签发但未提交时，工作台删除原任务也必须阻断依赖。"""
    bench.issue("深圳明天热吗", "web")
    plan = bench.work.plan("那后天呢")
    assert plan.kind == "web"
    bench.desk.event("deleted", {"phone_session": bench.desk.session, "task_id": "1"})
    assert asyncio.run(bench.work.run(plan, PhoneGuard())).status == "failed"
    assert len(bench.jobs) == 1


def test_nearby_does_not_assume_previous_city_and_pending_is_consumed_once(bench):
    """‘我这里’不指上次城市，第一次补问只使用紧随其后的城市名。"""
    bench.issue("杭州周末天气如何", "web")
    assert "城市" in bench.issue("我这里明天会下雨吗", "clarify").local
    assert not bench.work.plan("我还没想好")
    assert not bench.work.plan("北京")
    bench.issue("明天下午会下雨吗", "clarify")
    bench.issue("苏州", "web")
    assert bench.jobs[-1][0] == "苏州明天下午会下雨吗" and len(bench.jobs) == 2


def test_same_measure_history_recheck_and_topic_change(bench):
    """前一个读数只读本机内存里的公开数值。重测区分空闲、估算可用和含缓存占用。"""
    assert "11.0G" in bench.issue("电脑还剩多少内存").local
    bench.values.available = 9
    assert "上次" in bench.issue("刚才是多少来着").local and len(bench.reads) == 1
    assert "少了约2.0G" in bench.issue("现在呢").local
    assert "44.0G" in bench.issue("那占用了多少").local
    bench.values.free = 5
    assert "少了约1.0G" in bench.issue("跟刚才比多了还是少了？").local
    assert "95" in bench.issue("CPU 呢").local
    bench.values.idle = 65
    assert "低了60个百分点" in bench.issue("再测一次").local
    assert "41G" in bench.issue("那磁盘呢").local
    bench.values.disk = 42
    assert "多了约1.0G" in bench.issue("和刚才比变化了多少").local
    assert "63" in bench.issue("电池呢").local
    bench.values.charge = 60
    assert "低了3个百分点" in bench.issue("比刚才少了多少").local
    assert "放电中" in bench.issue("还在充电吗").local
    assert not bench.jobs


@pytest.mark.parametrize("text", ["这台电脑为什么这么慢", "电脑现在是不是很卡", "我这台 Mac 为啥突然卡顿了"])
def test_performance_explains_only_current_signals(bench, text):
    """一次测量不能归因到具体应用；答复仅用同次聚合读数，不混入电量、进程或工具输出。"""
    line = bench.issue(text)
    assert "CPU占用约百分之95" in line.local and "11.0G" in line.local
    assert "可能" in line.local and "电量" not in line.local
    bench.values.idle = 72
    assert "不能定位" in bench.issue("现在呢").local
    bench.values.available, bench.values.free = .75, .5
    assert "内存压力" in bench.issue("为什么这么卡").local
    assert not bench.jobs


@pytest.mark.parametrize("initial,question,expected", [
    ("北京明天下午天气如何", "那天津呢", ("web", "天津明天下午天气如何")),
    ("上海天气如何", "那后天呢", ("web", "上海后天天气如何")),
    ("电脑内存还剩多少", "CPU呢", ("cpu",)),
    ("电脑电量还剩多少", "现在呢", ("battery",)),
    ("电脑CPU占用多少", "再测一下", ("cpu",)),
])
@pytest.mark.parametrize("cloud", [False, True])
def test_short_interruption_goes_through_each_transcript_entry(bench, initial, question, expected, cloud):
    """原答还没播完时插话。确认是同连接的短追问才停在原播放位置并派发第二项工具。"""
    if not cloud:
        heard = []
        pipe = TaskPipeline(SimpleNamespace(on_user_transcript=heard.append, on_task_event=lambda *_: None))
        pipe.perception_only = pipe.phone_question_enabled = True
        pipe.begin_session()
        pipe.phone_work = bench.work
        pipe._response_started(candidate_frame=None)
        pipe._activate_phone(initial)
        _, first, work, plan, _ = pipe.take_phone_work()
        assert asyncio.run(work.run(plan, first)).status in {"queued", "completed"}
        first.generating = False
        first.submitted, first.consumed = 48000, 12000
        token = pipe._phone_started()
        assert token < 0 and first.paused
        utterance = Utterance("follow", pipe.generation, time.monotonic(), np.zeros(16000, np.float32), True, token)
        with pipe.lock:
            pipe._decide_phone(utterance, question, None)
        assert heard == [question]
        _, guard, work, plan, evidence = pipe.take_phone_work()
        assert plan.scope == expected and not evidence
        assert asyncio.run(work.run(plan, guard)).status in {"queued", "completed"}
        # 只撤走正在念的本机短回执，不能暂停或重复提交已经派发的后台任务。
        assert first.receipt_only and first.is_set() and first.consumed == 12000
    else:
        async def scenario():
            """模拟云端的已确认转写、自动主声和内存播报，不连接任何网络或真实输出。"""
            desk = PhoneDesk(bench.host, cloud_voice=True)
            client = phone(phone_work_factory=desk.open)
            client.prompt_audio = AsyncMock(return_value=np.full(12000, -.5, np.float32))
            session = replay(client)
            client._devices, client._phone_session = session.devices, session
            try:
                first = await ask(session, "q1", initial)
                answer(session, "q1", "自动主声，不是读数。")
                await asyncio.wait_for(first.check, 1)
                second = await ask(session, "q2", question)
                answer(session, "q2", "随手猜的答案。")
                assert second.plan and second.plan.scope == expected
                await asyncio.wait_for(second.check, 1)
                prompts = [call.args[0] for call in client.prompt_audio.await_args_list]
                assert len(prompts) == 2 and all(valid_cloud_line(line) for line in prompts), prompts
                assert all("私人" not in line and "随手猜" not in line for line in prompts)
            finally:
                session._cancel_turns()
                desk.close()

        asyncio.run(scenario())
    assert len(bench.jobs) == (2 if expected[0] == "web" else 0)


@pytest.mark.parametrize("question,expected", [
    ("北京明天下午三点到五点适合跑步吗", ("12月30日15点到17点", "跑步可考虑15点到17点")),
    ("南京明天晚上六点要带伞吗", ("12月30日18点", "82%", "建议带伞")),
    ("天津周三六点有没有雨", ("12月30日6点", "无明显降水")),
    ("天津周三晚上六点半下雨吗", ("12月30日18点到19点", "82%")),
    ("明晚天津六点半要带伞吗", ("12月30日18点到19点", "建议带伞")),
    ("苏州明天上午08:30出门要带伞吗", ("12月30日8点到9点", "通常不用带雨伞")),
    ("明天八点一刻北京会下雨吗", ("12月30日8点到9点", "预计无明显降水")),
    ("上海明天下午和晚上哪个时段适合洗车", ("12月30日12点到24点", "等降水过后再洗车")),
    ("明天成都上午9点到11点能出去散步吗", ("12月30日9点到11点", "散步可考虑9点到11点")),
    ("明早去杭州要带伞吗", ("杭州12月30日早上", "通常不用带雨伞")),
    ("杭州明早去机场要带伞吗", ("杭州12月30日早上", "通常不用带雨伞")),
    ("明天北京从晚上十点到凌晨两点会下雨吗", ("12月30日22点到次日2点", "无明显降水")),
    ("北京明天比今天热吗", ("12月30日", "相比12月29日", "最高温降2度", "最低温降2度")),
    ("北京今天和明天哪天冷一点", ("12月29日", "12月30日", "30日气温更低")),
    ("上海今天到后天的天气", ("12月29日", "12月30日", "12月31日")),
    ("上海12月30日到1月1日的天气", ("12月30日", "12月31日", "1月1日")),
])
def test_outdoor_hours_and_temperature_comparison(network, question, expected):
    """用呼叫方实际语言核对目标整点和时段，不让明确预报变成通用网页查询。"""
    calls = network(lambda req: httpx.Response(200, json=_breeze(req)))
    plan = plan_turn(question)
    assert plan and plan.kind == "web" and plan.scope == weather.weather_request(question)
    result = weather.forecast(plan.text)
    assert len(calls) == 1 and result.status == "completed"
    assert all(token in result.answer for token in expected), result.answer
    assert result.answer == receipt(result.status, result.answer, public=True).cloud
    assert all(not re.search(r"\d{4}-\d{2}-\d{3}", stamp) for stamp in result.dates)


def test_night_range_uses_rain_after_midnight_only(network):
    """凌晨三时的累计量对应二时至三时。只查今晚不看明早，跨夜再说明具体日期关系。"""
    def midnight(req):
        """给逐时序列的第二天凌晨增加一次降水，不能影响前一天的整日累计。"""
        response = _breeze(req)
        hours = response["hourly"]
        stamp = int(datetime(2026, 12, 30, 3, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp())
        pos = hours["time"].index(stamp)
        hours["precipitation"][pos] = .5
        hours["precipitation_probability"][pos] = 68
        hours["weather_code"][pos] = 61
        return httpx.Response(200, json=response)

    network(midnight)
    plain = weather.forecast("北京今晚要带伞吗")
    assert "通常不用" in plain.answer
    for query in ("北京今晚到明早要带伞吗", "北京今天晚上十点到明天早上六点会下雨吗"):
        result = weather.forecast(query)
        assert result.status == "completed" and "次日2点" in result.answer and "68%" in result.answer
        assert "0.5毫米" in result.answer and "次日" in result.dates[0]


@pytest.mark.parametrize("q", ["北京今天早上八点下雨吗", "北京今天凌晨一点带伞吗", "北京今天7点到9点气温多少"])
def test_completed_hour_is_not_recommended(network, q):
    """明确时刻已经落在过去时，先询问日期，不发新请求。"""
    calls = network()
    reply = weather.forecast(q)
    assert reply.status == "needs_input" and "已经过了" in reply.answer and not calls


@pytest.mark.parametrize("change", ["正常", "预报超时", "原地名删除"])
def test_city_switch_then_comparison_respects_both_task_owners(bench, network, change):
    """先问甲再换乙才能比较两边，原始城市已撤销或任何一份数据缺失时不能单边宣布比较结果。"""
    def city(req):
        """按纬度区分两个真实公开地点的合成天气，原始用户问句永不进入网络。"""
        northern = float(req.url.params.get("latitude") or req.url.params["lat"]) > 38
        if change == "预报超时" and northern:
            return httpx.Response(503)
        response = _breeze(req)
        if northern:
            hours = response["hourly"]
            hours["temperature_2m"] = [value - 15 for value in hours["temperature_2m"]]
            hours["precipitation_probability"] = [0] * len(hours["time"])
        return httpx.Response(200, json=response)

    network(city)
    bench.issue("北京明晚天气", "web")
    bench.issue("那上海呢", "web")
    if change == "原地名删除":
        bench.desk.event("deleted", {"phone_session": bench.desk.session, "task_id": "1"})
        assert bench.work.plan("两边哪儿冷一点？") is None
        return
    for q, token in (("两边哪儿冷一点？", "北京气温更低"), ("哪个更容易下雨", "上海降水概率更高")):
        bench.issue(q, "web")
        reply = weather.forecast(bench.jobs[-1][0])
        assert "上海12月30日晚上" in reply.answer
        if change == "预报超时":
            assert "北京的预报暂时没取到" in reply.answer and token not in reply.answer
        else:
            assert "北京12月30日晚上" in reply.answer and token in reply.answer


def test_context_expires_at_local_midnight(bench, monkeypatch):
    """当地午夜而非主机日期决定相对日期的有效期，不能把跨夜的明天滚动到另一天。"""
    monkeypatch.setattr(weather, "_now", lambda: datetime(2026, 12, 29, 15, 59, 55, tzinfo=timezone.utc))
    bench.issue("东京明天天气", "web")
    assert bench.work.recent.until - time.monotonic() > 35
    bench.issue("苏州明天天气", "web")
    assert 0 < bench.work.recent.until - time.monotonic() <= 5


@pytest.mark.parametrize("state,clock,question,phrase,status", [
    ("discharging", "3:21 remaining", "那还能用多久", "还能用约3小时21分钟", "completed"),
    ("discharging", "0:09 remaining", "还能坚持多久", "还能用约9分钟", "completed"),
    ("charging", "1:00 remaining", "还要多久充满", "还需约1小时充满", "completed"),
    ("discharging", "1:15 remaining", "多久能充满", "暂时没有给出充满时间", "partial"),
    ("charging", "1:15 remaining", "还能用多久", "暂时没有给出电池续航时间", "partial"),
    ("not charging", "(no estimate)", "多久能充满", "未充电", "partial"),
    ("AC attached", "(no estimate)", "那还能用多久", "已接入电源", "partial"),
    ("discharging", "88:78 remaining", "还能用多久", "暂时没有", "partial"),
    ("charging", "0:00 remaining", "多久充满", "暂时没有", "partial"),
    ("discharging", "0:09 remaining，私有备注", "还能用多久", "暂时没有", "partial"),
])
def test_battery_runtime_is_typed_and_only_spoken_on_request(bench, monkeypatch, state, clock, question, phrase, status):
    """完整电源命令、状态、方向和分钟数都需通过检查，不能朗读硬件名称、编号或相反方向的估算。"""
    def read(args, **options):
        """只提供合成的电源状态，不执行任何系统命令。"""
        assert args == ["pmset", "-g", "batt"] and options["timeout"] <= 5
        return SimpleNamespace(stdout=f" -ExternalBattery-0 (id=9876) 11%; discharging; 0:02 remaining\n"
                                      f" -InternalBattery-0 (id=1234) 64%; {state}; {clock} present: true\n")

    monkeypatch.setattr(system_info.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(system_info.subprocess, "run", read)
    monkeypatch.setattr(phone_status, "get_system_info", system_info.get_system_info)
    first = bench.issue("电脑电量还剩多少")
    assert "64" in first.local and "分钟" not in first.local
    reply = bench.issue(question)
    assert reply.status == status and phrase in reply.local
    assert not any(piece in reply.local for piece in ("1234", "9876", "私有", "External", "Internal"))


@pytest.mark.parametrize("question", [
    "查下北京今天25点会下雨吗", "查上海八点到六点天气如何", "查一下北京今晚到周四的天气",
    "查一下北京明天晚上九点到明天早上八点的天气", "宁波明天下午四点到四点会下雨吗",
    "查上海上午和晚上的天气",
])
def test_invalid_period_does_not_turn_into_a_general_search(bench, question):
    """不成立、相互矛盾或倒序的时段应补问，不能提交给通用搜索。"""
    assert "从几点到几点" in bench.issue(question, "clarify").local
    assert not bench.jobs


@pytest.mark.parametrize("question", [
    "不要查天气", "我想看下订单", "如果我说那明天呢", "我朋友问那明天呢", "屏幕上写着那天津呢",
    "她说电量呢", "别查电脑了", "上次的密码呢", "那你帮我关机", "这张照片上的温度是多少",
    "那我手机的电量呢", "这个订单还剩多少", "帮我比较下我和同事的电脑", "那CPU呢顺便替我关机",
])
@pytest.mark.parametrize("initial", ["电脑CPU占用多少", "南京今天气温多少"])
def test_negative_compound_and_unsupported_targets_never_inherit(bench, initial, question):
    """无动作、无网络、无补读。既往授权不能给予新设备、别人、转述或敏感内容。"""
    bench.issue(initial, "system" if "电脑" in initial else "web")
    assert not bench.work.follows(question)
    plan = bench.work.plan(question)
    assert not plan or plan.kind == "clarify", (question, plan and plan.scope)
    assert not bench.work.follows("现在呢")


def test_mixed_status_recheck_does_not_expand_to_all(bench):
    """复查多项读数时不擅自加入时钟或电池，只接受继续点明的指标。"""
    bench.issue("看看CPU和内存")
    assert not bench.work.follows("现在呢")
    assert "CPU" in bench.issue("那CPU呢").local
    assert "all" not in bench.reads and "battery" not in bench.reads


@pytest.mark.parametrize("when", ["pending", "accepted", "status"])
def test_revocation_between_planning_and_dispatch_blocks_dependent_turn(bench, when):
    """已经获得的短追问在撤销、接收新话题或用户叫停后不能继续使用旧授权。"""
    if when == "pending":
        bench.issue("明天下午下雨吗", "clarify")
        plan = bench.work.plan("深圳")
    elif when == "accepted":
        bench.issue("苏州周末下雨吗", "web")
        plan = bench.work.plan("那上海呢")
    else:
        bench.issue("看看可用内存")
        plan = bench.work.plan("刚才是多少")
    assert plan
    counts = len(bench.jobs), len(bench.reads)
    bench.work.retract()
    assert asyncio.run(bench.work.run(plan, PhoneGuard())).status == "failed"
    assert counts == (len(bench.jobs), len(bench.reads))


def test_late_weather_acceptance_never_restores_an_outdated_city(bench):
    """天气任务晚到仍正常被后台受理，不让这次晚回覆盖较新的本机读数话题。"""
    async def scenario():
        """固定工作线程与下一次转写的交错顺序。"""
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), threading.Event()
        manager = bench.host.start_tasks()

        def delayed(*args, **kwargs):
            """模拟后台先接单、随后才返回标识。"""
            identifier = manager.submit(*args, **kwargs)
            loop.call_soon_threadsafe(started.set)
            assert release.wait(2)
            return identifier

        bench.host.start_tasks = lambda: SimpleNamespace(submit=delayed)
        work = bench.work
        first = asyncio.create_task(work.run(work.plan("天津明天有雨吗"), PhoneGuard()))
        try:
            await asyncio.wait_for(started.wait(), 1)
            second = await work.run(work.plan("看看本机内存"), PhoneGuard())
            assert "估算可用" in second.local
        finally:
            release.set()
        assert (await first).status == "queued" and len(bench.jobs) == 1
        assert not work.follows("那后天呢") and work.follows("CPU呢")

    asyncio.run(scenario())


@pytest.mark.parametrize("cloud", [True, False])
def test_number_answer_breaks_the_previous_weather_context(bench, cloud):
    """数字短答绕过常规计划器时也要结束上一个天气指代。"""
    if cloud:
        async def scenario():
            """在内存连接中按输入编号确认天气与后续口算，禁止额外网络。"""
            client = phone(phone_work_factory=bench.desk.open)
            client.prompt_audio = AsyncMock(return_value=np.full(12000, -.5, np.float32))
            session = replay(client)
            client._devices, client._phone_session = session.devices, session
            try:
                one = await ask(session, "first", "查深圳明天的天气")
                answer(session, "first", "未经核对的回答。")
                await one.check
                assert session.work.follows("那后天呢")
                await ask(session, "math", "三加五等于多少")
                assert not session.work.follows("那后天呢")
            finally:
                session._cancel_turns()

        asyncio.run(scenario())
    else:
        bench.issue("查深圳明天的天气", "web")
        pipe = TaskPipeline(SimpleNamespace(on_user_transcript=lambda _: None, on_task_event=lambda *_: None))
        pipe.perception_only = pipe.phone_question_enabled = True
        pipe.begin_session()
        pipe.phone_work = bench.work
        assert bench.work.follows("那后天呢")
        pipe._response_started(candidate_frame=None)
        pipe._activate_phone("三加五等于多少")
        assert not bench.work.follows("那后天呢")
