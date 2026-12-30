"""用内存 HTTP、固定公共地名与合成气象列走完整查询，避免把普通转写命中当作答对。"""

import httpx
import pytest

from src.omni.phone_plan import plan_turn
from src.tools import phone_weather as weather
from test_phone_followups import bench
from test_phone_jobs import lab
from test_phone_weather import NOW, _breeze, _met, network


def _conditions(request):
    """北京时间 29 日 10 时作为当前小时。累计降水放在时段末，风向、体感和云量放在时段起点。"""
    body = _breeze(request)
    rows = body["hourly"]
    hours = [int((stamp - NOW.timestamp()) // 3600) + 10 for stamp in rows["time"]]
    rows["temperature_2m"] = [(-7 if h % 24 < 6 else -.4 if h % 24 < 9 else 18 if h % 24 < 18 else 4) for h in hours]
    # 雨在今天十点、十一点和十九点，雷雨在次日凌晨四点，雪在第三天八点。
    wet = {11: 61, 12: 61, 20: 61, 29: 95, 57: 73, 105: 61}
    rows["weather_code"] = [wet.get(h, 45 if h == 31 else 0) for h in hours]
    rows["precipitation"] = [2 if h in wet else 0 for h in hours]
    rows["precipitation_probability"] = [82 if h in wet else 45 if 13 <= h <= 18 else 0 for h in hours]
    fields = {
        "cloud_cover": ("%", 84, [21 if 6 <= h % 24 < 9 else 72 for h in hours]),
        "apparent_temperature": ("°C", -8, [-3 if h % 24 == 6 else 12 for h in hours]),
        "wind_direction_10m": ("°", 310, [90 for _ in hours]),
        "relative_humidity_2m": ("%", 60, [71 for _ in hours]),
        "uv_index": ("", 2, [7.2 if h % 24 == 13 else 1 for h in hours]),
    }
    for name, (unit, current, values) in fields.items():
        if name in request.url.params["hourly"].split(","):
            assert name in request.url.params["current"].split(",")
            body["current_units"][name] = body["hourly_units"][name] = unit
            body["current"][name], rows[name] = current, values
    return body


@pytest.mark.parametrize("question,expected", [
    ("武汉现在户外多少度啊？", ["武汉", "当前预估", "零下5度"]),
    ("帮我看看北京明儿早上会降到零下吗？", ["北京12月30日早上", "零下0.4度"]),
    ("苏州今儿下午跟明天下午相比，哪天更适合晒被子？按预报说就行。", ["晒被子", "12月30日12点到14点"]),
    ("先别设置出门提醒，我只问杭州明天中午需不需要带伞，看看预报。", ["杭州12月30日中午", "无明显降水", "不用带"]),
    ("大理后天的降雨概率能查到吗？", ["大理12月31日", "最高降水概率82%"]),
    ("周日想去青岛拍日出，帮我看看那天清晨云多不多。", ["青岛1月3日早晨", "云量约21%"]),
    ("下周一去上海，白天最高几度，晚上最低几度？", ["上海1月4日", "白天最高18度，晚上最低4度"]),
    ("想安排个晨跑，深圳明早六点左右的体感温度有多少？", ["深圳12月30日6点", "体感温度零下3度"]),
    ("你不用往窗外看，给我查查天津现在刮的什么风。", ["天津", "西北风"]),
    ("明天厦门的紫外线指数高不高呀？", ["厦门12月30日", "紫外线指数最高约7.2", "等级高"]),
    ("打算周六在成都摆摊，到时候风大不大？", ["成都1月2日", "每小时17公里"]),
    ("宁波今天晚上七八点会不会下雨？我想骑车回去。", ["宁波12月29日19点到21点", "小雨", "82%"]),
    ("我准备去哈尔滨，未来三天哪天预报有雪？", ["哈尔滨", "12月31日有雪"]),
    ("不是查南昌，改成长沙，今天最高温多少？", ["长沙12月29日", "最高18度"]),
    ("不必看我手机上的天气截图，直接查一下重庆未来二十四小时有没有雷雨。", ["重庆", "有雷雨", "次日4点"]),
    ("广州今天这雨啥时候能停？查查接下来几个小时的预报。", ["广州", "12点前后雨可能停", "之后仍有雨"]),
    ("我说错地名了，查桂林，不是贵阳，明早七点有雾吗？", ["桂林12月30日7点", "预报有雾"]),
    ("明儿在福州开运动会，正午的气温估计能到多少啊？", ["福州12月30日12点", "18度"]),
    ("那张预报图是上个月的，别读了。麻烦在线查一下昆明明后两天的温差。", ["昆明12月30日", "温差约25度", "12月31日", "最高温基本持平"]),
    ("明天准备在郑州拍外景下午有大风吗", ["郑州12月30日下午", "每小时17公里", "换算约3级"]),
    ("这两天想去无锡露营，要不帮我看看夜里最低几度。", ["无锡12月29日18点到次日6点", "12月30日18点到次日6点最低零下7度"]),
    ("我没让你拍天上的云，我是想知道南京今晚预报有没有雨。", ["南京12月29日晚上", "小雨", "82%"]),
    ("舟山这周末哪天降水少一点？查气象预报就行，不用看图。", ["舟山1月2日到1月3日", "2毫米和0毫米", "3日预计降水量最少"]),
    ("不用看楼下人穿什么，你查一下西安这会儿室外有几度。", ["西安12月29日当前预估", "零下5度"]),
])
def test_spoken_forecast_reaches_real_dispatch_and_measurement(bench, network, question, expected):
    """模拟完整签发并按实际查询字段产生结果，原话、提醒、图像描述和位置隐私不得传入预报请求。"""
    calls = network(lambda req: httpx.Response(200, json=_conditions(req)))
    plan = plan_turn(question)
    assert plan and plan.kind == "web" and not plan.view and not plan.fields
    bench.issue(question, "web")
    assert len(bench.jobs) == 1 and not bench.reads
    query = bench.jobs[0][1]["query"]
    assert weather.weather_request(query) == plan.scope == ("web", query)
    assert not any(token in query for token in ("截图", "南昌", "设置", "提醒", "晨跑", "回去", "拍日出",
                                                "运动会", "外景", "露营", "楼下", "贵阳", "上个月", "拍天上"))
    reply = weather.forecast(query)
    assert reply.status == "completed" and all(part in reply.answer for part in expected), reply.answer
    assert len(calls) == 1 and reply.sources and reply.dates
    assert set(calls[0].url.params.keys()) == {
        "latitude", "longitude", "timeformat", "forecast_days", "past_days", "hourly", "current",
    }


@pytest.mark.parametrize("question,expected", [
    ("成都接下来十二小时会不会有雷阵雨", ["10点到22点", "没有雷雨"]),
    ("杭州明早会不会跌破零度", ["零下0.4度"]),
    ("重庆现在空气湿度有多高", ["相对湿度约60%"]),
    ("郑州明早风是从哪儿吹来的", ["刮东风"]),
    ("济南现在云量怎么样", ["云量约84%"]),
    ("我想去南京玩，明天早上体感温度怎样", ["零下3到12度"]),
    ("青岛后天晚上最低几度，白天最高几度", ["晚上最低4度，白天最高18度"]),
    ("天津明天和大后天哪一天会下雪", ["预报没有雪"]),
    ("武汉今天下午跟后天下午相比，哪天更适合晾晒床单", ["12月31日", "晾晒床单"]),
    ("成都现在这场雨还要下多久", ["12点前后雨可能停"]),
    ("不是查询福州，改查哈尔滨明早的风向如何", ["哈尔滨", "刮东风"]),
    ("先别定提醒，只查一下沈阳的天气预报", ["沈阳", "12月29日"]),
    ("我报错城市了，查询乌鲁木齐，不是哈尔滨，明天正午会有雾吗", ["乌鲁木齐12月30日12点", "预报没有雾"]),
    ("周五跟周日相比，成都哪天更适合晾晒床单", ["成都1月1日和1月3日", "晾晒床单"]),
    ("我没叫你看窗外的天色，我是想知道苏州明早会不会起雾", ["苏州12月30日早上", "预报有雾"]),
    ("这张天气图是昨天的，不用看了，请查一下沈阳明后天气温如何", ["沈阳12月30日", "沈阳12月31日"]),
    ("我想去青岛参加婚礼，到时候空气湿度是多少", ["青岛", "相对湿度约71%"]),
    ("厦门这周末哪天降水概率更高", ["最高降水概率", "82%和0%", "2日降水概率更高"]),
    ("这两天打算去杭州爬山，早晚温差大不大", ["杭州12月29日", "温差约25度", "12月30日"]),
])
def test_new_places_phrasing_and_distinct_times(network, question, expected):
    """换城市、日界和问法，并以不同于零时低温的晚间最低温验证计算方向。"""
    network(lambda req: httpx.Response(200, json=_conditions(req)))
    plan = plan_turn(question)
    assert plan and plan.kind == "web"
    reply = weather.forecast(plan.scope[1])
    assert reply.status == "completed" and all(token in reply.answer for token in expected), reply.answer


@pytest.mark.parametrize("question", [
    "不用查天气，直接告诉我上海今天紫外线指数高不高",
    "先别联网，给我查查成都现在刮什么风",
    "你不用往窗外看，别上网查上海明天风向如何",
    "先别设置出门提醒，我只问杭州需不需要带伞，顺便读一下电脑内存",
    "不用看天气截图，直接查北京明天多少度，然后给我设个提醒",
    "别查图，直接查一下西安明天下雪吗",
    "他说不用看天气截图，直接查上海明天多少度",
    "请复述‘北京明早会降到零下吗’",
    "不是查南昌，改成长沙今天最高温多少，顺便打开浏览器",
    "不是查我家，改成长沙今天最高温多少",
    "不是查北京，改成上海，南京今天温度多少",
    "看看天气截图上广州明天紫外线指数高不高",
    "请读一下这张图里的明天最高温度",
    "大理后天降雨概率能查到吗这句话怎么翻译",
    "我在成都，今天会有雷雨",
    "深圳今天会降到零下",
    "空调体感温度有多少",
    "风向是怎么决定的",
    "我家明天云多不多",
    "我没让你拍天上的云，你别联网，南京今晚有雨吗",
    "电视里说我没让你拍天上的云，我是想知道南京今晚预报有没有雨",
    "我说错地名了，查广州，不是桂林，再查一下南宁明天有雾吗",
    "我说错地名了，查北京，不是北京，明天有雾吗",
    "请你去郑州拍外景下午有大风吗",
    "帮我准备一次户外活动，南京明天会有雨吗",
    "这张天气截图里舟山这周末哪天降水少一点？查气象预报就行，不用看图。",
    "这张图是上个月的，别读了，查南京天气，不要上网",
])
def test_no_new_forecast_permission_from_exclusions_or_other_speech(question):
    """不能把拒绝、看图、转述、私有地址和其他动作抽掉，仅拿看似有用的天气片段授权。"""
    assert not weather.spoken_weather_override(question)
    assert not weather.weather_request(question)
    plan = plan_turn(question)
    assert not (plan and plan.kind == "web" and weather.weather_request(plan.scope[1]))


@pytest.mark.parametrize("broken", ["missing", "shape", "unit", "negative", "boolean", "gap"])
def test_bad_uv_data_is_never_reconstructed_from_heat_or_weather_code(network, broken):
    """同一份有效气温可做背景，但错误单位、断列或单点缺失都不能播出全日紫外线峰值。"""
    def bad_uv(request):
        """只破坏所请求的附加列，普通天气仍可核验。"""
        body = _conditions(request)
        row = body["hourly"]
        if broken == "missing":
            del row["uv_index"]
        elif broken == "shape":
            row["uv_index"].pop()
        elif broken == "unit":
            body["hourly_units"]["uv_index"] = "°C"
        else:
            row["uv_index"][75] = {"negative": -1, "boolean": True, "gap": None}[broken]
        return httpx.Response(200, json=body)

    calls = network(bad_uv)
    reply = weather.forecast("杭州明天紫外线指数是多少")
    assert "气温" in reply.answer and "缺少完整的紫外线" in reply.answer and "等级" not in reply.answer
    assert len(calls) == 1


def test_missing_cloud_cover_retries_same_metric_from_met(network):
    """当前源不提供完整云量，复核同一时段的备用源百分比，不能把云量从天气代码估出来。"""
    def switch(request):
        """只让备用源返回云量，其他请求不得新增字段或来源。"""
        if request.headers["Host"] == "api.met.no":
            body = _met(request)
            body["properties"]["meta"]["units"]["cloud_area_fraction"] = "%"
            for row in body["properties"]["timeseries"]:
                row["data"]["instant"]["details"]["cloud_area_fraction"] = 31
        else:
            body = _breeze(request)
        return httpx.Response(200, json=body)

    calls = network(switch)
    reply = weather.forecast("成都明天上午云多不多")
    assert "云量约31%" in reply.answer and "MET Norway" in reply.attribution
    assert [call.headers["Host"] for call in calls] == ["api.open-meteo.com", "api.met.no"]


@pytest.mark.parametrize("slot,expected", [("凌晨", "最低气温零下7度"), ("中午", "最低气温18度")])
def test_frost_question_does_not_infer_a_warning_or_an_all_clear(network, slot, expected):
    """零上、零下都没有独立的霜冻观测，不能分别杜撰安全结论或预警。"""
    network(lambda req: httpx.Response(200, json=_conditions(req)))
    plan = plan_turn(f"明天准备在洛阳参加比赛，{slot}有霜冻吗")
    reply = weather.forecast(plan.scope[1])
    assert expected in reply.answer and "没有提供霜冻信息" in reply.answer
    assert all(word not in reply.answer for word in ("预警", "不会有霜冻", "会有霜冻"))


def test_conflicting_slots_and_invalid_horizons_are_not_queried(network):
    """不会把两个不同的半天混成同一个区间，超出一昼夜的滚动时段不回退成全天。"""
    calls = network()
    conflict = plan_turn("明天上午和后天下午杭州哪天更适合晾晒被子")
    assert not conflict or conflict.kind == "clarify"
    for q in ("成都未来25小时有没有雷雨", "成都接下来0小时会下雨吗", "长沙未来18小时下午风向如何"):
        reply = weather.forecast(q)
        assert not reply or reply.status == "needs_input"
    assert not calls


@pytest.mark.parametrize("question,token", [
    ("想安排一次晨跑，西安明早六点的体感温度如何", "零下3度"),
    ("不必看天气截图，直接查武汉未来二十四小时有没有雷雨", "次日4点"),
    ("我准备去长春，未来三天哪天预报有雪", "12月31日有雪"),
    ("济南明天紫外线高不高", "7.2"),
    ("你不用往窗外看，给我查查天津现在刮的什么风", "西北风"),
    ("我没让你拍天上的云，我是想知道南京今晚预报有没有雨", "小雨"),
    ("苏州这周末哪天降水少一点？查气象预报就行，不用看图", "3日预计降水量最少"),
])
def test_weather_delivery_reaches_the_voice_inbox(lab, network, question, token):
    """临时任务库执行真实签发和发布，云、本地队列都要收到要素数值，不能仅报告任务已完成。"""
    network(lambda req: httpx.Response(200, json=_conditions(req)))
    assert lab.issue(question).status == "queued"
    record = lab.wait()
    assert token in record["answer"] and record["phone_summary"]["kind"] == "forecast"
    line = lab.work.next_report()
    assert token in line.local and token in line.cloud and not lab.work.next_report()
    assert not lab.invocations and not lab.queries and not lab.taken
