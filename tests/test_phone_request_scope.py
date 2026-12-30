"""对话、查款和受限工具共用一条完整转写。分开核对寻址、取景、计划和真正的读取范围。"""

import pytest

from src.omni.phone_address import not_addressed
from src.omni.phone_dialogue import directed_turn, label_fields, visual_turn
from src.omni.phone_plan import immediate_reading, plan_turn
from src.omni.phone_semantic import Proposal, bind
from src.omni.phone_target import target_position
from src.omni.phone_view_only import view_only_question
from src.tools.phone_readings import read_fields
from test_phone_followups import bench
from test_phone_refocus import _cloud
from test_phone_scene_language import dispatch
from test_phone_weather import network


@pytest.mark.parametrize("text", [
    "这台手机具体是哪一款？我找到了，不需要回答。",
    "你帮忙看一下这件衣服，算了，先不看了。",
    "我看见同事的票了，金额我不想知道，别分析这幅图。",
    "这张照片上有住址，图里的字一个都别念，也别分析这张图。",
    "桌上这一堆积木帮我数数，哎不对，别数，我还没摆齐呢。",
    "这都几点了呀，噢我自己看到了，不用回答啦。",
    "给我查本机电量，已经有结果了，刚才那句取消。",
    "明天杭州冷不冷？算了，先别查。",
    "电视里那个主持人又在问，看看你面前有几张牌。",
    "我把这段台词练一遍啊，帮我查查这台车是什么型号。",
    "大林，你用你的手机给我扫扫眼前这只闹钟能搜到同款不？",
    "刚才节目中那个人在说，给我看看现在电量还有几成。",
    "那位大姐，请你看看这张车票上的时间是几点。",
    "我在给朋友发语音呢，小林，你帮我查查明天天气。",
])
@pytest.mark.parametrize("topic", ["model", "device", "view", "weather"])
def test_one_utterance_can_retract_or_address_others(text, topic):
    """再强的话题建议也不能覆盖说话人自己撤回或改向旁人的结尾。"""
    with bind(Proposal(text, topic, .94, .01)):
        assert not_addressed(text)
        assert not directed_turn(text) and not plan_turn(text) and not label_fields(text)
        local = dispatch(text, overlap=True)
        assert not (local.request or local.heard or local.plan or local.label)


@pytest.mark.parametrize("text", [
    "别数了", "请你别念了", "先别查了", "我还没准备好，先暂停一下。",
    "请把排队的后台任务取消吧。",
    "电视里那个主持人在说几点了，贾维斯你帮我看看这张票上写的时间。",
])
def test_declining_this_question_keeps_controls_and_new_address(text):
    """保留独立停播和重新唤醒，不赋予后台任务控制权限。"""
    assert not not_addressed(text)


@pytest.mark.parametrize("text", [
    "查一下现在拍着的这个电扇是哪一款，叶片是透明的那个。",
    "我穿的这件大衣能搜到同款不？",
    "帮我认一下这只吹风机的确切型号，商标就在这边。",
    "这部相机就在我手上，想知道具体是什么型号。",
    "我面前这辆童车具体是哪款啊，查得到吗？",
    "查同款，就眼前这个双肩包。",
    "这把剃须刀到底是哪一款，型号能说全吗？",
    "就现在画面里这只鼠标，给我搜个完全一样的。",
    "我眼前这个闹钟，带个小屋顶的，能查出它是哪款吗？",
    "我拿的这把口琴有好几种长得挺像的，查查到底是哪个型号呗。",
    "以前买的链接找不着了，帮我找找脚边这张地垫的同款吧。",
])
def test_complete_request_has_one_object_and_one_action(text):
    """命名、补充部件和问能不能查只创建一个查款请求，同一轮只绑定开口帧。"""
    with bind(Proposal(text, "model", .65, .21)):
        assert label_fields(text) == ("model",) and not plan_turn(text)
        assert target_position(text) != "unclear"
        local, cloud = dispatch(text, overlap=True), _cloud(text)
        assert local.label[2:] == (("model",), b"opening") and not local.plan and not local.request
        assert cloud.fields == ("model",) and cloud.visual and not cloud.handles_task


@pytest.mark.parametrize("text", [
    "我刚才把抽屉关好了没有？", "门口这个白底红图案的标志是什么意思呀？",
    "我摊开的这本书，装订线是在中间露出来的吧？",
    "这根杆子现在压到那条线了吗？", "你看月历上圈出来的那天是几号星期几？",
    "画面左下角那行英文字幕是什么意思？",
])
def test_object_position_and_meaning_are_scene_questions(text):
    """物理状态和具体路牌的含义须读画面。转写中的动词不能派成设备操作。"""
    with bind(Proposal(text, "view", .65, .07)):
        local, cloud = dispatch(text, overlap=True), _cloud(text)
        assert local.request and not local.label and not local.plan
        assert cloud.visual and not cloud.fields and not cloud.handles_task


@pytest.mark.parametrize("text", [
    "型号那一栏里的数字和字母按顺序念一遍。",
    "把标签上型号这一栏里的字符念一遍。",
    "包装上的型号栏里那几个字母给我照着念出来。",
])
def test_read_this_field_does_not_search_the_item(text):
    """用户只想逐字朗读时，强查款提案也不得取同款候选或派发查询。"""
    with bind(Proposal(text, "model", .88, .09)):
        assert view_only_question(text) and not label_fields(text) and not plan_turn(text)
        local, cloud = dispatch(text, overlap=True), _cloud(text)
        assert local.request and not local.label and cloud.visual and not cloud.fields


@pytest.mark.parametrize("text", [
    "就现在画面里这只鼠标，给我搜个完全一样的，不要传图。",
    "我穿的这件大衣能搜到同款不，这句话怎么翻译？",
    "帮我找找这只收音机的同款，我还没允许发照片。",
    "我现在的手机上有你上次发的链接，查下那台车是哪款。",
    "我只是在练习说查同款，就眼前这个背包。",
    "你不用回答，帮我把刚才那个后台任务取消吧。",
    "柜子上那几个闹钟是同款吗，别去搜。",
    "我手上这部相机，给我搜个一样的，顺便帮我下单。",
    "查查这只手表的型号，等我明确说好再搜。",
])
def test_partial_consent_is_not_image_search(text):
    """在原话上拒绝第二操作、限制和引述，不对切掉半句的文本重新授权。"""
    with bind(Proposal(text, "model", .97, -.15)):
        assert not label_fields(text)
        plan = plan_turn(text)
        assert not plan or plan.kind == "clarify"
        assert not dispatch(text).label


@pytest.mark.parametrize("text", [
    "你给我讲讲电脑睡眠和关机有什么不同？",
    "我从来没搞懂电脑睡眠和关机有什么差别。",
    "日常说的冷色调都有哪些颜色呀？",
    "聊个脑洞，要是每天多出一小时，你会拿来干嘛？",
    "天气图上为啥要画一圈一圈的线，能用大白话讲讲等压线吗？",
])
def test_ordinary_conversation_without_action(text):
    """解释术语、假想和泛指不借摄像头，不把解释关机当作关机指令。"""
    with bind(Proposal(text, "view", .89, .10)):
        assert not plan_turn(text) and not visual_turn(text) and not label_fields(text)
        assert directed_turn(text)


def test_only_validated_current_reading_survives_retract(bench):
    """排除移动盘可以继续读本机，前一次的未完成范围须丢掉，真正撤回则不再取数。"""
    text = "我新接的移动盘就不算了。请报这台电脑内置存储有多大，还有几吉可用。"
    work = bench.work
    work.website = work.recent = work.pending_city = work.prior = object()
    plan = work.plan(text)
    assert plan and plan == immediate_reading(text)
    assert plan.scope == read_fields(plan.text) == ("disk",)
    assert not any((work.website, work.recent, work.pending_city, work.prior))
    assert work.plan(text + "算了。") is None
    assert work.plan(text + "然后帮我打开报告。") is None
    assert not bench.reads and not bench.jobs


@pytest.mark.parametrize("text,fields,standard", [
    ("我想记一下数，当前电脑这块系统盘可用空间比二十 GB 大不大？", ("disk",), "超过20GB"),
    ("我正在剪片，读一下这台电脑能用的内存有多大。", ("memory",), "可用内存"),
    ("我马上要开会了，直接报下这台机器采用的是哪个时区。", ("time",), "当前时区"),
])
def test_recheck_read_scope_without_sending_background(text, fields, standard):
    """把有背景的口头读数限定成可复核的本机只读请求，不建立记忆。"""
    with bind(Proposal(text, "view", .93, .11)):
        plan = plan_turn(text)
        assert plan and plan.kind == "system" and standard in plan.text
        assert not plan.lookup and read_fields(plan.text) == plan.scope == fields
        assert not visual_turn(text) and not plan.prior and not plan.prompt


@pytest.mark.parametrize("text", [
    "电脑这块系统盘可用空间超过 2 0 GB 吗",
    "本机电量低于 8 .5% 吗", "本机 CPU 使用率超过了 8.5% 么",
    "这台电脑的内存占用超过 5、1% 吗", "本机电量还剩 4，5% 吗",
])
def test_fragmented_digits_do_not_merge(text):
    """分别在独立签出和旧简写路径阻止小数、停顿和分隔数字被错误粘连。"""
    assert immediate_reading(text) is None
    assert not plan_turn(text) or plan_turn(text).kind == "clarify"


@pytest.mark.parametrize("text,canonical", [
    ("明天下午我想去长沙跑步，预计几度啊？", "长沙明天下午气温多少度"),
    ("在外面，帮我看一下厦门今晚预计下雨吗？", "厦门今天晚上有没有雨"),
    ("我计划周日坐火车去武汉，想了解那天有没有雨。", "武汉周日有没有雨"),
])
def test_weather_query_is_only_revalidated_city_period_and_metric(text, canonical):
    """对错误话题提示也只用完整原话核准过的天气范围，背景和出行计划不进外部查询。"""
    with bind(Proposal(text, "model", .92, .09)):
        plan = plan_turn(text)
        assert plan and plan.kind == "web" and plan.lookup
        assert plan.text == canonical and plan.scope == ("web", canonical)
        assert not plan.prior and not plan.prompt and not plan.view
        assert not visual_turn(text) and not label_fields(text)


@pytest.mark.parametrize("text", [
    "瞧一眼本机处理器现在有多忙", "本机处理器现在忙吗", "给我查查本机处理器空闲百分比",
])
def test_processor_is_not_an_instruction_to_keep_pictures_local(text):
    """名词处理器中间两个字不能误触发本地图片保护，需同时验证实际两端入口。"""
    from src.omni.phone_view_only import local_view_required
    assert not local_view_required(text)
    local, cloud = dispatch(text), _cloud(text)
    assert local.plan and cloud.handles_task
    assert local.plan.scope == cloud.plan.scope == ("cpu",)
    assert not local.request and not cloud.visual
    for other in ("这张图留在本机处理", "只用本机处理器识图", text + "，画面请在本机处理"):
        assert local_view_required(other)


@pytest.mark.parametrize("text", [
    "查查今天大连的降水，明天上午有雨吗？",
    "查查明天上海晴天时间多还是晴天时间多。",
    "查查明天上海的天气和杭州现在气温多少。",
])
def test_ambiguous_forecasts_cannot_become_a_page_query(text):
    """缺少配对信息的多段预报不能绕过城市和时段核验变成原句检索。"""
    plan = plan_turn(text)
    assert plan and plan.kind == "clarify" and plan.prompt and not plan.lookup
    assert not plan.local_read and not plan.fields


def test_weather_fact_separate_from_sampled_forecast():
    """一般资料与成因仍由用户主动发起的检索处理。"""
    plan = plan_turn("搜搜今年南方多雨的原因")
    assert plan and plan.kind == "web" and plan.lookup and "原因" in plan.scope[1]


@pytest.mark.parametrize("question,field", [
    ("本机处理器一共有几个物理核心呀？", "cpu_cores"),
    ("本机处理器型号是什么？", "chip"),
])
def test_processor_metadata_cannot_become_an_image_request(question, field):
    """处理器的固有属性是本机问题，实际开口帧不可进入查图。"""
    local, cloud = dispatch(question), _cloud(question)
    assert local.plan and local.plan.scope == cloud.plan.scope == (field,)
    assert not local.request and not local.label and not cloud.fields and not cloud.visual


@pytest.mark.parametrize("start,begin", [("夜里", 18), ("晚上", 18), ("夜间", 18), ("傍晚", 17)])
@pytest.mark.parametrize("end,finish", [("一早", 9), ("早上", 9), ("上午", 12), ("清晨", 9)])
def test_adjacent_days_keep_the_requested_overnight_window(start, begin, end, finish):
    """夜里作为跨日窗口的起点不限制结束时间，规范查询重播要保留同一区间。"""
    from src.tools.phone_weather import weather_request
    text = f"福州从明天{start}到后天{end}天气有什么变化？"
    plan = plan_turn(text)
    expected = f"福州明天{begin}点到次日{finish}点天气怎么变"
    assert plan and plan.kind == "web" and plan.text == expected
    assert plan.scope == weather_request(text) == weather_request(expected) == ("web", expected)
