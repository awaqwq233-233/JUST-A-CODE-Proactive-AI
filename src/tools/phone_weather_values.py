"""把经过约束的天气运算应用于原预报服务的数值回执，不拼接远端自然语言。"""

from operator import ge, gt, le, lt

from .phone_weather_detail import _morning_evening, _precise_temperature


_COMPARE = {"至少": ge, "超过": gt, "低于": lt, "至多": le}
_PREDICATE = {"至少": ("达不到", "能达到"), "超过": ("不会超过", "会超过"),
              "低于": ("不会低于", "会低于"), "至多": ("会高于", "不会高于")}


def _sky(slots, reports):
    """按日表明示的白天天气或白天过半整点判断，不能把少数晴朗时刻说成整日晴天。"""
    from .phone_weather import _label, _period_label

    sky = slots.topic.removeprefix("哪几天是")
    labels = {"晴", "大部晴"} if sky == "晴" else {sky}
    hits, unknown = [], []
    for report in reports:
        day = f"{report.day.month}月{report.day.day}日"
        if report.night:
            match = report.sky in labels
        else:
            samples = [r.sky for t, r in report.samples if slots.slot or 6 <= t.hour < 18]
            if (not samples or not slots.slot and len(samples) != 12
                    or slots.slot and report.period.endswith("接下来")):
                unknown.append(day)
                continue
            match = sum(value in labels for value in samples) * 2 > len(samples)
        if match:
            hits.append(day)
    span = _period_label(reports, "") if len(reports) > 1 else _label(reports[0]).removesuffix(reports[0].period)
    period = slots.slot or "白天"
    condition = "晴或大部晴" if sky == "晴" else sky
    criterion = "预报为" if reports[0].night else "过半时段为"
    missing = "，" + "、".join(unknown) + "分时数据不全" if unknown else ""
    if len(hits) == len(reports):
        return f"{span}，每天{period}{criterion}{condition}。"
    dates = "有" + "、".join(hits) if hits else "没有可确认的日期"
    return f"{span}，{period}{criterion}{condition}的{dates}{missing}。"


def _temperatures(slots, report):
    """按指标独立比较，严格大于和达到区别处理。零下问法不能替真实气温改变符号。"""
    target = "最高温" if "最高温" in slots.topic else "最低温" if "最低温" in slots.topic else ""
    if not target and report.period == "当前预估":
        target = "气温"
    if not target:
        return "最低" + _precise_temperature(report.low) + "，最高" + _precise_temperature(report.high)
    value = report.high if target == "最高温" else report.low
    result = target + _precise_temperature(value)
    if slots.calculation == "limit":
        reached = _COMPARE[slots.comparison](value, slots.value)
        result += "，" + _PREDICATE[slots.comparison][reached] + _precise_temperature(slots.value)
    elif slots.calculation == "below" and value >= 0:
        result += "，没有到零下"
    return result


def _wind(report, unit):
    """现有服务已经统一为公里每小时。缺失值不按无风处理，也不拿阵风代替瞬时风速。"""
    if report.wind is None:
        return "这段没有完整的风速数据"
    current = report.period == "当前预估"
    prefix = "风速约" if current else "逐时风速最高约"
    if unit == "米每秒":
        return f"{prefix}每秒{report.wind / 3.6:.1f}米"
    return f"{prefix}每小时{report.wind:g}公里"


def measured_answer(slots, reports):
    """同一回执的时段、指标、单位和问法对齐。不为新运算额外联网。"""
    from .phone_weather import _label

    if slots.calculation == "sky":
        return _sky(slots, reports)
    parts = []
    for report in reports:
        if slots.calculation == "wind":
            detail = _wind(report, slots.comparison)
        elif slots.calculation == "chance":
            detail = "没有完整的概率预报" if report.chance is None else f"最高降水概率{report.chance}%"
        else:
            detail = _temperatures(slots, report)
            if slots.calculation == "spread":
                if "早晚" in slots.topic:
                    detail += "，" + _morning_evening(report)
                else:
                    detail += f"，温差约{report.high-report.low:g}度"
        parts.append(_label(report) + detail)
    return "。".join(parts) + "。"
