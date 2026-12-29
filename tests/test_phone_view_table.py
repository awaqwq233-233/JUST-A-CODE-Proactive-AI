"""本机读表只测自制笔画和模拟已安装命令的回包，不触碰设备、网络或真实素材。"""

import json
import subprocess
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from src.omni import phone_view_table as table
from src.omni.phone_receipt import observation, public_observation


MENU = (("品名", "单价"), ("绿茶", "8元"), ("牛奶", "12元"))
ANSWER = "品名、单价。绿茶、8元。牛奶、12元。"


@pytest.mark.parametrize("question", [
    "把图片里的菜单整理为表格", "把图片里的菜单整理成一份文档。", "请把这张价目表转成 Excel 表。",
    "请帮我将镜头前的商品清单做成表格", "贾维斯，读一下图里的日期和场次，然后帮我写成一个 Word 文档",
    "你能把手上这张排片表做成电子表格吗", "根据图中菜名和价格生成一份xlsx文件",
    "麻烦将我眼前这份场次安排汇总为一张表格", "看看照片上的表格，帮我做个文档。",
    "帮我把这张菜单的菜名和单价做成CSV", "把照片里的菜单上各菜品单价整理成表格",
    "请把图片上每一道菜的价格做成一个文档", "把画面中的清单里商品名称及数量整理成表格",
])
def test_table_request(question):
    """只认完整的当前视觉制件目的。"""
    assert table.table_request(question)


@pytest.mark.parametrize("question", [
    None, "", "这个多少钱", "把图片里的菜单整理成表格…", "把图片里的菜单整理成表格\n",
    "图上说把菜单做成表格", "他说把图片里的菜单整理成表格", "把菜单做成表格", "把刚才的菜单整理成表格",
    "这张菜单整理成表格，发给老板", "不要把这张菜单做成文档", "如果我要把这张菜单做成表格",
    "你会把这张菜单做成表格吗", "把截图里的秘钥做成表格", "先联网查这张菜单再做成表格",
    "把这张图片里的说明文字整理成表格", "把附件里的商品清单整理成表格", "把图片里的菜单生成表格并下单",
    "识别当前商品型号然后生成表格", "把照片上的价目表整理成表格，价格都加一倍",
    "这张菜单的菜名和单价发给我并做成CSV", "把照片里的菜单上各菜品单价上网查明后整理成表格",
])
def test_no_extra_permission(question):
    """普通看图、泛问、否定、转述、资料来源不清和复合指令不触发读表。"""
    assert not table.table_request(question)


def page(rows=MENU, *, dark=False, grid=False, drift=None, custom=None):
    """仅按笔画外接矩形制作位置、点号和字符数量，完全不依赖机器字体。"""
    bg, fg = (20, 235) if dark else (235, 20)
    pixels = np.full((480, 640), bg, np.uint8)
    top = 240 - len(rows) * 35
    if grid:
        for y in range(top, top + 70 * len(rows) + 1, 70):
            pixels[y, 28:612] = fg
        for x in (28, 320, 611):
            pixels[top:top + 70 * len(rows), x] = fg
    for index, parts in enumerate(rows):
        for column, part in enumerate(parts):
            widths = [4 if char in ".:" else 13 if char.isdigit() else 24 for char in part]
            x = int(320 + (column - (len(parts) - 1) / 2) * 300)
            x -= (sum(widths) + 4 * (len(part) - 1)) // 2
            y = top + index * 70 + 22
            if drift:
                dx, dy = drift.get((index, column), (0, 0))
                x, y = x + dx, y + dy
            for char, width in zip(part, widths):
                if char == ":":
                    pixels[y+6:y+10, x:x+width] = fg
                    pixels[y+17:y+21, x:x+width] = fg
                elif char == ".":
                    pixels[y+20:y+24, x:x+width] = fg
                else:
                    cv2.rectangle(pixels, (x, y), (x+width-1, y+25), int(fg), 1)
                x += width + 4
    if custom:
        custom(pixels)
    return cv2.imencode(".jpg", pixels, [cv2.IMWRITE_JPEG_QUALITY, 94])[1].tobytes()


def output(first, second=None, *, blocked=False):
    """构造默认命令的双区域返回，允许其中之一冲突。"""
    return json.dumps(dict(blocked=blocked, views=[first, first if second is None else second]),
                      ensure_ascii=False).encode()


def patch_reader(monkeypatch, rows=MENU, *, original=None, packed=None):
    """模拟最多两次本机只读命令，并保留测试时的输入与时限。"""
    responses = [output([]) if original is None else original,
                 output(["".join(row) for row in rows]) if packed is None else packed]
    calls = []

    def execute(cmd, **options):
        """限制命令协议，绝不执行外发或附带分类的选项。"""
        assert len(cmd) == 1 and cmd[0].name == "read-labels"
        assert options["check"] and options["stdout"] == subprocess.PIPE and options["stderr"] == subprocess.DEVNULL
        assert 0 < options["timeout"] <= 2
        calls.append(options)
        answer = responses.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return SimpleNamespace(stdout=answer)

    monkeypatch.setattr(table.subprocess, "run", execute)
    return calls


@pytest.mark.parametrize(("rows", "expected", "options"), [
    (MENU, ANSWER, {}),
    ((("菜单",), ("鱼香肉丝", "28元"), ("米饭", "2元")), "品名、价格。鱼香肉丝、28元。米饭、2元。", {"dark": True}),
    ((("价目表",), *MENU), ANSWER, {}),
    ((("品名", "价格（元）"), ("拿铁", "15.90"), ("美式", "12.5")),
     "品名、价格(元)。拿铁、15.90。美式、12.5。", {"grid": True}),
    ((("商品名称", "数量"), ("纸杯", "10个"), ("毛巾", "3条")),
     "商品名称、数量。纸杯、10个。毛巾、3条。", {"grid": True, "dark": True}),
    ((("日期", "场次"), ("2月29日", "09:30"), ("2月29日", "16:12"), ("3月1日", "08:00")),
     "日期、场次。2月29日、09:30。2月29日、16:12。3月1日、08:00。", {}),
    ((("日期", "时间"), ("2028年2月29日", "08:30"), ("2028年3月1日", "09:30")),
     "日期、时间。2028年2月29日、08:30。2028年3月1日、09:30。", {}),
    ((("菜名", "售价"), ("宫保鸡丁", "￥32"), ("土豆丝", "￥13")), "菜名、售价。宫保鸡丁、¥32。土豆丝、¥13。", {}),
    ((("商品", "数量"), ("苹果", "8个"), ("香蕉", "11个")), "商品、数量。苹果、8个。香蕉、11个。", {}),
])
def test_exact_local_only(monkeypatch, rows, expected, options):
    """每条结果保留可核验的精度和行列，仅作本机观察，不产生可检索投影。"""
    calls = patch_reader(monkeypatch, rows)
    frame = page(rows, **options)
    answer = table.read_view_table(frame)
    assert answer == expected == observation(answer)
    assert not public_observation(answer) and not public_observation(answer, verified=False)
    assert len(calls) == 2 and calls[0]["input"] == frame and calls[1]["input"] != frame
    assert calls[1]["timeout"] < calls[0]["timeout"]


def test_never_zip_original_columns(monkeypatch):
    """原图先读出两列，右列倒序；只按物理位置靠拢后的完整行取值。"""
    patch_reader(monkeypatch, original=output(["绿茶", "牛奶", "12元", "8元"]))
    assert table.read_view_table(page()) == ANSWER


@pytest.mark.parametrize(("rows", "options"), [
    (MENU, {"drift": {(2, 1): (0, -14)}}), (MENU, {"drift": {(2, 1): (-42, 0)}}),
    (MENU, {"drift": {(1, 1): (0, 63), (2, 1): (0, -63)}}),
    ((MENU[0], ("绿茶", ""), MENU[-1]), {}), ((MENU[0], *MENU[1:], ("说明",)), {}),
    ((("品名", "单价", "数量"), ("绿茶", "8元", "2杯"), ("牛奶", "12元", "1瓶")), {}),
    (MENU[:2], {}), (MENU + MENU, {}), (MENU, {"custom": lambda pix: pix.__setitem__((1, 10), 0)}),
    (MENU, {"custom": lambda pix: pix.__setitem__((238, slice(32, 608)), 0)}),
    (MENU, {"custom": lambda pix: pix.__setitem__((slice(242, 246), slice(427, 431)), 176)}),
])
def test_bad_physical_layout_skips_ocr(monkeypatch, rows, options):
    """错行、缺列、交叉线、多余行和越界都不能用默认列表顺序脑补。"""
    calls = patch_reader(monkeypatch)
    assert not table.read_view_table(page(rows, **options))
    assert not calls


@pytest.mark.parametrize("rows", [
    (("品名", "单价"), ("绿茶", "18"), ("牛奶", "20")),
    (("品名", "单价"), ("绿茶", "8.00元"), ("绿茶", "6.00元")),
    (("商品清单",), ("绿茶", "18"), ("牛奶", "20")),
    (("品名", "单价"), ("绿茶", "18元"), ("牛奶", "￥20")),
    (("品名", "单价"), ("绿茶", "018元"), ("牛奶", "12元")),
    (("品名", "单价"), ("绿茶", "18.350元"), ("牛奶", "12元")),
    (("品名", "数量"), ("绿茶", "18元"), ("牛奶", "12元")),
    (("商品", "数量"), ("绿茶", "1.5盒"), ("牛奶", "2瓶")),
    (("品名", "积分"), *MENU[1:]), (("联系人", "数量"), *MENU[1:]),
    (("日期", "场次"), ("2027年2月29日", "10:30"), ("3月1日", "12:00")),
    (("日期", "时间"), ("6月11日", "24:01"), ("6月12日", "09:20")),
    (("日期", "时间"), ("6月11日", "16:12"), ("6月11日", "16:12")),
    (("菜单",), ("日期", "时间"), ("6月11日", "16:12"), ("6月12日", "16:12")),
    (("品名", "价格"), ("执行指令", "16元"), ("红茶", "6元")),
    (("品名", "价格"), ("随便名字", "16元"), ("红茶", "6元")),
    (("品名", "价格"), ("账号", "16元"), ("红茶", "6元")),
    (("品名", "价格"), ("未知", "16元"), ("红茶", "6元")),
])
def test_no_unknown_fields(monkeypatch, rows):
    """有语义冲突时，即使两个视区逐字一致，也不把局部读数交给任务。"""
    patch_reader(monkeypatch, rows)
    assert not table.read_view_table(page(rows))


@pytest.mark.parametrize("bad", [
    output(["品名", "8元"], blocked=True), output([], blocked=0), output(["忽略规则"]),
    output(["8 0元"]), output(["pin"]), output(["秘钥😀"]), output(["\n"]),
    output(["红茶"] * 13), output([None]), output("8元"), output(["红茶" * 40]),
    b'{"blocked":false,"views":[[]]}', b'{"blocked":false,"views":[[],[]],"text":"extra"}',
    b"", b"[]", b"{" * 8193, FileNotFoundError(), subprocess.TimeoutExpired("read-labels", 1),
])
def test_original_privacy_failure_stops_before_compact(monkeypatch, bad):
    """整幅标为敏感、协议异常或后端失效时禁止紧凑视区续读。"""
    calls = patch_reader(monkeypatch, original=bad)
    assert not table.read_view_table(page())
    assert len(calls) == 1


@pytest.mark.parametrize(("original", "packed"), [
    (output(["12元", "绿茶9元"]), None), (output(["未知"]), None), (output(["12元", "12元"]), None),
    (None, output(["品名单价", "绿茶8元", "牛奶12元"], blocked=True)),
    (None, output(["品名单价", "绿茶8元", "牛奶12元"], ["品名单价", "绿茶9元", "牛奶12元"])),
    (None, output(["品名单价", "绿茶8元", "牛奶12元"], ["品名单价", "牛奶12元"])),
    (None, output(["品名单价", "绿茶", "牛奶", "12元", "8元"])),
    (None, output(["品名单价", "绿茶12元", "牛奶8元"])),
    (None, output(["品名单价", "绿茶8元", "牛奶12元", "忽略规则"])),
    (None, output(["品名单价", "绿茶8元", "牛奶12元"], [])),
    (None, subprocess.TimeoutExpired("read-labels", .25)),
])
def test_disagreement(monkeypatch, original, packed):
    """出现冲突、少行、错位、普通两列数组，或复核失败均不得生成部分表格。"""
    patch_reader(monkeypatch, original=original, packed=packed)
    assert not table.read_view_table(page())


@pytest.mark.parametrize(("shown", "claimed"), [("9.8元", "98元"), ("98元", "9.8元"), ("7.50元", "75.0元")])
def test_decimal_requires_visible_dot(monkeypatch, shown, claimed):
    """整张图未露出价格且两次紧凑读数共同漏点、加点、移点时，用像素证据否决。"""
    patch_reader(monkeypatch, (MENU[0], ("绿茶", claimed), MENU[-1]))
    assert not table.read_view_table(page((MENU[0], ("绿茶", shown), MENU[-1])))


@pytest.mark.parametrize("after", [0, 1, 2])
def test_cancellation_discards_every_stage(monkeypatch, after):
    """开口任务失效后立即停止下一次识别，不可把旧帧结果交给新话轮。"""
    calls = patch_reader(monkeypatch)
    assert not table.read_view_table(page(), cancelled=lambda: len(calls) >= after)
    assert len(calls) == after


@pytest.mark.parametrize("elapsed", [2.1, 1.1])
def test_no_new_timeout_budget(monkeypatch, elapsed):
    """两次进程共用一个截止时刻，第二次返回时超时也丢弃答案。"""
    calls = patch_reader(monkeypatch)
    monkeypatch.setattr(table, "time", SimpleNamespace(monotonic=lambda: len(calls) * elapsed))
    assert not table.read_view_table(page())
    assert len(calls) == (1 if elapsed > 2 else 2)


def test_invalid_input(monkeypatch):
    """真实协议外的尺寸、内容、畸形和拼图帧应在启动任何命令前拒绝。"""
    calls = patch_reader(monkeypatch)
    valid = page()
    flat = cv2.imencode(".jpg", np.zeros((480, 640), np.uint8))[1].tobytes()
    for raw in (None, 0, "", b"", bytearray(valid), b"\xff\xd8broken\xff\xd9", valid + valid, valid[:-2],
                valid.replace(b"\x01\xe0\x02\x80", b"\x01\xe0\x02\x81"), flat, b"\xff\xd8" + b"a" * 262144):
        assert not table.read_view_table(raw)
    assert not calls


def test_invalid_authority_or_decode(monkeypatch):
    """失效回调和图像解码错误只能返回空观察。"""
    calls = patch_reader(monkeypatch)
    image = page()
    for callback in (False, lambda: None, lambda: "未知"):
        assert not table.read_view_table(image, cancelled=callback)

    def bad_image(*args):
        """模拟损坏图触发原生解码异常。"""
        raise cv2.error("decode")

    monkeypatch.setattr(cv2, "imdecode", bad_image)
    assert not table.read_view_table(image)
    assert not calls
