"""口头读数、撤回和 macOS 读数边界。硬件及进程响应均为合成数据。"""

import pytest

from src.brain.agent.phone_delivery import public_topic
from src.omni.phone_address import not_addressed
from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import receipt
from src.tools import phone_device as device
from src.tools import phone_status as status
from src.tools import system_info
from src.tools.phone_followups import followup, status_context
from src.tools.phone_readings import DEVICE_FIELDS, corrected_read_fields, device_context, read_fields


@pytest.mark.parametrize("field, text", [
    ("model_id", "这台电脑的机型标识符是什么？"),
    ("model_id", "从本机的硬件信息里查一下型号标识符。"),
    ("model_id", "麻烦读一下本机的 Model Identifier"),
    ("model_id", "查系统信息里的机型标识符，帮我报一下。"),
    ("volume", "帮我查本机默认输出音量的百分比。"),
    ("volume", "我的电脑输出音量开到几成了？"),
    ("volume", "本机扬声器音量现在是百分之几？"),
    ("volume", "这台计算机声音的音量设为多少？"),
    ("volume", "我电脑现在的系统音量有多大？"),
    ("bluetooth", "我电脑的蓝牙现在是不是开启了？"),
    ("bluetooth", "读一下我这台 Mac 的蓝牙开关状态。"),
    ("bluetooth", "你能告诉我笔记本是不是开着蓝牙吗？"),
    ("bluetooth", "电脑上蓝牙关了没有"),
    ("bluetooth", "本机蓝牙打开了吗？"),
    ("wifi", "本机有没有连上 Wi-Fi？"),
    ("wifi", "我电脑的无线网络连接了吗？"),
    ("wifi", "帮我查一下笔记本的无线局域网连接状态"),
    ("wifi", "现在这台电脑还连着无线网吗？"),
    ("wifi", "本机 WiFi 连没连上？"),
    ("core_types", "本机处理器有几个能效核心和几个性能核心？"),
    ("core_types", "我电脑的性能核和能效核分别有多少？"),
    ("core_types", "本机 CPU 的 P 核和 E 核各有几个？"),
    ("core_types", "我这台机器有几个性能核？"),
    ("active_displays", "现在这台 Mac 有几块在用的屏幕？"),
    ("active_displays", "本机正在使用的显示器一共有几台？"),
    ("active_displays", "这台电脑能检测到多少个活动显示器？"),
    ("battery_elapsed", "我的笔记本从拔下电源线到现在用了多久了？"),
    ("battery_elapsed", "本机开始用电池供电后已经过去多长时间？"),
    ("fan_speed", "查一下本机的散热风扇转速是多少。"),
    ("fan_speed", "我这台电脑风扇每分钟转多少圈？"),
    ("brightness", "读一下我这台机器内建显示器的亮度百分比。"),
    ("brightness", "电脑内置屏幕亮度调到几成了？"),
    ("boot", "电脑上次重启是在几点？"),
    ("boot", "这台机器最后一次重新启动是哪天？"),
    ("process_cpu", "这台电脑哪个应用占用 CPU 最多？"),
    ("process_cpu", "目前在运行的进程中，哪一个 CPU 占用率最高？"),
    ("process_cpu", "现在电脑上哪个软件最吃处理器？"),
    ("process_cpu", "电脑 CPU 使用率最高的程序是哪一个？"),
    ("process_memory", "跑着的软件当中，谁最吃内存？"),
    ("os_version", "我的笔记本装的是哪个系统版本？包括小版本号。"),
    ("memory", "查一下本机内存总量以及实际占用了多少，两个数一起报。"),
    ("disk", "系统盘目前是只剩几个 G 还是有几十个 G？"),
    ("disk", "这台电脑启动盘现在用了多少空间？"),
    ("swap", "系统实际占用的交换内存有多大？"),
])
def test_metric_is_strictly_read_only(field, text):
    """整句必须唯一授权一次对应读数，不允许附带截图、网络、持久任务或二次授权。"""
    assert read_fields(text) == (field,)
    assert not not_addressed(text)
    plan = plan_turn(text)
    assert plan and plan.kind == "system" and plan.scope == (field,)
    assert not (plan.lookup or plan.view or plan.background or plan.fields)
    assert device_context(text) and not public_topic(text)


@pytest.mark.parametrize("field,text", [
    ("volume", "我没叫你调高音量，只要告诉我本机音量是多少就行。"),
    ("volume", "请别改变声音，我想知道这台电脑输出音量是多少。"),
    ("model_id", "别查商品，查系统，给我念机型标识符。"),
    ("bluetooth", "不用配对，直接查一下这台 Mac 蓝牙开没开。"),
    ("wifi", "我的电脑是否连上无线网络，别说网络名称。"),
    ("wifi", "这台电脑连着 WiFi 吗，不用报出网络名字，我只想知道是否连接。"),
    ("chip", "不要看这张参数表，查系统，帮我念处理器名称。"),
    ("fan_speed", "不用拍散热口，从本机传感器里查一下风扇每分钟转多少圈。"),
    ("brightness", "我问的亮度不是环境亮度，查一下这台笔记本屏幕亮度是多少。"),
    ("swap", "我没问硬盘容量，而是想知道这台电脑实际用了多少交换内存。"),
    ("boot", "我刚把笔记本合上了又打开了，这台机器最近一次重启是什么时间？"),
    ("pressure", "我刚打开的应用很卡，本机内存压力是什么级别？"),
    ("pressure", "之前运行的那个程序挺吃内存的，笔记本内存压力高不高？"),
    ("disk", "之前叫你清理缓存的事情先放一放，电脑启动盘现在还剩多少？"),
    ("battery", "我问的是电脑还剩多少电，手机的别念，告诉我电脑的电量百分比。"),
    ("active_displays", "不用给我建议，只告诉我电脑有几个在用的屏幕。"),
])
def test_only_the_second_authorized_measurement_survives(field, text):
    """撤回对象与读数对象均须可校验。只有完整的替代要求才能通过。"""
    assert corrected_read_fields(text) == (field,)
    plan = plan_turn(text)
    assert plan and plan.kind == "system" and plan.scope == (field,)
    assert not (plan.lookup or plan.view or plan.background or plan.fields)


@pytest.mark.parametrize("text", [
    "本机把音量调到六成", "你能把本机声音调大点吗", "请把本机蓝牙关掉", "本机蓝牙关闭",
    "现在帮我连接电脑的无线网", "打开本机 WiFi", "帮我给这台电脑配对蓝牙", "电脑开启蓝牙",
    "帮我把电脑的屏幕亮度调高", "电脑风扇转快一点", "现在拔掉充电器", "请重启电脑",
    "帮我开一下本机蓝牙", "把蓝牙打开了吗这句话翻译成英文", "用这台电脑连接 Wi-Fi 吧",
    "请你电脑连上无线网吗", "你能电脑连接无线网吗", "帮我把电脑蓝牙打开吗", "本机蓝牙打开好吗",
    "帮我电脑连接无线网吗", "不用给建议，电脑内存", "我没让你调大声音，电脑内存占用",
    "我不是让你配对电脑蓝牙开没开", "不用查同款，我告诉你这台电脑的机型标识符",
    "不要查本机蓝牙是否开启", "别给我念本机机型标识符", "不用告诉我本机输出音量是多少",
    "我不是让你查本机的风扇转速", "我没有叫你报本机连没连上网", "我没让你把音量调高，也别查电脑音量",
    "我没问磁盘容量，电脑磁盘的可用空间是多少", "我没问电池容量，看看本机电池健康度",
    "我说的是本机剩多少电，耳机不用报，告诉我电脑的音量是多少", "不用配对，也不要查这台电脑的蓝牙",
    "不用配对，别告诉我本机蓝牙开没开", "不用拍桌上的配置表，读一下手机照片里的芯片型号",
    "别给建议，帮我把电脑静音", "不用拍，给我念桌上那台电脑的机型标识符", "今天就别聊本机了",
    "我刚才提到的电脑重启是什么时候", "同事问这台电脑蓝牙开了吗", "朋友刚跟我说电脑到了",
    "你听到室友问我这台 Mac 的机型标识符了吗", "我说的不是电脑屏幕亮度，是屋里亮不亮",
    "照着原话念一遍这台电脑有几个性能核", "原样复述本机输出音量百分比是多少", "例句，查本机风扇转速",
    "单纯解释一下性能核心和能效核心的区别", "为什么电脑的蓝牙会断开", "电脑蓝牙为什么连不上耳机",
    "什么是型号标识符", "给我推荐一台多性能核的电脑", "哪些软件一般最吃 CPU", "风扇转速高低取决于什么",
    "我想买的笔记本有几个性能核", "别人电脑用电池供电多久了", "手机蓝牙现在开没开",
    "看图中电脑有几个显示器", "看看眼前这台笔记本的屏幕亮不亮", "看屏幕上的无线网络状态",
    "读截图上电脑的机型标识符", "桌上电脑显示的亮度是多少", "查下别人的电脑连没连上 WiFi",
    "电脑序列号是多少", "本机硬件 UUID 是什么", "告诉我电脑蓝牙地址", "本机连着哪个 WiFi",
    "本机连上 WiFi 了吗，网络名字也说一下", "本机的 IP 地址是什么", "这台 Mac 的无线网密码是多少",
    "本机蓝牙连了哪些设备", "我电脑上次用了哪个无线网", "念出目前所有正在运行的进程名称",
    "上网查这台电脑的输出音量是多少", "请把本机机型标识符发给朋友", "电脑蓝牙开没开，打开设置",
    "不用配对，先检查蓝牙再拍个照", "先查这台电脑的音量再调高", "哪个进程占CPU最高，顺便把它关了",
    "本机里哪个进程最吃CPU和内存", "现在最占处理器的是哪个进程，顺便查电脑电量",
    "明天提醒我查本机屏幕亮度", "下周重启电脑的时间是几点", "我刚打开软件，明天温度多高",
    "这台电脑上周蓝牙开着吗", "这台电脑上个月用了多久电池", "这台电脑右边耳机的音量是多少",
    "本机现在连着无线网", "我的电脑有八个性能核心", "我笔记本屏幕亮度调到了一半",
    "电脑里的应用现在正在运行", "请问他刚才为什么让我检查电脑的 CPU", "当前最占CPU的程序路径是什么",
])
def test_no_authority_from_negated_directive_or_report(text):
    """否定、控制、引用、举例、私人字段、屏幕与混合动作不启用只读接口。"""
    assert not corrected_read_fields(text)
    assert not read_fields(text)
    plan = plan_turn(text)
    assert plan is None or plan.kind != "system"


def test_all_device_fields_have_a_fallback():
    """字段解析、运行时和错误提示必须同步，避免授权了未实现的状态读取。"""
    assert DEVICE_FIELDS == device._MISSING.keys()


@pytest.mark.parametrize("field, value, expected", [
    ("volume", .57, "百分之57"), ("volume", 0.0, "百分之0"), ("volume", 1.0, "百分之100"),
    ("volume", -1.0, ""), ("volume", 1.01, ""), ("volume", float("nan"), ""), ("volume", False, ""),
    ("model_id", "MacBookPro16,3", "MacBookPro16,3"), ("model_id", "Mac14,2", "Mac14,2"),
    ("model_id", "Mac14,2\n序列号甲", ""), ("model_id", "PRIVATE-MAC", ""),
    ("active_displays", 0, "0个活动显示器"), ("active_displays", 3, "3个活动显示器"),
    ("active_displays", -1, ""), ("active_displays", True, ""),
])
def test_device_values_are_rebuilt_from_closed_types(monkeypatch, field, value, expected):
    """端点值、未知、冲突和注入均有明确处理，不透传设备数据。"""
    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device, "_output", lambda *, volume: value if volume else pytest.fail("不应查询静音"))
    monkeypatch.setattr(device, "_active_displays", lambda: value)
    monkeypatch.setattr(device, "_sysctl", lambda key: value if key == "model_id" else pytest.fail("不应读取其他标识"))
    reply = status.read_status(field)
    if expected:
        assert reply.status == "completed" and expected in reply.answer and reply.evidence
        assert receipt(reply.status, reply.answer, public=True).cloud == reply.answer
    else:
        assert reply.status == "no_answer" and not reply.evidence
        assert "PRIVATE" not in reply.answer and "序列号甲" not in reply.answer


@pytest.mark.parametrize("auth,state,expected", [
    (0, None, ""), (1, None, ""), (2, None, ""), (3, 255, ""), (3, 1, "已开启"), (3, 0, "已关闭"),
])
def test_bluetooth_does_not_request_new_access(monkeypatch, auth, state, expected):
    """权限未确定、受限或拒绝时仅检查现有授权，不能创建管理器或访问设备。"""
    def values(framework, klass, chain, props):
        """只允许检查类授权和已许可的电源开关。"""
        if framework == "CoreBluetooth":
            assert klass == b"CBManager" and chain == () and props[0][0] == b"authorization"
            return (auth,)
        assert auth == 3 and framework == "IOBluetooth" and chain == (b"defaultController",)
        assert props[0][0] == b"powerState"
        return (state,)

    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device, "_objc_values", values)
    result = status.read_status("bluetooth")
    assert (result.status == "completed") == bool(expected)
    assert expected in result.answer


@pytest.mark.parametrize("values, state", [
    ((1, 5), "completed"), ((1, 7), "completed"), ((0, 0), "partial"), ((3, 6), "no_answer"),
    ((1, 0), "no_answer"), (None, "no_answer"), ((1, 30), "no_answer"),
])
def test_wifi_never_reads_network_names(monkeypatch, values, state):
    """只读默认接口及两个系统枚举，关闭热点和无读数时不宣称已连或已断。"""
    def sample(framework, klass, chain, props):
        """不允许尝试 SSID、BSSID、扫描或接口枚举。"""
        assert framework == "CoreWLAN" and klass == b"CWWiFiClient" and chain == (b"sharedWiFiClient", b"interface")
        assert tuple(item[0] for item in props) == (b"interfaceMode", b"activePHYMode")
        return values

    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device, "_objc_values", sample)
    result = status.read_status("wifi")
    assert result.status == state
    assert ("已连接" in result.answer) == (state == "completed")
    assert "已断开" not in result.answer


@pytest.mark.parametrize("stats, total, expected", [
    ([("Efficiency", 3), ("Performance", 5)], 8, "3个能效核心、5个性能核心"),
    ([("Super", 2), ("Performance", 6)], 8, "2个超级核心、6个性能核心"),
    ([("Performance", 4), ("Efficiency", 2)], 8, ""), ([("Performance", 4), ("Performance", 4)], 8, ""),
    ([("NamePrivate", 8)], 8, ""), ([("Performance", -2)], 8, ""), ([], 8, ""),
])
def test_core_labels_are_not_assumed_from_order(monkeypatch, stats, total, expected):
    """不从顺序推断大核小核，不用总数减已知数量，也不采纳未知名字。"""
    def field(key):
        """以独立的总量交叉核验类别和数量。"""
        if key == "core_types":
            return str(len(stats))
        if key == "cpu_cores":
            return str(total)
        index, name = key
        return str(stats[index][0 if name == "name" else 1])

    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device, "_sysctl", field)
    reply = status.read_status("core_types")
    assert (reply.status == "completed") == bool(expected)
    assert expected in reply.answer and "NamePrivate" not in reply.answer + reply.evidence


@pytest.mark.parametrize("local, name, expected", [
    (True, "Safari", "Safari"), (False, "Safari", ""), (True, "个人脚本", ""), (True, "", ""),
])
def test_process_peak_is_local_only(monkeypatch, local, name, expected):
    """进程只传统计值，未知应用及非本地通道均不含名字，禁止隐式重查或并发合并读取。"""
    def sample(*, local_process, cpu):
        """模拟多核程序超过单核占用百分之百。"""
        assert local_process == local and cpu
        return 112.3, name

    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device, "_current_peak", sample)
    reply = status.read_requested(("process_cpu",), local_process=local)
    assert (reply.status == "completed") == bool(expected)
    assert "112.3" in reply.answer and "单核" in reply.answer and "个人脚本" not in reply.answer
    assert ("Safari" in reply.answer) == bool(expected)
    assert "Safari" not in reply.evidence and "个人脚本" not in reply.evidence
    assert not status_context(("process_cpu",), "谁最占CPU", None, 0)
    with pytest.raises(ValueError):
        status.read_requested(("process_cpu", "battery"), local_process=True)


def test_cpu_uses_only_overlapping_valid_samples(monkeypatch):
    """跳过退出、新增、计时倒退或超过逻辑核心总量的样本。"""
    rows = iter([[(1, 10, 5), (2, 20, 4), (3, 12, 8), (4, 5, 1), (5, 1, 0)],
                 [(1, 22, 15), (2, 21, 3), (3, 10, 15), (4, 999, 15), (6, 10, 16)]])
    monkeypatch.setattr(device.time, "sleep", lambda _: None)
    assert list(device._cpu_intervals(lambda: next(rows), 4)) == [(1, 120.)]


@pytest.mark.parametrize("raw, state", [
    ("供电来源：电池\n预计剩余88分钟", "partial"), ("供电来源：外接电源", "partial"),
    ("供电来源：电池\n供电来源：外接电源", "no_answer"), ("预计剩余88分钟", "no_answer"),
])
def test_power_source_is_not_elapsed_time(monkeypatch, raw, state):
    """无法获取插拔时刻时，仅用允许的供电来源，不将剩余时间或开机时长作为结果。"""
    def read(options):
        """不得访问日志或其他设备。"""
        assert options == {"info_type": "battery", "supply": True}
        return raw

    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(system_info, "get_system_info", read)
    reply = status.read_status("battery_elapsed")
    assert reply.status == state
    assert "拔线时刻" in reply.answer and "88" not in reply.answer + reply.evidence


@pytest.mark.parametrize("field, ask, first, second, delta", [
    ("volume", "本机音量多少", "默认输出音量 42.5%", "默认输出音量 56%", "高了13.5个百分点"),
    ("battery_health", "本机电池健康度怎么样", "电池最大容量 99%", "电池最大容量 96%", "低了3个百分点"),
    ("swap", "电脑交换空间用了多少", "交换空间已用 1024 MiB 可用 2048 MiB",
     "交换空间已用 2048 MiB 可用 1024 MiB", "多了约1.0G"),
    ("swap", "电脑交换空间还剩多少", "交换空间已用 1024 MiB 可用 2048 MiB",
     "交换空间已用 2048 MiB 可用 1024 MiB", "少了约1.0G"),
])
def test_recheck_keeps_the_same_metric(field, ask, first, second, delta):
    """只在当前会话内比较同口径证据，默认输出、最大容量和剩余电量不混用。"""
    value = status.sample(field, ask, status.Reading("", first, "completed"))
    recent = status_context((field,), ask, value, 0)
    assert followup(recent, "上次的读数是多少").mode == "previous"
    query = followup(recent, "和刚才比变了多少")
    assert query.mode == "compare" and plan_turn(query.question).scope == (field,)
    other = status.sample(field, query.question, status.Reading("", second, "completed"))
    assert delta in other.compare(value)
    assert not status.sample(field, query.question, status.Reading("", second + "\n其他信息", "completed"))
    assert not status.sample(field, query.question, status.Reading("", second, "partial"))
