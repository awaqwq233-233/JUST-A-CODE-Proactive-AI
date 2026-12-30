"""工具交付验收与错误分类：程序证据优先，模型自述不是完成依据。"""
import io
import re
import zipfile
from xml.etree import ElementTree as ET

from .boundary import AgentRefused
from .materials import office_text
from .office_output import csv_projection, read_csv_artifact
from .phone_delivery import missing_files
from .summary_checks import inspect_summary
from .table_tools import office_tables, checked_rows


def classify_failure(error, name=''):
    """以已知异常类别和具体原因区分有限重试、补资料及参数修复。"""
    from src.tools.web_search import SearchError
    if isinstance(error, SearchError):
        return 'transient' if re.search(r'超时|网络|DNS|未取得', str(error)) else 'source_unavailable'
    if isinstance(error, (FileNotFoundError, PermissionError)) or re.search(r'权限|资料编号|未授权|资料已改变|会话|登录', str(error)):
        return 'needs_input'
    return 'repair_parameters'


def validate_criteria(criteria):
    """只接收可由程序验证的有限验收字段，不将模型文字当检查代码。"""
    allowed = {'required_columns', 'expected_rows', 'min_rows', 'required_files'}
    if not isinstance(criteria, dict) or set(criteria) - allowed:
        raise ValueError('验收条件只支持required_columns/expected_rows/min_rows/required_files')
    for key in ('expected_rows', 'min_rows'):
        if key in criteria and (type(criteria[key]) is not int or not 0 <= criteria[key] <= 10000):
            raise ValueError('验收行数须为0–10000整数')
    for key in ('required_columns', 'required_files'):
        if key in criteria and (not isinstance(criteria[key], list) or len(criteria[key]) > 40
                               or any(not isinstance(v, str) or not 1 <= len(v) <= 100 for v in criteria[key])):
            raise ValueError('验收字段须为有界字符串数组')
    return criteria


def artifact_tables(name, data):
    """只从待交付的实际字节回读，合计核对与结构检查使用相同的列和单元格。"""
    if name.casefold().endswith('.csv'):
        return {'数据': read_csv_artifact(data)}
    return {sheet: checked_rows(rows) for sheet, rows in office_tables(data, '.xlsx').items()}


def _summary_errors(summaries, answer):
    """每张新表分别检查合计行，口头总数只能与唯一一张含义明确的工作表比较。"""
    errors = [name + '：' + error for name, result in summaries if result
              for error in result.cell_errors()]
    if not errors and len(summaries) == 1 and summaries[0][1] and answer:
        errors.extend(summaries[0][1].answer_errors(answer))
    return errors


def check_phone_totals(tools, answer):
    """完成和部分交付在结束前都核对明细，允许模型在同一任务里修正原名草稿。"""
    if not getattr(tools, 'phone', False):
        return
    summaries = []
    for name, data in tools.artifacts.items():
        if not name.casefold().endswith(('.csv', '.xlsx')):
            continue
        if tools.record.get('artifact_sources', {}).get(name):
            # 原样导出的来源只核对完整性，不能要求模型替用户修改源表的口径。
            summaries.append((name, None))
            continue
        try:
            summaries.extend((name, inspect_summary(table, tools.task)) for table in artifact_tables(name, data).values())
        except (AgentRefused, ValueError, KeyError, OSError, ET.ParseError, zipfile.BadZipFile):
            raise AgentRefused('表格无法回读，请修正草稿后再提交') from None
    if errors := _summary_errors(summaries, answer):
        raise AgentRefused('；'.join(errors))


def validate_artifacts(tools):
    """真实打开每个产物并检查结构、字段、行数与数据来源，不宣称主观内容必然正确。"""
    errors, checks, summaries = [], [], []
    criteria = tools.record.get('acceptance', {})
    for name in criteria.get('required_files', []):
        if name not in tools.artifacts:
            errors.append('缺少文件：' + name)
    phone = getattr(tools, 'phone', False)
    if not phone or tools.record.get('source', {}).get('job') == 'assistant':
        formats = None if phone else {'.csv', '.xlsx', '.docx', '.pptx'}
        if missing := missing_files(tools.task, tools.artifacts, formats=formats):
            errors.append(missing)
    for name, data in tools.artifacts.items():
        try:
            if name.casefold().endswith(('.xlsx', '.csv')):
                is_csv = name.casefold().endswith('.csv')
                tables = artifact_tables(name, data)
                if not tables:
                    raise AgentRefused('表格没有工作表')
                for title, table in tables.items():
                    count = len(table['rows'])
                    if set(criteria.get('required_columns', [])) - set(table['headers']):
                        errors.append(name + '缺少要求的字段')
                    if 'expected_rows' in criteria and count != criteria['expected_rows']:
                        errors.append(name + f'行数为{count}，与要求不符')
                    if count < criteria.get('min_rows', 0):
                        errors.append(name + '行数不足')
                    source_id = tools.record.get('artifact_sources', {}).get(name)
                    if phone:
                        summaries.append((name, None if source_id else inspect_summary(table, tools.task)))
                    if source_id:
                        source = tools.materials.sources[source_id]['table']
                        if is_csv:
                            source = csv_projection(source)
                        if table != source:
                            errors.append(name + '与实际数据表内容不一致')
                    checks.append({'file': name, 'sheet': title, 'rows': count, 'columns': table['headers']})
            elif name.casefold().endswith('.pptx'):
                from .phone_delivery import requested_slide_count, required_files
                from .presentation import read_presentation
                if '.pptx' not in required_files(tools.task):
                    raise AgentRefused('未要求交付演示文稿')
                slides = read_presentation(data)
                expected = requested_slide_count(tools.task)
                if expected is not None and len(slides) != expected:
                    errors.append(name + f'包含{len(slides)}页，需要总共{expected}页')
                size = sum(len(page['title']) + sum(map(len, page['points'])) for page in slides)
                checks.append({'file': name, 'pages': len(slides), 'characters': size, 'readable': True})
            elif name.endswith('.docx'):
                text = office_text(data, '.docx')
                if not text.strip():
                    errors.append(name + '正文为空')
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    ET.fromstring(archive.read('word/styles.xml'))
                checks.append({'file': name, 'characters': len(text), 'readable': True})
            else:
                text = data.decode('utf-8', errors='strict')
                checks.append({'file': name, 'characters': len(text), 'readable': True})
        except (AgentRefused, ValueError, KeyError, OSError, ET.ParseError, zipfile.BadZipFile) as error:
            errors.append(name + '不可读取：' + str(error)[:160])
    if summaries:
        answer = (getattr(tools, 'finished', None) or {}).get('answer', '')
        errors.extend(_summary_errors(summaries, answer))
    from .action_tools import verify_actions
    action_errors, action_checks = verify_actions(tools)
    errors.extend(action_errors)
    checks.extend(action_checks)
    return {'passed': not errors, 'errors': errors, 'checks': checks,
            'scope': '程序核验结构、字段、计数和来源；主观内容仍须对照任务审阅'}
