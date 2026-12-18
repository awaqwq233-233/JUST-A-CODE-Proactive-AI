"""本机文件对照。使用已有 CAMPPlus 检查短句能否区分目标和干扰音色，不打开设备或启用在线拦截。"""

import argparse
import json
from pathlib import Path

import numpy as np
import soundfile as sf

from src.omni.realtime_protocol import INPUT_RATE, load_audio
from src.omni.voice_conditioning import file_digest, frontend_lock, speaker_features


def read_clip(path, *, reference=False):
    """读取单句或参考片段，裁掉两端静音并检查有效时长。"""
    info = sf.info(path)
    if not 0 < info.duration <= 30:
        raise ValueError("单个样本须在 30 秒内")
    data = load_audio(path)
    active = np.flatnonzero(np.abs(data) > max(.0005, np.max(np.abs(data)) * .01))
    if not len(active):
        raise ValueError("样本缺少有效声音")
    data = data[active[0]:active[-1] + 1]
    if len(data) < INPUT_RATE * (3 if reference else .3):
        raise ValueError("参考音需至少 3 秒，待测短句需至少 300 毫秒")
    return data


def encoder(model_dir):
    """核对固定说话人模型哈希并仅用 CPU 推理，不加载本地大语言模型。"""
    import onnxruntime as ort

    path = model_dir / "campplus.onnx"
    if file_digest(path) != frontend_lock()["files"]["campplus.onnx"]:
        raise ValueError("CAMPPlus 校验失败")
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    opts.inter_op_num_threads = 1
    session = ort.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])
    name = session.get_inputs()[0].name

    def encode(samples):
        """只在内存中生成归一化的说话人向量。"""
        vector = session.run(None, {name: speaker_features(samples)})[0].ravel()
        return normalize(vector)

    return encode


def normalize(vector):
    """拒绝无效或无法使用余弦相似度的向量。"""
    norm = np.linalg.norm(vector)
    if not np.isfinite(norm) or norm <= 1e-8:
        raise ValueError("说话人特征无效")
    return vector / norm


def references(encode, samples):
    """比较整段参考与多个短段的归一化均值，跳过近乎无声的分段。"""
    step = INPUT_RATE * 3 // 2
    parts = [samples[i:i + step] for i in range(0, len(samples) - step + 1, step)]
    vectors = [encode(part) for part in parts if np.sqrt(np.mean(part ** 2)) > .0005]
    if not vectors:
        raise ValueError("参考音缺少足够的有声片段")
    return {"whole": encode(samples), "segments": normalize(np.mean(vectors, axis=0))}


def compare(encode, profiles, target, other, threshold, window_ms):
    """同一待测片段只编码一次，返回每种方案的通过和误接计数，不输出身份或向量。"""
    results = {key: {"target_pass": 0, "target_total": 0, "other_pass": 0, "other_total": 0} for key in profiles}
    for group, clips in (("target", target), ("other", other)):
        for clip in clips:
            features = encode(clip[:window_ms * INPUT_RATE // 1000])
            for name, profile in profiles.items():
                results[name][group + "_total"] += 1
                results[name][group + "_pass"] += int(float(profile @ features) >= threshold)
    return results


def main():
    """只处理显式给出的本机授权文件，终端仅输出参数和聚合数字。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path, required=True, help="已有的 voice-frontend 目录")
    parser.add_argument("--reference", type=Path, required=True, help="独立的目标参考音")
    parser.add_argument("--target", type=Path, nargs="+", required=True, help="同一音色的其他短句")
    parser.add_argument("--other", type=Path, nargs="+", required=True, help="不同音色的短句")
    parser.add_argument("--window-ms", type=int, default=700)
    parser.add_argument("--threshold", type=float, default=.4)
    args = parser.parse_args()
    if not 300 <= args.window_ms <= 3000 or not -1 <= args.threshold <= 1:
        parser.error("窗口须为 300–3000 ms，余弦阈值须在 -1 至 1 之间")
    paths = [args.reference, *args.target, *args.other]
    if len({p.resolve() for p in paths}) != len(paths):
        parser.error("参考、目标和干扰须使用互不重复的样本")
    try:
        encode = encoder(args.model_dir)
        profiles = references(encode, read_clip(args.reference, reference=True))
        results = compare(encode, profiles, map(read_clip, args.target), map(read_clip, args.other),
                          args.threshold, args.window_ms)
    except (OSError, RuntimeError, ValueError) as error:
        parser.error(f"请检查本地音频、时长和模型完整性（{type(error).__name__}）")
    print(json.dumps(dict(window_ms=args.window_ms, threshold=args.threshold, results=results), indent=2))


if __name__ == "__main__":
    main()
