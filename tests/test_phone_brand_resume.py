"""从本地单问品牌到可播整句的插话回归。设备、OCR、模型及网络均使用内存合成输入。"""

import asyncio
from collections import deque
import json
import threading
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from src.omni import phone_labels, phone_web, realtime_protocol
from src.omni.gateway_client import GatewayCallbacks, GatewayClient
from src.omni.phone_interrupt import RESUME_CUES
from src.omni.response_gate import ResponseGate
from src.omni.task_pipeline import TaskPipeline, Utterance
from src.omni.task_speech import TaskSpeechQueue
from src.omni.visual_reply import VisualReply
from src.omni.voice_activity import VadSegmenter


def speech_events(request):
    """用请求原文和非静音样本生成真实协议回执，交由客户端核对并向设备整句交付。"""
    identifier = request["id"]
    delta = {"type": "response.output.delta", "task_speech_id": identifier}
    samples = np.full(24000, .05, dtype="float32")
    yield dict(type="task.speech", id=identifier, state="accepted")
    yield dict(delta, kind="text", text=request["text"])
    yield dict(delta, kind="audio", audio=realtime_protocol.encode_pcm(samples))
    yield dict(type="task.speech", id=identifier, state="completed", audio_samples=len(samples))


@pytest.mark.parametrize("reverse", [False, True], ids=["web", "reverse"])
@pytest.mark.parametrize("choice,early", [("", False)] + [
    (answer, arrived) for answer in ("继续", "不用了", "停止") for arrived in (True, False)
])
def test_brand_lookup_reaches_playback_only_when_resumed(monkeypatch, reverse, choice, early):
    """检索在暂停中或恢复后返回，均只能查一次。仅有字幕或任务完成回执不能算播报通过。"""
    lines, audio, requests, searches = [], [], [], []
    callbacks = GatewayCallbacks()
    callbacks.on_text_delta = lines.append
    client = GatewayClient(phone_usb=True, transcription_enabled=True, consent_devices=True, callbacks=callbacks,
                           consent_brand_search=True, consent_web_search=not reverse, consent_reverse_search=reverse)
    pipe = TaskPipeline(callbacks, decoder_factory=lambda *_: SimpleNamespace())
    pipe.phone_question_enabled = pipe.perception_only = True
    pipe.begin_session()
    pipe.segmenter = VadSegmenter(detector=object(), mobile=True)
    gate, visual = ResponseGate(pipe, callbacks), VisualReply(pipe)
    queue = client._speech = TaskSpeechQueue(pipe, callbacks)
    client._native = SimpleNamespace(lookup=lambda _: None)
    client.resume_audio = {}
    gray = np.broadcast_to(np.linspace(50, 170, 640, dtype="uint8"), (480, 640))
    frame = cv2.imencode(".jpg", gray)[1].tobytes()
    reading = phone_labels._reading('{"blocked":false,"views":[[],[]]}')
    monkeypatch.setattr(phone_labels, "read_labels", lambda *args, **kwargs: reading)
    release = asyncio.Event()

    async def lookup(jpeg, kind, category, count, cancelled, **kwargs):
        """只替换最后的检索边界，要求沿用原帧和原始授权。"""
        assert jpeg is frame and kwargs["reverse"] is reverse and not cancelled()
        searches.append(kind)
        await release.wait()
        return "iPhone 15 Pro", "photo"

    def enqueue(samples, guard):
        """只有真实合成队列传到整句设备入口才记为可播，模拟该句已播放完毕。"""
        assert not guard.is_set() and not guard.suspended and len(samples) == 24000
        audio.append(requests[-1])
        guard.submitted += len(samples)
        guard.consumed += len(samples)

    def say(text, initial=False):
        """从本地转写终态进入原管线，插话及确认均走真实候选决策。"""
        serial = pipe._response_started(candidate_frame=frame) if initial else pipe._phone_started()
        turn = Utterance("synthetic", pipe.generation, time.monotonic(), None, not initial, serial)
        pipe._decide_phone(turn, text, "ok")

    monkeypatch.setattr(phone_web, "lookup_photo", lookup)
    monkeypatch.setattr(phone_web, "lookup_product", lambda *_a, **_kw: pytest.fail("空标签不应走代号搜索"))
    devices = SimpleNamespace(stop_event=threading.Event(), error=None, disconnected=False, enqueue_complete_reply=enqueue)
    client._devices, client._pipeline, client._remaining_inputs = devices, pipe, 45

    async def replay():
        """模拟后端接收次序。保持 Gateway 的字幕、挂起任务、播报及交付出口完整。"""
        say("这部手机是什么牌子", initial=True)
        gate.poll()
        guard = pipe.response_guard
        first = await visual.next_input(frame, gate, False, 45)
        assert first and first["kind"] == "brand"
        events = deque([dict(type="visual.reply", id=first["id"], state="caption", text="看不清品牌。")])
        interrupted = confirmed = False

        async def recv():
            """在检索已发起后插话，等新答案和续播提示交付后再回应。"""
            nonlocal interrupted, confirmed
            if events:
                return json.dumps(events.popleft())
            if searches and not interrupted:
                if choice:
                    say("三加五等于多少")
                    assert guard.suspended
                interrupted = True
                if not choice or early:
                    release.set()
            elif choice and not confirmed and len(audio) == 2:
                assert guard.suspended and all("苹果" not in line for line in lines)
                say(choice)
                confirmed = True
                release.set()
            if (probe := client._product_probe) and (item := probe.next_input(False, 45)):
                return json.dumps(dict(type="visual.reply", id=item["id"], state="caption", text="手机。"))
            if request := queue.next_input(ready=True, remaining=45):
                requests.append(request["text"])
                events.extend(speech_events(request))
                return json.dumps(events.popleft())
            if (not choice or confirmed) and not client._phone_check and not client._held_check:
                return json.dumps(dict(type="session.closed"))
            await asyncio.sleep(.002)
            raise TimeoutError

        await asyncio.wait_for(client._receive(SimpleNamespace(recv=recv), devices, [], gate, visual), 4)
        assert searches == ["手机"]
        expected = ["三加五等于八。", RESUME_CUES[guard.topic]] if choice else []
        if choice in {"", "继续"}:
            expected.append("相似图更像苹果的手机。")
            assert guard.submitted == 24000
        else:
            assert guard.is_set() and not guard.submitted
            assert all("苹果" not in line for line in lines)
        assert audio == requests == expected

    asyncio.run(replay())
