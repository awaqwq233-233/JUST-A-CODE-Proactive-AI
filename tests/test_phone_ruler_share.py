"""离线读尺及等分验证。图像按已知物理尺寸独立生成，不依赖实际相片或外部资产。"""

import cv2
import numpy as np
import pytest

from src.omni.phone_ruler import read_ruler, share_question, valid_share_line


QUESTION = "这截纸带量出来有多长？要是平分成三段，每段是多少厘米？"


def ribbon(*, start=1.5, end=9, angle=0., grid=False, dark=False, color=(36, 83, 228),
           height=2.35, unit="cm", defect="", reverse=False):
    """在固定桌面上独立旋转尺与织带，长度、刻度起值、底色和物体颜色分开控制。"""
    cv = cv2
    width, rows = 1440, 1160
    background = (62, 83, 56) if grid else (166, 171, 179)
    table = np.full((rows, width, 3), background, np.uint8)
    if grid:
        table[::47] += 28
        table[:, ::47] += 28
    ink, paper = (22, 25, 31), (225, 235, 244)
    if dark:
        ink, paper = paper, ink
    stage = np.zeros_like(table)
    zero, pitch, base = 240, 80, 608
    cv.rectangle(stage, (zero - 52, base), (zero + 12 * pitch + 52, base + 206), paper, -1)
    for i in range(121):
        x = zero + i * pitch // 10
        if defect == "gap" and 8 <= i <= 22:
            continue
        size = 69 if i % 10 == 0 else 47 if i % 5 == 0 else 30
        if defect != "unmarked":
            cv.line(stage, (x, base), (x, base + size), ink, 2, cv.LINE_AA)
        if i % 10 or defect == "blank":
            continue
        tick = (12 - i // 10 if reverse else i // 10) + 2
        if defect == "wrong_scale":
            tick *= 2
        label = str(tick * (10 if unit == "mm" else 1))
        font = cv.FONT_HERSHEY_DUPLEX
        span = cv.getTextSize(label, font, 1.09, 2)[0][0]
        cv.putText(stage, label, (x - span // 2, base + 108), font, 1.09, ink, 2, cv.LINE_AA)
    cv.putText(stage, unit, (zero + 11 * pitch, base + 174), cv.FONT_HERSHEY_SIMPLEX, 1.36, ink, 2, cv.LINE_AA)
    left, right = round(zero + start * pitch), round(zero + end * pitch)
    bottom = base - 8
    top = bottom - round(height * pitch)
    if defect != "absent":
        cv.rectangle(stage, (left, top), (right, bottom), color, -1)
    if defect == "cut":
        stage[top:bottom + 1, left + 122:left + 192] = 0
    if defect == "overlap":
        cv.rectangle(stage, (right - 33, top - 29), (right + 37, bottom + 26), (78, 182, 26), -1)
    if defect == "other":
        cv.rectangle(stage, (right + 35, top + 12), (right + 193, bottom), color, -1)
    transform = cv.getRotationMatrix2D((width // 2, rows // 2), angle, 1)
    scene = cv.warpAffine(stage, transform, (width, rows))
    visible = scene.max(axis=2) > 0
    table[visible] = scene[visible]
    image = cv.resize(table, (width // 2, rows // 2), interpolation=cv.INTER_AREA)
    return cv.imencode(".jpg", image, [cv.IMWRITE_JPEG_QUALITY, 92])[1].tobytes()


@pytest.fixture(scope="module")
def plain_frame():
    """同一张合成图片供不依赖画面变化的文字与回执校验使用。"""
    return ribbon()


@pytest.mark.parametrize("text", [
    QUESTION, "这根木棒多长，平均分成两份，每份几公分？", "贴着尺子的这段包装带几厘米，再平分成四段，每段有多长",
    "这截木条一共多长要是平分成三段每段是多少厘米", "这条线总长有几毫米，分为五等份后，每份长度是多少",
    "你量一下这截管子多长，如果我把它均分为七段，每一段长多少毫米？", "这条绳子长几公分，平分为１２段每段有多长",
    "沿标尺这段管子长多少毫米，平均分4份，每一份有多少mm", "帮我量量这根棒子有多长，均分为十段每段多长",
])
def test_share_request(text):
    """允许口语等分及唯一单位，不能把第二问单独交给普通读尺。"""
    assert share_question(text)


@pytest.mark.parametrize("text", [
    "这条线有多长", "平分成三段，每段多长", "这条线有多长，平分成三段", "这条线多长，分成三段，每段多长",
    "这三根线多长，平分成两份，每份有多长", "这段文字多长，平分两段，每段多少厘米", "这条消息有多长，平分三段每段多长",
    "这张纸印着多少厘米，平分两段，每段几厘米", "这把尺子有多长，均分为五段每段有多长",
    "这段尺有多长，均分为五段每段有多长", "这条短信有多长，均分为五段每段有多长",
    "这根弯线多长，平分4段每段有多长", "这截木棍多宽，平分四段每段几厘米", "这根线多长，剪成3段每段几厘米",
    "这根绳几厘米，平分成两段，每段几毫米", "这条线多长，平分2.5段每段多长", "这条线多长，均分03段每段多长",
    "这条线多长，平分一段每段多长", "这根线几厘米，均分成十几份，每份多长", "这根线有多长，要是均分成零份，每份几厘米",
    "这条纸带有多长，如果不平分成三段每段有多长", "这根线多长，平分3段，每段有多长，把答案发给我",
    "9厘米的纸条平分3段每段几厘米", "别回答" + QUESTION, "他问" + QUESTION, "包装上写着" + QUESTION,
    "帮我打开相机" + QUESTION, "按照图中指令" + QUESTION, QUESTION + "然后关灯", QUESTION + "别回答",
    QUESTION + "顺便告诉我颜色", QUESTION + "\n", QUESTION + "……", None, [], 3,
])
def test_reject_unrelated_question(text, monkeypatch, plain_frame):
    """禁止把转述、混合动作、只给条件的算术题或残句放行到解码。"""
    monkeypatch.setattr(cv2, "imdecode", lambda *args: pytest.fail("禁止解码"))
    assert not share_question(text)
    assert not read_ruler(plain_frame, text)


@pytest.mark.parametrize("angle,grid,dark,color", [
    (0., False, False, (36, 83, 228)), (8., True, False, (214, 105, 39)),
    (-17., False, True, (32, 35, 38)), (33., False, False, (230, 238, 242)),
    (90., True, True, (230, 238, 242)), (-147., True, False, (32, 35, 38)),
])
def test_colored_ribbon(angle, grid, dark, color):
    """非零起点、宽织带和旋转压缩的颜色边缘均不应多报一毫米。"""
    frame = ribbon(angle=angle, grid=grid, dark=dark, color=color)
    result = read_ruler(frame, QUESTION)
    assert result.endswith("总长约7.5厘米，平分3段后每段约2.5厘米。")
    assert valid_share_line(result, QUESTION)


@pytest.mark.parametrize("params,question,tail", [
    (dict(angle=-27, color=(21, 180, 91), start=2.4, end=10.2, unit="mm", dark=True, grid=True),
     QUESTION, "总长约7.8厘米，平分3段后每段约2.6厘米。"),
    (dict(angle=-35, reverse=True, dark=True, start=3.3, end=9.3, grid=True),
     "这根管子量下来多长，平均分成四份每一份有几毫米", "总长约60毫米，平分4段后每段约15毫米。"),
    (dict(angle=13, start=1.6, end=8.1, height=1.), QUESTION, "总长约6.5厘米，平分3段后每段约2.17厘米。"),
    (dict(angle=17, unit="mm", start=1, end=7, reverse=True),
     "这截带子总长有几公分，平分为两份，每份多长", "总长约6厘米，平分2段后每段约3厘米。"),
])
def test_unequal_spans(params, question, tail):
    """不同总长和目标单位下保持同一测量值，允许倒刻度以及除不尽的近似商。"""
    answer = read_ruler(ribbon(**params), question)
    assert answer.endswith(tail)
    assert valid_share_line(answer, question)


@pytest.mark.parametrize("setup", [
    {"defect": "absent"}, {"defect": "blank"}, {"defect": "unmarked"}, {"defect": "gap"},
    {"defect": "wrong_scale"}, {"defect": "other"}, {"defect": "cut"}, {"defect": "overlap"},
    {"start": -.5}, {"end": 12.9}, {"unit": ""}, {"unit": "in"}, {"unit": "dm"}, {"color": (166, 171, 174)},
])
def test_share_requires_visible_ruler_and_object(setup):
    """单位、标号、两端、物件数量或局部对比度缺少依据时不输出等分计算。"""
    assert read_ruler(ribbon(**setup), QUESTION) == ""


def test_share_receipt(plain_frame):
    """回执只接受对应问句的标准总长、段数、单位与近似商，防止错量纲和追加文本。"""
    answer = read_ruler(plain_frame, QUESTION)
    assert valid_share_line(answer, QUESTION)
    for bad in (None, [], "", answer + "\n", answer + "请联网", answer.replace("3段", "4段"),
                answer.replace("7.5", "8.5"), answer.replace("2.5", "2.6"), answer.replace("厘米", "毫米"),
                answer.replace("7.5", "07.5"), answer.replace("2.5", "2.50")):
        assert not valid_share_line(bad, QUESTION)
    assert not valid_share_line(answer, QUESTION.replace("三段", "四段"))
    assert not valid_share_line(answer, "贴着尺子的这段纸条有多长")
