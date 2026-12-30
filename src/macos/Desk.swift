import SwiftUI

/// 原生分档滑块。划过中间档不发指令，键盘和辅助操作可直达任一档。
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

    /// 只接管当前焦点下的单个数字，保留 ⌘ 数字切换页面与 VoiceOver 组合键。
    static func directIndex(_ characters: String, modifiers: EventModifiers, count: Int) -> Int? {
        guard modifiers.subtracting(.numericPad).isEmpty, characters.count == 1,
              let key = Int(characters), key >= 1 && key <= count else { return nil }
        return key - 1
    }

    /// 菜单、辅助操作和数字键共用正常选择流程，云端仍走单独的确认。
    private func select(_ index: Int) {
        guard enabled, index != value, choices.indices.contains(index) else { return }
        choose(index)
    }

    /// 选中项有明确文字，读屏和单手操作都无需经过中间档。
    @ViewBuilder private var directChoices: some View {
        ForEach(choices.indices, id: \.self) { index in
            Button("\(index + 1) · \(choices[index])" + (index == value ? "（当前）" : "")) {
                select(index)
            }.disabled(!enabled || index == value)
        }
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
        .onKeyPress(phases: .down) { press in
            guard enabled, let index = Self.directIndex(press.characters, modifiers: press.modifiers,
                                                        count: choices.count) else { return .ignored }
            select(index)
            return .handled
        }
        .contextMenu { directChoices }
        .onMoveCommand { direction in
            guard enabled else { return }
            if direction == .right { choose(min(choices.count - 1, value + 1)) }
            if direction == .left { choose(max(0, value - 1)) }
        }
        .accessibilityElement(children: .ignore).accessibilityLabel(label).accessibilityValue(choices[value])
        .accessibilityHint("按数字键 1 到 \(choices.count) 直达，或从操作菜单选择。")
        .accessibilityActions { directChoices }
        .accessibilityAdjustableAction { direction in
            guard enabled else { return }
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
                            VStack(alignment: .leading, spacing: 4) {
                                Label(page.title, systemImage: page.icon)
                                if page == .tasks && model.pendingTasks > 0 {
                                    Text(model.taskSummary).font(.caption).foregroundStyle(.secondary)
                                    Text(model.overview.text("request")).lineLimit(1)
                                        .font(.caption).foregroundStyle(.secondary)
                                }
                            }.badge(page == .tasks ? model.pendingTasks : 0).tag(page)
                                .help(page == .tasks && model.pendingTasks > 0 ? model.taskBreakdown : page.title)
                        }
                        Button {
                            if !model.showTests { model.page = .home }
                            model.showTests.toggle()
                        } label: {
                            HStack {
                                Label("测试工具", systemImage: "camera.viewfinder")
                                Spacer()
                                Image(systemName: model.showTests ? "chevron.down" : "chevron.right")
                                    .font(.caption).foregroundStyle(.secondary)
                            }.contentShape(Rectangle())
                        }.buttonStyle(.plain).disabled(!model.connected)
                        if model.showTests {
                            ViewTests(preview: model.preview)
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
                    Label("Qwen · " + Workbench.names[model.brain], systemImage: "cpu")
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
        .onReceive(NotificationCenter.default.publisher(for: NSWindow.didChangeOcclusionStateNotification)) { event in
            // 只观察主窗口，系统选文件面板和附属窗口不能改变取景传输状态。
            guard let window = event.object as? NSWindow, window.canBecomeMain,
                  window.sheetParent == nil, !(window is NSPanel) else { return }
            model.setWindowVisible(window.occlusionState.contains(.visible) && !window.isMiniaturized)
        }
    }

    @ToolbarContentBuilder var toolbarItems: some ToolbarContent {
        ToolbarItemGroup(placement: .primaryAction) {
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
                Label(model.voiceButtonTitle,
                      systemImage: model.phase == "idle" ? "mic.fill" : "stop.fill")
                    .fontWeight(.semibold).labelStyle(.titleAndIcon).padding(.horizontal, 4)
            }
            .buttonStyle(.glassProminent).tint(model.phase == "idle" ? .indigo : .red)
            .disabled(!model.canToggleVoice)
            .help("启动或停止语音 ⇧⌘V")
        }
    }
}

/// 两个调试入口只在展开后显示，按钮与提示使用当前会话的授权快照。
struct ViewTests: View {
    @EnvironmentObject var model: Workbench
    @ObservedObject var preview: PreviewStream
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(ViewTest.allCases, id: \.self) { test in
                Button { model.testView(test) } label: {
                    Text(test.title).frame(maxWidth: .infinity)
                }.buttonStyle(.glass).controlSize(.large)
                    .disabled(!model.viewTestReady || preview.frame == nil)
            }
            Text(model.viewTestHint).font(.caption).foregroundStyle(.secondary).lineLimit(nil)
                .fixedSize(horizontal: false, vertical: true)
        }.padding(.vertical, 6)
    }
}

struct Studio: View {
    @EnvironmentObject var model: Workbench
    var body: some View {
        VStack(spacing: 18) {
            HStack(spacing: 12) {
                Text("语音").fontWeight(.semibold)
                ModelTrack(label: "语音服务", choices: ["本地 MiniCPM", "云端 百炼"], value: model.cloudVoice ? 1 : 0) { index in
                    if model.unlocked { model.cloudVoice = index == 1 }
                }.frame(minWidth: 205, maxWidth: 262)
                    .help("本地 MiniCPM-o-4_5 或百炼 Qwen3.8 Omni Flash Realtime。聚焦后按 1 或 2 直达。")
                Spacer(minLength: 6)
                Text("任务大脑").fontWeight(.semibold)
                ModelTrack(label: "任务大脑", choices: Workbench.names, value: model.brain, choose: model.selectBrain)
                    .frame(minWidth: 322, maxWidth: 416)
                    .help("本地可选 Qwen4 35B 或 Qwen3.5 9B，云端可选百炼 35B 或 Max。聚焦后按 1 至 4 直达。")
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
    let placeholder: String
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
                    Text(placeholder).foregroundStyle(.secondary)
                }
            }
        }
    }
}

struct CapturePane: View {
    @EnvironmentObject var model: Workbench
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Label(model.phone ? "USB 手机后摄" : model.video ? "Mac 摄像头" : "仅语音",
                      systemImage: "viewfinder").font(.headline)
                Spacer()
                Circle().fill(model.phase == "live" && model.state.text("state") == "ready"
                              ? Color.green : .secondary).frame(width: 7, height: 7)
                Text(model.status).font(.callout).foregroundStyle(.secondary)
            }
            CameraImage(preview: model.preview, video: model.video, placeholder: model.viewPlaceholder)
                .frame(minHeight: 206)
                .clipShape(.rect(cornerRadius: 20))
                .accessibilityLabel("实时画面")
            HStack(spacing: 11) {
                let level = model.state["level"] as? Double ?? 0
                Image(systemName: "mic.fill").foregroundStyle(.secondary)
                ProgressView(value: level).progressViewStyle(.linear).tint(.indigo)
                Text(level, format: .percent.precision(.fractionLength(0))).font(.caption.monospacedDigit()).frame(width: 36)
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

/// 首页与资料表单共用同一条受理提示。未知结果须先核对，结束等待不会重发。
struct SubmissionFeedback: View {
    @EnvironmentObject var model: Workbench
    var body: some View {
        if !model.submissionMessage.isEmpty {
            HStack {
                Text(model.submissionMessage).font(.callout).fixedSize(horizontal: false, vertical: true)
                if model.submissionUncertain {
                    Button("已核对，结束等待") { model.finishWaiting() }.fixedSize()
                }
            }.frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

/// 追加文字时保留当前跟随意图。只有用户向上翻阅才暂停跟随，滚回末尾自动恢复。
struct TranscriptViewport: Equatable {
    let bottom: CGFloat
    let height: CGFloat

    /// 内容变长时可见范围可能尚未来得及更新，不能把它当成用户滚动。
    func follow(after old: Self, wasFollowing: Bool) -> Bool {
        if height - bottom <= 12 { return true }
        if height == old.height && bottom < old.bottom { return false }
        return wasFollowing
    }
}

struct Conversation: View {
    @EnvironmentObject var model: Workbench
    @ViewState private var followsLatest = true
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
                    Text(model.conversationHint)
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
                    }
                    .defaultScrollAnchor(.bottom, for: .initialOffset)
                    .onScrollGeometryChange(for: TranscriptViewport.self) { geometry in
                        TranscriptViewport(bottom: geometry.visibleRect.maxY, height: geometry.contentSize.height)
                    } action: { old, next in
                        followsLatest = next.follow(after: old, wasFollowing: followsLatest)
                    }
                    .onChange(of: model.entries.last?.text) {
                        if followsLatest { reader.scrollTo("end", anchor: .bottom) }
                    }
                    .overlay(alignment: .bottomTrailing) {
                        if !followsLatest {
                            Button("回到最新", systemImage: "arrow.down") {
                                followsLatest = true
                                reader.scrollTo("end", anchor: .bottom)
                            }.buttonStyle(.glass)
                        }
                    }
                    .onDisappear { followsLatest = true }
                }
            }
            ForEach(model.websites.items("candidates").indices, id: \.self) { index in
                let item = model.websites.items("candidates")[index]
                Button("打开 \(item.text("title")) · \(item.text("url"))") {
                    model.send("website", ["token":model.websites.text("token"), "index":index + 1])
                }.lineLimit(1).help(item.text("url"))
            }
            SubmissionFeedback()
            HStack(alignment: .center, spacing: 10) {
                Button("任务与资料", systemImage: "paperclip") { model.panel = .task }
                    .buttonStyle(.borderless).labelStyle(.iconOnly).help("新建任务或添加资料")
                TextField("交给任务大脑的文字任务", text: $model.compose, axis: .vertical)
                    .textFieldStyle(.plain).lineLimit(1...4).onSubmit { submit() }
                Button("提交文字任务", systemImage: "arrow.up") { submit() }
                    .buttonStyle(.glassProminent).buttonBorderShape(.circle).labelStyle(.iconOnly)
                    .disabled(!model.canSubmit || model.compose.trimmingCharacters(in: .whitespacesAndNewlines).count < 2)
            }.padding(.leading, 15).padding(.trailing, 8).padding(.vertical, 8)
                .glassEffect(.regular, in: .rect(cornerRadius: 23))
            Text("任务大脑 · " + Workbench.names[model.brain] + (model.localBrain ? "　无需启动语音" : "　文字和必要工具结果发往百炼"))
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
