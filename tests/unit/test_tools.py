"""工具注册、权限和本机模型协议。请求只发送到进程内的 httpx 模拟传输。"""

from functools import partial
import json
import subprocess

import httpx
import pytest

from src.brain.llm import LocalBrain, parse_tool_calls
from src.brain.lm_studio import MODEL, BrainError, LMStudioClient
from src.brain.task_runner import BrainTaskRunner
from src.tools import execute_tool, get_tool_names, get_tool_schemas


def test_get_tool_schemas_format():
    """基础工具只保留五类明确动作，名称和传给模型的定义保持一致。"""
    schemas = get_tool_schemas()
    assert len(schemas) == len(get_tool_names()) == 5
    names = set()
    for s in schemas:
        assert s["type"] == "function"
        fn = s["function"]
        assert fn["name"] and fn["description"]
        assert "properties" in fn["parameters"]
        names.add(fn["name"])
    assert names == set(get_tool_names()) == {"open_url", "open_app", "search_files", "get_system_info", "search_web"}


def test_run_command_not_registered_or_executable(monkeypatch):
    """正式工具包必须在解析命令之前拒绝旧工具，连曾经允许的只读指令也不启动进程。"""
    def unexpected_process(*args, **kwargs):
        """若执行路径回退到创建子进程，立即中止测试。"""
        pytest.fail("禁止通过基础工具启动命令进程")

    monkeypatch.setattr(subprocess, "Popen", unexpected_process)
    assert "run_command" not in get_tool_names()
    assert all(item["function"]["name"] != "run_command" for item in get_tool_schemas())
    for arguments in ({"command": "date"}, {"command": "echo old_tool"}, {}, None):
        assert "未知工具 run_command" in execute_tool("run_command", arguments)


def test_search_files_finds_and_blocks_scope(tmp_path, monkeypatch):
    """隔离用户目录后，验证搜索命中及越权拦截，不写真实主目录。"""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    report = tmp_path / "fc_report_2026.pdf"
    report.write_text("x", encoding="utf-8")
    result = execute_tool("search_files", {"query": "report", "path": str(tmp_path), "max_results": 5})
    assert "fc_report_2026.pdf" in result
    outside = str(tmp_path.parent / "outside_scope")
    blocked = execute_tool("search_files", {"query": "x", "path": outside})
    assert "安全限制" in blocked


def test_get_system_info_time():
    """time 类型查询必须返回当前时间文本。"""
    out = execute_tool("get_system_info", {"info_type": "time"})
    assert "当前时间" in out


def test_execute_unknown_tool():
    """调用不存在的工具应返回友好错误，而非抛异常。"""
    out = execute_tool("nonexistent_tool", {})
    assert "未知工具" in out


def test_parse_tool_calls_lm_studio_format():
    """LM Studio 返回的 tool_calls（arguments 为 JSON 字符串、带 id）应正确解析。"""
    msg = {
        "tool_calls": [
            {"id": "abc123", "type": "function",
             "function": {"name": "open_url", "arguments": '{"url":"https://www.baidu.com"}'}}
        ]
    }
    parsed, clean = parse_tool_calls(msg)
    assert parsed[0]["name"] == "open_url"
    assert parsed[0]["arguments"] == {"url": "https://www.baidu.com"}
    # clean 需保留原样 arguments 字符串与 id，供下一轮回传
    assert clean[0]["id"] == "abc123"
    assert clean[0]["function"]["arguments"] == '{"url":"https://www.baidu.com"}'


def _time_call():
    """返回保留 JSON 空格的本机请求，供下一轮逐字验证。"""
    return {"id": "time_1", "type": "function",
            "function": {"name": "get_system_info", "arguments": '{ "info_type": "time" }'}}


@pytest.mark.parametrize("error", ["missing_id", "blank_id", "repeated_id", "arguments", "object", "type", "name"])
def test_no_synthetic_tool_calls(error):
    """不能为不完整或无法配对的调用擅自补齐 ID、参数、类型或名称。"""
    call = _time_call()
    if error == "missing_id":
        del call["id"]
    elif error == "blank_id":
        call["id"] = " "
    elif error == "arguments":
        del call["function"]["arguments"]
    elif error == "object":
        call["function"]["arguments"] = {"info_type": "time"}
    elif error == "type":
        call["type"] = "other"
    elif error == "name":
        call["function"]["name"] = ""
    with pytest.raises(BrainError):
        parse_tool_calls({"tool_calls": [call, call] if error == "repeated_id" else [call]})


def _local_client(monkeypatch, respond):
    """只替换 HTTP 传输，保留本机地址、精确实例、能力、请求编码和回复验证。"""
    paths = []

    def handle(request):
        """首次核对已加载实例，后续请求仅允许聊天补全。"""
        assert request.url.host == "127.0.0.1" and request.url.port == 12345
        paths.append(request.url.path)
        if request.method == "GET":
            assert request.url.path == "/api/v1/models"
            return httpx.Response(200, json={"models": [{
                "key": MODEL, "loaded_instances": [{"id": MODEL}],
                "capabilities": {"vision": True, "trained_for_tool_use": True,
                                 "reasoning": {"allowed_options": ["high"]}},
            }]})
        assert request.method == "POST" and request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        assert body["model"] == MODEL and body["reasoning_effort"] == "high"
        return respond(body)

    monkeypatch.setenv("JAC_BRAIN_REASONING_EFFORT", "high")
    monkeypatch.setattr("src.brain.llm.LMStudioClient", partial(LMStudioClient, transport=httpx.MockTransport(handle)))
    brain = LocalBrain(backend="lm_studio", lm_studio_model=MODEL)
    assert paths == ["/api/v1/models"]
    return brain


def test_agentic_real_tool_roundtrip(tmp_path, monkeypatch):
    """真实工具执行一次，原 ID 与 JSON 回传模型，最后一次仅交付回答和实际证据。"""
    requests = []

    def respond(body):
        """第一轮请求一个只读时间工具，第二轮用工具返回作答。"""
        requests.append(body)
        assert body["tool_choice"] == "auto" and body["stream"] is False
        assert [t["function"]["name"] for t in body["tools"]] == ["get_system_info"]
        assert body["tools"][0]["function"]["parameters"]["properties"]["info_type"]["enum"] == ["time"]
        if len(requests) == 1:
            message = {"content": "", "tool_calls": [_time_call()], "reasoning_content": "不能传递的推理正文"}
            return httpx.Response(200, json={"choices": [{"message": message, "finish_reason": "tool_calls"}]})
        proposal, evidence = body["messages"][-2:]
        assert proposal == {"role": "assistant", "content": "", "tool_calls": [_time_call()]}
        assert evidence["role"] == "tool" and evidence["tool_call_id"] == "time_1"
        assert evidence["name"] == "get_system_info" and "当前时间" in evidence["content"]
        return httpx.Response(200, json={"choices": [{"message": {"content": evidence["content"]},
                                                      "finish_reason": "stop"}], "usage": {"completion_tokens": 7}})

    brain = _local_client(monkeypatch, respond)
    result = BrainTaskRunner(brain, tmp_path).run("查询本机时间", info_types=["time"])
    assert len(requests) == 2 and len(result.trace) == 1
    assert result.answer == result.trace[0]["output"] and brain.lm_client.last_usage == {"completion_tokens": 7}
    report = result.path.read_text(encoding="utf-8")
    assert result.answer in report and "不能传递的推理正文" not in report


def test_local_service_error_is_not_a_success(tmp_path, monkeypatch):
    """本机服务失败必须传给任务层，不能伪造回复或发布空报告。"""
    brain = _local_client(monkeypatch, lambda body: httpx.Response(503))
    with pytest.raises(BrainError, match="请求失败"):
        BrainTaskRunner(brain, tmp_path).run("查询本机时间", info_types=["time"])
    assert not list(tmp_path.iterdir())
