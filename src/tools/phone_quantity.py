"""给已有的即时读数补充口径、单位和比较。只接收已核对本机主语和语气的整个谓语。"""

import re

from .phone_measures import _DIGITS, spoken_integer


# 生成和执行对照同一组规范口径。数值阈值、单位换算和普通时间仍使用独立读数器。
CAPACITY = {
    "内存": ("memory", "内存"),
    "运存": ("memory", "内存"),
    "物理内存": ("memory", "内存"),
    "硬盘": ("disk", "数据盘"),
    "磁盘": ("disk", "数据盘"),
    "存储空间": ("disk", "数据盘"),
    "数据盘": ("disk", "数据盘"),
    "数据卷": ("disk", "数据盘"),
    "系统盘": ("disk", "系统盘"),
    "启动盘": ("disk", "系统盘"),
}
MODES = {
    "电量离满电差几个百分点": "battery",
    "供电和充电状态": "battery",
    "开机日期距今天数": "boot",
    "CPU占用率与空闲率比较": "cpu",
    "时间用十二小时制": "time",
    "时间用二十四小时制": "time",
}
_SIZES = re.compile(r"(内存|系统盘|数据盘)(已用|可用|空闲|总量)按([mgt](?:ib|b)?|兆|吉)", re.I)
_PAIR = re.compile(r"(内存|系统盘|数据盘)总量及(已用|可用|空闲)")
_DISK_COMPARE = re.compile(r"(系统盘|数据盘)已用与可用比较")
_WHEN = r"(?:的|是|现在|此刻|目前|当前|已经|正在|还){0,4}"
_DURATION = r"(?:多长时间|多久|多长)"
_SINCE = (rf"(?:(?:自打|打从|从|自从)?(?:系统)?(?:上次|上回|最近一次|这次|上一次)?(?:开机|开起来|重启|启动|连续运行)"
          rf"(?:以后|以来|至今|到现在|算起|了|过了|运行了|一共|已经|满了){{0,4}})")
_WEEKS = re.compile(rf"{_SINCE}(?:有没(?:有)?|是否|是不是)?(超过|够|有|到|达到|满)({_DIGITS})个?(?:星期|礼拜|周)(?:了|没|没有|了没|了没有)?")
_ELAPSED = re.compile(rf"{_SINCE}{_DURATION}了?[吗呢啊呀]?(?:帮我|能不能|可以|能|请|直接){{0,2}}(?:折算成|换算成|改用|换成|按|用)(分钟|小时|天)(?:来)?(?:说|报|算|念|告诉我)?不?")
_CLOCK = re.compile(r"(?:系统|本地)?(?:时间|时钟|几点几分|几点|几时)了?[吗呢啊呀]?(?:请|直接|帮我)?(?:按|用|换成)(十二|12|二十四|24)小时制")
_GAP = re.compile(rf"(?:电池|电量|电池电量){_WHEN}(?:离|距离|到)(?:充满电?|满电|充饱)还?差(?:多少|几)个?百分点")
_SUPPLY = re.compile(
    rf"(?:电池{_WHEN})?(?:(?:接|插|连)(?:着|上了?)(?:外头|外面|外接|外部)的?电源?(?:了没|没)?(?:有)?|"
    rf"(?:靠|吃|用|使用|走)(?:的?是)?(?:电池|外接电源|插座)的?电?还是(?:电池|外接电源|插座)的?电?|"
    rf"供电(?:情况|来源|状态)(?:给我|帮我)?(?:讲|说|报)一?下[吧啊呀]?(?:我刚刚?把它(?:挪|移)到这边)?(?:我|都)?忘了(?:有没有|是不是)(?:插|接)上电源?)")
_COMBINED = re.compile(
    rf"(?:电池{_WHEN})?(?:插着电源?|接着电源?|连着电源?|有外接电源)(?:但|但是|却|怎么|还)?"
    rf"(?:没|没在|未|不在)(?:充进去|充电|充上电)(?:吗|没)?(?:系统怎么)?")
_CHARGE = re.compile(
    rf"(?:电池|电量|电池电量){_WHEN}(?:百分之几|百分之多少|多少|几成)(?:了|呀|啊|吗|呢)?"
    rf"(?:有没有|有|是不是|是否|还)?(?:正在|在)(?:往里)?充电?")
_CPU = r"(?:cpu|处理器|中央处理器)"
_FRACTION = re.compile(rf"{_CPU}{_WHEN}(空得出|空出|空闲率|空闲|占用率|占用|用了|使用率){_WHEN}(?:有|达到|到)?({_DIGITS})分之({_DIGITS})(?:了|没|没有)?")
_USED = r"(?:占用的?|已用的?|用掉的?|用着的?|用了的?|占着的?|在用的?)"
_FREE = r"(?:剩下的?|没用的?|可用的?|空着的?|空闲的?|余下的?)"
_BOTH = rf"(?:{_USED}(?:跟|和|与|还是|比){_FREE}|{_FREE}(?:跟|和|与|还是|比){_USED})"
_COMPARE = re.compile(rf"({_CPU}|系统盘|启动盘|数据盘|数据卷|硬盘|磁盘){_WHEN}(?:哪个|哪一?项|哪边)?(?:更?[多大高][呀啊呢]?)?{_BOTH}(?:哪个|哪一?项|哪边)?(?:更?[多大高]点?)?")
_KIND = "|".join(CAPACITY)
_SIZE = re.compile(
    rf"({_KIND}){_WHEN}(用量|已用量?|已占用|可用|空闲|剩余|还剩|总共|一共|总量|总容量|占用量?)"
    rf"(?:的|容量|空间|有|是|多少|吗|啊|呀|呢|了|大概|还){{0,5}}(?:能|请|按|就|直接)?"
    r"(?:换成|折算成|换算成|用|按|单位用)([mgt](?:ib|b)?|兆|吉)(?:有多少|是多少|算|计算|来算)?")
_TOTAL = re.compile(
    rf"({_KIND}){_WHEN}(?:一共|总共|合计|总量|总容量|总空间|总数)?(?:有多大|多大|有多少|多少)"
    rf"(?:啊|呀|呢|现在|还|目前|已经|各自|和|以及){{0,4}}(用了|已用|占了|剩|可用|空闲|剩下|空着)(?:多大|多少|几个[g吉])")


def detail_field(clause):
    """规范串只允许已列举的指标和结果口径。完整匹配，不能附带背景、标识或另一项动作。"""
    if field := MODES.get(clause.replace("cpu", "CPU")):
        return field
    if _DISK_COMPARE.fullmatch(clause):
        return "disk"
    if match := _SIZES.fullmatch(clause) or _PAIR.fullmatch(clause):
        if match[2] == "空闲" and match[1] != "内存":
            return ""
        return CAPACITY[match[1]][0]
    return ""


def qualified(body):
    """从完整附加问题推导单次采样需求。百分数不四舍五入，数据卷和系统卷不能合并。"""
    if match := _CLOCK.fullmatch(body):
        return "time", "时间用" + ("十二" if match[1] in {"12", "十二"} else "二十四") + "小时制"
    if match := _WEEKS.fullmatch(body):
        weeks = spoken_integer(match[2])
        if 0 < weeks <= 999:
            op = "超过" if match[1] == "超过" else "达到"
            return "boot", f"开机是否{op}{weeks * 7}天"
    if match := _ELAPSED.fullmatch(body):
        return "boot", "开机到现在有多少" + match[1]
    if _GAP.fullmatch(body):
        return "battery", "电量离满电差几个百分点"
    if _COMBINED.fullmatch(body):
        return "battery", "供电和充电状态"
    if _CHARGE.fullmatch(body):
        return "battery", "正在充电吗"
    if _SUPPLY.fullmatch(body):
        return "battery", "接着电源吗"
    if match := _FRACTION.fullmatch(body):
        denominator, numerator = spoken_integer(match[2]), spoken_integer(match[3])
        if 0 <= numerator <= denominator and denominator and numerator * 100 % denominator == 0:
            label = "空闲率" if match[1].startswith("空") else "占用率"
            return "cpu", f"CPU{label}是否达到百分之{100 * numerator // denominator}"
    if match := _COMPARE.fullmatch(body):
        if match[1] in CAPACITY:
            return "disk", CAPACITY[match[1]][1] + "已用与可用比较"
        return "cpu", "CPU占用率与空闲率比较"
    if match := _SIZE.fullmatch(body) or _TOTAL.fullmatch(body):
        field, noun = CAPACITY[match[1]]
        mode = match[2]
        if re.search("用量|已用|占|用了", mode):
            basis = "已用"
        elif re.search("总|一共", mode):
            basis = "总量"
        else:
            basis = "空闲" if field == "memory" and mode in {"空闲", "空着"} else "可用"
        if match.re is _SIZE:
            return field, noun + basis + "按" + match[3].upper()
        return field, noun + "总量及" + basis
    return None
