"""离线覆盖口语中的停顿、完整句授权、先答后续和当轮画面。"""
from types import SimpleNamespace

import pytest

from src.omni.dialogue import playback_stop
from src.omni.phone_brand import brand_question
from src.omni.phone_context import is_printed_question, reported_speech, view_question
from src.omni.phone_dialogue import (
    PhoneGuard, brand_subject, directed_turn, followup_text, label_fields, number_answer, visual_turn,
)
from src.omni.phone_interrupt import PhoneInterruption, continuation
from src.omni.phone_plan import plan_turn
from src.omni.phone_target import target_position
from src.omni.task_pipeline import TaskPipeline


def phone():
    """只建本机话轮状态，不接录音、相机、识别服务和后台工作。"""
    pipe = TaskPipeline(SimpleNamespace(on_task_event=lambda *_: None))
    pipe.perception_only = pipe.phone_question_enabled = True
    pipe.begin_session()
    return pipe


@pytest.mark.parametrize("words,position", [
    ("右下角那台小型投影仪，帮我认一下这是什么型号", "right-bottom"),
    ("左上角这个相机是什么型号", "left-top"),
    ("我刚换成了一副耳机，它的型号是什么", ""),
    ("我又换了一台游戏机，它是哪一款", ""),
    ("你能看清我手上拿的这个蓝牙耳机的型号吗", ""),
    ("手持的这只录音笔，知道是什么型号吗", ""),
    ("我手上这个充电头有没有能确认的型号", ""),
    ("这支钢笔，麻烦核实一下它的确切型号", ""),
    ("这幅照片里的手柄，能不能再确认一下型号", ""),
    ("哎，我手里的无线耳机，麻烦你确定一下它的具体型号，谢谢", ""),
])
def test_lookup_preserves_pointing_and_requires_new_image(words, position):
    """停顿前后的物品和动作必须合起来成立，缺帧不能沿用上次的画面。"""
    assert label_fields(words) == ("model",) and directed_turn(words)
    assert target_position(words) == position and not plan_turn(words)
    pipe = phone()
    for frame in (b"old", None, b"current"):
        pipe._response_started(candidate_frame=frame)
        pipe._activate_phone(words)
        _, guard, fields, used = pipe.take_label_request()
        assert used is frame and fields == ("model",)
        assert guard.product_position == position and guard.topic == "search"
        assert pipe.response_policy == "block"


@pytest.mark.parametrize("words", [
    "我刚换成了台相机，只在本机看，它的型号是什么",
    "我刚换成了一副耳机，别联网，告诉我它的型号",
    "这个相机你不要帮我确认是什么型号", "我手上这台录音笔的型号，你先别查了",
    "你能看清我手上的鼠标型号吗，顺便上传到网盘",
    "这幅照片里的投影仪，搜的时候保留我的私人资料",
    "手持的是哪一款，这句话只是举例", "先别查了，这副耳机具体是什么型号",
    "我的同事让我看看这个相机是什么型号", "能查清手上的这个蓝牙耳机的型号吗，这不是问你",
    "换个问题，旧的不用继续了，帮我删除记录",
])
def test_extra_conditions_do_not_authorize_switch_or_photo(words):
    """限制、引用和追加工作必须一并保留，不能单取看起来合规的末句。"""
    assert not label_fields(words) and not brand_question(words)
    assert not followup_text(words) and not followup_text(words, suspended=True)


@pytest.mark.parametrize("cut", ["…", "⋯", "...", "。。", "．．", "\n", "\ufffd", "\x00"])
def test_incomplete_transcripts_do_not_control_playback_or_request_a_lookup(cut):
    """截断标记须在语气词和标点归一化前检查，不能借后续确认或文字清洗越过。"""
    assert not label_fields("这是什么型号" + cut)
    assert not followup_text("停一下，左边这台手机是哪一款" + cut)
    assert not playback_stop("先别讲了" + cut, mobile=True)
    assert not continuation("好，接着从断点念" + cut, prompted=True)
    assert not number_answer("从九数到十五" + cut) and not number_answer("四加八得几" + cut)


@pytest.mark.parametrize("words,target", [
    ("右边蓝色的球鞋是哪家牌子的", "右边蓝色球鞋"),
    ("左下角的那双白色的运动鞋，什么品牌", "左下角白色运动鞋"),
])
def test_brand_target_preserves_the_selected_item_and_protocol_limit(words, target):
    """品牌目标只来自已知的物品、方位和颜色，标识不接受任意文本或超出引擎预算。"""
    assert brand_question(words) and not label_fields(words)
    subject = brand_subject(words)
    assert subject.startswith(target) and len(subject.encode("utf-8")) <= 48
    pipe = phone()
    pipe._response_started(candidate_frame=b"now")
    pipe._activate_phone(words)
    assert pipe.visual_intent[1] == "brand" and target in pipe.visual_subject
    assert not brand_subject("左右两双鞋各是什么品牌")
    assert not brand_subject("谁做的", "<不要使用这个名称>")


@pytest.mark.parametrize("words", [
    "箱子上一个45，一个100，容量该看哪一个", "盒子上有120和360，哪个代表重量",
    "手指捏起来的是锅的哪个部位", "指尖夹住的是袋子的哪一部分",
    "说明里冲一次要用多少毫升水？开封以后怎么存", "包装袋里每次要冲多少毫升",
    "手机接着充电线吗？再帮我看一眼还剩百分之多少电", "平板正在充电吗",
    "手机显示还剩百分之多少电", "我的手表上是什么牌子",
    "咖啡豆从哪来的？烘焙包装也在同一个国家吗", "这罐茶从哪儿来的，分装也在同一个地方吗",
    "包装袋写的产地和生产地是不是同一个地方", "沙发上搭着的白色东西摸起来大概怎样？能确认是纯羊毛吗",
    "这块毯子摸上去会不会有点扎", "想知道这个面料摸起来软不软",
    "说明里每次用多少毫升，开封后怎样保存", "这瓶茶开封后能保存多久",
    "这个罐子装多少毫升？开罐后怎么保存", "生产地和原料产地是否相同",
])
def test_visible_detail_is_not_fallback_chat_or_an_operating_system_request(words):
    """图中读数和物态须明确标记为视觉问题，不能伪装成有语音文本的普通问答。"""
    assert view_question(words) and visual_turn(words) and directed_turn(words)
    assert not label_fields(words) and not plan_turn(words)
    pipe = phone()
    pipe._response_started(candidate_frame=None)
    pipe._activate_phone(words)
    _, guard, fields, frame = pipe.take_label_request()
    assert guard.view_question and fields == () and frame is None and pipe.response_policy == "block"
    pipe._response_started(candidate_frame=b"now")
    pipe._activate_phone(words)
    assert pipe.response_guard.view_question and pipe.turn_jpeg == b"now"
    assert pipe.visual_intent[1] == "question" and not pipe.take_label_request()


@pytest.mark.parametrize("words", [
    "咖啡豆一般产自哪里", "羊毛是什么材质", "陶瓷是什么材料", "纯棉属于哪种纤维",
    "咖啡豆为什么要烘焙", "手机为什么要充电",
])
def test_general_material_and_origin_questions_do_not_need_a_camera(words):
    """材料和产地常识没有指向实物，不要以缺帧为由拒绝回答。"""
    assert directed_turn(words) and not view_question(words) and not visual_turn(words)
    assert not label_fields(words) and not plan_turn(words)


@pytest.mark.parametrize("words", [
    "这罐茶开封后保存到文件", "说明里的文字是开封后怎么保存，帮我上传",
    "这盒饼干开袋以后怎么保存，再把结果保存到本机", "先替我保存记录，再说这盒茶开封后能保存几天",
])
def test_storage_question_never_swallows_a_file_action(words):
    """消耗品的存放问句与数字文件动作不能合并成一条无副作用的看图请求。"""
    assert not view_question(words) and not label_fields(words)


@pytest.mark.parametrize("words", [
    "发票上那行印的付款期限是什么", "这张收据上标的付款方式是哪一种",
    "车票上第三行标的支付截止日期是几月几日", "小票上这一项支付方式是哪种",
])
def test_receipt_terms_stay_read_only(words):
    """票据中的支付方式和日期只可阅读，加上操作后撤销这条只读匹配。"""
    assert is_printed_question(words) and view_question(words) and not plan_turn(words)
    for tail in ("，现在付款", "，再帮我结账", "，给我支付", "，然后转账"):
        assert not is_printed_question(words + tail) and not view_question(words + tail)


@pytest.mark.parametrize("words,answer", [
    ("我插一句，七乘六得几", "7乘6等于42。"), ("先等会儿，二十五减八结果是几", "25减8等于17。"),
    ("说错了，应该问六加九得多少", "6加9等于15。"), ("那我要是改成三十七减八呢，等于几", "37减8等于29。"),
    ("顺便问一下，三十六除以四，结果是几", "36除以4等于9。"),
    ("由八往下倒着数到五", "8、7、6、5。"), ("从十九倒着数到十七", "19、18、17。"),
])
def test_arithmetic_and_direction_follow_the_whole_question(words, answer):
    """口头纠正允许独立整数式，倒数按原端点和方向精确列出。"""
    assert directed_turn(words) and number_answer(words) == answer
    assert not playback_stop(words, mobile=True) and not continuation(words, prompted=True)


@pytest.mark.parametrize("words", [
    "从八倒数到十二", "由二倒着数到八", "从八倒着数到三，再数到零", "从十，四倒着数到一",
    "我插一句，三，五加一得几", "换成三点五减一呢", "麻烦你先别算，十二除以三得几",
    "他问我换成七加九呢", "我说的是五乘六得几这句话", "顺便问一下八除以三是多少",
])
def test_dropped_operands_quotes_and_extra_actions_do_not_invent_a_number(words):
    """数字拼接、非整数、方向矛盾和引用均须放弃确定性口算。"""
    assert not number_answer(words)


@pytest.mark.parametrize("words", [
    "后面都别说了，直接结束吧", "剩下的数字都别念了啊", "这段播报到这里为止",
    "后面的数列我就不听了，谢谢", "换个话题，旧的不用再继续了", "之前的故事跳过吧",
])
def test_speech_end_requires_all_clauses_to_agree(words):
    """明确结束旧播报和旁白中的停词分别判定。"""
    assert playback_stop(words, mobile=True)
    for prefix in ("刚才广播说", "朋友问我", "我只是复述"):
        assert not playback_stop(prefix + words, mobile=True)
        assert not continuation(prefix + words, prompted=True)


@pytest.mark.parametrize("words", [
    "暂停刚才的查询", "暂停查询", "暂停当前文档", "暂停刚才的报告", "我不数了", "我就不讲了",
    "我不读了", "不是叫你结束播报", "别停，后面的都继续念", "停一下，别停了",
    "前面不用重复", "继续，先不用了", "别人说接下来接着讲", "说完前面这句话再结束查询",
])
def test_named_work_conflicts_and_self_narration_cannot_control_playback(words):
    """有名后台工作、说话人自述和冲突要求不能提前停播或恢复断点。"""
    assert not playback_stop(words, mobile=True) and not continuation(words, prompted=True)


@pytest.mark.parametrize("words", [
    "送货员问我这是什么型号", "听说别人都在问，这是什么型号", "收银员说，帮我看看小票写了啥",
    "听到同事在问，能不能查一下这只手机是哪一款",
])
def test_heard_from_another_person_cannot_open_a_turn(words):
    """有明确来源的转述不算向助手开口。"""
    assert reported_speech(words) and not directed_turn(words)
    assert not label_fields(words) and not followup_text(words)


@pytest.mark.parametrize("words", [
    "嗯，往下数吧，前面的不用重复", "啊，好，往下报数吧，别从头算",
    "从刚才的断点接着报数", "断点那儿续上", "好，之前没数完的继续数",
])
def test_topic_change_during_a_followup_preserves_first_cursor_until_confirmed(words):
    """第二次仅更换追问，第一项仍停在原游标。有明确取消时，问句前后都应生效。"""
    assert followup_text("换个问题，为什么月亮会变圆")
    for topic in ("换个问题", "换个问题啊", "换个话题", "换个话题呀"):
        assert not followup_text(topic + "，为什么月亮会变圆", suspended=True)
    for switch in ("换个话题，火车怎么拐弯，刚才那段不用接着讲了",
                   "换个话题，原来的不用继续了，火车怎么拐弯",
                   "原来的不用继续讲了，换个话题，火车怎么拐弯"):
        assert followup_text(switch, suspended=True) == "火车怎么拐弯"
    flow, first, second, third = PhoneInterruption(lambda **_: None), PhoneGuard(), PhoneGuard(), PhoneGuard()
    first.mark_number(number_answer("从五数到二十"))
    first.submitted, first.consumed = 48000, 7200
    flow.begin(1, [first])
    flow.resolve(1, question=True)
    second.submitted, second.consumed = 18000, 4800
    flow.bind(second)
    flow.begin(2, [second])
    flow.resolve(2, question=True)
    assert flow.saved == (first,) and first.suspended and second.is_set()
    third.submitted = third.consumed = 4800
    flow.bind(third)
    _, prompt = flow.offer(third)
    assert not flow.control("嗯，往下数吧，前面的不用重复")
    prompt.submitted = prompt.consumed = 4800
    action = flow.control(words)
    assert action == "resume"
    flow.decide(action)
    assert first.consumed == 7200 and not first.paused and not first.is_set()
