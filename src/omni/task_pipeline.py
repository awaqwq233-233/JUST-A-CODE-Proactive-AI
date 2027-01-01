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
from .phone_address import not_addressed, request_text
from .phone_context import resolve_view, view_aspect, view_question
from .phone_dialogue import (PhoneGuard, corroborated_count, count_review_key, directed_turn, fact_followup,
                             fact_relation, followup_request, label_fields, number_answer, number_key,
                             scene_question, spoken_question, visual_turn)
from .phone_interrupt import PhoneInterruption, RESUME_CUES, control_hint
from .phone_playback_history import HeardReply, PlaybackHistory
from .phone_recall import NO_RECALL, recall_request
from .phone_semantic import bind as bind_intent, propose, suggestion
from .voice_activity import VadSegmenter
from .transcription_worker import WhisperProcess, DEFAULT_MODEL_DIR
from src.tools.search_query import web_instruction
from src.tools.local_intents import local_instruction, is_local_request, SCOPE_PROMPT
from src.brain.model_config import MODEL, LOCAL_MODELS, CLOUD_MODELS

MAX_NO_SPEECH_PROB = .45
MAX_COMPRESSION_RATIO = 2.4
_CONTROL_ONLY = object()
_FRAME_PERMISSIONS = frozenset({"search", "brand", "review"})


@dataclass(frozen=True, slots=True)
class _OpeningFrame:
    """把本次开口的图与原授权上限一起排队，恢复时不再读取实时权限。"""

    jpeg: bytes | None
    permissions: frozenset[str] | None
    # 缺帧不授予搜图资格，只记录开口时能否继续查已确认的公开商品目录。
    catalog: bool = False


@dataclass(slots=True, repr=False)
class _PendingReport:
    """同一连接只暂存一条未听回执。换连接只允许按原协议退还文字，不转交音频。"""

    work: object
    report: object
    guard: PhoneGuard
    attempts: int
    pcm: np.ndarray | None = None

    def current(self, work):
        """工作台与签发凭据须一直有效，接续播放不能刷新原来的有效期。"""
        authorized = self.guard.report_authorized
        return (work is self.work and (authorized is None or authorized())
                and work.report_current(self.report.cloud))


@dataclass
class Utterance:
    """单会话内完整语音；原始 PCM 只在有界内存中存活。"""

    identifier: str
    generation: int
    ended_at: float
    samples: np.ndarray
    overlap: bool
    response_sequence: int = 0
    clean_tail: bool = False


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
    from .phone_board import board_key
    if board_key(text):
        # “下一班几点开、去几号口”在同一张时刻表中回答，不占用系统时钟通道。
        return False
    text = normalize_transcript(text)
    topic = re.search(r"电池|电量|cpu|内存|系统状态|电脑状态|几点|当前时间", text)
    educational = re.search(r"原理|科普|知识|定义|是什么|如何保养|怎么保养", text)
    state_intent = re.search(r"查询|查一下|查看|检查|检测|我的|电脑|本机|多少|剩余", text)
    return bool(topic and (state_intent or not educational))


def _tail_feedback(text):
    """排除原声续问、转述近音及没有独立问题的播放控制，不能把“继续数吗”理解为开新数列。"""
    key = visual_key(text)
    return bool(any(visual_key(cue) == key for cue in RESUME_CUES.values())
                or re.match(r"^[他她它]们?(?:刚才|刚刚|又)?[为问]我", key)
                or re.fullmatch(r"(?:好|行|可以|恢复|暂停|取消|再说一遍|重说一遍)[的了吧啊呀吗]*", key)
                or re.fullmatch(r"(?:你|您|我)?(?:还|要不要|要|需要|还要|要我|需要我)?(?:继续|接着)"
                                r"(?:数数?|说|讲|念|读|查|播报)?(?:下去)?[了吧啊呀吗呢]*", key))


def _tail_question(text):
    """播报已结束才确认为人声时，只接明确的普通对话。尾音复核不授权任何工具或设备动作。"""
    from .phone_plan import plan_turn
    if not directed_turn(text):
        return False
    if number_answer(text):
        return True
    if is_system_request(text) or is_local_request(text) or is_online_request(text):
        return False
    return bool(spoken_question(text) and not label_fields(text) and not plan_turn(text))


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
        for rejected, code in ((values[0] < -.75, "low_confidence"),
                               (values[1] > MAX_NO_SPEECH_PROB, "no_speech"),
                               (values[2] > MAX_COMPRESSION_RATIO, "repetitive_transcription")):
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


def phone_stop_review_target(segments, reason):
    """首轮质量检查后只选单段四字候选。近音只决定是否重听，不能直接停播。"""
    if reason not in {None, "low_confidence"} or len(segments) != 1:
        return None
    segment = segments[0]
    # 低置信度可能先于静音、重复报出，不能让这些片段绕过原有过滤。
    if (segment["no_speech_prob"] > MAX_NO_SPEECH_PROB
            or segment["compression_ratio"] > MAX_COMPRESSION_RATIO):
        return None
    key = normalize_transcript(segment["text"]).translate(str.maketrans("聽撥紙", "听拨纸"))
    if key in {"停止播报", "先停一下"}:
        return key if reason == "low_confidence" else None
    if key.startswith("停水") or key.endswith("水播报"):
        return None
    if re.fullmatch(r"[停听][止指只纸嘴追水回被][播波拨][报爆到]", key):
        return "停止播报"
    return None


def ambiguous_playback(segments, reason):
    """仅选出很短、质量存疑且容易混淆的播报用语。近音本身没有停播权限。"""
    if reason not in {None, "low_confidence"} or len(segments) != 1:
        return False
    segment = segments[0]
    return (-1.25 <= segment["avg_logprob"] <= -.55 and segment["no_speech_prob"] <= MAX_NO_SPEECH_PROB
            and segment["compression_ratio"] <= MAX_COMPRESSION_RATIO
            and normalize_transcript(segment["text"]) in {"停水播报", "请回播报", "请回播吧"})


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
        self.phone_question_enabled = False
        self.phone_work = self._phone_dispatch = None
        self.frame_at = self.frame_permissions = None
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
        # 在途解码一条、完整句队列两条、VAD 正在切一条。按各自编号保留开口帧。
        self._phone_candidates = {}
        self._candidate_serial = 0
        self._label_request = self._prepared_reply = None
        self._phone_questions = deque()
        self._phone_playing = deque()
        self._pending_report = None
        self.interruption = PhoneInterruption(self.counters.update)
        self.playback_history = PlaybackHistory()
        self._phone_text = ""
        self._view_aspect = None
        self._shelved_question = self._shelved_label = None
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
        if self.brain_model in LOCAL_MODELS:
            LMStudioClient(self.brain_url, model=self.brain_model)  # 仅校验本机地址，不探测或加载大脑。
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
            brain = HarnessBrain(self.brain_url, model=self.brain_model)
            self.task_manager = TaskManager(store, DurableTaskRunner(store, AssistantTaskRunner(brain),
                                            memory_provider=(lambda: self.memory) if self.memory else None),
                                            self.managed_event)
            self.task_manager.start()
            self.assistant_submitter = self.task_manager.submit
        start = self._phone_started if self.perception_only else self._response_started
        self.segmenter = VadSegmenter(on_start=start, on_discard=self._response_discarded,
                                      mobile=self.perception_only, on_brief=self._phone_brief)
        if isinstance(self.decoder, WhisperProcess):
            self.decoder.mobile = self.perception_only
        try:
            self.decoder.start()
            if self.perception_only and isinstance(self.decoder, WhisperProcess):
                self.counters["phone_short_ready" if self.decoder.phone_short else "phone_short_unavailable"] += 1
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
            self._close_phone_work()
            self._finish_phone_visual("closed")
            self._phone_candidates.clear()
            self._clear_phone()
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
            self._close_phone_work()
            self._finish_phone_visual("closed")
            self._phone_candidates.clear()
            self._clear_phone()
            cancelled = self.active and self.busy
            self.generation += 1
            self.active = False
            self.turn_jpeg = self.frame_at = self.frame_permissions = None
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

    def _clear_phone(self):
        """持锁撤销已交付但尚未播完的整句、排队问题与正在核对的画面。"""
        for guard in self._phone_playing:
            guard.set()
        self._phone_playing.clear()
        self._pending_report = None
        self._phone_questions.clear()
        self.playback_history.clear()
        self.interruption.reset()
        self._shelved_question = self._shelved_label = None
        self._phone_text = ""
        self._phone_dispatch = None
        self._view_aspect = None
        self._label_request = self._prepared_reply = None
        self.response_guard.set()

    def _opening_frame(self, jpeg=...):
        """持锁在取图前读取一次内存授权。无图或回调出错时拒绝额外用途，语音仍可继续。"""
        source, read = self.frame_at, self.frame_permissions
        if jpeg is None or (jpeg is ... and source is None):
            return _OpeningFrame(None, None if read is None else frozenset())
        permissions = None
        if read is not None:
            permissions = frozenset()
            try:
                value = read()
                if type(value) is frozenset and value <= _FRAME_PERMISSIONS:
                    permissions = value
                else:
                    self.counters["phone_frame_permissions_failed"] += 1
            except Exception:
                self.counters["phone_frame_permissions_failed"] += 1
        if jpeg is ...:
            try:
                jpeg = source(self.segmenter.speech_started_at)
            except Exception:
                self.counters["phone_frame_failed"] += 1
                return _OpeningFrame(None, frozenset())
        if not isinstance(jpeg, bytes) or not jpeg:
            return _OpeningFrame(None, frozenset(), bool(permissions and "search" in permissions))
        return _OpeningFrame(jpeg, permissions)

    def _phone_started(self):
        """先保护可恢复的余音，每次插话独立编号、持有开口帧并等待转写线程判定。"""
        with self.lock:
            guard = self.response_guard
            self._phone_playing = deque(g for g in self._phone_playing if g.recoverable())
            if not isinstance(guard, PhoneGuard) or not (
                    guard.recoverable() or self._phone_playing or self._phone_candidates
                    or self._phone_questions or self.interruption.saved or self.response_policy == "pending"):
                # 已经完整交付的上一答会在换轮时被撤销，先只保留其仍有效的知识关系。
                prior = guard.heard_relation(self.interruption.clock()) if isinstance(guard, PhoneGuard) else None
                token = self._response_started()
                if prior:
                    self.response_guard.prior_relation = prior
                return token
            guard.reviewing = True
            self._candidate_serial -= 1
            opening = self._opening_frame()
            # 不使用授权回调的独立入口保留原有 bytes 候选，解码后也不能补领新授权。
            self._phone_candidates[self._candidate_serial] = opening.jpeg if opening.permissions is None else opening
            self.interruption.begin(self._candidate_serial, (*self._phone_playing, guard))
            self.counters["phone_interrupt_candidates"] += 1
            if len(self._phone_candidates) > 1:
                self.counters["phone_interrupt_queued"] += 1
            return self._candidate_serial

    def _phone_brief(self):
        """极短应答只决定已问出口的断点或当前主动暂停的原声，不取图、不派发新问题。"""
        with self.lock:
            flow = self.interruption
            flow.expire()
            if not flow.saved:
                return None
            if flow.prompt is None:
                # 纯暂停没有续问，control 仍要求明确动作，单独的“好”不能接回。
                old = flow.saved[0]
                if (flow.answer is not None or len(flow.saved) != 1 or old is not self.response_guard
                        or not old.suspended or not old.paused or old.receipt_only or not old.recoverable()
                        or self._phone_candidates or self._phone_questions):
                    return None
            elif not flow.prompt.consumed or flow.prompt.is_set():
                return None
            self._candidate_serial -= 1
            self._phone_candidates[self._candidate_serial] = _CONTROL_ONLY
            self.interruption.begin(self._candidate_serial, ())
            self.counters["phone_brief_candidates"] += 1
            return self._candidate_serial

    def _resolve_candidate(self, sequence, accept, *, question=False):
        """背景和低置信度候选释放临时暂停，独立问题则挂起旧答。"""
        opening = self._phone_candidates.pop(sequence)
        pending = self._pending_report
        if (question and pending and pending.guard in self.interruption.reviews.get(sequence, ())
                and not pending.guard.played_report and pending.guard.recoverable()):
            # 当前开口确实截住了尚未听到的报告。主动让路不消耗合成失败次数。
            pending.attempts -= 1
            self.counters["phone_report_deferred"] += 1
        self.interruption.resolve(sequence, question=question)
        self.response_guard.reviewing = bool(self._phone_candidates)
        if accept:
            self.counters["phone_interrupt_confirmed"] += 1
            if opening is _CONTROL_ONLY:
                return None
            return opening if isinstance(opening, _OpeningFrame) else _OpeningFrame(opening, None)
        self.counters["phone_interrupt_ignored"] += 1
        return None

    def _response_started(self, *, candidate_frame=...):
        """手机保留先前交付的原声，桌面沿用按代次撤销的任务策略。"""
        with self.lock:
            self._finish_phone_visual("superseded")
            # 检索已完成但接收线程还没取走结论时，转移这一个待播结果，不重新查图。
            if (self._prepared_reply and self._prepared_reply[2] is self.response_guard
                    and isinstance(self.response_guard, PhoneGuard) and self.response_guard.suspended
                    and self.response_guard.topic == "search" and not self.response_guard.is_set()):
                self._shelved_label = self._prepared_reply
                self.response_guard.protect(seconds=90)
                self.counters["phone_label_deferred"] += 1
            self._label_request = self._prepared_reply = None
            self._phone_dispatch = None
            self.response_sequence += 1
            preceding = None
            if self.perception_only and isinstance(self.response_guard, PhoneGuard) and self.response_guard.recoverable():
                self._phone_playing.append(self.response_guard)
            else:
                old = self.response_guard
                if (self.perception_only and isinstance(old, PhoneGuard) and old.report_proof
                        and not old.is_set() and old.played_report and old.consumed == old.submitted):
                    preceding = old.report_proof
                self.response_guard.set()
            self.response_guard = PhoneGuard() if self.perception_only else threading.Event()
            self.response_policy = "pending"
            self.greeting = None
            opening = (candidate_frame if isinstance(candidate_frame, _OpeningFrame)
                       else self._opening_frame(candidate_frame))
            self.turn_jpeg = opening.jpeg
            if isinstance(self.response_guard, PhoneGuard):
                self.response_guard.preceding_report = preceding
                self.response_guard.frame_permissions = opening.permissions
                self.response_guard.catalog_at_opening = opening.catalog
            if candidate_frame is not ...:
                self.response_guard.reviewing = bool(self._phone_candidates)
            else:
                self._phone_candidates.clear()
            return self.response_sequence

    def _activate_view(self, text, previous, resumed):
        """区分物品名、图中属性和一般话题，画面缺席时禁止用后来的帧补答。"""
        from .phone_brand import brand_question
        sequence, guard = self.response_sequence, self.response_guard
        question = view_question(text)
        known = visual_question_key(text)
        scene = scene_question(text)
        watch = False
        if brand_question(text):
            from .phone_dialogue import brand_subject
            from .phone_products import product_kind
            focus = focused_question(text)
            kind = "brand"
            self.visual_subject = focus[1] if focus and focus[0] == kind else brand_subject(text, product_kind(text))
        elif scene or (known and (not question or not focused_question(text))):
            kind, self.visual_subject = focused_question(text) or ("scene", "")
        elif perception_request(text) and not conversation_retry_key(text):
            kind = "activity"
            watch = bool(re.search("实时|时时|持续", normalize_transcript(text)))
        elif question:
            kind = "question"
            aspect = ""
            if self._view_aspect:
                number, deadline, value = self._view_aspect
                if number == sequence - 1 and time.monotonic() < deadline:
                    aspect = value
            self.visual_subject = resumed or resolve_view(question, aspect)
        elif (conversation_retry_key(text) and previous and previous[0] == sequence - 1
              and self._view_aspect and self._view_aspect[0] == previous[0]
              and time.monotonic() < self._view_aspect[1]):
            kind = "detail"
        else:
            return False
        self.visual_intent = (sequence, kind, watch)
        guard.view_question = True
        if not guard.manual:
            self.playback_history.invalidate_focus()
        if not (guard.manual or guard.work_plan or watch) and self.turn_jpeg:
            guard.answer_copy = HeardReply()
        if kind == "question" and not guard.manual:
            from .phone_parts import spoken_layout, visual_parts
            guard.visual_parts = visual_parts(text, self.visual_subject)
            guard.review_layout = spoken_layout(text, self.visual_subject)
        if self.phone_work and not guard.manual:
            self.phone_work.observe(guard, "")
        if kind == "brand":
            from .phone_products import product_kind
            from .phone_target import target_position
            guard.product_position = target_position(text)
            guard.product_kind = product_kind(text)
        guard.protect(seconds=30 if kind == "question" else 15)
        self.counters["phone_visual_questions"] += 1
        self._phone_visual_stage = "unpolled" if self.turn_jpeg else "no_frame"
        if not self.turn_jpeg:
            self._view_aspect = None
            self._label_request = (sequence, guard, (), None)
            self._notify("visual_unclear", {})
            return True
        if kind == "question" and not self.phone_question_enabled:
            # 旧版引擎保留原始音画问答，绝不把“颜色、用途”等属性降成商品品名。
            self.visual_intent, self.visual_subject = None, ""
            self._finish_phone_visual("unsupported")
        else:
            self._view_aspect = (sequence, time.monotonic() + 30, view_aspect(self.visual_subject or question))
            if kind == "question":
                self.counters["phone_spoken_questions"] += 1
        return False

    def _close_phone_work(self):
        """连接切换撤销未提交指令，持久任务与它们各自的暂停标记由应用独立管理。"""
        pending = self._pending_report
        if pending:
            # 先停声卡，再解除工作台绑定，避免旧播放器把正常断流当成用户撤权。
            pending.guard.set()
        work, self.phone_work = self.phone_work, None
        self._phone_dispatch = None
        if work:
            give_back = getattr(work, "return_report", None)
            if pending and pending.work is work and not self.stopped.is_set() and callable(give_back):
                # 用户明确停播已在 _clear_phone 里清掉待播项。连接切换仅给未听到的回执一次机会。
                give_back(pending.guard, pending.report)
            work.close()

    def _ready_work(self, guard, evidence):
        """已确认语音与独立观察同时齐备，投递到接收线程，不在 VAD 或转写线程启动工具。"""
        if guard.work_plan is None or not self.phone_work:
            return False
        self._phone_dispatch = (self.response_sequence, guard, self.phone_work, guard.work_plan, evidence)
        guard.work_plan = None
        guard.receipt_only = guard.interruptible = True
        guard.protect(seconds=55)
        self.response_policy = "block"
        self.visual_intent = None
        return True

    def remember_playback(self, guard, line):
        """采纳已由本机引擎整句核对的视觉短答。实际播放完毕前不会签出复述。"""
        with self.lock:
            if guard is self.response_guard and self.current(self.generation) and guard.answer_copy is not None:
                self.playback_history.remember(guard, self._phone_text, line)

    def phone_observed(self, guard, caption):
        """只把本轮视觉答案作为资料。手动检查不会生成正式任务、记忆或跨轮指代。"""
        with self.lock:
            if (not self.phone_work or guard is not self.response_guard or guard.is_set()
                    or not self.current(self.generation) or guard.manual):
                return False
            self.phone_work.observe(guard, caption)
            return self._ready_work(guard, caption)

    def take_phone_work(self):
        """用户还在插话时不执行，确认后只领取一次。"""
        with self.lock:
            work = self._phone_dispatch
            if not work or work[1].paused or work[1].reviewing or work[1].suspended:
                return None
            self._phone_dispatch = None
            if self.current(self.generation) and work[1] is self.response_guard and not work[1].is_set():
                return work

    def report_audio(self, guard, samples=None):
        """仅缓存当前签发且完整入队的单句原声，最多 24 秒，播出有效样本后不再返回。"""
        with self.lock:
            pending = self._pending_report
            claim = guard.report_claim
            complete = (isinstance(samples, np.ndarray) and samples.ndim == 1 and samples.dtype == np.float32
                        and 0 < guard.submitted == len(samples) <= 24 * 24000)
            if (complete and claim and guard is self.response_guard
                    and (not pending or pending.guard.played_report or not pending.current(self.phone_work))):
                # 前台主动查结果也只占这一个缓存位，不能挤掉另一项仍有效的未听通知。
                transfer = getattr(self.phone_work, "transfer_checked", None)
                if callable(transfer) and (report := transfer(guard)):
                    pending = self._pending_report = _PendingReport(self.phone_work, report, guard, 1)
            if (not pending or pending.guard is not guard or not claim or claim.delivered
                    or guard.is_set() or not pending.current(self.phone_work)):
                return None
            if complete and pending.pcm is None:
                # 已逐字核对、封存的整段可以直接交给唯一未听栏，其余来件仍隔离调用方的写入。
                frozen = guard.report_proof and samples.flags.owndata and not samples.flags.writeable
                pending.pcm = samples if frozen else samples.copy()
                pending.pcm.flags.writeable = False
            return pending.pcm

    def take_unheard_report(self, guard, text):
        """只从原连接的未听栏接手已换签的回执，逐字和样本检查不占用采集锁。"""
        from .phone_report_audio import take_unheard
        packet = self._pending_report
        if not packet or packet.work is not self.phone_work or guard is not self.response_guard:
            return None
        pcm = take_unheard(guard, packet, text, cloud=False)
        if packet is self._pending_report and guard is self.response_guard and not guard.is_set():
            return pcm
        return None

    def side_turn(self, *, kind=None, jpeg=None):
        """仅空闲时接入固定调试请求或已完成任务的简答。不得用调试按钮模拟任意转写。"""
        with self.lock:
            if (not self.perception_only or not self.current(self.generation) or self.interruption.saved
                    or self._phone_candidates or self._phone_questions or self._phone_dispatch or self._label_request
                    or self._prepared_reply or self.response_policy == "pending" or not self.user_quiet()
                    or not self.audio.empty() or not self.utterances.empty()
                    or any(guard.recoverable() for guard in self._phone_playing)
                    or isinstance(self.response_guard, PhoneGuard) and (
                        self.response_guard.recoverable() or not self.response_guard.is_set()
                        and not self.response_guard.submitted
                        and time.monotonic() < self.response_guard.awaiting_answer_until)):
                return None
            if kind is not None:
                if kind not in {"scene", "model"} or not isinstance(jpeg, bytes) or not jpeg:
                    return None
                self._response_started(candidate_frame=jpeg)
                self.response_guard.manual = self.response_guard.receipt_only = True
                self._activate_phone("画面里有什么" if kind == "scene" else "这是什么型号")
                self.counters["phone_debug_" + kind] += 1
                return True
            if not self.phone_work or time.monotonic() - self.segmenter.last_speech_at < 1.6:
                return None
            pending = self._pending_report
            self._pending_report = None
            if (pending and not pending.guard.played_report and pending.attempts < 2
                    and pending.current(self.phone_work)):
                report, attempts = pending.report, pending.attempts
            else:
                pending = None
                report, attempts = self.phone_work.next_report(), 0
            if report:
                sequence = self._response_started(candidate_frame=None)
                guard = self.response_guard
                self.response_policy = "block"
                bind = getattr(self.phone_work, "bind_report", None)
                if callable(bind) and bind(getattr(report, "cloud", None), guard) is False:
                    guard.set()
                    return None
                packet = self._pending_report = _PendingReport(self.phone_work, report, guard, attempts + 1)
                if pending and guard.report_claim and guard.report_claim is pending.guard.report_claim:
                    packet.pcm = pending.pcm
                guard.protect(seconds=30)
                guard.receipt_only = guard.interruptible = True
                self.visual_intent = None
                return sequence, report.local, guard
            return None

    def _activate_phone(self, text, *, resumed="", plan=None, dialogue_only=False, related=""):
        """只有本次单独授权的手机服务能获得已确认的任务原话。"""
        from .phone_view_only import local_view_required
        sequence, guard = self.response_sequence, self.response_guard
        private_view = local_view_required(text)
        if private_view:
            # 限制跟随这次问题，不能在排队、挂起或重新分类后恢复到会话级搜图权限。
            guard.frame_permissions = frozenset({"review"} if guard.frame_permissions
                                                and "review" in guard.frame_permissions else ())
            guard.catalog_at_opening = False
            plan = None
            self.counters["phone_local_view_only"] += 1
        self._phone_text = text
        # 本机终稿串行裁决。开口时本答可能还不存在，后续所有待判定的开口都必须先占住声卡。
        # 只确认转述或噪声时由 resolve 释放同一游标，停播或换问按原来的打断规则处理。
        if self._phone_candidates and not guard.manual:
            self.interruption.hold_resume(guard, tuple(self._phone_candidates))
            guard.reviewing = True
        self.interruption.bind(guard)
        fields, greeting = (() if private_view else label_fields(text)), greeting_answer(text)
        # 未领取的查图问题被插话挂起时，恢复要按同一原话再做整句裁决。只保留已采用的本轮建议。
        guard.intent = suggestion(text) if fields == ("model",) else None
        previous = self.visual_intent
        self.visual_intent, self.visual_subject = None, ""
        self.response_policy = "block"
        self.confirmed_ordinary_sequence = None
        if dialogue_only:
            if answer := number_answer(text):
                return self._activate_number(answer, guard, sequence)
            return self._activate_spoken(related or text, guard, sequence)
        from .phone_brand import BrandFocus, brand_focus
        prior_brand = resumed if isinstance(resumed, BrandFocus) else None
        old, receipt = (None, None) if guard.manual or plan or resumed else self.playback_history.resolve(text)
        if receipt:
            self.playback_history.products.repeat(guard, receipt.origin)
        elif not resumed:
            access = guard.frame_permissions
            allowed = (access is None and self.frame_permissions is None
                       or access is not None and "search" in access or guard.catalog_at_opening)
            if self.playback_history.products.begin(guard, text, enabled=allowed and not plan, frame=bool(self.turn_jpeg)):
                # 型号只来自此前已交付的查图回执，当前帧仅在本机排除明显换物，不重新发图。
                guard.protect(seconds=25)
                guard.interruptible = True
                guard.topic = "search"
                self._label_request = (sequence, guard, ("material",), self.turn_jpeg)
                self.counters["phone_material_followups"] += 1
                return
        if not guard.manual and not plan and not resumed:
            if old or receipt or recall_request(text):
                # 这句话只问先前的物品。即使回答已过期，也不能拿本轮开口图或工具补答。
                self.turn_jpeg = None
                source = old or receipt
                if source and not guard.bind_validity(source.current):
                    return
                guard.replay_copy = old
                if receipt and not old:
                    # 只让已签发的完整型号走原有拆读，永不建立第二次查图请求。
                    guard.repeat_model = receipt
                    guard.answer_copy = HeardReply()
                    guard.topic = "search"
                guard.protect(visual=False)
                guard.interruptible = True
                self._prepared_reply = (sequence, source.caption if source else NO_RECALL, guard)
                metric = "phone_visual_recalls" if old else "phone_model_rereads" if receipt else "phone_visual_recall_misses"
                self.counters[metric] += 1
                return
            if self.playback_history.brand_reference(text):
                prior_brand = brand_focus(self.playback_history)
        if prior_brand:
            if not guard.bind_validity(prior_brand.current):
                return
            text = "这是什么牌子"
        if greeting:
            forget = getattr(self.phone_work, "forget_followups", None)
            if callable(forget):
                forget()
            guard.protect(visual=False)
            self.greeting = (sequence, greeting, guard)
            return
        if answer := number_answer(text):
            return self._activate_number(answer, guard, sequence)
        if self.phone_work and not guard.manual and not private_view:
            if plan is None and not resumed and not prior_brand:
                plan = self.phone_work.plan(text)
            if plan is not None:
                if self._shelved_question and getattr(plan, "kind", None) == "control":
                    old = self._shelved_question[0]
                    withdrawn = getattr(self.phone_work, "withdrawn", None)
                    if old.work_plan is not None and callable(withdrawn) and withdrawn(old.work_plan):
                        # 原图和旧计划一起失效。不能让接下来的“好”重新提交已明确作废的委托。
                        self._shelved_question = None
                        self.interruption.discard_saved_before((old,))
                guard.work_plan = plan
                if not plan.view:
                    self._ready_work(guard, "")
                    return
                fields, text = plan.fields, plan.view
                self.phone_work.observe(guard, "")
        if not private_view and not fields and not guard.manual and guard.work_plan is None:
            from .phone_product_question import product_question
            if pair := product_question(text):
                guard.product_question = pair
                fields, text = ("model",), pair.target
        if fields:
            from .phone_products import product_kind
            from .phone_target import target_position
            guard.protect(seconds=50)
            guard.topic = "search"
            if not guard.manual:
                self.playback_history.invalidate_focus()
            guard.view_question = True
            if self.phone_work and not guard.manual:
                self.phone_work.observe(guard, "")
            guard.interruptible = True
            guard.product_kind = product_kind(text)
            guard.product_position = target_position(text)
            self.counters["phone_visual_questions"] += 1
            self._phone_visual_stage = "label"
            self._label_request = (sequence, guard, fields, self.turn_jpeg)
            return
        if self._activate_view(text, previous, resumed):
            return
        if prior_brand and self.visual_intent and self.visual_intent[1] == "brand":
            self.visual_subject = prior_brand
            # 方位来自上一条观察，只能辅助本机聚焦。不可按回忆裁图、搜图或改读画面中心的商标。
            guard.product_position = "unclear"
        if guard.work_plan is not None and self.visual_intent is None:
            from .phone_context import question_key
            query = question_key(text)
            if query and self.turn_jpeg and self.phone_question_enabled:
                self.visual_intent = (sequence, "question", False)
                self.visual_subject = query
                guard.view_question = True
                guard.protect(seconds=30)
            else:
                self._ready_work(guard, "")
                return
        # 省略问句只补给普通知识回答。上面的任务规划、图片用途和授权始终只看原句。
        self._activate_spoken(related if related and guard.work_plan is None else text, guard, sequence)

    def _activate_number(self, answer, guard, sequence):
        """固定数列和算式用本次语音原声，领取音频前也允许下一次插话。"""
        forget = getattr(self.phone_work, "forget_followups", None)
        if callable(forget):
            forget()
        guard.protect()
        guard.mark_number(answer)
        guard.interruptible = guard.topic == "count"
        self._prepared_reply = (sequence, answer, guard)
        self.counters["phone_number_answers"] += 1

    def _activate_spoken(self, text, guard, sequence):
        """把已确认的普通提问送给语音模型，不在此处重新规划任务、查图或申请权限。"""
        if self.visual_intent is None and self.phone_question_enabled and self.turn_jpeg:
            # 模型可能在原音频包到达时仍忙于合成旧答。用已确认的问题和开口图独立生成。
            question = spoken_question(text)
            if question and not (is_system_request(text) or is_local_request(text) or is_online_request(text)):
                self.visual_intent = (sequence, "question", False)
                self.visual_subject = question
                if not guard.manual and guard.work_plan is None:
                    guard.relation = fact_relation(text)
                self.counters["phone_spoken_questions"] += 1
                guard.protect(seconds=30)
                guard.interruptible = True
        self.response_policy = "allow"
        self.confirmed_ordinary_sequence = sequence
        guard.awaiting_answer_until = time.monotonic() + 12

    def advance_phone(self):
        """由唯一 Gateway 接收器推进前台问题，沉默过期的旧任务绝不自动恢复。"""
        with self.lock:
            self.playback_history.expire()
            if pending := self._pending_report:
                if pending.guard.played_report:
                    pending.pcm = None
                if not pending.current(self.phone_work):
                    # 界面删除、补件或撤权可能发生在合成后、实际出声前。只撤销这条报告的音频。
                    pending.guard.set()
                    self._pending_report = None
            self.interruption.expire()
            if not self.interruption.saved:
                self._shelved_question = None
                if self._shelved_label and self._shelved_label[2].is_set():
                    self._shelved_label = None
            if not self.current(self.generation) or not self._phone_questions:
                return
            guard = self.response_guard
            if isinstance(guard, PhoneGuard) and guard.preparing():
                return
            while self._phone_questions:
                text, opening, added, intent = self._phone_questions.popleft()
                if time.monotonic() - added > 45:
                    self.counters["phone_followups_expired"] += 1
                    self._notify("reply_audio_failed", {"code": "followup_expired"})
                    continue
                self._response_started(candidate_frame=opening)
                with bind_intent(intent):
                    self._activate_phone(text)
                return

    def take_resume_offer(self):
        """只给完整的最后一条前台回答追加一次提示，正在判定的下一句优先。"""
        with self.lock:
            guard = self.response_guard
            if (self._phone_questions or self._phone_candidates or not isinstance(guard, PhoneGuard)
                    or guard.generating or not self.current(self.generation)):
                return None
            return self.interruption.offer(guard)

    def _phone_control(self, action, *, following=()):
        """恢复已生成的声音；尚未生成的本机对话只在确认后复用原开口图重发。"""
        held, self._shelved_question = self._shelved_question, None
        self.interruption.decide(action, following=following)
        self.response_policy = "block"
        self.visual_intent = self.greeting = None
        if held and action == "resume":
            guard, text, opening, subject = held
            if not guard.is_set() and not guard.submitted:
                guard.set()
                self._response_started(candidate_frame=opening)
                self.response_guard.view_time = guard.view_time
                # 尚未领取的任务由新游标接手，后一句的冻结权也要一起交接。
                self.interruption.hold_resume(self.response_guard, following)
                with bind_intent(guard.intent):
                    self._activate_phone(text, resumed=subject, plan=guard.work_plan)

    def _decide_phone(self, utterance, text, reason):
        """整句优先处理停播和续播。插话可以接管前台，不能隐式暂停或取消后台任务。"""
        candidate = utterance.response_sequence in self._phone_candidates
        if not_addressed(text):
            if candidate:
                self._resolve_candidate(utterance.response_sequence, False)
            else:
                self._response_decided(utterance, "block")
            self.counters["phone_background_ignored"] += 1
            return
        original_text, text = text, request_text(text)
        stop = playback_stop(text, interrupting=candidate and utterance.overlap, mobile=True)
        changed, retire = followup_request(text, suspended=bool(self.interruption.saved))
        stale = time.monotonic() - utterance.ended_at > 15
        related = ""
        if candidate:
            active = "" if stale else self.interruption.playback_action(utterance.response_sequence, text)
            if active == "pause":
                self._resolve_candidate(utterance.response_sequence, True, question=True)
                self.callbacks.on_user_transcript(original_text)
                self.counters["transcriptions"] += 1
                self.counters["phone_playback_pauses"] += 1
                return
            stop = stop or active == "decline"
            action = self.interruption.control(text)
            if not action and self.interruption.echoes_offer(text):
                self._resolve_candidate(utterance.response_sequence, False)
                return
            if action == "clarify":
                # 保留最早断点，短片段及无法发出澄清的会话只恢复原提示，绝不借机提交后台控制。
                issue = getattr(self.phone_work, "clarify_query", None)
                brief = self._phone_candidates[utterance.response_sequence] is _CONTROL_ONLY
                if stale or brief or self._phone_questions or not callable(issue) or not (plan := issue(text)):
                    self._resolve_candidate(utterance.response_sequence, False)
                    return
                self._resolve_candidate(utterance.response_sequence, True, question=True)
                self.callbacks.on_user_transcript(original_text)
                self.counters["transcriptions"] += 1
                self._response_started(candidate_frame=None)
                self._activate_phone(text, plan=plan)
                return
            if (self._phone_candidates[utterance.response_sequence] is _CONTROL_ONLY
                    and not action and active != "decline"):
                self._resolve_candidate(utterance.response_sequence, False)
                return
            if action and not stale and not stop:
                following = self.interruption.following(utterance.response_sequence)
                self._resolve_candidate(utterance.response_sequence, True)
                self.callbacks.on_user_transcript(original_text)
                self.counters["transcriptions"] += 1
                self._phone_control(action, following=following)
                return
            guard = self.response_guard
            if (not (stale or stop or changed or self._phone_questions) and len(self._phone_candidates) == 1
                    and isinstance(guard, PhoneGuard) and (guard is self.interruption.answer
                    or guard in self.interruption.reviews.get(utterance.response_sequence, ()))):
                now = self.interruption.clock()
                related = fact_followup(text, guard.heard_relation(now), now)
            addressed = (stop or related or directed_turn(text) or recall_request(text) or self.playback_history.find(text) is not None
                         or self.playback_history.brand_reference(text)
                         or self.playback_history.products.follows(text))
            if not addressed and self.phone_work and text and not stale:
                from .phone_plan import plan_turn
                follows = getattr(self.phone_work, "follows", None)
                addressed = plan_turn(text) is not None or callable(follows) and follows(text) is True
            if stale or not addressed:
                self._resolve_candidate(utterance.response_sequence, False)
                return
            opening = self._resolve_candidate(utterance.response_sequence, True, question=not (stop or retire))
        else:
            opening = _OpeningFrame(self.turn_jpeg, self.response_guard.frame_permissions)
            if not (stale or stop or changed):
                related = fact_followup(text, self.response_guard.prior_relation, self.interruption.clock())
        residual = utterance.overlap and not stop and not candidate and text and not stale
        feedback = residual and _tail_feedback(text)
        overlapped = residual and (feedback or not visual_turn(text))
        # 旧声在 VAD 达到开口时已经完整送达，既没有需要恢复的任务，也不能让短暂回采吞掉一整句。
        tail = (overlapped and utterance.clean_tail and not feedback and not retire and not changed
                and (related or _tail_question(text)))
        if stale or not text or (overlapped and not tail):
            self._response_decided(utterance, "block")
            if stale:
                self.counters["stale_rejected"] += 1
                self._notify("rejected", {"code": "stale_speech"})
            elif not text:
                self.counters["quality_rejected"] += 1
                self.counters["quality_" + reason] += 1
                if not utterance.overlap and reason not in {"noise_transcription", "no_speech", "no_transcription",
                                                           "repetitive_transcription"}:
                    self._notify_unclear_speech(utterance, reason)
            else:
                self.counters["playback_rejected"] += 1
            return
        if stop or retire:
            if self.phone_work:
                self.phone_work.retract()
            self._clear_phone()
            self._finish_phone_visual("stopped")
            self.response_policy = "block"
            self.visual_intent = self.greeting = None
            if self.on_playback_stop:
                self.on_playback_stop()
            self.counters["phone_playback_stops"] += 1
            self._notify("playback_stopped", {})
            if stop:
                self.callbacks.on_user_transcript(original_text)
                return
        self.callbacks.on_user_transcript(original_text)
        self.counters["transcriptions"] += 1
        self._last_recognition_notice = float("-inf")
        if tail:
            self.counters["phone_playback_tail_questions"] += 1
            self._activate_phone(text, dialogue_only=True, related=related)
            return
        question = changed or text
        guard = self.response_guard
        if candidate and guard.suspended and guard.interruptible and not guard.submitted:
            # 仅对尚未领取的计数和查询重排原请求，已领取的工作由原协程或语音队列接回。
            waiting_count = guard.topic == "count" and self._prepared_reply and self._prepared_reply[2] is guard
            waiting_search = guard.topic == "search" and self._label_request and self._label_request[1] is guard
            if (guard.topic == "reply" and not guard.brand_inflight) or waiting_count or waiting_search:
                original = _OpeningFrame(self.turn_jpeg, guard.frame_permissions)
                self._shelved_question = (guard, self._phone_text, original, self.visual_subject)
                guard.protect(seconds=90)
        if candidate and (self._phone_questions or (guard.preparing() and not guard.suspended)):
            if len(self._phone_questions) >= 6:
                self.counters["phone_followups_full"] += 1
                self._notify("reply_audio_failed", {"code": "followup_full"})
                return
            self._phone_questions.append((question, opening, time.monotonic(), suggestion(question)))
            self.counters["phone_followups_queued"] += 1
            return
        if candidate or changed:
            self._response_started(candidate_frame=opening)
            self.counters["phone_followups_queued"] += 1
        self._activate_phone(question, related=related)
        if (not changed and self.visual_intent and self.visual_intent[1] == "brand" and self.turn_jpeg
                and not self.response_guard.manual and self.response_guard.work_plan is None):
            from .phone_brand import brand_question
            self.response_guard.brand_requested = brand_question(text)

    def _response_discarded(self, sequence, code):
        """短候选只统计；长句保持禁猜并明确拒绝，不取消已有大脑任务。"""
        with self.lock:
            if code in ("short_noise", "playback_noise"):
                self.counters[code + "_ignored"] += 1
                return
            if sequence in self._phone_candidates:
                self._resolve_candidate(sequence, False)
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
            if (utterance.response_sequence != self.response_sequence
                    and utterance.response_sequence not in self._phone_candidates):
                if count:
                    self.counters["superseded_transcriptions"] += 1
                return False
            return True

    def _can_review_phone_stop(self, utterance, guard):
        """持锁确认原答已有声音且仍能续播。后一句可能补充否定，只让最新候选尝试改判。"""
        return (self.current(utterance.generation) and time.monotonic() - utterance.ended_at <= 15
                and utterance.response_sequence in self._phone_candidates
                and utterance.response_sequence == self._candidate_serial
                and (self.response_guard is guard or guard in self._phone_playing) and isinstance(guard, PhoneGuard)
                and guard.visual and not guard.is_set() and not guard.suspended and 0 < guard.consumed < guard.submitted)

    def _review_phone_stop(self, utterance, segments, reason):
        """对播放中的独立短句做有限重听。近音歧义需两次同文确认，旧答播完或换代即放弃。"""
        if not self.perception_only or not utterance.overlap or len(utterance.samples) > 3 * 16000:
            return None
        target = phone_stop_review_target(segments, reason)
        ambiguous = ambiguous_playback(segments, reason)
        if not target and not ambiguous:
            return None
        with self.lock:
            # 后一句可能正在生成，实际出声的仍是上一个已交付的回答。
            guard = next((g for g in self._phone_playing if not g.suspended and 0 < g.consumed < g.submitted),
                         self.response_guard)
            if not self._can_review_phone_stop(utterance, guard):
                return None
            self.counters["phone_stop_reviews"] += 1
            if ambiguous:
                target = "停止播报"
                self.counters["phone_stop_ambiguous_reviews"] += 1
        for padding in ((0, 9600) if ambiguous else (0,)):
            samples = np.pad(utterance.samples, (padding, 0)) if padding else utterance.samples
            second = self.decoder.transcribe(samples, playback_review=True)
            text = confirmed_text(second)
            with self.lock:
                if (not text or len(second) != 1 or normalize_transcript(text) != target
                        or ((not ambiguous or padding) and second[0]["avg_logprob"] <= segments[0]["avg_logprob"])
                        or not self._can_review_phone_stop(utterance, guard)):
                    self.counters["phone_stop_review_rejected"] += 1
                    return None
        # 正式提交前还要在同一把锁下检查，不能因重听结束后的线程切换误停下一个问题。
        return text, guard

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

    def take_prepared_reply(self, expected_guard=None):
        """只领取指定话轮的结论，迟到的查图协程不能取走刚入队的插话答案。"""
        with self.lock:
            if expected_guard is not None and self.response_guard is not expected_guard:
                return None
            result, self._prepared_reply = self._prepared_reply, None
            if result and self.current(self.generation) and result[2] is self.response_guard and not result[2].is_set():
                return result
            return None

    def take_label_request(self):
        """供独立识别协程取走一次请求，不占用 Whisper 或 VAD 线程。"""
        with self.lock:
            if self._label_request and self.interruption.awaiting_resume(self._label_request[1]):
                return None
            request, self._label_request = self._label_request, None
            if (request and self.current(self.generation) and request[1] is self.response_guard
                    and not request[1].is_set()):
                request[1].interruptible = True
                return request

    def finish_label(self, request, evidence):
        """后台识别完成后再次核对代次和停止标记，迟到的网络结果不能跨话轮播放。"""
        sequence, guard, fields, _ = request
        with self.lock:
            if not self.current(self.generation) or guard.is_set():
                return False
            # 文字已核对，音频可能还需数秒才会入队。保留可打断状态到播放完成。
            guard.interruptible = True
            if self.response_guard is not guard:
                if guard in self._phone_playing:
                    self._shelved_label = (sequence, evidence.text, guard)
                    guard.protect(seconds=90)
                    self.counters["phone_label_deferred"] += 1
                return False
            known = bool(fields) and all(field in evidence.labels for field in fields)
            self.counters["phone_label_read" if known else "phone_label_uncertain"] += 1
            self._prepared_reply = (sequence, evidence.text, guard)
            self.note_phone_visual(sequence, "caption")
            if self.phone_observed(guard, evidence.text):
                self._prepared_reply = None
                return False
            return True

    def take_resumed_label(self):
        """原检索只发一次，迟到的结论必须等到确认后才能显示和播报。"""
        with self.lock:
            reply = self._shelved_label
            if not reply or reply[2].suspended or reply[2].paused:
                return None
            self._shelved_label = None
            if self.current(self.generation) and not reply[2].is_set():
                if reply[2].work_plan is not None and self.phone_work:
                    # 复合问题的原图已查完。只恢复待提交的下半句，不再请求原图或播两次结果。
                    old = reply[2]
                    self.phone_work.observe(old, reply[1])
                    old.set()
                    self._response_started(candidate_frame=_OpeningFrame(None, old.frame_permissions))
                    self.response_guard.work_plan, old.work_plan = old.work_plan, None
                    self._ready_work(self.response_guard, reply[1])
                    return None
                return reply
            return None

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
        """在原 PCM 上复核短停词、文档格式和设备名近音，只有重解码明确听出目标才采纳。"""
        key = normalize_transcript(text)
        stop_candidate = re.fullmatch("听{2,4}", key)
        word_candidate = '味的' in key and '文档' in key and not utterance.overlap
        if not (stop_candidate or word_candidate):
            if (self.perception_only and self.phone_work is not None
                    and isinstance(self.decoder, WhisperProcess) and self.decoder.mobile
                    and 4800 <= len(utterance.samples) <= 144000):
                from .phone_hearing import confirms_reading, proposed_reading, quantity_question, same_quantity_question
                if candidate := proposed_reading(text, overlap=utterance.overlap):
                    # 只送原声和词表开关。不把候选句、数值、文件或用户信息送进第二次识别。
                    second = confirmed_text(self.decoder.transcribe(utterance.samples, device_review=True))
                    if confirms_reading(candidate, second):
                        self.counters["phone_device_review_confirmed"] += 1
                        return second
                elif (not utterance.overlap and self.decoder.phone_short
                      and (question := quantity_question(text))):
                    independent, segments = self.decoder.check_question(utterance.samples)
                    second = confirmed_text(segments)
                    if same_quantity_question(question, independent, second):
                        self.counters["phone_device_question_confirmed"] += 1
                        return second
            return text
        if len(utterance.samples) > 187200:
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
            self._clear_phone()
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
        gate = None
        if self.perception_only and isinstance(self.decoder, WhisperProcess):
            from .phone_voice_gate import PlaybackSpeech
            try:
                gate = PlaybackSpeech()
                self.segmenter.playback_confirm = gate.confirms
                self.counters["phone_playback_vad_ready"] += 1
            except Exception:
                # 旧安装或校验失败时仍保留 WebRTC 开口与整句转写，不能让升级锁死语音。
                self.counters["phone_playback_vad_unavailable"] += 1
        previous = -1
        while not self.stopped.is_set():
            try:
                generation, samples, overlap, ended_at = self.audio.get(timeout=.1)
            except queue.Empty:
                continue
            if not self.current(generation):
                continue
            # 采集回调共享下方的锁，模型推理只能在持锁前完成。
            if gate is not None:
                try:
                    if generation != previous:
                        gate.reset()
                    gate.feed(samples, ended_at)
                except Exception:
                    gate = self.segmenter.playback_confirm = None
                    self.counters["phone_playback_vad_failed"] += 1
            try:
                with self.lock:
                    if not self.current(generation):
                        continue
                    if generation != previous:
                        self.segmenter.reset()
                        previous = generation
                    results = self.segmenter.feed(samples, overlap, ended_at)
                    for (pcm, blocked, ended), sequence, clean_tail in zip(
                            results, self.segmenter.completed_sequences, self.segmenter.completed_tails, strict=True):
                        if not self.current(generation):
                            break
                        self.sequence += 1
                        identifier = f"{self.session}:{self.sequence}"
                        self.counters["utterances"] += 1
                        self.utterances.put_nowait(Utterance(identifier, generation, ended, pcm, blocked, sequence, clean_tail))
            except queue.Full:
                self._fail("utterance_overflow")
            except Exception:
                self._fail("vad_error")

    def _decode_turn(self, utterance):
        """只在手机语音用短句分支，命中时不伪造 Whisper 的质量字段。"""
        mobile = self.perception_only and isinstance(self.decoder, WhisperProcess)
        if mobile and self.decoder.phone_short:
            with self.lock:
                controls = bool(self.interruption.saved and utterance.response_sequence in self._phone_candidates)
            short, segments = self.decoder.phone_turn(utterance.samples, controls=controls)
            if short:
                self.counters["phone_short_confirmed"] += 1
                return short, None, []
        else:
            segments = self.decoder.transcribe(utterance.samples)
        text, reason = transcription_quality(segments)
        if (mobile and reason in (None, "low_confidence") and len(segments) == 1
                and len(utterance.samples) <= 64000):
            first = segments[0]
            hint = first.get("phone_hint")
            if isinstance(hint, str) and hint.startswith("control:"):
                corrected = self._review_control(utterance, text, reason, first)
                return (corrected, None, segments) if corrected else (text, reason, segments)
            if text:
                if hint in ("model", "pad", "phone"):
                    text = self._review_product(utterance, text, first)
                else:
                    text = self._review_count(utterance, text, first)
            elif (reason == "low_confidence" and -.98 <= first["avg_logprob"]
                  and first["no_speech_prob"] <= .12 and first["compression_ratio"] <= MAX_COMPRESSION_RATIO
                  and len(first["text"]) <= 24):
                # 首遍未过质量门槛时，只可能恢复完整的本地数列，禁止恢复控制、联网或其他请求。
                text = self._review_count(utterance, first["text"], first, weak=True)
                if text:
                    reason = None
        return text, reason, segments

    def _review_control(self, utterance, text, reason, first):
        """仅在已有可恢复断点且用户已听到续问时复听。三次听辨须同意方向和显式终点。"""
        if (reason not in (None, "low_confidence") or first["no_speech_prob"] > .15
                or first["compression_ratio"] > MAX_COMPRESSION_RATIO or first["avg_logprob"] < -1.1):
            return None
        hint = first["phone_hint"]
        if control_hint(first["text"]) != hint:
            return None
        with self.lock:
            flow = self.interruption
            prompt = flow.prompt
            if (utterance.response_sequence not in self._phone_candidates or not prompt or not prompt.consumed
                    or prompt.is_set() or not self._current_utterance(utterance, count=False)
                    or flow.control(text) or not flow.saved):
                return None
            saved = flow.saved[0]
            if not saved.suspended or not saved.recoverable() or saved.topic != "count":
                return None
            if (hint.startswith("control:end:")
                    and saved.count_sequence.split("、")[-1] != hint.removeprefix("control:end:") + "。"):
                return None
            self.counters["phone_control_reviews"] += 1
        second = self.decoder.transcribe(utterance.samples, control_review=True)
        result = confirmed_text(second)
        threshold = -.65 if hint.startswith("control:end:") else -.60
        if (not result or len(second) != 1 or second[0]["avg_logprob"] < threshold
                or control_hint(result) != hint):
            return None
        with self.lock:
            decision = "decline" if hint == "control:decline" else "resume"
            if (flow is self.interruption and flow.prompt is prompt and not prompt.is_set()
                    and self._current_utterance(utterance, count=False)
                    and flow.control(result) == decision and flow.saved and flow.saved[0] is saved
                    and saved.suspended and saved.recoverable()):
                self.counters["phone_control_review_confirmed"] += 1
                return result
        return None

    def _review_product(self, utterance, text, original):
        """两套识别都保留指代和产品线索才允许复听。只有再次听清独立问句才走常规授权。"""
        key = visual_key(text).translate(str.maketrans("這個號", "这个号"))
        hint = original.get("phone_hint")
        if hint == "model" and re.fullmatch(r"(?:这[这个]?|[就究]的)是(?:准备|[审神水什][美么尾])型号[呢啊呀]?", key):
            target = r"这个?是什么型号"
        elif hint == "pad" and re.fullmatch(r"这(?:个)?是(?:什么|神的)手[钉丁顶订冰兵饼丙柄机][呢啊呀]?", key):
            target = r"这个?是什么手柄"
        elif hint == "phone" and re.fullmatch(r"(?:这[台部个]|[角叫]度)手机是[哪那](?:一款|个型号)[呢啊呀]?", key):
            target = r"这[台部个]手机是哪(?:一款|个型号)"
        else:
            return text
        if (label_fields(text) and not (hint == "pad" and "手机" in key)) or not self._current_utterance(
                utterance, count=False):
            return text
        self.counters["phone_product_reviews"] += 1
        segments = self.decoder.transcribe(utterance.samples, product_review=True)
        second = confirmed_text(segments)
        if not second or len(segments) != 1 or segments[0]["avg_logprob"] < -.62:
            return text
        heard = visual_key(second).translate(str.maketrans("這個號", "这个号"))
        if re.fullmatch(rf"{target}[呢啊呀]?", heard) and label_fields(second) == ("model",):
            self.counters["phone_product_review_confirmed"] += 1
            return second
        return text

    def _review_count(self, utterance, text, original, *, weak=False):
        """数列的近音只触发原音重听。整句明确、端点和方向一致且分数改善才改判。"""
        fallback = None if weak else text
        key = number_key(text)
        with self.lock:
            saved = self.interruption.saved
            counting = (saved and getattr(saved[0], "topic", "") == "count"
                        and utterance.response_sequence in self._phone_candidates)
        assisted = False
        if not weak and counting and key in {"继续输", "继续书", "接着输", "接着书"}:
            expected = key[:-1] + "数"
        elif weak or not number_answer(text):
            # 沿用短数列唯一的完整语法，允许礼貌前缀和速度词。这里的替换只决定要不要重听。
            normalized = count_review_key(text)
            expected = number_answer(normalized) if "数到" in normalized else ""
            if not expected and original.get("phone_hint"):
                expected = corroborated_count(text, original["phone_hint"])
                assisted = True
        else:
            return fallback
        if not expected or not self._current_utterance(utterance, count=False):
            return fallback
        self.counters["phone_count_reviews"] += 1
        second = self.decoder.transcribe(utterance.samples, number_review=True)
        result = confirmed_text(second)
        if (not result or len(second) != 1 or second[0]["avg_logprob"] <= original["avg_logprob"]
                or (assisted and second[0]["avg_logprob"] < -.60)
                or (weak and second[0]["avg_logprob"] < -.70)):
            return fallback
        heard = number_key(result)
        if expected.endswith("数"):
            confirmed = heard == expected
        else:
            confirmed = "数到" in heard and number_answer(heard) == expected
        if confirmed:
            self.counters["phone_count_review_confirmed"] += 1
            return result
        return fallback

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
                text, reason, segments = self._decode_turn(utterance)
                reviewed = self._review_phone_stop(utterance, segments, reason) if segments else None
                if not reviewed and text:
                    text = self._verify_homophone(utterance, text)
                if not reviewed and text is None:
                    text = self._retry_visual_question(utterance, segments, reason)
                # 转写工作线程负责 CPU 编码。排队与声卡锁只在拿到建议后短暂持有，候选作废则丢弃。
                proposal = propose(text) if self.perception_only and text and not reviewed else None
                with self.lock:
                    if not self._current_utterance(utterance):
                        continue
                    if self.perception_only:
                        if reviewed:
                            confirmed, guard = reviewed
                            if self._can_review_phone_stop(utterance, guard):
                                self.counters["phone_stop_review_confirmed"] += 1
                                text = confirmed
                            else:
                                self.counters["phone_stop_review_rejected"] += 1
                        with bind_intent(proposal):
                            self._decide_phone(utterance, text, reason)
                        continue
                    stop = playback_stop(text)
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
                    visual_key_text = visual_question_key(text)
                    if utterance.overlap and not visual_key_text:
                        self.counters["playback_rejected"] += 1
                        self._response_decided(utterance, "block")
                        if route_task(text):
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
                    if perception_request(text):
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
                if utterance.overlap:
                    self._response_decided(utterance, "allow")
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
                        **({'brain_model': self.brain_model} if self.task_manager is not None else {}),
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
                        from src.brain.agent.production import JACBrainTaskRunner
                        runner = JACBrainTaskRunner(self.brain_url, model=self.brain_model)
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
