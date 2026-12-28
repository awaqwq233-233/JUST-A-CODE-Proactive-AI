"""用单条 USB scrcpy 流为 Gateway 提供同一时钟上的手机后摄和麦克风。"""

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
import cv2
import numpy as np

from .media import LiveDevices
from .phone_vision import OpeningFrames

ROOT = Path(__file__).resolve().parents[2]
BRIDGE = ROOT / ".cache/phone" / json.loads((ROOT / "phone.lock.json").read_text(encoding="utf-8"))["bundle"]


class PhoneDevices(LiveDevices):
    """单个解码线程拥有媒体时钟；播放沿用 Mac 设备，现场媒体只保存在内存。"""

    def __init__(self, **kwargs):
        """为一次会话准备短时画面历史及一秒音频缓冲。"""
        super().__init__(**kwargs)
        self.process = None
        self.work = None
        self.origin = None
        self.next_video_time = None
        self.disconnected = False
        limit = None
        if self.streaming:
            from .bailian_protocol import MAX_IMAGE_BYTES
            limit = MAX_IMAGE_BYTES
        self.openings = OpeningFrames(limit, track_view=self.streaming)
        self._preview_photo = None
        self.onset_frames = self.onset_sharper_frames = 0
        self.onset_max_age_ms = 0.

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
        except (EOFError, av.FFmpegError, cv2.error, OSError, RuntimeError, ValueError, queue.Full) as error:
            if not self.stop_event.is_set():
                self.disconnected = isinstance(error, (EOFError, av.FFmpegError, OSError))
                self.error = ("手机 USB 音视频流中断，请检查连接与授权" if self.disconnected
                              else f"手机采集失败：{type(error).__name__} {error}")
        finally:
            self.camera_ready.set()

    def _receive_video(self, frame):
        """在解码线程预选开口画面，预览和本地常规配帧仍按 5–10 fps 发布。"""
        stamp = self.origin + frame.time
        image = frame.to_ndarray(format="bgr24")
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
        self._preview_photo = (self._clock(), jpeg)

    def preview_photo(self):
        """只借用手机刚发布的预览帧，断流、停止或超过半秒的预览不能被按钮送去检索。"""
        sample = self._preview_photo
        if (sample and not self.disconnected and not self.error and not self.stop_event.is_set()
                and 0 <= self._clock() - sample[0] <= .5):
            return sample[1]
        return None

    def _receive_audio(self, pcm):
        """将手机 PCM 分给 VAD，并让每秒上行音频携带同时段的画面。"""
        samples = pcm.to_ndarray().reshape(-1)
        end = self.origin + pcm.time + len(samples) / 16000
        self.mic_rms_current = float(np.sqrt(np.mean(samples * samples)))
        self.mic_rms_max = max(self.mic_rms_max, self.mic_rms_current)
        samples = np.clip(samples * self.mic_gain, -1, 1)
        if self.audio_tap is not None:
            # 容器预读可能让按首帧推算的时间超前。已收到的声音最迟发生在当前时刻。
            # 只校正与 Mac 播放的重叠判断，VAD 分句和开口选帧仍用原始音画时钟。
            overlap = self.playing_at(min(end, self._clock()), len(samples) / 16000)
            self.audio_tap(samples, overlap, ended_at=end)
        self._publish_audio(samples, end)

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
