"""读取中国天气网省级文字预报的已标日期表格，按市县保留昼夜列。"""
from datetime import date, timedelta
from html.parser import HTMLParser
import re


# 中国天气网文字版省级索引。必须是明确的行政区全名，避免将海南州等当成省。
PROVINCES = {
    '海南省': 'hainan', '河北省': 'hebei', '河南省': 'henan', '湖北省': 'hubei', '湖南省': 'hunan',
    '黑龙江省': 'heilongjiang', '浙江省': 'zhejiang', '江苏省': 'jiangsu', '江西省': 'jiangxi',
    '吉林省': 'jilin', '辽宁省': 'liaoning', '安徽省': 'anhui', '福建省': 'fujian',
    '甘肃省': 'gansu', '广东省': 'guangdong', '贵州省': 'guizhou', '青海省': 'qinghai',
    '山东省': 'shandong', '山西省': 'shanxi', '陕西省': 'shan-xi', '四川省': 'sichuan',
    '云南省': 'yunnan', '广西壮族自治区': 'guangxi', '内蒙古自治区': 'neimenggu',
    '宁夏回族自治区': 'ningxia', '西藏自治区': 'xizang', '新疆维吾尔自治区': 'xinjiang',
}


class ForecastTable(HTMLParser):
    """保留页面发布日期及预报表的单元格边界，忽略导航与广告表。"""

    def __init__(self):
        """初始化标题、内容表和当前行的解析状态。"""
        super().__init__()
        self.heading, self.rows = [], []
        self.in_heading, self.depth = False, 0
        self.row = self.cell = None

    def handle_starttag(self, tag, attrs):
        """只在 conMidtab 容器内建立行列，另行读取 h1 的地区和发布时间。"""
        if tag == 'h1':
            self.in_heading = True
        if tag == 'div' and (self.depth or 'conMidtab' in dict(attrs).get('class', '').split()):
            self.depth += 1
        if self.depth and tag == 'tr':
            self.row = []
        if self.row is not None and tag == 'td':
            self.cell = []

    def handle_data(self, value):
        """保存字段文字，中文风力的尖括号作为普通文本保留。"""
        if self.in_heading:
            self.heading.append(value)
        if self.cell is not None:
            self.cell.append(value.strip())

    def handle_endtag(self, tag):
        """遇到单元格、行与容器边界提交对应内容。"""
        if tag == 'h1':
            self.in_heading = False
        if tag == 'td' and self.cell is not None:
            self.row.append(''.join(self.cell))
            self.cell = None
        if tag == 'tr' and self.row is not None:
            self.rows.append(self.row)
            self.row = self.cell = None
        if tag == 'div' and self.depth:
            self.depth -= 1


def forecast_rows(html, location, today, target):
    """检查站点栏目、发布日、目标昼夜表头后取各市首个站点，保留缺测时段。"""
    table = ForecastTable()
    table.feed(html)
    heading = ''.join(table.heading)
    region = re.sub(r'省$|(?:壮族|回族|维吾尔)?自治区$', '', location)
    stamp = re.search(r'发布时间\s*[:：]\s*(\d{4}-\d{2}-\d{2})\s+\d{2}:\d{2}', heading)
    if not stamp or not re.search(r'>\s*' + re.escape(region) + r'\s*发布时间', heading):
        return []
    try:
        issued = date.fromisoformat(stamp[1])
    except ValueError:
        return []
    if not today - timedelta(days=1) <= issued <= today:
        return []
    day = f'({target.month}月{target.day}日)'
    dated = columns = False
    excerpts = []
    for row in table.rows:
        if '区/县' in row:
            dated = any(value.endswith(day + '白天') for value in row) and any(value.endswith(day + '夜间') for value in row)
            columns = False
        elif '天气现象' in row:
            columns = row == ['天气现象', '风向风力', '最高气温', '天气现象', '风向风力', '最低气温']
        elif dated and columns and len(row) == 9 and row[-1] == '详情':
            city, station = row[:2]
            if not all(re.fullmatch(r'[\u4e00-\u9fff·]{1,20}', name) for name in (city, station)):
                continue
            periods = []
            for label, description, wind, temperature in [('白天', *row[2:5]), ('夜间', *row[5:8])]:
                if not re.fullmatch(r'-?\d{1,2}', temperature) or not re.fullmatch(r'[\u4e00-\u9fff转到~～-]{1,15}', description) or description == '-':
                    continue
                wind_text = '，' + wind if re.fullmatch(r'[\u4e00-\u9fff\d<>≤≥~～-]{1,25}', wind) and wind.strip('-') else ''
                metric = '最高' if label == '白天' else '最低'
                periods.append(f'{label}{description}{wind_text}，{metric}{temperature}℃')
            if periods:
                place = city if city == station else city + '·' + station
                excerpts.append(f'{target.isoformat()} {location} {place}　' + '；'.join(periods))
                if len(excerpts) == 30:
                    break
    return excerpts
