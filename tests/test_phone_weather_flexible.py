"""真实天气工具链，固定时钟和内存传输。在口语和日期之外核对计算、来源、边界与外发参数。"""

from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from src.omni.phone_plan import plan_turn
from src.omni.phone_semantic import Proposal, bind
from src.tools import phone_weather as weather
from test_phone_weather import NOW, network
from test_phone_weather_context import _series


@pytest.mark.parametrize("raw,canonical", [
    ("哈尔滨明天白天气温什么时候会高于零下五度？", "哈尔滨明天白天几点气温超过零下5度"),
    ("长春后天凌晨几点钟气温降到负二十度", "长春后天凌晨几点气温至多零下20度"),
    ("南京明天上午什么时候会升到十度以上", "南京明天上午几点气温至少10度"),
    ("新加坡周日中午太阳晒不晒", "新加坡周日中午太阳辐照强度如何"),
    ("罗马当地后天早上能见到阳光吗", "罗马后天早上能见到太阳吗"),
    ("青岛明天上午会下几毫米雨", "青岛明天上午降雨量多少毫米"),
    ("郑州明天下午两点到四点气温如何变化", "郑州明天14点到16点逐时气温怎么变"),
    ("首尔明天晚上的降雪概率高不高", "首尔明天晚上降雪概率多少"),
    ("墨尔本后天下午会下雨还是下雪", "墨尔本后天下午降水是雨还是雪"),
    ("合肥明天晚上用不用把晾着的衣服收回来", "合肥明天晚上收衣防雨吗"),
    ("明天我在西宁要骑车，下午容易淋湿吗", "西宁明天下午出门容易淋雨吗"),
    ("明天在北京散步，下午会不会淋到雨", "北京明天下午出门容易淋雨吗"),
    ("曼谷今天后半夜几度", "曼谷明天凌晨气温多少度"),
    ("苏州明天下午两点的温度有零下三度那么冷吗", "苏州明天14点最低温至多零下3度吗"),
    ("清迈明天的天气简单说说", "清迈明天天气怎么样"),
    ("明天在上海走路比较多，下午气温变化大吗", "上海明天下午气温起伏大不大"),
    ("纽约后天当地时间上午十点会刮大风吗", "纽约后天10点风力几级"),
    ("昆明明天风速多少，按每秒多少米说", "昆明明天风速多少米每秒"),
    ("武汉今晚出门要穿厚风衣吗", "武汉今天晚上要不要带外套"),
    ("台北明天上午能有几成可能下雪", "台北明天上午降雪概率多少"),
    ("我准备明天去杭州，下午云多不多，想在外头拍照", "杭州明天下午云量多少"),
])
def test_same_meaning_after_replay(raw, canonical):
    """直接入口和同源话题提示都须完整重放。提议不能提供地点，目的也不进入查询。"""
    scope = ("web", canonical)
    hint = Proposal(raw, "weather", 1., -1.)
    assert weather.current_weather(raw, hint) == canonical
    assert not weather.current_weather(raw, Proposal(raw + "。", "weather", 1., -1.))
    assert weather.weather_request(raw) == weather.weather_request(canonical) == scope
    direct = plan_turn(raw)
    with bind(hint):
        suggested = plan_turn(raw)
    for turn in direct, suggested:
        assert turn and turn.kind == "web" and turn.scope == weather.weather_request(turn.text) == scope


@pytest.mark.parametrize("raw", [
    "我只是举例，首尔明天下午能见到太阳吗", "帮我翻译明天大阪上午会落几毫米雨",
    "我不想查兰州后天白天的气温走势如何", "别回答北京今天后半夜几度",
    "杭州明天会出太阳不想拍照", "杭州明天会出太阳不，想晒被子，别查了", "杭州明天会出太阳不想查天气",
    "苏州明天会下雪不想去散步", "苏州明天晚上下雨不想走走", "苏州明天会出太阳不想转转",
    "上海明天会出太阳不，想提醒朋友晒背", "广播里说明天北京下午容易淋雨吗",
    "他说今晚西安容易淋湿吗", "问问武汉明天下午有几成可能下雪，顺便打电话",
    "我打算明天去杭州，下午云多不多，想在外面拍照发给朋友", "青岛明天上午降雨量有多少公斤",
    "现在南京气温走势如何", "昆明后天早上气温几度，晚上能看到太阳吗", "明天南京和德里几点气温低于零度",
    "明天首尔几点气温超过一百度", "明天北京几点气温降到大约五度", "明天西安几点体感低于零下五度",
    "天津明天几点气温降到零下五度左右", "明天几点气温超过十度", "今天在昆明，明天成都白天气温走势如何",
    "明天重庆下多少毫米雨，后天杭州下几毫米", "西宁明天几点气温超过十度以下",
    "明天南京几点气温降到五度以上", "哈尔滨明天几点气温升到零下五度以下",
])
def test_no_scope_from_ambiguous_expressions(raw):
    """转述、否定、信息不全、方向相反和跨条件不产生可执行的天气请求。"""
    assert not weather.current_weather(raw, Proposal(raw, "weather", 1., -1.))
    assert not weather.weather_purpose_query(raw)
    assert not weather.weather_request(raw)


@pytest.mark.parametrize("pause", ["，", "？", " ", ""])
def test_separate_question_and_personal_reason(pause):
    """当前置语义守卫遇到“不想”时，只允许可独立重放的明确天气问题和限定生活目的。"""
    question = "明天迪拜能看到太阳不"
    assert weather.weather_purpose_query(question + pause + "想找个遮阳座位") == weather.current_weather(question)
    assert not weather.weather_purpose_query(question + pause + "想找个遮阳座位，算了")
    assert not weather.weather_purpose_query("她只是问" + question + pause + "想找个遮阳座位")


def _rows(req, zone="Asia/Shanghai"):
    """统一构造当地时间。天气瞬时字段和前一小时累计刻意给出不同的值。"""
    body = _series(req)
    rows, units = body["hourly"], body["hourly_units"]
    hours = [datetime.fromtimestamp(t, ZoneInfo(zone)).hour for t in rows["time"]]
    rows["temperature_2m"] = [{13: -5, 14: -4.5, 15: 0, 16: -7}.get(h, -6) for h in hours]
    rows["weather_code"] = [{15: 73, 16: 61}.get(h, 0) for h in hours]
    rows["precipitation"] = [{15: 3.2, 16: 0.7}.get(h, 0) for h in hours]
    rows["precipitation_probability"] = [{15: 85, 16: 55}.get(h, 0) for h in hours]
    columns = set(req.url.params["hourly"].split(","))
    for name, data, unit in (("rain", {15: .7, 16: .5}, "mm"), ("showers", {15: .8, 16: .2}, "mm"),
                             ("shortwave_radiation", {12: 250, 13: 531.2, 14: 90}, "W/m²")):
        if name in columns:
            rows[name], units[name] = [data.get(h, 0) for h in hours], unit
    return body


@pytest.mark.parametrize("query,required,excluded", [
    ("北京明天下午两点降雨量多少毫米", ("预计累计雨量1.5毫米", "另有雪"), ("雨量3.2",)),
    ("北京明天下午两点降水量多少毫米", ("预计累计降水3.2毫米",), ("雨量",)),
    ("苏州明天下午会下多少毫米雨", ("预计累计雨量2.2毫米",), ("累计降水3.9",)),
    ("南京明天降水情况是雨还是雪", ("14点有雪", "15点有雨"), ("雨夹雪",)),
    ("长春明天下雪的可能性有多大", ("14点前后有雪", "最高降水概率85%", "没有单独的降雪概率"), ("降雪概率85%",)),
    ("上海明天上午有几成可能会下雪", ("没有标出雪", "没有单独的降雪概率"), ("降雪概率0%",)),
    ("苏州明天下午要不要把被子收起来", ("14点前后有降水可能", "把衣物收好"), ("一定",)),
    ("我明天在武汉散步，下午容易淋湿吗", ("最高降水概率85%", "备好雨具"), ("一定",)),
    ("我明天在武汉散步，上午容易淋湿吗", ("最高降水概率0%", "淋雨可能较低"), ("一定",)),
    ("天津明天中午十二点太阳大不大", ("12点前后有望见到太阳", "531.2瓦每平方米"), ("250瓦",)),
    ("杭州明天晚上能见到太阳吗", ("辐照度为零",), ("有望见到",)),
    ("西安明天气温什么时候能超过零下五度", ("超过零下5度", "14点", "零下4.5度"), ("13点",)),
    ("西安明天气温什么时候能达到负五度", ("至少零下5度", "13点", "零下5度"), ("14点",)),
    ("哈尔滨明天下午什么时候温度会低于零下六度", ("低于零下6度", "16点"), ("15点",)),
    ("长沙明天几点气温超过十度", ("没有气温超过10度的整点", "最高0度"), ("至少",)),
    ("北京明天下午两点到四点气温如何变化", ("14点零下4.5度", "15点0度", "16点零下7度"), ("17点",)),
    ("北京明天下午两点到四点气温起伏大不大", ("14点到16点", "最低零下7度", "温差7度"), ("17点",)),
    ("成都明天下午两点到四点几点气温低于零下六度", ("14点到16点", "整点是16点"), ("17点",)),
    ("武汉明天白天气温变化趋势如何", ("有升有降", "最低零下7度", "最高0度", "温差7度"), ("逐步",)),
])
def test_real_weather_tool_with_mock_fields(network, query, required, excluded):
    """逐时数据取值必须符合指标、天气现象和时刻，查询只使用现有供应商和公开气象参数。"""
    calls = network(lambda req: httpx.Response(200, json=_rows(req)))
    reply = weather.forecast(query)
    assert reply and reply.status == "completed" and reply.sources and reply.dates
    assert all(term in reply.answer for term in required), reply.answer
    assert not any(term in reply.answer for term in excluded), reply.answer
    assert len(calls) == 1
    params = calls[0].url.params
    endpoint = "/v1/cma" if "气温" in weather.weather_request(query)[1] else "/v1/forecast"
    assert calls[0].headers["host"] == "api.open-meteo.com" and calls[0].url.path == endpoint
    assert set(params) == {"latitude", "longitude", "timeformat", "forecast_days", "past_days", "hourly", "current"}
    assert all(v.isascii() for v in params.values())
    fields = set(params["hourly"].split(","))
    assert ("rain" in fields) == ("showers" in fields) == ("累计雨量" in reply.answer)
    assert ("shortwave_radiation" in fields) == ("太阳" in reply.answer)


@pytest.mark.parametrize("error", ["absent", "unit", "short", "negative", "flag", "excess", "blank", "total-only"])
def test_rain_requires_both_liquid_components(network, error):
    """原始总量可用时照常报告总量。任一分量损坏，不能回退成确定的液态毫米数。"""
    def reply(req):
        """模拟旧预报字段、单位损坏、列长错误和分量违反总量约束。"""
        body = _rows(req)
        rows = body["hourly"]
        if error == "absent":
            del rows["showers"]
        elif error == "unit":
            body["hourly_units"]["rain"] = "cm"
        elif error == "short":
            rows["showers"].pop()
        elif error == "total-only":
            del rows["rain"], rows["showers"]
        else:
            val = {"negative": -1, "flag": True, "excess": 4.5, "blank": None}[error]
            rows["rain"] = [val] * len(rows["time"])
        return httpx.Response(200, json=body)

    calls = network(reply)
    result = weather.forecast("天津明天下午两点降雨量多少毫米")
    assert len(calls) == 1
    assert result.status == "completed" and "累计降水3.2毫米" in result.answer
    assert "没有完整的雨量分项" in result.answer and "累计雨量" not in result.answer


def test_cached_total_cannot_become_liquid(network):
    """旧的无雨量分项缓存不复用于液态询问，真实零降雨可与有降雪同时出现。"""
    def reply(req):
        """有降水，两个雨量字段均为显式零。"""
        body = _rows(req)
        for name in ("rain", "showers"):
            if name in body["hourly"]:
                body["hourly"][name] = [0] * len(body["hourly"]["time"])
        return httpx.Response(200, json=body)

    calls = network(reply)
    assert "累计降水3.2毫米" in weather.forecast("青岛明天下午两点降水量多少毫米").answer
    for _ in range(2):
        result = weather.forecast("青岛明天下午两点降雨量多少毫米")
        assert "累计雨量0毫米" in result.answer and "另有雪" in result.answer
    assert len(calls) == 2
    assert all(("rain" in req.url.params["hourly"].split(",")) == bool(i) for i, req in enumerate(calls))


@pytest.mark.parametrize("kind,expected", [
    ("valid", "12点前后有望见到太阳，水平面逐时平均太阳辐照度最高约531.2瓦每平方米"),
    ("unit", "缺少完整的太阳辐照度"), ("absent", "缺少完整的太阳辐照度"),
    ("cloudy", "未见晴或大部晴"), ("bad", "缺少完整的太阳辐照度"),
])
def test_local_noon_and_sunlight_columns(network, kind, expected):
    """境外当地正午采用当地时间。晴空、单独的水平面辐照度或损坏的字段都不能证明阳光。"""
    def reply(req):
        """模拟当地午间预报，保留到下一小时的能量采样。"""
        body = _rows(req, "America/Los_Angeles")
        rows = body["hourly"]
        if kind == "unit":
            body["hourly_units"]["shortwave_radiation"] = "kWh"
        if kind == "absent":
            del rows["shortwave_radiation"]
        if kind == "cloudy":
            rows["weather_code"] = [3] * len(rows["time"])
        if kind == "bad":
            rows["shortwave_radiation"] = [True] * len(rows["time"])
        return httpx.Response(200, json=body)

    calls = network(reply)
    answer = weather.forecast("洛杉矶明天当地时间中午十二点太阳大不大").answer
    assert len(calls) == 1 and "12月29日" in answer and expected in answer
    assert ("有望见到" in answer) == (kind == "valid")


def test_no_forecast_for_past_or_stopped_request(network):
    """国外已过去的今天时刻和本地已撤回查询都不能产生联网请求。"""
    calls = network()
    assert NOW.astimezone(ZoneInfo("America/New_York")).hour > 20
    result = weather.forecast("纽约今天当地时间晚上八点体感温度多少度")
    assert result.status == "needs_input"
    cancelled = weather.forecast("上海明天上午降雨量多少毫米", should_stop=lambda: True)
    assert cancelled.status != "completed" and not calls


@pytest.mark.parametrize("query,required,forbidden", [
    ("苏州明天上午容易淋湿吗", "部分降水数据缺失", "淋雨可能较低"),
    ("太原明天下午两点有几成可能会下雪", "没有单独的降雪概率", "降雪概率0%"),
    ("苏州明天上午要把衣服收起来吗", "可先收好衣物", "不急着收衣"),
])
def test_missing_precipitation_probability(network, query, required, forbidden):
    """降水概率缺测时，保留逐时天气标签，不能给出零概率或放心外出的建议。"""
    def missing(req):
        """供应方缺概率字段，其余天气可用。"""
        body = _rows(req)
        body["hourly"].pop("precipitation_probability")
        body["hourly_units"].pop("precipitation_probability")
        return httpx.Response(200, json=body)

    calls = network(missing)
    result = weather.forecast(query)
    assert result and result.status == "completed" and len(calls) == 1
    assert required in result.answer and forbidden not in result.answer


@pytest.mark.parametrize("surface,expected", [
    ("我妈问巴黎明天夜里有没有雨，你帮我查一下吧。", "巴黎明天18点到次日6点有没有雨"),
    ("我爸问我深圳明天下雨吗你帮我查查", "深圳明天下雨吗"),
    ("朋友想知道广州明天天气怎么样请你帮我查一下", "广州明天天气怎么样"),
    ("我同事问我东京明天会不会下雨，你替我看看吧", "东京明天会不会下雨"),
    ("昆明这周日上午会出太阳不，想晒会儿背。", "昆明这周日上午能见到太阳吗"),
    ("昆明这周日上午会出太阳不想晒会儿背", "昆明这周日上午能见到太阳吗"),
])
def test_spoken_purpose_and_explicit_delegation(surface, expected):
    """口语转述须明确重新请求查询。只签出规范地点、时段和指标，不能把家人称呼或用途带到检索串。"""
    from src.omni.phone_context import reported_speech
    from src.omni.phone_dialogue import label_fields
    direct = plan_turn(expected)
    assert direct and direct.kind == "web" and direct.lookup and direct.scope == ("web", expected)
    assert plan_turn(surface) == direct and not reported_speech(surface)
    assert not label_fields(surface)


@pytest.mark.parametrize("surface", [
    "我妈问巴黎明天夜里有没有雨", "朋友问巴黎明天夜里有没有雨，你说呢",
    "我同事说巴黎明天天气你帮我看看", "我妈问我巴黎明天下雨吗让我帮她查查",
    "我妈问我明天天气怎么样你帮我查一下", "朋友问上海和广州天气你帮我查一下",
    "我妈问巴黎明天夜里有没有雨，他请你帮我查一下吧",
    "我妈问巴黎明天夜里有没有雨，你别帮我查一下吧",
    "我妈问巴黎明天夜里有没有雨，你帮我查一下吧。发给她",
    "我妈问巴黎明天夜里有没有雨你帮我查一下吧记下来", "我妈问我本机电量多少你帮我查一下",
    "我妈问巴黎明天夜里有没有雨你帮我查一下吧这句话用法语怎么说",
    "我爸问今天天气你帮我查一下是昨天说的", "我妈问我明天天气怎么样你帮我查一下再给我翻译",
    "我妈问我查一下这台相机型号你帮我看看", "我妈问我能否转账你帮我看看",
    "我妈问巴黎明天夜里有没有雨你帮我查一下和现在内存",
    "她问我家里钥匙在什么地方你帮我查一下", "有人读我妈问巴黎明天夜里有没有雨你帮我查一下吧",
    "我妈问巴黎明天夜里有没有雨，你帮我查一下吧。别联网。", "朋友问北京明天天气你帮我查一下吧不用了",
    "我妈问“巴黎明天夜里有没有雨，你帮我查一下吧”", "我妈问巴黎明天夜里有没有雨你帮我查一下吧…",
    "昆明这周日上午不想问天气", "昆明这周日会出太阳不，想拍照给别人看看",
    "昆明这周日上午会出太阳不想晒会儿背别查了", "昆明这周日上午会出太阳不，想晒会儿背，给我定个提醒",
])
def test_only_a_complete_public_forecast_can_be_delegated(surface):
    """保留旁白、撤回、无地点、隐私与附加操作的限制，天气话题分数不能作委托。"""
    assert not weather.requested_forecast(surface)
    assert not weather.weather_purpose_query(surface)
    with bind(Proposal(surface, "weather", .95, 0.)):
        plan = plan_turn(surface)
        assert plan is None or plan.kind == "clarify"
