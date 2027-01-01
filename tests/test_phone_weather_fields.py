"""用固定的小时预报检查多要素问句、原文授权和完整性。测试不连接真实气象服务。"""

from dataclasses import replace
import re

import httpx
import pytest

from src.omni.phone_plan import plan_turn
from src.omni.phone_semantic import Proposal, bind
from src.tools import phone_weather as weather, weather_data as data
from test_phone_weather import network
from test_phone_weather_context import _series


@pytest.mark.parametrize("text,query,heard", [
    ("我打算明天去青岛，白天哪几个小时下雨？", "青岛明天白天哪些小时有雨", "逐时预报未见雨"),
    ("西安今天晚上会不会一直有雨", "西安今天晚上每个小时都有雨吗", "并非每个小时"),
    ("明天成都早上六点跟中午十二点差几度", "成都明天6点和12点哪个时段气温更高", "12点高18.4度"),
    ("厦门明天晚上七点降水量几毫米", "厦门明天19点降水量多少毫米", "累计降水0毫米"),
    ("苏州明天凌晨四点的降雨量有多少毫米", "苏州明天4点降雨量多少毫米", "累计降水2毫米"),
    ("苏州明天午后四点体感能有十二度吗", "苏州明天16点体感温度至少12度吗", "体感温度12度，能达到12度"),
    ("苏州明天午后四点体感超过十二度吗", "苏州明天16点体感温度超过12度吗", "不会超过12度"),
    ("长春现在体感温度低于零度吗", "长春现在体感温度低于0度吗", "体感温度零下8度"),
    ("深圳明天几点气温最高", "深圳明天几点气温最高", "最高为24度，对应整点是13点"),
    ("合肥后天几点气温最低", "合肥后天几点气温最低", "最低为零下12度，对应整点是2点"),
    ("长春明天上午风向和风速各如何", "长春明天上午风向和风速各如何", "主要刮东风，逐时风速最高"),
    ("沈阳明天七点到九点会不会一直是阴天", "沈阳明天7点到9点每个小时都是阴天吗", "逐时预报未见阴天"),
    ("哈尔滨后天早晨最低会到零下不", "哈尔滨后天早晨最低温低于0度吗", "最低温零下0.4度"),
    ("帮我瞧一眼南京明天中午能到零上吗", "南京明天中午最高温超过0度吗", "会超过0度"),
    ("大连现在几度，体感又是几度呢", "大连现在气温和体感温度各多少度", "体感温度零下8度"),
    ("我问贵阳明早八点和下午四点哪个时候气温高一些", "贵阳明天8点和16点哪个时段气温更高", "16点高18.4度"),
    ("常州明天有雨不，我得赶车", "常州明天有没有雨", "雷雨"),
    ("想问问长沙明天上午风速多少米每秒", "长沙明天上午风速多少米每秒", "每秒4.7米"),
    ("南京现在是几度，我想跟车里的温度比一比", "南京现在气温多少度", "零下5度"),
    ("现在成都那边吹的什么风呀，东风还是西风？", "成都现在风向如何", "西北风"),
    ("我这趟去南京是后天，晚上九点那边冷到几度啊", "南京后天21点气温多少度", "21点"),
])
def test_signed_field_request(network, text, query, heard):
    """规范串、用户原话和去标点转写须授权相同范围，回执不能外带行程或其它背景。"""
    calls = network(lambda req: httpx.Response(200, json=_series(req)))
    for source in {text, re.sub("[，。？！]", "", text)}:
        with bind(Proposal(source, "weather", 1., -1.)):
            plan = plan_turn(source)
        assert plan and plan.lookup and plan.background and plan.text == query
        assert plan.scope == weather.weather_request(source) == weather.weather_request(query) == ("web", query)
    result = weather.forecast(query)
    assert len(calls) == 1 and calls[0].headers["host"] == "api.open-meteo.com"
    assert set(calls[0].url.params) == {"latitude", "longitude", "timeformat", "forecast_days",
                                        "past_days", "hourly", "current"}
    assert result.status == "completed" and result.sources and result.dates and heard in result.answer


@pytest.mark.parametrize("text", [
    "天气预报说明天成都七点体感能到二十度吗", "我是说苏州后天几点气温最高", "我自己想查厦门今晚上降水量几毫米",
    "天气预报告诉我明天泉州哪几个小时有雨", "天气预报告诉我北京现在体感温度多少",
    "朋友问我合肥明天有几个小时下雨", "上海明天几点气温最高？不要联网。", "我查南京明天几点气温最高",
    "青岛明天下午风速多少米每秒，把结果发给我朋友", "明天贵阳几个小时有雨，算了",
    "我在上海，帮我看看宁波后天零上吗", "北京明天和上海后天降水量有多少毫米",
    "重庆今天最高温多少度以及早晨最低温几度", "重庆今天最高温和重庆今天早晨最低温多少",
    "明早天津七点和后天十点差几度", "天津明早七点和七点差几度", "成都今天会比今天至少高三度吗",
    "下周三深圳明天上午体感能有二十度吗", "明天成都风速几度", "上海现在风速多少摄氏度",
    "现在厦门湿度多少毫米", "今天厦门降水量是多少米每秒", "明天福州体感达到四十度吗",
    "明天杭州九点体感大概到二十度左右吗", "西安明天每个小时的天气和风速都如何",
    "武汉明天几点湿度最低，我还要风速", "明天北京几点温度最高，后天呢", "天津后天刮几级风别查了",
    "长沙后天阴天吗，顺便看下电池", "明天南京七点体感有二十度吗，念一下这句话",
    "上海今天上午8点和下午4点温差多少毫米", "帮我查一下后天几点气温最高",
])
def test_no_invented_scope_or_lost_condition(text):
    """高分建议也不能补地点、删条件、混用时段单位，或跳过转述、撤回及多动作、未绑定比较。"""
    assert not weather.current_weather(text, Proposal(text, "weather", 1., -1.))
    assert not weather.weather_request(text)


@pytest.mark.parametrize("topic,heard", [
    ("几点气温最高", "最高为28.2度，对应整点是8点至9点、16点"),
    ("哪些小时有雨", "有雨对应的整点是10点、14点至16点"),
    ("每个小时都是阴天吗", "各整点预报都是阴天"),
])
def test_whole_period_and_ties(network, topic, heard):
    """用整点相等极值、分段降水和全阴检验逐时答案，不把高降水概率当作降雨。"""
    def forecast(req):
        """温度和云况取时段起点，降水标签取结束时刻。"""
        body = _series(req)
        rows = body["hourly"]
        for i, stamp in enumerate(rows["time"]):
            h = (stamp // 3600 + 8) % 24
            rows["temperature_2m"][i] = 28.2 if h in {8, 9, 16} else 28
            rows["weather_code"][i] = 3 if "阴天" in topic else 61 if h in {11, 15, 16, 17} else 0
            rows["precipitation_probability"][i] = 100
        return httpx.Response(200, json=body)

    network(forecast)
    result = weather.forecast("深圳明天白天" + topic)
    assert result.status == "completed" and heard in result.answer


@pytest.mark.parametrize("condition", ["time", "city", "extra", "water", "stop"])
def test_aggregate_requires_consistent_data(network, monkeypatch, condition):
    """错位的时刻、错地点、缺列或执行中撤回，全都不能从其它字段猜数字。"""
    calls = network(lambda req: httpx.Response(200, json=_series(req)))
    original = data.collect

    async def defect(*args):
        """先走原回执校验，再向聚合层注入单项故障。"""
        reports = await original(*args)
        if condition == "stop":
            return reports
        report, = reports
        stamp, row = report.samples[0]
        if condition == "time":
            stamp = stamp.replace(hour=stamp.hour + 1)
        if condition == "city":
            report = replace(report, city=weather._CITIES["广州"])
        if condition in {"water", "extra"}:
            row = row._replace(**{condition: None})
        return (replace(report, samples=((stamp, row),)),)

    monkeypatch.setattr(data, "collect", defect)
    topic = "降水量几毫米" if condition == "water" else "体感能有十五度吗"
    result = weather.forecast("上海明早七点" + topic, should_stop=lambda: condition == "stop" and bool(calls))
    if condition in {"water", "extra"}:
        assert "缺少" in result.answer and "15度" not in result.answer and "0毫米" not in result.answer
        if condition == "extra":
            assert "预报气温零下0.4度" in result.answer and "风速约" in result.answer
    else:
        assert result.status != "completed"
