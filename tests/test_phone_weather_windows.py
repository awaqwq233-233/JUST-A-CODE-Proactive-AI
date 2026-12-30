"""仅用内存 HTTP 验证自然口语、小时边界、最少参数、跨源缺测与撤回。"""

from dataclasses import replace
from datetime import datetime, timezone
import re

import httpx
import pytest

from src.omni.phone_plan import plan_turn
from src.tools import phone_weather as w, weather_data as data
from test_phone_forecast_language import _conditions
from test_phone_weather import NOW, _breeze, _met, network
from test_phone_weather_context import _series


@pytest.mark.parametrize("question,query", [
    ("我同事后天到曼谷，那边中午会有阵雨吗？", "曼谷后天中午有没有阵雨"),
    ("我明天去西安城墙散步，风大不大？", "西安市区明天风力几级"),
    ("下班想在天津走一圈，明儿下午体感多少度呀？", "天津明天下午体感温度多少度"),
    ("我把伞落车上了，巴黎明天夜里降雨概率高吗？", "巴黎明天18点到次日6点降水概率多少"),
    ("明晚南京落雨伐？", "南京明天晚上有没有雨"),
    ("后天在广州能不能把衣服拿到外面晒一下", "广州后天适不适合晾晒"),
    ("明天去昆明拍外景，下午天是阴的还是能出太阳？", "昆明明天下午阴天还是会放晴"),
    ("明天在迪拜中转出去玩半天，下午得有多热？", "迪拜明天下午热不热"),
    ("今晚北京户外冷不冷，我要不要带个外套？", "北京今天晚上要不要带外套"),
    ("明早去新加坡，穿短袖合适么？", "新加坡明天早上能穿短袖吗"),
    ("我想在武汉溜达会儿，明天日落前后有没有强阵雨？", "武汉明天日落前后有没有强阵雨"),
    ("明儿青岛的日出前后云层厚吗？", "青岛明天日出前后云量适合看日出吗"),
    ("原来约的周二，改到周四了，上海周四会不会冻手？", "上海周四体感会冻手吗"),
    ("深圳明天晒不晒，紫外线指数高不高？", "深圳明天紫外线指数多少"),
    ("明早在广州搭第一班高铁，那时候会不会下雨？", "广州明天早上有没有雨"),
    ("最近温哥华挺潮湿，明儿相对湿度多高？", "温哥华明天相对湿度多少"),
    ("蒙特利尔明晚什么时候气温会跌破零度？", "蒙特利尔明天晚上几点气温降到零下"),
    ("今晚上在长沙吃饭，出来九点用不用撑伞？", "长沙今天21点要不要带伞"),
    ("明天南京一大早起不起雾？", "南京明天早晨有没有雾"),
    ("周五下午苏州适合在公园野餐吗？", "苏州周五下午适不适合野餐"),
    ("纽约按当地时间明天上午风速多少？", "纽约明天上午风速多少"),
    ("明天早上的東京會有陣雨嗎？", "东京明天早上有没有阵雨"),
    ("New York按当地时间明天上午风速多少？", "纽约明天上午风速多少"),
    ("请问Montreal明晚几级阵风？", "蒙特利尔明天晚上阵风几级"),
])
@pytest.mark.parametrize("punctuation", [True, False])
def test_authorized_refresh(question, query, punctuation):
    """完整原话和规范串都可重放，旅行背景、称呼及现场画面不能进请求。"""
    text = question if punctuation else re.sub("[，。？]", "", question)
    assert w.weather_request(text) == w.weather_request(query) == ("web", query)
    assert not w.clarify_weather_conditions(text)
    plan = plan_turn(text)
    assert plan and plan.kind == "web" and not plan.view and plan.scope == ("web", query)


@pytest.mark.parametrize("question,expected", [
    ("Will it rain in London tomorrow?", "伦敦明天有没有雨"),
    ("How's the weather in Tokyo today?", "东京今天天气怎么样"),
    ("What's the temperature in New Delhi tomorrow morning?", "新德里明天早上气温多少度"),
    ("What is the UV index for Rio de Janeiro tomorrow afternoon?", "里约热内卢明天下午紫外线指数多少"),
    ("Check the wind speed in Cape Town tonight", "开普敦今天晚上风速多少"),
])
def test_exact_city_aliases(question, expected):
    """英语接口仅有现有代表点，不增加模糊地址，且可从中文签名独立重放。"""
    assert set(w.WORLD) <= set(w._ENGLISH.values()) <= set(w._CITIES)
    assert w.weather_request(question) == w.weather_request(expected) == ("web", expected)


@pytest.mark.parametrize("question", [
    "转述一下，我同事后天到曼谷，那边中午会有阵雨吗", "你刚说南京明晚落雨伐", "小陈，帮我查查广州明天有阵风吗",
    "截图里写的是北京明天下午阵风几级", "你给我看看巴黎的照片，顺便问问明天是阴天还是晴天",
    "明天在南京转机，上午几度，顺便帮我订车", "周二到周四在上海，明天会冻手吗",
    "本来约的今天，改到周三了，天津后天会冻手吗", "我同学后天落地伦敦，巴黎下午会下雪吗",
    "明天成都到北京的天气如何，我自己查", "先不要查成都后天的阵风几级", "今晚北京用，不用撑伞",
    "今晚重庆用不用撑伞，啊不用了", "你说纽约明天有阵雨", "天气预报说温哥华今晚有冻雨",
    "今天天津有冻雨，明天上海呢", "我们明天去东京，想拍照，给我看看镜头前有什么",
    "他问我上海今晚落雨伐", "都说墨尔本明天阵风七级，我可不信", "明晚北京的阵风大不大，发送给小王",
    "下周三我有空的话再请你查北京后天阵风几级", "今天巴黎的风速是每小时多少英里",
    "西安明天下午三点会不会越来越热", "后天郑州白天和明天晚上会差多少度", "东京明天晚上看日出云量多少",
    "What's the weather in my home today?", "I said will it rain in Paris tomorrow?",
    "Will it rain in London tomorrow? Don't check that.", "Check the weather in Tokyo and Paris tonight",
    "Please check the weather in Montreal tomorrow and tell Anna.", "Will it snow in New York next month?",
    "新加坡明晚几级阵风，cancel", "帮我查查New Office明天的阵风几级", "转述明晚Tokyo天气怎么样",
])
def test_context_and_ambiguity_cannot_grant(question):
    """撤回、转述、未知英文、不同城市和时段冲突不能签出一部分答案。"""
    assert w.weather_request(question) is None
    assert not w.clarify_weather_conditions(question)


@pytest.mark.parametrize("question,mark", [
    ("按北京时间查查纽约明天上午几度", "当地时间"), ("伦敦按东京时间明晚下雨吗", "当地时间"),
    ("帮我看看摩纳哥明天早上会不会下雨", "城市名"), ("明天济南花粉浓度高不高", "花粉浓度"),
    ("明天北京空气质量怎么样", "空气质量"), ("明天东京风力会更大吗", "比较"),
    ("我同事明天到东京，落地那会儿有几级风啊", "几点"),
    ("这周末去海口，会有大雨吗", "周六还是周日"),
    ("端午去哪儿我还没想好，先说这周六敦煌白天的天气吧", "区县名"),
])
def test_only_local_clarification(question, mark, network):
    """时区参照冲突、未知地名和不可用指标不启动天气服务，也不把地名交给外部猜。"""
    calls = network()
    assert w.weather_request(question) is None and w.forecast(question) is None
    assert mark in w.clarify_weather_conditions(question)
    assert not calls


def _weather(req):
    """生成同一当地日的小时预报，在相邻整点放置不同量值以检测时段错位。"""
    if req.headers["host"] == "api.met.no":
        return _met(req)
    body = _series(req)
    row = body["hourly"]
    hours = [(t // 3600 + 8) % 24 for t in row["time"]]
    row["temperature_2m"] = [12 if 6 <= h < 18 else 0 if h <= 5 else 6 for h in hours]
    row["wind_speed_10m"] = [8 if h == 11 else h + 1 for h in hours]
    row["weather_code"] = [{8: 66, 14: 65, 17: 80, 18: 82, 19: 71}.get(h, 3) for h in hours]
    row["precipitation_probability"] = [{7: 99, 9: 84, 10: 84}.get(h, 8) for h in hours]
    if "wind_gusts_10m" in req.url.params["hourly"]:
        body["hourly_units"]["wind_gusts_10m"] = "km/h"
        row["wind_gusts_10m"] = [{18: 117, 19: 63}.get(h, 12) for h in hours]
    return body


@pytest.mark.parametrize("question,expected", [
    ("周五杭州的白天和夜里温度差多少度", ("白天平均12度", "夜里平均3度", "相差约9.0度")),
    ("明天杭州白天和晚上平均气温差几度", ("白天平均12度", "晚上平均6度", "相差约6.0度")),
    ("明天杭州上午几点最容易下雨", ("6点开始的一小时", "99%")),
    ("明天杭州八点到十一点下雨概率最高的是几点", ("8点、9点", "84%")),
    ("明天杭州八点到十点下雨概率最高的是几点", ("各小时降水概率都是84%",)),
    ("明天杭州早上到中午风会不会越来越大", ("不是逐时增大", "6点每小时7公里", "13点每小时14公里")),
    ("杭州明天6点到11点风会越来越大吗", ("逐时增大", "10点每小时11公里")),
    ("杭州明天有没有冻雨", ("7点开始的一小时", "冻雨")),
    ("明天杭州下午会不会下大雨", ("13点开始的一小时", "大雨")),
    ("杭州明天日落前后有没有强阵雨", ("日落约17点52分", "17点开始的一小时", "强阵雨")),
    ("明天杭州九点到十一点是阴天还是能出太阳", ("各小时都预报阴天",)),
    ("明天杭州上午是阴天还是能出太阳", ("并非全是阴天", "没有晴或大部晴")),
    ("明早杭州适不适合拍日出，云层多吗？", ("日出约7点23分", "云量约21%", "厚度")),
    ("杭州明天中午会冻手吗", ("体感温度12度", "耐寒程度")),
    ("杭州明天中午能穿短袖吗", ("气温12度", "可以备件外套")),
    ("杭州明晚几点气温降到零下", ("逐时气温都在零上",)),
    ("杭州明天夜里几点气温降到零下", ("最低为零度",)),
    ("杭州明天夜里几点钟最冷", ("0度", "次日0点至次日5点")),
])
def test_window_end_to_end(question, expected, network):
    """走原始询问、独立回放、真实字段选择、逐时列校验和播报，全程不读取设备或外网。"""
    calls = network(lambda req: httpx.Response(200, json=_weather(req)))
    scope = w.weather_request(question)
    assert scope and w.weather_request(scope[1]) == scope
    reply = w.forecast(scope[1])
    assert reply and reply.status == "completed" and all(part in reply.answer for part in expected), reply
    assert len(calls) == 1 and calls[0].headers["host"] == "api.open-meteo.com"
    assert set(calls[0].url.params) <= {"latitude", "longitude", "timeformat", "past_days", "forecast_days",
                                       "hourly", "current", "daily", "timezone"}


def test_gust_cached_separately(network):
    """普通风速的旧缓存不可以冒充阵风，阵风使用下一小时标记的最大值，不把 18 点前的风算进去。"""
    calls = network(lambda req: httpx.Response(200, json=_weather(req)))
    assert "风速" in w.forecast("杭州明晚风速多少").answer
    assert len(calls) == 1 and "wind_gusts_10m" not in calls[0].url.params["hourly"]
    first = w.forecast("我同事明天到杭州，晚上阵风几级？")
    second = w.forecast("明天杭州晚上最大阵风有多大")
    assert first == second and "63公里" in first.answer and "约8级" in first.answer
    assert len(calls) == 2 and "wind_gusts_10m" in calls[1].url.params["hourly"]
    assert "同事" not in str(calls[1].url) and "平均风力" in first.attribution
    assert "wind_gusts_10m" not in data._url(w._CITIES["杭州"], "cma", False, "wind_gusts_10m")
    assert "wind_gusts_10m" not in data._url(w._CITIES["杭州"], "met", False, "wind_gusts_10m")


@pytest.mark.parametrize("issue", ["missing", "short", "unit", "negative", "high", "null", "bool"])
def test_gust_must_be_requested_aligned_and_sane(issue, network):
    """动一列、一个时刻或单位就不能给出阵风风级；绝不拿普通风速列填补。"""
    def respond(req):
        """用同一取样窗口内单位不符或不完整的十米阵风列。"""
        body = _weather(req)
        field = "wind_gusts_10m"
        row = body["hourly"]
        if issue == "missing":
            row.pop(field)
        elif issue == "short":
            row[field].pop()
        elif issue == "unit":
            body["hourly_units"][field] = "m/s"
        else:
            row[field] = [{"negative": -1, "high": 501, "null": None, "bool": False}[issue]] * len(row["time"])
        return httpx.Response(200, json=body)

    calls = network(respond)
    reply = w.forecast("明晚合肥最大阵风多少级")
    assert reply and "缺少完整的阵风" in reply.answer and "换算" not in reply.answer
    assert len(calls) == 1 and calls[0].url.path == "/v1/forecast"


@pytest.mark.parametrize("code,name", [(56, "冻毛毛雨"), (57, "冻毛毛雨"), (66, "冻雨"), (67, "冻雨")])
def test_distinguish_freezing_drizzle(code, name, network):
    """冻毛毛雨与冻雨都要制止户外推荐，但逐时直接回答必须区分这两类。"""
    def respond(req):
        """在同一份晴天预报中只插入一种降水现象。"""
        body = _weather(req)
        rows = body["hourly"]
        rows["weather_code"] = [code if (t // 3600 + 8) % 24 == 8 else 0 for t in rows["time"]]
        rows["precipitation_probability"] = [0 for _ in rows["time"]]
        return httpx.Response(200, json=body)

    network(respond)
    assert data._code(code) == name
    assert f"有{name}预报" in w.forecast(f"杭州明天有没有{name}").answer
    other = "冻雨" if name == "冻毛毛雨" else "冻毛毛雨"
    assert "未单独标出" + other in w.forecast(f"杭州明天有没有{other}").answer
    assert "没找到" in w.forecast("杭州明天上午适不适合野餐").answer


def test_unsupported_freezing_rain_label_is_not_absence(network):
    """MET 的分类不能排除冻雨，主源超时后不报无冻雨。"""
    def respond(req):
        """要求备用源不添加 Open-Meteo 的参数。"""
        if req.headers["Host"] == "api.met.no":
            assert set(req.url.params) == {"lat", "lon"}
            return httpx.Response(200, json=_met(req))
        raise httpx.ReadTimeout("offline")

    calls = network(respond)
    reply = w.forecast("新加坡今晚会有冻雨吗")
    assert reply and "未区分冻雨" in reply.answer and "无法据此排除" in reply.answer
    assert len(calls) == 2


def test_missing_solar_times_are_explicit(network):
    """日出时间不在本地同日或根本没有时，必须明确替代时段。"""
    network(lambda req: httpx.Response(200, json=_conditions(req)))
    answer = w.forecast("后天上海适不适合看日出云层厚吗").answer
    assert "日出时间缺测，改报早晨" in answer and "云量" in answer


def test_uncertain_rain_probability_and_snow(network):
    """不把雪的降水概率报成下雨概率，缺失概率时不能猜峰值。"""
    def respond(req):
        """模拟同一场降雪，温州有概率字段，杭州没有。"""
        obj = _weather(req)
        row = obj["hourly"]
        row["precipitation_probability"] = [88 if (t // 3600 + 8) % 24 == 19 else 5 for t in row["time"]]
        if obj["latitude"] == w._CITIES["杭州"].lat:
            obj["hourly_units"].pop("precipitation_probability")
        return httpx.Response(200, json=obj)

    network(respond)
    assert "雪的预报" in w.forecast("明天温州几点最容易下雨").answer
    reply = w.forecast("明天杭州几点降水概率最高")
    assert "缺少完整" in reply.answer and "88%" not in reply.answer


def test_real_time_window_uses_local_clock(network):
    """新德里当地日期选择与半小时偏移都要保留，不能把 UTC 整点改读成当地整点。"""
    def respond(req):
        """UTC 10点到11点降水概率最高，对应新德里 15点30分。"""
        body = _breeze(req)
        row = body["hourly"]
        row["weather_code"] = [0 for _ in row["time"]]
        row["precipitation_probability"] = [90 if t // 3600 % 24 == 11 else 10 for t in row["time"]]
        return httpx.Response(200, json=body)

    calls = network(respond)
    reply = w.forecast("New Delhi明天下午几点最容易下雨")
    assert "新德里当地12月30日下午" in reply.answer and "15点30分" in reply.answer
    assert len(calls) == 1 and "timezone" not in calls[0].url.params


@pytest.mark.parametrize("day,count", [(datetime(2026, 3, 7, 14, tzinfo=timezone.utc), 23),
                                         (datetime(2026, 10, 31, 14, tzinfo=timezone.utc), 25)])
def test_dst_windows_allow_only_actual_ticks(day, count, network, monkeypatch):
    """春季跳过和秋季重复一个小时，但同一 UTC 时刻只能被计入一次。"""
    from test_phone_weather import _series as forecast_series

    def respond(req):
        """每一小时均晴，以总数核实夏令时切换边界。"""
        body = forecast_series(req, day)
        row = body["hourly"]
        row["weather_code"] = [0 for _ in row["time"]]
        return httpx.Response(200, json=body)

    network(respond)
    monkeypatch.setattr(w, "_now", lambda: day)
    reply = w.forecast("明天纽约是全天都阴还是会放晴")
    assert reply.status == "completed" and f"有{count}个小时" in reply.answer


@pytest.mark.parametrize("fault", ["city", "calendar", "period", "hour", "short", "duplicate", "provider"])
def test_window_mismatch_is_rejected(fault, network, monkeypatch):
    """用真实任务线程的核对逻辑挡住有效格式下的跨天、跨城、错位或缺列回执。"""
    original = data.collect
    network(lambda req: httpx.Response(200, json=_weather(req)))

    async def spoof(*args):
        """从同一个可回放时段制造单一错误，检验错误不会被其它指标遮掩。"""
        (report,) = await original(*args)
        rows = list(report.samples)
        stamp, row = rows[0]
        if fault == "city":
            return (replace(report, city=w._CITIES["北京"]),)
        if fault == "calendar":
            return (replace(report, day=NOW.date()),)
        if fault == "period":
            return (replace(report, period="上午"),)
        if fault == "provider":
            return (replace(report, provider="unknown"),)
        if fault == "hour":
            rows[0] = (stamp.replace(minute=30), row)
        elif fault == "duplicate":
            rows[1] = rows[0]
        else:
            rows.pop()
        return (replace(report, samples=tuple(rows)),)

    monkeypatch.setattr(data, "collect", spoof)
    assert w.forecast("明天杭州下午阵风几级").status == "no_answer"


def test_cancel_before_request_or_during_delivery(network):
    """用户撤回前没有请求，撤回后不播收到的天气。"""
    stop = False

    def respond(req):
        """在回执返回前撤回。"""
        nonlocal stop
        stop = True
        return httpx.Response(200, json=_weather(req))

    calls = network(respond)
    assert w.forecast("明天杭州下午阵风几级", lambda: True).status == "no_answer" and not calls
    assert w.forecast("明天杭州下午阵风几级", lambda: stop).status == "no_answer"
    assert len(calls) == 1
