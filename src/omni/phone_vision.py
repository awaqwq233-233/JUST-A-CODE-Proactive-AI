"""手机开口选帧。只在 USB 解码线程比较已有画面，每轮仍只使用一张原视场 JPEG。"""

from collections import deque
from dataclasses import dataclass
import threading

import cv2
import numpy as np


@dataclass(frozen=True, eq=False)
class _Candidate:
    """保留待比较的原图编码、取景缩略图及中央细节强度。"""

    stamp: float
    jpeg: bytes
    thumbnail: np.ndarray
    sharpness: float

    def same_view(self, thumbnail: np.ndarray) -> bool:
        """同时限制全局色差和局部变化，避免背景不动时错用旧物品。"""
        diff = cv2.absdiff(self.thumbnail, thumbnail)
        return max(cv2.mean(diff)) < 5 and diff.max() < 36


def _encode(frame: np.ndarray, limit: int | None) -> bytes:
    """优先保留彩色小字的色度细节，复杂场景超出云端预算时逐级压缩。"""
    for params in ([cv2.IMWRITE_JPEG_QUALITY, 92,
                    cv2.IMWRITE_JPEG_SAMPLING_FACTOR, cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444],
                   [cv2.IMWRITE_JPEG_QUALITY, 78], [cv2.IMWRITE_JPEG_QUALITY, 60]):
        ok, encoded = cv2.imencode(".jpg", frame, params)
        if not ok:
            raise RuntimeError("手机 JPEG 编码失败")
        if limit is None or encoded.nbytes <= limit:
            return encoded.tobytes()
    # 保留当前画面，协议层会拒绝超限帧，不为满足大小限制而换用旧物品。
    return encoded.tobytes()


class OpeningFrames:
    """最近 24 个采集时刻的选择结果。只让解码线程操作候选，读取者只取成品。"""

    def __init__(self, limit: int | None = None, *, track_view: bool = False):
        """15 fps 下比较当前和前两帧，不等待未来帧。"""
        self.limit = limit
        self._track_view = track_view
        self._previous = deque(maxlen=2)
        self._ready = deque(maxlen=24)
        self._lock = threading.Lock()
        self._anchor = self._view = None

    def add(self, frame: np.ndarray, stamp: float) -> bytes:
        """中央缺少锐利边缘且视场稳定时，允许回看不超过 150 毫秒。"""
        gray = cv2.cvtColor(frame[120:360, 160:480], cv2.COLOR_BGR2GRAY)
        sharpness = cv2.meanStdDev(cv2.Laplacian(gray, cv2.CV_16S))[1].item()
        thumb = cv2.resize(frame, (48, 36), interpolation=cv2.INTER_AREA)
        current = _Candidate(stamp, _encode(frame, self.limit), thumb, sharpness)
        # 云端插话只比较同一段连续取景。相对首帧检查缓慢漂移，断帧和转回原处也换标记。
        if self._track_view and (not self._previous or not 0 < stamp - self._previous[-1].stamp <= .15
                                 or not current.same_view(self._anchor)
                                 or not current.same_view(self._previous[-1].thumbnail)):
            self._anchor, self._view = thumb, object()
        best = current
        if sharpness < 12:
            for older in reversed(self._previous):
                if not 0 < stamp - older.stamp <= .15 or not current.same_view(older.thumbnail):
                    break
                if older.sharpness > max(best.sharpness, sharpness * 1.5 + 3):
                    best = older
        self._previous.append(current)
        with self._lock:
            self._ready.append((stamp, current.jpeg, best.stamp, best.jpeg, self._view))
        return current.jpeg

    def at(self, timestamp: float) -> tuple[bytes, float, bool] | None:
        """普通取帧者只接收原有的 JPEG、帧龄和清晰度选择。"""
        result = self.with_view(timestamp)
        return result[:3] if result else None

    def with_view(self, timestamp: float) -> tuple[bytes, float, bool, object | None] | None:
        """按开口时钟取结果。较清晰候选过期时退回同一时刻的最近帧。"""
        with self._lock:
            for stamp, jpeg, chosen, candidate, view in reversed(self._ready):
                if 0 <= timestamp - stamp <= 1:
                    if timestamp - chosen <= 1:
                        return candidate, timestamp - chosen, chosen != stamp, view
                    return jpeg, timestamp - stamp, False, view
        return None
