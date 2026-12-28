"""本地手机播放期间的二次人声判定。使用已安装的 CPU 模型，不缓存录音、不改变桌面或云端的切句。"""

from collections import deque
import hashlib
from importlib.metadata import distribution

import numpy as np

from .phone_models import model_spec


class PlaybackSpeech:
    """在 VAD 线程持续按 32 ms 解码，WebRTC 的开口候选只读取已经算好的概率。"""

    def __init__(self):
        """直接校验并加载 faster-whisper 随包的 Silero VAD，不在主程序导入 Whisper 或分配 GPU。"""
        import onnxruntime as ort
        spec = model_spec("playback_vad")
        package = distribution("faster-whisper")
        path = package.locate_file(spec["path"])
        if (package.version != spec["version"] or path.is_symlink() or path.stat().st_size != spec["bytes"]
                or hashlib.sha256(path.read_bytes()).hexdigest() != spec["sha256"]):
            raise ValueError("播放人声判定模型与手机清单不符")
        options = ort.SessionOptions()
        options.inter_op_num_threads = options.intra_op_num_threads = 1
        options.enable_cpu_mem_arena = False
        self.session = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
        self.reset()

    def reset(self):
        """跨连接清空循环网络状态、重叠前缀和余下的零散采样。"""
        self.h = np.zeros((1, 1, 128), np.float32)
        self.c = np.zeros_like(self.h)
        self.context = np.zeros(64, np.float32)
        self.tail = np.empty(0, np.float32)
        self.events = deque(maxlen=400)

    def feed(self, samples, ended_at):
        """仅在独立工作线程锁外推理。各段共享 64 个前缀采样，绝不修改输入缓冲。"""
        data = np.concatenate((self.tail, samples))
        n = len(data) // 512
        self.tail = data[n * 512:].copy()
        if not n:
            return
        blocks = data[:n * 512].reshape(-1, 512)
        prefix = np.concatenate((self.context[None], blocks[:-1, -64:]), axis=0)
        self.context = blocks[-1, -64:].copy()
        features = np.concatenate((prefix, blocks), axis=1)
        probs, self.h, self.c = self.session.run(None, {"input": features, "h": self.h, "c": self.c})
        if probs.size != n or not np.isfinite(probs).all():
            raise ValueError("播放人声判定输出无效")
        first = ended_at - (len(data) - 512) / 16000
        for i, prob in enumerate(probs.reshape(-1)):
            if prob >= .55:
                self.events.append(first + .032 * i)

    def confirms(self, start, end):
        """只统计与当前候选重叠的三个有声窗口，忽略前句、短促键响及大包中尚未到达的后半段。"""
        hits = 0
        for stamp in reversed(self.events):
            if stamp <= start:
                break
            if stamp <= end + 1e-6:
                hits += 1
                if hits >= 3:
                    return True
        return False
