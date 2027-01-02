"""本机即时只读问句。输出封闭的规范读数串，不转发背景、设备标识、动作或原始材料。"""

import re
import unicodedata

from . import phone_reading_terms as terms
from .phone_measures import _DIGITS, _VALUE, _WORDS, _amount, measure_tokens, spoken_integer
from .phone_readings import PROCESS_FIELDS, read_fields, reading_clauses
from .phone_status_phrase import phrase, shared_phrase

# 输入必须是同一个已确认的完整语音项。否定别的事只采用有明确宾语、边界和作用范围的形式。
_HOST_NAME = re.compile(r"本机|电脑|笔记本|计算机|主机|mac(?!os)|机器|机子")
_FILE_ACTIVITY = re.compile(r"^(?:编辑|整理|压缩)(文件|照片|视频|资料)(?:之前|前)(?=先|只|就|请|替我|帮我|麻烦|直接)")
_EXCLUSION = re.compile(
    r"(?:不用|不要|不需要|别)(?:帮我|替我|代我)?(?:导入?|复制|拷贝|操作|讲原理|解释原理|列出?名字|念名字)"
    r"(?=了|先|就|请|只|直接|你|$)|(?:这次|这回)?先?不(?:查|测)(?:网速|气温|天气)了|"
    r"^(?:我(?:刚|新)?接的?)?(?:外置|移动|外接)硬?盘(?:就)?不算了(?=请|先|只|就|报|查|说|读|看|直接|这|本机|我想|告诉)|(?:文件|照片|视频|资料)先放着$")
_PREFACE = re.compile(
    r"^(?:我这边|这会儿|现在|请)?(?:(?:别|不要)(?:讲|说)得?太(?:长|啰嗦|详细|复杂)|"
    r"(?:安静|简短|小声|轻声)一?点儿?(?:就好|就行)|我(?:有点|一时)?(?:记不清|忘了|拿不准)(?:日期|时间|日子)?了?)")
_NEGATED_STATES = re.compile(
    r"不超过|不高于|不低于|不到|是不是|能不能|够不够|高不高|低不低|多不多|小不小|大不大|忙不忙|"
    r"在不在|可不可以|不太|不一定|看不清|听不清|不方便|不确定|不翻|(?<=下)不$")
_UNDIRECTED = re.compile(
    r"^(?:上次|上回|之前|先前|前一次)(?:我(?:们)?|你)?(?:想|要|打算|准备|曾经)?(?:查|看|读|念|问|报|核实|确认)|"
    r"我(?:刚刚?|刚才|上次|之前)?告诉你|^(?:我(?:刚刚?|刚才|上次|之前)想?)?听你说|^(?:为什么|为啥|为何)|"
    r"我没(?:有)?(?:想|打算|说|问|请|叫|让)|(?:跟|对)我?自己说|我在(?:读|学|模仿)|看到|抄录|随口|标题|台词|原话|写下来|抄下|记录下来|"
    r"我(?:(?:想|要)?自己(?:正在?|在)?|(?:才|正|刚刚?|已经?|刚才)在?(?:自己)?|在)(?:读|查|确认|核实|看|念|问)|"
    r"我(?:查|看)的是|以后再|听说|"
    r"无需|(?<!分)别(?!的)|撤回|算[了啦]|取消|改天|等等|停一?下|回头|当我没|谁知道|没让|没叫|没说|"
    r"如果|要是|假设|假如|例如|譬如|比如|范例|举例|我说(?!的是)|转述|提到|(?<!请)问我|问你|问自己|听[到见]|"
    r"说过|说了|问过|问了|问的|你说的|我在念|只是(?:在|说|读|念|随口|重复|提)|无意|自言自语|谁的|原样|这句话|这个词|"
    r"(?:我|你)?(?:读|念|问)的是|意思|介绍|原理|区别|说明|科普|解释|例子|造句|翻译|复述|跟读|朗读|念一遍|读一遍|演示|会说|什么是|定义|"
    r"怎么(?!样)|(?:如何|怎样)(?:看|查|读|知道)|一般|通常|常见|应该|建议|保养|"
    r"昨[天晚]|前天|上回测|之前显示|以前|明[天晚]|下次|后天|一会儿?|等会|待会|稍后|未来|预测|定时|提醒|每[隔次天]|到时候")
_SCOPE_RISK = re.compile(
    r"手机|平板|耳机|手表|服务器|远程|那[台部]|旧(?:机|电脑|笔记本)|另[一1]|两台|家里|公司里|"
    r"镜头|画面|视频里|照片[里上]|图片|图[上里中]|屏幕[上里]|屏幕显示|表里|截图|拍照|摄像头|监控|面前|眼前|"
    r"[他她]|别人|邻居|父母|朋友|女儿|儿子|老师|同学|同事[的用那这刚]|对方|有人|路人|广播|新闻|广告|"
    r"聊天|微信|邮件|消息|联系人|序列号|密码|账号|账户|用户|地址|剪贴|密钥|验证码|路径|历史记录|账单|"
    r"通讯录|设备名|云端|命令|脚本|代码|指令|网址|链接|联网|上网|网页|搜索|查找|任务|后台|报告")
_OPERATION = re.compile(
    r"(?:启动|重启|开机)(?:我|这|本机)(?![天分钟小时])|^(?:编辑|整理|压缩)(?:文件|照片|视频|资料|系统|电脑)|装上|升级|拔掉|清缓存|导出|"
    r"(?:帮我|你|请|先|再|去|替我|给我|能不能|能否|可以)(?:接入|接上|插电|接电|插上|连接(?!着|了))|"
    r"(?:接上电源|插电|接电|接入|连上)(?:后|之后|再)|^(?:接上|插上|接入|连上|插电|接电)(?!.*(?:了吗|了没|着没))|"
    r"发[给到出送]|上传|转发|共享|分享|同步到|调用|执行|控制|自动|帮我把|关机|清空|清理|删|登录|登陆|"
    r"调[到整小大低高节]|安装到|下载|关掉|关闭|开[启通]|重置|重装|断开|接通|定位|打开|按下|更改|设(?:为|成|置为|置成)|"
    r"提交|生成|保存|创建|写入|结束|停止|杀掉|播放|录制|付款|下单|购买|买个|下个单|然后|再去|"
    r"(?:帮我|给我|直接|替我|先|请|去|能不能|要你|我想)(?:重启|开机|启动)|(?:重启|启动)(?:电脑|系统|程序|一下)|"
    r"运行(?:本地|软件|命令|程序)|开机后|连接的|把.{0,8}改|写(?:一?个|段|份)|用.{0,6}程序|更换|切到|启动一下")
# 背景允许描述当前活动或现象。任何转述、独立问题或命令均不得当作背景略过。
_ACTIVITY = re.compile(
    r"(?:工作|开会|出差|出门|演讲|发言|赶[车路]|正忙|要忙|剪辑|剪片|渲染|压缩|合盖|写作|对表|校时|要开.{0,3}工程)(?:之前|前|中|呢|了)?$|"
    r"(?:我|本地).{0,8}(?:正?在|准备|打算|临时|忙着)(?:导入?|拷贝?|压缩|渲染|计算|算|腾|核对|剪|编辑|做|收拾).{0,12}$")
_STATE = re.compile(
    r"(?:风扇|窗口|桌面|工程|程序|系统|开会|网络|电池|通电|插头|电源|插电|线缆?|充电|适配器|钟|台历|日历|机器|设备|电脑|"
    r"笔记本|硬盘|磁盘|盘快满|应用|文件|软件|合盖|电量|内存|开机|重启|同步|时间|充电器|剪完|压缩|安装器)"
    r".*(?:[冷热卡慢响吵烫]|卡住|稳定|流畅|满|没电|一样|看不清|不确定|[前着了]|过没|忘了|就走|不方便|运行中|[天分秒])(?:了|呢)?$")
_REASON = re.compile(
    r"(?:我|得|要|想|刚|正|忙|已|有点|正在).{0,12}(?:碰了|调过|关了|忘了|留出|估|记|填|统计|口播|按|对|腾|核实|核对)"
    r".{0,9}(?:插头|设置|工程|时间|日期|[gm兆吉]|地方|位置|数|时长|信息|配置|时间戳|写|表|一下|窗口)$")
_MENTION = re.compile(
    r"回答|提问|回应|备忘|学习|复习|示范|示例|用例|例题|台词|排练|演习|扮演|聊天|缓存了|录音里|原文|引用|"
    r"模仿|重复|播出|转述|旁白|口令|句|群里|话|发言稿|试题|转文字|记录过|以后|历史|用过|"
    r"写着|写了|例子|练习|阅读|照读|测试|动[作词]|转告|转问|照着|跟着|英语|案例|假装|假想|剧本|文案|台本|对白")
_OTHER_REQUEST = re.compile(
    r"你(?!就?运行在)|请|麻烦|帮我|给我|替我|查|报|读|念|让|安排|(?<!演)讲|问|(?<!器)说|告诉|告知|搜|帮忙|要求|看下|看看|"
    r"(?<![好了])几|多少|多高|多久|多大|哪|什么|谁|是不是|有没有|是否|会不会|能否|顺便|顺道|接着|并且|顺手|问题|"
    r"拒绝|禁止|切换|复制|汇总|处理(?!器)|收集|启用|禁用|放大|用掉|占用率|修改|跑一下|移动|导出|设定")
_ASK = re.compile(
    r"查|看下|看看|看一下|瞅|瞧|报(?!告)|核对|核实|说说|说一下|告诉|取一下|读|念|确认|想知道|想听|各说|测一下|能不能|"
    r"多少|几|多[长大高忙]|多久|哪|什么|如何|怎样|怎么样|有没有|是否|是不是|够不够|大不大|高不高|忙不忙|"
    r"吗|还是|没(?:有)?(?:呢|呀|啊)?$|开没开|连没连|可不可以|下不$")
_START = re.compile(
    r"我|你|请|先|就|只|说|告诉|确认|直接|能不能|替|报|读|查|问|看|麻烦|给|帮|想知道|系统|目前|当前|"
    r"还|剩|可用|眼下|现在|这|手边|电脑|主机|笔记本|本机|mac|机器|cpu|硬盘|内存|磁盘|处理器|电量|电池|按|从|需要|用|咱")
_FACETS = {
    "cpu": "", "memory": "",
    "disk": "内置存储 储存空间 存储空间",
    "battery": "电池余量 电池供电 电源 外部电源 外接电源 适配器 供电 充电 充上电 外部供电 插着电 充电器 充着电 吃电池的电 几格电",
    "boot": "启动 重启 一直运行 重新开机 重新启动 连续开了 开了",
    "time": "日历 钟 几分 几秒",
    "timezone": "时区", "pressure": "内存压力", "external_display": "外接显示器",
    "chip": "芯片 处理器型号 cpu型号",
    "cpu_cores": "核心 物理核心 逻辑核心 核心数 核 物理核心数 逻辑核心数",
    "os_version": "系统版本号 系统版本 操作系统 macos 版本号 版本 小版本 几版",
    "battery_health": "电池最大容量 电池健康度 电池健康",
    "battery_cycles": "充放电循环 循环计数 循环次数 循环",
    "volume": "音量 输出音量",
    "muted": "静音",
    "bluetooth": "蓝牙",
    "wifi": "无线网 无线网络 wifi wi-fi",
    "swap": "交换空间 swap",
    "process_count": "进程 进程总数 进程数",
}
_OTHER = {
    "ask": "查 查到 能查到 读 说 报 念 看 问 说下 测一下 问下 告诉 报时 报个 读个数 取一下 读给我 确认 核对 核实 核实一下 给个 瞧一眼 各说一句",
    "soft": "我 你 咱 咱们 算上 来着 拿 手边 只 仅 光 正在 自己 自己的 系统 系统里 各 大概 里 中 一个 两个数 那个 这块 那块 内置 内置的 现在 就好了 "
            "到了 给我听 采用的 默认 只说 就说 只讲 想 我想 要 需要 个 值 读数 数 数字 数值 完整 安装的 装的 装 跑的 正用 你运行的 运行在 正在用 "
            "正在使用 在使用 用的 正在用的 跑着你的 帮 跟我 系统回报 设备 硬件 名称 型号 其中 真的 今天 再 就 连 也 一起 听听 听 我想听 报一下时 就可以 "
            "就够了 给我就好了 就行了 从系统 按 依据 以 根据 为准 显示 刚 直说 几个 颗 回 次 大约 大致 实测 实测值 真实 确切 详细 现在这台 目前这台 "
            "到底 说的是 我说的是 我手上 我这边 简单 简短 关心 那么高 这么高 那么多 按照 程度 两项 靠 正靠 足够",
    "join": "顺道 顺便 顺带 另外 还有",
    "yes": "在不在 还是 还有没有 什么 多少 哪个 哪一个 哪一款 哪款 了吗 哪天 什么时候 有几个 没有 没 是在 不",
    "free": "空位 能用 可用量 还空着 还空 空了 空出来 余下 还可用 空 空间剩余 还剩余 剩余空间 还剩多少",
    "used": "占 已用了 已经用了 已占 已占用 忙碌 忙到 忙了 忙",
    "total": "总大小 一共 总共 共",
    "rate": "百分数 余量比例 已用比例 可用比例",
    "state": "接了 还在接 接着 接入 插着 开着没 开没开 关着 已连接 连着 连上了 连接着 连着没 在用 用 供电信息 处于",
    "timeunit": "几天 几小时 天 小时 分钟 分 秒 精确到秒 精确到分 到分",
    "elapsed": "跑了 一直 这次 起",
    "fits": "可不可以放下 可不可以装下 够不够 能不能装得下 能不能放得下 能放得下 能装得下 腾得出 腾得出来",
    "cmp": "比 到 大不大 小不小 高不高 少吗 低吗 大吗 多吗",
    "compare": "高 更高 比较高 高些 高一些",
    "units": "单位都用 单位用 统一用 单位统一用 都用",
    "thishour": "这一小时 这一个小时 这个小时 当前小时 本小时",
    "clockop": "走到 到了没 已到 离 距离 至 之间 这个 这个时段 时段 安静时段 时间段 算 几分钟",
}
_LEX = {word: tag for group in (_WORDS, _FACETS, _OTHER) for tag, names in group.items() for word in names.split()}
_WORD = re.compile("|".join(map(re.escape, sorted(_LEX, key=len, reverse=True))))
_TERM = terms.words(_LEX)
_ALLOWED = re.compile(r"[a-z0-9%\u4e00-\u9fff，。！？、；,.!?;\-]+")
_BACKGROUND_HOST = re.compile(r"(?:我|这台)的?(?:电脑|机器|mac|笔记本)(?:运行)?(?:有点|很|突然|特别)?(?:卡|热|慢|发热|卡顿)了?")
_IMPLIED_SIZE = re.compile(r"我(?:准备|打算|想|要)(?:临时|先)?(?:复制|拷贝?|放|存)(?:一?个|一?份)?")
_FILE_KIND = re.compile(r"的?(?:文件|视频|照片|压缩包|数据文件)")
_FIXED = {
    "pressure": "内存压力", "external_display": "是否接了外接显示器",
    "chip": "芯片型号", "os_version": "系统版本", "timezone": "当前时区", "volume": "音量是多少",
    "muted": "是否静音", "bluetooth": "蓝牙开着吗", "wifi": "已连接WiFi吗", "swap": "交换空间用了多少",
    "process_count": "进程总数", "battery_health": "电池最大容量", "battery_cycles": "电池循环次数",
}
_OP = {"high": "超过", "low": "低于", "max": "不超过", "min": "达到", "fits": "达到"}
_MOMENT = re.compile(
    r"午夜|(?P<period>凌晨|清晨|早上|上午|中午|下午|傍晚|晚上|夜里)?"
    r"(?P<hour>[0-9]{1,2}|[零一二两三四五六七八九十]{1,3})点(?:钟|整|(?P<part>半|一刻|三刻)|"
    r"(?P<minute>[0-9]{1,2}|[零一二两三四五六七八九十]{1,3})分)?")


def _moment(match):
    """把清晰的口述时刻归一为 24 小时制。时段与小时矛盾时退出，不按当前时刻猜上午下午。"""
    if match[0] == "午夜":
        return "00点00分"
    hour, minute = match["hour"], match["minute"] or "0"
    if not all(re.fullmatch(rf"(?:{_DIGITS}|[零0][0-9一二两三四五六七八九])", v) for v in (hour, minute)):
        return ""
    h = spoken_integer(hour)
    m = {"半": 30, "一刻": 15, "三刻": 45}.get(match["part"], spoken_integer(minute))
    period = match["period"]
    if period:
        if not 0 <= h <= 12:
            return ""
        if period == "中午" and h in {1, 2} or period in {"下午", "傍晚", "晚上", "夜里"} and 1 <= h < 12:
            h += 12
        if h == 12 and period in {"夜里", "晚上", "凌晨"}:
            h = 0
        limits = {"凌晨": (0, 6), "清晨": (4, 9), "早上": (4, 11), "上午": (5, 11), "中午": (11, 14),
                  "下午": (12, 19), "傍晚": (16, 20), "晚上": (17, 23), "夜里": (18, 23)}
        start, end = limits[period]
        if not (start <= h <= end or h == 0 and period in {"晚上", "夜里"}):
            return ""
    elif 1 <= h <= 12 and not (hour.isascii() and len(hour) == 2):
        return ""
    return f"{h:02}点{m:02}分" if h < 24 and m < 60 else ""


def _tokens(key):
    """连续覆盖整个请求。数字只在原位和单位一起解析，不能跳过未知字词。"""
    result, offset = [], 0
    for point in _MOMENT.finditer(key):
        part = measure_tokens(key[offset:point.start()], _WORD, _LEX)
        if not part and point.start() != offset or not (value := _moment(point)):
            return ()
        result.extend(part)
        result.append(("instant", value))
        offset = point.end()
    tail = measure_tokens(key[offset:], _WORD, _LEX)
    return (*result, *tail) if tail or offset == len(key) else ()


def _deferred_file(key):
    """活动前只问读数、句尾又明确搁置同一对象时，保留中间全句再次核验。"""
    if match := _FILE_ACTIVITY.match(key):
        later = match[1] + "先放着"
        if key.endswith(later):
            return key[match.end():-len(later)]
    return key


def _clean(text):
    """先核验整句归属与极性，标点和空格不得合并小数或相邻数字。"""
    if not isinstance(text, str) or not 4 <= len(text) <= 100:
        return ""
    key = unicodedata.normalize("NFKC", text.strip()).lower()
    key = re.sub(r"本地(?=(?:系统|启动|数据|硬|磁)盘)", "本机", key)
    key = re.sub(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])", lambda m: m[1].zfill(2) + "点" + m[2] + "分", key)
    if not _HOST_NAME.search(key) or re.search(r"[\d一二两三四五六七八九十百][\s,。.:、]+[\d一二两三四五六七八九十百]", key):
        return ""
    key = re.sub(r"\s+", "", key)
    if not _ALLOWED.fullmatch(key):
        return ""
    key = _deferred_file(re.sub("[,，。!?;、]", "", key))
    key = _PREFACE.sub("", _EXCLUSION.sub("", key))
    if _UNDIRECTED.search(key) or _SCOPE_RISK.search(key) or _OPERATION.search(key):
        return ""
    if re.search("不|没(?:有)?(?:说|叫|打算|计划|要求|提问|让|问|必要)", _NEGATED_STATES.sub("", key)):
        return ""
    key = re.sub(r"我(?:正?在|准备|要去|急着)(?:腾(?:空间|位置)|剪片|剪辑|出门|出差|开会|核对时间|对表)(?:呢|了)?$", "", key)
    key = re.sub(r"(?<=[0-9一二两三四五六七八九十个])整(?=天|小时|分钟)", "", key)
    if re.search(r"腾得出|放得下|装得下", key):
        key = re.sub(r"(?:我只想知道|就说)(?:现在|目前)?够不够(?:用)?$", "", key)
    if re.search("几格电|电池|电量.+电量", key):
        key = re.sub(r"电量(?:按|说|用)百分比(?:就行|即可|就好)$", "", key)
    key = re.sub(r"(?<=足够空间)存下", "存得下", key)
    key = re.sub(r"(?<=(?:可用内存|内存可用))还?够(不够)?(?=[零一二两三四五六七八九十百0-9])",
                 lambda m: "是否达到" if m[1] else "达到", key)
    return key.replace("机子", "机器")


def _background(text):
    """只认可叙述当前活动、状态或读数用途的短背景，拒绝身份指向、裸宾语和单独操作。"""
    if len(text) > 45 or _OTHER_REQUEST.search(text) or _MENTION.search(text):
        return False
    if re.search(r"^(?:先|立刻|立即|开[启机]|关[闭机]|重启|切换|连接|运行|改|设[定置]|传|写入)", text):
        return False
    if re.search(r"(?:电脑|笔记本|机器|主机|[的再先])$", text):
        return False
    return bool(_ACTIVITY.search(text) or _STATE.search(text) or _REASON.search(text))


def _request(key):
    """找到最左侧完整的本机读数语句，前面的说明只允许描述近况，没有第二个操作。"""
    for cut in dict.fromkeys((0, *(m.start() for m in _START.finditer(key)))):
        side, sentence = key[:cut], key[cut:]
        if side and not _background(side):
            continue
        if not _HOST_NAME.search(sentence) and _BACKGROUND_HOST.fullmatch(side):
            sentence = "本机" + sentence
        if not _ASK.search(sentence) or not _HOST_NAME.search(sentence) or not (tokens := _tokens(sentence)):
            continue
        # 仅处理“我想存一份...能放下吗”。背景出现的其他数量不得转作比较条件。
        kinds = {kind for kind, _ in tokens}
        if side and "fits" in kinds and "value" not in kinds:
            match = _VALUE.search(side)
            if (match and match["number"] and _FILE_KIND.fullmatch(side[match.end():])
                    and _IMPLIED_SIZE.fullmatch(side[:match.start()]) and (value := _amount(match))):
                tokens = (("value", value), *tokens)
        return tokens
    return ()


def _limit(keys, words, field):
    """返回无比较、拒绝或带方向的规范阈值。GB、GiB 与口语“吉”的换算仍由原读数器完成。"""
    markers = [i for i, key in enumerate(keys) if key in _OP]
    if "value" not in keys:
        if field == "boot" and {"重启", "过", "没"} <= set(words):
            markers = [i for i in markers if words[i] != "过"]
        return False if markers or "比" in words else ""
    if keys.count("value") != 1 or len(markers) > 1:
        return False
    at = keys.index("value")
    n, unit = words[at]
    if markers:
        p, = markers
        if keys[p] != "fits" and (abs(p - at) != 1 or (p > at) != (words[p] in {"以上", "以下"})):
            return False
        op = _OP[keys[p]]
    elif at and words[at - 1] == "比" and at + 1 < len(keys) and keys[at + 1] == "cmp":
        op = "低于" if words[at + 1] in {"小不小", "少吗", "低吗"} else "超过"
    elif at and words[at - 1] in {"有", "还有", "有没有", "还有没有"} and set(keys) & {"yes", "end"}:
        op = "达到"
    elif (at and field == "battery" and words[at - 1] in {"剩", "还剩", "剩下", "还剩下"}
          and unit == "%" and set(keys) & {"yes", "end"}):
        op = "达到"
    elif field == "boot" and "boot" in keys[:at] and set(words) & {"已经", "已"} and set(keys) & {"yes", "end"}:
        op = "达到"
    else:
        return False
    if unit == "%":
        if field in {"cpu", "memory", "disk", "battery"} and "fits" not in keys:
            return "是否" + op + "百分之" + str(n)
    elif (field == "boot" and unit in {"小时", "分钟", "天"}
          or field in {"disk", "memory"} and unit not in {"小时", "分钟", "天"}):
        return f"是否{op}{n}{unit.upper()}"
    return False


def _clock_condition(tokens):
    """只算明确的时刻、时间窗或本小时已过的分钟。计时器和未来执行不属于只读时钟。"""
    moments = [value for kind, value in tokens if kind == "instant"]
    names = {word for _, word in tokens}
    if any(kind in {"value", "size", "file", "fits", "used", "rate", "boot"} for kind, _ in tokens):
        return ""
    if any(kind == "thishour" for kind, _ in tokens):
        if not moments and names & {"几分钟", "分钟"} and names & {"过了", "已经过了", "过去", "已过去"}:
            return "本小时已经过了几分钟"
    elif len(moments) == 1:
        if names & {"离", "距离", "到"}:
            if "几分钟" in names or {"多少", "分钟"} <= names:
                return "时间离" + moments[0] + "还有几分钟"
            if names & {"多久", "多长时间"}:
                return "时间离" + moments[0] + "还有多久"
        if names & {"走到", "已到", "到", "到了", "到了没"}:
            return "时间是否已到" + moments[0]
    elif len(moments) == 2 and moments[0] != moments[1] and names & {"到", "至"}:
        if names & {"时段", "安静时段", "时间段", "这个时段", "之间", "在"}:
            return "时间是否在" + moments[0] + "到" + moments[1] + "之间"
    return ""


def _metric(tokens, field):
    """每项只接受自身支持的单位和口径。不把问可用量解释成问占用量，不把空闲内存当估算可用量。"""
    keys, words = zip(*tokens)
    tags, names = set(keys), set(words)
    if tags & {"instant", "thishour"}:
        return _clock_condition(tokens) if field == "time" else ""
    if "clockop" in tags and not (field == "boot" and "几分钟" in names):
        return ""
    bound = _limit(keys, words, field)
    if bound is False or "size" in tags and field not in {"memory", "disk", "swap"}:
        return ""
    if tags & {"timeunit", "elapsed", "duration", "unit"} and field not in {"time", "boot"}:
        return ""
    if tags & {"file", "fits"} and field != "disk":
        return ""
    if "file" in tags and not {"value", "fits"} <= tags:
        return ""
    if names & {"名称", "型号"} and field != "chip":
        return ""
    if field in {"pressure", "external_display"} and names & {"哪个", "什么", "型号", "时间", "使用", "装"}:
        return ""
    if field == "wifi":
        # 只允许已连接这一状态。网络身份、选哪一个、请连接等不在本机读数授权内。
        if names & {"连", "哪个", "什么", "哪款", "哪一款", "几个", "多少"}:
            return ""
        if not names & {"连着", "连着没", "连接着", "连上了", "已连接", "连没连"}:
            return ""
    rate = "rate" in tags or "百分之" in bound
    free = "free" in tags or bool(names & {"还有", "空闲率", "可用比例", "余量比例"})
    used = "used" in tags or bool(names & {"已用比例", "使用率", "占用率"})
    total = bool(names & {"总量", "总容量", "总大小", "总空间"}) or (
        "total" in tags or bool(names & {"容量", "多大", "大小"})) and not free
    if rate and ("size" in tags or field not in {"cpu", "battery", "disk", "memory", "volume", "battery_health"}):
        return ""
    if field not in {"cpu", "battery", "disk", "memory", "swap"} and (free or used):
        return ""
    if field == "disk":
        if free and rate and names & {"占", "占了"} and not names & {"使用率", "已用", "用了"}:
            used = False
        if sum(key in {"system_disk", "disk"} for key in keys) > 1 or free and used:
            return ""
        volume = "系统盘" if names & {"启动盘", "系统盘", "启动数据卷", "系统数据卷"} else "数据盘"
        if bound and not rate:
            if not free and "fits" not in tags or used:
                return ""
            if "fits" in tags and bound.startswith("是否达到"):
                return volume + "放得下" + bound.removeprefix("是否达到") + "的文件吗"
            return volume + "可用空间" + bound
        if rate:
            return volume + ("可用比例" if free else "已用比例") + bound
        if total and not used:
            return volume + ("总容量及可用空间" if free else "总容量")
        if free or used or "space" in tags:
            return volume + ("已用空间" if used else "可用空间")
        return ""
    if field == "cpu":
        if free and "占" in names and not names & {"使用率", "占用率", "忙碌", "忙", "已用"}:
            used = False
        if not (used or free or rate or tags & {"busy", "state"} or names & {"多少", "多高", "怎么样", "如何"}):
            return ""
        if free and used:
            return "CPU占用率和空闲率" if not bound else ""
        return "CPU" + ("空闲率" if free else "占用率") + bound
    if field == "memory":
        if free and (rate or used):
            return ""
        if bound and not rate:
            if used:
                return "内存已用量" + bound
            return "可用内存" + bound if free and not names & {"空闲", "空着", "还空着"} else ""
        if rate:
            return "内存占用率" + bound
        if used:
            return "内存占用情况" if names & {"情况", "分别", "各"} else "内存已用量"
        if free:
            return "空闲内存" if names & {"空闲", "空着", "还空着"} else "可用内存"
        return "内存总量" if total else ""
    if field == "boot":
        if names & {"要", "需要"} or names & {"能否", "能不能", "可以"} and "ask" not in tags:
            return ""
        if set(keys[:keys.index("boot")]) & {"duration", "timeunit"} and not names & {"没重启", "没有重启"}:
            return ""
        if bound:
            return "开机" + bound
        if {"几天", "几小时"} <= names or "duration" in tags:
            return "开机多久"
        for unit in ("天", "小时", "分钟"):
            if unit in names or "几" + unit in names:
                return "开机到现在有多少" + unit
        return "上次开机时间" if tags & {"time", "clock", "calendar", "elapsed"} else ""
    if field == "time":
        date = "年月日" if "年月日" in names else "日期" if names & {"几月几号", "几号", "日期", "日历", "几月几日"} else ""
        if not date and names & {"周几", "星期几", "礼拜几"}:
            date = "星期几"
        second = "second" in tags or bool(names & {"几秒", "秒", "精确到秒"})
        clock = "时间" if not date or "clock" in tags or "几分" in names or second else ""
        return date + clock + ("精确到秒" if second else "")
    if field == "battery":
        power = bool(names & {"供电", "充电器", "适配器", "插着电", "电池供电", "外接电源", "电源", "外部电源", "吃电池的电",
                              "接着电源", "插着电源", "连着电源", "接上电源了"})
        charging = bool(names & {"在充电", "充电", "充电中", "充上电", "正在充电", "充着电"})
        if (power and charging and not {"还是", "电池供电"} <= names) or bound and (power or charging):
            return ""
        return "接着电源吗" if power else "正在充电吗" if charging else "电量" + bound
    if field == "cpu_cores":
        modes = [tag for tag in ("逻辑", "物理") if any(str(n).startswith(tag) for n in names)]
        return "处理器" + "".join(modes) + "核心数" if len(modes) <= 1 else ""
    return _FIXED.get(field, "")


def _scope(tokens):
    """同一字段只读一次，两项必须明确并列或各自成问。共享谓语只准用在 CPU 与内存上。"""
    if not tokens:
        return ()
    keys, words = zip(*tokens)
    if words[-2:] == ("上", "的"):
        return _scope(tokens[:-2])
    if "host" not in keys or words[-1] in {"我想知道", "想知道", "我想问问", "请问", "问", "说", "查", "读", "念", "看",
                                          "的", "是", "把", "在", "是否", "是不是", "有没有", "有没", "分别", "报到"}:
        return ()
    if keys[-1] in {"join", "since", "article", "polite"} and words[-1] != "给我":
        return ()
    if "units" in keys:
        cut = keys.index("units")
        if keys[cut + 1:] not in {("size",), ("size", "tail")}:
            return ()
        base = _scope(tokens[:cut])
        if {f for f, _ in base} != {"memory", "disk"} or not all(q in {
                "空闲内存", "可用内存", "数据盘可用空间", "系统盘可用空间"} for _, q in base):
            return ()
        return base[0], (base[1][0], base[1][1] + "单位用" + words[cut + 1].upper())
    heads = []
    for pos, (name, word) in enumerate(tokens):
        if name in {"charge", "supply"}:
            name = "battery"
        if word == "开着" and set(keys) & {"bluetooth", "wifi", "muted"}:
            continue
        if name == "cpu" and set(words) & {"型号", "名称"}:
            name = "chip"
        if name == "system_disk":
            name = "disk"
        if name in {"weekday", "second", "calendar", "clock", "thishour", "instant"}:
            name = "time"
        if name not in _FACETS:
            continue
        if name == "time" and "boot" in keys:
            name = "boot"
        if name == "cpu" and "cpu_cores" in keys:
            name = "cpu_cores"
        if name == "battery" and "battery_cycles" in keys:
            name = "battery_cycles"
        if not heads or heads[-1][0] != name:
            heads.append((name, pos))
    if len(heads) == 1:
        field = heads[0][0]
        return ((field, _metric(tokens, field)),) if "compare" not in keys else ()
    if len(heads) != 2:
        return ()
    (first, i), (second, j) = heads
    if first == second or keys.count("value") > 1:
        return ()
    if "compare" in keys:
        if ({first, second} != {"cpu", "memory"} or not ({"哪个", "哪一个"} & set(words) or "比" in words[i + 1:j])
                or "rate" not in keys or set(keys) & {"value", "free", "total", "size"} or "空闲率" in words):
            return ()
        labels = {"cpu": "CPU占用率", "memory": "内存占用率"}
        return ((first, labels[first]), (second, labels[second] + "哪个高"))
    if "join" in keys[i + 1:j]:
        cut = keys.index("join", i + 1, j)
        left, right = tokens[:cut], tokens[cut + 1:]
    else:
        # ASR 不一定保留两问之间的逗号，必须分别有明确疑问或查数动词。
        cut = j
        left, right = tokens[:cut], tokens[cut:]
        if any(not any(isinstance(w, str) and _ASK.search(w) for _, w in part) for part in (left, right)):
            return ()
    if {first, second} == {"cpu", "memory"} and not set(keys[:cut]) & {"free", "used", "total", "rate", "size", "state"}:
        left += tuple(t for t in right if t[0] not in _FACETS)
    return ((first, _metric(left, first)), (second, _metric(right, second)))


def _spoken(text):
    """复用完整请求的守卫和口径。对表缘由只能附在问钟的句子中，不得提升为其他权限。"""
    key, clock = terms.surface(text)
    key = _deferred_file(key)
    if not key:
        return ()
    guard = (key.replace("那部分", "这部分").replace("给我说", "给我讲").replace("跟我说", "跟我讲")
             .replace("识别出", "检测到").replace("系统时钟", "本机时钟").replace("这台本", "本机").replace("这部本", "本机"))
    if guard.endswith("不"):
        # 句末紧邻问法的“不”可以是语气词。“查一下，不”这种停顿不能视作授权。
        if re.search(r"[，,。；;、！？?!]\s*不\s*[。！？?!]*\s*$", text):
            return ()
        guard = guard[:-1] + "吗"
    if not _clean(guard):
        return ()
    tokens = terms.tokenize(key, _LEX, _TERM, _MOMENT, _moment)
    if not tokens:
        return ()
    spec = _scope(terms.bind(key, tokens, _ASK))
    if (clock or not any(t.kind == "host" for t in tokens)) and not all(f == "time" for f, _ in spec):
        return ()
    return spec


def _signed(spec):
    """逐个复核规范词元和读数清单，任何口径改变都作废。"""
    if not spec or not all(q for _, q in spec):
        return None
    canonical = "查一下本机" + "和".join(q for _, q in spec)
    fields = tuple("time" if f == "timezone" else f for f, _ in spec)
    if _scope(_tokens(canonical.lower())) == spec and read_fields(canonical) == fields:
        return canonical, fields
    return None


def _single_request(text):
    """复用已有完整读数和封闭口语问法。明确给出单位、身份或阈值时保留限定。"""
    direct = _signed(_scope(_request(_clean(text)))) or _signed(_spoken(text))
    request = phrase(text)
    # 同一字段的限定不能丢失。内置硬盘与逻辑卷、系统健康状态与最大容量分别取证。
    from .phone_quantity import detail_field
    if direct and not (request and direct[1] == (request[0],) and
                       (request[1] in {"查一下本机内置硬盘总容量", "查一下本机电池健康状态正常吗"}
                        or detail_field(request[1].removeprefix("查一下本机")) or "总容量按" in request[1]
                        or "次数是否达到" in request[1])):
        return direct
    # 口语的现场背景只负责限定同类问题。原有整句验证器须独立认出完全相同的只读字段。
    if request:
        field, question = request
        if read_fields(question) == (field,):
            return question, (field,)
    return None


_COORDINATE = re.compile(r"、|和|以?及|与|顺便(?:再)?(?:查|报|说|确认|看|读)?(?:一?下)?|"
                         r"(?<=[吗没呢呀啊])[?,。](?!顺便|还有)|还有(?=内存|cpu|系统|电池|低电量|蓝牙|wifi|无线|硬盘|磁盘|启动盘)")
_ATTRIBUTE = re.compile(
    r"^(?:现在|当前|目前)?(?:本机|内存|物理内存|交换|swap|cpu|芯片|处理器|系统|macos|蓝牙|wi-?fi|无线|"
    r"低电量|电池|电量|内屏|内置|内建|外接|外置|默认|输出音量|音量|静音|启动盘|数据盘|硬盘|磁盘|"
    r"时钟|日期|时间|时区|开机|屏幕亮度)")


def _coordinated(text):
    """两个不同指标可共用同一个本机主语，不共享阈值、单位、条件或进程读取许可。"""
    key = unicodedata.normalize("NFKC", text).casefold()
    if re.search(r"[\x00-\x1f\x7f]", key) or _SCOPE_RISK.search(key) or _UNDIRECTED.search(key):
        return None
    chunks = _COORDINATE.split(key)
    if len(chunks) != 2 or not all(chunks) or not _HOST_NAME.search(chunks[0]):
        return None
    if shared := shared_phrase(key):
        left, right = shared
    else:
        first, second = (part.strip(" ,") for part in chunks)
        if not _ATTRIBUTE.match(second) or not re.search(r"查|报|看|核实|读|念|确认|告诉我|几|多少|哪|什么|是否|吗|没有", key):
            return None
        left = _single_request(first) or _single_request("查一下" + first)
        right = _single_request(second) or _single_request("查一下本机" + second)
    if not left or not right or len(left[1]) != 1 or len(right[1]) != 1:
        return None
    fields = left[1] + right[1]
    if fields[0] == fields[1] or PROCESS_FIELDS.intersection(fields):
        return None
    question = left[0] + "和" + right[0]
    if read_fields(question) == fields and tuple(reading_clauses(question)) == fields:
        return question, fields
    return None


def current_reading(text, proposal=None) -> tuple[str, tuple[str, ...]] | None:
    """完整原句优先，模型只可提示原话，指标、顺序、口径和数值均由读数器复核。"""
    if not isinstance(text, str) or not 4 <= len(text) <= 100:
        return None
    if proposal is not None and getattr(proposal, "source", None) != text:
        return None
    return _single_request(text) or _coordinated(text)
