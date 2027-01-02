"""把一个目标城市、一段当地时间和一项可核算的问题绑定到同一份逐时预报。"""

from datetime import datetime, time, timedelta
import re
from statistics import fmean
from zoneinfo import ZoneInfo

from .phone_weather_detail import _metric, _precise_temperature
from .phone_weather_slots import Slots


_SUN = re.compile(
    r"(?:天气|天)?(?:是|会是|是不是)?(?:全天|一天)?都?阴天?还是(?:有一阵儿?|偶尔|中途|中间)?(?:能|会|可以)?(?:出太阳|放晴|转晴)")
_WATCH = re.compile(
    r"(?:是否适合|适不适合|能不能|适合)(?:看|拍)(日出|日落)(?:云(?:层|量)(?:会|是不是)?(?:很|太)?(?:厚|多|多不多|多少))?吗?"
    r"|云量适合(?:看|拍)(日出|日落)吗|(日出|日落)(?:适不适合|适合|能不能)(?:看|拍)吗?")
_RISK = re.compile(r"(?:会不会|有没有|会|有|是否)(?:有|下|出现)?(冻雨|冻毛毛雨|阵雨|大雨|大雪|阵雪|强阵雨|强阵雪)(?:吗|不|没有)?")
_WHEN = r"(?:几点钟?|哪(?:个时段|段时间)|什么时段|什么时候|啥时候)"
_MAX = r"(?:降水|降雨|下雨)(?:概率|可能性|几率)最[大高]"
_PEAK = re.compile(rf"(?:一天(?:里头?|中)|全天)?(?:{_WHEN}(?:最(?:容易|可能)(?:下雨|降水|降雨)|{_MAX})|{_MAX}是?{_WHEN})")
_TREND = re.compile(r"风(?:力|速)?(?:会不会|会|是不是|是否)?(?:越来越|逐(?:时|渐)(?:变|增)?)(大|小|强|弱|快|慢)吗?")
_FROST = re.compile(
    rf"(?:气温|温度)?{_WHEN}(?:气温|温度)?(?:会|能|开始)?(?:(?:掉到|跌到|降到|降至)(?:零下|零度以下|冰点以下)|(?:跌破|低于)(?:零度|冰点))"
    r"(?:有没有可能一直在零上|还是一直在零上)?吗?")
_DIFF = re.compile(r"(?:平均)?(?:气温|温度|温)?(?:会|能|相)?差(?:几度|多少度?|有?多大)")
_PERIOD_CHANGE = re.compile(r"(?:气温|温度)?(?:会|能)?(?:回暖|降温|变冷|变暖|暖和|冷)(?:一?点)?吗|"
                            r"(?:气温|温度)?(?:会|能)?(?:低|高)几度|平均气温相差几度")
_GUST = re.compile(r"(?:最大|最强)?阵风(?:风速|风力)?(?:最高|最大|最强)?(?:有|是|能有|能到|会有|可达|能达到)?(?:几级|多少级|多大|多强|多少)吗?"
                   r"|(?:会有|有|能有)?(?:几级|多大|多少级)阵风吗?")
_COLD = re.compile(r"(?:户外|体感)?(?:会|会不会|是否)?冻手吗?")
_TEE = re.compile(r"(?:热不热|冷不冷|多热)?(?:能|适合|可不可以|能不能)?穿短袖(?:行[吗么]|[吗么]|可以[吗么]|怎么样|合适[吗么])?")
_RULES = (
    (_SUN, "阴天还是会放晴"), (_PEAK, "几点降水概率最高"), (_FROST, "几点气温降到零下"),
    (_GUST, "阵风几级"), (_COLD, "体感会冻手吗"), (_TEE, "能穿短袖吗"),
    (re.compile("要戴围巾吗"), "要戴围巾吗"), (re.compile("紫外线需要遮阳吗"), "紫外线需要遮阳吗"),
)


def daily_request(field, dates, parts, place):
    """两天同一时段比较平均气温。不拼接不同早晚、多个地点、全年或日界不清的样本。"""
    from . import phone_weather as w

    if (len(parts) == 1 and parts[0] in w._HOURS and len(dates) == 2
            and all(re.fullmatch(w._ONE_DAY, day) for day in dates) and _PERIOD_CHANGE.fullmatch(field)):
        return Slots(place, "和".join(dates), parts[0], "平均气温相差几度", "day_average", window=parts[0])
    return None


def window_request(field, day, parts, place):
    """只接收已有日历可重放的单日问题。太阳事件与早晚约束必须同向，跨夜差值保留次日边界。"""
    from . import phone_weather as w

    if not re.fullmatch(w._ONE_DAY + r"|(?:\d{4}年)?\d{1,2}月\d{1,2}[日号]|\d{1,2}号", day):
        return None
    if len(parts) == 2:
        if _PERIOD_CHANGE.fullmatch(field) and all(part in w._HOURS for part in parts):
            left, right = sorted(parts, key=w.slot_bounds)
            if w.slot_bounds(left)[1] <= w.slot_bounds(right)[0]:
                span = f"{w.slot_bounds(left)[0]}点到{w.slot_bounds(right)[1]}点"
                return Slots(place, day, left + "和" + right, "平均气温相差几度", "window", window=span)
        if not _DIFF.fullmatch(field) or set(parts) not in ({"白天", "18点到次日6点"}, {"白天", "晚上"}):
            return None
        night = "夜里" if "18点到次日6点" in parts else "晚上"
        window = "6点到次日6点" if night == "夜里" else "6点到24点"
        return Slots(place, day, "白天和" + night, "平均气温差几度", "window", window=window)
    slot = parts[0] if parts else ""
    if w._period(day + slot) != ("", day, slot):
        return None
    if slot in {"日出前后", "日落前后"} and re.fullmatch(r"云(?:层|量)(?:会|很|太)?(?:厚|多|多不多|厚不厚)吗?", field):
        topic = f"云量适合看{slot[:2]}吗"
    elif match := _WATCH.fullmatch(field):
        event = match[1] or match[2] or match[3]
        allowed = ("早上", "早晨") if event == "日出" else ("傍晚", "晚上")
        if slot and slot != event + "前后" and slot not in allowed:
            return None
        slot, topic = event + "前后", f"云量适合看{event}吗"
    elif match := _RISK.fullmatch(field):
        topic = "有没有" + match[1]
    elif match := _TREND.fullmatch(field):
        start, end = w.slot_bounds(slot)
        if end - start < 2 or slot in w.SOLAR_SLOTS:
            return None
        topic = "风速会越来越" + ("大" if match[1] in "大强快" else "小") + "吗"
    else:
        topic = next((name for pattern, name in _RULES if pattern.fullmatch(field)), "")
    if not topic or "全天" in field and slot:
        return None
    return Slots(place, day, slot, topic, "window", window=slot or "0点到24点")


def actual_window(slot, label):
    """依照既有日出日落表的模板重验回执时段。不把缺测后的替代时段称为真实日出日落。"""
    from . import phone_weather as w

    if slot not in w.SOLAR_SLOTS:
        return slot if label == slot else ""
    event = slot[:2]
    if label == event + "时间缺测，改报" + w.SOLAR_SLOTS[slot]:
        return w.SOLAR_SLOTS[slot]
    match = re.fullmatch(event + r"约(\d{1,2})点([0-5]\d)分，(\d{1,2}点到\d{1,2}点)", label)
    if not match or int(match[1]) >= 24 or not slot.endswith("前后"):
        return ""
    hour = int(match[1])
    start, end = (int(s) for s in re.findall(r"\d+", match[3]))
    if end != min(24, hour + 2) or start not in {hour, max(0, hour - (match[2] == "00"))}:
        return ""
    return match[3]


def _time(stamp):
    """海外半小时时区按实际采样时刻播报，夏令时回拨时标明重复的钟点。"""
    minutes, repeated = stamp
    hour, minute = divmod(minutes, 60)
    label = ("次日" if hour >= 24 else "") + f"{hour % 24}点" + (f"{minute}分" if minute else "")
    return ("回拨后的" if repeated else "") + label


def _complete(values, lower, upper):
    """允许零值，拒绝缺测、越界、非有限数和布尔值。"""
    return all(type(v) in (int, float) and lower <= v <= upper for v in values)


def _rain_peak(readings):
    """比较逐小时降水概率，指明并列和冬季降雪，不把降水概率等同为下雨概率。"""
    chances = [r.chance for r in readings.values()]
    if not _complete(chances, 0, 100):
        hits = [_time(h) for h, row in readings.items() if "雨" in row.sky]
        return (f"{hits[0]}起有雨的预报，但" if hits else "") + "缺少完整的逐时降水概率，无法比较"
    peak = max(chances)
    if not peak:
        return "逐小时降水概率都为0%"
    ranked = [h for h, row in readings.items() if row.chance == peak]
    marker = "，其中有雪的预报，不能都当作雨" if any("雪" in readings[h].sky for h in ranked) else ""
    if len(ranked) == len(readings):
        return f"所查各小时降水概率都是{peak:g}%" + marker
    name = "、".join(map(_time, ranked[:3])) + (f"等{len(ranked)}个时段" if len(ranked) > 3 else "")
    return f"{name}开始的一小时降水概率最高，为{peak:g}%" + marker


def _wind_trend(readings, increasing):
    """依据完整有序风速判断是否逐时增强或减弱，不能只比较首尾。"""
    wind = [row.wind for row in readings.values()]
    if len(wind) < 2 or not _complete(wind, 0, 500):
        return "缺少连续的逐时风速，无法判断趋势"
    direction = "增大" if increasing else "减小"
    if max(wind) == min(wind):
        return f"风速一直约为每小时{wind[0]:g}公里"
    steps = [(b - a) * (1 if increasing else -1) for a, b in zip(wind, wind[1:])]
    trend = "逐时" + direction if min(steps) > 0 else "不是逐时" + direction
    start, end = _time(next(iter(readings))), _time(next(reversed(readings)))
    return f"风速{trend}，{start}每小时{wind[0]:g}公里，{end}每小时{wind[-1]:g}公里"


def _event(name, readings, provider):
    """只报来源明示的现象，不由降水量推断强度，不把未单列的类别说成不可能。"""
    matches = [h for h, row in readings.items() if name in row.sky]
    if matches:
        first = matches[0]
        return f"{_time(first)}开始的一小时有{readings[first].sky}预报"
    other = next((r.sky for r in readings.values() if re.search("雨|雪|冰雹", r.sky)), "")
    summary = f"预报有{other}，" if other else ""
    if provider == "MET Norway" and name in {"冻雨", "冻毛毛雨", "强阵雨", "强阵雪"}:
        return summary + "这个来源未区分" + name + "，无法据此排除"
    chances = [r.chance for r in readings.values()]
    if _complete(chances, 0, 100):
        summary += f"逐时降水概率最高{max(chances):g}%，"
    return summary + f"逐时预报未单独标出{name}"


def _answer(slots, report, readings):
    """统一采用经过时间边界核对的本地回执，不填补缺失字段，不拼接其他日期、地点或预报源。"""
    from .phone_weather import _temperature, _wind

    topic = slots.topic
    temps = [r.temp for r in readings.values()]
    if topic == "平均气温相差几度":
        from .phone_weather import slot_bounds
        groups = []
        for part in slots.slot.split("和"):
            start, end = slot_bounds(part)
            values = [r.temp for (m, _), r in readings.items() if start * 60 <= m < end * 60]
            if not values or report.period != slots.window:
                return "缺少完整预报，无法比较平均气温"
            groups.append((part, fmean(values)))
        return _mean_change(groups)
    if topic == "平均气温差几度":
        light = [r.temp for (m, _), r in readings.items() if m < 18 * 60]
        if report.period != slots.window or not 0 < len(light) < len(temps):
            return "缺少完整的昼夜预报，无法比较"
        day, night = fmean(light), fmean(temps[len(light):])
        return (f"白天平均{_precise_temperature(day)}，{slots.slot[3:]}平均{_precise_temperature(night)}，"
                f"相差约{abs(day-night):.1f}度")
    if topic == "几点降水概率最高":
        return _rain_peak(readings)
    if topic == "几点气温降到零下":
        at = next((hour for hour, row in readings.items() if row.temp < 0), None)
        if at is None:
            return "逐时气温都在零上" if min(temps) > 0 else "最低为零度，没有低于零度的时刻"
        value = readings[at].temp
        temp = _precise_temperature(value) if round(value, 1) else "略低于零度"
        return f"逐时预报中，最早{_time(at)}在零下，{temp}"
    if topic.startswith("风速会越来越"):
        return _wind_trend(readings, topic.endswith("大吗"))
    if topic == "阵风几级":
        values = [row.extra for row in readings.values()]
        if report.provider != "Open-Meteo" or not _complete(values, 0, 500):
            return "缺少完整的阵风预报，常规风速不能代替阵风"
        return _wind(max(values), current=True, scale=True).replace("风速约", "最大阵风约", 1)
    if topic == "阴天还是会放晴":
        clear = [h for h, r in readings.items() if r.sky in {"晴", "大部晴"}]
        if clear:
            return f"有{len(clear)}个小时预报晴或大部晴，最早在{_time(clear[0])}"
        return "各小时都预报阴天" if all(r.sky == "阴" for r in readings.values()) else "并非全是阴天，但逐时预报没有晴或大部晴"
    if topic == "体感会冻手吗":
        feels = _metric("apparent_temperature", report.samples)
        if feels and min(r.extra for r in readings.values()) <= 0:
            return feels + "，出门可以备双手套"
        return (feels or "气温" + _temperature(min(temps), max(temps)) + "，缺少体感预报") + "，是否冻手还看个人耐寒程度"
    if topic == "能穿短袖吗":
        tip = ("气温偏低，只穿短袖可能会冷" if min(temps) < 10 else
               "穿短袖可以备件外套" if min(temps) < 20 else "单看气温可以考虑短袖")
        return "气温" + _temperature(min(temps), max(temps)) + "，" + tip
    if topic == "要戴围巾吗":
        suggestion = "偏冷，可备条围巾" if min(temps) < 10 else "单看气温，按个人怕冷程度决定是否戴围巾"
        return "气温" + _temperature(min(temps), max(temps)) + "，" + suggestion
    if topic == "紫外线需要遮阳吗":
        uv = _metric("uv_index", report.samples)
        if not uv:
            return report.sky + "，缺少完整的紫外线指数"
        return uv + ("，出门可带遮阳伞" if max(r.extra for r in readings.values()) >= 2.5 else "，可按需要带遮阳伞")
    if topic.startswith("云量适合看"):
        cloud = _metric("cloud_cover", report.samples)
        if not cloud:
            return f"预报{report.sky}，缺少云量，不能判断观赏条件"
        clear = all(row.sky in {"晴", "大部晴"} and row.extra < 50 for row in readings.values())
        outlook = "晴空条件较好" if clear else "可能受遮挡"
        return f"{cloud}，{outlook}。云量指天空覆盖率，不能代表云层厚度"
    if match := _RISK.fullmatch(topic):
        return _event(match[1], readings, report.provider)
    return ""


def _readings(slots, report):
    """按当地时段重建 UTC 小时网格，核对回执时间、时区及缺行。夏令时切换日可能是 23 或 25 小时。"""
    from .phone_weather import _now, slot_bounds

    label = report.period.removesuffix("接下来")
    period = actual_window(slots.window, label)
    if not period or not 1 <= len(report.samples) <= 25 or report.provider not in {"Open-Meteo", "MET Norway"}:
        return ""
    zone = ZoneInfo(report.city.zone)
    midnight = datetime.combine(report.day, time.min, zone)
    start, end = (int((midnight + timedelta(hours=h)).timestamp()) for h in slot_bounds(period))
    ticks = range((start + 3599) // 3600 * 3600, end, 3600)
    if label != report.period:
        now = _now().timestamp()
        if not start < now < end:
            return ""
        ticks = [tick for tick in ticks if tick + 3600 > now]
    if len(ticks) != len(report.samples):
        return ""
    readings = {}
    for tick, (moment, row) in zip(ticks, report.samples):
        local = datetime.fromtimestamp(tick, zone)
        if (moment.tzinfo is None or moment.timestamp() != tick or local.isoformat() != moment.isoformat()
                or not _complete([row.temp], -95, 65) or not row.sky):
            return ""
        minutes = (local.date() - report.day).days * 1440 + local.hour * 60 + local.minute
        readings[(minutes, local.fold)] = row
    return readings


def _mean_change(groups):
    """由两个相同单位的均值给出实际升降，不预设第二段更暖或更冷。"""
    (left, before), (right, after) = groups
    first, last = round(before, 1), round(after, 1)
    delta = last - first
    change = ("升高" if delta > 0 else "降低") + _precise_temperature(abs(delta)) if delta else "持平"
    return f"{left}平均{_precise_temperature(first)}，{right}平均{_precise_temperature(last)}，{change}"


def daily_answer(slots, reports):
    """两天完整、同一地点及同源的逐时数据才能作差，部分预报不可替代全天段。"""
    means = []
    for report in reports:
        if report.period != slots.window or not (rows := _readings(slots, report)):
            return ""
        means.append((f"{report.day.month}月{report.day.day}日", fmean(r.temp for r in rows.values())))
    return f"{reports[0].city.name}两天{slots.slot}，{_mean_change(means)}。"


def window_answer(slots, report):
    """从已按当地时刻验证的小时序列生成当前问题的口述。"""
    from .phone_weather import _label

    if not (readings := _readings(slots, report)):
        return ""
    detail = _answer(slots, report, readings)
    return _label(report) + "，" + detail + "。" if detail else ""
