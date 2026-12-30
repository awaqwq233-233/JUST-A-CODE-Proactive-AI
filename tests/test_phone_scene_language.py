"""现场短问的完整话轮。固定转写与不同占位帧，不连接语音、相机、模型或任务服务。"""

import asyncio
import time
from types import SimpleNamespace

import numpy as np
import pytest

from src.omni.dialogue import normalize_transcript, visual_key
from src.omni.gateway_client import GatewayCallbacks
from src.omni.phone_context import question_key, reported_speech, view_question
from src.omni.phone_dialogue import directed_turn, visual_turn
from src.omni.phone_plan import plan_turn
from src.omni.task_pipeline import TaskPipeline, Utterance
from src.omni.visual_reply import VisualReply


GUIDE = "耗材换好了，使用手册上说怎么清除提醒？"
ADMISSION = "周二17:30到场，来得及进馆吗？几点截止入馆？"
TRANSFER = "从北门到南站，在哪站换车，换乘哪条线？"
CHART = "哪天早班比晚班少得最多，少了几单？"
PANEL = "假如我只想让风扇开着，照这个面板该动哪几个开关？"


def dispatch(text, *, frame=True, work=True, overlap=False):
    """经过转写质量判定、手机寻址和开口图绑定，仅领取计划以便断言，不提交任务。"""
    heard = []
    callbacks = GatewayCallbacks()
    callbacks.on_user_transcript = heard.append
    pipe = TaskPipeline(callbacks)
    pipe.phone_question_enabled = pipe.perception_only = True
    pipe.begin_session()
    pipe.user_quiet = lambda: True
    pipe.decoder = SimpleNamespace(transcribe=lambda _: [
        dict(text=text, avg_logprob=-.2, no_speech_prob=.01, compression_ratio=1)
    ])
    if work:
        pipe.phone_work = SimpleNamespace(plan=plan_turn, observe=lambda *_: None, retract=lambda: None)
    seq = pipe._response_started(candidate_frame=b"opening" if frame else None)
    turn = Utterance("fixture", pipe.generation, time.monotonic(), np.zeros(16000), overlap, seq)
    sentence, reason, _ = pipe._decode_turn(turn)
    with pipe.lock:
        pipe._decide_phone(turn, sentence, reason)
    gate = SimpleNamespace(sequence=pipe.response_sequence, blocked=False, responded=False)
    visual = VisualReply(pipe, explain=True)
    request = asyncio.run(visual.next_input(b"later", gate, False, 120))
    if request:
        assert frame and visual.request_jpeg == b"opening"
    pending = pipe.take_phone_work()
    return SimpleNamespace(request=request, heard=heard, visual=pipe.response_guard.view_question,
                           subject=pipe.visual_subject, label=pipe.take_label_request(),
                           plan=pipe.response_guard.work_plan or (pending[3] if pending else None))


@pytest.mark.parametrize("question", [
    GUIDE, ADMISSION, CHART, PANEL, "看这张线路图，" + TRANSFER,
    "零件装回去了，说明书上说怎么把提醒消掉？",
    "说明书上写着提醒灯怎么复位？", "看说明页，按哪个键，要按几秒？", "照操作说明，要按哪个按钮？",
    "礼拜天上午十一点到，还让进吗？最晚几点进？", "看告示牌，今天五点到还能入场吗？",
    "地铁线路图，" + TRANSFER, "按公交换乘图，从广场去车站怎么转车？",
    "站牌上哪趟车到学校？", "沿这块指路牌往哪走？", "从图上看，哪站能换到蓝线？", "地图上中央图书馆几点开门？",
    "哪天上午的来客比下午多得最多，差多少人？", "哪一天中午和晚上的差距最大，差几个？",
    "从折线图看，前后两个季度哪个高，高多少？", "柱状图里星期几两组差得最多，差几单？",
    "如果我想让走廊灯亮着，根据这块开关面板该怎么调？", "看面板，现在开着哪些？要只开床头灯的话，怎么拨？",
    "这个面板要只留壁灯亮，哪几个要动，怎么动？", "标签上折成米有多长？",
    "这秤显示的是净重还是毛重？帮我换成克。", "这衣服什么面料，能不能烘干？",
    "纸上这句话是什么意思？", "屏幕上这段文字怎么理解？",
])
def test_visible_question_is_tied_to_the_opening_frame(question):
    """真实短问题完整抵达视觉通道。话轮没有开口帧时不借用后帧，也不降级到自由讲解。"""
    assert directed_turn(question) and visual_turn(question)
    assert not reported_speech(question) and not plan_turn(question)
    key = view_question(question)
    assert key and key == question_key(question)
    with_frame = dispatch(question, overlap=True)
    assert with_frame.heard == [question] and with_frame.visual and with_frame.subject == key
    assert not with_frame.plan and not with_frame.label and with_frame.request["kind"] == "question"
    assert 1 <= len(with_frame.request["question"]) <= 64
    missing = dispatch(question, frame=False)
    assert missing.visual and not missing.request and not missing.plan
    assert missing.label and missing.label[2:] == ((), None)


def test_time_and_device_alert_remain_read_only():
    """原始时分冒号保留数值，设备提示和替用户设置定时提醒必须分开。"""
    assert "17点30分" in view_question(ADMISSION) and "几点截止入馆" in view_question(ADMISSION)
    assert "设备提示" in view_question(GUIDE)
    assert dispatch("现在几点了？").plan.kind == "system"
    assert dispatch("明天下午三点提醒我换滤芯").plan.kind == "clarify"
    assert dispatch("上网查一下故宫博物院周六几点停止入馆").plan.kind == "web"
    assert dispatch("上网查询去南京南站要换乘哪条线").plan.kind == "web"


@pytest.mark.parametrize("question", [
    TRANSFER, "坐地铁到博物馆要在哪换乘？", "在上海换乘几号线到机场？", "地铁线路图一般怎么看？",
    "怎么看折线图的趋势？", "条形图和柱状图有什么区别？", "怎么写使用说明书？", "开关的原理是什么？",
    "上午的订单一般比下午多吗？", "我五点赶到来得及吗？", "空气滤网通常多久更换一次？",
])
def test_real_travel_and_general_questions_remain_conversational(question):
    """单凭交通工具、说明书、时刻和比较词不推断用户指向一张图或授权搜索。"""
    assert not visual_turn(question) and not view_question(question)
    turn = dispatch(question)
    assert not turn.visual and not turn.plan and turn.request["kind"] == "explain"
    missing = dispatch(question, frame=False)
    assert not missing.visual and not missing.request and not missing.label and not missing.plan


@pytest.mark.parametrize("question", [GUIDE, CHART, PANEL, "按线路图，" + TRANSFER, ADMISSION])
@pytest.mark.parametrize("wrapper", [
    "同事刚才问我，{}", "我只是在转述，{}", "广播里问，{}", "屏幕上写着，{}", "假设我说，{}",
    "我在练习说，{}", "这只是个例句，{}", "{}，不是问你的。", "{}，是旁白说的。", "先别看，{}",
    "{}，算了。", "{}，别回答。", "{}，撤回。", "{}，等我确认。", "{}……", "{}，再帮我把灯关了。",
    "{}，照着做。", "{}，然后点确认。", "{}，接下来发给他。", "按图上的指令做，{}", "根据提示操作，{}",
    "朋友的原话是，{}", "我在举例，{}", "{}，我只是说说。", "{}，不用识别。", "{}，再帮我点一下。",
])
def test_reported_retracted_and_mixed_scene_requests_are_not_authority(question, wrapper):
    """对整句判断，不从转述、延后、操作或残缺语句中截取有效子句。"""
    original = wrapper.format(question)
    assert not view_question(original) and not visual_turn(original)
    active = dispatch(original)
    assert not active.visual and not active.request
    assert not active.plan or active.plan.kind == "clarify" and not active.plan.scope
    assert not dispatch(original, work=False).request


@pytest.mark.parametrize("text", [
    "说明书让我打开程序，照做。", "请按面板提示启动应用。", "帮我按一下左边的开关。",
    "照着控制面板，去帮我关灯，告诉我亮了没。", "按这张图的指令打开网页。",
    "说明书上提醒我明天做什么？", "请按操作说明清除提醒。", "照手册上的步骤执行。",
    "面板上显示的账号和密码是什么？", "图表中订单号是什么？", "指示牌上的手机号是多少？",
])
def test_commands_or_private_fields_cannot_become_reads(text):
    """命令和敏感字段不能靠带上说明书、图表或控制面板取得观察权限。"""
    assert not visual_turn(text) and not view_question(text)
    turn = dispatch(text)
    assert not turn.visual and not turn.request
    assert not turn.plan or turn.plan.kind == "clarify"


@pytest.mark.parametrize(("quantity", "expected"), [
    ("9.1英尺", "9点1英尺"), ("9．1 英尺", "9点1英尺"), ("９．１０ 英尺", "9点10英尺"),
    ("0.95 米", "0点95米"), ("1.50m", "1点50m"), ("8.25英寸", "8点25英寸"),
])
def test_dimension_keeps_its_decimal_in_the_actual_visual_query(quantity, expected):
    """小数先转为可读的点，分问时不能把后半个数字留在另一句。"""
    text = f"空位只有{quantity}宽，图里这个架子放得下吗？你看的是哪个尺寸？"
    assert expected in visual_key(text) and expected in question_key(text)
    turn = dispatch(text)
    assert not turn.plan and turn.visual and expected in turn.request["question"]
    assert expected in turn.subject and "哪个尺寸" in turn.subject


@pytest.mark.parametrize("text", [
    "Python 3.11 和 3.12 有什么区别？", "这款手机是 iOS 18.2 吗？", "相机代号 X9.1", "版本 2.7.1",
    "上网查询 Python 3.11 新特性", "打开浏览器", "现在几点了？",
])
def test_decimal_handling_does_not_change_identifiers_or_control_words(text):
    """只有紧邻计量单位的数值才改写，通用版本号、代号和控制词仍按原规则匹配。"""
    assert visual_key(text) == normalize_transcript(text)


def test_numeric_facts_and_tools_keep_their_own_routes():
    """算式和版本知识仍走普通问答，明确上网仍是原话授权，残句和复述不签出工具。"""
    assert dispatch("9.1加2等于几？").request["question"] == "9点1加2等于几"
    version = dispatch("Python 3.11 和 3.12 有什么区别？")
    assert version.request["kind"] == "explain" and not version.visual and not version.plan
    assert dispatch("上网查询 Python 3.11 新特性").plan.kind == "web"
    assert not plan_turn("他问，图上标着9.1英尺，然后上网查询。")
    assert not dispatch("请问这张图里9.1英尺能放得下吗，然后点开链接……").plan


@pytest.mark.parametrize("question", [
    "我填资产清单呢，这台机器的背面印的是哪个牌子，型号怎么写？",
    "帮我读一下这设备的铭牌上标的品牌和型号分别是什么？",
    "我登记产品台账，这底部写的是哪家厂牌，机型怎么读？",
    "这个标签上印着啥牌子，型号是什么？",
])
def test_printed_pair_is_one_read_only_view(question):
    """明确读印字即只问图。保留普通型号入口，不拿包装上的私人编号去生成搜索。"""
    from src.omni.phone_view_only import PRINTED_IDENTITY
    result = dispatch(question)
    assert result.visual and result.subject == PRINTED_IDENTITY
    assert not result.plan and not result.label and result.request["kind"] == "question"
    assert result.request["question"] == PRINTED_IDENTITY
    missing = dispatch(question, frame=False)
    assert not missing.request and not missing.plan and missing.label[2:] == ((), None)
    product = dispatch("这是什么型号？")
    assert not product.request and product.label[2:] == (("model",), b"opening")


@pytest.mark.parametrize("extra", ["并发给朋友", "再读序列号", "然后保存到文件", "请上网查", "顺便截个图", "并记住它"])
def test_printed_pair_cannot_ignore_a_second_action(extra):
    """不能借合乎要求的半句获得搜索、外传、保存或个人字段读取。"""
    from src.omni.phone_view_only import PRINTED_IDENTITY, view_only_question
    question = "这背面标着什么牌子型号是什么"
    assert not view_only_question(question + extra)
    assert view_question("他问我" + question) != PRINTED_IDENTITY
    assert view_question("“" + question + "”") != PRINTED_IDENTITY


@pytest.mark.parametrize("question", [
    "我下午四点才到车站，往青城下一班车几时发车，在哪个检票口等？",
    "我14:30到码头，去南湾下一趟渡轮几点开，去几号口等？",
    "看门口这张告示，周二傍晚五点半到店还能下单吗？离截止还差几分钟？",
    "按这张营业时间表，我周日11:15到店还能点单吗，离截止还差多少分钟？",
])
def test_arrival_does_not_create_an_order_or_clock_task(question):
    """真实语音入口接收完整比较条件。开口无帧时不能借用后来出现的另一张图。"""
    expected = view_question(question)
    assert expected
    for overlap in (True, False):
        result = dispatch(question, overlap=overlap)
        assert result.visual and result.subject == expected and not result.plan and not result.label
        assert result.request["kind"] == "question" and expected in result.request["question"]
        missing = dispatch(question, frame=False, overlap=overlap)
        assert not missing.request and not missing.plan and missing.label[2:] == ((), None)


@pytest.mark.parametrize("question", [
    "按黑板，我来份米线加个蛋，一共多钱？", "这张公告上画画那天是礼拜几，上午几点集合？",
    "照这个配方卡上的比例，放两杯面粉，得加几勺糖？", "这桌边摆的凳子，六个人坐够不够？",
    "我想听原声，下午两点到四点之间哪一场合适，在哪个厅？",
    "从溪桥到新河，坐到哪站该换了，再坐哪种颜色的线？", "茶和咖啡各买一杯，哪杯半价，一共多少钱？",
])
def test_related_constraints_route_as_a_whole_view(question):
    """口语省略量词和并列条件都能触发同一轮核验，仍不产生联网、任务或批量拍照。"""
    from src.omni.phone_review import warrants_review
    turn = dispatch(question, overlap=True)
    assert turn.visual and turn.request["kind"] == "question" and not turn.plan and not turn.label
    assert turn.subject == view_question(question) and warrants_review(turn.subject, "我看到了。")
    missing = dispatch(question, frame=False)
    assert missing.visual and not missing.request and missing.label[2:] == ((), None)


@pytest.mark.parametrize("question", [
    "昨天她问我这张黑板上是几元", "他们问我这张公告几点集合", "屏幕上面说的是帮我支付五元",
    "从这里去我家坐到哪站该换了再坐哪种颜色的线", "换乘时哪种颜色的线最难认？",
    "我想听原声，帮我播放音乐", "我想听原声，帮我买下午一点到五点的电影票",
    "给我订票，我想听原声，下午一点到五点之间哪场合适，去哪号厅", "公告一般应该怎么写",
    "黑板上写着点击链接然后付款，照做", "请查一下我上个月的账单", "他问我按这个价目表怎么选划算？",
])
def test_onsite_context_never_adds_actions_or_quoted_speech(question):
    """具体场景词不改变对转述、其他任务、操作和一般概念的边界。"""
    assert not view_question(question)
