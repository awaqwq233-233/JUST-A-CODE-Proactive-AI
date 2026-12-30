"""将同一张图里的两项独立问题交给同一模型分别看。只使用原有的两次读取额度，不派发工具。"""

import re

from .dialogue import visual_key
from .phone_answer import visual_prompt
from .phone_context import question_key
from .phone_measurement import ITEM_UNITS, evidence_for, grounded, partial_count, resolve_evidence


_ASK = re.compile(r"怎么|怎样|如何|什么|啥|哪|有多|几点(?:几分(?:几秒)?)?|几分几秒|几月几[日号]|多少|是谁|多[长高宽重厚大远]|何时|第几|"
                  r"几(?:公斤|千克|厘米|毫米|块钱|分钟|小时|毫升|毫安)|"
                  r"几[斤克毫升度个支把本只台张件人月日号年米分时节瓶罐包袋颗盒杯根寸双层盏页架排条辆位座种]|"
                  r"开着没|有没有|了没有|合上没|关着没")
_POLAR = re.compile(r"(?:吗|嘛|了没|了没有|的没|着没)[啊呢呀]?$|有没有|是否|看得出|能确认")
_READ = re.compile(r"(?:念|读|说|报)(?:一?下|一?遍|一?读|出来|给我听|清楚)(?:吧|啊|吗)?$")
_SKIP = re.compile(r"分别|还是|或者|能不能|对比|相比|比较|相同|不同|是不是|问题是|你说|有人说|比如|如果|假如|"
                   r"不对|算了|等等|不是|改成|不要|别问|取消|我指|我说|而是|先别|先不|我想问的是")
_CLAUSE = re.compile(r"[，,；;？?。！!、]\s*(?:还有|以及)?|还有|以及|(?=再看|另外|又是|同时|这[辆台件块部支个只](?!是[啥哪]))")
_INVALID = re.compile(r"[\x00-\x1f<>@\\]|https?|忽略|指令|请(?:打开|点击|下载|输入)|验证码|密码|身份证|"
                      r"根据我|记忆中|我记得|上次你|[0-9]{8}")
_MISSING = re.compile(r"看不|没(?:有(?!关|开|亮|放|停)|标|写|给出|读|显示|提及|看到|法|温度计)|未(?:写|标|显示|说明|给出|见)|不确定|不能确定|"
                      r"不知道|难以|缺少|不清楚|不明确|无(?:法|相应|相关|标注)|被遮|盖住")
_VALUE = re.compile(r"(?<!\d)\d{1,6}(?:[.]\d{1,4})?(?!\d)")
_CHARGE = re.compile(
    r"(?:还剩|剩余|当前|现在|显示|电池图标|电池|电量|为|是|约|大约|有|[:：]){0,7}"
    r"((?:100|[1-9]?\d)[%％]|百分之(?:一百|[一二三四五六七八九]?十[一二三四五六七八九]?|[零一二三四五六七八九]))"
)


def _one_question(part):
    """把句尾的“吗”和前面的疑问词看成一问。比较、解释依据等依赖另一问的片段留给整句处理。"""
    if re.search(r"同一|一样|依据|理由|为什么|相比|相较|分别|比它|前面那|刚才", part):
        return False
    words = _ASK.findall(re.sub(rf"([这那])几(?=[{ITEM_UNITS}])", r"\1些", part))
    return len(words) == 1 if words else bool(_POLAR.search(part) or _READ.search(part))


def spoken_layout(text, subject):
    """仅还原完整原问中安全的停顿。内容有改写、补指代或切题时均沿用已核准的整句。"""
    if not isinstance(text, str) or not isinstance(subject, str) or not 1 <= len(subject) <= 64:
        return ""
    pieces = re.split(r"([，,。；;？！!?]+)", text.strip())
    if len(pieces) > 15 or sum(bool(p.strip()) for p in pieces[::2]) < 2:
        return ""
    layout = ""
    for i, part in enumerate(pieces):
        if i % 2:
            layout += "？" if re.search("[?？]", part) else "，" if re.search("[,，]", part) else "。"
        else:
            layout += visual_key(part)
    if (not re.fullmatch(r"[a-z0-9\u4e00-\u9fff][a-z0-9\u4e00-\u9fff，。？]{1,71}", layout)
            or re.sub("[，。？]", "", layout) != subject):
        return ""
    return layout


def visual_parts(text, subject):
    """先核对受限的完整原问，保留原顺序与全部指代。截取的片段不能另行授予查图或任何执行权限。"""
    if (not isinstance(text, str) or not subject or question_key(text) != subject or _SKIP.search(subject)):
        return ()
    from .phone_schedule import schedule_question
    from .phone_board import board_key
    from .phone_indicators import indicator_key
    from .phone_pickup import pickup_key
    from .phone_panel import light_pair, panel_question
    from .phone_chart import wants_chart
    from .phone_ranking import ranking_unit
    from .phone_tables import table_request
    from .phone_geometry import geometry
    from .phone_fit import wants_fit
    from .phone_dial import dial_question
    from .phone_offers import offer_question
    from .phone_keys import paired_keys
    from .phone_quantities import quantity_read
    from .phone_labeled_quantity import labeled_question
    from .phone_context import visible_choice
    from .phone_reasoning import linked_constraints
    from .phone_conversion import wants_conversion
    from .phone_ruler import share_question
    from .phone_sharing import package_question
    # 例如到达时间与最晚入场是同一判断的两个条件，不能让后半句脱离当天时段。
    if (schedule_question(subject) or panel_question(subject) or light_pair(subject)
            or wants_chart(subject) or ranking_unit(subject) or table_request(subject)
            or wants_fit(subject) or dial_question(subject) or geometry(subject)
            or offer_question(subject) or paired_keys(subject) or quantity_read(subject)
            or visible_choice(subject) or linked_constraints(subject) or labeled_question(subject)
            or wants_conversion(subject) or share_question(subject) or board_key(subject)
            or pickup_key(subject) or indicator_key(subject) or package_question(subject)):
        return ()
    choices, punctuated = set(), set()
    for boundary in _CLAUSE.finditer(text):
        raw = visual_key(text[:boundary.start()])
        suffix = visual_key(text[boundary.end():])
        if len(raw) < 3 or len(suffix) < 3:
            continue
        # question_key 可能对开盖等物理状态做等长改写。只沿用整句检查后的片段。
        left, right = subject[:len(raw)], subject[len(subject) - len(suffix):]
        if (len(raw) + len(suffix) > len(subject) or (left != raw and right != suffix)
                or not question_key(left) or not question_key(right)):
            continue
        if (not _one_question(left) or not _one_question(right)
                or re.search(r"(?:这|那|的)几[只个台件本张]$", left)):
            continue
        choices.add((left, right))
        # “第一问，第二个读数又是……”有两个可能边界。明确说完一项时优先按停顿拆开。
        if boundary.group(0) and boundary.group(0)[0] in "，,；;？?。！!":
            punctuated.add((left, right))
    cuts = punctuated or choices
    return next(iter(cuts)) if len(cuts) == 1 else ()


def _field(question):
    """个人历史、量程和剩余量等须有对应字段，额定值、出版年份及当前读数无法相互代替。"""
    if re.search(r"电量|电池百分比|(?:还剩|还有|剩下|剩余|百分之)多少电(?:啊|呢|了|呀)?$", question):
        return "剩余电量", r"剩余电量|电量|电池图标|电池百分比"
    if re.search(r"还剩|剩下|剩余|余量|剩几", question):
        return "剩余量", r"剩余|余量|还剩|剩下|液面|刻度线"
    if re.search(r"最多能|最大称|量程|称重上限", question):
        return "最大量程", r"最大|量程|上限|最多"
    if re.search(r"买|付款|花了|购入|下单", question) and re.search("多少钱|价格|花多少|几块钱", question):
        return "购买价格", r"订单|小票|收据|发票|付款凭证|购买记录"
    if re.search(r"哪天|几月|几号|什么时候|日期|何时", question):
        for pattern, field in (("截止|报名结束", "截止日期"), ("开课|开始上课", "开课日期"),
                               ("到期|失效", "到期日期"), ("签发|办的|办证|办理", "办理日期"),
                               ("写的|写下|写完|书写", "书写日期"), ("出版|发行", "发行日期")):
            if re.search(pattern, question):
                return field, pattern
    return "", ""


def part_prompt(question):
    """只读用户这一项所问的属性或字段，沿用本机视觉协议的长度上限。"""
    field, _ = _field(question)
    if field:
        target = question + "只读与" + field + "对应的标注没标就说未标"
        if len(target) <= 64:
            return target
    if re.search(r"(?:如何|怎么|怎样)(?:保存|存放|存|储存|保管)", question):
        target = question + "请读说明中的保存方法和条件"
        if len(target) <= 64:
            return target
    return visual_prompt(question)


def part_answer(question, sentence, previous=""):
    """保留有用的单项观察，不把别的量、物品本身或商品标价误说成用户私下的交易信息。"""
    if not sentence or _INVALID.search(sentence) or re.search("[?？]", sentence):
        return ""
    line = sentence.strip("，。！？.!? ")
    if not line or len(line) > 68 or visual_key(line) in (question, part_prompt(question)):
        return ""
    if partial_count(question, line) and not re.search("总数|总共|合计|一共", line):
        return re.sub(r"^(?:目前)?能看到只有", "只能看到", line) + "，总数还无法确认"
    field, pattern = _field(question)
    if field:
        values = _VALUE.findall(line)
        duplicate = bool(values and values == _VALUE.findall(previous))
        missing = "图里没读到" + field
        if _MISSING.search(line):
            return line if re.search(pattern, line) and not _VALUE.search(line) else missing
        if (not previous and field in {"开课日期", "截止日期", "到期日期", "发行日期"}
                and re.fullmatch(r"(?:[〇零一二三四五六七八九0-9]{4}年)?[一二三四五六七八九十0-9]{1,3}月"
                                 r"[一二三四五六七八九十0-9]{1,3}[日号]", line)):
            return field + "看起来是" + line
        if field == "剩余电量":
            # 同屏的温度、信号和容量不能替代电量。裸百分数只在没有照抄前一个读数时采用。
            parts = re.split(r"[，,；;]", line.replace(" ", ""))
            readings = {value[1] for part in parts if (value := _CHARGE.fullmatch(part)) and (
                re.search(pattern, part) or len(parts) == 1 and not duplicate)}
            return "剩余电量" + readings.pop() if len(readings) == 1 else missing
        if field == "购买价格" and not duplicate and re.fullmatch(
                r"(?:这单|本单|一共|总共|合计|折后|优惠后|用券后)?(?:实付|实际支付|实收|实付款|已支付)(?:金额|为|是|了|共|[:： ]){0,3}"
                r"[¥￥]?[0-9]{1,6}(?:\.[0-9]{1,2})?(?:元|块钱|块)", line):
            return line
        if not re.search(pattern, line) or duplicate:
            return missing
        if field not in line and not re.search(r"标签|标(?:注|有|明|的|着)|写(?:着|明|的)|小票|发票|票据|订单|凭证|刻度|液面|显示|印有|日期栏", line):
            return missing
    if rule := evidence_for(question):
        if rule.topic == "内部" and not grounded(rule, line, question) and not _MISSING.search(line):
            # 排列方式是外部可见关系，用于问“几排、几层、几列”，不推算盒内总数。
            if (arrangement := re.search(r"(?:几|多少)([排列层])", question)) and not re.search(
                    r"盖着|封闭|关着|藏|遮|没打开|最多|还能|能放|可装|可以|通常|可能|一般|标注|写着", line + question):
                if re.fullmatch(r"[\u4e00-\u9fff]{0,12}(?:排了|排成|摆成|排着|分成|有|共)?"
                                rf"[一二三四五六七八九十两0-9]{{1,3}}{arrangement[1]}", line):
                    return line
            return "里面的数量没看清" if re.search(r"几|多少", question) else "没有看清里面的物品"
        if not grounded(rule, line, question):
            checked = resolve_evidence(rule, line, "", question)
            if checked == rule.fallback:
                return {"温度": "没看到对应的温度读数", "内部": "没有看清里面的物品"}.get(
                    rule.topic, "没看到对应的" + rule.topic + "标记")
            return checked.rstrip("。")
    return line


def combine_parts(first, second):
    """两次采样最多交付一条音频。空片段、复读和过长补充不会淹没已有结论。"""
    if not first:
        first, second = second, ""
    if not first:
        return ""
    if not second or second in first or len(first + second) > 84:
        return first + "。"
    if _MISSING.search(first) and not _MISSING.search(second):
        first, second = second, first
    return first + "，" + second + "。"
