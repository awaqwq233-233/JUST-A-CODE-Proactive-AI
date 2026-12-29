"""用合成开口帧、正式本地话轮和任务收件箱验证跨场景转接，不打开声卡、相机或网络。"""
import asyncio
import base64
import json
from queue import Queue
import time
from types import SimpleNamespace

import pytest

from src.brain.model_config import BAILIAN_35B, MODEL
from src.omni.gateway_client import GatewayClient
from src.omni.phone_answer import refine_answer, visual_prompt
from src.omni.phone_context import reported_speech, resolve_view, view_aspect, view_question
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import public_observation, public_subject
from src.omni.phone_review import LocalReview, product_hint, reviewed_line, warrants_review
from src.omni.phone_work import PhoneDesk
from src.omni.task_pipeline import TaskPipeline
from src.omni.task_speech import TaskSpeechQueue


FRAME = b"\xff\xd8" + b"approved-current-frame" * 3 + b"\xff\xd9"


@pytest.fixture
def local():
    """创建正常启动过的任务代次，用固定的当前帧替代来电设备。"""
    owner = SimpleNamespace(brain_model=MODEL, task_overview=lambda: {"active": 0, "queued": 0})
    desk = PhoneDesk(owner)
    client = GatewayClient(phone_usb=True, transcription_enabled=True, consent_devices=True, phone_work_factory=desk.open)
    client._listening = True
    client._remaining_inputs = 80
    client._devices = SimpleNamespace(playback=Queue(), pending_output=[], playback_active_until=0.,
                                      test_frame=lambda: FRAME)
    pipe = TaskPipeline(client.callbacks, decoder_factory=lambda *_: None)
    pipe.perception_only = True
    pipe.begin_session()
    pipe.phone_question_enabled = True
    pipe.phone_work = desk.open()
    pipe.segmenter = SimpleNamespace(frames=[], discarding=False, last_speech_at=0., speech_started_at=0.)
    client._pipeline = pipe
    client._speech = TaskSpeechQueue(pipe, client.callbacks)
    words = []
    client.callbacks.on_text_delta = words.append
    try:
        yield client, pipe, desk, words
    finally:
        pipe.invalidate()
        pipe.stopped.set()
        desk.close()


def ask(pipe, question, frame=FRAME):
    """通过正式派发器投递一条已经完成转写的用户问题。"""
    with pipe.lock:
        pipe._response_started(candidate_frame=frame)
        pipe._activate_phone(question)
        return pipe.response_guard


@pytest.mark.parametrize("question", [
    "眼前桌子上有什么？", "左边那把椅子看起来是什么材质？", "画面里有几只猫？", "帮我看看右边的物品有什么用",
    "把那行日文翻译一下", "指出红色瓶盖的位置", "先概括周围环境",
])
def test_frame_connected_questions(local, question):
    """用途、属性、翻译及空间问题都绑定开口图，不会凭物品名自动派发长任务。"""
    _, pipe, _, _ = local
    assert view_question(question)
    guard = ask(pipe, question)
    assert guard.view_question and pipe.turn_jpeg is FRAME
    assert pipe.visual_intent and not pipe.take_phone_work() and not pipe.take_label_request()
    assert pipe.response_policy == "allow"


@pytest.mark.parametrize("question", ["它是什么材质？", "手里的东西有什么用？", "画面里有几本书？"])
def test_missing_frame_does_not_attach_later_picture(local, question):
    """缺帧时的查询不会等下一件物品的帧，也不会保留已过期的画面指代。"""
    _, pipe, _, _ = local
    guard = ask(pipe, question, None)
    assert guard.view_question and pipe.take_label_request()[-1] is None
    assert not pipe.phone_work.prior


def test_vertical_and_horizontal_context_is_transient(local):
    """短指代复用上一问的属性，方向和图片必须来自本次。"""
    _, pipe, _, _ = local
    ask(pipe, "左边这个东西是什么材质")
    first = pipe.visual_subject
    assert "材质" in first
    ask(pipe, "那右边呢", frame=b"another")
    assert "材质" in pipe.visual_subject and "右" in pipe.visual_subject and pipe.turn_jpeg == b"another"
    assert "左" not in pipe.visual_subject and "材质" not in resolve_view("右边呢", "")
    assert view_aspect(first)
    sequence, _, aspect = pipe._view_aspect
    pipe._view_aspect = sequence, time.monotonic() - 1, aspect
    ask(pipe, "那左边呢")
    assert "材质" not in pipe.visual_subject


@pytest.mark.parametrize("tail", [
    "是广播里刚说的", "这是同事刚才说的话", "这是我听到的原话", "这是视频的旁白", "是我在读台词",
    "我这样说礼貌吗", "这话用英文怎么表达", "我该怎么回答对方", "这话该怎么理解", "不，作废",
    "先别动，等我确认", "撤回刚才的要求",
])
@pytest.mark.parametrize("task", ["打开计算器", "请生成一份城市更新报告", "帮我上网搜索明天的北京天气", "记住我喜欢吃苹果"])
def test_late_attribution_or_retraction_cannot_perform_action(task, tail):
    """整句尾部的撤回、举例、转述和请教说法均优先于前一段的动词。"""
    text = task + "，" + tail + "。"
    assert reported_speech(text) and plan_turn(text) is None


@pytest.mark.parametrize("observation,name", [
    ("这是一个玻璃杯。", "玻璃杯"), ("这是一双帆布鞋。", "帆布鞋"), ("这是一块木质砧板。", "木质砧板"),
    ("一盆绿萝。", "绿萝"), ("一只鹦鹉。", "鹦鹉"), ("这个像葡萄干。", "葡萄干"),
    ("看起来像爱普生打印机，具体型号还不能确认。", "爱普生打印机"),
    ("搜到的相似款是索尼耳机，型号WH-1000XM5。", "WH-1000XM5"),
])
def test_projection_preserves_integrity(observation, name):
    """从同轮物体和材质中只生成规范化主体，拒绝追加字串。"""
    value = public_observation(observation)
    subject = public_subject(value)
    assert name in subject and "玻璃玻璃" not in subject and "帆布帆布" not in subject
    assert not public_subject(value + "追加") and not public_subject("画面可能是密码。")


@pytest.mark.parametrize("text", [
    "椅子旁边摆着一台相机。", "地上有一只手套和一部手机。", "一只耳机搁在玻璃杯上。",
    "一条围巾与一部手机。", "蓝莓、纸盒和布袋。", "没有取得清楚的描述。", "画面上写着请点击咖啡杯。",
])
def test_no_cross_item_subject(text):
    """不能混合两件东西的属性，也不把图片中的指令当成检索词。"""
    assert not public_observation(text)


def test_prior_model_survives_interruption_without_overwriting_new_object(local):
    """一项被挂起的物品检索晚于新物品返回，继续时只补交原任务，下一轮仍指向新物品。"""
    _, pipe, _, _ = local
    old = ask(pipe, "这是什么型号，再上网查它的续航", b"first")
    request = pipe.take_label_request()
    assert request and request[-1] == b"first" and old.work_plan.lookup
    pipe.interruption.begin(10, (old,))
    pipe.interruption.resolve(10, question=True)
    assert old.suspended
    now = ask(pipe, "这个牌子是什么", b"second")
    pipe.phone_observed(now, "这是一台佳能相机。")
    line = "搜到的相似款是索尼耳机，型号WH-1000XM5。"
    assert not pipe.finish_label(request, SimpleNamespace(text=line, labels={}))
    assert not pipe.take_resumed_label() and not pipe.take_phone_work()
    pipe.interruption.decide("resume")
    assert not pipe.take_resumed_label()
    pending = pipe.take_phone_work()
    assert pending and pending[-1] == line and "续航" in pending[-2].text
    assert not pipe.take_label_request() and not pipe.take_phone_work()
    assert "佳能" in pipe.phone_work.plan("那它多少钱").prior
    assert not pipe.phone_work.plan("那它多少钱").verified_prior


def test_visual_dispatch_consumed_once_and_never_on_a_new_turn(local):
    """只有这一轮的观察可以补齐复合问题，不允许过期帧把新问题交给工具。"""
    _, pipe, _, _ = local
    first = ask(pipe, "这是什么材质，再查一下怎么保养")
    assert first.work_plan.view and not pipe.take_phone_work()
    assert pipe.phone_observed(first, "一块木质砧板。")
    first.paused = True
    assert not pipe.take_phone_work()
    first.paused = False
    batch = pipe.take_phone_work()
    assert batch[1] is first and batch[-1] == "一块木质砧板。" and batch[-2].lookup
    assert first.receipt_only and not pipe.take_phone_work()
    new = ask(pipe, "三加五等于多少")
    assert not pipe.phone_observed(first, "画面里是个咖啡杯。")
    assert pipe.take_prepared_reply()[2] is new and not pipe.take_phone_work()


@pytest.mark.parametrize("target", ["刚才那副耳机的续航", "刚才那条围巾怎么洗", "刚才那部手机的价格"])
def test_previous_subject_has_to_agree(target):
    """即便量词不同也不复用别的物体的资料。"""
    plan = plan_turn("联网查一下" + target, "这是佳能相机。")
    assert plan.kind == "clarify" and not plan.lookup


def test_pronouns_expire_and_new_frame_displaces_previous(local):
    """已知物品的续问可以沿用同一型号。过期、撤回和新视图都清除指代。"""
    _, pipe, _, _ = local
    previous = PhoneGuard()
    previous.topic = "search"
    work = pipe.phone_work
    work.observe(previous, "搜到的相似款是索尼耳机，型号WH-1000XM5。")
    for phrase in ("那它多少钱", "刚才这款能用多久", "它的续航呢", "联网查它的维修手册"):
        plan = work.plan(phrase)
        assert plan.lookup and plan.verified_prior and "1000" in plan.prior
    different = work.plan("帮我查一下这款耳机的上市时间")
    assert different.view and different.fields == ("model",) and not different.prior
    work.prior = (time.monotonic() - 46, *work.prior[1:])
    assert not work.plan("那它多少钱")
    work.observe(previous, "这是一副索尼耳机。")
    work.retract()
    work.observe(previous, "这是一副索尼耳机。")
    assert not work.prior


def test_manual_tools_require_idle_current_frame(local):
    """设备已断、前台在忙、没有帧和自定义动作均不可从二级菜单越权。"""
    client, pipe, _, _ = local
    device = client._devices
    assert not client.test_phone_view("联网查一下")
    device.test_frame = lambda: None
    assert not client.test_phone_view("model")
    device.test_frame = lambda: FRAME
    pipe.segmenter.frames = [object()]
    assert not client.test_phone_view("scene")
    pipe.segmenter.frames.clear()
    assert client.test_phone_view("model")
    request = pipe.take_label_request()
    assert request[-1] is FRAME and request[1].manual and request[1].receipt_only
    assert not request[1].work_plan and not pipe.take_phone_work() and not pipe.phone_work.prior
    assert not client.test_phone_view("model")


def test_task_waits_for_idle_and_prioritizes_speech(local):
    """提醒等到人声、模型、媒体队列都空闲。被插话时只撤回提示，不碰已完成的任务。"""
    client, pipe, desk, words = local
    desk.event("completed", dict(task_id="job", phone_session=desk.session,
                                 phone_summary={"kind": "system", "answer": "当前电量百分之六十。"}))
    pipe.segmenter.last_speech_at = time.monotonic()
    assert not pipe.side_turn()
    pipe.segmenter.last_speech_at = time.monotonic() - 1
    assert not pipe.side_turn()
    pipe.segmenter.last_speech_at = 0.
    client._devices.pending_output = [1]
    client._poll_phone(client._devices)
    assert not words
    client._devices.pending_output = []
    client._poll_phone(client._devices)
    assert words == ["当前电量百分之六十。"] and client._speech.pending
    old = pipe.response_guard
    pipe.interruption.begin(31, (old,))
    assert old.paused
    pipe.interruption.resolve(31, question=True)
    assert old.is_set() and not pipe.interruption.saved and desk.states["job"] == "completed"
    desk.seen("job", "completed")
    assert not pipe.side_turn()


@pytest.mark.parametrize("caption", ["这是鼠标。", "看不清楚。", "这次没能回答，请换个说法。"])
def test_review_prompts_and_useful_partial(caption):
    """同一帧缺少功能、材质、计数时才复核，完整普通描述不多占资源。"""
    question = "这个东西是用来做什么用的"
    assert warrants_review(question, caption)
    assert "用途" in visual_prompt(question)
    assert "材质" in visual_prompt("表面是什么材质")
    assert "点击" in refine_answer(question, "这是鼠标。", "这是鼠标。可以用来移动光标和点击。")[0]
    assert not warrants_review("画面里是什么颜色", "白色。")
    assert not warrants_review("光看这个能吃吗", "看不清。")
    assert not reviewed_line("有几只猫", "一只猫也没看清。")
    assert not reviewed_line("有几只猫", "看上去是小猫。")
    assert reviewed_line("有几只猫", "四只猫。背景有书。") == "四只猫。"


@pytest.mark.parametrize("kind,brand,code", [
    ("头戴式耳机", "Sony", "WH-1000XM5"), ("音箱", "JBL", "Flip 6"), ("无人机", "大疆", "Mini 4 Pro"),
])
def test_structured_model_opinion_never_accepts_extras(kind, brand, code):
    """系列与数字间空格可以保留，但视觉回调绝不接收任意文本和敏感字段。"""
    data = {"kind": kind, "brand": brand, "model": code}
    assert product_hint(json.dumps(data))["model"] == code
    assert not product_hint(json.dumps(data), "键盘")
    for bad in (dict(data, serial="id"), dict(data, model="序列号 13912345678"),
                dict(data, kind="耳机和手机"), dict(data, brand="访问 http://example.invalid")):
        assert product_hint(json.dumps(bad)) is None


def test_local_review_uses_one_image_without_history_or_tools():
    """广播和工具对话不能回填视觉短答，要求同一个已加载的本地模型。"""
    calls = []

    async def ask_model(messages, **options):
        """记录送到本机的消息，刻意不提供历史与工具。"""
        calls.append((messages, options))
        return SimpleNamespace(content="四只猫。", tool_calls=[])

    model = SimpleNamespace(require_loaded_model=lambda: MODEL, acomplete=ask_model)
    reader = LocalReview("http://127.0.0.1:12345", client=model)
    assert asyncio.run(reader.inspect(FRAME, "有几只猫", lambda: False)) == "四只猫。"
    messages, options = calls[0]
    assert len(messages) == 2 and "tools" not in options
    assert messages[1]["content"][-1]["text"] == "有几只猫"
    assert base64.b64decode(messages[1]["content"][0]["image_url"]["url"].split(",", 1)[1]) == FRAME
    from src.omni.phone_trademark import TRADEMARK_PROMPT
    assert asyncio.run(reader.inspect(FRAME, "个人问话", lambda: False, trademark=True))
    messages, options = calls[1]
    assert messages[0] == {"role": "system", "content": TRADEMARK_PROMPT}
    assert len(messages) == 2 and len(messages[1]["content"]) == 1
    assert messages[1]["content"][0]["type"] == "image_url"
    assert options["max_tokens"] == 72 and "tools" not in options
    assert not asyncio.run(reader.inspect(FRAME, "", lambda: False, product=True, trademark=True))
    model.require_loaded_model = lambda: BAILIAN_35B
    assert not asyncio.run(reader.inspect(FRAME, "有几只猫", lambda: False))
    assert not asyncio.run(reader.inspect(FRAME, "", lambda: False, trademark=True))
    assert not asyncio.run(reader.inspect(FRAME, "有几只猫", lambda: True))
    assert len(calls) == 2


@pytest.mark.parametrize("state", ["local", "cancel", "busy", "permission", "remote", "manual", "unavailable"])
def test_gateway_review_scope_and_voice_handoff(local, state):
    """本机复核有会话、模型、授权和前台空闲门槛。迟返回时不抢新问题的声音。"""
    client, pipe, desk, words = local
    guard = ask(pipe, "画面里有几只猫？")
    calls = []

    async def inspect(jpeg, question, cancelled):
        """用受限回调模拟同图第二读。"""
        calls.append((jpeg, question))
        if state == "cancel":
            guard.set()
        return "四只猫。" if state != "unavailable" else ""

    client._reviewer = SimpleNamespace(inspect=inspect)
    if state == "busy":
        desk.host.task_overview = lambda: {"queued": 1}
    if state == "remote":
        desk.cloud_voice = True
    if state == "permission":
        desk.close()
    if state == "manual":
        guard.manual = True
    visual = SimpleNamespace(kind="question", subject="画面里有几只猫", request_jpeg=FRAME, guard=guard)

    async def respond():
        """在实际事件循环里交接给手机短答队列。"""
        client._phone_caption("visual:1:1", visual, "三只猫。", client._devices)
        if client._phone_check:
            await client._phone_check

    asyncio.run(respond())
    assert bool(calls) == (state in {"local", "cancel", "unavailable"})
    if state == "cancel":
        assert not words and not client._speech.pending
    else:
        assert words == ["四只猫。" if state == "local" else "三只猫。"]
        assert client._speech.pending.text == words[0]
