"""百炼实时语音客户端。单连接、单接收器，重连不重放音画或上一轮对话。"""

import asyncio
from collections import deque
from dataclasses import dataclass
import logging
import queue
import ssl
import threading
import time

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus

from . import bailian_protocol as protocol
from .bailian_config import MODEL, BailianConfig
from .bailian_protocol import BailianError
from .bailian_usage import price_bounds, usage_counts
from .bailian_voice import selected_voice
from .dialogue import playback_stop
from .phone_cloud import CloudPhoneReply, PhoneImagePreview
from .voice_activity import PhoneOnsets
from .voice_client import VoiceClient

# 长回复已收到 1.28 秒可播内容时可以提前起播，实际等待仍以首包后 150 ms 为限。
PREBUFFER_SAMPLES = 24_000 * 1280 // 1000


@dataclass(repr=False)
class _OpeningImage:
    """本次开口唯一的候选。核对中不再查询当前画面，也不重复消费本机起点。"""

    start_ms: int
    jpeg: bytes
    queued_ms: int
    preview: PhoneImagePreview | None = None
    matched_ms: int | None = None


def open_socket(settings):
    """固定 WSS 路径和目标主机，禁止跨主机重定向及握手头、音画调试日志。"""
    settings.validate()
    host = settings.api_host
    return connect(
        f"wss://{host}/api-ws/v1/realtime?model={MODEL}",
        additional_headers={"Authorization": "Bearer " + settings.api_key},
        host=host, proxy=None, compression=None, open_timeout=12, close_timeout=3,
        max_size=2 * 1024 * 1024, logger=logging.Logger("jac.bailian", logging.CRITICAL + 1),
    )


class _Conversation:
    """单次云会话的音频时钟、输入话轮和可撤销播放，不跨连接保留。"""

    def __init__(self, client, ws, devices):
        """只在当前 asyncio 事件循环读写话轮，播放线程只读取消标记。"""
        self.client, self.ws, self.devices = client, ws, devices
        self.callbacks = client.callbacks
        self.sent_ms = 0
        self.last_stamp = 0.0
        self.item_id = self.response_id = None
        self.speaking = self.awaiting_reply = False
        self.guard = threading.Event()
        self.text_source = None
        self.pending_text = None
        self.silent_turn = self.interrupting = False
        self._reported_ids = deque(maxlen=256)
        self.response_samples = 0
        self.phone = None
        self.onsets = PhoneOnsets() if client.phone_usb else None
        self.pending_image = None

    def _read_audio(self, end_ms):
        """在已有的取包线程中检查手机声音，事件循环只接收判定结果。"""
        samples, stamp = self.devices.audio.get(True, .2)
        onset = self.onsets.measure(samples, end_ms) if self.onsets else None
        return samples, stamp, onset

    def _drop_image(self, *, filtered=False):
        """未通过本机核对的画面不能在本轮提交后补发，也不能转给下一问。"""
        candidate, self.pending_image = self.pending_image, None
        if candidate is None:
            return
        self.phone.image_withheld = True
        if filtered:
            self.phone.image_filtered = True
            self.client.count(images_skipped=1, phone_images_filtered=1)
        elif candidate.matched_ms is not None:
            self.client.count(images_skipped=1, phone_images_preview_expired=1)
        else:
            self.client.count(images_skipped=1, phone_images_no_onset=1)

    def _phone_image_ready(self, candidate):
        """同景插话已有疑似旁白开头时，最多再等四个包，下一包将超出原一秒期限时立即决定。"""
        age = self.sent_ms - candidate.start_ms
        if self.client._stop.is_set() or age > 1000:
            self._drop_image()
            return False
        preview = candidate.preview
        if candidate.matched_ms is None:
            if not self.onsets.take(candidate.start_ms):
                return False
            candidate.matched_ms = self.sent_ms
            if preview is not None:
                self.client.count(phone_images_same_view=1, phone_images_preview_seen=int(bool(preview.events)))
        if preview is not None and preview.possible:
            if age + 100 <= 1000 and self.sent_ms - candidate.matched_ms < 400:
                return False
            if preview.confirmed:
                self._drop_image(filtered=True)
                return False
        return True

    async def _try_image(self):
        """只发送开口时选定的一帧，等待确认期间不暂停上行、收包或停播。"""
        candidate = self.pending_image
        if candidate is None or (self.onsets and not self._phone_image_ready(candidate)):
            return
        # 发包可能让出事件循环。先取走候选，避免接收器和取音循环重复发图。
        self.pending_image = None
        image = protocol.encode_image(candidate.jpeg)
        if image is None:
            self.client.count(images_skipped=1)
            return
        waited_ms = self.sent_ms - candidate.queued_ms
        extra_ms = self.sent_ms - candidate.matched_ms if candidate.matched_ms is not None else 0
        if self.phone:
            self.phone.frame = candidate.jpeg
        await protocol.send(self.ws, "input_image_buffer.append", image=image)
        self.client.count(images_sent=1)
        if waited_ms:
            self.client.count(phone_images_delayed=1, phone_image_wait_ms=waited_ms)
        if extra_ms:
            self.client.count(phone_images_preview_delayed=1, phone_image_preview_wait_ms=extra_ms)

    async def _speech_started(self, event):
        """开口即停声。手机暂留已完成的视觉回答，以已发采样数映射设备时钟。"""
        item = event.get("item_id")
        if (self.speaking or (item and item == self.item_id)
                or (self.phone and isinstance(item, str) and item in self.phone.pending_stops)):
            return
        self._drop_image()
        self.item_id = item
        self.speaking = self.awaiting_reply = True
        if self.client.phone_usb:
            previous = self.phone
            self.phone = CloudPhoneReply(self.client, self.devices, previous, item)
            if previous and previous.deadline:
                self.phone.defer_stop(previous, self.interrupting, self.response_id)
            self.guard = self.phone.guard
        else:
            self.guard.set()
        self.response_id = None
        self.response_samples = 0
        self.silent_turn = False
        self.pending_text = ""
        start = event.get("audio_start_ms")
        stamp = None
        if self.sent_ms and type(start) is int and 0 <= start <= self.sent_ms:
            stamp = self.last_stamp - (self.sent_ms - start) / 1000
        self.interrupting = stamp is not None and self.devices.playing_at(stamp, 0)
        self.callbacks.on_listen()
        self.client.count(speech_starts=1)
        if not self.client.device_kwargs["video_enabled"] or not self.sent_ms:
            return
        preview = None
        if self.phone and stamp is not None:
            jpeg, self.phone.view = self.devices.opening_at(stamp)
            if (self.phone.protected and self.phone.view is not None and self.phone.view is self.phone.last_view
                    and isinstance(item, str) and item):
                preview = PhoneImagePreview()
        else:
            jpeg = self.devices.frame_at(stamp) if stamp is not None else None
        if jpeg is None:
            self.client.count(images_skipped=1)
            return
        self.pending_image = _OpeningImage(start, jpeg, self.sent_ms, preview)
        await self._try_image()

    def _flush_text(self):
        """仅暂存抢在用户转写前到达的字幕，避免先显示停播确认，不阻塞音频。"""
        text, self.pending_text = self.pending_text, None
        if (text and not self.guard.is_set() and not self.client._stop.is_set()
                and not (self.phone and self.phone.fields)):
            self.client.deliver_text(text)

    def _finish_phone(self):
        """本轮已结束且转写已处理，短答核对完成前保持连接的收尾窗口。"""
        self.phone.finish()
        self.awaiting_reply = False
        if self.response_samples and not self.guard.is_set() and not self.phone.fields:
            self.devices.release_prebuffer(self.guard)

    def _missing_transcript(self, turn):
        """完成后仍等不到转写时按识别失败处理，不会让后续问题长期阻塞。"""
        if self.client._stop.is_set():
            return
        if turn is not self.phone:
            self.phone.settle_stop(turn.item_id, "", expired=turn)
        elif turn.waiting:
            self._transcription({"item_id": self.item_id, "type": "conversation.item.input_audio_transcription.failed"})

    def _transcription(self, event):
        """整句命中时撤销本轮已排队的采样，并拦住稍后自动生成的确认回复。"""
        item = event.get("item_id", self.item_id)
        text = event.get("transcript")
        failed = event["type"].endswith(".failed")
        text = text.strip() if not failed and isinstance(text, str) else ""
        if item != self.item_id:
            if self.phone and not self.client._stop.is_set() and self.phone.settle_stop(item, text):
                self.client.count(playback_stops=1, transcriptions=1)
                self.callbacks.on_user_transcript(text)
                self.callbacks.on_task_event("playback_stopped", {})
            return
        if self.silent_turn or (self.phone and not self.phone.waiting):
            return
        self._drop_image()
        stopped = playback_stop(text, interrupting=self.interrupting)
        if self.phone and not self.phone.classify(text, stopped):
            self.silent_turn = True
            self.awaiting_reply = False
            self.pending_text = None
            self.callbacks.on_listen()
            return
        if failed:
            self.client.count(transcription_failures=1)
            self.callbacks.on_task_event("transcription_rejected", {"reason": "no_transcription"})
        elif text:
            if stopped:
                self.guard.set()
                self.silent_turn = True
                self.awaiting_reply = False
                self.client.count(playback_stops=1)
            self.callbacks.on_user_transcript(text)
            self.client.count(transcriptions=1)
            if self.silent_turn:
                self.callbacks.on_listen()
                self.callbacks.on_task_event("playback_stopped", {})
        if self.phone and self.phone.visual_without_frame:
            self.silent_turn = True
            self.awaiting_reply = False
            self.pending_text = None
            self.phone.missing_frame()
            self.callbacks.on_listen()
            return
        self._flush_text()
        if self.phone and not self.phone.fields:
            self.phone.release_audio()
        if self.phone and self.phone.complete and not self.silent_turn:
            self._finish_phone()
        if self.response_samples >= PREBUFFER_SAMPLES and not self.guard.is_set():
            self.devices.release_prebuffer(self.guard)

    def _response_done(self, response):
        """记录服务端用量，过期响应的结束事件不得终止新回复。"""
        rid = response.get("id")
        valid_id = isinstance(rid, str) and 0 < len(rid) <= 256
        if valid_id:
            if rid in self._reported_ids:
                return
            self._reported_ids.append(rid)
        self.client.count(**usage_counts(response.get("usage")))
        status = response.get("status")
        if not self.response_id or rid != self.response_id:
            if valid_id and status == "completed" and self.phone:
                self.phone.deferred_response_done(rid, self._missing_transcript)
            return
        self.response_id = None
        self.awaiting_reply = False
        if status != "completed":
            self.guard.set()
            if status not in ("cancelled", "canceled"):
                raise BailianError("百炼未能完成语音回复，请检查模型权限与额度")
        elif self.phone and not self.silent_turn:
            if self.phone.waiting:
                self.phone.complete = self.awaiting_reply = True
                self.phone.wait_for_transcript(self._missing_transcript, completed=True)
            else:
                self._finish_phone()
        elif self.response_samples and not self.guard.is_set() and self.pending_text is None:
            self.devices.release_prebuffer(self.guard)
        if not (self.phone and self.phone.deadline):
            self._flush_text()
        self.client.count(responses_done=1)
        if not self.silent_turn:
            self.callbacks.on_listen()

    def _output(self, event):
        """只接收当前响应 ID 的流式字幕与音频，取消后的迟到片段不出声。"""
        if (self.silent_turn or not self.response_id or event.get("response_id") != self.response_id
                or self.guard.is_set() or self.client._stop.is_set()):
            return
        kind = event["type"]
        if kind == "response.audio.delta":
            samples = protocol.decode_audio(event.get("delta"))
            if self.phone and self.phone.hold_audio(samples):
                self.response_samples += len(samples)
                return
            self.devices.enqueue_task_output(samples, self.guard)
            previous = self.response_samples
            self.response_samples += len(samples)
            if self.pending_text is None and previous < PREBUFFER_SAMPLES <= self.response_samples:
                self.devices.release_prebuffer(self.guard)
            self.client.count(cloud_audio_samples=len(samples))
            self.callbacks.on_audio_chunk(samples.tobytes())
        elif kind in ("response.audio_transcript.delta", "response.text.delta", "response.audio_transcript.done"):
            text = event.get("transcript" if kind.endswith(".done") else "delta")
            if self.phone and isinstance(text, str) and text:
                self.phone.note_spoken(kind, text)
                if self.phone.fields:
                    return
            # 两个字幕通道可能描述同一句，首次收到的增量决定本轮来源。
            if self.text_source and self.text_source != kind:
                return
            if isinstance(text, str) and text:
                self.text_source = kind
                if self.pending_text is None:
                    self.client.deliver_text(text)
                else:
                    self.pending_text = (self.pending_text + text)[-8192:]

    async def receive(self):
        """由服务端 VAD 自动提交并生成回复，客户端不额外发起第二次生成。"""
        while True:
            event = await protocol.receive(self.ws)
            kind = event["type"]
            if kind == "input_audio_buffer.speech_started":
                await self._speech_started(event)
            elif kind in ("input_audio_buffer.speech_stopped", "input_audio_buffer.committed"):
                if event.get("item_id", self.item_id) == self.item_id:
                    if self.onsets and self.speaking:
                        end = event.get("audio_end_ms")
                        valid = type(end) is int and 0 <= end <= self.sent_ms
                        self.onsets.close_turn(end if valid else self.sent_ms)
                    self._drop_image()
                    self.speaking = False
                    if self.phone and self.phone.waiting and self.phone.saved:
                        self.phone.wait_for_transcript(self._missing_transcript)
            elif kind == "conversation.item.input_audio_transcription.delta":
                if self.pending_image and self.pending_image.preview and event.get("item_id") == self.item_id:
                    self.pending_image.preview.note(event, self.sent_ms)
                    await self._try_image()
            elif kind in ("conversation.item.input_audio_transcription.completed",
                          "conversation.item.input_audio_transcription.failed"):
                self._transcription(event)
            elif kind == "response.created":
                self.client.count(responses_created=1)
                if self.speaking:
                    continue
                self.response_id = event["response"].get("id")
                if not self.response_id:
                    raise BailianError("百炼回复缺少响应 ID")
                # 转写与 response.created 的顺序不固定，静默话轮不可重置已撤销的标记。
                if not self.silent_turn and not self.phone:
                    self.guard = threading.Event()
                self.response_samples = 0
                self.text_source = None
                self.awaiting_reply = not self.silent_turn
            elif kind == "response.done":
                self._response_done(event["response"])
            elif kind.startswith("response."):
                self._output(event)

    async def stream(self):
        """全双工持续发送 100ms 采样，收尾限时等待已生成音频，手动停止直接撤销。"""
        receiver = asyncio.create_task(self.receive())
        last_input = time.monotonic()
        try:
            while self.sent_ms < self.client.session_seconds * 1000:
                if receiver.done():
                    await receiver
                if self.devices.error:
                    if getattr(self.devices, "disconnected", False):
                        raise ConnectionError("USB 连接中断")
                    raise BailianError("采集异常，请检查设备和音频队列")
                try:
                    samples, stamp, onset = await asyncio.to_thread(self._read_audio, self.sent_ms + 100)
                except queue.Empty:
                    if time.monotonic() - last_input > 3:
                        raise ConnectionError("未收到音频")
                    continue
                if receiver.done():
                    await receiver
                last_input = time.monotonic()
                self.sent_ms += 100
                self.last_stamp = stamp
                if self.onsets:
                    self.onsets.record(onset)
                await protocol.send(self.ws, "input_audio_buffer.append", audio=protocol.encode_audio(samples))
                self.client.count(audio_blocks_sent=1)
                await self._try_image()
            await asyncio.to_thread(self.devices.finish_input)
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                if receiver.done():
                    await receiver
                checking = self.phone and self.phone.check and not self.phone.check.done()
                if (not checking and not self.awaiting_reply and self.devices.playback.empty()
                        and not len(self.devices.pending_output) and time.monotonic() - last_input >= .5):
                    break
                await asyncio.sleep(.05)
        finally:
            self._drop_image()
            if self.phone:
                self.phone.close()
            self.guard.set()
            receiver.cancel()
            await asyncio.gather(receiver, return_exceptions=True)


class BailianClient(VoiceClient):
    """复用本机音画设备与 Qt 生命周期，完全独立于本地推理、转写和工具。"""

    def __init__(self, *, settings: BailianConfig, consent_cloud=False, vad_mode=protocol.DEFAULT_VAD, **options):
        """保留本次显式选择的凭据和授权，不读取本地参考音或创建任务管线。"""
        super().__init__(**options)
        if vad_mode not in protocol.VAD_MODES:
            raise ValueError("不支持的百炼语音检测模式")
        self.vad_mode = vad_mode
        self.settings = settings
        self.consent_cloud = consent_cloud
        self.device_kwargs.update(streaming=True, playback_prebuffer_seconds=.15)

    def count(self, **counts):
        """只记录本地定义的计数与服务端的数值用量。"""
        with self._lock:
            self._stats.update(counts)

    def stats(self):
        """对本次启动内所有会话的回执合并估价，保留原始总量字段。"""
        stats = super().stats()
        stats.update(price_bounds(stats, self.settings.api_host))
        return stats

    def deliver_text(self, text):
        """将云端字幕转给界面，保留与本地一致的有界内存副本。"""
        with self._lock:
            self._reply = (self._reply + text)[-8192:]
        self.callbacks.on_text_delta(text)

    async def _session(self):
        """先完成鉴权与会话协商，再开设备，连接异常时也先停采集再退避。"""
        async with open_socket(self.settings) as ws:
            await protocol.initialize(ws, self.voice, vad_mode=self.vad_mode)
            if self._stop.is_set():
                return
            devices = self.device_factory(**self.device_kwargs)
            self._devices = devices
            try:
                await self._start_devices(devices)
                self.count(sessions_started=1)
                self.callbacks.on_state("ready")
                self._ready.set()
                await _Conversation(self, ws, devices).stream()
                self.count(sessions_completed=1)
            finally:
                await self._stop_devices(devices)

    async def run(self, *, max_sessions=None):
        """只为暂时断线做有限重试，不重试凭据和协议错误，不回退到另一模型。"""
        if not self.consent_devices or not self.consent_cloud:
            raise ValueError("启动百炼需要明确同意设备采集和云端传输")
        self.settings.validate()
        # 读取本次启动前的选择，轮换或重连不会触发复刻、变更音色或重新读取配置。
        self.voice = await asyncio.to_thread(selected_voice, self.settings)
        completed = failures = 0
        while not self._stop.is_set() and (max_sessions is None or completed < max_sessions):
            if not failures:
                self.callbacks.on_state("reconnecting" if completed else "connecting")
            try:
                await self._session()
                completed += 1
                failures = 0
            except BailianError:
                raise
            except InvalidStatus as error:
                status = error.response.status_code
                if status in (401, 403):
                    raise BailianError("百炼鉴权失败，请检查 API Key、地域和业务空间") from None
                if status == 429:
                    raise BailianError("百炼调用受限，请检查配额与频率") from None
                raise BailianError(f"百炼连接被拒绝（HTTP {status}），请检查 API Host 和模型权限") from None
            except (ssl.SSLError, InvalidHandshake):
                raise BailianError("百炼安全连接失败，请核对业务空间域名与网络") from None
            except (ConnectionClosed, OSError):
                failures += 1
                if failures > self.retry_limit:
                    raise BailianError("连接中断或超时，请检查百炼网络和输入设备") from None
                self.callbacks.on_state("reconnecting", {"attempt": failures, "capture_paused": True})
                await asyncio.sleep(min(2 ** (failures - 1), 4))
            except Exception:
                raise BailianError("百炼会话异常，请检查设备、网络及协议配置") from None
        self.callbacks.on_state("closed")
