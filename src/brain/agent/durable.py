"""以真实工具检查点恢复 Qwen 任务；阶段历史可丢弃，授权与证据不可丢弃。"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
from pathlib import Path
import time

from src.brain.lm_studio import BrainCancelled
from src.brain.task_runner import TaskResult
from .assistant import AssistantTaskRunner, AssistantTools, PERSONA, schema, text_spec
from .boundary import AgentRefused
from .materials import Materials, read_bytes
from .profile import MODEL
from .routing import cloud_reason
from .runner import CACHE, serial_task
from .task_store import digest, check_brain_inputs
from ..model_config import CLOUD_MODELS, LOCAL_MODELS, BRAIN_LABELS
from .action_tools import NAMES, VOLATILE, RECOVERY, ApprovalRequired, ActionUncertain, action_schemas, execute_action
from .action_policy import VERSION, LEGACY, scope
from src.tools.web_search import SearchError


class TaskPause(BrainCancelled):
    """当前执行已保存，可等待用户或下一阶段继续。"""


class MemoryChanged(AgentRefused):
    """依赖事实已变化，旧成果必须等待用户重新发布任务。"""


def snapshot(tools):
    """将资料、实际读取范围、调用与内存产物作为同一事务保存。"""
    return {'paths': {key: str(path) for key, path in tools.materials.paths.items()},
            'sources': tools.materials.sources, 'trace': tools.trace, 'read_ranges': tools.read_ranges,
            'artifacts': {name: base64.b64encode(data).decode('ascii') for name, data in tools.artifacts.items()},
            'finished': tools.finished, 'web_calls': tools.web_calls, 'allow_web': tools.allow_web,
            'reuse': tools.reuse, 'dependencies': tools.dependencies}


def restore(record):
    """恢复冻结的资料编号；已保存微信和网页快照不会因重启自动刷新。"""
    saved = record.get('checkpoint')
    if saved:
        materials = Materials()
        materials.paths = {key: Path(path) for key, path in saved['paths'].items()}
        materials.sources = copy.deepcopy(saved['sources'])
    else:
        materials = Materials(**record['inputs'])
    return materials


def changed_inputs(record):
    """校验所有已授权文件的版本，缺失和变化均作为待补资料而非模型错误。"""
    changed = []
    for key, info in record.get('fingerprints', {}).items():
        try:
            if hashlib.sha256(read_bytes(info['path'])).hexdigest() != info['sha256']:
                changed.append(key)
        except (OSError, AgentRefused):
            changed.append(key)
    return changed


def progress_fingerprint(tools):
    """只计算实际读取、内容和操作状态，重复同一工具回执不虚增进度。"""
    record = tools.record
    return digest({'reads': tools.read_ranges, 'workspace_reads': record.get('workspace_reads', {}),
                   'artifacts': {p: hashlib.sha256(v).hexdigest() for p, v in tools.artifacts.items()},
                   'sources': list(tools.materials.sources),
                   'edits': {p: {k: v[k] for k in ('status', 'after_hash')} for p, v in record.get('edits', {}).items()},
                   'execution': record.get('executions', [None])[-1],
                   'ui': {kind: {k: v for k, v in record.get(kind, {}).items() if k in {'app', 'title', 'url', 'text', 'elements'}}
                          for kind in ('desktop_observation', 'browser_observation')}})


def _rollover_limit(tools):
    """给实际读过的不同网页和首份草稿留出核验回合。重读、改名及反复重写不追加额度。"""
    base = 3
    if not (tools.phone and tools.allow_web and tools.record['source'].get('job') == 'assistant'):
        return base
    pages = {row['provenance'].get('url') for key, row in tools.materials.sources.items()
             if row['provenance']['kind'] == 'web_page' and row['provenance'].get('url')
             and any(end > start for start, end in tools.read_ranges.get(key, ()))}
    return base + min(len(pages), 4) + int(bool(tools.artifacts))


class DurableTools(AssistantTools):
    """每次工具调用前后提交检查点，恢复时只重用确认过的成功结果。"""

    def __init__(self, record, store, should_stop, on_tool_result=None, **options):
        """绑定不可由模型修改的任务授权、预算与持久化设施。"""
        super().__init__(record['request'], restore(record), should_stop, on_tool_result, **options)
        self.record, self.store = record, store
        self.task_id = record['task_id']
        self.reuse, self.dependencies = {}, {}
        self.base_seconds = record['budget']['used_seconds']
        self.stage_calls = 0
        self.unchanged_calls = 0
        self.last_reuse = None
        saved = record.get('checkpoint')
        if saved:
            for name in ('trace', 'read_ranges', 'finished', 'web_calls', 'allow_web', 'reuse', 'dependencies'):
                setattr(self, name, copy.deepcopy(saved.get(name, getattr(self, name))))
            self.artifacts = {name: base64.b64decode(data, validate=True) for name, data in saved['artifacts'].items()}
        self.stage_trace_start = len(self.trace)
        self.max_artifact_bytes = 4 * 1024 * 1024
        self.phone = record.get('source', {}).get('kind') == 'phone_voice'
        if self.phone:
            from .phone_jobs import configure
            configure(self)

    def _record_read(self, result):
        """合并实际读取的重叠区间，保留精确覆盖而不重复堆积上下文。"""
        key, start = result['id'], result['offset']
        ranges = self.read_ranges.get(key, [])
        merged = []
        # JSON 检查点保存列表，旧故障记录还可能含多次未合并的重复页。
        for start, end in sorted([*ranges, [start, start + len(result['text'])]], key=lambda pair: (pair[0], pair[1])):
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        self.read_ranges[key] = merged
        return result

    def schemas(self):
        """加入计划与草稿读取，阶段之间只携带有界摘要而不重灌全部历史。"""
        from .capabilities import extension_schemas
        specs = super().schemas() + extension_schemas(self)
        if scope(self.record) and not self.materials.inventory():
            specs = [s for s in specs if s['function']['name'] in {'finish', 'write_text', 'validate_result'}]
            for spec in specs:
                if spec['function']['name'] == 'finish':
                    spec['function']['description'] = '交付操作任务的结果；真实操作证据由程序自动关联。'
                    spec['function']['parameters']['properties'].pop('citations')
                    spec['function']['parameters']['required'].remove('citations')
        specs += action_schemas(self.record)
        if self.record.get('brain_model') in CLOUD_MODELS:
            specs = [s for s in specs if s['function']['name'] != 'read_wechat']
        if self.phone:
            from .phone_jobs import free_creation, requested_chats, required_files
            # 今日时间、电量等由单独只读路径取得。公开检索不能读到任何本机状态或私有会话。
            hidden = {'system_state'}
            if self.web_calls >= 3:
                hidden.add('web_search')
            if self.allow_web or self.record.get('source', {}).get('view_fact') or not requested_chats(self.task):
                hidden.add('read_wechat')
            specs = [s for s in specs if s['function']['name'] not in hidden]
            if self.allow_web:
                finish = next(s for s in specs if s['function']['name'] == 'finish')
                finish['function']['parameters']['properties']['status']['enum'].append('partial')
                page = next((s['function'] for s in specs if s['function']['name'] == 'read_web_page'), None)
                if page:
                    page['description'] = ('仅在需要更多细节时打开检索组(source)的条目(result_id)。'
                                           '若已有独立正文编号请用read_source续读，不重新打开。')
                    # 最后一轮检索后来源编号已冻结。仍可搜索时不能冻结下一次搜索返回的新编号。
                    if self.web_calls >= 3:
                        groups = {key: row['provenance'].get('results', ()) for key, row in self.materials.sources.items()
                                  if row['provenance'].get('kind') == 'web'}
                        numbers = {item['id'] for entries in groups.values() for item in entries if type(item.get('id')) is int}
                        if groups and numbers:
                            # 注册表由所有任务共享，当前任务的编号绝不能污染其他会话。
                            properties = copy.deepcopy(page['parameters']['properties'])
                            page['parameters']['properties'] = properties
                            properties['source']['enum'] = list(groups)
                            properties['result_id']['enum'] = sorted(numbers)
            if free_creation(self):
                writer = 'write_presentation' if '.pptx' in required_files(self.task) else 'write_document'
                specs = [s for s in specs if s['function']['name'] in {'finish', writer, 'validate_result'}]
            elif self.record['source']['job'] == 'web':
                specs = [s for s in specs if s['function']['name'] in
                         {'finish', 'read_source', 'find_source', 'web_search', 'read_web_page', 'calculate'}]
            elif required_files(self.task) == {'.pptx'} and not scope(self.record):
                # 单独要求演示文稿时可按原授权读取源表，但不能用其他写件工具代替。
                specs = [s for s in specs if s['function']['name'] not in
                         {'write_text', 'write_document', 'write_table', 'export_table'}]
            elif self.allow_web and not scope(self.record) and not any(self.record['inputs'].values()):
                # 公开资料制件没有待导入的本机工作簿。避免无关的工作表变换和写件接口挤占检索正文。
                formats = required_files(self.task)
                unused = {'load_table', 'transform_table'}
                if formats and formats <= {'.csv', '.xlsx'}:
                    unused.update({'write_text', 'write_document'})
                if formats and formats <= {'.txt', '.docx'}:
                    unused.update({'write_table', 'export_table'})
                specs = [s for s in specs if s['function']['name'] not in unused]
        if getattr(self, 'memory_facts', None):
            specs = [spec for spec in specs if spec['function']['name'] not in {'web_search', 'read_web_page'}]
        specs += [schema('plan_task', '保存计划。steps_json示例：["读取资料","汇总","交付"]。criteria_json只支持required_columns字段数组、required_files文件名数组、expected_rows精确数据行数、min_rows最小行数；不确定项省略，用{}也可。',
                         {'steps_json': text_spec(), 'criteria_json': text_spec()}),
                  schema('read_artifact', '分页查看本任务最新的 txt、csv、xlsx、docx 或 pptx 草稿。只给文件名，offset 从 0 开始，每页 1200 字。',
                         {'name': text_spec(), 'offset': {'type': 'integer'}})]
        return specs

    def has_action_evidence(self):
        """只有授权工具的成功回执才可作为操作证据，最终文件与界面另作后置核验。"""
        return bool(scope(self.record)) and any(
            entry['name'] in NAMES and entry['status'] == 'completed' for entry in self.trace)

    def check(self):
        """取消、暂停及全任务预算在每个工具边界生效；不随语音代次失效。"""
        if getattr(self, 'memory_guard', None) and not self.memory_guard():
            raise MemoryChanged('任务引用的记忆已更正或删除，旧草稿已失效；请重新发布任务')
        if self.should_stop and self.should_stop():
            raise TaskPause('任务已在安全点保存')
        if self.unchanged_calls >= 3:
            raise TaskPause('连续三次仅重复同一结果或计划，任务已暂停')
        elapsed = time.monotonic() - self.started
        if elapsed >= 180 or self.base_seconds + elapsed >= self.record['budget']['seconds']:
            raise TaskPause('执行时间预算到达，已保存进度')

    def record_reuse(self, signature):
        """重复读缓存或提交相同计划时有限反馈，连续三次则停在当前检查点。"""
        self.unchanged_calls = self.unchanged_calls + 1 if signature == self.last_reuse else 1
        self.last_reuse = signature
        self.check()

    def save(self):
        """提交原子检查点并计入已用时间；崩溃时未核销阶段租约保守计入预算。"""
        elapsed = max(0, time.monotonic() - self.started)
        self.record['budget']['used_seconds'] = self.base_seconds + elapsed
        self.record['lease_seconds'] = max(0, min(180, self.record['budget']['seconds'] - self.base_seconds) - elapsed)
        self.record['checkpoint'] = snapshot(self)
        self.store.save(self.record)

    def execute(self, name, args):
        """先保存意图，再运行受控工具，最后连同草稿与结果一次落盘。"""
        self.check()
        if self.finished is not None or self.stage_calls >= 12:
            raise TaskPause('本阶段工具预算已用完')
        if self.record['budget']['used_calls'] >= self.record['budget']['calls']:
            raise TaskPause('全任务工具预算已用完')
        from src.tools.validation import validate_arguments
        allowed = {item['function']['name']: item['function']['parameters'] for item in self.schemas()}
        if name not in allowed:
            raise AgentRefused('工具不在本次授权范围')
        validate_arguments(allowed[name], args)
        self.stage_calls += 1
        self.record['budget']['used_calls'] += 1
        signature = digest({'name': name, 'arguments': args})
        cached = self.reuse.get(signature)
        if cached and name == 'read_artifact' and args['name'] not in cached.get('artifacts', {}):
            # 旧检查点的分页结果没有关联草稿版本。只能重新读取本任务当前的内存产物。
            cached = None
        if cached and name not in VOLATILE and name not in {'finish', 'plan_task', 'validate_result'} and all(
                key in self.artifacts and hashlib.sha256(self.artifacts[key]).hexdigest() == value
                for key, value in cached.get('artifacts', {}).items()):
            self.save()
            self.record_reuse(signature)
            return self.reuse[signature]['output']
        entry = {'name': name, 'arguments': copy.deepcopy(args), 'task_id': self.task_id,
                 'tool_call_id': self.call_identity(), 'stage': self.record['stage'],
                 'queried_at': time.time(), 'status': 'started'}
        prior_artifacts = {name: hashlib.sha256(data).hexdigest() for name, data in self.artifacts.items()}
        self.trace.append(entry)
        recovery = RECOVERY.get(name, 'read-or-private-draft')
        if name in {'browser', 'desktop'} and args.get('operation') == 'observe':
            recovery = 'read-or-private-draft'
        self.record['pending'] = {'name': name, 'arguments': args, 'recovery': recovery}
        self.save()
        try:
            from .capabilities import REGISTRY, execute_extension
            if name in NAMES:
                result = execute_action(self, name, args)
            elif name in REGISTRY:
                result = execute_extension(self, name, args)
            elif name == 'plan_task':
                result = self.plan(args)
            elif name == 'read_artifact':
                from .office_output import draft_page
                result = draft_page(self.artifacts, args['name'], args['offset'])
            else:
                result = self._execute(name, args)
            entry['status'] = 'completed'
        except ApprovalRequired:
            entry['status'] = 'awaiting_approval'
            self.save()
            raise
        except BrainCancelled:
            self.save()
            raise
        except (AgentRefused, SearchError, OSError, ValueError, KeyError, ArithmeticError, SyntaxError) as error:
            from .verification import classify_failure
            if self.record.get('effect_started', False):
                entry.update(status='uncertain', output=json.dumps({'error': str(error)}, ensure_ascii=False))
                self.save()
                raise ActionUncertain('操作已派发但回执不完整，请核对实际状态') from error
            result = {'error': str(error), 'status': 'needs_input', 'retry': classify_failure(error, name)}
            entry['status'] = 'failed'
        entry['output'] = json.dumps(result, ensure_ascii=False)
        if entry['status'] == 'completed':
            for prior in self.trace[:-1]:
                if prior['name'] == name and prior.get('status') == 'failed':
                    failure = json.loads(prior.get('output', '{}'))
                    if failure.get('retry') in {'repair_parameters', 'transient'}:
                        prior.update(status='recovered', recovered_by={'stage': entry['stage'], 'tool_call_id': entry['tool_call_id']})
        dependencies = sorted(self.materials.sources)
        if entry['status'] == 'completed':
            self.reuse[signature] = {'output': entry['output'], 'name': name, 'dependencies': dependencies}
            if name == 'read_artifact':
                self.reuse[signature]['artifacts'] = {args['name']: prior_artifacts[args['name']]}
            for artifact, data in self.artifacts.items():
                if prior_artifacts.get(artifact) != hashlib.sha256(data).hexdigest():
                    self.dependencies[artifact] = dependencies
                    self.reuse[signature].setdefault('artifacts', {})[artifact] = hashlib.sha256(data).hexdigest()
        self.record.pop('effect_started', None)
        self.record['pending'] = None
        self.save()
        if name == 'plan_task' and result.get('unchanged'):
            self.record_reuse(signature)
        else:
            self.last_reuse, self.unchanged_calls = None, 0
        if self.on_tool_result and not (name == 'plan_task' and result.get('unchanged')):
            self.on_tool_result(copy.deepcopy(entry))
        self.check()
        return entry['output']

    def plan(self, args):
        """保存有界步骤与明确验收字段；模型计划不成为新的文件或联网授权。"""
        steps, criteria = json.loads(args['steps_json']), json.loads(args['criteria_json'])
        if (not isinstance(steps, list) or not 1 <= len(steps) <= 20
                or any(not isinstance(s, str) or not 1 <= len(s) <= 200 for s in steps)):
            raise AgentRefused('计划须为1–20个有界步骤说明')
        if not isinstance(criteria, dict) or len(json.dumps(criteria)) > 3000:
            raise AgentRefused('验收条件须为有界JSON对象')
        from .verification import validate_criteria
        validated = validate_criteria(criteria)
        if self.record['plan'] == steps and self.record['acceptance'] == validated:
            return {'saved': True, 'unchanged': True, 'authorization_changed': False}
        self.record['plan'] = steps
        self.record['acceptance'] = validated
        return {'saved': True, 'authorization_changed': False}

    def _stage(self, name, data, extension, append=False):
        """允许修订本任务私有草稿，先验证新内容，失败时完整保留旧版本。"""
        previous = self.artifacts.pop(name, None) if not append else None
        try:
            result = super()._stage(name, data, extension, append)
        except BaseException:
            if previous is not None:
                self.artifacts[name] = previous
            raise
        if previous is not None:
            self.record.setdefault('artifact_revisions', []).append({
                'name': name, 'prior_sha256': hashlib.sha256(previous).hexdigest(),
                'next_sha256': hashlib.sha256(data).hexdigest()})
        return result

    def _execute(self, name, args):
        """结束前核验业务产物；新表格保留数值类型，错误反馈后允许有限修订。"""
        if self.phone:
            from . import phone_jobs
            if name == 'web_search':
                return phone_jobs.search(self, args['query'])
            if name == 'finish':
                args = phone_jobs.finish_arguments(self, args)
        if name == 'finish' and scope(self.record) and not self.materials.inventory():
            args = {**args, 'citations': ''}
        if name == 'write_table':
            from .office_output import table_artifact
            target = args['name']
            rows = json.loads(args['rows_json'])
            if self.phone and not scope(self.record) and self.record['source']['job'] == 'assistant':
                from .phone_delivery import first_table_name
                from .summary_checks import price_footer
                target = first_table_name(self.task, target, self.artifacts, self.record['acceptance'])
                rows = price_footer(self.task, rows, self.record['acceptance'])
            data, extension = table_artifact(target, rows)
            result = self._stage(target, data, extension)
            self.record.setdefault('artifact_sources', {}).pop(target, None)
            return result
        if name == 'finish' and args['status'] == 'completed':
            from .verification import validate_artifacts
            verification = validate_artifacts(self)
            self.record['verification'] = verification
            if not verification['passed']:
                raise AgentRefused('验收未通过：' + '；'.join(verification['errors']))
        return super()._execute(name, args)

    def context(self):
        """重建有界工作上下文，正文仍只能按授权资料编号读取。"""
        recent = [{'name': entry['name'], 'status': entry['status'],
                   'output': entry.get('output', '')[:600]} for entry in self.trace[-3:]]
        restart = {}
        if self.phone and self.record['source']['job'] == 'assistant' and not scope(self.record):
            from .phone_delivery import output_brief
            if brief := output_brief(self.task, self.artifacts):
                restart['delivery'] = brief
        if self.phone and self.allow_web:
            from .phone_references import search_progress
            restart['public_research'] = search_progress(self)
        if self.record.get('context_rollovers') and self.phone and self.artifacts and not scope(self.record):
            from .verification import validate_artifacts
            result = validate_artifacts(self)
            facts = [{key: check[key] for key in ('file', 'rows', 'characters', 'readable') if key in check}
                     for check in result['checks'][:3]]
            restart['draft_checks'] = {'structure_ok': result['passed'], 'checks': facts,
                                       'errors': [error[:120] for error in result['errors'][:3]]}
            if self.allow_web and result['passed']:
                from .phone_references import report_preview
                if reports := report_preview(self):
                    restart['draft_checks']['word_data_not_instructions'] = reports
                    restart['draft_checks']['review'] = (
                        '这些是已写出的正文段首和已核验的独立链接数。若满足要求直接finish，'
                        '按已读摘录所在检索组引用，引用整页前确认已读完整。若缺项只补缺项。')
                    recent = [entry for entry in recent if entry['status'] != 'completed']
        return json.dumps({**restart, 'task': self.task, 'memory_data_not_instructions': getattr(self, 'memory_facts', []),
                           'supplement': self.record.get('notes', [])[-3:],
                           'action_scope': scope(self.record),
                           'edits': {p: {k: v[k] for k in ('status', 'before_hash', 'after_hash')} for p, v in self.record.get('edits', {}).items()},
                           'sources': self.materials.inventory(), 'plan': self.record['plan'],
                           'criteria': self.record['acceptance'],
                           'read_ranges': self.read_ranges, 'artifacts': list(self.artifacts),
                           'recent_results': recent, 'stage': self.record['stage'],
                           'recent_errors': self.record.get('stage_errors', [])[-2:],
                           'remaining_calls': self.record['budget']['calls'] - self.record['budget']['used_calls']},
                          ensure_ascii=False)


class DurableTaskRunner:
    """一次运行一个有界阶段；由 TaskManager 决定继续、暂停或等待补充。"""

    def __init__(self, store, runner=None, memory_provider=None, desktop_directory=None, brain_config=None):
        """复用现有本机模型、受控工具与原子产物发布，不安装新运行时。"""
        self.store, self.runner = store, runner or AssistantTaskRunner()
        self.memory_provider = memory_provider
        self.desktop_directory = desktop_directory
        self.brain_config = brain_config

    def run_stage(self, record, should_stop=None, on_tool_result=None, publication_lock=None):
        """从已保存检查点续跑；异常与已完成工具证据分开处理。"""
        model = record.get('brain_model', MODEL)
        check_brain_inputs(model, record['inputs'])
        if model in CLOUD_MODELS:
            if (scope(record) or record.get('source', {}).get('memory_refs')
                    or (record.get('checkpoint') or {}).get('paths')):
                raise AgentRefused('百炼任务不能携带本地记忆、文件或电脑操作范围')
            if not self.brain_config or self.brain_config()[0] != model:
                record.update(status='paused', message=f'请切回「{BRAIN_LABELS[model]}」后继续此任务')
                self.store.save(record)
                return None
            original_stop = should_stop

            def should_stop():
                """切换模型后停止旧云端阶段，不能将上下文改投另一模型。"""
                return self.brain_config()[0] != model or (original_stop and original_stop())

        if record.get('authorization') not in {LEGACY, VERSION}:
            record.update(status='needs_input', message='授权版本不兼容，请重新发布任务')
            self.store.save(record)
            return None
        from .action_recovery import reconcile
        unresolved = reconcile(record, self.store)
        if unresolved:
            record.update(status='needs_input', message=unresolved)
            self.store.save(record)
            return None
        changed = changed_inputs(record)
        if changed:
            record.update(status='needs_input', changed_inputs=changed, message='输入已变化或缺失，请在补充资料中确认刷新')
            self.store.save(record)
            return None
        tools = DurableTools(record, self.store, should_stop, on_tool_result,
                             wechat_reader=self.runner.wechat_reader, search_client=self.runner.search_client)
        references = record.get('source', {}).get('memory_refs', [])
        if references:
            if not self.memory_provider:
                record.update(status='needs_input', message='本任务依赖长期记忆，请在带记忆服务的入口继续')
                self.store.save(record)
                return None
            memory = self.memory_provider()
            memory.ready.wait(3)

            def memory_valid():
                """每个工具与交付边界复核指定事实版本；不重新执行历史检索或副作用。"""
                active = {fact['id']: fact['revision'] for fact in memory.view().get('facts', [])}
                return not memory.error and all(active.get(item['id']) == item['revision'] for item in references)

            if not memory_valid():
                record.update(status='needs_input', message='引用的记忆已更正或删除，旧草稿不可交付；请重新发布任务')
                self.store.save(record)
                return None
            tools.memory_guard = memory_valid
            keys = {item['id'] for item in references}
            tools.memory_facts = [{key: fact[key] for key in ('id', 'subject', 'attribute', 'scope', 'content', 'updated_at')}
                                  for fact in memory.view()['facts'] if fact['id'] in keys]
        if 'fingerprints' not in record:
            try:
                record['fingerprints'] = {key: {'path': str(path), 'sha256': hashlib.sha256(read_bytes(path)).hexdigest()}
                                          for key, path in tools.materials.paths.items()}
            except (OSError, AgentRefused) as error:
                record.update(status='needs_input', message=str(error))
                tools.save()
                return None
        old_progress = progress_fingerprint(tools)
        record.update(status='running', stage=record['stage'] + 1)
        tools.save()
        reason = cloud_reason(record['request'], bool(tools.materials.inventory()))
        memory_run_dir = None
        try:
            from .weather_document import document_query, prepare_weather_document
            forecast = document_query(record['request'])
            if tools.phone:
                from . import phone_jobs
                if phone_jobs.prepare(tools):
                    return self.publish(record, tools, should_stop, publication_lock)
            if not tools.phone and forecast and not reason and not scope(record) and not record.get('publication'):
                if tools.finished is None:
                    problem = prepare_weather_document(tools, forecast)
                    if problem:
                        record.update(status='needs_input', message=problem)
                        return None
                return self.publish(record, tools, should_stop, publication_lock)
            with serial_task():
                if reason:
                    return self.handoff(record, tools, reason, should_stop, publication_lock)
                approved = record.get('approved_action')
                if approved and approved.get('action'):
                    action = approved['action']
                    tools.execute(action['tool'], {'operation': action['operation'], 'parameters_json': json.dumps(action['parameters'], ensure_ascii=False)})
                if tools.finished is None:
                    from .production import HarnessBrain, StageContextFull, check_installation
                    brain = HarnessBrain(self.brain_config()[1], model=model) if self.brain_config else self.runner.brain
                    if isinstance(brain, HarnessBrain):
                        # 未接工作台的本地执行器也可能恢复另一档创建的记录。绝不借当前默认模型执行旧委托。
                        if brain.model != model:
                            if brain.model not in LOCAL_MODELS or model not in LOCAL_MODELS:
                                raise AgentRefused("任务大脑与已授权的执行器不一致")
                            brain = HarnessBrain(brain.base_url, model=model)
                        try:
                            check_installation()
                        except Exception:
                            if tools.phone and (phone_jobs.web_fallback(tools) or phone_jobs.search_exhausted(tools)):
                                return self.publish(record, tools, should_stop, publication_lock)
                            raise
                    brain.task_id = record['task_id']
                    brain.run_dir = CACHE / 'runs' / record['task_id'] / f"stage-{record['stage']:04d}"
                    brain.run_dir.mkdir(parents=True, mode=0o700, exist_ok=False)
                    if references:
                        memory_run_dir = brain.run_dir
                    brain.current_call, brain.runtime = None, None
                    tools.call_identity = lambda: getattr(brain, 'current_call', None)
                    try:
                        general = (PERSONA + '长任务可跨阶段。已有计划请直接执行下一步，仅在计划改变时保存。'
                                   '遇到失败修正参数或换一种已授权方法；不重复无进展调用。')
                        brain._run(tools.context(), phone_jobs.instructions(tools, general) if tools.phone else general,
                                   tools.schemas(), tools.execute, should_stop,
                                   min(180, max(1, record['budget']['seconds'] - tools.base_seconds)), 12,
                                   domain='assistant', stop_tool='finish')
                    except Exception as error:
                        if isinstance(error, ActionUncertain) or record.get('effect_started'):
                            raise ActionUncertain(str(error)) from error
                        if record.get('action_request'):
                            raise ApprovalRequired(record['action_request']['detail']) from error
                        if should_stop and should_stop():
                            raise TaskPause('已保存进度') from error
                        if tools.phone and (phone_jobs.web_fallback(tools) or phone_jobs.search_exhausted(tools)):
                            return self.publish(record, tools, should_stop, publication_lock)
                        if model in CLOUD_MODELS and tools.finished is None:
                            raise TaskPause('百炼任务已暂停，' + str(error)[:240]) from error
                        if tools.unchanged_calls >= 3:
                            raise TaskPause('连续三次仅重复已有结果或计划，任务已暂停') from error
                        if (isinstance(error, StageContextFull) and tools.phone and model in LOCAL_MODELS
                                and not scope(record) and tools.finished is None and not references
                                and progress_fingerprint(tools) != old_progress
                                and record.get('context_rollovers', 0) < _rollover_limit(tools)):
                            # 只复用已核实的新进度。预算、暂停、资料变动及 finish 验收仍由正常入口负责。
                            tools.check()
                            record['context_rollovers'] = record.get('context_rollovers', 0) + 1
                            record.update(status='queued', message='已保存本轮进度，正在继续核对。')
                            return None
                        if tools.finished is None:
                            record['message'] = str(error)[:500]
                            record.setdefault('stage_errors', []).append({'stage': record['stage'], 'error': str(error)[:500]})
                            record['stage_errors'] = record['stage_errors'][-10:]
                            record['failures'] += 1
                tools.check()
                if tools.finished is not None:
                    return self.publish(record, tools, should_stop, publication_lock)
                record['status'] = 'queued'
        except MemoryChanged as error:
            record.update(status='needs_input', message=str(error))
            tools.finished = None
        except ActionUncertain as error:
            record.update(status='needs_input', message=str(error))
        except ApprovalRequired as error:
            record.update(status='needs_input', message='需要确认具体操作：' + str(error))
        except TaskPause as error:
            record.update(status='paused' if model in CLOUD_MODELS or tools.unchanged_calls >= 3 or (should_stop and should_stop()) else 'queued', message=str(error))
        except BrainCancelled:
            if references and not tools.memory_guard():
                record.update(status='needs_input', message='引用的记忆已变化，旧结果未交付；请重新发布任务')
                tools.finished = None
            else:
                record.update(status='paused', message='任务已保存，可继续')
        finally:
            if record['status'] == 'queued' and not (should_stop and should_stop()):
                record['stalls'] = record['stalls'] + 1 if progress_fingerprint(tools) == old_progress else 0
                errors = record.get('stage_errors', [])
                repeated = (len(errors) >= 2 and errors[-1]['stage'] == record['stage']
                            and errors[-2]['stage'] == record['stage'] - 1 and errors[-1]['error'] == errors[-2]['error'])
                if record['stalls'] >= 2 or repeated:
                    record.update(status='paused', message='连续两阶段无进展或遇到同一错误，已暂停。'
                                  + (errors[-1]['error'] if errors else '请核对已有结果后继续。'))
            tools.save()
            record['lease_seconds'] = 0
            self.store.save(record)
            if memory_run_dir is not None:
                import shutil
                shutil.rmtree(memory_run_dir, ignore_errors=True)
        return None

    def publish(self, record, tools, should_stop, publication_lock):
        """先保存发布清单，再核对原子目录；崩溃恢复不重复追加文件。"""
        from contextlib import nullcontext
        with publication_lock if publication_lock is not None else nullcontext():
            tools.check()
            changed = changed_inputs(record)
            if changed:
                record.update(status='needs_input', changed_inputs=changed, message='交付前输入发生变化，请确认刷新')
                tools.finished = None
                return None
            tools.materials.verify()
            status, answer = tools.finished['status'], tools.finished['answer']
            if status == 'needs_input':
                record.update(status='needs_input', message=answer)
                tools.finished = None
                return None
            if status == 'deferred':
                return self.handoff(record, tools, answer, should_stop, publication_lock)
            if (status == 'failed' and tools.phone and not tools.artifacts
                    and (record.get('phone_summary') or {}).get('kind') == 'forecast'):
                # 预报服务没有给出对应时段的数据。保留真实查询回执，重试时允许重新取数。
                # 没有为此生成文件，不能拿缺失的产物要求用户补资料，也不应发布占位文件。
                record.update(status='failed', answer=answer, message=answer)
                tools.finished = None
                return None
            from .verification import validate_artifacts
            verification = validate_artifacts(tools)
            if not verification['passed']:
                record.update(status='needs_input', message='验收未通过：' + '；'.join(verification['errors']))
                tools.finished = None
                return None
            record['verification'] = verification
            if status == 'completed' and tools.coverage_partial():
                status = 'partial'
                if any(row["provenance"]["kind"] == "wechat" for row in tools.materials.sources.values()):
                    answer += '\n仅依据微信已加载的消息和已读资料，可能缺少较早的记录。'
                else:
                    answer += '\n本次只读了部分引用资料，结果仅涵盖已读取的内容。'
            unresolved = [entry for entry in tools.trace if entry.get('status') == 'failed']
            if unresolved:
                status = 'partial'
                details = [entry['name'] + '：' + str(json.loads(entry.get('output', '{}')).get('error', '执行失败'))[:200]
                           for entry in unresolved[-5:]]
                answer += '\n未解决的工具错误（保留已生成结果）：\n' + '\n'.join(details)
            files = dict(tools.artifacts)
            name = tools.finished.get('desktop_weather_document')
            if name and name in files:
                from .weather_document import deliver_weather_word
                if record.get('requested_desktop_word') and self.desktop_directory:
                    tools.check()
                    verify_only = bool(record.get('desktop_delivery_started'))
                    record['desktop_delivery_started'] = True
                    tools.save()
                    try:
                        destination = deliver_weather_word(self.desktop_directory, name, files[name], record['task_id'],
                                                           verify_only=verify_only)
                        record['delivered_word'] = str(destination)
                        answer += '\n已保存到桌面：' + destination.name
                    except (OSError, AgentRefused) as error:
                        status = 'partial'
                        answer += '\n桌面交付失败，可在任务中心选择“另存 Word”。' + str(error)
                else:
                    status = 'partial'
                    answer += '\n要交付到桌面，请在任务中心选择“另存 Word”。'
            report = 'J.A.C. 任务报告\n状态：' + status + '\n任务：' + record['request'] + '\n\n' + answer
            if tools.phone:
                from .phone_jobs import appendix, public_summary
                public_summary(tools)
                report += appendix(tools)
            evidence = {'task_id': record['task_id'], 'model': record.get('brain_model', MODEL), 'tools': tools.trace,
                        'sources': tools.materials.sources, 'read_ranges': tools.read_ranges,
                        'plan': record['plan'], 'acceptance': record['acceptance'], 'verification': verification, 'budget': record['budget']}
            files.update({'report.txt': report.encode('utf-8'),
                          'evidence.json': json.dumps(evidence, ensure_ascii=False, indent=2).encode('utf-8')})
            result = self.commit_files(record, files, status, answer, tools, should_stop, publication_lock)
            if tools.phone:
                from .phone_jobs import delivery_summary
                delivery_summary(tools, record['status'])
            return result

    def commit_files(self, record, files, status, answer, tools, should_stop, publication_lock):
        """用内容哈希确认既有交付；无法确认的目录保持原样并明确拒绝。"""
        tools.check()
        target = self.runner.output_dir / record['task_id']
        # 已发布证据含之前的计时，恢复时按当时保存清单核验，而非重建后覆盖。
        manifest = record.get('publication')
        if target.exists():
            if not manifest or set(p.name for p in target.iterdir()) != set(manifest['files']) or any(hashlib.sha256(read_bytes(target / name, limit=128 * 1024 * 1024)).hexdigest() != sha
                                   for name, sha in manifest['files'].items()):
                raise AgentRefused('已存在结果与发布清单不符，未覆盖或重复发布')
            status, answer = manifest['status'], manifest['answer']
            path = target / 'report.txt'
        else:
            record['publication'] = {'files': {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
                                     'status': status, 'answer': answer}
            record['status'] = 'publishing'
            tools.save()
            def publication_cancelled():
                """原子发布前的最后检查也包含事实版本，防止整理文件期间事实已被删除。"""
                tools.check()
                return bool(should_stop and should_stop())

            path = self.runner._publish(record['task_id'], files, publication_cancelled, publication_lock)
        tools.check()
        record.update(status=status, answer=answer, report=str(path), message='',
                      artifacts=list(tools.artifacts), notification='pending')
        tools.save()
        return TaskResult(record['task_id'], path, answer, tools.trace, record['budget']['used_seconds'], status)

    def handoff(self, record, tools, reason, should_stop, publication_lock):
        """只生成未提交的本地云端交接单，不发送附件或手机消息。"""
        from .cloud import CloudTask
        import re
        handoff = CloudTask(record['task_id'], record['request'], reason, record['source'],
                            delivery={'channel': 'phone' if re.search('手机', record['request']) else 'local', 'recipient': None})
        receipt = self.runner.cloud.submit(handoff, should_stop)
        if receipt.status != 'deferred' or receipt.task_id != record['task_id']:
            raise AgentRefused('真实云端适配器仍待接入验证')
        answer = 'bo s s，OpenClaw 尚未接入，任务未提交、手机未发送；本地交接单已保存。'
        files = {'report.txt': answer.encode('utf-8'),
                 'handoff.json': json.dumps(handoff.payload(), ensure_ascii=False, indent=2).encode('utf-8')}
        return self.commit_files(record, files, 'deferred', answer, tools, should_stop, publication_lock)
