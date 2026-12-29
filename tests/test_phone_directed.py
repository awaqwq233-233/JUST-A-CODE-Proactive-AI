"""播放中自然问句的插话边界。只重放文字和内存游标，不连接麦克风、模型或工具。"""

from types import SimpleNamespace
import time

import numpy as np
import pytest

from src.omni.phone_dialogue import directed_turn, followup_text, label_fields, number_answer, spoken_question
from src.omni.task_pipeline import TaskPipeline, Utterance


@pytest.mark.parametrize("text", [
    "两把伞哪一个更耐用", "哪些植物适合放在客厅", "那一点和之前不同吗", "哪一点最费时间",
    "多阅读有什么好处", "还有什么注意事项没提到", "散步需要哪些准备", "那反过来会怎样",
    "这个零件是干嘛的", "我站在什么地方", "现在应该出门吗", "那是皮革还是帆布",
    "换成另一种方法呢", "我还是没听明白", "再具体讲讲", "帮我想一个名字",
])
def test_ordinary_question_keeps_the_users_words(text):
    """插话可保留原问句，但不能把普通提问变成型号查询、计算或播放控制。"""
    assert directed_turn(text)
    assert spoken_question(text) == text
    assert not label_fields(text) and not number_answer(text)


@pytest.mark.parametrize("text", [
    "她刚问这是什么牌子", "同学刚刚问哪个更贵", "他们在讨论要咖啡还是茶", "他只是在念上面的问题",
    "我在想选黑色还是蓝色", "他还不确定是早上还是下午", "我不知道买新的还是旧的",
    "我没听清窗外的声音", "你不用搜那是什么牌子", "请你别记下我的偏好", "请别打断我",
    "不用理我", "先不要抢答", "你们喜欢喝茶吗", "这两种我都不喜欢",
    "我吃完午饭还是困", "我买了三次还是不行", "我用了一天还是不能充电", "这是我写的还是有错",
    "我担心他以后会怎样", "他们还在等着看有什么好处", "是挺好，不过还是算了",
])
def test_asides_leave_the_previous_reply_alone(text):
    """转述、犹豫、自言自语和要求不打断都不抢走上一句。"""
    assert not directed_turn(text)
    assert not spoken_question(text)


def test_search_refusal_and_replacement_have_distinct_boundaries():
    """独立换题不能被否定词吞掉，也不能从拒绝操作的句子里抽出新任务。"""
    assert followup_text("先别查了，七加二等于几") == "七加二等于几"
    assert not followup_text("你先别查那是什么型号")
    assert directed_turn("不用查，告诉我眼前有什么")


@pytest.mark.parametrize("text,accepted", [
    ("沿着河边散步有什么好处", True), ("我还是没听懂", True),
    ("她刚问这是什么型号", False), ("请你不用查这个牌子", False),
])
def test_counting_cursor_only_suspends_for_a_question(text, accepted):
    """在完整数列播放中确认插话，歧义背景释放临时暂停，真问题保留原游标。"""
    heard = []
    callbacks = SimpleNamespace(on_user_transcript=heard.append, on_task_event=lambda state, detail: None)
    pipe = TaskPipeline(callbacks)
    pipe.perception_only = pipe.phone_question_enabled = True
    pipe.begin_session()
    pipe.segmenter = SimpleNamespace(speech_started_at=1.)
    pipe.frame_at = lambda _: b"current"
    pipe._response_started(candidate_frame=b"previous")
    pipe._activate_phone("从一数到二十")
    old = pipe.take_prepared_reply()[2]
    old.generating = False
    old.submitted, old.consumed = 24000, 9600
    candidate = pipe._phone_started()
    assert candidate < 0 and old.paused
    utterance = Utterance("current", pipe.generation, time.monotonic(), np.zeros(16000), True, candidate)
    with pipe.lock:
        pipe._decide_phone(utterance, text, None)
    assert heard == ([text] if accepted else [])
    assert old.consumed == 9600 and not old.is_set()
    assert old.paused is accepted and old.suspended is accepted
    assert not pipe.take_label_request() and pipe.tasks.empty()
