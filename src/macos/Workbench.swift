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
        case .tasks: "任务中心"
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

struct Entry: Identifiable {
    let id = UUID()
    let role: String
    var text: String
    let time = Date()
    var report: String = ""
}

@MainActor
final class Workbench: ObservableObject {
    static let shared = Workbench()
    static let models = ["qwen/qwen4-35b-a3b", "qwen4-35b-a3b", "qwen4-max"]
    static let names = ["本地 35B", "云端 35B", "云端 Max"]
    static let taskLabels = ["queued":"排队中", "running":"处理中", "paused":"已暂停", "completed":"已完成",
                             "submitted":"已提交", "partial":"部分完成", "failed":"失败", "error":"出现错误",
                             "rejected":"未执行", "needs_input":"等待补充", "cancelled":"已取消", "deferred":"等待云端交接",
                             "tool_completed":"工具已返回", "tool_failed":"工具未完成", "memory_answer":"记忆",
                             "action_dispatched":"已申请操作", "pausing":"正在保存", "cancelling":"正在取消"]
    @Published var page: Page = .home {
        didSet { send("page", ["page":page.rawValue]) }
    }
    @Published var panel: Panel?
    @Published var config: Fields = [:]
    // 检索偏好只在界面生效。宿主下发的默认关闭和上次授权均不决定本次选择。
    @Published var searchChoice: ModelSearch = .reverse
    private var phoneNotices: Fields = [:]
    @Published var profile: Fields = [:]
    @Published var state: Fields = [:]
    @Published var devices: [Fields] = []
    @Published var tasks: [Fields] = []
    @Published var memory: Fields = [:]
    @Published var websites: Fields = [:]
    @Published var credentials: Fields = [:]
    @Published var voiceBusy = false
    @Published var brain = 0
    @Published var entries: [Entry] = []
    @Published var logs: [String] = []
    @Published var notice = ""
    @Published var compose = ""
    @Published var busy = false
    @Published var quitting = false
    @Published var connected = false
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
    var canSearch: Bool { phone && (cloudVoice || config.flag("gateway_transcription_enabled")) }
    /// 隐藏的设置不得产生联网授权或改变传输说明。
    var searchMode: ModelSearch {
        guard canSearch, cloudVoice || searchChoice != .image else { return .off }
        return searchChoice
    }
    /// 与 Qt 共用各模式的名称、说明和授权文本。
    func searchOption(_ mode: ModelSearch) -> Fields { phoneNotices.object(mode.rawValue) }
    var searchHint: String {
        searchOption(searchMode).text("hint") + (cloudVoice ? "百炼实时语音仍会接收声音和开口画面。" : "")
    }
    /// 等到手机会话已就绪，再提示用户直接说出问题。
    var conversationHint: String {
        if phase == "idle" { return cloudVoice || ready ? "戴好耳机，点击「启动语音」" : "先启动本地后端，再启动语音" }
        guard phase == "live", state.text("state") == "ready" else { return status }
        return searchMode == .off ? "可以开始说话了" : "对准物品问「这是什么型号？」"
    }
    /// 绑定当前生效的输入与语音服务，隐藏的检索开关不能改变传输说明。
    var mediaNotice: String {
        switch searchMode {
        case .reverse: return cloudVoice ? "百炼音画 · 百度识图＋必应" : "本地语音 · 百度识图＋必应"
        case .web: return cloudVoice ? "百炼音画 · 必应仅收产品词" : "本地语音 · 必应仅收产品词"
        case .image: return "百炼 · 语音、开口帧和图搜图"
        case .off:
            if cloudVoice { return video ? "百炼 · 语音与开口帧" : "百炼 · 仅语音" }
            return "音视频不落盘"
        }
    }
    var phase: String { state.text("phase", "idle") }
    var unlocked: Bool { connected && phase == "idle" && !quitting }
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
            if state.flag("thinking") { return "正在处理" }
            return state.flag("listening") ? "聆听中" : "已连接"
        default: return "语音已停止"
        }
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
    func send(_ cmd: String, _ data: Fields = [:]) {
        guard reading else { return }
        var object = data
        object["cmd"] = cmd
        guard var bytes = try? JSONSerialization.data(withJSONObject: object) else { return }
        bytes.append(10)
        let packet = bytes
        output.async { try? FileHandle.standardOutput.write(contentsOf: packet) }
    }

    /// 处理有限类型的消息，密钥仅允许输入，不能通过快照回填。
    func receive(_ kind: String, _ value: Any?) {
        let data = value as? Fields ?? [:], text = value as? String ?? ""
        switch kind {
        case "setup":
            config = data.object("config")
            if !cloudVoice && searchChoice == .image { searchChoice = .web }
            phoneNotices = data.object("phoneNotices")
            profile = data.object("profile")
            connected = true
            send("devices")
        case "brain": brain = Self.models.firstIndex(of: text) ?? 0
        case "state":
            state = data
            if phase != "live" || data.text("state") != "ready" { preview.frame = nil }
        case "frame": preview.update(text)
        case "clearVideo": preview.frame = nil; websites = [:]
        case "credentials": credentials = data; panel = .credentials
        case "voiceSelection":
            credentials["voice"] = data
            voiceBusy = false
        case "devices": devices = value as? [Fields] ?? []
        case "tasks": tasks = value as? [Fields] ?? []
        case "memory": memory = data
        case "websites": websites = data
        case "log": log(text)
        case "end": streaming = false
        case "delta":
            if streaming, entries.last?.role == "J.A.C." { entries[entries.count - 1].text += text }
            else { add("J.A.C.", text); streaming = true }
        case "user": add("我", text)
        case "submitted":
            panel = nil
            if text.isEmpty { toast("资料已留给下一项任务") }
            else {
                if compose.trimmingCharacters(in: .whitespacesAndNewlines) == text { compose = "" }
                add("我", text)
                page = .home
            }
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
        case "error": log(text); showError(text)
        case "docs": exportWord(data)
        case "quitFailed": quitting = false
        case "quitReady": connected = false; NSApp.terminate(nil)
        default: break
        }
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
        if index > 0 && !confirm("使用百炼 \(model)？",
            "按用量计费，多步任务可能调用多次。任务文字、粘贴资料、补充说明和必要工具结果会发送给百炼。Mac 本地语音派发的明确任务也包括转写。\n\n本地文件、微信和长期记忆不会随任务上传。切换会清除待用资料并暂停原云端任务。", "使用" + Self.names[index]) { return }
        send("brain", ["model":model, "consent":index > 0])
    }

    /// 只有用户确认本次会话需要的所有传输后，才把启动命令交给宿主。
    func toggleVoice() {
        if phase != "idle" { send("stop"); return }
        guard unlocked else { return }
        if let request = voiceRequest(authorize: { confirm($0, $1, $2) }) {
            clearNotice?.cancel()
            notice = ""
            send("start", request)
        }
    }

    /// 固定本次选择，分别确认百炼音画与一种检索方式，取消时不产生启动参数。
    func voiceRequest(authorize: (String, String, String) -> Bool) -> Fields? {
        var values = config
        let cloud = cloudVoice, mode = searchMode
        let picture = phone ? phoneNotices.text("cloud") :
            (video ? "检测到说话时还会尝试发送一张开口画面。" : "摄像头已关闭。")
        let notice = searchOption(mode)
        if (cloud && picture.isEmpty) || (mode != .off && (notice.text("title").isEmpty || notice.text("body").isEmpty)) {
            toast("缺少本次授权说明，请重新启动工作台。")
            return nil
        }
        let action = mode == .off ? "同意并启动" : "同意并继续"
        if cloud && !authorize("启动百炼实时语音？",
            "麦克风音频将持续发送到百炼，可能产生费用。" + picture + "请戴好耳机。停止语音后结束传输。", action) { return nil }
        if mode != .off && !authorize(notice.text("title"), notice.text("body"), "允许本次检索") {
            toast("已取消启动。可在「设置 → 问型号时」改选搜索方式。")
            return nil
        }
        values["phone_reverse_search"] = mode == .reverse
        values["phone_web_search"] = mode == .web
        values["phone_image_search"] = mode == .image
        for name in ["gateway_input_device", "gateway_output_device"] where values[name] as? Int == -1 { values[name] = NSNull() }
        return ["config":values, "consent":cloud, "reverseConsent":mode == .reverse,
                "webConsent":mode == .web, "imageConsent":mode == .image]
    }

    /// 在没有本机目录配置时引导用户选择安装位置。
    func toggleBackend() {
        if !state.flag("owned") && ["demo_dir","engine_dir","model_dir"].contains(where: {profile.text($0).isEmpty}) {
            panel = .backend
        } else { send("backend") }
    }

    /// 按当前确认的具体型号提交文本和显式资料。
    func submit(_ text: String, _ inputs: Fields = [:]) {
        send("submit", ["text":text, "inputs":inputs, "model":Self.models[brain]])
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
    @Published var frame: NSImage?
    /// 单独更新预览，避免每帧重建所有任务与设置。
    func update(_ encoded: String) {
        if let bytes = Data(base64Encoded: encoded) { frame = NSImage(data: bytes) }
    }
}

/// 将默认键交给取消，涉及费用、外发与删除时需要明确点击。
@MainActor func confirm(_ title: String, _ info: String, _ action: String, accessory: NSView? = nil) -> Bool {
    let alert = NSAlert()
    alert.messageText = title
    alert.informativeText = info
    alert.accessoryView = accessory
    alert.addButton(withTitle: action).keyEquivalent = ""
    alert.addButton(withTitle: "取消").keyEquivalent = "\r"
    return alert.runModal() == .alertFirstButtonReturn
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
