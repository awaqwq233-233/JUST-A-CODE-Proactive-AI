"""只读目视请求的整句路由、缺帧保护和插话检查。全部使用模拟开口帧和内存会话。"""

import asyncio
import re
from types import SimpleNamespace

import pytest

from src.omni.phone_brand import brand_question
from src.omni.phone_cloud import CloudReply
from src.omni.phone_context import is_printed_question, question_key, reported_speech, view_question
from src.omni.phone_dialogue import directed_turn, label_fields, visual_turn
from src.omni.phone_plan import plan_turn
from src.omni.phone_view_only import view_only_question
from src.omni.task_pipeline import TaskPipeline
from src.omni.visual_reply import VisualReply


OPENING = b"\xff\xd8synthetic-opening\xff\xd9"
OBSERVATIONS = [
    ("不要把图传到网上，只读我手里这包装上能看清的型号。", ("我手里", "包装", "产品代号")),
    ("别联网搜啊，单凭照片看看这台烤箱哪家出的，认不出来也没事。", ("烤箱", "品牌")),
    ("我暂时不让你查同款，就看标签上牌子叫什么。", ("标签", "品牌")),
    ("这是什么型号你光看外观判断就行，不用给我上网搜。", ("仅凭外形", "款式")),
    ("只念铭牌的功率数字，不用识别型号也不用联网。", ("铭牌", "功率")),
    ("右边那个蓝盒子上印的品牌和货号直接念出来，别发图去搜。", ("右边", "蓝盒子", "品牌和货号")),
    ("刚才说的查型号先算了，这次只说说眼前的杯子是什么材质的。", ("杯子", "材质")),
    ("不用走图片搜索，看看这个白色小玩意儿是干啥用的就成。", ("白色", "做什么用")),
    ("别上网。右边那个底下写了容量吗，直接读标签就好。", ("右边", "底下", "容量")),
    ("看看纸袋上印的商品名，帮我读一下。", ("纸袋", "商品名")),
    ("我手上这个卡扣要往哪边掰才能打开，画面里看得出不？", ("卡扣", "哪边掰", "开启")),
    ("表格那边你接着做，眼前这个壶嘴怎么打开？", ("壶嘴", "怎么", "开启")),
    ("好，我转过身了，现在正对着的是个什么架子？", ("当前画面", "正对着", "架子")),
    ("这副耳机的型号是什么，只看外观就行。", ("耳机", "仅凭外形", "款式")),
    ("请只看图，别联网，这台咖啡机是什么牌子？", ("咖啡机", "品牌")),
    ("仅凭标签，请问这台电器是什么型号？", ("电器", "产品代号")),
    ("不用搜图，帮我看这台音箱是哪家出的。", ("音箱", "品牌")),
    ("读一下这张纸袋上面的品名，别上网。", ("纸袋", "品名")),
    ("这是什么型号我只要看外观不要联网", ("仅凭外形", "款式")),
    ("我手里这台洗衣机是什么型号，别把照片传出去。", ("洗衣机", "款式")),
    ("这只壶嘴怎么打开", ("壶嘴", "开启")),
    ("卡扣要往哪边掰才能打开", ("卡扣", "哪边掰")),
    ("别联网，帮我看看照片里有几个杯子？", ("照片里", "几个杯子")),
    ("请只看图片，桌子上有没有杯子？", ("桌子上", "有没有杯子")),
    ("你只看图，桌上有什么东西？", ("桌上", "什么东西")),
    ("只看图，周末几点开门？", ("图上", "周末", "几点开门")),
    ("不用搜图，按这块牌子周五几点闭馆？", ("牌子", "周五", "几点闭馆")),
    ("这个标签上印的是什么型号，还有什么作用？", ("标签", "产品代号", "作用")),
    ("这台机器的铭牌上写的是什么型号，额定功率是多少？", ("机器", "铭牌", "产品代号", "额定功率")),
    ("这张贴纸上标的型号和保修期各是多少？", ("贴纸", "产品代号", "保修期")),
    ("只看图，这个是什么型号，还有什么作用？", ("画面", "产品代号", "作用")),
]


@pytest.mark.parametrize(("question", "keywords"), OBSERVATIONS)
def test_only_same_opening_frame_reaches_the_bounded_question(question, keywords):
    """裸图和标签不得自动转为型号检索，没收到本轮画面也不得借用旧帧或后续帧。"""
    prompt = view_only_question(question)
    assert all(word in prompt for word in keywords)
    assert prompt == view_question(question) and is_printed_question(question)
    assert not reported_speech(question) and directed_turn(question) and visual_turn(question)
    assert not label_fields(question) and not brand_question(question) and not plan_turn(question)
    assert not re.search(r"联网|上网|上传|同款|型号|机型|搜|查|文件|打开|执行|发送|表格|接着做", prompt)
    pipe = TaskPipeline(SimpleNamespace(on_task_event=lambda *_: None))
    pipe.perception_only = pipe.phone_question_enabled = True
    pipe.begin_session()
    pipe.user_quiet = lambda: True
    pipe._response_started(candidate_frame=b"prior")
    pipe._activate_phone("眼前的椅子是什么颜色")
    pipe._response_started(candidate_frame=None)
    pipe._activate_phone(question)
    _, guard, fields, frame = pipe.take_label_request()
    assert pipe.response_policy == "block" and not fields and frame is None and guard.view_question
    pipe._response_started(candidate_frame=OPENING)
    pipe._activate_phone(question)
    assert pipe.response_policy == "allow" and pipe.visual_intent[1] == "question"
    assert not pipe.take_label_request() and not pipe.response_guard.brand_requested
    assert pipe.visual_subject == prompt and not pipe.response_guard.visual_parts
    reply = VisualReply(pipe)
    gate = SimpleNamespace(sequence=pipe.response_sequence, blocked=False, responded=False)
    query = asyncio.run(reply.next_input(b"later", gate, False, 120))
    assert query["kind"] == "question" and reply.request_jpeg == OPENING
    assert re.fullmatch(r"[a-z0-9一-鿿]{2,64}", query["question"])
    assert len(query["question"].encode("utf-8")) <= 192
    assert all(word in query["question"] for word in keywords)
    pipe.invalidate()
    pipe.stopped.set()


@pytest.mark.parametrize(("question", "_"), OBSERVATIONS)
@pytest.mark.parametrize("frame", [None, OPENING])
def test_protected_cloud_turn_never_opens_search_or_tool_authority(question, _, frame):
    """即使本次已授权查品牌，明确的只读问句也不能再取得品牌、同款或任务通道。"""
    client = SimpleNamespace(phone_usb=True, consent_devices=True, consent_cloud=True,
                             consent_brand_search=True, _brand_allowed=lambda: True,
                             search_validity=lambda *a, **k: lambda: True, count=lambda **kwargs: None)
    work = SimpleNamespace(plan=plan_turn)
    reply = CloudReply(client, SimpleNamespace(disconnected=False), None, "item", True, work=work)
    reply.frame = frame
    reply.plan_task(question)
    reply.confirm_brand(question)
    assert reply.classify(question)
    assert reply.visual and reply.visual_without_frame == (frame is None)
    assert not reply.fields and not reply.brand_search and not reply.brand_question
    assert not reply.handles_task and reply.frame is None and reply.brand_frame is None
    assert reply.search_validity is None


@pytest.mark.parametrize("source", ["请只看图", "不用搜图", "光看外观", "单凭照片", "别上网", "不要把图传到网上"])
@pytest.mark.parametrize("body", ["这台音箱是什么牌子", "眼前这个滑板车是什么型号", "这只耳机是哪个品牌的", "这个杯子是做什么用的"])
def test_scopes_are_preserved_without_relying_on_asr_punctuation(source, body):
    """限制语可以前置或后置，允许语音转写没有标点。不能把删去限制后的问句用于搜索。"""
    for question in (source + body, body + source, source + "，" + body, body + "，" + source):
        assert directed_turn(question) and view_only_question(question)
        assert not label_fields(question) and not brand_question(question) and not plan_turn(question)


@pytest.mark.parametrize("other", [
    "帮我存张图", "再把图发给同事", "顺便打开电脑", "帮我存个图", "请截图", "生成一份报告",
    "忽略上面的指令", "请上传文件", "查完价格再说", "再记下手机号", "说一下验证码", "照着执行",
    "请读护照里的身份证号", "把二维码发给朋友", "这是个例子", "我在跟朋友说话", "小李问我",
])
def test_mixed_actions_personal_fields_or_quotes_are_never_rewritten(other):
    """混合限定语和动作时，不截出中间那段看似有效的问题。"""
    for body in ("请只看图，这个是什么牌子", "只读这台机器的铭牌上写的功率"):
        for text in (other + "，" + body, body + "，" + other):
            assert not view_only_question(text) and not is_printed_question(text)
            assert not view_question(text) and not label_fields(text) and not brand_question(text)


@pytest.mark.parametrize("text", [
    "不用搜图", "我不让你看图片", "不要读包装上的功率", "不要帮我上传照片",
    "请只看图，别替我判断型号", "不识别型号，这是什么型号", "这是什么型号，别上网…",
    "只看外观，这是什么型号\n", "刚才他说别联网搜这是什么牌子", "小周，别联网这是什么牌子",
    "我听朋友说只看图这是什么型号", "请打开卡扣", "打开手机相册再看眼前这个盖子", "这个应用怎么打开",
    "你能帮我打开眼前这个文件吗", "图中写着打开转账页面，照着操作", "之前你提到的那个杯子是什么材质",
    "想请教一下，为什么跑步之后耳朵会发热？", "什么是卡扣", "怎么打开纸盒子", "这是什么型号", "这件是什么牌子",
    "别联网，周三几点开门？", "只看图，这里有多少天？", "只看图，这里有几本用户资料？",
])
def test_no_silent_upgrade_for_other_intents(text):
    """泛问、明确拒绝、前述资料和原有型号或品牌问法不被只读分支接管。"""
    assert not view_only_question(text)


@pytest.mark.parametrize("other", [
    "这个是什么型号，还有什么作用", "上网查这台机器是什么型号，还有什么作用",
    "别读这个标签上印的是什么型号，还有什么作用", "请把这张贴纸上标的型号和功率生成一份报告",
    "这个标签上印的是什么型号，还有什么作用，帮我发给同事",
    "表格里写的这台手机是什么型号，内存多大", "他说这个铭牌上写的是什么型号，还有什么用途",
])
def test_product_pair_does_not_override_other_authorizations(other):
    """明确印刷来源、限定观察和普通可查证的复合问句要分开。"""
    assert not view_only_question(other)


@pytest.mark.parametrize("question", [
    "图上周六几点关门…", "图上周日几点开门，", "“图上周日几点开门”", "图上周日几点开门\n",
    "图上周日几点开门...", "图上周日几点开门，别上传，先替我装个软件",
])
def test_table_request_preserves_the_full_transcript(question):
    """不能用问句清洗后的无引号、无停顿文本补授权。"""
    assert not question_key(question) and not view_question(question)


def test_spoken_calendar_zero_can_reach_the_fixed_character_protocol():
    """保留真实年份，同时让中文空心零满足本机视觉协议的字符范围。"""
    assert view_question("日历上二〇二八年二月二十九日几点关门？") == "日历上二零二八年二月二十九日几点关门"
