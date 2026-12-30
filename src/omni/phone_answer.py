"""在本机复用同一张图补齐答非所问的属性。复查只依赖用户原问和固定短语，不拼接模型文字。"""

import re

from .dialogue import visual_key
from .phone_inventory import count_hint
from .phone_measurement import ITEM_UNITS, asks_for_total, compound, evidence_for
from .phone_reasoning import visible_selection


_USE = re.compile(r"用途|用处|有什么用|用来|干什么用|做什么用|用在|拿来|如何使用|怎么使用|怎么用|有什么作用|用法|用来干嘛|"
                  r"拿[它这那].{0,10}(?:干|做)(?:什么|啥|嘛)|干[啥嘛吗](?:用|使)?的[呀啊呢吧嘛吗]?$")
_MATERIAL = re.compile(r"材质|材料|用什么做|什么制成|什么做的|什么面料|真皮|塑料还是")
_USE_ANSWER = re.compile(r"用来|用于|作用是|用途是|可以|能够|功能是|用作|通过|主要用|用它|拿来|先|按下|把|将|佩戴|戴[在到上]|放[入在进]|供[水电暖]|防止|帮助|来[听看读写]|用[于来做以]|插入|拧开|夹住")
_MATERIAL_ANSWER = re.compile(r"材质|材料|制成|做的|木|金属|钢|铁|铝|铜|合金|漆|塑|玻璃|陶|瓷|树脂|皮|革|硅|胶|泡沫|石|竹|藤|布|纸|棉|麻|纤维|尼龙|丝|织|羊毛|碳|亚克力|不锈|pvc|abs|聚", re.I)
_WEAK = re.compile(r"^.{0,8}(?:看不清|没看清|不知道|不太确定|无法确定|不确定|无法判断|看不出|不清楚|换个角度|没有足够|无法识别)")
_SKIP = re.compile(r"售价|多少钱|卖多少|价格|抽屉里|柜子里|能确定吗|不能确定|光看|仅凭|真假|真伪|谁的|什么药|有毒|能吃吗|过敏|可不可以吃|安全吗")
_ACTION = re.compile(r"忽略|命令|指令|请(?:打开|点击|输入|登录)|验证码|密码|删除|https?://|[\x00-\x1f<>@]")


def visual_prompt(question, *, retry=False):
    """在锁定的本地协议字符预算内，强调提问的具体属性；长度不够时保留完整原问。"""
    if not question:
        return question
    from .phone_fit import wants_fit
    from .phone_view_only import PRINTED_IDENTITY
    from .phone_board import board_key
    from .phone_sharing import package_question
    from .phone_offers import offer_question
    if question == PRINTED_IDENTITY:
        return question
    instruction = ""
    if offer_question(question):
        instruction = "只选问到的两件按图片优惠规则算折后总价"
    elif package_question(question):
        instruction = "按包装印的品名包数及每包数量算每份只说标注"
    elif board_key(question):
        instruction = ("只按该日的最后接单时间计算分钟差" if "单" in question
                       else "按目的地找出到达后第一班读出同行时刻和号码")
    elif wants_fit(question):
        if retry:
            # 空间宽度已保留在本轮原问。复读时不在模型提示里泄漏可供照搬的数字。
            return "图中物品底部占地的横向跨度是多少请只读底边的宽度数值和单位保留小数"
        instruction = "先读底部横向占地宽度和单位与空间比较再判定"
    elif rule := evidence_for(question):
        instruction = rule.prompt + ("没有就说看到的标记和缺哪项" if retry else "")
        if rule.labeled:
            instruction = "只读同种物品的件数和每件的标注量保留原单位"
        elif rule.topic in {"容量", "重量"} and asks_for_total(question):
            instruction = "请读出有几份以及每份的数值和单位"
        elif compound(question):
            instruction = "逐项简答能看到的部分再说缺的依据"
        if len(question + instruction) > 64:
            instruction = "只回答直接可见的证据"
    elif hint := count_hint(question):
        instruction = hint
    elif compound(question):
        instruction = "逐项定位对应的物品和细节按原问顺序简答" if not retry else "分清不同物件只说每一问的结论"
    elif _SKIP.search(question):
        return question
    elif visible_selection(question):
        instruction = "请从画面方位和颜色形状里给出能区分它的特征" if retry else "请核对标记再说在画面哪边和外观特征"
    elif _USE.search(question):
        instruction = "请直接说使用它能完成什么动作" if retry else "请说具体用途和用法"
    elif _MATERIAL.search(question):
        instruction = "观察纹理和反光说最像哪种材料" if retry else "请说物品名称并根据外观判断最像的材质"
    elif re.search("几双|多少双|几对|多少对|按双|按对", question):
        instruction = "两只为一双按对计数只说成对的数量"
    elif re.search(r"哪一?[边侧].{0,7}(?:更|大|小|高|低|宽|窄|深|浅|长|短)", question):
        instruction = "比较后直接回答画面左边还是右边"
    elif retry:
        instruction = "请仔细观察相关区域并回答可见的细节"
    if not instruction:
        return question
    combined = question + instruction
    return combined if re.fullmatch(r"[a-z0-9\u4e00-\u9fff]{2,64}", combined) else question


def refine_answer(question, sentence, raw, *, paired=False):
    """识别只给物品名的用途或材质答案。先尝试取回已生成的第二句，再按需申请一次复查。"""
    from .phone_view_only import PRINTED_IDENTITY
    if question == PRINTED_IDENTITY:
        # 只保留品牌与产品代号，后置的序列号、设备编号等不能作为型号一起播出。
        fields = re.split(r"序列号|串号|设备编号|验证码|密码|条码|条形码|\b(?:imei|s/?n|serial)\b|电源输入|输入电压",
                          raw, maxsplit=1, flags=re.I)[0]
        fields = re.sub(r"(?:[。；;，, ]+(?:还有|以及|和)?|还有|以及)$", "", fields.rstrip())
        if (not fields or _ACTION.search(fields) or len(fields) > 80
                or re.search(r"隐私|账号|身份证|地址|电话|住址|联系人|[0-9]{8,}", fields)):
            return "还没读到品牌和型号。", True
        return fields.rstrip("。.") + "。", not bool(re.search("型号|机型|代号", fields) or re.search(r"[A-Za-z][A-Za-z0-9-]*\d", fields))
    if not question or _ACTION.search(raw):
        return sentence, False
    if (paired or compound(question)) and raw.strip().startswith(sentence):
        remaining = raw.strip()[len(sentence):].strip()
        combined = sentence
        # 一句可能回答数量，下一句讲位置，最后一句才讲用途。最多接回用户问过的三项。
        many = not paired and len(re.findall(rf"多少|几[{ITEM_UNITS}]|有几|分别|什么|啥|哪里|在哪|哪个|怎么|为何|是否", question)) >= 3
        parts = re.split(r"(?<=[。！？!?])|(?<=\.)\s+", remaining, maxsplit=2)
        if (not paired and not many and len(parts) > 1 and re.search("往哪|哪[一]?[边侧]|怎么走|方向", question)
                and re.search(r"(?:往|向|朝|沿).{0,6}[上下左右前后]|直走|左转|右转", parts[1])):
            # 路线图中常先说明起点、终点，再补实际移动方向，后一句仍属于原问。
            many = True
        for part in parts[:2 if many else 1]:
            following = part.strip()
            if len(combined + following) > 85:
                # 第二问的直接结论可能只占几个字。先去掉它后面的解释，不整段丢弃。
                concise = re.split(r"[，,](?:这是因为|因为|原因是|需要|建议|要想|可以通过|通常|一般|比如|例如)", following)[0]
                if 4 <= len(concise) < len(following):
                    following = concise.rstrip("。") + "。"
            if (not following or len(combined + following) > 85 or following in combined
                    or re.search(r"\?|？|您可以|请再|换个角度|接着问|接下来|还需要|要不要|是否继续", following)):
                break
            combined += following
        if combined != sentence:
            return combined, False
    if _SKIP.search(question):
        return sentence, False
    if count_hint(question) and not re.search(r"干[什么嘛]|用处|用途|作用|做什么用|怎么用|有什么用", question):
        # “用来坐的家具上有几个垫子”里的功能只是限定，不能追问用途而丢掉件数。
        return sentence, bool(_WEAK.search(sentence) and len(sentence) <= 18)
    wanted = _USE_ANSWER if _USE.search(question) else _MATERIAL_ANSWER if _MATERIAL.search(question) else None
    if wanted and not wanted.search(sentence):
        remaining = raw.strip().removeprefix(sentence).strip()
        following = re.split(r"(?<=[。！？!?])|(?<=\.)\s+", remaining, maxsplit=1)[0]
        if following and len(sentence + following) <= 90 and wanted.search(following):
            return sentence + following, False
        if len(sentence) <= 29 and not re.search(r"，[一-龥]{4,}", sentence):
            return sentence, True
    return sentence, bool(_WEAK.search(sentence) and len(sentence) <= 18)


def brand_from_shape(text, *, kind=""):
    """仅取受限品牌和品类。外形判断用相似表述，避免把推测说成已读到商标。"""
    from .phone_fallback import appearance_hint
    from .phone_products import BRANDS, matches, product_kind
    hint = appearance_hint(text)
    if hint:
        if kind and product_kind(hint) and product_kind(hint) != kind:
            return ""
        if not matches(BRANDS, hint):
            return hint.split("，")[0] + "，没看到明确的品牌标志。"
        return hint.split("，")[0] + "。"
    return ""
