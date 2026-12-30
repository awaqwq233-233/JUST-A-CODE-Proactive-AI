"""口语气温与剩余空间的离线回归。走正式手机计划、签发和回执，数据全部来自内存。"""

import asyncio
from unittest.mock import AsyncMock

import numpy as np
import pytest

from src.omni.phone_plan import plan_turn
from src.omni.phone_work import PhoneDesk
from src.tools import phone_weather as weather
from src.tools.phone_readings import read_fields
from test_bailian_prompt import answer as cloud_answer, ask, phone, replay
from test_phone_followups import bench
from test_phone_interrupt import decide, local_phone
from test_phone_weather import network


@pytest.mark.parametrize("question,place,date,expected", [
    ("厦门后天气温会有多高", "厦门", "12月31日", "最高12度"),
    ("西安明天气温有多高", "西安", "12月30日", "最高14度"),
    ("麻烦查一下后天杭州的温度会有多低啊", "杭州", "12月31日", "最低8度"),
    ("明天深圳最高气温能达到多高", "深圳", "12月30日", "最高14度"),
    ("北京明天的气温能降到多低", "北京", "12月30日", "最低10度"),
    ("青岛明天气温能升到多高", "青岛", "12月30日", "最高14度"),
    ("苏州后天气温最低会到几度", "苏州", "12月31日", "最低8度"),
    ("南京明天天气会有多热", "南京", "12月30日", "最高14度"),
    ("上海明天会有多冷", "上海", "12月30日", "最低10度"),
    ("明天合肥最高能有几度", "合肥", "12月30日", "最高14度"),
    ("厦门后天最低温会降到几度", "厦门", "12月31日", "最低8度"),
    ("西安未来七天气温会有多高", "西安", "12月29日到1月4日", "最高16度"),
    ("杭州未来七天上午气温会有多低", "杭州", "12月29日到1月4日上午", "最低8度"),
])
def test_spoken_temperature_bound(bench, question, place, date, expected):
    """按实际城市和日期取小时序列的对应极值，不能把“门后”交给视觉或把气温报成降雨。"""
    plan = plan_turn(question)
    assert plan and plan.kind == "web" and not plan.view and not plan.fields
    bench.issue(question, "web")
    query = bench.jobs[0][1]["query"]
    assert weather.weather_request(query) == ("web", query)
    answer = weather.forecast(query).answer
    assert place + date in answer and expected in answer
    assert "降水" not in answer and not bench.reads


def test_current_temperature_not_a_daily_extreme(bench):
    """当前预估使用独立的温度字段，不能用全天最高、最低或逐时报告冒充。"""
    bench.issue("厦门现在气温有多高", "web")
    answer = weather.forecast(bench.jobs[-1][1]["query"]).answer
    assert "当前预估" in answer and "零下5度" in answer and "最高" not in answer


def test_missing_city_is_clarified_without_guessing_location(bench):
    """只问气温时继续使用本地补问，用户补齐城市才发起唯一一次查询。"""
    reply = bench.issue("后天气温会有多高", "clarify")
    assert "城市" in reply.local and not bench.jobs
    bench.issue("西安", "web")
    assert len(bench.jobs) == 1 and bench.jobs[0][1]["query"] == "西安后天气温会有多高"


def test_short_temperature_question_keeps_city_but_changes_period_and_bound(bench):
    """接着问另一时段的低温，不能复用前一次的全天最高温。"""
    bench.issue("厦门后天气温会有多高", "web")
    bench.issue("那明天下午气温会有多低呢", "web")
    reply = weather.forecast(bench.jobs[-1][1]["query"]).answer
    assert "厦门12月30日下午" in reply and "最低14度" in reply and "最高" not in reply


def test_only_recent_weather_disambiguates_unqualified_temperature(bench):
    """“温度”也可能指设备，只有紧接天气问句时才使用刚说过的城市。"""
    assert not bench.work.plan("温度有多高")
    bench.issue("北京明天有雨吗", "web")
    bench.issue("温度有多高", "web")
    answer = weather.forecast(bench.jobs[-1][1]["query"]).answer
    assert "北京12月30日" in answer and "最高14度" in answer


@pytest.mark.parametrize("question", [
    "这台电脑还有多少空闲磁盘空间",
    "麻烦看看我这台 Mac 还有多少 G 的可用硬盘空间",
    "我的电脑现在还剩多少空余的磁盘空间",
    "本机还有多少剩余磁盘空间",
    "还剩几个 G 的空闲磁盘空间",
    "电脑还有多少磁盘空间可以用",
    "这台笔记本有多少硬盘空间是空闲的",
    "这台电脑还有多少可用的存储空间",
    "本机还剩多少储存空间",
    "我电脑上还有多少磁盘的可用空间",
    "这台电脑里面还剩多少个G的硬盘空闲空间",
    "笔记本还剩多大可用磁盘空间",
])
def test_free_space_question_only_reads_free_disk(bench, question):
    """允许修饰词前后移动和口述单位，响应只取本机数据盘，不调视觉、内存或网络。"""
    plan = plan_turn(question)
    assert plan and plan.kind == "system" and plan.scope == ("disk",)
    assert not (plan.view or plan.fields or plan.lookup)
    reply = bench.issue(question)
    assert reply.status == "completed" and "可用约41G" in reply.local
    assert not bench.reads and not bench.jobs


@pytest.mark.parametrize("question,scope", [
    ("厦门后天气温会有多高", ("web", "厦门后天气温会有多高")),
    ("西安明天气温有多高", ("web", "西安明天气温有多高")),
    ("这台电脑还有多少空闲磁盘空间", ("disk",)),
])
@pytest.mark.parametrize("cloud", [False, True])
def test_confirmed_transcript_chooses_tool_even_with_live_frame(bench, question, scope, cloud):
    """模拟设备当前有图，两个转写入口都应优先签发对应工具，不让图像抢答。"""
    if cloud:
        async def cloud_turn():
            """只喂内存中的云事件，短答合成也只返回固定样本。"""
            desk = PhoneDesk(bench.host, cloud_voice=True)
            client = phone(phone_work_factory=desk.open)
            client.prompt_audio = AsyncMock(return_value=np.full(1200, -.5, np.float32))
            session = replay(client)
            client._devices, client._phone_session = session.devices, session
            try:
                turn = await ask(session, "sample", question, frame=b"current")
                cloud_answer(session, "sample", "画面里有一台电脑。", size=1200)
                assert turn.plan and turn.plan.scope == scope and not turn.visual
                await asyncio.wait_for(turn.check, 2)
                assert "画面" not in client.prompt_audio.await_args.args[0]
            finally:
                session._cancel_turns()
                desk.close()

        asyncio.run(cloud_turn())
    else:
        _, pipe, _ = local_phone()
        pipe.phone_work = bench.work
        try:
            decide(pipe, pipe._phone_started(), question)
            _, guard, work, plan, evidence = pipe.take_phone_work()
            assert plan.scope == scope and not evidence
            assert asyncio.run(work.run(plan, guard)).status in {"queued", "completed"}
        finally:
            pipe.invalidate()
    assert len(bench.jobs) == (1 if scope[0] == "web" else 0)


@pytest.mark.parametrize("question", [
    "看这张天气图，厦门后天气温会有多高",
    "截图上西安明天气温有多高",
    "门后温度计显示气温有多高",
    "西安明天气温有多高是怎么预测的",
    "地核的温度有多高",
    "上海有多高",
    "西安最高会有多高",
    "西安明天气温最高会有多低",
    "厦门后天温度能降到多高",
    "这台电脑温度会有多高",
    "别联网查厦门后天气温有多高",
    "他说西安明天气温有多高",
    "图片上这台电脑还有多少空闲磁盘空间",
    "这台电脑参数表写着多少可用硬盘空间",
    "这台电脑上的屏幕显示有多少空闲磁盘空间",
    "这部手机还有多少可用磁盘空间",
    "这块移动硬盘还有多少空闲空间",
    "一般电脑要留多少可用磁盘空间",
    "空闲磁盘空间是什么意思",
    "怎么查看 Mac 还有多少空闲磁盘空间",
    "不要查这台电脑还有多少空闲磁盘空间",
    "我的云盘还有多少存储空间",
])
def test_context_does_not_authorize_a_lookup_or_a_local_read(bench, question):
    """看图、常识、转述、否定与其他设备不签出本机或天气任务，已有城市时也一样。"""
    assert not weather.weather_request(question) and not read_fields(question)
    assert plan_turn(question) is None
    bench.issue("北京明天天气怎么样", "web")
    assert bench.work.plan(question) is None
    assert len(bench.jobs) == 1 and not bench.reads
