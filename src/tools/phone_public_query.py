"""语音公开查询。只从已交办的话轮提取主题，混合的本机读数不进入后台任务或外发参数。"""

from dataclasses import dataclass
import re

from .phone_public import venue_query
from .phone_sports import team_subject
from .phone_weather import unclear_period, weather_request
from .search_query import normalized_query, weather_query


@dataclass(frozen=True, repr=False)
class PublicRequest:
    """query 仅供检索，task 仅含公开子句，local_read 只供前台读取，prompt 不具备执行权限。"""

    query: str = ""
    task: str = ""
    local_read: tuple = ()
    prompt: str = ""


# 对原句、去标点后的转写和旧搜索路径产生的候选关键词分别检查，不能靠删掉否定词获得许可。
_DENIED = re.compile(
    r"不许|不要|不用|先别|别(?:去|用|查|搜|联网|上网|发|访问|执行|操作)|不想|别在|先不|不准|不必|不需要|不可以|"
    r"不同意|没(?:有)?让|不能上网|不(?:要)?(?:联网|上网|查|搜)|禁止|算了|撤回|拒绝|没说|当我没说|"
    r"例子|举例|假[设如]|如果|要是|否则|不然|或者|等我|回头|晚点再|稍后|下次再|"
    r"字幕|广播|海报|广告里|电视里|录音里|背景音|纸上|牌子上|写着|上写的|屏幕上|显示[的着]|"
    r"他说|她说|听说|听见|听到|有人|别人|旁人|练习|转述|复述|翻译|这句话|怎么说|怎么读|这个词|"
    r"[\x00-\x1f\x7f<>“”「」『』‘’\x22\x60]")
_PRIVATE = re.compile(
    r"我|你|家里|同事|同学|朋友|公司内|内部|私人|收件|账户|住处|工作区|客户|工资|坐标|登录|"
    r"车牌|设备(?:唯一)?标识|定位|用户名|浏览(?:器)?(?:历史|记录)|附近的|旁边|这边|这家|那家|本机|"
    r"眼前|面前|手[上里]|摄像|相册|相片|图[里上中]|镜头[前里下中]|图片|照片|"
    r"电脑(?:还|剩|有|电)|(?:还|剩).{0,3}多少电|(?:本机|电脑|电池|手机)的?电量")
_EXTRA = re.compile(
    r"顺手|顺便|顺带|另外|然后|接着|并且|同时|查完|搜完|查好|搜好|后再|稍后|"
    r"再(?:进|去|上|用|查|搜|打开|报|读|看|告诉|登录|现在|电脑|电量|本机)|(?:以及|和|跟)(?:看看|查查|查下|现在|电脑|本机)|"
    r"提醒|转达|记一下|记住|发送|发给|发到|分享给|扫码|转账|命令|指令|执行|点击|照做|贴上|记录下来|读出来|"
    r"照.{0,10}(?:做|操作)|按.{0,8}指示|(?:读|念|寄|转|说|告诉|分享)给|(?:关掉|打开|关闭)(?:这|那|应用|窗口)|"
    r"打电话|访问链接|预订|订票|买[一二两三\d]张|预约[一二两三\d]|打包给|上报|把.+(?:拿|发|写|放|传|给)|[另换]一[家处个]")
_ONLINE = re.compile(r"上网|网上|搜|查|官网|公开|在线|联网|网站|官方|互联网|核实|核对|检索|来源|出处")
_MACHINE = re.compile(r"电脑|本机|笔记本|计算机|电池|电量|多少电|磁盘|硬盘|数据盘|处理器|内存|开机|(?i:cpu|mac)|"
                      r"现在(?:是)?几点|今天(?:周几|星期几|几月几号)")
_LINK = r"(?:顺手|顺便|顺带|另外|然后|同时|还有|以及|并且|再)"
_SPLIT = re.compile(rf"\s*(?:[,，。;；?!]\s*(?:{_LINK}|和)?|{_LINK}|和|跟)\s*")
_READABLE = {"time", "battery", "cpu", "disk", "memory", "boot"}

# 允许把站点所有者移回主题，例如“去某馆官网查，周六几点开门”。来源数和回答形式只留给后台。
_COURTESY = r"(?:请问|请你?|麻烦你?|劳驾|你?能不能|你?能否|你?可以|你?能|我想知道|我想|帮忙|帮我|给我|替我|先|直接|分别|你(?=帮|去|上|查|在))"
_SITE = r"(?:官方网站|网站|官网|官方公告|官方数据|官方资料)"
_OWNER = rf"(?P<owner>[A-Za-z0-9.\u4e00-\u9fff +\-]{{1,25}}?)(?:的)?{_SITE}上?"
_ORIGIN = (rf"(?:去|到|在|从|用|上(?!网|海))?(?P<source>网上|上网|联网|互联网上?|在线|网络上?|"
           rf"网页上?|公开(?:资料|来源|数据)|{_SITE}上?|{_OWNER})")
_SEARCH = r"查找|查询|搜一下|搜一搜|搜搜|检索|查一查|查查|搜索|查|搜"
_ACTION = rf"(?P<action>{_SEARCH}|核对|核实|确认|对照|比对|对比|比较|找找|看看|看一看|找|看|算)"
_HEAD = re.compile(rf"^(?:{_COURTESY}\s*){{0,5}}(?:{_ORIGIN}\s*)?(?:(?:帮我|给我|替我|再)\s*){{0,2}}"
                   rf"{_ACTION}(?:一下|下|看)?\s*")
_TAIL = re.compile(rf"[,，。?;! ]*(?:{_COURTESY}){{0,4}}(?:{_ORIGIN}{_ACTION}(?:一下|下)?|"
                   rf"(?:查一下|查查|核对|确认一下){_SITE})(?:行不行|可以吗|好吗|吧|呗)?$")
_STYLE = re.compile(r"[,，。?;! ]*(?:(?:请|再|你|查完|搜完|之后|查到|后|就){0,4}(?:告诉我|给我|说一下|口头告诉我|列出|附上|说明)"
                    r"(?:出处|结果|来源|链接|答案|一下|就行|真不真)?(?:就行|就好|吧)?|别打断我(?:听别的)?|两个都要|官网优先)$")
_CITATIONS = re.compile(r"[,，。?;! ]*(?:请|麻烦你?|给我|帮我){0,2}(?:查|找|给出|提供|附上|列出)"
                        r"[一二两三123](?:条|个|篇|份)(?:公开|官方|独立)?(?:来源|出处|依据|链接)")
_VENUE = r"(?:博物[馆院]|科技馆|美术馆|图书馆|天文馆|展览馆|纪念馆|剧院|公园|景区)"
_NAMED = re.compile(rf"^(?P<name>[\u4e00-\u9fff]{{2,16}}?{_VENUE})(?:的?(?:东|西|南|北|总|主|老|新|分)馆)?(?P<when>.*)$")
_OPEN = re.compile(r"开(?:[门放馆园]|到|不开)|闭[馆园]|关门|入[馆园场]|进(?:去|门|场)|检票|售票|休馆|清场|营业")
_DAY = r"(?:(?:今|明|后)天|[这本下]?(?:(?:周|礼拜|星期)[一二三四五六日天]|周末)|寒假|暑假|夏季|冬季)"
_TIMES = re.compile(rf"^(?:{_DAY})?的?(?:还|会|是|最迟|最晚|最后|正常|开始|停止|可以|能|什么时候|几点|几时|多少|到){{0,5}}"
                    r"(?:开门|开放|开馆|闭馆|关门|开到|入场|入馆|休馆|检票|售票|进场|进去|进门|清场|开不开门?|开不开放|营业)"
                    r"(?:时间|是|到|了|几时|什么时候|几点|什么|最晚|之前|以后|呢|呀|吗|嘛|来着|啊|不){0,5}$")
_MISSING = re.compile(rf"^(?:{_DAY}|最近|想去|[那这哪个一]{{1,3}}[所家座间]?|附近的?){{0,3}}"
                      rf"(?:{_VENUE}|体育馆|车站|店铺?|餐馆)")
_PUBLIC = re.compile(rf"{_VENUE}|大桥|铁路|邮政|[中全]国|研究院|大学|出版社|动物园|官方|官网|公告|公开|出处|来源")
_ASK = re.compile(r"哪|什么|多少|几[点日天年号月时分家米克]|多[高大长重远久]|是否|有没有|能不能|会不会|是不是|"
                  r"需不需要|区别|更[早晚多长]|[嘛吗]$|首次|最新|近期|暑期|发布说明|稳定版")


def public_query_guard(query):
    """旧通用检索也必须拒绝私人、指令、引述和未拆分的第二项动作。不能用此筛查代替 public_topic。"""
    if not isinstance(query, str) or not 2 <= len(query) <= 200:
        return False
    key = re.sub(r"\s+", "", normalized_query(query))
    # “同时上场”描述比赛时刻。只有整个问题都匹配公开赛制，才不把“同时”当成另一条指令。
    return bool(key and not _DENIED.search(key) and not _PRIVATE.search(key)
                and (not _EXTRA.search(key) or team_subject(query)))


def _implicit(text):
    """仅为直接问具名场馆开放时间的完整句子增加馆区和时段，地点沿用旧入口的授权校验。"""
    text = re.sub(r"^(?:请问|我想知道|麻烦问一下)", "", text)
    site = _NAMED.fullmatch(text)
    if (not site or not _TIMES.fullmatch(site["when"]) or not venue_query(site["name"] + "几点开门")
            or re.search(r"^(?:去|来|到|刚|要去|南边|进|看|有人|某|什么|哪|有个|想去)|在.{2,12}馆", text)
            or not re.search("何时|几点|几时|什么时候|什么|吗|嘛|开不开|开不开放|营业不", site["when"])):
        return ""
    return text


def _topic(text):
    """只识别完整的检索谓词和可绑定的问句，不丢弃未知从句。"""
    from src.brain.agent.phone_delivery import spoken_research

    text = text.removesuffix(",官网优先")
    if (query := spoken_research(text) or venue_query(text) or _implicit(text)) and public_query_guard(query):
        return query
    for _ in range(2):
        text = _STYLE.sub("", text)
    if citation := _CITATIONS.search(text):
        if citation.start() == 0 or citation.end() == len(text):
            fact = text[citation.end():] if citation.start() == 0 else text[:citation.start()]
            fact = re.sub(r"^(?:比较|对比|核实|核对)(?:一下|下)?", "", fact.strip(" ,，。?!？！；;"))
            if _ASK.search(fact) or _PUBLIC.search(fact):
                return fact
    head, tail = _HEAD.match(text), _TAIL.search(text)
    if bool(head) == bool(tail):
        return ""
    action = head or tail
    subject = (text[head.end():] if head else text[:tail.start()]).strip(" ,，。?!？！；;")
    if tail:
        subject = re.sub(r"^(?:我就?想知道|请问|麻烦问一下)", "", subject)
    owner = action["owner"] or ""
    if owner and (not public_query_guard(owner) or re.search(r"查|搜|看|请|去|帮|说|让|叫", owner)):
        return ""
    verb = action["action"]
    if not tail and not action["source"] and not re.fullmatch(_SEARCH, verb):
        if not (verb in {"核实", "核对"} and _PUBLIC.search(subject) or re.search("官方|官网|公告|公开", subject)):
            return ""
    parts = [p.strip() for p in re.split("[,，。;?!]", subject)]
    if not 1 <= len(parts) <= 3 or not all(parts) or any(not (_ASK.search(p) or _OPEN.search(p)) for p in parts[1:]):
        return ""
    query = owner + "".join(parts)
    return query if _ASK.search(query) or _OPEN.search(query) or _PUBLIC.search(query) else ""


def _validated(text):
    """每个候选都必须能按独立公开搜索指令重新签出同一个主题，天气与不成立的时段交回原解析器。"""
    from src.brain.agent.phone_delivery import spoken_research

    topic = re.sub(r"(?:好吗|吗|呢|吧|啊|呗)$", "", _topic(text)).strip()
    if (not 3 <= len(topic) <= 92 or not public_query_guard(topic)
            or re.match(rf"^(?:{_DAY}|什么时候|几点|几时)(?:举办|开始|结束|营业|开放|开门|闭馆)", topic)
            or weather_query(topic) or weather_request(topic) or unclear_period(topic)
            or spoken_research("查一下" + topic) != topic):
        return ""
    return topic


def _paired(text, resolve_local):
    """两个方向都尝试完整切分，只接受一个可以独立执行的本机读数与一条有公开检索依据的请求。"""
    options = {}
    for split in _SPLIT.finditer(text):
        first, second = text[:split.start()].strip(), text[split.end():].strip()
        for local, online in ((first, second), (second, first)):
            if (not _MACHINE.search(local) or not online or re.search(r"上网|联网|网上|官网|搜|先别|不要|别去|或者|如果", local)
                    or not re.search(r"查|看|读|报|告诉|多少|几[点格]|多久|多长|怎样|怎么样|如何|吗|有没有|星期几", local)):
                continue
            fields = resolve_local(local)
            if not isinstance(fields, tuple) or len(fields) != 1 or fields[0] not in _READABLE:
                continue
            if query := _validated(online):
                options[(fields, query)] = PublicRequest(query, online, (fields, local))
    return next(iter(options.values())) if len(options) == 1 else None


def public_request(text, resolve_local):
    """只用于已经通过受话人、引述、否定、操作和附件检查的语音。语义模型无权填入地名或本机字段。"""
    if not isinstance(text, str) or not 3 <= len(text) <= 132 or _DENIED.search(re.sub(r" +", "", text)):
        return None
    text = normalized_query(text)
    if not (_ONLINE.search(text) or _OPEN.search(text)):
        return None
    request = _paired(text, resolve_local) if _MACHINE.search(text) and _ONLINE.search(text) else None
    # 先识别有明确第二项的紧凑组合。单纯“查一下本机读数”不应被摘掉动词成为公开主题。
    if not request and resolve_local(text):
        return None
    if not request and (query := _validated(text)):
        request = PublicRequest(query, text)
    if request and _MISSING.search(request.query) and _OPEN.search(request.query):
        return PublicRequest(prompt="要查哪家场馆？请告诉我场馆全名和要查的日期。")
    if (request and _OPEN.search(request.query) and re.search(_VENUE, request.query)
            and len(request.task) <= 124 and not re.search("官网|官方|来源|出处", request.task)):
        # 排序偏好只交给任务大脑，不能改变查询词、限定日期、分馆或来源数量。
        return PublicRequest(request.query, request.task + ",官网优先", request.local_read)
    return request
