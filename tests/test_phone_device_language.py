"""本机扩展读数和授权回归。全部设备信息与命令回显均为合成样本。"""

from types import SimpleNamespace

import pytest

from src.brain.agent.phone_delivery import public_topic
from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import receipt
from src.tools import phone_device as device
from src.tools import phone_status as status
from src.tools.phone_followups import followup, status_context
from src.tools.phone_readings import corrected_read_fields, device_context, disk_requirement, read_fields


@pytest.mark.parametrize("question, field", [
    ("这台电脑当前运行的是哪个版本的macOS", "os_version"),
    ("我想核实一下，这台电脑装的是什么版本的系统？", "os_version"),
    ("本机用的是哪一颗处理器？", "chip"),
    ("这台电脑的 CPU 型号是什么？", "chip"),
    ("请看一下我的 Mac 用的是哪款 CPU", "chip"),
    ("请从本机的硬件信息里看一下处理器型号", "chip"),
    ("告诉我这台电脑用的是几核处理器？", "cpu_cores"),
    ("本机上有几个 CPU 核？", "cpu_cores"),
    ("电脑一共几核？", "cpu_cores"),
    ("这台电脑现在的CPU逻辑核心有几个", "cpu_cores"),
    ("帮我看看这台电脑的静音状态", "muted"),
    ("我这台笔记本的声音静音了没？", "muted"),
    ("我的Mac现在静音了吗？", "muted"),
    ("本机有没有外接显示器？", "external_display"),
    ("这台 Mac 有几个外置屏？", "external_display"),
    ("查一下电脑连接了多少台显示器", "external_display"),
    ("这台 Mac 内置电池的健康度还剩百分之多少？", "battery_health"),
    ("本机的电池健康状态正常吗", "battery_health"),
    ("查一下这台电脑的电池信息，看看最大容量是多少。", "battery_health"),
    ("这台电脑当前一共运行了多少个进程", "process_count"),
    ("查一下本机运行的进程有多少个？", "process_count"),
    ("现在电脑上有几个进程在跑", "process_count"),
    ("查一下这台机器有几个后台进程", "process_count"),
    ("电脑进程总数有多少", "process_count"),
    ("本机系统盘是多大的", "disk"),
    ("这台电脑启动盘容量总共有多少G", "disk"),
    ("当前电脑的操作系统版本号是多少", "os_version"),
    ("本机安装的系统版本是什么", "os_version"),
    ("现在的系统版本是多少？", "os_version"),
    ("麻烦查下我这台笔记本的电池循环次数", "battery_cycles"),
    ("这台 MacBook Pro 的电池现在循环了多少次？", "battery_cycles"),
    ("我的电脑电池充放电循环次数是多少", "battery_cycles"),
    ("电池循环次数有几次", "battery_cycles"),
    ("我这台电脑现在有没有在用交换空间？", "swap"),
    ("电脑当前用了多少交换内存？", "swap"),
    ("帮忙看看交换空间用了多少G", "swap"),
    ("本机的交换内存用上了吗，大概用了多少？", "swap"),
    ("当前内存压力大吗", "pressure"),
    ("请报一下电脑内存压力，现在是什么颜色？", "pressure"),
    ("本机现在的内存压力高不高？", "pressure"),
    ("查看本机的低电量模式状态", "low_power"),
    ("我电脑的低电量模式打开了吗", "low_power"),
    ("帮我看看这台Mac在用省电模式吗", "low_power"),
    ("这台笔记本有没有过热警告", "thermal"),
    ("本机当前热状态正常吗", "thermal"),
    ("哪个进程最占内存？", "process_memory"),
    ("电脑上哪个软件最吃内存？", "process_memory"),
    ("这台电脑内存占用最多的进程是哪一个", "process_memory"),
    ("现在电脑上哪个应用占用内存最多？", "process_memory"),
    ("现在这台电脑在用电池还是接着电源？", "battery"),
    ("我电脑是电池供电还是插着电源", "battery"),
    ("这台笔记本用的是外接电源还是电池", "battery"),
    ("我们这台电脑的磁盘使用率几成？", "disk"),
    ("帮我查一下硬盘够不够存一个10G的文件", "disk"),
    ("我要存一个十G的文件，本机硬盘够吗", "disk"),
    ("这台电脑现在的存储空间已经用掉几成了", "disk"),
    ("我这台电脑上还有多少空闲磁盘空间？", "disk"),
    ("本机已开机多久？", "boot"),
    ("从上回开机到现在，电脑一直开了多久？", "boot"),
    ("自从本次开机到现在，这台电脑一共运行了多久？", "boot"),
    ("咱们电脑里有多少物理内存，你查实际数值就好", "memory"),
    ("本机内存占用了多少，还剩多少？", "memory"),
    ("看一下这台电脑的处理器现在忙不忙，报个占用率", "cpu"),
])
def test_device_question_is_a_single_read(question, field):
    """完整语句直达唯一只读目标，签发不触发画面、联网、后台任务或其他指标。"""
    assert read_fields(question) == (field,)
    plan = plan_turn(question)
    assert plan and plan.kind == "system" and plan.scope == (field,)
    assert not (plan.view or plan.lookup or plan.background or plan.fields)
    assert device_context(question) and not public_topic(question)


@pytest.mark.parametrize("question, field", [
    ("别关程序啊，我只想知道这台电脑上哪个进程内存占得最多。", "process_memory"),
    ("不用重启，先告诉我电脑现在开没开省电模式。", "low_power"),
    ("不是查室外温度，我问的是本机有没有高温警告。", "thermal"),
    ("不是要查外面的气温，我想知道本机是否有过热降频的提示", "thermal"),
    ("别拍电脑屏幕了，直接读取本机状态，看看 CPU 占用是不是过半。", "cpu"),
    ("不要看屏幕，直接告诉我电脑硬盘用了多少。", "disk"),
    ("别截图，我只想知道电脑的处理器型号", "chip"),
    ("我不是要你拍机身上的字，读一下本机硬件信息，看看用的是哪一款芯片", "chip"),
    ("别上网，我只想知道这台 Mac 的 CPU 核心数", "cpu_cores"),
    ("先别联网查资料，你从这台电脑的系统信息里查一下有几个物理核心。", "cpu_cores"),
    ("我没有让你调整音量，单纯查一下笔记本是不是静音。", "muted"),
    ("我没让你重启，看看本机有没有外接屏。", "external_display"),
    ("请查一下这台电脑接了几台显示器，不需要打开摄像头。", "external_display"),
    ("我不需要购买建议，直接读本机电池信息，看看健康度怎么样。", "battery_health"),
    ("别把屏幕截图给我，直接说本机的系统盘一共多大。", "disk"),
    ("不用看活动监视器的截图，就报这台电脑的进程总数。", "process_count"),
])
def test_corrected_read_never_authorizes_discarded_action(question, field):
    """撤回拍摄或重启后，只识别余下的独立本机读数，不允许在任意位置裁去动作。"""
    assert corrected_read_fields(question) == (field,)
    plan = plan_turn(question)
    assert plan and plan.scope == (field,) and plan.kind == "system"
    assert not (plan.lookup or plan.view or plan.background)


@pytest.mark.parametrize("text", [
    "你听到他问本机系统版本是多少了吗", "我没让你查电池循环次数", "明早提醒我读电脑内存压力",
    "不要帮我查电脑上哪个应用占用内存最多", "我不是让你看这台电脑的低电量模式",
    "别拍电脑屏幕，直接读取本机状态，然后删除文件", "先不要关机，查一下别人电脑的内存占用",
    "别看屏幕，直接告诉我图片里这台计算机的电池循环次数", "不用重启，先告诉我明天的天气",
    "不是要查外面气温，我问的是本机天气软件里当前显示几度", "不用重启，我只想知道电脑系统版本，然后关机",
    "你直接帮我重启一下电脑吧", "请开启低电量模式", "电脑关闭省电模式", "把低电量模式关掉",
    "请在本机上启用低电量模式", "读出这个屏幕上的低电量模式状态", "把CPU使用率限制在百分之五十",
    "画面里这台电脑的内存压力是什么颜色", "看图，这个手机的电池循环次数是多少",
    "这张表中哪一个进程最占用内存", "截图上这个处理器的热状态是什么", "这台手机CPU占用过半了吗",
    "这块外接硬盘够放下二十G的视频吗", "我朋友电脑的系统版本是多少", "你觉得哪个应用最占用内存",
    "进程的驻留内存是什么意思", "怎么知道电脑上哪个程序内存用得最多", "解释内存压力的工作原理",
    "上网搜索内存压力的定义", "CPU 高负载的原理", "交换内存和物理内存有什么区别", "今天室外会过热吗",
    "帮我查电脑内存压力然后给人发短信", "看看这台电脑的电池循环次数再打开浏览器",
    "请联网查询本机内存压力", "哪个进程最占内存，顺便关掉它", "哪个进程最占内存和电量",
    "现在帮我导出个十二G的文件到数据盘", "下载二十G的文件到硬盘", "这个云盘还能放下十G的数据吗",
    "下周准备导出一个文件，电脑电量还够吗", "刚才问的是别查本机状态", "我这台电脑磁盘已经用了七成",
    "本机内存用了百分之九十", "这台机器的登录名是什么", "电脑的电池序列号能读出来吗",
    "帮我打开本机的静音状态", "把这台电脑静音", "取消本机静音", "本机开启静音",
    "你能不能设置本机静音", "给电脑接上显示器", "帮我连接电脑的外接屏", "这台电脑接外接显示器",
    "别查本机有没有外接显示器", "不需要你告诉我本机芯片型号", "我没让你查本机电池健康度",
    "我没让你调音量，也不需要告诉我本机是不是静音", "不用重启，先告诉我本机是不是静音，接着把音量调高",
    "不用开相机，直接告诉我屏幕上的处理器型号", "不要查本机，看看截图上这台电脑开了几个进程",
    "看我眼前这台电脑的外接显示器是什么品牌", "图片里这台 Mac 的 CPU 是几核的",
    "看屏幕右上角静音了吗", "不用联网，直接读本机电池信息，顺便拍张照",
    "朋友想知道本机用的什么芯片", "这台手机现在是不是静音了", "我想买的笔记本用了哪颗处理器",
    "上网查一下哪些电脑有外接显示器", "帮我查今天深圳天气，顺便看看本机开了多少进程",
    "什么是电池健康度", "本机的电池健康度太低了", "本机芯片的序列号", "电脑上所有进程叫什么名字",
    "明天让本机静音", "电脑的所有进程号和路径是什么", "电脑电池健康度多久会下降",
    "本机有几个进程，马上关掉最占内存的那个", "哪个进程最占内存，电脑磁盘总量多少",
])
def test_negative_examples_do_not_authorize_read(text):
    """转述、拒绝、外设、一般讨论、操作要求和带夹带动作的复合句均不产生系统计划。"""
    assert not corrected_read_fields(text) and not read_fields(text)
    plan = plan_turn(text)
    assert plan is None or plan.kind != "system"


@pytest.mark.parametrize("field, result, required", [
    ("os_version", "15.7.2", ("macOS", "15.7.2")),
    ("chip", "Apple M4 Max", ("芯片", "Apple M4 Max")),
    ("chip", "Intel(R) Core(TM) i7-9750H CPU @ 2.60GHz", ("酷睿", "i7-9750H")),
    ("cpu_cores", "10", ("10个物理核心",)),
    ("pressure", "1", ("正常", "绿色")),
    ("pressure", "2", ("警告", "黄色")),
    ("pressure", "4", ("危急", "红色")),
    ("swap", "total = 3072.00M used = 2048.00M free = 1024.00M (encrypted)", ("已用约2.0G", "还剩约1.0G")),
    ("swap", "total = 0.00M used = 0.00M free = 0.00M", ("没有使用",)),
])
def test_sanitized_device_output(monkeypatch, field, result, required):
    """受限命令只接固定标量，工具不将原始输出直接转发到语音。"""
    def run(command, **opts):
        """只允许读单项 sysctl，不读环境、网络或完整系统属性表。"""
        assert command == ["/usr/sbin/sysctl", "-n", device._SYSCTL[field]]
        assert opts['env'] == {"LC_ALL": "C"} and opts['timeout'] <= 2 and not opts.get("shell")
        return SimpleNamespace(stdout=result)

    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device.subprocess, "run", run)
    reading = status.read_requested((field,))
    assert reading.status == "completed"
    assert all(word in reading.answer for word in required)
    assert "encrypted" not in reading.answer + reading.evidence
    assert all(word in receipt(reading.status, reading.answer, public=True).cloud for word in required)


@pytest.mark.parametrize("field, bad", [
    ("pressure", "0"), ("pressure", "3"), ("os_version", "15.6\n标识甲"),
    ("swap", "total = 1024M used = 2048M free = 0M"),
    ("swap", "total = 100M used = 50M free = 51M"),
    ("swap", "total = 10M used = -1M free = 11M"), ("swap", "total = 10M used = 2M free = 8M 标识甲"),
])
def test_unknown_or_invalid_never_defaults_to_zero(monkeypatch, field, bad):
    """缺失、注入和自相矛盾的内核返回均拒收，不允许把未知冒充为低压力、零用量或已关闭。"""
    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device, "_sysctl", lambda name: bad)
    reading = status.read_status(field)
    assert reading.status == "no_answer" and not reading.evidence
    assert "没读到" in reading.answer and "标识甲" not in reading.answer


@pytest.mark.parametrize("field, value, token", [
    ("thermal", 0, "正常"), ("thermal", 2, "严重"), ("thermal", 3, "危急"),
    ("low_power", True, "已开启"), ("low_power", False, "未开启"),
    ("battery_cycles", 0, "循环0次"), ("battery_cycles", 108, "循环108次"),
    ("thermal", None, "没读到"), ("low_power", None, "没读到"), ("battery_cycles", None, "没读到"),
])
def test_states_without_names_or_machine_ids(monkeypatch, field, value, token):
    """代入合成系统状态验证零和缺失的区别，热状态不直接得出频率或温度。"""
    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device, "_battery_cycles", lambda: value)
    monkeypatch.setattr(device, "_power_state", lambda name: value)
    result = status.read_requested((field,))
    assert token in result.answer
    assert result.status == ("no_answer" if value is None else "completed")
    if field == "thermal" and value is not None:
        assert "无法确认是否降频" in result.answer


@pytest.mark.parametrize("allow,name,shown", [
    (False, "Safari", False), (True, "Safari", True), (True, "访达", True),
    (True, "私人脚本", False), (True, "Safari 额外内容", False),
])
def test_no_process_identity_in_shared_receipt(monkeypatch, allow, name, shown):
    """只有完全本地的独立问题可以使用固定简称，用量之外的原始内容不进入证据和追问。"""
    def peak(*, local_process):
        """模拟一个当前用户进程的内存峰值，不接触真实进程。"""
        assert local_process is allow
        return 3 * 1024 ** 3, name

    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device, "_current_peak", peak)
    reply = status.read_requested(("process_memory",), local_process=allow)
    assert ("3.0G" in reply.answer) and (name in reply.answer) is shown and name not in reply.evidence
    assert reply.status == ("completed" if shown else "partial")
    assert not status_context(("process_memory",), "哪个进程最占内存", None, 0)
    assert not status.sample("process_memory", "", reply)
    with pytest.raises(ValueError):
        status.read_requested(("process_memory", "battery"), local_process=True)


@pytest.mark.parametrize("question, amount, size", [
    ("准备导出个二十G的文件，本机系统盘空位还够吗？", "20G", 20 << 30),
    ("这台机器的硬盘还够存下一个三十G的视频吗", "30G", 30 << 30),
    ("本机磁盘还够放下一个2GB的文件吗", "2GB", 2_000_000_000),
    ("本机数据盘存得下一个100MiB的压缩包吗？", "100MIB", 100 << 20),
])
@pytest.mark.parametrize("delta, expected", [(-1, "不够"), (0, "正好够"), (1, "够")])
def test_fit_uses_unrounded_available_bytes(monkeypatch, question, amount, size, delta, expected):
    """一字节之差就能改变结论。按可用空间判断，不能把文件系统的保留空间误作可用。"""
    assert disk_requirement(question) == (size, amount)
    monkeypatch.setattr(status, "_disk", lambda **kw: status.Reading("", f"磁盘字节数 {200 << 30} {100 << 30} {size+delta}", "completed"))
    actual = status.read_requested(("disk",), question)
    assert amount+expected in actual.answer
    assert ("不够" in actual.answer) == (delta < 0)


@pytest.mark.parametrize("question, expected", [
    ("本机存储空间已经用掉几成了？", "已用比例约百分之40"),
    ("本机磁盘占用率是否超过五成", "低于百分之50"),
    ("电脑硬盘可用比例是多少", "可用比例约百分之55"),
    ("系统盘空闲比例过半了吗", "高于百分之50"),
])
def test_disk_ratio_keeps_operand_and_threshold(monkeypatch, question, expected):
    """可用和占用独立从同份数据计算。追问也保持同一比例，不与 G 数混合。"""
    monkeypatch.setattr(status, "_disk", lambda **kw: status.Reading("", "磁盘字节数 200 80 110", "completed"))
    assert plan_turn(question).scope == ("disk",)
    actual = status.read_status("disk", question)
    assert expected in actual.answer
    sample = status.sample("disk", question, actual)
    assert sample.percent and sample.value in (40, 55)
    follow = followup(status_context(("disk",), question, sample, 10), "现在呢")
    again = status.read_status("disk", follow.question)
    assert status.sample("disk", follow.question, again) == sample


def test_cancelled_camera_keeps_cpu_comparison(monkeypatch):
    """取消取景后仅进行半数阈值的 CPU 实测，不能把形如空闲比例的原始数字直接作为占用率。"""
    text = "别拍电脑屏幕了，直接读取本机状态，看看CPU占用是不是过半。"
    monkeypatch.setattr(status, "_load_snapshot", lambda field: "CPU usage: 44.0% user, 6.2% sys, 49.8% idle")
    monkeypatch.setattr(status, "get_system_info", lambda args: "")
    reply = status.read_requested(plan_turn(text).scope, text)
    assert "百分之50.2" in reply.answer and "高于百分之50" in reply.answer


@pytest.mark.parametrize("raw, expected, state", [
    ("Note: No thermal warning level has been recorded\nNote: No performance warning level has been recorded\n"
     "Note: No CPU power status has been recorded", "未记录过热或性能警告", "completed"),
    ("    CPU_Speed_Limit = 80", "速度上限为百分之80", "completed"),
    ("CPU_Speed_Limit = 110", "", "partial"),
    ("CPU_Speed_Limit = 90\nCPU_Speed_Limit = 100", "", "partial"),
    ("没有匹配内容", "", "partial"),
])
def test_thermal_warning_preserves_record_and_current_distinction(monkeypatch, raw, expected, state):
    """只在用户明确问警告时检查系统记录。速度限制不能说成实测核心温度或频率。"""
    calls = []

    def run(command, **options):
        """固定读热提示，不允许改变电源配置或把原始信息直接塞入答案。"""
        assert command == ["/usr/bin/pmset", "-g", "therm"]
        assert options["timeout"] == 2 and options["env"] == {"LC_ALL": "C"}
        calls.append(command)
        return SimpleNamespace(stdout=raw)

    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device.subprocess, "run", run)
    monkeypatch.setattr(device, "_power_state", lambda key: 0)
    assert status.read_status("thermal", "本机热状态如何").status == "completed" and not calls
    reply = status.read_status("thermal", "本机当前有降频的提示吗")
    assert len(calls) == 1 and reply.status == state
    assert expected in reply.answer and "无法确认是否降频" in reply.answer
    assert "CPU_Speed_Limit" not in reply.answer + reply.evidence


def test_startup_disk_and_user_disk_do_not_mix_when_repeating(monkeypatch):
    """明确启动卷才使用其固定位置。后续比较不得因主目录外置而换卷。"""
    seen = []

    def capacity(volume):
        """为主目录和启动卷模拟不同容量，响应和证据均不包含路径。"""
        seen.append(volume)
        available = 55 if volume == "/System/Volumes/Data" else 10
        return SimpleNamespace(total=100 << 30, used=40 << 30, free=available << 30)

    monkeypatch.setattr(status.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(status.os.path, "expanduser", lambda value: "/synthetic/home")
    monkeypatch.setattr(status.shutil, "disk_usage", capacity)
    ask = "本机系统盘够存下一个20G的文件吗"
    boot = status.read_status("disk", ask)
    assert "20G够" in boot.answer
    sample = status.sample("disk", ask, boot)
    again = followup(status_context(("disk",), ask, sample, 0), "现在呢")
    same = status.read_status("disk", again.question)
    other = status.read_status("disk", "本机硬盘够存一个20G的文件吗")
    assert "20G不够" in other.answer and "还差约10.0G" in other.answer
    assert "55.0G" in same.answer and seen == ["/System/Volumes/Data", "/System/Volumes/Data", "/synthetic/home"]
    assert "/" not in (boot.answer + boot.evidence + other.answer + other.evidence)


@pytest.mark.parametrize("text", [
    "系统盘放得下0G的文件吗", "本机磁盘有2,5G吗", "硬盘有2.5GB吗", "电脑还有二十G",
    "我准备导出一个20G的文件，本机磁盘够吗，顺便生成一份报告", "硬盘还剩1000个吗",
])
def test_disk_requirement_rejects_ambiguous_or_multiple_actions(text):
    """缺单位、小数转写、夹带动作和无问句的陈述都不能被解释为容量比较。"""
    assert disk_requirement(text) is None


@pytest.mark.parametrize("text,fields", [
    ("电脑用什么芯片和几核 CPU", ("chip", "cpu_cores")),
    ("这台电脑用的什么芯片，一共有多少个 CPU 核心", ("chip", "cpu_cores")),
    ("本机现在电池还有多少，健康度多少", ("battery", "battery_health")),
    ("这台电脑的内存占用了多少，芯片型号是什么？", ("memory", "chip")),
])
def test_shared_host_only_covers_explicit_measurements(text, fields):
    """共用一个明确的主语可以问多项，后项仍须符合完整的单项读取语法。"""
    assert read_fields(text) == fields
    plan = plan_turn(text)
    assert plan and plan.kind == "system" and plan.scope == fields
    assert not (plan.view or plan.lookup or plan.background)


@pytest.mark.parametrize("method,field,value,expected", [
    ("_muted", "muted", True, "已静音"),
    ("_muted", "muted", False, "未静音"),
    ("_muted", "muted", None, "没有返回"),
    ("_external_displays", "external_display", 0, "没有检测到"),
    ("_external_displays", "external_display", 2, "2台非内建显示器在线，可能包含虚拟屏"),
    ("_external_displays", "external_display", None, "没读到"),
])
def test_binary_and_count_states_keep_unknown_separate(monkeypatch, method, field, value, expected):
    """静音开关和外接屏认真区分没有设备、关闭、开启和读取失败。"""
    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device, method, lambda: value)
    actual = status.read_status(field)
    assert expected in actual.answer
    assert bool(actual.evidence) is (value is not None)
    assert actual.status == ("completed" if value is not None else "no_answer")


@pytest.mark.parametrize("raw,success", [
    ("Processes: 110 total, 10 running, 100 sleeping, 200 threads", True),
    ("Processes: 8 total, 0 running, 8 sleeping, 20 threads", True),
    ("Processes: 1 total, 2 running, 0 sleeping, 20 threads", False),
    ("Processes: 1 total, 1 running,\nProcesses: 2 total, 1 running,", False),
    ("Unknown", False),
])
def test_aggregate_count_uses_top_without_any_process_rows(monkeypatch, raw, success):
    """验证只要汇总且仅采一次，口头的后台不能误解为睡眠进程数。"""
    def run(command, **opts):
        """模拟 top，拒绝带有用户口述参数或非零进程表行数的命令。"""
        assert command == ["/usr/bin/top", "-l", "1", "-n", "0"]
        assert opts["env"] == {"LC_ALL": "C"} and not opts.get("shell")
        return SimpleNamespace(stdout=raw)

    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device.subprocess, "run", run)
    reply = status.read_status("process_count")
    assert bool(reply.evidence) is success
    if success:
        assert "前后台共" in reply.answer and "采样时" in reply.answer
    assert "sleeping" not in reply.answer + reply.evidence


def test_cpu_logical_and_physical_scope_preserved(monkeypatch):
    """逻辑和物理核心分别取数。追问沿用逻辑口径。"""
    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device, "_sysctl", lambda key: {"cpu_cores": "4", "logical_cpu": "8"}[key])
    query = "本机CPU有几个逻辑核心"
    current = status.read_status("cpu_cores", query)
    again = followup(status_context(("cpu_cores",), query, None, 0), "现在呢")
    assert "8个逻辑核心" in current.answer and plan_turn(again.question).scope == ("cpu_cores",)
    assert current == status.read_status("cpu_cores", again.question)
    assert "4个物理核心" in status.read_status("cpu_cores", "本机CPU有几个物理核心").answer


@pytest.mark.parametrize("field,value", [
    ("chip", "Apple M4 Pro /private/example"), ("chip", "Apple M4\n其他内容"), ("chip", "标识甲"),
    ("cpu_cores", "0"), ("cpu_cores", "-2"), ("cpu_cores", "128 h"), ("cpu_cores", "4\n8"),
])
def test_processor_unrecognized_values_stay_private(monkeypatch, field, value):
    """芯片名和核心数均使用闭集或数字语法，不能混入口述以外的设备详情。"""
    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device, "_sysctl", lambda key: value)
    result = status.read_status(field)
    assert result.status == "no_answer" and not result.evidence and value not in result.answer


@pytest.mark.parametrize("value,returncode,mode,expected", [
    (b"91%\n", 0, "", "91"), (b"100%", 0, "", "100"), (b"101%", 0, "", ""),
    (b"88% extra", 0, "", ""), (b"0%", 0, "", ""), (b"90%\n92%", 0, "", ""),
    (b"90%", 1, "", ""), (b"87%", 0, "source-error", ""), (b"89%", 0, "source-timeout", ""),
    (b"82%", 0, "filter-timeout", ""), (b"83%", 0, "missing-filter", ""),
])
def test_battery_health_single_key_and_cleanup(monkeypatch, value, returncode, mode, expected):
    """完整电源信息直通单键过滤器。任一端缺失或超时，必须回收上游且不能相信部分输出。"""
    import io
    import subprocess
    from contextlib import nullcontext

    closed = []
    source = SimpleNamespace(stdout=io.BytesIO(b"dummy"), poll=lambda: 0 if closed else None)

    def kill():
        """仅模拟终止本次启动的上游查询。"""
        closed.append("killed")

    def wait(timeout=None):
        """超时后必须先结束命令，再回收子进程。"""
        if mode == "source-timeout" and not closed:
            assert timeout == .5
            raise subprocess.TimeoutExpired("source", timeout)
        closed.append("waited")
        return int(mode == "source-error")

    def start(command, **options):
        """只允许最小化电源摘要，且不能读取终端或默认配置。"""
        assert command == ["/usr/sbin/system_profiler", "-detailLevel", "mini", "-timeout", "2", "-json", "SPPowerDataType"]
        assert options == dict(stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={"LC_ALL": "C"})
        return nullcontext(source)

    def run(command, **options):
        """确认只选最大容量百分比，拒绝扩大至电源详情、识别号或已用电量。"""
        assert command == ["/usr/bin/plutil", "-extract",
                           "SPPowerDataType.0.sppower_battery_health_info.sppower_battery_health_maximum_capacity",
                           "raw", "-o", "-", "-"]
        assert options == dict(stdin=source.stdout, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={"LC_ALL": "C"}, timeout=3)
        if mode == "filter-timeout":
            raise subprocess.TimeoutExpired("filter", 3)
        if mode == "missing-filter":
            raise FileNotFoundError()
        return SimpleNamespace(returncode=returncode, stdout=value)

    source.wait, source.kill = wait, kill
    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(subprocess, "Popen", start)
    monkeypatch.setattr(subprocess, "run", run)
    result = status.read_status("battery_health")
    assert closed[-1] == "waited"
    if expected:
        assert result.status == "completed" and "最大容量" in result.answer and "百分之" + expected in result.answer
    else:
        assert result.status == "no_answer" and not result.evidence and "系统设置" in result.answer


def test_platform_without_device_apis_does_not_guess(monkeypatch):
    """非 macOS 环境不加载特定平台的框架，也不退回其他设备的读数。"""
    monkeypatch.setattr(device.platform, "system", lambda: "Linux")
    monkeypatch.setattr(device, "_measure", lambda *args: pytest.fail("不应访问系统接口"))
    for field in device._MISSING:
        reply = status.read_status(field)
        assert reply.status == "no_answer" and not reply.evidence and "平台不支持" in reply.answer


@pytest.mark.parametrize("next_text,kind,value", [
    ("刚才多少来着", "总容量", 100), ("现在呢", "总容量", 100),
    ("还剩多少", "可用", 45), ("还剩多少百分比", "可用比例约", 45),
    ("占用率呢", "占用约", 40), ("已用的呢", "已用", 40),
])
def test_startup_total_and_followup_choose_same_volume(monkeypatch, next_text, kind, value):
    """总容量追问按总容量比较，改问已用或可用也保持同一卷，预留不能算到可用中。"""
    def disk(*, startup=False):
        """模拟百 G 启动盘，避免在测试时打开任何真实磁盘。"""
        assert startup
        return status.Reading("", f"磁盘字节数 {100 << 30} {40 << 30} {45 << 30}", "completed")

    monkeypatch.setattr(status, "_disk", disk)
    ask = "这台电脑的系统盘总共多大"
    first = status.sample("disk", ask, status.read_status("disk", ask))
    assert first.value == 100 and first.label == "系统数据卷总容量"
    next_ask = followup(status_context(("disk",), ask, first, 0), next_text).question
    assert plan_turn(next_ask).scope == ("disk",)
    other = status.sample("disk", next_ask, status.read_status("disk", next_ask))
    assert other.label == "系统数据卷" + kind and other.value == value
