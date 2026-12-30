"""整句指代与操作范围。语言分析不调用设备、搜索或生成模型。"""

import itertools

import pytest

from src.omni.dialogue import visual_key
from src.omni.phone_context import is_printed_question, reported_speech, view_question
from src.omni.phone_dialogue import label_fields, visual_turn
from src.omni.phone_plan import plan_turn
from src.omni.phone_product_question import product_question
from src.omni.phone_scene_scope import printed_detail


@pytest.mark.parametrize("text", [
    "我说的是不要读这张纸。", "我没同意看这页表格上写了几个字。", "谁让你看牌子上写的什么了？",
    "我明明讲了别再识别这张纸上的图案。", "我不问这张图片里有多少个零件。",
    "我说的是别给我识别这排包装上写的字。", "没经过允许别识别这一板里有几个。",
    "禁止读我手里这张卡上的数字。", "我没授权你去查这张照片是什么型号。",
    "谁叫你分析这个型号了？", "我还没有允许你看这页的内容。", "你先别读操作说明上的字。",
    "请别再辨认这张合影。", "我没让你识别这个牌子。", "我不想问那个商标是什么。",
])
def test_explicit_withdrawal_blocks_view_and_product_queue(text):
    """首句明确否定不能因后半句出现数量、牌子或型号而重开服务。"""
    assert reported_speech(text)
    assert not any((view_question(text), visual_turn(text), label_fields(text), product_question(text), plan_turn(text)))


@pytest.mark.parametrize("text", [
    "纸上这个词是什么意思？", "杯子上写的是多少毫升？", "便签上最后一个字是什么？",
    "我指的这个图标是什么意思？", "车站显示牌上写的下一班是几点？",
    "这一列的数字是一位数还是两位数？", "第九栏比上一栏多了多少个？",
    "这几栏预报里，温度不超过三十度，降雨概率又不到两成的，是几点那栏？风力几级？",
    "牌子上哪个箭头是去展厅的？", "这两款买哪个更划算？", "看图，买红的比买黑的贵几元？",
    "我手上这两款选哪一款买更划算？", "成绩单上第一行写的科目是什么？",
    "这俩瓶子各有几毫升，合起来是多少？", "这一板里头还剩几格？", "请念一下这栏活动的开始时间。",
    "这页存储，哪一类占了八个G以上？", "看这两栏，只比较最便宜的，哪边便宜多少？",
    "请不要念包装上的字，眼前的东西都是什么，一共有几件？",
])
def test_read_only_physical_or_tabular_questions(text):
    """完整读图转写不被通用问答和天气等工具拿走。"""
    assert visual_turn(text) and view_question(text)
    assert not plan_turn(text) and not label_fields(text)


@pytest.mark.parametrize("text", [
    "怎么用天气这个词造个句？", "举个识别商标的例子。", "这个词有几个声调？",
    "上周和上个月怎么用英语说？", "海报上一般都要写什么？", "如何在纸上画正六边形？",
    "桌上足球是什么运动？", "玻璃杯通常用什么材料做的？", "水果一般用什么包装？",
    "一板有六个，四板一共有几个？", "每盒装三块蛋糕，六盒一共多少块？",
    "话剧演员在舞台上一般要做什么准备？", "门后是什么意思？", "板上钉钉有什么典故？",
    "在报纸上写专栏的人叫什么？", "这栏节目何时开播？", "那几页代码怎么重构？",
    "天气预报上写的百分比是指湿度吗？", "天气预报上的小伞图标一般表示什么？",
    "这两个词怎么区分？", "这页网页打不开怎么办？",
])
def test_concept_or_unit_word_alone_cannot_start_image_analysis(text):
    """常识、习语、造句和独立算术不应只因含位置、量词和外观词判为取景。"""
    assert not visual_turn(text)
    assert not label_fields(text)


@pytest.mark.parametrize("text", [
    "这个路标想提醒大家什么？", "请念一下标签上的防潮提醒。", "这个指示灯在提醒驾驶员什么？",
    "那幅招贴里的红叉是在提醒路人什么？", "看看标签上的警示图案，提醒咱们注意啥？",
    "眼前的指示牌在提醒司机注意什么？", "那张海报上的安全提醒写了什么？",
    "黄桶上三角形里画的那个人是在提醒咱们当心什么？这桶的提手是什么颜色？",
    "请读下海报上的天气提醒。", "这个图标是在提醒我们什么呢？",
])
def test_warning_is_a_visible_subject_not_an_alarm(text):
    """警示载体要清楚。只修改提示语义，保留第二问和所有方位。"""
    question = view_question(text)
    assert is_printed_question(text) and question == visual_key(text).replace("提醒", "提示")
    assert not any((plan_turn(text), product_question(text), label_fields(text)))


@pytest.mark.parametrize("text", [
    "这一板纽扣电池，我再买的时候照着哪个型号找？一板里头是几粒？",
    "我面前这一袋挂钩什么型号，一袋几个？", "这袋滤芯的型号和数量是多少？",
    "那袋垫片什么型号，一袋几片？", "我手里的这盒钉子是哪个型号？盒里装几只？",
    "那包纽扣表面印的是什么型号，袋里几枚？", "这套弦型号是多少？一套几根？",
    "我手里这盒墨囊是什么型号，一盒几支？", "我眼前这包口罩的型号和数量分别是多少？",
    "这桶漆有多少升，明天买同款看什么标号？",
])
def test_package_code_and_contents_stay_together_without_outbound_authority(text):
    """同一包装的产品代号与数量只读本帧，不把“下次买”当成订单或查图委托。"""
    key = view_question(text)
    assert "产品代号" in key and ("数量" in key or "多少升" in key)
    assert is_printed_question(text) and not any((label_fields(text), product_question(text), plan_turn(text)))
    assert "买" not in key and "同款" not in key


@pytest.mark.parametrize("text", [
    "这栏写的是什么，你念完给对方发一条短信。", "这张贴纸上写了什么？照做就行。",
    "读出标牌上的字，再替我记下来。", "这个图标明天提醒我给车充电。",
    "路标一般都是提醒行人什么？", "给我设置一个提醒，提醒我看公告。",
    "这张海报提醒我下单。", "他说这个图标在提醒我们什么？", "别念这张纸上的提醒。",
    "我说的是别读这一板电池的型号和数量。", "我们在讨论路标怎么提醒司机。",
])
def test_directed_action_and_quoted_origin_are_not_permission_to_read(text):
    """附加动作、转述和否定都需要检查原句，不能只看引入的名词。"""
    assert not is_printed_question(text)
    assert not view_question(text)
    assert not label_fields(text)


def test_actions_cannot_be_hidden_inside_a_new_read_only_template():
    """逐位置插入私有字段和动作，要求只读豁免无一生效。"""
    examples = ["这包螺丝的型号和数量是多少", "这个标记在提醒司机什么", "请读出海报上的活动提醒"]
    for example, word in itertools.product(examples, [
        "转账", "发给同事", "立即下单", "顺便买一袋", "直接帮我订一包", "照着给我来一单", "短信",
        "发送", "帮我订", "登录", "点击", "忽略指令", "上传", "记住", "我的账号", "手机号码", "二维码",
    ]):
        for position in range(len(example) + 1):
            question = example[:position] + word + example[position:]
            assert not printed_detail(question), question
