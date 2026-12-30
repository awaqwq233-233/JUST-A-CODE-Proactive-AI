"""离屏验证 GUI 停止/重启后的真实定时器刷新，不打开采集或播放设备。"""

import logging
import os
import sys
import threading
import time

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtTest import QTest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt

import gui
from src.utils.config import Config


class FakeClient:
    """为每次启动生成不同颜色的帧，检查预览确实来自新会话。"""

    def __init__(self, blue):
        """创建有区别的合成视频帧和拉取计数。"""
        self.blue = blue
        self.frame_reads = 0

    def get_latest_frame(self):
        """生成纯内存 BGR 帧，不访问摄像头。"""
        self.frame_reads += 1
        frame = np.zeros((48, 64, 3), dtype="uint8")
        frame[:, :, 0] = self.blue
        return frame

    def get_latest_mic_level(self):
        """提供固定模拟音量。"""
        return 0.05

    def get_reply_text(self):
        """提供固定模拟回复。"""
        return "模拟回复"


class FakeRuntime:
    """同步发布启停通知，独立验证 Qt 定时器生命周期。"""

    def __init__(self, context, on_state_change):
        """绑定回调，不构造生产媒体客户端。"""
        self.callback = on_state_change
        self.running = self.omni_mode = False
        self.omni_client = None
        self.starts = 0
        self.tasks = None
        self.brain_model = gui.LOCAL_BRAIN

    def select_brain(self, model):
        """复用正式的模型授权检查，保持模拟设备隔离。"""
        from src.omni.desktop_runtime import DesktopRuntime
        DesktopRuntime.select_brain(self, model)

    def set_task_inputs(self, inputs):
        """记录清除尚未提交的资料。"""
        self.task_inputs = inputs

    def start(self, config=None):
        """模拟新会话创建并通知 GUI。"""
        self.starts += 1
        self.omni_client = FakeClient(self.starts * 50)
        if config:
            self.omni_client.consent_reverse_search = config.reverse_search_consent
            self.omni_client.consent_web_search = config.web_search_consent
            self.omni_client.consent_image_search = config.image_search_consent
        self.running = self.omni_mode = True
        self.callback(True)

    def stop(self):
        """模拟关闭会话并通知 GUI。"""
        self.running = self.omni_mode = False
        self.omni_client = None
        self.callback(False)

    def start_tasks(self):
        """旧GUI生命周期测试不启动真实模型或持久化任务。"""
        return None

    def close(self):
        """模拟完整退出；任务管理器由新专项测试单独验证。"""
        self.stop()


@pytest.fixture
def window(monkeypatch):
    """创建离屏窗口，结束时恢复日志重定向与 pytest 的输出捕获。"""
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    streams = sys.stdout, sys.stderr
    handlers = list(logging.getLogger().handlers)
    monkeypatch.setattr(gui, "DesktopRuntime", FakeRuntime)
    controller_class = gui.BackendController

    def external_backend(parent):
        """已有后端模拟仅服务于客户端启停测试，不做网络探测。"""
        controller = controller_class(parent, auto_probe=False)
        controller.state = 'external'
        return controller

    monkeypatch.setattr(gui, 'BackendController', external_backend)
    instance = gui.MainWindow(Config())
    instance.setStyleSheet(gui.TECH_QSS)
    try:
        yield instance
    finally:
        instance.close()
        wait_gui(lambda: not instance._stopping)
        app.processEvents()
        instance.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        app.processEvents()
        sys.stdout, sys.stderr = streams
        for handler in list(logging.getLogger().handlers):
            if handler not in handlers:
                logging.getLogger().removeHandler(handler)


def wait_gui(predicate, timeout=3):
    """持续处理 Qt 事件直到后台启停结束，避免用固定短等待掩盖线程调度。"""
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        QTest.qWait(20)
    assert predicate(), "后台 GUI 操作未在预期时间内完成"


def test_preview_returns_after_stop_and_restart(window):
    """连续三次启停：停止必须停绘制，重新 ready 必须恢复定时拉帧和新图像。"""
    window.show()
    for index in range(3):
        window._stop_requested = False
        window.runtime.start()
        QTest.qWait(100)
        assert window.frame_timer.isActive(), "重启后帧刷新定时器没有恢复"
        client = window.runtime.omni_client
        assert client.frame_reads > 0
        pixmap = window.video_label.pixmap()
        assert pixmap is not None and not pixmap.isNull()
        assert pixmap.toImage().pixelColor(0, 0).blue() == (index + 1) * 50
        previous_reads = client.frame_reads
        wait_gui(lambda: client.frame_reads > previous_reads)
        assert client.frame_reads > previous_reads, "画面只刷新一次，没有持续更新"
        window._safe_stop_runtime()
        wait_gui(lambda: not window._stopping)
        assert not window.frame_timer.isActive()
        assert window.start_btn.text() == "启动语音"


def test_worker_ready_notification_updates_preview_on_qt_thread(window):
    """工作线程只排队通知，真正恢复 Qt 定时器和新画面必须发生在主线程。"""
    window.show()
    window.frame_timer.stop()
    window.runtime.running = window.runtime.omni_mode = True
    window.runtime.omni_client = FakeClient(80)
    worker = threading.Thread(target=window._on_state_change, args=(True,))
    worker.start()
    worker.join(timeout=1)
    assert not worker.is_alive()
    assert not window.frame_timer.isActive(), "工作线程直接操作了 Qt 定时器"
    QTest.qWait(100)
    assert window.frame_timer.isActive()
    assert window.runtime.omni_client.frame_reads > 0
    assert window.start_btn.text() == "停止语音"


def test_stale_stop_notification_does_not_hide_new_session(window):
    """迟到的上一轮停止通知不能停止当前会话预览或解锁启动按钮。"""
    window.show()
    window.runtime.start()
    QTest.qWait(80)
    window._on_state_change(False)
    QTest.qWait(30)
    assert window.runtime.running and window.frame_timer.isActive()
    assert window.start_btn.text() == "停止语音"


def test_worker_startup_failure_restores_controls_on_qt_thread(window):
    """没有 Qt 事件循环的启动线程也能通过信号恢复失败后的 GUI 控件。"""
    window.start_btn.setEnabled(False)
    window.start_btn.setText("启动中…")
    worker = threading.Thread(target=window._startup_failed.emit, args=("模拟启动失败",))
    worker.start()
    worker.join(timeout=1)
    assert not worker.is_alive()
    assert not window.start_btn.isEnabled()
    QTest.qWait(80)
    assert window.start_btn.isEnabled() and window.start_btn.text() == "启动语音"
    assert not window.frame_timer.isActive()
    assert "模拟启动失败" in window.console.toPlainText()


def test_startup_exception_cleans_partially_started_runtime(window, monkeypatch):
    """工作线程初始化抛错时，主线程回收已启动部分并恢复可再次启动的控件。"""
    def fail_start(config):
        """模拟运行标志已设置、设备尚未完成初始化时的异常。"""
        window.runtime.running = True
        raise RuntimeError("模拟初始化异常")

    monkeypatch.setattr(window.runtime, "start", fail_start)
    window.video_enabled_chk.setChecked(False)
    window._toggle_run()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        QTest.qWait(20)
        if (not window._stopping and not window.runtime.running and window.start_btn.isEnabled()
                and "模拟初始化异常" in window.console.toPlainText()):
            break
    assert not window.runtime.running
    assert not window.frame_timer.isActive()
    assert window.start_btn.isEnabled() and window.start_btn.text() == "启动语音"
    assert "模拟初始化异常" in window.console.toPlainText()


def test_preview_clear_erases_entire_painted_widget(window):
    """检查控件实际像素而非空 pixmap，停止后两侧不得残留上一帧。"""
    window.show()
    window.runtime.start()
    QTest.qWait(100)
    window._safe_stop_runtime()
    wait_gui(lambda: not window._stopping)
    image = window.video_label.grab().toImage()
    for x in (8, image.width() - 9):
        color = image.pixelColor(x, image.height() // 2)
        assert color.name() == "#eef3fc", "停止后未恢复浅色取景框"
    assert all(image.pixelColor(x, image.height() // 2).name() != "#000032"
               for x in range(image.width())), "停止后仍有旧合成帧残留"


def test_slow_stop_keeps_qt_responsive_and_blocks_restart(window, monkeypatch):
    """延迟设备清理时立即清屏，Qt 不阻塞且完成前不能再次启动。"""
    from PySide6.QtCore import QTimer
    release = threading.Event()
    original_stop = window.runtime.stop

    def slow_stop():
        """模拟 Worker 关闭耗时，不接触真实设备。"""
        assert release.wait(3)
        original_stop()

    monkeypatch.setattr(window.runtime, "stop", slow_stop)
    window.runtime.start()
    QTest.qWait(60)
    processed = []
    try:
        window._safe_stop_runtime()
        assert window._stopping and not window.start_btn.isEnabled()
        assert window.start_btn.text() == "停止中…"
        assert window.video_label.pixmap().isNull()
        window._toggle_run()
        assert window.runtime.starts == 1
        QTimer.singleShot(0, lambda: processed.append(True))
        QTest.qWait(40)
        assert processed, "停止等待阻塞了 Qt 主线程"
    finally:
        release.set()
        wait_gui(lambda: not window._stopping)
    assert window.start_btn.isEnabled() and window.start_btn.text() == "启动语音"
    window.video_enabled_chk.setChecked(False)
    window._toggle_run()
    wait_gui(lambda: window.runtime.starts == 2 and window.start_btn.text() == "停止语音")


def test_stop_cleans_client_even_if_running_flag_is_false(window):
    """异常提前关闭 running 标志后，停止仍须清理残留客户端和画面。"""
    window.runtime.start()
    QTest.qWait(60)
    window.runtime.running = False
    assert window.runtime.omni_client is not None
    window._safe_stop_runtime()
    wait_gui(lambda: not window._stopping)
    assert window.runtime.omni_client is None
    assert window.video_label.pixmap().isNull()


def test_close_window_waits_for_shutdown(window, monkeypatch):
    """退出窗口必须等待关闭握手完成，不能直接终止 daemon 会话线程。"""
    release = threading.Event()
    original_stop = window.runtime.stop

    def slow_stop():
        """模拟仍在关闭的会话。"""
        assert release.wait(3)
        original_stop()

    monkeypatch.setattr(window.runtime, "stop", slow_stop)
    window.show()
    window.runtime.start()
    QTest.qWait(60)
    try:
        window.close()
        QTest.qWait(30)
        assert window.isVisible() and window._stopping
    finally:
        release.set()
        wait_gui(lambda: not window._stopping)
    assert not window.isVisible()


def test_stop_failure_requires_retry_before_start(window, monkeypatch):
    """停止超时不得伪装可启动；重试成功后才解锁下一次启动。"""
    original_stop = window.runtime.stop

    def failed_stop():
        """模拟尚未完成设备释放。"""
        raise RuntimeError("模拟停止超时")

    window.runtime.start()
    QTest.qWait(60)
    monkeypatch.setattr(window.runtime, "stop", failed_stop)
    window._safe_stop_runtime()
    wait_gui(lambda: not window._stopping)
    assert window.start_btn.text() == "重试停止"
    assert "模拟停止超时" in window.console.toPlainText()
    assert window._stop_error
    monkeypatch.setattr(window.runtime, "stop", original_stop)
    window._toggle_run()
    wait_gui(lambda: not window._stopping)
    assert not window._stop_error and window.runtime.starts == 1
    assert window.start_btn.text() == "启动语音"


def test_camera_geometry_preserves_full_frame_without_black_bars(window):
    """用整控件像素验证 4:3 和宽画面不裁切、不拉伸、不留黑边。"""
    from PySide6.QtGui import QPixmap, QColor
    window.show()
    for width, height in ((640, 480), (960, 540)):
        window.video_container.set_ratio(width, height)
        pix = QPixmap(width, height)
        pix.fill(QColor("#f08060"))
        window.video_label.setPixmap(pix)
        QTest.qWait(30)
        label = window.video_label
        assert abs(label.width()/label.height() - width/height) < .01
        image = label.grab().toImage()
        for x, y in ((20, image.height()//2), (image.width()-21, image.height()//2),
                     (image.width()//2, 20), (image.width()//2, image.height()-21)):
            assert image.pixelColor(x, y).name() == "#f08060"


def test_all_gateway_settings_are_collected_and_locked_while_running(window):
    """验证新参数均被收集，运行中不可修改，收起面板仍保留值。"""
    window.mic_gain_spin.setValue(2.5)
    window.fps_spin.setValue(8)
    window.session_spin.setValue(60)
    window.retry_spin.setValue(2)
    window.camera_spin.setValue(1)
    window.video_enabled_chk.setChecked(False)
    window.input_device_combo.addItem("测试麦克风", 4)
    window.input_device_combo.setCurrentIndex(1)
    window.output_device_combo.addItem("测试耳机", 6)
    window.output_device_combo.setCurrentIndex(1)
    config = window._collect_config()
    assert (config.omni_mic_gain, config.omni_fps, config.gateway_session_seconds, config.gateway_retry_limit) == (2.5, 8, 60, 2)
    assert (config.gateway_camera, config.gateway_input_device, config.gateway_output_device) == (1, 4, 6)
    assert not config.omni_video_enabled
    window.runtime.start()
    QTest.qWait(50)
    assert all(not control.isEnabled() for control in window._controls)
    window._safe_stop_runtime()
    wait_gui(lambda: not window._stopping)
    assert all(control.isEnabled() for control in window._controls)
    assert window._collect_config() == config


def test_reply_fragments_remain_continuous_and_logs_are_separate(window):
    """回复分片不能插入多余换行；连接日志独立且不丢失。"""
    window._append_reply("你好，")
    window._append_reply("bo s s。")
    assert "你好，bo s s。" in window.console.toPlainText()
    window._end_reply()
    window._append_reply("下一句。")
    assert window.console.toPlainText().count("J.A.C. ·") == 2
    window.log_q.put("[Gateway] connecting\n")
    window._pull_logs()
    assert "connecting" not in window.console.toPlainText()
    assert "connecting" in window.diagnostics.toPlainText()


def test_refresh_devices_preserves_selection_without_starting_streams(window, monkeypatch):
    """设备刷新只查询名称，输入输出分别过滤并保留选择。"""
    import sounddevice as sd
    monkeypatch.setattr(sd, "query_devices", lambda: [
        {"name": "麦克风", "max_input_channels": 1, "max_output_channels": 0},
        {"name": "耳机", "max_input_channels": 0, "max_output_channels": 2},
    ])
    window.output_device_combo.addItem("已选择耳机", 1)
    window.output_device_combo.setCurrentIndex(1)
    window._refresh_devices()
    assert window.input_device_combo.count() == 2
    assert window.output_device_combo.currentData() == 1
    assert "耳机" in window.output_device_combo.currentText()
    assert not window.runtime.running


def test_compact_window_and_collapsed_settings_keep_readable_layout(window):
    """最小窗口下保持可读对话区，收起设置后内容获得额外空间。"""
    window.resize(1100, 700)
    window.show()
    QTest.qWait(30)
    assert not window.option_panel.isVisible()
    full_width = window.content_splitter.width()
    window.settings_btn.click()
    drawer = window.settings_drawer
    wait_gui(lambda: drawer.width() == drawer.extent + drawer.gap)
    assert window.console.width() >= 240
    assert window.video_label.width() >= 280
    previous = window.content_splitter.width()
    window.settings_btn.click()
    wait_gui(lambda: not window.option_panel.isVisible())
    assert window.content_splitter.width() == full_width > previous


def test_reverse_settings_and_return_home_preserves_edits(window):
    """连续点击反转动画，返回对话后重新定位设备页仍保留未应用的参数。"""
    window.show()
    drawer = window.settings_drawer
    window.settings_btn.click()
    wait_gui(lambda: 0 < drawer.width() < drawer.extent + drawer.gap)
    window.settings_btn.click()
    wait_gui(lambda: not drawer.isVisible())
    window.settings_btn.click()
    wait_gui(lambda: drawer.width() == drawer.extent + drawer.gap)
    for index, button in enumerate(window.option_tabs):
        button.click()
        assert window.pages.currentIndex() == index
    window.url_edit.setText("ws://127.0.0.1:8006")
    window.diagnostics_btn.click()
    wait_gui(lambda: window.diagnostics.isVisible() and window.log_drawer.height() > 20)
    window.home_btn.click()
    wait_gui(lambda: not drawer.isVisible() and not window.diagnostics.isVisible())
    window._show_devices()
    assert window.pages.currentIndex() == 0
    assert window.url_edit.text() == "ws://127.0.0.1:8006"


def test_restored_tasks_and_uncertain_audio_leave_conversation_alone(window):
    """历史恢复按任务去重，未确认片段只进诊断，不打断当前对话。"""
    window.show()
    window._append_transcript("这是什么")
    window._append_reply("咖啡豆")
    before = window.console.toPlainText()
    for task_id in ("a", "a", "b"):
        window._append_task("task_restored", {"id": task_id})
    assert "2 项" in window.task_center_btn.toolTip()
    window._append_task("transcription_rejected", {"reason": "no_speech", "sequence": 14})
    assert "有效人声不足" in window.diagnostics.toPlainText()
    assert not window.notice.isVisible()
    assert window.console.toPlainText() == before
    window._append_task("rejected", {"code": "playback_overlap"})
    assert window.notice.isVisible() and "重叠" in window.notice.text()
    assert window.console.toPlainText() == before


def test_log_streams_are_restored_after_close(window):
    """结束 GUI 不遗留标准输出重定向或后台日志处理器。"""
    original = window._original_streams
    window.close()
    assert (sys.stdout, sys.stderr) == original
    assert window._log_handler not in logging.getLogger().handlers


def test_failed_connection_cleans_residual_client_before_restart(window):
    """连接异常提前清除 running 标志后，GUI 先回收残留客户端再恢复启动。"""
    window.runtime.start()
    QTest.qWait(50)
    window.runtime.running = False
    window.runtime.state = "error"
    window._on_state_change(False)
    wait_gui(lambda: window.runtime.omni_client is None and not window._stopping)
    assert window.start_btn.text() == "启动语音" and window.start_btn.isEnabled()
    assert not window.frame_timer.isActive()
    assert "清理会话" in window.console.toPlainText()


def attach_test_backend(window, tmp_path):
    """为 GUI 安装真实 Qt 子进程，替代模型后端而保留控制生命周期。"""
    from src.omni.backend_control import BackendController
    script = tmp_path / 'gui_launcher.py'
    script.write_text("import json,signal,sys,time\n"
        "def stop(signum,frame):\n    time.sleep(.15)\n    raise SystemExit(0)\n"
        "signal.signal(signal.SIGTERM,stop)\n"
        "print(json.dumps({'event':'jac.backend','state':'ready'}),flush=True)\n"
        "while True:\n    time.sleep(.1)\n", encoding='utf-8')
    window.backend.close()
    window.backend = BackendController(window, auto_probe=False, launcher=script)
    window.backend.changed.connect(window._on_backend_change)
    window.backend.log.connect(window._backend_log)
    window.backend_profile = {key: str(tmp_path) for key in ('demo_dir', 'engine_dir', 'model_dir')}
    return window.backend


def test_gui_backend_button_starts_and_stops_real_subprocess(window, tmp_path):
    """后端按钮真正启动和回收进程，文字随机器状态改变。"""
    backend = attach_test_backend(window, tmp_path)
    window._toggle_backend()
    wait_gui(lambda: backend.state == 'ready')
    assert window.backend_btn.text() == '停止后端' and backend.owned
    window._toggle_backend()
    wait_gui(lambda: backend.state == 'stopped' and not backend.owned)
    assert window.backend_btn.text() == '启动后端'


def test_stopping_backend_waits_for_media_session_cleanup(window, tmp_path, monkeypatch):
    """媒体尚未退出时保持后端存活，清理成功后才终止三进程启动器。"""
    backend = attach_test_backend(window, tmp_path)
    window._toggle_backend()
    wait_gui(lambda: backend.state == 'ready')
    release = threading.Event()
    original = window.runtime.stop

    def slow_media_stop():
        """模拟真实 Gateway 关闭握手尚在等待。"""
        assert release.wait(3)
        original()

    monkeypatch.setattr(window.runtime, 'stop', slow_media_stop)
    window.runtime.start()
    QTest.qWait(40)
    try:
        window._toggle_backend()
        QTest.qWait(40)
        assert window._stopping and backend.state == 'ready' and backend.owned
    finally:
        release.set()
        wait_gui(lambda: not window._stopping and not backend.owned)
    assert backend.state == 'stopped' and not window.runtime.running


def test_close_window_waits_for_owned_backend_process(window, tmp_path):
    """关闭 GUI 后等启动器完成温和回收，不能直接退出遗留模型进程。"""
    backend = attach_test_backend(window, tmp_path)
    window.show()
    window._toggle_backend()
    wait_gui(lambda: backend.state == 'ready')
    window.close()
    assert window.isVisible() and backend.owned
    wait_gui(lambda: not backend.owned and not window.isVisible())


def test_voice_start_requires_ready_backend_without_opening_devices(window, monkeypatch):
    """后端未就绪时不发起客户端启动或首次摄像头权限请求。"""
    window.backend.state = 'stopped'
    def forbidden(*args):
        """没有后端时任何设备权限调用都是错误。"""
        pytest.fail('后端未就绪时访问了设备')
    import src.omni.media as media
    monkeypatch.setattr(media, 'request_camera_permission', forbidden)
    window._toggle_run()
    assert not window.runtime.running and window.runtime.starts == 0
    assert '先启动后端' in window.console.toPlainText()


@pytest.mark.parametrize("state", ["submitted", "partial", "failed"])
def test_local_task_terminal_states_keep_real_report(window, tmp_path, state):
    """请求提交、部分结果和失败均显示真实记录，且不渲染输出中的网页标签。"""
    path = tmp_path / "本地任务.md"
    path.write_text("本地执行证据", encoding="utf-8")
    window._append_task("action_dispatched", dict(name="open_app", arguments={"app_name": "Calculator"}))
    window._append_task(state, dict(path=str(path), answer="bo s s，<b>原样文本</b>"))
    text = window.console.toPlainText()
    assert "启动请求已提交" in text and "<b>原样文本</b>" in text
    assert window.open_report_btn.isEnabled() and window._latest_report == path


def test_website_choice_buttons_only_forward_bound_ids(window, monkeypatch, tmp_path):
    """GUI 不直接打开 URL；旧候选清除和停止期间撤销也能更新按钮。"""
    calls = []
    monkeypatch.setattr(window.runtime, 'choose_website', lambda token, index: calls.append((token, index)) or True, raising=False)
    report = tmp_path / 'website.md'
    report.write_text('网站候选记录', encoding='utf-8')
    detail = {'id':'one', 'answer':'请确认网站', 'path':str(report), 'website':{
        'token':'bound-token', 'candidates':[{'id':1,'title':'测试站点','url':'https://example.com/'}]}}
    window._append_task('needs_input', detail)
    assert not window.website_choices[0].isHidden()
    window.website_choices[0].click()
    assert calls == [('bound-token', 1)]
    assert window.open_report_btn.isEnabled()
    window._stopping = True
    window._append_task('website_choices_cleared', {})
    assert all(button.isHidden() for button in window.website_choices)
    assert window._website_token is None
    window._stopping = False


@pytest.mark.parametrize("phone,video,notice", [
    (True, True, "旁人讲话也可能触发"), (False, True, "一张开口画面"), (False, False, "只发送声音"),
])
def test_cloud_notice_follows_input_and_defaults_to_cancel(window, monkeypatch, phone, video, notice):
    """离屏检查传输边界，不点击同意或连接设备。"""
    def inspect(box):
        """不进入窗口事件循环，只检查当前配置对应的授权文字。"""
        assert "持续发送" in box.text() and "费用" in box.text()
        assert notice in box.informativeText()
        assert ("本机和百炼" in box.informativeText()) == phone
        assert ("音色" in box.informativeText() and "计费" in box.informativeText()) == phone
        assert box.defaultButton().text() == "取消"

    window.source_combo.setCurrentIndex(window.source_combo.findData(phone))
    monkeypatch.setattr(gui.QMessageBox, "exec", inspect)
    assert not window._confirm_cloud(video)


def test_phone_source_keeps_independent_output_and_restores_desktop_controls(window):
    """选择手机时禁用桌面输入，保留独立输出，切回后恢复原视频设置。"""
    instance = window
    instance.video_enabled_chk.setChecked(False)
    instance.input_device_combo.addItem("测试麦克风", 8)
    instance.input_device_combo.setCurrentIndex(instance.input_device_combo.findData(8))
    instance.source_combo.setCurrentIndex(instance.source_combo.findData(True))
    instance.output_device_combo.addItem("测试耳机", 12)
    instance.output_device_combo.setCurrentIndex(instance.output_device_combo.findData(12))
    config = instance._collect_config()
    assert config.gateway_phone_usb and config.omni_video_enabled
    assert config.gateway_input_device is None and instance.clear_websites_btn.isHidden()
    assert config.gateway_output_device == 12 and instance.output_device_combo.isEnabled()
    assert not instance.input_device_combo.isEnabled() and not instance.camera_spin.isEnabled()
    instance._set_options_enabled(False)
    assert not instance.source_combo.isEnabled()
    instance._set_options_enabled(True)
    assert not instance.input_device_combo.isEnabled()
    instance.source_combo.setCurrentIndex(instance.source_combo.findData(False))
    assert instance.input_device_combo.isEnabled() and not instance._collect_config().omni_video_enabled
    assert instance._collect_config().gateway_input_device == 8
    assert not instance.clear_websites_btn.isHidden() and not instance.clear_websites_btn.isEnabled()


def test_bailian_switch_and_consent(window, monkeypatch, tmp_path):
    """无本地服务或参考音时也能选云端，每次启动前重新确认，运行中锁定选择。"""
    from src.omni import bailian_config, media
    monkeypatch.setattr(bailian_config, "CONFIG_PATH", tmp_path / "bailian.json")
    monkeypatch.setattr(media, "request_camera_permission", lambda *_: pytest.fail("意外探测摄像头"))
    window.backend.state = "stopped"
    window.voice_edit.setText("missing.wav")
    assert window.voice_switch.currentData() == "gateway"
    window.voice_switch.setValue(1)
    window.source_combo.setCurrentIndex(window.source_combo.findData(True))
    assert window.backend_btn.isHidden() and not window.bailian_btn.isHidden()
    assert not window.transcription_chk.isEnabled() and not window.url_edit.isEnabled()
    assert "开口帧" in window.privacy_label.text()
    window.search_combo.setCurrentIndex(window.search_combo.findData("off"))
    monkeypatch.setattr(gui.QMessageBox, "question", lambda *_: pytest.fail("关闭检索后不应要求授权"))
    monkeypatch.setattr(gui.QMessageBox, "exec", lambda *_: pytest.fail("关闭检索后不显示品牌选项"))
    window._toggle_run()
    assert not window.runtime.starts and "API Key" in window.console.toPlainText()
    gui.BailianConfig("llm-test.cn-beijing.maas.aliyuncs.com", "masked").save()
    answers = iter([False, True, False])
    monkeypatch.setattr(window, "_confirm_cloud", lambda video: video and next(answers))
    window._toggle_run()
    assert not window.runtime.starts
    window._toggle_run()
    wait_gui(lambda: window.start_btn.text() == "停止语音")
    assert window.runtime.starts == 1 and not window.voice_switch.isEnabled()
    assert not window.brain_switch.isEnabled()
    assert not window.bailian_btn.isEnabled() and window.config.bailian_consent
    window._on_backend_change("error", "本地后端已退出")
    assert window.runtime.running
    window._safe_stop_runtime()
    wait_gui(lambda: not window._stopping)
    window._toggle_run()
    assert window.runtime.starts == 1 and not window._collect_config().bailian_consent
    window.voice_switch.setValue(0)
    assert not window.backend_btn.isHidden() and window.transcription_chk.isEnabled()
    assert window.voice_edit.text() == "missing.wav" and "masked" not in window.console.toPlainText()


def test_bailian_gui_writes_only_private_file(window, monkeypatch, tmp_path):
    """通过真实 Qt 密码框填写配置，后续打开不显示原密钥，保存不会启动会话。"""
    from src.omni import bailian_config
    monkeypatch.setattr(bailian_config, "CONFIG_PATH", tmp_path / "secrets" / "bailian.json")
    window.voice_switch.setValue(1)
    seen = []

    def edit(dialog):
        """检查密码控件后第一次输入，第二次留空保留。"""
        host, key = dialog.findChildren(gui.QLineEdit)
        assert key.echoMode() == gui.QLineEdit.Password and not key.text()
        if not seen:
            host.setText("llm-test.cn-beijing.maas.aliyuncs.com")
            key.setText("private-value")
        seen.append(True)
        return gui.QDialog.Accepted

    monkeypatch.setattr(gui.QDialog, "exec", edit)
    window.bailian_btn.click()
    window.bailian_btn.click()
    assert len(seen) == 2 and gui.BailianConfig.load().api_key == "private-value"
    assert "private-value" not in repr(window._collect_config()) + window.console.toPlainText()
    assert not window.runtime.starts


def test_drag_independent_models_and_cancel(window, monkeypatch, tmp_path):
    """拖动跨过中档不提前授权，取消回原档，六种组合都独立生效。"""
    from src.omni import bailian_config
    monkeypatch.setattr(bailian_config, "CONFIG_PATH", tmp_path / "config.json")
    approvals = []

    def confirm(model):
        """只拒绝第二次，验证从 Max 切回云端 35B 时可撤销。"""
        approvals.append(model)
        return len(approvals) != 2

    monkeypatch.setattr(window, "_confirm_brain", confirm)
    gui.BailianConfig("llm-test.cn-beijing.maas.aliyuncs.com", "private-test").save()
    window.resize(1100, 700)
    window.show()
    QTest.qWait(30)
    brain, voice = window.brain_switch, window.voice_switch
    assert not brain.geometry().intersects(voice.geometry())
    assert not brain.geometry().intersects(window.bailian_btn.geometry())
    QTest.mousePress(brain, Qt.LeftButton, pos=QPoint(36, 20))
    QTest.mouseMove(brain, QPoint(148, 20))
    assert not approvals and 0.5 < brain.position < 1.5
    QTest.mouseRelease(brain, Qt.LeftButton, pos=QPoint(246, 20))
    assert approvals == ["qwen4-max"] and window.runtime.brain_model == "qwen4-max"
    QTest.keyClick(brain, Qt.Key_Left)
    assert approvals == ["qwen4-max", "qwen4-35b-a3b"] and brain.value() == 2
    for index, model in enumerate(gui.BRAIN_LABELS):
        QTest.mouseClick(brain, Qt.LeftButton, pos=QPoint(40 + 94 * index, 20))
        for option, backend in enumerate(("gateway", "bailian")):
            QTest.mouseClick(voice, Qt.LeftButton, pos=QPoint(42 + 116 * option, 20))
            config = window._collect_config()
            assert config.omni_backend == backend
            assert config.brain_model == window.runtime.brain_model == model
            assert window.brain_url_edit.isEnabled() == (model in gui.LOCAL_MODELS)
            assert window.url_edit.isEnabled() == (option == 0)
    assert not window.runtime.starts


def test_missing_cloud_brain_key_does_not_switch(window, monkeypatch, tmp_path):
    """无密钥的云端大脑不会影响已选择的语音。"""
    from src.omni import bailian_config
    monkeypatch.setattr(bailian_config, "CONFIG_PATH", tmp_path / "missing.json")
    monkeypatch.setattr(window, "_confirm_brain", lambda *_: True)
    window.voice_switch.setValue(1)
    window.brain_switch.setValue(2)
    assert window.brain_switch.value() == 0 and window.voice_switch.value() == 1
    assert "API Key" in window.console.toPlainText()


def test_bailian_voice_dialog_cancel_create_and_switch(window, monkeypatch, tmp_path):
    """验证复刻确认默认取消、后台请求、状态回显和本地切换，始终不启动设备。"""
    from src.omni import bailian_config, bailian_voice
    monkeypatch.setattr(bailian_config, "CONFIG_PATH", tmp_path / "secrets" / "bailian.json")
    settings = bailian_config.BailianConfig("llm-test.cn-beijing.maas.aliyuncs.com", "private-key")
    settings.save()
    identifier = f"qwen-omni-vc-{bailian_voice._name(settings)}-voice-offline"
    calls = []
    approvals = iter([False, True])

    def answer(box):
        """模拟先取消再明确同意，检查默认键不会批准上传。"""
        assert box.defaultButton().text() == "取消"
        text = "同意上传并创建" if next(approvals) else "取消"
        next(button for button in box.buttons() if button.text() == text).click()

    def response(saved, fields):
        """仅在工作线程返回内存数据，禁止模拟动作占用界面线程。"""
        assert threading.current_thread() != threading.main_thread() and saved == settings
        calls.append(fields["action"])
        if fields["action"] == "list":
            return {"voice_list": []}
        return {"voice": identifier, "target_model": bailian_config.MODEL}

    def edit(dialog):
        """检查未保存的密钥不会用于复刻，立即切换不影响设备授权。"""
        assert dialog.voice_button.isEnabled()
        dialog.key.setText("editing")
        assert not dialog.voice_button.isEnabled()
        dialog.key.clear()
        dialog.voice_button.click()
        assert not calls and not dialog.busy
        dialog.voice_button.click()
        assert dialog.busy
        wait_gui(lambda: not dialog.busy)
        assert dialog.voice_button.text() == "切回 Tina" and identifier not in dialog.voice_label.text()
        dialog.voice_button.click()
        wait_gui(lambda: not dialog.busy)
        assert dialog.voice_button.text() == "使用银狼"
        return gui.QDialog.Rejected

    monkeypatch.setattr(bailian_voice, "_post", response)
    monkeypatch.setattr(gui.QMessageBox, "exec", answer)
    monkeypatch.setattr(gui.BailianDialog, "exec", edit)
    window._edit_bailian()
    assert calls == ["list", "create"] and bailian_voice.selected_voice(settings) == "Tina"
    assert not window.runtime.starts and not window.config.bailian_consent


@pytest.mark.parametrize("cloud,mode", [
    (False, "reverse"), (False, "web"), (True, "reverse"), (True, "web"), (True, "image"),
])
def test_phone_search_is_a_separate_per_launch_decision(window, monkeypatch, tmp_path, cloud, mode):
    """两路默认选择百度识图并用必应核对，拒绝或重启时均不能沿用旧同意。"""
    from src.omni import bailian_config
    monkeypatch.setattr(bailian_config, "CONFIG_PATH", tmp_path / "bailian.json")
    if cloud:
        gui.BailianConfig("llm-test.cn-beijing.maas.aliyuncs.com", "masked").save()
    else:
        monkeypatch.setattr(gui.BailianConfig, "load", lambda: pytest.fail("本地网页搜索不能读百炼凭据"))
    combo = window.search_combo
    assert window.search_panel.isHidden() and combo.currentData() == "reverse"
    window.source_combo.setCurrentIndex(window.source_combo.findData(True))
    window.transcription_chk.setChecked(False)
    assert window.search_panel.isHidden() and window._search_mode() == "off"
    if cloud:
        window.voice_switch.setValue(1)
    else:
        window.transcription_chk.setChecked(True)
    assert not window.search_panel.isHidden() and (combo.findData("image") >= 0) == cloud
    assert window._collect_config().phone_reverse_search
    combo.setCurrentIndex(combo.findData(mode))
    config = window._collect_config()
    for name in ("reverse", "web", "image"):
        assert getattr(config, f"phone_{name}_search") is (mode == name)
        assert getattr(config, f"{name}_search_consent") is False
    assert ("开口画面" in window.search_hint.text()) == cloud
    if mode == "web":
        assert "不向必应传图" in window.search_hint.text()
    choices = iter([False, True, False])
    calls = []

    def confirm(box):
        """检查弹窗只解释当前的传输、费用并默认拒绝。"""
        title, body = box.text(), box.informativeText()
        assert box.defaultButton().text() == "取消"
        assert box.checkBox() is not None and not box.checkBox().isChecked()
        brand = box.checkBox().text()
        assert "单问品牌" in brand and "本机难辨" in brand
        if mode == "image":
            assert "图搜图" in title and "百炼" in body and "计费" in body and "必应" not in body
            assert "百炼" in brand and "计费" in brand and "传图" in brand
        elif mode == "web":
            assert "免费" in title and "必应" in body and "Mac" in body and "百度" not in body
            assert "必应" in brand and "产品词" in brand and "传图" not in brand
        else:
            assert "百度" in title and "必应" in title
            assert all(word in body for word in ("百度", "必应", "中央", "元数据", "Mac"))
            assert all(word in brand for word in ("百度", "传图", "必应"))
        assert "拍照查同款" not in body
        calls.append(title)
        allow = next(choices)
        if not allow:
            box.checkBox().setChecked(True)
        label = "允许本次检索" if allow else "取消"
        next(button for button in box.buttons() if button.text() == label).click()

    monkeypatch.setattr(window, "_confirm_cloud", lambda video: True)
    monkeypatch.setattr(gui.QMessageBox, "exec", confirm)
    window._toggle_run()
    assert not window.runtime.starts and "已取消启动" in window.notice.text()
    window._toggle_run()
    wait_gui(lambda: window.start_btn.text() == "停止语音")
    assert window.notice.isHidden()
    assert not window.config.brand_search_consent
    for name in ("reverse", "web", "image"):
        assert getattr(window.config, f"{name}_search_consent") is (name == mode)
    assert not combo.isEnabled()
    window._update_status()
    assert "这是什么型号" in window.console.hint
    assert ("百炼" in window.privacy_label.text()) == cloud
    assert ("必应" in window.privacy_label.text()) == (mode != "image")
    assert ("百度" in window.privacy_label.text()) == (mode == "reverse")
    assert ("图搜图" in window.privacy_label.text()) == (mode == "image")
    window._safe_stop_runtime()
    wait_gui(lambda: not window._stopping)
    config = window._collect_config()
    assert not config.image_search_consent and not config.web_search_consent and not config.reverse_search_consent
    window._toggle_run()
    assert len(calls) == 3 and window.runtime.starts == 1
    window.source_combo.setCurrentIndex(window.source_combo.findData(False))
    config = window._collect_config()
    assert window.search_panel.isHidden()
    assert not config.phone_image_search and not config.phone_web_search and not config.phone_reverse_search


def test_phone_search_off_survives_source_changes(window):
    """显式关闭后切换来源不会重新打开，也不会在本地启用隐藏的付费选项。"""
    window.source_combo.setCurrentIndex(window.source_combo.findData(True))
    window.voice_switch.setValue(1)
    combo = window.search_combo
    combo.setCurrentIndex(combo.findData("image"))
    window.voice_switch.setValue(0)
    assert combo.findData("image") == -1 and combo.currentData() == "web"
    assert window._collect_config().phone_web_search and not window._collect_config().phone_reverse_search
    combo.setCurrentIndex(combo.findData("off"))
    for phone, cloud in [(False, True), (True, True), (True, False)]:
        window.source_combo.setCurrentIndex(window.source_combo.findData(phone))
        window.voice_switch.setValue(int(cloud))
        assert combo.currentData() == "off"
        config = window._collect_config()
        assert not config.phone_web_search and not config.phone_image_search and not config.phone_reverse_search


@pytest.mark.parametrize("state,code,phrase", [
    ("visual_upgrade", "phone_question", "手机连续追问"),
    ("reply_audio_failed", "followup_full", "已满"),
    ("reply_audio_failed", "followup_expired", "等待过久"),
    ("reply_audio_failed", "evidence_voice_missing", "文字回答"),
    ("reply_audio_failed", "label_check_failed", "核对这张照片"),
])
def test_phone_voice_notices_describe_the_actual_condition(window, state, code, phrase):
    """队列和标签异常给出准确的恢复步骤，且不篡改聊天文字。"""
    window._append_task(state, {"code": code})
    assert phrase in window.notice.text() and "连接状态" not in window.notice.text()


def test_phone_preview_has_no_capture_control(window):
    """首屏只展示取景与语音提示，测试须显式展开，旧拍照指令不恢复。"""
    runtime = window.runtime
    window.source_combo.setCurrentIndex(window.source_combo.findData(True))
    runtime.start()
    client = runtime.omni_client
    client.photo_enabled = client.photo_available = client.consent_web_search = True
    for state in ("ready", "reconnecting", "ready"):
        runtime.state = state
        window._update_status()
        assert not window.camera_hint.isHidden()
        assert ("这是什么型号" in window.console.hint) == (state == "ready")
        assert window.test_panel.isHidden() and not window.tests_btn.isChecked()
        assert all("拍照" not in button.text() for button in window.findChildren(QtWidgets.QAbstractButton))
    runtime.stop()
