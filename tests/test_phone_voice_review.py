"""离线数列复听。只用临时目录和可解码的矩形波，不打开参考音、模型、网络或设备。"""

import asyncio
from collections import Counter
from contextlib import asynccontextmanager
import re
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from new_computer_download import prepare_phone_voice as installer
from src.omni import phone_short
from src.omni.phone_native import NativeVoice, NUMBERS, VOCABULARY


def tone(index, *, fresh=False):
    """用脉冲宽度标记数字，高度区分原声和重制片。两种都满足安装器的幅度、时长检查。"""
    return np.full(4800 + index * 120, .4 if fresh else .06, dtype="<f4")


@pytest.fixture
def bench(tmp_path, monkeypatch):
    """让正式缓存和切词流程在沙盒中运行，仅替换服务、参考输入与识别器。"""
    reference = tone(20)
    load = NativeVoice.load
    cache = load(reference, tmp_path)
    for i, word in enumerate(VOCABULARY):
        cache.save(word, tone(i))
    bench = SimpleNamespace(cache=cache, problems={}, regressions={}, checked=Counter(), retried=Counter(),
                            sessions=[], models=[], prompts=[], groups=[], prefixes=[], reject="")

    def model():
        """记录显式复听加载次数，普通缓存命中不应到达这里。"""
        bench.models.append(True)
        return bench

    @asynccontextmanager
    async def backend():
        """检查超时、异常和正常结束时都已退出服务。"""
        bench.sessions.append("start")
        try:
            yield
        finally:
            bench.sessions.append("stop")

    @asynccontextmanager
    async def session(voice):
        """会话必须使用本次安装读取的完全相同的参考音。"""
        assert voice is reference and bench.sessions == ["start"]
        yield bench

    async def synthesize(ws, text):
        """按请求合成有明确静音边界的整组，交给正式路径切分并反向重拼。"""
        assert ws is bench
        bench.prompts.append(text)
        ids = [VOCABULARY.index(w) for w in re.split("[。，]", text[:-1])]
        return np.concatenate([np.pad(tone(i, fresh=True), (960, 2400)) for i in ids])

    def readback(recognizer, pcm):
        """从真实拼接结果解出整组、等于前缀和每条数列，模拟稳定偏差或仅候选引入的回退。"""
        assert recognizer is bench
        runs = np.flatnonzero(np.diff(np.r_[False, pcm != 0, False])).reshape(-1, 2)
        values = tuple(round((b - a - 4800) / 120) for a, b in runs)
        expected = "".join(VOCABULARY[i] for i in values)
        new = [pcm[a:b].max() > .2 for a, b in runs]
        if all(new):
            bench.groups.append(values)
            order = "forward" if bench.reject == "forward" or len(bench.groups) % 2 else "reverse"
            return "" if bench.reject == order else expected
        if 100 in values:
            assert new == [False, True]
            bench.prefixes.append(values)
            return "" if bench.reject == "prefix" else expected
        key = values, "，" if runs[1, 0] - runs[0, 1] > 6000 else "、"
        if any(new):
            assert sum(new) == 1
            bench.retried[key] += 1
            return bench.regressions.get(key, expected)
        bench.checked[key] += 1
        if bench.reject == "unstable" and bench.checked[key] > 1:
            return expected
        return bench.problems.get(key, expected)

    monkeypatch.setattr(installer.protocol, "load_reference", lambda _: reference)
    monkeypatch.setattr(NativeVoice, "load", lambda voice: load(voice, tmp_path))
    monkeypatch.setattr(phone_short, "ShortSpeech", model)
    monkeypatch.setattr(installer, "local_backend", backend)
    monkeypatch.setattr(installer, "native_session", session)
    monkeypatch.setattr(installer, "synthesize", synthesize)
    monkeypatch.setattr(installer, "readback", readback)
    return bench


def simulate_fault(bench, value):
    """只污染一个词的两条升降序列。其他包含该数字的数列仍是必须保持正确的对照组。"""
    forward = (value, value + 1) if value < 99 else (98, 99)
    for values in (forward, forward[::-1]):
        bench.problems[values, "、"] = "".join("错" if i == value else NUMBERS[i] for i in values)


def snapshot(bench):
    """比较每个文件的内容和修改时间，检查只读路径或修一个词时没有重写其他文件。"""
    return {path.name: (path.stat().st_mtime_ns, path.read_bytes()) for path in bench.cache.folder.iterdir()}


def test_explicit_review_only_and_check_mode(bench, monkeypatch, capsys):
    """缓存命中默认不加载模型。只读模式发现不同数列同时错读也不能开服务或写缓存。"""
    before = snapshot(bench)
    args = ["prepare_phone_voice.py", "--reference", "synthetic.wav"]
    monkeypatch.setattr(sys, "argv", args)
    installer.main()
    assert not bench.models
    args.append("--review-counts")
    installer.main()
    assert "582" in capsys.readouterr().out and not bench.sessions
    probes = set(installer.count_probes())
    assert len(probes) == 582 and bench.checked == Counter(probes)
    assert Counter((len(values), gap) for values, gap in probes) == {(2, "、"): 198, (5, "、"): 192, (5, "，"): 192}
    simulate_fault(bench, 45)
    args.append("--check")
    with pytest.raises(SystemExit) as caught:
        installer.main()
    assert caught.value.code == 2 and "45" in capsys.readouterr().err
    assert not bench.sessions and snapshot(bench) == before


def test_incomplete_readonly_cache(bench):
    """检查不完整的缓存时不启动服务，连复听模型也无须打开。"""
    (bench.cache.folder / "0.pcm").unlink()
    with pytest.raises(ValueError, match="仍缺 1"):
        asyncio.run(installer.install(None, check=True, review_counts=True))
    assert not bench.sessions and not bench.models


@pytest.mark.parametrize("case", ["single", "speed", "multiple", "unstable", "silence"])
def test_unreliable_evidence_never_opens_service(bench, case):
    """孤立偏差、同一句两种语速、多个错词、漂移与空转写都不足以替换原声。"""
    before = snapshot(bench)
    values = tuple(range(9, 14))
    bench.problems[values, "、"] = "九错十一十二十三"
    if case == "speed":
        bench.problems[values, "，"] = "九错十一十二十三"
    if case == "multiple":
        simulate_fault(bench, 20)
    if case == "unstable":
        simulate_fault(bench, 10)
        bench.reject = case
    if case == "silence":
        bench.problems[(10, 9), "、"] = ""
    with pytest.raises(ValueError, match="不替换"):
        asyncio.run(installer.install(None, review_counts=True))
    assert not bench.sessions and snapshot(bench) == before


def test_ambiguous_boundary_and_overlapping_matches():
    """词界插字可能归属两边。漏掉共享字也不能同时把这个字当作前文和后文。"""
    assert installer.suspect_number({((11, 10), "、"): "十一错十", ((10, 11), "、"): "十错十一"}) is None
    assert installer.suspect_number({((10, 11, 12, 13, 14), "、"): "十二十三十四",
                                     ((11, 10), "、"): "错十"}) is None


@pytest.mark.parametrize("value", [0, 10, 99])
def test_only_verified_word_changes(bench, value):
    """包括首尾边界以及上下文重复的十字，只有通过全部正反序、前缀和数列的一个词可写入。"""
    before = snapshot(bench)
    simulate_fault(bench, value)
    asyncio.run(installer.install(None, review_counts=True))
    after = snapshot(bench)
    assert [name for name in before if after[name] != before[name]] == [f"{value}.pcm"]
    assert bench.sessions == ["start", "stop"] and len(bench.models) == 1
    assert bench.groups == [(100, value), (value, 100)] and bench.prefixes == [(100, value)]
    affected = {key for key in installer.count_probes() if value in key[0]}
    assert bench.retried == Counter(affected)
    assert bench.checked == Counter(installer.count_probes()) + Counter(affected)


@pytest.mark.parametrize("reject", ["forward", "reverse", "prefix", "regression"])
def test_failed_candidate_never_replaces_existing_word(bench, reject):
    """四个候选都有缺陷时保留全部原声，即使所有原错句已修复而只有一条新错也不落盘。"""
    simulate_fault(bench, 0)
    bench.reject = reject
    bench.regressions[(4, 3, 2, 1, 0), "，"] = "四三二一漏"
    before = snapshot(bench)
    with pytest.raises(ValueError, match="保留原声"):
        asyncio.run(installer.install(None, review_counts=True))
    assert bench.prompts == ["等于。零。", "等于，零。", "零。一。二。", "二。一。零。"]
    assert bool(bench.retried) == (reject == "regression")
    assert bench.sessions == ["start", "stop"] and snapshot(bench) == before


def test_review_reuses_missing_clip_session_and_last_candidate(bench, monkeypatch):
    """补装后复用同一会话，前几组都失败仍可选取右边界合法的最后一组，仅保存目标词。"""
    simulate_fault(bench, 99)
    missing = bench.cache.folder / "1.pcm"
    missing.unlink()
    before = snapshot(bench)
    synthesize = installer.synthesize

    async def fill(ws, model, cache):
        """缺项分支只补回一个预制词，交给正式加载器读取新缓存。"""
        assert ws is model is bench and "一" not in cache.clips
        cache.save("一", tone(1))

    async def fourth(ws, text):
        """前三组模拟无法切词，最后一组才有合法波形。"""
        pcm = await synthesize(ws, text)
        return pcm if len(bench.prompts) == 4 else None

    monkeypatch.setattr(installer, "prepare", fill)
    monkeypatch.setattr(installer, "synthesize", fourth)
    asyncio.run(installer.install(None, review_counts=True))
    after = snapshot(bench)
    assert bench.sessions == ["start", "stop"] and len(bench.models) == 1
    assert bench.groups == [(99, 98, 97), (97, 98, 99)] and bench.prefixes == [(100, 99)]
    assert set(after) - set(before) == {"1.pcm"}
    assert [name for name in before if after[name] != before[name]] == ["99.pcm"]


def test_cancel_during_candidate_review(bench, monkeypatch):
    """候选通过前缀核验后中止整轮，释放会话并保留磁盘上的其他所有片段。"""
    simulate_fault(bench, 42)
    before = snapshot(bench)
    count_errors = installer.count_errors

    async def cancel(model, cache, probes):
        """只在新音片即将复听时触发外部取消。"""
        if bench.prefixes:
            asyncio.current_task().cancel()
            await asyncio.sleep(0)
        return await count_errors(model, cache, probes)

    monkeypatch.setattr(installer, "count_errors", cancel)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(installer.install(None, review_counts=True))
    assert bench.prefixes == [(100, 42)]
    assert bench.sessions == ["start", "stop"] and snapshot(bench) == before


def test_review_timeout_is_bounded(bench, monkeypatch):
    """整轮复听和候选共用一次时限。超时中止不启动服务，也不写入缓存。"""
    before = snapshot(bench)
    timeout = asyncio.timeout
    deadlines = []

    def expire(seconds):
        """下一次调度时触发真正的取消，避免测试等待。"""
        deadlines.append(seconds)
        return timeout(0)

    monkeypatch.setattr(asyncio, "timeout", expire)
    with pytest.raises(TimeoutError):
        asyncio.run(installer.install(None, review_counts=True))
    assert deadlines == [240] and not bench.sessions and snapshot(bench) == before


def test_cache_changed_during_review(bench):
    """候选通过后如其他安装改动了相邻词，禁止按已失效的上下文写入。"""
    other = NativeVoice(bench.cache.folder)
    other.save("十一", tone(11, fresh=True))
    before = snapshot(bench)
    with pytest.raises(ValueError, match="变动"):
        installer.save_replacement(tone(20), bench.cache, "十", tone(10, fresh=True))
    assert snapshot(bench) == before
