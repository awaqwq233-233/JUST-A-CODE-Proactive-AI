"""手机视觉问答的插话判定和播放标记。所有状态限于当前连接。"""

import re
import threading
import time

from .dialogue import (abandoned_topic, greeting_answer, incomplete_transcript, playback_stop, request_body, spoken_clauses,
                       visual_key, visual_question_key)
from .phone_context import conversational_turn, question_key, reported_speech, view_question
from .phone_item_request import assistant_identity, incomplete_item, item_request, unmarked
from .phone_products import BRANDS, FAMILIES, FEATURES, TYPES, framed_item
from .phone_target import DEPTH_POSITION, normalize_target, target_position

_NOUNS = set(TYPES[0]) | {
    "电脑", "设备", "物品", "机器", "显示屏", "充电器", "处理器", "游戏机", "游戏手柄", "游戏机手柄", "手电筒",
    "东西", "产品", "苹果手机", "iphone", "ipad", "macbook", "airpods", "airpodspro", "小米手机", "华为手机",
    "家电", "洗衣机", "冰箱", "空调", "电饭锅", "电饭煲", "微波炉", "烤箱", "榨汁机", "搅拌机", "热水壶",
    "电风扇", "台灯", "风扇", "手持云台", "运动相机", "自行车", "汽车", "车", "电动车", "摩托车", "滑板车",
    "运动鞋", "跑鞋", "球鞋", "鞋子", "鞋", "眼镜", "背包", "包", "箱子", "工具", "乐器", "吉他", "玩具",
    "主机", "掌机", "一体机", "音频接口", "调音台", "耳放", "耳罩", "录音笔", "阅读器", "电子书", "电子书阅读器", "充电头",
    "充电桩", "转换器", "扩展坞", "插线板", "对讲机", "电源", "电表", "手写笔", "手写板", "琴", "音响设备",
    "智能表", "运动表", "电吉他", "电子琴", "台式机", "游戏机主机", "游戏主机", "遥控器", "遥控手柄",
    "控制器", "摇杆", "摄像机", "照相机", "相机镜头", "相机机身", "腕表", "机子", "玩意", "玩意儿",
    "笔", "圆珠笔", "钢笔", "中性笔", "铅笔", "自动铅笔", "文具", "打印笔", "绘图笔",
    "无人机", "航拍机", "稳定器", "云台", "三脚架", "望远镜", "闪光灯", "摄影灯", "行车记录仪",
    "衣服", "服装", "外套", "上衣", "衬衫", "毛衣", "卫衣", "夹克", "大衣", "羽绒服", "冲锋衣",
    "短袖", "长袖", "t恤", "裤子", "裙子", "帽子", "手套", "墨镜", "太阳镜", "球拍", "头盔",
    "口红", "唇膏", "唇釉", "化妆品", "香水", "水杯", "保温杯", "水壶", "旅行箱", "行李箱",
    "电子秤", "厨房秤", "体重秤", "台秤", "温度计", "血压计", "扫地机", "扫地机器人", "洗地机",
    "耳麦", "耳机盒", "音箱", "小推车", "推车", "婴儿车", "导航仪", "车载导航仪", "显卡", "声卡", "网卡",
}


def _names(words):
    """仅允许产品库中的完整字面词，先匹配长词以免把复合品类截短。"""
    names = {re.escape(visual_key(word)) for word in words}
    return "(?:" + "|".join(sorted(names, key=lambda value: (-len(value), value))) + ")"


_PRODUCT = _names(_NOUNS)
_BRAND_ORIENTATION = {
    "left": "左边", "right": "右边", "top": "上方", "bottom": "下方",
    "left-top": "左上角", "left-bottom": "左下角", "right-top": "右上角", "right-bottom": "右下角",
}
_BRAND_COLOR = re.compile(r"(?:深|浅|亮|暗|纯)?[红橙黄绿青蓝紫粉灰黑白金银棕橘咖]色")
_BRAND_PLACE = re.compile(r"靠[门窗墙]|脚[边下]|[左右]手(?!边)|手[里上中]|桌(?:子|面)?上")
_BRAND_MARK = re.compile(r"车标|[圆方]形?标|运动品牌|商标|logo")
_FRONT_ITEM = re.compile(r"^前(?:面|方|头)的?(?:这|那)一?[台辆件只个部把双副]")
_ITEM_WORDS = _names({"触控笔", "触屏笔", "耳罩子", "咖啡磨豆机", "磨豆机", "饮料", "汽水", "牛奶",
                      "纸巾", "瓶子", "矿泉水", "果汁", "洗面奶", "洗洁精", "零食", "滑雪板", "皮包", "手袋"})
_APPLIANCE = (r"(?:智能|便携|家用|车载|无线|桌面|厨房|商用|电动|小型|手持|迷你)?(?:空气|超声波|冷热|蒸汽|电子|电热)?"
              r"(?:清洁|清洗|干燥|烘干|净化|净水|加湿|除湿|消毒|取暖|磨豆|饮水|测温|测距|测量|剃须|"
              r"美容|按摩|搅拌|制冰|制氧|照明|养生|除螨|抽湿|供电|循环|感应|检测|检测气体|加热|过滤)"
              r"(?:机|器|壶|仪|棒|笔|计|仪器|设备|装置|灯)")
_BRAND_NOUN = re.compile(rf"{_ITEM_WORDS}|{_PRODUCT}|{_APPLIANCE}")
_MAKER = _names(set(BRANDS[0]) | set(BRANDS[0].values()) | set(FAMILIES[0]) | set(FEATURES[0])
                | {"Xbox", "DualSense", "DualShock", "PS4", "PS5", "JoyCon", "Pixel", "Redmi"})
_UNIT = r"[个台款部只副块种把件支架双辆套盏对瓶管顶]"
_MODEL_SPEC = r"(?:具体|准确|完整|详细|确切)"
_CAN = r"(?:能不能|能否|可以|能)"
_MODEL_CHECK = (r"(?:(?:看一?看|认一?认|瞧一?瞧|查一?查|搜一?搜|找一?找)看?|分得?出来?|"
                r"(?:看|瞧|认|辨认|分辨|辨别|识别|确认|确定|核对|核实|判断|鉴别|查询|搜索|查找|查|搜|找)"
                r"(?:得?出来?|得到|到|清楚?|一下|下)?)")
_MODEL_PRELUDE = re.compile(
    r"^(?:那么|那就|那(?=请|我|你|麻烦)|再)?(?:我?想(?:知道|(?:问|确认|核实)(?:一?下)?|了解|弄清楚|请你)|"
    r"请问|再问一下|请教一下|[你您](?:知道|觉得|认为)|能告诉我|你能告诉我|告诉我)?"
)
_PHOTO = r"(?:(?:现在|当前)的?)?(?:[这那](?:一?[张幅个])?)?(?:照片|图片|相片|图像|图|外形|外观)"
_MEANS = re.compile(rf"^(?:(?:拿|用|根据|按|对着|就凭|凭|通过|以(?!图搜图)){_PHOTO}(?:来|去)?|"
                    r"(?:去|到)?(?:网上|上网|联网)|拍(?:张照片|张照|一下|照))")
_MODEL_VERB = re.compile(rf"^(?:{_MODEL_CHECK}|知道|告诉我)(?=.)")
_NEW_SUBJECT = re.compile(
    r"(?:同样的?|也一样|还是一样|再来一[个件台次]|"
    r"(?:先|优先)(?:看|答|回答)[这那](?:个|一件|一个)[吧啊]?|"
    r"(?:我|现在|这次|这回|那就|再|已经|又|刚刚?){0,3}(?:"
    rf"换(?:成|到|上)?了?(?:另?一?{_UNIT}(?:新的?|别的)?(?:{_PRODUCT}|(?<=块)表)?|(?:另|这|那|左|右)一?边)了?|"
    rf"(?:拿|放|举|换|摆)了?一?{_UNIT}{_PRODUCT}(?:放|举|摆)?(?:到|在)(?:镜头前面?|画面[里中]|桌上)))"
)
_MODEL_TOPIC = re.compile(rf"那?(?:如果|要是)?(?:要说|说到|只问|再问){_MODEL_SPEC}?(?:型号|机型)呢?")
_LOCATION = re.compile(
    r"^(?:在|现在|今天|此刻)?(?:"
    r"我?(?:现在|今天|正在|这次|这回|刚刚?|又|正|在)?(?:手[里上中心](?:拿着?|握着?|捏着?|拎着?)?|拿在手[上里中]|掌心[里面]?|手持着?(?=的|[这那])|"
    r"(?:拿|举|握|捏|指)(?:着|起来)?|(?:手腕上?|身上)?(?:戴|穿)着?|手腕上?|对准|对着[你您])|"
    r"(?:折|叠|卷|收)起来|(?:折叠|展开|合上|竖放|横放)着?|"
    r"我?的?(?:眼前|面前|镜头(?:正对着|对着|正?前(?:方|面|头|边)?|下|中|里)|画面(?:中|里|上))|"
    r"(?:[你您](?:正|现在|正在)?|正在|正|现在)(?:看到|拍到|看见)|"
    r"(?:这|那)?[张幅]?(?:照片|图片|相片|图像|图)(?:里|中(?!间)|上)?(?:面)?|桌(?:子|面)?上|"
    r"(?:桌子?|柜台|台面|柜子|展示柜|货架)(?:旁边?|边上?|上面?)(?=的?[这那])|"
    rf"{DEPTH_POSITION}(?=的?[这那])|"
    r"(?:最|靠)?[左右](?:手边|边|侧|面|方|[上下]角?)?|正?中间|正中)(?:的)?"
)
# 先在“戴着的表”这类明确实物表达里补全词义，再去掉取景位置。普通表单不拥有检索许可。
_WRIST = re.compile(r"((?:戴着?|手腕上?)的|[这那]一?块)表(?=是|的|哪|什么|啥|型号|机型|具体|到底)")
_ASK_VERIFY = re.compile(rf"^(?:你|您)?{_CAN}?(?:帮忙|帮我|给我)?(?:{_MODEL_CHECK}|告诉我|说一?下)[吗么吧呗]?$")
_REQUEST_MODEL = re.compile(
    rf"(?:麻烦你?|劳驾|能不能|能否|可以|有办法|能)?(?:帮忙|帮我|给我)?再?(?:{_MODEL_CHECK}|我想知道|知道|告诉我)"
    rf"(?:它|这(?=是))?的?(?=(?:是|叫)?(?:哪一?[个款种]|什么|啥)?{_MODEL_SPEC}?(?:型号|机型|哪一?款))"
)
_POLITE_END = r"(?:好(?:不好|吗)|行(?:不行|吗)|可以吗|[呢呀啊吧吗呗])?"
_POST_VERIFY = re.compile(
    rf"(?<=型号|机型|同款|配色)(?:也|再)?(?:请你?|帮忙|帮我|给我|麻烦你?)(?:再)?{_MODEL_CHECK}{_POLITE_END}$"
)
_FIND_SAME = re.compile(
    rf"(?P<subject>[这那]{_UNIT}?{_PRODUCT}?|它)(?:也|再)?(?:{_CAN}|有办法)?(?:给我|帮忙|帮我|请你?)?"
    rf"(?:以图搜图)?(?:搜一?搜|查一?查|找一?找|搜索|搜|查|找|识别)(?:一下|下)?(?:它的)?"
    rf"(?:同款|相同型号|同型号)(?:不|{_POLITE_END})"
)
_MODEL_MODIFIER = re.compile(
    rf"^((?:请问)?[这那](?:一?{_UNIT})?)(?:(?:{_MAKER}|(?:深|浅|亮|暗|纯|磨砂)?"
    r"[红橙黄绿青蓝紫粉灰黑白金银棕橘咖]色?|透明|金属|塑料|木质|玻璃|带屏幕?|大屏|小屏|圆形?|方形?|长方形|矩形|"
    r"大号|中号|小号|小型|微型|迷你|便携式?|折叠式?|头戴式?|入耳式?|挂耳式?|运动|山地|家用|手持|新|旧|老|小|大|"
    r"降噪|有线|无线|蓝牙|双模|机械|智能|数码|电动|电子|触屏|防水|游戏|电竞|体感|"
    rf"usbc?|typec|rgb|wifi|oled|lcd|vr|ar|mini|pro)的?){{1,4}}(?={_PRODUCT})"
)


_NUMBER_BREAK = re.compile(r"(?<=[\d零〇一二两三四五六七八九十])\s*[.．,，;；。！？!?、:：…]+\s*(?=[\d零〇一二两三四五六七八九十])")
_CHANGE_TOPIC = re.compile(
    r"(?:请你|请|你)?先?(?P<stop>停一下|停一停|别说了|别讲了|别查了|停止播报|停止播放|"
    r"(?:算了)?换个(?:问题|话题)|(?:别|不用|不)数了|打住)(?:我要问|我问的是)?(?P<question>.+)"
)
_DROP_SUBJECT = re.compile(r"(?:刚才|刚刚|前面|之前|上次)(?:的|那段话|的回答|说的)(?:全|都|先)?(?:取消|作废|算了|不说了)")
_NEW_CHAT = re.compile(r"^(?:先|再)?(?:换个话题|聊聊|聊一聊|讲个|讲一讲|说说|谈谈).{1,24}$")
_RESWITCH = re.compile(r"^(?:我要问你?|我问的是|改问你?一?下|换个话题|换个问题|我再问你?)")
_ASIDE = re.compile(r"^(?:先?等一?下|先?等一?等|稍等一?下|先?等会儿?)，?我(?:要|想|再)?问(?:你(?:一?下|个问题)?|一?下)，?")


def split_number(text):
    """分句、逗号和小数点两侧的数字绝不拼成新端点或操作数。"""
    return not isinstance(text, str) or bool(_NUMBER_BREAK.search(text))


def _brand_noun(key, kind):
    """物品名完全来自本机词表。保留最长物名，不能将水杯和杯子、运动鞋和鞋误拆为两个目标。"""
    from .phone_receipt import subject_names
    key = _BRAND_MARK.sub("", _BRAND_PLACE.sub("", framed_item(key)))
    products = set(_BRAND_NOUN.findall(key)) | subject_names(key)
    products -= {"东西", "物品", "产品", "设备", "机器"}
    products = {p for p in products if not any(p != other and p in other for other in products)}
    if len(products) == 1:
        return next(iter(products))
    return kind if not products and kind in TYPES[0].values() else ""


def brand_subject(text, kind=""):
    """只构造本机提示，方位不代替原句的裁图许可。品牌目标最长 48 字节。"""
    key = visual_key(text)
    position = target_position(text)
    direction = _BRAND_ORIENTATION.get(position, "")
    if position == "unclear" and (front := _FRONT_ITEM.match(key)) and not target_position(key[front.end():]):
        # 仅本机提示保留单件物品的前方描述。图搜仍然使用原句的 unclear，不得据此裁图或外发。
        direction = front[0]
    elif position == "unclear":
        return ""
    places = set(_BRAND_PLACE.findall(key))
    if not direction and len(places) == 1:
        direction = next(iter(places)) + "的"
    noun = _brand_noun(key, kind)
    if not noun and direction and re.search(r"[这那]一?[个件台只]", key):
        noun = "物品"
    if not noun:
        return ""
    colors = set(_BRAND_COLOR.findall(key))
    color = next(iter(colors)) if len(colors) == 1 else ""
    marker = _BRAND_MARK.search(key)
    detail = "上的品牌标识"
    if unmarked(key):
        detail = "的品牌"
    elif marker:
        detail = "上的运动品牌标识" if marker[0] == "运动品牌" else "上" + marker[0] + "的品牌"
    size = "小" if "小" + noun in key else ""
    subject = direction + color + size + noun
    for target in (subject + detail, subject + "的品牌", subject, direction + noun, noun):
        if len(target.encode("utf-8")) <= 48:
            return target
    return ""


def followup_text(text, *, suspended=False):
    """只剥离明确的换题或插话前缀，停词引用、否定和复合电脑操作不得触发查询。"""
    parts = spoken_clauses(text)
    key = "".join(parts).translate(str.maketrans("換問題", "换问题"))
    if not parts or split_number(text) or incomplete_transcript(text) or _keep_reply(key):
        return ""
    # 有停顿时按分句确认第一项有权停止，第二项必须单独成立，保留其称呼和转述边界。
    cut = next((n for n in range(1, min(len(parts), 4))
                if playback_stop("，".join(parts[:n]), mobile=True)), 0)
    # 单说取消、点名后台工作或附带操作均不属于口头换题，只有下一分句明确另聊才终止旧答。
    if not cut and len(parts) == 2 and _DROP_SUBJECT.fullmatch(parts[0]):
        if _NEW_CHAT.fullmatch(parts[1]) and question_key(parts[1]):
            cut = 1
    if cut:
        stop, tail = "".join(parts[:cut]), "，".join(parts[cut:])
        question = _RESWITCH.sub("", "".join(parts[cut:]))
    elif aside := _ASIDE.match("，".join(parts)):
        stop, tail = "", aside.string[aside.end():]
        question = tail.replace("，", "")
    elif match := _CHANGE_TOPIC.fullmatch(key):
        stop, question, tail = match["stop"], match["question"], text
        if suspended and stop in ("换个问题", "换个话题"):
            # 后续只换正在聊的话题时，最早挂起的任务仍等用户确认。前后明确要求放弃则照常处理。
            if len(parts) < 3 or not abandoned_topic((parts[0], parts[-1])):
                return ""
            question = "".join(parts[1:-1])
            tail = "，".join(parts[1:-1])
    else:
        return ""
    if (reported_speech(tail) or _keep_reply(question)
            or re.search(r"查|搜", stop) and label_fields(question)):
        return ""
    if ((cut or not stop) and not re.search(r"查|搜", stop)
            and ("，" not in tail or cut and len(parts) == cut + 2 and _RESWITCH.fullmatch(parts[cut]))):
        # 查天气经常没有问号。这里只识别独立天气问句，授权和缺少城市的追问仍由手机工作会话决定。
        from src.tools.phone_weather import weather_request
        if weather_request(question):
            return question
    if question and (visual_turn(question)
                     or _ARITHMETIC.fullmatch(question) or _COUNT.fullmatch(question)
                     or question_key(question) and (conversational_turn(question) or _ordinary_question(question))):
        return question
    return ""


def followup_request(text, *, suspended=False):
    """返回独立新问题及是否结束旧答。“等一下，我要问你”只占用前台，原答仍可接回。"""
    question = followup_text(text, suspended=suspended)
    clauses = "，".join(spoken_clauses(text))
    temporary = _ASIDE.match(clauses) or re.match(r"^(?:你|请你?)?先(?:停一?下|暂停一?下)(?:，|我要问|我问)", clauses)
    return question, bool(question and not temporary)


def _label_subject(key):
    """剥离明确的取景位置，保留原话供裁图。指代可省略产品名，任何含未知动作的余句都不能通过。"""
    subject = key
    for _ in range(2):
        where = _LOCATION.match(subject)
        if not where:
            break
        subject = subject[where.end():]
    subject = re.sub(r"^我(?:的)?(?=[这那])", "", subject)
    subject = re.sub(rf"^([这那])整(?={_UNIT})", r"\1", subject)
    subject = re.sub(r"^([这那])张(?=(?:显|声|网)卡)", r"\1个", subject)
    if key != subject and not subject.startswith(("这", "那", "它")):
        return "这个" + subject
    return subject


def _label_request_key(key):
    """取景与查证动词按语义分离，仅接受一种查证动作，物品名和问题交给末尾整句语法。"""
    key = _POST_VERIFY.sub("", _MODEL_VERB.sub("", key))
    fronted = re.fullmatch(rf"把(.{{1,28}}(?:型号|机型|配色))(?:{_MODEL_CHECK}|告诉我)[吗吧]?", key)
    key = _label_subject(fronted[1] if fronted else key)
    key = re.sub(r"(?<=具体)又(?=是|哪)", "", key)
    key = re.sub(r"(?:看|认|分)得出来?(?=(?:是)?(?:什么|啥|哪一?[个款])(?:型号|机型))", "", key)
    key = re.sub(rf"(?<=型号|机型){_CAN}{_MODEL_CHECK}不$", "吗", key)
    key = re.sub(r"^(?:这|那)(个|台|部|只)?(?:是|叫)(?:什么|啥)"
                 r"(游戏机?手柄|游戏控制器|手柄|手机|鼠标|耳机|相机|键盘|平板|手表|镜头)[啊呀呢吗]?$",
                 r"这是什么型号的\2", key)
    key = re.sub(rf"({_MODEL_SPEC})的(?=型号|机型|配色)", r"\1", key)
    key = re.sub(rf"(?:有没有|你)?{_CAN}(?:帮我|帮忙|给我)?{_MODEL_CHECK}的?"
                 rf"(?=是?(?:什么|啥|哪一?[个款种])?(?:{_MODEL_SPEC})?(?:型号|机型))", "", key)
    # 先处理完整的“有没有能确认的”，再处理放在实物和型号之间的单个查证动词。
    key = _REQUEST_MODEL.sub("", key, count=1)
    key = re.sub(rf"(?<=型号|机型)你?(?:能不能|能否)(?:帮我)?{_MODEL_CHECK}$", "吗", key)
    key = re.sub(rf"(?<=型号|机型)你?(?:{_CAN}(?:帮我)?(?:{_MODEL_CHECK}|告诉我)|"
                 rf"(?:认|看|辨认|分辨)得出来?)[吗么]$", "吗", key)
    key = re.sub(r"是(?:它|这|那)家出的(?=哪一?[个款](?:型号|机型))", "是", key)
    key = re.sub(r"哪一(?=[个种])", "哪", key)
    key = re.sub(r"(?:产品|设备)(?=型号)", "", key)
    key = re.sub(r"是属于(?=哪|什么|啥)", "属于", key)
    key = re.sub(rf"是一?{_UNIT}(?=(?:什么|啥)(?:型号|机型))", "是", key)
    key = re.sub(r"(?:第?哪一?代)", "第几代", key)
    return re.sub(r"(?:什么|哪个)?(?:牌子|品牌)(?:和|的|以及)?(?=(?:什么|哪个)?(?:具体)?型号)", "", key)


_OBJECT_PLACE = re.compile(r"^(?:我?(?:脚边|脚下|[左右]手(?!边)(?:上|里|拿着?)?)|靠(?:门|墙|窗)(?:边|旁)?)(?:的)?")
_ONE_ITEM = re.compile(rf"^(?:[这那](?:一?(?:{_UNIT}|[根盒包罐袋条]))?|它)")


def _item_subject(key):
    """共用已有取景、品牌与外观词表。仅允许一个完整实物名，不能吞掉任务、私人限定语或第二物品。"""
    from .phone_receipt import everyday_object
    key = _OBJECT_PLACE.sub("", key)
    key = _label_subject(framed_item(key))
    if re.fullmatch(r"[这那]一?块表", key):
        return True
    noun = _ONE_ITEM.sub("", key)
    if not noun:
        return bool(key)
    if color := _BRAND_COLOR.match(noun):
        noun = noun[color.end():].removeprefix("的")
    noun = re.sub(r"^(?:球形|球状|圆筒形?|长条形?|扁平|方块形?)的?", "", noun)
    if modifier := _MODEL_MODIFIER.match("这个" + noun):
        noun = ("这个" + noun)[modifier.end():]
    return bool(_BRAND_NOUN.fullmatch(noun) or everyday_object(noun))


def label_fields(text):
    """只认独立的型号、代际及命名配色追问，目测颜色和一般知识问句另走普通对话。"""
    from .phone_view_only import local_view_required
    if incomplete_item(text) or local_view_required(text):
        return ()
    parts = spoken_clauses(text)
    key = "".join(parts)
    from .phone_item_intent import separate_model_question, shown_object
    if "转给" in key and not shown_object(key):
        return ()
    if separate_model_question(text):
        return ("model",)
    if (len(key) > 64 or not re.search(r"型号|机型|车型|货号|编号|配色|官方颜色|图|照片|相片|代|哪|款|什么|啥|完全一样|一模一样|完全相同", key)
            or reported_speech(text) or assistant_identity(key)):
        return ()
    from .phone_item_intent import contextual_identity, contextual_model, inferred_model
    if (item_request(key, _item_subject) == "model" or contextual_model(text, key, _item_subject)
            or inferred_model(text, key, _item_subject) or contextual_identity(text)):
        return ("model",)
    # 只对完整、无额外目的的换物分句做省略。“这是私人照片、不要上传”等限制不能被后半句覆盖。
    if len(parts) > 1 and (_NEW_SUBJECT.fullmatch(parts[0]) or _MODEL_TOPIC.fullmatch(parts[0])):
        parts = parts[1:]
    if len(parts) > 1 and _ASK_VERIFY.fullmatch(parts[-1]):
        parts = parts[:-1]
    key = "".join(parts)
    if len(parts) > 1 and parts[0].endswith("呢") and re.match(r"^(?:是)?(?:哪|什么|啥)", parts[1]):
        key = parts[0][:-1] + "".join(parts[1:])
    key = key.translate(str.maketrans("幾網體準確遊戲張攝", "几网体准确游戏张摄"))
    key = _WRIST.sub(r"\1手表", key)
    key = request_body(_MODEL_PRELUDE.sub("", key))
    if re.fullmatch(r"(?:请你|请|麻烦你|你能不能|你能|能不能|你可以|你)?(?:帮我|给我)?"
                    r"(?:(?:拿|用|把)(?:这张|这幅|这)(?:照片|图片|图|相片)(?:拿)?(?:去)?"
                    r"(?:网上|联网|上网)?(?:搜一下|搜一搜|搜索一下|以图搜图)|"
                    r"(?:去)?(?:上网|网上|联网)?(?:搜一下|搜一搜|搜索一下|搜索|搜)(?:这张|这幅|这)"
                    r"(?:照片|图片|图|相片))(?:吧|吗)?", key):
        return ("model",)
    # 图片、拍照和联网可以与委婉请求交错，但不能把附带操作当作媒介删去。
    for _ in range(2):
        means = _MEANS.match(key)
        if not means:
            break
        key = request_body(key[means.end():])
    # 单张照片也可用简短口令触发，不要求用户先指出品牌、品类或读出任何文字。
    if re.fullmatch(r"(?:请问|请你|请|麻烦你|你能不能|你能|能不能|你可以|你)?(?:帮我|给我)?"
                    r"(?:(?:去)?(?:上网|联网|网上))?(?:拿|用|根据|按|对着)?(?:这张|这幅|这)?"
                    r"(?:照片|图片|图|相片|外形|外观|拍照)?(?:帮我|给我)?"
                    r"(?:以图搜图|识图找同款|(?:搜一搜|查一查|找一找|搜索|搜|查|找|识别)(?:一下)?"
                    rf"(?:(?:这张|这幅|这)?(?:照片|图片|图|相片)(?:里|中|上)(?:面)?的?)?"
                    rf"(?:(?:这|那){_UNIT}?{_PRODUCT}?的?)?(?:同款|同型号|相同型号|具体型号))"
                    rf"(?:一下|找同款|查型号)?{_POLITE_END}", key):
        return ("model",)
    # 必须在规整位置和查证动词之前判断“能认出……不”一类的反问尾音，不能单独删末尾的“不”。
    if re.search(rf"(?:得出来?|{_CAN}{_MODEL_CHECK}).{{0,14}}(?:型号|机型)不$", key):
        key = key[:-1] + "吗"
    if _LOCATION.match(key):
        key = _label_subject(key)
    key = normalize_target(_label_request_key(normalize_target(key)))
    if re.fullmatch(rf"[这那]{_UNIT}?{_PRODUCT}?的同款[呢呀啊吗吧]?", key) or _FIND_SAME.fullmatch(key):
        return ("model",)
    # 只折叠已知品牌和外观词。不能把“只在本地看”“没有授权”当成品类前缀删掉。
    if modifier := _MODEL_MODIFIER.match(key):
        key = modifier[1] + key[modifier.end():]
    if not re.fullmatch(
        r"(?:jac|请问|请|你能看清|你知道|告诉我)?(?:那|再问一下)?"
        rf"(?:(?:这|那)(?:一?{_UNIT})?|它)?{_PRODUCT}?"
        r"的?(?:具体|准确|完整|详细|确切)?(?:到底|究竟)?(?:是|叫|属于)?(?:什么|啥|哪个|哪种|哪一?款|多少)?"
        r"(?:具体|准确|完整)?(?:(?:型号|机型)(?:和|及|跟|什么)?|第?几代|代际)?(?:官方配色名?|官方颜色名?|配色)?"
        rf"(?:到底|究竟)?(?:是|叫|分别是)?(?:什么|啥|哪个|哪一?款|多少)?的?{_PRODUCT}?(?:来着)?[呢呀啊吗么嘛吧呗]?", key):
        return ()
    fields = []
    if re.search("型号|机型|几代|代际|哪一?款", key):
        fields.append("model")
    if re.search("配色|官方颜色", key):
        fields.append("finish")
    return tuple(fields)


def scene_question(text):
    """匹配明确的全景描述请求，不截取附带桌面操作的复合指令。"""
    return bool(re.fullmatch(r"(?:请你|请|帮我)?(?:描述|说说|介绍)(?:一下)?(?:整个|当前|现在的|眼前的)?"
                             r"(?:画面|场景|环境|全景)", visual_key(text)))


def visual_turn(text):
    """当前视野、物品、品牌、全景和精确追问都必须绑定本次开口图。"""
    from .phone_brand import brand_question
    from .phone_product_question import product_question
    return bool(label_fields(text) or brand_question(text) or product_question(text)
                or view_question(text) or scene_question(text)
                or question_key(text) and visual_question_key(text))


_NARRATION = re.compile(
    r"^(?:其实|原来|看来|我猜|我估计)?(?:"
    r"[我他她]们?(?:几个|俩|两个)?(?:早就?|已经|一直|刚刚才|刚才|刚|也|还|都|终于){0,3}"
    r"(?:知道|弄明白|没想好|没决定|没发现|忘了|忘记|在考虑|在研究|在讨论|在想)|"
    r"[他她]们?(?:刚才|刚刚?|现在|一直|还|都)?(?:自己)?(?:想知道|想|在考虑)|"
    r"(?:[他她]们?(?:也|还|都)?|我(?:们|都|也|一直))(?:不清楚|不确定|不知道)|"
    r"我(?:之前|昨天|刚才)(?:看到|看见|听见)有|没人知道|(?:这|那)些.{1,10}(?:我还得|有好几))"
)
_DIRECT_REQUEST = re.compile(
    r"请问|请你|麻烦|帮我|你(?:看|说|觉得|知道|能|可以)|告诉我|我问的是|能不能|可不可以|"
    r"但(?:是)?|可是|吗$|(?<![什怎那这])么$"
)


def _keep_reply(key):
    """整句要求继续或只是在转述、讨论停词时，避免被“请你”“怎么”等泛问句规则抢走旧答。"""
    key = key.translate(str.maketrans("別說詞讀繼續問來過講", "别说词读继续问来过讲"))
    if (re.fullmatch(r"(?:说说笑笑|(?:讲讲|说说)(?:而已|罢了))[啊呀嘛啦]?", key)
            or re.search(r"我(?:不(?:是|想)|没(?:有)?)在?问你[啊呀啦]?$", key)):
        return True
    # 口述时常省去引号。“她刚问这是什么”不是当前用户在提问。
    if re.match(r"^(?:你们|你俩|大家)(?:一起|都|先|想|喜欢|要|去|在|有)", key):
        return True
    # “我知道那个是什么”的“么”属于句中疑问词，不是面向助手的请求语气。
    if _NARRATION.match(key) and not _DIRECT_REQUEST.search(key):
        return True
    # “别查了”后面可以紧跟独立问题，由 followup_text 复核，不能在此吞掉换题。
    if (re.match(r"^(?:你|请你?)?(?:先)?(?:不用|不必|不要|别)(?:替我|帮我)?"
                 r"(?:理我|接话|抢答|打断|搜|查(?!了)|记住|记下|保存|上传)", key)
            and not re.search(r"只(?:需|想|要|看|说)|但是|改成|告诉我|请问|我问的是|而是", key)):
        # “不用搜图，这是什么牌子”限制的是取证方式。只有整句可还原为单一只读问题才可插话。
        from .phone_view_only import view_only_question
        return not view_only_question(key)
    # 短引语本身可能听错。仅按明确的第三人称转述结构排除，保留直接向助手发问的句式。
    if re.fullmatch(r'(?:他|她|有人)问(?:你|我)?是不是(?:说|喊)(?:了|过)[“「"]?[\u4e00-\u9fffa-z0-9]{1,12}[”」"]?', key):
        return True
    if re.match(r"^(?:我|我现在)?不想打断你|^(?:你|请你?)?(?:不用|不要|别|不必)(?:搭理我|理我|"
                r"因为.{1,12}(?:停|打断)|停顿|停[啊呀吧])", key):
        return True
    if not re.search(r"停|[听聽]一下|别说了|意思|这个词|这句话|这几个字|怎么[写读念]", key):
        return False
    if re.fullmatch(r"(?:请你|麻烦你|请|你)?(?:别|不要|不用|不必)停(?:一下|下来|止(?:播报)?)?"
                    r"(?:继续(?:说|讲|播报))?[啊呀吧]?", key):
        return True
    # 明说“这个词”或“这几个字”时允许短问句末字错听。没有引语标记仍只认读写和释义。
    mention = re.fullmatch(r'[“「"]?(.{1,20}?)[”」"]?(?:(?:我(?:指|说|问)的是)?这(?:个词|句话|[几两二三四五六2-6]?个字)'
                           r'(?:(?:怎么|如何|是?什么)[\u4e00-\u9fff]{1,3})?|怎么(?:写|读|念)|是什么意思)[啊呀呢]?', key)
    return bool(mention and playback_stop(mention[1], interrupting=True, mobile=True))


_NUMBER = r"[零〇一二两三四五六七八九十百千万点0-9]{1,12}"
_ARITHMETIC = re.compile(rf"((?:请问|请算|帮我算一下|你能告诉我|能不能告诉我|请告诉我)?({_NUMBER})"
                         rf"(加上?|减去?|乘以?|除以?)({_NUMBER}))"
                         r"(?:呢?(?:等[于余][级級解]|(?:等[于余]|[得是]|结果是)(?:[几幾]|多少))(?:来着)?[呢啊呀吗嗎]?|呢)")
_COUNT_PREFIX = r"(?:请你|请|你?能不能|你?可以|能否|麻烦你?|你)?(?:帮我|给我)?(?:慢慢地?)?"
_COUNT_SUFFIX = r"(?:慢一?点儿?|可以吗|行吗|好吗|吧|吗)?"
_ENDPOINT = r"[一二三四五六七八九十零0-9]{1,3}"
_COUNT = re.compile(rf"{_COUNT_PREFIX}从({_ENDPOINT})(?:开始)?数到({_ENDPOINT}){_COUNT_SUFFIX}")
# 长数列要求用户明确说出两端。短音频复听只校验原来支持的二十项，不能借近音触发长播。
COUNT_LIMIT = 50
LONG_COUNT_THRESHOLD = 20
_SEQUENCE = re.compile(rf"[0-9]{{1,2}}(?:[、，][0-9]{{1,2}}){{0,{COUNT_LIMIT - 1}}}。")
_PACE = r"(?:慢慢地?|慢一?点儿?|慢些|放慢速度)"
_ORDER = r"(?:按(?:照)?顺序|依次|按顺序来|一个(?:接一|一)?个(?:地|的)?|挨个儿?)"
_COUNT_OPENING = re.compile(
    rf"(?:贾维斯|助手|jac)?(?:我想听你|我想让你|请你?|麻烦你?|你能不能|能不能|你可以|你)?"
    rf"(?:帮我|给我|替我|先|来|{_PACE}|{_ORDER}|报(?:一?个|一下)?数|数个数|念一遍数字){{0,5}}"
)
_ORAL_COUNT = re.compile(
    rf"(?P<lead>.{{0,26}}?)(?:从|由)(?P<start>{_ENDPOINT})(?:开始|起|(?:数|念|读|报)起)?"
    rf"(?:一直)?(?P<direction>往上|向上|往下|向下|往回|倒着?)?(?:数|念|读|报)到(?P<end>{_ENDPOINT})"
    rf"(?:为止|就(?:够|可以|行|好)了?)?(?:{_PACE}|(?:中间)?(?:别|不要)(?:漏|跳)(?:过|号|数|数字)?)?"
    r"(?:好不好|行不行|可以吗|好吗|行吗|吧|呀|啊|吗)?"
)
_DESCENDING = re.compile(
    rf"({_COUNT_PREFIX})(?:从|由)({_ENDPOINT})(?:开始)?(?:往下|往回|向下)?倒着?数到({_ENDPOINT})({_COUNT_SUFFIX})"
)
_ASK_MATH = re.compile(
    r"^(?:那?我?(?:顺便|临时|先)?(?:插一?句|等一?会儿?|等下|问一?下|问一?句|打个岔)[啊呀哈]?|"
    r"(?:我)?(?:说错|问错)[啦了]?(?:我)?(?:应该|是要|是想)?问|(?:那我|我|那)?(?:要是|如果)?(?:换成|改成))"
)
_MATH_CHARS = str.maketrans({"+": "加", "-": "减", "×": "乘", "÷": "除以", "=": "等于",
                             "從": "从", "數": "数", "減": "减", "於": "于"})
# 只能请求重听，所有语速、数字、否定和操作仍由整句核对。缺首数时必须已经听见完整动作。
_COUNT_ECHO = re.compile(rf"{_COUNT_PREFIX}(?:[从重同丛]({_ENDPOINT})(?:开始)?(?:数到|塑胶)|"
                         rf"[从重同丛][移宜以义](?:数到|速较))({_ENDPOINT}){_COUNT_SUFFIX}")
_REQUEST = re.compile(r"^(?:请你|请|你能不能|你能|能不能|麻烦你)?(?:帮我|给我)?(?:讲个|讲一个|说一个|解释一下|"
                      r"介绍一下|说说|告诉我|回答|算一下|从[0-9一二三四五六七八九十]+数到)")


_DIGITS = "零一二三四五六七八九"
_SMALL_NUMBERS = {str(n): n for n in range(100)}
_SMALL_NUMBERS.update({ch: i for i, ch in enumerate(_DIGITS)})
_SMALL_NUMBERS.update({"两": 2, "〇": 0})
_SMALL_NUMBERS.update({(a if a != "一" else "") + "十" + (b if b != "零" else ""): i * 10 + j
                       for i, a in enumerate(_DIGITS) if i for j, b in enumerate(_DIGITS)})


def small_number(word):
    """把 0–99 的汉字和阿拉伯数字读数统一成整数，拒绝小数和额外字符。"""
    return _SMALL_NUMBERS.get(word)


def canonical_count(text: str) -> tuple[int, ...]:
    """本地拼接和云端核对共用的输出协议。只接受整句同方向、同分隔符、没有漏号的数字序列。"""
    if not isinstance(text, str) or not _SEQUENCE.fullmatch(text):
        return ()
    words = re.split(r"[、，]", text[:-1])
    start, end = int(words[0]), int(words[-1])
    step = 1 if start <= end else -1
    numbers = tuple(range(start, end + step, step))
    separator = "，" if "，" in text else "、"
    return numbers if separator.join(map(str, numbers)) + "。" == text else ()


def _oral_count(key):
    """把完整口语计数化为标准句。前缀、方向和后缀分别核对，不从背景或多项命令抽取区间。"""
    match = _ORAL_COUNT.fullmatch(key.translate(str.maketrans("两兩〇報幫讀唸順個", "二二零报帮读念顺个")))
    if not match or not _COUNT_OPENING.fullmatch(match["lead"]):
        return ""
    start, end = small_number(match["start"]), small_number(match["end"])
    if start is None or end is None:
        return ""
    if ((match["direction"] in ("往回", "倒", "倒着") and start <= end)
            or (match["direction"] in ("往上", "向上") and start >= end)):
        return ""
    pace = "慢慢" if "慢" in key else ""
    return f"{pace}从{match['start']}数到{match['end']}"


def number_key(text):
    """识别两数间的算符和 ASR 的等号写法，小数点必须保留以免误作整数。"""
    if not isinstance(text, str):
        return ""
    spoken = re.sub(r"(?<=\d)[.．](?=\d)", "点", text)
    key = visual_key(spoken).translate(_MATH_CHARS)
    key = re.sub(r"^(?:等一下|先等等|等一等|稍等一下|打断一下|我插一句|我问一下|先问你个问题)", "", key)
    # 新的口语前缀只在剩余部分为独立算式时使用。不能从“别算、他说、换个任务”等话中摘除数字执行。
    if incomplete_transcript(text):
        if _COUNT.fullmatch(key) or _ARITHMETIC.fullmatch(key):
            return ""
    else:
        original = "".join(spoken_clauses(spoken)).translate(_MATH_CHARS)
        candidate = _ASK_MATH.sub("", original)
        if _ARITHMETIC.fullmatch(candidate):
            key = candidate
        elif descending := _DESCENDING.fullmatch(candidate):
            prefix, start, end, suffix = descending.groups()
            if _SMALL_NUMBERS.get(start, -1) <= _SMALL_NUMBERS.get(end, 100):
                return ""
            key = f"{prefix}从{start}数到{end}{suffix}"
        elif not _COUNT.fullmatch(key) and (count := _oral_count(original)):
            key = count
    # 仅阻断可能拼成整数的控制句，普通画面中列出的编号或保留了小数点的问句照常传递。
    if (split_number(spoken) or re.search(r"\d\s+\d", spoken)) and (_COUNT.fullmatch(key) or _ARITHMETIC.fullmatch(key)):
        return ""
    return key


def _review_words(text):
    """只整理近音。首遍数字可能听错，尚不能用它的跨度否决后面经核实的短区间。"""
    key = re.sub(r"[树术速处處书输竖][到造照]", "数到", number_key(text))
    return key[:-1] + "十" if key.endswith("树") else key


def count_review_key(text):
    """只构造原音复听的短数列候选，不能直接作为识别结果或触发长数列。"""
    key = _review_words(text)
    return "" if (match := _COUNT.fullmatch(key)) and not _count_range(match, LONG_COUNT_THRESHOLD) else key


def count_hint(first, scores, replay, new_scores, *, corroboration=None):
    """两次 CTC 只为 Whisper 提供复听线索，端点位置、置信和速度约束均在整句上核对。"""
    left, right = _review_words(first), count_review_key(replay)
    a, b = _COUNT.fullmatch(left), _COUNT.fullmatch(right)
    if (not a or not b or len(scores) != len(left) or len(new_scores) != len(right)
            or not all(0 <= p <= 1 for seq in (scores, new_scores) for p in seq)
            or ("慢" in left) != ("慢" in right) or not number_answer(right)):
        return ""
    for pos in (1, 2):
        start, end = b.span(pos)
        strength = min(new_scores[start:end])
        if not strength >= .60:
            return ""
        if a[pos] != b[pos]:
            start, end = a.span(pos)
            previous = min(scores[start:end])
            if previous >= .60 or strength <= previous:
                return ""
            if min(new_scores) < .5 or sum(new_scores) < .83 * len(new_scores):
                # 首遍数字很弱且重听的动词也不清，要求第三遍整句和数字均能独立确认。
                if (not corroboration or count_review_key(corroboration[0]) != right
                        or count_hint(replay, new_scores, *corroboration) != right):
                    return ""
    return right


def corroborated_count(text, hint):
    """首遍没听清动作时只允许复听已有数字的短句，绝不改动明确的端点、顺序或语速。"""
    key = count_review_key(text)
    match = _COUNT.fullmatch(hint) if isinstance(hint, str) and len(hint) <= 24 else None
    echo = _COUNT_ECHO.fullmatch(key)
    if not match or not echo or ("慢" in key) != ("慢" in hint) or not _count_range(match, LONG_COUNT_THRESHOLD):
        return ""
    start, end = (_SMALL_NUMBERS.get(value) for value in match.groups())
    first, last = echo.groups()
    if _SMALL_NUMBERS.get(last) == end and (_SMALL_NUMBERS.get(first) if first else 1) == start:
        return number_answer(hint)
    return ""


def _count_range(match, limit):
    """只接受合法读数，两端都计入上限。单项零也属于非空区间。"""
    start, end = (small_number(part) for part in match.groups())
    if start is None or end is None or abs(end - start) >= limit:
        return ()
    step = 1 if start <= end else -1
    return range(start, end + step, step)


def number_answer(text):
    """独立的短数列与两数整算可直接核对。只认 0–99 的明确整数，不求值用户表达式。"""
    key = number_key(text)
    if match := _COUNT.fullmatch(key):
        numbers = _count_range(match, COUNT_LIMIT)
        if not numbers:
            return ""
        separator = "，" if "慢" in key else "、"
        return separator.join(map(str, numbers)) + "。"
    expr = _ARITHMETIC.fullmatch(key)
    if not expr:
        return ""
    a, b = _SMALL_NUMBERS.get(expr[2]), _SMALL_NUMBERS.get(expr[4])
    if a is None or b is None:
        return ""
    op = expr[3][0]
    if op == "除" and (not b or a % b):
        return ""
    result = a + b if op == "加" else a - b if op == "减" else a * b if op == "乘" else a // b
    return f"{a}{expr[3]}{b}等于{result}。".replace("-", "负")


def matches_calculation(transcript, expected):
    """语音专属字幕只可给出相同结果或同一算式，不接受附带续数、反问或其他断言。"""
    key = number_key(transcript)
    parts = key.split("等于")
    if len(parts) > 2:
        return False
    if len(parts) == 2 and parts[0] and number_answer(parts[0] + "等于几") != expected:
        return False
    result = re.sub(r"^(?:答案|结果)?(?:是|为)?", "", parts[-1])
    raw = result.removeprefix("负")
    if raw in _SMALL_NUMBERS:
        result = result[:-len(raw)] + str(_SMALL_NUMBERS[raw])
    return result == expected.split("等于")[-1].rstrip("。")


def spoken_question(text):
    """只为已确认的短问句生成有界纯文本。精确的算式可消除句末“等余级”同音歧义。"""
    if incomplete_transcript(text):
        return ""
    key = number_key(text)
    plain = question_key(key)
    if not plain:
        return ""
    if match := _ARITHMETIC.fullmatch(key):
        return match[1] + "等于几"
    if match := _COUNT.fullmatch(key):
        # 引用式提问容易被模型原样复读，改为明确要求列出内容，保留两个原始端点。
        return f"请依次列出从{match[1]}到{match[2]}的所有整数"
    return plain if directed_turn(text) else ""


# 知识题只保留“的某个属性是什么”这类关系，不保留人名、完整上句、原回答或工具许可。
_PUBLIC_FACT = re.compile(
    r"(?:请问|告诉我|我想知道)?(?P<subject>[a-z0-9\u4e00-\u9fff]{2,10}?)"
    r"(?P<relation>的(?P<attribute>[\u4e00-\u9fff]{1,7}?)(?:是(?:什么|谁|多少|哪[里儿]|"
    r"哪一?[个座位种条](?:城市|国家|地方|地区|省份|语言|河流|作家|科学家)?)|"
    r"叫(?:什么|什么名字)|在(?:哪里|哪儿)|有(?:多[大高长重远深]|多少)))[啊呢呀]?"
)
_NEW_ENTITY = re.compile(r"(?:那么?|换成|如果是|那如果是)?(?P<subject>[a-z0-9\u4e00-\u9fff]{2,10})呢[啊呀]?")
_NOT_ENTITY = re.compile(
    r"^[小老阿][\u4e00-\u9fff]$|我|你|您|他|她|它|谁|这|那|的|在|没|不|别|想|说|问|先|现在|怎么|什么|可以|一下|"
    r"爸|妈|哥|姐|弟|妹|同事|老板|同学|朋友|家人|老师|旁边|东西|今天|昨天|明天|刚才|上回|"
    r"天气|气温|电量|内存|任务|后台|网站|搜索|查|报告|文档|文件|打开|播放|取消|停止|暂停|继续|接着|"
    r"手机|电脑|摄像|画面|眼前|照片|密码|地址|住址|号码|身份|隐私|账号|位置|联系方式|电话|姓名|年龄|生日|"
    r"账户|余额|验证|工资|婚姻|住处|家庭|病历|病情|钥匙|密钥|银行卡|邮箱|订单|快递|用户|口令"
)


def _entity_family(subject):
    """复用离线地名表区分国家、省份与城市，其余只承接具有相同词尾的名词，如不同的几何图形。"""
    from src.tools.weather_places import REGIONS, WORLD
    if subject == "中国" or any(place[-1] == subject for place in WORLD.values()):
        return "country"
    if subject in REGIONS:
        return "region"
    if subject in WORLD or any(subject in region for region in REGIONS.values()):
        return "city"
    return subject[-1]


def fact_relation(text):
    """只记录一个只读关系与实体类别，多问、控制、视觉或工具上下文不进入本函数的续问范围。"""
    if incomplete_transcript(text) or "的" not in text or len(spoken_clauses(text)) != 1:
        return None
    match = _PUBLIC_FACT.fullmatch(question_key(text))
    if not match or _NOT_ENTITY.search(match["subject"]) or _NOT_ENTITY.search(match["attribute"]):
        return None
    return _entity_family(match["subject"]), match["relation"]


def fact_followup(text, previous, now):
    """只有同类对象的独立省略问句可以补回已听到的关系，补全结果仅交给普通问答。"""
    if not previous or now > previous[0] or incomplete_transcript(text) or len(spoken_clauses(text)) != 1:
        return ""
    match = _NEW_ENTITY.fullmatch(question_key(text))
    if not match or _NOT_ENTITY.search(match["subject"]) or _entity_family(match["subject"]) != previous[1]:
        return ""
    question = match["subject"] + previous[2]
    if visual_turn(text) or visual_turn(question) or spoken_question(question) != question:
        return ""
    return question


_COMPOSE = re.compile(
    r"^(?:请你?|你能不能|能不能|能否|可不可以)?(?:"
    r"(?:帮我|帮忙|替我|给我)(?:编|编写|写|构思|想|取|起|拟|推荐)?(?:[一两二三四五几]|来一)?[个句段条首篇种].{1,24}"
    r"(?:故事|笑话|谜语|例子|祝福|祝福语|台词|建议|想法|点子|标题|诗|名字|说法)|"
    r"(?:帮我|帮忙|替我|给我)(?:写|拟|起草)(?:一?[封段篇首条份])(?:.{0,12}(?:信|致辞|祝词|祝福语|短诗|文案|发言稿))|"
    r"给.{1,12}(?:想|取|起|拟).{0,12}(?:名字|名称|标题|口号))"
    r"[吧啊吗呀]?$"
)
_REPHRASE = re.compile(
    r"^(?:请你?|你|麻烦你?|先)?(?:"
    r"换(?:句话|一种说法|个说法|种说法)(?:再)?(?:给我)?(?:解释|说明|讲|说)(?:一下|一遍)?.{0,28}|"
    r"(?:用|换成)(?:更|比较|非常)?(?:简单|通俗|浅显|直白|专业|生动)(?:点|一点)?的?(?:话|语言|方式)"
    r"(?:再)?(?:给我)?(?:解释|说明|讲|说).{0,28}|"
    r"(?:跳过|略过|省略).{1,12}(?:直接|接着)?(?:说|讲|读|念).{0,18}|"
    r"(?:把|将)?(?:你)?(?:刚才|刚刚|前面|之前|上一).{0,22}"
    r"(?:重说|重讲|再说|再讲|重新|漏听|没听清|没听明白|没听懂|叫什么).{0,10}|"
    r"(?:不对|错了)我(?:刚才|刚刚)?让你(?:说|讲|读|念|解释|回答)的?是.{1,20}|"
    r"我想听(?:一?个|一?段).{1,12}(?:版本|解释|说法)[啊吧呀]?|"
    r"我想听得?(?:更|再|稍微)(?:生动|流畅|简洁|明白|具体|详细).{0,12}|"
    r"(?:再)?从(?:头|一开始).{0,16}(?:说|讲|读|念|讲述)(?:一遍|一回|一次)?[吧啊]?|"
    r"(?:纠正|更正)一下.{1,12}(?:应该|念作|读作|改成|改为|才是).{1,16})$"
)
_ORAL_QUESTION = re.compile(
    r"(?:换乘|转乘|乘坐|转坐|换|坐|搭)(?:哪一?[路条班趟]|几号线)|(?:在|到)哪一?站(?:换|转)车?|"
    r"(?:还)?来得及吗[啊呀呢]?$|(?:一般|通常)(?:要|得)?多久.{1,10}一?次[啊呀呢]?$|"
    r"^(?:是|最早是?|到底是?|究竟是?|当初是?|那么?是?)?(?:谁|哪一?位.{0,8})(?:最早|最先|首先|第一次|率先)?"
    r"(?:发现|发明|提出|证明|写|创作|制作|设计|创立|建立|创建|建造|修建|制定|导演|扮演|演唱|发表|命名|获得)"
    r"(?:了|的)?[a-z0-9\u4e00-\u9fff]{1,28}$|"
    r"^(?:(?:这个|那个|刚才的)?(?:故事|问题|现象|实验)的)?(?:具体|根本|主要)?"
    r"(?:原因|原理|区别|结果|结局|理由|举例|下一步|解决办法)呢[啊呀]?$|"
    r"^(?:刚才|你刚才|这个|那个|刚才的)?(?:故事|讲解|解释)?(?:说|讲|读|念)到哪[里儿]?了[呢呀啊]?$|"
    r"(?:有何|有啥|有什么)(?:区别|差别|差异|不同|影响|关系|联系|建议|讲究|作用|用处|意义|关联|好处|坏处)|"
    r"(?:哪一?种|什么样的).{0,10}(?:比较|更|最)?(?:方便|合适|适合|实用|好用|划算)[呢呀啊]?$|"
    r"(?:属于|算是?|归入)哪一?[种类科属].{0,12}$|"
    r"(?P<verb>算|应?该|需?要|值|用|会|能|合适|属于)不(?P=verb).{1,18}$|"
    r"(?:会|有|能|可以|应该|适合|属于).{1,16}不[呀啊呢]?$|(?:多久|多长时间|哪里|哪儿|哪一年|何时|何处)[啊呀呢]?$|"
    r"(?:说说|讲讲|解释|介绍|聊聊|告诉我)(?:一下)?(?:什么叫|啥叫|什么是|啥是)|"
    r"(?:比|相比).{1,12}(?:高|长|大|多|小|短|重|远|难|容易)[些点]?吗$|"
    r"(?:经过|需要|完成|分为|分成|包括|包含|用到)几[道步个项种次]|"
    r"算.{1,12}还是算.{1,12}$|^[a-z0-9\u4e00-\u9fff]{1,16}(?:怎么|为什么|如何|为何).{1,18}$"
)
_CHAT_REQUEST = re.compile(
    r"^(?:(?:咱们?|我们?|先)?不(?:说|聊|看).{1,10}了|(?:这些|那些)?都?不重要了|换个话题)?"
    r"(?:请你?|帮我|给我|你能|能不能|先|再|那就){0,3}(?:推荐|来|说|讲|介绍)(?:另?一|两|几)?[个条部本首段种].{0,8}"
    r"(?:电影|故事|笑话|谜语|诗|书|小说|动画片|冷知识|小知识|常识|科普|建议)(?:吧|吗|呗)?$"
)
_TELL_REQUEST = re.compile(
    r"^(?:请你?|帮我|给我|你能|能不能|先|再|那就){0,3}(?:"
    r"(?:从头(?:到尾|讲到尾)|从开头到结尾|完整地?|系统地?|详细地?|一步一步地?|逐[个项步条]|依次|分别|"
    r"分(?:成)?[一二三四五六七八九十两几0-9]{1,2}[个步段点条]步?)(?:给我|帮我)?"
    r"(?:讲述?|讲解|讲讲|说明|说说|说|分析|解释|介绍|比较|回答).{2,36}|"
    r"(?:讲讲|讲一讲|讲述|讲解|说说|说一说).{2,32}|"
    r"(?:接着|继续)(?:给我)?(?:讲|说)(?:另一个|一?个新的|别的|不同的).{0,10}(?:故事|笑话|谜语))"
    r"[呢吗吧啊呀]?$"
)
_GREETING = r"(?:早安|早上好|上午好|午安|下午好|晚上好|晚安|新年好|生日快乐)"
_SPOKEN_WISH = re.compile(
    rf"^(?:(?:我(?:就|现在|还)?)?想听听?(?:你(?:给我|跟我|对我|向我)?(?:说|念|读|讲))?|"
    rf"我(?:想|希望)(?:你|让你|请你)(?:给我|跟我|对我)?(?:说|念|读|讲)|我(?:需要|想要)|"
    rf"(?:请你?|麻烦你?|你|给我|帮我|为我|对我|跟我){{0,3}}(?:给我|送我|说|来|讲|写|拟|想|编|读|念|道))"
    rf"(?:(?:[一两几]?[声句个段首条点篇下份]|一小段|关于).{{0,20}}"
    rf"(?:{_GREETING}|问候语?|祝福语?|开场白|欢迎词|贺词|致辞|自我介绍|故事|童话|谜语|笑话|诗|"
    rf"科普|讲解|讲座|解释|冷知识|小知识|建议|好听的|鼓励|安慰|(?:开心|暖心|鼓励我?|安慰我?|打气|加油)的话)"
    rf"|(?:完整的?|睡前|有趣的|小|冷)?(?:故事|童话|笑话|谜语|冷知识)|{_GREETING}|你对.{{1,16}}的(?:看法|建议|评价|意见))"
    rf"(?:讲到结尾|别只讲开头|不是(?:只要|只讲)?开头)?"
    rf"(?:吧|呗|啊|呀|好吗|可以吗)?$"
)
_NOT_SPOKEN_WISH = re.compile(
    r"听过|(?:说|读|讲|唱|念)过?的|录音|播放|音乐|歌曲|歌词|视频|唱歌|接着|继续|取消|暂停|"
    r"每天|每周|稍后|以后|待会|下次|明天|后天|小时后|分钟后|转发|传给|发给|保存|上传|命令"
)
_CONTENT_REQUEST = re.compile(
    r"^(?:现在|今天|再|那就)?(?:请你?|你能|你|帮我|替我|给我|为我|我想让你|我希望你){0,3}(?P<request>"
    r"(?:推荐|列出|列举|给出|想)(?:一下)?(?:[一二两三四五六七八九十几0-9]{1,2}[个种项条本套部份组段门场道]|一些|几样).{1,24}|"
    r"(?:推荐|列出|列举|策划|设计|构思|规划|拟定?|(?:做|写|想)一?[个条段份篇组套种]).{0,24}"
    r"(?:活动|运动|游戏|桌游|读物|书籍|电影|作品|食谱|菜单|菜谱|演讲|提纲|大纲|思路|计划|方案|点子|"
    r"建议|主题|开场白|台词|文案|故事|攻略|路线|行程|安排|例子|做法|方法|技巧|练习|乐器|玩法))"
    r"(?:吧|呗|好吗|可以吗)?$"
)
_NOT_CONTENT = re.compile(
    r"转述|的话|过的|说过|听说|别人|同事|讲完|说完|之后|以后|下次|待会|取消|算了|顺便|然后|再把|另外|同时|"
    r"继续|暂停|启动|关闭|停止|后台|任务|工作|报告|表格|文件|文档|文稿|网页|网站|下载|转发|提交|发给|收藏|"
    r"下单|订票|预约|设置|定时|闹钟|记下|定位|导航|附近|实时|最新|天气|新闻|气温|行情|查|搜|股票|基金|药|"
    r"账号|密码|验证码|银行卡|身份证|说话|做完了?|我(?:要|来|想|去|会|需要)|"
    r"的人(?:是|叫|来|有|都|还|已经|正在)|这句|这个词|这段话|[过了]$"
)


def _ordinary_question(text):
    """补足选择、用途和改述问法，只接受有界的非操作语句，保留原话交给问答通道。"""
    key = question_key(text)
    if not 3 <= len(key) <= 48 or re.search(
            r"不知道|不确定|没想好|不清楚|讨论|在想|等着|担心|我还得|说过|据说|不管|无论|反正|"
            r"(?:我|他|她)们?(?:已经|都|也)?知道|不过|还是(?:有错|有问题|算了|觉得)|"
            r"(?<!要)不要|不必|(?<!用)不用|你们|没什么|没有什么|没叫|不是让|我问[他她]|告诉[他她]|下次再|待会再", key):
        return False
    # 先判断整段内容请求，避免“给我推荐一个”这类通用开头吞掉随后的订票、保存或交办条件。
    if content := _CONTENT_REQUEST.fullmatch(key):
        return not _NOT_CONTENT.search(content["request"])
    return bool(
        _COMPOSE.fullmatch(key) or _REPHRASE.fullmatch(key) or _TELL_REQUEST.fullmatch(key)
        or _SPOKEN_WISH.fullmatch(key) and not _NOT_SPOKEN_WISH.search(key)
        or not re.search(r"停一下|停止|停播|继续|接着|暂停|取消|会不会说|能不能说", key)
        and (_ORAL_QUESTION.search(key) or _CHAT_REQUEST.fullmatch(key))
        or re.match(r"^那?(?:哪些|哪[一几][项点种台件本个位条类页行只]|还有什么).+", key)
        or re.match(r"^(?:帮我|麻烦你?)看一眼.{1,18}(?:是不是|有没有|[吗呢])", key)
        or re.search(r"(?:适合|准备|推荐|包括|有|需要|涉及|提到|做|说|还剩)哪些|"
                     r"(?:可以|能|适合|应该)(?:吃|看|读|写|做|玩|准备|选择|送)点?什么|"
                     r"(?:为啥|怎样)(?:才能?|能|要|会|让|用|处理|解决|选择|[\u4e00-\u9fff]{1,8}才)|"
                     r"(?:和|跟|与|比).{1,12}哪一?[个件种台只本项]|"
                     r"(?:在|指|提到|说|写|代表|表达|属于|表示|叫|用)(?:着|了)?什么(?:地方|时间|内容|意思)?$|"
                     r"有什么(?:好处|坏处|作用|用途|意义|影响|风险|区别|不同|特点|建议|要求|办法|关系|关联|联系|优势|缺点)[呢吗]?$", key)
        or re.search(r"(?:会|该|又|能|要)怎样[呢啊]?$|(?:适合|合适|应该|值得|需要|好用).{0,12}吗$|"
                     r"(?:干嘛|干啥|做啥)(?:用)?的?[呢啊]?$|"
                     r"(?:(?<![但可只总于就还])是|应?该(?:用|选|买|穿|吃|拿)).{1,12}还是.{1,12}$", key)
        or re.match(r"^(?:请你?|先|再)?(?:(?:帮我|给我)(?:想|取|起|推荐)一?个|"
                    r"(?:帮我|给我)?(?:描述一下|识别一下|概括一下|介绍下|(?:具体|详细|简单|简短)(?:说|讲|解释)))", key)
        or re.fullmatch(r"我?(?:还是|刚刚|刚才|还)?(?:没|没有|不太)(?:听清楚?|听懂|听明白|明白)|"
                        r"那?(?:如果|换成|换个|要是).{1,16}呢", key)
    )


def directed_turn(text):
    """仅在保护上一句时判定插话意图。明确寻址、问题、纠正与控制优先，闲谈片段不抢答。"""
    from .phone_address import not_addressed
    if not isinstance(text, str) or not text or not_addressed(text):
        return False
    if playback_stop(text, mobile=True) or followup_text(text):
        return True
    key = "".join(spoken_clauses(text))
    from .phone_scene_scope import conversation_question, directed_observation
    from .phone_address import corrected_query
    from .phone_refocus import discussing_words
    from .phone_item_intent import separate_model_question
    if (directed_observation(text) or any(corrected_query(text))
            or discussing_words(text) or separate_model_question(text)):
        return True
    from .phone_request import discussing_request
    if (discussing_request(key) and re.search(r"请|帮我|麻烦|能不能|什么|应该|怎么|如何|几[个种]|吗$", key)
            and not re.search(r"只是在回忆|刚才在|在练习|我在念|原话是|有人留言|算了|撤销|不许|放着|只是想起", key)):
        # 外层问法可打断当前答复，引用的内部动作仍不派发。
        return True
    if _keep_reply(key) or reported_speech(text):
        return False
    return bool(visual_turn(text) or greeting_answer(text) or conversation_question(key)
                or conversational_turn(text)
                or re.match(r"^(?:jac|贾维斯|助手|请你|请问|帮我看看|麻烦你|换个问题)", key)
                or re.fullmatch(r"(?:请|你)?(?:等一下|等等|不要说了|换一个|说错了|不对|先别说|"
                                r"再说一遍|重说一遍|继续(?:讲|说)?|慢一点|快一点|(?:再)?(?:讲|说|描述)?"
                                r"(?:详细|具体|慢|快)(?:一)?点儿?)", key)
                or re.fullmatch(r"(?:那|这个|那个|它|这|那这)?(?:是什么|为什么|什么牌子|什么颜色|"
                                r"什么型号|多少钱|哪个|哪一个|怎么用|还有呢|然后呢|呢)[啊呀呢]?", key)
                or re.search(r"(?:你|它|这|画面|物品|颜色|牌子|品牌|型号|镜头).*(?:吗|呢|什么|哪|怎么|多少|几)", key)
                or re.match(r"(?:为什么|怎么|如何|什么|哪[个里种]|请说|请讲|请算|告诉我|帮我算)", key)
                or re.fullmatch(r"[a-z0-9\u4e00-\u9fff]{1,24}(?:为什么|是什么|怎么|如何|在哪|是哪|有多|有几|"
                                r"多大|多长|谁的|哪一年|什么意思|能否)[a-z0-9\u4e00-\u9fff]{0,24}", key)
                or _ARITHMETIC.fullmatch(number_key(text)) or _COUNT.fullmatch(number_key(text)) or _REQUEST.match(key)
                or re.search(r"等于几|多少|几点|可以吗|行吗|对吗|是谁|是不是|能不能|有没有", key)
                or _ordinary_question(text))


def preparing_visual(guard):
    """允许已经确认的手机短答在核对另一句时准备，是否放音由各自的标记决定。"""
    return isinstance(guard, PhoneGuard) and guard.visual and guard.reviewing and not guard.is_set()


class PhoneGuard(threading.Event):
    """可撤销且可暂停的手机播放。入队与交付各有唯一写线程，声卡回调只读暂停标志。"""

    def __init__(self):
        """每次回答独立持有生成、播放和预缓冲状态，下一次开口不重置游标。"""
        super().__init__()
        self.paused = self.prebuffered = False
        self.suspended = self.interruptible = False
        self.topic = "reply"
        self.intent = None
        self.work_plan = None
        self.receipt_only = self.manual = False
        self.report_claim = self.report_authorized = None
        self.report_proof = self.preceding_report = self.report_repeat = self.report_session = self.report_check = None
        self.view_question = self.verified_view = False
        self.visual_parts = ()
        self.review_layout = ""
        self.frame_permissions = None
        self.view_time = time.monotonic_ns()
        self.awaiting_answer_until = 0.
        self.count_sequence = ""
        self.inline_cue = ""
        self.long_count = False
        self.cloud_reply = False
        self.relation = self.prior_relation = self.first_audible = None
        self.number_clips = ()
        self.number_prefix = None
        self.answer_copy = self.replay_copy = None
        self.model_receipt = self.repeat_model = None
        self.number_replayed = 0
        self.product_kind = ""
        self.product_position = ""
        self.product_question = None
        self.product_spec = None
        self.product_followup = None
        self.catalog_at_opening = False
        self.product_detail = ""
        self.product_speech = ""
        self.brand_requested = self.brand_inflight = False
        self.brand_delivery = None
        self._validity = ()
        self._expired = False
        self.progress = None
        self.visual = self.reviewing = self.generating = False
        self.submitted = self.consumed = 0
        self.last_played_at = None
        self._until = 0.

    @property
    def played_report(self):
        """回执只有实际播放了非静音样本才算听过。未附签发凭据的旧接口仍按播放游标判断。"""
        return self.report_claim.delivered if self.report_claim is not None else self.consumed > 0

    def heard_relation(self, now):
        """只取最近已从声卡交付非静音片段的普通知识问答。排队、暂停或过期的回答没有接续依据。"""
        if (not self.relation or self.is_set() or self.suspended or self.receipt_only or self.manual
                or self.work_plan is not None or self.topic != "reply" or self.view_question
                or self.first_audible is None or self.consumed <= self.first_audible
                or self.last_played_at is None or now > self.last_played_at + 20):
            return None
        return self.last_played_at + 20, *self.relation

    def mark_number(self, answer):
        """只记程序已算出的数列，确认接着数时可核对两端和方向，不保存原话。"""
        if answer and "等于" not in answer:
            self.topic = "count"
            self.count_sequence = answer.replace("，", "、")

    def resume_number(self):
        """同意续数时，补齐被截断的数字开头。词间、收尾和没有精确词界的回复保留原断点。"""
        if self.topic != "count" or not self.suspended or self.is_set() or not self.number_clips:
            return
        for start, clip in self.number_clips:
            played = self.consumed - start
            if played <= 0:
                break
            # 短促尾音和淡出不重读。暂停在“十七”中间时补上已播的“十”，避免只剩一个“七”。
            # 24 kHz 下预留末尾 80 毫秒，较短的数最多预留三分之一。
            if len(clip) - played >= max(1, min(1920, len(clip) // 3)):
                self.number_prefix = clip[:played]
                break

    def progress_marker(self):
        """给等待提示单独的播放游标。旧提示不能冒充查询结果或在确认继续后补播。"""
        if self.progress is not None:
            return None
        self.progress = PhoneGuard()
        self.progress._validity = self._validity
        if self.is_set() or self.paused or self.suspended:
            self.progress.set()
            return None
        return self.progress

    def playback_permissions(self):
        """仅提供本段绑定的读权限，复述不能继承联网、控制或提交任务的权限。"""
        return self._validity

    def bind_validity(self, predicate, *, first=False):
        """附加同轮设备或授权条件。永久撤权判断可先于普通断流判断，条件均只读内存且不取锁。"""
        self._validity = (predicate,) + self._validity if first else self._validity + (predicate,)
        return not self.is_set()

    def is_set(self):
        """声卡每次取样时也检查撤权。一次失效就永久作废，回调不获取 Event 的条件锁。"""
        if self._expired or super().is_set():
            return True
        for valid in self._validity:
            try:
                if valid():
                    continue
            except (AttributeError, RuntimeError, TypeError):
                pass
            self._expired = True
            return True
        return self._expired

    def set(self):
        """原答取消时，独立的进度提示也必须退出声卡队列。"""
        super().set()
        if self.progress is not None:
            self.progress.set()

    def protect(self, *, seconds=15., visual=True):
        """在请求、合成和整句入队期间也允许分析插话，不影响声卡游标。"""
        self.visual, self.generating = visual, True
        self._until = time.monotonic() + seconds

    def preparing(self):
        """已经交付整句或等待超时的回答不占用下一问的生成位置。"""
        return not self.is_set() and self.generating and time.monotonic() < self._until

    def recoverable(self):
        """已交付的声音不能恢复。尚无声音时只在有限的本地等待窗口内保留。"""
        return not self.is_set() and (self.submitted > self.consumed or self.preparing())
