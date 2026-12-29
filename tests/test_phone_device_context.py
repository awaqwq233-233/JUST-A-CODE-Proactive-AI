"""只读问句、跨字段合并、上下文隔离以及公开解释均从正式入口验证。"""

from datetime import datetime
from types import SimpleNamespace

import pytest

from src.brain.agent.phone_delivery import public_topic
from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import receipt
from src.tools import phone_status
from src.tools.phone_readings import read_fields


@pytest.mark.parametrize("text, fields", [
    ("给我查查CPU现在用到百分之多少", ("cpu",)),
    ("你帮我看一眼现在这台电脑有多忙", ("cpu",)),
    ("这台电脑的内存还富余多少", ("memory",)),
    ("还空了多少运行内存", ("memory",)),
    ("现在内存实际用了多少GB", ("memory",)),
    ("处理器这会儿忙到什么程度", ("cpu",)),
    ("你在充电吗", ("battery",)),
    ("帮忙查查充电器还连着吗", ("battery",)),
    ("查看当前硬盘还剩多少空间", ("disk",)),
    ("机器上次开机是什么时候", ("boot",)),
    ("查一下现在这台笔记本开了多久", ("boot",)),
    ("你能不能告诉我现在几点了来着", ("time",)),
    ("现在是周几来着", ("time",)),
    ("看看这会儿内存和CPU的情况", ("memory", "cpu")),
    ("查询CPU使用率和内存可用多少", ("cpu", "memory")),
    ("查一下处理器、内存和电量", ("cpu", "memory", "battery")),
])
def test_real_time_readings_never_schedule_search(text, fields):
    """只按用户明确要求的字段读取本机，不在前台抢占报告，不授权后台检索。"""
    plan = plan_turn(text)
    assert plan and plan.kind == "system" and plan.scope == fields
    assert not plan.lookup and not plan.background and not public_topic(text)


@pytest.mark.parametrize("query", [
    "当前蓝牙连的是哪台设备", "当前登录用户叫示例甲吗", "此刻连接的网络名称", "刚复制的那段文字",
    "现在正连的无线网是不是叫果园", "当前前台的窗口名称", "最近浏览过的页面",
    "上次登录的用户", "正在编辑的项目叫样例", "本机内存占用", "处理器眼下的温度是多少",
    "蓝牙正连着哪些设备", "系统时钟现在报几点", "电脑上的项目是不是叫演示程序",
    "这台笔记本的设备名称", "我这边网络测速有多快",
])
def test_local_context_cannot_become_search_keyword(query):
    """即使摘要或改写器剥去了前缀，任务侧也要拒绝将本机上下文作为公开查询。"""
    for prefix in ("查询", "你能不能查下", "帮忙查查"):
        plan = plan_turn(prefix + query)
        assert not plan or not plan.lookup
    assert not public_topic(query)


@pytest.mark.parametrize("query", [
    "东京现在几点", "处理器高负载的原理", "CPU利用率和负载的区别", "笔记本电池保养方法",
    "无线网络的常见标准", "内存频率单位怎么换算", "内存条容量的计算方法", "锂电池回收流程",
])
def test_general_questions_keep_web_coverage(query):
    """相同领域的科普问题仍可选择实时检索，不会返回这台机器的状态。"""
    plan = plan_turn("请上网搜索" + query)
    assert plan.kind == "web" and plan.lookup and public_topic(query)


def test_disk_is_restricted_to_data_volume(monkeypatch):
    """磁盘读数只接触固定的用户数据卷，忽略任意口述路径，不在正文和证据中写入路径。"""
    visits = []

    def sample(path):
        """返回可用空间和留给系统的保留空间，不能直接用总量减已用值。"""
        visits.append(path)
        return SimpleNamespace(total=512 * 1024**3, used=200 * 1024**3, free=300 * 1024**3)

    monkeypatch.setattr(phone_status.os.path, "expanduser", lambda value: "/synthetic/owner")
    monkeypatch.setattr(phone_status.shutil, "disk_usage", sample)
    value = phone_status.read_status("disk", "/synthetic/other")
    assert visits == ["/synthetic/owner"] and value.status == "completed"
    assert "300.0G" in value.answer and "312" not in value.answer
    assert "synthetic" not in value.answer + value.evidence
    assert receipt(value.status, value.answer, public=True).cloud == value.answer


def test_boot_and_partial_combination(monkeypatch):
    """启动时刻和时长来自同一时钟，单项读数缺失不能吞掉其余答案。"""
    start = datetime(2026, 4, 6, 8, 2)

    class SimulatedClock(datetime):
        """仅控制本轮模拟的系统时钟。"""

        @classmethod
        def now(cls, tz=None):
            """返回距离开机时间一天多的固定时刻。"""
            return cls(2026, 4, 7, 9, 10)

    def run(args, **opts):
        """系统命令和超时均固定，拒绝向获取用户信息的命令扩张。"""
        assert args == ["/usr/sbin/sysctl", "-n", "kern.boottime"] and opts["timeout"] == 2
        return SimpleNamespace(stdout="{ sec = " + str(int(start.timestamp())) + ", usec = 0 } 未授权文字")

    monkeypatch.setattr(phone_status, "datetime", SimulatedClock)
    monkeypatch.setattr(phone_status.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(phone_status.subprocess, "run", run)
    monkeypatch.setattr(phone_status, "get_system_info", lambda args: "")
    result = phone_status.read_requested(("boot", "battery"))
    assert "4月6日8点2分" in result.answer and "1天1小时8分钟" in result.answer
    assert result.status == "partial" and "电量" in result.answer
    assert "未授权文字" not in result.answer + result.evidence
    assert not read_fields("查询内存和运行程序")
    assert not read_fields("这台手机电量还剩多少")
    with pytest.raises(ValueError):
        phone_status.read_requested(("boot", "process_name"))
