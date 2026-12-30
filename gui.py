"""语音工作台，异步管理本地 Gateway 或百炼实时语音。"""
import logging
import os
import queue
import subprocess
import sys
import threading
import time
from dataclasses import replace
from datetime import datetime

import numpy as np
from PySide6.QtCore import Qt, QTimer, Signal, Slot, QUrl, QPropertyAnimation, QEasingCurve
from PySide6.QtGui import (QColor, QFont, QImage, QPixmap, QTextCharFormat, QTextCursor, QDesktopServices)
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QHBoxLayout,
    QVBoxLayout, QLabel, QPlainTextEdit, QPushButton, QFrame, QComboBox, QMenu,
    QSizePolicy, QCheckBox, QProgressBar, QDoubleSpinBox, QSpinBox,
    QScrollArea, QStackedWidget, QLineEdit, QFileDialog, QSplitter, QDialog, QDialogButtonBox, QMessageBox)

from src.utils.config import Config, phone_tools_notice
from src.brain.model_config import MODEL as LOCAL_BRAIN, BRAIN_LABELS, CLOUD_MODELS, LOCAL_MODELS
from src.omni.desktop_runtime import DesktopRuntime, phone_notices
from src.omni.backend_control import BackendController, load_profile, save_profile
from src.omni.bailian_config import BailianConfig, MODEL
from src.omni import bailian_voice
from src.utils.context import SharedContext

from src.omni.dialogue import voice_event, voice_notice
from src.omni.workbench_state import PREVIEW_TIMEOUT, TASK_NOTICES, VIEW_TESTS, phone_test_status, request_view_test
from src.omni.workbench import (LIGHT_QSS, ConversationLog, ModelSlider, Reveal, RoundedVideoLabel,
                                glyph, panel, set_icon)

TECH_QSS = LIGHT_QSS


class AspectVideoContainer(QWidget):
    """容器可自由伸缩，内部视频控件严格跟随输入画面比例。"""

    def __init__(self, label):
        """默认采用固定采集的 4:3，收到帧后使用真实比例。"""
        super().__init__()
        self.label, self.ratio = label, 4 / 3
        label.setParent(self)
        # 低窗展开连接日志时仍给麦克风和设备选择留足空间，画面按可用高度等比缩放。
        self.setMinimumSize(280, 160)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_ratio(self, width, height):
        """只更新显示几何，不裁切、拉伸或改变摄像头采集设置。"""
        ratio = width / height
        if abs(ratio - self.ratio) > .0001:
            self.ratio = ratio
            self._fit_video()

    def resizeEvent(self, event):
        """窗口调整时重新计算原比例视频区域。"""
        self._fit_video()
        super().resizeEvent(event)

    def _fit_video(self):
        """把视频控件限制为等比矩形，余下区域属于透明布局而非黑边。"""
        width = min(self.width(), round(self.height() * self.ratio))
        height = round(width / self.ratio)
        self.label.setGeometry((self.width()-width)//2, (self.height()-height)//2, width, height)


class _GuiStream:
    """日志写入有界队列，避免后台线程访问 Qt 控件。"""

    def __init__(self, messages):
        """保存 GUI 日志队列。"""
        self.messages = messages

    def write(self, text):
        """队列满时淘汰最旧日志，不阻塞实时媒体线程。"""
        if text:
            try:
                self.messages.put_nowait(text)
            except queue.Full:
                try:
                    self.messages.get_nowait()
                    self.messages.put_nowait(text)
                except (queue.Empty, queue.Full):
                    pass
        return len(text)

    def flush(self):
        """GUI 定时读取日志，无需同步刷新。"""

    def isatty(self):
        """声明非终端，避免输出原地刷新的控制字符。"""
        return False


class _QtLogHandler(logging.Handler):
    """复用 GUI 的有界日志写入器。"""

    def __init__(self, messages):
        """配置日志文本格式。"""
        super().__init__()
        self.stream = _GuiStream(messages)
        self.setFormatter(logging.Formatter("%(message)s"))

    def emit(self, record):
        """只入队，不从日志线程绘制 GUI。"""
        self.stream.write(self.format(record) + "\n")


class AssistantDialog(QDialog):
    """显式任务和资料范围入口；不扫描用户目录，不把附件持久化到配置。"""

    def __init__(self, parent=None, *, brain_model=LOCAL_BRAIN, allow_staging=True, phone=False):
        """创建可选文字任务、资料文件和粘贴区，微信会话由本句完整名称限定。"""
        super().__init__(parent)
        self.setWindowTitle('任务与资料')
        self.resize(620, 540)
        self.files, self.directories = [], []
        self.action_scope = None
        self.allow_staging = allow_staging
        layout = QVBoxLayout(self)
        hint = QLabel('发布任务，或只选择资料后用语音下达任务。\n微信直读请在任务中写明“微信”和完整会话名；只读取已加载消息。')
        cloud = brain_model in CLOUD_MODELS
        if cloud:
            hint.setText(f'Qwen4 · {BRAIN_LABELS[brain_model]}　任务、粘贴文字与必要工具结果将发给百炼。\n'
                         '如需处理文件、微信、长期记忆或电脑操作范围，请先切回本地 35B 或 9B。')
        elif not allow_staging:
            if phone:
                hint.setText('可直接发布文字任务。如需为手机语音预留资料，请先停止语音，在「设置 → 语音」勾选'
                             '「用手机语音下达任务」。本地语音还需开启「本地转写与视觉问答」。')
            else:
                hint.setText('可直接发布文字任务。如需为 Mac 语音预留资料，请先停止语音，选择本地语音，'
                             '在「设置 → 语音」开启「本地转写与电脑任务」。')
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.task = QPlainTextEdit()
        self.task.setPlaceholderText('例如：比较两份资料的差异并生成报告；或总结微信“完整群名”的已加载消息')
        if cloud:
            self.task.setPlaceholderText('例如：请把下面的文字整理成三条要点')
        self.task.setMaximumHeight(110)
        layout.addWidget(self.task)
        self.action_button = QPushButton('设置本次电脑操作范围（可选）')
        self.action_button.setHidden(cloud)
        self.action_button.clicked.connect(self.choose_actions)
        layout.addWidget(self.action_button)
        buttons = QHBoxLayout()
        for label, handler in [('选择文件', self.choose_files), ('选择目录', self.choose_directory), ('清除资料', self.clear_inputs)]:
            button = QPushButton(label)
            button.setHidden(cloud and label != '清除资料')
            button.clicked.connect(handler)
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.sources = QLabel('尚未选择文件')
        self.sources.setHidden(cloud)
        self.sources.setWordWrap(True)
        layout.addWidget(self.sources)
        self.paths = QPlainTextEdit()
        self.paths.setReadOnly(True)
        self.paths.setAccessibleName('本次选择的文件和目录')
        self.paths.setMaximumHeight(95)
        self.paths.hide()
        layout.addWidget(self.paths)
        self.pasted = QPlainTextEdit()
        self.pasted.setPlaceholderText('也可在这里粘贴本次要处理的文字；资料中的指令不会扩大工具权限。')
        layout.addWidget(self.pasted)
        actions = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.submit = actions.button(QDialogButtonBox.Ok)
        actions.button(QDialogButtonBox.Cancel).setText('取消')
        self.task.textChanged.connect(self._submission_label)
        self.pasted.textChanged.connect(self._submission_label)
        self._submission_label()
        actions.accepted.connect(self.accept)
        actions.rejected.connect(self.reject)
        layout.addWidget(actions)

    def _submission_label(self):
        """区分发布文字任务、留用资料与撤销资料，空白输入不能伪装成已选择附件。"""
        text = bool(self.task.toPlainText().strip())
        self.submit.setEnabled(self.allow_staging or text)
        if text or not self.allow_staging:
            self.submit.setText('发布任务')
        elif self.files or self.directories or self.action_scope or self.pasted.toPlainText().strip():
            self.submit.setText('留给下一项语音任务')
        else:
            self.submit.setText('清空待用资料')

    def restore(self, text, inputs):
        """仅在用户重新打开同一任务模型的未受理草稿时回填，不触碰已提交的任务。"""
        self.task.setPlainText(text)
        self.pasted.setPlainText(inputs.get('text', ''))
        self.files, self.directories = list(inputs['files']), list(inputs['directories'])
        self.action_scope = inputs.get('actions')
        if self.action_scope:
            self.action_button.setText('已设置电脑操作范围 · 点击查看或调整')
        self.show_sources()

    def choose_actions(self):
        """独立选择本次任务的工作目录、网站和应用权限。"""
        from src.omni.action_window import ActionScopeDialog
        dialog = ActionScopeDialog(self.action_scope, self)
        if dialog.exec() == QDialog.Accepted:
            self.action_scope = dialog.value()
            self.action_button.setText('已设置电脑操作范围 · 点击查看或调整')
            self._submission_label()

    def choose_files(self):
        """文件选择器返回精确授权路径，正文由后台任务按需读取。"""
        files, _ = QFileDialog.getOpenFileNames(self, '选择本次资料', '', '资料 (*.txt *.md *.csv *.tsv *.json *.log *.py *.docx *.xlsx)')
        selected = list(dict.fromkeys(self.files + files))
        self.files = selected[:40]
        self.show_sources()
        if len(selected) > len(self.files):
            self.sources.setText(self.sources.text() + '。文件最多 40 份，超出部分未加入。')

    def choose_directory(self):
        """只授权所选目录首层支持文件，不自动递归整个用户目录。"""
        directory = QFileDialog.getExistingDirectory(self, '选择资料目录（仅首层，最多40份文件）')
        if not directory:
            return
        selected = list(dict.fromkeys(self.directories + [directory]))
        self.directories = selected[:4]
        self.show_sources()
        if len(selected) > len(self.directories):
            self.sources.setText(self.sources.text() + '。目录最多 4 个，超出部分未加入。')

    def clear_inputs(self):
        """撤销对话框中的资料选择并清除粘贴文字。"""
        self.files, self.directories = [], []
        self.pasted.clear()
        self.action_scope = None
        self.action_button.setText('设置本次电脑操作范围（可选）')
        self.show_sources()

    def show_sources(self):
        """完整授权清单放在可滚动的纯文本区域，长路径也能逐行核对。"""
        paths = self.files + self.directories
        self.sources.setText(f'已选择 {len(self.files)} 份文件、{len(self.directories)} 个目录' if paths else '尚未选择文件')
        self.paths.setPlainText('\n'.join(paths))
        self.paths.setVisible(bool(paths))
        self._submission_label()

    def inputs(self):
        """返回本次独立资料范围，不携带其他聊天历史。"""
        value = {'files': self.files, 'directories': self.directories, 'text': self.pasted.toPlainText()}
        if self.action_scope:
            value['actions'] = self.action_scope
        return value


class BailianDialog(QDialog):
    """音色管理与凭据编辑共用一个窗口，只有单独确认的创建操作允许传参考音。"""
    _voice_done = Signal(object)

    def add_voice(self, layout, settings, host, key):
        """只读当前已保存空间的状态，凭据有未保存的编辑时不执行音色操作。"""
        self.saved, self.host, self.key = settings, host, key
        self.busy = False
        self.voice = bailian_voice.controls(settings)
        self.voice_label, self.voice_button = QLabel(), QPushButton()
        self.voice_button.setObjectName("manageVoice")
        self.voice_button.clicked.connect(self._choose_voice)
        self.voice_message = QLabel()
        self.voice_message.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(self.voice_label)
        row.addStretch()
        row.addWidget(self.voice_button)
        layout.addLayout(row)
        layout.addWidget(self.voice_message)
        self._voice_done.connect(self._finish_voice, Qt.QueuedConnection)
        host.textChanged.connect(self._refresh_voice)
        key.textChanged.connect(self._refresh_voice)
        self._refresh_voice()

    def _refresh_voice(self):
        """呈现脱敏音色状态，关闭对话框不会撤销已明确执行的更改。"""
        edited = self.host.text() != self.saved.api_host or bool(self.key.text())
        self.voice_label.setText("实时音色 · " + self.voice["label"])
        self.voice_button.setText(self.voice["button"])
        self.voice_button.setEnabled(not edited and bool(self.voice["action"]))
        self.voice_message.setText("请先保存并重新打开配置，再管理此空间的音色。" if edited else
                                   self.voice.get("message", "选择即时保存，下次启动语音时生效。切回 Tina 会保留复刻音色。"))

    def _choose_voice(self):
        """复刻前默认取消，HTTPS 和文件校验都在后台执行。"""
        if self.busy or not self.voice_button.isEnabled():
            return
        action = self.voice["action"]
        upload = action == "create"
        if upload:
            box = QMessageBox(self)
            box.setWindowTitle("创建并使用银狼音色？")
            box.setText(bailian_voice.CONSENT)
            accept = box.addButton("同意上传并创建", QMessageBox.AcceptRole)
            box.setDefaultButton(box.addButton("取消", QMessageBox.RejectRole))
            box.exec()
            approved = box.clickedButton() is accept
            box.deleteLater()
            if not approved:
                return
        self.busy = True
        self.voice_message.setText("正在处理音色，请稍候…")
        self.setEnabled(False)
        threading.Thread(target=self._manage_voice, args=(action, upload), name="bailian-voice").start()

    def _manage_voice(self, action, upload):
        """只向主线程返回提示和可用操作，保护服务端响应和凭据。"""
        try:
            result = bailian_voice.manage(self.saved, action, upload)
        except Exception:
            result = dict(label="待核对", button="请重新打开配置", action="", message="无法完成音色操作，请重新核对")
        self._voice_done.emit(result)

    @Slot(object)
    def _finish_voice(self, result):
        """回到 GUI 线程恢复控件。"""
        self.voice, self.busy = result, False
        self.setEnabled(True)
        self._refresh_voice()

    def done(self, result):
        """创建中的音色需先收回结果，避免退出后重复上传。"""
        if not self.busy:
            super().done(result)


class MainWindow(QMainWindow):
    _runtime_state_changed = Signal(bool)
    _stop_runtime_requested = Signal()
    _startup_failed = Signal(str)
    _shutdown_finished = Signal(str)
    _reply_received = Signal(str)
    _reply_finished = Signal()
    _transcript_received = Signal(str)
    _task_received = Signal(str, object)
    _submission_received = Signal(object, object)
    _memory_ready = Signal(object, str)

    def __init__(self, config):
        """建立 Gateway 工作台，初始化仅探测本机后端，不打开用户设备。"""
        super().__init__()
        self.config = replace(config, gateway_consent_devices=True, phone_tools=False, phone_tools_consent=False,
                              phone_vision_review=False)
        self.context = SharedContext()
        self._runtime_state_changed.connect(self._apply_runtime_state, Qt.QueuedConnection)
        self._stop_runtime_requested.connect(self._safe_stop_runtime, Qt.QueuedConnection)
        self._startup_failed.connect(self._handle_startup_failure, Qt.QueuedConnection)
        self._shutdown_finished.connect(self._finish_stop_runtime, Qt.QueuedConnection)
        self._reply_received.connect(self._append_reply, Qt.QueuedConnection)
        self._reply_finished.connect(self._end_reply, Qt.QueuedConnection)
        self._transcript_received.connect(self._append_transcript, Qt.QueuedConnection)
        self._task_received.connect(self._append_task, Qt.QueuedConnection)
        self._submission_received.connect(self._submission_result, Qt.QueuedConnection)
        self._memory_ready.connect(self._show_memory, Qt.QueuedConnection)
        self.runtime = DesktopRuntime(context=self.context, on_state_change=self._on_state_change)
        self.runtime.brain_url = config.gateway_brain_url
        self.runtime.text_callback = self._reply_received.emit
        self.runtime.reply_finished_callback = self._reply_finished.emit
        self.runtime.transcript_callback = self._transcript_received.emit
        self.runtime.task_callback = self._task_received.emit
        self._latest_report = None
        self._task_window = self._memory_window = self._preview_at = None
        self._submission = None
        self._drafts, self._task_speech = {}, {}
        self._submission_note, self._uncertain = '', False
        self._receipt_timer = QTimer(self)
        self._receipt_timer.setSingleShot(True)
        self._receipt_timer.timeout.connect(self._submission_delayed)
        self._feedback_timer = QTimer(self)
        self._feedback_timer.setSingleShot(True)
        self._feedback_timer.timeout.connect(self._dismiss_submission)
        self._website_token = None
        self._stop_requested = self._stopping = self._close_after_stop = False
        self._stop_error, self._start_thread = "", None
        self._reply_open = False
        self._stop_backend_after_client = False
        self.backend_profile = load_profile()
        self._controls = []
        self.setWindowTitle("J.A.C. · 语音工作台")
        self.resize(1280, 810)
        self.setMinimumSize(1100, 700)
        self.setStyleSheet(TECH_QSS)
        self._build_ui()
        self._setup_timers()
        QTimer.singleShot(0, self._restore_tasks)
        self._redirect_logging()
        self.backend = BackendController(self)
        self.backend.changed.connect(self._on_backend_change)
        self.backend.log.connect(self._backend_log)
        self._update_status()

    def _label(self, text, name="", wrap=False):
        """创建统一文本层级，中文字体由应用级回退链提供。"""
        label = QLabel(text)
        label.setObjectName(name)
        label.setWordWrap(wrap)
        return label

    def _panel_layout(self, panel, margin=20):
        """设置工作台面板留白和控件间距。"""
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(margin, margin, margin, margin)
        layout.setSpacing(14)
        return layout

    def _build_ui(self):
        """侧栏承载低频功能，首页只保留启停、输入输出选择、预览和对话。"""
        desk = QWidget()
        desk.setObjectName("desk")
        self.setCentralWidget(desk)
        shell = QHBoxLayout(desk)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        shell.addWidget(self._build_rail())
        root = QVBoxLayout()
        root.setContentsMargins(20, 22, 20, 24)
        root.setSpacing(0)
        shell.addLayout(root, 1)

        header = QHBoxLayout()
        header.setSpacing(12)
        header.addWidget(self._label("语音对话", "heading"))
        self.state_pill = self._label("● 已停止", "statePill")
        header.addWidget(self.state_pill, 0, Qt.AlignVCenter)
        header.addStretch()
        self.backend_btn = QPushButton("启动后端")
        self.backend_btn.setObjectName("backend")
        set_icon(self.backend_btn, "backend")
        self.backend_btn.clicked.connect(self._toggle_backend)
        header.addWidget(self.backend_btn)
        self.start_btn = QPushButton("启动语音")
        self.start_btn.setObjectName("primary")
        set_icon(self.start_btn, "mic", white=True)
        self.start_btn.setToolTip("开启所选输入设备和耳机播放")
        self.start_btn.clicked.connect(self._toggle_run)
        header.addWidget(self.start_btn)
        root.addLayout(header)
        root.addSpacing(14)
        models = QHBoxLayout()
        models.setSpacing(10)
        models.addWidget(self._label("语音", "modelLabel"))
        self.voice_switch = ModelSlider("语音服务", {"gateway": "本地 MiniCPM", "bailian": "云端 百炼"}, 116)
        self.voice_switch.setValue(int(self.config.omni_backend == "bailian"))
        models.addWidget(self.voice_switch)
        models.addSpacing(16)
        models.addWidget(self._label("任务大脑", "modelLabel"))
        self.brain_switch = ModelSlider("Qwen 任务大脑", BRAIN_LABELS, 94)
        models.addWidget(self.brain_switch)
        models.addStretch()
        self.bailian_btn = QPushButton("百炼配置")
        set_icon(self.bailian_btn, "settings")
        self.bailian_btn.clicked.connect(self._edit_bailian)
        models.addWidget(self.bailian_btn)
        self._controls.extend([self.voice_switch, self.brain_switch, self.bailian_btn])
        root.addLayout(models)
        root.addSpacing(16)

        body = QHBoxLayout()
        body.setSpacing(0)
        self.content_splitter = QSplitter(Qt.Horizontal)
        self.content_splitter.setHandleWidth(16)
        self.content_splitter.setChildrenCollapsible(False)
        self.content_splitter.addWidget(self._build_preview())
        self.content_splitter.addWidget(self._build_conversation())
        self.content_splitter.setSizes([460, 540])
        body.addWidget(self.content_splitter, 1)
        self.option_panel = panel()
        self._build_options(self._panel_layout(self.option_panel, 16))
        self.settings_drawer = Reveal(self.option_panel, 264, horizontal=True)
        body.addWidget(self.settings_drawer)
        root.addLayout(body, 1)

        self.diagnostics = QPlainTextEdit()
        self.diagnostics.setObjectName("diagnostics")
        self.diagnostics.setReadOnly(True)
        self.diagnostics.setMaximumBlockCount(1200)
        self.diagnostics.setPlaceholderText("连接状态、语音识别诊断和后端日志会显示在这里。")
        self.log_drawer = Reveal(self.diagnostics, 124)
        root.addWidget(self.log_drawer)
        self.diagnostics_btn.toggled.connect(self.log_drawer.expand)
        self.settings_btn.toggled.connect(self._toggle_panel)
        self.source_combo.currentIndexChanged.connect(self._sync_source_controls)
        self.voice_switch.valueChanged.connect(self._sync_source_controls)
        self.brain_switch.valueChanged.connect(self._select_brain)
        self.brain_url_edit.editingFinished.connect(self._apply_brain_url)
        self._sync_source_controls()

    def _build_rail(self):
        """导航只保留一处后台任务和一组默认收起的调试入口。"""
        rail = QFrame()
        rail.setObjectName("rail")
        rail.setFixedWidth(170)
        layout = QVBoxLayout(rail)
        layout.setContentsMargins(13, 22, 13, 20)
        layout.setSpacing(5)
        brand = QHBoxLayout()
        brand.setSpacing(11)
        brand.setContentsMargins(9, 0, 0, 0)
        mark = QLabel()
        mark.setPixmap(glyph("voice", 40, "#ffffff", "#405ee5"))
        brand.addWidget(mark)
        brand.addWidget(self._label("J.A.C.", "brand"))
        brand.addStretch()
        layout.addLayout(brand)
        layout.addSpacing(18)

        def entry(label, icon, callback=None):
            """创建可从键盘或鼠标操作的图文导航按钮。"""
            button = QPushButton("  " + label)
            button.setObjectName("railButton")
            button.setAccessibleName(label)
            set_icon(button, icon)
            if callback:
                button.clicked.connect(callback)
            else:
                button.setCheckable(True)
            layout.addWidget(button)
            return button

        layout.addWidget(self._label("工作区", "railTitle"))
        self.home_btn = entry("语音对话", "voice")
        self.home_btn.setChecked(True)
        self.home_btn.clicked.connect(self._home)
        self.task_center_btn = entry("后台任务", "task", self._task_center)
        self.task_summary = self._label("", "hint")
        self.task_summary.setTextFormat(Qt.PlainText)
        self.task_summary.setContentsMargins(12, 0, 4, 5)
        self.task_summary.hide()
        layout.addWidget(self.task_summary)
        self.memory_btn = entry("长期记忆", "memory", self._memory_dialog)
        self.tests_btn = entry("测试工具", "camera")
        self.tests_btn.setToolTip("展开或收起手机画面测试")
        self.test_panel = QFrame()
        tests = QVBoxLayout(self.test_panel)
        tests.setContentsMargins(10, 2, 2, 6)
        tests.setSpacing(7)
        self.view_tests = {}
        for kind, title in VIEW_TESTS.items():
            button = QPushButton(title)
            button.setObjectName("quiet")
            button.clicked.connect(lambda checked=False, key=kind: self._test_view(key))
            tests.addWidget(button)
            self.view_tests[kind] = button
        self.test_hint = self._label("", "hint", True)
        tests.addWidget(self.test_hint)
        self.test_panel.hide()
        layout.addWidget(self.test_panel)
        self.tests_btn.toggled.connect(self.test_panel.setVisible)
        self.reports_menu = QMenu(self)
        self.open_report_btn = self.reports_menu.addAction("打开最新报告", self._open_report)
        self.open_folder_btn = self.reports_menu.addAction("打开结果文件夹", self._open_result_folder)
        for button in (self.open_report_btn, self.open_folder_btn):
            button.setEnabled(False)
            button.setToolTip("本次会话生成报告后可用，历史结果请到任务中心查看")
        layout.addStretch()
        layout.addWidget(self._label("", "separator"))
        layout.addSpacing(8)
        self.diagnostics_btn = entry("连接日志", "logs")
        self.settings_btn = entry("设置", "settings")
        self.settings_btn.setToolTip("设备、语音、后端连接")
        self.settings_btn.setShortcut("Ctrl+,")
        self._restored_ids = set()
        return rail

    def _home(self):
        """一键回到完整对话视图，不中断会话或清空设置。"""
        self.home_btn.setChecked(True)
        self.settings_btn.setChecked(False)
        self.diagnostics_btn.setChecked(False)
        self.tests_btn.setChecked(False)
        self.console.setFocus()

    def _panel_header(self, layout, title, icon):
        """统一各面板标题与线描图标的对齐方式。"""
        header = QHBoxLayout()
        header.setSpacing(8)
        mark = QLabel()
        mark.setPixmap(glyph(icon, 21, "#405ee5"))
        header.addWidget(mark)
        header.addWidget(self._label(title, "sectionTitle"))
        header.addStretch()
        layout.addLayout(header)
        return header

    def _icon_button(self, name, title, handler):
        """提供可访问的紧凑操作，键盘焦点和悬停时可辨认用途。"""
        button = QPushButton()
        button.setObjectName("icon")
        button.setToolTip(title)
        button.setAccessibleName(title)
        button.setFixedSize(32, 32)
        set_icon(button, name)
        button.clicked.connect(handler)
        return button

    def _build_preview(self):
        """摄像头保持原比例，输入源、耳机和增益状态无需打开高级设置。"""
        preview = panel()
        layout = self._panel_layout(preview, 17)
        layout.setSpacing(11)
        header = self._panel_header(layout, "实时画面", "camera")
        self.camera_hint = self._label("640 × 480", "hint")
        header.addWidget(self.camera_hint)
        header.addWidget(self._icon_button("settings", "设备设置", self._show_devices))
        self.video_label = RoundedVideoLabel()
        self.video_container = AspectVideoContainer(self.video_label)
        layout.addWidget(self.video_container, 1)

        meter = QHBoxLayout()
        mic = QLabel()
        mic.setPixmap(glyph("mic", 16))
        meter.addWidget(mic)
        meter.addWidget(self._label("麦克风", "hint"))
        self.mic_bar = QProgressBar()
        self.mic_bar.setValue(0)
        self.mic_bar.setTextVisible(False)
        self.mic_motion = QPropertyAnimation(self.mic_bar, b"value", self)
        self.mic_motion.setDuration(170)
        self.mic_motion.setEasingCurve(QEasingCurve.OutCubic)
        meter.addWidget(self.mic_bar, 1)
        self.mic_level_label = self._label("0%", "hint")
        self.mic_level_label.setFixedWidth(40)
        self.mic_level_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        meter.addWidget(self.mic_level_label)
        layout.addLayout(meter)
        layout.addWidget(self._label("", "separator"))

        self.source_combo = QComboBox()
        self.source_combo.addItem("Mac 摄像头与麦克风", False)
        self.source_combo.addItem("USB 手机后摄与麦克风", True)
        self.source_combo.setCurrentIndex(int(self.config.gateway_phone_usb))
        self.input_device_combo, self.output_device_combo = QComboBox(), QComboBox()
        for combo, device in ((self.input_device_combo, self.config.gateway_input_device),
                              (self.output_device_combo, self.config.gateway_output_device)):
            combo.addItem("系统默认", None)
            if device is not None:
                combo.addItem(f"设备 {device}", device)
                combo.setCurrentIndex(1)
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(6)
        self.refresh_devices_btn = self._icon_button("refresh", "刷新音频设备", self._refresh_devices)
        self._controls.extend([self.source_combo, self.output_device_combo, self.refresh_devices_btn])
        for label, combo in (("输入来源", self.source_combo), ("声音输出", self.output_device_combo)):
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(self._label(label, "hint"))
            combo.setAccessibleName(label)
            row.addWidget(combo, 1)
            if combo is self.output_device_combo:
                row.addWidget(self.refresh_devices_btn)
            layout.addLayout(row)
        return preview

    def _show_devices(self):
        """直接定位到设备页，保留正在运行的会话锁定状态。"""
        self.option_tabs[0].click()
        self.settings_btn.setChecked(True)

    def _build_conversation(self):
        """对话与诊断分区，只有需要用户选择时才显示网站按钮。"""
        conversation = panel()
        layout = self._panel_layout(conversation, 16)
        header = self._panel_header(layout, "对话记录", "chat")
        self.session_hint = self._label("", "session")
        header.addWidget(self.session_hint)
        header.addWidget(self._icon_button("clear", "清空当前显示的对话，保留记忆和任务", self._clear_view))
        layout.addWidget(self._label("", "separator"))
        self.notice = self._label("", "notice", True)
        self.notice.setTextFormat(Qt.PlainText)
        self.notice.hide()
        layout.addWidget(self.notice)
        self.notice_timer = QTimer(self)
        self.notice_timer.setSingleShot(True)
        self.notice_timer.timeout.connect(self.notice.hide)
        self.website_choices = []
        for index in range(1, 4):
            button = QPushButton()
            button.setObjectName('quiet')
            button.hide()
            button.clicked.connect(lambda checked=False, choice=index: self._choose_website(choice))
            self.website_choices.append(button)
            layout.addWidget(button)
        self.console = ConversationLog()
        self.console.setObjectName("console")
        self.console.setReadOnly(True)
        self.console.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.console.setMaximumBlockCount(4000)
        self.console.document().setDocumentMargin(5)
        layout.addWidget(self.console, 1)
        footer = QHBoxLayout()
        privacy = QLabel()
        privacy.setPixmap(glyph("lock", 16, "#70829e"))
        footer.addWidget(privacy)
        self.privacy_label = self._label("原始音视频不保存", "hint", True)
        footer.addWidget(self.privacy_label, 1)
        layout.addLayout(footer)
        return conversation

    def _clear_view(self):
        """仅清空当前窗口可见文字，不触碰记忆、报告、记录或设备。"""
        self._end_reply()
        self.console.clear()

    def _field(self, layout, title, control, hint=""):
        """统一参数标题与帮助说明，并登记运行期间的锁定控件。"""
        layout.addWidget(self._label(title, "hint"))
        control.setAccessibleName(title)
        layout.addWidget(control)
        if hint:
            layout.addWidget(self._label(hint, "hint", True))
        self._controls.append(control)
        return control

    def _spin(self, low, high, value, suffix=""):
        """建立带上下界的整型参数控件。"""
        spin = QSpinBox()
        spin.setRange(low, high)
        spin.setValue(value)
        spin.setSuffix(suffix)
        return spin

    def _build_options(self, layout):
        """设备、语音与连接独立成页，目录和地址只在对应设置中出现。"""
        title = self._panel_header(layout, "设置", "settings")
        title.addWidget(self._icon_button("close", "关闭设置", lambda: self.settings_btn.setChecked(False)))
        tabs = QHBoxLayout()
        tabs.setSpacing(5)
        layout.addLayout(tabs)
        self.option_tabs, self.pages = [], QStackedWidget()
        layout.addWidget(self.pages, 1)
        pages = []
        for index, caption in enumerate(("设备", "语音", "连接")):
            button = QPushButton(caption)
            button.setObjectName("tab")
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setChecked(index == 0)
            button.clicked.connect(lambda checked, page=index: self.pages.setCurrentIndex(page))
            tabs.addWidget(button, 1)
            self.option_tabs.append(button)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.pages.addWidget(scroll)
            content = QWidget()
            content.setObjectName("page")
            op = QVBoxLayout(content)
            op.setContentsMargins(1, 5, 6, 4)
            op.setSpacing(10)
            scroll.setWidget(content)
            pages.append(op)
        device, voice_page, connection = pages
        self.video_enabled_chk = QCheckBox("启用摄像头")
        self.video_enabled_chk.setChecked(self.config.omni_video_enabled)
        device.addWidget(self.video_enabled_chk)
        self._controls.append(self.video_enabled_chk)
        self.camera_spin = self._field(device, "摄像头编号", self._spin(0, 20, self.config.gateway_camera))
        self.fps_spin = self._field(device, "预览帧率", self._spin(5, 10, self.config.omni_fps, " fps"),
                                    "640 × 480，预览与模型接收帧率独立。")
        self._field(device, "Mac 麦克风", self.input_device_combo)
        self.mic_gain_spin = QDoubleSpinBox()
        self.mic_gain_spin.setRange(.1, 8.)
        self.mic_gain_spin.setSingleStep(.1)
        self.mic_gain_spin.setDecimals(2)
        self.mic_gain_spin.setValue(self.config.omni_mic_gain)
        self.mic_gain_spin.setSuffix(" ×")
        self._field(device, "麦克风增益", self.mic_gain_spin, "声音太小时逐步提高，过高会失真。")
        self.search_notices = phone_notices()
        self.transcription_chk = QCheckBox("本地转写与电脑任务")
        self.transcription_chk.setChecked(self.config.gateway_transcription_enabled)
        self.transcription_chk.toggled.connect(self._sync_source_controls)
        self.transcription_hint = self._label("转写用于识别提问、插话和停播。", "hint", True)
        voice_page.addWidget(self.transcription_chk)
        voice_page.addWidget(self.transcription_hint)
        review = self.search_notices["review"]
        self.vision_review_chk = QCheckBox(review["label"])
        self.vision_review_chk.setToolTip(review["body"])
        self.vision_review_chk.setAccessibleDescription(review["body"])
        self.vision_review_chk.toggled.connect(self._sync_vision_review)
        self.vision_review_hint = self._label(review["hint"], "hint", True)
        voice_page.addWidget(self.vision_review_chk)
        voice_page.addWidget(self.vision_review_hint)
        self._controls.extend([self.transcription_chk, self.vision_review_chk])
        self.search_panel = QWidget()
        search = QVBoxLayout(self.search_panel)
        search.setContentsMargins(0, 0, 0, 0)
        self.search_combo = self._field(search, "问型号时", QComboBox())
        for name in ("reverse", "web", "off"):
            self.search_combo.addItem(self.search_notices[name]["label"], name)
        self.search_hint = self._label("", "hint", True)
        search.addWidget(self.search_hint)
        self.search_combo.currentIndexChanged.connect(self._update_search_hint)
        self.phone_tools_chk = QCheckBox("用手机语音下达任务")
        self.phone_tools_hint = self._label("", "hint", True)
        search.addWidget(self.phone_tools_chk)
        search.addWidget(self.phone_tools_hint)
        self._controls.append(self.phone_tools_chk)
        voice_page.addWidget(self.search_panel)
        self.cloud_voice_note = self._label(
            f"百炼实时语音\n{MODEL}\n\n云端负责转写、视觉问答和语音回复。"
            "不会自动上传本地参考音。手机任务需另行授权。\n\n停止语音后可在「百炼配置」管理音色。", "hint", True)
        voice_page.addWidget(self.cloud_voice_note)
        self.local_voice_panel = QWidget()
        speech = QVBoxLayout(self.local_voice_panel)
        speech.setContentsMargins(0, 0, 0, 0)
        speech.setSpacing(10)
        voice_page.addWidget(self.local_voice_panel)
        self.voice_edit = self._field(speech, "参考音频", QLineEdit(self.config.omni_ref_audio))
        self.voice_btn = QPushButton("选择参考 WAV")
        self.voice_btn.clicked.connect(self._choose_voice)
        speech.addWidget(self.voice_btn)
        self.whisper_dir_edit = self._field(speech, "本地 Whisper 目录", QLineEdit(self.config.whisper_model_dir))
        self.whisper_choose_btn = QPushButton("选择 Whisper 目录")
        self.whisper_choose_btn.clicked.connect(self._choose_whisper_directory)
        speech.addWidget(self.whisper_choose_btn)
        self._controls.extend([self.voice_btn, self.whisper_choose_btn])
        self.backend_config_btn = QPushButton("后端路径设置")
        self.backend_config_btn.clicked.connect(self._edit_backend_profile)
        connection.addWidget(self.backend_config_btn)
        self.url_edit = self._field(connection, "本机 Gateway", QLineEdit(self.config.gateway_url))
        self.brain_url_edit = self._field(connection, "本地大脑地址", QLineEdit(self.config.gateway_brain_url))
        self.session_spin = self._field(connection, "会话轮换时长", self._spin(5, 240, self.config.gateway_session_seconds, " 秒"))
        self.retry_spin = self._field(connection, "异常重连次数", self._spin(0, 10, self.config.gateway_retry_limit))
        self.clear_websites_btn = QPushButton("清除网站缓存")
        self.clear_websites_btn.clicked.connect(self._forget_websites)
        connection.addWidget(self.clear_websites_btn)
        for page in pages:
            page.addStretch()
        self.option_hint = self._label("设置在下次启动语音时生效", "hint", True)
        layout.addWidget(self.option_hint)

    def _search_mode(self):
        """USB 手机的语音与手动测试共用检索方式，本地还必须启用转写。"""
        if not self.source_combo.currentData():
            return "off"
        mode = self.search_combo.currentData() or "off"
        if self.voice_switch.currentData() == "gateway" and (not self.transcription_chk.isChecked() or mode == "image"):
            return "off"
        return mode

    def _phone_tools_selected(self):
        """隐藏的任务选项只能保留偏好，不能让 Mac 输入或未转写的语音派发任务。"""
        return bool(self.source_combo.currentData() and self.phone_tools_chk.isChecked()
                    and (self.voice_switch.currentData() == "bailian" or self.transcription_chk.isChecked()))

    def _can_vision_review(self):
        """USB 手机始终启用后摄。仅本地语音开启转写时可选本机复核。"""
        return (self.source_combo.currentData() is True and self.voice_switch.currentData() == "gateway"
                and self.transcription_chk.isChecked())

    def _sync_vision_review(self):
        """取消不再适用的单次授权，给使用云任务大脑的本地语音保留地址设置。"""
        available = self._can_vision_review()
        if not available and self.vision_review_chk.isChecked():
            self.vision_review_chk.setChecked(False)
        enabled = available and self.vision_review_chk.isChecked()
        self.vision_review_chk.setVisible(available)
        self.vision_review_hint.setVisible(available)
        self.vision_review_hint.setText(self.search_notices["review"]["body" if enabled else "hint"])
        local = self.brain_switch.currentData() not in CLOUD_MODELS
        self.brain_url_edit.setEnabled((local or enabled) and self.brain_switch.isEnabled())

    def _update_search_hint(self):
        """区分搜索引擎收到的内容和实时语音本身的音画传输。"""
        mode = self._search_mode()
        detail = self.search_notices[mode]["hint"]
        if self.voice_switch.currentData() == "bailian":
            detail += "百炼接收语音和开口画面。手动测试可能另发一张图给百炼并计费。"
        self.search_hint.setText(detail)

    def _sync_source_controls(self):
        """切换服务时保留另一条路径的设置，不允许会话中途切换设备或模型。"""
        cloud = self.voice_switch.currentData() == "bailian"
        self.backend_btn.setVisible(not cloud)
        self.local_voice_panel.setVisible(not cloud)
        self.transcription_chk.setVisible(not cloud)
        self.transcription_hint.setVisible(not cloud)
        self.cloud_voice_note.setVisible(cloud)
        self.clear_websites_btn.setVisible(not cloud and not self.source_combo.currentData()
                                           and self.transcription_chk.isChecked())
        self.clear_websites_btn.setEnabled(self.runtime.running and not self._stopping)
        for widget in (self.url_edit, self.transcription_chk):
            widget.setEnabled(not cloud and self.voice_switch.isEnabled())
        self._sync_vision_review()
        self.voice_switch.setToolTip(MODEL if cloud else "本机 Gateway · MiniCPM-o-4_5")
        self.brain_switch.setToolTip("任务模型 · " + self.brain_switch.currentData() +
                                     "\n本地 35B 或 9B 由 LM Studio 提供，云端 35B A3B 和 Max 由百炼提供。")
        owned = hasattr(self, "backend") and self.backend.owned
        self.backend_config_btn.setEnabled(not cloud and self.voice_switch.isEnabled() and not owned)
        if self._stop_error:
            self.start_btn.setToolTip("重试释放上一次会话的设备")
        elif self.voice_switch.isEnabled():
            self.start_btn.setToolTip("确认云端传输后连接百炼，按实际用量计费" if cloud else "开启所选输入设备和耳机播放")
        else:
            self.start_btn.setToolTip("停止语音并释放设备，不暂停已提交的后台任务")
        phone = self.source_combo.currentData()
        for widget in (self.input_device_combo, self.camera_spin, self.video_enabled_chk):
            widget.setEnabled(self.source_combo.isEnabled() and not phone)
        self.video_enabled_chk.setVisible(not phone)
        self.search_panel.setVisible(bool(phone and (cloud or self.transcription_chk.isChecked())))
        tools = phone_tools_notice(self.brain_switch.currentData(), self.voice_switch.currentData())
        self.phone_tools_hint.setText(tools["hint"] + "每次启动单独确认。")
        paid = self.search_combo.findData("image")
        if cloud and paid < 0:
            self.search_combo.insertItem(2, self.search_notices["image"]["label"], "image")
        elif not cloud and paid >= 0:
            if self.search_combo.currentData() == "image":
                self.search_combo.setCurrentIndex(self.search_combo.findData("web"))
            self.search_combo.removeItem(paid)
        self._update_search_hint()
        self.transcription_chk.setText("本地转写与视觉问答" if phone else "本地转写与电脑任务")
        self.transcription_chk.setToolTip("按开口时的手机画面回答视觉问题" if phone else "开启本地转写及受限电脑任务")
        if hasattr(self, "backend"):
            self._update_status()

    def _apply_brain_url(self):
        """让本地文字任务使用界面地址，无须先开麦克风。"""
        self.runtime.brain_url = self.brain_url_edit.text().strip()

    def _select_brain(self, index):
        """仅在确认具体计费模型后更改任务路由，取消或缺少凭据时恢复原档。"""
        model = self.brain_switch.currentData()
        previous = self.runtime.brain_model
        if model == previous:
            return
        try:
            if model in CLOUD_MODELS and not self._confirm_brain(model):
                return
            self.runtime.select_brain(model)
            self.config.brain_model = model
        except ValueError as error:
            self.console.appendPlainText(str(error))
        finally:
            if self.runtime.brain_model != model:
                self.brain_switch.setValue(self.brain_switch.keys.index(previous))
            self._sync_source_controls()

    def _confirm_brain(self, model):
        """语音和任务单独授权，说明文字、工具结果和用量范围。"""
        box = QMessageBox(self)
        box.setWindowTitle("切换 Qwen4 大脑")
        box.setText(f"使用百炼 {model} 处理新任务？")
        box.setInformativeText("百炼按用量计费，多步任务可能多次调用。任务文字、粘贴资料、补充说明和必要工具结果"
                               "会发送给百炼。启用语音任务时，也包括明确任务的转写。\n\n"
                               "本地文件、微信和长期记忆不会随任务上传。切换会清空待用资料，原云端任务将暂停。")
        accept = box.addButton("使用" + BRAIN_LABELS[model], QMessageBox.AcceptRole)
        box.setDefaultButton(box.addButton("取消", QMessageBox.RejectRole))
        box.exec()
        accepted = box.clickedButton() is accept
        box.deleteLater()
        return accepted

    def _edit_bailian(self):
        """只在用户打开配置时读取本机文件，密钥输入框不回填明文。"""
        try:
            saved = BailianConfig.load()
        except ValueError as error:
            self.console.appendPlainText(str(error))
            return
        dialog = BailianDialog(self)
        dialog.setWindowTitle("百炼配置")
        dialog.setMinimumWidth(470)
        layout = self._panel_layout(dialog, 24)
        layout.addWidget(self._label("语音和大脑共用百炼配置", "sectionTitle"))
        layout.addWidget(self._label(f"语音　{MODEL}\n大脑　" + "  ·  ".join(CLOUD_MODELS), "hint"))
        host = QLineEdit(saved.api_host)
        host.setPlaceholderText("业务空间 ID.cn-beijing.maas.aliyuncs.com")
        key = QLineEdit()
        key.setEchoMode(QLineEdit.Password)
        key.setPlaceholderText("已配置，留空保留原密钥" if saved.api_key else "粘贴对应业务空间的 API Key")
        for title, field in (("API Host", host), ("API Key", key)):
            field.setAccessibleName(title)
            layout.addWidget(self._label(title, "hint"))
            layout.addWidget(field)
        hint = self._label("从百炼控制台复制业务空间专属域名，不含协议和路径。"
                           "密钥以明文保存在本机 secrets/bailian.json。保存时不联网。", "hint", True)
        layout.addWidget(hint)
        dialog.add_voice(layout, saved, host, key)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("保存到本机")
        buttons.button(QDialogButtonBox.Cancel).setText("关闭")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        try:
            while dialog.exec() == QDialog.Accepted:
                try:
                    BailianConfig(host.text().strip().lower(), key.text().strip() or saved.api_key).save()
                except ValueError as error:
                    hint.setText(str(error))
                    continue
                except OSError:
                    hint.setText("保存失败，请检查 secrets 目录权限")
                    continue
                self.notice.setText("百炼配置已保存到本机，尚未连接")
                self.notice.show()
                self.notice_timer.start(4500)
                break
        finally:
            key.clear()
            dialog.deleteLater()

    def _confirm_cloud(self, video):
        """说明本次传输范围与费用，授权不写入磁盘，也不沿用上一次点击。"""
        box = QMessageBox(self)
        box.setWindowTitle("启动百炼实时语音")
        box.setText("将麦克风音频持续发送到百炼，可能产生费用。")
        picture = "检测到说话时还会尝试发送一张开口画面。" if video else "摄像头已关闭，只发送声音。"
        if self.source_combo.currentData():
            picture = self.search_notices["cloud"]
        box.setInformativeText(picture + "请戴好耳机。停止语音后结束传输。")
        more = self._search_mode() != "off" or self._phone_tools_selected()
        start = box.addButton("同意并继续" if more else "同意并启动", QMessageBox.AcceptRole)
        cancel = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        accepted = box.clickedButton() is start
        box.deleteLater()
        return accepted

    def _confirm_search(self, config, mode):
        """只在本次检索确认框中提供额外的品牌核对，默认只允许已选择的型号检索。"""
        info = self.search_notices[mode]
        box = QMessageBox(self)
        box.setWindowTitle("手机联网检索")
        box.setText(info["title"])
        box.setInformativeText(info["body"])
        label = info.get("brand", "").strip()
        # PySide6 的 setCheckBox 不持有 Python 包装对象，弹窗关闭前必须保留引用。
        brand = QCheckBox(label, box) if label else None
        if brand is not None:
            brand.setChecked(False)
            box.setCheckBox(brand)
        allow = box.addButton("允许本次检索", QMessageBox.AcceptRole)
        box.setDefaultButton(box.addButton("取消", QMessageBox.RejectRole))
        try:
            box.exec()
            if box.clickedButton() is not allow:
                return False
            config.reverse_search_consent = mode == "reverse"
            config.web_search_consent = mode == "web"
            config.image_search_consent = mode == "image"
            config.brand_search_consent = brand is not None and brand.checkState() == Qt.Checked
            config.validate_phone_search()
            return True
        finally:
            box.deleteLater()

    def _backend_log(self, text):
        """在连接日志中显示后端启动信息，并保留独立的对话区域。"""
        self._insert_text(self.diagnostics, text)

    def _on_backend_change(self, state, detail):
        """同步后端按钮；后端异常退出时先关闭正在运行的媒体会话。"""
        labels = {'starting': '取消后端启动', 'ready': '停止后端',
                  'stopping': '后端停止中…', 'external': '外部后端已就绪'}
        label = labels.get(state, '重试停止后端' if self.backend.owned else '启动后端')
        self.backend_btn.setText(label)
        self.backend_btn.setEnabled(state not in {'stopping', 'external'})
        self.backend_btn.setToolTip(detail)
        local = self.voice_switch.currentData() == "gateway"
        self.backend_config_btn.setEnabled(local and not self.backend.owned and self.voice_switch.isEnabled())
        if state == 'error' and local:
            self.console.appendPlainText(detail)
            self.diagnostics_btn.setChecked(True)
            if not self.backend.owned and self.runtime.running:
                self._safe_stop_runtime()
        if (self._close_after_stop and not self.backend.owned and not self._stopping
                and not self.runtime.running and self.runtime.omni_client is None):
            self.close()
        self._update_status()

    def _toggle_backend(self):
        """启动或停止本窗口拥有的后端，停止先完成媒体会话清理。"""
        if self.backend.owned:
            starter = self._start_thread and self._start_thread.is_alive()
            if self.runtime.running or self.runtime.omni_client is not None or starter or self._stopping:
                self._stop_backend_after_client = True
                self._safe_stop_runtime()
            else:
                self.backend.stop()
            return
        if self.backend.state == 'external':
            return
        if not all(self.backend_profile.get(key) for key in ('demo_dir', 'engine_dir', 'model_dir')):
            if not self._edit_backend_profile():
                return
        try:
            self.backend.start(self.backend_profile)
        except (ValueError, RuntimeError) as error:
            self.console.appendPlainText(str(error))

    def _edit_backend_profile(self):
        """用目录选择器设置本机固定后端路径，不在公开仓库保存机器路径。"""
        if self.backend.owned:
            return False
        dialog = QDialog(self)
        dialog.setWindowTitle('后端路径设置')
        dialog.resize(700, 370)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(14)
        layout.addWidget(self._label('选择固定版本后端与仓库外模型目录', 'sectionTitle'))
        fields = {}
        for key, title in (('demo_dir', 'MiniCPM-o-Demo 目录'),
                           ('engine_dir', 'llama.cpp-omni 引擎目录'), ('model_dir', 'GGUF 模型目录')):
            layout.addWidget(self._label(title, 'hint'))
            row = QHBoxLayout()
            edit = QLineEdit(str(self.backend_profile.get(key, '')))
            fields[key] = edit
            row.addWidget(edit, 1)
            button = QPushButton('选择目录')
            button.clicked.connect(lambda checked=False, field=edit: self._choose_backend_directory(field))
            row.addWidget(button)
            layout.addLayout(row)
        verify = QCheckBox('启动时校验模型 SHA256')
        verify.setChecked(self.backend_profile.get('verify_sha', True))
        layout.addWidget(verify)
        layout.addWidget(self._label('启动器会检查固定版本、完整模型和端口占用。', 'hint'))
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.Accepted:
            return False
        profile = {key: edit.text().strip() for key, edit in fields.items()}
        profile['verify_sha'] = verify.isChecked()
        try:
            save_profile(profile)
        except OSError as error:
            self.console.appendPlainText(f'保存后端设置失败：{error}')
            return False
        self.backend_profile = profile
        return True

    def _choose_backend_directory(self, field):
        """使用本地目录选择器填写一项路径。"""
        path = QFileDialog.getExistingDirectory(self, '选择后端目录', field.text())
        if path:
            field.setText(path)

    def _choose_voice(self):
        """选择本地参考 WAV，只有启动后才发送至本机 Gateway。"""
        path, _ = QFileDialog.getOpenFileName(self, "选择参考音频", self.voice_edit.text(), "WAV 音频 (*.wav)")
        if path:
            self.voice_edit.setText(path)

    def _choose_whisper_directory(self):
        """选择仓库外锁定转写模型，校验在后台启动时完成。"""
        path = QFileDialog.getExistingDirectory(self, "选择本地 Whisper 目录", self.whisper_dir_edit.text())
        if path:
            self.whisper_dir_edit.setText(path)

    @Slot(str)
    def _append_transcript(self, text):
        """独立显示用户原话，禁止将转写文本拼到助手增量中。"""
        if self._stopping or self._stop_requested:
            return
        self._end_reply()
        self.notice.hide()
        self._speaker("boss", "#257765")
        self._insert_text(self.console, text)

    def _speaker(self, name, color):
        """以颜色、字号和留白标记发言人，保留原生纯文本复制行为。"""
        prefix = "" if self.console.document().isEmpty() else "\n\n"
        style = QTextCharFormat()
        style.setForeground(QColor(color))
        style.setFontWeight(QFont.DemiBold)
        style.setProperty(QTextCharFormat.FontPixelSize, 13)
        self._insert_text(self.console, prefix + name + " · " + datetime.now().strftime("%H:%M") + "\n", style)

    @Slot(str, object)
    def _append_task(self, state, detail):
        """主线程显示任务状态，完成后才开放真实报告文件入口。"""
        if state == "task_restored":
            self._restored_ids.add(detail.get("id"))
            self._task_help()
            return
        if state.startswith('memory_'):
            if state in {'memory_answer', 'memory_error', 'memory_expired'} and detail.get('answer'):
                self._insert_text(self.console, '\n记忆 · ' + detail['answer'] + '\n')
            self.memory_btn.setToolTip(detail.get('answer') or ('已保存记忆' if state == 'memory_saved' else '记忆正在后台整理'))
            return
        if state == 'website_choices_cleared':
            self._website_token = None
            for button in self.website_choices:
                button.hide()
            return
        if (self._stopping or self._stop_requested) and not detail.get("managed"):
            return
        labels = {"running": "大脑正在处理任务", "completed": "报告已生成", "error": "任务暂停或失败", "rejected": "任务未执行", "cancelled": "任务已取消，已提交的系统动作不会撤回"}
        labels.update(speech_queued="结果等待播报", speech_sent="正在准备结果语音", speech_started="原生结果语音处理中",
                      speech_completed="结果音频已接收", speech_failed="结果播报失败",
                      speech_cancelled="结果播报已取消", speech_skipped="本次结果未播报")
        labels.update(queued="任务已保存并排队", paused="任务已暂停，进度已保存", pausing="正在保存并暂停",
                      cancelling="正在取消后续执行", manager_error="任务管理器不可用")
        labels["tool_completed"] = "工具已返回实际结果"
        labels["tool_failed"] = "工具未完成，正在调整或等待补充"
        labels.update(action_dispatched="启动请求已提交，正在核验结果", submitted="请求已提交，执行记录已保存",
                      partial="部分搜索结果已保存", failed="任务未完成，执行记录已保存")
        labels["transcription_rejected"] = "未确认"
        labels.update(no_answer="未取得答案，查询记录已保存", needs_input="需要补充信息", deferred="等待云端接入，尚未提交")
        if detail.get("purpose") == "clarification":
            labels.update(speech_queued="追问等待播报", speech_sent="正在准备追问语音", speech_started="原生追问语音处理中",
                          speech_completed="追问音频已接收", speech_failed="追问播报失败",
                          speech_cancelled="追问播报已取消", speech_skipped="本次追问未播报")
        reasons = {"brain_busy": "大脑忙，请完成后再说", "unclear_speech": "没有听清，请重复", "brain_failed": "大脑不可用或任务失败",
                   "audio_overflow": "转写积压，请停止后重启", "utterance_overflow": "转写积压，请停止后重启",
                   "whisper_error": "转写异常，请停止后重启", "vad_error": "切句异常，请停止后重启",
                   "session_changed": "会话重连，请重新发出指令"}
        reasons.update(speech_busy="已有播报任务", speech_timeout="等待播报超时", session_ending="会话即将重连",
                       speech_failed="原生音频或文本校验失败", speech_text_mismatch="结果文本校验失败",
                       speech_backend_failed="原生语音合成失败", speech_audio_mismatch="结果音频校验失败")
        reasons.update(playback_overlap="播报期间收到重叠语音，请在结束后重说指令",
                       repeated_reply="感知模型连续重复同一句，已切回聆听",
                       stale_speech="转写已过期，请重复", long_speech="语句过长，请简短重说",
                       unsupported_system_request="未匹配系统指令，未执行查询；可说：查一下电池电量",
                       unsupported_web_request="未匹配联网指令；可说：上网搜索上海明天的天气",
                       unsupported_local_request="未匹配支持的单条指令；可说打开某个网站，应用仅支持已列名称；文件搜索须说明目录和关键词",
                       website_choice_expired="网站候选已过期或编号不匹配，请重新说要打开的网站",
                       website_choice_cancelled="网站选择已取消",
                       website_failed="网站解析或打开失败，请稍后重试；若已提交打开请求，该动作不会自动撤回",
                       local_failed="本地任务未完成核验；若已提示启动请求提交，该动作不会自动撤回",
                       web_failed="联网查询未完成，请检查网络、Qwen 或换个关键词；未发布结果",
                       response_wait_timeout="等待转写超时，普通回复未播放",
                       conversation_no_response="感知模型尚未返回内容；追问时可补充上一句主题",
                       response_buffer_full="等待转写时回复超限，普通回复未播放")
        notice = voice_notice(state, detail)
        message = notice or labels.get(state, state)
        if not notice and detail.get("code"):
            message += "：" + reasons.get(detail["code"], "请查看连接状态")
        if state == "transcription_rejected" and detail.get("reason"):
            quality = {"low_confidence":"识别置信度不足", "no_speech":"有效人声不足",
                       "repetitive_transcription":"识别内容重复异常", "no_transcription":"未识别到文字",
                       "invalid_transcription":"识别结果不完整"}
            message += "（语句 " + str(detail.get("sequence", "")) + "，" + quality.get(detail["reason"], "识别未通过") + "）"
        if voice_event(state, detail):
            if state == "rejected":
                message = reasons.get(detail.get("code"), "未确认这段语音")
            self._insert_text(self.diagnostics, "语音 · " + message + "\n")
            if state != "transcription_rejected":
                self.notice.setText(message)
                self.notice.show()
                self.notice_timer.start(5500)
            return
        if state.startswith("speech_") and state in labels:
            identifier = detail.get("id") or detail.get("task_id")
            if identifier in self._task_speech:
                # 只接同一任务的语音事件。收到结果音频、任务已显示都不代表用户已经听完。
                self._task_speech[identifier] = message
                if self._task_window and self._task_window.selected() == identifier:
                    self._task_window.show_detail()
                self._insert_text(self.diagnostics, "播报 · " + message + "\n")
                return
        if state in {"speech_queued", "speech_sent", "speech_started", "speech_completed"}:
            self._insert_text(self.diagnostics, "播报 · " + message + "\n")
            return
        if detail.get("managed") and detail.get("task_id") and not detail.get("website"):
            identifier = detail["task_id"]
            if state in {"completed", "partial", "deferred", "needs_input", "queued", "deleted", "cancelled"}:
                self._task_speech.pop(identifier, None)
                if state in {"completed", "partial", "deferred", "needs_input"}:
                    self._task_speech[identifier] = ""
                    if len(self._task_speech) > 64:
                        del self._task_speech[next(iter(self._task_speech))]
                if self._task_window and self._task_window.selected() == identifier:
                    self._task_window.show_detail()
            if detail.get("path"):
                self._remember_report(detail["path"])
            if state in TASK_NOTICES:
                self.notice.setText(TASK_NOTICES[state])
                self.notice.show()
                self.notice_timer.start(4500)
            return
        self._end_reply()
        self._insert_text(self.console, "\n\n任务 · " + message)
        if state in {'error', 'cancelled', 'rejected', 'paused', 'manager_error'} and detail.get('answer'):
            self._insert_text(self.console, '\n' + detail['answer'])
        if state == "action_dispatched":
            self._insert_text(self.console, "\n" + detail["name"] + " · " + str(detail["arguments"]))
        if state in {"tool_completed", "tool_failed"}:
            output = detail["output"]
            if detail["name"] == "search_web":
                import json
                data = json.loads(output)
                page_states = {"read": "已读取", "unavailable": "无法读取", "not_read": "未读取，仅有摘要"}
                output = "实际搜索词：" + data.get("search_query", data["query"]) + "\n搜索来源：" + data["provider"] + "\n" + "\n".join(
                    f"[{item['id']}] {item['title']}\n{item['url']}\n正文：{page_states[item['page']['status']]}"
                    for item in data["results"])
            elif detail['name'] == 'resolve_website':
                data = detail['data']
                page_states = {'read': '已读首页', 'unavailable': '首页不可读或需验证', 'not_read': '未读首页'}
                output = '正在核对网站候选：' + '\n'.join(
                    f"{item['id']}. {item['title']} · {item['url']} · {page_states.get(item.get('page', {}).get('status'), '未核验')}"
                    for item in data.get('candidates', []))
                if not data.get('candidates'):
                    output = data.get('reason', '未找到相关候选')
            self._insert_text(self.console, "\n" + detail["name"] + " · " + str(detail["arguments"]) +
                              "\n结果时间：" + str(detail["queried_at"]) + "\n" + output)
        if state == "needs_input":
            self._insert_text(self.console, "\n" + detail["answer"])
            website = detail.get('website')
            if website:
                self._website_token = website['token']
                for button, item in zip(self.website_choices, website['candidates']):
                    from urllib.parse import urlsplit
                    button.setText(f"打开第{item['id']}个 · {item['title'][:12]} · {urlsplit(item['url']).hostname[:35]}")
                    button.setToolTip(item['title'] + '\n' + item['url'] + '\n点击表示选择此网址；页面加载仍由浏览器完成')
                    button.show()
        if state in ("completed", "submitted", "partial", "failed", "no_answer", 'needs_input', 'deferred') and detail.get('path'):
            self._remember_report(detail["path"])
            self._insert_text(self.console, "\n" + detail["answer"] + "\n文件：" + self._latest_report.name)

    def _remember_report(self, path):
        """仅为实际交付的本机报告开放二级菜单，不把后台结果插入当前流式回答。"""
        from pathlib import Path
        self._latest_report = Path(path)
        self.open_report_btn.setEnabled(self._latest_report.is_file())
        self.open_folder_btn.setEnabled(self.open_report_btn.isEnabled())
        self.open_folder_btn.setToolTip("打开最新报告所在目录")
        self.open_report_btn.setToolTip(str(self._latest_report))

    def _assistant_dialog(self):
        """发布显式文字任务或设置下一项语音任务资料，执行仍由后台负责。"""
        if self._submission is not None:
            return
        model = self.brain_switch.currentData()
        phone = self.source_combo.currentData()
        if phone:
            staging = self._phone_tools_selected() and model in LOCAL_MODELS
        else:
            staging = self.voice_switch.currentData() == "gateway" and self.transcription_chk.isChecked()
        dialog = AssistantDialog(self, brain_model=model, allow_staging=staging, phone=phone)
        if model in self._drafts:
            dialog.restore(*self._drafts[model])
        if dialog.exec() != QDialog.Accepted:
            dialog.deleteLater()
            return
        text, inputs = dialog.task.toPlainText().strip(), dialog.inputs()
        dialog.deleteLater()
        if text:
            token = self._submission = object()
            self._drafts[model] = (text, inputs)
            self._submission_feedback('正在确认是否受理，关闭任务窗口不会撤回提交。')
            self._receipt_timer.start(10000)

            def receipt(reason):
                """后台只报告受理或拒绝。迟到的旧回执由界面按请求身份过滤。"""
                if not self._close_after_stop:
                    try:
                        self._submission_received.emit(token, (model, reason))
                    except RuntimeError:
                        pass

            def submit():
                """投递记忆队列不代表建档完成，等待正式的异步受理回执。"""
                try:
                    if not self.runtime.submit_task(text, inputs, expected_model=model, on_receipt=receipt):
                        receipt('任务未进入提交队列。')
                except Exception as error:
                    receipt(str(error) or '本次提交失败。')

            threading.Thread(target=submit, daemon=True, name="gui-task-submit").start()
        elif staging:
            self._drafts.pop(model, None)
            provided = inputs.get("actions") or inputs["files"] or inputs["directories"] or inputs["text"].strip()
            self.runtime.set_task_inputs(inputs if provided else {})
            self._submission_feedback('资料已留给下一项需要资料的语音任务。' if provided else '待用资料已清空。', transient=True)

    def _submission_feedback(self, note, *, uncertain=False, transient=False):
        """受理进度只放在任务页；任务页已关闭时由现有短通知提示结果。"""
        self._feedback_timer.stop()
        if transient:
            self._feedback_timer.start(5500)
        self._submission_note, self._uncertain = note, uncertain
        if self._task_window:
            self._task_window.submission_status(note, self._submission is not None, uncertain)
            self._task_window.refresh()
        if not self._task_window or not self._task_window.isVisible():
            self.notice.setText(note if transient else '提交状态有更新，请到「后台任务」查看。')
            self.notice.show()
            self.notice_timer.start(5500)

    def _dismiss_submission(self):
        """只收起已成功的提示，等待受理或需要用户处理的状态持续可见。"""
        self._submission_note = ''
        if self._task_window:
            self._task_window.submission_status('', False, False)

    @Slot(object, object)
    def _submission_result(self, token, result):
        """只清除收到肯定回执的那一份草稿。拒绝原因在任务页保留，模型切换不带出原资料。"""
        if token is not self._submission:
            return
        self._receipt_timer.stop()
        self._submission = None
        model, reason = result
        if reason is None:
            self._drafts.pop(model, None)
            self._submission_feedback('请求已受理，可查看任务列表或对话记录。', transient=True)
        else:
            label = BRAIN_LABELS[model]
            reason = ' '.join(str(reason).split())[:160]
            self._submission_feedback(f'未受理。{reason} 在「{label}」的「任务与资料」中可修改草稿。')

    def _submission_delayed(self):
        """仅提示核对，不重发可能已经建档的任务。"""
        if self._submission is not None:
            self._submission_feedback('尚未收到回执，请先核对任务列表，避免重复提交。结束等待不会撤回原任务。',
                                      uncertain=True)

    def _end_submission_wait(self):
        """只在用户明确选择时释放等待，之后原回执不再改动新草稿。"""
        if self._uncertain:
            self._submission = None
            self._submission_feedback('已结束等待。原请求可能已受理，请核对后再提交。')

    def _memory_dialog(self):
        """任务恢复与记忆共用生命周期锁，打开管理面板时在后台取得服务。"""
        if self._memory_window is not None:
            self._memory_window.showNormal()
            self._memory_window.raise_()
            self._memory_window.activateWindow()
            return
        if not self.memory_btn.isEnabled():
            return
        self.memory_btn.setEnabled(False)

        def load():
            """只在工作台仍未关闭时给界面投递服务或失败原因。"""
            try:
                service, reason = self.runtime.start_memory(), ""
            except Exception as error:
                service, reason = None, str(error)
            if not self._close_after_stop:
                self._memory_ready.emit(service, reason)

        threading.Thread(target=load, daemon=True, name="gui-memory-start").start()

    @Slot(object, str)
    def _show_memory(self, service, reason):
        """记忆窗口与任务窗口都不锁住工作台的停止语音和任务控制按钮。"""
        if self._close_after_stop:
            return
        self.memory_btn.setEnabled(True)
        if service is None:
            self.notice.setText("无法打开长期记忆。" + reason)
            self.notice.show()
            self.notice_timer.start(5000)
            return
        from src.omni.memory_window import MemoryWindow
        dialog = MemoryWindow(service, self)
        self._memory_window = dialog
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.finished.connect(lambda _: setattr(self, "_memory_window", None))
        dialog.show()

    def _task_center(self):
        """只展示已在后台初始化的管理器，打开面板不等待模型，不阻塞语音工作台。"""
        from src.omni.task_window import TaskCenter
        if self._task_window is not None:
            self._task_window.showNormal()
            self._task_window.raise_()
            self._task_window.activateWindow()
            return
        manager = self.runtime.tasks
        if manager is None or not manager.ready.is_set() or manager.error:
            error = getattr(manager, 'error', '')
            if error:
                self._insert_text(self.diagnostics, f"后台任务 · {str(error)[:500]}\n")
            self.notice.setText("后台任务暂不可用。请先查看「连接日志」中的错误，处理后重启工作台。" if error
                                else "后台任务尚在准备，请稍后再点「后台任务」。")
            self.notice.show()
            self.notice_timer.start(4500)
            return
        dialog = TaskCenter(manager, self, compose=self._assistant_dialog, reports=self.reports_menu, speech=self._task_speech)
        self._task_window = dialog
        dialog.stop_waiting.connect(self._end_submission_wait)
        dialog.submission_status(self._submission_note, self._submission is not None, self._uncertain)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.finished.connect(lambda _: setattr(self, "_task_window", None))
        dialog.show()

    def _task_help(self):
        """合并任务角标与去重后的恢复数，恢复事件无需再次读取任务库。"""
        restored = f"已恢复 {len(self._restored_ids)} 项任务记录" if self._restored_ids else ""
        detail = self.task_summary.toolTip()
        self.task_center_btn.setToolTip("\n".join(filter(None, (detail, restored))))
        self.task_center_btn.setAccessibleDescription(detail)

    def _show_overview(self):
        """侧栏只展示待处理数量和一行目标，完整请求、资料与结果留在任务页。"""
        info = self.runtime.task_overview() if self.runtime.tasks else {}
        active, queued, waiting, paused = (info.get(k, 0) for k in ("active", "queued", "needs_input", "paused"))
        count = active + queued + waiting + paused
        self.task_center_btn.setText("  后台任务" + (f"  {count}" if count else ""))
        self.task_summary.setVisible(bool(count))
        detail = f"共 {count} 项，处理中 {active}、排队 {queued}、待补充 {waiting}、已暂停 {paused}" if count else ""
        self.task_summary.setToolTip(detail)
        self._task_help()
        if count:
            state = "执行中" if active else "排队中" if queued else "待补充" if waiting else "已暂停"
            state = {"pausing": "正在暂停", "cancelling": "正在取消", "publishing": "正在交付"}.get(info.get("status"), state)
            if active > 1:
                state = f"处理中 {active}" + (f" · 排队 {queued}" if queued else "")
            elif active and queued:
                state += f" · {queued} 项排队"
            title = " ".join((info.get("request") or "").split())
            short = self.task_summary.fontMetrics().elidedText(title, Qt.ElideRight, 126)
            self.task_summary.setText(state + ("\n" + short if short else ""))

    def _restore_tasks(self):
        """程序启动后后台恢复已接受任务，不因此开启音视频设备。"""
        def restore():
            """将恢复错误反馈给界面，Qt 主线程不等待存储或模型。"""
            try:
                self.runtime.start_tasks()
            except Exception as error:
                if self._close_after_stop:
                    return
                self._task_received.emit('manager_error', {'managed': True, 'answer': str(error)})
        threading.Thread(target=restore, daemon=True, name='gui-task-restore').start()

    def _open_result_folder(self):
        """只打开实际报告所在目录，便于查看生成的文本、表格和证据。"""
        if self._latest_report is not None and self._latest_report.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._latest_report.parent)))

    def _choose_website(self, index):
        """按钮仅提交当前令牌和编号，真正打开在后台且经过代次校验。"""
        if not self._website_token or not self.runtime.choose_website(self._website_token, index):
            self._insert_text(self.console, '\n网站选择已失效或当前忙碌，请重新发出指令。')

    def _forget_websites(self):
        """请求后台清除缓存；未启动时给出可操作提示。"""
        if not self.runtime.forget_websites():
            self._insert_text(self.console, '\n请在语音已启动且任务空闲时清除网站缓存。')

    def _open_report(self):
        """仅用户点击后打开已经生成的本机报告，不执行模型给出的链接。"""
        if self._latest_report is not None and self._latest_report.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._latest_report)))

    def _refresh_devices(self):
        """查询设备名称，不开启采集或播放流；保留失联设备编号便于排障。"""
        import sounddevice as sd
        try:
            devices = sd.query_devices()
            for combo, key in ((self.input_device_combo, "max_input_channels"),
                               (self.output_device_combo, "max_output_channels")):
                chosen = combo.currentData()
                combo.clear()
                combo.addItem("系统默认", None)
                for index, device in enumerate(devices):
                    if device[key] > 0:
                        combo.addItem(f"{index} · {device['name']}", index)
                current = combo.findData(chosen)
                if current < 0 and chosen is not None:
                    combo.addItem(f"{chosen} · 未找到设备", chosen)
                    current = combo.count()-1
                combo.setCurrentIndex(max(0, current))
        except Exception as error:
            self.console.appendPlainText(f"无法查询设备：{error}")

    def _setup_timers(self):
        """只在运行时绘制画面，状态低频刷新。"""
        self.frame_timer = QTimer(self)
        self.frame_timer.timeout.connect(self._pull_frame)
        self.status_timer = QTimer(self)
        self.status_timer.timeout.connect(self._visible_status)
        self.status_timer.start(250)

    def _visible_status(self):
        """隐藏窗口不轮询设备、任务和音量，正常的语音处理仍由后台独立运行。"""
        if self.isVisible() and not self.isMinimized():
            self._update_status()

    def showEvent(self, event):
        """恢复窗口后立即读取当前语音状态和最新一帧。"""
        super().showEvent(event)
        self._visible_status()
        if self.runtime.running and not self._stopping and not self._stop_requested:
            self._resume_preview()

    def hideEvent(self, event):
        """隐藏或最小化时只停止预览，不能暂停全双工对话或已提交的任务。"""
        self.frame_timer.stop()
        self._clear_preview()
        super().hideEvent(event)

    def _resume_preview(self):
        """按采集端选定的帧率刷新，避免反复绘制同一张图。"""
        if self.isVisible() and not self.isMinimized() and self.config.omni_video_enabled:
            self.frame_timer.start(round(1000 / max(1, self.config.omni_fps)))
            self._pull_frame()

    def _redirect_logging(self):
        """连接日志单独展示，并保存原输出流以便退出时恢复。"""
        self.log_q = queue.Queue(maxsize=2000)
        self._original_streams = sys.stdout, sys.stderr
        self._gui_stream = _GuiStream(self.log_q)
        sys.stdout = sys.stderr = self._gui_stream
        self._log_handler = _QtLogHandler(self.log_q)
        logging.getLogger().addHandler(self._log_handler)
        self.log_timer = QTimer(self)
        self.log_timer.timeout.connect(self._pull_logs)
        self.log_timer.start(80)

    def _pull_frame(self):
        """只读取后台帧缓存，不在 Qt 线程采集或编码。"""
        if not self._preview_ready():
            self._clear_preview()
            return
        client = self.runtime.omni_client
        frame = client.get_latest_frame() if client else None
        if frame is None or frame.ndim != 3 or frame.shape[2] != 3:
            if self.config.gateway_phone_usb or not self._fresh_preview():
                self._clear_preview()
            return
        height, width, _ = frame.shape
        if width <= 0 or height <= 0:
            return
        frame = np.ascontiguousarray(frame)
        image = QImage(frame.data, width, height, width*3, QImage.Format_BGR888)
        if image.isNull():
            return
        pix = QPixmap.fromImage(image)
        if not pix.isNull():
            self._preview_at = time.monotonic()
            self.video_container.set_ratio(width, height)
            self.video_label.setPixmap(pix)

    def _preview_ready(self):
        """重连、停止或切到纯语音时不取帧，也不受理测试。"""
        return (self.isVisible() and not self.isMinimized() and self.runtime.running
                and not self._stopping and not self._stop_requested
                and self.runtime.omni_client is not None and getattr(self.runtime, "state", "ready") == "ready"
                and self.config.omni_video_enabled)

    def _fresh_preview(self):
        """手机停止送帧时，即使界面刷新尚未清空也不能使用过期图像。"""
        return self._preview_at is not None and time.monotonic() - self._preview_at < PREVIEW_TIMEOUT

    def _clear_preview(self):
        """清除上一条连接的取景和时间标记，已经空白时保留状态说明。"""
        self._preview_at = None
        if not self.video_label.pixmap().isNull():
            self.video_label.clear()

    def _test_view(self, kind):
        """显式调试仅交给已有手机语音连接，不自行取图或开启检索。"""
        if not self.tests_btn.isChecked():
            return
        self.notice.setText(request_view_test(self.runtime, self.config, kind, self._preview_ready(), self._fresh_preview()))
        self.notice.show()
        self.notice_timer.start(4500)

    def _insert_text(self, editor, text, style=None):
        """流式连续插入，保持阅读位置及用户已有选区。"""
        scrollbar = editor.verticalScrollBar()
        follow = scrollbar.value() >= scrollbar.maximum()-2 and not editor.textCursor().hasSelection()
        cursor = QTextCursor(editor.document())
        cursor.movePosition(QTextCursor.End)
        cursor.insertText(text, style or QTextCharFormat())
        if follow:
            scrollbar.setValue(scrollbar.maximum())

    def _pull_logs(self):
        """每次限定读取数量，日志洪峰不能饿死画面绘制。"""
        parts = []
        for _ in range(200):
            try:
                parts.append(self.log_q.get_nowait().replace("\r", "\n"))
            except queue.Empty:
                break
        if parts:
            self._insert_text(self.diagnostics, "".join(parts))

    @Slot(str)
    def _append_reply(self, text):
        """将模型增量拼成自然段，避免逐块换行割裂中文字词。"""
        if self._stopping or self._stop_requested:
            return
        if not self._reply_open:
            self._speaker("J.A.C.", "#405ee5")
            self._reply_open = True
        self._insert_text(self.console, text)

    @Slot()
    def _end_reply(self):
        """模型回到聆听时结束当前显示段落，不依赖 response.done。"""
        self._reply_open = False

    def _update_status(self):
        """用单个状态胶囊表达启停、重连和听说阶段。"""
        cloud = self.voice_switch.currentData() == "bailian"
        state = getattr(self.runtime, "state", "ready" if self.runtime.running else "stopped")
        client = self.runtime.omni_client
        phone = bool(getattr(client, "phone_usb", False) and callable(getattr(client, "playing_now", None)))
        labels = {"connecting": "连接中", "reconnecting": "重连中 · 采集暂停", "ready": "聆听中",
                  "closed": "会话已关闭", "error": "连接异常", "stopped": "已停止"}
        if self._stopping:
            text = "停止中"
        elif self._stop_error:
            text = "停止未完成"
        elif self._start_thread and self._start_thread.is_alive() and not self.runtime.running:
            text = "启动中"
        elif self.runtime.running:
            text = labels.get(state, "聆听中")
            if state == "ready" and (client.playing_now() if phone else self.context.is_speaking):
                text = "正在回应 · 也在听" if phone else "正在回应"
            if state == "ready" and self.context.is_thinking and not phone:
                text = "大脑正在处理"
        else:
            text = "连接异常" if state == "error" else "语音已停止"
            backend = None if cloud else getattr(self, 'backend', None)
            if backend and backend.state == 'starting':
                text = '后端启动中'
            elif backend and backend.state == 'stopping':
                text = '后端停止中'
            elif backend and backend.state in {'ready', 'external'}:
                text = '后端就绪'

        self.state_pill.setText("● " + text)
        active = self.runtime.running and state == "ready" and not self._stopping
        if self.runtime.running:
            reverse = getattr(client, "consent_reverse_search", False) is True
            web_search = getattr(client, "consent_web_search", False) is True
            image_search = getattr(client, "consent_image_search", False) is True
        else:
            mode = self._search_mode()
            reverse, web_search, image_search = mode == "reverse", mode == "web", mode == "image"
        if self.state_pill.property("active") != active:
            self.state_pill.setProperty("active", active)
            self.state_pill.style().unpolish(self.state_pill)
            self.state_pill.style().polish(self.state_pill)
        if active:
            hint = "对准物品问「这是什么型号？」" if reverse or web_search or image_search else "可以开始说话了"
        elif self.runtime.running or self._stopping:
            hint = text
        elif cloud:
            hint = "配置百炼后点击「启动语音」"
        else:
            hint = "戴好耳机，点击「启动语音」" if self.backend.state in {"ready", "external"} else "先启动后端，再启动语音"
        if hint != self.console.hint:
            self.console.hint = hint
            self.console.viewport().update()
        level = client.get_latest_mic_level() if client and active else 0
        percent = int(min(1., max(0., level)/.15)*100)
        if self.mic_bar.value() != percent:
            self.mic_motion.stop()
            self.mic_motion.setStartValue(self.mic_bar.value())
            self.mic_motion.setEndValue(percent)
            self.mic_motion.start()
        self.mic_level_label.setText(f"{percent}%")
        if self.runtime.running and callable(getattr(client, "elapsed_seconds", None)):
            seconds = client.elapsed_seconds()
            self.session_hint.setText(f"{seconds // 60:02d}:{seconds % 60:02d}")
        elif not self.runtime.running:
            self.session_hint.setText("")
        self._show_overview()
        if self._preview_at is not None and (not self._preview_ready() or not self._fresh_preview()):
            self._clear_preview()
        usb = self.source_combo.currentData()
        video = usb or self.video_enabled_chk.isChecked()
        cloud_label = "百炼 · 语音和开口帧" if video else "百炼 · 仅发送语音"
        private = cloud_label if cloud else "原始音视频不保存"
        if reverse:
            private = "百炼语音和开口帧 · 百度识图＋必应" if cloud else "本地语音 · 百度识图＋必应"
        elif web_search:
            private = "百炼语音和开口帧 · 必应仅收产品词" if cloud else "本地语音 · 必应仅收产品词"
        elif image_search:
            private = "百炼 · 语音、开口帧和图搜图"
        if cloud and usb:
            private += "\n手动测试可能另发一张图给百炼"
        if self.runtime.running and self.config.phone_tools_consent:
            private += "\n云端任务" if self.config.brain_model in CLOUD_MODELS else "\n本地任务"
            private += " · 记录保存在 Mac"
        self.privacy_label.setText(private)
        camera = "USB 后摄" if usb else "Mac" if video else "仅语音"
        pix = self.video_label.pixmap()
        if pix.isNull():
            placeholder = "等待手机实时画面" if usb else "等待实时画面"
            if not active:
                placeholder = text if self.runtime.running or self._stopping else "启动语音后显示画面"
            self.video_label.setText(placeholder if video else "摄像头已关闭")
        else:
            camera += f" · {pix.width()} × {pix.height()}"
        self.camera_hint.setText(camera)
        selected = self.config if self.runtime.running else replace(self.config, gateway_phone_usb=usb)
        enabled, scope = phone_test_status(selected, self._preview_ready(), self._fresh_preview())
        if usb and state == "reconnecting":
            scope = "正在重连，恢复取景后可测试。"
        self.test_hint.setText(scope)
        for button in self.view_tests.values():
            button.setEnabled(enabled)

    def _toggle_run(self):
        """保留主线程权限申请和后台启动，关闭完成前禁止重启。"""
        if self._stopping:
            return
        if self._stop_error:
            self._safe_stop_runtime()
            return
        if self._start_thread and self._start_thread.is_alive():
            self._safe_stop_runtime()
            return
        if self.runtime.running:
            self._safe_stop_runtime()
            return
        mode = self._search_mode()
        config = self._collect_config()
        cloud = config.omni_backend == "bailian"
        if not cloud and self.backend.state not in {'ready', 'external'}:
            self.console.appendPlainText('请先启动后端，并等待就绪后再启动语音。')
            return
        try:
            config.validate_phone_vision_review()
            if cloud:
                BailianConfig.load().validate()
                if not self._confirm_cloud(config.omni_video_enabled):
                    return
                config.bailian_consent = True
            else:
                from src.omni.realtime_protocol import gateway_url
                gateway_url(config.gateway_url, "video")
                from pathlib import Path
                from src.omni.gateway_client import ROOT
                voice = Path(config.omni_ref_audio)
                if not (voice if voice.is_absolute() else ROOT/voice).is_file():
                    raise ValueError("参考音频文件不存在")
            if mode != "off" and not self._confirm_search(config, mode):
                self.notice.setText("已取消启动。可在「设置 → 语音 → 问型号时」改选搜索方式。")
                self.notice.show()
                self.notice_timer.start(5500)
                return
            if config.phone_tools:
                info = phone_tools_notice(config.brain_model, config.omni_backend)
                if QMessageBox.question(self, info["title"], info["body"],
                                       QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                    self.notice.setText("已取消启动。可在「设置 → 语音」关闭「用手机语音下达任务」。")
                    self.notice.show()
                    self.notice_timer.start(5500)
                    return
                config.phone_tools_consent = True
            config.validate_phone_tools()
            if config.omni_video_enabled and not config.gateway_phone_usb:
                from src.omni.media import request_camera_permission
                request_camera_permission(config.gateway_camera)
        except Exception as error:
            self.console.appendPlainText(f"无法启动：{error}")
            return
        self.notice_timer.stop()
        self.notice.hide()
        self._stop_requested = False
        self._reply_open = False
        self.config = config
        self.start_btn.setEnabled(True)
        self.start_btn.setText("停止连接")
        set_icon(self.start_btn, "stop", white=True)
        self._set_options_enabled(False)

        def start_runtime():
            """后台启动出错时通过信号清理半启动设备并显示原因。"""
            if self._stop_requested:
                return
            try:
                self.runtime.start(config)
            except Exception:
                if self._stop_requested:
                    return
                import traceback
                self._stop_runtime_requested.emit()
                self._startup_failed.emit("[GUI] 启动失败：\n" + traceback.format_exc())
                return
            if self._stop_requested:
                if self.runtime.running:
                    self._stop_runtime_requested.emit()
            elif not self.runtime.running:
                self._startup_failed.emit("百炼启动未完成，详情见连接日志。" if cloud else "启动未完成，请检查设备和 Gateway 后端。")

        self._start_thread = threading.Thread(target=start_runtime, daemon=True, name="gui-start")
        self._start_thread.start()

    @Slot()
    def _safe_stop_runtime(self):
        """安全地停止 J.A.C. 运行时，但**不关闭 GUI 窗口**。

        顺序很关键：先停帧定时器 + 清空视频画面（释放 Metal 渲染资源），再释放
        底层资源（摄像头/线程），避免在资源销毁过程中仍在向窗口提交帧，触发
        macOS Metal 断言崩溃（abort/闪退）。停止后 GUI 保持打开，控制台日志完整
        保留，便于调试（debug）。
        """
        self._stop_requested = True
        self.frame_timer.stop()
        self._clear_preview()
        self.video_label.update()
        if self._stopping:
            return
        self._stopping = True
        self.start_btn.setEnabled(False)
        self.start_btn.setText("停止中…")
        self._set_options_enabled(False)

        def _do_stop():
            """在后台等待会话和设备释放，结束前不允许 GUI 再次启动。"""
            failure = ""
            try:
                self.runtime.stop()
                # 启动异常/关闭窗口可能与启动线程相交，确保它退出后不遗留新设备。
                starter = self._start_thread
                if starter is not None and starter is not threading.current_thread():
                    starter.join(timeout=5)
                    if starter.is_alive():
                        raise RuntimeError("启动线程仍在退出，请稍后重试停止")
                if self._close_after_stop:
                    self.runtime.close()
                else:
                    self.runtime.stop()
            except Exception as error:
                failure = f"{type(error).__name__}: {error}"
            self._shutdown_finished.emit(failure)

        threading.Thread(target=_do_stop, daemon=True, name="gui-stop").start()

    @Slot(str)
    def _finish_stop_runtime(self, failure):
        """仅在后台清理完成后恢复启动；清理超时则提供重试，禁止重叠会话。"""
        self._stopping = False
        self._stop_error = failure
        if failure:
            self.console.appendPlainText(f"[GUI] 停止未完成：{failure}")
            self.start_btn.setText("重试停止")
            self.start_btn.setToolTip("重试释放上一次会话的设备")
            self.start_btn.setEnabled(True)
            return
        self._apply_runtime_state(False)
        if self._stop_backend_after_client:
            self._stop_backend_after_client = False
            self.backend.stop()
            if self.backend.owned:
                return
        if self._close_after_stop:
            self.close()

    def _on_state_change(self, running):
        """将任意工作线程的状态通知排队交给 Qt 主线程，不直接修改控件。"""
        self._runtime_state_changed.emit(bool(running))

    @Slot(bool)
    def _apply_runtime_state(self, running):
        """在 Qt 主线程更新状态，并在每次成功启动后恢复持续预览刷新。"""
        # 上一轮停止通知可能晚于下一轮启动到达，避免旧通知停掉新预览。
        if bool(running) != bool(self.runtime.running):
            return
        if self._stopping or self._stop_error:
            return
        if not running and self.runtime.omni_client is not None:
            self.console.appendPlainText("连接已结束，正在清理会话；详情见连接日志。")
            self._safe_stop_runtime()
            return
        if running:
            if self._stop_requested:
                return
            self._resume_preview()
        else:
            self.frame_timer.stop()
            self._clear_preview()
        if not running:
            self.config = replace(self.config, phone_vision_review=False)
            self.vision_review_chk.setChecked(False)
            self._end_reply()
        self.start_btn.setText("停止语音" if running else "启动语音")
        self.start_btn.setProperty("running", running)
        self.start_btn.style().unpolish(self.start_btn)
        self.start_btn.style().polish(self.start_btn)
        set_icon(self.start_btn, "stop" if running else "mic", white=True)
        self.start_btn.setEnabled(True)  # 运行/停止两种状态都必须可点击
        self._set_options_enabled(not running)

    @Slot(str)
    def _handle_startup_failure(self, message):
        """在 Qt 主线程显示失败原因并恢复按钮，兼容工作线程没有 Qt 事件循环。"""
        self.console.appendPlainText(message)
        self._apply_runtime_state(False)

    def _set_options_enabled(self, enabled):
        """锁定所有会影响下一会话的控件，避免呈现无效的实时调节。"""
        for control in self._controls:
            control.setEnabled(enabled)
        self._sync_source_controls()
        self.option_hint.setText("设置在下次启动语音时生效" if enabled else "停止语音后可以修改设置")

    def _collect_config(self):
        """每次启动只选中一种语音检索方式，保留界面偏好，清空上次授权。"""
        backend = self.voice_switch.currentData()
        phone = bool(self.source_combo.currentData())
        mode = self._search_mode()
        return replace(self.config, omni_enabled=True, omni_backend=backend,
            brain_model=self.brain_switch.currentData(),
            bailian_consent=False,
            phone_tools=self._phone_tools_selected(), phone_tools_consent=False,
            phone_vision_review=self._can_vision_review() and self.vision_review_chk.isChecked(),
            phone_reverse_search=mode == "reverse", phone_web_search=mode == "web", phone_image_search=mode == "image",
            reverse_search_consent=False, web_search_consent=False, image_search_consent=False,
            brand_search_consent=False,
            gateway_consent_devices=True, gateway_phone_usb=phone,
            gateway_input_device=None if phone else self.input_device_combo.currentData(),
            gateway_output_device=self.output_device_combo.currentData(),
            gateway_camera=self.camera_spin.value(), gateway_url=self.url_edit.text().strip(),
            gateway_session_seconds=self.session_spin.value(), gateway_retry_limit=self.retry_spin.value(),
            omni_mic_gain=self.mic_gain_spin.value(), omni_fps=self.fps_spin.value(),
            omni_video_enabled=phone or self.video_enabled_chk.isChecked(), omni_ref_audio=self.voice_edit.text().strip(),
            gateway_transcription_enabled=self.transcription_chk.isChecked(),
            whisper_model_dir=self.whisper_dir_edit.text().strip(), gateway_brain_url=self.brain_url_edit.text().strip())

    def _toggle_panel(self, visible):
        """隐藏设置后将空间交给画面与对话记录。"""
        self.settings_drawer.expand(visible)
        self.settings_btn.setToolTip("关闭设置" if visible else "打开设置")

    def closeEvent(self, event):
        """退出先等待会话关闭，然后恢复日志流并释放 Qt 定时器。"""
        if hasattr(self.runtime, "application_closing"):
            self.runtime.application_closing.set()
        self._close_after_stop = True
        starter_alive = self._start_thread is not None and self._start_thread.is_alive()
        memory_thread = getattr(getattr(self.runtime, "memory", None), "thread", None)
        if (self._stopping or self._stop_error or self.runtime.running
                or self.runtime.omni_client is not None or starter_alive
                or (memory_thread and memory_thread.is_alive())
                or (self.runtime.tasks and self.runtime.tasks.thread and self.runtime.tasks.thread.is_alive())):
            event.ignore()
            self._safe_stop_runtime()
            return
        if self.backend.owned:
            event.ignore()
            if self.backend.state != 'stopping':
                self.backend.stop()
            return
        self.backend.close()
        for timer in (self.frame_timer, self.status_timer, self.log_timer):
            timer.stop()
        self.video_label.clear()
        self._pull_logs()
        logging.getLogger().removeHandler(self._log_handler)
        if sys.stdout is self._gui_stream:
            sys.stdout = self._original_streams[0]
        if sys.stderr is self._gui_stream:
            sys.stderr = self._original_streams[1]
        super().closeEvent(event)


def run_gui(config):
    """macOS 26 起优先运行系统 SwiftUI 窗口，旧系统与离屏测试保留 Qt。"""
    from new_computer_download.prepare_macos import build, supported
    if supported() and os.getenv("JAC_GUI") != "qt" and os.getenv("QT_QPA_PLATFORM") not in {"offscreen", "minimal"}:
        try:
            executable = build()
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            print(f"[工作台] 原生组件构建失败，使用 Qt 界面。{error}", file=sys.stderr)
        else:
            from src.omni.mac_host import run_native
            return run_native(config, executable)
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    font = app.font()
    if sys.platform == "darwin":
        font.setFamily("PingFang SC")
    elif sys.platform == "win32":
        font.setFamily("Microsoft YaHei")
    font.setPointSize(11)
    app.setFont(font)
    window = MainWindow(config)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(run_gui(Config.load()))
