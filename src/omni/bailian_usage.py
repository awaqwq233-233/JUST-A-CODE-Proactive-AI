"""百炼实时语音按已收到的用量回执估计目录价。仅处理计数，不持有对话或密钥。"""

from .bailian_config import MODEL

# 2026-12-18，https://help.aliyun.com/zh/model-studio/qwen3-8-omni-flash-realtime
# 单位为十亿分之一元/Token，按输入非音频、输入音频、输出文字、输出音频排列。
_RATES = {
    "cn-beijing": (1500, 6000, 4500, 12000),
    "ap-southeast-1": (1677, 6781, 5104, 13636),
}


def _valid(value):
    """拒绝布尔值、负数和异常大计数，防止不可信事件污染估算。"""
    return type(value) is int and 0 <= value < 2**63


def _audio_count(details, total):
    """仅在有可靠拆分时识别音频数，图片、视频与输入文字同价。"""
    if total == 0:
        return 0
    if not isinstance(details, dict):
        return None
    audio = details.get("audio_tokens")
    other = [details[k] for k in ("text_tokens", "image_tokens", "video_tokens") if k in details]
    if not all(_valid(n) for n in other):
        return None
    if audio is None and sum(other) == total:
        return 0
    if _valid(audio) and audio + sum(other) <= total:
        return audio
    return None


def usage_counts(usage):
    """逐响应拆分后再聚合，取消响应也计入。缺少分项时保留可定价的总量。"""
    if not isinstance(usage, dict):
        return {"usage_missing": 1}
    result = {key: usage[key] for key in ("input_tokens", "output_tokens", "total_tokens")
              if _valid(usage.get(key))}
    if ("input_tokens" not in result or "output_tokens" not in result
            or ("total_tokens" in result and result["input_tokens"] + result["output_tokens"] != result["total_tokens"])):
        result["usage_missing"] = 1
        return result
    result["usage_priced"] = 1
    for side, other in (("input", "input_non_audio_tokens"), ("output", "output_text_tokens")):
        total = result[side + "_tokens"]
        audio = _audio_count(usage.get(side + "_tokens_details"), total)
        if audio is None:
            result[side + "_unsplit_tokens"] = total
        else:
            result[side + "_audio_tokens"] = audio
            result[other] = total - audio
    return result


def price_bounds(stats, host):
    """按当前区域估算已收到且可定价的模型费用，分项缺失时同时给出两端。"""
    if MODEL != "qwen3.8-omni-flash-realtime" or not stats.get("usage_priced"):
        return {}
    rates = next((r for region, r in _RATES.items() if host.endswith(f".{region}.maas.aliyuncs.com")), None)
    if rates is None:
        return {}
    counts = ("input_non_audio_tokens", "input_audio_tokens", "output_text_tokens", "output_audio_tokens")
    known = sum(rate * stats.get(key, 0) for rate, key in zip(rates, counts))
    incoming = stats.get("input_unsplit_tokens", 0)
    outgoing = stats.get("output_unsplit_tokens", 0)
    return {
        "omni_cny_min": (known + incoming * rates[0] + outgoing * rates[2]) / 10**9,
        "omni_cny_max": (known + incoming * rates[1] + outgoing * rates[3]) / 10**9,
    }


def cost_note(stats):
    """给终端和工作台日志同一条估算提示，明确缺失回执和实际账单的区别。"""
    missing = stats.get("usage_missing", 0)
    pending = max(0, stats.get("responses_created", 0) - stats.get("usage_priced", 0) - missing)
    if "omni_cny_min" not in stats:
        return "缺少可定价回执，模型费未知" if missing or pending else ""
    low, high = stats["omni_cny_min"], stats["omni_cny_max"]
    amount = f"{low:.6f}" if low == high else f"{low:.6f}–{high:.6f}"
    note = f"已收回执的 Omni 模型费估算 {amount} 元，未扣免费额度或折扣"
    if missing or pending:
        note += f"，另有 {missing + pending} 个响应未计价"
    return note
