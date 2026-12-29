"""标准库生成新 Office 和 CSV 产物，保留中文并阻止数据被当成公式。"""
import codecs
import csv
import io
import math
import re
import unicodedata
import zipfile
from xml.etree.ElementTree import ParseError
from xml.sax.saxutils import escape

from .boundary import AgentRefused
from .table_tools import checked_rows


def draft_page(artifacts, name, offset):
    """从本任务内存草稿分页取文字。文件名只查字典，不访问路径、公式、链接或其他任务。"""
    from .materials import office_text
    if type(offset) is not int or offset < 0:
        raise AgentRefused("草稿偏移须为非负整数，第一页从 0 开始")
    if not isinstance(name, str) or not re.fullmatch(r"[\w\- ]{1,60}\.(?:txt|csv|xlsx|docx|(?i:pptx))", name):
        raise AgentRefused("只接受本任务已保存的 txt、csv、xlsx、docx 或 pptx 草稿名称")
    data = artifacts.get(name)
    if not isinstance(data, bytes):
        raise AgentRefused("未找到同名草稿，请核对写入工具返回的名称")
    try:
        if name.endswith((".txt", ".csv")):
            text = data.decode("utf-8-sig")
        elif name.casefold().endswith(".pptx"):
            from .presentation import read_presentation
            text = "\n\n".join("\n".join([f"第{i}页　" + slide["title"], *slide["points"]])
                               for i, slide in enumerate(read_presentation(data), 1))
        else:
            text = office_text(data, "." + name.rsplit(".", 1)[1])
    except (ValueError, KeyError, IndexError, OSError, zipfile.BadZipFile, ParseError) as error:
        raise AgentRefused("草稿格式异常，请核对并修订同名草稿") from error
    return {"text": text[offset:offset + 1200], "length": len(text), "offset": offset}


def archive_xml(content):
    """所有 Office 部件使用同一 UTF-8 声明，供仅允许自有模板的严格回读复核。"""
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' + content).encode("utf-8")


def archive_bytes(files):
    """封装UTF-8 OOXML，各部件不含外链、宏或可执行对象。"""
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, archive_xml(content))
    return output.getvalue()


def column_name(index):
    """将零起始列号转换为 Excel 字母坐标，支持超过26列。"""
    name, index = '', index + 1
    while index:
        index, remainder = divmod(index - 1, 26)
        name = chr(65 + remainder) + name
    return name


def clean_text(value):
    """拒绝OOXML不能表示的控制字符，并转义用户文字。"""
    value = str(value)
    if any(ord(c) < 32 and c not in '\n\r\t' for c in value):
        raise AgentRefused('产物包含不可写入Office的控制字符')
    return escape(value)


def _csv_text(value):
    """保留普通负数，转义可能被表格软件解析为公式的文字，包含全角前缀与不可见前导字符。"""
    text = "" if value is None else str(value)
    if any(ord(ch) < 32 and ch not in "\r\n\t" for ch in text):
        raise AgentRefused("CSV 单元格包含控制字符")
    first = next((ch for ch in text if not ch.isspace() and unicodedata.category(ch) != "Cf"), "")
    unsafe = unicodedata.normalize("NFKC", first) in {"=", "+", "-", "@"}
    if text.startswith(("\t", "\n", "\r")) or (
            unsafe and not re.fullmatch(r"-[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", text)):
        text = "'" + text
    if len(text) > 5000:
        raise AgentRefused("CSV 单元格转为安全文字后超过 5000 字")
    return text


def csv_projection(table):
    """按 CSV 实际能保存的文本形式投影原表，验收时逐个单元格与这一结果比较。"""
    headers = [_csv_text(value) for value in table["headers"]]
    if len(set(headers)) != len(headers):
        raise AgentRefused("CSV 表头转为安全文字后出现重名")
    return {"headers": headers, "rows": [[_csv_text(value) for value in row] for row in table["rows"]]}


def csv_bytes(rows):
    """输出带 UTF-8 BOM、CRLF 和标准字段引号的 CSV，表格软件可直接读取中文。"""
    if not isinstance(rows, list) or not rows or any(not isinstance(row, list) for row in rows):
        raise AgentRefused("CSV 须提供包含表头的二维数组")
    if any(not isinstance(value, str) or len(value) > 5000 for value in rows[0]):
        raise AgentRefused("CSV 表头须是有界文字")
    table = csv_projection(checked_rows(rows))
    output = io.StringIO(newline="")
    writer = csv.writer(output, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow(table["headers"])
    writer.writerows(table["rows"])
    return output.getvalue().encode("utf-8-sig")


def read_csv_artifact(data):
    """严格回读本程序生成的 CSV。拒绝编码丢失、列数不齐和未转义公式，避免把破损草稿交给用户。"""
    if not data.startswith(codecs.BOM_UTF8):
        raise AgentRefused("CSV 缺少 UTF-8 BOM")
    rows = []
    try:
        stream = io.StringIO(data.decode("utf-8-sig", errors="strict"), newline="")
        for row in csv.reader(stream, strict=True):
            if rows and len(row) != len(rows[0]):
                raise AgentRefused("CSV 各行列数不同")
            if len(rows) >= 10001 or len(row) > 40:
                raise AgentRefused("CSV 超出表格行列限制")
            if any(_csv_text(value) != value for value in row):
                raise AgentRefused("CSV 存在未转义的公式前缀")
            rows.append(row)
    except (csv.Error, UnicodeDecodeError) as error:
        raise AgentRefused("CSV 编码或引号格式错误") from error
    return checked_rows(rows)


def table_artifact(name, rows, *, compact=False):
    """按调用者明确选择的扩展名生成表格。保留旧桌面工具的行列上限和纯文本 XLSX 行为。"""
    extension = name.rpartition(".")[2] if isinstance(name, str) else ""
    if extension.lower() not in {"csv", "xlsx"}:
        raise AgentRefused("表格请使用 .xlsx 或 .csv 文件名")
    if not isinstance(rows, list) or any(not isinstance(row, list) for row in rows):
        raise AgentRefused("表格须提供包含表头的二维数组")
    if extension.lower() == "csv":
        if compact and (len(rows) > 200 or any(
                not 1 <= len(row) <= 20 or any(len(str(cell)) > 2000 for cell in row)
                for row in rows)):
            raise AgentRefused("表格须不超过 200 行、每行 1–20 列、每格 2000 字")
        return csv_bytes(rows), extension
    if compact:
        from .materials import workbook_bytes
        return workbook_bytes(rows), extension
    return xlsx_bytes(rows), extension


def xlsx_bytes(rows):
    """输出带表头冻结、筛选、列宽和真实数字/布尔类型的单工作表。"""
    table = checked_rows(rows)
    rows = [table['headers']] + table['rows']
    xml_rows = []
    for index, row in enumerate(rows, 1):
        cells = []
        for column, value in enumerate(row):
            reference = column_name(column) + str(index)
            style = '1' if index == 1 else '0'
            if index != 1 and isinstance(value, bool):
                cells.append(f'<c r="{reference}" s="{style}" t="b"><v>{int(value)}</v></c>')
            elif index != 1 and isinstance(value, (int, float)):
                if not math.isfinite(value):
                    raise AgentRefused('不能输出非有限数字')
                cells.append(f'<c r="{reference}" s="{style}" t="n"><v>{value}</v></c>')
            else:
                cells.append(f'<c r="{reference}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{clean_text(value if value is not None else "")}</t></is></c>')
        xml_rows.append(f'<row r="{index}"' + (' ht="28" customHeight="1"' if index == 1 else '') + '>' + ''.join(cells) + '</row>')
    columns = ''.join(f'<col min="{i+1}" max="{i+1}" width="{min(48, max(14, max(len(str(r[i])) if i < len(r) else 0 for r in rows[:100])*1.6)):.1f}" customWidth="1"/>' for i in range(len(rows[0])))
    files = {
        '[Content_Types].xml': '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
        '_rels/.rels': '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        'xl/workbook.xml': '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="结果" sheetId="1" r:id="rId1"/></sheets></workbook>',
        'xl/_rels/workbook.xml.rels': '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>',
        'xl/styles.xml': '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><fonts count="2"><font><sz val="11"/><name val="Microsoft YaHei"/><charset val="134"/></font><font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Microsoft YaHei"/><charset val="134"/></font></fonts><fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF173B5E"/><bgColor indexed="64"/></patternFill></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>',
        'xl/worksheets/sheet1.xml': '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols>' + columns + '</cols><sheetData>' + ''.join(xml_rows) + f'</sheetData><autoFilter ref="A1:{column_name(len(rows[0])-1)}{len(rows)}"/></worksheet>',
    }
    return archive_bytes(files)


def docx_bytes(title, paragraphs):
    """生成带标题与段落的中文 Word 报告，保留可编辑正文及分页保护。"""
    if not isinstance(title, str) or not 1 <= len(title) <= 120 or not isinstance(paragraphs, list) or not 1 <= len(paragraphs) <= 200:
        raise AgentRefused('Word须有标题和1–200个正文段落')
    if any(not isinstance(p, str) or len(p) > 5000 for p in paragraphs) or sum(map(len, paragraphs)) > 100000:
        raise AgentRefused('Word段落过长')
    body = '<w:p><w:pPr><w:pStyle w:val="Title"/></w:pPr><w:r><w:t>' + clean_text(title) + '</w:t></w:r></w:p>'
    for paragraph in paragraphs:
        body += '<w:p><w:pPr><w:widowControl/><w:spacing w:after="160" w:line="300" w:lineRule="auto"/></w:pPr><w:r><w:t xml:space="preserve">' + clean_text(paragraph) + '</w:t></w:r></w:p>'
    return archive_bytes({
        '[Content_Types].xml': '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>',
        '_rels/.rels': '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        'word/_rels/document.xml.rels': '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>',
        'word/document.xml': '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>' + body + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr></w:body></w:document>',
        'word/styles.xml': '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Microsoft YaHei"/><w:sz w:val="22"/><w:lang w:val="zh-CN" w:eastAsia="zh-CN"/></w:rPr></w:rPrDefault></w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style><w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:after="320"/></w:pPr><w:rPr><w:b/><w:sz w:val="36"/></w:rPr></w:style></w:styles>',
    })
