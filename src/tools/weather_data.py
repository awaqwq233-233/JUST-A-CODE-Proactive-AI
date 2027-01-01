"""手机预报的有界只读接口。只传选定城市的公开坐标，不发语音、原句或设备位置。

Open-Meteo 免费接口仅用于个人非商业查询，https://open-meteo.com/en/terms 。
MET Norway 的请求标识和缓存遵循 https://api.met.no/doc/TermsOfService 。
两者按 CC BY 4.0 提供数据，公开归因链接随语音任务详情返回。
中国天气网文字预报只收到固定的省级页面地址，不传城市名、原话和坐标。
"""

import asyncio
from collections import Counter, OrderedDict
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import re
from threading import Lock
from typing import NamedTuple
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

import httpx

from .phone_weather import City, SOLAR_SLOTS, _OUTDOOR, _for_trip, slot_bounds
from .phone_weather_detail import FIELDS, MET_FIELDS, RAIN_END, RAIN_RANK, extra_field, extra_value
from .web_search import SearchCancelled, SearchError, WebSearchClient, check_search_cancelled


_OPEN = "https://api.open-meteo.com/v1/"
_MET = "https://api.met.no/weatherapi/locationforecast/2.0/compact"
_CACHE = OrderedDict()
_LOCK = Lock()
_LIMIT = 128 * 1024
_DAILY_DELAY = .65
# 两个接口的描述都映射到本地封闭词表，不将供应方字符串或错误消息念给用户。
_SKY = {
    0: "晴", 1: "大部晴", 2: "多云", 3: "阴", 45: "有雾", 48: "有雾",
    # https://open-meteo.com/en/docs 冻毛毛雨与冻雨分开，不能用一种现象回答另一种。
    51: "毛毛雨", 53: "毛毛雨", 55: "毛毛雨", 56: "冻毛毛雨", 57: "冻毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "冻雨", 67: "冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒", 80: "阵雨", 81: "阵雨",
    82: "强阵雨", 85: "阵雪", 86: "强阵雪", 95: "雷雨", 96: "雷雨伴冰雹", 99: "雷雨伴冰雹",
}
_MET_SKY = {"clearsky": "晴", "fair": "大部晴", "partlycloudy": "多云", "cloudy": "阴", "fog": "有雾"}


@dataclass(frozen=True)
class _Payload:
    """仅在进程内按公开坐标缓存；保留原取数和缓存验证时间。"""

    body: dict
    fetched: datetime
    expires: datetime
    modified: str


@dataclass(frozen=True)
class _Window:
    """满足选时偏好的连续两小时；风速是十米高度瞬时风速的逐时最大值。"""

    start: datetime
    end: datetime
    low: float
    high: float
    wind: float | None
    chance: int | None

    def rank(self):
        """依次优先有低降水概率、风较小、时间较近的候选。"""
        return (self.chance if self.chance is not None else 101,
                self.wind if self.wind is not None else 501, self.start)


class _Hour(NamedTuple):
    """逐小时同一口径；未知降水概率或风速始终保留缺测。"""

    temp: float
    sky: str
    water: float | None
    chance: float | None
    wind: float | None
    extra: float | None = None

    def wet(self):
        """将有降水和概率较高的时段一并列入带伞提示，不能当作一定会下雨。"""
        return bool(self.water or (self.chance or 0) >= 40 or re.search("雨|雪|冰雹", self.sky))


@dataclass(frozen=True)
class _Report:
    """某个城市、某个当地日期和时段的预报，含精确来源。"""

    city: City
    day: date
    period: str
    sky: str
    low: float
    high: float
    water: float | None
    chance: int | None
    url: str
    provider: str
    fetched: datetime
    wind: float | None = None
    wet_at: datetime | None = None
    window: _Window | None = None
    night: str = ""
    issued: datetime | None = None
    samples: tuple[tuple[datetime, _Hour], ...] = ()


def _url(city, model, extended, field="", *, solar=False):
    """限定两家公开服务和预报字段，使用 UTC 秒避免境外夏令时改变日期边界。"""
    if model == "met":
        return _MET + "?" + urlencode({"lat": city.lat, "lon": city.lon})
    fields = "temperature_2m,weather_code,precipitation,wind_speed_10m"
    current = "temperature_2m,weather_code,wind_speed_10m"
    daily = {}
    if model == "forecast":
        if solar:
            # https://open-meteo.com/en/docs 日表按指定时区分日，时间戳仍是 UTC 秒。
            daily = {"daily": "sunrise,sunset", "timezone": city.zone}
        fields += ",precipitation_probability"
        if field == "liquid_rain":
            fields += ",rain,showers"
        elif field == "shortwave_radiation":
            fields += ",shortwave_radiation"
        elif field in FIELDS:
            fields += "," + field
            current += "," + field
    return _OPEN + model + "?" + urlencode({
        "latitude": city.lat, "longitude": city.lon, "timeformat": "unixtime",
        "past_days": 2, "forecast_days": 16 if extended else 9,
        "current": current, "hourly": fields, **daily,
    })


async def _download(url, now, previous, should_stop):
    """复用已核验公网 IP 与 TLS SNI。拒绝重定向、压缩体、非 JSON 和过大响应。"""
    parsed = urlsplit(url)
    if url.partition("?")[0] not in {_OPEN + "cma", _OPEN + "forecast", _MET}:
        raise SearchError("天气查询地址不在允许的预报入口中")
    headers = {"Accept": "application/json"}
    if parsed.hostname == "api.met.no":
        headers["User-Agent"] = "JAC/1.0 github.com/awaqwq233-233/JUST-A-CODE-Proactive-AI"
    if previous and previous.modified:
        headers["If-Modified-Since"] = previous.modified
    async with WebSearchClient()._connection(parsed, 4, should_stop, True) as (ip, client):
        target = httpx.URL(url).copy_with(host=ip)
        async with client.stream("GET", target, headers=headers, extensions={"sni_hostname": parsed.hostname}) as r:
            expires = now + timedelta(minutes=5)
            if "expires" in r.headers:
                try:
                    expires = max(expires, parsedate_to_datetime(r.headers["expires"]))
                except (ValueError, TypeError, OverflowError):
                    pass
            if r.status_code == 304 and previous:
                return _Payload(previous.body, now, expires, previous.modified)
            if (r.status_code != 200 or r.headers.get("content-encoding", "identity") != "identity"
                    or r.headers.get("content-type", "").partition(";")[0].lower() != "application/json"):
                raise SearchError("天气服务未返回预期的 JSON")
            data = bytearray()
            async for chunk in r.aiter_bytes(chunk_size=16384):
                check_search_cancelled(should_stop)
                data.extend(chunk)
                if len(data) > _LIMIT:
                    raise SearchError("天气数据超过大小上限")
            obj = json.loads(data)
            if not isinstance(obj, dict) or obj.get("error"):
                raise ValueError("预报数据无效")
            modified = r.headers.get("last-modified", "")
            modified = modified if re.fullmatch(r"[A-Za-z0-9,: ]{1,40}", modified) else ""
            return _Payload(obj, now, expires, modified)


async def _read(url, now, should_stop):
    """使用有限的内存缓存并遵守 Expires，过期后按 Last-Modified 条件请求。"""
    with _LOCK:
        previous = _CACHE.get(url)
        if previous and previous.fetched <= now < previous.expires:
            _CACHE.move_to_end(url)
            return previous
    response = await asyncio.wait_for(_download(url, now, previous, should_stop), 4.2)
    check_search_cancelled(should_stop)
    with _LOCK:
        _CACHE[url] = response
        _CACHE.move_to_end(url)
        if len(_CACHE) > 32:
            _CACHE.popitem(last=False)
    return response


def _number(value, low, high):
    """拒绝布尔值、非有限数和单位错位，不把缺测当成零。"""
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError("天气数值越界")
    return value


def _check(city, lat, lon, tolerance):
    """允许模式格点与城市中心的小偏移，但不让异地回包进入语音。"""
    _number(lat, city.lat - tolerance, city.lat + tolerance)
    _number(lon, city.lon - tolerance, city.lon + tolerance)


def _code(value):
    """只读取 WMO 代码表内的整数。"""
    if type(value) is not int:
        raise ValueError("天气代码不是整数")
    return _SKY[value]


def _wind(value, unit):
    """两家预报的近地面风速统一成公里每小时；未知单位、缺测或坏值不写为无风。"""
    if type(value) not in (int, float) or not 0 <= value <= 500:
        return None
    if unit == "km/h":
        return value
    if unit == "m/s" and value * 3.6 <= 500:
        return value * 3.6
    return None


def _met_symbol(value):
    """把 MET 的昼夜图标编码转换为有限的中文现象。"""
    name = value.split("_", 1)[0]
    # MET 保留的历史拼写见 https://api.met.no/weatherapi/nowcast/2.0/documentation 。
    if name == "lightssleetshowersandthunder":
        name = "lightsleetshowersandthunder"
    if name in _MET_SKY:
        return _MET_SKY[name]
    match = re.fullmatch(r"(light|heavy)?(rain|sleet|snow)(showers)?(andthunder)?", name)
    if not match:
        raise ValueError("未知 MET 天气代码")
    if match[2] == "sleet":
        return "雨夹雪伴雷" if match[4] else "雨夹雪"
    if match[4]:
        return "雷雨" if match[2] == "rain" else "雷雪"
    prefix = "阵" if match[3] else {"light": "小", "heavy": "大", None: ""}[match[1]]
    return prefix + ("雨" if match[2] == "rain" else "雪")


def _open_hours(body, city, now, current, field=""):
    """核对 Open-Meteo 时效、单位、数组对齐，降水量是截至该整点的前一小时累计。"""
    _check(city, body["latitude"], body["longitude"], .22)
    units = body["current_units"]
    if (units["time"], units["temperature_2m"], units["weather_code"]) != ("unixtime", "°C", "wmo code"):
        raise ValueError("当前预报单位异常")
    row = body["current"]
    stamp = _number(row["time"], now.timestamp() - 4500, now.timestamp() + 120)
    if current:
        wind = _wind(row.get("wind_speed_10m"), units.get("wind_speed_10m"))
        return {stamp: _Hour(row["temperature_2m"], _code(row["weather_code"]), None, None, wind,
                             extra_value(field, row, units))}
    units = body["hourly_units"]
    if (units["time"], units["temperature_2m"], units["weather_code"], units["precipitation"]) != (
            "unixtime", "°C", "wmo code", "mm"):
        raise ValueError("小时预报单位异常")
    rows = body["hourly"]
    times = rows["time"]
    if (not isinstance(times, list) or not 2 <= len(times) <= 432
            or any(type(t) is not int or t % 3600 for t in times)
            or any(b - a != 3600 for a, b in zip(times, times[1:]))):
        raise ValueError("小时序列不连续")
    keys = ["temperature_2m", "weather_code", "precipitation"]
    if units.get("precipitation_probability") == "%":
        keys.append("precipitation_probability")
    if "wind_speed_10m" in rows:
        keys.append("wind_speed_10m")
    if any(not isinstance(rows[k], list) or len(rows[k]) != len(times) for k in keys):
        raise ValueError("逐时列未对齐")
    chance = rows["precipitation_probability"] if "precipitation_probability" in keys else [None] * len(times)
    wind = rows.get("wind_speed_10m", [None] * len(times))
    result = {}
    for i, stamp in enumerate(times[:-1]):
        # 云量取当前时刻。降水现象和降水量一致，取下一时刻发布的前一小时累计。
        code = rows["weather_code"][i]
        following = rows["weather_code"][i + 1]
        if code is None or following is None:
            continue
        sky = _code(code)
        if code >= 51 or following >= 51:
            sky = _code(following)
        result[stamp] = _Hour(rows["temperature_2m"][i], sky, rows["precipitation"][i + 1], chance[i + 1],
                              _wind(wind[i], units.get("wind_speed_10m")), extra_value(field, rows, units, i))
    return result


def _met_hours(body, city, now, field=""):
    """核对 MET 坐标、更新时间与单位，仅汇总明确标注为未来一小时的预报。"""
    lon, lat, *_ = body["geometry"]["coordinates"]
    _check(city, lat, lon, .01)
    data = body["properties"]
    meta = data["meta"]
    if meta["units"]["air_temperature"] != "celsius" or meta["units"]["precipitation_amount"] != "mm":
        raise ValueError("MET 单位异常")
    updated = datetime.fromisoformat(meta["updated_at"])
    if not timedelta(minutes=-5) <= now - updated <= timedelta(hours=12):
        raise ValueError("MET 数据过期")
    result = {}
    for row in data["timeseries"]:
        info = row["data"]
        if "next_1_hours" not in info:
            continue
        hour = datetime.fromisoformat(row["time"])
        if hour.tzinfo is None or hour.timestamp() % 3600 or hour.timestamp() in result:
            raise ValueError("MET 小时无效")
        future = info["next_1_hours"]
        instant = info["instant"]["details"]
        wind = _wind(instant.get("wind_speed"), meta["units"].get("wind_speed"))
        sky = _met_symbol(future["summary"]["symbol_code"])
        result[hour.timestamp()] = _Hour(instant["air_temperature"], sky, future["details"]["precipitation_amount"],
                                        None, wind, extra_value(field, instant, meta["units"], met=True))
    return result


def _peak(values):
    """缺一小时就不宣称掌握整段的最大值。"""
    return max(values) if all(x is not None for x in values) else None


def _window(ticks, hours, zone, now, slot):
    """找尚未开始的两整小时。选时偏好只用于排序与筛选，不推断安全或空气质量。"""
    options = []
    for a, b in zip(ticks, ticks[1:]):
        if a < now.timestamp():
            continue
        start = datetime.fromtimestamp(a, zone)
        end = datetime.fromtimestamp(b + 3600, zone)
        if end.date() != start.date() or end - start != timedelta(hours=2):
            continue
        if not slot and not (start.hour >= 6 and end.time() <= time(18)):
            continue
        pair = hours[a], hours[b]
        # 在可选时段中优先避开降水、雾、冰点、炎热或风较大的小时；没有合适候选就只给预报。
        if any(row.wet() or "雾" in row.sky or not 0 < row.temp < 32
               or row.wind is not None and row.wind > 28 for row in pair):
            continue
        chance = _peak([row.chance for row in pair])
        wind = _peak([row.wind for row in pair])
        options.append(_Window(start, end, min(row.temp for row in pair), max(row.temp for row in pair),
                               wind, round(chance) if chance is not None else None))
    return min(options, key=_Window.rank, default=None)


def _report(city, day, slot, now, hours, url, fetched, upcoming, outdoor):
    """按当地日期选样。MET 当天已过去的小时缺失时，明示范围仅为接下来时段。"""
    zone = ZoneInfo(city.zone)
    provider = "MET Norway" if url.startswith(_MET) else "Open-Meteo"
    if slot == "当前预估":
        stamp = max(t for t in hours if -120 <= now.timestamp() - t <= 4500)
        if datetime.fromtimestamp(stamp, zone).date() != day:
            raise ValueError("当前温度不在当地查询日期内")
        row = hours[stamp]
        temp = _number(row.temp, -95, 65)
        return _Report(city, day, slot, row.sky, temp, temp, None, None, url, provider, fetched, row.wind,
                       samples=((datetime.fromtimestamp(stamp, zone), row),))
    start, end = slot_bounds(slot)
    midnight = datetime.combine(day, time.min, zone)
    first = (midnight + timedelta(hours=start)).timestamp()
    last = (midnight + timedelta(hours=end)).timestamp()
    ticks = range(int((first + 3599) // 3600) * 3600, int(last), 3600)
    if not ticks:
        raise ValueError("当地不存在这个整点时段")
    period = slot
    if ((upcoming or provider == "MET Norway" and ticks[0] not in hours)
            and first < now.timestamp() < last):
        ticks = [t for t in ticks if t + 3600 > now.timestamp()]
        period += "接下来"
    if not ticks:
        raise ValueError("该时段没有预报")
    readings = [hours[t] for t in ticks]
    temps = [_number(row.temp, -95, 65) for row in readings]
    skies = Counter(row.sky for row in readings)
    wet = [sky for sky in skies if re.search("雨|雪|冰雹", sky)]
    sky = max(wet, key=lambda s: (bool(re.search("雷|冰雹|冻(?:毛毛)?雨", s)), skies[s])) if wet else skies.most_common(1)[0][0]
    water = round(sum(_number(row.water, 0, 600) for row in readings), 1)
    chance = _peak([_number(row.chance, 0, 100) if row.chance is not None else None for row in readings])
    wind = _peak([row.wind for row in readings])
    wet_at = next((datetime.fromtimestamp(t, zone) for t in ticks if hours[t].wet()), None)
    window = _window(ticks, hours, zone, now, slot) if outdoor and not re.search("雷|冰雹|冻(?:毛毛)?雨", sky) else None
    return _Report(city, day, period, sky, min(temps), max(temps), water,
                   round(chance) if chance is not None else None, url, provider, fetched, wind, wet_at, window,
                   samples=tuple((datetime.fromtimestamp(t, zone), hours[t]) for t in ticks))


def _solar_period(body, city, day, slot):
    """只从同日、有单位且日出早于日落的时间戳取样。日落以后从下一个整点开始。"""
    zone = ZoneInfo(city.zone)
    boundary = int(datetime.combine(day, time.min, zone).timestamp())
    rows, units = body["daily"], body["daily_units"]
    times = rows["time"]
    if (body.get("timezone") != city.zone or not isinstance(times, list) or not 1 <= len(times) <= 18
            or any(type(t) is not int for t in times)
            or any(b - a != 86400 for a, b in zip(times, times[1:]))
            or any(units[key] != "unixtime" or not isinstance(rows[key], list) or len(rows[key]) != len(times)
                   for key in ("time", "sunrise", "sunset"))):
        raise ValueError("日出日落表错位")
    index = times.index(boundary)
    rise, setting = rows["sunrise"][index], rows["sunset"][index]
    if not (type(rise) is int and type(setting) is int and boundary < rise < setting < boundary + 86400):
        raise ValueError("日出日落不在同一当地日期")
    event = datetime.fromtimestamp(rise if "日出" in slot else setting, zone)
    if event.date() != day:
        raise ValueError("当地日历与日表不一致")
    if slot.endswith("以后"):
        start, end = event.hour + 1, 24
    else:
        # 前后一小时内的整点。例如日出 7:23 取 7、8 时，恰好 7:00 则取 6、7、8 时。
        start = event.hour if event.minute or event.second else max(0, event.hour - 1)
        end = min(24, event.hour + 2)
    if start >= end:
        raise ValueError("日落后没有当日整点")
    label = f"{slot[:2]}约{event.hour}点{event.minute:02d}分，"
    return f"{start}点到{end}点", label


def _timed_report(city, day, slot, now, rows, url, response, upcoming, outdoor):
    """将太阳事件换成可复核的逐时区间。无法确定时刻时，显式报告替代时段。"""
    prefix = ""
    if slot in SOLAR_SLOTS:
        try:
            slot, prefix = _solar_period(response.body, city, day, slot)
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            prefix = slot[:2] + "时间缺测，改报"
            slot = SOLAR_SLOTS[slot]
    report = _report(city, day, slot, now, rows, url, response.fetched, upcoming, outdoor)
    return replace(report, period=prefix + report.period) if prefix else report


async def _hourly(city, days, now, slot, topic, should_stop):
    """国内优先 CMA，概率和远期用多模式。源过期、错位或缺列时自动改查备用。"""
    crosses = slot != "当前预估" and slot_bounds(slot)[1] > 24
    extended = (days[-1] - now.astimezone(ZoneInfo(city.zone)).date()).days + crosses > 6
    outdoor = bool(_OUTDOOR.search(topic))
    upcoming = _for_trip(topic) or bool(re.search("雨|雪|降水|风|雾", topic) and not RAIN_RANK.search(topic))
    field = extra_field(topic)
    solar = slot in SOLAR_SLOTS
    prefer_cma = (city.zone == "Asia/Shanghai" and not extended and not upcoming and not solar
                  and not field and not re.search(r"概率|几率", topic))
    models = ["cma", "forecast"] if prefer_cma else ["forecast"] + ([] if extended else ["cma"])
    open_unavailable = False
    partial = ()
    # 只有这个问题优先使用单列 sleet 的预报；WMO 的冻雨或相邻小时的雨雪都不能代替它。
    for model in (["met", *models] if topic == "有没有雨夹雪" else [*models, "met"]):
        if partial and field and (model == "cma" or model == "met" and field not in MET_FIELDS):
            continue
        if open_unavailable and model != "met":
            continue
        check_search_cancelled(should_stop)
        url = _url(city, model, extended, field, solar=solar)
        try:
            response = await _read(url, now, should_stop)
            rows = (_met_hours(response.body, city, now, field) if model == "met"
                    else _open_hours(response.body, city, now, slot == "当前预估", field if model == "forecast" else ""))
            reports = tuple(_timed_report(city, day, slot, now, rows, url, response, upcoming, outdoor)
                            for day in days)
            if (field and any(row.extra is None for r in reports for _, row in r.samples)
                    or not field and "风" in topic and any(r.wind is None for r in reports)):
                partial = partial or reports
                continue
            return reports
        except SearchCancelled:
            raise
        except (SearchError, httpx.HTTPError, TimeoutError, OSError):
            # MET 与 Open-Meteo 是不同的主机；前者超时不应跳过后者。
            open_unavailable = model != "met"
        except (KeyError, IndexError, ValueError, TypeError, AttributeError, RecursionError, OverflowError):
            continue
    return partial


async def _regional_page(url, region, now, should_stop):
    """沿用固定公网 IP、Host、TLS、大小和时限限制。同次多城查询只下载、解析一次同省的日表。"""
    from .weather_china import daily_table
    resolved, body, kind = await WebSearchClient()._get(url, 4, 1536 * 1024, should_stop=should_stop, fixed=True)
    check_search_cancelled(should_stop)
    if resolved != url or kind.partition(";")[0].strip() != "text/html":
        return {}
    return await asyncio.to_thread(daily_table, body, region, now)


async def _daily(city, days, now, target, pages, should_stop):
    """只接收本市完整同日结果。日表没有分时雨量、概率和风速，不填零。"""
    region, url = target
    check_search_cancelled(should_stop)
    if url not in pages:
        pages[url] = asyncio.create_task(_regional_page(url, region, now, should_stop))
    try:
        table = await asyncio.shield(pages[url])
        rows = [table.get((city.name, day)) for day in days]
        if not all(rows):
            return ()
        return tuple(_Report(city, row.day, "", row.daytime, row.low, row.high, None, None, url,
                             "中国天气网", now, night=row.night, issued=row.issued) for row in rows)
    except SearchCancelled:
        raise
    except (SearchError, httpx.HTTPError, TimeoutError, OSError, ValueError, TypeError, OverflowError):
        return ()


async def _city(city, days, now, slot, topic, should_stop, pages):
    """逐时源及时响应时不额外出网。国内整日预报在连接慢或验证失败时并查固定地区页。"""
    from .weather_china import endpoint
    # 明天带伞、穿衣可依据完整昼夜作答。今天剩余时段及寻找活动窗口必须有逐时数据。
    today = now.astimezone(ZoneInfo(city.zone)).date()
    hourly_only = (slot in SOLAR_SLOTS or "早晚" in topic or _OUTDOOR.search(topic) or extra_field(topic)
                   or RAIN_END.search(topic) or RAIN_RANK.search(topic)
                   or _for_trip(topic) and days[0] <= today)
    target = None if hourly_only else endpoint(city, days, now, slot, topic)
    if not target:
        return await _hourly(city, days, now, slot, topic, should_stop)
    primary = asyncio.create_task(_hourly(city, days, now, slot, topic, should_stop))
    tasks = [primary]
    try:
        done, _ = await asyncio.wait(tasks, timeout=_DAILY_DELAY)
        if done and primary.result():
            return primary.result()
        check_search_cancelled(should_stop)
        tasks.append(asyncio.create_task(_daily(city, days, now, target, pages, should_stop)))
        pending = tasks
        while pending:
            ready, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in tasks:
                if task in ready and task.result():
                    return task.result()
        return ()
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def collect(jobs, now, slot, topic, should_stop):
    """至多三个城市并发，取消或超时收回在途网络读取，保持询问顺序。"""
    pages = {}
    tasks = [asyncio.create_task(_city(city, days, now, slot, topic, should_stop, pages)) for city, days in jobs]
    try:
        async with asyncio.timeout(9):
            pending = tasks
            while pending:
                check_search_cancelled(should_stop)
                _, pending = await asyncio.wait(pending, timeout=.08)
    except SearchCancelled:
        return ()
    except TimeoutError:
        pass
    finally:
        all_requests = [*tasks, *pages.values()]
        for task in all_requests:
            if not task.done():
                task.cancel()
        await asyncio.gather(*all_requests, return_exceptions=True)
    return tuple(r for task in tasks if not task.cancelled()
                 and not isinstance(task.exception(), SearchCancelled) for r in task.result())
