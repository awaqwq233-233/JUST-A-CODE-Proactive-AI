import SwiftUI
import AppKit

@MainActor final class AppDelegate: NSObject, NSApplicationDelegate {
    /// 从终端或桌面启动时都把焦点交给工作台。
    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        let symbol = NSImage(systemSymbolName: "waveform.circle.fill", accessibilityDescription: "J.A.C.")
        let palette = NSImage.SymbolConfiguration(paletteColors: [.white, .systemIndigo])
        NSApp.applicationIconImage = symbol?.withSymbolConfiguration(palette)
        NSApp.activate(ignoringOtherApps: true)
    }

    /// 关闭工作台即结束所属会话，外部后端由其原进程管理。
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    /// 等待父进程确认媒体释放、任务保存及后端退出，避免强制结束造成重复执行。
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        let model = Workbench.shared
        guard model.connected else { return .terminateNow }
        if !model.quitting {
            model.quitting = true
            model.send("quit")
        }
        // 保持主队列可处理管道回执，清理完成后再发出最终退出请求。
        return .terminateCancel
    }
}

struct JACApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @StateObject private var model = Workbench.shared
    var body: some Scene {
        Window("J.A.C.", id: "desk") {
            Desk().environmentObject(model)
                #if NATIVE_PREVIEW
                .preferredColorScheme(model.previewScheme)
                #endif
                .onAppear {
                    #if NATIVE_PREVIEW
                    NativePreview.start(model)
                    #endif
                }
        }
        .defaultSize(width: 1210, height: 765)
        .windowToolbarStyle(.unified)
        .commands {
            SidebarCommands()
            CommandGroup(replacing: .newItem) {
                Button("新建任务…") { model.panel = .task }.keyboardShortcut("n").disabled(!model.connected)
            }
            CommandGroup(replacing: .appSettings) {
                Button("设置…") { model.page = .settings }.keyboardShortcut(",")
                Button("百炼配置…") { model.send("credentials") }.disabled(!model.unlocked)
            }
            CommandMenu("工作台") {
                Button(model.voiceButtonTitle) { model.toggleVoice() }
                    .keyboardShortcut("v", modifiers: [.command, .shift])
                    .disabled(!model.canToggleVoice)
                Button("停止电脑操作") { model.send("control", ["id":"", "action":"stopActions"]) }
                    .keyboardShortcut(".", modifiers: [.command, .shift])
                Divider()
                ForEach(Array(Page.allCases.enumerated()), id: \.offset) { index, page in
                    Button(page.title) { model.page = page }
                        .keyboardShortcut(KeyEquivalent(Character(String(index + 1))), modifiers: .command)
                }
            }
        }
    }
}

@main enum EntryPoint {
    /// 自检不初始化窗口或设备。双击缓存中的应用包时交给项目解释器启动宿主。
    @MainActor static func main() throws {
        if CommandLine.arguments.contains("--check") {
            let count = Workbench.models.count
            precondition(count == 4 && Workbench.names.count == count && Set(Workbench.models).count == count)
            for i in Workbench.models.indices {
                precondition(ModelTrack.index(CGFloat(50 + i * 100), width: CGFloat(100 * count), count: count) == i)
            }
            let model = Workbench()
            model.receive("brain", "qwen3.5-9b")
            precondition(model.localBrain && Workbench.names[model.brain] == "本地 9B")
            model.receive("brain", "qwen4-max")
            model.receive("delta", "测")
            model.receive("delta", "试")
            precondition(model.brain == 2 && !model.localBrain && model.entries.count == 1 && model.entries[0].text == "测试")
            #if NATIVE_PREVIEW
            NativePreview.verifyVoiceSearch()
            #endif
            print("JAC SwiftUI Liquid Glass ready")
            return
        }
        #if !NATIVE_PREVIEW
        if !CommandLine.arguments.contains("--stdio") {
            var root = Bundle.main.bundleURL
            for _ in 0..<5 { root.deleteLastPathComponent() }
            let python = root.appendingPathComponent(".cache/m0/venv/bin/python")
            let entry = root.appendingPathComponent("main.py")
            guard FileManager.default.isExecutableFile(atPath: python.path),
                  FileManager.default.fileExists(atPath: entry.path) else {
                showError("未找到项目运行环境，请从项目目录启动 main.py。")
                return
            }
            let host = Process()
            host.executableURL = python
            host.arguments = [entry.path, "--gui"]
            host.currentDirectoryURL = root
            try host.run()
            return
        }
        #endif
        JACApp.main()
    }
}
