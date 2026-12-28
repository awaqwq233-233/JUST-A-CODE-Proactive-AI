"""手机播放中的人声确认只在 VAD 工作线程内生效。所有信号由测试生成，不需要设备。"""

from types import SimpleNamespace

import numpy as np
import pytest

from src.omni import phone_voice_gate
from src.omni.voice_activity import VadSegmenter


def signal_blocks(count, value=.08):
    """构造固定长度的 30 ms 信号。"""
    return np.full(480 * count, value, np.float32)


@pytest.mark.parametrize("mobile,overlap", [(True, True), (True, False), (False, True), (False, False)])
@pytest.mark.parametrize("confirmed", [True, False])
def test_pause_only_with_speech_during_local_playback(mobile, overlap, confirmed):
    """桌面及不重叠的问题不受影响，和正在播放的回答重叠时必须有二次人声证据。"""
    calls, dropped = [], []
    segmenter = VadSegmenter(detector=SimpleNamespace(is_speech=lambda *_: True), mobile=mobile,
                             on_start=lambda: calls.append(1) or 10,
                             on_discard=lambda token, reason: dropped.append(reason))
    segmenter.playback_confirm = lambda start, end: confirmed
    assert not segmenter.feed(signal_blocks(10), overlap, 2.)
    ready = not (mobile and overlap and not confirmed)
    assert len(calls) == int(ready)
    result = segmenter.feed(signal_blocks(20, 0), False, 2.6)
    assert len(result) == int(ready)
    assert segmenter.completed_sequences == ([10] if ready else [])
    assert dropped == ([] if ready else ["playback_noise"])


def test_initial_taps_do_not_consume_a_real_question():
    """噪声起头后紧接真人时，第一次看到足够语音证据就冻结，开口和提交各一次。"""
    starts = []
    segmenter = VadSegmenter(detector=SimpleNamespace(is_speech=lambda *_: True), mobile=True,
                             on_start=lambda: starts.append(True) or -1)
    segmenter.playback_confirm = lambda start, end: end - start >= .36
    segmenter.feed(signal_blocks(10), True, 1.)
    assert not starts
    segmenter.feed(signal_blocks(7), True, 1.21)
    assert starts == [True]
    result = segmenter.feed(signal_blocks(20, 0), False, 1.81)
    assert len(result) == 1 and segmenter.completed_sequences == [-1] and starts == [True]


def test_bounded_context_matches_uneven_chunks_and_has_no_lookahead():
    """保留上一个窗尾 64 个采样，不覆盖原录音，不允许大包的未来人声替当前碰撞作证。"""
    recorder = []

    def run(names, feed):
        """模拟 ONNX 使用上一次的状态，输出固定置信度。"""
        values = feed["input"]
        assert values.shape[1] == 576
        recorder.append(values.copy())
        return np.ones(len(values), dtype=np.float32) * .88, feed["h"] + 1, feed["c"] + 1

    gate = object.__new__(phone_voice_gate.PlaybackSpeech)
    gate.session = SimpleNamespace(run=run)
    gate.reset()
    audio = np.arange(2222, dtype=np.float32)
    original = audio.copy()
    for left, right in [(0, 94), (94, 701), (701, 2048), (2048, 2222)]:
        gate.feed(audio[left:right], right / 16000)
    frames = np.vstack(recorder)
    np.testing.assert_array_equal(frames[0, :64], 0)
    np.testing.assert_array_equal(frames[1:, :64], frames[:-1, -64:])
    np.testing.assert_array_equal(frames[:, 64:].ravel(), original[:2048])
    np.testing.assert_array_equal(audio, original)
    assert not gate.confirms(0., .09) and gate.confirms(0., .096)
    assert not gate.confirms(.065, .13)
    assert len(gate.tail) == 174
    gate.reset()
    assert not gate.confirms(0., .13) and not gate.h.any() and not len(gate.tail)


def test_locked_cpu_vad_rejects_machine_noise_and_preserves_input():
    """用安装器共用的实际锁定模型判定一秒持续低频与静音，不生成或保留语音。"""
    gate = phone_voice_gate.PlaybackSpeech()
    samples = np.sin(np.arange(16000) * (2 * np.pi * 125 / 16000)).astype("float32") * .05
    source = np.r_[np.zeros(16000, np.float32), samples, np.zeros(16000, np.float32)]
    before = source.copy()
    for index in range(0, len(source), 1024):
        block = source[index:index + 1024]
        gate.feed(block, (index + len(block)) / 16000)
    assert not gate.confirms(0., 3.)
    np.testing.assert_array_equal(source, before)


def test_broken_vad_asset_never_runs(monkeypatch, tmp_path):
    """提前拒绝尺寸相同但内容错误的权重，不创建 ONNX 会话。"""
    file = tmp_path / "vad.onnx"
    file.write_bytes(b"wrong")
    dist = SimpleNamespace(version="1", locate_file=lambda _: file)
    monkeypatch.setattr(phone_voice_gate, "distribution", lambda _: dist)
    monkeypatch.setattr(phone_voice_gate, "model_spec", lambda _: dict(
        path="vad.onnx", version="1", bytes=5, sha256="0" * 64))
    with pytest.raises(ValueError, match="清单"):
        phone_voice_gate.PlaybackSpeech()
