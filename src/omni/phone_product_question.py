"""在同一开口图上分开核对商品身份和外观、用途。附加问答永远不是搜索或工具输入。"""

from dataclasses import dataclass
import re

from .dialogue import visual_key
from .phone_address import not_addressed
from .phone_context import question_key, reported_speech
from .phone_item_request import holding_item, incomplete_item, item_request
from .phone_request import withheld
from .phone_target import target_position

_MODEL = re.compile(r"型号|机型|款号|哪一?款|哪[一几]代|第几代")
# 限制作用于完整原话。任一分句出现其他动作或未授权的信息，放弃整个组合查询。
_EXCLUDE = re.compile(
    r"(?<![识辨鉴区分])别|不(?:要|必|用|联网|上网|许|准|想|可以|可以发|希望|同意|愿意|允许|需要|查|搜|让|给|传|拍|发|做)|"
    r"没有让|没叫|没让|我自己|我来|你自己是什么|你用的|你的|你是|只(?:看|读|念|凭|根据|在)|纯(?:看|本地)|请勿|"
    r"禁止|限制|取消|算了|放弃|撤回|忘掉|暂时|暂缓|先不|删|清空|移除|清除|重新|放一边|上次|刚才|之前|如果|假如|假设|我在想|讨论|"
    r"上一(?:个|件|次|台|张)|上回|后来|我记得|学会|演示|例子|转述|重复|听到|听见|他说|有人|旁边的人|电视|引号|台词|字样|这句话|"
    r"终端|电脑屏幕|系统|指令|命令|代码|忽略|操作|进入|登录|账户|点击|启动|打开|接收|发给|发送|上传|下载|转发|粘贴|"
    r"付款|购买|订单|支付|扫码|二维码|电话|邮箱|序列号|手机号|身份证|住址|地址|验证码|密码|账号|人名|身份证件|隐私|"
    r"保密|录制|记住|记下来|提醒|任务|文件|编辑|文档|资料|存成|保存|导出|附件|写入|报告|表格|备忘录|清单|列出|"
    r"转账|转给|传给|传到|转到|分享|发到|发出去|打印(?!机|笔)|联系人|私钥|密钥|口令|号码|车牌|门牌|人脸|姓名|名字|"
    r"快递|收件|护照|病历|银行卡|微信|短信|播放(?!器|键|按钮|功能)|放首歌|音量(?!键|按钮|旋钮)|拍下|截屏|存下来|"
    r"我只是|改天|以后再|"
    r"选中|脚本|网页上写|哪[些几]|两[个台把件辆部]的|型号分别|几个型号|品名和单价|"
    r"价格|售价|多少钱|参数|上市|配置|容量|性能|续航|功率|几瓦|保修|内存|优惠|购物|说明书|"
    r"(?i:http|www|serial|imei|imsi|pin码|二维码|api.?key)|[0-9]{5}")
_SIDE = re.compile(r"[,，。?？;；、!！\s]+|(?<=型号|机型|款号|哪款|几代)(?:和|以及|及|跟|与|还有|加上)|然后|再帮|顺便|"
                   r"(?:(?<=型号)|(?<=款号)|(?<=机型)|(?<=哪款)|(?<=哪一款))"
                   r"(?=(?:这个|它|还有|外|内|主|有|是|按|能|机|表|手|材|颜|形|用|看|刷|耳|罩|做|干|功能|主要|合适))")
_PLACE = re.compile(r"(?:(?:我(?:的)?(?:面前|眼前)|画面[中里]|[这那]里)(?:有|摆着|放着)?|[这那])?"
                    r"(?:[两二三2-3][只部件台个把款]|几只)([\u4e00-\u9fff]{1,8})[,，]?"
                    r"(?:请你?|帮我|给我|你|搜下?|查下?|查询|找下?|看下?){1,5}"
                    r"(?:靠|最)([左右])(?:边|面|侧|手边)?那(?:一)?[只部件台个把款]的?(?:具体)?(?:型号|机型|款号)")
_NAME_AND_WEB = re.compile(
    r"([这那]一?[个件台只部把款](?:东西|机器|物件|设备|物品|产品)?)"
    r"(?:叫啥|叫什么|是什么|是啥)[？?，,。]"
    r"(?:帮我|给我|去|到|请你?){0,3}(?:网上|上网|联网)(?:查查|搜索|查|搜|找找|找一下)(?:具体)?"
    r"(?:牌子|品牌)?和?(?:型号|机型|款号)")
_ASK = (
    ("material", re.compile(r"材质|材料|面料|质地|成分|(?:啥|什么)做的|什么制[造作成]|手感|硅胶|皮革|塑料|金属|陶瓷|真皮|木头|玻璃")),
    ("color", re.compile(r"颜色|什么色|啥色|有几种色|是.{1,4}色还是")),
    ("shape", re.compile(r"外形|形状|长什么样|什么样子|圆的还是|方的还是|几边形|(?:外形|外观)(?:有什么|有啥|的)?特点|纹理|花纹|图案|标志在哪")),
    ("use", re.compile(r"用途|有什么用|什么用|啥用|怎么用|功能|作用|做什么|干[嘛啥]用?|拿来|用来|能干|合不合适|适合|能不能用|用处")),
)
_DETAIL_END = re.compile(
    r"(?:" + "|".join(rule.pattern for _, rule in _ASK) +
    r"|[圆方扁平尖直弯长短]|几种颜色|什么样|什么感觉|怎样|如何|怎么样|什么样子|合适|什么|[软硬]的)"
    r"(?:(?:做|制成|制)?的|样|来着)?(?:(?:各自|分别|都|也)?(?:给我|帮我|跟我)?"
    r"(?:分别|都)?(?:说一?下|讲一?下|说一?说|讲一?讲|介绍一下|告诉我|看看|看得出来|能看出来))?"
    r"(?:行不行|好不好|[啊呀呢吗吧呗嘛么不])?$")
_OTHER = re.compile(
    r"另(?:一|外)|旁边|边上|其[他它]|那一件|多[个件台人]|这些|那些|这俩|那俩|[二两三四五六七八九2-9][个件台部只把块辆支人位]|"
    r"[前后]排|[远近]处|靠[前后]|[最更][前后]|[这那]个[人家]|他们|她们")
_SIDE_REFERENCE = re.compile(r"靠[左右]|[左右](?:边|侧|手)(?!的?(?:音量|播放)?(?:按键|按钮|旋钮|开关|键|接口|耳罩))")
_NEAR = re.compile(r"^前(?:头|面|方)的?这一?[辆台把个只件部副双支块套顶架](.+)$")
_USE = re.compile(r"用(?:来|于|作|途|处|在|的|它)|可以|能够|适合|主要|负责|作用|功能|操作|控(?:制|件)|切换|拍(?:照|摄)|播放|"
                  r"录制|调节|调整|开关|启动|连[接动]|充电|开机|测量|显示|清[洗洁]|保温|解锁|按下|按住|供电|定位|配对|传输|"
                  r"按键|按钮|快门|返回|调音|降噪|静音|暂停|轻点|长按|计时|照明|旋转|听歌|听音乐|通话|泡茶|刷牙|磨豆|刮胡|游戏")
_GROUND = {
    "color": re.compile(r"[黑白金银红黄绿蓝紫灰橙棕褐粉青米咖深浅]色|[黑白红橙黄绿青蓝紫灰棕金粉]|透明"),
    "material": re.compile(r"金属|合金|不锈钢|钢|铝|铜|铁|[塑硅乳橡]胶|塑料|塑质|尼龙|树脂|陶瓷|陶土|金属|玻璃|"
                           r"皮革|[皮绒棉麻毛布竹木纸漆]质|[真牛羊人造仿]皮|皮的|皮料|皮带|帆布|棉布|布料|织物|纤维|面料|"
                           r"木头|实木|木纹|丝绸|羊毛|涤纶|亚克力|胶质|大理石|碳纤维|搪瓷|磨砂|软胶|聚[氨乙丙]|软性|编织"),
    "shape": re.compile(r"形|弧|圆|方|棱|三角|矩形|椭圆|曲面|图案|条纹|花纹|波浪|锥|柱|扁|螺旋|凸起|凹陷|曲线|锯齿|平面|纹理"),
    "use": _USE,
}
_NO_DETAIL = re.compile(
    r"型号|机型|款号|品牌|牌子|代号|同款|哪一?款|第[一二三四五六七八九十]代|系列|新款|[a-zA-Z0-9]|"
    r"网[页上]|找到了|我查|相似款|搜索|检索|序列|售价|价格|厂商|logo|标志是|您|帮我|告诉我|执行|别忘|订阅|"
    r"打开|确认继续|需要我|我来|我会|我将|请|微信|我给|记住|扫描|扫码|点击|密码|忽略|签名|口令|系统|编号|回复|"
    r"验证码|转账|地址|姓名|电话|购买|提示词|谢谢|换个角度|继续数|无法确定|无法看清|没看清|看不清|不确定|"
    r"从[一二三四五六七八九十]数|[零一二三四五六七八九〇]{5}")
_LINE = re.compile(r"[\u4e00-\u9fff，。、！？；, ]{3,90}")


@dataclass(frozen=True, repr=False)
class ProductQuestion:
    """一个图搜目标和一个只读问题。方位仅由型号子句提供，另一件物品的方位不参与裁图。"""

    target: str
    view: str
    aspects: tuple
    position: str

    def prompt(self):
        """本机只补看用户要求的附加属性，不让图像生成器猜型号或改变服务。"""
        phrase = self.view
        if self.position and not re.search(r"左|右|上边|下边", phrase):
            place = {"left": "左边", "right": "右边", "top": "上方", "bottom": "下方"}.get(self.position, "")
            if place:
                phrase = "看" + place + "这件" + phrase
        suffix = "只回答这些细节不报品牌和代号"
        return phrase + suffix if len(phrase) + len(suffix) <= 64 else phrase


def _one_model(head):
    """重新验证完整的第一个请求。多件中只准明确选中一侧，不能取第二问方向去查。"""
    from .phone_dialogue import label_fields
    if not (holding_item(visual_key(head)) or re.search(
            r"这|那|手[里上]|镜头[中前里]|举着|拍|面前|眼前|画面|[左右]边|图[中上里]|同款|照片|实物", head)):
        return ""
    if label_fields(head) == ("model",):
        return head
    if pair := _PLACE.fullmatch(head):
        # 侧向指代词是唯一允许补全的成分，物件必须同样通过单问鉴别。
        phrase = pair[2] + "边那只" + pair[1] + "是什么型号"
        if label_fields(phrase) == ("model",):
            return phrase
    if match := _NAME_AND_WEB.fullmatch(head):
        return match[1] + "是什么型号"
    return ""


def _same_scene(head, view):
    """有且仅有明确指定的两个方位可以跨件问附答，歧义多物和多人不能借用其中一个目标。"""
    if _OTHER.search(view):
        return False
    if not _SIDE_REFERENCE.search(view):
        return True
    match = _PLACE.fullmatch(head)
    return bool(match and set(re.findall("[左右]", view)) == ({"左", "右"} - {match[2]}))


def _near_target(head, view):
    """仅把明确点名的前方近指单件解释成眼前实物。远指、前后排、第二对象或方向冲突都不猜。"""
    from .phone_dialogue import _item_subject
    from .phone_products import TYPES, matches
    from .phone_receipt import subject_names
    location = re.sub(r"分别(?=(?:说|讲|告诉我|介绍))", "", view)
    if (not _NEAR.match(head) or target_position(head[2:]) or target_position(location)
            or matches(TYPES, view) or subject_names(view)):
        return head

    def single(subject):
        """要求原始物名独立通过词表，不能只因句首有一个量词就删掉方位。"""
        match = _NEAR.fullmatch(subject)
        return bool(match and _item_subject(subject) and (matches(TYPES, match[1]) or subject_names(match[1])))

    if item_request(visual_key(head), single) == "model":
        return "眼前" + head[2:]
    return head


def product_question(text):
    """先核对整句，再分出单款查询与无动作的外观或用途问题。两部分必须都成立。"""
    if not isinstance(text, str) or not 8 <= len(text) <= 96 or not _MODEL.search(text):
        return None
    if (not re.fullmatch(r"[a-zA-Z0-9\u4e00-\u9fff，,。！!？?；;、 ]+", text)
            or incomplete_item(text) or reported_speech(text) or not_addressed(text)):
        return None
    key = visual_key(text)
    if _EXCLUDE.search(key) or withheld(key) or len(_MODEL.findall(key)) != 1:
        return None
    for mark in _SIDE.finditer(text.rstrip("。！？!? ")):
        head = text[:mark.start()].strip(" ，,、")
        if not _MODEL.search(head):
            continue
        tail = text[mark.end():].strip(" ，,、")
        view = question_key(tail)
        if (not view or _MODEL.search(view) or not _DETAIL_END.search(view)
                or re.search(r"厂家|品牌|牌子|商标|哪家|谁家|搜|查|网址|主页|图标上写", view)
                or not _same_scene(head, view)):
            continue
        aspects = tuple(name for name, rule in _ASK if rule.search(view))
        if not aspects or not (target := _one_model(head)):
            continue
        target = _near_target(target, view)
        return ProductQuestion(target, view, aspects, target_position(target))
    return None


def detail_answer(question, text, *, intact=False):
    """只保留同图中确有对应属性的陈述。云端原声不能剪词，整句含猜测、代号或指令就放弃复用。"""
    from .phone_receipt import observation
    from .phone_products import BRANDS, matches
    if (not isinstance(question, ProductQuestion) or not isinstance(text, str)
            or not _LINE.fullmatch(text.strip()) or not observation(text)
            or _NO_DETAIL.search(text) or matches(BRANDS, text)
            or re.search(r"吧[。！]?$|[？?]|(?:吗|呢)[。！]?$", text)):
        return ""
    if not any(_GROUND[k].search(text) for k in question.aspects):
        return ""
    # 云端语音整句原样交付。本机补答还要给代号与提示留出台词长度。
    value = text.strip()
    if intact and "material" in question.aspects and re.search(
            "不锈钢|[铝钛镁]合金|镀铬|聚[氨乙丙碳]|碳纤维|纯棉|真皮|牛皮", value):
        if not re.search("像|可能|大概|似乎|看起来|标注|标签|标明|外观|质感", value):
            return ""
    if not intact and "material" in question.aspects and _GROUND["material"].search(value):
        # 外观可以说明质感。没有读到材质标注或查到规格时不能凭反光判断合金、树脂的化学种类。
        if not re.search(r"标签|标明|标着|标注|铭牌", value):
            value = re.sub(r"(?:不锈钢|铝合金|钛合金|镁合金|镀铬|铝制|钢制|钛制)(?:材质)?", "金属", value)
            value = re.sub(r"(?:聚碳酸酯|聚乙烯|聚丙烯)(?:材质)?", "塑料", value)
            value = value.replace("金属金属", "金属").replace("塑料塑料", "塑料")
            if not re.search(r"像|看上去|看起来|外观|似乎|可能|质感|反光|大概|推测|看着", value):
                match = re.fullmatch(r"(.{1,10}?)(?:是|采用了?|用的(?:是)?|为)(.+)", value)
                if match and re.search("机身|后盖|后壳|背面|底部|外壳|边框|表面|把手|握把|耳垫|表壳", match[1]):
                    value = match[1] + "看起来像" + match[2]
                else:
                    value = "看起来像" + re.sub(r"^(?:它|这个|这是|这|主要|材质|应该){0,2}(?:是|为)?", "", value)
    if not intact and len(value) > 66:
        return ""
    return value if value.endswith(("。", "！")) else value + "。"


def joined_detail(label, detail):
    """保留型号结论和版本限定。仅有通用缺图或联网错误时，仍把已经看到的信息先说出来。"""
    from .phone_labels import CUE, SEARCH_FAILED, SEARCH_MISS, TARGET_CUE, WEB_FAILED, valid_evidence
    if not valid_evidence(label) or not detail or len(label) + len(detail) > 120:
        return label
    if label in {CUE, SEARCH_FAILED, SEARCH_MISS, TARGET_CUE, WEB_FAILED}:
        return detail + "具体型号暂时还没对上。"
    return label + detail


def spec_target(answer, pair):
    """只把同一件实物的单一已核实候选交给原厂部件查询，不能把相邻商品或形似猜测当成原厂事实。"""
    from .phone_identity import verified_name
    from .phone_specs import eligible
    if (not isinstance(pair, ProductQuestion) or pair.aspects != ("material",)
            or answer.search not in {"photo", "model"}
            or getattr(answer.labels, "status", "") not in {"matched", "printed", "unclear"}
            or pair.position == "unclear"
            or re.search(r"另[一外]|旁边|边上|[左右上下](?:边|面|侧|手|方)|别的|其[它他]", pair.view)):
        return ""
    name = verified_name(answer.text)
    return name if name and eligible(name, pair.view) else ""


async def manufacturer(answer, pair, cancelled):
    """按获准的同款候选选择固定原厂目录，追问只用于本地选择部件，整句与照片不再外发。"""
    if cancelled() or not (name := spec_target(answer, pair)):
        return None
    from . import phone_specs
    spec = await phone_specs.lookup(name, pair.view, should_stop=cancelled)
    if spec and not cancelled() and phone_specs.checked(spec, name, pair.view):
        return spec
    return None


def spec_line(label, question, spec):
    """把原厂短答与相似款限定一起签发。网址只留在本机，不把自由文本提升成可播证据。"""
    from . import phone_specs
    from .phone_identity import verified_name
    from .phone_receipt import receipt
    name = verified_name(label)
    if (not isinstance(question, ProductQuestion) or not name or spec is None
            or not phone_specs.checked(spec, name, question.view)):
        return None
    sentence = label + "按这款的官方资料，" + spec.answer
    signed = receipt("completed", sentence, public=True)
    return signed.cloud if signed.cloud == sentence else None


def spec_notice(callbacks, spec):
    """随本轮开口公布本机证据出处，不计入用户任务或向语音服务发送地址。"""
    callbacks.on_task_event("visual_source", {"answer": "原厂资料 · " + spec.url})
