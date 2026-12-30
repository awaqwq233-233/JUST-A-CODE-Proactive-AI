"""从原问识别原理、标准尺寸和平均间距，只用逐字具名的正文整句作证。"""

from dataclasses import dataclass
from decimal import Decimal
import re

from .phone_research import _PROCESS, _fold, can_relay, safe_query


_NAME = r"[一-龥]{2,14}?"
_PRINCIPLE = re.compile(rf"({_NAME})的?工作原理(?:是什么|是怎样的|是怎么样的|是什么样的)?")
_STANDARD = re.compile(
    rf"((?:国际|国家)?标准)的?({_NAME})的?(?:有?多([长宽高])|([长宽高])度?(?:是|为|有)?多少(?:米|厘米|毫米)?)")
_AVERAGE = re.compile(
    rf"({_NAME})(?:和|与|到)({_NAME})(?:之间)?的?平均距离(?:是|为|有)?(?:多少(?:千米|公里|米)?|多远)")
_CONTEXT = re.compile(
    r"我|你|他|她|这|那个|个人|附近|身边|同事|家里|单位里|朋友|本机|刚才|屏幕|图片|手里|"
    r"谁|哪里|如何|怎么|查|搜|再|执行|打开|发给|还有|顺便|同时|以及|比较|区别|哪个|什么|几[个名]|"
    r"原理|时长|平均|标准|多少|姓名|地址|文件|表格|附件|联系人|老师|同学|邻居|手机上|电脑上|"
    r"公司里|老婆|老公|先生|女士|客户|私有|私人|家中|家的|村里")
_INVALID = re.compile(
    r"错误|有误|不实|不对|不正确|误解|举例|试题|答案解析|判断题|假设|假如|如果|并非|不是|谣言|说法|"
    r"传闻|谣传|辟谣|误传|过时|存疑|不适用|旧版|修正|更正|调整为|改为|已失效|新规|仅供参考|"
    r"ai(?:生成|摘要|创作|回答)|内容由.{0,8}生成|自动生成|智能摘要|未经核实|未证实|是错的|假的|不成立|"
    r"无法确认|待核实|有争议|存争议|不准确|不可信|夸大|捏造|被推翻", re.I)
_VALUE = r"([1-9]\d{0,11}(?:\.\d{1,5})?|0\.\d{1,5})(公里|千米|米|厘米|毫米|km|mm|cm|m)"
_UNIT = {"米": 1, "m": 1, "千米": 1000, "公里": 1000, "km": 1000,
         "厘米": Decimal("0.01"), "cm": Decimal("0.01"), "毫米": Decimal("0.001"), "mm": Decimal("0.001")}
_FIELD = re.compile(rf"([长宽高])度?(?:为|是|有)?{_VALUE}(?:\((?:即|合)?{_VALUE}\))?")
_DESCRIPTION = re.compile(r",(?:这样的?|这种|由此|从而|以便|便于|使得|有利于|可供)[一-龥、,]{3,65}$")
_SHIFT = re.compile(
    r"不|未|无(?:法|效|关)|另|才是|并非|应为|应是|但|却|仅|只|除外|例外|变更|原先|改成|待定|待查|"
    r"假|误|错|传说|传言|谣|猜|疑|批评|否定|不符|争议|相反|可能|估计|建议|参见|提示|点击|选购")
_MECHANISM = re.compile(r"效应|定律|感应|全反射|全内反射|干涉|传导|振动|传输|形变|相互作用|转换|转变|传递")
_LINK = re.compile(r"通过|利用|基于|采用|依靠|借助|根据|当.{2,15}时|使得?|从而|实现|用于|将.{1,14}转")
_OFF_TOPIC = re.compile(
    r"详见|请见|参考|说明书|使用指南|更多|故障|下文|如下|如图|示意图|图片|例子|可能|据称|并不|不能|"
    r"销售|价格|销量|广告|优惠|购买|营销|促销|推广|赚钱|收入|盈利|利润|教程|疑问|吗|对吗|是否|能否|也许|据说")


@dataclass(frozen=True)
class Science:
    """保留问题限定和完整名称，第二轮检索也只从这些词构成。"""

    name: str
    field: str
    qualifier: str = ""

    def queries(self):
        """把物名放在量纲前。按原问题保留工作机制、标准级别或平均值，不拼网页片段。"""
        if self.field == "工作原理":
            return self.name + self.field, self.name + " 工作原理 科普"
        if self.field == "平均距离":
            return self.name + "与" + self.qualifier + "的平均距离", self.name + " " + self.qualifier + " 平均距离"
        return self.name + self.qualifier + "尺寸", self.name + " " + self.qualifier + self.field + "度"

    def fact(self, title, rows):
        """要求原句含完整对象、限定及属性。出现异口径、多个结论或纠正说明时放弃。"""
        if _INVALID.search(title):
            return None
        result = {}
        for raw, text in rows:
            if _INVALID.search(text):
                return None
            if self.name not in text:
                continue
            if self.field == "工作原理":
                value = self._principle(text)
            elif self.field == "平均距离":
                value = self._mean(text)
            else:
                value = self._dimension(text)
            if value:
                result[value] = raw
            elif self._other_value(text):
                return None
        if len(result) == 1:
            key, = result
            return result[key], key if self.field != "工作原理" else ""
        return None

    def _other_value(self, text):
        """相关句若另有未识别的同口径数值，不能只采纳其中读得懂的一项。"""
        if self.field == "工作原理":
            return bool(re.search(rf"{self.name}的?工作原理(?:为|是|在于)", text))
        return bool((self.qualifier in text or "标准" in text) and re.search(_VALUE, text)
                    and re.search(r"平均距离" if self.field == "平均距离" else self.field, text))

    def _principle(self, text):
        """题目与解释的主语相同，并且同时出现机制和作用关系。用途、组成和某一部件都不能替代。"""
        match = re.fullmatch(
            rf"{self.name}(?:的?(?:基本)?工作原理(?:主要)?(?:是|为|在于):?|(?:主要)?(?:是)?(?=通过|利用|依靠|基于|借助))"
            r"([^?。]{7,95})", text)
        if not match:
            return ""
        body = match[1]
        if (not _LINK.search(body) or not (_PROCESS.search(body) or _MECHANISM.search(body))
                or _OFF_TOPIC.search(body) or _SHIFT.search(body)):
            return ""
        return body

    def _mean(self, text):
        """交换式间距保留两端名称和平均口径，拒绝瞬时值、最近距离及平均半径。"""
        endpoints = rf"(?:{self.name}(?:与|和|到){self.qualifier}|{self.qualifier}(?:与|和|到){self.name})"
        match = re.fullmatch(rf"{endpoints}(?:之间)?的?平均距离(?:是|为|约为|约|大约是)?{_VALUE}", text)
        return _distance(*match.groups()) if match else ""

    def _dimension(self, text):
        """只核对明确标出的各个轴向，必须附标准限定。额外轴向也须带名称和单位。"""
        head = rf"(?:{self.qualifier}的?{self.name}|{self.name}的?{self.qualifier}(?:尺寸|规格)?)"
        match = re.fullmatch(rf"{head}(?:的|为|是|:|,)?(.+)", text)
        if not match:
            return ""
        dimensions = match[1]
        if note := _DESCRIPTION.search(dimensions):
            if _SHIFT.search(note[0]):
                return ""
            dimensions = dimensions[:note.start()]
        fields = {}
        for term in re.split(r"[,、]", dimensions):
            part = _FIELD.fullmatch(term)
            if not part or part[1] in fields:
                return ""
            value = _distance(part[2], part[3])
            if not value or part[4] and value != _distance(part[4], part[5]):
                return ""
            fields[part[1]] = value
        return fields.get(self.field, "")

    def narration(self, query, raw, claim):
        """双单位规格只读所问的轴，用十进制精确换算，保留完整原句供复核。"""
        if self.field not in ("长", "宽", "高") or "(" not in _fold(raw):
            return ""
        unit = re.search(r"(毫米|厘米|米)[?？。啊呢呀]*$", query)
        if not unit:
            return ""
        value = Decimal(claim.removeprefix("距离=")) / _UNIT[unit[1]]
        return f"{self.qualifier}{self.name}{self.field}度为{format(value.normalize(), 'f')}{unit[1]}。"


def _distance(number, unit):
    """换算仅供不同原句间比较，播报保留来源单位和近似词。"""
    if not Decimal(number):
        return ""
    return "距离=" + format((Decimal(number) * _UNIT[unit]).normalize(), "f")


def science_question(question):
    """只认无歧义的单一原问。未识别的问题仍走现有普通检索。"""
    if not isinstance(question, str) or not re.search(r"工作原理|平均距离|标准", question):
        return None
    if not can_relay(question) or not safe_query(question) or len(question) > 48:
        return None
    text = _fold(question).strip(" ?。!呢啊呀")
    if match := _PRINCIPLE.fullmatch(text):
        item = Science(match[1], "工作原理")
    elif match := _AVERAGE.fullmatch(text):
        item = Science(match[1], "平均距离", match[2])
    elif match := _STANDARD.fullmatch(text):
        item = Science(match[2], match[3] or match[4], match[1])
    else:
        return None
    names = item.name + (item.qualifier if item.field == "平均距离" else "")
    if _CONTEXT.search(names) or re.search(r"与|和|以及|或者", names) or item.name == item.qualifier:
        return None
    return item if all(safe_query(word) and can_relay(word) for word in item.queries()) else None


def science_article(question, title, index, url):
    """仅接受本次授权在封闭科普词表中生成的同一目录和规范正文。标题须将原题物名独立列出。"""
    from .phone_sources import _plan, valid_article

    subject = science_question(question)
    if (not subject or subject.field != "工作原理" or not can_relay(title) or len(title) > 44
            or not valid_article(index, url)):
        return None
    plan = _plan(question)
    if not plan or plan.source != "science" or plan.topic != subject.name or index != plan.entry:
        return None
    label = re.sub(r"\s+", "", _fold(title))
    if re.fullmatch(rf"(?:\[[一-龥]{{2,8}}\]-)?{subject.name}(?:的?工作原理)?(?:[-_·|]+[一-龥]{{2,12}})?", label):
        return subject
    return None


def principle_excerpt(question, item):
    """仅在受限栏目内接纳独立的非数值定义。前后须有整句边界，整段截断时不推导条件、表格或数值。"""
    page = item.get("page") or {}
    title, body, url = page.get("title"), page.get("text"), page.get("url")
    if (page.get("status") != "read" or page.get("truncated") is not True
            or not isinstance(body, str) or len(body) != 3500 or title != item.get("title") or url != item.get("url")
            or not (subject := science_article(question, title, item.get("index_url"), url))):
        return ""
    from .phone_excerpts import _text

    rows = [(s.strip(), _text(s)) for s in re.split(r"(?<=[。！？!?])|[\r\n]+", body) if s.strip()]
    found = subject.fact(_text(title), rows)
    if not found or body.count(found[0]) != 1:
        return ""
    raw, _ = found
    before, _, after = body.partition(raw)
    if (not before.rstrip().endswith("。") or not re.match(r"\s*[^。！？!?\r\n]{3,125}。", after)
            or not re.fullmatch(r"[一-龥、,， ]{10,95}。", raw) or re.search(r"\d", _text(raw))
            or not re.search(r"通过|基于|利用|依靠|借助", _text(raw))):
        return ""
    return raw
