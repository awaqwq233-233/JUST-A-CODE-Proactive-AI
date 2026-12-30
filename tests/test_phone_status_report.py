"""手机主动查结果和后台通知共用签发、声卡交付和撤回。仅临时记录及合成波形。"""

import asyncio
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from src.brain.agent import browser_tools
from src.brain.agent.task_manager import TaskManager
from src.brain.agent.task_store import TaskStore
from src.brain.model_config import CLOUD_MODELS
from src.omni.phone_receipt import valid_cloud_line
from test_bailian_prompt import answer, ask, forbidden, hear
from test_bailian_work import drain
from test_phone_frame_permissions import speak
from test_phone_report_overlap import _interrupt
from test_phone_report_reconnect import route


_FIRST = "请查一下北京今天的天气"
_SECOND = "请查一下南京今天的天气"
_RESULT = "刚才的查询结果是什么"
_REPEAT = "刚刚那条后台任务结果我没听清，再说一遍"
_A = "北京今天有小雨。"
_B = "南京今天有大风。"


class _Bench:
    """用真实语音分流和任务库核验结果归属。替代两端的语音生成，分开验证听到的话和屏幕字幕。"""

    def __init__(self, phone, tmp_path, *, runner=None, listener=None):
        """任务和语音记录只在本例中可见。除并发用例外，不启动后台执行器。"""
        self.phone, self.desk = phone, phone.desk
        self.manager = TaskManager(TaskStore(tmp_path / "records"), runner=runner or object(),
                                   on_event=listener or self.desk.event)
        if not runner:
            self.manager.start = Mock(return_value=None)
        self.desk.host.tasks = self.manager
        self.desk.host.start_tasks = lambda: self.manager
        self.desk.host.take_phone_inputs = forbidden
        self.desk.host.phone_event = Mock()
        self.lines, self.sequence = [], 0
        self.attach()

    def attach(self):
        """重连后重新替代语音入口，不复用旧声卡的采样或播放进度。"""
        if self.phone.cloud:
            self.phone.prompt.side_effect = self.narrate
        else:
            self.phone.client._speech.offer_reply = self.render

    def wave(self, line):
        """不同结果使用相反极性。第二条先给一小段低于听感门槛的底噪，覆盖跨回调的首次出声。"""
        self.lines.append(str(line))
        wave = np.full(12000, .75 if _A in line else -.75 if _B in line else -.5, np.float32)
        if _B in line:
            wave[:2307] = .0005
        return wave

    async def narrate(self, line, gate):
        """百炼只接收公开回执。设备、客户端和工作台均为实际会话组件。"""
        assert valid_cloud_line(line) and not gate()
        gate.requested = True
        return self.wave(line)

    def render(self, identifier, text, guard):
        """本机合成完成后从真实 Gateway 进入声卡队列，不打开设备。"""
        assert identifier.endswith((":task", ":report"))
        self.phone.client._deliver_output("audio", self.wave(text), self.phone.session.devices, guard, complete=True)
        guard.generating = False
        return True

    async def say(self, text, *, play=True):
        """经本机或云端接收实际转写，等待任务受理和播报入队，按需暂缓声卡播放。"""
        phone = self.phone
        self.sequence += 1
        item = f"request-{self.sequence}"
        before = len(self.lines)
        if phone.cloud:
            turn = await ask(phone.session, item, text)
            assert turn.plan and turn.check
            phone.session._response_done({"id": item, "status": "cancelled"})
            await asyncio.wait_for(turn.check, 3)
            guard = turn.guard
        else:
            guard = speak(phone.pipe, text)
            dispatch = phone.pipe.take_phone_work()
            assert dispatch and dispatch[1] is guard
            await asyncio.wait_for(phone.client._phone_task(dispatch, phone.session.devices), 3)
        assert len(self.lines) == before + 1
        if play:
            samples = hear(phone.session, 12000)
            assert np.max(np.abs(samples)) > .01
            drain(phone.session)
        return guard, self.lines[-1]

    async def submit(self, text):
        """核对每次口头委托都产生一项独立持久记录。"""
        count = len(self.manager.records)
        await self.say(text)
        assert len(self.manager.records) == count + 1
        return next(reversed(self.manager.records.values()))

    async def finish(self, text=_SECOND, answer=_B, *, notify=True):
        """工具仅返回合成天气。可延后最终通知，以模拟主动问进度早于调度消息。"""
        record = await self.submit(text)
        record.update(status="running")
        self.manager.store.save(record)
        self.manager.emit("running", record)
        record.update(status="completed", answer=answer, phone_summary={"kind": "forecast", "answer": answer})
        self.manager.store.save(record)
        if notify:
            self.manager.emit("completed", record)
        return record

    def reopen(self):
        """同次语音授权短断后只重建客户端连接，旧播放器不得出声。"""
        old = self.phone.session
        self.phone.disconnect()
        assert not hear(old).any()
        self.phone.open()
        self.attach()


@pytest.fixture
def bench(route, tmp_path):
    """所有普通用例均不运行任务执行线程。"""
    item = _Bench(route, tmp_path)
    yield item
    assert not item.manager.thread and not item.manager.read_thread


@pytest.mark.parametrize("early", [False, True])
def test_last_heard_is_first_audible_status_not_recent_submission(bench, early):
    """A 空闲播报、B 主动询问。B 开头的合成底噪和字幕不抢占 A 的复听资格。"""
    async def run():
        """用精确样本边界验收，两路都要复听 B，晚到的同版本完成消息不能再投递。"""
        phone = bench.phone
        first = await bench.finish(_FIRST, _A)
        original = await phone.poll()
        np.testing.assert_array_equal(hear(phone.session, 12000), .75)
        drain(phone.session)
        assert original.report_claim.identifier == first["task_id"]
        second = await bench.finish(notify=not early)
        guard, line = await bench.say(_RESULT, play=False)
        assert line == _B and guard.report_claim.identifier == second["task_id"]
        if early:
            bench.manager.emit("completed", second)
        assert not bench.desk.reports and guard.first_audible == 2307
        np.testing.assert_array_equal(hear(phone.session, 2307), np.float32(.0005))
        assert not guard.played_report and bench.desk.last_heard() is original.report_claim
        np.testing.assert_array_equal(hear(phone.session, 1), -.75)
        assert guard.played_report and bench.desk.last_heard() is guard.report_claim
        drain(phone.session)
        _, spoken = await bench.say(_REPEAT)
        assert spoken == _B
        assert await phone.poll() is None
        assert len(bench.manager.records) == 2

    asyncio.run(run())


@pytest.mark.parametrize("manual", [True, False], ids=["status", "idle"])
@pytest.mark.parametrize("interrupted", [0, 3])
def test_silent_prefix_interruptions_then_disconnect_restore_once(bench, manual, interrupted):
    """未出声时连续让路不耗重连资格。重连只补一次原结果，不重新发单、重复字幕或刷新原有效期。"""
    async def run():
        """再次开口只允许插问先答。重连后所有待播声音都从新设备生成。"""
        phone = bench.phone
        row = await bench.finish()
        guard = (await bench.say(_RESULT, play=False))[0] if manual else await phone.poll()
        original = guard.report_claim
        for index in range(interrupted):
            np.testing.assert_array_equal(hear(phone.session), np.float32(.0005))
            await _interrupt(phone, index, guard)
            assert not guard.played_report
            guard = await phone.poll()
            assert guard.report_claim.when == original.when and not guard.report_claim.retried
        np.testing.assert_array_equal(hear(phone.session), np.float32(.0005))
        assert bench.lines.count(_B) == 1
        bench.reopen()
        restored = await phone.poll()
        assert restored.report_claim.when == original.when and restored.report_claim.retried
        assert bench.lines.count(_B) == 2
        assert restored.report_claim.identifier == row["task_id"] and not original.active
        samples = hear(phone.session, 12000)
        np.testing.assert_array_equal(samples[2307:], -.75)
        drain(phone.session)
        assert restored.played_report and phone.lines.count(_B) == 1
        bench.reopen()
        assert await phone.poll() is None and len(bench.manager.records) == 1

    asyncio.run(run())


@pytest.mark.parametrize("change", ["delete", "expired", "voice", "device", "stop", "factory", "switch"])
@pytest.mark.parametrize("heard", [False, True])
def test_status_revoked_at_speaker_never_restores(bench, change, heard, monkeypatch):
    """一次显式查询的整句或余音受删除、到期、口头停播和原始授权约束。重连不恢复失效结果。"""
    async def run():
        """直接运行下一次声卡回调，不能依赖后续协议轮询或读工作台锁。"""
        phone = bench.phone
        job = await bench.finish()
        guard, _ = await bench.say(_RESULT, play=False)
        if heard:
            np.testing.assert_array_equal(hear(phone.session, 2450)[2307:], -.75)
        with monkeypatch.context() as patch:
            if change == "delete":
                bench.manager.delete(job["task_id"])
            elif change == "expired":
                guard.report_claim.when -= 241
            elif change == "voice":
                await phone.stop_voice()
            elif change == "device":
                patch.setattr(phone.client, "consent_devices", False)
            elif change == "stop":
                patch.setattr(phone.client, "_stop", Event())
                phone.client._stop.set()
            elif change == "factory":
                patch.setattr(phone.client, "phone_work_factory", forbidden)
            else:
                patch.setattr(bench.desk.host, "brain_model", CLOUD_MODELS[0])
            with monkeypatch.context() as audio:
                audio.setattr(bench.desk, "lock", None)
                audio.setattr(bench.manager, "phone_status", forbidden)
                assert not hear(phone.session, 12000).any() and guard.is_set()
            phone.disconnect()
            assert not bench.desk.reports
        phone.open()
        bench.attach()
        assert await phone.poll() is None
        assert (job["task_id"] in bench.manager.records) is (change != "delete")

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["heard", "in_flight", "double_disconnect", "reread"])
def test_status_side_effects_do_not_resubmit_or_restore_existing_read(bench, mode):
    """零交付只给一次短断恢复。读过、声卡交错、主动再次查同项时均不能产生补报。"""
    async def run():
        """在写入首块与推进游标之间关闭旧连接，覆盖回调和收件箱交错。"""
        phone = bench.phone
        job = await bench.finish(_FIRST, _A)
        guard, _ = await bench.say(_RESULT, play=mode == "reread")
        if mode == "in_flight":
            class _ClosingOutput(np.ndarray):
                """模拟输出已拷贝而回调尚未记账时连接恰好关闭。"""

                def __setitem__(self, key, value):
                    """关闭过程可先退回文字，稍后的首样本标识应阻挡同一项重播。"""
                    super().__setitem__(key, value)
                    assert not guard.played_report
                    phone.disconnect()
                    assert job["task_id"] in bench.desk.reports

            block = np.zeros((1200, 1), np.float32).view(_ClosingOutput)
            phone.session.devices.speaker_callback(block, 1200, None, False)
            assert guard.played_report
            phone.open()
            bench.attach()
        else:
            if mode == "heard":
                np.testing.assert_array_equal(hear(phone.session), .75)
            elif mode == "double_disconnect":
                bench.reopen()
                restored = await phone.poll()
                assert restored.report_claim.retried
            else:
                again, _ = await bench.say(_RESULT, play=False)
                assert again.report_claim is not guard.report_claim
            bench.reopen()
        assert await phone.poll() is None
        assert len(bench.manager.records) == 1 and job["status"] == "completed"

    asyncio.run(run())


@pytest.mark.parametrize("late", ["pause", "resume", "unversioned"])
def test_two_queued_tasks_never_look_like_a_unique_cancel_target(route, tmp_path, monkeypatch, late):
    """多项真实语音受理。首项占用后台执行器，另两项排队。迟到或缺失事件不能制造虚假的唯一对象。"""
    hold, entered, release, started = Event(), Event(), Event(), Event()
    monkeypatch.setattr(browser_tools, "close_browser", Mock())

    def stage(record, *, should_stop, **kwargs):
        """隔离长阶段，不运行工具或模型。等待期间持续保留第一项任务的执行权。"""
        record.update(status="running")
        started.set()
        assert hold.wait(10)
        if not should_stop():
            record.update(status="completed", answer="已经完成。")

    def listener(state, detail):
        """分别延迟暂停和恢复事件。初次排队不能与恢复排队混淆。"""
        if ((state == "paused" and late == "pause")
                or (state == "queued" and not detail.get("first_enqueue") and late == "resume")):
            entered.set()
            assert release.wait(8)
        route.desk.event(state, detail)

    bench = _Bench(route, tmp_path, runner=SimpleNamespace(run_stage=stage), listener=listener)

    async def run():
        """在调度层已恢复、手机尚未得知或刚收到乱序事件时立即控制。此时两份任务都符合状态。"""
        manager = bench.manager
        worker = None
        try:
            first = await bench.submit("帮我写一份关于新能源汽车的报告")
            assert await asyncio.to_thread(started.wait, 2)
            second = await bench.submit("帮我写一份关于绿化的报告")
            third = await bench.submit("帮我写一份关于地铁的报告")
            target = second["task_id"]
            if late == "unversioned":
                route.desk.event("paused", {"task_id": target, "phone_session": route.desk.session})
            else:
                if late == "resume":
                    manager.control(target, "pause")
                    worker = Thread(target=manager.resume, args=(target,))
                else:
                    worker = Thread(target=manager.control, args=(target, "pause"))
                worker.start()
                assert await asyncio.to_thread(entered.wait, 2)
                if late == "pause":
                    manager.resume(target)
                    release.set()
                    worker.join(2)
                    assert not worker.is_alive()
            assert route.desk.states[target] == ("paused" if late == "resume" else "queued")
            _, line = await bench.say("取消排队中的任务")
            assert "任务列表" in line
            assert first["status"] == "running" and second["status"] == third["status"] == "queued"
            assert all(not row["control"] for row in (first, second, third))
        finally:
            release.set()
            if worker:
                worker.join(2)
            manager.closing.set()
            hold.set()
            manager.close()
            assert not manager.error and not manager.thread.is_alive() and not manager.read_thread.is_alive()

    asyncio.run(run())


def test_interrupt_before_status_returns_cannot_save_spent_control(bench, monkeypatch):
    """查进度已用掉一次性计划，结果还没回来时插话，不能提示继续执行这次查库。"""
    async def run():
        """暂停同步读取的返回，真实插问先播完，后台完成结果仍有一次自动通知。"""
        row = await bench.finish()
        manager, phone = bench.manager, bench.phone
        entered, release = Event(), Event()
        status = manager.phone_status

        def blocked(*args, **kwargs):
            """控制线程已经读到任务结果，但还没把回执交给语音端。"""
            result = status(*args, **kwargs)
            entered.set()
            assert release.wait(5)
            return result

        monkeypatch.setattr(manager, "phone_status", blocked)
        if phone.cloud:
            turn = await ask(phone.session, "check", _RESULT)
            phone.session._response_done({"id": "check", "status": "cancelled"})
            task, guard = turn.check, turn.guard
        else:
            guard = speak(phone.pipe, _RESULT)
            task = asyncio.create_task(phone.client._phone_task(phone.pipe.take_phone_work(), phone.session.devices))
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            await _interrupt(phone, 11, guard)
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
        restored = await phone.poll()
        assert restored.report_claim.identifier == row["task_id"]
        np.testing.assert_array_equal(hear(phone.session, 12000)[2307:], -.75)

    asyncio.run(run())


@pytest.mark.parametrize("changed", [False, True])
def test_repeat_is_bound_to_already_heard_projection_after_second_check(bench, changed):
    """主动再问同一任务时被打断。仅原先已听的同版同文可复听，任务内容改变不能冒充已听。"""
    async def run():
        """第一次实际播放，第二次只入队。用户随后听到的结果必须来自第一次的证据。"""
        row = await bench.finish()
        first, _ = await bench.say(_RESULT)
        if changed:
            row.update(answer=_A, phone_summary={"kind": "forecast", "answer": _A})
            bench.manager.store.save(row)
        second, _ = await bench.say(_RESULT, play=False)
        await _interrupt(bench.phone, 22, second)
        assert first.played_report and not second.played_report
        _, text = await bench.say(_REPEAT)
        if changed:
            assert _A not in text and _B not in text and "没有可复听" in text
        else:
            assert text == _B
        assert await bench.phone.poll() is None

    asyncio.run(run())


@pytest.mark.parametrize("state", ["completed", "deleted", "paused"])
def test_progress_is_revoked_when_status_changes_before_playback(bench, state):
    """主动询问的排队信息尚未出声时，任务已经完成、删除或暂停，不播过时进度。"""
    async def run():
        """用真实存储和任务事件直接撤销整个已入队的前台回执。"""
        manager, phone = bench.manager, bench.phone
        row = await bench.submit(_FIRST)
        guard, line = await bench.say(_RESULT, play=False)
        assert "排队" in line
        if state == "deleted":
            manager.control(row["task_id"], "cancel")
            manager.delete(row["task_id"])
        elif state == "paused":
            manager.control(row["task_id"], "pause")
        else:
            row.update(status="completed", answer=_A, phone_summary={"kind": "forecast", "answer": _A})
            manager.store.save(row)
            manager.emit("completed", row)
        assert not hear(phone.session, 12000).any() and guard.is_set()
        drain(phone.session)
        report = await phone.poll()
        if state == "completed":
            assert report.report_claim.identifier == row["task_id"]
            np.testing.assert_array_equal(hear(phone.session, 12000), .75)
        else:
            assert report is None

    asyncio.run(run())


def test_private_status_disconnect_uses_only_original_cloud_projection(bench):
    """同次授权短断后本机继续读原有私有摘要，云语音从录入到复听始终只有允许公开的投影。"""
    async def run():
        """主动查、重连自动补报、复听都不得将本机文字交给云语音。"""
        manager, phone = bench.manager, bench.phone
        row = await bench.submit(_FIRST)
        row.update(status="completed", answer=_A)
        manager.store.save(row)
        manager.emit("completed", row)
        first, spoken = await bench.say(_RESULT, play=False)
        assert (_A in spoken) is (not phone.cloud)
        bench.reopen()
        recovered = await phone.poll()
        assert recovered.report_claim.identifier == row["task_id"]
        assert recovered.report_claim.when == first.report_claim.when
        assert hear(phone.session, 12000).any()
        drain(phone.session)
        _, heard = await bench.say(_REPEAT)
        assert spoken == heard
        if phone.cloud:
            assert _A not in repr(phone.prompt.await_args_list)
            assert not any(_A in text for text in phone.lines)
        else:
            assert _A in heard

    asyncio.run(run())


def test_background_keeps_running_through_conversation_and_waits_for_silence(route, tmp_path, monkeypatch):
    """后台写作、连续主动查进度和插问、短断、普通前台回答中完成，再到空闲一次播报和复听。"""
    started, finish, done = Event(), Event(), Event()
    monkeypatch.setattr(browser_tools, "close_browser", Mock())
    runs = []

    def stage(record, *, should_stop, **kwargs):
        """模拟一个长阶段。只有显式后台控制才能要求它停止，临时的前台声音不应产生控制标记。"""
        runs.append(record["task_id"])
        record.update(status="running")
        started.set()
        assert finish.wait(10)
        assert not should_stop()
        record.update(status="completed", answer=_A, phone_summary={"kind": "public_search", "answer": _A})

    def listener(state, detail):
        """完成发给真正的收件箱，再允许主测试线程检查声卡是否发生了抢播。"""
        route.desk.event(state, detail)
        if state == "completed":
            done.set()

    bench = _Bench(route, tmp_path, runner=SimpleNamespace(run_stage=stage), listener=listener)

    async def run():
        """真实调度器、前台转写和音频回调共同检查，所有合成语音只存在内存。"""
        manager = bench.manager
        try:
            record = await bench.submit("帮我写一份关于北京气候的报告")
            assert await asyncio.to_thread(started.wait, 2)
            for index in range(3):
                earlier, _ = await bench.say("刚才的任务进度怎么样了", play=False)
                await _interrupt(route, index, earlier)
                assert record["status"] == "running" and not record["control"]
                assert not await route.poll()
            bench.reopen()
            assert record["status"] == "running" and not record["control"]
            if route.cloud:
                await ask(route.session, "other", "法国的首都是什么")
                answer(route.session, "other", "巴黎。", -8192, 12000)
            else:
                guard = speak(route.pipe, "法国的首都是什么")
                samples = np.full(12000, -.25, np.float32)
                route.client._deliver_output("audio", samples, route.session.devices, guard, complete=True)
                guard.generating = False
            np.testing.assert_array_equal(hear(route.session, 3000), -.25)
            finish.set()
            assert await asyncio.to_thread(done.wait, 3)
            assert record["task_id"] in route.desk.reports and not await route.poll()
            np.testing.assert_array_equal(hear(route.session, 9000), -.25)
            drain(route.session)
            reported = await route.poll()
            assert reported.report_claim.identifier == record["task_id"]
            np.testing.assert_array_equal(hear(route.session, 12000), .75)
            drain(route.session)
            assert not await route.poll() and route.lines.count(_A) == 1
            _, replayed = await bench.say(_REPEAT)
            assert replayed == _A and runs == [record["task_id"]]
            assert record["status"] == "completed" and not record["control"]
        finally:
            finish.set()
            manager.close()
            assert not manager.error and not manager.thread.is_alive() and not manager.read_thread.is_alive()

    asyncio.run(run())


@pytest.mark.parametrize("change", ["work", "factory", "device", "model", "voice"])
def test_status_revocation_seen_by_callback_prevents_reuse_even_after_restore(bench, change, monkeypatch):
    """前台控制已有其他采集检查，短时撤权不能被它们截断后遗留一份仍可补播的文字或声音。"""
    async def run():
        """只有一次声卡回调观察到变化。权限值恢复后仍不可在同一连接或下一连接复用。"""
        phone = bench.phone
        await bench.finish()
        guard, _ = await bench.say(_RESULT, play=False)
        with monkeypatch.context() as patch:
            if change == "work":
                owner, name = (phone.session, "work") if phone.cloud else (phone.pipe, "phone_work")
                patch.setattr(owner, name, None)
            elif change == "factory":
                patch.setattr(phone.client, "phone_work_factory", forbidden)
            elif change == "device":
                patch.setattr(phone.client, "consent_devices", False)
            elif change == "model":
                patch.setattr(bench.desk.host, "brain_model", CLOUD_MODELS[0])
            elif phone.cloud:
                patch.setattr(phone.client, "voice", "test-other-voice")
            else:
                patch.setattr(phone.client, "_native", object())
            assert not hear(phone.session, 12000).any()
        assert not guard.report_claim.active
        assert await phone.poll() is None
        bench.reopen()
        assert await phone.poll() is None and bench.lines.count(_B) == 1

    asyncio.run(run())


@pytest.mark.parametrize("state", ["running", "pausing", "publishing"])
def test_newer_resume_overtakes_pending_pause(bench, state):
    """阶段退出时尚未投递暂停，用户已从 UI 恢复。收件箱应显示最新排队，不能卡住。"""
    async def run():
        """使用实际存储版本。较旧的排队广播及迟到的暂停都不得抢占新一版。"""
        row = await bench.submit(_FIRST)
        desk, manager = bench.desk, bench.manager
        key = row["task_id"]
        early = row.copy()
        row["status"] = state
        manager.store.save(row)
        manager.emit(state, row)
        manager.emit("queued", early)
        assert desk.states[key] == state
        row.update(status="paused", control="pause")
        manager.store.save(row)
        paused = row.copy()
        manager.resume(key)
        manager.emit("paused", paused)
        assert desk.states[key] == "queued"
        assert desk.next_report() is None

    asyncio.run(run())


def test_newer_retry_can_change_reason_even_if_queue_was_late(bench):
    """连续两次失败中间的排队消息晚到。只播最新原因，同次失败事件重放仍只通知一次。"""
    async def run():
        """在调度器快照间重排回调，逐一核对待播、已领和迟到的三个版本。"""
        row = await bench.submit(_FIRST)
        desk, manager = bench.desk, bench.manager
        row.update(status="failed")
        manager.store.save(row)
        old = row.copy()
        manager.emit("failed", old)
        before = desk.next_report()
        claim = desk.claim(before.cloud)
        assert claim.current()
        row.update(status="queued")
        manager.store.save(row)
        queued = row.copy()
        line = "我换了关键词，没查到与这次问题相符的公开资料。"
        row.update(status="failed", phone_summary={"kind": "public_search", "answer": line})
        manager.store.save(row)
        manager.emit("failed", row)
        assert not claim.current()
        assert desk.next_report().local == line
        manager.emit("failed", old)
        manager.emit("queued", queued)
        manager.emit("failed", row)
        assert desk.next_report() is None

    asyncio.run(run())
