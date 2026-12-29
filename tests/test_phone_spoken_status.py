"""本机读数与出行口语的离线回归。只走合成传输和内存读数，不调用手机、模型及真实服务。"""

import httpx
import pytest

from src.brain.agent.phone_delivery import public_topic
from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import receipt, valid_cloud_line
from src.tools import phone_status as status, phone_weather as weather
from src.tools.phone_readings import device_context, read_fields
from test_phone_followups import bench
from test_phone_weather import _breeze, network


@pytest.fixture
def measured(monkeypatch, bench):
    """提供受控的机器读数，要求问了剩余时间才读取系统的分钟预估。"""
    estimates = []

    def info(args):
        """所有数字都来自一条可复核的受限证据，并在尾部混入不能签发的文本。"""
        kind = args["info_type"]
        bench.reads.append(kind)
        if args.get("estimate"):
            estimates.append(kind)
        data = {
            "time": "当前时间：2026-12-29 16:43:42（本地时区）",
            "memory": "内存：共 32.0 GiB，估算可用约 13.0 GiB，其中空闲约 8.0 GiB",
            "battery": f"电池电量：{bench.values.charge}%（放电中）" + ("，预计剩余70分钟" if args.get("estimate") else ""),
            "cpu": "本机最近负载未读取",
        }
        return data[kind] + "\n本地私人字段和无关数字 911"

    def uptime():
        """开机时间来自合成状态，不执行 sysctl。"""
        return status.Reading("本机在12月29日14点15分开机，到现在2小时28分钟。", "开机时间 2026-12-29T14:15:00", "completed")

    monkeypatch.setattr(status, "get_system_info", info)
    monkeypatch.setattr(status, "_boot", uptime)
    bench.estimates = estimates
    bench.values.idle = 73.2
    return bench


@pytest.mark.parametrize("question,fields,expected", [
    ("我在做饭，念一下此刻的准确时间，精确到秒。", ["time"], ["16点43分42秒"]),
    ("这会儿星期几，几月几日？", ["time"], ["12月29日", "星期二"]),
    ("麻烦把今天日期和现在的时间报给我。", ["time"], ["12月29日", "星期二", "16点43分"]),
    ("我不方便看屏幕，读一下现在几点了。", ["time"], ["16点43分"]),
    ("麻烦瞅一眼我这台笔记本的电池，还剩多少电", ["battery"], ["百分之63"]),
    ("我这台计算机的可用运存大概还有多少 G？", ["memory"], ["估算可用约13.0G"]),
    ("帮忙读一下这台 Mac 还有多少内存空闲", ["memory"], ["空闲约8.0G"]),
    ("再查一下电脑的处理器正在用到百分之多少。", ["cpu"], ["CPU占用约百分之27"]),
    ("这台电脑现在很卡，CPU占了多少", ["cpu"], ["CPU占用约百分之27"]),
    ("这部 Mac 还有多少电，能撑几个小时", ["battery"], ["百分之63", "1小时10分钟"]),
    ("报个本机数据盘还空着几个 G", ["disk"], ["41G"]),
    ("查看笔记本还剩多少存储空间", ["disk"], ["41G"]),
    ("咱们电脑从上次启动到现在一共运行了多久", ["boot"], ["开机", "2小时28分钟"]),
    ("我这台 Mac 离上次开机已经过去多长时间啦", ["boot"], ["2小时28分钟"]),
    ("处理器占用率，内存还剩多少？", ["cpu", "memory"], ["占用约百分之27", "估算可用约13.0G"]),
    ("先念一下时间，然后看一下 CPU 还有可用内存", ["time", "cpu", "memory"], ["16点43分", "占用约百分之27", "可用约13.0G"]),
    ("告诉我 CPU 空闲多少，内存用了多少，硬盘空间有多少", ["cpu", "memory", "disk"], ["空闲约百分之73", "已占用约24.0G", "41G"]),
    ("电脑电量，开机多久了？", ["battery", "boot"], ["百分之63", "2小时28分钟"]),
    ("电脑电量高于百分之五十吗，处理器占用多少？", ["battery", "cpu"], ["高于百分之50", "CPU占用约百分之27"]),
])
def test_actual_spoken_fields(measured, question, fields, expected):
    """穿过正式签发和读数函数，核对字段次序、数值、云回执和是否越权读了其他东西。"""
    plan = plan_turn(question)
    assert plan and plan.kind == "system" and plan.scope == tuple(fields)
    assert not plan.lookup and not plan.background and device_context(plan.text)
    reply = measured.issue(question)
    assert reply.status == "completed"
    assert all(part in reply.local for part in expected), reply.local
    if len(fields) > 1:
        assert [reply.local.index(part) for part in expected] == sorted(reply.local.index(part) for part in expected)
    assert measured.reads == [f for f in fields if f not in {"disk", "boot"}]
    assert measured.estimates == (["battery"] if "撑" in question else [])
    assert not measured.jobs and "911" not in reply.cloud


@pytest.mark.parametrize("question,threshold,comparison", [
    ("电脑电池够不够四成半", 45, "高于"),
    ("目前还有多少电，是否至少六成半？", 65, "低于"),
    ("这个电脑电池电量有没有达到百分之六十三", 63, "刚好达到"),
    ("再看看本机电池到 85% 了吗？", 85, "低于"),
    ("我的电脑还有一半电吗", 50, "高于"),
    ("你查一下电池电量到百分之百了吗", 100, "低于"),
    ("这台 Mac 的内存占用率超过八成了吗", 80, "低于"),
])
def test_explicit_limit_gets_measurement_and_comparison(measured, question, threshold, comparison):
    """阈值只能修饰与它同一范围的百分比，成数和百分数按数学值比较。"""
    answer = measured.issue(question)
    assert f"百分之{threshold}" in answer.local and comparison in answer.local
    value = 75 if "内存" in question else 63
    assert f"百分之{value}" in answer.local and len(measured.reads) == 1


@pytest.mark.parametrize("idle,expected", [(20.4, "低于"), (20.0, "刚好达到"), (19.6, "高于")])
def test_cpu_comparison_before_rounding(measured, idle, expected):
    """79.6 和 80.4 不能都被读成 80 后比较。"""
    measured.values.idle = idle
    answer = measured.issue("这台机器现在 CPU 使用率有没有超过八成？")
    assert expected in answer.cloud and "百分之80" in answer.cloud
    assert not measured.jobs


def test_comparison_follows_only_a_matching_percentage(measured):
    """可以在刚测过百分比后省略主语，问可用内存后的百分比不擅自换口径。"""
    measured.issue("读一下电脑电量")
    assert "低于百分之70" in measured.issue("那够不够七成？").local
    measured.issue("查一下内存还剩多少")
    assert not measured.work.follows("那够不够七成？")
    measured.issue("内存占用有没有超过八成")
    assert "持平" in measured.issue("再测一下").local


def test_followup_keeps_clock_precision_and_runtime_units(measured):
    """连续补问时间、日期与时长。充电和续航的估计不作百分比变化播报。"""
    assert "42秒" in measured.issue("现在几点几分几秒").local
    assert "42秒" in measured.issue("现在呢").local
    assert "星期二" in measured.issue("那星期几呢").local
    assert "百分之63" in measured.issue("电量呢").local
    assert "高于百分之50" in measured.issue("那有没有超过50%").local
    assert "1小时10分钟" in measured.issue("还能撑几个小时").local
    assert "1小时10分钟" in measured.issue("现在呢").local
    assert measured.estimates == ["battery", "battery"]


@pytest.mark.parametrize("text", [
    "三天后告诉我本机现在的电量", "等我出发以后再读时间", "查的不是电脑电量", "我没有让你报时",
    "小许，帮我读一下系统盘可用空间", "新闻主播说今天大连风力几级", "这台手机开机多久了",
    "这台电脑的数据盘还剩三十 G", "我朋友说那台笔记本电量够不够三成", "电量只剩百分之十七",
    "为什么 CPU 占用会过高", "帮我看看同事的电脑内存", "我腾不出手，替我告诉小陈现在几点",
    "天气应用显示海口要降温", "我昨天在青岛，老板问今天会下雨吗", "别查了，明晚我不出门",
    "要是我们去北京，帮忙查查会不会下雪", "看看照片上的内存条和电池", "报个时间这句话用英语怎么说",
    "以后你每天早上告诉我今天的天气", "请复述查一下现在电脑电量", "我的空间还剩几 G",
    "这台 Mac 电池电量有没有超过十一成", "CPU 占用率是 3.5% 吗",
    "我没叫你念出现在的日期", "你听到有人说去成都查一下那边的天气了吗", "现在不必读取时间",
    "我今天没说过要看苏州天气", "我不想知道本机电池还剩多少", "接下来说的不是任务",
])
def test_background_and_reports_do_not_authorize_reads_or_search(text):
    """指令看起来相似时仍应坚持主语、时间、否认和转述边界。"""
    plan = plan_turn(text)
    assert plan is None or plan.kind == "clarify", (text, plan and plan.scope)


@pytest.mark.parametrize("text", [
    "查电脑电量和关闭电源", "你看下天气并且把网址念给我", "查内存还剩多少然后启动应用",
    "电脑电量和我的银行卡余额", "剩余运行内存和我朋友的电脑配置", "读一下本机 CPU，打开邮箱",
    "这台笔记本电量和手机还有几格电", "帮我测内存，明天南京天气如何", "上网查时间和我的电脑剩余空间",
])
def test_never_lower_a_compound_action_to_one_local_read(text):
    """无权决定复合请求中的其它动作，尤其不能单签本机子句来假装全部完成。"""
    assert not read_fields(text.lower().replace(" ", ""))


@pytest.mark.parametrize("text", [
    "电脑 CPU 和南宁的天气", "看看成都风力预报，然后看看电脑内存", "开机多久了，再上网搜跑步注意事项",
    "电脑电量剩多少，沈阳周末会不会下雪", "查一下电脑时间再上网搜索今天的新闻", "电量还有多少和南京气温",
])
def test_web_terms_cannot_contain_local_meter(text):
    """即便单独的地点可以联网，合并后的原话仍不能携带本机问题交给搜索站。"""
    assert device_context(text) and not public_topic(text)
    plan = plan_turn("查查" + text)
    if plan and plan.lookup:
        assert plan.kind != "web" or public_topic(plan.scope[1])
        assert text not in plan.scope


@pytest.mark.parametrize("text", [
    "重庆和武汉的气温", "上海和南京的天气预报", "笔记本 CPU 和内存的工作原理",
    "科技产品防雨和防水等级的区别", "数据盘和启动盘的区别", "东京现在几点和当地天气",
])
def test_non_personal_public_question_still_researchable(text):
    """天气比较和普通科普问题不会因为碰巧含有硬件词汇而被私有化。"""
    assert public_topic(text) and not device_context(text)


@pytest.mark.parametrize("question,period,words", [
    ("想听听明晚去长春散步会不会遇上下雨", "晚上", ["长春", "小雨", "18点", "1.5毫米"]),
    ("请你看看明天傍晚厦门的风速预报", "傍晚", ["厦门", "每小时17公里", "3级"]),
    ("说一下天津明天的最低气温", "", ["天津", "最低10度"]),
    ("你帮我查下周四长沙的最高气温", "", ["长沙", "1月7日", "最高13度"]),
    ("明天下午得去南京出差，麻烦你看看那边冷不冷", "下午", ["南京", "14度", "外套"]),
    ("下礼拜二飞北京开会，查查那里的天气", "", ["北京", "1月5日", "晴"]),
    ("我后天要去无锡，想问一下那边儿的气温", "", ["无锡", "12月31日", "8到12度"]),
    ("上海今天晚点儿还会不会下雨，能帮我查一下吗", "10点到24点", ["上海", "无明显降水"]),
    ("沈阳今天后半天还会不会下雪", "12点到24点", ["沈阳", "无明显降水"]),
    ("我想听听明天苏州白天的预报，给我播报一下", "白天", ["苏州", "10到14度"]),
])
def test_travel_date_place_and_measurement(network, question, period, words):
    """两层分别确认理解和实际预报，无公开网页兜底、时区错置及无关地址拼接。"""
    calls = network(lambda req: httpx.Response(200, json=_breeze(req)))
    plan = plan_turn(question)
    assert plan and plan.kind == "web" and weather.weather_request(plan.text) == plan.scope
    result = weather.forecast(plan.text)
    assert result and result.status == "completed" and len(calls) == 1
    assert all(part in result.answer for part in words) and period in result.answer, result.answer
    assert all(period in day for day in result.dates)
    line = receipt(result.status, result.answer, public=True)
    assert valid_cloud_line(line.cloud) and line.cloud == line.local == result.answer
    assert words[0] not in str(calls[0].url)
