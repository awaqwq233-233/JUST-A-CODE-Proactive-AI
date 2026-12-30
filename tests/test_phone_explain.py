"""本机普通对话的完整语义与原声归属。所有媒体都是内存样本，不打开真实设备。"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import numpy as np
import pytest

from src.omni import gateway_client
from src.omni.gateway_client import GatewayCallbacks, GatewayClient
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_explain import complete_answer, eligible
from src.omni.phone_spoken import conversation_parts
from src.omni.task_pipeline import TaskPipeline
from src.omni.task_speech import TaskSpeechQueue
from src.omni.visual_reply import VisualReply


QUESTION = "给我讲个故事"
STORY = "蜗牛想去山顶。它从春天爬到夏天。登顶那天，背了一路的种子开花了。"


def _front(text=QUESTION, *, explain=True):
    """只走真实的话轮激活、问题派发和原声队列，不接入后台工具、录音或真实模型。"""
    events = []
    callbacks = GatewayCallbacks()
    callbacks.on_task_event = lambda event, detail: events.append((event, detail))
    pipe = TaskPipeline(callbacks, decoder_factory=lambda *_: None)
    pipe.perception_only = pipe.phone_question_enabled = True
    pipe.begin_session()
    pipe.user_quiet = lambda: True
    pipe._response_started(candidate_frame=b"original")
    pipe._activate_phone(text)
    gate = SimpleNamespace(sequence=pipe.response_sequence, blocked=False, responded=False)
    visual = VisualReply(pipe, focus=True, explain=explain)
    return SimpleNamespace(pipe=pipe, g=pipe.response_guard, gate=gate, view=visual, events=events,
                           queue=TaskSpeechQueue(pipe, callbacks))


def _request(front, *, advance=False):
    """模拟经过推理时间，确保一次接收只签出当轮问题。"""
    if advance:
        front.view.last_check -= 2
        front.view.last_request -= 2
    return asyncio.run(front.view.next_input(b"later", front.gate, False, 100))


def _caption(view, request, text):
    """模拟后端同一问题的终态字幕。"""
    return view.caption({"id": request["id"], "state": "caption", "text": text})


@pytest.mark.parametrize("question,answer", [
    (QUESTION, STORY),
    ("为什么天是蓝色的", "阳光中有多种颜色。空气分子更容易散射短波的蓝光。"),
    ("三角形有几条边", "三条。"),
    ("给我三条旅行前整理行李的建议", "先列清单。分袋收纳。最后核对证件。"),
    ("请比较一下自行车和地铁的优缺点", "自行车灵活但费体力。地铁适合长距离，但有时要换乘。"),
])
def test_ordinary_question_can_finish_in_more_than_one_sentence(question, answer):
    """让模型按原题判断说几句，不改写为产品观察，也不从“开头”擅自丢弃后续内容。"""
    front = _front(question)
    request = _request(front)
    assert request["kind"] == "explain" and request["question"] == front.view.subject
    assert not front.g.view_question and not front.g.work_plan
    assert _caption(front.view, request, answer) == answer
    assert not _request(front, advance=True)
    assert not _caption(front.view, request, "迟到的结果。")


@pytest.mark.parametrize("capability", [False, None, 1, "true", 2])
def test_stale_backend_keeps_original_schema(capability):
    """构造器只取已核实布尔值。旧协议不发新请求类型，避免对旧引擎重复发送。"""
    front = _front(explain=capability)
    request = _request(front)
    assert request["kind"] == "question"
    assert _caption(front.view, request, STORY) == "蜗牛想去山顶。"


@pytest.mark.parametrize("property_name,value", [
    ("manual", True), ("view_question", True), ("topic", "search"), ("topic", "count"),
    ("brand_requested", True), ("product_question", object()), ("work_plan", object()),
])
def test_explaining_never_promotes_other_tasks(property_name, value):
    """已分配用途的视觉与任务话轮不可重走自由问答。"""
    guard = PhoneGuard()
    setattr(guard, property_name, value)
    assert not eligible(QUESTION, guard)


@pytest.mark.parametrize("question", ["这是什么材质", "图里有几个人", "电子秤上现在显示多少克，这台秤最多能称多重"])
def test_images_keep_their_original_question_contract(question):
    """与普通对话共用传输通道时仍保留视觉复核、开口帧和原问。"""
    front = _front(question)
    request = _request(front)
    assert front.g.view_question and request["kind"] == "question" and not front.view.explaining
    assert front.view.request_jpeg == b"original"


@pytest.mark.parametrize("preface", [
    "给我讲个故事。", "好。", "好的，我来给你讲个小故事。", "行，我来编一个故事。",
    "没问题，我来讲一个小故事。", "给我讲个故事？好的。",
])
def test_acknowledgment_is_not_the_requested_content(preface):
    """复述和应承单独返回时复核，正文存在时完整保留。"""
    assert complete_answer(preface, QUESTION) == ""
    assert complete_answer(preface + STORY, QUESTION) == STORY


@pytest.mark.parametrize("question,promise,body", [
    ("给我三条旅行前整理行李的建议", "好的，我来帮你整理行李。", "先列清单，分袋收纳，最后查证件。"),
    ("详细说说什么是四季更替", "没问题，我给你讲四季。", "地球自转轴倾斜，公转中各地受光不同。"),
    ("先说庐山在哪里再说它为什么有名", "好的，我来介绍庐山。", "庐山在江西，以瀑布和云雾闻名。"),
    ("怎么把手机照片整理好分三步说", "好的，我来帮你整理照片。", "先删重复，按时间分组，再做备份。"),
])
def test_promised_topic_must_have_content(question, promise, body):
    """只有原题中出现过的主题才可能属于开场，实际说明不能被吞掉。"""
    assert not complete_answer(promise, question)
    assert complete_answer(promise + body, question) == body
    assert complete_answer("我来介绍一种新方法。", question) == "我来介绍一种新方法。"


@pytest.mark.parametrize("answer", [
    "我推荐羽毛球。", "我喜欢蓝色。", "我觉得可以。", "可以从两点来理解。时间和距离。",
    "我先给你举一个例子：滑板遇到石头停下，人还在向前走。",
])
def test_real_first_sentence_survives(answer):
    """不因开头是第一人称或看似请求动词而抹掉观点或例子。"""
    assert complete_answer(answer, "给我推荐一种休闲活动") == answer


@pytest.mark.parametrize("bad", [None, "", "。", "好的。", "<|turn_eos|>", "前文\x00后文", "说到一半，", "字" * 124, "字" * 90])
def test_bounded_recovery_only_once(bad):
    """异常答复不能直接进原声队列，重问只用原题，第二次失败不会重复循环。"""
    front = _front()
    first = _request(front)
    assert not _caption(front.view, first, bad)
    second = _request(front, advance=True)
    assert second["id"] != first["id"] and second["question"] == first["question"]
    assert not _caption(front.view, first, STORY)
    assert _caption(front.view, second, bad) == "刚才这句我没能讲完整。"
    assert not _request(front, advance=True)


def _start(text=STORY):
    """建立已由普通口语请求领取、尚无文字和音频返回的合成段。"""
    front = _front()
    req = _request(front)
    assert _caption(front.view, req, text) == text
    assert front.queue.offer_reply(req["id"] + ":talk", text, front.g)
    packet = front.queue.next_input(True, 90)
    return front, packet["id"], packet["text"]


def _end(queue, name, samples):
    """生成与本次原声样本对应的回执。"""
    return queue.event(dict(id=name, state="completed", audio_samples=samples))


def test_stream_after_literal_ack_and_no_replay_on_completion():
    """仅同一份字幕得到逐字回执后才开始流式，完成时不能重放已交付样本。"""
    front, name, text = _start()
    assert text == STORY and name.endswith(":talk")
    q = front.queue
    assert q.text_delta(name, text)
    signal = np.full(24000, .02, np.float32)
    for _ in range(14):
        assert q.audio(name, signal) is front.g
    result = _end(q, name, 14 * len(signal))
    assert result and result.streamed == 14 and not result.pcm and not result.remaining_lines
    assert q.active is q.pending is None and not front.g.is_set()
    assert not _end(q, name, 14 * len(signal)) and q.audio(name, signal) is None


@pytest.mark.parametrize("condition", ["ready", "same", "active", "partial", "no_audio", "image", "other_job"])
def test_interruption_can_decode_only_behind_an_independent_suspended_voice(condition):
    """旧回答已进入独立原声线程时可并行回答插话，不能提前占用仍在解码的口语或图片。"""
    old, name, text = _start()
    queue = old.queue
    request = "这是什么材质" if condition == "image" else "法国的首都在哪里"
    front = _front(request)
    assert queue.text_delta(name, text[:-1] if condition == "partial" else text)
    if condition != "no_audio":
        queue.audio(name, np.full(24000, .02, np.float32))
    busy = queue.active
    if condition == "same":
        busy.cancellation = front.g
    if condition == "other_job":
        busy.conversation = False
    busy.cancellation.suspended = condition != "active"
    result = asyncio.run(front.view.next_input(b"later", front.gate, busy, 100))
    if condition == "ready":
        assert result["kind"] == "explain" and result["question"] == request
        assert busy.identifier == name and busy.cancellation is old.g and old.g.suspended
    else:
        assert result is None and not front.view.requests


def test_early_audio_stays_buffered_in_order():
    """第一包早于文字时改为整组核验，后续不能越过首包。"""
    front, name, text = _start()
    q = front.queue
    a, b = (np.full(52000, v, np.float32) for v in (.13, -.12))
    assert q.text_delta(name, text[:4])
    assert q.audio(name, a) is None
    assert q.text_delta(name, text[4:])
    assert q.audio(name, b) is None
    job = _end(q, name, len(a) + len(b))
    assert job and not job.streamed and len(job.pcm) == 2
    np.testing.assert_array_equal(np.concatenate(job.pcm), np.concatenate([a, b]))


@pytest.mark.parametrize("fault", ["bad_text", "wrong_id", "late", "withdrawn", "too_long", "silence",
                                  "wrong_size", "short", "too_many", "revoked"])
def test_stream_rejects_mismatch_and_stale_audio(fault):
    """任何终态失败都使待播片段失效，尤其不能从头二次播放流式回答。"""
    front, name, text = _start()
    q, g = front.queue, front.g
    signal = np.full(24000, .2, np.float32)
    if fault == "bad_text":
        assert not q.text_delta(name, "无关文字")
    else:
        assert q.text_delta(name, text)
    if fault == "wrong_id":
        assert q.audio(name + ":x", signal) is None
        assert not _end(q, name + ":x", len(signal)) and not g.is_set()
        return
    if fault == "late":
        q.active.deadline = 0
        assert q.next_input(True, 90) is None
    elif fault == "withdrawn":
        q.cancel()
    elif fault == "revoked":
        g.bind_validity(lambda: False)
    elif fault == "too_long":
        assert q.audio(name, np.ones(26 * 24000 + 1, np.float32)) is None
    elif fault == "too_many":
        for _ in range(129):
            q.audio(name, signal[:1000])
    elif fault in {"wrong_size", "short", "silence"}:
        q.audio(name, signal if fault != "silence" else signal * 0)
        assert not _end(q, name, len(signal) - int(fault == "wrong_size"))
    assert g.is_set()
    assert q.audio(name, signal) is None and not q.pending
    assert _end(q, name, len(signal)) is None


def test_multi_group_turn_survives_interruption_with_same_cursor():
    """超长原答首段交付后停住剩下的组，确认后才用同一播放标记续送下一组。"""
    original = STORY * 3
    front, name, text = _start(original)
    g, queue = front.g, front.queue
    assert queue.text_delta(name, text)
    pcm = np.full(132000, .15, np.float32)
    assert queue.audio(name, pcm) is g
    g.submitted += len(pcm)
    g.consumed = 9000
    g.suspended = True
    job = _end(queue, name, len(pcm))
    assert job and job.remaining_lines and not job.pcm and job.streamed == 1
    assert queue.next_input(True, 90) is None
    g.suspended = False
    following = queue.next_input(True, 90)
    assert following["text"] == original[len(text):]
    assert following["id"] != name and not queue.audio(name, pcm)
    assert queue.text_delta(following["id"], following["text"])
    assert queue.audio(following["id"], pcm) is g
    final = _end(queue, following["id"], len(pcm))
    assert final and not final.pcm and not final.remaining_lines
    assert not g.is_set() and g.consumed == 9000


@pytest.mark.parametrize("message", [STORY, STORY * 2, STORY * 3, "夏夜里，风吹过麦田。" * 10])
def test_conversation_parts_round_trip(message):
    """必须保留全部中文，短文不拆成多个短答，较长时在有界组内继续。"""
    groups = conversation_parts(message)
    assert "".join(groups) == message and max(map(len, groups)) <= 72
    assert (len(groups) == 1) == (len(message) <= 72)


@pytest.mark.parametrize("fault", ["paused", "held", "withdrawn", "partial", "quiet", "multiple", "ordinary", "ok"])
def test_rotation_only_waits_for_valid_voice_progress(fault):
    """只接收已经申请最后一段且有声音的当前话轮。等待中的停播、复核和过期一律剔除。"""
    front, name, text = _start(STORY * (3 if fault == "multiple" else 1))
    guard, queue = front.g, front.queue
    assert queue.text_delta(name, text[:-1] if fault == "partial" else text)
    queue.audio(name, np.full(24000, 0. if fault == "quiet" else .02, np.float32))
    guard.paused = fault == "paused"
    guard.suspended = fault == "held"
    if fault == "withdrawn":
        guard.set()
    if fault == "ordinary":
        queue.active.conversation = False
    assert queue.closing_conversation() == ((name, 24000) if fault == "ok" else None)


@pytest.mark.parametrize(("case", "seconds"), [
    ("complete", 13), ("stall", 10), ("earlier", 8), ("disconnect", 9), ("cancel", 10),
    ("hard_limit", 20), ("missing", 8), ("stop", 2), ("disabled", 0), ("desktop", 8),
])
def test_natural_rotation_has_progress_and_hard_bounds(monkeypatch, case, seconds):
    """使用可控时钟检查尾段收取时长，独立保留零等待、桌面、撤销和断线语义。"""
    client = GatewayClient(phone_usb=case != "desktop", consent_devices=True,
                           drain_seconds=0 if case == "disabled" else 8)
    front, name, text = _start()
    client._speech = front.queue
    assert front.queue.text_delta(name, text)
    device = SimpleNamespace(disconnected=False)
    receiver = Mock()
    receiver.done.return_value = False
    now = 0

    async def advance(readers, *, timeout):
        """每秒给出一包并按场景终止，禁止实际等待。"""
        nonlocal now
        assert readers == {receiver}
        now += timeout
        if now % 1:
            return
        if case != "missing" and not (case == "stall" and now > 7):
            front.queue.audio(name, np.full(24000, .02, np.float32))
        if case == "complete" and now == 13 or case == "earlier" and now == 5:
            _end(front.queue, name, int(now * 24000))
        if case == "disconnect" and now == 9:
            device.disconnected = True
        if case == "stop" and now == 2:
            client._stop.set()
        if case == "cancel" and now == 10:
            front.g.set()

    monkeypatch.setattr(gateway_client, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(gateway_client, "asyncio", SimpleNamespace(wait=advance))
    asyncio.run(client._finish_receiving(receiver, device))
    assert now == seconds


@pytest.mark.parametrize("groups", [1, 3])
def test_received_short_clip_can_start_at_last_packet(groups):
    """最后一个已核准的回执才提前解除预缓冲，既不改变断点也不把前一段标为结束。"""
    client = GatewayClient(phone_usb=True, consent_devices=True)
    front, name, text = _start(STORY * groups)
    client._pipeline, client._speech = front.pipe, front.queue
    client._poll_phone = Mock()
    assert front.queue.text_delta(name, text)
    pcm = np.full(240000, .02, np.float32)
    assert front.queue.audio(name, pcm) is front.g
    source = SimpleNamespace(recv=AsyncMock(side_effect=[
        json.dumps(dict(type="task.speech", id=name, state="completed", audio_samples=len(pcm))),
        json.dumps(dict(type="session.closed", reason="test")),
    ]))
    devices = Mock()
    assert asyncio.run(client._receive(source, devices, {})) == "test"
    devices.enqueue_complete_reply.assert_not_called()
    if groups == 1:
        devices.release_prebuffer.assert_called_once_with(front.g)
        assert not front.g.generating
    else:
        devices.release_prebuffer.assert_not_called()
        assert front.g.generating
