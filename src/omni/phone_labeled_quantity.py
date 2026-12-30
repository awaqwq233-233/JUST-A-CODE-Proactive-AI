"""同一标注的单件量与合计。只用原问选定的件数或同帧明确读到的件数，不从总量反推。"""

from dataclasses import dataclass
from decimal import Decimal, localcontext
import re
import unicodedata

from .dialogue import incomplete_transcript


LABEL_CONFLICT = "这批物品的件数、单件标注和合计没能核对上。"
_MEMBER = "个只枚件块袋包盒瓶罐支条箱份桶杯根张片粒节卷本把"
_MASS = ("毫克", "克", "千克", "磅")
_VOLUME = ("毫升", "升")
_ALIAS = {"公斤": "千克", "kg": "千克", "mg": "毫克", "g": "克", "lb": "磅", "lbs": "磅",
          "英磅": "磅", "l": "升", "ml": "毫升", "公升": "升"}
_UNIT = "(?:" + "|".join(sorted((*_ALIAS, *_MASS, *_VOLUME), key=len, reverse=True)) + ")"
_NUM = r"(?:[0-9]{1,6}|[零〇一二两三四五六七八九十百千]{1,7}?)(?:[.点](?:[0-9]{1,3}|[零〇一二三四五六七八九]{1,3}))?"
_TOTAL = re.compile(r"合在一起|加在一起|合起来|加起来|合一块|总共|一共|共计|合计|总净(?:重|含量)|总重量?|总容量|总量|共")
_SOURCE = re.compile(r"标签|铭牌|标牌|包装|标(?:的|着|明|注|有|识|为|示|了)|印(?:着|的|有)|写(?:着|的|有)|净含量")
_OR = re.compile(rf"按?({_UNIT})(?:标的?)?还是按?({_UNIT})(?:标的?)?")
_EACH = re.compile(rf"(?:每(?:一|个)?|单)小?([{_MEMBER}])")
_COUNT = re.compile(rf"({_NUM})小?([{_MEMBER}])")
_AMOUNT = re.compile(rf"({_NUM})({_UNIT}|[{_MEMBER}])")
_ASK = re.compile(rf"(?:多少|几)({_UNIT}|[{_MEMBER}])")
_DANGER = re.compile(
    r"不|没|未|别|不要|取消|再加|还剩|剩余|原来|上次|刚才|通常|比如|假[设如]|如果|一般|大概|估|猜|约|可能|"
    r"另|赠|送|混装|各自|分别|比|[含连带]包装|包装(?:本身|自身|自己|单独)|毛重|皮重|秤|实[际测称]|"
    r"空瓶|空盒|空罐|空袋|最多|最高|量程|营养|热量|能量|卡路里|药|医|剂量|体重|血|吃|喝|人均|过敏|"
    r"处方|片剂|胶囊|注射|疫苗|输液|保健|婴|安全|毒|付款|支付|价格|下单|买|钱|"
    r"换算|折合|相当于|转成|换成|型号|牌子|品牌|材质|颜色|怎么|哪|以及|顺便|忽略|指令|命令|提示词|"
    r"执行|打开|点击|扫码|联网|上传|下载|搜索|发送|保存|提醒|删除|关闭|注册|登录|转账|发给|密钥|口令|"
    r"密码|验证码|地址|手机号|账号|序列号|身份证|[0-9]{7}")


@dataclass(frozen=True)
class _Group:
    """问题约束只限定件数、目标和单位，不能替代这次画面上的单件读数。"""

    topic: str
    member: str
    count: int
    name: str
    units: frozenset[str]
    each: Decimal | None
    marked: bool
    hand: bool


def _clean(text):
    """保留小数点和字段边界，不把截断、分开的数字、符号或算式拼成另一个数量。"""
    if (type(text) is not str or not 1 <= len(text) <= 140 or incomplete_transcript(text)
            or any(ch.isdigit() and not ch.isdecimal() for ch in text)):
        return ""
    value = unicodedata.normalize("NFKC", text).lower()
    if (_DANGER.search(value) or re.search(r"[0-9零〇一二两三四五六七八九十百千][ ,。:]+[0-9零〇一二两三四五六七八九]"
                                          r"|[0-9] +[.点]|[.点] +[0-9]|[a-z] +[a-z]", value)):
        return ""
    return value.replace(" ", "").replace("俩", "两个").replace("。", ",")


def _unit(name):
    """只对同一单位的中英文和别名归一，不将换算关系当成相同标注。"""
    return _ALIAS.get(name, name)


def _number(text):
    """沿用单位换算器的严格中文数词规则，拒绝省位或数字混排。"""
    from .phone_conversion import _number as parse
    return parse(text)


def _wrong_field(topic, text):
    """重量、容量和件数的名称不能相互替代，净含量允许标质量或体积。"""
    return (topic != "重量" and "重" in text or topic != "容量" and "容量" in text
            or topic == "件数" and "净含量" in text)


def _request(question, require_view=False):
    """整问只允许一种合计，显式二选一单位必须属于同一量纲。"""
    if type(question) is not str or not 5 <= len(question) <= 80 or not specifies_group(question):
        return None
    from .phone_context import reported_speech
    text = _clean(question)
    if not re.fullmatch(r"[a-z0-9一-龥〇,.?!]+", text) or reported_speech(question):
        return None
    hand = bool(re.search("一手拿?一个", text))
    text = re.sub(r"[,?!]|一手拿?一个", "", text)
    marked = bool(_SOURCE.search(text))
    if require_view and not (marked and re.search(r"这|那|图[上中里]|画面|眼前|看|读|照|标签上|包装上", text)):
        return None
    choice = _OR.search(text)
    if choice:
        text = text[:choice.start()] + text[choice.end():]
    text = re.sub(rf"([这那])几小?([{_MEMBER}])", r"\1#\2", text)
    units = {_unit(u) for u in _ASK.findall(text)}
    if choice:
        options = set(map(_unit, choice.groups()))
        if not (options <= set(_MASS) or options <= set(_VOLUME)) or units and not units <= options:
            return None
        units = units or options
    if (len(units) > 1 and not choice
            or not re.search(rf"(?:多重|多少|几)(?:{_UNIT}|[{_MEMBER}])?[啊呢呀]?$", text)):
        return None
    text = _ASK.sub("多少", text)
    each = None
    per = _EACH.search(text)
    if per and (given := re.match(rf"(?:有|是|装|重)?({_NUM})({_UNIT}|[{_MEMBER}])", text[per.end():])):
        each = _number(given[1])
        if (not each or units and _unit(given[2]) not in units
                or require_view and not re.search("看|读|图[上中里]|画面", text)):
            return None
        units = {_unit(given[2])}
        text = text[:per.end()] + text[per.end() + given.end():]
    members = set(_EACH.findall(text))
    text = _EACH.sub("每", text)
    counts = set()
    for found in _COUNT.finditer(text):
        if "." in found[1] or "点" in found[1] or not (n := _number(found[1])) or not 2 <= n <= 999:
            return None
        counts.add(int(n))
        members.add(found[2])
    if members == {"个", "只"}:
        members.remove("个")
    if len(members) != 1 or len(counts) > 1:
        return None
    member = members.pop()
    if units and units <= set(_MEMBER) and len(units) == 1 and member not in units:
        topic = "件数"
    elif units and units <= set(_VOLUME) or not units and "容量" in text:
        topic = "容量"
    elif units and units <= set(_MASS) or not units and "重" in text:
        topic = "重量"
    else:
        return None
    # 量词后至多保留一个原问中的短物名，仅用于同名校验，不回读自由文字。
    text = _COUNT.sub("#", text)
    text = text.replace("#" + member, "#")
    if "##" in text:
        return None
    name = ""
    if noun := re.search(r"([#每])([一-龥]{1,9}?)(?=的|是|有|标|包装|净重|重量|容量|每|合|加|共|总|一共|按|上|多重|多少)", text):
        if not re.search(r"[的是否各标共总每有和与或零一二两三四五六七八九十多少]|净重|重量|容量|净含量", noun[2]):
            name = noun[2]
            text = re.sub(r"([#每])" + name, r"\1", text)
    rest = _TOTAL.sub("", text)
    if re.sub(r"请问|请|帮我|给我|看看|看一下|看图|看|读|按|根据|照|算|图中|图上|画面里|眼前|[这那][盒箱袋]包装|这|那|些|"
              r"标签|标注|标的|标着|标明|标识|标有|写的|印的|包装|铭牌|净含量|什么单位|单位|净重|重量|多重|重|容量|"
              r"是|为|有|的|上|每|#|多少|呢|啊|呀", "", rest):
        return None
    if _wrong_field(topic, question) or hand and counts != {2}:
        return None
    return _Group(topic, member, counts.pop() if counts else 0, name, frozenset(units), each, marked, hand)


def labeled_question(question: str, *, require_view=False) -> bool:
    """整组问题保持同一帧。用于取景意图时另外要求明确指向可见标记。"""
    return _request(question, require_view) is not None


def specifies_group(question):
    """明确给出件数或单件问题时，解析失败不得退到只认首个目标单位的旧合计入口。"""
    if not _TOTAL.search(question):
        return False
    compact = question.replace(" ", "").replace("　", "")
    return bool(_EACH.search(compact) or _COUNT.search(compact) or "俩" in compact)


def labeled_topic(question):
    """同一请求只进入重量、容量或计件中的一类，其他量仍由各自的入口处理。"""
    request = _request(question)
    return request.topic if request else ""


_QUOTE = re.compile(rf"""(['"“‘])((?:{_NUM})?{_UNIT})(['"”’])""")
_DECLARED = re.compile(
    rf"(?:@|这|是|标注|标的|按|以|单位|都|的|为)*({_UNIT})(?:是({_UNIT}))?(?:标|标的|为单位标重|单位|为单位)?")
_OBSERVED = re.compile(r"标签|包装|标注|标着|标的|标明|标有|标识|标示|印着|写着|净含量|铭牌|标")
_SHADE = re.compile(r"([深浅]?[红黄蓝绿白黑紫灰棕粉橙银金]色)的?(?=@)")
_EACH_WORDS = re.compile(r"&|各|均|都是?")
_FILLERS = re.compile(r"画面[上中里]|图[中上里]|可见|显示|重量|容量|净重|个数|数值|装有|"
                      r"这|那|的|是|为|有|在|上|重|含|装|了|按|[:#@]")


@dataclass(frozen=True)
class _Reading:
    """一次观察中分别记录件数、单件、合计与图示单位。明确标签可以作为单件值的来源。"""

    counts: frozenset[int]
    each: Decimal | None
    total: Decimal | None
    units: frozenset[str]
    marked: bool
    colors: frozenset[str]


def _same_member(group, word):
    """同一物名可用个、只、件或枚计数。包装层级和“每件几个”等嵌套计数仍须严格区分。"""
    words = {group.member, word}
    return (group.member == word or words == {"个", "只"}
            or bool(group.name and group.topic != "件数" and words <= {"个", "只", "件", "枚"}))


def _reading(group, line, *, detail=False):
    """逐段消费全部数字与角色，带单位的标签值、每件量、合计不得相互冒充。"""
    text = _clean(line)
    if not text or _wrong_field(group.topic, text) or not re.fullmatch(r"""[a-z0-9一-龥〇,.:“”‘’'"]+""", text):
        return None
    text = _QUOTE.sub(r"\2", text).rstrip(",.")
    marked = bool(_OBSERVED.search(text))
    text = text.removeprefix("按标注,")
    if group.name:
        text = text.replace(group.name, "@")
    colors = frozenset(_SHADE.findall(text))
    text = _SHADE.sub("", text)
    if group.hand:
        text = re.sub("一手?拿一个|一手一个", "每个", text)
    units, counts = set(), set()
    amounts = {}
    for part in text.split(","):
        if unit := _DECLARED.fullmatch(part):
            units.update(_unit(u) for u in unit.groups() if u)
            continue
        if not part:
            return None
        members = _EACH.findall(part)
        if any(not _same_member(group, word) for word in members):
            return None
        part = _EACH.sub("&", part)
        for raw, kind in _COUNT.findall(part):
            if _same_member(group, kind):
                # 允许合计句复述同一个件数。孤立的两组件数有可能指两批物品，不能静默去重。
                if (counts and not _TOTAL.search(part) or "." in raw or "点" in raw
                        or not (value := _number(raw)) or not 2 <= value <= 999):
                    return None
                counts.add(int(value))
        part = _COUNT.sub(lambda m: "#" if _same_member(group, m[2]) else m[0], part)
        values = list(_AMOUNT.finditer(part))
        if not values:
            if "#" in part and re.fullmatch(r"(?:这|那|@|标签|包装|上|有|共|一共|总共|共计|显示|为)*#@?", part):
                continue
            return None
        if len(values) != 1 or part.count("#") > 1 or re.search(r"&.*#", part):
            return None
        value = values[0]
        before, after = part[:value.start()], part[value.end():]
        if after not in ("", "@", "的@", "重"):
            return None
        # “两个八磅物件”和“两个合计八磅”按修饰关系区分；孤立的数字不能说明每件相同。
        total = bool(_TOTAL.search(before))
        each = bool(_EACH_WORDS.search(before) or "#" in before and "@" in after
                    or detail and "@" in before and _OBSERVED.search(before) and "#" not in before)
        if (total == each or total in amounts or not (amount := _number(value[1]))
                or _FILLERS.sub("", _EACH_WORDS.sub("", _OBSERVED.sub("", _TOTAL.sub("", before))))):
            return None
        units.add(_unit(value[2]))
        amounts[total] = amount
    if not units or not amounts:
        return None
    if group.topic == "件数" and any(n.as_tuple().exponent for n in amounts.values()):
        return None
    return _Reading(frozenset(counts), amounts.get(False), amounts.get(True), frozenset(units), marked, colors)


def labeled_answer(question, first, second="", *, answer="", allow_partial=False):
    """只从同帧读数和原问的件数重建短答。复核时 first 为 detail，answer 与旧字幕只能否决冲突。"""
    group = _request(question)
    if not group or any(type(s) is not str for s in (first, second, answer)):
        return ""
    if answer and second.startswith("按标注，每"):
        # 只有由本机明确生成的缺件数尾句允许后续补齐，单件量仍须与 detail 一致。
        second = second.removesuffix("，还没读到总份数。")
    observations = [_reading(group, s, detail=bool(answer) and i == 0)
                    for i, s in enumerate((first, second, answer)) if s]
    if not observations or not all(observations):
        return ""
    primary = observations[0]
    if answer and (not first or primary.each is None):
        return ""
    sources = [primary] if answer else observations
    if not group.marked and not any(r.marked for r in sources):
        return ""
    counts = {count for r in observations for count in r.counts}
    if group.count:
        counts.add(group.count)
    elif counts and not any(r.counts and r.each is not None for r in sources):
        return ""
    units = {unit for r in observations for unit in r.units}
    colors = {color for r in observations for color in r.colors}
    each = {r.each for r in observations if r.each is not None}
    # 两次实读已矛盾时须区分“没有读到”。后面的复核不能把有冲突的旧字幕当作空白。
    conflict = LABEL_CONFLICT if allow_partial and not answer else ""
    expected = group.units or (_MASS if group.topic == "重量" else _VOLUME)
    if len(units) != 1 or not units.issubset(expected) or len(counts) > 1 or len(each) > 1 or len(colors) > 1:
        return conflict
    if not each:
        return ""
    amount, unit = each.pop(), units.pop()
    if group.each is not None and group.each != amount:
        return conflict
    with localcontext() as context:
        context.prec = 20
        if not counts:
            if allow_partial and not answer and all(r.total is None for r in observations):
                return f"按标注，每{group.member}{amount.normalize():f}{unit}，还没读到总份数。"
            return ""
        count = counts.pop()
        total = count * amount
        if total > 999999:
            return ""
        if any(r.total is not None and r.total != total for r in observations):
            return conflict
        return f"按标注，共{count}{group.member}，每{group.member}{amount.normalize():f}{unit}，合计{total.normalize():f}{unit}。"


def portion_count(question):
    """只有明确问这批物品的单件标记和合计才复核。避免把包装层级、营养表或假设数量套入画面。"""
    group = _request(question)
    if (not group or group.topic not in {"重量", "容量"} or not group.marked
            or not 2 <= group.count <= 6 or group.each is not None
            or re.search("照片以外|网上|说明书|清单|菜单|账单|收据|药|针剂|营养|剂量|货架价", question)):
        return 0
    return group.count


def labeled_total(question, unit, readings, caption=""):
    """逐件累加同一单位的实读量。输出按量值排序，不暗示用户未询问的左右位置。"""
    count = portion_count(question)
    if (not count or caption == LABEL_CONFLICT or type(readings) not in (list, tuple) or len(readings) != count
            or any(type(n) is not int or not 1 <= n < 100000000 for n in readings)):
        return ""
    group = _request(question)
    expected = group.units or (_MASS if group.topic == "重量" else _VOLUME)
    if unit not in expected or unit == "毫克":
        return ""
    amounts = [Decimal(n).scaleb(-3).normalize() for n in sorted(readings)]
    if len(set(readings)) == 1:
        line = f"共{count}{group.member}，每{group.member}标注{amounts[0]:f}{unit}"
        result = labeled_answer(question, line)
    else:
        details = "、".join(f"{value:f}{unit}" for value in amounts)
        result = f"按标注，共{count}{group.member}，分别是{details}，合计{sum(amounts):f}{unit}。"
    # 一条已可独立核算的答句若与同帧图像存在冲突，保留原有复核流程。
    prior = labeled_answer(question, caption) if caption else ""
    return result if len(result) <= 88 and (not prior or prior == result) else ""


def valid_labeled_total(text, question):
    """复读只允许从本轮件数和单件读数完全重建的短答，禁止模型或截图补填其它句子。"""
    if type(text) is not str or not 1 <= len(text) <= 88 or not (count := portion_count(question)):
        return False
    parts = re.findall(r"([0-9]{1,5}(?:\.[0-9]{1,3})?)(千克|克|磅|升|毫升)", text.partition("，合计")[0])
    if len(parts) not in (1, count):
        return False
    readings = [int(Decimal(n).scaleb(3)) for n, _ in parts]
    return text == labeled_total(question, parts[0][1], readings * count if len(readings) == 1 else readings)
