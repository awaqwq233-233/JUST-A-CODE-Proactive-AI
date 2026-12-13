"""持久化任务的故障注入、恢复、授权与取消回归。"""
import json
from pathlib import Path
import threading
import time

import pytest

from src.brain.agent.assistant import AssistantTaskRunner
from src.brain.agent.boundary import AgentRefused
from src.brain.agent.durable import DurableTaskRunner, DurableTools
from src.brain.agent.task_manager import TaskManager
from src.brain.agent.task_store import TaskStore


class SequenceBrain:
    """执行确定工具序列，测试真实检查点和发布而非模型措辞。"""

    def __init__(self, calls):
        """保存调用序列及运行次数。"""
        self.calls, self.count = calls, 0

    def _run(self, prompt, system, tools, execute, should_stop, *args, **kwargs):
        """依次请求工具，允许同一序列在恢复后再次出现。"""
        self.count += 1
        for name, arguments in self.calls:
            execute(name, arguments)


def build(tmp_path, calls):
    """创建与生产资料隔离的任务库和输出目录。"""
    store = TaskStore(tmp_path / 'tasks')
    brain = SequenceBrain(calls)
    runner = DurableTaskRunner(store, AssistantTaskRunner(brain, tmp_path / 'output'))
    return store, runner, brain


def finish(citations='T1'):
    """提供可校验完成提议。"""
    return 'finish', {'status': 'completed', 'answer': 'bo s s，资料已整理。', 'citations': citations}


def wait_state(manager, identifier, statuses, seconds=5):
    """有界等待异步状态，失败时显示当前轻量记录。"""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        values = manager.list()
        record = next(r for r in values if r['task_id'] == identifier)
        if record['status'] in statuses:
            return record
        time.sleep(.01)
    pytest.fail(str(manager.list()))


def test_cloud_model_pin_restore_and_private_inputs(tmp_path, monkeypatch):
    """旧任务不转云，两个百炼型号不能互换，重启需要手动恢复，文件不能通过补充带入。"""
    from src.brain.agent import production
    from src.brain.model_config import MODEL, BAILIAN_35B, BAILIAN_MAX
    store = TaskStore(tmp_path / "tasks")
    for inputs in ({"files": ["secret"]}, {"actions": {"apps": ["app"]}}, {"directories": ["private"]}):
        with pytest.raises(AgentRefused, match="本地"):
            store.create("比较资料", inputs, {"brain_model": BAILIAN_MAX})
    with pytest.raises(AgentRefused, match="记忆"):
        store.create("比较资料", {}, {"brain_model": BAILIAN_MAX, "memory_refs": [{"id": "x"}]})
    old = store.create("写一段文字")
    old.pop("brain_model")
    store.save(old)
    record = store.create("写一段文字", source={"brain_model": BAILIAN_MAX})
    current = [BAILIAN_35B]
    invoked = []

    def respond(self, prompt, system, tools, execute, *args, **kwargs):
        """仅替换模型回合，使用真实检查点和产物发布。"""
        invoked.append(self.model)
        execute(*finish(""))

    monkeypatch.setattr(production.HarnessBrain, "_run", respond)
    monkeypatch.setattr(production, "check_installation", lambda: None)
    runner = DurableTaskRunner(store, AssistantTaskRunner(output_dir=tmp_path / "reports"),
                               brain_config=lambda: (current[0], "http://localhost:12345"))
    manager = TaskManager(store, runner)
    manager.start()
    identifier = record["task_id"]
    try:
        wait_state(manager, old["task_id"], {"completed"})
        assert invoked == [MODEL] and store.load(identifier)["status"] == "paused"
        with pytest.raises(AgentRefused, match="本地"):
            manager.resume(identifier, inputs={"files": ["private"]})
        manager.resume(identifier)
        assert "云端 Max" in wait_state(manager, identifier, {"paused"})["message"]
        current[0] = BAILIAN_MAX
        manager.resume(identifier)
        result = wait_state(manager, identifier, {"completed"})
        assert invoked == [MODEL, BAILIAN_MAX]
        assert json.loads(Path(result["report"]).with_name("evidence.json").read_text())["model"] == BAILIAN_MAX
    finally:
        manager.close()


def test_text_and_voice_pin_selection_before_async_memory(tmp_path, monkeypatch):
    """不启动语音即可选择型号，记忆回调延迟时不改投，两个入口均不附带私有事实。"""
    from types import SimpleNamespace
    from src.omni.desktop_runtime import DesktopRuntime, BailianConfig
    from src.brain.model_config import BAILIAN_35B, BAILIAN_MAX
    monkeypatch.setattr(BailianConfig, "load", lambda: BailianConfig("llm-test.cn-beijing.maas.aliyuncs.com", "dummy"))
    runtime, replies, sources = DesktopRuntime(), [], []
    runtime.memory = SimpleNamespace(offer=lambda text, source, callback: replies.append(callback))
    runtime.start_tasks = lambda: SimpleNamespace(submit=lambda text, inputs, source: sources.append(source))
    runtime.select_brain(BAILIAN_35B)
    assert runtime.submit_task("整理以下文字")
    runtime.select_brain(BAILIAN_MAX)
    replies[0]({"facts": [{"id": "private", "revision": 1}]})
    runtime.accept_voice_task("写一段文字", source={"kind": "voice", "memory_refs": ["private"]})
    assert sources == [{"kind": "gui", "brain_model": BAILIAN_35B}, {"kind": "voice", "brain_model": BAILIAN_MAX}]


def test_atomic_store_integrity_and_exclusive_owner(tmp_path):
    """损坏和第二进程所有权不会静默恢复或并发执行。"""
    store = TaskStore(tmp_path)
    record = store.create('整理资料')
    assert store.load(record['task_id'])['request'] == '整理资料'
    with store.ownership(), pytest.raises(AgentRefused, match='另一个'):
        with TaskStore(tmp_path).ownership():
            pass
    path = tmp_path / record['task_id'] / 'state.json'
    value = json.loads(path.read_text())
    value['record']['request'] = '改写的目标'
    path.write_text(json.dumps(value))
    with pytest.raises(AgentRefused, match='损坏'):
        store.load(record['task_id'])


def test_restore_reuses_read_and_append_without_duplicate(tmp_path):
    """恢复后重复工具提议只重用成功结果，已存文本不重复追加。"""
    calls = [('read_source', {'source': 'T1', 'offset': 0}),
             ('write_text', {'name': '结果.txt', 'content': '已确认内容'}), finish()]
    store, runner, brain = build(tmp_path, calls)
    record = store.create('总结资料', {'text': '真实资料'})
    tools = DurableTools(record, store, None)
    for name, args in calls[:-1]:
        tools.execute(name, args)
    # 模拟进程丢失所有 Python 对象，只从磁盘继续。
    resumed = store.load(record['task_id'])
    result = runner.run_stage(resumed)
    assert result.status == 'completed'
    assert (result.path.parent / '结果.txt').read_text() == '已确认内容'
    assert sum(e['name'] == 'write_text' for e in resumed['checkpoint']['trace']) == 1
    assert brain.count == 1


def test_partial_report_explains_unresolved_failure(tmp_path):
    """部分交付包含实际未解决错误，不只显示模型的完成声明。"""
    calls = [('read_source', {'source': 'unknown', 'offset': 0}),
             ('write_text', {'name': '结果.txt', 'content': '已保存草稿'}), finish('')]
    store, runner, _ = build(tmp_path, calls)
    record = store.create('生成文本草稿')
    result = runner.run_stage(record)
    assert result.status == 'partial'
    assert '未解决的工具错误' in result.path.read_text()
    assert 'read_source' in result.answer


def test_resume_publication_after_rename_before_completion_save(tmp_path, monkeypatch):
    """发布目录已出现但完成状态未写回时，恢复只核对哈希并复用。"""
    calls = [('read_source', {'source': 'T1', 'offset': 0}), finish()]
    store, runner, brain = build(tmp_path, calls)
    record = store.create('总结资料', {'text': '内容'})
    original = runner.runner._publish
    durable_state = []
    def crash_after_publish(*args):
        """捕获真正发布前检查点并在目录落盘后模拟退出。"""
        durable_state.append(store.load(record['task_id']))
        original(*args)
        raise SystemExit('crash')
    monkeypatch.setattr(runner.runner, '_publish', crash_after_publish)
    with pytest.raises(SystemExit):
        runner.run_stage(record)
    store.save(durable_state[0])
    result = runner.run_stage(store.load(record['task_id']))
    assert result.path.is_file() and result.status == 'completed'
    assert brain.count == 1


def test_changed_input_pauses_until_explicit_refresh(tmp_path):
    """变化输入不会自动沿旧证据交付；刷新后受影响读取失效并重新执行。"""
    source = tmp_path / '资料.txt'
    source.write_text('旧内容')
    store, runner, _ = build(tmp_path, [('read_source', {'source': 'F1', 'offset': 0}), finish('F1')])
    record = store.create('总结文件', {'files': [str(source)]})
    tools = DurableTools(record, store, None)
    tools.execute('read_source', {'source': 'F1', 'offset': 0})
    import hashlib
    record['fingerprints'] = {'F1': {'path': str(source), 'sha256': hashlib.sha256(source.read_bytes()).hexdigest()}}
    store.save(record)
    source.write_text('新内容')
    assert runner.run_stage(record) is None
    assert record['status'] == 'needs_input'
    manager = TaskManager(store, runner)
    manager.start()
    try:
        manager.resume(record['task_id'], refresh=True)
        done = wait_state(manager, record['task_id'], {'completed'})
        evidence = json.loads(Path(done['report']).with_name('evidence.json').read_text())
        assert evidence['sources']['F1']['text'] == '新内容'
    finally:
        manager.close()


def test_budget_survives_restart_and_requires_extension(tmp_path):
    """重启不重置调用预算；只有显式延长才继续模型。"""
    store, runner, brain = build(tmp_path, [finish('')])
    record = store.create('解释一句话')
    record['budget']['used_calls'] = 120
    store.save(record)
    manager = TaskManager(store, runner)
    manager.start()
    try:
        wait_state(manager, record['task_id'], {'paused'})
        assert brain.count == 0
        manager.resume(record['task_id'], extra_calls=12)
        wait_state(manager, record['task_id'], {'completed'})
    finally:
        manager.close()


def test_close_preserves_work_and_cancel_prevents_publication(tmp_path):
    """退出保存为可恢复队列，显式取消则不会发布最终文件。"""
    entered, released = threading.Event(), threading.Event()
    store, runner, _ = build(tmp_path, [])
    class WaitingBrain:
        """在可取消等待处停留，模拟正在推理。"""
        def _run(self, prompt, system, schemas, execute, should_stop, *args, **kwargs):
            """先保存中间结果，再等待控制信号。"""
            execute('write_text', {'name': '结果.txt', 'content': '已保存'})
            entered.set()
            while not should_stop() and not released.wait(.01):
                pass
            execute('finish', {'status': 'completed', 'answer': '完成', 'citations': ''})
    runner.runner.brain = WaitingBrain()
    manager = TaskManager(store, runner)
    identifier = manager.submit('写一段文字')
    assert entered.wait(3)
    manager.control(identifier, 'cancel')
    wait_state(manager, identifier, {'cancelled'})
    manager.close()
    assert not (tmp_path / 'output' / identifier).exists()
    assert store.load(identifier)['checkpoint']['artifacts']


def test_real_process_exit_after_tool_checkpoint(tmp_path):
    """真实子进程在工具返回后直接退出，另一个进程对象从磁盘恢复且不重复追加。"""
    import subprocess
    import sys
    store, runner, _ = build(tmp_path, [('read_source', {'source':'T1','offset':0}),
        ('write_text', {'name':'结果.txt','content':'只出现一次'}), finish()])
    record = store.create('总结资料', {'text':'真实输入'})
    program = '''import os,sys
from src.brain.agent.task_store import TaskStore
from src.brain.agent.durable import DurableTools
store=TaskStore(sys.argv[1]); record=store.load(sys.argv[2]); record['status']='running'
tools=DurableTools(record,store,None)
tools.execute('read_source',{'source':'T1','offset':0})
tools.execute('write_text',{'name':'结果.txt','content':'只出现一次'})
os._exit(73)
'''
    child = subprocess.run([sys.executable, '-c', program, str(store.root), record['task_id']], timeout=10)
    assert child.returncode == 73
    manager = TaskManager(store, runner)
    manager.start()
    try:
        done = wait_state(manager, record['task_id'], {'completed'})
        assert Path(done['report']).with_name('结果.txt').read_text() == '只出现一次'
        assert done['budget']['used_seconds'] >= 179
    finally:
        manager.close()


def test_voice_handoff_survives_invalidation_and_uses_new_speech_epoch(tmp_path):
    """已接受任务由独立调度器持有，重连只撤销音频；完成播报绑定新代次。"""
    import numpy as np
    from src.omni.gateway_client import GatewayCallbacks
    from src.omni.task_pipeline import TaskPipeline, Utterance
    events, accepted, spoken = [], [], []
    class Callbacks(GatewayCallbacks):
        """收集不含音视频的任务事件。"""
        def on_task_event(self, state, detail):
            """保存状态以核对归属。"""
            events.append(state)
    pipeline = TaskPipeline(Callbacks(), runner_factory=lambda: None)
    pipeline.begin_session()
    old = pipeline.generation
    pipeline.assistant_submitter = lambda text, **kwargs: accepted.append((text, kwargs))
    pipeline.on_result_speech = lambda identifier, generation, result, fields: spoken.append(generation)
    text = '帮我整理项目资料'
    utterance = Utterance('voice-test', old, time.monotonic(), np.zeros(0), False)
    assert pipeline.submit(utterance, text, ('assistant', text))
    pipeline.invalidate()
    assert len(accepted) == 1 and not pipeline.busy
    detail = {'task_id':'managed-test','answer':'完成','path':None}
    pipeline.deliver_managed('completed', detail)
    assert spoken == []
    pipeline.begin_session()
    pipeline.deliver_managed('completed', detail)
    assert spoken == [pipeline.generation] and spoken[0] != old


def test_missing_materials_can_resume_same_task(tmp_path):
    """待补充任务保持编号和已有草稿，补充文件后继续交付。"""
    store, runner, brain = build(tmp_path, [('finish', {'status':'needs_input','answer':'请提供原始文件','citations':''})])
    manager = TaskManager(store, runner)
    identifier = manager.submit('总结文件')
    try:
        wait_state(manager, identifier, {'needs_input'})
        source = tmp_path / '补充.txt'
        source.write_text('明确资料')
        brain.calls = [('read_source', {'source':'F1','offset':0}), finish('F1')]
        manager.resume(identifier, inputs={'files':[str(source)]})
        done = wait_state(manager, identifier, {'completed'})
        assert done['task_id'] == identifier
    finally:
        manager.close()


def test_unknown_pending_action_never_replays(tmp_path):
    """未来外部动作没有明确回执时，即使重启也不自动重放。"""
    store, runner, brain = build(tmp_path, [finish('')])
    record = store.create('执行任务')
    record['pending'] = {'name':'external_send','recovery':'unknown'}
    store.save(record)
    runner.run_stage(record)
    assert record['status'] == 'needs_input' and brain.count == 0


def test_read_pages_merge_after_json_restore(tmp_path):
    """恢复旧列表、重复页再读新页，覆盖连续且相同读取不改变进展。"""
    from src.brain.agent.durable import progress_fingerprint
    store, runner, brain = build(tmp_path, [])
    record = store.create('读取资料', {'text': '甲' * 1900})
    tools = DurableTools(record, store, None)
    tools.execute('read_source', {'source': 'T1', 'offset': 0})
    resumed = DurableTools(store.load(record['task_id']), store, None)
    resumed.execute('read_source', {'source': 'T1', 'offset': 650})
    assert resumed.read_ranges['T1'] == [[0, 1350]]
    before = progress_fingerprint(resumed)
    resumed.execute('read_source', {'source': 'T1', 'offset': 200})
    assert progress_fingerprint(resumed) == before


def test_budget_pause_and_replanning_do_not_spam_or_count_as_progress(tmp_path):
    """反复耗尽单阶段预算也须熔断，UI 只收到一次排队和开始。"""
    plan = ('plan_task', {'steps_json': '["整理"]', 'criteria_json': '{}'})
    store, runner, brain = build(tmp_path, [plan] * 13)
    events = []
    manager = TaskManager(store, runner, lambda state, detail: events.append(state))
    try:
        identifier = manager.submit('整理资料')
        wait_state(manager, identifier, {'paused'})
        assert brain.count == 1
        assert events.count('running') == events.count('queued') == 1
        assert events.count('tool_completed') == 1
    finally:
        manager.close()


@pytest.mark.parametrize('case', ['dated', 'homepage', 'homophone', 'private', 'desktop', 'desktop_gui', 'collision', 'recovery', 'old_search'])
def test_single_forecast_document_requires_dated_source(tmp_path, case):
    """一次真实工具分派校验原文并生成可读 Word；无证据、未知格式、私有资料均不发布。"""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from src.brain.agent.materials import office_text
    date = datetime.now(ZoneInfo('Asia/Shanghai')).date()
    passage = f'{date.isoformat()} 海南省天气预报：局地有小雨，最高温度为28℃。'
    if case == 'homepage':
        passage = '海南省人民政府网。今日海南要闻、信息公开。'
    class Search:
        """记录请求次数并提供可重现的网页快照。"""
        def __init__(self):
            """实际搜索由夹具替代。"""
            self.calls = []
        def search(self, query, should_stop=None):
            """只返回页面真实包含的段落。"""
            self.calls.append(query)
            return {'results': [{'url': 'https://example.org/weather', 'page': {'text': passage,
                        'status': 'read', 'passages': [{'id': 1, 'text': passage}]}}]}
    store, runner, brain = build(tmp_path, [])
    runner.runner.search_client = search = Search()
    form = '味的' if case == 'homophone' else 'Word'
    desktop = case in {'desktop', 'desktop_gui', 'collision', 'recovery'}
    dest = '到桌面的' if desktop else '为'
    text = f'搜索海南省今天的天气，把结果保存{dest}{form}文档中'
    record = store.create(text, {'text': '私有资料'} if case == 'private' else {})
    if case == 'old_search':
        from types import SimpleNamespace
        old = SimpleNamespace(search=lambda *args, **kwargs: {'provider': 'cn.bing.com', 'results': []})
        DurableTools(record, store, None, search_client=old).execute('web_search', {'query': '海南省今天的天气'})
        record = store.load(record['task_id'])
    if desktop and case != 'desktop':
        runner.desktop_directory = tmp_path / 'Desktop'
        runner.desktop_directory.mkdir()
        copy = runner.desktop_directory / ('海南省天气预报-' + record['task_id'][4:12] + '.docx')
        if case == 'collision':
            copy.write_bytes(b'user document')
        if case == 'recovery':
            record['desktop_delivery_started'] = True
    result = runner.run_stage(record)
    assert brain.count == 0
    assert len(search.calls) == (0 if case in ('homophone', 'private') else 1)
    if case in {'dated', 'old_search'} or desktop:
        assert result.status == ('partial' if case in {'desktop', 'collision', 'recovery'} else 'completed')
        doc = next(result.path.parent.glob('*.docx'))
        assert passage in office_text(doc.read_bytes(), '.docx')
        assert 'https://example.org/weather' in office_text(doc.read_bytes(), '.docx')
        if case == 'desktop_gui':
            assert copy.read_bytes() == doc.read_bytes() and str(copy) == record['delivered_word']
        if case == 'collision':
            assert copy.read_bytes() == b'user document' and '桌面交付失败' in result.answer
        if case == 'recovery':
            assert not copy.exists() and '桌面交付失败' in result.answer
    else:
        assert record['status'] == 'needs_input' and not record.get('publication')


def test_gui_export_uses_verified_published_document(tmp_path, monkeypatch):
    """另存按钮只复制发布清单中的 Word，修改过的源文件不得冒充核验产物。"""
    from types import SimpleNamespace
    from src.omni.task_window import TaskCenter, QFileDialog
    store, runner, _ = build(tmp_path, [('write_document', {'name': '天气.docx', 'title': '测试',
                                             'paragraphs_json': '["这是合成验证资料。"]'}), finish('')])
    record = store.create('创建一份Word报告')
    result = runner.run_stage(record)
    path = result.path.parent / '天气.docx'
    target = tmp_path / '桌面副本.docx'
    messages = []
    view = SimpleNamespace(selected=lambda: record['task_id'], manager=SimpleNamespace(store=store),
                           message=SimpleNamespace(setText=messages.append))
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *args: (str(target), 'Word'))
    TaskCenter.save_word(view)
    assert target.read_bytes() == path.read_bytes() and '已另存到' in messages[-1]
    path.write_bytes(b'changed')
    TaskCenter.save_word(view)
    assert '清单不符' in messages[-1] and target.read_bytes() != path.read_bytes()
