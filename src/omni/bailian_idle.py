"""单个手机百炼连接的低优先级语音。调试点击和排队的任务回执都让位于用户开口。"""

from dataclasses import dataclass
import queue
import time

import numpy as np

from .bailian_prompt import NarrationGuard
from .bailian_protocol import MAX_IMAGE_BYTES
from .phone_cloud import CloudReply
from .phone_receipt import CloudLine, valid_cloud_line


@dataclass(repr=False)
class _UnheardReport:
    """首个样本前可补播，开始播放后只留签发凭据以核对余音，不保存任务私有正文。"""

    line: CloudLine
    claimed: float
    owner: CloudReply | None = None
    gate: NarrationGuard | None = None
    pcm: object = None
    prepared: bool = False
    displayed: bool = False
    foreground: object = None
    voice: str = ""

    @property
    def guard(self):
        """借用主动查询时仅引用当轮播放标记，不持有它的图像、转写或回答对象。"""
        return self.owner.guard if self.owner is not None else self.foreground


class PhoneIdle:
    """点击只在界面线程入队。后台报告只在主连接的事件循环收取，二者均不占用户话轮。"""

    def __init__(self):
        """单格队列不能在断线重连后继续使用。"""
        self._click = queue.Queue(maxsize=1)
        self._epoch = 0
        self.reply = self.quiet_since = None
        self._unheard = None
        self._local_hold = None

    def queue_view(self, session, kind):
        """按键时只取一次已有的新鲜 JPEG 引用，不同步等待网络、摄像头或事件循环。"""
        epoch = self._epoch
        if (type(kind) is not str or kind not in ("scene", "model") or self.reply or self._click.full()
                or not session.room_for_side()):
            return False
        # 按键与轮询分属不同线程，保留按键时的查询资格，后来的新授权不能复用旧帧。
        access = session.client.search_validity(session.devices) if kind == "model" else None
        capture = getattr(session.devices, "test_frame", None)
        try:
            frame = capture() if callable(capture) else None
        except (RuntimeError, OSError):
            return False
        if (not isinstance(frame, bytes) or len(frame) > MAX_IMAGE_BYTES
                or not frame.startswith(b"\xff\xd8") or not frame.endswith(b"\xff\xd9")
                or epoch != self._epoch or self.reply or not session.room_for_side()):
            return False
        try:
            payload = (frame, access) if kind == "model" else frame
            self._click.put_nowait((kind, payload, time.monotonic(), epoch))
        except queue.Full:
            return False
        return True

    def take_unheard_report(self, session, guard, line):
        """前台查到同版同句，先从旧播报中移交，再由新话轮决定何时实际出声。"""
        from .phone_report_audio import take_unheard
        pending = self._unheard
        if (not pending or pending.voice != session.client.voice or pending.line != line
                or not self._authorized(session)):
            return None
        pcm = take_unheard(guard, pending, line, cloud=True)
        if pcm is not None and self._unheard is pending and not guard.is_set():
            self._unheard = None
            return pcm
        return None

    def keep_checked(self, session, guard, notice):
        """同连接的主动查询若还没出声，借用唯一未听栏保留已核验单句，不重申请语音。"""
        line, pcm, kind = notice
        claim = guard.report_claim
        if (self._unheard or not claim or kind != "phone_work_reply" or line is not claim.line
                or not valid_cloud_line(line) or not isinstance(pcm, np.ndarray)
                or pcm.ndim != 1 or pcm.dtype != np.float32 or not 0 < guard.submitted == len(pcm) <= 24 * 24000):
            return
        transfer = getattr(session.work, "transfer_checked", None)
        if callable(transfer) and transfer(guard):
            claim.displayed = True
            self._unheard = _UnheardReport(line, claim.when, pcm=pcm, prepared=True, displayed=True,
                                           foreground=guard, voice=session.client.voice)

    def cancel(self, *, keep_unheard=False):
        """开口让出声卡。尚未交付的结果等空闲再说，已出声、明确停播和退出的结果均不可复活。"""
        self._epoch += 1
        self.quiet_since = None
        self._local_hold = None
        turn, self.reply = self.reply, None
        pending = self._unheard
        if pending and (not keep_unheard or pending.guard.played_report):
            self._unheard = None
            if pending.owner and pending.owner is not turn:
                pending.owner.close()
        if turn:
            if self._unheard and pending.owner is turn and pending.gate and pending.gate.requested:
                # 已发出的请求允许收齐一次计费和同音色样本，随后只能在空闲时交付。
                turn.guard.set()
            else:
                turn.close()
        try:
            self._click.get_nowait()
        except queue.Empty:
            pass

    def opening(self):
        """已出声的通知先冻住声卡游标，真正的提问才丢弃余音。没出声的仍沿用一次性延期。"""
        self._local_hold = None
        pending = self._unheard
        if pending and self.reply and pending.owner is self.reply:
            guard = self.reply.guard
            if (guard.report_proof and guard.played_report and guard.consumed == guard.submitted
                    and self.reply.check.done() and not guard.is_set()):
                # 末块和新起音落在同一次轮询前。按自然播放完成释放暂存，不把完整声音误标成中断。
                self._unheard = self.reply = None
                self.cancel(keep_unheard=True)
                return None
            guard.paused = True
            if not guard.is_set() and guard.played_report and guard.consumed < guard.submitted:
                self.quiet_since = None
                pending.pcm = None
                return guard
        self.cancel(keep_unheard=True)
        return None

    def _release_noise(self, session):
        """云端没有给本地起音配对时，等短暂静音后释放原游标。已配对的起音由终稿裁决。"""
        if not self._local_hold:
            return
        guard, until = self._local_hold
        if not self.reply or self.reply.guard is not guard or guard.is_set():
            self._local_hold = None
        elif any(guard in group for group in session.interruption.reviews.values()):
            self._local_hold = None
        elif session.local_speech:
            self._local_hold = guard, time.monotonic() + 1
        elif time.monotonic() >= until:
            self._local_hold = None
            guard.paused = False

    def disconnect(self, session):
        """短断或轮换仅退还本次授权内未交付的文字。已提交的语音、画面和播放队列始终销毁。"""
        pending = self._unheard
        try:
            if (pending and session.client._view_allowed() and self._current(session, pending)
                    and not pending.guard.played_report):
                give_back = getattr(session.work, "return_report", None)
                if callable(give_back) and give_back(pending.guard):
                    session.client.count(phone_work_report_returned=1)
        finally:
            self.cancel()

    @staticmethod
    def _authorized(session):
        """空闲或正在插话时都要核对最初绑定的工作台，设备短断本身不撤销工作台授权。"""
        return (session.work is not None and session.work is session._session_work
                and session._work_factory is not None and session.client.phone_work_factory is session._work_factory
                and session.client.phone_usb is True and session.client.consent_devices is True
                and session.client.consent_cloud is True and not session.client._stop.is_set())

    def _current(self, session, pending):
        """手动询问过结果、任务状态改变、授权撤回或超时后，即使已有声音也不得再播。"""
        if (self._unheard is not pending or not self._authorized(session) or not valid_cloud_line(pending.line)
                or session.client.voice != pending.voice
                or not 0 <= time.monotonic() - pending.claimed <= 240):
            return False
        check = getattr(session.work, "report_current", None)
        try:
            return check(pending.line) is True if callable(check) else True
        except Exception:
            session.client.count(phone_work_report_failed=1)
            return False

    def _take_report(self, session, now):
        """前台连续安静一秒后才取一条一次性回执，签发信息在这里与实际合成前各校验一次。"""
        next_report = getattr(session.work, "next_report", None)
        if self.quiet_since is None:
            self.quiet_since = now
        if now - self.quiet_since < 1 or not callable(next_report) or not session._task_connected():
            return None
        if pending := self._unheard:
            if pending.guard.played_report or not self._current(session, pending):
                if pending.owner:
                    pending.owner.close()
                self._unheard = None
            else:
                return pending if pending.foreground is not None or pending.owner.check.done() else None
        try:
            report = next_report()
            if report is None:
                return None
            line = report.cloud
        except Exception:
            session.client.count(phone_work_report_failed=1)
            self.quiet_since = None
            return None
        if not valid_cloud_line(line):
            session.client.count(phone_work_invalid_receipt=1)
            self.quiet_since = None
            return None
        self._unheard = _UnheardReport(line, now, voice=session.client.voice)
        return self._unheard

    def poll(self, session, *, onset=None):
        """每个手机音频包最多接手一个请求。管理播报时只看状态，不等待合成或播放。"""
        if self._unheard and (not self._authorized(session) or self._unheard.voice != session.client.voice):
            # 暂时让出声卡时 owner 不在 reply 中。撤权必须立即销毁副本，不能等下一次空闲才检查。
            owner, self._unheard = self._unheard.owner, None
            if self.reply is owner:
                self.reply = None
            if owner:
                owner.close()
        if self._unheard and self._unheard.foreground and self._unheard.guard.played_report:
            self._unheard = None
        if onset is not None:
            guard = self.opening()
            if guard and not any(guard in group for group in session.interruption.reviews.values()):
                self._local_hold = guard, time.monotonic() + 1
            return
        self._release_noise(session)
        if self.reply:
            if self._unheard and self._unheard.owner is self.reply:
                guard = self.reply.guard
                if guard.played_report:
                    # 首个有效样本已交付，不再保留补播副本。直到最后一个样本，仍须按原凭据撤销余音。
                    self._unheard.pcm = None
                if guard.consumed and guard.consumed >= guard.submitted:
                    self._unheard = None
                elif self.reply.check.done() and not self._current(session, self._unheard):
                    self.cancel()
                    return
            if not self.reply.check.done() or self.reply.guard.recoverable():
                return
            self.reply = None
        if not session.room_for_side():
            self.quiet_since = None
            return
        now = time.monotonic()
        try:
            kind, payload, clicked, epoch = self._click.get_nowait()
        except queue.Empty:
            kind, payload = "report", self._take_report(session, now)
            if payload is None:
                return
        else:
            if epoch != self._epoch or not 0 <= now - clicked <= 1:
                session.client.count(phone_debug_skipped=1)
                return
        self.quiet_since = None
        self.reply = CloudReply(session.client, session.devices, None, None, False)
        if kind == "report":
            self.reply.guard.receipt_only = True
            voice, settings = session.client.voice, session.client.settings
            self.reply.guard.report_authorized = lambda *, reconnect=False: (
                self._authorized(session) and session.client.voice == voice and session.client.settings is settings)
            payload.owner, payload.foreground = self.reply, None
            bind = getattr(session.work, "bind_report", None)
            if callable(bind) and bind(payload.line, self.reply.guard) is False:
                self.cancel()
                return
        session._start_check(self.reply, self._deliver(session, self.reply, kind, payload))

    async def _prepare_report(self, session, turn, pending):
        """插话发生在合成提交后的，只收完已发请求。恢复时复用整段结果，不重复申请或重复计费。"""
        if pending.prepared:
            return

        def revoked():
            """前台插话不等于撤回后台任务。会话退出和撤回授权仍要立即取消。"""
            return (self._unheard is not pending or not session.side_connected() or not session._task_connected()
                    # 等播报槽位或握手期间可能已查看或删除。已发请求则收完账单，交付前另行核对。
                    or not gate.requested and not self._current(session, pending))

        gate = pending.gate = NarrationGuard(revoked, turn.guard)
        try:
            pending.pcm = await session.client.prompt_audio(pending.line, gate)
        except Exception:
            session.client.count(phone_work_report_failed=1)
            pending.pcm = None
        finally:
            pending.gate = None
        pending.prepared = not gate.deferred

    async def _deliver(self, session, turn, kind, payload):
        """同一个声卡队列交付整段副回复，不把结果插入主会话、记忆、工具或续播断点。"""
        def cancelled():
            """任何新开口或连接状态变化都可以撤销还在准备的副回复。"""
            return turn.cancelled() or self.reply is not turn or not session.room_for_side(starting=False)

        try:
            if cancelled():
                return
            if kind == "report":
                if (not self._current(session, payload) or not turn.guard.bind_validity(session.side_connected)
                        or not turn.guard.bind_validity(session._task_connected)):
                    return
                await self._prepare_report(session, turn, payload)
                if cancelled() or not payload.prepared or not self._current(session, payload):
                    return
                claim = turn.guard.report_claim
                turn.deliver_notice(payload.line, payload.pcm, "phone_work_report",
                                    caption=not payload.displayed and not (claim and claim.displayed))
                payload.displayed = True
                if claim:
                    claim.displayed = True
                if not turn.guard.submitted:
                    self._unheard = None
                session.callbacks.on_listen()
                return
            elif kind == "model":
                notice = await turn.debug_model(*payload)
            elif kind == "scene":
                result = await session.client._scene_audio(payload, cancelled)
                notice = (*result, "phone_debug_scene") if result else None
            else:
                return
            if cancelled():
                return
            if notice:
                turn.deliver_notice(*notice)
                session.callbacks.on_listen()
                return
        except Exception:
            # 辅助连接异常不重启主连接，不透传原始报文，取消任务继续向外传播。
            if cancelled():
                return
            if kind == "report" and self._unheard is payload:
                # 播放队列或输出回调异常不属于用户插话，不能反复申请、显示或排同一段声音。
                self._unheard = None
                turn.guard.set()
        session.client.count(phone_side_failed=1)
        session.callbacks.on_task_event("reply_audio_failed", {"code": "evidence_voice_missing"})
