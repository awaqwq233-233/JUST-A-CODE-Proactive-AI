"""用当前连接里用户刚交办的公开查询承接省略主语的短问。网页、屏幕、回答和照片不能提供检索词。"""
from __future__ import annotations

from dataclasses import dataclass
import re

from .phone_followups import Continuation, Recent
from .search_query import normalized_query


_DAY = r"(?:星期|礼拜|周)[一二三四五六日天]"
_PLACE = re.compile(
    r"(?:博物馆|博物院|纪念馆|美术馆|体育馆|展览馆|图书馆|水族馆|科技馆|天文馆|海洋馆|艺术馆|文化馆|"
    r"音乐厅|剧院|展览中心|景区|景点|风景区|游乐场|公园|园|宫|寺|庙|山|塔|故居|古镇|度假区|乐园|动物园|植物园|"
    r"客运站|火车站|机场|车站|文化中心|体育中心|游客中心)$")
_FESTIVAL = re.compile(r"(?:音乐节|艺术节|电影节|戏剧节|嘉年华|车展|动漫展|博览会|演唱会|马拉松)$")
_AMBIGUOUS = re.compile(
    r"^.{0,1}$|^(?:[这那哪]|附近|本地|这里|那里|明天|今天|今年|下周|本周|查|请|搜|再|现在)|"
    r"什么|怎么|是否|哪里|私人|我|他|她|你|它|桌面|手机里|画面|图中|照片|旁边|上面|账号|单位的|"
    r"公司内|内部|聊天|住址|附近|家门口|本机|开不开|几号|或是|或者|还有|和.{2,}馆|[周星礼]期?[一二三四五六日天]|"
    r"开馆|闭馆|开门|关门|门票|价格|地址|在哪|开放|重点|介绍|提醒|查询|通知|分享|发送|文件|执行|网上|官网|上网|联网")
_OPENS = (
    r"是否开放|开不开放|开不开(?:门|馆|园)?|营不营业|(?:是否|还|会|能|有)?(?:开放|营业|开门|开馆|开园|闭馆|闭园|关门|休馆)"
    r"|(?:几点|几时|什么时候)(?:开始|停止)?(?:营业|开放|开门|开馆|开园|闭馆|闭园|关门|入场|入馆)"
    r"|(?:开放|营业|开馆|闭馆|关门|开门|入场|闭园|开园)时间|开"
)
_VISIT = (
    r"(?:门票|票价|成人票|学生票|儿童票|老人票|全价票|半价票)(?:是?多少(?:钱|元)?|价格|免费|收费)?"
    r"|(?:收不收|是否|要不要|需不需要|需要|要|用不用|怎么|如何)(?:买票|预约|收费|门票)"
    r"|个人(?:参观|入馆|入场)(?:是否|需不需要|需要|用不用|必须|需|要)(?:提前)?预约"
    r"|预约(?:方式|时间|要求|规则)|(?:要|需要)?提前预约|免费(?:开放|参观)?|收费标准"
    r"|地址|位置|在哪里|在哪儿?|怎么去|怎么走|附近的?地铁站|坐几号线|在哪[个一]?站下(?:车)?"
)
_EVENT = r"(?:今年|明年)?(?:是否|有没有|有没|会不会|已经)?(?:改期|延期|推迟|取消|举办)|(?:今年|明年)?(?:举办|开始|结束)(?:时间|地点)|(?:几点|几号|何时|什么时候)(?:开始|结束|举办)"
_SPEC = (
    r"(?:官方|原厂)?(?:(?:机身|裸机)的?(?:净重|重量|有?多重|重多少克?|重几克)|"
    r"售价|价格|定价|多少钱|重量|有多重|净重|尺寸|厚度|长度|宽度|高度|屏幕尺寸|"
    r"电池容量|容量|续航时间|续航|蓝牙版本|接口|快充功率|功率|材质|上市时间|发布时间|保修期)"
    r"(?:是?多少(?:克|毫米|元|钱|瓦|毫安时|小时)?|多长|多久|几代|是什么|怎么样)?"
)
_FIELDS = {
    "opening": _OPENS, "visit": _VISIT, "event": _EVENT, "spec": _SPEC,
}
# 只解析已公开的短查询，保留原有英文品牌的大小写和内部空格。
_FACT = re.compile(r"(?:(?P<day>" + _DAY + r")的?)?(?:还|又|是)?(?:"
                   + "|".join(f"(?P<{kind}>{expr})" for kind, expr in _FIELDS.items()) + r")[呢啊呀吗嘛吧]?[呢啊呀吗嘛吧]?$")
_LOOK = re.compile(r"^(?:那(?:么)?|还有|另外|再|顺便|接着|换到|改到|换成|改成)?(?:帮我|给我|请你?|麻烦你?)?"
                   r"(?:再|也)?(?:上网|联网|去网上|网上)?(?:查一下|查下|查一查|查查|查|搜一下|搜下|搜搜|搜|看看|确认一下|确认下)?")
_DAY_ONLY = re.compile(r"(?P<day>" + _DAY + r")[呢啊呀吗嘛]?$")
_WORDS = re.compile(r"[A-Za-z0-9\u4e00-\u9fff .+\-]{2,42}")
_FOLLOW = re.compile(r"[A-Za-z0-9\u4e00-\u9fff，,。？?!！ ]{2,42}")


@dataclass(frozen=True, repr=False)
class _Topic:
    """只含用户说过的单个公开主题、常规星期和问题维度。"""

    name: str
    day: str
    facet: str
    kind: str

    def accepts(self, kind):
        """场馆、演出和产品参数不能互相借用主语。"""
        if _PLACE.search(self.name):
            return kind in {"opening", "visit"}
        if _FESTIVAL.search(self.name):
            return kind in {"event", "visit"}
        return kind == "spec" and bool(re.search(r"[A-Za-z]", self.name) and re.search(r"\d", self.name))


def _topic(query):
    """从已经允许提交的完整查询中分出明确对象；有并列对象、时间或私有指代则不留短问语境。"""
    from src.brain.agent.phone_delivery import public_topic
    if not isinstance(query, str) or not 4 <= len(query) <= 68 or not public_topic(query):
        return None
    key = normalized_query(query)
    match = _FACT.search(key)
    if not match:
        return None
    name = key[:match.start()].strip().removesuffix("的").strip()
    if (not _WORDS.fullmatch(name) or _AMBIGUOUS.search(name)
            or re.search(r"和(?!园)|跟|以及|相比|之间|对比|^第|[这那]个|这款|上一|[上下本这]$|下周|下星期|今天|明天|昨天|后天", name)
            or re.fullmatch(r"博物馆|图书馆|美术馆|车站|机场|公园|音乐节|艺术节|马拉松|景区|展览馆", name)):
        return None
    item = _Topic(name, match["day"] or "", match[match.lastgroup], match.lastgroup)
    if item.facet == "开" and not item.day:
        return None
    if item.accepts(item.kind) and (not item.day or item.kind == "opening"):
        return item
    return None


def individual_visit(text):
    """只认可具名场馆的散客规则。保留原搜索词，拒绝带姓名、附加操作或个人资料的问句。"""
    match = re.fullmatch(
        r"([一-龥]{2,16}(?:博物馆|美术馆|科技馆|艺术馆|博物院|纪念馆|展览馆|图书馆|文化馆|天文馆|景区))"
        r"个人(?:参观|入馆|入场)(?:是否|需不需要|需要|用不用|必须|需|要)(?:提前)?预约[吗呢]?", text)
    return bool(match and "个人" not in match[1] and not _AMBIGUOUS.search(match[1])
                and not re.search("小区|住处|名字|姓名|编号|身份证|手机号|预约|前往|送到|去看", match[1]))


def venue_query(text):
    """已授权手机任务中，直接问具名公共场馆的常规开放安排时可查询。避开私人地点、转述和连带操作。"""
    if not isinstance(text, str) or len(text) > 46 or not re.search(r"开|闭馆|休馆|关门|营业|入馆|入场", text):
        return ""
    key = re.sub(r"^(?:请问|我想知道|麻烦问一下)", "", normalized_query(text))
    if (not re.fullmatch(r"[\u4e00-\u9fff]{5,32}", key)
            or not re.search(r"[吗嘛呢呀]$|几点|几时|什么时候|是否|开不开|营不营业|开不开放", key)):
        return ""
    topic = _topic(key)
    if (not topic or topic.kind != "opening" or not re.fullmatch(
            r"[\u4e00-\u9fff]{2,16}(?:博物馆|博物院|科技馆|美术馆|艺术馆|纪念馆|图书馆|水族馆|"
            r"海洋馆|天文馆|展览馆|文化馆|公园|动物园|植物园|剧院|景区|展览中心)", topic.name)
            or re.search(r"查|搜|看|问|叫|说|写|念|读|想|觉得|好像|提到|讨论|如果|假设|有个|公司|家里|小区|学校|"
                         r"这个|那个|这里|那里|[这那哪]家|旁边|前面|路边|门口|隔壁|开了|以前|刚才|例子|广告|电视|广播|"
                         r"[一这那哪][个家座间所]|听|上面|应该|活动|展览会|口令|资料|帮忙|不用|不要|别|请|私|发给|练习|转告|"
                         r"海报|新闻|网上|屏幕|视频|录音|纸上|票上|图上|地图|字幕|消息|路牌|据传|据悉|以为|可能|也许|"
                         r"外面|对面|楼下|身后|身边|名字|名称|地址|号码|密码|如下|提及|转述|重复|跟着|唱|猜猜|不许|禁止", topic.name)):
        return ""
    return topic.name + topic.day + ("开放" if topic.facet == "开" else topic.facet)


def public_context(query, job, now):
    """仅在普通网页任务已拿到编号后保留它的原始公开检索词，45 秒后失效。"""
    if job and _topic(query):
        return Recent(now + 45, query, job=job, field="public")
    return None


def public_followup(recent, text):
    """只有完整的同类问题才补主语；限定词来自用户短句，重新走正常的权限与检索检查。"""
    if (not isinstance(text, str) or recent.field != "public" or not recent.job
            or not _FOLLOW.fullmatch(text) or not (topic := _topic(recent.question))):
        return None
    key = normalized_query(text).replace(" ", "")
    head = _LOOK.match(key)[0]
    rest = key[len(head):]
    if head:
        rest = rest.removeprefix(",")
    if head == "那" and topic.kind in {"opening", "visit"}:
        rest = re.sub(r"^(?:里|边|儿)的?", "", rest)
    rest = re.sub(r"^它的?", "", rest)
    if not (re.search(r"查|搜|看看|确认|换[到成]|改[到成]", head)
            or key.endswith(("呢", "吗", "嘛", "不", "多少", "多少元", "多少钱", "在哪里", "在哪"))
            or text.rstrip().endswith(("?", "？"))
            or re.search(r"几点|几时|什么时候|怎么|如何|需不需要|要不要|是否|开不开|有没有|在哪", rest)):
        return None
    if day := _DAY_ONLY.fullmatch(rest):
        if topic.kind != "opening" or not topic.day:
            return None
        suffix = day["day"] + topic.facet
    elif detail := _FACT.fullmatch(rest):
        kind = detail.lastgroup
        if not topic.accepts(kind) or detail["day"] and kind != "opening":
            return None
        suffix = (detail["day"] or (topic.day if kind == "opening" else "")) + detail[kind]
        # 省略机身时仅同一重量维度续用部件名，换问售价、续航或明确要求裸机时不覆盖新条件。
        component = re.search(r"机身|裸机", topic.facet)
        if component and re.fullmatch(r"(?:重量|净重|有多重)(?:是?多少克?)?", suffix):
            suffix = component[0] + suffix
    else:
        return None
    phrase = topic.name + (" " if topic.name[-1].isascii() else "") + suffix
    resolved = _topic(phrase)
    if not resolved or resolved.name != topic.name:
        return None
    return Continuation("查一下" + phrase, recent, "public")
