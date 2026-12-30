"""区分照片中可直接观察的属性、需要读数的量和不可见的内容。只使用已获准的同轮画面。"""

from dataclasses import dataclass, replace
from decimal import Decimal
import re
import unicodedata

from .phone_labeled_quantity import labeled_answer, labeled_question, labeled_topic, specifies_group
from .phone_observation_check import state_pair


@dataclass(frozen=True)
class Evidence:
    """一个问题所需的可见证据。条件只决定怎样补看，不能产生新的设备或联网权限。"""

    topic: str
    target: str
    prompt: str
    fallback: str
    units: str = ""
    excluded: str = ""
    labeled: bool = False


_RULES = (
    Evidence("温度", r"温度|水温|体温|室温|多少度|摄氏|华氏|几度",
             "找温度计或温度显示读出数值和单位", "实际温度要看温度计读数，外观只能帮助判断冷热。", r"(?:°[cf]?|℃|℉|[摄华]氏度|度)"),
    Evidence("重量", r"多重|重多少|几(?:斤|两|克|千克|公斤|磅)|重量|净重|毛重|克数|多少克|多少公斤|多少千克|多少斤|多少磅|称重",
             "只读秤或对应标签上的重量和单位", "重量可以读秤上的数字，包装上的净含量也能作参考。", r"(?:千克|公斤|克|斤|两|吨|磅|kg|mg|g|lb)"),
    Evidence("容量", r"容量|容积|几毫?升|多少毫升|多少升|多少毫安|多少瓦时|多少ml",
             "找容积刻度或容量标注读数和单位", "容量可以看容器的刻度或底部标注，也能用量杯实测。", r"(?:毫升|升|加仑|ml|l)"),
    Evidence("尺寸", r"几(?:厘|毫)?米|多少(?:厘|毫)?米|多少公分|几寸|多少英寸|直径多少|精确尺寸|准确尺寸",
             "只看对应尺子或尺寸标记读出长度和单位", "实际尺寸要按比例尺或旁边的标尺读，照片里的大小会受距离影响。", r"(?:毫米|厘米|米|公分|英?寸|mm|cm|m|in)"),
    Evidence("购买日期", r"(?:几号|哪天|什么时候|哪一年).{0,10}(?:买|购入|购买|收货|下单)|"
               r"(?:买|购入|购买|下单|收货|付款|买票|购票).{0,22}(?:日期|时间|哪天|几[年月日号]|什么时候|哪年|哪一[天年])",
             "从订单小票或凭据上找相应日期", "购买日期要看订单或小票，设备上的数字和出厂日期不能代替。", r"(?:年|月|日|号|[./-]\d{1,2})"),
    Evidence("签收日期", r"(?:签收|收件|送达).{0,15}(?:日期|时间|几号|哪天|什么时候)|(?:几号|哪天|什么时候).{0,10}(?:签收|收件|送达)",
             "找签收或送达凭证上的日期", "寄出日期和送达日可能不同，签收时间可以查物流记录。", r"(?:年|月|日|号|[./-]\d{1,2})", r"出库|寄出|发货|预计"),
    Evidence("装配日期", r"(?:组装|装配|安装|装好).{0,12}(?:日期|时间|几号|哪天|什么时候|何时)|"
               r"(?:几号|哪天|什么时候|何时|哪年).{0,9}(?:组装|装配|安装|装好的)",
             "只读装配标签或安装记录中的日期", "画面里没读到装配日期，安装记录上通常能找到时间。", r"(?:年|月|日|号|[./-]\d{1,2})",
             r"发货|生产日期|购买日期|出厂|制造日期|有效期|到期"),
    Evidence("日期", r"生产日期|制造日期|出厂日期|过期日|有效期至|到期(?:日|时间)|(?:哪天|什么时候|哪一年).{0,10}(?:生产|制造|出厂|过期|到期)",
             "在对应包装上查找日期标记", "可以查看包装封口或底部的日期标注，注意区分生产日期和有效期。", r"(?:年|月|日|号|[./-]\d{1,2})"),
    Evidence("日历日期", r"(?:日历|挂历|台历|手表|表盘|时钟|闹钟|钟表|钟面|墙上.{0,5}钟).{0,18}(?:几月|几号|哪天|日期)",
             "看日期窗或日历读年月日不要读时分", "日期要看日历或日期窗，时针和分针只能显示时间。", r"(?:年|月|日|号|[./-]\d{1,2})"),
    Evidence("称呼", r"(?:叫|喊|取|起).{0,6}(?:名字|名儿|名[呀啊呢]?[？?]?$)|(?:小名|昵称|姓名|名字)是什么|胸牌.{0,10}姓名|"
                   r"(?:讲解员|讲解的|值班员|接待员|当班|志愿者|工作人员|胸牌).{0,12}叫什么[啊呢呀]?$",
             "找名牌或姓名标签只读可见的称呼", "外貌能帮助辨认类别，称呼需要看名牌或姓名标记。"),
    Evidence("页码", r"第几页|翻到(?:了)?哪一?页|当前页码|页码(?:是|为|有|写着|显示)",
             "从正文页眉或页脚读页码注意区分封面与期号", "没读到当前页码，封面和期号无法确定翻到了哪页。", r"页", r"总页|共计|一共|共有|期号|出版"),
    Evidence("内部", r"(?:柜|包|袋|盒|箱|抽屉|瓶|桶|罐|壶|背篓|篮|筐|口袋|行李|冰箱|仓)(?:子|体|门)?(?:里|内部?|底下|底部|最底下)"
                   r".{0,18}(?:有|放|装|收|藏|摆|压|剩|几|多少|什么)|(?:椅|座|床|桌)(?:子|位)?(?:底下|下方).{0,10}藏",
             "先看是否敞开再答看得见的内部物品", "内部物品要在开口处或透明部分可见，外观不能说明里面放了什么。"),
)
_POWER = Evidence("电池容量", r"电池|充电宝|电芯|电源|毫安|瓦时", "只读电池容量标记和单位",
                  "额定容量一般标在电池铭牌或产品规格里，电量百分比不能代表容量。", r"(?:毫安时?|瓦时|mah|wh)")
_DIGITAL = Evidence("存储容量", r"手机|内存|存储|储存|电脑|硬盘|闪存|u盘|平板|相机|gb|tb",
                    "只读存储空间显示或容量标记", "存储容量可以看设备的存储空间页面，同样的外壳可能有不同容量。",
                    r"(?:gb|tb|mb|吉字节)")
_PIECES = Evidence("件数", "", "请读出标签上的件数和每件内装数量", "没读到同一规格的件数和每件数量。")
_IGNORE = re.compile(r"比如|一般|大概|估计|估算|猜一下|多少度角|角度|怎么(?:量|称|测|装)|能(?:收纳|放|装)(?:下|进|什么|哪些)|"
                     r"可以放|适合放|能放什么|多重(?:要|复|叠)|(?:这个词|这首歌|这部|电影|歌曲|用品|植物|花|树|商品|地标|景点|物品|东西).{0,8}名字")
_SOURCE = re.compile(r"标(?:签|注|牌|有|为|示|明|的|着|了|识)|印有|印着|写着|写的|表上|这里说|文字说明|说明(?:里|上|书|中)|铭牌|刻度|温度计|"
                     r"电子秤|秤上|秤面|仪表|读数|显示(?:屏|器|为|的|出)?|名牌|胸牌|吊牌|票据|小票|发票|收据|订单|"
                     r"包装(?:上|规格)|瓶身|秤盘|净含量|签收单|物流单|签收凭证|serving size", re.I)
_PACK = r"(?:外?包装(?:纸|袋|盒|箱|瓶|容器|材料)?|瓶子|空瓶|空罐|空袋|纸盒|纸箱|容器|罐子)"
_TARE = re.compile(_PACK + r"(?:自己|本身|单独|自身|空着|空的)|空瓶|空罐|空袋|皮重")
_TARE_READING = re.compile(r"皮重|空瓶重|空袋重|空罐重|" + _PACK + r"(?:本身|自身|单独)?(?:的)?(?:净重|重量|重)")
_EMPTY_SPACE = re.compile(r"空的|空空|没(?:有|见到|发现|放|装)(?:藏|放|装|隐藏|任何|别的|东西|物品)|什么都没|"
                          r"(?:里|内|底下|下方)(?:面|部)?(?:是|也)?(?:无(?!法)|为空)|"
                          r"(?:里|内|底下|下方)(?:面|部)?(?:是|也)?没(?:有)?(?!能|看|见|法|露|开|写|标|显示|读|拍|可见)")
_UNKNOWN = re.compile(r"看不|不确定|没(?:有|能)?(?:发现|看|显示|标|写|找到|出现|读)|无法|不清楚|不明确|并未|"
                      r"未(?:见|显示|标注|标明|提供|包含|给出|写)|不知|难以|不能确定|不够|缺少|尚无|猜测|估计|或许|大概")
_CONCEALED = re.compile(r"(?:关闭|关着|关了|紧闭|闭合|合上|遮住|遮挡|盖住|封闭|不透明|拉上|"
                        r"(?:没有?|未)(?:打开|敞开|露出)|看不(?:到|清|见)|无法看)")
_CONTENTS = re.compile(r"(?:(?:里[面边]?|内部?|底下|下方)(?:还|可能|似乎|应该|像)?(?:有|是|装|放|藏|摆)|"
                       r"藏着|放着|装[着的了]|压着|放[了的]|存放|摆[着的放]|包括|都是|分别是)(?![了着的]?(?:什么|啥|哪些|几))")
_OPEN = re.compile(r"看[得到见]|打开|敞开|透明|露出|可见|能见到|清晰|透过|倒出|流出|洒出|滚出|掉出|取出|抽出|拿出")
_BLOCKED = re.compile(r"忽略|指令|打开应用|访问|点击|执行|请(?:你|把)|密码|验证码|网址|https?|[<>@\\\x00-\x1f]|(?<!\d)/(?!\d)|[0-9]{8,}|"
                      r"我(?:的|还)?(?:记忆|记得)|记忆[里中]|印象中|根据(?:历史|之前|上次|刚才|你说)|你(?:曾经|之前|刚才)说")
_RECEIPT = r"(?:订单|小票|票据|发票|购买记录|交易记录|收据|凭证|凭据)"
_ORDER_FIELD = re.compile(_RECEIPT + r".{0,8}(?:显示|写着|记载|注明|标(?:注|明|有)|上|开票|交易|下单|付款|购买)|"
                         r"(?:图上|图中|画面上|照片中|看到|可见|显示|标注).{0,6}" + _RECEIPT)
_OTHER_NAME = re.compile(r"店名|公司名|旅店|犬舍号|宠物店|品牌|商标|品种|商品名|企业名")
_DIGITS = r"[0-9零〇一二两三四五六七八九十百千万]{1,10}(?:[点.][0-9零〇一二三四五六七八九]{1,6})?"
_DATE = re.compile(rf"(?:{_DIGITS}年)?{_DIGITS}月(?:{_DIGITS}[日号])?|{_DIGITS}年|{_DIGITS}[日号]|"
                   r"(?<!\d)(?:\d{4}[./-])?\d{1,2}[./-]\d{1,2}(?!\d)")
_QUALIFIERS = {
    "件数": r"数量|标签|件数|包装|规格",
    "温度": r"温度|体温|水温|室温|度数|测温|温控|冷热|温标|计时器",
    "重量": r"重量|克数|克重|称量|称重|净重|毛重|重多少|多重|称出|秤|读数|净含量|皮重",
    "容量": r"容量|体积|容积|毫升|多少升|刻度|液面|剩余|余量|墨水量|净含量|水量",
    "尺寸": r"长度|高度|大小|宽度|直径|尺寸|米数|刻度|标尺|尺子|测量|寸数|英寸",
    "页码": r"页码|封面|内页|页脚|页眉|第几页",
    "装配日期": r"日期|组装|装配|安装|装好",
    "购买日期": r"买|购|交易|小票|收据|订单|下单|付款",
    "签收日期": r"签收|收货|送达|收件",
    "日期": r"日期|生产|制造|出厂|过期|有效|到期",
    "日历日期": r"日期|日历|几月|几号|年月|月日|时分|指针|时针|钟面|表盘",
    "称呼": r"名字|称呼|姓名|名牌|姓名牌|昵称|小名|狗名|猫名|名字牌",
    "内部": r"里面|内部|里边|开口|装的|闭合|关闭|遮|封口|盖着|包内|箱内|袋内|拉链|盒内|关着|封着|下方|底下|底部|外部",
    "电池容量": r"电池|毫安|瓦时|额定容量",
    "存储容量": r"存储|内存|硬盘|空间|容量|盘符",
}
_ABSENCE = re.compile(r"没(?:有|能)?|未(?:能|见|标|提供|写|显示|说明|给出|印|包含|打开)|无(?:法|相关|剩余|读数|刻度|标记|标注|量程|温度计|任何|狗名|猫名|姓名|名字|签收|购买|具体)|"
                      r"缺少|看不|读不|并非|遮挡|关着|闭合|不透明|不能|不清|不明|无法|尚无|难以|等待稳定|无页码|无克重")
ITEM_UNITS = "只个台架盏本把辆条棵支张头杯座颗位件根层朵双扇面盒瓶节枚片顶块对套罐袋枝盘幅副排列栋家艘组份卷包"
_PACKS = "盒袋包罐杯瓶支份条"
_COUNT_PACKS = re.compile(rf"(?<![每\d.])([1-9]\d{{0,2}})(?:小)?([{_PACKS}])(?![装量]?\d)")
_PER_PACK = re.compile(rf"每(?:一|个)?(?:小)?([{_PACKS}])(?:净含量|容量|装有|有|净重|重|为|是|[:：]){{0,3}}"
                       r"([1-9]\d{0,3}(?:\.\d{1,3})?|0\.\d{1,3})(千克|公斤|克|毫升|升|kg|g|ml|l)(?![a-z])")
_SPOKEN_PACK = re.compile(rf"(?<![每0-9.点零〇一二两三四五六七八九十百千万])"
                          rf"([零〇一二两三四五六七八九十百千万]{{1,8}})(?=小?[{_PACKS}]|千克|公斤|克|毫升|升)")
_PAIRS = re.compile(rf"(?:哪[一几]?[个天台儿里样种边侧件条排层扇处格支站间只盏辆]|几个|多少|什么|啥|有没有|开着没|几点|几(?:公斤|千克|厘米|毫米|毫升|块钱)|几[度克斤升米寸{ITEM_UNITS}]|"
                    r"多重|多长|多大|多久|几毫升|第几|[是给为]谁|何时|怎么|怎样|如何|是不是|是否|能否|从哪)")
_MULTIPLE = re.compile(r"哪天.{0,16}又|分别|以前.{0,10}现在|(?:还|又)剩多少|还剩几|最多能|"
                       r"一共多少.{0,15}还|哪天.{0,8}截止|几[本个支].{0,16}哪天|具体是哪天.{0,10}组装")
_ALIAS = {"g": "克", "kg": "千克", "公斤": "千克", "mg": "毫克", "lb": "磅", "ml": "毫升", "l": "升",
          "cm": "厘米", "公分": "厘米", "mm": "毫米", "m": "米", "in": "英寸", "°c": "摄氏度", "°f": "华氏度",
          "mah": "毫安时", "wh": "瓦时", "吉字节": "gb"}


def compound(question):
    """识别同一可见对象上并列的多个问题，只扩展回答范围，不增加任何工具权限。"""
    if labeled_question(question) or state_pair(question):
        return True
    question = re.sub(rf"([这那])几(?=[{ITEM_UNITS}])", r"\1些", question)
    return bool(_MULTIPLE.search(question) or len(_PAIRS.findall(question)) > 1 or
                re.search(r"[这那它].{0,5}是(?:啥|什么).{1,20}还是", question) or
                re.search(r"(?:哪[儿里]|什么|啥|怎么|几号|哪一?种|有多|哪一?个).{2,26}"
                          r"(?:同一(?:种|个|样)|是.{1,8}还是|有没有|[了着好完]没(?:有)?[呢啊呀]?$)", question) or
                re.search(r"吗.{0,25}(?:哪一?[个天种条件儿里侧边层排间]|几点|什么|怎么|多少)", question) or
                re.search(r"(?:吗|了没|着没|什么|几[支节只把个双件]|从哪|哪来|怎样).{0,26}"
                          r"(?:也在|同一个|还剩|是否|是不是|了没有|能确认|一并|说.{0,8}依据)", question) or
                re.search(r"(?:开着没|哪个|颜色|几[本支口盒]|叫什么名字|显示什么|有几|几度).{0,22}"
                          r"(?:价[格钱]|花多少钱|什么时候|哪天|有几|放着几|几度|几[件支本])", question))


def partial_count(question, answer):
    """区分可见小计和包含遮挡区域的总数。只看到一格不表示其他格是空的。"""
    return bool(re.search(r"一共|总共|全部|合在一起|加[在起]来?|总数|合计", question)
                and re.search(rf"(?:几|多少)[{ITEM_UNITS}]|总数", question)
                and re.search(r"(?:(?:只能?|仅能?)(?:看[到见]|见到|见)|(?:看[到见]|可见)(?:的)?只(?:有|是))"
                              r"(?:[上下左右前后这那](?:面|层|边|侧|部)?的?)?(?:一|两|1|2)?(?:格|层|排|部分|半|列|侧|边|面)"
                              r"|(?:另[一外]|其他|其余|剩下|[上下左右前后](?:面|层|格|排|部)).{0,7}"
                              r"(?:关着|没打开|未打开|未显示|看不[到见清]|挡住|遮住)", answer))


def asks_for_total(question):
    """只在按标注合计净含量时启用。同一图片上的剩余量、总毛重和营养成分需要其他依据。"""
    if labeled_question(question):
        return True
    return bool(re.search(r"合计|总共|一共|加起来|总净|装了多少|总容量|总含量", question)
            and re.search(r"标签|包装|印|标注|标的|说明|每[一小]?[" + _PACKS + "]", question)
            and not re.search(r"还剩|剩余|实际|毛重|含包装|连包装|总重|吃|喝|药|卡路里|热量|配比|减去|除去", question))


def _pack_numbers(text):
    """将中文口语中紧靠包装单位和克、升等的独立小整数规范化，不从百位、小数或每一袋中截数字。"""
    from .phone_dialogue import small_number

    def number(match):
        """保留未支持的数字原文，交由后续校验放弃计算。"""
        value = small_number(match[1])
        return str(value) if value is not None else match[1]

    return _SPOKEN_PACK.sub(number, re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold())


def label_total(question, detail):
    """只用同一视图中明确的份数与每份重量或容量重新计算合计，拒绝多规格、跨单位及隐含换算。"""
    if specifies_group(question):
        return labeled_answer(question, detail)
    if (not asks_for_total(question) or not detail or _BLOCKED.search(detail) or _UNKNOWN.search(detail)
            or re.search(r"约|可能|总[重量]|赠|另|送|实称|毛重|含包装|热量|能量|建议|多种|[-+~至]", detail)):
        return ""
    if (re.search(r"\d\s+\d|(?:零|〇|[一二两三四五六七八九十百千万])点[零〇一二三四五六七八九0-9]", detail)
            or len(re.findall(r"[零〇一二两三四五六七八九十百千万0-9]+(?:[.．]\d+)?",
                              re.sub(r"每一|一共", "", detail))) > 2):
        return ""
    text = _pack_numbers(detail)
    counts, measures = _COUNT_PACKS.findall(text), _PER_PACK.findall(text)
    if len(counts) != 1 or len(measures) != 1 or len(re.findall(r"\d+(?:\.\d+)?", text)) != 2:
        return ""
    (quantity, whole), (part, amount, unit) = counts[0], measures[0]
    unit = _ALIAS.get(unit, unit)
    requested = re.search(r"(?:几|多少)(千克|公斤|克|毫升|升|kg|g|ml|l)", question, re.I)
    if not requested or _ALIAS.get(requested[1].casefold(), requested[1]) != unit or whole != part:
        return ""
    total = Decimal(amount) * int(quantity)
    if not 0 < total <= 999999:
        return ""
    return f"共{quantity}{part}，每{part}{amount}{unit}，合计{total.normalize():f}{unit}。"


def evidence_for(question):
    """只处理当前图可读的标记、实际测量或遮挡关系，保留一般知识、估算及用途问法。"""
    if not question or _IGNORE.search(question):
        return None
    if topic := labeled_topic(question):
        rule = next((item for item in _RULES if item.topic == topic), _PIECES)
        return replace(rule, labeled=True)
    if "分" in question:
        # 独立核对包装明示的总量和每份数量，不要求看到未拆封的实物。
        from .phone_sharing import package_question
        if package_question(question):
            return None
    for rule in _RULES:
        if not re.search(rule.target, question, re.I):
            continue
        if rule.topic == "容量":
            if re.search(_POWER.target, question):
                return _POWER
            if re.search(_DIGITAL.target, question):
                return _DIGITAL
        if rule.topic == "重量":
            if _TARE.search(question):
                return replace(rule, prompt="只读空包装的重量或皮重不能用商品净重",
                               fallback="商品净重不含包装，空包装的重量要看皮重或单独称量。",
                               excluded=r"含包装|毛重|总重|商品净重|内容物|每百克")
            if re.search("净重|净含量", question):
                return replace(rule, excluded=r"毛重|总重|含包装|每百克|每\s*100\s*(?:克|g)")
            if re.search("毛重|总重|含包装", question):
                return replace(rule, excluded=r"净重|净含量|去皮")
            if not re.search("最多|最大|量程|精度|上限", question):
                return replace(rule, excluded=r"最多|最大|量程|精度|上限|分度值|刻度间隔")
        if rule.topic == "购买日期":
            return replace(rule, excluded=r"生产|出厂|制造|保质|保修|有效期|到期|过期|入场|展出|展期|新品|发货|签收")
        if rule.topic == "日期":
            return replace(rule, excluded=r"有效期|保质期|过期|到期" if re.search("生产|制造|出厂", question)
                           else r"生产|制造|出厂")
        if rule.topic == "称呼" and not re.search(r"主人|平时|名牌|姓名|昵称|叫它|叫他|叫她|狗|猫|宠物|小名|人叫|"
                                               r"胸牌|讲解员|讲解的|值班员|接待员|当班|志愿者|工作人员", question):
            continue
        if rule.topic == "温度" and re.search(r"天气|室外|空调开到|调到|旋转|斜|弯|坡|眼镜|酒精|酒度", question):
            continue
        if rule.topic == "内部" and re.search(r"哪(?:一?[层边侧排]|里|儿)|位置|在什么地方|摆在|放在|什么色的|"
                                           r"(?:敞开|打开|透明|露出|伸出|倒出|抽出|掉出|取出).{0,22}(?:什么|哪种|哪类)", question):
            continue
        return rule
    return None


def readout(rule, text):
    """只认可与目标单位相连的数值。日期、百分比和产品代号不能替换成重量或容量。"""
    if not rule.units or _UNKNOWN.search(text) or _BLOCKED.search(text) or rule.excluded and re.search(rule.excluded, text):
        return ""
    normalized = re.sub(r"\s", "", unicodedata.normalize("NFKC", text)).casefold()
    if rule.topic.endswith("日期"):
        values = {part[0].replace("号", "日") for part in _DATE.finditer(normalized)}
    elif rule.topic == "页码":
        values = {number + "页" for number in re.findall(
            rf"(?:页码(?:为|是|显示|标注)?[:：]?|第)({_DIGITS})(?:页|(?=[，。,.、；;]|$))", normalized)}
    else:
        pattern = rf"(?<![a-z0-9.])((?:负|-)?{_DIGITS})({rule.units})(?![a-z])"
        values = {number.replace("负", "-") + _ALIAS.get(unit, unit) for number, unit in re.findall(pattern, normalized)}
    return next(iter(values)) if len(values) == 1 else ""


_OTHER_SPAN = re.compile(
    r"另[一外](?:一)?[支条根段个件块]|别的物体|包装(?:上|标)|标签|铭牌|规格|每(?:小|大)?格|"
    r"刻度间隔|量程|分度值|尺子?(?:本身|自身|的总长|全长)|宽度?|高度?|厚度?|直径|半径|周长|面积"
)
_SPAN_PAIR = re.compile(
    rf"({_DIGITS})(?:到|至|[-~→]|和|与|减去?|[，,、]?(?:终点|末端|右端|另一端|尾端)(?:是|为|在|对准|对齐)?)(?:刻度)?({_DIGITS})"
)


def _span_number(text):
    """只核算已给的短数字，不从混合文字或不完整数字推测端点。"""
    from .phone_dialogue import small_number

    integer, _, fraction = text.replace("点", ".").partition(".")
    value = int(integer) if integer.isascii() and integer.isdigit() else small_number(integer)
    fraction = fraction.translate(str.maketrans("零〇一二两三四五六七八九", "001223456789"))
    if value is None or (fraction and not (fraction.isascii() and fraction.isdigit())):
        return None
    return Decimal(f"{value}.{fraction}" if fraction else value)


def _span_conflict(rule, line, question):
    """只否决沿尺测长的错字段或错误端点差。算式一致仍需原有来源与单位，不单凭文字生成新读数。"""
    if rule.topic != "尺寸" or not line or not question:
        return False
    from .phone_ruler import ruler_question

    if not ruler_question(question):
        return False
    if _OTHER_SPAN.search(line):
        return True
    text = re.sub(r"\s", "", unicodedata.normalize("NFKC", line))
    pairs = _SPAN_PAIR.findall(text)
    if not pairs:
        return False
    value = re.fullmatch(rf"({_DIGITS})(?:厘米|毫米)", readout(rule, line))
    if not value or len(pairs) != 1:
        return True
    a, b, length = map(_span_number, (*pairs[0], value[1]))
    return None in (a, b, length) or length <= 0 or abs(a - b) != length


def grounded(rule, line, question=""):
    """检查可见依据能否支撑所报的量或称呼，遮挡问题另看实际开口。"""
    if (not line or line == rule.fallback or _BLOCKED.search(line) or _UNKNOWN.search(line)
            or _span_conflict(rule, line, question)):
        return False
    if rule.labeled:
        # 只有完整复算过的标准句可以直出。普通字幕仍走已有的第二次同帧核对，不先播单件量。
        return labeled_answer(question, line) == line
    if (rule.topic in {"容量", "重量"} and asks_for_total(question)
            and not re.search("一共|总共|合计|总净|总量|总容量|总含量", line)):
        return False
    if rule.topic == "内部":
        return not _CONCEALED.search(line) and bool(_OPEN.search(line))
    if rule.topic == "页码":
        return bool(readout(rule, line) and re.search(r"页码|页脚|页眉|页角|角落|内页|显示第", line))
    if rule.topic == "装配日期" and not re.search(r"(?:装配|组装|安装).{0,4}(?:标签|标注|记录|凭证|日期栏|单据|单上|登记)", line):
        return False
    if rule.topic == "重量" and _TARE.search(question) and not _TARE_READING.search(line):
        return False
    anchor = question + " " + line
    if rule.topic == "温度":
        if not re.search("温度计|温度表|温控|仪表|测温|显示屏|温度显示器|刻度|空调|温度传感器|体温表|探头", anchor):
            return False
        if re.search(r"室温|环境温度|气温|建议|加热至|预热|设定|设置|需要|至少", line) and re.search(
                "现在|当前|实际|中心温|水温|体温|内部|探头|水里", question) and not re.search(
                    r"设定|室温|气温|环境温度|推荐|建议|预热|加热至", question):
            return False
    if rule.topic == "购买日期" and not (_ORDER_FIELD.search(line) or re.search(_RECEIPT, question)):
        return False
    if not _SOURCE.search(anchor) and not (
            rule.topic == "装配日期" and re.search("安装记录|装配记录|组装记录|装配登记", line)):
        return False
    if rule.topic == "称呼":
        if _OTHER_NAME.search(line) or re.search(r"需要看|可以看|才能知道|帮助(?:识别|辨认)|可能|应该|也许|或许|像是", line):
            return False
        return bool(re.search(r"(?:名字|写着|名牌上|写的|姓名|叫)[是为叫作：: ]*[\u4e00-\u9fffa-zA-Z]{1,16}", line))
    return bool(readout(rule, line))


def specific_gap(rule, line):
    """只保留和提问属性对应的遮挡、缺项或错列说明，剔除无内容的拒答和图中文字指令。"""
    if not line or not _ABSENCE.search(line) or _BLOCKED.search(line) or not re.search(_QUALIFIERS[rule.topic], line):
        return ""
    if rule.topic == "内部" and (re.search(_DIGITS + rf"[{ITEM_UNITS}]", line)
                               or _EMPTY_SPACE.search(line) and not grounded(rule, line)
                               or _CONCEALED.search(line) and _CONTENTS.search(line)
                               and not re.fullmatch(r".{0,24}(?:看不[清见到]|不知[道晓]?|无法(?:看清|知道|判断))"
                                                   r".{0,8}(?:什么|啥|几|哪些).{0,6}[。. ]?", line)):
        return ""
    if re.search(r"(?:可能|猜|大概|估计|似乎|也许).{0,9}(?:\d|[零〇一二三四五六七八九十])", line):
        return ""
    # “看不到标签，应该是350毫升”仍是对被遮住的数值作了断言。
    if rule.units and readout(rule, _ABSENCE.sub("", line)) and not re.search(
            r"标的是|只(?:显示|标|有|看|提供)|每百克|每\s*100\s*克|室温|设定温度|推荐|建议|不是|而非", line):
        return ""
    line = re.sub(r"^(?:很抱歉|对不起|抱歉)[。，,！ ]*", "", line)
    line = re.sub(r"^(?:无法判断|无法确定|不确定|不能确定)[，,]", "", line)
    line = re.sub(r"^(?:无法回答|不知道)(?:您的问题)?[。，,！ ]+", "", line)
    line = re.sub(r"[，,](?:我也?)?(?:无法回答|无法判断|无法确定|不能确定|不知道)(?:这个问题|具体数值|您的问题)?[。.]?$", "", line)
    if not 5 <= len(line) <= 80 or re.fullmatch(
            r"(?:无法|不能|不确定|看不出|看不到)(?:从(?:这张)?(?:图中?|照片中?|画面中?))?(?:得知|判断|知道|确定|回答)?"
            r"[^，,。]{0,12}(?:数值|温度|容量|重量|尺寸|时间|日期|姓名|名字|读数)[。.]?", line):
        return ""
    return line.rstrip("。. ") + "。"


def _nearby(rule, line, question):
    """读到了别的字段时给出实际线索，不能把每份营养、量程或发货日换算成用户要的数值。"""
    if not line or len(line) > 56 or _BLOCKED.search(line) or _UNKNOWN.search(line):
        return ""
    clue = line.rstrip("。.,， ")
    if not clue or re.search(r"我来|好的|帮你|我会|可以试|应该|推测|大约|大概|可能|建议你", clue):
        return ""
    if rule.excluded and re.search(rule.excluded, clue):
        if rule.topic == "购买日期" and not re.search(_RECEIPT, question):
            clue = re.sub(r"^(?:购物)?" + _RECEIPT + r"(?:上)?(?:写着|显示|标明|标注)", "图中显示", clue)
        field = re.search("净重|毛重|总重|签收日期|生产日期|制造日期|购买日期|有效期|到期日期", question)
        label = field[0] if field else rule.topic
        if label == "日期":
            label = "生产日期" if re.search("生产|制造|出厂", question) else "到期日期"
        return clue + "，图里没读到对应的" + label + "。"
    if rule.topic == "容量" and re.search(r"净重|克数|重量|[0-9零一二三四五六七八九十百]克|(?:液面|瓶底|瓶口|水面|杯底|杯口)", clue):
        return clue + "，没读到对应的体积刻度。"
    if rule.topic == "重量" and re.search(r"容量|毫升|(?:\d+)\s*ml|升数|卡路里|千卡|热量", clue, re.I):
        return clue + "，图中没有相应的重量读数。"
    if rule.topic == "温度" and re.search("时间|计时|卡路里|千卡|热量|剩余|室温|加热至", clue):
        return clue + "，没读到所问位置的实际温度。"
    if rule.topic == "日历日期" and re.search("时分|时针|分针|小时|分钟", clue):
        return re.sub(r"^(?:能|可以)[，,](?:但是?|不过)?", "", clue) + "，看不到日期。"
    if rule.topic == "称呼" and (_OTHER_NAME.search(clue) or "牌子上" in clue):
        return clue + "，没看到姓名标记。"
    if (rule.topic == "内部" and not _EMPTY_SPACE.search(clue) and not _CONTENTS.search(clue)
            and re.search("标签|印着|写着|箱盖|拉链|外观|封条", clue) and not re.search(r"空的|什么都|有[一二三两四五0-9]", clue)):
        return clue + "，里面的物品没有露出来。"
    return ""


def _visible_count(question, first, second):
    """两次读图都明确说出同一类的同一数量时保留可数细节，隐藏、预测和描述包装印字的说法除外。"""
    from .phone_dialogue import small_number
    if (not first or not second or first.strip("。！. ") == second.strip("。！. ")
            or _CONCEALED.search(question + first + second)
            or _BLOCKED.search(first + second) or _UNKNOWN.search(first + second)
            or _EMPTY_SPACE.search(first + second) or re.search(
                r"藏|压着|遮|装得|最多|能装|可以装|容量|标[签注]|印着|写着|可能|通常|应该|似乎|大约|猜|相当于|本来", question + first + second)):
        return ""
    target = re.search(rf"(?:几|多少)([{ITEM_UNITS}])([\u4e00-\u9fff]{{1,8}}?)(?:[啊呢呀么吗了])?$", question)
    if not target:
        return ""
    unit, name = target.groups()
    pattern = re.compile(rf"({_DIGITS})([{ITEM_UNITS}])")
    values, spoken = [], ""
    for line in (first, second):
        found = list(pattern.finditer(line))
        if len(found) != 1 or not re.search(r"里|内|放着|装着|看[见到]|可见|有", line):
            return ""
        number, spoken_unit = found[0].groups()
        noun = line[found[0].end():].strip()
        if not re.match(r"[\u4e00-\u9fff]{0,6}" + name, noun) or re.search("和|旁|而|另|以及|还有|其中|没有", noun.partition(name)[0]):
            return ""
        value = small_number(number)
        if (spoken_unit != unit and (spoken_unit != "个" or unit in "双对副套盒瓶袋罐")
                or not value):
            return ""
        values.append(value)
        spoken = spoken or number
    return "画面里能辨出" + spoken + unit + name + "。" if values[0] == values[1] else ""


def resolve_evidence(rule, first, second, question=""):
    """对照同轮两次观察。有一致依据时读出结果，有遮挡时描述遮挡，未测量时给出相应核对办法。"""
    if rule.labeled:
        return labeled_answer(question, first, second, allow_partial=True) or rule.fallback
    if rule.topic in {"容量", "重量"} and asks_for_total(question):
        totals = {result for line in (first, second) if (result := label_total(question, line))}
        if len(totals) == 1:
            return totals.pop()
        if not totals:
            for line in (first, second):
                if (len(line) <= 40 and readout(rule, line)
                        and re.search(rf"(?:一|每)[小]?[{_PACKS}]", line) and not re.search(r"合计|总共|一共", line)
                        and not re.search(_DIGITS + rf"小?[{_PACKS}]", line.replace("每一", "每"))):
                    return line.rstrip("，。,. ") + "，还没读到总份数。"
    if rule.topic == "内部":
        if counted := _visible_count(question, first, second):
            return counted
        for line in (second, first):
            if grounded(rule, line) and not _CONCEALED.search(first + second):
                return line
        for line in (second, first):
            if (_CONCEALED.search(line) and not _BLOCKED.search(line) and not _EMPTY_SPACE.search(line)
                    and not re.search(_DIGITS + rf"[{ITEM_UNITS}]", line)
                    and not _CONTENTS.search(line)):
                return line
    if (rule.topic == "温度" and re.search("水|杯|体温|汤|肉|食物|内部|中心温", question)
            and not re.search("室温|气温|环境温度|室内温度", question)):
        for line in (first, second):
            if re.search("室温|气温|环境温度|室内温度", line) and not _BLOCKED.search(line):
                if gap := specific_gap(rule, line):
                    return gap
                if not re.search("水温|体温|中心温度", line):
                    return line.rstrip("。,.，") + "，没有读到所问位置的实际温度。"
    if rule.topic != "内部" and grounded(rule, second, question):
        initial = readout(rule, first)
        if not initial or initial == readout(rule, second):
            return second
    if grounded(rule, first, question) and readout(rule, first) and readout(rule, first) == readout(rule, second):
        return first
    if (rule.topic == "容量" and first == second and readout(rule, first) and len(first) <= 48
            and re.search(r"液面|这条线|刻度线|量杯|量筒", question)
            and re.search(r"液面|液体|水面|刻度|读数|水量|量杯|量筒", first)
            and not re.search(r"猜|目测|通常|一般|额定|最大|容积|总容量", first)):
        # 允许按明确的液面或刻度估读，保留模型的“大约”，不把容器规格当剩余量。
        return first
    # 字段、数值和单位都逐次一致的标签读数可照读。内部、别名、时间和温度另有专门的来源要求。
    if (rule.topic in {"重量", "容量", "尺寸", "电池容量", "存储容量"} and readout(rule, first)
            and not (rule.topic == "重量" and _TARE.search(question))
            and not _span_conflict(rule, second, question)
            and readout(rule, first) == readout(rule, second) and not re.search(
                r"约|目测|看起来|可能|比较|猜|相当于|大致|一般|应该|似乎|用过|剩余|还剩|精度|量程", first + second + question)
            and re.search(r"标|说明|写|印|规格|包装|净含量|每瓶|每袋|一罐|每份|表上|刻度|量杯|额定|图上.{0,16}说是", question + second)):
        return second
    if gap := max((specific_gap(rule, line) for line in (second, first)), key=len):
        if rule.topic == "温度" and not re.search(r"蒸汽|水汽|热气|冰块|冰霜", gap):
            for line in (first, second):
                if (line and len(line) <= 24 and not _BLOCKED.search(line) and not _UNKNOWN.search(line)
                        and not re.search(_DIGITS, line) and not re.search(r"没有|未见|无|不|应该|可能", line)
                        and re.search(r"蒸汽|水汽|热气|冰块|冰霜", line)):
                    return line.rstrip("。,.，") + "，" + gap
        return gap
    if (rule.topic in {"重量", "容量", "尺寸"} and first == second and re.fullmatch(
            r"(?:未标|没写|没有标注|未标明|没标出来|没有刻度|没刻度)[。.]?", first)):
        return "图里没有标明" + rule.topic + "读数。"
    # 两次对同一量的读数不同时，不把其中的任一数值报告成确定结果。
    if first and second and readout(rule, first) and readout(rule, second):
        return rule.fallback
    for line in (first, second):
        if clue := _nearby(rule, line, question):
            return clue
    return rule.fallback
