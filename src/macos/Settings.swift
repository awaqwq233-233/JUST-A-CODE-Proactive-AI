import SwiftUI
import UniformTypeIdentifiers

struct DevicePicker: View {
    @EnvironmentObject var model: Workbench
    let input: Bool
    var body: some View {
        let selection = model.binding(input ? "gateway_input_device" : "gateway_output_device", -1)
        let devices = model.devices.filter { $0.flag(input ? "input" : "output") }
        Picker(input ? "Mac 麦克风" : "声音输出", selection: selection) {
            Text("系统默认").tag(-1)
            ForEach(devices.indices, id: \.self) { i in
                let id = devices[i]["id"] as? Int ?? i
                Text("\(id) · \(devices[i].text("name"))").tag(id)
            }
            if selection.wrappedValue >= 0 && !devices.contains(where: { $0["id"] as? Int == selection.wrappedValue }) {
                Text("\(selection.wrappedValue) · 设备未找到").tag(selection.wrappedValue)
            }
        }
    }
}

struct Preferences: View {
    @EnvironmentObject var model: Workbench
    var body: some View {
        VStack(spacing: 0) {
            options
            Divider()
            HStack {
                Text(model.unlocked ? "会话设置在下次启动时生效" : "停止语音后可以修改设置").foregroundStyle(.secondary)
                Spacer()
                if !model.cloudVoice && !model.phone && model.config.flag("gateway_transcription_enabled") {
                    Button("清除网站缓存") { model.send("forgetWebsites") }.disabled(model.phase != "live")
                }
            }.padding()
        }
    }

    var options: some View {
        Form {
            Section("输入与输出") {
                Picker("输入来源", selection: model.binding("gateway_phone_usb", false)) {
                    Text("Mac").tag(false)
                    Text("USB 手机").tag(true)
                }.pickerStyle(.segmented)
                if !model.phone {
                    DevicePicker(input: true)
                    Toggle("启用摄像头", isOn: model.binding("omni_video_enabled", true))
                    number("摄像头编号", "gateway_camera", 0...20)
                }
                DevicePicker(input: false)
                Button("刷新设备列表", systemImage: "arrow.clockwise") { model.send("devices") }
                number("视频帧率", "omni_fps", 5...10)
                let gain = model.binding("omni_mic_gain", 1.0)
                LabeledContent("麦克风增益") {
                    Slider(value: gain, in: 0.1...8, step: 0.1).frame(maxWidth: 250)
                    Text(String(format: "%.1f ×", gain.wrappedValue)).monospacedDigit().frame(width: 60)
                }
            }
            Section("语音服务") {
                if model.cloudVoice {
                    LabeledContent("百炼语音", value: "Qwen3.8 Omni Flash Realtime")
                    Button("管理百炼音色…") { model.send("credentials") }
                    Text("实时语音负责转写、视觉问答和语音回复。手机任务需另行授权。").foregroundStyle(.secondary)
                } else {
                    Toggle(model.phone ? "本地转写与视觉问答" : "本地转写与电脑任务",
                           isOn: model.binding("gateway_transcription_enabled", true))
                    if model.canVisionReview {
                        let review = model.visionReviewNotice
                        Toggle(review.text("label"), isOn: $model.visionReviewSelected)
                            .help(review.text("body"))
                        Text(review.text(model.usesVisionReview ? "body" : "hint"))
                            .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    }
                    path("参考音频", "omni_ref_audio", folder: false)
                    path("Whisper 模型目录", "whisper_model_dir", folder: true)
                    TextField("本机 Gateway", text: model.binding("gateway_url", ""))
                    Button("后端路径设置") { model.panel = .backend }.disabled(model.state.flag("owned"))
                }
                if model.canSearch {
                    Picker("问型号时", selection: $model.searchChoice) {
                        ForEach(ModelSearch.allCases, id: \.self) { mode in
                            if mode != .image || model.cloudVoice {
                                Text(model.searchOption(mode).text("label")).tag(mode)
                            }
                        }
                    }
                    Text(model.searchHint).foregroundStyle(.secondary)
                    Toggle("用手机语音下达任务", isOn: $model.phoneToolsSelected)
                    Text(model.toolsNotice.text("hint") + "每次启动单独确认。").foregroundStyle(.secondary)
                }
                number("会话轮换（秒）", "gateway_session_seconds", 5...240)
                number("异常重连次数", "gateway_retry_limit", 0...10)
            }
            Section("大脑与百炼") {
                LabeledContent("当前任务大脑", value: Workbench.models[model.brain])
                if model.localBrain || model.usesVisionReview {
                    TextField("本地大脑地址", text: model.binding("gateway_brain_url", ""))
                        .onSubmit { applyURL() }
                }
                Button("百炼配置", systemImage: "key") { model.send("credentials") }
                Text("百炼语音、云端任务和图搜图共用业务空间，分别授权。").foregroundStyle(.secondary)
            }
        }
        .formStyle(.grouped).disabled(!model.unlocked)
        .onDisappear { if model.unlocked && model.localBrain { applyURL() } }
    }

    /// 仅向本机地址验证器提交用户填入的 URL。
    func applyURL() { model.send("localURL", ["url":model.config.text("gateway_brain_url")]) }

    /// 用步进器约束与 Python 入口一致的数值范围。
    func number(_ label: String, _ key: String, _ limits: ClosedRange<Int>) -> some View {
        let value = model.binding(key, limits.lowerBound)
        return Stepper(value: value, in: limits) { LabeledContent(label, value: String(value.wrappedValue)) }
    }

    /// 参考音与模型目录使用不同的系统选择器过滤条件。
    func path(_ label: String, _ key: String, folder: Bool) -> some View {
        HStack {
            TextField(label, text: model.binding(key, "")).truncationMode(.middle)
            Button("选择…") {
                if let url = choose(label, folders: folder, types: folder ? [] : [.wav]).first { model.config[key] = url.path }
            }
        }
    }
}

struct Credentials: View {
    @EnvironmentObject var model: Workbench
    @Environment(\.dismiss) private var dismiss
    @ViewState private var host = ""
    @ViewState private var key = ""
    private var voice: Fields { model.credentials.object("voice") }
    private var edited: Bool { host != model.credentials.text("host") || !key.isEmpty }

    /// 创建时单独确认上传，恢复只查列表，选择已存音色仅写本机索引。
    private func chooseVoice() {
        let action = voice.text("action")
        guard !model.voiceBusy, !edited, !action.isEmpty else { return }
        let upload = action == "create"
        if upload && !confirm("创建并使用银狼音色？", model.credentials.text("voiceConsent"), "同意上传并创建") { return }
        model.voiceBusy = true
        model.send("voiceSelection", ["action":action, "host":host, "consent":upload])
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            Label("百炼配置", systemImage: "key.fill").font(.title2.bold())
            Text("语音和两个云端大脑共用此配置。保存时只检查格式，不发起推理。")
                .foregroundStyle(.secondary)
            Grid(alignment: .leading, verticalSpacing: 14) {
                GridRow { Text("API Host"); TextField("业务空间 ID.cn-beijing.maas.aliyuncs.com", text: $host) }
                GridRow {
                    Text("API Key")
                    SecureField(model.credentials.flag("exists") ? "已配置，留空保留原密钥" : "对应业务空间的 API Key", text: $key)
                }
            }.textFieldStyle(.roundedBorder).controlSize(.large)
            Text("仅填域名，无需协议和路径。密钥在本机 secrets/bailian.json 中明文保存，已排除在 Git 之外。")
                .fixedSize(horizontal: false, vertical: true).font(.callout).foregroundStyle(.secondary)
            Divider()
            HStack {
                Label("实时音色", systemImage: "waveform")
                Text(voice.text("label", "Tina")).foregroundStyle(.secondary)
                Spacer()
                if model.voiceBusy { ProgressView().controlSize(.small) }
                Button(voice.text("button", "请先保存百炼配置")) { chooseVoice() }
                    .disabled(edited || voice.text("action").isEmpty)
            }
            Text(edited ? "请先保存并重新打开配置，再管理此空间的音色。" :
                    voice.text("message", "音色选择即时保存，下次启动百炼语音时生效。切回 Tina 会保留云端音色。"))
                .fixedSize(horizontal: false, vertical: true).font(.callout).foregroundStyle(.secondary)
            HStack {
                Spacer()
                Button("关闭") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("保存到本机") {
                    model.send("saveKey", ["host":host, "key":key])
                    key = ""
                }.buttonStyle(.glassProminent).keyboardShortcut(.defaultAction)
            }
        }.padding(26).frame(width: 525).onAppear { host = model.credentials.text("host") }
            .disabled(model.voiceBusy).interactiveDismissDisabled(model.voiceBusy)
    }
}

struct BackendSettings: View {
    @EnvironmentObject var model: Workbench
    @Environment(\.dismiss) private var dismiss
    @ViewState private var profile: Fields = [:]
    var body: some View {
        VStack(alignment: .leading, spacing: 17) {
            Text("本地后端路径").font(.title2.bold())
            path("MiniCPM-o-Demo", "demo_dir")
            path("llama.cpp-omni 引擎", "engine_dir")
            path("GGUF 模型", "model_dir")
            Toggle("启动时校验模型 SHA256", isOn: Binding(get: { profile.flag("verify_sha") }, set: { profile["verify_sha"] = $0 }))
            HStack {
                Spacer()
                Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("保存") {
                    model.profile = profile
                    model.send("profile", profile)
                }.buttonStyle(.glassProminent).keyboardShortcut(.defaultAction)
            }
        }.padding(24).frame(width: 580).onAppear { profile = model.profile }
    }

    /// 路径待用户保存后才提交给固定启动器。
    func path(_ label: String, _ key: String) -> some View {
        VStack(alignment: .leading) {
            Text(label).foregroundStyle(.secondary)
            HStack {
                TextField("选择目录", text: Binding(get: { profile.text(key) }, set: { profile[key] = $0 }))
                Button("浏览…") { if let url = choose(label, folders: true).first { profile[key] = url.path } }
            }
        }
    }
}

struct Diagnostics: View {
    @EnvironmentObject var model: Workbench
    var body: some View {
        VStack(alignment: .leading) {
            HStack {
                Label("本次运行", systemImage: "terminal").font(.headline)
                Spacer()
                Button("清空显示") { model.logs = [] }
            }
            ScrollView {
                Text(model.logs.joined(separator: "\n")).font(.system(.callout, design: .monospaced))
                    .frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled).padding(14)
            }.surface()
        }.padding(22)
    }
}

struct TaskComposer: View {
    @EnvironmentObject var model: Workbench
    @Environment(\.dismiss) private var dismiss
    @ViewState private var text = ""
    @ViewState private var paste = ""
    @ViewState private var files: [String] = []
    @ViewState private var folders: [String] = []
    @ViewState private var actions = false
    @ViewState private var workspace = ""
    @ViewState private var edit = false
    @ViewState private var python = false
    @ViewState private var node = false
    @ViewState private var origins = ""
    @ViewState private var apps: [String] = []

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Text("任务与资料").font(.title2.bold())
                Spacer()
                Text("Qwen · " + Workbench.names[model.brain]).foregroundStyle(.secondary)
            }.padding(22)
            Form {
                Section("任务要求") {
                    TextEditor(text: $text).frame(minHeight: 76)
                    if !model.localBrain {
                        Text("任务、粘贴文字和必要工具结果将发送至百炼。文件、微信和电脑操作范围请使用本地大脑。")
                            .foregroundStyle(.secondary)
                    } else if model.canStageInputs {
                        Text("可直接发布，或只选择资料留给下一项语音任务。").foregroundStyle(.secondary)
                    } else if model.phone {
                        Text("可直接发布文字任务。要把资料留给下一项手机语音任务，请先在「设置 → 语音服务」开启任务。")
                            .foregroundStyle(.secondary)
                    }
                }
                Section("本次资料") {
                    if model.localBrain {
                        HStack {
                            Button("选择文件…") { files = choose("选择文件", multiple: true).prefix(40).map(\.path) }
                            Button("选择目录…") { folders = choose("选择目录", folders: true, multiple: true).prefix(4).map(\.path) }
                            Spacer()
                            Button("清除资料") { files = []; folders = []; paste = ""; actions = false }
                        }
                        if !files.isEmpty || !folders.isEmpty {
                            Text((files + folders).joined(separator:"\n")).font(.caption).textSelection(.enabled)
                        }
                    }
                    Text("可粘贴本次要处理的文字").foregroundStyle(.secondary)
                    TextEditor(text: $paste).frame(minHeight: 90)
                }
                if model.localBrain {
                    Section("仅授权本次任务") {
                        Toggle("允许指定范围内的电脑操作", isOn: $actions)
                        if actions { actionOptions }
                    }
                }
            }.formStyle(.grouped).disabled(model.submittingThisPanel)
            SubmissionFeedback().padding(.horizontal, 20)
            HStack {
                Spacer()
                Button(model.submittingThisPanel ? "关闭" : "取消") { dismiss() }.keyboardShortcut(.cancelAction)
                let empty = text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                Button(empty && model.canStageInputs ? "留给下一项任务" : "发布任务") { submit() }
                    .buttonStyle(.glassProminent).keyboardShortcut(.return, modifiers: .command)
                    .disabled(!model.canSubmit || (!model.canStageInputs && empty))
            }.padding(20)
        }.frame(width: 660, height: 610).onAppear { text = model.compose }
    }

    @ViewBuilder var actionOptions: some View {
        HStack {
            Button("选择工作目录…") { workspace = choose("工作目录", folders: true).first?.path ?? workspace }
            Text(workspace).lineLimit(1).truncationMode(.middle)
        }
        Toggle("允许修改此目录中的文本和代码，保留恢复副本", isOn: $edit)
        Toggle("允许在隔离环境中运行 Python", isOn: $python)
        Toggle("允许在隔离环境中运行 JavaScript / Node.js", isOn: $node)
        TextField("允许操作的网站，每行一个完整网址", text: $origins, axis: .vertical).lineLimit(2...6)
        Button("选择允许操作的应用…") {
            apps = choose("选择应用", multiple: true, types: [.applicationBundle]).compactMap { Bundle(url: $0)?.bundleIdentifier }
        }
        if !apps.isEmpty { Text(apps.joined(separator:"、")).font(.caption) }
        Text("密码请手动输入。发送和提交等具体操作在任务中心确认。").foregroundStyle(.secondary)
    }

    /// 只在开启本次授权时传递选择的精确目录、来源、解释器与应用标识。
    func submit() {
        var inputs: Fields = ["text":paste, "files":files, "directories":folders]
        if model.localBrain && actions {
            inputs["actions"] = ["workspace":workspace, "edit":edit, "apps":apps,
                                 "origins":origins.split(separator:"\n").map { $0.trimmingCharacters(in:.whitespaces) },
                                 "runtimes":(python ? ["python"] : []) + (node ? ["node"] : [])] as Fields
        }
        model.submit(text, inputs)
    }
}
