"""手机延后听、明确换题和续播期限的离线测试。所有波形只写入内存。"""

from unittest.mock import Mock

import numpy as np
import pytest

from src.omni.dialogue import playback_stop
from src.omni.phone_dialogue import directed_turn, followup_request, followup_text
from src.omni.phone_interrupt import MAX_HOLD, RESUME_CUES, RESUME_WINDOW, continuation
from src.omni.phone_plan import plan_turn
from test_phone_interrupt import decide, local_phone, render, waves


@pytest.mark.parametrize("words", [
    "先不要现在播", "你先别现在说", "现在先别播", "暂时别往下念", "先不用现在播报",
    "稍后再讲吧", "等会儿再播报", "过一会儿再说", "我现在不想听", "我先不听了",
    "这段先别放了", "我暂时不想听这段内容", "待会儿我再听", "我想晚点再听",
    "先别继续，等我说", "等我说继续再念", "先不要现在播，等我说继续再播", "等我通知你再讲",
    "先别念了，过会儿再说", "先不要現在播，謝謝", "贾维斯，麻烦你先别现在读",
])
def test_deferring_output_only_retires_voice(words):
    """明确暂不收听在当前播放和续问阶段都生效，不能被解析成后台操作或定时指令。"""
    assert playback_stop(words, mobile=True) and directed_turn(words)
    assert continuation(words, True) == "decline" and not followup_text(words)
    assert not plan_turn(words)
    for other in ("同事刚才说" + words, "我没说" + words, words + "这句话是什么意思", words + "然后删除文件"):
        assert not playback_stop(other, mobile=True)
        assert not continuation(other, True)


@pytest.mark.parametrize("words", [
    "他对别人说先别播", "我不想听歌", "我不想听你唱歌", "不要现在播放这首歌",
    "请播放这段音乐", "他不想听", "我没说先不要现在播", "不用停", "不要停下来", "别停止播放",
    "先别停，继续念", "晚点再继续工作", "三分钟后再播", "明天九点再读这段", "现在不是要你别播",
    "先不要现在播，接着讲吧", "稍后再播，我指的是这个词", "等我说继续再播放音乐", "等我通知你再执行",
    "先不要现在播，这句话是什么意思", "稍后再播，这个词怎么读", "先不要现在播，是什么意思",
    "不用停，等我说继续再念", "不要现在播…", "先不要现在播\n", "暂停后台查询", "别播，帮我打开文件",
])
def test_delay_language_never_controls_other_objects(words):
    """转述、否定、其他媒体、定时、未完的请求及后台工作均没有当前口播控制权。"""
    assert not playback_stop(words, interrupting=True, mobile=True)
    assert not continuation(words, True) and not followup_text(words)


@pytest.mark.parametrize(("words", "tail"), [
    ("先等下，我要问你，三加五等于几", "三加五等于几"),
    ("先等一下，我要问你这是什么型号", "这是什么型号"),
    ("先不要现在播，三加五等于多少", "三加五等于多少"),
    ("先别播，查查天气", "查查天气"),
    ("先不要现在播，查一下上海天气", "查一下上海天气"),
])
def test_defer_and_an_independent_new_question_keep_the_question(words, tail):
    """有新问题时不得以首句为由丢掉后文。仍须经过原来的问答或工具授权。"""
    assert not playback_stop(words, mobile=True) and not continuation(words, True)
    assert followup_text(words) == tail and directed_turn(words)


@pytest.mark.parametrize("tail", [
    "他叫我查天气", "不要查天气", "查一下天气然后帮我传文件", "查一下上海天气，打开计算器",
    "查一下东京天气…", "有人说，查查天气", "打开计算器", "帮我删除报告",
])
def test_narration_or_additional_actions_do_not_gain_weather_permission(tail):
    """切掉前台停词不能把来自他人、含有否定或其他动作的尾句变成可信工具请求。"""
    assert not followup_text("先别播，" + tail)


def local_story():
    """生产端的本地话轮和声卡队列。手动送入已经合成的故事音频，不加载语音模型。"""
    client, pipe, devices = local_phone()
    now = [500.]
    pipe.interruption.clock = devices._clock = lambda: now[0]
    decide(pipe, pipe._phone_started(), "讲一个故事")
    old = pipe.response_guard
    old.generating = False
    devices.enqueue_complete_reply(waves(), old)
    np.testing.assert_array_equal(render(devices), waves()[:1200])
    return client, pipe, devices, old, now


@pytest.mark.parametrize("granted", [False, True])
def test_followup_weather_requires_the_existing_work_channel(granted):
    """缺授权时保留普通口头问题，不创建工具。已授权也只能领取后半句的单个天气计划。"""
    _, pipe, devices, old, _ = local_story()
    service = Mock()
    service.plan.side_effect = plan_turn
    if granted:
        pipe.phone_work = service
    decide(pipe, pipe._phone_started(), "先别播，查一下上海天气")
    assert old.is_set() and not render(devices).any() and pipe._phone_text == "查一下上海天气"
    if granted:
        service.plan.assert_called_once_with("查一下上海天气")
        assert pipe.take_phone_work()[3].scope == ("web", "上海天气")
        assert pipe.take_phone_work() is None
    else:
        service.plan.assert_not_called()
        assert pipe.response_guard.work_plan is None


@pytest.mark.parametrize("decision", ["先不要现在播", "继续说", "expire"])
def test_local_reply_delay_starts_at_soundcard_progress(decision):
    """一次长插答超过旧的 45 秒后，只有声卡真实交付的进展能使断点存续。"""
    client, pipe, devices, old, now = local_story()
    decide(pipe, pipe._phone_started(), "法国的首都是哪座城市")
    side = pipe.response_guard
    side.generating = False
    devices.enqueue_complete_reply(np.full(48 * 24000, .5, np.float32), side)
    client.offer_resume(devices, pipe.take_resume_offer())
    prompt = pipe.interruption.prompt
    assert prompt and old.suspended
    np.testing.assert_array_equal(render(devices, 46 * 24000), .5)
    now[0] += 46
    pipe.advance_phone()
    assert old.suspended and not prompt.consumed and not pipe.interruption.control("好")
    np.testing.assert_array_equal(render(devices, 48000), .5)
    now[0] += 2
    np.testing.assert_array_equal(render(devices), -.5)
    now[0] = prompt.last_played_at + RESUME_WINDOW - .01
    pipe.advance_phone()
    assert pipe.interruption.control("好") == "resume"
    if decision == "expire":
        now[0] += .02
        pipe.advance_phone()
    else:
        decide(pipe, pipe._phone_started(), decision)
    assert not pipe.interruption.saved and not pipe.interruption.prompt and not old.suspended
    np.testing.assert_array_equal(render(devices, 10800), waves()[1200:] if decision == "继续说" else 0)
    assert not render(devices).any()


@pytest.mark.parametrize("unheard", [True, False])
def test_inaudible_or_stale_playback_does_not_revive_a_breakpoint(unheard):
    """没有消费或最后一块很早就已交付时，轮询本身不会重新启动完整的考虑时间。"""
    client, pipe, devices, old, now = local_story()
    decide(pipe, pipe._phone_started(), "法国的首都是哪座城市")
    side = pipe.response_guard
    side.generating = False
    devices.enqueue_complete_reply(np.full(1200, .5, np.float32), side)
    client.offer_resume(devices, pipe.take_resume_offer())
    if not unheard:
        render(devices, 2400)
    now[0] += RESUME_WINDOW + 1
    pipe.advance_phone()
    assert not pipe.interruption.saved and old.is_set()
    assert not pipe.interruption.control("继续") and not pipe.interruption._hold_until


def test_chained_questions_have_an_absolute_shelf_deadline():
    """有进展的后续追问也不能无限保存原始断点。临界时只撤掉原答，保留最新回答。"""
    _, pipe, devices, old, now = local_story()
    start = now[0]
    decide(pipe, pipe._phone_started(), "法国的首都是哪座城市")
    side = pipe.response_guard
    side.generating = False
    devices.enqueue_complete_reply(np.full(12000, .5, np.float32), side)
    for _ in range(4):
        now[0] += 40
        np.testing.assert_array_equal(render(devices), .5)
        pipe.advance_phone()
        assert old.suspended
    now[0] = start + MAX_HOLD
    pipe.advance_phone()
    assert old.is_set() and not pipe.interruption.saved and not side.is_set()
    np.testing.assert_array_equal(render(devices), .5)


@pytest.mark.parametrize(("prefix", "keep"), [
    ("先等下，我要问你", True), ("等一下，我问你，", True), ("稍等一下我想问你", True),
    ("先别播，", False), ("先不要现在播，", False), ("先停一下，", False),
])
def test_local_interjection_is_not_a_cancellation(prefix, keep):
    """同一个算式，插话保留断点，明确停播换题清除旧答。"""
    client, pipe, devices, old, _ = local_story()
    words = prefix + "三加五等于几"
    assert followup_request(words) == ("三加五等于几", not keep)
    decide(pipe, pipe._phone_started(), words)
    assert old.suspended is keep and old.is_set() is not keep
    assert pipe._prepared_reply[1] == "3加5等于8。"
    side = pipe.response_guard
    side.generating = False
    devices.enqueue_complete_reply(np.full(1200, .5, np.float32), side)
    client.offer_resume(devices, pipe.take_resume_offer())
    np.testing.assert_array_equal(render(devices), .5)
    np.testing.assert_array_equal(render(devices), -.5 if keep else 0)
    if keep:
        decide(pipe, pipe._phone_started(), "继续讲")
        np.testing.assert_array_equal(render(devices, 10800), waves()[1200:])
    assert not pipe.interruption.saved and not render(devices).any()


@pytest.mark.parametrize("topic", list(RESUME_CUES))
def test_device_echo_cannot_replace_the_actual_local_question(topic):
    """声卡已经交付本轮提示才允许忽略同一句回采，不抹掉真正的接续指令。"""
    client, pipe, devices, old, _ = local_story()
    old.topic = topic
    decide(pipe, pipe._phone_started(), "法国的首都是哪座城市")
    side = pipe.response_guard
    side.generating = False
    devices.enqueue_complete_reply(np.full(1200, .5, np.float32), side)
    client.offer_resume(devices, pipe.take_resume_offer())
    cue = RESUME_CUES[topic]
    assert not pipe.interruption.echoes_offer(cue)
    render(devices, 2400)
    prompt = pipe.interruption.prompt
    assert pipe.interruption.echoes_offer(cue)
    assert not pipe.interruption.echoes_offer(cue + "不用了")
    decide(pipe, pipe._phone_started(), cue)
    assert pipe.response_guard is side and pipe.interruption.prompt is prompt and old.suspended
    decide(pipe, pipe._phone_started(), "继续")
    np.testing.assert_array_equal(render(devices, 10800), waves()[1200:])
    assert not pipe.interruption.saved and not pipe.interruption.echoes_offer(cue)
