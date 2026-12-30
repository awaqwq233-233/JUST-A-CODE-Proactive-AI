"""本机 MiniCPM 复刻声的固定语料。会话只读，不缓存用户说过的话或查询结果。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import tempfile

import numpy as np

from .phone_dialogue import LONG_COUNT_THRESHOLD, PhoneGuard, canonical_count, number_answer
from .phone_interrupt import RESUME_CUES
from .phone_labels import CUE, NO_FRAME_CUE, SEARCH_CUE, SEARCH_FAILED, SEARCH_MISS, WEB_FAILED
from .phone_receipt import WORK_NOTICES
from .realtime_protocol import INPUT_RATE, OUTPUT_RATE

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / ".cache/phone/native"
_BASE_NOTICES = (*RESUME_CUES.values(), CUE, NO_FRAME_CUE, SEARCH_CUE, SEARCH_MISS, SEARCH_FAILED, WEB_FAILED)
NOTICES = (*_BASE_NOTICES, *WORK_NOTICES)
DIGITS = "零一二三四五六七八九"


def numeral(value):
    """读出整算范围内的中文整数。十几不读一十几，百位以上保留中间的零。"""
    if not 0 <= value < 10000:
        raise ValueError("超出本地整算范围")
    if value < 10:
        return DIGITS[value]
    result = ""
    for place, unit in ((1000, "千"), (100, "百"), (10, "十"), (1, "")):
        digit, value = divmod(value, place)
        if digit:
            if not (place == 10 and digit == 1 and not result):
                result += DIGITS[digit]
            result += unit
        elif result and value and not result.endswith("零"):
            result += "零"
    return result


NUMBERS = tuple(map(numeral, range(100)))
_BASE_VOCABULARY = (*NUMBERS, "等于", *_BASE_NOTICES)
VOCABULARY = (*_BASE_VOCABULARY, *WORK_NOTICES)


def count_words(text):
    """仅展开共享计数协议核准的完整升降序列，不在语音层另设较短上限。"""
    return tuple(NUMBERS[n] for n in canonical_count(text))


def bound_long_count(guard, text):
    """扩容仅服务已确认的本轮完整数列，不能借同长度字幕或手动测试进入。"""
    return (isinstance(guard, PhoneGuard) and guard.topic == "count" and not guard.manual
            and len(canonical_count(text)) > LONG_COUNT_THRESHOLD
            and text.replace("，", "、") == guard.count_sequence)


def calculation_word(text):
    """重新核算整句，防止从任意字幕中抽取数字作为答案。"""
    left, op, right = text.partition("等于")
    if not op or not re.fullmatch(r"负?[0-9]{1,4}。", right) or number_answer(left + "等于几") != text:
        return ""
    return ("负" if right.startswith("负") else "") + numeral(int(right[:-1].removeprefix("负")))


def spoken_equation(text):
    """临时原声合成时读完整算式，单独的“等于八”容易被听成“等于吧”。"""
    if not calculation_word(text):
        return ""
    return re.sub(r"[0-9]+", lambda match: numeral(int(match[0])), text)


def readback(model, pcm):
    """按生产重采样流程复听一组受限原声，保留汉字数字，不将结果送入对话管线。"""
    import soxr
    samples = soxr.resample(pcm, OUTPUT_RATE, INPUT_RATE)
    text, _ = model.readback(np.pad(samples, (3200, 3200)))
    return text


def voice_key(voice):
    """绑定参考 PCM、固定引擎、复听模型和语料，手机图像或浏览器更新不影响原声。"""
    key = hashlib.sha256(b"jac:phone:minicpm:24000:f32:v1")
    key.update((ROOT / "backend.lock.json").read_bytes())
    key.update((ROOT / "new_computer_download/patches/engine-loopback-native-voice.patch").read_bytes())
    short = json.loads((ROOT / "phone.lock.json").read_text(encoding="utf-8"))["short_speech"]
    key.update(json.dumps(short, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    # 新增的工作回执在尾部逐项绑定原文、环境和 PCM。补装短句不应使已经复听的整套数字失效。
    key.update("\n".join(_BASE_VOCABULARY).encode("utf-8"))
    key.update(np.asarray(voice, dtype="<f4").tobytes())
    return key.hexdigest()


def _valid(word, pcm):
    """限制原声字词、固定句的长度和幅度，拒绝无声、失真和非有限样本。"""
    limit = 8 if word in NOTICES else 1
    return (isinstance(pcm, np.ndarray) and pcm.ndim == 1 and pcm.dtype == np.dtype("<f4")
            and OUTPUT_RATE // 8 <= len(pcm) <= limit * OUTPUT_RATE
            and np.isfinite(pcm).all() and .005 <= np.abs(pcm).max() <= 1.)


class NativeVoice:
    """启动时一次性载入有限词表，播放时不做磁盘读写或模型推理。"""

    def __init__(self, folder=None):
        """未装预制声时保留空实例，交给同一会话的原生合成。"""
        self.folder = folder
        self.clips = {}

    @classmethod
    def load(cls, voice, root=CACHE):
        """按模板分区。单个文件损坏或被换位时拒用该文件，不借用其他音色。"""
        cache = cls(root / voice_key(voice))
        if root.is_symlink() or cache.folder.is_symlink() or not cache.folder.is_dir():
            return cache
        for i, word in enumerate(VOCABULARY):
            path = cache.folder / f"{i}.pcm"
            try:
                if path.is_symlink() or not path.is_file() or path.stat().st_size > OUTPUT_RATE * 32 + 32:
                    continue
                with path.open("rb") as source:
                    digest, data = source.read(32), source.read(OUTPUT_RATE * 32 + 1)
                if digest != cache._checksum(word, data):
                    continue
                pcm = np.frombuffer(data, dtype="<f4")
                if _valid(word, pcm):
                    cache.clips[word] = pcm
            except (OSError, ValueError):
                continue
        return cache

    @property
    def ready(self):
        """仅完整预制后才通过安装自检。"""
        return all(word in self.clips for word in VOCABULARY)

    def _checksum(self, word, data):
        """把后端、模板、词项与 PCM 一起校验，避免数字串位或误用异色文件。"""
        return hashlib.sha256((self.folder.name + ":" + word).encode("utf-8") + data).digest()

    def save(self, word, pcm):
        """仅安装脚本写入封闭语料，按项原子替换，安装中断后可复用已验收部分。"""
        if word not in VOCABULARY or not _valid(word, pcm):
            raise ValueError("本地预制语料或波形不合规")
        if self.folder is None or self.folder.is_symlink() or self.folder.parent.is_symlink():
            raise ValueError("本地原声缓存目录不可用")
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        data = pcm.tobytes()
        path = self.folder / f"{VOCABULARY.index(word)}.pcm"
        with tempfile.TemporaryDirectory(dir=self.folder) as folder:
            temporary = Path(folder) / "clip.pcm"
            temporary.write_bytes(self._checksum(word, data) + data)
            temporary.chmod(0o600)
            temporary.replace(path)
        self.clips[word] = pcm

    def lookup(self, text):
        """拼成一段完整可暂停的 PCM。只有核算过的答案、连续数字和固定提示可命中。"""
        if not isinstance(text, str):
            return None
        if text in NOTICES:
            return self.clips.get(text)
        if answer := calculation_word(text):
            return self._compose(("等于", answer), 140, 190)[0]
        return self.count_audio(text)[0]

    def count_audio(self, text):
        """数字和位置来自同一次拼接。只为核验过的数列保留每个数的真实起点及原声音片。"""
        if not isinstance(text, str):
            return None, ()
        return self._compose(count_words(text), 350 if "，" in text else 140, 80)

    def _compose(self, words, gap_ms, tail_ms):
        """一次分配整段音频，词界只引用固定音片，不复制整段或按照平均时长猜测位置。"""
        if not words or any(word not in self.clips for word in words):
            return None, ()
        start = 960
        pieces, positions = [np.zeros(start, dtype="<f4")], []
        for i, word in enumerate(words):
            clip = self.clips[word]
            positions.append((start, clip))
            # 声卡只接收一整段，词间停顿与网络、GPU 负载和上行节拍无关。
            pause = tail_ms if i + 1 == len(words) else gap_ms
            # 倒数时“十、九”紧连容易听成“十九”。仅在可连成另一个数词的边界留足间隙。
            if word == "十" and i + 1 < len(words) and words[i + 1] in NUMBERS[1:10]:
                pause = max(pause, 200)
            gap = np.zeros(OUTPUT_RATE * pause // 1000, dtype="<f4")
            pieces.extend((clip, gap))
            start += len(clip) + len(gap)
        return np.concatenate(pieces), tuple(positions)
