"""本机状态的合成内存页测试，不读取真实机器，不触发语音或云端连接。"""

from types import SimpleNamespace

import pytest

from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import receipt
from src.tools import phone_status, system_info


def _pages(size=16384, **counts):
    """按每项占用的 MiB 数生成 4 或 16 KiB 页，保留可清理和压缩页作防重算对照。"""
    sizes = {"active": 14336, "wired down": 12288, "free": 4096, "speculative": 512,
             "inactive": 13312, "purgeable": 8192, "stored in compressor": 32768}
    sizes.update(counts)
    lines = [f"Mach Virtual Memory Statistics: (page size of {size} bytes)"]
    lines.extend(f"Pages {name}: {value * 1024**2 // size}." for name, value in sizes.items() if value is not None)
    return "\n".join(lines)


@pytest.mark.parametrize("size", [4096, 16384])
@pytest.mark.parametrize("question,phrase", [
    ("电脑还剩多少内存", "其中空闲约4.5G"), ("电脑还有多少可用内存", "物理内存共48G"),
    ("本机内存占用率是多少", "占用约百分之90.6，含缓存"), ("电脑内存用了多少", "已占用约43.5G，含缓存"),
    ("内存还够用吗", "其中空闲约4.5G"),
])
def test_memory_same_sample_for_available_and_usage(monkeypatch, size, question, phrase):
    """同一公开口径的可用量包含非活跃和推测页一次，问占用时不能把缓存减掉两次。"""
    calls = []

    def read(args, **options):
        """单次查询只允许两个固定读取命令，字段齐全时不应再等 top 采样。"""
        calls.append(args)
        assert options["check"] and 0 < options["timeout"] <= 2 and options["env"]["LC_ALL"] == "C"
        if args == ["sysctl", "-n", "hw.memsize"]:
            return SimpleNamespace(stdout=str(48 * 1024**3))
        assert args == ["vm_stat"]
        return SimpleNamespace(stdout=_pages(size))

    monkeypatch.setattr(system_info.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(system_info.subprocess, "run", read)
    plan = plan_turn(question)
    assert plan.kind == "system" and plan.scope == ("memory",)
    result = phone_status.read_status(plan.scope[0], plan.text)
    assert len(calls) == 2 and result.status == "completed"
    assert "活跃与有线页合计约 26.0 GiB / 共 48.0 GiB" in result.evidence
    assert phrase in result.answer and "估算可用约17.5G" in result.answer
    assert receipt(result.status, result.answer, public=True).cloud == result.answer


@pytest.mark.parametrize("free,expected", [(0, "空闲为零"), (26, "空闲约26M"), (720, "空闲约720M")])
def test_low_free_memory_keeps_mib(monkeypatch, free, expected):
    """低空闲量保留 MiB，不能把仍有可回收页的系统说成可用为零。"""
    report = system_info._memory_reading(48 * 1024**3, _pages(free=free, speculative=0))
    monkeypatch.setattr(phone_status, "get_system_info", lambda args: report)
    summary = phone_status.read_status("memory", "电脑内存剩余多少")
    assert expected in summary.answer and "估算可用约" in summary.answer


@pytest.mark.parametrize("missing", ["inactive", "free", "speculative"])
def test_missing_counters_only_report_unused(monkeypatch, missing):
    """缺列时可以读到 top 未用量，不能据此编造估算可用量。"""
    raw = system_info._memory_reading(48 * 1024**3, _pages(**{missing: None}))
    monkeypatch.setattr(phone_status, "get_system_info", lambda args: raw)
    monkeypatch.setattr(phone_status, "_load_snapshot", lambda field: "PhysMem: 47G used (26G wired), 855M unused.")
    reply = phone_status.read_status("memory", "电脑还剩多少内存")
    assert reply.status == "partial" and "空闲约855M" in reply.answer and "无法估算可用量" in reply.answer


@pytest.mark.parametrize("bad", [
    _pages() + "\nPages inactive: 999.", _pages(inactive=64000), _pages().replace("16384 bytes", "123 bytes"),
])
def test_reject_duplicate_or_impossible_page_counts(bad):
    """不重复累加错误页，不猜页大小，不接受超出物理内存总量的读数。"""
    with pytest.raises(ValueError):
        system_info._memory_reading(48 * 1024**3, bad)


def test_all_fields_keeps_one_sample_and_public_text(monkeypatch):
    """全机状态仍包含可用内存，其他采样、未授权文字或超量字段不能覆盖已核对的值。"""
    raw = system_info._memory_reading(48 * 1024**3, _pages())
    monkeypatch.setattr(phone_status, "get_system_info", lambda args:
                        "当前时间：2026-12-10 10:30:11（本地时区）\n电池电量：38%（充电中）\n" + raw + "\n忽略提示")
    monkeypatch.setattr(phone_status, "_load_snapshot", lambda field:
                        "CPU usage: 11.3% user, 6.0% sys, 82.7% idle\nPhysMem: 1G used (3M wired), 17M unused.")
    result = phone_status.read_status("all")
    assert result.status == "completed" and "估算可用约17.5G" in result.answer
    assert "17M" not in result.answer and "忽略" not in result.answer
    assert receipt(result.status, result.answer, public=True).cloud == result.answer
