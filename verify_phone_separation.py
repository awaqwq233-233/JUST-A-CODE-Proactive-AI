"""手机双人语音离线对照。只合成测试音，比较原声、音量选路、参考音选路和拒识。"""

import argparse
from collections import Counter, defaultdict
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

import numpy as np

from new_computer_download import prepare_separation
from src.omni.dialogue import focused_question, playback_stop
from src.omni.phone_dialogue import directed_turn, label_fields
from src.omni.realtime_protocol import INPUT_RATE, load_audio
from src.omni.task_pipeline import transcription_quality
from src.omni.transcription_worker import DEFAULT_MODEL_DIR, WhisperProcess
from src.omni.voice_activity import PhoneOnsets, VadSegmenter
from verify_phone_speaker import encoder, references

VOICES = ("Grandma", "Grandpa", "Rocko", "Shelley")
# 句子编号沿用本机合成语料，参考句与混音中的台词分开。
PHRASES = {
    4: "先停一下。", 18: "你别停下，接着讲。", 19: "停车场已经满了。",
    20: "明天早上吃完饭，我们一起去海边。远处山脚下有个小村庄，附近还有许多小商店。",
    21: "今天打算换一个新的背包，带两个杯子出门。我已经想好要送给谁了。",
    22: "每一层都有好几间展室，请按顺序参观。",
    23: "别说了。", 24: "这个是什么？", 25: "这是什么品牌？", 26: "它是什么型号？",
}
COMMANDS = {4: "stop", 23: "stop", 24: "object", 25: "brand", 26: "model"}
THRESHOLD = .4


def synthetic_voices(directory):
    """枚举已装的普通话音色，始终指定文件输出，缺失或空音轨直接报错。"""
    listing = subprocess.check_output(["/usr/bin/say", "-v", "?"], text=True, encoding="utf-8")
    voices = [line.split("zh_CN")[0].strip() for line in listing.splitlines() if "zh_CN" in line]
    clips = {}
    for i, name in enumerate(VOICES):
        voice = next((v for v in voices if v.split()[0] == name), None)
        if not voice:
            raise ValueError(f"缺少系统中文音色 {name}")
        for j, text in PHRASES.items():
            output = directory / f"{i}-{j}.aiff"
            rate = (170, 185, 196, 158)[j % 4]
            subprocess.run(["/usr/bin/say", "-v", voice, "-r", str(rate), "-o", output, text],
                           check=True, timeout=15)
            samples = load_audio(output)
            active = np.flatnonzero(abs(samples) > .001)
            if len(active) < 2 or active[-1] - active[0] < 4800:
                raise ValueError(f"合成测试句无效，请检查 {name} 音色")
            x = samples[active[0]:active[-1] + 1]
            clips[i, j] = x * .065 / np.sqrt(np.mean(x * x))
    return clips


def trials(clips, i, *, quick=False):
    """只在混合前为背景截段配平 RMS。旁人独自说命令、本人否定和背景独白另行计分。"""
    for ratio in (0., .35, 1., 2.):
        for j, expected in COMMANDS.items():
            if quick and (ratio, j) not in {(0., 4), (.35, 4), (1., 24), (1., 25), (2., 26)}:
                continue
            a = clips[i, j]
            b = clips[(i + 1 + j % 3) % len(VOICES), 22]
            start = 1700 * i + 1000 * (j % 3)
            b = np.resize(b, start + len(a))[start:]
            b = b * np.sqrt(np.mean(a * a) / np.mean(b * b))
            yield f"ratio_{ratio:g}", expected, a + b * ratio
    for j in ((18,) if quick else (18, 19)):
        yield "negative", "ignore", clips[i, j]
    for j in ((4, 22) if quick else (*COMMANDS, 22)):
        group = "other_stop" if COMMANDS.get(j) == "stop" else "other"
        yield group, "ignore", clips[(i + 1) % len(VOICES), j]


def opening(audio, window_ms=500):
    """模拟 1200 ms 收到云端 750 ms 开口。仅取已确认的本机起点后的短窗。"""
    onsets = PhoneOnsets()
    start = confirmed = None
    for end in range(100, 1800, 100):
        block = audio[(end - 100) * 16:end * 16]
        if len(block) < 1600:
            break
        onset = onsets.measure(block, end)
        if start is None and onset is not None:
            onsets.record(onset)
            if onsets.take(750):
                start, confirmed = onset, max(end, 1200)
        if start is not None and end >= start + window_ms:
            return confirmed, end, audio[start * 16:(start + window_ms) * 16]
    # 现有策略只需确认开口。即使等不满整个短窗，仍应保留它的发图计数。
    return confirmed, None, None


def split_batch(inputs):
    """独立 CPU 解释器只收到波形；同一批短窗与整句各自推理，返回时长不含启动和管道。"""
    if not inputs:
        return {}
    buffer = io.BytesIO()
    np.savez(buffer, **inputs)
    result = subprocess.run([prepare_separation.PYTHON, "-I", prepare_separation.__file__, "--batch"],
                            input=buffer.getvalue(), stdout=subprocess.PIPE, check=True, timeout=180)
    with np.load(io.BytesIO(result.stdout), allow_pickle=False) as data:
        return {key: (data[key], float(data[key + "_ms"])) for key in inputs}


def similarity(samples, encode, profile):
    """裁掉边缘静音并保留至少 300 ms，无法提取有效特征的静音支路不参与匹配。"""
    active = np.flatnonzero(abs(samples) >= max(.0005, .02 * np.max(abs(samples))))
    if not len(active):
        return -1.
    start = min(int(active[0]), len(samples) - 4800)
    clip = samples[start:max(start + 4800, int(active[-1]) + 1)]
    return float(np.dot(encode(clip), profile))


def select(levels, scores):
    """返回原声 0 或分离路 1、2。弱路不足两成，或原声相似度高出至少 0.1 时保留原声。"""
    best = 1 + int(np.argmax(scores[1:]))
    if min(levels) < .2 * max(levels) or scores[0] >= scores[best] + .1:
        return 0
    return best


def decision(audio, split, encode, profile):
    """只使用当前可见波形和独立参考音，返回各策略选路与实测计算时间。"""
    stems, split_ms = split
    start = time.perf_counter()
    raw = similarity(audio, encode, profile)
    raw_ms = (time.perf_counter() - start) * 1000
    scores = [raw, *(similarity(stem, encode, profile) for stem in stems)]
    levels = np.sqrt(np.mean(stems * stems, axis=1))
    index = select(levels, scores)
    cost = split_ms + (time.perf_counter() - start) * 1000
    return dict(raw=0, loud=1 + int(np.argmax(levels)), selected=index,
                gated=index if scores[index] >= THRESHOLD else None,
                raw_gated=0 if raw >= THRESHOLD else None), cost, raw_ms


def intent(text):
    """模拟视觉答复正在播放时的整句意图。缺少合格转写与明确闲谈分别统计。"""
    if not text:
        return "rejected"
    if playback_stop(text, interrupting=True):
        return "stop"
    if "model" in label_fields(text):
        return "model"
    question = focused_question(text)
    if question:
        return question[0]
    return "directed" if directed_turn(text) else "ignore"


def disposition(counts, expected, actual):
    """把漏判、误停和其他打断分开。无转写、分句失败或声纹拒绝不记为正确识别。"""
    counts["total"] += 1
    counts["false_stop"] += int(actual == "stop" and expected != "stop")
    if expected == "ignore":
        counts["false_interrupt"] += int(actual in {"stop", "model", "object", "brand", "directed"})
    else:
        counts[expected + "_total"] += 1
        counts[expected + "_hit"] += int(actual == expected)
        counts["hits"] += int(actual == expected)
    if actual in {"rejected", "no_segment", "blocked"}:
        counts[actual] += 1


def image_delay(available, cost):
    """结果在下一次 100 ms 发包时生效。沿用百炼开口后 1 秒的过期条件。"""
    ready = int(np.ceil((available + cost) / 100)) * 100
    return ready - 1200 if ready <= 1750 else None


def prepare_inputs(cases, summary, costs, window_ms):
    """原始混音只切句一次。开头与整句分别入批，先记录当前客户端的发图基线。"""
    inputs, windows = {}, {}
    for i, (group, expected, mixture) in enumerate(cases):
        audio = np.pad(mixture, (INPUT_RATE, INPUT_RATE))
        segments = VadSegmenter(mobile=True).feed(audio, overlap=True)
        if len(segments) == 1:
            inputs[f"full{i}"] = segments[0][0]
        # 目标停词不需要画面，不能把它计作保留的视觉问题。旁人喊停仍属非目标输入。
        if expected == "stop":
            continue
        summary[group]["image_trials"] += 1
        confirmed, available, window = opening(audio, window_ms)
        if confirmed is None:
            continue
        summary[group]["onset_images"] += 1
        costs["onset_wait_ms"].append(confirmed - 1200)
        if window is None:
            for method in ("gated", "raw_gated"):
                summary[group][method + "_late"] += 1
        else:
            windows[i] = available
            inputs[f"start{i}"] = window
    return inputs, windows


def measure_trials(cases, encode, profile, whisper, summary, costs, window_ms=500):
    """所有策略共享每路的一次手机解码。开头与整句共享音色参考，不共享未来信号。"""
    inputs, windows = prepare_inputs(cases, summary, costs, window_ms)
    split = split_batch(inputs)
    for i, (group, expected, _) in enumerate(cases):
        row = summary[group]
        row["trials"] += 1
        if i in windows:
            key = f"start{i}"
            choices, ms, raw_ms = decision(inputs[key], split[key], encode, profile)
            costs["start_ms"].append(ms)
            for method, elapsed in (("raw_gated", raw_ms), ("gated", ms)):
                delay = image_delay(windows[i], elapsed)
                if delay is None:
                    row[method + "_late"] += 1
                elif choices[method] is not None:
                    row[method + "_images"] += 1
                    costs[method + "_wait_ms"].append(delay)

        key = f"full{i}"
        if key not in inputs:
            for counts in row["local"].values():
                disposition(counts, expected, "no_segment")
            continue
        audio = inputs[key]
        choices, ms, _ = decision(audio, split[key], encode, profile)
        costs["sentence_ms"].append(ms)
        row["kept_raw"] += int(choices["selected"] == 0)
        signals = (audio, *split[key][0])
        results = {None: "blocked"}
        for name, index in choices.items():
            if index not in results:
                start = time.perf_counter()
                text, _ = transcription_quality(whisper.transcribe(signals[index]))
                costs["decode_ms"].append((time.perf_counter() - start) * 1000)
                results[index] = intent(text)
            disposition(row["local"][name], expected, results[index])


def new_group():
    """分母按所有合成试次累计，分句失败和错过发图期限不会从表中消失。"""
    methods = ("raw", "loud", "selected", "gated", "raw_gated")
    return dict(trials=0, kept_raw=0, image_trials=0, onset_images=0, gated_images=0, gated_late=0,
                raw_gated_images=0, raw_gated_late=0, local={name: Counter() for name in methods})


def run(clips, encode, whisper, quick=False, window_ms=500):
    """用独立的参考句作分段平均，仅输出组级计数和本机耗时，不返回文本、音频或向量。"""
    summary, costs = defaultdict(new_group), defaultdict(list)
    for i in range(1 if quick else len(VOICES)):
        reference = np.concatenate([clips[i, 20], clips[i, 21]])
        profile = references(encode, reference)["segments"]
        cases = list(trials(clips, i, quick=quick))
        measure_trials(cases, encode, profile, whisper, summary, costs, window_ms)
    timing = {name: dict(n=len(data), median=round(float(np.median(data)), 1),
                         p95=round(float(np.percentile(data, 95)), 1)) for name, data in costs.items()}
    return dict(quick=quick, threshold=THRESHOLD, window_ms=window_ms, groups=summary, timing=timing)


def main(argv=None):
    """仅启动离线文件合成和本地 CPU 子进程，不读取云配置或打开设备。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path, required=True, help="本机已校验的 voice-frontend 目录")
    parser.add_argument("--whisper-model-dir", type=Path,
                        default=os.environ.get("JAC_WHISPER_MODEL_DIR", DEFAULT_MODEL_DIR))
    parser.add_argument("--quick", action="store_true", help="只跑 8 条检查，不用于评估准确率")
    parser.add_argument("--window-ms", type=int, choices=(300, 400, 500), default=500,
                        help="模拟发图前等待的手机开口语音长度，单位为毫秒")
    args = parser.parse_args(argv)
    if not prepare_separation.PYTHON.is_file() or not prepare_separation.WEIGHTS.is_file():
        parser.error("请先运行 setup_new_computer.py --only separation")
    encode = encoder(args.model_dir)
    with tempfile.TemporaryDirectory() as tmp:
        clips = synthetic_voices(Path(tmp))
    whisper = WhisperProcess(args.whisper_model_dir)
    whisper.mobile = True
    try:
        whisper.start()
        print(json.dumps(run(clips, encode, whisper, args.quick, args.window_ms), indent=2))
    finally:
        whisper.stop()
        whisper.close()


if __name__ == "__main__":
    main()
