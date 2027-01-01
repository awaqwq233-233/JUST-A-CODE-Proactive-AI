"""口语实测请求。完整读数问句才交给本机只读接口，绝不将问法转写成应用操作。"""

import re
import unicodedata

from .phone_measures import spoken_integer as _number, spoken_reading, spoken_report
from .phone_machine import EXTRA, corrected_metric, local_source, metric
from .phone_status_phrase import phrase, private_context, private_device_reply

# 前后都可以说“帮我看看”。逐段剥离固定成分，不从句中任意抽取主题。
_COURTESY = re.compile(
    r"^(?:哎|诶|呃|嗯|那个|先|麻烦(?:你)?|劳驾|你?(?:能不能|能否|可不可以|可以|能)|请问(?:一?下)?|请你?|你给我|帮我|帮忙|给我|"
    r"我想(?:知道|问问|问一下|问|看看|看|听听|听|了解|核实一?下|确认一?下)|想知道|我问一下|问你一下|问一下|你?告诉我(?:一?下)?|跟我说说|给我说说|你?说说|"
    r"再(?=看|查|读|念|测|报|瞅|瞧|确认)|"
    r"你?(?:帮|替|给)我|你?(?:报|说|念|读|查|看|瞄|瞧|瞅|测|听|确认|核实|播报|读出)(?:一?下|一?遍|一?声|一?个|一眼|给我(?:听)?)|"
    r"瞧瞧|瞅瞅|瞄瞄|念念|读读|报报|读一读|看一看|查一查|测一测|念(?=处理器|芯片|型号|机型|cpu)|"
    r"(?:查看|检查|查询|检测(?!到)|汇报)(?:一?下)?|查查|查(?=本机|电脑|这台|系统盘)|看看|报一下|播报|显示|读出|你看看?|你查查?|你报|你(?=现在|这台|当前|帮我|在充电|还在充电|有没有在充电)|jac|贾维斯)")
_TAIL = re.compile(r"(?:吗|呢|呀|啊|吧|啦|嘛|(?<![什怎])么|呗|了|来着|谢谢|好吗|行不行|可以吗|可不可以|好不好|给我听听?|给我听一?下|给我|"
                   r"(?:帮我|给我|替我|麻烦你|能否|能不能|能)?(?:看看|查查|说说|报一下|说一下|看一下|查一下|告诉我(?:一?下)?|报给我(?:听)?))$")
_WHEN = re.compile(r"此时此刻|此刻|这会儿?|眼下|当前|现在|目前|这时候|当下|今天|今儿|刚好|已经|如今")
_OWNER = re.compile(r"这台电脑|这台机器|这个电脑|这电脑|本地电脑|这部电脑|主机|笔记本电脑|笔记本|电脑|"
                    r"这(?:台|部)(?=主机|笔记本|mac|计算机|苹果电脑|设备)|"
                    r"计算机|本机|机器|macbook(?:pro|air)?|mac(?!os)|苹果电脑|咱们|我们(?=这台|的电脑|电脑)|自己|在我|我这边|我的|我(?=这台|电脑|笔记本|mac)")
_CLOCK = re.compile(
    r"(?:是|都|到|有|差不多|已经)?(?:几点(?:钟|几分|几分几秒)?|几时(?:几分)?|什么时(?:间|候)|哪个时间|"
    r"(?:几月)?几号|几月几日|几月|(?:星期|礼拜|周)几|哪天|哪一天|哪一年|(?:几月)?几号(?:是)?(?:星期|礼拜|周)几)|"
    r"(?:系统|本地|本机)?(?:时间|日期|时钟)(?:是|为|到|显示|报的)?(?:多少|啥|什么|几点(?:钟|几分)?|几月几号|几号|哪天)|"
    r"(?:报(?:个|一下)?时(?:间)?|对时|报个时间|日期和?时间|时间和?日期|几(?:点|时)几分(?:几秒)?)|"
    r"(?:(?:日期和?时间|时间和?日期)?是?)?几月几[日号](?:星期几)?几点(?:钟|几分(?:几秒)?)?|"
    r"(?:是不是|到)(?:凌晨|早上|上午|中午|下午|傍晚|晚上)?(?:[0-9]|[01]\d|2[0-3]|[零一二两三四五六七八九十]{1,3})点(?:钟|半|整)?|"
    r"(?:系统|本地|本机)?(?:时钟|钟表)?(?:走到|报|指向)?几点(?:几分)?|(?:是)?哪年|哪年几月几[号日]")
_CLOCK_LEAD = re.compile(
    r"^(?:(?:我|我们)?(?:有点|有些|比较|挺|很|正|在)?(?:赶时间|赶车|赶路|赶飞机|赶高铁|着急|赶)|"
    r"(?:我的?|这块)?(?:手表|表|时钟|闹钟|钟表)(?:停了|不走了|没电了|坏了|不准了)|"
    r"我(?:没|没有|忘了)带(?:手机|表|手表))(?=请|报|说|告诉|帮|给|你|现在|这会儿|眼下)")
_CLOCK_TAIL = re.compile(
    r"(?:我|我们)(?:想|要|好|得|需要)(?:算算|算一?下|看看|看一?下|确认一?下)?(?:还剩多久|还有多久|还剩多少时间|"
    r"时间够不够|来不来得及|能不能赶上|是不是迟到了|有没有迟到)$")
_CLOCK_PRECISION = re.compile(r"^(?:当地|本地|(?:准确|精确|确切|具体)的?(?=时间|日期|时刻|几点)|(?:精确|具体)到(?:分钟?|秒钟?))")
_BUSY = re.compile(
    r"^(?:我(?:现在|这会儿?|正好|正在|正)?(?:手头有点忙|手上有东西|双手都?占着|腾不出手(?:来)?|没手看(?:表|时间|手机)?|"
    r"不方便看(?:手机|时间|电脑|表|屏幕)|在?开车|在?骑车|在?做饭|在?走路))(?=请|麻烦|帮|替|给|你|看|念|读|报|查|说|告诉)"
)
_POWER = re.compile(
    r"(?:电池|电量|电池电量|电池的电量|电力|电|电池的电|电池剩余电量|剩余电量|还剩的电量)"
    r"(?:的|还|大概|能|可用|是|只|又|都|还剩下|剩下|目前|剩余|剩|有|到|占|充到|已经|充|剩余的|一共){0,6}"
    r"(?:百分之几|百分之多少|百分比(?:是多少)?|多少(?:电|电量|了|百分比)?|几个百分点|(?:进去)?几成|几格|够吗|多满|满了?没(?:有)?|低不低)|"
    r"(?:还剩下|还剩|剩下|剩|还有|有|剩余)(?:电量)?(?:百分之多少|几格|几成|多少|百分之几)(?:的)?(?:电池电量|电量|电)|"
    r"(?:电池)?(?:是不是|有没有|是否|有没|还|有|是)?(?:正在|在)?充电(?:中)?|"
    r"(?:还|有没有|是不是|有没)?(?:接上|接着|插上|插着|连着)(?:电源|充电器)(?:了?没(?:有)?)?|"
    r"(?:充电器|电源)(?:还|是否|是不是|有没有)?(?:连着|插着|插上|接着|接通|接上|连上)(?:了?没(?:有)?)?")
_PROCESSOR = re.compile(
    r"(?:cpu|处理器|中央处理器)(?:的|使用|利用|占用|占了|占|消耗|负载|负荷|工作|使用了|用了|状态|情况|"
    r"资源|水平|率|大概|是|为|有|到|还|高|不高|忙|不忙|百分之|百份之|几成|几|多高|多少|多忙|如何|怎么样|怎样|咋样|了|"
    r"用到|用量|余量|什么程度|占比|还有|空闲|实际|都|用|多不多|正|正在){1,10}")
_MEMORY = re.compile(
    r"(?:物理|运行|统一|可用|剩余|空闲|剩下)?(?:内存|ram)(?:空间|的|还|一共|总共|是|有|剩|剩余|剩下|"
    r"占|占用|占了|使用|用|能用|已用|用了|可用|空闲|闲置|空余|可以用|多大|够用|多少|几个|几|个|"
    r"率|情况|大概|为|总量|大小|总容量|容量|百分之|吉|个g|gb|gib|g|怎么样|如何|怎样|咋样|了|"
    r"空着|富余|多高|占比|用到|实际|余量|用量|够不够|已|正|正在){1,10}|"
    r"(?:还|有|剩余|剩|剩下|能用|可用|空闲|空了|空着|一共|大约|用了|占了|占用|总共|了){0,5}"
    r"(?:多少|几)(?:gb|gib|个g|g|吉)?(?:的)?(?:运行|物理|统一|可用|空闲|剩余)?内存(?:可用|能用|可以用|空闲)?")
_OVERVIEW = re.compile(r"(?:机器|系统|整个系统|设备|这边)?(?:运行|工作|运转)?(?:得|的)?"
                       r"(?:总体|整体|实时)?(?:情况|状况|状态|性能|负载|负荷|资源使用情况|资源占用情况)"
                       r"(?:怎么样|如何|怎样|咋样|好不好|正常吗|还好吗|正常不正常)?")
_QUESTION = re.compile(r"几|多少|多高|多大|多忙|多不多|情况|状态|怎么样|如何|怎样|咋样|率|占用|负载|负荷|够用|够不够|忙不忙|高不高|什么程度")
_DISK_NAME = r"(?:系统盘|启动盘|数据盘|磁盘|硬盘|磁碟)"
_FREE_SPACE = r"(?:剩余|可用|空闲|空余|富余)"
_DISK = re.compile(rf"(?:{_FREE_SPACE}的?|已用)?{_DISK_NAME}(?:的|总共|一共|合计|总|存储|容量|空间|还|有|剩|下|{_FREE_SPACE}|"
                   r"能用|可以用|空着|用|已|了|占用|掉|大概|多少|多大|几|个|gb|gib|g|吉|t|tb|是|够用|够不够|够){1,12}|"
                   rf"(?:还|有|剩|下|{_FREE_SPACE}|大概){{0,4}}(?:多少|多大|几)(?:个?(?:gib|gb|g|吉))?的?"
                   rf"(?:{_FREE_SPACE}的?)?{_DISK_NAME}(?:(?:的?{_FREE_SPACE}的?)?(?:空间|容量))?"
                   rf"(?:能用|可以用|(?:还?是)?{_FREE_SPACE}的?)?")
_BOOT = re.compile(r"(?:从|自从|上次|最后一次|上回|最近一次|本次|这回|这次|距离|离|是|哪天|什么时候|几点|几时|多久|已){0,4}"
                   r"(?:开机|启动)(?:的|时间|时长|以来|之后|起|过去|经过|距离|到|现在|目前|已经|一共|总共|运行|跑|有|多长|多久|了|是|在|什么时候|哪天|几点|几时){0,8}")
_DEVICE = re.compile(r"电脑|笔记本|这台(?:设备|机器)|系统|本机|主机|mac|cpu|gpu|处理器|芯片|静音|外接屏|显示器|进程|内存|ram|电池|电量|充电器|"
                     r"电源|充电|硬盘|磁盘|系统盘|数据盘|存储空间|蓝牙|wi-?fi|无线网|网络|网速|网卡|开机|开了多久")
_ACTIVE = re.compile(r"现在|此时|此刻|目前|当前|眼下|当下|这会儿?|正在|刚才|刚刚|最近|上次|本机|机器|这台|电脑上|"
                     r"登录的?|在用|连着|接入的|连接的|正连|还剩|还空|剩余|还可用|实际用了|已经占|速率|用到百分之")
_PRIVATE = re.compile(
    r"(?:其他人|他人|别人|同事|朋友|对方|他|她)的?(?:查一?下|看一?下)?(?:这台|那台)?"
    r"(?:电脑|笔记本|苹果本|mac(?:book)?|主机|机器).{0,16}"
    r"(?:电池|电量|构建号|开机|内存|系统版本|亮度|音量|默认|无线网|wi-?fi|设备|序列号|主机名)|"
    r"(?:后台|前台|正在运行|运行中|所有|全部|每个|各个).{0,8}(?:进程|程序|应用).{0,6}"
    r"(?:列表|清单|名字|名单|名称|路径|位置|参数|命令行|有哪些|叫什么|分别是谁)|"
    r"(?:列出|显示|导出|打印|念出|读出)(?:系统|本地|电脑)?的?(?:全部|所有)?(?:后台|前台|活跃)?(?:进程|应用程序)$|"
    r"(?:前台|焦点|当前|活动|在用)(?:的)?(?:应用|程序|网页|窗口|页面|标签页|文件|项目|账号|用户|账户)|"
    r"(?:正在|现在|当前|刚|上次|最近|刚刚|之前).{0,8}(?:复制|登录|浏览过|编辑的|粘贴|剪切|访问过|打开的|下载的|连(?:接|着)?的)|"
    r"(?:运行|执行|打开|编辑|浏览|复制|访问|登录|连接|选中)(?:中|着|过)?的(?:这个|那个|测试)?"
    r"(?:应用|软件|程序|进程|窗口|网页|项目|设备|文件|资料|内容|用户|账户|网络|无线网)|"
    r"剪[切贴]板|本机|我(?:正在|刚才|的|这边|电脑|机器|这台)|这台(?:电脑|机器|设备|笔记本|mac)|电脑上(?:的|面)|"
    r"(?:电脑|机器|设备|笔记本|主机|mac)的?(?:用户|设备名|登录名|主机名|ip地址|蓝牙名)|"
    r"(?:后台|上次|刚刚|上一[个项]|之前|刚才).{0,5}(?:工作|任务|报告|文档|表格).{0,6}(?:进度|完成|取消|暂停|恢复|继续|终止)")
_LEARNING = re.compile(r"原理|工作机制|区别|定义|解释|含义|科普|保养|回收|缩写|通用标准|常见标准|协议版本|"
                       r"(?:方法|教程|指南|优缺点|有哪些品牌|怎么买|怎么选|如何选|推荐|发展史)$")
_NUM = r"(?:100|[0-9]{1,2}|一?百|[一二两三四五六七八九]?十[一二三四五六七八九]?|[零一二两三四五六七八九])"
_LIMIT = re.compile(
    r"(?P<ask>还?够不够|够没够|有没有|有没|是否|是不是|到了?没到|超没超|过没过)?"
    r"(?P<verb>充到|剩下|达到|低于|高于|不超过|超过|过(?=半)|少于|多于|至少有?|不到|够|到了?|还?有)?"
    rf"(?:百分之(?P<pct>{_NUM})|(?P<symbol>{_NUM})%|(?P<tenth>{_NUM})成(?P<extra>半)?|(?P<half>半成|一半|(?<=过)半))"
    r"(?:的?电量?)?(?P<end>了吗|了没(?:有)?|吗|没(?:有)?|呢)?[呀啊啦嘛]?$"
)

# 新增指标必须明确归属本机或是独立的读数请求。整句匹配，不接受屏幕、外设、远程主机或具名应用。
_HOST = r"(?:(?:我|咱们)的?)?(?:这台|这部|这个)?(?:本机|主机|电脑|机器|笔记本(?:电脑)?|计算机|mac(?:book(?:pro|air)?)?)"
_READOUT = re.compile(r"(?:你|请你?)?(?:只)?(?:查|看|读|报)(?:一?下|个)?(?:实际|实测|真实|具体)(?:数值|数字|读数|数据)(?:就好|就行|即可)?$")
_PROCESSOR_NAME = r"(?:cpu|芯片|处理器|中央处理器)"
_DISPLAY = r"(?:(?:外置|外接|外部|额外)(?:的)?(?:显示器|屏幕|屏)|第二块屏幕)"
_CORES = r"(?:(?:物理|逻辑)?(?:cpu|处理器)?(?:物理|逻辑)?(?:核心|核)(?:数量|数目|数)?)"
_DETAILS = {
    "os_build": re.compile(r"(?:系统|macos)(?:的)?构建号"),
    "screen_pixels": re.compile(r"内建屏当前模式像素尺寸"),
    "builtin_input": re.compile(r"默认声音输入是否内建"),
    "builtin_output": re.compile(r"默认声音输出是否内建"),
    "battery_full": re.compile(r"电池是否充满"),
    "wifi_power": re.compile(r"(?:wi-?fi|无线网(?:络)?|无线局域网)的?(?:电源)?开关的?状态"),
    "model_family": re.compile(r"通用机型名称"),
    "chip": re.compile(
        rf"(?:用的?|装的|搭载的?|配的|使用的?)?(?:是|有)?(?:什么|哪一?[个颗款种代]|啥)(?:型号的?)?{_PROCESSOR_NAME}|"
        rf"{_PROCESSOR_NAME}的?(?:具体|实际)?(?:型号|名称|型号名称)?(?:是|叫)?(?:什么|哪一?[个颗款种代]|啥)(?:型号)?|"
        rf"{_PROCESSOR_NAME}的?(?:具体|实际)?(?:型号|名称)"),
    "cpu_cores": re.compile(
        rf"(?:{_PROCESSOR_NAME}的?)?(?:总共|一共|合计|共|总)?(?:是|有|用了|配了)?(?:几|多少)个?{_CORES}(?:的)?|"
        rf"(?:用的|装的|配的|搭载的)?(?:是|有)?(?:几|多少)核的?{_PROCESSOR_NAME}|"
        rf"{_PROCESSOR_NAME}的?{_CORES}(?:一共|总共)?(?:是|有|为)?(?:多少|几)个?(?:核心|核)?|"
        rf"{_PROCESSOR_NAME}的?(?:物理|逻辑)?(?:核心|核)(?:数量|数目|数)"),
    "muted": re.compile(
        r"(?:默认|当前)?(?:系统|输出|扬声器|声音|音量|音频|电脑声音)?(?:的)?(?:现在|当前|目前)?"
        r"(?:是不是|有没有|有没|是否|还|是)?(?:已|在|已经|处于|开启了|开着|被|设置了)?"
        r"静音(?:了?没(?:有)?|状态|模式|开着|开没开|开启了?没(?:有)?|开着没(?:有)?)?"),
    "external_display": re.compile(
        rf"(?:现在|当前|目前)?(?:有没有|有没|是不是|是否|有|还|总共|一共)?(?:正?在|已|已经)?"
        rf"(?:连接|连|接入|接上|接|插)(?:着|了|上)?(?:几|多少)?(?:个|块|台)?(?:{_DISPLAY}|显示器|外屏)|"
        rf"(?:有|一共有|总共有|有没有|还连着)(?:几|多少)?(?:个|块|台)?{_DISPLAY}|"
        rf"{_DISPLAY}(?:有没有|是不是|现在|是否)?(?:连上|连接|接着|接入|连着|接上)(?:了?没(?:有)?)?"),
    "battery_health": re.compile(
        r"(?:内置)?电池(?:的)?(?:现在|目前|当前)?(?:健康(?:度|状态|状况|情况)?|最大容量(?:百分比)?)"
        r"(?:现在|目前|当前)?(?:是|为|有|还有|还剩|大概|剩下)?(?:多少|百分之几|百分之多少|几成|什么|好吗|怎么样|如何|怎样|正常|好不好)?"),
    "process_count": re.compile(
        r"(?:系统|电脑)?(?:里|中|上)?(?:后台|前后台)?(?:一共|总共|合计|共|目前|现在)?(?:有|运行|跑|开)(?:着|了|在)?"
        r"(?:几|多少)(?:个|条)?(?:后台|系统)?进程(?:在(?:跑|运行)|运行中)?|"
        r"(?:后台|系统)?(?:(?:正在)?运行的|运行中)?进程的?(?:数|总数|数量|数目)?(?:一共|总共)?(?:是|有|为)?(?:多少|几)个?|"
        r"(?:后台|系统)?(?:正在运行的|运行中)?进程的?(?:数|总数|数量|数目)"),
    "os_version": re.compile(
        r"(?:(?:装|安装|运行|用)的?(?:是|着)?|是)?(?:哪个|什么|啥|哪一?个)?版本的?(?:操作系统|系统|macos)|"
        r"(?:(?:装|安装|运行|用)的)?(?:操作系统|系统|macos)(?:的)?(?:版本号?)(?:是|为)?(?:多少|几|什么|哪个|啥|几号|哪一?个)?|"
        r"(?:(?:装|安装|运行|用)的?是)?(?:什么|哪个|哪一?个)(?:版本的?)?(?:操作系统|系统|macos)|"
        r"(?:操作系统|系统|macos)(?:现在|目前|当前)?(?:用的|装的|安装的|运行的)?是?(?:哪个|什么|啥|几)版本"),
    "battery_cycles": re.compile(
        r"电池循环次数是否达到[1-9][0-9]{0,4}次|"
        r"电池(?:的|已经)?(?:充放电|充电)?循环(?:的)?(?:次数|计数|数)(?:是|有|到)?(?:多少|几次|多少次)?|"
        r"电池(?:已(?:经)?)?(?:充放电|充电)?循环(?:充电)?了?(?:多少|几)(?:次|回)"),
    "swap": re.compile(
        r"(?:交换(?:内存|空间|分区|区)|swap(?:空间|内存)?)的?(?:当前|目前|现在)?"
        r"(?:(?:有没?有|是否|是不是|有|已经|开始)?(?:在|开始)?用(?:上|到|了|着)?了?[吗没]?)?"
        r"(?:(?:大概|大约|目前|现在|实际)?(?:占用|使用|用|占|用了|使用了|占了|用掉|已用|使用量|用量|占用量|占用了|还剩|还有)?"
        r"(?:是|有)?(?:多少(?:个?g(?:ib|b)?)?|几[个]?g|多大|情况))?|"
        r"(?:用|占)了多少(?:个?g)?(?:交换(?:内存|空间|区)|swap)|"
        r"(?:交换(?:内存|空间|区)|swap)(?:占用量|使用量|用量)|(?:有没有在?|有在|是否在)用(?:swap|交换(?:内存|空间|区))"),
    "low_power": re.compile(
        r"(?:(?:现在|目前)?(?:开没开|(?:有没有|是否|是不是)(?:开|开启了?|启用了?)|开着|开了|在用|开启了|启用了|处于|是|是不是))"
        r"(?:低电量|低功耗|省电)模式|(?:低电量|低功耗|省电)模式(?:现在|当前|目前)?(?:是|有没有|是否|是不是)?"
        r"(?:开没开|开着|开的|关着|关了|开启|打开|启用|开了|开|在用|启用了?|生效|状态)(?:了?没(?:有)?)?"),
    "thermal": re.compile(
        r"(?:系统|设备|cpu|处理器)?的?(?:热状态|温控状态|散热状态)(?:现在|当前)?(?:如何|怎么样|正常不正常|正常|是什么|怎样)?|"
        r"(?:有没有|是否有|是不是|有没|有|是不是有|出现了?)?(?:因|因为)?(?:过热|高温|温控|发热)(?:而|导致)?(?:降频|限频|性能限制)?"
        r"(?:的)?(?:提示|警告|告警|迹象|警报)?"),
    "pressure": re.compile(
        r"(?:系统)?内存压力(?:的)?(?:现在|当前|目前)?(?:是|有|在|显示)?"
        r"(?:什么颜色|啥颜色|哪种颜色|绿色|黄色|红色|什么级别|哪个等级|正常|大不大|大|多大|高不高|高|如何|怎样|怎么样|情况|状态)?"),
    "process_memory": re.compile(
        rf"(?:现在|当前)?(?:哪个|哪一个|哪款|什么)(?:进程|应用(?:程序)?|程序|软件)(?:的|在{_HOST}上?)?"
        r"(?:(?:内存(?:占用|占|用|消耗|使用|占用量|使用量)|(?:占用|占|用|消耗|使用)的?内存)(?:得|的|了)?(?:最多|最大|最高)|"
        r"最(?:占用|占|消耗|吃|耗)内存)|"
        r"(?:(?:占用|使用|用)内存|内存(?:占用|使用量|占用量))(?:最[多高大])的?(?:进程|程序|应用)(?:是)?(?:哪一?个|谁)"),
}
DEVICE_FIELDS = frozenset(_DETAILS) | frozenset(EXTRA) | {"process_cpu"}
PROCESS_FIELDS = frozenset({"process_cpu", "process_memory"})
SCALAR_FIELDS = frozenset({"os_build", "screen_pixels", "builtin_input", "builtin_output", "battery_full"})
_HOST_ONLY = frozenset({"chip", "cpu_cores", "muted", "external_display", "battery_health", "process_count",
                        "wifi_power", "model_family"}) | SCALAR_FIELDS | frozenset(EXTRA)
_BATTERY_SOURCE = r"(?:正在|在)?(?:使用|用|靠)?电池(?:供电)?"
_EXTERNAL_SOURCE = r"(?:在|靠|用)?(?:接着|接了|接的?|接上了?|插着|连着)?(?:外接)?(?:充电器|电源)(?:供电)?"
_POWER_CHOICE = re.compile(
    rf"(?:是|靠|由|用的?是)?(?:{_BATTERY_SOURCE}还是{_EXTERNAL_SOURCE}|{_EXTERNAL_SOURCE}还是{_BATTERY_SOURCE})")
_LOCAL_INFO = re.compile(
    rf"^(?:你|请你?|先|直接|只|仅|就){{0,3}}(?:从|在|读取|读一?下|读|查看|查一?下|看一?下)"
    rf"{_HOST}的?(?P<source>系统信息|硬件信息|系统状态|状态|电池信息)(?:里面?|中)?"
    r"(?:再|然后)?(?:你|请)?(?:查一?下|看看|看一?下|确认一?下|告诉我)?(?P<question>.+)$")
_REJECT_OTHER = re.compile(
    r"^(?:我|请你?|先){0,2}(?:不用|不需要|不必|别|不要|没让你|没有让你|不是要你?|不是让你|不是(?=查|看))"
    r"(?:关(?:闭)?(?:程序|应用)|重启(?:电脑|系统)?|调(?:整)?音量|开(?:启)?相机|"
    r"拍(?:摄)?(?:电脑屏幕|屏幕|机身上?的?字|照片)|看(?:电脑屏幕|屏幕|任务管理器的照片|活动监视器的截图)|"
    r"(?:把)?(?:电脑)?(?:屏幕)?截图(?:给我)?|购买建议|(?:上网|联网)(?:(?:查|搜)(?:参数|资料|规格))?|"
    r"(?:查|看)(?:(?:外面|外边|室外|当地)的?)?(?:气温|温度|天气))(?:了|啊|呀)?")
_REJECT_AFTER = re.compile(r"(?:不用|别|不需要|不要)(?:打开|开|启用)?(?:相机|摄像头|拍照|拍屏幕|上网|联网)(?:了|啊|呀)?$")
_READ_INSTEAD = re.compile(
    r"^(?:我只?(?:想知道|问的是|要问的是)|(?:直接|单纯|先|就|只|仅|请)(?:告诉我|说|报|念|读取|读|查一?下|看看)|"
    r"你?从|看看|看一?下|读一?下|查一?下)")
_SIZE = rf"(?:[1-9][0-9]{{0,4}}|{_NUM})(?:个)?(?:[mgt](?:i?b)?|吉|兆)"
_CAPACITY = re.compile(
    rf"(?:{_HOST}的?)?(?:{_DISK_NAME}|存储空间|储存空间)(?:的)?(?:空位|空间|可用空间|剩余空间)?"
    r"(?:现在|目前)?(?:还)?(?:有|能|可以|足?够|够不够|剩至少|剩下至少)?")
_FIT_FIRST = re.compile(
    rf"(?:我(?:们)?要|我?(?:准备|打算|计划|想)要?)(?:导出|存下?|保存|下载|放|拷贝|复制)(?:一个|个|一份)?"
    rf"(?P<size>{_SIZE})的?(?:文件|视频|照片|数据|压缩包)(?P<volume>.+?)(?:还)?(?:够吗|够用吗|够不够(?:用)?|能放下吗|放得下吗)")
_FIT_LAST = re.compile(
    rf"(?P<volume>.+?)(?:放得下|容得下|放下?|存得下|存下?|装下|装得下|剩|有|够)(?:一个|个|一份)?"
    rf"(?P<size>{_SIZE})(?:的?(?:文件|视频|照片|数据|压缩包))?(?P<ask>吗|么|没|没有)?")


def disk_requirement(text):
    """只计算明确问本机能否容纳的整数文件大小。单字母沿用 GiB 口径，GB 等十进制单位另算。"""
    if not isinstance(text, str) or len(text) > 108 or re.search(r"\d\s*[,，.。]\s*\d", text):
        return None
    key = re.sub(r"[\s，,。！？!?；;]", "", unicodedata.normalize("NFKC", text)).lower()
    if not 5 <= len(key) <= 72 or not re.search(r"[mgt兆吉]", key):
        return None
    key = re.sub(r"^(?:请问|麻烦你?|帮我|给我|查一?下|查查|看一?下|看看){0,4}", "", key)
    if not (match := _FIT_FIRST.fullmatch(key) or _FIT_LAST.fullmatch(key)):
        return None
    volume = match["volume"]
    if match.re is _FIT_LAST and not (match["ask"] or "够不够" in volume):
        return None
    if not _CAPACITY.fullmatch(volume) or not re.search(rf"{_HOST}|{_DISK_NAME}", volume):
        return None
    size = re.fullmatch(r"(.+?)个?([mgt](?:i?b)?|兆|吉)", match["size"])
    return disk_amount(_number(size[1]), size[2])


def disk_amount(amount, unit):
    """装下文件和比较剩余容量共用字节换算。必须来自已校验的整数和明确单位。"""
    if type(amount) is not int or not 1 <= amount <= 99999 or not re.fullmatch(r"[mgt](?:i?b)?|兆|吉", unit):
        return None
    unit = {"兆": "m", "吉": "g"}.get(unit, unit)
    base = 1000 if unit in {"mb", "gb", "tb"} else 1024
    return amount * base ** {"m": 2, "g": 3, "t": 4}[unit[0]], f"{amount}{unit.upper()}"


def disk_rate(text):
    """判定要求的是可用比例还是已用比例，两者都用实际卷读数，不用一方反推另一方。"""
    if not re.search(r"百分之|几成|使用率|占用率|百分比|占比|比例|过半|\d+%", text):
        return ""
    return "free" if re.search(r"剩余|还剩|空闲|可用|余下", text) else "used"


def corrected_read_fields(text):
    """仅允许明确否定另一动作后改问本机的一项完整只读指标。不能删去用户对读数本身的否定。"""
    if not isinstance(text, str) or not 5 <= len(text) <= 108 or not re.search(r"没|不|别|刚|之前|先前", text):
        return ()
    key = re.sub(r"[\s，,。！？!?；;]", "", unicodedata.normalize("NFKC", text)).lower()
    if corrected := corrected_metric(key, _HOST, _one):
        return corrected
    if first := _REJECT_OTHER.match(key):
        question = key[first.end():]
        lead = _READ_INSTEAD.match(question)
        if not lead:
            return ()
        if not _LOCAL_INFO.fullmatch(question):
            question = "查一下" + question[lead.end():]
    elif tail := _REJECT_AFTER.search(key):
        question = key[:tail.start()]
    else:
        return ()
    if not re.search(_HOST, question) or re.search(
            r"屏幕|画面|镜头|相机|天气|气温|拍照|文件|软件里|说的|别|不想|不查|不要|取消|算了", question):
        return ()
    fields = _one(question)
    return fields if fields and fields != ("all",) else ()


def _detail(key, text, owner, asked, present):
    """完整主语、标明读数的问句或明确查阅动词缺一不可。形如“开启省电模式”不算读取。"""
    machine = owner and re.search(_HOST, key)
    if machine:
        text = re.sub(r"^(?:上(?!次|回|一次)面?|里面?)的?", "", text)
    text = re.sub(r"(?<=电池)(?:现在|目前|当前)", "", text)
    if _POWER_CHOICE.fullmatch(text) and (machine or asked):
        return ("battery",)
    if measured := metric(key, text, bool(machine), asked, present):
        return measured
    question = re.search(r"哪一?[个颗款代种]|谁|什么|啥|多少|几|多大|没有|有没有|是否|是不是|开没开|如何|怎么样|"
                         r"怎[样么]|不[高大好]|[吗没呢么][啊呀]?$", key)
    if not (asked or question):
        return ()
    for field, pattern in _DETAILS.items():
        if not pattern.fullmatch(text):
            continue
        if field in _HOST_ONLY and not machine:
            return ()
        if field in {"muted", "external_display"} and not (question or text.endswith("静音状态")):
            return ()
        if field == "muted" and re.match(r"^(?:请你?|帮我|替我|给我|你能不能|能不能)?(?:把|让|给|设置|打开|启动|开启|关闭|切换)", text):
            return ()
        if field == "low_power" and not re.search(
                r"开没开|是否|是不是|有没有|没[有呢]?|开着|关着|在用|开了|是开|启用了|开启了|处于|生效|模式(?:开|关)了?吗|模式状态", key):
            return ()
        if field == "thermal" and not (machine or re.search(r"系统|设备|cpu|处理器|主机", key)):
            return ()
        return (field,)
    return ()


def percentage_limit(text):
    """只在一句完整比较题的末尾分离阈值。单独说‘只剩三成’或提及计划时不能触发测量。"""
    key = re.sub(r"[\s，,。？！!?、；;]", "", unicodedata.normalize("NFKC", text)).lower()
    match = _LIMIT.search(key)
    if not match or not (match["ask"] or match["verb"] and match["end"]):
        return key, None
    if match["tenth"]:
        value = _number(match["tenth"]) * 10 + (5 if match["extra"] else 0)
    elif match["half"]:
        value = 5 if match["half"] == "半成" else 50
    else:
        value = _number(match["pct"] or match["symbol"])
    if value > 100:
        return key, None
    return key[:match.start()].removesuffix("了"), value


def _strip(key):
    """提取口语中的请求、时间和设备范围，返回剩余的连续词串以及明确的主机标记。"""
    owner = requested = present = False
    for _ in range(12):
        if match := _COURTESY.match(key):
            requested = True
        elif match := _WHEN.match(key):
            present = True
        elif match := _OWNER.match(key):
            owner = True
        else:
            break
        key = key[match.end():].removeprefix("的")
    for _ in range(4):
        if not (tail := _TAIL.search(key)):
            break
        if not tail.start():
            break
        key = key[:tail.start()]
    return key, owner, requested, present


def _one(key):
    """不允许网络或模型选择设备。显式本机状态与当前时间均可直接读取。"""
    if not 2 <= len(key) <= 72:
        return ()
    if re.fullmatch(r"查一下本机(?:系统|数据)盘总容量按(?:gb|gib)", key):
        return ("disk",)
    key = local_source(_BUSY.sub("", key).replace("运存", "内存"))
    key = re.sub(r"^我(?=系统盘|启动盘|硬盘|磁盘)", "我的", key)
    key = re.sub(r"^(?:你能|能否|请你?|帮我)?从(" + _HOST + r")读出来?", r"读一下\1", key)
    key = re.sub(r"(?:帮我|给我|请你)?(?:念|说|读|报)(?:一?下|出来)(?:给我)?$", "告诉我", key)
    key = re.sub(r"(?:给我?|说)(?:个|一个)(?:准数|准确数字|准确数值)$", "", key)
    key = re.sub(r"(?:看|查)(?:本机|本机的|电脑的)(?:系统|硬件)?信息$", "", key)
    if info := _LOCAL_INFO.fullmatch(key):
        # 只展开完整的“从本机系统信息查…”语法，不能把任意带“系统”后缀的叙述变成请求。
        query = info["question"]
        if info["source"] == "电池信息":
            query = "电池" + query.removeprefix("电池")
        if _LOCAL_INFO.fullmatch(query):
            return ()
        key = "查一下本机" + query
    if disk_requirement(key):
        return ("disk",)
    if re.search(r"(?:(?:念|读|播报|报|说)(?:给我|出来)|告诉我(?:一?下)?)$", key):
        key = re.sub(r"^((?:请你?|麻烦你?|帮我|给我|替我|现在){0,4})把", r"\1", key)
    key = re.sub(r"(?<=电池)容量(?=(?:现在|当前|还剩|是){0,2}百分之)", "", key)
    if (part := percentage_limit(key))[1] is not None:
        base = re.sub(r"(?<=多少电)电量$", "", part[0])
        if not base or percentage_limit(base)[1] is not None:
            return ()
        text, owner, _, _ = _strip(base)
        if owner and (text == "电" or not text and "电" in key[len(base):]):
            return ("battery",)
        field = _one("查一下" + base)
        if field == ("memory",) and re.search("占用|使用率|占比", base) and not re.search("剩|可用|空闲", base):
            return field
        if field == ("disk",) and disk_rate(base):
            return field
        return field if field in {("battery",), ("cpu",)} else ()
    clock = _CLOCK_TAIL.sub("", _CLOCK_LEAD.sub("", key))
    text, owner, asked, present = _strip(clock)
    if owner:
        # “这台电脑有些卡，处理器……”只读取用户明确点名的指标。
        text = re.sub(r"^(?:很|太|有点|有些|特别)?(?:卡顿?|慢)(?:得厉害|了)?(?=cpu|处理器|内存)", "", text)
    if owner and re.match(r"^(?:(?:屏幕|菜单栏|状态栏)(?:上|的)?)?右上角的?(?:时间|当前时间|时钟|几点)", text):
        text = re.sub(r"^(?:(?:屏幕|菜单栏|状态栏)(?:上|的)?)?右上角的?", "", text)
        clock = text
    text = re.sub(r"了?(?:精确|具体|准确)到(?:分钟?|秒钟?)$", "", text)
    text = text.removeprefix("到底")
    if precision := _CLOCK_PRECISION.match(text):
        clock = text = text[precision.end():]
    if clock != key:
        # 引导语只用于报时，不能据此读取其它数据，更不会去看桌面的角落。
        text, _, more, now = _strip(text)
        asked, present = asked or more, present or now
        if not (_CLOCK.fullmatch(text) or (asked or present) and text in {"时", "时间", "日期", "钟点", "时刻"}):
            return ()
    text = text.removeprefix("具体").replace("大约", "大概")
    text = _READOUT.sub("", text)
    if owner and re.search(_HOST, key):
        text = re.sub(r"^(?:里面?|上面?)的?(?=有多少|还剩多少|多少|几[个]?g)", "", text)
    if more := _detail(key, text, owner, asked, present):
        return more
    if owner and asked and re.search(_HOST, key) and text == "内置硬盘总容量":
        return ("disk",)
    if re.fullmatch(rf"(?:自从|从|自)?(?:这回|本次|此次|这次|上次|上回)?(?:开机|启动)(?:到现在|至今|以来)"
                    rf"(?:{_HOST})?(?:已经|一共|共|一直)?(?:开|跑|运行|工作)(?:了|有)?(?:多久|多长时间)", text):
        return ("boot",)
    text = re.sub(r"(时钟|日期|时间)(?:现在|目前|此刻|当前)", r"\1", text)
    text = re.sub(r"(时间|日期)和(?:今天|现在|当前)的?(?=日期|时间)", r"\1和", text)
    if (asked or present) and text in {"时", "时间", "日期", "星期", "星期几", "当前时刻", "时刻", "钟点"}:
        return ("time",)
    if asked or owner:
        if re.fullmatch(r"(?:cpu|处理器|中央处理器)(?:的)?(?:情况|状态)?", text):
            return ("cpu",)
        if re.fullmatch(r"(?:物理|运行|统一|可用|剩余|空闲)?(?:内存|ram)(?:的)?(?:情况|状态)?", text):
            return ("memory",)
    if (asked or owner) and text in {"电池", "电量", "电池电量", "剩余电量"}:
        return ("battery",)
    if (owner or asked or present) and re.fullmatch(
            r"(?:运行|可用|剩余)?(?:内存|ram)(?:的)?(?:还?够|够不够|还?够用|使用量|占用量|已用量)", text):
        return ("memory",)
    if re.fullmatch(r"(?:电池|电量|电池电量)(?:的)?(?:充电)?(?:情况|状态|百分比)(?:现在)?(?:怎么样|如何|怎样|咋样|多少|是多少)?", text):
        return ("battery",)
    if text in {"报时", "报个时", "报一下时间"} or (
            _CLOCK.fullmatch(text) and (present or owner or asked or re.search(r"几点|几时|几月几|报(?:个|一下)?时", text))):
        return ("time",)
    # 只忽略和状态名直接相邻的时间副词，“明天”“上周”以及非本机的主语一律留在原句中。
    text = re.sub(r"(内存|ram|电量|电池|cpu|处理器|本机|系统|硬盘|磁盘|系统盘|启动盘|数据盘|使用率|利用率|占用率|负载)"
                  r"(?:现在|目前|此刻|眼下|当前|这会儿?|刚刚)", r"\1", text)
    text = text.replace("用掉", "用了").replace("占掉", "占了")
    if re.fullmatch(r"(?:cpu|处理器|中央处理器)(?:有多忙|忙不忙|负载高不高|现在忙吗)(?:请|帮我|给我)?"
                    r"(?:报|说|查|看)(?:一?个|一?下|出)?(?:具体|当前|实际)?(?:占用|使用|利用)率", text):
        return ("cpu",)
    if (owner or re.search("电池|电量", text) and (asked or present)) and re.fullmatch(
            r"(?:电池|电量|电池电量|(?:还剩|还有|剩下)多少电量?)?(?:还|大概|预计)?(?:能|可以|需要|要)?(?:再)?(?:用|撑|坚持|续航|充电?)?"
            r"(?:多久|多长时间|几个?小时|多少(?:个?小时|分钟))(?:能|才能|可以)?(?:充满)?", text) and re.search(r"充|能用|可以用|撑|坚持|续航", text):
        return ("battery",)
    if (owner and re.search(r"电脑|笔记本|主机|计算机|本机|mac", key)
            and (asked or re.search(r"为什么|怎么|为啥|是不是|会不会|是否|原因|[吗呢么]$", key))):
        if re.fullmatch(r"(?:系统|运行|今天|最近|这会儿?|现在|怎么|为什么|为啥|是不是|会不会|有点儿?|这么|那么|"
                        r"变得|变|突然|感觉|总是|一直|特别|很|太){0,6}(?:卡顿?|慢|卡住了)(?:是怎么回事|是什么原因)?", text):
            return ("all",)
        if re.fullmatch(r"(?:是不是|是否)?(?:物理|运行|统一)?内存(?:是不是|是否|快)?(?:不够用?|不足|吃紧|满)", text):
            return ("memory",)
    if (owner and re.search(r"电脑|笔记本|主机|计算机|本机|mac", key)
            and re.fullmatch(r"(?:还|已经)?(?:正在|在)充电?(?:中)?(?:了?没(?:有)?)?", text)
            and (asked or re.search("吗|么|呢|没", key))):
        return ("battery",)
    if (owner and re.search(r"电脑|笔记本|主机|计算机|本机|mac", key)
            and re.fullmatch(r"(?:是|在|是由|由)?(?:靠|用)?(?:什么|哪[个种])供电|供电来源(?:是什么)?", text)):
        return ("battery",)
    if _POWER.fullmatch(text) and (asked or owner or present or re.search(r"多少|几点|几|没|是否|是不是|充到|低不低|电源|充电器", text)):
        return ("battery",)
    if _MEMORY.fullmatch(text) and (_QUESTION.search(text) or asked or owner):
        return ("memory",)
    if _PROCESSOR.fullmatch(text) and (_QUESTION.search(text) or asked):
        return ("cpu",)
    if owner and re.fullmatch(r"(?:有|还|正)?(?:多忙|忙不忙|忙到什么程度|是不是很忙)", text):
        return ("cpu",)
    if (owner and re.search(r"本机|电脑|主机|笔记本|mac|计算机", key)
            and "内存" not in text and "空间" in text):
        # “电脑上还有多少空间”可以省略“磁盘”，画面、参数表、云盘等限定仍要保留并参与整句校验。
        text = re.sub(r"^(?:上面?|里面?)", "", text).replace("储存空间", "存储空间")
        if not re.search(_DISK_NAME, text):
            text = "磁盘" + text
    if re.fullmatch(rf"{_DISK_NAME}(?:的)?(?:存储空间|空间|容量)?(?:现在|目前|已(?:经)?)?"
                    r"(?:使用|用了|占用|占了|剩余|还剩|空闲|可用|占)?(?:率|比例|百分比|占比|几成|了几成|百分之多少)"
                    r"(?:是|有|占)?(?:多少|几成|百分之多少)?", text) and (owner or asked or _QUESTION.search(text)):
        return ("disk",)
    if _DISK.fullmatch(text) and (_QUESTION.search(text) or asked or owner):
        return ("disk",)
    if _BOOT.fullmatch(text) and re.search(r"开机|上次启动|最近一次启动", text) and re.search(r"时间|时长|多久|几|哪|多长|什么时候", text):
        return ("boot",)
    if owner and re.fullmatch(r"(?:已经)?(?:开起来|开着|开|运行|启动)(?:已经|有|了)?(?:多久|多长时间)", text):
        return ("boot",)
    if _OVERVIEW.fullmatch(text) and (owner or re.match("系统|整个系统", text) and (asked or present)):
        return ("all",)
    return ()


_JOIN = re.compile(
    r"(?:[，,、。?!？！；;]+(?:然后|还要|再|顺便)?(?:也)?|以及|和|与|顺便(?:再)?|再(?:查|看)(?:一下|看)?|"
    r"还有(?=(?:cpu|处理器|(?:物理|可用|剩余|空闲|运行)?内存|电池|电量|磁盘|硬盘|数据盘|时间|日期|开机)))"
)


def reading_clauses(key):
    """逐项解析完整的并列读数。保留每个字段对应的子句，隔离占用、空闲、时间和比较条件。"""
    if not 3 <= len(key) <= 84:
        return {}
    key = re.sub(r"\s+", "", unicodedata.normalize("NFKC", key)).lower().strip("，,、。?!？！；;")
    body, owner, asked, present = _strip(key)
    if not (owner or asked or present or _QUESTION.search(body)):
        return {}
    chunks = _JOIN.split(key)
    if not 2 <= len(chunks) <= 3 or not all(chunks):
        return {}
    fields = {}
    for chunk in chunks:
        direct = _one(chunk)
        field = direct or _one("查一下" + chunk)
        if not field and fields and re.search(_HOST, chunks[0]):
            # 仅在首项已是明确的本机读数后省略同一个主语，不为后续命令或其他设备补本机。
            prefix = "电池" if "battery" in fields and chunk.startswith(("健康", "最大容量")) else ""
            bound = _one("查一下本机" + prefix + chunk)
            if bound and bound[0] in _HOST_ONLY:
                field = bound
                if field[0] in SCALAR_FIELDS:
                    chunk = "查一下本机" + prefix + chunk
        if not field or field[0] == "all" or field[0] in PROCESS_FIELDS:
            return {}
        name = field[0]
        if name in fields:
            # 两次问同一个读数只采一次。两种不同口径不能静默丢弃其中之一。
            if re.search(r"占用|已用|空闲|剩余|可用|还剩|成|%", fields[name] + chunk):
                return {}
            fields[name] += chunk
        else:
            fields[name] = chunk
    if len(fields) > 2 and SCALAR_FIELDS.intersection(fields):
        return {}
    return fields


def read_fields(key):
    """联合问句的每一段必须都是完整状态请求，防止把带有第二个操作的整句授权为简单读取。"""
    if not isinstance(key, str) or not 2 <= len(key) <= 108 or re.search(r"\d\s+\d", key):
        return ()
    key = re.sub(r"\s+", "", unicodedata.normalize("NFKC", key)).lower().strip("，,。？！!?；;")
    if spoken := spoken_reading(key):
        return spoken.fields
    if re.search(r"\d[,.，]\d", key):
        return ()
    if re.search(r"[，,。？！!?；;]", key):
        if parts := reading_clauses(key):
            return tuple(parts)
        key = re.sub(r"[，,。？！!?；;]", "", key)
    if single := _one(key):
        return single
    if not 3 <= len(key) <= 72:
        return ()
    # 相同读数有时先问一遍、再点名一次。两段单独核验，不从混合命令中截出一个可执行片段。
    for match in re.finditer(r"(?:帮我|替我|给我|麻烦你?)?(?:看一?下|看看|查一?下|查查|告诉我)|现在(?=还?剩)", key):
        if not match.start():
            continue
        field = _one(key[match.start():])
        if not field:
            continue
        first = key[:match.start()]
        if _one(first) == field:
            return field
        if field == ("battery",) and re.fullmatch(
                r"(?:这台|我的)?(?:电脑|本机|笔记本|mac|电池)(?:还)?能(?:再)?(?:用|撑|坚持|续航)(?:一会儿?|多久|多长时间)(?:吗|呢)?",
                first):
            return field
    if re.fullmatch(r"(?:为什么|怎么|为啥)(?:我|我的|我这台|这台)?(?:电脑|笔记本|本机|mac|macbook)"
                    r"(?:现在|突然|变得|变|这么|那么|很|特别|感觉|用起来|有点){0,4}(?:卡顿?|慢)(?:了)?[啊呢]?", key):
        return ("all",)
    return tuple(reading_clauses(key))


def _mixed_measurement(query):
    """整句包含额外的天气或检索任务时，仍逐段挡住真实读数。这里不能据此单独签发任何动作。"""
    if not re.search(r"天气|气温|降水|下雨|下雪|带伞|预报|上网|联网|网页|官网|在线|互联网|搜索|搜一?下|搜搜", query):
        return False
    clauses = re.split(r"[,，、。?!？！；;]+|以及|和|与|然后|并且|顺便|再(?=帮|给|替|上网|查|搜|看|报)", query)
    if len(clauses) == 1:
        return False
    for clause in clauses:
        part = re.sub(r"^(?:请你?|麻烦你?|帮我|替我|给我|上网|联网|网上|网页|搜索|搜一?下|搜搜){0,6}", "", clause)
        if _one(part) or (_DEVICE.search(part) and _ACTIVE.search(part) and _one("查一下" + part)):
            return True
    return False


_LIVE_REMAINDER = re.compile(
    r"(?:盘|存储|内存卡|sd卡|硬碟)(?:里|上|的|目前|现在){0,3}(?:还剩下?|剩余|还有)多少(?:可用|空闲)?(?:空间|容量|[tg]b?)|"
    r"(?:手柄|耳机|手表|键盘|鼠标|手机|平板|掌机|电池|相机|音箱|电脑|笔记本|机器|充电宝|这台设备)"
    r"[一-鿿]{0,6}(?:还剩下?|剩余)多少(?:电量?|容量|空间|格|[tg]b?)?"
    r"[了嘛吗啊呀呢]?$")


def device_context(query):
    """对原请求及每次拟发出的查询分别判定本机指代。未支持的现场读数不能变成网上搜索词。"""
    if not isinstance(query, str):
        return False
    compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", query)).casefold()
    key = re.sub(r"[，,。？！!?、：:]+", "", compact.replace("、", "和"))
    from .phone_current_reading import current_reading
    # 问实际余量时，即使设备名或“电量”中间有转写错字，也不能把未识别的现场读数送去公网。
    if (_LIVE_REMAINDER.search(key) or _PRIVATE.search(key) or private_context(key)
            or spoken_report(query) or phrase(query) or current_reading(query)
            or private_device_reply(query)):
        return True
    # 局部改写不能给本机测量附加公网权限。保留城市时差与通用知识检索。
    if _LEARNING.search(key):
        return False
    if re.search(_HOST, key) and re.search(r"(?:wi-?fi|无线网(?:络)?|无线局域网|蓝牙)(?:电源)?开关|电池循环次数", key):
        return True
    bare = re.sub(r"^(?:请你?|帮我|给我|请问|麻烦你?|你能不能|能不能|上网|联网|网上|网页|搜索|搜一下|搜搜|查询|查一下|查下|查查|找一下){0,7}", "", key)
    # 公开搜索会抽掉“查一下”。对拟发关键词复原同一动词，防止本来只查本机的字段列表绕开校验。
    if (read_fields(bare) or read_fields(key) or reading_clauses(query) or _mixed_measurement(compact)
            or _DEVICE.search(bare) and read_fields("查一下" + bare)):
        return True
    if _DEVICE.search(key) and _ACTIVE.search(key) and re.search(
            r"几|多少|多久|多忙|什么|哪些|哪天|谁|多高|多大|多快|到哪|接入|正连|还在|"
            r"循环次数|充满|构建号|内屏|默认输入|默认输出|"
            r"着|占用|占比|状态|可用|负载|剩余|空闲|用了|用掉|百分之|还剩|是否|吗|是不是|怎么样|如何|名称|设备名", key):
        return True
    return bool(re.search(r"(?:处理器|内存|cpu|gpu|磁盘|硬盘|电池|电量|系统盘)(?:的)?(?:温度|用量|余量|使用率|"
                          r"占用|空闲|剩余|可用|充电情况|满了没)|(?:充电器|电源)(?:还)?(?:连|插|接)|"
                          r"(?:蓝牙|无线网|wi-?fi|网络)(?:正|还|在)?(?:连|接着|名称|设备名)|"
                          r"上次开机|电脑开了多久|系统运行了多久", key))
