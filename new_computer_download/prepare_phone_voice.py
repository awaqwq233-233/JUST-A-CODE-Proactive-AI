"""仅本机 MiniCPM 手机会话需要。用静音和固定语料预制参考音色，无需耳机、摄像头或 API。"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from contextlib import AsyncExitStack, asynccontextmanager, redirect_stdout
import json
from pathlib import Path
import re
import sys
from uuid import uuid4

import numpy as np
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from src.omni import realtime_protocol as protocol
from src.omni.phone_native import NativeVoice, NOTICES, NUMBERS, VOCABULARY, readback
from verify_native_reliability import NativeObserver


@asynccontextmanager
async def local_backend():
    """复用正式启动器的端口、补丁和模型校验。已有服务不接管，只停止此次启动的进程。"""
    from src.omni.backend_control import LAUNCHER, load_profile
    profile = load_profile()
    command = [sys.executable, "-u", str(LAUNCHER), "--verify-sha", "--events-json"]
    for name in ("demo_dir", "engine_dir", "model_dir"):
        if not profile[name]:
            raise ValueError("请先配置桌面本地后端的 Demo、引擎和模型目录")
        command.extend(["--" + name.replace("_", "-"), profile[name]])
    process = await asyncio.create_subprocess_exec(
        *command, cwd=ROOT, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        async with asyncio.timeout(240):
            while line := await process.stdout.readline():
                if not line.startswith(b"{"):
                    continue
                event = json.loads(line)
                if event.get("event") == "jac.backend" and event.get("state") == "ready":
                    break
            else:
                raise RuntimeError("锁定后端未就绪，请检查配置、模型及端口是否已被占用")
        yield
    finally:
        if process.returncode is None:
            process.terminate()
        await asyncio.wait_for(process.wait(), 50)


def silent_input(**fields):
    """离线预制只发送固定长度的全零语音，不加载任何输入设备。"""
    packet = protocol.build_input(np.zeros(protocol.INPUT_RATE, dtype="<f4"))
    packet["input"].update(fields)
    return json.dumps(packet)


@asynccontextmanager
async def native_session(voice):
    """验证参考音哈希与原生任务能力，预热完成才开始送词，退出等待服务端关闭。"""
    target = json.loads((ROOT / "backend.lock.json").read_text(encoding="utf-8"))["protocol"]["url"]
    async with connect(protocol.gateway_url(target, "video"), proxy=None, max_size=8 << 20) as ws:
        counts = Counter()
        await protocol.receive_until(ws, "session.queue_done", 30, counts)
        init = protocol.build_init("请用自然、清晰的普通话朗读，数字之间稍作停顿。", voice)
        await ws.send(json.dumps(init))
        try:
            created = await protocol.receive_until(ws, "session.created", 120, counts)
            protocol.require_voice_condition(created, init)
            protocol.require_task_speech(created)
            protocol.require_phone_explain(created)
            for _ in range(4):
                await ws.send(silent_input(force_listen=True))
                async with asyncio.timeout(8):
                    while True:
                        event = protocol.check_event(await ws.recv())
                        if event["type"] == "response.output.delta" and event.get("kind") == "listen":
                            break
            yield ws
        finally:
            await ws.send(json.dumps({"type": "session.close"}))
            await protocol.receive_until(ws, "session.closed", 35, counts)


async def synthesize(ws, text):
    """按唯一任务 ID 验收完整字面文本、非静音音频与样本数，错误的半句话绝不落盘。"""
    observer = NativeObserver(save_audio=True)
    identifier = "visual:prepare:" + uuid4().hex
    observer.add(identifier, text)
    job = observer.jobs[identifier]
    await ws.send(silent_input(task_speech={"id": identifier, "text": text}))
    async with asyncio.timeout(25):
        while not job["done"]:
            try:
                event = protocol.check_event(await asyncio.wait_for(ws.recv(), .5))
            except TimeoutError:
                # 只在字面文本尚未解码完时驱动下一块，不向忙碌后端积压输入。
                if job["received"] != text:
                    await ws.send(silent_input())
                continue
            if event["type"] == "task.speech" and event.get("id") == identifier and event.get("state") == "error":
                return None
            observer.accept(event)
    if job["samples"] > 8 * protocol.OUTPUT_RATE:
        return None
    pcm = np.concatenate(job["pcm"])
    return pcm / max(1., float(np.abs(pcm).max()) / .97)


def quiet_frames(pcm):
    """以五毫秒为一帧筛出词间静音，平滑瞬时尖峰，避免将一个音节切成两段。"""
    frames = pcm[:len(pcm) // 120 * 120].reshape(-1, 120)
    level = np.sqrt(np.mean(frames ** 2, axis=1))
    quiet = level < max(.002, level.max() * .03)
    return np.convolve(quiet, np.ones(5), mode="same") >= 3


def word_clip(pcm):
    """保留首尾各二十毫秒并在边缘淡入淡出，压低组间音量突变，不改变音调和语速。"""
    active = np.flatnonzero(~quiet_frames(pcm))
    if not active.size:
        return None
    clip = pcm[max(0, active[0] - 4) * 120:(active[-1] + 5) * 120].copy()
    if not .15 * protocol.OUTPUT_RATE <= len(clip) <= protocol.OUTPUT_RATE:
        return None
    ramp = np.linspace(0, 1, 72, dtype=np.float32)
    clip[:72] *= ramp
    clip[-72:] *= ramp[::-1]
    gain = np.clip(.09 / np.sqrt(np.mean(clip ** 2)), .75, 1.35)
    clip *= min(gain, .97 / np.abs(clip).max())
    return clip


def split_group(model, words, pcm):
    """正序整段复听后只在明显静音切分，倒序重拼再复听，错读或切错一词就整组重试。"""
    if pcm is None or len(pcm) < 4800 or readback(model, pcm) != "".join(words):
        return {}
    quiet = quiet_frames(pcm)
    edges = np.flatnonzero(np.diff(np.r_[0, quiet, 0])).reshape(-1, 2)
    gaps = sorted(((hi - lo, (hi + lo) * 60) for lo, hi in edges
                   if lo > 0 and hi < len(quiet) and hi - lo >= 16), reverse=True)
    if len(gaps) < len(words) - 1:
        return {}
    boundaries = sorted(mid for _, mid in gaps[:len(words) - 1])
    clips = [word_clip(piece) for piece in np.split(pcm, boundaries)]
    if any(x is None for x in clips):
        return {}
    backwards = np.concatenate([np.pad(x, (960, 2400)) for x in reversed(clips)])
    if readback(model, backwards) != "".join(reversed(words)):
        return {}
    return dict(zip(words, clips))


def verified_answers(model, cache, updates):
    """只合并真正待写入的片段。更换等于前缀时，逐一复听它与全部既有数字的组合。"""
    if not updates:
        return False
    probe = NativeVoice()
    probe.clips = cache.clips | updates
    affected = probe.clips if "等于" in updates else updates
    for word in affected:
        if word in NUMBERS:
            value = NUMBERS.index(word)
            pcm = probe.lookup(f"{value}加0等于{value}。")
            if pcm is None or readback(model, pcm) != "等于" + word:
                return False
    return True


class PrefixReviewError(ValueError):
    """等于前缀未能通过复听，暂时不能核对其余数字。"""


async def prepare_group(ws, model, cache, group):
    """断点续装优先保留已验收的声音。若旧前缀与新零不兼容，整套复听通过才替换前缀。"""
    for separator, order in (("。", group), ("，", group), ("。", group[::-1]), ("、", group)):
        pcm = await synthesize(ws, separator.join(order) + "。")
        clips = split_group(model, order, pcm)
        updates = {word: clip for word, clip in clips.items() if word not in cache.clips}
        if not verified_answers(model, cache, updates):
            if "等于" not in clips or "等于" not in cache.clips:
                continue
            updates["等于"] = clips["等于"]
            if not verified_answers(model, cache, updates):
                continue
        # 前缀先行。两次原子替换之间即使中断，也不会留下新零和未经核验的旧前缀。
        if "等于" in updates:
            cache.save("等于", updates.pop("等于"))
        for word, clip in updates.items():
            cache.save(word, clip)
        return
    if "等于" in group:
        raise PrefixReviewError("整算前缀没有通过原声复听，请重试")
    for word in group:
        if word in cache.clips:
            continue
        for separator in ("，", "。"):
            pcm = await synthesize(ws, "等于" + separator + word + "。")
            clips = split_group(model, ("等于", word), pcm)
            if clips and verified_answers(model, cache, {word: clips[word]}):
                cache.save(word, clips[word])
                break


async def prepare_missing(ws, model, cache):
    """先逐句复听续播、查图和工作状态提示，再核对整套 0–99 数字，不使用测试题专用录音。"""
    for phrase in NOTICES:
        if phrase in cache.clips:
            continue
        expected = re.sub(r"[，。？、]", "", phrase)
        for _ in range(3):
            pcm = await synthesize(ws, phrase)
            if pcm is not None and len(pcm) >= 4800 and readback(model, pcm) == expected:
                cache.save(phrase, pcm)
                break
    groups = [("等于", "零")] + [NUMBERS[i:i+5] for i in range(1, 100, 5)]
    for group in groups:
        if all(word in cache.clips for word in group):
            continue
        await prepare_group(ws, model, cache, group)
        print(f"本地原声已校验 {len(cache.clips)}/{len(VOCABULARY)} 项", flush=True)


async def prepare(ws, model, cache):
    """首轮复听仍有缺项时，在同一会话和原有总时限内仅再尝试一次未完成的组。"""
    try:
        await prepare_missing(ws, model, cache)
    except PrefixReviewError:
        pass
    if not cache.ready:
        print(f"复听仍缺 {len(VOCABULARY) - len(cache.clips)} 项，自动补试一次", flush=True)
        await prepare_missing(ws, model, cache)


def count_probes():
    """穷举相邻两数、五数的升降序和五数慢读。通过实际播报入口拼接，不另制测试语料。"""
    for start in range(len(NUMBERS)):
        for step in (1, -1):
            for size, separator in ((2, "、"), (5, "、"), (5, "，")):
                values = tuple(range(start, start + size * step, step))
                if 0 <= values[-1] < len(NUMBERS):
                    yield values, separator


async def count_errors(model, cache, probes):
    """每次只复听一段，留出会话保活和超时取消的机会。只在内存中保存有差异的转写。"""
    errors = {}
    for values, separator in probes:
        pcm, _ = cache.count_audio(separator.join(map(str, values)) + "。")
        if pcm is None:
            raise ValueError("本地数列无法拼接，请检查原声缓存")
        heard = await asyncio.to_thread(readback, model, pcm)
        if heard != "".join(NUMBERS[i] for i in values):
            errors[values, separator] = heard
    return errors


def suspect_number(errors):
    """不同数列必须共同指向唯一数字，且该词外的字逐一正确。同一句变速不算第二份证据。"""
    if len({values for values, _ in errors}) < 2:
        return None
    candidates = set(range(len(NUMBERS)))
    for (values, _), heard in errors.items():
        words = [NUMBERS[i] for i in values]
        matching = set()
        for pos, value in enumerate(values):
            # “十”也可能出现在“十一”里，按整数边界切分，禁止前后文重叠匹配。
            left, right = "".join(words[:pos]), "".join(words[pos + 1:])
            if len(heard) >= len(left) + len(right) and heard.startswith(left) and heard.endswith(right):
                matching.add(value)
        candidates &= matching
    return next(iter(candidates)) if len(candidates) == 1 else None


async def review_numbers(model, cache, check):
    """只读复听全部数列。确需修复时，再复听所有相关数列，前后不一致就保留原声。"""
    probes = tuple(count_probes())
    errors = await count_errors(model, cache, probes)
    summary = f"本地数列交叉复听 {len(probes)} 条，差异 {len(errors)} 条"
    if not errors:
        print(summary)
        return None
    value = suspect_number(errors)
    if value is None:
        raise ValueError(summary + "，无法在不同数列中定位唯一数字，不替换原声")
    summary += f"，共同指向数字 {value}"
    if check:
        raise ValueError(summary + "，只检查不替换，可单独运行 --review-counts 复核")
    affected = [probe for probe in probes if value in probe[0]]
    if await count_errors(model, cache, affected) != errors:
        raise ValueError(summary + "，两轮复听结果不一致，不替换原声")
    print(summary + "，尝试仅重制该词", flush=True)
    return value, affected


async def replacement_clip(ws, model, cache, value, affected):
    """最多四组重制，仅取目标词。沿用正反序、原等于前缀核验，全部相关数列无差异才采纳。"""
    word = NUMBERS[value]
    start = min(max(value - 1, 0), len(NUMBERS) - 3)
    neighbours = NUMBERS[start:start + 3]
    pair = ("等于", word)
    for separator, group in (("。", pair), ("，", pair), ("。", neighbours), ("。", neighbours[::-1])):
        pcm = await synthesize(ws, separator.join(group) + "。")
        clips = split_group(model, group, pcm)
        if word not in clips or not verified_answers(model, cache, {word: clips[word]}):
            continue
        probe = NativeVoice()
        probe.clips = cache.clips | {word: clips[word]}
        if not await count_errors(model, probe, affected):
            return word, clips[word]
    raise ValueError(f"数字 {value} 的候选未通过复听，已保留原声")


def save_replacement(voice, cache, word, clip):
    """保存前重读相同模板，防止复听期间的其他安装使验证失效。只原子替换已通过的一词。"""
    current = NativeVoice.load(voice)
    if (current.folder != cache.folder or not current.ready
            or any(not np.array_equal(current.clips[w], cache.clips[w]) for w in VOCABULARY)):
        raise ValueError("复听期间本地原声缓存已变动，请重试")
    current.save(word, clip)
    saved = NativeVoice.load(voice)
    if not saved.ready or not np.array_equal(saved.clips[word], clip):
        raise ValueError("重制音片写入后未通过原声缓存校验，请重试")
    print(f"已重制数字 {NUMBERS.index(word)}，所有相关数列交叉复听通过")


async def install(reference, *, check=False, review_counts=False):
    """缺项才补装。显式复听按需复用或开启一次同模板会话，检查模式绝不启动服务。"""
    from src.omni.phone_short import ShortSpeech
    voice = protocol.load_reference(reference)
    cache = NativeVoice.load(voice)
    missing = not cache.ready
    if (missing and not check) or (review_counts and not missing):
        model = ShortSpeech()
        replacement = None
        async with AsyncExitStack() as stack:
            async def session():
                """仅补装缺项或稳定定位后开启服务，确保超时和退出都释放资源。"""
                await stack.enter_async_context(local_backend())
                return await stack.enter_async_context(native_session(voice))

            ws = await session() if missing else None
            async with asyncio.timeout(240):
                if missing:
                    await prepare(ws, model, cache)
                    cache = NativeVoice.load(voice)
                if review_counts and cache.ready:
                    target = await review_numbers(model, cache, check)
                    if target is not None:
                        if not missing:
                            ws = await session()
                        replacement = await replacement_clip(ws, model, cache, *target)
        if replacement is not None:
            save_replacement(voice, cache, *replacement)
    if not cache.ready:
        raise ValueError(f"本地原声仍缺 {len(VOCABULARY) - len(cache.clips)} 项，可重跑预制，仅补缺项")
    print("本地原声缓存完整，与参考音和仓库锁定版本匹配")


def configured_backend():
    """云端单独安装允许缺省本地设置。已填满的三个路径必须可用，缓存不能掩盖配置错误。"""
    from src.omni.backend_control import load_profile
    profile = load_profile()
    names = ("demo_dir", "engine_dir", "model_dir")
    if not all(str(profile[name] or "").strip() for name in names):
        return False
    demo, engine, models = (Path(profile[name]).expanduser() for name in names)
    lock = json.loads((ROOT / "backend.lock.json").read_text(encoding="utf-8"))
    cmake = engine / "build/CMakeCache.txt"
    required = [demo / "gateway.py", demo / "worker.py", engine / "build/bin/llama-omni-server", cmake]
    if not all(path.is_file() for path in required):
        raise ValueError("本地后端设置不完整，请检查 Demo、引擎及 build/CMakeCache.txt")
    if "LLAMA_OPENSSL:BOOL=OFF" not in cmake.read_text(encoding="utf-8").splitlines():
        raise ValueError("本地后端需要以 -DLLAMA_OPENSSL=OFF 构建")
    from src.omni.voice_conditioning import validate_models
    from new_computer_download.start_m0_backend import check_model_files
    validate_models(models / lock["voice_frontend"]["relative_dir"])
    # 此处只核对 GGUF 文件结构。完整权重校验由真正启动后端的 --verify-sha 执行。
    with redirect_stdout(None):
        check_model_files(models.resolve(), lock["model"]["files"], verify_sha=False)
    return True


def main():
    """仅显式运行时启动本地后端，云端安装不依赖此脚本。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, help="已授权参考音，默认使用桌面配置 OMNI_REF_AUDIO")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="仅检查本地缓存，不启动服务")
    mode.add_argument("--if-configured", action="store_true", help="未配置本地后端时跳过预制，供手机安装阶段使用")
    parser.add_argument("--review-counts", action="store_true",
                        help="离线交叉复听升降和慢速数列，必要时仅重制一个数字。叠加 --check 只复听")
    parser.add_argument("--dry-run", action="store_true", help="只说明安装过程")
    args = parser.parse_args()
    if args.dry_run:
        if args.review_counts:
            print("离线交叉复听本地原声数列，" + ("仅检查，不启动服务" if args.check else "仅在缺项或定位偏差时启动本地后端"))
            return
        print("使用已配置的锁定本地后端与手机短句模型，离线生成并复听固定语料，不连接设备或云端")
        return
    try:
        if args.if_configured and not configured_backend():
            print("尚未配置本地后端，跳过本地原声预制，云端语音可独立使用")
            return
        from src.utils.config import Config
        reference = args.reference if args.reference is not None else ROOT / Path(Config.load().omni_ref_audio)
        options = {"check": args.check}
        if args.review_counts:
            options["review_counts"] = True
        asyncio.run(install(reference, **options))
    except (OSError, ValueError, RuntimeError, WebSocketException) as error:
        parser.error(str(error) or "本地预制超时，请检查后端并重试")


if __name__ == "__main__":
    main()
