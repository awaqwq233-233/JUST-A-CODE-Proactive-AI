"""把本人明确的后台操作与询问既有状态分开。只解析语句，不读取历史正文或访问任务服务。"""

from dataclasses import dataclass
import re

from .dialogue import visual_key


@dataclass(frozen=True)
class TaskRequest:
    """只保留动作、类别、限定状态和相对指代，不保存原话或任务名称。"""

    action: str
    topic: str = ""
    state: str = ""
    reference: str = ""


# 先翻译完整的英语词。若先去掉空格，"task status" 会变成一个未知单词。
_WORDS = {
    "task": "任务", "job": "任务", "report": "报告", "document": "文档", "sheet": "表格",
    "query": "查询", "background": "后台", "status": "状态", "progress": "进度",
    "pause": "暂停", "resume": "恢复", "cancel": "取消", "stop": "停止",
    "paused": "已暂停", "running": "运行中", "queued": "排队中", "failed": "已失败",
    "done": "已完成", "completed": "已完成", "finished": "已完成", "canceled": "已取消",
    "cancelled": "已取消", "pending": "排队中",
}
_ENGLISH = re.compile(r"(?<![a-z0-9])(?:" + "|".join(_WORDS) + r")(?![a-z0-9])", re.I)
_COURTESY = re.compile(
    r"^(?:请你?(?!问)|麻烦你?|[你您](?=帮我|给我|替我|先|把|将)|帮我|给我|替我|帮忙|劳驾|贾维斯|jac|先(?!前)){0,5}")
_ASK = re.compile(
    r"^(?:请问|问一?下|我想(?:知道|问问?|确认)|[你您]知道|[你您]?能不能|是否(?:可以|要)?|可不可以|[你您]能|能否|"
    r"帮我|给我|替我|能?告诉我|汇报|说说|说下|报一下|看看|看一下|看下|看|检查|确认|核实|"
    r"[你您](?=查|看|帮我)|查询|查查|查一查|查下|查|一下){1,5}")
_PRODUCT = r"天气(?:预报)?(?:报告|文档|表格)|系统(?:状态)?报告|报告|文档|表格|演示文稿|幻灯片|pptx?|powerpoint"
_JOB = r"(?:任务|工作|活儿?|事情?)"
# “生成表格的任务”整体是一个对象，“已生成的表格”才带完成状态。必须有任务名词收尾，
# 不能把“帮我生成一份表格”当成对已有工作的指代，也不能吞掉标题、日期等额外限定。
_NOUN = re.compile(
    r"(?P<description>(?:(?:制作|生成|整理|撰写|编写|做|写)(?:一?[张份个])?)?"
    rf"(?P<product>{_PRODUCT})|(?P<sheet>制表|做(?:一?张)?表)|(?P<forecast>查(?:询)?天气(?:预报)?))"
    rf"(?:的?[那这]一?[件个项]|的)?{_JOB}|"
    rf"(?P<name>{_PRODUCT}|天气(?:预报)?(?:查询)?|查询)"
    rf"(?:任务|工作|的(?:制作|撰写|编写|生成|整理|处理|检索))?|{_JOB}")
_TEMPORAL = re.compile(
    r"刚才|刚刚|先前|之前|此前|以前|上次|上回|原来|前面|最近|上一?[个项份]|最后一[个项份]|"
    r"刚|目前|当前|现在|这次|这会儿?|手头|手里|手中|后台|那一?[件个项份张次]|这一?[件个项份张次]|"
    r"我|咱们|你(?=之前|上次|刚才|刚刚|正在)|给你|交给你|交办|交代(?:给?你(?:写|做|处理)?)?|安排你?|布置给你|布置|让你做|请你做|"
    r"要你做|让你写|请你写|委托|提交|下达|发起|交(?=的)|查的")
# 只识别名词之前的限定语。“已完成的任务暂停了吗”所查的是已完成的任务。
_FILTERS = {
    "paused": r"暂停中|暂停|挂起|搁下|搁置|停下",
    "running": r"进行中|运行中|执行中|处理中|在(?:后台)?(?:执行|做|处理|跑|进行|运行)|运行|执行",
    "queued": r"排队中|排队|在排队|等待中",
    "completed": r"完成|做完|做好|写完|写好|结束|处理完|处理好|搞定|生成好|生成",
    "cancelled": r"取消|撤销|终止",
    "failed": r"失败|出错",
    "needs_input": r"待补充|需要补充资料|等我补充",
}
_STATE = re.compile(r"(?:已经|已|正)?(?:" + "|".join(
    f"(?P<{name}>{pattern})" for name, pattern in _FILTERS.items()) + r")(?:了)?")
_RECENT = re.compile(r"刚才?|最近|上一?[个项份]|最后一[个项份]|这一?[件个项份张次]")
_HISTORY = re.compile(r"之前|上次|上回|先前|以前|前面|此前|原来|那一?[件个项份张次]")
_CURRENT = re.compile(r"当前|目前|现在|这会儿?")
_CONTROL = {
    "pause": r"暂停|挂起|停一停|停一下|暂时停下|先停下|搁一搁|搁置|放一放|缓一缓",
    "resume": r"(?:恢复|继续|接着)(?:往下)?(?:执行|完成|处理|做完|写完|干完|干|做|跑|写)?",
    "cancel": r"取消掉?|终止|停止|中止|撤销|撤掉|结束",
}
_VERB = "(?:" + "|".join(f"(?P<{name}>{pattern})" for name, pattern in _CONTROL.items()) + ")"
_PREFIX = re.compile(_VERB + r"(?:一?下)?(?P<target>.+)")
_SUFFIX = re.compile(
    r"(?:把|将)?(?P<target>.+?)(?P<directive>(?:先|给我|帮我|替我|麻烦你?|请你?){1,3})?"
    + _VERB + r"(?:一?下)?")
_ACTIVITY_QUERY = re.compile(
    r"(?P<lead>(?:你|您|目前|现在|刚才){0,3})(?:是不是|是否|有没有|还在|正在|还没|没)(?:已经|还在|正在|在)?"
    r"(?:暂停|停止|恢复|取消|终止|完成|处理|执行|继续|做|写|跑)了?"
    r"(?P<target>.+?)(?:了吗|了没|了|没|吗|呢|吧)?")
_OBJECT_QUESTION = re.compile(r"^(?:你|您|目前|现在|刚才){0,3}(?:是不是|是否|有没有|还没|没)(?:已经)?(?:把|将)")
_PREDICATE = re.compile(
    r"(?:的|现在|目前|当前|还|都|是不是|不是|有没(?:有)?|是否|已|已经|被|给|没有|没|在不在|在|正|又|到底){0,7}"
    r"(?:"
    r"(?:什么|啥)?(?:状态|进度|进展|情况|结果)(?:是(?:什么|啥)|如何|怎么样|咋样|到哪(?:儿|里|步|一步)?|多少)?|"
    r"(?:进行|做|进展|处理|写|跑|执行)?(?:到了?|在)(?:哪(?:儿|里|步|一步)?|第几步|什么程度)|(?:有|出)(?:结果|进展)|"
    r"完成|结束|做完|做好|弄好|弄完|搞定|写好|写完|处理好|处理完|查好|查完|生成好|做|弄|搞|成没成|好没好|"
    r"暂停|挂起|恢复|取消|终止|停止|中止|继续|排队|运行|处理|执行|进行|跑|失败|出错|"
    r"如何|怎么样|咋样|还?要多久|还?得多久|好了?|进行中|运行中|处理中|排队中)"
    r"(?:了没(?:有)?|了?吗|没(?:有)?|得?(?:怎么样|如何|咋样|多少)|完了?|多少|了|呢|是吧|吧|呀|啊|嘛|么){0,3}")
# 未解析的历史请求禁止当作公开关键词。另一个日期、会话或序号不能靠“最近一个”猜测。
_HISTORY_QUERY = re.compile(
    r"任务(?!管理器|栏)|后台工作|(?:之前|上次|此前|刚才|刚刚|昨天|前天|上周|上个月|前几天|上回|先前|以前|"
    r"过去|上一|上个|后台|第[一二三四五0-9]).{0,26}(?:文档|表格|报告|工作|查询)")
_STATUS_WORD = re.compile(r"进度|状态|做完|完成|办好|办完|结果|有没|进展|到哪|暂停|取消|恢复|终止|执行|继续|停止|排队|运行|还在|怎么样|到第几步")
_LOOKING_UP = re.compile(r"查|搜|检索|找一?下|找找|看一?下|看看|问一?下|汇报|告诉我")
_UNRESOLVED = re.compile(
    r"(?:今天|今日|今早|今晚|昨天|昨日|昨晚|早上|上午|中午|下午|晚上|凌晨|这周|上周|上月|[一二三四五六七八九十0-9]+[月号日点]|"
    r"让我|让你|请你|交给你|交代|交办|布置|提交|安排|[那这]一?[份项张个]|刚才|先前|之前|上次|上回|上一|"
    r"后台|前面|从前|现在|当前|正在|运行中|排队中|在做|已完成|已暂停)"
    r".{0,32}?(?:报告|文档|表格|工作|查询|任务(?!管理器|栏)|活儿|事情|(?<=的)[事活]|pdf|docx|xlsx)")
_DELIVERY = re.compile(r"结果(?:整理|写|输出|做|制作|汇总|导出)(?:成|为|出)(?:一个|一份|个|份)?(?:报告|表格|文档|word|pdf|excel)")
_UNCLEAR = TaskRequest("unclear")
_NONE = TaskRequest("")


_LAST_SPOKEN = r"(?:(?:你?(?:刚才|刚刚|刚)|(?:刚才|刚刚)你)(?:说|播报|读|念|提到|通知)(?:过|了)?|刚才|刚刚|上一?[个条项])"
_REPORT = (_LAST_SPOKEN + r"的?(?:那一?[个条项次])?(?:(?:(?:后台)?任务|后台工作)的?(?:结果|回执|播报|完成通知|通知)"
           r"|后台(?:回执|通知|播报))")
_REPEAT = (r"(?:请你?|麻烦你?|给我|帮我|你能不能|能不能|可以|能){0,3}"
           r"(?:再(?:说|念|读|讲|播报|播)|重(?:说|念|读|播)|重新(?:说|念|读|播报)|重复|复述)(?:一遍|一次|一下)")
_MISSED = r"(?:我)?(?:刚才|刚刚)?没(?:有)?听清(?:楚)?"


def report_request(text):
    """整句须明确复听刚才的任务通知。普通重说、转述、指定其他资料或附加指令均不授权。"""
    if (not isinstance(text, str) or not ("任务" in text or "后台" in text)
            or not re.fullmatch(r"[\u4e00-\u9fff\s，,。！？!?、]{4,80}", text)):
        return _NONE
    body = _COURTESY.sub("", visual_key(text))
    if re.fullmatch(r"(?:请问)?(?:你(?:刚才|刚刚|刚)|(?:刚才|刚刚)你)(?:说|播报|提到|通知)(?:的|了)?"
                    r"(?:是)?(?:哪一?[项个条]|什么)(?:后台)?任务(?:已经|已)?(?:完成|做完|做好|结束|处理完)了?[呢呀啊]?", body):
        return TaskRequest("repeat_report", state="completed", reference="heard")
    if re.fullmatch(rf"(?:(?:{_MISSED})?(?:把|将)?{_REPORT}(?:(?:{_MISSED})?{_REPEAT}|{_MISSED})|"
                    rf"(?:{_MISSED})?{_REPEAT}{_REPORT})[吧吗呢啊呀]?", body):
        return TaskRequest("repeat_report", reference="heard")
    return _NONE


def _subject(prefix, match, action):
    """逐段消费全部指代。未认识的时间、范围或另一条指令不能静默丢掉。"""
    noun = match["name"] or match[0]
    if noun.endswith("查询"):
        # 口语中的“一条查询”和“一项查询”指同一类委托，不借此推断“上一条”是哪种工作。
        prefix = re.sub(r"([那这上]一?|最后一)[条笔]$", r"\1项", prefix)
    if match["description"]:
        noun = match["product"] or ("表格" if match["sheet"] else "天气查询")
        # 在“正在写报告的工作”“让你制表的任务”里，动作已归入整个任务的描述。
        prefix = re.sub(r"(?:让|请|叫|要)你$", "交给你", prefix)
        prefix = re.sub(r"正在(?:后台)?$", "正在执行", prefix)
    state = ""
    rest = prefix
    while rest:
        if action == "resume" and (unfinished := re.match(r"(?:还)?(?:没|未)(?:有)?(?:做完|完成|处理完)的", rest)):
            # 只有明确要求恢复时，尚未完成的目标才收窄到可恢复的暂停态。
            if state:
                return None
            state, rest = "paused", rest[unfinished.end():]
            continue
        part = _TEMPORAL.match(rest)
        if not part:
            part = _STATE.match(rest)
            if not part or state:
                return None
            # “取消暂停做表的任务”也可能是要求解除暂停，不能当作“取消暂停的任务”。
            if not rest[part.end():].startswith("的") and (
                    part[0] == "生成" or action != "status" and part[0] in {"暂停", "挂起", "取消", "撤销", "终止"}):
                return None
            state = part.lastgroup
        rest = rest[part.end():].removeprefix("的")
    if action == "status" and noun in {"天气", "天气预报"} and not re.search("查的|查询|后台|交办", prefix):
        return None
    if noun in {"活", "活儿", "事", "事情"} and not re.search("后台|交代|交办|交给|让你|委托|提交|安排", prefix):
        return None
    topic = "系统报告" if noun == "系统状态报告" else noun
    if noun in {"幻灯片", "ppt", "pptx", "powerpoint"}:
        topic = "演示文稿"
    if noun in {"任务", "工作", "活", "活儿", "事", "事情"}:
        topic = ""
    if match["description"] and not re.search(r"上一?[个项份]|最后一[个项份]", prefix):
        # 同类任务可能同时存在。“刚才那个做表的任务”没有给出顺序，必须有唯一匹配。
        reference = "history"
    elif _RECENT.search(prefix):
        reference = "latest"
    elif _HISTORY.search(prefix):
        reference = "history"
    elif _CURRENT.search(prefix):
        reference = "current"
    else:
        reference = ""
    return TaskRequest(action, topic, state, reference)


def _command(body):
    """命令须以准确动作起头，或有‘把、先、一下、吧’等明确请求形式。"""
    if body in {"停止查询", "结束查询"}:
        return None
    direct = body.endswith(("吧", "一下", "就行", "就好", "就可以了")) or body.startswith(("把", "将"))
    body = re.sub(r"(?:就行|就好|就可以了|吧)$", "", body)
    for expression in (_PREFIX, _SUFFIX):
        match = expression.fullmatch(body)
        if not match or expression is _SUFFIX and not (direct or match["directive"]):
            continue
        obj = match["target"]
        if expression is _SUFFIX and match["cancel"]:
            obj = re.sub(r"我?(?:已经)?(?:用不上|不做|不办|不跑)了?[啦啊]?$", "", obj)
        noun = _NOUN.search(obj)
        if not noun or noun.end() != len(obj):
            continue
        action = next(name for name in _CONTROL if match[name])
        target = _subject(obj[:noun.start()], noun, action)
        if target:
            return target
    return None


_DRAFT = re.compile(
    r"(?:我(?:刚才|刚刚)?(?:说|问|讲|报)错了[,， ]*(?:你)?先?(?:别|不用|不要)再?查了|"
    r"(?:(?:刚才|刚刚)的?(?:那一?[条项个笔次]|(?=(?:天气(?:预报)?)?查询))|上一?[条笔项]|这(?:一?[条笔项]|次))"
    r"(?P<weather>天气(?:预报)?)?(?:查询)?[,， ]*(?:你)?先?(?:不用|别|不要)再?查了|"
    r"你先?(?:别|不用|不要)再?查(?P<place>[\u4e00-\u9fff]{2,8}?)的天气(?:预报)?了)"
    r"[吧啊啦]?[。.!！]?"
)


def draft_query(text):
    """只有完整改口才能收回未交付的查询。停播、问句、引语和单独的‘别查了’保留原路径。"""
    if isinstance(text, str) and 6 <= len(text) <= 48 and "查" in text:
        return _DRAFT.fullmatch(text.strip())
    return None


def task_request(text):
    """保留问号作额外保护。缺标点时仍通过谓语、否定和语气词区分已发生的事与直接指令。"""
    if not isinstance(text, str):
        return _NONE
    if change := draft_query(text):
        topic = "天气查询" if change["weather"] or change["place"] else "查询"
        return TaskRequest("withdraw", topic, reference="draft")
    if (report := report_request(text)).action:
        return report
    translated = _ENGLISH.sub(lambda match: _WORDS[match[0].lower()], text)
    key = visual_key(translated)
    if not _NOUN.search(key) and not re.search("pdf|docx|xlsx", key):
        return _NONE
    body = _COURTESY.sub("", key)
    if command := _command(body):
        return _UNCLEAR if re.search("[?？]", text) else command
    asked = _ASK.sub("", body)
    for question in dict.fromkeys((body, asked)):
        if activity := _ACTIVITY_QUERY.fullmatch(question):
            obj = activity["target"]
            noun = _NOUN.search(obj)
            if noun and noun.end() == len(obj):
                prefix = obj[:noun.start()]
                lead = re.sub("[你您]", "", activity["lead"])
                target = _subject(prefix or lead, noun, "status")
                if target:
                    return target
        # “你有没有把这项任务暂停”是询问上一动作，只在只读路径去掉问句前缀。
        question = _OBJECT_QUESTION.sub("", question)
        for match in _NOUN.finditer(question):
            predicate = question[match.end():]
            prefix = question[:match.start()]
            # “看看暂停的报告”足以明确目标；“查下报告”没有提供任何历史范围。
            implicit = (not predicate and body != question or predicate == "呢") and (prefix or match["description"]) and (
                match["name"] not in {"天气", "天气预报"})
            if not implicit and not _PREDICATE.fullmatch(predicate):
                continue
            target = _subject(prefix, match, "status")
            if target:
                return target
    # 未能完整限定对象的控制请求，不能退到新建文件或联网检索路径。
    if job := re.search(r"任务(?!管理器|栏)|工作(?!表|簿)|活儿|的事", body):
        tail = body[job.end():]
        if (_SUFFIX.fullmatch(body) or _PREFIX.match(body) or
                body.startswith(("把", "将")) and _STATUS_WORD.search(tail) or
                re.search(r"不(?:做|办|跑|干)了", tail)):
            return _UNCLEAR
    if _PREFIX.fullmatch(body) and _NOUN.search(body) and re.search(r"生成|制作|撰写|编写", body):
        return _UNCLEAR
    # 日期和任务序号不能在当前会话内精确定位。查旧进度时宁可请求明确对象也不创建新任务。
    if _LOOKING_UP.search(body) or _ASK.match(body) or _PREFIX.match(body):
        for subject in _UNRESOLVED.finditer(body):
            predicate = body[subject.end():]
            if subject[0].endswith("查询") and _DELIVERY.fullmatch(predicate):
                continue
            if _PREDICATE.fullmatch(predicate) or _STATUS_WORD.search(predicate):
                return _UNCLEAR
    if subject := _HISTORY_QUERY.search(body):
        # “进度报告”是名词，只有目标后面的问题或明确的查问、控制动作才需要澄清。
        if (_ASK.match(body) or _PREFIX.match(body) or
                _STATUS_WORD.search(body, subject.end()) and re.match(
                    r"我?(?:之前|以前|先前|昨天|前天|上|现在|当前|刚|后台|是否|任务)", body)):
            return _UNCLEAR
    return _NONE
