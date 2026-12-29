"""历史任务和当前任务并行时，状态问题不能变成控制指令。全程使用内存记录。"""

import asyncio
from types import SimpleNamespace

import pytest

from src.brain.model_config import MODEL
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_plan import control_filters, plan_turn
from src.omni.phone_work import PhoneDesk


@pytest.mark.parametrize("word", ["暂停", "恢复", "取消", "停止", "终止"])
@pytest.mark.parametrize("question", [
    "之前的任务{}了", "上次的报告{}吗？", "之前的工作{}了没", "刚才的任务是不是{}了？",
    "查一下上一项任务有没有{}", "之前的任务没{}吧", "后台任务已经{}了吗",
])
def test_state_predicates_never_issue_commands(word, question):
    """不管转写有没有标点，询问动作是否发生都只读，不消耗动作授权。"""
    plan = plan_turn(question.format(word))
    assert plan and plan.scope == ("control", "status")
    assert control_filters(plan.text)[1] == ""


@pytest.mark.parametrize("question, expected", [
    ("刚才我交给你的报告现在进展怎么样了", ("报告", "")),
    ("我之前让你做的那份文档搞定没", ("文档", "")),
    ("之前暂停的天气查询到哪一步了？", ("天气查询", "paused")),
    ("帮我查一下已经完成的报告的状态", ("报告", "completed")),
    ("上次失败的任务有结果了吗", ("", "failed")),
    ("之前取消的任务状态", ("", "cancelled")),
    ("现在运行中的表格任务进展如何了", ("表格", "running")),
    ("恢复过的任务之前暂停了吗", None),
    ("排队中的系统状态报告现在怎么样", ("系统报告", "queued")),
    ("查查之前的 report 完成了吗", ("报告", "")),
    ("上一个 task 还在 running 吗", ("", "")),
    ("帮我看看 paused 的 job 进度", ("", "paused")),
    ("之前的报告 done 了没", ("报告", "")),
    ("正在进行的任务还要多久", ("", "running")),
    ("上一项工作做到哪儿了", ("", "")),
    ("刚才那项后台工作现在什么情况", ("", "")),
    ("上次的天气报告有结果了吗", ("天气报告", "")),
    ("上次查的天气有结果吗", ("天气", "")),
    ("我让你做的任务到第几步了", ("", "")),
    ("上次我交给你的活儿有进展了吗", ("", "")),
    ("刚才我交代你的事进度如何", ("", "")),
    ("你是不是暂停了之前的任务", ("", "")),
    ("现在还在做刚才那份报告吗", ("报告", "")),
    ("问下咱们刚才那个任务做到哪了", ("", "")),
    ("上次的报告呢", ("报告", "")),
    ("先前的任务取消", ("", "")),
    ("先前报告暂停", ("报告", "")),
    ("之前那个任务到底成没成", ("", "")),
    ("请问这个任务取消了？", ("", "")),
    ("能告诉我上回的系统报告是不是做好了", ("系统报告", "")),
    ("你查一下之前我交代你写的任务有没弄好", ("", "")),
    ("我交代给你的那件事不是完成了吗", ("", "")),
])
def test_read_only_targets(question, expected):
    """只把名词前的状态当作筛选条件，不能要求被询问的状态已经为真。"""
    plan = plan_turn(question)
    if expected is None:
        assert plan is None or plan.kind == "clarify"
        return
    assert plan and plan.scope == ("control", "status")
    assert control_filters(question) == expected


@pytest.mark.parametrize("utterance", [
    "暂停", "继续", "停一下", "继续说下去", "接着讲", "我在想要不要继续工作",
    "任务这个词是什么意思", "电视里说取消后台任务", "不要取消上一项任务",
    "我只是说报告写得不错", "如果暂停后台任务，数据会保留吗",
    "复述一下这句话，取消上一个任务", "我昨天自己写了一份进度报告",
    "结束查询", "停止查询", "别查了",
])
def test_foreground_and_mentions(utterance):
    """前台停止和继续、普通叙述、否定及引用没有调度权。"""
    assert plan_turn(utterance) is None


@pytest.mark.parametrize("words", [
    "取消任务？", "是否要恢复现在的任务", "任务暂停还是取消", "取消之前的任务了吗",
    "取消那个任务吗", "查一下 task 有没有被 cancel", "后台任务有没有被停止",
])
def test_ambiguous_and_past_requests_do_not_dispatch(words):
    """超出本会话可定位范围时不能发起网页检索，也不能操作一项碰巧在运行的任务。"""
    plan = plan_turn(words)
    assert plan and (plan.kind == "clarify" or plan.scope == ("control", "status"))


@pytest.mark.parametrize("words", [
    "查一下上周的报告进展", "查一下昨天后台那项任务的进度",
    "查下上次连接里那个任务有没有被取消", "上上个任务做完了吗",
    "查一下之前第一份报告是不是暂停了", "取消上周的任务", "先暂停昨天的文档",
    "查一下今天的报告现在怎么样", "查询今天我让你做的报告的进度",
    "查一下上午让我整理的表格有结果没", "查询今天早上那份文档状态",
    "搜一下昨天交办的事情进度", "上网查一下昨天下午的表格完成了吗",
    "查一下昨天我交给你的事做完了吗", "帮我搜索一下昨天我交代你的活有没有办好",
    "查询现在正在做的表格能恢复吗", "帮我查一下昨天那份报告不是暂停了吗",
])
def test_unresolved_history_does_not_reuse_a_task(words):
    """仅存相对顺序，无法解析日期或第几项时不得改查最近任务，也不得重新创建报告。"""
    plan = plan_turn(words)
    assert plan and plan.kind == "clarify"


@pytest.mark.parametrize("words", [
    "查一下昨天的赛事结果", "帮我查询今天的天气再把查询结果写成一份报告",
    "任务管理器的工作原理", "帮我查下这个软件的任务管理器怎么样",
])
def test_new_public_queries_are_not_task_state_checks(words):
    """时间、查询、工作等常用词不能单独触发历史任务语法。"""
    from src.omni.phone_task_language import task_request
    assert not task_request(words).action


@pytest.mark.parametrize("words, action, topic, state", [
    ("暂停当前任务", "pause", "", ""),
    ("请把刚才的报告暂停一下", "pause", "报告", ""),
    ("请先挂起那项查询", "pause", "查询", ""),
    ("把后台任务先停一停", "pause", "", ""),
    ("继续执行现在这个任务", "resume", "", ""),
    ("请接着做之前的任务", "resume", "", ""),
    ("接着处理刚才暂停的文档", "resume", "文档", "paused"),
    ("请把暂停中的 report 恢复", "resume", "报告", "paused"),
    ("把排队中的查询取消吧", "cancel", "查询", "queued"),
    ("取消刚才暂停的任务", "cancel", "", "paused"),
    ("终止正在处理的工作", "cancel", "", "running"),
    ("请帮我停止那项后台任务", "cancel", "", ""),
    ("先 pause 之前的 report", "pause", "报告", ""),
    ("resume 上一项任务", "resume", "", ""),
    ("cancel 后台正在排队的 job", "cancel", "", "queued"),
    ("先前那份报告先暂停", "pause", "报告", ""),
    ("之前的任务帮我恢复", "resume", "", ""),
    ("上次的工作先取消", "cancel", "", ""),
])
def test_clear_task_commands(words, action, topic, state):
    """有完整命令和工作对象时保留实际权限、目标类别及目标状态。"""
    plan = plan_turn(words)
    assert plan and plan.scope == ("control", action)
    assert control_filters(words) == (topic, state)


class MemoryQueue:
    """只记录同一授权下的查询，不会启动调度、创建文件或访问模型。"""

    def __init__(self):
        """给两个连续有交付的任务和一个仍运行的任务分配固定顺序。"""
        self.calls = []
        host = SimpleNamespace(brain_model=MODEL, start_tasks=lambda: self)
        self.desk = PhoneDesk(host)
        self.work = self.desk.open()

    def add(self, name, task, status):
        """通过实际收件箱登记分类和状态，通知文本只使用合成内容。"""
        self.desk.accepted(name, plan_turn(task))
        self.desk.event(status, {"task_id": name, "phone_session": self.desk.session,
                                 "answer": "一条合成说明。", "status": status})

    def phone_status(self, key, session, action="status", *, expected_state=""):
        """记录动作和限定，检查会话。任何误控制都会留在调用顺序中。"""
        self.calls.append((key, action, expected_state, session))
        return {"status": self.desk.states[key], "answer": "一条合成说明。"}

    def ask(self, text):
        """运行一次真实签发和取回，保留短时重连时的授权边界。"""
        plan = self.work.plan(text)
        assert plan and plan.kind in {"control", "clarify"}
        return asyncio.run(self.work.run(plan, PhoneGuard()))


@pytest.mark.parametrize("reconnect", [False, True])
def test_query_of_earlier_job_never_retracts_another_receipt(reconnect):
    """一条耳机通知正待播时查询另一项工作，不能错撤通知或干扰正在处理的任务。"""
    queue = MemoryQueue()
    queue.add("heard", "请联网查询长江水位", "completed")
    queue.add("wanted", "帮我生成一份城市绿化报告", "completed")
    queue.add("live", "写一份山区通勤报告", "running")
    held = queue.work.next_report()
    assert held and queue.work.report_current(held.cloud)
    if reconnect:
        queue.work.close()
        queue.work = queue.desk.open()
    reply = queue.ask("之前已完成的报告状态怎么样？")
    assert reply.status == "completed"
    assert queue.calls == [("wanted", "status", "completed", queue.desk.session)]
    assert queue.work.report_current(held.cloud)
    assert queue.work.next_report() is None
    assert queue.desk.states["live"] == "running"


@pytest.mark.parametrize("words", ["之前的任务取消了？", "取消之前的任务", "上次的报告状态", "暂停之前的报告"])
def test_vague_history_requires_a_unique_match(words):
    """模糊历史有多项候选，不能只凭最近一项可操作就把已经完成的工作换成另一项。"""
    queue = MemoryQueue()
    queue.add("older", "整理一份出行报告", "completed")
    queue.add("newer", "帮忙生成一份会议报告", "running")
    assert queue.ask(words).status == "needs_input"
    assert not queue.calls and tuple(queue.desk.reports) == ("older",)


def test_new_authorization_cannot_access_previous_ledger():
    """旧授权的工作绝不能从新会话查到，明确指定不存在的状态也不能挪用其他工作。"""
    old, current = MemoryQueue(), MemoryQueue()
    old.add("foreign", "整理一份会议报告", "completed")
    current.add("local", "整理一份会议报告", "running")
    current.desk.event("completed", {"phone_session": old.desk.session, "task_id": "foreign"})
    assert current.ask("查一下上次已完成的报告进度").status == "needs_input"
    assert not current.calls and list(current.desk.states) == ["local"]
    assert old.work.next_report() is not None
