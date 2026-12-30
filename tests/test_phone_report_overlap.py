"""手机两条语音链路的收件箱、连续插话和真实声卡队列。所有音频在内存合成。"""

import asyncio
from unittest.mock import Mock

import numpy as np
import pytest

from src.brain.model_config import CLOUD_MODELS
from test_bailian_prompt import answer, ask, hear
from test_bailian_work import drain
from test_phone_frame_permissions import speak
from test_phone_report_reconnect import _Phone, route


def _voices(route, samples=168000, *, level=-.5):
    """第一条报告和第二条报告使用相反波形，跟踪生成次数与不同任务之间的误用。"""
    generated = []

    def render():
        """同一公开字幕可以属于不同任务，第二次申请生成应当可以从声卡样本中辨别。"""
        generated.append(len(generated))
        return np.full(samples, level if len(generated) == 1 else -level, np.float32)

    def emit(identifier, text, guard):
        """本机经过 Gateway 整句核验后的正式入队入口，保留完整的工作台凭据。"""
        assert identifier.endswith(":report") and text
        route.client._deliver_output("audio", render(), route.session.devices, guard, complete=True)
        guard.generating = False
        return True

    async def narrate(line, gate):
        """百炼仅替代单次云端生成。收件箱、文字签发、抢话和播放仍走实际路径。"""
        assert line and not gate()
        gate.requested = True
        return render()

    if route.cloud:
        route.prompt.side_effect = narrate
    else:
        route.client._speech.offer_reply = emit
    return generated


async def _interrupt(route, index, old, *, token=None):
    """一次独立提问必须先完整播完，不能混入后台提示或让用户确认是否续播提示。"""
    session = route.session
    if route.cloud:
        item = f"interrupt-{index}"
        await ask(session, item, "法国的首都是什么")
        assert not session.interruption.saved
        answer(session, item, "巴黎。", -8192, 1200)
    else:
        guard = speak(route.pipe, "法国的首都是什么", token)
        assert not route.pipe.interruption.saved
        route.client._deliver_output("audio", np.full(1200, -.25, np.float32), session.devices, guard, complete=True)
        guard.generating = False
    assert old.is_set()
    np.testing.assert_array_equal(hear(session), -.25)
    assert not hear(session).any()
    drain(session)


def test_repeated_barge_in_keeps_signed_audio_until_first_sample(route):
    """连续四次正常插问都不能消耗失败额度，两个同文任务须各播一遍自己的整段波形。"""
    async def run():
        """每次交接后核实编号、最初时间和实际交付。后台第二件工作不被暂停。"""
        generated = _voices(route)
        route.post(state="completed")
        first = await route.poll()
        claim, before = first.report_claim, route.lines[0]
        issued = claim.when
        route.post("b", "running")
        current = first
        for index in range(4):
            await _interrupt(route, index, current)
            assert current.consumed == 0 and not claim.delivered
            assert route.desk.states["b"] == "running"
            current = await route.poll()
            assert current is not None and current is not first
            assert current.submitted == 168000 and current.report_claim is claim
            assert claim.identifier == "a" and claim.when == issued and not claim.retried
        assert len(generated) == route.lines.count(before) == 1
        if not route.cloud:
            assert route.pipe.counters["phone_report_deferred"] == 4
            assert route.client._stats["phone_work_report_reused"] == 4
            assert route.client._stats["phone_work_reports"] == 1
        np.testing.assert_array_equal(hear(route.session, 168000), -.5)
        assert current.consumed == 168000 and claim.delivered
        drain(route.session)
        assert await route.poll() is None
        route.post("b", "completed")
        second = await route.poll()
        assert second.report_claim.identifier == "b" and second.report_claim is not claim
        assert len(generated) == route.lines.count(before) == 2
        np.testing.assert_array_equal(hear(route.session, 168000), .5)
        drain(route.session)
        assert await route.poll() is None and not hear(route.session).any()

    asyncio.run(run())


@pytest.mark.parametrize("action", ["stop", "seen", "deleted", "expired", "heard", "factory", "work"])
def test_interrupted_report_does_not_survive_revocation_or_audible_start(route, action):
    """插问恢复后仍须守同一任务、工作台和到期时间。已经听到或要求停播的报告不再恢复。"""
    async def run():
        """在让路后变更权限或签发状态，即使字幕与下一条相同，也不能重新使用原语音。"""
        generated = _voices(route)
        route.post(state="completed")
        first = await route.poll()
        await _interrupt(route, 1, first)
        second = await route.poll()
        assert second.report_claim is first.report_claim
        if action == "stop":
            await route.stop_voice()
        elif action == "heard":
            np.testing.assert_array_equal(hear(route.session), -.5)
            await _interrupt(route, 2, second)
        elif action == "seen":
            route.desk.seen("a", "completed")
        elif action == "deleted":
            route.post(state="deleted")
        elif action == "expired":
            first.report_claim.when -= 241
        elif action == "factory":
            route.client.phone_work_factory = route.desk.open
        else:
            owner = route.session if route.cloud else route.pipe
            setattr(owner, "work" if route.cloud else "phone_work", route.desk.open())
        assert not hear(route.session).any()
        assert second.is_set()
        drain(route.session)
        for _ in range(3):
            assert await route.poll() is None and not hear(route.session).any()
        assert len(generated) == 1 and route.lines.count(route.lines[0]) == 1
        route.disconnect()
        assert not route.desk.reports

    asyncio.run(run())


@pytest.mark.parametrize("change", ["factory", "work"])
def test_hidden_report_cannot_reappear_after_rebinding(route, change):
    """即使在前台插问期间更换工作台，恢复旧指针也不能再次领取已撤销的旧语音。"""
    async def run():
        """在两次领取之间替换一次工作权限，切回后既不能补报也不能交给下次重连。"""
        _voices(route)
        route.post(state="completed")
        first = await route.poll()
        await _interrupt(route, 1, first)
        if change == "factory":
            owner, field, replacement = route.client, "phone_work_factory", route.desk.open
        else:
            owner, field = (route.session, "work") if route.cloud else (route.pipe, "phone_work")
            replacement = route.desk.open()
        original = getattr(owner, field)
        setattr(owner, field, replacement)
        try:
            assert await route.poll() is None
        finally:
            setattr(owner, field, original)
            if change == "work":
                replacement.close()
        assert await route.poll() is None and not hear(route.session).any()
        route.disconnect()
        assert not route.desk.reports

    asyncio.run(run())


@pytest.mark.parametrize("change", ["factory", "work", "device", "model"])
def test_speaker_observed_revocation_cannot_be_undone_between_polls(route, change):
    """仅声卡看到短暂撤权，下一次接收轮询前又恢复旧指针，也必须作废整条签发。"""
    async def run():
        """保留旧许可供模拟还原，但已被拒播的回执不能重领或归还。"""
        _voices(route)
        route.post(state="completed")
        first = await route.poll()
        if change == "factory":
            owner, field, value = route.client, "phone_work_factory", route.desk.open
        elif change == "work":
            owner, field = (route.session, "work") if route.cloud else (route.pipe, "phone_work")
            value = None
        elif change == "device":
            owner, field, value = route.client, "consent_devices", False
        else:
            owner, field, value = route.desk.host, "brain_model", CLOUD_MODELS[0]
        original = getattr(owner, field)
        setattr(owner, field, value)
        try:
            assert not hear(route.session).any()
        finally:
            setattr(owner, field, original)
        assert not first.report_claim.active
        assert await route.poll() is None
        route.disconnect()
        assert not route.desk.reports

    asyncio.run(run())


def test_report_reconnect_after_interruption_only_transfers_permission_and_text(route):
    """连接轮换只可归还同一授权的一条文字，不能带走旧音频，即使旧报告已经完成合成。"""
    async def run():
        """新一轮换不同极性的语音，确保重连时重新合成，字幕仍只出现一次。"""
        _voices(route, 12000)
        route.post(state="completed")
        first = await route.poll()
        await _interrupt(route, 1, first)
        route.disconnect()
        assert "a" in route.desk.reports
        route.open()
        _voices(route, 12000, level=.5)
        second = await route.poll()
        assert second.report_claim is not first.report_claim and second.report_claim.retried
        assert second.report_claim.when == first.report_claim.when
        assert route.lines.count(route.lines[0]) == 1
        np.testing.assert_array_equal(hear(route.session, 12000), .5)

    asyncio.run(run())


def test_generating_report_waits_for_speech_and_rejects_late_old_audio(route):
    """模拟生成尚未完成。云端只收齐已付费的请求，本机重约朗读且旧代次到达不能泄漏。"""
    async def run():
        """先让用户拿到答案，再模拟旧任务的音频到达，在下次空闲前必须保持静音。"""
        route.post(state="completed")
        session = route.session
        wave = np.full(12000, -.5, np.float32)
        if route.cloud:
            begun, ready = asyncio.Event(), asyncio.Event()

            async def render(line, gate):
                """已请求的云端语音可以完成一次，插问占用声卡期间不得提前放行。"""
                assert line and not gate()
                gate.requested = True
                begun.set()
                await ready.wait()
                return wave

            route.prompt.side_effect = render
            session.idle.quiet_since = -10
            session.idle.poll(session)
            turn = session.idle.reply
            await asyncio.wait_for(begun.wait(), 1)
            await _interrupt(route, 0, turn.guard)
            assert await route.poll() is None
            ready.set()
            await asyncio.wait_for(turn.check, 1)
        else:
            route.client._speech.offer_reply = Mock(return_value=True)
            for index in range(4):
                old = await route.poll()
                assert old.preparing() and not old.submitted
                await _interrupt(route, index, old)
                route.client._deliver_output("audio", -wave, session.devices, old, complete=True)
                assert not old.submitted
            route.client._speech.offer_reply = route._emit
        assert not hear(session).any()
        current = await route.poll()
        assert current.report_claim.identifier == "a"
        np.testing.assert_array_equal(hear(session, len(wave)), wave)
        assert current.report_claim.delivered
        if route.cloud:
            route.prompt.assert_awaited_once()
        drain(session)
        assert await route.poll() is None

    asyncio.run(run())


def test_persistent_generation_failure_is_bounded(route):
    """连续静默轮询不能不断请求同一条失效语音，后续任务仍应可以正常播报。"""
    async def run():
        """云端语音明确失败后不重复计费，本机原有一次失败重试额度保持不变。"""
        route.post(state="completed")

        def failed(identifier, text, guard):
            """原生朗读失败，未播放任何音频。"""
            guard.generating = False
            return True

        if route.cloud:
            route.prompt.side_effect = RuntimeError("模拟合成失败")
        else:
            route.client._speech.offer_reply = Mock(side_effect=failed)
        for _ in range(8):
            await route.poll()
            assert not hear(route.session).any()
        if route.cloud:
            route.prompt.assert_awaited_once()
        else:
            assert route.client._speech.offer_reply.call_count == 2
        assert len(route.lines) == 1
        _voices(route, 12000)
        route.post("b", "completed")
        recovered = await route.poll()
        assert recovered.report_claim.identifier == "b"
        np.testing.assert_array_equal(hear(route.session), -.5)

    asyncio.run(run())


@pytest.fixture
def gateway(monkeypatch):
    """恢复真实的 Gateway 语音任务队列，以内存事件替代模型回复。"""
    endpoint = _Phone(monkeypatch, False)
    del endpoint.client._speech.offer_reply
    try:
        yield endpoint
    finally:
        endpoint.desk.close()
        endpoint.disconnect()


@pytest.mark.parametrize("decision", ["question", "background", "stop", "mismatch"])
def test_gateway_verified_report_arrives_between_onset_and_final_transcript(gateway, decision):
    """复现前台已开口、模型此时交付七秒回执而转写尚未送达，未经核对的回答不能缓存。"""
    async def run():
        """真实调度、字面、样本数与队列校验。候选判明前声卡必须保持静音。"""
        gateway.post(state="completed")
        first = await gateway.poll()
        queue = gateway.client._speech
        request = queue.next_input(True, 80)
        name = request["id"]
        assert name.endswith(":report") and queue.active.phone_receipt
        token = gateway.pipe._phone_started()
        assert token < 0 and first.paused and first.preparing()
        assert queue.text_delta(name, request["text"])
        wave = np.full(168000, -.5, np.float32)
        queue.audio(name, wave)
        job = queue.event(dict(id=name, state="completed", audio_samples=len(wave) - (decision == "mismatch")))
        if decision == "mismatch":
            assert job is None and first.is_set() and not first.submitted
            speak(gateway.pipe, "法国的首都是什么", token)
            assert gateway.pipe.report_audio(first) is None
            assert not hear(gateway.session).any()
            return
        assert job.cancellation is first
        assembled = np.concatenate(job.pcm)
        gateway.client._deliver_output("audio", assembled, gateway.session.devices, first, complete=True)
        first.generating = False
        assert first.submitted == 168000 and not hear(gateway.session).any() and not first.consumed
        assert await gateway.poll() is None
        if decision == "stop":
            speak(gateway.pipe, "先别播", token)
            assert first.is_set() and not hear(gateway.session).any()
            assert await gateway.poll() is None
            return
        if decision == "background":
            speak(gateway.pipe, "小明你听见没有", token)
            assert not first.paused and not first.is_set()
            final = first
        else:
            await _interrupt(gateway, 0, first, token=token)
            assembled.fill(.75)
            final = await gateway.poll()
            assert final is not first and not first.consumed and final.report_claim is first.report_claim
        assert not queue.active and not queue.pending and len(gateway.lines) == 1
        np.testing.assert_array_equal(hear(gateway.session, len(wave)), wave)
        assert final.consumed == 168000
        assert gateway.pipe.report_audio(final) is None
        assert queue.counters["visual_completed"] == 1

    asyncio.run(run())


def test_gateway_report_cache_has_a_one_sentence_size_limit(gateway):
    """超过 24 秒的完整语音可以正常排队，插话后不得继续持有这段波形。"""
    async def run():
        """不以数组切片掩盖超额语音，恢复时申请新的完整语音。"""
        generated = _voices(gateway, 24 * 24000 + 1)
        gateway.post(state="completed")
        first = await gateway.poll()
        assert first.submitted > 24 * 24000 and gateway.pipe.report_audio(first) is None
        await _interrupt(gateway, 0, first)
        second = await gateway.poll()
        assert len(generated) == 2 and second.report_claim is first.report_claim
        np.testing.assert_array_equal(hear(gateway.session), .5)

    asyncio.run(run())


def test_bailian_permanent_queue_failure_does_not_resubmit_or_repeat_caption(monkeypatch):
    """百炼完成了合成但播报设备持续报错时，不能像用户插话一样循环重交。"""
    async def run():
        """模拟声卡入队异常并连续检查空闲，删去失效副本，不再重交同一回执。"""
        endpoint = _Phone(monkeypatch, True)
        try:
            generated = _voices(endpoint, 12000)
            endpoint.post(state="completed")
            failed = Mock(side_effect=RuntimeError("模拟播放队列失败"))
            monkeypatch.setattr(endpoint.session.devices, "enqueue_complete_reply", failed)
            for _ in range(8):
                await endpoint.poll()
            assert not hear(endpoint.session).any()
            assert len(generated) == failed.call_count == len(endpoint.lines) == 1
            assert endpoint.session.idle._unheard is None
        finally:
            endpoint.desk.close()
            endpoint.disconnect()

    asyncio.run(run())
