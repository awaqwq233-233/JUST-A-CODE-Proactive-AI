"""开放任务能力注册表：schema、权限、恢复语义与产物检查共用定义。"""
from dataclasses import dataclass
import json
import re
import unicodedata

from .assistant import schema, text_spec
from .boundary import AgentRefused
from .office_output import table_artifact, docx_bytes
from .table_tools import checked_rows, load_tables, transform


@dataclass(frozen=True)
class Capability:
    """程序定义工具契约；模型不能登记新执行代码或变更权限。"""
    name: str
    description: str
    parameters: dict
    scope: str
    recovery: str
    postcondition: str

    def tool_schema(self):
        """生成与实际注册执行器一致的模型工具参数。"""
        return schema(self.name, self.description, self.parameters)


CAPABILITIES = (
    Capability('read_wechat_history', '在精确会话消息区域有限向上翻页；pages为1–6，不保证完整历史或时间范围。默认复用快照，refresh为true才重新读取。',
               {'chat': text_spec(), 'pages': {'type': 'integer'}, 'refresh': {'type': 'boolean'}},
               'explicit_wechat_chat', 'read_ui', 'exact_chat_and_overlap'),
    Capability('find_source', '在资料中查找字面关键词，返回段落及可继续读取的偏移。',
               {'source': text_spec(), 'term': text_spec(), 'offset': {'type': 'integer'}}, 'authorized_sources', 'read', 'observed_offsets'),
    Capability('load_table', '读取CSV/TSV/JSON或Office表格，table为空时返回表名；仅一张表则直接载入。',
               {'source': text_spec(), 'table': text_spec()}, 'authorized_sources', 'read', 'rectangular_rows'),
    Capability('transform_table', '程序数据运算，operation_json严格JSON。分组示例：{"op":"group","fields":["负责人"],"aggregate":"sum","value_field":"工时","result_field":"总工时"}。其他op：select/dedupe用fields；sort用fields/numeric/descending；convert用fields/type(number/text/date)；filter用field/operator(eq/ne/contains/gt/ge/lt/le/empty/not_empty)/value；join用fields和other表ID。其余other为空。',
               {'source': text_spec(), 'operation_json': text_spec(), 'other': text_spec()}, 'task_data', 'pure', 'computed_rows'),
    Capability('export_table', '将数据表 ID 的全部行原样导出到 .xlsx 或 .csv，不要逐行重抄。CSV 含 UTF-8 BOM，公式按文字保存。',
               {'source': text_spec(), 'name': text_spec()}, 'new_artifacts', 'private_draft', 'table_rows_match'),
    Capability('write_document', '生成可编辑中文Word报告，paragraphs_json为正文字符串数组。',
               {'name': text_spec(), 'title': text_spec(), 'paragraphs_json': text_spec()}, 'new_artifacts', 'private_draft', 'docx_readable'),
    Capability('write_presentation', '生成可编辑中文 .pptx。slides_json 为全稿数组，如 [{"title":"主题","points":["要点"]}]。'
               '含首页共 1–8 页，全文最多600字。每页标题不同且最多24字，正文1–4条，每条最多32字，不换行。',
               {'name': text_spec(), 'slides_json': text_spec()}, 'new_artifacts', 'private_draft', 'pptx_readable'),
    Capability('validate_result', '按任务验收要求检查当前产物与引用；返回需修正项，不结束任务。',
               {}, 'task_artifacts', 'read', 'acceptance_checks'),
    Capability('read_web_page', '读取实际搜索结果中的公开网址；不能读取内网或私有资料中的地址。',
               {'source': text_spec(), 'result_id': {'type': 'integer'}}, 'public_web', 'read', 'public_text_with_url'),
)
REGISTRY = {capability.name: capability for capability in CAPABILITIES}


def extension_schemas(tools):
    """按资料和任务域开放能力，私有任务无公网入口，表格和文档能力按需加载。"""
    selected = ['find_source', 'validate_result']
    task = unicodedata.normalize('NFKC', tools.task).casefold().replace(' ', '')
    if (re.search(r'表|数据|统计|去重|筛选|排序|汇总|excel|xlsx|csv', task)
            or any(path.suffix.lower() in {'.csv', '.tsv', '.json', '.xlsx', '.docx'} for path in tools.materials.paths.values())):
        selected += ['load_table', 'transform_table', 'export_table']
    if re.search(r'word|docx|文档|报告|味的', task):
        selected += ['write_document']
    if re.search(r'ppt|powerpoint|演示文稿|幻灯片', task):
        from .phone_delivery import required_files
        if '.pptx' in required_files(task):
            selected += ['write_presentation']
    if tools.allow_web:
        selected += ['read_web_page']
    return [REGISTRY[name].tool_schema() for name in selected]


def add_table(tools, title, table, inputs, operation=None):
    """保存程序结构化结果及来源，模型只获得编号、字段、行数和有界预览。"""
    table = checked_rows([table['headers']] + table['rows'])
    text = json.dumps(table, ensure_ascii=False)
    identifier = tools.materials.add(title, text, {'kind': 'table', 'inputs': inputs, 'operation': operation,
                                                 'row_count': len(table['rows'])})
    tools.materials.sources[identifier]['table'] = table
    return {'id': identifier, 'headers': table['headers'], 'row_count': len(table['rows']),
            'preview': table['rows'][:3], 'all_rows_saved': True}


def execute_extension(tools, name, args):
    """工具实现只引用已授权编号和固定操作；网页内容不可成为执行参数代码。"""
    if name == 'read_wechat_history':
        if re.search(r'从.{1,25}到|[0-9]{1,2}月[0-9]{1,2}日|昨天|今天|上周|本周|最近[0-9一二三四五六七八九十]+天', tools.task):
            raise AgentRefused('当前微信时间标签未可靠关联每条消息，无法验收指定时间范围；请提供带时间的导出或改为有限页快照')
        if not args['refresh']:
            prior = next((key for key, value in tools.materials.sources.items()
                          if value['provenance']['kind'] == 'wechat' and value['title'] == args['chat']), None)
            if prior:
                return tools._read(prior)
        from src.tools.wechat import read_wechat
        value = read_wechat(args['chat'], tools.task, tools.should_stop, pages=args['pages'])
        identifier = tools.materials.add(value['chat'], json.dumps(value['messages'], ensure_ascii=False),
            {'kind': 'wechat', 'scope': value['scope'], 'captured_at': value['captured_at'], 'complete_history': False})
        return tools._read(identifier)
    if name == 'find_source':
        source = args['source']
        tools.materials.read(source)
        text, term, start = tools.materials.sources[source]['text'], args['term'], args['offset']
        if not 1 <= len(term) <= 200 or type(start) is not int or start < 0:
            raise AgentRefused('查找词或偏移无效')
        matches = []
        while len(matches) < 5:
            index = text.find(term, start)
            if index < 0:
                break
            matches.append(tools._record_read(tools.materials.read(source, max(0, index - 80), 300)))
            start = index + len(term)
        return {'matches': matches, 'next_offset': start, 'has_more': text.find(term, start) >= 0}
    if name == 'load_table':
        tables = load_tables(tools.materials, args['source'])
        selected = args['table']
        if not selected:
            if len(tables) != 1:
                return {'tables': list(tables), 'instruction': '请选择精确表名再次调用'}
            selected = next(iter(tables))
        if selected not in tables:
            raise AgentRefused('表名不存在，可用表：' + '、'.join(tables))
        return add_table(tools, selected, checked_rows(tables[selected]), [args['source']], {'op': 'load', 'table': selected})
    if name == 'transform_table':
        source = tools.materials.sources[args['source']]
        if 'table' not in source:
            raise AgentRefused('须先用load_table获得数据表ID')
        other = tools.materials.sources.get(args['other'], {}).get('table') if args['other'] else None
        operation = json.loads(args['operation_json'])
        if not isinstance(operation, dict):
            raise AgentRefused('数据操作须为JSON对象')
        table = transform(source['table'], operation, other)
        return add_table(tools, '程序数据处理', table, [args['source']] + ([args['other']] if args['other'] else []), operation)
    if name == 'export_table':
        source = tools.materials.sources[args['source']]
        if 'table' not in source:
            raise AgentRefused('导出对象须为数据表ID')
        table = source['table']
        data, extension = table_artifact(args['name'], [table['headers']] + table['rows'])
        result = tools._stage(args['name'], data, extension)
        tools.record.setdefault('artifact_sources', {})[args['name']] = args['source']
        return {**result, 'row_count': len(table['rows']), 'columns': table['headers']}
    if name == 'write_document':
        from .phone_references import with_sources
        paragraphs = with_sources(tools, args['title'], json.loads(args['paragraphs_json']))
        return tools._stage(args['name'], docx_bytes(args['title'], paragraphs), 'docx')
    if name == 'write_presentation':
        from .presentation import stage_presentation
        return stage_presentation(tools, args['name'], args['slides_json'])
    if name == 'validate_result':
        from .verification import validate_artifacts
        return validate_artifacts(tools)
    if name == 'read_web_page':
        if not tools.allow_web:
            raise AgentRefused('私有资料任务不开放公网工具')
        source = tools.materials.sources[args['source']]
        if source['provenance']['kind'] != 'web':
            raise AgentRefused('只能继续读取实际搜索返回的网页')
        results = source['provenance'].get('results')
        if results is None:
            results = json.loads(source['text']).get('results', [])
        item = next((r for r in results if r['id'] == args['result_id']), None)
        if item is None:
            raise AgentRefused('搜索结果编号不存在')
        from src.tools.web_search import WebSearchClient
        client = tools.search_client or WebSearchClient()
        page = (client.read_article(item['index_url'], item['url'], tools.should_stop)
                if 'index_url' in item else client.read_page(item['url'], tools.should_stop))
        title, content = page.get('title') or item['title'], page['text']
        restricted = source['provenance'].get('period_query')
        if restricted:
            from src.tools.phone_research import dated_page
            from src.tools.search_period import subject_title
            title = subject_title(title)
            content = dated_page(restricted, title, content, page['truncated'])
            if not content:
                raise AgentRefused('此页没有与所查时段相符的完整正文，请换用同一时段的其他来源')
        identifier = tools.materials.add(title, content,
                                        {'kind': 'web_page', 'url': page['url'], 'retrieved_at': page['retrieved_at'],
                                         'result_id': args['result_id'],
                                         'date_metadata': page.get('date_metadata', {}), 'inputs': [args['source']],
                                         **({'period_query': restricted} if restricted else {}),
                                         'truncated': page['truncated']})
        return tools._read(identifier)
    raise AgentRefused('工具未注册')
