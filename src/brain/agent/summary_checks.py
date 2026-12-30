"""只复算随身任务新建的明细表。无法确定相加口径时不阻止交付，不改动任何输入或草稿。"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
import re
import unicodedata


_ANNOTATION = re.compile(r"(?:注(?:释|意)?|备注|说明|附注|数据来源|资料来源|来源|参考资料|补充说明)(?::.*)?")
_TOTAL = re.compile(r"(?:总计|合计|总和|汇总):?")
_GROUP = re.compile(r"(?:适用|所属)?(?:地区|区域|城市|省份)(?:/城市)?|国家(?:(?:或|/)地区)?|省市|省|市|币种|货币|(?:金额|计量)?单位")
_COLUMNS = {
    "天数": "天", "假期天数": "天", "放假天数": "天", "休假天数": "天", "放假日数": "天",
    "场次": "场", "场数": "场", "次数": "次", "课时": "课时", "课时数": "课时", "学时": "学时",
    "金额": "元", "支出金额": "元", "收入金额": "元", "费用金额": "元",
}
_DATE_COLUMN = re.compile(r"(?:调休[/、]?)?(?:补班|上班)日(?:期)?|调休日(?:期)?|调休工作日|调班日期|补班(?:时间|安排)")
_DATE_ACTION = r"(?:调休(?:上班|补班|工作)?|补班|调班)"
_DATE_NAME = _DATE_ACTION + r"(?:日(?:期|子)?|的日子|天数|日数)"
_DATE = re.compile(r"(?:(?:(\d{4})年)?(?:(\d{1,2})月)?(\d{1,2})[日号]|(\d{4})[-/.](\d{1,2})[-/.](\d{1,2}))"
                   r"(?:\((?:周|星期|礼拜)[一二三四五六日天]\))?")
_NO_DATE = re.compile(r"无|不涉及|没有|无安排|(?:无[需须]?|不需?)(?:调休上班日?|补班|调休)")
_VALUE = r"(?:-?(?:\d{1,3}(?:,\d{3}){1,4}|\d{1,15})(?:\.\d{1,6})?|[零一二两三四五六七八九十]{1,3})"
_NUMBER = re.compile(rf"(人民币|¥)?({_VALUE})(元|万元|天|日|场次?|次|课时|学时)?")
_CN = str.maketrans("零一二两三四五六七八九", "01223456789")
_TOTAL_WORD = r"(?:合计|共计|总计|共|一共|总共|累计)"


def _clean(value):
    """把中文全角符号和排版空白归一，只用于对比，不更改展示内容。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value)))


def _number(text):
    """按十进制定点核对数字及常见中文整数，不把复杂中文数词猜成具体数值。"""
    raw = text.replace(",", "").translate(_CN)
    if "十" in raw:
        if not re.fullmatch(r"[1-9]?十[1-9]?", raw):
            return None
        first, _, last = raw.partition("十")
        return Decimal(10 * int(first or "1") + int(last or "0"))
    if re.search(r"[零一二两三四五六七八九]", text) and len(raw) > 1:
        return None
    return Decimal(raw)


def _quantity(value, unit):
    """单元格必须是纯数字或匹配的单一单位，单价、范围、含税说明等不做猜测。"""
    if isinstance(value, str) and re.search(r"\d\s+\d", value):
        return None
    match = _NUMBER.fullmatch(_clean(value))
    if not match:
        return None
    currency, digits, written = match.groups()
    written = {"场次": "场", "日": "天"}.get(written, written)
    if written and written != unit or currency and unit != "元":
        return None
    amount = _number(digits)
    if amount is None or unit not in ("元", "万元", "") and amount < 0:
        return None
    return amount


def _dates(value):
    """只解析确定的独立日期列表，可省略同月月份，不展开日期区间或推测未给出的年。"""
    text = _clean(re.sub(r"[\r\n]+", "、", str(value).strip()))
    if _NO_DATE.fullmatch(text):
        return []
    text = re.sub(r"^(?:补班|调休上班|上班)(?:日期?)?:?", "", text)
    text = re.sub(r"(\d{1,2}月\d{1,2})(?=[、,]\d{1,2}[日号])", r"\1日", text)
    entries = []
    year = month = None
    for item in re.split(r"[、,;和及与]", text):
        match = _DATE.fullmatch(re.sub(r"(?:均需|均|需)?(?:正常|调休)?(?:上班|补班)$", "", item))
        if not match:
            return None
        y, m, d, iso_y, iso_m, iso_d = match.groups()
        if (not entries and not (m or iso_m)) or (y and not m):
            return None
        year = int(y or iso_y) if y or iso_y else year
        month = int(m or iso_m) if m or iso_m else month
        day = int(d or iso_d)
        try:
            date(year if year is not None else 2000, month, day)
        except ValueError:
            return None
        entries.append((year, month, day))
    return entries


def _date_count(value):
    """日期总数须明确指向天数或上班日，‘涉及几个节日’等按行统计的说法不是天数。"""
    text = _clean(value)
    match = re.fullmatch(rf"(?:{_TOTAL_WORD})?({_VALUE})(?:天|日|个?{_DATE_NAME})?", text)
    match = match or re.fullmatch(rf"(?:{_DATE_NAME}|{_DATE_ACTION})(?:{_TOTAL_WORD}|为)?({_VALUE})(?:天|日|个)", text)
    return _number(match[1]) if match else None


@dataclass(frozen=True)
class Sum:
    """仅保存受限列名、数值和单位，不把任意单元格文本送进报错或播报。"""

    label: str
    unit: str
    value: Decimal
    declared: Decimal | None
    populated: int | None = None
    date_disagreement: bool = False

    def expected(self):
        """在纠错提示中说明日期列的非空行数，避免把行数重新写成天数。"""
        value = format(self.value.normalize(), "f")
        context = f"（含日期的{self.populated}行须按日期逐个计数）" if self.populated is not None else ""
        return f"{self.label}合计应为{value}{self.unit}" + context


def _date_sum(label, values, declared):
    """跨行日期重复、同列混用年份口径或任一单元格不明确时，暂不签发自动复算结论。"""
    dates, populated = set(), 0
    for value in values:
        items = _dates(value)
        if items is None:
            return None
        populated += int(bool(items))
        for item in items:
            if item in dates:
                return None
            dates.add(item)
    if len({item[0] for item in dates}) > 1:
        return None
    text, separator, enumeration = _clean(declared).partition(":")
    count = _date_count(text)
    conflict = False
    if separator and count is not None:
        # “三天，后附日期”还要逐项比对。缺年份的明细只要求月日相符，不能将同一天重复计数。
        supplied = _dates(enumeration)
        if supplied is None:
            return None
        conflict = (len(supplied) != len(dates)
                    or {day[1:] for day in supplied} != {day[1:] for day in dates}
                    or len({day[0] for day in (*supplied, *dates) if day[0] is not None}) > 1)
    return Sum(label, "天", Decimal(len(dates)), count, populated, conflict)


def _column(header, rows, total, index):
    """按照明确表头选列，省略单位的数字承接同列表头，不把金额与单价混加。"""
    name = _clean(header)
    declared = total[index] if total else None
    values = (row[index] for row in rows)
    if _DATE_COLUMN.fullmatch(name):
        return _date_sum(name, values, declared)
    if not (field := re.fullmatch(r"([^()]+)(?:\(([^()]+)\))?", name)):
        return None
    label, suffix = field.groups()
    # 标题中的「共放假天数」按日期项逐行相加。单价或跨期累计值不因有「共」字而变成求和列。
    if label.startswith("共") and label[1:] in {"放假天数", "休假天数", "假期天数", "放假日数"}:
        label = label[1:]
    unit = _COLUMNS.get(label)
    if unit == "元" and (suffix == "万元" or not suffix and all(_clean(r[index]).endswith("万元") for r in rows)):
        unit = "万元"
    if not unit or (suffix and suffix.removeprefix("人民币") != unit):
        return None
    amount = Decimal(0)
    for value in values:
        parsed = _quantity(value, unit)
        if parsed is None:
            return None
        amount += parsed
    written = _quantity(declared, unit)
    if unit == "元" and not suffix and not any(
            re.search(r"元|人民币|¥", _clean(row[index])) for row in rows):
        # 全列只有数值时仍可验算等式，不为未标注的金额猜币种或换算单位。
        unit = ""
        written = _quantity(declared, unit)
    return Sum(label, unit, amount, written)


def _price_column(task, headers):
    """只接受明确要求总价、单一物名与一列逐项价格的请求。不推测数量、税费或折扣。"""
    if (not task or len(headers) != 2
            or not re.search(r"合计|总计|总价|总额|加起来|一共多少钱", task)
            or re.search(r"数量|单价|均价|税|折扣|优惠|运费|小计|净额|去掉|排除|不[要含算]", task)
            or not re.fullmatch(r"物品|商品(?:名(?:称)?)?|项目(?:名称)?|品名|名称|物件|品项|物料|产品", _clean(headers[0]))):
        return None
    header = _clean(headers[1])
    if not re.fullmatch(r"(?:价格|价钱|售价)(?:\((?:人民币)?元\))?", header):
        return None
    return re.sub("^(价格|价钱|售价)", "金额", header)


def _price_total(task, headers, rows, total):
    """有币种的实际明细和表底合计才可参与正式验收和口述。"""
    if not total or not (header := _price_column(task, headers)):
        return None
    result = _column(header, rows, total, 1)
    if result and result.unit == "元" and result.declared is not None:
        return result
    return None


def price_footer(task, rows, criteria):
    """只规范语音新建的简单总价表，保留明细与原单位。导出、指定布局或含分组的表格不经过重排。"""
    from .boundary import AgentRefused
    from .table_tools import MAX_ROWS, checked_rows
    if (not isinstance(rows, list) or not 3 <= len(rows) <= MAX_ROWS
            or not all(isinstance(row, list) for row in rows) or len(rows[0]) not in {2, 3}
            or criteria.get("required_columns") or "expected_rows" in criteria
            or re.search(r"原样|照抄|不[做需用必]|无需|别|禁止|不加|不列|不要|不求|不计|取消|"
                         r"逐[个行项]|各自|分别|分[组类]|每[件行项种]|按[年月日类]|累计|合计列|总计列|"
                         r"格式不变|三列|3列|口头|只说|币种|美元|欧元|日元|港币|万元|人民币以外", task)):
        return rows
    table = checked_rows(rows)
    headers, details = table["headers"], table["rows"]
    if not (header := _price_column(task, headers[:2])):
        return rows
    repeated = len(headers) == 3
    if repeated and not re.fullmatch(r"(?:合计|总价|总额|总计)(?:\((?:人民币)?元\))?", _clean(headers[2])):
        return rows
    grouped = summary_rows(table)
    if not grouped or grouped[2] or len(grouped[1]) != len(details):
        return rows
    if not (amount := _column(header, details, None, 1)) or amount.unit not in {"元", ""}:
        return rows
    if abs(amount.value) >= 10 ** 12 or amount.value.as_tuple().exponent < -2:
        return rows
    if repeated:
        # 有些模型把同一个总额写进每行。只有确实重复且逐项复算一致，才能消掉冗余列。
        totals = {_quantity(row[2], amount.unit) for row in details}
        if len(totals) != 1 or None in totals or (not amount.unit and "元" in headers[2]):
            return rows
        if amount.value not in totals:
            raise AgentRefused("每行重复的合计与价格明细不符。请保留明细及原币种，合计只写在最后一行。")
    elif not amount.unit:
        return rows
    # 无单位只能移动已有的相同数值，不能凭空加币种。文本里的元移到合计值，表头有单位则用数值。
    value = format(amount.value.normalize(), "f")
    if amount.unit and "元" not in header:
        value += amount.unit
    else:
        value = int(value) if "." not in value else float(value)
    return [headers[:2], *(row[:2] for row in details), ["合计", value]]


@dataclass(frozen=True, repr=False)
class Summary:
    """同一工作表的可复核列，保留项目名仅供排除答复中单个项目的局部描述。"""

    items: tuple
    sums: tuple

    def cell_errors(self):
        """只针对已填写且口径明确的合计单元格提出同名草稿修订建议。"""
        if any(s.date_disagreement for s in self.sums):
            return ["表尾枚举的日期与明细不符。请逐日核对，用 write_table 同名重写草稿并重新提交"]
        wrong = [s.expected() for s in self.sums if s.declared is not None and s.value != s.declared]
        if not wrong:
            return []
        return ["表尾合计与明细不符，" + "，".join(wrong[:4]) +
                "。请保留明细，用 write_table 同名重写草稿并同步修正答复，再调用 finish"]

    def answer_errors(self, answer):
        """按答复中明确的总数表述核验，逐项列举、子集、条件和约数不作全表合计。"""
        details = set(self.items)
        dates = [s for s in self.sums if s.populated is not None]
        text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", _clean(answer.replace("\n", "。")))
        for clause in re.split(r"[,。;:!?]", text):
            if not clause or re.search(r"不是|并非|不含|不计|约|大概|预计|可能|至少|至多|[0-9][月日号]|"
                                       r"其中仅|仅有|半年度?|季度|周末|周[一二三四五六日天]|第\d+[项行]|税前|税后", clause):
                continue
            if not re.search(r"共|合计|总计|累计|补班|调休|调班|总金额|总额|总价|全年", clause):
                continue
            if any(not name.isdecimal() and ((len(name) >= 2 and name in clause) or clause.startswith(name))
                   for name in details):
                continue
            # 整段放假安排含周末、调休，明细合计不能作为法定天数的依据。
            statutory = re.search(rf"法定(?:节假日|假日|休假日|假期)(?:天数)?{_TOTAL_WORD}(?:为|有|是)?({_VALUE})天$", clause)
            if statutory and any(s.label in {"放假天数", "休假天数", "假期天数", "放假日数"}
                                 and s.value == _number(statutory[1]) for s in self.sums):
                return ["表中统计的是各段放假安排，无法据此确定法定天数。请改述为放假安排合计，保留统计口径后再调用 finish"]
            if len(dates) == 1:
                match = re.search(rf"(?:^|有|含|涉及|{_TOTAL_WORD}|需要?|安排)({_VALUE})"
                                  rf"(?:个{_DATE_NAME}|天(?:需要|需|为)?{_DATE_ACTION})$", clause)
                match = match or re.search(rf"{_DATE_NAME}(?:{_TOTAL_WORD}|为|有|是)?有?({_VALUE})(?:日|天|个)$", clause)
                match = match or re.search(rf"{_DATE_ACTION}(?:{_TOTAL_WORD}|为|有|是)?有?({_VALUE})天$", clause)
                if match and (amount := _number(match[1])) is not None and amount != dates[0].value:
                    return ["答复与日期列不符，" + dates[0].expected() + "。请修正答复再调用 finish"]
            match = re.search(rf"(?:{_TOTAL_WORD}|总金额|总额|总价|全年放假)(?:为|有|是|计|放假|安排)?"
                              rf"({_VALUE})(万元|元|天|场|次|课时|学时)(假期|放假)?$", clause)
            if not match:
                continue
            columns = [s for s in self.sums if s.unit == match[2]]
            if match[3] or re.search("放假|假期", clause):
                columns = [s for s in columns if s.populated is None]
            if (len(columns) == 1 and columns[0].populated is None and (amount := _number(match[1])) is not None
                    and amount != columns[0].value):
                return ["答复与表格明细不符，" + columns[0].expected() + "。请修正答复再调用 finish"]
        return []


def _sum_heading(value, headers):
    """只认可总计或明确指向真实列名的加总说明。“不含”“仅限”等子集说明不能按全列复算。"""
    label = _clean(value)
    if _TOTAL.fullmatch(label):
        return True
    match = re.fullmatch(r"(?:合计|总计|总和|汇总)\(按(?:上表|本表)?[“「‘]?([\w]{1,16})[”」’]?列(?:求和|相加|加总)\)", label)
    return bool(match and [_clean(header).partition("(")[0] for header in headers[1:]].count(match[1]) == 1)


def summary_rows(table):
    """核验和播报共用同一行范围，注释、合计和实际明细各自只能计入一次。"""
    headers, rows = table["headers"], table["rows"]
    end = len(rows)
    while end and _ANNOTATION.fullmatch(_clean(rows[end - 1][0])):
        end -= 1
    if not end:
        return None
    total = rows[end - 1] if _sum_heading(rows[end - 1][0], headers) else None
    details = rows[:end - int(total is not None)]
    labels = tuple(_clean(row[0]) if row[0] is not None else "" for row in details)
    if not labels or any(not label or _ANNOTATION.fullmatch(label)
                         or re.search(r"合计|汇总|总计|小计|总和", label) for label in labels):
        return None
    return labels, details, total


def inspect_summary(table, task=""):
    """检查已回读的验收表格，只允许一个末尾总计，混合地区、货币、分组和来源行不相加。"""
    headers = table["headers"]
    grouped = summary_rows(table)
    if not grouped:
        return None
    labels, details, total = grouped
    for index, header in enumerate(headers):
        if _GROUP.fullmatch(name := _clean(header)):
            groups = {_clean(row[index]) for row in details}
            if len(groups) > 1 or (name in {"币种", "货币", "金额单位"}
                                   and not groups <= {"人民币", "元", "人民币元", "CNY", "RMB"}):
                return None
    sums = tuple(s for i, header in enumerate(headers) if i and (s := _column(header, details, total, i)))
    if not sums and (price := _price_total(task, headers, details, total)):
        sums = (price,)
    return Summary(labels, sums) if sums else None
