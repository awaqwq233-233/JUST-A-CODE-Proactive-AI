"""在已确认视觉话轮内请求一次原生补答，变化汇报只在本会话短时有效。"""
import asyncio
import re
import time

import numpy as np

from .dialogue import short_caption, visual_key
from .phone_answer import refine_answer, visual_prompt
from .phone_measurement import evidence_for, grounded, resolve_evidence
from .phone_parts import combine_parts, part_answer, part_prompt
from .phone_dialogue import PhoneGuard, preparing_visual


class ProductProbe:
    """仅让同一台 Mac 上的 MiniCPM 静默补看一次开口图。结果不进入字幕、播报或任务系统。"""

    def __init__(self, sequence, jpeg, guard, *, appearance=False, detail=None):
        """单独使用产品请求编号，避免与普通视觉回答、迟到回执或下一问混淆。"""
        self.identifier = f"product:{sequence}" if detail is None else f"product:{sequence}:detail"
        self.detail = detail
        self.jpeg, self.guard = jpeg, guard
        self.appearance = appearance
        self.sent = False
        self.result = asyncio.get_running_loop().create_future()

    def next_input(self, busy, remaining):
        """复用固定后端已支持的短问题接口。旧答合成中等待，轮换尾部不再请求。"""
        if self.sent or self.result.done() or self.guard.is_set():
            return None
        if remaining < 8:
            self.result.set_result("")
            return None
        if busy:
            return None
        self.sent = True
        if self.detail is not None:
            from .phone_product_question import ProductQuestion
            if (not isinstance(self.detail, ProductQuestion) or self.detail is not self.guard.product_question
                    or self.guard.manual or not re.fullmatch(r"[a-z0-9\u4e00-\u9fff]{2,64}", self.detail.prompt())):
                self.result.set_result("")
                return None
            return {"id": self.identifier, "kind": "question", "question": self.detail.prompt()}
        if self.appearance:
            return {"id": self.identifier, "kind": "question",
                    "question": "根据画面中主要实物的外形结构和标志说出最可能的品牌和品类没有文字也请判断能看出的类别不要猜代号"}
        return {"id": self.identifier, "kind": "question",
                "question": "只说画面中央实物的品类和外形比如游戏手柄或三摄手机没有品牌文字也要辨认不要猜型号"}

    def receive(self, event):
        """只接收在途请求的一条终态，忽略服务端复读和越界内容。"""
        if event.get("id") != self.identifier:
            return False
        if self.sent and not self.result.done() and not self.guard.is_set() and event.get("state") != "accepted":
            text = event.get("text") if event.get("state") == "caption" else ""
            self.result.set_result(text if isinstance(text, str) and len(text) <= 140 else "")
        return True


def scene_sample(jpeg):
    """在后台从实际发送的 JPEG 生成低分辨率颜色样本，不保存原图。"""
    import cv2
    frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_REDUCED_COLOR_8)
    if frame is not None:
        return cv2.resize(frame, (40, 30), interpolation=cv2.INTER_AREA).astype(np.int16)
    return None


class VisualReply:
    """只在 Gateway 线程管理当前代次、请求编号和最近一次对照画面。"""

    def __init__(self, pipeline, clock=time.monotonic, *, focus=True, explain=False):
        """绑定当前会话的视觉意图，默认不监看。"""
        self.pipeline, self.clock = pipeline, clock
        self.focus, self.kind, self.subject = focus, None, ""
        self.explain_enabled = explain is True
        self.explaining = False
        self.sequence = self.guard = self.pending = self.sample = None
        self.at = self.last_check = self.last_request = 0
        self.requests = 0
        self.last_caption = ''
        self.owns = False
        self.can_request = True
        self.request_jpeg = None
        self.retry_empty = self.retried = False
        self.partial = ""
        self.parts = ()
        self.view_answer = False
        self._observe = getattr(pipeline, "note_phone_visual", None)

    def _stage(self, name):
        """只向提供诊断接口的管线报告当前问题的阶段，不传画面、字幕或标识。"""
        if self._observe is not None:
            self._observe(self.sequence, name)

    async def next_input(self, jpeg, gate, busy, remaining):
        """明确视觉问句绑定当前帧；简短追问给自然回复三秒，持续汇报最多一分钟。"""
        self.can_request = bool(jpeg) and remaining >= 8
        with self.pipeline.lock:
            intent = self.pipeline.visual_intent
            if not intent or self.pipeline.response_guard.is_set() or self.pipeline.response_policy != 'allow':
                return None
            sequence, kind, watch = intent
            if sequence != self.pipeline.response_sequence:
                return None
            guard = self.pipeline.response_guard
            turn_jpeg = getattr(self.pipeline, 'turn_jpeg', None)
            subject = getattr(self.pipeline, 'visual_subject', '')
        now = self.clock()
        if self.sequence != sequence:
            self.sequence, self.guard, self.at = sequence, guard, now
            self.kind, self.subject = kind, subject
            self.owns, self.pending, self.requests, self.sample = False, None, 0, None
            self.last_caption = ''
            self.partial = ""
            self.view_answer = isinstance(guard, PhoneGuard) and guard.view_question
            from .phone_explain import eligible
            self.explaining = (self.explain_enabled and kind == "question" and not watch
                               and isinstance(guard, PhoneGuard) and eligible(subject, guard))
            self.parts = getattr(guard, "visual_parts", ()) if self.view_answer and kind == "question" else ()
            if watch or not turn_jpeg or remaining < 12:
                self.parts = ()
            self.retry_empty = self.retried = False
            self.last_request = self.last_check = now - 5
        if self.retry_empty and self.request_jpeg is not None:
            jpeg = self.request_jpeg
        elif turn_jpeg is not None and (not watch or not self.requests):
            jpeg = turn_jpeg
        if self.pending and now - self.last_request > 12:
            self.pending, self.owns = None, False
        if (self.explaining and getattr(busy, 'conversation', False)
                and busy.cancellation is not guard and busy.cancellation.suspended
                and busy.transcript == busy.text and busy.streamed):
            # 上一段已完成文字解码，剩下的是独立的 TTS 线程。插话可先问模型，不抢旧声音的编号。
            busy = False
        if not jpeg or busy or remaining < 8:
            if not self.requests:
                self._stage("closing" if remaining < 8 else "busy" if busy else "no_frame")
            return None
        if now - self.at >= 60 or self.requests >= 10:
            return None
        if self.pending or gate.sequence != sequence or gate.blocked:
            if not self.requests:
                self._stage("gate")
            return None
        if not self.pipeline.user_quiet() and not preparing_visual(guard):
            if not self.requests:
                self._stage("speech")
            return None
        if (kind == 'detail' and now - self.at < 3) or now - self.last_request < (1 if self.retry_empty else 5) or now - self.last_check < 1:
            return None
        if not self.retry_empty and not watch and (self.requests or (kind == 'detail' and gate.responded)):
            return None
        self.last_check = now
        if watch:
            sample = await asyncio.to_thread(scene_sample, jpeg)
            if sample is None or guard.is_set():
                return None
            if not self.retry_empty and self.sample is not None and np.mean(np.max(np.abs(sample - self.sample), axis=2) > 20) < .035:
                return None
            self.sample = sample
        if guard.is_set():
            return None
        self.requests += 1
        self.retried, self.retry_empty = self.retry_empty, False
        self.pending = f'visual:{sequence}:{self.requests}'
        self._stage("requested")
        self.owns, self.last_request = True, now
        self.request_jpeg = jpeg
        kind = self.kind
        if (isinstance(guard, PhoneGuard) and turn_jpeg is not None and not watch
                and kind in {"object", "brand", "scene", "activity", "question"}):
            # 已经发起的单帧问题能用原帧重新回答。依赖上文的追问和持续观察不伪造新上下文。
            guard.interruptible = True
        request = {'id': self.pending, 'kind': kind}
        if kind == "question":
            if self.explaining:
                request.update(kind="explain", question=subject)
            elif self.parts:
                request["question"] = part_prompt(self.parts[int(self.retried)])
            else:
                request["question"] = visual_prompt(subject, retry=bool(self.partial)) if self.view_answer else subject
        elif kind in {'object', 'brand'}:
            if not self.focus:
                request['kind'] = 'scene'
            elif subject:
                request['subject'] = subject
        return request

    def suppress_ordinary(self):
        """显式请求只接管所属问句。已经在播的前一句不影响新问题的判断。"""
        with self.pipeline.lock:
            intent = self.pipeline.visual_intent
            if self.pipeline.response_guard.is_set() or self.pipeline.response_policy != 'allow':
                return False
            if intent and intent[0] == self.pipeline.response_sequence and intent[1] in {'object', 'brand', 'question'}:
                return True
            if (self.can_request and intent and intent[0] == self.pipeline.response_sequence and intent[1] != 'detail'
                    and (self.sequence != intent[0] or not self.requests)):
                return True
            return self.owns and self.guard is self.pipeline.response_guard and not self.guard.is_set()

    def caption(self, event):
        """只接收在途请求的最终结果，丢弃重复、迟到和不安全的播报文字。"""
        if not self.pending or event.get('id') != self.pending or event.get('state') == 'accepted':
            return None
        self.pending = None
        self._stage("no_caption")
        if self.guard.is_set() or self.clock() - self.last_request > 12:
            self.owns = False
            return None
        if event.get('state') != 'caption':
            # 插话已经撤销客户端播放时，上一句仍可能在后端收尾。仅原帧原目标重试一次。
            retryable = event.get('state') == 'empty' or (
                event.get('state') == 'rejected' and self.kind in {"object", "brand", "question"})
            self.retry_empty = retryable and not self.retried and self.requests < 10
            self.owns = self.retry_empty
            if self.parts and self.retried and self.partial and retryable:
                self._stage("caption")
                return combine_parts(self.partial, "")
            return None
        text = event.get('text')
        if self.explaining:
            from .phone_explain import complete_answer
            # 只接收这一话轮的文字。它不会进入物品复核、工具派发或后续的搜索词。
            if sentence := complete_answer(text, self.subject):
                self._stage("caption")
                return sentence
            if not self.retried and self.requests < 10:
                self.retry_empty = True
                return None
            self._stage("no_caption")
            return "刚才这句我没能讲完整。"
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 140 or re.search(r'[<>\x00-\x1f\x7f]', text):
            self.owns = False
            if self.parts and self.retried and self.partial:
                self._stage("caption")
                return combine_parts(self.partial, "")
            return None
        sentence = short_caption(text, self.kind, self.subject)
        if self.parts:
            # 原问题仍供同轮整体复核。两项只消费本来就有的最多两次视觉请求，首项绝不单独抢播。
            part = part_answer(self.parts[int(self.retried)], sentence, self.partial)
            if not self.retried:
                self.partial = part
                self.retry_empty = True
                return None
            sentence = combine_parts(self.partial, part) or "这一帧没有取得清楚的描述。"
            self.last_caption = sentence.rstrip("。")
            self._stage("caption")
            return sentence
        if self.kind == "question" and visual_key(sentence) in (
                self.subject, visual_prompt(self.subject, retry=bool(self.partial))):
            # 有些短答会先复述问句。只保留其后的回答，纯复读则使用原问题重试一次。
            rest = text.strip()[len(sentence):].strip()
            if rest:
                sentence = short_caption(rest, self.kind)
            if not rest or visual_key(sentence) == self.subject:
                if not self.retried and self.requests < 10:
                    self.retry_empty = True
                    return None
                sentence = "这次没能回答，请换个说法。"
        if self.kind == "question" and self.view_answer:
            sentence, incomplete = refine_answer(self.subject, sentence, text)
            evidence = evidence_for(self.subject)
            if evidence:
                incomplete = not grounded(evidence, sentence, self.subject)
            if not self.retried and not incomplete and "横" in self.subject:
                from .phone_fit import repeated_space
                incomplete = repeated_space(self.subject, sentence)
            if incomplete and not self.retried and self.requests < 10:
                self.partial = sentence
                self.retry_empty = True
                return None
            if evidence and (incomplete or self.partial):
                sentence = resolve_evidence(evidence, self.partial, sentence, self.subject)
            elif incomplete and self.partial and len(self.partial) > len(sentence):
                sentence = self.partial
        if (self.focus and self.kind == "object" and not self.retried
                and sentence in {"看不清具体是哪一种。", "没看清这件物品。"}
                and re.search(r"鼠标|键盘|耳机|手表|手机|相机|电脑|显示器|音箱|电器|充电器|咖啡豆", self.subject)):
            # 用户已给出品类时，允许同一张图再读一次商标。只有最终答案才显示和合成。
            self.retry_empty, self.kind = True, "brand"
            return None
        normal = sentence.rstrip('，。！？.!? ')
        if not normal or normal == self.last_caption:
            return None
        self.last_caption = normal
        self._stage("caption")
        return sentence
