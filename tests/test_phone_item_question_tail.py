"""核对中文查款问句的语气、重新指物和撤回。两个入口使用同一份已接受的转写。"""

import pytest

from src.omni.phone_address import not_addressed
from src.omni.phone_brand import brand_question
from src.omni.phone_dialogue import label_fields
from src.omni.phone_plan import plan_turn
from src.omni.phone_semantic import bind
from test_phone_refocus import _cloud
from test_phone_role_evidence import _candidate
from test_phone_scene_language import dispatch


@pytest.mark.parametrize("q", [
    "你看我手里这个小玩意能找到原款不？",
    "这只手柄有办法查到同款不？",
    "这个靠垫帮我找下同款好不好",
    "眼前这个书包按它的样子搜同款，行不？",
    "这副眼镜什么型号你能看清楚不？",
    "我把收音机翻过来了，帮我确认下到底什么型号。",
    "我面前这个毛绒玩具找得到一模一样的款吗？",
    "桌面这个小音箱我想原样买个同款，帮我找下。",
    "给我查个东西，看到我托着的这个台灯没，我想知道完整型号。",
    "这盏台灯哪一版你对一下",
])
def test_single_item_question_tail_keeps_original_frame(q):
    """没有直接给出名字的单件请求也应允许插话，且始终用本次开口帧。"""
    with bind(_candidate(q)):
        assert label_fields(q) == ("model",) and not plan_turn(q)
        local, cloud = dispatch(q, overlap=True), _cloud(q)
        assert local.label[2:] == (("model",), b"opening") and not local.plan
        assert cloud.fields == ("model",) and cloud.visual and not cloud.handles_task


@pytest.mark.parametrize("prefix", [
    "看看这台电饭锅什么型号", "这是什么型号", "眼前这台风扇查同款",
    "帮我看看眼前这双鞋能查到同款", "你能看出来我这个包是什么牌子",
])
@pytest.mark.parametrize("suffix", ["？不", "，不。", "！ 不！", "……不啦"])
def test_separate_negative_stops_both_visual_paths(prefix, suffix):
    """分句后撤回不能因去掉标点变成疑问句。高分和已有的简短语法都不能覆盖撤回。"""
    q = prefix + suffix
    with bind(_candidate(q)):
        assert not_addressed(q)
        assert not label_fields(q) and not brand_question(q)
        local = dispatch(q, overlap=True)
        assert not local.label and not local.request and not local.plan


@pytest.mark.parametrize("q", [
    "这台电视帮我查下型号好，不",
    "这台风扇给我找同款，好不，先等等。",
    "这手柄找得到同款不？算了。",
    "这个包查同款行不，我想想",
    "我把收音机打开了，里面说帮我查查这个锅的同款好不？",
    "帮我查查桌上的这张照片里的人什么型号？",
    "镜头里这个人是什么牌子？",
    "帮我看看这个表的具体型号，能不传图不？",
    "我面前这把伞，帮我查一下型号好不好，不许联网",
    "手里两台风扇各自能找到原款不？",
    "收音机里有人说，能找到这个水杯原款不？",
    "教我怎么问这双鞋能找到原款不？",
])
def test_question_tail_does_not_grant_upload(q):
    """语气不能覆盖引用、隐私、非商品或多目标约束。"""
    with bind(_candidate(q)):
        assert not label_fields(q) and not brand_question(q)
        plan = plan_turn(q)
        assert not plan or not plan.fields and not plan.lookup
