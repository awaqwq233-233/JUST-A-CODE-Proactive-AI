"""手机会话内的插话与续播。只保存尚未消费的工作，不持久化原话或声音。"""

import re
import time

from .dialogue import visual_key
from .phone_dialogue import PhoneGuard, number_answer

# 极短尾音留给声卡播完，不为不足一个短词的残句追问是否继续。
MIN_TAIL = 6000
RESUME_WINDOW = 45.
RESUME_CUES = {
    "count": "要从刚才停下的地方继续数吗？",
    "search": "要继续查刚才的型号吗？",
    "reply": "要接着刚才的内容继续说吗？",
}
_COUNT_CHARS = str.maketrans("繼續從數著剛斷暫兩两〇開", "继续从数着刚断暂二二零开")
_ENDPOINT = r"[零一二三四五六七八九十0-9]{1,3}"
_STOPPED_AT = r"从(?:刚才|之前)(?:停下|暂停|中断|断掉)?的地方"
_RESUME_COUNT = re.compile(
    r"(?:那就?|好[的啊]?|行|可以|嗯|要|需要)?(?:请你|请|你|麻烦你)?"
    rf"(?:(?:继续|接着)(?:{_STOPPED_AT}|从(?P<start>{_ENDPOINT})(?:开始)?)?|{_STOPPED_AT}(?:继续|接着))"
    rf"(?P<direction>往下|往上|往回|倒)?数到(?P<end>{_ENDPOINT})(?:吧|啊|呀)?(?:谢谢你?)?"
)


def _continues_count(text, sequence):
    """省略起点时沿用原起点核对整段数列。续播仍从音频游标开始，绝不重新生成数字。"""
    # visual_key 会去除标点，不能把“2.0”或“2、0”拼成“20”。
    if re.search(r"\d\s*[.．,，、:：]\s*\d", text):
        return False
    match = _RESUME_COUNT.fullmatch(visual_key(text).translate(_COUNT_CHARS))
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
    if not isinstance(text, str) or len(text) > 20 or re.search(r"\d\s*[.．,，、:：]\s*\d", text):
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
    """只接受独立整句。肯定、否定短词仅在明确询问了是否续播后生效。"""
    if not text:
        return ""
    key = visual_key(text).translate(str.maketrans("繼續說講數剛來別聽謝從著", "继续说讲数刚来别听谢从着"))
    if len(key) > 42:
        return ""
    if re.fullmatch(r"(?:那就?|好[的啊]?|行|可以|嗯|对[的啊]?|要|需要)?(?:请你|请|你|麻烦你)?"
                    r"(?:再)?(?:继续|接着|接下去|恢复)(?:完成)?(?:刚才的?|之前的?)?(?:往下|接着)?"
                    r"(?:数数?|说|讲|念|读|播报|播放|查|工作|任务|故事)?(?:下去|吧|啊|呀|一下|了)?(?:谢谢你?)?", key):
        return "resume"
    if re.fullmatch(r"(?:那就?|好[的啊]?|请你?)?(?:继续)?从(?:刚才|之前)(?:停下|暂停|中断)?的地方"
                    r"(?:继续|接着|往下)?(?:数数?|说|讲|念|读|播报|播放)(?:下去|吧|啊)?", key):
        return "resume"
    if re.fullmatch(r"(?:那就?|你|请你|可以了|够了)?(?:算了|取消|不用|不必|不要|别|不需要|先不|不继续)"
                    r"(?:再)?(?:继续|接着)?(?:数数?|说|讲|念|查|播报|播放|刚才的任务)?(?:下去)?"
                    r"(?:了|吧|啦)?(?:谢谢你?)?", key):
        return "decline"
    if prompted and re.fullmatch(r"好[的啊呀吧]?|行[啊吧]?|可以[啊的]?|嗯嗯?|要的?|需要的?|是的|对[的啊]?|没问题", key):
        return "resume"
    if prompted and re.fullmatch(r"不|不了|不行|不可以|不用啦|不必了|不要了|不需要了|不用再继续了", key):
        return "decline"
    return ""


class PhoneInterruption:
    """每个连接只挂起一组原任务。后续对话可多轮，只有明确同意才能交还播放权。"""

    def __init__(self, count, *, clock=time.monotonic):
        """由本地管线锁或云端事件循环串行调用，回调线程只看播放标记。"""
        self.count, self.clock = count, clock
        self.reviews = {}
        self.started = {}
        self.saved = ()
        self.answer = self.prompt = None
        self.deadline = None

    def begin(self, key, guards):
        """持续开口后先冻结游标，保留每次插话当时的候选，防止迟到转写误伤新答。"""
        self.expire()
        targets = []
        for guard in guards:
            if not isinstance(guard, PhoneGuard) or guard.is_set() or guard.suspended:
                continue
            remaining = guard.submitted - guard.consumed
            if (remaining >= MIN_TAIL or (remaining > 0 and guard.topic == "count")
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
        if question:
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
                self.deadline = self.clock() + RESUME_WINDOW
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
            self.deadline = self.clock() + RESUME_WINDOW

    def offer(self, guard):
        """答复整段交付后只排一次提示，独立标记允许用户在提示尚未说完时应答。"""
        self.expire()
        if guard is None or guard is not self.answer or self.prompt or guard.is_set() or not guard.submitted:
            return None
        self.saved = tuple(g for g in self.saved if g.recoverable())
        if not self.saved:
            self.reset()
            return None
        self.prompt = PhoneGuard()
        self.deadline = self.clock() + RESUME_WINDOW
        self.count(phone_resume_offers=1)
        return self.saved[0].topic, self.prompt

    def control(self, text):
        """把续播决定限定在当前断点。无断点时不吞掉正常对话中的肯定语。"""
        self.expire()
        if not self.saved or not text:
            return ""
        original = self.saved[0]
        if (original.topic == "count" and original.suspended and original.recoverable()
                and original.count_sequence and _continues_count(text, original.count_sequence)):
            return "resume"
        return continuation(text, bool(self.prompt and self.prompt.consumed))

    def decide(self, action):
        """先撤销未读完的确认问题，再按原游标续播或彻底作废余音。"""
        self._drop_prompt()
        if action != "expired" and self.answer and self.answer.recoverable():
            self.answer.set()
        for guard in self.saved:
            if action != "resume":
                guard.set()
            else:
                guard.resume_number()
            guard.paused = guard.suspended = False
        self.saved, self.answer, self.deadline = (), None, None
        self.count(**{"phone_tasks_" + action: 1})

    def _drop_prompt(self):
        """已被应答或更新的提示不得从预缓冲或声卡队列中复活。"""
        if self.prompt:
            self.prompt.set()
        self.prompt = None

    def expire(self):
        """无回答时静默放弃，不能自动开始播报。"""
        now = self.clock()
        for key, started in tuple(self.started.items()):
            if now - started > 30:
                self.resolve(key)
                self.count(phone_reviews_expired=1)
        if self.saved and self.deadline is not None and now >= self.deadline:
            self.decide("expired")

    def reset(self):
        """停播、异常和换代立即撤销所有断点，保留新开口自身的判定。"""
        self._drop_prompt()
        for guard in self.saved:
            guard.set()
            guard.suspended = guard.paused = False
        self.saved, self.answer, self.deadline = (), None, None
        for key in tuple(self.reviews):
            self.resolve(key)
