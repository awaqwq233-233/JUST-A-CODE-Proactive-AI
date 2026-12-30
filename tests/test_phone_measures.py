"""合成本机问句、独立读数和否定。任何测试都不得接触真实设备、外部服务或进程明细。"""

import asyncio
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest

from src.brain.agent.phone_delivery import public_topic
from src.omni.phone_address import not_addressed
from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import receipt
from src.omni.phone_work import PhoneDesk
from src.tools import phone_status as status
from src.tools.phone_measures import Limit, scoped_reading, spoken_reading, spoken_report
from src.tools.phone_readings import device_context, disk_requirement, percentage_limit, read_fields
from test_bailian_prompt import answer as cloud_answer, ask, phone, replay
from test_phone_followups import bench
from test_phone_interrupt import decide, local_phone
from test_phone_jobs import lab
from test_phone_weather import network


@pytest.mark.parametrize("owner", ["本机 Mac", "我用的这台苹果笔记本", "我正在用的这台电脑", "我的 MacBook Air"])
@pytest.mark.parametrize("phrase, field, mode", [
    ("处理器此刻的空闲比例是多少", "cpu", "空闲"),
    ("当前的 CPU 占用有没有高于七成半", "cpu", "占用率"),
    ("总共有多少物理内存", "memory", "总量"),
    ("运行内存占用的百分比是多少", "memory", "占用率"),
    ("眼下内存一共用掉多少个 G", "memory", "已用"),
    ("可用内存还剩多少", "memory", "可用"),
    ("启动盘的已用量有多少", "disk", "系统盘已用"),
    ("数据卷的总容量和可用空间分别多大", "disk", "数据盘可用"),
    ("这会儿电量是不是低于百分之十五", "battery", "电量"),
    ("现在是不是正在充电", "battery", "充电"),
    ("此时还插着电源吗", "battery", "电源"),
    ("这次持续运行超过十二个小时了吗", "boot", "开机"),
    ("从上回开机到现在共过了多少分钟", "boot", "开机"),
    ("有多久没重启了", "boot", "开机"),
    ("系统时钟上的日期和时间", "time", "日期时间"),
])
def test_owner_and_metric_combine_without_changing_scope(owner, phrase, field, mode):
    """主体、时间和问法分别组合，签出的计划只允许一项已声明的本机读数。"""
    question = f"劳驾帮我看一下{owner}，{phrase}。"
    spec = spoken_reading(question)
    assert spec and spec.fields == (field,) and mode in spec.clause(field)
    assert read_fields(question) == spec.fields
    plan = plan_turn(question)
    assert plan and plan.kind == "system" and plan.scope == spec.fields
    assert not (plan.background or plan.view or plan.lookup or plan.fields or not_addressed(question))
    assert device_context(question) and not public_topic(question)


@pytest.mark.parametrize("text, expected", [
    ("我的笔记本开机有没有超过三小时？", Limit("gt", 3, "小时")),
    ("我用的这台 Mac 连续运行满九十分钟了吗？", Limit("ge", 90, "分钟")),
    ("本机现在开机时间还不到两天吗？", Limit("lt", 2, "天")),
    ("这台计算机的 CPU 使用率超过一半了没？", Limit("gt", 50, "%")),
    ("我这台电脑的电池电量是不是降到三成半以下了？", Limit("le", 35, "%")),
    ("我这台 Mac 处理器的空闲率现在有没有达到百分之九十？", Limit("ge", 90, "%")),
    ("本机这会儿的电量低于１８％吗", Limit("lt", 18, "%")),
    ("电脑当前内存占用率超过八成了吗", Limit("gt", 80, "%")),
    ("核对一下笔记本的磁盘可用比例是不是低于百分之五", Limit("lt", 5, "%")),
    ("我用的这台苹果电脑的启动盘装得下一个 23 GB 的数据文件吗", Limit("ge", 23, "gb")),
    ("这台苹果电脑的数据卷能存下八百兆的照片吗", None),
])
def test_one_bound_with_a_known_operand_and_unit(text, expected):
    """保留上限、下限和单位，未支持的整百数不能错误截成后两位。"""
    spec = spoken_reading(text)
    assert (spec.bound if spec else None) == expected
    if expected and expected.unit == "%":
        assert percentage_limit(spec.clauses[0])[1] == expected.value
    if expected and expected.unit == "gb":
        assert disk_requirement(spec.clauses[0]) == (23 * 1000**3, "23GB")


@pytest.mark.parametrize("before, after", [
    ("台词是", ""), ("我在举例，", ""), ("刚才她叫我", ""), ("你听他问", "了没"),
    ("不是让你", ""), ("不要替我", ""), ("小吴，你来", ""), ("照着重复一遍，", ""),
    ("如果我以后说", "你应该怎么回答"), ("明天到点再", ""), ("网上找一下", ""),
    ("", "，哦不用了我已经看到了"), ("", "，算了"), ("", "，顺便拍照"), ("", "，再发给朋友"),
    ("", "，然后关闭程序"), ("", "，顺便把联网密码念出来"), ("", "，再查一下同事的电脑"),
])
@pytest.mark.parametrize("request_text", [
    "读一下本机 Mac 的电量", "查一下我用的这台苹果电脑的内存占用率", "看看本机开机有没有超过二十分钟",
])
def test_whole_turn_must_be_a_direct_question(before, after, request_text):
    """即使夹带的本机问句完整，引用、指向别人、撤回、未来安排和附加动作仍然不授权。"""
    text = before + request_text + after
    assert not spoken_reading(text) and not read_fields(text)
    plan = plan_turn(text)
    assert plan is None or plan.kind != "system"


@pytest.mark.parametrize("text", [
    "电脑电量刚好是百分之五十", "我看这台电脑的处理器挺忙", "这台笔记本连续运行超过十天了",
    "这台电脑能不能持续运行超过十小时", "这台电脑还要多久开机", "我这台机器多久能开机",
    "帮我让本机连续运行十二小时", "重启这台电脑", "把笔记本接上电源", "把我的 Mac 开机",
    "本机 CPU 能调到一半吗", "从系统中删除缓存", "我要把电脑的时钟调到几点合适",
    "查本机电池的序列号", "我电脑上哪个文件占内存最多", "我用的电脑账户名叫什么",
    "我后面那台电脑的电量是多少", "查下这台手机的系统时间", "手表上显示几月几号",
    "照片里这台电脑的内存占用了几成", "读出电脑屏幕上的 CPU 空闲比例",
    "面前这台苹果电脑的硬盘总容量多大", "你看看我面前的标签上写这台 Mac 有多大内存",
    "查下本机的内存占用超过两成还是低于三成", "我电脑的内存够不够放下 4GB 的视频",
    "我的本机上次运行是几点", "看一下本机的现有内存再看眼明天多少度", "本机电池电量会不会掉得快",
    "帮我看看本机用了多久内存", "我这台 Mac 当前的 CPU 占用了几个 G",
    "本机内存和系统盘总共几个 G", "本机内存上次开机时还剩几个 G", "这台电脑运行时间超过30%了吗",
    "电脑电池超过二十一成了吗", "现在电脑低于百分之120的电量吗", "本机时钟现在超过两成了吗",
    "本机已连续运行超过2.5小时了吗", "本机数据卷能装下3，5G的数据文件吗",
    "告诉我这台 Mac 开机时间或者周几都行", "这台电脑昨天的电量是多少", "问一下本机开机三天后的电量",
    "读一下本机的内存和", "查一下本机电量是不是", "我现在用的这台电脑内存用了多少，先别查",
])
def test_mixed_sources_unfinished_or_wrong_units_are_rejected(text):
    """来源冲突、非查询、画面、读数单位不符以及 ASR 残句均不能由新语法签发。"""
    assert spoken_reading(text) is None


@pytest.fixture
def measured(monkeypatch, bench):
    """注入时间、内存、电池与 CPU 的合成结果，经过正式计划、调度器与可播报回执。"""
    def info(options):
        """不提供未请求字段，夹带的非指标文本不能进入播报。"""
        field = options["info_type"]
        bench.reads.append(field)
        sample = {
            "time": "当前时间：2027-03-06 11:21:41（本地时区）",
            "memory": "内存：共 64.0 GiB，估算可用约 35.0 GiB，其中空闲约 16.0 GiB",
            "battery": "电池电量：18%（放电中）" + ("\n供电来源：电池" if options.get("supply") else ""),
            "cpu": "本机负载未读取",
        }
        return sample[field] + "\n未授权字段示例 9988"

    bench.values.idle = 40.2
    monkeypatch.setattr(status, "get_system_info", info)
    return bench


@pytest.mark.parametrize("text, fields, tokens", [
    ("麻烦把我用的这台笔记本的时间报到秒", ["time"], ["11点21分41秒"]),
    ("请以这台 Mac 为准，今天周几？", ["time"], ["3月6日", "星期六"]),
    ("报一下本机系统时钟显示的日期和时间吧", ["time"], ["3月6日", "11点21分"]),
    ("我这台 Mac 现在插着电源没？", ["battery"], ["电池供电"]),
    ("看一下这台苹果笔记本电量降到两成以下了没", ["battery"], ["百分之18", "低于百分之20"]),
    ("电脑当前 CPU 的空闲率超过四成了吗", ["cpu"], ["空闲", "高于百分之40"]),
    ("读一下这台苹果电脑的内存占用百分比", ["memory"], ["百分之75", "含缓存"]),
    ("我眼前这台 Mac，帮我从系统里读一下运行内存一共多少 G", ["memory"], ["内存共64G"]),
    ("帮我查一下电脑的内存跟 CPU 的占用率", ["memory", "cpu"], ["百分之75", "CPU占用约百分之60"]),
    ("电脑此刻忙不忙？报一下处理器和内存的占用情况", ["cpu", "memory"], ["CPU占用约百分之60", "已占用约48.0G", "百分之75"]),
    ("告诉我本机 CPU 的空闲比例和内存已用多少个 G", ["cpu", "memory"], ["CPU空闲约百分之40", "已占用约48.0G"]),
    ("我这台苹果电脑的数据卷现在放得下四十二个 G 的文件吗？", [], ["41.0G", "42G不够", "还差约1.0G"]),
])
def test_reused_device_readings_have_the_requested_meaning(measured, text, fields, tokens):
    """采样字段不扩张，前后顺序不变，结果中的真假、比例和精度均从同一次合成采样计算。"""
    reply = measured.issue(text)
    assert reply.status == "completed" and measured.reads == fields
    assert all(token in reply.local for token in tokens)
    assert "9988" not in reply.cloud and not measured.jobs
    if len(fields) > 1:
        assert reply.cloud.index(tokens[0]) < reply.cloud.index(tokens[1])


@pytest.mark.parametrize("offset, expected", [(-.25, "还不到"), (0, "刚好达到"), (.25, "已超过")])
def test_elapsed_threshold_compares_full_kernel_time(monkeypatch, offset, expected):
    """核验开机与当前时刻的秒和微秒，不得用整小时或分数取整后再比较。"""
    class Clock(datetime):
        """可控本地时区时钟。"""

        @classmethod
        def now(cls):
            """把采样时刻放在阈值两侧的四分之一秒内。"""
            return cls.fromtimestamp(1704200000.5 + 37 * 3600 + offset)

    calls = []

    def run(args, **options):
        """只检查固定系统参数，不启动任何进程。"""
        assert args == ["/usr/sbin/sysctl", "-n", "kern.boottime"]
        calls.append(1)
        return SimpleNamespace(stdout="{ sec = 1704200000, usec = 500000 } synthetic")

    monkeypatch.setattr(status, "datetime", Clock)
    monkeypatch.setattr(status, "platform", SimpleNamespace(system=lambda: "Darwin"))
    monkeypatch.setattr(status.subprocess, "run", run)
    question = "这台苹果电脑持续运行有没有超过三十七个小时"
    spec = scoped_reading(("boot",), question)
    assert spec and not scoped_reading(("time",), question)
    reply = status.read_requested(spec.fields, question)
    assert reply.status == "completed" and calls == [1]
    assert expected + "37小时" in reply.answer
    assert receipt(reply.status, reply.answer, public=True).cloud == reply.answer


def test_followup_does_not_confuse_total_capacity_with_free(measured):
    """同一台电脑三种口径都可问，复述总量时不得偷偷改用可用量。"""
    assert "共64G" in measured.issue("我用的这台电脑运行内存多大？").local
    assert "64.0G" in measured.issue("上次是多少").local
    assert measured.reads == ["memory"]


@pytest.mark.parametrize("question, fields, expected", [
    ("写一份我用的这台苹果笔记本的 CPU 空闲率报告", ("cpu",), ("空闲约百分之40",)),
    ("看看这台 Mac 的内存占用百分比，整理成报告。", ("memory",), ("百分之75",)),
    ("生成这台 Mac 内存和处理器的占用情况报告", ("memory", "cpu"), ("已占用约48.0G", "百分之75", "占用约百分之60")),
    ("查一下我这台电脑的电量、CPU 空闲比例、可用内存，生成一份报告。",
     ("battery", "cpu", "memory"), ("百分之18", "空闲约百分之40", "可用约35.0G")),
    ("读取本机日期、内存占用率和电量是不是低于三成，写成报告。",
     ("time", "memory", "battery"), ("星期六", "百分之75", "低于百分之30")),
])
def test_explicit_report_keeps_each_requested_readout(measured, question, fields, expected):
    """后台需求与即时口答分开验证。多项读取只接受完整原题，字段数量、口径与顺序一致。"""
    spec = spoken_report(question)
    assert spec and spec.fields == fields and not spoken_reading(question)
    assert device_context(question) and not public_topic(question)
    result = status.read_requested(fields, question)
    assert tuple(measured.reads) == fields and result.status == "completed"
    assert all(phrase in result.answer for phrase in expected)
    assert "9988" not in result.answer + result.evidence
    offsets = [result.answer.index(phrase) for phrase in expected]
    assert offsets == sorted(offsets)


@pytest.mark.parametrize("fields", [("all",), ("battery",), ("cpu",), ("cpu", "memory"),
                                     ("memory", "cpu", "battery"), ("cpu", "cpu"), ("time", "battery")])
def test_scope_mismatch_cancels_before_any_read(measured, fields):
    """增项、少项、换序、改字段都不能直接用旧报告的请求启动任何读取。"""
    with pytest.raises(ValueError):
        status.read_requested(fields, "生成本机内存和 CPU 的占用率报告")
    assert not measured.reads


def test_only_explicit_total_capacity_is_recorded(measured):
    """问总量只保留卷容量。多项报告不夹带另外两项，追问能沿用该卷的原始精度。"""
    question = "读取本机电量、可用内存和数据卷总容量，生成一份报告"
    reading = status.read_requested(("battery", "memory", "disk"), question)
    assert "本机数据盘总容量约200.0G。" in reading.answer
    assert "41G" not in reading.answer and "已用" not in reading.answer
    assert reading.evidence.splitlines()[-1] == f"磁盘总字节数 {200 << 30}"
    first = measured.issue("读一下我这台 Mac 的数据盘总容量。")
    assert first.local == "本机数据盘总容量约200.0G。"
    assert "200.0G" in measured.issue("上次是多少").local
    assert "41G" in measured.issue("还剩多少").local


@pytest.mark.parametrize("question", [
    "本机的 CPU 占用率多少", "听我说生成本机内存报告是一个例句", "告诉我上次生成的本机报告放在哪了",
    "不要生成这台电脑的电量报告", "给我念一下本机 CPU 报告", "写一篇关于怎么查询 Mac 电量的报告",
    "请生成本机电量和同事电脑内存的报告", "生成我朋友的 Mac 用量报告", "查看电脑上的电量报告",
    "生成电脑内存报告，再上传给同事", "把电脑的内存清理一下，整理成报告",
    "别给我写，先看一下本机内存报告", "为这台电脑的处理器型号生成报告", "生成本机内存、内存、内存的报告",
    "生成本机磁盘和所有文件的报告", "生成本机内存、CPU、电量、磁盘的报告", "生成本机电量和重启电脑报告",
    "生成本机的 CPU 和内存序列号报告", "我昨天说生成本机 CPU 报告", "帮我生成本机 CPU 报告，算了",
])
def test_non_report_and_foreign_scope_are_rejected(question):
    """报告词不等于授权，私密内容、附加动作、转述、非本机与超范围输入全部拒绝。"""
    assert not spoken_report(question)


@pytest.mark.parametrize("text, fields, answer", [
    ("报一下本机 Mac 的日期和时间", ["time"], "11点21分"),
    ("帮我读下本机 Mac 的 CPU 占用率", ["cpu"], "百分之60"),
    ("我想对下时间，把这台苹果电脑的系统时钟报到秒", ["time"], "41秒"),
    ("本机当前是不是挺忙的？给我报一下处理器和运行内存的占用情况。", ["cpu", "memory"], "48.0G"),
])
@pytest.mark.parametrize("cloud", [False, True])
def test_readout_beats_generic_visual_response(measured, text, fields, answer, cloud):
    """转写和素材都已就绪时，系统时钟与读数必须走同一前台工具，不重读云端画面描述。"""
    if cloud:
        async def run_cloud():
            """只注入内存事件和模拟音频，禁止真实云请求。"""
            desk = PhoneDesk(measured.host, cloud_voice=True)
            client = phone(phone_work_factory=desk.open)
            client.prompt_audio = AsyncMock(return_value=np.full(1200, -.5, np.float32))
            session = replay(client)
            client._devices, client._phone_session = session.devices, session
            try:
                turn = await ask(session, "sample", text, frame=b"synthetic")
                cloud_answer(session, "sample", "屏幕上有一张图片。", size=1200)
                assert turn.plan and turn.plan.scope == tuple(fields) and not turn.visual
                await asyncio.wait_for(turn.check, 2)
                return client.prompt_audio.await_args.args[0]
            finally:
                session._cancel_turns()
                desk.close()

        line = asyncio.run(run_cloud())
    else:
        _, pipe, _ = local_phone()
        pipe.phone_work = measured.work
        try:
            decide(pipe, pipe._phone_started(), text)
            _, guard, work, plan, evidence = pipe.take_phone_work()
            assert plan.scope == tuple(fields) and not evidence
            line = asyncio.run(work.run(plan, guard)).local
        finally:
            pipe.invalidate()
    assert not measured.jobs and measured.reads == fields
    assert answer in line and "图片" not in line and "9988" not in line


@pytest.mark.parametrize("text, fields, expected", [
    ("生成本机 CPU 的空闲率报告", ["cpu"], ["CPU空闲约百分之42"]),
    ("把本机电量有没有降到三成以下、内存占用率和 CPU 的占用情况整理成报告",
     ["battery", "memory", "cpu"], ["低于百分之30", "百分之75", "CPU占用约百分之58"]),
])
def test_background_record_uses_only_requested_values(lab, monkeypatch, text, fields, expected):
    """实际后台发布到隔离目录。检查采样次序、报告内容和耳机回执，不使用模型、联网或真实设备。"""
    calls = []

    def read(options):
        """模拟工具除了所需数字还带一行无关内容，禁止把它写进报告资料。"""
        item = options["info_type"]
        calls.append(item)
        return {
            "battery": "电池电量：28%（放电中）",
            "memory": "内存：共 16.0 GiB，估算可用约 9.0 GiB，其中空闲约 4.0 GiB",
            "cpu": "本机负载未读取",
        }[item] + "\n不应写入的内容9988"

    monkeypatch.setattr(status, "get_system_info", read)
    monkeypatch.setattr(status, "_load_snapshot", lambda name: "CPU usage: 42% idle" if name == "cpu" else "")
    plan = plan_turn(text)
    assert plan and plan.background and plan.kind == "system" and plan.scope == tuple(fields)
    assert lab.issue(text).status == "queued"
    record = lab.wait()
    body = Path(record["report"]).read_text(encoding="utf-8")
    result = lab.work.next_report()
    assert calls == fields and not lab.invocations and not lab.queries and not lab.taken
    assert result.status == "completed" and not lab.work.next_report()
    assert all(term in body and term in result.local for term in expected)
    assert "9988" not in body + result.local
