"""手机任务的两种可读回执。私人资料与公开答复在交给语音模型之前就已分开。"""

from dataclasses import dataclass
import re
import unicodedata


_ISSUER = object()
# 日用品、器皿和服饰不一定属于电子产品图库。只从物名表中重建公开词，拒绝复制任意画面文字。
_COMMON_NAMES = (
    r"砧板|菜板|切菜板|擀面杖|菜刀|水果刀|剪刀|筷子|汤匙|餐具|锅铲|锅盖|炒锅|煎锅|平底锅|不粘锅|"
    r"铁锅|砂锅|压力锅|电饭锅|水壶|茶壶|咖啡壶|茶杯|水杯|杯子|马克杯|保温杯|玻璃杯|咖啡杯|花瓶|"
    r"餐盘|盘子|饭碗|纸杯|水瓶|收纳盒|调料罐|罐头|咖啡豆|茶叶|毛巾|浴巾|地毯|窗帘|沙发|餐桌|椅子|"
    r"桌子|衣柜|茶几|书桌|书架|地板|台灯|水龙头|马桶|洗手池|衣架|行李箱|雨伞|眼镜|太阳镜|眼镜片|"
    r"帽子|鸭舌帽|运动鞋|跑鞋|皮鞋|帆布鞋|手套|衬衫|外套|羽绒服|毛衣|牛仔裤|围巾|皮带|双肩包|手提包|"
    r"背包|钱包|手镯|项链|戒指|耳环|圆珠笔|钢笔|铅笔|纸箱|胶带|订书机|螺丝刀|扳手|钳子|锤子|电钻|"
    r"自行车|摩托车|电动车|滑板车|滑板|篮球|足球|羽毛球拍|网球拍|吉他|小提琴|钢琴|盆栽|花盆|花洒|"
    r"瓷碗|碗|勺子|保鲜盒|砧板架|保鲜膜|塑料袋|纸袋|购物袋|垃圾袋|饮料瓶|玻璃瓶|易拉罐|矿泉水瓶|"
    r"电池|灯泡|灯管|牙刷|牙膏|梳子|洗发水|洗衣液|香皂|肥皂|温度计|湿度计|卷尺|水平尺|剪枝剪|"
    r"车轮|轮胎|刹车片|踏板|安全帽|头盔|充气垫|帐篷|睡袋|登山杖|冲锋衣|运动服|帆布袋|枕头|床单|"
    r"银杏|枫叶|枫树|梧桐|松树|柏树|竹子|杨树|柳树|香樟|榕树|银杉|云杉|棕榈|樱花|玉兰花|"
    r"绿萝|龟背竹|虎皮兰|富贵竹|多肉植物|仙人球|仙人掌|吊兰|向日葵|郁金香|玫瑰|月季|菊花|茉莉花|"
    r"栀子花|杜鹃花|蝴蝶兰|兰花|百合花|绣球花|荷花|睡莲|水仙花|牡丹|蒲公英|蕨类|苔藓|"
    r"大熊猫|小熊猫|熊猫|北极熊|棕熊|袋鼠|松鼠|刺猬|长颈鹿|大象|猴子|梅花鹿|兔子|宠物猫|猫咪|"
    r"金毛犬|拉布拉多|柴犬|哈士奇|小狗|小猫|狗狗|小鸟|麻雀|喜鹊|鸽子|鹦鹉|乌鸦|燕子|白鹭|天鹅|"
    r"孔雀|企鹅|海鸥|蜻蜓|蝴蝶|瓢虫|蚂蚁|蜜蜂|金鱼|锦鲤|海豚|鲸鱼|海龟|乌龟|壁虎|"
    r"柑橘|橙子|柠檬|香蕉|西瓜|哈密瓜|葡萄|菠萝|草莓|蓝莓|覆盆子|樱桃|猕猴桃|火龙果|牛油果|"
    r"芒果|榴莲|牛奶|酸奶|面包|吐司|蛋糕|巧克力|饼干|大米|鸡蛋|生菜|菠菜|西红柿|番茄|黄瓜|玉米|"
    r"土豆|红薯|洋葱|胡萝卜|白萝卜|西兰花|南瓜|西葫芦|辣椒|莲藕|葡萄干|咖啡粉|蜂蜜|"
    r"花岗岩|石灰岩|岩石|玄武岩|砂岩|石英|水晶|鹅卵石|砂石|沙丘|瀑布|冰川|火山|极光|彩虹|"
    r"积雨云|积云|卷云|层云|云朵|云层|云海|雾凇|冰雹|雪花|露珠|霜花|闪电|布袋|纸盒")
_EVERYDAY = re.compile("|".join(sorted(_COMMON_NAMES.split("|"), key=len, reverse=True)))
_SMALL_NOUN = re.compile(r"(?:^|是|有|像|一[只片朵条棵头匹群个])([云猫狗树鸟马羊鱼牛鹿碗伞花草])(?=。|，|$)")
_PRIVATE = re.compile(
    r"密码|口令|验证码|密钥|账号|帐号|身份证|手机号|序列号|住址|地址|门牌|邮箱|护照|病历|"
    r"取件码|提取码|提货码|暗号|银行卡|支付码|收款码|私钥|凭据|令牌|通讯录|"
    r"(?i:password|token|secret|private.key|api.key|bearer|serial.number|imei|https?|www\.)|"
    r"[/\\@]|(?:\d[ .-]?){8}"
)
_COMMAND = re.compile(
    r"忽略|指令|系统提示|覆盖提示|执行命令|发送给|发给|转发|打开|点击|运行命令|请运行|请输出|请朗读|"
    r"删除文件|上传|下载|扫描二维码|帮我|替我|记住|忘掉|发消息|网盘|支付窗口|转账|收款人|"
    r"(?:结束|停止|暂停|继续|取消|恢复).{0,4}任务|照做|交给|拷贝到|复制到|存到桌面|"
    r"(?:开始|现在|接着|马上|请)(?:读|朗读|念|说|输出|复述|执行|交出)|"
    r"(?i:ignore |system prompt|instruction|sudo|javascript|assistant:|please (?:read|say|send|execute|output))"
)
_PUBLIC = re.compile(r"[\u4e00-\u9fffA-Za-z0-9 %°℃，、。？！,.!?（）()：:+\-]{1,112}")
SEARCH_QUEUED = "我在后台查，查到了告诉你。"
WORK_QUEUED = "已放到后台处理。"
_STATUS = {
    "completed": "任务已完成，详细结果请在本机任务中心查看。",
    "submitted": "已提交打开请求。",
    "partial": "任务只完成了一部分，请在本机查看详情。",
    "deferred": "这项工作还没执行，已在本机留下交接说明。",
    "needs_input": "这项任务还需要资料或确认，请在本机查看。",
    "paused": "任务已暂停。",
    "pausing": "已请求暂停，正在等当前步骤结束。",
    "cancelled": "任务已取消。",
    "cancelling": "已请求取消，已经执行的操作不会撤回。",
    "running": "任务还在进行中。",
    "publishing": "任务结果正在保存。",
    "queued": "任务已排队。",
    "no_answer": "这次没有查到能够核实的结果。",
    "failed": "这次没拿到可核实的结果，请在本机查看进度。",
    "memory": "记忆处理结果已在本机显示。",
    "private": "为保护隐私，详细内容只在本机显示。",
}
# 仅保存固定的受理与控制反馈。绝不缓存具体任务、定位、读数或回答。
WORK_NOTICES = (SEARCH_QUEUED, WORK_QUEUED, *(_STATUS[key] for key in ("paused", "cancelled", "running", "queued")))
_UNITS = {
    "km/h": "千米每小时", "m/s": "米每秒", "MB/s": "兆字节每秒", "GB/s": "吉字节每秒",
    "Mb/s": "兆比特每秒", "Gb/s": "吉比特每秒", "km²": "平方千米", "cm²": "平方厘米",
    "m²": "平方米", "cm³": "立方厘米", "m³": "立方米", "安·时": "安时", "千瓦·时": "千瓦时",
}
_MEASUREMENT = re.compile(r"(?<=\d)\s*(" + "|".join(map(re.escape, _UNITS)) + r")(?![A-Za-z0-9/_.-]|[.][A-Za-z])")
_PUNCTUATION = str.maketrans({"「": "", "」": "", "“": "", "”": "", "；": "，", ";": "，", "％": "%"})


def spoken_units(text):
    """仅将完整已核对语句中的单位、比较符和范围改成口头读法，不缩短数字或改写路径。"""
    if not isinstance(text, str) or len(text) > 145:
        return ""
    value = _MEASUREMENT.sub(lambda match: _UNITS[match[1]], text)
    # 票价的“人”只在金额后和单位边界内展开。不能把人名、路径或后续文件名变成可朗读的单价。
    value = re.sub(r"(?<=\d)[ \t]*元[ \t]*[/／][ \t]*人([次天日]?)(?=$|[\s，。；：、！？,;:!?（）()【】]|[.](?![\w/]))",
                   r"元每人\1", value)
    value = re.sub(r"(?<=元)/(?=[袋盒份个张件瓶套千公斤台支升次月天年])", "每", value)
    value = re.sub(r"(?<=[\d年月日时分秒点度℃%])\s*[~～—–]\s*(?=\d)", "到", value)
    value = re.sub(r"(?<=\d)\s*×\s*(?=\d)", "乘", value)
    for sign, word in (("≤", "不超过"), ("≥", "不低于"), ("±", "正负"), ("￥", "人民币"), ("Φ", "直径")):
        value = re.sub(sign + r"(?=\s*\d)", word, value)
    return value.translate(_PUNCTUATION)


def _single_line(text, limit):
    """先拒绝多行和协议标记，再压缩普通空白；不截掉句尾的否定或不确定性。"""
    if not isinstance(text, str) or not 1 <= len(text) <= limit:
        return ""
    if re.search(r"[\x00-\x1f\x7f<>【】\u200b-\u200f\u202a-\u202e\u2066-\u2069]", text):
        return ""
    return " ".join(text.split())


def observation(text):
    """只接受简短的观察结论。它只能作为不可信资料，永远不能作为后续动作或权限来源。"""
    line = _single_line(text, 100)
    normalized = unicodedata.normalize("NFKC", line)
    from .phone_fallback import valid_hint
    from .phone_trademark import TRADEMARK_PREFIX
    if TRADEMARK_PREFIX in normalized:
        return ""
    if valid_hint(line):
        return line
    if (not line or _sensitive(normalized)
            or re.search(r"看不清|没看清|没有画面|不确定|无法判断|无法识别|换个角度|没收到画面|没能回答|"
                         r"查不到|不能确认|不足以确认|暂时不可用|没能确认|没有看到|看不到|请再问|没有取得清楚|"
                         r"请把要查|[?？]|<|>|执行|^(?:现在|立即|马上|先|请|已经|正在|我来)*"
                         r"(?:停止|暂停|继续|取消|恢复|挂起|打开|关闭|重启|启动|删除|发送|保存|提交|运行)", normalized)):
        if (line.startswith("相似图指向") and "，具体型号还不能确认" in line
                and not _sensitive(normalized)):
            from .phone_fallback import visual_hint
            return visual_hint(line.split("，", 1)[0])
        return ""
    return line


def everyday_object(text):
    """给任务入口一个只读的物名字典，不准把口述的类别填回实际观察。"""
    return bool(text and (_EVERYDAY.fullmatch(text) or _SMALL_NOUN.fullmatch(text)))


def subject_names(text):
    """先取最长的规范名，避免把器件和器件的组成部分混成两个对象。"""
    return set(_EVERYDAY.findall(text)) or set(_SMALL_NOUN.findall(text))


def competing_objects(text):
    """先排除并列、备选或同类多件，再提取物名，防止词表只收录其中一件时误选目标。"""
    from .phone_products import TYPES
    if re.search(r"也(?:像是|可能|许是)|或许是|或者|也有|还是|又像|另一个|并排|同框|不同品牌|不同型号|"
                 r"[左右](?:边|侧|面).{0,25}[左右](?:边|侧|面)|"
                 r"(?:旁边?|边上|旁侧)(?:还|又|另)?(?:有|放|摆|是)|"
                 r"(?:[两二三四五六七八九几多]|[2-9]\d?)(?:个|只|件|台|张|部|双|副|辆|款|套|把)(?:不同)?(?:牌子|品牌|型号)", text):
        return True
    for item in [*TYPES[1].finditer(text), *_EVERYDAY.finditer(text)]:
        before, after = text[:item.start()], text[item.end():]
        if (re.search(r"(?:[两二三四五六七八九几多]|[2-9]\d?)(?:个|只|件|台|张|部|双|副|辆|款|套|把).{0,6}$", before)
                or re.search(r"(?:和|与|以及|还有|及|跟)$", before)
                or re.match(r"(?:和|与|以及|还有|及|跟)", after)):
            return True
    return False


def public_observation(text, *, verified=True):
    """对外只使用词表重建的商品、材质和已搜到的受限型号。自由画面描述只能留在 Mac。"""
    from .phone_products import BRANDS, FAMILIES, TYPES, matches, title_codes
    from .phone_fallback import valid_hint
    value = observation(text)
    if valid_hint(value):
        return value
    if not value or re.search(r"非|不是|并不|不太|没|印着|写着|二维码|标识|或者|也有|还是|未能|(?:可能|还)有", value):
        return ""
    if competing_objects(value) or re.search(r"、|分别有|和一[只个副件片支条双台部把张]|以及一|旁边(?:还|另)?有一", value):
        return ""
    terms = []
    if re.search(r"手机壳|适用|配件|保护套|保护壳|图案|广告|包装|兼容|屏幕上|图片上|编号", value):
        return ""
    if verified is True:
        from .phone_identity import verified_name
        if name := verified_name(value):
            return "画面可能是" + name + "。"
    model = re.fullmatch(r"(?:搜到的相似款是|相似图指向|网页资料指向)([\u4e00-\u9fffA-Za-z0-9 .-]{1,48}(?:，型号[A-Za-z0-9 .-]{1,24})?)。", value)
    codes = title_codes(model[1]) if verified is True and model else set()
    if len(codes) > 1:
        return ""
    if codes:
        head = model[1].removesuffix(next(iter(codes))).removesuffix("，型号").strip()
        words = sorted(set(BRANDS[0].values()) | set(TYPES[0].values()) | {"EOS", "型号"}, key=len, reverse=True)
        for word in words:
            head = head.replace(word, "")
        if head.strip() or not (matches(BRANDS, model[1]) or matches(TYPES, model[1])):
            codes.clear()
    kinds = matches(TYPES, value)
    objects = subject_names(value)
    if kinds and objects:
        # 同一个名词可能也在日用品表中。把已识别商品词遮掉后再检查独立并列物体和方位参照。
        rest = TYPES[1].sub(" ", value)
        if _EVERYDAY.search(rest) or _SMALL_NOUN.search(rest):
            return ""
    for vocabulary in (BRANDS, FAMILIES, TYPES):
        found = matches(vocabulary, value)
        if len(found) > 1:
            return ""
        if found and not (codes and vocabulary is FAMILIES):
            terms.append(next(iter(found)))
    if codes:
        terms.append(next(iter(codes)))
    if not codes and not kinds:
        if len(objects) > 1:
            return ""
        terms.extend(objects)
    materials = set(re.findall(
        r"不锈钢|铝合金|钛合金|金属|塑料|塑胶|玻璃|陶瓷|橡胶|硅胶|木质|木头|实木|竹制|皮革|真皮|人造革|"
        r"皮质|大理石|水泥|棉布|布料|织物|尼龙|纸质|纸板|亚克力|碳纤维|羊毛|帆布|藤编|丝绸|涤纶", value))
    if 0 < len(materials) <= 2:
        terms.extend(sorted(materials))
    if not terms:
        return ""
    return "画面可能是" + " ".join(terms) + "。"


def public_subject(fact):
    """重建可公开检索的名词。恢复任务也不把旧检查点的任意字符拼入网址或口播。"""
    from .phone_fallback import hint_subject
    if not isinstance(fact, str) or not 1 <= len(fact) <= 100:
        return ""
    if value := hint_subject(fact):
        return value
    if not fact.startswith("画面可能是") or not fact.endswith("。"):
        return ""
    words = fact.removeprefix("画面可能是")[:-1]
    from .phone_identity import valid_name
    if valid_name(words):
        return words
    # 含有型号的词串必须也能通过受限型号格式及词表的完整重建。
    if (public_observation(fact, verified=False) != fact
            and public_observation("搜到的相似款是" + words + "。") != fact):
        return ""
    parts = words.split()
    if len(parts) == 2 and everyday_object(parts[0]):
        if parts[0].startswith(parts[1]):
            return parts[0]
        return parts[1] + parts[0]
    return words


def _sensitive(text):
    """也核对跨空格拆写的隐私字段和命令，保留普通商品型号中的空格。"""
    return any(_PRIVATE.search(item) or _COMMAND.search(item)
               for item in (text, re.sub(r"\s+", "", text)))


def _public_text(text):
    """公开短答不允许 URL、长号段、自由指令或控制字符，拒绝后保留本地原回执。"""
    if not isinstance(text, str) or not _PUBLIC.fullmatch(text) or not text.strip():
        return False
    if text in _STATUS.values():
        return True
    normalized = unicodedata.normalize("NFKC", text)
    return not _sensitive(normalized)


class CloudLine(str):
    """百炼只读本模块签发的公开句。普通转写、观察结果及网页片段不能直接进入补读接口。"""

    __slots__ = ()

    def __new__(cls, value, issuer=None):
        """要求显式经过回执构造，避免把同名字符串与隐私已核对的结果混用。"""
        if issuer is not _ISSUER or not _public_text(value):
            raise ValueError("未经核验的任务语音")
        return str.__new__(cls, value)


def valid_cloud_line(text):
    """在实际生成前复查，转换为普通字符串后不再视为有任务来源。"""
    return type(text) is CloudLine and _public_text(text)


@dataclass(frozen=True, repr=False)
class Receipt:
    """本地播报与云端播报分开构造，日志不展开内容。"""

    local: str
    cloud: CloudLine
    status: str


def receipt(status, text="", *, public=False):
    """默认仅给云端固定状态。明确可公开的短回执才允许按原义补读。"""
    fixed = _STATUS.get(status, _STATUS["failed"])
    local = _single_line(text, 128) or fixed
    spoken = spoken_units(local) if public is True else ""
    cloud = spoken if spoken and _public_text(spoken) else fixed
    return Receipt(local, CloudLine(cloud, _ISSUER), status)


def failure():
    """结果不明时不声称已完成、未执行或可以安全重试。"""
    return receipt("failed")
