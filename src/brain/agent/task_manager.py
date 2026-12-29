"""独立于音视频会话的任务调度器。模型和操作串行，手机实测查询可并行。"""
from __future__ import annotations

import copy
import hashlib
import threading
import time

from .boundary import AgentRefused
from .durable import DurableTaskRunner, changed_inputs
from .materials import Materials, read_bytes
from .task_store import TaskStore, TERMINAL, check_brain_inputs
from ..model_config import CLOUD_MODELS, MODEL


class QueueFull(AgentRefused):
    """待执行队列没有空位，任务和一次性材料均未受理。"""


class BudgetSpent(AgentRefused):
    """语音续做不能替用户增加任务预算。"""


def _auto_pause(record):
    """只向语音通道暴露保存原因的枚举。人工控制有自己的回执，异常正文留在电脑。"""
    if record.get("status") != "paused" or record.get("control"):
        return ""
    budget = record.get("budget", {})
    if any(budget.get("used_" + key, 0) >= budget.get(key, float("inf")) for key in ("seconds", "calls")):
        return "budget"
    return "saved"


def _simple_read(record):
    """只分流能在调用大脑前结束的手机天气和本机读数。恢复、制件及带权限的任务仍须排队。"""
    source = record.get('source', {})
    if (source.get('kind') != 'phone_voice' or not source.get('session')
            or source.get('job') not in {'web', 'system'} or source.get('view_fact') or source.get('memory_refs')
            or any(record.get('inputs', {}).values()) or any(record.get(key) for key in (
                'checkpoint', 'stage', 'pending', 'publication', 'supplements', 'notes', 'requested_desktop_word',
                'action_scope', 'action_request', 'approved_action', 'fingerprints'))):
        return False
    if source['job'] == 'system':
        return source.get('field') in {'all', 'time', 'battery', 'memory', 'cpu', 'disk', 'boot'}
    from src.tools.phone_weather import weather_request
    from .weather_document import document_query
    return (source.get('lookup') is True and not document_query(record['request'])
            and weather_request(record['request']) == ('web', source.get('query')))


class TaskManager:
    """一个执行者拥有模型，另一个只做短查询。二者共享唯一的任务库和发布锁。"""

    def __init__(self, store=None, runner=None, on_event=None):
        """可注入独立状态目录和模型替身，生产默认持久化到 data/tasks。"""
        self.store = store or TaskStore()
        self.runner = runner or DurableTaskRunner(self.store)
        self.on_event = on_event
        self.lock = self.store.lock
        self.records = {}
        self.wake, self.closing, self.ready = threading.Event(), threading.Event(), threading.Event()
        self.thread, self.active, self.error = None, None, None
        self.read_thread, self.read_active, self.read_wake = None, None, threading.Event()
        self.announced_running = set()

    def start(self):
        """后台取得独占锁并恢复任务索引，重复启动不会创建第二个线程。"""
        with self.lock:
            if not self.thread or not self.thread.is_alive():
                self.closing.clear()
                self.ready.clear()
                self.error = None
                self.thread = threading.Thread(target=self._loop, daemon=True, name='jac-task-manager')
                self.thread.start()
        if not self.ready.wait(5):
            raise AgentRefused('任务存储启动超时')
        if self.error:
            raise AgentRefused(self.error)

    def _notify(self):
        """两路分别唤醒，避免一个线程清掉另一个线程尚未收到的通知。"""
        self.wake.set()
        self.read_wake.set()

    def _running(self, task_id):
        """领取到写完检查点期间都算在途，包括刚领取、尚未进入工具的瞬间。"""
        return task_id is not None and task_id in (self.active, self.read_active)

    def emit(self, state, record, **extra):
        """只发送轻量状态和实际结果位置；界面回调异常不能破坏已保存的任务。"""
        if self.on_event:
            detail = {'id': record['task_id'], 'task_id': record['task_id'], 'managed': True,
                      'answer': record.get('answer') or record.get('message', ''),
                      'memory_refs': record.get('source', {}).get('memory_refs', []),
                      'path': record.get('report'), 'request': record.get('request', ''), **extra}
            source = record.get('source', {})
            if source.get('kind') == 'phone_voice' and source.get('session'):
                detail['phone_session'] = source['session']
                if state in TERMINAL and record.get('phone_summary'):
                    detail['phone_summary'] = record['phone_summary']
                if state == 'paused' and not self.closing.is_set():
                    detail['auto_pause'] = _auto_pause(record)
            try:
                self.on_event(state, detail)
            except Exception:
                pass

    def check_capacity(self):
        """暂停恢复、手机领取待用材料及最终提交都核验同一上限。"""
        with self.lock:
            if sum(r['status'] == 'queued' and not self._running(r['task_id']) for r in self.records.values()) >= 5:
                raise QueueFull('等待队列已满，已有五项排队任务，请等待或取消一项')

    def submit(self, task, inputs=None, source=None):
        """接受任务后即返回稳定编号，最多五项等待，不向模型自动扩大权限。"""
        self.start()
        with self.lock:
            if self.closing.is_set():
                raise AgentRefused('程序正在关闭，未接受新任务')
            self.check_capacity()
            record = self.store.create(task, copy.deepcopy(inputs), copy.deepcopy(source))
            self.records[record['task_id']] = record
        self.emit('queued', record, first_enqueue=True)
        self._notify()
        return record['task_id']

    def list(self, *, blocking=True):
        """返回内存中的轻量任务列表，Qt 刷新不重复读取资料正文。"""
        if not self.lock.acquire(blocking=blocking):
            return None
        try:
            keys = ('task_id', 'request', 'brain_model', 'status', 'answer', 'message', 'report', 'stage', 'plan', 'budget',
                    'created_at', 'updated_at', 'changed_inputs', 'notification', 'order', 'action_request', 'action_scope')
            return [copy.deepcopy({k: r[k] for k in keys if k in r})
                    for r in sorted(self.records.values(), key=lambda value: value.get('order', 0))]
        finally:
            self.lock.release()

    def overview(self):
        """供工作台非阻塞刷新。磁盘发布正在占锁时保留上一帧，不拷贝大纲或附件。"""
        if not self.lock.acquire(blocking=False):
            return None
        try:
            active = [self.records[key] for key in (self.active, self.read_active) if key in self.records]
            counts = {name: 0 for name in ('queued', 'needs_input', 'paused')}
            for item in self.records.values():
                if not self._running(item['task_id']) and item['status'] in counts:
                    counts[item['status']] += 1
            current = active[0] if active else {}
            return dict(counts, active=len(active), request=current.get('request', ''),
                        status=current.get('status', ''), message=current.get('message', ''))
        finally:
            self.lock.release()

    def phone_status(self, task_id, session, action='status', *, expected_state=''):
        """同锁复核会话及所指状态，防止工作台刚恢复任务时执行过期的“取消暂停的任务”。"""
        with self.lock:
            record = self.records.get(task_id)
            source = (record or {}).get('source', {})
            if not session or source.get('kind') != 'phone_voice' or source.get('session') != session:
                return {}
            state = record['status']
            if expected_state and state != expected_state:
                return {}
            if action == 'resume' and state == 'paused' and not self._running(task_id):
                budget = record['budget']
                if any(budget['used_' + key] >= budget[key] for key in ('seconds', 'calls')):
                    raise BudgetSpent('需要在任务中心延长预算')
                self.resume(task_id)
            elif action == 'cancel' and state not in ('cancelled', 'cancelling'):
                self.control(task_id, 'cancel')
            elif action == 'pause' and state in ('running', 'queued'):
                self.control(task_id, 'pause')
            result = {key: record[key] for key in ('status', 'message', 'report', 'answer', 'phone_summary')
                      if key in record}
            if result['status'] == 'paused':
                result['auto_pause'] = _auto_pause(record)
            return result

    def control(self, task_id, action):
        """暂停和取消先持久化控制标记，与发布共锁，已交付文件不伪装撤回。"""
        if action not in {'pause', 'cancel'}:
            raise ValueError('不支持的任务控制')
        with self.lock:
            record = self.records[task_id]
            if record['status'] in TERMINAL | {'corrupt'}:
                return False
            record['control'] = action
            if not self._running(task_id):
                record['status'] = 'paused' if action == 'pause' else 'cancelled'
            else:
                record['status'] = 'pausing' if action == 'pause' else 'cancelling'
            self.store.save(record)
        self.emit(record['status'], record)
        self._notify()
        return True

    def resume(self, task_id, *, extra_seconds=0, extra_calls=0, inputs=None, note='', refresh=False, reviewed=False):
        """用户补充同一任务；预算仅明确延长，刷新只使依赖已变资料的结果失效。"""
        if type(extra_seconds) is not int or not 0 <= extra_seconds <= 1800 or type(extra_calls) is not int or not 0 <= extra_calls <= 120:
            raise AgentRefused('每次最多增加30分钟/120次调用')
        if not isinstance(note, str) or len(note) > 4000:
            raise AgentRefused('补充要求须不超过4000字')
        with self.lock:
            record = self.records[task_id]
            if self._running(task_id) or record['status'] not in {'paused', 'needs_input', 'failed'}:
                raise AgentRefused('只能继续已暂停、待补充或失败任务')
            self.check_capacity()
            if record.get('publication'):
                raise AgentRefused('该任务已有交付清单，不能修改恢复目标；请新建后续任务')
            if inputs and 'actions' in inputs:
                raise AgentRefused('继续任务不能扩大操作权限，请以明确范围新建任务')
            check_brain_inputs(record.get('brain_model', MODEL), inputs)
            if record.get('action_request') and time.time() - record['action_request']['created_at'] > 300:
                record.pop('action_request', None)
                record.pop('approved_action', None)
                record.pop('browser_observation', None)
                record.pop('desktop_observation', None)
                record.pop('screen_candidate', None)
            if reviewed:
                if not note.strip() or not record.get('pending'):
                    raise AgentRefused('请写明实际核对结果；当前须存在未确认动作')
                record.setdefault('reviewed_actions', []).append({'pending': record.pop('pending'), 'note': note, 'at': time.time()})
                record.pop('effect_started', None)
                record.pop('browser_observation', None)
                record.pop('desktop_observation', None)
                record['pending'] = None
            record.setdefault('supplements', []).append({'inputs': copy.deepcopy(inputs or {}), 'note': note, 'refresh': refresh})
            record['budget']['seconds'] += extra_seconds
            record['budget']['calls'] += extra_calls
            record.update(status='queued', control=None, stalls=0, failures=0, message='')
            self.announced_running.discard(task_id)
            self.store.save(record)
        self.emit('queued', record)
        self._notify()

    def approve_action(self, task_id):
        """仅GUI/CLI可确认已显示的精确操作，确认不扩张任务原授权范围。"""
        with self.lock:
            record = self.records[task_id]
            request = record.get('action_request')
            if self._running(task_id) or record['status'] != 'needs_input' or not request:
                raise AgentRefused('没有待确认操作')
            if time.time() - request['created_at'] > 300:
                raise AgentRefused('操作确认已过期，请继续任务重新观察')
            self.check_capacity()
            record['approved_action'] = {'digest': request['digest'], 'expires_at': time.time() + 300, 'action': request['action']}
            record.update(status='queued', control=None, message='', stalls=0)
            record.pop('action_request', None)
            self.store.save(record)
        self.emit('queued', record)
        self._notify()

    def stop_computer_actions(self):
        """立即请求暂停所有拥有桌面或网站权限的任务，正常只读任务不受影响。"""
        from .action_policy import scope
        for record in list(self.records.values()):
            selected = scope(record)
            if selected:
                self.control(record['task_id'], 'pause')

    def prioritize(self, task_id):
        """将等待任务移到队首，不抢占当前执行的工具调用。"""
        with self.lock:
            record = self.records[task_id]
            if record['status'] != 'queued' or self._running(task_id):
                raise AgentRefused('只有排队任务可以调整顺序')
            record['order'] = min(r.get('order', 0) for r in self.records.values()) - 1
            self.store.save(record)
        self._notify()

    def delete(self, task_id):
        """删除已停止的私有检查点；报告仍可在结果目录另行管理。"""
        with self.lock:
            if self._running(task_id):
                raise AgentRefused('任务仍在运行，请先暂停')
            source = self.records[task_id].get('source', {})
            self.store.delete(task_id)
            del self.records[task_id]
            self.announced_running.discard(task_id)
        # 不传文件名、请求、内容、记忆引用或报告路径。会话仅用稳定编号撤销尚未播完的通知。
        self.emit('deleted', {'task_id': task_id, 'source': {k: source[k] for k in ('kind', 'session') if k in source}})

    def acknowledge(self, task_id):
        """记录界面已展示交付通知，不把展示等同于语音播放完成。"""
        with self.lock:
            record = self.records[task_id]
            record['notification'] = 'shown'
            self.store.save(record)

    def close(self, timeout=12):
        """退出时要求所有在途任务保存，不安装守护进程；超时保留恢复记录。"""
        self.closing.set()
        self._notify()
        thread = self.thread
        if thread and threading.current_thread() not in (thread, self.read_thread):
            thread.join(timeout)
            if thread.is_alive():
                raise AgentRefused('任务正在保存或等待工具退出，请稍后重试关闭')

        from .browser_tools import close_browser
        close_browser()

    def _apply_supplements(self, record):
        """在工作线程读取补充资料，保持既有编号并传播失效依赖。"""
        for supplement in record.get('supplements', []):
            saved = record.get('checkpoint')
            from .weather_document import document_query
            forecast = document_query(record['request'])
            if (forecast and forecast[-1] == '味的' and supplement['note'].strip().casefold() in {'word', 'docx', '可编辑文档'}
                    and not any(supplement['inputs'].values()) and not supplement['refresh']):
                record['confirmed_document_format'] = 'Word'
                continue
            if not saved:
                existing = record['inputs']
                extra = supplement['inputs']
                for key in ('files', 'directories'):
                    existing[key] = list(dict.fromkeys(existing.get(key, []) + extra.get(key, [])))
                existing['text'] = '\n'.join(filter(None, [existing.get('text', ''), extra.get('text', ''), supplement['note']]))
            else:
                if supplement['refresh']:
                    changed = set(changed_inputs(record))
                    affected = set(changed)
                    while True:
                        expanded = affected | {key for key, source in saved['sources'].items()
                                               if set(source['provenance'].get('inputs', [])) & affected}
                        if expanded == affected:
                            break
                        affected = expanded
                    for key in affected:
                        saved['sources'].pop(key, None)
                        saved['read_ranges'].pop(key, None)
                    for name, deps in list(saved.get('dependencies', {}).items()):
                        if affected.intersection(deps):
                            saved['artifacts'].pop(name, None)
                            saved['dependencies'].pop(name, None)
                    saved['reuse'] = {key: value for key, value in saved.get('reuse', {}).items()
                                      if not affected.intersection(value['dependencies'])}
                    for name in list(record.get('artifact_sources', {})):
                        if name not in saved['artifacts']:
                            record['artifact_sources'].pop(name, None)
                    for key in changed:
                        info = record['fingerprints'][key]
                        info['sha256'] = hashlib.sha256(read_bytes(info['path'])).hexdigest()
                    record.pop('changed_inputs', None)
                    record.pop('publication', None)
                    saved['trace'] = [dict(entry, stale_input=True, status='invalidated') if
                                      any(key in str(entry.get('arguments', {})) for key in affected)
                                      else entry for entry in saved['trace']]
                extra = Materials(**supplement['inputs'])
                for path in extra.paths.values():
                    if str(path) not in saved['paths'].values():
                        key = 'F' + str(max([int(k[1:]) for k in saved['paths']] or [0]) + 1)
                        saved['paths'][key] = str(path)
                        record.setdefault('fingerprints', {})[key] = {'path': str(path), 'sha256': hashlib.sha256(read_bytes(path)).hexdigest()}
                for value in extra.sources.values():
                    key = 'U' + str(len(saved['sources']) + 1)
                    saved['sources'][key] = {**value, 'id': key}
                # 新私有资料进入后永久禁用公网工具，避免后续查询携带资料。
                if extra.inventory():
                    saved['allow_web'] = False
                saved['finished'] = None
            if supplement['note']:
                record['notes'].append(supplement['note'])
                if saved:
                    saved['allow_web'] = False
        record['supplements'] = []
        self.store.save(record)

    def _loop(self):
        """独占持久化调度，崩溃恢复先核销租约并检查输入，再开启下一阶段。"""
        try:
            with self.store.ownership():
                with self.lock:
                    self.records.clear()
                    self.announced_running.clear()
                    for record in self.store.list():
                        if record['status'] in {'running', 'publishing', 'pausing', 'cancelling'}:
                            record['budget']['used_seconds'] += record.get('lease_seconds', 0)
                            record['lease_seconds'] = 0
                            control = record.get('control')
                            record['status'] = 'cancelled' if control == 'cancel' else 'paused' if control == 'pause' else 'queued'
                            self.store.save(record)
                        selected = record.get('action_scope', {})
                        if record['status'] == 'queued' and record.get('brain_model') in CLOUD_MODELS:
                            record.update(status='paused', message='请先选择原百炼模型，再手动继续任务')
                            self.store.save(record)
                        if record['status'] == 'queued' and (selected.get('apps') or selected.get('origins')):
                            record.update(status='paused', message='电脑操作任务恢复前请确认继续；执行器将重新观察窗口')
                            self.store.save(record)
                        self.records[record['task_id']] = record
                    restored = tuple(self.records.values())
                self.read_thread = threading.Thread(target=self._reads, daemon=True, name='jac-task-read')
                self.read_thread.start()
                try:
                    self.ready.set()
                    for record in restored:
                        self.emit('task_restored', record, restored_status=record['status'])
                    self._dispatch(False)
                finally:
                    # 子线程仍可能写入任务，必须在释放独占锁前等它结束。
                    self.closing.set()
                    self._notify()
                    self.read_thread.join()
        except Exception as error:
            self.error = str(error)
            self.ready.set()
            self.emit('manager_error', {'task_id': '', 'message': self.error})
        finally:
            self.active = self.read_active = None

    def _reads(self):
        """查询异常由各任务自己处理。若调度层失效，停止两路以保留一致的可恢复状态。"""
        try:
            self.ready.wait()
            self._dispatch(True)
        except Exception as error:
            self.error = str(error)
            self.closing.set()
            self._notify()
            self.emit('manager_error', {'task_id': '', 'message': self.error})

    def _dispatch(self, read):
        """按原顺序领取各自队列，领取和排除其他在途任务在同一锁内完成。"""
        signal = self.read_wake if read else self.wake
        while not self.closing.is_set():
            with self.lock:
                signal.clear()
                record = min((r for r in self.records.values()
                              if r['status'] == 'queued' and not self._running(r['task_id'])
                              and _simple_read(r) == read), key=lambda r: r['order'], default=None)
                if record:
                    if read:
                        self.read_active = record['task_id']
                    else:
                        self.active = record['task_id']
            if record:
                self._execute(record)
            else:
                signal.wait(.5)

    def _execute(self, record):
        """阶段异常保留检查点，连续无进展或预算到达后停下，不无限重试。"""
        phone = record.get('source', {}).get('kind') == 'phone_voice'
        try:
            if record.get('control') or self.closing.is_set():
                return
            if record.get('supplements'):
                self._apply_supplements(record)
            budget = record['budget']
            if budget['used_seconds'] >= budget['seconds'] or budget['used_calls'] >= budget['calls']:
                record.update(status='paused', message='任务预算用尽，已保存；可选择延长预算后继续')
                return
            if record.get('control') or self.closing.is_set():
                return
            if record['task_id'] not in self.announced_running:
                self.emit('running', record)
                self.announced_running.add(record['task_id'])
            elif phone:
                self.emit('stage_status', record, stage_status='running')
            self.runner.run_stage(record,
                should_stop=lambda: self.closing.is_set() or bool(record.get('control')),
                on_tool_result=lambda entry: self.emit('tool_failed' if entry.get('status') == 'failed' else 'tool_completed', record, **entry),
                publication_lock=self.lock)
        except Exception as error:
            if '正忙' in str(error):
                record.update(status='queued', message='等待当前单步任务释放模型')
                self.wake.wait(.5)
                self.wake.clear()
            else:
                record.update(status='needs_input', message=str(error)[:500])
        finally:
            with self.lock:
                control = record.get('control')
                if record['status'] not in TERMINAL:
                    if control:
                        record['status'] = 'cancelled' if control == 'cancel' else 'paused'
                    elif self.closing.is_set():
                        record['status'] = 'queued'
                record['lease_seconds'] = 0
                self.store.save(record)
                if self.read_active == record['task_id']:
                    self.read_active = None
                else:
                    self.active = None
                if record['status'] == 'queued':
                    if phone and not self.closing.is_set():
                        # 只有工作线程明确交回的阶段能让运行中任务重新排队。普通迟到的 queued 事件无效。
                        self.emit('stage_status', record, stage_status='queued')
                    self._notify()
            if record['status'] in TERMINAL or record['status'] == 'paused':
                from .browser_tools import close_browser
                close_browser(record['task_id'])
            if record['status'] != 'queued' and self.records.get(record['task_id']) is record:
                self.announced_running.discard(record['task_id'])
                self.emit(record['status'], record)
