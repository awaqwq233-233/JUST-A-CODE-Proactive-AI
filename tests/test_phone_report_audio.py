"""真实任务复查和两端声卡只借用原始已经完成播放的回执。服务及输入全部在内存模拟。"""

import asyncio
from collections import Counter
from types import SimpleNamespace

import numpy as np
import pytest

from src.omni import bailian_client
from src.omni.task_speech import TaskSpeechQueue
from test_bailian_prompt import Socket, ask, events, hear
from test_bailian_work import drain
from test_phone_frame_permissions import speak
from test_phone_report_reconnect import route
from test_phone_status_report import _A, _B, _FIRST, _REPEAT, _RESULT, bench


class _Voice:
    """本地走实际任务逐组校验和完整交付，百炼走 Manual 会话和终稿结算。"""

    def __init__(self, phone, monkeypatch):
        """只替换模型产生的事件。第一份和第二份同文合成使用相反极性，区分复用和重新生成。"""
        self.phone = phone
        self.requests = self.turn = 0
        self.text = _A
        self.size = 12000
        self.audio_gate = SimpleNamespace(counters=Counter(), poll=lambda **kw: ())
        self.hook(monkeypatch)

    def hook(self, monkeypatch):
        """重新连接后仍必须走真实客户端和新的输出队列。"""
        client = self.phone.client
        if self.phone.cloud:
            monkeypatch.setattr(bailian_client, "open_socket", self.socket)
            monkeypatch.setattr(client, "prompt_audio", bailian_client.BailianClient.prompt_audio.__get__(client))
        else:
            client._speech = TaskSpeechQueue(self.phone.pipe, client.callbacks)

    def socket(self, settings):
        """模拟同音色短句的语音与协议校验，不启动监听或网络连接。"""
        self.requests += 1
        return Socket(events(self.text, 8192 if self.requests == 1 else -8192, self.size))

    async def flush(self):
        """向本地原生任务逐组提交匹配文字、音频和终包，直到完整句实际进入声卡。"""
        if self.phone.cloud:
            return
        client = self.phone.client
        queue = client._speech
        while queue.pending:
            row = queue.next_input(True, 90)
            assert row and row["text"]
            self.requests += 1
            key = row["id"]
            assert queue.event(dict(id=key, state="accepted")) is None
            assert queue.text_delta(key, row["text"])
            pcm = np.full(self.size, .25 if self.requests == 1 else -.25, np.float32)
            assert queue.audio(key, pcm) is None
            packets = [dict(type="task.speech", id=key, state="completed", audio_samples=len(pcm)),
                       dict(type="session.closed")]
            await client._receive(Socket(packets), self.phone.session.devices, None, gate=self.audio_gate)

    async def say(self, words):
        """经实际转写和任务计划复查，返回该句的声卡标志。"""
        phone = self.phone
        self.turn += 1
        if phone.cloud:
            key = f"query-{self.turn}"
            turn = await ask(phone.session, key, words)
            phone.session._response_done(dict(id=key, status="cancelled"))
            await turn.check
            guard = turn.guard
        else:
            guard = speak(phone.pipe, words)
            dispatch = phone.pipe.take_phone_work()
            assert dispatch
            await phone.client._phone_task(dispatch, phone.session.devices)
        await self.flush()
        return guard

    async def original(self, manual=False):
        """完整听一条主动查到或自动播报的任务结果，然后越过设备尾音。"""
        if manual:
            first = await self.say(_RESULT)
        else:
            first = await self.phone.poll()
            await self.flush()
        assert first and first.submitted == self.size
        np.testing.assert_array_equal(hear(self.phone.session, self.size), .25)
        drain(self.phone.session)
        assert first.played_report
        return first


@pytest.mark.parametrize("manual", [False, True])
def test_verified_same_report_replays_without_new_synthesis(bench, monkeypatch, manual):
    """同一件任务的主动查询与空闲播报都能立即复听原声，不能二次合成、交办或领取下一项。"""
    async def run():
        """两种协议都可以从请求数和实际波形区分复用与重合成。"""
        phone = bench.phone
        row = await bench.finish(_FIRST, _A)
        voice = _Voice(phone, monkeypatch)
        first = await voice.original(manual)
        assert first.report_proof
        second = await voice.say(_REPEAT)
        assert voice.requests == 1
        assert second.submitted == first.submitted and second.report_claim is None
        np.testing.assert_array_equal(hear(phone.session, voice.size), .25)
        drain(phone.session)
        assert not await phone.poll() and not hear(phone.session).any()
        assert phone.client.stats()["phone_work_repeat_reused"] == 1
        assert list(bench.manager.records) == [row["task_id"]]
        assert phone.desk.last_heard() is first.report_claim

    asyncio.run(run())


@pytest.mark.parametrize("case", ["old_check", "new_revision", "expires", "incomplete", "other_output",
                                  "changed_samples", "detached", "another_run", "stopped", "read_only"])
def test_no_reuse_without_the_complete_original_device_block(bench, monkeypatch, case):
    """同文仍需一一核对状态版本、原设备自然存活的完整块、原始校验值及连接。"""
    from dataclasses import replace

    async def run():
        """除人为改变的一个条件外，其余任务资料与普通复听均保持可用，必须重新生成第二种波形。"""
        phone = bench.phone
        row = await bench.finish(_FIRST, _A)
        voice = _Voice(phone, monkeypatch)
        first = await voice.original()
        devices = phone.session.devices
        slot = first.report_session
        assert slot.proof and slot.proof.block() is devices.pending_output.base
        if case == "old_check":
            first.report_claim.revision = None
        elif case == "new_revision":
            bench.manager.acknowledge(row["task_id"])
        elif case == "expires":
            slot.proof = replace(slot.proof, until=0)
        elif case == "incomplete":
            first.consumed -= 1
        elif case == "other_output":
            devices.enqueue_complete_reply(np.full(1200, .125, np.float32), None)
            np.testing.assert_array_equal(hear(phone.session), .125)
            drain(phone.session)
        elif case in {"changed_samples", "read_only"}:
            source = slot.proof.block()
            source.flags.writeable = True
            if case == "changed_samples":
                source[-1] *= -1
                source.flags.writeable = False
        elif case == "detached":
            # 即使别处意外持有同一数组，设备放弃它后也不得使用。
            source = slot.proof.block()
            devices.pending_output = np.empty(0, np.float32)
            assert source is not None
        elif case == "another_run":
            bench.reopen()
            voice.hook(monkeypatch)
            assert slot.proof is None
        else:
            await phone.stop_voice()
            assert slot.proof is None
        second = await voice.say(_REPEAT)
        assert voice.requests == 2 and not phone.client.stats().get("phone_work_repeat_reused")
        assert second.report_claim is None
        np.testing.assert_array_equal(hear(phone.session, voice.size), -.25)
        assert len(bench.manager.records) == 1

    asyncio.run(run())


@pytest.mark.parametrize("case", ["delete", "changed", "stop", "mode", "permission", "voice", "expiry", "timeout"])
@pytest.mark.parametrize("started", [True, False])
def test_replay_is_revoked_through_its_last_sample(bench, case, started, monkeypatch):
    """复听已入队仍逐块核验任务版本、上限、设备、原音色和许可。无需接收循环介入。"""
    from src.brain.model_config import CLOUD_MODELS
    from src.omni import phone_report_audio

    async def run():
        """已播开头只撤销余音，尚未播放则整条作废。没有自动续播和第二次任务提交。"""
        phone = bench.phone
        row = await bench.finish(_FIRST, _A)
        voice = _Voice(phone, monkeypatch)
        first = await voice.original()
        deadline = first.report_session.proof.until
        second = await voice.say(_REPEAT)
        assert voice.requests == 1 and second.submitted
        if started:
            np.testing.assert_array_equal(hear(phone.session), .25)
        if case == "delete":
            bench.manager.delete(row["task_id"])
        elif case == "changed":
            bench.manager.store.save(row)
            bench.manager.emit("completed", row)
        elif case == "stop":
            await phone.stop_voice()
        elif case == "mode":
            phone.desk.host.brain_model = CLOUD_MODELS[0]
        elif case == "permission":
            phone.client.consent_devices = False
        elif case == "voice":
            if phone.cloud:
                phone.client.voice = "another-test-voice"
            else:
                phone.client._native = object()
        elif case == "expiry":
            first.report_claim.when -= 241
        else:
            monkeypatch.setattr(phone_report_audio, "time", SimpleNamespace(monotonic=lambda: deadline))
        with monkeypatch.context() as block:
            block.setattr(phone.desk, "lock", None)
            block.setattr(bench.manager, "phone_status", None)
            block.setattr(phone_report_audio, "sha256", None)
            assert not hear(phone.session, voice.size).any() and second.is_set()
        assert second.consumed == 1200 * started and not phone.desk.reports
        assert len(bench.manager.records) <= 1

    asyncio.run(run())


def test_release_last_block_keeps_no_audio_history(bench, monkeypatch):
    """原数组离开播放设备后可被立即回收。保留原播放标记、调度器和票据也不会延长声音寿命。"""
    import gc
    import weakref

    async def run():
        """保留弱凭据和票据，再由无关的新声音替换设备正在消费的底层数组。"""
        phone = bench.phone
        await bench.finish(_FIRST, _A)
        voice = _Voice(phone, monkeypatch)
        first = await voice.original()
        devices = phone.session.devices
        assert await phone.poll() is None
        watched = weakref.ref(devices.pending_output.base)
        proof = first.report_session.proof
        assert proof.block() is watched() and watched() is not None
        devices.enqueue_complete_reply(np.full(1200, .125, np.float32), None)
        np.testing.assert_array_equal(hear(phone.session), .125)
        drain(phone.session)
        gc.collect()
        assert watched() is None and proof.block() is None
        first.report_session.expire()
        assert first.report_session.proof is None

    asyncio.run(run())


@pytest.mark.parametrize("summary", [
    "北京今天温度15到21℃，降水概率40%。",
    "项目开始时间是2026-12-30，开放时间为14:40至16:30。",
    "展馆从十点开放到下午六点，最后入馆时间是下午五点。参观常设展览无需额外购票，特别展览按场次预约。",
])
def test_replay_matches_all_verified_groups_and_numeric_readout(bench, monkeypatch, summary):
    """复听要原样保留每一组已核验的声音，不漏末段，不重新生成日期、数字或单位。"""
    async def run():
        """本机逐组使用不同波形，云端结算提交给服务的逐字原稿。"""
        phone = bench.phone
        row = await bench.finish(_FIRST, summary)
        original = phone.desk.reports[row["task_id"]][1]
        voice = _Voice(phone, monkeypatch)
        voice.text, voice.size = str(original.cloud), 81000
        first = await phone.poll()
        await voice.flush()
        assert first.report_proof and first.submitted == voice.requests * voice.size
        expected = hear(phone.session, first.submitted)
        drain(phone.session)
        before = voice.requests
        repeated = await voice.say(_REPEAT)
        assert voice.requests == before and repeated.submitted == first.submitted
        np.testing.assert_array_equal(hear(phone.session, first.submitted), expected)

    asyncio.run(run())


def test_pending_same_line_is_not_consumed_by_replay(bench, monkeypatch):
    """第二份同文结果在复听前排好队。复听只引用曾经交付的第一份，另一项仍等待空闲。"""
    from test_phone_report_recall import register

    async def run():
        """先后核对两个签发对象，不能以文字相同为理由串号。"""
        phone = bench.phone
        row = await bench.finish(_FIRST, _A)
        voice = _Voice(phone, monkeypatch)
        first = await voice.original()
        second = register(phone, bench.manager, answer=_A)
        repeated = await voice.say(_REPEAT)
        assert voice.requests == 1 and repeated.report_claim is None
        np.testing.assert_array_equal(hear(phone.session, voice.size), .25)
        drain(phone.session)
        assert first.report_claim.identifier == row["task_id"]
        assert list(phone.desk.reports) == [second["task_id"]]
        pending = await phone.poll()
        await voice.flush()
        assert pending.report_claim.identifier == second["task_id"] and voice.requests == 2
        np.testing.assert_array_equal(hear(phone.session, voice.size), -.25)

    asyncio.run(run())


def test_literal_verifier_never_confers_playback_on_an_unheard_block(bench, monkeypatch):
    """验证原样本的公共函数不转移播放归属。复听仍须真实声卡交付，新签发覆盖后原件失效。"""
    from src.omni.phone_report_audio import report_samples

    async def run():
        """既有同连接只读副本可校验，篡改、换句或撤销后不得使用。"""
        phone = bench.phone
        row = await bench.finish(_FIRST, _A)
        voice = _Voice(phone, monkeypatch)
        original = await phone.poll()
        await voice.flush()
        line = original.report_claim.line if phone.cloud else _A
        samples = report_samples(original, line, cloud=phone.cloud)
        assert samples is not None and not samples.flags.writeable
        candidate = samples.copy()
        assert report_samples(original, line, cloud=phone.cloud, candidate=candidate) is None
        candidate.flags.writeable = False
        assert report_samples(original, line, cloud=phone.cloud, candidate=candidate) is candidate
        assert not original.played_report and phone.desk.last_heard() is None
        assert report_samples(original, _B, cloud=phone.cloud) is None
        assert report_samples(original, line, cloud=not phone.cloud) is None
        candidate.flags.writeable = True
        candidate[0] *= -1
        candidate.flags.writeable = False
        assert report_samples(original, line, cloud=phone.cloud, candidate=candidate) is None
        bench.manager.delete(row["task_id"])
        assert report_samples(original, line, cloud=phone.cloud) is None
        assert not hear(phone.session, voice.size).any()

    asyncio.run(run())


@pytest.mark.parametrize("samples,level,approved", [
    (576000, .25, True), (576001, .25, False), (1, 0., False),
    (12000, float("nan"), False), (12000, 1.5, False),
])
def test_weak_proof_limited_to_one_valid_24_second_mono_block(bench, samples, level, approved):
    """每个连接的单一凭据不接受超时长、纯静音、非有限或削波溢出的原件。"""
    from src.omni.phone_dialogue import PhoneGuard
    from src.omni.phone_report_audio import seal_report

    async def run():
        """只验证授权边界和样本边界，不把单独封存等同于听过。"""
        await bench.finish(_FIRST, _A)
        phone = bench.phone
        work = phone.session.work if phone.cloud else phone.pipe.phone_work
        receipt = work.next_report()
        guard = PhoneGuard()
        guard.report_authorized = lambda **kw: True
        guard.receipt_only = True
        assert work.bind_report(receipt.cloud, guard)
        pcm = np.full(samples, level, np.float32)
        seal_report(guard, pcm)
        assert bool(guard.report_proof) == approved and not guard.played_report
        assert phone.desk.last_heard() is None
        if approved:
            proof = guard.report_session.proof
            assert proof.block() is pcm and pcm.nbytes == 2304000
            assert not pcm.flags.writeable
            assert proof.until <= guard.report_claim.when + 240

    asyncio.run(run())


@pytest.mark.parametrize("manual", [False, True])
def test_real_partial_audio_cannot_be_borrowed(bench, monkeypatch, manual):
    """已听到开头即可明确要求复述，但原播放被截断，必须通过原有合成路径补读完整句子。"""
    async def run():
        """真正在声卡交付十分之一，然后在提问打断时核查第二次合成的反向样本。"""
        phone = bench.phone
        await bench.finish(_FIRST, _A)
        voice = _Voice(phone, monkeypatch)
        if manual:
            first = await voice.say(_RESULT)
        else:
            first = await phone.poll()
            await voice.flush()
        np.testing.assert_array_equal(hear(phone.session), .25)
        assert first.played_report and first.report_proof and first.consumed < first.submitted
        repeated = await voice.say(_REPEAT)
        assert first.is_set() and repeated.submitted == voice.size and voice.requests == 2
        np.testing.assert_array_equal(hear(phone.session, voice.size), -.25)

    asyncio.run(run())


@pytest.mark.parametrize("change", ["punctuation", "no_final_voice"])
def test_cloud_tolerated_variants_are_not_exact_voice_evidence(tmp_path, monkeypatch, change):
    """正常播报允许标点差异或缺省末包音色。复用必须有音色和逐字匹配的结算证据。"""
    from test_phone_report_reconnect import _Phone
    from test_phone_status_report import _Bench

    async def run():
        """省略一个独立证据时，只允许本轮完整播放，复听走新的结算。"""
        phone = _Phone(monkeypatch, True)
        lab = _Bench(phone, tmp_path)
        try:
            await lab.finish(_FIRST, _A)
            voice = _Voice(phone, monkeypatch)

            def variant(settings):
                """服务生成可正常朗读但不足以复用的合成事件。"""
                voice.requests += 1
                line = voice.text.rstrip("。") if change == "punctuation" else voice.text
                packets = events(line, 8192 if voice.requests == 1 else -8192, voice.size)
                if change == "no_final_voice":
                    packets[-1]["response"].pop("voice")
                return Socket(packets)

            monkeypatch.setattr(bailian_client, "open_socket", variant)
            first = await voice.original()
            assert not first.report_proof and first.played_report
            await voice.say(_REPEAT)
            assert voice.requests == 2
            np.testing.assert_array_equal(hear(phone.session, voice.size), -.25)
        finally:
            phone.disconnect()
            phone.desk.close()

    asyncio.run(run())


@pytest.mark.parametrize("manual", [False, True])
def test_exact_pending_report_answers_status_and_subsequent_repeat_once(bench, monkeypatch, manual):
    """插话问同一任务进度，未听报告、主动查询和复听最多使用一次合成。"""
    async def run():
        """断言交付前后归属、原波形、复听以及后续空闲无重复通知。"""
        phone = bench.phone
        row = await bench.finish(_FIRST, _A)
        voice = _Voice(phone, monkeypatch)
        first = await voice.say(_RESULT) if manual else await phone.poll()
        await voice.flush()
        assert first.report_proof and not first.played_report
        deadline = first.report_session.proof.until
        current = await voice.say(_RESULT)
        assert current.report_claim is not first.report_claim and not first.report_claim.active
        assert not current.played_report and not first.played_report
        assert voice.requests == 1
        assert phone.client.stats()["phone_work_query_reused"] == 1
        assert current.report_session.proof.until == deadline
        np.testing.assert_array_equal(hear(phone.session, voice.size), .25)
        drain(phone.session)
        assert current.played_report and not first.played_report
        assert phone.desk.last_heard() is current.report_claim
        await voice.say(_REPEAT)
        np.testing.assert_array_equal(hear(phone.session, voice.size), .25)
        drain(phone.session)
        assert not await phone.poll() and not hear(phone.session).any()
        assert voice.requests == 1 and list(bench.manager.records) == [row["task_id"]]

    asyncio.run(run())


@pytest.mark.parametrize("change", [
    "heard", "revision", "acknowledged", "stale", "modified", "writable", "incomplete",
    "wrong_claim", "expired", "different_connection", "new_signature", "no_audio",
])
def test_replaced_unheard_status_needs_all_original_evidence(bench, monkeypatch, change):
    """未听原件的各项条件独立失效时，用户明确查进度仍会取最新值重新说。"""
    from dataclasses import replace

    async def run():
        """同时核实二次合成的反向波形、未重做任务及无自动重播。"""
        phone = bench.phone
        row = await bench.finish(_FIRST, _A)
        voice = _Voice(phone, monkeypatch)
        first = await phone.poll()
        await voice.flush()
        original = first.report_claim
        pending = phone.session.idle._unheard if phone.cloud else phone.pipe._pending_report
        slot = first.report_session
        assert first.report_proof and original.prepared is slot.proof.ticket
        if change == "heard":
            np.testing.assert_array_equal(hear(phone.session, voice.size), .25)
            drain(phone.session)
        elif change == "revision":
            original.revision = None
        elif change == "acknowledged":
            bench.manager.acknowledge(row["task_id"])
        elif change == "stale":
            slot.proof = replace(slot.proof, until=0)
        elif change == "expired":
            original.when -= 241
        elif change in {"modified", "writable"}:
            wave = pending.pcm.copy()
            if change == "modified":
                wave[-1] *= -1
                wave.flags.writeable = False
            pending.pcm = wave
        elif change == "incomplete":
            pending.pcm = pending.pcm[:-3]
        elif change == "wrong_claim":
            original.prepared = object()
        elif change == "new_signature":
            first.report_proof = object()
        elif change == "different_connection":
            bench.reopen()
            voice.hook(monkeypatch)
            assert slot.proof is None
        else:
            pending.pcm = None
        latest = await voice.say(_RESULT)
        assert voice.requests == 2 and not phone.client.stats().get("phone_work_query_reused")
        np.testing.assert_array_equal(hear(phone.session, voice.size), -.25)
        drain(phone.session)
        assert latest.played_report and not await phone.poll()
        assert len(bench.manager.records) == 1

    asyncio.run(run())
