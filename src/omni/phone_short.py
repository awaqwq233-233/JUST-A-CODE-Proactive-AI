"""SenseVoiceSmall 的手机短句旁路。只确认整算与当前断点的续播控制，不授权联网或执行任务。"""

import re

import numpy as np

from .phone_dialogue import number_answer
from .phone_interrupt import continuation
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
        """只处理 VAD 给出的完整短句。去空白和相邻重复帧，拒绝任何未识别词或多余语言标志。"""
        if (not 4800 <= len(samples) <= 4 * 16000 or not np.isfinite(samples).all()
                or np.max(np.abs(samples)) < .005):
            return ""
        data = self._features(samples)
        logits = self.session.run(["logits"], {
            "x": data[None], "x_length": np.array([len(data)], dtype=np.int32),
            "language": np.array([3], dtype=np.int32), "text_norm": np.array([15], dtype=np.int32),
        })[0][0]
        if not np.isfinite(logits).all():
            return ""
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
        return confirmed_short("".join(text).replace("▁", ""), confidence, controls=controls)
