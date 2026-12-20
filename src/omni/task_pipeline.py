"""Gateway 音频旁路：有界 VAD、离线 Whisper、用户指令校验与受限 Qwen 任务。"""

from collections import Counter, deque
import copy
from dataclasses import dataclass
import queue
import re
import threading
import time
from uuid import uuid4

import numpy as np

from .dialogue import (focused_question, greeting_answer, noise_transcript,
                       normalize_transcript, playback_stop, visual_key, visual_question_key)
from .phone_dialogue import PhoneGuard, directed_turn, label_fields, scene_question
from .phone_labels import label_answer, read_labels
from .transcription_worker import WhisperProcess, DEFAULT_MODEL_DIR
from src.tools.search_query import web_instruction
from src.tools.local_intents import local_instruction, is_local_request, SCOPE_PROMPT
from src.brain.model_config import MODEL, CLOUD_MODELS


@dataclass
class Utterance:
    """单会话内完整语音；原始 PCM 只在有界内存中存活。"""

    identifier: str
    generation: int
    ended_at: float
    samples: np.ndarray
    overlap: bool
    response_sequence: int = 0


class VadSegmenter:
    """WebRTC 30ms 判定，300ms 预留、600ms 句末、12s 上限。"""

    def __init__(self, detector=None, on_start=None, on_discard=None, *, mobile=False):
        """创建 VAD；detector 仅供离线测试替换语音判定。"""
        if detector is None:
            import webrtcvad
            detector = webrtcvad.Vad(2)
        self.detector, self.mobile = detector, mobile
        self.on_start, self.on_discard = on_start, on_discard
        self.reset()

    def reset(self):
        """重连/溢出时丢弃未结束语音，绝不把跨会话音频拼成指令。"""
        self.pending = np.zeros(0, dtype="float32")
        self.pending_overlap = False
        self.noise_floor = .004
        self.mobile_levels = deque(maxlen=60)
        self.mobile_lows = deque(maxlen=60)
        self.pre = deque(maxlen=10)
        self.frames, self.voiced, self.quiet = [], 0, 0
        self.overlap, self.discarding = False, False
        self.last_speech_at = 0.0
        self.response_sequence = 0
        self.response_started = False
        self.speech_started_at = None
        self.completed_sequences = []

    def _mobile_floor(self, frame, level):
        """从前 1.8 秒的电平估计持续背景，用最安静的 5ms 限制句中门槛。"""
        floor = min(.015, max(.005, self.noise_floor * (1.35 if self.frames else 2.2)))
        # 背景说话常被 WebRTC 判成语音，不能只在静音时更新。短窗口先沿用原门槛。
        if len(self.mobile_levels) >= 8:
            levels = sorted(self.mobile_levels)
            # 第 60 百分位对单次碰撞不敏感。保留音节间的短暂低谷，避免把整句近讲学成底噪。
            ambient = levels[len(levels) * 3 // 5]
            threshold = min(.08, 3 * ambient, 15 * min(self.mobile_lows))
            floor = max(floor, threshold * (.9 if self.frames else 1.))
        self.mobile_levels.append(level)
        subframes = frame.reshape(6, 80)
        self.mobile_lows.append(float(np.sqrt(np.mean(subframes * subframes, axis=1).min())))
        return floor

    def feed(self, samples, overlap=False, ended_at=None):
        """在 VAD 线程切片；返回完整句子，长句拒绝而不拆成多个任务。"""
        ended_at = time.monotonic() if ended_at is None else ended_at
        samples = np.asarray(samples, dtype="float32")
        if samples.ndim != 1 or not np.isfinite(samples).all():
            raise ValueError("VAD 音频格式错误")
        self.pending = np.concatenate((self.pending, samples))
        blocked = overlap or self.pending_overlap
        results = []
        self.completed_sequences = []
        while len(self.pending) >= 480:
            frame, self.pending = self.pending[:480], self.pending[480:]
            frame_overlap, blocked = blocked, overlap
            pcm16 = (np.clip(frame, -1, 1) * 32767).astype("<i2").tobytes()
            level = float(np.sqrt(np.mean(frame * frame)))
            floor = self._mobile_floor(frame, level) if self.mobile else .005
            speech = level >= floor and self.detector.is_speech(pcm16, 16000)
            if self.mobile and not self.frames and not speech:
                self.noise_floor += .04 * (min(.012, level) - self.noise_floor)
            if speech:
                self.last_speech_at = ended_at - len(self.pending) / 16000
            if self.discarding:
                self.quiet = 0 if speech else self.quiet + 1
                if self.quiet >= 20:
                    self.discarding, self.quiet, self.voiced, self.overlap = False, 0, 0, False
                continue
            if not self.frames:
                if not speech:
                    self.pre.append((frame.copy(), frame_overlap))
                    continue
                self.speech_started_at = ended_at - (len(self.pending) + 480) / 16000
                self.frames = [f for f, _ in self.pre]
                self.overlap = False
                self.pre.clear()
                self.response_sequence, self.response_started = 0, False
            self.frames.append(frame.copy())
            self.overlap |= frame_overlap and speech
            self.voiced += bool(speech)
            if self.voiced >= 10 and not self.response_started:
                self.response_sequence = self.on_start() if self.on_start else 0
                self.response_started = True
            self.quiet = 0 if speech else self.quiet + 1
            if len(self.frames) >= 400:
                self.frames = []
                self.pre.clear()
                self.discarding, self.quiet = True, 0
                if self.on_discard:
                    self.on_discard(self.response_sequence, "long_speech")
                continue
            if self.quiet >= 20:
                if self.voiced >= 10:
                    results.append((np.concatenate(self.frames), self.overlap,
                                    ended_at - len(self.pending) / 16000))
                    self.completed_sequences.append(self.response_sequence)
                elif self.on_discard:
                    self.on_discard(self.response_sequence, "short_noise")
                self.frames, self.voiced, self.quiet, self.overlap = [], 0, 0, False
        self.pending_overlap = blocked if len(self.pending) else False
        return results


def route_web_instruction(text):
    """使用共享的完整语法；天气缺少地区只产生本地追问，不调用搜索。"""
    return web_instruction(text)


def is_online_request(text):
    """联网意图只用于禁止普通模型猜测；此分类本身不授予工具执行权限。"""
    text = normalize_transcript(text)
    explicit = re.search(r"上网|联网|网上|网络搜索|网页搜索|互联网|最新新闻|实时新闻", text)
    weather = re.search(r"天气|下雨|气温", text) and re.search(r"查询|查|一下|预报|怎么样|如何|怎样|多少|几度|温度|是什么|吗", text)
    return bool(explicit or weather)


def route_instruction(text):
    """完整匹配显式系统、联网或本地动作；不执行助手输出、转述或否定。"""
    local = local_instruction(text)
    if local:
        return local
    web = route_web_instruction(text)
    if web:
        return web
    if is_local_request(text):
        return None
    text = normalize_transcript(text)
    prefix = r"(?:(?:请你|请|帮我|麻烦你|麻烦|给我|现在|jac|贾维斯)[,，]?){0,3}"
    report = r"(?:并|然后)?(?:生成|写|保存)(?:一份|一个)?(?:中文)?(?:系统状态|电脑状态|系统)?报告"
    if re.fullmatch(prefix + report, text):
        return ("all",)
    owner = r"(?:(?:这台|我的|本机|当前|现在|电脑|计算机|系统|的)){0,4}"
    action = r"(?:查询一下|查询|查一下|查看|检查|检测|查下|查|看一下|告诉我)"
    fields = {
        "battery": r"(?:电池(?:的)?(?:电量|状态)?|电量(?:百分比)?|剩余电量)",
        "time": r"(?:时间|几点(?:钟)?)",
        "cpu": r"cpu(?:负载|状态)?",
        "memory": r"内存(?:状态|占用)?",
        "all": r"(?:状态|运行状态|系统状态|电脑状态)",
    }
    for field, pattern in fields.items():
        if re.fullmatch(prefix + action + owner + pattern + r"(?:是多少|谢谢|好吗)?(?:(?:并|然后)" + report + r")?", text):
            return (field,)
    if re.fullmatch(prefix + r"(?:本机|当前|现在)几点(?:钟)?(?:了)?", text):
        return ("time",)
    return None


def is_system_request(text):
    """识别需真实电脑证据的未支持说法，仅用于禁猜，不据此执行工具。"""
    text = normalize_transcript(text)
    topic = re.search(r"电池|电量|cpu|内存|系统状态|电脑状态|几点|当前时间", text)
    educational = re.search(r"原理|科普|知识|定义|是什么|如何保养|怎么保养", text)
    state_intent = re.search(r"查询|查一下|查看|检查|检测|我的|电脑|本机|多少|剩余", text)
    return bool(topic and (state_intent or not educational))


def route_task(text):
    """保留原精确单步路由，其他明确任务进入独立 Agent 权限域。"""
    from src.brain.agent.routing import assistant_instruction
    from src.brain.agent.weather_document import document_query
    if document_query(text):
        return ('assistant', text)
    if greeting_answer(text) or perception_request(text):
        return None
    return route_instruction(text) or assistant_instruction(text)


def transcription_quality(segments):
    """保留原质量门槛并返回具体拒绝原因；不保存未确认文字或原始媒体。"""
    if not isinstance(segments, list) or not segments:
        return None, "no_transcription"
    texts = []
    for segment in segments:
        if not isinstance(segment, dict) or not isinstance(segment.get("text"), str):
            return None, "invalid_transcription"
        values = [segment.get(k) for k in ("avg_logprob", "no_speech_prob", "compression_ratio")]
        if any(not isinstance(v, (float, int)) or not np.isfinite(v) for v in values):
            return None, "invalid_transcription"
        for rejected, code in ((values[0] < -.75, "low_confidence"), (values[1] > .45, "no_speech"), (values[2] > 2.4, "repetitive_transcription")):
            if rejected:
                return None, code
        texts.append(segment["text"].strip())
    text = "".join(texts).strip()
    if len(text) <= 400 and noise_transcript(text):
        return None, "noise_transcription"
    return (text, None) if text and len(text) <= 400 else (None, "invalid_transcription")


def confirmed_text(segments):
    """兼容原校验入口，只有所有片段合格才返回用户文字。"""
    return transcription_quality(segments)[0]


def conversation_retry_key(text):
    """只复核无工具语义的视觉问句和展开追问，不补写主题、动作或目标。"""
    visual = visual_question_key(text)
    if visual is not None:
        return visual
    key = normalize_transcript(text).translate(str.maketrans("詳細點體繼續說", "详细点体继续说"))
    return key if re.fullmatch(r"(?:请|请你)?(?:再)?(?:说|讲|描述)?(?:详细|具体)(?:一)?点(?:儿)?|(?:请|请你)?继续(?:说|讲)", key) else None


def perception_request(text):
    """只提前放行明确的当前画面问句，不从自由文字中截取可能附带工具的命令。"""
    return bool(conversation_retry_key(text) or re.fullmatch(
        r"(?:请你|请|帮我)?(?:实时|时时|持续)?(?:汇报|描述|告诉我)(?:一下)?(?:他|她|它|这个人|画面中的人)(?:现在)?(?:在干什么|在做什么)",
        normalize_transcript(text)))


class TaskPipeline:
    """三个后台线程分别负责 VAD、Whisper 和 Qwen；不占用 Qt/WS 回调。"""

    def __init__(self, callbacks, model_dir=DEFAULT_MODEL_DIR, brain_url="http://127.0.0.1:12345",
                 decoder_factory=WhisperProcess, runner_factory=None):
        """仅创建有界缓冲，网络和模型初始化发生在 start 或任务线程。"""
        self.callbacks, self.brain_url = callbacks, brain_url
        self.brain_model = MODEL
        self.decoder = decoder_factory(model_dir)
        self.perception_only = False
        self.frame_at = None
        self.turn_jpeg = None
        self.runner_factory = runner_factory
        self.audio, self.utterances, self.tasks = queue.Queue(32), queue.Queue(2), queue.Queue(1)
        self.lock = threading.RLock()
        self.stopped, self.fault = threading.Event(), threading.Event()
        self.threads, self.generation, self.active, self.sequence = [], 0, False, 0
        self.session = ""
        self.busy = False
        self.seen = deque(maxlen=256)
        self.counters = Counter()
        self.segmenter = None
        self.on_result_speech = self.on_invalidate = None
        self.on_playback_stop = None
        self.response_sequence, self.response_policy = 0, "allow"
        self.confirmed_ordinary_sequence = None
        self.response_guard = threading.Event()
        self.visual_intent = self.greeting = None
        self.visual_subject = ""
        self._phone_visual_stage = None
        self._phone_candidate = self._candidate_jpeg = None
        self._candidate_serial = 0
        self._label_reply = None
        self._last_recognition_notice = float("-inf")
        self.website_pending = None
        self.task_inputs = {}
        self.assistant_submitter = None
        self.task_manager = None
        self.task_store_root = None
        self.memory = None
        self.memory_refs = {}
        self.memory_invalidated = False

    def start(self):
        """后台完成资源/模型就绪，启动三个有界处理线程。"""
        from src.brain.lm_studio import LMStudioClient
        if self.brain_model == MODEL:
            LMStudioClient(self.brain_url)  # 仅校验本机地址，不探测或加载大脑。
        elif self.brain_model not in CLOUD_MODELS or self.assistant_submitter is None:
            raise ValueError("云端大脑须由工作台选择并授权")
        if not self.perception_only and self.runner_factory is None:
            from src.brain.agent.production import check_installation
            check_installation()
        if not self.perception_only and self.assistant_submitter is None and self.runner_factory is None:
            from src.brain.agent.task_manager import TaskManager
            from src.brain.agent.durable import DurableTaskRunner
            from src.brain.agent.assistant import AssistantTaskRunner
            from src.brain.agent.production import HarnessBrain
            from src.brain.agent.task_store import TaskStore
            store = TaskStore(self.task_store_root)
            self.task_manager = TaskManager(store, DurableTaskRunner(store, AssistantTaskRunner(HarnessBrain(self.brain_url)),
                                            memory_provider=(lambda: self.memory) if self.memory else None),
                                            self.managed_event)
            self.task_manager.start()
            self.assistant_submitter = self.task_manager.submit
        start = self._phone_started if self.perception_only else self._response_started
        self.segmenter = VadSegmenter(on_start=start, on_discard=self._response_discarded,
                                      mobile=self.perception_only)
        try:
            self.decoder.start()
        except (FileNotFoundError, ValueError) as error:
            raise RuntimeError("本地 Whisper 资源未就绪，请运行安装器或选择锁定模型目录") from error
        try:
            workers = [("vad", self._vad_loop), ("whisper", self._decode_loop)]
            if not self.perception_only:
                workers.append(("qwen", self._task_loop))
            for name, target in workers:
                if self.stopped.is_set():
                    return
                thread = threading.Thread(target=target, name="jac-" + name, daemon=True)
                self.threads.append(thread)
                thread.start()
        except BaseException:
            self.stop()
            raise

    @staticmethod
    def _drain(buffer):
        """清除旁路积压，主音频上行队列不会交给此函数。"""
        while True:
            try:
                buffer.get_nowait()
            except queue.Empty:
                return

    def begin_session(self):
        """分配新代次；重新连接不能继承待执行指令或半句话。"""
        with self.lock:
            self._finish_phone_visual("closed")
            self._phone_candidate = self._candidate_jpeg = None
            self._label_reply = None
            self.memory_invalidated = False
            self.visual_intent = self.greeting = None
            self.visual_subject = ""
            self.turn_jpeg = None
            self.generation += 1
            self.session, self.sequence, self.active = uuid4().hex, 0, True
            self.response_sequence += 1
            self.response_guard.set()
            self.response_guard = threading.Event()
            self.response_policy = "block"
            self.confirmed_ordinary_sequence = None
            self._last_recognition_notice = float("-inf")
            self._clear_website_choice()
            self._drain(self.audio)
            self._drain(self.utterances)

    def invalidate(self):
        """立即让在途转写/工具/文件失效，停止时不等待主协议尾窗。"""
        with self.lock:
            self._finish_phone_visual("closed")
            self._phone_candidate = self._candidate_jpeg = None
            self._label_reply = None
            cancelled = self.active and self.busy
            self.generation += 1
            self.active = False
            self.turn_jpeg = self.frame_at = None
            self.response_guard.set()
            self.response_policy = "block"
            self._clear_website_choice()
            if self.on_invalidate is not None:
                self.on_invalidate()
            for buffer in (self.audio, self.utterances):
                self._drain(buffer)
            if cancelled and not self.stopped.is_set():
                self._notify("cancelled", {"code": "session_changed"})

    def current(self, generation):
        """检查事件是否仍属于正在采集的会话，供每个执行边界使用。"""
        with self.lock:
            return self.active and not self.stopped.is_set() and not self.fault.is_set() and generation == self.generation

    def user_quiet(self):
        """只读 VAD 线程的最近活动；句末静音满足后才允许插入任务播报。"""
        with self.lock:
            return (self.segmenter is not None and not self.segmenter.frames
                    and not self.segmenter.discarding
                    and time.monotonic() - self.segmenter.last_speech_at >= .8)

    def _finish_phone_visual(self, reason):
        """持锁结算未取得字幕的手机问题，每题只记一次最后观察到的等待阶段。"""
        if self._phone_visual_stage is not None:
            self.counters[f"phone_visual_{reason}_{self._phone_visual_stage}"] += 1
            self._phone_visual_stage = None

    def note_phone_visual(self, sequence, stage):
        """按代次记录固定阶段名，迟到的字幕和旧回执不会修改新问题的统计。"""
        with self.lock:
            if sequence != self.response_sequence or self._phone_visual_stage is None:
                return
            if stage == "caption":
                self.counters["phone_visual_answered"] += 1
                self._phone_visual_stage = None
            else:
                self._phone_visual_stage = stage

    def _phone_started(self):
        """已确认的视觉问题先暂停，给候选独立的负号编号，绝不覆盖原问题的开口画面。"""
        with self.lock:
            guard = self.response_guard
            if not isinstance(guard, PhoneGuard) or not guard.visual or not guard.recoverable():
                return self._response_started()
            guard.paused = True
            self._candidate_serial -= 1
            self._phone_candidate = self._candidate_serial
            self._candidate_jpeg = self.frame_at(self.segmenter.speech_started_at) if self.frame_at else None
            self.counters["phone_interrupt_candidates"] += 1
            return self._phone_candidate

    def _resolve_candidate(self, accept):
        """持锁保留旧回答或正式交接，已撤销的播放标志永不清除。"""
        jpeg = self._candidate_jpeg
        self._phone_candidate = self._candidate_jpeg = None
        if accept:
            self.counters["phone_interrupt_confirmed"] += 1
            return self._response_started(candidate_frame=jpeg)
        self.response_guard.paused = False
        self.counters["phone_interrupt_ignored"] += 1
        return None

    def _response_started(self, *, candidate_frame=...):
        """累计 300ms 有声后撤销旧普通播放；短噪声不取消正在排队的回复。"""
        with self.lock:
            self._finish_phone_visual("superseded")
            self._phone_candidate = self._candidate_jpeg = None
            self._label_reply = None
            self.response_sequence += 1
            self.response_guard.set()
            self.response_guard = PhoneGuard() if self.perception_only else threading.Event()
            self.response_policy = "pending"
            self.greeting = None
            if candidate_frame is not ...:
                self.turn_jpeg = candidate_frame
            elif self.frame_at is not None:
                self.turn_jpeg = self.frame_at(self.segmenter.speech_started_at)
            return self.response_sequence

    def _response_discarded(self, sequence, code):
        """短候选只统计；长句保持禁猜并明确拒绝，不取消已有大脑任务。"""
        with self.lock:
            if code == "short_noise":
                self.counters["short_noise_ignored"] += 1
                return
            if sequence == self._phone_candidate:
                self._resolve_candidate(False)
                return
            if sequence == self.response_sequence:
                self.response_policy = "block"
            self._notify("rejected", {"code": code})

    def _notify_unclear_speech(self, utterance=None, reason=None):
        """完整句识别失败单独提示；连续失败十秒内只显示一次，不改质量门槛。"""
        with self.lock:
            now = time.monotonic()
            if now - self._last_recognition_notice < 10:
                self.counters["recognition_notice_suppressed"] += 1
                return
            self._last_recognition_notice = now
            self.counters["recognition_notices"] += 1
            detail = {"code": "unclear_speech"}
            if utterance is not None:
                detail.update(id=utterance.identifier, sequence=utterance.response_sequence, reason=reason)
            self._notify("transcription_rejected", detail)

    def _current_utterance(self, utterance, count=True):
        """用户新句已取代旧句时，旧识别不能显示原话、错误提示或触发工具。"""
        with self.lock:
            if not self.current(utterance.generation):
                return False
            if utterance.response_sequence not in (self.response_sequence, self._phone_candidate):
                if count:
                    self.counters["superseded_transcriptions"] += 1
                return False
            return True

    def _retry_visual_question(self, utterance, segments, reason):
        """短视觉/展开追问仅加前导静音；两次原阈值合格且同类逐字一致才恢复。"""
        if reason not in {"low_confidence", "no_speech"} or len(utterance.samples) > 4 * 16000:
            return None
        if any(not isinstance(s, dict) or not isinstance(s.get("text"), str) for s in segments):
            return None
        candidate = "".join(s.get("text", "") for s in segments)
        key = visual_key(candidate)
        followup = conversation_retry_key(candidate)
        if (len(key) > 20 or not followup
                or is_system_request(candidate) or is_online_request(candidate) or is_local_request(candidate)):
            return None
        accepted = []
        for length in (4800, 9600):
            with self.lock:
                if not self._current_utterance(utterance, count=False) or time.monotonic() - utterance.ended_at > 15:
                    return None
                self.counters["visual_retry_attempts"] += 1
            pcm = np.concatenate((np.zeros(length, dtype="float32"), utterance.samples))
            text = confirmed_text(self.decoder.transcribe(pcm))
            current_key = conversation_retry_key(text) if text is not None else None
            if current_key != followup:
                with self.lock:
                    self.counters["visual_retry_rejected"] += 1
                    if accepted and current_key is not None:
                        self.counters["visual_retry_disagreement"] += 1
                return None
            accepted.append(text)
        with self.lock:
            if not self._current_utterance(utterance, count=False) or time.monotonic() - utterance.ended_at > 15:
                return None
            self.counters["visual_retry_confirmed"] += 1
        return accepted[0]

    def take_greeting(self):
        """仅由唯一 WS 线程领取一次已确认的问候，下一话轮可撤销这句的播放。"""
        with self.lock:
            result, self.greeting = self.greeting, None
            if result and self.current(self.generation) and not result[2].is_set():
                return result
            return None

    def take_label_reply(self):
        """向唯一的 Gateway 接收线程交付一次受当前话轮保护的标识短答。"""
        with self.lock:
            result, self._label_reply = self._label_reply, None
            if result and self.current(self.generation) and result[2] is self.response_guard and not result[2].is_set():
                return result
            return None

    def _answer_label(self, utterance, fields, jpeg):
        """只在 Whisper 后台线程核对开口帧，不占用会话锁或事件循环，不走自由生成。"""
        labels = read_labels(jpeg)
        answer = label_answer(fields, labels)
        with self.lock:
            if not self._current_utterance(utterance) or self.response_guard.is_set():
                return
            known = all(field in labels for field in fields)
            self.counters["phone_label_read" if known else "phone_label_uncertain"] += 1
            self._label_reply = (utterance.response_sequence, answer, self.response_guard)
            self.note_phone_visual(utterance.response_sequence, "caption")

    def response_state(self):
        """给 WS 返回普通回复权限；任务标记音频仍由独立证据队列核验。"""
        with self.lock:
            policy = self.response_policy
            if not self.active or self.fault.is_set() or self.stopped.is_set():
                policy = "block"
            elif not self.audio.empty() or (self.segmenter is not None and self.segmenter.frames):
                policy = "pending"
            return self.response_sequence, policy, self.response_guard

    def _verify_homophone(self, utterance, text):
        """在原 PCM 上复核短停词和含混的文档格式，只有重解码明确听出目标才采纳。"""
        key = normalize_transcript(text)
        stop_candidate = re.fullmatch("听{2,4}", key)
        word_candidate = '味的' in key and '文档' in key and not utterance.overlap
        if not (stop_candidate or word_candidate) or len(utterance.samples) > 187200:
            return text
        padded = np.concatenate((np.zeros(4800, dtype='float32'), utterance.samples))
        second = confirmed_text(self.decoder.transcribe(padded))
        if second:
            other = normalize_transcript(second)
            if stop_candidate and playback_stop(second):
                return second
            if word_candidate and 'word' in other and key.replace('味的', 'word') == other:
                return second
        return text

    def _response_decided(self, utterance, policy):
        """旧转写不能解锁新一句话，也不能跨会话解锁播放。"""
        with self.lock:
            if self.current(utterance.generation) and utterance.response_sequence == self.response_sequence:
                self.response_policy = policy
                self.confirmed_ordinary_sequence = utterance.response_sequence if policy == "allow" else None
                if policy == "block":
                    self.response_guard.set()

    def _fail(self, code):
        """旁路故障关闭自动任务，通知 GUI，原音视频上行继续运行。"""
        self.fault.set()
        with self.lock:
            self.response_policy = "block"
            self.response_guard.set()
            self.counters[code] += 1
            if self.on_invalidate is not None:
                self.on_invalidate()
        if not self.stopped.is_set():
            self._notify("error", {"code": code})

    def _notify(self, state, detail):
        """轻量回调异常也关闭自动路由，不能令重采样/上行线程退出。"""
        try:
            self.callbacks.on_task_event(state, detail)
        except Exception:
            self.fault.set()
            with self.lock:
                self.counters["callback_error"] += 1

    def offer_audio(self, samples, overlap=False, *, ended_at=None):
        """重采样线程只复制入队；满队列关闭旁路，不阻塞/丢弃主上行。"""
        with self.lock:
            generation = self.generation
            if not self.current(generation):
                return
        try:
            self.audio.put_nowait((generation, np.asarray(samples, dtype="float32").copy(), bool(overlap),
                                   time.monotonic() if ended_at is None else ended_at))
        except queue.Full:
            self._fail("audio_overflow")

    def _vad_loop(self):
        """独立切句，仅完整句进入转写队列，代次切换时重置切句状态。"""
        previous = -1
        while not self.stopped.is_set():
            try:
                generation, samples, overlap, ended_at = self.audio.get(timeout=.1)
            except queue.Empty:
                continue
            if not self.current(generation):
                continue
            try:
                with self.lock:
                    if not self.current(generation):
                        continue
                    if generation != previous:
                        self.segmenter.reset()
                        previous = generation
                    results = self.segmenter.feed(samples, overlap, ended_at)
                    for (pcm, blocked, ended), sequence in zip(results, self.segmenter.completed_sequences):
                        if not self.current(generation):
                            break
                        self.sequence += 1
                        identifier = f"{self.session}:{self.sequence}"
                        self.counters["utterances"] += 1
                        self.utterances.put_nowait(Utterance(identifier, generation, ended, pcm, blocked, sequence))
            except queue.Full:
                self._fail("utterance_overflow")
            except Exception:
                self._fail("vad_error")

    def _decode_loop(self):
        """一次转写一句；过期/重连结果丢弃，播放重叠不作为用户任务。"""
        while not self.stopped.is_set():
            try:
                utterance = self.utterances.get(timeout=.1)
            except queue.Empty:
                continue
            if not self._current_utterance(utterance):
                continue
            try:
                segments = self.decoder.transcribe(utterance.samples)
                text, reason = transcription_quality(segments)
                if text:
                    text = self._verify_homophone(utterance, text)
                if text is None:
                    text = self._retry_visual_question(utterance, segments, reason)
                with self.lock:
                    if not self._current_utterance(utterance):
                        continue
                    candidate = self._phone_candidate is not None and utterance.response_sequence == self._phone_candidate
                    stop = playback_stop(text, interrupting=candidate and utterance.overlap)
                    if candidate:
                        if time.monotonic() - utterance.ended_at > 15 or not (stop or directed_turn(text)):
                            self._resolve_candidate(False)
                            continue
                        utterance.response_sequence = self._resolve_candidate(True)
                    if time.monotonic() - utterance.ended_at > 15:
                        self.counters["stale_rejected"] += 1
                        self._response_decided(utterance, "block")
                        self._notify("rejected", {"code": "stale_speech"})
                        continue
                    if stop:
                        self._response_decided(utterance, "block")
                        if self.on_playback_stop:
                            self.on_playback_stop()
                        self.callbacks.on_user_transcript(text)
                        self._notify("playback_stopped", {})
                        continue
                    if text is None:
                        self.counters["quality_rejected"] += 1
                        self.counters["quality_" + reason] += 1
                        if not utterance.overlap and reason not in {"noise_transcription", "no_speech", "no_transcription", "repetitive_transcription"}:
                            self._notify_unclear_speech(utterance, reason)
                        self._response_decided(utterance, "block")
                        continue
                    # 只接收可独立回答的视觉插话，绝不把重叠的音频交给工具或记忆。
                    fields = label_fields(text) if self.perception_only else ()
                    scene = self.perception_only and scene_question(text)
                    visual_key_text = visual_question_key(text) or fields or scene
                    if utterance.overlap and not visual_key_text:
                        self.counters["playback_rejected"] += 1
                        self._response_decided(utterance, "block")
                        if not self.perception_only and route_task(text):
                            self._notify("rejected", {"code": "playback_overlap"})
                        continue
                    self.counters["transcriptions"] += 1
                    self._last_recognition_notice = float("-inf")
                    self.callbacks.on_user_transcript(text)
                    greeting = greeting_answer(text)
                    if greeting:
                        self.greeting = (utterance.response_sequence, greeting, self.response_guard)
                        self.response_policy = "block"
                        self.visual_intent = None
                        continue
                    if fields:
                        self.response_policy = "block"
                        self.visual_intent = None
                        self.response_guard.protect()
                        self.counters["phone_visual_questions"] += 1
                        self._phone_visual_stage = "label"
                        jpeg = self.turn_jpeg
                    elif scene or perception_request(text):
                        watch = bool(re.search('实时|时时|持续', normalize_transcript(text)))
                        self.visual_subject = ""
                        if visual_key_text:
                            kind, self.visual_subject = focused_question(text) or ("scene", "")
                        elif not conversation_retry_key(text):
                            kind = 'activity'
                        elif self.visual_intent and self.visual_intent[0] == utterance.response_sequence - 1:
                            kind = 'detail'
                        else:
                            kind = None
                        self.visual_intent = (utterance.response_sequence, kind, watch) if kind else None
                        if self.perception_only and kind in {"object", "brand", "scene"}:
                            self.response_guard.protect()
                            self.counters["phone_visual_questions"] += 1
                            self._phone_visual_stage = "unpolled" if self.turn_jpeg else "no_frame"
                if fields:
                    self._answer_label(utterance, fields, jpeg)
                    continue
                if self.perception_only or utterance.overlap:
                    with self.lock:
                        missing = bool(self.perception_only and self.visual_intent and self.visual_intent[0] == utterance.response_sequence
                                       and self.turn_jpeg is None)
                        self._response_decided(utterance, "block" if missing else "allow")
                        if missing:
                            self._notify("visual_unclear", {})
                    continue
                if self.memory is not None:
                    if perception_request(text) and not route_instruction(text):
                        # 当轮记忆仍检索，纯视觉问句不需等待记忆队列或后台 Qwen。
                        with self.lock:
                            if not self.memory_invalidated:
                                self._response_decided(utterance, 'allow')
                        self.memory.offer(text, {'kind': 'voice', 'utterance_id': utterance.identifier,
                                                'task': False, 'session': self.session}, lambda result: None)
                        continue
                    self.memory.offer(text, {'kind': 'voice', 'utterance_id': utterance.identifier,
                        'task': bool(route_task(text)), 'session': self.session},
                        lambda result, utterance=utterance, text=text: self._route_confirmed(utterance, text, result))
                else:
                    self._route_confirmed(utterance, text)
            except Exception:
                if not self.stopped.is_set():
                    self._fail("whisper_error")

    def _route_confirmed(self, utterance, text, memory_result=None):
        """记忆检索在后台完成后再判定回复归属；迟到结果不能放行旧语音或动作。"""
        with self.lock:
            if not self._current_utterance(utterance) or time.monotonic() - utterance.ended_at > 15:
                return
            if memory_result and memory_result.get('handled'):
                self._response_decided(utterance, 'block')
                if self.memory and not self.memory.valid(memory_result.get('revision', self.memory.last_revision)):
                    self._notify('memory_changed', {'answer': '记忆已更新，旧回复已取消。'})
                    return
                from src.brain.task_runner import TaskResult
                answer = memory_result.get('answer', '')
                result = TaskResult(utterance.identifier, None, answer, [], 0, memory_result.get('status', 'completed'))
                result.memory_revision = memory_result.get('revision')
                self._notify('memory_answer', {'id': utterance.identifier, 'answer': answer})
                if self.on_result_speech and answer:
                    self.on_result_speech(utterance.identifier, utterance.generation, result, ('memory', text))
                return
            fields = route_task(text)
            if fields and fields[0] == 'assistant' and memory_result:
                self.memory_refs = {utterance.identifier: [{'id': fact['id'], 'revision': fact['revision']}
                                    for fact in memory_result.get('facts', [])]}
            self._response_decided(utterance, 'block' if fields or is_system_request(text) or is_online_request(text) or is_local_request(text) else 'allow')
            if self.memory_invalidated:
                self._response_decided(utterance, 'block')
            if fields:
                self.submit(utterance, text, fields)
            elif is_local_request(text):
                self._notify('rejected', {'code': 'unsupported_local_request'})
            elif is_system_request(text):
                self._notify('rejected', {'code': 'unsupported_system_request'})
            elif is_online_request(text):
                self._notify('rejected', {'code': 'unsupported_web_request'})

    def submit(self, utterance, text, fields, input_source='voice', inputs=None):
        """同一句只派发一次；忙碌时拒绝积压，语音状态不阻塞。"""
        with self.lock:
            if (self.perception_only or not self.current(utterance.generation) or utterance.identifier in self.seen
                    or utterance.overlap or time.monotonic() - utterance.ended_at > 15
                    or (route_task(text) != tuple(fields) and not (input_source == 'gui' and tuple(fields) == ('assistant', text)))):
                return False
            self.seen.append(utterance.identifier)
            if fields[0] == 'assistant' and self.assistant_submitter is not None:
                selected = copy.deepcopy(inputs if inputs is not None else self.task_inputs)
                try:
                    self.assistant_submitter(text, inputs=selected, source={
                        'kind': input_source, 'utterance_id': utterance.identifier,
                        'generation': utterance.generation, 'session': self.session,
                        'memory_refs': self.memory_refs.pop(utterance.identifier, [])})
                except Exception as error:
                    self._notify('rejected', {'answer': str(error), 'code': 'task_queue_rejected'})
                    return False
                self.task_inputs = {}
                self.counters['tasks_submitted'] += 1
                return True
            if self.busy:
                self.counters["busy_rejected"] += 1
                self._notify("rejected", {"code": "brain_busy"})
                return False
            selection = None
            if fields[0] == "website_choice":
                pending = self.website_pending
                if (pending is None or pending['generation'] != self.generation
                        or time.monotonic() >= pending['expires_at']
                        or int(fields[1]) not in [c['id'] for c in pending['candidates']]):
                    self._clear_website_choice()
                    self._notify("rejected", {"code": "website_choice_expired"})
                    return False
                if utterance.ended_at < pending['created_at']:
                    self._notify("rejected", {"code": "website_choice_expired"})
                    return False
                selection = {**copy.deepcopy(pending), 'index': int(fields[1]), 'input_source': input_source}
            self._clear_website_choice()
            if fields[0] == "website_cancel":
                self._notify("cancelled", {"code": "website_choice_cancelled"})
                return True
            self.busy = True
            selected = copy.deepcopy(inputs if inputs is not None else self.task_inputs) if fields[0] == 'assistant' else {}
            if fields[0] == 'assistant':
                self.task_inputs = {}
            self.tasks.put_nowait((utterance, text, fields, selection, selected))
            self.counters["tasks_submitted"] += 1
            return True

    def managed_event(self, state, detail):
        """任务状态跨会话显示，播报只绑定交付时仍有效的新会话代次。"""
        self._notify(state, detail)
        self.deliver_managed(state, detail)

    def deliver_managed(self, state, detail):
        """已发布结果可在当前会话短播报，取消和旧会话音频不恢复。"""
        from pathlib import Path
        from src.brain.task_runner import TaskResult
        if state not in {'completed', 'partial', 'deferred', 'needs_input'}:
            return
        with self.lock:
            if self.current(self.generation) and self.on_result_speech:
                result = TaskResult(detail['task_id'], Path(detail['path']) if detail.get('path') else None,
                                    detail.get('answer', ''), [], 0, state)
                result.memory_refs = detail.get('memory_refs', [])
                if result.memory_refs and (not self.memory or not self.memory.valid_refs(result.memory_refs)):
                    self._notify('memory_changed', {'answer': '该任务依赖的记忆已变化，旧结果未播报。'})
                    return
                self.on_result_speech(detail['task_id'], self.generation, result, ('assistant', detail.get('request', '')))

    def set_task_inputs(self, inputs):
        """仅保存显式选择的资料范围，下一项开放任务消费后清除，不读文件正文。"""
        with self.lock:
            self.task_inputs = copy.deepcopy(inputs)

    def submit_text(self, text, inputs=None):
        """GUI显式发布任务，仍复用单任务、代次、取消和原生播报路径。"""
        with self.lock:
            if not self.current(self.generation):
                return False
            utterance = Utterance('ui-' + uuid4().hex, self.generation, time.monotonic(), np.zeros(0), False)
            self._response_started()
            self.response_policy = 'block'
            return self.submit(utterance, text, ('assistant', text), input_source='gui', inputs=inputs)

    def _clear_website_choice(self):
        """持锁撤销当前候选和追问音频，旧按钮仅显示不再授予执行权限。"""
        if self.website_pending is not None:
            self.website_pending = None
            if self.on_invalidate is not None:
                self.on_invalidate()
            self._notify('website_choices_cleared', {})

    def choose_website(self, token, index):
        """用户点击只携带任务令牌与编号，URL 从当前会话候选读取。"""
        with self.lock:
            if (type(index) is not int or not self.website_pending or token != self.website_pending['token']
                    or not self.current(self.website_pending['generation']) or self.busy
                    or time.monotonic() >= self.website_pending['expires_at']):
                return False
            text = f'打开第{index}个网站'
            fields = route_instruction(text)
            if fields is None:
                return False
            self._response_started()
            self.response_policy = 'block'
            utterance = Utterance('ui-' + uuid4().hex, self.generation, time.monotonic(), np.zeros(0), False)
            return self.submit(utterance, text, fields, input_source='gui')

    def forget_websites(self):
        """缓存清理同样排到后台，Qt 不读写文件或调用模型。"""
        with self.lock:
            if not self.current(self.generation) or self.busy:
                return False
            utterance = Utterance('ui-' + uuid4().hex, self.generation, time.monotonic(), np.zeros(0), False)
            return self.submit(utterance, '清除网站缓存', ('website_forget', '*'))

    def _task_loop(self):
        """唯一大脑线程；执行前/发布前再次核对代次并提供实际文件路径。"""
        runner = None
        while not self.stopped.is_set():
            try:
                queued = self.tasks.get(timeout=.1)
                utterance, text, fields = queued[:3]
                selection = queued[3] if len(queued) > 3 else None
                inputs = queued[4] if len(queued) > 4 else {}
            except queue.Empty:
                with self.lock:
                    if self.website_pending and time.monotonic() >= self.website_pending['expires_at']:
                        self._clear_website_choice()
                continue
            try:
                if not self.current(utterance.generation):
                    continue
                clarification = fields[0] in {"weather_city", "local_input"}
                if clarification:
                    from src.brain.task_runner import TaskResult, WEATHER_CITY_PROMPT
                    result = TaskResult(utterance.identifier, None, SCOPE_PROMPT if fields[0] == "local_input" else WEATHER_CITY_PROMPT, [], 0, "needs_input")
                else:
                    self._notify("running", {"id": utterance.identifier})
                if not clarification and runner is None:
                    if self.runner_factory is None:
                        from src.brain.agent.production import HarnessBrain, JACBrainTaskRunner
                        if self.brain_model == MODEL:
                            runner = JACBrainTaskRunner(self.brain_url)
                        else:
                            runner = JACBrainTaskRunner(brain=HarnessBrain(model=self.brain_model))
                    else:
                        runner = self.runner_factory()
                def tool_result(entry):
                    """只有工具真实返回后才显示查询证据，旧代次不向界面发布。"""
                    with self.lock:
                        if self.current(utterance.generation):
                            self.counters["tool_calls"] += 1
                            self._notify("tool_failed" if entry.get('status') == 'failed' else "tool_completed",
                                         {"id": utterance.identifier, **entry})
                def action_dispatched(entry):
                    """显示启动请求已经发出，后续取消不会撤回该系统动作。"""
                    with self.lock:
                        if self.current(utterance.generation):
                            self._notify("action_dispatched", {"id": utterance.identifier, **entry})
                if not clarification:
                    if fields[0] == "assistant":
                        scope = {"assistant_task": True, "inputs": inputs}
                    elif fields[0] == "local":
                        scope = {"local_action": fields, "on_action_dispatched": action_dispatched}
                    elif fields[0] in {"website", "website_choice", "website_forget"}:
                        scope = {"website_request": fields, "website_selection": selection,
                                 "on_action_dispatched": action_dispatched}
                    else:
                        scope = {"web_query": fields[1]} if fields[0] == "web" else {"info_types": fields}
                    result = runner.run(text, should_stop=lambda: not self.current(utterance.generation),
                                        publication_lock=self.lock, on_tool_result=tool_result,
                                        task_context={"kind": "voice" if not utterance.identifier.startswith('ui-') else "gui",
                                                      "utterance_id": utterance.identifier, "generation": utterance.generation,
                                                      "session": self.session, "ended_at": utterance.ended_at}, **scope)
                with self.lock:
                    if self.current(utterance.generation):
                        status = getattr(result, "status", "completed")
                        counter = "tasks_launch_submitted" if status == "submitted" else "tasks_" + status
                        self.counters[counter] += 1
                        detail = {"id": utterance.identifier, "answer": result.answer}
                        if getattr(result, 'website', None) and status == 'needs_input':
                            created_at = time.monotonic()
                            self.website_pending = {**copy.deepcopy(result.website), 'token': uuid4().hex,
                                                    'generation': self.generation, 'created_at': created_at,
                                                    'expires_at': created_at + 60}
                            detail['website'] = copy.deepcopy(self.website_pending)
                        if result.path is not None:
                            detail["path"] = str(result.path)
                        self._notify(status, detail)
                        if self.on_result_speech is not None:
                            try:
                                self.on_result_speech(utterance.identifier, utterance.generation, result, fields)
                            except Exception:
                                self.counters["speech_callback_error"] += 1
                                self._notify("speech_failed", {"id": utterance.identifier, "code": "speech_failed"})
            except Exception as error:
                if self.current(utterance.generation):
                    with self.lock:
                        self.counters["tasks_failed"] += 1
                        self._notify("error", {"code": "website_failed" if fields[0].startswith('website') else "local_failed" if fields[0] == "local" else "web_failed" if fields[0] == "web" else "brain_failed",
                                               "answer": str(error)[:300] if fields[0] == 'assistant' else ''})
                    runner = None
            finally:
                with self.lock:
                    self.busy = False

    def stop(self):
        """取消代次、回收 CPU 子进程并等待三个线程；失败禁止重新启动。"""
        self.stopped.set()
        self.invalidate()
        self.decoder.stop()
        for thread in self.threads:
            if thread.ident is not None:
                thread.join(7)
        if any(t.is_alive() for t in self.threads):
            raise RuntimeError("转写或大脑线程未完整退出")
        self.decoder.close()
        if self.task_manager is not None:
            self.task_manager.close()

    def request_stop(self):
        """跨线程立即取消代次和启动等待，清理工作由后台 stop 完成。"""
        self.stopped.set()
        self.invalidate()
        self.decoder.request_stop()

    def stats(self):
        """仅返回计数；转写正文、PCM 和工具报告不进入运行统计。"""
        with self.lock:
            return dict(self.counters)
