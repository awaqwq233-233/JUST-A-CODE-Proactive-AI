"""手机双路话轮。开口、转写、原声入队和声卡交付可以交错，所有波形来自内存。"""

import asyncio

import numpy as np
import pytest

from src.omni import bailian_client, phone_web
from src.omni.bailian_client import BailianClient, _Conversation
from src.omni.media import LiveDevices
from src.omni.phone_dialogue import number_answer
from src.omni.phone_evidence import Evidence
from src.omni.phone_labels import SEARCH_MISS
from test_bailian_prompt import CONFIG, forbidden
from test_phone_interrupt import cloud_audio, cloud_done, cloud_start, render, transcribe, waves
from test_phone_suspend import COUNT, QUESTION, SEARCH, heard, phone, poll, say


SECOND = "六加七等于几"
THIRD = "九乘八等于几"


class _Session:
    """相同的开口剧本送入本机 Gateway 与百炼协议入口，比较声卡输出的每个采样。"""

    def __init__(self, cloud):
        """数列逐样本不同，三条短答和续问分别占用不同的负值。"""
        self.cloud, self.items = cloud, {}
        self.audio = {COUNT: waves(27361), QUESTION: np.full(9600, -.125, np.float32),
                      SECOND: np.full(9600, -.25, np.float32), THIRD: np.full(9600, -.375, np.float32)}
        self.offer = np.full(11991, -.5, np.float32)
        if cloud:
            self.client = BailianClient(settings=CONFIG, phone_usb=True)
            self.devices = LiveDevices(None, None, 0, streaming=True, playback_prebuffer_seconds=0)
            self.pipe = _Conversation(self.client, None, self.devices)
        else:
            self.client, self.pipe, self.devices = phone()
            self.client._native.lookup = {number_answer(q): v for q, v in self.audio.items()}.__getitem__
        self.client.resume_audio["count"] = self.offer

    async def open(self, key):
        """先只交付开口。云端正常提交并建立独立响应，本机持有待转写的候选编号。"""
        self.items[key] = await cloud_start(self.pipe, key) if self.cloud else self.pipe._phone_started()

    async def finish(self, key, text):
        """只给算式与数列制作原声。控制、旁白不得占用播放位置。"""
        turn = self.items[key]
        if self.cloud:
            transcribe(self.pipe, key, text)
            if text in self.audio:
                cloud_audio(self.pipe, "r-" + key, self.audio[text])
            cloud_done(self.pipe, key, number_answer(text) or "不应播放")
            if turn.check:
                await turn.check
        else:
            say(self.pipe, text, turn)
            await poll(self.client, self.devices, 3)

    async def say(self, key, text):
        """正常时序的完整话轮。"""
        await self.open(key)
        await self.finish(key, text)

    def hear(self, expected):
        """按指定长度读取实际播放回调，不用字幕或已入队长度代替播放进度。"""
        np.testing.assert_array_equal(render(self.devices, len(expected)), expected)

    async def first(self, heard=1251):
        """先播数列，再插问第一道算式，用户在续问中途已作决定。"""
        await self.say("start", COUNT)
        if heard:
            self.hear(self.audio[COUNT][:heard])
        await self.say("first", QUESTION)
        self.hear(np.r_[self.audio[QUESTION], self.offer[:1413]])


@pytest.fixture(params=[False, True], ids=["local", "cloud"])
def session(request, monkeypatch):
    """禁止访问语音服务或复刻素材，退出时一律撤销剩余波形。"""
    monkeypatch.setattr(bailian_client, "open_socket", forbidden)
    monkeypatch.setattr(bailian_client, "selected_voice", forbidden)
    device = _Session(request.param)
    try:
        yield device
    finally:
        if device.cloud:
            device.pipe._cancel_turns()
        else:
            device.pipe.invalidate()


@pytest.mark.parametrize("heard", [0, 1251, 27000])
@pytest.mark.parametrize("decision", ["继续数", "好"])
def test_next_opening_precedes_confirmation_transcript(session, heard, decision):
    """已入队未出声、半块和末尾不足一词时，都应先答接踵而来的问题，再确认原断点。"""
    async def run():
        """同时测试两次后开口。第一句为旁白，不能提前恢复；再次插问应立即让出临时答复。"""
        await session.first(heard)
        await session.open("z")
        await session.open("noise")
        await session.open("a")
        await session.finish("z", decision)
        session.hear(np.zeros(911))
        await session.finish("noise", "他说停一下")
        session.hear(np.zeros(1411))
        await session.finish("a", SECOND)
        session.hear(session.audio[SECOND][:1389])
        await session.say("third", THIRD)
        session.hear(np.r_[session.audio[THIRD], session.offer, np.zeros(971)])
        await session.say("resume", "继续数")
        session.hear(np.r_[session.audio[COUNT][heard:], np.zeros(111)])
        assert not session.pipe.interruption.saved and not session.devices._parked

    asyncio.run(run())


@pytest.mark.parametrize("later", ["他说不用数了", "别数了", "暂停一下", "不用了", "不"])
def test_confirmation_followed_by_background_or_stop(session, later):
    """后一句是转述才自动释放，确认停止清掉余音，暂时停顿仍须等明确同意。"""
    async def run():
        """三个分支都先确认声卡在后一句待判定时保持安静。"""
        await session.first()
        await session.open("resume")
        await session.open("later")
        await session.finish("resume", "继续")
        session.hear(np.zeros(1001))
        await session.finish("later", later)
        if later == "暂停一下":
            session.hear(np.zeros(8071))
            await session.say("again", "继续数")
        if later in ("他说不用数了", "暂停一下"):
            session.hear(session.audio[COUNT][1251:])
        session.hear(np.zeros(2011))
        assert not session.pipe.interruption.saved

    asyncio.run(run())


@pytest.mark.parametrize("after_offer", [False, True])
def test_brief_refusal_needs_a_heard_offer(session, after_offer):
    """同意和改口连在一起时，只有已听到续问的短拒绝可以撤销恢复。"""
    async def run():
        """两个开口都在同意转写前发生。未听到续问时先前明确的续数指令仍有效。"""
        await session.say("start", COUNT)
        session.hear(session.audio[COUNT][:1251])
        await session.say("first", QUESTION)
        session.hear(session.audio[QUESTION])
        if after_offer:
            session.hear(session.offer)
        await session.open("continue")
        await session.open("change")
        await session.finish("continue", "继续数")
        await session.finish("change", "不行")
        if not after_offer:
            session.hear(session.audio[COUNT][1251:])
        session.hear(np.zeros(2113))

    asyncio.run(run())


def test_unclaimed_local_reply_transfers_the_next_review():
    """原数列尚未被 Gateway 领取，确认后要重建播放游标。后开口仍能冻结这个新游标。"""
    async def run():
        """再次同意前不得播出重建的数列，接回后一次完整交付。"""
        session = _Session(False)
        try:
            say(session.pipe, COUNT)
            old = session.pipe.response_guard
            await session.say("first", QUESTION)
            session.hear(np.r_[session.audio[QUESTION], session.offer])
            await session.open("resume")
            await session.open("next")
            await session.finish("resume", "好")
            assert old.is_set() and session.pipe.response_guard is not old
            session.hear(np.zeros(871))
            await session.finish("next", SECOND)
            session.hear(np.r_[session.audio[SECOND], session.offer, np.zeros(831)])
            await session.say("confirm", "继续数")
            session.hear(np.r_[session.audio[COUNT], np.zeros(911)])
        finally:
            session.pipe.invalidate()

    asyncio.run(run())


@pytest.mark.parametrize("reply", ["不用了", "他让我不用了", "三加五等于多少"])
def test_brief_local_correction_never_opens_a_question(reply):
    """极短应答只接受对同一续问的拒绝，不可取图、把转述当停词或把极短片段升级为问题。"""
    async def run():
        """用真正的极短控制入口生成后一条候选，核对使用范围。"""
        session = _Session(False)
        try:
            await session.first()
            await session.open("continue")
            session.pipe.frame_at = forbidden
            session.items["short"] = session.pipe._phone_brief()
            assert session.items["short"] is not None
            await session.finish("continue", "好")
            await session.finish("short", reply)
            if reply != "不用了":
                session.hear(session.audio[COUNT][1251:])
            session.hear(np.zeros(2911))
        finally:
            session.pipe.invalidate()

    asyncio.run(run())


@pytest.mark.parametrize("later", ["不用了", "不行", "他说不用了", SECOND])
@pytest.mark.parametrize("asked", [False, True])
def test_unclaimed_search_waits_for_a_second_opening(monkeypatch, later, asked):
    """确认后另一句已开口时，连未领取的查图都不能先发。只允许原帧在真正恢复后派发一次。"""
    client, pipe, devices = phone()
    requests = []

    async def identify(fields, jpeg, *args, **kwargs):
        """使用固定反馈。不得访问识别模型或外站。"""
        requests.append(jpeg)
        return Evidence(SEARCH_MISS, {})

    async def run():
        """提示未出声也要冻结明确的续查，但不把没听到提示时的简答当作撤销。"""
        try:
            say(pipe, SEARCH)
            pipe.frame_at = lambda _: b"later"
            say(pipe, QUESTION)
            await poll(client, devices, 3)
            heard(devices, -.25)
            if asked:
                heard(devices, -.5)
            resume, another = pipe._phone_started(), pipe._phone_started()
            say(pipe, "继续查", resume)
            await poll(client, devices, 3)
            heard(devices, 0)
            assert not requests
            say(pipe, later, another)
            await poll(client, devices, 3)
            if later == SECOND:
                heard(devices, -.25)
                heard(devices, -.5)
                assert not requests
                say(pipe, "继续查")
                await poll(client, devices, 3)
            cancelled = later == "不用了" or asked and later == "不行"
            assert requests == ([] if cancelled else [b"original"])
            heard(devices, 0 if cancelled else .75)
            heard(devices, 0)
        finally:
            pipe.invalidate()

    monkeypatch.setattr(phone_web, "identify_local", identify)
    asyncio.run(run())


@pytest.mark.parametrize("mode", ["during_offer", "resuming", "resumed"])
@pytest.mark.parametrize("last", [THIRD, "他说不用了", "停一下"])
def test_answer_inherits_openings_before_its_first_sample(session, mode, last):
    """算式和新开口同时待转写时，临时答不能抢声卡。背景释放它，换问跳过它，停词清余音。"""
    async def run():
        """同一消费游标跨过确认、一次实际续播、三次候选和一条旁白，核对每一段声卡内容。"""
        await session.first()
        cursor = 1251
        if mode == "resumed":
            await session.say("go", "继续数")
            session.hear(session.audio[COUNT][cursor:2137])
            cursor = 2137
        if mode == "resuming":
            await session.open("go")
        await session.open("second")
        await session.open("noise")
        await session.open("last")
        if mode == "resuming":
            await session.finish("go", "继续数")
            session.hear(np.zeros(1200))
        await session.finish("second", SECOND)
        session.hear(np.zeros(1757))
        await session.finish("noise", "小王你看看")
        session.hear(np.zeros(1793))
        await session.finish("last", last)
        if last == "停一下":
            session.hear(np.zeros(41000))
        else:
            answer = THIRD if last == THIRD else SECOND
            session.hear(np.r_[session.audio[answer], session.offer, np.zeros(903)])
            await session.say("confirm", "接着数")
            session.hear(np.r_[session.audio[COUNT][cursor:], np.zeros(727)])
        assert not session.pipe.interruption.reviews and not session.pipe.interruption.saved

    asyncio.run(run())


def test_out_of_order_cloud_transcript_cannot_pause_the_newer_turn(monkeypatch):
    """百炼后开的句子先完成时不能反过来等旧转写。旧句晚到也不能插到新答前。"""
    async def run():
        """使用非排序项号和模拟的服务端事件，确认只对未决的后开口生效。"""
        monkeypatch.setattr(bailian_client, "open_socket", forbidden)
        monkeypatch.setattr(bailian_client, "selected_voice", forbidden)
        device = _Session(True)
        try:
            await device.first()
            await device.open("zzz")
            await device.open("aaa")
            await device.finish("aaa", THIRD)
            device.hear(device.audio[THIRD][:2461])
            await device.finish("zzz", SECOND)
            device.hear(np.r_[device.audio[THIRD][2461:], device.offer, np.zeros(917)])
        finally:
            device.pipe._cancel_turns()

    asyncio.run(run())
