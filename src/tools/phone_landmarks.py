"""只从公开原问提取完整地标名，保留所问里程碑、值和量纲。"""

from dataclasses import dataclass
from decimal import Decimal
import re

from .phone_research import _fold, can_relay, safe_query


_NAME = r"[一-龥]{2,19}?(?:塔|楼|大厦|山|峰|顶|岭|桥|坝|水库|铁路|高铁|公路|隧道|运河|河流|机场|场馆|博物馆|剧院)"
_ASK = re.compile(
    rf"({_NAME})(?:的|是)?(哪(?:一|1)?年建成(?:的)?|何年建成|建成于哪年|有多高|多高|"
    r"(?:总高度?|海拔(?:高度)?|全长|总长度?)(?:是|有|为)?多少(?:公里|千米|米))(?:啊|呢)?")
_AMBIGUOUS = re.compile(
    r"^(?:这|那|哪|附近|本地|现在|在|帮|查|请|搜|去|如果)|"
    r"我|你|他|她|它|自己|旁边|附近|图中|画面|手机|屏幕|桌面|镜头|私人|内部|公司|地址|住址|"
    r"单位的|照片|上传|提到|听说|网上|看看|知道|帮忙|查询|文件|执行|建成|与|以及|或者|公告说|"
    r"(?:桥|楼|塔|馆|坝|路|峰|山|道|场|厦)和|[上下]周|[上本下]月|[去今明]年|[昨今明]天")
_CONDITIONAL = re.compile(
    r"拟建|预计|计划|有望|暂定|将于|尚未|未能|假如|假设|传言|谣言|辟谣|错误|有误|不实|并非|"
    r"不是|没有|可能|否认|取消|失实|改为|参考答案|网传|据称|估计|约|超过|至少|至多|大约|左右|[?？…]|\.\.\.")
_CORRECTION = re.compile(r"不实|作废|错误|传闻|误传|辟谣|谣言|传言|网传|假设|有误|假如|更正|并非|否认|不准确|被推翻")
_VALUE = r"([1-9]\d{0,5}(?:\.\d{1,4})?|0\.\d{1,4})(公里|千米|米|km|m)(?![a-zA-Z\d²³])"
_LABEL = {"全长": r"全长|总长(?:度)?", "高度": r"(?:建筑)?总高(?:度)?|(?:建筑)?高度?", "海拔": r"海拔(?:高度)?"}
_HEADING = re.compile(r"^(?:(?:[一二三四五六七八九十]|\d{1,2})[、.])?(?:工程|项目|建筑)(?:概况|简介|介绍)\s+")
_OTHER = re.compile(
    r"(?:桥面|最|平均|通行|路面|桥身|主拱)?(?:宽度?|宽处|跨径|跨度)(?:为|达|可达)?\d{1,4}(?:\.\d{1,4})?(?:米|m)|"
    r"(?:地上|地下)\d{1,3}层|(?:总)?建筑面积\d+(?:\.\d+)?万?平方米")
_PEAK = re.compile(r"([一-龥]{1,11}?(?:山脉|山|岭))([一-龥]{1,8}(?:峰|顶))")
_OTHER_PLACE = re.compile(r"另外|另一|另一个|此外还|另有|隔壁|相邻|邻近|附近|周边|相对|远处|旁边|对面|其他|对比|另处")
_AREA = r"(?:(?:本)?景区(?:总)?面积(?:约|为|约为)?\d{1,6}(?:\.\d+)?平方(?:千米|公里|米),)?"


def _description(text):
    """仅舍去定性描述或量纲不同且逐项标明的参数，不从有第二个长度、高度或改口的上下文摘数。"""
    if not text:
        return True
    if text.startswith(",") and all(_OTHER.fullmatch(word) for word in text[1:].split(",")):
        return True
    if re.search(r"\d{2,}|不|误|传闻|计划|原来|改造|另有|以上|以下|实际|只是|传说|未经|猜测|有待|存疑", text):
        return False
    return bool(re.fullmatch(r"的[一-龥]{2,8}|,(?:是|为|连接|贯穿|成为|位于)[^。!?]{1,55}|"
                             r",由[一-龥、0-9]{2,40}(?:组成|构成)", text))


@dataclass(frozen=True)
class Landmark:
    """只查具名公共地标，不让搜索结果生成下一轮检索词。"""

    name: str
    field: str
    unit: str

    def queries(self):
        """用完整专名找主题页，另一轮保留所问的事实。"""
        suffix = {"建成": "建成时间", "海拔": "海拔高度"}.get(self.field, self.field)
        words = (self.name, self.name + suffix)
        return words if all(can_relay(w) and safe_query(w) for w in words) else ()

    def priority(self, title, preview):
        """优先读具名介绍及带明示单位的资料，预览仅参与排序。"""
        key = _fold(self.name)
        if child := self.peak(title):
            return 24 if child in preview and "海拔" in preview else 7
        if key not in preview:
            return -6
        hint = r"建成于?\d{4}年|\d{4}年(?:正式)?建成" if self.field == "建成" else (
            rf"(?:{_LABEL[self.field]})(?:为|达)?{_VALUE}")
        compact = re.sub(r"\s", "", preview)
        # 只在预览内有完整具名测量短语时加权。零散的地名、附属桥梁和速度等相近单位不加分。
        measured = (self.field != "建成" and
                    re.search(rf"(?:^|[,。:、]){key}的?{hint}(?![/每])", _fold(preview[len(title):]).strip()))
        return (10 * int(key in title) + 16 * int(bool(re.search(hint, compact))) + 20 * int(bool(measured))
                - 8 * int(bool(re.search(r"攻略|打卡|推荐|排行榜|问答|一日游", title))))

    def peak(self, title):
        """只给原问中具名的父山和子峰拆分。标题须以整个父山名独立成栏，不接线路或多山列表。"""
        if self.field != "海拔" or not (parts := _PEAK.fullmatch(self.name)):
            return ""
        main, *extra = re.split(r"\s*[-_—|·]+\s*", title.strip())
        if (main != parts[1] or parts[2] in {"主峰", "最高峰", "山顶", "峰顶", "山峰", "主顶"}
                or re.search(r"[?？…]|附近|攻略|问答|路线|推荐|集合|合集|峰|顶|山|岭|比较|对比",
                             "".join(extra).replace("名山", ""))
                or _CONDITIONAL.search(_fold(title))):
            return ""
        return parts[2]

    def _peak_value(self, child, line, context):
        """省略了山名时，句内仍须逐字写明子峰和它的主从关系、实测海拔及单位。"""
        others = context.replace(self.name.removesuffix(child), "")
        if (child not in line or not line.endswith("。") or _OTHER_PLACE.search(others)
                or re.search(r"[一-龥]{2,}(?:山|岭)(?:景区|风景区)?(?![一-龥])", others)):
            return None
        text = re.sub(r"\s+", "", _fold(line))[:-1]
        hit = re.fullmatch(
            rf"{_AREA}(?:主峰|最高峰|最高处)(?:为|是)?{_fold(child)}(?:的)?海拔(?:高度)?(?:为|是|达)?"
            rf"{_VALUE}(,以[一-龥、，“”]{{2,40}}著称)?", text)
        if hit and not _CONDITIONAL.search(text[text.index(_fold(child)):]):
            return self._convert(*hit.group(1, 2))
        return None

    def measure(self, body, title):
        """在整页核对同一总量。题头可补唯一省略的主体，不能补数字、事件或单位。"""
        if self.field not in _LABEL or _CORRECTION.search(_fold(body)):
            return None
        claims, child, context = {}, self.peak(title), ""
        for sentence in re.split(r"(?<=[。！？!?])|[\r\n]+", body):
            line = sentence.strip()
            value = None
            if can_relay(line):
                value = self.measurement(line, title) or child and self._peak_value(child, line, context)
            if value:
                claims[value[0]] = line, *value
            elif child and re.search(rf"{_fold(child)}.{{0,10}}海拔.{{0,8}}\d", _fold(line)):
                return None
            elif (_fold(self.name) in _fold(line)
                  and re.search(rf"(?:{_LABEL[self.field]}).{{0,8}}{_VALUE}", _fold(line))):
                return None
            context = (context + line)[-80:]
        return next(iter(claims.values())) if len(claims) == 1 else None

    def measurement(self, raw, title):
        """完整值须直接指向主体，排除部件、问句、比较、无单位和近似值。"""
        if (self.field not in _LABEL or not raw.endswith("。") or _CONDITIONAL.search(_fold(raw))
                or _CONDITIONAL.search(_fold(title).replace("?", "").rstrip(". "))):
            return None
        key = _fold(self.name)
        text = re.sub(r"\s+", "", _HEADING.sub("", _fold(raw)))[:-1]
        values = list(re.finditer(rf"(?:{_LABEL[self.field]})(?:为|达|是)?{_VALUE}", text))
        if len(values) != 1:
            return None
        found, = values
        before, after = text[:found.start()], text[found.end():]
        if not before:
            if title.strip() != self.name:
                return None
        else:
            # 同句的处所说明可与全长、总高相连，不能从引桥、主体、附属塔或其他项目借数。
            lead = re.fullmatch(
                rf"(?:说起)?{key}(?:的|,|(?:位于|坐落于|横跨)[一-龥]{{2,22}}[,、]|"
                rf",[^,0-9]{{0,13}}(?:横跨|跨越|贯穿)[一-龥]{{2,15}}[,、])?", before)
            extra = before.partition(key)[2]
            if (not lead or text.count(key) != 1 or self.name not in raw
                    or re.search(r"支线|引桥|分段|其中|旁边|附属|主桥|隧道|塔身|主体|另一|旧桥|新桥|高楼", extra)):
                return None
        if not _description(after):
            return None
        return self._convert(*found.group(1, 2))

    def _convert(self, amount, unit):
        """只换算经结构和作用域确认的一个公制量，来源间按米比对。"""
        metres = Decimal(amount) * (1 if unit in ("米", "m") else 1000)
        if metres <= 0:
            return None
        value = metres if self.unit == "米" else metres / 1000
        spoken = f"{self.name}{self.field}{format(value.normalize(), 'f')}{self.unit}。"
        return f"距离={float(metres):.12g}", spoken


def landmark(question):
    """仅接受单个具名地标的明示事实问句，无命名主体、上下文指代或同句多问时留在原路径。"""
    if (not isinstance(question, str) or len(question) > 52 or not safe_query(question)
            or not can_relay(question)):
        return None
    # 先取原话里的地名。“三台”“五路”在数值格式化后可能丢失原有汉字。
    match = _ASK.fullmatch(question.strip(" ?？。!！"))
    if not match or _AMBIGUOUS.search(match[1]):
        return None
    name, action = match.groups()
    field = ("建成" if "建成" in action else "海拔" if "海拔" in action
             else "全长" if "长" in action else "高度")
    unit = "公里" if action.endswith(("公里", "千米")) else "米"
    return Landmark(name, field, unit)
