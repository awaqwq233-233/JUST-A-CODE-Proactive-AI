"""只用临时合成波形和占位向量测试说话人离线对照。"""

import numpy as np
import pytest
import soundfile as sf

import verify_phone_speaker as probe


def test_offline_speaker_counts_do_not_expose_vectors():
    """每个短句只取指定窗口，两个参考方法共享结果且不输出向量。"""
    seen = []

    def encode(pcm):
        """使用符号模拟两个不同的音色。"""
        seen.append(len(pcm))
        return np.array([1., 0.]) if pcm[0] > 0 else np.array([0., 1.])

    pcm = np.ones(48000, dtype=np.float32)
    profiles = probe.references(encode, pcm)
    assert seen == [24000, 24000, 48000]
    data = probe.compare(encode, profiles, [pcm, -pcm], [-pcm], .4, 700)
    expected = dict(target_pass=1, target_total=2, other_pass=0, other_total=1)
    assert data == dict(whole=expected, segments=expected)
    assert seen[3:] == [11200] * 3


def test_offline_speaker_rejects_silence_and_short_reference(tmp_path):
    """切除静音后再检查时长，同一短句不可作为长参考音。"""
    path = tmp_path / "synthetic.wav"
    sf.write(path, np.zeros(16000), 16000)
    with pytest.raises(ValueError, match="有效声音"):
        probe.read_clip(path)
    sf.write(path, np.pad(np.full(8000, .1), 32000), 16000)
    assert len(probe.read_clip(path)) == 8000
    with pytest.raises(ValueError, match="参考音"):
        probe.read_clip(path, reference=True)
    with pytest.raises(ValueError):
        probe.normalize(np.zeros(2))


def test_offline_speaker_rejects_unverified_model(tmp_path):
    """外部文件必须与版本锁一致，不执行未验证 ONNX。"""
    (tmp_path / "campplus.onnx").write_bytes(b"wrong")
    with pytest.raises(ValueError, match="校验失败"):
        probe.encoder(tmp_path)
