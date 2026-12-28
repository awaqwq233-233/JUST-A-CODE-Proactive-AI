import SwiftUI
import AppKit
import ScreenCaptureKit

/// 仅编入测试程序。使用虚构内容导出本窗口，不接触后台、钥匙串、音画或屏幕录制。
@MainActor enum NativePreview {
    /// 在无窗口自检中使用真实设置和启动参数，不发送命令、不显示授权对话框。
    static func verifyVoiceSearch() {
        let model = Workbench()
        let settings: Fields = ["gateway_phone_usb":true, "omni_backend":"gateway", "gateway_transcription_enabled":true,
                                "phone_web_search":false, "phone_image_search":false, "phone_reverse_search":false]
        let routes: [ModelSearch] = [.reverse, .web, .image]
        var notices: Fields = ["cloud":"实时"]
        for mode in routes {
            notices[mode.rawValue] = ["label":mode.rawValue, "title":"允许本次检索？", "body":mode.rawValue]
        }
        let setup: Fields = ["config":settings, "phoneNotices":notices]
        model.receive("setup", setup)
        precondition(model.searchMode == .reverse && model.mediaNotice.contains("百度"))
        model.cloudVoice = true
        precondition(model.searchMode == .reverse && model.mediaNotice.contains("百炼"))
        model.state = ["phase":"live", "state":"ready"]
        precondition(model.conversationHint.contains("这是什么型号"))
        model.state = ["phase":"live", "state":"reconnecting"]
        precondition(!model.conversationHint.contains("这是什么型号"))
        model.state = ["phase":"idle"]
        for cloud in [false, true] {
            model.cloudVoice = cloud
            model.config["gateway_transcription_enabled"] = !cloud
            for mode in ModelSearch.allCases where cloud || mode != .image {
                model.searchChoice = mode
                precondition(model.searchMode == mode)
                precondition(model.mediaNotice.contains("百炼") == cloud && model.mediaNotice.contains("百度") == (mode == .reverse))
                var prompts: [String] = []
                let request = model.voiceRequest { _, message, _ in
                    prompts.append(message)
                    return true
                }!
                let values = request.object("config")
                precondition(prompts.count == (cloud ? 1 : 0) + (mode == .off ? 0 : 1))
                precondition(request.flag("consent") == cloud && (!cloud || prompts.first!.contains("实时")))
                for route in routes {
                    precondition(request.flag(route.rawValue + "Consent") == (route == mode))
                    precondition(values.flag("phone_" + route.rawValue + "_search") == (route == mode))
                }
                if mode != .off {
                    precondition(prompts.last == mode.rawValue)
                    precondition(model.voiceRequest { _, message, _ in message.contains("实时") } == nil)
                }
                if cloud { precondition(model.voiceRequest { _, _, _ in false } == nil) }
            }
        }
        model.searchChoice = .off
        model.receive("setup", setup)
        precondition(model.searchMode == .off)
        model.cloudVoice = true
        model.searchChoice = .image
        model.cloudVoice = false
        precondition(model.searchMode == .web)
        model.config["gateway_transcription_enabled"] = false
        precondition(!model.canSearch && model.searchMode == .off)
        model.config["gateway_phone_usb"] = false
        model.cloudVoice = true
        precondition(!model.canSearch && model.searchMode == .off)
        model.receive("setup", ["config":settings])
        precondition(model.voiceRequest { _, _, _ in true } == nil)
    }

    /// 仅向预览进程自己的窗口模拟焦点通知和拖动，不激活其他窗口或驱动系统指针。
    static func drag(_ window: NSWindow, from: CGFloat, to: CGFloat) {
        // 非前台测试进程可能收不到 AppKit 的键窗口回调，此时 SwiftUI 会丢掉第一次按下。
        if !window.isKeyWindow { window.becomeKey() }
        let points: [(NSEvent.EventType, CGFloat)] = [(.leftMouseDown, from), (.leftMouseDragged, (from + to) / 2),
                                                     (.leftMouseDragged, to), (.leftMouseUp, to)]
        for (index, point) in points.enumerated() {
            let position = NSPoint(x: point.1, y: window.frame.height - 93)
            guard let event = NSEvent.mouseEvent(with: point.0, location: position, modifierFlags: [],
                                                 timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                                                 context: nil, eventNumber: index, clickCount: 1, pressure: 1),
                  event.window === window else { exit(18) }
            window.sendEvent(event)
        }
    }

    /// 仅截取当前模拟程序自己的窗口。系统合成器暂不可用时改用本窗口内容视图，不采集桌面。
    static func previewBitmap(_ window: NSWindow, index: Int) async throws -> NSBitmapImageRep {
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
            return NSBitmapImageRep(cgImage: cg)
        } catch let error as NSError where error.domain == SCStreamErrorDomain && error.code == -3811 {
            guard let view = window.contentView, !view.bounds.isEmpty,
                  let bitmap = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { throw error }
            view.layoutSubtreeIfNeeded()
            view.cacheDisplay(in: view.bounds, to: bitmap)
            try "AppKit".write(toFile: "view-\(index).txt", atomically: true, encoding: .utf8)
            return bitmap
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
                    guard model.unlocked && !model.cloudVoice && model.brain == 0 else { exit(19) }
                    drag(window, from: 309, to: 423)
                    if bridged { model.send("brain", ["model":"qwen4-max", "consent":true]) }
                    else { model.brain = 2 }
                    model.add("我", "帮我把今天的计划整理成三件事。")
                    model.add("J.A.C.", "可以，先完成最重要的一件，再安排资料整理和复盘。")
                }
                if index == 4 {
                    model.config["gateway_phone_usb"] = true
                    guard model.cloudVoice && model.phone && model.searchMode == .reverse else { exit(12) }
                    model.searchChoice = .image
                    guard model.searchMode == .image && model.mediaNotice.contains("图搜图") else { exit(16) }
                    let snapshot = model.state
                    model.state = ["phase":"live", "state":"ready", "speaking":true, "listening":true]
                    guard model.status == "正在回应 · 也在听" else { exit(13) }
                    model.state = snapshot
                }
                if index == 5 {
                    model.cloudVoice = false
                    guard model.searchMode == .web && model.mediaNotice.contains("必应") else { exit(14) }
                }
                if index == 6 {
                    model.config["gateway_phone_usb"] = false
                    model.cloudVoice = true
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
                if index == 1 && !model.cloudVoice { exit(8) }
                if index == 1 && model.brain != 2 { exit(20) }
                if index == 8 && bridged && (model.voiceBusy || model.credentials.object("voice").text("action") != "default") {
                    exit(11)
                }
                do {
                    let rep = try await previewBitmap(window, index: index)
                    let target = URL(fileURLWithPath:"mac-\(index).png")
                    try rep.representation(using: .png, properties: [:])!.write(to: target)
                } catch {
                    // stdout 只用于宿主协议。临时诊断不包含画面、路径或外部错误原文。
                    let reason = error as NSError
                    let detail = "window \(index), \(reason.domain) \(reason.code)"
                    try? detail.write(toFile: "capture-error.txt", atomically: true, encoding: .utf8)
                    exit(4)
                }
                if index >= 7 {
                    model.panel = nil
                    try? await Task.sleep(for: .seconds(0.35))
                }
            }
            if bridged {
                guard model.unlocked && model.brain == 2 && model.cloudVoice else { exit(21) }
                drag(window, from: 890, to: 662)
                try? await Task.sleep(for: .seconds(0.5))
                guard model.brain == 0 && model.cloudVoice else { exit(9) }
            }
            if !bridged { model.connected = false }
            NSApp.terminate(nil)
        }
    }
}
