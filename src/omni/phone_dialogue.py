"""手机视觉问答的插话判定。保留可恢复的声音，所有状态限于当前连接。"""

import re
import threading
import time

from .dialogue import greeting_answer, playback_stop, visual_key, visual_question_key


def label_fields(text):
    """只认独立的型号、代际及命名配色追问，目测颜色和一般知识问句另走普通对话。"""
    key = visual_key(text).translate(str.maketrans("號幾", "号几"))
    if not re.fullmatch(
        r"(?:jac|请问|请|帮我看看|看一下|你能看清|告诉我)?(?:那|再问一下)?"
        r"(?:(?:这|那)(?:个|台|款|部|只)?|它)?(?:手机|鼠标|键盘|耳机|手表|相机|电脑|设备|物品|机器|iphone)?"
        r"的?(?:具体|准确|完整)?(?:是|叫)?(?:什么|哪个|哪种|多少)?(?:具体|准确|完整)?"
        r"(?:型号(?:和|及|跟|什么)?|第?几代|代际)?(?:官方配色名?|官方颜色名?|配色)?"
        r"(?:是|叫|分别是)?(?:什么|哪个|多少)?(?:的)?(?:手机|鼠标|键盘|耳机|手表|相机|电脑)?[呢呀啊吗么]?", key):
        return ()
    fields = []
    if re.search("型号|几代|代际", key):
        fields.append("model")
    if re.search("配色|官方颜色", key):
        fields.append("finish")
    return tuple(fields)


def scene_question(text):
    """匹配明确的全景描述请求，不截取附带桌面操作的复合指令。"""
    return bool(re.fullmatch(r"(?:请你|请|帮我)?(?:描述|说说|介绍)(?:一下)?(?:整个|当前|现在的|眼前的)?"
                             r"(?:画面|场景|环境|全景)", visual_key(text)))


def visual_turn(text):
    """物品、品牌、全景和精确追问均可独立打断上一句视觉回答。"""
    return bool(visual_question_key(text) or scene_question(text) or label_fields(text))


def _keep_reply(key):
    """整句要求继续或只是在转述、讨论停词时，避免被“请你”“怎么”等泛问句规则抢走旧答。"""
    key = key.translate(str.maketrans("別說詞讀繼續問來過講", "别说词读继续问来过讲"))
    # 短引语本身可能听错。仅按明确的第三人称转述结构排除，保留直接向助手发问的句式。
    if re.fullmatch(r'(?:他|她|有人)问(?:你|我)?是不是(?:说|喊)(?:了|过)[“「"]?[\u4e00-\u9fffa-z0-9]{1,12}[”」"]?', key):
        return True
    if not re.search(r"停|[听聽]一下|别说了", key):
        return False
    if re.fullmatch(r"(?:请你|麻烦你|请|你)?(?:别|不要|不用|不必)停(?:一下|下来|止(?:播报)?)?"
                    r"(?:继续(?:说|讲|播报))?[啊呀吧]?", key):
        return True
    # 明说“这个词”或“这几个字”时允许短问句末字错听。没有引语标记仍只认读写和释义。
    mention = re.fullmatch(r'[“「"]?(.{1,12}?)[”」"]?(?:这(?:个词|[几两二三四五六2-6]?个字)'
                           r'(?:怎么|如何|是?什么)[\u4e00-\u9fff]{1,3}|怎么(?:写|读|念)|是什么意思)[啊呀呢]?', key)
    return bool(mention and playback_stop(mention[1], interrupting=True))


def directed_turn(text):
    """仅在保护上一句时判定插话意图。明确寻址、问题、纠正与控制优先，闲谈片段不抢答。"""
    if not text:
        return False
    key = visual_key(text)
    if _keep_reply(key):
        return False
    return bool(playback_stop(text) or visual_turn(text) or greeting_answer(text)
                or re.match(r"^(?:jac|贾维斯|助手|请你|请问|帮我看看|麻烦你|换个问题)", key)
                or re.fullmatch(r"(?:请|你)?(?:等一下|等等|不要说了|换一个|说错了|不对|先别说|"
                                r"再说一遍|重说一遍|继续(?:讲|说)?|慢一点|快一点|(?:再)?(?:讲|说|描述)?"
                                r"(?:详细|具体|慢|快)(?:一)?点儿?)", key)
                or re.fullmatch(r"(?:那|这个|那个|它|这|那这)?(?:是什么|为什么|什么牌子|什么颜色|"
                                r"什么型号|多少钱|哪个|哪一个|怎么用|还有呢|然后呢|呢)[啊呀呢]?", key)
                or re.search(r"(?:你|它|这|画面|物品|颜色|牌子|品牌|型号|镜头).*(?:吗|呢|什么|哪|怎么|多少|几)", key)
                or re.match(r"(?:为什么|怎么|如何|什么|哪[个里种]|请说|请讲|请算|告诉我|帮我算)", key)
                or re.search(r"多少|几点|可以吗|行吗|对吗|是谁|是不是|能不能|有没有", key))


def preparing_visual(guard):
    """只有已分配暂停标志的本地视觉答复能利用插话判定时间提前准备，声卡保持静音。"""
    return isinstance(guard, PhoneGuard) and guard.visual and guard.paused and not guard.is_set()


class PhoneGuard(threading.Event):
    """可撤销且可暂停的手机播放。入队与交付各有唯一写线程，声卡回调只读暂停标志。"""

    def __init__(self):
        """一次回答独立持有状态。未进入保护的普通回应仍按原规则立即撤销。"""
        super().__init__()
        self.paused = False
        self.visual = False
        self.submitted = self.consumed = 0
        self._until = 0.

    def protect(self):
        """在等待本地请求、合成和整句入队期间也允许识别偶发旁白。"""
        self.visual = True
        self._until = time.monotonic() + 15.

    def recoverable(self):
        """已交付的声音不能恢复。尚无声音时只在有限的本地等待窗口内保留。"""
        return not self.is_set() and (self.submitted > self.consumed if self.submitted else
                                      time.monotonic() < self._until)
