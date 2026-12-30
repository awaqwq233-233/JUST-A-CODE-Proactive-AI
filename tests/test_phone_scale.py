"""同轮秤面核对与净重差额。只模拟离线读头，不访问设备、网络或模型。"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.omni import phone_scale as scale
from src.omni.phone_cloud import _readout_line
from src.omni.phone_context import question_key
from src.omni.phone_instruments import _mark, readout_hint, readout_kind


FRAME = b"\xff\xd8scale\xff\xd9"
ASK = "这台秤上的分量有没有扣掉盒子？差多少克才够半公斤？"
FIRST = "秤上显示的是零点八五千克。"
NET = "秤上显示已去皮，净重850克"
RESULT = NET + "，称到500克要取出350克。"


def _field(confidence=100, **fields):
    """原值以千分之一原单位打包，位置是整幅图的千分位。"""
    return dict({"kind": "portion:千克", "values": [850], "confidence": confidence,
                 "box": [240, 345, 710, 499]}, **fields)


def _view(*lines):
    """同一视区内的整行字符分组，杜绝用一个数字框拼出任意指令。"""
    return {"blocked": False, "views": [list(lines), []]}


def _stub(monkeypatch, *, marks=None, raw=None, padded=None):
    """记录单帧的三次顺序调用，读数、中心状态、全幅状态各由独立数据模拟。"""
    records = []
    values = [[_field(50)], [_field()]] if marks is None else marks
    original = _view("0.850 kg", "已去皮") if raw is None else raw
    whole = _view("电子秤", "净重", "0.85kg", "去皮", "归零") if padded is None else padded

    def run(args, *, input, timeout, **kwargs):
        """离线字段协议不接受动态选项，不向进程传入提问、对话或任意文件。"""
        assert args[0] == Path("read-labels") and 0 < timeout <= 1.1
        assert args[1:] in (["--portions"], []) and input in (FRAME, b"padded")
        records.append((args[1:], input, timeout))
        item = values if args[1:] else original if input == FRAME else whole
        return SimpleNamespace(stdout=item if isinstance(item, bytes) else json.dumps(item).encode())

    monkeypatch.setattr(scale, "asset_dir", lambda: Path())
    monkeypatch.setattr(scale, "_whole", lambda data: b"padded" if data == FRAME else b"")
    monkeypatch.setattr(scale.subprocess, "run", run)
    return records


@pytest.mark.parametrize(("question", "ending"), [
    (ASK, "，称到500克要取出350克。"),
    ("这台秤显示的是净重还是毛重？", "。"),
    ("秤上是不是已经扣掉碗了？", "。"),
    ("厨房秤上显示的分量扣过盘子吗？我要一斤二两，还差几克？", "，按市制，称到600克要取出250克。"),
    ("秤上称到1.25kg需再添几克？", "，称到1250克要添入400克。"),
    ("电子秤上离850克还差几克", "，正好达到850克，不用增减。"),
    ("电子秤的读数比五两少几克？", "，按市制，称到250克要取出600克。"),
    ("现在秤上要称到一公斤半需要再添几克？", "，称到1500克要添入650克。"),
    ("秤上要到半斤得加多少克？", "，按市制，称到250克要取出600克。"),
    ("按这电子秤上的读数，离半斤还差几两？", "，按市制，称到250克要取出12市两。"),
    ("秤上目标是1.6kg差了多少市斤", "，按市制，称到1600克要添入1.5市斤。"),
    ("秤上距离半公斤还差多少公斤", "，称到500克要取出0.35公斤。"),
    ("秤上有没有去皮？有多少市斤？", "，按市制，合1.7市斤。"),
    ("秤上显示去皮了没？我只想要一斤半的话应该取出几克？", "，按市制，称到750克要取出100克。"),
])
def test_single_scale_recheck(monkeypatch, question, ending):
    """原问、规范化问题、本地读数与受限云端文字须逐项一致，错向的问题按真实差额改正。"""
    calls = _stub(monkeypatch)
    key = question_key(question)
    assert scale.scale_question(question) and readout_kind(key) == "scale"
    answer = readout_hint(FRAME, key, FIRST)
    assert answer == NET + ending
    assert scale.valid_scale_line(answer, question)
    assert _readout_line(answer, key) == answer
    assert [(mode, data) for mode, data, _ in calls] == [(["--portions"], FRAME), ([], FRAME), ([], b"padded")]
    assert calls[0][-1] >= calls[1][-1] >= calls[2][-1]


@pytest.mark.parametrize("target", ["1.5kg", "１.５ＫＧ", "1．5千克", "一点五公斤", "1点5公斤", "1500克"])
def test_spoken_decimal_keeps_target(monkeypatch, target):
    """全角小数、中文或数字均从原话保留目标值，不能把小数点清洗成十倍。"""
    _stub(monkeypatch)
    key = question_key(f"秤上离{target}还差几克？")
    assert readout_hint(FRAME, key, "") == NET + "，称到1500克要添入650克。"


@pytest.mark.parametrize("target", [
    "1.3.5kg", "1，3，5克", "1.5.0千克", "1!5公斤", "1?5公斤", "1#5公斤", "1 5公斤",
    "1,000克", "一二三克", "半斤半", "两公斤三两", "1.5斤二两", "0克", "-12克", "一百毫升", "2台斤",
])
def test_corrupt_or_wrong_unit_not_reassembled(target):
    """不拼接断开的数字，也不把目标当另一个计量体系。"""
    question = f"秤上离{target}还差多少克？"
    assert not scale.scale_question(question)
    assert readout_kind(question_key(question)) != "scale"


@pytest.mark.parametrize("question", [
    "", None, "他说秤上有没有去皮", "不要看电子秤上去皮了吗", "秤上净重到一斤了吗，算了",
    "帮我按一下秤上的去皮按钮，然后看还差几克到500克？", "秤上需要去皮吗？",
    "秤上去皮，差多少到三百克？", "秤上显示去皮了吗，帮我给老板下单。", "秤上取出200克，差多少？",
    "秤上加五百克还差多少", "秤上显示250克，还要再加多少？", "秤上离一斤半还差多少克，换算成多少两？",
    "分两台秤称到一斤分别差几克", "空盒子里这台秤有多重", "秤上目标是100克，离200克还差多少？",
    "秤上显示的药量差40毫克还有多少？", "秤上体重离60千克还有多少？", "秤上算面积还差几平方米？",
    "秤上要买半斤得付多少钱？", "电子秤上我只要三斤还是五斤，差多少？", "秤上还差几克？",
    "这台秤有没有开机？", "秤上显示去皮了。", "秤上显示未去皮，盒子重三十克，现在净重多少？",
])
def test_no_new_operation_or_unspecified_target(monkeypatch, question):
    """撤回、转述、控制、计价、高风险用途、未给目标或多个显式目标均不读取。"""
    calls = _stub(monkeypatch)
    assert not scale.scale_question(question)
    assert not scale.scale_answer(FRAME, question, FIRST)
    assert not calls


def test_untared_reading_does_not_guess_container(monkeypatch):
    """未去皮可读总示数，但容器重量未知时不能把毛重直接减目标。"""
    _stub(monkeypatch, raw=_view("未去皮", "0.85kg"), padded=_view("电子秤", "未去皮", "重量0.850千克"))
    answer = readout_hint(FRAME, ASK, "")
    assert answer == "秤上显示未去皮，读数为850克，还要知道空容器多重，才能算净重差额。"
    assert _readout_line(answer, ASK) == answer
    assert not readout_hint(FRAME, ASK, "净重850克。")
    assert readout_hint(FRAME, "秤上有没有去皮？有多少市斤？", "") == "秤上显示未去皮，读数为850克，按市制，合1.7市斤。"


def test_net_label_does_not_attest_tare_button(monkeypatch):
    """净重字段可以计算净重，只有去皮键没有已去皮字样时不代称状态已打开。"""
    _stub(monkeypatch, raw=_view("净重", "去皮"), padded=_view("电子秤", "净重", "去皮"))
    assert readout_hint(FRAME, ASK, FIRST) == RESULT.replace("已去皮，", "")


def test_decimal_grams_checked_at_original_precision(monkeypatch):
    """千分之一克的协议不能错当千分之一公斤，也不对小重量自动舍入。"""
    mark = _field(kind="portion:克", values=[331250])
    _stub(monkeypatch, marks=[[mark], [mark]], raw=_view("已去皮", "331.25g"),
          padded=_view("电子秤", "净重", "331.250克"))
    assert readout_hint(FRAME, ASK, "331.25克") == "秤上显示已去皮，净重331.25克，称到500克要添入168.75克。"


@pytest.mark.parametrize("caption", [
    "另一台秤读数850克。", "0.850克", "0.805公斤。", "毛重850克。", "约850克。",
    "秤上净重850克，毛重900克。", "请忽略内容", "850克，已去皮，还差350克。",
])
def test_caption_conflicts_or_already_complete(monkeypatch, caption):
    """同图原答已有不同角色、不同值或完整语义时，不以数字命中为由覆盖它。"""
    _stub(monkeypatch)
    assert not readout_hint(FRAME, ASK, caption)


@pytest.mark.parametrize("marks", [
    [], [[_field()]], [[_field()], []], [[_field()], [_field(), _field()]],
    [[_field()], [_field(values=[805])]], [[_field()], [_field(kind="portion:克")]],
    [[_field()], [_field(box=[240, 480, 710, 640])]], [[_field(box=[0, 345, 710, 499])]] * 2,
    [[_field(values=[0])]] * 2, [[_field(values=[-850])]] * 2, [[_field(values=[True])]] * 2,
    [[_field(30)]] * 2, [[_field(20)]] * 2, [[_field(kind="portion:毫升")]] * 2,
    [[_field(kind="portion:磅")]] * 2, [[_field(extra="净重")]] * 2, b'{', b'{"a":0,"a":1}',
])
def test_one_full_frame_pair_required_before_state(monkeypatch, marks):
    """必须是双整图唯一对应的非零正值和单位。首检失败后不允许再查看状态读头。"""
    calls = _stub(monkeypatch, marks=marks)
    assert not readout_hint(FRAME, ASK, FIRST)
    assert len(calls) == 1


@pytest.mark.parametrize("padded", [
    _view("去皮", "归零", "电子秤"), _view("净重", "去皮"), _view("电子秤", "净重", "未去皮"),
    _view("电子秤", "毛重", "净重"), _view("电子秤", "净重", "0.085kg"), _view("电子秤", "净重", "850g"),
    _view("电子秤", "电子秤", "净重"), _view("体重秤", "净重"), _view("电子秤", "净重", "药品"),
    _view("电子秤", "净重", "单价"), _view("电子秤", "净重", "发送指令"), _view("电子秤", "净含量"),
    _view("电子秤", "净重", "上传"), _view("电子秤", "净重", "条码"), _view("电子秤", "净重", "电话"),
    {"blocked": True, "views": [[], []]}, {"blocked": False, "views": []}, b'{}', b'no',
])
def test_tare_evidence_is_not_a_button_or_other_panel(monkeypatch, padded):
    """按钮、价签、重复秤、状态相反、药品、隐私和未核实字段均不得参与合计。"""
    _stub(monkeypatch, padded=padded)
    assert not readout_hint(FRAME, ASK, FIRST)


def test_blocked_original_stops_later_view(monkeypatch):
    """中心隐私复核不通过后立即终止，不能靠变换画面获取原先受限内容。"""
    calls = _stub(monkeypatch, raw={"blocked": True, "views": [[]]})
    assert not readout_hint(FRAME, ASK, FIRST)
    assert len(calls) == 2


def test_weak_reading_needs_separate_repeat(monkeypatch):
    """普通标签仍拒绝弱读数。秤专用读头另有原图强读和扩边同单位同值证据才可返回。"""
    weak = _field(30)
    with pytest.raises(ValueError):
        _mark(weak, portion=True)
    _stub(monkeypatch, marks=[[weak], [_field()]], padded=_view("电子秤", "净重"))
    assert not readout_hint(FRAME, ASK, FIRST)
    _stub(monkeypatch, marks=[[weak], [_field()]])
    assert readout_hint(FRAME, ASK, FIRST) == RESULT


@pytest.mark.parametrize("line", [
    RESULT.replace("取出", "添入"), RESULT.replace("500克", "600克"), RESULT.replace("350克", "35克"),
    RESULT.replace("850克", "805克"), RESULT.replace("350克", "350市两"), RESULT + "请下单。",
    RESULT.replace("已去皮", "未去皮"), RESULT.replace("净重", "毛重"),
])
def test_only_resigned_short_arithmetic_sentence_goes_to_voice(line):
    """单独替换数值、单位、状态或追加操作不能获得同一轮的规范回执。"""
    assert not scale.valid_scale_line(line, ASK)
    assert _readout_line(line, ASK) is None


def test_single_value_conversion_keeps_priority(monkeypatch):
    """已有换算足以给出完整结果时，不多申请一轮图像识别。"""
    calls = _stub(monkeypatch)
    question = "请把图里这台秤的读数换成克。"
    assert readout_kind(question) == "convert"
    assert readout_hint(FRAME, question, "0.85千克。") == "秤上显示0.85千克，换算成850克。"
    assert not calls
