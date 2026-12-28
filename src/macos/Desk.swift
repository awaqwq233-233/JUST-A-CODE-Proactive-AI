import SwiftUI

/// 两至三档原生玻璃滑块，经过中间档不发出指令，释放才确认计费型号。
struct ModelTrack: View {
    let label: String
    let choices: [String]
    let value: Int
    let choose: (Int) -> Void
    @ViewState private var drag: CGFloat?
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.isEnabled) private var enabled
    @Environment(\.accessibilityReduceTransparency) private var solid
    @FocusState private var focused: Bool

    /// 将滑动和键盘输入钳制在可选档位内。
    static func index(_ x: CGFloat, width: CGFloat, count: Int) -> Int {
        min(count - 1, max(0, Int(x / max(1, width) * CGFloat(count))))
    }

    var body: some View {
        GeometryReader { space in
            let width = space.size.width / CGFloat(choices.count)
            let selected = drag.map { Self.index($0, width: space.size.width, count: choices.count) } ?? value
            let offset = drag.map { min(space.size.width - width, max(0, $0 - width / 2)) } ?? CGFloat(value) * width
            ZStack(alignment: .leading) {
                Capsule().fill(.quaternary.opacity(0.65))
                GlassEffectContainer {
                    Capsule().fill(solid ? Color.indigo : Color.indigo.opacity(0.65))
                        .frame(width: width - 6, height: 32)
                        .glassEffect(.regular.tint(.indigo.opacity(0.76)).interactive(), in: .capsule)
                }
                .offset(x: offset + 3)
                HStack(spacing: 0) {
                    ForEach(choices.indices, id: \.self) { i in
                        Text(choices[i]).font(.system(size: 13, weight: .semibold))
                            .lineLimit(1).minimumScaleFactor(0.82)
                            .foregroundStyle(selected == i ? Color.white : Color.primary)
                            .frame(width: width)
                    }
                }
            }
            .overlay { if focused { Capsule().stroke(.tint, lineWidth: 2) } }
            .opacity(enabled ? 1 : 0.65)
            .animation(reduceMotion || drag != nil ? nil : .snappy(duration: 0.24), value: offset)
            .contentShape(Capsule())
            .gesture(DragGesture(minimumDistance: 0).onChanged { event in
                if enabled { drag = event.location.x }
            }.onEnded { event in
                drag = nil
                if enabled { choose(Self.index(event.location.x, width: space.size.width, count: choices.count)) }
            })
        }
        .frame(height: 38)
        .focusable().focused($focused).focusEffectDisabled()
        .onMoveCommand { direction in
            if direction == .right { choose(min(choices.count - 1, value + 1)) }
            if direction == .left { choose(max(0, value - 1)) }
        }
        .accessibilityElement(children: .ignore).accessibilityLabel(label).accessibilityValue(choices[value])
        .accessibilityAdjustableAction { direction in
            choose(min(choices.count - 1, max(0, value + (direction == .increment ? 1 : -1))))
        }
    }
}

struct Desk: View {
    @EnvironmentObject var model: Workbench
    @ViewState private var split: NavigationSplitViewVisibility = .all
    var body: some View {
        NavigationSplitView(columnVisibility: $split) {
            VStack(spacing: 8) {
                HStack(spacing: 11) {
                    Image(systemName: "waveform").font(.system(size: 21, weight: .semibold))
                        .foregroundStyle(.white).frame(width: 38, height: 38)
                        .background(.indigo.gradient, in: .rect(cornerRadius: 12))
                    Text("J.A.C.").font(.title2.bold()).tracking(1)
                    Spacer()
                }.padding(.horizontal, 18).padding(.vertical, 12)
                List(selection: $model.page) {
                    Section("工作区") {
                        ForEach([Page.home, .tasks, .memory]) { page in
                            Label(page.title, systemImage: page.icon).tag(page)
                        }
                        Button { model.panel = .task } label: {
                            Label("任务与资料", systemImage: "square.and.pencil")
                        }.buttonStyle(.plain).disabled(!model.connected)
                        if let path = model.lastReport {
                            Button {
                                NSWorkspace.shared.open(URL(fileURLWithPath: path))
                            } label: {
                                Label("最新报告", systemImage: "doc.text")
                            }.buttonStyle(.plain)
                        }
                    }
                    Section("系统") {
                        ForEach([Page.settings, .logs]) { page in
                            Label(page.title, systemImage: page.icon).tag(page)
                        }
                    }
                }.listStyle(.sidebar).environment(\.defaultMinListRowHeight, 36)
                VStack(alignment: .leading, spacing: 10) {
                    Divider()
                    Label(model.cloudVoice ? "百炼实时语音" : "MiniCPM 本地语音", systemImage: "waveform")
                    Label("Qwen4 · " + Workbench.names[model.brain], systemImage: "cpu")
                }
                .font(.callout).foregroundStyle(.secondary).padding(16)
            }
            .navigationSplitViewColumnWidth(min: 175, ideal: 198, max: 245)
        } detail: {
            Group {
                switch model.page {
                case .home: Studio()
                case .settings: Preferences()
                case .logs: Diagnostics()
                case .memory: Memories()
                case .tasks: Tasks()
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .navigationTitle(model.page.title)
            .toolbar { toolbarItems }
            .overlay(alignment: .top) {
                if !model.notice.isEmpty {
                    Text(model.notice).font(.callout).padding(.horizontal, 18).padding(.vertical, 9)
                        .glassEffect().padding(.top, 6).allowsHitTesting(false)
                }
            }
        }
        .tint(.indigo)
        .frame(minWidth: 1060, minHeight: 680)
        .sheet(item: $model.panel) { panel in
            switch panel {
            case .task: TaskComposer()
            case .credentials: Credentials()
            case .backend: BackendSettings()
            }
        }
        .disabled(model.quitting)
        .overlay { if model.quitting { ProgressView("正在保存进度并停止设备…").padding(30).glassEffect(in: .rect(cornerRadius: 24)) } }
        .onAppear { model.connect() }
    }

    @ToolbarContentBuilder var toolbarItems: some ToolbarContent {
        ToolbarItemGroup(placement: .primaryAction) {
            Button("新建任务", systemImage: "square.and.pencil") { model.panel = .task }
                .help("任务与资料 ⌘N").disabled(!model.connected)
            if model.busy {
                Button("取消任务", systemImage: "xmark.circle") { model.send("cancel") }
            }
            if !model.cloudVoice {
                Button {
                    model.toggleBackend()
                } label: {
                    Label(model.state.flag("owned") ? "停止后端" : model.ready ? "后端已就绪" : "启动后端", systemImage: "server.rack")
                }.labelStyle(.titleAndIcon)
                    .disabled(!model.connected || ["external","stopping"].contains(model.backend))
            }
        }
        ToolbarSpacer(.fixed)
        ToolbarItem(placement: .primaryAction) {
            Button { model.toggleVoice() } label: {
                Label(model.phase == "idle" ? "启动语音" : model.phase == "retry" ? "重试停止" : "停止语音",
                      systemImage: model.phase == "idle" ? "mic.fill" : "stop.fill")
                    .fontWeight(.semibold).labelStyle(.titleAndIcon).padding(.horizontal, 4)
            }
            .buttonStyle(.glassProminent).tint(model.phase == "idle" ? .indigo : .red)
            .disabled(!model.connected || model.phase == "stopping" || (!model.cloudVoice && model.phase == "idle" && !model.ready))
            .help("启动或停止语音 ⇧⌘V")
        }
    }
}

struct Studio: View {
    @EnvironmentObject var model: Workbench
    var body: some View {
        VStack(spacing: 18) {
            HStack(spacing: 12) {
                Text("语音").fontWeight(.semibold)
                ModelTrack(label: "语音服务", choices: ["本地 MiniCPM", "云端 百炼"], value: model.cloudVoice ? 1 : 0) { index in
                    if model.unlocked { model.config["omni_backend"] = index == 1 ? "bailian" : "gateway" }
                }.frame(minWidth: 205, maxWidth: 262)
                    .help("本地 MiniCPM-o-4_5 或百炼 Qwen3.8 Omni Flash Realtime")
                Spacer(minLength: 6)
                Text("大脑 · Qwen4").fontWeight(.semibold)
                ModelTrack(label: "任务大脑", choices: Workbench.names, value: model.brain, choose: model.selectBrain)
                    .frame(minWidth: 263, maxWidth: 358)
                    .help("35B A3B 可选本机或百炼，Max 由百炼提供")
                Spacer(minLength: 4)
                Button("百炼配置", systemImage: "key") { model.send("credentials") }
                    .buttonStyle(.glass).controlSize(.large).fixedSize()
            }.disabled(!model.unlocked)
            HStack(spacing: 18) {
                CapturePane()
                    .frame(minWidth: 326, idealWidth: 440, maxWidth: 570, maxHeight: .infinity)
                Conversation().frame(minWidth: 360, maxWidth: .infinity, maxHeight: .infinity)
            }
        }.padding(22)
    }
}

struct CameraImage: View {
    @ObservedObject var preview: PreviewStream
    let video: Bool
    var body: some View {
        ZStack {
            LinearGradient(colors: [.indigo.opacity(0.23), .blue.opacity(0.09), .teal.opacity(0.15)],
                           startPoint: .topLeading, endPoint: .bottomTrailing)
            if let image = preview.frame, video {
                Image(nsImage: image).resizable().aspectRatio(contentMode: .fit)
            } else {
                VStack(spacing: 13) {
                    Image(systemName: video ? "camera" : "video.slash").font(.system(size: 26, weight: .medium))
                        .foregroundStyle(.indigo).frame(width: 66, height: 66).glassEffect()
                    Text(video ? "启动语音后显示画面" : "仅使用麦克风").foregroundStyle(.secondary)
                }
            }
        }
    }
}

struct CapturePane: View {
    @EnvironmentObject var model: Workbench
    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack {
                Label("实时画面", systemImage: "viewfinder").font(.headline)
                Spacer()
                if model.phase == "live" && (model.imageSearch || model.webSearch) {
                    Button { model.send("photo") } label: {
                        Label("拍照查同款", systemImage: "camera.viewfinder")
                    }
                    .disabled(!model.state.flag("canCapture"))
                    .help("只查当前手机画面中的一件物品，无需说话")
                } else {
                    Text(model.phone ? "USB 手机" : model.video ? "Mac 摄像头" : "仅语音")
                        .font(.callout).foregroundStyle(.secondary)
                }
            }
            CameraImage(preview: model.preview, video: model.video).frame(minHeight: 214)
                .clipShape(.rect(cornerRadius: 20))
                .overlay(alignment: .topLeading) {
                    HStack(spacing: 6) {
                        Circle().fill(model.phase == "live" ? Color.green : .secondary).frame(width: 7, height: 7)
                        Text(model.status).font(.caption.weight(.medium))
                    }.padding(.vertical, 7).padding(.horizontal, 11).glassEffect().padding(13)
                }
                .overlay(alignment: .bottom) {
                    let level = model.state["level"] as? Double ?? 0
                    HStack(spacing: 11) {
                        Image(systemName: "mic.fill")
                        ProgressView(value: level).progressViewStyle(.linear).tint(.indigo)
                        Text(level, format: .percent.precision(.fractionLength(0))).font(.caption.monospacedDigit()).frame(width: 36)
                    }.padding(.horizontal, 14).frame(height: 34).glassEffect().padding(14)
                }
            VStack(spacing: 14) {
                Picker("输入来源", selection: model.binding("gateway_phone_usb", false)) {
                    Text("Mac 摄像头与麦克风").tag(false)
                    Text("USB 手机后摄与麦克风").tag(true)
                }
                DevicePicker(input: false)
            }.pickerStyle(.menu).controlSize(.large).disabled(!model.unlocked)
            Divider()
            HStack {
                Label(model.mediaNotice, systemImage: "lock")
                    .font(.caption).foregroundStyle(.secondary)
                Spacer()
                Button("设备设置", systemImage: "slider.horizontal.3") { model.page = .settings }.buttonStyle(.borderless)
            }
        }.padding(18).surface()
    }
}

struct Conversation: View {
    @EnvironmentObject var model: Workbench
    var body: some View {
        VStack(spacing: 12) {
            HStack {
                Label("对话记录", systemImage: "bubble.left.and.bubble.right").font(.headline)
                Spacer()
                if model.phase == "live" {
                    let seconds = model.state["seconds"] as? Int ?? 0
                    Text(String(format: "%02d:%02d", seconds / 60, seconds % 60)).monospacedDigit().foregroundStyle(.secondary)
                }
                Button("清空当前显示", systemImage: "eraser") { model.entries.removeAll() }
                    .labelStyle(.iconOnly).buttonStyle(.borderless).help("清空当前显示，保留记忆和任务")
            }
            Divider()
            if model.entries.isEmpty {
                Spacer()
                VStack(spacing: 14) {
                    ZStack {
                        Circle().fill(RadialGradient(colors: [.blue.opacity(0.23), .purple.opacity(0.10), .clear],
                                                      center: .center, startRadius: 5, endRadius: 73))
                        Image(systemName: "waveform").font(.system(size: 32, weight: .medium))
                            .foregroundStyle(.indigo.gradient).frame(width: 76, height: 76)
                            .glassEffect(.regular.tint(.indigo.opacity(0.12)), in: .circle)
                    }.frame(width: 138, height: 138).padding(.bottom, -17)
                    Text("你好，boss").font(.title.bold())
                    Text(model.phase == "live" ? "可以开始说话了" : model.cloudVoice || model.ready ? "戴好耳机，点击「启动语音」" : "先启动本地后端，再启动语音")
                        .foregroundStyle(.secondary)
                }
                Spacer()
            } else {
                ScrollViewReader { reader in
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 15) {
                            ForEach(model.entries) { entry in
                                VStack(alignment: .leading, spacing: 6) {
                                    HStack {
                                        Text(entry.role).fontWeight(.semibold).foregroundStyle(entry.role == "我" ? Color.secondary : .indigo)
                                        Text(entry.time, style: .time).font(.caption).foregroundStyle(.tertiary)
                                    }
                                    Text(entry.text).textSelection(.enabled).lineSpacing(4)
                                    if !entry.report.isEmpty { ReportLinks(path: entry.report) }
                                }.frame(maxWidth: .infinity, alignment: .leading)
                            }
                            Color.clear.frame(height: 1).id("end")
                        }.padding(.horizontal, 3)
                    }.onChange(of: model.entries.last?.text) { reader.scrollTo("end", anchor: .bottom) }
                }
            }
            ForEach(model.websites.items("candidates").indices, id: \.self) { index in
                let item = model.websites.items("candidates")[index]
                Button("打开 \(item.text("title")) · \(item.text("url"))") {
                    model.send("website", ["token":model.websites.text("token"), "index":index + 1])
                }.lineLimit(1).help(item.text("url"))
            }
            HStack(alignment: .center, spacing: 10) {
                Button("任务与资料", systemImage: "paperclip") { model.panel = .task }
                    .buttonStyle(.borderless).labelStyle(.iconOnly).help("新建任务或添加资料")
                TextField("交给 Qwen4 的文字任务", text: $model.compose, axis: .vertical)
                    .textFieldStyle(.plain).lineLimit(1...4).onSubmit { submit() }
                Button("提交文字任务", systemImage: "arrow.up") { submit() }
                    .buttonStyle(.glassProminent).buttonBorderShape(.circle).labelStyle(.iconOnly)
                    .disabled(model.compose.trimmingCharacters(in: .whitespacesAndNewlines).count < 2)
            }.padding(.leading, 15).padding(.trailing, 8).padding(.vertical, 8)
                .glassEffect(.regular, in: .rect(cornerRadius: 23))
            Text("任务大脑 · " + Workbench.names[model.brain] + (model.brain > 0 ? "　文字和必要工具结果发往百炼" : "　无需启动语音"))
                .font(.caption).foregroundStyle(.secondary)
        }.padding(18).surface()
    }

    /// 输入法提交时同样检查最小文字长度，避免误清资料。
    private func submit() {
        if model.compose.trimmingCharacters(in: .whitespacesAndNewlines).count >= 2 { model.submit(model.compose) }
    }
}

extension View {
    /// 内容使用系统背景，玻璃只用于浮动控件和导航。
    func surface() -> some View {
        background(Color(nsColor: .controlBackgroundColor), in: .rect(cornerRadius: 24))
            .overlay { RoundedRectangle(cornerRadius: 24).stroke(.quaternary, lineWidth: 0.65) }
    }
}
