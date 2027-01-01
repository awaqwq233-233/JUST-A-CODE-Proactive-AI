"""原生任务播报：有界等待、证据摘要、会话取消与音频归属校验。"""

from collections import Counter, deque
from dataclasses import dataclass, field, replace
from hashlib import sha256
import re
import threading
import time

from .phone_dialogue import LONG_COUNT_THRESHOLD, PhoneGuard, preparing_visual


def speech_summary(result, fields):
    """从已交付的工具证据生成短句，不让感知模型重新推理或编造数字。"""
    if fields[0] == 'memory':
        answer = re.sub(r'[#*`\n\r\t<>]+', ' ', result.answer).strip()
        return 'bo s s，' + (answer if len(answer) <= 140 else '已找到相关记忆，内容较长，请查看界面中的完整回答。')
    if fields[0] == 'assistant':
        if result.status == 'deferred':
            return 'bo s s，这项任务需要云端处理。OpenClaw尚未接入，任务未提交，手机未发送；交接单已保存在本机。'
        answer = re.sub(r"[#*`\n\r\t]+", " ", result.answer).strip()
        safe = not re.search(r"[\x00-\x1f\x7f<>]|https?://", answer)
        if safe and len(answer) <= 140:
            return answer if answer.startswith('bo s s') else 'bo s s，' + answer
        if result.status == 'needs_input':
            return 'bo s s，任务需要补充资料或权限，请查看界面中的具体说明。'
        prefix = '已完成当前可读取范围的处理' if result.status == 'partial' else '本地任务处理完成'
        return 'bo s s，' + prefix + '。结果较长，已生成文本和相关文件，请打开最新报告查看。'
    message = "系统状态查询已完成，报告已生成，请查看界面中的完整结果。"
    if fields[0].startswith('website'):
        if result.status == 'needs_input':
            return 'bo s s，网站尚需确认，请在界面选择，或说打开第一个网站。'
        if result.status == 'no_answer':
            return 'bo s s，暂时无法确认网站，未打开浏览器。请补充站名或完整网址。'
        if fields[0] == 'website_forget':
            return 'bo s s，网站解析缓存已清除，下次会重新查找。'
        from src.tools.local_actions import local_answer
        entries = [item for item in result.trace if item.get('name') == 'open_url']
        if len(entries) != 1:
            raise ValueError('网站播报缺少唯一打开证据')
        return local_answer('open_url', entries[0]['data'])
    if fields[0] == "local_input":
        from src.tools.local_intents import SCOPE_PROMPT
        return SCOPE_PROMPT
    if fields[0] == "local":
        from src.tools.local_actions import local_answer
        if len(result.trace) != 1 or result.trace[0].get("name") != fields[1]:
            raise ValueError("本地播报缺少对应工具证据")
        return local_answer(fields[1], result.trace[0]["data"])
    if fields[0] == "weather_city":
        from src.brain.task_runner import WEATHER_CITY_PROMPT
        return WEATHER_CITY_PROMPT
    if fields[0] == "web" and getattr(result, "status", "completed") == "no_answer":
        return "bo s s，本次联网查询未取得可核实的答案，请换个关键词或稍后重试。查询记录和来源链接已保存。"
    if fields[0] == "web":
        # 仅使用已经交付的 Qwen 回答，完整来源和摘录仍留在报告。
        answer = re.sub(r"\[[^\]]*\]\(https?://[^)]*\)|https?://\S+|\[\d+\]", "", result.answer)
        answer = re.sub(r"bo\s*s\s*s[，,：:\s]*", "", answer, flags=re.I)
        answer = re.sub(r"[#*`\n\r\t]+", " ", answer).strip()
        if answer and not any(ord(c) < 32 or ord(c) == 127 for c in answer) and "<" not in answer and ">" not in answer:
            short = answer[:180]
            if len(answer) > 180 and re.search(r"[。！？]", short):
                short = short[:max(short.rfind(c) for c in "。！？") + 1]
            message = "联网查询已完成。" + short.rstrip("。") + "。详细结果和来源已保存。"
        else:
            message = "联网查询已完成，详细结果和来源已保存，请查看报告。"
        return "bo s s，" + message
    if len(fields) == 1 and fields[0] != "all":
        outputs = [item.get("output") for item in result.trace
                   if item.get("name") == "get_system_info"
                   and item.get("arguments", {}).get("info_type") == fields[0]]
        if len(outputs) == 1 and isinstance(outputs[0], str):
            evidence = outputs[0].strip()
            if (0 < len(evidence) <= 90 and not any(ord(c) < 32 or ord(c) == 127 for c in evidence)
                    and "<" not in evidence and ">" not in evidence):
                message = evidence.rstrip("。") + "。完整结果已保存。"
    return "bo s s，" + message


@dataclass
class SpeechJob:
    """一个已完成任务的短播报，取消标志随播放块传递。"""

    identifier: str
    generation: int
    text: str
    deadline: float
    purpose: str = "result"
    cancellation: threading.Event = field(default_factory=threading.Event)
    received: int = 0
    nonzero: bool = False
    transcript: str = ""
    memory_revision: int | None = None
    memory_refs: list = field(default_factory=list)
    pcm: list = field(default_factory=list)
    remaining_lines: tuple[str, ...] = ()
    phone_receipt: bool = False
    report_literal: bool = False
    sample_limit: int = 26 * 24000
    buffered: int = 0
    group_start: int = 0
    attempts: int = 0
    long_count: bool = False
    conversation: bool = False
    streamed: int = 0


class TaskSpeechQueue:
    """共享任务代次锁。手机可挂起一份尚未发送的旧话轮，不跨会话补播。"""

    def __init__(self, pipeline, callbacks, clock=time.monotonic):
        """绑定任务来源和轻量状态回调，不打开设备或创建网络连接。"""
        self.pipeline, self.callbacks, self.clock = pipeline, callbacks, clock
        self.pending = self.active = self._held = None
        self._accepted = None
        self.seen, self.guards = deque(maxlen=64), deque(maxlen=64)
        self.counters = Counter()

    def _notify(self, state, job, code=None):
        """状态仅携带标识和原因，统计不保存摘要或工具正文。"""
        detail = {"id": job.identifier}
        if job.purpose in {"visual", "greeting"}:
            self.counters[job.purpose + "_" + state] += 1
            if state == "failed" or (state == "skipped" and code != "session_changed"):
                self.callbacks.on_task_event("reply_audio_failed", {"code": code})
            return
        if job.purpose == "clarification":
            detail["purpose"] = job.purpose
        if code:
            detail["code"] = code
        self.callbacks.on_task_event("speech_" + state, detail)
        self.counters[state] += 1

    def offer(self, identifier, generation, result, fields):
        """接受当前代次报告或程序固定追问；重复或忙碌时明确跳过。"""
        with self.pipeline.lock:
            if not self.pipeline.current(generation) or identifier in self.seen:
                return
            self.seen.append(identifier)
            job = SpeechJob(identifier, generation, speech_summary(result, fields), self.clock() + 20)
            job.memory_revision = getattr(result, 'memory_revision', None)
            job.memory_refs = getattr(result, 'memory_refs', [])
            if fields[0] in {"weather_city", "local_input"} or getattr(result, 'status', '') == 'needs_input':
                job.purpose = "clarification"
            if self.pending or self.active:
                self._notify("skipped", job, "speech_busy")
                return
            self.pending = job
            self.guards.append(job.cancellation)
            self._notify("queued", job)

    def _owns_reply(self, identifier, caption, guard, *, handoff):
        """非前台只接受当前续播提示、已恢复的查图，或已领取且查缓存期间被挂起的原声。"""
        if guard is self.pipeline.response_guard:
            return True
        if not isinstance(guard, PhoneGuard) or not getattr(self.pipeline, "perception_only", False):
            return False
        if guard.submitted or not identifier.startswith("visual:"):
            return False
        state = self.pipeline.interruption
        if guard is state.prompt and state.saved and not guard.suspended:
            from .phone_interrupt import RESUME_CUES
            return identifier.startswith("visual:resume:") and caption == RESUME_CUES[state.saved[0].topic]
        if not guard.interruptible or not guard.preparing() or guard not in self.pipeline._phone_playing:
            return False
        if handoff and not re.fullmatch(r"visual:[0-9]+:short", identifier):
            return False
        if guard.suspended and (not handoff or guard not in state.saved):
            return False
        if guard.topic == "count":
            return handoff and bool(guard.count_sequence) and caption.replace("，", "、") == guard.count_sequence
        if guard.topic == "reply" and guard.brand_inflight:
            # 此时新前台可已接管对话。只放行复核协程在管线锁内临时签发的一次提交，不能泛化到旧回复。
            return (guard.brand_requested and not guard.manual and not handoff and not guard.paused
                    and not guard.suspended and not state.saved and guard.view_question
                    and re.fullmatch(r"visual:[0-9]+:[0-9]+", identifier) is not None
                    and getattr(guard, "brand_delivery", None) == (identifier, caption))
        from .phone_labels import valid_evidence
        return guard.topic == "search" and (valid_evidence(caption) or (
            handoff and guard.product_question and guard.product_speech and caption == guard.product_speech))

    def _park(self, job):
        """只保存已被用户问题挂起的手机原声任务，并为等候用户确认留出时间。"""
        if not job or not getattr(job.cancellation, "suspended", False) or job.cancellation.is_set():
            return False
        if self._held and self._held is not job and not self._held.cancellation.is_set():
            return False
        self._held = job
        job.deadline = self.clock() + 60
        job.cancellation.protect(seconds=60)
        return True

    def offer_reply(self, identifier, caption, guard, *, handoff=False):
        """问候和视觉短句共用原生合成，过期的前一句不能占用待发位。"""
        with self.pipeline.lock:
            if self.pending and self.pending.cancellation.is_set():
                self.pending = None
            if (guard.is_set() or not self.pipeline.current(self.pipeline.generation)
                    or not self._owns_reply(identifier, caption, guard, handoff=handoff)):
                return False
            if getattr(guard, "brand_delivery", None) is not None:
                guard.brand_delivery = None
            if self._park(self.pending):
                self.pending = None
            suspended = isinstance(guard, PhoneGuard) and guard.suspended
            running = (self.active and not self.active.cancellation.is_set()
                       and not getattr(self.active.cancellation, "suspended", False))
            if not suspended and (self.pending or running):
                if isinstance(guard, PhoneGuard) and all(
                        job is None or job.cancellation is not guard for job in (self.pending, self.active)):
                    guard.generating = False
                self.callbacks.on_task_event("reply_audio_failed", {"code": "speech_busy"})
                return False
            purpose = "greeting" if identifier.startswith("greet:") else "visual"
            remaining_lines = ()
            receipt = long_count = conversation = report_literal = False
            if isinstance(guard, PhoneGuard):
                guard.protect(seconds=12, visual=purpose == "visual")
                if guard.topic == "count":
                    from .phone_native import bound_long_count, count_words
                    words = count_words(caption)
                    long_count = len(words) > LONG_COUNT_THRESHOLD
                    # 组合、重试后缀“:g9:r2”须计入协议的八十字符上限。
                    if not words or long_count and not (
                            getattr(self.pipeline, "perception_only", False)
                            and len(identifier) + len(":g9:r2") <= 80
                            and re.fullmatch(r"visual:[0-9]+(?::short)?", identifier)
                            and (guard is not self.pipeline.response_guard
                                 or identifier.split(":")[1] == str(self.pipeline.response_sequence))
                            and bound_long_count(guard, caption)):
                        guard.generating = False
                        return False
                    guard.long_count = long_count
                    # 缺少本模板的预制语料时，最多每五个数合成、复听一次。
                    groups = tuple("。".join(words[i:i+5]) + "。" for i in range(0, len(words), 5))
                    caption, remaining_lines = groups[0], groups[1:]
                elif re.fullmatch(r"visual:[0-9]+:[0-9]+:talk", identifier):
                    # 仅普通回答可以逐组交付。制件报告、型号、数字和续播确认仍需整段核验。
                    from .phone_spoken import conversation_parts
                    groups = conversation_parts(caption)
                    if (not groups or guard.view_question or guard.manual or guard.work_plan is not None
                            or guard.topic != "reply" or not guard.interruptible):
                        guard.generating = False
                        return False
                    caption, remaining_lines = groups[0], groups[1:]
                    receipt = conversation = True
                elif (re.fullmatch(r"visual:[0-9]+:(?:task|report)", identifier)
                      or guard.product_speech and guard.product_speech == caption and handoff):
                    # 仅处理本机工具的朗读副本。保留原会话、原打断标记和一次整句交付。
                    from .phone_spoken import _literal, local_parts
                    groups = local_parts(caption)
                    claim = guard.report_claim
                    # 任务原文必须相同，数字、日期等读法也须等于逐段核验的全部字面，长句占位提示不可复用。
                    if claim and sha256(caption.encode("utf-8")).digest() == claim.local_digest:
                        report_literal = "".join(groups) == _literal(caption)
                    caption, remaining_lines = groups[0], groups[1:]
                    receipt = True
            job = SpeechJob(identifier, self.pipeline.generation, caption, self.clock() + 12,
                            purpose=purpose, cancellation=guard, remaining_lines=remaining_lines, phone_receipt=receipt,
                            conversation=conversation, report_literal=report_literal)
            if long_count:
                # 每组必须在九秒的复听窗口内通过。重试仍复用当前组的预算。
                job.long_count = True
                job.sample_limit = 9 * 24000 * (1 + len(remaining_lines))
            # 转写确认插话时，后台缓存查找可能还未返回。旧任务不能挤占前台问题的待发位。
            if suspended:
                if not self._park(job):
                    self._notify("failed", job, "speech_busy")
                    return False
            else:
                self.pending = job
            self.guards.append(guard)
            return True

    def cancel(self):
        """会话失效立即取消待发和已入播放队列的任务音频。"""
        with self.pipeline.lock:
            for guard in self.guards:
                guard.set()
            for job in (self.pending, self.active, self._held):
                if job:
                    self._notify("cancelled", job, "session_changed")
            self.pending = self.active = self._held = None
            self._accepted = None
            self.guards.clear()

    def next_input(self, ready, remaining):
        """在聆听、用户静音和播放空闲时附下一秒真实音频，绝不替换 PCM。"""
        with self.pipeline.lock:
            now = self.clock()
            if self._park(self.pending):
                self.pending = None
            if self._held and not self._held.cancellation.suspended and not self.pending:
                self.pending, self._held = self._held, None
            for name in ("pending", "active", "_held"):
                job = getattr(self, name)
                if job and (job.cancellation.is_set() or not self.pipeline.current(job.generation) or now >= job.deadline or not self._memory_current(job)):
                    cancelled = job.cancellation.is_set() or not self.pipeline.current(job.generation)
                    job.cancellation.set()
                    setattr(self, name, None)
                    self._notify("skipped", job, "session_changed" if cancelled else "speech_timeout")
            if self.active or not self.pending:
                return None
            job = self.pending
            # 拦下本地旧声不会取消引擎中已受理的合成。保持收音，等终包后再用唯一合成位。
            if self._accepted:
                _, generation, until = self._accepted
                if generation == job.generation and now < until:
                    self.counters["wait_for_voice"] += 1
                    return None
                self._accepted = None
            required = 5 if job.purpose in {"visual", "greeting"} else 15
            if job.long_count:
                # 每组最少占一次上行；没有足够轮次时不启动注定无法交付的整列。
                required += len(job.remaining_lines)
            if job.phone_receipt:
                # 每个后续段要再占一次上行，轮换前不启动明显来不及合成的报告。
                required = max(required, 2 + 4 * len(job.remaining_lines))
                if job.conversation and job.remaining_lines:
                    required = max(required, 5 + 10 * len(job.remaining_lines))
            if remaining < required:
                self.pending = None
                job.cancellation.set()
                self._notify("skipped", job, "session_ending")
                return None
            if job.phone_receipt and (job.cancellation.paused or job.cancellation.reviewing):
                return None
            if not ready or not (self.pipeline.user_quiet() or
                                 (job.purpose == "visual" and preparing_visual(job.cancellation))):
                return None
            if not re.fullmatch(r"[a-z0-9:-]{1,80}", job.identifier):
                raise ValueError("任务播报标识不合法")
            self.pending, self.active = None, job
            job.deadline = now + 30
            if job.phone_receipt:
                # 仍逐段限制十二秒，整份只在轮换余量足够时可超过原本的二十六秒。
                # 手机端轮换后最多再排空二十八秒，给最后一段合成留十秒。
                job.sample_limit = min(36, max(26, 18 + remaining)) * 24000
            if isinstance(job.cancellation, PhoneGuard):
                job.cancellation.protect(seconds=30, visual=job.purpose == "visual")
            self._notify("sent", job)
            return {"id": job.identifier, "text": job.text}

    def _current(self, identifier):
        """调用方持有代次锁时核对已派发的播报归属。"""
        job = self.active
        return job if (job and job.identifier == identifier and not job.cancellation.is_set()
                       and self.clock() < job.deadline and self.pipeline.current(job.generation) and self._memory_current(job)) else None

    def _memory_current(self, job):
        """发送与接收边界复核事实版本，阻止删除竞争下迟到的语音继续播放。"""
        if job.memory_revision is None and not job.memory_refs:
            return True
        memory = getattr(self.pipeline, 'memory', None)
        valid = memory is not None and (job.memory_revision is None or memory.valid(job.memory_revision))
        if valid and job.memory_refs:
            valid = memory.valid_refs(job.memory_refs)
        if not valid:
            job.cancellation.set()
        return valid

    def text_delta(self, identifier, text):
        """保留有界字面文本供完成核对，过期/错代次增量直接丢弃。"""
        with self.pipeline.lock:
            job = self._current(identifier)
            if job:
                job.transcript = (job.transcript + text)[:768]
                if not job.text.startswith(job.transcript):
                    job.cancellation.set()
                    self.active = None
                    self._notify("failed", job, "speech_text_mismatch")
                    return False
                return True
            return False

    def audio(self, identifier, samples):
        """普通口语核对整段文字后逐包交付，制件、数字和识图仍须收到完整的原声回执。"""
        with self.pipeline.lock:
            job = self._current(identifier)
            if job:
                job.received += len(samples)
                job.nonzero |= bool((abs(samples) > 1e-7).any())
                self.counters["audio_samples"] += len(samples)
                if job.purpose in {"visual", "greeting"}:
                    job.buffered += len(samples)
                    packets = job.streamed + len(job.pcm) - (job.group_start if job.long_count else 0)
                    if (job.received > (26 if job.conversation else 12) * 24000
                            or job.buffered > job.sample_limit or packets >= 128):
                        job.cancellation.set()
                        self.active = None
                        self._notify("failed", job, "speech_audio_mismatch")
                    elif job.conversation and job.transcript == job.text and not job.pcm:
                        # 文字仍在途时先缓存整组，之后的包也不能超到前面。保留声音原顺序和断点。
                        job.streamed += 1
                        return job.cancellation
                    else:
                        job.pcm.append(samples)
                    return None
                return job.cancellation
            return None

    @staticmethod
    def _complete(job, event):
        """先核对当前组任务回执，文本和音频样本数不一致时不让复听结果替代协议校验。"""
        count = event.get("audio_samples")
        return (event.get("state") == "completed" and type(count) is int and count == job.received
                and count > 0 and job.nonzero and job.transcript == job.text)

    def count_audio(self, event):
        """在锁内提取当前计数组的只读快照，耗时的声学复听交给锁外的 CPU 工作线程。"""
        with self.pipeline.lock:
            job = self._current(event.get("id"))
            if job and getattr(job.cancellation, "topic", "") == "count" and self._complete(job, event):
                return job.text, tuple(job.pcm[job.group_start:])

    def closing_conversation(self):
        """只报告仍在本连接合成、字面回执匹配且已返回人声的最后一组普通回答。"""
        with self.pipeline.lock:
            job = self.active
            if (job and job.conversation and not job.remaining_lines and self._current(job.identifier)
                    and not job.cancellation.paused and not job.cancellation.suspended
                    and job.transcript == job.text and job.nonzero):
                return job.identifier, job.received

    def _next_group(self, job, *, retry):
        """每次发送使用独立 ID。重试仅丢弃当前组，保留此前逐组核验通过的 PCM。"""
        if retry:
            job.buffered -= job.received
            del job.pcm[job.group_start:]
            job.attempts += 1
            if job.phone_receipt:
                self.counters["receipt_retries"] += 1
            else:
                separator = "，" if job.attempts == 1 else "、"
                job.text = re.sub(r"[，。、]", separator, job.text[:-1]) + "。"
                self.counters["count_retries"] += 1
        else:
            job.text, job.remaining_lines = job.remaining_lines[0], job.remaining_lines[1:]
            job.group_start = len(job.pcm)
            job.attempts = 0
        if job.long_count:
            # 十组各两次重试时仍在协议的 80 字符内，迟到的前组回执不会混入当前组。
            root = job.identifier.partition(":g")[0]
            job.identifier = f"{root}:g{len(job.remaining_lines)}:r{job.attempts}"
        else:
            job.identifier += ":r" if retry else ":n"
        job.transcript, job.received, job.nonzero = "", 0, False
        job.deadline = self.clock() + 12
        self.active = None
        if not self._park(job):
            if self.pending and not self.pending.cancellation.is_set():
                # 复听返回时前台可能已变更，旧计数不能覆盖更近的用户问题。
                job.cancellation.set()
                self._notify("failed", job, "speech_busy")
            else:
                self.pending = job

    def event(self, event, *, accurate=True):
        """要求准确文字与非静音原生 PCM；完成表示收到全部音频，不代替听感验收。"""
        with self.pipeline.lock:
            identifier, state = event.get("id"), event.get("state")
            # 即使用户已插话，仍须消费已发送那段的受理和终包。只保留编号、代次和有界等待。
            if state == "accepted" and not self._accepted:
                sent = self.active
                if sent and sent.identifier == identifier and isinstance(sent.cancellation, PhoneGuard):
                    self._accepted = (identifier, sent.generation, min(sent.deadline, self.clock() + 10))
            elif state in ("completed", "error") and self._accepted and self._accepted[0] == identifier:
                self._accepted = None
            job = self._current(identifier)
            if not job:
                return
            if state == "accepted":
                self._notify("started", job)
                return
            if self._complete(job, event):
                if job.phone_receipt:
                    # 字面回执可能完整而原声只生成了零头。仅拦截明显异常的时长，不拿估算代替复听。
                    syllables = len(re.findall(r"[\u4e00-\u9fff]", job.text))
                    if syllables >= 12 and job.received < 2400 * syllables:
                        if not job.attempts and not job.streamed:
                            self._next_group(job, retry=True)
                            return
                        job.cancellation.set()
                        self.active = None
                        self._notify("failed", job, "speech_audio_mismatch")
                        return
                if accurate is not True:
                    if accurate is False and job.attempts < 2:
                        self._next_group(job, retry=True)
                        return
                    job.cancellation.set()
                    self.active = None
                    self._notify("failed", job, "count_review_failed" if accurate is False else "count_review_missing")
                    return
                if job.remaining_lines:
                    if job.conversation:
                        # 先交付这组已经核准的原声；后续合成继续沿用同一个可暂停的声卡游标。
                        part = replace(job)
                        job.pcm = []
                        job.streamed = 0
                        self._next_group(job, retry=False)
                        return part
                    self._next_group(job, retry=False)
                    return
                self._notify("completed", job)
            else:
                job.cancellation.set()
                code = "speech_backend_failed" if event.get("state") != "completed" else "speech_audio_mismatch"
                self._notify("failed", job, code)
            self.active = None
            if (job.pcm or job.streamed) and not job.cancellation.is_set():
                return job

    def stats(self):
        """返回没有任务文字、参考音或路径的计数快照。"""
        with self.pipeline.lock:
            return dict(self.counters)
