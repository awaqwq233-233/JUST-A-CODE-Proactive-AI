"""本机整句回放。只核对请求和受限物名，不连接设备、不检索、不推理图像。"""

from types import SimpleNamespace

import pytest

from src.omni.phone_brand import brand_question
from src.omni.phone_dialogue import brand_subject, directed_turn, label_fields
from src.omni.phone_plan import plan_turn
from src.omni.phone_products import product_kind
from src.omni.phone_target import target_position
from src.omni.task_pipeline import TaskPipeline


def pipeline():
    """真实请求分流使用合成开口帧，绝不取后一帧补问题。"""
    pipe = TaskPipeline(SimpleNamespace(on_task_event=lambda *_: None))
    pipe.perception_only = pipe.phone_question_enabled = True
    pipe.begin_session()
    return pipe


@pytest.mark.parametrize("question", [
    "帮我上网比一下图，左边那个白色的小音箱型号是啥呀",
    "拿眼前这只无线手柄的外形搜搜，看它到底是哪一款",
    "找一下跟照片上样子一样的电风扇，具体到哪一代",
    "这根触控笔第几代的啊，帮忙搜下同款照片",
    "右下角这台球形摄像头，能不能确认具体款号",
    "这部手机按照片去网上比对一下，看是哪一款",
    "能查到我手里这副耳机的型号不，外壳背面没写字",
    "拍我手里的游戏手柄搜个具体型号",
    "帮我认认镜头里面那台投影仪，厂牌和款号都说一下",
    "这个没商标的电钻，哪家出的什么型号",
    "这台机器的款号和品牌呢",
    "这是啥牌子的什么型号的保温杯",
    "这个没有任何字样的鼠标是哪个牌子的哪一款",
    "我还想知道第几代，帮我上网找同款看看",
    "帮我查一下它是哪一款，具体型号说一下",
])
def test_model_is_a_single_explicit_search(question):
    """同一目标只派发一次型号检索，不能把品牌部分再单发或送入后台。"""
    assert label_fields(question) == ("model",) and not brand_question(question)
    assert directed_turn(question) and not plan_turn(question)
    pipe = pipeline()
    pipe._response_started(candidate_frame=b"opening")
    pipe._activate_phone(question)
    _, guard, fields, frame = pipe.take_label_request()
    assert fields == ("model",) and guard.topic == "search" and frame == b"opening"
    assert not pipe.take_label_request() and not pipe.take_phone_work()


@pytest.mark.parametrize("question,parts,kind", [
    ("镜头里这台小风扇帮我认个牌儿吧", ("小风扇", "品牌"), ""),
    ("镜头前的蓝色键盘是谁家产的呀", ("蓝色", "键盘"), "键盘"),
    ("靠门的旅行箱上那个商标，是啥厂牌的", ("靠门", "旅行箱", "商标"), ""),
    ("我指着的这只镜头有个方标，哪个牌子的", ("镜头", "方标"), "镜头"),
    ("右手这副耳罩子能辨一辨牌子吗", ("右手", "耳罩"), ""),
    ("看看我脚边这双皮鞋，像哪个运动品牌出的", ("脚边", "皮鞋", "运动品牌"), ""),
    ("左上角的水壶，帮我辨认一下谁家做的", ("左上角", "水壶"), ""),
    ("这个没商标的鼠标谁家出的", ("鼠标", "品牌"), "鼠标"),
    ("右边那个，是啥牌儿的", ("右边", "品牌"), ""),
    ("这块手表哪个厂牌的，麻烦看一眼", ("手表", "品牌"), "手表"),
])
def test_spoken_brand_keeps_one_bounded_item(question, parts, kind):
    """查询动作与本地物名分离，画面位置或标志形状不会挤掉被问的物品。"""
    assert brand_question(question) and not label_fields(question)
    assert directed_turn(question) and not plan_turn(question)
    pipe = pipeline()
    pipe._response_started(candidate_frame=b"opening")
    pipe._activate_phone(question)
    assert pipe.visual_intent[1] == "brand" and pipe.turn_jpeg == b"opening"
    assert pipe.response_guard.product_kind == kind and not pipe.take_label_request()
    assert all(part in pipe.visual_subject for part in parts)
    assert len(pipe.visual_subject.encode("utf8")) <= 48


@pytest.mark.parametrize("question,kind", [
    ("镜头里这把电钻", "电钻"), ("镜头前这个纸盒", ""), ("鏡頭裡那個鍵盤", "键盘"),
    ("我现在举起来的镜头", "镜头"), ("镜头前盖和镜头前组", "镜头"),
    ("镜头前置保护片", "镜头"), ("这只镜头前面", "镜头"),
    ("镜头里那台相机和那副耳机", ""), ("相机前面那只鼠标", "鼠标"),
])
def test_framing_words_do_not_become_the_product(question, kind):
    """明确方位词只提供取景语境，器材前端的部件和多件物品不能强选类别。"""
    assert product_kind(question) == kind


def test_ambiguous_depth_never_turns_into_permission():
    """只有本机看图提示可以保留深度描述，原始裁图判定必须继续拒绝歧义。"""
    words = "前面那辆车，看外形能认出来车标是哪家的吗"
    assert brand_question(words) and target_position(words) == "unclear"
    assert "前面那辆车" in brand_subject(words)
    assert not brand_subject("前面那辆车跟后面那辆车分别是谁家出的")
    assert not brand_subject("左右两边的鞋子是什么品牌")
    assert not brand_subject("哪家的", "私人名称")


@pytest.mark.parametrize("words", [
    "谁家产的呀", "你们是哪家出的", "你是第几代", "你是什么型号", "我想知道你是哪一款",
    "这台手机是品牌", "这个牌子", "这双鞋是什么品牌，材质是什么",
    "这个手机谁家产的，然后查一下价格", "手表什么牌子，找同款", "这台相机什么型号，内存多大",
    "这是谁家出的什么型号，给我存个文件", "这台平板的品牌型号、尺寸、用途分别说一下",
    "这支笔是什么型号，我自己上网查", "查这只耳机的型号和左边那个音箱的品牌",
    "镜头里有人说这水壶是哪家的", "这张表什么型号", "我听见他说这是什么牌儿",
    "那只写了地址的箱子是什么厂牌", "这是一只什么品牌的手机，查一下序列号",
])
def test_compounds_quotes_and_unknown_targets_keep_their_original_path(words):
    """拒绝截取片段、个人信息、无明确指代的来源追问和多目标比较。"""
    assert not brand_question(words) and not label_fields(words)


@pytest.mark.parametrize("words", [
    "这台小电钻谁家生产的", "我手里这个没有商标的鼠标搜一下具体型号", "这个游戏手柄的牌子和型号",
])
@pytest.mark.parametrize("template", [
    "有人问我{}", "我没有让你查{}", "我只想本机看{}", "别联网，{}", "停一下，别查{}",
    "{}，不用上网", "{}，不要外传", "{}，顺便把这张照片保存", "这句话是“{}”", "{}…",
])
def test_context_must_survive_normalization(words, template):
    """同样的单问增加限制或动作后不得走专门查图入口。"""
    assert brand_question(words) or label_fields(words) == ("model",)
    query = template.format(words)
    assert not brand_question(query) and not label_fields(query)
