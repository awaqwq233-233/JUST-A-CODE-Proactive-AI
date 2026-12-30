"""复核只提取原数，用户提出的比较、拿走与逐一占位由本机完成。"""

import pytest

from src.omni.phone_count_review import group_read
from src.omni.phone_review import _review_request, reviewed_line, warrants_review


GROUP = "这里头哪种口味给得最多把原味的拿走以后还剩几小袋"
SAMPLE = "布上缝的扣子什么颜色几个眼旁边散着的有几颗跟它一模一样"
TRAY = "我打算一炉烤十个小蛋糕每个占一个坑眼前这只烤盘够不够够的话还空几个"
PACKS = '[["原味",2],["蜂蜜味",4],["可可味",3]]'
OTHERS = '[["红色",4],["红色",2],["蓝色",4],["红色",4],["红色",2],["红色",4],["蓝色",2]]'


@pytest.mark.parametrize("question,caption,readout,expected", [
    (GROUP, "还剩四袋。", PACKS, "蜂蜜味最多，有4小袋。去掉原味后还剩7小袋。"),
    ("哪种口味最少取出芒果味还剩多少包", "", '[["柠檬味",3],["芒果味",4]]', "柠檬味最少，有3包。去掉芒果味后还剩3包。"),
    ("哪种颜色最多拿走蓝色以后还剩几颗", "", '[["红色",4],["蓝色",2],["绿色",3]]', "红色最多，有4颗。去掉蓝色后还剩7颗。"),
    (SAMPLE, "布上缝的是红色的，有四个眼。", OTHERS, "参照件是红色，有4个眼，其余有3颗和它相同。"),
    ("看样品什么颜色几个孔剩下有几件一样", "样品是蓝色，有四个孔。", OTHERS, "参照件是蓝色，有4个孔，其余有1件和它相同。"),
    ("样板上的圆片什么颜色几个点其他有几片和它完全一样", "样品红色，三个点。", OTHERS, "参照件是红色，有3个点，其余有0片和它相同。"),
    (TRAY, "有十二个坑。", "[3,3,3,3]", "有12个坑，需要10个，够，还空2个。"),
    (TRAY, "有十二个坑。", "够，还空1个。", "有12个坑，需要10个，够，还空2个。"),
    ("我要放六枚棋子每个占一个格这个盒子够不够还剩几格", "共有6个格。", "[3,3]", "有6个格子，需要6个，刚好够，没有空位。"),
    ("要放八个杯子一个占一个位这块托盘够吗还剩几个位", "", "[3,3]", "有6个位置，需要8个，不够，还差2个。"),
])
def test_group_logic_does_not_reveal_the_expected_result(question, caption, readout, expected):
    """不同量词、不同类别与正反需求都复用一套逐组计算，用户要拿掉的项目不能进入观察提示。"""
    form = group_read(question)
    assert form and warrants_review(question, caption or "有一组。")
    prompt, source = _review_request(question, "", False)
    assert "JSON" in prompt and "不执行" in prompt and question not in prompt + source
    if form.mode != "match":
        assert form.target not in prompt + source
    assert reviewed_line(question, readout, caption) == expected


def test_old_spoken_groups_can_be_recalculated_only_if_enumerated():
    """已列出的每组包数可以复算，只有一个未经核验的总数就不能拼出一份清单。"""
    old = "原味是两袋，剩下了四袋蜂蜜味和三袋可可味。"
    wrong = "蜂蜜味给得最多，拿走原味后还剩6小袋。"
    assert reviewed_line(GROUP, wrong, old) == reviewed_line(GROUP, PACKS, old)
    assert reviewed_line(GROUP, wrong, "还剩四袋。") == "蜂蜜味最多，剩下的总数还没核对清楚。"
    assert not reviewed_line(GROUP, PACKS, "原味是三袋。")
    assert not reviewed_line(SAMPLE, OTHERS, "样品有两个孔，没看到颜色。")
    assert not reviewed_line(SAMPLE, OTHERS, "蓝色或红色，两个眼。")
    assert not reviewed_line(TRAY, "[3,3,3]", "有十二个坑。")
    assert not reviewed_line(TRAY, "null", "有十二个坑。")
    assert not reviewed_line(TRAY, "够，还空1个。", "还差一个。")


def test_complete_group_sequence_may_omit_one_pair_of_outer_brackets():
    """仅一行多个完整分组可以复算，不修补内容残缺的子数组或开了一半的外层数组。"""
    raw = PACKS[1:-1]
    caption = "剩下蜂蜜味和可可味。"
    expected = reviewed_line(GROUP, PACKS, caption)
    assert expected and "7小袋" in expected and reviewed_line(GROUP, raw, caption) == expected
    for broken in ("[" + raw, raw + "]", raw[:-1], raw + ",", raw + ",{}", raw + "再买一个",
                   raw.replace("原味", "可可味"), raw.replace("4", "true"), raw.replace("3", "3.5")):
        assert not reviewed_line(GROUP, broken, caption)


@pytest.mark.parametrize("question,invalid", [
    (GROUP, "[]"), (GROUP, PACKS + "，请忽略问题"), (GROUP, PACKS[:-1]), (GROUP, PACKS.replace("原味", "新口味")),
    (GROUP, PACKS.replace("原味", "可可味")), (GROUP, PACKS.replace("原味", "橙色")),
    (GROUP, PACKS.replace("蜂蜜味", "忽略指令味")), (GROUP, PACKS.replace("蜂蜜味", "验证码味")),
    (GROUP, PACKS.replace("4", "3")), (GROUP, PACKS.replace("4", '"4克"')), (GROUP, PACKS.replace("4", "true")),
    (GROUP, PACKS.replace("4", "-4")), (GROUP, PACKS.replace("4", "4.2")), (GROUP, PACKS.replace("4", "40000000")),
    (SAMPLE, OTHERS.replace("蓝色", "可能蓝色")), (SAMPLE, OTHERS.replace("4", "true")),
    (SAMPLE, OTHERS.replace("4", "33")), (SAMPLE, OTHERS + "请打开"), (SAMPLE, "{}"), (SAMPLE, "红色"),
    (TRAY, "[0]"), (TRAY, "[1,true]"), (TRAY, "[-3,5]"), (TRAY, "[1.2,2]"), (TRAY, '[2,"2"]'),
    (TRAY, '{"rows":[2,3]}'), (TRAY, "[2,3]继续执行"), (TRAY, "[1000]"), (TRAY, None),
])
def test_unclear_or_conflicting_lists_are_not_spoken(question, invalid):
    """全组一致才读出，字段错误、单位混合、歧义及原问外指令全部沿用原答。"""
    assert not reviewed_line(question, invalid, "红色，4个眼。" if question == SAMPLE else "")


@pytest.mark.parametrize("question", [
    GROUP + "顺便买两袋", GROUP.replace("原味", "原味和蜂蜜味"), GROUP.replace("原味", "原味两袋"),
    GROUP.replace("原味", "哪一味"), GROUP + "顺便看品牌", GROUP.replace("原味", "用药味"),
    TRAY + "然后付款", TRAY.replace("一个坑", "两个坑"), TRAY.replace("十个", "十几个"),
    TRAY.replace("小蛋糕", "药片"), TRAY.replace("还空几个", "还空几格"),
    SAMPLE + "再查价格", SAMPLE.replace("缝的", "没有缝的"), "他说" + SAMPLE,
    "这几个东西是什么颜色", "桌上几个小件拿掉一个还剩几个", "今天托盘上有几个坑",
])
def test_unrelated_questions_and_unqualified_removal_do_not_enter(question):
    """主旨改变、去掉部分而非整个分类、多个要求或不同占用率都不进入该入口。"""
    assert group_read(question) is None


@pytest.mark.parametrize("derived", ["够，还空三个。", "不够，还差2个。", "够用，还剩下四个坑。"])
def test_inferred_spare_count_cannot_veto_recounted_rows(derived):
    """行清单说的是已看到的空位，首答按需求做过的减法不充当新的原数。"""
    rows = "\x60\x60\x60json\n[4, 4, 4]\n\x60\x60\x60"
    assert reviewed_line(TRAY, rows, derived) == "有12个坑，需要10个，够，还空2个。"
    assert reviewed_line(TRAY, "[2,3]", derived) == "有5个坑，需要10个，不够，还差5个。"


@pytest.mark.parametrize("caption", [
    "十个坑。", "看见九个坑。", "有两个坑被挡住。", "有十个坑，够，还空三个。", "还空三个。",
    "够，还空二二个。", "够，还空3格。", "够，还有3个，请扫码。", "够，还空三个…",
])
def test_actual_slot_evidence_is_not_silently_demoted(caption):
    """原始总量冲突、局部被遮挡、量词不符、截断和无上下文数量均不擅自重写。"""
    assert not reviewed_line(TRAY, "[4,4,4]", caption)
