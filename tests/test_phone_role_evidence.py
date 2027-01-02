"""本机整句模型与词元角色交叉核对。使用自编口语和内存特征，不加载摄像头、真实媒体或互联网。"""

import re
from unittest.mock import Mock

import numpy as np
import pytest

from new_computer_download import prepare_phone_intent as recipe
from src.omni import phone_models, phone_roles as roles, phone_semantic as semantic
from src.omni.dialogue import visual_key
from src.omni.phone_dialogue import directed_turn, label_fields, visual_turn
from src.omni.phone_plan import plan_turn
from test_phone_refocus import _cloud
from test_phone_scene_language import dispatch


def test_frozen_segments_are_synthetic_complete_and_reproducible():
    """脚本必须核对片段顺序和标签。换了语料，现有发布参数不能沿用。"""
    entry = phone_models.model_spec("phone_intent")["roles"]
    assert entry["bytes"] == (semantic.WIDTH + 1) * len(roles.ROLES) * 2
    examples = recipe.role_samples(entry)
    assert len(examples) == 37500
    assert len({"".join(value for _, value in row) for row in examples}) == len(examples)
    assert {tag for row in examples for tag, _ in row} == set(roles.ROLES)
    with pytest.raises(ValueError, match="语料"):
        recipe.role_samples(dict(entry, synthetic_sha256="0" * 64))


def test_second_output_is_optional_and_must_match_digest(tmp_path, monkeypatch):
    """训练任一结果不符时两个旧文件都保留，升级已有安装只补缺失且可复现的结果。"""
    monkeypatch.setattr(phone_models, "MODEL_ROOT", tmp_path)
    directory = tmp_path / "intent"
    directory.mkdir()
    inputs = {}
    for name in ("model_int8.onnx", "tokenizer.json", "intent.i16"):
        raw = name.encode()
        inputs[name] = {"bytes": len(raw), "sha256": recipe.digest(raw)}
        (directory / name).write_bytes(raw)
    size = (semantic.WIDTH + 1) * len(roles.ROLES) * 2
    payload = bytes(size)
    entry = {"bytes": size, "sha256": recipe.digest(payload)}
    spec = dict(directory=directory.name, files=inputs, roles=entry)
    monkeypatch.setattr(roles, "model_spec", lambda _: spec)
    fit = Mock(return_value=payload)
    main = Mock(return_value=b"intent.i16")
    monkeypatch.setattr(recipe, "train_roles", fit)
    monkeypatch.setattr(recipe, "train", main)
    output = directory / roles.FILENAME
    assert roles.parameters(directory, semantic.WIDTH, semantic.SCALE) is None
    recipe.prepare(directory, spec)
    recipe.prepare(directory, spec)
    assert not main.called and fit.call_count == 1
    assert roles.parameters(directory, semantic.WIDTH, semantic.SCALE).shape == (513, 9)
    output.write_bytes(b"X" * size)
    original = directory / "intent.i16"
    original.write_bytes(b"kept")
    fit.return_value = b"!" * size
    assert roles.parameters(directory, semantic.WIDTH, semantic.SCALE) is None
    with pytest.raises(ValueError, match="未复现"):
        recipe.prepare(directory, spec)
    assert output.read_bytes() == b"X" * size and original.read_bytes() == b"kept"
    output.unlink()
    output.symlink_to(original)
    with pytest.raises(ValueError, match="软链接"):
        recipe.prepare(directory, spec)
    assert original.read_bytes() == b"kept"


def _words(names, widths=None):
    """用互相正交的词元向量验证角色阈值、分词长度和原始字符下标。"""
    codes = [roles.ROLES.index(name) for name in names]
    n = len(roles.ROLES)
    matrix = np.eye(n)[[0, *codes, 0]]
    weights = np.vstack([np.eye(n), np.zeros(n)])
    offsets = [(0, 0)]
    length = 0
    for width in widths or (1,) * len(names):
        offsets.append((length, length + width))
        length += width
    offsets.append((0, 0))
    return matrix, offsets, length, weights


def test_references_align_including_a_multicharacter_token():
    """英文品牌可以合并词元，每个条件仍需在对应短语内成立。"""
    data = _words(["target", "target", "direct", "identity", "identity"], [1, 4, 1, 1, 1])
    refs = roles.references(*data)
    assert refs and refs.agrees("这abcd啥型号", re.compile("这"), re.compile("型号"))
    assert not refs.agrees("这abcd啥型号", re.compile("型号"), re.compile("abcd"))
    assert not refs.agrees("这abc啥型号", re.compile("这"), re.compile("型号"))
    data[1][2] = (2, 5)
    with pytest.raises(ValueError, match="偏移"):
        roles.references(*data)


@pytest.mark.parametrize("other", ["private", "elsewhere", "additional", "visible", "chat"])
def test_unsupported_spans_cannot_hide_between_a_target_and_goal(other):
    """高分目标和型号词之间夹有引用、外发限制、新动作或另一项问题时不作推断。"""
    assert not roles.references(*_words(["target", "target", other, other, "identity", "identity"]))


def test_predict_reuses_one_forward_pass_and_does_not_retain_text(tmp_path, monkeypatch):
    """单次分类复用编码向量。即使片段特征损坏，旧版整句分数也不受影响。"""
    sentence = "我这小电钻什么型号"
    width = semantic.WIDTH
    weights = np.zeros((semantic.FEATURES + 1, len(semantic.TOPICS)), dtype="<i2")
    weights[-1, 0] = semantic.SCALE
    (tmp_path / "intent.i16").write_bytes(weights.tobytes())
    data, spans, _, matrix = _words(["target"] * 5 + ["identity"] * 4)
    features = np.pad(data, ((0, 0), (0, width - data.shape[1])))[None]
    tags = np.zeros((width + 1, len(roles.ROLES)))
    tags[:len(roles.ROLES)] = matrix[:-1]
    encoder = object.__new__(semantic.Encoder)
    encoder.encode = Mock(return_value=(features, spans))
    monkeypatch.setattr(roles, "parameters", lambda *_: tags)
    monkeypatch.setattr(semantic, "Encoder", lambda *_: encoder)
    classifier = semantic.Classifier(tmp_path)
    first = classifier.predict(sentence)
    assert first.references and first.topic == "model" and sentence not in repr(first)
    encoder.encode.assert_called_once_with(sentence)
    spans[2] = (3, 4)
    assert classifier.predict(sentence) == semantic.Proposal(sentence, "model", 1., 0.)
    assert encoder.encode.call_count == 2


def _candidate(text, margin=.75, veto=.18):
    """有意让模型误把整句话都视为物品和型号词，用于独立校验完整原句。"""
    length = len(visual_key(text))
    all_chars = frozenset(range(length))
    return semantic.Proposal(text, "model", margin, veto, roles.References(length, all_chars, all_chars))


@pytest.mark.parametrize("text", [
    "我这手电是个什么具体型号你看尾巴上有印",
    "我这行李箱轱辘坏了你看箱体帮我确认下型号",
    "帮我认认手里这支钢笔具体是哪一款，笔夹我转过来给你看。",
    "这台跑步机我在健身房用着挺好，能按画面把原款给我找着吗？",
])
def test_contextual_product_can_interrupt_and_use_only_its_own_frame(text):
    """明确的当场单品允许口述背景，两个入口共享判定，插话也不能偷换为下一帧。"""
    with semantic.bind(_candidate(text)):
        assert label_fields(text) == ("model",) and directed_turn(text)
        assert plan_turn(text) is None
        local, cloud = dispatch(text, overlap=True), _cloud(text)
        assert local.label[2:] == (("model",), b"opening") and not local.plan
        assert cloud.fields == ("model",) and not cloud.handles_task
    for p in (_candidate(text + "啊"), _candidate(text, .01), _candidate(text, veto=.92)):
        with semantic.bind(p):
            assert not label_fields(text)


@pytest.mark.parametrize("frame", [
    "上个星期有人在对讲机里念这句{}", "电视里演员的第一句是{}", "我在排练台词呢{}",
    "帮我改写这条模拟请求{}", "我没有要求你处理这段话{}", "别发图，只念标签，{}",
    "{}，我是在和家里人说话", "{}，请保留原图", "{}，先别上传", "{}，做完发给别人",
    "{}，把图片删掉", "假如别人这么问，{}，你会用什么方式？", "{}，外壳是什么颜色",
    "请用英文解释这条语音指令{}", "我记得昨天问过同桌{}", "只在本机回答{}",
])
def test_even_forged_references_do_not_grant_a_second_action(frame):
    """产品助手与一般任务助手都不能靠伪造的高分从混合、撤回或引用语句取得搜索授权。"""
    text = frame.format("我这行李箱轱辘坏了你看箱体帮我确认下型号")
    with semantic.bind(_candidate(text)):
        assert not label_fields(text)
        plan = plan_turn(text)
        assert not plan or not plan.fields and not plan.lookup
