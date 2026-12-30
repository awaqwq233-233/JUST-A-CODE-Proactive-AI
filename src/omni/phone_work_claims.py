"""按语音交办次序限定任务控制。只留类别、临时票据的弱引用和实际受理后的编号。"""

from dataclasses import dataclass, field
import threading
import time
import weakref

from .phone_task_language import draft_query, task_request


@dataclass(eq=False, repr=False)
class Submission:
    """从一次口头交办到后台接单的短期状态。发布区间以外的变更均在收件箱锁内完成。"""

    owner: object = None
    source: object = None
    identifier: str | None = None
    withdrawn: bool = False
    publishing: bool = False
    uncertain: bool = False
    settled: threading.Event = field(default_factory=threading.Event)
    offered: float = field(default_factory=time.monotonic)

    def withdraw(self):
        """在最后一次入库检查前使原凭据失效。已进入发布区的唯一结果由提交线程确认。"""
        if not self.identifier and not self.settled.is_set():
            self.withdrawn = True
            if not self.publishing:
                self.settled.set()

    def finish(self, identifier=None):
        """只关联本次提交返回的标识。发布失败也保留占位，避免回退到其他同类任务。"""
        self.identifier = identifier
        self.publishing = False
        self.settled.set()


@dataclass(frozen=True, repr=False)
class Control:
    """在接到控制原句时固定对象。空目标不得在稍后改选新任务或上一个同名任务。"""

    identifier: str | None = None
    pending: Submission | None = None


class WorkClaims:
    """随同一工作台授权存活。只为每个受限类别和泛称各保留最后一项，操作由收件箱锁串行。"""

    def __init__(self):
        """不保留原话、图片或任务内容；同一条委托的多个类别共享一个发布状态。"""
        self.latest = {}

    def offer(self, owner, plan, topics):
        """按正式签发次序登记。发布回执反序返回时不得交换两份委托。"""
        item = Submission(owner, weakref.ref(plan) if plan is not None else None)
        self.latest[""] = item
        for topic in topics:
            self.latest[topic] = item
        return item

    def accepted(self, identifier, plan, topics, item=None):
        """既支持本次签发的票，也支持工作台直接登记的既有任务。"""
        if item is None:
            prior = self.latest.get("")
            if prior and prior.source and prior.source() is plan and plan is not None:
                item = prior
            else:
                item = self.offer(None, None, topics)
        item.finish(identifier)

    def _draft(self, plan, topic, owner):
        """口头纠正仅作用于同一连接中刚交办、尚未进入发布区的那一句。地名必须与原问题完全一致。"""
        item = self.latest.get(topic)
        if (owner is None or not item or item is not self.latest.get("") or item.owner is not owner
                or item.publishing or item.settled.is_set() or item.identifier or item.uncertain
                or not 0 <= time.monotonic() - item.offered <= 15 or not item.source):
            return Control()
        original, change = item.source(), draft_query(plan.text)
        if not change or not original or original.kind != "web":
            return Control()
        if change["place"]:
            from src.tools.phone_weather import weather_place
            if weather_place(original.scope[1]) != change["place"]:
                return Control()
        item.withdraw()
        return Control(pending=item)

    def capture(self, plan, states, topics, owner=None):
        """先匹配说话人给出的类别与状态。无状态限定时，待受理的同类项挡住更早的任务。"""
        request = task_request(plan.text)
        if request.action == "withdraw" and plan.scope == ("control", "withdraw"):
            return self._draft(plan, request.topic, owner)
        if request.action not in {"cancel", "pause", "resume", "status"} or plan.scope != ("control", request.action):
            return Control()
        matches = [key for key, state in states.items()
                   if (not request.state or request.state == state)
                   and (not request.topic or request.topic in topics.get(key, ()))]
        recent = None if request.state else self.latest.get(request.topic)
        if recent and not recent.identifier:
            if owner is not None and recent.owner is owner and (request.reference != "history" or not matches):
                if request.action in {"cancel", "pause"}:
                    recent.withdraw()
                return Control(pending=recent)
            return Control()
        if recent and recent.identifier not in states:
            # 工作台删除、撤回或淘汰了这一项，不能把更早的同名项重新解释成“刚才的”。
            return Control()
        if not matches:
            return Control()
        if request.reference == "latest" or len(matches) == 1:
            return Control(recent.identifier if recent else matches[-1])
        if request.reference == "history":
            return Control()
        if request.action == "status":
            if request.reference == "current" and not request.state:
                live = [key for key in matches if states[key] in {"running", "publishing", "queued"}]
                if live:
                    return Control(live[0] if len(live) == 1 else None)
            return Control(None if request.topic or request.state else matches[-1])
        candidates = {"pause": {"queued", "running"}, "resume": {"paused"},
                      "cancel": {"queued", "running", "paused", "needs_input"}}
        valid = [key for key in matches if states[key] in candidates[request.action]]
        if len(valid) != 1 or recent and recent.identifier != valid[0] and request.reference != "current":
            return Control()
        return Control(valid[0])
