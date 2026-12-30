"""Qt 工作台的离屏交付和授权。只用内存任务、模拟回执与合成视频，不读取个人配置。"""

from copy import deepcopy
import threading
from types import SimpleNamespace

import pytest

from test_gateway_gui_restart import wait_gui, window
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel

import gui
from src.brain.model_config import MODEL, SMALL_MODEL


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    """在创建任何窗口之前替换设备和配置入口。"""
    monkeypatch.setattr(gui, "load_profile", lambda: {})
    monkeypatch.setattr(gui.MainWindow, "_refresh_devices", lambda self: pytest.fail("不能采集设备"))
    monkeypatch.setattr(gui.BailianConfig, "load", lambda: pytest.fail("不能读取真实密钥"))


@pytest.fixture
def center(window):
    """后台任务在内存中更新。主窗关闭后仍不启动任何真实调度器。"""
    records = [dict(task_id="active", status="running", request="汇总合成数据", stage=2, activity="正在读取资料")]
    controls = []
    manager = SimpleNamespace(ready=threading.Event(), error="", thread=None,
                              overview=lambda: dict(active=1, request="汇总合成数据"),
                              list=lambda *, blocking: deepcopy(records) if not blocking else None,
                              control=lambda key, action: controls.append((key, action)))
    manager.ready.set()
    window.runtime.tasks = manager
    window.runtime.task_overview = manager.overview
    window.show()
    window.task_center_btn.click()
    wait_gui(lambda: window._task_window is not None and window._task_window.isVisible())
    return SimpleNamespace(records=records, controls=controls, panel=window._task_window, manager=manager)


def _draft(dialog):
    """只选择演示路径，不访问文件系统。"""
    dialog.task.setPlainText("生成合成表格的摘要")
    dialog.pasted.setPlainText("虚构样本，请在确认前保留。")
    dialog.files = ["/演示/待处理表.csv"]
    dialog.directories = ["/演示/本周"]
    dialog.action_scope = {"workspace": "/演示/工作区"}
    dialog.show_sources()
    return gui.QDialog.Accepted


def _hold(window, monkeypatch):
    """返回可在测试中独立触发的真实异步回调，投递成功不等于受理。"""
    held = []

    def enqueue(text, inputs, *, expected_model, on_receipt):
        """模拟记忆与调度器之间的排队。"""
        held.append((on_receipt, text, deepcopy(inputs), expected_model, threading.current_thread()))
        return True

    monkeypatch.setattr(window.runtime, "submit_task", enqueue, raising=False)
    monkeypatch.setattr(gui.AssistantDialog, "exec", _draft)
    window._task_window.compose.click()
    wait_gui(lambda: bool(held))
    return held


def test_pending_submission_does_not_block_controls_and_survives_reopening(window, center, monkeypatch):
    """慢响应时不允许重复提交，暂停、关闭、重开和接收成功回执都正常。"""
    panel = center.panel
    held = _hold(window, monkeypatch)
    callback, text, selected, model, creator = held[0]
    assert creator is not threading.main_thread() and model == MODEL and selected["files"]
    assert not panel.compose.isEnabled() and "正在确认" in panel.submission.text()
    panel.compose.click()
    window._assistant_dialog()
    assert len(held) == 1 and text not in window.console.toPlainText()
    panel.actions["pause"].click()
    wait_gui(lambda: not panel.pending)
    assert center.controls == [("active", "pause")]
    panel.close()
    window.task_center_btn.click()
    restored = window._task_window
    assert restored is not panel and not restored.compose.isEnabled() and "正在确认" in restored.submission.text()
    threading.Thread(target=callback, args=(None,), daemon=True).start()
    wait_gui(lambda: restored.compose.isEnabled())
    assert "已受理" in restored.submission.text() and not window._drafts
    callback("迟到的重复回执")
    QTest.qWait(20)
    assert "已受理" in restored.submission.text() and not window._drafts
    window._feedback_timer.start(1)
    wait_gui(lambda: restored.submission.isHidden())
    assert not window._submission_note and restored.compose.isEnabled()


def test_memory_queue_acceptance_can_still_end_in_private_refusal(window, center, monkeypatch):
    """实际提交代码入队后仍可能被拒绝。窗口已关闭时，主对话和通知均不带资料细节。"""
    from src.omni.desktop_runtime import DesktopRuntime

    callbacks = []
    runtime = window.runtime
    runtime.application_closing = threading.Event()
    runtime.submit_task = DesktopRuntime.submit_task.__get__(runtime)
    runtime._submit_selected = DesktopRuntime._submit_selected.__get__(runtime)
    runtime.start_memory = lambda: SimpleNamespace(offer=lambda text, flags, done: callbacks.append(done))
    detail = "/演示/待处理表.csv"

    def refuse(text, inputs, source):
        """模拟真实记忆队列完成后，后台任务管理器拒绝这次文件授权。"""
        assert inputs["files"] == [detail] and source["brain_model"] == MODEL
        raise ValueError("缺少资料权限 " + detail)

    runtime.start_tasks = lambda: SimpleNamespace(submit=refuse)
    monkeypatch.setattr(gui.AssistantDialog, "exec", _draft)
    center.panel.compose.click()
    wait_gui(lambda: bool(callbacks))
    assert window._submission and not center.panel.compose.isEnabled()
    center.panel.close()
    threading.Thread(target=callbacks[0], args=({},), daemon=True).start()
    wait_gui(lambda: window._submission is None)
    assert "后台任务" in window.notice.text() and detail not in window.notice.text()
    assert detail not in window.console.toPlainText()
    window.task_center_btn.click()
    assert detail in window._task_window.submission.text()
    assert not window._feedback_timer.isActive() and MODEL in window._drafts


@pytest.mark.parametrize("failure", ["exception", "callback", "refused"])
def test_rejected_in_task_page_restores_only_the_correct_model(window, center, monkeypatch, failure):
    """真正拒绝后，保留正文、粘贴、文件、目录和本次范围。换模型不能复用。"""
    captured = []

    def decline(text, inputs, *, expected_model, on_receipt):
        """模拟投递异常、异步拒绝和队列不接受三种真实边界。"""
        captured.append((text, deepcopy(inputs)))
        if failure == "exception":
            raise ValueError("队列已满")
        if failure == "callback":
            on_receipt("<b>队列已满</b>")
            return True
        return False

    monkeypatch.setattr(window.runtime, "submit_task", decline, raising=False)
    monkeypatch.setattr(gui.AssistantDialog, "exec", _draft)
    center.panel.compose.click()
    wait_gui(lambda: "未受理" in center.panel.submission.text())
    assert center.panel.submission.isVisible() and center.panel.submission.textFormat() == Qt.PlainText
    assert "草稿" in center.panel.submission.text() and center.panel.compose.isEnabled()
    assert "已受理" not in center.panel.submission.text()
    opened = []

    def inspect(dialog):
        """读取草稿，不触发新提交。"""
        opened.append((dialog.task.toPlainText(), dialog.inputs()))
        return gui.QDialog.Rejected

    monkeypatch.setattr(gui.AssistantDialog, "exec", inspect)
    window.brain_switch.setValue(window.brain_switch.keys.index(SMALL_MODEL))
    center.panel.compose.click()
    assert opened == [("", {"files": [], "directories": [], "text": ""})]
    window.brain_switch.setValue(window.brain_switch.keys.index(MODEL))
    center.panel.compose.click()
    assert opened[-1] == captured[0] and len(captured) == 1


def test_unknown_receipt_cannot_complete_a_later_task(window, center, monkeypatch):
    """只在用户结束等待后解锁，迟到的旧回执不能清空新草稿或关闭新反馈。"""
    panel = center.panel
    held = _hold(window, monkeypatch)
    window._submission_delayed()
    assert panel.end_wait.isVisible() and not panel.compose.isEnabled() and len(held) == 1
    panel.end_wait.click()
    assert panel.compose.isEnabled() and "核对" in panel.submission.text()
    panel.compose.click()
    wait_gui(lambda: len(held) == 2)
    held[0][0](None)
    QTest.qWait(25)
    assert not panel.compose.isEnabled() and "正在确认" in panel.submission.text() and MODEL in window._drafts
    held[1][0]("等待资料补充")
    wait_gui(lambda: panel.compose.isEnabled())
    assert "等待资料补充" in panel.submission.text()


def test_long_rejection_preserves_small_window_and_text(window, center, monkeypatch):
    """长路径拒绝原因自然折行，不扩大任务页或挤掉恢复指引。"""
    panel = center.panel
    panel.resize(680, 430)
    held = _hold(window, monkeypatch)
    reason = "file" * 40
    held[0][0](reason)
    wait_gui(lambda: panel.compose.isEnabled())
    assert panel.width() == 680 and reason in panel.submission.text().replace("\u200b", "")
    assert "可修改草稿" in panel.submission.text()


def test_task_list_keeps_visible_selection_without_stealing_manual_scroll(window, center):
    """原本可见的任务完成后跟随到历史区，手动翻页的用户仍停留在阅读位置。"""
    center.records.extend(dict(task_id=f"old-{n}", request=f"待补充 {n}", status="needs_input") for n in range(26))
    panel = center.panel
    panel.resize(690, 430)
    panel.refresh()
    QTest.qWait(25)
    items = panel.items
    assert items.currentItem().data(0, Qt.UserRole) == "active"
    center.records[0].update(status="completed", answer="有两项。")
    panel.refresh()
    QTest.qWait(25)
    assert panel.selected() == "active" and "有两项" in panel.detail.toPlainText()
    assert items.viewport().rect().intersects(items.visualItemRect(items.currentItem()))
    items.verticalScrollBar().setValue(0)
    center.records[1]["message"] = "另一个任务有进度"
    panel.refresh()
    QTest.qWait(25)
    assert items.verticalScrollBar().value() == 0 and panel.selected() == "active"


def test_speech_status_needs_an_actual_event_for_the_selected_task(window, center):
    """任务结果已展示不能推断听感；与编号相符的播报回执才显示，重排后不得串任务。"""
    panel = center.panel
    center.records[0].update(status="completed", notification="shown", answer="结果正文")
    center.records.append(dict(task_id="other", request="另外的结果", status="completed"))
    panel.refresh()
    window._append_task("completed", dict(managed=True, task_id="active"))
    assert panel.activity.isHidden()
    window._append_task("speech_completed", {"id": "other"})
    assert panel.activity.isHidden()
    window._append_task("speech_queued", {"id": "active"})
    assert "等待播报" in panel.activity.text()
    window._append_task("speech_completed", {"id": "active"})
    assert "音频已接收" in panel.activity.text() and "播完" not in panel.activity.text()
    panel.items.setCurrentItem(panel.items.topLevelItem(1))
    assert panel.activity.isHidden()
    window._append_task("speech_failed", {"id": "active", "code": "speech_timeout"})
    panel.close()
    window.task_center_btn.click()
    panel = window._task_window
    assert "等待播报超时" in panel.activity.text() and "结果正文" in panel.detail.toPlainText()
    assert "结果正文" not in window.console.toPlainText()
    window._append_task("deleted", dict(managed=True, task_id="active"))
    assert not window._task_speech and panel.activity.isHidden()


@pytest.mark.parametrize("options", [False, True])
def test_small_window_logs_never_cover_the_mobile_frame_or_meter(window, options):
    """最窄支持窗口中同时展开日志和设置，4:3 取景下沿与麦克风保持分离。"""
    window.resize(1100, 700)
    window.source_combo.setCurrentIndex(1)
    window.show()
    window.tests_btn.click()
    window.settings_btn.setChecked(options)
    window.diagnostics_btn.click()
    wait_gui(lambda: window.log_drawer.height() >= 138)
    QTest.qWait(50)
    frame = window.video_label
    bottom = frame.mapTo(window, QPoint(0, frame.height())).y()
    assert bottom < window.mic_level_label.mapTo(window, QPoint()).y()
    assert bottom < window.mic_bar.mapTo(window, QPoint()).y()
    assert abs(frame.width()/frame.height()-4/3) < .01


def test_material_paths_scroll_and_empty_staging_revokes_access(window, center, monkeypatch):
    """长路径可逐项核对，撤销时清除待用资料并显示真实回执。"""
    window.source_combo.setCurrentIndex(1)
    window.phone_tools_chk.setChecked(True)
    paths = [f"/演示资料/第{i}组/" + "文件夹/"*12 + "示例.txt" for i in range(14)]
    dialog = gui.AssistantDialog()
    dialog.show()
    dialog.files = paths
    dialog.show_sources()
    QTest.qWait(35)
    assert dialog.paths.isReadOnly() and dialog.paths.toPlainText().splitlines() == paths
    assert dialog.paths.verticalScrollBar().maximum() > 0 and dialog.width() == 620
    assert "留给" in dialog.submit.text()
    dialog.clear_inputs()
    assert dialog.paths.isHidden() and "清空" in dialog.submit.text()
    dialog.close()
    window.runtime.task_inputs = {"text": "虚构的待用资料"}
    monkeypatch.setattr(gui.AssistantDialog, "exec", lambda _: gui.QDialog.Accepted)
    center.panel.compose.click()
    assert window.runtime.task_inputs == {} and "已清空" in center.panel.submission.text()


def test_unselected_materials_never_silently_expand_the_authorized_set(window, monkeypatch):
    """文件和目录超限均说明原因，最终可核对的清单与实际授权完全一致。"""
    dialog = gui.AssistantDialog(window)
    paths = [f"/演示/第{i}份.txt" for i in range(41)]
    monkeypatch.setattr(gui.QFileDialog, "getOpenFileNames", lambda *args: (paths, ""))
    dialog.choose_files()
    assert "超出" in dialog.sources.text() and dialog.inputs()["files"] == paths[:40]
    dialog.directories = [f"/演示/目录{i}" for i in range(4)]
    monkeypatch.setattr(gui.QFileDialog, "getExistingDirectory", lambda *args: "/演示/额外目录")
    dialog.choose_directory()
    assert "超出" in dialog.sources.text() and len(dialog.inputs()["directories"]) == 4
    assert dialog.paths.toPlainText().splitlines() == paths[:40] + dialog.directories
    dialog.close()


def test_unavailable_manager_and_missing_permission_have_recovery_paths(window, center):
    """启动未完成不误称出错，实际失败要在指定日志里提供原因，手机语音给出准确设置项。"""
    center.panel.close()
    center.manager.ready.clear()
    window.task_center_btn.click()
    assert window._task_window is None and "稍后" in window.notice.text()
    center.manager.error = "演示记录无法加载"
    center.manager.ready.set()
    window.task_center_btn.click()
    assert "连接日志" in window.notice.text() and center.manager.error in window.diagnostics.toPlainText()
    dialog = gui.AssistantDialog(phone=True, allow_staging=False)
    hints = "".join(label.text() for label in dialog.findChildren(QLabel))
    assert "用手机语音下达任务" in hints and "本地转写与视觉问答" in hints
    assert not dialog.submit.isEnabled()
    dialog.task.setPlainText("整理文字资料")
    assert dialog.submit.isEnabled()
    dialog.close()
