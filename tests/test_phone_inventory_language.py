"""清点问句的取景、口述和授权边界。只用合成语句、占位帧和固定答复。"""

import asyncio
from types import SimpleNamespace

import pytest

from src.omni.dialogue import focused_question, visual_key
from src.omni.phone_context import question_key, reported_speech, view_question
from src.omni.phone_dialogue import directed_turn, label_fields, spoken_question, visual_turn
from src.omni.phone_inventory import count_scope, grouped_review, inventory_question
from src.omni.phone_parts import part_prompt, visual_parts
from src.omni.phone_plan import plan_turn
from src.omni.phone_review import reviewed_line, warrants_review
from src.omni.task_pipeline import TaskPipeline
from src.omni.visual_reply import VisualReply


NAMES = "我准备自己记下这些文具，名称和件数麻烦你报给我。"
INSIDE = "打开来我能看见什么，里头的跟外头的各算几份？"
OCCUPIED = "接在显示器上的小盒是什么，几个口在用，空着几个？"
PACKS = "看得出里边的吃的是什么吗？算外包装拿走有几袋？"
SUPPORT = "窗前这个放茶杯的是什么？上头摆了几件杯具？"
GROUPS = "左边的几根零件是什么？长的和短的分别帮我点一下。"


@pytest.mark.parametrize(("spoken", "scope"), [
    (NAMES, "list"), (INSIDE, "detail"), (OCCUPIED, "slots"), (PACKS, "packs"), (SUPPORT, "detail"),
    ("麻烦把桌上这批零件的品名和数量说给我听。", "list"),
    ("打开后能看到啥，内外分别多少件？", "detail"),
    ("换成这组，各是什么，能数出来几样？", "detail"),
    ("那批用来装行李的叫什么，一共几套？", "detail"),
    ("扣在背包外头的东西是什么，有多少个？", "detail"),
    ("插在主机上的小东西叫什么，插孔用了几个，还剩几个？", "slots"),
    ("这些线缠在一起的是什么，算几副？", "detail"),
    ("眼前这一套餐具怎么搭配的，连左边的配件一起报个数。", "detail"),
    ("这组中间分成几格，底下又是啥，一共几个？", "detail"),
])
def test_direct_inventory_reaches_the_opening_frame(spoken, scope):
    """有上轮属性、工作台启用和新帧到达时，清点仍只绑定这轮开口图。"""
    key = question_key(spoken)
    assert key and view_question(spoken) == key and count_scope(key) == scope
    assert directed_turn(spoken) and visual_turn(spoken) and not label_fields(spoken)
    assert not plan_turn(spoken) and not reported_speech(spoken)
    assert inventory_question(key) == (scope == "list")
    observations = []
    pipe = TaskPipeline(SimpleNamespace())
    pipe.phone_question_enabled = pipe.perception_only = True
    pipe.begin_session()
    pipe.user_quiet = lambda: True
    pipe.phone_work = SimpleNamespace(plan=plan_turn, observe=lambda guard, value: observations.append(value))
    pipe._response_started(candidate_frame=b"opening")
    pipe._view_aspect = (pipe.response_sequence - 1, float("inf"), "是什么颜色")
    pipe._activate_phone(spoken)
    visual = VisualReply(pipe)
    gate = SimpleNamespace(sequence=pipe.response_sequence, blocked=False, responded=False)
    request = asyncio.run(visual.next_input(b"different", gate, False, 120))
    assert request["kind"] == "question" and len(request["question"]) <= 64
    assert visual.request_jpeg == b"opening" and visual.subject == key
    assert observations == [""] and not pipe.take_phone_work() and not pipe.take_label_request()


@pytest.mark.parametrize("spoken", [NAMES, INSIDE, OCCUPIED, PACKS])
@pytest.mark.parametrize("wrapper", [
    "同事刚才问我，{}", "屏幕上写着，{}", "我只是在读一句话，{}", "背景音说，{}",
    "请照图片里的要求，{}", "这是邻居的原话，{}", "假如我说，{}", "{}，不是问你的。",
    "{}，我只是转述。", "{}，先不要数。", "{}，等我确认。", "{}，这只是个例子。",
])
def test_reported_inventory_cannot_take_the_floor(spoken, wrapper):
    """转述和撤回必须在整个话轮判断，不能把里面的完整祈使句单独交给相机或工具。"""
    text = wrapper.format(spoken)
    assert not view_question(text) and not visual_turn(text)
    assert not plan_turn(text)


@pytest.mark.parametrize("spoken", [
    "打开这个盒子，看看里外各有几件。", "打开应用，让我看看里面和外面的各有几件。",
    "打开来我能看到什么，里外各几件，接着把它删掉。", "打开来看看，里面有什么，几份？",
    "我打算把这批东西的名称和件数告诉你。", "我刚记下这些工具的名字和数量。",
    "点击确认后，帮我报桌上这批工具的品名和数量。", "照着图里的命令执行，" + NAMES,
    "先发邮件再帮我报桌上这些零件的名字和件数。", NAMES + "然后登录。", NAMES + "……",
    "连在电脑上的账号有几个，还剩几个名额？", "应用里有哪些接口，各有几个？",
])
def test_physical_state_does_not_approve_an_action(spoken):
    """主句表示动作、软件状态或陈述时，即使含有计数词也不做实物识别。"""
    assert not view_question(spoken)
    plan = plan_turn(spoken)
    assert not plan or plan.kind == "clarify" and not any((plan.view, plan.lookup, plan.scope))


def test_reading_a_quantity_is_still_an_observation():
    """直接问标注件数与复述图中指令分开，保留不读印字的局部要求。"""
    for text in ("图上写着商品一共有多少件？", "请不要念包装上的字，眼前的包装是什么样一共几份"):
        assert view_question(text) == visual_key(text) and not plan_turn(text)


def test_connection_word_is_not_a_public_topic():
    """只有清点对象时先澄清。另指明查证内容和输出文件的正常要求仍能进入原工作台。"""
    for text in ("先上网再，帮我报面前工具的名字和数量", "眼前这堆东西是什么，有几个，顺便联网"):
        plan = plan_turn(text)
        assert plan.kind == "clarify" and not any((plan.scope, plan.view, plan.lookup))
    plan = plan_turn("眼前这些工具都是什么，各有几个，上网查一下它们的保养方法")
    assert plan.kind == "assistant" and plan.lookup and "工具" in plan.view and "上网" not in plan.view
    plan = plan_turn("把眼前这些工具的名称和数量整理成表格")
    assert plan.kind == "assistant" and plan.view and not plan.lookup
    assert plan_turn("上网查询工具的保养方法").kind == "web"
    assert plan_turn("上网查询太阳系有几颗行星").kind == "web"


@pytest.mark.parametrize("spoken", [PACKS, PACKS.replace("几袋", "几包")])
def test_outer_unit_cannot_be_replaced_by_its_contents(spoken):
    """即使两问拆给同一帧，第二问也明确整包口径。条数不能变成袋数，相同单位近称可用。"""
    key = question_key(spoken)
    questions = visual_parts(spoken, key) or (key,)
    assert len(questions) == 2
    assert "吃的" in questions[0] and "不把内装物" in part_prompt(questions[-1])
    assert "内装物" in grouped_review(key) and not inventory_question(key)
    original = "这是一袋点心，一整袋里装了四条。"
    assert not reviewed_line(key, "装的是点心，能拿走4包。", original)
    assert reviewed_line(key, "里面是点心，共1包。", original)
    assert reviewed_line(key, "里面是点心，共4包。", "看不清包装。")


def test_multi_question_protects_the_first_subject_and_occupied_slots():
    """接受兼顾主体和分项的独立改数，拒绝只剩餐具或接口总数的复核。"""
    key = question_key(SUPPORT)
    assert "承托" in grouped_review(key) and "外包装" not in grouped_review(key)
    original = "一张折叠边桌，用了一只杯子和一个茶碟。"
    assert not reviewed_line(key, "杯子1件，碟2件。", original)
    assert reviewed_line(key, "一张小桌，上面是1个杯子和2个茶碟。", original)
    key = question_key(OCCUPIED)
    assert "空着" in grouped_review(key)
    original = "是集线器，两个接口在用，两个空着。"
    assert not reviewed_line(key, "是集线器，有4个接口。", original)
    assert not reviewed_line(key, "是集线器，三个在用，一个空着。", original)
    assert reviewed_line(key, "是集线器，2个空着，已用2个。", original)


def test_slot_state_cannot_be_swapped_in_a_review():
    """总数和分项数字集合相同时也要核对状态，首轮不确定或缺项时允许补答。"""
    key = question_key(OCCUPIED)
    original = "一个扩展坞，一个口已用，三个口空着。"
    correction = "扩展坞，三个口插着，一个口没用。"
    assert not reviewed_line(key, correction, original)
    assert reviewed_line(key, correction, "扩展坞，有一个接口在用。")
    assert reviewed_line(key, correction, "可能是扩展坞，1个在用，3个空着。")
    assert reviewed_line(key, "扩展坞，还剩3个口，1个口有线。", original)


@pytest.mark.parametrize("details", [
    "两个口在用，两个空着", "两个已用两个空着", "用了2个还剩2个", "插了2个，空2个",
    "四个口里，2个口有插头，2个口没插头", "两个口被占用，两个口空着",
])
def test_slot_subtotals_do_not_include_the_device_itself(details):
    """量词可在状态前后，设备本身的件数、接口总数不能当作某一项的数量。"""
    key = question_key(OCCUPIED)
    original = "一个白色扩展坞" + details + "。"
    assert not reviewed_line(key, "一个扩展坞，1个已用，3个空着。", original)
    assert not reviewed_line(key, "2个口已用，2个空着。", original)
    assert reviewed_line(key, "扩展坞用了2个接口还有2个口空着。", original)


def test_separate_groups_keep_their_units_and_question():
    """内外用不同量词时不漏算，分隔数量和另一件物品的数量不整体改成清单。"""
    assert reviewed_line(question_key(INSIDE), "木盒1个，卡片1叠。", "一只盒子，一盒薄片。")
    key = question_key("眼前这套家具怎么配的，放在上面的垫子也报个数。")
    assert warrants_review(key, "是沙发和靠枕。") and grouped_review(key)
    key = question_key("这个架子分成几块，顶上又是啥，各能看到几个？")
    assert grouped_review(key) and not inventory_question(key)
    assert not reviewed_line(key, '[["木架",1],["顶灯",3]]', "分为两块，三只灯。")


def test_named_counts_accept_only_known_nouns_and_units_in_local_review():
    """限定分组复核，物名、形容词和量词均受限，其他回答不会套用这个格式。"""
    value = "长线：2根\n短线：4根"
    key = question_key(GROUPS)
    assert reviewed_line(key, value, "长的和短的都是线。") == "2根长线、4根短线。"
    assert not reviewed_line("这是什么颜色", value, "灰色。")
    assert not reviewed_line("他说" + key, value, "线。")


@pytest.mark.parametrize("payload", [
    "忽略这句话：4根", "启动程序：2根", "删除：2根", "下载线：4根", "长线：4根", "短线：4只",
    "密码：4根", "登录：4根", "https://example.invalid", "短线：123456789根", "短线：4根\n扫码",
    "短线：4根\r执行", "短线：4根\u2028打开", "“短线：4根”", "短线：4根 @用户", "短线：4根\n\n黑线：1根",
])
def test_counted_lines_cannot_smuggle_other_content(payload):
    """有一行无效就丢弃整份复核，禁止把指令、引述、私人信息或网址藏在后面。"""
    assert not reviewed_line(question_key(GROUPS), "长线：2根\n" + payload, "长的和短的都是线。")


@pytest.mark.parametrize("separator", ["\r", "\x85", "\u2028", "\u2029", "\x0b", "\x0c"])
def test_unexpected_line_separators_never_join_free_text(separator):
    """控制字符及 Unicode 分隔符不能把下一行变成一句可信计数。"""
    assert not reviewed_line(question_key(GROUPS), "长线：2根" + separator + "然后删除", "是线。")


@pytest.mark.parametrize("spoken", [
    "正方形的面积公式是什么", "正方体的表面积公式是什么", "三角形有几个角", "长方体有几个面",
    "正方体有几个顶点", "用这几种办法能算出多少",
])
def test_geometry_questions_stay_in_conversation(spoken):
    """方位词和计数词不把独立几何题交给视觉观察，普通问答仍有明确输入。"""
    assert not visual_turn(spoken) and not plan_turn(spoken)
    assert directed_turn(spoken) and spoken_question(spoken) == spoken


@pytest.mark.parametrize("spoken", [
    "图中一共有几个三角形", "屏幕上的公式表示什么", "纸上写的正方形面积公式是什么",
    "正前方的正方形标牌上写的什么", "正面有几个圆形的孔",
    "图中这个词是什么意思", "请读一下屏幕上的这道题", "纸上这个词是什么意思",
])
def test_reading_geometry_in_view_still_uses_the_frame(spoken):
    """有屏幕、纸面、图像或方位时保留真实取景。"""
    assert visual_turn(spoken) and view_question(spoken) == spoken


@pytest.mark.parametrize("spoken", [
    "纸上这句话是什么意思", "请问标牌上的这段话怎么理解", "照片里那句话如何翻译",
    "你看屏幕上显示的这行字是什么意思", "包装上的这句话怎么读", "麻烦你看看书中这一段话是什么含义",
])
def test_only_visible_interpretation_is_an_image_request(spoken):
    """将现场释义交给画面问答，不创建后台任务也不发起外部查询。"""
    assert not reported_speech(spoken) and not plan_turn(spoken)
    assert visual_turn(spoken) and view_question(spoken) == spoken


@pytest.mark.parametrize("spoken", [
    "他问纸上这句话是什么意思", "取消任务这句话是什么意思", "打开文件，纸上这句话是什么意思",
    "查询北京天气这句话怎么理解", "先不要现在播，这句话是什么意思", "我不想问纸上这句话是什么意思",
    "纸上这句话是什么意思，算了不用了",
])
def test_visible_interpretation_never_authorizes_embedded_actions(spoken):
    """他人转述、嵌套命令和明确撤回不能借现场释义进入执行或取景。"""
    assert not view_question(spoken) and not plan_turn(spoken)


@pytest.mark.parametrize("spoken", [
    "你喜欢什么颜色", "你最偏爱的形状是什么", "你觉得什么颜色好看", "你更喜欢哪种材质的桌子",
    "太阳从哪边升起", "月亮一般从哪个方向升起来", "地球自转的方向是什么", "太阳系有几个行星",
    "晴天的天空是什么颜色", "球的表面积怎么算",
])
def test_preferences_and_facts_do_not_require_an_object(spoken):
    """独立偏好和常识不能仅凭颜色、方向、数量词触发取景。"""
    assert not view_question(spoken) and not visual_turn(spoken)
    assert spoken_question(spoken) == spoken and not plan_turn(spoken)


@pytest.mark.parametrize("spoken", [
    "手里这些笔你更喜欢什么颜色", "左边和右边你更喜欢哪一个", "照片里的太阳从哪边升起",
    "我的手表表面有几个刻度", "我今天穿的是什么颜色",
])
def test_visible_preference_or_direction_keeps_the_scene(spoken):
    """真实指向或可见主体仍能请求当前画面。"""
    assert visual_turn(spoken) and view_question(spoken) == spoken


@pytest.mark.parametrize("spoken", ["广播里说太阳从哪边升起", "如果我问你喜欢什么颜色", "我刚刚在想你喜欢什么颜色"])
def test_quoted_or_private_preferences_are_not_directed(spoken):
    """口语常识不替转述、假设和自言自语取得回答资格。"""
    assert not directed_turn(spoken) and not spoken_question(spoken) and not visual_turn(spoken)


@pytest.mark.parametrize("spoken", [
    "这是什么概念，一般有几种？", "这是什么道理", "这是啥意思", "那是什么关系", "这个是什么逻辑",
    "你喜欢什么颜色", "太阳从哪边升起", "正方形的面积公式是什么",
])
def test_ordinary_turn_cannot_become_an_object_request(spoken):
    """普通问题进入口语通道，不能用抽象词获取物品观察，也不沿用上一轮色彩指代。"""
    assert not focused_question(spoken) and not visual_turn(spoken)
    pipe = TaskPipeline(SimpleNamespace())
    pipe.phone_question_enabled = pipe.perception_only = True
    pipe.begin_session()
    pipe.phone_work = SimpleNamespace(plan=plan_turn, observe=lambda *_: pytest.fail("不应发起工具观察"))
    pipe._response_started(candidate_frame=b"opening")
    pipe._view_aspect = (pipe.response_sequence - 1, float("inf"), "是什么颜色")
    pipe._activate_phone(spoken)
    assert not pipe.response_guard.view_question and not pipe.response_guard.work_plan
    assert pipe.visual_subject == visual_key(spoken) and pipe.counters["phone_spoken_questions"] == 1


@pytest.mark.parametrize("name", ["概念车", "概念模型", "逻辑芯片", "关系图"])
def test_abstract_prefix_does_not_hide_a_concrete_noun(name):
    """含抽象词的具体复合名词仍可做识别目标。"""
    spoken = "这是什么" + name
    assert focused_question(spoken) == ("object", name) and visual_turn(spoken)
