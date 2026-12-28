"""百炼实时语音客户端。单连接、单接收器，重连不重放音画或上一轮对话。"""

import asyncio
from collections import deque
from dataclasses import dataclass
import logging
import queue
import ssl
import time

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus

from . import bailian_protocol as protocol
from .bailian_config import MODEL, BailianConfig
from .bailian_protocol import BailianError
from .bailian_usage import price_bounds, usage_counts
from .bailian_voice import selected_voice
from .dialogue import playback_stop
from .phone_cloud import CloudReply, PhoneImagePreview
from .phone_dialogue import followup_text, number_answer
from .phone_interrupt import PhoneInterruption
from .voice_activity import PhoneOnsets
from .voice_client import VoiceClient

# 正在说的内容独立于尚待转写、生成或查图的问题，分别限制积压。
MAX_TURNS = 9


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
        self.item_id = self.turn = self.phone = None
        self.speaking = False
        self.turns = deque()
        self.playing = []
        self._items = deque(maxlen=256)
        self._reported_ids = deque(maxlen=256)
        self._created_ids = deque(maxlen=256)
        self._unbound = deque()
        self._checks = set()
        self.interruption = PhoneInterruption(client.count)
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

    @property
    def awaiting_reply(self):
        """收尾必须涵盖全部未交付的话轮，包括上一问的后台核对。"""
        return bool(self.turns)

    @property
    def response_id(self):
        """只展示最近一问的活动响应。收包按各自的 ID 路由。"""
        return self.turn.response_id if self.turn and not self.turn.complete else None

    async def _speech_started(self, event):
        """百炼确认开口先暂停可续播的回答，按已发采样映射各自画面与播放重叠。"""
        item = event.get("item_id")
        if (self.speaking or not isinstance(item, str) or not 0 < len(item) <= 256 or item in self._items):
            return
        self._drop_image()
        self._items.append(item)
        self.item_id, self.speaking = item, True
        self.playing = [guard for guard in self.playing if guard.recoverable()]
        protected = bool(self.playing or self.turns or self.interruption.saved)
        if len(self.turns) >= MAX_TURNS:
            # 过载时先丢最早未确认的候选，保持已有声音连续，始终给新的停词留位置。
            stale = next((t for t in self.turns if t.waiting), self.turns[-1])
            if not stale.waiting:
                self.callbacks.on_task_event("reply_audio_failed", {"code": "followup_full"})
            self._discard(stale)
            self.client.count(phone_turn_overflow=1)
        if self.client.phone_usb:
            guards = self.playing + [t.guard for t in self.turns if not t.waiting]
            self.interruption.begin(item, guards)
        self.turn = CloudReply(self.client, self.devices, self.turn, item, protected)
        self.turns.append(self.turn)
        if self.client.phone_usb:
            self.phone = self.turn
            if protected:
                self.client.count(phone_interrupt_candidates=1)
        start = event.get("audio_start_ms")
        stamp = None
        if self.sent_ms and type(start) is int and 0 <= start <= self.sent_ms:
            stamp = self.last_stamp - (self.sent_ms - start) / 1000
        # 手机媒体时钟可能比到达时钟超前。只修正回采重叠判定，取图仍按原始开口时间。
        self.turn.overlap = stamp is not None and self.devices.playing_at(stamp, 0)
        if self.phone and stamp is not None and not self.turn.overlap and hasattr(self.devices, "_clock"):
            now = self.devices._clock()
            self.turn.overlap = stamp > now and self.devices.playing_at(now, 0)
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

    def _poll_photo(self):
        """单击查同款只创建独立查图，不追加伪语音、不占百炼实时输入项或响应编号。"""
        pending = self.client.take_photo(self.devices)
        if not pending:
            return
        image, guard = pending
        if (self.speaking or self.turns or self.interruption.saved or self.client.search_settings is None
                or self.client._stop.is_set() or not self.client.consent_image_search):
            self.client.photo_status(guard, False)
            return
        turn = CloudReply(self.client, self.devices, self.turn, object(), False)
        turn.guard = guard
        guard.topic, guard.interruptible = "search", True
        turn.frame, turn.fields = image, ("model",)
        turn.visual = turn.complete = True
        turn.waiting = False
        self.turns.append(turn)
        turn.check = asyncio.create_task(turn.verify(self._pump))
        self._checks.add(turn.check)
        turn.check.add_done_callback(self._check_done)
        self.client.photo_status(guard, True)

    def _discard(self, turn):
        """只清理指定话轮。已经交付的回复由各自的播放标记管理。"""
        self.interruption.resolve(turn.item_id)
        turn.close()
        if turn in self.turns:
            self.turns.remove(turn)

    def _stop_before(self, turn):
        """按开口顺序撤销旧声音和旧查询，迟到的停词不能误杀随后提出的新问题。"""
        cancelled = bool(self.playing)
        self.interruption.reset()
        for guard in self.playing:
            guard.set()
        self.playing.clear()
        while self.turns and self.turns[0] is not turn:
            self._discard(self.turns[0])
            cancelled = True
        if cancelled and self.phone:
            self.client.count(phone_interrupt_confirmed=1)

    def _pump(self):
        """保持提交次序与响应绑定，暂时跳过挂起项。旧音频、字幕和查图结果都等续播决定。"""
        while self.turns and not self.client._stop.is_set():
            turn = next((t for t in self.turns if not t.guard.suspended or t.guard.is_set()), None)
            if turn is None:
                return
            if turn.guard.is_set():
                if turn.waiting:
                    return
                self._discard(turn)
                continue
            if turn.waiting and (self.client.phone_usb or turn.protected):
                return
            if turn.notice:
                turn.deliver_local(*turn.notice)
                turn.notice = None
            if turn.check:
                if not turn.checked:
                    return
            elif turn.waiting or not turn.complete:
                # 长答尚在声卡排队时先在本轮合并小块，避免连续追问挤满实时队列。
                if self.devices.playback.qsize() >= 64 and not turn.guard.submitted:
                    return
                turn.release()
                return
            turn.release(complete=True)
            if turn.watchdog:
                turn.watchdog.cancel()
            if turn.visual:
                turn.last_visual = time.monotonic()
            self.turns.remove(turn)
            turn.guard.generating = False
            self.callbacks.on_listen()
            if turn.guard.recoverable():
                self.playing.append(turn.guard)
            if self.client.phone_usb:
                self.client.offer_resume(self.devices, self.interruption.offer(turn.guard))

    def _missing_transcript(self, turn):
        """超时只处理原始输入项，已播放内容不因转写迟到产生停顿。"""
        if turn in self.turns and turn.waiting and not self.client._stop.is_set():
            self._transcription({"item_id": turn.item_id, "type": "conversation.item.input_audio_transcription.failed"})

    def _missing_response(self, turn):
        """服务未返回对应响应时释放队列，迟到数据仍不能借用后续问题的播放权。"""
        # 仍未绑定的项只保留匿名 ID 占位。迟来的 created 不能消耗下一问的位置。
        if turn in self.turns and not turn.check and not turn.complete:
            self.client.count(cloud_response_timeouts=1)
            self._discard(turn)
            self._pump()

    def _committed(self, event):
        """一次提交只绑定一次自动响应，语音结束和提交两类事件可以先后到达。"""
        turn = self.turn
        if turn is None or event.get("item_id", self.item_id) != self.item_id or turn.committed:
            return
        if self.onsets and self.speaking:
            end = event.get("audio_end_ms")
            valid = type(end) is int and 0 <= end <= self.sent_ms
            self.onsets.close_turn(end if valid else self.sent_ms)
        self._drop_image()
        self.speaking = False
        turn.committed = True
        # 自动响应按提交顺序创建。即使背景已被丢弃也保留一个 ID 占位，避免把它的回答串给后问。
        if len(self._unbound) >= self._items.maxlen:
            raise BailianError("百炼积压了过多未确认的回复，请重新连接")
        self._unbound.append(turn.item_id)
        if turn in self.turns:
            if turn.waiting:
                turn.wait_for_transcript(self._missing_transcript)
            turn.watchdog = asyncio.get_running_loop().call_later(30, self._missing_response, turn)

    def _transcription(self, event):
        """以最终转写区分旁白、停播、续播决定和插话。控制句的自动响应只计量，不出声。"""
        item = event.get("item_id", self.item_id)
        turn = next((t for t in self.turns if t.item_id == item and t.waiting), None)
        if turn is None or self.client._stop.is_set():
            return
        if turn is self.turn:
            self._drop_image()
        text = event.get("transcript")
        expired = (not event["type"].endswith(".failed") and turn.deadline is not None
                   and asyncio.get_running_loop().time() >= turn.deadline.when())
        failed = event["type"].endswith(".failed") or expired or not isinstance(text, str) or not text.strip()
        text = "" if failed else text.strip()
        turn.cancel_deadline()
        turn.waiting = False
        stop = playback_stop(text, interrupting=turn.overlap, mobile=self.client.phone_usb)
        switch = followup_text(text)
        action = self.interruption.control(text) if self.client.phone_usb else ""
        if action and not stop:
            self.callbacks.on_user_transcript(text)
            self.client.count(transcriptions=1)
            self._discard(turn)
            self.interruption.decide(action)
            self._pump()
            self.callbacks.on_listen()
            return
        if stop or switch:
            self._stop_before(turn)
        if failed:
            self.client.count(transcription_failures=1)
        numeric = number_answer(switch or text) if self.client.phone_usb else ""
        if not stop and (turn.guard.is_set() or (turn.response_cancelled and "等于" not in numeric)
                         or not turn.classify(switch or text) or (failed and self.client.phone_usb)):
            self._discard(turn)
            self._pump()
            self.callbacks.on_listen()
            return
        if failed:
            self.callbacks.on_task_event("transcription_rejected", {"reason": "no_transcription"})
        else:
            self.callbacks.on_user_transcript(text)
            self.client.count(transcriptions=1)
        if stop:
            self._discard(turn)
            self.client.count(playback_stops=1)
            self.callbacks.on_task_event("playback_stopped", {})
            self.callbacks.on_listen()
        elif len(self.playing) >= MAX_TURNS:
            self._discard(turn)
            self.client.count(phone_turn_overflow=1)
            self.callbacks.on_task_event("reply_audio_failed", {"code": "followup_full"})
        else:
            if turn.protected:
                self.client.count(phone_followups_accepted=1)
            if self.client.phone_usb:
                self.interruption.resolve(turn.item_id, question=True)
                # 最终转写可能乱序，只有按开口次序最后一条前台答复可以附带确认提示。
                latest = next((t for t in reversed(self.turns) if not t.waiting
                               and not t.guard.suspended and not t.guard.is_set()), turn)
                self.interruption.bind(latest.guard)
                turn.guard.mark_number(numeric)
                if "model" in turn.fields:
                    turn.guard.topic = "search"
                turn.guard.interruptible = True
                turn.guard.protect(seconds=60, visual=turn.visual)
                if (self.interruption.saved or turn.response_cancelled) and "等于" in numeric:
                    turn.calculation = numeric
            if turn.visual_without_frame or turn.fields:
                turn.pending_text = ""
                turn.check = asyncio.create_task(turn.verify(self._pump))
            elif turn.calculation:
                turn.check = asyncio.create_task(turn.verify_calculation(self._pump))
            if turn.check:
                self._checks.add(turn.check)
                turn.check.add_done_callback(self._check_done)
        self._pump()

    def _check_done(self, task):
        """回收已结束的核对任务，异常交付必须由会话感知，禁止静默挂住整个队列。"""
        self._checks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            self.client.count(phone_check_failures=1)
            self.devices.error = "手机回答交付失败"

    def _response_created(self, response):
        """按提交顺序绑定自动响应，已静默的输入只消耗自己的名额。"""
        rid = response.get("id")
        if not isinstance(rid, str) or not 0 < len(rid) <= 256:
            raise BailianError("百炼回复缺少响应 ID")
        if rid in self._created_ids or rid in self._reported_ids:
            return
        self._created_ids.append(rid)
        self.client.count(responses_created=1)
        if self._unbound:
            item = self._unbound.popleft()
            turn = next((t for t in self.turns if t.item_id == item), None)
            if turn is not None:
                turn.response_id = rid

    def _response_done(self, response):
        """每个响应独立结算，包括已撤销或挂起的响应。播放顺序由前台话轮决定。"""
        rid = response.get("id")
        if not isinstance(rid, str) or not 0 < len(rid) <= 256 or rid in self._reported_ids:
            return
        self._reported_ids.append(rid)
        self.client.count(**usage_counts(response.get("usage")))
        turn = next((t for t in self.turns if t.response_id == rid), None)
        self.client.count(responses_done=1)
        if turn is None:
            return
        status = response.get("status")
        if status != "completed":
            if status not in ("cancelled", "canceled"):
                raise BailianError("百炼未能完成语音回复，请检查模型权限与额度")
            turn.audio.clear()
            turn.spoken = turn.pending_text = ""
            if turn.waiting and self.client.phone_usb and turn.protected:
                # 被撤销的是自动生成的声音。保留输入自己的转写期限，只允许本地控制和可核算的插话。
                turn.response_cancelled = turn.complete = True
            elif not turn.check:
                turn.guard.set()
            if turn.waiting:
                # 即使自动回答被撤销，用户的整句停词仍有自己的有效期。
                turn.finished.set()
                return
        elif turn.waiting:
            turn.wait_for_transcript(self._missing_transcript, completed=True)
        turn.complete = True
        turn.finished.set()
        self._pump()

    def _output(self, event):
        """各响应的音频、语音字幕和文本严格按 ID 分流，旧数据不能替新问题作证。"""
        rid = event.get("response_id")
        turn = next((t for t in self.turns if t.response_id == rid), None) if rid else None
        if turn is None or turn.complete or turn.cancelled() or turn.checked or turn.visual_without_frame:
            return
        kind = event["type"]
        if kind == "response.audio.delta":
            turn.stage(protocol.decode_audio(event.get("delta")))
        elif kind in ("response.audio_transcript.delta", "response.text.delta", "response.audio_transcript.done"):
            text = event.get("transcript" if kind.endswith(".done") else "delta")
            if not isinstance(text, str) or not text:
                return
            if self.client.phone_usb:
                turn.note_spoken(kind, text)
            if turn.fields or turn.calculation or (turn.text_source and turn.text_source != kind):
                return
            turn.text_source = kind
            turn.pending_text = (turn.pending_text + text)[-8192:]
        else:
            return
        self._pump()

    async def receive(self):
        """由服务端 VAD 自动提交并生成回复，客户端不额外发起第二次生成。"""
        while True:
            event = await protocol.receive(self.ws)
            kind = event["type"]
            if kind == "input_audio_buffer.speech_started":
                await self._speech_started(event)
            elif kind in ("input_audio_buffer.speech_stopped", "input_audio_buffer.committed"):
                self._committed(event)
            elif kind == "conversation.item.input_audio_transcription.delta":
                if self.pending_image and self.pending_image.preview and event.get("item_id") == self.item_id:
                    self.pending_image.preview.note(event, self.sent_ms)
                    await self._try_image()
            elif kind in ("conversation.item.input_audio_transcription.completed",
                          "conversation.item.input_audio_transcription.failed"):
                self._transcription(event)
            elif kind == "response.created":
                self._response_created(event["response"])
            elif kind == "response.done":
                self._response_done(event["response"])
            elif kind.startswith("response."):
                self._output(event)

    def _cancel_turns(self):
        """连接结束立即撤销所有待办、播放和查询，在退出事件循环前等待清理。"""
        self.interruption.reset()
        while self.turns:
            self._discard(self.turns[0])
        for guard in self.playing:
            guard.set()
        self.playing.clear()
        self._unbound.clear()

    async def stream(self, *, rotating=False):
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
                    self.interruption.expire()
                    self._poll_photo()
                    self._pump()
                await protocol.send(self.ws, "input_audio_buffer.append", audio=protocol.encode_audio(samples))
                self.client.count(audio_blocks_sent=1)
                await self._try_image()
            if rotating:
                self.callbacks.on_state("reconnecting", {"capture_paused": True})
            await asyncio.to_thread(self.devices.finish_input)
            self.interruption.reset()
            self._pump()
            if self.speaking and self.turn.waiting:
                self.turn.wait_for_transcript(self._missing_transcript)
            deadline = time.monotonic() + 48
            while time.monotonic() < deadline:
                if receiver.done():
                    await receiver
                if (self.devices.playback.empty() and not len(self.devices.pending_output)
                        and not self.client.playing_now()):
                    elapsed = time.monotonic() - last_input
                    if (not self.awaiting_reply and elapsed >= .5) or (elapsed >= 8 and not self._checks):
                        break
                await asyncio.sleep(.05)
        finally:
            self._drop_image()
            self._cancel_turns()
            receiver.cancel()
            await asyncio.gather(receiver, *self._checks, return_exceptions=True)


class BailianClient(VoiceClient):
    """复用本机音画设备与 Qt 生命周期，完全独立于本地推理、转写和工具。"""

    def __init__(self, *, settings: BailianConfig, consent_cloud=False, consent_image_search=False,
                 vad_mode=protocol.DEFAULT_VAD, **options):
        """保留本次显式选择的凭据和授权，不读取本地参考音或创建任务管线。"""
        super().__init__(**options)
        if consent_image_search is not False and (consent_image_search is not True or self.phone_usb is not True):
            raise ValueError("仅百炼手机输入可在本次启动单独授权图搜图")
        self.consent_image_search = consent_image_search
        self.search_settings = None
        if vad_mode not in protocol.VAD_MODES:
            raise ValueError("不支持的百炼语音检测模式")
        self.vad_mode = vad_mode
        self.settings = settings
        self.consent_cloud = consent_cloud
        self.device_kwargs.update(streaming=True, playback_prebuffer_seconds=.15)

    def stats(self):
        """对本次启动内所有会话的回执合并估价，保留原始总量字段。"""
        stats = super().stats()
        stats.update(price_bounds(stats, self.settings.api_host))
        return stats

    async def _session(self, *, rotating=False):
        """先完成鉴权与会话协商，再开设备，连接异常时也先停采集再退避。"""
        async with open_socket(self.settings) as ws:
            await protocol.initialize(ws, self.voice, vad_mode=self.vad_mode, phone_usb=self.phone_usb)
            if self._stop.is_set():
                return
            devices = self.device_factory(**self.device_kwargs)
            self._devices = devices
            try:
                await self._start_devices(devices)
                self.count(sessions_started=1)
                self.callbacks.on_state("ready")
                self._ready.set()
                await _Conversation(self, ws, devices).stream(rotating=rotating)
                self.count(sessions_completed=1)
            finally:
                await self._stop_devices(devices)

    async def run(self, *, max_sessions=None):
        """只为暂时断线做有限重试，不重试凭据和协议错误，不回退到另一模型。"""
        if not self.consent_devices or not self.consent_cloud:
            raise ValueError("启动百炼需要明确同意设备采集和云端传输")
        self.settings.validate()
        self.search_settings = self.settings if self.consent_image_search else None
        # 读取本次启动前的选择，轮换或重连不会触发复刻、变更音色或重新读取配置。
        self.voice = await asyncio.to_thread(selected_voice, self.settings)
        completed = failures = 0
        while not self._stop.is_set() and (max_sessions is None or completed < max_sessions):
            if not failures:
                self.callbacks.on_state("reconnecting" if completed else "connecting")
            try:
                await self._session(rotating=max_sessions is None or completed + 1 < max_sessions)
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
