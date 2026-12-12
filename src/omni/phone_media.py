"""用单条 USB scrcpy 流为 Gateway 提供同一时钟上的手机后摄和麦克风。"""

from collections import deque
import json
import os
from pathlib import Path
import queue
import select
import tempfile
import subprocess
import threading
import time

import av
import numpy as np

from .media import LiveDevices

ROOT = Path(__file__).resolve().parents[2]
BRIDGE = ROOT / ".cache/phone" / json.loads((ROOT / "phone.lock.json").read_text(encoding="utf-8"))["bundle"]


class PhoneDevices(LiveDevices):
    """单个解码线程拥有媒体时钟；播放沿用 Mac 设备，现场媒体只保存在内存。"""

    def __init__(self, **kwargs):
        """为一次会话准备短时画面历史及一秒音频缓冲。"""
        super().__init__(**kwargs)
        self.process = None
        self.work = None
        self.history = deque(maxlen=18 * self.fps)
        self.history_lock = threading.Lock()
        self.origin = None
        self.next_video_time = None
        self.pending_audio = np.empty(0, dtype="float32")
        self.disconnected = False

    def frame_at(self, timestamp):
        """选取目标时间之前最近的帧；一秒以上的旧帧不能代表当前对象。"""
        with self.history_lock:
            return next((jpeg for stamp, jpeg in reversed(self.history)
                         if 0 <= timestamp - stamp <= 1), None)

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
        writer = os.open(fifo, os.O_WRONLY)
        os.set_blocking(reader, True)
        try:
            command = [client, "-d", "--no-window", "--no-playback", "--no-control",
                       "--audio-source=mic", "--require-audio", "--record-format=mkv",
                       f"--record={fifo}", "--video-source=camera", "--camera-id=0",
                       "--camera-size=640x480", "--camera-fps=15", "--video-codec-options=i-frame-interval=1"]
            self.process = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env={**os.environ, "ADB": str(adb), "SCRCPY_SERVER_PATH": str(BRIDGE / "scrcpy-server")})
        except BaseException:
            os.close(reader)
            os.close(writer)
            raise
        worker = threading.Thread(target=self._decode, args=(reader, writer), name="jac-usb-input")
        self.threads = [worker]
        worker.start()

    def _decode(self, reader, writer):
        """在后台解复用两路，使用媒体 PTS 对齐，断开时通知会话重建。"""
        try:
            with os.fdopen(reader, "rb", buffering=0) as pipe:
                try:
                    while not select.select([pipe], [], [], .2)[0]:
                        if self.stop_event.is_set():
                            return
                        if self.process.poll() is not None:
                            raise EOFError("手机桥接启动失败")
                finally:
                    os.close(writer)
                with av.open(pipe, format="matroska", options={"analyzeduration": "100000", "probesize": "65536"}) as media:
                    if not media.streams.video or not media.streams.audio:
                        raise ValueError("手机未同时提供后摄和麦克风")
                    converter = av.AudioResampler(format="flt", layout="mono", rate=16000)
                    for frame in media.decode():
                        if self.stop_event.is_set():
                            return
                        if frame.pts is None:
                            raise ValueError("手机帧缺少时间戳")
                        if self.origin is None:
                            self.origin = time.monotonic() - frame.time
                        if isinstance(frame, av.VideoFrame):
                            self._receive_video(frame)
                        else:
                            for pcm in converter.resample(frame):
                                self._receive_audio(pcm)
                    if not self.stop_event.is_set():
                        raise EOFError("手机媒体流结束")
        except (EOFError, av.FFmpegError, OSError, RuntimeError, ValueError, queue.Full) as error:
            if not self.stop_event.is_set():
                self.disconnected = isinstance(error, (EOFError, av.FFmpegError, OSError))
                self.error = ("手机 USB 音视频流中断，请检查连接与授权" if self.disconnected
                              else f"手机采集失败：{type(error).__name__} {error}")
        finally:
            self.camera_ready.set()

    def _receive_video(self, frame):
        """从 15fps 后摄按所选预览帧率抽样，并保留每帧的采集时间。"""
        stamp = self.origin + frame.time
        if self.next_video_time is not None and stamp < self.next_video_time - .004:
            return
        period = 1 / self.fps
        schedule = self.next_video_time
        if schedule is None or stamp - schedule >= period:
            schedule = stamp
        self.next_video_time = schedule + period
        jpeg = self.publish_frame(frame.to_ndarray(format="bgr24"))
        if jpeg is None:
            raise RuntimeError(self.error)
        with self.history_lock:
            self.history.append((stamp, jpeg))

    def _receive_audio(self, pcm):
        """将手机 PCM 分给 VAD，并让每秒上行音频携带同时段的画面。"""
        samples = pcm.to_ndarray().reshape(-1)
        end = self.origin + pcm.time + len(samples) / 16000
        self.mic_rms_current = float(np.sqrt(np.mean(samples * samples)))
        self.mic_rms_max = max(self.mic_rms_max, self.mic_rms_current)
        samples = np.clip(samples * self.mic_gain, -1, 1)
        if self.audio_tap is not None:
            overlap = time.monotonic() < self.playback_active_until or len(self.pending_output) or not self.playback.empty()
            self.audio_tap(samples, bool(overlap), ended_at=end)
        self.pending_audio = np.concatenate((self.pending_audio, samples))
        while len(self.pending_audio) >= 16000:
            middle = end - len(self.pending_audio) / 16000 + .5
            self.audio.put_nowait((self.pending_audio[:16000].copy(), self.frame_at(middle)))
            self.audio_queue_max = max(self.audio_queue_max, self.audio.qsize())
            self.pending_audio = self.pending_audio[16000:]

    def finish_input(self):
        """先停本会话的桥接进程以唤醒管道读取，保留 Mac 播放流收尾。"""
        self.stop_event.set()
        process = self.process
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)

    def stop(self):
        """完整回收本次桥接及解码线程，不接管公用 ADB 服务。"""
        self.finish_input()
        cleaned = super().stop()
        if self.work is not None:
            self.work.cleanup()
        return cleaned
