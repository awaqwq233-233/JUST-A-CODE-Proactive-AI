"""纯合成验证离线分离、选路与计数。不加载 Torch、Whisper 权重或使用真实设备。"""

from collections import Counter, defaultdict
import hashlib
import json
import subprocess
import sys

import numpy as np
import pytest

from new_computer_download import prepare_separation as setup
import verify_phone_separation as probe


def test_install_is_optional_and_import_is_lightweight():
    """网关与手机安装预演无分离依赖，实验阶段可独立预演。"""
    cmd = [sys.executable, "new_computer_download/setup_new_computer.py", "--dry-run", "--only"]
    for stage in ("gateway", "phone", "separation"):
        result = subprocess.run(cmd + [stage], cwd=setup.ROOT, capture_output=True, text=True,
                                check=True, timeout=10)
        assert ("phone-separation" in result.stdout) == (stage == "separation")
    subprocess.run([sys.executable, "-c", "import sys, verify_phone_separation; "
                    "assert not {'torch','torchaudio','faster_whisper'} & sys.modules.keys()"],
                   cwd=setup.ROOT, check=True, timeout=10)


def test_offline_weights_refuse_overwrite_and_bad_archive(tmp_path, monkeypatch):
    """错误的文件长度或哈希不能通过。复用时再次核对，不修改已有文件。"""
    weights, archive = tmp_path / "store/weights", tmp_path / "archive"
    monkeypatch.setattr(setup, "WEIGHTS", weights)
    monkeypatch.setattr(setup, "LOCK", dict(bytes=4, sha256=hashlib.sha256(b"test").hexdigest()))
    monkeypatch.setenv("JAC_SEPARATION_ARCHIVE", str(archive))
    for invalid in (b"test+", b"fail"):
        archive.write_bytes(invalid)
        with pytest.raises(ValueError, match="校验失败"):
            setup.prepare_weights()
        assert not weights.exists()
    archive.write_bytes(b"test")
    setup.prepare_weights()
    assert setup.verified_bytes(weights) == b"test"
    weights.write_bytes(b"xxxx")
    with pytest.raises(ValueError, match="校验失败"):
        setup.prepare_weights()
    assert weights.read_bytes() == b"xxxx"


def test_restore_scale_handles_polarity_relative_level_and_overload():
    """校正共同反相和数万倍的增益，禁止分别归一化改变原音量排序。"""
    stems = np.array([[.25, .1, -.1], [0, .03, .05]], np.float32)
    mono = stems.sum(axis=0)
    got = setup.restore_scale(mono, -60000 * stems)
    np.testing.assert_allclose(got, stems, rtol=1e-5)
    peak = setup.restore_scale(mono * 8, stems)
    assert np.max(abs(peak)) <= .991
    np.testing.assert_allclose(peak / peak[0, 0], stems / stems[0, 0], rtol=1e-5)


@pytest.mark.parametrize("bad", [np.zeros((2, 8)), np.ones((1, 8)), np.full((2, 8), np.nan)])
def test_restore_scale_rejects_invalid_outputs(bad):
    """静音、单路、非有限输出不能被当作分离成功。"""
    with pytest.raises(ValueError):
        setup.restore_scale(np.ones(8), bad)


def test_selection_is_independent_of_speaker_order_and_truth():
    """音量不是目标标签。安静或原音更可靠时保留混音。"""
    assert probe.select([.8, .4], [.1, .3, .7]) == 2
    assert probe.select([.4, .8], [.1, .7, .3]) == 1
    assert probe.select([.1, .9], [.1, .7, .3]) == 0
    assert probe.select([.8, .4], [.9, .7, .3]) == 0

    def encode(samples):
        """以首样本替代匹配分数，模拟另一人独自发声。"""
        return np.array([samples[0]])

    mix = np.full(8000, .35, dtype=np.float32)
    result, ms, _ = probe.decision(mix, (np.array([mix * .25, mix * .75]), 80.), encode, [1.])
    assert result["gated"] is result["raw_gated"] is None
    assert result["loud"] == 2 and ms >= 80


def test_opening_does_not_use_future_audio_or_miss_baseline(monkeypatch):
    """开头只见已到达的 500 ms。较晚确认时保留基线，分离窗口不能越过发图时限。"""
    class Onsets:
        """给出可控的本机起点与确认时间。"""
        start = 1010

        def measure(self, block, end):
            """在一个完整音频包结束时报告开口。"""
            return self.start if end == 1600 else None

        def record(self, onset):
            """封装测试用的已确认事件。"""
            assert onset == self.start

        def take(self, stamp):
            """沿用半秒匹配范围。"""
            return abs(stamp - self.start) <= 500

    monkeypatch.setattr(probe, "PhoneOnsets", Onsets)
    audio = np.arange(48000, dtype=np.float32)
    confirmed, ready, pcm = probe.opening(audio)
    assert confirmed == ready == 1600
    np.testing.assert_array_equal(pcm, audio[1010 * 16:1510 * 16])
    assert probe.opening(audio, 400)[2].shape == (6400,)
    assert probe.opening(audio, 300)[2].shape == (4800,)
    assert probe.image_delay(ready, 100) == 500
    assert probe.image_delay(ready, 100.1) is None
    Onsets.start = 1240
    assert probe.opening(audio) == (1600, None, None)
    Onsets.start = 1260
    assert probe.opening(audio) == (None, None, None)


def test_image_totals_distinguish_visual_target_from_bystander(monkeypatch):
    """本人喊停不需要图。旁人说话仍算负例，短窗收不齐也不能从当前策略的分母删掉。"""
    audio = np.zeros(4800, dtype=np.float32)
    cases = [("ratio_1", "stop", audio), ("ratio_1", "brand", audio), ("other_stop", "ignore", audio)]
    rows, costs = defaultdict(probe.new_group), defaultdict(list)
    replies = iter([(1400, 1500, audio), (1600, None, None)])
    monkeypatch.setattr(probe, "opening", lambda *_: next(replies))
    inputs, windows = probe.prepare_inputs(cases, rows, costs, 300)
    assert list(inputs) == ["start1"] and windows == {1: 1500}
    assert costs["onset_wait_ms"] == [200, 400]
    assert rows["ratio_1"]["image_trials"] == rows["ratio_1"]["onset_images"] == 1
    assert rows["other_stop"]["image_trials"] == rows["other_stop"]["gated_late"] == 1
    assert rows["other_stop"]["raw_gated_late"] == 1


def test_background_is_normalized_after_cutting():
    """背景有响弱交替时，实际混入的每个截段都达到目标比例。"""
    speech = np.full(8000, .05, dtype=np.float32)
    background = np.repeat(np.array([.2, .01], dtype=np.float32), 10000)
    clips = {(i, j): background if j == 22 else speech for i in range(4) for j in probe.PHRASES}
    for group, _, mix in probe.trials(clips, 0):
        if group.startswith("ratio_"):
            ratio = np.linalg.norm(mix - speech) / np.linalg.norm(speech)
            assert ratio == pytest.approx(float(group.removeprefix("ratio_")), abs=1e-5)


def test_intent_uses_playback_rules_and_counts_negative_examples():
    """误停、误打断和缺少转写单列。否定句不截取停词。"""
    assert [probe.intent(t) for t in ("听一下", "不要停一下", "这个是什么", "是什么型号", "这是什么牌子")] == [
        "stop", "ignore", "object", "model", "brand"]
    row = Counter()
    for name in ("stop", "directed", "rejected", "no_segment", "blocked", "ignore"):
        probe.disposition(row, "ignore", name)
    assert row == dict(total=6, false_stop=1, false_interrupt=2, rejected=1, no_segment=1, blocked=1)


def test_no_speech_is_a_miss_not_a_true_negative():
    """分句失败不调用任何模型，仍进入每种策略的分母。"""
    rows = defaultdict(probe.new_group)
    probe.measure_trials([("quiet", "stop", np.zeros(8000, np.float32))], None, None, None,
                         rows, defaultdict(list))
    assert rows["quiet"]["onset_images"] == 0
    for metrics in rows["quiet"]["local"].values():
        assert metrics == dict(total=1, false_stop=0, stop_total=1, stop_hit=0, hits=0, no_segment=1)


def test_matched_mixtures_share_decode_without_disclosing_text(monkeypatch):
    """同一候选只转写一次，最终结果仅含统计值。"""
    mix = np.full(8000, .4, dtype=np.float32)
    clips = {(i, j): mix for i in range(len(probe.VOICES)) for j in probe.PHRASES}
    assert len(list(probe.trials(clips, 0))) == 28
    assert len(list(probe.trials(clips, 0, quick=True))) == 8

    def synthetic_batch(inputs):
        """较弱支路远小于主声，选路应返回原始输入。"""
        return {k: (np.array([v, v * .01]), 8.) for k, v in inputs.items()}

    class Decoder:
        """返回可接受的停止指令并记录调用次数。"""
        calls = 0

        def transcribe(self, samples):
            """不保存波形或调用外部进程。"""
            self.calls += 1
            return [dict(text="停一下", avg_logprob=-.1, no_speech_prob=.01, compression_ratio=1.)]

    decoder = Decoder()
    monkeypatch.setattr(probe, "split_batch", synthetic_batch)
    monkeypatch.setattr(probe, "prepare_inputs", lambda *a: ({"full0": mix}, {}))
    rows = defaultdict(probe.new_group)
    probe.measure_trials([("other", "ignore", mix)], lambda x: np.ones(1), [1.], decoder,
                         rows, defaultdict(list))
    assert decoder.calls == 2
    assert all(c["false_stop"] == 1 for c in rows["other"]["local"].values())
    assert "停一下" not in json.dumps(rows, ensure_ascii=False)
