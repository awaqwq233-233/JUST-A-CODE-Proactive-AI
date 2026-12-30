#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""J.A.C. 安装工具：默认创建 Python 3.11 Gateway 环境并检查 GUI 导入。

默认使用清华 pip 镜像，失败回退官方源。保留 --only m0 兼容别名。
--only all / pip / verify 同样使用当前 Gateway 清单。
embed 是 memory 的兼容别名，ffmpeg 只检查手机使用的 PyAV 解码器。
模型必须放在仓库外，固定版本后端由 start_m0_backend.py 单独启动。
"""

import argparse
import importlib.util
import os
import platform
import shutil
import subprocess
import sys

# ----------------------------------------------------------------------------
# 路径与平台
# ----------------------------------------------------------------------------
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(SCRIPT_DIR)          # new_computer_download 的上一级 = 项目根
IS_WINDOWS = platform.system() == "Windows"
IS_MACOS = platform.system() == "Darwin"
IS_LINUX = platform.system() == "Linux"

# pip 国内镜像（pypi.org 在部分网络下被掐断）
DEFAULT_PIP_INDEX = "https://pypi.tuna.tsinghua.edu.cn/simple"
# 回退源：部分大包（如 PySide6）在清华镜像返回 403 Forbidden，官方源 pypi.org 通常可用
OFFICIAL_PIP_INDEX = "https://pypi.org/simple"

# ----------------------------------------------------------------------------
# 小工具
# ----------------------------------------------------------------------------
def log(msg):
    """即时输出安装进度。"""
    print(msg, flush=True)


def hr(title=""):
    """分隔线"""
    if title:
        log(f"\n===== {title} =====")
    else:
        log("=" * 60)


def sudo_prefix():
    """在 Linux 普通用户执行系统包安装时添加 sudo。"""
    if IS_LINUX and os.geteuid() != 0:
        return ["sudo"]
    return []


def run_cmd(cmd, check=True, capture=False, **kw):
    """运行命令"""
    log("  $ " + " ".join(str(c) for c in cmd))
    if capture:
        return subprocess.run(cmd, capture_output=True, text=True, **kw)
    return subprocess.run(cmd, **kw)


def step_system(args):
    """为有需要的平台安装音频设备依赖，命令失败时向调用方报告错误。"""
    hr("安装系统级依赖 PortAudio")
    if IS_WINDOWS:
        log("Windows 使用已安装的音频库。")
        return True
    if IS_MACOS:
        commands = [["brew", "install", "portaudio"]]
    elif IS_LINUX:
        options = {"apt-get": [["apt-get", "update"], ["apt-get", "install", "-y", "portaudio19-dev"]],
                   "dnf": [["dnf", "install", "-y", "portaudio-devel"]],
                   "pacman": [["pacman", "-S", "--needed", "portaudio"]]}
        manager = next((name for name in options if shutil.which(name)), "apt-get")
        commands = [sudo_prefix() + command for command in options[manager]]
    else:
        log("请为当前系统手动准备 PortAudio。")
        return False
    if args.dry_run:
        for command in commands:
            log("  [dry-run] " + " ".join(command))
        return True
    for command in commands:
        if not shutil.which(command[0]) or run_cmd(command, check=False).returncode:
            return False
    return True


def step_ffmpeg(args):
    """沿用原有诊断入口，在独立解码进程中校验同一套手机输入依赖。"""
    hr("验证 PyAV 解码器")
    if args.dry_run:
        log("  [dry-run] 独立核对 H.264 视频和 Opus 音频解码能力，避免在 OpenCV 进程内引入 PyAV。")
        return True
    python = gateway_python()
    if not os.path.isfile(python):
        log("请先运行 --only gateway 准备 PyAV。")
        return False
    decoder = os.path.join(PROJECT_ROOT, "src", "omni", "phone_decoder.py")
    return run_cmd([python, "-I", "-B", decoder, "--check"], check=False).returncode == 0


def gateway_python():
    """Gateway 安装和单项检查引用同一份仓库内解释器。"""
    root = os.path.join(PROJECT_ROOT, ".cache", "m0", "venv")
    return os.path.join(root, "Scripts", "python.exe") if IS_WINDOWS else os.path.join(root, "bin", "python")


def step_external_software(args):
    """说明固定后端和三个大脑选项，不下载模型或启动设备。"""
    hr("外部模型服务")
    log("感知与语音：按 backend.lock.json 配置仓库外固定版本模型，使用 start_m0_backend.py。")
    log("工作台可选本地 LM Studio 35B 或 9B、百炼 35B 或百炼 Max。")
    log("参考音：voices/silverwalf_voice.wav，由 Gateway 原生语音输出使用。")
    return True


def install_agent(*, mirror, dry_run=False):
    """按脚本绝对路径载入独立安装器，兼容 CLI 和以模块导入的安装检查。"""
    spec = importlib.util.spec_from_file_location("jac_prepare_agent", os.path.join(SCRIPT_DIR, "prepare_agent.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.install(mirror=mirror, dry_run=dry_run)


def step_m0(args):
    """建立 3.11 环境（含 Gateway GUI 与独立 Qwen），保留已有 .venv。"""
    hr("方案 B Gateway / M2 独立环境")
    interpreter = sys.executable if sys.version_info[:2] == (3, 11) else shutil.which("python3.11")
    if not interpreter:
        log("M0 需要 Python 3.11，请先安装 python3.11。")
        return False
    m0_root = os.path.join(PROJECT_ROOT, ".cache", "m0", "venv")
    m0_python = gateway_python()
    requirements = os.path.join(SCRIPT_DIR, "requirements-m0.txt")
    index = args.mirror or DEFAULT_PIP_INDEX
    if args.no_mirror:
        index = OFFICIAL_PIP_INDEX
    if args.dry_run:
        log(f"[dry-run] Python 3.11 创建独立环境: {m0_root}")
        log(f"[dry-run] 安装依赖: {requirements}; index={index}")
        step_ffmpeg(args)
        log("[dry-run] 自检百炼实时语音、复刻音色模板和四档任务模型，不读取密钥或发起连接。")
        log("[dry-run] 使用合成画面和静音自检手机开口选帧、连续取景、JPEG 编码、本机有声判断与手机词表，不打开设备。")
        log("[dry-run] 以模拟转写检查百炼手机发图、无字查同款、插话算术和续播控制。")
        log("[dry-run] 检查手机任务独立授权、画面转清单、中文 CSV 和 PPTX 回读，不运行真实任务。")
        log("[dry-run] 离线核对本地免费网页搜索的产品词、跨站标题与百炼图搜图回执格式，不访问搜索服务。")
        log("[dry-run] 用模拟回执核对百炼分项估算，导入本地说话人对照工具，不读取音频。")
        log("[dry-run] macOS 26+ 使用系统 swiftc 构建并自检 SwiftUI Liquid Glass 工作台。")
        log("[dry-run] 保留现有 .venv，不启动服务。")
        if not args.skip_transcription_model:
            log(f"[dry-run] 准备仓库外锁定 Whisper 资源，桌面与手机 CPU 子进程分别用静音自检：{args.whisper_model_dir}")
        install_agent(mirror=index, dry_run=True)
        if not getattr(args, 'skip_embed', False):
            install_memory(mirror=index, dry_run=True)
        return True
    if not os.path.exists(m0_python):
        run_cmd([interpreter, "-m", "venv", m0_root])
    version = run_cmd([m0_python, "-c", "import sys; print('.'.join(map(str, sys.version_info[:2])))"], capture=True)
    if version.stdout.strip() != "3.11":
        log("已有 M0 环境不是 Python 3.11，未覆盖；请检查 .cache/m0/venv。")
        return False
    command = [m0_python, "-m", "pip", "install", "-r", requirements, "--index-url", index]
    result = run_cmd(command, check=False)
    if result.returncode and index != OFFICIAL_PIP_INDEX:
        log("M0 镜像安装失败，回退官方源。")
        result = run_cmd(command[:-1] + [OFFICIAL_PIP_INDEX], check=False)
    if result.returncode:
        return False
    if not step_ffmpeg(args):
        log("[自检失败] 手机独立解码进程未就绪。")
        return False
    verification = run_cmd(
        [m0_python, "-c", "import sys; from src.omni import GatewayClient; "
         "from src.omni.bailian_client import BailianClient; "
         "from src.omni.bailian_usage import usage_counts, price_bounds; import verify_phone_speaker; "
         "usage = usage_counts(dict(input_tokens=100, output_tokens=0, input_tokens_details=dict(audio_tokens=100))); "
         "assert price_bounds(usage, 'test.cn-beijing.maas.aliyuncs.com')['omni_cny_max'] == .0006; "
         "from src.omni.bailian_protocol import session_options, MAX_IMAGE_BYTES, encode_image; "
         "import numpy as np; from src.omni.phone_vision import OpeningFrames; "
         "frames = OpeningFrames(MAX_IMAGE_BYTES, track_view=True); "
         "frame = np.zeros((480, 640, 3), np.uint8); frames.add(frame, 1.0); frames.add(frame + 2, 1.067); "
         "assert frames.at(0.9) is None and encode_image(frames.at(1.1)[0]); "
         "assert frames.with_view(1.)[3] is frames.with_view(1.1)[3] is not None; "
         "from src.omni.phone_cloud import PhoneImagePreview; preview = PhoneImagePreview(); "
         "preview.note(dict(event_id='a', content_index=0, text='不用停', stash=''), 300); assert preview.confirmed; "
         "preview.note(dict(event_id='b', content_index=0, text='不用停', stash='这是什么'), 400); "
         "assert not preview.possible and not preview.confirmed; "
         "assert session_options()['audio']['output']['format']['sample_rate'] == 24000; "
         "vad = session_options()['turn_detection']; "
         "assert vad['create_response'] is True and vad['interrupt_response'] is False; "
         "from src.omni.phone_search import result_from_response, search_note; "
         "assert result_from_response({}) == ('', 'invalid') and '图搜图' in search_note({}); "
         "from src.omni.phone_dialogue import number_answer, label_fields; "
         "from src.omni.phone_interrupt import continuation; "
         "from src.omni.phone_catalog import named_model; "
         "assert number_answer('3+5等于多少') == '3加5等于8。' and continuation('继续数') == 'resume'; "
         "assert label_fields('查同款') == ('model',) and named_model('DualSense Edge') == 'Sony DualSense Edge'; "
         "from src.omni.phone_web import Product, verify_titles, web_search_note; "
         "web = GatewayClient(phone_usb=True, transcription_enabled=True, consent_web_search=True); "
         "assert web.consent_web_search and '免费网页搜索' in web_search_note({}); "
         "from src.omni.phone_handset import safe_refinement; "
         "from src.omni.phone_match import verify_sources; "
         "from src.omni.phone_native import count_words; "
         "from src.omni.bailian_prompt import permitted; "
         "from src.omni.phone_interrupt import RESUME_CUES; "
         "assert count_words(number_answer('从一数到二十'))[-1] == '二十' and permitted(RESUME_CUES['count']); "
         "assert safe_refinement('iPhone 18 Pro 银色 实拍') and not safe_refinement('用户原话'); "
         "rev = GatewayClient(phone_usb=True, transcription_enabled=True, consent_reverse_search=True); "
         "assert rev.consent_reverse_search and not rev.consent_web_search and not hasattr(rev, 'request_photo'); "
         "assert label_fields('这是什么型号') == ('model',) and not verify_sources('苹果18Pro', [], '手机').rows; "
         "titles = [dict(title='索尼 WH-1000XM5 耳机', url='https://' + host) "
         "for host in ('one.example', 'two.example')]; "
         "assert verify_titles(Product(code='WH-1000XM5'), titles)[1] == 'model'; "
         "assert not Product(code='SN1234').queries() and not Product(brand='索尼').queries(); "
         "from src.omni.bailian_voice import reference_wav; "
         "assert session_options()['audio']['output']['voice'] == 'Tina'; "
         "from PySide6.QtWidgets import QApplication; from PySide6.QtSvg import QSvgRenderer; import gui, main; "
         "from src.omni.mac_host import MacHost; from new_computer_download.prepare_macos import supported; "
         "assert all(QSvgRenderer('jacIcons:' + name + '.svg').isValid() for name in ('up','down')); "
         "main.ensure_runtime(); "
         "from src.omni.backend_control import BackendController; import httpx, fastapi, uvicorn; "
         "import onnxruntime, kaldi_native_fbank; from src.omni.voice_conditioning import prepare_voice; "
         "from src.brain.lm_studio import LMStudioClient; from src.brain.task_runner import BrainTaskRunner; "
         "from src.brain.agent.production import JACBrainTaskRunner, HarnessBrain; "
         "from src.brain.agent.bailian import BailianServer; from src.brain.model_config import BRAIN_LABELS; "
         "assert len(BRAIN_LABELS) == 4 and 'qwen3.5-9b' in BRAIN_LABELS and all(HarnessBrain(model=m).model == m for m in BRAIN_LABELS); "
         "from src.brain.agent.assistant import AssistantTaskRunner; "
         "from src.brain.agent.task_manager import TaskManager; import pypdf; "
         "from src.utils.config import Config; from src.omni.phone_plan import plan_turn; "
         "from src.omni.phone_work import PhoneDesk; from src.omni.voice_client import VoiceClient; "
         "assert not Config().phone_tools and not Config().phone_tools_consent and VoiceClient().elapsed_seconds() == 0; "
         "phone = Config(gateway_phone_usb=True, omni_backend='bailian', gateway_transcription_enabled=False, "
         "phone_tools=True, bailian_consent=True, gateway_consent_devices=True)\n"
         "try:\n    phone.validate_phone_tools()\n"
         "except ValueError:\n    pass\n"
         "else:\n    raise AssertionError('手机任务必须独立授权')\n"
         "phone.phone_tools_consent = True; phone.validate_phone_tools(); "
         "assert plan_turn('查询电池电量').scope == ('battery',) and plan_turn('不要打开计算器') is None; "
         "assert plan_turn('把眼前的物品列成一份清单').view and plan_turn('这是什么型号') is None; "
         "from src.brain.agent.phone_delivery import required_files; "
         "from src.brain.agent.office_output import csv_bytes, read_csv_artifact; "
         "from src.brain.agent.presentation import presentation_bytes, read_presentation; "
         "slides = [{'title':'读书会','points':['一起讨论作品']}]; "
         "assert read_presentation(presentation_bytes(slides)) == slides; "
         "assert plan_turn('交给你个任务，做一份四页的读书会演示文稿').kind == 'assistant'; "
         "assert required_files('汇总我选的两个 CSV，以 Word 文档的形式输出') == {'.docx'}; "
         "sample = csv_bytes([['项目','内容'], ['中文','=1+1']]); "
         "assert read_csv_artifact(sample)['rows'] == [['中文', \"'=1+1\"]]; "
         "from src.tools.wechat import check_wechat; "
         "from src.tools.web_search import WebSearchClient; import verify_web_search; "
         "from src.tools.search_query import web_instruction; "
         "from src.tools.local_intents import local_instruction; "
         "from src.tools.local_actions import LocalActionExecutor; import verify_local_tasks, verify_website; "
         "from src.tools.website_resolver import WebsiteCache, WebsiteSearch; "
         "from src.brain.website_tasks import select_candidate; "
         "assert local_instruction('打开小众软件') == ('website', '小众软件'); "
         "assert local_instruction('打开第一个网站') == ('website_choice', '1'); "
         "assert local_instruction('打开计算器')[:2] == ('local', 'open_app'); "
         "assert local_instruction('打开电脑上的Lightroom软件') == local_instruction('打开Lightroom'); "
         "assert local_instruction('打开Lightroom')[:2] == ('local', 'open_app'); "
         "assert local_instruction('打开电脑上的未知软件') is None; "
         "assert local_instruction('不要打开计算器') is None; "
         "assert local_instruction('打开B站') == local_instruction('打开B站网页'); "
         "assert local_instruction('打开B站')[:2] == ('local', 'open_url'); "
         "assert local_instruction('打开应用B站') is None; "
         "assert local_instruction('在下载目录查找报告文件')[:2] == ('local', 'search_files'); "
         "assert web_instruction('帮我上网查寻明天的天气') == ('weather_city',); "
         "assert web_instruction('让我上网查一下明天海口的天气') == ('web', '明天海口的天气'); "
         "import verify_toolcall, verify_native_reliability; "
         "import webrtcvad; from src.omni.task_pipeline import TaskPipeline; "
         "from src.omni.task_speech import TaskSpeechQueue; "
         "from src.omni.response_gate import ResponseGate; "
         "from src.omni.task_pipeline import conversation_retry_key, phone_stop_review_target; "
         "from src.omni.dialogue import focused_question, greeting_answer, playback_stop; "
         "from src.omni.phone_dialogue import directed_turn, visual_turn, label_fields, spoken_question, PhoneGuard; "
         "assert label_fields('请帮我上网查一下型号') == ('model',) and not label_fields('这是什么牌子'); "
         "assert spoken_question('你几岁了呢') and not spoken_question('请你打开计算器'); "
         "g = PhoneGuard(); g.protect(); g.reviewing = True; assert g.preparing() and not g.paused; "
         "assert visual_turn('你看到的是什么') and focused_question('这是个什么东西') == ('object',''); "
         "assert playback_stop('別說了') and not directed_turn('停一下这个词怎么写'); "
         "assert focused_question('这是什么牌子的杯子') == ('brand','杯子') and greeting_answer('你在吗'); "
         "from src.omni.transcription_worker import TRANSCRIPTION_VOCABULARY, PHONE_VOCABULARY, decode_segments; "
         "from src.omni.transcription_worker import PHONE_PLAYBACK_VOCABULARY; "
         "assert {'继续','停止'} <= set(PHONE_PLAYBACK_VOCABULARY.split()) and '停止播报' not in PHONE_PLAYBACK_VOCABULARY; "
         "assert phone_stop_review_target([dict(text='停水播报', no_speech_prob=.01, compression_ratio=1)], None) is None; "
         "from src.omni.voice_activity import PhoneOnsets; "
         "assert '型号' in PHONE_VOCABULARY and PhoneOnsets().measure(np.zeros(1600), 100) is None; "
         "assert conversation_retry_key('再详细一点') and 'Python' in TRANSCRIPTION_VOCABULARY; "
         "from src.omni.realtime_protocol import require_task_speech, load_reference; "
         "import new_computer_download.update_native_backend; "
         "from importlib.metadata import version; "
         "assert version('faster-whisper') == '1.2.1' and version('ctranslate2') == '4.8.2'; "
         "assert 'faster_whisper' not in sys.modules and 'ctranslate2' not in sys.modules; "
         "assert 'av' not in sys.modules, 'Gateway 与 OpenCV 进程不能直接载入 PyAV'; "
         "assert 'torch' not in sys.modules and 'pyaudio' not in sys.modules and 'deepseek_harness' not in sys.modules; "
         "assert 'requests' not in sys.modules and 'llama_cpp' not in sys.modules; "
         "assert 'src.omni.client' not in sys.modules and 'src.judgment.judge' not in sys.modules; "
         "print('Gateway client, GUI, backend and independent Qwen dependencies verified')\n"
         "try:\n    reference_wav()\n"
         "except (OSError, ValueError):\n    print('optional-voice-template-missing')\n"],
        capture=True, check=False, cwd=PROJECT_ROOT,
    )
    if verification.returncode:
        log("[自检失败] Gateway 或 GUI 依赖未就绪，请检查安装输出。")
        log(verification.stderr or verification.stdout)
        return False
    log("[自检通过] Gateway、百炼适配器、GUI、后端控制和独立 Qwen 依赖已就绪。手机任务授权、CSV 和 PPTX 回读通过，未联网或打开设备。")
    if "optional-voice-template-missing" in verification.stdout:
        log("[提示] 可选的银狼参考音校验失败，无法新建复刻音色。百炼预设 Tina 仍可用。")
    else:
        log("[自检通过] 已在本机核对银狼参考音的 SHA256 和 WAV 格式，未上传。")
    if IS_MACOS and int(platform.mac_ver()[0].split(".")[0]) >= 26:
        native = run_cmd([m0_python, os.path.join(SCRIPT_DIR, "prepare_macos.py")], cwd=PROJECT_ROOT, check=False)
        if native.returncode:
            log("[提示] 请更新 Xcode Command Line Tools 至 macOS 26 SDK 或更高版本。暂用 Qt 工作台。")
    log(f"GUI 启动：{m0_python} {os.path.join(PROJECT_ROOT, 'main.py')} --gateway --gui")
    log("在「百炼配置」保存凭据后可管理实时音色，默认 Tina。安装器只在本机校验银狼参考音。启用本地语音须按 docs/INSTALL.md 配置模型并启动固定后端。")
    log("音色前端资源安装：prepare_native_voice.py --model-dir <GGUF目录>/voice-frontend --download-models --self-test")
    log("手机识图、短问和长回答需要 visual_focus=1、phone_question=1、phone_explain=1。旧机器停止后端后，用项目 Python 运行 new_computer_download/update_native_backend.py --build，再用 new_computer_download/prepare_phone_voice.py --reference voices/silverwalf_voice.wav 重建本地音色片段。")
    log(f"Qwen 独立只读验证：{m0_python} {os.path.join(PROJECT_ROOT, 'verify_toolcall.py')}")
    if not args.skip_transcription_model:
        prepared = run_cmd([m0_python, os.path.join(SCRIPT_DIR, "prepare_transcription.py"),
                            "--model-dir", args.whisper_model_dir, "--download-models", "--self-test"],
                           check=False, cwd=PROJECT_ROOT)
        if prepared.returncode:
            log("[失败] Whisper 资源/CPU 自检未通过，未将转写标为就绪。")
            return False
    else:
        log("[跳过] Whisper 资源；GUI 启动前须关闭本地转写或自行完成资源安装。")
    install_agent(mirror=index)
    if not getattr(args, 'skip_embed', False):
        install_memory(mirror=index)
    return True


def install_memory(mirror=None, dry_run=False):
    """准备独立记忆环境和锁定模型，运行期不下载。"""
    spec = importlib.util.spec_from_file_location('jac_prepare_memory', os.path.join(SCRIPT_DIR, 'prepare_memory.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    arguments = ['--mirror', mirror or DEFAULT_PIP_INDEX]
    if dry_run:
        arguments.append('--dry-run')
    module.main(arguments)


def parse_args():
    """解析安装阶段、网络源与预览参数。"""
    p = argparse.ArgumentParser(
        description="J.A.C. 新电脑一键依赖补全工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--only", choices=["all", "pip", "system", "ffmpeg", "external", "embed", "verify", "m0", "gateway", "agent", "actions", "memory", "phone", "phone-vision", "separation"],
                   default="gateway", help="只运行指定阶段（默认 gateway）")
    p.add_argument("--skip-embed", action="store_true", help="跳过独立记忆向量环境；运行期仅结构化/关键词检索，不自动下载")
    # 兼容历史命令行。这两个参数已不控制生产依赖、下载或 TLS 校验。
    p.add_argument("--torch", choices=["auto", "cpu", "cuda"], help=argparse.SUPPRESS)
    p.add_argument("--insecure", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--no-venv", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--mirror", default=None, help="pip 镜像地址（默认清华）")
    p.add_argument("--no-mirror", action="store_true", help="不使用 pip 或手机视觉权重镜像")
    p.add_argument("--dry-run", action="store_true", help="只打印将做什么，不改动")
    p.add_argument("--check", action="store_true", help="仅用于 --only phone-vision，离线校验两份已安装权重")
    p.add_argument("--reuse-from", help="仅用于 --only phone-vision，从指定目录离线复用同名权重")
    p.add_argument("--skip-transcription-model", action="store_true", help="跳过仓库外 Whisper 资源，仍安装转写依赖")
    p.add_argument("--skip-phone-models", action="store_true", help="跳过手机图像与短句模型，同时跳过依赖短句核验的本地原声预制")
    p.add_argument("--skip-phone-reverse", action="store_true", help="跳过百度识图的独立浏览器环境，仍可选仅必应")
    p.add_argument("--skip-phone-voice", action="store_true", help="仅用云端语音或稍后单独预制本地原声")
    p.add_argument("--whisper-model-dir", default=os.environ.get("JAC_WHISPER_MODEL_DIR", os.path.expanduser("~/.cache/jac/models/whisper-small")),
                   help="锁定 Whisper 模型的仓库外目录")
    args = p.parse_args()
    if args.only != "phone-vision" and (args.check or args.reuse_from is not None):
        p.error("--check 和 --reuse-from 只用于 --only phone-vision")
    if args.only == "phone-vision" and args.mirror is not None:
        p.error("phone-vision 使用固定镜像，可加 --no-mirror 仅从官方源下载")
    return args


def main():
    """先派发 Gateway 及各独立安装器，其余选项只运行对应维护阶段。"""
    args = parse_args()
    if args.only == "phone-vision":
        spec = importlib.util.spec_from_file_location("jac_prepare_phone_vision",
                                                      os.path.join(SCRIPT_DIR, "prepare_phone_vision.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.run(dry_run=args.dry_run, check=args.check, reuse_from=args.reuse_from, mirror=not args.no_mirror)
        return
    if args.only == 'phone':
        from prepare_phone import install, prepare_reverse, prepare_voice
        install(dry_run=args.dry_run)
        if not args.skip_phone_reverse:
            prepare_reverse(OFFICIAL_PIP_INDEX if args.no_mirror else (args.mirror or DEFAULT_PIP_INDEX),
                            dry_run=args.dry_run)
        if not args.skip_phone_models:
            from prepare_phone_models import install as install_phone_models
            install_phone_models(dry_run=args.dry_run)
            if not args.skip_phone_voice:
                prepare_voice(dry_run=args.dry_run)
        return
    if args.only == 'separation':
        from prepare_separation import install
        install(mirror=OFFICIAL_PIP_INDEX if args.no_mirror else (args.mirror or DEFAULT_PIP_INDEX),
                dry_run=args.dry_run)
        return
    if args.only in {'memory', 'embed'}:
        if args.skip_embed:
            log('按 --skip-embed 跳过独立记忆环境。')
            return
        install_memory(mirror=OFFICIAL_PIP_INDEX if args.no_mirror else (args.mirror or DEFAULT_PIP_INDEX), dry_run=args.dry_run)
        return
    if args.only == "actions":
        spec = importlib.util.spec_from_file_location("jac_prepare_actions", os.path.join(SCRIPT_DIR, "prepare_actions.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        arguments = ["--mirror", OFFICIAL_PIP_INDEX if args.no_mirror else (args.mirror or DEFAULT_PIP_INDEX)]
        if args.dry_run:
            arguments.append("--dry-run")
        module.main(arguments)
        return
    if args.only == "agent":
        install_agent(mirror=OFFICIAL_PIP_INDEX if args.no_mirror else (args.mirror or DEFAULT_PIP_INDEX),
                      dry_run=args.dry_run)
        return
    if args.only in {"m0", "gateway", "all", "pip", "verify"}:
        raise SystemExit(0 if step_m0(args) else 1)

    hr("J.A.C. 新电脑依赖补全工具")
    log(f"项目根目录 : {PROJECT_ROOT}")
    log(f"运行平台   : {'Windows' if IS_WINDOWS else 'macOS' if IS_MACOS else 'Linux'}")
    log(f"Python     : {sys.executable}  ({platform.python_version()})")
    log(f"阶段       : {args.only}")
    if args.dry_run:
        log("模式       : DRY-RUN（不改动任何东西）")

    steps = {
        "system": step_system,
        "ffmpeg": step_ffmpeg,
        "external": step_external_software,
    }
    try:
        all_ok = steps[args.only](args)
    except Exception as exc:
        log(f"[阶段 {args.only} 异常] {exc}")
        all_ok = False

    hr("完成")
    if all_ok:
        log("所有阶段成功 ✅")
    else:
        log("存在失败/警告的阶段，请查看上方日志。多数情况可重试或按部署指南手动补。")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
