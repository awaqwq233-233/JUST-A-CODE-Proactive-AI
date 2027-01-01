"""仅用合成转写、固定数值和只读接口替身复核本机读数。禁止测试访问真实设备。"""

import ctypes as c
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.brain.agent.phone_delivery import public_topic
from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import receipt, spoken_units
from src.tools import phone_device as device, phone_status as status
from src.tools.phone_current_reading import current_reading
from src.tools.phone_followups import status_context
from src.tools.phone_readings import SCALAR_FIELDS, device_context, read_fields


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    """交叉测试不能启动任何原生库、命令或系统取样，所有数据须由各用例明确提供。"""
    fail = Mock(side_effect=AssertionError("禁止采集本机"))
    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device.c, "CDLL", fail)
    monkeypatch.setattr(device.subprocess, "run", fail)
    monkeypatch.setattr(status, "_load_snapshot", fail)
    monkeypatch.setattr(status, "get_system_info", fail)
    monkeypatch.setattr(status, "_disk", fail)


@pytest.mark.parametrize("host", ["这台苹果本", "我现在用的电脑", "咱们这台 Mac", "笔记本电脑"])
@pytest.mark.parametrize("detail,field", [
    ("当前的时区设置", "time"), ("的时间，念到秒", "time"),
    ("无线局域网开关目前是不是开着", "wifi_power"), ("连上无线网络了没", "wifi"),
    ("总音量有多大", "volume"), ("主音量开到多少", "volume"),
    ("蓝牙开关状态", "bluetooth"), ("接了多少台外部显示器，自带的屏幕不计入", "external_display"),
    ("内建屏的显示分辨率是多少", "screen_pixels"), ("的操作系统内部版本号", "os_build"),
    ("处理器名称", "chip"), ("装的是英特尔还是苹果芯片", "chip"),
    ("内存总共配了多少G", "memory"), ("有多少交换空间正在使用", "swap"),
    ("内存压力还正常吗", "pressure"), ("的 CPU 用了百分之几", "cpu"),
    ("是哪天启动的", "boot"), ("启动盘还有几吉可用", "disk"),
    ("默认的音频输出是内置喇叭吗", "builtin_output"), ("默认输入是不是内置麦克风", "builtin_input"),
    ("显示电池已经充满电没有", "battery_full"), ("的电池现在正不正在充电", "battery"),
])
def test_host_variants_do_not_choose_a_different_measurement(host, detail, field):
    """主机、口语和字段自由组合，授权书只能保留一个指定字段。"""
    text = "劳驾核实下" + host + detail
    plan = plan_turn(text)
    assert plan and plan.kind == "system" and plan.scope == (field,)
    assert not plan.background and not plan.lookup and not plan.view
    assert read_fields(plan.text) == plan.scope
    assert device_context(text) and not public_topic(text)
    assert not current_reading(text, SimpleNamespace(source="前一句", topic="device"))


@pytest.mark.parametrize("text,fields", [
    ("我想听听电脑系统版本号与构建号", ("os_version", "os_build")),
    ("笔记本的系统构建号和版本号分别是什么", ("os_build", "os_version")),
    ("这台电脑默认输入和输出都是内置的吗", ("builtin_input", "builtin_output")),
    ("本机系统默认声音输出和输入是否都是内建的", ("builtin_output", "builtin_input")),
    ("查一下 Mac 的蓝牙开关和无线网络开关状态", ("bluetooth", "wifi_power")),
    ("麻烦查下这台电脑的内屏分辨率和系统版本", ("screen_pixels", "os_version")),
    ("还是查下电脑电池充满了吗，顺便确认一下默认输出内建吗", ("battery_full", "builtin_output")),
    ("我电脑的CPU使用率和内存压力怎么样", ("cpu", "pressure")),
])
def test_compound_intent_is_resigned_in_order(text, fields):
    """同主语只复用一次，同谓语只在具名对称项里分发，保留原顺序和两项上限。"""
    plan = plan_turn(text)
    assert plan and plan.kind == "system" and plan.scope == fields == read_fields(plan.text)
    assert device_context(text) and not public_topic(text)


@pytest.mark.parametrize("question", [
    "查下本机系统构建号", "看看这台电脑的内屏分辨率", "本机默认音频输入是否内置",
    "电脑系统构建号和版本号各自是什么", "读一下我这台笔记本的电池循环次数到三百次了没",
])
@pytest.mark.parametrize("template", [
    "他说{}", "我在练习说{}", "同事要我问{}", "我不是让你{}", "别给我{}", "明天再{}",
    "翻译一下{}", "从截图看{}", "这一行写着{}", "要是{}", "“{}”", "请拍屏幕再{}",
    "{}算了", "{}然后关机", "{}，控制扬声器", "{}，发到群里", "{}再删除一份文件",
    "{}及我的设备ID", "{}和网络地址", "{}和手机音量", "{}，然后打开蓝牙", "{}和默认输出名称",
])
def test_stale_proposal_or_competing_action_cannot_create_scope(template, question):
    """即便话题分类声称是设备，也不能删除第三方、动作、隐私项或否定词。"""
    text = template.format(question)
    assert current_reading(text, SimpleNamespace(source=text, topic="device")) is None
    plan = plan_turn(text)
    assert not plan or plan.kind != "system"


@pytest.mark.parametrize("text", [
    "看一下本机默认输入的标识符", "电脑默认音频输出的名称是什么", "这台电脑的主机名",
    "查一下本机当前连着的WiFi名称", "查查我电脑的网络地址", "本机扬声器的设备编号",
    "本机默认的输入设备序列号是哪个", "本机音量和默认声音输出序列号", "本机输入设备ID是什么",
    "这台电脑此刻是走内置麦克风收音的吗", "看看电脑屏幕亮度调到六成以上了吗",
    "这台机器的内屏分辨率和外置显示器的名称", "查一下本机系统构建号和时间和电量",
    "本机的电池循环次数满四，百次没", "我现在用的电脑循环次数够1 2次了吗",
])
def test_private_or_unsupported_scope_never_goes_to_the_web(text):
    """无法核对的应用收音、标识与亮度不改问其他读数，也没有公网候选。"""
    plan = plan_turn(text)
    assert not plan or plan.kind == "clarify"
    assert not public_topic(text) and not current_reading(text)


@pytest.mark.parametrize("field", sorted(SCALAR_FIELDS))
def test_no_new_scalar_without_the_right_question(monkeypatch, field):
    """未签发的字段、另一字段和附加动作均无法触达任何只读属性。"""
    monkeypatch.setattr(device, "_measure", Mock(side_effect=AssertionError))
    with pytest.raises(ValueError, match="范围"):
        status.read_requested((field,), "查一下本机内存")
    for text in ("", "查看本机系统构建号和关机"):
        reading = status.read_requested((field,), text)
        assert reading.status == "no_answer" and not reading.evidence


def _simulate(text):
    """与手机工作台相同的本机签发和公开补读步骤，不执行声音合成。"""
    plan = plan_turn(text)
    assert plan and plan.kind == "system"
    result = status.read_requested(plan.scope, plan.text)
    if result.status == "completed":
        safe = receipt(result.status, result.answer, public=True)
        assert safe.cloud == spoken_units(safe.local)
        if len(plan.scope) == 1:
            sample = status.sample(plan.scope[0], plan.text, result)
            recent = status_context(plan.scope, plan.text, sample, 10)
            assert plan_turn(recent.question).scope == plan.scope
    return result


@pytest.mark.parametrize("channel,field", [("输入", b"dIn "), ("输出", b"dOut")])
@pytest.mark.parametrize("transport,changed,word", [
    (b"bltn", False, "是内建设备"), (b"usb ", False, "不是内建设备"),
    (b"virt", False, ""), (b"grup", False, ""), (b"bltn", True, ""), (b"????", False, ""),
])
def test_audio_releases_only_a_default_route_boolean(monkeypatch, channel, field, transport, changed, word):
    """仅允许两次默认通道引用和一次传输类型查询。引用变化不沿用旧值。"""
    calls = []

    def get(handle, selector, scope):
        """未列明的名称、标识、录音、音量和静音选择器均应失败。"""
        calls.append((handle, selector, scope))
        assert scope == b"glob"
        if handle == 1 and selector == field:
            return 897 + (1 if changed and len(calls) > 1 else 0)
        assert handle == 897 and selector == b"tran"
        return int.from_bytes(transport, "big")

    monkeypatch.setattr(device, "_audio_number", lambda: get)
    result = _simulate(f"这台电脑默认的音频{channel}是内建的吗")
    assert len(calls) == 3
    assert "897" not in result.evidence + result.answer and "898" not in result.evidence + result.answer
    if word:
        assert channel + word in result.answer and "可能不同" in result.answer
    else:
        assert result.status == "no_answer" and not result.evidence


@pytest.mark.parametrize("internal,mirror,switched,width,success", [
    ({31}, False, False, 2560, True), ({31, 44}, False, False, 2560, False),
    (set(), False, False, 2560, False), ({31}, True, False, 2560, False),
    ({31}, False, True, 2560, False), ({31}, False, False, 0, False),
    ({31}, False, False, 65536, False),
])
def test_current_mode_excludes_external_mirrored_and_stale_frames(monkeypatch, internal, mirror, switched, width, success):
    """内屏不一定是主屏。合盖、镜像、屏幕更换、截断和异常尺寸均拒答。"""
    lists = []
    acquired = []
    released = []

    def active(limit, handles, size):
        """固定外屏在先，第二次核实时可模拟合盖或拔插。"""
        assert limit >= 2
        handles[0], handles[1] = 44, 53 if lists and switched else 31
        c.cast(size, c.POINTER(c.c_uint32))[0] = 2
        lists.append(True)
        return 0

    def copy(handle):
        """只允许唯一内屏获取当前模式，不能读取屏幕内容。"""
        assert handle == 31
        acquired.append(99)
        return 99

    mapping = {"CGGetActiveDisplayList": active, "CGDisplayIsBuiltin": lambda d: int(d in internal),
               "CGDisplayIsInMirrorSet": lambda d: int(mirror), "CGDisplayCopyDisplayMode": copy,
               "CGDisplayModeGetPixelWidth": lambda r: width, "CGDisplayModeGetPixelHeight": lambda r: 1664,
               "CGDisplayModeRelease": released.append}
    monkeypatch.setattr(device.c, "CDLL", lambda name: object())
    monkeypatch.setattr(device, "_function", lambda lib, name, *types: mapping[name])
    result = _simulate("查下这台电脑的内建显示屏分辨率")
    assert acquired == released
    if success:
        assert "2560乘1664像素" in result.answer and "当前显示模式" in result.answer
    else:
        assert result.status == "no_answer" and not result.evidence
        if not internal:
            assert "没有检测到活动的内建屏" in result.answer
        if mirror:
            assert "镜像显示" in result.answer
        assert "像素" not in result.answer and "合盖" not in result.answer


@pytest.mark.parametrize("line,expected", [
    ("97%; charged; (no estimate)", "已充满"), ("54%; charging; 1:33 remaining", "没有提示"),
    ("100%; AC attached; not charging", "没有提示"), ("100%; AC attached", ""),
    ("100%; unknown", ""), ("102%; charged", ""), ("100%; charged; (no estimate) present: false", ""),
    ("100%; charged; (no estimate)\n -InternalBattery-1 68%; charged", ""),
])
def test_full_charge_requires_system_flag(monkeypatch, line, expected):
    """充满标记、百分比与接入外接电源是三种读数。上游编号和未知文字不可回传。"""
    raw = f"Now drawing from 'AC Power'\n -InternalBattery-0 (id=359818) {line} present: true\n"
    run = Mock(return_value=SimpleNamespace(stdout=raw))
    monkeypatch.setattr(device.subprocess, "run", run)
    result = _simulate("笔记本的电池现在充满电了吗")
    assert run.call_count == 1 and run.call_args.args[0] == ["/usr/bin/pmset", "-g", "batt"]
    assert "359818" not in result.answer + result.evidence
    if expected:
        assert result.status == "completed" and expected in result.answer
    else:
        assert result.status == "no_answer" and not result.evidence


@pytest.mark.parametrize("build,valid", [
    ("24G308", True), ("25A1234d", True), ("14.5.1", False), ("TEST-123", False),
    ("24A234\nprivate-id", False), ("BUILD", False), ("22D55/extra", False),
])
def test_version_and_build_do_not_substitute_for_each_other(monkeypatch, build, valid):
    """同一次问版本和构建号时分别核对两项，缺项不能直接播报原始内核串。"""
    def run(args, **kwargs):
        """仅提供两个固定 sysctl 的假值。"""
        assert args[:2] == ["/usr/sbin/sysctl", "-n"]
        return SimpleNamespace(stdout={"kern.osproductversion": "14.6.3", "kern.osversion": build}[args[2]])

    monkeypatch.setattr(device.subprocess, "run", run)
    result = _simulate("请问电脑的系统版本和构建号分别是多少")
    assert "14.6.3" in result.answer
    if valid:
        assert result.status == "completed" and build in result.answer
    else:
        assert result.status == "partial" and build not in result.answer + result.evidence


@pytest.mark.parametrize("count,word", [(304, "还不到"), (305, "刚好达到"), (306, "已超过")])
def test_hundreds_are_not_percents(monkeypatch, count, word):
    """阈值保留数值和循环计数单位，不受第二问或系统电量影响。"""
    monkeypatch.setattr(device, "_battery_cycles", lambda: count)
    result = _simulate("我这笔记本的电池循环次数到三百零五回了没")
    assert str(count) in result.answer and word + "305次" in result.answer


@pytest.mark.parametrize("unit,amount", [("GB", "107.37GB"), ("GiB", "100.00GiB")])
def test_volume_units_survive_display_and_followup(monkeypatch, unit, amount):
    """系统数据卷按指定基数显示，追问不改变单位和卷，绝不转成整机硬盘总容量。"""
    disk = Mock(return_value=status.Reading("模拟。", f"磁盘字节数 {100 * 1024**3} 50000 80000", "completed"))
    monkeypatch.setattr(status, "_disk", disk)
    text = "帮我核实下这台电脑启动盘总容量，单位用" + unit
    result = _simulate(text)
    disk.assert_called_once_with(startup=True)
    assert amount in result.answer and "系统数据卷" in result.answer
    plan = plan_turn(text)
    recent = status_context(plan.scope, plan.text, None, 0)
    assert recent.question.endswith(unit.upper()) and _simulate(recent.question).answer == result.answer


def test_distinct_wireless_channels_and_shared_battery_clause(monkeypatch):
    """开关开启不能证明联网。第二项共用本机主语时也要逐项复核，禁止消失或越权。"""
    probe = Mock(side_effect=[(True,), (0, 0)])
    monkeypatch.setattr(device, "_objc_values", probe)
    assert "已开启" in _simulate("查一下这台苹果电脑无线网络开关状态").answer
    assert _simulate("我电脑这边连上无线局域网了没有").status == "partial"
    assert [key[0] for call in probe.call_args_list for key in call.args[3]] == [b"powerOn", b"interfaceMode", b"activePHYMode"]
    monkeypatch.setattr(device, "_sysctl", lambda field: {"pressure": "1"}[field])
    monkeypatch.setattr(device, "_battery_full", lambda: False)
    result = _simulate("读一下本机内存压力和电池是否充满")
    assert result.status == "completed" and "正常" in result.answer and "没有提示" in result.answer



@pytest.mark.parametrize("text", [
    "上次我想查一下电脑电量百分比", "上回你报过电脑开机时间和当前内存压力",
    "查一下其他人 Mac 的系统构建号和版本号分别是什么", "查下别人的笔记本内存压力",
    "查下朋友电脑默认的扬声器名字", "查下其他人查下苹果本电池循环次数是否达到三百次",
])
def test_past_or_third_party_report_is_not_a_fresh_system_query(text):
    """过去转述与第三方设备均不得当作当前系统状态，也不能将这类字段改由公网代查。"""
    plan = plan_turn(text)
    assert not current_reading(text)
    assert not plan or plan.kind not in {"system", "web"}


def test_context_and_fields_must_agree_even_with_software_or_power_context():
    """允许用户说明自己的用途，但不能据此操作应用或把提示换成另一个字段。"""
    assert current_reading("我准备导出一段视频，查一下我这台电脑启动盘还有多少能用吗")[1] == ("disk",)
    assert current_reading("你帮我对时，请把笔记本时间报到秒")[0].endswith("精确到秒")
    assert current_reading("给我读一下电脑电量百分比，我好决定要不要带线")[1] == ("battery",)
    assert current_reading("查下笔记本的电池百分比，我看用不用带充电器")[1] == ("battery",)
    assert current_reading("我想装个程序，帮我读一下电脑的时区设置") is None
    assert current_reading("我想装个程序，帮我在电脑上装好再查系统盘总容量") is None



@pytest.mark.parametrize("text", [
    "本金盘还剩多少空间", "手柄件量还剩多少", "耳机现在的店量还剩多少啊",
    "主盘里还剩多少可用空间", "这台设备点量剩余多少", "SD 卡上现在还有多少 GB",
    "相机内存卡还剩多少容量", "掌机还剩多少电", "笔记本磁 盘还剩多少G",
])
def test_live_remainder_with_imperfect_transcription_stays_offline(text):
    """不完整设备名和近音不能引入联网资格，也不能用网络替代现场读数。"""
    for phrase in (text, "查一下" + text, "帮我查一下" + text):
        assert device_context(phrase)
        assert not public_topic(phrase)
        plan = plan_turn(phrase)
        assert not plan or plan.kind in {"system", "clarify"}


@pytest.mark.parametrize("text", [
    "手柄电池还剩多少电时充电比较好", "笔记本电脑电池的保养方法",
    "相机剩余容量的计算原理", "地球上还剩多少淡水", "北京明天还有多少降水",
])
def test_remainder_questions_about_public_facts_are_not_local(text):
    """公开原理和日常提问不需要读数，不能一概当成设备操作。"""
    from src.tools.phone_readings import _LIVE_REMAINDER
    assert not _LIVE_REMAINDER.search(text)
