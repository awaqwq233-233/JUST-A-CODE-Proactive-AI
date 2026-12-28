import SwiftUI
import AppKit
import ScreenCaptureKit

/// 仅编入测试程序。使用虚构内容导出本窗口，不接触后台、钥匙串、音画或屏幕录制。
@MainActor enum NativePreview {
    /// 只向测试窗口派发本地鼠标事件，验证真实 SwiftUI 手势而不驱动系统指针。
    static func drag(_ window: NSWindow, from: CGFloat, to: CGFloat) {
        let points: [(NSEvent.EventType, CGFloat)] = [(.leftMouseDown, from), (.leftMouseDragged, (from + to) / 2),
                                                     (.leftMouseDragged, to), (.leftMouseUp, to)]
        for (index, point) in points.enumerated() {
            let position = NSPoint(x: point.1, y: window.frame.height - 93)
            if let event = NSEvent.mouseEvent(with: point.0, location: position, modifierFlags: [],
                                              timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                                              context: nil, eventNumber: index, clickCount: 1, pressure: 1) {
                window.sendEvent(event)
            }
        }
    }

    /// 等待真实窗口布局，检查浅色和深色的主界面及各导航分区。
    static func start(_ model: Workbench) {
        let bridged = CommandLine.arguments.contains("--stdio")
        if !bridged { model.connected = true }
        model.config = ["omni_backend":"gateway", "omni_video_enabled":true, "gateway_phone_usb":false,
                        "omni_fps":5, "gateway_session_seconds":240, "gateway_retry_limit":3,
                        "gateway_transcription_enabled":true, "gateway_brain_url":"http://127.0.0.1:12345"]
        model.state = ["phase":"idle", "backend":"stopped"]
        model.tasks = [["task_id":"example", "status":"paused", "request":"比较两份测试资料并生成报告",
                        "brain_model":"qwen4-max", "plan":["按章节查看要点", "汇总差异并核对来源"]]]
        model.memory = ["ready":true, "automatic":true, "revision":1,
                        "facts":[["id":"test", "content":"演示内容 · 习惯使用简短回复"]]]
        model.log("本机模拟预览")
        Task {
            try? await Task.sleep(for: .seconds(0.9))
            if bridged {
                guard model.connected, model.devices.first?.text("name") == "模拟输出" else { exit(5) }
                model.send("brain", ["model":"qwen4-35b-a3b", "consent":true])
                try? await Task.sleep(for: .seconds(0.3))
                guard model.brain == 1 else { exit(6) }
                model.selectBrain(0)
                try? await Task.sleep(for: .seconds(0.3))
                guard model.brain == 0 else { exit(7) }
            }
            guard let window = NSApp.windows.first(where: { $0.isVisible && $0.contentView != nil }) else { exit(2) }
            window.setContentSize(NSSize(width: 1100, height: 700))
            let pages = [Page.home, .home, .tasks, .memory, .settings, .settings, .logs, .home, .home, .home]
            for (index, page) in pages.enumerated() {
                model.previewScheme = index == 1 ? .dark : .light
                NSApp.appearance = NSAppearance(named: index == 1 ? .darkAqua : .aqua)
                if index == 1 {
                    drag(window, from: 309, to: 423)
                    if bridged { model.send("brain", ["model":"qwen4-max", "consent":true]) }
                    else { model.brain = 2 }
                    model.add("我", "帮我把今天的计划整理成三件事。")
                    model.add("J.A.C.", "可以，先完成最重要的一件，再安排资料整理和复盘。")
                }
                if index == 4 {
                    model.config["gateway_phone_usb"] = true
                    guard model.cloudVoice && model.phone && !model.imageSearch && !model.webSearch else { exit(12) }
                    let options = model.config
                    model.config["omni_backend"] = "gateway"
                    model.config["phone_web_search"] = true
                    guard model.webSearch && model.mediaNotice.contains("必应") else { exit(14) }
                    model.config["omni_backend"] = "bailian"
                    guard !model.webSearch && !model.imageSearch else { exit(15) }
                    model.config["phone_image_search"] = true
                    guard model.imageSearch && model.mediaNotice.contains("图搜图") else { exit(16) }
                    model.config["omni_backend"] = "gateway"
                    model.config["gateway_transcription_enabled"] = false
                    guard !model.imageSearch && !model.webSearch else { exit(17) }
                    model.config = options
                    let snapshot = model.state
                    model.state = ["phase":"live", "state":"ready", "speaking":true, "listening":true]
                    guard model.status == "正在回应 · 也在听" else { exit(13) }
                    model.state = snapshot
                }
                if index == 5 { model.config["omni_backend"] = "gateway" }
                if index == 6 {
                    model.config["gateway_phone_usb"] = false
                    model.config["omni_backend"] = "bailian"
                }
                model.page = page
                if index == 7 { model.panel = .task }
                if index == 8 {
                    if bridged {
                        model.send("credentials")
                        try? await Task.sleep(for: .seconds(0.3))
                        guard model.credentials.object("voice").text("action") == "enable" else { exit(10) }
                        model.voiceBusy = true
                        model.send("voiceSelection", ["action":"enable", "host":model.credentials.text("host")])
                    } else { model.panel = .credentials }
                }
                if index == 9 { model.panel = .backend }
                try? await Task.sleep(for: .seconds(0.52))
                if index == 1 && (model.brain != 2 || !model.cloudVoice) { exit(8) }
                if index == 8 && bridged && (model.voiceBusy || model.credentials.object("voice").text("action") != "default") {
                    exit(11)
                }
                do {
                    let content = try await SCShareableContent.currentProcess
                    guard let own = content.windows.first(where: { $0.windowID == window.windowNumber }) else { exit(3) }
                    let filter = SCContentFilter(desktopIndependentWindow: own)
                    let config = SCStreamConfiguration()
                    config.width = Int(own.frame.width)
                    config.height = Int(own.frame.height)
                    config.ignoreShadowsSingleWindow = true
                    config.showsCursor = false
                    let cg = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: config)
                    let rep = NSBitmapImageRep(cgImage: cg)
                    let target = URL(fileURLWithPath:"mac-\(index).png")
                    try rep.representation(using: .png, properties: [:])!.write(to: target)
                } catch {
                    print("无法读取当前测试窗口", error.localizedDescription)
                    exit(4)
                }
                if index >= 7 {
                    model.panel = nil
                    try? await Task.sleep(for: .seconds(0.35))
                }
            }
            if bridged {
                drag(window, from: 890, to: 662)
                try? await Task.sleep(for: .seconds(0.5))
                guard model.brain == 0 && model.cloudVoice else { exit(9) }
            }
            if !bridged { model.connected = false }
            NSApp.terminate(nil)
        }
    }
}
