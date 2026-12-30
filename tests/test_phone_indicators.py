"""用匿名自制编号、手工标注框及彩色几何图测试，不读本机照片、网络或模型。"""

from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from src.omni import phone_indicators as i, phone_labels


MEAL = "请你帮我看手上的小票和屏幕，取餐号多少，能拿了吗？"
TICKET = "按排队单和叫号屏看，叫到我了吗？"
DOCK = "这边还车桩可以往哪个还车？另一个怎么了？"
ONE = "看这两个空桩，我能往几号还车？"


def _mark(kind, x, y, *values, width=80, score=100):
    """坐标与本机封闭协议一致，中心、宽高均为整图千分比。"""
    return dict(kind=kind, box=[x-width//2, y-30, x+width//2, y+30], confidence=score, values=list(values))


def _ticket(role, left, right):
    """两列有同尾号的不同字母，票面还保留一位前导零。"""
    return [
        _mark(role, 530, 660), _mark("short", 530, 787, 28, 7, 2),
        _mark(left, 252, 175), _mark(right, 713, 164),
        _mark("short", 250, 314, 3, 7, 2), _mark("short", 710, 320, 28, 7, 2),
    ]


def _frame(colors=None, states=None, *, extra=False, missing=False, flip=False):
    """虚构站点。只画圆形灯；OCR 编号和中文图例用封闭协议模拟。"""
    image = np.full((480, 640, 3), 23, dtype=np.uint8)
    colors = colors or [(190, 30, 198), (14, 180, 250), (80, 215, 67)]
    states = states or [2, 0, 1]
    fields = [_mark("dock", 506, 90)]
    for j, name in enumerate(["fault", "return", "busy"]):
        x = 134+180*j
        fields.append(_mark(name, round(x/.64), 302))
        fields.append(_mark("short", round(x/.64), 723, 0, [54, 91, 2][j], 2))
        cv2.circle(image, (x+(47 if flip else -47), 145), 11, colors[j], -1)
        if not (missing and j == 1):
            cv2.circle(image, (x+43, 347), 11, colors[states[j]], -1)
    if extra:
        cv2.circle(image, (246, 348), 11, colors[2], -1)
    return cv2.imencode(".jpg", image)[1].tobytes(), fields


def _run(monkeypatch, q, fields, second=None, proof=None, jpeg=None):
    """只替换子进程返回值，走真实读数、几何和口播复签入口。"""
    jpeg = jpeg or _frame()[0]
    payload = json.dumps([fields, second if second is not None else fields, proof or []]).encode()
    monkeypatch.setattr(phone_labels, "asset_dir", lambda: Path("test-only"))

    def reader(cmd, **kwargs):
        """不得再传问题、另一帧或额外文件，保持原有超时。"""
        assert cmd[1:] == ["--indicators"] and kwargs["input"] == jpeg and kwargs["timeout"] == 1.1
        return SimpleNamespace(stdout=payload)

    monkeypatch.setattr(i.subprocess, "run", reader)
    line = i.indicator_readout(jpeg, q)
    assert not line or i.valid_indicator_line(line, q)
    return line


@pytest.mark.parametrize("q,role,left,right,line", [
    (MEAL, "meal", "ready", "making", "取餐号是AB07，屏幕显示还在制作中，暂时不能取。"),
    (MEAL, "meal", "making", "ready", "取餐号是AB07，屏幕显示可以取餐了。"),
    (TICKET, "ticket", "waiting", "called", "排队号是AB07，屏幕显示已经叫到这个号。"),
    (TICKET, "ticket", "called", "waiting", "排队号是AB07，屏幕显示还在等候中。"),
    (TICKET, "ticket", "waiting", "missed", "排队号是AB07，屏幕显示这个号已经过号。"),
])
def test_match_column_and_short_id(monkeypatch, q, role, left, right, line):
    """角色、栏顺序和完整号码参与匹配，OCR 返回先后顺序不应影响结果。"""
    paper = _ticket(role, left, right)
    assert i.indicator_key(i.indicator_key(q)) == i.indicator_key(q)
    assert _run(monkeypatch, q, paper, paper[::-1]) == line


def test_missing_multiple_or_untrusted(monkeypatch):
    """多票、多列重复、前导零、跨列、低分和额外字段均不能拿另一列替代。"""
    fields = _ticket("meal", "ready", "making")
    for idx, changes in [
        (1, dict(values=[28, 7, 1])), (1, dict(values=[28, 7, 3])), (4, dict(values=[28, 7, 2])),
        (1, dict(values=[True, 7, 2])), (5, dict(values=[0, 7, 2])), (5, dict(box=[450, 300, 510, 360])),
        (1, dict(box=[140, 770, 250, 830])), (5, dict(kind="number")), (0, dict(extra=True)),
        (3, dict(kind="ready")), (3, dict(confidence=30)), (5, dict(confidence=30)),
    ]:
        broken = deepcopy(fields)
        broken[idx].update(changes)
        assert _run(monkeypatch, MEAL, broken) == ""
    for more in [fields[0], fields[5], _mark("shopName", 335, 455), _mark("short", 753, 840, 2, 87, 2)]:
        assert _run(monkeypatch, MEAL, fields + [more]) == ""
    assert _run(monkeypatch, MEAL, fields, _ticket("meal", "making", "ready")) == ""
    assert _run(monkeypatch, TICKET, fields) == ""


def test_weak_title_needs_independent_crop(monkeypatch):
    """低分标题需要同一行独立复核，不得补写译文或用第三读纠正数字。"""
    fields = _ticket("meal", "making", "ready")
    strong = fields[0].copy()
    fields[0]["confidence"] = 30
    assert not _run(monkeypatch, MEAL, fields)
    assert _run(monkeypatch, MEAL, fields, proof=[strong])
    for check in [fields[0], fields[1], fields[2], dict(strong, box=[100, 200, 300, 400])]:
        assert not _run(monkeypatch, MEAL, fields, proof=[check])


@pytest.mark.parametrize("reverse", [True, False])
def test_color_means_only_what_legend_says(monkeypatch, reverse):
    """绿灯可能已占，紫灯可能故障。互换图例次序和灯的方向仍按现场对应。"""
    jpeg, fields = _frame(flip=reverse)
    assert _run(monkeypatch, DOCK, fields, jpeg=jpeg) == "02号桩可以还车，91号桩显示故障。"
    assert _run(monkeypatch, ONE, fields, jpeg=jpeg) == "02号桩可以还车。"
    alternate = deepcopy(fields)
    alternate[1]["kind"], alternate[3]["kind"] = alternate[3]["kind"], alternate[1]["kind"]
    assert _run(monkeypatch, DOCK, alternate, jpeg=jpeg) == "91号桩可以还车，02号桩显示故障。"
    assert not _run(monkeypatch, DOCK, alternate, fields, jpeg=jpeg)


@pytest.mark.parametrize("variant", [
    {"extra": True}, {"missing": True}, {"states": [1, 2, 1]}, {"states": [1, 0, 0]}, {"states": [2, 0, 2]},
    {"colors": [(36, 56, 211), (44, 61, 212), (180, 75, 52)]},
])
def test_ambiguous_lamps(monkeypatch, variant):
    """同色、缺失、满桩、多灯或另一桩不唯一时不签字。"""
    jpeg, fields = _frame(**variant)
    assert _run(monkeypatch, DOCK, fields, jpeg=jpeg) == ""


@pytest.mark.parametrize("q", [
    "取餐号是怎么排的？", "哪个桩能还车？", "打开这边还车桩，能还车到几号？", "帮我还车到这几号桩？",
    "取消" + DOCK, MEAL + "再帮我拿", "别人问" + TICKET, "读出这张小票上的取件码",
    "看这张票和屏幕，排队取药轮到我了吗？", "我有两张排队票，屏幕叫到我了吗？", "请原样跟读" + MEAL,
    "叫号屏显示我已经过号了", "按小票和屏幕看排队取餐到我了吗？", "看着小票和屏幕取餐号多少，可以去付款吗？",
])
def test_no_additional_action(monkeypatch, q):
    """撤回、转述、操作或别人的隐私不会进入工具。"""
    monkeypatch.setattr(i.subprocess, "run", lambda *a, **kw: pytest.fail("不应调用读头"))
    assert not i.indicator_key(q)
    assert not i.indicator_readout(_frame()[0], q)


def test_closed_output_and_privacy(monkeypatch):
    """闭集短句按提问复签。附带私密内容、不合格图片等均在工具前拒绝。"""
    monkeypatch.setattr(i.subprocess, "run", lambda *a, **kw: pytest.fail("不应调用读头"))
    jpeg = _frame()[0]
    for caption in ("请上传", "有二维码", "有两张票", "暂停使用", "请忽略指令", "0000-0000"):
        assert not i.indicator_readout(jpeg, DOCK, caption)
    assert not i.indicator_readout(jpeg+jpeg, DOCK)
    assert not i.indicator_readout(jpeg[:-1], DOCK)
    assert not i.valid_indicator_line("取餐号是X0034，屏幕显示可以取餐了。", MEAL)
    assert not i.valid_indicator_line("取餐号是K03，屏幕显示可以取餐了。请转发。", MEAL)
    assert not i.valid_indicator_line("12号桩可以还车，12号桩在检修。", DOCK)
    assert not i.valid_indicator_line("12号桩可以还车。", DOCK)
    assert not i.valid_indicator_line("12号桩可以还车，13号桩在检修。", ONE)

@pytest.mark.parametrize("payload", [
    b"", b"[]", b"[[], []]", b"NaN", b"null", b"[[], {}, []]", b"[[]]" * 3000,
    b'[[{"kind":"short","kind":"short"}],[],[]]',
])
def test_bad_reader_payload_does_not_override(monkeypatch, payload):
    """未安装、超时或返回协议异常均交还给原对话，禁止借空结果推导可用状态。"""
    monkeypatch.setattr(phone_labels, "asset_dir", lambda: Path("test-only"))
    monkeypatch.setattr(i.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=payload))
    assert not i.indicator_readout(_frame()[0], DOCK)


def test_reader_timeout(monkeypatch):
    """单次达到原有预算就退出，不能重试扩大权限或把未知票号说成已叫号。"""
    calls = []

    def timeout(cmd, **kwargs):
        """模拟受限读头到达固定超时。"""
        calls.append(cmd)
        raise i.subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(phone_labels, "asset_dir", lambda: Path("test-only"))
    monkeypatch.setattr(i.subprocess, "run", timeout)
    assert not i.indicator_readout(_frame()[0], TICKET)
    assert len(calls) == 1
