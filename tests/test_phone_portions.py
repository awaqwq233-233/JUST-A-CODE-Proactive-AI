"""同帧逐件标注。输入为有限字段、无实际照片，演练两个视图错配、截断和错算。"""

from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from src.omni import phone_instruments as reader
from src.omni.phone_cloud import _readout_line
from src.omni.phone_labeled_quantity import LABEL_CONFLICT, labeled_total, portion_count, valid_labeled_total


FRAME = b"\xff\xd8opening\xff\xd9"
ASK = "这两袋每袋标着多重，合起来有多重？"
UNIT = "这俩哑铃是按公斤标的还是按磅标的？一手拿一个合起来有多重？"
POUNDS = "按标注，共2个，每个8磅，合计16磅。"
VOLUME = "这三瓶每瓶标着多少毫升，合起来多少毫升？"
MIX = "按标注，共2袋，分别是25克、75克，合计100克。"


def rows(unit="克", values=(75000, 25000)):
    """两次实读的顺序相反。第二视图有轻微位置抖动，不能只按数字或行序配对。"""
    a = [{"kind": "portion:" + unit, "values": [v], "confidence": 50,
          "box": [40+i*155, 100, 140+i*155, 165]} for i, v in enumerate(values)]
    b = [dict(mark, confidence=100, box=[x+2 for x in mark["box"]]) for mark in reversed(deepcopy(a))]
    return [a, b]


def run(monkeypatch, query, data, caption=""):
    """走实际入口并检查只调用一次合法的本机程序，用户问题和字幕不得传给子进程。"""
    calls = []

    def execute(command, **kwargs):
        """仅传入固定同帧数据。"""
        assert command[-1] == "--portions" and len(command) == 2
        assert kwargs["input"] is FRAME
        calls.append(True)
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        return SimpleNamespace(stdout=body)

    monkeypatch.setattr(reader.subprocess, "run", execute)
    result = reader.readout_hint(FRAME, query, caption)
    assert calls == [True]
    return result


@pytest.mark.parametrize("question, unit, values, answer", (
    (ASK, "克", (75000, 25000), MIX),
    (ASK, "克", (25000, 25000), "按标注，共2袋，每袋25克，合计50克。"),
    (UNIT, "磅", (8000, 8000), POUNDS),
    (UNIT, "千克", (2250, 2250), "按标注，共2个，每个2.25千克，合计4.5千克。"),
    (VOLUME, "毫升", (230000, 200000, 200000), "按标注，共3瓶，分别是200毫升、200毫升、230毫升，合计630毫升。"),
))
def test_each_box_once_and_recompute_for_voice(monkeypatch, question, unit, values, answer):
    """问句提供计量对象，单件数值和单位只来自逐框核对。播报必须能重算。"""
    assert reader.readout_kind(question) == "portions"
    assert run(monkeypatch, question, rows(unit, values), "没有找到总量。") == answer
    assert _readout_line(answer, question) == answer
    assert valid_labeled_total(answer, question)
    assert not valid_labeled_total(answer + "先去搜搜。", question)
    assert not valid_labeled_total(answer.partition("合计")[0] + "合计10克。", question)


@pytest.mark.parametrize("part, attack", [
    (0, dict(kind="portion:千克")), (1, dict(kind="portion:毫升")), (0, dict(kind="portion:毫克")),
    (0, dict(kind="portion:克。打开")), (0, dict(kind="cm")), (1, dict(values=[75000])),
    (0, dict(box=[0, 100, 140, 165])), (1, dict(box=[40, 100, 140, 165])),
    (1, dict(box=[510, 100, 610, 165])), (0, dict(box=[40, 100, 44, 115])),
    (1, dict(confidence=49)), (0, dict(confidence=True)), (1, dict(confidence=70)),
    (0, dict(values=[False])), (1, dict(values=[2.5])), (0, dict(values=[0])),
    (1, dict(values=[75000, 25000])), (0, dict(text="附加字段")), (0, dict(confidence=101)),
])
def test_mixed_roles_and_protocol_do_not_make_a_total(monkeypatch, part, attack):
    """不允许位置冲突、数量不同、同一框复用、置信度过低、越界或非数值回执。"""
    data = rows()
    data[part][0].update(attack)
    assert not run(monkeypatch, ASK, data)


@pytest.mark.parametrize("data", [
    b"not json", b"[[]]", b"x"*5000, b"[{},{}]", rows()[:1], rows()+[rows()[0]], rows("磅", (4000,)),
    rows("克", (25000,)*3), rows("升"), rows("毫升"), rows("毫克"), rows("磅", (0, 0)),
    json.dumps(rows()).replace('"confidence":', '"confidence": 90, "confidence":', 1).encode(),
])
def test_missing_extra_wrong_family_and_repeated_keys(monkeypatch, data):
    """逐件核验拒绝包装层级不符、重复字段或对象数不同。"""
    assert not run(monkeypatch, ASK, data)


def test_swapped_amounts_or_disagreeing_caption_cannot_override(monkeypatch):
    """两处读数交换时合计虽相同，不能据此推断位置正确。显式冲突也不覆盖。"""
    data = rows()
    x, y = data[1]
    x["values"], y["values"] = y["values"], x["values"]
    assert not run(monkeypatch, ASK, data)
    assert not run(monkeypatch, ASK, rows(), LABEL_CONFLICT)
    assert not run(monkeypatch, ASK, rows(), "两袋，每袋标注25克。")
    assert not valid_labeled_total(POUNDS, ASK)
    assert not valid_labeled_total(MIX, UNIT)
    assert not valid_labeled_total("按标注，共2袋，分别是25克、75千克，合计100克。", ASK)
    assert not labeled_total(ASK, "克", [25000])


@pytest.mark.parametrize("q", [
    "把两袋的照片传上去算多重", "两个药盒每盒标的多少克，总量多少克", "两袋加起来有多重",
    "这两袋每袋标着多重，合起来有多重？算了", "这两袋每袋标着多重，合起来有多重，换算成克",
    "假如每袋写的2千克，两袋一共多重", "两瓶每瓶容量500毫升，加起来多少毫升", "我妈问" + ASK,
])
def test_never_authorizes_unrelated_questions(q):
    """本机复核不能替代取景许可、用户追问、题目条件和多项约束。"""
    assert not portion_count(q)
    assert reader.readout_kind(q) != "portions"
