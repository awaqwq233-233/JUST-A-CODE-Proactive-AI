"""手机解码子进程。标准输入只接授权的 MKV 管道，标准输出只含时钟、BGR 像素和单声道 PCM。"""

import math
import struct
import sys
import time

import numpy as np


# 两个时间值按 Python 双精度原样传递。形状决定载荷长度，不接受 pickle 或外部文件名。
HEADER = struct.Struct("<cddII")
NO_STREAM = 10
NO_TIME = 11


def _length(kind, rows, columns):
    """限制一条记录的最大尺寸，兼容手机横竖帧和重采样器首尾的非整块输出。"""
    if kind == b"V" and 0 < rows <= 4096 and 0 < columns <= 4096 and rows * columns <= 4096 * 2160:
        return rows * columns * 3
    if kind == b"A" and rows == 1 and 0 < columns <= 16000:
        return columns * 4
    raise ValueError("手机解码记录类型或尺寸不合法")


def frames(stream):
    """主进程只从有缓冲的管道读取完整记录。残缺样本、无效时间或意外换钟不能进入 VAD。"""
    origin = None
    while raw := stream.read(HEADER.size):
        if len(raw) != HEADER.size:
            raise EOFError("手机解码记录头中断")
        kind, start, at, rows, columns = HEADER.unpack(raw)
        if not math.isfinite(start) or not math.isfinite(at) or (origin is not None and start != origin):
            raise ValueError("手机媒体时钟不合法")
        origin = start
        length = _length(kind, rows, columns)
        body = stream.read(length)
        if len(body) != length:
            raise EOFError("手机解码记录中断")
        if kind == b"V":
            array = np.frombuffer(body, np.uint8).reshape(rows, columns, 3)
        else:
            array = np.frombuffer(body, "<f4")
        yield origin, at, array


def _send(outgoing, origin, frame, video):
    """发送原始像素或浮点样本，逐记录推送，避免短音频被输出缓冲攒住。"""
    if video:
        kind = b"V"
        data = np.ascontiguousarray(frame.to_ndarray(format="bgr24"))
    else:
        kind = b"A"
        data = np.ascontiguousarray(frame.to_ndarray(), dtype="<f4")
    rows, columns = data.shape[:2]
    if data.nbytes != _length(kind, rows, columns):
        raise ValueError("手机解码载荷不符")
    outgoing.write(HEADER.pack(kind, origin, frame.time, rows, columns))
    outgoing.write(memoryview(data).cast("B"))
    outgoing.flush()


def main():
    """仅在独立解释器引入 PyAV。首个已解码帧确定单调时钟原点，管道延迟不改变音画对应关系。"""
    import av

    if sys.argv[1:] == ["--check"]:
        if "cv2" in sys.modules:
            raise RuntimeError("手机解码进程意外加载了 OpenCV")
        print(av.Codec("h264", "r").name, av.Codec("opus", "r").name)
        return 0
    if sys.argv[1:]:
        raise SystemExit("手机解码器仅支持 --check 或从标准输入接收数据。")
    # 原始管道允许短读。用缓冲式标准输入读满整个探测块会延误低码率画面的首帧。
    try:
        with av.open(sys.stdin.buffer.raw, format="matroska",
                     options={"analyzeduration": "100000", "probesize": "65536"}) as media:
            if not media.streams.video or not media.streams.audio:
                return NO_STREAM
            converter = av.AudioResampler(format="flt", layout="mono", rate=16000)
            origin = None
            for frame in media.decode():
                if frame.pts is None:
                    return NO_TIME
                if origin is None:
                    origin = time.monotonic() - frame.time
                if isinstance(frame, av.VideoFrame):
                    _send(sys.stdout.buffer, origin, frame, True)
                else:
                    for pcm in converter.resample(frame):
                        _send(sys.stdout.buffer, origin, pcm, False)
    except (EOFError, av.FFmpegError, OSError) as error:
        print(f"手机 MKV 解码中断（{type(error).__name__}）", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
