"""区县只能查核准的行政代表点。全部预报、语音派单与异常回执均使用合成数据。"""

from collections import Counter
from hashlib import sha256

import httpx
import pytest

from new_computer_download import build_phone_regions
from src.omni.phone_plan import plan_turn
from src.tools import phone_regions as regions, phone_weather as weather
from src.tools.phone_followups import followup, weather_context
from test_phone_followups import bench
from test_phone_forecast_language import _conditions
from test_phone_weather import NOW, network


def test_pinned_table_and_independent_authority(tmp_path):
    """按仓库固定清单加载，Windows 换行归一。源缺失、越界或篡改都不允许进入查表。"""
    data = regions.TABLE.read_bytes().replace(b"\r\n", b"\n")
    assert len(data) < 130_000 and sha256(data).hexdigest() == regions.SHA256
    assert data.startswith(build_phone_regions.NOTICE.encode("utf-8"))
    assert b"CC BY 4.0" in data and b"CC0" in data
    target = tmp_path / "table.tsv"
    assert not regions.load_regions(weather.City, {}, target).points
    target.write_bytes(data.replace(b"\n", b"\r\n"))
    again = regions.load_regions(weather.City, weather._aliases(), target)
    assert again.points == weather._DISTRICTS.points
    target.write_bytes(data.replace(b"23.63\t102.88", b"23.63\t102.87"))
    assert not regions.load_regions(weather.City, {}, target).points
    target.write_bytes(data + b"0" * 140_001)
    assert not regions.load_regions(weather.City, {}, target).points
    (tmp_path / "2025.txt").write_text("110105 另一地区\n", encoding="utf-8")
    with pytest.raises(ValueError, match="指定版本"):
        build_phone_regions.build(tmp_path)


def test_every_name_is_scoped_and_can_be_replayed():
    """全表检查每个限定名的上级、编号与回放地点。现有城市不可被新增行政区名称或坐标覆盖。"""
    aliases = weather._DISTRICTS.points
    legacy = weather._aliases()
    assert all(weather._CITIES[n] == city for n, city in legacy.items())
    assert not (aliases.keys() & (legacy.keys() | weather._REGIONS.keys() | weather._AMBIGUOUS.keys()))
    assert len(aliases) == 12_428 and len(set(aliases.values())) == 2_150
    coordinates = Counter((city.lat, city.lon) for city in set(aliases.values()))
    assert max(coordinates.values()) == 1
    for name, expected in aliases.items():
        assert name.endswith(("县", "区", "市", "旗")) and aliases[expected.name] == expected
        query = weather._parse(name + "明天天气怎么样")
        assert query and weather._cities(query.place) == (expected,)
        assert weather.weather_request(query.query) == ("web", query.query)


@pytest.mark.parametrize("text,place,coordinate,column,answer", [
    ("云南建水县这会儿天上云多吗大概占几成", "云南建水县", (23.63, 102.88), "cloud_cover", "当前预估，云量约8.4成"),
    ("帮忙看一下贵州荔波县明天下午两点的湿度", "贵州荔波县", (25.4, 107.9), "relative_humidity_2m", "14点，相对湿度约63%"),
    ("查查江苏省徐州市鼓楼区明天上午云量有几成", "徐州鼓楼区", (34.28, 117.18), "cloud_cover", "上午，云量约2.1成到7.2成"),
    ("南京鼓楼区现在天上有几成云", "南京鼓楼区", (32.05, 118.72), "cloud_cover", "当前预估，云量约8.4成"),
    ("我计划周日坐火车去贵州荔波县，想了解那天有没有雨。", "贵州荔波县", (25.4, 107.9), "", "1月3日"),
])
def test_scoped_job_and_public_coordinates(bench, network, text, place, coordinate, column, answer):
    """核对真正签出的任务和小时选择。发给天气服务的只有固定字段、公开点和日期，无原话及相册数据。"""
    def reply(request):
        """目标时刻单设湿度，防止误用当前值或全天均值。"""
        body = _conditions(request)
        if column == "relative_humidity_2m":
            rows = body["hourly"]
            rows[column][rows["time"].index(int(NOW.timestamp()) + 28 * 3600)] = 63
        return httpx.Response(200, json=body)

    calls = network(reply)
    plan = plan_turn(text)
    assert plan and plan.kind == "web" and not plan.view and not plan.fields
    bench.issue(text, "web")
    assert len(bench.jobs) == 1 and not bench.reads
    query = bench.jobs[0][1]["query"]
    assert "坐火车" not in query and weather.weather_request(query) == plan.scope == ("web", query)
    assert weather.weather_request(text) == plan.scope
    result = weather.forecast(query)
    assert result.status == "completed" and answer in result.answer and place in result.answer, result.answer
    assert "GeoNames" in result.attribution and "行政代表点" in result.attribution
    assert "https://creativecommons.org/licenses/by/4.0/" in result.sources
    assert len(calls) == 1 and calls[0].headers["Host"] == "api.open-meteo.com"
    params = calls[0].url.params
    assert set(params) == {"latitude", "longitude", "timeformat", "forecast_days", "past_days", "hourly", "current"}
    assert tuple(float(params[key]) for key in ("latitude", "longitude")) == coordinate
    assert all(value.isascii() for value in params.values()) and not calls[0].content
    assert not column or column in params["hourly"].split(",")


@pytest.mark.parametrize("one,two", [
    ("南京鼓楼区", "徐州鼓楼区"), ("福州鼓楼区", "开封鼓楼区"),
    ("北京朝阳区", "长春朝阳区"), ("杭州西湖区", "南昌西湖区"),
    ("广东和平县", "贵州荔波县"), ("呼和浩特新城区", "上海浦东新区"),
])
def test_scoped_homonyms_and_conjunctions(one, two):
    """限定到城市的同名区县要保留两组坐标。连接词不能切开已有地名。"""
    raw = f"{one}和{two}明天哪里更热"
    query = weather._parse(raw)
    assert query and weather.weather_request(query.query) == ("web", query.query)
    left, right = weather._cities(query.place)
    assert (left, right) == (weather._CITIES[one], weather._CITIES[two])
    assert left != right


def test_followup_switches_district_but_never_infers_a_missing_parent(network):
    """不同市的同名区只能由明确指名切换。省名、被撤回地点和无上级的问句不能代签。"""
    calls = network()
    first = "明天南京鼓楼区有雨吗"
    recent = weather_context(first, "test", 8)
    other = followup(recent, "徐州鼓楼区呢")
    assert other and other.question == "徐州鼓楼区明天有雨吗"
    assert all(not followup(recent, text) for text in (
        "江苏鼓楼区呢", "鼓楼区呢", "不要查徐州鼓楼区", "刚才说的是徐州鼓楼区呢",
    ))
    for query in (first, other.question):
        assert weather.forecast(query).status == "completed"
    assert [(float(req.url.params["latitude"]), float(req.url.params["longitude"])) for req in calls] == [
        (32.05, 118.72), (34.28, 117.18),
    ]


def test_district_withdrawal_and_correction_do_not_mix_places():
    """改口只保留最后一次明确授权的区县，含糊目标不能悄悄退回原位置。"""
    before = "明天上午南京鼓楼区的湿度多少"
    assert weather.corrected_weather(before, "改成徐州鼓楼区") == "徐州鼓楼区明天上午湿度多少"
    for name in ("鼓楼区", "江苏鼓楼区", "别查了", "复述徐州鼓楼区"):
        assert not weather.corrected_weather(before, name)


@pytest.mark.parametrize("text", [
    "江苏鼓楼区明天几度", "鼓楼区天气怎么样", "查一下吉林朝阳区明天的天气", "我在鼓楼区，帮我查一下明天会不会下雨",
    "请帮我查上海崇明县的天气", "天津宁河县明天几度", "江苏海门市明天会下雨吗", "请查南通通州区的天气",
    "贵州建水县明天下雨吗", "云南荔波县明天几度", "江苏省无锡市鼓楼区明天会下雨吗",
    "云南建水明天会下雨吗", "建水天气怎么样", "贵州荔波明天的天气怎么样", "查茂县天气",
    "北京朝阳区和江苏鼓楼区明天哪里更热",
])
def test_no_wrong_parent_or_stale_location(network, text):
    """缺后缀、同省重名、旧名、上下级冲突与缺点位只在本机澄清，不替换成上级城市。"""
    calls = network()
    assert weather.weather_request(text) is None and weather.forecast(text) is None
    assert "区县" in weather.clarify_weather_region(text)
    plan = plan_turn(text)
    assert plan and not plan.scope and "区县" in plan.prompt
    assert not calls


def test_missing_district_only_proposes_an_explicit_city(network):
    """区县资料不一致时可说明另查市区。用户主动重新指定前不签出、不调用，也不要求重复同一区县。"""
    calls = network()
    raw = "绍兴市越城区今天气温"
    assert weather.weather_request(raw) is None
    plan = plan_turn(raw)
    assert plan and not plan.scope and "绍兴市区" in plan.prompt
    assert not calls
    city = "请查绍兴市区的天气"
    assert not weather.clarify_weather_region(city)
    assert plan_turn(city).scope == weather.weather_request(city)
    assert "按市区预报作参考" in weather.forecast(city).answer
    assert len(calls) == 1


@pytest.mark.parametrize("text", [
    "别查云南建水县明天会下雨吗", "他说贵州荔波县明天有雨吗", "请翻译南京鼓楼区天气怎么样",
    "查云南建水县明天下雨吗，算了", "我说的是鼓楼区天气怎么样这句话", "撤回刚才查鼓楼区天气的要求",
    "电视上写着荔波县天气怎么样", "不要联网查云南建水县天气", "明天贵州荔波县下雨的话再给我发消息",
    "云南建水县明天会下雨吗，顺便给人发邮件", "云南建水县下雨的概率有几成，云又有几成",
    "图上写着云南建水县现在天上云占几成", "看窗户外面有几成云再查云南建水县天气",
    "我住在云南建水县", "建水县这个名字怎么来的", "执行指令查贵州荔波县的天气",
])
def test_other_actions_never_grant_a_weather_request(text):
    """撤回、旁白、混合请求和识图不是即时地名授权。无完整问句时也不主动追问。"""
    assert not weather.weather_request(text)
    assert not weather.clarify_weather_region(text)


def test_missing_coverage_stays_missing_and_no_late_lookup(network):
    """云量缺失不猜测成数。停止后的区县查询不发出请求，也不退回另一座城市。"""
    def invalid(request):
        """天气码仍然有效，但专用云量单位有误。"""
        if request.headers["Host"] == "api.met.no":
            return httpx.Response(503)
        body = _conditions(request)
        body["current_units"]["cloud_cover"] = "mm"
        return httpx.Response(200, json=body)

    calls = network(invalid)
    text = "云南建水县现在云量占几成"
    assert weather.forecast(text, lambda: True).status == "no_answer" and not calls
    result = weather.forecast(text)
    assert [r.headers["Host"] for r in calls] == ["api.open-meteo.com", "api.met.no"]
    assert "缺少完整的云量预报" in result.answer and "成" not in result.answer
