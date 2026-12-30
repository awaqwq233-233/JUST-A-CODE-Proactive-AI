"""手机委托从开口到受理时的目标绑定。只使用合成输入、临时任务库，不启动任何真实执行器。"""

import asyncio
from dataclasses import replace
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.brain.agent.task_manager import TaskManager
from src.brain.agent.task_store import TaskStore
from src.brain.model_config import CLOUD_MODELS, MODEL
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import valid_cloud_line
from src.omni.phone_work import PhoneDesk


FIRST = "请查一下北京今天的天气"
SECOND = "请查一下南京今天的天气"
REPORT = "帮我写一份关于新能源汽车的报告"
CANCEL = "取消刚才的查询"
PAUSE = "暂停刚才的查询"
STATUS = "刚才的查询进度怎么样"


class Desk:
    """只替换线程启动，真实受理、任务编号、锁和持久化语义都保留。"""

    def __init__(self, root):
        """给每个用例一份独立工作台。禁止访问真实任务目录或启动模型。"""
        self.host = SimpleNamespace(brain_model=MODEL)
        self.desk = PhoneDesk(self.host)
        self.work = self.desk.open()
        self.manager = TaskManager(TaskStore(root), runner=object(), on_event=self.desk.event)
        self.manager.start = Mock(return_value=None)
        self.manager.phone_status = Mock(wraps=self.manager.phone_status)
        self.host.start_tasks = Mock(return_value=self.manager)

    def run(self, plan):
        """执行原计划一次，返回本机和百炼可播的签发结果。"""
        return asyncio.run(self.work.run(plan, PhoneGuard()))

    def submit(self, text, *, running=False):
        """用真实票据受理一份新任务，按需模拟已获执行器领取。"""
        plan = self.work.plan(text)
        assert self.run(plan).status == "queued"
        row = next(reversed(self.manager.records.values()))
        if running:
            self.manager.read_active = row["task_id"]
            row["status"] = "running"
            self.manager.store.save(row)
            self.manager.emit("running", row)
        return row


@pytest.fixture
def desk(tmp_path):
    """每次都关闭连接和工作台，核实未运行任何后台程序。"""
    lab = Desk(tmp_path / "synthetic")
    try:
        yield lab
    finally:
        lab.work.close()
        lab.desk.close()
        assert not lab.manager.thread and not lab.manager.read_thread


@pytest.mark.parametrize("words", [CANCEL, "取消这次天气查询", "取消刚才的任务", PAUSE, "暂停后台任务"])
@pytest.mark.parametrize("same_text", [False, True])
def test_pending_target_cannot_fall_back_or_be_resumed(desk, words, same_text):
    """用户尚未听到受理就收回第二项。两个城市或完全同文均不能把第一项当成刚才的任务。"""
    old = desk.submit(FIRST, running=True)
    pending = desk.work.plan(FIRST if same_text else SECOND)
    assert desk.desk.target(plan_turn(words)) is None and not desk.work.withdrawn(pending)
    other = replace(pending)
    action = desk.work.plan(words)
    assert desk.work.withdrawn(pending) and not desk.work.withdrawn(other)
    assert id(pending) not in desk.work.plans
    assert desk.run(other).status == desk.run(pending).status == "failed"
    result = desk.run(action)
    assert result.status == "needs_input" and "还没提交" in result.local and result.cloud == result.local
    assert valid_cloud_line(result.cloud)
    assert desk.run(action).status == "failed"
    assert desk.run(desk.work.plan(CANCEL)).status == "needs_input"
    assert old["status"] == "running" and old["control"] is None and len(desk.manager.records) == 1
    desk.manager.phone_status.assert_not_called()


@pytest.mark.parametrize("words", [STATUS, "继续刚才的查询"])
def test_unaccepted_query_does_not_consume_or_retarget(desk, words):
    """状态询问和恢复命令不能让不可见的后台任务变成目标，也不能替未受理的工作自动创建任务。"""
    row = desk.submit(FIRST)
    pending = desk.work.plan(SECOND)
    result = desk.run(desk.work.plan(words))
    assert result.status == "needs_input" and "还没有确认受理" in result.cloud
    assert not desk.work.withdrawn(pending) and id(pending) in desk.work.plans
    assert row["control"] is None and len(desk.manager.records) == 1
    desk.manager.phone_status.assert_not_called()


@pytest.mark.parametrize("subject,words", [(REPORT, "取消刚才的报告"), (FIRST, "取消正在运行的查询")])
def test_qualified_other_target_remains_available(desk, subject, words):
    """范围不同或明说正在运行时，只能控制与该限定相符的一项，保留新工作的独立授权。"""
    old = desk.submit(subject, running=True)
    waiting = desk.work.plan(SECOND)
    assert desk.run(desk.work.plan(words)).status == "cancelling"
    assert old["control"] == "cancel" and not desk.work.withdrawn(waiting)
    assert desk.run(waiting).status == "queued" and len(desk.manager.records) == 2


@pytest.mark.parametrize("before", [True, False])
@pytest.mark.parametrize("reconnect", [True, False])
def test_deleted_latest_or_removed_bound_target_never_selects_previous(desk, before, reconnect):
    """删除无论发生在口头取消之前还是领取之前，都不允许转移到同类旧工作。"""
    first = desk.submit(FIRST)
    last = desk.submit(SECOND)
    desk.manager.control(last["task_id"], "pause")
    if reconnect:
        desk.work.close()
        desk.work = desk.desk.open()
    if before:
        desk.manager.delete(last["task_id"])
    control = desk.work.plan(CANCEL)
    if not before:
        desk.manager.delete(last["task_id"])
    assert desk.run(control).status == "needs_input"
    assert first["status"] == "queued" and not first["control"]
    desk.manager.phone_status.assert_not_called()


def test_control_binding_survives_a_newer_submission(desk):
    """说出取消后才接到另一项工作，发声时的目标编号不能随执行顺序改变。"""
    first = desk.submit(FIRST)
    cancel = desk.work.plan(CANCEL)
    later = desk.submit(SECOND)
    assert desk.run(cancel).status == "cancelled"
    assert first["control"] == "cancel" and later["control"] is None


def test_duplicate_acknowledgement_does_not_change_recent_job(desk):
    """同一任务编号的迟到受理事件不能覆盖后交办任务的指代。"""
    first = desk.submit(FIRST)
    latest = desk.submit(SECOND)
    desk.desk.accepted(first["task_id"], plan_turn(FIRST))
    assert desk.run(desk.work.plan(CANCEL)).status == "cancelled"
    assert latest["control"] == "cancel" and first["control"] is None


def test_missing_acknowledgement_is_not_proof_of_non_submission(desk, monkeypatch):
    """调度器在入库后异常，语音没有收到编号。不得假称已撤回，更不得改动前一笔。"""
    first = desk.submit(FIRST)
    submit = desk.manager.submit

    def ambiguous(*args, **kwargs):
        """保留实际入库效果，只让返回编号这一环失败。"""
        submit(*args, **kwargs)
        raise RuntimeError("合成回执丢失")

    monkeypatch.setattr(desk.manager, "submit", ambiguous)
    assert desk.run(desk.work.plan(SECOND)).status == "failed"
    outcome = desk.run(desk.work.plan(CANCEL))
    assert outcome.status == "needs_input" and "还没确认" in outcome.cloud
    assert not first["control"] and len(desk.manager.records) == 2
    desk.manager.phone_status.assert_not_called()


def test_reverse_publication_order_is_not_the_order_of_speech(desk):
    """早一项因准备材料而更晚受理时，最近那项仍由开口顺序决定。"""
    older = desk.work.plan(FIRST)
    latest = desk.submit(SECOND)
    assert desk.run(older).status == "queued"
    assert desk.run(desk.work.plan(CANCEL)).status == "cancelled"
    assert latest["control"] == "cancel"
    assert next(reversed(desk.manager.records.values()))["control"] is None


@pytest.mark.parametrize("request_text", ["取消刚才的表格", "请取消刚才做表格的任务"])
def test_table_authority_removed_with_unclaimed_delivery(desk, request_text):
    """本机表格的观察票与交办票同步失效，不残留二次读取许可。"""
    table = desk.work.plan("把画面里的菜单整理成表格")
    assert desk.work.may_read_table(table, claim=True)
    assert id(table) in desk.work.table_reads
    result = desk.run(desk.work.plan(request_text))
    assert desk.work.withdrawn(table) and "还没提交" in result.cloud
    assert id(table) not in desk.work.table_reads and not desk.work.may_read_table(table, claim=True)
    assert desk.run(table).status == "failed"
    desk.host.start_tasks.assert_not_called()


@pytest.mark.parametrize("word", ["停一下", "停止查询", "别查了", "他说取消刚才的查询", "不要取消查询",
                                 "取消刚才的查询？", STATUS, "刚刚那条后台任务结果我没听清，再说一遍", SECOND])
def test_uncertain_onset_cannot_authorize_a_control(desk, word):
    """任务外的停词、否定、转述、查询及新工作均不套用逆序控制澄清。"""
    task = desk.work.plan(FIRST)
    assert not desk.work.clarify_pending(word) and not desk.work.withdrawn(task)
    assert desk.run(task).status == "queued"


@pytest.mark.parametrize("words", [PAUSE, CANCEL, "继续后台任务"])
def test_uncertain_control_is_only_a_signed_clarification(desk, words):
    """前件转写未决时，澄清只可播报一次，不替前件选对象、撤销或登记任何目标。"""
    pending = desk.work.plan(FIRST)
    turn = desk.work.turn
    plan = desk.work.clarify_pending(words)
    assert plan.kind == "clarify" and not plan.scope and desk.work.turn == turn
    assert not desk.work.withdrawn(pending)
    result = desk.run(plan)
    assert result.status == "needs_input" and result.local == result.cloud and "没有更改" in result.local
    assert desk.run(plan).status == "failed"
    desk.host.start_tasks.assert_not_called()
    assert desk.run(pending).status == "queued"


@pytest.mark.parametrize("mode", ["switch", "reconnect", "desk"])
def test_old_control_and_issue_cannot_migrate_after_revocation(desk, mode):
    """跨模型、换连接或重建授权，均不能拿旧票控制新工作台上的同类任务。"""
    row = desk.submit(FIRST)
    old, control = desk.work, desk.work.plan(CANCEL)
    pending = desk.work.plan(SECOND)
    if mode == "switch":
        desk.host.brain_model = CLOUD_MODELS[0]
        assert old.plan(CANCEL) is None
        desk.host.brain_model = MODEL
    elif mode == "reconnect":
        old.close()
    else:
        desk.desk.close()
    for plan in (pending, control):
        assert desk.run(plan).status == "failed"
    if mode != "desk":
        old.close()
        desk.work = desk.desk.open()
        assert desk.run(desk.work.plan(CANCEL)).status == "needs_input"
    assert row["status"] == "queued" and not row["control"]
    desk.manager.phone_status.assert_not_called()


@pytest.mark.parametrize("stage", ["startup", "before_store", "after_check"])
@pytest.mark.parametrize("words,expected", [(CANCEL, "cancelled"), (PAUSE, "paused")])
def test_retraction_while_submit_is_being_published(desk, monkeypatch, stage, words, expected):
    """在启动、最后许可检查前、检查后到写入前依次卡住发布线程，核对取消只影响本次委托。"""
    old = desk.submit(FIRST, running=True)

    async def run():
        """任务持锁时仍可听清撤回。若已越过最后检查，等本笔实际编号返回，再控制这一项。"""
        loop = asyncio.get_running_loop()
        entered, release = asyncio.Event(), threading.Event()
        obj, attr = {"startup": (desk.host, "start_tasks"), "before_store": (desk.manager, "check_capacity"),
                     "after_check": (desk.manager.store, "create")}[stage]
        original = getattr(obj, attr)

        def barrier(*args, **kwargs):
            """只阻塞工作线程一次。暂停期间没有任务持久文件或语音授权逃离隔离目录。"""
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(3)
            return original(*args, **kwargs)

        monkeypatch.setattr(obj, attr, barrier)
        pending = desk.work.plan(SECOND)
        prior = asyncio.create_task(desk.work.run(pending, PhoneGuard()))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            control = desk.work.plan(words)
            assert desk.work.withdrawn(pending)
            result = asyncio.create_task(desk.work.run(control, PhoneGuard()))
        finally:
            release.set()
        initial, outcome = await asyncio.wait_for(asyncio.gather(prior, result), 3)
        assert initial.status == "failed"
        assert old["control"] is None and old["status"] == "running"
        if stage == "after_check":
            assert len(desk.manager.records) == 2 and outcome.status == expected
            newest = next(reversed(desk.manager.records.values()))
            assert "南京" in newest["request"] and newest["status"] == expected
            assert desk.manager.phone_status.call_args.args[0] == newest["task_id"]
            assert not desk.work.withdrawn(pending)
        else:
            assert len(desk.manager.records) == 1 and outcome.status == "needs_input"
            assert "还没提交" in outcome.cloud
            desk.manager.phone_status.assert_not_called()

    asyncio.run(run())


@pytest.mark.parametrize("phrase", ["刚才那条查询取消吧", "取消上一笔天气查询", "请把这一次查询取消"])
def test_specific_latest_query_in_two_active_jobs(desk, phrase):
    """带明确撤销动词的最近一笔查询，不能按正在运行、排队等偶然状态改选目标。"""
    first = desk.submit(FIRST, running=True)
    last = desk.submit(SECOND)
    assert desk.run(desk.work.plan(phrase)).status == "cancelled"
    assert last["status"] == "cancelled" and first["status"] == "running" and not first["control"]


@pytest.mark.parametrize("phrase", [
    "我说错了，先别查了。", "我刚刚报错了，先不用查了", "刚才那条不用查了",
    "你先别查南京的天气了", "刚才的天气查询不用查了", "这次查询别再查了",
])
def test_spontaneous_correction_only_consumes_unpublished_query(desk, phrase):
    """非正式改口可以防止未提交查询入库，但不执行后台控制。"""
    old = desk.submit(FIRST, running=True)
    offer = desk.work.plan(SECOND)
    plan = desk.work.plan(phrase)
    assert plan.scope == ("control", "withdraw") and desk.work.withdrawn(offer)
    answer = desk.run(plan)
    assert answer.status == "cancelled" and answer.local == answer.cloud and "撤回" in answer.local
    assert desk.run(offer).status == "failed"
    assert old["status"] == "running" and not old["control"] and len(desk.manager.records) == 1
    desk.manager.phone_status.assert_not_called()


@pytest.mark.parametrize("condition", [
    "wrong_city", "not_query", "newer", "submitted", "cross_session", "expired", "publishing", "reversed",
])
def test_correction_does_not_change_other_background_tasks(desk, condition):
    """同城已提交、另一件制件、过期、发布中和转写乱序均不允许用改口替代明确后台控制。"""
    old = desk.submit(FIRST, running=True)
    current = desk.work
    original = current.plan(REPORT if condition == "not_query" else SECOND)
    pending = desk.desk.claims.latest[""]
    text = "你先别查南京的天气了"
    if condition == "wrong_city":
        text = "你先别查北京的天气了"
    if condition == "newer":
        current.plan(REPORT)
    if condition == "submitted":
        assert desk.run(original).status == "queued"
    if condition == "expired":
        pending.offered -= 60
    if condition == "publishing":
        pending.publishing = True
    if condition == "cross_session":
        current = desk.desk.open()
    try:
        change = current.clarify_pending(text) if condition == "reversed" else current.plan(text)
        reply = asyncio.run(current.run(change, PhoneGuard()))
        assert reply.status == "needs_input" and valid_cloud_line(reply.cloud)
        assert not desk.work.withdrawn(original) and not pending.withdrawn
        assert old["status"] == "running" and not old["control"]
        desk.manager.phone_status.assert_not_called()
    finally:
        if current is not desk.work:
            current.close()


@pytest.mark.parametrize("phrase", [
    "先别查了", "算了", "他让我先别查南京的天气了", "我说错了，先别查了吗", "刚才那条不用查了？",
    "我的意思是我说错了，先别查了", "刚才那条不用查了，只读价格", "‘刚才那条不用查了’", "不用查天气",
    "刚才不用查了", "明天你先别查南京的天气了", "你先别查南京的天气了，改查南京的时间",
])
def test_discussion_does_not_withdraw_pending_request(desk, phrase):
    """模糊停词、后台谈话、附加指令和整句引用不改变未签收任务。"""
    pending = desk.work.plan(SECOND)
    action = desk.work.plan(phrase)
    assert not desk.work.withdrawn(pending) and (action is None or action.kind != "control")
    desk.manager.phone_status.assert_not_called()
