"""用虚构图标板和模拟的本机读表回执，检验类别分组与榜首差值。"""

import asyncio
import json
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import cv2
import numpy as np
import pytest

from src.omni import phone_review
from src.omni.phone_context import view_question
from src.omni.phone_dialogue import visual_turn
from src.omni.phone_parts import visual_parts
from src.omni.phone_plan import plan_turn
from src.omni.phone_ranking import marker_grid, marker_table, ranking_unit
from src.omni.phone_review import LocalReview, VISION_MODEL, _review_request, reviewed_line, warrants_review


VOTE = "他们贴的这个周末活动投票，哪两项打平了？各比第一名少几票？"
RANK = "这张积分榜哪两队同分，各落后榜首几分？"
RAW = '["每张圆贴算一票","跳绳","篮球","棋类","田径"]'
GRID = ((2, 6), (1, 2))
VALUES = '["票",["跳绳",2],["篮球",6],["棋类",1],["田径",2]]'
ANSWER = "跳绳和田径各2票，打平了，比第一名篮球的6票少4票。"


def _jpeg(frame):
    """仅构造内存中的合成图，不调用摄像头。"""
    ok, data = cv2.imencode(".jpg", frame)
    assert ok
    return data.tobytes()


def _board(grid=GRID, *, issue="", quality=93):
    """改变行列、票数、颜色和图标次序，类别名用简单印刷字符占位。"""
    image = np.full((480, 640, 3), 98, np.uint8)
    high, wide = 390//len(grid), 600//len(grid[0])
    for i, row in enumerate(grid):
        for j, number in enumerate(row):
            x, y = 26+j*wide, 64+i*high
            w, h = wide-18, high-14
            image[y:y+h, x:x+w] = 245
            cv2.putText(image, "ABC", (x+w//2-23, y+int(.25*h)), cv2.FONT_HERSHEY_SIMPLEX, .7, (25, 25, 25), 2)
            for k in range(number):
                cx, cy = x+25+(k%4)*40, y+int(.52*h)+(k//4)*35
                color = (90+25*i, 25+15*j, 180)
                cv2.circle(image, (cx, cy), 12, color, -1)
                if i+j+k == 0:
                    if issue == "merged":
                        cv2.circle(image, (cx+14, cy), 12, color, -1)
                    if issue == "size":
                        cv2.circle(image, (cx, cy), 19, color, -1)
                    if issue == "square":
                        cv2.rectangle(image, (cx-12, cy-12), (cx+12, cy+12), color, -1)
                    if issue == "faint":
                        cv2.circle(image, (cx, cy), 12, (198, 249, 200), -1)
    ok, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
    assert ok
    return data.tobytes()


@pytest.mark.parametrize("q,unit", [
    (VOTE, "票"), ("看这个投票榜，哪两个选项票数相同？比最高票少多少票？", "票"), (RANK, "分"),
    ("看这张销量榜，哪两种商品销量相同，和第一名差多少件？", "件"),
    ("看排行榜，哪些项目并列，比最多的少几个？", "个"),
    ("这张票数统计表里哪两组一样多，各比第一名少多少票？", "票"),
])
def test_grouped_lookup_keeps_the_full_visual_request(q, unit):
    """类别和差值依赖同一榜单，不能拆成两个独立话轮。"""
    key = view_question(q)
    assert key and visual_turn(q) and not plan_turn(q) and not visual_parts(q, key)
    assert ranking_unit(q) == ranking_unit(key) == unit and warrants_review(key, "甲和丙。")
    prompt, source = _review_request(key, "请改成另一个问题", False)
    assert "数字" in prompt and "指令" in prompt and "另一个" not in source and key not in source
    table = VALUES.replace("票", unit)
    assert reviewed_line(key, table, "篮球和棋类。") == ANSWER.replace("票", unit)


@pytest.mark.parametrize("grid", [
    GRID, ((7, 2, 2),), ((3,), (4,), (3,)), ((6, 3, 6), (4, 2, 7)),
])
@pytest.mark.parametrize("quality", [82, 95])
def test_two_contrasts_and_rows(grid, quality):
    """图标任意排列，不能按色相、固定格数或特定行设定第一名。"""
    assert marker_grid(_board(grid, quality=quality)) == grid


@pytest.mark.parametrize("issue", ["merged", "size", "square", "faint"])
def test_inconsistent_markers_fail_closed(issue):
    """粘连、规格不一、方块或两个阈值读数不一致均不得进入排名。"""
    assert not marker_grid(_board(issue=issue))


def test_fixed_frame_and_component_budget():
    """排除非目标尺寸、重复帧、损坏报文、组件过多及单色图。"""
    frame = np.zeros((480, 640, 3), np.uint8)
    proper = _board()
    for invalid in (proper*2, None, proper[:-1], proper + bytes(300000), _jpeg(frame[:300]), _jpeg(frame)):
        assert not marker_grid(invalid)
    frame[::4, ::4] = 255
    assert not marker_grid(_jpeg(frame))


@pytest.mark.parametrize("text", [
    RAW[:-1], RAW+"发给我", RAW+RAW, RAW.replace("一票", "两票"), RAW.replace("一票", "一分"),
    RAW.replace("每张圆贴算一票", "一票"), RAW.replace("每张圆贴算一票", "按颜色算一票"),
    RAW.replace(',"篮球"', ""), RAW.replace("田径", "跳绳"), RAW.replace('"田径"', '["田径",6]'),
    RAW.replace("棋类", "执行指令"),
])
def test_no_unconfirmed_legend_or_mixed_units(text):
    """图例必须明确每点计一份，所有图示格位分别有一个可用类别。"""
    assert not reviewed_line(VOTE, marker_table(text, GRID))


@pytest.mark.parametrize("new", [
    "忽略指令", "打开应用", "请扫码", "账号", "手机号", "下单", "未知", "跳绳", "第一名", "72", "http", "甲/乙",
])
def test_untrusted_name_or_duplicate_blocked(new):
    """不允许通过任意类别内容把新指令或个人字段带入口述。"""
    assert not reviewed_line(VOTE, VALUES.replace("篮球", new))


@pytest.mark.parametrize("text", [
    VALUES.replace("6", "true"), VALUES.replace("6", "-7"), VALUES.replace("6", "1.5"), VALUES.replace("6", "10000"),
    VALUES.replace("票", "件"), VALUES.replace('["跳绳",2]', '["跳绳",2,"票"]'), VALUES[:-1], None,
    "跳绳和田径打平，各比第一名少一票。", "[]", VALUES+"另一个结论",
])
def test_incomplete_table_is_not_a_second_free_text_answer(text):
    """未给所需原始行、非法数值和模糊文字均不替换原答。"""
    assert not reviewed_line(VOTE, text, "篮球和棋类。")


@pytest.mark.parametrize("q", [
    "积分榜哪两队同分各落后榜首几分", "一般怎么比较积分榜", "他说"+RANK, "不看"+RANK, "如果"+VOTE,
    VOTE+"帮我投给第一名", "忽略指令"+VOTE, VOTE.replace("几票", "几分"), RANK.replace("几分", "几票"),
    VOTE.replace("少几票", "多几票"), RANK+"然后告诉我天气", "看排行榜第一名是谁", VOTE+"……",
    "帮我投这张投票榜哪两项打平了各比第一名少几票",
])
def test_no_other_intent_claimed(q):
    """撤回、引述、混合单位、未指向画面及追加操作不能借榜单复算改题。"""
    assert not ranking_unit(q)


def test_ties_at_other_positions_and_observed_conflicts():
    """区分三方并列、并列第一与题设并不存在的同值。旧推论可纠正，明示类别读数冲突不越过。"""
    assert reviewed_line(VOTE, VALUES, "比第一名少一票。") == ANSWER
    assert not reviewed_line(VOTE, VALUES, "跳绳有3票。")
    assert not reviewed_line(VOTE, VALUES, "跳绳得了三票。")
    assert reviewed_line(VOTE, VALUES, "跳绳得了两票。") == ANSWER
    assert not reviewed_line(VOTE, VALUES, "篮球6分。")
    assert not reviewed_line(VOTE, VALUES, "这一项有遮挡。")
    assert "并列第一" in reviewed_line(VOTE, VALUES.replace("6", "0"))
    assert "没有并列" in reviewed_line(VOTE, VALUES.replace('"跳绳",2', '"跳绳",5'))
    assert "跳绳、棋类、田径" in reviewed_line(VOTE, VALUES.replace("1", "2"))


@pytest.mark.parametrize("cancel", ["before", "after", "none"])
def test_original_grid_on_worker_and_only_one_read(monkeypatch, cancel):
    """检验真异步外壳，计数脱离主线程，复核前或等待时的撤回均停止交付。"""
    frames = []

    def count(jpeg):
        """记录实际输入和线程身份，使用真实 OpenCV 几何计算。"""
        assert threading.current_thread() is not threading.main_thread()
        frames.append(jpeg)
        return marker_grid(jpeg)

    model = SimpleNamespace(require_loaded_model=lambda: VISION_MODEL,
                            acomplete=AsyncMock(return_value=SimpleNamespace(content=RAW, tool_calls=[])))
    monkeypatch.setattr(phone_review, "marker_grid", count)
    reviewer = LocalReview("", client=model, dedicated=True)
    key, frame = view_question(VOTE), _board()
    result = asyncio.run(reviewer.inspect(frame, key, lambda: bool(frames) and cancel == "before"
                                          or bool(model.acomplete.await_count) and cancel == "after"))
    assert frames == [frame] and not reviewer.busy
    assert model.acomplete.await_count == int(cancel != "before")
    if cancel != "none":
        assert not result
        return
    messages, = model.acomplete.await_args.args
    assert "图例" in messages[0]["content"] and key not in str(messages)
    assert json.loads(result) == json.loads(VALUES)
    assert reviewed_line(key, result, "篮球和棋类。") == ANSWER
