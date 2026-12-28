"""覆盖 USB 模式的开口帧、延迟转写和会话清理。"""
import asyncio
import base64
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from src.omni import bailian_protocol
from src.omni.gateway_client import GatewayCallbacks
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_media import PhoneDevices
from src.omni.realtime_protocol import build_input
from src.omni.task_pipeline import TaskPipeline, VadSegmenter, visual_question_key
from src.omni.visual_reply import VisualReply
from src.omni.voice_client import VoiceClient


@pytest.mark.parametrize("offset,overlap", [(-.25, False), (0., True), (.16, True), (.35, True)])
def test_phone_audio_overlap_uses_arrival_bound_without_moving_frame_time(offset, overlap):
    """解码预读造成的未来时间戳不能漏掉正在播放的插话，已过去的帧也不能移到现在。"""
    now = [10.]
    device = PhoneDevices(input_device=None, output_device=None, camera=0, clock=lambda: now[0])
    guard = PhoneGuard()
    device.enqueue_complete_reply(np.full(24000, .2, np.float32), guard)
    device.speaker_callback(np.empty((1200, 1), np.float32), 1200, None, False)
    now[0] += .12
    device.origin = 9.
    frames = np.zeros((1, 320), np.float32)
    end = now[0] + offset
    pcm = SimpleNamespace(time=end - device.origin - .02, to_ndarray=lambda: frames)
    observed = []
    device.audio_tap = lambda samples, active, *, ended_at: observed.append((active, ended_at))
    device._receive_audio(pcm)
    assert observed == [(overlap, pytest.approx(end))]


def test_phone_resume_stats_across_audio_blocks_and_sessions():
    """跨 PCM 块暂停只计一次，重连合并次数、累计等待和最长等待，不复用原音频。"""
    client = VoiceClient(phone_usb=True)
    for delay in (.45, .2):
        now = [2.]
        device = PhoneDevices(**client.device_kwargs, clock=lambda: now[0])
        guard = PhoneGuard()
        guard.protect()
        frame = np.empty((1200, 1), np.float32)
        for value in (.1, .2):
            device.enqueue_complete_reply(np.full(1200, value, np.float32), guard)
        device.speaker_callback(frame, 1200, None, False)
        now[0] += .05
        guard.paused = True
        device.speaker_callback(frame, 1200, None, False)
        assert not frame.any() and guard.consumed == 1200
        now[0] += delay
        guard.paused = False
        device.speaker_callback(frame, 1200, None, False)
        np.testing.assert_array_equal(frame, np.float32(.2))
        asyncio.run(client._stop_devices(device))
    stats = client.stats()
    assert stats["phone_pause_events"] == stats["phone_resume_events"] == 2
    assert stats["phone_resume_ms"] == 650 and stats["phone_resume_max_ms"] == 450
    assert stats["played_audio_samples"] == 4800


def test_phone_question_uses_frame_at_speech_onset():
    """模拟先看 A、说话时转向 B，检验视觉请求实际选取和编码的 JPEG。"""
    phone = PhoneDevices(input_device=None, output_device=None, camera=0)
    first = phone.publish_frame(np.full((480, 640, 3), 20, np.uint8))
    second = phone.publish_frame(np.full((480, 640, 3), 180, np.uint8))
    phone.history.extend([(10.0, first), (10.2, second)])
    pipeline = TaskPipeline(GatewayCallbacks())
    pipeline.frame_at = phone.frame_at
    pipeline.begin_session()
    pipeline.segmenter = VadSegmenter(detector=SimpleNamespace(is_speech=lambda *_: True),
                                      on_start=pipeline._response_started)
    pipeline.segmenter.feed(np.ones(4800, dtype=np.float32) * .2, ended_at=10.35)
    assert pipeline.turn_jpeg == first and phone.latest_video() == second
    seq = pipeline.response_sequence
    pipeline.visual_intent = (seq, 'scene', False)
    pipeline.response_policy = 'allow'
    pipeline.user_quiet = lambda: True
    gate = SimpleNamespace(sequence=seq, blocked=False, responded=False)
    visual = VisualReply(pipeline)
    query = asyncio.run(visual.next_input(second, gate, False, 45))
    assert query['kind'] == 'scene'
    sent = build_input(np.zeros(16000, dtype=np.float32), visual.request_jpeg)
    assert base64.b64decode(sent['input']['video_frames'][0]) == first
    pipeline.invalidate()
    assert visual.caption({'id': query['id'], 'state': 'caption', 'text': '旧回复'}) is None
    pipeline.begin_session()
    assert pipeline.turn_jpeg is None
    assert phone.frame_at(9.0) is None and phone.frame_at(12.0) is None


@pytest.mark.parametrize('text', ['这是什么？', '这个是什么东西？', '這是什麼？'])
def test_phone_object_questions(text):
    """只识别完整指代问句，带附加操作的句子不能冒充视觉请求。"""
    assert visual_question_key(text)
    assert not visual_question_key(text + '打开文件')


def label_frame():
    """在纯合成的彩色标牌上加入能区分清晰与失焦的细节。"""
    frame = np.full((480, 640, 3), 182, dtype=np.uint8)
    cv2.rectangle(frame, (202, 129), (438, 351), (40, 100, 180), -1)
    return cv2.putText(frame, "XL-42", (234, 246), cv2.FONT_HERSHEY_SIMPLEX, 1.6,
                       (253, 252, 255), 3, cv2.LINE_AA)


def push_frame(phone, image, stamp):
    """按手机容器时间模拟到帧，直接走正式解码后的发布路径。"""
    phone.origin = 0.
    phone._receive_video(SimpleNamespace(time=stamp, to_ndarray=lambda format: image))


@pytest.mark.parametrize("streaming", [False, True])
def test_phone_onset_prefers_sharp_view_without_changing_preview(streaming):
    """开口前两帧可恢复短暂失焦，预览和常规一秒配帧仍保持最新时刻。"""
    phone = PhoneDevices(input_device=None, output_device=None, camera=0, streaming=streaming)
    clear = label_frame()
    blurred = cv2.GaussianBlur(clear, (0, 0), 2.)
    push_frame(phone, blurred, 1.)
    first = phone.latest_video()
    push_frame(phone, clear, 1.067)
    sharp = phone.frame_at(1.07)
    assert sharp != first and phone.latest_video() == first
    push_frame(phone, blurred, 1.133)
    push_frame(phone, blurred, 1.20)
    assert phone.captured_frames == 2
    np.testing.assert_array_equal(phone.latest_frame(), blurred)
    assert phone.latest_video() == first
    assert phone.frame_at(1.21) == sharp
    assert phone.onset_sharper_frames == 1
    assert phone._gateway_packet(None, 1.71)[1] == first
    assert phone.frame_at(.999) is None and phone.frame_at(1.01) == first
    assert phone.frame_at(2.1) == first  # 清晰帧已经过期，最近帧仍可用。
    assert phone.frame_at(2.21) is None
    push_frame(phone, blurred, 1.267)
    assert phone.frame_at(1.27) == first


def test_phone_changed_subject_or_occlusion_stops_lookback():
    """中央换物或短暂遮挡时，即使旧帧更清晰也不得跨场景选取。"""
    phone = PhoneDevices(input_device=None, output_device=None, camera=0, streaming=True)
    clear = label_frame()
    push_frame(phone, clear, 3.)
    sharp = phone.frame_at(3.)
    obscured = cv2.GaussianBlur(clear, (0, 0), 2.)
    obscured[200:280, 270:370] = 0
    push_frame(phone, obscured, 3.067)
    assert phone.frame_at(3.07) != sharp
    push_frame(phone, cv2.GaussianBlur(clear, (0, 0), 2.), 3.133)
    assert phone.frame_at(3.14) != sharp
    assert phone.frame_at(3.05) == sharp and not phone.onset_sharper_frames


def test_phone_opening_view_tracks_motion_and_gaps_at_capture_time():
    """取景标记随局部遮挡、转回、缓慢漂移和断帧更换。迟到查询仍取各自的开口标记。"""
    phone = PhoneDevices(input_device=None, output_device=None, camera=0, streaming=True)
    frame = np.full((480, 640, 3), 120, np.uint8)
    push_frame(phone, frame, 1.)
    first, view = phone.opening_at(1.)
    assert view is not None
    push_frame(phone, frame + 3, 1.067)
    second, same = phone.opening_at(1.07)
    assert same is view and second != first
    push_frame(phone, frame + 6, 1.133)
    drift = phone.opening_at(1.14)[1]
    changed = frame + 6
    changed[200:250, 280:320] = 0
    push_frame(phone, changed, 1.2)
    occluded = phone.opening_at(1.21)[1]
    push_frame(phone, frame, 1.267)
    back = phone.opening_at(1.27)[1]
    push_frame(phone, frame, 1.6)
    after_gap = phone.opening_at(1.61)[1]
    assert len({view, drift, occluded, back, after_gap}) == 5
    assert phone.opening_at(1.07) == (second, view)
    assert phone.opening_at(.99) == (None, None)


def test_phone_cloud_image_stays_inside_protocol_budget():
    """高熵画面会触发压缩回退，仍使用完整视场的一张 JPEG。"""
    phone = PhoneDevices(input_device=None, output_device=None, camera=0, streaming=True)
    pixels = np.random.default_rng(42).integers(0, 256, (480, 640, 3), dtype=np.uint8)
    push_frame(phone, pixels, 0.)
    jpeg = phone.frame_at(.01)
    payload = bailian_protocol.encode_image(jpeg)
    assert payload and len(payload) <= 256 * 1024
    assert base64.b64decode(payload) == jpeg
    assert cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR).shape == pixels.shape


def test_phone_colored_fine_print_preserves_more_color_than_preview_encoding():
    """对照旧质量 80 编码，检查标牌上的细小彩色笔画，不能靠平滑背景降低误差。"""
    image = label_frame()
    cv2.putText(image, "PX-27", (278, 305), cv2.FONT_HERSHEY_SIMPLEX, .5, (245, 220, 10), 1)
    phone = PhoneDevices(input_device=None, output_device=None, camera=0, streaming=True)
    push_frame(phone, image, 0.)
    _, old = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 80])
    mask = np.all(image == (245, 220, 10), axis=2)

    def error(encoded):
        """只统计合成型号字样区域的通道绝对误差。"""
        decoded = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
        return cv2.absdiff(image, decoded)[mask].mean()

    assert mask.any() and error(np.frombuffer(phone.frame_at(.03), np.uint8)) < error(old)


def test_phone_sustained_background_does_not_cancel_visual_speech():
    """背景持续被判成人声时保留品牌短答，随后更响的真实插话仍及时撤销旧播报。"""
    pipe = TaskPipeline(GatewayCallbacks())
    pipe.perception_only = True
    pipe.begin_session()
    pipe.segmenter = vad = VadSegmenter(SimpleNamespace(is_speech=lambda *_: True), mobile=True,
                                         on_start=pipe._response_started)
    guard = pipe.response_guard
    ambient = np.full(480 * 100, .02, dtype=np.float32)
    assert not vad.feed(ambient, overlap=True, ended_at=3.)
    assert not guard.is_set() and not vad.frames
    vad.feed(np.full(480 * 9, .16), overlap=True, ended_at=3.27)
    assert not guard.is_set()
    vad.feed(np.full(480, .16), overlap=True, ended_at=3.30)
    assert guard.is_set() and vad.speech_started_at == pytest.approx(3.)
    results = vad.feed(ambient[:480 * 20], ended_at=3.90)
    assert len(results) == 1 and results[0][1]
    assert vad.completed_sequences == [pipe.response_sequence]
    assert not pipe.response_guard.is_set()


def test_phone_noise_history_resets_and_never_changes_desktop():
    """手机学习到的背景不能传到重连后，也不应改变独立桌面语音路径。"""
    detector = SimpleNamespace(is_speech=lambda *_: True)
    phone = VadSegmenter(detector, mobile=True)
    desktop = VadSegmenter(detector)
    noisy = np.full(480 * 100, .024)
    phone.feed(noisy)
    desktop.feed(noisy)
    assert not phone.response_started and desktop.response_started
    phone.reset()
    assert not phone.mobile_levels and not phone.mobile_lows
    phone.feed(np.zeros(480 * 40))
    phone.feed(np.full(480 * 12, .014))
    assert phone.response_started


def test_phone_quiet_speech_at_start_keeps_short_gaps_and_long_phrases():
    """从第一帧开始轻声提问，5ms 的音节低谷应能避免误学成持续底噪。"""
    vad = VadSegmenter(SimpleNamespace(is_speech=lambda *_: True), mobile=True)
    syllable = np.full(480 * 8, .018, dtype=np.float32)
    syllable[:80] = .0004
    assert not vad.feed(np.tile(syllable, 20), ended_at=4.8)
    result = vad.feed(np.zeros(480 * 20), ended_at=5.4)
    assert len(result) == 1 and len(result[0][0]) == 480 * 180


def test_phone_late_onset_uses_preview_history_without_crossing_time():
    """迟到超过快照缓存的请求仍按录制时刻匹配同一视场，过期后不可借用新物品。"""
    phone = PhoneDevices(input_device=None, output_device=None, camera=0, streaming=True)
    label = label_frame()
    push_frame(phone, label, 0.)
    first = phone.latest_video()
    changed = np.zeros_like(label)
    for i in range(1, 26):
        push_frame(phone, changed, 2 + i / 15)
    assert phone.openings.at(.1) is None
    assert phone.opening_at(.1) == (first, None)
    assert phone.frame_at(.1) == first and phone.frame_at(1.1) is None
    assert phone.frame_at(2.1) == phone.latest_video() != first


@pytest.mark.parametrize("stage", ["unpolled", "closing", "busy", "speech", "gate", "requested", "caption"])
def test_phone_visual_tracks_last_stage_once(stage):
    """模拟等待空闲、会话尾部和新话轮，确保同一问题只结算一次且不串到下一题。"""
    pipe = TaskPipeline(GatewayCallbacks())
    pipe.perception_only = True
    pipe.begin_session()
    seq = pipe._response_started()
    pipe.response_policy = "allow"
    pipe.visual_intent = (seq, "object", False)
    pipe._phone_visual_stage = "unpolled"
    pipe.user_quiet = lambda: stage != "speech"
    gate = SimpleNamespace(sequence=seq, blocked=stage == "gate")
    visual = VisualReply(pipe)
    if stage != "unpolled":
        req = asyncio.run(visual.next_input(b"frame", gate, stage == "busy", 6 if stage == "closing" else 45))
        assert bool(req) == (stage in ("caption", "requested"))
        if stage == "caption":
            assert visual.caption(dict(id=req["id"], state="caption", text="杯子。")) == "杯子。"
    if stage == "closing":
        pipe.invalidate()
    else:
        pipe._response_started()
    pipe.note_phone_visual(seq, "caption")
    pipe.invalidate()
    pipe.begin_session()
    key = "phone_visual_closed_closing" if stage == "closing" else f"phone_visual_superseded_{stage}"
    assert pipe.stats() == {"phone_visual_answered" if stage == "caption" else key: 1}
