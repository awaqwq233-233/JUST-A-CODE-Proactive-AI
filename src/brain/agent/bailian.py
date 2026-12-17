"""百炼 Qwen 任务通道。密钥只由父进程用于固定业务空间的 HTTPS 请求。"""
from contextlib import closing
from http.client import HTTPSConnection, HTTPException
import json
import secrets
import threading
import time

from ..lm_studio import BrainError
from ..model_config import CLOUD_MODELS, CONTEXT_LIMIT, REASONING_EFFORTS, harness_output_limit, reasoning_effort
from .runner import ToolHandler, ToolServer


def task_messages(messages, system, prompt):
    """每阶段只授权一次任务输入。排除 SDK 另行插入的用户消息，包括本机工作目录快照。"""
    initial = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
    if not isinstance(messages, list) or messages[:2] != initial:
        raise BrainError("百炼请求与本次任务输入不符")
    for message in messages[2:]:
        role = message.get("role")
        if role == "user":
            continue
        if role not in {"assistant", "tool"}:
            raise BrainError("百炼任务包含未授权的消息角色")
        initial.append(message)
    return initial


def completion(settings, model, request, boundary):
    """只转发受限文本回合，不继承请求头、目标地址或额外参数，不跟随重定向。"""
    settings.validate()
    if (model not in CLOUD_MODELS or request.get("model") != model or request.get("stream") is not True
            or request.get("max_tokens") != harness_output_limit(CONTEXT_LIMIT)):
        raise BrainError("百炼大脑请求与模型或输出预算不符")
    messages = request["messages"]
    for message in messages:
        content = message.get("content")
        if content is not None and not isinstance(content, str) and not (
                isinstance(content, list) and all(part.get("type") == "text" for part in content)):
            raise BrainError("百炼大脑仅接受文字任务")
    body = {key: request[key] for key in ("model", "messages", "tools", "max_tokens", "stream")}
    body["reasoning_effort"] = REASONING_EFFORTS[reasoning_effort()]
    body["stream_options"] = {"include_usage": True}
    boundary.check()
    timeout = min(90, max(1, boundary.deadline - time.monotonic()))
    with closing(HTTPSConnection(settings.api_host, timeout=timeout)) as connection:
        connection.connect()
        boundary.check()
        connection.request("POST", "/compatible-mode/v1/chat/completions",
                           body=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                           headers={"Authorization": "Bearer " + settings.api_key, "Content-Type": "application/json"})
        with connection.getresponse() as response:
            if response.status != 200:
                hint = {401: "请核对百炼密钥", 403: "请核对业务空间和模型调用权限",
                        429: "请核对额度或稍后再试"}.get(response.status, "请核对配置和服务状态")
                raise BrainError(f"百炼大脑请求失败（HTTP {response.status}），{hint}")
            # 插件本身要求完整回合才允许工具执行。额外限制原始 SSE 大小及结束标志。
            data = bytearray()
            while chunk := response.read1(65536):
                boundary.check()
                data.extend(chunk)
                if len(data) > 4 * 1024 * 1024:
                    raise BrainError("百炼大脑响应超出预算")
            if not data.rstrip().endswith(b"data: [DONE]"):
                raise BrainError("百炼大脑响应未完整结束")
            return data


class BailianHandler(ToolHandler):
    """为固定 SDK 增加单一模型入口，原工具路由继续使用独立的授权。"""

    def do_POST(self):
        """校验一次任务的随机凭据和回合数，服务错误仅返回固定提示。"""
        if self.path != "/v1/chat/completions":
            return super().do_POST()
        server = self.server
        if not secrets.compare_digest(self.headers.get("Authorization", ""), "Bearer " + server.model_token):
            self.send_error(403)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 262144 or self.headers.get("Transfer-Encoding"):
                raise BrainError("百炼大脑请求大小无效")
            with server.model_lock:
                if server.remaining <= 0:
                    raise BrainError("百炼大脑超出本次回合预算")
                server.remaining -= 1
                request = json.loads(self.rfile.read(size))
                request["messages"] = task_messages(request["messages"], server.system, server.prompt)
                data = completion(server.settings, server.model, request, server.boundary)
        except (OSError, HTTPException, ValueError, TypeError, AttributeError, KeyError, BrainError) as error:
            server.boundary.failure = str(error) if isinstance(error, BrainError) else "百炼大脑连接或协议异常"
            self.send_error(502)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass


class BailianServer(ToolServer):
    """仅为已授权的本次任务在本机分配端口和两个互不通用的令牌。"""

    def __init__(self, boundary, settings, model, steps, *, system, prompt):
        """API Key 不进入 SDK 的环境、命令行、配置、会话或工具参数。"""
        settings.validate()
        self.system, self.prompt = system, prompt
        self.settings, self.model, self.remaining = settings, model, steps
        self.model_token, self.model_lock = secrets.token_urlsafe(32), threading.Lock()
        super().__init__(boundary, handler=BailianHandler)
