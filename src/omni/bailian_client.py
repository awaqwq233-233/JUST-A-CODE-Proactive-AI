"""百炼实时语音客户端。主连接独占实时音画和话轮，独立的同音色短句不重放用户输入。"""

import asyncio
from collections import deque
from dataclasses import dataclass
import logging
import queue
import ssl
import time

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus, WebSocketException

from . import bailian_prompt, bailian_protocol as protocol
from .bailian_config import MODEL, BailianConfig
from .bailian_idle import PhoneIdle
from .bailian_protocol import BailianError
from .bailian_usage import price_bounds, usage_counts
from .bailian_voice import selected_voice
from .dialogue import playback_stop
from .phone_address import not_addressed, request_text
from .phone_playback_history import HeardReply, PlaybackHistory
from .phone_cloud import MAX_REPLY_SECONDS, CloudReply, PhoneImagePreview, catalog_voice, readout_voice
from .phone_dialogue import (LONG_COUNT_THRESHOLD, PhoneGuard, canonical_count, directed_turn, fact_followup,
                             fact_relation, followup_request, number_answer)
from .phone_interrupt import RESUME_CUES, PhoneInterruption
from .phone_receipt import CloudLine
from .phone_recall import recall_request
from .voice_activity import PhoneOnsets
from .voice_client import VoiceClient

# 正在说的内容独立于尚待转写、生成或查图的问题，分别限制积压。
MAX_TURNS = 9
_RESPONSE_IDLE = 30.
_QUEUE_WATERMARK = 64
_DRAIN_SECONDS = 48
_DRAIN_PROGRESS = 3.
# 轮换前留足建立连接和完成一段短答的时间。副回复不占用主话轮或断点。
_SIDE_MARGIN_MS = 20_000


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
        self._unbound_until = None
        self._checks = set()
        self._resume_task = self._resume_for = self._pending_offer = None
        self.interruption = PhoneInterruption(client.count)
        self.playback_history = PlaybackHistory()
        self.onsets = PhoneOnsets() if client.phone_usb else None
        self.pending_image = None
        self._work_factory = client.phone_work_factory
        self.work = self._session_work = self._work_factory() if self._work_factory is not None else None
        self._outstanding = {}
        self.idle = PhoneIdle() if client.phone_usb else None
        self.local_speech = False

    def side_connected(self):
        """只查本连接的授权和采集标记，允许声卡无锁撤销已排队的回执。"""
        return (self.client._phone_session is self and self.client._devices is self.devices
                and self.client._view_allowed() and not self.devices.error
                and not getattr(self.devices, "disconnected", False) and not self.devices.stop_event.is_set())

    def _task_connected(self):
        """只读当前连接的采集与任务许可。接单后此标记只撤回语音，不打断已归调度器管理的工作。"""
        stopped = getattr(self.devices, "stop_event", None)
        owner = getattr(self.client, "_phone_session", None)
        active = getattr(self.client, "_devices", None)
        return (self.work is not None and self.work is self._session_work
                and self.client.phone_work_factory is self._work_factory and self._work_factory is not None
                and self.client.phone_usb is True and self.client.consent_devices is True
                and self.client.consent_cloud is True and not self.client._stop.is_set()
                and (owner is self and active is self.devices or owner is None and active is None)
                and not getattr(self.devices, "disconnected", False) and not getattr(self.devices, "error", None)
                and (stopped is None or not stopped.is_set()))

    def room_for_side(self, *, starting=True):
        """有开口、未结响应、待续播、未播放完的声音或即将轮换时，不接受后台报告和调试。"""
        # 只限制新发起。已请求的短句可以在轮换之前收完，避免跨过保护线时吞掉刚收到的结果。
        margin = _SIDE_MARGIN_MS if starting else 0
        return (self.side_connected()
                and self.sent_ms + margin < self.client.session_seconds * 1000
                and not (self.speaking or self.local_speech or self.turns
                         or self._unbound and (self._unbound_until is None or time.monotonic() < self._unbound_until)
                         or self._outstanding or self.pending_image or self.interruption.reviews
                         or self.interruption.saved or self.interruption.prompt
                         or self._pending_offer or self._resume_task)
                and not any(guard.recoverable() for guard in self.playing)
                and self.devices.playback.empty() and not len(self.devices.pending_output)
                and not self.client.playing_now())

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
        if (self.client._stop.is_set() or age > 1000 or getattr(self.devices, "disconnected", False)
                or getattr(self.devices, "error", None)):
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
        report = self.idle.opening() if self.idle else None
        self._drop_image()
        self._items.append(item)
        self.item_id, self.speaking = item, True
        self.playing = [guard for guard in self.playing if guard.recoverable()]
        protected = bool(report or self.playing or self.turns or self.interruption.saved)
        if len(self.turns) >= MAX_TURNS:
            # 过载时先丢最早未确认的候选，保持已有声音连续，始终给新的停词留位置。
            stale = next((t for t in self.turns if t.waiting), self.turns[-1])
            if not stale.waiting:
                self.callbacks.on_task_event("reply_audio_failed", {"code": "followup_full"})
            self._discard(stale)
            self.client.count(phone_turn_overflow=1)
        if self.client.phone_usb:
            guards = self.playing + [t.guard for t in self.turns if not t.waiting]
            if report:
                guards.append(report)
            self.interruption.begin(item, guards)
        prior = self.turn.guard.heard_relation(self.interruption.clock()) if self.turn and self.client.phone_usb else None
        self.turn = CloudReply(self.client, self.devices, self.turn, item, protected, work=self.work)
        self.turn.guard.prior_relation = prior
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

    def _discard(self, turn):
        """只清理指定话轮。已经交付的回复由各自的播放标记管理。"""
        self.interruption.resolve(turn.item_id)
        if turn.guard in self.interruption.saved:
            # 原答可能在新答已交付后才被上游取消。撤回失效的断点与续问，保留新答的播放。
            self.interruption.discard_saved_before((turn.guard,))
            if not self.interruption.saved:
                self._cancel_resume()
        turn.close()
        if turn in self.turns:
            self.turns.remove(turn)

    def _supersede_before(self, turn):
        """新问题或决定确认时，未确认的较早输入只保留停词权限，已确认的任务仍可挂起。"""
        earlier = list(self.playing)
        for older in self.turns:
            if older is turn:
                break
            older.keep_stop_only(earlier)
            earlier.append(older.guard)

    def _stop_before(self, turn):
        """按开口顺序撤销旧声音和旧查询，迟到的停词不能误杀随后提出的新问题。"""
        if turn.superseded:
            self.interruption.discard_saved_before(turn.stop_targets)
            stopped = [guard for guard in self.playing if guard in turn.stop_targets]
            self.playing = [guard for guard in self.playing if guard not in turn.stop_targets]
        else:
            self.interruption.reset()
            self.playback_history.clear()
            stopped, self.playing = self.playing, []
            # 明确停止或换题也撤销待补的城市、指代和网站选择。迟到的停词无权擦除新问题的上下文。
            retract = getattr(self.work, "retract", None)
            if callable(retract):
                try:
                    retract()
                except Exception:
                    self.client.count(phone_work_retract_failed=1)
        cancelled = bool(stopped)
        for guard in stopped:
            guard.set()
        while self.turns and self.turns[0] is not turn:
            self._discard(self.turns[0])
            cancelled = True
        if cancelled and self.phone:
            self.client.count(phone_interrupt_confirmed=1)

    def _cancel_resume(self):
        """插话被替代、断点作废或连接断开时，未完成的播报不能进入下一轮。"""
        if self._resume_task and not self._resume_task.done():
            self._resume_task.cancel()
        self._resume_task = self._resume_for = self._pending_offer = None

    def _prepare_resume(self, answer):
        """原声确定未附确认才补句，与已经可以播放的新答并行。已缓存的同类提示无需连接。"""
        if (self.interruption.answer is not answer or self._resume_for is answer or self.interruption.reviews
                or self.client.consent_cloud is not True):
            return
        self._cancel_resume()
        topic = self.interruption.saved[0].topic
        if topic in self.client.resume_audio:
            return

        def obsolete():
            """答复失效或用户已经决定时，禁止迟到的提示重响。"""
            return (self.client._stop.is_set() or answer.is_set() or self.interruption.answer is not answer
                    or self._resume_for is not answer or not self.interruption.saved)

        async def prepare():
            """若答案先到，完成时补入同一播放队列。若提示先到，由交付答案的路径排序。"""
            pcm = await self.client.prompt_audio(RESUME_CUES[topic], obsolete)
            if obsolete():
                return
            if pcm is not None:
                self.client.resume_audio[topic] = pcm
            self._resume_task = None
            self._flush_offer()

        self._resume_for = answer
        self._resume_task = asyncio.create_task(prepare())
        self._checks.add(self._resume_task)
        self._resume_task.add_done_callback(self._check_done)

    def _offer_resume(self, turn):
        """只有最后一条前台回答交付后才允许提示，等待云端短句期间仍接受继续、取消和再次插话。"""
        if turn.reply_failed or not (turn.audible or turn.checked or turn.recalling):
            return
        offer = self.interruption.offer(turn.guard)
        if not offer:
            return
        if turn.asked_to_resume():
            # 提问和答案同属一段已核对的原声，用户的继续/拒绝应撤销这段声音的未播部分。
            self._cancel_resume()
            self.interruption.prompt = turn.guard
            self.client.count(cloud_resume_inline=1)
            return
        offer[1].protect(seconds=10, visual=False)
        self._pending_offer = offer
        self._flush_offer()

    def _flush_offer(self):
        """用户正说话或转写未定时不抢先发声。背景判定结束后才可交付，已应答则撤销。"""
        offer = self._pending_offer
        if not offer:
            return
        guard = offer[1]
        if guard is not self.interruption.prompt or guard.is_set():
            self._pending_offer = None
        elif not self._resume_task and not self.interruption.reviews and not guard.paused:
            # 新答无需等旧转写。可能作废的续问等候选全部判定后才请求，同一个断点只发一次。
            self._prepare_resume(self.interruption.answer)
            self._pending_offer = offer if self._resume_task else None
            if self._pending_offer:
                return
            self.client.offer_resume(self.devices, offer)
            guard.generating = False

    def _missing_audio(self, turn):
        """普通主答失败时仅报一次，不拿自由字幕补读。临时插话的原始断点仍由用户决定。"""
        guard = turn.guard
        if guard.paused and not guard.suspended:
            return True
        turn.reply_failed = True
        self.client.count(phone_reply_audio_missing=1)
        self.callbacks.on_task_event("reply_audio_failed", {"code": "response_audio_missing"})
        if guard.suspended:
            # 坏的是挂起的原答。撤销该断点和可能已排队的续问，不在正常插答前补播错误。
            self._discard(turn)
            return False
        if guard.submitted:
            # incomplete 可能在首音播放后才来。先撤销残声，不解锁它的预缓冲，再给提示独立游标。
            guard.set()
            turn.guard = PhoneGuard()
            for valid in guard.playback_permissions():
                turn.guard.bind_validity(valid)
            if self.interruption.answer is guard:
                self.interruption.bind(turn.guard)
        turn.audio.clear()
        turn.samples = 0
        if turn.pending_text:
            self.client.deliver_text(turn.pending_text)
            turn.pending_text = ""
        turn.guard.relation = None
        turn.guard.receipt_only = True
        if (not turn.failure_eligible or not turn.failure_access or turn.cancelled()
                or not turn.guard.bind_validity(turn.failure_access)):
            return False
        turn.guard.protect(seconds=8, visual=False)
        turn.guard.interruptible = True
        turn.pending_narration = bailian_prompt.REPLY_MISSING, "phone_reply_notice"
        self._start_check(turn, turn.verify(self._pump))
        return True

    def _pump(self):
        """保持提交次序与响应绑定，暂时跳过挂起项。旧音频、字幕和查图结果都等续播决定。"""
        # 工具接管或停播后原话轮的 watchdog 已取消。未收到 done 的旧 ID 只能暂时阻挡副回复。
        # 活跃长答仍由 turns、播放游标和独立进度计时保护，迟到的 done 仍以原 ID 正常结算。
        if self._outstanding:
            now = time.monotonic()
            while self._outstanding:
                rid = next(iter(self._outstanding))
                if self._outstanding[rid] > now:
                    break
                del self._outstanding[rid]
                if not any(t.response_id == rid for t in self.turns):
                    self.client.count(phone_orphan_responses=1)
        if self.interruption.saved:
            # 已经进入耳机队列的旧答不再位于 turns，提前清理失效断点和待播续问。
            for pending in tuple(self.turns):
                if pending.guard.suspended and pending.missing_answer:
                    self._missing_audio(pending)
            self.interruption.expire()
        if self._resume_for and (self.interruption.answer is not self._resume_for or self._resume_for.is_set()):
            self._cancel_resume()
        self._flush_offer()
        while self.turns and not self.client._stop.is_set():
            turn = next((t for t in self.turns if not (t.waiting and t.superseded)
                         and (not t.guard.suspended or t.guard.is_set())), None)
            if turn is None:
                return
            if turn.guard.is_set():
                if turn.waiting:
                    return
                self._discard(turn)
                continue
            if turn.waiting and (self.client.phone_usb or turn.protected):
                return
            if turn.guard.paused and (turn.handles_task or turn.brand_narration or turn.guard.product_question
                                      or turn.readout_frame is not None or turn.readout_line is not None):
                return
            if not turn.check and (turn.pending_brand() or turn.pending_readout()):
                if turn.complete and not turn.guard.paused:
                    self._start_check(turn, turn.verify(self._pump))
                return
            if turn.foreground is not None and not turn.guard.paused:
                turn.foreground.set()
            if turn.pending_narration:
                if turn.checked and not turn.guard.paused:
                    # 原图已核实，恢复时只请求尚未生成的同音色短句。
                    self._start_check(turn, turn.verify(self._pump))
                return
            if turn is self.turn and turn.checked and turn.fields == ("model",) and not turn.handles_task:
                if turn.notice:
                    line = turn.notice[0] if turn.notice[2] == "phone_label_evidence" else ""
                    self.playback_history.publish_model(turn.guard, line)
                elif turn.pending_text:
                    self.playback_history.publish_model(turn.guard, turn.pending_text)
            if turn.notice:
                notice = turn.notice
                reread = notice[0] if turn.guard.repeat_model is not None else None
                turn.deliver_pending_notice()
                if self.idle and turn.guard.report_claim is not None:
                    self.idle.keep_checked(self, turn.guard, notice)
                if reread and not turn.cancelled():
                    self.playback_history.remember(turn.guard, "", reread)
            if turn.check:
                if not turn.checked:
                    return
            elif turn.waiting or not turn.complete:
                # 长答尚在声卡排队时先在本轮合并小块，避免连续追问挤满实时队列。
                if (self.devices.playback.qsize() >= _QUEUE_WATERMARK
                        and (turn.streaming_reply or not turn.guard.submitted)):
                    return
                turn.release()
                return
            elif turn.missing_answer and self._missing_audio(turn):
                return
            turn.release(complete=True)
            if turn.watchdog:
                turn.watchdog.cancel()
            if turn.visual or turn.fields:
                turn.last_visual = time.monotonic()
                if turn is self.turn:
                    if turn.products and turn.guard.submitted and not turn.cancelled():
                        turn.products.publish(turn.guard, turn.label_evidence)
                    if turn.guard.answer_copy is not None and not turn.cancelled():
                        caption = turn.label_evidence if turn.guard.model_receipt else turn.caption()
                        self.playback_history.remember(turn.guard, turn.recall_question, caption)
                        turn.recall_question = ""
                    turn.observe()
            self.turns.remove(turn)
            turn.guard.generating = False
            self.callbacks.on_listen()
            if turn.guard.recoverable():
                self.playing.append(turn.guard)
            if self.client.phone_usb:
                self._offer_resume(turn)

    def _missing_transcript(self, turn):
        """超时只处理原始输入项，已播放内容不因转写迟到产生停顿。"""
        if turn in self.turns and turn.waiting and not self.client._stop.is_set():
            self._transcription({"item_id": turn.item_id, "type": "conversation.item.input_audio_transcription.failed"})

    def _seal_stream(self, turn):
        """超时或超出长答预算时封住本地输出，保留原游标。迟到的完成事件仍独立结算。"""
        # 服务的取消事件无法指定响应，不向主连接发送可能取消另一问的全局指令。
        if turn.watchdog:
            turn.watchdog.cancel()
        self._outstanding.pop(turn.response_id, None)
        turn.complete = turn.truncated = turn.caption_invalid = turn.voice_invalid = True
        turn.finished.set()
        self.client.count(phone_reply_truncated=1)
        self.callbacks.on_task_event("reply_audio_failed", {"code": "response_tail_truncated"})
        self._pump()

    def _missing_response(self, turn):
        """普通回答按最后一次音频进度续期。一直没有实际声音的响应仍按原期限退出。"""
        # 仍未绑定的项只保留匿名 ID 占位。迟来的 created 不能消耗下一问的位置。
        if turn in self.turns and not turn.check and not turn.complete:
            if turn.streaming_reply and turn.audible and not turn.cancelled():
                remaining = min(turn.response_limit, turn.last_audio + _RESPONSE_IDLE) - time.monotonic()
                if remaining > 0:
                    # 仅旧定时器触发时才重新安排，避免为每个小包创建和取消定时器。
                    turn.watchdog = asyncio.get_running_loop().call_later(remaining, self._missing_response, turn)
                    return
                self.client.count(cloud_response_timeouts=1)
                self._seal_stream(turn)
                return
            self.client.count(cloud_response_timeouts=1)
            self._outstanding.pop(turn.response_id, None)
            if turn.guard.cloud_reply and not turn.cancelled():
                turn.reply_incomplete = True
                turn.reject_voice()
            else:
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
        # 最后一次提交超过正常等待时间且已无主话轮时，让出空闲播报；仍保留原 ID 占位防串答。
        self._unbound_until = time.monotonic() + _RESPONSE_IDLE
        if turn in self.turns:
            if turn.waiting:
                turn.wait_for_transcript(self._missing_transcript)
            turn.response_limit = time.monotonic() + MAX_REPLY_SECONDS
            turn.watchdog = asyncio.get_running_loop().call_later(_RESPONSE_IDLE, self._missing_response, turn)

    def _classify(self, turn, text):
        """新视觉问题一经确认即撤掉旧指代。即使缺图、自动回答已取消或查图尚未结束，也不能借用旧物。"""
        if turn.recalling:
            turn.visual = False
            turn.frame = turn.brand_frame = turn.search_validity = None
            return True
        if not turn.classify(text):
            return False
        if self.client.phone_usb and turn is self.turn and (turn.fields or turn.visual or turn.visual_without_frame):
            self.playback_history.invalidate_focus()
            if (turn.visual and not turn.fields and not turn.handles_task and not turn.visual_without_frame
                    and not turn.guard.manual and turn.brand_frame is None and not turn.superseded):
                turn.recall_question = text
                turn.guard.answer_copy = HeardReply()
        if (self.work is not None and turn is self.turn and not turn.guard.product_followup
                and (turn.visual or turn.fields or turn.visual_without_frame or turn.plan_failed)):
            # 分类服务异常时也无法证明这一句没有换物，不能把上一次的物品交给下一条指令。
            # 挂起的旧问题仍可在用户同意后做完自己的事，但不再有权限覆盖新物品的观察。
            for former in self.turns:
                former.observation_pending = False
            turn.observe(reset=True)
        return True

    def _transcription(self, event):
        """以最终转写区分旁白、停播、续播决定和插话。控制句的自动响应只计量，不出声。"""
        item = event.get("item_id", self.item_id)
        turn = next((t for t in self.turns if t.item_id == item and t.waiting), None)
        if turn is None or self.client._stop.is_set():
            return
        index = event.get("content_index", 0)
        complete = (event["type"] == "conversation.item.input_audio_transcription.completed"
                    and type(index) is int and index == 0 and event.get("status", "completed") == "completed"
                    and event.get("is_final", True) is True and event.get("incomplete_details") is None
                    and all(event.get(key, False) is False for key in ("truncated", "incomplete", "partial")))
        bound = complete and event.get("item_id") == turn.item_id and turn.committed
        if self.client.phone_usb and not bound and not event["type"].endswith(".failed"):
            # 截断或未绑定的片段不能启动型号、品牌检索或工作。保留原期限等同一项的完整转写。
            if complete and turn is self.turn and not turn.committed:
                self._drop_image()
            # 老版普通语音协议允许省略项号。会话有任何检索或工具授权时不能借此绑定当前问题。
            if (not complete or not turn.committed or "item_id" in event or self.work is not None
                    or self.client.consent_web_search or self.client.consent_reverse_search
                    or self.client.consent_image_search or getattr(self.client, "consent_brand_search", False)):
                if self.work is not None:
                    self.client.count(phone_work_unbound=1)
                else:
                    self.client.count(phone_transcript_unbound=1)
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
        if self.client.phone_usb and not_addressed(text):
            self.client.count(phone_background_ignored=1)
            self._discard(turn)
            self._pump()
            self.callbacks.on_listen()
            return
        original_text = text
        if self.client.phone_usb:
            turn.limit_view(original_text)
            text = request_text(text)
        active = (self.interruption.playback_action(item, text)
                  if self.client.phone_usb and bound and not turn.superseded else "")
        if active == "pause":
            self.callbacks.on_user_transcript(original_text)
            self.client.count(transcriptions=1, phone_playback_pauses=1)
            self._supersede_before(turn)
            self.interruption.resolve(item, question=True)
            self._discard(turn)
            self._pump()
            self.callbacks.on_listen()
            return
        stop = active == "decline" or playback_stop(text, interrupting=turn.overlap, mobile=self.client.phone_usb)
        if turn.superseded and not stop:
            self._discard(turn)
            self._pump()
            self.callbacks.on_listen()
            return
        switch, retire = followup_request(text, suspended=bool(self.interruption.saved))
        action = self.interruption.control(text) if self.client.phone_usb else ""
        if self.client.phone_usb and not action and self.interruption.echoes_offer(text):
            self._discard(turn)
            self._pump()
            self.callbacks.on_listen()
            return
        if action == "clarify":
            # 目标与当前断点相撞时只允许签发澄清。未启用任务通道时保留原提示，不再猜查询对象。
            issue = getattr(self.work, "clarify_query", None)
            if bound and turn is self.turn and callable(issue):
                turn.plan = issue(text)
            if turn.plan is None:
                self._discard(turn)
                self._pump()
                self.callbacks.on_listen()
                return
        elif action and not stop:
            self.callbacks.on_user_transcript(original_text)
            self.client.count(transcriptions=1)
            self._supersede_before(turn)
            following = self.interruption.following(item)
            self._discard(turn)
            self.interruption.decide(action, following=following)
            self._pump()
            self.callbacks.on_listen()
            return
        if stop or retire:
            self._stop_before(turn)
            if stop and not turn.superseded and self.idle:
                self.idle.cancel()
        if failed:
            self.client.count(transcription_failures=1)
        numeric = number_answer(switch or text) if self.client.phone_usb else ""
        if numeric and turn is self.turn and not (turn.guard.is_set() or stop or failed):
            forget = getattr(self.work, "forget_followups", None)
            if callable(forget):
                forget()
        receipt = None
        if (self.client.phone_usb and turn is self.turn and bound
                and not (turn.guard.is_set() or stop or failed or switch or numeric or turn.handles_task)):
            old, receipt = self.playback_history.resolve(text)
            if old:
                if turn.guard.bind_validity(old.current):
                    turn.guard.replay_copy = old
            elif receipt:
                if turn.guard.bind_validity(receipt.current):
                    turn.guard.repeat_model = receipt
                    turn.guard.answer_copy = HeardReply()
            elif self.playback_history.brand_reference(text):
                # 仅给本轮普通视觉解释补主语。confirm_brand 仍然只签原来那句，不另行请示外站。
                switch = "这是什么牌子"
        if (self.client.phone_usb and turn is self.turn and bound and not (turn.guard.is_set() or stop or failed)):
            turn.products = self.playback_history.products
            turn.work_allowed = self._task_connected
            eligible = (not (switch or numeric or turn.handles_task or turn.recalling)
                        and (self.client.consent_web_search or self.client.consent_reverse_search)
                        and turn.search_validity is not None and turn.search_validity())
            if receipt:
                turn.products.repeat(turn.guard, receipt.origin)
            else:
                turn.products.begin(turn.guard, text, enabled=eligible, frame=bool(turn.frame))
            if not (switch or numeric or turn.handles_task or turn.guard.product_followup or turn.recalling):
                turn.recall_missing = recall_request(text)
        if not (turn.guard.is_set() or stop or failed or numeric or turn.handles_task or turn.guard.product_followup
                or turn.recalling) and self.work is not None:
            unknown = turn is not self.turn or any(t.waiting and not t.superseded for t in self.turns)
            turn.plan_task(switch or text, uncertain_order=unknown)
            if getattr(turn.plan, "kind", None) == "control":
                self._drop_withdrawn(turn)
        if turn.handles_task:
            turn.guard.bind_validity(self._task_connected)
            if getattr(turn.plan, "kind", "") == "control":
                # 一次性的状态查询或控制没有可恢复的执行断点。查库返回前被插问也不能让用户续它。
                turn.guard.receipt_only = True
                if self.idle:
                    voice, settings = self.client.voice, self.client.settings
                    turn.guard.report_authorized = lambda *, reconnect=False: (
                        self.idle._authorized(self) and self.client.voice == voice and self.client.settings is settings)
        # 检索资格只取完整的原始语句。不能把否定、转述或工具尾句切掉，再拿局部问句发图。
        if bound and turn is self.turn and not (failed or stop or switch or numeric or turn.handles_task or turn.recalling):
            turn.confirm_brand(text)
        # 原句已先走完控制、工具、复听与授权判定。只读省略问句只影响普通问答的接纳，不改服务器输入。
        related = ""
        if (bound and turn is self.turn and turn.guard.prior_relation
                and not (failed or stop or switch or numeric or turn.handles_task or turn.plan_failed or turn.recalling
                         or turn.guard.product_followup or turn.brand_question)):
            related = fact_followup(text, turn.guard.prior_relation, self.interruption.clock())
        # 分类后普通视觉问答会释放开口图。仅在同一完整输入项确实需要读数时才继续保留。
        opening = turn.frame
        # 后一句开口不意味着撤回前一句。已被完整新问取代的草稿有 superseded 标记。
        # 只有已绑定、无图且无需引用旧物的普通查询允许等候后一句判定。实际提交仍须 _may_start。
        queued_query = (bound and not turn.superseded and getattr(turn.plan, "kind", None) == "web"
                        and not (turn.plan.view or turn.plan.fields or turn.plan.prior or turn.plan.local_read))
        if not stop and (turn.guard.is_set() or turn.handles_task and turn is not self.turn and not queued_query
                         or not self._classify(turn, switch or related or text)
                         or (failed and self.client.phone_usb)
                         or (turn.response_cancelled and not turn.handles_task and not turn.recalling
                             and not (turn.reply_incomplete and turn.ordinary_answer(bound, numeric))
                             and "等于" not in numeric and not (turn.fields and turn.frame))):
            self._discard(turn)
            self._pump()
            self.callbacks.on_listen()
            return
        if failed:
            self.callbacks.on_task_event("transcription_rejected", {"reason": "no_transcription"})
        else:
            if bound and turn is self.turn and opening and not (stop or switch or related or numeric):
                turn.confirm_readout(text, opening)
            self.callbacks.on_user_transcript(original_text)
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
                self._supersede_before(turn)
                # 回包次序不代表开口次序。在移除本项之前取得仍未判定的后句，旧输入不能暂停新答。
                following = self.interruption.following(turn.item_id)
                self.interruption.resolve(turn.item_id, question=True)
                if following:
                    self.interruption.hold_resume(turn.guard, following)
                # 最终转写可能乱序，只有按开口次序最后一条前台答复可以附带确认提示。
                latest = next((t for t in reversed(self.turns) if not t.waiting
                               and not t.guard.suspended and not t.guard.is_set()), turn)
                self.interruption.bind(latest.guard)
                if self.interruption.saved:
                    latest.resume_topic = self.interruption.saved[0].topic
                    latest.resume_sequence = self.interruption.saved[0].count_sequence
                if not latest.handles_task and (
                        latest.fields or latest.visual_without_frame
                        or latest.response_cancelled and not latest.reply_incomplete):
                    # 查图证据与被撤销的原声不会夹带问题，检索或补算时即可并行准备确认。
                    self._prepare_resume(latest.guard)
                turn.guard.mark_number(numeric)
                # 要有同一已提交输入项的完整转写；兼容旧协议的无项号字幕不得扩大音频预算。
                turn.guard.long_count = (bound and not turn.handles_task and not turn.fields
                                         and len(canonical_count(numeric)) > LONG_COUNT_THRESHOLD)
                # 只有已绑定的普通主答能用持续出声的进展延长轮换；图像、工具、数列各走原期限。
                if turn.ordinary_answer(bound, numeric):
                    turn.confirm_ordinary()
                turn.failure_eligible = (turn.guard.cloud_reply and not turn.local_view_only
                                         and (turn.protected or directed_turn(related or switch or text)))
                if turn.guard.cloud_reply and not (turn.plan_failed or switch):
                    turn.guard.relation = fact_relation(related or text)
                if ("model" in turn.fields or turn.guard.product_followup) and not turn.handles_task:
                    turn.guard.topic = "search"
                turn.guard.interruptible = True
                if "等于" in numeric:
                    turn.calculation = numeric
                # 长答超过一分钟后，恰好听完一个音频块也仍能在下一块到达前插问。
                seconds = self.client.session_seconds + 48 if turn.handles_task else 60
                turn.guard.protect(seconds=MAX_REPLY_SECONDS if turn.streaming_reply or turn.guard.long_count
                                   else seconds, visual=turn.visual)
            if turn.recalling:
                turn._discard_primary()
                turn.complete = True
                turn.finished.set()
                if turn.recall_missing or turn.guard.repeat_model is not None:
                    if turn.recall_missing:
                        self.client.count(phone_visual_recall_misses=1)
                    else:
                        self.client.count(phone_model_rereads=1)
                    self._start_check(turn, turn.verify(self._pump))
                else:
                    clip = turn.guard.replay_copy
                    pcm = clip.audio()
                    if pcm is not None and not turn.cancelled():
                        turn.notice = clip.caption, pcm, "phone_visual_recall"
                        self.client.count(phone_visual_recalls=1)
                    else:
                        turn.guard.set()
            elif turn.visual_without_frame or turn.fields or turn.handles_task:
                turn.pending_text = ""
                self._start_check(turn, turn.verify(self._pump))
            elif turn.calculation:
                self._start_check(turn, turn.verify_calculation(self._pump))
        self._pump()

    def _start_check(self, turn, work):
        """原查询和恢复后的短句共用收尾、取消与异常回收，不能重复调度同一个结果。"""
        turn.checked = False
        turn.check = asyncio.create_task(work)
        self._checks.add(turn.check)
        turn.check.add_done_callback(self._check_done)

    def _check_done(self, task):
        """回收已结束的核对任务，异常交付必须由会话感知，禁止静默挂住整个队列。"""
        self._checks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            self.client.count(phone_check_failures=1)
            self.devices.error = "手机回答交付失败"

    def _drop_withdrawn(self, decision):
        """在确认新插话前清走明确撤销的待办。已受理任务、普通话题和其它开口不受影响。"""
        withdrawn = getattr(self.work, "withdrawn", None)
        if not callable(withdrawn):
            return
        for turn in tuple(self.turns):
            if turn is decision:
                break
            if turn.plan is not None and withdrawn(turn.plan):
                self._discard(turn)

    def _response_created(self, response):
        """按提交顺序绑定自动响应，已静默的输入只消耗自己的名额。"""
        if self.client.voice and response.get("voice", self.client.voice) != self.client.voice:
            raise BailianError("百炼实时回复与所选音色不符")
        rid = response.get("id")
        if not isinstance(rid, str) or not 0 < len(rid) <= 256:
            raise BailianError("百炼回复缺少响应 ID")
        if rid in self._created_ids or rid in self._reported_ids:
            return
        self._created_ids.append(rid)
        if self.client.phone_usb:
            self._outstanding[rid] = time.monotonic() + _RESPONSE_IDLE
        self.client.count(responses_created=1)
        if self._unbound:
            item = self._unbound.popleft()
            if not self._unbound:
                self._unbound_until = None
            turn = next((t for t in self.turns if t.item_id == item), None)
            if turn is not None:
                turn.response_id = rid

    def _response_done(self, response):
        """每个响应独立结算，包括已撤销或挂起的响应。播放顺序由前台话轮决定。"""
        rid = response.get("id")
        if not isinstance(rid, str) or not 0 < len(rid) <= 256 or rid in self._reported_ids:
            return
        self._reported_ids.append(rid)
        self._outstanding.pop(rid, None)
        self.client.count(**usage_counts(response.get("usage")))
        turn = next((t for t in self.turns if t.response_id == rid), None)
        self.client.count(responses_done=1)
        if turn is None or turn.truncated or turn.recalling or turn.reply_incomplete:
            return
        status = response.get("status")
        if (status == "completed" and self.client.voice
                and response.get("voice", self.client.voice) != self.client.voice):
            turn.guard.set()
            raise BailianError("百炼实时回复与所选音色不符")
        if status != "completed":
            if status not in ("cancelled", "canceled") and not (self.client.phone_usb and status == "incomplete"):
                raise BailianError("百炼未能完成语音回复，请检查模型权限与额度")
            if status == "incomplete":
                self.client.count(cloud_responses_incomplete=1)
                turn.reply_incomplete = True
            turn.reject_voice()
            if (not turn.check and not (turn.waiting and self.client.phone_usb)
                    and not (turn.reply_incomplete and turn.guard.cloud_reply)):
                turn.guard.set()
            if turn.waiting:
                # 回复失效不缩短手机输入的有效期。整句到达后才判断是否能独立核算、查图或控制。
                return
        else:
            if self.client.phone_usb and not turn.superseded:
                turn.finish_voice(response)
            if turn.waiting:
                turn.wait_for_transcript(self._missing_transcript, completed=True)
        turn.complete = True
        turn.finished.set()
        self._pump()

    def _output(self, event):
        """各响应的音频、语音字幕和文本严格按 ID 分流，旧数据不能替新问题作证。"""
        rid = event.get("response_id")
        turn = next((t for t in self.turns if t.response_id == rid), None) if rid else None
        if (turn is None or turn.complete or turn.cancelled() or turn.visual_without_frame
                or (turn.checked or turn.pending_narration) and not turn.accepting_detail
                or turn.handles_task and not (turn.needs_caption or turn.fields)):
            return
        kind = event["type"]
        if self.client.phone_usb and kind in ("response.audio.delta", "response.audio.done",
                                              "response.audio_transcript.delta", "response.audio_transcript.done"):
            if not turn.note_voice_item(event):
                return
        if kind == "response.audio.delta":
            if ((turn.streaming_reply and turn.response_limit and time.monotonic() >= turn.response_limit)
                    or turn.stage(protocol.decode_audio(event.get("delta")))):
                self._seal_stream(turn)
                return
        elif kind in ("response.audio_transcript.delta", "response.text.delta", "response.audio_transcript.done"):
            text = event.get("transcript" if kind.endswith(".done") else "delta")
            if (self.client.phone_usb and kind == "response.audio_transcript.done" and text == ""
                    and (turn.waiting or turn.brand_search) and not (turn.audible or turn.spoken or turn.resume_tail)):
                # 同一项没有声音、没有字幕增量，末尾的空字幕也不是一段可用的视觉回答。
                # 最终仍按整句授权决定是否仅为单问品牌复核原图。
                return
            if not isinstance(text, str) or not text:
                if self.client.phone_usb and kind.startswith("response.audio_transcript."):
                    turn.voice_invalid = True
                return
            if self.client.phone_usb:
                turn.note_spoken(kind, text)
            if turn.fields or turn.calculation or turn.handles_task or (turn.text_source and turn.text_source != kind):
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
                if self.phone and self.pending_image and self.item_id and event.get("item_id") == self.item_id:
                    # 草稿只准拦住仍在本地的原帧。不能凭草稿发图、触发工具、停播或更改已绑定的权限。
                    from .phone_view_only import local_view_required
                    words, tail = event.get("text"), event.get("stash", "")
                    if (type(event.get("content_index")) is int and event["content_index"] == 0
                            and type(words) is str and type(tail) is str and len(words) + len(tail) <= 128
                            and local_view_required(words + tail)):
                        self._drop_image(filtered=True)
                        self.client.count(phone_images_local_limit=1)
                    elif self.pending_image.preview:
                        self.pending_image.preview.note(event, self.sent_ms)
                        await self._try_image()
            elif kind in ("conversation.item.input_audio_transcription.completed",
                          "conversation.item.input_audio_transcription.failed"):
                # 预处理只在本机工作线程完成，返回后仍由 _transcription 对照原始语音项、期限和绑定状态。
                from .phone_semantic import bind, propose
                proposal = None
                if self.client.phone_usb and kind.endswith(".completed") and isinstance(event.get("transcript"), str):
                    proposal = await asyncio.to_thread(propose, event["transcript"].strip())
                with bind(proposal):
                    self._transcription(event)
            elif kind == "response.created":
                self._response_created(event["response"])
            elif kind == "response.done":
                self._response_done(event["response"])
            elif kind.startswith("response."):
                self._output(event)

    def _cancel_turns(self):
        """连接结束立即撤销所有待办、播放和查询，在退出事件循环前等待清理。"""
        if self.client._phone_session is self:
            self.client._phone_session = None
        if self.idle:
            self.idle.disconnect(self)
        self.interruption.reset()
        self.playback_history.clear()
        self._cancel_resume()
        while self.turns:
            self._discard(self.turns[0])
        for guard in self.playing:
            guard.set()
        self.playing.clear()
        self._unbound.clear()
        self._unbound_until = None
        self._outstanding.clear()
        # 未听的主动进度查询还要核对原工作台和授权。关闭后再解绑，不能凭新连接的同意归还旧文字。
        work = self._session_work
        if work is not None:
            try:
                work.close()
            except Exception:
                self.client.count(phone_work_close_failed=1)
        self.work = self._session_work = self._work_factory = None

    def _check_input(self):
        """取包等待期间也可能断流。已失效连接的旧声音不得上行，非传输类错误继续直接失败。"""
        if getattr(self.devices, "disconnected", False):
            raise ConnectionError("USB 连接中断")
        if self.devices.error:
            raise BailianError("采集异常，请检查设备和音频队列")

    def _has_count_tail(self):
        """仅已绑定的长数列有排队或背压暂存音频时延长轮换，取消和暂停不延长。"""
        if not self.client.phone_usb or self.client._stop.is_set():
            return False

        def pending(guard, staged=0):
            """声卡可能在两次轮询之间恰好读空队列，此时还要计算尚未出队的样本。"""
            return (guard.long_count and not guard.is_set() and not guard.suspended and not guard.paused
                    and guard.submitted + staged > guard.consumed)

        return (any(pending(guard) for guard in self.playing)
                or any(pending(turn.guard, turn.samples) for turn in self.turns))

    def _has_reply_tail(self, now):
        """仅凭声卡最近确实交付的样本延长普通长答，服务器持续发包或声卡卡住均不能续期。"""
        if not self.client.phone_usb or self.client._stop.is_set():
            return False

        def pending(guard, staged=0):
            """声卡队列暂时读空时也检查同一响应被水位线暂存的尾包。"""
            return (guard.cloud_reply and not guard.is_set() and not guard.suspended and not guard.paused
                    and guard.submitted + staged > guard.consumed and guard.last_played_at is not None
                    and guard.first_audible is not None and guard.consumed > guard.first_audible
                    and now - guard.last_played_at < _DRAIN_PROGRESS)

        return (any(pending(guard) for guard in self.playing)
                or any(pending(turn.guard, turn.samples) for turn in self.turns))

    async def stream(self, *, rotating=False):
        """全双工持续发送 100ms 采样，收尾限时等待已生成音频，手动停止直接撤销。"""
        receiver = asyncio.create_task(self.receive())
        last_input = time.monotonic()
        if self.client.phone_usb:
            self.client._phone_session = self
        try:
            while self.sent_ms < self.client.session_seconds * 1000:
                if receiver.done():
                    await receiver
                self._check_input()
                try:
                    samples, stamp, onset = await asyncio.to_thread(self._read_audio, self.sent_ms + 100)
                except queue.Empty:
                    if time.monotonic() - last_input > 3:
                        raise ConnectionError("未收到音频")
                    continue
                if receiver.done():
                    await receiver
                self._check_input()
                last_input = time.monotonic()
                self.sent_ms += 100
                if self.sent_ms % 1000 == 0:
                    self.playback_history.expire()
                self.last_stamp = stamp
                if self.onsets:
                    self.onsets.record(onset)
                    self.interruption.expire()
                    self._pump()
                    segment = self.onsets.segmenter
                    self.local_speech = bool(segment.voiced or segment.discarding)
                    self.idle.poll(self, onset=onset)
                await protocol.send(self.ws, "input_audio_buffer.append", audio=protocol.encode_audio(samples))
                self.client.count(audio_blocks_sent=1)
                await self._try_image()
                if self.onsets:
                    # 手机积压的采样可能连续写入而不阻塞。给开口、打断事件一次调度机会，
                    # 避免上行时钟先冲过开口图的一秒有效期；不延长旧帧的发送期限。
                    await asyncio.sleep(0)
            if self.client._phone_session is self:
                self.client._phone_session = None
            if self.idle:
                self.idle.disconnect(self)
            if rotating:
                self.callbacks.on_state("reconnecting", {"capture_paused": True})
            await asyncio.to_thread(self.devices.finish_input)
            self.interruption.reset()
            self._pump()
            if self.speaking and self.turn.waiting:
                self.turn.wait_for_transcript(self._missing_transcript)
            draining = time.monotonic()
            while not self.client._stop.is_set():
                now = time.monotonic()
                elapsed = now - draining
                pending = (self.turns or elapsed >= _DRAIN_SECONDS) and (
                    self._has_count_tail() or self._has_reply_tail(now))
                if elapsed >= _DRAIN_SECONDS and (elapsed >= MAX_REPLY_SECONDS + 1 or not pending):
                    break
                if receiver.done():
                    await receiver
                if self.turns and pending:
                    # 最后一包上行后仍需卸下长数列和普通长答被声卡背压暂存的小块。
                    self._pump()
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
    """复用本机音画设备与 Qt 生命周期。手机任务单独授权，不加载本地语音模型。"""

    def __init__(self, *, settings: BailianConfig, consent_cloud=False, consent_image_search=False,
                 consent_web_search=False, consent_reverse_search=False, consent_brand_search=False,
                 vad_mode=protocol.DEFAULT_VAD,
                 phone_work_factory=None, **options):
        """仅接收运行时核准的手机任务工厂，云端音画授权本身不创建任何工具。"""
        super().__init__(**options)
        if phone_work_factory is not None and (self.phone_usb is not True or not callable(phone_work_factory)):
            raise ValueError("手机任务只能绑定已授权的手机语音会话")
        self.phone_work_factory = phone_work_factory
        self._phone_session = None
        routes = (consent_image_search, consent_web_search, consent_reverse_search)
        if (any(type(value) is not bool for value in routes) or sum(routes) > 1
                or (any(routes) and self.phone_usb is not True)):
            raise ValueError("手机语音每次只能授权一种查图方式")
        if type(consent_brand_search) is not bool or consent_brand_search and (
                self.phone_usb is not True or self.consent_devices is not True or consent_cloud is not True
                or self.device_kwargs["video_enabled"] is not True or sum(routes) != 1):
            raise ValueError("补查品牌需要本次手机采集、百炼传输和单项检索授权")
        self.consent_brand_search = consent_brand_search
        self._brand_route = routes if consent_brand_search else ()
        self.consent_image_search = consent_image_search
        self.consent_web_search = consent_web_search
        self.consent_reverse_search = consent_reverse_search
        self.search_settings = None
        if vad_mode not in protocol.VAD_MODES:
            raise ValueError("不支持的百炼语音检测模式")
        self.vad_mode = vad_mode
        self.settings = settings
        self.consent_cloud = consent_cloud
        self.voice = None
        self._prompt_cache = {}
        self._prompt_slots = asyncio.Semaphore(2)
        self.device_kwargs.update(streaming=True, playback_prebuffer_seconds=.15)

    def _voice_allowed(self):
        """仅本次生效的手机、云端传输和已选音色可以生成固定语音提示。"""
        return (self.phone_usb is True and self.consent_devices is True and self.consent_cloud is True
                and bool(self.voice) and not self._stop.is_set())

    def _view_allowed(self):
        """手动看图另需本次已生效的采集同意，不更改型号检索路径。"""
        return self._voice_allowed() and self.device_kwargs["video_enabled"] is True

    def _brand_allowed(self):
        """本次启动同意的路径不可换用。云端付费查图还须已完成本会话的配置校验。"""
        routes = (self.consent_image_search, self.consent_web_search, self.consent_reverse_search)
        return (self.consent_brand_search is True and self._view_allowed()
                and all(type(value) is bool for value in routes) and self._brand_route == routes
                and (not self.consent_image_search or self.search_settings is self.settings is not None))

    def view_validity(self, devices):
        """本次画面只属原连接、采集和音色，撤销画面授权即撤掉待播读数。"""
        return self.voice_validity(devices, view=True)

    def voice_validity(self, devices, *, view=False):
        """声卡只复查原会话、音色和许可的内存标志，画面通道必须另验视频授权。"""
        active, session = self._devices, self._phone_session
        voice, settings = self.voice, self.settings
        allowed = self._view_allowed if view else self._voice_allowed
        if (devices is None or active is not None and active is not devices
                or session is not None and getattr(session, "devices", None) is not devices):
            return None

        def current():
            """旧授权不可跨连接或切换音色使用。"""
            return (self._devices is active and self._phone_session is session and allowed()
                    and self.voice == voice and self.settings is settings
                    and not getattr(devices, "disconnected", False) and not devices.error
                    and not devices.stop_event.is_set())

        return current if current() else None

    def search_validity(self, devices, *, brand=False):
        """联网短句在原画面授权之外另行绑定唯一检索路线与配置。"""
        image, web, reverse = self.consent_image_search, self.consent_web_search, self.consent_reverse_search
        if (not all(type(value) is bool for value in (image, web, reverse)) or image + web + reverse != 1
                or brand and not self._brand_allowed()):
            return None
        view = self.view_validity(devices)

        def current():
            """已入队的联网语音不可跨越授权、配置或服务切换。"""
            return (view() and (not brand or self.consent_brand_search is True)
                    and self.consent_image_search is image and self.consent_web_search is web
                    and self.consent_reverse_search is reverse and (not image or self.search_settings is self.settings))

        return current if view and current() else None

    def test_phone_view(self, kind):
        """只接受二级调试菜单的两种固定动作，按键时定帧，所有耗时工作留在当前连接的异步队列。"""
        session = self._phone_session
        if not session or type(kind) is not str or kind not in ("scene", "model") or not self._view_allowed():
            return False
        return session.idle.queue_view(session, kind)

    async def _scene_audio(self, jpeg, cancelled):
        """仅在手动调试获准时复用同模型连接额度，过期、取消或断线不重试。"""
        async with asyncio.timeout(12), self._prompt_slots:
            if not self._view_allowed() or cancelled():
                return None
            async with open_socket(self.settings) as ws:
                return await bailian_prompt.render_scene(ws, self.voice, jpeg, self.count, cancelled)

    async def prompt_audio(self, text, cancelled):
        """仅已授权的手机云端会话按需请求同音色播报。失败保留原字幕与用户的续播决定权。"""
        def allowed():
            """原厂答复必须持续持有当前话轮与原始授权，普通任务短句仍然不能脱离任务服务。"""
            if type(cancelled) is bailian_prompt.NarrationGuard and getattr(cancelled, "readout_owner", None) is not None:
                return readout_voice(self, text, cancelled)
            if type(cancelled) is bailian_prompt.NarrationGuard and getattr(cancelled, "catalog_owner", None) is not None:
                return catalog_voice(self, text, cancelled)
            return not isinstance(text, CloudLine) or self.phone_work_factory is not None

        if (self.phone_usb is not True or self.consent_devices is not True or self.consent_cloud is not True
                or getattr(cancelled, "catalog_claimed", False) is True or not allowed()
                or not self.voice or self._stop.is_set() or cancelled() or not bailian_prompt.permitted(text)):
            return None
        if type(cancelled) is bailian_prompt.NarrationGuard and (
                getattr(cancelled, "catalog_owner", None) is not None
                or getattr(cancelled, "readout_owner", None) is not None):
            # 首次通过后立即消费本轮生成资格，不让并发重放重复计费。挂起后恢复会单独创建新门。
            cancelled.catalog_claimed = True
        if (type(cancelled) is bailian_prompt.NarrationGuard
                and getattr(getattr(cancelled.playback, "report_claim", None), "predecessor", None) is not None):
            session = self._phone_session
            if session and session.idle:
                pcm = session.idle.take_unheard_report(session, cancelled.playback, text)
                if pcm is not None:
                    self.count(phone_work_query_reused=1)
                    return pcm
        if (type(cancelled) is bailian_prompt.NarrationGuard
                and getattr(cancelled.playback, "report_repeat", None) is not None):
            from .phone_report_audio import replay_report
            pcm = replay_report(self._devices, cancelled.playback, text, cloud=True)
            if pcm is not None:
                self.count(phone_work_repeat_reused=1)
                return pcm
        key = self.voice, text
        if key in self._prompt_cache:
            self.count(cloud_prompt_cache_hits=1)
            return self._prompt_cache[key]
        try:
            async with asyncio.timeout(bailian_prompt.prompt_timeout(text)), self._prompt_slots:
                if cancelled() or self._stop.is_set() or not allowed():
                    return None
                async with open_socket(self.settings) as ws:
                    if cancelled() or not allowed():
                        return None
                    pcm = await bailian_prompt.render(ws, self.voice, text, self.count, cancelled)
        except TimeoutError:
            self.count(cloud_prompt_timeouts=1)
            return None
        except (BailianError, WebSocketException, OSError, ValueError):
            self.count(cloud_prompt_errors=1)
            return None
        if cancelled() or self._stop.is_set() or not allowed():
            return None
        if pcm is None:
            self.count(cloud_prompt_rejected=1)
            return None
        if text in bailian_prompt.FIXED:
            self._prompt_cache[key] = pcm
        self.count(cloud_prompt_verified=1)
        return pcm

    def stats(self):
        """对本次启动内所有会话的回执合并估价，保留原始总量字段。"""
        stats = super().stats()
        stats.update(price_bounds(stats, self.settings.api_host))
        return stats

    async def _session(self, *, rotating=False):
        """先完成鉴权与会话协商，再开设备，连接异常时也先停采集再退避。"""
        async with open_socket(self.settings) as ws:
            split = self.phone_usb and any((self.consent_web_search, self.consent_reverse_search,
                                            self.consent_image_search))
            await protocol.initialize(ws, self.voice, vad_mode=self.vad_mode, phone_usb=self.phone_usb,
                                      phone_lookup=split)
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
        if self.consent_devices is not True or self.consent_cloud is not True:
            raise ValueError("启动百炼需要明确同意设备采集和云端传输")
        self.settings.validate()
        self.search_settings = self.settings if self.consent_image_search else None
        # 读取本次启动前的选择，轮换或重连不会触发复刻、变更音色或重新读取配置。
        self.voice = await asyncio.to_thread(selected_voice, self.settings)
        self.resume_audio.clear()
        self._prompt_cache.clear()
        self._prompt_slots = asyncio.Semaphore(2)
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
