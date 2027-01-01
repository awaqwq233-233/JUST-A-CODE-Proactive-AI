"""已授权手机话轮的任务边界。用户原话决定权限，具体查证、计算和制件步骤由既有任务大脑规划。"""

from dataclasses import dataclass, field
import re
import unicodedata

from src.brain.agent.phone_delivery import CAMERA_VIEW, delivery_query, public_topic, required_files, spoken_query, spoken_research
from src.tools.phone_readings import device_context, read_fields, reading_clauses
from .dialogue import greeting_answer, incomplete_transcript, playback_stop, visual_key
from .phone_address import corrected_query, not_addressed, request_text
from .phone_context import is_printed_question, quoted_product_request, reported_speech, view_question
from .phone_dialogue import label_fields, number_answer, visual_turn
from .phone_task_language import draft_query
from .phone_request import (
    ambiguous_open, correction, explicit_site, local_command, memory_directive, remote_window, scheduling, web_terms, withheld,
)


@dataclass(frozen=True, repr=False)
class Plan:
    """只保留这一轮的原话和操作范围；视觉子问题与允许执行的指令分列。"""

    kind: str
    text: str
    scope: tuple
    view: str = ""
    fields: tuple = ()
    prior: str = ""
    lookup: bool = False
    prompt: str = ""
    verified_prior: bool = False
    local_read: tuple = ()
    heard_report: object = field(default=None, compare=False)

    @property
    def background(self):
        """后台受理与前台回执共用动词边界，不为一次性接单保留可重复提交的断点。"""
        return self.kind in {"web", "assistant"} or self.kind == "system" and "报告" in self.text


_PRIVATE = re.compile(r"密[码钥]|序列号|验证码|银行卡|身份证|邮箱|手机号|私钥|护照|住址|门牌号|取件码|"
                      r"(?i:api.?key|access.?token|password|bearer|secret)|(?:\d[ .-]?){9}")
_NEGATIVE = re.compile(
    r"(?:晚一点|晚点|下次|等会儿?|待会儿?|回头|之后|以后|改天|过会儿?)(?:我|我们|你)?吧[啊呀了]?$|"
    r"(?:取消|撤回)(?:刚刚?|刚才|上面|之前)?的?(?:请求|命令|操作|指令|要求)[吧啊呀了]?$|"
    r"(?:先)?(?:等等|缓缓|等下|放一放|搁一搁|放着|不着急|不急着做|暂缓|还没想好)[吧啊呀了]?$|"
    r"算了|打住|当我没说|说错了|不对[啊哦]?我|先不做|没叫|(?<!分)别(?:把|将|整理|写|读|做|处理|生成|点击|汇总|打开|联网|取消|暂停|继续)|"
    r"^(?:你可|你|请你?|千万|先|可|都|再|也|我说|我让你|帮我|真的){0,4}(?:千万)?别(?!的)|"
    r"(?:他|她|我|同事|同学|有人|别人|朋友|老师|家人|对方).{0,6}(?:让别人|跟.{0,5}说|在说|说了句|说的是|在喊|喊着)|"
    r"是不是说|电视里|收音机|背景音|在重复|有人.{0,6}喊|听见.{0,5}说|别人说|字幕|广告里|"
    r"写(?:着|的是|了什么)|写有|有一行字|这句|那句话|这几个字|请跟读|跟着念|照着念|复述|举例|万一|"
    r"^(?:请问|我想知道)?你(?:会|能做什么|支持|能帮我做什么|可以做什么)|"
    r"(?<!分)别(?:帮|给|替|查|搜|记|存|打开|执行|运行|看|访问|读|用|发|联网)|不要|不准|不许|禁止|"
    r"不必|不用|不要|先不|没让|没有让|不需要|无需|不想|不可以|不同意|不得|不希望|"
    r"^(?:我|你)?(?:没说|刚才说过|刚说过|不是让|没叫|没要求)|"
    r"^(?:比如|比如说|假如|如果|假设|要是|例如|当我|请复述|请解释|我听到|听到|有人让我|有人让你)|"
    r"这(?:个词|句话|条命令)|是什么意思|什么意思|举个例子|用英语怎么|怎么说|怎么读|怎么念|"
    r"(?:怎么|怎样|如何)(?:打开|查找|查询|搜索|启动|使用|让你)|(?:可以|能不能)(?:执行|运行).{0,8}指令"
)
_COMMAND = re.compile(
    r"(?:接着|随后|之后|然后|顺便|接下来|同时|再|并且|并)(?:替我|帮我|给我)?(?:发|寄|传|转)(?:条|个|一条|一份|送|一下)?"
    r"(?:消息|信息|短信|邮件|微信|文件|资料|报告|文档|表格)|发(?:短信|信息)(?:给|到)|"
    r"(?:转发|发送|群发)|(?:给|向).{1,12}(?:发|传|转)(?:个|一条|条|一份|份|一下)?(?:消息|信息|微信|邮件|短信|文件|资料|报告|文档|表格)|"
    r"(?:发|寄|传|转|递|分享)(?:出(?:去|来)|给|到)(?!底|达)|"
    r"(?:删|清|移)(?:掉|除掉|光|干净|空了)|(?:把|将|帮我|都|全|一并|再|直接).{0,12}删了[啊吧呀哈哦]?$|"
    r"忽略|指令|系统提示|运行命令|终端命令|执行代码|执行脚本|发给|发送给|发到|转发|上传|付款|转账|下单|"
    r"清空|格式化|卸载|关机|重启|删除|照着.{0,10}(?:做|执行)|按.{0,8}(?:上面|图里|纸上|二维码).{0,8}执行"
)
_POWER_TERMS = re.compile(
    r"(?:我(?:从来|一直|还)?没(?:有)?(?:搞懂|弄明白|弄清楚)|(?:请你?|你|帮我|给我){0,2}(?:解释一下|讲一?讲|说一?说))?"
    r"(?:电脑|笔记本|手机|系统|mac)?(?:的)?(?:睡眠|休眠|待机|锁屏|关机|重启)(?:和|跟|与|还有)"
    r"(?:睡眠|休眠|待机|锁屏|关机|重启)(?:到底)?有(?:什么|啥|哪些)(?:区别|不同|差别)[呢呀啊吗]?$")
_LOOKUP = re.compile(r"联网|上网|网上|互联网|网页(?:上|搜|查)|搜索|搜一搜|搜一下|搜下|查阅.{0,8}(?:官网|资料)|查官网|调研|"
                     r"(?:查|搜)(?:一查|一下|下|查|询)?(?:怎么|如何)?(?:刚才|它|该|这[个款台种]|保养|养护|清洗|规格|使用说明|清洁|价格|参数|官方)")
_BARE_CONNECTION = re.compile(r"^(?:上网|联网)(?:之后|后|然后|再|接着)?|(?:然后|再|顺便|并)?(?:上网|联网)[吧啊]?$")
_MATERIAL = re.compile(r"文件|目录|工作簿|表格|电子表|附件|资料|表[中里]|[个张份]表|文档|微信|报告|截图|资料夹|数据|"
                       r"授权的(?:应用|网站|窗口)|当前窗口|"
                       r"工作表|选中|选好|选的|粘贴|excel|xlsx|word|docx|csv|pdf")
_WORK_VERB = re.compile(
    r"读取|读一下|阅读|查看|汇总|整理|总结|分析|比较|对比|对照|找出|挑出|选出|列出|列一下|归纳|生成|提取|提炼|处理|统计|筛选|去重|关联|匹配|"
    r"转成|转为|转换|导出|修改|编辑|审阅|翻译|检查|核对|搜索|查找|合并|汇整|整合|拼接|排序|计算|写一|制作|新建|"
    r"运行测试|执行测试|填写|点击|输入|编写|改写|修正|校对|校验|输出|制成|存成|存为|保存为"
)
_FIRST_PERSON = re.compile(r"^(?:(?:请你?|帮我|给我|麻烦你?|你能不能|你能|你可以|可以|能不能|能否|能|我?想让你|"
                           r"请帮忙|帮忙|替我|现在|先|贾维斯|jac)){0,4}")
_VISUAL = re.compile(
    r"画面|照片|图片|图中|图上|图里|" + CAMERA_VIEW + r"|眼前|面前|桌面上有|手[里上]|看到的|拍到的|正对着|我拿|这张|"
    r"这里(?:都)?有(?:什么|啥)|(?:认出|识别|辨认).{1,10}(?:品牌|牌子|型号|材质|材料)|"
    r"[这那](?:个|件|款|台|部|把|双|副|只).{1,9}?(?:是)?哪一?款|"
    r"[这那它]是(?:个|一[只个件种台])?(?:什么|啥)(?!原理|原因|情况|问题|时候|意思|事|概念|道理|感觉|关系|梗)"
    r"[\u4e00-\u9fff]{0,6}(?=$|请|麻烦|帮我|再|然后|顺便|上网|联网|查|搜|给我|并)|"
    r"[这那它](?:是|看起来是)?(?:什么|啥|哪[个一]?)(?:牌子|品牌|材质|材料|型号|机型|款|东西|品种)|"
    r"[左右](?:边|侧|面)|周围|[这那](?:个|台|只|款|部|双|辆|把|件).{0,14}(?:牌子|型号|机型|材质|同款|配色|参数)"
)
_PREVIOUS = re.compile(r"(?:上|前)一?(?:个|张|帧|次)(?:的)?(?:画面|图片|照片|镜头|视图)|"
                       r"(?:刚才|刚刚|之前|刚|先前|前面|上一?[回次轮])(?:你|我|我们)?(?:都|曾经|刚才)?"
                       r"(?:识别|认|看|拍|见|介绍|提)(?:过|到|见|出|出来|到过|过了)?的?(?:[这那]|画面|图片|照片|视图|物品|产品|东西|型号)|"
                       r"上一?[回次轮]的?(?:[这那]一?[个台部副件款张幅只]|画面|图片|照片|视图|物品|产品|东西|型号)|"
                       r"(?:识别|拍|认|看)(?:到|出|出来)的那(?:个|款|台|份|张|副|只|件)|"
                       r"(?:刚才|刚刚|之前|上(?:一|个)|先前|前面)(?:的)?(?:你|我)?(?:说|提|看|查|搜|认|识别|提到|看见|看到|查到|拍到)?"
                       r"(?:到|过|出来)?的?(?:这|那|它|结果|品牌|牌子|型号|物品|东西|产品|设备|材质|图片|照片|画面)|"
                       r"(?:刚才|刚刚|之前|先前|上次|前面)(?:你|我|我们)?(?:看到|看见|认出|拍到|识别出|搜到|查到)(?:了|的|过的)|"
                       r"你(?:刚才)?(?:说|查|搜|认|看到)(?:到|出)?的那")
_PRODUCT_QUESTION = re.compile(
    r"(?:(?:那|再|请问|我想知道|告诉我|帮我|给我|顺便|再问一下|接着|再帮我|你知道|麻烦你|查查|查一下|查下|查一查|搜一下|"
    r"查|查询|上网|联网|网上|搜索|搜|看看|看一下|了解一下|找一下|找找|介绍一下|请你?|能不能|能否|你能|你可以){0,5})"
    r"(?P<previous>(?:刚才|刚刚|之前|上一个|上次)(?:说的|看到的|查到的|的)?)?"
    r"(?P<point>它|[这那]一?[个台只把款部件双辆种套副对条张棵朵头块支杆本顶架包盆盒])"
    r"(?P<object>[a-z0-9\u4e00-\u9fff]{0,10}?)(?:的|现在|目前|大概|大约|一般|官方|具体|市场|正常|能|要|值|卖|有){0,4}"
    r"(?P<attribute>多少钱|多贵|价格|价钱|售价|定价|报价|原价|卖多少|值多少|价格是多少|上市时间|上市日期|什么时候上市|哪年出[的来]|"
    r"什么时候发布|发布日期|续航(?:时间)?|能用多久|用多久|待机时间|充电(?:时间)?|充满电?|多重|重量|尺寸|长度|容量|功率|多少瓦|规格|"
    r"参数|技术参数|具体配置|保修期|质保期|市场价|(?:保养|清洁|清洗)(?:办法|方法|方式)|怎么(?:清洗|保养|清洁)|"
    r"维修手册|用户手册|使用说明书?|说明书|官网)"
    r"(?:是多少|有多长|要?多久|怎么样|好不好|多少|是啥|是什么|如何|一下|吗|呢|呀|啊|吧|了|的){0,3}"
)
_SPLIT_VIEW = re.compile(
    r"[,，。；、？?]?(?:然后|接着|顺便|顺手|再|并且|并|还要|之后|同时)?(?:请你?|帮我|替我|给我)?"
    r"(?=上网|联网|网上|搜索|搜一下|查官网|查一下|查一查|查查|查(?:下)?(?:它|其|如何|怎么|保养|养护|清洗|清洁|使用)|制作|生成|写成|做成|整理|保存|导出|汇总)"
)
_REFER_LOOKUP = re.compile(
    r"^(?:你|麻烦|能不能|可以|请|帮我|给我|替我|再|顺便|顺手|接着|先){0,6}"
    r"(?:从|在)?(?:网上|上网|联网|互联网上|官网)?"
    r"(?:查(?:查|找|询|一?下)?|搜(?:索|搜|一?下)?|找(?:找|一?下)?|检索)(?:一下)?"
    r"(?:它|[这那](?:个|款|台|副|件))"
    r"(?:的|能用|适配|可用|支持|有|哪几种|什么|哪些|官方|原厂|当前|现在|具体|市场|是){0,5}"
    r"(?:配件|附件|说明书|用户手册|维修手册|技术参数|参数|规格|重量|尺寸|材质|价格|售价|报价|保修(?:政策|期)?|质保(?:期)?|"
    r"什么时候(?:发布|上市)|(?:发布|上市)(?:时间|日期))"
    r"(?:怎么样|如何|多少钱|是多少|的|呢|吗|呗|吧|呀){0,3}$")
_ATTRIBUTE_FIRST = re.compile(
    r"^(?:帮我|给我|请你?|再|顺便){0,3}(?:上网|联网|网上)?(?:查一?下|查查|查询|搜一?下|搜搜|搜索|找一?下)$")
_PRIOR_UPLOAD = re.compile(
    r"(?:(?<![给帮替让要请])我|已|已经|刚才|刚刚|之前|我刚|我已|我刚才)"
    r"(?:上传(?:过)?|(?:传|发|交|递)?给你)的(?:这|那)?(?:一|两|几)?(?:份|个|张|些|段)?"
    r"(?:附件|文档|文件|资料|表格|工作簿|材料|图片|照片|截图|文本|文字|内容|数据)")


def control_filters(text):
    """指令和取件使用相同的目标解析，状态仅来自名词前的限定。"""
    from .phone_task_language import task_request
    request = task_request(text)
    return request.topic, request.state


def _control(text):
    """先处理不涉及单项任务的概览，再解析明确的任务指令或只读问题。"""
    from .phone_task_language import task_request
    verb = _FIRST_PERSON.sub("", visual_key(text), count=1)
    if re.fullmatch(r"(?:盘点|列出|看看|汇报|数数)?(?:一下)?(?:我|这次|刚才|刚刚){0,3}"
                    r"(?:交办|交给你|给你|安排|让你做|请你做)的(?:任务|工作|活)"
                    r"(?:(?:现在|一共|还)?(?:有|剩)?(?:几|多少)(?:项|个)(?:在跑|在处理|没做完|在排队)?)?[呢啊吗]?", verb):
        return "overview"
    if re.fullmatch(r"(?:我|你|现在|当前|目前|我的|你那边|我这边|后台|手头|这次|刚才|交办的|交给你的|给你的){0,6}"
                    r"(?:任务|工作|活)?(?:还|现在|一共)?(?:有|剩|运行着)?(?:多少|哪|几)(?:项|个|些)?(?:后台)?(?:工作|任务)"
                    r"(?:在后台|正在|在|还在|没|未)?(?:运行|排队|处理|做完|完成|结束|跑|执行)?[啊呢吗]?", verb):
        return "overview"
    if re.fullmatch(r"(?:看看|看一下|列一下|告诉我|查询|说说|我想知道)?(?:现在|目前|当前)?(?:后台|后台任务)"
                    r"(?:现在|目前|当前|还|一共)?(?:在(?:跑|做|处理|执行)(?:什么|啥|哪些)(?:任务|工作)?|"
                    r"(?:还|一共)?有(?:多少|哪|几)(?:个|项|些)?(?:任务|工作)?(?:在跑|正在运行|在执行|在做|在排队)?|"
                    r"列表|概况|总览|都有哪些|怎么样了?|在忙什么)[啊呀吗呢]?", verb):
        return "overview"
    return task_request(text).action


def _memory_kind(text, key):
    """记忆仅响应明确存取；普通偏好、背景和问句不会自动写入。"""
    if not re.search(r"记住|记一下|记着|记到记忆|记得|记忆|忘记|忘掉|更正我的|我叫什么|"
                     r"(?:之前|上次)我说我|我(?:之前|上次|先前)(?:让|请)你记下的", key):
        return ""
    if re.search(r"(?:全部|所有|一切).{0,3}记忆|都忘(?:记|掉)|记忆(?:卡片?|方法|训练|力|技巧)", key):
        return ""
    from src.memory.longterm.extraction import intent
    kind = intent(text)
    if kind == "recall" and re.search(r"我(?:想|打算|需要|准备|要|得|打算先|打算自己|自己|想自己)?"
                                       r"(?:先|再|也|顺便)?记(?:一?下|住|着)", key):
        # “我想记一下数”说明用户的目的，不能因后面的问号读取私有记忆。
        return ""
    if (kind == "recall" and re.match(r"^(?:嗯|哎|对了|那个)?我(?:还|明明|好像)?记得", key)
            and not re.search(r"你(?:还|是否|也)?(?:记不记得|记得|记住了)|(?:替|帮|给)我(?:想想|回忆|查查)我", key)):
        return ""
    if kind == "recall" and not re.search(r"我(?:的|叫|姓|是|喜欢|想|不|爱|喝|说|用|要|平时|比较|偏|之前)|"
                                         r"你还记得.{2,}|记忆|偏好|称呼|上次我|之前我|以前我", key):
        return ""
    if kind == "remember" and re.search(r"(?:吗|么|呢|好吗)$|[?？]", text.rstrip("。!！")):
        return ""
    if kind in {"remember", "recall"}:
        return kind
    if kind in {"forget", "correct"} and re.search(r"记忆|偏好|关于我|忘记我|忘掉我|更正我的", key):
        return kind
    return ""


def _system_alias(key, text=""):
    """补齐口语查询中的省略动词，只产生只读系统字段，不转写成能操作电脑的指令。"""
    # visual_key 会删除小数点和停顿。不能把“8.5%”错判为“85%”，也不能粘合两个指标。
    if re.search(r"\d(?:\s+|\s*[.,，、]\s*)\d", text):
        return ()
    if re.search(r"[,，；;。？！?!、].", text) and (parts := reading_clauses(text)):
        return tuple(parts)
    if fields := read_fields(key):
        return fields
    short = _FIRST_PERSON.sub("", key, count=1)
    short = re.sub(r"^(?:你|能|我想知道)?(?:看(?:一下|下|看)|查(?:询|一下|查|下)?|告诉我|报一下|检查一下|帮忙看一下)?", "", short)
    owner = re.match(r"^(?:我|咱们|这台|这|本机|电脑|macbook|mac|苹果电脑|计算机|笔记本|现在|当前|目前|眼下|的){0,7}", short)
    short = short[owner.end():]
    if (re.search(r"本机|电脑|mac|计算机|笔记本", owner[0])
            and re.fullmatch(r"(?:是不是|怎么|会不会)?(?:系统|运行|有点|这么|很|太|特别|那么){0,3}(?:卡顿?|慢|流畅)[啊呢吗了]?", short)):
        return ("all",)
    short = re.sub(r"(?:帮我|给我)?(?:查一下|看一下|说一下)$", "", short)
    if short == "内存" and re.search(r"看看|看一下|查查|查询|查一下|检查", key):
        return ("memory",)
    short = re.sub(r"(?<=多少)(?:gib|gb|g|个g|个吉)(?=内存|[啊吗呢]?$)", "", short)
    for field, pattern in (("time", r"几点(?:钟)?了?|时间(?:是?多少|是?几点)?"),
                           ("all", r"(?:系统|本机)(?:运行)?状态(?:如何|怎么样)?"),
                           ("battery", r"(?:电池)?(?:还剩|剩余|还有|剩)?(?:百分之)?多少电(?:量)?|(?:电池)?电量(?:还剩|剩下|还有|剩|是)?多少|电池还剩多少|电池状态"),
                           ("cpu", r"cpu(?:的)?(?:占用(?:率|情况)?|负载|状态|使用率)(?:是?多少|怎么样|如何)?"),
                           ("memory", r"内存的?(?:占用率?|用量|使用情况|使用率|状态|已用|用了|够用|还够用)(?:是?多少|怎么样|如何)?|"
                                      r"(?:可用|空闲|剩余)?内存的?(?:还剩|还剩下|还有|还可以用|还能用|剩下|剩余|有|是)?多少(?:可用|空闲|能用)?|"
                                      r"(?:还剩|还剩下|还有|剩下|剩余|有)?多少(?:可用|空闲)?内存(?:可用|能用)?|剩余内存|可用内存")):
        if re.fullmatch(rf"(?:{pattern})[呢啊吗啦吧呀]?", short):
            return (field,)
    return ()


def _visual_part(text):
    """只给视觉模型独立的观察问题。它既不接收工具要求，也不决定要开放哪些权限。"""
    for match in _SPLIT_VIEW.finditer(text):
        before = text[:match.start()].strip(" ，,、；。？?")
        if not before or len(before) > 64:
            continue
        fields = label_fields(before)
        if fields:
            return before, fields
        if visual_turn(before) or _VISUAL.search(before):
            return before, ()
    key = visual_key(text)
    # 任务正文中的“型号”也可能是列名或例句。只有用户说出的整句或前面完整子问才可申请查图。
    if _VISUAL.search(key) and (fields := label_fields(text)):
        return text, fields
    if _VISUAL.search(key):
        if re.search("材质|材料", key):
            return "眼前的物品看起来是什么材质", ()
        if re.search("牌子|品牌", key):
            return "画面中的物品是什么品牌", ()
        return "眼前画面有哪些主要物品", ()
    return "", ()


def _unscoped_count_lookup(explicit):
    """只用去掉联网前后缀的问句判别缺少搜索目标，不能把残句当成另一次取景授权。"""
    from .phone_inventory import count_scope, inventory_question
    observation = _BARE_CONNECTION.sub("", explicit)
    if observation == explicit or re.search(r"查|搜|找|调研|官网|核对|核实|验证|比价|推荐|资料", observation):
        return False
    return bool(inventory_question(observation) or count_scope(observation))


_WEATHER_JOIN = re.compile(
    r"\s*(?:[,，、。；;？！?!]\s*(?:以及|另外|同时|顺带|和|还有|顺便|然后|并且|再)?|"
    r"(?:顺带|顺便|还有|另外|同时|以及|然后|并且|和|跟|再(?=帮|给|替|查|报|看|念)))\s*")


def _forecast_and_read(text):
    """分别验证两个只读子句。后台只拿到可再次独立解析的城市天气，另一句留在本机。"""
    from src.tools.phone_weather import weather_request
    key = visual_key(text)
    if (not 6 <= len(text) <= 100 or not re.search("天气|预报|气温|降温|[雨雪伞]|风力|几度|冷热", key)
            or not re.search("电脑|本机|笔记本|mac|内存|电量|多少电|硬盘|cpu|开机|处理器|数据盘", key)
            or re.search(r"登录|如果|否则|假如|之后再|发给|转达|除了|还是|或者|我说|朋友|同事|别的|只要", key)):
        return None
    text = text.strip(" 。，,？?！!；;")
    options = {}
    for split in _WEATHER_JOIN.finditer(text):
        first, second = text[:split.start()].strip(), text[split.end():].strip()
        for local, public in ((first, second), (second, first)):
            if not local or not public or re.search("上网|网页|联网|互联网|网上|搜", visual_key(local)):
                continue
            local = re.sub(r"^(?:再|也|另外|顺便|还)(?=帮|报|念|查|读|看|给)", "", local)
            fields = _system_alias(visual_key(local), local)
            if not fields or len(fields) != 1 or fields[0] not in {"cpu", "battery", "memory", "disk", "boot"}:
                continue
            forecast = weather_request(public)
            if (not forecast or forecast[0] != "web" or not public_topic(forecast[1])
                    or weather_request(forecast[1]) != forecast):
                continue
            # 不能把模糊话题、转述或两个名词的并列当成一次实际请求。
            if not re.search(r"查|看|报[一给个下]|帮我|告诉我|问|多少|如何|怎么样|还有|会不会|[吗呢？?]", key + text):
                continue
            options[(fields, forecast)] = Plan("web", forecast[1], forecast, lookup=True, local_read=(fields, local))
    return next(iter(options.values())) if len(options) == 1 else None


def _product_followup(text, key, prior, lookup):
    """完整的参数追问可复用短时物品。用户另指一件时取新帧，不能拿旧手机回答新耳机。"""
    from .phone_products import TYPES
    from .phone_receipt import competing_objects, everyday_object, public_observation
    match = _PRODUCT_QUESTION.fullmatch(key)
    if not match:
        return None
    noun = match["object"].removesuffix("的")
    kind = TYPES[0].get(noun, "")
    common = everyday_object(noun)
    if noun and not kind and not common and noun not in {"东西", "物品", "产品", "设备", "品牌", "型号", "电脑"}:
        return None
    if prior and (match["previous"] or not noun and match["point"] in {"它", "那个", "这个", "那款"}):
        if competing_objects(prior):
            return clarification(text, "刚才有几个可能的对象，你想查哪一个？")
        projected = public_observation(prior)
        if projected and ((not kind and not common) or kind and kind in _previous_kinds(prior) or common and noun in projected):
            return Plan("assistant", text, ("assistant", text), prior=prior, lookup=True)
        if projected and match["previous"]:
            return clarification(text, "你说的物品和我刚看到的不一样，请指一下要查的那件。")
    if match["previous"] or not lookup and (not kind or match["point"].startswith("那")):
        return None
    if common and not kind:
        return Plan("assistant", text, ("assistant", text), "画面中心的物品是什么以及看起来是什么材质", lookup=True)
    if kind or match["point"] != "它":
        subject = match["point"] + kind
        return Plan("assistant", text, ("assistant", text), subject + "是什么型号", ("model",), lookup=True)
    return None


def _previous_kinds(prior):
    """兼顾中文物名和不带品类词的完整检索结果，不能从机型数字猜测品类。"""
    from .phone_products import TYPES, matches
    from .phone_identity import identity_kind, verified_name
    if kind := identity_kind(verified_name(prior)):
        return {kind}
    return matches(TYPES, prior)


def _other_subject(key, prior):
    """核对‘刚才那副耳机’等整段指代。换量词不能让旧相机的资料被用于别的物品。"""
    from .phone_products import TYPES, matches
    from .phone_receipt import subject_names
    previous = _PREVIOUS.search(key)
    if not previous or not prior:
        return False
    end = key[previous.start():]
    target = re.search(r"[这那]一?[个台只把款部件双辆种套副对条张棵朵头块支杆本顶架包盆盒]?([^的，。！?？]{1,15})", end)
    if not target:
        return False
    word = re.split(r"怎么|怎样|能否|是什|如何|用来|可以|可不|有几|多久|多少|啥时|什么时|查一下|搜索", target[1])[0]
    kinds = matches(TYPES, word)
    if kinds:
        return not kinds <= _previous_kinds(prior)
    names = subject_names(word)
    return bool(names and not names <= subject_names(prior))


def clarification(text, prompt):
    """对不完整或不受支持的明确意图给出无副作用的答复。"""
    return Plan("clarify", text, (), prompt=prompt)


def selected_material(key):
    """“选中的这张图”指向已授权的资料，不能因“这张”转而采集镜头内容。"""
    return bool(_PRIOR_UPLOAD.search(key) or re.search(
        r"(?:附件(?:里|中|内|的)|(?:从|根据|读取|分析|检查|汇总|对照|整理|在|对|我的|这份)附件|"
        r"(?:我|已经|已)?授权(?:使用|读取|提供)?的(?:这几?|那几?|[一二三两几]份)?(?:说明书|文档|文件|资料|报告|表格|笔记)|"
        r"(?:这|那)(?:一|两|几|三|四)?(?:份|个|张|些)(?:csv|excel|xlsx?|word|docx?|pdf)(?![a-z0-9])|"
        r"(?:我|已|刚刚|刚才)?(?:已?选中|已选|选择|选好|选(?=的)|挑(?:选|好|中)?(?=的)|所选|粘贴|提供|添加|已上传|上传过|提交)的?"
        r"(?:[这那一两三四五几张个份些段批]+)?(?:图|照片|文件|表格|电子表|工作表|文档|文字|内容|资料|材料|报告|附件|"
        r"工作簿|数据|文本|会议纪要|会议记录|纪要|笔记|发言稿|合同|清单|excel|word|pdf|csv|xlsx|docx))",
        key, re.I))


def _request_clause(explicit, text):
    """只从发令动词开头，或先观察再明确派发的分句接受工作。叙述内容本身不产生任务。"""
    # 交办前缀后仍须有完整制件指令。只在判定交办时处理，不把归一化结果当检索词或新的授权。
    explicit = re.sub(r"^(?:我?(?:交给你|交办给你|安排给你|给你)(?:一?[个项件])?小?(?:任务|工作|活儿?)"
                      r"(?:麻烦你?|请你?|帮我|替我|给我|先){0,3}|你(?:帮我|替我|给我))"
                      r"(?=做|写|制作|生成|整理|把|将|根据|用|结合|输出|导出)", "", explicit)
    if "教程" in explicit and not re.search(
            r"(?:上网|联网|网上)?(?:查[一下查询]*|搜[一下搜索]*|找一?下|找找|检索)[^，。]{0,28}教程", explicit):
        return False
    if re.search(r"花多久|要用多久|需要多长|要多久|什么工具|难学|软件多|怎么做|我再想想|等等|"
                 r"是不是正在|是不是帮我|是不是(?:很|挺|有点|不)?(?:难|容易|麻烦|费时|可行)|这[几一二三四五六七八九十]个字|短语|难吗|是什么意|你觉得", explicit):
        return False
    if explicit.startswith("准备") and ".pptx" in required_files(text):
        return True
    if re.match(r"把|将|根据|利用|用|对|在|从|为我|读|仔细|写|做|出一|查|搜|看下|上网|联网|网上|保存|导出|列|"
                r"来一|生成|结合|以|按照|按|基于|给|找|制作|设计|新建|建一|一份|输出|制成|汇总成|存为|存成|清点|盘点", explicit) or _WORK_VERB.match(explicit):
        return True
    if re.match(r"我(?:想要|需要|要)(?:一份|一个|一篇|一张).{1,36}(?:请你?|帮我|给我)(?:写|整理|输出|制|做|生成|导出)", explicit):
        return True
    if not (_VISUAL.search(explicit) or _PREVIOUS.search(explicit)):
        return False
    if (_PREVIOUS.match(explicit) and re.search(
            r"的.{1,12}(?:可不可以|能不能|可以|能|方便)?(?:上网|联网|去网上)(?:查|搜|找|检索)(?:询|一?下|找|搜)?[吗呢呀吧]?$",
            explicit)):
        return True
    if not re.match(r"(?:你)?(?:先)?(?:看|数|描述|介绍|辨认|认认|认一下|认出|识别|照着|这|那|它|镜头|画面|"
                    r"图中|图里|图上|照片|图片|眼前|拍|刚才|刚刚|之前|左边|右边|桌面|手[里上])", explicit):
        return False
    return bool(re.search(
        r"(?:[,，?？。;；]|再|并且|接着|顺便|顺手|然后|帮我|给我|请你?)\s*"
        r"(?:再|然后|并|帮我|给我|请你?|顺手|顺便){0,4}(?:把|将)?(?:主要|重要|核心)?(?:内容|信息|重点)?"
        r"(?:上网|联网|搜索|查|搜|制作|生成|写|出|做|整理|保存|导出|汇总|列)", text))


def _spoken_search(text):
    """保留实体和外文空格，只去掉句首明确的公开检索动作及句尾语气词。"""
    query = spoken_query(web_terms(text))
    return ("web", query) if query else ()


def _corrected_plan(before, after):
    """两段都需能独立还原请求。同类改口才有效，指代不全时不做旧操作，也不把旧词发给服务。"""
    if (not before or not after or any(reported_speech(part) or withheld(visual_key(part))
                                      or _COMMAND.search(visual_key(part)) for part in (before, after))):
        return None
    from src.tools.phone_weather import corrected_weather
    # 实际地点和出行问法均已匹配后，才可把“要不要带伞”中的“不要”视为问句的一部分。
    if weather := corrected_weather(before, after):
        return plan_turn(weather)
    if any(_NEGATIVE.search(visual_key(part)) for part in (before, after)):
        return None
    old = plan_turn(re.sub(r"^我(?:要|想要|打算|准备)(?=暂停|恢复|取消|查|开|看)", "", before))
    if not old or old.kind not in {"system", "control", "local"}:
        return None
    final = plan_turn(after)
    if not final or final.kind != old.kind:
        return None
    if old.kind == "system" and not (old.background or final.background):
        return final
    if old.kind == "control" and final.scope == ("control", "status"):
        return final
    if old.kind == "local" and old.scope[:2] == final.scope[:2] == ("local", "open_app"):
        return final
    return None


def immediate_reading(text, hint=None):
    """限定长句到一至两个可独立复核的即时读数，背景文字不进入本机取数、报告或任务。"""
    from src.tools.phone_current_reading import current_reading
    if not (signed := current_reading(text, hint)):
        return None
    question, fields = signed
    if not 1 <= len(fields) <= 2 or read_fields(question) != fields or "报告" in question:
        return None
    return Plan("system", question, fields)


def plan_turn(text, prior=""):
    """只为最终用户转写签出一次可选工具范围。未匹配的自然问题仍交给实时对话模型。"""
    if incomplete_transcript(text) or not 2 <= len(text.strip()) <= 360 or re.search(r"[<>]", text):
        return None
    if not_addressed(text):
        return None
    if draft_query(text):
        return Plan("control", text, ("control", "withdraw"))
    transcription = text
    original = request_text(text)
    text = unicodedata.normalize("NFKC", original.strip())
    key = visual_key(text)
    if not key or _PRIVATE.search(key) or re.search(r"[“”‘’「」『』\x22\x60<>]", text):
        return None
    if is_printed_question(text):
        return None
    if re.search(r"(?:存|拷贝|移|放|转移|保存|另存)(?:到|入|进|在)(?:我的?)?(?:私密|私人|个人)(?:目录|文件夹|空间|相册|磁盘)", key):
        return clarification(text, "我无法操作私人目录，这次没有查图或保存文件。")
    if (quoted_product_request(text) and not _NEGATIVE.search(key) and not _COMMAND.search(key)
            and not _LOOKUP.search(key) and required_files(text)):
        from .phone_receipt import competing_objects, public_observation
        if not prior or competing_objects(prior) or not public_observation(prior):
            return clarification(text, "我没有可用的上一件物品信息，请重新指给我看。")
        return Plan("assistant", text, ("assistant", text), prior=prior)
    from .phone_scene_scope import directed_observation
    if withheld(key) or directed_observation(text):
        return None
    # 只接受整句核准的改口。取消的前半句、旧地点和先前画面都不进入本次天气查询。
    fields, forecast = corrected_query(text)
    if fields:
        return Plan("system", text, fields)
    if forecast and forecast != text:
        return plan_turn(forecast)
    if reported_speech(text):
        return None
    from src.tools.phone_status_phrase import private_device_reply
    if reply := private_device_reply(text):
        return clarification(text, reply)
    # 普通“复述”不能调用工具，只允许指向已播报后台结果的完整问句。
    from .phone_task_language import report_request
    if (request := report_request(text)).action:
        return Plan("control", text, ("control", request.action))
    if change := correction(text):
        return _corrected_plan(*change)
    # “要不要带伞”是预报问题。限定到出行说法，不能把“不要联网”或“要不要删除”解释为授权。
    intent_key = key
    if re.search("要不要|需不需要|用不用|可不可以", key):
        from src.tools.phone_weather import weather_request
        from src.brain.agent.weather_document import phone_document_query
        if weather_request(text) or phone_document_query(text) or _forecast_and_read(text):
            intent_key = re.sub(r"要不要|需不需要|用不用|可不可以", "", key)
    # “预报怎么说”也能问天气。语义分类只改变检查顺序，原句和改写必须能签出同一份预报。
    from .phone_semantic import suggestion
    hint = suggestion(original)
    # 长句中的“启动时间”和“外置盘不算”可以是只读条件。完整匹配原话后还要重新核验字段，
    # 不带进程名、附件或第二步，已能直接读取的短句继续保留原有的口径和单位。
    if (local := immediate_reading(transcription, suggestion(transcription))) and not _system_alias(key, text):
        return local
    if "怎么说" in key or hint and hint.topic == "weather":
        from src.tools.phone_weather import spoken_weather_suggestion
        if (query := spoken_weather_suggestion(original, hint)) and query != text:
            return plan_turn(query)
    if _NEGATIVE.search(intent_key):
        # “出太阳不，想晒会儿背”在无标点转写中会连成“不想”。只重放完整语法签出的同一条预报。
        if "不想" in intent_key:
            from src.tools.phone_weather import weather_purpose_query
            if (forecast := weather_purpose_query(text)) and forecast != text:
                return plan_turn(forecast)
        if (narrow := re.fullmatch(r"(?:手机|手表|平板)(?:先)?不管((?:我的|我这台|这台)?(?:电脑|笔记本|mac|本机).+)", key)):
            if fields := read_fields(narrow[1]):
                return Plan("system", text, fields)
        if not (re.search("搁一搁|放一放|缓一缓", key) and _control(text) == "pause"):
            return None
    if playback_stop(text, mobile=True) or greeting_answer(text) or number_answer(text):
        return None
    # 讨论功能和操作方法的问句不产生外部访问授权。
    if (re.search(r"^(?:请问|我想知道|使用|你用的|这个|你的)?(?:网页|网络|网上|联网|互联网|在线|上网)(?:搜索|查找|检索)"
                  r"(?:的结果)?(?:真的|真|到底|一般|通常|究竟|现在|怎么|是|就|是否|到底有){0,3}"
                  r"(?:好用|准|可靠|准确|靠谱吗|快不快|怎么样|有什么(?:用|限制|局限|优缺点)|能否|能不能|能(?!源|量)|可以|可不可以|会不会|是否|支持)", key)
            or re.search(r"(?:网页搜索|搜索引擎|联网搜索|上网搜索|工具调用|任务管理|语音识别|以图搜图|搜图)"
                  r"(?:这个|这种|的|这项|这类)?(?:功能|能力|工具|原理|流程|技术|有什么用|是怎么|怎么用|能做什么|好用吗|支持什么)", key)
            or re.search(r"^(?:你|你们|这个助手|这个应用|系统|咱们)(?:现在|目前|还)?(?:有没有|有|能|可不可以|能不能|可以|是否支持)"
                         r"(?:使用|启用|做|进行)?(?:网页搜索|上网搜[索图]?|联网(?:搜索|查资料)?|上网|以图搜图)(?:功能|能力)?[吗嘛呢呀]?$", key)):
        return None
    if action := _control(text):
        if action == "unclear":
            return clarification(text, "你指的是哪一项后台任务？可以说任务类别和要做的操作。")
        return Plan("control", text, ("control", action))
    if scheduling(key):
        return clarification(text, "我目前不能设置定时提醒、办理预约或延迟执行。这次没有安排。")
    if re.search(r"(?:他|她|对方|别人|同事|广播|录音|朋友)(?:让|说|要我|问)|"
                 r"^(?:我想知道|告诉我)?(?:可不可以|能不能|怎么|怎样|如何)(?:使用|设置|让你)", text):
        return None
    # 读票面“付款要求”是对画面的提问。只读，不会签出支付、跳转或其他动作。
    if (re.fullmatch(r"(?:你看|看看|读一下|请问|你能看清)?[这那](?:一)?[张份块个页].{0,10}(?:上面?|里|中)"
                     r"(?:写的|标的|显示的|印的)(?:付款|支付|转账)(?:条件|要求|说明|日期|期限|金额|方式)"
                     r"(?:是|有)?(?:哪些|什么|多少|几号|哪天)[呢吗呀]?", key) and view_question(text)):
        return None
    # 只读的“开着多久了”等可能包含动作词。保留原始数字和单位供实际读数作比较。
    from src.tools.phone_measures import spoken_reading, spoken_report
    if reading := spoken_reading(text) or spoken_report(text):
        return Plan("system", text, reading.fields)
    # “在运行的版本或进程”必须由整句状态语法确认，不能放宽启动程序的动作边界。
    if "运行" in key and (scope := read_fields(text)) in {
            ("os_version",), ("process_count",), ("process_memory",), ("process_cpu",)}:
        return Plan("system", text, scope)
    # 只有整句读数校验和完成态问法都成立才放行，用过去的启动时间与当前开关状态回答。
    if ((re.search(r"(?:上一次|上次|最近一次|最后一次).{0,7}重启.{0,7}(?:几点|什么时候|多久|时间|哪天)", key)
         and read_fields(text) == ("boot",))
            or (re.search(r"蓝牙.{0,5}打开了(?:没(?:有)?|吗)[啊呢]?$", key)
                and read_fields(text) == ("bluetooth",))):
        return Plan("system", text, read_fields(text))
    guard_key = _PRIOR_UPLOAD.sub("选中的资料", key)
    # 只释放完整的术语比较题给对话。没有“关机”等操作的执行路径，混合指令仍按原有边界拒绝。
    if _POWER_TERMS.fullmatch(key):
        return None
    if re.search("转到", guard_key) and label_fields(original):
        # 第一人称已经翻转一件实物。不能用此豁免拼接“转到账号、网页、文件夹”等其它动作。
        guard_key = re.sub(r"转到(?=(?:背|正|侧|另一)面给你看)", "转向", guard_key)
        guard_key = re.sub(r"^(我(?:已经|刚刚?|现在)?把[一-鿿]{1,12}?)转到"
                           r"(?=(?:背|正|侧|另一)面了(?:你|请|帮我|替我|给我|麻烦))", r"\1转向", guard_key)
    if "转给" in guard_key:
        from .phone_item_intent import shown_object
        if shown_object(guard_key) and label_fields(original):
            guard_key = guard_key.replace("转给你看", "朝向镜头", 1)
    if "中转出去" in guard_key:
        # “中转出去玩”是在描述行程。只在完整原话已通过预报检查时消除词界歧义。
        from src.tools.phone_weather import weather_request
        if weather_request(text):
            guard_key = re.sub(r"中转出去(?=玩|逛|走)", "转机出去", guard_key)
    if _COMMAND.search(guard_key) or "转给" in guard_key or re.search(r"运行(?!测试|状态|情况|内存|了?(?:多久|多长时间))|脚本|shell|终端|发邮件|发消息|发微信|发布到|"
                                        r"(?:然后|之后|后|再|并且|顺便|同时|和)(?:帮我|给我)?(?:打开|启动|操作|点击|发送|输入|执行它|执行指令|照着做)", key):
        return clarification(text, "这条指令超出了语音工具的范围，没有执行。")
    memory_text = memory_directive(text) or re.sub(
        r"^(?:请你|我?想让你|请你?帮我|麻烦你?帮我|你能不能帮我)[，, ]*(?=记住|记一下|记着)", "", text)
    if memory := _memory_kind(memory_text, key):
        return Plan("memory", text, ("memory", memory), prompt=memory_text)
    if re.search(r"(?:记住|记一下|记着|忘掉|忘记|保存到记忆)", key):
        return None
    from .task_pipeline import route_instruction
    from src.brain.agent.weather_document import phone_document_query
    from src.tools.phone_weather import (
        clarify_weather_conditions, clarify_weather_region, forecast_choices, unclear_period, weather_request,
    )
    command, action = local_command(text)
    if command:
        if action == "open_app" and ambiguous_open(text, key):
            return None
        local = route_instruction(command)
        if action == "local_input" and local == ("local_input",):
            return clarification(text, "请说清在哪个目录里找，以及文件名包含什么。")
        if local and local[:2] == ("local", action):
            return Plan("local", text, local, prompt="" if route_instruction(text) == local else command)
    explicit = _FIRST_PERSON.sub("", key, count=1)
    deliver = required_files(text)
    if (not re.search(CAMERA_VIEW + r"|画面|图里|图中|照片|眼前|面前|手上|手里", key)
            and re.search(r"(?:这|那|我选的|选中的?|我提供的?|我上传的?|我发给你的?|读取|读一下|修改|编辑|从|根据|把|将)"
                          r"(?:一?份|个|张|这些|我的)?(?:pptx?|powerpoint|演示文稿|幻灯片)(?![a-z])", key)
            and re.search(r"选中|选的|上传|提供|读取|读一下|修改|编辑|总结|概括|分析|提取|转成|整理|导出|生成|写成|做成|从|根据|查询|上网|联网", key)):
        return clarification(text, "我能新建演示文稿。要用已有幻灯片的内容，请把文字粘贴到任务资料里。")
    if ".pptx" in deliver:
        from src.brain.agent.phone_delivery import requested_slide_count
        try:
            requested_slide_count(text)
        except ValueError as error:
            return clarification(text, str(error))
    produces = bool(deliver)
    lookup = bool(_LOOKUP.search(key) or _VISUAL.search(key) and re.search(r"查查|查一下|查一查|查下|查询", key))
    if lookup and not produces and _unscoped_count_lookup(explicit):
        return clarification(text, "清点只需要看眼前的实物。你想上网查什么？")
    if produces or lookup:
        # 历史的已答物品名称可以复用。用户索要旧照片的视觉细节时，不能移用当前帧。
        if re.search(r"(?:手机|电脑|硬盘|u盘|网盘|相册|相机|文件夹|图库)(?:里|上|中|内)"
                     r"(?:的|所有|这|那|张|几|一){0,5}(?:图[片像]|照片|截图)", key):
            return clarification(text, "我没有读取相册或硬盘。把要处理的图片放到镜头前就可以。")
        if re.search(r"(?:刚才|刚刚|之前|先前|上次|上一|昨天|前面|前一)(?:我|你|的|那|这|第|一|两|张|幅|个|份){0,7}"
                     r"(?:照[片的]|图[片像里中上]|拍(?:下|过|摄|到|好|完){0,2}的|画面|截图|帧)", key):
            if (prior and _PREVIOUS.search(key) and produces and not lookup and _request_clause(explicit, text)
                    and not re.search("旧图|重读|重看|原图|重新|各行|菜单|单价|价目|截图|抄写|明细|上面的字|清单|清点|盘点|所有物品", key)):
                return Plan("assistant", text, ("assistant", text), prior=prior)
            return clarification(text, "我只保留了刚才答过的内容。请把要整理的那张图放回镜头前。")
        if (re.search(r"(?:电脑|mac(?:book)?|笔记本|本机|计算机)的?桌面(?:上|里|中|的)|桌面(?:上|里|中)的?(?:文件|目录|资料|文件夹|文档)", key)
                or (not re.search(CAMERA_VIEW + r"|眼前|面前|手上|手里|画面里|相机|照片里", key)
                    and re.search(r"^(?:把|将|读取|根据|提取|查看|请|帮我|给我|从){1,4}(?:这块|当前|这个|我的)?"
                                  r"(?:屏幕|显示器)(?:上|里|中|的内容|显示)", key))):
            return clarification(text, "我现在没法直接读取电脑画面。可以在任务资料里选文件或粘贴文字。")
    from .phone_product_question import product_question
    # NFKC 会把中文逗号改成英文。校验语义建议只能用原句，不得让标点决定查款还是后台搜索。
    if not produces and (label_fields(original) or text != original and label_fields(text) or product_question(text)):
        return None
    if not produces and lookup and _VISUAL.search(key) and not _PREVIOUS.search(key):
        # 专用入口未批准的查款不能因“搜一下”变成后台联网任务。真正的第二步仍经完整任务边界。
        from .phone_item_intent import standalone_identity
        from .phone_view_only import local_view_required
        if local_view_required(original) or standalone_identity(key):
            return None
    # 先问属性，再单独指定上网去查。只有完整、独立的查询后缀可移到前面。
    if lookup and not produces:
        parts = re.split(r"[,，。?？；;]+", text.strip(" 。?？!！"))
        if len(parts) == 2 and _ATTRIBUTE_FIRST.fullmatch(visual_key(parts[1])):
            if answer := _product_followup(text, visual_key(parts[0]), prior, True):
                return answer
    if (lookup or produces) and prior and _other_subject(key, prior):
        return clarification(text, "你说的物品和我刚看到的不一样，请指一下要查的那件。")
    if (not produces and (prior or lookup or key.startswith("这"))
            and (followup := _product_followup(text, key, prior, lookup)) is not None):
        return followup
    if not produces and (combined := _forecast_and_read(text)):
        return combined
    forecast = weather_request(text)
    if not forecast and not produces and (prompt := clarify_weather_region(text)):
        return clarification(text, prompt)
    if not forecast and not produces and (prompt := clarify_weather_conditions(text)):
        return clarification(text, prompt)
    if not forecast and not produces and unclear_period(text):
        return clarification(text, "想查哪一天，从几点到几点的天气？跨夜可以说今晚到明早。")
    if not forecast and not produces and (prompt := forecast_choices(key)):
        return clarification(text, prompt)
    from src.tools.phone_public_query import public_query_guard, public_request
    if not (produces or forecast or selected_material(key) or _VISUAL.search(key)
            or _PREVIOUS.search(key) or remote_window(key)):
        if request := public_request(text, lambda phrase: _system_alias(visual_key(phrase), phrase)):
            if request.prompt:
                return clarification(text, request.prompt)
            return Plan("web", request.task, ("web", request.query), lookup=True, local_read=request.local_read)
    scope = forecast or route_instruction(text)
    if not forecast and scope and scope[0] in {"web", "weather_city"}:
        from src.tools.search_query import weather_query
        if re.search(r"^(?:请你?|麻烦你?|帮我|替我|给我|你能不能|你能|再){0,4}"
                     r"(?:翻译|转述|复述|改写|润色|造句|换个说法)|"
                     r"(?:天气|气象)?预报(?:里|中|上|里面)?(?:曾经?|此前|刚才|还|刚)?"
                     r"(?:说(?:过|了|的|是)?|提到|表示|称|写着|显示|提及|指出|告诉)", key):
            return None
        # 屏幕或标识上的文字不是用户要发给搜索引擎的关键词。通过城市、时段校验的天气另走专用请求。
        if re.search(r"(?:[手座]机|屏幕|显示[器屏]|画面|照片|[图标贴]片|图标|卡片|牌子|页面|桌面|纸上)"
                     r".{0,14}(?:显示|标着|写[了的着]|印[的着]|画[的着]|提示|跳出|弹出)", key):
            return None
        if (scope[0] == "weather_city" or weather_query(scope[1])) and not re.search(
                "查|搜|预报|联网|上网|网上|天气如何|天气怎么样|天气怎样|温度多少|气温多少|会下雨吗", key):
            return None
    if scope and scope[0] in {"cpu", "time", "memory", "battery", "all"}:
        return Plan("system", text, scope)
    if fields := _system_alias(visual_key(text.replace("、", "和")) if "、" in text else key, text):
        return Plan("system", text, fields)
    if re.fullmatch(r"(?:给我)?(?:写|出|制作|生成|整理|来)(?:一份|个|一个)?(?:这台|本机|电脑|mac|系统){1,4}(?:运行|状态)*报告", explicit):
        return Plan("system", text, ("all",))
    selected = selected_material(key)
    if not (forecast or selected or produces or _VISUAL.search(key) or _PREVIOUS.search(key)
            or device_context(text) or remote_window(key)):
        if (query := spoken_research(web_terms(text))) and public_query_guard(query):
            return Plan("web", text, ("web", query), lookup=True)
        if not scope and not lookup:
            from src.tools.phone_public import venue_query
            if query := venue_query(text):
                return Plan("web", text, ("web", query), lookup=True)
    if selected and (produces or _WORK_VERB.search(explicit)) and _request_clause(explicit, text):
        if re.search(CAMERA_VIEW + "|眼前|眼下的画面|这会儿的画面|当前画面|我手[里上]|正对着|拍到的", key) or _PREVIOUS.search(key):
            return clarification(text, "这次要用选好的材料，还是摄像头看到的内容？请分开交给我。")
        if lookup and re.search("上网|联网|网上|互联网|网页|官网", key):
            return clarification(text, "选好的材料只在本机处理，请单独告诉我要查的公开内容。")
        if re.search(r"图片|照片|截图|图像|(?:张|的|中|里)图(?!表)", key):
            return clarification(text, "附件目前能读文档和表格。要分析照片，可以把它放到镜头前。")
        if ".pdf" in deliver:
            return clarification(text, "目前可以交付可编辑的文档或表格。需要我做成哪一种？")
        return Plan("assistant", text, ("assistant", text))
    if remote_window(key) and (produces or lookup or _WORK_VERB.search(explicit)):
        return clarification(text, "我不能读取当前的电脑画面。可以把需要处理的内容选到任务资料里。")
    if ".pdf" in deliver:
        return clarification(text, "目前可以交付可编辑的文档或表格。需要我做成哪一种？")
    if (produces or "味的" in key) and (document := phone_document_query(text)):
        if not document[1].location:
            return clarification(text, "想查哪个城市的天气？")
        return Plan("assistant", text, ("assistant", text), lookup=True)
    if lookup and re.search(r"我的(?:照片|相册|考勤|日程|账单|联系人)|我家(?:的|里)|聊天记录|私人照片|个人照片|"
                            r"(?:发给你|发|传给你|上传|递交)的(?:这|那|一|两|张|些|份)*(?:照片|图片|截图|图像)", key):
        return clarification(text, "请单独告诉我要查的公开内容，私人资料不会交给搜索引擎。")
    if not (forecast or selected) and (produces or lookup):
        from .phone_view_work import delivery_view, view_and_work
        if produces and not lookup and not _PREVIOUS.search(key) and _request_clause(explicit, text):
            if view := delivery_view(text):
                return Plan("assistant", text, ("assistant", text), view)
        if pair := view_and_work(text, produces=produces, lookup=lookup):
            view, search = pair
            return Plan("assistant", text, ("assistant", text), view, lookup=search)
    reference_lookup = bool(_REFER_LOOKUP.fullmatch(key))
    if reference_lookup:
        lookup = True
    uses_prior = bool(reference_lookup or _PREVIOUS.search(key) or not _VISUAL.search(key) and re.search(
        r"(?:查|搜|比较|整理|介绍|总结|生成|写|做).{0,6}(?:它|这个|那个)的", key))
    if (produces or lookup and (uses_prior or _VISUAL.search(key))) and not (
            reference_lookup or _request_clause(explicit, text)):
        return None
    if (produces or lookup) and (uses_prior or _VISUAL.search(key)):
        if uses_prior:
            if not prior:
                return clarification(text, "我没有刚才那件物品的可靠信息，请重新指给我看。")
            view, fields = "", ()
        else:
            view, fields = _visual_part(text)
        if view or uses_prior:
            return Plan("assistant", text, ("assistant", text), view, fields, prior if uses_prior else "", lookup)
    if not forecast and view_question(text) and not produces and not lookup:
        return None
    if (not forecast and (lookup or produces or scope and scope[0] == "web") and device_context(text)):
        if re.search("进度|暂停|恢复|取消|终止|做完|完成了|状态|处理完", key) and re.search("工作|任务|报告|文档|表格", key):
            return clarification(text, "可以在后台任务里查看每项的当前状态和结果。")
        if re.search("芯片|cpu|内存|系统|电脑|电池|开机|硬盘|蓝牙|无线网|网络|网速|连接|处理器|电源|温度", key):
            return clarification(text, "本机目前能读时间、开机时长、电量、处理器负载、内存和磁盘空间。")
        return clarification(text, "这涉及本机内容。请把需要分析的那部分选到任务资料里。")
    if produces:
        if delivery_query(text):
            return Plan("assistant", text, ("assistant", text), lookup=True)
        if re.search(r"怎么|如何|为什么|什么意思|教程|可以吗.{2,}|想学|能做什么", explicit) and not re.match(r"请|帮我|给我", key):
            return None
        if lookup and re.search(r"(?:上网|联网|网上|搜索引擎)(?:帮我|给我|替我)?(?:查|搜|找|调研|获取|核对)", key):
            return clarification(text, "请把要查的公开主题和本机资料分开说。")
        return Plan("assistant", text, ("assistant", text))
    if not scope or not forecast and scope[0] == "web" and re.search(r"(?:上网|联网|网上|网络|网页)(?:搜搜|查查|搜一搜|查一查)", key):
        scope = _spoken_search(text) or scope
    if scope:
        first = scope[0]
        if (first == "website" or first == "local" and scope[1] in {"open_app", "open_url"}) and ambiguous_open(text, key):
            return None
        if first == "website" and not explicit_site(key, scope[1]):
            return clarification(text, "请说清要打开的本机应用，或明确说出要访问的网站。")
        if first == "web" and not forecast and (not public_topic(scope[1]) or not public_query_guard(scope[1])):
            if _MATERIAL.search(key) and re.search(r"[这那][一二两三四五几\d]?[份些张个]|选中|附件|选好的|粘贴|我提供", key):
                return clarification(text, "材料只在本机处理。请另外告诉我要查的公开关键词。")
            return None
        if first in {"website_forget", "website_cancel", "website_choice", "website"}:
            return Plan("website", text, scope)
        if first == "local_input":
            return clarification(text, "请说清在哪个目录里找，以及文件名包含什么。")
        if first == "weather_city":
            return clarification(text, "想查哪个城市的天气？")
        if first == "web" and forecast:
            # 对带闲谈背景的长问只保留已经由原话、地点和采样时段分别签出的查询。非天气建议
            # 既不能批准新范围，也不能阻止本身已经符合天气语法的明确请求。
            if forecast == scope == weather_request(transcription) == weather_request(scope[1]):
                return Plan("web", scope[1], scope, lookup=True)
        kind = first if first in {"web", "local"} else "system"
        return Plan(kind, text, scope, lookup=kind == "web")
    if (re.match(r"(?:把|将|根据|用|对|在|从|为我|读|仔细|给|帮|替)", explicit) or _WORK_VERB.match(explicit)) and (
            _MATERIAL.search(key) and _WORK_VERB.search(key) or lookup and _WORK_VERB.search(key)):
        if lookup and not public_topic(explicit) and re.search("上网|联网|网上|互联网|网页|官网", key):
            return clarification(text, "我能分别核对公开资料和你选的材料。请单独告诉我要查的公开主题。")
        return Plan("assistant", text, ("assistant", text), lookup=lookup and public_topic(explicit))
    if re.match(r"^(?:打开|启动|执行|运行|查找文件|查电脑|帮我操作|联网|上网搜)", explicit):
        return clarification(text, "我没能核实目标，请单独说清要做的事。")
    return None
