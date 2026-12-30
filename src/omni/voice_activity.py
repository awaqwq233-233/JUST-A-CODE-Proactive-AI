"""仅做语音活动判定，供本地切句及百炼手机发图前的独立核对复用。"""

from collections import deque
import time

import numpy as np


class VadSegmenter:
    """WebRTC 30ms 判定，300ms 预留、600ms 句末、12s 上限。"""

    def __init__(self, detector=None, on_start=None, on_discard=None, *, mobile=False, on_brief=None):
        """创建 VAD；detector 仅供离线测试替换语音判定。"""
        if detector is None:
            import webrtcvad
            detector = webrtcvad.Vad(2)
        self.detector, self.mobile = detector, mobile
        self.on_start, self.on_discard = on_start, on_discard
        self.on_brief = on_brief if mobile else None
        self.playback_confirm = None
        self.reset()

    def reset(self):
        """重连/溢出时丢弃未结束语音，绝不把跨会话音频拼成指令。"""
        self.pending = np.zeros(0, dtype="float32")
        self.pending_overlap = False
        self.noise_floor = .004
        self.mobile_levels = deque(maxlen=60)
        self.mobile_lows = deque(maxlen=60)
        self.pre = deque(maxlen=10)
        self.frames, self.voiced, self.quiet = [], 0, 0
        self.overlap, self.discarding = False, False
        self.last_speech_at = 0.0
        self.response_sequence = 0
        self.response_started = False
        self.speech_started_at = None
        self.completed_sequences = []
        self.completed_tails = []
        self._tail_voice = 0
        self._last_overlap = None

    def _confirmed_tail(self):
        """只给播报末尾已经接上独立人声的整句做标记，原始重叠标记和任务权限不变。"""
        if (not self.mobile or not self.overlap or self._last_overlap is None or self.playback_confirm is None
                or self._tail_voice < 10 or 2 * self._tail_voice <= self.voiced):
            return False
        # 最后一个回采块之后另留两个 Silero 窗口。只有干净区间的检测可确认后半句，句末静音不计。
        return self.playback_confirm(self._last_overlap + .064, self.last_speech_at)

    def _mobile_floor(self, frame, level):
        """从前 1.8 秒的电平估计持续背景，用最安静的 5ms 限制句中门槛。"""
        floor = min(.015, max(.005, self.noise_floor * (1.35 if self.frames else 2.2)))
        # 背景说话常被 WebRTC 判成语音，不能只在静音时更新。短窗口先沿用原门槛。
        if len(self.mobile_levels) >= 8:
            levels = sorted(self.mobile_levels)
            # 第 60 百分位对单次碰撞不敏感。保留音节间的短暂低谷，避免把整句近讲学成底噪。
            ambient = levels[len(levels) * 3 // 5]
            threshold = min(.08, 3 * ambient, 15 * min(self.mobile_lows))
            floor = max(floor, threshold * (.9 if self.frames else 1.))
        self.mobile_levels.append(level)
        subframes = frame.reshape(6, 80)
        self.mobile_lows.append(float(np.sqrt(np.mean(subframes * subframes, axis=1).min())))
        return floor

    def feed(self, samples, overlap=False, ended_at=None):
        """在 VAD 线程切片；返回完整句子，长句拒绝而不拆成多个任务。"""
        ended_at = time.monotonic() if ended_at is None else ended_at
        samples = np.asarray(samples, dtype="float32")
        if samples.ndim != 1 or not np.isfinite(samples).all():
            raise ValueError("VAD 音频格式错误")
        self.pending = np.concatenate((self.pending, samples))
        blocked = overlap or self.pending_overlap
        results = []
        self.completed_sequences = []
        self.completed_tails = []
        while len(self.pending) >= 480:
            frame, self.pending = self.pending[:480], self.pending[480:]
            frame_overlap, blocked = blocked, overlap
            pcm16 = (np.clip(frame, -1, 1) * 32767).astype("<i2").tobytes()
            level = float(np.sqrt(np.mean(frame * frame)))
            floor = self._mobile_floor(frame, level) if self.mobile else .005
            speech = level >= floor and self.detector.is_speech(pcm16, 16000)
            if self.mobile and not self.frames and not speech:
                self.noise_floor += .04 * (min(.012, level) - self.noise_floor)
            if speech:
                self.last_speech_at = ended_at - len(self.pending) / 16000
            if self.discarding:
                self.quiet = 0 if speech else self.quiet + 1
                if self.quiet >= 20:
                    self.discarding, self.quiet, self.voiced, self.overlap = False, 0, 0, False
                continue
            if not self.frames:
                if not speech:
                    self.pre.append((frame.copy(), frame_overlap))
                    continue
                self.speech_started_at = ended_at - (len(self.pending) + 480) / 16000
                self.frames = [f for f, _ in self.pre]
                self.overlap = False
                self._tail_voice = 0
                self._last_overlap = None
                self.pre.clear()
                self.response_sequence, self.response_started = 0, False
            self.frames.append(frame.copy())
            self.overlap |= frame_overlap and speech
            if self.mobile:
                if frame_overlap:
                    self._last_overlap = ended_at - len(self.pending) / 16000
                    self._tail_voice = 0
                elif speech:
                    self._tail_voice += 1
            self.voiced += bool(speech)
            if self.voiced >= 10 and not self.response_started:
                # 播放重叠时只读 VAD 线程已算好的分数。若开头是碰撞声，后半句仍可随时确认。
                now = ended_at - len(self.pending) / 16000
                if (not self.mobile or not self.overlap or self.playback_confirm is None
                        or self.playback_confirm(self.speech_started_at, now)):
                    self.response_sequence = self.on_start() if self.on_start else 0
                    self.response_started = True
            self.quiet = 0 if speech else self.quiet + 1
            if len(self.frames) >= 400:
                self.frames = []
                self.pre.clear()
                self.discarding, self.quiet = True, 0
                if self.on_discard:
                    self.on_discard(self.response_sequence, "long_speech" if self.response_started else "playback_noise")
                continue
            if self.quiet >= 20:
                # 仅已出声的续播询问允许短应答。普通语音、取图和云端开口仍需 300 ms。
                brief = self.on_brief() if self.on_brief and 5 <= self.voiced < 10 else None
                if self.response_started or brief is not None:
                    results.append((np.concatenate(self.frames), self.overlap,
                                    ended_at - len(self.pending) / 16000))
                    self.completed_sequences.append(self.response_sequence if brief is None else brief)
                    self.completed_tails.append(bool(brief is None and self._confirmed_tail()))
                elif self.on_discard:
                    self.on_discard(self.response_sequence, "short_noise" if self.voiced < 10 else "playback_noise")
                self.frames, self.voiced, self.quiet, self.overlap = [], 0, 0, False
        self.pending_overlap = blocked if len(self.pending) else False
        return results


class PhoneOnsets:
    """只保留近期已确认的手机语音起点，使用与百炼相同的累计采样时钟。"""

    def __init__(self, detector=None):
        """分句和事件队列独立；每条连接重新创建，旧会话不能给新画面放行。"""
        self.segmenter = VadSegmenter(detector=detector, mobile=True, on_start=self._started)
        self._found = None
        self._available = deque(maxlen=6)
        self._closed_ms = -1

    def _started(self):
        """记录本机已确认至少 300 ms 有声的起点，绝对时刻不出本机。"""
        self._found = round(self.segmenter.speech_started_at * 1000)
        return 0

    def measure(self, samples, end_ms):
        """只在取音频包的后台线程运行。一个 100 ms 音频包至多确认一处起点。"""
        self._found = None
        self.segmenter.feed(samples, ended_at=end_ms / 1000)
        return self._found

    def record(self, start_ms):
        """事件循环接收不可变判定结果，不访问仍在分句的缓冲。"""
        if start_ms is not None and start_ms > self._closed_ms:
            self._available.append(start_ms)

    def close_turn(self, end_ms):
        """清掉上一句尚未使用的起点，也拒绝其在切句线程迟到的确认。"""
        self._closed_ms = max(self._closed_ms, end_ms)
        while self._available and self._available[0] <= self._closed_ms:
            self._available.popleft()

    def take(self, start_ms):
        """仅消费一个相差不超过半秒的最近起点。两次云端开口不能共用一次本地确认。"""
        if not self._available:
            return False
        best = min(self._available, key=lambda value: abs(value - start_ms))
        if abs(best - start_ms) > 500:
            return False
        while self._available.popleft() != best:
            pass
        return True
