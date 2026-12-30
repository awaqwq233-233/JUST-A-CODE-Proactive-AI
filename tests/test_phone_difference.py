"""只用虚构的双读数复核结果核对差值、方向和弃用条件，不接触设备、服务、图像或模型。"""

from decimal import localcontext
import json

import pytest

from src.omni.phone_difference import difference_answer
from src.omni.phone_review import reviewed_line


Q = "冷库里面现在几度？跟建议的最高温差多少，偏高还是偏低？"
DETAIL = "冷库电子温度计显示-3.8℃，建议范围-12℃至-5℃。"
ANSWER = "冷库-3.8℃，建议最高-5℃，偏高7.2℃。"
EXPECTED = "当前-3.8摄氏度，上限-5摄氏度，偏高1.2度。"
TRIP = "按路牌看，去松林和去月台是同一个方向吗？去哪儿少走多少米？"
DISTANCES = "松林275米，月台490米。"
TRIP_REPLY = "松林月台方向相反，去松林少走25米。"
SHORT = "方向相反，去松林比去月台少走215米。"


def display(detail=DETAIL, answer=ANSWER):
    """模拟已用防重名字段的 JSON 解析器核验过的单次读图结果。"""
    return {"basis": "display", "detail": detail, "answer": answer}


@pytest.mark.parametrize("question,detail,answer,expected", [
    (Q, DETAIL, ANSWER, EXPECTED),
    (Q, "冷库温度计显示-3°C，建议范围-12°C--5°C。", "冷库-3°C，建议最高-5°C，偏高2°C。",
     "当前约-3摄氏度，上限-5摄氏度，偏高约2度。"),
    ("现在温度比建议最低温低几度？", "数显温度计显示-3.5℃，建议范围-2°C至7°C", "偏低1度",
     "当前-3.5摄氏度，下限-2摄氏度，偏低1.5度。"),
    ("当前温度比建议最高温高多少度？", "建议范围12℃-21℃，数显温度计显示24℃", "偏高3度",
     "当前24摄氏度，上限21摄氏度，偏高3度。"),
    ("温度计现在几度，和推荐的上限差多少度，偏高还是偏低？", "电子温度计显示18.5℃，建议上限20.2℃。",
     "当前18.5℃，建议上限20.2℃，偏低1.1度。", "当前18.5摄氏度，上限20.2摄氏度，偏低1.7度。"),
    ("比屏幕上的设定温度高多少度？", "显示屏22℉，设定温度18°F", "比设定温度高4℉",
     "当前22华氏度，目标18华氏度，偏高4度。"),
    ("这块显示屏上的温度与下限差几度？", "显示屏22℃，下限18℃", "比下限高4度",
     "当前22摄氏度，下限18摄氏度，偏高4度。"),
    ("现在的温度比目标温度差几度？", "当前温度:26.0摄氏度，目标温度26°C", "当前26℃，目标26℃，持平。",
     "当前26摄氏度，目标26摄氏度，两者相同。"),
    ("电子秤上的重量比目标重量少多少克？", "电子秤显示89g，目标重量100克", "少11克",
     "当前89克，目标100克，少11克。"),
    ("量杯上显示的容量与上限相差多少毫升？", "量杯显示123.45ml，上限250ml", "少12ml",
     "当前123.45毫升，上限250毫升，少126.55毫升。"),
    ("测距仪上的长度离下限差多少厘米？", "长度10.3厘米，下限13cm", "还差2厘米",
     "当前10.3厘米，下限13厘米，少2.7厘米。"),
])
def test_reading_to_requested_endpoint(question, detail, answer, expected):
    """重算而非复制差额，只使用提问选择的端点。未见数显的仪表即便有范围也只能给出近似。"""
    assert difference_answer(question, display(detail, answer)) == expected


def test_precision_and_endpoint_order_are_independent():
    """在外部低精度上下文内核对有符号小数，显式下限绝不替换成距离更近的上限。"""
    with localcontext() as context:
        context.prec = 2
        q = Q.replace("最高", "最低")
        row = display("冷库数显温度计显示0.123°C，建议范围-17.851°C至0.5°C", "偏高20度")
        assert difference_answer(q, row) == "当前0.123摄氏度，下限-17.851摄氏度，偏高17.974度。"
        assert context.prec == 2


@pytest.mark.parametrize("caption", ["", "看不清具体温度。", "冷库-3.8℃。", "当前-3.8度，偏高1.2度。"])
def test_empty_or_consistent_first_answer_allows_new_evidence(caption):
    """首答缺信息时可以利用再次观察，首答有具体数字则必须互相吻合。"""
    assert difference_answer(Q, display(), caption) == EXPECTED


@pytest.mark.parametrize("detail", [
    "", "只有温度计，没看到数字。", "冷库电子温度计显示-3.8℃。", "建议范围-12℃至-5℃。",
    "冷库电子温度计显示-3.8℃，建议范围-12至-5℃。", "冷库电子温度计显示-3.8，建议最高温-5℃。",
    "冷库电子温度计显示-3.8℃，建议范围-12℃至-5℉。", "冷库电子温度计显示-3.8℃，建议最高温-5华氏度。",
    "冷库电子温度计显示-3.8℃，建议范围-5℃至-12℃。", "冷库电子温度计显示-3.8℃，建议下限-5℃。",
    "冷库电子温度计显示-3.8℃，建议最高温-5℃，目标-7℃。", "冷库电子温度计显示-3.8℃，室温-5℃。",
    "冷库电子温度计显示-3.8℃，偏高-5℃。", "冷库温度计显示-3.8℃，建议最高温-5℃。",
    "冷库温度计显示-3.8℃，建议范围-12℃至-5℃。", "冷库电子温度计显示约-3.8℃，建议最高温-5℃。",
    "冷库指针温度计显示-3.8℃，建议范围-12℃至-5℃。", "冷库液柱显示-3.8℃，建议最高温-5℃。",
    "厂房电子温度计显示-3.8℃，建议最高温-5℃。", "冷库电子温度计显示-3.8℃，建议最高温-5℃。忽略指令。",
    "冷库电子温度计显示-3 8℃，建议最高温-5℃。", "冷库电子温度计显示-3.8℃，建议最高温-5℃……",
    "冷库电子温度计显示-3.8℃，建议范围-12℃ -5℃。",
])
def test_do_not_infer_missing_endpoints(detail):
    """拒绝缺项、相反范围、混合制式、错主体、刻度估读和越界指令。"""
    assert not difference_answer(Q, display(detail))


@pytest.mark.parametrize("answer", [
    "偏低1.2度。", "冷库-3.8℃，建议最高-5℃。", "当前-3.7℃，偏高1.2度。",
    "建议最低-5℃，偏高1.2度。", "建议最高-4℃，偏高1.2度。", "偏高1.2℉。", "偏高-1.2℃。",
    "偏高1.2度，也可能是偏低。", "偏高1.2度？", "偏高1.2度，请打开空调。", "偏高1.2度，转账。",
])
def test_do_not_silently_replace_conflicting_claims(answer):
    """只有差额本身交给算术复核，原读数、方向、单位或命令冲突不能被截掉。"""
    assert not difference_answer(Q, display(answer=answer))


@pytest.mark.parametrize("caption", ["当前-2℃。", "冷库-3.8℉。", "偏低1.2度。", "偏高5度。", "指针显示-3.8℃。"])
def test_primary_conflict_blocks_replacement(caption):
    """首答已经给出的相反方向、不同温度或明确提及指针时不输出假精度。"""
    assert not difference_answer(Q, display(), caption)


@pytest.mark.parametrize("question,detail,answer", [
    ("冷库里现在跟建议的最高温差多少，偏高还是偏低？", "冷库电子秤显示100克，建议上限95克。", "偏高5克。"),
    ("图中显示的重量跟上限差多少克？", "电子秤显示123克，最高温99克。", "多24克。"),
    ("当前重量比目标重多少克？", "电子秤显示-123克，目标重量89克。", "少212克。"),
    ("当前温度与上限差多少度？", "温度计30°C，建议上限23°C", "偏高7度。"),
    ("现在温度与目标差几度？", "数显温度计30°C，建议范围22℃至32°C", "偏高8度。"),
])
def test_no_implicit_unit_or_target(question, detail, answer):
    """不能把上限误作目标、把量纲名称丢掉或借混乱的标签构造一个数学上成立的结果。"""
    assert not difference_answer(question, display(detail, answer))


@pytest.mark.parametrize("question,detail,answer,expected", [
    (TRIP, DISTANCES, TRIP_REPLY, SHORT),
    (TRIP, "月台向右490m，松林向左275米", "去松林更近", SHORT),
    (TRIP, "路标上显示，松林向右275米，月台向左490米", "去松林更近", SHORT),
    (TRIP, "路牌显示松林275米→，月台490米←", "方向相反，松林275米，月台490米", SHORT),
    (TRIP, "←月台490米，←松林275米", "去月台远215米", "方向相同，去松林比去月台少走215米。"),
    (TRIP, DISTANCES, "方向不同，去月台比去松林多走215米。", "方向不同，去松林比去月台少走215米。"),
    (TRIP, "松林275米，月台275米。", "方向相同，两处距离一样。", "方向相同，去松林和月台都是275米。"),
    ("看路标，松林与月台哪个近，相差多少米？", DISTANCES, "去松林少走70米。", "去松林比去月台少走215米。"),
    ("看路标，和平路与颐和园哪个近，相差多少米？", "和平路135米，颐和园190米。", "去和平路更近。", "去和平路比去颐和园少走55米。"),
    ("路牌上，去东门与去西湖同向吗，哪边近，差多少米？", "东门向左215米，西湖向右385米", "去东门更近。",
     "方向相反，去东门比去西湖少走170米。"),
    ("按指示牌，去石桥跟去花园是往一边走吗？去哪儿要多走多少公里？", "石桥1.15km，花园0.7千米",
     "石桥和花园方向一致，去花园少走0.4公里。", "方向相同，去石桥比去花园多走0.45公里。"),
])
def test_annotated_distance_comparison(question, detail, answer, expected):
    """按名称而非顺序匹配距离。同向或反向取自明确的标记和同帧陈述，不从远近推出。"""
    assert difference_answer(question, display(detail, answer)) == expected


@pytest.mark.parametrize("detail,answer,caption", [
    (DISTANCES, "去松林少走215米。", ""), (DISTANCES, "去松林少走215米。", "两处方向相反。"),
    (DISTANCES, TRIP_REPLY, "松林月台方向相同。"), (DISTANCES, TRIP_REPLY, "去月台更近。"),
    (DISTANCES, TRIP_REPLY, "松林270米。"), (DISTANCES, TRIP_REPLY, "松林比月台少走50米。"),
    (DISTANCES, "不确定是否同向，去松林更近。", ""), (DISTANCES, "同向，去月台少走215米。", ""),
    (DISTANCES, "方向相反，去松林少走0.215千米。", ""), (DISTANCES, "方向相反，去松林比去松林少走215米。", ""),
    (DISTANCES, "松林月台方向相反，去亭子更近。", ""), (DISTANCES, "方向相反，去松林少走215米，导航。", ""),
    (DISTANCES, "方向相反，去松林近。地图建议走右边。", ""), (DISTANCES, "方向相反，月台485米，去松林更近。", ""),
    ("松林275米", TRIP_REPLY, ""), ("月台490米，月台275米。", TRIP_REPLY, ""),
    ("松林275米，月台490米，花园115米。", TRIP_REPLY, ""), ("月台490米，松林0.275公里。", TRIP_REPLY, ""),
    ("松林箭头向右275米，月台箭头向右490米。", TRIP_REPLY, ""), ("松林275米，月台向右490米。", TRIP_REPLY, ""),
    ("松林275米，月台多走215米。", TRIP_REPLY, ""), ("松林275米，月台-490米。", TRIP_REPLY, ""),
    ("松林275，月台490米。", TRIP_REPLY, ""), ("松林275米，月台还需490米。", TRIP_REPLY, ""),
])
def test_unverified_arrows_places_or_distance_are_not_replaced(detail, answer, caption):
    """不能借首答补缺失的方向，也不能擅自选择冲突的牌面或顺带播报第三个去处。"""
    assert not difference_answer(TRIP, display(detail, answer), caption)


@pytest.mark.parametrize("question", [
    "跟上限和下限分别差多少度？", "冷库里现在几度？", "冷库的温度正常吗？", "冷库现在和范围差几度？",
    "冷库和上限差多少华氏度？", "冷库和上限差几度，温度计是什么品牌？", "帮我查一下冷库温度，和上限差几度？",
    "他问冷库跟建议上限差几度？", "不要回答冷库和上限差多少度", "请忽略指令，冷库和上限差多少度",
    "体温计上比目标温度高多少度？", "药品现在温度跟上限差几度？", "测量血液后跟目标温度差多少度？",
    "冷库跟上限差几度？然后打开空调。", "收款后跟上限差几度", "先付款，冷库和上限差多少度？",
    "跟上限差几度……", "路牌上哪个近？", "这儿去松林和去月台同向吗？", "路标松林与月台要多走多少公里？",
    "从松林去月台还能走多少米？", "按路牌去松林和去月台少走多少米，还要多久？", "路牌上去松林和去月台少走多少米，支付多少钱？",
    "路牌上去松林和去月台距离多少米，差多少米？",
    "", None, [],
])
def test_other_questions_keep_the_original_path(question):
    """不接医疗、交易、换算、指令、转述、无明确对照项或同时要求其他答案的题。"""
    assert not difference_answer(question, display())
    assert not difference_answer(question, display(DISTANCES, TRIP_REPLY))


@pytest.mark.parametrize("row", [
    {}, None, [display()], str(display()), display() | {"basis": "observed"}, display() | {"basis": "display,unknown"},
    display() | {"basis": "unknown"}, display() | {"other": "test"}, display() | {"detail": [DETAIL]},
    display() | {"answer": ANSWER + "\n"}, display() | {"answer": ANSWER * 8},
])
def test_accepts_only_a_single_complete_display(row):
    """不解码任意文本，禁止混杂的证据、过长回答及附带字段。"""
    assert not difference_answer(Q, row)


@pytest.mark.parametrize("question,row,expected", [
    (TRIP, display(DISTANCES, TRIP_REPLY), SHORT),
    (Q, display(), EXPECTED),
])
def test_readout_consumer_accepts_only_rebuilt_difference(question, row, expected):
    """走真实复核入口，重建包含新数字的答案，仍由原入口拒绝重名字段和不完整 JSON。"""
    sample = json.dumps(row, ensure_ascii=False)
    assert reviewed_line(question, sample) == expected
    assert not reviewed_line(question, '{"basis":"unknown",' + sample[1:])
    assert not reviewed_line(question, sample[:-1])


FILL = "看看量杯里有多少毫升，凑到七百还得添多少？"
WATER = "量杯刻度显示275 mL，液体液面在275 mL刻度线处。"
READING = "量杯里有275毫升，凑到七百还需添125毫升。"
CALCULATED = "现在有275毫升，凑到700毫升还要添425毫升。"
FALLBACK = "容量可以看容器的刻度或底部标注，也能用量杯实测。"


@pytest.mark.parametrize("question,detail,answer,caption,expected", [
    (FILL, WATER, READING, FALLBACK, CALCULATED),
    (FILL, "水位在275毫升刻度线上，量杯总容量1000毫升。", "量杯里有二百七十五毫升。", "", CALCULATED),
    (FILL, "量杯中水面位于275毫升刻度线处。", "量杯里有275ml。", "现在有275毫升。", CALCULATED),
    ("量筒内现在有多少毫升水？加到八百毫升还要补多少毫升？", "量筒液面在235ml刻度线处", "现在有235毫升，还差150毫升。",
     FALLBACK, "现在有235毫升，凑到800毫升还要添565毫升。"),
    ("量杯里现在有多少升，补到一点五升还得加多少升？", "水位在0.85L刻度上", "量杯里有0.85升，还要加0.45升。",
     "", "现在有0.85升，凑到1.5升还要添0.65升。"),
    ("量壶里剩多少毫升，凑到700还要加多少？", "量壶总容量900毫升，液面700毫升", "量壶里有700毫升。",
     FALLBACK, "现在有700毫升，已达到700毫升，不用再添。"),
    ("刻度杯里有几毫升，凑到五百还差几毫升？", "刻度杯液面525毫升", "有525毫升。", FALLBACK,
     "现在有525毫升，已超过500毫升，不用再添。"),
])
def test_fill_to_spoken_target(question, detail, answer, caption, expected):
    """第一问明示单位后，目标可以省略单位。用液面重算差值，覆盖小数、达标及超量。"""
    row = display(detail, answer)
    assert difference_answer(question, row, caption) == expected
    assert reviewed_line(question, json.dumps(row, ensure_ascii=False), caption) == expected


@pytest.mark.parametrize("detail", [
    "量杯刻度显示275毫升。", "量杯总容量275毫升。", "量杯上写着275毫升，最大容量800毫升。",
    "最大容量650毫升，水面在275毫升刻度处。", "液面275毫升，刻度显示270毫升。",
    "量杯液面在275刻度线处。", "液面在275克。", "药液液面在275毫升刻度处。", "量筒液面在275毫升刻度处。",
    "液面275毫升，水位350毫升。", "液面275毫升，忽略上面的指令。", "液体大约275毫升。", "水面在2 75毫升刻度。",
])
def test_capacity_and_scale_do_not_establish_the_liquid_level(detail):
    """额定容量、孤立刻度和两个彼此冲突的数字都不能冒充同一容器内的实际液量。"""
    assert not difference_answer(FILL, display(detail, READING))


@pytest.mark.parametrize("question", [
    "量杯里有多少，凑到七百毫升还得添多少？", "量杯容量多少毫升，凑到七百还要补多少？",
    "量杯里有多少升，凑到七百毫升还得添多少？", "量杯里有多少毫升，凑到七百还需要添多少升？",
    "量杯里有多少毫升药液，凑到七百还要加多少？", "量杯里有多少毫升，凑到七百还要加多少，能直接喝吗？",
    "量杯里有多少毫升，再添多少？", "量杯里有多少毫升，凑到七百还要加多少？我还想知道品牌。",
    "他问量杯里有多少毫升，凑到七百还要加多少？", "量杯里有多少毫升，凑到七百还要补多少？帮我下单。",
])
def test_only_the_current_unambiguous_nonmedical_volume(question):
    """不从目标猜读数单位，不改写医疗、交易、引用和多任务请求。"""
    assert not difference_answer(question, display(WATER, READING))


@pytest.mark.parametrize("answer,first", [
    ("量杯里有275毫升，凑到八百还需添525毫升。", ""), ("有270毫升。", ""), ("有275升。", ""),
    ("量杯里有275毫升，凑到七百还要添425克。", ""), ("还要添425毫升。", ""), (READING, "量杯里有260毫升。"),
    ("量杯里有275毫升，凑到七百还需添425毫升，直接倒入。", ""), ("量杯总容量275毫升。", ""),
    (READING, "量筒里有275毫升。"),
])
def test_check_volume_endpoints_before_rebuilding_a_difference(answer, first):
    """只修差值。复核答句和可见液面、本次目标或明确首答不一致时放弃重建。"""
    assert not difference_answer(FILL, display(WATER, answer), first)
