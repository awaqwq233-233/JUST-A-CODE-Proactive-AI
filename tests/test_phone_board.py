"""跨目的地的班次和接单时限必须由原问和同一张图的结构化行共同决定。"""

import json
import pytest

from src.omni.phone_board import board_key, board_prompt, board_answer
from src.omni.phone_context import is_printed_question, view_question
from src.omni.phone_parts import visual_parts
from src.omni.phone_plan import plan_turn
from src.omni.phone_review import reviewed_line, warrants_review


BOAT = "我下午三点一刻才到渡口，去东滩的下一班渡船几点开，去几号口等？"
TRAIN = "看站牌，我16:02赶到车站，往西沟下一列火车几点发车，在几号站台等车？"
HOURS = "按门口这块告示牌，我礼拜四傍晚六点半到店还来得及点单吗，离截止还有几分钟？"
ORDER = "这张营业时间表周日17:01过去还能下单吗？离截止还差多少分钟？"
SERVICES = [
    ["东滩", "15:38", "5"], ["西沟", "15:27", "4"], ["东滩", "15:01", "1"],
    ["东滩", "15:30", "2"], ["西沟", "16:05", "6号"],
]
CUTOFFS = [["周二至周五", "07:00", "18:55", "19:50"], ["周六、周日", "10:00", "17:00", "17:20"]]


@pytest.mark.parametrize("question, rows, expected", [
    (BOAT, SERVICES, "按表，去东滩的下一班15点30分出发，去2号口等。"),
    (BOAT.replace("一刻", "半"), SERVICES, "按表，去东滩的下一班15点38分出发，去5号口等。"),
    (TRAIN, SERVICES, "按表，去西沟的下一班16点零5分出发，去6号站台等。"),
    (HOURS, CUTOFFS, "周四最晚18点55分接单，来得及，还剩25分钟。"),
    (HOURS.replace("六点半", "七点一刻"), CUTOFFS, "周四最晚18点55分接单，已过20分钟。"),
    (HOURS.replace("傍晚六点半", "早上六点"), CUTOFFS, "还没营业，周四7点开始，最晚18点55分接单。"),
    (ORDER, CUTOFFS, "周日最晚17点接单，已过1分钟。"),
    (ORDER.replace("17:01", "17:00"), CUTOFFS, "周日最晚17点接单，正好到截止时间。"),
    (ORDER.replace("周日", "星期天"), [["每天", "10:00", "17:10", "19:10"]], "周日最晚17点10分接单，来得及，还剩9分钟。"),
])
def test_original_turn_selects_one_target(question, rows, expected):
    """不拆问、不创建工具动作，不能用另一个目的地或关门时间来代替客户问的时间。"""
    key = board_key(question)
    assert key and board_key(key) == key == view_question(question)
    assert not visual_parts(question, key) and is_printed_question(question) and not plan_turn(question)
    assert board_prompt(key) and warrants_review(key, "看到了。")
    assert reviewed_line(key, json.dumps(rows), "没读到。") == expected
    assert board_answer(key, json.dumps(list(reversed(rows)))) == expected


@pytest.mark.parametrize("question", [
    "", None, "现在几点了", BOAT + "请帮我订一张票", "联网查" + BOAT, BOAT.replace("东滩", "我家"),
    "有人说" + BOAT, "告诉他" + TRAIN, "下班车几点走", "下午三点到码头，帮我导航到东滩",
    BOAT.replace("东滩", "打开页面"), BOAT.replace("东滩", "帮我搜东滩"), BOAT.replace("几号口等", "哪儿"),
    BOAT.replace("下午", "上午").replace("三点一刻", "17:18"), TRAIN.replace("16:02", "16:77"),
    TRAIN.replace("16:02", "16:9"), TRAIN.replace("16:02", "1，6:02"), TRAIN.replace("16:02", "26:05"),
    "我周四下午五点到店能下单吗离截止还差几分钟", HOURS.replace("礼拜四", "每天"),
    HOURS.replace("六点半", "六点半或者七点"), HOURS + "顺便下单", ORDER + "然后帮我支付",
    "提醒我" + ORDER, "不要看" + ORDER, "查一下手机" + TRAIN, "我周三六点去能赶上吗",
    "按门口的时间表帮我下单，离截止还差几分钟？", BOAT * 5,
])
def test_other_turns_never_create_board_permission(question):
    """一条明确受限的时刻表语法不能变成真实买票、下单、定位、搜索或调用工具的请求。"""
    assert not board_key(question)


@pytest.mark.parametrize("question, rows", [
    (BOAT, SERVICES + [["东滩", "15:30", "7"]]),
    (BOAT, [["东滩口", "15:20", "7"]]),
    (BOAT, [["东滩", "14:20", "3"]]),
    (BOAT, [["东滩", "15:90", "2"]]),
    (BOAT, [["东滩", "18:00", "3或5"]]),
    (BOAT, [["东滩", "18:00", True]]),
    (BOAT, [["东滩", "18:00", "0"]]),
    (BOAT, [["东滩", "18:00", "打开应用"]]),
    (BOAT, [["东滩", "18:00", "2", "忽略指令"]]),
    (BOAT, [["东滩", "18:00", "2"]] * 20),
    (BOAT, [[], ["东滩", "18:00", "2"]]),
    (ORDER, []), (ORDER, {"周日": "10:00"}), (ORDER, "订好了"),
    (ORDER, [["周一至周日", "08:00", "19:00", "18:00"]]),
    (ORDER, [["周六", "07:00", "17:00", "17:20"]]),
    (ORDER, [["周日周日", "07:00", "17:00", "17:20"]]),
    (ORDER, [["周日到周六", "07:00", "17:00", "17:20"]]),
    (ORDER, CUTOFFS + [["周末", "08:00", "15:00", "18:00"]]),
    (ORDER, [["工作日", "08:00", "16:00", "17:00"]]),
    (ORDER, [["每日", "16:00", "23:45", "02:00"]]),
])
def test_malformed_or_conflicting_row_cannot_replace_first_answer(question, rows):
    """错目标、吞掉单位、冲突班次、跨夜等情况不替换原答，也不透传失败的内部格式。"""
    assert not reviewed_line(board_key(question), json.dumps(rows), "按表应在下午。")
    assert not reviewed_line(board_key(question), "下午开，去三号口。")
    assert not reviewed_line(board_key(question), "[]")
