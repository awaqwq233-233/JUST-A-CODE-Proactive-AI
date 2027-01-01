# J.A.C. · Just A Code

A multimodal assistant for voice conversations, visual questions and user-authorized tasks. The current release is a Mac desktop prototype. The confirmed roadmap starts with a chest-mounted Xiaomi MIX 2S and two voice paths, followed by wired DIY glasses and field trials. Screen-aware Mac task execution is a later extension. The installation commands below deploy the existing desktop release on Apple Silicon. [Roadmap](docs/PLAN.md) · [Setup guide](docs/INSTALL.md)

J.A.C. 的目标是随身主动 AI 管家。你看向一件展品时可以直接问“这是什么”。未来，助手也可以先静默核对，等合适的时机讲一句。当前 **Mac 桌面原型** 默认使用本地 MiniCPM，另有可选的 Qwen 任务模型和本机长期记忆。工作台可选[百炼实时语音](docs/INSTALL.md#bailian)。两条路径都完成了 Mac 真人纯语音测试和[手机室内音画首测](docs/PLAN.md#phone-av-live)。

| 开发阶段 | 目标及当前进度 |
|---|---|
| 一 · 胸前手机 | MIX 2S 后摄和麦克风、Mac 耳机输出已完成[第五轮室内真人测试](docs/PLAN.md#phone-round5)。两路现支持[语音问型号、插话优先和原声续播](docs/PLAN.md#phone-priority)，待真人复测。确认语音体验后再开发主动提问。 |
| 二 · DIY 眼镜 | 通过主动发问和 MIX 2S 室内验收后，将镜架摄像头通过镜腿线缆接到 Mac，在景点、博物馆和街道反复实测准确性、速度与开口时机。 |
| 三 · 长期 DLC | 以后按需扩展看到 Mac 屏幕后定位窗口、读取实际数据和执行任务等能力。前两阶段集中完成视觉与主动交互。 |

接手开发先读[项目计划与当前进度](docs/PLAN.md)和[最近变更](docs/CHANGELOG.md)。新工作台和两路手机语音已接入[授权任务](docs/INSTALL.md#phone-tools)。根据画面自动关联 Mac 活动窗口仍在规划中。

<a id="install"></a>

## 在新 Mac 上部署 / Install on a new Mac

以下命令适用于 **Apple Silicon、macOS 14 或更高版本、Python 3.11**。在同一个终端逐条执行。安装脚本准备 Python 运行环境；固定后端源码、Metal 引擎和模型还需要下面的步骤。新机部署现有桌面版不需要百炼密钥或 MIX 2S。

### 1. 准备工具并取得项目

安装 Xcode Command Line Tools，等待系统安装窗口完成。若已安装，可直接进行下一步。

```bash
xcode-select --install
```

安装 [Homebrew](https://brew.sh/) 并按其安装提示将 brew 加入 PATH，然后安装 Python 和 CMake。

```bash
brew install python@3.11 cmake
```

```bash
git clone https://github.com/awaqwq233-233/JUST-A-CODE-Proactive-AI.git
```

```bash
cd JUST-A-CODE-Proactive-AI
```

### 2. 安装 Gateway 环境

```bash
python3.11 new_computer_download/setup_new_computer.py --only gateway
```

安装器创建 `.cache/m0/venv`，准备 GUI、CPU 转写、独立 Harness 和记忆环境，并执行相应自检。Python 包默认优先用国内镜像，失败回退官方源。遇到下载或校验错误，先按输出修复或重试，再进入下一步。[独立安装阶段与故障排查](docs/INSTALL.md)

**macOS 26 及以上默认使用 SwiftUI 和 AppKit 原生工作台。** 安装器用本机 macOS 26 或更新 SDK 编译并签名，模型滑块和操作按钮使用 Apple Liquid Glass。已有安装沿用原启动命令，首次启动时自动构建。较早系统或本机编译失败时保留 Qt 界面。[原生界面、检查与兼容模式](docs/INSTALL.md#mac-workbench)

使用 MIX 2S 时，从仓库根目录执行[手机安装](docs/INSTALL.md#phone-usb)。**已有本地后端的机器先做[补丁升级](#upgrade-phone)，再安装手机组件。**安装器验证 USB 桥接、Vision 和查图浏览器，首次最多另下载约 600 MB 的 SigLIP 2、SenseVoiceSmall 和 BGE 编码器。已有校验通过的 BGE 文件时可离线复用。Mac 用随附的公开示例和合成语料拟合话题和词元分类器，帮助分清用户正在展示的物品、所问的型号和被转述的请求。更新手机组件时会一并生成新参数，不读个人记忆或录音。已配置本地后端时还会准备同一参考音的数字和常用提示。只用云端声音可加 `--skip-phone-voice`，仍可在 Mac 比对图片。

```bash
python3.11 new_computer_download/setup_new_computer.py --only phone
```

本地语音还可以[按需增加同帧复核](docs/INSTALL.md#phone-vision)。本机已加载 Qwen3.5 9B 且勾选本次许可时，可用它再看同一张开口图，核对物品、数量、材质和读数。它也能单独作为任务大脑，选择任务模型不会自动打开 9B 看图权限。百炼实时语音无需安装本地语音或复核模型。手机解码使用同一 Python 环境中的独立进程。已有环境可通过 `--only ffmpeg` 单独检查解码能力。用过旧版后台任务的机器请按[安装指南第 20 节](docs/INSTALL.md#wechat-reader)更新 Agent 组件和微信只读助手。

开发者可另行运行[双人语音离线对照](docs/INSTALL.md#phone-separation)。实验使用系统合成音，单独安装分离模型。日常使用本地和百炼语音均可跳过。

**只用百炼实时语音时**，完成上面的环境安装后即可打开工作台，跳过本地模型下载和后端构建。

```bash
.cache/m0/venv/bin/python main.py --gui --backend bailian
```

工作台的**语音**滑块可选本地 MiniCPM 或云端百炼。**任务大脑** 可选本地 35B A3B、云端 35B A3B、云端 Max 或[本地 9B](docs/INSTALL.md#phone-vision)。两项独立，默认使用本地语音和本地 35B。停止语音后可点按或拖动切换，也可聚焦滑块后用数字键直达各档。无需打开麦克风，直接在对话区输入文字或从「任务与资料」发布任务。

在「百炼配置」填写同一业务空间的 API Host 与 API Key，云端模型共用已忽略的 `secrets/bailian.json`。云端任务经确认后会发送任务文字、粘贴资料和必要工具结果。J.A.C. 在转发前核对任务输入并排除 Harness 自动附加的本机工作目录。云端语音另行确认，启动后持续发送麦克风音频。启用视频时，每次开口向实时语音会话最多发送一张图。手机会先在 Mac 上核对开口，旁人讲话也可能触发。USB 模式的续播确认、算式或型号短句可由已选云端音色补读，可能另计实时用量。[问型号时的联网方式](docs/INSTALL.md#phone-search)单独确认。停止后可在日志核对[实时语音模型费估算](docs/INSTALL.md#omni-budget)。[配置、传输范围及排查](docs/INSTALL.md#bailian)

百炼实时语音默认用 Tina。可选的[银狼音色复刻](docs/INSTALL.md#bailian-voice)需要单独开通 `qwen-voice-enrollment`。安装只在本机校验随仓库提供的模板。停止语音后，在「百炼配置」单独确认创建才会上传模板。切回 Tina 会保留已创建音色。银狼音色已通过真实服务创建、会话回执和 Mac 耳机听辨。

百炼播报保持原音量，识别到完整的“停一下”后静默停播。音频提前到齐就提早播放，首包后的预缓冲上限仍为 150 毫秒。[合成语音对照](docs/PLAN.md#bailian-stop)中，默认开口检测漏句最少。一次有背景声的[蓝牙耳机真人复测](docs/PLAN.md#bailian-retest)中，银狼听到一次停播指令就停下，没有播报确认，下一问正常，数字听辨清楚。近距离同伴讲话的干扰仍待验证。

### 3. 在仓库外准备固定后端

给源码、编译产物和模型选择一个持久目录。以下示例使用用户目录中的 JAC-backend；已有安装可复用同版目录。第一次安装时逐条执行。

```bash
export JAC_BACKEND_ROOT="$HOME/JAC-backend"
```

```bash
mkdir -p "$JAC_BACKEND_ROOT"
```

```bash
export JAC_DEMO_DIR="$JAC_BACKEND_ROOT/MiniCPM-o-Demo"
```

```bash
export JAC_ENGINE_DIR="$JAC_BACKEND_ROOT/llama.cpp-omni"
```

```bash
export JAC_MODEL_DIR="$JAC_BACKEND_ROOT/MiniCPM-o-4_5-gguf"
```

```bash
git clone https://github.com/OpenBMB/MiniCPM-o-Demo.git "$JAC_DEMO_DIR"
```

```bash
git -C "$JAC_DEMO_DIR" checkout 47709a9210dfd71afa76c058e017fc8c4db5c8d2
```

```bash
git clone https://github.com/tc-mb/llama.cpp-omni.git "$JAC_ENGINE_DIR"
```

```bash
git -C "$JAC_ENGINE_DIR" checkout 873056743b74e1a4ce5dcf7290e2298428e214db
```

在新检出的引擎上应用仓库登记的组合补丁，然后编译 Metal 后端。旧安装的补丁升级流程见[安装指南](docs/INSTALL.md)。

```bash
git -C "$JAC_ENGINE_DIR" apply "$PWD/new_computer_download/patches/engine-loopback-native-voice.patch"
```

```bash
cmake -S "$JAC_ENGINE_DIR" -B "$JAC_ENGINE_DIR/build" -DCMAKE_BUILD_TYPE=Release -DGGML_METAL=ON -DLLAMA_OPENSSL=OFF -DLLAMA_CURL=OFF -DLLAMA_BUILD_TESTS=OFF
```

```bash
cmake --build "$JAC_ENGINE_DIR/build" --target llama-omni-server llama-omni-cli --parallel 4
```

### 4. 下载感知模型并校验

使用项目环境中的 hf 下载锁定的主权重、视觉、音频、TTS 与 Token2Wav 文件。若本地网络访问 Hugging Face 困难，可在这条命令前设置 `HF_ENDPOINT=https://hf-mirror.com`；镜像制品使用同一套 SHA256 校验。

```bash
.cache/m0/venv/bin/hf download openbmb/MiniCPM-o-4_5-gguf MiniCPM-o-4_5-Q4_K_M.gguf audio/MiniCPM-o-4_5-audio-F16.gguf vision/MiniCPM-o-4_5-vision-F16.gguf tts/MiniCPM-o-4_5-tts-F16.gguf tts/MiniCPM-o-4_5-projector-F16.gguf token2wav-gguf/encoder.gguf token2wav-gguf/flow_matching.gguf token2wav-gguf/flow_extra.gguf token2wav-gguf/hifigan2.gguf token2wav-gguf/prompt_cache.gguf --revision db25077c33951fe163b42986fba0132e279872a2 --local-dir "$JAC_MODEL_DIR"
```

下载两个原生音色前端模型并自检，随后核对版本、补丁、模型哈希和端口。

```bash
.cache/m0/venv/bin/python new_computer_download/prepare_native_voice.py --model-dir "$JAC_MODEL_DIR/voice-frontend" --download-models --self-test
```

```bash
.cache/m0/venv/bin/python new_computer_download/start_m0_backend.py --demo-dir "$JAC_DEMO_DIR" --engine-dir "$JAC_ENGINE_DIR" --model-dir "$JAC_MODEL_DIR" --verify-sha --preflight
```

端口冲突时先检查占用者。本地链路使用 8006、8007、22400 和 22500。[固定版本和哈希](backend.lock.json)

首次配置 MIX 2S 本地语音时，第 2 步可能因后端尚未安装而跳过预制。预检成功后，在当前终端保留三个后端目录变量，关闭工作台和后端，先生成再检查参考音片。更换参考音也需重做。[自定义参考音说明](docs/INSTALL.md#phone-usb)

```bash
.cache/m0/venv/bin/python new_computer_download/prepare_phone_voice.py
```

```bash
.cache/m0/venv/bin/python new_computer_download/prepare_phone_voice.py --check
```

### 5. 运行现有桌面版

需要使用本地 35B 任务大脑时，安装支持 Qwen4 的 [LM Studio](https://lmstudio.ai/)，下载并加载 `qwen/qwen4-35b-a3b`，上下文设为 **15000**，启动本地服务并将端口设为 **12345**。以下命令从项目根目录验证模型标识和真实回复。

```bash
.cache/m0/venv/bin/python verify_model.py
```

启动图形界面。

```bash
.cache/m0/venv/bin/python main.py --gateway --gui
```

首次使用本地语音时，打开「设置 → 语音服务 → 后端路径设置」，选择第 3 步的 Demo、引擎和模型目录。点击顶部「启动后端」，等后端就绪。首页可切换输入来源和耳机。「设置 → 输入与输出」提供设备刷新、摄像头、Mac 麦克风与增益，「语音服务」提供转写和参考音频。点击「启动语音」后按 macOS 提示授权。左侧「后台任务」显示正在执行的步骤、进度和交付文件。暂停可直接操作，取消前核对选中的任务。Qt 兼容界面和可选桌面控制见[安装指南](docs/INSTALL.md#mac-workbench)。

在首页选择「USB 手机后摄与麦克风」，保留本地转写或选择百炼语音。在设置的 **问型号时** 选择[联网方式](docs/INSTALL.md#phone-search)。启动语音时确认本次授权。对准单个物品，直接问“这是什么型号”“这是什么手柄”或“这部手机是哪一款”。系统取开口时的一张照片，不要求物品上有文字、Logo 或包装。对有可核对型号的同一物品，还可接着问“后盖什么材质”“那边框呢”。画面变化时会重新判断所指对象。

**口语和核对。** 可以先讲背景再问型号，也可以说“只在本机看，别上传”。只想问常识或改口时，原句中的限制会参与取景判断。百炼语音可能在转写完成前已收到开口图。需要全程本地时，请在开始前选本地语音并关闭联网搜索和云端任务。两路都能在 Mac 上核对部分仪表和实物计数。型号、参考款和系列分别报告，[实测记录](docs/PLAN.md#natural-questions)列出了仍可能认错的情况。只需要听包装上的字，可以说“把标签上型号这一栏里的字符念一遍”。

**取景和测试。** 首页显示 MIX 2S 实时画面。展开「测试工具」才会出现「识别当前画面」和「识别物品型号」。手动测试读取点击时的画面，沿用本次会话的授权。百炼每次测试可能另发一张图并产生费用。

| 问型号时 | 搜索服务收到的内容 |
|---|---|
| 百度识图＋必应（默认选中） | 单独确认后向百度发一张去除元数据的中央裁图。必应只收受限产品词，Mac 比对公开缩略图和不同网站说明。 |
| 仅必应 | 向必应发送受限产品词或机身代号，不向搜索站传图。 |
| 百炼图搜图（仅百炼语音可选） | 单独向百炼提交一张裁图，按模型与工具用量另计费。 |
| 关闭联网搜索 | 只保留普通视觉问答和本机标识核对。 |

上述设置只决定额外检索。百炼实时语音仍按独立授权接收声音和开口画面。单问“这是什么”和配色不触发额外搜索。**品牌补查默认关闭。** 只在工作台的本次检索确认框中额外勾选“单问品牌且本机难辨时”以后，单独问品牌才可能按所选方式传图或发产品词。已有可靠型号时直接读出。检测到人脸、二维码、标识冲突或敏感内容时跳过额外检索。请避开私人环境。相似图只能提供候选，同壳不同版本可能只能认出系列。

**播报中可以插话。** 例如数到一半问“三加五等于多少”，助手先暂停、回答，再问要不要接着数。说“继续”从断点接回，“不用了”放弃。本地预制数列会把打断时没念完的数字重新说完整。数列、短答和续播确认沿用当前路径的音色。单独说“别说了”或“停一下”会清空余音。背景误触发可能造成短暂停顿。

**讲解中也能插话。** 本地语音可以讲短故事或分步解释。听到一半可以先问别的问题，等答完再说“把刚才的故事讲完”。长答与续问使用本连接的参考音。后台工作独立运行。会话轮换时短暂停止采集，跨重连的半句话可能需要重说。

**看图和追问。** 问“这是什么型号，后盖用的什么材料”，部分可核验的候选会按型号和部件读取原厂资料，出处留在 Mac。看过两件物品后，可以问“第一件叫什么来着”，同一连接中最多保留 90 秒已完整播出的短答用于复述。本机可以核对菜单、直尺、营业时段、尺寸图和部分仪表读数。例如问“我五点半到还能入场吗”，会先查当天时段和停止入场规定。问“净重折成多少克”时，会保留原答的量名并在本机换算。镜头读数、遮挡和图例会影响答案，外观相同的版本也可能分不开。

**连续追问。** 查过“上海明天的天气”，可以接着问“后天呢”“晚上要带伞吗”“换成杭州呢”。问完本机内存可以问“跟刚才比呢”。同一次连接中保留最近的查询条件 45 秒，换话题会清除。

**查进度和复听。** 开启手机语音任务后，可以打断播报问“刚才的后台任务完成了吗”，听完再说“刚刚那条后台任务结果没听清，再说一遍”。查进度会重新核对任务状态。同一连接还保留完整原声时，可以直接重播已经核对的结果，无需再执行任务。

**把工作交给后台。** 在「设置 → 语音服务」中开启「用手机语音下达任务」，按[说明](docs/INSTALL.md#phone-tools)确认本次权限。可以问“看看处理器和内存”“本机开了多久”“硬盘还有多少可用空间”“上海明天要不要带伞”，或者说“看看这个杯子是什么材质，联网查保养方法”。生成文件和查网页时可以接着聊天，前台安静后才播报结果。打开「后台任务」查看进度、来源和已生成的文件。问“后台还有几项任务”可以听到当前语音会话的概况。“暂停刚才的任务”单独控制后台工作。关闭语音不会撤销已经受理的任务。

一次可以问“查查电脑 CPU 和广州明天的天气”。机器读数留在本机，天气查询在后台单独执行。也可以说“把眼前菜单的品名和单价做成表格”“搜三篇节水案例，写一份带链接的报告”或“做一份四页的读书会演示文稿”。文档会附上实际读过的公开来源。交付后请到「后台任务」查看文件，清单仍需留意漏项。使用云端语音时，授权范围内的读数会交给所选音色播报。

还可以说“帮我看看电脑还有多少电，顺手帮我查一下上海博物馆周五几点闭馆”。电量直接答，场馆问题单独交到后台。要保留一份本机状态，可以说“给我写一份本机内存和 CPU 的占用情况报告”。查看报告时，注意区分已读来源、仅有摘要和未能核对的项目。

如果临时改口，尚未提交时可以说“刚才那条不用查了”。已经接到后台的工作，会在插话时照常运行。要停止最近一次查询，可以明确说“取消刚才的查询”。不确定是哪一笔时，在「后台任务」里按名称选择。

[室内复测与已知限制](docs/INSTALL.md#phone-retest)

区县天气可以连城市一起问，例如“杭州市西湖区明天会下雨吗”。[区县代表点与适用范围](docs/PHONE_REGIONS.md)随代码提供，无需定位权限。

<a id="upgrade-phone"></a>

**已有安装升级。** 已经有本地后端的机器，先停止后端并退出工作台。工作台保存过引擎目录时，在项目根目录运行下方命令。已按第 3 步用当前补丁新建后端的机器及只用百炼语音的机器可以跳过。

```bash
.cache/m0/venv/bin/python new_computer_download/update_native_backend.py --build
```

再[更新手机组件和重建本地音色缓存](docs/INSTALL.md#phone-usb)。新版支持 `phone_explain=1`，可复用既有 MiniCPM 和 Whisper 权重。也可以运行[静音插话检查](docs/INSTALL.md#native-overlap)，无需启动摄像头、麦克风或扬声器。

模型、后端检出、运行缓存、实际录音录像、私有任务及密钥保存在 Git 仓库之外或忽略目录中。[安装脚本与依赖清单](new_computer_download/) · [桌面技术契约](docs/ARCHITECTURE.md) · [历史验收](docs/HISTORY.md)
