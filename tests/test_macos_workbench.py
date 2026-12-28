"""原生入口、模型授权、匿名管道处理器及安装缓存的离线回归。"""
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
import subprocess
import sys

import pytest

from src.brain.model_config import MODEL, BAILIAN_MAX, BAILIAN_35B
from src.omni import bailian_config
from src.omni.mac_host import MacHost, settings_for_start, task_action
from src.utils.config import Config
from new_computer_download import prepare_macos


@pytest.fixture
def host(monkeypatch, tmp_path):
    """替换本机文件、后端探针和管道，绝不接入用户的模型或历史。"""
    from PySide6.QtWidgets import QApplication
    import src.omni.mac_host as module
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(bailian_config, "CONFIG_PATH", tmp_path / "private.json")
    monkeypatch.setattr(module, "load_profile", lambda: {})
    instance = MacHost(Config(), auto_probe=False)
    events = []
    instance.send = lambda kind, data=None: events.append((kind, data))
    try:
        yield instance, events
    finally:
        instance.timer.stop()
        instance.worker.shutdown(wait=True)
        instance.encoder.shutdown(wait=True)
        instance.backend.close()
        instance.runtime.close()
        app.processEvents()


def test_macos_offscreen_never_builds_or_opens_native(monkeypatch):
    """原 Qt 离屏路径可重复使用，不能意外打开原生窗口。"""
    import gui
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    monkeypatch.setattr(prepare_macos, 'supported', lambda: True)
    monkeypatch.setattr(prepare_macos, 'build', lambda: pytest.fail('不应启动原生窗口'))
    class ReachedQt(Exception):
        """在原桌面路径入口停止，避免创建第二个事件循环。"""
    def reached(*_):
        """断言进入 Qt 入口。"""
        raise ReachedQt
    monkeypatch.setattr(gui.QApplication, 'setHighDpiScaleFactorRoundingPolicy', reached)
    with pytest.raises(ReachedQt):
        gui.run_gui(Config())


def test_native_default_entry_and_compatibility(monkeypatch):
    """支持的系统走原生入口，确保传递的仍为本次 CLI 配置。"""
    import gui
    from src.omni import mac_host
    monkeypatch.delenv('QT_QPA_PLATFORM', raising=False)
    monkeypatch.delenv('JAC_GUI', raising=False)
    monkeypatch.setattr(prepare_macos, 'supported', lambda: True)
    monkeypatch.setattr(prepare_macos, 'build', lambda: 'test')
    monkeypatch.setattr(mac_host, 'run_native', lambda config, path: (config.omni_backend, path))
    assert gui.run_gui(Config(omni_backend="bailian")) == ("bailian", "test")


def test_native_separate_consent_and_credentials(host):
    """无授权不能切换或开设备，保存后不回传 API Key，所有档位只影响任务。"""
    instance, events = host
    instance.command({'cmd':'saveKey', 'host':'llm-sample.cn-beijing.maas.aliyuncs.com', 'key':'dummy-private'})
    instance.command({'cmd':'credentials'})
    assert events[-1][1]['exists'] and 'dummy-private' not in str(events)
    with pytest.raises(ValueError, match="确认"):
        instance.command({'cmd':'brain', 'model':BAILIAN_MAX})
    for model in (BAILIAN_MAX, BAILIAN_35B, MODEL):
        instance.command({'cmd':'brain', 'model':model, 'consent': True})
        assert instance.runtime.brain_model == model
        for voice in ('gateway', 'bailian'):
            config = settings_for_start(instance.config, {'omni_backend':voice, 'brain_model':'wrong'}, model, True)
            assert config.brain_model == model and config.omni_backend == voice
            assert config.bailian_consent == (voice == 'bailian')
            assert "dummy-private" not in str(asdict(config))
    with pytest.raises(ValueError, match="确认"):
        settings_for_start(instance.config, {'omni_backend':'bailian','bailian_consent':True}, MODEL, False)
    with pytest.raises(ValueError, match="未知"):
        instance.command({'cmd':'brain','model':'unknown','consent':True})
    assert instance.runtime.omni_client is None


def test_native_locked_routes_and_voice_events(host):
    """运行中禁止改档，跨模型提交被拒绝，转写与模型增量分离。"""
    instance, events = host
    instance.phase = 'live'
    with pytest.raises(ValueError, match="停止语音"):
        instance.command({'cmd':'brain','model':BAILIAN_MAX, 'consent':True})
    with pytest.raises(ValueError, match="变化"):
        instance.command({'cmd':'submit','model':BAILIAN_MAX, 'text':'测试任务', 'inputs':{}})
    instance.dispatch('_frame', (object(), 'stale'))
    assert not events
    instance.runtime.transcript_callback('测试原话')
    instance.runtime.text_callback('回复')
    instance.runtime.reply_finished_callback()
    from PySide6.QtCore import QCoreApplication
    QCoreApplication.processEvents()
    assert events == [('user','测试原话'),('delta','回复'),('end',None)]


def test_native_camera_button_uses_current_authorized_client(host):
    """原生管道只发送一次动作，界面不得提供任意文件、授权另一条通路或复用旧连接。"""
    from types import SimpleNamespace
    instance, events = host
    runtime, clicks = instance.runtime, []
    instance.config.gateway_phone_usb = True
    instance.encoding = True
    client = SimpleNamespace(stats=lambda: {}, get_latest_mic_level=lambda: 0., playing_now=lambda: False,
                             photo_enabled=True, photo_available=True, request_photo=lambda: clicks.append(1) or True,
                             stop=lambda: None)
    runtime.omni_client = client
    runtime.running, runtime.state = True, "ready"
    instance.command({"cmd": "photo"})
    assert not clicks and events[-1][0] == "error"
    instance.phase = "live"
    instance.update()
    assert instance.last_state["canCapture"]
    instance.command({"cmd": "photo"})
    assert clicks == [1]
    client.photo_enabled = client.photo_available = False
    instance.update()
    instance.command({"cmd": "photo"})
    assert clicks == [1] and not instance.last_state["canCapture"] and events[-1][0] == "error"
    runtime.omni_client, runtime.running = None, False


def test_native_approval_is_bound_to_displayed_request():
    """刷新后的任务即使编号相同也不能套用旧审批。"""
    import threading
    received = []
    manager = SimpleNamespace(records={'task':{'action_request':{'digest':'original'}}},
                              lock=threading.RLock(), approve_action=received.append)
    with pytest.raises(ValueError, match="变化"):
        task_action(manager, {'id':'task','action':'approve','digest':'old'})
    assert not received
    task_action(manager, {'id':'task','action':'approve','digest':'original'})
    assert received == ['task']


@pytest.mark.skipif(not prepare_macos.supported(), reason="要求 macOS 26 SDK")
@pytest.mark.timeout(280)
def test_native_application_and_signature():
    """编译和检查生产应用，走无窗口 Swift 自检，不调用任何用户资料或设备。"""
    executable = prepare_macos.build()
    assert Path(executable).is_file()
    subprocess.run(['codesign','--verify','--strict',str(executable.parents[2])], check=True, timeout=15)
    result = subprocess.run([str(executable),'--check'], capture_output=True, text=True, timeout=15, check=True)
    assert "SwiftUI Liquid Glass ready" in result.stdout


def test_native_voice_creation_requires_separate_consent(host, monkeypatch):
    """原生音色指令独立校验空间、上传许可和忙碌状态，不走设备和任务入口。"""
    from PySide6.QtCore import QCoreApplication
    from src.omni import bailian_voice
    instance, events = host
    settings = bailian_config.BailianConfig("llm-test.cn-beijing.maas.aliyuncs.com", "dummy-private")
    settings.save()
    monkeypatch.setattr(bailian_voice, "_post", lambda *_: pytest.fail("不应发送请求"))
    msg = dict(cmd="voiceSelection", action="create", host=settings.api_host, consent=False)
    instance.command(msg)
    with pytest.raises(ValueError, match="等待音色"):
        instance.command(msg)
    instance.worker.submit(lambda: None).result(timeout=3)
    QCoreApplication.processEvents()
    assert not instance.voice_busy and events[-1][0] == "voiceSelection"
    assert "单独同意" in events[-1][1]["message"]
    instance.command(dict(msg, host="other", consent=True))
    instance.worker.submit(lambda: None).result(timeout=3)
    QCoreApplication.processEvents()
    assert not instance.voice_busy and not events[-1][1]["action"]
    assert settings.api_key not in str(events) and instance.runtime.omni_client is None
