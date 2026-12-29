"""在真实手机话轮、工作台、播报队列和扬声器回调中检查品牌来源及授权。仅使用合成的内存输入。"""

import asyncio
import json
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from src.brain.model_config import BAILIAN_35B, MODEL
from src.omni import phone_labels, phone_search, phone_web, realtime_protocol
from src.omni.gateway_client import GatewayClient
from src.omni.phone_media import PhoneDevices
from src.omni.phone_work import PhoneDesk
from src.omni.response_gate import ResponseGate
from src.omni.task_pipeline import TaskPipeline, Utterance
from src.omni.task_speech import TaskSpeechQueue
from src.omni.visual_reply import VisualReply
from src.omni.voice_activity import VadSegmenter


FRAME = cv2.imencode(".jpg", np.broadcast_to(np.arange(640, dtype="uint8"), (480, 640)))[1].tobytes()
MARK = "标识上看起来写着森牧。"
STAGES = ("start", "review", "pending", "sent", "buffered", "queued", "playing")
SESSION = ("permission", "disconnect", "replace", "device_stop", "transcription", "cancel", "invalidate", "stop")
ROUTE = ("withdraw", "switch")


def checked(*lines):
    """从两个一致的 OCR 视图生成标准阅读回执，默认画面无字、无品类。"""
    return phone_labels._reading(json.dumps({"blocked": False, "views": [lines, lines]}))


def device():
    """只构造手机设备的内存缓冲，禁止启动采集、声卡或桥接进程。"""
    return PhoneDevices(input_device=None, output_device=None, camera=0)


def reject(*args, **kwargs):
    """误入其他联网路径或真实模型时立即失败。"""
    pytest.fail("不应发起额外检索或实际外部请求")


class Replay:
    """通过不同的合成声音区分品牌、普通兜底和静音，确认撤权前后的实际输出。"""

    def __init__(self, monkeypatch, source, *, stage="", action="", search=True):
        """使用真实本机授权判断，仅替换设备输入、视觉模型和最末级检索。"""
        self.source, self.stage, self.action = source, stage, action
        self.changed = False
        self.lines, self.spoken, self.reviews, self.searches = [], [], [], []
        self.owner = SimpleNamespace(brain_model=MODEL)
        self.desk = PhoneDesk(self.owner)
        self.client = client = GatewayClient(phone_usb=True, transcription_enabled=True, consent_devices=True,
                                             consent_brand_search=search, consent_reverse_search=search,
                                             phone_work_factory=self.desk.open)
        self.devices = client._devices = device()
        client._remaining_inputs = 45
        client.callbacks.on_text_delta = self.lines.append
        client._native = SimpleNamespace(lookup=lambda _: None)
        client._reviewer = SimpleNamespace(inspect=self.inspect)
        client._inspect_product = self.empty_shape
        self.pipe = client._pipeline = pipe = TaskPipeline(
            client.callbacks, decoder_factory=lambda *_: SimpleNamespace(request_stop=lambda: None))
        pipe.perception_only = pipe.phone_question_enabled = True
        pipe.begin_session()
        pipe.segmenter = VadSegmenter(detector=object(), mobile=True)
        self.work = pipe.phone_work = self.desk.open()
        self.queue = client._speech = TaskSpeechQueue(pipe, client.callbacks)
        monkeypatch.setattr(phone_labels, "read_labels", self.read_labels)
        monkeypatch.setattr(phone_web, "lookup_photo", self.lookup)
        monkeypatch.setattr(phone_web, "lookup_product", reject)
        monkeypatch.setattr(phone_search, "lookup", reject)

    def change(self, stage):
        """在指定的唯一边界变更授权，覆盖原声已合成和已向硬件交付一部分的窗口。"""
        if self.stage != stage:
            return
        assert not self.changed
        self.changed = True
        client, devices = self.client, self.devices
        if self.action == "withdraw":
            client.consent_brand_search = False
        elif self.action == "switch":
            client.consent_reverse_search, client.consent_web_search = False, True
        elif self.action == "permission":
            client.consent_devices = False
        elif self.action == "transcription":
            client.transcription_enabled = False
        elif self.action == "disconnect":
            devices.disconnected, devices.error = True, "USB disconnected"
        elif self.action == "replace":
            client._devices = device()
        elif self.action == "device_stop":
            devices.stop_event.set()
        elif self.action == "desk":
            self.desk.close()
        elif self.action == "model":
            self.owner.brain_model = BAILIAN_35B
        elif self.action == "work":
            self.work.close()
        elif self.action == "cancel":
            self.guard.set()
        elif self.action == "invalidate":
            self.pipe.invalidate()
        elif self.action == "stop":
            client.stop()
        else:
            pytest.fail("未定义的变更时序")

    def read_labels(self, jpeg, **kwargs):
        """强印字对照不依赖工作台审核；日用品与检索用相同的无字画面。"""
        assert jpeg is FRAME
        return checked("Apple") if self.source == "print" else checked()

    async def empty_shape(self, sequence, jpeg, guard, *, appearance=False):
        """没有品类的 MiniCPM 补看只能使用这张原帧。"""
        assert jpeg is FRAME and guard is self.guard and appearance
        return ""

    async def inspect(self, jpeg, question, cancelled, *, product=False, trademark=False):
        """模拟一次已加载的本机模型推理，遵循真实 inspect 的取消回调。"""
        assert jpeg is FRAME and question == "" and trademark and not product
        self.reviews.append(trademark)
        if self.source == "remote":
            return ""
        self.change("review")
        return "" if cancelled() else '{"物":"纯牛奶","牌":"森牧","据":"文字"}'

    async def lookup(self, jpeg, kind, category, count, cancelled, **kwargs):
        """公网分支只在最后的图片匹配边界返回一个合成型号，关闭网络也能检查设备权限。"""
        assert self.source == "remote" and jpeg is FRAME and not self.searches and kwargs["reverse"]
        self.searches.append(True)
        self.change("review")
        return "iPhone 15 Pro", "photo"

    async def synthesize(self, request, gate, visual):
        """下发真实协议文字、PCM 及终态，品牌用正值，兜底用负值。"""
        identifier, text = request["id"], request["text"]
        self.spoken.append(text)
        self.change("sent")
        samples = np.full(2400, .1 if "苹果" in text or "森牧" in text else -.1, dtype="float32")
        delta = dict(type="response.output.delta", task_speech_id=identifier)
        events = iter([dict(delta, kind="text", text=text),
                       dict(delta, kind="audio", audio=realtime_protocol.encode_pcm(samples)),
                       dict(type="task.speech", id=identifier, state="completed", audio_samples=len(samples)),
                       dict(type="session.closed")])

        async def recv():
            """允许整句已收齐但合成终态尚未到达时撤权。"""
            event = next(events)
            if event["type"] == "task.speech":
                self.change("buffered")
            return json.dumps(event)

        await asyncio.wait_for(self.client._receive(SimpleNamespace(recv=recv), self.devices, [], gate, visual), 2)

    def play(self):
        """从设备实际回调读出半句，避免将提交或字幕误记成用户耳机中可播的样本。"""
        block = np.zeros((1200, 1), dtype="float32")
        self.devices.speaker_callback(block, len(block), None, False)
        return np.count_nonzero(block > 0)

    async def run(self):
        """走完整的品牌意图、复读、合成和声卡回调，返回变更之后还能听见的品牌样本数。"""
        pipe = self.pipe
        sequence = pipe._response_started(candidate_frame=FRAME)
        turn = Utterance("synthetic", pipe.generation, time.monotonic(), None, False, sequence)
        pipe._decide_phone(turn, "这是什么牌子", "ok")
        self.guard = pipe.response_guard
        gate, visual = ResponseGate(pipe, self.client.callbacks), VisualReply(pipe)
        gate.poll()
        request = await visual.next_input(FRAME, gate, False, 45)
        assert request and request["kind"] == "brand"
        self.change("start")
        self.client._phone_caption(request["id"], visual, "看不清品牌。", self.devices)
        if self.client._phone_check:
            await asyncio.wait_for(self.client._phone_check, 2)
        self.change("pending")
        if speech := self.queue.next_input(True, 45):
            await self.synthesize(speech, gate, visual)
        self.change("queued")
        first = self.play()
        self.change("playing")
        second = self.play()
        assert self.changed == bool(self.stage)
        if self.stage == "playing":
            assert first == 1200
            return second
        return first + second


@pytest.mark.parametrize("search", [False, True])
def test_trademark_stays_in_one_local_turn(monkeypatch, search):
    """有无联网授权均只口述一次，既不启动外查，也不进入会话历史、工具、记忆和后续指代。"""
    trial = Replay(monkeypatch, "local", search=search)
    assert asyncio.run(trial.run()) == 2400
    assert trial.reviews == [True] and not trial.searches
    assert trial.lines == trial.spoken == [MARK]
    assert not trial.work.prior and not trial.work.plans and not trial.pipe.take_phone_work()
    assert not trial.desk.states and not trial.desk.reports
    assert not trial.client._recent and not trial.client._pending_text
    assert "森牧" not in json.dumps(trial.client.stats(), ensure_ascii=False)
    assert "森牧" not in json.dumps(asyncio.run(trial.client._init_message(None)), ensure_ascii=False)
    plan = trial.work.plan("帮我上网查一下刚才那个东西多少钱。")
    assert plan and plan.kind == "clarify" and not plan.prior


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("source,action", [
    *(("remote", change) for change in SESSION + ROUTE),
    *(("local", change) for change in SESSION + ("desk", "model", "work")),
])
def test_revocation_silences_queued_brand_audio(monkeypatch, source, action, stage):
    """已撤销的品牌不能再播放，允许本机在其余权限有效时单独播报非品牌提示。"""
    trial = Replay(monkeypatch, source, stage=stage, action=action, search=source == "remote")
    assert asyncio.run(trial.run()) == 0
    if stage in {"start", "review"}:
        assert not any("森牧" in text or "苹果" in text for text in trial.lines)
    if stage == "start":
        assert not trial.searches
        if action not in ROUTE:
            assert not trial.reviews


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("action", ROUTE)
def test_external_route_does_not_cancel_local_wordmark(monkeypatch, stage, action):
    """关闭或更换公网检索不影响另有许可、完全本机的商标复读。"""
    trial = Replay(monkeypatch, "local", stage=stage, action=action)
    assert asyncio.run(trial.run()) == (1200 if stage == "playing" else 2400)
    assert trial.spoken == [MARK] and not trial.searches


@pytest.mark.parametrize("stage", ["start", "pending", "buffered", "queued", "playing"])
def test_closing_tools_preserves_plain_local_reading(monkeypatch, stage):
    """机身双视图标识独立于本机工具，关闭工作台不应误伤已获准的普通本机识图。"""
    trial = Replay(monkeypatch, "print", stage=stage, action="desk", search=False)
    assert asyncio.run(trial.run()) == (1200 if stage == "playing" else 2400)
    assert not trial.reviews and not trial.searches
