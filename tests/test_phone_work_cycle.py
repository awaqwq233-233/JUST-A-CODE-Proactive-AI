"""同时使用耳机与工作台时的任务归属、状态更新与回执失效。只在 pytest 临时目录创建记录。"""

import asyncio
from types import SimpleNamespace
import threading
import time

import pytest

from src.brain.agent.boundary import AgentRefused
from src.brain.agent.phone_jobs import _claims_delivery
from src.brain.agent.task_manager import QueueFull, TaskManager
from src.brain.agent.task_store import TaskStore
from src.brain.model_config import MODEL
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import public_observation, public_subject
from src.omni.phone_work import PhoneDesk, _brief


@pytest.fixture
def current(tmp_path):
    """共享真实持久化与工作台通知，不启用工作线程、网络或语音设备。"""
    host = SimpleNamespace(brain_model=MODEL)
    desk = PhoneDesk(host)
    manager = TaskManager(TaskStore(tmp_path / "history"), runner=object(), on_event=desk.event)
    host.start_tasks = lambda: manager
    work = desk.open()

    def create(state, *, owned=True, title="核对临时清单"):
        """状态由工作台发出，非本次语音提交的工作不能出现在耳机里。"""
        source = {"kind": "phone_voice", "session": desk.session if owned else "other", "job": "assistant"}
        record = manager.store.create(title, source=source)
        record["status"] = state
        manager.store.save(record)
        manager.records[record["task_id"]] = record
        manager.emit(state, record)
        return record

    def ask(text):
        """通过完整签发入口发起控制或查询。"""
        plan = work.plan(text)
        assert plan and plan.kind == "control"
        return asyncio.run(work.run(plan, PhoneGuard()))

    try:
        yield SimpleNamespace(manager=manager, desk=desk, work=work, create=create, ask=ask)
    finally:
        work.close()
        desk.close()


@pytest.mark.parametrize("text", ["看看后台有多少项任务在跑", "目前后台在忙什么", "我还有几个后台任务",
                                 "我刚才交办的任务一共有几项", "现在有几个任务在处理", "哪些任务在后台排队"])
def test_overview_speaks_only_current_counts(current, text):
    """概要不读标题、普通桌面工作或别次会话的数量，不领取已有的完成通知。"""
    current.create("running", title="保密标题")
    current.create("running", owned=False)
    current.create("paused")
    current.create("queued")
    current.create("completed")
    reply = current.ask(text)
    assert reply.local == reply.cloud
    assert all(s in reply.local for s in ("1项正在处理", "1项已暂停", "1项正在排队"))
    assert "保密" not in reply.local
    # 自动保存先于任务完成抵达。查询总数不能吞掉任意一条通知。
    saved = current.work.next_report()
    assert saved.status == "paused" and "已保存" in saved.local
    assert current.work.next_report().status == "completed"
    assert current.work.next_report() is None


@pytest.mark.parametrize("command,selected", [
    ("暂停刚才的报告", 0), ("取消刚才的查询", 1), ("取消天气查询", 1), ("暂停表格", 2),
    ("暂停文档", 0), ("暂停刚才的任务", 2), ("取消系统报告", None),
])
def test_qualified_control_does_not_select_other_job(current, command, selected):
    """同一会话内只使用已接单工作的类别，保留普通最近任务的语义。"""
    entries = []
    for subject in ("写一份关于城市绿化的报告", "南京今天的天气怎么样", "生成一张 Excel 表格"):
        entry = current.create("queued", title=subject)
        current.desk.accepted(entry["task_id"], plan_turn(subject))
        entries.append(entry)
    reply = current.ask(command)
    changed = [i for i, entry in enumerate(entries) if entry["status"] != "queued"]
    assert changed == ([] if selected is None else [selected])
    if selected is None:
        assert reply.status == "needs_input"
    assert "南京" not in str(current.desk.topics)
    assert "城市绿化" not in str(current.desk.topics)


@pytest.mark.parametrize("command", ["取消暂停的任务", "取消正在做的工作", "取消排队中的任务"])
def test_only_commanded_state_may_be_cancelled(current, command):
    """类别相同且状态不同时，限定语不能当作可丢弃的礼貌用词。"""
    rows = [current.create(status) for status in ("paused", "running", "queued")]
    current.ask(command)
    match = 0 if "暂停" in command else 1 if "正在做" in command else 2
    assert [i for i, row in enumerate(rows) if row["status"] == "cancelled"] == [match]


def test_qualified_state_rechecked_under_lock(current, monkeypatch):
    """限定暂停的取消指令，在工作台已恢复任务后不能继续执行。"""
    task = current.create("paused")
    original = current.manager.phone_status

    def resume_first(key, *args, **kwargs):
        """模拟另一端在目标定位和真实调度锁期间恢复任务。"""
        current.manager.resume(key)
        return original(key, *args, **kwargs)

    monkeypatch.setattr(current.manager, "phone_status", resume_first)
    assert current.ask("取消刚才暂停的任务").status == "needs_input"
    assert task["status"] == "queued" and not task.get("control")


def test_work_stage_dispatch_and_automatic_pause(current):
    """轮换时排队与运行都应可查，预算耗尽只提醒一次，迟到的初次入队不能覆盖后来的状态。"""
    row = current.create("queued")
    manager, desk = current.manager, current.desk
    key = row["task_id"]
    running = []

    def resume_stage(item, **kwargs):
        """返回检查点，重复运行仍须先在语音端反映运行中。"""
        running.append(desk.states[key])
        item["status"] = "queued"

    manager.runner = SimpleNamespace(run_stage=resume_stage)
    for _ in range(2):
        manager.active = key
        manager._execute(row)
        assert desk.states[key] == "queued"
    assert running == ["running", "running"]
    row["budget"]["used_calls"] = row["budget"]["calls"]
    manager.active = key
    manager._execute(row)
    manager.emit("queued", row, first_enqueue=True)
    assert desk.states[key] == "paused"
    assert "预算" in desk.next_report().local
    assert desk.next_report() is None


@pytest.mark.parametrize("action,after", [("cancel", "cancelled"), ("pause", "paused")])
def test_manual_control_before_stage_is_silent(current, action, after):
    """已领取尚未进工具时的控制，不会被回写为运行中，也不重复播人工暂停。"""
    row = current.create("queued")
    manager, desk = current.manager, current.desk
    key = manager.active = row["task_id"]
    calls = []
    manager.runner = SimpleNamespace(run_stage=lambda *args, **kwargs: calls.append(True))
    manager.control(key, action)
    manager._execute(row)
    assert not calls and desk.states[key] == row["status"] == after
    assert desk.next_report() is None


@pytest.mark.parametrize("text", ["分析我选中的这张表格，并生成一份报告", "分析附件里的这张工作表，并生成一份报告",
                                  "从所选表格里提取清单，生成一个 Excel 表格"])
def test_selected_material_has_priority_over_shared_pointers(current, text):
    """明确选中资料时不取相机帧，无材料必须返回补件提示。"""
    plan = current.work.plan(text)
    assert plan and plan.kind == "assistant" and not plan.view and not plan.lookup and not plan.prior
    current.work.host.take_phone_inputs = lambda: {}
    result = asyncio.run(current.work.run(plan, PhoneGuard()))
    assert result.status == "needs_input" and "资料" in result.local
    assert not current.manager.records


def test_mixed_camera_and_file_request_is_not_treated_as_one_source():
    """双来源需分开签发，只有镜头时仍可观察。"""
    assert plan_turn("比较附件里的图片和眼前的画面，并做成表格").kind == "clarify"
    assert plan_turn("分析眼前这张表格，并生成一份报告").view
    assert plan_turn("分析附件里的这张图片，并生成一份报告").kind == "clarify"
    assert plan_turn("从所选照片里提取清单，生成一个 Excel 表格").kind == "clarify"
    assert plan_turn("把这份文档和互联网上的资料做对比。").kind == "clarify"


@pytest.mark.parametrize("answer", [
    "bo s s，已生成表格文件「我的预算.xlsx」。根据资料T1：合计78元，不含税。",
    "合计78元，不含税。已生成表格《预算一览.xlsx》，数据来自粘贴文本T1。",
    "合计78元，不含税。",
])
def test_private_file_answer_is_spoken_without_reading_paths(current, answer):
    """本机保留金额及限定语，云端只获得真实文件类型。"""
    reply = _brief("completed", {"report": "private", "answer": answer, "phone_summary": {
        "kind": "delivery", "answer": "已生成Excel 表格。", "private": True}})
    assert "合计78元，不含税。" in reply.local
    assert not any(item in reply.local for item in ("bo s s", "T1", ".xlsx", "预算"))
    assert reply.cloud == "已生成Excel 表格。"


def test_private_summary_parenthesized_title_does_not_hide_total(current):
    """交付句的括号内仅有文件名时不应吞掉金额、附加条件和来源说明。"""
    line = "合计78元，不含税。表格已生成（采购合计.xlsx），含合计行，数据来自粘贴文本T1（模拟数据）。"
    reply = _brief("completed", {"report": "private", "answer": line, "phone_summary": {
        "kind": "delivery", "answer": "已生成Excel 表格。", "private": True}})
    assert "78元，不含税" in reply.local and "模拟数据" in reply.local
    assert "采购" not in reply.local and "T1" not in reply.local
    assert reply.cloud == "已生成Excel 表格。"


@pytest.mark.parametrize("state", ["paused", "needs_input", "running", "queued", "publishing"])
def test_short_requests_never_displace_live_task(current, state):
    """很多短查询先后完成时保留仍需继续、补件或控制的工作。"""
    original = current.create(state)["task_id"]
    for number in range(120):
        event = {"phone_session": current.desk.session, "task_id": str(number)}
        current.desk.event("queued", event)
        current.desk.event("completed", event)
    assert current.desk.states[original] == state
    assert len(current.desk.states) == len(current.desk.versions) == 64
    assert len(current.desk.reports) <= 12


@pytest.mark.parametrize("picked", [False, True])
def test_delete_at_workbench_withdraws_only_same_task(current, picked):
    """已领和未领均须撤回。两个任务即使文字相同也有独立播放凭据。"""
    entry = current.create("completed")
    current.create("completed")
    item = current.work.next_report() if picked else None
    target = entry["task_id"]
    current.manager.delete(target)
    current.manager.emit("completed", entry)
    current.desk.accepted(target)
    current.desk.seen(target, "completed")
    assert target not in current.desk.states
    if picked:
        assert not current.work.report_current(item.cloud)
    kept = current.work.next_report()
    assert current.work.report_current(kept.cloud)
    assert current.work.next_report() is None


@pytest.mark.parametrize("action,expected", [("resume", "queued"), ("delete", "needs_input"), ("cancel", "cancelled")])
def test_status_read_concurrent_with_workbench(current, monkeypatch, action, expected):
    """查询进行中有工作台更新时只重读原来的任务，不把已消耗的通知覆盖回去。"""
    item = current.create("needs_input")
    key = item["task_id"]
    manager = current.manager
    initial = manager.phone_status
    seen = []

    def read(*args):
        """故意把更新插在读到旧状态与交给待播队列之间。"""
        result = initial(*args)
        seen.append((args[0], args[2]))
        if len(seen) == 1:
            if action == "resume":
                manager.resume(key)
            elif action == "delete":
                manager.delete(key)
            else:
                manager.control(key, "cancel")
        return result

    monkeypatch.setattr(manager, "phone_status", read)
    response = current.ask("我刚才那个任务做完了没有")
    assert response.status == expected and "还需要资料" not in response.local
    assert all(pair == (key, "status") for pair in seen)
    assert current.work.next_report() is None
    assert current.desk.states.get(key) == (None if action == "delete" else expected)


def test_confirm_rechecks_capacity_and_clears_prompt(current):
    """等待项满时保留待确认动作，释放位置后才真正受理并撤回旧提示。"""
    draft = current.create("needs_input")
    draft["action_request"] = {"created_at": time.time(), "action": "test-only", "digest": "synthetic"}
    queue = [current.create("queued") for _ in range(5)]
    item = current.work.next_report()
    assert current.work.report_current(item.cloud)
    with pytest.raises(QueueFull):
        current.manager.approve_action(draft["task_id"])
    assert draft["status"] == "needs_input" and "approved_action" not in draft
    current.manager.control(queue[0]["task_id"], "cancel")
    current.manager.approve_action(draft["task_id"])
    assert current.desk.states[draft["task_id"]] == "queued"
    assert not current.work.report_current(item.cloud)
    with pytest.raises(AgentRefused):
        current.manager.approve_action(draft["task_id"])


@pytest.mark.parametrize("decision", ["background", "stop", "suspend", "cancel"])
def test_pending_speech_does_not_drop_or_duplicate_work(current, decision):
    """接单线程不抢先执行，确认旁白后只恢复一次，停播或撤销协程则不提交。"""
    async def scenario():
        """人工安排转写到达顺序，避免依赖生产模型和硬件计时。"""
        guard = PhoneGuard()
        loop = asyncio.get_running_loop()
        entered, release = asyncio.Event(), threading.Event()
        calls = []

        def start():
            """让转写和网关启动在提交前交错一次。"""
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(2)
            return SimpleNamespace(submit=lambda *args, **kwargs: calls.append(args) or "one")

        current.work.host.start_tasks = start
        plan = current.work.plan("帮我上网查一下雨后为什么会有彩虹")
        pending = asyncio.create_task(current.work.run(plan, guard))
        try:
            await asyncio.wait_for(entered.wait(), 1)
            guard.paused = True
            release.set()
            await asyncio.sleep(.04)
            assert not calls and not pending.done()
            if decision == "cancel":
                pending.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await pending
            else:
                if decision == "stop":
                    guard.set()
                guard.suspended = decision == "suspend"
                guard.paused = False
                await asyncio.wait_for(pending, 1)
        finally:
            release.set()
            guard.paused = False
        return calls

    assert len(asyncio.run(scenario())) == (decision == "background")


@pytest.mark.parametrize("q,field", [("看看内存", "memory"), ("电脑内存还剩多少 G", "memory"),
                                     ("我有多少空闲内存", "memory"), ("电脑还剩多少内存", "memory"),
                                     ("这台电脑内存已用多少", "memory"), ("帮我看看电脑现在是不是很卡", "all")])
def test_local_read_never_becomes_search(q, field):
    """省略式电脑问句走本机读数。"""
    plan = plan_turn(q)
    assert plan.scope == (field,) and not plan.background


@pytest.mark.parametrize("q,query", [("上网查查上海科技馆开放时间", "上海科技馆开放时间"),
                                     ("帮我查一下电动汽车是怎么工作的", "电动汽车是怎么工作的"),
                                     ("上网帮我查查咖啡应该怎么保存", "咖啡应该怎么保存"),
                                     ("请帮我查一下 Sony WH-1000XM5 续航", "Sony WH-1000XM5 续航"),
                                     ("查询一下网上的新款运动相机评测", "新款运动相机评测")])
def test_public_query_keeps_spoken_subject(q, query):
    """完整原意和型号大小写保留在独立查询字段。"""
    plan = plan_turn(q)
    assert plan.scope == ("web", query) and plan.background


@pytest.mark.parametrize("q", ["上网查我的住址", "帮我查查我的账单", "查询刚才的工作", "别查一下这个文件",
                               "你能帮我查一下我的订单吗", "如果我说帮我查一下北京有什么好玩的呢"])
def test_no_implicit_private_query(q):
    """含有下单、个人数据、指代或撤回语句的口语不能作为新的公开检索词。"""
    plan = plan_turn(q)
    assert not plan or not plan.lookup


@pytest.mark.parametrize("q", ["上海今天出门要不要带伞", "明天深圳需不需要带上雨伞", "成都现在外面在下雨吗"])
def test_weather_question_precedes_view(q):
    """出行反问与一般否定分离。天气问题可以含有‘外面’等方位词。"""
    plan = plan_turn(q)
    assert plan and plan.kind == "web" and not plan.view
    assert plan_turn("不要上网查" + q) is None


@pytest.mark.parametrize("state", ["failed", "cancelled", "paused", "needs_input"])
def test_stale_summary_never_revives_finished_answer(state):
    """控制提示和失败回执不会沿用旧的完成答案。"""
    for kind in ("delivery", "system", "public_search", "forecast"):
        result = _brief(state, {"phone_summary": {"kind": kind, "answer": "旧结果。"}, "report": "path"})
        assert "旧结果" not in result.local + result.cloud


@pytest.mark.parametrize("q,claim", [("没有查到相关资料，但已生成报告。", True),
                                     ("只读到了三条资料，Excel 文件没有生成。", False),
                                     ("查到了，表格尚未写好。", False), ("已导出 Excel，Word 还未完成。", True)])
def test_partial_cannot_claim_nonexistent_delivery(q, claim):
    """前后两句不能相互抵消文件验收要求。"""
    assert _claims_delivery(q, {}) is claim


def test_unrelated_code_not_a_public_subject():
    """新识别链路不把缺少来源品类的临时号码带入联网追问。"""
    assert not public_observation("搜到的相似款是QX887。")
    assert not public_subject("画面可能是QX887。")
    assert "QX951" in public_observation("搜到的相似款是佳能相机，型号QX951。")
