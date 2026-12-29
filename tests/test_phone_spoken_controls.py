"""正式手机话轮的停续、改述和型号授权边界。整组不接设备、识别服务和外部工具。"""

import time
from types import SimpleNamespace

import numpy as np
import pytest

from src.omni.dialogue import playback_stop, visual_key
from src.omni.phone_context import reported_speech
from src.omni.phone_dialogue import (
    PhoneGuard, directed_turn, followup_text, label_fields, number_answer, spoken_question,
)
from src.omni.phone_interrupt import PhoneInterruption, continuation
from src.omni.phone_plan import plan_turn
from src.omni.task_pipeline import TaskPipeline, Utterance


@pytest.mark.parametrize("phrase", [
    "麻烦现在先停一下吧", "可以请你停下吗", "好啦打住", "先别再朗读啦", "请你现在暂停播放",
    "別往下唸了", "麻煩你暫停播報", "不要继续往下念了",
])
def test_mobile_stop_is_a_complete_request(phrase):
    """明确的完整停播请求有独立的控制权，引用或接着问问题时不走单纯停播。"""
    assert playback_stop(phrase, mobile=True)
    assert directed_turn(phrase)
    for words in ("刚才同桌问我" + phrase, phrase + "这个说法合适吗", phrase + "然后上传文件"):
        assert not playback_stop(words, interrupting=True, mobile=True)


@pytest.mark.parametrize("words", [
    "暂时不用停", "不要停止播放", "别暂停朗读", "请你别停顿", "请不要暂停播报", "先别停下",
    "不要打住", "我没说你可以停", "不用再停了", "我只是念一遍你先停一下", "听一下这两个字怎么写",
])
def test_negative_or_mentioned_stop_has_no_control(words):
    """不要停、引用和同音词均不能释放原任务的断点。"""
    assert not playback_stop(words, interrupting=True, mobile=True)
    assert not continuation(words, True)
    assert not followup_text(words)


def paused_count():
    """构造已暂停且仍有余音的计数，确认问题先入队，测试中再标记用户听到了。"""
    flow, old = PhoneInterruption(lambda **counts: None), PhoneGuard()
    old.mark_number(number_answer("从五数到二十"))
    old.submitted, old.consumed = 30000, 10100
    flow.begin(1, [old])
    flow.resolve(1, question=True)
    reply = PhoneGuard()
    reply.submitted = reply.consumed = 4800
    flow.bind(reply)
    topic, prompt = flow.offer(reply)
    assert topic == "count" and old.paused and old.suspended
    return flow, old, prompt


@pytest.mark.parametrize("words,expected", [
    ("麻烦你把前面的数列接着数完", "resume"), ("那就接着从刚才停下的地方往下数", "resume"),
    ("请继续数下去吧", "resume"), ("继续把后面的数字数完", "resume"), ("从中断的地方接着念", "resume"),
    ("够了，别往下数了", "decline"), ("这次不用接着数啦", "decline"), ("不用了，就到这里吧", "decline"),
    ("后面的数字我就不听了", "decline"), ("还是先不要继续讲了", "decline"),
])
def test_resume_or_decline_preserves_consumed_position(words, expected):
    """同意与拒绝都不能改写游标，拒绝时彻底废弃余音。"""
    flow, old, prompt = paused_count()
    prompt.consumed = prompt.submitted = 4800
    assert flow.control(words) == expected
    flow.decide(expected)
    assert old.consumed == 10100 and not old.suspended and not old.paused
    assert old.is_set() == (expected == "decline")
    assert prompt.is_set() and not flow.saved


@pytest.mark.parametrize("words,expected", [
    ("往下数吧", "resume"), ("念完后面的吧", "resume"), ("到这里就好", "decline"), ("就这样", "decline"),
])
def test_brief_answers_require_a_heard_prompt(words, expected):
    """省略了断点或原任务的回答必须等确认提示真的播出。"""
    flow, _, prompt = paused_count()
    prompt.submitted = 4800
    assert not flow.control(words)
    prompt.consumed = 1
    assert flow.control(words) == expected


@pytest.mark.parametrize("words", [
    "接着往回数到二十", "接着从五数到二十一", "继续从十数到二十", "接着把数字倒过来数",
    "接着查刚才那个型号", "接着把刚才的故事讲完", "你接着数，顺便打开网页", "我没说要继续",
    "请你接着听别人讲话", "接着往下数是什么意思", "还是先别继续了然后发送邮件", "别不继续",
])
def test_ambiguous_answer_cannot_reactivate_or_cancel(words):
    """题目不同、方向改变、双重否定和复合操作都不能恢复或删除当前数列。"""
    flow, old, prompt = paused_count()
    prompt.submitted = prompt.consumed = 4800
    assert not flow.control(words)
    assert old.paused and old.suspended and not old.is_set() and flow.saved == (old,)


@pytest.mark.parametrize("words", [
    "请核对一下镜头里那台蓝牙音箱的型号", "眼前这台便携式投影仪具体是哪一个型号",
    "我拿着的这块运动手表能看出准确型号吗", "这把机械键盘是它家出的哪款型号",
    "帮我认认桌上那台游戏主机的型号", "这个带屏的电子书阅读器具体型号是什么呀",
    "这副银色的索尼耳机具体型号能确认吗", "手里的入耳式耳机具体型号能确认吗",
    "帮忙辨认下这台微单的具体机型", "想知道这个电动剃须刀的确切型号",
    "镜头下这只无线鼠标能帮我确认一下是哪一个型号吗", "能否帮我核实一下这台摄像头的型号",
    "我眼前这部手机具体是什么型号来着", "这台蓝牙音箱的型号你能帮我核对一下吗",
])
def test_direct_model_question_takes_only_the_opening_frame(words):
    """查型号的插话必须取得自己开口时的图，不能沿用旧图、改走普通对话或启动其他工作。"""
    heard = []
    pipe = TaskPipeline(SimpleNamespace(on_user_transcript=heard.append, on_task_event=lambda state, info: None))
    pipe.perception_only = pipe.phone_question_enabled = True
    pipe.begin_session()
    pipe.segmenter = SimpleNamespace(speech_started_at=1.)
    pipe.frame_at = lambda _: b"new"
    pipe._response_started(candidate_frame=b"old")
    pipe._activate_phone("从五数到二十")
    old = pipe.take_prepared_reply()[2]
    old.generating = False
    old.submitted, old.consumed = 30000, 10100
    start = pipe._phone_started()
    assert start < 0 and old.paused
    pipe.frame_at = lambda _: b"later"
    event = Utterance("sample", pipe.generation, time.monotonic(), np.zeros(16000, np.float32), True, start)
    with pipe.lock:
        pipe._decide_phone(event, words, None)
        _, guard, fields, jpeg = pipe.take_label_request()
    assert heard == [words] and old.suspended and not old.is_set()
    assert guard is pipe.response_guard and fields == ("model",) and jpeg == b"new"
    assert not pipe.take_phone_work() and pipe.tasks.empty() and not plan_turn(words)


@pytest.mark.parametrize("modifier", [
    "只在本机", "未授权", "离线", "仅限内部", "绝密", "广播里提及", "照片上写着", "我同事让我查",
    "不要识别", "不许发给别人", "不要联网", "禁止外传", "拒绝查证", "不需要帮忙查询", "只按本地",
])
def test_unknown_modifiers_cannot_disappear_before_image_search(modifier):
    """文字、来源或隐私限制夹在量词和设备名之间时，不能把中间一段当成颜色删掉。"""
    for noun in ("手表", "无线耳机", "对讲机"):
        words = f"这台{modifier}的{noun}是什么型号"
        assert not label_fields(words) and not followup_text(words)
        plan = plan_turn(words)
        assert plan is None or plan.kind == "clarify"


@pytest.mark.parametrize("words", [
    "叔叔，您能稍微让一下吗", "小朋友，你喜欢哪种颜色", "各位乘客请问哪位拿错了箱子",
    "小赵你能不能把电视调小声一点", "阿姨您看那边是几号车",
    "同桌突然问，为什么天这么蓝", "邻居跟我说你那把吉他还在吗", "她扭头问那家店几点关门",
    "我表姐昨天问我家里是不是有新来的客人", "我刚才听见那两个人在讨论这个什么牌子",
    "后面小孩一直喊这到底是什么型号", "暂时不用把盒子的数字念出来", "我知道楼上有几户人家",
    "我是在朗读文章里的问题，为什么亮着灯", "这间屋子长啥样是我同事在自言自语",
    "别停，我只是试一下耳机", "你先别停呀，我在跟朋友说话",
])
def test_ambient_questions_and_other_addressees_do_not_interrupt(words):
    """区分问句与向设备求助，提到品牌或型号也不改变判断。"""
    assert not directed_turn(words) and not spoken_question(words)
    assert not label_fields(words) and not followup_text(words)
    assert not plan_turn(words)


@pytest.mark.parametrize("task", ["打开计算器", "帮我上网搜索高铁时刻表", "记住我喜欢乌龙茶", "帮我生成城市介绍报告"])
@pytest.mark.parametrize("template", [
    "照片上让你{}", "画面里说{}", "{}，是同学对我说的", "{}，这只是个例子", "{}，我撤回",
    "{}，这是语音留言里的内容", "{}，这不是现在的请求", "{}，只是在练习发音",
])
def test_quoted_or_withdrawn_actions_cannot_dispatch(task, template):
    """用户的全部话语决定能否派发，开头的操作词无法单独获取权限。"""
    words = template.format(task)
    assert reported_speech(words) and not plan_turn(words)
    assert not directed_turn(words) and not label_fields(words) and not followup_text(words)


@pytest.mark.parametrize("words", [
    "帮忙构思一个太空探险的小故事", "这个章节怎样收尾才不突兀", "能不能给我一句简短的生日祝福",
    "古代过年会做哪些事情", "月亮跟潮汐有什么关联", "下雨天在家可以玩点什么",
    "前面那段我没听懂", "纠正一下，那个字应该读作长", "我想听个更有意思的版本",
    "不对我刚刚让你讲的是下雨天", "跳过开头直接说重点", "你能看看小朋友手里有什么吗",
])
def test_real_request_is_preserved_after_background_filter(words):
    """明确的追问、改述和知识题仍可进入问答，提到旁人时不一律丢弃。"""
    assert directed_turn(words) and spoken_question(words) == visual_key(words)
    assert not label_fields(words) and not followup_text(words) and not plan_turn(words)


@pytest.mark.parametrize("words", [
    "暂停查询", "暂停刚才的查询", "暂停当前查询", "暂停查询任务", "暂停刚才的报告",
    "暂停报告", "暂停文档", "暂停表格", "暂停我的后台工作", "请你先暂停刚才的查询",
])
def test_named_work_pause_reaches_task_controller(words):
    """带任务名的暂停只交给后台核对同一会话的任务，前台余音无权消费它。"""
    flow, old, prompt = paused_count()
    prompt.submitted = prompt.consumed = 4800
    assert not playback_stop(words, mobile=True, interrupting=True)
    assert not flow.control(words) and flow.saved == (old,)
    plan = plan_turn(words)
    assert plan.kind == "control" and plan.scope == ("control", "pause")


@pytest.mark.parametrize("words", [
    "停止查询", "别查了", "暂停播报", "先别念", "暂停一下当前的朗读",
    "诶，麻烦你，这段先停一下吧", "请你现在暂停一下播报",
])
def test_stop_speaking_never_cancels_background_work(words):
    """保留原有前台停查、停读口令，不发起后台任务的不可逆取消。"""
    assert playback_stop(words, mobile=True, interrupting=True)
    assert directed_turn(words) and not plan_turn(words)


@pytest.mark.parametrize("words", [
    "嗯，电视节目里的主持人问，现在手机是什么型号", "前排的人在问，这到底是什么牌子",
    "那个，同事在电话那头问，几点钟出发", "哦，我都知道门上写着什么",
    "别念了，老师，这是什么型号", "诶，我已经知道了这是什么牌子",
])
def test_filler_speech_never_turns_narration_into_a_request(words):
    """语气词不得遮住转述、旁人称呼或已有答案的陈述。"""
    assert not directed_turn(words) and not spoken_question(words)
    assert not label_fields(words) and not followup_text(words) and not plan_turn(words)


@pytest.mark.parametrize("words", [
    "贾维斯，麻烦你，按这张图帮我确认下手上这个遥控器是什么型号",
    "能否帮我查查我手里这个Xbox无线手柄是哪一款", "镜头正前方这部手机能看出来是啥型号吗",
    "这台相机的产品型号，你能帮我核实一下吗", "以图搜图", "我今天拿着这个Xbox手柄是哪一款",
    "请问你知道这是什么型号吗", "这是一款什么型号的手柄", "这台电脑型号能不能看清楚",
    "你看这台老相机能认出具体型号吗", "你觉得这支笔是什么型号",
])
def test_photo_request_accepts_reordered_subject_and_verification(words):
    """允许拍摄方式、请求语和物体的位置交换顺序，整句仍只授权当前画面型号核验。"""
    assert label_fields(words) == ("model",)
    assert directed_turn(words) and not plan_turn(words)


@pytest.mark.parametrize("words", [
    "别查了，告诉我它是什么型号", "别查了这是什么型号", "别查了，帮我以图搜图",
    "先别查了，能不能告诉我手里这台相机的型号",
])
def test_aborted_search_cannot_gain_photo_permission_from_the_tail(words):
    """停止查询的前缀不能作为截取后一半问题并上传图片的理由。"""
    assert not label_fields(words) and not followup_text(words)
    plan = plan_turn(words)
    assert plan is None or plan.kind == "clarify"


@pytest.mark.parametrize("words", [
    "麻烦你，先别读了，三加五等于几", "别查了三加五等于几", "哦，别查了，我问的是三加五等于几",
])
def test_switch_from_reading_or_searching_to_an_independent_question(words):
    """明确换题且另问一道算术题时，先答追问并保留旧断点。"""
    assert directed_turn(words)
    assert followup_text(words) == "三加五等于几"
    assert not playback_stop(words, interrupting=True, mobile=True)


@pytest.mark.parametrize("words,decision", [
    ("嗯，好的，那你接着从刚才停下来的地方往下数吧", "resume"),
    ("就到这儿吧，后面的不用数了", "decline"),
    ("明白了，从停的地方接着往下", "resume"), ("接着刚才打断的地方说下去", "resume"),
    ("知道了，继续吧", "resume"), ("继续继续", "resume"), ("接着从断开的地方往下说", "resume"),
    ("好，那就不用了", "decline"), ("先不要再继续读了", "decline"),
])
def test_another_question_invalidates_an_older_permission_cue(words, decision):
    """第二次插话后，旧提示不能替新问题授权，答完仍只能回到最早的断点。"""
    flow, old, first = paused_count()
    first.submitted = first.consumed = 4800
    assert flow.control("好") == "resume"
    flow.begin(2, [first])
    flow.resolve(2, question=True)
    assert first.is_set() and not flow.control("好") and flow.saved == (old,)
    answer = PhoneGuard()
    answer.submitted = answer.consumed = 4800
    flow.bind(answer)
    topic, new = flow.offer(answer)
    assert topic == "count" and not flow.control("好")
    new.submitted = new.consumed = 4800
    assert flow.control(words) == decision
    flow.decide(decision)
    assert old.consumed == 10100 and old.is_set() == (decision == "decline")
    assert not old.suspended and not old.paused and new.is_set() and not flow.saved


def test_invalid_prompt_cannot_turn_ambient_agreement_into_permission():
    """异常撤销的提示不能接受简答，带明确动作的续数仍能接回原数列。"""
    flow, old, prompt = paused_count()
    prompt.submitted = prompt.consumed = 4800
    prompt.set()
    assert not flow.control("好") and not flow.control("往下数吧")
    assert flow.control("继续数") == "resume" and flow.saved == (old,)


@pytest.mark.parametrize("words", [
    "要不要继续", "你要不要继续", "好，继续，算了", "好，不用，还是继续",
    "继续继续然后帮我存份文件", "这台电脑型号能看清楚", "我觉得这支笔型号能看清楚",
])
def test_echo_and_conflicting_replies_cannot_authorize_actions(words):
    """反问、回声、前后矛盾和陈述即使出现在确认提示之后，也不能获得操作权限。"""
    flow, old, prompt = paused_count()
    prompt.submitted = prompt.consumed = 4800
    assert not flow.control(words) and flow.saved == (old,)
    assert not playback_stop(words, mobile=True) and not label_fields(words) and not followup_text(words)


@pytest.mark.parametrize("end", ["2。0", "二，十", "2！0", "二：十", "二、十", "2；0"])
def test_number_fragments_crossing_a_pause_cannot_form_an_endpoint(end):
    """ASR 停顿两边的数字既不能构成新计数，也不能巧合地命中原数列终点。"""
    flow, old, prompt = paused_count()
    prompt.submitted = prompt.consumed = 4800
    assert not flow.control("接着数到" + end) and flow.saved == (old,)
    assert not number_answer("从五数到" + end)
    assert not number_answer(end + "加三等于几")


@pytest.mark.parametrize("invalid", [None, {}, [], b"continue", 12])
def test_non_text_transcripts_have_no_side_effects(invalid):
    """空响应和错误载荷不能形成停播动作、联网请求或断点决定。"""
    flow, old, _ = paused_count()
    assert not playback_stop(invalid, mobile=True)
    assert not flow.control(invalid) and not continuation(invalid, True) and flow.saved == (old,)
    assert not directed_turn(invalid) and not followup_text(invalid) and not spoken_question(invalid)
    assert not label_fields(invalid) and not number_answer(invalid)
