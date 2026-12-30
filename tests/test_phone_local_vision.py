"""用真实本机请求封装、语音工作台和合成图片核验一次会话的独立视觉许可。"""
import asyncio
import base64
import json
from queue import Queue
import threading
from types import SimpleNamespace

import httpx
import pytest

from src.brain.model_config import BAILIAN_35B, MODEL
from src.omni.gateway_client import GatewayClient
from src.omni.phone_review import VISION_MODEL
from src.omni.task_pipeline import TaskPipeline
from src.omni.task_speech import TaskSpeechQueue
from src.omni.visual_reply import VisualReply


FRAME = b"\xff\xd8" + b"synthetic-opening-only" * 3 + b"\xff\xd9"
OPTIONS = dict(phone_usb=True, transcription_enabled=True, consent_devices=True,
               consent_vision_review=True, brain_model=BAILIAN_35B)
QUESTION = "画面里有几只猫"


@pytest.fixture
def phone():
    """独立启动实时问答，不授权工具、搜索或任务大脑，不访问真实设备。"""
    client = GatewayClient(**OPTIONS)
    client._remaining_inputs = 90
    client._listening = True
    client._devices = SimpleNamespace(playback=Queue(), pending_output=[], playback_active_until=0.,
                                      disconnected=False)
    pipe = TaskPipeline(client.callbacks, decoder_factory=lambda *_: None)
    pipe.perception_only = pipe.phone_question_enabled = True
    pipe.begin_session()
    pipe.user_quiet = lambda: True
    pipe.frame_permissions = client._frame_permissions
    pipe.frame_at = lambda _: FRAME
    pipe.segmenter = SimpleNamespace(frames=[], discarding=False, last_speech_at=0., speech_started_at=1.)
    client._pipeline = pipe
    client._speech = TaskSpeechQueue(pipe, client.callbacks)
    words = []
    client.callbacks.on_text_delta = words.append
    try:
        yield client, pipe, words
    finally:
        pipe.invalidate()
        pipe.stopped.set()


def capture(client, state):
    """截获精确模型清单与回环请求，拒绝任何额外联网。"""
    requests = []

    def handler(request):
        """模拟不同的在载实例与撤回时机，覆盖取消和返回之间的时间窗口。"""
        requests.append(request)
        assert str(request.url).startswith("http://127.0.0.1:12345/")
        if request.url.path == "/api/v1/models":
            assert request.method == "GET"
            if state == "disconnect":
                client._devices.disconnected = True
            elif state == "revoke-before":
                client.consent_vision_review = False
            caps = dict(vision=state != "text", trained_for_tool_use=True,
                        reasoning={"allowed_options": ["off", "on"]})
            model = dict(key=MODEL if state == "key" else VISION_MODEL, capabilities=caps,
                         loaded_instances=[{"id": MODEL if state == "instance" else VISION_MODEL}])
            return httpx.Response(200, json={"models": [] if state == "missing" else [model]})
        assert request.method == "POST" and request.url.path == "/v1/chat/completions"
        if state == "revoke-after":
            client.consent_vision_review = False
        elif state == "cancel":
            client._pipeline.response_guard.set()
        elif state == "failure":
            return httpx.Response(503)
        reason = "length" if state == "truncated" else "stop"
        return httpx.Response(200, json={"choices": [{"finish_reason": reason, "message": {"content": "四只猫。"}}]})

    client._reviewer.client.transport = httpx.MockTransport(handler)
    return requests


@pytest.mark.parametrize("state", [
    "success", "missing", "error", "disconnect", "revoke", "cancel", "manual", "work", "busy", "no-model",
])
def test_local_field_reading_precedes_generic_review_without_widening_scope(phone, state, monkeypatch):
    """本机字段双读与 9B 授权无关。无读数时仍有首答，撤权后禁止入队。"""
    from src.omni import phone_instruments
    client, pipe, words = phone
    question = "这箱货哪天签收的"
    initial = "图上的单据是五月二号。"
    corrected = "图上标的发货日期是2026年5月2日，没读到签收日期。"
    if state != "success":
        client.consent_vision_review = False
    if state == "no-model":
        client._reviewer = None
        client._dedicated_review = False
    requests = capture(client, "failure") if client._reviewer else []
    pipe._response_started()
    pipe._activate_phone(question)
    guard = pipe.response_guard
    guard.manual = state == "manual"
    guard.work_plan = object() if state == "work" else None
    owner, calls = threading.current_thread(), []

    def readout(jpeg, query, caption):
        """检查本次开口的截图和原问，故意安排读取中途的失效时机。"""
        assert threading.current_thread() is not owner
        calls.append((jpeg, query, caption))
        if state == "error":
            raise TimeoutError
        if state == "revoke":
            client.consent_devices = False
        if state == "cancel":
            guard.set()
        if state == "disconnect":
            client._devices.disconnected = True
        return "" if state == "missing" else corrected

    async def deliver():
        """模拟下一帧已经到达，完成发声前仍须核对原凭据。"""
        visual = VisualReply(pipe)
        gate = SimpleNamespace(sequence=pipe.response_sequence, blocked=False, responded=False)
        await visual.next_input(b"following-frame", gate, False, 120)
        if state == "busy":
            client._phone_check = asyncio.create_task(asyncio.sleep(0))
        client._phone_caption("visual:1:1", visual, initial, client._devices)
        if client._phone_check:
            await client._phone_check

    monkeypatch.setattr(phone_instruments, "readout_hint", readout)
    asyncio.run(deliver())
    assert calls == ([] if state in {"work", "manual", "busy"} else [(FRAME, question, initial)])
    assert not requests
    if state in {"revoke", "cancel", "disconnect"}:
        assert not words and not client._speech.pending and guard.is_set()
        return
    assert words == [corrected if state in {"success", "no-model"} else initial]
    assert client._speech.pending.text == words[0]


@pytest.mark.parametrize("state", [
    "ok", "key", "instance", "text", "missing", "failure", "truncated", "cancel", "disconnect",
    "revoke-before", "revoke-after", "disabled-at-capture", "busy", "manual", "lost-frame",
])
def test_independent_reader_works_only_with_same_frame_and_exact_loaded_instance(phone, state):
    """登记在载模型后才发原图。故障沿用首答，断连和打断后不能继续播报。"""
    client, pipe, words = phone
    requests = capture(client, state)
    assert client._frame_permissions() == frozenset({"review"})
    assert not pipe.phone_work and not client.phone_work_factory
    if state == "disabled-at-capture":
        client.consent_vision_review = False
    pipe._response_started()
    pipe._activate_phone(QUESTION)
    guard = pipe.response_guard
    assert guard.frame_permissions == (frozenset() if state == "disabled-at-capture" else frozenset({"review"}))
    client.consent_vision_review = True
    client._reviewer.busy = state == "busy"

    async def deliver():
        """另一件物体进入视野后仍只允许读取首帧，回复只进入真实播报队列一次。"""
        visual = VisualReply(pipe)
        gate = SimpleNamespace(sequence=pipe.response_sequence, blocked=False, responded=False)
        await visual.next_input(b"next-picture", gate, False, 120)
        assert visual.request_jpeg == FRAME and visual.guard is guard
        if state == "manual":
            guard.manual = True
        elif state == "lost-frame":
            visual.request_jpeg = None
        client._phone_caption("visual:1:1", visual, "三只猫。", client._devices)
        if client._phone_check:
            await client._phone_check

    asyncio.run(deliver())
    called = state not in {"busy", "disabled-at-capture", "manual", "lost-frame"}
    posted = state in {"ok", "cancel", "revoke-after", "failure", "truncated"}
    assert [r.method for r in requests] == (["GET", "POST"] if posted else ["GET"] if called else [])
    if posted:
        body = json.loads(requests[-1].content)
        assert body["model"] == VISION_MODEL and body["reasoning_effort"] == "none"
        assert "tools" not in body and len(body["messages"]) == 2
        system, user = body["messages"]
        assert system["role"] == "system" and user["role"] == "user"
        picture, text = user["content"]
        assert base64.b64decode(picture["image_url"]["url"].split(",", 1)[1]) == FRAME
        assert text == {"type": "text", "text": QUESTION}
    if state in {"cancel", "disconnect"}:
        assert not words and not client._speech.pending
        return
    assert words == ["四只猫。" if state == "ok" else "三只猫。"]
    assert client._speech.pending.text == words[0]
    if state == "ok":
        assert not guard.is_set()
        client.consent_vision_review = False
        assert guard.is_set()
        client.consent_vision_review = True
        assert guard.is_set()


@pytest.mark.parametrize("change", [
    {"phone_usb": False}, {"consent_devices": False}, {"video_enabled": False},
    {"transcription_enabled": False}, {"consent_vision_review": 1},
    {"brain_url": "https://127.0.0.1"}, {"brain_url": "http://@localhost"},
    {"brain_url": "http://localhost:0"}, {"brain_url": "http://localhost:99999"},
    {"brain_url": "http://local\nhost"}, {"brain_url": "http://example.invalid"},
])
def test_dedicated_review_requires_explicit_scope_and_local_endpoint(change):
    """即使绕开图形入口直接构造客户端也不能放宽地址或硬件使用条件。"""
    with pytest.raises(ValueError):
        GatewayClient(**(OPTIONS | change))


def test_no_silent_fallback_to_local_or_cloud_brain():
    """未授权任何本机复查时，模型标识和运行中临时变更都不能启用图片复读。"""
    client = GatewayClient(**(OPTIONS | {"consent_vision_review": False}))
    client._devices = SimpleNamespace(disconnected=False)
    assert client._reviewer is None and client._frame_permissions() == frozenset()
    client.consent_vision_review = True
    assert client._frame_permissions() == frozenset()


@pytest.mark.parametrize("state", [
    "matched", "wrong-diagram", "no-capture", "no-permit", "manual", "work", "other-picture",
    "too-late", "timeout", "cancel", "disconnect", "lost-consent", "revoke-during", "paused", "wrong-station",
    "confirmed-change", "cancel-change", "timeout-change", "revoke-change", "pause-change",
])
def test_local_diagram_review_keeps_the_original_talk_and_opening(phone, monkeypatch, state):
    """默认问路保持解释通路。只有问到图中两端、开口就授权、期间未打断才换掉答案。"""
    from src.omni import phone_route

    client, pipe, words = phone
    client.consent_vision_review = state != "no-permit"
    pipe._response_started()
    question = "从临海坐到东山在哪站换车换乘哪条线"
    pipe._activate_phone(question)
    guard = pipe.response_guard
    assert guard.frame_permissions == (frozenset() if state == "no-permit" else frozenset({"review"}))
    client.consent_vision_review = True
    initial, corrected = "在江边站换乘海线。", "在江边站换乘，换乘湖线。"
    events = []
    owner = threading.current_thread()

    alternative = "在向阳站换乘山线。"
    changed = state == "wrong-station" or state.endswith("-change")

    def check(frame, stops, choice=None):
        """地图关联离开接收线程，只用当前开口帧和原问题指名的起终点。"""
        assert threading.current_thread() is not owner
        if choice:
            assert frame is FRAME and stops == ("临海", "东山") and choice == ("向阳", "山线")
            events.append("crossing")
            if state == "cancel-change":
                guard.set()
            if state == "pause-change":
                guard.suspended = True
            if state == "timeout-change":
                raise TimeoutError
            if state == "revoke-change":
                client.consent_vision_review = False
            return state != "wrong-station"
        events.append("geometry")
        assert frame is FRAME and stops == ("临海", "东山")
        if state == "timeout":
            raise TimeoutError
        if state == "cancel":
            guard.set()
        if state == "disconnect":
            client._devices.disconnected = True
        if state == "lost-consent":
            client.consent_vision_review = False
        if state == "paused":
            guard.suspended = True
        return state != "wrong-diagram"

    async def inspect(frame, original, cancelled):
        """确认起终点匹配后才允许同一本机模型读取，不能获得原答或后台任务。"""
        assert frame is FRAME and original == question and not cancelled()
        events.append("model")
        if state == "revoke-during":
            client.consent_vision_review = False
            assert cancelled()
        return alternative if changed else corrected

    async def deliver():
        """保留普通解释请求及队列编号，由客户端在收到首答后异步核实。"""
        visual = VisualReply(pipe, explain=True)
        gate = SimpleNamespace(sequence=pipe.response_sequence, blocked=False, responded=False)
        request = await visual.next_input(b"later-picture", gate, False, 120)
        assert request["kind"] == "explain" and request["question"] == question
        assert visual.request_jpeg is FRAME and visual.guard is guard
        if state == "no-capture":
            guard.frame_permissions = None
        elif state == "too-late":
            client._remaining_inputs = 8
        elif state == "other-picture":
            visual.request_jpeg = b"later-picture"
        elif state == "work":
            guard.work_plan = object()
        elif state == "manual":
            guard.manual = True
        client._phone_caption(request["id"], visual, initial, client._devices)
        if client._phone_check:
            await client._phone_check
        return request["id"]

    monkeypatch.setattr(phone_route, "matching_diagram", check)
    monkeypatch.setattr(client._reviewer, "inspect", inspect)
    identifier = asyncio.run(deliver())
    checked = state not in {"no-capture", "no-permit", "manual", "other-picture", "too-late", "work"}
    queried = changed or state in {"matched", "revoke-during"}
    assert events == ["geometry"] * int(checked) + ["model"] * int(queried) + ["crossing"] * int(changed)
    if state in {"cancel", "disconnect", "paused", "cancel-change", "pause-change"}:
        assert not words and not client._speech.pending
        return
    assert words == [corrected if state == "matched" else alternative if state == "confirmed-change" else initial]
    if state in {"manual", "work"}:
        # 已由其他通道接手，普通语音队列不能抢播。
        assert not client._speech.pending
        return
    assert client._speech.pending.text == words[0] and not guard.view_question
    assert client._speech.pending.identifier == identifier + ":talk"
    if state in {"matched", "confirmed-change"}:
        client.consent_vision_review = False
        assert guard.is_set()
