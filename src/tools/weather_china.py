"""中国天气网文字版备用预报。只从固定省市表读取目标站的同日昼夜预报。"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
import re
from zoneinfo import ZoneInfo

from .province_forecast import ForecastTable, PROVINCES
from .weather_places import REGIONS


_PROVIDER = "https://www.weather.com.cn/textFC/"
_PATHS = {re.sub(r"省$|(?:壮族|回族|维吾尔)?自治区$", "", region): slug for region, slug in PROVINCES.items()}
_PATHS.update({"北京": "beijing", "上海": "shanghai", "天津": "tianjin", "重庆": "chongqing"})
_REGION = {(city, *point): region for region, points in REGIONS.items() if region in _PATHS
           for city, point in points.items()}
_COLUMNS = ["天气现象", "风向风力", "最高气温", "天气现象", "风向风力", "最低气温"]
_STAMP = re.compile(r"天气预报>国内>([\u4e00-\u9fff]+)发布时间[:：](\d{4}-\d{2}-\d{2})(\d{2}:\d{2})")
_SKY = re.compile(
    r"晴|多云|阴|阵雨|雷阵雨(?:伴有?冰雹)?|冰雹|冻雨|雨夹雪|阵雪|雨|雪|"
    r"(?:小|中|大|暴|大暴|特大暴)(?:到(?:中|大|暴|大暴|特大暴))?[雨雪]|"
    r"(?:大|浓|强浓|特强浓|轻)?雾|(?:轻度|中度|重度|严重)?霾|浮尘|扬沙|强?沙尘暴")
_TEMP = re.compile(r"-?[0-9]{1,2}")


@dataclass(frozen=True)
class Daily:
    """有明确发布日期、站名和昼夜温度列的一条日预报。"""

    day: date
    daytime: str
    night: str
    high: int
    low: int
    issued: datetime


def endpoint(city, days, now, slot, topic):
    """白天最高和夜间最低不代表任意时段或逐时实况。仅在完整日问题上使用此来源。"""
    if (city.zone != "Asia/Shanghai" or slot or not days or
            re.search(r"概率|几率|几点|什么时候|风|降温|升温|变冷|变热|回暖|降低|升高", topic)):
        return None
    region = _REGION.get((city.name, city.lat, city.lon))
    today = now.astimezone(ZoneInfo(city.zone)).date()
    if not region or days[0] < today or days[-1] > today + timedelta(days=6):
        return None
    return region, _PROVIDER + _PATHS[region] + ".shtml"


def _day(row, issued):
    """用发布日期起算一周，整列核对星期、月日和昼夜，跨年时不把一月误作今年。"""
    if len(row) != 5 or row[:2] != ["市", "区/县"]:
        return None
    for offset in range(7):
        day = issued.date() + timedelta(days=offset)
        prefix = f"周{'一二三四五六日'[day.weekday()]}({day.month}月{day.day}日)"
        if row[2:4] == [prefix + "白天", prefix + "夜间"]:
            return day
    return None


def _reading(day, issued, row):
    """列名须已验证，温度和天气现象只允许固定格式，不转述网页上的任意文本。"""
    sky, high, night, low = row[2], row[4], row[5], row[7]
    if not all(_SKY.fullmatch(value) for value in (sky, night)):
        return None
    if not all(_TEMP.fullmatch(value) for value in (low, high)) or not -75 <= int(low) <= int(high) <= 60:
        return None
    return Daily(day, sky, night, int(high), int(low), issued)


def daily_table(body, region, now):
    """拒绝过期、未来发布、错省或乱码的整表。找不到同名城市站时绝不用邻近区县代替。"""
    table = ForecastTable()
    try:
        table.feed(body.decode("utf-8-sig"))
        table.close()
    except (AssertionError, UnicodeError):
        # HTMLParser 对不支持的声明会抛出 AssertionError，仅在解析外部页面这一层处理。
        return {}
    heading = _STAMP.fullmatch(re.sub(r"\s+", "", "".join(table.heading)))
    if not heading or heading[1] != region:
        return {}
    issued = datetime.fromisoformat(heading[2] + "T" + heading[3]).replace(tzinfo=ZoneInfo("Asia/Shanghai"))
    if not timedelta(0) <= now - issued <= timedelta(hours=18):
        return {}
    day, columns = None, False
    result = {}
    for row in table.rows:
        if "区/县" in row or row[:1] == ["市"]:
            day, columns = _day(row, issued), False
        elif "天气现象" in row or not columns:
            columns = bool(day and row == _COLUMNS)
            if not columns:
                day = None
        elif len(row) == 9 and row[-1] == "详情":
            city, station = row[:2]
            if city != station or city not in REGIONS[region]:
                continue
            key = city, day
            # 同日多行不能取最先或最后一条冒充唯一结果，某行缺列同样不予补齐。
            result[key] = None if key in result else _reading(day, issued, row)
        elif len(row) != 8 or row[-1] != "详情":
            day, columns = None, False
    return result
