"""本次对话的短时复述。只复用同一音色已完整播放过的画面答复，不重新取景或联网。"""

import time

import numpy as np

from .phone_product_followup import ProductTrail, _Access, model_evidence, model_presented


class ShortAudioBudget:
    """一份 24 kHz 单声道短答最多十二秒，按有效时长而非供应商分包方式分配包数。"""

    def __init__(self):
        """沿用一百二十八包起步额度，正常流量可至每五毫秒一包，至多两千四百包。"""
        self.packets = 0

    def accept(self, samples, data):
        """先验布局、样本数和字节，再在复制或拼接前拦截超长和极碎的输入。"""
        if not isinstance(data, np.ndarray) or data.ndim != 1 or data.dtype != np.float32 or not len(data):
            return False
        total = samples + len(data)
        self.packets += 1
        return (total <= 12 * 24000 and samples * 4 + data.nbytes <= 12 * 24000 * 4
                and self.packets <= max(128, total // 120))


def append_compact(chunks, pcm):
    """按时间顺序合并相邻短块，块长逐级减半，首包可直接取用，不随每包重复复制整段。"""
    while chunks and len(chunks[-1]) <= 2 * len(pcm):
        pcm = np.concatenate((chunks.pop(), pcm))
    chunks.append(pcm)


class HeardReply:
    """限长的助手原声。仅保留已生成的短答样本、必要字幕和授权条件。"""

    def __init__(self):
        """准备一次收集，画面、麦克风、任务资料不进入这里。"""
        self.chunks = []
        self._budget = ShortAudioBudget()
        self.samples = self.played = 0
        self.until = 0.
        self.caption = ""
        self.available = True
        self._permissions = ()

    def append(self, data):
        """播放队列的生产端收集短答。超过长度、出现坏样本或重复封口则整段作废。"""
        if not self.available:
            return
        if self.until or not self._budget.accept(self.samples, data) or not np.isfinite(data).all():
            self.drop()
            return
        append_compact(self.chunks, data.copy())
        self.samples += len(data)

    def drop(self):
        """显式停播、撤权或检测到失效时不再保留复述副本。"""
        self.chunks.clear()
        self.caption = ""
        self._permissions = ()
        self.available = False

    def result(self, guard, caption):
        """只封存实际提交给这一个话轮的完整短答。播放是否结束在复述时再核对。"""
        if (not self.available or self.until or self.samples != guard.submitted or self.samples == 0
                or guard.is_set() or guard.manual or guard.work_plan or guard.receipt_only
                or not caption or not any(np.abs(chunk).max() > .001 for chunk in self.chunks)):
            self.drop()
            return False
        self.caption = caption
        self.until = time.monotonic() + 90
        self._permissions = guard.playback_permissions()
        return True

    def current(self):
        """供新旧话轮共用的只读检查，不取锁、不开设备，不改动旧播放游标。"""
        if not self.available or not self.until or self.played != self.samples or time.monotonic() >= self.until:
            return False
        try:
            return all(test() for test in self._permissions)
        except (AttributeError, RuntimeError, TypeError):
            return False

    def audio(self):
        """只在确定复述时合并，不让声卡回调承担复制工作。"""
        return np.concatenate(self.chunks) if self.current() and self.chunks else None


class _ModelReceipt:
    """本轮独立取证的唯一型号。只留带限定的原句和原许可，绝不保留图片、检索材料或复合答复。"""

    def __init__(self, line, kind, guard):
        """签发时间以取得证据为准，后续复述不能续期。"""
        self.caption, self.kind = line, kind
        self.origin = guard.view_time
        self.until = time.monotonic() + 45
        self.allowed = _Access(guard.playback_permissions())
        self.clip = None
        self.published = False

    def current(self):
        """声卡仅检查同一查询的只读许可。撤权后重新开启不能复活这份结论。"""
        return self.published and time.monotonic() < self.until and self.allowed()

    def drop(self):
        """连接切换、过期和移出索引时，同时销毁文字和原声。"""
        self.published = False
        self.caption = ""
        if self.clip is not None:
            self.clip.drop()


def stage_model(guard, evidence):
    """仅在原查询交付证据时调用。普通视觉字幕、未决候选、OCR 代号与工作回执不能成为型号。"""
    if guard.model_receipt is None and (identity := model_evidence(guard, evidence)):
        guard.model_receipt = _ModelReceipt(evidence.text, identity[1], guard)


class PlaybackHistory:
    """一次已授权的连接一个索引。连接结束立即清除，旧查询不能发起新操作。"""

    def __init__(self):
        """回答索引与播放凭证同寿命，未使用视觉功能的桌面不启动索引。"""
        self.index = None
        self._seen = 0
        self.latest = None
        self.products = ProductTrail()

    def clear(self):
        """停播、切换服务或重连即丢弃之前的所有复述位置。"""
        self.products.clear()
        if self.index is not None:
            self.index.clear()
        self.index = None
        self._seen = 0
        self.latest = None

    def expire(self):
        """由会话时钟释放超时的答复，包括对话处于空闲状态时最后一条的独立引用。"""
        self.products.expire()
        if self.index is not None:
            self.index.expire()
        if self.latest is not None and time.monotonic() >= self.latest.until:
            self.latest.drop()
            self.latest = None

    def invalidate_focus(self):
        """新问题换了对象或已无同物依据，不能再替缺主语的问题指定前一件。"""
        self.latest = None

    def publish_model(self, guard, line):
        """在已验原句真正交给前台时登记。复合答复只允许重读其中已独立核对的型号。"""
        from .phone_recall import ViewRecall
        receipt = guard.model_receipt
        if (guard.view_time <= self._seen or guard.is_set() or guard.submitted or guard.manual or guard.receipt_only
                or guard.repeat_model or guard.product_followup or guard.work_plan or guard.topic != "search"):
            return
        if self.index is None:
            self.index = ViewRecall()
        self._seen = guard.view_time
        self.latest = None
        if (type(receipt) is not _ModelReceipt or receipt.published or receipt.origin != guard.view_time
                or not model_presented(guard, receipt.caption, line)
                or not receipt.allowed() or time.monotonic() >= receipt.until):
            self.index.remember("", "", None, missing_model=True)
            return
        position = {"left": "左边", "right": "右边", "top": "上方", "bottom": "下方", "center": "中间"}
        place = "".join(position.get(k, "") for k in guard.product_position.split("-"))
        # 新一次独立查图即使和上一件同类也另分一组，避免“上一台”落在后一台上。
        receipt.published = self.index.remember("另一个" + place + receipt.kind + "是什么型号", receipt.caption, receipt)
        if receipt.published and line == receipt.caption:
            guard.answer_copy = receipt.clip = HeardReply()

    def remember(self, guard, question, answer):
        """只记录按开口顺序完成的非任务视觉答复，禁止提示、演示和迟到答案污染指代。"""
        from .phone_identity import verified_name
        from .phone_labels import readout_text
        from .phone_recall import ViewRecall
        from .phone_receipt import observation
        clip = guard.answer_copy
        receipt = guard.model_receipt or guard.repeat_model
        if clip is not None and receipt is not None:
            if (not receipt.current() or guard.model_receipt and receipt.clip is not clip
                    or answer not in (receipt.caption, readout_text(receipt.caption))):
                clip.drop()
            elif clip.result(guard, receipt.caption):
                clip.until = min(clip.until, receipt.until)
                # 先让原凭据记录撤权，避免短路后恢复开关又能读到上一次的型号。
                clip._permissions = (receipt.allowed,) + clip._permissions
                receipt.clip = clip
            return
        if clip is None or guard.view_time <= self._seen or not question or guard.replay_copy is not None:
            return
        if self.index is None:
            self.index = ViewRecall()
        self._seen = guard.view_time
        line = observation(answer)
        self.latest = None
        if verified_name(line) or not clip.result(guard, line) or line != answer:
            self.index.remember("", "", None)
            clip.drop()
        elif self.index.remember(question, line, clip):
            self.latest = clip
        else:
            clip.drop()

    def find(self, text):
        """只返回以原音色完整播完、仍获准使用的短答。空结果不得当作取新图许可。"""
        return self.resolve(text)[0]

    def resolve(self, text):
        """原声缺失或不完整时，只能重读已经向前台交付、仍然有效的那句公开型号。"""
        tag = self.index.find(text) if self.index is not None else None
        receipt = tag if type(tag) is _ModelReceipt and tag.current() else None
        clip = receipt.clip if receipt else tag
        return clip if isinstance(clip, HeardReply) and clip.current() else None, receipt

    def brand_reference(self, text):
        """前物明确时可把无主语的产商短问改成只读品牌问句，不会单独授权品牌补查。"""
        if self.index is not None:
            from .phone_brand import brand_focus
            from .phone_recall import bare_brand
            return bool(bare_brand(text) and brand_focus(self))
        return False
