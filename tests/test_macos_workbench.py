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
        instance.controls.shutdown(wait=True)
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


def test_native_voice_search_receives_current_consent_texts(host, monkeypatch):
    """原生与 Qt 复用检索服务说明，首次握手不预先同意任何检索。"""
    from src.omni import phone_search, phone_web
    instance, events = host
    monkeypatch.setattr(instance, "background", lambda _: None)
    instance.command({"cmd": "hello"})
    kind, setup = events[0]
    assert kind == "setup"
    assert not any(setup["config"][name] for name in (
        "phone_web_search", "web_search_consent", "phone_image_search", "image_search_consent",
        "phone_reverse_search", "reverse_search_consent"))
    notices = setup["phoneNotices"]
    assert notices["web"]["body"] == phone_web.WEB_CONSENT and notices["image"]["body"] == phone_search.CONSENT
    assert notices["reverse"]["body"] == phone_web.REVERSE_CONSENT
    assert "音色" in notices["cloud"] and "计费" in notices["cloud"]
    assert "拍照查同款" not in str(notices)


@pytest.mark.parametrize("cloud,mode", [
    (False, "reverse"), (False, "web"), (True, "reverse"), (True, "web"), (True, "image"),
])
def test_native_voice_search_requires_fresh_permissions(host, monkeypatch, cloud, mode):
    """界面选择不能替代授权，云端免费检索不依赖本地转写，重启不沿用上次授权。"""
    instance, _ = host
    if cloud:
        bailian_config.BailianConfig("llm-test.cn-beijing.maas.aliyuncs.com", "dummy-private").save()
    changes = dict(omni_backend="bailian" if cloud else "gateway", gateway_phone_usb=True,
                   gateway_transcription_enabled=not cloud, bailian_consent=True)
    modes = ("reverse", "web", "image")
    for name in modes:
        changes[f"phone_{name}_search"] = name == mode
        changes[f"{name}_search_consent"] = True
    approved = {f"{mode}_consent": True}
    for name in modes:
        if name != mode:
            with pytest.raises(ValueError):
                settings_for_start(instance.config, changes, MODEL, cloud, **{f"{name}_consent": True})
    with pytest.raises(ValueError):
        settings_for_start(instance.config, changes, MODEL, cloud, **{f"{mode}_consent": 1})
    if cloud:
        with pytest.raises(ValueError):
            settings_for_start(instance.config, changes, MODEL, False, **approved)
    cfg = settings_for_start(instance.config, changes, MODEL, cloud, **approved)
    assert all(getattr(cfg, f"{name}_search_consent") is (name == mode) for name in modes)
    with pytest.raises(ValueError):
        settings_for_start(cfg, changes, MODEL, cloud)
    with pytest.raises(ValueError, match="单独"):
        settings_for_start(cfg, changes, MODEL, cloud, reverse_consent=True, web_consent=True)
    with pytest.raises(ValueError):
        settings_for_start(cfg, dict(changes, phone_reverse_search=True, phone_web_search=True), MODEL, cloud, **approved)
    # 走实际的 Swift 消息字段和宿主分派，截住请求设备和建立网络连接前的最后一步。
    starts = []
    monkeypatch.setattr(instance, "start", lambda: starts.append(instance.config))
    instance.backend.state = "external"
    packet = dict(cmd="start", config=changes, consent=cloud)
    with pytest.raises(ValueError):
        instance.command(packet)
    packet[mode + "Consent"] = True
    instance.command(packet)
    instance.start_thread.join(timeout=2)
    assert starts == [cfg]


def test_native_preview_no_longer_accepts_capture_commands(host):
    """原生管道即使收到旧版点击指令，也不能读取图像或触发检索。"""
    instance, events = host
    runtime = instance.runtime
    instance.config.gateway_phone_usb = True
    instance.encoding = True
    client = SimpleNamespace(stats=lambda: {}, get_latest_mic_level=lambda: 0., playing_now=lambda: False,
                             photo_enabled=True, photo_available=True, request_photo=lambda: pytest.fail("触发了旧检索"),
                             stop=lambda: None)
    runtime.omni_client = client
    runtime.running, runtime.state = True, "ready"
    instance.phase = "live"
    instance.update()
    assert "canCapture" not in instance.last_state and not hasattr(runtime, "capture_product")
    events.clear()
    instance.command({"cmd": "photo"})
    assert not events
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
