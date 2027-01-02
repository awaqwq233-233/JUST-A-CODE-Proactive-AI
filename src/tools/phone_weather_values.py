"""把经过约束的天气运算应用于原预报服务的数值回执，不拼接远端自然语言。"""

from operator import ge, gt, le, lt
import re

from .phone_weather_detail import _metric, _morning_evening, _precise_temperature, extra_field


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


def _compare(slots, readings):
    """只比较指定的两个时刻，或者各自时段逐时降水概率的最大值。缺测不按零计算。"""
    from .phone_weather import slot_bounds

    names = slots.slot.split("和")
    chance, wind = "概率" in slots.topic, "风速" in slots.topic
    values, spoken = [], []
    for name in names:
        hours = range(*slot_bounds(name))
        rows = [readings[h] for h in hours if h in readings]
        if (len(rows) != len(hours) or chance and any(r.chance is None for r in rows)
                or wind and any(type(r.wind) not in {int, float} or not 0 <= r.wind <= 500 for r in rows)):
            spoken.append(name + "预报不完整")
            continue
        value = round(max(r.chance for r in rows) if chance else rows[0].wind if wind else rows[0].temp, 1)
        values.append(value)
        spoken.append(name + (f"{value:g}%" if chance else f"每小时{value:g}公里" if wind else _precise_temperature(value)))
    result = ("逐小时最高降水概率，" if chance else "预报风速，" if wind else "预报气温，") + "，".join(spoken)
    if len(values) != 2 or not slots.topic.endswith(("高", "低")):
        return result
    a, b = values
    if a == b:
        return result + "，两者相同"
    index = int(b > a if slots.topic.endswith("高") else b < a)
    if wind:
        return result + "，" + names[index] + ("风小一些" if slots.topic.endswith("低") else "风大一些")
    gap = f"{abs(b - a):g}个百分点" if chance else _precise_temperature(abs(b - a))
    return result + "，" + names[index] + slots.topic[-1] + gap


def _sample_clock(hour):
    """只格式化核验后的当地整点或半点。跨午夜样本必须带上次日。"""
    return ("次日" if hour >= 24 else "") + f"{int(hour) % 24}点" + ("半" if hour % 1 else "")


def _curve(readings):
    """按时间顺序覆盖首尾两点。较长区间概括方向和极值，不用无序温差猜测升降。"""
    values = [round(r.temp, 1) for r in readings.values()]
    hours = list(readings)
    if len(values) <= 6:
        return "预报气温，" + "，".join(_sample_clock(h) + _precise_temperature(v) for h, v in zip(hours, values))
    up = any(a < b for a, b in zip(values, values[1:]))
    down = any(a > b for a, b in zip(values, values[1:]))
    trend = "有升有降" if up and down else "逐步升高" if up else "逐步降低" if down else "保持不变"
    return (f"{_sample_clock(hours[0])}预报气温{_precise_temperature(values[0])}"
            f"，到{_sample_clock(hours[-1])}是{_precise_temperature(values[-1])}"
            f"，期间{trend}，最低{_precise_temperature(min(values))}，最高{_precise_temperature(max(values))}")


def _difference(slots, reports):
    """逐日极值分别比较。答复说明实际高低方向，不把某一项达标推成整天都达标。"""
    from .phone_weather import _label

    day, other = reports[::-1] if slots.topic.startswith("后者") else reports
    lower = "低" in slots.topic
    results, passed = [], []
    for name, left, right in (("最高温", day.high, other.high), ("最低温", day.low, other.low)):
        delta = round(round(left, 1) - round(right, 1), 1)
        value = ("高" if delta > 0 else "低") + _precise_temperature(abs(delta)) if delta else "持平"
        results.append(name + value)
        if _COMPARE[slots.comparison](-delta if lower else delta, slots.value):
            passed.append(name)
    state = "两项都达到" if len(passed) == 2 else "只有" + passed[0] + "达到" if passed else "两项都没达到"
    target = ("降幅" if lower else "升幅") + slots.comparison + _precise_temperature(slots.value)
    return f"{_label(day)}比{other.day.month}月{other.day.day}日，{'，'.join(results)}，{state}{target}的条件。"


def _combined(topic, report):
    """两项数据只读同一份预报。概率来自逐小时最大值，不能从降水量猜概率。"""
    from .phone_weather import _temperature, _wind

    basic, detail = topic.removesuffix("各如何").split("和")
    if basic == "天气":
        head = report.sky
    elif basic == "风向":
        head = _metric(extra_field(topic), report.samples) or "缺少完整的风向预报"
    elif basic == "气温":
        head = basic + _temperature(report.low, report.high)
    else:
        head = basic + _precise_temperature(report.high if basic == "最高温" else report.low)
    if detail == "风速":
        tail = _wind(report.wind, report.period == "当前预估")
    elif detail == "降水概率":
        tail = f"逐时最高降水概率{report.chance}%" if report.chance is not None else "缺少完整的降水概率"
    elif detail == "湿度":
        tail = _metric(extra_field(topic), report.samples) or "缺少完整的相对湿度预报"
    else:
        tail = _metric(extra_field(topic), report.samples) or "缺少完整的体感温度预报"
    return head + "，" + tail


def _weather_changes(report):
    """只读预报变化的整点。变化过多时保留起末和中间降水提示，避免逐小时长播。"""
    from .phone_weather import _at

    changes = []
    for moment, row in report.samples:
        if not changes or changes[-1][1] != row.sky:
            changes.append((moment, row.sky))
    first, start = report.samples[0]
    last, end = report.samples[-1]
    tail = ("一直是" if len(changes) == 1 else "") + end.sky
    middle = [_at(report, t) + "转" + sky for t, sky in changes[1:] if t != last]
    if len(middle) > 3:
        # 优先保留几种不同的降水或雾，不把相邻或不同时刻的雨、雪拼成雨夹雪。
        kinds = {}
        for t, sky in changes[1:]:
            if any(k in sky for k in "雨雪雾雷雹") and t != last:
                kinds.setdefault(sky, _at(report, t) + sky)
        middle = ["期间多次变化", *list(kinds.values())[:3]]
    return "，".join([_at(report, first) + start.sky + _precise_temperature(start.temp), *middle,
                     "到" + _at(report, last) + tail + _precise_temperature(end.temp)])


def _day_rain(slots, report, readings):
    """区分当日降水范围与其中指定时段的天气码。概率、雪和累计降水不能替代雨的时间。"""
    from .phone_weather import slot_bounds

    period = "接下来" if report.period.endswith("接下来") else "全天"
    data = [period + f"预计累计降水{report.water:g}毫米"] if report.water is not None else [period + "缺少累计降水量"]
    if report.chance is not None:
        data.append(f"逐时最高降水概率{report.chance}%")
    start, end = slot_bounds(slots.slot)
    subset = [h for h in readings if start <= h < end]
    if not subset:
        data.append(slots.slot + "没有可用预报")
    else:
        label = slots.slot + ("剩余时段" if subset[0] > start else "")
        at = next((h for h in subset if "雨" in readings[h].sky), None)
        data.append(label + (f"最早{at}点有雨" if at is not None else "预报没标出雨"))
    return "，".join(data)


def _hour_list(hours):
    """把相邻的逐时样本合并，区分最后一个样本和连续时段的结束边界。"""
    spans = []
    for hour in hours:
        if spans and spans[-1][1] + 1 == hour:
            spans[-1][1] = hour
        else:
            spans.append([hour, hour])
    return "、".join(_sample_clock(a) if a == b else _sample_clock(a) + "至" + _sample_clock(b) for a, b in spans)


def _rain_amount(readings, *, liquid):
    """总降水与雨量分开。只有每小时两类液态水分量齐全且未超过降水总量，才报雨量。"""
    def unit(amount):
        """正的小数不念成零毫米。"""
        return ("不足0.1" if 0 < amount < .1 else f"{round(amount, 1):g}") + "毫米"

    rows = readings.values()
    if any(type(r.water) not in (int, float) or not 0 <= r.water <= 600 for r in rows):
        return "缺少完整的逐时降水量"
    total = "预计累计降水" + unit(sum(r.water for r in rows))
    if not liquid:
        return total
    if any(type(r.extra) not in (int, float) or not 0 <= r.extra <= r.water for r in rows):
        return total + "，没有完整的雨量分项，不能将总量都算作雨"
    amount = "预计累计雨量" + unit(sum(r.extra for r in rows))
    if any("雪" in r.sky for r in rows):
        amount += "，另有雪的预报"
    return amount


def _weather_choice(topic, readings):
    """区分有无、概率和出行参考。分时雨雪不能拼成雨夹雪，也不能把降水概率当成下雪概率。"""
    rows = readings.values()
    if any(not r.sky for r in rows):
        return "这段逐时天气现象不完整"
    chances = [r.chance for r in rows]
    missing = any(type(v) not in (int, float) or not 0 <= v <= 100 for v in chances)
    probability = "降水概率不完整" if missing else f"逐时最高降水概率{max(chances):g}%"
    if topic == "降雪概率多少":
        snow = next((h for h, r in readings.items() if "雪" in r.sky), None)
        seen = "没有标出雪" if snow is None else _hour_list([snow]) + "前后有雪的预报"
        return seen + "，" + probability + "，没有单独的降雪概率"
    water_missing = any(type(r.water) not in (int, float) or not 0 <= r.water <= 600 for r in rows)
    if topic == "降水是雨还是雪":
        events = {}
        for hour, row in readings.items():
            for label in ("雨夹雪", "雪", "雨", "冰雹"):
                if label in row.sky:
                    events.setdefault(label, hour)
                    break
        if events:
            return "逐时预报" + "，".join(f"{_hour_list([h])}有{sky}" for sky, h in events.items())
        if water_missing or any(r.water for r in rows):
            return "没有标出雨雪类型，" + probability
        return "当前逐时预报未见雨雪，" + probability
    warning = next((h for h, r in readings.items() if r.wet()), None)
    laundry = topic == "收衣防雨吗"
    if warning is not None:
        advice = "建议先把衣物收好" if laundry else "户外活动建议避开这段或备好雨具"
        return f"{_hour_list([warning])}前后有降水可能，{probability}，{advice}"
    if water_missing or missing:
        return "天气预报没有标出雨雪，部分降水数据缺失，" + ("可先收好衣物" if laundry else "外出可备雨具")
    return f"逐时预报未见明显降水，{probability}，" + ("单看降水不急着收衣" if laundry else "单看降水，户外活动淋雨可能较低")


def _sunlight(topic, readings):
    """水平面逐小时短波辐照度只作日照参考，晴夜、缺测或高云量不能独自证明太阳出现。"""
    rows = readings.values()
    if any(type(r.extra) not in (int, float) or not 0 <= r.extra <= 2000 for r in rows):
        skies = tuple(dict.fromkeys(r.sky for r in rows if r.sky))
        sky = ("预报有" + "、".join(skies[:2]) + ("等天气" if len(skies) > 2 else "") + "，") if skies else ""
        return sky + "缺少完整的太阳辐照度预报"
    peak = max(r.extra for r in rows)
    if not peak:
        return "这段预报的地面太阳辐照度为零"
    first = next((h for h, r in readings.items() if r.extra > 0 and r.sky in {"晴", "大部晴"}), None)
    sky = ("未见晴或大部晴的日照时段" if first is None else _hour_list([first]) + "前后有望见到太阳")
    if topic == "能见到太阳吗":
        return sky
    return sky + f"，水平面逐时平均太阳辐照度最高约{peak:g}瓦每平方米"


def _aggregate(slots, readings, partial):
    """只对本次经核对的整点聚合。缺列和截至目前的部分时段都不能充当整段肯定答案。"""
    topic = slots.topic
    tick = "时刻" if next(iter(readings)) % 1 else "整点"
    if slots.comparison:
        if len(readings) != 1:
            return ""
        row = next(iter(readings.values()))
        value = row.extra
        if type(value) not in (int, float) or not -140 <= value <= 100:
            # 备用来源可能只有气温和风速。保留可用信息，但不把气温代进体感的判断式。
            available = "预报气温" + _precise_temperature(row.temp)
            if row.wind is not None:
                available += f"，风速约每小时{round(row.wind)}公里"
            return available + "，缺少该时刻的体感温度，无法判断是否符合要求"
        reached = _COMPARE[slots.comparison](value, slots.value)
        predicate = _PREDICATE[slots.comparison][reached]
        if slots.when == "现在":
            predicate = predicate.replace("会", "").replace("能达到", "达到")
        return f"体感温度{_precise_temperature(value)}，{predicate}{_precise_temperature(slots.value)}"
    if topic in {"降水量多少毫米", "降雨量多少毫米"}:
        return _rain_amount(readings, liquid=topic == "降雨量多少毫米")
    if topic in {"降雪概率多少", "降水是雨还是雪", "收衣防雨吗", "出门容易淋雨吗"}:
        return _weather_choice(topic, readings)
    if topic in {"太阳辐照强度如何", "能见到太阳吗"}:
        return _sunlight(topic, readings)
    if topic in {"气温起伏大不大", "气温走势如何"}:
        values = [row.temp for row in readings.values()]
        if len(values) < 2:
            return f"只有一个{tick}，预报气温" + _precise_temperature(values[0]) + "，还不能比较变化"
        span = _precise_temperature(max(values) - min(values))
        if topic == "气温走势如何":
            return _curve(readings) + "，温差" + span
        return (f"最低{_precise_temperature(min(values))}，最高{_precise_temperature(max(values))}，温差{span}")
    if hit := re.fullmatch(r"几点气温(至少|至多|超过|低于)(零下)?(\d{1,2})度", topic):
        threshold = int(hit[3]) * (-1 if hit[2] else 1)
        test = _COMPARE[hit[1]]
        first = next((h for h, r in readings.items() if test(r.temp, threshold)), None)
        target = hit[1] + _precise_temperature(threshold)
        if first is None:
            bound = min if hit[1] in {"低于", "至多"} else max
            name = "最低" if bound is min else "最高"
            return f"没有气温{target}的{tick}，{name}{_precise_temperature(bound(r.temp for r in readings.values()))}"
        return f"首个气温{target}的预报{tick}是{_hour_list([first])}，约{_precise_temperature(readings[first].temp)}"
    if topic.startswith("几点气温"):
        temps = {h: round(r.temp, 1) for h, r in readings.items()}
        peak = (max if topic.endswith("最高") else min)(temps.values())
        hits = _hour_list(h for h, value in temps.items() if value == peak)
        return f"逐时预报气温{topic[-2:]}为{_precise_temperature(peak)}，对应{tick}是{hits}"
    sky = next((s for s in ("有雨", "有雪", "有雾", "晴天", "阴天") if s in topic), "")
    if not sky or any(not r.sky for r in readings.values()):
        return ""
    if sky == "晴天":
        hits = [h for h, r in readings.items() if r.sky in {"晴", "大部晴"}]
        sky = "晴或大部晴"
    else:
        marker = sky.removeprefix("有").removesuffix("天")
        hits = [h for h, r in readings.items() if marker in r.sky]
    if not hits:
        return "逐时预报未见" + sky.removeprefix("有")
    if len(hits) == len(readings):
        return ("剩余时段" if partial else "") + f"各{tick}预报都" + ("" if sky.startswith("有") else "是") + sky
    prefix = "并非每个小时，" if topic.startswith("每个小时") else ""
    return prefix + sky + f"对应的{tick}是" + _hour_list(hits)


def _half_hour_reply(slots, report, hours):
    """只用 UTC 整点对应当地半点的原始预报，不插值。相邻小时仅可标为参考，不混入跨日累计。"""
    from .phone_weather import _label

    if (slots.calculation != "aggregate" and slots.topic != "逐时气温怎么变") or slots.comparison:
        return ""
    if any(t.minute != 30 or getattr(t.tzinfo, "key", None) != report.city.zone
           or t.timestamp() % 3600 for t, _ in report.samples):
        return ""
    reads = {h + .5: row for h, (_, row) in zip(hours, report.samples)}
    partial = report.period.endswith("接下来")
    # 参照 https://open-meteo.com/en/docs 。气温取瞬时值，雨、雪、辐照等按整小时累计或平均。
    instant = "气温" in slots.topic or "有雾" in slots.topic
    nearby = not instant and len(reads) == 1
    if not nearby and (not instant or slots.slot and slots.window != slots.slot):
        # 区间量的最后一行跨过末尾半小时，闭区间温度查询还会多取一个越界样本。
        reads.popitem()
    base = _label(report).removesuffix(report.period)
    if not reads:
        return base + slots.slot + "，预报按当地半点划分，这个时段没有完整的一小时可供统计。"
    start, end = min(reads), max(reads) if instant else max(reads) + 1
    period = _sample_clock(start) + ("到" + _sample_clock(end) if end > start else "")
    if slots.topic == "逐时气温怎么变":
        detail = _curve(reads) + ("，只有一次读数，不能比较变化" if len(reads) == 1 else "")
    else:
        detail = _aggregate(slots, reads, partial)
    if nearby:
        period = f"没有单独的整点分项，仅参考邻近的{period}"
    elif not instant:
        period += "，首尾各半小时未计入"
    return f"{base}{period}，{detail}。" if detail else ""


def _sampled(slots, report):
    """在正式服务已验证单位的逐时行上再检查时刻、范围和列完整性。不能用泛天气覆盖缺失指标。"""
    from .phone_weather import _label, _temperature, _wind as wind, slot_bounds

    now = slots.when == "现在"
    rows = report.samples
    if (not slots.slot and slots.topic == "有没有雨夹雪" and report.provider == "中国天气网"
            and report.night and not rows):
        parts = [name for name, sky in (("白天", report.sky), ("夜间", report.night)) if sky == "雨夹雪"]
        return _label(report) + ("、".join(parts) + "有雨夹雪预报。" if parts else "的昼夜预报没有直接标出雨夹雪。")
    if not rows or len(rows) > 24:
        return ""
    hours = [(t.date() - report.day).days * 24 + t.hour for t, _ in rows]
    if now:
        if report.period != "当前预估" or len(rows) != 1 or not 0 <= hours[0] < 24:
            return ""
    else:
        start, end = slot_bounds(slots.window)
        if report.period == slots.window + "接下来":
            start = max(start, hours[0])
        elif report.period != slots.window:
            return ""
        if (hours != list(range(start, end))
                or any(t.second or t.microsecond for t, _ in rows)):
            return ""
        if any(t.minute for t, _ in rows):
            return _half_hour_reply(slots, report, hours)
    base = _label(report)
    readings = {hour: row for hour, (_, row) in zip(hours, rows)}
    if slots.calculation == "aggregate":
        if slots.slot and slots.window != slots.slot:
            if report.period != slots.window:
                return base + "，缺少完整的起止时刻预报。"
            base = base.removesuffix(report.period) + slots.slot
        detail = _aggregate(slots, readings, report.period.endswith("接下来"))
        return base + "，" + detail + "。" if detail else ""
    if slots.topic.endswith("各如何"):
        return base + "，" + _combined(slots.topic, report) + "。"
    if slots.topic == "天气怎么变":
        return base.removesuffix(report.period) + "，" + _weather_changes(report) + "。"
    if slots.topic == "晴和阴各几小时":
        clear = sum(row.sky in {"晴", "大部晴"} for _, row in rows)
        overcast = sum(row.sky == "阴" for _, row in rows)
        comparison = "两者一样多" if clear == overcast else "晴天较多" if clear > overcast else "阴天较多"
        return f"{base}，按逐时预报，晴或大部晴{clear}小时，阴{overcast}小时，{comparison}。"
    if slots.topic == "有没有雨以及全天降水预报":
        return base.removesuffix(report.period) + "，" + _day_rain(slots, report, readings) + "。"
    if "和" in slots.slot:
        return base.removesuffix(report.period) + "，" + _compare(slots, readings) + "。"
    if slots.topic == "逐时气温怎么变":
        if report.period != slots.window:
            return base + "，缺少完整的起止时刻预报。"
        return base.removesuffix(report.period) + "，" + _curve(readings) + "。"
    if slots.topic == "有没有雨夹雪":
        at = next((t.hour for t, row in rows if "雨夹雪" in row.sky), None)
        if at is not None:
            return f"{base}，{at}点有雨夹雪预报。"
        kinds = [name for name in ("雨", "雪") if any(name in r.sky for _, r in rows)]
        known = "逐时预报有" + "、".join(kinds) if kinds else "预报气温" + _temperature(report.low, report.high)
        if report.provider == "MET Norway":
            return base + "，" + known + "，没有直接标出雨夹雪。"
        return base + "，" + known + "，这个来源没有单列雨夹雪，不能据此判断有无。"
    detail = _metric(extra_field(slots.topic), rows)
    if slots.topic == "风向和风力几级":
        return base + "，" + (detail or "缺少完整的风向预报") + "，" + wind(report.wind, now, scale=True) + "。"
    return base + "，气温" + _temperature(report.low, report.high) + "，" + (detail or "缺少完整的体感温度预报") + "。"


def measured_answer(slots, reports):
    """同一回执的时段、指标、单位和问法对齐。不为新运算额外联网。"""
    from .phone_weather import _label

    if slots.calculation == "sky":
        return _sky(slots, reports)
    if slots.calculation == "window":
        from .phone_weather_windows import window_answer
        return window_answer(slots, reports[0])
    if slots.calculation == "day_average":
        from .phone_weather_windows import daily_answer
        return daily_answer(slots, reports)
    if slots.calculation in {"samples", "aggregate"}:
        return _sampled(slots, reports[0])
    if slots.calculation == "difference":
        return _difference(slots, reports)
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
