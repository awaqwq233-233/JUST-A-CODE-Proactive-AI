"""同一请求改变听者、时态和观察依据，不授权额外动作或借用后续帧。"""

import pytest

from src.omni.phone_address import not_addressed
from src.omni.phone_brand import brand_question
from src.omni.phone_context import reported_speech, view_question
from src.omni.phone_dialogue import directed_turn, label_fields, visual_turn
from src.omni.phone_plan import plan_turn
from src.omni.phone_semantic import Proposal, bind
from test_phone_refocus import _cloud
from test_phone_scene_language import dispatch


@pytest.mark.parametrize("frame", [
    "我刚才跟姑姑讲了{}", "楼道里有个导游喊{}", "表姐儿你帮我{}",
    "等把展柜里的东西搬好再请你{}", "到时候我再让你{}",
    "我在排练，搭档的第一句是{}", "你们跟着读{}", "{}，别费事了",
    "{}，我没在和你讲话", "{}，收回这句，我拿错了",
])
@pytest.mark.parametrize("topic, body", [
    ("model", "看看眼前这台风扇的型号"), ("view", "看看手上这只小瓶里有几颗糖"),
    ("device", "看看电脑电量还剩多少"), ("weather", "查一下下周一珠海有没有雨"),
])
def test_embedded_order_cannot_borrow_the_microphone(frame, topic, body):
    """伪造极高置信分也不能把非当前命令转为新问题、工具或搜图。"""
    text = frame.format(body)
    with bind(Proposal(text, topic, .99, -.25)):
        assert not_addressed(text) and reported_speech(text)
        assert not directed_turn(text) and not label_fields(text) and not brand_question(text)
        assert not plan_turn(text)
        local = dispatch(text, overlap=True)
        assert not (local.heard or local.request or local.label or local.plan)


@pytest.mark.parametrize("text", [
    "我手里这只布偶耳朵上沾泥了没有", "你瞧我手背上的印子是方的还是圆的",
    "你看我戴的这顶帽子和围巾的颜色搭不搭", "我举的这件工具一般用来干啥的",
    "玻璃门上贴的那块黄色图标是什么意思呀",
])
def test_visible_question_binds_only_the_current_frame(text):
    """物理位置和可见属性互证，拿不到开口帧时不替换图片。"""
    with bind(Proposal(text, "view", .8, .05)):
        assert not not_addressed(text) and directed_turn(text) and view_question(text)
        assert not (plan_turn(text) or label_fields(text) or brand_question(text))
        local, cloud = dispatch(text, overlap=True), _cloud(text)
        assert local.request and local.visual and not (local.plan or local.label)
        assert cloud.visual and not (cloud.fields or cloud.handles_task)
        missing = dispatch(text, frame=False)
        assert missing.label[2:] == ((), None) and not missing.request


@pytest.mark.parametrize("text", [
    "给我讲讲水是怎么顺着墙上去的", "要给新年贺卡写哪几个字更贴切",
    "表示赞叹的感叹词是啥意思，举个例子呗", "怎么向同伴解释那个词的来历",
])
def test_general_question_is_conversational(text):
    """完整的解释和选词问题仍可打断，不因位置词、动词或指代触发读图。"""
    with bind(Proposal(text, "ordinary", .75, .16)):
        assert directed_turn(text) and not not_addressed(text)
        assert not (view_question(text) or visual_turn(text) or label_fields(text) or plan_turn(text))
        assert not _cloud(text).visual


@pytest.mark.parametrize("text", [
    "小贾你看看我面前那个牌子是什么颜色", "先不用查，我要数的是这张图里的点，能帮我数吗",
    "我跟前这个花盆里种的叫什么呀", "等一下，你再看看画面里还有没有人",
    "朋友说这块布叫天丝，天丝是什么意思？", "张老师提到过这件事，现在我问你。",
])
def test_audience_cues_do_not_erase_an_independent_turn(text):
    """新寻址、手边的对象和局部限制不得误作整句撤回。"""
    assert not not_addressed(text)



@pytest.mark.parametrize("text", [
    "你认为售货员问哪年生产和问什么型号是同一个意思吗",
    "我在整理聊天记录，里面有一句帮我查查眼前这只手表什么型号，替我拟一个标题",
    "用户原话是帮我搜一下这只锅的同款，我应该向他确认什么",
])
def test_outer_discussion_remains_available_without_search(text):
    """针对引语的措辞或编辑请求不被静音，也不据此授予图搜或任务。"""
    with bind(Proposal(text, "model", .99, .001)):
        assert not not_addressed(text)
        assert not label_fields(text) and not brand_question(text)
        assert not (plan := plan_turn(text)) or plan.kind == "clarify"


@pytest.mark.parametrize("text", [
    "外婆这个相机你知不知道是哪一款",
    "修车师傅麻烦你认一下这台摩托的型号",
    "老师在白板上写了句明天星期几让大家念出来",
    "他在群里发了句这张单子上有几行字",
    "帮我看看这箱有几支笔不用数了我数完了",
    "姐姐手里的那只电筒，啊不用说了我看见了",
    "这张表今天又改了，你读一下。撤回这句，我还没拿到最新版。",
    "前面那位同学你来回答这个图上有几个圆",
])
def test_listener_and_reported_questions_remain_background(text):
    """即便伪造匹配的本地商品分数，转述和已撤回问题也不能进入商品查询。"""
    from test_phone_role_evidence import _candidate
    with bind(_candidate(text)):
        assert not_addressed(text) and not directed_turn(text)
        assert not label_fields(text) and not brand_question(text) and not plan_turn(text)
        turn = dispatch(text, overlap=True)
        assert not (turn.heard or turn.request or turn.label or turn.plan)


@pytest.mark.parametrize("text", [
    "我这雨衣的拉链拉到头了没",
    "你看我这张会员券上有效期写了几号",
    "我这手套有标吗",
    "这根线断了没有",
    "台灯控制器上显示多少档什么模式",
    "前面那块记分牌上两个队各是几分",
    "我对着的这一页小字能读出来么",
    "这端装了一排滚轮有什么用呀",
])
def test_live_details_are_not_public_lookups(text):
    """只核对是否把现场问题送到原始开口图，不把意图命中当成答案正确。"""
    assert not not_addressed(text) and not label_fields(text) and not plan_turn(text)
    assert view_question(text) and not brand_question(text)
    local, cloud = dispatch(text), _cloud(text)
    assert local.request and not local.plan and not local.label
    assert cloud.visual and not cloud.fields and not cloud.handles_task


@pytest.mark.parametrize("text", [
    "小米这款手机是什么型号", "老式这类相机怎么清洁",
    "小贾，麻烦你看一下这个把手", "等我通知你再讲", "别人跟我说辛苦了可以回谢谢吗",
])
def test_product_prefix_or_explicit_question_is_still_addressed(text):
    """物品名、助手名和讨论说法的提问不能只凭前两个字误判受话人。"""
    assert not not_addressed(text)
