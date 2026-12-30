"""任务中心：独立于语音连接的进度、恢复控制与资料补充。"""
import re
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, QSaveFile, QIODevice, QThreadPool, Signal, Slot
from PySide6.QtGui import QDesktopServices, QPixmap, QPainter, QPen, QColor
from src.brain.model_config import BRAIN_LABELS, CLOUD_MODELS, MODEL
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                               QTreeWidget, QTreeWidgetItem, QPlainTextEdit, QCheckBox,
                               QDialogButtonBox, QFileDialog, QMessageBox, QMenu, QHeaderView)

from .workbench_state import TASK_ACTIVE, task_action, task_snapshot

LABELS = {'queued': '排队', 'running': '执行中', 'pausing': '正在暂停', 'cancelling': '正在取消',
          'paused': '已暂停', 'needs_input': '等待补充', 'completed': '完成', 'partial': '部分完成',
          'cancelled': '已取消', 'failed': '失败', 'deferred': '等待云端接入', 'corrupt': '状态损坏',
          'publishing': '正在交付', 'submitted': '已提交', 'no_answer': '暂无答案'}


class TaskCenter(QDialog):
    """轻量列表轮询内存状态，文件解析和模型执行始终在管理器后台线程。"""

    operation_returned = Signal(str, bool)
    stop_waiting = Signal()

    def __init__(self, manager, parent=None, *, compose=None, reports=None, speech=None):
        """按任务编号展示进度和结果，次要操作收进菜单，不占用对话区。"""
        super().__init__(parent)
        self.manager = manager
        self.speech = speech if speech is not None else {}
        self.records = {}
        self.pending = False
        self.operation_returned.connect(self.operation_finished, Qt.QueuedConnection)
        self.setWindowTitle('J.A.C. · 后台任务')
        self.resize(980, 600)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(14)
        header = QHBoxLayout()
        title = QLabel('后台任务')
        title.setObjectName('heading')
        header.addWidget(title)
        header.addStretch()
        if reports is not None:
            latest = QPushButton('最近报告')
            latest.setMenu(reports)
            header.addWidget(latest)
        self.emergency = QPushButton('停止电脑操作')
        self.emergency.clicked.connect(lambda: self.dispatch_action('', 'stopActions'))
        header.addWidget(self.emergency)
        self.compose = QPushButton('任务与资料')
        self.compose.setObjectName('primary')
        self.compose.setVisible(compose is not None)
        if compose is not None:
            self.compose.clicked.connect(compose)
        header.addWidget(self.compose)
        layout.addLayout(header)
        feedback = QHBoxLayout()
        self.submission = QLabel()
        self.submission.setTextFormat(Qt.PlainText)
        self.submission.setWordWrap(True)
        self.submission.setObjectName('hint')
        self.submission.hide()
        feedback.addWidget(self.submission, 1)
        self.end_wait = QPushButton('结束等待')
        self.end_wait.clicked.connect(self.stop_waiting)
        self.end_wait.hide()
        feedback.addWidget(self.end_wait)
        layout.addLayout(feedback)
        self.counts = QLabel()
        self.counts.setObjectName('hint')
        layout.addWidget(self.counts)
        body = QHBoxLayout()
        body.setSpacing(16)
        self.items = QTreeWidget()
        self.items.setHeaderLabels(['任务', '状态'])
        self.items.setRootIsDecorated(False)
        self.items.header().setStretchLastSection(False)
        self.items.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.items.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.items.itemSelectionChanged.connect(self.show_detail)
        body.addWidget(self.items, 2)
        column = QVBoxLayout()
        column.setSpacing(10)
        self.stage = QLabel('选择任务以查看进度')
        self.stage.setObjectName('sectionTitle')
        self.activity = QLabel()
        self.activity.setTextFormat(Qt.PlainText)
        self.activity.setWordWrap(True)
        self.metrics = QLabel()
        self.metrics.setObjectName('hint')
        column.addWidget(self.stage)
        column.addWidget(self.activity)
        column.addWidget(self.metrics)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText('结果、当前步骤和需要你确认的操作会显示在这里。')
        column.addWidget(self.detail, 1)
        row = QHBoxLayout()
        self.actions = {}
        for title, action in [('暂停', 'pause'), ('继续', 'resume'), ('取消任务…', 'cancel'),
                              ('补充资料', 'supplement'), ('核对操作', 'approve'), ('打开报告', 'report')]:
            button = QPushButton(title)
            button.clicked.connect(lambda checked=False, value=action: self.act(value))
            self.actions[action] = button
            row.addWidget(button)
        row.addStretch()
        self.more = QPushButton('更多')
        menu = QMenu(self)
        for title, action in [('打开结果文件夹', 'open'), ('移到队首', 'prioritize'),
                              ('增加 30 分钟 / 120 次', 'extend'), ('删除记录', 'delete')]:
            self.actions[action] = menu.addAction(title, lambda checked=False, value=action: self.act(value))
        self.actions['export'] = menu.addAction('另存 Word…', self.save_word)
        self.more.setMenu(menu)
        row.addWidget(self.more)
        column.addLayout(row)
        body.addLayout(column, 3)
        layout.addLayout(body, 1)
        self.message = QLabel('插话、停止语音或关闭此面板都不会暂停任务。退出程序时保存进度。')
        self.message.setTextFormat(Qt.PlainText)
        self.message.setObjectName('hint')
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.show_detail()
        self.refresh()

    def submission_status(self, note, pending, uncertain):
        """提交等待期间仍可浏览、暂停和取消已有任务，只禁用再次提交。"""
        # 文件路径和长错误码没有天然断点，给标签增加软换行机会，原始回执仍保留在主窗口。
        self.submission.setText(re.sub(r'([!-~]{32})(?=[!-~])', r'\1' + '\u200b', note))
        self.submission.setVisible(bool(note))
        self.compose.setEnabled(not pending)
        self.end_wait.setVisible(uncertain)

    def showEvent(self, event):
        """恢复任务视图时读取新状态，随后只在可见期间刷新。"""
        super().showEvent(event)
        self.refresh()
        self.timer.start(500)

    def hideEvent(self, event):
        """最小化或隐藏任务视图后不再轮询完整快照，后台任务仍在执行。"""
        self.timer.stop()
        super().hideEvent(event)

    def selected(self):
        """读取所选稳定任务编号，不把界面行号当执行标识。"""
        item = self.items.currentItem()
        return item.data(0, Qt.UserRole) if item else None

    def save_word(self):
        """从已发布清单核对 DOCX 哈希，用户用系统另存窗口明确选择交付位置。"""
        import hashlib
        from src.brain.agent.materials import read_bytes
        try:
            identifier = self.selected()
            if not identifier:
                raise ValueError('请先选择已有 Word 结果的任务。')
            record = self.manager.store.load(identifier)
            if record['status'] not in {'completed', 'partial'} or not record.get('report'):
                raise ValueError('该任务尚未发布可导出的 Word。')
            files = record['publication']['files']
            names = [name for name in files if name.endswith('.docx') and Path(name).name == name]
            if not names:
                raise ValueError('该任务没有 Word 产物。')
            name = names[0]
            if len(names) > 1:
                from PySide6.QtWidgets import QInputDialog
                name, ok = QInputDialog.getItem(self, '选择 Word', '文件', names, 0, False)
                if not ok:
                    return
            data = read_bytes(Path(record['report']).parent / name)
            if hashlib.sha256(data).hexdigest() != files[name]:
                raise ValueError('产物与发布清单不符。')
            from PySide6.QtCore import QStandardPaths
            desktop = Path(QStandardPaths.writableLocation(QStandardPaths.DesktopLocation))
            path, _ = QFileDialog.getSaveFileName(self, '另存 Word', str(desktop / name), 'Word (*.docx)')
            if not path:
                return
            target = QSaveFile(path)
            if not target.open(QIODevice.WriteOnly) or target.write(data) != len(data) or not target.commit():
                raise OSError(target.errorString())
            self.message.setText('已另存到 ' + path)
        except (KeyError, ValueError, OSError, RuntimeError) as error:
            self.message.setText(str(error))

    def refresh(self):
        """仅在快照变化时重排，始终保持用户选中的任务和结果阅读位置。"""
        records = task_snapshot(self.manager)
        if records is None:
            return
        if self.counts.text() and records == list(self.records.values()):
            return
        self.records = {r['task_id']: r for r in records}
        active = sum(r['status'] in TASK_ACTIVE for r in records)
        queued = sum(r['status'] == 'queued' for r in records)
        waiting = sum(r['status'] == 'needs_input' for r in records)
        paused = sum(r['status'] == 'paused' for r in records)
        self.counts.setText(f'正在执行 {active}　 排队 {queued}　 待补充 {waiting}　 已暂停 {paused}　 全部 {len(records)}'
                            if records else '还没有任务。可以通过「任务与资料」或已授权的手机语音下达任务。')
        selected = self.selected()
        item = self.items.currentItem()
        in_view = item is not None and self.items.viewport().rect().intersects(self.items.visualItemRect(item))
        bar = self.items.verticalScrollBar()
        previous = bar.value()
        self.items.blockSignals(True)
        self.items.clear()
        for record in records:
            title = ' '.join(record.get('request', '').split())[:100]
            if record['status'] == 'running' and record.get('activity'):
                title += '\n' + record['activity']
            item = QTreeWidgetItem([title, LABELS.get(record['status'], record['status'])])
            item.setData(0, Qt.UserRole, record['task_id'])
            self.items.addTopLevelItem(item)
            if record['task_id'] == selected:
                self.items.setCurrentItem(item)
        if self.items.currentItem() is None and records:
            self.items.setCurrentItem(self.items.topLevelItem(0))
        elif selected:
            bar.setValue(previous)
            # 状态变化会把首行移动到历史记录。只跟随原本可见的选中行，用户主动翻页时不抢回滚动条。
            if in_view and self.selected() == selected:
                self.items.scrollToItem(self.items.currentItem())
        self.items.blockSignals(False)
        self.show_detail()

    def show_detail(self):
        """只呈现实际调用、检查点与交付结果，停用当前状态下不可执行的操作。"""
        record = self.records.get(self.selected(), {})
        status = record.get('status', '')
        activity = record.get('activity', '') if status == 'running' else ''
        detail = self.speech.get(self.selected(), '') if status in {'completed', 'partial', 'deferred', 'needs_input'} else activity
        self.activity.setText(detail)
        self.activity.setVisible(bool(detail))
        active = status in {'running', 'queued', 'publishing'}
        resumable = status in {'paused', 'needs_input', 'failed'}
        report = bool(record.get('report'))
        visible = dict(pause=active, resume=resumable, cancel=active, supplement=resumable,
                       approve=bool(record.get('action_request')), report=report)
        for key, show in visible.items():
            self.actions[key].setVisible(show)
            self.actions[key].setEnabled(not self.pending)
        self.more.setEnabled(bool(record) and not self.pending)
        self.actions['prioritize'].setEnabled(status == 'queued')
        self.actions['extend'].setEnabled(resumable)
        self.actions['delete'].setEnabled(status not in TASK_ACTIVE | {'queued'})
        self.actions['open'].setEnabled(report)
        word = report and status in {'completed', 'partial'} and record.get('can_export_word') is True
        self.actions['export'].setVisible(word)
        self.actions['export'].setEnabled(word and not self.pending)
        if not record:
            self.detail.clear()
            self.metrics.clear()
            self.stage.setText('选择任务以查看进度')
            return
        brain = BRAIN_LABELS.get(record.get('brain_model', MODEL), '未知型号')
        self.stage.setText(LABELS.get(status, status) + ' · ' + brain)
        budget = record.get('budget', {})
        self.metrics.setText(f"阶段 {record.get('stage', 0)}　工具调用 {budget.get('used_calls', 0)}"
                             f"/{budget.get('calls', 0)}　已执行 {budget.get('used_seconds', 0):.0f} 秒")
        lines = [record['request']]
        if not activity and record.get('message') and record.get('message') != record.get('answer'):
            lines += ['', record['message']]
        if record.get('action_request'):
            lines += ['', '待确认', record['action_request']['detail']]
        if record.get('answer'):
            lines += ['', '任务结果' if report else '任务反馈', record['answer']]
        if report:
            lines += ['', '报告文件', record['report']]
        if record.get('plan'):
            lines += ['', '执行计划']
            lines += [f'{i}. {step}' for i, step in enumerate(record['plan'], 1)]
        lines += ['', record['task_id']]
        text = '\n'.join(lines)
        if text != self.detail.toPlainText():
            self.detail.setPlainText(text)

    def supplement(self, identifier):
        """一次补充说明和明确选择的文件，刷新旧资料须由用户勾选。"""
        dialog = QDialog(self)
        dialog.setWindowTitle('补充资料并继续同一任务')
        dialog.resize(620, 400)
        layout = QVBoxLayout(dialog)
        note = QPlainTextEdit()
        note.setPlaceholderText('补充任务要求、缺失字段或更正信息')
        layout.addWidget(note)
        files, label = [], QLabel('尚未选择新文件')
        choose = QPushButton('选择补充文件')
        def select_files():
            """将用户选择的精确路径加入补充授权，不自动扫描其他目录。"""
            selected, _ = QFileDialog.getOpenFileNames(dialog, '选择补充文件')
            files[:] = selected
            label.setText('已选择 ' + str(len(files)) + ' 份文件')
        choose.clicked.connect(select_files)
        layout.addWidget(choose)
        layout.addWidget(label)
        refresh = QCheckBox('确认使用已修改文件的当前版本，并重新计算受影响结果')
        layout.addWidget(refresh)
        reviewed = QCheckBox('已核对上次结果不明的操作；上方填写实际结果，继续时重新观察')
        layout.addWidget(reviewed)
        record = self.records[identifier]
        if record.get('brain_model') in CLOUD_MODELS:
            label.setText('补充文字将交给原百炼模型，文件和电脑操作仅限本地任务。')
            for widget in (choose, refresh, reviewed):
                widget.hide()
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.Accepted:
            self.dispatch_action(identifier, 'supplement', files=files, note=note.toPlainText(),
                                 refresh=refresh.isChecked(), reviewed=reviewed.isChecked())

    def dispatch_action(self, identifier, action, **values):
        """用确定的任务编号和本次核对的内容提交操作，不在界面线程等待文件落盘。"""
        urgent = action == 'stopActions'
        if urgent:
            if not self.emergency.isEnabled():
                return
            self.emergency.setEnabled(False)
            self.message.setText('已请求停止电脑操作，正在等待任务确认…')
        else:
            if self.pending:
                return
            self.pending = True
            self.message.setText('正在处理任务操作…')
        self.show_detail()
        manager = self.manager

        def execute():
            """与 SwiftUI 共用任务指令校验，面板关闭后不再给已释放窗口发送回执。"""
            try:
                task_action(manager, dict(id=identifier, action=action, **values))
                result = '已向有电脑操作权限的任务请求暂停。' if urgent else '操作已处理。'
            except Exception as error:
                result = str(error)
            try:
                self.operation_returned.emit(result, urgent)
            except RuntimeError:
                pass

        QThreadPool.globalInstance().start(execute)

    @Slot(str, bool)
    def operation_finished(self, result, urgent):
        """控制回执只更新当前快照，用户在执行期间选择的其他任务保持不变。"""
        if urgent:
            self.emergency.setEnabled(True)
        else:
            self.pending = False
        self.message.setText(result)
        if self.isVisible():
            self.refresh()
        self.show_detail()

    def act(self, action):
        """向管理器提交精确控制，失败原因留在界面，不影响其他任务。"""
        identifier = self.selected()
        if not identifier:
            self.message.setText('请先选择任务。')
            return
        try:
            record = self.records[identifier]
            if action == 'supplement':
                return self.supplement(identifier)
            if action == 'cancel' and not self.confirm_cancel(record):
                return
            if action == 'approve':
                request = record.get('action_request')
                if not request:
                    raise ValueError('没有待确认操作')
                if self.confirm_action(request):
                    self.dispatch_action(identifier, action, digest=request['digest'])
                return
            elif action == 'delete':
                if QMessageBox.question(self, '删除所选任务记录？', '删除恢复资料，已交付文件仍会保留。',
                                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                    return
            elif action == 'extend':
                if QMessageBox.question(self, '延长任务预算？', '增加 30 分钟和 120 次工具调用，可能增加模型用量。',
                                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                    return
            elif action in {'open', 'report'}:
                if not record.get('report') or not Path(record['report']).is_file():
                    raise ValueError('该任务尚未交付结果文件')
                path = Path(record['report'])
                if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent if action == 'open' else path))):
                    raise ValueError('未能打开结果文件')
                return
            self.dispatch_action(identifier, action)
        except Exception as error:
            self.message.setText(str(error))

    def confirm_cancel(self, record):
        """明确不可恢复的目标，默认保留。确认框打开期间任务列表仍可刷新。"""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle('取消这项任务？')
        box.setTextFormat(Qt.PlainText)
        box.setText(' '.join(record.get('request', '').split())[:80])
        box.setInformativeText('取消后无法继续，已执行的操作不会撤回。')
        cancel = box.addButton('取消任务', QMessageBox.DestructiveRole)
        keep = box.addButton('保留任务', QMessageBox.RejectRole)
        box.setDefaultButton(keep)
        box.setEscapeButton(keep)
        box.exec()
        approved = box.clickedButton() is cancel
        box.deleteLater()
        return approved

    def confirm_action(self, request):
        """显示精确动作及窗口截图标记，避免用户只能凭坐标批准视觉候选。"""
        if not request.get('preview'):
            box = QMessageBox(QMessageBox.Question, '确认本次具体操作', request['detail'],
                              QMessageBox.Yes | QMessageBox.No, self)
            box.setTextFormat(Qt.PlainText)
            box.setDefaultButton(QMessageBox.No)
            return box.exec() == QMessageBox.Yes
        dialog = QDialog(self)
        dialog.setWindowTitle('确认截图中的操作目标')
        layout = QVBoxLayout(dialog)
        description = QLabel(request['detail'])
        description.setTextFormat(Qt.PlainText)
        description.setWordWrap(True)
        layout.addWidget(description)
        preview = request['preview']
        pixmap = QPixmap(preview['path'])
        if pixmap.isNull():
            raise ValueError('截图预览已缺失，请重新定位')
        painter = QPainter(pixmap)
        painter.setPen(QPen(QColor('#ff3050'), 3))
        painter.drawEllipse(preview['x']-12, preview['y']-12, 24, 24)
        painter.end()
        label = QLabel()
        label.setPixmap(pixmap.scaled(800, 600, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        layout.addWidget(label)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        return dialog.exec() == QDialog.Accepted
