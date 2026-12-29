"""本地 Gateway 与百炼语音入口。终端须显式许可设备，使用百炼须额外同意云传输。"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import queue
import sys
import threading

import numpy as np

from src.utils.config import Config
from .gateway_client import GatewayClient, GatewayCallbacks, ROOT
from .bailian_client import BailianClient
from .bailian_config import BailianConfig
from .bailian_usage import cost_note
from .bailian_protocol import DEFAULT_VAD, VAD_MODES
from .dialogue import voice_event
from .media import request_camera_permission
from . import realtime_protocol as protocol


class ConsoleCallbacks(GatewayCallbacks):
    """显示连接状态和实时回复；统计报告不包含对话原文。"""

    def __init__(self, name="Gateway"):
        """显示当前所选语音服务，不记录密钥或地址。"""
        self.name = name

    def on_state(self, state, info=None):
        """显示设备暂停的重连阶段，防止用户误以为仍在采集。"""
        print(f"\n[{self.name}] {state}" + ("（采集暂停）" if state == "reconnecting" else ""), flush=True)

    def on_text_delta(self, text):
        """把模型回复显示在终端，不写入统计报告。"""
        print(text, end="", flush=True)

    def on_user_transcript(self, text):
        """只在当前终端显示用户原话，不写入运行统计。"""
        print(f"\n[bo s s] {text}", flush=True)

    def on_task_event(self, state, detail):
        """显示任务状态与实际文件，不模拟原生播报。"""
        value = detail.get("path") or detail.get("answer") or detail.get("code", "")
        source = "语音" if voice_event(state, detail) else "大脑"
        print(f"\n[{source}] {state}：{value}", flush=True)
        if detail.get('website'):
            for item in detail['website']['candidates']:
                print(f"  {item['id']}. {item['title']} · {item['url']}", flush=True)
            print('可说：打开第一个网站；60 秒内有效。', flush=True)


class ReplayDevices:
    """只发送指定的本地文件样本，接收音频但不播放，也不打开摄像头。"""

    def __init__(self, samples, jpeg=None, **kwargs):
        """建立纯内存文件源，接口与设备适配层一致。"""
        self.samples, self.jpeg = samples, jpeg
        self.index = 0
        self.audio = self
        self.camera_ready = threading.Event()
        self.camera_ready.set()
        self.playback = queue.Queue()
        self.pending_output = np.zeros(0, dtype="<f4")
        self.error = None
        self.played_samples = self.input_status_events = self.output_status_events = 0
        self.audio_queue_max = self.playback_queue_max = 0
        self.captured_frames = int(jpeg is not None)
        self.mic_rms_current = 0.0
        self.audio_tap = None
        self.tap_on_send = True

    def get(self, *args):
        """顺序回放文件并补尾部静音，固定一秒节拍由客户端管理。"""
        chunk = np.zeros(16000, dtype="<f4")
        start = self.index * 16000
        source = self.samples[start:start + 16000]
        chunk[:len(source)] = source
        self.index += 1
        return chunk

    def start(self):
        """文件源无需打开任何硬件。"""

    def finish_input(self):
        """文件源没有后台采集流。"""

    def stop(self):
        """文件源没有待回收的设备或线程。"""
        return True

    def latest_video(self):
        """返回已指定的静态 JPEG，不采集用户环境。"""
        return self.jpeg

    def latest_frame(self):
        """文件验证不提供真实摄像头预览。"""
        return None

    def enqueue_output(self, samples):
        """文件验证只校验原生音频，不冒充实际播放。"""

    def enqueue_task_output(self, samples, cancellation):
        """文件探针校验任务音频归属，不打开扬声器或冒充实际播放。"""


def _session_config(args, parser) -> Config:
    """只继承采集和连接偏好。显式参数优先，本次设备、云端、工具和检索授权均须重取。"""
    if args.phone_usb and (args.no_video or args.input_file or args.input_device is not None):
        parser.error("--phone-usb 使用手机后摄与麦克风，请移除冲突的输入选项")
    options = dict(
        omni_backend=args.backend, gateway_url=args.url,
        gateway_session_seconds=args.session_seconds, gateway_retry_limit=args.retry_limit,
        gateway_input_device=args.input_device, gateway_output_device=args.output_device,
        gateway_camera=args.camera, omni_fps=args.fps, omni_mic_gain=args.mic_gain,
        omni_ref_audio=args.voice.absolute() if args.voice else None,
        gateway_transcription_enabled=args.transcription,
        whisper_model_dir=args.whisper_model_dir, gateway_brain_url=args.brain_url,
    )
    overrides = {key: value for key, value in options.items() if value is not None}
    if args.phone_usb:
        overrides.update(gateway_input_device=None, omni_video_enabled=True)
    elif args.no_video:
        overrides["omni_video_enabled"] = False
    if args.input_file and args.transcription is None:
        overrides["gateway_transcription_enabled"] = False
    try:
        config = Config.load(overrides=overrides)
    except ValueError as error:
        parser.error(str(error))
    config.gateway_consent_devices = False
    config.gateway_phone_usb = args.phone_usb
    # 预制工具按项目根目录解析环境路径，显式路径则从启动命令所在目录解析。
    config.omni_ref_audio = str(ROOT / config.omni_ref_audio)
    if config.omni_backend not in ("gateway", "bailian"):
        parser.error("语音服务须为 gateway 或 bailian，请检查 OMNI_BACKEND 或指定 --backend")
    if not 5 <= config.gateway_session_seconds <= 240 or not 0 <= config.gateway_retry_limit <= 10:
        parser.error("会话须为 5–240 秒，重连次数须为 0–10")
    if config.omni_fps not in range(5, 11):
        parser.error("相机预览帧率须为 5–10")
    if not np.isfinite(config.omni_mic_gain) or not .1 <= config.omni_mic_gain <= 8:
        parser.error("麦克风增益须为 0.1–8")
    return config


def main(argv=None) -> int:
    """解析独立 Gateway 参数，保存无原始媒体的 M1 运行报告。"""
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--backend", choices=("gateway", "bailian"),
                        help="语音服务，默认本地 Gateway，百炼配置在 secrets/bailian.json")
    parser.add_argument("--bailian-vad", choices=VAD_MODES,
                        help=f"仅供百炼终端会话对照开口检测方式，默认 {DEFAULT_VAD}")
    parser.add_argument("--consent-devices", action="store_true", help="同意使用设备且已戴耳机")
    parser.add_argument("--consent-cloud", action="store_true",
                        help="同意百炼接收持续音频和开启视频时的开口帧。手机续播、算式、品牌和型号等短句可能另发给百炼合成并计费")
    parser.add_argument("--gui", action="store_true", help="打开工作台，点击启动语音才开启设备")
    parser.add_argument("--url")
    parser.add_argument("--input-device", type=int)
    parser.add_argument("--output-device", type=int)
    parser.add_argument("--phone-usb", action="store_true", help="使用 USB 手机后摄和麦克风，播放设备独立选择")
    parser.add_argument("--consent-vision-review", action="store_true",
                        help="本地手机语音可把同一提问帧交给本机已加载的 qwen3.5-9b 复核，不授予联网或工具权限")
    search = parser.add_mutually_exclusive_group()
    search.add_argument("--consent-web-search", action="store_true",
                        help="手机语音问型号或查同款时，允许向必应发送受限产品词取图并在 Mac 比对，不向必应上传照片或语音")
    search.add_argument("--consent-reverse-search", action="store_true",
                        help="手机语音问型号或查同款时，允许把开口帧中央区域发给百度识图，并向必应发送受限产品词核对")
    search.add_argument("--consent-image-search", action="store_true",
                        help="百炼手机语音问型号或查同款时，允许额外上传一张开口画面中央区域给百炼图搜图，可能计费")
    parser.add_argument("--camera", type=int)
    parser.add_argument("--no-video", action="store_true")
    parser.add_argument("--fps", type=int, choices=range(5, 11), help="相机预览帧率")
    parser.add_argument("--mic-gain", type=float)
    parser.add_argument("--retry-limit", type=int)
    parser.add_argument("--session-seconds", type=int)
    parser.add_argument("--sessions", type=int, help="限制会话数；默认持续运行，Ctrl+C 停止")
    parser.add_argument("--input-file", type=Path, help="文件验证，不打开真实设备，不播放")
    parser.add_argument("--image-file", type=Path)
    parser.add_argument("--voice", type=Path, help="本地参考音，未指定时沿用与预制语音相同的 OMNI_REF_AUDIO")
    parser.add_argument("--report", type=Path, help="本地运行统计文件，默认按语音服务区分")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--transcription", dest="transcription", action="store_true",
                       help="开启本地转写。手机用于视觉问答和连续接话，桌面可用受限电脑任务，文件验证需显式开启")
    group.add_argument("--no-transcription", dest="transcription", action="store_false",
                       help="关闭本地转写，停用本地手机追问判断、标识核对和网页搜索")
    parser.set_defaults(transcription=None)
    parser.add_argument("--whisper-model-dir", type=Path)
    parser.add_argument("--brain-url")
    parser.add_argument('--no-memory', action='store_true', help='关闭本次CLI长期记忆；文件回放默认不写记忆')
    parser.add_argument('--memory-dir', type=Path, help='显式隔离记忆目录；文件回放仅指定此项才接入记忆')
    args = parser.parse_args(argv)
    config = _session_config(args, parser)
    cloud = config.omni_backend == "bailian"
    if args.consent_vision_review:
        if args.gui or cloud or not args.phone_usb or not args.consent_devices or args.transcription is not True:
            parser.error("本机 9B 复核仅限 Gateway 终端会话，请明确指定 --phone-usb --consent-devices --transcription")
        config.gateway_consent_devices = config.phone_vision_review = True
        try:
            config.validate_phone_vision_review()
        except ValueError as error:
            parser.error(str(error))
    if (args.consent_web_search or args.consent_reverse_search) and (
            args.gui or not args.phone_usb or (not cloud and args.transcription is not True)):
        parser.error("网页查型号仅限 --phone-usb 终端会话，本地还需指定 --transcription")
    if args.consent_image_search and (not cloud or args.gui or not args.phone_usb):
        parser.error("--consent-image-search 仅限 --backend bailian --phone-usb 终端会话，"
                     "本地请用 --phone-usb --transcription --consent-web-search")
    if cloud and (args.input_file or args.image_file or args.memory_dir or args.transcription is not None):
        parser.error("百炼使用实时设备与云端转写，不支持文件回放、本地转写开关或记忆目录")
    if args.consent_cloud and not cloud:
        parser.error("--consent-cloud 仅用于 --backend bailian")
    if args.bailian_vad and (not cloud or args.gui):
        parser.error("--bailian-vad 仅用于 --backend bailian 的终端会话")
    args.report = args.report or ROOT / f"output/m1/{config.omni_backend}.json"
    if sys.version_info[:2] != (3, 11):
        parser.error("方案 B Gateway 入口必须使用 Python 3.11")
    if args.gui:
        if args.input_file or args.image_file:
            parser.error("GUI 模式不接受文件回放参数")
        from gui import run_gui
        run_gui(config)
        return 0
    if args.sessions is not None and args.sessions <= 0:
        parser.error("会话数必须大于零")
    if args.input_file is None and not args.consent_devices:
        parser.error("真实设备运行须明确 --consent-devices 并戴好耳机")
    if args.image_file and args.input_file is None:
        parser.error("--image-file 仅用于文件验证")
    if cloud:
        if not args.consent_cloud:
            parser.error("百炼会发送实时音画并可能计费，须明确 --consent-cloud")
        try:
            settings = BailianConfig.load()
            settings.validate()
        except ValueError as error:
            parser.error(str(error))
    kwargs = {}
    if args.input_file:
        samples = np.concatenate((np.zeros(4 * 16000, dtype="<f4"), protocol.load_audio(args.input_file)))
        if len(samples) > config.gateway_session_seconds * 16000:
            parser.error("会话时长不足以包含 4 秒启动保护与完整输入文件")
        jpeg = args.image_file.read_bytes() if args.image_file else None

        def replay_factory(**options):
            """每个文件会话使用指定的测试文件，避免意外访问设备。"""
            return ReplayDevices(samples, jpeg, **options)

        kwargs["device_factory"] = replay_factory
        video_enabled = jpeg is not None
    else:
        video_enabled = config.omni_video_enabled
        if video_enabled and not args.phone_usb:
            request_camera_permission(config.gateway_camera)
    name = "百炼" if cloud else "Gateway"
    kwargs.update(callbacks=ConsoleCallbacks(name), phone_usb=args.phone_usb, consent_devices=True,
                  consent_reverse_search=args.consent_reverse_search,
                  input_device=config.gateway_input_device, output_device=config.gateway_output_device,
                  camera=config.gateway_camera, video_enabled=video_enabled, session_seconds=config.gateway_session_seconds,
                  video_fps=config.omni_fps, mic_gain=config.omni_mic_gain, retry_limit=config.gateway_retry_limit)
    if cloud:
        client = BailianClient(settings=settings, consent_cloud=True, consent_image_search=args.consent_image_search,
                               consent_web_search=args.consent_web_search,
                               vad_mode=args.bailian_vad or DEFAULT_VAD, **kwargs)
    else:
        client = GatewayClient(url=config.gateway_url, ref_audio_path=Path(config.omni_ref_audio),
                               consent_web_search=args.consent_web_search,
                               consent_vision_review=args.consent_vision_review,
                               transcription_enabled=config.gateway_transcription_enabled,
                               whisper_model_dir=Path(config.whisper_model_dir), brain_url=config.gateway_brain_url, **kwargs)
    outcome, error_type = "completed", None
    owned_memory = []
    if not cloud and not args.phone_usb and not args.no_memory and (args.input_file is None or args.memory_dir is not None):
        def memory_provider():
            """CLI拥有独立记忆服务，测试回放必须显式给出隔离目录。"""
            if not owned_memory:
                from src.memory.longterm.service import MemoryService
                owned_memory.append(MemoryService(args.memory_dir, base_url=config.gateway_brain_url,
                    on_event=client.callbacks.on_task_event, on_change=client.memory_changed))
            return owned_memory[0]
        client.memory_provider = memory_provider
        client.context_provider = lambda: owned_memory[0].bootstrap() if owned_memory else ''
    try:
        asyncio.run(client.run(max_sessions=args.sessions))
    except KeyboardInterrupt:
        outcome = "user_stopped"
    except Exception as error:
        outcome, error_type = "failed", type(error).__name__
        print(f"\n[{name}] 运行失败：{error_type} {error}", flush=True)
    finally:
        for memory in owned_memory:
            memory.close()
    report = {"backend": config.omni_backend, "outcome": outcome, "error_type": error_type, "stats": client.stats(),
              "input_source": "phone_usb" if args.phone_usb else "file" if args.input_file else "desktop",
              "live_devices": args.input_file is None, "media_recorded": False}
    if cloud:
        report["vad_mode"] = args.bailian_vad or DEFAULT_VAD
        if note := cost_note(report["stats"]):
            print(f"\n[{name}] {note}")
    else:
        report["m0_acceptance"] = "user_approved_30min_waived"
    if args.consent_web_search or args.consent_reverse_search:
        from .phone_web import web_search_note
        print(web_search_note(report["stats"]))
    elif args.consent_image_search:
        from .phone_search import search_note
        print(search_note(report["stats"]))
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n[{name}] 统计报告：{args.report}")
    return 1 if outcome == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
