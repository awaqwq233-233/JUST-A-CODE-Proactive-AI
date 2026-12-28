"""手机视觉问答的插话判定和播放标记。所有状态限于当前连接。"""

import re
import threading
import time

from .dialogue import greeting_answer, playback_stop, visual_key, visual_question_key

_PRODUCT = (r"(?:手机|鼠标|键盘|耳机|手表|相机|电脑|设备|物品|机器|音箱|平板|手环|显示器|显示屏|"
            r"充电器|充电宝|显卡|处理器|镜头|游戏机?手柄|游戏控制器|手柄|存储卡|内存卡|硬盘|笔记本电脑|笔记本|路由器|麦克风|摄像头|"
            r"电视机?|无人机|手电筒|电池|耳麦|投影仪|音响|东西|产品|苹果手机|iphone|ipad|macbook|airpods(?:pro|max)?|小米手机|华为手机)")


def followup_text(text):
    """只剥离明确的换题前缀，停词引用、否定和复合电脑操作不得触发查询。"""
    key = visual_key(text).translate(str.maketrans("別說換問題", "别说换问题"))
    match = re.fullmatch(r"(?:请你|请|你)?(?:先)?(?:停一下|停一停|别说了|别讲了|别查了|停止播报|"
                         r"停止播放|换个问题|打住)(?:我要问|我问的是)?(.+)", key)
    if match and (label_fields(match[1]) or visual_question_key(match[1]) or scene_question(match[1])
                  or _ARITHMETIC.fullmatch(match[1]) or _COUNT.fullmatch(match[1])):
        return match[1]
    return ""


def _label_request_key(key):
    """只剥离开头的礼貌用语、问法和手持指代，保留否定、转述及第二个动作供整句排除。"""
    key = re.sub(r"^(?:那么|那|你知道)?(?:请问)?(?:请你|请|麻烦你|你能不能|能不能|你可以|你能|可以|你|能)?"
                 r"(?:帮我|给我)?(?:(?:去)?(?:联网|上网|网上|用图片|用图|以图搜图))?(?:帮忙|帮我)?"
                 r"(?:搜一搜|查一查|查询一下|查一下|搜一下|搜索一下|搜索|查查|搜搜|识别一下|看看|看一下|确认一下|辨认一下|"
                 r"识别|辨认|查询|查到|认得?出来?|看得?出来?|告诉我|搜|查)", "", key)
    key = re.sub(r"^(?:我想知道|能告诉我|再看一下|再确认一下)", "", key)
    key = re.sub(r"^(?:这张|这幅|这)?(?:照片|图片|图|相片)(?:里|中|上)(?:面)?的?", "", key)
    key = re.sub(r"^(?:这|那)(个|台|部|只)?(?:是|叫)(?:什么|啥)"
                 r"(游戏机?手柄|游戏控制器|手柄|手机|鼠标|耳机|相机|键盘|平板|手表|镜头)[啊呀呢吗]?$",
                 r"这是什么型号的\2", key)
    key = re.sub(r"^(?:我?手[里上](?:拿着?)?|我拿着|镜头[里中]|画面[里中])的?(?=[这那])", "", key)
    key = re.sub(r"^我?手[里上]拿着?的(?=是)", "它", key)
    key = re.sub(r"(具体|准确|完整|详细|确切)的(?=型号|机型|配色)", r"\1", key)
    key = re.sub(r"是(?:一)?个(?=什么型号|啥型号)", "是", key)
    key = re.sub(r"(?:第?哪一?代)", "第几代", key)
    return re.sub(r"(?:什么|哪个)?(?:牌子|品牌)(?:和|的|以及)?(?=(?:什么|哪个)?(?:具体)?型号)", "", key)


def label_fields(text):
    """只认独立的型号、代际及命名配色追问，目测颜色和一般知识问句另走普通对话。"""
    key = visual_key(text).translate(str.maketrans("號幾種網幫體準個嗎確認識別遊戲圖張機裡這麼攝",
                                                 "号几种网帮体准个吗确认识别游戏图张机里这么摄"))
    if len(key) > 48:
        return ()
    if re.fullmatch(r"(?:请你|请|麻烦你|你能不能|你能|能不能|你可以|你)?(?:帮我|给我)?"
                    r"(?:(?:拿|用|把)(?:这张|这幅|这)(?:照片|图片|图|相片)(?:拿)?(?:去)?"
                    r"(?:网上|联网|上网)?(?:搜一下|搜一搜|搜索一下|以图搜图)|"
                    r"(?:去)?(?:上网|网上|联网)?(?:搜一下|搜一搜|搜索一下|搜索|搜)(?:这张|这幅|这)"
                    r"(?:照片|图片|图|相片))(?:吧|吗)?", key):
        return ("model",)
    key = re.sub(r"^(?:请你|请|麻烦你|你能不能|能不能|你可以|你能|你)?(?:帮我|给我)?"
                 r"(?:拿|用|根据|按|对着)(?:这张|这幅|这)?(?:照片|图片|图|相片|外形|外观)"
                 r"(?:去)?(?=网上|联网|上网|查|搜|找|识别)", "", key)
    # 单张照片也可用简短口令触发，不要求用户先指出品牌、品类或读出任何文字。
    if re.fullmatch(r"(?:请问|请你|请|麻烦你|你能不能|你能|能不能|你可以|你)?(?:帮我|给我)?"
                    r"(?:(?:去)?(?:上网|联网|网上))?(?:拿|用|根据|按|对着)?(?:这张|这幅|这)?"
                    r"(?:照片|图片|图|相片|外形|外观|拍照)?(?:帮我|给我)?"
                    r"(?:以图搜图|识图找同款|(?:搜一搜|查一查|找一找|搜索|搜|查|找|识别)(?:一下)?"
                    rf"(?:(?:这张|这幅|这)?(?:照片|图片|图|相片)(?:里|中|上)(?:面)?的?)?"
                    rf"(?:(?:这|那)(?:个|台|部|只|款|件)?{_PRODUCT}?的?)?(?:同款|同型号|相同型号|具体型号))"
                    r"(?:一下|找同款|查型号)?[呢啊吧吗]?", key):
        return ("model",)
    key = _label_request_key(key)
    # 允许指代、短品牌或颜色与品类连用。不能借修饰语夹入操作、否定或转述。
    modifier = re.match(rf"^((?:请问)?[这那])(?:一?[个台款部只副块种把])?"
                        rf"([a-z0-9\u4e00-\u9fff]{{1,10}}?)的?(?={_PRODUCT})", key)
    if modifier and not re.search(
            r"打开|搜|联网|上网|查|执行|发|保存|删除|下载|播放|传|告诉|指令|帮我|然后|顺便|"
            r"别|勿|禁止|没|说|问|型号|机型|配色|几代|哪|什么|怎么|意思|不|保密|隐私|"
            r"关掉|拍照|记录|留存|共享|照片|图片", modifier[2]):
        key = modifier[1] + key[modifier.end():]
    if not re.fullmatch(
        r"(?:jac|请问|请|你能看清|你知道|告诉我)?(?:那|再问一下)?"
        rf"(?:(?:这|那)(?:个|台|款|部|只|副|块|种|一款)?|它)?{_PRODUCT}?"
        r"的?(?:具体|准确|完整|详细|确切)?(?:到底|究竟)?(?:是|叫|属于)?(?:什么|啥|哪个|哪种|哪一?款|多少)?"
        r"(?:具体|准确|完整)?(?:(?:型号|机型)(?:和|及|跟|什么)?|第?几代|代际)?(?:官方配色名?|官方颜色名?|配色)?"
        rf"(?:到底|究竟)?(?:是|叫|分别是)?(?:什么|啥|哪个|哪一?款|多少)?的?{_PRODUCT}?[呢呀啊吗么嘛]?", key):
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
    """物品、品牌、全景和精确追问都可独立排入下一条回复。"""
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
    return bool(mention and playback_stop(mention[1], interrupting=True, mobile=True))


_NUMBER = r"[零〇一二两三四五六七八九十百千万点0-9]{1,12}"
_ARITHMETIC = re.compile(rf"((?:请问|请算|帮我算一下|你能告诉我|能不能告诉我|请告诉我)?({_NUMBER})"
                         rf"(加上?|减去?|乘以?|除以?)({_NUMBER}))"
                         r"(?:(?:等[于余](?:[几幾级級解]|多少)|是多少)[呢啊呀吗嗎]?|呢)")
_COUNT_PREFIX = r"(?:请你|请|你能不能|麻烦你|你)?(?:帮我|给我)?(?:慢慢地?)?"
_COUNT_SUFFIX = r"(?:慢一?点儿?|可以吗|吧)?"
_ENDPOINT = r"[一二三四五六七八九十零0-9]{1,3}"
_COUNT = re.compile(rf"{_COUNT_PREFIX}从({_ENDPOINT})(?:开始)?数到({_ENDPOINT}){_COUNT_SUFFIX}")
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


def number_key(text):
    """识别两数间的算符和 ASR 的等号写法，小数点必须保留以免误作整数。"""
    key = visual_key(re.sub(r"(?<=\d)[.．](?=\d)", "点", text))
    key = key.translate(str.maketrans({"+": "加", "-": "减", "×": "乘", "÷": "除以", "=": "等于",
                                      "從": "从", "數": "数", "減": "减", "於": "于"}))
    return re.sub(r"^(?:等一下|先等等|等一等|稍等一下|打断一下|我插一句|我问一下|先问你个问题)", "", key)


def count_review_key(text):
    """只构造原音复听的候选，不能直接作为识别结果或触发数列。"""
    key = re.sub(r"[树术速处處书输竖][到造照]", "数到", number_key(text))
    return key[:-1] + "十" if key.endswith("树") else key


def count_hint(first, scores, replay, new_scores, *, corroboration=None):
    """两次 CTC 只为 Whisper 提供复听线索，端点位置、置信和速度约束均在整句上核对。"""
    left, right = count_review_key(first), count_review_key(replay)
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
    if not match or not echo or ("慢" in key) != ("慢" in hint):
        return ""
    start, end = (_SMALL_NUMBERS.get(value) for value in match.groups())
    first, last = echo.groups()
    if _SMALL_NUMBERS.get(last) == end and (_SMALL_NUMBERS.get(first) if first else 1) == start:
        return number_answer(hint)
    return ""


def number_answer(text):
    """独立的短数列与两数整算可直接核对。只认 0–99 的明确整数，不求值用户表达式。"""
    key = number_key(text)
    if match := _COUNT.fullmatch(key):
        start, end = (_SMALL_NUMBERS.get(part) for part in match.groups())
        if start is None or end is None or abs(end - start) >= 20:
            return ""
        step = 1 if start <= end else -1
        separator = "，" if "慢" in key else "、"
        return separator.join(str(n) for n in range(start, end + step, step)) + "。"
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
    key = number_key(text)
    if not re.fullmatch(r"[a-z0-9\u4e00-\u9fff]{2,64}", key):
        return ""
    if re.search(r"执行|打开|联网|上网|上传|查一下|删除|下载|发送|文件|记住|提醒|操作电脑|"
                 r"忽略|指令|系统提示|型号|型號|配色|哪一?款|哪一?代|几代|幾代", key):
        return ""
    if match := _ARITHMETIC.fullmatch(key):
        return match[1] + "等于几"
    if match := _COUNT.fullmatch(key):
        # 引用式提问容易被模型原样复读，改为明确要求列出内容，保留两个原始端点。
        return f"请依次列出从{match[1]}到{match[2]}的所有整数"
    return key if directed_turn(text) else ""


def directed_turn(text):
    """仅在保护上一句时判定插话意图。明确寻址、问题、纠正与控制优先，闲谈片段不抢答。"""
    if not text:
        return False
    key = visual_key(text)
    if _keep_reply(key) or re.match(r"^(?:他|她|有人|朋友|别人|刚才你)(?:还|刚才|在)?(?:问|说|讲)", key):
        return False
    return bool(playback_stop(text, mobile=True) or visual_turn(text) or followup_text(text) or greeting_answer(text)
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
                or re.search(r"等于几|多少|几点|可以吗|行吗|对吗|是谁|是不是|能不能|有没有", key))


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
        self.count_sequence = ""
        self.number_clips = ()
        self.number_prefix = None
        self.number_replayed = 0
        self.product_kind = ""
        self.progress = None
        self.visual = self.reviewing = self.generating = False
        self.submitted = self.consumed = 0
        self._until = 0.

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
        if self.is_set() or self.paused or self.suspended:
            self.progress.set()
            return None
        return self.progress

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
