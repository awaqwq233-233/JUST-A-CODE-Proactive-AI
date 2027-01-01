# J.A.C. 桌面基线安装与分项验证 / Setup Guide

新电脑从[主页的逐步安装](../README.md#install)开始。本文提供已交付组件的分项说明、旧版本升级与诊断。除明确切换目录的步骤，命令均从仓库根目录执行。胸前手机、百炼实时语音和眼镜的交付状态见[当前计划](PLAN.md)。

[中文安装指南](#中文安装指南)

## English

Long-term memory v2 is available through the production GUI/voice path. Gateway setup includes a separate CPU Chroma/BGE environment; existing machines can run `python3.11 new_computer_download/setup_new_computer.py --only memory`. Models and dependencies are pinned, runtime is offline, and private memory stays local. See section 23 for management and isolated validation.

**Independent Agent prototype verified on 2026-10-18:** optional `--only agent` installs the pinned official Harness SDK/runtime and J.A.C. plugin into `.cache/agent/venv` on macOS 14+ arm64 / Python 3.11. Hash-checked wheels, mirror fallback and offline startup checks are included. Production voice now uses the unified JACBrain/Harness interface, and `--only gateway` also installs this separate environment. Existing machines can run `--only agent`; startup checks it before capture. See section 17.

Option B was approved on 2026-10-06. M0 has been accepted by the user with the 30-minute soak explicitly waived. This guide provisions the isolated M0/M1 backend, probes and production Gateway CLI/GUI. `python3.11 new_computer_download/setup_new_computer.py --only gateway` (compatible alias: `--only m0`) installs Python 3.11 dependencies including PySide6 and verifies client/GUI imports without opening devices. The installer defaults to Gateway; all/pip/verify also use this current dependency set. Old MiniCPM runtime modes are removed.

M0 requires Python 3.11, CMake, Xcode Command Line Tools, an external GGUF model directory and the two repositories pinned in [backend.lock.json](../backend.lock.json). It uses C++ Metal for inference and a Python Gateway / Worker for orchestration. No NVIDIA machine or speaker-embedding extraction is needed.

The Chinese section below contains the same commands, one per block. Run environment commands from the J.A.C. root. Use persistent backend/model directories outside J.A.C.; replace placeholder paths with absolute paths. Do not install into `/tmp` or another OS temporary directory: cleanup can remove Git metadata, binaries and voice frontend resources while leaving empty folders and symlinks.

Create `.cache/m0/venv` and install `new_computer_download/requirements-m0.txt`. For local speech, run the [preflight command](#gateway-preflight) with your Demo, engine and model directories. The launcher binds all ports to loopback, disables upstream session recording, rejects occupied ports and terminates only its own children on Ctrl+C.

The Gateway URL is `ws://127.0.0.1:8006/v1/realtime?mode=video`. Inputs are 16 kHz mono float32 PCM Base64; outputs are 24 kHz mono float32 PCM Base64. The combined engine patch applies the TTS reference using two pinned CPU ONNX frontend models in the external GGUF directory's `voice-frontend/`. Install them with `.cache/m0/venv/bin/python new_computer_download/prepare_native_voice.py --model-dir <GGUF-directory>/voice-frontend --download-models --self-test`; the installer verifies the frontend dependencies and the backend launcher verifies resource hashes. Derived conditions remain in ignored `.cache/voices/`. The client requires an applied-reference hash before opening devices. `--require-audio` checks native output presence; it does not establish perceptual voice similarity. The client supplies the version-specific audio/system prompt suffix; do not reuse it with another backend without checking its template.

The file probe proves protocol and native-audio transport only. The pinned Gateway limits video sessions to 300 seconds and audio sessions to 600 seconds. The M1 production client now rotates video sessions after 240 input seconds, with visible capture pauses and re-injection of the reference voice, supplied confirmed context and bounded assistant history. Untranscribed user speech is not reconstructed.

The 40-second live run, ten rapid lifecycle cycles and two 225-second live sessions passed. The user confirmed satisfactory interaction and accepted M0 without the remaining soak. Original reports retain `soak_30min_verified=false` because that duration was not measured; it no longer blocks migration.

For local voice, run `main.py` without arguments (or `main.py --gateway --gui`), click Start Backend and wait for readiness, then start voice. The main script selects the installed project Python 3.11 environment before dependency imports. Use headphones. Console device runs require `--consent-devices`. The optional [Bailian voice client](#bailian) runs independently of the local inference backend. It requires a workspace-specific API Host, an API Key and explicit approval for cloud transmission.

Both workbenches show a live USB phone preview. Ask about the scene or product directly. The optional test menu uses the current frame and the same [image search settings](#phone-search). [Phone voice tasks](#phone-tools) are off by default and require separate approval each time voice starts. Choose the local task model for private files, memory and scoped Mac actions. Cloud task inference has its own billing and data sharing prompt.

`verify_soak_duplex.py --consent-devices` measures 1,800 input seconds across eight 225-second video sessions while keeping the same backend running. It samples local health endpoints and process RSS, and saves aggregate/per-session counts even on failure. Devices restart between sessions; cross-session context restoration is not tested.



## 中文安装指南

<a id="mac-workbench"></a>

### macOS 原生工作台

macOS 26 及以上默认运行 SwiftUI 和 AppKit 界面，使用 [Apple Liquid Glass](https://developer.apple.com/documentation/swiftui/applying-liquid-glass-to-custom-views)。安装带 macOS 26 或更新 SDK 的 Xcode Command Line Tools 后，`--only gateway` 会从仓库内的 Swift 源码构建并自检应用。沿用 Python 3.11 和 PySide6 的协调与后端控制代码，不需要新增第三方包、模型或网络下载。

已有机器沿用原启动方式。首次使用或源码更新后自动编译。要单独核对本机 SDK 和构建结果，可逐条运行以下命令，构建检查不打开窗口、设备或百炼连接。

```bash
xcrun --sdk macosx --show-sdk-version
```

```bash
.cache/m0/venv/bin/python new_computer_download/prepare_macos.py
```

脚本以构建脚本、Swift 源码、CPU 架构和 SDK 版本的 SHA256 前缀区分缓存，在 `.cache/gui/macos/<摘要>/JAC.app` 完成本机临时签名和首次自检。此包依赖项目目录和虚拟环境，可在缓存原位双击。它没有开发者分发签名或公证。日常建议用下列入口自动选择当前版本。

```bash
.cache/m0/venv/bin/python main.py --gui
```

| 操作 | 原生工作台 |
|---|---|
| 选择模型 | 「语音对话」顶部的两个滑块支持点按、拖动、方向键和辅助功能调节。放开后才确认所选档位。运行时先停止语音。 |
| 切换页面 | ⌘1 至 ⌘5 依次打开语音对话、后台任务、长期记忆、设置和连接日志。⌘, 也可打开设置。 |
| 新建任务 | ⌘N 打开「任务与资料」。可从对话区直接发文字任务。本地大脑可额外选文件或授权本次操作范围。 |
| 检查手机输入 | 「语音对话」显示实时后摄画面和输入电平。需要排查时展开「测试工具」，按需选择「识别当前画面」或「识别物品型号」。 |
| 查看任务 | 「后台任务」显示各项进度、状态、结果和可用操作。「任务与资料」可发布或预留资料。两路手机语音均可[单独开启任务](#phone-tools)。 |
| 设备与后端 | 「设置 → 输入与输出」可刷新列表、调整设备与增益。「设置 → 语音服务」可配置本地后端目录、转写和参考音频。「大脑与百炼」可修改本地大脑地址及百炼凭据。 |
| 开始或停止语音 | ⇧⌘V 或工具栏麦克风按钮。百炼语音每次启动单独确认传输。本地语音需先等后端就绪。 |

首次实际启用 Mac 麦克风或摄像头时按系统提示授权。如拒绝后需要重新开启，在「系统设置 → 隐私与安全性 → 麦克风 / 摄像头」查看提示对应的启动应用，重新打开工作台后检查输入电平与实时预览。只发文字任务无需授权摄像头或麦克风。

**Mac 合盖接外屏时**，先停止语音，在「设置 → 输入与输出」刷新设备，将麦克风切到耳机或外接麦克风，输出选耳机。纯语音测试关闭摄像头。先用本地语音说一句短话，确认输入电平有变化、出现转写并听到回复，再按需切换百炼。若连接正常但电平始终为零，先检查实际选中的输入设备、静音和权限。

macOS 14、15 或原生构建失败时使用 Qt。也可仅为本次启动强制使用 Qt，便于对照旧版行为。

```bash
JAC_GUI=qt .cache/m0/venv/bin/python main.py --gui
```

### 基线环境

方案 B 已于 2026-10-06 确认。M0 已由 boss 接受并免做 30 分钟长测。独立 Python 3.11 环境已支持后端、探针及生产 Gateway CLI/GUI；`requirements-m0.txt` 新增已验证的 PySide6 6.11.2，安装器推荐 `--only gateway`（兼容 `--only m0`），安装后自检客户端、GUI 与后端控制依赖，不打开设备。现有 `.venv` 保留但不用于当前主程序；默认安装 Gateway，根依赖清单共用固定版本，旧 MiniCPM 运行模式已移除。

### 1 安装 Python 3.11

macOS 需要 Xcode 命令行工具和 Homebrew。本机已安装 Python 3.11；新机器可执行：

```bash
brew install python@3.11 cmake
```

### 2 建立独立环境

以下命令建立独立 M0/M1 环境并安装依赖。`--only m0`、`--only all`、`--only pip` 和 `--only verify` 兼容旧命令，都执行完整的 Gateway 安装与校验。仅查看计划时请用 `--dry-run`。

```bash
python3.11 new_computer_download/setup_new_computer.py --only gateway
```

macOS 也可从项目根目录使用包装脚本，它会原样转发安装参数。

```bash
bash new_computer_download/run.sh --only gateway
```

完整 Gateway 安装包含固定的 Agent 组件，由安装脚本检查 macOS 14 及以上系统和 Apple Silicon 架构。Linux 的 `run.sh` 和 Windows 的 `new_computer_download\run.bat` 仍可转发独立维护阶段参数，Windows 包装脚本采用 UTF-8 控制台编码。这两个平台无法通过当前 Agent 安装阶段。

安装器还会准备锁定的 CPU Whisper、独立 Agent 和长期记忆环境。在 macOS 26 及以上系统上会尝试构建原生工作台。手机组件另按[手机安装步骤](#phone-usb)准备，授权桌面控制前按第 22 节准备操作组件。运行时以仓库根目录各组件的 `*.lock.json` 和对应安装脚本为准。`--only memory` 用于当前长期记忆，`--only embed` 只供维护旧版 fastembed 环境。

下列手动步骤只安装 M0/M1 的 Python 依赖。需要完整功能时，继续安装第 12、17、23 节对应组件，或直接用上面的 Gateway 安装命令。

以下命令在 J.A.C. 根目录运行。现有 `.venv` 保留，M0 环境位于已忽略的 `.cache/`。

```bash
python3.11 -m venv .cache/m0/venv
```

安装固定 M0/M1 依赖，包含 Gateway、Worker、生产媒体客户端、Qt GUI 和测试插件。Qt 包体积较大，安装器优先使用国内镜像，失败再回退官方源。

```bash
.cache/m0/venv/bin/python -m pip install -r new_computer_download/requirements-m0.txt
```

国内可使用清华镜像；失败时保留日志并回退官方源，不关闭证书校验。

```bash
.cache/m0/venv/bin/python -m pip install -r new_computer_download/requirements-m0.txt --index-url https://pypi.tuna.tsinghua.edu.cn/simple
```

### 3 锁定并编译引擎

在项目外的长期专用后端目录执行，例如仓库旁的 `jac_gateway_backend/`。不要使用 `/tmp`、`/private/tmp` 或系统临时目录：清理后可能只剩空文件夹/软链接，Git 元数据、二进制和 ONNX 已丢失。不要覆盖已有用户后端。将路径替换为实际绝对路径。

```bash
git clone https://github.com/tc-mb/llama.cpp-omni.git /absolute/backend/llama.cpp-omni
```

```bash
git -C /absolute/backend/llama.cpp-omni checkout 873056743b74e1a4ce5dcf7290e2298428e214db
```

```bash
git -C /absolute/backend/llama.cpp-omni apply /absolute/JAC/new_computer_download/patches/engine-loopback-native-voice.patch
```

该组合补丁让内部引擎遵守 --host，并在会话初始化时应用指定音色的原生合成条件。固定版本自动启用 OpenSSL 时会构造需要证书的 SSLServer；本机内部链路使用 HTTP，因此显式关闭 LLAMA_OPENSSL。

```bash
cmake -S /absolute/backend/llama.cpp-omni -B /absolute/backend/llama.cpp-omni/build -DCMAKE_BUILD_TYPE=Release -DGGML_METAL=ON -DLLAMA_OPENSSL=OFF -DLLAMA_CURL=OFF -DLLAMA_BUILD_TESTS=OFF
```

```bash
cmake --build /absolute/backend/llama.cpp-omni/build --target llama-omni-server --target llama-omni-cli -j18
```

### 4 锁定 Gateway 和 Worker

```bash
git clone https://github.com/OpenBMB/MiniCPM-o-Demo.git /absolute/backend/MiniCPM-o-Demo
```

```bash
git -C /absolute/backend/MiniCPM-o-Demo checkout 47709a9210dfd71afa76c058e017fc8c4db5c8d2
```

本阶段不安装上游完整 torch 依赖，也不需要构建它的移动端前端；使用 M0 独立环境运行 Gateway / Worker。

### 5 模型目录

模型仓库为 `openbmb/MiniCPM-o-4_5-gguf`，固定 revision 为 `db25077c33951fe163b42986fba0132e279872a2`。精确文件清单及 SHA256 在 [backend.lock.json](../backend.lock.json)。

模型目录必须在 J.A.C. 项目之外，并具有以下结构：

```text
MiniCPM-o-4_5-gguf/
  MiniCPM-o-4_5-Q4_K_M.gguf
  audio/MiniCPM-o-4_5-audio-F16.gguf
  vision/MiniCPM-o-4_5-vision-F16.gguf
  tts/MiniCPM-o-4_5-tts-F16.gguf
  tts/MiniCPM-o-4_5-projector-F16.gguf
  token2wav-gguf/encoder.gguf
  token2wav-gguf/flow_matching.gguf
  token2wav-gguf/flow_extra.gguf
  token2wav-gguf/hifigan2.gguf
  token2wav-gguf/prompt_cache.gguf
  voice-frontend/campplus.onnx
  voice-frontend/speech_tokenizer_v2_25hz.onnx
```

已有文件优先通过 SHA256 复用。若使用 Hugging Face CLI 下载，需先在专用环境安装 `huggingface_hub`；不要因此替换主程序依赖。

```bash
hf download openbmb/MiniCPM-o-4_5-gguf --revision db25077c33951fe163b42986fba0132e279872a2 --include 'MiniCPM-o-4_5-Q4_K_M.gguf' 'audio/*.gguf' 'vision/*.gguf' 'tts/*.gguf' 'token2wav-gguf/*.gguf' --local-dir /absolute/models/MiniCPM-o-4_5-gguf
```

国内网络可为同一命令设置 `HF_ENDPOINT=https://hf-mirror.com`，但下载后必须按 lock 的 SHA256 校验，不能仅依赖文件名或镜像元数据。

**原生音色（2026-10-07 修复）**：组合补丁将指定 TTS 参考音转成本地声纹、token 与 mel 条件，加载到 C++ Token2Wav。依赖新增 onnxruntime 1.24.4 / kaldi-native-fbank 1.22.3，已纳入 Gateway 安装及导入自检；不加载完整 torch 模型。参考音要求 1–30 秒、单一清晰声音。先完成本节的独立资源安装与自检；模型只存放在仓库外。运行时不下载、不发云端，失败不默默使用默认音色。

在 GGUF 下载阶段之后运行以下安装命令。`--model-dir` 应为上文实际 GGUF 目录下的 `voice-frontend` 子目录；两个官方 ONNX（合计约 524MB）的 revision / SHA256 已记录于 backend.lock.json，国内 HTTPS 镜像失败回退官方并验证哈希。自检用项目参考 WAV 生成条件，不开启或播放设备。

```bash
.cache/m0/venv/bin/python new_computer_download/prepare_native_voice.py --model-dir /absolute/models/MiniCPM-o-4_5-gguf/voice-frontend --download-models --self-test
```

已安装旧 loopback 补丁的后端，应在确认源码只有该旧补丁时撤销它，再应用新的完整组合补丁并重新构建；不同时叠加两份补丁、不重置未知源码修改。启动器会核对最终完整 diff，不能只更新 Python 客户端。新资源安装完成后再执行第 6 节预检。官方 GGUF 文件与哈希保持不变。

<a id="gateway-preflight"></a>

### 6 预检与启动

回到 J.A.C. 根目录，替换以下三个目录参数。预检验证固定 commit、模型哈希和端口，不启动服务。

```bash
.cache/m0/venv/bin/python new_computer_download/start_m0_backend.py --demo-dir /absolute/backend/MiniCPM-o-Demo --engine-dir /absolute/backend/llama.cpp-omni --model-dir /absolute/models/MiniCPM-o-4_5-gguf --verify-sha --preflight
```

使用同样路径启动。新克隆没有 config.json 时，脚本创建禁用会话录制的配置；已有配置不会被覆盖，必须设 `recording.enabled=false`。Ctrl+C 回收脚本启动的进程。

```bash
.cache/m0/venv/bin/python new_computer_download/start_m0_backend.py --demo-dir /absolute/backend/MiniCPM-o-Demo --engine-dir /absolute/backend/llama.cpp-omni --model-dir /absolute/models/MiniCPM-o-4_5-gguf
```

端口均只监听 127.0.0.1：Gateway 8006、注册接口 8007、Worker 22400、C++ 引擎 22500。运行日志位于已忽略的 `output/m0/`。

### 7 协议与原生语音探针

在第二个终端、J.A.C. 根目录运行。参考 WAV 通过 voice 字段转换成 16k float32 PCM；不需要 .pt、NVIDIA GPU 或系统语音引擎。以下探针只发送仓库已有音频文件，不打开麦克风、摄像头或扬声器。

客户端在开启设备前验证 `session.created.voice_conditioning` 中的参考 PCM 哈希；旧二进制未提供确认时明确拒绝。生产 Gateway URL 仍为 video 模式，文件回放验证该路径时应附测试 JPEG。`--require-audio` 只检查原生语音存在，听感相似度需另外试听；技术验证记录见 HISTORY.md 附 A4。

```bash
.cache/m0/venv/bin/python verify_duplex.py --mode audio --audio /absolute/中文提问.wav --voice voices/silverwalf_voice.wav --chunks 25 --require-audio --require-realtime
```

报告保存在 `output/m0/probe.json`，只包含计数和耗时，不保存原始媒体或对话文本。若用视频模式，可加 `--image /absolute/640x480.jpg` 发送测试帧。

输入文件应包含清楚的中文提问。探针默认先发 4 秒静音，覆盖后端启动保护期，再顺序发送输入，剩余时间补静音；总时长不足会明确失败，不会截断语音。`--require-realtime` 在耗时缺失或 P95 不低于 1 秒时失败，不因协议通了就认定性能通过。

经明确同意并戴好耳机后，可进行 40 秒真实设备测试；此命令会开启设备且自动停止，不录制或上传。

```bash
.cache/m0/venv/bin/python verify_live_duplex.py --consent-devices --seconds 40
```

可以用 `--input-device`、`--output-device` 指定本机 SoundDevice 编号。macOS 首次摄像头授权在启动主线程完成，后台线程只负责读取与编码；若系统弹窗出现，请先确认授权。报告保存在 `output/m0/live-probe.json`。

已明确同意 30 分钟设备长测并戴好耳机后，运行：

```bash
.cache/m0/venv/bin/python verify_soak_duplex.py --consent-devices
```

长测保持同一组后端常驻，8 段各上行 225 秒，累计 1800 秒；初始化、尾部播放与段间设备释放重开使总墙钟时间略长于 30 分钟。每段有 4 秒启动保护静音，不恢复上段对话上下文，因此该测试不等同于无缝常开客户端验收。`--monitor-pid` 可重复指定后端 PID，报告含每 30 秒健康/RSS 样本；默认保存至已忽略的 `output/m0/soak-probe.json`，不含原始媒体或对话文本。验收检查逐段 P95 < 1000ms、原生音频收播一致、设备状态异常为零、全部清理与后端健康；安静段不要求模型强制发言，但全程必须收到原生音频。

只需两段验证时，可使用 `--seconds 450`：自动均分为两段各 225 秒；两段通过不会设置 `soak_30min_verified=true`。

离线测试：

```bash
.cache/m0/venv/bin/python -m pytest tests/test_m0_duplex_probe.py tests/test_m0_backend_launcher.py tests/test_m0_live_probe.py tests/test_m0_soak_probe.py tests/test_gateway_client.py tests/test_gateway_desktop_runtime.py tests/test_gateway_gui_restart.py -q -o addopts=
```

### 8 验收与后续迁移

M0 已根据真实模型/设备验证与 boss 明确确认标记通过，30 分钟长测免测。报告中的 `processing_p95_ms=null` 仍不能视为实时性能通过；已执行的数据和用户验收决策分别记录。

2026-10-06 已完成 40 秒真机测试、10 次启停与两段各 225 秒验证；boss 已确认效果良好并接受 M0。两段累计上行 450 秒、P95 678.662/891.148ms、原生音频收播各合计 176.2 秒；音频队列峰值 1、播放队列峰值 3、设备异常均 0，16 次健康采样通过。原始报告保持实测范围，30 分钟未测但已由用户豁免，不再作为进入 M1 的前置阻塞项。

固定 Gateway 视频会话 300 秒、音频会话 600 秒。现有客户端会受控轮换并重新注入有界上下文；旧 /ws/duplex 页面不作为当前客户端协议依据。

M1 采集层、原生播放、GUI 预览与手动启停已于 2026-10-07 获 boss 真机验收，反馈为「这次完全正常」。专项回归 57 项通过；这不增加未测的长测时长或循环次数。M2b 已接入并行 VAD/Whisper 与 Gateway 明确系统任务，见第 12 节；原生结果播报与 ChromaDB 长期记忆已接入，真实 OpenClaw 尚未接入。Qwen 继续使用 LM Studio 127.0.0.1:12345；基础听看说无需加载 Qwen 或启动云端。


### 9 M1 生产入口

在独立 Python 3.11 环境打开 Gateway GUI，可直接在界面中启动后端：

```bash
.cache/m0/venv/bin/python main.py --gateway --gui
```

首次使用本地语音时，在[原生界面](#mac-workbench)的「设置 → 语音服务 → 后端路径设置」中选择固定 Demo、已编译的引擎和仓库外模型目录，可开启模型 SHA256 校验。Qt 兼容界面的入口在「设置 → 连接 → 后端路径设置」，设备刷新按钮在实时画面下方。配置仅保存在忽略的 `.cache/gui/backend.json`，也可设置 `JAC_DEMO_DIR` / `JAC_ENGINE_DIR` / `JAC_MODEL_DIR`。

点击顶部「启动后端」并等待就绪。在设置中选择 Mac 麦克风、增益、摄像头编号和 5–10 fps 预览，配置转写、Whisper、参考 WAV、本机服务、5–240 秒会话轮换和重连次数。启动前调整，运行时锁定。默认 640×480，每秒上行一帧。打开工作台和启动后端均不开始采集，戴好耳机后点击「启动语音」才打开设备。启动期间可取消，停止后端或退出时先结束语音再回收自己启动的进程。外部服务仍由原启动者管理。`main.py --gui` 和 `python -m src.omni --gui` 同样可用。

如果仅需终端中的语音交流：

```bash
.cache/m0/venv/bin/python main.py --gateway --consent-devices
```

可加 `--input-device` / `--output-device` 绑定内建麦克风与耳机。默认每 240 秒上行后暂停设备、重建会话并重注入参考音和有限上下文，Ctrl+C 清理设备；后端由独立启动器管理。统计报告在已忽略的 `output/m1/`，不保存媒体或对话文本。

无需设备的文件回放可使用 `--input-file`、可选 `--image-file`、`--session-seconds` 和 `--sessions`；每个会话回放同一测试文件，先补 4 秒启动静音，不将接收到的原生音频播放出来。文件验证不能替代新生产 GUI 的真机听感验收。

### 10 在 VS Code 中启动 GUI

打开 J.A.C. 项目文件夹。按 `Cmd+Shift+P` → `Python: Select Interpreter` → `Enter interpreter path`，选择项目内 `.cache/m0/venv/bin/python`，不要选择系统 `python3.11` 或旧 `.venv`。已选择过解释器的工作区需要手动切换一次，单改 `python.defaultInterpreterPath` 不会替换已缓存的选择。

本机已在忽略的 `.vscode/launch.json` 配置「J.A.C. · Gateway GUI」：明确指定项目解释器、`main.py`、`--gateway --gui`、工作目录与集成终端。在「运行和调试」中选择该配置，按 F5 启动；GUI 默认设备许可，戴好耳机并点击「启动语音」后开始采集。固定后端可通过 GUI 的「启动后端」按钮启动，也可独立运行。

新机器的 `.vscode/` 不随 Git 分发，完成第 2 节安装后即可右上角「运行 Python 文件」直接运行 `main.py`：无参数默认 GUI，脚本在导入 numpy/Qt 前优先切换到已安装的项目 Python 3.11 环境，无需在系统环境重复安装依赖。项目环境损坏或错误版本会明确报错，不自动下载或重装；未安装时先完成第 2 节。F5 调试仍按上述方式选定项目解释器，避免跨解释器重启丢失调试连接；调试配置类型为 `debugpy`，`--gui` 可保留。终端模式仍用 `--consent-devices`，文件模式仍用 `--input-file`；`python -m src.omni` 保留显式参数的模块入口。

### 故障排查

**单独检查 Mac 麦克风或摄像头。** 先停止语音，以下两条命令分别需要授权，均不保存媒体或联网。麦克风按 Gateway 的 48 kHz 单声道输入参数检查四秒电平和溢出，可加 `--input-device` 指定编号。

```bash
.cache/m0/venv/bin/python mic_check.py --consent-devices
```

摄像头只预览指定编号，按 Q 或 Esc 退出。USB 手机后摄请在工作台检查。

```bash
.cache/m0/venv/bin/python src/capture/camera.py --consent-devices --camera 0
```

- 在 macOS 上同时导入 OpenCV 和 PyAV 时，可能看到 `AVFFrameReceiver`、`AVFAudioReceiver` 重名警告。分别检查安装自检的退出码和实际音画。请保留完整错误日志，避免手动删除包内动态库。
- `git rev-parse HEAD` 返回 128 /「后端源码目录缺失或 Git 仓库不完整」：核对「后端路径设置」中的 Demo/引擎目录。目录存在不代表源码完整；如果是临时目录，按第 3–5 节在长期目录重新克隆锁定 commit、应用完整组合补丁并编译，补齐音色前端；保留并核验现有大模型，不跳过 Git/SHA 校验。第 6 节预检通过后，再保存 GUI 路径并重开窗口。此错误属于本机安装损坏，不撤销已有 M0 用户验收。

- 停止后画面两侧残留、第二次启动报 RuntimeError / session_failed：2026-10-07 已完善整控件清屏与关闭握手，boss 已确认真实 GUI 恢复正常。旧客户端会过早断链；固定版本上游还会在 C++ 清理完成前报告关闭。手动停止现先停采集、保留 8 秒接收尾窗，等待关闭确认与连接关闭，再冷却 1 秒；GUI 显示「停止中…」并禁用启动，约 9 秒后恢复，超时则提供「重试停止」。退出窗口同样等待清理，不强制结束进程。旧版本升级时须先重启已受影响的后端，再按第 9 节重开 GUI；无需重装依赖或模型。该收尾窗口是固定版本兼容处理，不代表上游竞争或长期稳定性已验证。
- 模型 SHA256 不符：保留原文件，检查是否有匹配的备份或重新下载固定 revision。禁止仅改文件名绕过校验。
- queue_done 超时：检查 Worker 已注册、三个健康接口正常，以及 output/m0 下的日志。
- 无 audio 增量：原生 TTS 验收尚未通过，检查全部 Token2Wav / TTS 模块和参考音。
- 中文字体异常：DOCX 使用显式东亚字体；如 Windows 缺少字体，安装对应字体后再检查页面渲染。Python 和 Markdown 文件统一 UTF-8。
- 依赖冲突：当前运行环境为 Python 3.11 `.cache/m0/venv`；根 `requirements.txt` 直接引用 `requirements-m0.txt`。旧依赖快照和根目录 ffmpeg 已退出安装清单。兼容选项 `--only ffmpeg` 只检查 Gateway 中的 PyAV，`--only embed` 使用与 `--only memory` 相同的固定资源。原生音色前端新增 onnxruntime / kaldi-native-fbank；已有机器须更新当前清单并安装 voice-frontend 资源、重新应用组合补丁和构建后端。安装器默认 Gateway，原 `.venv` 保留但不作为主程序环境。

### 11 M2a：独立 Qwen 只读任务与文件验证

This independent check needs a Qwen4-compatible LM Studio with a 15000-token context and the exact loaded instance `qwen/qwen4-35b-a3b` at `http://127.0.0.1:12345`. It uses the existing Python 3.11/httpx environment, opens no devices, and does not connect Gateway voice escalation. Reports stay under ignored `output/m2/qwen/`.

在支持 Qwen4 的 LM Studio 中以 15000 token 上下文加载 `qwen/qwen4-35b-a3b`，启用本机 `http://127.0.0.1:12345`。安装器已增加大脑模块导入自检，无新依赖或模型下载阶段；不能用“清单第一项”替代目标已加载实例。探针仅查询时间、电池、CPU、内存，结果是本机 UTF-8 Markdown 文件，不开启设备。

从项目根执行默认三项验收（macOS/Linux）：

```bash
.cache/m0/venv/bin/python verify_toolcall.py
```

显式只读任务示例，仍仅允许系统状态查询：

```bash
.cache/m0/venv/bin/python verify_toolcall.py --url http://127.0.0.1:12345 --model qwen/qwen4-35b-a3b --task "查询电脑状态并生成中文报告"
```

Windows 的独立大脑入口使用其项目解释器（不代表 Metal 后端已在 Windows 验收）：

```powershell
.cache\m0\venv\Scripts\python.exe verify_toolcall.py
```

成功以退出码 0 和 `verification.json` 的 `passed=true` 为准；失败退出码 2，失败报告保留，不能只看模型回复。默认三项还核对回答保留真实工具数值；自定义 `--task` 只证明执行/交付，数值核对标为未做。Ctrl+C 取消在途 HTTP 与后续工具/文件发布，已开始的只读系统查询按自身超时返回。单次 HTTP 上限 90 秒，整个任务 120 秒，最多 4 轮。日志/报告不加入 Git，未请求任何模型或测试媒体上传。

普通聊天 SSE 与独立 agent 文件输出分别处理；不把思考正文当答案、截断输出当成功，也不重复生成已经完成的回答。生产语音链路见第 12 节，独立探针只验证自己的调用结果。

### 12 M2b：并行转写与 Gateway 系统任务

The default Gateway install now prepares the pinned multilingual Whisper small resources outside the repository and runs a CPU process self-check. Runtime transcription is offline. CPU VAD/Whisper and Qwen run beside the existing audio stream; the CLI/GUI open no second microphone. The user confirmed successful live voice-task text results on 2026-10-08. Native speech feedback is now connected through the updated, registered C++ patch; rebuild existing installations before enabling tasks.

The later battery-response fix is client-only: restart the GUI. With transcription enabled, ordinary replies wait for classification; system requests use verified task speech. Failed or unmatched recognition explicitly reports no query. The GUI and report expose actual tool arguments, query time and raw evidence. Conversation gains transcription latency; input keeps streaming, while a transcription fault pauses unverified speech until restart.

当前安装器默认安装 CPU 转写依赖，并下载锁定的 Whisper small 四项资源（约 487MB，仓库外 `~/.cache/jac/models/whisper-small`），逐文件 SHA256 和纯 CPU 自检通过才报成功。运行期不下载，不发送云端。下载采用 HTTPS 镜像/官方回退，持续过慢会切源，失败保留明确结果。根依赖和固定独立清单已同步，历史 requirements_fixed 不用于主程序。

从项目根更新安装并自检：

```bash
.cache/m0/venv/bin/python new_computer_download/setup_new_computer.py --only gateway
```

仅安装依赖、暂不准备模型时：

```bash
python3.11 new_computer_download/setup_new_computer.py --only gateway --skip-transcription-model
```

只准备或修复转写资源时：

```bash
.cache/m0/venv/bin/python new_computer_download/prepare_transcription.py --download-models --self-test
```

新机器可指定仓库外目录，GUI 参数中填写同一目录，或设置 JAC_WHISPER_MODEL_DIR。默认 GUI 已启用“本地转写与电脑任务”；缺少/损坏模型明确拒绝开始采集，可先关闭该项运行基础听看说。LM Studio 要按第 11 节加载精确 Qwen，默认本机 12345；大脑不可用时任务明确失败，感知继续运行。运行中设置锁定，下次启动生效。

启动 GUI：

```bash
.cache/m0/venv/bin/python main.py --gateway --gui
```

GUI 内先启动后端再启动语音，戴耳机。第一轮使用明确短句：“查询电脑状态”“查一下电池电量”“查询本机当前时间”“生成一份系统状态报告”。界面应出现独立用户转写、大脑任务状态和可打开的真实报告。报告含该条任务转写及实际工具证据，仅在本机 output/m2/qwen/；一般转写只在内存，音视频不落盘。完成的单项查询会通过现有原生音色播报实际工具证据，综合报告播报完成提示。完整结果仍保留在界面和报告；文件探针只收不播放，听感单独验收。

2026-10-08，boss 反馈“测试成功，能正常输出文字结果”，真机语音任务文字结果按用户反馈验收通过。此次未新增具体指令、次数、时长、延迟或报告内容核对记录，音色听感仍单独确认。原生任务结果播报已接入；依赖版本与模型不变，旧后端需按下方步骤更新补丁并重新编译。

旧安装升级原生播报：先在 GUI 点击“停止后端”并等待清理完成，再关闭 GUI。已保存后端路径的机器从项目根执行：

```bash
.cache/m0/venv/bin/python new_computer_download/update_native_backend.py --build
```

更新器核对固定 commit，只接受登记的旧音色补丁、当前完整补丁或干净源码。陌生改动不会覆盖；新补丁应用失败恢复原补丁。它不改模型或下载依赖。未保存 GUI 路径时先通过“后端路径设置”选择引擎目录；新机器仍按第 4 节应用最新完整组合补丁构建。构建后重新打开 GUI，先启动后端再启动语音。旧二进制缺少 `task_speech=1` 确认时，任务模式在开启设备前明确拒绝启动。

原生结果播报只排一个短句，等待助手聆听、用户静音和播放空闲；等待 20 秒或已发 30 秒超时、会话剩余不足 15 秒时跳过，文字报告保留。任务 PCM 仍为 24k float32，复用原播放流及同一参考音；停止/重连取消剩余任务音频。GUI“结果音频已接收”确认字面文本及音频传输，不等于人工听感通过。

2026-10-08 电池抢答修复只修改客户端，不需要再次编译后端：关闭并重新打开 GUI。启用“本地转写与电脑任务”，戴耳机，等正在播放的语音结束后说“查一下电池电量”。界面应先显示确认的用户原话，再显示“大脑 · 工具已返回实际结果”、`get_system_info`、查询时间及真实百分比，随后生成报告并播报证据。只出现 J.A.C. 自称“正在查询”或一个数字不能证明工具已调用。

开启本地转写时，常规回复等待 VAD/Whisper 判定。系统请求丢弃感知模型的抢答，只有明确匹配且通过校验的指令能派发。桌面指令与实际播放重叠时仅出现语音提醒，等说完再重说。问候、普通回采和手机问答不会显示查询失败。若转写服务异常，音画上行保留，未核验的播报暂停，停止语音后重新启动。已交给声卡的音频块无法撤回。实际工具回执、参数和时间可在「后台任务」里的对应报告中核对。

VAD 累计有声不足 300 ms 的短候选、重复片尾套话和人声不足片段静默丢弃。部分完整句的低置信度原因只记入「连接日志」，连续失败十秒内最多一次，成功转写重置。它们属于独立的语音片段，不会覆盖已确认的对话。工具白名单和置信度门槛不变。

仅基础听看说的完整命令：

```bash
.cache/m0/venv/bin/python main.py --gateway --gui --no-transcription
```

终端设备入口仍需显式授权：

```bash
.cache/m0/venv/bin/python main.py --gateway --consent-devices --transcription
```

Windows 使用 .cache\m0\venv\Scripts\python.exe 替换解释器；CPU 子进程强制 UTF-8 管道，Qt 保留中文字体回退。但本轮仍只在 Apple Silicon 实跑，不宣称 Windows Metal 后端已验收。

本机安装器已实跑通过：依赖/主进程隔离检查、四项资源 SHA256 与 CPU 就绪自检。真实固定后端 60 秒合成文件联调交付唯一系统报告，设备未打开；这不代表真机识别质量或长时性能已验收。

VAD 在线程以 30ms 判定，至少 300ms 有声和 600ms 句末静音；12 秒长句不会截成多个指令。低置信度、播放期间讲话、过期结果、否定/转述或未支持的复合任务不执行；忙碌时不排队旧任务。桌面语音重连会取消尚未派发的单步指令。手机端已受理的后台工作继续运行，语音恢复后可查看任务进度。旁路积压或异常会提示重启。持续上行不会靠丢弃用户语音追赶。


### 13 通用联网搜索与独立验收

本轮复用既有 `httpx==0.28.1` 和标准库，没有新增依赖、模型、密钥或后端编译步骤；安装器离线导入自检新增 WebSearchClient 与 verify_web_search。仅重开 GUI 即可加载代码。LM Studio 继续加载第 11 节的精确 Qwen，Whisper 按第 12 节准备。

GUI 启动后启用“本地转写与电脑任务”，戴耳机，等助手播放结束，再说“上网搜索上海明天的天气”或“联网查询 Python asyncio 官方文档”。应看到确认的用户原话、真实 search_web 查询、来源链接和正文读取状态，再生成报告和原生结果音频。原生播报技术完成确认不替代人工听感。天气请指定城市/日期；其他信息请使用“上网搜索…”或“联网查询…”的明确说法。

独立网络检查在项目根目录执行，不启动设备或 Qwen：

```bash
.cache/m0/venv/bin/python verify_web_search.py --query "上海明天天气" --search-only
```

真实 Qwen + 搜索 + 文件闭环另执行：

```bash
.cache/m0/venv/bin/python verify_web_search.py --query "上海明天天气"
```

退出码 0 与 output/m2/search/verification.json 的 passed=true 表示搜索、至少一页正文、相关来源摘录和对应阶段文件交付通过（search-only 不校验回答）；不代表已核实所有来源的事实真实性/时效/相关性，也不代表真机听感。来源未读、查询无结果或网络验证失败明确显示失败，Ctrl+C 取消在途网络/大脑与报告发布。生产联网报告保存在 output/m2/qwen/，仅用户点“打开最新报告”才打开文件。

默认国内必应 RSS、失败再试固定全球入口，无密钥。入口并非保证长期稳定的公开 API；国内网络或来源网站限制会造成失败，不自动绕验证码，不用过期缓存冒充实时结果。来源只读静态 HTML/文本，不支持需要登录/JavaScript 才能显示的内容或 PDF。禁止私网/本机/非标准端口，IPv4 DNS 固定公网 IP 并保持证书验证，环境代理不继承；DNS 被代理改为私网假 IP 时会拒绝访问。最多 5 条链接、3 页正文、25 秒网络总时限、单页 6 秒、512KiB 字节及 3500 字正文上限。

仅本句查询关键词和来源页面 GET 出网，不发送历史对话、原始音视频或参考音。固定规则分隔天气词/文档词，原话与实际搜索词均记录；目标天气日期与英文具体词先筛选候选。Qwen 只选择已读段落编号，程序逐字核对再交付，首版不接受自由生成的联网事实/链接/发布时间，也不提供自由改写/翻译。程序保留原文不等于确认网页说法真实或相关；实时问题仍需核对来源的城市、日期、发布时间。报告与合成验证产物由既有 output/ 忽略规则排除。

### 14 天气查询纠偏与视觉问句复测（2026-10-09）

只需关闭并重新打开 GUI；无新增依赖、模型下载或后端编译。安装器自检同步核对完整天气指令解析。可说“帮我上网查询明天海口的天气”或“让我上网查一下明天海口的天气”，GUI 的实际搜索词应为“海口天气”，正文仍筛选用户要求的日期。仅说“帮我上网查寻明天的天气”会追问城市；请按提示说完整地点和日期，例如“海口明天的天气”。“插一下天气”不执行搜索。来源失配不会读取无关正文，未取得答案时明确显示“未取得答案，查询记录已保存”，不播报查询已完成。

独立真实验证（不打开设备）：

```bash
.cache/m0/venv/bin/python verify_web_search.py --query "明天海口的天气"
```

问物品或品牌时只答所问，看不清时应说明无法辨认。明确询问「你看到了什么」仍可描述画面。未确认的短视觉问题只取同一段 PCM 补前导静音后再识别两次。两次都通过原门槛且与原候选的问法及对象一致才可恢复。工具指令不走这条复核路径。排查时分开看「对话记录」的已确认内容与「连接日志」的识别诊断。


### 15 受限本地电脑任务（2026-10-17 更新）

使用原 Python 3.11、Whisper 与已加载精确 Qwen；没有新增依赖、模型下载或后端重编译步骤。安装器增加本地任务导入/解析自检。关闭并重新打开 GUI，开启“本地转写与电脑任务”；戴耳机，在助手播放结束后说完整指令。

- “打开计算器”“打开Safari”：应用白名单为 macOS Safari、日历、备忘录、计算器、文本编辑、Adobe Lightroom Classic（Lightroom 别名指向 Classic）。支持“打开电脑上的Lightroom软件”；明确未知本机应用不会降级搜索网站。GUI 区分启动请求提交与已检测到进程运行，后者不代表窗口在前台。
- “打开B站”“打开B站网页”“打开Python官网”：支持百度/GitHub/Python/B站（哔哩哔哩/bilibili）固定名称及网页/网站/官网/官方网站修饰，兼容繁体，或保留完整路径、参数和标点的 HTTP(S) 网址。未预设站名通过第 16 节的自动解析流程，不由模型猜域名；明确应用请求不改成网站。只确认交给默认浏览器，不核验页面是否加载；使用浏览器现有网络/登录设置，不能套用 `search_web` 抓取器的隔离保证。
- “在下载目录查找文件名包含报告的文件”：可指定桌面、下载、文档或主目录内具体非隐藏子目录完整路径。只查名称、不读正文、不修改文件，路径和关键词按确认转写原样匹配；繁简字或同音与实际文件名不一致时请按 GUI 原话纠正。缺目录只追问，须重新说完整指令；部分扫描有明确标注。

Qwen 仅能按本句调用一次对应工具，不能扩大路径或改写目标。未知目标、否定、转述、复合操作、低置信度、过期/重叠语音和忙碌时的新任务不执行。停止/重连取消等待及后续派发，已交给系统的动作不自动撤回。实际结果和状态来自工具证据；GUI 提供真实记录入口，生产文件留在忽略的 `output/m2/qwen/`。

独立真实验证需要 Qwen 已加载；以下命令会实际打开计算器，但不打开采集/播放设备。从项目根执行：

```bash
.cache/m0/venv/bin/python verify_local_tasks.py --task "打开计算器"
```

以下命令会实际将 B站网页交给默认浏览器：

```bash
.cache/m0/venv/bin/python verify_local_tasks.py --task "打开B站网页"
```

以下命令只搜索下载目录的文件名：

```bash
.cache/m0/venv/bin/python verify_local_tasks.py --task "在下载目录查找文件名包含报告的文件"
```

独立记录在 `output/m2/local/`，`verification.json` 保存实际 status；submitted 仅表示启动请求提交，partial/failed 不算独立验收通过。文件搜索限 20 结果、60000 条目、20 层、4 秒扫描/7 秒硬等待；隐藏项和链接跳过，POSIX 逐级 NOFOLLOW。Windows/Linux 保留搜索和网址交接代码，应用白名单仅 macOS，其他平台未实测；管道与文件均 UTF-8。

本机三类独立真实 Qwen 任务及三段各 70 秒合成语音（计算器、百度官网、文件搜索）→ 原生播报闭环已通过；后者未录制或播放真实设备，仍须实际语音体验验收。`verify_gateway_tasks.py` 现在会真实执行测试音频中已支持的本地动作，请只回放明确要执行的测试指令。


### 16 通用站名自动解析（2026-10-17）

复用当前 Python 3.11/httpx/精确 Qwen，无新依赖、模型、服务或后端编译；重新打开 GUI 加载客户端修改。生产语音可说“打开小众软件”“打开少数派”等未预设名称。明确目标自动打开，歧义或证据不足显示候选；点击或在 60 秒内说“打开第一个网站”，也可说“取消网站选择”。选择绑定当前任务和会话，不跨停止、重连或新任务恢复。

动态缓存位于忽略的 `.cache/sites/resolutions.json`；证据匹配有效 7 天、用户确认有效 30 天，最多 128 条，命中仍核对首页终点，域名变化重新解析。可说“重新查找小众软件网站”“忘记小众软件的网站地址”“清除网站缓存”，或点击 GUI 清除按钮；只管理动态映射，不删除源码内常用站名快捷入口。网络/模型/缓存均在后台，网页资料不授予执行权限；自动解析只直接打开唯一 HTTPS 证据候选，HTTP 候选可由用户明确选择。搜索仅发送站名，不附音视频或历史对话；国内入口失败或完整站名失配时再试全球入口，两次失配不会读取无关站点或打开浏览器。

以下独立命令只搜索并由真实 Qwen 判断，不打开浏览器或采集/播放设备：

```bash
.cache/m0/venv/bin/python verify_website.py --name "小众软件"
```

以下命令会实际将唯一核验结果交给默认浏览器；有歧义时只返回候选：

```bash
.cache/m0/venv/bin/python verify_website.py --name "小众软件" --open
```

独立报告、候选和探针缓存留在忽略的 `output/m2/websites/`，生产报告仍在 `output/m2/qwen/`。只解析的 `resolved_only` 不代表已打开；`submitted` 仅代表系统接收请求。站名身份线索不是所有权认证；验证码、网站未收录、同名或搜索接口异常仍可能需要选择/补充网址。现用必应 RSS 不保证长期可用，SearXNG/DDGS 已评估但未作为本轮依赖安装。固定后端、转写模型和安装阶段不变，安装器离线自检已覆盖新模块与路由。

### 17 JACBrain Agent 独立原型

首版独立环境支持 **macOS 14+ Apple Silicon、Python 3.11**。官方 SDK 和运行时同为 `0.2.1rc2`，对应 `dsh-v0.2.1-rc.2` / commit `687f282e8625c6b8d11ff58211a90524be2e4317`；固定 wheel 与插件 SHA256 在 `agent.lock.json`，依赖在 `requirements-agent.txt`。纯 MJS 插件直接由捆绑运行时加载，无需系统 Node/pnpm、源码构建或额外模型下载。Windows/Linux 暂未开放这一安装阶段。

在项目根目录安装；默认清华镜像，失败回退官方 PyPI，下载和离线安装均强制 SHA256 校验。其他机器应先进入其自己的项目目录。下列命令从仓库根目录逐条执行。

```bash
python3.11 new_computer_download/setup_new_computer.py --only agent
```

只检查安装与插件加载，不请求模型或设备：

```bash
.cache/agent/venv/bin/python new_computer_download/prepare_agent.py --self-test
```

先在 LM Studio 加载精确 `qwen/qwen4-35b-a3b`，上下文设为 15000 token，端口为 12345。项目默认请求 high 思考档。探针读取实际上下文，拒绝未加载、模型不符或未声明视觉、工具或所选思考档位；不自动换模型。首版每份输入最多 768 UTF-8 字节，仅接受工作目录内单个文件名，拒绝链接与越界路径。

请先在忽略的 `output/agent-fixture/` 建立示例工作区，放入 `before.txt` 和 `after.txt` 两份简短的 UTF-8 文本。运行后会生成新报告目录，Ctrl+C 可取消：

```bash
.cache/agent/venv/bin/python verify_agent.py --workspace output/agent-fixture --before before.txt --after after.txt
```

其他机器请提供自己的两份文本，再将上述 `--workspace` 改成实际目录、文件名改成真实名称。工具只读输入、生成差异和提交内存草稿；报告由程序验证输入哈希、真实工具证据、取消及运行时关闭落盘确认后，原子发布到 `output/agent/<task_id>/`。摘要标注模型生成，逐行差异由程序生成。默认总限 120 秒、最多 8 次模型请求/8 次工具调用，首版单任务串行；思考、超预算或缺证据明确失败。

`--inspect-session` 只恢复历史检查，不向模型发送提示、不重放动作。当前本机已完成任务的恢复示例：

```bash
.cache/agent/venv/bin/python verify_agent.py --inspect-session jac-e2faa994777c4217aa51ab3c19bc9eb5
```

运行状态/完整会话/失败记录仅本地存于 `.cache/agent/runs/`，原生缓存通过 `PKG_NATIVE_CACHE_PATH` 放入 `.cache/agent/native-cache/`，不改用户 HOME。默认 shell、文件系统、云端、遥测插件未启用；子进程不继承云密钥或代理。关闭时显式核对官方 shutdown，避免把未落盘会话误报为可恢复。中断后不自动续跑，先检查任务记录和实际报告；完成状态以报告证据为准。

三组独立真实 Qwen 文本任务和历史恢复已通过。2026-10-20 生产语音/GUI 已迁移到统一 JACBrain/Harness：`--only gateway` 也会准备 `.cache/agent/venv`，已有安装运行上方 `--only agent` 即可补齐。启动语音前检查 Python 3.11、全部固定包版本和两个插件哈希，缺失或不符明确失败，不自动下载或回落。主进程不导入 SDK；Gateway 依赖、MiniCPM 模型哈希/上游 commit/协议及日常启动命令不变。原生回归修复了任务汉字跨 decode 被替换成“�”的问题，组合补丁与旧版本升级摘要已登记。已有安装除 Agent 环境外还须关闭后端，再执行以下更新构建；只接受锁定 commit 的干净源码或登记旧补丁，不覆盖未知修改。

```bash
.cache/m0/venv/bin/python new_computer_download/update_native_backend.py --build
```

更新器默认读取 GUI 保存的引擎目录。新机器按前文应用最新完整补丁构建即可。合成文件已用于原生链路和短时同跑验证，真人设备听感和长时稳定性仍分别验收。

通过当前生产接口检查系统查询，不打开音视频设备：

```bash
.cache/m0/venv/bin/python verify_brain_tasks.py --task "查一下电池电量"
```

生产报告保存到 `output/m2/qwen/`，统一任务来源、授权和调用证据在 `.cache/agent/runs/<task_id>/`。探针的应用/网址指令会实际执行；网站候选确认只能回到原语音/GUI 会话。只读查询有界多回合，单动作提议登记后由官方 pre-step 钩子暂停，运行时 blocked 为预期提议状态；工具实际执行结果才决定 completed/submitted 等业务状态。停止/重连取消旧任务与播报，不支持跨轮换续跑。实际输入、会话、报告、模型与规划 DOCX 均不提交 Git。三层架构、长期记忆与末期提醒顺序保持。


### 18 真人反馈修复复验（2026-10-22）

**本轮可靠性追加**：当前完整补丁还修复了强制聆听跳过异步配对处理的输入滞后/队列堵塞，并移除双工 TTS 重复 audio BOS。已有安装仍使用本节的更新构建命令，无新增依赖、模型下载或端口。短间隔合成追问已能承接并展开；35 秒间隔仍沉默，视觉标签细节有误。boss 已确认两条固定测试播报内容完整、无明显停顿、音色接近参考；这是对应样本的试听验收，下文先前反馈保留为历史证据。安装后的离线自检已增加原生回归探针导入，但不会自动运行模型或打开设备。

本轮客户端修复无新依赖或模型下载；原生任务播报另修复字面文本送完后提前重置 TTS 尾段及视频滑窗误清理任务 TTS 缓存的问题。已有安装先停止语音和后端，按下方命令更新完整登记补丁并编译；新机器继续应用当前组合补丁构建。原有 Agent 安装与 10 月 20 日 UTF-8 修复保持。关闭并重开 GUI，保持“本地转写与电脑任务”开启，戴耳机，每句等播放结束再说。

依次复验“你看到了什么”→“再详细一点”、“查一下电池电量”、“上网查询 Python 官方文档”、“打开电脑上的Lightroom软件”。界面转写、工具参数、报告和播报须一致；Lightroom 绑定本机 Adobe Lightroom Classic，不打开网站。若仍出现拆/拍摄等错词，不会用文本替换猜测授权；请根据可见转写重新说完整指令。有限词汇提示不能保证所有英文专名或口音识别准确。

本地 Gateway 普通流式播放默认预缓冲 0.8 秒，同一句补到下一块时无需再次预缓冲。问候和视觉短答等原生音频收齐且校验通过后连续播放，可能比文字晚几秒出声。桌面新话轮可撤销剩余短答。手机开启转写后，明确插话可先暂停原答，回答后询问是否继续。未能立即切换的生成过程仍可能短暂排队。统计中 `playback_prebuffer_waits` 记录开始等待的次数，`playback_resume_gap_events` 和 `playback_resume_gap_max_ms` 记录同一句的续播空档。参考模板仅在内存中压短长静音，原文件不变。音色相似度、蓝牙链路停顿和长回复流畅度仍需戴耳机试听。

普通识别已经放行却 12 秒没有收到模型输出时显示“已识别，暂未收到回复”；转写质量拒绝和与助手播放重叠继续显示各自原因。强制聆听配对修复后的短间隔两轮合成回放已接续并展开，约 35 秒间隔仍未收到追问回复，重复完整问题的对照也出现首问无输出；临时 16384 上下文未稳定恢复而未采用，生产保持 4096。提示实验无稳定改善已撤回，不能将一次短追问成功写成通用上下文验收。未录制当次真实音频时不能仅凭无反应认定上下文丢失。

当前开发机使用以下完整命令更新；默认使用 GUI 保存的引擎目录，不覆盖未登记源码改动。

```bash
.cache/m0/venv/bin/python new_computer_download/update_native_backend.py --build
```

2026-10-23 boss 已确认两条固定播报完整、无明显停顿、音色接近参考，并在更新后的 GUI 确认第一问正常、短追问能接续展开。本轮按该组真人反馈与四次会话同跑验证交付；下面是新机器复验和剩余边界的检查顺序，不要求已完成该项的用户重复验收：

1. 先复验 Lightroom、混合语言指令、停止/取消，以及“你看到了什么”后的短追问；转写通过和真正接续回答分别记结果。
2. 原生播报先核对文字中的数值、状态是否完整读出，再评估停顿和音色相似度。当前漏读疑点和上下文追问未解决前，不据“音频已接收”扩大验收结论。
3. 同跑固定设备、输入句、参考音、模型和参数，分别记录首次任务与后续重复任务；用同一生产入口做空闲、持续听说、工具查询三种阶段，记录任务耗时、处理 P95、上行迟到、缓冲/空档、内存与 swap。已完成四次 240 秒合成生产会话、8 次真实查询/报告/原生接收确认，处理 P95 556.34ms、最大上行迟到 22.55ms、四次正常关闭、清理失败零。播放回调模拟无续播空档，但未打开物理设备；本项不等于真实设备或全天稳定通过，65 秒旧样本也不作长时证据。

### 19 无设备原生可靠性探针

<a id="native-overlap"></a>

先按前文启动固定后端并保持生产语音停止。探针使用内存生成的 640×480 图像和静音块，默认重建两次会话；每次连续 64 个强制聆听步骤超过后端队列总容量，可检测“只排队、不处理”的退化，再核对两条固定测试句的文字、非静音 PCM、样本数和关闭确认。不调用 Qwen 或实际工具，不读取摄像头/麦克风，不播放音频；技术通过不代表发音、完整听感或音色通过。

当前开发机可直接执行：

```bash
.cache/m0/venv/bin/python verify_native_reliability.py
```

额外检查长回答中途接话时，使用下列命令。每次会话的前两句完成后，再送一段固定故事原声。探针在已经收到声音时插问法国首都，验证返回巴黎后旧故事还有后续音频，且各自的编号、文本与样本数一致。`overlap.answer_ms` 只统计已确认问题交给模型到取得文字的时间，不计转写或耳机播放。结果保存在 `output/reliability/native.json`。

```bash
.cache/m0/venv/bin/python verify_native_reliability.py --overlap
```

需要人工试听固定测试句时显式保存生成音频，文件与报告默认留在忽略的 `output/reliability/`，不得将实际测试媒体混入模板目录。此选项不保存任何真实采集媒体。

```bash
.cache/m0/venv/bin/python verify_native_reliability.py --save-generated-audio
```


<a id="wechat-reader"></a>

### 20 开放任务与微信直读

「后台任务 → 任务与资料」支持任务文字、文件选择、目录首层及粘贴正文。直接发布文字任务无需启动语音。留空任务可将资料预留给下一项明确引用它的语音任务。[手机语音任务](#phone-tools)须在工作台另行启用。Mac 本地语音单步指令仍受转写质量、播放重叠、时效、忙碌状态和会话代次保护，重连会取消尚未派发的指令。已受理的长任务按第 21 节独立恢复。取消只阻止后续读取或交付，已发生的界面导航无法撤回。

资料格式：TXT、Markdown、CSV、TSV、JSON、日志、Python、DOCX、XLSX。单文件最多8 MiB，目录只取首层支持文件，最多40份；不追随符号链接，UTF-8/BOM/GB18030严格解码。分页读取的节选不会标成全量总结。基础探针XLSX生成文字单元格，长任务XLSX保留数字/布尔类型，不执行输入公式、宏或外链；公式来源只读缓存值并标注未经重算。文字PDF已支持，旧版DOC/XLS及扫描图片OCR尚不支持。

明确要求 CSV 时，表格工具输出带 UTF-8 BOM 的中文 CSV，处理可能触发公式的文字并回读校验。Excel 仍用 XLSX，Word 使用 DOCX。手机任务按要求逐一核对交付格式，例如“汇总我选的两个 CSV，以 Word 文档的形式输出”只要求交付 DOCX。只要求口答时可直接答复。可以读取文字 PDF，手机任务暂不生成 PDF。

基础探针单次180秒/12次调用；生产长任务分阶段并保留累计预算，见第21节。结果目录为 `output/m2/qwen/<task_id>/`，包含 `report.txt`、`evidence.json` 和实际新产物；可在「后台任务」中打开报告。长回复只提示看文件；短答复可经既有MiniCPM原生链路播报。模型归纳仍可能出错，证据可检查不等于结论自动正确。

微信直读只支持macOS。安装阶段使用已有Apple Command Line Tools构建并本地签名 `.cache/agent/native/JACWeChatReader.app`，不新增Python依赖或下载模型。已移除旧的跨页读取实验入口。已有机器执行以下命令重新核验并构建 Agent 组件，无需重编译 MiniCPM 后端。

```bash
.cache/m0/venv/bin/python new_computer_download/setup_new_computer.py --only agent
```

首次使用需在「系统设置 → 隐私与安全性 → 辅助功能」（部分新版本名为「设备控制和数据访问」）添加并开启 `JACWeChatReader.app`。选择器可用Command+Shift+G输入项目根目录下 `.cache/agent/native/JACWeChatReader.app` 的绝对路径。系统授权须由用户完成；检查不会自动授予权限，也不会继承其他工具的授权。运行时经 LaunchServices 启动同一组件。若升级早期构建后仍显示无权限，可移除旧条目并重新添加同一路径；可能需要触控 ID。当前构建使用稳定本地签名标识，源码哈希和构建自检仍独立核对。

仅检查组件、权限及微信是否运行，不读取消息：

```bash
.cache/m0/venv/bin/python verify_assistant.py --check-wechat
```

在任务中明确写出“微信”和完整会话名，例如“总结微信「完整群名」的已加载消息”。名称带“的”时仍须完整保留，多会话分别加引号；不明确的范围会请求补充。当前会话或当前侧栏中精确同名条目可直接读取，其他会话先在微信打开。程序前后核对标题，只读已加载消息列表；图片、表情、文件附件是占位，未显示的发送者不猜测。比较微信附件正文时先保存附件并通过资料选择器授权。没有发送消息、输入草稿、解密数据库、全量同步能力；有限分页尚待实际历史翻页验收。

纯本地文字/产物验证，无设备、无微信读取：

```bash
.cache/m0/venv/bin/python verify_assistant.py --task "总结资料并生成任务表格" --text "任务：检查设计；负责人：小王；截止：10月28日。"
```

需要转交外部 OpenClaw 的任务只生成 `handoff.json`，状态 `deferred`，没有提交、自动重试或手机发送。`src/brain/agent/cloud.py` 的 `OpenClawAdapter` 仍是预留协议。工作台目前可选的两个[百炼任务大脑](#bailian)使用独立的模型接口和授权流程。


### 21 可恢复长任务与扩展工具

启动工作台后从 `data/tasks/` 恢复任务。打开「后台任务」查看进度与结果，选中具体任务可暂停、继续、取消、移到队首、补充资料或说明、确认刷新已变文件、延长预算和删除已停止的记录。删除记录保留已交付文件。实际资料、聊天、运行时历史和产物均不要提交到 Git。插话、停止语音、重连和关闭任务面板均不暂停已受理的后台任务。退出工作台时保存并停止，未安装系统后台服务。

模型任务和电脑操作串行执行。手机发起的简单天气或本机状态查询可以同时处理，队列最多五项等待。侧栏汇总待处理数量，并行时另列正在处理和排队的数量。每阶段 180 秒、12 次调用，全任务默认 30 分钟有效执行时间、120 次调用。预算到达时暂停，可明确延长。异常退出未核销的阶段最多按 180 秒保守计入，等待用户的时间除外。恢复时复用已保存的微信快照。输入文件改变后须在补充资料中确认刷新，程序不会自动覆盖原文件或重放结果不明的外部动作。

本轮新增固定 `pypdf==6.21.2` 到Gateway依赖及安装自检；原Agent七包、模型和MiniCPM补丁未变。PDF解析为有界子进程，最多8 MiB、150页、100万字、20秒；macOS以父进程内存采样和CPU限额保护，不能声称瞬时内存硬隔离。扫描页明确标注未OCR。Office解压上限16 MiB，表格最多10000行/40列，数值转换失败不会当零；不执行公式或宏。安装器国内镜像失败按已有机制回退官方源。

已有机器更新Gateway依赖和安装自检（也准备Agent组件）；无需重编译MiniCPM：

```bash
.cache/m0/venv/bin/python new_computer_download/setup_new_computer.py --only gateway --skip-transcription-model
```

无设备的持久化任务验证：

```bash
.cache/m0/venv/bin/python verify_long_tasks.py --task "根据资料制作Excel任务表" --text "任务：检查设计；负责人：小王。"
```

只列出持久化任务，不启动模型：

```bash
.cache/m0/venv/bin/python verify_long_tasks.py --list
```

开发验证可指定 `--store` 和 `--output` 隔离目录；`--resume` 使用实际列表中的原任务号，`--refresh`确认重新读取变化输入，`--extend`延长一次预算。平时在工作台的「后台任务」中操作即可。内容准确性还需核对。微信附件自动下载、逐消息时间筛选、完整微信历史、OpenClaw 实际接单和跨设备文件发送仍未开放。


### 22 电脑操作、文件编辑与隔离执行

已安装 Gateway 与 Agent 后，在 macOS arm64 安装独立操作环境（Python 3.11、Apple Command Line Tools）。本阶段不修改MiniCPM、SDK或Qwen模型。以下命令从项目根目录执行，每条单独运行。

安装锁定Python依赖并编译签名桌面组件；国内镜像失败回退官方源。优先复用已安装Chrome的独立任务配置，否则下载Chromium。

```bash
python3 new_computer_download/setup_new_computer.py --only actions
```

仅代码执行需要Colima、Lima和Docker CLI。本机验收版本分别为0.10.3、2.2.1、29.8.2，其他版本未验收；Homebrew可能安装更新版本，`actions.lock.json`的runtime字段记录验收版本，不表示Homebrew永久固定。新机缺少运行时时安装：

```bash
brew install colima docker
```

启动专用jac虚拟机并准备固定官方Python/Node镜像；镜像逐层SHA256校验，国内VM访问Registry受限时由宿主HTTPS下载后导入。不使用第三方未知镜像。下载失败保留明确错误，正常任务不临时下载。

```bash
.cache/m0/venv/bin/python new_computer_download/prepare_actions.py --start-sandbox
```

退出GUI不会自动关闭该VM；不需要执行代码时可停止它。

```bash
.cache/m0/venv/bin/python new_computer_download/prepare_actions.py --stop-sandbox
```

首次桌面操作须在macOS系统设置给项目 `.cache/actions/native/JACDesktopController.app` 开启「辅助功能」；截图定位另外需要「屏幕与系统音频录制」。本机boss已授予两项权限，新机器需重新授予。权限缺失不会默默改用其他组件。

使用本地大脑时，打开「任务与资料」，开启「允许指定范围内的电脑操作」（Qt 为「设置本次电脑操作范围」），选择具体目录并勾选编辑/运行权限，或填写网站完整网址、选择应用；输入任务再发布。只授权文件资料不会自动取得编辑权限。示例任务：“修复工作目录check.py中的加法错误，保留函数注释，提交后运行验证并交付报告。”目录应是小型专用工作区，不能直接授权整个磁盘/主目录。原文件同时作为资料附件时，自身编辑也会触发附件版本变化，按「后台任务」提示刷新资料再继续。

「后台任务」显示待确认的具体动作。截图确认同时显示标记预览。普通控件操作后必须核验实际结果。密码由用户手动输入；不确定结果先检查应用实际状态，在「补充资料」填写结果并勾选已核对。暂停/取消只能阻止后续动作，已发出的事件不能撤回。重启后UI任务需手动继续；“停止电脑操作”暂停所有具备操作权限的任务。

边界：编辑UTF-8文本/代码（256 KiB/文件），保留BOM与CRLF；单事务20文件/2 MiB；代码副本200文件/8 MiB、60秒、禁网，未预装业务第三方依赖，容器产物不回写原目录。浏览器观察最多80个控件/3500字，桌面最多100个控件；模型每次接收12控件和1200字页面文字，可按next_offset分页，复杂任务仍受上下文预算约束；固定导航键不等于任意快捷键。暂不提供网页上传/下载、任意宿主shell、密码代填、OCR产物或所有应用兼容保证。状态、截图、浏览器资料及备份均不进Git。

`verify_computer_actions.py` 的 `--browser --desktop --sandbox --model --vision` 分别验证合成网页、独立验收窗口、真实容器、Qwen编辑执行交付和截图候选点击；desktop/vision需要先编译并打开 `tests/fixtures/desktop_fixture.swift` 对应测试应用，默认安装不启动测试窗口。它们不启动摄像头、麦克风或MiniCPM，不能代替真人听感和长时同跑验收。验证日志见CHANGELOG。


### 23 长期记忆生产接线

Python 3.11，macOS Apple Silicon为当前验证平台。Gateway安装默认准备独立记忆环境；已有机器在项目根执行下面的完整命令。使用国内pip镜像，失败回退官方；下载模型使用固定revision和SHA256，TLS验证保持开启。

```bash
.cache/m0/venv/bin/python new_computer_download/setup_new_computer.py --only memory
```

离线向量自检（不接Qwen、不打开设备、不写实际记忆）：

```bash
.cache/m0/venv/bin/python new_computer_download/prepare_memory.py --self-test-only
```

先在LM Studio加载精确的`qwen/qwen4-35b-a3b`、启动本机12345服务，再执行隔离文字验收：

```bash
.cache/m0/venv/bin/python verify_memory.py --model
```

GUI现有启动命令保持不变，“长期记忆”窗口提供查看来源、更正、删除、清空、自动记忆开关、本次暂停和索引重建。真实语音需要原有转写开启；关闭转写不能自动记住麦克风内容。2026-12-01 的视觉问答需要更新既有引擎，请先停止后端，再从项目根目录执行 `.cache/m0/venv/bin/python new_computer_download/update_native_backend.py --build`。新装使用已登记的完整组合补丁。启动后，旧二进制缺少视觉扩展时 GUI 会显示升级提示。新建 GUI 天气任务原话明确要求桌面时，程序将已核验 Word 增建到系统桌面。目录不可用或目标冲突时请在「后台任务」选择“另存 Word”。隔离验证不写实际桌面。文件回放的默认任务库按运行隔离在 `.cache/agent/replays/`。CLI `--no-memory`只关闭该次CLI；文件回放默认不写实际记忆，显式`--memory-dir`才接隔离存储。

默认真源`~/.jac/memory/memory-v2/state.json`，Windows默认`%APPDATA%/jac/memory/memory-v2/state.json`。`JAC_MEMORY_DIR`指定父目录。不要将实际记忆放到公开目录；项目内`data/memory/`、`memory-private/`、`memory-data/`、`.jac/`和所有`memory-v2/`均已忽略。模型在`.cache/memory/models/`，独立依赖在`.cache/memory/venv/`。`MEMORY.md`与`daily/*.md`只是视图，应通过GUI更正事实。

索引故障时保留JSON与关键词检索，GUI可重建索引。JSON损坏时停止召回，不自动回退旧索引或旧备份；保存错误不会显示记住成功。自动提炼使用本地Qwen，前台任务优先；失败三次的候选留在待处理区，七天候选过期。实际记忆与任务授权不同，未接入云端或未来待办提醒。真人声音归属、识别准确率、听感及整日稳定性仍需分别验收。

<a id="phone-usb"></a>

## MIX 2S 有线输入与 Mac 耳机输出

**升级顺序。** 先停止服务并退出工作台。本地长回答需要新版协议 `phone_explain=1`。更新程序会核对完整补丁的 SHA256，保留未登记的源码改动。后端版本变化后原预制声不再匹配。先升级引擎，再运行下面的手机安装命令重建缓存。使用自定义参考音时请沿用原文件。

已有本地后端且工作台保存过目录时，更新固定引擎补丁并重编译。当前补丁新装的后端和只用百炼的机器可跳过。更新程序只接受登记过的旧补丁或干净的固定版本，发现未知修改先保留现场。

```bash
.cache/m0/venv/bin/python new_computer_download/update_native_backend.py --build
```

在 Apple Silicon Mac 完成 Gateway 环境安装后，执行可选的手机阶段。版本、来源、大小和 SHA256 见[手机组件清单](../phone.lock.json)。安装器核对 scrcpy、手机端服务、ADB 和 [Vision 识别器的七个编译单元](../src/omni/vision_reader/)。源码摘要与编译器使用同一份快照。合成型号卡、同图比对、字段和反例自检通过后才替换本机程序。已配置本地后端时，先停止后端并退出工作台，安装器会按需暂时启动已锁定的 MiniCPM 生成原声。安装不打开摄像头、麦克风或声卡。旧机器也需更新，成功后重启工作台。

```bash
python3.11 new_computer_download/setup_new_computer.py --only phone
```

下载使用系统 HTTPS 代理设置。GitHub 直连受阻时，也可将 `JAC_SCRCPY_ARCHIVE` 指向从官方发布页取得的同一归档，再运行同一安装命令。两种路径使用相同的哈希自检。

默认还会安装三项本地推理资源，首次合计下载约 **600 MB**。文件留在 `~/.cache/jac/models/`，已校验的文件可离线复用。安装使用系统 HTTPS 代理，视觉模型先试国内镜像再回退官方固定提交。解压仅接受清单中的普通文件。运行时不会下载或重新训练模型。

| 资源 | 用途与出处 |
|---|---|
| SigLIP 2 Base，INT8 | 用于手机本地查图。来自 [Google SigLIP 2](https://huggingface.co/google/siglip2-base-patch16-224)，采用 [ONNX Community 的转换](https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX)。仅用内置描述筛选候选图库。 |
| SenseVoiceSmall，INT8 | 用于本地短算式、续播应答和生成后的数列复听。模型由 [FunAudioLLM 团队提供](https://huggingface.co/FunAudioLLM/SenseVoiceSmall)，使用 [sherpa-onnx 的 2024-07-17 转换](https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models)。使用时保留 SenseVoiceSmall 署名，遵循[模型许可](https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE)。 |
| BGE-small-zh-v1.5，INT8 | 两路共用的本机口语分类。复用与记忆模块同版的[固定编码器和词表](https://huggingface.co/Xenova/bge-small-zh-v1.5/tree/75c43b069aac4d136ba6bc1122f995fedcfd2781)，未安装时另下载约 24.3 MB，已计入上述总量。 |

**口语分类自检。** 更新已有机器时也请重新运行手机安装步骤。安装器只复用散列相符的模型文件。在 Mac 上用 5,046 句自编和合成语料拟合 8,496 字节的整句分类参数，再用 22,000 句带位置标记的合成语料拟合 9,234 字节的 `roles.i16`。两者共用一个固定的 BGE 编码器，运行时只编码一次。旧安装缺少第二份参数时保留原有识别，不会在通话中下载或训练。语料、固定权重和生成结果均按 [phone.lock.json](../phone.lock.json) 核对，模型文件在仓库外。分类器的安装不会访问历史记忆数据库、麦克风、摄像头或真人录音。手机安装步骤也会重建和检查本机 Vision 助手，包含票面与营业时间、排队号码和图例状态。想单独检查时，在仓库根目录执行下方命令，成功时正常退出。

```bash
.cache/m0/venv/bin/python new_computer_download/prepare_phone_models.py --check
```

**查图浏览器。** 手机阶段按 [actions.lock.json](../actions.lock.json) 使用独立 Playwright 环境与本机 Chrome，缺 Chrome 时准备配套 Chromium。不会启用桌面操作、读取个人浏览器资料或申请控制权限。仅安装必应或百炼图搜图可加 `--skip-phone-reverse`。跳过只影响安装，已有组件不会被删除。网页改版、验证或网络不可用时，百度可能没有可用来源。

**本地复刻原声。** 已保存本地 Demo、引擎和模型目录时，按 `OMNI_REF_AUDIO` 或默认的 `voices/silverwalf_voice.wav` 准备 0 至 99、算式前缀及 15 条常用句，共 116 项。旧版缓存经逐项哈希检查可继续使用已有音片。更新后重跑手机安装以补齐新提示，并重新编译含时刻表、尺寸、图表、面板及线路图校验的 Vision 识别器。模板、模型锁和复听版本一同决定缓存目录，私有文件留在 `.cache/phone/native/`。首次约需几分钟。未配置本地后端会跳过预制，配置完成后可单独执行下面的命令。首次生成或切换参考音前先停止后端。可先设置 `JAC_DEMO_DIR`、`JAC_ENGINE_DIR`、`JAC_MODEL_DIR`，或在工作台保存三个目录。终端 `--voice` 相对调用目录，`OMNI_REF_AUDIO` 相对仓库根。显式选项优先，未指定时使用环境设置。若工作台另选本地参考音，将其路径作为 `--reference` 参数传入，仅使用已获授权的音频。

```bash
.cache/m0/venv/bin/python new_computer_download/prepare_phone_voice.py
```

以下只校验参考音与缓存，不启动后端。

```bash
.cache/m0/venv/bin/python new_computer_download/prepare_phone_voice.py --check
```

**数列听感异常时的可选复核。** 使用同一份已授权的参考音和本机复听模型。以下命令会检查连续数字在正常和慢速、正向和反向中的组合，不开设备、不启动语音后端、不替换现有音片。自动复听不能判断耳机中的音色和停顿是否自然。

```bash
.cache/m0/venv/bin/python new_computer_download/prepare_phone_voice.py --check --review-counts
```

需要修复时先退出工作台并停用本地后端。下列命令会先补缺项。若多处错误都指向同一个数字，才会启动本机模型重制，并对相关算式和连续播放复听。未能定位到一个数字、旧缓存已变化或候选复听不通过时会保留已存的数词。使用自选音色时，两条命令都加上同一 `--reference` 参数。

```bash
.cache/m0/venv/bin/python new_computer_download/prepare_phone_voice.py --review-counts
```

只用百炼声音时可给手机安装加 `--skip-phone-voice`，保留本机比图能力。下面的精简方式还会跳过 SigLIP 2、SenseVoiceSmall 和 BGE 口语分类的安装，并跳过原声准备。缺少分类器时只用已有语法理解查款。已有资源不删除。缺少模型会削弱无字照片核对能力。没有同模板预制缓存且缺少复听模型时，本地无法验证的数列只保留文字并提示补装。完整语音测试请用不带跳过参数的命令。

```bash
.cache/m0/venv/bin/python new_computer_download/setup_new_computer.py --only phone --skip-phone-models
```

1. 已实测 MIX 2S 的 LineageOS 22.2 / Android 15。开启“开发者选项 → USB 调试”，用数据线连接一台已解锁手机，允许这台 Mac 调试。
2. 将耳机连接 Mac，在「控制中心 → 声音」确认输出。在 GUI 首页的「输入来源」选择「USB 手机后摄与麦克风」，在「设置 → 输入与输出」刷新设备列表并选定耳机。Qt 可用「声音输出」旁的刷新按钮。
3. 本地路径保留「设置 → 语音服务 → 本地转写与视觉问答」，先启动后端，等就绪再启动语音。macOS 快速重启时会区分已关闭的旧连接与仍被进程占用的端口。当前引擎补丁应提供 `visual_reply=1`、`visual_focus=1`、`phone_question=1` 和 `phone_explain=1`。旧安装请在停止后端、退出 GUI 后按本节开头顺序更新。
   - 先检查后摄预览和手机近讲电平。分别在安静、持续有背景人声、背景人声中途加入三种条件下提问。留意是否发生未提问却打断、说了却漏答、轻声喊停无效。
   - 对准 A 提问后转向 B，核对回答是否仍指向 A。再对有清晰商标的物品问品牌，检查只答品牌或说明看不清。单独询问整个画面作为对照。
   - 播报中提问，应先停住原声并回答，再问是否继续。关闭转写后仅保留模型自身应答，停用上述本地判断、断点续播与免费查图。
4. 已运行本地 Gateway 时，也可用以下命令启动同一手机模式。命令使用 Mac 默认输出，可加 `--output-device` 指定音频设备编号。按 Ctrl+C 结束。

```bash
.cache/m0/venv/bin/python main.py --phone-usb --consent-devices --transcription
```

上面的终端命令仅启用手机对话与感知。开启转写后按语音起点取帧，关闭本地转写后模型直接接收每秒配对的音画。重连时采集暂停，按配置的重试次数重新建会话。若重试用尽，重新插线、解锁并确认授权，再启动语音。

**检查取景。** 两个工作台都在「语音对话」显示实时后摄。重连或约 1.5 秒收不到新画面时会清除旧预览。默认直接提问。排障时展开「测试工具」，选择「识别当前画面」或「识别物品型号」。这两个入口只在当前手机语音就绪、有新画面且满足转写条件时可用。若提示尚未提交，请等当前回答结束再试。测试使用点击时的画面，语音提问使用开口时的画面。结果出现在对话里。

**同帧问答。** 试着问“这张图的周末开放时间是什么”“我五点半到还能入场吗”“我有八十厘米宽，这个柜子横着放得下吗”“图表里上午和下午差几件”“秤上净重折合多少克”。先核对量名、目标、单位和日期，再核对差额。算术正确无法保证照片上的数字已经读对。直尺估算需要与物体同一平面；横向余量不包括纵深、安装和走线。

本地和百炼的部分读数会在 Mac 复查，例如尺旁单件物品的长度与等分、线图相邻两天变化、同一仪表上的读数和推荐范围。没有独立读数时继续原有回答。百炼只对选中的短读数暂存当次原声并等完整转写，额外的本机核对限时 1.5 秒。可核实的纠正可能单独使用所选百炼音色再读一次并产生费用，不启用本机声音模型。关停或插话可使旧回答失效。灯光面板的开关位置和线路图换乘仅作本地辅助，不能开关设备或发起导航。换乘复核还需要开口时已许可且空闲的本机复核模型。

要试合并条件，可以问“这条带子多长，平分三段每段多长”，或指着同一张告示问“我周三下午五点到店还能点单吗，离截止还差几分钟”。建议另换一张图或换一项条件，检查它是否重新看图、重算。可选本机复核还能让模型只读标签、菜单、时刻表或灯光面板，随后由程序算数量、费用和时间，或比较开关现状与目标。图中文字与量值仍有可能读错。

**本机识别器升级。** 本次更新了 `phone.lock.json` 中的 Swift 识别器摘要。已有安装也需重跑上面的手机安装步骤，自检会重新构建并核对本地程序。没有增加额外模型下载。试一张完整价目表、两件同单位包装或按行排列的容器，先问单项，再问合计或条件筛选。用不同数字和位置复试，实际回答、单位和比较方向都要核对。

**测试费用与传输。** 测试沿用本次[型号检索授权](#phone-search)，不能额外开启联网识图。选「关闭联网搜索」时，仍可按当前语音线路识别画面和可见标识。百炼语音的每次手动测试可能单独向百炼发送一张图并按量计费。百度识图或百炼图搜图收到的额外裁图取决于当次检索授权。

更新手机组件后重启工作台，无需重下 MiniCPM 或 Whisper。新机的 Gateway 安装自检用合成图、静音与模拟转写检查 JPEG 编码、取帧、连续取景、发图筛选、草稿改写、有声判断、手机词表及短句判定。安装自检还会用模拟网页标题和空回执验证两路搜索，全程不向搜索服务发送请求。手机安装阶段还用内置几何图和合成音离线检查两个新增模型。默认的 Whisper 自检依次启动桌面和手机子进程，各转写一秒静音并显示配置的线程数。手机端在 8–15 个逻辑核时使用 4 个 CPU 线程，至少 16 核时使用 8 个。更少或未知核数及桌面端使用 2 个。两条路径都在手机解码线程比较开口前的相邻帧，预览仍显示当前画面。终端报告的 `stats.onset_frames` 统计命中 15 fps 短时缓存的次数，`onset_sharper_frames` 统计其中改选较清晰画面的次数，`onset_max_age_ms` 是这些缓存命中里画面与开口的最大时间差。百炼实际发图数另看 `stats.images_sent`。

**独立解码检查**

手机的 H.264 与 Opus 在单独的 Python 进程里解码，避免 macOS 在同一进程载入两个版本的 FFmpeg。程序通过管道传递画面、音频和原始时间戳，解码不创建媒体文件。依赖沿用 Gateway 的 PyAV。更新后可以先运行离线自检。

```bash
python3.11 new_computer_download/setup_new_computer.py --only ffmpeg
```

<a id="phone-vision"></a>

**可选的本机 9B 模型**

同一份 Qwen3.5 9B 权重可以承担两种工作。选择「本地 9B」时，它在本机使用工具处理已授权的任务。单独勾选「本次用 9B 复核画面」时，它还可对开口图再看一次。后者仅在本地语音、USB 手机、本地转写和视频同时启用时可用，默认关闭。适用问题包括清点物品、材质、比较、读数或同图多问。查型号时还能提供外观检索线索，型号仍由查图证据核对。复核请求不能调用工具或读取任务、历史和长期记忆。问答不需要开启「用手机语音下达任务」。搜图传输另按检索开关和本次授权执行。

首次准备时单独执行下列可选步骤，普通安装不下载这两份模型。安装器按 [phone-vision.lock.json](../phone-vision.lock.json) 校验 Q4_K_M 与 BF16 投影两份文件，共约 6.55 GB。先用固定镜像，失败回退源站。已有同名权重可在命令后加 `--reuse-from` 和所在目录，跳过镜像可用 `--no-mirror`。

```bash
python3.11 new_computer_download/setup_new_computer.py --only phone-vision
```

离线复查已安装文件，不下载、不启动模型。

```bash
python3.11 new_computer_download/setup_new_computer.py --only phone-vision --check
```

请先在工作台把本地语音后端启动到就绪，并按第 11 节打开 LM Studio 回环服务。保留模型的默认实例名。仅做同帧复核时用单并发和 4096 上下文。

```bash
lms load qwen3.5-9b --parallel 1 -c 4096 --yes
```

若要处理文档、清单和演示文稿，在工作台选「本地 9B」。在同一端口只加载一个实例。多步任务建议用下面这条命令替代上面的 4096 版本。已在运行的实例请先等工作结束后再切换上下文。只做本机文字任务时可跳过语音后端。

```bash
lms load qwen3.5-9b --parallel 1 -c 12500 --yes
```

要同时复核画面，在「设置 → 语音服务」或 Qt「设置 → 语音」选择「本次用 9B 复核画面」，再启动语音。终端运行 Gateway 时可在已明确指定 `--phone-usb --transcription --consent-devices` 的命令后增加 `--consent-vision-review`。停止语音后本次许可失效。模型未运行、忙碌或超时则保留首答，应用不会替你装载、卸载或改用其他模型。结束后如不再使用此实例，可以单独卸载。

```bash
lms unload qwen3.5-9b
```

本机 48 GiB 测试中，8192 上下文的 9B 与 MiniCPM 在会话重建时触发过内存警告。先启动语音、再以 4096 上下文加载复核模型，随后连续处理 80 张静态图未触发警告。后续单并发试跑将 12500 上下文按服务实际值取为 12544，使用同一个实例完成清点复核和工作簿交付。任务大脑正在工作时跳过新的同实例复核。仅做耳机基线测试可先关闭复核。注意观察内存压力，避免同时常驻本机 35B、9B 和 MiniCPM。复核仅为可选项，百炼实时语音不需要本机复刻声或本机视觉模型。

<a id="phone-tools"></a>

**在手机对话中使用任务工具**

问区县天气时连同上级地区一起说，例如“杭州市西湖区明天会下雨吗”。同名地点会先澄清。预报点采用区县行政代表坐标，不能代表某一条街道。地名表随源码提供，[来源与校验](PHONE_REGIONS.md)列有许可、重建方法和未覆盖地区。常规安装无需另行下载地名数据。手机安装阶段的离线检查会核对表中数据和重名地点的处理。

可以问“这台电脑现在内存压力大不大”“本机系统盘还有多少空间”，也可以给出城市、日期和时段询问气温、下雨、风力或湿度。车站、海边只使用所在城市预报。查询本机程序的资源占用时，只有语音和任务模型均在本机，才可能读出同一用户的受支持应用简称。不会念网络名、蓝牙外设名或程序路径。系统未提供健康度、上次拔线时刻、亮度、蓝牙状态或风扇转速时，不用其他字段冒充。

此功能默认关闭。沿用现有 Gateway 和 Agent 环境。旧版安装请先按[第 20 节](#wechat-reader)更新 Agent 组件，再重启工作台。安装自检用模拟转写核对授权、读数、画面转清单、CSV 和演示文稿回读，不会执行真实任务。需要分析文件、生成报告等多步推理时，按第 11 节加载本地 35B，或选[本地 9B](#phone-vision)或[百炼任务模型](#bailian)。

1. 停止语音，在首页选择「USB 手机后摄与麦克风」，分别选好语音线路和任务大脑。本地语音开启「本地转写与视觉问答」。百炼实时语音自带转写。
2. 原生工作台打开「设置 → 语音服务」，Qt 打开「设置 → 语音」，勾选「用手机语音下达任务」。每次启动都需单独确认本次任务授权。设备、百炼实时语音、查图和云端任务模型分别授权。取消其中一项会停止本次启动，可关闭不需要的功能后重试。
3. 先问“现在电脑电量是多少”，再试“查一下上海明天的天气”。简单本机读数直接答复。联网查询、生成文件等任务受理后，可在「后台任务」查看请求、进度、结果与报告。插话会打断当前播报，已受理的后台任务继续运行。要暂停指定工作可说“暂停刚才的任务”。目标不唯一时，在列表里选中对应任务后操作。

   复测时可以让它“把本机电量和内存占用情况整理成报告”，接着聊别的。问“刚才的后台任务完成了吗”，听完再说“刚刚那条后台任务结果没听清，再说一遍”。对照后台列表中的一份文件，确认没有重复交办、没有同时播两遍、音色一致。更新任务或更换连接后应重新核对。

   同时查两个城市时，“取消这次天气查询”只对最近一次匹配的委托生效。刚开口就改主意，可以说“我说错了，先别查了”。这样的改口只在 15 秒内收回本次连接中最近一笔尚未提交的查询，已受理的工作继续进行。若说话次序暂时无法确认，打开「后台任务」核对状态。

   在同次连接的 45 秒内，再问“那后天呢”“下午三点呢”“换成杭州呢”。地点没说全时，25 秒内可以直接补地名。问本机电池时长只有系统已给出估计值才读出。换话题或断线后请重新指定要查的对象。

   开启手机语音任务后，直接问“中国国家博物馆周一开吗”也会启动公开网页检索。受理后 45 秒内可接“那周二呢”“门票多少钱”。追问会重新查来源，原任务仍可在列表中查看。不要把私有资料混在公开查询里。

4. 使用本地任务大脑时，可在「后台任务 → 任务与资料」选择文件、粘贴文字或指定本次操作范围，留空任务后点「留给下一项任务」，Qt 点「发布任务 / 保存本次资料」。再说“汇总我选的两个 CSV，生成一份 Word 文档”。资料只供明确引用它并成功受理的任务使用。闲聊、天气查询和未受理的请求都不会消耗资料。切换任务大脑会清除待用资料。

| 范围 | 数据与权限 |
|---|---|
| 本地 35B 或 9B | 只使用为任务选定的资料。读取微信需点名会话并有第 20 节所述的系统授权。受限电脑操作仍需第 22 节的范围和确认。记忆沿用第 23 节的本机规则。两路手机语音均可选择本地任务大脑。选择本机 35B 且未勾选 9B 复核时，仅当本地语音和手机任务同时启用、实例已加载且空闲时，部分视觉提问可交给 35B 复核同一帧。只选 9B 任务不会开启同帧复核。测试工具中的按钮不调用这次复核。 |
| 云端 35B 或 Max | 任务转写、主动粘贴的文字和必要工具结果可能发给百炼并计费，多步任务可能多次调用。此档不读取本机文件、微信或长期记忆，不执行电脑操作。 |
| 画面与联网任务 | 可以问“请查一下这个杯子的材质和保养方法”。问价格、规格等信息时可能自动联网。公开搜索可使用你提出的检索词，画面提供的关键词限物名、材质、品牌和已核对的型号。原图按语音与查图授权处理。请将本机私有资料处理与公开搜索分开提出。 |
| 百炼语音播报 | 在本次任务授权内，公开查询简答、已核对的公开表格行数和合计，以及你询问的时间、电量、CPU、内存、数据盘容量、开机时间和时长可能另发给百炼，以所选音色播报并计费。本机私有资料的结果只播报状态，正文在 Mac 上查看。麦克风本身仍按实时语音授权持续上传，请勿口述秘密。 |

工作台收到任务后显示当前步骤。原生界面会等待实际受理，超时时先查询受理状态，请先核对后台列表，避免重复提交。取消前请核对选中的任务，暂停和急停入口不额外等待。只有已经发布 Word 文件的任务才有「另存 Word」。

**可以直接说的几类请求**

- “先看看电脑还剩多少电，再查一下上海明天的天气”。两句能分别确定时，本机读数先答，城市预报独立查询。网络端不会收到本机读数。云端音色仍按上表中的本次授权使用短答。
- “把眼前菜单的品名和单价做成表格”。本地任务大脑可以从这句话的原帧再核对一次清晰、对齐的短双列表。工作台只将必要的文字资料存入任务。另行授权的语音服务和测试留样仍有各自的音画规则。
- “搜三篇节水案例，再做一份带链接的报告”。语音任务可对公开资料换词和核对正文。要求附链接的 Word 报告会列出已读正文地址，同站多篇也会分开列出。网页不可访问、内容不符或缺项时，仍可能只交付部分资料。
- “做一份四页的读书会演示文稿”。支持新建纯文字 PPTX，含封面最多 8 页，共 600 字，每页 1 至 4 个要点。输入为已有幻灯片时，可把要用的文字粘贴到「任务与资料」。请在结果目录打开文件核对内容。

**连续看图。** 同一连接内可以追问“第一件是什么来着”。仅复述本次授权内已经完整播出的短视觉回答，内存里最多保留 8 条、90 秒，停止或换路后清除。在“百度识图＋必应”或“仅必应”模式下，同时问型号和部件材质时，可按匹配的型号读取支持的原厂页面，不向原厂发送照片。悬空、斜置或不贴尺面会让单帧估长失准。

工具执行依据核实后的用户语音转写。图片文字、网页或模型回复不能授权新操作。任务请求和交付结果保存在 Mac，位置见第 20、21 节。关闭「问型号时」的联网搜索只影响额外搜图，已经授权的公开查询任务仍可能联网。

<a id="phone-search"></a>

**内存与设备选择。** 48 GiB 的 M5 Pro 在本机 MiniCPM 与本地 35B 同时初始化时出现过内存压力警告。进行本地耳机测试时先使用单独的 MiniCPM。本机时间、电量、天气和常规查图无需常驻 35B。需要同时处理多步工作时，可试用本地语音和单个本地 9B 实例，也可选百炼语音和本地任务，或在同意云端任务授权及费用后选择本地语音和云端任务。应用不会因本地模型缺失自动改用云端。

**语音问型号。** 直接询问型号无需启用手机任务。选择「USB 手机后摄与麦克风」，在设置的「问型号时」选一种方式。默认选中「百度识图＋必应」，启动语音前须确认当次授权。取消后可改为「仅必应」或「关闭联网搜索」再启动。本地需要开启「本地转写与视觉问答」。云端仍须单独同意实时音画传输。切换任务大脑不会替手机语音授权。

把**一件物品**放在预览中央，直接问“这是什么型号”“这是什么手柄”或“这台手机是哪一款”。语音提问直接取本句开口画面，无须点击按钮或展示文字、Logo。手柄尽量露出方向键、摇杆、功能键和面键。手机尽量保留相机台两端、镜头和边框。画面过旧、断流时不会拿后面的画面冒充原照片。

| 模式 | 行为和费用 |
|---|---|
| 百度识图＋必应 | 两路语音均可选。经本地筛查后，将一张去掉元数据的中央 512×416 JPEG 通过独立临时浏览器提交给[百度识图](https://graph.baidu.com/pcpage/index?tpl_from=pc)。同时用必应取图，在 Mac 上核对。百度接收照片，必应接收产品词。验证、失败或超时不重传，不转百炼查图。 |
| 仅必应 | 两路均可选。必应接收受限的品类、候选产品词或机身代号。每次最多查询三组图集、24 张公开缩略图，本机比对外形。可读代号还可查公开标题。照片、音频、原始转写及向量不发给必应。 |
| 百炼图搜图（另计费） | 仅百炼手机语音可选，独立确认。使用 [Responses API](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-responses) 和 `qwen4-35b-a3b` 的[图搜图](https://help.aliyun.com/zh/model-studio/image-search)。每个符合条件的提问额外向同一业务空间提交一张中央裁图，不带录音、转写或历史。无权限、限流或超时不重试，也不改向其他搜索站提交。 |
| 关闭联网搜索 | 不请求以上额外检索。普通问答和本机读标识仍可用。百炼实时音画按启动授权继续。 |

百度、必应网页核对不调用付费查图模型。搜索站能看到网络地址。预览和中央裁图不能保证排除隐私，请避开私人环境。停止后在连接日志查看对应服务的计数。已发出的图片和查询无法撤回。

- `phone_reverse_attempts` 记录百度尝试数，`phone_reverse_ok` 与 `phone_reverse_sites` 分别记录有响应和通过规则的主域数。`phone_reverse_missing` 时重跑完整手机安装，`phone_reverse_blocked` 表示需要验证或受限，不自动重试。
- `phone_web_queries`、`phone_web_image_pages` 和 `phone_web_compared` 依次记录必应检索、图片列表请求和实际比对张数。`phone_web_photo` 表示具体相似款，`phone_web_photo_series` 表示只确认系列，`phone_web_photo_options` 表示两款接近、暂时无法区分。`phone_web_ambiguous`、`phone_web_miss`、`phone_web_error` 对应冲突、证据不足和网络故障。印字查询另计 `phone_web_model`、`phone_web_series`、`phone_web_appearance`。
- `phone_search_requests`、`phone_search_calls` 和 `phone_search_tokens` 只统计付费百炼图搜图的请求、回执中的检索次数及 Token。实时语音估算不含这笔费用。请求中止或缺少回执也可能计费，以账单为准。

已启动本地后端时，可在终端用下方命令授权本次百度识图和必应核对。希望只用必应时将最后一个参数换成 `--consent-web-search`。省略两者则不额外检索。

```bash
.cache/m0/venv/bin/python main.py --phone-usb --consent-devices --transcription --consent-reverse-search
```

百炼语音也可以使用同样的两种方式。下方命令会产生百炼实时用量，图像搜索使用百度与必应。

```bash
.cache/m0/venv/bin/python main.py --backend bailian --phone-usb --consent-devices --consent-cloud --consent-reverse-search
```

仅当要使用额外付费的百炼图搜图时，使用下方授权。不要叠加其他检索参数。

```bash
.cache/m0/venv/bin/python main.py --backend bailian --phone-usb --consent-devices --consent-cloud --consent-image-search
```

**单独问品牌。** 选择一种检索方式并在工作台启动时额外勾选“单问品牌且本机难辨时”。未勾选时不额外查询，终端常规型号开关也不包含品牌用途。勾选后仍优先读清晰商标。只对完整的单件品牌问题，复用当时筛查过的开口图，按对应模式给百度发图、给必应发产品词或给百炼另传图片并付费。明确拒绝联网、口述转引、多个目标和手动测试都不触发这条补查。问方位时原图先做敏感内容筛查，再检查目标区域。检索结果只取同类别、单一厂牌，不将检索页原文交给合成。停止语音后下次仍需勾选。已发送的请求无法撤回。

**怎样判断结果可信度**

- 普通的“这是什么”和配色问答不额外搜图。型号已明确、标识冲突、隐私检查失败、画面空白或检测到人脸、二维码、敏感行和密集文字时跳过额外检索。检查不能保证识别所有隐私，也不影响已授权的百炼实时音画上行。请主动避开私人文件、旁人和序列号。
- “标识上写着”来自明确字段，“画面上读到”只报告印字。相似款或系列至少有两个不同主域的标题支持，图片仍可能转载或标错。外形接近的版本可能只能报系列或提示换角度。请用已知真值的物品对照，优先补拍有区别的接口、按键或镜头，不必找型号字样。
- 搜索慢时可播一次“我查一下相似款”。可以随时插话，先听新回答。原查询若已发出，会在后台接收，确认继续后再播结果。明确喊停会丢弃旧结果。已发送的关键词或照片无法撤回。界面和终端需分别授权。

<a id="phone-retest"></a>

**MIX 2S 室内复测。** 两路分别测试，建议同样两件已知型号的物品，固定 Mac 蓝牙耳机和手机位置。两路都先测百度识图与必应核对，另用仅必应、关闭联网搜索做对照。付费图搜图须独立授权。日常工作台和终端不留存原始音画。另行确认留样的测试窗口可仅在本地保存开口 JPEG、16 kHz 手机输入与 24 kHz 声卡交付 WAV。开始前确认现场无旁人和私密内容，结束后核对保存范围。声卡回调不包含蓝牙到耳延迟。

| 核对项 | 操作和判据 |
|---|---|
| 一张无标识照片 | 手柄和手机各俯拍一次，遮住字样和 Logo。分别只问“这是什么型号”，不先说出品类。对照实物检查具体版本、相似系列和查不到的提示。普通“这是什么”不应额外检索。 |
| 场景与细节 | 换不同光照、角度和品类，分别问“左边有什么”“这是什么牌子”“表面像什么材质”。核对回答是否只说所问对象，外观推断和已核实信息应有区别。 |
| 连续追问 | 在同一授权连接中先问“查一下上海明天下午五点下雨吗”，接“六点呢”“早上六点呢”。核对任务查询分别指向 17、18、6 时。再问具名博物馆周一及周二是否开放。对照原始网页，留意闭馆和节日例外。 |
| 范围和补充条件 | 让它逐字读包装的型号栏，再单独问“这是什么型号”。前者只读字，后者按这一轮授权检索。说“瞧一眼本机处理器现在有多忙”，不应出现查图。再问“福州从明天夜里到后天一早天气有什么变化”，核对后台详情包含次日上午的样本。 |
| 排查画面 | 展开「测试工具」使用两种检查。对照语音直接提问，核对取景时间、实际授权和检索次数。手机断开后旧画面应清除，不能再提交测试。 |
| 手机任务 | 未授权时确认不会下达任务。启用后，分别说“不要打开计算器”“他说打开计算器”，应无实际操作。请用虚构资料发布一项长任务，期间另查天气。检查两项可并行、插话不暂停任务、点击暂停或取消只影响选中项。 |
| 文件与播报 | 用两份虚构 CSV 复测[语音生成文件](#phone-tools)，打开结果核对格式、中文和内容。若还要求导出 CSV，确认另有 CSV。使用百炼语音时，本机私有资料只应听到状态提醒。 |
| 紧接着再插话 | 听到恢复邀请后说“继续”，紧接着问另一个问题。新问题应先得到回答，旧语音不能同时抢播。再同意恢复时检查断点，另试一次“不用了”。后台任务应持续运行。 |
| 查询与本机读数 | 先试“查一下处理器、内存和电量”，应只读本机。再问电量并请查一座图书馆周五几点闭馆。打开任务，核对只提交了场馆问题，答案没有混用闭馆与停止入馆。 |
| 数数中插话 | 先完整听一次一到二十，留意十、十七、二十和音色。再数一次，出声后问“三加五等于多少”。应先停住，回答八，再询问是否接着数。说“继续”或“接着从一数到二十”应从断点接回，另一次说“不用了”应保持安静，随后可独立提问。 |
| 长回答和恢复 | 请它讲一个有结尾的短故事。听到正文后插问法国的首都，听到答案和一次续问后说“把刚才的故事讲完”。复测一次连续两次打断，核对续讲处无倒序、重复或换音。另试“不用了”。 |
| 普通问答和背景话 | 讲解中问“天空为什么是蓝色的”，答完再决定是否接着讲。也试一次插话后再提问，确认只恢复最初任务。旁白或“请不要停，继续讲”可能短暂停顿，随后应自行恢复。 |
| 停播与换题 | 在声音实际播出时单独说“别说了”或“停一下”。确认旧声及等待中的回复都停止，随后再问仍有声音。另测“请你别停，继续讲”和“停一下，这是什么型号”，区分继续、停播和明确换题。 |
| 搜索分流 | 两路对照反搜次数、必应比图张数，确认没有额外百炼图搜图请求。另行授权付费图搜图时检查独立回执和 Token。不开检索或检测到敏感标识时应跳过额外联网。 |
| 检索等待 | 语音查询期间插话，听到回答后说“继续查”。只应收到最初那张图的结果。另一次改为“别查了”，旧结果不得重响。 |
| 轮换 | 观察自然轮换前已开始的声音能否播完。点击“停止语音”应撤销排队内容。连接重建时采集暂停，未形成完整句的问题可能需要重问。 |

**断点和音色。** 手机语音每次保留一组尚未交付的声音或未完成的前台查询。明确问过后再说“好”“可以”可确认续播。复述数列时需与原来起止数字一致。45 秒内没有答复就放弃。说“停一下”或“别说了”会彻底停播。蓝牙耳机已经收到的声音无法撤回。重连不会恢复旧播报，已受理的后台任务继续执行。续播确认只在用户打断时出现，未启用日常主动提问。

本地短数列与算式由程序计算，优先使用同一参考音预制并复听过的音片。若正好把“十七”打断，确认继续后会从“十七”这个数的开头接起。已播完的数不重复。`phone_count_replayed_samples` 记录这段补读。云端和临时合成没有逐个数字的起点，按原音频位置继续，可能在字中间接回。没有匹配缓存时，由本次 MiniCPM 分组合成并复听，长数列可能需要几十秒。查图结果也由本次原声朗读。纯字母加数字的代号做分读，复合型号保留原拼写，界面保留完整文字。播放重叠时增加人声复核，不能完全排除背景说话。

百炼使用已选的云端音色，不启动本地语音复刻模型。主回答已经正确答题和询问续播时直接播放。还缺确认、核算结果或型号播报时，可能向同区同模型的短会话提交由程序组织的短句和合成提示声，产生额外实时用量。不上传本地参考音或另传原始现场音频。成功的固定提示仅在本次启动内复用，可在日志核对 `cloud_prompt_verified`、`cloud_prompt_cache_hits` 和失败计数。两路若无法安全合成，保留文字及错误提示，不切换系统声音。

终端用 `phone_warmup_ready`、`phone_ocr_matched`、`phone_ocr_printed`、`phone_ocr_conflict`、`phone_ocr_timeout` 区分预热、字段、印字、冲突和超时。识别器或提示缺失时重跑手机安装。正式启动保持耳机输出，旁人声音和外放回声仍可能被当作提问。

<a id="phone-stop-review"></a>

**本地手机停播复核**。更新源码后重启工作台即可。沿用 Gateway 的 Whisper 资源，手机输入仍需启用「本地转写与视觉问答」。新机 Gateway 自检会让手机转写子进程再用复核词表处理一次静音。已有环境可单独运行以下离线检查，无需打开设备或下载模型。

```bash
.cache/m0/venv/bin/python new_computer_download/prepare_transcription.py --self-test
```

看到桌面和手机均通过表示锁定资源与两种子进程可用。在原回答仍有未播放的声音时，少数疑似停词会在 CPU 复核一次，歧义较大的候选还需另加前导静音再确认。后一句开口、旧答播完或换代即放弃改判。明确整句停词生效后不等更远的上下文，后接否定仍可能来不及。优先单独说“别说了”。

终端报告中，`task_phone_stop_reviews` 表示尝试复核的候选数，`task_phone_stop_ambiguous_reviews` 为其中需要双重核对的候选数。`task_phone_stop_review_confirmed`、`task_phone_stop_review_rejected` 记录改判与放弃。首轮已命中的停词另计。计数无法确认说话人和真实意图。[手机打磨记录](PLAN.md#phone-polish) · [旧版对照](PLAN.md#phone-stop-review)

<a id="phone-image-preview"></a>

**百炼手机发图筛选**。更新源码并重启工作台即可，无需重装手机组件或下载模型。上一条视觉回答仍受保护、镜头一直稳定且已收到疑似闲谈的转写草稿时，最多再用 400 ms 音频核对。明确的否定停播、转述或行程等开头可能省下一张图。普通停词开头也可能接新问题，仍会发图。转向新物品或草稿未及时到达时沿用原流程。开口可暂挂原答，停播和接话按最终转写判定。音频持续上传，实际费用看账单。[离线对照及限制](PLAN.md#phone-image-preview)

终端报告的 `stats` 只保留汇总，未触发的计数可能缺省。

| 核对内容 | 字段与含义 |
|---|---|
| 筛选机会 | `phone_images_same_view` 统计开口已匹配且满足保护和连续取景条件的候选。其中在匹配时已收到有效格式的本项草稿计入 `phone_images_preview_seen`。 |
| 省图和误挡 | `phone_images_filtered` 记录根据文字主动放弃的图片。其中最终被判为需要画面、改为提示重问的次数记在 `phone_images_filter_misses`。系统未识别出的提问无法计入。 |
| 等待期间关闭 | `phone_images_preview_expired` 单列已匹配开口后遇到句末、提交、停止或超时而丢弃的画面。不要把它算进主动筛选。 |
| 额外等待 | `phone_images_preview_delayed` 是通过本机确认后又等待草稿、最终发送的图片数。`phone_image_preview_wait_ms` 是这些图多等的音频毫秒数，已包含在 `phone_image_wait_ms` 内。 |

**插话与续播统计。** `phone_pause_events` 和 `phone_resume_events` 表示实际交付中的暂停与恢复次数，包含背景判定期间的暂挂。用户放弃后不会有对应的恢复。`phone_resume_ms` 也包含听取提问、答复及等待确认的时间，不能当作模型响应延迟。判断耳机是否漏声仍需对照实际交付与听感。

- 本地前缀为 `task_phone_`，百炼为 `phone_`。`tasks_suspended`、`resume_offers`、`tasks_resume`、`tasks_decline` 和 `tasks_expired` 依次记录挂起、提示、同意、拒绝和超时。单独喊停另计。`phone_resume_samples` 只表示确认提示入队的采样数。
- `task_phone_short_ready` 表示本地短句模型可用。`task_phone_short_confirmed` 是命中数，不代表识别正确。`task_phone_count_reviews` 和 `task_phone_product_reviews` 记录数列和实物问句重听次数，分别用 `task_phone_count_review_confirmed` 和 `task_phone_product_review_confirmed` 记录重听后采纳次数。当前数列断点应答的重听与采纳次数见 `task_phone_control_reviews` 和 `task_phone_control_review_confirmed`。弱音、短问与同音词仍有漏识别风险。明确说“三加五等于多少”比只说“三加五呢”更稳。
- 本地 `task_phone_followups_queued`、百炼 `phone_followups_accepted` 是被接纳的问题数。背景分别看 `task_phone_interrupt_ignored` 和 `phone_background_ignored`。本地等候问题超过 6 条或 45 秒、百炼待交付超过 9 条时检查 `task_phone_followups_full`、`task_phone_followups_expired`、`phone_turn_overflow` 和 `phone_reply_overflow`。

**分析本地漏答**。终端统计中的 `task_phone_visual_questions` 记录已确认的物品、品牌、全景和标识问句数。`task_phone_visual_answered` 只表示取得可用字幕，是否合成完成另看 `task_speech_visual_completed`。没有得到字幕时，`task_phone_visual_superseded_*` 记录被新话轮覆盖的数量，`task_phone_visual_closed_*` 记录会话结束时的数量。后缀表示最后观察到的阶段，可能与实际根因不同。阶段含义见[技术契约](ARCHITECTURE.md)。

**可选的说话人离线对照**。使用已有的本地 `voice-frontend/campplus.onnx` 和 Gateway 环境。仅用百炼的安装可跳过此项。程序只读指定文件，既不连接百炼也不打开设备。为每一组准备一段至少 3 秒的独立参考音、同一音色的其他短句和不同音色的短句，每个文件最长 30 秒，短句去除首尾静音后至少 300 ms。使用合成素材或明确授权的样本，样本放在 Git 忽略目录或仓库外。下面的路径需要换成实际路径。

```bash
.cache/m0/venv/bin/python verify_phone_speaker.py --model-dir /absolute/models/voice-frontend --reference /absolute/audio/reference.wav --target /absolute/audio/question.wav --other /absolute/audio/other.wav
```

默认用开头最多 700 ms、余弦阈值 0.4 对照整段参考与分段平均。可用 `--window-ms` 和 `--threshold` 做单次对照。比较 `target_pass` 与 `target_total` 判断漏问，比较 `other_pass` 与 `other_total` 判断误接。短句、相似音色和同时讲话都可能误判。工具不保存向量，不用于授权或身份认证，也不改变线上打断规则。

<a id="phone-separation"></a>

### 双人语音离线对照（开发可选）

本地或百炼正常使用均可跳过。实验在 Apple Silicon Mac 上使用 Gateway 的 Python 3.11、锁定的 CPU Whisper 和本地后端的 `voice-frontend/campplus.onnx`。不需要手机、运行中的 Gateway 或百炼密钥。测试只用 macOS 内置中文合成语音，参考句也由系统生成。工具不打开采集或播放设备，不上传数据。

```bash
python3.11 new_computer_download/setup_new_computer.py --only separation
```

这个独立阶段按[依赖与哈希清单](../new_computer_download/requirements-separation.txt)在 `.cache/phone-separation/venv` 安装 Torch 和 TorchAudio 2.9.1。国内 pip 镜像失败回退 PyPI。安装器将 [ConvTasNet 权重](https://download.pytorch.org/torchaudio/models/conv_tasnet_base_libri2mix.pt)保存在 `~/.cache/jac/models/`，按[手机清单](../phone.lock.json)校验长度和 SHA256，并跑 CPU 推理自检。若无法直连，下载后用环境变量 `JAC_SEPARATION_ARCHIVE` 指定该文件的绝对路径。已有权重损坏时先移走错误文件再重装。默认 Gateway、手机和 `--only all` 均不安装本阶段。

将下列路径替换为已准备的本地音色前端目录。先跑 8 条检查，完整对照共 112 条，需要几分钟。若提示缺少普通话音色，检查「系统设置 → 辅助功能 → 阅读与朗读（或朗读内容）→ 系统声音」中的 Grandma、Grandpa、Rocko、Shelley。合成文件只在临时目录中使用。

```bash
.cache/m0/venv/bin/python verify_phone_separation.py --model-dir /absolute/models/voice-frontend --quick
```

```bash
.cache/m0/venv/bin/python verify_phone_separation.py --model-dir /absolute/models/voice-frontend --window-ms 400
```

- 每个 `ratio_*` 组按实际截段的背景和目标 RMS 比混音。`raw` 直接转写，`loud` 转写分离后较响的一路，`selected` 按独立合成参考音选路并允许保留原声。`gated` 和 `raw_gated` 分别对选路结果和原声应用 0.4 相似度门槛。各策略共用同一语句、同一候选的单次解码。看 `hits`、各意图的 `*_hit` 与 `*_total`，同时检查 `false_stop` 和 `false_interrupt`。
- `--window-ms` 可选 300、400、500，默认 500，只影响模拟发图。目标停词不进入发图分母 `image_trials`，旁人喊停另列负例。`onset_images` 是按现有开口规则放行的数量，`gated_images` 是增加短窗分离与相似度检查后的数量，`gated_late` 单列来不及核对的次数。计时受本机负载影响。结果仅供比较，不能用于确认身份或推算实际云端费用。见[样本、时序和限制](PLAN.md#phone-separation)。

<a id="bailian"></a>

## 百炼实时语音和任务大脑（可选）

两个滑块分别控制语音会话和任务推理。普通启动默认本地。停下语音再切换。需要云端时，在同一业务空间为所选型号开启模型调用，检查密钥的授权范围。共用一份「百炼配置」，只填域名和密钥。

| 大脑档位 | 精确模型 | 部署 |
|---|---|---|
| 本地 35B | `qwen/qwen4-35b-a3b` | LM Studio 加载 35B A3B，默认端口 12345，见本页第 11 节 |
| 云端 35B | `qwen4-35b-a3b` | 百炼按量计费，任务推理无需启动 LM Studio |
| 云端 Max | `qwen4-max` | 同一空间独立授权，按所选型号计费 |
| 本地 9B | `qwen3.5-9b` | [复用可选本机模型](#phone-vision)，LM Studio 单并发，关闭思考 |

已安装旧版任务组件的机器请按[第 20 节](#wechat-reader)更新 Agent 组件并重启工作台，启用新版请求检查和只读助手。程序自动排除 Harness 附加的工作目录。原有三个档位不需要下载 9B 或重编译语音后端。首次验证可在关闭语音的情况下提交一条虚构的短通知改写任务，在「后台任务」检查完成状态和正文。

两个云端档位使用[百炼 Chat Completions](https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope)。[官方模型能力](https://help.aliyun.com/zh/model-studio/text-generation-model)包含工具调用。保留安装器的独立 Harness 环境。选择云端大脑并确认后，可直接发布文字任务，使用 Mac 本地语音的任务通道，或另行启用[手机语音任务](#phone-tools)。多步任务可能产生多次调用。新任务只传任务原文、主动粘贴或补充的文字和必要工具结果，包括允许的系统状态或公开搜索结果。本地文件、目录、微信、持续记忆和电脑操作范围请用本地档。切换会清除待用资料，已提交的任务绑定原型号。重启后需选回同一个云端档，在「后台任务」手动继续。模型故障时不会自动换档。

百炼实时语音默认用于对话与感知。USB 手机输入可另外授权向选定的大脑下达任务，Mac 输入仍可从工作台独立提交文字任务。以下步骤适用于实时语音。

**需要准备的内容**。已有 Gateway 客户端环境可直接使用。新电脑完成[首页前两步](../README.md#install)，手机输入另装 `--only phone` 并完成 [USB 调试授权](#phone-usb)。复用已固定的 `websockets==16.0` 等依赖。仅使用百炼语音时，无需构建本地 Metal 后端、准备参考音或运行 LM Studio。若另选本地任务大脑处理多步工作，仍需运行 LM Studio。

1. 在百炼控制台选择已开通 [qwen3.8-omni-flash-realtime](https://help.aliyun.com/zh/model-studio/qwen3-8-omni-flash-realtime) 的北京或新加坡业务空间，复制该空间的 **API Host** 和对应 **API Key**。请填写专属域名，例如 `llm-xxx.cn-beijing.maas.aliyuncs.com`，其中 `llm-xxx` 换成自己的业务空间 ID。新加坡域名以 `.ap-southeast-1.maas.aliyuncs.com` 结尾。不要带 `https://`、端口或路径。[官方接入地址和鉴权](https://help.aliyun.com/zh/model-studio/omni-realtime-websocket-access) · [业务空间 ID](https://help.aliyun.com/zh/model-studio/obtain-the-app-id-and-workspace-id)
2. 打开工作台，将「语音」滑至「云端 百炼」，点击「百炼配置」，填写以上两项并保存。保存只检查格式，不联网。密钥输入框再次打开时留空可保留原值。也可直接编辑项目根目录下的 `secrets/bailian.json`，两个 JSON 字符串字段分别为 `api_host` 和 `api_key`。该文件是本机明文凭据，Git 已忽略整个 `secrets/` 目录，切勿分享或提交。GUI 在 macOS 新建文件的权限为 `0600`。移除配置可在停止语音后将两个字段值清空。
3. 选择 Mac 或 USB 手机输入，选定耳机作为输出。只发声音时用 Mac 输入并关闭「设置 → 输入与输出 → 启用摄像头」（Qt 在「设备」页）。手机模式同时使用后摄和手机麦克风。点击「启动语音」，分别确认所选功能后连接。**麦克风音频会持续上传，包括静音和环境声。** 视频开启时，每次开口最多上传一帧 JPEG。手机仅在本机和百炼均检测到开口时尝试上传，旁人说话也可能触发。手动测试还可能单独发送一张画面，按用量计费。日常工作台不保存原始音视频。实时语音不附加本地记忆、参考音或私有任务正文。
4. 「停止语音」后可切回本地，重新启动百炼须再次确认。默认启动仍选本地。百炼默认使用 Tina 音色和云端转写。断线时暂停采集并有限次重连，不自动切换语音模型，也不恢复上一连接的聊天记录。已受理的后台任务按第 21 节继续执行。

**核对物品细节**。按[室内复测](#phone-retest)用无字实物与有标识照片对照。手机每次开口最多尝试向实时会话发送一张完整画面。只有另行同意[百度识图或百炼图搜图](#phone-search)才会向对应服务额外发一张裁图。补读提示可另计实时用量，详见[断点和音色](#phone-retest)。

**停播与音量**。请戴好耳机。百炼保持原音量。USB 手机模式在检测到插话后先暂挂旧答，确认提问后优先回答，按[断点规则](#phone-retest)询问是否继续。Mac 独立输入不走手机断点逻辑。完整说“停一下”“先停一下”或“别说了”可让客户端停止待播内容，不额外播报确认。若转写为“听一下”，只在有实际播放重叠时按停播处理，仍可能误停。已送入声卡的音频无法撤回，服务端生成、背景和被静默的答复仍可能计费。

**播放与检测模式**。百炼常规播放队列预缓冲最多 150 毫秒，音频备足可提前播放。手机等待用户转写与精确问题核对的时间另计。默认 `server_vad`。仅在终端的百炼命令末尾可追加 `--bailian-vad semantic_vad` 或 `--bailian-vad semantic_vad_ec` 做单次对照，重连时保留选择。两种语义模式在[合成测试](PLAN.md#bailian-stop)里都过滤了背景人声，也漏过短停词。终端报告中的 `vad_mode` 记录本次选择，`stats.playback_stops` 记录命中次数，未命中时该项可缺省。核对静默效果时应同时观察是否只喊一次就停、下一问能否正常出声。

<a id="omni-budget"></a>

**核对百炼实时语音模型费**。更新源码后重启即可。停止语音时查看工作台运行日志或终端输出。终端报告的 `stats.omni_cny_min` 和 `stats.omni_cny_max` 按[官方区域价格](https://help.aliyun.com/zh/model-studio/qwen3-8-omni-flash-realtime)估算已有分项或输入输出总量的响应。分项齐全时两值相等。缺少分项时按对应方向的最低和最高价计算范围。缺少完整输入输出计数的响应单列为未计价，不能按免费理解。现场被打断的回复也可能计费。仅统计本次启动的 Omni 模型调用，不含其他服务、优惠或免费额度，最终以账单为准。

默认每个会话最长 240 秒。按[实时计费规则](https://help.aliyun.com/zh/model-studio/realtime)，每次生成都会重新计算上下文中的历史音画与文本。仅保持连接和被服务端 VAD 过滤的静音不收费。旁人开口可能触发回复和发图。频繁问答时可在终端用 `--session-seconds 75` 对照较短会话，会话切换会打断上下文并暂停采集。建议比较相同任务的总费用、有效回答数和接续体验。已有的[复刻音色](https://help.aliyun.com/zh/model-studio/qwen-omni-voice-cloning-user-guide)按所用模型计费，无需每次重新创建。

直接打开百炼工作台也可以使用下列命令。

```bash
.cache/m0/venv/bin/python main.py --gui --backend bailian
```

终端命令会实际连接云端，只有准备好授权设备与云传输后再执行。下面的 Mac 纯语音示例限制为一轮 30 秒的会话，按 Ctrl+C 可提前结束。

```bash
.cache/m0/venv/bin/python main.py --backend bailian --consent-devices --consent-cloud --no-video --sessions 1 --session-seconds 30
```

手机音画使用同一配置，以下示例同样限一轮。默认输出须在系统设置中选好耳机。

```bash
.cache/m0/venv/bin/python main.py --backend bailian --consent-devices --consent-cloud --phone-usb --sessions 1 --session-seconds 30
```

**排查与验收**。客户端会自动将 API Host 拼成完整的 WSS 地址。收到 `session.created` 后仍须等待 `session.updated`。遇到 `Model.AccessDenied`，请由超级管理员在对应业务空间的「模型列表」核对目标模型的「模型调用」开关，另查 API Key 的自定义模型范围。[百炼权限管理](https://help.aliyun.com/zh/model-studio/permission-management-overview)

连接日志和终端统计不保存凭据。终端默认报告在 `output/m1/bailian.json`，含收到的用量计数，账单以控制台为准。真实验收时依次核对云端转写、耳机出声、对准 A 开口后转向 B、播报时插话、停止后采集释放。最新进展见[开发计划](PLAN.md)。

<a id="bailian-voice"></a>
### 百炼实时音色（可选）

预设 Tina 只需要实时语音模型。复刻使用单独的 [Omni 音色接口](https://help.aliyun.com/zh/model-studio/qwen-omni-voice-cloning)，可能产生一次创建费。后续语音按实际用量计费。已有百炼实时语音的机器更新代码并重启工作台即可，不增加本地语音模型。新装的 Gateway 自检只读模板，校验失败会提示，仍可使用 Tina。

1. 核对当前业务空间的「模型列表」。实时对话使用 `qwen3.8-omni-flash-realtime`，创建和查询复刻音色使用 `qwen-voice-enrollment`。出现 `403 Model.AccessDenied` 时请分别核对目标模型的「模型调用」权限和密钥自定义范围。[百炼权限管理](https://help.aliyun.com/zh/model-studio/permission-management-overview)
2. 停止语音，打开「百炼配置」。首次填入或修改凭据后，先「保存到本机」，再重新打开。SwiftUI 和 Qt 都有「实时音色」一栏。只有具备所需的云端复刻授权时才选择「创建并使用银狼…」，阅读确认框后点「同意上传并创建」。
3. 程序只接受随仓库提供的 `voices/silverwalf_voice.wav`，不会取用设备录音或用户在本地语音页另选的 WAV。先查同一空间、模板和目标模型的匹配音色，能复用时不上传。新建时通过 HTTPS 提交一次模板，创建完成后自动选中。创建过程不启动麦克风。
4. 若结果未知，点击「核对创建结果」只查询，不重传。未查到时先到控制台确认，确需重建再单独同意。音色选择存入 Git 忽略的 `secrets/bailian-voice-*.json`，不含 API Key 或音频。切换业务空间时分开存储。切回 Tina 不会删除云端音色。
5. 启动百炼实时语音并单独同意传输，客户端在打开设备前检查专属音色回执。若不匹配，会话终止。可在「百炼配置」切回 Tina 排查。工作台与终端共用本机选择。测试时用同一句短问和一段数字对照发音、响应时间与打断，真人反馈和原始材料只留在本机。

**已开通模型仍返回 HTTP 403** 时，注意区分错误码。`AllocationQuota.FreeTierOnly` 表示当前请求受免费额度限制。若列表查询就被拒绝，程序不会上传模板。

1. 使用北京地域时，在电脑端的[业务空间管理](https://bailian.console.aliyun.com/cn-beijing/settings/workspace)核对 API Host，确认登录的账号包含当前业务空间。
2. 打开[免费额度](https://bailian.console.aliyun.com/cn-beijing/costing-balance/free-quota)。若默认筛选下搜不到 `qwen-voice-enrollment`，先选「额度用尽或过期模型」，再按完整模型代码搜索。
3. 核对该行的额度及「用完即停」状态。若决定按量付费，只调整该模型所在行的开关，并核对确认框内的模型代码。关闭后该模型后续调用可按量计费，额度耗尽后可能无法重新开启。J.A.C. 不会自行修改此设置。详情见[百炼免费额度规则](https://help.aliyun.com/zh/model-studio/new-free-quota)。
