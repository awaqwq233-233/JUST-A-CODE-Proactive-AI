"""气象要素的受限词表与逐时复核。每次只请求问到的附加列，缺失的指标不从气温猜算。"""

from collections import Counter
from datetime import timedelta
import re


_HIGH = r"(?:白天|日间)(?:的)?最高(?:气温|温度|温)?(?:有|是|能到)?(?:几度|多少度?)"
_LOW = r"(?:晚上|夜里|夜间)(?:的)?最低(?:气温|温度|温)?(?:有|是|能到)?(?:几度|多少度?)"
FREEZING = r"(?:(?:降到|降至|跌到|跌至|到)(?:零下|零度以下|0度以下|冰点以下)|(?:低于|跌破)(?:零度|0度|冰点))"
RAIN_END = re.compile(r"(?:这场?雨|雨|降雨|下雨)(?:(?:什么时候|几点|啥时候)(?:能|会|才会|才)?(?:停|停止|结束|停下来)|还(?:要|会|得)?下多久)")
RAIN_RANK = re.compile(
    r"(?:哪一?天|哪个城市|哪边|哪里)(?:的)?(?:降水|降雨|雨)(?:量|概率|几率)?"
    r"(?:更|最|比较|相对|会)?(?:少|多|低|高|小|大)(?:一?点|一些|些)?"
)
TEMP_RANK = re.compile(
    r"哪一?天的?(?:(?:最高|最低)(?:气温|温度|温)(?:更高|更低|最高|最低)?|(?:气温|温度)最[高低])(?:啊|呀|呢|吗)?$"
)
DETAIL_TOPIC = (
    rf"(?:{_HIGH}(?:,|和|跟|及)?{_LOW}|{_LOW}(?:,|和|跟|及)?{_HIGH})|"
    rf"(?:气温|温度)?(?:是否会|会不会|会|能|可能会)?{FREEZING}|"
    r"早晚气温差几度|(?:昼夜|早晚|日夜|气温)?温差(?:是|有|大概|约)?(?:多少度?|几度|多大|大不大|怎么样)?|"
    r"(?:有没有|会不会有|会有|有|是否有|是否会有)(?:雾|霜冻)|(?:会不会起|会起|起(?:不起)?)雾|"
    r"(?:体感温度|体感|云量|云层覆盖率|(?:空气|相对)?湿度|紫外线(?:指数|强度)?|风向|能见度)"
    r"(?:大概|预计)?(?:会有|会是|有|是|为|能到)?(?:多少度?|几度|高不高|好不好|大不大|强不强|多强|多大|多高|"
    r"(?:会)?(?:很|特别|比较)?[好高低差强]吗|怎么样|怎样|如何|什么|什么方向|哪个方向|多少(?:米|公里|千米))?|"
    r"(?:会|正在|(?<!现)在)?(?:刮|吹)(?:的|的是)?(?:什么|哪种|什么方向的|哪个方向的)风|"
    r"风(?:是|会)?从哪(?:里|儿)(?:吹|刮)(?:来)?的?|(?:云|云层|云彩)(?:多不多|多吗|有多少)|"
    r"(?:哪一?天|哪几天)(?:预报)?(?:有|下|降|会有|会下|可能下)(?:雨|雪|雷雨|雷阵雨)|"
    r"(?:有没有|会不会(?:有|下|出现)?|会有|有|会下|可能有|是否有|是否会有)(?:雷阵雨|雷雨|雷暴)|"
    rf"{RAIN_END.pattern}|{RAIN_RANK.pattern}"
)

# Open-Meteo 字段、单位和有效区间。MET 同口径字段单独建表，不用晴空紫外线替代实际预报。
FIELDS = {
    "apparent_temperature": ("°C", -140, 100),
    "wind_direction_10m": ("°", 0, 360),
    "wind_gusts_10m": ("km/h", 0, 500),  # https://open-meteo.com/en/docs 逐时十米阵风，前一小时最大值。
    "shortwave_radiation": ("W/m²", 0, 2000),
    "cloud_cover": ("%", 0, 100),
    "relative_humidity_2m": ("%", 0, 100),
    "uv_index": ("", 0, 50),
    "visibility": ("m", 0, 200000),  # https://open-meteo.com/en/docs 逐小时瞬时能见度，以米为单位。
}
MET_FIELDS = {
    "wind_direction_10m": ("wind_from_direction", "degrees"),
    "cloud_cover": ("cloud_area_fraction", "%"),
    "relative_humidity_2m": ("relative_humidity", "%"),
}


def extra_field(topic):
    """只由已完整匹配的天气问题选择一个固定指标，普通天气仍用原字段集。"""
    if topic == "降雨量多少毫米":
        return "liquid_rain"
    if topic in {"太阳辐照强度如何", "能见到太阳吗"}:
        return "shortwave_radiation"
    if "阵风" in topic:
        return "wind_gusts_10m"
    if "体感" in topic:
        return "apparent_temperature"
    if "紫外线" in topic:
        return "uv_index"
    if "湿度" in topic:
        return "relative_humidity_2m"
    if "能见度" in topic:
        return "visibility"
    if re.search(r"云量|云层|云彩|云多|云有", topic):
        return "cloud_cover"
    if re.search(r"风向|(?:刮|吹).*风|风.*从哪", topic) and re.search(r"风向|什么|哪", topic):
        return "wind_direction_10m"
    return ""


def extra_value(field, row, units, index=None, *, met=False):
    """逐项检查供应方、单位、时间列与取值。保留缺测，不把空值、越界或布尔量当成零。"""
    if not field or met and field not in MET_FIELDS:
        return None
    if field == "liquid_rain":
        return _rainfall(row, units, index)
    unit, low, high = FIELDS[field]
    key, unit = MET_FIELDS[field] if met else (field, unit)
    value = row.get(key)
    if units.get(key) != unit:
        return None
    if index is not None:
        if not isinstance(value, list) or len(value) != len(row["time"]):
            return None
        if field in {"wind_gusts_10m", "shortwave_radiation"}:
            index += 1
        if not 0 <= index < len(value):
            return None
        value = value[index]
    return value if type(value) in (int, float) and low <= value <= high else None


def _rainfall(row, units, index):
    """Open-Meteo 的 rain 和 showers 均为前一小时毫米量，不能把包含降雪的 precipitation 全算作雨。"""
    # https://open-meteo.com/en/docs#hourly-variable-definition
    if index is None or not 0 <= index + 1 < len(row["time"]):
        return None
    values = []
    for name in ("rain", "showers", "precipitation"):
        series = row.get(name)
        if units.get(name) != "mm" or not isinstance(series, list) or len(series) != len(row["time"]):
            return None
        value = series[index + 1]
        if type(value) not in (int, float) or not 0 <= value <= 600:
            return None
        values.append(value)
    rain, showers, total = values
    amount = round(rain + showers, 8)
    return amount if amount <= total else None


def _uv_level(value):
    """沿用气象部门整数等级 https://www.canada.ca/en/environment-climate-change/services/weather-health/uv-index-sun-safety.html"""
    rounded = int(value + .5)
    return next(label for limit, label in ((3, "低"), (6, "中等"), (8, "高"), (11, "很高"), (51, "极高"))
                if rounded < limit)


def _metric(field, samples, *, destination=False):
    """体感与气温分开；百分数取范围，紫外线取峰值，风向按来向划分八个方位。"""
    from .phone_weather import _temperature

    values = [row.extra for _, row in samples]
    if not values or None in values:
        return ""
    low, high = min(values), max(values)
    if field == "apparent_temperature":
        return "体感温度" + _temperature(low, high)
    if field == "visibility":
        scale, unit = (1000, "公里") if low >= 1000 else (1, "米")
        a, b = (round(v / scale, 1) for v in (low, high))
        values = f"{a:g}" if a == b else f"{a:g}到{b:g}"
        return f"能见度约{values}{unit}"
    if field == "uv_index":
        peak = "最高" if len(values) > 1 else ""
        return f"紫外线指数{peak}约{round(high, 1):g}，等级{_uv_level(high)}"
    if field == "wind_direction_10m":
        directions = [int((row.extra + 22.5) // 45) % 8 for _, row in samples if row.wind != 0]
        if not directions:
            return "预报风速为零，风向不明显"
        direction, count = Counter(directions).most_common(1)[0]
        if count * 2 <= len(directions):
            return "预报风向多变"
        # 预报报的是风的来向。说“往哪边吹”时也报出对面的去向，不把东风说成吹向东。
        compass = ("北", "东北", "东", "东南", "南", "西南", "西", "西北")
        label = ("主要刮" if len(directions) > 1 else "刮") + compass[direction] + "风"
        return label + ("，往" + compass[(direction + 4) % 8] + "吹" if destination else "")
    amount = f"{round(low)}%" if round(low) == round(high) else f"{round(low)}%到{round(high)}%"
    return ("云量约" if field == "cloud_cover" else "相对湿度约") + amount


def _rain_end(report):
    """只以逐时降雨现象判断暂歇，不能把降水概率当作实况或把无后续预报当作停雨。"""
    from .phone_weather import _at

    samples = report.samples
    if not samples or report.period == "当前预估":
        return "只有当前天气概况，未提供停雨时间"
    rainy = ["雨" in row.sky or bool(row.water and "雪" not in row.sky) for _, row in samples]
    if not rainy[0]:
        if any(rainy):
            return "起始时段没有明显降雨，预计" + _at(report, samples[rainy.index(True)][0]) + "前后有雨"
        return "这段逐时预报没有明显降雨"
    if all(rainy):
        end = _at(report, samples[-1][0] + timedelta(hours=1))
        return f"预报到{end}前仍有降雨"
    first = rainy.index(False)
    stop = _at(report, samples[first][0])
    more = "，之后仍有雨" if any(rainy[first:]) else ""
    return f"按逐时预报，{stop}前后雨可能停{more}"


def _day_night(report, topic):
    """分别对当地白天和晚上取极值。中国天气网只采用原表明确给出的白天最高、夜间最低。"""
    from .phone_weather import _degrees

    if report.night:
        high, low = report.high, report.low
    else:
        daytime = [row.temp for t, row in report.samples if 6 <= t.hour < 18]
        evening = [row.temp for t, row in report.samples if t.hour >= 18]
        high = max(daytime) if len(daytime) == 12 else None
        low = min(evening) if len(evening) == 6 else None
    day = "白天最高温缺测" if high is None else f"白天最高{_degrees(high)}度"
    night = "晚上最低温缺测" if low is None else f"晚上最低{_degrees(low)}度"
    return "，".join((day, night) if topic.index("最高") < topic.index("最低") else (night, day))


def _phenomenon(reports, topic):
    """在完整逐时天气码和日表昼夜字段中找降雨、雪或雷雨，不能仅看当天占比最高的现象。"""
    from .phone_weather import _at, _label, _period_label

    needle = next(x for x in ("雾", "雷", "雪", "雨") if x in topic)
    name = "雷雨" if needle == "雷" else needle
    hits = [r for r in reports if needle in r.sky + r.night or any(needle in row.sky for _, row in r.samples)]
    if len(reports) == 1:
        when = next((_at(reports[0], t) for t, row in reports[0].samples if needle in row.sky), "")
        first = f"，最早在{when}前后" if when and reports[0].period != "当前预估" else ""
        return _label(reports[0]) + ("预报有" if hits else "预报没有") + name + first
    places = {r.city for r in reports}
    if len(places) > 1:
        return "。".join(_label(r) + ("预报有" if r in hits else "预报没有") + name for r in reports)
    first = reports[0]
    dates = "、".join(f"{r.day.month}月{r.day.day}日" for r in hits)
    if dates:
        return f"{first.city.name}预计{dates}有{name}"
    return _period_label(reports, first.period.removesuffix("接下来")) + f"预报没有{name}"


def _rain_comparison(reports, topic):
    """降水量按毫米累计，概率比较逐时峰值。两者不互相代替，也不比较不等长的剩余时段。"""
    from .phone_weather import _label, _period_label

    chance = bool(re.search("概率|几率", topic))
    label, unit = ("最高降水概率", "%") if chance else ("预计降水量", "毫米")
    amounts = [r.chance if chance else r.water for r in reports]
    same_city = all(r.city == reports[0].city for r in reports)
    if None in amounts or not chance and len({len(r.samples) for r in reports}) > 1:
        return "，".join(_label(r) + (r.sky if n is None else f"{label}{n:g}{unit}")
                        for r, n in zip(reports, amounts)) + "，缺少同口径数据。"
    if len(reports) == 1:
        return f"{_label(reports[0])}{label}{amounts[0]:g}{unit}，只有一个时段可比较。"
    low = bool(re.search("少|低|小", topic))
    best = (min if low else max)(amounts)
    span = (_period_label(reports, reports[0].period) if same_city
            else "和".join(r.city.name for r in reports) + _label(reports[0]).removeprefix(reports[0].city.name))
    if len(set(amounts)) == 1:
        return f"{span}，{label}相同，都是{best:g}{unit}。"
    winners = "、".join((f"{r.day.day}日" if same_city else r.city.name)
                       for r, value in zip(reports, amounts) if value == best)
    level = ("低" if low else "高") if chance else ("少" if low else "多")
    values = "和".join(f"{a:g}{unit}" for a in amounts) if len(reports) == 2 else ""
    comparison = f"{label}分别为{values}，" if values else ""
    return f"{span}，{comparison}{winners}{label}最{level}，约{best:g}{unit}。"


def _temperature_difference(reports, slot):
    """单日读出高低差，相邻两日再比较最高和最低温的变化，避免混淆两种温差。"""
    from .phone_weather import _change, _label, _period_label

    spreads = [round(r.high - r.low, 1) for r in reports]
    if len(reports) > 3:
        return f"{_period_label(reports, slot)}，每天温差约{min(spreads):g}到{max(spreads):g}度。"
    lines = [f"{_label(r)}温差约{spread:g}度" for r, spread in zip(reports, spreads)]
    if len(reports) == 2 and reports[0].city == reports[1].city:
        a, b = reports
        lines.append(f"后一天最高温{_change(a.high, b.high)}，最低温{_change(a.low, b.low)}")
    return "，".join(lines) + "。"


def _precise_temperature(value):
    """保留一位有意义的小数，避免零下不足一度被念成零度。"""
    rounded = round(value, 1)
    return ("零下" if rounded < 0 else "") + f"{abs(rounded):g}度"


def _temperature_rank(reports, topic, slot):
    """比较同城多天相同时段的高温或低温，保留并列和缺测，不用平均温度代替峰值。"""
    from .phone_weather import _label, _period_label

    label = re.search(r"最高|最低", topic)[0] + "温"
    low_metric = label == "最低温"
    choose_low = re.findall(r"[更最]([高低])", topic)[-1] == "低"
    values = [round(r.low if low_metric else r.high, 1) for r in reports]
    if len(reports) == 1 or any("接下来" in r.period for r in reports):
        parts = [_label(r) + label + _precise_temperature(v) for r, v in zip(reports, values)]
        return "，".join(parts) + "，没有完整的同段数据作比较。"
    span = _period_label(reports, slot)
    best = (min if choose_low else max)(values)
    if len(set(values)) == 1:
        return f"{span}，{label}相同，都是{_precise_temperature(best)}。"
    names = "、".join(f"{r.day.month}月{r.day.day}日" for r, v in zip(reports, values) if v == best)
    direction = "最低" if choose_low else "最高"
    if len(values) == 2:
        pair = "和".join(_precise_temperature(v) for v in values)
        gap = abs(values[1] - values[0])
        return f"{span}，{label}分别为{pair}，{names}更{direction[-1]}，相差{gap:g}度。"
    metric = "气温" if choose_low == low_metric else label
    return f"{span}，{names}{metric}{direction}，约{_precise_temperature(best)}。"


def _morning_evening(report):
    """早晚分别使用 6、7、8 时与 18、19、20 时的平均值，不把凌晨低温或正午高温算进去。"""
    from .phone_weather import _temperature

    groups = [[row.temp for t, row in report.samples if start <= t.hour < start + 3] for start in (6, 18)]
    if any(len(group) != 3 for group in groups):
        return "气温" + _temperature(report.low, report.high) + "，缺少完整的早晚分时数据"
    early, late = (round(sum(group) / 3, 1) for group in groups)
    return (f"早上6到8点均温{_precise_temperature(early)}，晚上6到8点均温{_precise_temperature(late)}，"
            f"相差约{abs(early - late):g}度")


def detail_answer(request, reports):
    """独立要素的口播由对应小时序列生成，普通天气留给标准日预报。"""
    from .phone_weather import _label, _period_label, _temperature, _wind

    topic = request.topic
    if RAIN_RANK.search(topic):
        return _rain_comparison(reports, topic)
    if TEMP_RANK.fullmatch(topic):
        return _temperature_rank(reports, topic, request.slot)
    if topic.startswith("早晚"):
        lines = []
        for report in reports:
            line = _label(report) + _morning_evening(report)
            if "早晚温差" in topic and not report.period:
                line += f"，全天温差约{abs(report.high - report.low):g}度"
            lines.append(line)
        return "。".join(lines) + "。"
    if "温差" in topic:
        return _temperature_difference(reports, request.slot)
    if "霜冻" in topic:
        # 近地气温、冻雨和冻结雾都不是霜冻证据。不能由天气码或零下数值推导预警。
        parts = []
        spans = [(_period_label(reports, request.slot), min(r.low for r in reports))] if len(reports) > 3 else [
            (_label(r), r.low) for r in reports
        ]
        for label, low in spans:
            field = "气温" if label.endswith("当前预估") else "最低气温"
            value = ("零下" if low < 0 else "") + f"{abs(low):g}度"
            parts.append(label + field + value)
        return "，".join(parts) + "。这份预报没有提供霜冻信息。"
    if "雾" in topic or "雷" in topic or re.search(r"哪(?:一|几)?天.*[雨雪]$", topic.rstrip("吗呢啊呀吧")):
        return _phenomenon(reports, topic) + "。"
    field = extra_field(topic)
    parts = []
    for report in reports:
        if field:
            detail = _metric(field, report.samples, destination=True)
            if not detail:
                label = {"apparent_temperature": "体感温度", "uv_index": "紫外线指数", "visibility": "能见度",
                         "relative_humidity_2m": "湿度", "wind_direction_10m": "风向", "cloud_cover": "云量"}[field]
                detail = f"{report.sky}，气温{_temperature(report.low, report.high)}，缺少完整的{label}预报"
            if field == "wind_direction_10m" and report.wind is not None:
                detail += "，" + _wind(report.wind, report.period == "当前预估")
        elif re.search(FREEZING, topic):
            sign = "零下" if report.low < 0 else ""
            detail = ("预计会降到零下" if sign else "预计不会低于零度") + f"，最低{sign}{abs(report.low):g}度"
        elif "白天" in topic or "日间" in topic:
            detail = _day_night(report, topic)
        elif RAIN_END.search(topic):
            detail = _rain_end(report)
        else:
            return ""
        parts.append(_label(report) + "，" + detail)
    return "。".join(parts) + "。"
