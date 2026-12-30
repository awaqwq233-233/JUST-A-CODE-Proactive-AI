"""SwiftUI 工作台的本机进程桥。只在匿名管道上接收有限界面命令，不开网络端口。"""
import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path
import sys
import threading
import time

from PySide6.QtCore import QCoreApplication, QObject, QProcess, QTimer, Qt, Signal

from src.brain.model_config import BRAIN_LABELS, CLOUD_MODELS, MODEL
from src.utils.config import phone_tools_notice
from . import bailian_voice
from .backend_control import BackendController, load_profile, save_profile
from .bailian_config import BailianConfig
from .desktop_runtime import DesktopRuntime, phone_notices
from .gateway_client import ROOT
from .dialogue import voice_event, voice_notice
from .workbench_state import PREVIEW_TIMEOUT, TASK_NOTICES, phone_test_status, request_view_test, task_action, task_snapshot


def settings_for_start(config, changes, selected, consent, image_consent=False, web_consent=False,
                       reverse_consent=False, *, brand_consent=False, brand_mode=None,
                       tools_consent=False, tools_brain=None, vision_review_consent=False):
    """以运行时实际授权的型号为准，拒绝使用过期界面状态启动云端会话。"""
    allowed = set(asdict(config)) - {'brain_model', 'gateway_consent_devices', 'bailian_consent',
                                     'image_search_consent', 'web_search_consent', 'reverse_search_consent',
                                     'brand_search_consent', 'phone_tools_consent', 'phone_vision_review', 'omni_enabled'}
    values = {key: value for key, value in changes.items() if key in allowed}
    cfg = replace(config, **values, brain_model=selected, gateway_consent_devices=True, bailian_consent=False,
                  phone_vision_review=vision_review_consent)
    # 新版工作台选用 USB 时会显式设置视频。先校验，不能替伪造或过期的复核请求补权限。
    cfg.validate_phone_vision_review()
    if cfg.gateway_phone_usb:
        cfg.gateway_input_device = None
        cfg.omni_video_enabled = True
    if sum(approval is True for approval in (image_consent, web_consent, reverse_consent)) > 1:
        raise ValueError('请单独确认一种型号检索方式')
    cfg.image_search_consent = cfg.phone_image_search is True and image_consent is True
    cfg.web_search_consent = cfg.phone_web_search is True and web_consent is True
    cfg.reverse_search_consent = cfg.phone_reverse_search is True and reverse_consent is True
    approved = {"web": cfg.web_search_consent, "reverse": cfg.reverse_search_consent,
                "image": cfg.image_search_consent}
    if type(brand_consent) is not bool or (brand_consent and (
            not isinstance(brand_mode, str) or not approved.get(brand_mode))):
        raise ValueError('请为本次检索方式重新确认品牌核对')
    cfg.brand_search_consent = brand_consent
    cfg.validate_phone_search()
    cfg.phone_tools_consent = tools_consent is True
    cfg.validate_phone_tools()
    if cfg.phone_tools and tools_brain != selected:
        raise ValueError('任务大脑已变化，请重新确认本次手机语音任务')
    if cfg.omni_backend == 'bailian':
        if consent is not True:
            raise ValueError('需确认本次音画传输')
        BailianConfig.load().validate()
        cfg.bailian_consent = True
    elif cfg.omni_backend == 'gateway':
        from .realtime_protocol import gateway_url
        gateway_url(cfg.gateway_url, 'video')
        if not (ROOT / cfg.omni_ref_audio).is_file():
            raise ValueError('参考音频文件不存在')
    else:
        raise ValueError('语音服务无效')
    return cfg


def checked_docs(manager, identifier, selected=None):
    """只导出原子交付清单内且哈希匹配的 Word 文档，保存位置由系统面板选择。"""
    from src.brain.agent.materials import read_bytes
    record = manager.store.load(identifier)
    if record['status'] not in {'completed', 'partial'} or not record.get('report'):
        raise ValueError('任务尚未交付')
    files = record['publication']['files']
    names = [n for n in files if n.endswith('.docx') and Path(n).name == n]
    if not names:
        raise ValueError('没有可导出的 Word 文档')
    if selected is None:
        return names
    if selected not in names:
        raise ValueError('文件未在交付清单内')
    data = read_bytes(Path(record['report']).parent / selected)
    if hashlib.sha256(data).hexdigest() != files[selected]:
        raise ValueError('文档与已交付版本不符')
    return base64.b64encode(data).decode('ascii')


class MacHost(QObject):
    """复用桌面运行时和后端控制器，SwiftUI 独占窗口、菜单、输入和绘制。"""

    event = Signal(str, object)

    def __init__(self, config, *, auto_probe=True):
        """只建立本机管线，不读密钥、不申请设备权限。"""
        super().__init__()
        self.config = replace(config, brain_model=MODEL, bailian_consent=False,
                              image_search_consent=False, web_search_consent=False, reverse_search_consent=False,
                              brand_search_consent=False, phone_tools=False, phone_tools_consent=False,
                              phone_vision_review=False)
        self.profile = load_profile()
        self.runtime = DesktopRuntime(on_state_change=lambda running: self.event.emit('_running', running))
        self.runtime.brain_url = config.gateway_brain_url
        self.runtime.text_callback = lambda text: self.event.emit('delta', text)
        self.runtime.reply_finished_callback = lambda: self.event.emit('end', None)
        self.runtime.transcript_callback = lambda text: self.event.emit('user', text)
        self.runtime.task_callback = self.task_event
        self.runtime.diagnostic_callback = lambda message: self.event.emit('log', message)
        self.backend = BackendController(self, auto_probe=auto_probe)
        self.backend.changed.connect(self.backend_changed)
        self.backend.log.connect(lambda text: self.send('log', text))
        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self.receive)
        self.process.readyReadStandardError.connect(self.drain)
        self.process.finished.connect(self.shutdown)
        self.event.connect(self.dispatch, Qt.QueuedConnection)
        self.worker = ThreadPoolExecutor(1, thread_name_prefix='mac-commands')
        self.controls = ThreadPoolExecutor(1, thread_name_prefix='mac-task-controls')
        self.encoder = ThreadPoolExecutor(1, thread_name_prefix='mac-preview')
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        self.page = 'home'
        self.phase = 'idle'
        self.voice_busy = False
        self.start_thread = None
        self.closing = self.closed = self.stop_backend = self.encoding = False
        self.tick = 0
        self.last_view = self.last_state = None
        self.last_overview = {}
        self.preview_at = self.frame_started = None
        self.submission_number = 0
        self.submission = {}

    def run(self, executable):
        """启动原生子进程，启动失败时关闭后端控制器并报告，避免两个窗口并发控制设备。"""
        self.process.start(str(executable), ['--stdio'])
        if not self.process.waitForStarted(5000):
            self.backend.close()
            raise RuntimeError('无法启动原生工作台')
        self.timer.start(100)
        return QCoreApplication.instance().exec()

    def drain(self):
        """消耗 AppKit 诊断输出，不把界面内容或输入回显到日志。"""
        self.process.readAllStandardError()

    def send(self, kind, payload=None):
        """仅主线程写管道，保留消息顺序，预览帧可丢弃，任务回执不可丢弃。"""
        if self.process.state() == QProcess.Running:
            self.process.write((json.dumps({'kind': kind, 'data': payload}, ensure_ascii=False,
                                           default=str, separators=(',', ':')) + '\n').encode('utf-8'))

    def receive(self):
        """逐行接收本应用子进程消息，原始 JSON 可能包含新密钥，不写日志。"""
        while self.process.canReadLine():
            raw = bytes(self.process.readLine())
            try:
                if len(raw) > 2 * 1024 * 1024:
                    raise ValueError('本次输入过大')
                self.command(json.loads(raw))
            except (TypeError, KeyError, json.JSONDecodeError):
                self.send('error', '无法解析原生工作台消息')
            except Exception as error:
                self.send('error', str(error))

    def dispatch(self, kind, data):
        """把设备、任务及模型回调排回主事件循环，过滤已停止会话的迟到预览。"""
        if kind == '_running':
            if self.phase in {'stopping', 'retry'}:
                return
            if data and self.runtime.running:
                self.phase = 'live'
            elif not data and not self.runtime.running and self.phase in {'starting', 'live'}:
                self.stop()
        elif kind == '_stopped':
            if data:
                self.phase = 'retry'
                self.send('error', data)
                if self.closing and self.process.state() == QProcess.Running:
                    self.closing = False
                    self.send('quitFailed')
                return
            self.phase = 'idle'
            self.config = replace(self.config, phone_vision_review=False)
            self.send('clearVideo')
            if self.closing:
                if not self.runtime.application_closing.is_set():
                    self.stop()
                else:
                    self.finish()
            elif self.stop_backend:
                self.stop_backend = False
                self.backend.stop()
        elif kind == '_submission':
            if self.submission.get('state') == 'pending' and self.submission.get('ticket') == data['ticket']:
                self.submission = data
                self.send('submission', data)
        elif kind == '_voice':
            self.voice_busy = False
            self.send('voiceSelection', data)
        elif kind == '_frame':
            self.encoding = False
            client, image = data
            started, self.frame_started = self.frame_started, None
            if not self.preview_live() or self.runtime.omni_client is not client or started is None:
                return
            if image and time.monotonic() - started < PREVIEW_TIMEOUT:
                self.preview_at = started
                self.send('frame', image)
            elif self.config.gateway_phone_usb:
                # 手机采集端已将超时旧图置空，不能再叠加一次界面等待时间。
                self.clear_preview()
        else:
            self.send(kind, data)

    def task_event(self, state, detail):
        """只投递文字、已验证报告及待选择站点，不通过进程桥转交记忆引用和工具参数。"""
        if state == 'task_restored':
            return
        if state == 'website_choices_cleared':
            self.event.emit('websites', None)
            return
        if detail.get('website'):
            self.event.emit('websites', detail['website'])
        if voice_event(state, detail) or state.startswith('speech_'):
            message = voice_notice(state, detail) or state + ' ' + str(detail.get('code', ''))
            self.event.emit('log', '语音 · ' + message)
            return
        if state.startswith('memory_') and not detail.get('answer'):
            return
        if detail.get('managed') and detail.get('task_id') and not detail.get('website'):
            if state in TASK_NOTICES:
                self.event.emit('notice', TASK_NOTICES[state])
            return
        self.event.emit('taskEvent', {'state': state, 'name': detail.get('name', ''),
                        'answer': detail.get('answer') or detail.get('code') or '',
                        'output': str(detail.get('output', ''))[:2000], 'path': detail.get('path')})

    def command(self, msg):
        """路由系统控件的显式动作，耗时任务和资料操作交给后台串行执行。"""
        cmd = msg['cmd']
        if self.closing:
            return
        if cmd == 'hello':
            snapshot = asdict(replace(self.config, brand_search_consent=False, phone_vision_review=False,
                                      phone_tools=False, phone_tools_consent=False))
            notices = {voice: {model: phone_tools_notice(model, voice) for model in BRAIN_LABELS}
                       for voice in ('gateway', 'bailian')}
            self.send('setup', {'config': snapshot, 'profile': self.profile, 'models': BRAIN_LABELS,
                                'phoneNotices': phone_notices(), 'phoneToolsNotices': notices})
            self.worker.submit(self.background, {'cmd': 'restore'})
        elif cmd == 'quit':
            self.shutdown()
        elif cmd == 'page':
            if msg['page'] not in {'home', 'tasks', 'memory', 'settings', 'logs', 'hidden'}:
                raise ValueError('无法识别这个工作台页面')
            if self.page == msg['page']:
                return
            self.page = msg['page']
            self.last_view = None
            if self.page != 'home':
                self.clear_preview()
            if self.page == 'memory':
                self.worker.submit(self.background, {'cmd': 'loadMemory'})
        elif cmd == 'testPhoneView':
            self.send('notice', request_view_test(self.runtime, self.config, msg.get('kind'),
                                                 self.preview_live(), self.fresh_preview()))
        elif cmd == 'backend':
            if self.backend.owned:
                if self.phase == 'idle' or self.config.omni_backend == 'bailian':
                    self.backend.stop()
                else:
                    self.stop_backend = True
                    self.stop()
            else:
                self.backend.start(self.profile)
        elif cmd == 'stop':
            self.stop()
        elif cmd in {'cancel', 'control'}:
            # 控制请求保持顺序，不排在记忆更新、文档导出和设备枚举之后。
            self.controls.submit(self.background, msg)
        elif cmd == 'website':
            if not self.runtime.choose_website(msg['token'], msg['index']):
                raise ValueError('候选已失效，请重新说出网址')
        elif cmd == 'forgetWebsites':
            if not self.runtime.forget_websites():
                raise ValueError('请在本地语音启动且任务空闲时清除网站缓存')
        elif cmd in {'brain', 'start', 'credentials', 'saveKey', 'voiceSelection', 'profile', 'localURL'}:
            if self.phase != 'idle':
                raise ValueError('停止语音后可修改模型和设置')
            if self.voice_busy:
                raise ValueError('请等待音色操作完成')
            self.configure(cmd, msg)
        elif cmd in {'submit', 'submissionStatus'}:
            self.submit_command(msg)
        elif cmd in {'docs', 'memory', 'devices'}:
            self.worker.submit(self.background, msg)

    def submit_command(self, msg):
        """一条管道按顺序签收编号。仅缓存最后一笔的状态，重复或查询包都不能再次创建任务。"""
        ticket = msg.get('ticket')
        if (not isinstance(ticket, str) or not 1 <= len(ticket) <= 18 or ticket.startswith('0')
                or not ticket.isascii() or not ticket.isdecimal()):
            raise ValueError('任务提交协议已变化，请重新打开工作台')
        if ticket == self.submission.get('ticket'):
            self.send('submission', self.submission)
            return
        if msg['cmd'] == 'submissionStatus' or int(ticket) <= self.submission_number:
            # 查询先于原包到达时封存该号，避免用户核对完「未受理」后才创建旧任务。
            self.submission_number = max(self.submission_number, int(ticket))
            self.send('submission', {'ticket': ticket, 'state': 'unknown'})
            return
        self.submission_number = int(ticket)
        if self.submission.get('state') == 'pending':
            self.send('submission', {'ticket': ticket, 'state': 'rejected', 'reason': '上一项请求仍在处理中，请稍后再试。'})
            return
        self.submission = {'ticket': ticket, 'state': 'pending'}
        try:
            if msg.get('model') != self.runtime.brain_model:
                raise ValueError('任务模型已变化，请重新核对')
            self.worker.submit(self.background, msg)
        except Exception as error:
            self.dispatch('_submission', dict(ticket=ticket, state='rejected', reason=str(error)[:240]))

    def configure(self, cmd, msg):
        """凭据只按需读取，保存留空时沿用原密钥，云端大脑和语音分别授权。"""
        if cmd == 'brain':
            model = msg['model']
            if model in CLOUD_MODELS and msg.get('consent') is not True:
                raise ValueError('需确认使用选中的百炼大脑')
            self.runtime.select_brain(model)
            self.send('brain', model)
        elif cmd == 'credentials':
            saved = BailianConfig.load()
            self.send('credentials', {'host': saved.api_host, 'exists': bool(saved.api_key),
                                      'voice': bailian_voice.controls(saved), 'voiceConsent': bailian_voice.CONSENT})
        elif cmd == 'voiceSelection':
            self.voice_busy = True
            self.worker.submit(self.manage_voice, msg)
        elif cmd == 'saveKey':
            key = msg['key'].strip() or BailianConfig.load().api_key
            BailianConfig(msg['host'].strip().lower(), key).save()
            self.send('saved', '百炼配置已保存到本机')
        elif cmd == 'profile':
            if self.backend.owned:
                raise ValueError('请先停止本窗口启动的后端')
            profile = {key: msg[key] for key in ('demo_dir', 'engine_dir', 'model_dir', 'verify_sha')}
            save_profile(profile)
            self.profile = profile
            self.send('saved', '后端路径已保存')
        elif cmd == 'localURL':
            from src.brain.lm_studio import LMStudioClient
            self.runtime.brain_url = LMStudioClient(msg['url'].strip()).base_url
        elif cmd == 'start':
            cfg = settings_for_start(self.config, msg['config'], self.runtime.brain_model, msg.get('consent'),
                                     image_consent=msg.get('imageConsent'), web_consent=msg.get('webConsent'),
                                     brand_consent=msg.get('brandConsent', False), brand_mode=msg.get('brandMode'),
                                     reverse_consent=msg.get('reverseConsent'), tools_consent=msg.get('toolsConsent'),
                                     tools_brain=msg.get('toolsBrain'),
                                     vision_review_consent=msg.get('visionReviewConsent', False))
            if cfg.omni_backend == 'gateway' and self.backend.state not in {'ready', 'external'}:
                raise ValueError('请先启动本地后端并等待就绪')
            if cfg.omni_video_enabled and not cfg.gateway_phone_usb:
                from .media import request_camera_permission
                request_camera_permission(cfg.gateway_camera)
            self.config = cfg
            self.phase = 'starting'
            # 先确认本次参数已锁定，极快的失败或停止也不能让两次 idle 状态吞掉启动回执。
            self.update()
            self.start_thread = threading.Thread(target=self.start, daemon=True, name='mac-voice-start')
            self.start_thread.start()

    def manage_voice(self, msg):
        """校验用户看到的业务空间，后台执行独立音色操作，失败也释放界面锁。"""
        try:
            settings = BailianConfig.load()
            if settings.api_host != msg.get('host'):
                raise ValueError('百炼业务空间已变化，请重新打开配置窗口')
            data = bailian_voice.manage(settings, msg.get('action'), msg.get('consent') is True)
        except Exception:
            data = dict(label='待核对', button='请重新打开配置', action='', message='无法完成音色操作，请重新打开百炼配置核对')
        self.event.emit('_voice', data)

    def background(self, msg):
        """不从采集线程或 UI 线程等待磁盘、模型、设备枚举与任务管理器。"""
        try:
            cmd = msg['cmd']
            if cmd == 'restore':
                self.runtime.start_tasks()
            elif cmd == 'loadMemory' and self.page == 'memory' and not self.closing:
                self.runtime.start_memory()
            elif cmd == 'devices':
                import sounddevice as sd
                self.event.emit('devices', [{'id': i, 'name': d['name'], 'input': d['max_input_channels'] > 0,
                                             'output': d['max_output_channels'] > 0} for i, d in enumerate(sd.query_devices())])
            elif cmd == 'submit':
                from src.brain.agent.action_policy import authorize
                from src.brain.agent.task_store import check_brain_inputs
                if not msg.get('ticket') or self.closing:
                    raise ValueError('本次任务提交已失效，请重新核对')
                inputs, text = msg['inputs'], msg['text'].strip()
                check_brain_inputs(msg['model'], inputs)
                authorize(inputs.get('actions'))
                if self.runtime.brain_model != msg['model']:
                    raise ValueError('任务模型已变化，请重新提交')
                if text:
                    if not 2 <= len(text) <= 4000:
                        raise ValueError('任务须为 2 至 4000 字')
                    ticket = msg['ticket']

                    def receipt(reason):
                        """记忆排队不代表已入库。异步回调只持有编号，拒绝时让原表单保留输入。"""
                        reply = dict(ticket=ticket, state='accepted')
                        if reason is not None:
                            reply.update(state='rejected', reason=reason[:240] or '任务未受理，请核对后再试。')
                        self.event.emit('_submission', reply)

                    if not self.runtime.submit_task(text, inputs, expected_model=msg['model'], on_receipt=receipt):
                        raise ValueError('任务未接受，请查看连接日志')
                else:
                    self.runtime.set_task_inputs(inputs)
                    self.event.emit('_submission', dict(ticket=msg['ticket'], state='accepted'))
            elif cmd == 'control':
                manager = self.runtime.tasks
                if manager is None or not manager.ready.is_set():
                    manager = self.runtime.start_tasks()
                task_action(manager, msg)
                self.event.emit('notice', '已处理任务操作')
            elif cmd == 'cancel':
                self.runtime.cancel_task()
            elif cmd == 'docs':
                value = checked_docs(self.runtime.start_tasks(), msg['id'], msg.get('name'))
                self.event.emit('docs', {'id': msg['id'], 'name': msg.get('name'), 'value': value})
            elif cmd == 'memory':
                op = msg['op']
                if op not in {'settings', 'pause', 'edit', 'delete', 'rebuild_index', 'resolve_pending'}:
                    raise ValueError('不支持的记忆操作')
                self.runtime.start_memory().request(op, **msg['values']).result(timeout=15)
                self.event.emit('notice', '记忆变更已保存')
        except Exception as error:
            if msg.get('cmd') == 'submit' and msg.get('ticket'):
                self.event.emit('_submission', dict(ticket=msg['ticket'], state='rejected', reason=str(error)[:240]))
            else:
                self.event.emit('error', str(error))

    def start(self):
        """后台启动语音，失败时走同一停止和清理流程。"""
        if self.phase != 'starting' or self.closing:
            return
        try:
            self.runtime.start(self.config)
        except Exception as error:
            if self.phase in {'stopping', 'retry'} or self.closing:
                return
            self.event.emit('error', str(error))
            self.event.emit('_running', False)

    def stop(self):
        """请求异步停止，旧启动线程退出并释放设备之前禁止再启动。"""
        if self.phase == 'stopping':
            return
        self.phase = 'stopping'
        self.clear_preview()

        def release():
            """先停止语音并处理启动竞态，关闭程序时再保存持久任务和记忆。"""
            try:
                self.runtime.stop()
                if self.start_thread:
                    self.start_thread.join(6)
                    if self.start_thread.is_alive():
                        raise RuntimeError('语音仍在启动，请稍后重试停止')
                if self.closing:
                    self.controls.shutdown(wait=True)
                    self.worker.shutdown(wait=True)
                    self.runtime.close()
                else:
                    self.runtime.stop()
                self.event.emit('_stopped', '')
            except Exception as error:
                self.event.emit('_stopped', str(error))

        threading.Thread(target=release, daemon=True, name='mac-voice-stop').start()

    def backend_changed(self, state, detail):
        """后端故障只结束使用它的会话，外部后端永远不接管。"""
        self.send('log', detail)
        if self.closing and self.phase == 'idle' and not self.backend.owned:
            self.finish()
        elif state == 'error' and self.config.omni_backend == 'gateway' and self.phase == 'live':
            self.stop()

    def encode(self, client):
        """一次只编码一帧本机预览，不保存录像，也不复用云端的发送队列。"""
        image = None
        try:
            import cv2
            frame = client.get_latest_frame()
            if frame is not None:
                ok, data = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 82])
                if ok:
                    image = base64.b64encode(data).decode('ascii')
        finally:
            self.event.emit('_frame', (client, image))

    def preview_live(self):
        """只允许首页读取当前已就绪连接的预览，切页、停止和重连立即失效。"""
        return (self.page == 'home' and self.phase == 'live' and self.runtime.running
                and self.runtime.omni_client is not None and self.runtime.state == 'ready'
                and self.config.omni_video_enabled and not self.closing)

    def fresh_preview(self):
        """从取帧开始计时，慢编码和丢帧都不能延长一次测试的有效期。"""
        return self.preview_at is not None and time.monotonic() - self.preview_at < PREVIEW_TIMEOUT

    def clear_preview(self):
        """移除显示和在途的旧帧，不影响对话记录、任务和待选择网站。"""
        self.frame_started = None
        if self.preview_at is not None:
            self.preview_at = None
            self.send('frame', '')

    def update(self):
        """仅状态变化时通知原生界面，页面不可见时不读取记忆和任务列表。"""
        runtime, client = self.runtime, self.runtime.omni_client
        ctx = runtime.context
        live = client and runtime.running and self.phase == 'live' and runtime.state == 'ready'
        preview = self.preview_live()
        if not preview or (self.preview_at is not None and not self.fresh_preview()):
            self.clear_preview()
        if preview and not self.encoding and self.process.bytesToWrite() < 262144:
            self.encoding = True
            self.frame_started = time.monotonic()
            self.encoder.submit(self.encode, client)
        home = self.page == 'home' and not self.closing
        audible = home and live
        elapsed = getattr(client, 'elapsed_seconds', None)
        seconds = elapsed() if home and runtime.running and callable(elapsed) else 0
        phone = bool(audible and self.config.gateway_phone_usb and callable(getattr(client, "playing_now", None)))
        test_ready, test_hint = phone_test_status(self.config, preview, self.fresh_preview())
        state = dict(phase=self.phase, state=runtime.state, backend=self.backend.state, owned=self.backend.owned,
                     testReady=test_ready, testHint=test_hint,
                     speaking=client.playing_now() if phone else bool(audible and ctx.is_speaking),
                     thinking=bool(audible and ctx.is_thinking), listening=phone or bool(audible and ctx.is_listening),
                     level=min(1, max(0, client.get_latest_mic_level() / .15)) if audible else 0, seconds=seconds)
        if self.last_state != state:
            self.send('state', state)
            self.last_state = state
        self.tick += 1
        if self.tick % 5 == 0 and not self.closing and self.page != 'hidden':
            overview = runtime.task_overview() if runtime.tasks else {}
            if self.last_overview != overview:
                self.last_overview = overview
                self.send('taskOverview', overview)
            view = None
            if self.page == 'tasks' and runtime.tasks and runtime.tasks.ready.is_set():
                view = task_snapshot(runtime.tasks)
            elif self.page == 'memory' and runtime.memory:
                view = runtime.memory.view()
            if view is not None and view != self.last_view:
                self.last_view = view
                self.send(self.page, view)

    def shutdown(self, *_):
        """正常退出或原生窗口异常消失时均停止本机资源。"""
        if self.closed:
            QCoreApplication.quit()
        elif not self.closing:
            self.closing = True
            self.stop()

    def finish(self):
        """仅回收本窗口拥有的后端，确认回收后才允许原生窗口退出。"""
        if self.backend.owned:
            if self.backend.state != 'stopping':
                self.backend.stop()
            return
        if self.closed:
            return
        self.closed = True
        self.timer.stop()
        self.encoder.shutdown(wait=False)
        self.backend.close()
        if self.process.state() == QProcess.Running:
            self.send('quitReady')
        else:
            QCoreApplication.quit()


def run_native(config, executable):
    """启动无窗口的 QtCore 协调器，所有可视界面由 SwiftUI 提供。"""
    app = QCoreApplication.instance() or QCoreApplication(sys.argv)
    app.setApplicationName('J.A.C.')
    host = MacHost(config)
    return host.run(executable)
