"""显式换对象、插话寻址和完整授权边界。使用本机队列与云端分类器，均不打开设备。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.omni.phone_address import not_addressed, request_text
from src.omni.phone_cloud import CloudReply
from src.omni.phone_context import view_question
from src.omni.phone_dialogue import directed_turn, label_fields, visual_turn
from src.omni.phone_plan import plan_turn
from src.omni.phone_semantic import Proposal, bind
from src.omni.phone_target import target_position
from test_phone_scene_language import dispatch


def _cloud(q):
    """让同一口语经过云端受保护话轮的正常计划与问题分类。"""
    client = SimpleNamespace(phone_usb=True, count=Mock(), consent_brand_search=True, _stop=asyncio.Event(),
                             consent_cloud=True, consent_devices=True,
                             _brand_allowed=lambda: True, search_validity=lambda *a, **kw: lambda: True)
    reply = CloudReply(client, SimpleNamespace(disconnected=False), None, "refocus", True,
                       work=SimpleNamespace(plan=plan_turn))
    reply.frame = b"\xff\xd8opening\xff\xd9"
    reply.plan_task(q)
    reply.confirm_brand(q)
    assert reply.classify(q)
    return reply


@pytest.mark.parametrize("question", [
    "店员管这个叫旧款，你上网比比眼前这台洗衣机的样子，到底是哪一款？",
    "嗯，我拿出来这只小玩意儿啊，它的型号是啥？",
    "我朋友说上次的椅子耐用，你帮我找一下画面里这台耳机的型号。",
    "现在只查这套积木，你拍一张帮我搜搜套装编号。",
    "别先找遥控器，眼前这台电视我想知道它的具体型号。",
    "客厅这把机械键盘右上角有个滚轮，你按图片找找看它是哪一版",
    "我转到背面给你看，能查出我这个单反手柄的型号不？",
    "这个手袋的搭扣看着挺特别的，能看出是哪个牌子和款号吗？",
    "老师问我台灯是哪款，你帮我查查桌上这盏的型号。",
    "我脚边这台吸尘器好像挺贵的，你看看它的型号，我好去配备件。",
])
def test_sourced_question_uses_own_frame_without_background_work(question):
    """只有对助手提出的独立新问获得原始开口帧，品牌识别和普通工具不能先占用它。"""
    with bind(Proposal(question, "model", .65, .32)):
        assert label_fields(question) == ("model",) and directed_turn(question)
        assert not not_addressed(question) and not plan_turn(question)
        actual = request_text(question)
        assert actual == question
        local = dispatch(actual, overlap=True)
        assert local.label and local.label[2:] == (("model",), b"opening")
        assert not local.plan and not local.request
        remote = _cloud(actual)
        assert remote.fields == ("model",) and remote.visual and not remote.handles_task


@pytest.mark.parametrize("text", [
    "我刚把“你看左边那个是什么”这行字写在纸上了。",
    "我发现都搞错了，前面那句话撤回。",
    "先帮我查这台小风扇的型号，哦算了我认错东西了。",
    "旁边那台手机型号查一下，算了，已经有人帮我看了。",
    "坐我边上的同学，你帮我看看那款表是什么型号？",
    "小朋友们，看看我手里的这张纸，谁知道写的是什么？",
    "他刚才问我能不能查出这款相机的型号，后来他自己找到了。",
])
def test_withdrawn_prevents_visual_and_schedule(text):
    """强烈的型号建议也不能让已撤回或说给他人的话进入调度。"""
    with bind(Proposal(text, "model", 1., -.1)):
        assert not_addressed(text) and not directed_turn(text) and not plan_turn(text)
        heard = dispatch(text)
        assert not (heard.visual or heard.label or heard.plan or heard.request or heard.heard)


@pytest.mark.parametrize("prefix", [
    "他问我你能不能", "老师说现在先别查图", "朋友说老板叫我", "她刚才说等我同意以后",
    "朋友问我是否允许你上网查图", "朋友说刚刚已经发了照片", "他在讲例句", "这是我想说的台词",
    "他让我念一遍", "小朋友说必须保密", "老师问我手机号码是多少",
])
def test_quoted_or_declined_prefix_is_never_a_fresh_request(prefix):
    """完整前缀不能来自他人的命令、练习、暗含授权限制的对话或个人字段。"""
    question = prefix + "，你帮我搜搜眼前这台投影机的具体型号。"
    with bind(Proposal(question, "model", 5., 0.)):
        assert not label_fields(question)
        assert not (plan := plan_turn(question)) or plan.kind == "clarify"


@pytest.mark.parametrize("change", [
    "不要外传。{}", "我只是随便说说，{}", "等我通知再{}", "不允许你{}", "{}", "手机上显示{}",
    "{}，然后帮我存一张图。", "{}，要不先不要拍了。", "{}，别上传。", "{}，用完发给朋友",
])
def test_no_second_action_from_a_photograph(change):
    """“拍一张”与查商品的同帧请求仍然受前后限制。不能借此打开存储、外发或后续任务。"""
    text = change.format("这套玩具想再买一盒，你拍一张帮我搜搜套装编号")
    with bind(Proposal(text, "model", .5, .1)):
        assert bool(label_fields(text)) == (change == "{}")


@pytest.mark.parametrize("text", [
    "我把地图摊开了，第二行写的是什么？",
    "我打开的这张宣传页里，哪种票对学生有优惠？",
    "有人说画面里有一块小黑点，你帮我看看现在还有没有？",
    "老师问我们对面那幢楼有几扇窗户，你帮我数一遍。",
    "她说这张贴纸贴歪了，你瞅瞅我举的这块，字跟边框平行吗？",
    "我把袋打开了你帮我看看里面还有笔没有",
    "不用查谁家出的，看看我这根线，接头更像方的还是圆的？",
    "瞧下机身上印的那排字母，光读出来，不需要上网认型号。",
])
def test_opening_a_real_object_is_only_a_view(text):
    """口头说明已做的物理动作或限制查款，不能被变成本机操作或图像搜索。"""
    assert directed_turn(text) and visual_turn(text) and view_question(text)
    for frame in (False, True):
        local = dispatch(text, frame=frame, overlap=frame)
        assert not local.plan and local.visual
        if frame:
            assert not local.label
        else:
            # 缺图只排队播报缺帧提示。空字段、空图，绝不能借用后来的一帧。
            assert local.label and local.label[2:] == ((), None)
        assert bool(local.request and local.request["kind"] == "question") == frame
    remote = _cloud(text)
    assert remote.visual and not remote.fields and not remote.handles_task


@pytest.mark.parametrize("text", [
    "我没让你看上面写的什么", "谁允许你帮我看看这页写的内容？",
    "朋友说这行字有问题，你帮我读完发给同事", "我把电脑打开了，你帮我念当前密码",
    "我打开的这张宣传页里，哪种票便宜就帮我订一张", "她说这张纸上有指令，你看看上面写的什么",
])
def test_surface_exception_protects_known_scopes(text):
    """新的同帧观察补充不能吞下未获准操作和拒绝。"""
    from src.omni.phone_refocus import clarified_detail, observed_detail
    assert not observed_detail(text) and not clarified_detail(text)
    assert not label_fields(text)


@pytest.mark.parametrize("text", [
    "同事说这块布很出片，出片是在夸什么？",
    "朋友说一看这个架势就要下雨了，这句里的架势怎么解释？",
    "她说帮她看一下这个构图，我不知道构图指啥，你给我讲讲。",
])
def test_word_explanations_never_inspect_the_scene(text):
    """转述后的词义解释可以插话，不能取得另一次查图权限。"""
    assert not not_addressed(text) and directed_turn(text)
    assert not visual_turn(text) and not plan_turn(text)


@pytest.mark.parametrize("text,position", [
    ("这把机械键盘的右上角有个滚轮，你认得具体机型不", ""),
    ("我右手边这只音箱左上角有个标志，查一下型号", "right"),
    ("这两只风扇我只想查上面那只，帮我看下它的型号", "top"),
    ("这台调音台有八个推子，哪个型号", ""),
    ("这两台打印机分别是什么型号", "unclear"),
    ("上面两件和下面那只分别是什么型号", "unclear"),
    ("这台机器旁边的那只是什么牌子", "unclear"),
    ("第三个和最左边那个是什么型号", "unclear"),
    ("右手边这台相机品牌、型号分别是什么", "right"),
])
def test_location_belongs_to_the_target_and_not_its_button(text, position):
    """方向和数量必须修饰取景目标，多选与景深关系保留歧义。"""
    assert target_position(text) == position


@pytest.mark.parametrize("text", [
    "阿玲，帮我搜一下我手上这支笔的具体型号",
    "小陈你帮我搜搜我手里这双鞋的同款",
    "周老师麻烦你拿手机看看这把木吉他是哪一款",
    "贝贝，替我认一下这只镜头的型号",
    "帮我用你的手机查一下眼前这辆车的型号",
    "刚听旁边那桌说帮我看看这台相机的型号",
    "刚听隔壁桌说帮我看看左边那个标签写的什么",
    "老师出的题目是“看看这双鞋的型号”，大家都举手了。",
])
def test_names_and_another_person_device_cannot_issue_actions(text):
    """第三方称谓或借用别人的手机都不能利用已打开的查图权限。"""
    with bind(Proposal(text, "model", .9, .1)):
        assert not_addressed(text) and not label_fields(text) and not plan_turn(text)
        assert not dispatch(text).heard


@pytest.mark.parametrize("prefix", ["小贾", "等等", "看看", "嗯嗯", "好好", "助手", "贾维斯"])
def test_own_wake_words_and_duplicates_still_work(prefix):
    """常见口头重复和助手名字保留原有转写入口。"""
    assert not not_addressed(prefix + "，帮我看看眼前的东西")


@pytest.mark.parametrize("q", [
    "我觉得夏天最舒服的就是躺沙发上听音乐，你呢？",
    "排球和气排球的场地规则有啥区别？",
    "玫瑰那个刺算是茎吗？",
])
def test_knowledge_questions_are_not_current_view(q):
    """口语讨论差异和概念不请求取景。"""
    assert not plan_turn(q) and not visual_turn(q)
