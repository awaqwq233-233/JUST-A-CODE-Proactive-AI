"""工作台的进度来自受理任务的真实检查点。使用临时任务库和离屏窗口，不启动模型、网络和设备。"""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from threading import Event

import pytest

from test_macos_workbench import host
from test_phone_jobs import lab

from src.brain.agent import phone_jobs
from src.brain.agent.durable import DurableTools
from src.brain.agent.task_manager import TaskManager
from src.brain.agent.task_store import TaskStore
from src.omni.workbench_state import task_snapshot
from src.tools.phone_status import Reading
from src.tools.phone_weather import WeatherReply


@pytest.fixture
def manager(tmp_path):
    """保留真实的提交与快照接口，只关闭任务调度线程。"""
    service = TaskManager(store=TaskStore(tmp_path / "tasks"), runner=object())
    service.start = lambda: None
    service.ready.set()
    ident = service.submit("上网搜索地方交通的公开资料，做成一份演示文稿")
    service.active = ident
    service.records[ident].update(status="running", stage=2)
    return service


def simulate_tool(record, name="web_search", state="started"):
    """模拟当前阶段在途调用、刚返回或失败的最小检查点，私有字段不应透传。"""
    entry = dict(task_id=record["task_id"], name=name, stage=record["stage"], status=state,
                 arguments={"query": "模拟私密参数"}, output="模拟私密回执")
    record["checkpoint"] = {"trace": [entry]}
    record["pending"] = {"name": name, "arguments": entry["arguments"]} if state == "started" else None
    return entry


def test_activity_tracks_actual_tool_saves_without_copying_private_content(manager, monkeypatch):
    """真实 DurableTools.save 写入后，从管理器读到当前操作；下一次保存后原快照保持独立。"""
    record = manager.records[manager.active]
    tools = DurableTools(record, manager.store, None)
    ready, release = Event(), Event()

    def synthetic_reply(name, arguments):
        """停在已登记的在途意图与模拟回执之间，绝不访问实际网站。"""
        ready.set()
        assert release.wait(5)
        return {"test": "模拟私密回执"}

    monkeypatch.setattr(tools, "_execute", synthetic_reply)
    with ThreadPoolExecutor(1) as executor:
        future = executor.submit(tools.execute, "web_search", {"query": "模拟私密参数"})
        try:
            assert ready.wait(3)
            saved = manager.store.load(manager.active)
            assert saved["checkpoint"]["trace"][-1]["status"] == "started"
            assert saved["pending"]["name"] == "web_search"
            current = task_snapshot(manager)
            assert current[0]["activity"] == "正在检索公开资料"
        finally:
            release.set()
        future.result(timeout=3)
    assert manager.store.load(manager.active)["pending"] is None
    latest = task_snapshot(manager)
    assert latest[0]["activity"] == "上一步 · 检索公开资料"
    assert current[0]["activity"] == "正在检索公开资料"
    assert "activity" not in record and "activity" not in manager.store.load(manager.active)
    assert "模拟私密" not in json.dumps([current, latest], ensure_ascii=False)


@pytest.mark.parametrize("question, expected", [
    ("南京明天下午会下雨吗", "短查询 · 天气预报"),
    ("查询电脑状态并生成报告", "短查询 · 本机状态"),
])
def test_short_query_shows_assigned_category_before_receipt(lab, monkeypatch, question, expected):
    """手机专用查询的真实调度先于回执。只有专用队列领取后显示类别，绝不伪造读数或工具记录。"""
    entered, release = Event(), Event()

    def lookup(*args, **kwargs):
        """暂停到界面完成取样，再返回离线合成内容。"""
        entered.set()
        assert release.wait(5)
        if "天气" in expected:
            return WeatherReply("南京明天下午有雨。")
        return Reading("电量百分之八十。", "电池电量：80%", "completed")

    monkeypatch.setattr(phone_jobs, "forecast", lookup)
    monkeypatch.setattr(phone_jobs, "read_status", lookup)
    try:
        assert lab.issue(question).status == "queued"
        assert entered.wait(3)
        manager = lab.manager
        # 调度器的另一条队列可能正短暂持锁。测试线程等本次快照，界面仍按非阻塞协议留到下一帧。
        current = manager.list()[0]
        assert current["task_id"] == manager.read_active
        assert manager.records[manager.read_active]["checkpoint"]["trace"] == []
        assert current["activity"] == expected and current["budget"]["used_calls"] == 0
    finally:
        release.set()
    lab.wait()
    assert "activity" not in lab.manager.list()[0]
    assert not lab.invocations and not lab.queries


@pytest.mark.parametrize("status", ["queued", "paused", "pausing", "publishing", "cancelling", "cancelled",
                                    "completed", "partial", "needs_input", "failed", "deferred", "corrupt"])
def test_only_current_work_can_display_activity(manager, status):
    """排队、等待确认、保存和结束时不得仍显示在检索。"""
    record = manager.records[manager.active]
    simulate_tool(record)
    record.update(status=status, message="状态说明", answer="结果摘要")
    row = task_snapshot(manager)[0]
    assert "activity" not in row and row["message"] == "状态说明" and row["answer"] == "结果摘要"


@pytest.mark.parametrize("case", ["not_owned", "prior_stage", "different_task", "pending_mismatch",
                                  "missing_pending", "control", "unknown", "approval", "invalid", "no_trace"])
def test_invalid_or_outdated_progress_is_not_rendered(manager, case):
    """拒绝上一阶段、其它任务、混合过渡状态或语料注入的动态名称。"""
    record = manager.records[manager.active]
    entry = simulate_tool(record)
    if case == "not_owned":
        manager.active = None
    elif case == "prior_stage":
        entry["stage"] -= 1
    elif case == "different_task":
        entry["task_id"] = "unrelated"
    elif case == "pending_mismatch":
        record["pending"]["name"] = "read_web_page"
    elif case == "missing_pending":
        record["pending"] = None
    elif case == "control":
        record["control"] = "pause"
    elif case == "unknown":
        entry["name"] = record["pending"]["name"] = "模拟私密工具名"
    elif case == "approval":
        entry["status"] = "awaiting_approval"
    elif case == "invalid":
        entry["name"] = ["web_search"]
    else:
        record["checkpoint"] = None
    row = task_snapshot(manager)[0]
    assert "activity" not in row and "模拟私密" not in json.dumps(row, ensure_ascii=False)


def test_failed_step_is_not_reported_as_a_success(manager):
    """只说上一步失败，不猜测是否已经换来源、完成重试或完成整项工作。"""
    simulate_tool(manager.records[manager.active], "read_web_page", "failed")
    assert task_snapshot(manager)[0]["activity"] == "上一步未成功 · 读取网页正文"


def test_new_stage_before_first_call_cannot_reuse_queue_message_or_old_step(manager):
    """前一阶段的等待说明和工具都不能代表当前进度。完整的恢复记录保持原样。"""
    record = manager.records[manager.active]
    simulate_tool(record, "write_presentation", "completed")
    record.update(stage=3, message="等待当前单步任务释放模型")
    row = task_snapshot(manager)[0]
    assert "activity" not in row and not row.get("message")
    assert record["message"] and record["checkpoint"]["trace"][0]["stage"] == 2


def test_short_read_hints_cannot_come_from_request_text_or_regular_worker(manager):
    """同为公开检索，只有调度器实际领到的首阶段专用查询可使用短查询标识。"""
    record = manager.records[manager.active]
    record.update(stage=1, checkpoint={"trace": []}, request="上网查天气与旅游信息",
                  source={"kind": "phone_voice", "session": "test", "job": "web", "lookup": True})
    assert "activity" not in task_snapshot(manager)[0]
    manager.read_active, manager.active = manager.active, None
    record["control"] = "cancel"
    assert "activity" not in task_snapshot(manager)[0]
    record.update(stage=2, control=None)
    assert "activity" not in task_snapshot(manager)[0]


@pytest.mark.parametrize("status, report, files, visible", [
    ("completed", "report.txt", {"模拟私密.docx": "摘要"}, True),
    ("partial", "report.txt", {"模拟私密.docx": "摘要", "表格.xlsx": "摘要"}, True),
    ("completed", "report.txt", {"清单.xlsx": "摘要", "演示.pptx": "摘要"}, False),
    ("publishing", "report.txt", {"模拟私密.docx": "摘要"}, False),
    ("failed", "report.txt", {"模拟私密.docx": "摘要"}, False),
    ("completed", "", {"模拟私密.docx": "摘要"}, False),
    ("completed", "report.txt", {"../模拟私密.docx": "摘要"}, False),
    ("completed", "report.txt", {"..\\模拟私密.docx": "摘要"}, False),
    ("completed", "report.txt", None, False),
])
def test_word_action_follows_published_files_only(manager, status, report, files, visible):
    """交付清单只贡献一个布尔值。不把草稿、其它文件或未完成的记录视为 Word 成果。"""
    record = manager.records[manager.active]
    record.update(status=status, report=report, publication={"files": files}, artifacts=["模拟私密.docx"])
    row = task_snapshot(manager)[0]
    assert row.get("can_export_word", False) is visible
    assert "模拟私密" not in str(row) and "publication" not in row


def test_native_export_rechecks_contents_after_the_action_appears(manager, tmp_path):
    """菜单资格只取自清单。用户选择另存后，发布目录内被替换的内容仍须拒绝。"""
    from src.omni.mac_host import checked_docs

    output = tmp_path / "草案.docx"
    output.write_bytes(b"synthetic-office-result")
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    record = manager.records[manager.active]
    record.update(status="completed", report=str(tmp_path / "report.txt"),
                  publication={"files": {output.name: digest}})
    manager.store.save(record)
    assert task_snapshot(manager)[0]["can_export_word"] is True
    assert checked_docs(manager, manager.active) == [output.name]
    output.write_bytes(b"changed-after-publication")
    with pytest.raises(ValueError, match="已交付版本不符"):
        checked_docs(manager, manager.active, output.name)


def test_swift_host_emits_changed_activity_only_on_task_page(manager, host):
    """不改变任务标识、预算、阶段或更新时间，纯步骤切换也须能到达原生任务列表。"""
    native, events = host
    native.runtime.tasks = manager
    record = manager.records[manager.active]
    try:
        native.command({"cmd": "page", "page": "tasks"})
        for name, expected in (("web_search", "正在检索公开资料"), ("write_presentation", "正在制作演示文稿草稿")):
            events.clear()
            simulate_tool(record, name)
            native.tick = 4
            native.update()
            assert [data[0]["activity"] for kind, data in events if kind == "tasks"] == [expected]
            assert "模拟私密" not in str(events)
        native.command({"cmd": "page", "page": "home"})
        events.clear()
        simulate_tool(record, "read_web_page")
        native.tick = 4
        native.update()
        assert not any(kind == "tasks" for kind, _ in events)
    finally:
        native.runtime.tasks = None


def test_offscreen_task_selection_and_progress_change(manager, monkeypatch):
    """列表同时展示两项活动。切换工具和排序不切换选中任务，完成后只读实际结果。"""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from src.omni.task_window import TaskCenter

    app = QApplication.instance() or QApplication([])
    if app.platformName() != "offscreen":
        pytest.skip("仅在 Qt 离屏平台构造窗口")
    current = manager.records[manager.active]
    current["message"] = "旧阶段等待中"
    simulate_tool(current)
    second = manager.submit("查天气", source=dict(kind="phone_voice", session="test", job="web", lookup=True))
    manager.read_active = second
    other = manager.records[second]
    other.update(stage=1, status="running", checkpoint={"trace": []})
    dialog = TaskCenter(manager)
    try:
        dialog.show()
        app.processEvents()
        assert dialog.activity.isVisible() and dialog.activity.text() == "正在检索公开资料"
        assert "旧阶段" not in dialog.detail.toPlainText()
        assert "正在检索公开资料" in dialog.items.topLevelItem(0).text(0)
        assert "短查询 · 天气预报" in dialog.items.topLevelItem(1).text(0)
        simulate_tool(current, "write_presentation")
        dialog.refresh()
        assert dialog.activity.text() == "正在制作演示文稿草稿"
        current.update(status="completed", answer="演示文稿校验通过。", message="", report="report.txt",
                       publication={"files": {"演示.pptx": "摘要"}})
        manager.active = None
        dialog.refresh()
        assert not dialog.activity.isVisible() and not dialog.activity.text()
        assert dialog.selected() == current["task_id"] and "校验通过" in dialog.detail.toPlainText()
        assert not dialog.actions["export"].isVisible()
        current["publication"]["files"]["附件.docx"] = "摘要"
        dialog.refresh()
        assert dialog.actions["export"].isVisible() and dialog.actions["export"].isEnabled()
    finally:
        dialog.close()
