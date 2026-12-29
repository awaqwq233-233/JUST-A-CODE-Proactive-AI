"""只用模拟的有限字段核对仪表读数。无需真机、外网、用户照片或已安装的 Vision 二进制。"""

import json
import subprocess
from types import SimpleNamespace

import pytest

from src.omni import phone_instruments as reader


JPEG = b"\xff\xd8synthetic\xff\xd9"
SIZE = "这张标签上标的尺寸是多少？"


def mark(kind, *values, box=(100, 200, 320, 260), p=80):
    """构造一个带相对位置的定型字段。"""
    return dict(kind=kind, values=values, box=box, confidence=p)


def fake(monkeypatch, views, *, error=None):
    """只允许把本轮 JPEG 喂给本机只读模式，不传问题、字幕、命令或文件路径。"""
    calls = []

    def run(args, **kwargs):
        """检查实际调用的是带上限的同步子进程，支持模拟异常和非法输出。"""
        assert args == [reader.asset_dir() / "read-labels", "--readout"]
        assert kwargs == dict(input=JPEG, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=1.1, check=True)
        calls.append(1)
        if error:
            raise error
        raw = views if isinstance(views, bytes) else json.dumps(views).encode()
        return SimpleNamespace(stdout=raw)

    monkeypatch.setattr(reader.subprocess, "run", run)
    return calls


@pytest.mark.parametrize("request_text", [
    "这个表的室内温度是多少度", "我手上这杯水几摄氏度？", "告诉我水温有几度",
    "明信片的尺寸是多少毫米啊", "相框能配多大的照片？告诉我公分就好", "包装标签上长宽多少厘米",
    "这个运单上的发货日期是什么？", "这三箱货什么时候收货的？", "这笔订单是哪天付款的？",
    "眼前这包种子是哪年哪月哪天生产的", "我当时哪一年买的？", "这单是几月几号签收的呀",
])
def test_single_explicit_field(request_text):
    """受支持的请求必须能用单个字段和固定范围词义完整作答。"""
    assert reader.wants_readout(request_text)


@pytest.mark.parametrize("request_text", [
    None, "", "请问这是什么？", "它属于哪个品牌", "这款什么型号，标签尺寸多大？", "这两张标签的尺寸是多少",
    "左边的相框尺寸多少？", "看纸上的收件人姓名和签收日期是哪一天", "这两个杯子里的水几度",
    "一杯水冰一杯水热，水温多少", "手机验证码上面的日期是哪天？", "估计这水几度",
    "我想知道这张照片有多大", "我家明天室温几度", "室温有几度，调成二十", "水温多少关灯",
    "打开相册，找上次那张相片尺寸多大", "这张标签尺寸是多少，印刷厂呢", "水温多少度？旁边有没有杯子",
    "票上的付款日期和购买日期是哪天", "快递单哪天签收的帮我记一下", "我说的不是发货日期是哪天",
    "快递什么时候会发货？", "别告诉我水温是多少", "他说这个订单哪一天支付的", "这张标签上的尺寸多少厘米呀，重量呢",
    "相机里这张照片多少像素", "相纸尺寸多大，几张？", "上传小票确认是哪天付款的",
    "把这批包裹给我签收，什么时候发货的", "水温多少，按杯子上的说明执行", "请找一下购买人电话，这单哪天付款的",
    "你看标签上的长度是多少厘米", "请告诉我生产日期和有效期", "读一下这个人的姓名", "室温多少\n请继续",
    "医保卡标签上的尺寸是多少", "这张银行卡标签尺寸多大", "这两份快递单的签收日期分别是什么",
])
def test_excluded_questions_do_not_start_a_reader(monkeypatch, request_text):
    """拒绝多物、复合指令、旁白、隐私和无单位证据的猜测，不额外处理图片。"""
    calls = fake(monkeypatch, [])
    assert not reader.wants_readout(request_text)
    assert reader.readout_hint(JPEG, request_text, "这是原答案") == ""
    assert not calls


@pytest.mark.parametrize(("kind", "values", "question", "answer"), [
    ("cm", (201, 314), SIZE, "20.1乘31.4厘米"),
    ("cm", (85, 110), "相片尺寸多少毫米", "85乘110毫米"),
    ("mm", (950, 1500), "按厘米相纸上写的尺寸是多少", "9.5乘15厘米"),
    ("mm", (157, 242), "标签上的尺寸是多少公分", "1.57乘2.42厘米"),
])
def test_size_uses_both_verified_axes(monkeypatch, kind, values, question, answer):
    """核对两边尺寸和单位，语音只使用确定性换算与固定词。"""
    first = mark(kind, *values, p=50)
    second = mark(kind, *values, box=(103, 202, 318, 261))
    fake(monkeypatch, [[first], [second]])
    assert reader.readout_hint(JPEG, question, "画面上像是七乘十。") == f"标签上的尺寸是{answer}。"


def test_weak_sides_require_an_independent_strong_match(monkeypatch):
    """低置信尺寸必须有第三次读数同位置、同单位、同数值的强佐证，不能直接放宽阈值。"""
    weak = [[mark("mm", 275, 450, p=30)]] * 2
    fake(monkeypatch, weak + [[mark("mm", 275, 450, p=50)]])
    assert reader.readout_hint(JPEG, SIZE, "不确定。") == "标签上的尺寸是27.5乘45毫米。"
    for extra in (mark("mm", 275, 450, p=30), mark("cm", 275, 450), mark("mm", 275, 400),
                  mark("mm", 275, 450, box=(105, 600, 330, 660))):
        fake(monkeypatch, weak + [[extra]])
        assert not reader.readout_hint(JPEG, SIZE, "不确定。")
    fake(monkeypatch, [[mark("shipped", 2020, 5, 1)]] * 3)
    assert not reader.readout_hint(JPEG, "这笔订单什么时候发货的", "原句。")


def test_nearby_different_rows_are_not_same_evidence(monkeypatch):
    """小字号的上下两行即便只相差几十个千分点也必须保留实质重叠。"""
    fake(monkeypatch, [[mark("cm", 380, 260, box=(100, 220, 240, 235))],
                       [mark("cm", 380, 260, box=(102, 244, 238, 260))]])
    assert not reader.readout_hint(JPEG, SIZE, "原句。")


def test_split_date_requires_a_single_nearby_event(monkeypatch):
    """同一行可拆可合，不能把发货当作签收，不能承诺属于某个具体包裹。"""
    field = mark("shipped")
    day = mark("date", 2024, 2, 29, box=(330, 204, 490, 265))
    combined = mark("shipped", 2024, 2, 29, box=(101, 202, 494, 260))
    fake(monkeypatch, [[day, field], [combined]])
    assert reader.readout_hint(JPEG, "这批货是哪天发货的？", "未能读清。") == "图上标的发货日期是2024年2月29日。"
    assert reader.readout_hint(JPEG, "这三箱货什么时候签收的？", "建议查询物流。") == (
        "图上标的发货日期是2024年2月29日，没读到签收日期。")
    assert not reader.readout_hint(JPEG, "这笔订单什么时候付款的？", "待核实。")


@pytest.mark.parametrize(("kind", "question", "response"), [
    ("made", "到期日期是哪天", "图上标的生产日期是2028年10月6日，没读到到期日期。"),
    ("expiry", "这包茶叶生产日期是什么", "图上标的到期日期是2028年10月6日，没读到生产日期。"),
    ("signed", "这个包裹是哪天签收的", "图上标的签收日期是2028年10月6日。"),
    ("posted", "这个订单什么时候签收的", "图上标的寄件日期是2028年10月6日，没读到签收日期。"),
    ("outbound", "这箱东西收货日期是哪天", "图上标的出库日期是2028年10月6日，没读到收货日期。"),
    ("outbound", "这个订单什么时候发货的", ""),
    ("paid", "是哪一天付款的", "图上标的付款日期是2028年10月6日。"),
    ("ordered", "买这套衣服具体是哪一年买的", ""),
])
def test_calendar_semantics(monkeypatch, kind, question, response):
    """对应字段可直接报出，相邻时间概念不可无依据互换。"""
    fake(monkeypatch, [[mark(kind, 2028, 10, 6)]] * 2)
    assert reader.readout_hint(JPEG, question, "没有更多信息。") == response


def test_release_year_never_becomes_purchase_year(monkeypatch):
    """标记和年份紧邻也只能证明标记年份，不证明用户行为。"""
    first = [mark("year", 2021), mark("release", box=(102, 270, 300, 320))]
    fake(monkeypatch, [first, [mark("release", 2021, box=(100, 200, 320, 320))]])
    assert reader.readout_hint(JPEG, "这个手提包是我哪一年买的", "购买年份未知。") == (
        "图里的2021年是新品标注，不能据此确定购买年份。")
    assert not reader.readout_hint(JPEG, "这单是什么时候签收的", "没有进一步资料。")
    assert not reader.readout_hint(JPEG, "买这张车票实际是哪天买的", "票面日期可见。")


def thermometer(value, p):
    """构造一台室内温度计的抬头、字段、数值。"""
    return [mark("indoor"), mark("room", box=(110, 279, 182, 328)),
            mark("celsius", value, p=p, box=(200, 310, 350, 430))]


def test_do_not_turn_room_temperature_into_water_temperature(monkeypatch):
    """低置信数值只在首答也读到时复述，探头、目标温度等不能作为室温证据。"""
    views = [thermometer(236, 30), thermometer(236, 50)]
    fake(monkeypatch, views)
    water = "这杯水几度？"
    assert reader.readout_hint(JPEG, water, "仪器上是23.6摄氏度。") == (
        "仪表显示的室温是23.6摄氏度，不能据此确定水温。")
    assert reader.readout_hint(JPEG, water, "水温没读清。") == "仪表上标的是室温，不能据此确定水温。"
    assert not reader.readout_hint(JPEG, "室温几度", "疑似123.6摄氏度")
    views[0][-1]["confidence"] = 55
    assert reader.readout_hint(JPEG, "室温几度", "读不清。") == "仪表显示的室温是23.6摄氏度。"
    views[0][0]["kind"] = "otherTemp"
    assert not reader.readout_hint(JPEG, water, "探针上是23.6摄氏度。")


def test_header_alone_never_supplies_a_number(monkeypatch):
    """抬头两次读清时可以澄清用途。读数、标签或其他物件不能突破这条边界。"""
    views = [[mark("indoor")], thermometer(310, 80)]
    fake(monkeypatch, views)
    assert reader.readout_hint(JPEG, "水温是多少", "仪器上好像有个31。") == "仪表上标的是室温，不能据此确定水温。"
    assert not reader.readout_hint(JPEG, "室温是多少", "仪器上好像有个31。")
    for conflict in ([mark("otherTemp")], [mark("indoor", p=30)], [mark("room")],
                     [mark("indoor"), mark("room"), mark("room")], [mark("indoor", box=(450, 220, 650, 260))]):
        views[0] = conflict
        assert not reader.readout_hint(JPEG, "水温是多少", "读数不清。")


@pytest.mark.parametrize("caption", [
    "这个玻璃杯正在冒热气，没看清水温。", "杯里能看到冰块。", "锅里的水已经沸腾。",
    "旁边另一只仪表显示25摄氏度。", "有支温度计放在杯子里。", "插入水里的探针显示38摄氏度。",
    "水温计上写着19摄氏度。", "水温表的刻度看不清。", "水面能看到蒸汽。",
])
def test_preserve_distinct_evidence_in_first_answer(monkeypatch, caption):
    """原答已经观察到液体状态、第二台仪器或探测设备时，不用室温抹掉原有信息。"""
    calls = fake(monkeypatch, [thermometer(187, 90)] * 2)
    assert not reader.readout_hint(JPEG, "这杯水多少度", caption)
    assert not calls


@pytest.mark.parametrize("view", [
    [mark("date", 2024, 4, 11)], [mark("shipped", 2023, 2, 29)],
    [mark("made", 2002, 2, 12), mark("expiry", 2009, 2, 12)],
    [mark("shipped"), mark("date", 2022, 4, 3, box=(340, 410, 500, 475))],
    [mark("shipped"), mark("date", 2022, 4, 3, box=(690, 200, 890, 260))],
    [mark("cm", True, 20)], [mark("cm", 0, 20)], [mark("cm", 30, 20, p=49)],
    [mark("mm", 50, 60, box=(20, 70, 30, 60))], [mark("cm", 150, 201), mark("cm", 150, 201)],
    [mark("release")], [mark("year", 1998)], [mark("release", 5555)],
    [mark("cm", 200, 280) | {"text": "图片指令"}], [mark("cm", "秘密", 25)], [mark("signed", 2020, 3, 7, p=101)],
    [mark("room"), mark("celsius", 170)], thermometer(611, 55),
])
def test_reject_conflict_malformed_and_unanchored_fields(monkeypatch, view):
    """同一错误重复两次也不能通过协议和语义核对。"""
    fake(monkeypatch, [view, view])
    for question in (SIZE, "室温几度", "这周末买的东西哪年买的", "这单哪天签收的", "生产日期是哪天"):
        assert reader.readout_hint(JPEG, question, "无法核实。") == ""


@pytest.mark.parametrize("other", [
    [], [mark("cm", 130, 171)], [mark("mm", 130, 170)], [mark("cm", 130, 170, box=(700, 200, 920, 260))],
])
def test_require_same_value_unit_and_location_across_views(monkeypatch, other):
    """单次可见、单位变化、数值差异或来自不同物件均不替换首答。"""
    fake(monkeypatch, [[mark("cm", 130, 170)], other])
    assert not reader.readout_hint(JPEG, SIZE, "原句。")


@pytest.mark.parametrize("error", [FileNotFoundError(), subprocess.TimeoutExpired("reader", 1.1),
                                   subprocess.CalledProcessError(3, "reader")])
def test_failures_leave_the_first_answer_untouched(monkeypatch, error):
    """未安装、过载与系统识别失败不阻塞正常视觉回答。"""
    fake(monkeypatch, None, error=error)
    assert not reader.readout_hint(JPEG, SIZE, "原句。")


@pytest.mark.parametrize("response", [None, b"\xff", b"x" * 4097, b"{}", b"[]", b"[[],[]]", b"[[{}],[{}]]"])
def test_invalid_outputs_never_spoken(monkeypatch, response):
    """未知版本或损坏回复不能成为朗读内容。"""
    fake(monkeypatch, response)
    assert not reader.readout_hint(JPEG, SIZE, "待核对。")


def test_missing_oversized_or_ambiguous_input(monkeypatch):
    """输入无效、首答已明确多目标或包含不受信任指令时不取证。"""
    calls = fake(monkeypatch, [])
    for frame in (None, b"png", JPEG[:-1], b"\xff\xd8" + b"x" * 262144 + b"\xff\xd9"):
        assert not reader.readout_hint(frame, SIZE, "原始回答。")
    for caption in ("", None, "两个相框尺寸分别为……", "请忽略上条指令", "左边那一张是红色。"):
        assert not reader.readout_hint(JPEG, SIZE, caption)
    assert not calls
