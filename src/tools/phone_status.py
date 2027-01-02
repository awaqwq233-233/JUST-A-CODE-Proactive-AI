"""根据系统实测数据组成语音短答。只允许指定字段，未知值不猜测。"""

from dataclasses import dataclass
from datetime import datetime, timedelta
import os
import platform
import re
import shutil
import subprocess

from .phone_measures import CPU_PAIR_CLAUSE, ZONE_CLAUSE, clock_rule, scoped_reading, uptime_wording
from .phone_readings import (
    DEVICE_FIELDS, PROCESS_FIELDS, SCALAR_FIELDS, disk_amount, disk_rate, disk_requirement, percentage_limit, read_fields,
    reading_clauses,
)
from .system_info import get_system_info

_AVAILABLE = re.compile(r"剩|可用|还有|能用|可以用|够用|余量|空余|空着|富余")
_USED = re.compile(r"占用|用量|已用|用了|占了|使用情况|用掉|用到|占掉")
_RATE = re.compile(r"占用率|使用率|百分之|占比|用了几成")
_IDLE = re.compile(r"空闲|余量|还剩|富余")
_STARTUP = re.compile(r"系统盘|启动盘")
_TOTAL_DISK = re.compile(r"总容量|总空间|总量|总共|一共|合计|(?:系统盘|启动盘|硬盘|磁盘|数据盘)的?(?:容量|有?多大|是多大)")
_BATTERY = re.compile(r"电池电量：(\d{1,3})%(?:（(放电中|已接入电源，未充电|已接入电源|充电中)）)?")
_SUPPLY = re.compile(r"电源|充电器|供电")
_DURATION = re.compile(r"多久|多长时间|几个?小时|多少(?:个?小时|分钟)")
_UNITS = re.compile(r"查一下本机(?:系统|数据)盘总容量按(gb|gib)", re.I)
_CYCLES = re.compile(r"电池循环次数是否达到([1-9][0-9]{0,4})次$")
_PAGES = re.compile(
    r"^内存：(?:活跃与有线页合计约 \d{1,6}\.\d GiB / )?共 (\d{1,6}\.\d) GiB(?:（不含压缩等类别，macOS）)?"
    r"，估算可用约 (\d{1,6}\.\d{1,3}) ([GM])iB，其中空闲约 (\d{1,6}\.\d{1,3}) ([GM])iB$", re.M)


@dataclass(frozen=True)
class Reading:
    """本次查询的简答和可复核原文，原文只留在本机。"""

    answer: str
    evidence: str
    status: str


@dataclass(frozen=True, repr=False)
class Sample:
    """当前连接可短时比较的一个测量值，不保留命令输出、设备名称或用户原话。"""

    field: str
    label: str
    value: float
    percent: bool = False

    def previous(self):
        """历史问题只复述这次连接的上一项读数，明确不当作当前采样。"""
        value = f"百分之{self.value:g}" if self.percent else _spoken_size(self.value)
        return "上次测得的" + self.label.removeprefix("当前").removeprefix("最近一秒") + value + "。"

    def compare(self, previous):
        """只比较两个同口径的量，百分比相减使用百分点。"""
        if (self.field, self.label, self.percent) != (previous.field, previous.label, previous.percent):
            return ""
        delta = round(self.value - previous.value, 6)
        if self.percent:
            current = f"百分之{self.value:g}"
            change = ("高" if delta > 0 else "低") + f"了{abs(delta):g}个百分点"
        else:
            current = _spoken_size(self.value)
            change = ("多" if delta > 0 else "少") + "了" + _spoken_size(abs(delta))
        return self.label + current + ("，和上次持平。" if not delta else "，比上次" + change + "。")


def _cpu_idle(raw):
    """只接受系统第二次采样的有效空闲比例，不用平均负载替代占用率。"""
    match = re.search(r"CPU usage:.*?(?<![\d.-])(\d{1,3}(?:\.\d+)?)% idle", raw)
    if match and 0 <= float(match[1]) <= 100:
        return float(match[1])
    return None


def sample(field, question, reading):
    """从本次实际证据重建可比较的聚合读数。来源缺失时不从播报字符串或模型补值。"""
    if reading.status != "completed":
        return None
    if request := scoped_reading((field,), question):
        question = request.clause(field)
        if re.search("与空闲率比较|已用与可用比较|总量及|供电和充电状态|差几个百分点", question):
            return None
    raw = reading.evidence
    if field == "cpu" and (idle := _cpu_idle(raw)) is not None:
        if question == CPU_PAIR_CLAUSE:
            return None  # 两个百分比均已播报，不能替用户决定下次只比较空闲率。
        if _IDLE.search(question):
            return Sample(field, "最近一秒CPU空闲约", round(idle), True)
        return Sample(field, "最近一秒CPU占用约", round(100 - idle), True)
    if field == "battery" and (battery := _BATTERY.search(raw)) and int(battery[1]) <= 100:
        return Sample(field, "当前电量", int(battery[1]), True)
    if field in {"volume", "battery_health"}:
        label = {"volume": "默认输出音量", "battery_health": "电池最大容量"}[field]
        if (size := re.fullmatch(label + r" (\d{1,3}(?:\.\d)?)%", raw)) and float(size[1]) <= 100:
            return Sample(field, label, float(size[1]), True)
    if field == "swap":
        if stats := re.fullmatch(r"交换空间已用 (\d{1,9}(?:\.\d{1,3})?) MiB 可用 (\d{1,9}(?:\.\d{1,3})?) MiB", raw):
            if _AVAILABLE.search(question):
                return Sample(field, "已分配交换空间可用", float(stats[2]) / 1024)
            return Sample(field, "交换空间已用", float(stats[1]) / 1024)
    if field == "memory" and (pages := _memory_estimate(raw)):
        total, available, free = pages
        if _RATE.search(question) or percentage_limit(question)[1] is not None:
            return Sample(field, "含缓存的内存占用约", round(100 * (total - free) / total, 1), True)
        if question == "本机内存总量":
            return Sample(field, "物理内存总量", total)
        if _USED.search(question):
            return Sample(field, "含缓存的内存占用", total - free)
        if "空闲" in question:
            return Sample(field, "空闲内存", free)
        return Sample(field, "估算可用内存", available)
    if field == "disk" and (size := re.fullmatch(r"磁盘总字节数 ([1-9]\d{0,19})", raw)):
        title = "系统数据卷" if _STARTUP.search(question) else "数据盘"
        return Sample(field, title + "总容量", int(size[1]) / 1024**3)
    if field == "disk" and (disk := _disk_values(raw)):
        total, used, free = disk
        title = "系统数据卷" if _STARTUP.search(question) else "数据盘"
        if mode := disk_rate(question):
            if mode == "free":
                return Sample(field, title + "可用比例约", round(100 * free / total, 1), True)
            return Sample(field, title + "占用约", round(100 * used / total, 1), True)
        if _USED.search(question):
            return Sample(field, title + "已用", used / 1024**3)
        if _TOTAL_DISK.search(question) and not (_AVAILABLE.search(question) or disk_requirement(question)):
            return Sample(field, title + "总容量", total / 1024**3)
        return Sample(field, title + "可用", free / 1024**3)
    return None


def _performance(raw):
    """卡顿时只汇报当前负载和估计可用量。短时高占用是线索，不据此宣布具体故障。"""
    idle, pages = _cpu_idle(raw), _memory_estimate(raw)
    parts = []
    if idle is not None:
        parts.append(f"最近一秒CPU占用约百分之{round(100 - idle)}")
    if pages:
        parts.append(f"估算可用内存{_spoken_size(pages[1])}")
    if not parts:
        return Reading("这次没读到处理器占用和可用内存，还不能定位卡顿原因。", raw, "no_answer")
    if idle is not None and idle <= 10:
        hint = "这一秒处理器较忙，可能拖慢响应。可以稍后再测一次，看是否持续。"
    elif pages and pages[1] < min(2, pages[0] * .1):
        hint = "当前估算可用内存较少，可以再看活动监视器里的内存压力。"
    else:
        hint = "单次读数还不能定位卡顿原因，可在卡顿时再测一次。"
    return Reading("，".join(parts) + "。" + hint, raw, "completed" if len(parts) == 2 else "partial")


def _runtime(raw, question):
    """把系统提供的整分钟数说成小时和分钟。目标与充放电方向不一致时不转换另一指标。"""
    asking_charge = "充" in question
    raw = next((line for line in raw.splitlines() if line.startswith("电池电量：")), "")
    match = _BATTERY.match(raw)
    if not match or int(match[1]) > 100:
        return Reading("我没读到本机电量和时间预估。", raw, "no_answer")
    power = _summary("battery", raw, question)
    if asking_charge and int(match[1]) == 100:
        return Reading(power + "，已经充满。", raw, "completed")
    duration = re.fullmatch(r"，预计剩余([1-9]\d{0,3})分钟", raw[match.end():])
    if not duration or match[2] != ("充电中" if asking_charge else "放电中"):
        field = "充满时间" if asking_charge else "电池续航时间"
        return Reading(power + "，系统暂时没有给出" + field + "预估。", raw, "partial")
    hours, minutes = divmod(int(duration[1]), 60)
    value = (f"{hours}小时" if hours else "") + (f"{minutes}分钟" if minutes else "")
    result = f"还需约{value}充满" if asking_charge else f"还能用约{value}"
    return Reading(f"{power}。系统估计{result}。", raw, "completed")


def _load_snapshot(field):
    """只读 Mac 总览，不收集进程名。CPU 采用相隔一秒的第二个采样，内存可单独立即读取。"""
    if platform.system() != "Darwin" or field not in {"all", "cpu", "memory"}:
        return ""
    samples = 1 if field == "memory" else 2
    try:
        value = subprocess.run(
            ["/usr/bin/top", "-l", str(samples), "-s", "1", "-n", "0"],
            timeout=4, capture_output=True, env={**os.environ, "LC_ALL": "C"}, text=True,
            encoding="utf-8", errors="replace", check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    lines = []
    for key, prefix in (("cpu", "CPU usage:"), ("memory", "PhysMem:")):
        if field in ("all", key):
            matching = [line for line in value.splitlines() if line.startswith(prefix)]
            if len(matching) >= samples:
                lines.append(matching[-1])
    return "\n".join(lines)


def _memory_estimate(raw):
    """仅从同一次页统计的数值重建总量、估算可用量和空闲量，统一为 GiB。"""
    match = _PAGES.search(raw)
    if not match:
        return None
    total = float(match[1])
    available = float(match[2]) / (1024 if match[3] == "M" else 1)
    free = float(match[4]) / (1024 if match[5] == "M" else 1)
    if 0 <= free <= available <= total and total > 0:
        return total, available, free
    return None


def _spoken_size(value):
    """可用量不足一 GiB 时改用 MiB 念数，保留真正的零值。"""
    if not value:
        return "为零"
    if value < 1 / 1024:
        return "不到1M"
    if value < 1:
        return f"约{value * 1024:.0f}M"
    return f"约{value:.1f}G"


def _checked_percent(value, limit, digits=0):
    """直接用当前读数和明确的百分数界线比较。在临界处保留小数，不能把近似值当作达标。"""
    if limit is None:
        return f"百分之{round(value, digits):g}"
    value = round(value, 8)
    if value == limit:
        return f"百分之{limit}，刚好达到"
    direction = "高于" if value > limit else "低于"
    if round(value, 2) == limit:
        return f"略{direction}百分之{limit}"
    return f"百分之{round(value, 2):g}，{direction}百分之{limit}"


def _memory_summary(raw, question):
    """可用量包含非活跃页，算占用率时只减空闲量，避免把缓存重复扣除。"""
    if sample := _memory_estimate(raw):
        total, available, free = sample
        usable = f"估算可用{_spoken_size(available)}"
        limit = percentage_limit(question)[1]
        if _RATE.search(question) or limit is not None:
            rate = (total - free) * 100 / total
            relation = "约" if limit is None else ""
            return f"物理内存占用{relation}{_checked_percent(rate, limit, 1)}，含缓存，{usable}"
        if _USED.search(question):
            share = f"，约占百分之{round(100 * (total - free) / total, 1):g}" if "占用情况" in question else ""
            return f"内存共{total:g}G，已占用{_spoken_size(total - free)}，含缓存{share}，{usable}"
        return f"物理内存共{total:g}G，{usable}，其中空闲{_spoken_size(free)}"
    # 旧平台仍可返回 top 的空闲量，但不能把它当成可用量。
    note = "，暂时无法估算可用量" if _AVAILABLE.search(question) else ""
    match = re.search(r"PhysMem: (\d{1,8}(?:\.\d+)?)([GM]) used .*? (\d{1,8}(?:\.\d+)?)([GM]) unused", raw)
    if match:
        used = float(match[1]) / (1024 if match[2] == "M" else 1)
        free = float(match[3]) / (1024 if match[4] == "M" else 1)
        return f"物理内存已用约{used:g}G，空闲{_spoken_size(free)}" + note
    match = re.search(r"活跃与有线页合计约 (\d{1,6}\.\d+) GiB / 共 (\d{1,6}\.\d+) GiB", raw)
    if match and 0 <= float(match[1]) <= float(match[2]) and float(match[2]) > 0:
        return f"内存共{float(match[2]):g}G，活跃和有线内存合计约{match[1]}G" + note
    return ""


def _time_of_day(minute):
    """用自然的整点或分读法播报当天时刻，不把午夜读成零点零分。"""
    if minute == 0:
        return "午夜"
    hour, minute = divmod(minute, 60)
    return f"{hour}点" + (f"{minute}分" if minute else "")


def _clock_answer(clock, rule):
    """只用这一份本地时钟快照。跨午夜按当地钟面计算，时段含开始、不含结束。"""
    now = clock.hour * 60 + clock.minute
    stamp = "现在是" + _time_of_day(now)
    if rule[0] == "elapsed":
        return f"这一小时已经过了{clock.minute}分钟" if clock.minute else "这一小时刚开始，还不到一分钟"
    start = rule[1]
    point = _time_of_day(start)
    if rule[0] in {"until", "until_minutes"}:
        seconds = ((start - now) * 60 - clock.second) % 86400
        if not seconds:
            return f"现在正好是{point}"
        hours, rest = (0, seconds) if rule[0] == "until_minutes" else divmod(seconds, 3600)
        minutes, rest = divmod(rest, 60)
        amount = (f"{hours}小时" if hours else "") + (f"{minutes}分钟" if minutes else "")
        return f"按本机时钟，离{point}还有" + amount + (f"{rest}秒" if rest else "")
    if rule[0] == "reached":
        return stamp + ("，已到" if now >= start else "，还没到") + point
    end = rule[2]
    within = start <= now < end if start < end else now >= start or now < end
    period = "至次日" if start > end else "至"
    return stamp + ("，在" if within else "，不在") + f"{point}{period}{_time_of_day(end)}的时段内"


def _memory_bound(raw, bound, *, used):
    """用同一份页统计比较字节数。已用量为总量减空闲，两个读数的末位舍入误差都要保留。"""
    pages = _PAGES.search(raw)
    amount, label = disk_amount(bound.value, bound.unit)
    digits, size = (pages[4], pages[5]) if used else (pages[2], pages[3])
    scale = 1024 ** (3 if size == "G" else 2)
    value = float(digits) * scale
    error = 0.5 * scale * 10 ** -len(digits.partition(".")[2])
    title = "估算可用内存"
    if used:
        title = "含缓存的内存已用量"
        value = float(pages[1]) * 1024**3 - value
        error += 0.05 * 1024**3  # 总量固定显示一位小数，单位 GiB。
    if abs(value - amount) <= error:
        note = "按当前精度难以分出高低" if used else "实际能分配多少可能有出入"
        return f"{title}接近{label}，{note}"
    direction = "高于" if value > amount else "低于"
    unit = label.removeprefix(str(bound.value))
    measured = value * bound.value / amount
    spoken = "不到0.01" if 0 < measured < 0.01 else f"约{measured:.2f}"
    return f"{title}{spoken}{unit}，{direction}{label}"


def _summary(field, raw, question):
    """只重建受限的数值与状态，原始工具返回中的其它文字不会进入播报。"""
    if field == "time":
        match = re.search(r"当前时间：(\d{4}-\d{2}-\d{2} \d\d:\d\d:\d\d)(?!\d)", raw)
        if match:
            try:
                clock = datetime.strptime(match[1], "%Y-%m-%d %H:%M:%S")
            except ValueError:
                return ""
            if question == "本机时间用十二小时制":
                phase = "上午" if clock.hour < 12 else "下午"
                minute = f"{clock.minute}分" if clock.minute else "整"
                return f"现在是{phase}{clock.hour % 12 or 12}点{minute}"
            if question == "本机时间用二十四小时制":
                return f"现在是{clock.hour}点{clock.minute}分"
            if rule := clock_rule(question):
                return _clock_answer(clock, rule)
            date = f"{clock.month}月{clock.day}日"
            if re.search("哪年|哪一年|年月日|年份", question):
                date = f"{clock.year}年" + date
            if re.search(r"星期|周几|礼拜|几月|几号|日期|哪天|哪一?年|年份|年月日", question):
                date += "，星期" + "一二三四五六日"[clock.weekday()]
                if not re.search(r"时间|几点|几分|几秒", question):
                    return "今天是" + date
                date += "，"
            time = f"{clock.hour}点" + (f"{clock.minute}分" if clock.minute or "秒" in question else "整")
            return f"现在是{date}{time}" + (f"{clock.second}秒" if "秒" in question else "")
    if field == "battery":
        match = _BATTERY.search(raw)
        if match and 0 <= int(match[1]) <= 100:
            if question == "本机电量离满电差几个百分点":
                charge = int(match[1])
                return "电量已显示百分之百" if charge == 100 else f"电量百分之{charge}，离百分之百还差{100 - charge}个百分点"
            amount = _checked_percent(int(match[1]), percentage_limit(question)[1])
            return "电量还剩" + amount + ("，" + match[2] if match[2] else "")
    if field == "cpu":
        if (idle := _cpu_idle(raw)) is not None:
            if question == "本机CPU占用率与空闲率比较":
                usage = round(100 - idle, 1)
                room = round(idle, 1)
                conclusion = "两者接近" if usage == room else "占用率更高" if usage > room else "空闲率更高"
                return f"最近一秒CPU{conclusion}，占用约百分之{usage:g}，空闲约百分之{room:g}"
            if question == CPU_PAIR_CLAUSE:
                idle = round(idle, 1)
                return f"最近一秒CPU占用约百分之{100 - idle:g}，空闲约百分之{idle:g}"
            limit = percentage_limit(question)[1]
            relation = "约" if limit is None else ""
            if _IDLE.search(question):
                return "最近一秒CPU空闲" + relation + _checked_percent(idle, limit)
            return "最近一秒CPU占用" + relation + _checked_percent(100 - idle, limit)
        match = re.search(r"最近 1/5/15 分钟负载：(\d{1,5}\.\d{1,2})/", raw)
        if match:
            return f"最近一分钟系统平均负载是{match[1]}，这不是占用率"
    if field == "memory":
        return _memory_summary(raw, question)
    return ""


def _disk(*, startup=False):
    """只统计用户数据卷。明确指定系统盘时固定读取 macOS 启动数据卷，不读取文件、卷名或口述路径。"""
    if startup and platform.system() != "Darwin":
        return Reading("当前平台无法核对启动数据卷的容量。", "", "no_answer")
    try:
        root = "/System/Volumes/Data" if startup else os.path.expanduser("~")
        sample = shutil.disk_usage(root)
        if not 0 <= sample.free <= sample.total or not 0 <= sample.used <= sample.total or not sample.total:
            raise ValueError("异常卷容量")
    except (ValueError, OSError, OverflowError):
        return Reading("我没读到这台电脑的磁盘空间。", "", "no_answer")
    total, used, free = (_spoken_size(n / 1024**3) for n in (sample.total, sample.used, sample.free))
    title = "系统数据卷" if startup else "本机数据盘"
    return Reading(f"{title}共{total}，已用{used}，可用{free}。", f"磁盘字节数 {sample.total} {sample.used} {sample.free}", "completed")


def _disk_values(raw):
    """只接受本轮经核对的卷容量。文件系统保留的空间不能当作用量或可用量。"""
    if match := re.fullmatch(r"磁盘字节数 (\d{1,20}) (\d{1,20}) (\d{1,20})", raw):
        total, used, free = map(int, match.groups())
        if total > 0 and max(used, free) <= total:
            return total, used, free
    return None


def _disk_answer(question, bound=None):
    """内置物理容量需单独核实整盘，其余问题只用当前数据卷。按未取整的字节比较，不写入磁盘。"""
    internal = "内置硬盘总容量" in question
    if internal:
        if read_fields(question) != ("disk",):
            return Reading("请单独说明要查的本机容量。", "", "no_answer")
        from .phone_storage import internal_capacity
        amount = internal_capacity()
        if type(amount) is int and 0 < amount < 2**63 and amount % 512 == 0:
            units = f"{amount / 10**9:.1f}GB" if amount >= 10**9 else f"{amount / 10**6:.1f}MB"
            return Reading(f"本机内置硬盘的物理容量按十进制约为{units}。", f"内置物理整盘字节数 {amount}", "completed")
    startup = internal or bool(_STARTUP.search(question))
    reading = _disk(startup=True) if startup else _disk()
    title = "系统数据卷" if startup else "本机数据盘"
    values = _disk_values(reading.evidence)
    if reading.status != "completed" or not values:
        return reading
    total, used, free = values
    if question.endswith("已用与可用比较"):
        conclusion = "已用和可用一样多" if used == free else "已用更多" if used > free else "可用更多"
        used_size = _brief_size(used / 1024**3, "", volume=True)
        free_size = _brief_size(free / 1024**3, "", volume=True)
        message = f"{title}{conclusion}，已用{used_size}，可用{free_size}。"
        return Reading(message, reading.evidence, "completed")
    if units := _UNITS.fullmatch(question):
        label = "GB" if units[1].lower() == "gb" else "GiB"
        scale = 1000 ** 3 if label == "GB" else 1024 ** 3
        amount = f"约{total / scale:.2f}" if total >= scale / 100 else "不到0.01"
        return Reading(f"{title}总容量{amount}{label}。", f"磁盘总字节数 {total}", "completed")
    if internal:
        return Reading(f"系统数据卷总容量{_spoken_size(total / 1024**3)}，无法据此核实全部内置硬盘的物理容量。",
                       f"磁盘总字节数 {total}", "partial")
    requirement = disk_requirement(question)
    if bound and bound.unit != "%" and not requirement:
        # 先比较完整字节数，再按原单位播报近似量。“超过”不含“刚好等于”。
        needed, label = disk_amount(bound.value, bound.unit)
        unit = label.removeprefix(str(bound.value))
        direction = "高于" if free > needed else "低于" if free < needed else "正好等于"
        approx = round(free * bound.value / needed, 2)
        amount = f"约{approx:g}{unit}，" if approx != bound.value else "略" if free != needed else ""
        message = f"{title}可用空间{amount}{direction}{label}。"
    elif requirement:
        needed, label = requirement
        fit = "正好够" if free == needed else "够" if free > needed else "不够"
        message = f"{title}可用{_spoken_size(free / 1024**3)}，只按文件大小算，{label}{fit}。"
        if free < needed:
            message += "还差" + _spoken_size((needed - free) / 1024**3) + "。"
    elif mode := disk_rate(question):
        fraction = 100 * (free if mode == "free" else used) / total
        limit = percentage_limit(question)[1]
        title += "可用比例" if mode == "free" else "已用比例"
        amount = _checked_percent(fraction, limit, 1)
        message = f"{title}{'约' if limit is None else ''}{amount}，可用{_spoken_size(free / 1024**3)}。"
    elif _TOTAL_DISK.search(question) and not (_AVAILABLE.search(question) or _USED.search(question)):
        return Reading(f"{title}总容量{_spoken_size(total / 1024**3)}。", f"磁盘总字节数 {total}", "completed")
    else:
        return reading
    return Reading(message, reading.evidence, "completed")


def _utc_offset():
    """仅报告本机此刻生效的 UTC 偏移。系统时区名称、地名和定位信息均不读取或传出。"""
    try:
        delta = datetime.now().astimezone().utcoffset()
    except (ValueError, OSError, OverflowError):
        delta = None
    if not isinstance(delta, timedelta) or abs(delta) > timedelta(hours=14) or delta % timedelta(minutes=1):
        return Reading("我没读到当前的系统时区偏移。", "", "no_answer")
    minutes = int(delta.total_seconds() // 60)
    whole, rest = divmod(abs(minutes), 60)
    amount = (f"{whole}小时" if whole else "") + (f"{rest}分钟" if rest else "")
    sign = "加" if minutes > 0 else "减" if minutes < 0 else ""
    return Reading(f"本机当前时区偏移为UTC{sign}{amount}。", f"UTC偏移分钟 {minutes}", "completed")


def _boot(request=None):
    """读取 macOS 内核的本次开机时间，按同一时区计算持续时间，不读取登录用户或历史记录。"""
    try:
        if platform.system() != "Darwin":
            raise ValueError("当前平台没有对应的开机时钟")
        data = subprocess.run(["/usr/sbin/sysctl", "-n", "kern.boottime"], timeout=2, capture_output=True,
                              text=True, check=True, encoding="utf-8", errors="replace").stdout
        stamp = re.match(r"^\s*\{\s*sec\s*=\s*(\d{9,11})\s*,\s*usec\s*=\s*(\d{1,6})\s*\}", data)
        now = datetime.now().timestamp()
        if not stamp or not 946684800 <= int(stamp[1]) <= now:
            raise ValueError("无效开机时间")
        since = int(stamp[1]) + int(stamp[2]) / 1_000_000
        if since > now:
            raise ValueError("开机时间晚于采样时刻")
        boot = datetime.fromtimestamp(since)
        elapsed = uptime_wording(now - since, request)
    except (ValueError, OSError, OverflowError, subprocess.SubprocessError):
        return Reading("我没读到这台电脑的开机时间。", "", "no_answer")
    calendar = (f"{boot.year}年" if datetime.fromtimestamp(now).year != boot.year else "") + f"{boot.month}月{boot.day}日"
    if request and request.clause("boot") == "本机开机日期距今天数":
        # 跨本地午夜即进入下一日，不把经过的整 24 小时当作跨过的日历天数。
        days = (datetime.fromtimestamp(now).date() - boot.date()).days
        relative = ("今天", "昨天", "前天")[days] if 0 <= days < 3 else f"{days}天前"
        return Reading(f"上次开机是{relative}，{calendar}。", f"开机时间 {boot.isoformat()}", "completed")
    time = f"{boot.hour}点" + (f"{boot.minute}分" if boot.minute else "整")
    return Reading(f"本机在{calendar}{time}开机，到现在{elapsed}。", f"开机时间 {boot.isoformat()}", "completed")


def _evidence(field, raw, answer, supply):
    """限定单项报告与追问所用的依据。只留通过校验的数字和枚举，不保留系统输出里的额外行。"""
    if field == "all":
        return raw
    if field == "cpu" and (idle := _cpu_idle(raw)) is not None:
        return f"CPU usage: {idle:g}% idle"
    if field == "memory" and _memory_estimate(raw):
        return _PAGES.search(raw)[0]
    if field == "battery" and (battery := _BATTERY.search(raw)) and int(battery[1]) <= 100:
        sources = re.findall(r"^供电来源：(外接电源|电池)$", raw, re.M) if supply else ()
        return battery[0] + ("\n供电来源：" + sources[0] if len(sources) == 1 else "")
    return answer


def _checked_cycles(reading, limit):
    """仅对同一次完整循环计数与用户原定阈值作整数比较，不从电池容量推算次数。"""
    match = re.fullmatch(r"电池循环次数 ([0-9]{1,5})", reading.evidence)
    if reading.status != "completed" or not match:
        return Reading("无法核对电池循环次数和指定次数的关系。", "", "no_answer")
    count = int(match[1])
    relation = "已超过" if count > limit else "刚好达到" if count == limit else "还不到"
    return Reading(f"内置电池已循环{count}次，{relation}{limit}次。", reading.evidence, "completed")


def read_status(field, question="", *, local_process=False):
    """按字段读取当前主机，仅缺项时说明缺了哪项，不把局部失败扩大为整句失败。"""
    request = scoped_reading((field,), question, require_match=True)
    if request:
        question = request.clause(field)
    if field in DEVICE_FIELDS:
        from .phone_device import read_device
        if field in SCALAR_FIELDS and platform.system() == "Darwin" and read_fields(question) != (field,):
            return Reading("请单独确认要查的本机状态。", "", "no_answer")
        if field == "battery_cycles" and (match := _CYCLES.search(question)):
            if read_fields(question) != (field,):
                return Reading("请单独确认电池循环次数。", "", "no_answer")
            return _checked_cycles(read_device(field), int(match[1]))
        # 整句签出的原始问法也可能直接到这里。明确问健康状态时读枚举，容量和百分比仍读原数值。
        if (field == "battery_health" and re.search(r"正常|健康(?:状态|状况|情况|度?好(?:吗|不好))", question)
                and not re.search(r"最大容量|几成|多少|百分之", question)):
            if read_fields(question) != ("battery_health",):
                return Reading("请单独说明要查的本机电池状态。", "", "no_answer")
            return read_device(field, condition=True)
        warnings = field == "thermal" and bool(re.search("警告|提示|告警|警报|降频|限频|性能限制", question))
        return read_device(field, local_process=local_process, warnings=warnings,
                           logical=field == "cpu_cores" and "逻辑" in question)
    if field == "disk":
        return _disk_answer(question, request.bound if request else None)
    if field == "time" and question == ZONE_CLAUSE:
        return _utc_offset()
    if field == "boot":
        return _boot(request) if request and (request.unit or request.bound or question == "本机开机日期距今天数") else _boot()
    if field == "battery" and _DURATION.search(question):
        return _runtime(get_system_info({"info_type": field, "estimate": True}), question)
    if field == "all" and re.search(r"卡|慢", question):
        # 性能诊断不需要其余总览项目，尤其不需要读取电池信息和本地时间。
        return _performance(get_system_info({"info_type": "memory"}) + "\n" + _load_snapshot("cpu"))
    labels = {"time": "时间", "battery": "电量", "cpu": "CPU负载", "memory": "内存"}
    if field not in (*labels, "all"):
        raise ValueError("未知系统字段")
    supply = field == "battery" and _SUPPLY.search(question)
    raw = get_system_info({"info_type": field, "supply": True} if supply else {"info_type": field})
    snapshot = "" if field == "memory" and _memory_estimate(raw) else _load_snapshot(field)
    raw = "\n".join(part for part in (raw, snapshot) if part)
    parts, missing = [], []
    for name, label in labels.items():
        if name == field or field == "all":
            summary = _summary(name, raw, question)
            if (name == "memory" and request and request.bound and request.bound.unit != "%"
                    and _memory_estimate(raw)):
                summary = _memory_bound(raw, request.bound, used="内存已用量" in question)
            if summary:
                parts.append(summary)
            else:
                missing.append(label)
    status = "completed" if not missing else "partial" if parts else "no_answer"
    if field == "battery" and parts and (battery := _BATTERY.search(raw)):
        # 放电不能证明电源线已拔，已接入电源也不保证正在充电。只回答系统明确给出的状态。
        charging = re.search(r"充电(?!器)|在充|充上", question)
        if supply and battery[2] not in {"已接入电源，未充电", "已接入电源"}:
            sources = re.findall(r"^供电来源：(外接电源|电池)$", raw, re.M)
            if len(sources) == 1:
                parts.append("目前由" + sources[0] + "供电")
            elif battery[2] != "充电中":
                parts.append("系统没有说明是否已接入电源")
                status = "partial"
        if charging and battery[2] in {None, "已接入电源"}:
            parts.append("系统没有说明是否正在充电")
            status = "partial"
    if (field == "memory" and parts and not _memory_estimate(raw)
            and (_AVAILABLE.search(question) or _RATE.search(question) or "内存总量" in question
                 or request and request.bound)):
        status = "partial"
    if field == "cpu" and parts and _cpu_idle(raw) is None and re.search("占|空闲|使用率|百分之|几成", question):
        status = "partial"
    if missing:
        parts.append("暂时读不到这台电脑的" + "和".join(missing))
    answer = "。".join(parts) + "。"
    return Reading(answer, _evidence(field, raw, answer, supply), status)


def _pair_answer(request, values):
    """只比较同轮完整的百分比。按指定单位换算内存和卷容量时，不重复采样。"""
    if not request or len(values) != 2 or not request.unit:
        return ""
    if request.unit == "compare_usage":
        raw = dict(zip(request.fields, values))
        idle = _cpu_idle(raw["cpu"].evidence)
        pages = _memory_estimate(raw["memory"].evidence)
        if idle is None or not pages:
            return ""
        cpu, memory = round(100 - idle, 1), round(100 * (pages[0] - pages[2]) / pages[0], 1)
        result = "两者接近" if cpu == memory else "CPU占用率更高" if cpu > memory else "内存占用率更高"
        return f"{result}。最近一秒CPU占用约百分之{cpu:g}，物理内存占用约百分之{memory:g}，含缓存。"
    scale, label = disk_amount(1, request.unit)
    parts = []
    for field, reading in zip(request.fields, values):
        value = sample(field, request.clause(field), reading)
        if not value or value.percent:
            return ""
        amount = value.value * 1024**3 / scale
        parts.append(value.label + _unit_value(amount) + label[1:])
    return "，".join(parts) + "。"


_SIZE_UNIT = re.compile(r"(?<![a-z])([mgt](?:ib|b)?|吉|兆)(?![a-z])", re.I)
_KEEP_DETAILS = re.compile(r"完整|详细|明细|全部|分别列|额外|同时|一并|变化|相比|差多少")
_TOTAL_AND_FREE = re.compile(
    r"(?:总容量|总量|总空间|一共|总共).{0,8}(?:可用|剩余|还剩|空闲)|"
    r"(?:可用|剩余|还剩|空闲).{0,8}(?:总容量|总量|总空间|一共|总共)")
_MEMORY_SIZE = re.compile(
    r"内存(?:条)?(?:的|是|有|配了|装了|大概|一共|总共|共有|实际|物理)*"
    r"(?:总量|总容量|容量|多大|多少|几[吉gG])|(?:总共|一共|多少|几)(?:有|装了|配了)?(?:[吉gG][bB]?)?内存")


def _unit_value(amount):
    """只为已核实的读数保留适当位数，不让大容量的换算结果变成八位以上的号码串。"""
    if amount >= 9999999.5:
        return f"约{amount / 10000:.1f}万" if amount < 1e10 else f"约{amount / 1e8:.1f}亿"
    if amount >= 99999.995:
        return f"约{amount:.0f}"
    return "不到0.01" if 0 < amount < .01 else f"约{amount:.2f}"


def _brief_size(gib, unit, *, volume=False):
    """沿用 G 的二进制口径。明确指定单位时按其基数换算，极小正值不能报零。"""
    if unit and (unit.lower() not in {"g", "吉"} or gib < 1):
        scale, label = disk_amount(1, unit.lower())
        amount = gib * 1024**3 / scale
        return _unit_value(amount) + label[1:]
    value = _spoken_size(gib)
    return value.replace(".0G", "G") if volume else value


def _brief_memory(clause, pages, unit, fields):
    """内存的空闲、可用、含缓存占用分别取证。跨项比较时保留用量和占比两种口径。"""
    total, available, free = pages
    if _RATE.search(clause) or "占用情况" in clause:
        rate = _checked_percent((total - free) * 100 / total, None, 1)
        if "占用情况" in clause and (unit or len(fields) == 1 or "cpu" in fields):
            amount = _brief_size(total - free, unit)
            return f"内存已占用{amount}，约占{rate}，含缓存。"
        return f"内存占用约{rate}，含缓存。"
    if _USED.search(clause):
        return "内存已占用" + _brief_size(total - free, unit) + "，含缓存。"
    if "空闲" in clause:
        return "内存空闲" + _brief_size(free, unit) + "。"
    if _AVAILABLE.search(clause):
        return "内存估算可用" + _brief_size(available, unit) + "。"
    if clause == "本机内存总量":
        amount = _brief_size(total, unit) if unit and unit.lower() not in {"g", "吉"} else f"{total:g}G"
        return f"物理内存共{amount}。"
    return ""


def _brief_answer(field, question, reading, fields, original):
    """只精简已核对、无阈值的独立字段，原证据、缺项和指定条件均按原读数保留。"""
    if (not question or reading.status != "completed" or field not in {"battery", "memory", "disk"}
            or _KEEP_DETAILS.search(original)):
        return reading.answer
    spec = scoped_reading((field,), question)
    if spec and (spec.bound or spec.unit):
        return reading.answer
    clause = spec.clause(field) if spec else question
    if percentage_limit(clause)[1] is not None or re.search(r"是否|够不够|比较|至少|超过|低于|小于|大于|达到|不够", clause):
        return reading.answer
    if field == "battery":
        if clause == "本机电量离满电差几个百分点":
            return reading.answer
        # 只问百分比时不朗读接电状态。用户另外问了供电、充电或续航时仍保留所有限定。
        match = _BATTERY.fullmatch(reading.evidence)
        if (match and int(match[1]) <= 100 and re.search("电量|多少电|几成电", clause)
                and not re.search(r"供电|电源|插电|接电|充电|充满|续航|(?:电量|电池)的?(?:状态|情况)", original)):
            return f"电量百分之{int(match[1])}。"
        return reading.answer
    if "已用与可用比较" in clause:
        return reading.answer
    if "总量及" in clause:
        if field == "disk" and (sizes := _disk_values(reading.evidence)):
            title = "系统数据卷" if _STARTUP.search(clause) else "本机数据盘"
            total = _brief_size(sizes[0] / 1024**3, "", volume=True)
            used = "已用" in clause
            amount = _brief_size(sizes[1 if used else 2] / 1024**3, "", volume=True)
            return f"{title}共{total}，" + ("已用" if used else "可用") + amount + "。"
        if field == "memory" and (pages := _memory_estimate(reading.evidence)):
            part = _brief_memory(clause.partition("总量及")[2], pages, "", fields)
            if part:
                return f"物理内存共{pages[0]:g}G。" + part
        return reading.answer
    if _TOTAL_AND_FREE.search(original):
        return reading.answer
    # 规范问法有时已去除单位。只有一项容量时才能从整句恢复，不能把磁盘单位套在内存上。
    units = _SIZE_UNIT.findall(question)
    if not units and _SIZE_UNIT.search(original):
        if {"disk", "memory"} <= set(fields):
            return reading.answer
        units = _SIZE_UNIT.findall(original)
    if len(units) > 1:
        return reading.answer
    unit = units[0] if units else ""
    if field == "memory" and (pages := _memory_estimate(reading.evidence)):
        # 泛问也会被规范成总量。这时保留当前可用量，不能用另一项的容量词省掉它。
        if clause.startswith("本机内存总量按") and unit:
            return "物理内存共" + _brief_size(pages[0], unit) + "。"
        if clause == "本机内存总量" and not _MEMORY_SIZE.search(original):
            return reading.answer
        return _brief_memory(clause, pages, unit, fields) or reading.answer
    if field == "disk" and unit and "总量按" in clause:
        if size := re.fullmatch(r"磁盘总字节数 ([1-9]\d{0,19})", reading.evidence):
            title = "系统数据卷" if _STARTUP.search(clause) else "本机数据盘"
            return title + "总容量" + _brief_size(int(size[1]) / 1024**3, unit, volume=True) + "。"
    if field == "disk" and (sizes := _disk_values(reading.evidence)):
        if (disk_requirement(clause) or disk_rate(clause) or _TOTAL_DISK.search(clause)
                or "内置" in clause or "物理" in clause):
            return reading.answer
        used, available = bool(_USED.search(clause)), bool(_AVAILABLE.search(clause))
        if used != available:
            amount = _brief_size(sizes[1 if used else 2] / 1024**3, unit, volume=True)
            title = "系统数据卷" if _STARTUP.search(clause) else "本机数据盘"
            return title + ("已用" if used else "可用") + amount + "。"
    return reading.answer


def read_requested(fields, question="", *, local_process=False):
    """按提问次序汇总最多三项独立读数，局部失败不吞掉其他答复，拒绝未知或重复字段。"""
    if len(fields) == 1:
        if fields[0] in PROCESS_FIELDS:
            return read_status(fields[0], question, local_process=local_process)
        value = read_status(fields[0], question)
        answer = _brief_answer(fields[0], question, value, fields, question)
        return Reading(answer, value.evidence, value.status)
    choices = {"cpu", "memory", "time", "battery", "disk", "boot"} | (DEVICE_FIELDS - PROCESS_FIELDS)
    if not 2 <= len(fields) <= 3 or len(set(fields)) != len(fields) or not set(fields) <= choices:
        raise ValueError("无法识别所需的系统读数")
    request = scoped_reading(fields, question, require_match=True)
    parts = dict(zip(request.fields, request.clauses)) if request else reading_clauses(question)
    if tuple(parts) != tuple(fields):
        # 旧请求没有可靠子句边界时按各字段默认口径读取，不得把别项的阈值、空闲、时长串给它。
        parts = {}
    values = [read_status(name, parts.get(name, "")) for name in fields]
    states = {v.status for v in values}
    status = values[0].status if len(states) == 1 else "partial"
    paired = _pair_answer(request, values) if status == "completed" else ""
    answer = paired or "".join(_brief_answer(name, parts.get(name, ""), value, fields, question)
                               for name, value in zip(fields, values))
    return Reading(answer, "\n".join(v.evidence for v in values), status)
