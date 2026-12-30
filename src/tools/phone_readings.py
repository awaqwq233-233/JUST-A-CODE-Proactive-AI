"""口语实测请求。完整读数问句才交给本机只读接口，绝不将问法转写成应用操作。"""

import re
import unicodedata

# 前后都可以说“帮我看看”。逐段剥离固定成分，不从句中任意抽取主题。
_COURTESY = re.compile(
    r"^(?:哎|诶|呃|嗯|那个|先|麻烦(?:你)?|劳驾|你?(?:能不能|能否|可不可以|可以|能)|请问(?:一?下)?|请你?|你给我|帮我|帮忙|给我|"
    r"我想(?:知道|问问|问一下|问|看看|看|听听|听|了解)|想知道|我问一下|问你一下|问一下|你?告诉我(?:一?下)?|跟我说说|给我说说|你?说说|"
    r"再(?=看|查|读|念|测|报|瞅|瞧|确认)|"
    r"你?(?:帮|替|给)我|你?(?:报|说|念|读|查|看|瞄|瞧|瞅|测|听|确认|核实|播报|读出)(?:一?下|一?遍|一?声|一?个|一眼|给我(?:听)?)|"
    r"瞧瞧|瞅瞅|瞄瞄|念念|读读|报报|读一读|看一看|查一查|测一测|"
    r"(?:查看|检查|查询|检测|汇报)(?:一?下)?|查查|看看|报一下|播报|显示|读出|你看看?|你查查?|你报|你(?=现在|这台|当前|帮我|在充电|还在充电|有没有在充电)|jac|贾维斯)")
_TAIL = re.compile(r"(?:吗|呢|呀|啊|吧|啦|嘛|么|呗|了|来着|谢谢|好吗|行不行|可以吗|可不可以|好不好|给我听听?|给我听一?下|给我|"
                   r"(?:帮我|给我|替我|麻烦你|能否|能不能|能)?(?:看看|查查|说说|报一下|说一下|看一下|查一下|告诉我(?:一?下)?|报给我(?:听)?))$")
_WHEN = re.compile(r"此时此刻|此刻|这会儿?|眼下|当前|现在|目前|这时候|当下|今天|今儿|刚好|已经|如今")
_OWNER = re.compile(r"这台电脑|这台机器|这个电脑|这电脑|本地电脑|这部电脑|主机|笔记本电脑|笔记本|电脑|"
                    r"这(?:台|部)(?=主机|笔记本|mac|计算机|苹果电脑|设备)|"
                    r"计算机|本机|机器|macbook(?:pro|air)?|mac|苹果电脑|咱们|自己|在我|我这边|我的|我(?=这台|电脑|笔记本|mac)")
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
    r"(?:多少|几)(?:gb|gib|个g|g|吉)?(?:的)?(?:运行|可用|空闲|剩余)?内存(?:可用|能用|可以用|空闲)?")
_OVERVIEW = re.compile(r"(?:机器|系统|整个系统|设备|这边)?(?:运行|工作|运转)?(?:得|的)?"
                       r"(?:总体|整体|实时)?(?:情况|状况|状态|性能|负载|负荷|资源使用情况|资源占用情况)"
                       r"(?:怎么样|如何|怎样|咋样|好不好|正常吗|还好吗|正常不正常)?")
_QUESTION = re.compile(r"几|多少|多高|多大|多忙|多不多|情况|状态|怎么样|如何|怎样|咋样|率|占用|负载|负荷|够用|够不够|忙不忙|高不高|什么程度")
_DISK_NAME = r"(?:系统盘|启动盘|数据盘|磁盘|硬盘|磁碟)"
_FREE_SPACE = r"(?:剩余|可用|空闲|空余|富余)"
_DISK = re.compile(rf"(?:{_FREE_SPACE}的?|已用)?{_DISK_NAME}(?:的|总|存储|容量|空间|还|有|剩|下|{_FREE_SPACE}|"
                   r"能用|可以用|空着|用|已|了|占用|掉|大概|多少|多大|几|个|gb|gib|g|吉|t|tb|是|够用|够不够|够){1,12}|"
                   rf"(?:还|有|剩|下|{_FREE_SPACE}|大概){{0,4}}(?:多少|多大|几)(?:个?(?:gib|gb|g|吉))?的?"
                   rf"(?:{_FREE_SPACE}的?)?{_DISK_NAME}(?:(?:的?{_FREE_SPACE}的?)?(?:空间|容量))?"
                   rf"(?:能用|可以用|(?:还?是)?{_FREE_SPACE}的?)?")
_BOOT = re.compile(r"(?:从|自从|上次|最后一次|上回|最近一次|距离|离|是|哪天|什么时候|几点|几时|多久){0,4}"
                   r"(?:开机|启动)(?:的|时间|时长|以来|之后|起|过去|经过|距离|到|现在|目前|已经|一共|总共|运行|跑|有|多长|多久|了|是|在|什么时候|哪天|几点|几时){0,8}")
_DEVICE = re.compile(r"电脑|笔记本|这台(?:设备|机器)|系统|本机|主机|mac|cpu|gpu|处理器|内存|ram|电池|电量|充电器|"
                     r"电源|充电|硬盘|磁盘|系统盘|数据盘|存储空间|蓝牙|wi-?fi|无线网|网络|网速|网卡|开机|开了多久")
_ACTIVE = re.compile(r"现在|此时|此刻|目前|当前|眼下|当下|这会儿?|正在|刚才|刚刚|最近|上次|本机|机器|这台|电脑上|"
                     r"登录的?|在用|连着|接入的|连接的|正连|还剩|还空|剩余|还可用|实际用了|已经占|速率|用到百分之")
_PRIVATE = re.compile(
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
    r"(?P<verb>充到|剩下|达到|低于|高于|超过|少于|多于|至少有?|不到|够|到了?|还?有)?"
    rf"(?:百分之(?P<pct>{_NUM})|(?P<symbol>{_NUM})%|(?P<tenth>{_NUM})成(?P<extra>半)?|(?P<half>半成|一半))"
    r"(?:的?电量?)?(?P<end>了吗|了没(?:有)?|吗|没(?:有)?|呢)?[呀啊啦嘛]?$"
)


def _number(value):
    """只读整数百分数和口语里的成数。百分数不接受小数点被删除后的错误值。"""
    if value in {"一百", "百"}:
        return 100
    digits = value.translate(str.maketrans("零一二两三四五六七八九", "01223456789"))
    if "十" not in digits:
        return int(digits)
    high, _, low = digits.partition("十")
    return int(high or 1) * 10 + int(low or 0)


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
    key = _BUSY.sub("", key).replace("运存", "内存")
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
    text = re.sub(r"(内存|ram|电量|电池|cpu|处理器|本机|系统|硬盘|磁盘|数据盘|使用率|利用率|占用率|负载)"
                  r"(?:现在|目前|此刻|眼下|当前|这会儿?|刚刚)", r"\1", text)
    text = text.replace("用掉", "用了").replace("占掉", "占了")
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
        if not field or field == ("all",):
            return {}
        name = field[0]
        if name in fields:
            # 两次问同一个读数只采一次。两种不同口径不能静默丢弃其中之一。
            if re.search(r"占用|已用|空闲|剩余|可用|还剩|成|%", fields[name] + chunk):
                return {}
            fields[name] += chunk
        else:
            fields[name] = chunk
    return fields


def read_fields(key):
    """联合问句的每一段必须都是完整状态请求，防止把带有第二个操作的整句授权为简单读取。"""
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


def device_context(query):
    """对原请求及每次拟发出的查询分别判定本机指代。未支持的现场读数不能变成网上搜索词。"""
    if not isinstance(query, str):
        return False
    compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", query)).casefold()
    key = re.sub(r"[，,。？！!?、：:]+", "", compact.replace("、", "和"))
    if _PRIVATE.search(key):
        return True
    # 局部改写不能给本机测量附加公网权限。保留城市时差与通用知识检索。
    if _LEARNING.search(key):
        return False
    bare = re.sub(r"^(?:请你?|帮我|给我|请问|麻烦你?|你能不能|能不能|上网|联网|网上|网页|搜索|搜一下|搜搜|查询|查一下|查下|查查|找一下){0,7}", "", key)
    if read_fields(bare) or read_fields(key) or reading_clauses(query) or _mixed_measurement(compact):
        return True
    if _DEVICE.search(key) and _ACTIVE.search(key) and re.search(
            r"几|多少|多久|多忙|什么|哪些|哪天|谁|多高|多大|多快|到哪|接入|正连|还在|"
            r"着|占用|占比|状态|可用|负载|剩余|空闲|用了|用掉|百分之|还剩|是否|吗|是不是|怎么样|如何|名称|设备名", key):
        return True
    return bool(re.search(r"(?:处理器|内存|cpu|gpu|磁盘|硬盘|电池|电量|系统盘)(?:的)?(?:温度|用量|余量|使用率|"
                          r"占用|空闲|剩余|可用|充电情况|满了没)|(?:充电器|电源)(?:还)?(?:连|插|接)|"
                          r"(?:蓝牙|无线网|wi-?fi|网络)(?:正|还|在)?(?:连|接着|名称|设备名)|"
                          r"上次开机|电脑开了多久|系统运行了多久", key))
