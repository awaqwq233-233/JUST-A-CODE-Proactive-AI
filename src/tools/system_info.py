"""系统状态查询工具（时间 / 电池 / CPU / 内存，只读）。"""
import os
import re
import platform
import subprocess
import datetime
from typing import NamedTuple


def _get_time():
    """返回当前本地时间。"""
    now = datetime.datetime.now()
    return f"当前时间：{now.strftime('%Y-%m-%d %H:%M:%S')}（本地时区）"


class _BatterySample(NamedTuple):
    """只保留可验证的内置电池字段。编号、原始行和其他设备信息不能进入语音或任务记录。"""

    percent: int
    state: str
    minutes: int | None
    source: str
    confirmed: bool


def internal_battery(report):
    """统一解析 pmset 的内部电池。接电、实际充电和已充满分别取证，只认同一行的完整状态。"""
    rows = report.splitlines() if isinstance(report, str) else []
    batteries = [row.strip() for row in rows if row.lstrip().startswith("-InternalBattery-")]
    if len(batteries) != 1:
        return None
    match = re.fullmatch(r"-InternalBattery-\d+\s+(?:\(id=\d+\)\s*)?(\d{1,3})%;\s*(.+)", batteries[0])
    if not match or int(match[1]) > 100 or re.search(r"present:\s*false", match[2]):
        return None
    source = ""
    if sum(row.lstrip().startswith("Now drawing from") for row in rows) == 1:
        source = {"Now drawing from 'AC Power'": "外接电源",
                  "Now drawing from 'Battery Power'": "电池"}.get(rows[0].strip(), "")
    # macOS 在限制充电时会多写一个分号，如 AC attached; not charging present: true。
    status = re.fullmatch(r"(AC attached;\s*not charging|not charging|finishing charge|discharging|"
                          r"charging|charged|AC attached)(?:;\s*|\s+(?=present:))(.*)", match[2].strip())
    if not status:
        return _BatterySample(int(match[1]), "", None, source, False)
    state = status[1] if not status[1].startswith("AC attached;") else "not charging"
    if source == "电池" and state != "discharging":
        return _BatterySample(int(match[1]), "", None, "", False)
    tail = status[2].strip()
    present = bool(re.fullmatch(r"(?:(?:\d{1,2}:[0-5]\d remaining|\(no estimate\))\s+)?present:\s*true", tail))
    clock = re.fullmatch(r"(\d{1,2}):([0-5]\d)\s+remaining(?:\s+present:\s*true)?", tail)
    minutes = (int(clock[1]) * 60 + int(clock[2])) if clock else None
    return _BatterySample(int(match[1]), state, minutes or None, source, present)


def _get_battery(*, estimate=False, supply=False):
    """同一次采样只解析内置电池，明确询问时才从固定首行提取供电来源或从电池行读取时间。"""
    if platform.system() == "Darwin":
        try:
            out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=5).stdout
            if item := internal_battery(out):
                state = {"discharging": "放电中", "not charging": "已接入电源，未充电",
                         "charging": "充电中", "finishing charge": "充电中",
                         "charged": "已接入电源", "AC attached": "已接入电源"}.get(item.state)
                line = f"电池电量：{item.percent}%" + (f"（{state}）" if state else "")
                if estimate and state in {"放电中", "充电中"} and item.minutes:
                    line += f"，预计剩余{item.minutes}分钟"
                if supply and item.source:
                    line += "\n供电来源：" + item.source
                return line
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return "电池信息：当前平台/环境无法读取（仅 macOS 走 pmset 精确读取）。"


def _get_cpu():
    """返回 CPU 核心数与最近负载。"""
    cores = os.cpu_count() or "未知"
    try:
        load = os.getloadavg()  # Unix 才有，返回 (1m,5m,15m)
        return (f"CPU 核心数：{cores}；"
                f"最近 1/5/15 分钟负载：{load[0]:.2f}/{load[1]:.2f}/{load[2]:.2f}")
    except Exception:
        return f"CPU 核心数：{cores}（当前平台不支持读取负载）"


def _memory_size(size):
    """小于一 GiB 的空闲内存用 MiB 展示，避免把仍有数十 MiB 的机器报告成零。"""
    if 0 < size < 1024 ** 3:
        return f"{size / 1024 ** 2:.2f} MiB"
    return f"{size / 1024 ** 3:.2f} GiB"


def _memory_reading(total, vm):
    """核对同一份 vm_stat 的页大小与各页计数，缺失字段不当成零。"""
    match = re.search(r"page size of (\d{1,6}) bytes", vm)
    if not match or int(match[1]) not in {4096, 16384} or total < 1024 ** 3:
        raise ValueError("内存总量或页大小无效")
    size = int(match[1])
    counts = {}
    for line in vm.splitlines():
        page = re.fullmatch(r"Pages (active|wired down|free|speculative|inactive):\s*(\d{1,15})\.?\s*", line)
        if page:
            if page[1] in counts:
                raise ValueError("内存页重复")
            counts[page[1]] = int(page[2]) * size
    if sum(counts.values()) > total:
        raise ValueError("内存页超过物理总量")
    result = f"共 {total / 1024 ** 3:.1f} GiB"
    if {"active", "wired down"} <= counts.keys():
        active = counts["active"] + counts["wired down"]
        result = f"活跃与有线页合计约 {active / 1024 ** 3:.1f} GiB / {result}（不含压缩等类别，macOS）"
    if {"free", "speculative", "inactive"} <= counts.keys():
        # XNU 的 free_count 含 speculative_count，vm_stat 打印时却已拆开，故合并一次。
        # 采用 macOS 上 psutil 的 free_count + inactive_count 估算口径，不再叠加可清理页。
        free = counts["free"] + counts["speculative"]
        available = free + counts["inactive"]
        result += f"，估算可用约 {_memory_size(available)}，其中空闲约 {_memory_size(free)}"
    return "内存：" + result


def _get_memory():
    """只读物理内存和页统计，不读取应用名、进程参数或任何内存内容。"""
    if platform.system() == "Darwin":
        try:
            options = dict(capture_output=True, text=True, timeout=2, check=True,
                           env={"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin:/bin:/sbin"})
            total = int(subprocess.run(["sysctl", "-n", "hw.memsize"], **options).stdout.strip())
            vm = subprocess.run(["vm_stat"], **options).stdout
            return _memory_reading(total, vm)
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    return "内存：当前平台/环境无法精确读取。"


def get_system_info(arguments):
    """查询系统状态。

    参数：info_type —— 取值 time/battery/cpu/memory/all，默认 all。
    """
    args = arguments or {}
    info_type = (args.get("info_type") or "all").lower()

    parts = {
        "time": _get_time,
        "battery": _get_battery,
        "cpu": _get_cpu,
        "memory": _get_memory,
    }
    if info_type == "all":
        return "\n".join(fn() for fn in parts.values())
    if info_type == "battery" and (args.get("estimate") is True or args.get("supply") is True):
        return _get_battery(estimate=args.get("estimate") is True, supply=args.get("supply") is True)
    if info_type in parts:
        return parts[info_type]()
    return f"错误：未知的 info_type「{info_type}」，可选 time/battery/cpu/memory/all。"
