"""本机已确认的口语问答。由模型决定答几句，客户端只检查这轮是否交付了完整可读的答复。"""

from __future__ import annotations

import re

from .dialogue import visual_key


_AGREE = r"(?:好[的呀啊嘞吧]?|行|没问题[的啊]?|当然(?:可以)?|可以|明白了?|嗯|那好)?"
_ACK = re.compile(
    _AGREE +
    r"(?:(?:那|就|接下来)?(?:我|让我们?|咱们)(?:现在|这就|马上|接下来|可以|来|先|就|一起|给你|为你|帮你|跟你|向你){0,4}"
    r"(?:解释|说|说说|讲解|讲|讲讲|编|写|举|详细介绍|介绍|分析|比较|对比|回答|推荐|整理|说明|聊聊|告诉你)"
    r"(?:一下|一讲|一说|一说看|一次|清楚)?"
    r"(?:这个(?:问题|原理|现象)|(?:[一二两三四五几]?个)?(?:小?故事|笑话|例子))?(?:吧|呀|啦|了)?)?"
)
_PROMISE = re.compile(
    _AGREE + r"我(?:来|这就|马上|接下来|给你|帮你|为你){1,3}"
    r"(?:解释|讲解|讲|介绍|分析|比较|对比|整理|说明|说说|聊聊)(?:一下)?(?P<topic>[a-z0-9\u4e00-\u9fff]{2,18})"
)
_REQUEST = re.compile(r"讲|说说|解释|介绍|详细|原因|区别|为什|怎么|如何|推荐|例子|举例|故事|笑话|比较|步骤|分别|还有|然后|再说|建议|了解")
_END = "。！？!?.…」”’》"
_ALLOWED = re.compile(r"[a-z0-9\u4e00-\u9fff]{1,64}")


def eligible(question, guard):
    """只处理当前普通短问。禁止把视觉复核、读牌、手动按钮或受限任务改成自由问答。"""
    return bool(isinstance(question, str) and _ALLOWED.fullmatch(question)
                and not guard.manual and not guard.view_question and guard.work_plan is None
                and guard.topic == "reply" and not guard.brand_requested and not guard.product_question)


def wants_explanation(text):
    """只辅助判断一句应承是否遗漏了用户要听的内容，不决定能否接话或调用工具。"""
    return bool(_REQUEST.search(text))


def complete_answer(text, question):
    """去掉整句复述和空泛开场。保留完整说明，过长或明显截断的结果交由本轮重试。"""
    if not isinstance(text, str) or len(text) > 240 or re.search(r"[<>\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", text):
        return ""
    line = re.sub(r"\s*[\n\r]+\s*", "。", text.strip().replace("\t", " "))
    line = re.sub(r"([。！？!?])。+", r"\1", line)
    for _ in range(2):
        prefix = re.match(r"^.+?(?:[。！？!?]|$)", line)
        if not prefix:
            return ""
        key = visual_key(prefix[0])
        # 只过滤“我来解释 + 原题中的主题”。新增的事实、建议和个人观点必须原样保留。
        promise = _PROMISE.fullmatch(key)
        preface = _ACK.fullmatch(key) or (promise and promise["topic"] in question)
        if key != question and not (wants_explanation(question) and preface):
            break
        line = line[prefix.end():].strip()
    if (not line or not visual_key(line) or len(line) > 112 or line.endswith(("，", ",", "：", ":", "、", "；", ";"))
            or len(line) > 72 and line[-1] not in _END):
        return ""
    return line
