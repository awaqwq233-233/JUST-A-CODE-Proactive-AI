"""直连客户端和独立 Harness 共用的精确模型标识与预算，无第三方依赖。"""
import os
import re

MODEL = "qwen/qwen4-35b-a3b"
SMALL_MODEL = "qwen3.5-9b"
LOCAL_MODELS = (MODEL, SMALL_MODEL)
BAILIAN_35B = "qwen4-35b-a3b"
BAILIAN_MAX = "qwen4-max"
CLOUD_MODELS = (BAILIAN_35B, BAILIAN_MAX)
BRAIN_LABELS = {MODEL: "本地 35B", BAILIAN_35B: "云端 35B", BAILIAN_MAX: "云端 Max", SMALL_MODEL: "本地 9B"}
CONTEXT_LIMIT = 15000
REASONING_EFFORTS = {"off": "none", "low": "low", "high": "high", "xhigh": "xhigh"}


def local_endpoint(url):
    """客户端和工作台只接受同一种回环地址，杜绝凭据、特殊路径、控制字符或无效端口。"""
    address = isinstance(url, str) and re.fullmatch(
        r"http://(?:127\.0\.0\.1|localhost|\[::1\])(?::([0-9]{1,5}))?/?", url, re.ASCII | re.I)
    return bool(address and 1 <= int(address.group(1) or "80") <= 65535)


def reasoning_effort(model=MODEL):
    """9B 的任务模式只用实测支持的 off。其余模型继续使用工作站设置。"""
    if model == SMALL_MODEL:
        return "off"
    effort = os.environ.get("JAC_BRAIN_REASONING_EFFORT", "high")
    if effort not in REASONING_EFFORTS:
        raise ValueError("JAC_BRAIN_REASONING_EFFORT 可选 off、low、high、xhigh")
    return effort


def supports_brain(capabilities, effort):
    """核对 LM Studio 声明的视觉、工具调用和所选原生思考档位。"""
    return (capabilities.get("vision") is True
            and capabilities.get("trained_for_tool_use") is True
            and effort in capabilities.get("reasoning", {}).get("allowed_options", []))


def harness_output_limit(context_length):
    """小上下文沿用原输出预算，完整窗口为思考和工具参数预留更多生成空间。"""
    return 768 if context_length <= 8192 else 2048
