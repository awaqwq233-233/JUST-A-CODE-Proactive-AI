"""macOS 额外只读指标。只从固定系统接口取明确字段，原始输出、进程编号与未许可的名称都不出模块。"""

import ctypes as c
import os
import platform
import re
import subprocess
import time

from .phone_status import Reading, _spoken_size


# 名称只做精确字节匹配，永不转述实际字符串、脚本名、路径、用户或参数。
_APPLICATIONS = {
    b"Finder": "访达", b"Safari": "Safari", b"Mail": "邮件", b"Preview": "预览",
    b"Notes": "备忘录", b"Photos": "照片", b"Terminal": "终端", b"Xcode": "Xcode",
    b"Music": "音乐", b"QuickTime Player": "QuickTime", b"Google Chrome": "Chrome",
    b"Firefox": "Firefox", b"firefox": "Firefox", b"Microsoft Edge": "Edge",
}
_SYSCTL = {"swap": "vm.swapusage", "os_version": "kern.osproductversion", "os_build": "kern.osversion",
           "pressure": "kern.memorystatus_vm_pressure_level", "chip": "machdep.cpu.brand_string",
           "cpu_cores": "hw.physicalcpu", "logical_cpu": "hw.logicalcpu", "model_id": "hw.model",
           "core_types": "hw.nperflevels",
           **{(level, prop): f"hw.perflevel{level}.{prop}"
              for level in range(4) for prop in ("name", "physicalcpu")}}
_MISSING = {
    "chip": "没读到芯片型号，可在关于本机中核对。",
    "cpu_cores": "没读到处理器核心数量，可在系统信息的硬件栏目核对。",
    "muted": "默认声音输出没有返回静音开关的状态，可在控制中心的声音栏目核对。",
    "external_display": "没读到当前在线的显示器数量，可在系统设置的显示器栏目核对。",
    "battery_health": "没有取得可比较的电池容量，可在系统设置的电池健康中核对。",
    "process_count": "没读到进程总数，可在活动监视器的处理器栏目核对。",
    "os_version": "没读到系统版本，可在关于本机中核对。",
    "os_build": "没读到系统构建号，可在关于本机中核对。",
    "screen_pixels": "无法确认唯一活动内建屏的显示模式，可在系统设置的显示器栏目核对。",
    "builtin_input": "无法确认默认声音输入是否内建，也无法判断应用实际用哪个麦克风。",
    "builtin_output": "无法确认默认声音输出是否内建，也无法判断应用实际用哪个扬声器。",
    "battery_full": "没有读到可核对的内置电池充满状态。",
    "battery_cycles": "没读到内置电池循环次数，可在系统信息的电源栏目核对。",
    "swap": "没读到交换空间用量，可在活动监视器的内存栏核对。",
    "pressure": "没读到内存压力等级，可在活动监视器的内存栏核对。",
    "thermal": "没读到系统热状态，无法确认是否存在过热提示。",
    "low_power": "没读到当前低电量模式，可在系统设置的电池栏目核对。",
    "process_memory": "没读到当前用户可访问的进程用量，可在活动监视器按内存排序。",
    "process_cpu": "没有可比较的处理器采样，可在活动监视器按 CPU 百分比排序。",
    "model_id": "没读到通用机型标识符，可在系统信息的硬件栏目核对。",
    "model_family": "没读到可核对的通用机型，可在关于本机中查看。",
    "core_types": "没有取得可核对的各类核心数，可在系统信息的硬件栏目核对。",
    "active_displays": "没读到活动显示器数量，可在系统设置的显示器栏目核对。",
    "volume": "默认输出没有返回音量设置，可在控制中心的声音栏目核对。",
    "wifi": "无法确认本机的无线连接状态，可在控制中心的无线局域网栏目核对。",
    "wifi_power": "无法确认无线网络开关状态，可在控制中心的无线局域网栏目核对。",
    "bluetooth": "当前权限或接口无法确认蓝牙开关，可在控制中心的蓝牙栏目核对。",
    "battery_elapsed": "系统未提供拔线时刻，无法计算离电使用时长。",
    "fan_speed": "当前接口读不到风扇转速，系统热状态也不能换算成每分钟转数。",
    "brightness": "当前接口读不到内置屏幕的亮度设置，可在控制中心的显示器栏目核对。",
}
_PRESSURE = {"1": "正常，对应绿色", "2": "警告，对应黄色", "4": "危急，对应红色"}
_THERMAL = {0: "正常", 1: "轻度升高", 2: "严重", 3: "危急"}
_PROFILE_FIELDS = {
    "model_family": ("SPHardwareDataType", "machine_name"),
    "battery_condition": ("SPPowerDataType", "sppower_battery_health_info.sppower_battery_health"),
    "battery_capacity": ("SPPowerDataType", "sppower_battery_health_info.sppower_battery_health_maximum_capacity"),
}
_MACHINE_NAMES = {name.encode("ascii"): name for name in (
    "MacBook", "MacBook Air", "MacBook Pro", "MacBook Neo", "Mac mini", "Mac Studio", "Mac Pro", "iMac", "iMac Pro",
)}
_PTR, _UINT = c.c_void_p, c.c_uint32


def _function(library, name, result, *types):
    """按平台头文件绑定固定 C 函数的返回值和每个参数，避免 64 位指针被隐式截断。"""
    return c.CFUNCTYPE(result, *types)((name, library))


def _battery_cycles():
    """按 IOPM.h 的 kIOPMPSCycleCountKey 取单个 CFNumber，不枚举设备字典或序列号。"""
    io = c.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
    cf = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    release = _function(cf, "CFRelease", None, _PTR)
    release_service = _function(io, "IOObjectRelease", c.c_int, _UINT)
    get_service = _function(io, "IOServiceGetMatchingService", _UINT, _UINT, _PTR)
    matching = _function(io, "IOServiceMatching", _PTR, c.c_char_p)(b"AppleSmartBattery")
    service = matching and get_service(0, matching)
    if not service:
        return None
    key = prop = None
    try:
        create = _function(cf, "CFStringCreateWithCString", _PTR, _PTR, c.c_char_p, _UINT)
        key = create(None, b"CycleCount", 0x08000100)
        if key:
            prop = _function(io, "IORegistryEntryCreateCFProperty", _PTR, _UINT, _PTR, _PTR, _UINT)(service, key, None, 0)
        if not prop or _function(cf, "CFGetTypeID", c.c_ulong, _PTR)(prop) != _function(cf, "CFNumberGetTypeID", c.c_ulong)():
            return None
        value = c.c_int64()
        # kCFNumberSInt64Type = 4。既不接收截断的值，也不把传感器不可用当作零。
        ok = _function(cf, "CFNumberGetValue", c.c_bool, _PTR, c.c_long, _PTR)(prop, 4, c.byref(value))
        return value.value if ok and 0 <= value.value <= 99999 else None
    finally:
        if prop:
            release(prop)
        if key:
            release(key)
        release_service(service)


def _profile_scalar(field):
    """最小摘要直通 plutil。每次只抽取一种固定标量，任一工具失败都丢弃结果并回收子进程。"""
    if field not in _PROFILE_FIELDS:
        raise ValueError("未知系统摘要字段")
    section, attribute = _PROFILE_FIELDS[field]
    report = ["/usr/sbin/system_profiler", "-detailLevel", "mini", "-timeout", "2", "-json", section]
    scalar = ["/usr/bin/plutil", "-extract", f"{section}.0.{attribute}", "raw"]
    if field != "battery_capacity":
        scalar += ["-expect", "string"]
    scalar += ["-o", "-", "-"]
    options = dict(stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={"LC_ALL": "C"})
    with subprocess.Popen(report, stdin=subprocess.DEVNULL, **options) as source:
        try:
            result = subprocess.run(scalar, stdin=source.stdout, timeout=3, **options)
            source.stdout.close()
            if result.returncode or source.wait(timeout=.5):
                return None
        finally:
            if source.poll() is None:
                source.kill()
                source.wait()
    return result.stdout


def _machine_name():
    """只取系统提供的通用商品系列。原始字符串永不转述，陌生名称和额外行均不采信。"""
    try:
        name = _profile_scalar("model_family")
    except (OSError, subprocess.SubprocessError):
        return None
    if type(name) is bytes:
        return _MACHINE_NAMES.get(name.removesuffix(b"\n"))
    return None


def _battery_scalar(*, condition):
    """电池请求只能选择原有健康枚举或最大容量百分比。"""
    return _profile_scalar("battery_condition" if condition else "battery_capacity")


def _battery_health():
    """只回答系统报告的最大容量百分比，不能用当前电量、循环数或检修建议换算。"""
    if value := re.fullmatch(rb"([1-9]\d?|100)%\n?", _battery_scalar(condition=False) or b""):
        percent = int(value[1])
        return Reading(f"系统报告内置电池最大容量为新电池的百分之{percent}。", f"电池最大容量 {percent}%", "completed")
    return None


def _battery_condition():
    """逐项比对系统电池健康枚举。仅有供电能力等级时不能断言系统给出了维修建议。"""
    values = {
        b"Good": "正常", b"Normal": "正常",
        b"Check Battery": "建议检修", b"Service Battery": "建议检修", b"Service Recommended": "建议检修",
        b"Replace Soon": "建议尽快更换", b"Replace Now": "建议立即更换",
        b"Permanent Battery Failure": "永久故障，需更换",
        b"Fair": "可以供电但容量受限", b"Poor": "供电能力差",
    }
    value = (_battery_scalar(condition=True) or b"").removesuffix(b"\n")
    if label := values.get(value):
        note = "，尚无法确认是否有检修提示" if value in (b"Fair", b"Poor") else ""
        answer = "系统报告内置电池" + label + note + "。"
        if label == "正常":
            answer = "系统报告内置电池健康状态正常。"
        elif label.startswith("建议"):
            answer = "系统" + label + "内置电池。"
        return Reading(answer, "电池健康状态 " + label, "partial" if note else "completed")
    return None


def _audio_number():
    """绑定只读 CoreAudio 属性接口。对象引用仅限本次函数调用，禁止读取设备名或音频。"""
    audio = c.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
    get = _function(audio, "AudioObjectGetPropertyData", c.c_int32, _UINT, _PTR, _UINT, _PTR, _PTR, _PTR)

    def number(identifier, selector, scope, kind=_UINT, reader=get):
        """CoreAudio 的 AudioObjectPropertyAddress 由两个四字符码和主元素编号组成。"""
        address = (_UINT * 3)(int.from_bytes(selector, "big"), int.from_bytes(scope, "big"), 0)
        value, size = kind(), _UINT(c.sizeof(kind))
        if reader(identifier, address, 0, None, c.byref(size), c.byref(value)) == 0 and size.value == c.sizeof(kind):
            return value.value
        return None

    return number


def _builtin_audio(*, input_channel):
    """只判定系统默认通道的传输类别。聚合、虚拟和未识别的类型不推测实际物理线路。"""
    number = _audio_number()
    selector = b"dIn " if input_channel else b"dOut"
    channel = number(1, selector, b"glob")
    if not channel:
        return None
    transport = number(channel, b"tran", b"glob")
    if channel != number(1, selector, b"glob"):
        return None
    if transport == int.from_bytes(b"bltn", "big"):
        return True
    if transport in {int.from_bytes(code, "big") for code in
                     (b"usb ", b"blue", b"blea", b"hdmi", b"dprt", b"thun", b"airp", b"1394")}:
        return False
    return None


def _output(*, volume):
    """只读默认输出的一项主控制值。输出切换时舍弃读数，不取设备名、输入或音频。"""
    number = _audio_number()
    output = number(1, b"dOut", b"glob")
    if not output:
        return None
    if volume:
        value = number(output, b"volm", b"outp", c.c_float)
        if value is None:
            toolbox = c.CDLL("/System/Library/Frameworks/AudioToolbox.framework/AudioToolbox")
            reader = _function(toolbox, "AudioHardwareServiceGetPropertyData", c.c_int32,
                               _UINT, _PTR, _UINT, _PTR, _PTR, _PTR)
            value = number(output, b"vmvc", b"outp", c.c_float, reader)
    else:
        value = number(output, b"mute", b"outp")
    return value if output == number(1, b"dOut", b"glob") else None


def _muted():
    """只读主静音开关，不能用零音量推断静音。"""
    flag = _output(volume=False)
    return bool(flag) if flag in (0, 1) else None


def _active_displays():
    """按 CoreGraphics 契约传空列表，只取参与绘制的显示器总数，不枚举显示器。"""
    graphics = c.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    active = _function(graphics, "CGGetActiveDisplayList", c.c_int32, _UINT, _PTR, _PTR)
    size = _UINT()
    if active(0, None, c.byref(size)) == 0 and size.value <= 128:
        return size.value
    return None


def _external_displays():
    """只数在线且非内建的显示设备。镜像与虚拟屏也可能在线，不将计数等同于线缆连接。"""
    graphics = c.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    online = _function(graphics, "CGGetOnlineDisplayList", c.c_int32, _UINT, _PTR, _PTR)
    builtin = _function(graphics, "CGDisplayIsBuiltin", _UINT, _UINT)
    displays, size = (_UINT * 32)(), _UINT()
    if online(len(displays), displays, c.byref(size)) or not 0 < size.value < len(displays):
        return None
    handles = displays[:size.value]
    if not all(handles) or len(set(handles)) != len(handles):
        return None
    kinds = [builtin(handle) for handle in handles]
    return kinds.count(0) if all(v in (0, 1) for v in kinds) else None


def _screen_pixels():
    """仅取唯一活动内建屏当前模式的像素尺寸。镜像、切换或无内建屏时不读主屏代替。"""
    graphics = c.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    active = _function(graphics, "CGGetActiveDisplayList", c.c_int32, _UINT, _PTR, _PTR)
    builtin = _function(graphics, "CGDisplayIsBuiltin", _UINT, _UINT)
    mirrored = _function(graphics, "CGDisplayIsInMirrorSet", _UINT, _UINT)
    copy = _function(graphics, "CGDisplayCopyDisplayMode", _PTR, _UINT)
    width = _function(graphics, "CGDisplayModeGetPixelWidth", c.c_size_t, _PTR)
    height = _function(graphics, "CGDisplayModeGetPixelHeight", c.c_size_t, _PTR)
    release = _function(graphics, "CGDisplayModeRelease", None, _PTR)

    def panel():
        """只在单一且未镜像的内建屏可用时返回临时引用，不触碰显示器名称或画面。"""
        displays, size = (_UINT * 32)(), _UINT()
        if active(len(displays), displays, c.byref(size)) or not 0 < size.value < len(displays):
            return None
        handles = displays[:size.value]
        if not all(handles) or len(set(handles)) != len(handles):
            return None
        kinds = [builtin(handle) for handle in handles]
        if not all(kind in (0, 1) for kind in kinds):
            return None
        internal = [handle for handle, kind in zip(handles, kinds) if kind]
        if not internal:
            return "inactive", tuple(handles)
        if len(internal) == 1:
            state = mirrored(internal[0])
            if state == 0:
                return internal[0]
            if state == 1:
                return "mirrored", internal[0]
        return None

    screen = panel()
    if isinstance(screen, tuple):
        # 两次枚举一致才说明原因。不能由“没有活动内屏”推断机器型号、是否合盖或外屏分辨率。
        return screen[0] if panel() == screen else None
    mode = screen and copy(screen)
    if not mode:
        return None
    try:
        pixels = width(mode), height(mode)
        if all(type(v) is int and 0 < v <= 65535 for v in pixels) and screen == panel():
            return pixels
    finally:
        release(mode)
    return None


def _process_count():
    """top 固定不列进程，仅检查总数和运行数。后台口语不等于系统的睡眠或运行状态。"""
    raw = subprocess.run(["/usr/bin/top", "-l", "1", "-n", "0"], capture_output=True, check=True,
                         timeout=3, env={"LC_ALL": "C"}, encoding="ascii", errors="replace").stdout
    counts = re.findall(r"^Processes:\s+([1-9]\d{0,5}) total,\s+(\d{1,6}) running,", raw, re.M)
    if len(counts) == 1:
        total, running = map(int, counts[0])
        if running <= total:
            return Reading(f"本机前后台共{total}个进程，采样时{running}个处于运行状态。",
                           f"进程总数 {total} 运行中 {running}", "completed")
    return None


def _objc_values(framework, class_name, accessors, properties):
    """沿固定公开选择器读取标量。检查系统是否实现每一项，只允许数值离开本地释放池。"""
    foundation = c.CDLL("/System/Library/Frameworks/Foundation.framework/Foundation")
    library = c.CDLL(f"/System/Library/Frameworks/{framework}.framework/{framework}")
    objc = c.CDLL("/usr/lib/libobjc.A.dylib")
    klass = _function(objc, "objc_getClass", _PTR, c.c_char_p)
    selector = _function(objc, "sel_registerName", _PTR, c.c_char_p)
    send = _function(objc, "objc_msgSend", _PTR, _PTR, _PTR)
    supported = _function(objc, "objc_msgSend", c.c_bool, _PTR, _PTR, _PTR)
    pool = send(klass(b"NSAutoreleasePool"), selector(b"new"))
    try:
        obj = klass(class_name)
        for method in accessors:
            target = selector(method)
            if not obj or not supported(obj, selector(b"respondsToSelector:"), target):
                return None
            obj = send(obj, target)
        result = []
        for method, kind in properties:
            target = selector(method)
            if not obj or not supported(obj, selector(b"respondsToSelector:"), target):
                return None
            result.append(_function(objc, "objc_msgSend", kind, _PTR, _PTR)(obj, target))
        return tuple(result)
    finally:
        if pool:
            _function(objc, "objc_msgSend", None, _PTR, _PTR)(pool, selector(b"drain"))
        del library, foundation


def _power_state(field):
    """从 NSProcessInfo 查询当前生效的低电量开关或系统热状态，不借用预设值。"""
    prop = {"low_power": (b"isLowPowerModeEnabled", c.c_bool), "thermal": (b"thermalState", c.c_long)}[field]
    values = _objc_values("Foundation", b"NSProcessInfo", (b"processInfo",), (prop,))
    return values[0] if values else None


def _bluetooth():
    """仅在 CBManager 已授权时读取控制器电源，不构造蓝牙管理器、不请求权限、不列举外设。"""
    if _objc_values("CoreBluetooth", b"CBManager", (), ((b"authorization", c.c_long),)) != (3,):
        return None
    power = _objc_values("IOBluetooth", b"IOBluetoothHostController", (b"defaultController",),
                         ((b"powerState", c.c_int),))
    return bool(power[0]) if power in ((0,), (1,)) else None


def _wifi():
    """同一默认接口须处于客户端模式且有活动物理链路。无关联与读失败共用零值，不能据此断言已断开。"""
    values = _objc_values("CoreWLAN", b"CWWiFiClient", (b"sharedWiFiClient", b"interface"),
                          ((b"interfaceMode", c.c_long), (b"activePHYMode", c.c_long)))
    if values and values[0] == 1 and 1 <= values[1] <= 7:
        return Reading("本机已连接无线网络，未检测互联网是否可用。", "无线网络客户端已关联", "completed")
    if values == (0, 0):
        return Reading("系统没有报告活动无线连接，暂时无法区分未连接和读数缺失。", "未报告活动无线连接", "partial")
    return None


def _wifi_power():
    """仅读默认无线接口的电源布尔值。开关、网络关联与外网可用性不能互相推断。"""
    values = _objc_values("CoreWLAN", b"CWWiFiClient", (b"sharedWiFiClient", b"interface"),
                          ((b"powerOn", c.c_bool),))
    if not values or len(values) != 1 or type(values[0]) is not bool:
        return None
    state = "已开启" if values[0] else "已关闭"
    return Reading(f"本机无线网络开关{state}。", "无线开关 " + state, "completed")


class _TaskInfo(c.Structure):
    """macOS sys/proc_info.h 的 proc_taskinfo。只用驻留字节或进程总用户态和内核态时间。"""

    _fields_ = [("virtual", c.c_uint64), ("resident", c.c_uint64),
                ("times", c.c_uint64 * 4), ("counters", c.c_int32 * 12)]


def _cpu_intervals(sample, logical):
    """在任务线程内复测同一批进程。两次计数与实际采样间隔同用 Mach 时基，忽略消失和异常记录。"""
    start = {pid: (ticks, stamp) for pid, ticks, stamp in sample()}
    if not start:
        return
    time.sleep(.3)
    for pid, ticks, stamp in sample():
        if pid not in start:
            continue
        previous, then = start[pid]
        if ticks > previous and stamp > then:
            rate = (ticks - previous) * 100 / (stamp - then)
            if rate <= logical * 100:
                yield pid, rate


def _current_peak(*, local_process, cpu=False):
    """按有效用户限定同一临时 PID 缓冲。只在明确许可的本地路径取唯一最大项的受限简称。"""
    uid = os.geteuid()
    if not uid:
        return None
    lib = c.CDLL("/usr/lib/libproc.dylib")
    listing = _function(lib, "proc_listpids", c.c_int, _UINT, _UINT, _PTR, c.c_int)
    info = _function(lib, "proc_pidinfo", c.c_int, c.c_int, c.c_int, c.c_uint64, _PTR, c.c_int)
    # PROC_UID_ONLY 和 PROC_PIDTASKINFO 是 libproc 中两组独立的枚举。
    uid_only, task_info = 4, 4
    pids = (c.c_int * 8192)()
    used = listing(uid_only, uid, pids, c.sizeof(pids))
    if not 0 < used < c.sizeof(pids) or used % c.sizeof(c.c_int):
        return None
    task = _TaskInfo()
    if cpu:
        cores = _sysctl("logical_cpu")
        if not re.fullmatch(r"[1-9]\d{0,3}", cores):
            return None
        clock = _function(c.CDLL("/usr/lib/libSystem.B.dylib"), "mach_absolute_time", c.c_uint64)

    def sample():
        """不增列新进程，也不累加已包含在总时间中的存活线程时间。"""
        for index in range(used // c.sizeof(c.c_int)):
            pid = pids[index]
            if pid <= 0 or info(pid, task_info, 0, c.byref(task), c.sizeof(task)) != c.sizeof(task):
                continue
            if cpu:
                yield pid, task.times[0] + task.times[1], clock()
            else:
                yield pid, task.resident, None

    peak, winner = 0, None
    values = _cpu_intervals(sample, int(cores)) if cpu else ((pid, rss) for pid, rss, _ in sample())
    for pid, value in values:
        if value > peak:
            peak, winner = value, pid
        elif value == peak:
            winner = None
    if not peak:
        return None
    label = ""
    if local_process is True and winner:
        buf = c.create_string_buffer(128)
        size = _function(lib, "proc_name", c.c_int, c.c_int, _PTR, _UINT)(winner, buf, c.sizeof(buf))
        if 0 < size == len(buf.value) < c.sizeof(buf) - 1:
            label = _APPLICATIONS.get(buf.value, "")
    return peak, label


def _sysctl(field):
    """命令、参数和环境固定。只读指定公开标量，禁止传递提问文本或路径。"""
    return subprocess.run(["/usr/sbin/sysctl", "-n", _SYSCTL[field]], capture_output=True, check=True, text=True,
                          timeout=2, env={"LC_ALL": "C"}, encoding="ascii", errors="replace").stdout.strip()


def _core_types():
    """只读已公布的各级分类和物理核心数。分类名、层数或合计不可信时不按层级顺序猜测。"""
    labels = {"Performance": "性能", "Efficiency": "能效", "Super": "超级", "Prime": "高性能"}
    levels, total = _sysctl("core_types"), _sysctl("cpu_cores")
    if levels not in {"1", "2", "3", "4"} or not re.fullmatch(r"[1-9]\d{0,3}", total):
        return None
    counts = {}
    for index in range(int(levels)):
        label = labels.get(_sysctl((index, "name")))
        count = _sysctl((index, "physicalcpu"))
        if not label or label in counts or not re.fullmatch(r"[1-9]\d{0,3}", count):
            return None
        counts[label] = int(count)
    if sum(counts.values()) != int(total):
        return None
    groups = "、".join(f"{value}个{label}核心" for label, value in counts.items())
    return Reading(f"本机共有{total}个物理核心，系统分类为{groups}。", f"物理核心 {total} {groups}", "completed")


def _battery_full():
    """沿用 pmset 一次采样。充满与否只认系统标记，仍在充电时保留同一行的明确状态。"""
    raw = subprocess.run(["/usr/bin/pmset", "-g", "batt"], capture_output=True, check=True, text=True,
                         timeout=2, env={"LC_ALL": "C"}, encoding="ascii", errors="replace").stdout
    from .system_info import internal_battery
    item = internal_battery(raw)
    if (not item or not item.confirmed or not item.source or len(raw.splitlines()) != 2
            or (item.source == "电池") != (item.state == "discharging")):
        return None
    if item.state == "charged":
        return True
    return {"charging": "充电中", "finishing charge": "充电中", "discharging": "放电中",
            "not charging": "未充电"}.get(item.state)


def _power_source():
    """当前供电来源仅作补充，禁止把剩余使用时间或开机时长当作已拔线时长。"""
    from .system_info import get_system_info
    raw = get_system_info({"info_type": "battery", "supply": True})
    sources = re.findall(r"^供电来源：(外接电源|电池)$", raw, re.M)
    if len(sources) != 1:
        return None
    return Reading(f"目前由{sources[0]}供电。" + _MISSING["battery_elapsed"], "供电来源 " + sources[0], "partial")


def _swap(raw):
    """按同一份内核统计核对总量、已用和可用交换空间，空设备与读取失败分开处理。"""
    match = re.fullmatch(r"total\s*=\s*(\d{1,9}(?:\.\d{1,3})?)M\s+used\s*=\s*(\d{1,9}(?:\.\d{1,3})?)M"
                         r"\s+free\s*=\s*(\d{1,9}(?:\.\d{1,3})?)M(?:\s+\(encrypted\))?", raw)
    if not match:
        return None
    total, used, free = map(float, match.groups())
    if max(used, free) > total or abs(used + free - total) > .02:
        return None
    text = "本机交换空间已用" + _spoken_size(used / 1024) if used else "本机目前没有使用交换空间"
    if total:
        text += "，已分配的交换空间还剩" + _spoken_size(free / 1024)
    return Reading(text + "。", f"交换空间已用 {used:g} MiB 可用 {free:g} MiB", "completed")


def _thermal_notice():
    """只采纳 pmset 明确给出的警告记录。速度上限属于最近记录，不代表实时频率。"""
    try:
        raw = subprocess.run(["/usr/bin/pmset", "-g", "therm"], capture_output=True, check=True, text=True,
                             timeout=2, env={"LC_ALL": "C"}, encoding="ascii", errors="replace").stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    rows = [s.strip() for s in raw.splitlines() if s.strip()]
    if rows and set(rows) <= {
            "Note: No thermal warning level has been recorded",
            "Note: No performance warning level has been recorded",
            "Note: No CPU power status has been recorded"} and all(
            f"Note: No {kind} warning level has been recorded" in rows for kind in ("thermal", "performance")):
        return "系统未记录过热或性能警告。"
    limits = re.findall(r"^[ \t]*CPU_Speed_Limit[ \t]*=[ \t]*(\d{1,3})[ \t]*$", raw, re.M)
    if len(limits) == 1 and 0 < int(limits[0]) <= 100:
        return f"最近记录的CPU速度上限为百分之{int(limits[0])}。"
    return ""


def _measure(field, local_process, warnings, logical):
    """只读一项，并从封闭状态、数值或受限简称重建短答，不保留命令回显。"""
    if field == "os_build":
        build = _sysctl(field)
        if re.fullmatch(r"[1-9][0-9][A-Z][0-9]{1,6}[a-z]?", build):
            return Reading(f"本机 macOS 构建号是 {build}。", "系统构建号 " + build, "completed")
    if field == "screen_pixels":
        size = _screen_pixels()
        if size == "inactive":
            return Reading("当前没有检测到活动的内建屏。点亮内屏后就能查它的分辨率。", "", "no_answer")
        if size == "mirrored":
            return Reading("内建屏正在镜像显示，无法单独核对它的分辨率。", "", "no_answer")
        if size:
            return Reading(f"内建屏当前显示模式是{size[0]}乘{size[1]}像素。", f"内建屏模式 {size[0]}×{size[1]}", "completed")
    if field in {"builtin_input", "builtin_output"}:
        channel = "输入" if field == "builtin_input" else "输出"
        result = _builtin_audio(input_channel=field == "builtin_input")
        if type(result) is bool:
            state = "是" if result else "不是"
            return Reading(f"系统默认声音{channel}{state}内建设备。应用实际使用的通道可能不同。",
                           f"默认声音{channel}内建 " + ("是" if result else "否"), "completed")
    if field == "battery_full":
        result = _battery_full()
        if type(result) is str and result in {"充电中", "放电中", "未充电"}:
            return Reading(f"电池{result}，系统没有提示已充满。", "内置电池充满标记 否，" + result, "completed")
        if type(result) is bool:
            answer = "系统报告内置电池已充满。" if result else "系统当前没有提示内置电池已充满。"
            return Reading(answer, "内置电池充满标记 " + ("是" if result else "否"), "completed")
    if field == "core_types":
        return _core_types()
    if field in {"model_id", "model_family"}:
        if field == "model_family" and (family := _machine_name()):
            return Reading(f"这台电脑的机型是 {family}。", "通用机型 " + family, "completed")
        model = _sysctl("model_id")
        if match := re.fullmatch(r"(Mac(?:Book(?:Air|Pro)?|Pro|mini|Studio)?|iMac(?:Pro)?)[1-9][0-9]?,[1-9][0-9]?", model):
            if field == "model_family":
                family = {"MacBookAir": "MacBook Air", "MacBookPro": "MacBook Pro", "Macmini": "Mac mini",
                          "MacPro": "Mac Pro", "MacStudio": "Mac Studio", "iMacPro": "iMac Pro"}.get(match[1], match[1])
                if family == "Mac":
                    return Reading(f"通用机型标识符是 {model}，仅凭这个标识还无法确认商品名。", "机型 " + model, "partial")
                return Reading(f"这台电脑属于 {family} 系列，通用机型标识符是 {model}。", "机型 " + model, "completed")
            return Reading(f"本机的通用机型标识符是 {model}。", "机型 " + model, "completed")
    if field == "active_displays":
        count = _active_displays()
        if type(count) is int and 0 <= count <= 128:
            return Reading(f"系统当前有{count}个活动显示器，镜像屏可能合并计数。", f"活动显示器 {count}", "completed")
    if field == "volume":
        value = _output(volume=True)
        if type(value) is float and 0 <= value <= 1:
            level = round(value * 100, 1)
            return Reading(f"默认输出音量设置为百分之{level:g}。", f"默认输出音量 {level:g}%", "completed")
    if field == "wifi":
        return _wifi()
    if field == "wifi_power":
        return _wifi_power()
    if field == "bluetooth":
        enabled = _bluetooth()
        if type(enabled) is bool:
            state = "已开启" if enabled else "已关闭"
            return Reading(f"本机蓝牙{state}。", "蓝牙 " + state, "completed")
    if field == "battery_elapsed":
        return _power_source()
    if field == "process_cpu":
        if peak := _current_peak(local_process=local_process, cpu=True):
            value, name = peak
            name = name if local_process and name in _APPLICATIONS.values() else ""
            who = f"CPU占用最高的是{name}，" if name else "单个进程CPU占用最高"
            rate = f"约百分之{round(value, 1):g}" if value >= .1 else "不到百分之零点一"
            return Reading(f"当前用户可读进程中，{who}{rate}，按单核百分之百计算。", f"最高单进程CPU占用 {rate}",
                           "completed" if name else "partial")
    if field == "chip":
        model = _sysctl(field)
        if re.fullmatch(r"Apple [MA]\d{1,2}(?: Pro| Max| Ultra)?", model):
            return Reading(f"本机芯片是{model}。", model, "completed")
        if processor := re.fullmatch(r"Intel\(R\) Core\(TM\) (i[3579]-\d{4,5}[A-Z]{0,3}) CPU @ \d+\.\d+GHz", model):
            return Reading(f"本机处理器是英特尔酷睿{processor[1]}。", processor[1], "completed")
    elif field == "cpu_cores":
        value = _sysctl("logical_cpu" if logical else field)
        if re.fullmatch(r"[1-9]\d{0,3}", value):
            kind = "逻辑" if logical else "物理"
            return Reading(f"本机处理器有{value}个{kind}核心。", kind + "核心数 " + value, "completed")
    elif field == "battery_health":
        return _battery_health()
    elif field == "process_count":
        return _process_count()
    elif field == "muted":
        if (enabled := _muted()) is not None:
            text = "已静音" if enabled else "未静音"
            return Reading("本机默认声音输出" + text + "。", "输出" + text, "completed")
    elif field == "external_display":
        if (external := _external_displays()) is not None:
            answer = (f"当前有{external}台非内建显示器在线，可能包含虚拟屏。" if external
                      else "当前没有检测到在线的外接显示器。")
            return Reading(answer, f"在线非内建显示器数量 {external}", "completed")
    if field == "swap":
        return _swap(_sysctl(field))
    if field == "os_version":
        version = _sysctl(field)
        if re.fullmatch(r"[1-9]\d?\.\d{1,2}(?:\.\d{1,2})?", version):
            return Reading(f"本机系统是 macOS {version}。", "macOS " + version, "completed")
    elif field == "pressure":
        if state := _PRESSURE.get(_sysctl(field)):
            return Reading("系统报告内存压力" + state + "。颜色按等级说明。", "内存压力 " + state, "completed")
    elif field == "low_power":
        enabled = _power_state(field)
        if type(enabled) is bool:
            state = "已开启" if enabled else "未开启"
            return Reading(f"本机当前{state}低电量模式。", "低电量模式 " + state, "completed")
    elif field == "thermal":
        value = _power_state(field)
        if type(value) is int and (state := _THERMAL.get(value)):
            note = _thermal_notice() if warnings else ""
            answer = f"当前系统热状态{state}。{note}仅凭热状态无法确认是否降频。"
            return Reading(answer, "热状态 " + state + note, "partial" if warnings and not note else "completed")
    elif field == "battery_cycles":
        cycles = _battery_cycles()
        if type(cycles) is int and 0 <= cycles <= 99999:
            return Reading(f"内置电池已循环{cycles}次。", f"电池循环次数 {cycles}", "completed")
    elif field == "process_memory":
        if peak := _current_peak(local_process=local_process):
            amount, name = peak
            name = name if local_process and name in _APPLICATIONS.values() else ""
            who = f"驻留内存最多的是{name}，" if name else "单个进程驻留内存最高"
            note = "" if name else "这次只报告用量。"
            return Reading(f"当前用户可读进程中，{who}{_spoken_size(amount / 1024**3)}。{note}",
                           f"最高驻留字节 {amount}", "completed" if name else "partial")
    return None


def read_device(field, *, local_process=False, warnings=False, logical=False, condition=False):
    """未支持的平台、接口不可用或测量不完整时只返回相应的固定提示。"""
    if field not in _MISSING:
        raise ValueError("未知设备字段")
    if platform.system() != "Darwin":
        return Reading("当前平台不支持这项本机读数。", "", "no_answer")
    health = field == "battery_health" and condition is True
    try:
        if health:
            if state := _battery_condition():
                return state
            if capacity := _battery_health():
                return Reading(capacity.answer + "只凭容量无法确认系统的健康提示。", capacity.evidence, "partial")
        elif reading := _measure(field, local_process is True, warnings is True, logical is True):
            return reading
    except (OSError, AttributeError, ValueError, OverflowError, subprocess.SubprocessError, c.ArgumentError):
        pass
    return Reading("系统没有返回可核对的电池健康状态。" if health else _MISSING[field], "", "no_answer")
