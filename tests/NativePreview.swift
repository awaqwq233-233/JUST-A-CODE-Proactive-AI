import SwiftUI
import AppKit
import ScreenCaptureKit

/// 仅编入测试程序。使用虚构内容导出本窗口，不接触后台、钥匙串、音画或屏幕录制。
@MainActor enum NativePreview {
    /// 在无窗口自检中使用真实设置和启动参数，不发送命令、不显示授权对话框。
    static func verifyVoiceSearch() {
        NSApplication.shared.setActivationPolicy(.prohibited)
        let model = Workbench()
        let settings: Fields = ["gateway_phone_usb":true, "omni_backend":"gateway", "gateway_transcription_enabled":true,
                                "phone_web_search":false, "phone_image_search":false, "phone_reverse_search":false]
        let routes: [ModelSearch] = [.reverse, .web, .image]
        var notices: Fields = ["cloud":"实时"]
        for mode in routes {
            notices[mode.rawValue] = ["label":mode.rawValue, "title":"允许本次检索？", "body":mode.rawValue,
                                      "brand":"单问品牌且本机难辨时，也使用 " + mode.rawValue]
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
                precondition(model.mediaNotice.contains("手动测试可能另发一张图给百炼") == cloud)
                precondition(model.mediaNotice.contains("开口帧") == cloud)
                precondition(model.searchHint.contains("手动测试可能另发一张图给百炼并计费") == cloud)
                var prompts: [String] = []
                let request = model.voiceRequest { title, message, action, checkbox in
                    precondition((checkbox != nil) == (message == mode.rawValue && mode != .off))
                    if let checkbox {
                        precondition(checkbox.state == .off && checkbox.title.contains(mode.rawValue))
                        let alert = confirmationAlert(title, message, action, accessory: checkbox)
                        alert.layout()
                        precondition(!alert.window.isVisible && alert.accessoryView === checkbox)
                        precondition(alert.buttons.map(\.keyEquivalent) == ["", "\r"])
                        precondition(checkbox.bounds.width + 1 >= checkbox.intrinsicContentSize.width)
                    }
                    prompts.append(message)
                    return true
                }!
                let values = request.object("config")
                precondition(!request.flag("brandConsent") && request.text("brandMode").isEmpty)
                precondition(values["brand_search_consent"] == nil)
                precondition(prompts.count == (cloud ? 1 : 0) + (mode == .off ? 0 : 1))
                precondition(request.flag("consent") == cloud && (!cloud || prompts.first!.contains("实时")))
                for route in routes {
                    precondition(request.flag(route.rawValue + "Consent") == (route == mode))
                    precondition(values.flag("phone_" + route.rawValue + "_search") == (route == mode))
                }
                if mode != .off {
                    precondition(prompts.last == mode.rawValue)
                    let withBrand = model.voiceRequest { _, _, _, box in
                        box?.state = .on
                        return true
                    }!
                    precondition(withBrand.flag("brandConsent") && withBrand.text("brandMode") == mode.rawValue)
                    let refused = model.voiceRequest { _, message, _, box in
                        if let box { precondition(box.state == .off); box.state = .on }
                        return message.contains("实时")
                    }
                    precondition(refused == nil)
                    precondition(!model.voiceRequest { _, _, _, _ in true }!.flag("brandConsent"))
                }
                if cloud { precondition(model.voiceRequest { _, _, _, _ in false } == nil) }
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
        var legacy = notices
        legacy["web"] = ["title":"仅必应", "body":"只核对型号"]
        model.receive("setup", ["config":settings, "phoneNotices":legacy])
        let legacyRequest = model.voiceRequest { _, _, _, box in
            precondition(box == nil)
            return true
        }!
        precondition(legacyRequest.flag("webConsent") && !legacyRequest.flag("brandConsent"))
        model.receive("setup", ["config":settings])
        precondition(model.voiceRequest { _, _, _, _ in true } == nil)
        verifyPhoneTools(settings, notices)
        verifyVisionReview(settings, notices)
        verifyPhoneViews(settings)
    }

    /// 同帧复核只认本次选择，不随工具、检索、设备偏好或过期配置恢复。
    static func verifyVisionReview(_ settings: Fields, _ notices: Fields) {
        let model = Workbench()
        model.searchChoice = .off
        var stale = settings, labels = notices
        stale["phone_vision_review"] = true
        stale["omni_video_enabled"] = false // 只影响 Mac，切 USB 手机后实际使用后摄。
        labels["review"] = ["label":"本次用 9B 复核画面", "hint":"仅限本机", "body":"复核同图"]
        let setup: Fields = ["config":stale, "phoneNotices":labels]
        model.receive("setup", setup)
        precondition(model.canVisionReview && !model.usesVisionReview && model.config["phone_vision_review"] == nil)
        for index in Workbench.models.indices {
            model.brain = index
            model.visionReviewSelected = true
            model.receive("state", ["phase":"idle"])
            let request = model.voiceRequest { _, _, _, _ in preconditionFailure() }!
            let config = request.object("config")
            precondition(request.flag("visionReviewConsent") && config.flag("omni_video_enabled"))
            precondition(config["phone_vision_review"] == nil && !request.flag("toolsConsent"))
            precondition(!request.flag("reverseConsent") && !request.flag("webConsent") && !request.flag("imageConsent"))
            precondition(request.text("toolsBrain") == Workbench.models[index])
            model.receive("state", ["phase":"live", "state":"reconnecting"])
            precondition(model.usesVisionReview && !model.unlocked)
            model.receive("state", ["phase":"idle"])
            precondition(!model.usesVisionReview && model.unlocked)
            precondition(model.voiceRequest { _, _, _, _ in preconditionFailure() }!["visionReviewConsent"] == nil)
        }
        for key in ["gateway_phone_usb", "gateway_transcription_enabled"] {
            model.visionReviewSelected = true
            model.config[key] = false
            precondition(!model.canVisionReview && !model.visionReviewSelected)
            model.config[key] = true
            precondition(model.canVisionReview && !model.usesVisionReview)
        }
        model.visionReviewSelected = true
        model.cloudVoice = true
        precondition(!model.canVisionReview && !model.visionReviewSelected)
        let cloud = model.voiceRequest { _, _, _, _ in true }!
        precondition(cloud["visionReviewConsent"] == nil && cloud.object("config")["phone_vision_review"] == nil)
        model.cloudVoice = false
        model.visionReviewSelected = true
        model.receive("setup", setup)
        precondition(!model.usesVisionReview)
        model.receive("setup", ["config":stale, "phoneNotices":notices])
        precondition(!model.canVisionReview)
    }

    /// 以纯内存彩条模拟一帧 4:3 输入。测试程序不连接宿主或媒体设备。
    static func sampleFrame() -> String {
        let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 640, pixelsHigh: 480,
                                      bitsPerSample: 8, samplesPerPixel: 3, hasAlpha: false, isPlanar: false,
                                      colorSpaceName: .deviceRGB, bytesPerRow: 1920, bitsPerPixel: 24)!
        let colors: [[UInt8]] = [[217,208,193], [163,104,72], [76,142,159], [83,142,105],
                                [183,106,85], [128,80,61], [62,113,145], [175,208,214]]
        let pixels = bitmap.bitmapData!
        for y in 0..<480 {
            for x in 0..<640 {
                let row = (y * 640 + x) * 3
                let color = colors[x / 80]
                for c in 0...2 { pixels[row + c] = y < 360 ? color[c] : color[c] / 2 }
            }
        }
        return bitmap.representation(using: .png, properties: [:])!.base64EncodedString()
    }

    /// 两条语音线路都必须等新帧，切页、重连和停止均作废上一张预览。
    static func verifyPhoneViews(_ settings: Fields) {
        let model = Workbench(), image = sampleFrame()
        model.receive("setup", ["config":settings])
        model.searchChoice = .off
        precondition(!model.canToggleVoice && model.unlocked)
        model.receive("state", ["phase":"idle", "backend":"external"])
        model.toggleVoice()
        precondition(!model.unlocked && model.canToggleVoice && model.voiceButtonTitle == "停止连接")
        model.receive("state", ["phase":"idle", "backend":"external"])
        precondition(!model.unlocked)
        model.receive("state", ["phase":"starting", "backend":"external"])
        model.receive("state", ["phase":"stopping", "backend":"external"])
        precondition(!model.canToggleVoice)
        model.receive("state", ["phase":"idle", "backend":"external"])
        precondition(model.canToggleVoice && model.unlocked)
        model.searchChoice = .reverse
        let live: Fields = ["phase":"live", "state":"ready", "listening":true, "testReady":true,
                            "testHint":"本地语音处理。查型号时可向百度传图，并用必应核对。", "level":0.32]
        precondition(ViewTest.allCases.map(\.rawValue) == ["scene", "model"])
        for cloud in [false, true] {
            model.cloudVoice = cloud
            model.receive("state", live)
            precondition(!model.viewTestReady && model.viewPlaceholder.contains("等待手机"))
            model.receive("frame", image)
            precondition(model.preview.frame?.size.width == 640 && !model.viewTestReady)
            model.showTests = true
            precondition(model.viewTestReady)
            model.setWindowVisible(false)
            model.receive("frame", image)
            precondition(model.preview.frame == nil && !model.viewTestReady && model.phase == "live")
            model.setWindowVisible(true)
            precondition(!model.viewTestReady)
            model.receive("frame", image)
            precondition(model.viewTestReady)
            model.panel = .task
            model.receive("frame", image)
            precondition(!model.viewTestReady && model.preview.frame == nil)
            model.panel = nil
            precondition(!model.viewTestReady)
            model.receive("frame", image)
            model.receive("state", ["phase":"live", "state":"reconnecting"])
            model.receive("frame", image)
            precondition(model.preview.frame == nil && !model.viewTestReady && model.viewTestHint.contains("重连"))
            model.receive("state", live)
            model.receive("frame", image)
            model.page = .tasks
            model.receive("frame", image)
            precondition(!model.showTests && model.preview.frame == nil)
            model.page = .home
            model.receive("frame", image)
            model.receive("state", ["phase":"idle"])
            precondition(model.preview.frame == nil)
        }
        model.receive("taskOverview", ["active":1, "queued":1, "needs_input":1, "request":"整理设备对比表"])
        precondition(model.pendingTasks == 3 && model.taskSummary.contains("排队"))
        model.receive("taskOverview", ["active":2, "queued":0, "status":"pausing"])
        precondition(model.pendingTasks == 2 && model.taskSummary == "处理中 2")
        model.receive("taskOverview", ["active":2, "queued":1, "needs_input":1, "request":"整理设备对比表"])
        precondition(model.pendingTasks == 4 && model.taskSummary == "处理中 2 · 排队 1")
        precondition(model.taskBreakdown == "共 4 项，处理中 2、排队 1、待补充 1、已暂停 0")
        if CommandLine.arguments.contains("--render-workbench") {
            renderWorkbench(model, image: image, live: live)
        }
    }

    /// 显式要求时离屏渲染自己的 SwiftUI 内容。窗口始终隐藏，不录屏、不激活前台。
    static func renderWorkbench(_ model: Workbench, image: String, live: Fields) {
        let app = NSApplication.shared
        app.setActivationPolicy(.prohibited)
        model.cloudVoice = false
        model.phoneToolsSelected = true
        model.receive("state", live)
        model.receive("frame", image)
        model.showTests = true
        let records: [Fields] = [
            ["task_id":"jac-test1", "status":"running", "request":"整理设备对比表",
             "message":"正在核对续航数据。", "stage":2, "plan":["查找官方规格说明","核对电池和充电方式","整理对比表"],
             "budget":["used_calls":4,"calls":40,"used_seconds":12.0] as Fields],
            ["task_id":"jac-read", "status":"running", "request":"查一下明天的天气"],
            ["task_id":"jac-test2", "status":"queued", "request":"整理这周的会议纪要"],
            ["task_id":"jac-test3", "status":"needs_input", "request":"请对比两份资料", "answer":"请补充第二份资料。"],
            ["task_id":"jac-test4", "status":"completed", "request":"整理连接步骤", "answer":"示例设备已核对。"]]
        let view = NSHostingView(rootView: Desk().background(Color.white).environmentObject(model))
        let rect = NSRect(x: 0, y: 0, width: 1100, height: 700)
        let window = NSWindow(contentRect: rect, styleMask: [.borderless], backing: .buffered, defer: false)
        window.appearance = NSAppearance(named: .aqua)
        view.frame = rect
        view.wantsLayer = true
        window.contentView = view
        for page in [Page.home, .tasks] {
            model.page = page
            if page == .tasks { model.receive("tasks", records) }
            RunLoop.main.run(until: Date.now.addingTimeInterval(0.25))
            view.layoutSubtreeIfNeeded()
            view.displayIfNeeded()
            precondition(!window.isVisible)
            flattenBlending(view.layer!)
            let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(view.bounds.width),
                                          pixelsHigh: Int(view.bounds.height), bitsPerSample: 8, samplesPerPixel: 4,
                                          hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                                          bytesPerRow: 0, bitsPerPixel: 0)!
            view.cacheDisplay(in: view.bounds, to: bitmap)
            try! bitmap.representation(using: .png, properties: [:])!
                .write(to: URL(fileURLWithPath:"native-\(page.rawValue).png"))
        }
        model.page = .home
        model.receive("frame", image)
        RunLoop.main.run(until: Date.now.addingTimeInterval(1.65))
        precondition(model.preview.frame == nil)
        window.contentView = nil
    }

    /// 隐藏窗口没有系统玻璃合成器。只在导出测试位图时关闭混合，保留控件布局与画面像素。
    static func flattenBlending(_ layer: CALayer) {
        layer.compositingFilter = nil
        for child in layer.sublayers ?? [] { flattenBlending(child) }
    }

    /// 串联语音、检索、工具与具体任务模型，逐步拒绝和重启都不得复用同意。
    static func verifyPhoneTools(_ settings: Fields, _ notices: Fields) {
        let model = Workbench()
        var tools: Fields = [:], stale = settings
        stale["phone_tools"] = true
        stale["phone_tools_consent"] = true
        stale["brand_search_consent"] = true
        for service in ["gateway", "bailian"] {
            var options: Fields = [:]
            for id in Workbench.models {
                options[id] = ["title":"本次允许任务？", "body":service + id, "hint":id]
            }
            tools[service] = options
        }
        model.receive("setup", ["config":stale, "phoneNotices":notices, "phoneToolsNotices":tools])
        model.searchChoice = .off
        precondition(!model.usesPhoneTools && !model.canStageInputs)
        let closed = model.voiceRequest { _, _, _, _ in preconditionFailure() }!
        precondition(!closed.flag("brandConsent") && closed.object("config")["brand_search_consent"] == nil)
        precondition(!closed.flag("toolsConsent") && !closed.object("config").flag("phone_tools"))
        precondition(closed.object("config")["phone_tools_consent"] == nil)
        model.config["gateway_input_device"] = 8
        model.config["omni_video_enabled"] = false
        let phone = model.voiceRequest { _, _, _, _ in preconditionFailure() }!.object("config")
        precondition(phone["gateway_input_device"] is NSNull && phone.flag("omni_video_enabled"))
        model.config["gateway_phone_usb"] = false
        let desktop = model.voiceRequest { _, _, _, _ in preconditionFailure() }!.object("config")
        precondition(desktop["gateway_input_device"] as? Int == 8 && !desktop.flag("omni_video_enabled"))
        model.config["gateway_phone_usb"] = true
        model.phoneToolsSelected = true
        for cloud in [false, true] {
            model.cloudVoice = cloud
            model.config["gateway_transcription_enabled"] = !cloud
            for (index, name) in Workbench.models.enumerated() {
                model.receive("brain", name)
                precondition(model.usesPhoneTools && model.canStageInputs == (index == 0))
                precondition(model.toolsNotice.text("hint") == name)
                let expected = (cloud ? "bailian" : "gateway") + name
                for mode in ModelSearch.allCases where cloud || mode != .image {
                    model.searchChoice = mode
                    let steps = (cloud ? 1 : 0) + (mode == .off ? 0 : 1) + 1
                    var messages: [String] = []
                    let request = model.voiceRequest { _, body, _, brand in
                        precondition((brand != nil) == (mode != .off && body == mode.rawValue))
                        brand?.state = .on
                        messages.append(body)
                        return true
                    }!
                    precondition(request.flag("brandConsent") == (mode != .off))
                    precondition(messages.count == steps && messages.last == expected)
                    precondition(request.flag("toolsConsent") && request.text("toolsBrain") == name)
                    precondition(request.object("config").flag("phone_tools") && request.flag("consent") == cloud)
                    for deny in 1...steps {
                        var seen = 0
                        let refused = model.voiceRequest { _, _, _, brand in
                            if let brand { precondition(brand.state == .off); brand.state = .on }
                            seen += 1
                            return seen != deny
                        }
                        precondition(refused == nil && seen == deny)
                    }
                }
            }
        }
        model.cloudVoice = false
        model.searchChoice = .off
        precondition(!model.usesPhoneTools)
        model.config["gateway_phone_usb"] = false
        model.config["gateway_transcription_enabled"] = true
        precondition(!model.usesPhoneTools)
        model.receive("setup", ["config":settings, "phoneNotices":notices])
        precondition(model.voiceRequest { _, _, _, _ in true } == nil)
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
