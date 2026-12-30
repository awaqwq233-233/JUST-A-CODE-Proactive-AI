"""手机会话内的插话与续播。只保存尚未消费的工作，不持久化原话或声音。"""

import re
import time

from .dialogue import defer_playback, incomplete_transcript, request_body, spoken_clauses, spoken_end, visual_key
from .phone_dialogue import PhoneGuard, number_answer, split_number

# 极短尾音留给声卡播完，不为不足一个短词的残句追问是否继续。
MIN_TAIL = 6000
RESUME_WINDOW = 45.
MAX_HOLD = 180.
RESUME_CUES = {
    "count": "要从刚才停下的地方继续数吗？",
    "search": "要继续查刚才的型号吗？",
    "reply": "要接着刚才的内容继续说吗？",
}
_COUNT_CHARS = str.maketrans("繼續從數著剛斷暫兩两〇開", "继续从数着刚断暂二二零开")
_ENDPOINT = r"[零一二三四五六七八九十0-9]{1,3}"
_PAST = r"(?:刚才|刚刚|之前|先前|前面|上面|原先|原来|方才)"
_VERB = r"(?:数数?|报数(?:字)?|说|讲|念|读|播报|播放|播)"
_TOPIC = r"(?:数列|数字|数数?|任务|工作|话题|问题|故事|讲解|内容|回答|查询|搜索|播放|播报|那段|结果)"
_CONTINUE = r"(?:继续|接着|接下去|接上|续上|恢复)"
_PAUSE_AT = r"(?:(?:被我)?(?:打断|打住|停住|暂停|停下来?|停在|中断|断掉|断开|停|断))"
_BREAK = (rf"(?:(?:从?你?{_PAST}你?(?:{_PAUSE_AT}|{_VERB}到)?|从你?{_PAUSE_AT})"
          rf"的?(?:那个)?(?:地方|位置|那儿|那里|那段)|从?{_PAST}?的?断点(?:那儿|那里)?)(?:开始|起)?")
_AFTER = rf"从{_PAST}的?(?:[那这]一?[个段句])?(?:数[字列]?|话|句子|内容)的?(?:后面|后边|下一句)"
_OLD_PART = (rf"(?:你?{_PAST}你?(?:还?没{_VERB}完|{_VERB}到|未完成|没完成|被我打断|中断|暂停|停下)?"
             rf"的?(?:[这那]一?[个段件项])?(?:{_TOPIC}|型号|同款)?|(?:上|前)一?[个段件项]{_TOPIC})")
_REST = rf"(?:(?:剩下|余下|后面|还?没{_VERB}完)(?:的?[这那][些个段]?|的)(?:{_TOPIC}|部分)?)"
_NO_RESTART = re.compile(
    r"(?:前面|之前|已经(?:说|数|讲|念|读)过)的?(?:不用|不要|别)(?:再)?(?:重复|重讲|重读|重数|重说)了?|"
    r"(?:不用|不要|别)再?从头(?:开始|算|数|说|讲|念|读)了?"
)
_YES = r"(?:没问题|当然可以|可以的?|好[的啊呀吧哇嘞]?|行[啊呀吧]?|嗯嗯?|要的?|需要的?|是的|对[的啊]?)"
_ACK = re.compile(r"^(?:好[的啊呀吧]?|行[啊吧]?|知道了|明白了)(?:那就?|那么)?")
_LEAD = re.compile(rf"^(?:好啦|当然听|(?:要|需要)的?[啊呀]|{_YES}|还是|那就|那么|那|就|接下来|当然|知道了|明白了){{0,3}}")
_END = r"(?:就行|就好|一下)?(?:吧|啊|呀|呗|了|啦)?(?:谢谢你?)?"

# 声明了新数字的请求必须先核对起终点。省略数字时只允许承接原话题及断点。
_RESUME_COUNT = re.compile(
    rf"(?:{_CONTINUE}(?:{_BREAK}|从(?P<start>{_ENDPOINT})(?:开始)?)?|{_BREAK}{_CONTINUE})"
    rf"(?P<direction>往下|往上|往回|倒)?数到(?P<end>{_ENDPOINT}){_END}"
)
_RESUME_ACTION = (rf"(?:(?:往[下后]|接着|继续)?(?:{_VERB}|查|讲述|来|说话)"
                  rf"(?:下去|完{_REST}?|{_REST}|查(?:到|出来)的(?:结果|内容))?|往下)")
_RESUME = re.compile(
    rf"(?:再)?(?:(?:继续){{2,3}}|"
    rf"{_CONTINUE}(?:完成)?(?:{_BREAK}|{_OLD_PART}|{_TOPIC}|{_REST})?(?:{_RESUME_ACTION})?|"
    rf"{_CONTINUE}(?:{_VERB}|查|搜)完?{_OLD_PART}|"
    rf"(?:回到|照|按|把)?(?:{_BREAK}|{_AFTER}|{_OLD_PART}|{_REST})(?:请你?|你)?{_CONTINUE}(?:{_RESUME_ACTION})?|"
    rf"{_BREAK}{_RESUME_ACTION}|"
    rf"{_CONTINUE}把(?:{_REST}|{_OLD_PART}|它)(?:接着|继续)?{_VERB}完){_END}"
)
_DECLINE = re.compile(
    r"(?:行了|可以了|够[了啦]|算了|不用(?=(?:你|请你?)先?别))?(?:这次|这回|还是|那就?)?(?:请你?|你)?就?先?"
    rf"(?:(?:算了|取消|不用|不必|不要|别|不需要|先不)再?(?:{_CONTINUE}|往下)?|"
    rf"(?:不想|没必要|不)再?(?:{_CONTINUE}|往下))"
    rf"(?:往下)?(?:{_VERB}|查|听|{_OLD_PART})?(?:下去)?[了吧啦]?(?:谢谢你?)?"
)
_PROMPT_END = re.compile(
    r"(?:算[了啦]|够[了啦]|不用了?|不要了?|可以了|行了|好[了啦]|不继续|没必要了)?(?:这次|这回|还是)?(?:"
    r"(?:就|先|就先)?(?:算[了啦]|(?<=[先就])这样|停下|到这[儿里]?(?:就好|就行|为止)?|停在这[儿里]?)[吧了]?"
    rf"(?:{_REST}?先?(?:别|不用|不要)再?(?:{_CONTINUE}{_VERB}?|{_VERB})了?)?|"
    rf"{_REST}我?(?:就|先)?(?:不听|不念|不数|(?:别|不用|不要){_VERB})了?|"
    rf"(?:放弃|取消|结束)掉?{_OLD_PART}|我?就?不想?听{_REST}?了|(?:可以|能不能)不继续吗)(?:谢谢你?)?"
)
_PROMPT_RESUME = re.compile(rf"再?(?:往下{_VERB}|把?{_REST}{_VERB}完|{_VERB}完{_REST}|"
                            rf"(?:把|将){_OLD_PART}(?:查|搜)完|我想(?:继续|接着)听你{_VERB}){_END}")

# 指定接回故事、讲解时，宾语既可放在“讲完”前，也可跟在动词后。不能把“另一个故事”当成本段。
_NARRATIVE = rf"(?:(?:{_PAST}的?)?(?:[这那]一?[个段篇])?|上(?:一)?[个段篇])(?:故事|讲解|解释|说明)"
_NARRATE = r"(?:讲述|讲|说|念|读)"
_RESUME_NARRATIVE = re.compile(
    rf"(?:(?:{_BREAK})?{_CONTINUE}(?:往下)?{_NARRATE}完?{_NARRATIVE}|"
    rf"(?:把|将)?{_NARRATIVE}(?:{_CONTINUE}(?:往下)?|往下){_NARRATE}(?:完|下去)?|"
    rf"(?:{_CONTINUE})?(?:把|将)?{_NARRATIVE}{_NARRATE}(?:完|下去)|{_NARRATE}完{_NARRATIVE}){_END}"
)
_END_NARRATIVE = re.compile(
    rf"(?:(?:停止|结束|取消)(?:{_NARRATE})?{_NARRATIVE}|"
    rf"(?:把|将)?{_NARRATIVE}(?:就)?(?:{_NARRATE}到这[里儿]?(?:为止|就行|就好)?|停止|结束|取消)|"
    rf"(?:不必|不用|不要|不需要|别|不)再?{_CONTINUE}?{_NARRATE}{_NARRATIVE})[了吧啦]?(?:谢谢你?)?"
)

# 临时停顿和放弃只用于前台。这里的对象不能是后台任务、查询、文档或任意应用。
_VOICE = r"(?:数数?|报数(?:字)?|说|讲|念|读|朗读|播报|播放|播)"
_SUBJECT = r"(?:数字|数列|数数?|报数|故事|讲解|内容|回答|朗读|播报)"
_SEGMENT = rf"(?:[这那](?:一?[段句个]|些){_SUBJECT}?|{_SUBJECT})"
_PASSAGE = (rf"(?:(?:你?(?:正(?:在)?|{_PAST}){_VOICE}的|{_PAST}我?(?:让|叫|请)你{_VOICE}的){_SEGMENT}?|"
            rf"(?:剩下|余下|后面|后边|还?没{_VOICE}完)的?{_SEGMENT}?|{_PAST}的?{_SEGMENT}|{_SEGMENT})")
_HERE = rf"(?:{_VOICE}到这[儿里]?|停在这[儿里]?)"
_SHORT_PAUSE = r"(?:暂停(?:一?下|一?会儿?)?|(?:歇|休息)(?:一?下|一?会儿?|一歇)|稍停一?下|停一?会儿?)"
_AFTER_PAUSE = (rf"(?:(?:后边|后面|剩下的|我)?(?:待会儿?|稍后|之后|等会儿?|过一会儿?|"
                rf"等我(?:说(?:继续|可以)?|让你|叫你|通知你|准备好|回来)(?:了|以后|之后)?)"
                rf"(?:你|我)?再(?:继续|接着)?(?:{_VOICE}|听|继续|接着)|等我(?:说(?:继续|可以)?|通知你|叫你))")
_PAUSE_ONLY = re.compile(
    rf"(?:把?(?:{_HERE}|{_PASSAGE})先?)?(?:先|暂时)?"
    rf"(?:{_SHORT_PAUSE}(?:{_PASSAGE}|{_VOICE}|{_NARRATE}{_NARRATIVE})?[吧啊啦]?{_AFTER_PAUSE}?|"
    rf"(?:停一?下|停在这[儿里]?|打住){_AFTER_PAUSE})(?:吧|啊)?"
)
_FINISH = (rf"(?:(?:就|直接)?(?:结束|打住|停止|(?:{_VOICE})?到这[儿里]?"
           r"(?:为止|就(?:挺好|可以|好|够|行)))[了啦吧]?)")
_ABANDON_VOICE = re.compile(
    rf"(?:算[啦了]|我?改主意了|够了|可以了)?{_PASSAGE}?(?:我(?=(?:就|都|也)?不(?:想|需要)?再?听)|你)?(?:就|都|也)?"
    rf"(?:不用|不要|不必|不需要|不想|别|不)再?(?:{_CONTINUE}|往[下后])?"
    rf"(?:{_VOICE}|听|{_PASSAGE}|接上|继续|接着)(?:下去)?[了啦吧]?{_FINISH}?"
)


def _decision_key(text):
    """只合并完全相同的重说，保留前后相反的决定、转述和其他操作，供整句语法拒绝。"""
    if incomplete_transcript(text):
        return ""
    parts = spoken_clauses(text)
    if not parts or len(parts) > 8 or sum(map(len, parts)) > 48:
        return ""
    key = parts[0] if len(set(parts)) == 1 else "".join(parts)
    return key.translate(_COUNT_CHARS)


def _matches_voice(topic, key):
    """显式限定了内容时只能操作该类播报，不能用别的数列终止故事或让搜索恢复读数。"""
    return not ("数" in key and topic != "count"
                or re.search("查|搜|型号|同款", key) and topic != "search"
                or re.search("故事|讲解|解释|说明", key) and topic != "reply")


def _resume_body(key):
    """礼貌词和肯定语只修饰后面的明确接续。不能由剥掉的词单独推断用户同意。"""
    return request_body(key[_LEAD.match(key).end():])


def _continues_count(text, sequence):
    """省略起点时沿用原起点核对整段数列。续播仍从音频游标开始，绝不重新生成数字。"""
    # visual_key 会去除标点，不能把“2.0”或“2、0”拼成“20”。
    if split_number(text) or not isinstance(sequence, str):
        return False
    match = _RESUME_COUNT.fullmatch(_resume_body(_decision_key(text)))
    if not match:
        return False
    numbers = sequence.rstrip("。").split("、")
    requested = number_answer(f"从{match['start'] or numbers[0]}数到{match['end']}")
    if not requested or requested != sequence:
        return False
    start, end = int(numbers[0]), int(numbers[-1])
    if match["direction"] in ("倒", "往回"):
        return start > end
    return match["direction"] != "往上" or start < end


def control_hint(text):
    """近音只标明值得复听的控制类型。不得绕过断点、极性和完整转写检查。"""
    if split_number(text) or len(text) > 20:
        return ""
    key = visual_key(text).translate(_COUNT_CHARS)
    if re.fullmatch(r"(?:[继即寄]续|接着)[数述输书属树术]?", key):
        return "control:resume"
    if re.fullmatch(r"(?:不用|不要)(?:继续|[记机继]信)?[了啦来人任]?", key):
        return "control:decline"
    match = re.fullmatch(rf"(?:继续|接[着证])(?:[数述树术][到造枣要效]|塑[胶造])({_ENDPOINT})", key)
    if match:
        # 使用相同首末数的单项语法规范化阿拉伯数字和汉字。实际能否续播仍要核对原终点。
        end = number_answer(f"从{match[1]}数到{match[1]}").rstrip("。")
        if end:
            return "control:end:" + end
    return ""


def continuation(text, prompted=False):
    """先核对整句拒绝，再剥离接续请求外层的肯定语。简答必须等到确认提示实际出声。"""
    key = _decision_key(text)
    if not key:
        return ""
    # “好，那就不用了”中的“好”只在确认提示后当作应答语气。不能去掉“要”而把反问变成拒绝。
    refusal = re.sub(r"^(?:那就|算了)(?=.+)", "", _ACK.sub("", key) if prompted else key)
    if any(_DECLINE.fullmatch(part) or _ABANDON_VOICE.fullmatch(part)
           or _END_NARRATIVE.fullmatch(request_body(part)) or prompted and _PROMPT_END.fullmatch(part)
           for part in (key, refusal)):
        return "decline"
    parts = spoken_clauses(text)
    if defer_playback(parts) or prompted and spoken_end(parts, prompted=True):
        return "decline"
    # 禁止从头重复只限制接回方式。没有独立的接续动作时，不以这类限制推断同意。
    requested = key
    if prompted and len(parts) > 1 and any(_NO_RESTART.fullmatch(part) for part in parts):
        requested = "".join(part for part in parts if not _NO_RESTART.fullmatch(part)).translate(_COUNT_CHARS)
    body = _resume_body(requested)
    if _RESUME.fullmatch(body) or _RESUME_NARRATIVE.fullmatch(body) or prompted and _PROMPT_RESUME.fullmatch(body):
        return "resume"
    # 独立的“继续吗”可能是回声。必须有面向助手的请求表达，不能只认句末问号。
    if re.fullmatch(rf"你?(?:能不能|能|可以|可不可以|能否)再?{_CONTINUE}(?:往下)?(?:{_VERB}|查)(?:下去)?[吗么]", key):
        return "resume"
    if not prompted:
        return ""
    if re.fullmatch(rf"{_YES}|(?:好|行|可以)啊?|(?:好|行){{2,3}}", key):
        return "resume"
    if re.fullmatch(r"(?:先)?(?:不|不了|不行|不可以|够了|不用啦|不必了|不要了|不需要了|我听够了)", key):
        return "decline"
    return ""


def _query_response(text, prompted, *, matching):
    """只有未限定对象的查询控制能决定前台断点。明确后台指向、状态与任务编号留给任务服务核对。"""
    from .phone_task_language import task_request
    if re.search(r"[?？]|后台|任务|工作|交办|交给|提交|委托|安排|发起|background|task|job", text, re.I):
        return ""
    request = task_request(text)
    if prompted and request.action in ("", "unclear"):
        # 已听到确认后才允许口头答应词包围前台决定。此处整理后的文字永远不传给任务规划器。
        request = task_request(_LEAD.sub("", _decision_key(text), count=1))
    if request.state:
        return ""
    if request.topic == "查询" and request.action in {"resume", "cancel"}:
        # 只有可能误入后台控制的短命令才需要在这里澄清。其余非匹配词沿用正常问答判定。
        if not matching:
            return "clarify"
        return "resume" if request.action == "resume" else "decline"
    # “接上、续上”是原声续播用词，没有后台动作授权，仍须通过既有完整句语法。
    return continuation(text, prompted) if matching and request.action in ("", "unclear") else ""


class PhoneInterruption:
    """每个连接只挂起一组原任务。后续对话可多轮，只有明确同意才能交还播放权。"""

    def __init__(self, count, *, clock=time.monotonic):
        """由本地管线锁或云端事件循环串行调用，回调线程只看播放标记。"""
        self.count, self.clock = count, clock
        self.reviews = {}
        self.started = {}
        self._resume_reviews = {}
        self.saved = ()
        self.answer = self.prompt = None
        self.deadline = self._hold_until = None

    def _decision_window(self):
        """保留一段有界的考虑时间。连续插话可以刷新等待，但不会无限延长原始断点。"""
        now = self.clock()
        if self._hold_until is None:
            self._hold_until = now + MAX_HOLD
        self.deadline = min(now + RESUME_WINDOW, self._hold_until)

    def begin(self, key, guards):
        """持续开口后先冻结游标，保留每次插话当时的候选，防止迟到转写误伤新答。"""
        self.expire()
        targets = []
        for guard in guards:
            if not isinstance(guard, PhoneGuard) or guard.is_set() or guard.suspended:
                continue
            remaining = guard.submitted - guard.consumed
            if (remaining >= MIN_TAIL or (remaining > 0 and (guard.topic == "count" or guard.receipt_only))
                    or (guard.interruptible and guard.preparing())):
                targets.append(guard)
                guard.paused = True
                if guard.progress:
                    guard.progress.paused = True
        if self.prompt and self.prompt.recoverable():
            targets.append(self.prompt)
            self.prompt.paused = True
        self.reviews[key] = tuple(dict.fromkeys(targets))
        self.started[key] = self.clock()

    def resolve(self, key, *, question=False):
        """背景与失败自动释放。确认新问题时保留旧工作，后续问题不会覆盖最初的断点。"""
        targets = self.reviews.pop(key, ())
        self.started.pop(key, None)
        self._resume_reviews.pop(key, None)
        if question:
            for guard in targets:
                # 接单提示和空闲播报被打断时直接让位，不能据此暂停已经受理的后台工作。
                if guard.receipt_only:
                    guard.set()
            eligible = tuple(g for g in targets if g is not self.prompt and g.recoverable())
            if not self.saved and eligible:
                self.saved = eligible
                for guard in self.saved:
                    guard.suspended = True
                self.count(phone_tasks_suspended=1)
            elif self.saved:
                # 连续插话只保留最初断点。另一段正在播的临时答复不能重新挡在最新提问之前。
                for guard in eligible:
                    if guard not in self.saved:
                        guard.set()
            if self.saved:
                self._drop_prompt()
                self.answer = None
                self._decision_window()
        for guard in targets:
            guard.paused = guard.suspended or any(guard in pending for pending in self.reviews.values())
            if guard.progress:
                if guard.suspended:
                    guard.progress.set()
                guard.progress.paused = guard.paused

    def bind(self, guard):
        """仅最后一条已确认追问可以附带续播确认。"""
        if self.saved:
            self.answer = guard
            self._decision_window()

    def offer(self, guard):
        """答复整段交付后只排一次提示，独立标记允许用户在提示尚未说完时应答。"""
        self.expire()
        if guard is None or guard is not self.answer or self.prompt or guard.is_set() or not guard.submitted:
            return None
        self.saved = tuple(g for g in self.saved if g.recoverable())
        if not self.saved:
            self.reset()
            return None
        original = self.saved[0]
        self.prompt = PhoneGuard()
        # 独立提示只询问这个断点。若查图授权在排队后撤回，声卡也不能再问用户是否继续。
        if not self.prompt.bind_validity(lambda: not original.is_set()):
            self.discard_saved_before((original,))
            return None
        self._decision_window()
        self.count(phone_resume_offers=1)
        return self.saved[0].topic, self.prompt

    def _prompt_delivered(self):
        """独立续问取首个交付块。同一段原声的续问在句尾，只有开头不能证明已经问过。"""
        return (self.prompt is not None and not self.prompt.is_set() and self.prompt.consumed > 0
                and (self.prompt is not self.answer or self.prompt.consumed >= self.prompt.submitted))

    def echoes_offer(self, text):
        """只忽略已经出声的当前续问整句。新的问题、显式决定或提到上一句的转述仍按原流程判断。"""
        if not self.saved or not self._prompt_delivered() or incomplete_transcript(text):
            return False
        # 云端把续问说在答案末尾时，只忽略那句已交付的原话，不能把普通问句一律当成回声。
        cue = self.prompt.inline_cue or RESUME_CUES.get(self.saved[0].topic)
        return bool(cue and visual_key(text) == visual_key(cue))

    def playback_action(self, key, text):
        """只给本次开口冻结的单个前台播报判停顿或放弃。入口仍按原次序核对有效期和提交动作。"""
        self.expire()
        active = tuple(g for g in self.reviews.get(key, ())
                       if g.recoverable() and not g.receipt_only and not g.suspended)
        if self.saved or len(active) != 1:
            return ""
        body = request_body(_decision_key(text))
        if not body or not _matches_voice(active[0].topic, body):
            return ""
        if _PAUSE_ONLY.fullmatch(body):
            return "pause"
        # “继续查……不用了”可能分成两条转写。沿用开口时的拒绝语法，单字“不”仍须听到提示。
        if (key in self._resume_reviews
                and continuation(text, prompted=self._resume_reviews[key]) == "decline"):
            return "decline"
        # 省略对象的“取消”只在本次开口确实打断了正在出声的前台时生效。等待中的工作不受影响。
        if body in ("取消", "取消吧", "算了", "算啦"):
            return "decline" if active[0].submitted > active[0].consumed > 0 else ""
        return "decline" if _ABANDON_VOICE.fullmatch(body) or _END_NARRATIVE.fullmatch(body) else ""

    def control(self, text):
        """把续播决定限定在当前断点。无断点时不吞掉正常对话中的肯定语。"""
        self.expire()
        if not self.saved or incomplete_transcript(text) or not text or self.echoes_offer(text):
            return ""
        original = self.saved[0]
        prompted = self._prompt_delivered()
        if re.search(r"查询|query", text, re.I):
            matching = original.topic == "search" and original.suspended and original.recoverable()
            return _query_response(text, prompted, matching=matching)
        if (original.topic == "count" and original.suspended and original.recoverable()
                and original.count_sequence and _continues_count(text, original.count_sequence)):
            return "resume"
        action = continuation(text, prompted)
        key = _decision_key(text)
        if (action == "decline" and (_ABANDON_VOICE.fullmatch(key) or re.search("故事|讲解|解释|说明", key))
                and not _matches_voice(original.topic, key)):
            return ""
        if action == "resume":
            # “接着查”不能接回数列，反之也不可以。口头说“继续说”仍适用于当前的播报。
            if not original.suspended or not original.recoverable() or not _matches_voice(original.topic, key):
                return ""
        return action

    def following(self, key):
        """按开口顺序留下比本次决定更晚、仍待转写的候选。云端项号不具备排序语义。"""
        pending = tuple(self.reviews)
        return pending[pending.index(key) + 1:] if key in self.reviews else ()

    def hold_resume(self, guard, following):
        """后一句先于本答生成或恢复时开口，补记它的暂停权。保留原期限与原来的开口图。"""
        paused = False
        for key in following:
            if key in self.reviews:
                targets = self.reviews[key]
                if guard not in targets:
                    self.reviews[key] = (*targets, guard)
                paused = True
        guard.paused = paused
        if guard.progress:
            guard.progress.paused = paused

    def awaiting_resume(self, guard):
        """确认后仍有同一批后开口在核对时，尚未领取的原图不能先行送去检索。"""
        return guard.paused and any(guard in self.reviews[key] for key in self._resume_reviews)

    def decide(self, action, *, following=()):
        """先撤销未读完的确认问题，再按原游标续播或彻底作废余音。"""
        if action == "resume" and following:
            heard = self._prompt_delivered()
            self._resume_reviews.update((key, heard) for key in following if key in self.reviews)
        if action == "expired" and self.prompt is self.answer:
            # 模型把续问说在新答案尾部时，超时失效的是旧断点，不应切掉这段前台回答。
            self.prompt = None
        self._drop_prompt()
        if action != "expired" and self.answer and self.answer.recoverable():
            self.answer.set()
        for guard in self.saved:
            if action != "resume":
                guard.set()
                guard.paused = False
            else:
                guard.resume_number()
                # 先写入暂停标记，最后再解除挂起，不能让声卡在两次赋值之间漏播一块。
                self.hold_resume(guard, following)
            guard.suspended = False
        self.saved, self.answer, self.deadline, self._hold_until = (), None, None, None
        self.count(**{"phone_tasks_" + action: 1})

    def _drop_prompt(self):
        """已被应答或更新的提示不得从预缓冲或声卡队列中复活。"""
        if self.prompt:
            self.prompt.set()
        self.prompt = None

    def discard_saved_before(self, guards):
        """百炼迟到的停词只撤销较早的断点。新问题的回答和正在判定的后续开口不受影响。"""
        removed = tuple(guard for guard in self.saved if guard in guards)
        if not removed:
            return
        self.saved = tuple(guard for guard in self.saved if guard not in guards)
        for guard in removed:
            guard.set()
            guard.suspended = guard.paused = False
        if not self.saved:
            if self.prompt is self.answer and self.answer not in guards:
                # 内联询问与较新的回答共用播放游标，此时不可撤掉整段新答。
                self.prompt = None
            else:
                self._drop_prompt()
            self.answer = self.deadline = self._hold_until = None

    def expire(self):
        """无回答时静默放弃，不能自动开始播报。"""
        if revoked := tuple(guard for guard in self.saved if guard.is_set()):
            self.discard_saved_before(revoked)
        now = self.clock()
        for key, started in tuple(self.started.items()):
            if now - started > 30:
                self.resolve(key)
                self.count(phone_reviews_expired=1)
        if self.saved and self.deadline is not None:
            # 以声卡交付的样本末端为准。排队、暂停、轮询延迟都不能伪造用户的考虑时间。
            if self._hold_until is not None:
                for guard in (self.answer, self.prompt):
                    if guard is not None and (end := guard.last_played_at) is not None:
                        self.deadline = min(self._hold_until, max(self.deadline, end + RESUME_WINDOW))
            if now >= self.deadline:
                self.decide("expired")

    def reset(self):
        """停播、异常和换代立即撤销所有断点，保留新开口自身的判定。"""
        self._drop_prompt()
        for guard in self.saved:
            guard.set()
            guard.suspended = guard.paused = False
        self.saved, self.answer, self.deadline, self._hold_until = (), None, None, None
        for key in tuple(self.reviews):
            self.resolve(key)
