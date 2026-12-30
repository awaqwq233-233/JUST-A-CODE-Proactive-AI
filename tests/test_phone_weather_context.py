"""天气语义组合与真实查询链。所有天气行来自固定的本地时钟和内存 HTTP，禁止真实出网。"""

import re

import httpx
import pytest

from src.omni.phone_plan import plan_turn
from src.tools import phone_weather as weather
from test_phone_followups import bench
from test_phone_forecast_language import _conditions
from test_phone_jobs import lab
from test_phone_weather import NOW, network


def _series(request):
    """设置不同的清晨、白天和夜间极值。雾只出现在指定时刻，日出窗口外的能见度故意偏低。"""
    body = _conditions(request)
    rows = body["hourly"]
    params = request.url.params
    midnight = int(NOW.timestamp()) - 10 * 3600
    hours = [(stamp - midnight) // 3600 for stamp in rows["time"]]
    for index, hour in enumerate(hours):
        if hour in (37, 85):
            rows["temperature_2m"][index] = 24
        if hour == 61:
            rows["temperature_2m"][index] = 22
        if hour == 50:
            rows["temperature_2m"][index] = -12
        if hour in (41, 68):
            rows["weather_code"][index] = 45
    if "visibility" in params["hourly"].split(","):
        body["hourly_units"]["visibility"] = body["current_units"]["visibility"] = "m"
        body["current"]["visibility"] = 650
        rows["visibility"] = [{7: 7600, 8: 8300}.get(h % 24, 380) for h in hours]
    if "daily" in params:
        assert params["timezone"] == "Asia/Shanghai" and params["daily"] == "sunrise,sunset"
        days = [midnight + day * 86400 for day in range(-2, int(params["forecast_days"]))]
        body.update(timezone="Asia/Shanghai", daily={
            "time": days, "sunrise": [day + 7 * 3600 + 23 * 60 for day in days],
            "sunset": [day + 17 * 3600 + 52 * 60 for day in days],
        })
        body["daily_units"] = {name: "unixtime" for name in body["daily"]}
    return body


_CASES = (
    ("不用帮我订票，你查一查昆明这周六是不是晴天。", "昆明1月2日", "小雨"),
    ("那句设置提醒撤掉，还是给我报一下贵阳明天的天气就好。", "贵阳12月30日", "雷雨"),
    ("去大连得带厚衣服不？我周五到，想听当天的气温预报。", "大连1月1日", "零下7", "外套"),
    ("苏州这几天哪一天白天气温最高？查一下往后三天吧。", "苏州12月29日到12月31日白天", "12月30日", "24度"),
    ("我们明早从济南出发，日出前后能见度好不好？", "济南12月30日", "日出约7点23分", "能见度约7.6到8.3公里"),
    ("先别看窗户，我要的是武汉今明两天最高温的对比。", "武汉12月29日到12月30日", "18度和24度", "相差6度"),
    ("手机上的雨滴图标我看懂了，我想问厦门接下来两小时会下雨吗？大概几点下？", "厦门12月29日10点到12点", "最早10点前后"),
    ("下午就要到合肥了你查查那边现在的天怎么样", "合肥12月29日当前预估", "零下5度"),
    ("我准备在成都住一晚，帮我查一下今夜的降水概率。", "成都12月29日晚上", "最高降水概率82%"),
    ("下周二想带家里人去南京玩，白天会下雨不？", "南京1月5日白天", "无明显降水"),
    ("我明天下午到北京西站，下火车那阵子有雨吗？", "市区预报", "北京12月30日下午", "无明显降水"),
    ("镜头起雾了，你直接查气象数据，青岛现在风速多少？", "青岛12月29日当前预估", "每小时4公里"),
    ("先不管衣服怎么穿，告诉我兰州明儿早晚差几度。", "兰州12月30日", "零下0.4度", "4度", "相差约4.4度"),
    ("这会儿用不着识别云，帮我查一下天津今晚打不打雷。", "天津12月29日晚上", "预报没有雷雨"),
    ("准备去深圳湾散步，帮我看看今晚海边风有几级。", "市区预报", "深圳12月29日晚上", "最高约每小时17公里", "换算约3级"),
    ("刚才说的上海是中转，真正要查的是杭州，后天有几度？", "杭州12月31日", "22度"),
    ("广州今天傍晚湿度会很高吗？", "广州12月29日傍晚", "相对湿度约71%"),
    ("我在考虑明天去长沙拍夜景，天黑以后会不会起雾？", "长沙12月30日", "日落约17点52分", "预报没有雾"),
    ("别照着我手头这张报纸念，我要重庆今天最新的天气。", "重庆12月29日当前预估", "零下5度"),
    ("我要知道的不是屋里的温度，是哈尔滨此刻室外的体感温度。", "哈尔滨12月29日当前预估", "体感温度零下8度"),
    ("请不要帮我买车票，请查查大连明晨能见度怎么样", "大连12月30日早上", "能见度"),
    ("我计划下周一跟朋友一起去重庆旅行，白天能见度有多少米", "重庆1月4日白天", "能见度"),
    ("先不管穿什么衣服，我想知道沈阳明天早上和晚上气温相差多少度", "沈阳12月30日", "相差约4.4度"),
    ("手机上天气图标我已经看明白了，帮我查苏州明天下午会不会下雪，大约什么时候下", "苏州12月30日下午", "没有明确的下雪时间"),
    ("我和同事去武汉出差，后天日落后有没有雾", "武汉12月31日", "日落约17点52分", "预报有雾", "20点"),
    ("我明天下午到广州南站下车，能问一下那时会不会下雨", "市区预报", "广州12月30日下午", "无明显降水"),
    ("东莞未来三天哪天最低气温最低", "东莞12月29日到12月31日", "12月31日", "零下12度"),
    ("青岛未来四天哪一天白天气温最高", "青岛12月29日到1月1日白天", "12月30日、1月1日", "24度"),
    ("合肥今明两天最低温的比较", "合肥12月29日到12月30日", "最低温相同", "零下7度"),
    ("镜头模糊了，给我查一下南昌现在能见度怎么样", "南昌12月29日当前预估", "650米"),
    ("我明早从郑州出发，问一下日出时分的体感温度有多少", "郑州12月30日", "日出约7点23分", "体感温度12度"),
    ("之前提到的上海是转机，实际要问的是南京，明早能见度有多少", "南京12月30日早上", "能见度"),
    ("到北京需要穿厚衣服吗我周三到，想知道那天的气温", "北京12月30日", "24度", "外套"),
    ("我要问的不是房间里的湿度，而是无锡今晚的空气湿度高不高", "无锡12月29日晚上", "相对湿度约71%"),
    ("我们后天从扬州启程，天亮前后气温有多少度", "扬州12月31日", "日出约7点23分"),
    ("明天准备带孩子去南宁玩，下午有雷雨吗", "南宁12月30日下午", "预报没有雷雨"),
    ("我和朋友下周二去南京玩，日落前后风有几级", "南京1月5日", "日落约17点52分", "3级"),
    ("本周六我们从长春出发，能见度怎么样", "长春1月2日", "能见度约380到8300米"),
    ("我们明天一早从济南出发，气温有几度", "济南12月30日早晨", "0度"),
    ("下周三我准备带孩子去郑州，能见度好不好", "郑州1月6日", "能见度约380到8300米"),
    ("这周六准备去北京西站，能见度怎么样", "市区预报", "北京1月2日", "能见度"),
    ("福州明天和后天哪一天的白天气温最高", "白天", "最高温分别为24度和22度", "30日更高"),
    ("武汉明后两天哪天气温最低", "最低温分别为零下7度和零下12度", "31日更低"),
    ("我准备去宁波需要带厚外套吗，我们周四抵达，想听那天气温预报", "宁波12月31日", "22度", "外套"),
)


@pytest.mark.parametrize("case", _CASES)
@pytest.mark.parametrize("punctuation", [True, False])
def test_context_to_validated_forecast(bench, network, case, punctuation):
    """原句或无标点语音均只签发一项天气查询。具体地点、陪同人、行程与撤销的动作不外传。"""
    question, *expected = case
    if not punctuation:
        question = re.sub("[？！?，。]", "", question)
    calls = network(lambda req: httpx.Response(200, json=_series(req)))
    plan = plan_turn(question)
    assert plan and plan.kind == "web" and not plan.view and not plan.fields
    bench.issue(question, "web")
    assert len(bench.jobs) == 1 and not bench.reads
    query = bench.jobs[0][1]["query"]
    assert weather.weather_request(query) == plan.scope == ("web", query)
    assert not re.search("同事|家里人|朋友|孩子|出发|订票|提醒|火车|海边|站|深圳湾|散步|玩|夜景|住一晚|上海|图标|镜头|报纸", query)
    reply = weather.forecast(query)
    assert reply.status == "completed" and all(part in reply.answer for part in expected), reply.answer
    assert reply.dates and reply.sources and len(calls) == 1
    keys = {"latitude", "longitude", "timeformat", "forecast_days", "past_days", "hourly", "current"}
    if any(word in query for word in ("日出", "日落")):
        keys.update({"daily", "timezone"})
    assert set(calls[0].url.params) == keys


@pytest.mark.parametrize("question", [
    "不要查天气，只告诉我成都今天会不会下雨",
    "先别上网，我想问哈尔滨今晚的湿度高不高",
    "不用帮我订票，不要联网，查一下青岛天气",
    "不用帮我订票，给我查海口明早体感温度，然后约车",
    "不用设置提醒，也别查天气，重庆今天会不会下雨",
    "帮我把正在执行的提醒撤掉，给我报一下贵阳明天的天气",
    "设置提醒撤掉，给我查一下武汉天气",
    "请取消提醒，还是查一下长沙天气",
    "别帮我查图，直接搜济南现在湿度多少",
    "镜头起雾了，打开摄像头查成都雨大吗",
    "拍一下天空，然后查南京白天会不会下雨",
    "请你明天去北京西站下车，会不会下雨",
    "请你和朋友一起去上海拍夜景，日落后有雾吗",
    "帮我去上海买车票，查查明晚的天气",
    "你帮我周六去上海玩，能见度怎么样",
    "请你去海南订酒店，给我报明天天气",
    "我明天去她家玩，有雨吗",
    "我在北京西站旁边的家里，查查明天气温",
    "查一下北京北站门牌号码及明天的天气",
    "我准备去王府井大街十号拍夜景天黑后会不会起雾",
    "我明天在酒店住一晚，晚上的降水概率多少",
    "刚才说的我家是中转，要查的是青岛明天下雨吗",
    "刚才说的北京是中转，真正要查的是北京天黑后有雾吗",
    "手机上的雨滴图标显示厦门接下来两小时会下雨吗",
    "看图，广州今天傍晚湿度会很高吗",
    "请读一下这张报纸上明天深圳湾风有几级",
    "不要照着我手里的报纸念，直接看这张预报图，广州会下雨吗",
    "气象图里边的武汉明晚会不会打雷",
    "镜头拍的是北京西站，上面写的最低温是多少",
    "他说不用订票，帮我查一下昆明天气",
    "他说“我计划去南京，明天有雨吗”",
    "你能复述一下我要问的不是屋里的温度，是广州现在的体感温度吗",
    "报纸上写我明天去杭州，天黑以后会起雾",
    "我明天下午到广州南站，下车的时候会有雨",
    "我们明早从济南出发，日出前后能见度很好",
    "明早郑州会打雷",
    "南京今天能见度很高",
    "广州今天湿度会很高",
    "日出是不是每天都一样",
    "车站能见度怎么测量",
    "杭州天气预报为什么不准",
    "广州最高温是怎么算的",
    "能见度这个词怎么翻译",
    "刚才说的上海是中转，帮我查一下南昌的酒店价格",
    "这几天哪天有雨，查一下哪天天气好，顺便发给小李",
    "不联网帮我看看济南明天的能见度",
    "请你明天下午到广州南站，下车那时会有雨吗",
    "请你和朋友一起去上海拍夜景，日落后会有雾吗",
    "你帮我去郑州，问问当地明天有雾吗",
    "请你明天从北京西站出发，能见度好不好",
])
def test_observations_quotations_and_other_actions_do_not_authorize_forecasts(question):
    """排除明确拒绝、复合动作、他人转述、私有地址、看图、陈述和知识问题。"""
    assert weather.spoken_weather_override(question) == ""
    assert weather.weather_request(question) is None
    plan = plan_turn(question)
    assert not (plan and plan.kind == "web")


@pytest.mark.parametrize("issue", ["missing", "unit", "boolean", "date", "zone", "reversed", "gap", "duplicate"])
def test_bad_solar_data_reports_the_actual_substitute_interval(network, issue):
    """无效日表不能当成当地的日出。备用早晨还包含 6 时的低能见度，与正常窗口明显不同。"""
    def broken(req):
        """保留气象列可验证，只破坏太阳事件所需的一个约束。"""
        body = _series(req)
        if issue == "missing":
            del body["daily"]
        elif issue == "unit":
            body["daily_units"]["sunrise"] = "iso8601"
        elif issue == "zone":
            body["timezone"] = "Europe/London"
        elif issue == "gap":
            body["daily"]["sunset"].pop()
        elif issue == "duplicate":
            body["daily"]["time"][3] = body["daily"]["time"][2]
        else:
            body["daily"]["sunrise"][3] = {"boolean": True, "date": body["daily"]["sunrise"][2],
                                           "reversed": body["daily"]["sunset"][3] + 600}[issue]
        return httpx.Response(200, json=body)

    calls = network(broken)
    answer = weather.forecast("厦门明早日出前后能见度好不好").answer
    assert "日出时间缺测，改报早晨" in answer and "380到8300米" in answer and "7点23" not in answer
    assert len(calls) == 1


@pytest.mark.parametrize("issue", ["unit", "negative", "boolean", "gap", "missing"])
def test_missing_visibility_is_not_guessed_from_fog_or_humidity(network, issue):
    """单位错位、断列与缺测不转换成零公里，也不能凭天气码凑能见度。"""
    def broken(req):
        """只使能见度无效，保留温度和雾的天气码。"""
        body = _series(req)
        rows = body["hourly"]
        if issue == "unit":
            body["hourly_units"]["visibility"] = "km"
        elif issue == "gap":
            rows["visibility"].pop()
        elif issue == "missing":
            del rows["visibility"]
        else:
            index = rows["time"].index(int(NOW.timestamp()) + 21 * 3600)
            rows["visibility"][index] = {"boolean": False, "negative": -7}[issue]
        return httpx.Response(200, json=body)

    calls = network(broken)
    answer = weather.forecast("厦门明早日出前后能见度好不好").answer
    assert "气温" in answer and "缺少完整的能见度" in answer and "公里" not in answer
    assert len(calls) == 1


def test_only_report_confirmed_rain_time_and_the_requested_type(network):
    """下午有较高概率但没有降雨现象；晚上才有雨。不能拿第一个高概率点或雪天作下雨时刻。"""
    network(lambda req: httpx.Response(200, json=_series(req)))
    answer = weather.forecast("银川今天下午会不会下雨，大概几点下").answer
    assert "45%" in answer and "最早" not in answer
    answer = weather.forecast("银川后天早上几点下雨").answer
    assert "雪" in answer and "最早" not in answer


def test_solar_receipt_and_short_followup_keep_the_city(lab, network):
    """用实际调度器与播报回执验证日出任务和后续换日，不准回退通用搜索或对话模型。"""
    network(lambda req: httpx.Response(200, json=_series(req)))
    for count, (query, date) in enumerate((("我们明早从济南出发，日出前后能见度好不好", "30日"),
                                          ("那后天呢", "31日")), 1):
        assert lab.issue(query).status == "queued"
        saved = lab.wait(count=count)
        spoken = lab.work.next_report()
        assert saved["phone_summary"]["kind"] == "forecast"
        assert spoken and spoken.local == spoken.cloud and "济南12月" + date in spoken.local
        assert "日出约7点23分" in spoken.local and "能见度" in spoken.local
    assert not lab.invocations and not lab.queries and not lab.taken
