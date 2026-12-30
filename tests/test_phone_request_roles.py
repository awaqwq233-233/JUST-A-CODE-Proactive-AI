"""本轮受话人、叙述和用户撤回的边界。仅使用虚构转写和内存中的开口帧。"""

import pytest

from src.omni.phone_address import not_addressed
from src.omni.phone_dialogue import directed_turn, label_fields, visual_turn
from src.omni.phone_plan import plan_turn
from src.omni.phone_semantic import bind, Proposal
from test_phone_refocus import _cloud
from test_phone_scene_language import dispatch


@pytest.mark.parametrize("q", [
    "我把打印机正面转过来了，帮我搜一下这是哪一款。",
    "帮我搜下手里这把修枝剪的同款，握把是橘色的这把。",
    "看我桌上那个胖胖的蓝杯子，帮我搜一下有没有同款。",
    "帮我查我手里这支手电的型号，尾盖上有标记，照着那个搜。",
    "这个扫地机我把盖子打开了，你看里面的标贴查下是哪个型号。",
    "照着眼前这只小锅搜个同款呗。",
    "给你看张沙发的照片，你按照片查一下这款沙发具体叫什么。",
])
def test_concrete_identity_with_additional_detail(q):
    """要求同款的附加线索仍绑定同一开口图，不能生成另一个网页搜索或操作设备。"""
    with bind(Proposal(q, "model", .73, .11)):
        assert label_fields(q) == ("model",) and directed_turn(q) and not plan_turn(q)
        local, cloud = dispatch(q, overlap=True), _cloud(q)
        assert local.label[2:] == (("model",), b"opening") and not local.plan and not local.request
        assert cloud.fields == ("model",) and cloud.visual and not cloud.handles_task


@pytest.mark.parametrize("q", [
    "眼前这个两边有耳朵的小铁架子是拿来干吗的？",
    "你帮我瞅瞅猫碗里还有粮吗，就脚边这个。",
    "我把两块布放一块儿了，你看哪块纹路更密一点？",
])
def test_new_names_only_observe_the_live_scene(q):
    """名称陌生的实体问法只获得当前开口帧，不能替用户搜同款。"""
    with bind(Proposal(q, "view", .63, .08)):
        assert visual_turn(q) and directed_turn(q) and not label_fields(q)
        local, cloud = dispatch(q, overlap=True), _cloud(q)
        assert local.request and not local.plan and not local.label
        assert cloud.visual and not cloud.fields and not cloud.handles_task


@pytest.mark.parametrize("topic", ["view", "model", "weather", "device"])
@pytest.mark.parametrize("q", [
    "前台小姐姐，你们这里能告诉我明天苏州什么天气吗？",
    "导游刚抛了个问题，问大家看面前这个石雕猜猜什么材料。",
    "隔壁邻居发来一段语音，说让孩子看看桌上那本书是什么颜色。",
    "我听见后面有位客人问服务员哪一桌还空着。",
    "我妹刚对着她自己的笔记本喊，帮我读一下剩余电量，结果没开麦。",
    "昨天我出门前问同事，杭州下雨吗，他说带伞。",
    "请看看这个小杯子的材质，算啦，不劳你看了。",
    "屏幕上的那几行字先别替我读，我还要改。",
    "这台电脑现在插着电吗？算我没说，我已经看见了。",
    "这张图里是什么型号？先放放，不需要回答这茬了。",
])
def test_reported_or_retracted_words_cannot_claim_a_turn(q, topic):
    """高分提案也不能把别人的问题或用户自己说完又撤回的内容变成行动。"""
    with bind(Proposal(q, topic, .97, -.12)):
        assert not_addressed(q) and not directed_turn(q) and not plan_turn(q)
        local = dispatch(q, overlap=True)
        assert not (local.plan or local.request or local.label or local.heard)


@pytest.mark.parametrize("q", [
    "我前面排了六个人，后头还有两个，连我在内一共几个？",
    "这里头有什么道理？为什么夜里没云更容易降温呢？",
    "你说‘行’和‘那也行啊’听起来哪个更勉强？",
    "线穿不过针眼，有没有个小窍门？口头教我就成。",
    "天气预报说大雪，这个大字指雪花的大小，还是指雪量？",
    "镜头是定焦的，意思是合焦的位置也不能动吗？",
])
def test_ordinary_conversation_does_not_bind_picture(q):
    """解释词义、讨论方法和口算题不借“这、里、前面”等位置词抢占取景。"""
    with bind(Proposal(q, "view", .76, .11)):
        assert not visual_turn(q) and not plan_turn(q)
        assert directed_turn(q)


@pytest.mark.parametrize("q", [
    "我新接的移动盘就不算了。请报这台电脑内置存储有多大，还有几吉可用。",
    "我出门时把电源线忘在家里了，桌上的这台电脑电量还剩几成？",
    "在外面，帮我看一下厦门今晚预计下雨吗？",
    "我手边的两本台历差了一天，你告诉我这台电脑显示今天几月几号。",
    "我想记一下数，当前电脑这块系统盘可用空间比二十 GB 大不大？",
])
def test_device_and_forecast_never_borrow_a_frame(q):
    """异地天气和机器读数不能借口头位置词取景，也不因“记一下数”去检索记忆。"""
    with bind(Proposal(q, "view", .92, .09)):
        assert not visual_turn(q)
        assert not (task := plan_turn(q)) or task.kind in {"web", "system", "clarify"}
