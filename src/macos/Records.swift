import SwiftUI

struct ReportLinks: View {
    let path: String
    var body: some View {
        HStack {
            Button("打开报告", systemImage: "doc.text") { open(false) }
            Button("打开目录", systemImage: "folder") { open(true) }
        }
    }

    /// 只打开运行时已交付的报告，禁止跳转到模型文本里的任意链接。
    func open(_ folder: Bool) {
        let url = URL(fileURLWithPath: path)
        guard FileManager.default.fileExists(atPath: url.path) else { showError("未找到报告"); return }
        NSWorkspace.shared.open(folder ? url.deletingLastPathComponent() : url)
    }
}

struct Tasks: View {
    @EnvironmentObject var model: Workbench
    @ViewState private var selected: String?
    @ViewState private var extra = false
    var record: Fields? { model.tasks.first { $0.text("task_id") == selected } }
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Text("插话和停止语音都不会暂停任务。").foregroundStyle(.secondary)
                Spacer()
                if model.busy && model.pendingTasks == 0 {
                    Button("取消前台操作", systemImage: "xmark.circle") { model.send("cancel") }
                        .help("只取消当前语音操作，已提交的后台任务继续执行。")
                }
                if let path = model.lastReport {
                    Button("最近报告", systemImage: "doc.text") { NSWorkspace.shared.open(URL(fileURLWithPath: path)) }
                }
                Button("停止电脑操作", systemImage: "stop.circle", role: .destructive) {
                    control("stopActions", id: "")
                }.buttonStyle(.glass)
                Button("任务与资料", systemImage: "square.and.pencil") { model.panel = .task }
                    .buttonStyle(.glassProminent).disabled(!model.connected).help("任务与资料 ⌘N")
            }.labelStyle(.titleAndIcon)
            if model.tasks.isEmpty {
                ContentUnavailableView {
                    Label("还没有任务", systemImage: "checklist")
                } description: {
                    Text("可以通过「任务与资料」或已授权的手机语音下达任务。")
                }.frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                HStack(spacing: 22) {
                    Text("正在执行 \(model.overview["active"] as? Int ?? 0)")
                    Text("排队 \(model.overview["queued"] as? Int ?? 0)")
                    Text("待补充 \(model.overview["needs_input"] as? Int ?? 0)")
                    Text("已暂停 \(model.overview["paused"] as? Int ?? 0)")
                    Text("全部 \(model.tasks.count)")
                }.monospacedDigit().foregroundStyle(.secondary)
                HStack(alignment: .top, spacing: 0) {
                    List(selection: $selected) {
                        ForEach(model.tasks, id: \.taskID) { item in
                            let state = item.text("status")
                            VStack(alignment: .leading, spacing: 6) {
                                Text(item.text("request", "任务记录")).lineLimit(2).fontWeight(.medium)
                                Text((Workbench.taskLabels[state] ?? state) + " · " + item.modelLabel)
                                    .font(.caption).foregroundStyle(.secondary)
                                let step = item.text("activity", item.text("message"))
                                if state == "running" && !step.isEmpty {
                                    Text(step).font(.caption).lineLimit(1)
                                }
                            }.padding(.vertical, 6).tag(item.taskID)
                        }
                    }.listStyle(.inset).frame(width: 269)
                    Divider()
                    if let record {
                        detail(record).frame(minWidth: 420, maxWidth: .infinity, alignment: .leading).padding(.leading, 14)
                    } else {
                        ContentUnavailableView("选择任务以查看进度", systemImage: "sidebar.left")
                    }
                }.frame(maxHeight: .infinity, alignment: .top).padding(14).surface()
            }
        }.padding(22)
        .onChange(of: model.tasks.map(\.taskID), initial: true) {
            if record == nil { selected = model.tasks.first?.taskID }
        }
        .sheet(isPresented: $extra) {
            if let record { Supplement(record: record) }
        }
    }

    /// 显示轻量检查点和当前可执行的受控操作。
    func detail(_ item: Fields) -> some View {
        let budget = item.object("budget")
        let status = item.text("status")
        let activity = status == "running" ? item.text("activity") : ""
        let resumable = ["paused","needs_input","failed"].contains(status)
        let active = ["running","queued","publishing"].contains(status)
        return ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text(item.text("request")).font(.title2.bold()).textSelection(.enabled)
                Text("Qwen · " + item.modelLabel + "    " + (Workbench.taskLabels[status] ?? status))
                    .font(.headline).foregroundStyle(.indigo)
                if !activity.isEmpty {
                    Text(activity).fontWeight(.medium)
                }
                HStack(spacing: 20) {
                    Text("阶段 \(item["stage"] as? Int ?? 0)")
                    Text("工具调用 \(budget["used_calls"] as? Int ?? 0)/\(budget["calls"] as? Int ?? 0)")
                    Text("执行 \(Int(budget["used_seconds"] as? Double ?? 0)) 秒")
                }.monospacedDigit().foregroundStyle(.secondary)
                if activity.isEmpty && !item.text("message").isEmpty && item.text("message") != item.text("answer") {
                    Text(item.text("message")).textSelection(.enabled)
                }
                if let request = item["action_request"] as? Fields {
                    Text(request.text("detail")).textSelection(.enabled)
                    Button("核对并确认操作") { approve(request, id: item.taskID) }.buttonStyle(.glassProminent)
                }
                if !item.text("answer").isEmpty {
                    Text(item.text("report").isEmpty ? "任务反馈" : "任务结果").font(.headline)
                    Text(item.text("answer")).lineSpacing(4).textSelection(.enabled)
                }
                if !item.text("report").isEmpty {
                    ReportLinks(path: item.text("report"))
                    if ["completed","partial"].contains(status) && item.flag("can_export_word") {
                        Button("另存 Word…") { model.send("docs", ["id":item.taskID]) }
                    }
                }
                HStack {
                    if active {
                        Button("暂停") { control("pause", id: item.taskID) }
                        Button("取消任务…", role: .destructive) {
                            let title = String(item.text("request").prefix(80))
                            if confirm("取消这项任务？", title + "\n\n取消后无法继续，已执行的操作不会撤回。", "取消任务",
                                       dismissTitle: "保留任务") {
                                control("cancel", id: item.taskID)
                            }
                        }
                    }
                    if status == "queued" { Button("移到队首") { control("prioritize", id: item.taskID) } }
                    if resumable {
                        Button("继续") { control("resume", id: item.taskID) }.buttonStyle(.glassProminent)
                        Button("补充资料") { extra = true }
                        Button("增加 30 分钟 / 120 次") {
                            if confirm("延长任务预算？", "继续执行可能增加模型用量。", "延长并继续") { control("extend", id: item.taskID) }
                        }
                    }
                }
                if let plan = item["plan"] as? [String], !plan.isEmpty {
                    Divider()
                    Text("执行计划").font(.headline)
                    ForEach(Array(plan.enumerated()), id: \.offset) { index, step in
                        Text("\(index + 1). \(step)")
                    }
                }
                Divider()
                Button("删除记录", role: .destructive) {
                    if confirm("删除这个任务的恢复记录？", "已交付的文件仍保留在结果目录。", "删除") { control("delete", id: item.taskID) }
                }.disabled(active || ["pausing", "cancelling"].contains(status))
                Text(item.taskID).font(.caption.monospaced()).foregroundStyle(.secondary).textSelection(.enabled)
            }.frame(maxWidth: .infinity, alignment: .leading).padding(10)
        }
    }

    /// 始终按稳定任务编号操作，避免列表重排改动目标。
    func control(_ action: String, id: String) {
        model.send("control", ["id":id, "action":action])
    }

    /// 截图含定位标记时，必须加载原预览并显示准确目标后才能授权。
    func approve(_ request: Fields, id: String) {
        var imageView: NSImageView?
        if let preview = request["preview"] as? Fields {
            guard let image = NSImage(contentsOfFile: preview.text("path")),
                  let x = preview["x"] as? Double, let y = preview["y"] as? Double else {
                showError("截图预览已缺失，请重新定位"); return
            }
            let marked = NSImage(size: image.size, flipped: false) { rect in
                image.draw(in: rect)
                NSColor.systemRed.setStroke()
                let path = NSBezierPath(ovalIn: NSRect(x: x-12, y: rect.height-y-12, width: 24, height: 24))
                path.lineWidth = 3
                path.stroke()
                return true
            }
            let scale = min(1, 650 / image.size.width, 410 / image.size.height)
            let view = NSImageView(frame: NSRect(x: 0, y: 0, width: image.size.width * scale, height: image.size.height * scale))
            view.imageScaling = .scaleProportionallyDown
            view.image = marked
            imageView = view
        }
        if confirm("确认这次具体操作？", request.text("detail"), "确认操作", accessory: imageView) {
            model.send("control", ["id":id, "action":"approve", "digest":request.text("digest")])
        }
    }
}

extension Dictionary where Key == String, Value == Any {
    var taskID: String { text("task_id") }
    @MainActor var modelLabel: String {
        let index = Workbench.models.firstIndex(of: text("brain_model")) ?? 0
        return Workbench.names[index]
    }
    var recordID: String { text("id") }
}

struct Supplement: View {
    @EnvironmentObject var model: Workbench
    @Environment(\.dismiss) private var dismiss
    let record: Fields
    @ViewState private var note = ""
    @ViewState private var files: [String] = []
    @ViewState private var refresh = false
    @ViewState private var reviewed = false
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("补充资料 · " + record.modelLabel).font(.title2.bold())
            TextEditor(text: $note).frame(height: 105)
            if Workbench.localModels.contains(record.text("brain_model", Workbench.models[0])) {
                Button("选择补充文件…") { files = choose("选择补充文件", multiple: true).map(\.path) }
                Text(files.joined(separator: "\n")).font(.caption)
                Toggle("确认使用更改后的文件，重新计算受影响的结果", isOn: $refresh)
                Toggle("已在上方写明上次未确认操作的实际核对结果", isOn: $reviewed)
            } else { Text("补充文字将交给原百炼模型。").foregroundStyle(.secondary) }
            HStack {
                Spacer()
                Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("补充并继续") {
                    model.send("control", ["id":record.taskID, "action":"supplement", "note":note,
                                           "files":files, "refresh":refresh, "reviewed":reviewed])
                    dismiss()
                }.buttonStyle(.glassProminent)
            }
        }.frame(width: 520).padding(24)
    }
}

struct Memories: View {
    @EnvironmentObject var model: Workbench
    @ViewState private var selected: String?
    @ViewState private var editing: Fields = [:]
    @ViewState private var content = ""
    var facts: [Fields] { model.memory.items("facts") + model.memory.items("candidate_facts") }
    var pending: [Fields] { model.memory.items("pending_items") }
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 20) {
                Toggle("自动记忆", isOn: Binding(get: { model.memory.flag("automatic") },
                                              set: { send("settings", ["automatic":$0]) }))
                Toggle("本次对话不记忆", isOn: Binding(get: { model.memory.flag("paused") },
                                                   set: { send("pause", ["value":$0]) }))
                Spacer()
                Button("重建索引") { send("rebuild_index") }
                Button("清空全部", role: .destructive) {
                    if confirm("清空长期记忆和待整理内容？", "任务原文件和外部导出将保留。", "清空") { send("delete") }
                }
            }.toggleStyle(.switch).disabled(!model.memory.flag("ready"))
            if !model.memory.flag("ready") {
                ContentUnavailableView(model.memory.text("error", "正在读取本机记忆…"), systemImage: "brain.head.profile")
            } else {
                HStack(alignment: .top, spacing: 0) {
                    List(selection: $selected) {
                        Section("本机记忆 · \(facts.count)") {
                            ForEach(facts, id: \.recordID) { fact in
                                VStack(alignment: .leading) {
                                    if fact.text("status") == "candidate" { Text("待核对").font(.caption).foregroundStyle(.orange) }
                                    Text(fact.text("content")).lineLimit(3)
                                }.padding(.vertical, 5).tag(fact.recordID)
                            }
                        }
                    }.frame(width: 269)
                    Divider()
                    if let id = selected, !editing.isEmpty {
                        VStack(alignment: .leading, spacing: 14) {
                            Text("记忆来源").font(.headline)
                            Text(editing.text("source_kind") + "   " + editing.text("updated_at")).foregroundStyle(.secondary)
                            Text(editing.text("evidence")).lineLimit(6).textSelection(.enabled)
                            TextEditor(text: $content).frame(minHeight: 88).padding(8).border(.quaternary)
                            HStack {
                                Button("保存更正") {
                                    send("edit", ["id":id, "revision":editing["revision"] as? Int ?? -1, "content":content])
                                }.buttonStyle(.glassProminent)
                                Button("删除这条记忆", role: .destructive) {
                                    if confirm("删除选中记忆？", editing.text("content"), "删除") { send("delete", ["ids":[id]]) }
                                }
                            }
                        }.padding(16).frame(minWidth: 320, maxWidth: .infinity, alignment: .topLeading)
                    } else {
                        ContentUnavailableView("选择记忆查看来源", systemImage: "lock.shield", description: Text("记忆保存在本机。"))
                            .frame(maxWidth: .infinity, maxHeight: .infinity)
                    }
                }.frame(maxHeight: .infinity, alignment: .top).padding(10).surface()
                if !pending.isEmpty {
                    Text("待整理 · \(pending.count)").font(.headline)
                    List(pending, id: \.recordID) { item in
                        HStack {
                            Text(item.text("text")).lineLimit(2)
                            Spacer()
                            Button("重试") { send("resolve_pending", ["id":item.recordID, "retry":true]) }
                            Button("丢弃") {
                                if confirm("丢弃待整理内容？", item.text("text"), "丢弃") {
                                    send("resolve_pending", ["id":item.recordID, "retry":false])
                                }
                            }
                        }
                    }.frame(height: 108)
                }
            }
        }.padding(22)
        .onChange(of: selected) { loadSelection() }
        .onChange(of: model.memory["revision"] as? Int) {
            if !facts.contains(where: { $0.recordID == selected }) { selected = nil }
            if content == editing.text("content") || facts.first(where: { $0.recordID == selected })?.text("content") == content {
                loadSelection()
            }
        }
    }

    /// 保存开始编辑时的版本，后台变更不能静默覆盖未提交的更正。
    func loadSelection() {
        editing = facts.first(where: { $0.recordID == selected }) ?? [:]
        content = editing.text("content")
    }

    /// 仅提交当前操作的字段，写入交给原有记忆服务。
    func send(_ op: String, _ fields: Fields = [:]) { model.send("memory", ["op":op, "values":fields]) }
}
