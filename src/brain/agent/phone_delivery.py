"""统一随身任务派发、生成和验收所需的交付形式。输入资料名称不决定输出文件类型。"""

import re
import unicodedata


_SLIDES = r"(?:(?<![a-z])(?:pptx?|powerpoint)(?![a-z])|演示文稿|幻灯片)"
_SLIDE_TARGET = re.compile(_SLIDES + r"(?!(?:的)?(?:大纲|提纲|讲稿|发言稿|演讲稿|旁白|逐字稿|解说词|文案|脚本|"
                                  r"教程|标题|目录|摘要|内容|说明书|制作方法|使用方法|使用技巧|用法|操作步骤|"
                                  r"流程|步骤|原理|难不难|是不是|会不会|有什么|有没有|需要什么|需要哪些|"
                                  r"需要多久|要怎么|要用什么|要多久|难吗|的任务|的工作))")
_SLIDE_CAPABILITY = re.compile(
    r"(?:请问|我想知道)?(?:你|您|你们|助手|这个助手|系统)?(?:会不会|可不可以|能不能|能否|是否支持|能|会|可以|支持)"
    r"(?:帮我)?(?:做|制作|生成|创建|写)(?:一?[个份])?" + _SLIDES + r"(?:文件)?[吗么呢嘛啊]?[。?？!！]?")
_SLIDE_VERB = r"(?:准备|总结[成为])(?=[^。！？,，;；\n]{0,36}" + _SLIDES + ")"
_COUNT_DIGITS = r"零〇一二两三四五六七八九十百\d"
_COUNT_RANGE = r"(?:至少|最多|不超过|不少于|不低于|不多于|至多|最少|少于|超过|大于|小于|低于|多于)"
_SLIDE_COUNT = re.compile(
    r"(?<![第前后" + _COUNT_DIGITS + r"])([" + _COUNT_DIGITS + r"]+)(?:页|张(?=(?:关于.{1,20}的)?" + _SLIDES + r"))")
_COUNT_CLAUSE = re.compile(
    r"(?:含封面|包括封面|算上封面)?(?:一共|总共|共计|共|做成|做[个份]?|要|要求|总计|只要|写成|"
    r"页数(?:定[为在]|设为|[为是])?)?" + _COUNT_RANGE + r"?(?:[" + _COUNT_DIGITS + r"]+[至到~—–.-])?"
    r"[" + _COUNT_DIGITS + r"]+页(?:就好|就行|即可|左右|吧|含封面|包含封面|以内|以上|以下|起步)?")


# “把 CSV 合并成表”和“合并两个 CSV 为表”都只取「成 / 为」之后的交付要求。
_TRANSFORM = (r"(?:合并|汇整|整合|拼接|汇总|转换)"
              r"(?:[成为]|[^。！？,，;；\n]{0,32}?(?:文件|表格|工作表|文档|资料|数据|报告|csv|excel|xlsx|docx|word|txt|pdf)[成为])")
_TARGET = re.compile(_TRANSFORM + r"|做成|制成|列[成为]|转[成为]|存成|存为|导出(?:为|到)?|保存为|整理[成为]|生成")
_REQUEST = re.compile(
    r"(?:" + _TRANSFORM + "|" + _SLIDE_VERB + r"|制作|生成|建立|新建|创建|导出|存[到入进成为]|保存为?|放[到入进]|做成|转为|转成|制成|整理[成为到进]|"
    r"输出|形成|写成|另附|给我(?:一份|一张|一个)|来一份|写(?:一篇|份|一份|个)?|做(?:份|一份|一张|个)?|"
    r"出(?:份|一份|一张|个)|列(?:成|为|一份|一张|个|出)|(?:整理|汇总)(?=(?:一份|一张|一个|份|个|张|成|为|下|一下|报表|表格|报告|文档|清单)))"
    r"([^。！？,，;；\n]{0,70})", re.I)
_FILE = re.compile(r"清单|文档|文件|计划书|报告|笔记|备忘录?|方案")
_TABLE = re.compile(r"表格|报表|对照表|对比表|明细表|汇总表|统计表|数据表|预算表|工作表|工作簿|[一份张]表|"
                    r"(?:价格|价目|报价|单价|物品|商品|物料|库存|盘点|清点|场次|排期|时刻)表"
                    r"(?=(?:文件)?(?:吧|好吗|可以吗|谢谢你?)?$)")
_ITEMS = re.compile(r"(?:以及|和|及|、|与|还有|另附)(?=一[份张个]|\.?(?:word|docx|excel|xlsx|csv|txt|pdf)|报告|文档|清单|文件|"
                    + _SLIDES + "|" + _TABLE.pattern + ")")
_NEXT_OUTPUT = re.compile(r"(?:然后|同时|另外|再|并且|并|以及)(?=(?:帮我|给我)?(?:导出|保存|另存|生成|制作|写成|做成|列成|输出))")
_INPUT = re.compile(r"^.*?(?:文件|表格|附件|报告|文档|excel|xlsx|word|docx|csv|pdf|txt)(?:当中|中|里|内|上)(?:的)?")
_INPUT_FIELD = re.compile(r"(?:文件|文档|报告|工作簿|工作表|表格|excel|xlsx|word|docx|csv|pdf|txt)"
                          r"(?:的)?(?:名(?:称|字)?|标题|路径|表头|字段|列名|行数|大小|内容|日期)")
_FORMAT = (r"(?:一[份张个])?\.?(?:word|docx|excel|xlsx|csv|txt|pdf|纯文本|表格|报表|清单|"
           + _SLIDES + r")(?:文档|文件|报告|表格|工作簿)?")
_PREPOSED = re.compile(r"(?:以|按照?|用)(" + _FORMAT + r"(?:(?:和|以及|及|、)" + _FORMAT + r"){0,5})"
                        r"(?:的)?(?:[两二三四五六2-6]种)?(?:格式|方式|形式)?(?:分别)?(?:给我|帮我|为我)?"
                        r"(?:输出|导出|保存|交付|提供|生成)")
_NEGATED = re.compile(r"(?:(?<!分)别|不要|不必|不需要|不用|无需|取消)(?:再|单独|另外|帮我|给我){0,3}[，,]?$")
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
    r"(?:" + _SLIDE_VERB + r"|保存|存[到入进成为]|放[到入进]|写[到在入进成为]|写(?:一?[份个篇]|报告|文档)|"
    r"整理(?:[成为到进]|一?[份张个]|报告|表格)|汇总[成为]|列[成为]|做[成为个]|做一[份张个]|"
    r"做(?=[一二两三四五六七八\d]+页)|给我一[份张个]|导出|输出|生成|新建|创建|制作|制成|转[成为]|"
    r"(?:以|用|按照?)(?=\s*\.?(?:word|docx|excel|xlsx|csv|txt|pdf|" + _SLIDES + r")))", re.I)
_POLITE = r"(?:请你?|帮我|给我|替我|为我|麻烦你?){0,3}"
_CONNECTION = re.compile(
    r"(?:[,，。;；?？、\s]*(?:然后|接着|再|并且|并|同时|顺便|之后|后|还要)?" + _POLITE +
    r"(?:把|将)(?:(?:查询|搜索|查|搜|找到|检索)(?:到的|出来的)?)?(?:结果|内容|资料|信息|数据|预报|它们|它|这些)(?:都)?|"
    r"[,，。;；?？、\s]*(?:然后|接着|再|并且|并|同时|顺便|之后|还要)" + _POLITE + "|"
    r"[,，。;；?？、\s]+" + _POLITE + r")\s*$")
# “镜头前的相机”指向实时画面，“相机镜头的焦距”指向公开产品本身。
CAMERA_VIEW = r"镜头(?:里|前|中|下|内|上面|对着|对准|正对|拍到|拍的|看到|看见|显示|所见|现在|能看|朝向)"
_MATERIAL_NOUN = r"(?:资料|数据|文件|材料|文档|表格|表|截图|文字|文本|工作簿|工作表|附件|报告|演示文稿|幻灯片|\.?(?:excel|word|csv|xlsx?|docx?|pdf|txt|tsv|pptx?|powerpoint))"
_PRIVATE_TOPIC = re.compile(
    r"附件|选中|所选|选好|选的|上传的|粘贴|剪贴板|剪切板|微信|记忆|本机|我的|我家|我公司|个人|"
    r"这台电脑|电脑(?:的|现在|系统|状态)|当前窗口|内存占用|cpu占用|打开|启动(?!盘)|定时|提醒|"
    r"临时目录|备忘录|桌面|通讯录|照片|画面|" + CAMERA_VIEW + r"|图中|订单|快递|航班号|日程|联系人|手机号|账单|"
    r"住址|任务进度|后台任务|考勤|聊天记录|工资单|个人信息|私有|隐私|客户名单|"
    r"(?:这|那|两|几|提供的|授权的|上传的|传给你的|发给你的|添加的|刚才的|给你的)"
    r"(?:[一二两三四五六七八九十\d]?[份段张个批]|些)?" + _MATERIAL_NOUN + "|"
    r"(?:文件|目录|工作表|表格|文档|工作簿|报告|excel|word|xlsx?|docx?|csv|pdf|txt|tsv|" + _SLIDES +
    r")(?:夹|的?(?:中|内|里|内容|路径|名称|地址))|"
    r"^(?:你|我|他|她|它|刚才|之前|这[是个件种台部张款]|那[是个件种台部张款])", re.I)
_SPOKEN_SEARCH = re.compile(
    r"(?:(?:请你?|麻烦你?|你能不能|你可以|你能|能不能|能否|我想|可以|帮忙|帮我|给我|替我|能|现在|想|在|从|用|先)[,， ]*){0,5}"
    r"(?:(?:网上|上网|联网|网络|互联网|网页|搜索引擎)\s*(?:帮我|替我|给我|帮忙)?\s*"
    r"(?:搜寻|搜索|搜一搜|搜搜|搜|查一查|查查|查询|查|找找|找)|搜索|搜一搜|搜一下|搜搜|查一下|查一查|查查|查询|查下)"
    r"(?:一下|下)?\s*(.{2,200}?)(?:吧|好吗|可以吗)?")
_SEARCH_HEAD = re.compile(
    r"(?:(?:请问|请你?|麻烦你?|劳驾|你?能不能|你?能否|你?可以|你?能|我想|帮忙|帮我|给我|替我|帮着|先)\s*){0,5}"
    r"(?:(?:去|到|在|从|用|上(?=官网))?(?P<where>网上|上网|联网|网络上?|互联网上?|网页上?|官网上?|搜索引擎)"
    r"(?:再|帮我|替我|给我|帮忙)?\s*)?"
    r"(?P<verb>核实|确认|核对|查找|查询|查一查|查查|查一下|查下|查|检索|搜一搜|搜索|搜搜|搜一下|搜下|搜|找找|找|看看|看一看|看)"
    r"(?:一下|下)?\s*(?P<topic>.{2,160}?)")
_SEARCH_SUFFIX = re.compile(
    r"(?:(?:请你?|你|帮我|替我|给我|麻烦你?|直接|再|去|到){0,4})"
    r"(?:(?:网上|上网|联网|官网上?|网页上?)(?:帮我|替我|给我)?)"
    r"(?:搜索|搜一搜|搜搜|搜|查一下|查查|查询|查|确认|核实|找找|找)(?:一下|下|看)?(?:吧|啊|好吗)?")
_REPORT_STYLE = re.compile(
    r"(?:(?:请|需要|带上|附上|附|给我|提供|告诉我|列出|标明|要有|要|最好有|要给|查|只看|以|优先看|优先|找){0,3}"
    r"(?:最?新(?:公布|发布|更新|官方)?的?|最新一?版|权威的?|官方的?|准确的?|可靠的?|原始的?){0,3}"
    r"(?:出处|官网|官方消息|公告|结果|信息|消息|清单|链接|来源|依据|原文|资料|数据)(?:和(?:出处|来源|链接))?"
    r"(?:为准|优先|就好)?|"
    r"(?:只要|只|简要|给我|帮我|就|挑|选|说|讲){0,4}(?:[一二两三四五六七八九十1-9][个条项点篇句])?"
    r"(?:简单|简要|简短|详细|简洁|简单点|简单地)?(?:说说|说一下|讲讲|讲一下|讲|说|概括下?|介绍一下))"
    r"(?:就行|就好|就可以|即可|吧|啊|呗|好吗){0,2}")
_PUBLIC_PLACE = re.compile(
    r"(?:地点|场馆|场地|景区|城市|位置)(?:是|在|叫|为)([\u4e00-\u9fffA-Za-z0-9 ]{2,36}"
    r"(?:馆|园|站|景区|中心|广场|机场|剧院|公园|市|县|州|省|大学|校园|乐园|美术馆))")


def requested_slide_count(text):
    """只看制件动词之后及独立的总页数要求，不将输入资料页数或“第几页”当作整稿页数。"""
    from .presentation import MAX_SLIDES
    text = unicodedata.normalize("NFKC", text).casefold().replace(" ", "")
    if re.search(r"不含(?:首页|封面)|(?:首页|封面)(?:另算|单独算|不计入|不算)", text):
        raise ValueError("请说一下包含首页的总页数。")
    counts = set()
    for clause in re.split(r"[，,。；;！？!?]", _NEXT_OUTPUT.sub("，", text)):
        if _SLIDE_TARGET.search(clause):
            request = _REQUEST.search(clause)
            if not request or _NEGATED.search(clause[:request.start()]):
                continue
            fragment = "，".join(item for item in _ITEMS.split(_TARGET.split(request[1])[-1])
                                if _SLIDE_TARGET.search(item))
        elif _COUNT_CLAUSE.fullmatch(clause):
            fragment = clause
        else:
            continue
        for match in _SLIDE_COUNT.finditer(fragment):
            if (re.search(r"(?:" + _COUNT_RANGE + r"|[至到~—–.-])$", fragment[:match.start()])
                    or re.match(r"以内|以上|以下|起步", fragment[match.end():])):
                raise ValueError(f"请指定一个确切页数，含首页一共可做 1–{MAX_SLIDES} 页。")
            value = match[1].replace("两", "二")
            number = int(value) if value.isdecimal() else dict(zip("一二三四五六七八九", range(1, 10))).get(value, 0)
            if not 1 <= number <= MAX_SLIDES:
                raise ValueError(f"我能制作 1–{MAX_SLIDES} 页的简洁演示文稿，首页计入总页数。")
            counts.add(number)
    if len(counts) > 1:
        raise ValueError("听到了不同的页数，请说一下包含首页的总页数。")
    return next(iter(counts), None)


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
        for item in _ITEMS.split(fragment):
            requested = {_SUFFIXES[token] for token in _EXPLICIT.findall(item)}
            if ((deck := _SLIDE_TARGET.search(item)) and not _SLIDE_CAPABILITY.fullmatch(text)
                    and not re.match(r"(?:的|多长|多少|几页|哪种|什么样)", item)
                    and not re.search(r"(?:想学|学习|怎么|如何|教我|学会|练习)$", text[:request.start()])
                    and not re.search(r"(?:上|里|中)(?:的)?(?:内容|数据|文字|信息)", item)):
                # “关于 Excel 的演示文稿”与“介绍 PPT 的 Word 报告”都只有末尾一种输出。
                if not requested or not _EXPLICIT.search(item, deck.end()):
                    requested = {".pptx"}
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
    # “个人参观”是入馆类别，“几个人”可以是公开竞赛人数。两者只认整句，无个人资料后缀。
    if "个人" in compact:
        from src.tools.phone_public import individual_visit
        from src.tools.phone_sports import team_subject
        if individual_visit(compact):
            compact = compact.replace("个人", "散客", 1)
        elif team_subject(query):
            compact = compact.replace("个人", "人", 1)
    return not (_PRIVATE_TOPIC.search(compact) or required_files(compact))


def spoken_query(text):
    """完整匹配显式查找动词，过滤私人对象及组合操作。"""
    from src.tools.search_query import normalized_query
    match = _SPOKEN_SEARCH.fullmatch(normalized_query(text))
    if not match:
        return ""
    query = match[1].strip()
    return query if public_topic(query) and not re.search(r"[,，、；。;]|文件", query) else ""


def spoken_research(text):
    """区分要查的事实、公开地点和回答格式。未知从句不裁掉，不把整句直接拼进搜索框。"""
    from src.tools.search_query import normalized_query, weather_query
    if not isinstance(text, str) or not 3 <= len(text) <= 210 or re.search(
            r"[“”‘’<>「」\n\r…]|(?:隐私|不要|不用|不必|不许|先别|别搜|别查|等我|过会|下次再|说的是|举例)", text):
        return ""
    parts = [p.strip() for p in re.split(r"[,，。;；?!]+", normalized_query(text))]
    if not 1 <= len(parts) <= 4 or not all(parts):
        return ""
    suffix = len(parts) > 1 and bool(_SEARCH_SUFFIX.fullmatch(parts[-1]))
    if suffix:
        parts.pop()
    search = _SEARCH_HEAD.fullmatch(parts[0])
    if not search and not suffix:
        return ""
    verb, where = (search["verb"], search["where"]) if search else ("", "")
    if not (where or suffix or verb in {"检索", "搜索", "搜一搜", "搜搜", "搜一下", "搜下",
                                        "查询", "查一查", "查查", "查一下", "查下"}):
        return ""
    topic = re.sub(r"(?:吗|呢|吧|啊|呗|好吗|可以吗)$", "", search["topic"] if search else parts[0]).strip()
    if not search and (not re.search(r"为什么|怎么|有哪些|哪[里年]|多少|何时|几[年米度]|多[高长远]|是什么|是否", topic)
                       or re.search(r"你|我|他说|她说|(?:请|替|给|帮|打开|播放|修改|导出|打印|删除|运行|执行)", topic)):
        return ""
    topic = re.sub(r"^(?:网上|网络上|互联网上)的(?=.{2})", "", topic)
    # 谈论工具、连带其他动作或仅指向身边环境时，不签发公开搜索。
    if (not public_topic(topic) or weather_query(topic)
            or re.search(r"([这那](?:张|些|件|个(?!月|星期|季度|周末)|台|双|把|种|份|家|块|条|批))|手[上里]|眼前|同款|镜头[前里]|"
                         r"(?:你|我|他|她|同事|朋友)(?:说|提到|刚才|之前|发的|选的|提供)|提交|另存|写入|"
                         r"再帮|帮我|替我|告诉我|顺便|然后|顺手|并且|再查|再搜|再做|再写|记住|"
                         r"是否支持搜索|搜索引擎.{0,6}(?:功能|流程|怎么用)|^(?:查看|看一眼|一?下|搜索|查询|找一下)", topic)):
        return ""
    place = ""
    for part in parts[1:]:
        if _REPORT_STYLE.fullmatch(part):
            continue
        if not place and (public := _PUBLIC_PLACE.fullmatch(part)) and public_topic(public[1]):
            place = public[1] + " "
        else:
            return ""
    query = place + topic
    return query if public_topic(query) else ""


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
    head = re.sub(r"^((?:请你?|帮我|帮忙|替我|给我|麻烦你?|先){0,4})(?:调研|查阅|查找|查(?!询|下|一|查)|搜(?!索|一搜|一下|搜))", r"\1查询", head)
    # “把今年的假期安排查一下”仍然要求先检索，单说“把……整理成”不附加联网权限。
    head = re.sub(r"^" + _POLITE + r"(?:把|将)(.+?)(?:上网|联网)?(?:查一下|查一查|查查|查询|搜一下|搜一搜|搜索)$", r"查询\1", head)
    return spoken_query(head)


def needs_file(task):
    """对外统一返回用户是否明确请求制件。"""
    return bool(required_files(task))


def output_brief(task, artifacts):
    """将交付验收条件在写件前也告诉模型，恢复时按已落入草稿的格式更新。"""
    needed = required_files(task)
    if not needed:
        return {}
    current = {name[name.rfind("."):].casefold() for name in artifacts if "." in name}
    brief = {"required_formats": sorted(needed), "missing_formats": sorted(needed - {"file"} - current)}
    if ".pptx" in needed:
        slides = requested_slide_count(task)
        if slides:
            brief["slides_including_cover"] = slides
    return brief


def first_table_name(task, name, artifacts, criteria):
    """随身单表请求按已经约定的工作簿格式序列化原始单元格，不改名覆盖已有草稿或指定的文件。"""
    if (artifacts or criteria.get("required_files") or not isinstance(name, str)
            or not name.casefold().endswith(".csv") or required_files(task) != {".xlsx"}):
        return name
    return name[:-4] + ".xlsx"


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
