"""SenseVoiceSmall 的手机短句旁路。只确认整算与当前断点的续播控制，不授权联网或执行任务。"""

import re

import numpy as np

from .phone_dialogue import count_hint, count_review_key, number_answer
from .phone_interrupt import continuation, control_hint
from .phone_models import cpu_session, model_files


def allowed_short(text, controls):
    """在进程两端复查封闭语法。短肯定还要由会话核对已出声的提示，绝不产生新任务。"""
    if not isinstance(text, str) or not re.fullmatch(r"[\u4e00-\u9fff0-9]{1,24}", text):
        return False
    return "等于" in number_answer(text) or bool(controls and continuation(text, prompted=True))


def confirmed_short(text, confidence, *, controls):
    """每个非空 CTC 字和整体都须有足够支持，避免截掉“不”等低分字后反转含义。"""
    if (not confidence or not all(.50 <= p <= 1. for p in confidence)
            or (len(confidence) == 1 and confidence[0] < .95)
            or sum(confidence) < .83 * len(confidence)):
        return ""
    return text if allowed_short(text, controls) else ""


def product_hint(text, confidence):
    """短句模型只为整句第二遍听辨提供类别线索。线索本身不能作转写、取帧或同意传图。"""
    if not isinstance(text, str) or len(text) > 16 or not confidence or not all(0 <= p <= 1 for p in confidence):
        return ""
    quality = sum(confidence) / len(confidence)
    if quality >= .8 and re.fullmatch(r"这[这个]?是(?:什么|审么|审美|神么)型号[呢啊呀]?", text):
        return "model"
    if quality >= .88 and min(confidence) >= .55 and re.fullmatch(
            r"这[台部个]手机是(?:哪一款|哪个型号)[呢啊呀]?", text):
        return "phone"
    if quality >= .64 and re.fullmatch(
            r"这(?:个)?是什么(?:手|首|收|show)(?:柄|丙|饼|冰|兵|明|病|领|钉|订|定|听)[呢啊呀]?", text):
        return "pad"
    return ""


def _math_question(text, scores):
    """只有完整问法且原始声学分数不足才补听，不从否定、转述或复合命令中截取算式。"""
    return bool(scores and len(text) <= 16 and re.search(r"(?:多少|几|呢)$", text)
                and re.search(r"[零一二两三四五六七八九十0-9]", text)
                and (min(scores) < .50 or sum(scores) < .83 * len(scores))
                and all(0 <= p <= 1 for p in scores)
                and not re.search(r"不|别|勿|禁止|没有?[让要请叫算]|说|问|意思|打开|删除|然后|再|上传|执行|还有|"
                                  r"同时|接着|取消|告诉|查|为什么|是否|对吗|算了|停", text))


class ShortSpeech:
    """在既有手机 CPU 转写子进程中使用固定中文、无标点和无数字改写的 CTC 模型。"""

    def __init__(self):
        """核对 sherpa-onnx 转换的 SenseVoiceSmall 权重、词表、元数据和前端参数。"""
        import kaldi_native_fbank
        self.fbank = kaldi_native_fbank
        directory = model_files("short_speech")
        self.session = cpu_session(directory / "model.int8.onnx")
        meta = self.session.get_modelmeta().custom_metadata_map
        expected = {"model_type": "sense_voice_ctc", "lfr_window_size": "7", "lfr_window_shift": "6",
                    "normalize_samples": "0", "lang_zh": "3", "without_itn": "15", "vocab_size": "25055"}
        if any(meta.get(key) != value for key, value in expected.items()):
            raise ValueError("手机短句模型的前端参数不符")
        self.offset, self.scale = (np.fromstring(meta[key], sep=",", dtype=np.float32)
                                   for key in ("neg_mean", "inv_stddev"))
        rows = (directory / "tokens.txt").read_text(encoding="utf-8").splitlines()
        self.tokens = {int(index): token for token, index in (line.rsplit(" ", 1) for line in rows)}
        if (self.offset.shape != (560,) or self.scale.shape != (560,)
                or len(self.tokens) != int(expected["vocab_size"])):
            raise ValueError("手机短句特征或词表维度不符")

    def _features(self, samples):
        """按训练采用的幅度和汉明窗提取 80 维滤组特征，每 6 帧取一个补边的 7 帧窗口。"""
        options = self.fbank.FbankOptions()
        options.frame_opts.dither = 0.
        options.frame_opts.window_type = "hamming"
        options.frame_opts.snip_edges = True
        options.mel_opts.num_bins = 80
        options.mel_opts.low_freq = 20
        stream = self.fbank.OnlineFbank(options)
        stream.accept_waveform(16000, (samples * 32768.).tolist())
        stream.input_finished()
        frames = np.asarray([stream.get_frame(i) for i in range(stream.num_frames_ready)])
        indices = np.arange(0, len(frames), 6)[:, None] + np.arange(-3, 4)
        stacked = frames[np.clip(indices, 0, len(frames) - 1)].reshape(-1, 560)
        return (stacked + self.offset) * self.scale

    def decode(self, samples, *, controls=False):
        """只对 VAD 给出的四秒内完整短句开放控制和整算判定。"""
        return self.turn(samples, controls=controls)[0]

    def turn(self, samples, *, controls=False):
        """区分直接可用的本地短答和必须再由 Whisper 确认的线索。所有复听都保留完整开口。"""
        if len(samples) > 4 * 16000:
            return "", ""
        text, confidence = self.readback(samples)
        answer = confirmed_short(text, confidence, controls=controls)
        if answer and not number_answer(answer):
            return answer, ""
        if controls and confidence and (hint := control_hint(text)):
            if confirmed := self._repeat_control(samples, text, confidence, hint):
                return confirmed, ""
            # 近音只能提示父进程检查当前断点并用 Whisper 重听原声。
            return "", hint if min(confidence) >= .2 and sum(confidence) >= .25 * len(confidence) else ""
        if answer:
            # 前补半个 CTC 时间步，检查容易混淆的一、七等数字。两条合法算式有冲突便留给 Whisper。
            shifted, _ = self.readback(np.pad(samples, (480, 0)))
            other = number_answer(shifted)
            return (answer if not other or other == number_answer(answer) else ""), ""
        if _math_question(text, confidence):
            # 模糊的问句分别放慢和加速核对，减少两次同方向错认同一数字的机会。
            slower, score = self._respeed(samples, .85)
            other = number_answer(slower)
            if (other and "等于" in other and confirmed_short(slower, score, controls=False)
                    and min(score) >= .60 and number_answer(text) in ("", other)):
                faster, check = self._respeed(samples, 1.04)
                if (faster == slower and confirmed_short(faster, check, controls=False) and min(check) >= .60):
                    return faster, ""
        if "从" in text and re.search(r"[数树术速处书输竖][到造照]", text):
            replay = self._respeed(samples, 1.02)
            hint = count_hint(text, confidence, *replay)
            if not hint and (number_answer(count_review_key(text)) or number_answer(count_review_key(replay[0]))):
                extra = self._respeed(samples, 1.08)
                hint = count_hint(text, confidence, *replay, corroboration=extra)
                if not hint and not number_answer(count_review_key(replay[0])):
                    hint = count_hint(text, confidence, *extra)
            return "", hint
        return "", product_hint(text, confidence)

    def _repeat_control(self, samples, text, confidence, hint):
        """弱应答必须两次高分复听完全一致。同意须与首句逐字一致，拒绝的首句也须明确否定。"""
        if text in {"继续", "继续数"} and min(confidence) >= .50:
            rates = (.85, 1.10)
        elif hint == "control:decline" and text.startswith("不用") and min(confidence[:2]) >= .40:
            rates = (.80, .85)
        else:
            return ""
        previous = ""
        for rate in rates:
            heard, scores = self._respeed(samples, rate)
            if (not confirmed_short(heard, scores, controls=True) or min(scores) < .70
                    or (previous and heard != previous) or control_hint(heard) != hint
                    or (heard != text and heard not in {"不用了", "不用继续了"})):
                return ""
            previous = heard
        return previous

    def _respeed(self, samples, rate):
        """仅在副本上改变整段语速再跑 CTC，不拼字、不截断，也不修改原始 PCM。"""
        import soxr
        return self.readback(soxr.resample(samples, 16000 * rate, 16000))

    def readback(self, samples):
        """复听有界音频，返回 CTC 原文和逐字分数。供安装时核验固定语料，不派发任何指令。"""
        if (not 4800 <= len(samples) <= 9 * 16000 or not np.isfinite(samples).all()
                or np.max(np.abs(samples)) < .005):
            return "", []
        data = self._features(samples)
        logits = self.session.run(["logits"], {
            "x": data[None], "x_length": np.array([len(data)], dtype=np.int32),
            "language": np.array([3], dtype=np.int32), "text_norm": np.array([15], dtype=np.int32),
        })[0][0]
        if not np.isfinite(logits).all():
            return "", []
        ids = logits.argmax(axis=1)
        text, confidence = [], []
        # 前四帧是语言、情绪、声学事件和规范化标志，不能拼进用户转写。
        for pos in range(4, len(ids)):
            index = ids[pos]
            if not index or index == ids[pos - 1]:
                continue
            scores = logits[pos]
            confidence.append(float(1. / np.exp(scores - scores[index]).sum()))
            text.append(self.tokens[index])
        return "".join(text).replace("▁", ""), confidence
