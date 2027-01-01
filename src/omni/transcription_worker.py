"""CPU 子进程运行 Whisper 和可选手机短句识别。PCM 与转写经内存管道传递。"""

import hashlib
import json
import base64
import queue
import subprocess
import sys
import os
from pathlib import Path
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODEL_DIR = Path.home() / ".cache/jac/models/whisper-small"
TRANSCRIPTION_VOCABULARY = "查询 电池 电量 CPU 内存 Python GitHub Lightroom Classic Safari Word DOCX Excel 文档 停"
PHONE_VOCABULARY = "物品 牌子 品牌 型号 配色 全景 眼前 颜色 手机 鼠标 停"
PHONE_PLAYBACK_VOCABULARY = "继续 播报 暂停 停止"
PHONE_NUMBER_VOCABULARY = "数学 算术 加减乘除 等于几 多少 继续 停止 数数 从 数到"
PHONE_PRODUCT_VOCABULARY = "这是什么 型号 品牌 机型 手柄 手机 什么 哪个"
PHONE_DEVICE_VOCABULARY = "本机 电脑 计算机 笔记本 电量 电池 内存 磁盘 CPU 占用率 处理器 系统版本 报告 本季度"
PHONE_QUERY_VOCABULARY = PHONE_DEVICE_VOCABULARY + " 查一下 读取 查看 插一下 拔一下"
PHONE_CONTROL_VOCABULARY = "继续 暂停 停止 数数 继续数 接着数到 不用继续了 不用了 不要 不行 可以 好的"


class StableMelProduct:
    """等价的 NumPy mel 矩阵乘法，避免本机 Accelerate 浮点状态误报。"""

    def __init__(self, matrix):
        """保留官方 mel 滤波矩阵，不更改模型或前处理参数。"""
        self.matrix = matrix

    def __matmul__(self, values):
        """用确定求和核计算，并拒绝任何非有限输入/输出。"""
        import numpy as np
        if not np.isfinite(values).all():
            raise ValueError("Whisper 特征输入非有限")
        result = np.einsum("ij,jk->ik", self.matrix, values, optimize=False)
        if not np.isfinite(result).all():
            raise ValueError("Whisper mel 特征非有限")
        return result


def verify_resources(model_dir):
    """禁止仓库内模型，逐文件验证固定资源，不在运行时下载。"""
    directory = Path(model_dir).expanduser().resolve()
    if directory.is_relative_to(ROOT):
        raise ValueError("Whisper 模型目录必须在仓库外")
    lock = json.loads((ROOT / "transcription.lock.json").read_text(encoding="utf-8"))
    for name, expected in lock["files"].items():
        path = directory / name
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != expected:
            raise ValueError(f"Whisper 资源哈希不符：{name}")
    return directory


def decode_segments(model, samples, *, mobile=False, playback_review=False, number_review=False,
                    product_review=False, control_review=False, device_review=False, query_review=False):
    """复听只切换到相互竞争的固定词表，不注入目标型号或沿用首轮文字。"""
    words = PHONE_VOCABULARY if mobile else TRANSCRIPTION_VOCABULARY
    reviews = [vocabulary for enabled, vocabulary in (
        (playback_review, PHONE_PLAYBACK_VOCABULARY), (number_review, PHONE_NUMBER_VOCABULARY),
        (product_review, PHONE_PRODUCT_VOCABULARY), (control_review, PHONE_CONTROL_VOCABULARY),
        (device_review, PHONE_DEVICE_VOCABULARY),
        (query_review, PHONE_QUERY_VOCABULARY),
    ) if enabled]
    if reviews:
        if not mobile:
            raise ValueError("复听词表仅限手机转写")
        if len(reviews) != 1:
            raise ValueError("每次复听只能选择一种词表")
        words = reviews[0]
    segments, _ = model.transcribe(samples, language="zh", beam_size=2 if mobile else 5,
        temperature=0, condition_on_previous_text=False, vad_filter=False,
        hotwords=words)
    return [{"text": s.text, "avg_logprob": s.avg_logprob,
             "no_speech_prob": s.no_speech_prob, "compression_ratio": s.compression_ratio}
            for s in segments]


def worker_threads(mobile):
    """手机端按可见逻辑核数分档，桌面和核数不足或未知的设备沿用原预算。"""
    runtime = json.loads((ROOT / "transcription.lock.json").read_text(encoding="utf-8"))["runtime"]
    cores = (os.cpu_count() or 0) if mobile else 0
    return max((tier["threads"] for tier in runtime["mobile_thread_tiers"] if cores >= tier["min_cpus"]),
               default=runtime["cpu_threads"])


def _read_question(short, samples):
    """只回传完整高置信度 CTC 观测。不能用词表或首遍候选补字，更不能凭它发起查询。"""
    if not short:
        return ""
    try:
        text, scores = short.readback(samples)
        if (type(text) is str and 9 <= len(text) == len(scores) <= 32 and text.startswith("查一下")
                and all(.85 <= score <= 1. for score in scores) and scores[0] >= .97
                and sum(scores) >= .94 * len(scores)):
            return text
    except Exception:
        # 旁路不可用不影响常规转写。禁止退回单路猜测。
        pass
    return ""


def worker_main(directory, *, mobile=False):
    """独立解释器只加载 CPU 模型，JSON 管道不引入 Qt、OpenCV 或共享信号量。"""
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    try:
        threads = worker_threads(mobile)
        os.environ["OMP_NUM_THREADS"] = str(threads)
        os.environ["VECLIB_MAXIMUM_THREADS"] = str(threads)
        import numpy as np
        from faster_whisper import WhisperModel
        model = WhisperModel(str(directory), device="cpu", compute_type="int8",
                             cpu_threads=threads, num_workers=1, local_files_only=True)
        model.feature_extractor.mel_filters = StableMelProduct(model.feature_extractor.mel_filters)
        short = None
        if mobile:
            sys.path.insert(0, str(ROOT))
            try:
                from src.omni.phone_short import ShortSpeech
                short = ShortSpeech()
            except Exception:
                # 可选资源缺失、摘要不符或 CPU 运行库不兼容时，仍可用原 Whisper。
                short = None
        print(json.dumps({"ready": True, "isolated": "cv2" not in sys.modules and "torch" not in sys.modules,
                          "phone_short": short is not None}), flush=True)
        while True:
            line = sys.stdin.buffer.readline(1100000)
            if not line:
                return
            request = json.loads(line)
            raw = base64.b64decode(request["audio"], validate=True)
            samples = np.frombuffer(raw, dtype="<f4")
            if not 4800 <= len(samples) <= 192000 or not np.isfinite(samples).all():
                raise ValueError("Whisper input")
            hint = ""
            if short and request.get("phone_turn") is True:
                try:
                    text, hint = short.turn(samples, controls=request.get("controls") is True)
                except Exception:
                    short, text = None, ""
                if text:
                    print(json.dumps({"phone_short": text}, ensure_ascii=False), flush=True)
                    continue
            query = mobile and request.get("query_review") is True
            independent = _read_question(short, samples) if query else ""
            if query and not independent:
                print(json.dumps({"segments": []}), flush=True)
                continue
            result = decode_segments(model, samples, mobile=mobile,
                                     playback_review=request.get("playback_review") is True,
                                     number_review=request.get("number_review") is True,
                                     product_review=request.get("product_review") is True,
                                     control_review=request.get("control_review") is True,
                                     device_review=request.get("device_review") is True,
                                     query_review=query)
            if hint and len(result) == 1:
                result[0]["phone_hint"] = hint
            reply = {"segments": result}
            if independent:
                reply["question"] = independent
            print(json.dumps(reply, ensure_ascii=False), flush=True)
    except Exception as error:
        print(json.dumps({"error": type(error).__name__}), flush=True)


class WhisperProcess:
    """拥有单一 Whisper 子进程，停止时可回收在途原生 CPU 推理。"""

    def __init__(self, model_dir):
        """记录资源路径；创建对象不加载模型、联网或访问设备。"""
        self.model_dir = model_dir
        self.mobile = False
        self.phone_short = False
        self.process = self.reader = None
        self.responses = queue.Queue(maxsize=2)
        self.stopped = threading.Event()
        self._stop_lock = threading.Lock()

    def start(self):
        """在后台完成哈希预检和子进程就绪等待，设备启动前调用。"""
        directory = verify_resources(self.model_dir)
        with self._stop_lock:
            if self.stopped.is_set():
                raise RuntimeError("Whisper 启动已取消")
            self.process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()),
                "--phone-worker" if self.mobile else "--worker", str(directory)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, cwd=ROOT, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
            self.reader = threading.Thread(target=self._read_output, name="jac-whisper-pipe", daemon=True)
            self.reader.start()
        try:
            result = self._receive(45)
            self.phone_short = result.pop("phone_short", False) is True and self.mobile
            if result != {"ready": True, "isolated": True}:
                raise RuntimeError("Whisper CPU 子进程初始化失败")
        except BaseException:
            self.stop()
            raise

    def _read_output(self):
        """专用读线程跨平台读取子进程，始终有界且不输出转写正文。"""
        try:
            while True:
                line = self.process.stdout.readline(16384)
                if not line:
                    return
                result = json.loads(line)
                self.responses.put_nowait(result)
        except (OSError, ValueError, queue.Full):
            self.stopped.set()

    def _receive(self, timeout):
        """限时等待响应，停止/进程异常立即退出。"""
        deadline = time.monotonic() + timeout
        while not self.stopped.is_set():
            try:
                result = self.responses.get(timeout=.1)
                if not isinstance(result, dict) or "error" in result:
                    raise RuntimeError("Whisper CPU 转写失败")
                return result
            except queue.Empty:
                pass
            if time.monotonic() >= deadline:
                raise TimeoutError("Whisper CPU 转写超时")
            if self.process.poll() is not None:
                raise RuntimeError("Whisper CPU 子进程已退出")
        raise RuntimeError("Whisper CPU 转写已停止")

    def _decode(self, samples, **options):
        """一次只传一段有界完整语音和布尔模式标志，词表由子进程固定。"""
        if self.stopped.is_set():
            raise RuntimeError("Whisper 已停止")
        import numpy as np
        raw = np.asarray(samples, dtype="<f4").tobytes()
        if not 19200 <= len(raw) <= 768000:
            raise ValueError("Whisper 输入须为有界完整句")
        if not self.mobile and any(options.values()):
            raise ValueError("短句与复核仅限手机转写")
        request = {"audio": base64.b64encode(raw).decode("ascii"), **options}
        self.process.stdin.write((json.dumps(request) + "\n").encode("ascii"))
        self.process.stdin.flush()
        return self._receive(30)

    def transcribe(self, samples, *, playback_review=False, number_review=False, product_review=False,
                   control_review=False, device_review=False):
        """普通转写及停词复核始终使用 Whisper 原始质量指标。"""
        return self._decode(samples, playback_review=playback_review, number_review=number_review,
                            product_review=product_review, control_review=control_review,
                            device_review=device_review)["segments"]

    def phone_turn(self, samples, *, controls):
        """手机优先返回通过双端语法检查的短句，其他内容保留独立 Whisper 质量回执。"""
        from .phone_short import allowed_short
        result = self._decode(samples, phone_turn=True, controls=bool(controls))
        text = result.get("phone_short")
        if text and allowed_short(text, controls):
            return text, []
        return None, result.get("segments", [])

    def check_question(self, samples):
        """对原声用两种解码器复听，候选值与用途留在父进程。"""
        if not self.mobile or not self.phone_short:
            return "", []
        result = self._decode(samples, query_review=True)
        return result.get("question", ""), result.get("segments", [])

    def stop(self):
        """只回收自己拥有的子进程，不等待原生推理自然结束。"""
        with self._stop_lock:
            self.stopped.set()
            process = self.process
            if process is not None:
                if process.poll() is None:
                    process.terminate()
                try:
                    process.wait(3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(2)

    def request_stop(self):
        """仅设置取消标志，供跨线程启动取消使用，不阻塞音频/Qt。"""
        self.stopped.set()

    def close(self):
        """转写线程结束后释放管道，确认独立读取线程也已退出。"""
        if self.reader is not None:
            self.reader.join(2)
            if self.reader.is_alive():
                raise RuntimeError("Whisper 管道读取线程未退出")
        if self.process is not None:
            self.process.stdin.close()
            self.process.stdout.close()
            self.process = None


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] in {"--worker", "--phone-worker"}:
        worker_main(sys.argv[2], mobile=sys.argv[1] == "--phone-worker")
    else:
        raise SystemExit("仅供固定 CPU 子进程使用")
