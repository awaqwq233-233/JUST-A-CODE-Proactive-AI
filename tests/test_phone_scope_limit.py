"""整句判断观察目的和授权范围。只使用内存占位帧与模拟连接，不接真实设备。"""

import re
from types import SimpleNamespace

import pytest

from src.omni.dialogue import visual_key
from src.omni.phone_brand import brand_question
from src.omni.phone_cloud import CloudReply
from src.omni.phone_context import is_printed_question, reported_speech, view_question
from src.omni.phone_dialogue import directed_turn, label_fields, visual_turn
from src.omni.phone_plan import plan_turn
from src.omni.phone_product_question import product_question
from src.omni.phone_scene_scope import conversation_question, ordinary_topic
from src.omni.phone_view_only import local_view_required, view_only_question
from src.omni.task_pipeline import TaskPipeline


OPENING = b"\xff\xd8synthetic-opening\xff\xd9"
OBSERVATIONS = [
    ("我把铭牌对着镜头了，别往外传，直接念型号那一栏印的字就好。", True, ("铭牌", "产品代号", "那一栏")),
    ("我把吊牌朝着摄像头，别发出去，就念规格这一行印的数字", True, ("吊牌", "规格", "数字")),
    ("我把商标对准镜头，不要传到云上，念一下上面印的字母", True, ("商标", "字母")),
    ("我手上这张铭牌，别上传，读一下产品型号", True, ("铭牌", "产品代号")),
    ("别上传，把这张图上写着的型号念出来", True, ("这张图", "产品代号")),
    ("这背包不用拿去搜同款，就在本地看看，拉链上刻的小字给我念一下。", True, ("背包", "拉链", "小字")),
    ("这箱子不用拿去搜同款，就在本地看看，把手那儿刻的几个字母，给我念一下。", True, ("箱子", "把手", "字母")),
    ("不许把这张图上传，就在电脑上看看，面前两捆绳子哪个粗？", True, ("面前", "两捆绳子", "哪个粗")),
    ("只在电脑上看看，左边和右边的线哪根粗", True, ("左边", "右边", "哪根粗")),
    ("禁止上传，画面里的两捆线哪一捆更粗", True, ("画面里", "两捆线", "更粗")),
    ("请在本地看一下，这两件毛衣哪件厚？", True, ("两件毛衣", "哪件厚")),
    ("不要把图往外传，帮我数一下这把梳子有几根齿", True, ("梳子", "几根齿")),
    ("你在本地帮我看看这个瓶子里有几粒珠子", True, ("瓶子", "几粒珠子")),
    ("别传，这堆卡片有几张", True, ("卡片", "几张")),
    ("麻烦本地看一眼，别去网上找，这幅海报的主色调是什么？", True, ("海报", "主色调是什么")),
    ("这个杯子什么材质？只在本地看", True, ("杯子", "材质")),
    ("别走云端，这台风扇是什么牌子", True, ("风扇", "品牌")),
    ("先别联网啊，帮我数数我撑的这把伞有几根伞骨。", False, ("这把伞", "几根伞骨")),
    ("别联网我把包装盒朝向镜头，只读功率那栏印的数字", False, ("包装盒", "功率", "数字")),
    ("别搜图，看看我戴着的这顶帽子是什么材质", False, ("帽子", "材质")),
    ("眼前两包纸哪包厚？不用搜图", False, ("眼前", "两包纸", "厚")),
    ("别联网，帮我看眼前这个插座有几个孔", False, ("插座", "几个孔")),
    ("这把扇子有几根扇骨，别联网", False, ("扇子", "几根扇骨")),
]


@pytest.mark.parametrize("question,private,tokens", OBSERVATIONS)
def test_same_view_does_not_grant_tools(question, private, tokens):
    """允许原画面的问答。即使语音转写省略标点，也不可丢掉实体、方位和问题范围。"""
    for text in (question, visual_key(question)):
        assert local_view_required(text) is private
        prompt = view_only_question(text)
        assert prompt and prompt == view_question(text) and is_printed_question(text)
        assert directed_turn(text) and visual_turn(text) and not reported_speech(text)
        assert all(t in prompt for t in tokens)
        assert re.fullmatch(r"[a-z0-9一-鿿]{2,64}", prompt)
        assert not re.search("上传|外传|传出|型号|搜图|同款|联网|云端|查找|记住|调取|是什么物品", prompt)
        assert not any((label_fields(text), brand_question(text), product_question(text), plan_turn(text)))


@pytest.mark.parametrize("question,private,tokens", OBSERVATIONS)
def test_turn_does_not_request_additional_image_or_work(question, private, tokens):
    """有授权的本地与云端模拟会话只能使用该轮已有帧，不能因提到型号和品牌多开一次搜索。"""
    client = SimpleNamespace(phone_usb=True, consent_devices=True, consent_cloud=True, consent_brand_search=True,
                             _brand_allowed=lambda: True, search_validity=lambda *a, **k: lambda: True,
                             count=lambda **events: None)
    cloud = CloudReply(client, SimpleNamespace(disconnected=False), None, "item", True, work=SimpleNamespace(plan=plan_turn))
    cloud.frame = OPENING
    cloud.plan_task(question)
    cloud.confirm_brand(question)
    assert cloud.classify(question) and cloud.visual
    assert cloud.local_view_only is private
    assert not (cloud.handles_task or cloud.fields or cloud.brand_search or cloud.brand_question)
    assert cloud.search_validity is None and cloud.brand_frame is None and cloud.frame is None
    pipe = TaskPipeline(SimpleNamespace(on_task_event=lambda *_: None))
    pipe.perception_only = pipe.phone_question_enabled = True
    pipe.begin_session()
    pipe.user_quiet = lambda: True
    try:
        pipe._response_started(candidate_frame=OPENING)
        pipe._activate_phone(question)
        assert pipe.response_policy == "allow" and pipe.visual_intent[1] == "question"
        if private:
            assert not pipe.response_guard.catalog_at_opening
            assert not pipe.response_guard.frame_permissions
        assert pipe.visual_subject == view_only_question(question) and pipe.turn_jpeg == OPENING
        assert not pipe.take_label_request() and not pipe.take_phone_work() and not pipe.response_guard.brand_requested
        pipe._response_started(candidate_frame=None)
        pipe._activate_phone(question)
        _, guard, fields, frame = pipe.take_label_request()
        assert pipe.response_policy == "block" and not fields and frame is None and guard.view_question
    finally:
        pipe.invalidate()
        pipe.stopped.set()


@pytest.mark.parametrize("text", [
    "别把这张图片传给云端", "请别上传这张图", "照片不要传出去", "我不希望你往外发",
    "請別把這張圖上傳", "只用本机分析一下", "别传给别人，这两件衣服有什么区别",
    "照片别传，帮我看看这个是什么型号", "我还没同意用照片查，哪怕只在本机跑也先别认",
    "禁止外发，请只看当前的画面", "别外传…", "仅在本机处理", "不要让照片离开本地",
])
def test_explicit_local_constraint_is_not_inferred_from_a_successful_prompt(text):
    """禁止外发的判断不以观察获准、可回答或可获得照片为条件。"""
    assert local_view_required(text)


@pytest.mark.parametrize("text", [
    "我只想问一般原理", "别联网", "不要搜图，看看这个", "只看这张照片", "不用搜同款",
    "不要猜，照着念标签", "只凭外观", "不许查价格", "别替我选具体的", "别在网上搜",
    "如果不上传照片技术上行不行", "我跟朋友说不要上传照片，他回我只在本地识图，这两件事冲突吗？",
    "只在电脑本地把图片转成文字，跟上传给网站去识别比，各有什么代价？", "要不要上传图片", None, "",
])
def test_no_implicit_upload_constraint(text):
    """只约束分析方法、讨论授权、转述别人时，不能替用户声称选了本地模式。"""
    assert not local_view_required(text)


@pytest.mark.parametrize("text", [
    "一张照片的分辨率越高，读小字就肯定越准吗？",
    "为啥很多手机的名字后面都跟个专业版的 Pro？不用认我手上的。",
    "我想买个通勤包，一般看哪些地方能知道它结不结实？先别替我挑具体的。",
    "换个问题，一张照片的像素越多，放大以后就一定越清楚吗？",
    "那个先放一下，如果把一张图片转成镜像，里面的英文字母会怎么变？",
    "一张图片压缩得越小就一定越模糊吗", "我打算选购个电饭煲，一般看哪些参数合适",
    "我想买台相机，一般怎么挑镜头？", "要拍清一枚硬币上的字，是移动手机还是放大画面更好？只解释区别。",
])
def test_general_question_remains_interruptible(text):
    """独立提问或切换到常识讨论要能插话，不能因出现拍照、视图和选购物品而要求取景。"""
    assert conversation_question(visual_key(text))
    assert directed_turn(text) and not visual_turn(text) and not view_question(text)
    assert not (label_fields(text) or brand_question(text) or product_question(text) or plan_turn(text))


@pytest.mark.parametrize("text", [
    "想问品牌的话这是什么牌子跟这是什么品牌翻成日语有区别吗",
    "我在写段对话，顾客说这款有别的颜色吗，店员接什么好？",
    "我在设计对白，客户问这台有别的尺寸吗，对方该怎么回复？",
    "如果把同一张图水平翻转，文字看上去会怎么变？",
    "一张图片的像素越多，读小字越准确吗", "为什么常见的名字后面会加数字，不用看我手里这张卡片",
])
def test_dialogue_examples_and_theory_never_measure_the_scene(text):
    """语言表达和拍摄知识不能借用句中的‘这台’‘这款’索取图像或发起检索。"""
    assert ordinary_topic(visual_key(text))
    assert not (visual_turn(text) or view_question(text) or label_fields(text) or plan_turn(text))


@pytest.mark.parametrize("prefix", [
    "我在举例", "举例来说", "这是个例句", "请跟读", "请原样复述", "照着念一下", "朗读句子",
    "他问", "朋友刚刚说", "同事在问", "广播里在说", "我在跟朋友说话", "小王", "不是问你",
    "请不要回答", "我没问你", "帮我转告", "把这句发给老师", "请把下面这句记住", "等我回来再问你",
])
def test_ambient_statements_do_not_gain_interruption_authority(prefix):
    """助手不应因例句、媒体、转述或面向他人的谈话抢走发言权。"""
    assert not conversation_question(visual_key(prefix + "，一张照片越清晰就一定越能识别小字吗？"))


@pytest.mark.parametrize("text", [
    "看图，这两张照片哪个更清晰", "我手上这两只杯子哪个更大？", "这幅海报上写了哪些拍照技巧",
    "你看这张图片，左边和右边哪个更清楚", "这张纸上那个单词翻成中文是什么意思",
    "这两包饼干我要买哪一包更划算", "这个招牌上的英文是什么",
])
def test_visual_anchor_beats_a_discussion_word(text):
    """有眼前实体与明确的观察要求时，不能只因出现翻译或比较词就抹去物件。"""
    assert not conversation_question(visual_key(text))
    assert not ordinary_topic(visual_key(text)) and visual_turn(text)


@pytest.mark.parametrize("other", [
    "顺便拍照", "上传到网站", "把照片转发给他", "记住我说的话", "再查一下同款", "丢进相册",
    "顺便搜型号", "读一下电话号码", "打开电脑", "请查天气", "写一份报告", "插入一个任务",
    "看这页护照", "读我屏幕里的验证码", "提取门牌号码", "识别上面的二维码", "这是别人在问",
    "这只是例子", "别真的看", "我没同意识别", "算了", "取消这条要求", "不要读",
])
def test_extra_actions_do_not_fit_the_local_rewrite(other):
    """混合请求不能因包含‘只在本地’就升级授权。污染任意一端都不提取中间的观察。"""
    for prompt in ("别联网，这两条带子哪一条短", "我把标签对着镜头，禁止外传，念规格那行写的数字"):
        for text in (other + "，" + prompt, prompt + "，" + other):
            assert not view_only_question(text)
            assert not (label_fields(text) or brand_question(text) or product_question(text))
            plan = plan_turn(text)
            assert not plan or plan.kind == "clarify"


@pytest.mark.parametrize("text", [
    "别往外传，离线看看这个屏幕上写的什么号码",
    "别往外传，电脑屏幕上的这几张图片有几个人",
    "这个盒子上有几个用户名，别联网",
    "只在本地看这张照片里有什么账户", "别上传，画面里有几个联系人",
    "只在本地看这个号码有什么用", "我说别上传，在本机看看这是什么品牌",
    "这台机子别上传，我不要分析标签上的数字", "帮我只看当前图，禁止外传，给我查价格",
    "不用传给别人，这个是什么品牌，存到本机记忆",
])
def test_rejected_private_request_does_not_fall_back_to_raw_question(text):
    """私密片段或第二动作在限制观察路径被拒绝后，原始问题也不能被通用识图重新拾起。"""
    assert not (view_only_question(text) or view_question(text) or label_fields(text)
                or brand_question(text) or product_question(text))
    plan = plan_turn(text)
    assert not plan or plan.kind == "clarify"


@pytest.mark.parametrize("seed", [
    "禁止外传这两件衣服哪件厚", "先别联网这把梳子有几根齿",
    "我把标签对着镜头别往外传读一下功率这栏写的字", "这箱子别上传把手那里刻的字母给我念一下",
    "只在本地看这台电视什么牌子",
])
def test_extra_command_or_private_field_inside_a_noun(seed):
    """夹在位置和数量之间的私密字段与操作词不能成为物品名的一部分。"""
    for word in ("地址", "条形码", "护照", "门牌号", "账户", "证件", "姓名", "流水号", "用户", "登录",
                 "二维码", "档案", "发布", "转账", "点开", "发给", "取消", "下单", "拍照", "记住"):
        for i in range(len(seed) + 1):
            text = seed[:i] + word + seed[i:]
            assert not view_only_question(text), text
