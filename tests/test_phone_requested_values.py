"""验证语音只读问题的目的、实际计算和回执。全用受控时钟、电脑读数和小时预报。"""

from dataclasses import replace
from datetime import date

import httpx
import pytest

from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import valid_cloud_line
from src.tools import phone_weather as weather, weather_data, phone_quantity
from test_phone_forecast_language import _conditions
from test_phone_followups import bench
from test_phone_spoken_status import measured
from test_phone_weather import network


@pytest.mark.parametrize("lead", ["以后有空再", "回头有时间再", "等我忙完了再", "改天有空你再"])
@pytest.mark.parametrize("question", ["我这台电脑的电池还剩两成吗", "看看本机还剩多少内存", "查一下杭州周五天气"])
def test_postponed_question_does_not_authorize_a_tool(lead, question):
    """先推迟再说出问题，不能只从后半句获得读数或联网许可。"""
    assert not plan_turn(lead + question)


@pytest.mark.parametrize("text,field,values", [
    ("本机电池距离满电还差几个百分点", "battery", ("百分之63", "37个百分点")),
    ("我这台电脑时间用十二小时制说", "time", ("下午4点43分",)),
    ("这台电脑时间用二十四小时制说", "time", ("16点43分",)),
    ("我电脑数据盘可用容量换成兆是多少", "disk", ("41984", "M")),
    ("你能报个这台Mac当前的内存用量吗用兆说", "memory", ("24576", "M", "含缓存")),
    ("本机数据盘用掉的比没用的多吗", "disk", ("已用更多", "159G", "41G")),
    ("这台电脑处理器空闲达到四分之三吗", "cpu", ("73.2", "75")),
    ("这台电脑的CPU占用的和空闲的哪个更高", "cpu", ("空闲率更高", "73.2", "26.8")),
])
def test_requested_measurement_stays_in_scope(measured, text, field, values):
    """穿过正式签发、读取与两路口述投影。单位需要来自原句，附带字段不得混入。"""
    plan = plan_turn(text)
    assert plan and plan.kind == "system" and plan.scope == (field,)
    assert not plan.background and not plan.lookup
    result = measured.issue(text)
    assert result.status == "completed"
    assert all(v in result.local and v in result.cloud for v in values), result.local
    assert "911" not in result.cloud and valid_cloud_line(result.cloud)
    assert not measured.jobs and measured.reads == ([] if field == "disk" else [field])


@pytest.mark.parametrize("suffix", ["再给我查个天气", "等我同意再读", "然后帮我下单", "并发到群里", "用我的密码"])
@pytest.mark.parametrize("body", ["电量离充满差几个百分点", "cpu空闲四分之三", "时间用十二小时制"])
def test_qualifier_must_consume_the_whole_phrase(body, suffix):
    """不能把另一个动作或先决条件吞进可执行部分。"""
    assert phone_quantity.qualified(body) and not phone_quantity.qualified(body + suffix)
    assert not phone_quantity.detail_field(body + suffix)


@pytest.mark.parametrize("body", ["cpu占用零分之一", "cpu占用四分之五", "cpu占用三分之一",
                                 "内存空闲换成公斤", "开机满零周"])
def test_invalid_ratios_are_not_made_up(body):
    """无法准确表示的阈值不能偷偷近似成别的阈值。"""
    assert not phone_quantity.qualified(body)


@pytest.mark.parametrize("query,day,slot", [
    ("上海这周五六点会下雨吗", "这周五", "6点"),
    ("本周三四点北京有雨吗", "本周三", "4点"),
    ("南京周五五六点下雨吗", "周五", "5点到7点"),
    ("明天南京下午两三点天气如何", "明天", "14点到16点"),
    ("上海星期三四点天气怎么样", "星期三", "4点"),
])
def test_weekdays_are_not_hour_ranges(query, day, slot):
    """相邻两个数字仅在星期之外构成口头钟点范围。"""
    request = weather._parse(query)
    assert request and (request.when, request.slot) == (day, slot)
    plan = plan_turn(query)
    assert plan and plan.kind == "web" and weather.weather_request(plan.text) == plan.scope


@pytest.mark.parametrize("start,when,expected", [
    (date(2026, 12, 29), "1号", (date(2027, 1, 1),)),
    (date(2028, 2, 20), "29号", (date(2028, 2, 29),)),
    (date(2027, 2, 20), "29号", ()),
    (date(2027, 2, 20), "30号", ()),
    (date(2027, 1, 2), "16号", ()),
    (date(2027, 1, 3), "0号", ()),
])
def test_day_only_uses_actual_nearby_calendar(start, when, expected):
    """只给日号时用真实日历，不按固定月长或自动回绕解释。"""
    assert weather._days(when, start) == expected


@pytest.mark.parametrize("raw,canonical", [
    ("苏州元旦上午会下雨吗", "苏州1月1日上午有没有雨"),
    ("杭州后天9点风往哪边吹", "杭州后天9点风向如何"),
    ("天津明天早晨比今天早晨暖和点吗", "天津明天和今天早晨平均气温相差几度"),
    ("明天北京上午和下午平均气温相差几度", "北京明天上午和下午平均气温相差几度"),
    ("南京明天中午要戴围巾吗", "南京明天中午要戴围巾吗"),
])
def test_spoken_weather_bound_to_same_query(raw, canonical):
    """回复使用签发后的天气范围，不能把原话中的其他内容发给第三方。"""
    plan = plan_turn(raw)
    assert plan and plan.kind == "web" and plan.background
    assert plan.text == canonical and plan.scope == weather.weather_request(canonical) == ("web", canonical)


@pytest.mark.parametrize("fault", ["", "short", "swap", "provider", "date", "offset", "period"])
def test_average_requires_two_valid_windows(network, monkeypatch, fault):
    """同城双日比较拒绝缺测、错时与混源，不跨天拼接缺失的观测。"""
    collect = weather_data.collect
    network(lambda req: httpx.Response(200, json=_conditions(req)))

    async def replay(*args):
        """按正式 HTTP 路径构造两个预报日，每次只扰动一个条件。"""
        first, last = await collect(*args)
        if fault == "short":
            last = replace(last, samples=last.samples[1:])
        elif fault == "swap":
            return last, first
        elif fault == "provider":
            last = replace(last, provider="MET Norway")
        elif fault == "date":
            last = replace(last, day=first.day)
        elif fault == "offset":
            stamp, row = last.samples[0]
            last = replace(last, samples=((stamp.replace(minute=15), row), *last.samples[1:]))
        elif fault == "period":
            last = replace(last, period="下午")
        return first, last

    monkeypatch.setattr(weather_data, "collect", replay)
    result = weather.forecast("天津明天和后天早晨平均气温相差几度")
    assert result and (result.status == "completed") == (not fault)
    assert ("平均" in result.answer) == (not fault)
