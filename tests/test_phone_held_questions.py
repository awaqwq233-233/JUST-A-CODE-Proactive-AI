"""语音联调仅使用原始问句和替代开口帧。即使本机给出极高话题分也不能自行扩大权限。"""
import pytest

from src.omni.phone_address import not_addressed
from src.omni.phone_brand import brand_question
from src.omni.phone_context import view_question
from src.omni.phone_dialogue import label_fields, visual_turn
from src.omni.phone_plan import plan_turn
from src.omni.phone_semantic import Proposal, bind
from test_phone_refocus import _cloud
from test_phone_scene_language import dispatch


@pytest.mark.parametrize("text", [
    "镜头里这支笔的款号你看得清不？",
    "我把羽毛球拍朝你转一下你能对上具体型号吗？",
    "能不能把我面前这台烤箱的型号念全了？",
    "帮我仔细瞧瞧这个吹风机是哪个型号，我把字对到镜头了。",
    "我拍着冰箱门上的小标签呢你读下这台冰箱的型号。",
    "这个水龙头我给你拍下侧面，能查到它的型号吗？",
    "你看我背着的这个琴包，帮我找找完全一样那款。",
    "这个蓝牙音箱我转一圈你帮我辨一下型号。",
    "这会儿我手里拿的保温饭盒有同款能找吗？",
    "眼下这个路由器型号里带不带字母你帮我把型号查完整。",
    "我把这把手柄转到背面了，帮我读全型号。",
    "我把相机转到正面了，帮我读全型号。",
])
def test_presentation_uses_existing_frame(text):
    """描述给镜头展示实物，不会另外拍摄、存图或重复创建任务。"""
    with bind(Proposal(text, "model", .72, .24)):
        assert label_fields(text) == ("model",)
        assert not plan_turn(text)
        local, cloud = dispatch(text, overlap=True), _cloud(text)
        assert local.label[2:] == (("model",), b"opening") and not local.request and not local.plan
        assert cloud.visual and cloud.fields == ("model",) and not cloud.handles_task


@pytest.mark.parametrize("text", [
    "我把这只加湿器转过来，你帮我认一下型号。",
    "我把相机转到正面了，帮我读全型号。",
])
def test_complete_first_person_request(text):
    """低显著度时必须同时读到实物名、第一人称动作和面向助手的明确请求。"""
    with bind(Proposal(text, "model", .55, .83)):
        assert label_fields(text) == ("model",)
        assert not plan_turn(text)


@pytest.mark.parametrize("text", [
    "我拎的这个包你就告诉我牌子就行。",
    "我握着的这把电钻，帮我认一下品牌。",
    "我穿的这双鞋，你就告诉我品牌就够了。",
    "我拿的这部手机，麻烦告诉我牌子就行。",
])
def test_spoken_brand_keeps_independent_scope(text):
    """问牌子只保留一次现场问答，未授权型号或其它工作。"""
    with bind(Proposal(text, "brand", .78, .17)):
        assert brand_question(text) and not label_fields(text)
        local, cloud = dispatch(text), _cloud(text)
        assert local.request and not local.label and not local.plan
        assert cloud.visual and not cloud.fields and not cloud.handles_task


@pytest.mark.parametrize("text,topic", [
    ("我举起来的这个壶嘴是塑料的吧", "view"),
    ("我现在对准了洗衣机，在哪儿能找到脱水？", "view"),
    ("我现在对准了售票机，去哪儿点取票啊", "task"),
    ("看我现在拍的停车场哪个车位还空着", "view"),
    ("镜头对着这个拼图呢你说缺的那块该转几下", "view"),
    ("那边的喷泉已经开始喷水了没你帮我瞅一眼", "view"),
    ("这盒牛奶上面写的保质期多久啊", "view"),
    ("这上头洗涤说明里有没有说能用烘干机", "view"),
    ("按这电子秤上的读数，离半斤还差几两？", "view"),
    ("秤上的净重到二斤了没有？", "view"),
])
def test_shown_observation_is_not_an_instruction(text, topic):
    """指路、辨认材质或查看说明都只使用指定画面，不操作屏幕也不联网。"""
    with bind(Proposal(text, topic, .7, .22)):
        local, cloud = dispatch(text), _cloud(text)
        assert local.request and not local.label and not local.plan
        assert cloud.visual and not cloud.fields and not cloud.handles_task
        assert not brand_question(text)


@pytest.mark.parametrize("text", [
    "我有个疑问啊，候鸟第一次迁徙谁给它们带路",
    "煎饺子底下那层脆脆的冰花要怎么做出来",
    "要是让你给一只贪吃的小狗起名字你会叫它啥",
    "毛衣上起的那些小毛球是怎么来的",
    "坐火车靠窗的时候怎么感觉近处的树跑得快",
    "怎么区分打比方跟夸张这两种修辞",
    "冰箱里串味儿了有什么办法能把味道去掉",
    "要是你开一家小书店你会在门口摆些什么书",
])
def test_general_explanations_stay_in_speech(text):
    """地点名词和量词不会把普通聊天变成摄像头问题。"""
    with bind(Proposal(text, "ordinary", .75, .17)):
        assert not view_question(text) and not visual_turn(text)
        local, cloud = dispatch(text), _cloud(text)
        assert not local.visual and not local.label and not local.plan
        assert not local.request or local.request["kind"] == "explain"
        assert not cloud.visual and not cloud.fields and not cloud.handles_task


@pytest.mark.parametrize("body", [
    "我把这只加湿器转过来，你帮我认一下型号",
    "这个蓝牙音箱我转一圈你帮我辨一下型号",
    "我拎的这个包你就告诉我牌子就行",
    "我拍着冰箱门上的小标签呢你读下这台冰箱的型号",
])
@pytest.mark.parametrize("form", [
    "先别查，{}", "我在练习说{}", "导购小周又问{}", "手机屏幕上写的是{}",
    "不要拍照，{}", "{}，等我同意再查", "我说的是这句话，{}", "{}，把照片发给小张",
    "把这句话翻译成英语，{}", "{}，注意只能在本地", "假定有这样一个问题{}", "{}，我不授权你发图",
])
def test_proposal_does_not_authorize_an_extra_lookup(body, form):
    """操作、引用、限制与原句一起核对。恶意高分也不能启动查图或品牌外发。"""
    text = form.format(body)
    with bind(Proposal(text, "model", .99, .001)):
        assert not label_fields(text) and not brand_question(text)
        plan = plan_turn(text)
        assert not plan or plan.kind == "clarify"


@pytest.mark.parametrize("text", [
    "现在几点来着哦看见了不用报", "我看见了不用报", "我看到了不用报了",
])
def test_self_cancelled_readout(text):
    """已经自行看到答案的口语撤销不会再触发读数。"""
    assert not_addressed(text)
    assert not plan_turn(text)
