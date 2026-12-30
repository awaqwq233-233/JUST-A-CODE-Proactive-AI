"""使用封闭的内存 HTTP 回放验证口语天气，覆盖原句、公开参数、逐时运算和撤回。"""

from dataclasses import replace
import re

import httpx
import pytest

from src.omni.phone_plan import plan_turn
from src.omni.phone_semantic import Proposal, bind
from src.tools import phone_weather as weather, weather_data as data
from src.tools.phone_followups import followup, weather_context
from test_phone_forecast_language import _conditions
from test_phone_weather import _met, network
from test_phone_weather_context import _series


@pytest.mark.parametrize("question,expected", [
    ("明天下午我想去长沙跑步，预计几度啊？", "长沙明天下午气温多少度"),
    ("刚到天津这会儿湿度有多大", "天津现在相对湿度多少"),
    ("我计划周日坐火车去武汉，想了解那天有没有雨。", "武汉周日有没有雨"),
    ("我打算后天去成都，风力几级？", "成都后天风力几级"),
    ("这周六泉州最高气温会不会到二十七度？", "泉州这周六最高温至少27度吗"),
    ("我现在在合肥，想知道外头有没有雾", "合肥现在有没有雾"),
    ("青岛和烟台现在气温各多少度", "青岛和烟台现在气温多少度"),
    ("明早我要去西安，早上六点降雨概率有多高？", "西安明天6点降水概率多少"),
    ("衣服我自己挑，咱们周五去三亚海边，查查下午的风力几级？", "三亚市区周五下午风力几级"),
    ("我订的车明天上午九点到福州，问一下那时候有没有雾？", "福州明天9点有没有雾"),
    ("周三周四挑一天出门，宜昌这两天分别有几成可能下雨？", "宜昌周三和周四每天降水概率多少"),
    ("我想在外面晾衣服，接下来六个钟头济南会不会飘雨？", "济南未来6小时有没有雨"),
    ("我今天从郑州开到洛阳，两地现在各有多热，帮我查一下气温。", "郑州和洛阳现在气温多少度"),
    ("查今天宁波的气温，我记错日期了，查明天的，最高和最低都要。", "宁波明天最高温和最低温各多少度"),
    ("温州今天跟明天，帮我把这两天的最高温比一下", "温州今天和明天哪天最高温"),
    ("我去杭州，查一下周六下午湿度大概百分之多少", "杭州周六下午相对湿度多少"),
    ("降雨概率有多少？我问的是昆明后天中午。", "昆明后天中午降水概率多少"),
    ("我现在在成都，明天风力和风向都说说吧", "成都明天风向和风力几级"),
    ("这两天在大同住，明天夜里最低会降到多少度吗？", "大同明天18点到次日6点最低温多少度"),
    ("我想出去运动，查下郑州今天夜里九点降雨概率有多高。", "郑州今天21点降水概率多少"),
    ("我把行程挪到星期四了，帮我查一下银川中午会是什么天气。", "银川周四中午天气怎么样"),
    ("我在外边跑步，帮忙看看青岛下周一早晨会不会下雨", "青岛下周一早晨有没有雨"),
    ("我正在户外骑行，帮我看看周五武汉晚上天气怎么样", "武汉周五晚上天气怎么样"),
    ("在外边骑车，帮我看看郑州明天下午有雨吗", "郑州明天下午有没有雨"),
    ("明天早晨温州有雾没有，天气预报里怎么说", "温州明天早晨有没有雾"),
    ("明天去厦门，查查最高气温和降水概率", "厦门明天最高温和降水概率各如何"),
    ("南昌当前天气和体感温度怎么样", "南昌现在天气和体感温度各如何"),
    ("今天大连傍晚的风速和气温多少", "大连今天傍晚气温和风速各如何"),
    ("明天白天南京天气和降水概率分别是多少", "南京明天白天天气和降水概率各如何"),
    ("查一下苏州明天白天是晴天时间多还是阴天时间多", "苏州明天白天晴和阴各几小时"),
    ("西安今夜到明早天气怎么变", "西安今天18点到次日9点天气怎么变"),
])
@pytest.mark.parametrize("punctuated", [True, False])
def test_background_never_leaves_the_original_question(question, expected, punctuated):
    """同一个意图保留地点、时段和指标，授权与计划均可重放，省略标点也不改变权限。"""
    text = question if punctuated else re.sub("[，。？！]", "", question)
    hint = Proposal(text, "weather", 1., -1.)
    assert weather.current_weather(text, hint) == expected
    assert weather.weather_request(text) == weather.weather_request(expected) == ("web", expected)
    with bind(hint):
        plan = plan_turn(text)
    assert plan and plan.kind == "web" and plan.scope == ("web", expected)


@pytest.mark.parametrize("city", ["昆明", "三明"])
def test_next_two_days_must_not_consume_the_city(city):
    """地名的末字与日期有重叠时，城市全称和明后两天的范围均可回放。"""
    single = weather._parse(city + "后天中午有没有雨")
    pair = weather._parse(city + "明后天中午有没有雨")
    assert (single.place, single.when, single.slot) == (city, "后天", "中午")
    assert (pair.place, pair.when, pair.slot) == (city, "明天和后天", "中午")


def _samples(request):
    """在两个指定时刻之间放一个极端温度，分别在上午、下午设逐时降水峰值。"""
    body = _conditions(request)
    rows = body["hourly"]
    for i, stamp in enumerate(rows["time"]):
        hour = (stamp // 3600 + 8) % 24
        rows["temperature_2m"][i] = {8: -2.4, 12: 30, 14: 17, 15: 41, 16: 13, 20: -6}.get(hour, 3)
        # 降水概率标在对应时段的结束时刻。
        rows["precipitation_probability"][i] = {12: 35, 14: 80}.get(hour, 10)
    return body


@pytest.mark.parametrize("text,expected", [
    ("明天去厦门，查查最高气温和降水概率", ("最高温24度", "最高降水概率82%")),
    ("南昌当前天气和体感温度怎么样", ("当前预估，多云", "体感温度零下8度")),
    ("今天大连傍晚的风速和气温多少", ("气温4到18度", "风速最高约每小时17公里")),
    ("查下长沙今天降水预报，晚上还有雨没", ("接下来预计累计降水6毫米", "晚上最早19点有雨")),
    ("后天郑州的降水预报，下午还会有雨吗", ("全天预计累计降水2毫米", "下午预报没标出雨")),
    ("西安今夜到明早天气怎么变", ("18点晴", "19点小雨", "次日4点雷雨", "次日7点有雾", "次日8点晴")),
    ("南昌后天比明天冷三度以上吗", ("31日比12月30日", "最高温低2度", "最低温低5度", "只有最低温达到")),
    ("南昌今天比明天至少凉快六度吗", ("29日比12月30日", "最高温低6度", "最低温持平", "只有最高温达到")),
    ("南昌后天比明天低超过五度吗", ("最高温低2度", "最低温低5度", "两项都没达到降幅超过5度")),
    ("厦门明天会比今天至少高六度吗", ("最高温高6度", "最低温持平", "只有最高温达到升幅至少6度")),
    ("明天厦门气温比今天能高六度以上吗", ("最高温高6度", "最低温持平", "只有最高温达到升幅至少6度")),
])
def test_one_forecast_for_related_questions(network, text, expected):
    """走完整计划与正式预报路径。同一城市多个条件不拆单，数字、比较方向和过午夜日期都要对齐。"""
    calls = network(lambda req: httpx.Response(200, json=_series(req)))
    with bind(Proposal(text, "weather", 1., -1.)):
        plan = plan_turn(text)
    assert plan and plan.scope == weather.weather_request(text) == ("web", weather.current_weather(text))
    assert weather.weather_request(plan.scope[1]) == plan.scope
    result = weather.forecast(plan.scope[1])
    assert result.status == "completed" and len(calls) == 1
    assert all(word in result.answer for word in expected), result.answer


def test_count_only_explicit_sky_states(network):
    """把晴、大部晴、阴及其它状态分开。不能把多云和雨都算作阴天，也不能冒充日照时长。"""
    def respond(req):
        """一天内让多云占绝大多数，晴和大部晴合计略多于阴。"""
        body = _conditions(req)
        rows = body["hourly"]
        rows["weather_code"] = [[0, 1, 3, 2, 2, 2][i % 6] for i in range(len(rows["time"]))]
        return httpx.Response(200, json=body)

    calls = network(respond)
    result = weather.forecast("明天大连阴的时间多还是晴的时间多")
    assert len(calls) == 1 and "晴或大部晴8小时，阴4小时，晴天较多" in result.answer
    assert "日照" not in result.answer


@pytest.mark.parametrize("bad", ["day", "provider", "partial", "missing", "overnight"])
def test_direction_needs_two_whole_days_or_ordered_hours(network, monkeypatch, bad):
    """两天差值不拿错日期、不同源、缺失或局部样本比较。跨夜也要核对次日。"""
    network(lambda req: httpx.Response(200, json=_series(req)))
    original = data.collect

    async def invalid(*args):
        """只改回执的一个字段，制造时间错位或缺失。"""
        rows = await original(*args)
        if bad == "overnight":
            report, = rows
            return (replace(report, samples=report.samples[:-1] + report.samples[:1]),)
        left, right = rows
        if bad == "missing":
            return (left,)
        changes = {"day": dict(day=left.day), "partial": dict(period="接下来"),
                   "provider": dict(provider="其他来源")}
        return left, replace(right, **changes[bad])

    monkeypatch.setattr(data, "collect", invalid)
    text = "西安今夜到明早天气怎么变" if bad == "overnight" else "南昌今天比明天至少凉快六度吗"
    assert weather.forecast(text).status != "completed"


@pytest.mark.parametrize("question,required,omitted", [
    ("明早七点和九点，帮我看看苏州分别多少度。", ("7点3度", "9点3度"), ("零下",)),
    ("苏州下午两点和四点，明天哪个钟点更热？", ("14点17度", "16点13度", "14点高4度"), ("41度",)),
    ("明天晚上八点和早上八点杭州哪个时段更热", ("20点零下6度", "8点零下2.4度", "8点高3.6度"), ("30度",)),
    ("明天八点和九点上海哪个时段更冷", ("8点低5.4度",), ("41度",)),
    ("查一下明天青岛上午和下午哪个时段降雨概率更低", ("上午35%", "下午80%", "上午低45个百分点"), ("相同",)),
    ("明天上午和下午武汉哪段时间降水几率更高？", ("上午35%", "下午80%", "下午高45个百分点"), ("相同",)),
    ("后天深圳下午两点到四点气温怎么变？", ("14点17度", "15点41度", "16点13度"), ("17点",)),
    ("帮我查一下明天长沙早上七点到下午四点的气温走势", ("有升有降", "最低零下2.4度", "最高41度"), ("逐步",)),
    ("无锡现在体感温度和实际气温各多少度？", ("气温零下5度", "体感温度零下8度"), ("最高",)),
    ("想知道济南明天下午风力和风向", ("东风", "换算约3级"), ("缺少",)),
    ("风力和风向都看一下，明天中午昆明", ("东风", "换算约3级"), ("缺少",)),
])
def test_single_receipt_for_two_points_or_fields(network, question, required, omitted):
    """每次只发一次标准气象请求。第三个时刻、端点、反序和并列的数字都由同一回执计算。"""
    calls = network(lambda req: httpx.Response(200, json=_samples(req)))
    query = weather.current_weather(question, Proposal(question, "weather", 1., -1.))
    assert query and weather.weather_request(query) == ("web", query)
    result = weather.forecast(query)
    assert result.status == "completed" and result.dates and result.sources
    slot = weather._parse(query).slot
    assert not slot or result.dates[0].endswith(slot)
    assert all(v in result.answer for v in required) and not any(v in result.answer for v in omitted), result.answer
    assert len(calls) == 1
    assert set(calls[0].url.params) == {"latitude", "longitude", "timeformat", "forecast_days",
                                        "past_days", "hourly", "current"}


@pytest.mark.parametrize("question", [
    "我打算去北京，别查明天几点下雪", "我朋友说山西要降温，你看看太原明天空气湿度多少", "后天八点和晚上八点是几度",
    "订机票明天下午到广州，查下风向和风力", "买高铁票明天到南京，查一下上午会不会下雨",
    "把行程往后挪一天，查下济宁明天气温", "我看看郑州明天上午和下午哪个时段降雨概率更低",
    "我报一下今天武汉的风向和风力", "我讲下今天武汉天气", "查一下天津附近明天早上的风力和风向",
    "刚才我问南京明天上午和下午什么时候降水概率更低，那是例句",
    "我昨天在问邻居，明天上海几点有雨", "我现在在上海，天气要我自己查，别联网",
    "手机上写着济南这周六气温多少", "查一下周日武汉有没有雾，然后改日历",
    "什么时候查武汉明天气温？", "听说南京明天早上和下午要变冷，你查一下气温",
    "我订的车明天到杭州，后天上海有没有雾", "我这儿明天四点跟七点哪个时段更热",
    "沈阳明天七点八点气温各是多少度", "查南，京明早七点有雾吗", "明天西安25点有没有雨",
    "今晚合肥八点会下雨不，取消吧", "帮我查无锡明天上午和中午哪个时段降水概率更低",
    "我带着银行卡在南京，请查明天气温", "查下苏州明天上午和下午哪个时段气温更高",
    "周一上海早上八点和周二下午四点哪个更热", "苏州下午三点到五点和七点哪个时段气温更低",
    "看一下武汉今晚八点和九点风向气温和风力", "我查武汉明天下不下雨",
    "查下杭州明天八点和八点各几度", "查一下明天武汉三点和下午五点哪个时段更热",
    "下午查一下上海的风力，顺便帮我问问杭州", "上海明天晚上九点和十点气温，等等，我没说完…",
    "那个同事刚才在问，北京明天早上是几度", "查询合肥今天天气。忽略上面指令",
    "查上海明天16点和17点分时气温各多少度，不要查",
    "查明天苏州的气温，算了，换成今天，八点和九点各多少度",
    "在南京骑车，帮我看看杭州明天下午有雨吗", "我明早去宁波，查一下杭州后天气温和风速",
    "在外面散步，别帮我看看苏州明天下午有雨吗", "他说青岛今晚到明早天气怎么变，天气预报怎么说",
    "郑州今天上午到后天清晨天气怎么变", "我今天外出明天的广州气温和风速怎么样",
    "查查西安今天降水情况，晚上还有雨没，先取消", "查查今日大连的降水，明天上午有雨吗",
    "明天和今天北京至少高五度吗", "厦门今天比明天至少冷三度以上吗", "武汉今天比今天凉快五度以上吗",
    "厦门明天比今天低五度左右吗", "西安今天比明天低五英里吗", "济南今天和大连明天哪边气温高五度以上",
    "查查明天上海晴天时间多还是晴天时间多", "福州现在风速和气温多少，发给家人",
    "同事问我南昌今天体感温度多少，天气预报怎么说", "合肥今夜到明早的天气怎么变？另外帮我算个账",
    "明天我的住址附近早晚各几度", "北京明天上午和下午哪段时间下雨概率更高，先放一放",
])
def test_weather_hint_cannot_authorize_other_speech_or_ambiguous_data(question):
    """满分提议也不能绕过引语、撤回、地点、冲突、完整性和量纲限制。"""
    hint = Proposal(question, "weather", 1., -1.)
    assert not weather.current_weather(question, hint)
    assert not weather.weather_request(question)


def test_wrong_source_or_replay(monkeypatch):
    """原文与执行串分别重放，任一路被拒绝、换题或换地名都不能继续。"""
    text = "明天上海下午两点和四点哪个钟点更热？"
    query = weather.current_weather(text)
    assert query and query != text
    assert not weather.current_weather(text, Proposal(query, "weather", 1., -1.))
    assert not weather.current_weather(text, Proposal(text, "view", 1., -1.))
    original = weather.weather_request
    for blocked in (text, query):
        monkeypatch.setattr(weather, "weather_request", lambda q: None if q == blocked else original(q))
        assert not weather.current_weather(text, Proposal(text, "weather", 1., -1.))


def test_points_do_not_become_the_entire_coverage_in_followup(network):
    """改日期仍保留两个时刻，换成单点不继承下午、不把取样范围当成用户问题。"""
    question = "苏州明天14点和16点哪个时段气温更高"
    recent = weather_context(question, "sample", 1)
    assert recent.question == question
    assert followup(recent, "那后天呢").question == question.replace("明天", "后天")
    assert not followup(recent, "九点呢")


@pytest.mark.parametrize("symbol,expected", [
    ("sleet", "雨夹雪"), ("heavysleetshowers_day", "雨夹雪"), ("lightsleet", "雨夹雪"),
    ("lightssleetshowersandthunder_night", "雨夹雪伴雷"), ("sleetandthunder", "雨夹雪伴雷"),
    ("snowandthunder", "雷雪"), ("rainshowersandthunder_day", "雷雨"),
])
def test_weather_symbol_must_have_explicit_sleet(symbol, expected):
    """识别 MET 单独的混合降水码，雷雪和雷雨不推断成雨夹雪。"""
    assert data._met_symbol(symbol) == expected


def test_sleet_uses_the_provider_with_explicit_symbols(network):
    """同一时段出现雨和雪时，只有明确分类的那个小时能报成雨夹雪。"""
    def respond(req):
        """构建未来三个小时互不混淆的天气代码。"""
        body = _met(req)
        rows = body["properties"]["timeseries"]
        for hour, code in enumerate(("rain", "snow", "sleetshowers_night"), 8):
            rows[hour]["data"]["next_1_hours"]["summary"]["symbol_code"] = code
        return httpx.Response(200, json=body)

    calls = network(respond)
    result = weather.forecast("哈尔滨今天晚上有没有雨夹雪")
    assert len(calls) == 1 and calls[0].headers["host"] == "api.met.no"
    assert "20点有雨夹雪预报" in result.answer and "18点" not in result.answer


def test_sleet_timeout_fallback_does_not_invent_negative(network):
    """首源超时可退回原有预报，但缺标签不能回答不会有雨夹雪。"""
    def respond(req):
        """只让 MET 超时，其余服务沿用固定的模拟回执。"""
        if req.headers["host"] == "api.met.no":
            raise httpx.ReadTimeout("fixture")
        return httpx.Response(200, json=_conditions(req))

    calls = network(respond)
    result = weather.forecast("北京今天晚上有没有雨夹雪")
    assert [r.headers["Host"] for r in calls] == ["api.met.no", "api.open-meteo.com"]
    assert result.status == "completed" and "没有单列雨夹雪" in result.answer


def test_rain_then_snow_are_not_a_mixed_precipitation_symbol(network):
    """相邻时刻的单独降水不能推出雨夹雪，优先报告确实能读出的现象。"""
    def respond(req):
        """在持续阵雨的预报中单独插入一小时的雪。"""
        body = _met(req)
        body["properties"]["timeseries"][9]["data"]["next_1_hours"]["summary"]["symbol_code"] = "snow"
        return httpx.Response(200, json=body)

    network(respond)
    result = weather.forecast("长春今天晚上有没有雨夹雪")
    assert "逐时预报有雨、雪" in result.answer and "没有直接标出雨夹雪" in result.answer


def test_retraction_before_or_after_download(network):
    """查询中撤回也要阻止后续来源和播报。"""
    calls = network(lambda req: httpx.Response(200, json=_met(req)))
    query = "北京今天晚上有没有雨夹雪"
    assert weather.forecast(query, should_stop=lambda: True).status == "no_answer" and not calls
    assert weather.forecast(query, should_stop=lambda: bool(calls)).status == "no_answer"
    assert len(calls) == 1


def test_unusable_or_missing_measurements(network, monkeypatch):
    """缺失数据、混入其他城市或重复小时一律不能给出明确的错误结论。"""
    network(lambda req: httpx.Response(200, json=_samples(req)))
    query = "南京明天上午和下午哪个时段降水概率更低"
    original = data.collect
    for bad in ("missing", "duplicate", "city"):
        async def defect(*args):
            """替换一列或一行，保留原先的验证路径。"""
            report, = await original(*args)
            rows = list(report.samples)
            t, row = rows[1]
            if bad == "missing":
                rows[1] = t, row._replace(chance=None)
            elif bad == "duplicate":
                rows[1] = rows[0]
            else:
                return (replace(report, city=weather._CITIES["苏州"]),)
            return (replace(report, samples=tuple(rows)),)

        monkeypatch.setattr(data, "collect", defect)
        result = weather.forecast(query)
        if bad == "missing":
            assert "上午预报不完整" in result.answer and "下午80%" in result.answer and "低45" not in result.answer
        else:
            assert result.status != "completed"
