"""本地与百炼共用的设备、线程和 GUI 回调，不处理模型协议或凭据。"""

import asyncio
from collections import Counter
import threading
import time

from .media import LiveDevices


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


class VoiceClient:
    """每个语音客户端独占一个设备会话，具体协议由子类的 run 实现。"""

    def __init__(self, *, callbacks=None, consent_devices=False, input_device=None, output_device=None,
                 camera=0, video_fps=5, video_enabled=True, mic_gain=1.0, phone_usb=False,
                 device_factory=LiveDevices, session_seconds=240, retry_limit=3):
        """绑定音画来源与回调，构造时不访问设备和服务。"""
        if not 5 <= session_seconds <= 240 or retry_limit < 0:
            raise ValueError("会话轮换须为 5–240 秒，重试次数不能为负数")
        self.phone_usb = phone_usb
        self._warmup = None
        self.resume_audio = {}
        if phone_usb:
            from .phone_media import PhoneDevices
            if not video_enabled:
                raise ValueError("手机 USB 模式需要同时启用后摄和麦克风")
            if device_factory is LiveDevices:
                device_factory = PhoneDevices
        self.callbacks = callbacks or GatewayCallbacks()
        self.consent_devices = consent_devices
        self.device_kwargs = dict(input_device=input_device, output_device=output_device,
                                  camera=camera, fps=video_fps, mic_gain=mic_gain,
                                  video_enabled=video_enabled)
        self.device_factory, self.session_seconds, self.retry_limit = device_factory, session_seconds, retry_limit
        self._devices = None
        self._pending_photo = self._photo_guard = None
        self._thread = self._loop = self._task = None
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self._reply = ""
        self._stats = Counter()
        self.last_error = None

    def count(self, **counts):
        """合并由客户端定义的匿名计数，统计中不写入标识或媒体内容。"""
        with self._lock:
            self._stats.update(counts)

    @property
    def photo_enabled(self):
        """只接受当前手机会话已经独立授权的检索方式，设置页开关不能直接授予权限。"""
        return self.phone_usb and (getattr(self, "consent_web_search", False) is True
                                   or getattr(self, "consent_image_search", False) is True)

    def _capture_frame(self, devices):
        """先检查会话与在途请求，再只读取一次当前设备的不可变预览。"""
        if (not self.photo_enabled or self._stop.is_set() or self._pending_photo
                or (self._photo_guard and self._photo_guard.recoverable())):
            return None
        snapshot = getattr(devices, "preview_photo", None)
        return snapshot() if snapshot else None

    @property
    def photo_available(self):
        """只在有新鲜预览且上一张查图已结束时允许下一次点击。"""
        return bool(self._capture_frame(self._devices))

    def request_photo(self):
        """界面点击时立即固定一张内存 JPEG，既不另开摄像头也不在主线程识别。"""
        from .phone_dialogue import PhoneGuard
        with self._lock:
            devices = self._devices
            image = self._capture_frame(devices)
            if not image:
                return False
            self._photo_guard = PhoneGuard()
            self._photo_guard.protect(seconds=55)
            self._pending_photo = (devices, image, time.monotonic(), self._photo_guard)
            self._stats["phone_photo_clicks"] += 1
            return True

    def take_photo(self, devices):
        """会话线程只领一次。旧连接、延迟送达和停止后的请求一律作废。"""
        if not self._pending_photo:
            return None
        with self._lock:
            pending, self._pending_photo = self._pending_photo, None
        if not pending:
            return None
        owner, image, stamp, guard = pending
        if (owner is not devices or not self.photo_enabled or self._stop.is_set()
                or guard.is_set() or time.monotonic() - stamp > 1.):
            guard.set()
            return None
        return image, guard

    def photo_status(self, guard, accepted):
        """告知界面按钮动作是否被接纳，不伪造用户语音转写或工具回执。"""
        if not accepted:
            guard.set()
        self.callbacks.on_task_event("phone_photo", {"code": "accepted" if accepted else "busy"})

    async def _warm_labels(self):
        """在连接建立时并行预热，普通问答和输入设备不等待 Vision。"""
        from .phone_labels import resume_audio, warm_labels
        if not self.resume_audio:
            self.resume_audio = await asyncio.to_thread(resume_audio)
        status = await warm_labels()
        self.count(**{"phone_warmup_" + status: 1})

    def offer_resume(self, devices, offer):
        """同一声卡排在新答案之后，确认时可以单独撤销提示，不消耗模型请求。"""
        from .phone_interrupt import RESUME_CUES
        if not offer or self._stop.is_set():
            return
        topic, guard = offer
        if guard.is_set():
            return
        self.deliver_text(RESUME_CUES[topic])
        pcm = self.resume_audio.get(topic)
        if pcm is None:
            self.count(phone_resume_audio_missing=1)
            self.callbacks.on_task_event("reply_audio_failed", {"code": "resume_voice_missing"})
            return
        devices.enqueue_complete_reply(pcm, guard)
        self.callbacks.on_audio_chunk(pcm.tobytes())
        self.count(phone_resume_samples=len(pcm))

    def deliver_text(self, text):
        """把有界字幕交给工作台，云端和本地固定续播提示共用此入口。"""
        with self._lock:
            self._reply = (self._reply + text)[-8192:]
        self.callbacks.on_text_delta(text)

    async def _start_devices(self, devices):
        """等待后台启动与首帧，取消时也必须等不可抢占的设备操作返回。"""
        if self.phone_usb and getattr(self, "transcription_enabled", True):
            self._warmup = asyncio.create_task(self._warm_labels())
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

    async def _stop_devices(self, devices):
        """释放设备并汇总播放与采集指标，线程未退出时阻止建立下一会话。"""
        if self._warmup is not None:
            self._warmup.cancel()
            await asyncio.gather(self._warmup, return_exceptions=True)
            self._warmup = None
        cleaned = await asyncio.to_thread(devices.stop)
        with self._lock:
            self._stats["played_audio_samples"] += devices.played_samples
            self._stats["input_status_events"] += devices.input_status_events
            self._stats["output_status_events"] += devices.output_status_events
            for name in ("playback_prebuffer_waits", "playback_resume_gap_events"):
                self._stats[name] += getattr(devices, name, 0)
            self._stats["playback_resume_gap_max_ms"] = max(
                self._stats["playback_resume_gap_max_ms"], getattr(devices, "playback_resume_gap_max_ms", 0))
            self._stats["camera_frames"] += devices.captured_frames
            if self.phone_usb:
                for name in ("onset_frames", "onset_sharper_frames", "phone_pause_events",
                             "phone_resume_events", "phone_resume_ms"):
                    self._stats[name] += getattr(devices, name, 0)
                self._stats["phone_resume_max_ms"] = max(
                    self._stats["phone_resume_max_ms"], getattr(devices, "phone_resume_max_ms", 0))
                self._stats["onset_max_age_ms"] = max(
                    self._stats["onset_max_age_ms"], getattr(devices, "onset_max_age_ms", 0.))
            self._stats["audio_queue_max"] = max(self._stats["audio_queue_max"], devices.audio_queue_max)
            self._stats["playback_queue_max"] = max(self._stats["playback_queue_max"], devices.playback_queue_max)
            self._stats["cleanup_failures"] += not cleaned
            if self._photo_guard:
                self._photo_guard.set()
            self._pending_photo = self._photo_guard = self._devices = None
        if not cleaned:
            raise RuntimeError("采集线程未完整退出")

    def _request_stop(self):
        """为持有额外后台任务的语音路径提供停止钩子。"""

    def playing_now(self):
        """读取声卡已交付区间，流式生成结束和新开口均不能提前熄灭播放状态。"""
        return not self._stop.is_set() and time.monotonic() < getattr(self._devices, "playback_active_until", 0.)

    def stats(self) -> dict:
        """仅导出计数，不含音画、文字和连接凭据。"""
        with self._lock:
            return dict(self._stats)

    def start(self, timeout=180) -> bool:
        """在专用 asyncio 线程启动并等待 ready；超时完整停止，供 GUI 运行时调用。"""
        with self._lifecycle_lock:
            if self._thread is not None and self._thread.is_alive():
                if self._stop.is_set():
                    raise RuntimeError("语音客户端上一次停止尚未完成，请等待关闭确认")
            else:
                self._stop.clear()
                self._ready.clear()
                self.last_error = None
                self._thread = threading.Thread(target=self._thread_main, name="jac-voice", daemon=True)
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
            self._request_stop()
            loop, task, worker = self._loop, self._task, self._thread
            if not stopping and loop is not None and task is not None:
                try:
                    loop.call_soon_threadsafe(task.cancel)
                except RuntimeError:
                    pass
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=50)
            if worker.is_alive():
                raise RuntimeError("语音客户端停止超时")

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
