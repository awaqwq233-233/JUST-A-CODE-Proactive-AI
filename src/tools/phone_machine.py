"""读数口语的安全边界。只组合已知的主机、指标、读数谓语和对其他动作的明确撤回。"""

import re


# 名词和问法分开，避免“打开蓝牙”“设置音量”或“正在使用的屏幕显示什么”触发本机读取。
_CORE = r"(?:性能|能效|效率|高性能|节能|省电|超大|[pe])(?:核心|核)"
_QUANTITY = r"(?:(?:共|总共|一共|合计)?(?:是|有)?(?:几|多少)个?)"
_DISPLAY = r"(?:显示器|屏幕|显示屏|屏)"
_PROCESS = r"(?:进程|应用(?:程序)?|程序|软件)"
_RUNNING = rf"(?:(?:正?在)?(?:运行|跑)(?:着|中)?的?|(?:活动|当前)的?){_PROCESS}(?:里|中|里面|当中)(?:面)?"
_WIFI = r"(?:wi-?fi|无线网(?:络)?|无线局域网)"
_CONNECTED = r"(?:连着|连接着|接入了?|连上了?|连接了?|已连接|在用)"
_QUESTION = re.compile(r"几|多少|多久|多长|多大|多高|多快|何时|哪|什么|谁|如何|怎么样|是否|是不是|有没有|"
                       r"大不大|高不高|忙不忙|够不够|开没开|连没连|没(?:有)?[呢啊呀]?$|[吗么呢][啊呀]?$")
_ASK = re.compile(r"查|看|念|报|读|说|听|知道|告诉|确认|核实|我(?:是|要|想)?问")
EXTRA = {
    "volume": re.compile(
        r"(?:系统|默认|扬声器|声音|音频)?的?(?:输出|播放)?音量(?:的)?(?:大小|设置|百分比|数值|级别)?"
        r"(?:是|有|在|开到|开了|调到|设为|调了)?(?:多少|多大|几格|几成|百分之几|百分之多少)?"),
    "brightness": re.compile(
        rf"(?:(?:内置|内建|自带)的?)?{_DISPLAY}的?亮度(?:的)?(?:设置|百分比|数值|级别)?"
        r"(?:是|有|调到|设为|开了)?(?:多少|多高|几成|百分之几|百分之多少)?"),
    "fan_speed": re.compile(
        r"(?:散热|内置|冷却)?风扇(?:的)?(?:转速|每分钟转速|每分钟转多少圈|转得多快)(?:是|有|为)?(?:多少转?|多快|多高)?"),
    "battery_elapsed": re.compile(
        r"(?:自从|从|自)?(?:(?:拔掉|拔下|拔了|拔出|断开|断掉|断了|移除)(?:了)?(?:外接)?(?:电源线?|充电器|充电线|适配器)|"
        r"(?:换成|改成|切换到|开始)?(?:用|靠)?电池供电)(?:之后|后|以后|至今|以来|起)?(?:到现在)?(?:一共|总共)?"
        r"(?:已经|已)?(?:使用|开|用|运行|工作|过去|过|撑)?了?(?:多久|多长时间|多少分钟|几个小时)"),
    "model_id": re.compile(
        r"(?:硬件|系统|产品)?(?:机型|型号|机型型号|机种|设备型号)的?(?:标识符|识别符|标识码|代号|identifier)"
        r"(?:是|叫|为)?(?:什么|哪个|多少|啥)?|modelidentifier(?:是什么|是多少)?"),
    "bluetooth": re.compile(
        r"(?:系统|内置)?蓝牙(?:的)?(?:开关|功能|电源)?(?:是否|是不是|有没有|是|在)?(?:已|已经)?"
        r"(?:开没开|开着|开了|开的|关着|关了|关的|开启了?|启用了?|打开了?|关闭了?|开|关|状态|开关状态)"
        r"(?:了?没(?:有)?|着)?|(?:有没有|是否|是不是|开没开)(?:打开|开|开启|关|启用)?(?:了|着)?蓝牙"),
    "wifi": re.compile(
        rf"(?:有没?有|是否|是不是|还|是)?(?:已经|已|正?在)?(?:{_CONNECTED}|连没连上?|连了|接上){_WIFI}(?:了?没(?:有)?)?|"
        rf"{_WIFI}的?(?:现在|目前|当前)?(?:有没?有|是否|是不是|还)?(?:{_CONNECTED}|连没连上?|连了|连接状态|状态)(?:了?没(?:有)?)?"),
    "core_types": re.compile(
        rf"(?:(?:处理器|cpu|芯片)的?)?{_QUANTITY}{_CORE}(?:(?:和|与|、|以及|另有)?(?:各)?{_QUANTITY}{_CORE})?|"
        rf"(?:(?:处理器|cpu|芯片)的?)?{_CORE}(?:(?:与|、|和|以及){_CORE})?(?:分别|各自?|一共|总共)?{_QUANTITY}"
        r"(?:个|核)?"),
    "active_displays": re.compile(
        rf"(?:能|可以)?(?:查到|检测到|识别到|有|数到)?(?:一共|总共)?(?:有)?(?:几|多少)[块个台面]?"
        rf"(?:处于活动状态|正在使用|正?在用|启用中?|活动|活跃|工作中?)的?{_DISPLAY}|"
        rf"(?:正在使用|正?在用|活动|活跃)的?{_DISPLAY}(?:数量|个数|数目)?(?:一共|总共)?"
        r"(?:有|是)?(?:几|多少)[个台块面]?"),
}

# 与旧字段共用同一读数。复合问句可同时要求总量及已用量，但不得连带别的操作。
_REPORT = re.compile(r"(?:两个(?:数|数字|数据)|两项)(?:都|一起)?(?:说|念|报|读)?(?:一?下|出来)?$")
_MORE = {
    "boot": re.compile(
        r"(?:上(?:一)?次|最近(?:一)?次|最后(?:一)?次|上回|这次|本次)?(?:真正|完整|正常)?的?(?:重启|重新启动|开机|启动)"
        r"(?:的)?(?:时间|时刻|日期)?是?在?(?:什么时候|什么时间|几点|何时|几时|哪天|哪一天|几号|哪一刻)?"),
    "os_version": re.compile(
        r"(?:运行|安装|用|装)?的?是?(?:哪一?个|什么|啥)?(?:操作系统|macos|系统)的?版本号?(?:是多少|是什么)?"
        r"(?:(?:带上?|包括|含|连同|算上|加上)小版本号?(?:一起|也)?(?:报|说|念|读)?(?:出来)?)?"),
    "swap": re.compile(r"(?:系统)?(?:实际|已经|已)?(?:使用|占用|用|占)(?:了|掉|去)?"
                       r"(?:的(?:交换(?:内存|空间|区)|swap)(?:大小|用量|容量)?(?:是|有)?(?:多少|几(?:个)?g|多大)|"
                       r"多少(?:个?g)?(?:交换(?:内存|空间|区)|swap))"),
    "memory": re.compile(
        r"(?:总内存|(?:统一|物理)?内存(?:的)?(?:总量|总容量|容量|大小|一共(?:有)?多少))"
        r"(?:有多少|是多少)?(?:和|与|以及|、|还有|再说)(?:实际|目前|当前|现在|已|已经)?"
        r"(?:使用|用|占|占用|已用|剩|空闲|可用)(?:了|掉|的)?(?:多少|用量|量|空间|大小|容量)"),
    "disk": re.compile(
        r"(?:系统盘|启动盘|硬盘|磁盘|数据盘)(?:还|是|只|可用空间|剩余空间){0,3}(?:剩下?|有)?"
        r"(?:几百|几十|几)个?(?:g|gb|吉)(?:还是|或是)(?:还|只|有|剩下?){0,3}(?:几百|几十|几)个?(?:g|gb|吉)"),
}
_LEADER = re.compile(
    rf"(?:{_RUNNING})?(?:哪一?个|哪款|谁)(?:{_PROCESS})?(?:的|正在|在)?"
    r"(?:(?:cpu|处理器|内存)(?:使用|用|占|占用|消耗)(?:量|率|的|得|了)?最[多高大]|"
    r"(?:占用|占|消耗|使用|用|吃)(?:的|用|了)?(?:cpu|处理器|内存)(?:资源|率)?最[多高大]|"
    r"最(?:占用|占|吃|消耗|耗)(?:cpu|处理器|内存))|"
    rf"(?:{_RUNNING})?(?:cpu|处理器|内存)(?:占用|使用|用量)(?:率|量)?最[多高大]的?{_PROCESS}(?:是)?(?:谁|哪一?个)")
_NOW = re.compile(r"(音量|开关|蓝牙|屏幕亮度|风扇转速|系统盘|启动盘|磁盘|硬盘)(?:目前|此刻|当前|这会儿?|现在)")


def metric(key, body, host, asked, present):
    """只在整条指标、归属和请求语气都合格时派发。问网络只代表是否连接，不包含网络名或地址。"""
    body = _NOW.sub(r"\1", body)
    if _LEADER.fullmatch(body) and re.search(_PROCESS, body):
        if host or present or asked or re.match(_RUNNING, body) or "进程" in body:
            return ("process_memory",) if "内存" in body else ("process_cpu",)
    question = bool(_QUESTION.search(key))
    if not (question or asked):
        return ()
    for field, rule in _MORE.items():
        if not rule.fullmatch(_REPORT.sub("", body) if field == "memory" else body):
            continue
        if field == "boot" and not re.search("时间|日期|时刻|什么时候|哪|何时|几", body):
            return ()
        if field == "boot" and not (host or re.match("上一次|上次|最近一次|上回|最后一次", body)):
            return ()
        return (field,)
    if not host:
        return ()
    for field, rule in EXTRA.items():
        if not rule.fullmatch(body):
            continue
        if field in {"wifi", "bluetooth"} and not (
                question or asked and body.endswith("状态")):
            return ()
        if field == "bluetooth" and re.fullmatch(
                r"(?:内置|系统)?蓝牙(?:开关|功能|电源)?(?:打开|关闭|开启|启用|开|关)", body) and not re.search(
                    r"(?:打开|关闭|开启|启用|开|关)了[吗么呢]", key):
            return ()
        if field == "wifi" and asked and not (_ASK.search(key) or re.search(
                r"连(?:接)?着|连没连|连接状态|已连接|是否|有没有|是不是|了[吗么呢]|没(?:有)?$", key)):
            return ()
        if field == "battery_elapsed" and not re.search(
                r"拔|断|移除|切换|开始|换成|改成|之后|以后|以来|至今|过去|已经|到现在|了(?:多久|多长|几个|多少)", body):
            return ()
        if field in {"volume", "brightness"} and not question and not _ASK.search(key):
            return ()
        return (field,)
    return ()


# 撤回前半句只能是受限的非读数动作、少数明确的无关指标，或已完成的本机背景事件。
# 不能用“没让你”或“我说的”截取任意后半句，其他人转述、引用、逗号后新指令均须整句失败。
_DECLINE = re.compile(
    r"^(?:请你?|我|先){0,2}(?:不是(?:要你?|叫你|让你)?|没(?:有)?(?:叫你|让你|要你)|别|不用|不必|不需要|不要)"
    r"(?:配对(?:蓝牙)?|(?:调整|调大|调小|改变|调高|调低)(?:电脑|系统)?(?:的)?(?:声音|音量|亮度)|"
    r"(?:拍|拍摄|看)(?:我?桌上|这里|眼前)?(?:的)?(?:这|那)?(?:张)?(?:硬件|系统)?(?:配置表|参数表|标签|说明书|散热口)|"
    r"(?:搜|查)(?:同款|图片|商品)|(?:给|提)(?:我)?(?:建议|意见))(?:啊|了|呀)?")
_TOPIC = re.compile(r"^我?(?:没(?:有)?问|不是问)(?P<topic>磁盘|硬盘|内存|电池)(?:的)?(?:容量|总量|大小|用量)")
_HISTORY = (
    (re.compile(r"^我?(?:刚才?|刚刚|之前)(?:把)?(?:电脑|笔记本|屏幕|盖子)?(?:合上|合盖|关上|关闭|锁屏)了?"
                r"(?:屏幕|盖子)?(?:然后|又|再){0,2}(?:打开|开盖|唤醒|解锁)了?(?:屏幕|电脑|盖子)?"), {"boot"}),
    (re.compile(r"^我?(?:刚才?|刚刚|之前)(?:开|打开|启动|运行)的(?:这|那)?个?(?:软件|应用|程序)"
                r"(?:挺|很|太|有点)?(?:重|卡|吃内存|占内存|费内存)的?"), {"pressure", "memory", "swap"}),
    (re.compile(r"^(?:我)?(?:刚才|之前|先前)(?:让你|叫你)(?:清理|整理|清空)(?:磁盘|硬盘|缓存)?的?(?:事|事情|任务)?"
                r"(?:先|暂时)?(?:停|停下|放一放|放下|算了)(?:了|吧)?"), {"disk"}),
    (re.compile(r"^我(?:说|问)的(?:是)?亮度(?:不是|并非)(?:室内|房间|屋|外面|环境)(?:里|的)?(?:亮不亮|亮度|光线)"), {"brightness"}),
)
_FOCUS = re.compile(r"^(?:你?只要|我(?:只|就)?(?:是问|要问|想知道|想问|问的是)|而是|(?:就|只)(?:是|要)?|直接|"
                    r"(?:给我)?报个数(?:就行|就好|即可))")
_SOURCE = re.compile(r"^(?:(?:查|看|读)一?下?|从|在)?(?:系统信息|硬件信息|系统)(?:里|里面|中)?的?"
                     r"(?=机型|型号|处理器|芯片|cpu|给我|帮我|告诉我|读|念|看|报|查)")
_PRIVACY = re.compile(r"(?:请)?(?:别|不用|不要|不需要)(?:报|说|读|念|透露)(?:出|出来)?(?:无线网|网络|wi-?fi)(?:的)?"
                      r"(?:名(?:字|称)?|ssid)(?:我?(?:只|就)?(?:要|想知道|问)(?:连没连上?|有没有连上|是否连接))?$")
_OTHER_DEVICE = re.compile(r"^我(?:说|问)的是(.+?)(?:耳机|手机|手表|平板)的?(?:不用|不必|不要|别)(?:念|说|报|读|查)(.+)$")


def local_source(key):
    """只有明确读系统信息并点名字段的请求才可省略本机主语，不对任意含‘系统’的句子补主语。"""
    return _SOURCE.sub("查一下本机", key) if key.startswith(("查", "看", "读")) else key


def corrected_metric(key, host, one):
    """逐段检查背景、否定对象、读数范围和收尾限制。拒绝其他设备与本机的相反或混合条件。"""
    if privacy := _PRIVACY.search(key):
        question = key[:privacy.start()]
        return ("wifi",) if one(question) == ("wifi",) else ()
    if contrast := _OTHER_DEVICE.fullmatch(key):
        if re.search(host, contrast[1]) and re.search(host, contrast[2]):
            target = one(contrast[1])
            if target in {("battery",), ("volume",), ("muted",)} and target == one(contrast[2]):
                return target
        return ()
    allowed = denied = None
    match = _DECLINE.match(key)
    if not match and (match := _TOPIC.match(key)):
        denied = {"磁盘": "disk", "硬盘": "disk", "电池": "battery", "内存": "memory"}[match["topic"]]
    if not match:
        for pattern, fields in _HISTORY:
            if match := pattern.match(key):
                allowed = fields
                break
    if not match:
        return ()
    question = key[match.end():]
    if not _QUESTION.search(question) and not _ASK.search(question):
        return ()
    if re.search(r"没(?:有)?(?:叫你|让你|要你)|不是(?:叫你|让你)", match[0]) and not (
            _FOCUS.match(question) or _ASK.search(question)):
        return ()
    for _ in range(3):
        question = _FOCUS.sub("", question)
    question = re.sub(r"(?:就行|就好|即可)$", "", question)
    question = _SOURCE.sub("查一下本机", question)
    if scope := re.search(rf"(?:就|看|查)(?:咱(?:们)?)?{host}(?:的?信息)?$", question):
        question = "本机" + question[:scope.start()]
    question = re.sub(rf"^从({host})的?(?:传感器|系统信息|硬件信息)(?:里面?|中)?", r"查一下\1", question)
    if not re.search(host + r"|系统盘|启动盘", question):
        return ()
    field = one(question)
    if not field or field[0] in {"all", denied} or allowed and field[0] not in allowed:
        return ()
    if denied == "battery" and field[0].startswith("battery"):
        return ()
    return field
