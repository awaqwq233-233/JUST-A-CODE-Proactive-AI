"""手机百炼短句播报。沿用主会话的模型和音色，只接收受限短句，不接触设备或复刻样音。"""

import re
import unicodedata

import numpy as np

from . import bailian_protocol as protocol, phone_labels
from .bailian_usage import usage_counts
from .phone_dialogue import matches_calculation, number_answer
from .phone_interrupt import RESUME_CUES


# 仅这几条固定句允许在一次启动内复用。检索结果、画面文字和算式均不留存。
FIXED = frozenset((*RESUME_CUES.values(), phone_labels.CUE, phone_labels.NO_FRAME_CUE, phone_labels.SEARCH_CUE,
                   phone_labels.SEARCH_MISS, phone_labels.SEARCH_FAILED, phone_labels.WEB_FAILED))
_CALCULATION = re.compile(r"([0-9]{1,2}(?:加上?|减去?|乘以?|除以?)[0-9]{1,2})等于负?[0-9]{1,4}。")


class NarrationGuard:
    """查图播报在真正请求生成前受暂停约束，已发请求允许收齐音频及费用回执，避免恢复后重复计费。"""

    def __init__(self, cancelled, playback):
        """把整轮撤销与暂时挂起分开，保留触发挂起的事实，防止关闭连接时刚好恢复。"""
        self.cancelled, self.playback = cancelled, playback
        self.requested = self.deferred = False

    def __call__(self):
        """停播或断开始终终止传输。插话只拦截尚未发出的生成请求。"""
        if self.cancelled():
            return True
        if not self.requested and (self.playback.paused or self.playback.suspended):
            self.deferred = True
        return self.deferred


def permitted(text):
    """仅允许固定句、重新验算通过的两数整算及本机组装的证据句进入播报指令。"""
    if not isinstance(text, str) or not 1 <= len(text) <= 128:
        return False
    if match := _CALCULATION.fullmatch(text):
        return number_answer(match[1] + "等于几") == text
    return text in FIXED or phone_labels.valid_evidence(text)


def _key(text):
    """忽略分词、大小写与停顿，保留代际、连字符、小数点、否定词和不确定性。"""
    normalized = unicodedata.normalize("NFKC", text).casefold()
    normalized = re.sub(r"(?<=\d)\.(?=\d)", "点", normalized)
    return re.sub(r"[\s,。!?、]", "", normalized).rstrip(".").replace("〇", "零")


def _spoken_digits(digits):
    """从可信代号生成等值的逐位和中文整数读法，有前导零的编号只能逐位念。"""
    single = digits.translate(str.maketrans("0123456789", "零一二三四五六七八九"))
    forms = [digits, single]
    if not digits.startswith("0") and 1 < len(digits) <= 4:
        units = ("", "十", "百", "千")
        words = "".join(ch + units[len(single) - i - 1] if ch != "零" else ch for i, ch in enumerate(single))
        words = re.sub("零+", "零", words).rstrip("零")
        forms.append(re.sub("^一十", "十", words))
    return "(?:" + "|".join(forms) + ")"


def matches(text, actual):
    """只允许等值的数字读法。产品名、限定词、代际及 Pro、Max 后缀均须匹配。"""
    expected, spoken = _key(text), _key(actual)
    if expected == spoken:
        return True
    if _CALCULATION.fullmatch(text):
        return matches_calculation(actual, text)
    parts = re.split("([0-9]+)", expected)
    pattern = "".join(_spoken_digits(part) if i % 2 else re.escape(part) for i, part in enumerate(parts))
    return bool(re.fullmatch(pattern, spoken))


def valid_part(part):
    """每一音频项由服务端消息标识、输出索引和内容索引共同确定。"""
    item, output, content = part
    return (isinstance(item, str) and 0 < len(item) <= 256 and type(output) is int and output >= 0
            and type(content) is int and content >= 0)


def final_transcript(response, part, transcript, *, limit=512):
    """最终回执若附带音频项，须与流式音频的项、索引和字幕一致，文本项没有证明作用。"""
    items = response.get("output")
    if not items:
        return transcript
    if not isinstance(items, list) or part is None or not valid_part(part):
        return None
    found = None
    for index, item in enumerate(items):
        if not isinstance(item, dict) or not isinstance(item.get("content"), list):
            return None
        for position, content in enumerate(item["content"]):
            if not isinstance(content, dict):
                return None
            if content.get("type") != "audio":
                continue
            value = content.get("transcript")
            if (found is not None or (item.get("id"), index, position) != part
                    or item.get("status", "completed") != "completed" or item.get("role", "assistant") != "assistant"
                    or not isinstance(value, str) or not 0 < len(value) <= limit
                    or (transcript and _key(transcript) != _key(value))):
                return None
            found = value
    return found


def _trigger():
    """生成 300 毫秒单频提示音，只用于手动提交非空音频，从不采集人声或送到耳机。"""
    phase = np.arange(4800) * (2 * np.pi * 640 / 16000)
    tone = .2 * np.sin(phase) * np.hanning(len(phase))
    return tuple(protocol.encode_audio(block) for block in np.split(tone, 3))


async def render(ws, voice, text, count, cancelled):
    """按 Manual 事件时序提交提示音，等 committed 后仅请求一次，不占用主连接的输入与响应队列。"""
    if cancelled() or not permitted(text):
        return None
    await protocol.initialize_prompt(ws, voice, phone_labels.readout_text(text))
    for audio in _trigger():
        if cancelled():
            return None
        await protocol.send(ws, "input_audio_buffer.append", audio=audio)
    if cancelled():
        return None
    await protocol.send(ws, "input_audio_buffer.commit")
    for _ in range(8):
        event = await protocol.receive(ws)
        if cancelled():
            return None
        if event["type"] == "input_audio_buffer.committed":
            break
        if event["type"].startswith("response."):
            return None
    else:
        return None
    if isinstance(cancelled, NarrationGuard):
        cancelled.requested = True
    await protocol.send(ws, "response.create")
    # 主对话从 created 得知一次自动请求。这里由客户端显式发起，断开前没有回执也须提示费用未知。
    count(cloud_prompt_requests=1, responses_created=1)
    return await _receive(ws, voice, text, count, cancelled)


async def _receive(ws, voice, text, count, cancelled):
    """整句暂存到音频结束、最终语音字幕及完成回执全部齐备，拒绝跨响应或跨输出项拼接。"""
    rid = part = transcript = None
    fragments, pcm = "", []
    audio_done = invalid = False
    samples = 0
    for _ in range(768):
        event = await protocol.receive(ws)
        kind = event["type"]
        if kind in ("response.created", "response.done"):
            response = event.get("response")
            if not isinstance(response, dict):
                return None
            invalid |= response.get("voice", voice) != voice
            if kind == "response.created":
                if rid is not None:
                    return None
                rid = response.get("id")
                if not isinstance(rid, str) or not 0 < len(rid) <= 256:
                    return None
            else:
                if not rid or response.get("id") != rid:
                    return None
                count(responses_done=1, **usage_counts(response.get("usage")))
                transcript = final_transcript(response, part, transcript)
                if (invalid or cancelled() or response.get("status") != "completed" or not audio_done
                        or not transcript or not pcm or samples < 4800
                        or (fragments and _key(fragments) != _key(transcript))
                        or not (matches(text, transcript) or matches(phone_labels.readout_text(text), transcript))):
                    return None
                result = np.concatenate(pcm)
                return result if np.abs(result).max() > .001 else None
        if cancelled():
            return None
        if kind not in ("response.audio.delta", "response.audio.done",
                        "response.audio_transcript.delta", "response.audio_transcript.done"):
            continue
        if not rid or event.get("response_id") != rid:
            invalid = True
            continue
        current = event.get("item_id"), event.get("output_index"), event.get("content_index")
        if not valid_part(current):
            invalid = True
            continue
        if part is None:
            part = current
        if current != part:
            invalid = True
            continue
        if kind == "response.audio.delta":
            block = protocol.decode_audio(event.get("delta"))
            samples += len(block)
            if audio_done or samples > 18 * 24000:
                return None
            pcm.append(block)
        elif kind == "response.audio.done":
            invalid |= audio_done
            audio_done = True
        else:
            value = event.get("transcript" if kind.endswith(".done") else "delta")
            if transcript is not None or not isinstance(value, str) or len(value) > 512:
                return None
            if kind.endswith(".done"):
                transcript = value
            else:
                fragments += value
                if len(fragments) > 512:
                    return None
    return None
