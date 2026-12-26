"""手机百炼的开口图与播放保护。所有判定仅限当前连接。"""

import asyncio
import re
import time

from .dialogue import playback_stop, visual_key
from .phone_dialogue import PhoneGuard, directed_turn, label_fields, visual_turn
from .phone_labels import CUE, NO_FRAME_CUE, cue_samples, matches_labels, read_labels


# “我说”“我没有”“今天”和停词后都可能接视觉追问。只筛选更具体的否定、转述、行程和集体招呼。
_BACKGROUND = (
    "别停", "不要停", "不用停", "不必停", "你别停", "你不要停", "请别停", "请不要停", "请你别停", "请你不要停",
    "我没说", "我没有说", "他喊", "她喊", "有人喊", "他说过", "她说过", "他说了", "她说了",
    "你先走", "你先去", "我先走", "我们先走", "我们先去", "我们一起去", "我已经到", "我已经走", "我们已经到", "我们已经走",
    "请各位", "大家好", "欢迎大家", "各位游客", "各位朋友",
) + tuple(day + part for day in ("昨天", "今天", "明天", "后天") for part in ("早", "晚", "上午", "中午", "下午"))
_INCOMPLETE = frozenset(phrase[:n] for phrase in _BACKGROUND for n in range(1, len(phrase)))
_VIEW_WORDS = re.compile(r"这|那|它|看|画面|场景|镜头|拍|描述|介绍|颜色|配色|型号|品牌|牌子|第几|标志|标识|上面|手里")
_QUESTION = re.compile(r"哪|什么|怎么|多少|几|谁|请问|帮我|麻烦|具体|官方|吗|呢|啥|换")
_PREVIEW_CHARS = str.maketrans("們別說場鏡頭號嗎沒過經歡遊", "们别说场镜头号吗没过经欢游")


class PhoneImagePreview:
    """只供本轮待发图使用。中间转写不交付、不判停、不启动回复。"""

    def __init__(self):
        """仅保留规则命中的固定词头、事件标识和音频时钟，不缓存整句草稿。"""
        self.prefix = self.first_ms = None
        self.events = set()
        self.possible = self.confirmed = False

    def note(self, event, sent_ms):
        """用整份快照覆盖草稿。要求词组完整，且已确认或至少前两字在不同音频包间保持一致。"""
        text, stash = event.get("text"), event.get("stash")
        index, event_id = event.get("content_index"), event.get("event_id")
        if (type(index) is not int or index != 0 or not isinstance(event_id, str)
                or not 0 < len(event_id) <= 256 or not isinstance(text, str) or not isinstance(stash, str)
                or len(text) + len(stash) > 96 or len(self.events) >= 32):
            self.possible = self.confirmed = False
            self.prefix = None
            return
        if event_id in self.events:
            return
        self.events.add(event_id)
        stable = visual_key(text).translate(_PREVIEW_CHARS)
        key = stable + visual_key(stash).translate(_PREVIEW_CHARS)
        complete = key.startswith(_BACKGROUND)
        self.possible = (complete or key in _INCOMPLETE) and not (_VIEW_WORDS.search(key) or _QUESTION.search(key))
        prefix = key[:2] if self.possible else None
        if self.prefix != prefix:
            self.first_ms = sent_ms
        self.prefix = prefix
        self.confirmed = self.possible and complete and (stable.startswith(_BACKGROUND) or sent_ms > self.first_ms)


class CloudPhoneReply:
    """每个开口对应一个对象，最多保留一条已经完整生成、可继续播放的视觉回答。"""

    def __init__(self, client, devices, previous, item_id=None):
        """暂停有剩余采样的完整回答。已被服务端取消的部分不能恢复。"""
        self.client, self.devices = client, devices
        self.item_id = item_id
        self.deadline = self.response_id = None
        self.overlap = False
        self.pending_stops = {}
        self.guard = PhoneGuard()
        self.saved = None
        self.visual = self.visual_without_frame = self.complete = False
        self.protected = False
        self.waiting = True
        self.fields = ()
        self.frame = self.view = self.last_view = None
        self.image_withheld = self.image_filtered = False
        self.audio = []
        self.samples = 0
        self.spoken = ""
        self.overflow = False
        self.check = None
        self.last_visual = 0.
        if previous is not None:
            self.last_visual = previous.last_visual
            self.last_view = previous.last_view
            self.saved = previous.detach()
            if self.saved is not None and self.saved is previous.saved:
                self.pending_stops, previous.pending_stops = previous.pending_stops, {}
            else:
                previous.clear_stops()
            self.protected = self.saved is not None or time.monotonic() - self.last_visual < 3
            if self.saved is not None:
                self.saved.paused = True
                self.client.count(phone_interrupt_candidates=1)

    def wait_for_transcript(self, on_timeout, *, completed=False):
        """句末最多等三秒，响应完成后最多再等 400 ms。消息乱序不能延长原定时限。"""
        loop = asyncio.get_running_loop()
        end = loop.time() + (.4 if completed else 3.)
        if self.deadline is not None:
            if self.deadline.when() <= end:
                return
            self.cancel_deadline()
        self.deadline = loop.call_at(end, on_timeout, self)

    def cancel_deadline(self):
        """只清理本输入项的计时器，避免迟到事件解锁其他话轮。"""
        if self.deadline is not None:
            self.deadline.cancel()
            self.deadline = None

    def defer_stop(self, previous, overlap, response_id):
        """同一段暂停音频最多等八个旧话轮。沿用原计时器，不延长截止时间或保留音画。"""
        item = previous.item_id
        if (self.saved is None or self.saved is not previous.saved or not previous.waiting
                or not isinstance(item, str) or not 0 < len(item) <= 256 or item in self.pending_stops):
            previous.cancel_deadline()
            return
        previous.frame = None
        previous.audio.clear()
        previous.spoken = ""
        previous.overlap = overlap
        previous.response_id = response_id if isinstance(response_id, str) and 0 < len(response_id) <= 256 else None
        if len(self.pending_stops) >= 8:
            self.pending_stops.pop(next(iter(self.pending_stops))).cancel_deadline()
        self.pending_stops[item] = previous

    def deferred_response_done(self, response_id, on_timeout):
        """旧回复完成只缩短与之绑定的待判项，不释放当前音频或结束新回复。"""
        for previous in self.pending_stops.values():
            if previous.response_id == response_id:
                previous.wait_for_transcript(on_timeout, completed=True)
                return

    def clear_stops(self):
        """换答、确认停播或断开时，取消所有只属于旧声音的转写计时器。"""
        for previous in self.pending_stops.values():
            previous.cancel_deadline()
        self.pending_stops.clear()

    def _resume_saved(self):
        """最新话轮及所有旧候选均已排除才恢复，一次只记实际发生的续播。"""
        if (not self.waiting and not self.pending_stops and self.saved is not None
                and self.saved.paused and self.saved.recoverable()):
            self.saved.paused = False
            self.client.count(phone_interrupt_resumed=1)

    def _cancel_saved(self):
        """撤销旧回答的剩余采样。当前话轮仍可独立确认新问题。"""
        self.clear_stops()
        if self.saved is not None and not self.saved.is_set():
            self.saved.set()
            self.client.count(phone_interrupt_confirmed=1)

    def settle_stop(self, item, text, *, expired=None):
        """旧项只认整句停词，同音词按原开口判断重叠，不得生成回答或改变当前话轮。"""
        if not isinstance(item, str) or item not in self.pending_stops:
            return False
        previous = self.pending_stops[item]
        if expired is not None and previous is not expired:
            return False
        del self.pending_stops[item]
        deadline = previous.deadline
        previous.cancel_deadline()
        if (text and self.saved is previous.saved and self.saved is not None and self.saved.recoverable()
                and asyncio.get_running_loop().time() < deadline.when()
                and playback_stop(text, interrupting=previous.overlap)):
            self._cancel_saved()
            return True
        self._resume_saved()
        return False

    def detach(self):
        """下一次开口只继承尚可恢复的旧声音，不继承图、文字、转写或待核验的片段。"""
        if self.check is not None:
            self.check.cancel()
        if self.complete and self.visual and self.guard.recoverable():
            return self.guard
        self.guard.set()
        return self.saved if self.saved is not None and self.saved.recoverable() else None

    def close(self):
        """连接关闭或显式停止时撤销所有暂存与暂停的输出。"""
        self.cancel_deadline()
        self.clear_stops()
        if self.check is not None:
            self.check.cancel()
        self.guard.set()
        if self.saved is not None:
            self.saved.set()

    def classify(self, text, stop):
        """直接提问和停词优先。视觉答复受保护或本机未确认开口时，拦住无明确意图的片段。"""
        self.cancel_deadline()
        self.waiting = False
        protect = self.protected and (bool(text) or self.saved is not None)
        if not stop and (self.image_withheld or protect) and not directed_turn(text):
            self._resume_saved()
            self.client.count(phone_background_ignored=1)
            if self.frame is not None:
                self.client.count(phone_background_images_sent=1)
            self.guard.set()
            self.audio.clear()
            self.frame = None
            return False
        self._cancel_saved()
        self.saved = None
        self.visual = bool(text and visual_turn(text))
        self.last_view = self.view if self.visual and self.frame is not None else None
        # 预览判断错了时，带明确指代的复合追问也不能播放缺图猜测。
        needs_view = self.image_filtered and not stop and _VIEW_WORDS.search(visual_key(text).translate(_PREVIEW_CHARS))
        self.visual_without_frame = self.frame is None and (self.visual or bool(needs_view))
        if self.image_filtered and self.visual_without_frame:
            self.client.count(phone_images_filter_misses=1)
        self.last_visual = time.monotonic() if self.visual else 0.
        self.fields = label_fields(text) if text else ()
        if not self.fields:
            self.frame = None
        return True

    def hold_audio(self, pcm):
        """转写先后顺序不固定。仅在判定前或精确问答时暂存最多 12 秒和 128 块。"""
        if not (self.waiting or self.fields):
            return False
        self.samples += len(pcm)
        if self.samples > 12 * 24000 or len(self.audio) >= 128:
            self.overflow = True
            self.audio.clear()
        if not self.overflow:
            self.audio.append(pcm)
        return True

    def note_spoken(self, kind, text):
        """核对语音专属字幕，文字通道不能为另一段音频作证。"""
        if not (self.waiting or self.fields):
            return
        if kind == "response.audio_transcript.done":
            if self.spoken and self.spoken.strip() != text.strip():
                self.overflow = True
            self.spoken = text
        elif kind == "response.audio_transcript.delta":
            self.spoken += text
        if len(self.spoken) > 512:
            self.overflow = True
            self.spoken = ""

    def release_audio(self):
        """原序交还已批准的 PCM，不改变采样或使用第二次云端生成。"""
        if self.overflow:
            self.guard.set()
            self.client.count(phone_reply_overflow=1)
        if not self.guard.is_set() and not self.client._stop.is_set():
            for pcm in self.audio:
                self.devices.enqueue_task_output(pcm, self.guard)
                self.client.callbacks.on_audio_chunk(pcm.tobytes())
                self.client.count(cloud_audio_samples=len(pcm))
        self.audio.clear()

    def finish(self):
        """精确问答等待完整语音字幕，其余问答在转写到达时已经流式放行。"""
        self.complete = True
        if self.visual:
            self.last_visual = time.monotonic()
        if self.fields:
            self.check = asyncio.create_task(self._verify())

    def missing_frame(self):
        """本轮视觉问答没有上行图片，清除早到的云端猜测，提示用户重问。"""
        self.audio.clear()
        self.spoken = ""
        self.client.count(phone_visual_no_frame=1)
        self.check = asyncio.create_task(self._play_cue(missing_frame=True))

    async def _play_cue(self, *, missing_frame=False):
        """只交付本机预制提示。换题、断开和停止时与本轮其他声音一起撤销。"""
        try:
            cue = await asyncio.to_thread(cue_samples, missing_frame=missing_frame)
            if self.guard.is_set() or self.client._stop.is_set():
                return
            self.client.deliver_text(NO_FRAME_CUE if missing_frame else CUE)
            prefix = "phone_no_frame" if missing_frame else "phone_label"
            if cue is None:
                self.client.count(**{prefix + "_cue_missing": 1})
                self.client.callbacks.on_task_event("visual_unclear", {})
            else:
                self.devices.enqueue_complete_reply(cue, self.guard)
                self.client.callbacks.on_audio_chunk(cue.tobytes())
                self.client.count(**{prefix + "_cue_samples": len(cue)})
        except Exception:
            self.guard.set()
            self.client.count(phone_cue_errors=1)
            self.client.callbacks.on_task_event("reply_audio_failed", {"code": "phone_cue_failed"})

    async def _verify(self):
        """后台只核对实际发过的开口帧。字幕越界、缺失或矛盾时不播原声，改给固定本机提示。"""
        try:
            labels = await asyncio.to_thread(read_labels, self.frame)
            self.frame = None
            verified = (not self.overflow and self.audio and matches_labels(self.spoken, self.fields, labels))
            if self.guard.is_set() or self.client._stop.is_set():
                return
            if verified:
                self.client.count(phone_label_verified=1)
                self.client.deliver_text(self.spoken)
                self.release_audio()
                self.devices.release_prebuffer(self.guard)
            else:
                self.audio.clear()
                self.client.count(phone_label_blocked=1)
                await self._play_cue()
        except Exception:
            self.guard.set()
            self.client.count(phone_label_errors=1)
            self.client.callbacks.on_task_event("reply_audio_failed", {"code": "label_check_failed"})
