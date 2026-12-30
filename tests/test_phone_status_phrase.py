"""即时设备问题只在断网合成环境测授权、槽位、隐私和同口径。"""

import ctypes as c
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.brain.agent.phone_delivery import public_topic
from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import receipt
from src.tools import phone_current_reading as current
from src.tools import phone_device as device
from src.tools import phone_status as status
from src.tools.phone_readings import device_context, read_fields
from src.tools.phone_status_phrase import phrase, private_device_reply


@pytest.mark.parametrize("subject", ["我这个 Mac", "咱这笔记本", "这部计算机", "运行着你的这台苹果电脑"])
@pytest.mark.parametrize("predicate,field", [
    ("目前还开着低功耗模式吗", "low_power"),
    ("是不是开着静音", "muted"),
    ("的系统具体是哪个版本，小版本号也念出来", "os_version"),
    ("现在的内建显示屏这会儿亮度有多少", "brightness"),
    ("一共有几个物理核可用", "cpu_cores"),
    ("能用的逻辑核心有多少个", "cpu_cores"),
    ("电池健康状况提示正常吗", "battery_health"),
    ("现在供电是电源适配器还是电池", "battery"),
    ("连着几块显示屏，内建屏也算上", "active_displays"),
    ("系统时区目前设成哪一个了", "time"),
    ("的无线网络开关是不是关了", "wifi_power"),
    ("电源适配器还是电池供电", "battery"),
    ("最占内存的是哪款程序", "process_memory"),
    ("是哪个软件最吃处理器", "process_cpu"),
    ("内建固态硬盘合计有几个G", "disk"),
    ("的播放音量有多大", "volume"),
])
def test_explicit_host_and_measurement_are_interchangeable(subject, predicate, field):
    """主机和字段可交叉替换，原话和规范问题都不能触发第二个动作。"""
    text = "麻烦你核实一下" + subject + predicate + "？"
    plan = plan_turn(text)
    assert plan and plan.kind == "system" and plan.scope == (field,)
    assert not (plan.lookup or plan.background or plan.view or plan.fields)
    assert read_fields(plan.text) == plan.scope
    assert device_context(text) and not public_topic(text)


@pytest.mark.parametrize("text,field,word", [
    ("身体不方便", "", ""),
    ("帮我确认我这部电脑的内屏亮度有没有变化", "", ""),
    ("我正在开会，这台设备的网络名称和密码是多少", "", ""),
    ("我马上要出差，顺便打开这台电脑的低电量模式", "", ""),
    ("怎么听不到了，帮我核对下我这机器是不是已经静音了", "muted", "静音"),
    ("告诉我现在音量开了几成，指的是运行着你的这台电脑", "volume", "音量"),
    ("家里的宽带断过，查查我这台机器 Wi-Fi 开关现在开着没", "wifi_power", "开关"),
    ("我正在填表，麻烦你把这个笔记本的机型名称念一下", "model_family", "通用机型"),
    ("我在核对配置，确认一下这个 Mac 的系统现在是哪个版本", "os_version", "版本"),
    ("我准备拔电源出门，麻烦读下我这个电脑还开着低电量模式吗", "low_power", "模式"),
    ("我准备存一份素材，确认我这部机器还空出来多少吉", "disk", "可用"),
    ("我刚想听你说我这机器还剩多少电", "", ""),
    ("我这机器内存占了多少，我刚刚退出了一些软件", "memory", "已用"),
    ("我在对时，帮我报下咱这机器的时分秒", "time", "秒"),
    ("麻烦告诉我电脑上当前的时刻，准确到分就好", "time", "时间"),
    ("我在厨房不方便看电脑，给我报下本机今天几月几号", "time", "日期"),
    ("我怀疑有程序在吃资源，帮忙看看这台电脑哪个软件占处理器最多", "process_cpu", "CPU"),
    ("帮我看下这台机器当前有几个逻辑核可用", "cpu_cores", "逻辑"),
    ("我这个 Mac 的内置硬盘合计容量多少啊，你读一下", "disk", "内置"),
])
def test_reason_cannot_change_the_canonical_operand(text, field, word):
    """正文外的话不进入规范问句；模型猜测本机、读数或主题不能扩大授权。"""
    request = current.current_reading(text)
    if not field:
        assert request is None
        return
    normalized, scope = request
    assert word in normalized and read_fields(normalized) == scope == (field,)
    assert not any(s in normalized for s in ("厨房", "电脑名称", "出门", "资料", "程序在", "填表", "路由器"))
    assert current.current_reading(text, SimpleNamespace(source="旧问题")) is None
    assert current.current_reading(text, SimpleNamespace(source=text, fields=("all",))) == request


@pytest.mark.parametrize("text", [
    "麻烦你读一下这台机器的主机名", "我在填表呢，查下本机的名字叫什么",
    "你能看看我这机子现在的内网 IP 是多少", "我的笔记本用的是哪个无线网",
    "这台机器使用的无线网络叫什么", "把这台 Mac 的电脑名称读给我听",
    "咱这台 Mac 选的输出设备是哪一个", "我接上了蓝牙耳机，看看这台电脑麦克风现在选的是什么",
    "这台计算机正往哪个设备出声", "本机正在用哪个 Wi-Fi 名称",
])
def test_private_identifiers_only_offer_a_fixed_local_explanation(text):
    """身份敏感指标的固定说明不附用户文字，也不给模型公开搜索或选择工具的授权。"""
    message = private_device_reply(text)
    assert message and text not in message
    assert not phrase(text) and not read_fields(text)
    assert device_context(text) and not public_topic(text)
    plan = plan_turn(text)
    assert not plan or plan.kind == "clarify"


@pytest.mark.parametrize("criterion", [
    "我这个Mac还开着节能模式吗", "电脑系统时区目前设成哪一个", "本机无线局域网开关是否开启",
    "这台电脑的通用机型名称是什么", "本机哪个进程最占CPU", "我的机器现在开着静音吗",
])
@pytest.mark.parametrize("wrapper", [
    "听说{}", "听你说{}", "我昨天问的是{}", "不要告诉我{}", "明天记得告诉我{}", "他想知道{}",
    "看截图里{}", "你看屏幕上{}", "照着这句话念{}", "广播里提到{}", "这句话怎么翻译，{}",
    "把这台手机换成{}", "帮我调高音量，再说{}", "网络上搜一下{}", "不用了，{}",
    "{}，再关掉它", "{}，然后报它的路径", "{}，稍后告诉我", "{}，取消吧", "{}，顺便关掉程序",
    "{}，还有耳机的音量", "{}，再打开相机", "{}，顺便发给朋友", "{}，我明天再问你",
])
def test_unrecognized_qualifiers_never_become_authority(criterion, wrapper):
    """不能靠本机、字段和疑问词的局部命中跳过转述、外设、否定、其它动作或未来时态。"""
    assert phrase(criterion) and current.current_reading(criterion)
    text = wrapper.format(criterion)
    assert phrase(text) is None
    assert private_device_reply(text) == ""
    assert current.current_reading(text) is None
    plan = plan_turn(text)
    assert not plan or plan.kind != "system"


@pytest.mark.parametrize("text", [
    "打开我这台笔记本的无线网络", "查查别人的路由器无线地址", "打开这台电脑的节能模式",
    "这台电脑关闭Wi-Fi开关", "你帮我把这个Mac静音", "把这台电脑音量改成两成",
    "手机上这个静音图标是什么意思", "电脑上的这张图写的是哪个时区", "我正在用的耳机电量是多少",
    "现在切到电脑的另一个麦克风", "先寄一个文件再读一下本机电量", "我现在想下载视频到硬盘",
    "你给我关掉这个程序", "我现在用的是一台笔记本", "这部电脑只有八个核",
    "帮我看看本机的固态硬盘序列号", "照读这张表中第一台电脑的主机名", "你念一下这台电脑的 WiFi 密码",
    "我怀疑有东西在吃内存，替我结束占用最高的那个程序", "CPU占用最多的软件路径是什么",
    "我告诉你这台机器的输出音量是多少", "看看前面那台 Mac 的系统具体是哪个版本",
    "为何我想记个配置你读下这台电脑物理内存总共多大",
])
def test_new_slots_do_not_parse_actions_or_private_material(text):
    """不从动作、第三方设备和未授权字段推断同名读数。"""
    assert not phrase(text) and not private_device_reply(text)
    plan = plan_turn(text)
    assert not plan or plan.kind != "system"


@pytest.mark.parametrize("value,expected", [
    ((True,), "已开启"), ((False,), "已关闭"), ((None,), ""), (None, ""),
    ((), ""), ((1,), ""), ((b"secret",), ""), ((False, "other"), ""),
])
def test_wifi_power_reads_one_bool_and_never_the_network_name(monkeypatch, value, expected):
    """模拟系统接口。开关状态不推断无线网络名、连接情况或互联网可达性。"""
    probe = Mock(return_value=value)
    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device, "_objc_values", probe)
    monkeypatch.setattr(device, "_wifi", Mock(side_effect=AssertionError))
    question = "查一下本机无线网络电源开关状态"
    answer = status.read_requested(("wifi_power",), question)
    probe.assert_called_once_with("CoreWLAN", b"CWWiFiClient", (b"sharedWiFiClient", b"interface"),
                                  ((b"powerOn", c.c_bool),))
    if expected:
        assert answer.status == "completed" and expected in answer.answer
        assert receipt(answer.status, answer.answer, public=True).cloud == answer.answer
    else:
        assert answer.status == "no_answer" and not answer.evidence
    assert all(x not in answer.answer + answer.evidence for x in ("secret", "other", "联网", "已连接"))


@pytest.mark.parametrize("value,tag,expected", [
    ("MacBookAir10,1", "completed", "MacBook Air"), ("MacBookPro16,1", "completed", "MacBook Pro"),
    ("Mac15,4", "partial", "无法确认商品名"), ("USER-MAC", "no_answer", ""),
    ("MacBookPro16,1\n账号名称", "no_answer", ""), ("MacBookPro１６,１", "no_answer", ""),
])
def test_model_family_uses_generic_type_only(monkeypatch, value, tag, expected):
    """通用系列只由格式受限的型号标识符衍生，不读或复用主机名称。"""
    probe = Mock(return_value=value)
    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device, "_sysctl", probe)
    answer = status.read_requested(("model_family",), "查一下本机通用机型名称")
    probe.assert_called_once_with("model_id")
    assert answer.status == tag
    if expected:
        assert expected in answer.answer
    else:
        assert not answer.evidence and value not in answer.answer


def test_physical_disk_never_inferred_from_volume(monkeypatch):
    """系统数据卷只有逻辑容量，不能据此报告物理硬盘总字节。"""
    probe = Mock(return_value=status.Reading("", f"磁盘字节数 {512<<30} {100<<30} {90<<30}", "completed"))
    monkeypatch.setattr(status, "_disk", probe)
    question = "查一下本机内置硬盘总容量"
    answer = status.read_requested(("disk",), question)
    probe.assert_called_once_with(startup=True)
    assert answer.status == "partial" and "系统数据卷" in answer.answer and "物理容量" in answer.answer
    assert status.sample("disk", question, answer) is None


def test_battery_capacity_alone_does_not_prove_condition(monkeypatch):
    """最大容量不直接签出健康等级。"""
    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device, "_battery_health", lambda: status.Reading("最大容量为百分之九十。", "电池最大容量 90%", "completed"))
    answer = status.read_requested(("battery_health",), "查一下本机电池健康状态正常吗")
    assert answer.status == "partial" and "容量" in answer.answer and "正常" not in answer.answer


@pytest.mark.parametrize("local", [False, True])
@pytest.mark.parametrize("field", ["process_memory", "process_cpu"])
def test_peak_does_not_change_existing_private_permission(monkeypatch, local, field):
    """新问法依然走受限的原取数入口，公开证据没有应用简称。"""
    subject = "内存" if field == "process_memory" else "处理器"
    question, fields = current.current_reading("我这台笔记本最占" + subject + "的是哪款应用")
    probe = Mock(return_value=(1 << 30 if field == "process_memory" else 25.0, "访达"))
    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device, "_current_peak", probe)
    result = status.read_requested(fields, question, local_process=local)
    assert fields == (field,) and ("访达" in result.answer) == local
    assert "访达" not in result.evidence


@pytest.mark.parametrize("text,field,clause", [
    ("这台机器的无线网络开关是不是关了", "wifi_power", "开关"),
    ("我正在填表，麻烦你把这个笔记本的机型名称念一下", "model_family", "通用机型"),
    ("我这个 Mac 系统时区目前设成哪一个了", "time", "时区"),
    ("咱这笔记本内建固态硬盘合计有几个G", "disk", "内置硬盘总容量"),
    ("这部计算机电池健康状况提示正常吗", "battery_health", "正常"),
    ("我这个 Mac 现在的内建显示屏这会儿亮度有多少", "brightness", "亮度"),
])
def test_fresh_status_follows_exact_measurement_even_without_a_numeric_sample(text, field, clause):
    """先验签原句，再用并未给出数字的上下文追问，不得退回同一字段的另一种指标。"""
    from src.tools.phone_followups import followup, status_context
    first = plan_turn(text)
    assert first and first.scope == (field,)
    keep = status_context(first.scope, first.text, None, 10)
    assert keep
    update = followup(keep, "现在呢")
    assert update and not update.mode and clause in update.question
    again = plan_turn(update.question)
    assert again and again.kind == "system" and again.scope == first.scope and clause in again.text
    assert not followup(keep, "现在呢，顺便发到网上")


@pytest.fixture(autouse=True)
def isolated_hardware(monkeypatch):
    """本文件默认模拟健康枚举和整盘接口缺失，测试不能意外触达真实硬件。"""
    from src.tools import phone_storage
    original = SimpleNamespace(registry=phone_storage._Storage, scalar=device._battery_scalar, storage=phone_storage)
    monkeypatch.setattr(phone_storage, "_Storage", Mock(side_effect=OSError()))
    monkeypatch.setattr(device, "_battery_scalar", Mock(return_value=None))
    monkeypatch.setattr(device, "_machine_name", Mock(return_value=None))
    return original


@pytest.mark.parametrize("value,label,tag", [
    (b"Good\n", "正常", "completed"), (b"Normal", "正常", "completed"),
    (b"Service Battery", "建议检修", "completed"), (b"Service Recommended", "建议检修", "completed"),
    (b"Check Battery", "建议检修", "completed"), (b"Replace Soon", "建议尽快更换", "completed"),
    (b"Replace Now", "建议立即更换", "completed"), (b"Permanent Battery Failure", "需更换", "completed"),
    (b"Fair", "容量受限", "partial"), (b"Poor", "供电能力差", "partial"),
])
def test_health_is_a_single_enumeration(monkeypatch, value, label, tag):
    """按健康枚举回答，禁止推算最大容量或将容量下降视为维修建议。"""
    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    device._battery_scalar.return_value = value
    question = "查一下本机电池健康状态正常吗"
    result = status.read_requested(("battery_health",), question)
    device._battery_scalar.assert_called_once_with(condition=True)
    assert result.status == tag and label in result.answer and label in result.evidence
    assert value.decode() not in result.answer + result.evidence
    assert not status.sample("battery_health", question, result)


@pytest.mark.parametrize("value", [
    b"Good\n\n", b"good", b"Good\nService Battery", b"Good /private/example", b"Unknown", b"90%", None,
])
def test_unknown_condition_can_only_fall_back_to_capacity(monkeypatch, value):
    """未知或混杂输出一律丢弃。旧有单键容量只能作为部分回答。"""
    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    device._battery_scalar.side_effect = [value, b"92%"]
    answer = status.read_status("battery_health", "本机电池健康状态正常吗")
    assert [args.kwargs for args in device._battery_scalar.call_args_list] == [{"condition": True}, {"condition": False}]
    assert answer.status == "partial" and answer.evidence == "电池最大容量 92%"
    assert "正常" not in answer.answer and "Good" not in answer.answer and "private" not in answer.answer


@pytest.mark.parametrize("mode", ["ok", "source-failed", "source-timeout", "filter-failed", "filter-timeout", "missing"])
def test_health_command_projects_one_string_and_reaps_children(monkeypatch, isolated_hardware, mode):
    """上游最小摘要只直通固定字符串抽取命令，异常时不能复用半份输出。"""
    from contextlib import nullcontext
    import io
    import subprocess
    upstream = Mock(stdout=io.BytesIO(b"synthetic"))
    upstream.poll.return_value = None if mode in {"filter-failed", "filter-timeout", "source-timeout", "missing"} else 0
    upstream.wait.return_value = int(mode == "source-failed")
    if mode == "source-timeout":
        upstream.wait.side_effect = [subprocess.TimeoutExpired("source", .5), 0]
    start = Mock(return_value=nullcontext(upstream))
    run = Mock(return_value=SimpleNamespace(returncode=int(mode == "filter-failed"), stdout=b"Good\n"))
    if mode == "filter-timeout":
        run.side_effect = subprocess.TimeoutExpired("filter", 3)
    if mode == "missing":
        run.side_effect = FileNotFoundError()
    monkeypatch.setattr(device, "_battery_scalar", isolated_hardware.scalar)
    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device, "_battery_health", lambda: None)
    monkeypatch.setattr(subprocess, "Popen", start)
    monkeypatch.setattr(subprocess, "run", run)
    result = status.read_status("battery_health", "本机电池健康状态正常吗")
    options = dict(stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={"LC_ALL": "C"})
    start.assert_called_once_with(["/usr/sbin/system_profiler", "-detailLevel", "mini", "-timeout", "2", "-json",
                                   "SPPowerDataType"], stdin=subprocess.DEVNULL, **options)
    run.assert_called_once_with(["/usr/bin/plutil", "-extract",
                                "SPPowerDataType.0.sppower_battery_health_info.sppower_battery_health",
                                "raw", "-expect", "string", "-o", "-", "-"], stdin=upstream.stdout, timeout=3, **options)
    assert upstream.wait.called and upstream.kill.called == (upstream.poll.return_value is None)
    assert (result.status == "completed") == ("正常" in result.answer) == (mode == "ok")
    assert (mode == "ok") == bool(result.evidence)


@pytest.mark.parametrize("location,bus,expected", [
    (b"Internal", b"Apple Fabric", True), (b"Internal", b"PCI-Express", True), (b"Internal", b"SATA", True),
    (b"External", b"PCI-Express", False), (b"Internal", b"Virtual Interface", False),
    (b"Internal", b"Secure Digital", False), (b"RAM", b"PCI", False), (b"File", b"ATA", False),
    (None, b"Apple Fabric", None), (b"Internal/External", b"SATA", None),
    (b"Internal", b"USB", None), (b"Internal", None, None),
])
def test_disk_connection_requires_physical_and_internal(monkeypatch, isolated_hardware, location, bus, expected):
    """仅读取协议字典的连接和位置两个枚举，不接受外置、镜像、读卡器或未知位置。"""
    reg = isolated_hardware.registry.__new__(isolated_hardware.registry)
    protocol = {b"Physical Interconnect Location": location, b"Physical Interconnect": bus}
    reg.attribute = Mock(return_value=protocol)
    reg.text = lambda text: text
    reg.cf = object()
    funcs = {"CFDictionaryGetValue": lambda obj, key: obj[key], "CFEqual": lambda a, b: a == b}
    monkeypatch.setattr(isolated_hardware.storage, "_function", lambda _lib, name, *_: funcs[name])
    if expected is None:
        with pytest.raises(ValueError):
            reg.internal(1)
    else:
        assert reg.internal(1) is expected
    reg.attribute.assert_called_once_with(1, b"Protocol Characteristics", "CFDictionaryGetTypeID")


@pytest.mark.parametrize("case", [
    "ok", "absent", "multiple", "reader-only", "no-driver", "many-media", "partition", "removable", "ejectable",
    "missing-flag", "number-is-not-flag", "stale", "zero", "negative", "float", "text", "unaligned", "overflow",
])
def test_physical_capacity_requires_unique_fixed_media(monkeypatch, isolated_hardware, case):
    """只对唯一、直属、固定整盘请求 Size，不能把逻辑卷或不完整容量说成物理硬盘。"""
    module = isolated_hardware.storage
    monkeypatch.setattr(module, "sys", SimpleNamespace(platform="darwin"))
    tree = {(None, b"IOBlockStorageDevice"): [7, 8], (7, b"IOBlockStorageDriver"): [9], (9, b"IOMedia"): [10]}
    if case == "absent":
        tree[None, b"IOBlockStorageDevice"] = []
    if case == "no-driver":
        tree[7, b"IOBlockStorageDriver"] = []
    if case == "many-media":
        tree[9, b"IOMedia"].append(11)
    flags = {b"Whole": True, b"Removable": False, b"Ejectable": False}
    flags.update({"partition": {b"Whole": False}, "removable": {b"Removable": True}, "ejectable": {b"Ejectable": True},
                  "missing-flag": {b"Removable": None}, "number-is-not-flag": {b"Whole": 1}}.get(case, {}))
    amount = {"zero": 0, "negative": -512, "float": 512.0, "text": "512", "unaligned": 511,
              "overflow": 2**63}.get(case, 512 * 10**9)
    reg = SimpleNamespace(entries=lambda obj, kind: tree[obj, kind], flag=lambda obj, key: flags[key],
                          internal=lambda obj: case == "multiple" or (obj == 7 and case != "reader-only"),
                          size=Mock(return_value=amount, side_effect=ValueError if case == "stale" else None))
    monkeypatch.setattr(module, "_Storage", lambda stack: reg)
    volume = Mock(return_value=status.Reading("", f"磁盘字节数 {490<<30} {180<<30} {80<<30}", "completed"))
    monkeypatch.setattr(status, "_disk", volume)
    question = "查一下本机内置硬盘总容量"
    result = status.read_requested(("disk",), question)
    if case == "ok":
        reg.size.assert_called_once_with(10)
        volume.assert_not_called()
        assert result.status == "completed" and "512.0GB" in result.answer
        assert result.evidence == f"内置物理整盘字节数 {amount}"
    else:
        volume.assert_called_once_with(startup=True)
        assert result.status == "partial" and "数据卷" in result.answer
        if case not in {"stale", "zero", "negative", "float", "text", "unaligned", "overflow"}:
            reg.size.assert_not_called()
    assert not status.sample("disk", question, result)


@pytest.mark.parametrize("field,question", [
    ("battery_health", "别查本机电池健康状态正常吗"), ("battery_health", "说出本机电池健康状态正常吗然后关机"),
    ("disk", "别查本机内置硬盘总容量"), ("disk", "查一下本机内置硬盘总容量和硬盘序列号"),
])
def test_no_new_sensor_from_a_substring(monkeypatch, isolated_hardware, field, question):
    """口令带有撤回或附加操作时，即使误传字段也不能凭零散名词读取。"""
    monkeypatch.setattr(status, "_disk", lambda **_: pytest.fail("不得退回数据卷"))
    result = status.read_status(field, question)
    assert result.status == "no_answer" and not result.evidence
    device._battery_scalar.assert_not_called()
    isolated_hardware.storage._Storage.assert_not_called()


@pytest.mark.parametrize("mode", ["ok", "stale", "over-limit"])
def test_media_iterator_releases_every_handle(monkeypatch, isolated_hardware, mode):
    """失效或超量不能采纳一半结果，已持有的对象和迭代器都只释放一次。"""
    from contextlib import ExitStack
    module = isolated_hardware.storage
    handles = list(range(1, 33)) if mode == "over-limit" else [1, 2]
    released = []

    def services(port, match, out):
        """模拟匹配字典由系统消费，输出迭代器属于调用方。"""
        assert port == 0 and match == 77
        out._obj.value = 98
        return 0

    calls = {
        "CFRelease": lambda _: pytest.fail("匹配字典已被消费"), "IOObjectRelease": released.append,
        "IOServiceGetMatchingServices": services, "IOServiceMatching": lambda name: 77,
        "IOIteratorNext": Mock(side_effect=handles + [0]), "IOIteratorIsValid": lambda _: mode != "stale",
        "IOObjectConformsTo": lambda obj, kind: obj == 1,
    }
    monkeypatch.setattr(module.c, "CDLL", lambda name: None)
    monkeypatch.setattr(module, "_function", lambda lib, name, *_: calls[name])
    with ExitStack() as stack:
        reg = isolated_hardware.registry(stack)
        if mode == "ok":
            assert reg.entries(None, b"IOBlockStorageDevice") == [1]
        else:
            with pytest.raises(ValueError):
                reg.entries(None, b"IOBlockStorageDevice")
    assert released == handles[::-1] + [98]


@pytest.mark.parametrize("mode", ["ok", "missing", "text", "float", "lossy", "removed"])
def test_media_size_rejects_untyped_or_detached_data(monkeypatch, isolated_hardware, mode):
    """只接受仍处于设备树上的整数 Size。数字类型错误和读数不可无损转换均释放键值。"""
    from contextlib import ExitStack
    module = isolated_hardware.storage
    released = []

    def convert(value, kind, out):
        """伪造系统写入数值后报告精度损失，验证部分值不得使用。"""
        assert value == 23 and kind == 4
        out._obj.value = 256 * 10**9
        return mode != "lossy"

    calls = {
        "CFRelease": released.append, "IOObjectRelease": lambda _: pytest.fail("不能释放借用的服务"),
        "CFStringCreateWithCString": lambda alloc, key, enc: {b"Size": 22}[key],
        "IORegistryEntryCreateCFProperty": lambda *_: None if mode == "missing" else 23,
        "CFGetTypeID": lambda _: 3, "CFNumberGetTypeID": lambda: 4 if mode == "text" else 3,
        "CFNumberIsFloatType": lambda _: mode == "float", "CFNumberGetValue": convert,
        "IORegistryEntryInPlane": lambda obj, plane: plane == b"IOService" and mode != "removed",
    }
    monkeypatch.setattr(module.c, "CDLL", lambda name: None)
    monkeypatch.setattr(module, "_function", lambda lib, name, *_: calls[name])
    with ExitStack() as stack:
        reg = isolated_hardware.registry(stack)
        if mode == "ok":
            assert reg.size(1) == 256 * 10**9
        else:
            with pytest.raises(ValueError):
                reg.size(1)
    assert released == ([22] if mode == "missing" else [23, 22])


def test_capacity_and_volume_requests_do_not_trigger_new_reads(monkeypatch, isolated_hardware):
    """只问最大容量或数据卷时不采其它信息，旧追问仍然能比较同一读数。"""
    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    device._battery_scalar.return_value = b"86%"
    result = status.read_status("battery_health", "查一下本机电池最大容量")
    device._battery_scalar.assert_called_once_with(condition=False)
    assert status.sample("battery_health", "查一下本机电池最大容量", result).value == 86
    volume = Mock(return_value=status.Reading("", f"磁盘字节数 {480<<30} {120<<30} {360<<30}", "completed"))
    monkeypatch.setattr(status, "_disk", volume)
    result = status.read_status("disk", "查一下本机系统盘总容量")
    volume.assert_called_once_with(startup=True)
    isolated_hardware.storage._Storage.assert_not_called()
    assert status.sample("disk", "查一下本机系统盘总容量", result).value == 480


@pytest.mark.parametrize("query,condition", [
    ("本机电池健康状态如何", True), ("本机电池健康状况好不好", True),
    ("本机电池健康情况好吗", True), ("本机电池健康状态是什么", True),
    ("本机电池健康度还有几成", False), ("本机电池健康度多少", False), ("本机电池最大容量是多少", False),
])
def test_signed_health_question_keeps_its_operand(monkeypatch, query, condition):
    """整句直接授权和规范短句都按状态与比例选取不同标量。"""
    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    device._battery_scalar.return_value = b"Good" if condition else b"90%"
    plan = plan_turn(query)
    assert plan and plan.kind == "system" and plan.scope == ("battery_health",)
    result = status.read_requested(plan.scope, plan.text)
    assert result.status == "completed" and ("正常" in result.answer) is condition
    device._battery_scalar.assert_called_once_with(condition=condition)
