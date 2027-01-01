"""两条实时语音共用的任务入口。前台播放可撤回，后台任务只接受指向它的明确控制。"""

import asyncio
from collections import Counter, OrderedDict
from concurrent.futures import Future
from contextlib import nullcontext
from dataclasses import dataclass, replace
from hashlib import sha256
import re
import threading
import time
import unicodedata
from uuid import uuid4

from src.brain.model_config import CLOUD_MODELS, LOCAL_MODELS
from src.brain.agent.boundary import AgentRefused
from .phone_plan import clarification, control_filters, immediate_reading, plan_turn, selected_material
from .phone_receipt import (SEARCH_QUEUED, WORK_QUEUED, CloudLine, Receipt, failure, observation, public_observation,
                            receipt)
from .phone_work_claims import Control, Submission, WorkClaims
from .phone_report_audio import ReportSlot
from .phone_task_language import draft_query, task_request


class _MissingSelection(AgentRefused):
    """引用了尚未提供的资料或未选中的授权对象，不在后台生成空白任务。"""


_ACTION_TARGET = re.compile(r"(?:我?(?:已)?授权的(?:目录|文件|应用|窗口|网站)|当前窗口)")


def _uses_material(text):
    """引用用户实际提供的材料才领件。泛谈数据、文件格式或查公开资料不会消耗附件。"""
    text = re.sub(r"\s", "", text)
    # “修改授权的文件”指工作目录中的目标，只有另行提到附件等内容时才领取资料。
    if _action_keys(text):
        text = _ACTION_TARGET.sub("", text, count=1)
    return selected_material(text) or bool(re.search(
        r"(?:根据|把|将|读取|整理|汇总|分析)(?:这|那)份材料|"
        r"(?:从|根据|读取|列出|找出|提取|筛选|计算|对比|汇总|比较)\s*(?:这|那|我选的|选中的)?"
        r"(?:[一二两三四五\d](?:张|份|个))?\s*(?i:csv|excel|xlsx?|word|docx?|pdf|工作簿|工作表)\s*(?:文件|表格)?\s*(?:中|里|内)|"
        r"(?:这|那)(?:一|两|几|三|四)?(?:份|个|张|些)?\s*(?i:csv|excel|xlsx?|word|docx?|pdf)(?![a-zA-Z0-9])|"
        r"(?:我|刚才|刚刚|之前|已经|本次)(?:刚才|刚刚|已经)?(?:提供|选择|选好|选中|选的|粘贴|贴上|给你|提交)|"
        r"(?:选中|选好|选择|提供|粘贴|添加|上传)的(?:这|那|资料|文件|附件|表格|数据|文档|内容|文字|文本)|"
        r"(?:这|那)(?:一|两|几|三|四)?(?:份|个|段|批|张|些)?(?:资料|附件|文件|表格|电子表|报告|文档|文本|数据|目录|工作簿)|"
        r"(?:读|读取|把|将|根据|从|核对|整理|分析|对比|汇总|比较)(?:一下)?(?:我的|所选|这两份|两个|两份)?(?:附件|输入文件|粘贴内容)", text))


def _action_keys(text):
    """仅领取本句点明的授权对象。描述材料中的编辑记录、点击率等不需要操作授权。"""
    target = _ACTION_TARGET.pattern
    verb = r"(?:操作|修改|编辑|填写|点击|输入|运行测试|执行测试)"
    prefix = r"^(?:请你?|帮我|给我|麻烦你?|能不能|你能|可以|先|现在|在|对|把|将|到){0,6}"
    key = re.sub(r"\s", "", text)
    if re.search(r"的(?:步骤|流程|原因|方式|方法|用途|作用|风险|注意事项|教程)|(?:结果|效果)如何|会怎样|怎么做", key):
        return ()
    clause = re.match(prefix + r"(?:" + verb + r"(?:一下)?" + target + r"|" +
                      target + r"(?:里|中|内|上|下|里面|中帮我|上帮我)?(?:请|帮我|给我)?" +
                      verb + r"(?!(?:的)?(?:率|器|记录|历史|方法|说明(?!文件|文档)|教程|次数|时间)))", key)
    if not clause:
        return ()
    if "网站" in clause[0]:
        return ("origins",)
    if re.search("应用|窗口", clause[0]):
        return ("apps",)
    return ("workspace", "runtimes" if "测试" in clause[0] else "edit")


def _local_delivery(line, confirmed):
    """文件已核验后省去开场称呼、文件名和来源编号，保留完整结论。私有文字永不进入云端摘要。"""
    from src.tools.phone_research import can_relay
    line = re.sub(r"^(?:b\s*o\s*s\s*s|老板|主人)[,，！!。]\s*", "", line, flags=re.I)
    line = re.sub(r"^已(?:生成|创建|导出)(?:表格|文档|文本|电子表格|演示文稿)?文件[「《][^」》\r\n]{1,80}[」》]。", "", line)
    line = re.sub(r"^(?:依据|根据|据)(?:资料|来源)?[STFV]\d{1,3}\s*[:：]\s*", "", line)
    # “清单.xlsx已生成，包含三项”在扩展名和汉字间没有 Unicode 单词边界。
    # 只移除已确认的开头交付句，后续的限制、范围或实质结论全部保留。
    line = re.sub(r"^(?:文件\s*)?[\w -]{1,60}\.(?:docx|xlsx|csv|txt|pptx)\s*"
                  r"已(?:经)?(?:成功)?(?:生成|创建|导出|保存|写入)(?:完毕|完成)?[，,。]?\s*", "", line, flags=re.I)
    line = re.sub(r"(已(?:经)?(?:生成|创建|导出|保存)(?:表格|文档|文件|报告|电子表格|演示文稿)(?:文件)?)"
                  r"[「《“][^」》”\r\n]{1,80}\.(?:docx|xlsx|csv|txt|pptx)[」》”]", r"\1", line, flags=re.I)
    # 只移除整对括号中的单一文件名，括号外的税费、折扣等条件必须一起朗读。
    line = re.sub(r"((?:表格|文档|文件|报告|电子表格|演示文稿)已(?:经)?(?:生成|创建|导出|保存))"
                  r"[（(][\w .-]{1,80}\.(?:docx|xlsx|csv|txt|pptx)[）)]", r"\1", line, flags=re.I)
    line = re.sub(r"((?:依据|根据|来自)(?:粘贴文本|资料|来源|输入文件))[STFV]\d{1,3}(?=[，,。（(]|$)", r"\1", line)
    if "表格" in confirmed:
        # 文件类型已有实物回读。只消去独立成句的重复交付词，数量、核算范围和例外原样朗读。
        line = re.sub(r"^(?:(?:菜单|工具清单|物品清单|商品清单|清单|数据|统计)(?:表格?)?|电子表格|表格)"
                      r"已(?:经)?(?:成功)?(?:整理成(?:电子)?表格|整理完成|整理好|生成|创建|导出|保存)"
                      r"(?:[，,。：:]\s*|$)", "", line)
        line = re.sub(r"^已(?:经)?(?:成功)?整理成(?:电子)?表格(?:[：:，,。]\s*|$)", "", line)
    line = line.strip()
    if not line or re.search(r"[#*/]|(?i:\.(?:docx|xlsx|csv|txt|pptx)(?![a-z0-9]))", line) or not can_relay(line):
        return confirmed
    # 用户听到的页数来自最终文件回读，不能以模型的完成宣称或页数估计覆盖它。
    if "页演示文稿" in confirmed and re.search(
            r"[零〇一二两三四五六七八九十百\d]\s*页|幻灯片|演示文稿|ppt|powerpoint|已(?:经)?(?:生成|导出|做好|保存)", line, re.I):
        return confirmed
    # 不从自由回答中截取金额或删掉紧跟在首句后的条件，保留全部结论和完整交付提示。
    if re.search(r"已(?:经)?(?:生成|导出|创建|写入|保存)|已(?:经)?(?:做|写|整理)好", line):
        return line if len(line) <= 112 else confirmed
    combined = confirmed + line
    return combined if len(combined) <= 112 and can_relay(combined) else confirmed


_INVITATION = re.compile(
    r"(?:^|[，,。：:！!；;])(?:接下来|现在|那|另外|对了|还|再|那么|今天){0,3}(?:"
    r"(?:要不要|需不需要|想不想|愿不愿意)(?:我|再|继续|聊|换|一起|试|了解|听|看看|问|知道|说说|查|咨询|购买)|"
    r"(?:还有|有没有)什么(?:问题|想|需要|可以帮)|不如(?:咱们|我们|接着|再)|请问|想了解更多|"
    r"(?:我|还是)(?:还|再|也|想再)?(?:想问|想知道你|问你|想请教)|"
    r"(?:你|您)?(?:还|接下来|现在|今天|是否|会不会){0,3}(?:想|希望|有兴趣|愿意|需要)"
    r"(?:我|让我|知道|了解|问|听|咨询|聊|说说|换|更多|继续|试试|讨论|谈谈|帮助|说什么|做什么)|"
    r"(?:还有|还有没有|还有哪些|还有什么).{0,20}(?:你|您)(?:还)?(?:想|感兴趣|需要)|"
    r"(?:我们|咱们|我(?:们)?可以|让我们)(?:要不要|再|继续|接着|来|换个|换一个){0,3}(?:聊|讨论|谈谈|换个话题)|"
    r"(?:你|您)?(?:要不要|需要|想让)(?:我|帮忙)|(?:请|可以)(?:告诉我|继续问我)|"
    r"欢迎(?:来到|访问|咨询|关注|继续|提问|联系)|如果(?:你|您)(?:愿意|想|需要|感兴趣).{0,16}(?:我|可以继续|欢迎|请问))"
    r"|(?:您|你)?(?:还想|需要|要|想)(?:我帮|我再|我继续|让我|知道更多|了解更多)"
    r"|(?:wouldyou(?:like|want)|doyou(?:need|want|haveany)|can(?:i|we)(?:help|continue)|shall(?:i|we))",
    re.I)


def _statement(line):
    """通知只保留完整陈述。遇到追问后还有正文时放弃摘录，避免删掉金额、例外或限定。"""
    if not isinstance(line, str) or not 1 <= len(line) <= 145:
        return ""
    good = []
    invitation = False
    for sentence in re.split(r"(?<=[。！？!?])|(?<=\.)(?=\s)", line.strip()):
        key = re.sub(r"\s+", "", unicodedata.normalize("NFKC", sentence))
        if not key:
            continue
        if (key.endswith("?") or re.search(r"(?:[吗嘛]|(?<!什)么)[。.!]?$", key) or _INVITATION.search(key)):
            invitation = True
            continue
        if invitation:
            return ""
        good.append(sentence)
    return "".join(good).strip() if invitation else line.strip()


def _brief(state, detail):
    """后台结果只读程序生成的短摘要。自由任务文字仅能在本机阅读或播报。"""
    from src.tools.phone_research import can_relay
    if state == "paused" and detail.get("auto_pause") in ("budget", "saved"):
        explanation = ("后台任务的预算已用完，进度已保存。可以在任务中心延长预算。"
                       if detail["auto_pause"] == "budget" else "后台任务暂时无法继续，进度已保存。请在任务中心查看。")
        return receipt(state, explanation, public=True)
    result = detail.get("phone_summary")
    if state == "failed" and isinstance(result, dict) and result.get("kind") == "forecast":
        from src.tools.phone_weather import FORECAST_FAILURES
        if isinstance(result.get("answer"), str) and result["answer"] in FORECAST_FAILURES:
            return receipt(state, result["answer"], public=True)
    if (state == "failed" and isinstance(result, dict) and result.get("kind") == "public_search"
            and result.get("answer") in {"我换了关键词，没查到与这次问题相符的公开资料。", "没查到与这次问题相符的公开资料。"}):
        return receipt(state, result["answer"], public=True)
    if (state in {"completed", "partial"} and detail.get("report", detail.get("path"))
            and isinstance(result, dict) and result.get("kind") == "delivery" and can_relay(result.get("answer"))):
        spoken = receipt(state, _statement(result["answer"]), public=True)
        # 私人材料只能在本机播报短回答，云端只得知交付格式。
        line = detail.get("answer", "").strip()
        if result.get("private") and state == "completed" and can_relay(line) and not re.search(r"[#*/]", line):
            local = _local_delivery(_statement(line), spoken.local)
            amount = result.get("local_total")
            if (local == spoken.local and isinstance(amount, str)
                    and re.fullmatch(r"表内金额合计-?\d{1,7}(?:\.\d{1,2})?元。", amount)
                    and not re.search("不含|另计|税|优惠|估算|预计|未计|折扣|运费|未含|大约|暂计", line)):
                local += amount
            return replace(spoken, local=local)
        return spoken
    if (state in {"completed", "partial"} and isinstance(result, dict)
            and result.get("kind") in {"forecast", "system", "public_search"}):
        if result["kind"] == "public_search" and not can_relay(result.get("answer")):
            return receipt(state)
        return receipt(state, _statement(result.get("answer")), public=True)
    if state in {"completed", "partial"}:
        line = detail.get("answer", "").strip()
        if can_relay(line) and not re.search(r"[#*/]", line):
            return receipt(state, _statement(line))
    return receipt(state)


def _topics(plan):
    """只为已接单任务留下可用于语音指代的类别，不保存题目、文件名、地点或图像。"""
    from src.brain.agent.phone_delivery import required_files
    from src.brain.agent.weather_document import phone_document_query
    from src.tools.phone_weather import weather_request
    labels = set()
    outputs = required_files(plan.text)
    if plan.kind == "system":
        labels.update(("报告", "文档", "系统报告"))
    elif outputs:
        if outputs & {".xlsx", ".csv"}:
            labels.add("表格")
        if ".pptx" in outputs:
            labels.add("演示文稿")
        if outputs - {".xlsx", ".csv", ".pptx"}:
            labels.add("文档")
            if "报告" in plan.text:
                labels.add("报告")
    elif plan.kind == "web" or plan.lookup:
        labels.add("查询")
    if plan.kind == "web" and weather_request(plan.scope[1]):
        labels.update(("天气", "天气预报", "天气查询", "天气预报查询"))
    if outputs and phone_document_query(plan.text):
        labels.update(("天气", "天气预报", "天气报告", "天气预报报告", "报告"))
        for kind in ("表格", "文档"):
            if kind in labels:
                labels.update(("天气" + kind, "天气预报" + kind))
    return frozenset(labels)


@dataclass(slots=True, repr=False)
class _ReportPlayback:
    """同一授权内只记最后实际出声的版本。删除、过期后不倒退到更早的另一项任务。"""

    version: object = None


@dataclass(slots=True, repr=False)
class _ReportClaim:
    """持有签发的公开句、版本和本机摘要校验值，不保留连接、语音、工作台或私有正文。"""

    identifier: str
    when: float
    line: CloudLine
    status: str
    retried: bool
    playback: _ReportPlayback
    version: object
    local_digest: bytes
    active: bool = True
    _delivered: bool = False
    displayed: bool = False
    reserved: bool = False
    heard_before: bool = False
    revision: int | None = None
    prepared: object = None
    predecessor: object = None

    @property
    def delivered(self):
        """只有声卡交付过有效声音才算已经播放，合成、字幕、静音和排队都不计入。"""
        return self._delivered

    @delivered.setter
    def delivered(self, value):
        """只在首个有效样本交付时更新同一工作台的版本指针。回调不加锁、不复制音频。"""
        if value and not self._delivered:
            self._delivered = True
            self.playback.version = self.version

    def repeatable(self):
        """复述排队后仍须是最后出声的原版本，不能因复听而续期。"""
        return (self._delivered or self.heard_before) and self.playback.version is self.version and self.current()

    def current(self):
        """声卡只读单项状态和最初的有效期，不取任务锁、不遍历收件箱。"""
        return self.active and 0 <= time.monotonic() - self.when <= 240


def _announced(state, detail):
    """前台主动查到的结果与后台自动通知使用相同的状态范围。"""
    return (state in {"completed", "partial", "needs_input", "failed", "deferred", "no_answer"}
            or state == "paused" and detail.get("auto_pause") in ("saved", "budget"))


class PhoneDesk:
    """一次授权内的任务收件箱。设备短时重连不丢回执，另一次授权看不到上一轮的声音。"""

    def __init__(self, host, *, cloud_voice=False):
        """在连接外持有归属关系，不保留音画、不持有任务调度器的锁。"""
        self.host, self.cloud_voice = host, cloud_voice
        self.model = host.brain_model
        self.session = uuid4().hex
        self.closed = threading.Event()
        self.lock = threading.Lock()
        self.states, self.reports, self.offered = OrderedDict(), OrderedDict(), OrderedDict()
        self.removed = OrderedDict()
        self.versions = {}
        self.revisions = {}
        self.topics = {}
        self.claims = WorkClaims()
        self.playback = _ReportPlayback()

    def open(self):
        """为一个音画连接新建指令和指代空间，已受理任务由应用继续管理。"""
        return PhoneWork(self.host, cloud_voice=self.cloud_voice, desk=self)

    def close(self):
        """撤销语音授权并清除待播，不改动调度器中已经开始的任务。"""
        self.closed.set()
        with self.lock:
            for claim in self.offered.values():
                claim.active = False
            self.states.clear()
            self.reports.clear()
            self.offered.clear()
            self.removed.clear()
            self.versions.clear()
            self.revisions.clear()
            self.topics.clear()
            self.claims.latest.clear()
            self.playback.version = None

    def _withdraw(self, identifier):
        """持锁撤销同一版本的排队文字和播放资格，其他任务即使同文也不受影响。"""
        self.reports.pop(identifier, None)
        previous = self.offered.pop(identifier, None)
        if previous is not None:
            previous.active = False

    def _track(self, identifier, state):
        """保留最近任务和有限完成历史，避免全天运行导致内存持续增长。"""
        self.states[identifier] = state
        self.versions[identifier] = object()
        while len(self.states) > 64:
            # 调度器最多同时接受少量排队任务。久跑的任务不能被短查询的历史挤掉。
            ended = {"completed", "partial", "deferred", "failed", "cancelled", "no_answer"}
            waiting = {"paused", "needs_input"}
            expired = next((key for group in (ended, waiting) for key, value in self.states.items()
                            if value in group), next(iter(self.states)))
            self.states.pop(expired)
            self.versions.pop(expired, None)
            self.revisions.pop(expired, None)
            self.topics.pop(expired, None)
            self._withdraw(expired)

    def accepted(self, identifier, plan=None, *, submission=None):
        """处理 submit 返回之前回执已经到达的竞态，不能把已完成覆盖为已排队。"""
        topics = _topics(plan) if plan is not None else None
        with self.lock:
            if self.closed.is_set() or not identifier or identifier in self.removed:
                if submission:
                    submission.finish(identifier)
                return
            if submission is None and identifier in self.topics:
                # 重复到达的接单事件不能把较早的一项又写成最近交办的工作。
                return
            if identifier not in self.states:
                self._track(identifier, "queued")
            if identifier in self.states and topics is not None:
                self.topics[identifier] = topics
            self.claims.accepted(identifier, plan, topics or (), submission)

    def _accept_revision(self, identifier, revision):
        """持锁记录最新检查点。旧式无版本事件仅能更新未见过正式版本的任务。"""
        if type(revision) is not int or revision <= 0:
            return identifier not in self.revisions
        if revision < self.revisions.get(identifier, 0):
            return False
        self.revisions[identifier] = revision
        return True

    def event(self, state, detail):
        """调度线程只投递本次手机会话的终态，工具日志、重启恢复和 UI 任务不入队。"""
        identifier = detail.get("task_id")
        if not identifier or detail.get("phone_session") != self.session:
            return
        if state == "deleted":
            # 接单返回、浏览器清理或用户查进度可能比删除更晚到达，不能重新播出已经移除的结果。
            with self.lock:
                if self.closed.is_set():
                    return
                self.states.pop(identifier, None)
                self.versions.pop(identifier, None)
                self.revisions.pop(identifier, None)
                self.topics.pop(identifier, None)
                self._withdraw(identifier)
                self.removed[identifier] = None
                while len(self.removed) > 64:
                    self.removed.popitem(last=False)
            return
        stage = state == "stage_status"
        if stage:
            state = detail.get("stage_status")
            if state not in ("queued", "running"):
                return
        terminal = _announced(state, detail)
        if not terminal and state not in {"queued", "running", "publishing", "paused", "pausing", "cancelled", "cancelling"}:
            return
        message = _brief(state, detail) if terminal else None
        with self.lock:
            current = self.states.get(identifier)
            # 恢复消息可能早于暂停到达。只有明确较新的检查点可以跨过缺失的中间状态。
            revision = detail.get("phone_revision")
            previous = self.revisions.get(identifier)
            advanced = previous is not None and type(revision) is int and revision > previous
            refreshed = advanced and state in {"paused", "needs_input", "failed", "no_answer"}
            if (self.closed.is_set() or identifier in self.removed
                    or not self._accept_revision(identifier, revision)
                    or current is not None and detail.get("first_enqueue") is True
                    or current == state and not refreshed
                    or current in {"completed", "partial", "deferred", "cancelled"}
                    or current == "cancelling" and state in {"queued", "running"}
                    or current == "pausing" and state in {"queued", "running"} and not advanced
                    or current in {"running", "publishing"} and state == "queued" and not stage and not advanced):
                return
            self._track(identifier, state)
            self._withdraw(identifier)
            if message:
                self.reports[identifier] = time.monotonic(), message, None
                while len(self.reports) > 12:
                    self.reports.popitem(last=False)

    def _offer(self, identifier, when, report, *, retried=False, displayed=False, reserved=False):
        """持锁签出一份可撤销的前台或后台回执。只有声卡交付才更新最近一次听到的任务。"""
        claim = self.offered[identifier] = _ReportClaim(
            identifier, when, report.cloud, report.status, retried, self.playback, self.versions[identifier],
            b"" if self.cloud_voice else sha256(report.local.encode("utf-8")).digest(),
            displayed=displayed, reserved=reserved, revision=self.revisions.get(identifier))
        while len(self.offered) > 12:
            self.offered.popitem(last=False)[1].active = False
        return claim

    def check_report(self, identifier, version, report, revision):
        """主动查询先占用这一版本的通知。未听过的结果可归还，先前已听过的不会再自动播报。"""
        with self.lock:
            current = self.states.get(identifier)
            if (self.closed.is_set() or current is None or version is not self.versions.get(identifier)
                    or not self._accept_revision(identifier, revision)
                    or current in {"completed", "partial", "deferred", "cancelled"} - {report.status}):
                return None
            pending = self.reports.get(identifier)
            previous = self.offered.get(identifier)
            heard = previous is not None and previous.repeatable()
            now = when = time.monotonic()
            retried = reserved = False
            if current != report.status:
                # 查询可能比调度器的终态回调先到。接手通知，稍后的同状态事件不重复签发。
                self._track(identifier, report.status)
                reserved = True
            elif pending:
                when, _, returned = pending
                retried = bool(returned and returned.retried)
                reserved = not (returned and returned.delivered)
            elif previous:
                when, retried = previous.when, previous.retried
                reserved = previous.reserved and not previous.delivered
            if not 0 <= now - when <= 240:
                # 明确追问可以重新读取当前任务，但不能把过期的后台通知重新排队。
                when, reserved = now, False
            # 仅传递原件票据。交付、过期、换授权或版本变动后都不能再接手未听声音。
            take = (previous and previous.prepared and reserved and previous.reserved
                    and not previous.delivered and previous.current() and previous.when == when
                    and previous.version is self.versions[identifier] and previous.revision == revision
                    and previous.status == report.status == "completed")
            self._withdraw(identifier)
            claim = self._offer(identifier, when, report, retried=retried, reserved=reserved)
            if take and previous.line == claim.line and previous.local_digest == claim.local_digest:
                claim.predecessor = previous.prepared
            # 仍在有效期的同版同文曾经播过。再次查询尚未出声时只保留既有复听权，不算新交付。
            claim.heard_before = (heard and previous.version is claim.version and previous.status == claim.status
                                  and previous.line == claim.line and previous.local_digest == claim.local_digest)
            return claim

    def next_report(self):
        """只在调用方确认用户和前台都空闲时取出，过时的结果留在任务中心。"""
        with self.lock:
            while self.reports and not self.closed.is_set():
                identifier, (when, report, previous) = self.reports.popitem(last=False)
                # 旧设备关闭前，最后一次声卡回调可能与归还同时进行。新连接只在旧设备退出后取件。
                if previous is not None and previous.delivered:
                    continue
                if 0 <= time.monotonic() - when <= 240:
                    self._offer(identifier, when, report, retried=bool(previous and previous.retried),
                                displayed=bool(previous and previous.displayed), reserved=True)
                    return report
        return None

    def claim(self, line):
        """按签发对象而非文本查找本次播放资格。仅在前台领件和管理轮询时取锁。"""
        with self.lock:
            if not self.closed.is_set():
                return next((item for item in self.offered.values() if item.line is line and item.current()), None)
        return None

    def report_current(self, line):
        """只认可本次会话发出的同一摘要。重排或打断都不延长原来的有效期。"""
        return self.claim(line) is not None

    def last_heard(self):
        """在用户发问时冻结已经出声的签发对象。没有匹配时绝不拿最近提交、排队的任务替代。"""
        with self.lock:
            if not self.closed.is_set():
                return next((item for item in self.offered.values()
                             if item.repeatable() and self.versions.get(item.identifier) is item.version), None)
        return None

    def return_report(self, claim, local, *, reconnect=True):
        """同次授权重连只归还一次未听的文字。普通插话不消耗重连次数，也不延长截止时间。"""
        if (not isinstance(claim, _ReportClaim) or claim.delivered or reconnect and claim.retried
                or not claim.current() or self.closed.is_set()):
            return False
        renewed = receipt(claim.status, str(claim.line), public=True)
        if renewed.cloud != claim.line:
            return False
        if not self.cloud_voice:
            if not isinstance(local, Receipt) or local.cloud is not claim.line:
                return False
            renewed = replace(local, cloud=renewed.cloud)
        with self.lock:
            identifier = claim.identifier
            if (self.closed.is_set() or self.offered.get(identifier) is not claim or not claim.current()
                    or claim.delivered or len(self.reports) >= 12):
                return False
            self._withdraw(identifier)
            claim.retried |= reconnect
            self.reports[identifier] = claim.when, renewed, claim
            self.reports.move_to_end(identifier, last=False)
            return True

    def overview(self):
        """只播报本次授权内未结束任务的数量，既不读任务标题，也不消费完成回执。"""
        with self.lock:
            states = Counter(self.states.values())
        groups = (("正在处理", ("running", "publishing")), ("正在排队", ("queued",)),
                  ("正在暂停或取消", ("pausing", "cancelling")), ("已暂停", ("paused",)),
                  ("需要补充资料", ("needs_input",)))
        details = [f"{count}项{name}" for name, values in groups
                   if (count := sum(states[key] for key in values))]
        line = "这次语音交办的任务里，" + "，".join(details) + "。" if details else "这次语音交办的任务里，没有还在处理的。"
        return receipt("completed", line, public=True)

    def target(self, plan):
        """只读查询当前可匹配的已受理编号，不能仅因查看目标就撤销待发布的请求。"""
        with self.lock:
            if not self.closed.is_set():
                return self.claims.capture(plan, self.states, self.topics).identifier

    def same_target(self, plan, target, states):
        """调度锁内只读同会话状态复核。未收到归类事件的在途项可能同类，不能据此自动选择另一项。"""
        with self.lock:
            if self.closed.is_set() or target not in self.states or target not in states:
                return False
            if any(key not in self.states and state in {"queued", "running", "paused", "needs_input"}
                   for key, state in states.items()):
                return False
            current = {key: states[key] for key in self.states if key in states}
            return self.claims.capture(plan, current, self.topics).identifier == target

    def version(self, identifier):
        """取这项任务当前的事件标记。同名、同内容的其他任务不影响主动查询。"""
        with self.lock:
            return None if self.closed.is_set() else self.versions.get(identifier)

    def seen(self, identifier, state, version=None, *, guard=None, revision=None):
        """处理手动已读或瞬时进度。排队、运行和控制提示只在对应版本未变时允许播放。"""
        with self.lock:
            if (self.closed.is_set() or identifier in self.removed
                    or version is not None and version is not self.versions.get(identifier)
                    or guard is not None and (identifier not in self.states
                                              or not self._accept_revision(identifier, revision))
                    or self.states.get(identifier) in {"completed", "partial", "deferred", "cancelled"} - {state}):
                return False
            if (state in {"completed", "partial", "needs_input", "failed", "deferred", "no_answer", "paused"}
                    or guard is not None and self.states.get(identifier) != state):
                self._track(identifier, state)
                self._withdraw(identifier)
            marker = self.versions.get(identifier)
        return guard is None or guard.bind_validity(lambda: self.versions.get(identifier) is marker)


class PhoneWork:
    """对每条最终转写只签发一次任务，普通闲聊和未授权话轮不启动模型、记忆或网络。"""

    def __init__(self, host, *, cloud_voice=False, runner_factory=None, desk=None):
        """允许注入离线执行器，生产路径只从工作台获得已选模型和会话授权。"""
        self.host = host
        self.desk = desk or PhoneDesk(host, cloud_voice=cloud_voice)
        self.runner_factory = runner_factory
        self.closed = threading.Event()
        self.lock = threading.Lock()
        self.plans = OrderedDict()
        self._owner = object()
        self._bindings = {}
        self._withdrawn = OrderedDict()
        self._checked = OrderedDict()
        self._report_session = ReportSlot()
        self.table_reads = {}
        self.prior = self.website = None
        self._prior_access = ()
        self.last_view = 0
        self.pending_city = None
        self.recent = None
        self.turn = 0

    def _alive(self):
        """一旦见到大脑切换，旧连接的未消费票不能随设置调回而复活。新连接独立授权。"""
        if self.host.brain_model != self.desk.model:
            self._owner = None
        return (self._owner is not None and not self.closed.is_set() and not self.desk.closed.is_set()
                and self.desk.model in (*LOCAL_MODELS, *CLOUD_MODELS))

    def local_vision_permitted(self):
        """快速复核本机模型许可，只读会话标记，不访问任务表或触发新的网络与磁盘操作。"""
        return self._alive() and not self.desk.cloud_voice and self.desk.model in LOCAL_MODELS

    def may_read_table(self, plan, *, claim=False):
        """只对仍在待签收队列里的本机制件重读同一张表。语音服务不决定资料去向。"""
        if (not plan or not self._alive() or self.desk.model not in LOCAL_MODELS or plan.kind != "assistant"
                or not plan.view or plan.prior or plan.fields or plan.lookup):
            return False
        from .phone_view_table import table_request
        with self.lock:
            token = self.plans.get(id(plan))
            if (not token or token[0] is not plan or time.monotonic() - token[1] > 90 or id(plan) in self.table_reads
                    or not table_request(plan.text)):
                return False
            if claim:
                self.table_reads[id(plan)] = None
            return True

    async def read_table(self, plan, guard, jpeg):
        """短时持有授权开口图，独立复核整表。图像不进入计划、工作记录、云端或跨轮指代。"""
        if type(jpeg) is not bytes or not jpeg or guard is None or not self.may_read_table(plan, claim=True):
            return ""
        from .phone_view_table import read_view_table

        def cancelled():
            """操作撤回、中断及模型切换均中止额外复核。"""
            return (guard.is_set() or guard.paused or guard.suspended or guard.manual
                    or not self._alive() or self.withdrawn(plan))

        if cancelled():
            return ""
        try:
            line = await asyncio.to_thread(read_view_table, jpeg, cancelled=cancelled)
        except (OSError, ValueError, RuntimeError, TimeoutError):
            return ""
        if type(line) is not str or not line or cancelled() or observation(line) != line or public_observation(line):
            return ""
        with self.lock:
            token = self.plans.get(id(plan))
            if not token or token[0] is not plan or time.monotonic() - token[1] > 90:
                return ""
            # 复核只属于这次开口、原计划和完整的逐行文本。普通看图回复没有这项凭据。
            self.table_reads[id(plan)] = (guard, line)
        return line

    def local_vision_available(self):
        """允许复核开口图的仅是本地语音加本地工具。排队或正在使用大脑的工作优先。"""
        if not self.local_vision_permitted():
            return False
        overview = getattr(self.host, "task_overview", None)
        state = overview() if overview else {}
        return isinstance(state, dict) and not (state.get("active") or state.get("queued"))

    def close(self):
        """清除本次连接上的待执行计划，已提交工作不再依赖这个对象。"""
        reconnect = self._alive()
        self.closed.set()
        with self.lock:
            if reconnect:
                self._release_checked(closing=True)
            self._report_session.proof = None
            self._checked.clear()
            self.plans.clear()
            self._bindings.clear()
            self._withdrawn.clear()
            self.table_reads.clear()
            self.prior = self.website = self.pending_city = self.recent = None
            self._prior_access = ()
            self.turn += 1

    def retract(self):
        """撤销尚未补齐的城市、网站选择及前一轮指代，不向后台调度器发控制指令。"""
        with self.lock:
            for _, claim, _ in self._checked.values():
                claim.reserved = False
            self._report_session.proof = None
            self._report_session = ReportSlot()
            self._checked.clear()
            self.pending_city = self.website = self.prior = self.recent = None
            self._prior_access = ()
            self.turn += 1
            self.last_view = time.monotonic_ns()

    def forget_followups(self):
        """接受数字、问候或新话题时只清短问，不触碰前台断点、后台任务或已授权观察。"""
        with self.lock:
            self.pending_city = self.recent = None
            self.turn += 1

    def _current(self, recent, now, *, blocking=True):
        """仅在连接和原任务仍有效时允许承接。桌面删除或取消后，即使已签发也不能借用旧地名。"""
        if not recent or now > recent.until or not self._alive():
            return False
        if not recent.job:
            return True
        if not self.desk.lock.acquire(blocking=blocking):
            return False
        try:
            return all(self.desk.states.get(item) in {"queued", "running", "publishing", "completed", "partial"}
                       for item in (recent.job, recent.other_job) if item)
        finally:
            self.desk.lock.release()

    def _remember(self, turn, *, recent=None, pending=None):
        """迟到的旧任务允许独立完成，但不能把已清除的追问语境写回新一轮。"""
        with self.lock:
            if self._alive() and self.turn == turn:
                self.recent, self.pending_city = recent, pending

    def observe(self, guard, text):
        """同一会话仅保存上一条短观察；失败观察使上一个指代失效。"""
        if not self._alive() or guard.is_set():
            return
        value = observation(text)
        with self.lock:
            order = getattr(guard, "view_time", None)
            if type(order) is int:
                if order < self.last_view:
                    return
                self.last_view = order
            if not text or value:
                self.pending_city = self.recent = None
                self.turn += 1
            verified = getattr(guard, "topic", "") == "search" or getattr(guard, "verified_view", None) is True
            self.prior = (time.monotonic(), value, verified) if value and self._alive() else None
            read = getattr(guard, "playback_permissions", None)
            self._prior_access = read() if self.prior and verified and callable(read) else ()

    def _prior_text(self, now):
        """在连接锁内复查旧物品的原始许可，防止绕到普通任务继续使用已撤回的查图结果。"""
        if self.prior and 0 <= now - self.prior[0] < 45:
            try:
                if all(test() is True for test in self._prior_access):
                    return self.prior[1]
            except (AttributeError, TypeError, RuntimeError):
                pass
        self.prior, self._prior_access = None, ()
        return ""

    def _continuation(self, text, pending, recent, now):
        """完整短问必须重新通过原始计划器。这里不执行任务、不更改连接，也不能扩大为其他工具。"""
        if not isinstance(text, str):
            return None, None
        if pending and now - pending[0] <= 25:
            from src.brain.agent.weather_document import report_followup
            from src.tools.phone_followups import Continuation, Recent
            from src.tools.phone_weather import weather_followup
            if query := weather_followup(pending[1], text) or report_followup(pending[1], text):
                return plan_turn(query), Continuation(query, Recent(pending[0] + 25, ""), "city")
        if self._current(recent, now):
            from src.tools.phone_followups import followup
            if recent.field == "public":
                from src.tools.phone_public import public_followup
                picked = public_followup(recent, text)
            else:
                picked = followup(recent, text)
            if picked:
                plan = plan_turn(picked.question)
                if picked.mode == "location" and plan and plan.kind == "clarify" and plan.prompt == "想查哪个城市的天气？":
                    return plan, picked
                if plan and plan.kind == ("web" if recent.job else "system") and not (plan.prior or plan.view):
                    return plan, picked
        return None, None

    def follows(self, text):
        """供插话入口只读试判，只有正式接收最终转写才消费上一项条件与签发计划。"""
        if not self._alive():
            return False
        with self.lock:
            pending, recent = self.pending_city, self.recent
        plan, _ = self._continuation(text, pending, recent, time.monotonic())
        return plan is not None

    def plan(self, text):
        """只允许从用户最终原句领取计划，模型回复、OCR 和网页不能调用这里。"""
        self._report_session.expire()
        if not self._alive():
            return None
        if draft_query(text):
            self.retract()
            return self._issue(plan_turn(text), time.monotonic())
        if isinstance(text, str) and re.search(r"算了|当我没说|别查|不用查|不要查|别打开|不要打开|不用打开|取消选择|不查了", text):
            self.retract()
            # “外置盘就不算了”只排除一个读数范围，整句仍须独立签出同一个即时读数。
            # 任何真正撤回或混合操作都不能凭它复用城市、网站或上一项任务。
            if ("不算了" in text and (reading := immediate_reading(text))
                    and plan_turn(text) == reading):
                return self._issue(reading, time.monotonic())
            return None
        now = time.monotonic()
        with self.lock:
            prior = self._prior_text(now)
            verified = bool(prior and self.prior[2])
            pending, recent = self.pending_city, self.recent
            self.pending_city = self.recent = None
            self.turn += 1
            turn = self.turn
        plan = plan_turn(text, prior)
        if plan and plan.scope == ("control", "repeat_report"):
            plan = replace(plan, heard_report=self.desk.last_heard())
        if plan and plan.prior and verified:
            plan = replace(plan, verified_prior=True)
        follow = None
        if (plan is None or plan.kind == "clarify" and plan.prompt == "想查哪个城市的天气？"
                or recent and recent.field == "public" and plan.kind == "web" and not (plan.prior or plan.view)):
            candidate, follow = self._continuation(text, pending, recent, now)
            plan = candidate or plan
        return self._issue(plan, now, turn, follow)

    def clarify_query(self, text):
        """前台断点与查询命令不符时只签发固定澄清，不读后台任务、不生成控制计划。"""
        self.forget_followups()
        message = "要操作后台查询，请明确说后台查询。这次没有更改任务。"
        return self._issue(clarification(text, message), time.monotonic())

    def clarify_pending(self, text):
        """前一句尚未识别时只澄清完整任务控制，不推定目标，也不改变先前的签发或指代。"""
        if not self._alive():
            return None
        plan = plan_turn(text)
        if not plan or plan.kind != "control" or plan.scope[1] not in {"pause", "cancel", "resume", "withdraw"}:
            return None
        message = "前一句还没听清。这次没有更改后台任务，请在任务列表里指定。"
        return self._issue(clarification(text, message), time.monotonic())

    def withdrawn(self, plan):
        """仅对同连接中被明确收回、尚未入库的原计划返回真，供播放层清理断点。"""
        with self.lock:
            item = self._withdrawn.get(id(plan))
            return bool(item and item.source() is plan and item.withdrawn and not item.identifier)

    def _bind_order(self, plan, topics):
        """按开口的先后签发待办与控制。只在内存里定位，持锁期间不访问调度器。"""
        with self.desk.lock:
            if plan.background:
                return self.desk.claims.offer(self._owner, plan, topics)
            control = self.desk.claims.capture(plan, self.desk.states, self.desk.topics, self._owner)
        item = control.pending
        if item and item.withdrawn and (prior := item.source()) is not None:
            key = id(prior)
            self.plans.pop(key, None)
            self.table_reads.pop(key, None)
            self._bindings.pop(key, None)
            self._withdrawn[key] = item
            while len(self._withdrawn) > 32:
                self._withdrawn.popitem(last=False)
        return control

    def _issue(self, plan, now, turn=None, follow=None):
        """一次性签发计划或只读提示。撤销连接或切换模型后不可签发。"""
        if plan is not None:
            topics = _topics(plan) if plan.background else ()
            with self.lock:
                if not self._alive():
                    return None
                if plan.background or plan.kind == "control" and plan.scope[1] not in {"overview", "repeat_report"}:
                    self._bindings[id(plan)] = self._bind_order(plan, topics)
                self.plans[id(plan)] = (plan, now, self.turn if turn is None else turn, follow)
                while len(self.plans) > 32:
                    expired, _ = self.plans.popitem(last=False)
                    self.table_reads.pop(expired, None)
                    self._bindings.pop(expired, None)
        return plan

    def _release_checked(self, *, closing=False):
        """持连接锁归还被打断或断流时尚未播放的结果，只转交文字，不把连接或音频留在工作台。"""
        for key, (guard, claim, local) in tuple(self._checked.items()):
            if claim.current() and not claim.delivered:
                if guard.report_authorized is not None and not guard.report_authorized(reconnect=closing):
                    claim.active = False
                elif not closing and not guard.is_set():
                    continue
                else:
                    # 百炼先发字幕再整段入队。短断重建后只重合成声音，字幕不能重复。
                    if self.desk.cloud_voice and guard.submitted:
                        claim.displayed = True
                    self.desk.return_report(claim, local, reconnect=closing)
            self._checked.pop(key)

    def transfer_checked(self, guard):
        """把尚未出声的状态查询交给同一连接已有的单句缓冲。连接对象和声音始终不进入工作台。"""
        claim = guard.report_claim
        with self.lock:
            pending = self._checked.get(claim.identifier) if claim else None
            if (not pending or pending[0] is not guard or pending[1] is not claim or not self._alive()
                    or guard.is_set() or claim.delivered or not claim.current() or guard.first_audible is None):
                return None
            self._checked.pop(claim.identifier)
            return pending[2] or Receipt(str(claim.line), claim.line, claim.status)

    def next_report(self):
        """空闲时只取一个已经准备好的短回执，不操作磁盘和模型。"""
        with self.lock:
            if self._alive():
                self._report_session.expire()
                self._release_checked()
                return self.desk.next_report()
        return None

    def report_current(self, line):
        """在实际补读前再次检查所选服务、会话和是否已主动听过结果。"""
        return self._alive() and self.desk.report_current(line)

    def bind_report(self, line, guard):
        """合成前绑定这份回执，直至最后一块音频都能无锁感知删除、改状态、到期和撤权。"""
        claim = self.desk.claim(line)
        if claim is None or claim.delivered:
            guard.set()
            return False
        return self._bind_claim(claim, guard)

    def _bind_claim(self, claim, guard):
        """主动查询和后台通知都绑定原签发对象及当前授权，回调不能重新挑选一条同文回执。"""

        def current():
            """声卡先于接收线程观察到撤权时，旧签发永久作废。单纯设备短断仍可归还文字。"""
            if not self._alive() or guard.report_authorized is not None and not guard.report_authorized():
                claim.active = False
            return claim.current()

        guard.report_claim = claim
        guard.report_session = self._report_session
        # 前台已有采集检查。先撤销签发，不能让已失效的设备检查短路，重连时又认领旧回执。
        return guard.bind_validity(current, first=True)

    def return_report(self, guard, local=None):
        """仅连接轮换或断流调用。主动停止、已播放和跨授权的结果不能再次入队。"""
        guard.set()
        return (self._alive() and not guard.played_report
                and (guard.report_authorized is None or guard.report_authorized(reconnect=True))
                and self.desk.return_report(guard.report_claim, local))

    def _event(self, state, detail):
        """展示即查即答结果，UI 或连接失效不改变真实的工具执行状态。"""
        if self._alive():
            try:
                self.host.phone_event(state, detail)
            except Exception:
                pass

    async def run(self, plan, guard, evidence="", *, active=None):
        """一次性验签，所有磁盘、进程及工具等待都放在工作线程。"""
        from src.brain.agent.task_manager import BudgetSpent, QueueFull
        with self.lock:
            token = self.plans.pop(id(plan), None)
            binding = self._bindings.pop(id(plan), None)
            table = self.table_reads.pop(id(plan), None)
            access = ()
            if token and token[0] is plan and plan.prior and plan.verified_prior:
                if self._prior_text(time.monotonic()) != plan.prior or self.prior[0] > token[1]:
                    return failure()
                access = self._prior_access
        if (not token or token[0] is not plan or time.monotonic() - token[1] > 90
                or guard is None or guard.is_set()):
            return failure()
        # 受理窗口切换任务大脑或撤权时，连旧会话的失败提示也不能再进入声卡。
        bind = getattr(guard, "bind_validity", None)
        if (callable(bind) and bind(self._alive) is False) or not self._alive():
            return failure()
        if access and (not callable(bind) or not all(bind(check) is True for check in access)):
            return failure()

        submission = binding if isinstance(binding, Submission) else None
        abandoned = threading.Event()

        def stopped(*, wait=True):
            """工作线程在锁外等候开口判定，入库与控制持锁时仅复核当前许可。"""
            limit = time.monotonic() + 5
            while (wait and plan.background and getattr(guard, "paused", False)
                   and not getattr(guard, "suspended", False) and not guard.is_set() and self._alive()):
                if submission and submission.withdrawn or time.monotonic() >= limit or abandoned.wait(.02):
                    return True
            now = time.monotonic()
            if now - token[1] > 90 or (token[3] and (self.turn != token[2]
                                      or not self._current(token[3].recent, now, blocking=wait))):
                return True
            return (abandoned.is_set() or submission is not None and submission.withdrawn
                    or not self._alive() or active is not None and not active()
                    or guard.is_set() or getattr(guard, "paused", False)
                    or getattr(guard, "suspended", False))

        try:
            if plan.scope == ("control", "repeat_report"):
                checked = await asyncio.to_thread(self._repeat_report, plan, stopped)
                if checked is None:
                    result = receipt("needs_input", "没有可复听的后台任务回执，请在任务中心查看。", public=True)
                elif not callable(bind) or not bind(plan.heard_report.repeatable):
                    return failure()
                else:
                    result, revision = checked
                    claim = plan.heard_report
                    if (type(revision) is int and revision > 0 and revision == claim.revision
                            and revision == self.desk.revisions.get(claim.identifier)):
                        guard.report_repeat = claim
                        session = guard.report_session = self._report_session
                        guard.report_check = lambda: (self._report_session is session
                                                       and self.desk.revisions.get(claim.identifier) == revision)
            else:
                verified = table is not None and table[0] is guard and type(evidence) is str and table[1] == evidence
                result = await asyncio.to_thread(self._execute, plan, evidence, stopped, *token[1:],
                                                 verified_table=verified, binding=binding, playback=guard)
        except asyncio.CancelledError:
            # asyncio 取消等待并不会停止 to_thread 中的工作，受理前还要通知它放弃计划。
            abandoned.set()
            raise
        except QueueFull:
            return receipt("needs_input", "已有五项任务在排队，等待队列已满。请稍后再试。", public=True)
        except BudgetSpent:
            return receipt("paused", "这项任务的预算已用完，请在任务中心延长预算后继续。", public=True)
        except _MissingSelection as error:
            return receipt("needs_input", str(error), public=True)
        except Exception as error:
            self._event("failed", {"code": "phone_task_error", "reason": type(error).__name__})
            return failure()
        finally:
            if submission:
                with self.desk.lock:
                    # 已交给调度器的调用可能比取消等待的协程晚返回，只有发布方能确认该编号。
                    if not submission.publishing and not submission.settled.is_set():
                        submission.finish()
        if submission and submission.withdrawn:
            return failure()
        return result if self._alive() and not guard.is_set() else failure()

    def _execute(self, plan, evidence, stopped, when, turn, follow, *, verified_table=False, binding=None, playback=None):
        """明确区分前台即时回执、可控后台任务和本次会话的任务控制。"""
        if stopped():
            return failure()
        if plan.kind == "clarify":
            if plan.prompt == "想查哪个城市的天气？":
                self._remember(turn, pending=(when, plan.text))
            return receipt("needs_input", plan.prompt, public=True)
        if plan.kind == "control":
            return self._control(plan, stopped, binding, playback)
        if plan.kind in {"local", "website", "memory"} and self.desk.model not in LOCAL_MODELS:
            return receipt("needs_input", "这项操作需要切到本地任务大脑。", public=True)
        if plan.kind == "memory":
            return self._memory(plan, stopped)
        if plan.kind in {"local", "website"}:
            return self._action(plan, stopped, when)
        if plan.background:
            queued = self._queue(plan, evidence, stopped, when, turn, follow, verified_table=verified_table,
                                 submission=binding)
            if plan.local_read and queued.status == "queued" and not stopped():
                # 仅把公开子句提交给独立调度器。设备读数留在前台，失败或插话均不影响已受理的查询。
                from src.tools.phone_status import read_requested
                try:
                    reading = read_requested(*plan.local_read)
                    answer = reading.answer
                except Exception as error:
                    self._event("failed", {"code": "phone_status_error", "reason": type(error).__name__})
                    answer = "这次没能读到本机状态。"
                if not stopped():
                    from src.tools.phone_weather import weather_request
                    line = "天气我在后台查。" if weather_request(plan.text) else "公开资料我在后台查。"
                    return receipt("queued", answer + line, public=True)
            return queued
        if plan.kind == "system":
            from src.tools.phone_followups import status_context
            from src.tools.phone_status import read_requested, sample
            if follow and follow.mode == "previous":
                self._remember(turn, recent=follow.recent)
                if follow.recent.sample:
                    return receipt("completed", follow.recent.sample.previous(), public=True)
                return receipt("needs_input", "上一次没有可比较的同项读数。", public=True)
            # 应用名只用于本机语音和本机工作台。云语音、云任务或已切换的会话都不能读取进程列表。
            private_process = plan.scope in {("process_memory",), ("process_cpu",)} and self.local_vision_permitted()
            if private_process:
                reading = read_requested(plan.scope, plan.text, local_process=True)
            else:
                reading = read_requested(plan.scope, plan.text)
            if stopped():
                return failure()
            answer = reading.answer
            if reading.status in {"completed", "partial"}:
                value = sample(plan.scope[0], plan.text, reading) if len(plan.scope) == 1 else None
                if follow and follow.mode == "compare":
                    previous = follow.recent.sample
                    change = value.compare(previous) if value and previous else ""
                    answer = change or "缺少可比较的同项读数。" + answer
                self._remember(turn, recent=status_context(plan.scope, plan.text, value, when))
            self._event(reading.status, {"id": uuid4().hex, "answer": answer})
            return receipt(reading.status, answer, public=not private_process)
        return failure()

    def _queue(self, plan, evidence, stopped, when, turn, follow, *, verified_table=False, submission=None):
        """只提交用户指令和必要资料，明确分离可公开观察与私有数据，绝不传 JPEG。"""
        from src.brain.agent.task_manager import TaskManager
        from src.brain.agent.task_store import check_brain_inputs
        from src.brain.agent.phone_jobs import CHAT_REFERENCE, requested_chats
        direct = plan.kind == "assistant" and not (plan.view or plan.prior or plan.lookup)
        keys = _action_keys(plan.text)
        targets = _ACTION_TARGET.findall(re.sub(r"\s", "", plan.text))
        material = plan.kind == "assistant" and not (plan.view or plan.prior) and _uses_material(plan.text)
        if CHAT_REFERENCE.search(plan.text):
            if not direct or self.desk.model in CLOUD_MODELS:
                return receipt("needs_input", "读取微信会话需要单独交给本地任务大脑。", public=True)
            if keys or not material and not requested_chats(plan.text):
                return receipt("needs_input", "请单独说出要读取的完整微信会话名和需要处理的消息。", public=True)
        if targets and (not direct or self.desk.model in CLOUD_MODELS or len(targets) != 1):
            raise _MissingSelection("请在本地任务大脑里单独指定这次允许操作的范围。")
        if not keys and any(not target.endswith("文件") for target in targets):
            raise _MissingSelection("请单独说明要对哪个授权对象执行什么操作。")
        source = {"kind": "phone_voice", "session": self.desk.session, "brain_model": self.desk.model,
                  "utterance_id": uuid4().hex, "job": plan.kind, "lookup": plan.lookup}
        if plan.view or plan.prior:
            private = observation(plan.prior or evidence)
            public = public_observation(private, verified=bool(plan.fields or plan.verified_prior))
            value = public if plan.lookup or self.desk.model in CLOUD_MODELS else private
            if not value:
                if private:
                    return receipt("needs_input", private + " 我还需要物品名称才能接着查。")
                return receipt("needs_input", "我没能定位到这次要查的物品，请说一下它的名字。", public=True)
            source["view_fact"] = value
            source["public_view"] = value == public
            if (verified_table and plan.view and not (plan.prior or plan.lookup or plan.fields or public)
                    and self.desk.model in LOCAL_MODELS and value == evidence and plan.kind == "assistant"):
                source["verified_table"] = True
        if plan.kind == "web":
            source["query"] = plan.scope[1]
        if plan.kind == "system":
            from src.brain.agent.phone_jobs import system_report_scope
            if len(plan.scope) == 1:
                source["field"] = plan.scope[0]
            else:
                source["fields"] = list(plan.scope)
            if not plan.scope or system_report_scope(source, plan.text) != plan.scope:
                raise AgentRefused("请单独说明这份报告要读取的电脑指标。")
        manager = self.host.start_tasks()
        if stopped():
            return failure()
        reserve = nullcontext({})
        if material or keys:
            if hasattr(manager, "check_capacity"):
                manager.check_capacity()
            reserve = (self.host.reserve_phone_inputs(actions_only=not material) if hasattr(self.host, "reserve_phone_inputs")
                       else nullcontext(self.host.take_phone_inputs()))
        with reserve as selected:
            inputs = dict(selected or {}) if material else {}
            inputs.pop("actions", None)
            if material and not any(inputs.values()):
                raise _MissingSelection("还没收到这份资料，请在任务与资料里选择文件或粘贴文字。")
            if keys:
                actions = (selected or {}).get("actions") or {}
                if not all(actions.get(key) for key in keys):
                    raise _MissingSelection("请在本地任务大脑里选好这次允许操作的范围。")
                inputs["actions"] = {key: actions[key] for key in keys}
            if self.desk.model in CLOUD_MODELS and any(v for k, v in inputs.items() if k != "text"):
                raise _MissingSelection("本机文件只交给本地任务大脑，请先切回本地。")
            if any(inputs.values()) and plan.lookup:
                raise _MissingSelection("这份资料只在本机处理，请把公开查询单独说一次。")
            check_brain_inputs(self.desk.model, inputs)
            if stopped():
                raise AgentRefused("接单前会话已结束")
            # 原有同步接收器没有发布锁协议。区分后只提交一次，不能在异常时改参数重投。
            checks = {"should_stop": stopped} if isinstance(manager, TaskManager) else {}
            with self.desk.lock:
                if (not isinstance(submission, Submission) or submission.owner is not self._owner
                        or submission.withdrawn or submission.settled.is_set() or not self._alive()):
                    raise AgentRefused("接单前本次委托已失效")
                submission.publishing = True
            identifier = None
            try:
                identifier = manager.submit(plan.text, inputs=inputs, source=source, **checks)
                if not identifier:
                    raise AgentRefused("调度器没有受理任务")
            except AgentRefused:
                raise
            except Exception:
                # 异常发生在持久化之后也有可能，不能把没有收到编号说成肯定未提交。
                submission.uncertain = True
                raise
            finally:
                self.desk.accepted(identifier, plan, submission=submission)
        if plan.kind == "web":
            from src.tools.phone_followups import weather_context
            from src.tools.phone_public import public_context
            previous = follow.recent if follow and follow.recent.job and follow.mode != "public" else None
            recent = weather_context(plan.text, identifier, when, previous)
            if not recent and plan.lookup and not (plan.view or plan.prior or plan.local_read):
                recent = public_context(plan.scope[1], identifier, when)
            self._remember(turn, recent=recent)
        return receipt("queued", SEARCH_QUEUED if plan.kind == "web" else WORK_QUEUED, public=True)

    def _repeat_report(self, plan, stopped):
        """只重读原任务的内存状态。查询不触发工作、不消费通知、也不把复听当成新回执。"""
        claim = plan.heard_report
        _, wanted = control_filters(plan.text)
        if (stopped() or claim is None or not claim.repeatable() or wanted and wanted != claim.status
                or self.desk.version(claim.identifier) is not claim.version):
            return None
        # 生产工作台只查已存在的调度器，不因复听启动线程或恢复任务。
        manager = self.host.tasks if hasattr(self.host, "tasks") else self.host.start_tasks()
        if manager is None:
            return None
        detail = manager.phone_status(claim.identifier, self.desk.session, "status", expected_state=claim.status)
        if not detail or detail.get("status") != claim.status or stopped() or not claim.repeatable():
            return None
        # 与 TaskManager.emit 的原始播报保持同样的答复回退，不能朗读标题或直接读任务正文。
        checked = _brief(claim.status, dict(detail, answer=detail.get("answer") or detail.get("message", "")))
        if checked.cloud != claim.line:
            return None
        if self.desk.cloud_voice:
            checked = replace(checked, local=str(checked.cloud))
        elif sha256(checked.local.encode("utf-8")).digest() != claim.local_digest:
            return None
        return checked, detail.get("phone_revision")

    def _control(self, plan, stopped, binding, playback):
        """目标、会话和状态在修改之前再次校验，拒绝将普通‘停’解释成撤回任务。"""
        from src.brain.agent.task_manager import TaskManager
        if plan.scope[1] == "overview":
            return self.desk.overview()
        if plan.scope[1] == "withdraw":
            # 此动作绝不传给后台调度器。只反馈签发时已原子撤回的待提交查询。
            if isinstance(binding, Control) and binding.pending and binding.pending.withdrawn:
                return receipt("cancelled", "刚才那条查询还没提交，我撤回了。", public=True)
            return receipt("needs_input", "没有匹配的待提交查询。要停后台任务，可以说取消刚才的查询。", public=True)
        target = binding.identifier if isinstance(binding, Control) else None
        if isinstance(binding, Control) and (pending := binding.pending):
            # 不等用户重新开口，也不持有本机工作锁。只等已经进入发布区的那次调用确认最终编号。
            if pending.publishing and not pending.settled.wait(5) or pending.uncertain:
                return receipt("needs_input", "这次提交还没确认，请在任务列表里核对。", public=True)
            target = pending.identifier
            if not target:
                message = ("这次委托还没提交，我先不提交了。" if pending.withdrawn
                           else "这次委托还没有确认受理，其他任务没有改动。")
                return receipt("needs_input", message, public=True)
        if stopped():
            return failure()
        if not target or self.desk.version(target) is None:
            return receipt("needs_input", "没有唯一对应的任务，请在任务列表里指定。", public=True)
        manager = self.host.start_tasks()
        request = task_request(plan.text)
        wanted = request.state
        for attempt in range(3):
            version = self.desk.version(target)
            if stopped():
                return failure()
            if version is None:
                break
            # 控制请求只允许执行一次。用户在工作台改了状态时，原编号只能重读，不能重做或换目标。
            action = "status" if attempt else plan.scope[1]
            expected = {"expected_state": wanted} if wanted and not attempt else {}
            if action != "status" and isinstance(manager, TaskManager):
                expected["should_stop"] = stopped
                # 明说“刚才”的任务已按开口时的交办次序绑定。泛称或状态限定才须二次核对是否仍然唯一。
                if not binding.pending and (wanted or request.reference != "latest"):
                    expected["same_target"] = lambda states: self.desk.same_target(plan, target, states)
            result = manager.phone_status(target, self.desk.session, action, **expected)
            if not result:
                break
            status = result["status"]
            if stopped():
                return failure()
            reply = _brief(status, result)
            if _announced(status, result):
                if not callable(getattr(playback, "bind_validity", None)):
                    return failure()
                with self.lock:
                    if not self._alive() or stopped(wait=False):
                        return failure()
                    claim = self.desk.check_report(target, version, reply, result.get("phone_revision"))
                    if claim is None:
                        continue
                    playback.receipt_only = True
                    self._bind_claim(claim, playback)
                    if claim.reserved:
                        self._checked[target] = (playback, claim, None if self.desk.cloud_voice else reply)
                        while len(self._checked) > 12:
                            self._checked.popitem(last=False)
                    return reply
            elif self.desk.seen(target, status, version, guard=playback, revision=result.get("phone_revision")):
                return reply
        if self.desk.version(target) is not None:
            return receipt("needs_input", "这项任务的进度刚有更新，请在任务列表里查看。", public=True)
        return receipt("needs_input", "这次会话里找不到对应的任务。", public=True)

    def _memory(self, plan, stopped):
        """只执行本人明确的记忆请求，拒绝批量遗忘；交付前重新核验版本。"""
        from src.memory.longterm.extraction import intent
        text = plan.prompt or plan.text
        if intent(text) != plan.scope[1] or plan.scope[1] == "forget" and re.search("所有|全部|一切|清空", text):
            return failure()
        service = self.host.start_memory()
        if stopped():
            return failure()
        completed = Future()

        def deliver(value):
            """支持记忆服务即时返回和排队完成两种方式。"""
            if not completed.done():
                completed.set_result(value)

        pending = service.offer(text, {"kind": "phone_voice", "session": self.desk.session, "task": True}, deliver)
        if isinstance(pending, Future):
            result = pending.result(timeout=40)
        else:
            result = completed.result(timeout=40)
        if (not result.get("handled") or "revision" in result and not service.valid(result["revision"])):
            return receipt("needs_input", "当前记忆没有可以直接使用的结果。", public=True)
        self._event("memory_answer", {"answer": result.get("answer", "")})
        return receipt("memory", result.get("answer", ""))

    def _action(self, plan, stopped, when):
        """复核整句与受限参数，用真实工具回执区分已请求、已完成和待选择。"""
        from .task_pipeline import route_instruction
        from .task_speech import speech_summary
        from src.brain.agent.production import JACBrainTaskRunner
        fields = plan.scope
        command = plan.text
        if plan.prompt:
            from .phone_request import local_command
            expanded, action = local_command(plan.text)
            if (plan.kind != "local" or fields[:2] != ("local", action)
                    or action not in {"open_app", "search_files"} or expanded != plan.prompt):
                return failure()
            command = plan.prompt
        if route_instruction(command) != fields:
            return failure()
        selection = None
        with self.lock:
            website, self.website = self.website, None
        if fields[0] == "website_cancel":
            return receipt("cancelled", "已取消这次网站选择。", public=True)
        if fields[0] == "website_choice":
            if (not website or not website["created_at"] <= when <= time.monotonic() < website["expires_at"]
                    or int(fields[1]) not in {item["id"] for item in website["candidates"]}):
                return receipt("needs_input", "没有匹配的网站候选，请先说站名。", public=True)
            selection = dict(website, index=int(fields[1]), input_source="voice")
        options = ({"local_action": fields} if plan.kind == "local" else
                   {"website_request": fields, "website_selection": selection})
        identifier = uuid4().hex
        runner = (self.runner_factory(base_url=self.host.brain_url) if self.runner_factory
                  else JACBrainTaskRunner(base_url=self.host.brain_url, model=self.desk.model))
        if stopped():
            return failure()
        result = runner.run(command, should_stop=stopped, publication_lock=threading.RLock(),
                            on_action_dispatched=lambda entry: self._event("action_dispatched", {"id": identifier, **entry}),
                            on_tool_result=lambda entry: self._event("tool_completed", {"id": identifier, **entry}),
                            task_context={"kind": "voice", "utterance_id": identifier, "generation": 1,
                                          "session": self.desk.session, "ended_at": when}, **options)
        detail = {"id": identifier, "answer": result.answer, "path": str(result.path) if result.path else None}
        if result.website and result.status == "needs_input" and not stopped():
            now = time.monotonic()
            with self.lock:
                self.website = dict(result.website, created_at=now, expires_at=now + 60)
        self._event(result.status, detail)
        return receipt(result.status, speech_summary(result, fields).removeprefix("bo s s，"))
