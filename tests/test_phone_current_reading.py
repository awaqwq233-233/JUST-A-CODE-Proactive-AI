"""长口语本机读数。只用合成状态，禁止额外采集、改动设置或访问网络。"""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.brain.agent.phone_delivery import public_topic
from src.omni.phone_plan import plan_turn
from src.tools import phone_status as status
from src.tools.phone_current_reading import current_reading
from src.tools.phone_readings import device_context, read_fields
from test_phone_followups import bench
from test_phone_weather import network


@pytest.mark.parametrize("context", ["", "我正在剪片，", "我这会儿马上要出差"])
@pytest.mark.parametrize("utterance, fields, standard", [
    ("这台电脑的可用内存还有多少", ("memory",), "可用内存"),
    ("读一下我这台笔记本的系统版本号", ("os_version",), "系统版本"),
    ("本机现在CPU和内存分别占了多少", ("cpu", "memory"), "CPU占用率和内存占用情况"),
    ("报一下这台电脑内存占用率和处理器空闲率", ("memory", "cpu"), "内存占用率和CPU空闲率"),
    ("我想确认这部Mac启动盘还剩几吉空间", ("disk",), "系统盘可用空间"),
    ("本机眼下电量是不是低于两成半", ("battery",), "电量是否低于百分之25"),
    ("我想听一下笔记本当前是适配器供电还是电池供电", ("battery",), "接着电源吗"),
    ("还有几成电我说的是这台电脑", ("battery",), "电量"),
    ("本机开机到现在有多少小时", ("boot",), "开机到现在有多少小时"),
    ("本机的无线网络连上了没有", ("wifi",), "已连接WiFi吗"),
    ("请读一下这台电脑的逻辑核心数", ("cpu_cores",), "处理器逻辑核心数"),
])
def test_current_measurement_retains_operand(context, utterance, fields, standard):
    """背景、位置与标点变化均不改变请求的读数、顺序和量纲。提议不能擅自增加字段。"""
    text = context + utterance
    hint = SimpleNamespace(source=text, topic="weather", fields=("time", "process_memory"))
    expected = ("查一下本机" + standard, fields)
    assert current_reading(text, hint) == current_reading(text.replace("，", "")) == expected
    assert read_fields(expected[0]) == fields
    assert current_reading(text, SimpleNamespace(source="上一问")) is None


@pytest.mark.parametrize("phrase", [
    "念一下这句话", "这是一个范例", "我在演讲这句台词是", "我上次问的是", "用户刚才说",
    "同事叫我", "这台手机上写着", "明天出门的时候", "先重启电脑", "帮我关机再",
    "我正在开会按剧本", "写个程序", "我不想让你", "不需要你", "给我发张屏幕截图再",
    "压缩电脑上的文件再", "整理电脑桌面", "检查电脑安全性", "更新系统软件",
    "别人留下的备注是", "我念的是", "我身后的机器", "办公室里展示的电脑",
])
@pytest.mark.parametrize("utterance", ["查一下本机数据盘可用空间", "看看笔记本现在还有几成电", "本机处理器忙不忙"])
def test_reported_speech_and_controls_are_not_background(phrase, utterance):
    """不允许丢弃转述、否定或另一个命令，只保留尾部的本机问句。"""
    text = phrase + utterance
    assert current_reading(text, SimpleNamespace(source=text, topic="system")) is None


@pytest.mark.parametrize("text", [
    "这台电脑现在几成电，算了", "电脑电量多少还是不算了", "查本机音量再调到五成",
    "我只想知道本机电池健康度，哦先别念了", "报一下本机内存占用率和电脑登录账号",
    "哪个程序最耗内存，电脑硬盘还剩多少", "在运行的应用是什么，电脑电池还剩多少",
    "本机的WiFi叫什么名称", "电脑目前连着哪个无线网", "请你笔记本连上无线网吗",
    "我眼前这台电脑的硬盘一共有多大", "本机的电池健康度是什么意思", "什么是本机CPU占用率",
    "这台笔记本能不能连续运行六个小时", "电脑还要多久开机", "本机开机需要多少分钟",
    "这台机器数据盘剩余空间是否超过1.5GB", "电脑系统盘可用空间超过十九，三GB吗",
    "查一下本机系统盘可用空间是否超过6 2 GB", "电脑处理器物理核心和逻辑核心数分别是多少",
    "本机系统盘还有十五小时吗", "查一下电脑内存是否够放一个四十G的文件", "查本机电量是否",
    "查看移动盘，算了，告诉我本机电量", "本机系统盘是不是超过五成还是低于三成",
])
def test_ambiguous_scope_action_or_threshold_never_reads(text):
    """拒绝其他主机、将来状态、取消、错误单位和被标点破坏的数字。"""
    assert current_reading(text) is None


def test_exclude_an_external_disk_only_with_explicit_request():
    """排除其他卷不能撤销后面的明确请求，也不能掩盖用户随后撤回的意图。"""
    utterance = "我新接的外置盘不算了，先查这台电脑的硬盘用了几成"
    assert current_reading(utterance) == ("查一下本机数据盘已用比例", ("disk",))
    assert current_reading(utterance + "，还是算了") is None


@pytest.mark.parametrize("text", [
    "替我查查后台各进程名字和所有路径", "后台程序的清单", "读出全部后台进程",
    "查一下前台各个应用的命令行", "正在运行的应用有哪些", "所有进程的启动参数",
])
def test_process_details_are_neither_read_nor_searched(text):
    """进程名、路径和列表不签发系统读取，也不能被当作普通互联网搜索。"""
    plan = plan_turn(text)
    assert not plan or plan.kind == "clarify"
    assert device_context(text) and not public_topic(text)
    assert public_topic("后台进程的工作原理")


@pytest.mark.parametrize("text", [
    "如何读取这台电脑的可用内存", "我想知道如何查一下这部笔记本的CPU空闲率",
    "如何帮我看看本机电量", "电脑电量如何核对一下",
])
def test_question_about_procedure_does_not_authorize_sampling(text):
    """询问操作方法不能自动读设备。问指标如何仍是当下的读数问题。"""
    assert current_reading(text) is None and not read_fields(text)
    plan = plan_turn(text)
    assert not plan or plan.kind != "system"
    direct = plan_turn("我正在开会请告诉我本机处理器的读数如何")
    assert direct.kind == "system" and direct.scope == ("cpu",)


@pytest.mark.parametrize("volume, startup", [("数据盘", False), ("启动盘", True)])
@pytest.mark.parametrize("size, expected", [
    ("19GB", 19 * 1000**3), ("19GiB", 19 * 1024**3), ("十九吉", 19 * 1024**3), ("37MB", 37 * 1000**2),
])
@pytest.mark.parametrize("delta, result", [(-1, "低于"), (0, "正好等于"), (1, "高于")])
def test_disk_limit_matches_exact_byte_count(monkeypatch, volume, startup, size, expected, delta, result):
    """比较只用未取整的字节。可用空间不含保留空间，也不是总量减去已用量。"""
    raw = f"磁盘字节数 {expected * 2} 120 {expected + delta}"
    probe = Mock(return_value=status.Reading("未授权的设备名", raw, "completed"))
    monkeypatch.setattr(status, "_disk", probe)
    query, fields = current_reading(f"我在腾地方，这台机器{volume}可用空间比{size}大不大")
    assert fields == read_fields(query) == ("disk",)
    reply = status.read_requested(fields, query)
    assert reply.status == "completed" and result in reply.answer and "未授权" not in reply.answer
    assert ("系统数据卷" if startup else "本机数据盘") in reply.answer
    probe.assert_called_once_with(**({"startup": True} if startup else {}))


@pytest.mark.parametrize("delta, expected", [
    (timedelta(hours=5, minutes=45), "UTC加5小时45分钟"), (-timedelta(hours=3, minutes=30), "UTC减3小时30分钟"),
    (timedelta(), "UTC"), (None, ""), (timedelta(hours=16), ""), (timedelta(seconds=1), ""),
])
def test_time_zone_never_returns_location(monkeypatch, delta, expected):
    """时区限于当前 UTC 偏移，不读取系统其他具体值，不用零代替缺失值。"""
    clock = Mock()
    clock.now.return_value.astimezone.return_value.utcoffset.return_value = delta
    monkeypatch.setattr(status, "datetime", clock)
    monkeypatch.setattr(status, "get_system_info", Mock(side_effect=AssertionError))
    query, fields = current_reading("要开会了电脑目前的时区是什么")
    assert read_fields(query) == fields == ("time",)
    reply = status.read_requested(fields, query)
    assert reply.status == ("completed" if expected else "no_answer")
    assert expected in reply.answer if expected else not reply.evidence
    with pytest.raises(ValueError):
        status.read_requested(("disk",), query)


@pytest.mark.parametrize("utterance, date, ordered_clock", [
    ("我手边的钟有些慢了，报一下本机的年月日和礼拜几。", "2027年3月6日", False),
    ("我正开会呢，请报下本机今天星期几几点几分。", "3月6日", True),
    ("我正在开会请报下本机今天日期和时间", "3月6日", True),
])
def test_requested_calendar_includes_day_of_week(monkeypatch, utterance, date, ordered_clock):
    """日历保持星期和指定的年份。只有明确问时刻时，才一起回答当前时间。"""
    monkeypatch.setattr(status, "get_system_info", lambda _options: "当前时间：2027-03-06 11:21:41")
    monkeypatch.setattr(status, "_load_snapshot", lambda _field: "")
    query, fields = current_reading(utterance)
    answer = status.read_requested(fields, query).answer
    assert date in answer and "星期六" in answer and ("11点21分" in answer) == ordered_clock


@pytest.mark.parametrize("snapshot, ok", [("CPU usage: 62.5% idle", True), ("CPU usage: 123% idle", False), ("", False)])
def test_both_cpu_percentages_require_one_valid_sample(monkeypatch, snapshot, ok):
    """同一秒采样只读一次。无占用率时不拿负载代替，不把双值问题登记成单一空闲率。"""
    sample = Mock(return_value=snapshot)
    monkeypatch.setattr(status, "_load_snapshot", sample)
    monkeypatch.setattr(status, "get_system_info", lambda _options: "最近 1/5/15 分钟负载：3.4/2.5/1.1")
    query, fields = current_reading("我正在渲染帮我报一下本机CPU当前忙了几成空闲几成")
    assert read_fields(query) == fields == ("cpu",)
    reply = status.read_requested(fields, query)
    assert reply.status == ("completed" if ok else "partial")
    assert ("占用约百分之37.5，空闲约百分之62.5" in reply.answer) == ok
    assert status.sample("cpu", query, reply) is None
    sample.assert_called_once_with("cpu")


@pytest.mark.parametrize("utterance, fields, tokens", [
    ("查一下本机当前时区。", [], ["UTC加8小时"]),
    ("我马上要开会了，直接报下这台机器采用的是哪个时区", [], ["UTC加8小时"]),
    ("查一下本机 CPU 占用率和空闲率！", ["cpu"], ["占用约百分之95", "空闲约百分之5"]),
    ("查一下本机数据盘可用空间是否超过４１ GiB？", [], ["正好等于41GIB"]),
    ("外接盘不算了，请读一下这台机器数据盘目前还有几吉可用。", [], ["41G"]),
    ("我正在渲染帮我报一下本机CPU当前忙了几成空闲几成", ["cpu"], ["百分之95", "百分之5"]),
    ("我正剪片呢，我想核实一下本机CPU空闲率和内存可用量", ["cpu", "memory"], ["空闲约百分之5", "估算可用约11.0G"]),
])
def test_actual_receipt_after_voice_normalization(bench, monkeypatch, utterance, fields, tokens):
    """端到端走正式计划、一次领取与双端可播回执。原问末尾的语音标点不能改变采样口径。"""
    clock = Mock()
    clock.now.return_value.astimezone.return_value.utcoffset.return_value = timedelta(hours=8)
    monkeypatch.setattr(status, "datetime", clock)
    response = bench.issue(utterance)
    assert response.status == "completed" and not bench.jobs and bench.reads == fields
    assert all(token in response.local for token in tokens)


@pytest.mark.parametrize("wall, phrase, expected", [
    ("21:59:59", "按本机时钟，现在是在晚上十点到清晨六点之间吗", "不在22点至次日6点"),
    ("22:00:00", "我这台机器现在是否在22:00至06:00之间", "，在22点至次日6点"),
    ("05:59:59", "本机现在是否处于夜里十点到早上六点这个时段", "，在22点至次日6点"),
    ("06:00:00", "本机当前是否在晚上十点到早上六点之间", "，不在22点至次日6点"),
    ("16:30:00", "电脑当前时间到下午四点半了吗", "，已到16点30分"),
    ("16:29:59", "这台笔记本的时间已经到16:30了吗", "还没到16点30分"),
    ("00:00:00", "本机时间离午夜还有多久", "正好是午夜"),
    ("23:59:42", "按电脑上的钟到午夜还有多久", "离午夜还有18秒"),
    ("22:37:25", "从本机时间看离凌晨两点还有多久", "还有3小时22分钟35秒"),
    ("10:45:00", "本机当前时间离下午一点一刻还有几分钟", "还有150分钟"),
    ("05:00:02", "这台电脑本小时过了几分钟", "还不到一分钟"),
])
def test_wall_clock_rules_use_one_readout(bench, monkeypatch, wall, phrase, expected):
    """跨日窗口左闭右开。到达、距离和小时进度从同一个合成系统时间读取，不注册闹钟。"""
    probe = Mock(return_value="当前时间：2027-01-01 " + wall)
    monkeypatch.setattr(status, "get_system_info", probe)
    reply = bench.issue(phrase)
    assert expected in reply.local and not bench.jobs
    probe.assert_called_once_with({"info_type": "time"})


@pytest.mark.parametrize("utterance, parts", [
    ("本机目前有十个G可用内存吗", ["11.00G", "高于10G"]),
    ("我这台机器可用内存够不够十二个吉", ["11.00G", "低于12G"]),
    ("这台电脑可用内存是否达到11GiB", ["接近11GIB", "分配"]),
    ("本机现在还有11GB可用内存吗", ["11.81GB", "高于11GB"]),
    ("这台电脑处理器和内存的占用率哪个更高", ["CPU占用率更高", "百分之95", "含缓存"]),
    ("本机可用内存和硬盘剩余容量分别多少单位统一用GB", ["11.81GB", "44.02GB"]),
    ("电脑磁盘可用空间和空闲内存分别多少单位用GiB", ["41.00GIB", "4.00GIB"]),
])
def test_multiple_metrics_and_units_round_only_after_comparison(bench, utterance, parts):
    """统一显示单位时不把 GB 当成 GiB。比较内存须区分估算可用量和真正空闲量。"""
    reply = bench.issue(utterance)
    assert reply.status == "completed" and all(p in reply.local for p in parts)
    assert len(bench.reads) == len(set(bench.reads)) and not bench.jobs


def test_pair_without_one_operand_reports_available_part(bench):
    """损失一侧采样时保留能查到的那一项，不分胜负。"""
    bench.values.idle = None
    reply = bench.issue("我电脑CPU占用率比内存占用率高吗")
    assert reply.status == "partial" and "内存占用" in reply.local and "更高" not in reply.local
    assert bench.reads == ["cpu", "memory"]


def test_elapsed_and_percentage_stay_in_their_own_clause(bench, monkeypatch):
    """连续口语没有标点时，后一项 CPU 条件不应覆盖前面的时钟问题。"""
    def reading(options):
        """只返回所选项可见的合成样本。"""
        name = options["info_type"]
        bench.reads.append(name)
        return {"time": "当前时间：2027-01-01 08:09:10", "cpu": ""}[name]

    monkeypatch.setattr(status, "get_system_info", reading)
    reply = bench.issue("按我这台电脑当前这一小时已经过了几分钟CPU占用有没有超过七成")
    assert "9分钟" in reply.local and "高于百分之70" in reply.local
    assert bench.reads == ["time", "cpu"] and not bench.jobs


@pytest.mark.parametrize("phrase", [
    "我只是念一下这台电脑现在电量还有多少", "别说电量，请告诉我现在笔记本内存还有多少",
    "查看本机时间到了下午三点帮我关机", "给这台电脑设置晚上十一点到早上六点的安静时段",
    "本机的可用内存还够不够放十个G的文件", "电脑只要CPU占用率比内存高就关掉程序",
    "本机时钟现在在上午六点到上午六点这个时段吗", "我电脑时钟走到早上十七点半了吗",
    "电脑现在时间到25:00了吗", "本机时间已经到18:61了吗", "本机时间离明天下午四点还有多久",
    "我电脑当前内存和CPU哪个温度更高", "本机内存和磁盘剩余空间都用百分比报给我",
    "清理本地系统盘腾出十个GB", "本机内存如果还剩十个GB就开始剪辑", "让本机连续运行一整天",
    "现在这台机器的时钟走到十点半时提醒我", "我只是念一下这台电脑的CPU和内存哪个占用率高",
])
def test_condition_never_extends_capability(phrase):
    """不为转述、控制、未明确时刻、缺少单位的比较或未来条件安排任何读取。"""
    assert current_reading(phrase) is None
    plan = plan_turn(phrase)
    assert not plan or plan.kind != "system"
