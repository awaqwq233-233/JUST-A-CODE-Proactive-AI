"""方案 B 生产客户端：固定 Gateway 协议、原生音频与受控会话重建。"""

from __future__ import annotations

import asyncio
from collections import Counter, deque
import json
from pathlib import Path
import queue
import threading
import time

import numpy as np
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from . import realtime_protocol as protocol
from .media import LiveDevices

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PROMPT = (
    "你是 J.A.C. 本地私人助手。用简短自然的中文回答用户刚问的问题，答完就停。"
    "问候只回应问候。安静、杂音、背景人声和镜头变化时保持聆听。"
    "用户明确问画面时才讲所见。问物品只说名称，问品牌只说可辨认的商标，"
    "看不清就说看不清。只有问整个画面才描述环境。不重复，不编造操作。"
    "要求实时汇报时先用一句话描述此刻动作，随后只说观察到的变化，画面未变时保持聆听。"
    "感知回复本身不执行电脑操作；只有明确启用的任务通道能执行已支持任务，云端尚未接入。"
)
TASK_PROMPT = (
    "本地大脑已支持查询本机时间、电池、CPU、内存，明确的联网搜索，"
    "以及打开白名单应用、明确网址和在指定目录按文件名搜索文件，并保存实际结果。"
    "这些明确指令由本地转写旁路交给大脑执行。遇到此类请求请简短说明交给大脑处理，"
    "不要猜测状态数字，不声称已经完成。实际结果由程序通过原生语音播报，完整内容保留在界面和文件。"
    "不要输出内部控制令牌。其他问题自然回应。"
)


class GatewayCallbacks:
    """轻量回调契约；重工作由调用者转交后台线程。"""

    def on_state(self, state, info=None):
        """接收 connecting/ready/reconnecting/closed/error 状态。"""

    def on_text_delta(self, text):
        """接收独立的文本增量。"""

    def on_listen(self):
        """接收模型聆听状态，不把它当成上行节拍控制。"""

    def on_audio_chunk(self, pcm_bytes):
        """接收原生 24k mono float32 音频已入播放队列的通知。"""

    def on_error(self, error):
        """接收异常类型或经校验的协议错误。"""

    def on_user_transcript(self, text):
        """接收已核验的转写，包括仅允许停止播放或视觉问答的插话。"""

    def on_task_event(self, state, detail):
        """接收大脑任务状态；完成事件含真实本机报告路径。"""


class GatewayClient:
    """支持 asyncio 或线程启动；重连期间明确暂停设备并恢复有限上下文。"""

    def __init__(self, *, url="ws://127.0.0.1:8006", ref_audio_path=None,
                 system_prompt=DEFAULT_PROMPT, callbacks=None, consent_devices=False,
                 input_device=None, output_device=None, camera=0, video_fps=5,
                 video_enabled=True, mic_gain=1.0, session_seconds=240,
                 context_provider=None, device_factory=LiveDevices, retry_limit=3, drain_seconds=8,
                 transcription_enabled=False, whisper_model_dir=None,
                 brain_url="http://127.0.0.1:12345", pipeline_factory=None, task_submitter=None,
                 memory_provider=None, phone_usb=False):
        """仅配置客户端，不打开设备；默认在视频会话上限前 60 秒主动重建。"""
        self.url = protocol.gateway_url(url, "video")
        if not 5 <= session_seconds <= 240 or retry_limit < 0:
            raise ValueError("会话轮换须为 5–240 秒，重试次数不能为负数")
        if not 0 <= drain_seconds <= 10:
            raise ValueError("尾部接收窗口须为 0–10 秒")
        self.ref_audio_path = Path(ref_audio_path or ROOT / "voices/silverwalf_voice.wav")
        self.system_prompt, self.context_provider = system_prompt, context_provider
        self.phone_usb = phone_usb
        if phone_usb:
            from .phone_media import PhoneDevices
            if not video_enabled:
                raise ValueError("手机 USB 模式需要同时启用后摄和麦克风")
            if device_factory is LiveDevices:
                device_factory = PhoneDevices
        if transcription_enabled and not phone_usb and system_prompt == DEFAULT_PROMPT:
            self.system_prompt = DEFAULT_PROMPT.replace(
                "感知回复本身不执行电脑操作；只有明确启用的任务通道能执行已支持任务，云端尚未接入。", TASK_PROMPT)
        self.transcription_enabled, self.whisper_model_dir = transcription_enabled, whisper_model_dir
        self.brain_url, self.pipeline_factory = brain_url, pipeline_factory
        self._pipeline = None
        self.task_submitter = task_submitter
        self._speech = None
        self._listening = False
        self._last_assistant_output = 0.0
        self.callbacks = callbacks or GatewayCallbacks()
        self.consent_devices = consent_devices
        self.device_kwargs = dict(input_device=input_device, output_device=output_device,
                                  camera=camera, fps=video_fps, mic_gain=mic_gain,
                                  video_enabled=video_enabled)
        self.device_factory, self.session_seconds, self.retry_limit = device_factory, session_seconds, retry_limit
        self.drain_seconds = drain_seconds
        self._devices = None
        self._thread = self._loop = self._task = None
        self._stop = threading.Event()
        self._listen_requested = threading.Event()
        self._visual_upgrade_notified = False
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self._reply = self._pending_text = ""
        self._recent = deque(maxlen=8)
        self._costs = deque(maxlen=3000)
        self._stats = Counter()
        self.last_error = None
        self.memory_provider = memory_provider
        self.memory = None
        self._memory_refresh = threading.Event()

    def memory_changed(self, revision, invalidated):
        """撤销旧记忆关联输出；已注入旧事实时在唯一 WS 循环受控轮换。"""
        if invalidated and self._speech is not None:
            self._speech.cancel()
        if invalidated:
            self._memory_refresh.set()
            pipeline = self._pipeline
            if pipeline is not None:
                with pipeline.lock:
                    pipeline.memory_invalidated = True
                    pipeline.response_guard.set()
                    pipeline.response_policy = 'block'

    async def _close_session(self, ws, receiver, reason) -> None:
        """保留唯一接收器直到关闭确认，避免提前断链令 Worker 收尾与重启冲突。"""
        try:
            if not receiver.done():
                await ws.send(json.dumps({"type": "session.close", "reason": reason}))
            await asyncio.wait_for(asyncio.shield(receiver), 35)
            # 固定版本会先发关闭事件再收尾；WS 关闭并不等于 C++ 已完全释放。
            await asyncio.wait_for(ws.wait_closed(), 5)
            await asyncio.sleep(1)
        except (ConnectionClosed, OSError, TimeoutError):
            with self._lock:
                self._stats["close_handshake_failures"] += 1
            raise
        with self._lock:
            self._stats["close_handshakes"] += 1

    async def _init_message(self, voice) -> dict:
        """每次建会话重新注入用户提供的上下文和有界助手历史，不伪造用户转写。"""
        if self._memory_refresh.is_set():
            self._recent.clear()
            self._pending_text = ''
            self._memory_refresh.clear()
        extra = await asyncio.to_thread(self.context_provider) if self.context_provider else ""
        if self.memory is not None and not self.memory.ready.is_set():
            await asyncio.to_thread(self.memory.ready.wait, 3)
            extra = await asyncio.to_thread(self.context_provider) if self.context_provider else ''
        recent = "\n".join(self._recent)[-2000:]
        prompt = self.system_prompt
        if extra:
            prompt += "\n用户档案与已确认上下文：\n" + str(extra)[-2000:]
        if recent:
            prompt += "\n近期助手输出（仅助手历史，不是用户原话）：\n" + recent
        return protocol.build_init(prompt, voice)

    def _remember_text(self) -> None:
        """将已接收的助手文本放入内存环形缓冲，不保存音视频或推测用户原话。"""
        if self._pending_text.strip():
            self._recent.append(self._pending_text[-2000:])
        self._pending_text = ""

    def _deliver_output(self, kind, value, devices, guard=None, *, complete=False):
        """只交付已放行普通回复或已核验任务结果，取消块不进入播放队列。"""
        if self._stop.is_set() or (guard is not None and guard.is_set()):
            return
        if kind == "text":
            self._pending_text = (self._pending_text + value)[-2000:]
            with self._lock:
                self._reply = (self._reply + value)[-8192:]
            self.callbacks.on_text_delta(value)
        else:
            if complete and hasattr(devices, "enqueue_complete_reply"):
                devices.enqueue_complete_reply(value, guard)
            elif guard is not None and (self._pipeline is not None or hasattr(devices, 'enqueue_task_output')):
                devices.enqueue_task_output(value, guard)
            else:
                devices.enqueue_output(value)
            with self._lock:
                self._stats["native_audio_samples"] += len(value)
            self.callbacks.on_audio_chunk(value.tobytes())

    async def _receive(self, ws, devices, costs, gate=None, visual=None) -> str:
        """独立收取文本和原生音频；忽略视频双工中非可靠的 response.done。"""
        from .response_gate import ResponseGate
        gate = gate or ResponseGate(self._pipeline, self.callbacks, request_listen=self._listen_requested.set)
        gate_counts = Counter()
        while True:
            if self._speech is not None and hasattr(self._pipeline, "take_greeting"):
                greeting = self._pipeline.take_greeting()
                if greeting:
                    sequence, text, guard = greeting
                    self._deliver_output("text", text, devices, guard)
                    self._speech.offer_reply(f"greet:{sequence}", text, guard)
            for kind, value, guard in gate.poll(suppress=visual is not None and visual.suppress_ordinary()):
                if visual is None or not visual.suppress_ordinary():
                    self._deliver_output(kind, value, devices, guard)
            with self._lock:
                self._stats.update({"ordinary_" + key: value - gate_counts[key]
                                    for key, value in gate.counters.items()})
            gate_counts = gate.counters.copy()
            try:
                event = protocol.check_event(await asyncio.wait_for(ws.recv(), .1))
            except TimeoutError:
                continue
            if event["type"] == "session.closed":
                self._remember_text()
                return event.get("reason", "unknown")
            if event["type"] == "task.speech":
                if self._speech is not None and not self._stop.is_set():
                    job = self._speech.event(event)
                    if job:
                        self._deliver_output("audio", np.concatenate(job.pcm), devices,
                                             job.cancellation, complete=True)
                continue
            if event["type"] == "visual.reply" and visual is not None:
                empty = (event.get('state') == 'empty' and visual.pending == event.get('id')
                         and visual.pending is not None and not visual.guard.is_set()
                         and time.monotonic() - visual.last_request <= 12)
                caption = visual.caption(event)
                if caption and not self._stop.is_set():
                    self._deliver_output("text", caption, devices, visual.guard)
                    gate.responded = True
                    self._speech.offer_reply(event["id"], caption, visual.guard)
                    with self._lock:
                        self._stats["visual_captions"] += 1
                elif empty and not self._stop.is_set() and not visual.guard.is_set():
                    if not visual.retry_empty and not gate.notified:
                        gate.notified = True
                        self.callbacks.on_task_event('visual_unclear', {})
                        self._speech.offer_reply(event["id"], '这一帧没有取得清楚的描述。', visual.guard)
                    with self._lock:
                        self._stats["visual_empty"] += 1
                continue
            if event["type"] != "response.output.delta":
                continue
            kind = event.get("kind")
            if kind == "listen":
                gate.listening()
                self._listening = True
                self._remember_text()
                self.callbacks.on_listen()
            elif kind == "text":
                text = event.get("text")
                if not isinstance(text, str):
                    raise ValueError("文本增量缺少 text")
                speech_id = event.get("task_speech_id")
                if speech_id is not None:
                    if self._speech is None or not self._speech.text_delta(speech_id, text):
                        continue
                    if not speech_id.startswith(('visual:', 'greet:')):
                        self._deliver_output("text", text, devices)
                else:
                    if visual is not None and visual.suppress_ordinary():
                        continue
                    self._listening = False
                    self._last_assistant_output = time.monotonic()
                    for kind, value, guard in gate.offer("text", text):
                        self._deliver_output(kind, value, devices, guard)
            elif kind == "audio":
                samples = protocol.decode_pcm(event["audio"])
                speech_id = event.get("task_speech_id")
                guard = None
                if speech_id is not None:
                    guard = self._speech.audio(speech_id, samples) if self._speech is not None else None
                    if guard is None:
                        continue
                else:
                    if visual is not None and visual.suppress_ordinary():
                        continue
                    self._listening = False
                    self._last_assistant_output = time.monotonic()
                outputs = [("audio", samples, guard)] if speech_id is not None else gate.offer("audio", samples)
                for kind, value, guard in outputs:
                    self._deliver_output(kind, value, devices, guard)
            else:
                raise ValueError("未知输出类型")
            metrics = event.get("metrics") or {}
            cost = metrics.get("cost_all_ms", metrics.get("wall_clock_ms"))
            key = event.get("input_id") or event.get("response_id") or metrics.get("chunk_index")
            if isinstance(cost, (int, float)) and np.isfinite(cost) and cost > 0 and key is not None:
                costs[str(key)] = max(float(cost), costs.get(str(key), 0))

    async def _session(self, voice) -> None:
        """等待排队与初始化后启动设备，固定一秒推流，在轮换前收尾并清理。"""
        devices = self.device_factory(**self.device_kwargs)
        self._devices = devices
        costs = {}
        try:
            async with connect(self.url, proxy=None, max_size=32 * 1024 * 1024,
                               open_timeout=20, close_timeout=5) as ws:
                receiver = None
                initialized = closed = False
                try:
                    events = Counter()
                    await protocol.receive_until(ws, "session.queue_done", 120, events)
                    init = await self._init_message(voice)
                    await ws.send(json.dumps(init, ensure_ascii=False))
                    initialized = True
                    created = await protocol.receive_until(ws, "session.created", 120, events)
                    if created.get("mode") != "full_duplex" or not created.get("session_id"):
                        raise ValueError("Gateway 未创建有效全双工会话")
                    protocol.require_voice_condition(created, init)
                    if self._speech is not None:
                        protocol.require_task_speech(created)
                        if self.phone_usb and (created.get("capabilities") or {}).get("visual_reply") != 1:
                            raise ValueError("手机视觉问答需要支持 visual_reply 的固定后端")
                    self._listening = False
                    self._last_assistant_output = time.monotonic()
                    self._listen_requested.clear()
                    if self._pipeline is not None:
                        self._pipeline.begin_session()
                        if self.phone_usb:
                            self._pipeline.frame_at = devices.frame_at
                        devices.audio_tap = self._pipeline.offer_audio
                    startup = asyncio.create_task(asyncio.to_thread(devices.start))
                    try:
                        await asyncio.shield(startup)
                    except asyncio.CancelledError:
                        # to_thread 不能抢占设备启动，等它返回后再完整释放。
                        await startup
                        raise
                    await asyncio.to_thread(devices.camera_ready.wait, 8)
                    if getattr(devices, "disconnected", False):
                        raise ConnectionError(devices.error)
                    if devices.error or (self.device_kwargs["video_enabled"] and not devices.captured_frames):
                        raise RuntimeError(devices.error or "摄像头无画面")
                    with self._lock:
                        self._stats["sessions_started"] += 1
                    from .response_gate import ResponseGate
                    from .visual_reply import VisualReply
                    gate = ResponseGate(self._pipeline, self.callbacks, request_listen=self._listen_requested.set)
                    focus = (created.get("capabilities") or {}).get("visual_focus") == 1
                    visual = (VisualReply(self._pipeline, focus=focus) if self.device_kwargs["video_enabled"] and self._speech is not None and
                              (created.get("capabilities") or {}).get("visual_reply") == 1 else None)
                    if (self.device_kwargs['video_enabled'] and self._speech is not None and (visual is None or not focus)
                            and not self._visual_upgrade_notified):
                        self._visual_upgrade_notified = True
                        self.callbacks.on_task_event('visual_upgrade', {})
                    receiver = asyncio.create_task(self._receive(ws, devices, costs, gate, visual))
                    self.callbacks.on_state("ready")
                    self._ready.set()
                    stream_start = None
                    for index in range(self.session_seconds):
                        if self._memory_refresh.is_set():
                            break
                        try:
                            chunk = await asyncio.to_thread(devices.audio.get, True, 3 if self.phone_usb else 2)
                        except queue.Empty:
                            if self.phone_usb:
                                raise ConnectionError(devices.error or "手机采集超时，请检查 USB 连接") from None
                            raise
                        if getattr(devices, "disconnected", False):
                            raise ConnectionError(devices.error)
                        if stream_start is None:
                            stream_start = time.monotonic()
                        await asyncio.sleep(max(0, stream_start + index - time.monotonic()))
                        if getattr(devices, "tap_on_send", False) and self._pipeline is not None:
                            self._pipeline.offer_audio(chunk, False)
                        if devices.error:
                            raise RuntimeError(devices.error)
                        if receiver.done():
                            reason = await receiver
                            if reason == "timeout":
                                break
                            raise RuntimeError("Gateway 意外关闭会话")
                        if self.phone_usb:
                            chunk, jpeg = chunk
                        else:
                            jpeg = devices.latest_video()
                        fields = {}
                        # 保留真实音频；启动保护仅要求模型暂时聆听，不把用户音频换成静音。
                        if self._listen_requested.is_set() or index < 4:
                            self._listen_requested.clear()
                            fields["force_listen"] = True
                        elif self._speech is not None:
                            idle = (self._listening and time.monotonic() - self._last_assistant_output >= .3
                                    and devices.playback.empty() and not len(devices.pending_output)
                                    and time.monotonic() >= getattr(devices, "playback_active_until", 0))
                            speech = self._speech.next_input(idle, self.session_seconds - index)
                            if speech is not None and not self._stop.is_set():
                                fields["task_speech"] = speech
                            elif visual is not None:
                                visual_query = await visual.next_input(jpeg, gate, self._speech.active or self._speech.pending,
                                                                      self.session_seconds - index)
                                if visual_query:
                                    fields["visual_query"] = visual_query
                                    jpeg = visual.request_jpeg
                                    with self._lock:
                                        self._stats["visual_requests"] += 1
                            if not fields and not self._speech.active and (
                                    (visual and visual.suppress_ordinary())
                                    or self._pipeline.response_state()[1] == "block"):
                                # 已接管的话轮和未确认输入只需聆听，不生成第二条环境旁白。
                                fields["force_listen"] = True
                        message = protocol.build_input(chunk, jpeg)
                        message["input"].update(fields)
                        await ws.send(json.dumps(message))
                        with self._lock:
                            self._stats["chunks_sent"] += 1
                            self._stats["send_lateness_max_ms"] = max(
                                self._stats["send_lateness_max_ms"],
                                (time.monotonic() - stream_start - index) * 1000)
                    if self._pipeline is not None:
                        self._pipeline.invalidate()
                    self.callbacks.on_state("reconnecting", {"capture_paused": True})
                    await asyncio.to_thread(devices.finish_input)
                    if not receiver.done():
                        await asyncio.wait({receiver}, timeout=self.drain_seconds)
                    if receiver.done():
                        if await receiver != "timeout":
                            raise RuntimeError("Gateway 在主动关闭前意外结束")
                    await self._close_session(ws, receiver, "session_rotation")
                    closed = True
                    deadline = time.monotonic() + 5
                    while (not devices.playback.empty() or len(devices.pending_output)) and time.monotonic() < deadline:
                        await asyncio.sleep(0.1)
                    with self._lock:
                        self._stats["sessions_completed"] += 1
                finally:
                    if self._pipeline is not None:
                        self._pipeline.invalidate()
                    try:
                        if initialized and not closed:
                            # 即使停在 init/设备启动阶段，也必须走关闭握手。
                            if receiver is None:
                                receiver = asyncio.create_task(self._receive(ws, devices, costs))
                            if not receiver.done():
                                await asyncio.to_thread(devices.finish_input)
                                # 避免在 C++ 同步 decode 正在用栈请求时强制打断；
                                # 先停采集并保留接收尾窗，与正常会话轮换采用同样的收尾。
                                await asyncio.wait({receiver}, timeout=self.drain_seconds)
                                try:
                                    await self._close_session(ws, receiver, "client_stop")
                                except (ConnectionClosed, OSError):
                                    # 已断网时无法取得确认；保留触发收尾的原始错误。
                                    pass
                    finally:
                        if receiver is not None:
                            if not receiver.done():
                                receiver.cancel()
                            await asyncio.gather(receiver, return_exceptions=True)
        finally:
            if self._pipeline is not None:
                self._pipeline.invalidate()
            cleaned = await asyncio.to_thread(devices.stop)
            self._remember_text()
            with self._lock:
                self._stats["played_audio_samples"] += devices.played_samples
                self._stats["input_status_events"] += devices.input_status_events
                self._stats["output_status_events"] += devices.output_status_events
                for name in ("playback_prebuffer_waits", "playback_resume_gap_events"):
                    self._stats[name] += getattr(devices, name, 0)
                self._stats["playback_resume_gap_max_ms"] = max(
                    self._stats["playback_resume_gap_max_ms"], getattr(devices, "playback_resume_gap_max_ms", 0))
                self._stats["camera_frames"] += devices.captured_frames
                self._stats["audio_queue_max"] = max(self._stats["audio_queue_max"], devices.audio_queue_max)
                self._stats["playback_queue_max"] = max(self._stats["playback_queue_max"], devices.playback_queue_max)
                self._stats["cleanup_failures"] += not cleaned
                self._costs.extend(costs.values())
            self._devices = None
            if not cleaned:
                raise RuntimeError("采集线程未完整退出")

    async def run(self, *, max_sessions=None) -> None:
        """拥有旁路完整生命周期；CPU 就绪后才允许开启生产采集。"""
        if not self.consent_devices:
            raise ValueError("须明确同意使用摄像头、麦克风并戴好耳机")
        pending = None
        try:
            if self.transcription_enabled:
                from .task_pipeline import TaskPipeline, DEFAULT_MODEL_DIR
                factory = self.pipeline_factory or TaskPipeline
                self._pipeline = factory(self.callbacks, self.whisper_model_dir or DEFAULT_MODEL_DIR, self.brain_url)
                self._pipeline.perception_only = self.phone_usb
                if self.memory_provider is not None and not self.phone_usb:
                    self.memory = self.memory_provider()
                    self._pipeline.memory = self.memory
                if self.task_submitter is not None and not self.phone_usb:
                    self._pipeline.assistant_submitter = self.task_submitter
                elif not self.phone_usb and self.device_factory is not LiveDevices and isinstance(self._pipeline, TaskPipeline):
                    from uuid import uuid4
                    self._pipeline.task_store_root = ROOT / '.cache/agent/replays' / uuid4().hex / 'tasks'
                from .task_speech import TaskSpeechQueue
                self._speech = TaskSpeechQueue(self._pipeline, self.callbacks)
                self._pipeline.on_result_speech = self._speech.offer
                self._pipeline.on_invalidate = self._speech.cancel
                def interrupt_playback():
                    """打断本轮语音，任务调度与文件交付继续。"""
                    self._listen_requested.set()
                    self._speech.cancel()
                self._pipeline.on_playback_stop = interrupt_playback
                pending = asyncio.create_task(asyncio.to_thread(self._pipeline.start))
                try:
                    await asyncio.shield(pending)
                except asyncio.CancelledError:
                    self._pipeline.request_stop()
                    await asyncio.gather(pending, return_exceptions=True)
                    raise
            await self._run_sessions(max_sessions=max_sessions)
        finally:
            if self.memory is not None:
                self.memory.request('flush_index')
            if self._pipeline is not None:
                self._pipeline.request_stop()
                await asyncio.to_thread(self._pipeline.stop)
                counters = self._pipeline.stats()
                if self._speech is not None:
                    speech_counters = self._speech.stats()
                    with self._lock:
                        self._stats.update({"task_speech_" + key: value for key, value in speech_counters.items()})
                    self._speech = None
                with self._lock:
                    for key, value in counters.items():
                        self._stats["task_" + key] += value
                self._pipeline = None

    async def _run_sessions(self, *, max_sessions=None) -> None:
        """运行固定协议会话，仅对网络错误限次退避重试，停止请求不会重连。"""
        if not self.consent_devices:
            raise ValueError("须明确同意使用摄像头、麦克风并戴好耳机")
        voice = await asyncio.to_thread(protocol.load_reference, self.ref_audio_path)
        failures = completed = 0
        while not self._stop.is_set() and (max_sessions is None or completed < max_sessions):
            self.callbacks.on_state("connecting" if completed == 0 else "reconnecting")
            try:
                await self._session(voice)
                completed += 1
                failures = 0
            except (ConnectionClosed, OSError, TimeoutError):
                failures += 1
                if failures > self.retry_limit or self._stop.is_set():
                    raise
                self.callbacks.on_state("reconnecting", {"attempt": failures, "capture_paused": True})
                await asyncio.sleep(min(2 ** (failures - 1), 4))
            except RuntimeError as error:
                # 上游把内部连接断开编码为 session_failed；重建代次，不重放旧语句或任务。
                init_race = completed > 0 and str(error) == '会话提前关闭: backend_error'
                disconnected = self._stats['sessions_started'] > 0 and str(error) == '服务端错误: session_failed'
                if not (init_race or disconnected):
                    raise
                failures += 1
                if failures > self.retry_limit or self._stop.is_set():
                    raise
                with self._lock:
                    self._stats['backend_init_retries' if init_race else 'backend_session_retries'] += 1
                self.callbacks.on_state('reconnecting', {'attempt': failures, 'capture_paused': True})
                await asyncio.sleep(min(2 ** failures, 8))
        self.callbacks.on_state("closed")

    def start(self, timeout=180) -> bool:
        """在专用 asyncio 线程启动并等待 ready；超时完整停止，供 GUI 运行时调用。"""
        with self._lifecycle_lock:
            if self._thread is not None and self._thread.is_alive():
                if self._stop.is_set():
                    raise RuntimeError("Gateway 上一次停止尚未完成，请等待关闭确认")
            else:
                self._stop.clear()
                self._ready.clear()
                self.last_error = None
                self._thread = threading.Thread(target=self._thread_main, name="jac-gateway", daemon=True)
                self._thread.start()
            worker = self._thread
        deadline = time.monotonic() + timeout
        while not self._ready.wait(0.05):
            if not worker.is_alive() or time.monotonic() >= deadline:
                self.stop()
                return False
        return self.last_error is None and self.is_running()

    def _thread_main(self) -> None:
        """拥有独立事件循环，异常通过回调报告且始终关闭线程状态。"""
        async def owned_run():
            """暴露线程拥有的 task，供跨线程停止安全地取消。"""
            self._loop = asyncio.get_running_loop()
            self._task = asyncio.current_task()
            try:
                await self.run()
            except asyncio.CancelledError:
                self.callbacks.on_state("closed")
            except Exception as error:
                self.last_error = type(error).__name__
                if isinstance(error, (RuntimeError, ValueError)):
                    self.last_error += ": " + str(error)[:300]
                self.callbacks.on_error(self.last_error)
                self.callbacks.on_state("error")
            finally:
                self._task = self._loop = None

        asyncio.run(owned_run())

    def stop(self) -> None:
        """协作取消 WS/设备任务并等待线程清理，不停止用户已有后端服务。"""
        with self._lifecycle_lock:
            stopping = self._stop.is_set()
            self._stop.set()
            if self._pipeline is not None:
                self._pipeline.request_stop()
            loop, task, worker = self._loop, self._task, self._thread
            if not stopping and loop is not None and task is not None:
                try:
                    loop.call_soon_threadsafe(task.cancel)
                except RuntimeError:
                    pass
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=50)
            if worker.is_alive():
                raise RuntimeError("Gateway 客户端停止超时")

    def is_running(self) -> bool:
        """返回客户端工作线程是否仍在运行。"""
        return self._thread is not None and self._thread.is_alive() and not self._stop.is_set()

    def get_latest_frame(self):
        """给 GUI 提供最新后台采集帧，重连暂停时返回空值。"""
        devices = self._devices
        return devices.latest_frame() if devices else None

    def get_latest_mic_level(self) -> float:
        """返回采集音量指标，供 GUI 音量条显示。"""
        devices = self._devices
        return devices.mic_rms_current if devices else 0.0

    def get_reply_text(self) -> str:
        """返回有界助手文本副本，供 GUI 实时记录显示。"""
        with self._lock:
            return self._reply

    def stats(self) -> dict:
        """只返回计数和延迟，不把参考音、对话文本或原始媒体写入报告。"""
        with self._lock:
            result = dict(self._stats)
            result["processing_p95_ms"] = float(np.percentile(self._costs, 95)) if self._costs else None
        pipeline = self._pipeline
        if pipeline is not None:
            result.update({"task_" + key: value for key, value in pipeline.stats().items()})
        speech = self._speech
        if speech is not None:
            result.update({"task_speech_" + key: value for key, value in speech.stats().items()})
        return result
