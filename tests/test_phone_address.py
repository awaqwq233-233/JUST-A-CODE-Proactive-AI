"""普通插话、暂时停顿与纯背景的边界。全程不打开模型、设备或搜索服务。"""

import asyncio
from unittest.mock import Mock

import numpy as np
import pytest

from src.omni.bailian_protocol import session_options
from src.omni.phone_address import not_addressed, request_text
from src.omni.phone_dialogue import directed_turn
from src.omni.phone_plan import plan_turn
from test_bailian import transcript
from test_bailian_prompt import answer, hear
from test_bailian_work import _PHOTO, begin, bridge
from test_phone_interrupt import decide, local_phone, render, waves

_CUP = "你先停一下，帮我看看桌边那只杯子是什么色的？"


@pytest.mark.parametrize("text,query", [
    ("我插句话，空气炸锅有什么用？", "空气炸锅有什么用？"),
    ("那个，贾维斯，等一下，三加五等于多少？", "三加五等于多少？"),
    ("请问，这个是哪个牌子的？", "这个是哪个牌子的？"),
    ("顺嘴问句，白光和暖光有什么差别？", "白光和暖光有什么差别？"),
    ("对了，音乐节一般带把什么样的椅子比较方便？", "音乐节一般带把什么样的椅子比较方便？"),
    (_CUP, "帮我看看桌边那只杯子是什么色的？"),
    ("不好意思我打个岔。怎么识别方向？", "怎么识别方向？"),
])
def test_strip_only_independent_opening(text, query):
    """没有附带的控制、转述或否定时，只从完整提问上剥离开场。"""
    assert not not_addressed(text)
    assert request_text(text) == query
    assert directed_turn(query)
    assert plan_turn(text) is None


@pytest.mark.parametrize("text", [
    "我插句话，先别查天气。", "我问一下，电脑电量多少？然后请帮我清理桌面文件。",
    "请问，取消刚才那个任务了吗？", "先停一下，别说了", "等一下，算了。",
    "我打个岔，请不要发图，这是什么型号？", "你先停一下，‘继续数’有几个字？",
    "你先停一下，帮我把价格整理成文件", "我插句话……等一下", "顺便问一句，要不下次再查天气？",
    "等一会儿三加五等于几", "我想问问……", "请问，在说什么……", "顺便问句，过会儿我再说。",
])
def test_keep_restrictions_and_control(text):
    """不能截掉停播范围、转述对象、交办或未说完的条件。"""
    assert request_text(text) == text


@pytest.mark.parametrize("text", [
    "以后有机会我再请你查查舟山的天气。", "我改天再请你帮我做一个表格。", "等我确认以后你再帮我查一下本机电量。",
    "刚才同事在喊帮我看看这个手柄什么型号。", "旁边的那个人临走时喊查查上海天气。",
    "我跟朋友在讨论能不能帮我把这张图片上的东西列成清单。", "店员你好，麻烦帮我看看这个什么牌子。",
    "电影里的男主角在说帮我打开浏览器。", "我没有叫你帮我查天气。", "你们几个看一下这个是啥。",
])
def test_not_a_job_or_interruption(text):
    """走真实的开口暂停与恢复，非当前请求不派任务也不清前台游标。"""
    assert not_addressed(text)
    assert plan_turn(text) is None
    _, pipe, devices = local_phone(web=True)
    decide(pipe, pipe._phone_started(), "从一数到二十")
    old = pipe.response_guard
    sound = waves()
    devices.enqueue_complete_reply(sound, old)
    np.testing.assert_array_equal(render(devices), sound[:1200])
    token = pipe._phone_started()
    assert not render(devices).any()
    decide(pipe, token, text)
    assert not old.paused and not old.suspended and not old.is_set()
    np.testing.assert_array_equal(render(devices), sound[1200:2400])
    assert pipe.take_label_request() is None and not pipe.take_phone_work()


def test_preserve_raw_and_freeze_exact_opening_when_an_aside_follows_pause():
    """本地优先回答新问。界面保留完整原话，开口后换帧不影响这一次提问。"""
    _, pipe, devices = local_phone(web=True)
    shown = Mock()
    pipe.callbacks.on_user_transcript = shown
    decide(pipe, pipe._phone_started(), "从一数到二十")
    old = pipe.response_guard
    devices.enqueue_complete_reply(waves(), old)
    render(devices)
    pipe.frame_at = lambda _: _PHOTO
    token = pipe._phone_started()
    pipe.frame_at = lambda _: b"next"
    decide(pipe, token, _CUP)
    assert old.suspended and old.consumed == 1200
    assert pipe.turn_jpeg == _PHOTO
    assert pipe.visual_intent and all(word in pipe.visual_subject for word in ("桌边", "杯子", "色"))
    shown.assert_called_with(_CUP)


@pytest.mark.parametrize("early", [False, True])
def test_cloud_aside_with_and_without_early_response(monkeypatch, early):
    """云端先到的输出不能绕过已确认的转写范围，也不能把整段换成固定提示。"""
    async def run():
        """两种时序都保留用户所说完整文字。"""
        session, work, _ = bridge(monkeypatch)
        shown = Mock()
        session.callbacks.on_user_transcript = shown
        turn = await begin(session, "aside")
        turn.frame = _PHOTO
        if early:
            answer(session, "aside", "是绿色的。", size=3600)
        session._transcription(transcript("aside", _CUP))
        if not early:
            answer(session, "aside", "是绿色的。", size=3600)
        assert turn.visual and not turn.fields and not turn.handles_task
        work.run.assert_not_awaited()
        shown.assert_called_once_with(_CUP)
        np.testing.assert_array_equal(hear(session, 3600), .25)
        assert not hear(session).any()
        session._cancel_turns()
    asyncio.run(run())


def test_split_prompt_requires_phone_and_explicit_search():
    """纯云端问答不丢型号部分，未授权时不得向云端宣称客户端会查图。"""
    for phone in (False, True):
        for search in (False, True):
            settings = session_options(phone_usb=phone, phone_lookup=search)
            assert ("客户端会核对并回答型号" in settings["instructions"]) == (phone and search)
            assert settings["enable_search"] is False and not settings.get("tools")
