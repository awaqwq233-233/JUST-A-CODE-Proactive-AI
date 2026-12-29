"""真实收件箱、手机话轮和声卡回调的重连与撤权。输入及语音均为内存合成，不开设备和外部服务。"""

import asyncio
import time
from types import SimpleNamespace

import numpy as np
import pytest

from src.brain.model_config import CLOUD_MODELS, MODEL
from src.omni import bailian_client, phone_work
from src.omni.phone_receipt import WORK_QUEUED, valid_cloud_line
from src.omni.phone_work import PhoneDesk
from test_bailian_prompt import answer, ask, forbidden, hear, replay, wave
from test_bailian_work import desk_session, drain, live
from test_phone_frame_permissions import speak
from test_phone_interrupt import local_phone


class _Phone:
    """模拟同一次启动中的连续设备连接，保留任务中心和文本显示，重新建立音频队列。"""

    def __init__(self, monkeypatch, cloud):
        """只替代生成音频、外部调度和取景。两种连接都使用真实播放与清理路径。"""
        self.cloud = cloud
        self.lines = []
        if cloud:
            self.session, _, self.desk, self.prompt = desk_session(monkeypatch)
            self.client = self.session.client
            self.client.callbacks.on_text_delta = self.lines.append
        else:
            self.desk = PhoneDesk(SimpleNamespace(brain_model=MODEL))
            self.open()

    def open(self):
        """重建语音连接和设备，所有旧连接的帧、输入与音频均不得进入。"""
        if self.cloud:
            self.session = replay(self.client)
            live(self.session)
        else:
            self.client, self.pipe, devices = local_phone()
            self.client._remaining_inputs = 80
            self.client._listening = True
            self.client._last_assistant_output = -10
            self.client.callbacks.on_text_delta = self.lines.append
            self.client._speech.offer_reply = self._emit
            self.pipe.phone_work = self.desk.open()
            self.session = SimpleNamespace(devices=devices)

    def _emit(self, identifier, text, guard):
        """只在原生朗读入口模拟整句合成。浮点值与百炼替身相同，便于核对样本顺序。"""
        assert identifier.endswith(":report") and text
        guard.generating = False
        self.session.devices.enqueue_complete_reply(np.full(12000, -.5, np.float32), guard)
        return True

    def post(self, name="a", state="needs_input"):
        """任务标记不同而播报内容相同，不按句子去重。"""
        self.desk.accepted(name)
        self.desk.event(state, dict(task_id=name, phone_session=self.desk.session,
                                    answer="这条合成摘要只用于本机。"))

    async def poll(self):
        """模拟语音双方安静，经过本机接收循环或云端空闲任务入口。"""
        if self.cloud:
            self.session.idle.quiet_since = -10
            self.session.idle.poll(self.session)
            turn = self.session.idle.reply
            if turn:
                await turn.check
                return turn.guard
        else:
            old = self.pipe.response_guard
            self.client._poll_phone(self.session.devices)
            if self.pipe.response_guard is not old:
                return self.pipe.response_guard
        return None

    def disconnect(self):
        """关闭单个连接。只有主动退出程序才关闭授权收件箱。"""
        if self.cloud:
            self.session._cancel_turns()
        else:
            self.pipe.invalidate()

    async def stop_voice(self):
        """用正式转写入口确认口头停播，不模拟用户取消后台工作。"""
        if self.cloud:
            await ask(self.session, "pause", "先别播")
            self.session._response_done(dict(id="pause", status="cancelled"))
        else:
            speak(self.pipe, "先别播")


@pytest.fixture(params=[False, True], ids=["gateway", "bailian"])
def route(request, monkeypatch):
    """每例只授予一次手机工作许可。失败也撤销所有临时对象。"""
    monkeypatch.setattr(bailian_client, "open_socket", forbidden)
    monkeypatch.setattr(bailian_client, "selected_voice", forbidden)
    device = _Phone(monkeypatch, request.param)
    try:
        yield device
    finally:
        device.desk.close()
        device.disconnect()


@pytest.mark.parametrize("action", ["other", "delete", "resume", "seen", "expired", "desk", "switch",
                                    "device", "disconnect", "stop", "connection"])
@pytest.mark.parametrize("already_heard", [False, True])
def test_report_revoked_before_next_input_poll(route, monkeypatch, action, already_heard):
    """两次收包之间发生的变化也能撤销整句和后半段。声卡绝不读取任务锁或查询任务中心。"""
    async def run():
        """先取得真实回执，改变状态后立即调用声卡，完全不运行前台轮询。"""
        route.post()
        guard = await route.poll()
        assert guard.submitted == 12000 and guard.report_claim is not None
        if already_heard:
            np.testing.assert_array_equal(hear(route.session), -.5)
        if action == "other":
            route.post("b")
            route.post("b", "deleted")
        elif action == "delete":
            route.post(state="deleted")
        elif action == "resume":
            route.post(state="running")
        elif action == "seen":
            route.desk.seen("a", "needs_input")
        elif action == "expired":
            guard.report_claim.when -= 241
        elif action == "desk":
            route.desk.close()
        elif action == "switch":
            route.desk.host.brain_model = CLOUD_MODELS[0]
        elif action == "device":
            route.client.consent_devices = False
        elif action == "disconnect":
            route.session.devices.disconnected = True
        elif action == "stop":
            route.client._stop.set()
        else:
            route.client._devices = None
        with monkeypatch.context() as m:
            # 即使生产代码错误地调用锁，也不阻塞测试。健康对照必须仍能连续播放。
            m.setattr(route.desk, "lock", None)
            m.setattr(route.desk, "report_current", forbidden)
            np.testing.assert_array_equal(hear(route.session), -.5 if action == "other" else 0.)
        assert guard.is_set() is (action != "other")
        assert guard.consumed == 1200 * (already_heard + (action == "other"))

    asyncio.run(run())


@pytest.mark.parametrize("action", ["unheard", "heard", "stop", "voice", "delete", "seen", "expired",
                                    "revoked", "switch", "changed", "in_flight"])
def test_only_unheard_report_returns_once_across_connections(route, action, monkeypatch):
    """A 播放前后掉线，B 在断线期间完成。同次授权按序播，听过、主动停播和失效的 A 不复活。"""
    async def run():
        """先在真实原声队列留下一句，再经真实的单连接关闭入口，使用同一收件箱重新建连。"""
        route.post()
        guard = await route.poll()
        claim = guard.report_claim
        old = route.session
        assert guard.submitted == 12000 and claim.active and claim.displayed
        if action == "heard":
            np.testing.assert_array_equal(hear(old), -.5)
        elif action == "stop":
            route.client._stop.set()
        elif action == "voice":
            await route.stop_voice()
        elif action == "delete":
            route.post(state="deleted")
        elif action == "seen":
            route.desk.seen("a", "needs_input")
        elif action == "revoked":
            route.client.consent_devices = False
        elif action == "switch":
            route.desk.host.brain_model = CLOUD_MODELS[0]
        elif action == "changed":
            route.post(state="running")
        if action == "in_flight":
            class Output(np.ndarray):
                """在复制首块与增加游标之间插入一次连接关闭，复现跨线程交错。"""

                def __setitem__(self, key, value):
                    """复制到模拟设备后先关闭连接，随后才轮到声卡记录实际交付。"""
                    super().__setitem__(key, value)
                    assert not guard.consumed and not claim.delivered
                    route.disconnect()
                    assert "a" in route.desk.reports

            output = np.empty((1200, 1), np.float32).view(Output)
            old.devices.speaker_callback(output, 1200, None, False)
            assert claim.delivered and guard.consumed == 1200
        else:
            route.disconnect()
        assert guard.is_set() and not hear(old).any()
        if action == "expired":
            # 即使跨过重连，240 秒仍按最初的签发时刻算。
            monkeypatch.setattr(phone_work, "time", SimpleNamespace(monotonic=lambda: time.monotonic() + 241))
        route.desk.host.brain_model = MODEL
        route.client.consent_devices = True
        route.client._stop.clear()
        route.post("b")
        route.open()
        if action == "unheard":
            restored = await route.poll()
            assert restored is not guard and restored.report_claim.identifier == "a"
            assert restored.report_claim.when == claim.when and restored.report_claim.retried
            assert not route.desk.report_current(claim.line)
            assert restored.report_claim.line == claim.line and valid_cloud_line(restored.report_claim.line)
            assert route.lines.count(str(claim.line)) == 1
            np.testing.assert_array_equal(hear(route.session, 12000), -.5)
            route.session.devices.playback_active_until = 0
            if route.cloud:
                route.session.idle.poll(route.session)
        other = await route.poll()
        assert other.report_claim.identifier == "b"
        np.testing.assert_array_equal(hear(route.session, 12000), -.5)
        assert not route.desk.next_report()

    asyncio.run(run())


def test_second_disconnect_cannot_loop_or_reveal_local_text(route):
    """只允许一次文字补报，私有正文不进入百炼，旧音频和旧凭据都不可重新播放。"""
    async def run():
        """模拟连续两次在已排队但未出声时断开。"""
        route.post(state="completed")
        for attempt in range(2):
            marker = await route.poll()
            assert marker and marker.report_claim.retried is bool(attempt)
            assert not marker.consumed and marker.submitted
            route.disconnect()
            assert not hear(route.session).any()
            route.open()
        assert not await route.poll() and len(route.lines) == 1
        if route.cloud:
            assert route.prompt.await_count == 2
            for call in route.prompt.await_args_list:
                assert valid_cloud_line(call.args[0]) and "合成摘要" not in call.args[0]
        else:
            assert "合成摘要" in route.lines[0]

    asyncio.run(run())


@pytest.mark.parametrize("question", ["帮忙整理一份报告", "三加五是多少", "停一下"])
def test_missing_automatic_done_does_not_block_reports_or_manual_tests(monkeypatch, question):
    """接管或丢弃的自动回答缺结束事件时，有限期限后允许空闲播报，迟到用量仍只结算一次。"""
    monkeypatch.setattr(bailian_client, "open_socket", forbidden)
    session, _, desk, _ = desk_session(monkeypatch)
    clock = SimpleNamespace(now=time.monotonic())
    monkeypatch.setattr(bailian_client, "time", SimpleNamespace(monotonic=lambda: clock.now))

    async def run():
        """不给第一句 done。下一问正常收尾后推进上行时钟，检验超时与真实的主声播放。"""
        try:
            first = await ask(session, "old", question)
            if first.check:
                await first.check
            drain(session)
            await ask(session, "fresh", "请讲个故事")
            answer(session, "fresh", "从前有座山。")
            drain(session)
            assert not session.turns
            desk.event("needs_input", {"phone_session": desk.session, "task_id": "notice"})
            clock.now += bailian_client._RESPONSE_IDLE - .01
            session._pump()
            session.idle.quiet_since = -10
            session.idle.poll(session)
            assert not session.client.test_phone_view("scene") and not session.idle.reply
            clock.now += .02
            session._pump()
            session.idle.quiet_since = -10
            session.idle.poll(session)
            await session.idle.reply.check
            np.testing.assert_array_equal(hear(session, 12000), -.5)
            drain(session)
            session.idle.poll(session)
            assert not session._outstanding and session.client.test_phone_view("scene")
            usage = dict(id="old", status="completed", usage=dict(input_tokens=10, output_tokens=6))
            for _ in range(2):
                session._output({"type": "response.audio.delta", "response_id": "old", "delta": wave(8192)})
                session._response_done(usage)
            stats = session.client.stats()
            assert not hear(session).any() and stats["phone_orphan_responses"] == 1
            assert stats["input_tokens"] == 14 and stats["output_tokens"] == 8
        finally:
            session._cancel_turns()
            desk.close()

    asyncio.run(run())


def test_local_cached_clip_caption_deduplicates_across_reconnect(monkeypatch):
    """同一固定句重连后重新匹配缓存。首句字幕只写一次，不能重用旧设备的排队声音。"""
    route = _Phone(monkeypatch, False)

    async def run():
        """让新旧连接取到可区分的合成样本，确认第二次只交付新连接的版本。"""
        route.desk.event("completed", dict(task_id="cached", phone_session=route.desk.session,
                                          phone_summary={"kind": "system", "answer": WORK_QUEUED}))
        try:
            for index, level in enumerate((.25, -.5)):
                route.client._native = SimpleNamespace(lookup=lambda text: np.full(12000, level, np.float32))
                route.client._speech.offer_reply = forbidden
                marker = await route.poll()
                assert marker.submitted == 12000 and route.client.stats()["phone_work_clips"] == 1
                if index == 0:
                    route.disconnect()
                    assert not hear(route.session).any()
                    route.open()
                else:
                    np.testing.assert_array_equal(hear(route.session, 12000), -.5)
            assert route.lines == [WORK_QUEUED]
        finally:
            route.desk.close()
            route.disconnect()

    asyncio.run(run())


@pytest.mark.parametrize("change", ["disconnect", "devices", "stop"])
def test_manual_test_rechecks_local_permission_after_frame_read(monkeypatch, change):
    """在读到画面的同一刻撤权或停机，不能接手调试，也不能在失效设备上领取下一条回执。"""
    route = _Phone(monkeypatch, False)
    devices = route.session.devices

    def capture():
        """模拟检测到最后一帧的同时另一线程结束采集。"""
        if change == "disconnect":
            devices.disconnected = True
        elif change == "devices":
            route.client.consent_devices = False
        else:
            route.client._stop.set()
        return b"camera"

    devices.test_frame = capture
    try:
        assert not route.client.test_phone_view("model")
        assert not route.pipe.take_label_request()
        route.post()
        assert asyncio.run(route.poll()) is None and len(route.desk.reports) == 1
    finally:
        route.desk.close()
        route.disconnect()


def test_unbound_orphan_keeps_position_but_releases_idle_after_timeout(monkeypatch):
    """提交后未收到 created，空闲入口到期恢复，但迟到响应仍占自己的位，不能答到新问里。"""
    monkeypatch.setattr(bailian_client, "open_socket", forbidden)
    session, _, desk, _ = desk_session(monkeypatch)
    clock = SimpleNamespace(now=time.monotonic())
    monkeypatch.setattr(bailian_client, "time", SimpleNamespace(monotonic=lambda: clock.now))

    async def run():
        """在过期后一瞬同时点击测试和开口，用当前问题抢占旧单击，最后逆序收尾。"""
        try:
            await session._speech_started({"item_id": "old"})
            session._committed({"item_id": "old"})
            session._transcription({"item_id": "old", "type": "conversation.item.input_audio_transcription.completed",
                                    "transcript": "停一下"})
            assert not session.turns and not session.client.test_phone_view("scene")
            clock.now += bailian_client._RESPONSE_IDLE + .1
            session._pump()
            assert session.client.test_phone_view("scene") and list(session._unbound) == ["old"]
            await session._speech_started({"item_id": "new"})
            session._committed({"item_id": "new"})
            session._response_created({"id": "late"})
            assert session.turn.response_id is None
            session._response_created({"id": "fresh"})
            session._transcription({"item_id": "new", "type": "conversation.item.input_audio_transcription.completed",
                                    "transcript": "给我讲个故事"})
            answer(session, "fresh", "从前有座山。", -8192, 1200)
            answer(session, "late", "旧问题。", 8192, 1200)
            np.testing.assert_array_equal(hear(session), -.25)
            assert not hear(session).any() and "旧问题" not in session.client.get_reply_text()
        finally:
            session._cancel_turns()
            desk.close()

    asyncio.run(run())


@pytest.mark.parametrize("change", ["keep", "disconnect", "device", "switch", "stop", "replace"])
@pytest.mark.parametrize("step", ["before", "waiting", "accepted"])
def test_disconnect_during_acceptance_cannot_release_old_work_or_audio(route, step, change):
    """断流发生在提交前就禁止受理。已提交的工作留在任务中心，旧提示不重放，不重复提交。"""
    from unittest.mock import Mock

    def apply(at):
        """只设置采集线程、界面或服务选择会改变的标记，不运行下一次协议轮询。"""
        if step != at:
            return
        if change == "disconnect":
            route.session.devices.disconnected = True
            route.session.devices.error = "模拟断流"
        elif change == "device":
            route.client.consent_devices = False
        elif change == "switch":
            route.desk.host.brain_model = CLOUD_MODELS[0]
        elif change == "stop":
            route.client._stop.set()
        elif change == "replace":
            route.client._devices = None

    def submit(*args, **kwargs):
        """模拟已受理，返回编号前连接变化。"""
        apply("accepted")
        return "job"

    manager = SimpleNamespace(submit=Mock(side_effect=submit))

    def start():
        """管理器准备完成但尚未提交时更换采集授权或连接。"""
        apply("waiting")
        return manager

    async def run():
        """通过两端真实规划、受理、回执合成入口验证，没有任何外部执行。"""
        route.desk.host.start_tasks = start
        apply("before")
        if route.cloud:
            item = await ask(route.session, "job", "帮忙整理一份报告")
            route.session._response_done({"id": "job", "status": "cancelled"})
            check = item.check
            spoken = route.prompt
        else:
            route.client._speech.offer_reply = spoken = Mock(return_value=True)
            speak(route.pipe, "帮忙整理一份报告")
            route.client._poll_phone(route.session.devices)
            check = route.client._phone_check
        if check:
            await asyncio.wait_for(check, 1)
        submitted = change == "keep" or step == "accepted"
        assert manager.submit.call_count == int(submitted)
        assert ("job" in route.desk.states) is submitted
        assert spoken.call_count == int(change == "keep")
        if change != "keep":
            assert not hear(route.session).any()

    asyncio.run(run())
