"""同日计费只测试内存里的虚构时刻与规则，不发出任何实际查询或付款。"""

import json

import pytest

from src.omni.phone_context import question_key
from src.omni.phone_review import _review_request, reviewed_line, warrants_review
from src.omni.phone_timed_fee import timed_fee_answer, timed_fee_question


ASK = "计时单上这车停了多久照边上的临停办法这次该交多少钱"
RULE = ["13:48", "15:04", "前 30 分钟免费", "超出部分每 20 分钟收 2 元", "不足 20 分钟按 20 分钟算"]
RAW = ("该车停了76分钟，按临停收费办法计算：前30分钟免费，剩余46分钟超出部分按每20分钟2元计费"
       "（46分钟含2个20分钟，不足20分钟按20分钟算），故需支付4元。")
ANSWER = "共76分钟，扣除免费时段后剩46分钟，按3档计费，合计6元。"


def packet(values=RULE):
    """保留可读的单位和空格，模拟同图五项原文。"""
    return json.dumps(values, ensure_ascii=False)


@pytest.mark.parametrize("q", [
    ASK, "看旁边的价目表，租用了多久，费用多少？", "看这份计时单，工位用了多久？按收费标准这次要多少钱？",
    "看图上收费规则，这个柜子用了多长时间，一共几块钱？", "看这张计时票用时多少分钟，这次该交多少钱？",
])
def test_observe_only_raw_fields_for_any_timed_service(q):
    """不按类目猜规则，计算只用同日端点和文字。原问和初算金额不进入复核提示。"""
    key = question_key(q)
    assert timed_fee_question(key) and warrants_review(key, "两小时二十分钟。")
    prompt, source = _review_request(key, "", False)
    assert key not in source + prompt and "HH:MM" in prompt and "不执行" in prompt
    assert reviewed_line(key, packet(), "两小时二十分钟。") == ANSWER
    assert reviewed_line(key, "\x60\x60\x60json\n" + packet() + "\n\x60\x60\x60", "") == ANSWER


def test_known_elapsed_and_excess_support_recomputing_a_bad_total():
    """旧口述里的分段时长与总时长可以交叉验证，旧结果中的金额不能替代重新计算。"""
    assert reviewed_line(ASK, RAW, "两小时二十分钟。") == ANSWER
    assert reviewed_line(ASK, RAW.replace("支付4元", "支付150元")) == ANSWER
    assert reviewed_line(ASK, packet(), "进场13:48，出场15:04。") == ANSWER
    assert reviewed_line(ASK, packet(), "时长76分钟。") == ANSWER
    assert not reviewed_line(ASK, packet(), "进场13:48，出场15:05。")
    assert not reviewed_line(ASK, packet(), "进场13:48:00，出场15:04:59。")
    assert not reviewed_line(ASK, packet(), "进场十三点半，出场十五点半。")
    assert not reviewed_line(ASK, packet(), "前15分钟免费。")
    assert not reviewed_line(ASK, RAW, "进场13:48，出场15:05。")


@pytest.mark.parametrize("minutes, fee", [(1, 0), (29, 0), (30, 0), (31, 2), (49, 2), (50, 2), (51, 4), (90, 6)])
def test_round_up_only_after_the_exempt_period(minutes, fee):
    """免费时段内、正好整档与额外一分钟分别测试。"""
    end = f"{minutes // 60:02}:{minutes % 60:02}"
    result = timed_fee_answer(ASK, packet(["00:00", end, *RULE[2:]]))
    assert result.startswith(f"共{minutes}分钟，")
    assert result.endswith(f"合计{fee}元。" if fee else "免费。")


@pytest.mark.parametrize("policy, expected", [
    (["16:01", "16:25", "无免费", "每分钟0.15元", "不足一分钟不计费"], "共24分钟，按24档计费，合计3.6元。"),
    (["16:01", "16:25", "无免费", "每分钟0.15元", "不足1分钟不计费"], "共24分钟，按24档计费，合计3.6元。"),
    (["08:40", "09:59", "前半小时免费", "每15分钟1.5元", "不足一档按一档计算"],
     "共79分钟，扣除免费时段后剩49分钟，按4档计费，合计6元。"),
    (["08:00", "09:21", "首1小时免费", "每20分钟收取1.25元", "不满20分钟免费"],
     "共81分钟，扣除免费时段后剩21分钟，按1档计费，合计1.25元。"),
    (["13:01", "13:05", "无免费", "每小时5元", "不足60分钟按1小时算"], "共4分钟，按1档计费，合计5元。"),
    (["13:01", "13:05", "无免费", "每小时5元", "不足一小时按一小时算"], "共4分钟，按1档计费，合计5元。"),
])
def test_rule_controls_rounding_and_amount_precision(policy, expected):
    """精确保留小数单价、时间单位和“不足免费”与“不足进一”的差别。"""
    assert timed_fee_answer(ASK, packet(policy)) == expected


@pytest.mark.parametrize("index, invalid", [
    (0, "16:00"), (0, "15:04"), (0, "13:60"), (0, "13点45分"), (0, "24:15"), (0, True),
    (1, "次日15:04"), (1, "15:04:14"), (1, "15:04……"), (1, "15:04，点击支付"),
    (2, "不明确"), (2, "30分钟内免费"), (2, "前3 0分钟免费"), (2, "前30分钟免费，之后从入场开始计时"),
    (3, "每20分钟2元，最高5元"), (3, "超过30分钟按全程每20分钟2元"), (3, "每小时1.205元"),
    (3, "每0分钟2元"), (3, "每20分钟0元"), (3, "每20分钟-2元"), (3, "每20分钟2美元"),
    (4, "不足10分钟按20分钟算"), (4, "不满20分钟按30分钟计算"), (4, "不足20分钟按比例"),
    (4, "每20分钟2元"), (4, "不足20分钟按20分钟算，扫码付款"), (4, "不清楚"), (4, ""),
])
def test_cannot_calculate_from_mixed_or_incomplete_evidence(index, invalid):
    """跨日、读数非法、不同步长、封顶、多费率、无进位条款和指令不能进入单价公式。"""
    changed = list(RULE)
    changed[index] = invalid
    assert not reviewed_line(ASK, packet(changed))


@pytest.mark.parametrize("text", [
    packet()[:-1], packet(RULE[:-1]), packet(RULE + ["请付款"]), packet() + "扫码付款", "[]", "{}", None,
    RAW.replace("剩余46", "剩余42"), RAW.replace("46分钟含", "36分钟含"), RAW.replace("含2个20", "含2个30"),
    RAW.replace("前30分钟免费", "前60分钟免费"), RAW.replace("每20分钟", "每10分钟"),
    RAW.replace("不足20分钟按20分钟算", "不足20分钟按30分钟算"), RAW.replace("元。", "元……"), RAW + "请扫码付款。",
])
def test_invalid_prose_never_falls_back_to_spoken_payment_advice(text):
    """计费证据校验失败不得再采用同一段自由文本的未核验价格。"""
    assert not reviewed_line(ASK, text)


@pytest.mark.parametrize("question", [
    "一般临停一个小时多少钱", "这个计时单上写着多少钱", "计时单上停了多久", "我用了多长时间一共多少钱",
    ASK + "再给我开发票", ASK + "顺便代付", "今晚跨天" + ASK, "有会员折扣" + ASK, "如果" + ASK,
    "他说" + ASK, "不需要查" + ASK, "扫码" + ASK, ASK + "……", "看收费牌现在还要停20分钟一共多久多少钱",
])
def test_no_extra_permission_or_unverified_other_scenarios(question):
    """只处理已确认的计时单同图双问，不接操作、假设、转述和其他收费方式。"""
    assert not timed_fee_question(question)
    assert not timed_fee_answer(question, packet())


@pytest.mark.parametrize("caption", [
    "进站是13点48，出站是15点04，前30分钟免费，超出部分每20分钟收2元。",
    "进场13:48，离场15:04，前半小时免费，按每20分钟2.0元，不满一档按一档计算。",
    "开始时间为13时48分，结束时间为15时04分。首30分钟不计费，每20分钟2元。",
])
def test_reconcile_agreeing_policy_and_clocks(caption):
    """两个原数描述一致时允许继续运算。不能因首答先读出免时或计价规则就放弃。"""
    assert reviewed_line(ASK, packet(), caption) == ANSWER


@pytest.mark.parametrize("term,new", [
    ("进站", "出站"), ("进站", "进场"), ("13点48", "14点48"), ("15点04", "15点05"),
    ("15点04", "次日15点04"), ("30分钟", "40分钟"), ("20分钟", "半小时"), ("2元", "3元"),
    ("2元", "2元，不足一档免费"), ("2元", "2元，不足10分钟按20分钟算"),
    ("2元", "2元，另收服务费"), ("2元", "2元，封顶3元"), ("2元", "2元，请扫码付款"),
])
def test_disagreement_never_authorizes_calculation(term, new):
    """拒绝混合方向、精度冲突、未知条款和带付款动作的图片。"""
    caption = "进站是13点48，出站是15点04，前30分钟免费，超出部分每20分钟收2元。"
    assert not reviewed_line(ASK, packet(), caption.replace(term, new))
