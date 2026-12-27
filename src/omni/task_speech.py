"""原生任务播报：有界等待、证据摘要、会话取消与音频归属校验。"""

from collections import Counter, deque
from dataclasses import dataclass, field
import re
import threading
import time

from .phone_dialogue import PhoneGuard, preparing_visual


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


class TaskSpeechQueue:
    """共享任务代次锁；只保留一个播报，不积压或跨会话补播。"""

    def __init__(self, pipeline, callbacks, clock=time.monotonic):
        """绑定任务来源和轻量状态回调，不打开设备或创建网络连接。"""
        self.pipeline, self.callbacks, self.clock = pipeline, callbacks, clock
        self.pending = self.active = None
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

    def offer_reply(self, identifier, caption, guard):
        """问候和视觉短句共用原生合成，过期的前一句不能占用待发位。"""
        with self.pipeline.lock:
            if self.pending and self.pending.cancellation.is_set():
                self.pending = None
            if (guard is not self.pipeline.response_guard
                    or guard.is_set() or not self.pipeline.current(self.pipeline.generation)):
                return False
            if self.pending or (self.active and not self.active.cancellation.is_set()):
                if isinstance(guard, PhoneGuard) and all(
                        job is None or job.cancellation is not guard for job in (self.pending, self.active)):
                    guard.generating = False
                self.callbacks.on_task_event("reply_audio_failed", {"code": "speech_busy"})
                return False
            purpose = "greeting" if identifier.startswith("greet:") else "visual"
            if isinstance(guard, PhoneGuard):
                guard.protect(seconds=12, visual=purpose == "visual")
            self.pending = SpeechJob(identifier, self.pipeline.generation, caption, self.clock() + 12,
                                     purpose=purpose, cancellation=guard)
            self.guards.append(guard)
            return True

    def cancel(self):
        """会话失效立即取消待发和已入播放队列的任务音频。"""
        with self.pipeline.lock:
            for guard in self.guards:
                guard.set()
            for job in (self.pending, self.active):
                if job:
                    self._notify("cancelled", job, "session_changed")
            self.pending = self.active = None
            self.guards.clear()

    def next_input(self, ready, remaining):
        """在聆听、用户静音和播放空闲时附下一秒真实音频，绝不替换 PCM。"""
        with self.pipeline.lock:
            now = self.clock()
            for name in ("pending", "active"):
                job = getattr(self, name)
                if job and (job.cancellation.is_set() or not self.pipeline.current(job.generation) or now >= job.deadline or not self._memory_current(job)):
                    cancelled = job.cancellation.is_set() or not self.pipeline.current(job.generation)
                    job.cancellation.set()
                    setattr(self, name, None)
                    self._notify("skipped", job, "session_changed" if cancelled else "speech_timeout")
            if self.active or not self.pending:
                return None
            job = self.pending
            if remaining < (5 if job.purpose in {"visual", "greeting"} else 15):
                self.pending = None
                job.cancellation.set()
                self._notify("skipped", job, "session_ending")
                return None
            if not ready or not (self.pipeline.user_quiet() or
                                 (job.purpose == "visual" and preparing_visual(job.cancellation))):
                return None
            if not re.fullmatch(r"[a-z0-9:-]{1,80}", job.identifier):
                raise ValueError("任务播报标识不合法")
            self.pending, self.active = None, job
            job.deadline = now + 30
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
        """短答在内存中收齐后播放，长任务仍以可撤销的流式块交付。"""
        with self.pipeline.lock:
            job = self._current(identifier)
            if job:
                job.received += len(samples)
                job.nonzero |= bool((abs(samples) > 1e-7).any())
                self.counters["audio_samples"] += len(samples)
                if job.purpose in {"visual", "greeting"}:
                    if job.received > 12 * 24000 or len(job.pcm) >= 128:
                        job.cancellation.set()
                        self.active = None
                        self._notify("failed", job, "speech_audio_mismatch")
                    else:
                        job.pcm.append(samples)
                    return None
                return job.cancellation
            return None

    def event(self, event):
        """要求准确文字与非静音原生 PCM；完成表示收到全部音频，不代替听感验收。"""
        with self.pipeline.lock:
            job = self._current(event.get("id"))
            if not job:
                return
            if event.get("state") == "accepted":
                self._notify("started", job)
                return
            count = event.get("audio_samples")
            if (event.get("state") == "completed" and type(count) is int and count == job.received
                    and count > 0 and job.nonzero and job.transcript == job.text):
                self._notify("completed", job)
            else:
                job.cancellation.set()
                code = "speech_backend_failed" if event.get("state") != "completed" else "speech_audio_mismatch"
                self._notify("failed", job, code)
            self.active = None
            if job.pcm and not job.cancellation.is_set():
                return job

    def stats(self):
        """返回没有任务文字、参考音或路径的计数快照。"""
        with self.pipeline.lock:
            return dict(self.counters)
