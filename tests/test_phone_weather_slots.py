"""同一气象词表的不同组合，连通签发、实际回执与备用条件。所有天气服务均为内存 HTTP。"""

import re

import httpx
import pytest

from src.omni.phone_plan import plan_turn
from src.omni.phone_semantic import Proposal, bind
from src.tools import phone_weather as weather
from src.tools.phone_weather_slots import parse_slots
from test_phone_followups import bench
from test_phone_jobs import lab
from test_phone_weather import NOW, network
from test_phone_weather_context import _series


_CASES = (
    ("苏州未来七天哪几天是晴的", "苏州12月29日到1月4日", "每天白天过半时段为晴或大部晴"),
    ("厦门今天傍晚风大不大，预报有几级风？", "厦门12月29日傍晚", "每小时17公里", "约3级"),
    ("南京明天早晚温差大吗，给我报下高低温。", "南京12月30日最低零下7度", "最高24度", "相差约4.4度"),
    ("宁波今天下午预计最大风力几级？", "宁波12月29日下午", "逐时风速最高", "约3级"),
    ("大理市这周，不对，就看从今天起五天的天气，给我讲讲。", "大理12月29日到1月2日", "有4天预计有降水"),
    ("我订了后天去天津的票那天天津天气怎么样", "天津12月31日", "中雪"),
    ("今晚上长沙有没有雨啊，帮我看下预报。", "长沙12月29日晚上", "小雨"),
    ("查下昆明现在室外的湿度有多少", "昆明12月29日当前预估", "相对湿度约60%"),
    ("武汉今天最高温能上三十吗", "武汉12月29日最高温18度", "达不到30度"),
    ("重庆未来三天最低温都是几度啊，按天说就好。", "重庆12月29日最低温零下7度", "重庆12月30日最低温零下7度", "重庆12月31日最低温零下12度"),
    ("郑州明天中午前后云多吗，天气预报怎么说？", "郑州12月30日中午", "云量约72%"),
    ("查一下福州后天下午的天气，主要想知道要不要带伞。", "福州12月31日下午", "不用带雨伞"),
    ("给我查下长春接下来三天有没有雪。", "长春12月31日中雪"),
    ("现在广州多少度呀？", "广州12月29日当前预估", "零下5度"),
    ("帮我看看成都明天早上会不会下雨", "成都12月30日早上", "无明显降水"),
    ("过两天去青岛，查一下青岛后天一整天的天气吧。", "青岛12月31日", "中雪"),
    ("拉萨现在外头的体感温度大概多少度？", "拉萨12月29日当前预估", "体感温度零下8度"),
    ("上海那边现在下着雨吗？", "上海12月29日当前预估多云", "预报没有雨"),
    ("我想知道哈尔滨明天最低气温能到零下多少", "哈尔滨12月30日最低温零下7度"),
    ("北京明儿上午刮的是啥风，天气预报里怎么说的？", "北京12月30日上午", "东风"),
    ("乌鲁木齐后半夜会不会下雪我问的是今天夜里", "乌鲁木齐12月30日凌晨", "预报没有雪"),
    ("帮忙对比一下西安今天和明天的最高气温，哪天热？", "西安12月29日到12月30日", "最高温分别为18度和24度", "相差6度"),
    ("给我报一下南宁此刻的天气和气温吧", "南宁12月29日当前预估多云", "零下5度"),
    ("深圳今晚八点左右下雨的概率有多大？", "深圳12月29日20点", "最高降水概率0%"),
    ("这会儿杭州那边是晴天还是阴天啊？", "杭州12月29日当前预估多云"),
    ("想问上海明天最高温能达到二十四度吗", "能达到24度"),
    ("大连明天最高气温能超过二十四度吗", "不会超过24度"),
    ("临沂明天最低温会低于零下七度吗", "不会低于零下7度"),
    ("长春明天最低气温不超过零下七度吗", "不会高于零下7度"),
    ("大连明天中午最低温能到零下多少度", "最低温18度", "没有到零下"),
    ("今天傍晚福州的风速每秒多少米", "每秒4.7米"),
    ("哈尔滨明早预报最大风速每小时几公里", "每小时17公里"),
    ("未来三天厦门每天最高温分别是几度", "厦门12月29日最高温18度", "厦门12月30日最高温24度", "厦门12月31日最高温22度"),
    ("南京未来四天哪几天有雪", "预计12月31日有雪"),
    ("我已经订了后天去北京的高铁票，当天北京有没有雪", "北京12月31日中雪"),
    ("过两天去厦门，帮我看看后天厦门全天有没有雨", "厦门12月31日", "预报没有雨"),
    ("这会儿广州外头是阴天还是多云", "广州12月29日当前预估多云"),
    ("兰州明晚后半夜下雪吗", "兰州12月31日凌晨", "没有雪"),
    ("成都后天午后风力多少级", "成都12月31日下午", "约3级"),
    ("天津明天高低温和温差多少", "温差约31度"),
    ("宁波明天上午云多吗，气象预报里怎么说的", "宁波12月30日上午", "云量约21%到72%"),
    ("昆明这周，不对，改查从今天起三天的天气", "昆明12月31日中雪"),
    ("查一下南宁未来三天每天下雨的概率是多少", "南宁12月29日接下来最高降水概率82%", "南宁12月31日最高降水概率82%"),
    ("帮忙比较一下南昌今天和明天的最高温度哪天更热", "30日更高", "相差6度"),
    ("我想问合肥明早的体感气温有几度", "体感温度零下3到12度"),
    ("我订了明天到重庆的车票，那边下午的天气是什么样", "重庆12月30日下午"),
    ("三亚现在下着雨吗，气象预报怎么说的", "三亚12月29日当前预估多云", "预报没有雨"),
    ("成都明天最低温是零下几度", "最低温零下7度"),
    ("上海今天最高温能到三十度以上吗", "达不到30度"),
    ("合肥明天最低温会不会跌到零下五度以下", "不会高于零下5度"),
    ("贵阳接下来五天的最低气温按天报一下", "贵阳1月2日最低温零下7度"),
    ("想知道太原后天中午预报有几级风", "太原12月31日中午", "约3级"),
    ("我已经订了明天去天津的票，那天天津下午温度会超过二十度吗", "天津12月30日下午最高温24度", "会超过20度"),
    ("天津明天下午气温都会超过二十度吗", "最低温18度", "不会超过20度"),
    ("太原此刻气温低于零下五度吗", "当前预估气温零下5.1度", "会低于零下5度"),
    ("从今天起三天郑州最高温会超过二十度吗", "郑州12月29日最高温18度，不会超过20度", "郑州12月31日最高温22度，会超过20度"),
)


@pytest.mark.parametrize("punctuation", [True, False])
@pytest.mark.parametrize("case", _CASES)
def test_independent_weather_turn_uses_only_verified_public_parameters(bench, network, case, punctuation):
    """普通转写和有同源话题建议的转写产生相同签发，榜单、符号、日界和单位均需真实验算。"""
    question, *expected = case
    if not punctuation:
        question = re.sub(r"[。？！、，]", "", question)
    calls = network(lambda req: httpx.Response(200, json=_series(req)))
    plan = plan_turn(question)
    assert plan and plan.kind == "web" and not plan.view and not plan.fields
    with bind(Proposal(question, "weather", .6, -.3)):
        suggested = plan_turn(question)
        assert suggested and suggested.scope == plan.scope and not suggested.view
        bench.issue(question, "web")
    assert len(bench.jobs) == 1 and not bench.reads
    query = bench.jobs[0][1]["query"]
    assert weather.weather_request(query) == plan.scope == ("web", query)
    assert not re.search("订了|不对|明儿|我问的|票|那天|主要想知道|讲讲|怎么说", query)
    result = weather.forecast(query)
    assert result.status == "completed" and result.dates and result.sources
    assert all(value in result.answer for value in expected), result.answer
    assert len(calls) == 1
    params = calls[0].url.params
    assert set(params) == {"latitude", "longitude", "timeformat", "forecast_days", "past_days", "hourly", "current"}
    city = weather._CITIES[weather._parse(query).place]
    assert (float(params["latitude"]), float(params["longitude"])) == (city.lat, city.lon)


@pytest.mark.parametrize("question", [
    "成都天气预报怎么说",
    "南京天气里的雨英语怎么说",
    "上海天气预报里温度怎么说",
    "上海今天天气用英语怎么说",
    "明天郑州云多吗，天气预报怎么说这句话怎么翻译",
    "图片上杭州未来一周哪几天晴",
    "看着我手机上的图念一下长沙今晚天气",
    "我给你演示一下怎么问广州今天天气",
    "刚才有人问西安今晚下雨吗",
    "不要上网，帮我查大连明天湿度",
    "暂时不需要查天气，我只是想知道北京风向",
    "不用帮我查杭州天气，告诉我杭州明天最高温",
    "不要看图，也不要查天气，福州后天下午需要带伞吗",
    "上海天气怎么样，顺便给我订票",
    "上海地图上的数字是什么",
    "请查天气并读取联系人",
    "北京现在有风",
    "广州下午最高温超过三十",
    "上海今晚应该会下雨",
    "我订了后天去上海的票，当天上海会下雨",
    "我订了后天去上海的票，明天上海最低气温是多少",
    "我订了后天去上海的票，当天北京会下雨吗",
    "去天津的票多少钱",
    "请帮我订明天去上海的票，天气如何",
    "大理市这周，不对，请给我查上海今天的天气",
    "北京今天最高温不对帮我查一下明天的最低温",
    "上海现在最高温最低温多少度",
    "今天天津下午现在天气怎么样",
    "青岛明天下午傍晚风力几级",
    "北京今天温度有几级",
    "上海这周最低温高于六十公里每小时吗",
    "广州风速能上三十度吗",
    "郑州明早湿度是多少度",
    "今天上海的气温超过30米每秒吗",
    "今天成都概率会有几级风",
    "今天南京最高气温达到-100吗",
    "上海这四天哪天比哪天热",
    "南京周末到底要不要带伞，别联网",
    "现在郑州会不会下雨那句别查",
    "我说的明天南京天气预计下雪，不是在问你",
    "明天北京中午气温达到二十八度，天气预报里看到了",
    "只想知道什么是杭州天气",
    "南京最高会有多高",
    "天津最高温会多低",
    "南京最低温会有多高",
    "问的是家里地址附近的天气",
    "我家杭州今天最低温多少度",
    "上海温度是35.6度吗",
    "几级的天气是什么样",
    "风向和云量有什么区别",
    "温度和气温有什么区别",
    "苏州天气预报表示明天下雨",
    "今天上海的晴天是什么意思",
    "南京天气预报里说过深圳天气怎么样",
    "我就想知道手机里面的上海天气，读屏幕就好",
    "看到天津天上的云，你觉得湿度有多少",
    "黄山路线和西安的天气给我查一下",
    "上海今天不管气温了给我查明天的温度",
    "西安最高温至少三十度",
    "北京风力和湿度有多高",
    "重庆未来三天每天的最低温都是预报",
    "今天上海30度，给我讲讲风",
    "我把北京下周天气预报发给你，你看看里面写的什么",
    "明天昆明天气会降雨",
    "广州现在有几级大气污染",
    "南京这周哪几天是阴的，算了不用查",
    "我在查苏州明天天气",
    "店员问我上海明天降水概率多大",
    "上海几级",
    "查北京现在气温或者明天天气",
    "上海那边现在天气我知道了",
    "我想说说北京天气预报",
    "帮我说说什么是天气预报",
    "天气预报中天津升温是不是假的",
    "北京多少度的天气适合睡觉",
    "上海本周，不对，不要查上海天了，就查我家附近的",
    "不用查天气，不对，就问上海天气如何",
    "明天北京正午风向镜头里怎么看",
    "上海气温有多少，记住我们要去",
    "苏州今天温度有多少，帮我看看旁边的电脑",
    "我查过北京天气预报了明天会下雨",
    "给我翻译一下明天北京天气会有多冷",
    "上海-现在气温会超过二十吗",
    "上海最高温能上三十几度吗",
    "杭州从今天起的温度三天多少度",
    "重庆天气气温℃吗",
    "天津现在最高温会超过二十度吗",
])
def test_no_derived_permission_from_topic_label(question):
    """即使建议打满分，否定、转述、视觉、冲突日期、错误量纲和额外动作也没有天气权限。"""
    hint = Proposal(question, "weather", 1., -1.)
    with bind(hint):
        assert not weather.spoken_weather_suggestion(question, hint)
        assert not weather.weather_request(question)
        plan = plan_turn(question)
        assert not (plan and plan.kind == "web" and weather.weather_request(plan.scope[1]))


@pytest.mark.parametrize("question", [
    "南京天气预报里说过深圳天气怎么样",
    "苏州天气预报表示明天下雨",
    "预报上写着武汉明天会下雨吗",
    "手机上的天气图标显示福州明天会下雨吗",
    "这句话用英文怎么说北京明天降雨概率是多少",
    "南京天气预报里怎么说的是英文还是中文",
    "据天气预报我订了后天去天津的票那天天津天气怎么样",
    "播音员问我订了后天去天津的票那天天津天气怎么样",
    "帮我翻译我订了后天去天津的票那天天津天气怎么样",
    "查下昆明现在室外的湿度有多少别去查",
    "给我查下长春接下来三天有没有雪取消吧",
    "查下昆明现在室外的湿度有多少等我说好再查",
    "给我查下长春接下来三天有没有雪我在问路人",
    "查下昆明现在室外的湿度有多少跟你没关系",
    "给我查下长春接下来三天有没有雪这是我屏幕上的题目",
])
def test_reported_forecast_does_not_fall_through_to_a_generic_web_search(question):
    """未经授权的转述、看图和翻译既不进入气象服务，也不会把整句送到通用搜索。"""
    with bind(Proposal(question, "weather", 1., -1.)):
        plan = plan_turn(question)
        assert not (plan and plan.kind == "web")


def test_suggestion_must_match_exact_source_and_replay_the_approved_scope():
    """分类结果仅决定检查顺序，外部建议不能修改调用参数，也不能复用省略号或旧转写。"""
    q = "武汉今天最高温能上三十吗"
    assert not weather.spoken_weather_suggestion(q, Proposal(q + "。", "weather", 1., -1.))
    assert not weather.spoken_weather_suggestion(q, Proposal(q, "ordinary", 1., -1.))
    result = weather.spoken_weather_suggestion(q, Proposal(q, "weather", 1., -1.))
    assert result == "武汉今天最高温至少30度吗"
    assert weather.weather_request(q) == weather.weather_request(result) == ("web", result)
    assert parse_slots(q) == parse_slots(result)


def test_sunny_uses_explicit_majority_of_daylight_samples(network):
    """一天仅半数晴朗、一天过半晴朗、一天仅夜间晴。必须只列出第二天且说明计算口径。"""
    def sky(request):
        """清除降水，白天固定六点至十八点，上午六个晴朗小时不足过半。"""
        body = _series(request)
        rows = body["hourly"]
        for i, t in enumerate(rows["time"]):
            day, hour = divmod(10 + int((t - NOW.timestamp()) // 3600), 24)
            sunny = not 6 <= hour < 18 or hour < {0: 12, 1: 13}.get(day, 6)
            rows["weather_code"][i] = 1 if sunny else 2
            rows["precipitation"][i] = rows["precipitation_probability"][i] = 0
        return httpx.Response(200, json=body)

    network(sky)
    line = weather.forecast("杭州接下来三天哪几天是晴的").answer
    assert "白天过半" in line and line.endswith("有12月30日。"), line


def test_daily_missing_probability_is_not_inferred_from_water(network):
    """降水量有效但概率未提供时，不能从毫米数换算百分比。"""
    def amounts(request):
        """只删除概率列和对应单位。"""
        body = _series(request)
        for key in ("hourly_units", "hourly"):
            body[key].pop("precipitation_probability")
        return httpx.Response(200, json=body)

    network(amounts)
    line = weather.forecast("济南未来三天每天的降水概率有多少").answer
    assert line.count("没有完整的概率预报") == 3 and "%" not in line


def test_high_threshold_and_next_date_replay_as_one_weather_job_each(lab, network):
    """真实临时任务与语音回执只能收到规范问题。换日后复用同一温度和关系，重新取目标日峰值。"""
    network(lambda req: httpx.Response(200, json=_series(req)))
    for count, (q, expected) in enumerate((("青岛今天最高气温会超过二十度吗", "不会超过20度"),
                                           ("明天呢", "会超过20度")), 1):
        assert lab.issue(q).status == "queued"
        done = lab.wait(count=count)
        spoken = lab.work.next_report()
        assert done["phone_summary"]["kind"] == "forecast"
        assert spoken and spoken.local == spoken.cloud and expected in spoken.local
        if count == 2:
            assert "不会超过" not in spoken.local and "24度" in spoken.local
    assert not lab.invocations and not lab.queries and not lab.taken
