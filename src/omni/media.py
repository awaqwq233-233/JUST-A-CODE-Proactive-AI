"""SoundDevice 与后台 OpenCV 采集/原生播放；不保存原始媒体。"""

from __future__ import annotations

from collections import deque
import queue
import threading
import time

import cv2
import numpy as np
import sounddevice as sd
import soxr

from .phone_dialogue import PhoneGuard


def request_camera_permission(camera: int = 0) -> None:
    """macOS 首次权限在启动主线程申请，此处不读取或编码视频。"""
    import sys
    if sys.platform != "darwin":
        return
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("macOS 摄像头首次权限须由启动主线程申请")
    probe = cv2.VideoCapture(camera)
    try:
        if not probe.isOpened():
            raise RuntimeError("macOS 摄像头权限未授予")
    finally:
        probe.release()


class LiveDevices:
    """隔离音视频采集与播放，所有缓冲有界且不写原始媒体文件。"""

    def __init__(self, input_device: int | None, output_device: int | None, camera: int,
                 *, fps: int = 5, mic_gain: float = 1.0, video_enabled: bool = True,
                 playback_prebuffer_seconds: float = .8, clock=time.monotonic, streaming=False):
        """创建缓冲与统计项，不在构造时打开设备。"""
        self.input_device, self.output_device, self.camera = input_device, output_device, camera
        if not 5 <= fps <= 10 or not np.isfinite(mic_gain) or mic_gain <= 0:
            raise ValueError("采集帧率须为 5–10fps，麦克风增益须为正数")
        self.fps, self.mic_gain, self.video_enabled = fps, mic_gain, video_enabled
        self.frames = queue.Queue(maxsize=1)
        self.raw_audio = queue.Queue(maxsize=30)
        self.streaming = streaming
        self.pending_audio = np.empty(0, dtype="<f4")
        self.audio = queue.Queue(maxsize=50 if streaming else 5)
        self.video = queue.Queue(maxsize=1)
        self.history = deque(maxlen=18 * fps)
        self.history_lock = threading.Lock()
        self.playback = queue.Queue(maxsize=256 if streaming else 32)
        self.stop_event = threading.Event()
        self.camera_ready = threading.Event()
        self.error = None
        self.mic = self.speaker = None
        self.threads = []
        self.pending_output = np.zeros(0, dtype="<f4")
        self.played_samples = self.captured_frames = 0
        self.audio_queue_max = self.playback_queue_max = 0
        self.input_status_events = self.output_status_events = 0
        self.mic_rms_max = 0.0
        self.mic_rms_current = 0.0
        self.audio_tap = None
        self.playback_started_at = self.playback_active_until = 0.0
        self.pending_output_cancel = None
        if not np.isfinite(playback_prebuffer_seconds) or not 0 <= playback_prebuffer_seconds <= 2:
            raise ValueError("播放预缓冲须为 0–2 秒")
        self.playback_prebuffer_seconds, self._clock = playback_prebuffer_seconds, clock
        self._playback_running = self._playback_gap_pending = False
        self._playback_ready_at = self._playback_last_sample_at = 0.0
        self._playback_last_guard = None
        self._prebuffered_guard = None
        self.playback_prebuffer_waits = self.playback_resume_gap_events = 0
        self.playback_resume_gap_max_ms = 0.0
        # 只有声卡回调读写下列游标。生成线程只设置播放标记，不能抢走正在输出的半块。
        self._parked = {}
        self._parked_blocks = 0
        self._from_parked = False
        self._paused_since = {}
        self.phone_pause_events = self.phone_resume_events = 0
        self.phone_resume_ms = self.phone_resume_max_ms = 0
        self.phone_count_replayed_samples = 0

    def microphone_callback(self, data, frames, timing, status) -> None:
        """实时回调只复制入队；溢出显式失败，绝不悄悄丢弃用户语音。"""
        if status:
            self.input_status_events += 1
            self.error = f"麦克风流状态异常: {status}"
        try:
            self.raw_audio.put_nowait(data[:, 0].copy())
        except queue.Full:
            self.error = "麦克风原始音频队列溢出"

    def _next_output(self):
        """先取已确认恢复的旧余音，同一回答跨块保持原序。尚在等待决定的任务让出队首。"""
        for guard in tuple(self._parked):
            chunks = self._parked[guard]
            if guard.is_set():
                self._parked_blocks -= len(chunks)
                del self._parked[guard]
                self._paused_since.pop(guard, None)
            elif not guard.suspended:
                result = chunks.popleft()
                self._from_parked = True
                self._parked_blocks -= 1
                if not chunks:
                    del self._parked[guard]
                return result
        self._from_parked = False
        return self.playback.get_nowait()

    def _park_output(self, guard):
        """保存尚未交付的数组视图，禁止在回调里复制长音频或阻塞等待。"""
        if self._parked_blocks >= 512:
            guard.set()
            self.error = "手机暂停音频超出缓冲区"
        else:
            if guard not in self._parked:
                self._parked[guard] = deque()
            # 再次暂停时，从暂停队首拿出来的半块仍排在旧余音之前。新到的正常队列音频才追加到末尾。
            chunks = self._parked[guard]
            block = self.pending_output, guard, self._playback_ready_at
            if self._from_parked:
                chunks.appendleft(block)
            else:
                chunks.append(block)
            self._parked_blocks += 1
        self.pending_output = self.pending_output[:0]
        self.pending_output_cancel = None
        self._playback_running = False

    def speaker_callback(self, output, frames, timing, status) -> None:
        """插话保留原采样断点，确认续数时可先播完被截断数字的开头，不移动原游标。"""
        if status:
            self.output_status_events += 1
        output.fill(0)
        offset = 0
        while offset < frames:
            beginning = False
            if self.pending_output_cancel is not None and self.pending_output_cancel.is_set():
                self._paused_since.pop(self.pending_output_cancel, None)
                self.pending_output = self.pending_output[:0]
                self.pending_output_cancel = None
                self._playback_running = False
            if not len(self.pending_output):
                try:
                    self.pending_output, self.pending_output_cancel, ready_at = self._next_output()
                except queue.Empty:
                    self._playback_running = False
                    return
                if self.pending_output_cancel is not None and self.pending_output_cancel.is_set():
                    self.pending_output = self.pending_output[:0]
                    self._playback_running = False
                    continue
                if not self._playback_running:
                    beginning = True
                    self._playback_running = True
                    self._playback_gap_pending = (self.pending_output_cancel is not None
                        and self.pending_output_cancel is self._playback_last_guard)
                    # 同一句缺块恢复时不重复等待整段预缓冲。
                    self._playback_ready_at = 0 if self._playback_gap_pending else ready_at
            guard = self.pending_output_cancel
            if isinstance(guard, PhoneGuard) and (guard.paused or guard.suspended):
                if guard.consumed and guard not in self._paused_since:
                    self._paused_since[guard] = self._clock() + offset / 24000
                    self.phone_pause_events += 1
                if guard.suspended:
                    self._park_output(guard)
                    continue
                return
            now = self._clock()
            if now < self._playback_ready_at:
                if self.pending_output_cancel is None or (self.pending_output_cancel is not self._prebuffered_guard
                        and not getattr(self.pending_output_cancel, "prebuffered", False)):
                    self.playback_prebuffer_waits += beginning
                    return
                self._playback_ready_at = 0
            if self._playback_gap_pending and guard not in self._paused_since:
                self._playback_gap_pending = False
                self.playback_resume_gap_events += 1
                self.playback_resume_gap_max_ms = max(self.playback_resume_gap_max_ms,
                    max(0, now - self._playback_last_sample_at) * 1000)
            prefix = guard.number_prefix if isinstance(guard, PhoneGuard) else None
            source = self.pending_output if prefix is None else prefix
            count = min(frames - offset, len(source))
            if guard in self._paused_since and count:
                # 只统计已经播过、因插话停住且同一条回复真正继续交付的区间。
                elapsed = max(0, round((now + offset / 24000 - self._paused_since.pop(guard)) * 1000))
                self.phone_resume_events += 1
                self.phone_resume_ms += elapsed
                self.phone_resume_max_ms = max(self.phone_resume_max_ms, elapsed)
                self._playback_gap_pending = False
            output[offset:offset + count, 0] = source[:count]
            if prefix is None:
                self.pending_output = source[count:]
                if isinstance(guard, PhoneGuard):
                    guard.consumed += count
                    if guard.answer_copy is not None:
                        guard.answer_copy.played = guard.consumed
                    # 首块可能全是静音。即使连接正在退出，也只把交付了有效声音的文字标为已听。
                    if (count and guard.report_claim is not None and guard.first_audible is not None
                            and guard.consumed > guard.first_audible):
                        guard.report_claim.delivered = True
            else:
                # 前缀与原余音在同一次回调无缝衔接。单独计量，原始交付游标不能倒退或越过下一项。
                guard.number_prefix = prefix[count:] if count < len(prefix) else None
                guard.number_replayed += count
                self.phone_count_replayed_samples += count
            offset += count
            self.played_samples += count
            self._playback_last_sample_at = now + offset / 24000
            if isinstance(guard, PhoneGuard) and count:
                guard.last_played_at = self._playback_last_sample_at
            self._playback_last_guard = self.pending_output_cancel
            if now >= self.playback_active_until:
                self.playback_started_at = now
            self.playback_active_until = self._playback_last_sample_at + .15

    def playing_at(self, end, duration):
        """按已送入输出设备的区间判断回采，预缓冲与尚未播放的队列不算发声。"""
        return (self.playback_active_until > self.playback_started_at
                and end > self.playback_started_at and end - duration < self.playback_active_until)

    def audio_worker(self) -> None:
        """后台流式重采样 48k→16k，按所选协议分块，保留波形顺序。"""
        resampler = soxr.ResampleStream(48000, 16000, 1, dtype="float32")
        while not self.stop_event.is_set():
            try:
                raw = self.raw_audio.get(timeout=0.2)
            except queue.Empty:
                continue
            self.mic_rms_current = float(np.sqrt(np.mean(raw * raw)))
            self.mic_rms_max = max(self.mic_rms_max, self.mic_rms_current)
            converted = np.clip(resampler.resample_chunk(raw) * self.mic_gain, -1, 1)
            if self.audio_tap is not None:
                self.audio_tap(converted, self.playing_at(self._clock(), len(converted) / 16000))
            try:
                self._publish_audio(converted, self._clock())
            except queue.Full:
                self.error = "音频队列溢出，终止采集而不丢弃语音"
                return

    def _publish_audio(self, samples, end):
        """在采集线程切分本地一秒包或带末采样时间的百炼 100ms 包。"""
        self.pending_audio = np.concatenate((self.pending_audio, samples))
        size = 1600 if self.streaming else 16000
        while len(self.pending_audio) >= size:
            block = self.pending_audio[:size].copy()
            self.pending_audio = self.pending_audio[size:]
            stamp = end - len(self.pending_audio) / 16000
            packet = (block, stamp) if self.streaming else self._gateway_packet(block, stamp)
            self.audio.put_nowait(packet)
            self.audio_queue_max = max(self.audio_queue_max, self.audio.qsize())

    def _gateway_packet(self, block, end):
        """桌面 Gateway 只排入音频，发送时由客户端匹配实时画面。"""
        return block

    def camera_worker(self) -> None:
        """独立线程读取与编码 640×480 JPEG，5–10fps 采集且只保留最新帧。"""
        camera = cv2.VideoCapture(self.camera)
        try:
            camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            camera.set(cv2.CAP_PROP_FPS, self.fps)
            if not camera.isOpened():
                self.error = "摄像头无法打开或权限未授予"
                return
            while not self.stop_event.is_set():
                started = time.monotonic()
                success, frame = camera.read()
                if not success:
                    self.error = "摄像头读取失败"
                    return
                if self.publish_frame(frame) is None:
                    return
                self.stop_event.wait(max(0, 1 / self.fps - (time.monotonic() - started)))
        finally:
            camera.release()
            self.camera_ready.set()

    def frame_at(self, timestamp):
        """按采集时钟回取开口前最近一帧，拒绝借用未来或一秒以上的旧画面。"""
        with self.history_lock:
            return next((jpeg for stamp, jpeg in reversed(self.history)
                         if 0 <= timestamp - stamp <= 1), None)

    def opening_at(self, timestamp):
        """普通预览没有手机连续取景标记，只返回按时间匹配的画面。"""
        return self.frame_at(timestamp), None

    def publish_frame(self, frame, *, stamp=None):
        """发布最新预览和上行 JPEG，返回同一份编码供手机按时间检索。"""
        if stamp is None and self.streaming:
            stamp = self._clock()
        if frame.shape[:2] != (480, 640):
            frame = cv2.resize(frame, (640, 480))
        success, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if not success:
            self.error = "JPEG 编码失败"
            return None
        return self._publish_jpeg(frame, encoded.tobytes(), stamp)

    def _publish_jpeg(self, frame, jpeg, stamp):
        """复用采集线程已编码的当前帧，预览始终跟随当前视场。"""
        if self.video.full():
            self.video.get_nowait()
        if stamp is not None:
            with self.history_lock:
                self.history.append((stamp, jpeg))
        self.video.put_nowait(jpeg)
        if self.frames.full():
            self.frames.get_nowait()
        self.frames.put_nowait(frame)
        self.captured_frames += 1
        self.camera_ready.set()
        return jpeg

    def open_speaker(self):
        """独立创建 Mac 播放流，供桌面与手机输入共享输出及打断逻辑。"""
        self.speaker = sd.OutputStream(device=self.output_device, samplerate=24000, channels=1,
                                       dtype="float32", blocksize=1200, callback=self.speaker_callback)
        self.speaker.start()

    def start(self) -> None:
        """启动设备流与两个后台线程；失败也可由 stop 完整回收。"""
        self.mic = sd.InputStream(device=self.input_device, samplerate=48000, channels=1,
                                  dtype="float32", blocksize=4800, callback=self.microphone_callback)
        self.open_speaker()
        self.threads = [threading.Thread(target=self.audio_worker, name="m0-audio"),
                        threading.Thread(target=self.camera_worker, name="m0-camera")]
        if not self.video_enabled:
            self.threads = self.threads[:1]
            self.camera_ready.set()
        self.mic.start()
        for worker in self.threads:
            worker.start()

    def enqueue_output(self, samples: np.ndarray, *, complete=False) -> None:
        """把原生输出交给播放回调，播放积压超界时显式失败。"""
        try:
            pcm, cancellation = samples if isinstance(samples, tuple) else (samples, None)
            ready_at = self._clock() + (0 if complete else self.playback_prebuffer_seconds)
            if isinstance(cancellation, PhoneGuard):
                if (cancellation.first_audible is None
                        and (cancellation.relation or cancellation.cloud_reply or cancellation.report_claim is not None)):
                    # 回执、知识追问和延长收尾都需要已出声。入队线程分块找首个非静音样本，声卡只推进游标。
                    for offset in range(0, len(pcm), 24000):
                        voiced = np.abs(pcm[offset:offset + 24000]) > .001
                        if voiced.any():
                            cancellation.first_audible = cancellation.submitted + offset + int(voiced.argmax())
                            break
                cancellation.submitted += len(pcm)
            self.playback.put_nowait((pcm, cancellation, ready_at))
        except queue.Full as error:
            raise RuntimeError("原生音频播放队列溢出") from error
        self.playback_queue_max = max(self.playback_queue_max, self.playback.qsize())

    def enqueue_task_output(self, samples, cancellation) -> None:
        """沿用同一播放流，取消标志使停止或重连后的排队任务块也不会发声。"""
        self.enqueue_output((samples, cancellation))

    def release_prebuffer(self, cancellation) -> None:
        """允许已备足音频的当前回复提前起播，旧回复的标记不会放行下一轮。"""
        if isinstance(cancellation, PhoneGuard):
            cancellation.prebuffered = True
        self._prebuffered_guard = cancellation

    def enqueue_complete_reply(self, samples, cancellation) -> None:
        """整句已核验完成，下一次设备回调即可连续输出，仍可随时打断。"""
        self.enqueue_output((samples, cancellation), complete=True)

    def latest_video(self) -> bytes | None:
        """在 Queue 自身互斥锁内读取最新帧，不暴露非线程安全的队列访问。"""
        with self.video.mutex:
            return self.video.queue[-1] if self.video.queue else None

    def latest_frame(self):
        """为 GUI 返回最新原始帧副本，读取不消耗采集队列。"""
        with self.frames.mutex:
            return self.frames.queue[-1].copy() if self.frames.queue else None

    def finish_input(self) -> None:
        """上行结束即停止采集，避免等待尾部 TTS 时音频队列被继续填满。"""
        self.stop_event.set()
        if self.mic is not None:
            self.mic.abort()
            self.mic.close()
            self.mic = None

    def stop(self) -> bool:
        """停止流、释放摄像头并等待线程退出，不影响其他应用的设备。"""
        self.stop_event.set()
        for stream in (self.mic, self.speaker):
            if stream is not None:
                stream.abort()
                stream.close()
        for worker in self.threads:
            if worker.ident is not None:
                worker.join(timeout=5)
        return all(not worker.is_alive() for worker in self.threads)
