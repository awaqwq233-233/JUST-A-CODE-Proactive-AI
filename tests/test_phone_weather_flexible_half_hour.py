"""半小时时差地区只使用确实存在的当地时刻，小时累计严格标出实际覆盖范围。"""

from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from src.tools import phone_weather as weather, phone_weather_values as values, weather_data as data
from test_phone_weather import NOW, network
from test_phone_weather_flexible import _rows


@pytest.mark.parametrize("query,required,forbidden", [
    ("孟买明天气温起伏大不大", ("0点半到23点半", "最低零下7度", "最高0度", "温差7度"), ("整点",)),
    ("新德里明天下午两点到四点气温如何变化", ("14点半零下4.5度", "15点半0度"), ("16点半", "零下7度")),
    ("孟买明天气温什么时候会超过零下五度", ("预报时刻是14点半", "零下4.5度"), ("整点", "14.5")),
    ("新德里明天下午几点气温最高", ("最高为0度", "对应时刻是15点半"), ("整点", "15.5")),
    ("孟买明天下午太阳大不大", ("12点半到17点半", "12点半前后", "531.2瓦每平方米"), ("12点前后",)),
    ("孟买明天下午两点有几成可能下雪", ("仅参考邻近的14点半到15点半", "降水概率85%"), ("降雪概率85%",)),
    ("孟买明天下午两点降雨量多少毫米", ("仅参考邻近的14点半到15点半", "累计雨量1.5毫米"), ("14点累计",)),
])
def test_fractional_timezone_preserves_observation_clock(network, query, required, forbidden):
    """按真实 UTC 秒解析，保留当地半点。不能把小时内看到的数据回填成整点值。"""
    calls = network(lambda req: httpx.Response(200, json=_rows(req, "Asia/Kolkata")))
    result = weather.forecast(query)
    assert len(calls) == 1 and result and result.status == "completed"
    assert "当地12月30日" in result.answer
    assert all(word in result.answer for word in required), result.answer
    assert all(word not in result.answer for word in forbidden), result.answer
    assert calls[0].url.params["timeformat"] == "unixtime"
    assert not (set(calls[0].url.params) & {"timezone", "daily"})


@pytest.mark.parametrize("span,interval,amount", [
    ("明天", "0点半到23点半", "2.2毫米"),
    ("明天夜里", "18点半到次日5点半", "11毫米"),
    ("明天下午两点到四点", "14点半到15点半", "1.5毫米"),
])
def test_half_hour_totals_never_cross_requested_edges(network, span, interval, amount):
    """故意让次日零点半一列有雨。当日累计不得收入跨日样本，跨夜提问应收入这段。"""
    def reply(req):
        """把一条非零降水明确放在当地前一天23点半至本日0点半。"""
        body = _rows(req, "Asia/Kolkata")
        rows = body["hourly"]
        for i, stamp in enumerate(rows["time"]):
            timestamp = datetime.fromtimestamp(stamp, ZoneInfo("Asia/Kolkata"))
            assert timestamp.minute == 30 and stamp % 3600 == 0
            if timestamp.hour == 0:
                rows["weather_code"][i] = 61
                rows["rain"][i] = rows["precipitation"][i] = 11
        return httpx.Response(200, json=body)

    calls = network(reply)
    result = weather.forecast("新德里" + span + "降雨量多少毫米")
    assert len(calls) == 1 and result and result.status == "completed"
    assert interval in result.answer and "首尾各半小时未计入" in result.answer
    assert "累计雨量" + amount in result.answer and "全天累计" not in result.answer


def test_do_not_accept_arbitrary_shifted_timestamps():
    """当地时间与来源时间戳双重核对。不能用伪造的半点、不同时区、重复行或错秒放宽原来的严格检查。"""
    zone = ZoneInfo("Asia/Kolkata")
    city = weather._cities("孟买")[0]
    day = NOW.astimezone(zone).date() + timedelta(days=1)
    query = weather._parse("孟买明天降雨量多少毫米").calculation
    row = data._Hour(20, "小雨", 2, 10, 5, 1)
    samples = tuple((datetime(day.year, day.month, day.day, h, 30, tzinfo=zone), row) for h in range(24))
    valid = data._Report(city, day, query.window, "小雨", 20, 20, 48, 10, "", "Open-Meteo", NOW, samples=samples)
    assert "累计雨量23毫米" in values._sampled(query, valid)
    for wrong in (replace(valid, city=weather._cities("天津")[0]),
                  replace(valid, samples=samples[:9] + samples[10:]),
                  replace(valid, samples=samples[:9] + samples[8:9] + samples[10:]),
                  replace(valid, samples=tuple((t.replace(minute=15), r) for t, r in samples)),
                  replace(valid, samples=tuple((t.replace(second=1), r) for t, r in samples)),
                  replace(valid, samples=tuple((t.replace(tzinfo=ZoneInfo("UTC")), r) for t, r in samples))):
        assert not values._sampled(query, wrong)
