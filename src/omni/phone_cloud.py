"""手机百炼的开口图与播放保护。所有判定仅限当前连接。"""

import asyncio
import re
import time

import numpy as np

from .dialogue import visual_key
from .phone_dialogue import PhoneGuard, directed_turn, label_fields, matches_calculation, visual_turn
from .phone_labels import CUE, NO_FRAME_CUE, SEARCH_CUE, cue_samples, matches_labels, read_labels, spoken_evidence
from .phone_search import identify


# 长回复备足 1.28 秒可提前起播，慢包沿用声卡的 150 ms 起播上限。
PREBUFFER_SAMPLES = 24000 * 1280 // 1000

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


class CloudReply:
    """持有一条语音或单击查图的响应和待播声音，只有未挂起的前台话轮可以交付。"""

    def __init__(self, client, devices, previous, item_id, protected):
        """新话轮不复用旧声音。跨问只传递同景判断用的时间和视角标记。"""
        self.client, self.devices = client, devices
        self.item_id = item_id
        self.deadline = self.watchdog = self.response_id = None
        self.overlap = self.committed = self.complete = False
        self.response_cancelled = False
        self.guard = PhoneGuard()
        self.visual = self.visual_without_frame = False
        self.waiting = True
        self.fields = ()
        self.calculation = ""
        self.frame = self.view = None
        self.image_withheld = self.image_filtered = False
        self.audio = []
        self.samples = 0
        self.spoken = self.pending_text = ""
        self.text_source = None
        self.overflow = self.checked = False
        self.check = self.notice = None
        self.finished = asyncio.Event()
        self.last_visual = previous.last_visual if previous else 0.
        self.last_view = previous.last_view if previous else None
        self.protected = protected or (client.phone_usb and time.monotonic() - self.last_visual < 3)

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

    def close(self):
        """立刻撤销本项的暂存和已排队音频，回收只属于本问题的后台工作。"""
        self.cancel_deadline()
        if self.watchdog:
            self.watchdog.cancel()
        self.guard.set()
        if self.check is not None and not self.check.done():
            self.check.cancel()
        self.frame = self.notice = None
        self.audio.clear()
        self.spoken = self.pending_text = ""

    def classify(self, text):
        """播放期间只放行明确的问句、纠正和招呼。插话识别失败时不触碰其他回答。"""
        if (self.image_withheld or self.protected) and not directed_turn(text):
            self.client.count(phone_background_ignored=1)
            if self.frame is not None:
                self.client.count(phone_background_images_sent=1)
            return False
        if not self.client.phone_usb:
            return True
        self.visual = bool(text and visual_turn(text))
        self.last_view = self.view if self.visual and self.frame is not None else None
        # 预览判断错了时，带明确指代的复合追问也不能播放缺图猜测。
        needs_view = self.image_filtered and _VIEW_WORDS.search(visual_key(text).translate(_PREVIEW_CHARS))
        self.visual_without_frame = self.frame is None and (self.visual or bool(needs_view))
        if self.image_filtered and self.visual_without_frame:
            self.client.count(phone_images_filter_misses=1)
        self.last_visual = time.monotonic() if self.visual else 0.
        self.fields = label_fields(text) if text else ()
        if not self.fields:
            self.frame = None
        return True

    def stage(self, pcm):
        """只暂存还不能交给声卡的数据。精确核验最多 12 秒，已批准的排队回复最多 30 秒。"""
        self.samples += len(pcm)
        short = self.waiting or self.fields
        limit, packets = (12, 128) if short else (30, 384)
        if self.overflow or self.samples > limit * 24000 or len(self.audio) >= packets:
            self.overflow = True
            self.audio.clear()
            return
        self.audio.append(pcm)

    def note_spoken(self, kind, text):
        """核对语音专属字幕，文字通道不能为另一段音频作证。"""
        if not (self.waiting or self.fields or self.calculation):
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

    def cancelled(self):
        """停播、会话关闭和用户停止均禁止后续传输或交付。"""
        return self.guard.is_set() or self.client._stop.is_set()

    def release(self, *, complete=False):
        """合并已排队短块，保留首包流式播放和声卡的单一 FIFO。整句到齐时不再等待预缓冲。"""
        if self.overflow:
            self.guard.set()
            self.client.count(phone_reply_overflow=1)
            self.client.callbacks.on_task_event("reply_audio_failed", {"code": "response_buffer_full"})
        if self.cancelled():
            return
        if not self.waiting and self.pending_text:
            self.client.deliver_text(self.pending_text)
            self.pending_text = ""
        if self.audio:
            pcm = self.audio[0] if len(self.audio) == 1 else np.concatenate(self.audio)
            self.audio.clear()
            self.samples = 0
            self.devices.enqueue_task_output(pcm, self.guard)
            self.client.callbacks.on_audio_chunk(pcm.tobytes())
            self.client.count(cloud_audio_samples=len(pcm))
        if not self.waiting and (complete or self.guard.submitted >= PREBUFFER_SAMPLES):
            self.devices.release_prebuffer(self.guard)

    def deliver_local(self, text, pcm, name):
        """本机提示或证据句也服从同一队列与撤销标记，不另开播放器。"""
        if self.cancelled():
            return
        marker = self.guard.progress_marker() if name == "phone_search_notice" else self.guard
        if not marker or marker.is_set():
            return
        self.client.deliver_text(text)
        if pcm is None:
            self.client.count(**{name + "_missing": 1})
            if name == "phone_calculation":
                self.client.callbacks.on_task_event("reply_audio_failed", {"code": "calculation_voice_missing"})
            elif name == "phone_label_evidence":
                self.client.callbacks.on_task_event("reply_audio_failed", {"code": "evidence_voice_missing"})
            else:
                self.client.callbacks.on_task_event("visual_unclear", {})
        else:
            self.devices.enqueue_complete_reply(pcm, marker)
            self.client.callbacks.on_audio_chunk(pcm.tobytes())
            self.client.count(**{name + "_samples": len(pcm)})

    async def verify_calculation(self, pump):
        """插话算式优先用及时且正确的云端原声，旧生成占线或夹带续数时用已核算短句兜底。"""
        from .phone_labels import spoken_calculation
        fallback = asyncio.create_task(asyncio.to_thread(spoken_calculation, self.calculation))
        try:
            if not self.complete:
                try:
                    async with asyncio.timeout(.85):
                        await self.finished.wait()
                except TimeoutError:
                    pass
            if self.cancelled():
                return
            if (self.complete and not self.overflow and self.audio
                    and matches_calculation(self.spoken, self.calculation)):
                self.pending_text = self.spoken
                self.client.count(phone_calculation_verified=1)
            else:
                pcm = await fallback
                if self.cancelled():
                    return
                self.notice = (self.calculation, pcm, "phone_calculation")
                self.pending_text = self.spoken = ""
                self.audio.clear()
                self.overflow = False
                self.client.count(phone_calculation_fallback=1)
            self.checked = True
            pump()
        finally:
            fallback.cancel()
            await asyncio.gather(fallback, return_exceptions=True)

    async def _verify(self, pump):
        """最终转写到达即并行核对开口图。证据充分时优先保留与之逐字相符的云端原声。"""
        signal = asyncio.Event()

        async def progress():
            """检索耗时才安排一次提示，排到本轮时如果已有结果就省略。"""
            await signal.wait()
            pcm = await asyncio.to_thread(cue_samples, searching=True)
            if pcm is not None and not self.cancelled() and not self.guard.paused and not self.guard.suspended:
                self.notice = (SEARCH_CUE, pcm, "phone_search_notice")
                pump()

        prompt = asyncio.create_task(progress())
        try:
            if self.visual_without_frame:
                self.client.count(phone_visual_no_frame=1)
                pcm = await asyncio.to_thread(cue_samples, missing_frame=True)
                return NO_FRAME_CUE, pcm, "phone_no_frame_cue"
            frame, self.frame = self.frame, None
            answer = await identify(self.fields, frame, self.client.search_settings, self.client.count,
                                    self.cancelled, signal.set, reader=read_labels)
            # 网络核对与实时语音并行。搜索结果是额外线索，不能用原声中的猜测代读。
            if not self.complete and not answer.search:
                try:
                    async with asyncio.timeout(3):
                        await self.finished.wait()
                except TimeoutError:
                    pass
            if self.cancelled():
                return None
            verified = (not answer.search and self.complete and not self.overflow and self.audio
                        and matches_labels(self.spoken, self.fields, answer.labels)
                        and (answer.text == CUE or not matches_labels(self.spoken, self.fields, {})))
            if verified:
                self.client.count(phone_label_verified=1)
                self.pending_text = self.spoken
                return None
            self.client.count(phone_label_blocked=1)
            if answer.text != CUE:
                pcm = await asyncio.to_thread(spoken_evidence, answer.text)
                if pcm is not None:
                    return answer.text, pcm, "phone_label_evidence"
                self.client.count(phone_evidence_failed=1)
                # 合成失败仍展示核过的文字，不用“请对准”替换或读出未经核实的云端答案。
                return answer.text, None, "phone_label_evidence"
            return CUE, await asyncio.to_thread(cue_samples, missing_frame=False), "phone_label_cue"
        finally:
            prompt.cancel()
            await asyncio.gather(prompt, return_exceptions=True)

    async def verify(self, pump):
        """替换不可信的原声和字幕。换物不取消已确认的旧问，停播与断开仍能撤销。"""
        try:
            replacement = await self._verify(pump)
        except Exception:
            self.client.count(phone_label_errors=1)
            self.client.callbacks.on_task_event("reply_audio_failed", {"code": "label_check_failed"})
            replacement = (CUE, None, "phone_label_cue")
        if self.cancelled():
            return
        self.checked = True
        self.notice = replacement
        if replacement:
            self.audio.clear()
            self.pending_text = self.spoken = ""
            self.overflow = False
        pump()
