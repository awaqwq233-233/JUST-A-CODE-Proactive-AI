"""同一问的本地约束跟随取景、网络权限、云端早到的语音草稿和后台工具入口。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.omni.phone_cloud import CloudReply
from src.omni.phone_view_only import local_view_required
from src.omni.task_pipeline import TaskPipeline, _OpeningFrame
from test_bailian import advance_image, preview_event, preview_turn
from test_bailian_prompt import ask, phone, replay


FRAME = b"\xff\xd8bounded-opening\xff\xd9"
LIMITS = (
    "不要把图传到网上，只读我手里这包装上能看清的型号。",
    "不许把这张图上传，就在电脑上看看，面前两捆绳子哪个粗？",
    "我把铭牌对着镜头了，别往外传，直接念型号那一栏印的字就好。",
    "这个杯子是什么材质？只在本地看。",
)


@pytest.mark.parametrize("text", LIMITS)
def test_local_view_does_not_issue_new_tool_request(text):
    """授权全部开启时也不能把受限的同一问题变成上网搜图或其他计划。"""
    assert local_view_required(text)
    pipe = TaskPipeline(SimpleNamespace(on_task_event=lambda *_: None))
    pipe.perception_only = pipe.phone_question_enabled = True
    pipe.begin_session()
    pipe.user_quiet = lambda: True
    pipe.phone_work = Mock()
    pipe.phone_work.plan.side_effect = AssertionError("只看本机画面")
    frame = _OpeningFrame(FRAME, frozenset({"brand", "search", "review"}))
    pipe._response_started(candidate_frame=frame)
    pipe._activate_phone(text)
    assert pipe.response_guard.frame_permissions == {"review"}
    assert pipe.visual_intent[1] == "question" and pipe.turn_jpeg == FRAME
    assert not pipe.take_label_request() and not pipe.response_guard.product_followup
    assert not pipe.phone_work.plan.called and not pipe.response_guard.catalog_at_opening


@pytest.mark.parametrize("text", LIMITS)
@pytest.mark.parametrize("route", ["consent_reverse_search", "consent_web_search", "consent_image_search"])
def test_cloud_already_sent_frame_cannot_open_another_search(text, route):
    """承认已送达的主连接画面，保留原声问答，禁止同轮再次外发画面或把内容交给任务。"""
    async def run():
        """从正式提交和最终转写入口驱动一次云端问答。"""
        client = phone(**{route: True}, consent_brand_search=True)
        session = replay(client)
        await ask(session, "bounded", text, frame=FRAME)
        turn = session.turn
        assert turn.local_view_only and turn.visual and not turn.visual_without_frame
        assert not turn.search_validity and not turn.brand_frame and not turn.readout_frame
        assert not turn.table_frame and not turn.fields and not turn.plan
        assert client.stats()["phone_local_limit_after_send"] == 1
        assert client.stats()["phone_local_view_only"] == 1
        assert not turn._view_access and await turn._product_terms() is None
        assert turn.frame is None

    asyncio.run(run())


@pytest.mark.parametrize("scene", ["same", "changed", "unknown", "expired"])
def test_withhold_current_opening_on_early_explicit_limit(scene):
    """不依赖上一题是否同景。草稿在音频对齐前拦图，不改前台问题和原有任务。"""
    case = preview_turn(scene=scene)
    case.feed(preview_event("这张图上传", text="不许把"))
    assert not case.session.pending_image
    advance_image(case, 1400, onset=True)
    assert case.session.phone.frame is None
    assert case.client.stats()["phone_images_local_limit"] == 1
    assert case.transcripts == ["这是什么"] and not case.tasks
    assert case.client.stats()["images_sent"] == 1


@pytest.mark.parametrize("event", [
    preview_event("这张图上传", text="不许把", item="older"),
    dict(preview_event("不要上传"), content_index=False),
    preview_event("别搜图"), preview_event("别猜品牌"), preview_event("不用联网"),
    preview_event("没有字，不用读标签，帮我查型号"),
])
def test_unrelated_preview_never_changes_opening(event):
    """无效草稿和限制额外检索不能改变已授权实时连接的开口帧。"""
    case = preview_turn()
    case.feed(event)
    advance_image(case, 1400, onset=True, send=True)
    assert not case.client.stats().get("phone_images_local_limit")


def test_returned_local_constraint_cannot_be_cleared_by_a_later_rewrite():
    """即使同轮复用同一个对象，补写过的短句也不能恢复权限或触发工具。"""
    work = Mock()
    client = phone(consent_reverse_search=True, consent_brand_search=True)
    turn = CloudReply(client, replay(client).devices, None, "test", False, work=work)
    turn.frame = FRAME
    turn.limit_view("别上传图片，我就想在本地看一下")
    turn.plan_task("搜一下同款")
    turn.confirm_brand("这是什么品牌")
    assert turn.classify("看下眼前的手机是什么型号")
    assert turn.local_view_only and not turn.fields and not work.plan.called
    assert not turn.search_validity and not turn._view_access and not turn.brand_frame


@pytest.mark.parametrize("preamble", [
    "不是问你的", "不是问你", "我没问你", "这个问题先别回答", "请不要回答", "你不用回答", "老陈你看", "儿子你看",
])
def test_declined_or_misdirected_question_does_not_interrupt(preamble):
    """明确谢绝和向旁人提问都不因后面的问号或现场名词去打断前台。"""
    from src.omni.phone_address import not_addressed
    from src.omni.phone_dialogue import directed_turn
    from src.omni.phone_plan import plan_turn
    for query in ("一张照片越清晰就一定越能认出小字吗", "明天上海下雨吗", "我手上这个是什么型号"):
        text = preamble + "，" + query + "？"
        assert not_addressed(text) and not directed_turn(text) and not plan_turn(text)


@pytest.mark.parametrize("text", [
    "等我通知你再讲", "暂时别播了", "我不是问你价格，我想知道这是什么型号",
    "我没问你那台，我问的是这个", "不是问你怎么做，而是要你告诉我这是什么",
])
def test_current_question_and_postponing_voice_are_not_background(text):
    """澄清和暂缓当前播报本身仍在对话中，不能被解释成一条以后才下达的要求。"""
    from src.omni.phone_address import not_addressed
    assert not not_addressed(text)
