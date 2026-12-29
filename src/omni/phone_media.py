"""用单条 USB scrcpy 流为 Gateway 提供同一时钟上的手机后摄和麦克风。"""

import json
import os
from pathlib import Path
import queue
import select
import tempfile
import subprocess
import sys
import threading
import time

import cv2
import numpy as np

from . import phone_decoder
from .media import LiveDevices
from .phone_vision import OpeningFrames

ROOT = Path(__file__).resolve().parents[2]
BRIDGE = ROOT / ".cache/phone" / json.loads((ROOT / "phone.lock.json").read_text(encoding="utf-8"))["bundle"]


class PhoneDevices(LiveDevices):
    """手机解码进程拥有媒体时钟；播放沿用 Mac 设备，现场媒体只保存在内存。"""

    def __init__(self, **kwargs):
        """为一次会话准备短时画面历史及一秒音频缓冲。"""
        super().__init__(**kwargs)
        self.process = None
        self.decoder = None
        self.work = None
        self.origin = None
        self.next_video_time = None
        self.disconnected = False
        limit = None
        if self.streaming:
            from .bailian_protocol import MAX_IMAGE_BYTES
            limit = MAX_IMAGE_BYTES
        self.openings = OpeningFrames(limit, track_view=self.streaming)
        self.onset_frames = self.onset_sharper_frames = 0
        self.onset_max_age_ms = 0.
        self._preview = None

    def _publish_jpeg(self, frame, jpeg, stamp):
        """原子地替换最近一次解码的图和到达时间。按钮与预览均不消耗语音帧。"""
        result = super()._publish_jpeg(frame, jpeg, stamp)
        self._preview = (time.monotonic(), result)
        return result

    def _recent(self, age):
        """断流、重连、采集退出时立即撤销画面，避免向用户显示或上传旧视角。"""
        preview = self._preview
        if (self.stop_event.is_set() or self.error or self.disconnected or preview is None
                or not 0 <= time.monotonic() - preview[0] <= age):
            return None
        return preview[1]

    def test_frame(self):
        """点击测试只能取得最近一秒的原始 JPEG，不能从旧话轮或前一次会话捞图。"""
        return self._recent(1.)

    def latest_frame(self):
        """只给工作台近期的画面。停流后保留最后一帧会掩盖真实连接状态。"""
        return super().latest_frame() if self._recent(1.5) else None

    def frame_at(self, timestamp):
        """本地视觉问句和云端开口事件共享原始帧率，迟到事件仍可查预览历史。"""
        return self.opening_at(timestamp)[0]

    def opening_at(self, timestamp):
        """一次取出开口图和连续取景标记。预览历史无法证明期间未换物。"""
        result = self.openings.with_view(timestamp)
        if result is None:
            return super().frame_at(timestamp), None
        jpeg, age, sharper, view = result
        self.onset_frames += 1
        self.onset_sharper_frames += sharper
        self.onset_max_age_ms = max(self.onset_max_age_ms, age * 1000)
        return jpeg, view

    def _gateway_packet(self, block, end):
        """本地一秒上行仍按手机媒体时间匹配中点之前最近的后摄画面。"""
        return block, super().frame_at(end - .5)

    def start(self):
        """确认 USB 已获授权，创建私有命名管道，只启动手机输入及 Mac 输出。"""
        client, adb = BRIDGE / "scrcpy", BRIDGE / "adb"
        if not all(path.is_file() for path in (client, adb, BRIDGE / "scrcpy-server")):
            raise RuntimeError("请先安装手机采集组件：new_computer_download/run.sh --only phone")
        state = subprocess.run([adb, "-d", "get-state"], capture_output=True, timeout=6)
        if state.returncode or state.stdout.strip() != b"device":
            raise ConnectionError("请通过 USB 只连接一台手机，解锁并允许这台 Mac 调试")
        self.open_speaker()
        self.work = tempfile.TemporaryDirectory(prefix="jac-usb-")
        fifo = Path(self.work.name) / "capture.mkv"
        os.mkfifo(fifo, 0o600)
        reader = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
        writer = None
        try:
            writer = os.open(fifo, os.O_WRONLY)
            os.set_blocking(reader, True)
            command = [client, "-d", "--no-window", "--no-playback", "--no-control",
                       "--audio-source=mic", "--require-audio", "--record-format=mkv",
                       f"--record={fifo}", "--video-source=camera", "--camera-id=0",
                       "--camera-size=640x480", "--camera-fps=15", "--video-codec-options=i-frame-interval=1"]
            self.process = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env={**os.environ, "ADB": str(adb), "SCRCPY_SERVER_PATH": str(BRIDGE / "scrcpy-server")})
            worker = threading.Thread(target=self._decode, args=(reader, writer), name="jac-usb-input")
            self.threads = [worker]
            worker.start()
        except BaseException:
            os.close(reader)
            if writer is not None:
                os.close(writer)
            self._terminate(self.process)
            raise

    def _decode(self, reader, writer):
        """隔离 PyAV 和 OpenCV 自带的两套 FFmpeg，沿用同一条私有管道和原始媒体时钟。"""
        try:
            with os.fdopen(reader, "rb", buffering=0) as pipe:
                if self.stop_event.is_set():
                    return
                # 与桥接启动并行准备解码器。stderr 仍由正常诊断通道接收，不与二进制数据混用。
                self.decoder = subprocess.Popen([sys.executable, "-I", "-B", phone_decoder.__file__],
                                                stdin=pipe, stdout=subprocess.PIPE)
            stream = self.decoder.stdout
            # 先保留一个本地写端，防止 scrcpy 还没打开 FIFO 就读到 EOF。
            while not self.stop_event.is_set() and not select.select([stream], [], [], .1)[0]:
                if self.process.poll() is not None:
                    break
            if self.stop_event.is_set():
                return
            os.close(writer)
            writer = None
            for origin, timestamp, data in phone_decoder.frames(stream):
                if self.stop_event.is_set():
                    return
                self.origin = origin
                if data.ndim == 3:
                    self._receive_video(timestamp, data)
                else:
                    self._receive_audio(timestamp, data)
            code = self.decoder.wait(timeout=2)
            if code == phone_decoder.NO_STREAM:
                raise ValueError("手机未同时提供后摄和麦克风")
            if code == phone_decoder.NO_TIME:
                raise ValueError("手机帧缺少时间戳")
            raise EOFError("手机媒体流结束")
        except (EOFError, cv2.error, OSError, RuntimeError, ValueError, queue.Full, subprocess.TimeoutExpired) as error:
            if not self.stop_event.is_set():
                # 系统或上行长时间停顿会填满本代采集队列。废弃整代，由外层有限重连，不回灌旧音画。
                self.disconnected = isinstance(error, (EOFError, OSError, queue.Full, subprocess.TimeoutExpired))
                if isinstance(error, queue.Full):
                    self.error = "手机采集积压超过缓存，需要重新连接"
                else:
                    self.error = ("手机 USB 音视频流中断，请检查连接与授权" if self.disconnected
                                  else f"手机采集失败：{type(error).__name__} {error}")
        finally:
            try:
                if writer is not None:
                    os.close(writer)
                if self.decoder:
                    self._terminate(self.decoder)
                    self.decoder.stdout.close()
            finally:
                self.camera_ready.set()

    def _receive_video(self, timestamp, image):
        """在解码线程预选开口画面，预览和本地常规配帧仍按 5–10 fps 发布。"""
        stamp = self.origin + timestamp
        if image.shape[:2] != (480, 640):
            image = cv2.resize(image, (640, 480))
        jpeg = self.openings.add(image, stamp)
        if self.next_video_time is not None and stamp < self.next_video_time - .004:
            return
        period = 1 / self.fps
        schedule = self.next_video_time
        if schedule is None or stamp - schedule >= period:
            schedule = stamp
        self.next_video_time = schedule + period
        self._publish_jpeg(image, jpeg, stamp)

    def _receive_audio(self, timestamp, samples):
        """将手机 PCM 分给 VAD，并让每秒上行音频携带同时段的画面。"""
        end = self.origin + timestamp + len(samples) / 16000
        self.mic_rms_current = float(np.sqrt(np.mean(samples * samples)))
        self.mic_rms_max = max(self.mic_rms_max, self.mic_rms_current)
        samples = np.clip(samples * self.mic_gain, -1, 1)
        if self.audio_tap is not None:
            # 容器预读可能让按首帧推算的时间超前。已收到的声音最迟发生在当前时刻。
            # 只校正与 Mac 播放的重叠判断，VAD 分句和开口选帧仍用原始音画时钟。
            overlap = self.playing_at(min(end, self._clock()), len(samples) / 16000)
            self.audio_tap(samples, overlap, ended_at=end)
        self._publish_audio(samples, end)

    @staticmethod
    def _terminate(process):
        """仅回收本次会话的子进程。正常退出超时后强制回收，避免重连时残留旧解码器。"""
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)

    def finish_input(self):
        """先通知本次桥接停止写入，再回收解码器唤醒读取。保留 Mac 播放流收尾。"""
        self.stop_event.set()
        try:
            self._terminate(self.process)
        finally:
            self._terminate(self.decoder)

    def stop(self):
        """完整回收本次桥接及解码线程，不接管公用 ADB 服务。"""
        self.finish_input()
        cleaned = super().stop()
        if self.work is not None:
            self.work.cleanup()
        return cleaned
