"""原生任务提交与取消的离线联测，命令只进入临时任务库和模拟队列。"""

from threading import Event
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from test_gateway_gui_restart import wait_gui, window
from test_macos_workbench import host
from test_phone_workbench import task_snapshot
from src.brain.agent.task_manager import TaskManager
from src.brain.agent.task_store import TaskStore
from src.brain.model_config import BRAIN_LABELS, CLOUD_MODELS, MODEL, SMALL_MODEL
from src.omni.task_window import TaskCenter


@pytest.fixture(autouse=True)
def offline_profile(monkeypatch):
    """即便单独运行也不加载用户偏好、凭据或设备清单。"""
    import gui
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(gui, "load_profile", lambda: {})
    monkeypatch.setattr(gui.MainWindow, "_refresh_devices", lambda self: None)


def packet(ticket, text="整理演示用的测试报告", **values):
    """只使用虚构的模型请求和合成资料。"""
    return dict(cmd="submit", ticket=ticket, model=MODEL, text=text, inputs={}) | values


def settle(instance):
    """等串行命令结束，唯有主事件循环负责向原生界面签发回执。"""
    from PySide6.QtCore import QCoreApplication
    instance.worker.submit(lambda: None).result(timeout=3)
    QCoreApplication.processEvents()


@pytest.fixture
def isolated(host, tmp_path, monkeypatch):
    """关闭任务调度线程，使用真实任务编号和临时文件模拟本地签收。"""
    instance, events = host
    tasks = TaskManager(store=TaskStore(tmp_path / "tasks"), runner=object())
    tasks.start = lambda: None
    tasks.ready.set()
    memory = SimpleNamespace(offer=lambda text, origin, reply: reply({}))
    monkeypatch.setattr(instance.runtime, "start_tasks", lambda: tasks)
    monkeypatch.setattr(instance.runtime, "start_memory", lambda: memory)
    return instance, events, tasks


def test_replay_cannot_double_submit_or_echo_inputs(isolated):
    """模拟点击、重复包、丢回执重查及迟到重放，重复收到同号请求仍只建一个任务。"""
    instance, events, manager = isolated
    first = packet("1", inputs={"text": "草稿绝不回显"})
    instance.command(first)
    instance.command(first)
    assert events[-1] == ("submission", {"ticket": "1", "state": "pending"})
    settle(instance)
    accepted = ("submission", {"ticket": "1", "state": "accepted"})
    assert events[-1] == accepted
    for message in (dict(cmd="submissionStatus", ticket="1"), first, packet("1", "不同内容")):
        instance.command(message)
        assert events[-1] == accepted
    assert len(manager.list()) == 1
    assert "草稿" not in str(events) and first["text"] not in str(events)
    instance.command(packet("2"))
    settle(instance)
    instance.command(first)
    assert events[-1] == ("submission", {"ticket": "1", "state": "unknown"})
    assert len(manager.list()) == 2


def test_status_first_seals_missing_request_but_does_not_block_new_work(isolated):
    """管道乱序时只补状态，已查无记录的原提交不能迟到后触发。"""
    instance, events, manager = isolated
    instance.command(dict(cmd="submissionStatus", ticket="4"))
    instance.command(packet("4"))
    instance.command(packet("3"))
    settle(instance)
    assert [e[1]["state"] for e in events if e[0] == "submission"] == ["unknown"] * 3
    assert not manager.list()
    instance.command(packet("5"))
    settle(instance)
    assert events[-1] == ("submission", {"ticket": "5", "state": "accepted"})
    assert len(manager.list()) == 1


@pytest.mark.parametrize("result", ["stored", "declined", "closing", "memory", "memory_error"])
def test_only_confirm_after_memory_and_storage_return(isolated, monkeypatch, result):
    """推迟记忆服务回调，文字已入记忆队列时不签发成功，存储拒绝也能保留原草稿。"""
    instance, events, manager = isolated
    held = []
    memory = SimpleNamespace(offer=lambda text, source, done: held.append(done))
    monkeypatch.setattr(instance.runtime, "start_memory", lambda: memory)
    instance.command(packet("1"))
    settle(instance)
    instance.command(dict(cmd="submissionStatus", ticket="1"))
    assert len(held) == 1 and not manager.list()
    assert events == [("submission", {"ticket": "1", "state": "pending"})]

    def decline(*args):
        """模拟真正建档时超出队列容量。"""
        raise ValueError("任务队列已满")

    if result == "declined":
        monkeypatch.setattr(manager, "submit", decline)
    if result == "closing":
        instance.runtime.application_closing.set()
    reply = dict(handled=result.startswith("memory"), answer="记忆内容", status="completed")
    if result == "memory_error":
        reply["status"] = "failed"
    instance.worker.submit(held[0], reply).result(timeout=3)
    settle(instance)
    status = [data for kind, data in events if kind == "submission"]
    assert [record["state"] for record in status] == [
        "pending", "accepted" if result in {"stored", "memory"} else "rejected"]
    assert len(manager.list()) == int(result == "stored")
    assert status[-1]["ticket"] == "1" and "记忆内容" not in str(status)
    if result == "declined":
        assert "已满" in status[-1]["reason"]
    if result == "memory":
        assert events[-1][0] == "taskEvent" and events[-1][1]["answer"] == "记忆内容"


def test_pending_submission_does_not_hold_controls_or_auto_retry(isolated, monkeypatch):
    """普通队列受阻时能查状态、关闭语音、暂停指定任务和急停。新编号也不能叠加提交。"""
    instance, events, manager = isolated
    slow, released = Event(), Event()
    stopped, emergency = Event(), Event()
    earlier = manager.submit("正在排队的另一个任务")
    instance.runtime.tasks = manager
    monkeypatch.setattr(instance, "stop", stopped.set)
    monkeypatch.setattr(manager, "stop_computer_actions", emergency.set)

    def hold():
        """模拟尚在处理的普通命令，不访问任何外部服务。"""
        slow.set()
        assert released.wait(5)

    barrier = instance.worker.submit(hold)
    try:
        assert slow.wait(2)
        instance.command(packet("1"))
        instance.command(dict(cmd="submissionStatus", ticket="1"))
        assert events[-1][1]["state"] == "pending"
        instance.command(packet("2"))
        assert events[-1][1]["state"] == "rejected"
        instance.command(dict(cmd="control", id=earlier, action="pause"))
        instance.command(dict(cmd="control", id="", action="stopActions"))
        instance.command(dict(cmd="stop"))
        assert emergency.wait(2) and stopped.is_set()
        assert manager.records[earlier]["status"] == "paused"
        assert len(manager.list()) == 1
    finally:
        released.set()
        barrier.result(timeout=2)
        instance.runtime.tasks = None
    settle(instance)
    assert len(manager.list()) == 2
    instance.command(packet("2"))
    settle(instance)
    assert len(manager.list()) == 2


@pytest.mark.parametrize("value", ["", 0, 1, True, None, [], "0003", "-2", "１２", "9" * 19])
def test_invalid_ticket_never_creates_a_task(isolated, value):
    """拒绝有歧义和越界的请求编号，不触发任何实际提交。"""
    instance, _, manager = isolated
    with pytest.raises(ValueError):
        instance.command(packet(value))
    settle(instance)
    assert not manager.list()


@pytest.mark.parametrize("first", [
    packet("1", "一"), packet("1", text="大" * 4001), packet("1", model=SMALL_MODEL),
])
def test_refusal_bound_to_its_ticket_and_next_submission_allowed(isolated, first):
    """前台模型不符与后台校验失败均返回原编号，旧错误不能覆盖新回执。"""
    instance, events, manager = isolated
    instance.command(first)
    settle(instance)
    assert events[-1][0] == "submission"
    assert events[-1][1]["state"] == "rejected" and events[-1][1]["ticket"] == "1"
    assert not manager.list()
    instance.command(packet("2"))
    settle(instance)
    instance.dispatch("_submission", dict(ticket="1", state="rejected"))
    instance.dispatch("_submission", dict(ticket="2", state="rejected"))
    assert events[-1] == ("submission", {"ticket": "2", "state": "accepted"})
    assert len(manager.list()) == 1


@pytest.mark.parametrize("change", ["model", "close"])
def test_pending_staging_is_rechecked_after_model_change_or_quit(isolated, change):
    """工作线程真正接手前更换模型或启动关闭，都不得重装前一个模型待用的资料。"""
    instance, events, manager = isolated
    release = Event()
    instance.worker.submit(release.wait, 4)
    try:
        instance.command(packet("1", text="", inputs={"text": "虚构的本机资料"}))
        if change == "model":
            instance.command(dict(cmd="brain", model=SMALL_MODEL))
        else:
            instance.closing = True
    finally:
        release.set()
    settle(instance)
    instance.closing = False
    assert events[-1][0] == "submission" and events[-1][1]["state"] == "rejected"
    assert not manager.list() and not instance.runtime.task_inputs


@pytest.mark.parametrize("phone", [True, False])
def test_foreground_cancel_never_controls_the_background_owner(isolated, phone):
    """当前台取消到达前启动了新的后台任务，也绝不对后台使用无编号取消。"""
    instance, _, manager = isolated
    owner = manager.submit("继续完成原来的工作")
    manager.active = owner
    manager.records[owner]["status"] = "running"
    calls = []
    pipeline = SimpleNamespace(busy=True, on_invalidate=lambda: calls.append("audio"),
                               invalidate=lambda: calls.append("foreground"), begin_session=lambda: calls.append("session"))
    instance.runtime.tasks = manager
    instance.runtime.omni_client = SimpleNamespace(phone_usb=phone, _pipeline=pipeline)
    try:
        instance.command(dict(cmd="cancel"))
        instance.controls.submit(lambda: None).result(timeout=2)
        assert calls == ([] if phone else ["audio", "foreground", "session"])
        assert manager.records[owner]["status"] == "running" and not manager.records[owner]["control"]
        instance.command(dict(cmd="control", action="cancel", id=owner))
        instance.controls.submit(lambda: None).result(timeout=2)
        assert manager.records[owner]["control"] == "cancel"
    finally:
        instance.runtime.tasks = instance.runtime.omni_client = None


@pytest.mark.parametrize("choice", ["keep", "cancel", "dismiss"])
def test_cancel_preserves_original_target_and_defaults_to_keep(host, monkeypatch, choice):
    """确认前保留任务。等待确认时模拟排序和新选中项，只能提交原任务的取消。"""
    assert QApplication.platformName() == "offscreen"
    manager, _, controls = task_snapshot()
    dialog = TaskCenter(manager)
    prompts = []

    def decide(box):
        """核查按钮的实际默认键、关闭和两种明确选择，不打开任何原生确认框。"""
        prompts.append(box.text())
        assert box.textFormat() == Qt.PlainText
        assert box.defaultButton().text() == box.escapeButton().text() == "保留任务"
        assert "无法继续" in box.informativeText()
        dialog.items.setCurrentItem(dialog.items.topLevelItem(1))
        if choice == "cancel":
            next(button for button in box.buttons() if button.text() == "取消任务").click()
        elif choice == "keep":
            box.defaultButton().click()
        else:
            box.reject()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", decide)
    try:
        dialog.show()
        assert dialog.selected() == "run"
        dialog.actions["cancel"].click()
        wait_gui(lambda: not dialog.pending)
        assert prompts == ["先核对资料"] and dialog.selected() == "queued"
        assert controls == ([("run", "cancel")] if choice == "cancel" else [])
        dialog.actions["pause"].click()
        wait_gui(lambda: not dialog.pending)
        assert len(prompts) == 1 and controls[-1] == ("queued", "pause")
    finally:
        dialog.close()


def test_keyboard_and_menu_select_local_model_without_intermediate_cloud(window, monkeypatch):
    """只允许被明确选择的云端档位弹出确认，拒绝后读屏名称与菜单仍反映实际选择。"""
    assert QApplication.platformName() == "offscreen"
    confirmations = []
    monkeypatch.setattr(window, "_confirm_brain", lambda model: confirmations.append(model) or False)
    window.show()
    voice, brain = window.voice_switch, window.brain_switch
    brain.setFocus()
    assert "当前本地 35B" in brain.accessibleName() and "数字键" in brain.accessibleDescription()
    QTest.keyClick(brain, Qt.Key_4)
    assert brain.currentData() == window.runtime.brain_model == SMALL_MODEL
    assert "当前本地 9B" in brain.accessibleName() and "当前" in brain.actions()[3].text()
    brain.actions()[0].trigger()
    assert not confirmations and brain.currentData() == MODEL
    for key in (Qt.Key_0, Qt.Key_5, Qt.Key_9):
        QTest.keyClick(brain, key)
    QTest.keyClick(brain, Qt.Key_4, Qt.ControlModifier)
    assert brain.currentData() == MODEL
    for index, model in enumerate(BRAIN_LABELS):
        if model in CLOUD_MODELS:
            QTest.keyClick(brain, Qt.Key_1 + index)
            assert confirmations[-1] == model and brain.currentData() == MODEL
            brain.actions()[index].trigger()
            assert confirmations[-2:] == [model, model]
            assert "当前本地 35B" in brain.accessibleName() and "当前" in brain.actions()[0].text()
    QTest.keyClick(voice, Qt.Key_2)
    assert voice.currentData() == "bailian" and "云端" in voice.accessibleName()
    voice.actions()[0].trigger()
    assert voice.currentData() == "gateway"
    brain.setEnabled(False)
    brain.actions()[3].trigger()
    assert brain.currentData() == MODEL and len(confirmations) == 4
    assert not window.runtime.starts
