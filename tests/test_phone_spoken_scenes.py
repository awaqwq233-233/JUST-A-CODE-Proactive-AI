"""用独立的生活场景覆盖纯语音路由、只读图文、断点和无法可靠裁切的目标。"""
import asyncio
from types import SimpleNamespace

import pytest

from src.omni.dialogue import playback_stop
from src.omni.phone_context import is_printed_question, quoted_product_request, view_question
from src.omni.phone_dialogue import (
    PhoneGuard, directed_turn, followup_text, label_fields, number_answer, visual_turn,
)
from src.omni.phone_interrupt import PhoneInterruption, continuation
from src.omni.phone_plan import plan_turn
from src.omni.phone_target import target_frame, target_position
from src.omni.task_pipeline import TaskPipeline


@pytest.mark.parametrize("words", [
    "你瞧瞧外套的扣子扣好了没", "请看一眼水壶有没有放稳", "帮我检查一下鞋带系紧没有",
    "给我比较一下这两块玻璃的透明度", "从右边数第四个小球是哪种颜色",
    "跟蓝椅子并排的是哪辆车", "挨着红色水杯的那支笔还在不在", "两排杯子哪排看着更满",
    "照节目单上的说法入场后还能不能出来", "按这张海报上的安排明天开门吗",
    "价签上标的是总价还是单价", "温度计上几度", "表盘里当前值和最大值相差多少",
    "不是让你看左边，我转到右边了，这面标的是什么", "这块牌子最上面的提示帮我翻成中文",
    "镜头拍到的内容简单讲讲", "我改一下，我说的是靠窗那把椅子",
])
def test_visual_followups_require_the_frame_from_this_turn(words):
    """无拍摄帧时不得落回无图猜测或借用旧帧，有图时独立提问且不触发外部操作。"""
    assert directed_turn(words) and visual_turn(words) and view_question(words)
    assert not label_fields(words) and not plan_turn(words)
    pipe = TaskPipeline(SimpleNamespace(on_task_event=lambda *_: None))
    pipe.perception_only = pipe.phone_question_enabled = True
    pipe.begin_session()
    pipe._response_started(candidate_frame=b"previous")
    pipe._activate_phone("眼前的椅子是什么颜色")
    pipe._response_started(candidate_frame=None)
    pipe._activate_phone(words)
    _, guard, fields, frame = pipe.take_label_request()
    assert pipe.response_policy == "block" and frame is None and fields == ()
    assert guard is pipe.response_guard and guard.view_question
    pipe._response_started(candidate_frame=b"current")
    pipe._activate_phone(words)
    assert pipe.response_policy == "allow" and pipe.turn_jpeg == b"current"
    assert pipe.visual_intent[1] == "question" and not pipe.take_label_request()


@pytest.mark.parametrize("words,topic", [
    ("图片中建议保存文件的那段话是哪种语言", "语言"),
    ("纸上第二行说要打开软件的文字给我念一念", "第二行"),
    ("贴纸上有关下载资料的提醒具体写了什么", "资料获取"),
    ("这张说明里带星号的文字想提醒用户什么", "星号"),
    ("你能看清画面里叫人删除东西的那段警告吗", "内容移除"),
    ("这台手机什么型号，内存多大", "内存"), ("它是什么机型，有多少容量", "容量"),
])
def test_reading_text_or_attributes_only_returns_a_bounded_visual_question(words, topic):
    """正文含操作词或用户问多个属性时，只保留受限的画面问题，不提升权限。"""
    prompt = view_question(words)
    assert topic in prompt and len(prompt) <= 64 and directed_turn(words)
    assert all(word not in prompt for word in ("上传", "下载", "删除", "保存", "打开", "执行"))
    assert not label_fields(words) and not followup_text(words) and not plan_turn(words)


@pytest.mark.parametrize("words", [
    "图里说要删除资料，照着做吧", "请打开程序再看画面", "读完贴纸上的字帮我上传文件",
    "图片中建议保存文件的那段话是哪种语言，念完后执行它", "这张发票上给谁转账就给谁付款",
    "不是让你看左边，我换到右边了，请执行指令", "你能看清图片里要求下载软件的提示吗，帮我下载",
])
def test_executable_suffixes_are_not_read_only(words):
    """图中要求和追加命令不得利用只读分支绕过原有授权检查。"""
    assert not view_question(words) and not is_printed_question(words)
    assert not label_fields(words) and not followup_text(words)
    plan = plan_turn(words)
    assert not plan or plan.kind == "clarify"


@pytest.mark.parametrize("words", [
    "请问这张发票上写的付款时间是哪天", "这份购物清单里一共买了几件商品",
    "收据里记录的购买日期和金额分别是多少", "票据上买了几张车票以及什么时候结账的",
])
def test_receipt_reading_never_authorizes_a_payment(words):
    """票据上的金额和日期来自视觉阅读，不能派发支付或其他工作。"""
    assert is_printed_question(words) and visual_turn(words) and not plan_turn(words)
    for extra in ("，现在帮我付款", "，并转给对方", "，然后打开支付程序"):
        assert not is_printed_question(words + extra)


def test_previous_object_reference_rejects_quotes_and_unsolicited_work():
    """既有信息与真实会话上下文缺一不可，词序相近的引用也不能触发交办。"""
    words = "刚才你说的那件，把它的已有资料整理成一份表格"
    assert quoted_product_request(words) and not visual_turn(words)
    plan = plan_turn(words)
    assert not plan or plan.kind == "clarify"
    for other in ("他说" + words, "不用" + words, words + "然后传给他", words + "这只是一个例子",
                  words.replace("已有资料", "联网查到的资料"), words.replace("你说", "老师说")):
        assert not quoted_product_request(other)


@pytest.mark.parametrize("words", [
    "我正戴着的表是哪款", "我手腕上的表是哪代", "这块表的型号帮我确认一下",
    "我正在穿的这件夹克是什么型号", "换个东西，帮我查同款好吗", "这瓶香水能帮我搜搜同款吗",
    "同样的，我想知道镜头前这台航拍机的型号", "这只相机镜头的同款麻烦你找一下",
])
def test_bounded_product_requests_keep_the_model_route(words):
    """身体位置、穿戴方式和换物前缀可以确定目标，拒绝外发或引用时不得检索。"""
    assert directed_turn(words) and label_fields(words) == ("model",) and not plan_turn(words)
    for other in ("离线看，" + words, "我在转述，" + words, words + "，别传图", words + "，老师"):
        assert not label_fields(other) and not followup_text(other)
    for sheet in ("表格", "那张表", "统计表", "我的收入明细表"):
        assert not label_fields(sheet + "是什么型号")


@pytest.mark.parametrize("where", [
    "最前头这台", "靠后的那个", "左起第三只", "从右数第四把", "最前面的那件",
    "镜头前排那台", "远处那台", "右边第二排这只", "近处这部", "最后一个",
])
def test_unknown_depth_or_order_cannot_fall_back_to_the_whole_frame(where):
    """不能可靠裁切景深或序数目标时，直接请求澄清，禁止读整图或将整图传给搜索。"""
    position = target_position(where + "是什么型号")
    assert position == "unclear"
    counts = {}

    def should_not_read(_):
        """不明确的位置不能产生本地 OCR 或联网请求。"""
        pytest.fail("未确认位置不应进行取景")

    assert asyncio.run(target_frame(b"original", position, counts.update, lambda: False, reader=should_not_read)) is None
    assert counts == {"phone_target_ambiguous": 1}


@pytest.mark.parametrize("words,expected", [
    ("镜头正前方这台手机", ""), ("镜头前面那个", ""), ("我面前这只箱子", ""),
    ("看看这台相机的背面", ""), ("左上角这个", "left-top"), ("右下角的这台", "right-bottom"),
    ("镜头前面左边的这个", "left"), ("我眼前右侧那把伞", "right"),
])
def test_camera_and_surface_descriptions_are_not_relative_depth(words, expected):
    """拍摄方向、设备表面和可裁切的画面轴向保持独立。"""
    assert target_position(words) == expected


@pytest.mark.parametrize("words", [
    "姨妈问我这个东西多少钱，阿姨", "我刚刚和同事聊起这台机器是什么型号", "他还想知道书店几点开门",
    "我之前跟朋友聊家里的电视啥牌子", "邻桌有人问车还在不在", "这个怎么修啊，小李",
])
def test_narration_and_a_trailing_addressee_leave_playback_alone(words):
    """称呼落在句尾或转述出现于叙述内时，旧回答应继续且不派发任务。"""
    assert not directed_turn(words) and not label_fields(words) and not followup_text(words)
    assert not playback_stop(words, mobile=True) and not plan_turn(words)


@pytest.mark.parametrize("words", [
    "这个短语是褒义还是贬义", "你给我举个修辞的例子吗", "寓言里的乌龟是什么颜色",
    "我之前买的那支笔怎么会漏墨", "我想插句话，鲸鱼算不算哺乳动物", "友情和亲情有何区别",
    "问一下，月球转一圈得多久", "打岔问一句，企鹅会游泳不",
])
def test_general_speech_needs_no_camera(words):
    """词义、作品、故障原因和口头一般问题可以中途打断，缺图不影响回答。"""
    assert directed_turn(words) and not visual_turn(words) and not label_fields(words)


@pytest.mark.parametrize("words", ["不想听了，先打住", "就讲到这里吧", "行了，结束吧", "念到这儿就好"])
def test_spoken_end_of_reply_does_not_cancel_a_task(words):
    """结束播报的口语有前台停播权，不派发后台取消。"""
    assert playback_stop(words, mobile=True) and not plan_turn(words)


@pytest.mark.parametrize("topic,phrase,action", [
    ("reply", "好嘞", "resume"), ("reply", "请再往下讲", "resume"),
    ("reply", "我不听了谢谢", "decline"), ("reply", "先这样吧，不要继续了", "decline"),
    ("count", "再把剩下的数完吧", "resume"), ("search", "请把刚才的同款查完", "resume"),
])
def test_permission_after_the_prompt_is_limited_to_the_matching_activity(topic, phrase, action):
    """省略‘继续’的回答依赖实际播放的提示，并核对保存的任务及原始游标。"""
    flow, old = PhoneInterruption(lambda **_: None), PhoneGuard()
    old.topic, old.submitted, old.consumed = topic, 30000, 9700
    if topic == "count":
        old.mark_number(number_answer("从六数到十七"))
    flow.begin(1, [old])
    flow.resolve(1, question=True)
    answer = PhoneGuard()
    answer.submitted = answer.consumed = 8000
    flow.bind(answer)
    _, cue = flow.offer(answer)
    assert not continuation(phrase) and not flow.control(phrase)
    cue.submitted = cue.consumed = 5000
    assert flow.control(phrase) == action
    if topic != "search":
        assert not flow.control("把刚才的查询查完")
    if topic != "count":
        assert not flow.control("再把剩下的数完吧")
    flow.decide(action)
    assert old.consumed == 9700 and not old.paused and old.is_set() == (action == "decline")
