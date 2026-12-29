"""用内存 H.264 + Opus 混流做本机与云端入口的逐帧回归，不打开手机、相机、声卡或网络。"""

import hashlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest


def mixed_stream(seconds, *, audio_only=False):
    """生成 15 fps、640×480 测试帧和 20 ms 一块的确定性脉冲。非零起始时刻能检测误用到达时间。"""
    import av

    stream = io.BytesIO()
    with av.open(stream, mode="w", format="matroska") as mux:
        if not audio_only:
            video = mux.add_stream("libx264", rate=15)
            video.width, video.height, video.pix_fmt = 640, 480, "yuv420p"
            video.options = {"preset": "ultrafast", "tune": "zerolatency", "threads": "1"}
        audio = mux.add_stream("libopus", rate=48000)
        audio.layout = "mono"
        n = 0
        for block in range(50 * seconds):
            if not audio_only and n * 50 <= block * 15:
                image = np.full((480, 640, 3), (n % 131, 32, 109), dtype=np.uint8)
                image[130:300, n % 500:n % 500 + 60] = (231, 215, 67)
                frame = av.VideoFrame.from_ndarray(image, format="bgr24")
                frame.pts = 30 + n
                mux.mux(video.encode(frame))
                n += 1
            samples = np.zeros((1, 960), dtype="float32")
            samples[0, block % 882] = .2
            pcm = av.AudioFrame.from_ndarray(samples, format="flt", layout="mono")
            pcm.sample_rate, pcm.pts = 48000, 96000 + block * 960
            mux.mux(audio.encode(pcm))
        if not audio_only:
            mux.mux(video.encode(None))
        mux.mux(audio.encode(None))
    return stream.getvalue()


def fingerprint(stamp, array):
    """对照时保留每个原始时间戳、元素数与整帧摘要，不只比较时长或帧数。"""
    return [stamp, array.size, hashlib.sha256(array.tobytes()).hexdigest()]


def reference(stream):
    """在没有 OpenCV 的隔离解释器内重放原有等价解复用和重采样路径。"""
    import av

    result = []
    with av.open(stream, format="matroska", options={"analyzeduration": "100000", "probesize": "65536"}) as media:
        resampler = av.AudioResampler(format="flt", layout="mono", rate=16000)
        for frame in media.decode():
            if isinstance(frame, av.VideoFrame):
                result.append(fingerprint(frame.time, frame.to_ndarray(format="bgr24")))
            else:
                result.extend(fingerprint(pcm.time, pcm.to_ndarray()) for pcm in resampler.resample(frame))
    return result


if __name__ == "__main__":
    if sys.argv[1] == "reference":
        json.dump(reference(sys.stdin.buffer.raw), sys.stdout)
    else:
        sys.stdout.buffer.write(mixed_stream(int(sys.argv[2]), audio_only=sys.argv[1] == "audio"))
    raise SystemExit


from src.omni import phone_decoder, phone_media
from src.omni.phone_media import PhoneDevices


def isolated(*args, data=b""):
    """生成器和旧算法对照均独立运行，不能让测试进程本身引入两套 libavdevice。"""
    result = subprocess.run([sys.executable, "-I", "-B", __file__, *args], input=data, capture_output=True,
                            check=True, timeout=15)
    assert b"is implemented in both" not in result.stderr
    return result.stdout


def launch(phone, payload, *, hold=False):
    """用短命子进程代替 scrcpy。保留真实的管道、输入关闭顺序以及解码线程启动逻辑。"""
    reader, writer = os.pipe()
    command = ("import sys,time; sys.stdout.buffer.write(sys.stdin.buffer.read()); "
               "sys.stdout.buffer.flush(); time.sleep(60 if sys.argv[1]=='hold' else 0)")
    phone.process = subprocess.Popen([sys.executable, "-I", "-B", "-c", command, "hold" if hold else "close"],
                                     stdin=subprocess.PIPE, stdout=writer)
    worker = threading.Thread(target=phone._decode, args=(reader, writer))
    phone.threads = [worker]
    worker.start()
    with phone.process.stdin:
        phone.process.stdin.write(payload)
    return worker


def test_imports_and_decoder_probe_have_no_ffmpeg_conflict():
    """构造 USB 会话就能复现原冲突。两端都检查实际进程及标准错误，保留诊断。"""
    script = ("from src.omni.gateway_client import GatewayClient; import sys; "
              "GatewayClient(phone_usb=True, transcription_enabled=True); "
              "assert 'cv2' in sys.modules and 'av' not in sys.modules")
    root = Path(__file__).resolve().parents[1]
    for args in (["-B", "-c", script], ["-I", "-B", phone_decoder.__file__, "--check"]):
        probe = subprocess.run([sys.executable, *args], capture_output=True, timeout=10, cwd=root, check=True)
        assert b"AVFFrameReceiver" not in probe.stderr and b"AVFAudioReceiver" not in probe.stderr
    assert probe.stdout.split() == [b"h264", b"opus"]


@pytest.mark.parametrize("streaming", [False, True])
def test_media_time_pixels_pcm_and_audio_tap_are_unchanged(streaming):
    """在两路生产设备中验证每一帧、整秒和 100 ms 包、VAD 旁路及尾采样时间保持一致。"""
    stream = isolated("mixed", "4")
    expected = json.loads(isolated("reference", data=stream))
    phone = PhoneDevices(input_device=None, output_device=None, camera=0, streaming=streaming)
    video, audio = phone._receive_video, phone._receive_audio
    records, taps = [], []

    def receive_video(at, image):
        """在原生选帧和编码之前确认精确的 BGR 字节。"""
        records.append(fingerprint(at, image))
        video(at, image)

    def receive_audio(at, samples):
        """在用户增益和录音支路之前确认精确的单声道浮点值。"""
        records.append(fingerprint(at, samples))
        audio(at, samples)

    phone._receive_video, phone._receive_audio = receive_video, receive_audio
    phone.audio_tap = lambda samples, overlap, ended_at: taps.append((ended_at, samples))
    start = time.monotonic()
    try:
        worker = launch(phone, stream)
        worker.join(8)
        assert not worker.is_alive() and phone.disconnected and phone.decoder.returncode == 0
        assert expected == records and len([row for row in records if row[1] == 640 * 480 * 3]) == 60
        assert start <= phone.origin + records[0][0] <= time.monotonic()
        audio_rows = [row for row in records if row[1] <= 16000]
        assert len(taps) == len(audio_rows)
        for (end, block), (at, count, digest) in zip(taps, audio_rows):
            assert end == phone.origin + at + count / 16000
            assert hashlib.sha256(block.tobytes()).hexdigest() == digest
        samples = np.concatenate([block for _, block in taps])
        batch = 1600 if streaming else 16000
        assert phone.audio.qsize() == len(samples) // batch
        for offset in range(0, len(samples) - batch + 1, batch):
            block, context = phone.audio.get_nowait()
            np.testing.assert_array_equal(block, samples[offset:offset + batch])
            assert context > phone.origin if streaming else context.startswith(b"\xff\xd8")
        assert phone.captured_frames == 20
    finally:
        assert phone.stop()
    assert phone.decoder.stdout.closed and phone.process.poll() is not None


@pytest.mark.parametrize("payload", [b"", b"invalid stream", None])
def test_early_exit_invalid_stream_and_missing_video_are_reaped(payload):
    """区分传输失败和缺一路媒体。启动未收到有效数据时也必须唤醒等待线程。"""
    phone = PhoneDevices(input_device=None, output_device=None, camera=0)
    try:
        worker = launch(phone, isolated("audio", "1") if payload is None else payload)
        worker.join(5)
        assert not worker.is_alive() and phone.camera_ready.is_set() and phone.error
        assert phone.disconnected == (payload is not None)
        assert not phone.captured_frames and phone.audio.empty()
    finally:
        assert phone.stop()
    assert phone.decoder.poll() is not None and phone.process.poll() is not None


@pytest.mark.parametrize("started", [False, True])
def test_stop_unblocks_startup_and_midstream_reads(started):
    """模拟 USB 服务卡住；首次无输入和中途无新输入都必须按时收尾并能重连。"""
    data = isolated("mixed", "2") if started else b""
    for _ in range(2):
        phone = PhoneDevices(input_device=None, output_device=None, camera=0)
        try:
            worker = launch(phone, data, hold=True)
            if started:
                assert phone.camera_ready.wait(5) and phone.captured_frames
            else:
                deadline = time.monotonic() + 3
                while phone.decoder is None and time.monotonic() < deadline:
                    time.sleep(.005)
            assert worker.is_alive() and phone.decoder.poll() is None
        finally:
            assert phone.stop()
        assert not phone.error and not worker.is_alive()
        assert phone.decoder.poll() is not None and phone.process.poll() is not None


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="USB 入口使用 macOS 的私有命名管道")
@pytest.mark.parametrize("cancel", [False, True])
def test_private_fifo_is_live_and_reclaimed(tmp_path, monkeypatch, cancel):
    """以合成混流替换手机输入。实际验证独占 FIFO、提前关闭、完整断流及不创建录制文件。"""
    data = isolated("mixed", "2")
    for name in ("scrcpy", "scrcpy-server", "adb"):
        (tmp_path / name).touch()
    paths = []

    def run(args, **kwargs):
        """只允许模拟 USB 状态查询，不访问 ADB 服务。"""
        assert args == [tmp_path / "adb", "-d", "get-state"]
        return SimpleNamespace(returncode=0, stdout=b"device")

    def spawn(args, **kwargs):
        """保留真实解码器，模拟桥接向指定命名管道写入，然后保持连接等待断流。"""
        if args[0] == sys.executable:
            assert args[1:] == ["-I", "-B", phone_decoder.__file__]
            return subprocess.Popen(args, **kwargs)
        assert args[0] == tmp_path / "scrcpy" and "--record-format=mkv" in args
        pipe = Path(next(value.split("=", 1)[1] for value in args[1:] if value.startswith("--record=")))
        assert stat.S_ISFIFO(pipe.stat().st_mode) and not pipe.stat().st_mode & 0o077
        paths.append(pipe)
        script = ("import sys; out=open(sys.argv[1],'wb'); out.write(sys.stdin.buffer.read(int(sys.argv[2]))); "
                  "out.flush(); sys.stdin.buffer.read(1); out.close()")
        return subprocess.Popen([sys.executable, "-I", "-B", "-c", script, str(pipe), str(len(data))],
                                stdin=subprocess.PIPE)

    monkeypatch.setattr(phone_media, "BRIDGE", tmp_path)
    monkeypatch.setattr(phone_media, "subprocess", SimpleNamespace(
        run=run, Popen=spawn, TimeoutExpired=subprocess.TimeoutExpired, PIPE=subprocess.PIPE, DEVNULL=subprocess.DEVNULL))
    phone = PhoneDevices(input_device=None, output_device=None, camera=0)
    monkeypatch.setattr(phone, "open_speaker", lambda: None)
    try:
        phone.start()
        phone.process.stdin.write(data)
        phone.process.stdin.flush()
        assert phone.camera_ready.wait(5) and phone.captured_frames > 0
        assert not phone.error and phone.decoder.poll() is None
        assert list(paths[0].parent.iterdir()) == paths
        if not cancel:
            phone.process.stdin.close()
            phone.threads[0].join(timeout=5)
            assert phone.disconnected and phone.captured_frames == 10
    finally:
        assert phone.stop()
        phone.process.stdin.close()
    assert not paths[0].parent.exists()
    assert phone.process.poll() is not None and phone.decoder.poll() is not None and phone.decoder.stdout.closed


@pytest.mark.parametrize("body,error", [
    (b"x", EOFError),
    (phone_decoder.HEADER.pack(b"V", 1., 0., 480, 640) + b"x", EOFError),
    (phone_decoder.HEADER.pack(b"A", 1., 0., 1, 0xFFFFFFFF), ValueError),
    (phone_decoder.HEADER.pack(b"V", 1., 0., 0xFFFFFFFF, 640), ValueError),
    (phone_decoder.HEADER.pack(b"X", 1., 0., 1, 2), ValueError),
    (phone_decoder.HEADER.pack(b"A", 1., float("nan"), 1, 2), ValueError),
    (phone_decoder.HEADER.pack(b"A", 1., 0., 1, 1) + bytes(4) +
     phone_decoder.HEADER.pack(b"A", 2., .02, 1, 1), ValueError),
])
def test_invalid_packet_is_rejected_before_publication(body, error):
    """拒绝截断、超大尺寸、未知记录和同一会话中骤变的时钟。"""
    with pytest.raises(error):
        list(phone_decoder.frames(io.BytesIO(body)))
