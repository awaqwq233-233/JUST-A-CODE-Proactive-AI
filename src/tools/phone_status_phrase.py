"""把有口语背景的本机读数收束成单项规范问句。先后各段均需匹配，原句不进入设备接口。"""

import re
import unicodedata

from .phone_measures import spoken_integer


_HOST = (r"(?:(?:我(?:们)?|咱(?:们)?)(?:(?:现在|目前|当前|正?在)?(?:使用|用))?的?)?"
         r"(?:(?:你(?:所在|在用|运行)|(?:正?在|正)?(?:跑|运行)着?你)的)?"
         r"(?:这(?:台|部|个|儿|边)?)?(?:苹果(?:电脑|本|笔记本(?:电脑)?)|macbook(?:pro|air)?|mac(?!os)|笔记本(?:电脑)?|"
         r"电脑|本机|主机|计算机|机器|机子)")
_HOST_FIRST = re.compile(rf"{_HOST}(?:这边|上面?|里面?)?的?")
_HOST_LAST = re.compile(rf"(?:我?(?:说的是|指的是)|就看|就查|用的是|按){_HOST}(?:的(?:状态|信息|读数|数据))?$")
_NOW = r"(?:现在|目前|眼下|此刻|当前|这会儿?|这时候|当下|此时|今天)"
_ASK = (r"看看|查查|瞧瞧|瞅瞅|瞄瞄|读读|说说|我?想(?:知道|确认|核实|了解|听听|看|查|问)(?:一?下)?|"
        r"(?:查看|检查|播报|告诉我|确认|核对|核实|核|说|查|看|瞅|瞧|瞄|念|报|读)(?:出来|一?下|一?眼|一声|给我听听?|个(?=这|我|本机|电脑|mac))?")
_PREFIX = re.compile(rf"(?P<ask>{_ASK})|"
                     rf"(?P<polite>请问|请你?|你?(?:能不能|可不可以|能否|可以|能(?!用))|你?帮我|帮忙|替我|给我|麻烦你?|"
                     rf"劳驾|直接|先|还是(?=查|看|报|核实)|你给(?=报|说|查|读)|你|嗯|哎|诶|按|从|{_NOW}的?)")
_TAIL = re.compile(r"(?:哈|呢|啊|呀|吧|啦|呗|嘛|谢谢|就行|就好|即可|来着)$")
_REPORT = re.compile(r"(?:你|请你?|麻烦你?)?(?:能不能|能否|可以|能)?(?:帮我|替我|给我)?(?:确认|核对|核实|查|看|报|说|念|读|告诉我)"
                     r"(?:一?下|出来|一声|到)?(?:给我听听?|给我)?(?:吗|么)?$")
_INQUIRY = re.compile(r"哪|谁|什么|啥|几|多少|多大|多久|多长时间|多高|如何|怎么样|是否|是不是|有没|开没开|够不够|是开是关|正常不正常|"
                       r"还是|[吗么没呢]$|了没有$")
_SCOPE = re.compile(r"^[a-z0-9\u4e00-\u9fff\s，,。？！?!；;\-]+$")
_SCHEDULE = re.compile(r"设定|定时|提醒|每隔|下次|回头|以后|下周|明天|明早|昨天|昨晚|再帮我|然后")
_SIDEBAR = re.compile(r"我(?:刚刚?|才|刚才)(?:开|关|打开|关掉|关闭|退出)了?(?:几个|好几个|不少|一堆|很多|一些)"
                      r"(?:窗口|东西|程序|应用|软件|标签页)(?:了)?$")

# 背景只能绑定同类读数，不能借由背景省略另一项动作、第三方或新的目标。
_CONTEXTS = (
    ({"muted", "volume", "audio", "builtin_input", "builtin_output"}, re.compile(
        r"(?:我|这边)?(?:声音|音质)?(?:怎么|为什么|好像|突然|有点儿?|完全)?(?:闷|听不见|听不到|没声音|听不清|声音太小|没有声音)(?:了|呢|啊)?")),
    ({"battery", "low_power", "battery_health", "battery_full"}, re.compile(
        r"我(?:马上|等会儿?|一会儿?|待会儿?|准备|正准备|打算|现在)?(?:准备|打算|就)?(?:要|想)?"
        r"(?:拔(?:掉|下)?(?:电源线?|充电线|线)|出门|出发|出差|离开|动身)(?:走人|出门|出发|离开|了)?")),
    ({"disk", "memory"}, re.compile(
        r"我(?:打算|准备|想|正准备|就|要)(?:下载?|拷贝?|复制|保?存|导出|搬|剪辑?|安装|装)(?:一?个|一?份|一?段)?"
        r"(?:大|小|较大|很大)?(?:文件|视频|压缩包|素材|软件|程序|应用)")),
    ({"time"}, re.compile(
        r"(?:你?帮我|我(?:正在|在|想|要|准备|正)?)(?:对表|校对时间|校准时钟|对时|对个?点儿?|核对时间|调表|对钟|核对日期)(?:呢|了)?|"
        r"我(?:现在)?(?:在|待在)(?:屋里|外面|厨房|阳台|房间|楼上|楼下|客厅|卧室)(?:里|上|那边)?"
        r"不(?:方便|想)(?:再|专门)?(?:往|回|到|去)?(?:屋里|房间|桌边|电脑前|客厅)?(?:跑|走|去|看表|看时间|看电脑)(?:了|一趟)?")),
    ({"wifi_power", "wifi"}, re.compile(
        r"(?:家里|屋里|这里|这边)?(?:的)?(?:路由器|无线网|网络|宽带)(?:刚才?|刚刚|才)?(?:换过|动过|断过|调整过|重启过|重启了|断了)(?:了)?")),
    ({"os_version", "os_build", "cpu_cores", "model_family", "chip", "private"}, re.compile(
        r"我(?:正?在|正|想|要|得|准备)?(?:填表|填资料|记(?:一?下|个)?配置|核对配置|核对资料)(?:呢|了)?")),
    ({"audio", "builtin_input", "builtin_output"}, re.compile(
        r"我(?:刚刚?|刚才)?(?:插上|插入|连上|接上|连接)了?(?:外接|有线|无线|蓝牙)?(?:耳机|音箱|麦克风)(?:了)?")),
    ({"peak"}, re.compile(
        r"我(?:怀疑|感觉|觉得)(?:有东西|有程序|有应用)(?:在|特别|很)?(?:占|吃|占用)(?:内存|资源|cpu)")),
    ({"memory", "cpu", "pressure", "swap"}, re.compile(
        r"(?:这个|同一?个|那个)?(?:软件|应用|程序|系统|电脑)(?:刚才|刚刚|之前|方才)(?:还|都|一直)?"
        r"(?:挺|很|蛮)?(?:正常|流畅|顺畅|顺|卡|慢)(?:着|的|了)?(?:呢|啊)?")),
)

_AFTER = (
    ({"muted", "volume"}, re.compile(r"我(?:有点儿?|不太|还是)?听不(?:见|清楚?|准|到)(?:了|呢)?$")),
    ({"battery", "battery_full"}, re.compile(
        r"我(?:好|想|得)?(?:看(?:看)?|决定|确认(?:一?下)?)?(?:要不要|需不需要|用不用)(?:带|拿)(?:上)?(?:充电器|充电线|电源线|线|适配器)$")),
    ({"chip", "cpu_cores", "model_family", "os_version"}, re.compile(
        r"我(?:有点儿?|已经)?(?:记不住|记不清|忘记|忘)(?:是)?(?:第几代|哪一?款|哪个版本|几核)?了?$|"
        r"你?(?:帮我|给我)?(?:读|查|看|报)一?下(?:本机)?(?:系统|硬件)?配置$|"
        r"(?:直接)?从本机(?:的)?(?:系统|硬件)(?:信息)?(?:里|上)?(?:取|查|读|看)(?:一?下|出来)$")),
    ({"external_display"}, re.compile(
        r"(?:内屏|内置|内建|自带)(?:的)?(?:屏幕|屏|显示器)?(?:别算|不算|不计|不包括|不计入)(?:在内|进去)?$")),
)

# 限定状态问法和字段。这里只把问法变成原有授权器能完整读回的规范短句。
_VALUE = r"(?:是|有|为|到了?|还有|开到|开了|调到|设到|设在)?(?:多少|多大|多高|百分之几|百分之多少|几成|几格)了?"
_SWITCH = (r"(?:(?:还|是|已|已经|现在|有没(?:有)?|是否|是不是)?(?:开着的?|关着的?|开的|关的|启用了|开启了|打开了|"
           r"开没开|开了|关了|关闭了|在用|生效)|(?:是否|是不是|有没(?:有)?)(?:已经|还)?(?:开启|启用|打开|关闭|开|关)|"
           r"是开是关|是开着还是关着|是?(?:打开|开启|关闭|启用)状态|状态)(?:了?没(?:有)?)?")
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
_BUILTIN = r"(?:内建|内置|自带)的?"
_DEFAULT = r"(?:系统|声音|音频)?默认(?:的)?(?:正在|在)?(?:使用|用|选用|选)?的?(?:是|是不是|是否|走)?"
_MEMORY = r"(?:(?:物理|统一|运行)的?)?(?:内存|ram)"
_WHEN = rf"(?:的)?(?:{_NOW})?(?:的)?"
_FULL = rf"(?:(?:电池|电量){_WHEN})?(?:有没有|是不是|是否|是)?(?:已(?:经)?)?(?:充满电?|充好电)(?:了)?(?:没(?:有)?)?"
_CHARGING = r"(?:还)?(?:正在|在)充电(?:中)?"
_SWITCH_ONLY = (("low_power", "低电量模式状态", _MODE), ("wifi_power", "无线网络电源开关状态", _WIFI))
_NAMES = (
    ("bluetooth", "蓝牙开着吗", rf"蓝牙{_WHEN}(?:开关|开关状态|状态)"),
    ("wifi_power", "无线网络电源开关状态", rf"{_WIFI}{_WHEN}(?:电源)?开关(?:状态)?"),
    ("wifi", "已连接WiFi吗", rf"{_WIFI}{_WHEN}(?:连接|关联)(?:情况|状态)(?:如何|怎么样)?"),
    ("builtin_input", "默认声音输入是否内建", rf"{_DEFAULT}(?:声音|音频)?(?:输入|麦克风|输入设备){_WHEN}(?:是|是不是|是否|用的是|走)?{_BUILTIN}(?:麦克风|设备|话筒)?|"
     rf"{_DEFAULT}{_BUILTIN}(?:麦克风|话筒)(?:收音的?)?"),
    ("builtin_output", "默认声音输出是否内建", rf"{_DEFAULT}(?:声音|音频)?(?:输出|扬声器|输出设备){_WHEN}(?:是|是不是|是否|用的是|走)?{_BUILTIN}(?:扬声器|设备|喇叭)?|"
     rf"{_DEFAULT}{_BUILTIN}(?:扬声器|喇叭|音箱)(?:出声的?)?"),
    ("screen_pixels", "内建屏当前模式像素尺寸",
     rf"(?:内屏|{_BUILTIN}(?:屏幕|屏|显示屏|显示器)){_WHEN}(?:显示|模式)?(?:分辨率|像素尺寸)(?:是|有|为)?(?:多少|多大|多少像素)?"),
    ("external_display", "接了几个外置显示器",
     rf"(?:接着|连着|连接了|接了|接上了|在用|在线的?|有)?{_QTY}(?:外接|外置|外部)的?(?:显示器|屏幕|屏|显示屏)|"
     rf"(?:外接|外置|外部)的?(?:显示器|显示屏|屏幕|屏){_WHEN}(?:在用的?|在线的?|接了)?{_QTY}"),
    ("os_build", "系统构建号", rf"{_VERSION}{_WHEN}(?:构建号|构建版本号|内部版本号|build号?)(?:是|为)?(?:什么|多少|哪个|几)?"),
    ("chip", "芯片型号", rf"{_CORES}{_WHEN}(?:名称|名字|型号)(?:是|叫)?(?:什么|啥|哪个)?|"
     r"(?:装|搭载|配|用)(?:的|了)?是?(?:苹果|apple(?:silicon)?|英特尔|intel)(?:的)?(?:芯片|处理器|cpu)?还是"
     r"(?:苹果|apple(?:silicon)?|英特尔|intel)(?:的)?(?:芯片|处理器|cpu)?"),
    ("model_family", "通用机型名称", r"(?:是|属于)?(?:什么|啥|哪一?[个款种])(?:机型|型号)|(?:机型|型号)(?:是|叫)?(?:什么|啥|哪一?[个款种])"),
    ("pressure", "内存压力正常吗", rf"{_MEMORY}的?压力{_WHEN}(?:值|状态|等级)?(?:是否|是|是不是|还)?(?:正常的?|正常不正常|怎么样|如何|多大|什么颜色)?"),
    ("memory", "内存总量", rf"{_MEMORY}{_WHEN}(?:一共|总共|合计|总计)?(?:安装|装|配|配置|搭载)了?的?{_SIZE}"),
    ("swap", "交换空间用了多少", rf"(?:有|用了|占用)(?:多少|几{_UNIT})(?:交换空间|交换内存|swap)(?:正在?使用|在用|在使用|已用|使用)中?"),
    ("cpu", "CPU占用率", rf"(?:cpu|中央处理器|处理器){_WHEN}(?:使用|占用|用|占)(?:情况|率|比例)?(?:了)?{_VALUE}"),
    ("boot", "开机日期", r"(?:这回|这次|最近一次|上一次)?(?:(?:是|在)?(?:哪一?天|何时|什么时候|哪天|几月几号|几日|几号)(?:开机|启动|重启)的?|(?:开机|重启|启动)日期)"),
    ("wifi", "已连接WiFi吗", rf"(?:已经?|还|现在)?(?:连上|连接上|接入)了?{_WIFI}了?没(?:有)?|"
     rf"(?:是否|有没有|是不是)(?:已经?|还)?(?:连上|接入|连接上)了?{_WIFI}|"
     rf"{_WIFI}{_WHEN}(?:是否|有没有|是不是)(?:已(?:经)?|还)?(?:连上|连接上|连接|接入)了?"),
    ("battery_full", "电池是否充满", rf"(?:系统)?(?:显示|提示)?{_FULL}(?:吗?还是{_CHARGING})?|"
     rf"(?:电池{_WHEN})?{_CHARGING}还是{_FULL}"),
    ("battery", "正在充电吗", rf"(?:电池{_WHEN})?(?:正不正在|在不在|是不是在|是否在|有没有在|正在)充电"),
    ("battery", "电量", rf"(?:电池|电量|电池电量){_WHEN}(?:剩余|还剩)?(?:电量)?(?:百分比|百分数|比例)(?:是|有)?(?:多少|几)?"),
    ("disk", "系统盘可用空间", rf"(?:系统盘|启动盘){_WHEN}(?:还|可用空间还)?(?:有|剩下?|能用){_SIZE}(?:空间)?(?:能用|可用|可以用)?"),
    ("muted", "是否静音", _QUIET),
    ("volume", "音量是多少", rf"(?:默认|当前|系统|播放|扬声器)?的?(?:输出|播放)?(?:总|主)?音量(?:的)?(?:大小|设置|百分比)?(?:{_NOW})?(?:{_VALUE})?"),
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
    ("time", "当前时区", rf"(?:系统|本地|所在)?时区(?:{_NOW})?(?:设置|偏移)?(?:(?:设在|设成|设置在|设置成|设为|是|用的|用的是|选的|选的是)?(?:哪儿|哪里|什么|啥|哪一?个|多少|哪个时区)了?)?"),
    ("time", "时间精确到秒", rf"(?:具体|实际|系统|本地|准确)?(?:的)?(?:时分秒|(?:时间|时刻|时钟)(?:精确|准确|报|读|念|说)到秒钟?|几点几分几秒|几时几分几秒)"),
    ("time", "时间", r"(?:具体|实际|系统|本地|准确)?的?(?:时间|时刻|时钟|几点几分)(?:准确|精确|报)?到分钟?"),
    ("time", "时间", r"(?:系统|本地)?(?:时间|时刻|几点几分|时钟|几点)"),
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
    r"电脑名|设备名|机器名|网络名|蓝牙名|麦克风|输入设备|输出设备|默认(?:声音|音频)?(?:输入|输出)|"
    r"(?:设备|声卡|音频|扬声器|喇叭|话筒|音箱|显示器)(?:的)?(?:名称|名字|id|编号|序列号|地址|标识符)|"
    r"哪(?:一)?个设备|(?:连着|连的|连接的|用的)"
    rf"(?:是)?(?:哪个|哪一?个|什么){_WIFI}|{_WIFI}的?(?:名字|名称|密码|标识|地址)")
_PRIVATE_RULES = (
    ("brightness", re.compile(rf"(?:{_BUILTIN})?(?:屏幕|内屏|显示屏){_WHEN}亮度{_WHEN}"
                              r"(?:已经?|是否|是不是|有没有)?(?:调到|达到|超过|高于|低于|不到)"
                              r"(?:一半|[一二三四五六七八九]成)(?:以上|以下)?了(?:没(?:有)?)?"),
     "我无法读取屏幕亮度，也就无法比较亮度高低。请在控制中心的显示器栏目核对。"),
    ("audio", re.compile(r"(?:是|是不是|是否)?(?:在|正在)?(?:走|用|使用|通过)的?是?"
                         rf"{_BUILTIN}(?:麦克风|话筒|扬声器|喇叭)(?:收音|录音|出声|播放)?的?"),
     "我无法核对应用实际使用的音频通道。可以查系统默认输入或输出是否内建。"),
    ("audio", re.compile(rf"(?:{_DEFAULT})?(?:{_BUILTIN})?(?:音频|声音)?(?:输入设备|输出设备|麦克风|话筒|扬声器|喇叭)"
                         r"(?:的)?(?:名称|名字|型号|序列号|id|编号|标识符)(?:是|叫)?(?:什么|啥|多少|哪个)?"),
     "我不能读取音频设备的名称或标识。可以查系统默认输入或输出是否内建。"),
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
    if not _SCOPE.fullmatch(key) or _SCHEDULE.search(key) or re.search(
            r"[0-9零一二两三四五六七八九十百][\s,。?!;]+[0-9零一二两三四五六七八九十百]", key):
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
    for allowed, after in _AFTER:
        if last := after.search(key):
            fields = allowed if fields is None else fields.intersection(allowed)
            key = _TAIL.sub("", key[:last.start()])
            break
    owner = False
    if last := _HOST_LAST.search(key):
        owner = True
        key = key[:last.start()]
    report = _REPORT.search(key)
    if report:
        key = _TAIL.sub("", key[:report.start()])
    if command := re.match(r"^(?:请你?|麻烦你?|你)?(?:帮我|给我|替我)?把", key):
        if not report and not re.search(r"(?:报|念|读|说)到(?:秒钟?|分钟?)$", key):
            return None
        key = key[command.end():]
    asked = bool(report or command)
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
        elif owner and (clock := re.match(rf"^{_CLOCK}(?=(?:你|给我|请|帮我|(?:报|读|念)(?!到)))", key)):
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


_DIGIT = r"[一二两三四五六七八九]"
_COUNT = (rf"(?:[1-9][0-9]{{0,4}}|{_DIGIT}百(?:零{_DIGIT}|{_DIGIT}十{_DIGIT}?)?|"
          rf"{_DIGIT}?十{_DIGIT}?|{_DIGIT})")
_CYCLES = re.compile(rf"(?:内置)?电池{_WHEN}(?:充放电)?循环(?:次数|计数|数)?{_WHEN}"
                     rf"(?:有没(?:有)?|是否|是不是)?(?:已(?:经)?)?(?:达到|满|到|够)了?(?P<n>{_COUNT})"
                     r"(?:次|回)(?:了)?(?:没(?:有)?)?")
_VOLUME = re.compile(rf"(?P<volume>系统盘|启动盘|硬盘|磁盘|数据盘){_WHEN}(?:总容量|容量|总空间)"
                     r"(?:是?多少|有多大)?(?:单位|按|用)(?:就)?(?:用|按|是)?(?P<unit>gib|gb)(?:算|计算|报|说)?")
_DISK_MIN = re.compile(rf"(?:(?:还剩|可用|剩余)的?)?(?P<volume>系统盘|启动盘|硬盘|磁盘|数据盘){_WHEN}"
                       rf"(?:可用|剩余|空余|还剩)?(?:的?空间)?(?:够不够|够|是否有|有没(?:有)?|有)"
                       rf"(?P<n>{_COUNT})个?(?P<unit>[mgt](?:i?b)?|兆|吉)(?:的?空间)?(?:了)?(?:没(?:有)?)?")
_HEALTH = re.compile(rf"(?:{_ASK})?(?:系统里|系统上)?(?:内置)?电池的?(?:最大容量|健康度){_WHEN}"
                     rf"(?:是|为|还剩|剩下|有)?(?:百分之几|百分之多少|多少)(?:我?问的是|我?指的是)"
                     rf"{_HOST}的?(?:电池的?)?(?:健康度|最大容量)")


def _count(value):
    """只转换已通过完整位值语法的整数。中文整百与十位明确时才允许换算。"""
    high, sep, rest = value.partition("百")
    if not sep:
        return spoken_integer(value)
    return 100 * spoken_integer(high) + (spoken_integer(rest) if rest else 0)


def _quantity(body):
    """容量、比较方向和计数阈值一起规范化，保留系统卷与数据卷、GB 与 GiB 的差别。"""
    if cycles := _CYCLES.fullmatch(body):
        return "battery_cycles", f"电池循环次数是否达到{_count(cycles['n'])}次"
    if disk := _VOLUME.fullmatch(body) or _DISK_MIN.fullmatch(body):
        volume = "系统盘" if disk["volume"] in {"系统盘", "启动盘"} else "数据盘"
        unit = disk["unit"].upper()
        if disk.re is _VOLUME:
            return "disk", volume + "总容量按" + unit
        return "disk", f"{volume}可用空间是否达到{_count(disk['n'])}{unit}"
    return None


def phrase(text):
    """产生一项固定字段和规范问法；调用方还须使用 read_fields 重新验证整句。"""
    if not isinstance(text, str) or not 4 <= len(text) <= 100 or re.search(r"[\s，,？?。！!]不[。\s？?！!]*$", text):
        return None
    # 日期选项必须紧跟启动事件，不能忽略其他“昨天”“明天”条件。
    surface = re.sub(r"((?:上次|上回|最近一次)(?:开机|重启|启动))是?在?今天还是昨天(?:还是更早)?(?=[吗呢啊呀？?。]*$)",
                     r"\1距今天数", text)
    if not (key := _clean(surface)):
        return None
    if _HEALTH.fullmatch(key):
        return "battery_health", "查一下本机电池最大容量"
    if not (parsed := _framed(key)):
        return None
    body, allowed = parsed
    from .phone_quantity import qualified
    if re.fullmatch(r"(?:系统)?(?:上次|上回|最近一次)(?:开机|重启|启动)距今天数", body) and allowed is None:
        return "boot", "查一下本机开机日期距今天数"
    if ((number := _quantity(body)) and (allowed is None or number[0] in allowed)):
        return number[0], "查一下本机" + number[1]
    if (detail := qualified(body)) and (allowed is None or detail[0] in allowed):
        return detail[0], "查一下本机" + detail[1]
    for field, clause, pattern in _RULES:
        if (allowed is None or field in allowed) and pattern.fullmatch(body):
            return field, "查一下本机" + clause
    if allowed is None or "peak" in allowed:
        if peak := _PEAK.fullmatch(body) or _PEAK_AFTER.fullmatch(body) or _PEAK_FIRST.fullmatch(body):
            if peak["resource"] == "内存":
                return "process_memory", "本机哪个进程最占内存"
            return "process_cpu", "本机哪个进程最占CPU"
    return None


def shared_phrase(text):
    """并列项只有一个共同限定词时，两项必须同属封闭的一组，禁止跨设备借用或反向推断。"""
    if not (key := _clean(text.replace("、", "和"))) or not (parsed := _framed(key)):
        return None
    body, allowed = parsed
    if match := re.fullmatch(r"(?:系统|macos|操作系统)的?(版本号?|构建号)(?:和|与|以?及)(?:系统)?"
                             r"(版本号?|构建号)(?:分别|各自)?(?:是|为)?(?:什么|多少|哪一?个)?", body):
        specs = {"版本": ("os_version", "系统版本"), "构建": ("os_build", "系统构建号")}
    elif match := re.fullmatch(rf"{_DEFAULT}(?:音频|声音)?(输入|输出)(?:和|与|以?及)(?:默认)?(?:音频|声音)?"
                               rf"(输入|输出)(?:通道|设备)?(?:是否|是不是)?都?[是为]?{_BUILTIN}(?:音频)?(?:设备)?", body):
        specs = {"输入": ("builtin_input", "默认声音输入是否内建"), "输出": ("builtin_output", "默认声音输出是否内建")}
    else:
        return None
    items = tuple(specs[item[:2]] for item in match.groups())
    if items[0] == items[1] or allowed is not None and any(field not in allowed for field, _ in items):
        return None
    return tuple(("查一下本机" + clause, (field,)) for field, clause in items)


def private_device_reply(text):
    """对明确索要非公开标识的完整问句只给固定能力说明，不读取任何设备，也不拼入原文。"""
    if (key := _clean(text)) and (parsed := _framed(key)):
        body, allowed = parsed
        for group, matcher, reply in _PRIVATE_RULES:
            if (allowed is None or group in allowed) and matcher.fullmatch(body):
                return reply
    return ""
