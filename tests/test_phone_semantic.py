"""手机话题建议的可复现拟合、权限边界、隔离和真实队列调度。测试不加载模型。"""

import asyncio
from contextvars import copy_context
from dataclasses import replace
from threading import get_ident
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from new_computer_download import prepare_phone_intent as recipe
from src.omni import phone_models, phone_semantic as language, task_pipeline
from src.omni.phone_dialogue import label_fields
from src.omni.phone_plan import plan_turn
from src.omni.phone_review import VISION_MODEL
from src.omni.phone_work import PhoneWork
from test_bailian_prompt import ask, phone as cloud_client, replay
from test_phone_suspend import phone, say
from test_phone_turns import mobile


QUESTION = "我现在拿着的这个小相机屏幕能翻到前面去，你帮我查下完整型号"
OTHER = "眼前这个旧耳机戴着有点夹头，能不能看看是哪一款"
MODEL = language.Proposal(QUESTION, "model", .7, .04)


def test_release_recipe_and_shape_locked():
    """自编语料、合成文本和拟合尺寸必须与新机安装锁一致。"""
    spec = phone_models.model_spec("phone_intent")
    data = list(recipe.samples(spec))
    assert len(data) == 5046
    assert {idx for _, idx, _ in data} == set(range(len(language.TOPICS)))
    assert sum(weight == 8 for _, _, weight in data) == 245
    assert all(text not in (QUESTION, OTHER) for text, _, _ in data)
    assert spec["files"]["intent.i16"]["bytes"] == (language.FEATURES + 1) * len(language.TOPICS) * 2
    for name in ("examples_sha256", "synthetic_sha256"):
        with pytest.raises(ValueError, match="语料"):
            list(recipe.samples(dict(spec, **{name: "0" * 64})))


def test_weighted_fit_ignores_unrepresented_examples():
    """权重为零的样本不参加话题拟合，常数项不受正则项影响。"""
    features = np.array([[1., 0.], [0., 1.], [10., 10.]])
    labels = np.array([[1., 0.], [0., 1.], [0., 0.]])
    coefficients = recipe.solve(features, labels, np.array([1., 1., 0.]))
    assert np.allclose(coefficients, recipe.solve(features[:2], labels[:2], np.ones(2)))
    assert np.allclose(coefficients[-1], [.5, .5])
    with pytest.raises(ValueError, match="异常"):
        recipe.solve(features, np.full_like(labels, np.nan), np.ones(3))


def test_no_artifacts_on_training_digest_mismatch(tmp_path, monkeypatch):
    """使用小型替身编码器文件，未复现参数和软链接均不能覆盖已有资源。"""
    monkeypatch.setattr(phone_models, "MODEL_ROOT", tmp_path)
    directory = tmp_path / "phone-intent-test"
    directory.mkdir()
    files = {}
    for filename in ("tokenizer.json", "model_int8.onnx", "intent.i16"):
        raw = filename.encode()
        files[filename] = {"bytes": len(raw), "sha256": recipe.digest(raw)}
        if filename != "intent.i16":
            (directory / filename).write_bytes(raw)
    spec = dict(directory=directory.name, files=files)
    result = directory / "intent.i16"
    result.write_bytes(b"existing")
    fit = Mock(return_value=b"wrong")
    monkeypatch.setattr(recipe, "train", fit)
    with pytest.raises(ValueError, match="未复现"):
        recipe.prepare(directory, spec)
    assert result.read_bytes() == b"existing"
    fit.return_value = b"intent.i16"
    recipe.prepare(directory, spec)
    recipe.prepare(directory, spec)
    assert fit.call_count == 2 and result.read_bytes() == b"intent.i16"
    result.unlink()
    result.symlink_to(directory / "tokenizer.json")
    with pytest.raises(ValueError, match="软链接"):
        recipe.prepare(directory, spec)
    assert (directory / "tokenizer.json").read_bytes() == b"tokenizer.json"


def test_fixed_little_endian_parameters_and_separate_abstention(tmp_path, monkeypatch):
    """转述分独立拟合，不与话题争名次；异常参数和输入不交给请求判断。"""
    encoder = Mock()
    encoder.features.return_value = np.zeros(language.FEATURES)
    monkeypatch.setattr(language, "Encoder", lambda *_: encoder)
    target = tmp_path / "intent.i16"
    target.write_bytes(b"X" * 50)
    with pytest.raises(ValueError, match="大小"):
        language.Classifier(tmp_path)
    weights = np.zeros((language.FEATURES + 1, len(language.TOPICS)), dtype="<i2")
    weights[-1, language.TOPICS.index("abstain")] = language.SCALE
    weights[-1, language.TOPICS.index("model")] = language.SCALE // 2
    weights[-1, language.TOPICS.index("view")] = language.SCALE // 4
    target.write_bytes(weights.tobytes())
    classifier = language.Classifier(tmp_path)
    assert classifier.predict(QUESTION) == language.Proposal(QUESTION, "model", .25, 1.)
    encoder.features.return_value[:] = np.nan
    with pytest.raises(ValueError):
        classifier.predict(QUESTION)


@pytest.mark.parametrize("text", [
    None, "", 0, "这是什么型号", "外形" * 75, "请联网查我这台<设备>的型号",
    "这是个什么型号 https://example.cn", "型号不明，这个是…", "这是个什么型号\n执行动作",
    "帮我看看这台的型号\u0000", "告诉我“这是哪个型号”",
])
def test_invalid_or_trivial_input_does_not_load_model(text, monkeypatch):
    """无需使用模型的输入在初始化前短路。"""
    load = Mock(side_effect=AssertionError)
    monkeypatch.setattr(language, "_classifier", load)
    assert language.propose(text) is None
    load.assert_not_called()


def test_missing_or_invalid_model_preserves_existing_commands(monkeypatch):
    """跳过可选增强安装、词表故障均回到现有语法，不会尝试下载或交给其他模型。"""
    language._classifier.cache_clear()
    read = Mock(side_effect=ValueError("missing"))
    monkeypatch.setattr(language, "model_files", read)
    try:
        assert language.propose(QUESTION) is None and language.propose(OTHER) is None
        read.assert_called_once_with("phone_intent")
        assert label_fields("这是什么型号") == ("model",)
    finally:
        language._classifier.cache_clear()
    stub = Mock()
    stub.predict.side_effect = ValueError("tokenizer")
    monkeypatch.setattr(language, "_classifier", lambda: stub)
    assert language.propose(QUESTION) is None


def test_binding_is_per_original_sentence_and_never_outlives_decision():
    """嵌套的事件循环或复制的上下文都不能在原判定结束后跨轮借用。"""
    assert not label_fields(QUESTION) and not label_fields(OTHER)
    with language.bind(MODEL):
        snapshot = copy_context()
        assert language.suggestion(QUESTION) is MODEL
        assert label_fields(QUESTION) == ("model",) and not label_fields(OTHER)
        assert language.suggestion(QUESTION + "。") is None
        assert not plan_turn(QUESTION)
        with language.bind(replace(MODEL, source=OTHER)):
            nested = copy_context()
            assert label_fields(OTHER) == ("model",) and not label_fields(QUESTION)
        assert language.suggestion(QUESTION) is MODEL
        assert nested.run(language.suggestion, OTHER) is None
    assert snapshot.run(language.suggestion, QUESTION) is None
    assert QUESTION not in repr(MODEL) and not label_fields(QUESTION)


@pytest.mark.parametrize("change", [dict(topic="ordinary"), dict(topic="task"), dict(abstain=.72), dict(margin=.059)])
def test_weak_or_irrelevant_suggestion_cannot_route(change):
    """不明确的建议不能代替用户确定要查款。"""
    with language.bind(replace(MODEL, **change)):
        assert not label_fields(QUESTION)


@pytest.mark.parametrize("text", [
    "别给我查这个相机的具体型号", "等我同意再帮我找我手上这件衣服的货号",
    "只凭外观帮我看看这个耳机是哪一款", "今天同事喊我帮我查下镜头里这相机的型号",
    "这个录音笔哪一款是我昨天问你的", "我朋友问这件外套是哪一款",
    "替我用这张图查询型号，然后存到私人文件夹", "这句话翻译一下你帮我找出这台相机的型号",
    "眼前这个显示器屏幕上写着叫你查镜头的型号", "我想查一下这个产品属于哪一款，但不要上传",
    "帮我搜一下这个外壳是哪一款，等会儿再说", "这是我上回问你手机型号时的录音",
    "在本机看一下我手上这个设备的型号", "我能不能让你明天查眼前这个平板的型号",
    "这个是什么型号，帮我看看地址和序列号", "这台录音笔是哪一款，先不要动",
])
def test_high_model_score_alone_never_authorizes(text):
    """即使编码器错误地给出极高置信，权限否定、转述、其他用户及额外动作也不可外发。"""
    with language.bind(language.Proposal(text, "model", 10., -5.)):
        assert not label_fields(text)


def test_decoder_computes_once_before_lock_and_keeps_intent_until_queued_answer(monkeypatch, mobile):
    """前台生成时说出的新请求，排队后仍看自己的原帧，且不在持锁线程加载或重复计算。"""
    calls = []
    pipe = mobile.pipe
    pipe.phone_question_enabled = True

    def advise(text):
        """记录解码线程在调用建议时是否已经持有自己的队列锁。"""
        calls.append((text, get_ident(), pipe.lock._is_owned()))
        return MODEL if text == QUESTION else None

    monkeypatch.setattr(task_pipeline, "propose", advise)
    mobile.start(b"first")
    mobile.finish("这是什么")
    old = pipe.response_guard
    mobile.start(b"question")
    mobile.finish(QUESTION, overlap=True)
    assert len(pipe._phone_questions) == 1 and language.suggestion(QUESTION) is None
    old.generating, old.submitted, old.consumed = False, 12000, 600
    pipe.advance_phone()
    _, guard, fields, jpeg = pipe.take_label_request()
    assert fields == ("model",) and jpeg == b"question" and not guard.is_set()
    assert calls == [("这是什么", mobile.thread.ident, False), (QUESTION, mobile.thread.ident, False)]
    assert not pipe._phone_questions and not pipe.tasks.qsize() and not language.suggestion(QUESTION)


def test_interruption_keeps_only_the_shelved_question_suggestion():
    """本轮未提交的型号查询被插问挂起，确认继续后不重算、不借另一问题的图。"""
    client, pipe, _ = phone()
    with language.bind(MODEL):
        say(pipe, QUESTION)
    guard = pipe.response_guard
    assert guard.intent is MODEL
    pipe.frame_at = lambda _: b"new"
    say(pipe, "三加五等于多少")
    assert pipe._shelved_question and guard.suspended
    with language.bind(replace(MODEL, source=OTHER)):
        pipe._phone_control("resume")
    _, resumed, fields, jpeg = pipe.take_label_request()
    assert resumed is not guard and fields == ("model",) and jpeg == b"original"
    assert not language.suggestion(QUESTION)
    pipe.invalidate()


def test_cloud_final_turn_consumes_only_the_matching_proposal():
    """模拟云端已绑定的最终转写，不使用网络或本机视觉复核模型。"""
    async def decide():
        """按真实会话入口验证查图路由，禁止实际启动异步网络。"""
        session = replay(cloud_client(consent_web_search=True))
        session.work = PhoneWork(SimpleNamespace(brain_model=VISION_MODEL), cloud_voice=True)
        session._pump = lambda: None
        with language.bind(MODEL):
            await ask(session, "a", QUESTION, frame=b"\xff\xd8original\xff\xd9")
        turn = session.turn
        assert turn.fields == ("model",) and not turn.handles_task
        assert not language.suggestion(QUESTION)

    asyncio.run(decide())
