"""把有口语背景的本机读数收束成单项规范问句。先后各段均需匹配，原句不进入设备接口。"""

import re
import unicodedata


_HOST = (r"(?:(?:我(?:们)?|咱(?:们)?)(?:(?:现在|目前|当前|正?在)?(?:使用|用))?的?)?"
         r"(?:(?:你(?:所在|在用|运行)|(?:正?在|正)?(?:跑|运行)着?你)的)?"
         r"(?:这(?:台|部|个)?)?(?:苹果电脑|macbook(?:pro|air)?|mac(?!os)|笔记本(?:电脑)?|"
         r"电脑|本机|主机|计算机|机器|机子)")
_HOST_FIRST = re.compile(rf"{_HOST}(?:这边|上面?|里面?)?的?")
_HOST_LAST = re.compile(rf"(?:我?(?:说的是|指的是)|就看|就查|用的是|按){_HOST}(?:的(?:状态|信息|读数|数据))?$")
_NOW = r"(?:现在|目前|眼下|此刻|当前|这会儿?|这时候|当下|此时|今天)"
_ASK = (r"看看|查查|瞧瞧|瞅瞅|读读|说说|我想(?:知道|确认|核实|了解)|"
        r"(?:查看|检查|播报|告诉我|确认|核对|核实|说|查|看|瞅|瞧|念|报|读)(?:出来|一?下|一眼|一声|给我听听?)?")
_PREFIX = re.compile(rf"(?P<ask>{_ASK})|"
                     rf"(?P<polite>请问|请你?|你?(?:能不能|可不可以|能否|可以|能(?!用))|你?帮我|帮忙|替我|给我|麻烦你?|"
                     rf"劳驾|直接|先|你|嗯|哎|诶|按|从|{_NOW}的?)")
_TAIL = re.compile(r"(?:哈|呢|啊|呀|吧|啦|呗|嘛|谢谢|就行|就好|即可|来着)$")
_REPORT = re.compile(r"(?:你|请你?|麻烦你?)?(?:帮我|替我|给我)?(?:确认|核对|核实|查|看|报|说|念|读|告诉我)"
                     r"(?:一?下|出来|一声)?(?:给我听听?|给我)?$")
_INQUIRY = re.compile(r"哪|谁|什么|啥|几|多少|多大|多高|如何|怎么样|是否|是不是|有没|开没开|是开是关|正常不正常|"
                       r"还是|[吗么没呢]$|了没有$")
_SCOPE = re.compile(r"^[a-z0-9\u4e00-\u9fff\s，,。？！?!；;\-]+$")
_SCHEDULE = re.compile(r"设定|定时|提醒|每隔|下次|回头|以后|下周|明天|明早|昨天|昨晚|再帮我|然后")
_SIDEBAR = re.compile(r"我(?:刚刚?|才|刚才)(?:开|关|打开|关掉|关闭|退出)了?(?:几个|好几个|不少|一堆|很多|一些)"
                      r"(?:窗口|东西|程序|应用|软件|标签页)(?:了)?$")

# 背景只能绑定同类读数，不能借由背景省略另一项动作、第三方或新的目标。
_CONTEXTS = (
    ({"muted", "volume", "audio"}, re.compile(
        r"(?:我|这边)?(?:怎么|为什么|好像|突然|有点|完全)?(?:听不见|听不到|没声音|听不清|声音太小|没有声音)(?:了|呢|啊)?")),
    ({"battery", "low_power", "battery_health"}, re.compile(
        r"我(?:马上|等会儿?|一会儿?|待会儿?|准备|正准备|打算|现在)?(?:准备|打算|就)?(?:要|想)?"
        r"(?:拔(?:掉|下)?(?:电源线?|充电线|线)|出门|出发|出差|离开|动身)(?:走人|出门|出发|离开|了)?")),
    ({"disk", "memory"}, re.compile(
        r"我(?:打算|准备|想|正准备)(?:下载?|拷贝?|复制|保?存|导出|搬)(?:一?个|一?份)?(?:大|较大|很大)?(?:文件|视频|压缩包|素材)")),
    ({"time"}, re.compile(
        r"我(?:正在|在|想|要|准备|正)?(?:对表|校对时间|校准时钟|对时|核对时间|调表|对钟|核对日期)(?:呢|了)?|"
        r"我(?:现在)?(?:在|待在)(?:屋里|外面|厨房|阳台|房间|楼上|楼下|客厅|卧室)(?:里|上|那边)?"
        r"不(?:方便|想)(?:再|专门)?(?:往|回|到|去)?(?:屋里|房间|桌边|电脑前|客厅)?(?:跑|走|去|看表|看时间|看电脑)(?:了|一趟)?")),
    ({"wifi_power", "wifi"}, re.compile(
        r"(?:家里|屋里|这里|这边)?(?:的)?(?:路由器|无线网|网络|宽带)(?:刚才?|刚刚|才)?(?:换过|动过|断过|调整过|重启过|重启了|断了)(?:了)?")),
    ({"os_version", "cpu_cores", "model_family", "private"}, re.compile(
        r"我(?:正?在|正|想|要|得|准备)?(?:填表|填资料|记(?:一?下|个)?配置|核对配置|核对资料)(?:呢|了)?")),
    ({"audio"}, re.compile(
        r"我(?:刚刚?|刚才)?(?:插上|插入|连上|接上|连接)了?(?:外接|有线|无线|蓝牙)?(?:耳机|音箱|麦克风)(?:了)?")),
    ({"peak"}, re.compile(
        r"我(?:怀疑|感觉|觉得)(?:有东西|有程序|有应用)(?:在|特别|很)?(?:占|吃|占用)(?:内存|资源|cpu)")),
)

# 限定状态问法和字段。这里只把问法变成原有授权器能完整读回的规范短句。
_VALUE = r"(?:是|有|为|到了?|还有|开到|开了|调到|设在)?(?:多少|多大|多高|百分之几|百分之多少|几成|几格)"
_SWITCH = (r"(?:(?:还|是|已|已经|现在|有没(?:有)?|是否|是不是)?(?:开着的?|关着的?|开的|关的|启用了|开启了|打开了|"
           r"开没开|开了|关了|关闭了|在用|生效)|(?:是否|是不是|有没(?:有)?)(?:已经|还)?(?:开启|启用|打开|关闭|开|关)|"
           r"是开是关|是开着还是关着|状态)(?:了?没(?:有)?)?")
_ON_FIRST = (r"(?:是否|有没(?:有)?|是不是|还|现在|是)?(?:开着|关着|开没开|开了|在用|用了|开启了|启用了|处于|打开了)|"
             r"(?:还有没(?:有)?|是否)(?:开|开启|启用)")
_WIFI = r"(?:wi-?fi|无线网(?:络)?|无线局域网)"
_MODE = r"(?:低电量|低功耗|省电|节能)模式"
_CLOCK = r"(?:系统|本地)?(?:时间|时钟|日期)"
_VERSION = r"(?:系统|操作系统|macos)"
_CORES = r"(?:cpu|中央处理器|处理器|芯片)"
_SUPPLY = r"(?:电池|内置电池)(?:供电)?"
_ADAPTER = r"(?:外接|外部)?(?:电源(?:适配器)?|充电器|适配器)(?:供电)?"
_DISK = r"(?:硬盘|磁盘|系统盘|启动盘|存储空间|储存空间)"
_QTY = r"(?:总共|总计|一共|合计|合起来|总|加起来)?(?:有|是|为)?(?:多少|几)(?:个|台|块)?"
_UNIT = r"(?:个)?(?:g(?:ib|b)?|吉)"
_SIZE = r"(?:多少(?:个?g(?:ib|b)?|吉)?|几(?:个?g(?:ib|b)?|吉)|多大)"
_HARDWARE = r"(?:内置|内建|自带|机身自带)(?:的)?(?:硬盘|磁盘|存储空间|储存空间|固态硬盘|ssd)"
_TOTAL = r"(?:总共|总计|一共|合起来|合计|加起来|总)?(?:的)?(?:总容量|总大小|总空间|容量|大小|空间)?(?:是|有|为)?"
_QUIET = r"(?:系统|输出|默认输出|扬声器|声音|音量|音频)?(?:的)?(?:是否|是不是|有没有|还|是)?(?:开着|开启了|处于|已经|已|在)?静音(?:状态|模式|了|着|开着|开没开|了没(?:有)?)?"
_SWITCH_ONLY = (("low_power", "低电量模式状态", _MODE), ("wifi_power", "无线网络电源开关状态", _WIFI))
_NAMES = (
    ("muted", "是否静音", _QUIET),
    ("volume", "音量是多少", rf"(?:默认|当前|系统|播放|扬声器)?的?(?:输出|播放)?音量(?:的)?(?:大小|设置|百分比)?(?:{_NOW})?(?:{_VALUE})?"),
    ("brightness", "内置屏幕亮度是多少", rf"(?:内置|内建|自带|默认)?的?(?:屏幕|显示屏|屏)(?:的)?(?:{_NOW})?亮度(?:的)?(?:{_NOW})?(?:{_VALUE})?"),
    ("os_version", "系统版本", rf"(?:当前|安装|运行|装|用)?的?{_VERSION}(?:的)?(?:{_NOW})?(?:具体|完整|实际)?"
     rf"(?:是?(?:哪一?个|什么|哪个|啥|几)版本|(?:版本号?|小版本)(?:是|为)?(?:哪一?个|什么|多少|几)?)"
     r"(?:(?:后面|后头|后边)?(?:的)?(?:小版本|补丁号|小版本号)(?:也|都|一起)?(?:带上|报上|说上|报|读|说)?(?:一?下|出来)?)?"),
    ("battery_health", "电池健康状态正常吗", rf"(?:内置)?电池的?健康(?:度|状态|情况|状况)?(?:{_NOW})?(?:显示|提示|是|还)?(?:正常|正常不正常|好不好|如何|怎么样)"),
    ("active_displays", "有几个活动显示器", rf"(?:接着|连着|连接了|接了|在用|有)?{_QTY}(?:显示屏|显示器|屏幕|屏)(?:内屏|内置屏|内建屏|自带屏|笔记本屏幕)(?:也|都)?(?:算|算上|包括在内|计入)"),
    ("cpu_cores", "CPU逻辑核心数", rf"(?:{_CORES}的?)?{_QTY}逻辑(?:核|核心)(?:可用|能用)?|(?:{_CORES}的?)?(?:(?:可用|能用)的?)?逻辑(?:核|核心)(?:数|数量)?{_QTY}(?:可用|能用)?"),
    ("cpu_cores", "CPU物理核心数", rf"(?:{_CORES}的?)?{_QTY}物理(?:核|核心)(?:可用|能用)?|(?:{_CORES}的?)?(?:(?:可用|能用)的?)?物理(?:核|核心)(?:数|数量)?{_QTY}"),
    ("battery", "供电来源", rf"(?:供电(?:来源|方式)?)?(?:走|靠|是|在用|用的?是?|接的?是?)?"
     rf"(?:{_SUPPLY}还是{_ADAPTER}|{_ADAPTER}还是{_SUPPLY}|哪种电源|什么供电|什么电源)"),
    ("battery", "电量", rf"(?:电池|电池电量|电量|电)(?:{_NOW})?(?:还|大概|剩下|剩|剩余|只)?{_VALUE}(?:的?电量?)?"),
    ("memory", "内存已用量", rf"(?:当前|物理|统一|运行)?(?:内存|ram)(?:{_NOW})?(?:占了|占用|用了|用掉|已经用|已用|实际用了)(?:了)?{_SIZE}"),
    ("disk", "内置硬盘总容量", rf"{_HARDWARE}的?(?:总容量|{_TOTAL}{_SIZE})"),
    ("disk", "可用磁盘空间", rf"(?:{_DISK}的?)?(?:还|现在还|目前还)?(?:空出来|空出|空余|空着)(?:了|有)?"
     rf"(?:多少|几){_UNIT}(?:的?空间)?"),
    ("time", "当前时区", rf"(?:系统|本地|所在)?时区(?:{_NOW})?(?:(?:设在|设成|设置在|设置成|设为|是|用的|用的是|选的|选的是)?(?:哪儿|哪里|什么|啥|哪一?个|多少|哪个时区)了?)?"),
    ("time", "时间精确到秒", rf"(?:具体|实际|系统|本地|准确)?(?:的)?(?:时分秒|时间精确到秒|几点几分几秒|几时几分几秒)"),
    ("time", "时间", r"(?:具体|实际|系统|本地|准确)?的?(?:时间|时刻|时钟|几点几分)(?:准确|精确|报)?到分钟?"),
    ("time", "日期", rf"(?:{_CLOCK})?(?:{_NOW})?(?:是)?(?:几月几号|几月几日|几号|星期几|周几|礼拜几|哪天)"),
    ("model_family", "通用机型名称", r"(?:产品|通用|系统|硬件)?(?:机型|产品型号)的?(?:名称|名字)(?:是|叫|为)?(?:什么|哪个|啥)?"),
)
_RULES = tuple((field, clause, re.compile(pattern)) for field, clause, pattern in _NAMES) + tuple(
    (field, clause, re.compile(rf"(?:{name}(?:的)?(?:电源)?(?:开关|功能)?(?:{_NOW})?{_SWITCH}|(?:{_ON_FIRST}){name})"))
    for field, clause, name in _SWITCH_ONLY
)


_APP = r"(?:进程|程序|应用(?:程序)?|软件)"
_PEAK = re.compile(rf"最(?:占用|吃|占|消耗)(?P<resource>内存|cpu|处理器)的?(?:是)?(?:哪一?个|哪款){_APP}")
_PEAK_AFTER = re.compile(rf"是?(?:哪一?个|哪款){_APP}(?:占用|吃|占|消耗)(?P<resource>内存|cpu|处理器)最[多高大]")
_PEAK_FIRST = re.compile(rf"是?(?:哪一?个|哪款){_APP}最(?:占用|吃|占|消耗)(?P<resource>内存|cpu|处理器)")
_PRIVATE_SIGNAL = re.compile(
    r"(?:本地|内网|局域网|当前|外网|公网|无线)?ip(?:地址|v[46])?(?:是|有|多少|$)|ssid|主机名|用户名|"
    r"电脑名|设备名|机器名|网络名|蓝牙名|麦克风|输入设备|输出设备|哪(?:一)?个设备|(?:连着|连的|连接的|用的)"
    rf"(?:是)?(?:哪个|哪一?个|什么){_WIFI}|{_WIFI}的?(?:名字|名称|密码|标识|地址)")
_PRIVATE_RULES = (
    ("private", re.compile(r"(?:电脑|机器|设备|主机|主机设备|本机)?的?(?:名称|名字|主机名|电脑名|设备名)"
                           r"(?:是|叫)?(?:什么|哪个|啥)?(?:给我)?"), "电脑名称不在读数权限内。可以查通用机型标识符。"),
    ("private", re.compile(r"(?:本地|局域网|内网|外网|公网|当前)?(?:ip(?:v[46])?|网卡)(?:的)?(?:地址)?(?:是|为)?(?:多少|什么|哪个)?"),
     "我不能读取网络地址。可以查无线开关和连接状态。"),
    ("private", re.compile(rf"(?:已|正在|正|还)?(?:连着|连接的|连的|在用的|用的?|接入的)(?:是)?(?:哪一?个|什么){_WIFI}(?:名称|名字)?|"
                           rf"(?:正在|正|当前)?(?:连接的|连的|接的|用的|接入的|使用的)?{_WIFI}(?:的)?(?:名字|名称|ssid)?(?:叫|是)(?:什么|哪一?个)|"
                           rf"{_WIFI}(?:连的|在用的|用的|连接的)(?:是)?(?:哪一?个|什么)|"
                           rf"(?:{_WIFI}的?)?(?:ssid|网络名|网络名称|网络名字)(?:是|叫)?(?:什么|哪个|啥)?"),
     "无线网络名称不在读数权限内。可以确认是否连上无线网络。"),
    ("audio", re.compile(r"(?:选的|在用的|使用的|默认的?|当前的?)?(?:(?:输入|输出|录音|播放)设备|"
                         r"(?:输入|输出|录音|播放)?(?:麦克风|音频设备|声音设备|耳机|扬声器))"
                         r"(?:现在|目前|当前)?(?:用的?|选的?|的?选择)?(?:是)?(?:哪一?个|哪一?台|什么)|"
                         r"(?:正在|正)?(?:往|从|用|在)(?:哪一?个|哪台)(?:设备|音箱|耳机)"
                         r"(?:出声儿?|播放|录音|收音)"),
     "我不能读取音频设备名称。可以查默认输出音量和静音状态。"),
)


def _clean(text):
    """保留全部词，禁止把引号、控制符和相邻数值清理成有效请求。"""
    if not isinstance(text, str) or not 4 <= len(text) <= 100 or re.search(r"[\x00-\x1f\x7f]", text):
        return ""
    key = unicodedata.normalize("NFKC", text).casefold()
    if not _SCOPE.fullmatch(key) or _SCHEDULE.search(key):
        return ""
    return re.sub(r"[\s,，。？！?!；;]", "", key)


def private_context(text):
    """只用于阻止将本机目标带出公开搜索，不能据此授权读取。"""
    return bool(re.search(_HOST, text) and _PRIVATE_SIGNAL.search(text))


def _framed(key):
    """消费完整的主语、时间、查阅动词与口语背景。每个小句必须有明确用途。"""
    fields = None
    for allowed, before in _CONTEXTS:
        if matched := before.match(key):
            fields = allowed
            key = key[matched.end():]
            break
    if last := _SIDEBAR.search(key):
        if fields:
            return None
        fields = {"memory", "cpu", "pressure", "swap"}
        key = key[:last.start()]
    key = _TAIL.sub("", key)
    owner = False
    if last := _HOST_LAST.search(key):
        owner = True
        key = key[:last.start()]
    report = _REPORT.search(key)
    if report:
        key = _TAIL.sub("", key[:report.start()])
    if command := re.match(r"^(?:请你?|麻烦你?|你|帮我)?把", key):
        if not report:
            return None
        key = key[command.end():]
    asked = bool(report)
    for _ in range(12):
        if host := _HOST_FIRST.match(key):
            if owner:
                break
            owner = True
            key = key[host.end():]
        elif term := _PREFIX.match(key):
            asked |= bool(term["ask"])
            key = key[term.end():]
        elif position := re.match(rf"^(?:咱们|我们)(?={_NOW}{_HOST})", key):
            key = key[position.end():]
        elif owner and (clock := re.match(rf"^{_CLOCK}(?=(?:你|给我|请|帮我|报|读|念))", key)):
            if fields and "time" not in fields:
                return None
            fields = {"time"}
            key = key[clock.end():]
        else:
            break
    if not (owner and key and (asked or _INQUIRY.search(key))):
        return None
    body = re.sub(r"(?<![什怎])[吗么呢]$", "", key)
    return body, fields


def phrase(text):
    """产生一项固定字段和规范问法；调用方还须使用 read_fields 重新验证整句。"""
    if not (key := _clean(text)) or not (parsed := _framed(key)):
        return None
    body, allowed = parsed
    for field, clause, pattern in _RULES:
        if (allowed is None or field in allowed) and pattern.fullmatch(body):
            return field, "查一下本机" + clause
    if allowed is None or "peak" in allowed:
        if peak := _PEAK.fullmatch(body) or _PEAK_AFTER.fullmatch(body) or _PEAK_FIRST.fullmatch(body):
            if peak["resource"] == "内存":
                return "process_memory", "本机哪个进程最占内存"
            return "process_cpu", "本机哪个进程最占CPU"
    return None


def private_device_reply(text):
    """对明确索要非公开标识的完整问句只给固定能力说明，不读取任何设备，也不拼入原文。"""
    if (key := _clean(text)) and (parsed := _framed(key)):
        body, allowed = parsed
        for group, matcher, reply in _PRIVATE_RULES:
            if (allowed is None or group in allowed) and matcher.fullmatch(body):
                return reply
    return ""
