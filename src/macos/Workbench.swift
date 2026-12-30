import SwiftUI
import AppKit
import UniformTypeIdentifiers

/// 明确使用 SwiftUI 的 State 属性包装器，兼容不附带 SwiftUIMacros 的命令行 SDK。
typealias ViewState<Value> = SwiftUI.State<Value>
typealias Fields = [String: Any]

extension Dictionary where Key == String, Value == Any {
    /// 处理 Python 可选字段和 JSON 的 null 值。
    func text(_ name: String, _ fallback: String = "") -> String { self[name] as? String ?? fallback }
    /// 不将缺省权限解释为授权。
    func flag(_ name: String) -> Bool { self[name] as? Bool == true }
    /// 读取一个结构化快照。
    func object(_ name: String) -> Fields { self[name] as? Fields ?? [:] }
    /// 读取结构化列表，忽略尚未到达的空快照。
    func items(_ name: String) -> [Fields] { self[name] as? [Fields] ?? [] }
}

enum Page: String, CaseIterable, Identifiable {
    case home, tasks, memory, settings, logs
    var id: String { rawValue }
    var title: String {
        switch self {
        case .home: "语音对话"
        case .tasks: "后台任务"
        case .memory: "长期记忆"
        case .settings: "设置"
        case .logs: "连接日志"
        }
    }
    var icon: String {
        switch self {
        case .home: "waveform"
        case .tasks: "checklist"
        case .memory: "brain.head.profile"
        case .settings: "gearshape"
        case .logs: "text.alignleft"
        }
    }
}

enum Panel: String, Identifiable {
    case task, credentials, backend
    var id: String { rawValue }
}

/// 单选保证本次语音最多只请求一种联网检索授权。
enum ModelSearch: String, CaseIterable {
    case reverse, web, image, off
}

/// 测试只发送本机宿主认可的问题类别，不附加自定义提示、图片或授权。
enum ViewTest: String, CaseIterable {
    case scene, model
    var title: String { self == .scene ? "识别当前画面" : "识别物品型号" }
}

struct Entry: Identifiable {
    let id = UUID()
    let role: String
    var text: String
    let time = Date()
    var report: String = ""
}

/// 只记住提交时的文字与控件版本，回执无需带回表单、资料或授权范围。
private struct TaskSubmission {
    let ticket: String
    let text: String
    let panelVersion: UInt
    let fromPanel: Bool
    let draftVersion: UInt
}

@MainActor
final class Workbench: ObservableObject {
    static let shared = Workbench()
    static let models = ["qwen/qwen4-35b-a3b", "qwen4-35b-a3b", "qwen4-max", "qwen3.5-9b"]
    static let names = ["本地 35B", "云端 35B", "云端 Max", "本地 9B"]
    static let localModels: Set<String> = ["qwen/qwen4-35b-a3b", "qwen3.5-9b"]
    static let taskLabels = ["queued":"排队中", "running":"处理中", "paused":"已暂停", "completed":"已完成",
                             "submitted":"已提交", "partial":"部分完成", "failed":"失败", "error":"出现错误",
                             "rejected":"未执行", "needs_input":"等待补充", "cancelled":"已取消", "deferred":"等待云端交接",
                             "tool_completed":"工具已返回", "tool_failed":"工具未完成", "memory_answer":"记忆",
                             "action_dispatched":"已申请操作", "pausing":"正在保存", "cancelling":"正在取消",
                             "publishing":"正在交付", "corrupt":"记录损坏", "no_answer":"暂无答案"]
    @Published var page: Page = .home {
        didSet {
            if page != .home { showTests = false; preview.clear() }
            if oldValue == .tasks && page != .tasks { tasks.removeAll() }
            syncVisiblePage()
        }
    }
    @Published var panel: Panel? {
        didSet {
            if oldValue != panel { panelVersion &+= 1 }
            syncVisiblePage()
        }
    }
    @Published private(set) var windowVisible = true
    @Published var showTests = false
    @Published var config: Fields = [:] {
        didSet {
            if visionReviewSelected && !canVisionReview { visionReviewSelected = false }
        }
    }
    // 检索偏好只在界面生效。宿主下发的默认关闭和上次授权均不决定本次选择。
    @Published var searchChoice: ModelSearch = .reverse
    private var phoneNotices: Fields = [:]
    @Published var visionReviewSelected = false
    @Published var phoneToolsSelected = false
    private var phoneToolsNotices: Fields = [:]
    @Published var profile: Fields = [:]
    @Published var state: Fields = [:]
    @Published var devices: [Fields] = []
    @Published var tasks: [Fields] = []
    @Published var overview: Fields = [:]
    @Published var memory: Fields = [:]
    @Published var websites: Fields = [:]
    @Published var credentials: Fields = [:]
    @Published var voiceBusy = false
    @Published private var awaitingStart = false
    @Published var brain = 0
    @Published var entries: [Entry] = []
    @Published var logs: [String] = []
    @Published var notice = ""
    @Published var compose = "" {
        didSet { if oldValue != compose { draftVersion &+= 1 } }
    }
    @Published var busy = false
    @Published var quitting = false
    @Published var connected = false {
        didSet { if !connected { clearSubmission() } }
    }
    @Published private var pendingTask: TaskSubmission?
    @Published private(set) var submissionUncertain = false
    @Published private(set) var submissionMessage = ""
    private var panelVersion: UInt = 0
    private var draftVersion: UInt = 0
    private var submissionNumber = 0
    private var submissionTimer: Task<Void, Never>?
    var submitting: Bool { pendingTask != nil }
    var canSubmit: Bool { connected && !quitting && !submitting }
    var submittingThisPanel: Bool {
        panel == .task && pendingTask?.fromPanel == true && pendingTask?.panelVersion == panelVersion
    }
    #if NATIVE_PREVIEW
    @Published var previewScheme = ColorScheme.light
    #endif
    let preview = PreviewStream()
    let output = DispatchQueue(label: "jac.ui.pipe")
    private var streaming = false
    private var reading = false
    private var clearNotice: Task<Void, Never>?
    /// 离开百炼时将付费检索切到仅必应，避免改成向另一家服务传图。
    var cloudVoice: Bool {
        get { config.text("omni_backend") == "bailian" }
        set {
            if !newValue && searchChoice == .image { searchChoice = .web }
            config["omni_backend"] = newValue ? "bailian" : "gateway"
        }
    }
    var phone: Bool { config.flag("gateway_phone_usb") }
    var video: Bool { phone || config.flag("omni_video_enabled") }
    var previewLive: Bool {
        windowVisible && panel == nil && page == .home && video && phase == "live" && state.text("state") == "ready"
    }
    var viewTestReady: Bool { connected && showTests && previewLive && phone && state.flag("testReady") && preview.isCurrent }
    var viewTestHint: String {
        guard phone else { return "先选择「USB 手机后摄与麦克风」，再启动语音。" }
        if state.text("state") == "reconnecting" { return "正在重连，恢复取景后可测试。" }
        guard previewLive else { return "启动手机语音后，在这里测试当前画面。" }
        guard preview.isCurrent else { return "正在等待手机实时画面。" }
        return state.text("testHint", "请等待语音连接就绪。")
    }
    var viewPlaceholder: String {
        guard video else { return "仅使用麦克风" }
        if phase == "idle" { return "启动语音后显示画面" }
        if !previewLive { return status }
        return phone ? "等待手机实时画面" : "等待实时画面"
    }
    /// 只计入需要关注的任务。侧栏不依赖完整任务列表或语音忙碌状态。
    var pendingTasks: Int {
        ["active", "queued", "needs_input", "paused"].reduce(0) { $0 + (overview[$1] as? Int ?? 0) }
    }
    /// 悬停时完整解释角标，列出未出现在短摘要中的待补充和已暂停任务。
    var taskBreakdown: String {
        let counts = [("active", "处理中"), ("queued", "排队"), ("needs_input", "待补充"), ("paused", "已暂停")]
        return "共 \(pendingTasks) 项，" + counts.map { "\($1) \(overview[$0] as? Int ?? 0)" }.joined(separator: "、")
    }
    /// 两路并行时只汇总数量，避免把第一项的暂停或交付状态套到全部任务上。
    var taskSummary: String {
        let active = overview["active"] as? Int ?? 0, queued = overview["queued"] as? Int ?? 0
        if active > 1 {
            return "处理中 \(active)" + (queued > 0 ? " · 排队 \(queued)" : "")
        }
        if active > 0 {
            let label = Self.taskLabels[overview.text("status")] ?? "执行中"
            return queued > 0 ? "\(label) · \(queued) 项排队" : label
        }
        if queued > 0 { return "排队中" }
        return (overview["needs_input"] as? Int ?? 0) > 0 ? "待补充" : "已暂停"
    }
    var canSearch: Bool { phone && (cloudVoice || config.flag("gateway_transcription_enabled")) }
    /// 手机后摄始终开启。仅本地语音、转写有效且宿主提供完整说明时开放单次复核。
    var visionReviewNotice: Fields { phoneNotices.object("review") }
    var canVisionReview: Bool {
        phone && config.text("omni_backend") == "gateway" && config.flag("gateway_transcription_enabled")
            && ["label", "hint", "body"].allSatisfy { !visionReviewNotice.text($0).isEmpty }
    }
    var usesVisionReview: Bool { canVisionReview && visionReviewSelected }
    /// 与查图共用转写条件，授权相互独立。隐藏的选项不参与本次启动。
    var usesPhoneTools: Bool { canSearch && phoneToolsSelected }
    /// 本机权限由精确模型标识决定，不能再从滑动条位置推断。
    var localBrain: Bool { Self.localModels.contains(Self.models[brain]) }
    var canStageInputs: Bool {
        phone ? usesPhoneTools && localBrain : !cloudVoice && config.flag("gateway_transcription_enabled")
    }
    var toolsNotice: Fields {
        phoneToolsNotices.object(cloudVoice ? "bailian" : "gateway").object(Self.models[brain])
    }
    /// 隐藏的设置不得产生联网授权或改变传输说明。
    var searchMode: ModelSearch {
        guard canSearch, cloudVoice || searchChoice != .image else { return .off }
        return searchChoice
    }
    /// 与 Qt 共用各模式的名称、说明和授权文本。
    func searchOption(_ mode: ModelSearch) -> Fields { phoneNotices.object(mode.rawValue) }
    var searchHint: String {
        searchOption(searchMode).text("hint") + (cloudVoice && phone ? "百炼接收语音和开口画面。手动测试可能另发一张图给百炼并计费。" : "")
    }
    /// 等到手机会话已就绪，再提示用户直接说出问题。
    var conversationHint: String {
        if phase == "idle" { return cloudVoice || ready ? "戴好耳机，点击「启动语音」" : "先启动本地后端，再启动语音" }
        guard phase == "live", state.text("state") == "ready" else { return status }
        return searchMode == .off ? "可以开始说话了" : "对准物品问「这是什么型号？」"
    }
    /// 绑定当前生效的输入与语音服务，隐藏的检索开关不能改变传输说明。
    var mediaNotice: String {
        let media = mediaSummary + (cloudVoice && phone ? "\n手动测试可能另发一张图给百炼" : "")
        guard usesPhoneTools && phase == "live" else { return media }
        return media + (localBrain ? "\n本地任务" : "\n云端任务") + " · 记录保存在 Mac"
    }
    private var mediaSummary: String {
        switch searchMode {
        case .reverse: return cloudVoice ? "百炼语音和开口帧 · 百度识图＋必应" : "本地语音 · 百度识图＋必应"
        case .web: return cloudVoice ? "百炼语音和开口帧 · 必应仅收产品词" : "本地语音 · 必应仅收产品词"
        case .image: return "百炼 · 语音、开口帧和图搜图"
        case .off:
            if cloudVoice { return video ? "百炼 · 语音与开口帧" : "百炼 · 仅语音" }
            return "音视频不落盘"
        }
    }
    var phase: String { awaitingStart ? "starting" : state.text("phase", "idle") }
    var unlocked: Bool { connected && phase == "idle" && !quitting }
    /// 菜单、快捷键和工具栏共用后端就绪检查。连接中仍可立即请求停止。
    var canToggleVoice: Bool {
        connected && !quitting && !voiceBusy && phase != "stopping" && (phase != "idle" || cloudVoice || ready)
    }
    var voiceButtonTitle: String {
        switch phase {
        case "idle": "启动语音"
        case "starting": "停止连接"
        case "retry": "重试停止"
        case "stopping": "停止中…"
        default: "停止语音"
        }
    }
    var backend: String { state.text("backend", "stopped") }
    var ready: Bool { backend == "ready" || backend == "external" }
    var lastReport: String? { entries.last(where: { !$0.report.isEmpty })?.report }
    var status: String {
        switch phase {
        case "starting": return "连接中"
        case "stopping": return "正在停止"
        case "retry": return "停止未完成"
        case "live":
            if state.text("state") == "reconnecting" { return "重新连接中" }
            if state.flag("speaking") { return phone ? "正在回应 · 也在听" : "正在回应" }
            if !phone && state.flag("thinking") { return "正在处理" }
            return state.flag("listening") ? "聆听中" : "已连接"
        default: return "语音已停止"
        }
    }

    /// 只有工作台主窗口的可见性决定取景和页面快照，不因语音仍运行而后台刷新。
    func setWindowVisible(_ visible: Bool) {
        guard windowVisible != visible else { return }
        windowVisible = visible
        syncVisiblePage()
    }

    /// 临时遮住主页面时只暂停页面数据，不改变用户选中的菜单或语音会话。
    private func syncVisiblePage() {
        let visible = windowVisible && panel == nil
        if !visible { preview.clear() }
        send("page", ["page":visible ? page.rawValue : "hidden"])
    }

    /// 将选项绑定到单一内存配置，空设备编号由系统选择。
    func binding<T>(_ key: String, _ fallback: T) -> Binding<T> {
        Binding(get: { self.config[key] as? T ?? fallback }, set: { self.config[key] = $0 })
    }

    /// 在后台阻塞等候本机父进程，视图只在主线程应用快照。
    func connect() {
        guard !reading, CommandLine.arguments.contains("--stdio") else { return }
        reading = true
        DispatchQueue.global(qos: .userInitiated).async {
            while let line = readLine() {
                guard let data = line.data(using: .utf8),
                      let packet = try? JSONSerialization.jsonObject(with: data) as? Fields else { continue }
                DispatchQueue.main.async { self.receive(packet.text("kind"), packet["data"]) }
            }
            DispatchQueue.main.async {
                self.connected = false
                NSApp.terminate(nil)
            }
        }
        send("hello")
    }

    /// 通过继承的私有标准输出管道投递一条指令，不用命令行携带资料或密钥。
    @discardableResult func send(_ cmd: String, _ data: Fields = [:]) -> Bool {
        guard reading else { return false }
        var object = data
        object["cmd"] = cmd
        guard JSONSerialization.isValidJSONObject(object),
              var bytes = try? JSONSerialization.data(withJSONObject: object) else { return false }
        bytes.append(10)
        if cmd == "submit" && bytes.count > 2 * 1024 * 1024 { return false }
        let packet = bytes
        output.async { try? FileHandle.standardOutput.write(contentsOf: packet) }
        return true
    }

    /// 处理有限类型的消息，密钥仅允许输入，不能通过快照回填。
    func receive(_ kind: String, _ value: Any?) {
        let data = value as? Fields ?? [:], text = value as? String ?? ""
        switch kind {
        case "setup":
            visionReviewSelected = false
            config = data.object("config")
            config.removeValue(forKey: "phone_vision_review")
            if !cloudVoice && searchChoice == .image { searchChoice = .web }
            phoneNotices = data.object("phoneNotices")
            phoneToolsNotices = data.object("phoneToolsNotices")
            profile = data.object("profile")
            connected = true
            syncVisiblePage()
            send("devices")
        case "brain": brain = Self.models.firstIndex(of: text) ?? 0
        case "state":
            if state.text("phase", "idle") != "idle" && data.text("phase") == "idle" {
                visionReviewSelected = false
            }
            state = data
            if data.text("phase") != "idle" { awaitingStart = false }
            if !previewLive { preview.clear() }
        case "frame":
            if previewLive && !text.isEmpty { preview.update(text) }
            else { preview.clear() }
        case "clearVideo": preview.clear(); websites = [:]
        case "credentials": credentials = data; panel = .credentials
        case "voiceSelection":
            credentials["voice"] = data
            voiceBusy = false
        case "devices": devices = value as? [Fields] ?? []
        case "tasks": if windowVisible && panel == nil && page == .tasks { tasks = value as? [Fields] ?? [] }
        case "taskOverview": overview = data
        case "memory": if windowVisible && panel == nil && page == .memory { memory = data }
        case "websites": websites = data
        case "log": log(text)
        case "end": streaming = false
        case "delta":
            if streaming, entries.last?.role == "J.A.C." { entries[entries.count - 1].text += text }
            else { add("J.A.C.", text); streaming = true }
        case "user": add("我", text)
        case "submission": receiveSubmission(data)
        case "taskEvent":
            let key = data.text("state")
            if ["running", "queued"].contains(key) { busy = true }
            if ["completed","submitted","partial","cancelled","paused","failed","needs_input","deferred","error"].contains(key) { busy = false }
            let label = Self.taskLabels[key] ?? key
            let info = [data.text("name"), data.text("answer"), data.text("output")].filter { !$0.isEmpty }.joined(separator: "\n")
            if key.hasPrefix("tool_") || key == "queued" || key == "running" { log(label + " " + info); toast(label + " " + data.text("name")) }
            else { add(label, info.isEmpty ? label : info, report: data.text("path")) }
        case "saved": panel = nil; toast(text)
        case "notice": toast(text)
        case "error":
            if awaitingStart { visionReviewSelected = false }
            awaitingStart = false; log(text); showError(text)
        case "docs": exportWord(data)
        case "quitFailed": quitting = false
        case "quitReady": connected = false; NSApp.terminate(nil)
        default: break
        }
    }

    /// 这一刻仍需有新鲜手机画面。宿主独立核验连接状态和本次检索同意。
    func testView(_ kind: ViewTest) {
        guard viewTestReady else { toast(viewTestHint); return }
        send("testPhoneView", ["kind":kind.rawValue])
    }

    /// 只保留最近的对话记录，按完整回复合并增量。
    func add(_ role: String, _ text: String, report: String = "") {
        streaming = false
        if entries.count >= 600 { entries.removeFirst() }
        entries.append(Entry(role: role, text: text, report: report))
    }

    /// 内存日志限定条数，不自动写入文件。
    func log(_ text: String) {
        if logs.count >= 1000 { logs.removeFirst() }
        logs.append(Date.now.formatted(date: .omitted, time: .standard) + "  " + text.trimmingCharacters(in: .whitespacesAndNewlines))
    }

    /// 新提示替换旧提示，避免上一轮延迟回调提前移除新状态。
    func toast(_ text: String) {
        clearNotice?.cancel()
        notice = text
        clearNotice = Task {
            try? await Task.sleep(for: .seconds(3))
            if !Task.isCancelled { notice = "" }
        }
    }

    /// 仅在用户选定目标档后说明传输范围，取消时保留原来的绑定。
    func selectBrain(_ index: Int) {
        guard unlocked, index != brain, Self.models.indices.contains(index) else { return }
        let model = Self.models[index]
        let cloud = !Self.localModels.contains(model)
        if cloud && !confirm("使用百炼 \(model)？",
            "按用量计费，多步任务可能调用多次。任务文字、粘贴资料、补充说明和必要工具结果会发送给百炼。启用语音任务时，也包括明确任务的转写。\n\n本地文件、微信和长期记忆不会随任务上传。切换会清除待用资料并暂停原云端任务。", "使用" + Self.names[index]) { return }
        send("brain", ["model":model, "consent":cloud])
    }

    /// 只有用户确认本次会话需要的所有传输后，才把启动命令交给宿主。
    func toggleVoice() {
        guard canToggleVoice else { return }
        if phase != "idle" { send("stop"); return }
        guard unlocked else { return }
        if let request = voiceRequest(authorize: { confirm($0, $1, $2, accessory: $3) }) {
            clearNotice?.cancel()
            notice = ""
            awaitingStart = true
            send("start", request)
        }
    }

    /// 固定本次语音、检索和任务大脑，三者分别确认。取消任何一步都不产生启动参数。
    func voiceRequest(authorize: (String, String, String, NSButton?) -> Bool) -> Fields? {
        var values = config
        let cloud = cloudVoice, mode = searchMode, review = usesVisionReview
        let tools = usesPhoneTools, selected = Self.models[brain], task = toolsNotice
        let picture = phone ? phoneNotices.text("cloud") :
            (video ? "检测到说话时还会尝试发送一张开口画面。" : "摄像头已关闭。")
        let notice = searchOption(mode)
        if (cloud && picture.isEmpty) || (mode != .off && (notice.text("title").isEmpty || notice.text("body").isEmpty))
            || (tools && (task.text("title").isEmpty || task.text("body").isEmpty)) {
            toast("缺少本次授权说明，请重新启动工作台。")
            return nil
        }
        let action = mode == .off && !tools ? "同意并启动" : "同意并继续"
        if cloud && !authorize("启动百炼实时语音？",
            "麦克风音频将持续发送到百炼，可能产生费用。" + picture + "请戴好耳机。停止语音后结束传输。", action, nil) { return nil }
        let brand = mode == .off ? nil : brandCheckbox(notice.text("brand"))
        if mode != .off && !authorize(notice.text("title"), notice.text("body"), "允许本次检索", brand) {
            toast("已取消启动。可在「设置 → 问型号时」改选搜索方式。")
            return nil
        }
        let allowBrand = brand?.state == .on
        if tools && !authorize(task.text("title"), task.text("body"), "允许本次任务并启动", nil) {
            toast("已取消启动。可在「设置 → 语音服务」关闭「用手机语音下达任务」。")
            return nil
        }
        values["phone_tools"] = tools
        values.removeValue(forKey: "phone_vision_review")
        values.removeValue(forKey: "phone_tools_consent")
        values.removeValue(forKey: "brand_search_consent")
        values["phone_reverse_search"] = mode == .reverse
        values["phone_web_search"] = mode == .web
        values["phone_image_search"] = mode == .image
        if phone {
            values["gateway_input_device"] = NSNull()
            values["omni_video_enabled"] = true
        }
        for name in ["gateway_input_device", "gateway_output_device"] where values[name] as? Int == -1 { values[name] = NSNull() }
        var request: Fields = ["config":values, "consent":cloud, "toolsConsent":tools, "toolsBrain":selected,
                               "reverseConsent":mode == .reverse, "webConsent":mode == .web, "imageConsent":mode == .image,
                               "brandConsent":allowBrand, "brandMode":allowBrand ? mode.rawValue : ""]
        if review { request["visionReviewConsent"] = true }
        return request
    }

    /// 在没有本机目录配置时引导用户选择安装位置。
    func toggleBackend() {
        if !state.flag("owned") && ["demo_dir","engine_dir","model_dir"].contains(where: {profile.text($0).isEmpty}) {
            panel = .backend
        } else { send("backend") }
    }

    /// 同步领取唯一编号，避免键盘、点击和表单在收到受理回执之前重复提交。
    func beginSubmission(_ text: String, _ inputs: Fields = [:]) -> Fields? {
        guard canSubmit else { return nil }
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.isEmpty ? panel == .task && canStageInputs : (2...4000).contains(trimmed.count) else {
            submissionMessage = "任务须为 2 至 4000 字。"
            return nil
        }
        submissionNumber += 1
        let ticket = String(submissionNumber)
        pendingTask = TaskSubmission(ticket: ticket, text: trimmed, panelVersion: panelVersion,
                                     fromPanel: panel == .task, draftVersion: draftVersion)
        if trimmed.isEmpty { submissionMessage = "正在留存资料，关闭面板不会撤回。" }
        else { submissionMessage = panel == .task ? "正在提交，关闭面板不会撤回任务。" : "正在提交任务…" }
        return ["ticket":ticket, "text":trimmed, "inputs":inputs, "model":Self.models[brain]]
    }

    /// 管道迟迟没有回执时只查询状态。即使再次超时也不重发可能已经受理的任务。
    func submit(_ text: String, _ inputs: Fields = [:]) {
        guard let request = beginSubmission(text, inputs) else { return }
        let ticket = request.text("ticket")
        guard send("submit", request) else {
            clearSubmission()
            submissionMessage = "未发出任务，请检查工作台连接及资料大小。"
            return
        }
        submissionTimer = Task { [weak self] in
            do {
                try await Task.sleep(for: .seconds(4))
                guard self?.pendingTask?.ticket == ticket else { return }
                self?.send("submissionStatus", ["ticket":ticket])
                try await Task.sleep(for: .seconds(6))
                self?.receiveSubmission(["ticket":ticket, "state":"unknown"])
            } catch { return }
        }
    }

    /// 只响应当前编号。已更改、关闭或重新打开的草稿和面板完全保留，不切走当前页面。
    func receiveSubmission(_ reply: Fields) {
        guard let current = pendingTask, current.ticket == reply.text("ticket") else { return }
        switch reply.text("state") {
        case "accepted":
            clearSubmission()
            if current.text.isEmpty { toast("资料已留给下一项任务") }
            else {
                add("我", current.text)
                if current.panelVersion == panelVersion && current.draftVersion == draftVersion
                    && compose.trimmingCharacters(in: .whitespacesAndNewlines) == current.text { compose = "" }
            }
            if current.fromPanel && panel == .task && current.panelVersion == panelVersion { panel = nil }
        case "rejected":
            clearSubmission()
            submissionMessage = reply.text("reason", "任务未受理，请核对后再试。")
        case "unknown":
            submissionUncertain = true
            submissionMessage = current.text.isEmpty
                ? "尚未确认资料是否留存。请在下一项任务前重新指定或清除资料。"
                : "尚未确认是否受理。请先核对后台任务，避免重复提交。"
        default: break
        }
    }

    /// 超时后仅用户明确结束等待才释放同一笔请求，原请求在宿主侧仍受编号去重保护。
    func finishWaiting() {
        if submissionUncertain { clearSubmission() }
    }

    /// 清理临时状态和超时回调，不触碰语音、后台执行器及用户草稿。
    private func clearSubmission() {
        submissionTimer?.cancel()
        submissionTimer = nil
        pendingTask = nil
        submissionUncertain = false
        submissionMessage = ""
    }

    /// 由本机存储核验清单及内容，再使用系统保存面板写入选定位置。
    func exportWord(_ data: Fields) {
        if let names = data["value"] as? [String], let first = names.first {
            let chooser = NSPopUpButton(frame: NSRect(x: 0, y: 0, width: 300, height: 26))
            chooser.addItems(withTitles: names)
            if names.count > 1 && !confirm("选择 Word 文档", "", "继续", accessory: chooser) { return }
            send("docs", ["id":data.text("id"), "name":chooser.titleOfSelectedItem ?? first])
        } else if let bytes = Data(base64Encoded: data.text("value")) {
            let panel = NSSavePanel()
            panel.nameFieldStringValue = data.text("name")
            if panel.runModal() == .OK, let url = panel.url {
                do { try bytes.write(to: url, options: .atomic) }
                catch { showError(error.localizedDescription) }
            }
        }
    }
}

@MainActor
final class PreviewStream: ObservableObject {
    @Published private(set) var frame: NSImage?
    private var expiry: Task<Void, Never>?
    private var lastFrame: TimeInterval = 0
    var isCurrent: Bool { frame != nil && ProcessInfo.processInfo.systemUptime - lastFrame < 1.5 }

    /// 切换工作区、重连和停止都清空在屏幕上的帧，保留独立的网站候选。
    func clear() {
        expiry?.cancel()
        expiry = nil
        if frame != nil { frame = nil }
    }

    /// 单独更新预览，避免每帧重建所有任务与设置。
    func update(_ encoded: String) {
        guard let bytes = Data(base64Encoded: encoded), let image = NSImage(data: bytes) else { clear(); return }
        frame = image
        lastFrame = ProcessInfo.processInfo.systemUptime
        guard expiry == nil else { return }
        expiry = Task { [weak self] in
            while !Task.isCancelled, let received = self?.lastFrame {
                let wait = received + 1.5 - ProcessInfo.processInfo.systemUptime
                if wait <= 0 { self?.clear(); return }
                try? await Task.sleep(for: .seconds(wait))
            }
        }
    }
}

/// 每次授权都新建未勾选的选项。旧宿主缺少对应说明时不开放品牌核对。
@MainActor func brandCheckbox(_ title: String) -> NSButton? {
    guard !title.isEmpty else { return nil }
    let box = NSButton(checkboxWithTitle: title, target: nil, action: nil)
    box.state = .off
    box.font = .systemFont(ofSize: NSFont.smallSystemFontSize)
    box.sizeToFit()
    return box
}

/// 独立构造确认框，离屏自检可直接核对布局、取消键和额外授权选项。
@MainActor func confirmationAlert(_ title: String, _ info: String, _ action: String, accessory: NSView? = nil,
                                  dismissTitle: String = "取消") -> NSAlert {
    let alert = NSAlert()
    alert.messageText = title
    alert.informativeText = info
    alert.accessoryView = accessory
    alert.addButton(withTitle: action).keyEquivalent = ""
    alert.addButton(withTitle: dismissTitle).keyEquivalent = "\r"
    return alert
}

/// 将默认键交给取消，涉及费用、外发与删除时需要明确点击。
@MainActor func confirm(_ title: String, _ info: String, _ action: String, accessory: NSView? = nil,
                        dismissTitle: String = "取消") -> Bool {
    confirmationAlert(title, info, action, accessory: accessory, dismissTitle: dismissTitle).runModal() == .alertFirstButtonReturn
}

/// 窗口或表单都能看到操作失败原因。
@MainActor func showError(_ message: String) {
    let alert = NSAlert()
    alert.alertStyle = .warning
    alert.messageText = "未完成操作"
    alert.informativeText = message
    alert.addButton(withTitle: "好")
    alert.runModal()
}

/// 打开系统原生选择器，应用授权仅使用用户选中的包标识。
@MainActor func choose(_ title: String, folders: Bool = false, multiple: Bool = false, types: [UTType] = []) -> [URL] {
    let panel = NSOpenPanel()
    panel.title = title
    panel.canChooseFiles = !folders
    panel.canChooseDirectories = folders
    panel.allowsMultipleSelection = multiple
    if !types.isEmpty { panel.allowedContentTypes = types }
    return panel.runModal() == .OK ? panel.urls : []
}
