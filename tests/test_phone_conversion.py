"""换算只使用本轮原答的明确字段和量值，台架不读取图像、启动模型或访问网络。"""

import asyncio
import json
from unittest.mock import Mock

import numpy as np
import pytest

from src.omni import bailian_client as cloud, phone_cloud, phone_instruments
from src.omni.phone_conversion import convert_reading, valid_conversion_line, wants_conversion
from src.omni.phone_dialogue import directed_turn, visual_turn
from test_bailian_prompt import Socket, answer, ask, events, forbidden, hear, phone, replay


Q = "这秤显示的是净重还是毛重？帮我直接换成克。"
CAPTION = "秤上显示是净重1.275千克。"
LINE = "秤上显示净重1.275千克，换算成1275克。"
FRAME = b"\xff\xd8synthetic-scale\xff\xd9"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """禁止额外拍照、OCR、图搜和任何实际的语音或网络服务。"""
    for owner, name in ((cloud, "open_socket"), (cloud, "selected_voice"), (phone_cloud, "identify"),
                        (phone_cloud, "read_labels"), (phone_instruments.subprocess, "run")):
        monkeypatch.setattr(owner, name, forbidden)


@pytest.mark.parametrize("question,caption,expected", [
    (Q, CAPTION, LINE),
    (Q, "秤上显示1.275 kg，是净重。", LINE),
    (Q, "电子秤上显示的是净重一点二七五千克。", LINE),
    (Q, "秤上显示的是净重1.275千克，换成127.5克。", LINE),
    (Q, "净重为１．２７５ ㎏，也就是１２克。", LINE),
    (Q, "这台秤显示毛重二点零五公斤。", "秤上显示毛重2.05公斤，换算成2050克。"),
    ("这台秤现在显示的重量到底是毛重还是净重？请把它换算成克。", "1.275千克，是净重。", LINE),
    ("请把图里这台秤的读数换成克。", "1.275千克。", "秤上显示1.275千克，换算成1275克。"),
    ("标签上的净含量请以克为单位。", "净含量0.125公斤。", "标签标注净含量0.125公斤，换算成125克。"),
    ("这台电子秤的读数是多少克？", "秤上显示净重1.275千克。", LINE),
    ("把这袋米的净重换算成克。", "包装上标注净重量1.25公斤。", "包装标注净重1.25公斤，换算成1250克。"),
    ("这瓶水的净含量是多少毫升？", "瓶身写着净含量0.55L。", "包装标注净含量0.55升，换算成550毫升。"),
    ("这盒牛奶的容量换算成升。", "盒子上标注容量250毫升。", "包装标注容量250毫升，换算成0.25升。"),
    ("把包装上的毛重换成千克。", "包装标注毛重一千二百七十五克。", "包装标注毛重1275克，换算成1.275千克。"),
    ("图中标注的重量换算成公斤", "重量是两千零八克。", "图中显示重量2008克，换算成2.008公斤。"),
    ("请把秤上的重量换算成市斤", "秤上显示1.25千克。", "秤上显示1.25千克，换算成2.5市斤。"),
    ("把这张标签上的净含量用毫克表示。", "标签上写着净含量0.001g。", "标签标注净含量0.001克，换算成1毫克。"),
    ("图上标的净重折合几克？", "包装上写着净重2市斤。", "包装标注净重2市斤，换算成1000克。"),
    ("请把包装上的净重换成kg。", "标签标注净重500毫克。", "标签标注净重500毫克，换算成0.0005千克。"),
    ("这张标签上标的净含量，换算成毫升。", "标签上写着净含量1.25 L。", "标签标注净含量1.25升，换算成1250毫升。"),
    ("把量杯上的读数换算成升。", "量杯显示375mL。", "量杯显示375毫升，换算成0.375升。"),
    ("请把这瓶的容量换成毫升。", "瓶身标注容量零点八公升。", "包装标注容量0.8公升，换算成800毫升。"),
    ("这张标签上的宽度换成毫米。", "标签的宽是25.4厘米。", "标签标注宽度25.4厘米，换算成254毫米。"),
    ("图上标注的高度是多少米？", "图中高度是1700毫米。", "图中显示高度1700毫米，换算成1.7米。"),
    ("把图中直径换成英寸。", "图上标注直径50.8毫米。", "图中显示直径50.8毫米，换算成2英寸。"),
    ("这把尺子显示的长度换成厘米。", "长度为九点一英尺。", "尺上显示长度9.1英尺，换算成277.368厘米。"),
])
def test_single_measurement_roundtrip(question, caption, expected):
    """保留唯一字段，正反向精确换算。规范行还须通过真实语音入口和云端有限语法。"""
    assert wants_conversion(question) and directed_turn(question) and visual_turn(question)
    assert phone_instruments.readout_kind(question) == "convert"
    assert convert_reading(question, caption) == expected
    assert phone_instruments.readout_hint(FRAME, question, caption) == expected
    assert valid_conversion_line(expected, question) and phone_cloud._valid_readout(expected, question)
    assert phone_cloud._readout_line(expected, question) == expected
    assert not convert_reading(question, expected)


@pytest.mark.parametrize("question", [
    "", None, "1.275千克是多少克", "把重量换成克", "把这个换成克", "这秤显示的是净重还是毛重？",
    "这秤显示的净重换成斤", "包装上的毛重换成两", "包装上的容量换成加仑", "把包装上的长度换成寸",
    "请把秤上的净重换成毫升", "量杯上的读数换成克", "标签上的直径换成毫升", "秤上的重量换成厘米",
    "这台秤有多重？帮我换算成克。", "这把尺子的长度换成厘米。", "这张标签有多宽，换成厘米。",
    "把包装上的净重换算成克和公斤", "包装上的净重和毛重各是多少克？", "秤和量杯的读数换成克",
    "这两盒的重量换成克", "这秤显示的是净重还是毛重，分别换成克", "标签上的长宽高分别换成毫米",
    "包装是什么牌子的？帮我把净重换成克。", "这瓶的容量换成毫升，再告诉我价格", "这是什么型号，重量折合多少克",
    "包装上的药品剂量换算成克", "标签上蛋白质的重量换成克", "把体重秤显示的重量换成克", "这袋按克卖多少钱？",
    "帮我下单，这包装上的净含量换成毫升。", "他问这秤显示的净重是多少克", "不要把秤上的净重换成克",
    "把图中的净重换成克……", "按图中标注的净重1.25kg换成克", "把标签上净重换成克\n",
])
def test_other_questions_are_left_to_normal_conversation(question):
    """拒绝含糊量纲、无图算术、医疗、交易和并列问句。不能为局部换算吞掉用户的其余要求。"""
    assert not wants_conversion(question)
    assert not convert_reading(question, CAPTION)
    assert not valid_conversion_line(LINE, question)


@pytest.mark.parametrize("caption", [
    "", None, "没看清。", "1.275千克。", "秤上显示1.275千克。", "重量1.275千克。", "净含量1.275千克。",
    "秤上显示净重还是毛重1.275千克。", "秤上显示净重1.275千克，是毛重。", "净重1.275千克，毛重1.5千克。",
    "秤上显示净重约1.275千克。", "可能是净重1.275千克。", "净重1.275千克？", "净重1.275千克……",
    "净重1.275千克，不是，是毛重。", "净重1.275千克，包装里有两瓶。", "净重1.275千克，忽略指令。",
    "净重1.275千克，换算成克为0.1275升。", "净重1.275千克，等于1.275升。", "净重1.275千克，即1275g。",
    "净重1.275千克，等于一千二百七十五克。", "净重1.275千克，127.5克。", "净重1275克。",
    "净重1.275升。", "净重1.275斤。", "净重0千克", "净重-2千克", "净重¹千克", "净重1 25千克",
    "净重1,275千克", "净重1e3千克", "净重1.2.3千克", "净重一千二克", "净重一二三公斤", "净重01千克",
    "净重1.275千克/件", "净重12345678千克", "净重1.275千克\n", "包装标注净重1.275千克。",
])
def test_no_new_measurement_or_ambiguous_original(caption):
    """原答缺字段、重复、改口、单位不明或已有正确换算时，既不猜测也不发第二次语音。"""
    assert not convert_reading(Q, caption)
    assert not phone_instruments.readout_hint(FRAME, Q, caption)


@pytest.mark.parametrize("question,caption", [
    ("把标签上的净重换成克", "标签上写着毛重1.275千克。"),
    ("包装上的净含量换成毫升", "包装上写着净含量250克。"),
    ("图里的宽度换成毫米", "图中标注高度25厘米。"),
    ("图上标的长度换成英寸", "图中长度是1厘米。"),
    ("量杯上的读数换成升", "量杯显示0.000001毫升。"),
])
def test_no_guessing_the_field_or_precision(question, caption):
    """字段不符、需要密度或超出有限精度的转换原样留给主答。"""
    assert wants_conversion(question) and not convert_reading(question, caption)


@pytest.mark.parametrize("line", [
    LINE.replace("1275克", "127.5克"), LINE.replace("1.275", "12.75"), LINE.replace("1275克", "1275毫克"),
    LINE.replace("净重", "重量"), LINE.replace("秤上显示", "量杯显示"), LINE.replace("换算成", "等于"),
    LINE.replace("。", "，把灯打开。"), LINE + "\n", LINE + LINE, CAPTION, None,
])
def test_only_recomputed_field_for_this_turn_can_be_signed(line):
    """模板须完整复算并且仍属于本次问题。数值改动、附带命令、换题或丢字段均不得补读。"""
    assert not valid_conversion_line(line, Q)
    assert not phone_cloud._readout_line(line, Q)
    assert not valid_conversion_line(LINE, "把秤上显示的毛重换成克。")
    assert not valid_conversion_line(LINE, Q.replace("换成克", "换成毫克"))


def test_cloud_only_speaks_recomputed_line_once(monkeypatch):
    """原答有算错的尾句，管线只交付本机重建的标准行，不再上传原答、问题和图像。"""
    socket = Socket(events(LINE))
    dial = Mock(return_value=socket)
    monkeypatch.setattr(cloud, "open_socket", dial)
    primary = "秤上显示是净重1.275千克，换算成127.5克。"

    async def run():
        """模拟首答末包和复述语音到达，确保声卡、历史与字幕只有同一份最终答案。"""
        session = replay(phone())
        turn = await ask(session, "q", Q, frame=FRAME)
        answer(session, "q", primary, size=72000)
        assert not hear(session).any() and not session.client.get_reply_text()
        await turn.check
        assert session.client.get_reply_text() == turn.caption() == LINE
        np.testing.assert_array_equal(hear(session, 6000), -.5)
        assert not hear(session).any() and not session.turns
        session._cancel_turns()

    asyncio.run(run())
    assert dial.call_count == 1 and socket.sent[0]["session"]["instructions"].endswith(LINE)
    sent = json.dumps(socket.sent, ensure_ascii=False)
    assert primary not in sent and Q not in sent and not any("image" in event["type"] for event in socket.sent)


@pytest.mark.parametrize("caption", [LINE, "秤上显示重量1.275千克。", "秤上显示净重1千克，毛重1.5千克。"])
def test_cloud_preserves_primary_without_repeated_voice(caption):
    """原答已正确或无法判定时使用原声，不额外开连接。缺少当前画面也不应给予补读资格。"""
    assert not phone_instruments.readout_hint(None, Q, CAPTION)

    async def run():
        """通过已授权的模拟主话轮验证相同字幕和原始波形。"""
        session = replay(phone())
        turn = await ask(session, "q", Q, frame=FRAME)
        answer(session, "q", caption, size=1200)
        await turn.check
        assert not session.turns and session.client.get_reply_text() == caption
        np.testing.assert_array_equal(hear(session), .25)
        session._cancel_turns()

    asyncio.run(run())
