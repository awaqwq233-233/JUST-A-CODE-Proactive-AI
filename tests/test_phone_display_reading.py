"""在模拟环境核对通用机型单键读取及内屏亮度的能力边界。"""

from contextlib import nullcontext
import io
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import receipt
from src.tools import phone_device as device
from src.tools.phone_status import read_requested, read_status


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """默认禁止启动进程、载入硬件接口或读取其它系统标量。"""
    monkeypatch.setattr(device.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(device, "_sysctl", Mock(side_effect=AssertionError))
    monkeypatch.setattr(device.c, "CDLL", Mock(side_effect=AssertionError))
    monkeypatch.setattr(subprocess, "Popen", Mock(side_effect=AssertionError))
    monkeypatch.setattr(subprocess, "run", Mock(side_effect=AssertionError))


@pytest.mark.parametrize("family", [
    "MacBook", "MacBook Neo", "MacBook Air", "MacBook Pro", "Mac Studio", "Mac mini", "Mac Pro", "iMac", "iMac Pro",
])
@pytest.mark.parametrize("suffix", [b"", b"\n"])
def test_product_family_is_the_only_reported_value(monkeypatch, family, suffix):
    """已读出商品系列时，语音回执和本地依据均不得附加机型代码或其它设备资料。"""
    probe = Mock(return_value=family.encode("ascii") + suffix)
    monkeypatch.setattr(device, "_profile_scalar", probe)
    plan = plan_turn("我在填表，麻烦你把这个笔记本的机型名称念一下")
    assert plan and plan.kind == "system" and plan.scope == ("model_family",)
    result = read_requested(plan.scope, plan.text)
    probe.assert_called_once_with("model_family")
    device._sysctl.assert_not_called()
    assert result.status == "completed" and result.answer == f"这台电脑的机型是 {family}。"
    assert result.evidence == f"通用机型 {family}"
    assert receipt(result.status, result.answer, public=True).cloud == result.answer


@pytest.mark.parametrize("raw", [
    None, "", b"", b"Mac", b"MacBook Pro\n\n", b"MacBook Pro\r\n", b"MacBook Pro extra", b"MacBook Pro\x00",
    b"MacBook Pro /private/example", b"MacBook Pro\nother", b"MacBook Pro (2020)", b"Mac15,7",
    b"MacBook Pro\nMacBook Air", b"MacBook\xff", b"unknown", b" Mac mini", b"Mac mini ",
])
def test_unverified_name_only_allows_previous_generic_fallback(monkeypatch, raw):
    """陌生名称、夹带文字与多行结果不能直接播报，旧通用代码无法解析时保留部分结果。"""
    monkeypatch.setattr(device, "_profile_scalar", lambda _: raw)
    probe = Mock(return_value="Mac15,7")
    monkeypatch.setattr(device, "_sysctl", probe)
    result = read_status("model_family", "查一下本机通用机型名称")
    probe.assert_called_once_with("model_id")
    assert result.status == "partial" and "无法确认商品名" in result.answer
    assert result.evidence == "机型 Mac15,7" and "MacBook" not in result.answer and "private" not in result.answer


@pytest.mark.parametrize("mode", [
    "ok", "source-failed", "source-timeout", "filter-failed", "filter-timeout", "filter-missing",
])
def test_hardware_summary_only_enters_the_fixed_string_filter(monkeypatch, mode):
    """上游只产出最小硬件摘要，Python 只接收单一字符串。失败、超时均不得采信半份结果。"""
    upstream = Mock(stdout=io.BytesIO(b"synthetic"))
    upstream.poll.return_value = 0 if mode in {"ok", "source-failed"} else None
    upstream.wait.return_value = int(mode == "source-failed")
    if mode == "source-timeout":
        upstream.wait.side_effect = [subprocess.TimeoutExpired("source", .5), 0]
    start = Mock(return_value=nullcontext(upstream))
    run = Mock(return_value=SimpleNamespace(returncode=int(mode == "filter-failed"), stdout=b"MacBook Air\n"))
    if mode == "filter-timeout":
        run.side_effect = subprocess.TimeoutExpired("filter", 3)
    if mode == "filter-missing":
        run.side_effect = FileNotFoundError()
    monkeypatch.setattr(subprocess, "Popen", start)
    monkeypatch.setattr(subprocess, "run", run)
    name = device._machine_name()
    options = dict(stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={"LC_ALL": "C"})
    start.assert_called_once_with(["/usr/sbin/system_profiler", "-detailLevel", "mini", "-timeout", "2", "-json",
                                   "SPHardwareDataType"], stdin=subprocess.DEVNULL, **options)
    run.assert_called_once_with(["/usr/bin/plutil", "-extract", "SPHardwareDataType.0.machine_name", "raw",
                                 "-expect", "string", "-o", "-", "-"], stdin=upstream.stdout, timeout=3, **options)
    assert upstream.wait.called and upstream.kill.called == (upstream.poll.return_value is None)
    assert name == ("MacBook Air" if mode == "ok" else None)


@pytest.mark.parametrize("field", [
    "SPHardwareDataType", "SPHardwareDataType.0.machine_name", "machine_name", "model_id", "serial", "hostname",
    "model_family.other", "model_family\n", "display", "battery", "",
])
def test_profile_fields_are_not_passthrough(field):
    """工具参数不能指定系统报告种类、路径或命令选项。"""
    with pytest.raises(ValueError):
        device._profile_scalar(field)
    subprocess.Popen.assert_not_called()


def test_identifier_only_request_does_not_read_name(monkeypatch):
    """原有机型标识符问句保留旧读数，不能扩大成产品资料查询。"""
    probe = Mock(return_value="Mac14,2")
    monkeypatch.setattr(device, "_sysctl", probe)
    answer = read_status("model_id", "本机机型标识符是什么")
    probe.assert_called_once_with("model_id")
    assert answer.status == "completed" and answer.evidence == "机型 Mac14,2"
    subprocess.Popen.assert_not_called()


def test_missing_external_tools_preserve_older_family_support(monkeypatch):
    """旧机型代号已能确认系列时，不因系统摘要缺失而丢掉已知系列。"""
    monkeypatch.setattr(device, "_profile_scalar", Mock(side_effect=FileNotFoundError()))
    monkeypatch.setattr(device, "_sysctl", Mock(return_value="MacBookAir10,1"))
    result = read_status("model_family", "查一下本机通用机型名称")
    assert result.status == "completed" and "MacBook Air" in result.answer


def test_unsupported_brightness_does_not_probe_other_signals():
    """未提供可靠公开接口时，不读颜色、画面、外围设备或系统其它字段推测屏幕亮度。"""
    plan = plan_turn("现在电脑内置屏幕亮度调到几成了")
    assert plan and plan.kind == "system" and plan.scope == ("brightness",)
    result = read_requested(plan.scope, plan.text)
    assert result.status == "no_answer" and "亮度" in result.answer and not result.evidence
    device.c.CDLL.assert_not_called()
    subprocess.Popen.assert_not_called()
    subprocess.run.assert_not_called()
