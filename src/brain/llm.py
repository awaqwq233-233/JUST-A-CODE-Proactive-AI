"""桌面直连验证与受限工具提议，复用现有本机 LM Studio 客户端。"""

from dataclasses import dataclass, field
import json
import time

from src.tools.validation import validate_arguments
from .lm_studio import MODEL, BrainError, LMStudioClient, check_cancelled


@dataclass
class ThinkResult:
    """保留给工具执行器的参数对象和回传模型所需的原调用 ID、JSON 字符串。"""

    content: str = ""
    tool_calls: list = field(default_factory=list)
    raw_tool_calls: list = field(default_factory=list)
    has_tools: bool = False


def parse_tool_calls(message):
    """核对一轮本机工具提议。解析参数供执行前校验，不生成缺失的 ID 或参数。"""
    if not isinstance(message, dict):
        raise BrainError("大脑消息结构异常")
    calls = message.get("tool_calls")
    if calls is None:
        return [], []
    if not isinstance(calls, list):
        raise BrainError("tool_calls 必须是列表")
    parsed, clean, ids = [], [], set()
    for call in calls:
        if not isinstance(call, dict) or call.get("type") != "function":
            raise BrainError("工具调用结构异常")
        call_id = call.get("id")
        if not isinstance(call_id, str) or not call_id.strip() or call_id in ids:
            raise BrainError("工具调用 ID 缺失、无效或重复")
        ids.add(call_id)
        fn = call.get("function")
        if not isinstance(fn, dict) or not isinstance(fn.get("name"), str) or not fn["name"].strip():
            raise BrainError("工具调用缺少名称")
        raw = fn.get("arguments")
        if not isinstance(raw, str):
            raise BrainError("工具参数须为 JSON 字符串")
        try:
            arguments = json.loads(raw)
        except (ValueError, RecursionError) as exc:
            raise BrainError("工具参数不是完整 JSON，拒绝执行") from exc
        if not isinstance(arguments, dict):
            raise BrainError("工具参数须为 JSON 对象")
        parsed.append({"name": fn["name"], "arguments": arguments})
        clean.append({"id": call_id, "type": "function",
                      "function": {"name": fn["name"], "arguments": raw}})
    return parsed, clean


class LocalBrain:
    """仅接入调用者指定的已加载本机模型，启动失败直接交给任务层处理。"""

    def __init__(self, backend="lm_studio", lm_studio_model=None, lm_studio_url="http://127.0.0.1:12345"):
        """桌面验证脚本显式选择本机入口，已加载实例和能力由统一客户端核对。"""
        if backend != "lm_studio":
            raise ValueError("本机工具任务仅支持 LM Studio")
        self.lm_client = LMStudioClient(lm_studio_url, MODEL if lm_studio_model is None else lm_studio_model)
        self.lm_client.require_loaded_model()

    def think_with_tools(self, messages, tools, temperature=0.7, max_tokens=1024, should_stop=None):
        """只返回模型的提议与回答，工具权限和实际派发由对应任务执行器核验。"""
        check_cancelled(should_stop)
        reply = self.lm_client.complete(messages, temperature, max_tokens, tools, should_stop)
        parsed, raw = parse_tool_calls({"tool_calls": reply.tool_calls})
        return ThinkResult(content=reply.content, tool_calls=parsed, raw_tool_calls=raw, has_tools=bool(parsed))

    def run_agentic(self, prompt, tools, tool_executor,
                    system_prompt="You are J.A.C., a helpful AI assistant.",
                    temperature=0.2, max_tokens=1024, max_iterations=4,
                    should_stop=None, timeout=120):
        """有限工具循环；逐次执行前取消/校验，直接交付最终回答而不重复生成。"""
        if not 1 <= max_iterations <= 8 or not 0 < timeout <= 300:
            raise ValueError("工具循环次数须为 1–8，总时限须为 0–300 秒")
        allowed = {tool["function"]["name"]: tool["function"]["parameters"] for tool in tools}
        deadline = time.monotonic() + timeout

        def stopped():
            """向请求层传递用户取消和整个任务的总时限。"""
            check_cancelled(should_stop)
            return time.monotonic() >= deadline

        messages = [{"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt}]
        for _ in range(max_iterations):
            check_cancelled(stopped)
            result = self.think_with_tools(messages, tools, temperature, max_tokens, should_stop=stopped)
            check_cancelled(stopped)
            if not result.tool_calls:
                if not result.content.strip():
                    raise BrainError("任务未返回最终回答")
                yield result.content
                return
            # 整批校验通过后才执行第一项，避免后续畸形请求导致部分执行。
            for tc in result.tool_calls:
                if tc["name"] not in allowed:
                    raise BrainError("模型请求了本任务未授权的工具")
                try:
                    validate_arguments(allowed[tc["name"]], tc["arguments"])
                except ValueError as exc:
                    raise BrainError(str(exc)) from exc
            messages.append({"role": "assistant", "content": result.content or "",
                             "tool_calls": result.raw_tool_calls})
            for tc, raw in zip(result.tool_calls, result.raw_tool_calls):
                check_cancelled(stopped)
                tool_output = tool_executor(tc["name"], tc["arguments"])
                check_cancelled(stopped)
                messages.append({"role": "tool", "tool_call_id": raw["id"],
                                 "name": tc["name"], "content": str(tool_output)})
        raise BrainError("工具循环达到次数上限，未生成最终回答")
