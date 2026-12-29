"""统一随身任务派发、生成和验收所需的交付形式。输入资料名称不决定输出文件类型。"""

import re
import unicodedata


# “把 CSV 合并成表”和“合并两个 CSV 为表”都只取「成 / 为」之后的交付要求。
_TRANSFORM = (r"(?:合并|汇整|整合|拼接|汇总|转换)"
              r"(?:[成为]|[^。！？,，;；\n]{0,32}?(?:文件|表格|工作表|文档|资料|数据|报告|csv|excel|xlsx|docx|word|txt|pdf)[成为])")
_TARGET = re.compile(_TRANSFORM + r"|做成|制成|列[成为]|转[成为]|存成|存为|导出(?:为|到)?|保存为|整理[成为]|生成")
_REQUEST = re.compile(
    r"(?:" + _TRANSFORM + r"|制作|生成|建立|新建|创建|导出|存[到入进成为]|保存为?|放[到入进]|做成|转为|转成|制成|整理[成为到进]|"
    r"输出|形成|写成|另附|给我(?:一份|一张|一个)|来一份|写(?:一篇|份|一份|个)?|做(?:份|一份|一张|个)?|"
    r"出(?:份|一份|一张|个)|列(?:成|为|一份|一张|个|出)|(?:整理|汇总)(?=(?:一份|一张|一个|份|个|张|成|为|下|一下|报表|表格|报告|文档|清单)))"
    r"([^。！？,，;；\n]{0,70})", re.I)
_FILE = re.compile(r"清单|文档|文件|计划书|报告|笔记|备忘录?|方案")
_TABLE = re.compile(r"表格|报表|对照表|对比表|明细表|汇总表|统计表|数据表|预算表|工作表|工作簿|[一份张]表")
_NEXT_OUTPUT = re.compile(r"(?:然后|同时|另外|再|并且|并|以及)(?=(?:帮我|给我)?(?:导出|保存|另存|生成|制作|写成|做成|列成|输出))")
_INPUT = re.compile(r"^.*?(?:文件|表格|附件|报告|文档|excel|xlsx|word|docx|csv|pdf|txt)(?:当中|中|里|内|上)(?:的)?")
_INPUT_FIELD = re.compile(r"(?:文件|文档|报告|工作簿|工作表|表格|excel|xlsx|word|docx|csv|pdf|txt)"
                          r"(?:的)?(?:名(?:称|字)?|标题|路径|表头|字段|列名|行数|大小|内容|日期)")
_FORMAT = r"(?:一[份张个])?\.?(?:word|docx|excel|xlsx|csv|txt|pdf|纯文本|表格|报表|清单)(?:文档|文件|报告|表格|工作簿)?"
_PREPOSED = re.compile(r"(?:以|按照?|用)(" + _FORMAT + r"(?:(?:和|以及|及|、)" + _FORMAT + r"){0,5})"
                        r"(?:的)?(?:[两二三四五六2-6]种)?(?:格式|方式|形式)?(?:分别)?(?:给我|帮我|为我)?"
                        r"(?:输出|导出|保存|交付|提供|生成)")
_NEGATED = re.compile(r"(?:别|不要|不必|不需要|不用|无需|取消)(?:再|单独|另外|帮我|给我){0,3}[，,]?$")
_ORAL = re.compile(r"(?:口头|直接|只要?|就)(?:说|答|讲|念|读出|回答|汇报|告诉我)")
_SUFFIXES = {
    "pdf": ".pdf", "csv": ".csv", "word": ".docx", "docx": ".docx",
    "excel": ".xlsx", "xlsx": ".xlsx", "txt": ".txt", "纯文本": ".txt",
}
_EXPLICIT = re.compile(r"(?<![a-z])(?:word|docx|excel|xlsx|csv|txt|pdf)(?![a-z])|纯文本")
_SAVE_TARGET = re.compile(
    r"(?:在|到|入|进|至|为|成)?(?:桌面(?:上的?|的)?)?(?:一?[份张个])?(?:新的?|单独的?)?"
    r"(?:\.?(?:word|docx|excel|xlsx|csv|txt|pdf|纯文本|可编辑)?"
    r"(?:(?:(?:使用|产品|操作)?说明|简短的?|汇总|对照|统计)?(?:文档|文件|报告|表格|工作簿|清单))?)(?:中|里|内|里面)?(?:去|吧|面)?$")
_OUTPUT = re.compile(
    r"(?:保存|存[到入进成为]|放[到入进]|写[到在入进成为]|写(?:一?[份个篇]|报告|文档)|"
    r"整理(?:[成为到进]|一?[份张个]|报告|表格)|汇总[成为]|列[成为]|做[成为个]|做一[份张个]|"
    r"给我一[份张个]|导出|输出|生成|新建|创建|制作|制成|转[成为]|(?:以|用|按照?)(?=\s*\.?(?:word|docx|excel|xlsx|csv|txt|pdf)))", re.I)
_POLITE = r"(?:请你?|帮我|给我|替我|为我|麻烦你?){0,3}"
_CONNECTION = re.compile(
    r"(?:[,，。;；?？、\s]*(?:然后|接着|再|并且|并|同时|顺便|之后|后|还要)?" + _POLITE +
    r"(?:把|将)(?:(?:查询|搜索|查|搜|找到|检索)(?:到的|出来的)?)?(?:结果|内容|资料|信息|数据|预报|它们|它|这些)(?:都)?|"
    r"[,，。;；?？、\s]*(?:然后|接着|再|并且|并|同时|顺便|之后|还要)" + _POLITE + "|"
    r"[,，。;；?？、\s]+" + _POLITE + r")\s*$")
# “镜头前的相机”指向实时画面，“相机镜头的焦距”指向公开产品本身。
CAMERA_VIEW = r"镜头(?:里|前|中|下|内|上面|对着|对准|正对|拍到|拍的|看到|看见|显示|所见|现在|能看|朝向)"
_MATERIAL_NOUN = r"(?:资料|数据|文件|材料|文档|表格|表|截图|文字|文本|工作簿|工作表|附件|报告|\.?(?:excel|word|csv|xlsx?|docx?|pdf|txt|tsv|pptx?))"
_PRIVATE_TOPIC = re.compile(
    r"附件|选中|所选|选好|选的|上传的|粘贴|剪贴板|剪切板|微信|记忆|本机|我的|我家|我公司|个人|"
    r"这台电脑|电脑(?:的|现在|系统|状态)|当前窗口|内存占用|cpu占用|打开|启动|定时|提醒|"
    r"临时目录|备忘录|桌面|通讯录|照片|画面|" + CAMERA_VIEW + r"|图中|订单|快递|航班号|日程|联系人|手机号|账单|"
    r"住址|任务进度|后台任务|考勤|聊天记录|工资单|个人信息|私有|隐私|客户名单|"
    r"(?:这|那|两|几|提供的|授权的|上传的|传给你的|发给你的|添加的|刚才的|给你的)"
    r"(?:[一二两三四五六七八九十\d]?[份段张个批]|些)?" + _MATERIAL_NOUN + "|"
    r"(?:文件|目录|工作表|表格|文档|工作簿|报告|excel|word|xlsx?|docx?|csv|pdf|txt|tsv|pptx?)(?:夹|的?(?:中|内|里|内容|路径|名称|地址))|"
    r"^(?:你|我|他|她|它|刚才|之前|这[是个件种台部张款]|那[是个件种台部张款])", re.I)
_SPOKEN_SEARCH = re.compile(
    r"(?:(?:请你?|麻烦你?|你能不能|你可以|你能|能不能|能否|我想|可以|帮忙|帮我|给我|替我|能|现在|想|在|从|用|先)[,， ]*){0,5}"
    r"(?:(?:网上|上网|联网|网络|互联网|网页|搜索引擎)\s*(?:帮我|替我|给我|帮忙)?\s*"
    r"(?:搜寻|搜索|搜一搜|搜搜|搜|查一查|查查|查询|查|找找|找)|搜索|搜一搜|搜一下|搜搜|查一下|查一查|查查|查询|查下)"
    r"(?:一下|下)?\s*(.{2,200}?)(?:吧|好吗|可以吗)?")


def required_files(text):
    """按输出分句判断格式，支持输入表格转报告、明确要求多件产物和只读口答。"""
    text = unicodedata.normalize("NFKC", text).casefold().replace(" ", "")
    # 仅改写紧邻交付动词的目标格式，“用 Excel 分析已有数据”仍是输入条件。
    text = _PREPOSED.sub(r"，输出\1，", text)
    # “生成 Word 并导出 CSV”需要两份文件。“把 Word 转成 CSV”只需要后一份。
    text = _NEXT_OUTPUT.sub("，", text)
    formats = set()
    for request in _REQUEST.finditer(text):
        if _NEGATED.search(text[max(0, request.start() - 16):request.start()]):
            continue
        verb = text[request.start():request.start(1)]
        fragment = request[1]
        # 从资料里“列出三个文件名 / 含 Word 的项目”是查询。只有明确列成清单、表格等才要求交件。
        if verb == "列出" and not _TARGET.search(fragment):
            if (_INPUT.match(fragment) or _INPUT_FIELD.search(fragment)
                    or not re.match(r"(?:一?[份张个]|(?:清单|表格|报表)$)", fragment)):
                continue
        # “汇总表格并导出 CSV”中的表格是输入。明确制件的“汇总成一张表”仍需交付。
        if verb in {"汇总", "整理", "列出"} and not re.match(r"(?:一?[份张个])", fragment):
            if (_ORAL.search(text) or _REQUEST.search(text, request.end())
                    or re.match(r"(?:excel|xlsx|csv|表格|文档)(?:的)?(?:表头|列名|字段|内容|数据|项目|人数|差异)", fragment)):
                continue
        # “分析这份表格并整理为报告”不要求另存原表。用最后一次制件动词之后的格式。
        fragment = _TARGET.split(fragment)[-1]
        if not (_SAVE_TARGET.fullmatch(fragment) and re.match(r"保存|存|放|写|整理|导出|输出", verb)):
            fragment = _INPUT.sub("", fragment, count=1)
        if re.search(r"^(?:这|那|所选|选中|我提供|我的|已选)", fragment) and "成" not in fragment:
            continue
        # “CSV 表格”只有一个输出；“Word 报告和一张对照表”需要分别核对两个格式。
        for item in re.split(r"(?:以及|和|及|、|与|还有|另附)(?=一[份张个]|\.?(?:word|docx|excel|xlsx|csv|txt|pdf)|报告|文档|清单|文件|" + _TABLE.pattern + ")", fragment):
            requested = {_SUFFIXES[token] for token in _EXPLICIT.findall(item)}
            if requested:
                formats.update(requested)
            elif _TABLE.search(item) or (item == "表" and verb.endswith(("份", "张", "个"))):
                formats.add(".xlsx")
            elif _FILE.search(item):
                formats.add("file")
    return formats


def split_delivery(text):
    """分离前置问题与后置制件动作，保留外文实体空格，不把“并把结果”当成问题的一部分。"""
    text = unicodedata.normalize("NFKC", text).strip(" ，,。！？!?")
    if not required_files(text):
        return None
    for action in _OUTPUT.finditer(text):
        before, tail = text[:action.start()], text[action.start():]
        if not before.strip() or not required_files(tail):
            continue
        topic = _CONNECTION.sub("", before).strip(" ，,。！？!?")
        if topic:
            return topic, tail
    return None


def public_topic(query):
    """无论来自初查还是二次改词，私有资料、动作尾句及制件要求均不直接交给搜索引擎。"""
    from src.tools.phone_research import safe_query
    from src.tools.phone_readings import device_context
    if not safe_query(query) or device_context(query):
        return False
    compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", query))
    return not (_PRIVATE_TOPIC.search(compact) or required_files(compact))


def spoken_query(text):
    """完整匹配显式查找动词，过滤私人对象及组合操作。"""
    from src.tools.search_query import normalized_query
    match = _SPOKEN_SEARCH.fullmatch(normalized_query(text))
    if not match:
        return ""
    query = match[1].strip()
    return query if public_topic(query) and not re.search(r"[,，、；。;]|文件", query) else ""


def delivery_query(text):
    """只有明确的公开查找请求和独立制件动作才能自动首查。私有资料处理仍走本地工具。"""
    parts = split_delivery(text)
    if not parts:
        return ""
    tail = parts[1].replace(" ", "")
    # “保存在文件里”是新产物。“保存在我选中的文件里”仍然引用了私人文件。
    if _PRIVATE_TOPIC.search(re.sub(r"(?:文件|文档|表格)(?:中|里|内)(?:面)?(?:去|吧)?$", "", tail)):
        return ""
    head = parts[0]
    head = re.sub(r"^((?:请你?|帮我|帮忙|给我|麻烦你?|先){0,4})(?:调研|查阅|查找|查(?!询|下|一|查)|搜(?!索|一|搜))", r"\1查询", head)
    # “把今年的假期安排查一下”仍然要求先检索，单说“把……整理成”不附加联网权限。
    head = re.sub(r"^" + _POLITE + r"(?:把|将)(.+?)(?:上网|联网)?(?:查一下|查一查|查查|查询|搜一下|搜一搜|搜索)$", r"查询\1", head)
    return spoken_query(head)


def needs_file(task):
    """对外统一返回用户是否明确请求制件。"""
    return bool(required_files(task))


def missing_files(task, artifacts, *, formats=None):
    """按用户指定的输出验收，旧桌面工具可只检查其支持的文件格式。"""
    expected = required_files(task)
    if formats is not None:
        expected.intersection_update(formats)
    if not expected:
        return ""
    if not artifacts:
        return "请先生成用户明确要求的文件"
    absent = {ext for ext in expected - {"file"} if not any(name.casefold().endswith(ext) for name in artifacts)}
    if absent:
        return "交付缺少指定格式的文件 " + "、".join(sorted(absent))
    if "file" in expected and len(artifacts) < len(expected):
        return "请另生成用户要求的独立文件"
    return ""
