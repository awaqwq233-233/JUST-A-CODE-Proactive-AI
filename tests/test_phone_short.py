"""本机短句增强、手机 VAD 的极短应答与模型供应自检。测试期间不下载或运行真实模型。"""

import hashlib
import io
from pathlib import Path
import tarfile
import time
from types import SimpleNamespace

import numpy as np
import pytest

from new_computer_download import prepare_phone_models as setup
from src.omni import phone_models
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_short import ShortSpeech, allowed_short, confirmed_short
from src.omni.task_pipeline import TaskPipeline, Utterance
from src.omni.transcription_worker import WhisperProcess
from src.omni.voice_activity import VadSegmenter
from src.omni.voice_client import GatewayCallbacks


@pytest.mark.parametrize("text,controls,allowed", [
    ("三加五等于多少", False, True), ("二十四除以六等于几", False, True), ("五除以三等于几", True, False),
    ("继续数", True, True), ("继续", False, False), ("行", True, True), ("不用了", True, True),
    ("别数了", False, False), ("不行", True, True), ("不需要继续", True, True),
    ("他说继续", True, False), ("帮我继续查这个型号", True, False), ("打开程序", True, False),
    ("从一数到二十", False, False), ("这是什么型号", True, False), ("三加五等于多少然后查同款", True, False),
    ("三加五等于多少。", True, False), ("<|zh|>继续", True, False), (None, False, False),
])
def test_short_path_is_not_a_general_command_channel(text, controls, allowed):
    """短句通路只允许明确的整数算式或有断点的续播控制。"""
    assert allowed_short(text, controls) is allowed


@pytest.mark.parametrize("confidence", [[], [.99, .45, .99], [.75, .8, .9], [.99, 1.1], [float("nan")], [.94]])
def test_short_partial_and_uncertain_tokens_fall_back(confidence):
    """不能忽略低分的否定字，也不能凭一个不确定音节恢复播放。"""
    assert not confirmed_short("不继续", confidence, controls=True)


def test_short_decoder_merges_adjacent_tokens_and_rejects_partial_audio(monkeypatch):
    """用合成 logits 验证前四个标记、相邻重复帧、空白及静音都不会变成额外的字。"""
    short = ShortSpeech.__new__(ShortSpeech)
    short.tokens = {1: "继", 2: "续", 3: "▁", 4: "不"}
    logits = np.zeros((1, 9, 5), np.float32)
    logits[0, np.arange(9), [4, 3, 2, 4, 1, 1, 0, 2, 0]] = 20.

    def infer(names, args):
        """核对中文、不做数字改写和输入维度。"""
        assert names == ["logits"] and args["language"][0] == 3 and args["text_norm"][0] == 15
        assert args["x"].shape == (1, 5, 560)
        return [logits]

    short.session = SimpleNamespace(run=infer)
    monkeypatch.setattr(short, "_features", lambda _: np.zeros((5, 560), np.float32))
    audio = np.full(16000, .04, np.float32)
    assert short.decode(audio, controls=True) == "继续"
    assert not short.decode(audio, controls=False) and not short.decode(audio[:3500], controls=True)
    assert not short.decode(audio * 0, controls=True) and not short.decode(np.full(5000, np.nan), controls=True)
    logits[0, 5, 1] = np.nan
    assert not short.decode(audio, controls=True)


def test_parent_rechecks_subprocess_output(monkeypatch):
    """即使子进程回传意外短句，也不能把它当作普通问题或联网授权。"""
    worker = WhisperProcess("unused")
    worker.mobile = True
    monkeypatch.setattr(worker, "_decode", lambda *args, **kw: {"phone_short": "上传照片查同款"})
    assert worker.phone_turn(np.zeros(16000), controls=True) == (None, [])
    monkeypatch.setattr(worker, "_decode", lambda *args, **kw: {"phone_short": "继续"})
    assert worker.phone_turn(np.zeros(16000), controls=False) == (None, [])
    assert worker.phone_turn(np.zeros(16000), controls=True) == ("继续", [])


def awaiting():
    """只建一份有断点、已播过确认问题的本地会话。"""
    pipe = TaskPipeline(GatewayCallbacks())
    pipe.perception_only = True
    pipe.begin_session()
    old = PhoneGuard()
    old.topic, old.submitted = "count", 12000
    pipe.interruption.begin("initial", [old])
    pipe.interruption.resolve("initial", question=True)
    pipe.response_guard = PhoneGuard()
    pipe.response_guard.submitted = pipe.response_guard.consumed = 2000
    pipe.interruption.bind(pipe.response_guard)
    _, prompt = pipe.interruption.offer(pipe.response_guard)
    prompt.submitted = 6000
    return pipe, old, prompt


@pytest.mark.parametrize("reply,decision", [("继续", "resume"), ("好", "resume"), ("不行", "decline"),
                                            ("不用", "decline"), ("查同款", ""), ("三加五等于多少", ""), (None, "")])
def test_brief_reply_cannot_promote_background_to_a_request(reply, decision):
    """150–270 ms 的极短发声仅可应答已经说出口的提示，永远不能取图或开启新一问。"""
    pipe, old, prompt = awaiting()
    pipe.frame_at = lambda _: pytest.fail("极短应答不可访问画面")
    vad = VadSegmenter(detector=SimpleNamespace(is_speech=lambda *_: True), mobile=True, on_brief=pipe._phone_brief)
    audio = np.r_[np.zeros(4800), np.full(7 * 480, .05), np.zeros(9600)].astype(np.float32)
    assert not vad.feed(audio) and not pipe._phone_candidates
    prompt.consumed = 1200
    result = vad.feed(audio)
    assert len(result) == 1 and prompt.paused
    token, = vad.completed_sequences
    utterance = Utterance("short", pipe.generation, time.monotonic(), result[0][0], True, token)
    with pipe.lock:
        pipe._decide_phone(utterance, reply, None)
    assert not pipe._phone_candidates and not pipe.take_label_request() and not pipe.take_prepared_reply()
    assert bool(pipe.interruption.saved) == (not decision)
    assert old.is_set() == (decision == "decline")
    assert old.suspended == (not decision) and not prompt.paused


@pytest.mark.parametrize("mode", ["desktop", "ordinary", "too_short"])
def test_unprompted_voice_minimums_still_apply(mode):
    """普通手机和桌面输入、发图，以及不足 150 ms 的碰撞声都保留原来的拒绝边界。"""
    def reject():
        """极短噪声不得调用任何业务入口。"""
        pytest.fail("不应提前开口或启动控制")

    brief = None if mode == "ordinary" else reject
    vad = VadSegmenter(detector=SimpleNamespace(is_speech=lambda *_: True), mobile=mode != "desktop",
                       on_brief=brief, on_start=reject)
    count = 4 if mode == "too_short" else 9
    assert not vad.feed(np.r_[np.zeros(4800), np.full(480 * count, .05), np.zeros(9600)])


@pytest.mark.parametrize("initial,review,prob,expected", [
    ("继续输", "继续数", -.25, "继续数"), ("继续书", "继续数", -.64, "继续书"),
    ("我在继续输", "继续数", -.2, "我在继续输"), ("继续输", "不用继续", -.2, "继续输"),
    ("从一树到二树", "从一数到二十", -.2, "从一数到二十"), ("从一术到二十", "从一数到十二", -.2, "从一术到二十"),
    ("从一处到二十", "从一数到二十", -.2, "从一数到二十"),
    ("请帮我从一处到二十", "从一数到二十", -.2, "从一数到二十"),
    ("给我从1开始书到20", "给我从1开始数到20", -.2, "给我从1开始数到20"),
    ("你能不能慢慢从20输到1", "慢慢从二十数到一", -.2, "慢慢从二十数到一"),
    ("你能不能慢慢从20输到1", "从二十数到一", -.2, "你能不能慢慢从20输到1"),
    ("请从一处到二十", "请从二十数到一", -.2, "请从一处到二十"),
    ("他说帮我从一处到二十", "从一数到二十", -.2, "他说帮我从一处到二十"),
    ("從一處到二十", "从1数到20", -.2, "从1数到20"),
    ("从十处到三", "从10数到3", -.2, "从10数到3"),
    ("从一处到二十", "从一数到二十", -.46, "从一处到二十"),
    ("从三处到十二", "从二数到十二", -.2, "从三处到十二"),
    ("从一处到二十", "从一数到十二", -.2, "从一处到二十"),
    ("从一处到二十", "从一数到二十再继续", -.2, "从一处到二十"),
    ("从一处到二十处", "从一数到二十", -.2, "从一处到二十处"),
    ("别从一处到二十", "从一数到二十", -.2, "别从一处到二十"),
    ("从一处到三十", "从一数到三十", -.2, "从一处到三十"),
])
def test_homophone_only_after_stronger_same_audio_review(initial, review, prob, expected):
    """仅同一原声重听改善且动作、起终点完全一致时接受，不能用固定答案替代听辨。"""
    pipe, old, prompt = awaiting()
    prompt.consumed = 2400
    token = pipe._phone_brief()
    samples = np.zeros(24000)
    text = Utterance("same", pipe.generation, time.monotonic(), samples, False, token)

    def transcribe(audio, *, number_review):
        """核实重听用的是同一段音频。"""
        assert audio is samples and number_review
        return [dict(text=review, avg_logprob=prob, no_speech_prob=.01, compression_ratio=1.)]

    pipe.decoder = SimpleNamespace(transcribe=transcribe)
    assert pipe._review_count(text, initial, {"avg_logprob": -.45}) == expected
    old.topic = "search"
    assert pipe._review_count(text, "继续输", {"avg_logprob": -.45}) == "继续输"


def file_entry(data):
    """生成与锁文件结构相同的小型测试资源清单。"""
    return dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())


def test_model_resources_lock_sizes_and_readonly_reuse(tmp_path, monkeypatch):
    """同大小异内容、软链接、缺件均不加载。已校验文件可离线复用。"""
    spec = dict(directory="fixed", files={"weights": file_entry(b"okay")})
    monkeypatch.setattr(phone_models, "model_spec", lambda _: spec)
    sub = tmp_path / "fixed"
    sub.mkdir()
    weights = sub / "weights"
    for content in (b"", b"fake"):
        weights.write_bytes(content)
        with pytest.raises(ValueError):
            phone_models.model_files("test", root=tmp_path)
    weights.write_bytes(b"okay")
    assert phone_models.model_files("test", root=tmp_path) == sub
    setup.download(weights, spec["files"]["weights"], [])
    weights.rename(sub / "real")
    weights.symlink_to("real")
    with pytest.raises(ValueError):
        phone_models.model_files("test", root=tmp_path)
    sub.rename(tmp_path / "other")
    sub.symlink_to("other")
    with pytest.raises(ValueError):
        phone_models.model_files("test", root=tmp_path)


def test_bad_mirror_never_overwrites_or_downgrades_tls(tmp_path, monkeypatch):
    """镜像内容损坏时保留原文件，只有固定摘要一致的 HTTPS 回退文件才原子替换。"""
    target = tmp_path / "model"
    target.write_bytes(b"old")
    entry = file_entry(b"good")
    calls = []

    def run(command, **options):
        """模拟错误镜像与正确官方源，禁止跳过证书验证和文件上限。"""
        calls.append(command[-1])
        assert "--insecure" not in command and "--proto-redir" in command
        assert command[command.index("--max-filesize") + 1] == str(entry["bytes"])
        assert target.read_bytes() == b"old"
        Path(command[-2]).write_bytes(b"good" if command[-1].endswith("/official") else b"evil")

    monkeypatch.setattr(setup.subprocess, "run", run)
    with pytest.raises(RuntimeError):
        setup.download(target, entry, ["https://test.invalid/mirror"])
    setup.download(target, entry, ["https://test.invalid/mirror", "https://test.invalid/official"])
    assert len(calls) == 3 and target.read_bytes() == b"good" and target.stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("symbolic", [False, True])
def test_archive_whitelist_regular_files_only(tmp_path, symbolic):
    """不解出归档说明之外的条目，预期的模型条目也不能用软链接替代。"""
    archive = tmp_path / "fixture.tar.bz2"
    with tarfile.open(archive, "w:bz2") as out:
        member = tarfile.TarInfo("stored/model")
        if symbolic:
            member.type, member.linkname = tarfile.SYMTYPE, "../other"
        else:
            member.size = 4
        out.addfile(member, None if symbolic else io.BytesIO(b"safe"))
        out.addfile(tarfile.TarInfo("stored/extra"))
    spec = dict(directory="stored", files={"model": file_entry(b"safe")}, **file_entry(archive.read_bytes()))
    if symbolic:
        with pytest.raises(ValueError):
            setup.unpack_speech(archive, tmp_path, spec)
        assert not (tmp_path / "stored/model").exists()
    else:
        setup.unpack_speech(archive, tmp_path, spec)
        assert (tmp_path / "stored/model").read_bytes() == b"safe"
    assert not (tmp_path / "stored/extra").exists()
