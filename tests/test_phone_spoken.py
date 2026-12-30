"""手机本机任务回执的读法、完整收音与插话隔离。全用合成文字和波形，不接触设备。"""

from types import SimpleNamespace
from unittest.mock import Mock
import threading

import numpy as np
import pytest

from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_interrupt import PhoneInterruption
from src.omni.phone_receipt import receipt, valid_cloud_line
from src.omni.phone_spoken import local_parts
from src.omni.task_speech import TaskSpeechQueue


_LONG = ("搜索摘要提到，溪畔展馆通常在上午开放，周一下午安排设备保养，法定节假日另行通知，"
         "未满年龄的参观者需要监护人陪同，入场券只包含常设展览，并不包含特别展览，"
         "如遇临时闭馆，请参考场馆当天的最新说明。")


def queue_time():
    """构造可推进的任务时钟和真实的手机插话状态机。"""
    guard = PhoneGuard()
    guard.receipt_only = guard.interruptible = True
    clock = SimpleNamespace(now=0.)
    pipeline = SimpleNamespace(lock=threading.RLock(), perception_only=True, generation=1,
                               current=lambda g: g == pipeline.generation, user_quiet=lambda: True,
                               response_guard=guard, interruption=PhoneInterruption(Mock()))
    return TaskSpeechQueue(pipeline, Mock(), lambda: clock.now), guard, clock


def deliver(queue, row, value=1, *, seconds=4, missing=0):
    """模拟流式原生回执并返回队列交付对象，允许制造采样数不一致或静音。"""
    name = row["id"]
    assert queue.event(dict(id=name, state="accepted")) is None
    for text in (row["text"][:3], row["text"][3:]):
        assert queue.text_delta(name, text)
    pcm = np.full(int(24000 * seconds), value, dtype=np.float32)
    for part in np.array_split(pcm, 2):
        assert queue.audio(name, part) is None
    event = dict(id=name, state="completed", audio_samples=len(pcm) - missing)
    assert queue.count_audio(event) is None
    return queue.event(event)


@pytest.mark.parametrize("text,spoken", [
    ("电池容量为3100mAh，功率不超过65W。", "电池容量为三千一百毫安时，功率不超过六十五瓦。"),
    ("温度范围-3到6°C，降雨概率17%。", "温度范围负三到六摄氏度，降雨概率百分之十七。"),
    ("网页提到，售价8,430.06元。", "网页提到，售价八千四百三十点零六元。"),
    ("估值为10017元。", "估值为一万零一十七元。"),
    ("年产量为1100500吨。", "年产量为一百一十万零五百吨。"),
    ("行驶速度≤95km/h。", "行驶速度不超过九十五千米每小时。"),
    ("额定电压为12±2V。", "额定电压为十二正负二伏。"),
    ("充电功率10-20W。", "充电功率十到二十瓦。"),
    ("分机号0031。", "分机号零零三一。"),
    ("预计2026-05-09 09:05开放。", "预计二零二六年五月九日九点零五分开放。"),
    ("营业时间07:30–12:00。", "营业时间七点三十分到十二点整。"),
    ("时间07:05:02。", "时间七点零五分零二秒。"),
    ("时间07:00:00。", "时间七点整。"),
    ("时间07:00:31。", "时间七点零分三十一秒。"),
    ("配比是4:05。", "配比是四:零五。"),
    ("型号A-003X2。", "型号A 横杠零零三，X 二。"),
    ("版本2.3.4仍不支持。", "版本2.3.4仍不支持。"),
    ("功率为120.00瓦。", "功率为一百二十点零零瓦。"),
    ("数据流量为64GB。", "数据流量为六十四吉字节。"),
    ("工作电流≤250mA。", "工作电流不超过二百五十毫安。"),
])
def test_literal_reading_retains_details(text, spoken):
    """比较符、零、小数精度、编号、后缀、日期和单位不能被拆散改义。"""
    assert local_parts(text) == (spoken,)


def test_short_local_copy_does_not_reissue_public_or_private_text():
    """处理副本不更改本机和云端已签发回执，私有文件名不会进入云端。"""
    value = receipt("completed", "已生成表格文件《清单.xlsx》：原价42元，折后27元，运费另计。")
    original = value.local
    parts = local_parts(value.local)
    assert "".join(parts) == "已生成表格文件《清单》：原价四十二元，折后二十七元，运费另计。"
    assert value.local == original and "清单" not in value.cloud and valid_cloud_line(value.cloud)


def test_natural_breaks_keep_all_negative_and_conditional_language():
    """先选分句停顿，保护来源、条件和否定，不以删去结论换取短句。"""
    lines = local_parts(_LONG)
    assert len(lines) >= 4 and "".join(lines) == _LONG
    assert all(0 < len(line) <= 31 and line[-1] in "，。" for line in lines)
    assert any("并不包含特别展览" in line for line in lines)
    assert any("未满年龄" in line for line in lines)


def test_punctuation_free_paragraph_keeps_one_whole_measurement_and_caveat():
    """无标点网页也能在分句处分开，不丢掉小数前后位和后置的限制。"""
    line = ("网页提到当年测量水位时使用的是参考点而这一次公布的相对于海平面高度为7854.82米"
            "是包含顶部冰层的高度，并不是岩层高度。")
    lines = local_parts(line)
    assert "".join(lines) == line.replace("7854.82", "七千八百五十四点八二")
    assert any("七千八百五十四点八二米" in part for part in lines)
    assert any("并不是岩层高度" in part for part in lines)


@pytest.mark.parametrize("kind", ["report", "task"])
def test_native_receipt_is_delivered_exactly_once_with_all_segments(kind):
    """每段独立回执与等待期限，累计合成超过十二秒仍一次交付全部声音，迟到的旧段不能混进来。"""
    queue, guard, clock = queue_time()
    assert queue.offer_reply(f"visual:17:{kind}", _LONG, guard)
    parts = local_parts(_LONG)
    used = set()
    for number, line in enumerate(parts, 1):
        row = queue.next_input(True, 90)
        assert row["text"] == line and row["id"] not in used
        for old in used:
            assert not queue.text_delta(old, "过期内容")
            assert queue.audio(old, np.ones(24000)) is None
            assert queue.event(dict(id=old, state="completed", audio_samples=24000)) is None
        used.add(row["id"])
        clock.now += 6
        result = deliver(queue, row, number, seconds=7)
        if number < len(parts):
            assert result is None and not guard.is_set() and queue.pending
    assert result.cancellation is guard and not guard.is_set()
    assert queue.stats()["visual_completed"] == 1
    assert queue.next_input(True, 50) is None
    assert [int(block[0]) for block in result.pcm] == [n for n in range(1, len(parts) + 1) for _ in range(2)]


@pytest.mark.parametrize("stage", ["pending", "active", "between", "last"])
@pytest.mark.parametrize("action", ["interrupt", "cancel", "rotate"])
def test_abort_drops_every_pending_part_without_hiding_the_follow_up(stage, action):
    """旧回执中途让位，后续的旧段、迟到事件和已验证片段不能挤掉新答。"""
    queue, old, _ = queue_time()
    pipe = queue.pipeline
    assert queue.offer_reply("visual:12:report", _LONG, old)
    payload = None
    if stage == "last":
        while queue.pending.remaining_lines:
            assert deliver(queue, queue.next_input(True, 80)) is None
        payload = queue.next_input(True, 60)
    elif stage in {"active", "between"}:
        payload = queue.next_input(True, 80)
        if stage == "between":
            assert deliver(queue, payload) is None
    if action == "cancel":
        queue.cancel()
    elif action == "rotate":
        pipe.generation += 1
        assert queue.next_input(True, 45) is None
    else:
        pipe.interruption.begin(9, (old,))
        pipe.interruption.resolve(9, question=True)
        assert not pipe.interruption.saved
    assert old.is_set()
    pipe.response_guard = current = PhoneGuard()
    assert queue.offer_reply("visual:13:short", "三加五等于八。", current)
    new = queue.next_input(True, 45)
    assert new["id"] == "visual:13:short"
    if payload:
        assert not queue.text_delta(payload["id"], payload["text"])
        assert queue.audio(payload["id"], np.ones(800)) is None
        assert queue.event(dict(id=payload["id"], state="completed", audio_samples=800)) is None
    result = deliver(queue, new, 9)
    assert result.cancellation is current and set(np.concatenate(result.pcm)) == {9}
    assert not (queue.active or queue.pending or queue._held)


def test_unconfirmed_noise_does_not_issue_next_segment_or_discard_the_first():
    """背景声音待定时暂缓后段，恢复后既不从头生成，也不会只播最后一段。"""
    queue, guard, _ = queue_time()
    assert queue.offer_reply("visual:7:task", _LONG, guard)
    assert deliver(queue, queue.next_input(True, 60)) is None
    queue.pipeline.interruption.begin(11, (guard,))
    assert queue.next_input(True, 60) is None
    queue.pipeline.interruption.resolve(11)
    assert queue.next_input(True, 60)["text"] == local_parts(_LONG)[1]
    assert not guard.is_set() and len(queue.active.pcm) == 2


@pytest.mark.parametrize("fault", ["silence", "transcript", "sample_count", "oversize", "late", "ending", "total"])
def test_no_partial_report_on_failed_verification_or_insufficient_time(fault):
    """第一段已成功也不能掩盖后面的丢字、静音、超长或会话即将轮换。"""
    queue, guard, clock = queue_time()
    assert queue.offer_reply("visual:21:task", _LONG, guard)
    first = queue.next_input(True, 10 if fault == "ending" else 60)
    if fault == "ending":
        assert first is None and guard.is_set()
        return
    assert deliver(queue, first, seconds=10) is None
    row = queue.next_input(True, 60)
    if fault == "silence":
        assert deliver(queue, row, 0) is None
    elif fault == "transcript":
        assert not queue.text_delta(row["id"], "未授权的文字。")
    elif fault == "sample_count":
        assert deliver(queue, row, missing=1) is None
    elif fault == "oversize":
        assert deliver(queue, row, seconds=12.1) is None
    elif fault == "late":
        clock.now += 31
        assert queue.next_input(True, 25) is None
    elif fault == "total":
        while row:
            assert deliver(queue, row, seconds=10) is None
            row = queue.next_input(True, 60)
    assert guard.is_set() and not queue.pending and not queue.active
    assert "visual_completed" not in queue.stats()


@pytest.mark.parametrize("succeed", [True, False])
def test_impossibly_short_audio_retries_current_segment_without_mutating_text(succeed):
    """任务文字一字不少但声音明显太短时，只重试同一段一次，不套用数数时改分隔符的逻辑。"""
    queue, guard, _ = queue_time()
    body = "网页提到，临时车次只在周末开行，不包含法定节假日。"
    assert queue.offer_reply("visual:4:report", body, guard)
    first = queue.next_input(True, 90)
    assert deliver(queue, first, seconds=.2) is None
    retry = queue.next_input(True, 80)
    assert first["text"] == retry["text"] == body and first["id"] != retry["id"]
    result = deliver(queue, retry, 7, seconds=4 if succeed else .2)
    assert queue.stats()["receipt_retries"] == 1
    assert guard.is_set() is not succeed
    if succeed:
        assert set(np.concatenate(result.pcm)) == {7}
    else:
        assert result is None
    assert not queue.pending and not queue.active


@pytest.mark.parametrize("identifier", ["greet:1", "visual:2:short", "visual:3:1", "visual:4:label"])
def test_other_local_voices_are_unchanged(identifier):
    """普通视觉、型号、问候等路径继续采用各自的原始语料。"""
    queue, guard, _ = queue_time()
    line = "当前读数123瓦。" * 5
    assert queue.offer_reply(identifier, line, guard)
    assert queue.next_input(True, 60) == {"id": identifier, "text": line}
    assert deliver(queue, {"id": identifier, "text": line}, seconds=.2).cancellation is guard


@pytest.mark.parametrize("index", range(5, 35, 3))
def test_breaks_do_not_separate_the_model_version(index):
    """长代号内部的停顿只用于读音，选取分组边界时仍视作一个整体。"""
    line = "网页提到，" + "甲" * index + "型号AB-0400YX5，只在未启用降噪时可以使用，其他版本尚未核实。"
    parts = local_parts(line)
    code = "A B 横杠零四零零，Y X 五"
    assert any(code in part for part in parts)
    assert "".join(parts) == line.replace("AB-0400YX5", code)


def test_unbreakable_identifier_is_never_cut_into_a_misleading_partial_value():
    """单项极长又无可用断点时不念半个标识，也不替用户确定尚未核实的结果。"""
    value, = local_parts("该编号为" + "9" * 38 + "，尚未核实。")
    assert "任务中心" in value and "编号" not in value and "九" not in value


def test_english_paragraph_breaks_at_words_and_dots_in_versions_are_preserved():
    """英文网页按词停顿，句点前的型号仍可辨认，不能把整个英文段落当作单一代号。"""
    name = "The following accessory is not recommended for devices running version 4.2.1."
    reading = local_parts(name)
    assert len(reading) > 1 and " ".join(reading) == name
    assert local_parts("The model is AB-099X2.") == ("The model is A B 横杠零九九，X 二.",)


@pytest.mark.parametrize("terminal", ["completed", "error"])
@pytest.mark.parametrize("before_ack", [False, True])
@pytest.mark.parametrize("kind", ["task", "report", "short"])
def test_accepted_native_segment_releases_slot_before_interrupted_followup(terminal, before_ack, kind):
    """原生引擎只允许一个在途朗读。打断时即刻丢弃旧声音，等相应的完成或失败包后再发新答。"""
    queue, old, timer = queue_time()
    assert queue.offer_reply("visual:12:report", _LONG, old)
    row = queue.next_input(True, 60)
    key = row["id"]
    if before_ack:
        old.set()
    queue.event(dict(id=key, state="accepted"))
    old.set()
    current = queue.pipeline.response_guard = PhoneGuard()
    assert queue.offer_reply(f"visual:13:{kind}", "三加五等于八。", current)
    timer.now += 1.
    assert queue.next_input(True, 59) is None and not current.is_set()
    assert queue.active is None and queue.pending is not None
    assert not queue.text_delta(key, row["text"])
    assert queue.audio(key, np.ones(2400)) is None
    assert queue.event(dict(id="visual:11:report", state=terminal, audio_samples=2400)) is None
    timer.now += 1.
    assert queue.next_input(True, 58) is None
    assert queue.event(dict(id=key, state=terminal, audio_samples=2400)) is None
    assert queue.next_input(False, 58) is None
    timer.now += 1.
    follow = queue.next_input(True, 57)
    assert follow["id"] == f"visual:13:{kind}"
    assert queue.event(dict(id=key, state="completed", audio_samples=2400)) is None
    assert deliver(queue, follow, .8).cancellation is current
    assert not current.is_set() and queue.next_input(True, 56) is None
    queue.callbacks.on_task_event.assert_not_called()


@pytest.mark.parametrize("outcome", ["timeout", "generation", "cancel", "newer", "revoked"])
def test_native_release_wait_is_bounded_and_revocable(outcome):
    """不完整的旧会话不应无限挡住新问题，等待期间仍遵守撤销、代次、替换及剩余时间。"""
    queue, old, timer = queue_time()
    queue.offer_reply("visual:8:task", "报告做好了。", old)
    name = queue.next_input(True, 70)["id"]
    queue.event(dict(id=name, state="accepted"))
    old.set()
    if outcome == "cancel":
        queue.cancel()
    if outcome == "generation":
        queue.pipeline.generation += 1
    current = queue.pipeline.response_guard = PhoneGuard()
    assert queue.offer_reply("visual:9:task", "这是最新的答复。", current)
    if outcome not in {"cancel", "generation"}:
        timer.now += 1
        assert queue.next_input(True, 60) is None
        if outcome == "timeout":
            timer.now = 10.5
        else:
            current.set()
            if outcome == "newer":
                current = queue.pipeline.response_guard = PhoneGuard()
                assert queue.offer_reply("visual:10:task", "换一个问题。", current)
            queue.event(dict(id=name, state="completed", audio_samples=0))
            if outcome == "revoked":
                assert queue.next_input(True, 58) is None and not queue.pending
                return
    answer = queue.next_input(True, 58)
    assert answer["id"] == ("visual:10:task" if outcome == "newer" else "visual:9:task")
    assert not current.is_set()
