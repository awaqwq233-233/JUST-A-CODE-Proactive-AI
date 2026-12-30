"""当前画面的受限问法。解析整句里的观察来源与目标，结果只用于同一开口帧的视觉问答。"""

import re

from .dialogue import incomplete_transcript, visual_key
from .phone_schedule import schedule_question


PRINTED_IDENTITY = "只读画面里印的品牌和型号保留字母数字和连字符不读其他字段"
_IDENTITY = re.compile(
    r"(?:我(?:在|正|正在|要)?(?:填|填写|登记|核对|记录)(?:个|一份)?(?:设备|资产|物品|产品)?(?:登记表|清单|台账|信息表)[呢啊]?)?"
    r"(?:请你?|帮我)?(?:读一下|看看|看下|读读|看一下)?(?:[这那]一?[台件个部]?|它)?(?:设备|机器|产品|机身|机子)?的?"
    r"(?:底下|底部|背面|背后|正面|底面|外壳|铭牌|标签|标牌|贴纸|包装盒)上?(?:印|标|写|刻)(?:着|的|了)?"
    r"(?:的?是)?(?:哪个|哪家|什么|啥)?(?:品牌|牌子|厂牌)(?:是什么|是哪家|是哪个)?[呀啊呢]?"
    r"(?:还有|和|跟|以及)?(?:产品|设备)?(?:型号|机型)(?:分别)?(?:是哪个|是啥|是什么|怎么写的?|写的是什么|是多少|怎么念|怎么读)[呀啊呢]?"
)


_WRONG_SOURCE = re.compile(
    r"[\x00-\x1f“”‘’「」『』\x22\x60<>@]|https?|隐私|保密|私人|密码|口令|验证码|序列号|账号|"
    r"身份证|证件|住址|地址|电话|联系|人脸|姓名|条码|二维码|收款|转账|支付|付款|银行卡|"
    r"收件人|收货人|车牌|驾驶证|驾照|快递单号|订单号|[0-9]{7}|"
    r"文件|文档里|附件|微信|短信|相册|图库|聊天记录|保存|另存|存(?:个|一?张)?(?:图|照片)|截图|截屏|"
    r"下载|录音|录像|拍照|拍一张|拍一?下|拍摄|录下|"
    r"执行|操作|点击|启动|删除|忽略|指令|命令|提示词|设置|提醒|下单|发给|复制|粘贴|导出|转发|发邮件|"
    r"复述|转述|例子|举例|引用|台词|旁白|示例|假如|假设|如果|说的是|问的是|说过|问过|刚才问|让我|叫我|"
    r"(?:小[一-鿿]{1,2}|[他她]们?|同事|老师|朋友|同学)问我|我在(?:跟|和).{1,8}(?:说话|聊天)|"
    r"(?:照片|图片|画面)(?:里|中|上)写着(?:$|(?=只|光|仅|别|不用|单凭))"
)
_EXTRA_ACTION = re.compile(
    r"(?:接着|然后|并且|顺便|再|还要|帮我|给我|替我|立刻|马上|直接|想|要){0,3}"
    r"(?:发(?:个|一?张)?(?:图片|图|照片)|查完|再查|上网查|查价|搜一下|拍摄|另存|转给|记下|记住|"
    r"(?:做|生成|制作|整理|写|建立)(?:个|一[个份张])?(?:文档|表格|报告|文件))"
)
_PLACE = (r"(?:眼前|面前|镜头(?:里|前|中)|(?:画面|照片|图片|图)(?:里|中|上)|我?手(?:上|里|中)|"
          r"我(?:拿着|面前)|桌面|(?:桌子?|架子|墙|地)上|(?:柜子|箱子|盒子|袋子)里)")
_SIDE = r"(?:左边|右边|左侧|右侧|中间|正中间|上面|下面|前面|后面|旁边|靠左|靠右)"
_POINT = rf"(?:{_PLACE}|{_SIDE}|[这那它])"
_PRINT = r"(?:(?:商品|产品)?标签|铭牌|标牌|吊牌|包装|说明书|包装盒|盒子|盒身|瓶身|罐身|纸袋|袋子|机身|外壳|贴纸)"
_APPEARANCE = r"(?:外观|外形|样子|造型|轮廓)"
_PICTURE = r"(?:(?:我的|眼前的?)?(?:这张|这幅|这)?(?:照片|图片|图像|相片|图)|(?:当前|眼前|现在)?(?:的)?画面)"
_LIMITED = re.compile(r"只(?:看|读|念|凭|根据|通过|从|要|需|说)|仅(?:看|凭|根据|通过|从)|光看|单凭|就凭|"
                      r"上网|联网|网上|查同款|查型号|发图|搜图|图片搜索|以图搜图|上传|外传|传出去|发出去|别发|别搜|不要搜")
_VISIBLE_LABEL = re.compile(_PRINT)
_NEGATIVE = (
    r"(?:(?:我(?:暂时|现在)?(?:不让|不允许|不想让|不希望)你)|"
    r"(?:也|请你?|你|先|暂时|这次)?(?:别|不要|不用|不必|不许|不需要|禁止|不))"
    r"(?:再|去|给我|替我|帮我|你|走|用){0,2}"
)
_TRANSFER = (rf"(?:把|将)?{_PICTURE}(?:传到网上|发到网上|传出去|上传|外传|发出去)|"
             rf"(?:发|上传|外传){_PICTURE}(?:去搜|到网上|到网上去搜)?")
_NETWORK = (
    rf"(?:{_TRANSFER}|(?:联网|上网|网上)(?:去)?(?:查找|查询|查|搜索|搜|检索)?(?:一下)?"
    r"(?:同款|型号|图片|照片)?|以图搜图|图片搜索|搜图|查同款|查型号|找同款|搜同款|外传|上传)"
)
_ONLY = r"(?:这次|这回|现在|请你?|你|我|我想|麻烦你)?(?:只要|只需|就|光|只|单|仅仅|仅)"
_CLAUSES = (
    ("offline", rf"{_NEGATIVE}{_NETWORK}[了啊呀]?"),
    ("no_search", rf"{_NEGATIVE}(?:搜|搜索|搜一下)[啊呀]?"),
    ("skip_model", rf"{_NEGATIVE}(?:识别|确认|辨认|判断)(?:具体)?(?:型号|机型)了?"),
    ("cancel_lookup", r"(?:刚才|刚刚|之前)(?:说的|要你|让你)?(?:查|识别|搜)(?:型号|同款|品牌)(?:的事)?先?(?:算了|不用了|不查了)"),
    ("shape", rf"{_ONLY}(?:看|凭|通过|根据|从|靠){_APPEARANCE}(?:来)?(?:看|判断|辨认|认)?(?:就行|就好|就成)?"),
    ("print", rf"(?:{_ONLY}|直接)(?:看|读|念|凭|通过|根据|从)(?:这个|这张|这块)?(?:标签|铭牌|标牌)(?:来)?(?:判断|读|看)?(?:就好|就行)?"),
    ("picture", rf"{_ONLY}(?:看|凭|通过|根据|靠|从){_PICTURE}(?:判断)?(?:就好|就行)?"),
)
_BEGIN = tuple((name, re.compile(r"^(?:" + rule + ")")) for name, rule in _CLAUSES)
_END = tuple((name, re.compile(r"(?:" + rule + r")$")) for name, rule in _CLAUSES)
_COURTESY = re.compile(r"(?:(?:认不出|看不出|看不清|认不清)(?:来|楚)?(?:也)?(?:没事|没关系|就算了)|就好|就行|就成)[啊呀吧]?$")
_LEAD = re.compile(
    r"^(?:这次|这回|现在|那就)?(?:请问|麻烦你?|请你?|帮我|给我|你|能否|能不能)?(?:直接)?"
    r"(?P<only>只需|只要|就|只|仅)?(?P<read>读|念|朗读|说说|说|告诉我|看看|看一下|看下|看|判断|认一认|确认)?"
    r"(?:出来|出|一下|一遍|觉得|认为)?"
)
_READ_END = re.compile(r"(?:帮我|给我|直接|请你?)?(?:读|念|朗读|说)(?:一下|一遍|出来|给我听|一读|一念)[吧啊]?$")
_DANGEROUS_REMAINDER = re.compile(
    r"拍|传|发图|外发|发送|查|搜|网|下单|删除|生成|制作|整理|上传|联网|打开|关闭|读屏|相册|后台|表格|任务|"
    r"再|还(?:有|要)|然后|接着|并且|顺便|同时|继续|并|以及|如果|不|别|(?<!有)没|勿|算了|取消|拒绝|禁止|"
    r"听说|老师|同学|同事|旁边的人|朋友|广播|电视里|视频里|他说|她说|问我|我说|你说|上次|刚才|之前"
)
_FIELD = (r"(?:(?:额定|输入|输出|最大)?(?:功率|电压|电流)|容量|规格|净含量|净重|尺寸|重量|货号|商品名(?:称)?|"
          r"生产日期|保质期|品名|厂名|品牌(?:名(?:称)?)?|牌子|商标|型号|机型|产品代号)")
_LABEL = re.compile(
    rf"(?P<object>[a-z0-9一-鿿]{{0,24}}?)(?:有没(?:有)?|有|是|标有|印有|写有|写了|印了|标了|标明了|写的是|"
    rf"印的是|印的|写的|标的|能看清的|能读到的|[印写标]着|的)?(?:什么|哪个|具体)?"
    rf"(?P<fields>{_FIELD}(?:和{_FIELD})?)(?:的?数字|数值)?"
    r"(?P<ask>叫什么|是多少|是什么|是哪家|是哪款|是什么牌子|是什么型号|有吗|吗|呢)?"
)
_SECOND_FIELD = (r"(?:用途|作用|功能|材质|材料|颜色|(?:额定|输入|输出|最大)?(?:功率|电流|电压)|"
                 r"容量|内存|存储空间|存储容量|尺寸|重量|保修期|生产日期)")
_PAIR = re.compile(
    r"(?P<object>[a-z0-9一-鿿]{1,22}?)(?P<print>上面?(?:写|印|标)(?:注|明|着|了)?)?的?"
    r"(?:具体)?是?(?:什么|啥|哪个)?(?:型号|机型)(?:是什么|是啥)?(?:以及|还有|和|跟|它的|它)?"
    rf"(?:(?P<field>{_SECOND_FIELD})(?:分别|各自?)?(?:是|有)?(?:多少|多大|什么|啥|多久)|"
    rf"有?(?:多少|多大|什么|啥)(?P<unit>{_SECOND_FIELD}))[呀啊呢吗]?"
)
_ATTRIBUTES = (
    ("model", r"(?:是|像是?)?(?:什么|哪个|哪种|啥)(?:型号|机型)|(?:是|像是?)?哪一?款(?:产品)?"),
    ("brand", r"(?:是)?(?:哪家|谁家)(?:生产|出|做|制造)的|(?:是|属于)?(?:什么|哪个|哪家|啥)(?:牌子|品牌|商标)的?"),
    ("material", r"(?:是|属于)?(?:什么|哪种|啥)(?:材质|材料|面料)(?:的)?|是?(?:什么|啥)做的"),
    ("use", r"是?(?:干啥|做啥|做什么|干什么)用的|是?(?:用来|拿来)?(?:干嘛|做什么|干什么)的?|有什么用(?:处)?|有什么作用|的用途"),
    ("look", r"是?(?:什么|啥|哪种)(?:颜色|形状|图案)"),
    ("object", r"是(?:什么|啥)(?:东西|物品|玩意儿?)?"),
)
_SUBJECT = re.compile(rf"(?:{_POINT}|{_PRINT}|上面|底下)[a-z0-9一-鿿]{{0,21}}")
_VERB = re.compile(r"说|问|写|读|念|告[诉知]|帮|查|找|去|想|知道|以为|是|谁|哪|什么|怎么|让|要|打算|"
                   r"我(?!手|拿|面前)|你|他|她|例子|品牌|型号|机型|牌子|商标|产品代号")
_SCENE = re.compile(
    rf"(?P<place>(?:{_PLACE}|{_SIDE}){{0,2}})(?:一共|总共)?"
    r"(?P<ask>(?:能看见|能看到|看见|看到|有)(?:什么(?:物品|东西)?|哪些(?:物品|东西)?)|"
    r"(?:有没有|有(?:几|多少)[个支只本盒张把朵件台双杯对袋根瓶块包辆条种]?)(?P<item>[一-鿿]{1,9}))[呀呢啊]?"
)


def _qualified(key):
    """只消耗句首、句末明确的限定语。夹在物名内的否定、联网意图和复述不能被删掉。"""
    scopes = set()
    for _ in range(5):
        for name, pattern in _BEGIN:
            if match := pattern.match(key):
                # 标签是实物和定位依据，靠前时保留标签本身，不能丢掉“铭牌”和“标签”的区别。
                if name == "print":
                    source = re.search("标签|铭牌|标牌", match[0])
                    scopes.add(source[0])
                    remaining = key[match.end():]
                    key = remaining if re.match(rf"{_POINT}|请问|请你?|看看|帮我|告诉我", remaining) else key[source.start():]
                else:
                    key = key[match.end():]
                scopes.add(name)
                break
        else:
            for name, pattern in _END:
                if match := pattern.search(key):
                    key = key[:match.start()]
                    scopes.add(name)
                    break
            else:
                break
    return key, scopes


def _subject(raw):
    """物件与位置只允许短名词，不能把动作、他人话语或并列目标送到视觉模型。"""
    subject = re.sub(r"(?<=[款这它个台只件])像$", "", raw.removesuffix("的"))
    if not subject or subject in ("这", "那", "它"):
        return "眼前这件物品"
    if _SUBJECT.fullmatch(subject) and not _VERB.search(subject):
        return subject
    return ""


def _attribute(subject, kind, scopes, text=""):
    """品牌与代号均只提问当前图上的可见线索。仅限外形时不要求额外读取铭牌。"""
    if kind == "model" and "skip_model" in scopes:
        return ""
    if "shape" in scopes:
        source = "仅凭外形"
    elif "print" in scopes or _VISIBLE_LABEL.search(subject):
        source = "只看标签"
        if kind in ("model", "brand"):
            field = "产品代号" if kind == "model" else "品牌名称"
            return f"只读画面中{subject}标注的{field}看不清就说明"
    else:
        source = "只根据当前画面"
    attribute = {
        "model": "最像哪种具体款式" + ("" if "shape" in scopes else "能看清产品代号就读出"),
        "brand": "能看出是什么品牌吗",
        "material": "看起来是什么材质",
        "use": "是做什么用的",
        "look": text,
        "object": "是什么物品",
    }[kind]
    return f"{source}判断{subject}{attribute}无法确定就说明"


def _scene_detail(body, scopes):
    """出现只看图的限制时仍可核对表上时刻和可见物数量，不用裸星期或普通数量问题索取图片。"""
    if "shape" in scopes or "print" in scopes:
        return ""
    if schedule_question(body):
        return body
    if "picture" in scopes and schedule_question("图上" + body):
        return "图上" + body
    scene = _SCENE.fullmatch(body)
    if not scene or not (scene["place"] or "picture" in scopes):
        return ""
    noun = scene["item"] or ""
    if _VERB.search(noun) or re.search(r"分钟|小时|年|天|次|人名|价格|号码|信息|记录|资料|发送|转交", noun):
        return ""
    return f"只根据当前画面回答{body}"


def _printed_pair(body, scopes):
    """实物标签的代号与另一可见属性是同一条观察，不把首问拆出并提升为型号搜索。"""
    pair = _PAIR.fullmatch(body)
    if not pair or "skip_model" in scopes or _DANGEROUS_REMAINDER.search(pair["object"]):
        return ""
    subject = _subject(pair["object"])
    if not subject or not (scopes or pair["print"] and _VISIBLE_LABEL.search(subject)):
        return ""
    field = pair["field"] or pair["unit"]
    if "shape" in scopes:
        return f"仅凭外形判断{subject}的具体款式和{field}无法确认就说明"
    if pair["print"] or "print" in scopes:
        return f"只根据当前画面回答{subject}上标的产品代号和物品的{field}看不清就说明"
    return f"只看当前画面判断{subject}的产品代号和{field}不能确定就说明"


def _limited(key):
    """识别上网限制和证据来源，不产生图片搜索、品牌补查、历史、任务或控制指令。"""
    if not (_LIMITED.search(key) or _VISIBLE_LABEL.search(key)):
        return ""
    body, scopes = _qualified(_COURTESY.sub("", key))
    body = _COURTESY.sub("", body)
    start = _LEAD.match(body)
    tail = _READ_END.search(body)
    read = start["read"] in ("读", "念", "朗读") or bool(tail)
    if start["only"] and start["read"]:
        scopes.add("only")
    body = body[start.end():tail.start() if tail else None]
    if not body or {"shape", "print"} <= scopes:
        return ""
    if paired := _printed_pair(body, scopes):
        return paired
    if _DANGEROUS_REMAINDER.search(body):
        return ""
    if not scopes and not (read and re.search(_PRINT, body)):
        return ""
    if scopes and (scene := _scene_detail(body, scopes)):
        return scene
    if (label := _LABEL.fullmatch(body)) and (subject := _subject(label["object"])):
        fields = label["fields"].replace("牌子", "品牌").replace("机型", "型号")
        if re.search("型号|产品代号", fields) and "skip_model" in scopes:
            return ""
        printed = re.search(_PRINT + r"|底下|底部|上面|[印写标][着的了]", body)
        if "shape" in scopes or not (printed or "print" in scopes or read):
            if fields in ("型号", "品牌") and (label["ask"] or start["read"] or re.search("什么|哪个", body)) and scopes:
                return _attribute(subject, "model" if fields == "型号" else "brand", scopes)
            return ""
        if not printed and "print" in scopes:
            subject += next((word for word in ("铭牌", "标牌", "标签") if word in scopes), "标签") + "上"
        fields = fields.replace("型号", "产品代号")
        return f"只读画面中{subject}的{fields}看不清就说明"
    if not scopes:
        return ""
    for kind, phrase in _ATTRIBUTES:
        match = re.fullmatch(rf"(.{{1,23}}?)(?:{phrase})[呢呀啊吗]?", body)
        if not match or not (subject := _subject(match[1])):
            continue
        return _attribute(subject, kind, scopes, body[match.end(1):])
    return ""


_PART = r"(?:卡扣|搭扣|按扣|扣子|扣环|锁扣|卡槽|盖子|拉链|壶嘴|瓶盖|瓶塞|滑盖|盒盖|杯盖|盖板|仓盖|塞子)"
_MECHANISM = re.compile(
    rf"(?:请你?|你|帮我)?(?:看一下|看看|看下)?(?P<part>(?:{_POINT}的?(?:[这那]?[个只块条])?)?"
    rf"(?:杯子|水杯|水壶|瓶子|箱子|盒子|背包|书包|包)?的?{_PART})"
    r"(?P<how>(?:应该|该|需要|要)?(?:怎么|怎样|如何|(?:往|朝|向)哪(?:边|里|个方向)(?:掰|拨|按|拉|推|拧|转|扳)))"
    r"(?:才(?:能|可以)|可以|能)?(?:打开|开启|解开|松开)[呢啊呀吗]?"
    r"(?:(?:从)?(?:图上|画面里|照片里)(?:能否看出|能看出来?|看得出来?)(?:吗|不|么))?"
)
_BACKGROUND = re.compile(r"^(?:表格|报告|文档)(?:那边|那份|那件事)你?(?:继续|接着)做[吧啊着]?[，,。；;]")
_NEW_DIRECTION = re.compile(
    r"(?:好|好了|那好)?(?:我(?:已经|刚刚?)?(?:转过身|转身|换了个方向|转了个方向|把镜头转过来)了?)?"
    r"(?:现在|这会儿)?(?:我|镜头)?正对着的(?:是|是什么)(?:一?个|一?台|一?件|一?种)?"
    r"(?:什么|啥)(?P<type>[\u4e00-\u9fff]{0,6}?)[呢呀啊]?"
)


def unsafe_view_request(text):
    """含访问限制的请求若同时包含操作、个人字段或引语，普通问题通道也不能抹掉这些限制。"""
    if not isinstance(text, str) or not 3 <= len(text) <= 160:
        return False
    key = visual_key(text)
    if not _LIMITED.search(key):
        return False
    if _WRONG_SOURCE.search(text) or _WRONG_SOURCE.search(key) or incomplete_transcript(text):
        return True
    body, _ = _qualified(key)
    return bool(_EXTRA_ACTION.search(body))


def view_only_question(text):
    """只消费一条完整的人声请求，固定语法之外的成分一律不得通过该例外路径。"""
    if (incomplete_transcript(text) or not 3 <= len(text) <= 96 or text.rstrip().endswith(("，", ",", "、", "；", ";"))
            or _WRONG_SOURCE.search(text)):
        return ""
    key = visual_key(text)
    if not re.fullmatch(r"[a-z0-9一-鿿]{3,80}", key) or _WRONG_SOURCE.search(key):
        return ""
    if _IDENTITY.fullmatch(key):
        return PRINTED_IDENTITY
    if "打开" in key or re.search(r"开启|解开|松开", key):
        # 只认可明确要求后台照旧的独立旁语。它不构成后台继续、暂停、取消的授权。
        part = visual_key(_BACKGROUND.sub("", text))
        if (match := _MECHANISM.fullmatch(part)) and (re.search(_POINT, part) or "哪" in match["how"]):
            return f"从画面看{match['part']}{match['how']}才能开启看不清结构就说明"
        return ""
    if match := _NEW_DIRECTION.fullmatch(key):
        noun = match["type"] or "物品"
        if not _VERB.search(noun) and not _DANGEROUS_REMAINDER.search(noun):
            return f"当前画面正对着的是什么{noun}"
    answer = _limited(key)
    return answer if re.fullmatch(r"[a-z0-9一-鿿]{2,64}", answer) else ""
