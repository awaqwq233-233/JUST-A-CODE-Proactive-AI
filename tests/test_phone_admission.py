"""用临时任务库和真实调度器复核语音受理前后的锁竞争。只使用内存中的合成任务。"""

import asyncio
from threading import Event, Thread
from types import SimpleNamespace

import pytest

from src.brain.agent.boundary import AgentRefused
from src.brain.agent.task_manager import TaskManager
from src.brain.agent.task_store import TaskStore
from src.brain.model_config import SMALL_MODEL
from src.omni.desktop_runtime import DesktopRuntime
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_work import PhoneDesk
from src.omni.workbench_state import task_action


@pytest.fixture
def lab(tmp_path):
    """保持生产资料预约和调度流程，仅以两个门闩替代模型与工具执行。"""
    entered, release, completed = Event(), Event(), Event()
    calls = []

    def run_stage(record, *, should_stop, publication_lock, **kwargs):
        """只记执行次数，允许在模拟工具返回前后读取和修改任务状态。"""
        with publication_lock:
            record.update(status="running", stage=record["stage"] + 1)
            calls.append(record["task_id"])
        entered.set()
        assert release.wait(5)
        with publication_lock:
            if not should_stop():
                record.update(status="completed", answer="已完成合成任务。")

    host = DesktopRuntime()
    desk = PhoneDesk(host)

    def event(state, detail):
        """先向原收件箱交付，再通知等待方可以读取最终状态。"""
        desk.event(state, detail)
        if state == "completed":
            completed.set()

    manager = TaskManager(TaskStore(tmp_path / "tasks"), SimpleNamespace(run_stage=run_stage), event)
    host.start_tasks = lambda: manager
    host.phone_event = lambda *args: None
    manager.start()
    try:
        yield SimpleNamespace(manager=manager, desk=desk, work=desk.open(), host=host,
                              entered=entered, release=release, completed=completed, calls=calls)
    finally:
        release.set()
        desk.close()
        manager.close()


async def reached(event):
    """有界等待线程明确进入目标阶段，不用休眠时长猜测线程调度顺序。"""
    assert await asyncio.to_thread(event.wait, 3)


@pytest.mark.parametrize("reason", ["turn", "disconnect", "desk", "model", "device", "cancel"])
def test_lost_permission_while_waiting_for_submission_cannot_start_work(lab, monkeypatch, reason):
    """同一提交已到达管理器，尚不能获取发布锁。撤回后不能创建记录或重新消费资料。"""
    start, submit = lab.manager.start, lab.manager.submit
    reserved, proceed, waiting, done = Event(), Event(), Event(), Event()
    selected = {"text": "测试用的合成清单"}
    lab.host.set_task_inputs(selected)
    plan = lab.work.plan("整理我刚才选中的资料")
    guard, connection = PhoneGuard(), Event()

    def starting():
        """标记已进入真实 submit 的启动检查，其余入口不需要在测试中启动新线程。"""
        waiting.set()
        return start()

    def submitting(*args, **kwargs):
        """即使调用者已经取消等待，也要确认工作线程实际退出。"""
        try:
            reserved.set()
            assert proceed.wait(3)
            return submit(*args, **kwargs)
        finally:
            done.set()

    async def run():
        """在主循环持有任务锁时独立撤销话轮、连接、工作台、型号或协程。"""
        task = asyncio.create_task(lab.work.run(plan, guard, active=lambda: not connection.is_set()))
        await reached(reserved)
        with lab.manager.lock:
            proceed.set()
            await reached(waiting)
            assert not lab.manager.records and not lab.host.task_inputs
            if reason == "turn":
                guard.set()
            elif reason == "disconnect":
                lab.work.close()
            elif reason == "desk":
                lab.desk.close()
            elif reason == "model":
                lab.host.brain_model = SMALL_MODEL
            elif reason == "device":
                connection.set()
            else:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
        if reason != "cancel":
            assert (await task).status == "failed"
        await reached(done)

    monkeypatch.setattr(lab.manager, "start", starting)
    monkeypatch.setattr(lab.manager, "submit", submitting)
    asyncio.run(run())
    assert not lab.manager.list() and not lab.manager.store.list() and not lab.calls
    assert lab.host.task_inputs == ({} if reason == "model" else selected)


def test_uncertain_onset_releases_queue_lock_then_accepts_exactly_once(lab, monkeypatch):
    """入库前的新开口属于旁白时只接单一次，判定期间状态快照和其他任务控制仍可取锁。"""
    waiting, observed = Event(), Event()
    submit = lab.manager.submit
    guard = PhoneGuard()
    plan = lab.work.plan("写一份关于月亮的科普报告")

    def submit_at_onset(*args, should_stop, **kwargs):
        """在到达管理器后插入一个尚未判定的开口，观察首次持锁和解锁核验。"""
        guard.paused = True

        def check(*, wait=True):
            """只记录检查的先后次序，不代替业务判断。"""
            if not wait:
                observed.set()
            elif observed.is_set():
                waiting.set()
            return should_stop(wait=wait)

        return submit(*args, should_stop=check, **kwargs)

    async def run():
        """释放旁白后马上断开，核对已受理的工作仍然继续完成。"""
        task = asyncio.create_task(lab.work.run(plan, guard))
        await reached(waiting)
        assert lab.manager.list(blocking=False) == []
        guard.paused = False
        assert (await task).status == "queued"
        await reached(lab.entered)
        guard.set()
        lab.work.close()
        lab.release.set()
        await reached(lab.completed)
        assert (await lab.work.run(plan, guard)).status == "failed"

    monkeypatch.setattr(lab.manager, "submit", submit_at_onset)
    asyncio.run(run())
    assert len(lab.calls) == len(lab.manager.store.list()) == 1
    assert lab.manager.store.load(lab.calls[0])["status"] == "completed"


@pytest.mark.parametrize("action", ["pause", "resume", "cancel"])
def test_disconnect_before_control_lock_keeps_the_original_task(lab, monkeypatch, action):
    """已定位原编号但控制尚未取得发布锁，断开的旧连接不得改变该任务。"""
    manager = lab.manager
    identifier = manager.submit("整理临时清单", source={"kind": "phone_voice", "session": lab.desk.session})
    assert lab.entered.wait(3)
    if action == "resume":
        manager.control(identifier, "pause")
        lab.release.set()
        manager.close()
        manager.start()
    original, entered = manager.phone_status, Event()

    def status(*args, **kwargs):
        """仅通知已进入实际状态检查，复核与控制由真正的管理器执行。"""
        entered.set()
        return original(*args, **kwargs)

    async def run():
        """有序模拟旧连接在锁前被关闭。"""
        plan = lab.work.plan({"pause": "暂停刚才的任务", "resume": "继续刚才的任务", "cancel": "取消刚才的任务"}[action])
        assert plan.scope == ("control", action)
        with manager.lock:
            task = asyncio.create_task(lab.work.run(plan, PhoneGuard()))
            await reached(entered)
            lab.work.close()
        assert (await task).status == "failed"

    monkeypatch.setattr(manager, "phone_status", status)
    asyncio.run(run())
    record = manager.records[identifier]
    assert record["status"] == ("paused" if action == "resume" else "running")
    assert record["control"] == ("pause" if action == "resume" else None)
    assert lab.calls == [identifier]


@pytest.mark.parametrize("later", ["pause", "stopActions", "cancel"])
def test_cancellation_cannot_be_downgraded_even_after_restart(lab, later):
    """两套界面的指定取消后紧跟急停、迟到暂停或重复取消，均不可将任务变成可续做。"""
    manager = lab.manager
    scope = {"actions": {"apps": ["org.example.Synthetic"]}}
    identifier = manager.submit("合成的已授权任务", inputs=scope)
    assert lab.entered.wait(3)
    other = manager.submit("另一个等待中的任务", inputs=scope)
    task_action(manager, dict(id=identifier, action="cancel"))
    if later == "pause":
        assert manager.control(identifier, "pause") is False
    else:
        task_action(manager, dict(id="" if later == "stopActions" else identifier, action=later))
    record = manager.store.load(identifier)
    assert (record["status"], record["control"]) == ("cancelling", "cancel")
    assert manager.records[other]["status"] == ("paused" if later == "stopActions" else "queued")
    lab.release.set()
    manager.close()
    manager.start()
    assert manager.records[identifier]["status"] == "cancelled" and lab.calls.count(identifier) == 1


@pytest.mark.parametrize("change", ["delete", "cancel"])
def test_emergency_marks_the_batch_before_unlocked_observers_change_tasks(lab, change):
    """第一项暂停通知中，另一个线程删除旧任务或取消后项，急停仍须覆盖整批且不发过期通知。"""
    manager = lab.manager
    scope = {"actions": {"apps": ["org.example.Synthetic"]}}
    live = manager.submit("在途操作", inputs=scope)
    assert lab.entered.wait(3)
    removed = manager.submit("待清理的旧操作", inputs=scope)
    manager.control(removed, "cancel")
    later = manager.submit("排队操作", inputs=scope)
    ordinary = manager.submit("独立计算")
    begin, done = Event(), Event()
    notices, at_first = [], []
    old = manager.on_event

    def listener(state, detail):
        """通过另一线程取得发布锁。回调内部的异常会被管理器隔离，故在外部断言实际结果。"""
        old(state, detail)
        if detail["task_id"] == live and state == "pausing":
            begin.set()
            at_first.append(done.wait(2))
        if detail["task_id"] == later:
            notices.append(state)

    def change_task():
        """模拟 UI 控制线程并检查第一条通知前排队项是否已经保存。"""
        if not begin.wait(3):
            return
        with manager.lock:
            at_first.append(manager.store.load(later)["status"])
        task_action(manager, dict(id=removed if change == "delete" else later, action=change))
        done.set()

    observer = Thread(target=change_task)
    manager.on_event = listener
    observer.start()
    try:
        task_action(manager, dict(id="", action="stopActions"))
    finally:
        observer.join(4)
    assert not observer.is_alive() and at_first == ["paused", True]
    assert (removed not in manager.records) == (change == "delete")
    expected = "paused" if change == "delete" else "cancelled"
    assert manager.store.load(later)["status"] == expected and notices == [expected]
    assert manager.store.load(live)["status"] == "pausing"
    assert manager.store.load(ordinary)["status"] == "queued" and lab.calls == [live]


def test_emergency_keeps_stopping_the_other_tasks_after_one_failed_save(lab, monkeypatch):
    """即使某个检查点无法写入，也先拦住所有已授权动作并把保存故障报告给调用方。"""
    manager = lab.manager
    scope = {"actions": {"apps": ["org.example.Synthetic"]}}
    live = manager.submit("在途操作", inputs=scope)
    assert lab.entered.wait(3)
    later = manager.submit("排队操作", inputs=scope)
    save = manager.store.save
    marked = []

    def lose_one_write(record):
        """只拒绝首项的暂停检查点，不触碰任务的其他真实保存。"""
        if record["task_id"] == live and record["status"] == "pausing":
            marked.append(manager.records[later]["control"])
            raise OSError("模拟单条检查点写入异常")
        save(record)

    monkeypatch.setattr(manager.store, "save", lose_one_write)
    with pytest.raises(AgentRefused, match="保存"):
        task_action(manager, dict(id="", action="stopActions"))
    assert marked == ["pause"] and manager.records[live]["control"] == "pause"
    assert manager.store.load(later)["status"] == "paused"
    lab.release.set()
    manager.close()
    assert manager.store.load(live)["status"] == "paused" and lab.calls == [live]
