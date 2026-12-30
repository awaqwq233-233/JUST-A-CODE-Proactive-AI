"""两种手机入口的已播历史与型号回问。用合成协议事件替代外部服务，播放走正式声卡回调。"""

import asyncio
import json
from types import SimpleNamespace

import numpy as np
import pytest

from src.omni import bailian_client, bailian_prompt, realtime_protocol
from src.omni.phone_evidence import Evidence
from src.omni.phone_labels import SEARCH_MISS, LabelReading, readout_text
from src.omni.phone_recall import NO_RECALL, recall_request
from src.omni.visual_reply import VisualReply
from test_bailian import transcript
from test_bailian_prompt import answer, forbidden
from test_bailian_work import begin
from test_phone_frame_permissions import speak
from test_phone_interrupt import cloud_audio, cloud_done, cloud_start, render, transcribe, waves
from test_phone_product_followup import _LABEL, _PART, _Session, _photo


_IDENTIFY = "我手里这台手机是什么型号？"
_REPEAT = "刚才那台手机是什么型号来着？"
_CUP = "刚才手里的杯子是什么颜色来着？"
_BLUE = "这是一只蓝色的杯子。"
_SIZE = 12000


class _Socket:
    """内存 WebSocket，只有按序读取当前模型回复的能力。"""

    def __init__(self, request, level):
        """使用任务队列签出的编号和原文，音频包含可在交付时区分的振幅。"""
        text, name = request["text"], request["id"]
        pcm = realtime_protocol.encode_pcm(np.full(_SIZE, level, np.float32))
        self.events = iter((
            dict(type="task.speech", id=name, state="accepted"),
            dict(type="response.output.delta", task_speech_id=name, kind="text", text=text),
            dict(type="response.output.delta", task_speech_id=name, kind="audio", audio=pcm),
            dict(type="task.speech", id=name, state="completed", audio_samples=_SIZE),
            dict(type="session.closed", reason="end"),
        ))

    async def recv(self):
        """保留网关线上 JSON 验证和音频解码，不绑定端口。"""
        return json.dumps(next(self.events))


@pytest.fixture(params=[False, True], ids=["gateway", "bailian"])
def side(request, monkeypatch):
    """完整合成件含真实工作台归属、假任务管理器、可辨别画面、同音色补声替身及真声卡队列。"""
    monkeypatch.setattr(bailian_client, "open_socket", forbidden)
    monkeypatch.setattr(bailian_client, "selected_voice", forbidden)
    client = _Session(monkeypatch, request.param, jobs=True)
    client.manager.submit.side_effect = forbidden
    if client.cloud:
        client.devices = client.pipe.devices
    client.lines = []
    client.client.callbacks.on_text_delta = client.lines.append
    client.prompt.return_value = np.full(_SIZE, -.5, np.float32)
    try:
        yield client
    finally:
        client.close()


async def _local_audio(side, level):
    """由 Gateway 的真实接收循环完成文字、音频回执核对和历史登记。"""
    request = side.client._speech.next_input(True, 45)
    assert request
    assert await side.client._receive(_Socket(request, level), side.devices, None) == "end"
    return request["text"]


async def _view(side, question, caption, level):
    """模拟一问一答，不直接写历史索引、播放标记或播放游标。"""
    if side.cloud:
        side.index += 1
        key = str(side.index)
        turn = await begin(side.pipe, key)
        turn.frame = side.frame
        side.pipe._transcription(transcript(key, question))
        answer(side.pipe, key, caption, int(level * 32768), _SIZE)
        return turn.guard
    guard = speak(side.pipe, question)
    visual = VisualReply(side.pipe)
    gate = SimpleNamespace(sequence=side.pipe.response_sequence, blocked=False, responded=False)
    request = await visual.next_input(_photo(2), gate, False, 60)
    assert request and visual.request_jpeg is side.frame
    line = visual.caption(dict(id=request["id"], state="caption", text=caption))
    side.client._phone_caption(request["id"], visual, line, side.devices)
    assert await _local_audio(side, level) == caption
    return guard


def _heard(side, expected, count=_SIZE):
    """以实际交付的整个波形核实无混入、无缺块，正常结束后越过合成设备的尾音保护。"""
    np.testing.assert_array_equal(render(side.devices, count), expected)
    side.devices.playback_active_until = 0


def test_replay_uses_completed_original_and_not_new_view(side):
    """两件实物数秒内连续出现，问第一件时即使眼前已经是第三张图也不得调用新服务。"""
    async def run():
        """分别观察原声入队前后、实际交付和换物，检查重播的波形与字幕。"""
        first = await _view(side, "我手里这个杯子是什么颜色？", _BLUE, .125)
        assert not side.pipe.playback_history.find(_CUP)
        _heard(side, .125)
        assert side.pipe.playback_history.find(_CUP) is first.answer_copy
        side.frame = _photo(2)
        await _view(side, "换了一个，现在这个壶是什么颜色？", "这是一只白色的壶。", .25)
        _heard(side, .25)
        side.frame = _photo(1)
        final = await side.say(_CUP)
        assert final.replay_copy is first.answer_copy
        _heard(side, .125)
        assert side.lines[-1] == _BLUE and not render(side.devices).any()
        side.search.assert_not_awaited()
        side.prompt.assert_not_awaited()
        side.manager.submit.assert_not_called()

    asyncio.run(run())


@pytest.mark.parametrize("question", [
    "刚才右边那个黑的，你说是拿来干什么来着？", "帮我再说一遍刚才最左边鞋带的颜色。",
    "上一袋的净重你再告诉我一下。", "第一件那个银色的工具叫什么来着，别给我说现在这件。",
    "之前那台相机是什么型号？", "刚才你说的那款耳机是什么型号？", "上一只杯子的牌子是什么？",
    "方才那个机型再报一遍。", "我没有听清刚才那台手机是什么型号，再念一下。",
    "你刚刚报的机型是什么？", "刚才查到的型号再告诉我一次。", "我没有记住刚才那台的型号。",
])
@pytest.mark.parametrize("early", [False, True])
def test_missing_original_never_uses_current_frame_or_automatic_answer(side, question, early):
    """无已播记录时只交付范围说明，自动回答抢先到达或迟到都不能冒充原结论。"""
    async def run():
        """短句仅用当前授权的同音色通道，不允许查询新图、品牌或后台任务。"""
        assert recall_request(question) and bailian_prompt.permitted(NO_RECALL)
        guard = await side.say(question, early=early)
        assert not guard.replay_copy and not guard.work_plan and not guard.product_followup
        if side.cloud:
            assert side.pipe.turn.frame is None and not side.pipe.turn.fields
            assert side.prompt.await_args.args[0] == NO_RECALL
            _heard(side, -.5)
        else:
            assert side.pipe.turn_jpeg is None and side.pipe.visual_intent is None
            assert await _local_audio(side, .125) == NO_RECALL
            _heard(side, .125)
        assert side.lines == [NO_RECALL] and not render(side.devices).any()
        side.search.assert_not_awaited()
        side.manager.submit.assert_not_called()

    asyncio.run(run())


@pytest.mark.parametrize("question", [
    "第一个开关是什么颜色？", "帮我再说一遍", "上一份任务做到哪儿了",
    "根据刚才的手机查一下今天的价格", "他说刚才那个杯子是什么颜色",
    "请不要重播刚才那件的型号", "上一件的型号是什么，发给别人",
    "刚才你说的那款，把它的已知信息做成表格", "刚才的任务继续", "之前的事不说了，看看这双鞋",
    "我刚才没听清", "请记住刚才那个型号", "刚才那台手机，我说不要再查",
])
def test_recall_needs_a_whole_past_item_question(question):
    """当前排列、转述、否定、普通复述、授权检索或制件都不属于旧物回问。"""
    assert not recall_request(question)


@pytest.mark.parametrize("mode", ["heard", "missing", "expired", "revoked", "wrong_kind", "new_session"])
def test_verified_model_replay_requires_original_evidence_and_voice(side, mode):
    """完整型号原声直接重播，缺声只补读那份经验证的相似款原句，绝不重传图片或换用当前物品。"""
    async def run():
        """从独立查图返回单一证据，核对同声重读、重播、错对象、撤权和失效。"""
        if mode == "missing":
            if side.cloud:
                side.prompt.return_value = None
            else:
                side.client._remaining_inputs = 4
        source = await side.say(_IDENTIFY)
        if not side.cloud and mode != "missing":
            assert await _local_audio(side, -.5) == _LABEL
        receipt = source.model_receipt
        assert receipt and receipt.current() and receipt.caption == _LABEL
        assert not side.pipe.playback_history.find(_REPEAT)
        _heard(side, 0 if mode == "missing" else -.5)
        assert bool(side.pipe.playback_history.find(_REPEAT)) is (mode != "missing")
        if mode == "expired":
            receipt.until -= 46
        elif mode == "revoked":
            setattr(side.client, side.route, False)
            side.pipe.playback_history.expire()
            setattr(side.client, side.route, True)
        elif mode == "new_session":
            side.close()
            assert not receipt.current() and not receipt.caption and not receipt.clip.chunks
            return
        side.frame = _photo(2)
        side.client._remaining_inputs = 45
        side.prompt.return_value = np.full(_SIZE, .375, np.float32)
        count = side.prompt.await_count
        words = "刚才那台相机是什么型号？" if mode == "wrong_kind" else _REPEAT
        reply = await side.say(words, early=False)
        expected = _LABEL if mode in {"heard", "missing"} else NO_RECALL
        if mode == "heard":
            assert reply.replay_copy is source.answer_copy and side.prompt.await_count == count
            _heard(side, -.5)
        else:
            assert not reply.replay_copy
            if side.cloud:
                assert side.prompt.await_count == count + 1 and side.prompt.await_args.args[0] == expected
            else:
                assert await _local_audio(side, .375) == expected
            _heard(side, .375)
        assert side.lines == [_LABEL, expected]
        if mode == "missing":
            again = await side.say(_REPEAT)
            assert again.replay_copy is reply.answer_copy
            _heard(side, .375)
        if mode in {"revoked", "expired"}:
            assert not receipt.current() and not receipt.caption and not receipt.clip.chunks
        assert not render(side.devices).any()
        side.search.assert_awaited_once()
        side.lookup.assert_not_awaited()
        side.manager.submit.assert_not_called()

    asyncio.run(run())


def test_partial_model_clip_or_progress_never_replayed_as_final(side):
    """查证进度和只听到开头的型号均不构成已听完原声，重读时只用完整的签发结论。"""
    async def lookup(*args, **kwargs):
        """在查证真正返回前插入不同波形的进度声，不能写入最终回执的游标。"""
        progress = np.full(1200, -.625, np.float32)
        if side.cloud:
            side.pipe.turn.deliver_notice("正在核对。", progress, "phone_search_notice")
        else:
            marker = side.pipe.response_guard.progress_marker()
            side.client._deliver_output("audio", progress, side.devices, marker, complete=True)
        _heard(side, -.625, 1200)
        return Evidence(_LABEL, LabelReading("unclear"), "photo")

    async def run():
        """在第一个声音块后询问，只有新读的整句能进入耳机，不能从进度或中段开始。"""
        side.search.side_effect = lookup
        first = await side.say(_IDENTIFY)
        if not side.cloud:
            await _local_audio(side, -.5)
        _heard(side, -.5, 1200)
        assert first.submitted == _SIZE and first.consumed == 1200
        assert first.progress.consumed == 1200 and not side.pipe.playback_history.find(_REPEAT)
        side.prompt.return_value = np.full(_SIZE, .375, np.float32)
        repeated = await side.say(_REPEAT)
        assert not repeated.replay_copy and repeated.repeat_model is first.model_receipt
        if not side.cloud:
            assert await _local_audio(side, .375) == _LABEL
        _heard(side, .375)
        assert first.consumed == 1200 and first.answer_copy.played == 1200
        side.search.assert_awaited_once()
        side.manager.submit.assert_not_called()

    asyncio.run(run())


def test_two_real_receipts_for_similar_items_are_not_interchangeable(side):
    """两台同类手机几秒内接连出现，上一台和最近一台的原声必须按签发对象区分。"""
    async def run():
        """每次独立查图一次，回问只读旧音频，不能把较早的机型写回同物参数检索。"""
        first = await side.say(_IDENTIFY)
        if not side.cloud:
            await _local_audio(side, -.5)
        _heard(side, -.5)
        side.frame = _photo(2)
        second_line = "搜到的相似款是iPhone 15 Pro。"
        side.search.return_value = Evidence(second_line, LabelReading("unclear"), "photo")
        side.prompt.return_value = np.full(_SIZE, .125, np.float32)
        second = await side.say(_IDENTIFY)
        if not side.cloud:
            await _local_audio(side, .125)
        _heard(side, .125)
        assert second.model_receipt.caption == second_line
        again = await side.say("上一台手机的型号再说一遍。")
        assert again.replay_copy is first.answer_copy
        _heard(side, -.5)
        assert not side.trail.follows(_PART)
        last = await side.say(_REPEAT)
        assert last.replay_copy is second.answer_copy
        _heard(side, .125)
        assert side.search.await_count == 2
        assert side.lines == [_LABEL, second_line, _LABEL, second_line]
        side.manager.submit.assert_not_called()

    asyncio.run(run())


@pytest.mark.parametrize(("line", "question"), [
    ("搜到的相似款是Xbox Wireless Controller。", "上一张照片里的手柄具体是什么型号？"),
    ("搜到的相似款是索尼耳机，型号WH-1000XM5。", "刚才那个耳机的型号再说一遍。"),
])
def test_replay_preserves_exact_spoken_controller_or_headphones(side, line, question):
    """英文商品名的本机读法可以不同，但复述字幕仍须完整保留原相似款和具体代号。"""
    async def run():
        """不事先透露品类，换图后仅可使用上次读完的原声，不得另行改写型号。"""
        side.search.return_value = Evidence(line, LabelReading("unclear"), "photo")
        source = await side.say("这是什么型号？")
        if not side.cloud:
            assert await _local_audio(side, -.5) == readout_text(line)
        _heard(side, -.5)
        side.frame = _photo(2)
        replay = await side.say(question)
        assert replay.replay_copy is source.answer_copy
        _heard(side, -.5)
        assert side.lines == [line, line]
        side.search.assert_awaited_once()
        side.manager.submit.assert_not_called()

    asyncio.run(run())


def test_unidentified_successor_does_not_inherit_model(side):
    """新一台查不出型号时不能以第一台冒充。只有明确问上一台才允许取回第一台的原声。"""
    async def run():
        """从两次真实入队的查图回执开始，后两次回问均不再查图。"""
        first = await side.say(_IDENTIFY)
        if not side.cloud:
            await _local_audio(side, -.5)
        _heard(side, -.5)
        side.frame = _photo(2)
        side.search.return_value = Evidence(SEARCH_MISS, LabelReading("unclear"), "miss")
        await side.say(_IDENTIFY)
        if not side.cloud:
            await _local_audio(side, -.5)
        _heard(side, -.5)
        assert side.pipe.playback_history.resolve(_REPEAT) == (None, None)
        previous = "上一台手机是什么型号？"
        assert side.pipe.playback_history.find(previous) is first.answer_copy
        miss = await side.say(_REPEAT)
        assert not miss.replay_copy
        if not side.cloud:
            assert await _local_audio(side, .25) == NO_RECALL
        _heard(side, -.5 if side.cloud else .25)
        assert side.lines[-1] == NO_RECALL
        explicit = await side.say(previous)
        assert explicit.replay_copy is first.answer_copy
        _heard(side, -.5)
        assert side.lines[-1] == _LABEL and side.search.await_count == 2
        side.manager.submit.assert_not_called()

    asyncio.run(run())


def test_model_repetition_cannot_extend_or_break_same_item_part_lookup(side):
    """重听相同物品的结论后仍可继续追问部件，不能延长原同物期限或重新上传图片。"""
    async def run():
        """新问题仍用最初的同物凭证，不通过旧回答传递新的任务权限。"""
        first = await side.say(_IDENTIFY)
        if not side.cloud:
            await _local_audio(side, -.5)
        _heard(side, -.5)
        original = side.trail._model
        assert original is not None and side.trail.follows(_PART)
        until = first.model_receipt.until
        await side.say(_REPEAT)
        _heard(side, -.5)
        assert side.trail._model is original and first.model_receipt.until == until
        assert side.trail.follows(_PART)
        side.prompt.return_value = np.full(1200, -.5, np.float32)
        await side.say(_PART)
        assert "玻璃" in side.read()
        side.search.assert_awaited_once()
        side.manager.submit.assert_not_called()

    asyncio.run(run())


@pytest.mark.parametrize("history", [True, False])
def test_count_yields_to_recall_then_resumes_at_correct_sample(side, monkeypatch, history):
    """正在数数时问原来的物品，原声或缺记录提示都先播，确认后从原数列断点继续。"""
    async def run():
        """以不同波形区分旧物回答、缺记录提示、续播提示和具有唯一进度的数列。"""
        if history:
            await _view(side, "我手里这个杯子是什么颜色？", _BLUE, .125)
            _heard(side, .125)
        side.frame = _photo(2)
        count = waves()
        side.client.resume_audio["count"] = np.full(1200, -.75, np.float32)
        if side.cloud:
            original = await cloud_start(side.pipe, "count")
            transcribe(side.pipe, "count", "请从一数到二十")
            cloud_audio(side.pipe, "r-count", count)
            cloud_done(side.pipe, "count", "数列")
            counter = original.guard
        else:
            monkeypatch.setattr(side.client._native, "count_audio", lambda _: (count, ()))
            counter = await side.say("请从一数到二十")
        _heard(side, count[:1200], 1200)
        reply = await side.say(_CUP, early=True)
        assert counter.suspended and counter.consumed == 1200
        assert bool(reply.replay_copy) is history
        if not side.cloud:
            if not history:
                assert await _local_audio(side, -.5) == NO_RECALL
            side.client._poll_phone(side.devices)
        _heard(side, .125 if history else -.5)
        _heard(side, -.75, 1200)
        assert counter.consumed == 1200 and not render(side.devices).any()
        await side.say("继续数", early=False)
        _heard(side, count[1200:], len(count) - 1200)
        assert counter.consumed == len(count) and not side.pipe.interruption.saved
        side.manager.submit.assert_not_called()
        side.search.assert_not_awaited()

    asyncio.run(run())


def test_revoke_during_queued_replay_suppresses_tail_without_another_poll(side):
    """复述已开始后撤回初始查图权限，下一块声卡不得继续读取旧音频。"""
    async def run():
        """不再推进话轮，也不调用查询；仅靠原授权绑定撤销余音。"""
        await side.say(_IDENTIFY)
        if not side.cloud:
            await _local_audio(side, -.5)
        _heard(side, -.5)
        replay = await side.say(_REPEAT)
        _heard(side, -.5, 1200)
        setattr(side.client, side.route, False)
        assert not render(side.devices).any() and replay.is_set() and replay.consumed == 1200
        setattr(side.client, side.route, True)
        assert side.pipe.playback_history.resolve(_REPEAT) == (None, None)
        side.search.assert_awaited_once()

    asyncio.run(run())


@pytest.mark.parametrize("source", ["conflict", "unverified", "ordinary"])
def test_untrusted_caption_cannot_mint_model_receipt(side, source):
    """字面像商品回执的普通对话、冲突来源或无独立查证回复都不能登记为已核对型号。"""
    async def run():
        """先让候选正常经过前台，再验证没有从普通字幕产生型号身份。"""
        if source == "ordinary":
            guard = await _view(side, "我手里这件东西叫什么？", _LABEL, -.5)
        else:
            side.search.return_value = Evidence(_LABEL, LabelReading("unclear"), source)
            guard = await side.say(_IDENTIFY)
            if not side.cloud:
                await _local_audio(side, -.5)
        _heard(side, -.5)
        assert not guard.model_receipt
        assert side.pipe.playback_history.resolve(_REPEAT) == (None, None)
        old = await side.say(_REPEAT)
        assert not old.replay_copy and not old.repeat_model and side.lines[-1] == NO_RECALL
        assert side.search.await_count == int(source != "ordinary")
        side.manager.submit.assert_not_called()

    asyncio.run(run())


def test_cloud_verified_primary_keeps_exact_wave_not_another_helper(monkeypatch):
    """主声已给出与查证完全一致的整句时，首答与复述都不另行请求辅助语音。"""
    async def run():
        """模拟自动回答早于最终转写。比较主声、辅助声与重复时的错误自动猜测。"""
        side = _Session(monkeypatch, True)
        try:
            turn = await begin(side.pipe, "original")
            turn.frame = side.frame
            answer(side.pipe, "original", _LABEL, value=12288, size=_SIZE)
            side.pipe._transcription(transcript("original", _IDENTIFY))
            await turn.check
            np.testing.assert_array_equal(render(side.pipe.devices, _SIZE), .375)
            replay = await side.say(_REPEAT)
            assert replay.replay_copy is turn.guard.answer_copy
            np.testing.assert_array_equal(render(side.pipe.devices, _SIZE), .375)
            side.prompt.assert_not_awaited()
            side.search.assert_awaited_once()
        finally:
            side.close()

    asyncio.run(run())


@pytest.mark.parametrize("cloud", [False, True])
@pytest.mark.parametrize("official", [False, True])
def test_compound_answer_only_rereads_independently_issued_model(monkeypatch, cloud, official):
    """复合答复中的材质或用途不能混成型号原声，只可重读其中单独核实的原型号句。"""
    async def run():
        """首问实际合成整句或两段相邻音频，复问只补读一个型号且不重查部件。"""
        side = _Session(monkeypatch, cloud, **({} if official else {"body": ""}))
        try:
            guard = await side.say("这台手机是什么型号？后盖是什么材质？")
            assert bool(guard.product_spec) is official
            assert "玻璃" in side.client.get_reply_text()
            if cloud:
                assert render(side.pipe.devices, 24000).any()
            else:
                side.read()
            receipt = guard.model_receipt
            assert receipt.current() and receipt.caption == _LABEL and receipt.clip is None
            calls = side.lookup.await_count
            side.frame = _photo(2)
            repeated = await side.say(_REPEAT)
            assert repeated.repeat_model is receipt and not repeated.replay_copy
            if cloud:
                assert side.prompt.await_args.args[0] == _LABEL
                np.testing.assert_array_equal(render(side.pipe.devices), -.5)
            else:
                assert await _local_audio(side, .125) == _LABEL
                _heard(side, .125)
            assert side.lookup.await_count == calls
            side.search.assert_awaited_once()
        finally:
            side.close()

    asyncio.run(run())
