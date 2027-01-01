"""仅借用同一播放器自然仍持有的最后一条完整语音回执，不复制或保存音频。"""

from dataclasses import dataclass
from hashlib import sha256
import time
import weakref

import numpy as np

from .phone_receipt import valid_cloud_line


@dataclass(frozen=True, slots=True, repr=False)
class _Proof:
    """无强引用的整句交付凭据。下一次输出换掉原块后，弱引用不会使声音继续留在内存。"""

    block: weakref.ReferenceType
    size: int
    digest: bytes
    until: float
    ticket: object


@dataclass(slots=True, repr=False, eq=False)
class ReportSlot:
    """同一连接最多一份弱凭据。播放标记只持有无内容的票据，不能形成旧声音的历史列表。"""

    proof: _Proof | None = None

    def expire(self):
        """原输出已被回收或有效期结束时，连这份校验值也不继续保留。"""
        proof = self.proof
        if (proof and (proof.block() is None or time.monotonic() >= proof.until)
                and self.proof is proof):
            self.proof = None


def seal_report(guard, samples, *, until=float("inf")):
    """仅由已逐字核对的原生任务队列或百炼结算路径调用，声卡不做散列、扫描或复制。"""
    claim = getattr(guard, "report_claim", None)
    if (not claim or claim.status != "completed" or not claim.revision or not claim.current()
            or guard.report_session is None or guard.submitted or guard.is_set() or not guard.receipt_only
            or not guard.report_authorized or not guard.report_authorized()
            or type(samples) is not np.ndarray or samples.ndim != 1 or samples.dtype != np.float32
            or not samples.flags.owndata or not samples.flags.c_contiguous or not 0 < len(samples) <= 24 * 24000):
        return
    low, high = float(samples.min()), float(samples.max())
    if not (-1 <= low <= high <= 1 and (low < -.001 or high > .001)):
        return
    samples.flags.writeable = False
    digest = sha256(samples).digest()
    if guard.is_set() or not claim.current():
        return
    guard.report_proof = claim.prepared = object()
    guard.report_session.proof = _Proof(weakref.ref(samples), len(samples), digest,
                                       min(until, claim.when + 240, time.monotonic() + 60), guard.report_proof)


def _matches(claim, line, cloud):
    """本地只比较原句摘要，云端只认当前工作台重新签发的公开投影。"""
    if cloud:
        return not claim.local_digest and valid_cloud_line(line) and line == claim.line
    return type(line) is str and sha256(line.encode("utf-8")).digest() == claim.local_digest


def _intact(samples, proof):
    """限定原生单声道完整原件，拒绝截断、可变视图以及校验后被写入的样本。"""
    return (type(samples) is np.ndarray and not samples.flags.writeable and samples.flags.owndata
            and samples.ndim == 1 and samples.dtype == np.float32 and samples.flags.c_contiguous
            and len(samples) == proof.size and sha256(samples).digest() == proof.digest)


def report_samples(source, line, *, cloud, candidate=None):
    """只验证原签发、许可、原句及整段只读样本。候选可为现有未听缓冲，播放资格由调用方单独核对。"""
    claim = getattr(source, "report_claim", None)
    slot = getattr(source, "report_session", None)
    proof = slot.proof if slot else None
    if (not claim or not proof or source.report_proof is not proof.ticket or not claim.current()
            or source.submitted != proof.size or time.monotonic() >= proof.until or not _matches(claim, line, cloud)):
        return None
    try:
        if not source.report_authorized() or not all(check() for check in source.playback_permissions()):
            return None
    except (AttributeError, RuntimeError, TypeError):
        return None
    samples = proof.block() if candidate is None else candidate
    if (not _intact(samples, proof)
            or slot.proof is not proof or not claim.current() or time.monotonic() >= proof.until):
        return None
    return samples


def take_unheard(guard, pending, line, *, cloud):
    """正式查库换签之后，只借用本连接未听栏中被这一条查询直接替换的完整原声。"""
    claim = getattr(guard, "report_claim", None)
    source = getattr(pending, "guard", None)
    prior = getattr(source, "report_claim", None)
    slot = getattr(guard, "report_session", None)
    proof = slot.proof if slot else None
    if (not proof or not claim or not prior or proof.ticket is not claim.predecessor
            or source.report_proof is not proof.ticket or source.report_session is not slot
            or prior.active or prior.delivered or prior.version is not claim.version
            or prior.identifier != claim.identifier or prior.revision != claim.revision
            or not claim.reserved or not claim.current() or claim.delivered
            or source.submitted != proof.size or guard.is_set() or guard.submitted
            or not _matches(claim, line, cloud) or not _matches(prior, line, cloud)
            or time.monotonic() >= proof.until or not source.report_authorized
            or not source.report_authorized() or not guard.report_authorized or not guard.report_authorized()):
        return None
    samples = pending.pcm
    if (not _intact(samples, proof) or prior.delivered or guard.is_set()
            or slot.proof is not proof or time.monotonic() >= proof.until):
        return None
    # 新查到的结果仍有独立播放资格。用户若再次打断，从新凭据退还，不能借换签延长原件寿命。
    claim.predecessor = None
    seal_report(guard, samples, until=proof.until)
    if (guard.report_proof and slot.proof and guard.report_proof is slot.proof.ticket
            and not guard.is_set() and not prior.delivered and time.monotonic() < proof.until):
        return samples
    return None


def replay_report(devices, guard, line, *, cloud):
    """复核同一授权、版本、音色、设备与实际完整交付。缺任一证据就走原有复听路径。"""
    claim = getattr(guard, "report_repeat", None)
    source = getattr(devices, "_playback_last_guard", None)
    slot = getattr(guard, "report_session", None)
    proof = slot.proof if slot else None
    if (not claim or not proof or not claim.delivered or not claim.repeatable()
            or getattr(source, "report_proof", None) is not proof.ticket
            or source.report_claim is not claim or source.report_session is not slot
            or guard.is_set() or guard.submitted or guard.paused or guard.suspended
            or source.paused or source.suspended or source.generating or source.reviewing
            or source.last_played_at is None or source.first_audible is None
            or not source.consumed == source.submitted == proof.size
            or time.monotonic() >= proof.until or devices._clock() < devices.playback_active_until):
        return None
    # 本地开启新话轮会无条件结束旧标记，必须在结束前由原管线确认它已完整交付且仍然有效。
    if cloud and source.is_set() or not cloud and guard.preceding_report is not proof.ticket:
        return None
    samples = report_samples(source, line, cloud=cloud)
    if samples is None:
        return None
    # 声卡消费完成时只剩空视图。其他缓存、另一设备或同文任务持有的样本没有借用资格。
    tail = devices.pending_output
    authorized, revision, until = guard.report_authorized, guard.report_check, proof.until
    if (len(tail) or tail.base is not samples or devices._playback_last_guard is not source
            or not devices.playback.empty() or not claim.repeatable() or slot.proof is not proof
            or not authorized or not revision or not guard.bind_validity(
                lambda: authorized() and revision() and time.monotonic() < until)):
        return None
    slot.proof = None
    guard.report_repeat = None
    return samples
