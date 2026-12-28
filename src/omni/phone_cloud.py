"""手机百炼的开口图与播放保护。所有判定仅限当前连接。"""

import asyncio
import re
import time
import unicodedata

import numpy as np

from . import bailian_prompt
from .dialogue import visual_key
from .phone_dialogue import PhoneGuard, directed_turn, label_fields, matches_calculation, number_answer, visual_turn
from .phone_interrupt import RESUME_CUES
from .phone_labels import CUE, NO_FRAME_CUE, SEARCH_CUE, matches_labels, read_labels
from .phone_products import product_kind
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
_ENDPOINT = r"[零一二三四五六七八九十0-9]{1,3}"
_COUNT_QUESTION = re.compile(
    r"(?<!不)(?:还)?(?:要不要|需不需要|是否需要|要|需要)(?:我)?(?:从刚才停下的地方)?"
    rf"(?:继续|接着)(?:从(?P<start>{_ENDPOINT})(?:开始)?)?(?P<direction>往下|往上|往回|倒)?"
    rf"数数?(?:到(?P<end>{_ENDPOINT}))?(?:下去)?(?:吗|呢|\?)[。?!.]*$"
)
_COUNT_CHARS = str.maketrans("還從數繼續著嗎兩两〇", "还从数继续着吗二二零")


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
    """持有一条语音问题的响应和待播声音，只有未挂起的前台话轮可以交付。"""

    def __init__(self, client, devices, previous, item_id, protected):
        """新话轮不复用旧声音。跨问只传递同景判断用的时间和视角标记。"""
        self.client, self.devices = client, devices
        self.item_id = item_id
        self.deadline = self.watchdog = self.response_id = None
        self.overlap = self.committed = self.complete = False
        self.response_cancelled = self.superseded = False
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
        self.resume_topic = self.resume_tail = self.resume_sequence = ""
        self.voice_item = None
        self.audible = self.voice_invalid = self.audio_done = False
        self.text_source = None
        self.overflow = self.checked = False
        self.check = self.notice = self.pending_narration = None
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
        self.frame = self.notice = self.pending_narration = None
        self.audio.clear()
        self.spoken = self.pending_text = self.resume_tail = ""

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
        if "model" in self.fields:
            self.guard.product_kind = product_kind(text)
        if not self.fields:
            self.frame = None
        return True

    def stage(self, pcm):
        """只暂存还不能交给声卡的数据。精确核验最多 12 秒，已批准的排队回复最多 30 秒。"""
        if self.client.phone_usb and not self.audible:
            self.audible = bool(np.abs(pcm).max() > .001)
        self.samples += len(pcm)
        short = self.waiting or self.fields
        limit, packets = (12, 128) if short else (30, 384)
        if self.overflow or self.samples > limit * 24000 or len(self.audio) >= packets:
            self.overflow = True
            self.audio.clear()
            return
        self.audio.append(pcm)

    def note_voice_item(self, event):
        """只追踪主回复音频和语音字幕的同一输出项。兼容未带项标识的旧事件，禁止混用。"""
        key = event.get("item_id"), event.get("output_index"), event.get("content_index")
        if key != (None, None, None) and not bailian_prompt.valid_part(key):
            self.voice_invalid = True
        if self.voice_item is None:
            self.voice_item = key
        if self.voice_item != key:
            self.voice_invalid = True
        if event["type"] in ("response.audio.delta", "response.audio.done"):
            self.voice_invalid |= self.audio_done
            self.audio_done = event["type"] == "response.audio.done"

    def finish_voice(self, response):
        """核对完成回执中的语音项。长答只保留句尾，短答必须整句一致才能给算式或查图作证。"""
        if not (self.waiting or self.fields or self.calculation or self.resume_topic) or not response.get("output"):
            return
        short = self.waiting or self.fields or self.calculation
        actual = bailian_prompt.final_transcript(response, self.voice_item, self.spoken if short else None,
                                                 limit=512 if short else 8192)
        if not actual or (not short and self.resume_tail and not bailian_prompt.matches(
                self.resume_tail, actual[-64:])):
            self.voice_invalid = True
            return
        if short:
            self.spoken = actual
        self.resume_tail = actual[-64:]

    def reject_voice(self):
        """撤销的只是主连接生成的音频。保留本输入的转写期限、开口图和独立核验结果。"""
        self.response_cancelled = self.complete = self.voice_invalid = True
        self.audio.clear()
        self.samples = 0
        self.overflow = False
        self.spoken = self.pending_text = self.resume_tail = ""
        self.finished.set()

    def note_spoken(self, kind, text):
        """核对语音专属字幕，文字通道不能为另一段音频作证。"""
        if self.waiting or self.resume_topic:
            if kind == "response.audio_transcript.done":
                self.resume_tail = text[-64:]
            elif kind == "response.audio_transcript.delta":
                self.resume_tail = (self.resume_tail + text)[-64:]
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

    def deliver_notice(self, text, pcm, name):
        """已核实的同音色短句服从同一队列与撤销标记，不另开播放器。"""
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

    def without_offer(self, text):
        """主回复已口头询问同一断点时识别句尾，避免第二次提问。保留前缀供算式严格核验。"""
        question = RESUME_CUES.get(self.resume_topic)
        if not question:
            return text
        value = text.strip()
        if self.resume_topic == "count":
            value = "".join(unicodedata.normalize("NFKC", value).translate(_COUNT_CHARS).split())
            match = _COUNT_QUESTION.search(value)
            if match and (match["start"] or match["end"] or match["direction"] in ("倒", "往回", "往上")):
                sequence = self.resume_sequence.rstrip("。").split("、")
                if not self.resume_sequence:
                    return text
                start, end = sequence[0], sequence[-1]
                expected = number_answer(f"从{match['start'] or start}数到{match['end'] or end}")
                if (expected != self.resume_sequence
                        or (match["direction"] in ("倒", "往回") and int(start) <= int(end))
                        or (match["direction"] == "往上" and int(start) >= int(end))):
                    return text
        else:
            match = re.search(re.escape(question.rstrip("？")) + r"[。？?！!]*$", value)
        return value[:match.start()] if match else text

    def asked_to_resume(self):
        """只有当前断点对应的语音字幕能免除辅助请求，不采用单独的文字通道。"""
        return self.audible and not self.voice_invalid and self.without_offer(self.resume_tail) != self.resume_tail

    def _calculation_ready(self):
        """接纳完整的核算结果，可带同一断点的确认问句，绝不能夹带续数或其他断言。"""
        return (self.complete and self.audible and not self.voice_invalid and not self.overflow and self.audio
                and matches_calculation(self.without_offer(self.spoken), self.calculation))

    async def verify_calculation(self, pump):
        """给实时原声先答机会。超时才请求同音色补句，迟到的正确原声仍可抢先交付。"""
        pending = []
        pcm = None
        try:
            if not self.complete:
                try:
                    async with asyncio.timeout(.85):
                        await self.finished.wait()
                except TimeoutError:
                    pass
            if self.cancelled():
                return
            if not self._calculation_ready():
                fallback = asyncio.create_task(self.client.prompt_audio(self.calculation, self.cancelled))
                pending.append(fallback)
                if not self.complete:
                    primary = asyncio.create_task(self.finished.wait())
                    pending.append(primary)
                    await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                if not self._calculation_ready():
                    pcm = await fallback
                    if pcm is None and not self.complete:
                        try:
                            async with asyncio.timeout(.5):
                                await self.finished.wait()
                        except TimeoutError:
                            pass
            if self.cancelled():
                return
            if self._calculation_ready():
                self.pending_text = self.spoken
                self.client.count(phone_calculation_verified=1)
            else:
                self.notice = (self.calculation, pcm, "phone_calculation")
                self.pending_text = self.spoken = self.resume_tail = ""
                self.audio.clear()
                self.overflow = False
                self.client.count(phone_calculation_fallback=1)
            self.checked = True
            pump()
        finally:
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)

    def _accept_evidence_voice(self, answer):
        """联网证据要求整句一致，包括相似款或系列的限定。普通标签可按已有逐字段规则核对。"""
        if (not self.complete or self.overflow or self.voice_invalid or not self.audible
                or not self.audio or not self.spoken):
            return False
        exact = bailian_prompt.matches(answer.text, self.spoken)
        verified = (not answer.search and matches_labels(self.spoken, self.fields, answer.labels)
                    and (answer.text == CUE or not matches_labels(self.spoken, self.fields, {})))
        if not exact and not verified:
            return False
        self.client.count(phone_label_verified=1)
        self.pending_text = answer.text if exact else self.spoken
        return True

    async def _narrate(self, text, name, answer=None):
        """插话期间只存已核实的短句。用户拒绝时无需支付一次未请求的播报，也不会重新查图。"""
        gate = bailian_prompt.NarrationGuard(self.cancelled, self.guard)
        try:
            pcm = None if gate() else await self.client.prompt_audio(text, gate)
        except Exception:
            # 播报通道异常不能被外层当成查图失败，取消任务仍直接向外传播。
            self.client.count(cloud_prompt_errors=1)
            pcm = None
        if self.cancelled():
            return None
        if gate.deferred:
            self.pending_narration = text, name
            return None
        if pcm is None and answer is not None and self._accept_evidence_voice(answer):
            return None
        if pcm is None and name == "phone_label_evidence":
            self.client.count(phone_evidence_failed=1)
        return text, pcm, name

    async def _verify(self, pump):
        """最终转写到达即并行核对开口图。证据充分时优先保留与之逐字相符的云端原声。"""
        signal = asyncio.Event()

        async def progress():
            """检索耗时才安排一次提示，排到本轮时如果已有结果就省略。"""
            await signal.wait()
            if self.cancelled() or self.guard.paused or self.guard.suspended:
                return
            gate = bailian_prompt.NarrationGuard(self.cancelled, self.guard)
            pcm = await self.client.prompt_audio(SEARCH_CUE, gate)
            if pcm is not None and not self.cancelled() and not self.guard.paused and not self.guard.suspended:
                self.notice = (SEARCH_CUE, pcm, "phone_search_notice")
                pump()

        prompt = asyncio.create_task(progress())
        try:
            if self.visual_without_frame:
                self.client.count(phone_visual_no_frame=1)
                return await self._narrate(NO_FRAME_CUE, "phone_no_frame_cue")
            frame, self.frame = self.frame, None
            if self.client.consent_web_search is True or self.client.consent_reverse_search is True:
                from .phone_web import identify_local
                answer = await identify_local(self.fields, frame, True, self.client.count, self.cancelled,
                                              signal.set, kind_hint=self.guard.product_kind,
                                              reverse=self.client.consent_reverse_search)
            else:
                answer = await identify(self.fields, frame, self.client.search_settings, self.client.count,
                                        self.cancelled, signal.set, reader=read_labels)
            # 网络核对与实时语音并行。搜索结果是额外线索，不能用原声中的猜测代读。
            if not self.complete and not answer.search and not self.guard.paused and not self.guard.suspended:
                try:
                    async with asyncio.timeout(3):
                        await self.finished.wait()
                except TimeoutError:
                    pass
            if self.cancelled():
                return None
            if self._accept_evidence_voice(answer):
                return None
            name = "phone_label_cue" if answer.text == CUE else "phone_label_evidence"
            result = await self._narrate(answer.text, name, answer)
            if result or self.pending_narration:
                self.client.count(phone_label_blocked=1)
            return result
        finally:
            prompt.cancel()
            await asyncio.gather(prompt, return_exceptions=True)

    async def verify(self, pump):
        """替换不可信的原声和字幕。换物不取消已确认的旧问，停播与断开仍能撤销。"""
        try:
            if self.pending_narration:
                replacement = await self._narrate(*self.pending_narration)
            else:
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
            self.pending_narration = None
        if replacement or self.pending_narration:
            self.audio.clear()
            self.pending_text = self.spoken = self.resume_tail = ""
            self.overflow = False
        pump()
