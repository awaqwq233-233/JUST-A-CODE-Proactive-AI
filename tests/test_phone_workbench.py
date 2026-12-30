"""两套工作台的手机语音任务授权。离屏界面与本机消息都在实际启动设备之前截断。"""

from copy import deepcopy
from dataclasses import replace
import threading
import time
from types import SimpleNamespace

import pytest

from test_gateway_gui_restart import wait_gui, window
from test_macos_workbench import host
import gui
from src.brain.model_config import BRAIN_LABELS, CLOUD_MODELS, LOCAL_MODELS, MODEL
from src.omni.mac_host import settings_for_start
from src.utils.config import Config, phone_tools_notice


@pytest.fixture
def credentials(monkeypatch):
    """只记录是否检查过独立的百炼设置，不读凭据或发出请求。"""
    calls = []
    monkeypatch.setattr(gui.BailianConfig, "load", lambda: SimpleNamespace(validate=lambda: calls.append("validate")))
    return calls


def test_permission_not_read_from_environment(monkeypatch):
    """外部配置和其他用途的同意都不授予手机工具权限。"""
    for name in ("JAC_PHONE_TOOLS", "JAC_PHONE_TOOLS_CONSENT", "JAC_CONSENT_DEVICES"):
        monkeypatch.setenv(name, "true")
    cfg = Config.load()
    assert cfg.gateway_consent_devices and not cfg.phone_tools and not cfg.phone_tools_consent
    cfg.validate_phone_tools()
    cfg = replace(cfg, gateway_phone_usb=True, phone_tools=True, bailian_consent=True,
                  web_search_consent=True, reverse_search_consent=True, image_search_consent=True)
    with pytest.raises(ValueError, match="单独"):
        cfg.validate_phone_tools()


def test_vision_review_requires_local_explicit_video_session(monkeypatch):
    """本机复核不能通过环境、其他授权或形似布尔的输入开启。"""
    for key in ("JAC_PHONE_VISION_REVIEW", "JAC_CONSENT_VISION_REVIEW", "JAC_CONSENT_DEVICES"):
        monkeypatch.setenv(key, "true")
    assert Config.load().phone_vision_review is False
    with pytest.raises(ValueError):
        Config.load(overrides={"phone_vision_review": True})
    cfg = Config(gateway_phone_usb=True, gateway_consent_devices=True, phone_vision_review=True)
    for addr in ("http://127.0.0.1:12345", "http://localhost:9000/", "http://[::1]:1234"):
        replace(cfg, gateway_brain_url=addr).validate_phone_vision_review()
    for key in ("gateway_phone_usb", "gateway_consent_devices", "gateway_transcription_enabled", "omni_video_enabled",
                "phone_vision_review"):
        for value in (None, "true", 1, 0, False):
            if key == "phone_vision_review" and value is False:
                continue
            with pytest.raises(ValueError, match="9B"):
                replace(cfg, **{key: value}).validate_phone_vision_review()
    with pytest.raises(ValueError, match="9B"):
        replace(cfg, omni_backend="bailian", bailian_consent=True).validate_phone_vision_review()
    for addr in (None, "https://localhost", "http://localhost.example", "http://user@127.0.0.1",
                 "http://127.0.0.1:65536", "http://[::1]other", "http://127.0.0.1/path", "http://127.0.0.1?x"):
        with pytest.raises(ValueError, match="LM Studio"):
            replace(cfg, gateway_brain_url=addr).validate_phone_vision_review()


def test_native_vision_review_not_restored_by_preferences(host, monkeypatch):
    """只采纳此次启动请求中的明确选择，忽略快照和旧前端的同名设置。"""
    instance, events = host
    instance.backend.state = "external"
    starts = []
    monkeypatch.setattr(instance, "start", lambda: starts.append(instance.config))
    monkeypatch.setattr(instance, "background", lambda _: None)
    values = dict(gateway_phone_usb=True, omni_video_enabled=True, phone_vision_review=True)
    launch = dict(cmd="start", config=values)
    for bad in (1, 0, None, "true"):
        with pytest.raises(ValueError, match="9B"):
            instance.command(dict(launch, visionReviewConsent=bad))
    for bad in (dict(omni_video_enabled=False), dict(omni_backend="bailian"), dict(gateway_transcription_enabled=False)):
        with pytest.raises(ValueError, match="9B"):
            instance.command(dict(launch, visionReviewConsent=True, config=values | bad))
    assert not starts
    instance.command(dict(launch, visionReviewConsent=True))
    instance.start_thread.join(timeout=2)
    assert len(starts) == 1 and starts[0].phone_vision_review and not starts[0].phone_tools
    instance.command({"cmd": "hello"})
    assert not events[-1][1]["config"]["phone_vision_review"]
    assert "qwen3.5-9b" in events[-1][1]["phoneNotices"]["review"]["body"]
    instance.dispatch("_stopped", "")
    assert not instance.config.phone_vision_review
    instance.command(launch)
    instance.start_thread.join(timeout=2)
    assert len(starts) == 2 and not starts[1].phone_vision_review


@pytest.mark.parametrize("model", BRAIN_LABELS)
def test_qt_vision_review_is_a_single_local_session(window, credentials, monkeypatch, model):
    """切设备、切语音、停转写或结束会话后均需重新选，任务大脑独立。"""
    review = window.vision_review_chk
    assert review.isHidden() and not review.isChecked()
    window.source_combo.setCurrentIndex(window.source_combo.findData(True))
    window.search_combo.setCurrentIndex(window.search_combo.findData("off"))
    assert not review.isHidden() and not window._collect_config().phone_vision_review
    for update in (window.transcription_chk.setChecked, window.source_combo.setCurrentIndex,
                   lambda enabled: window.voice_switch.setValue(int(not enabled))):
        review.setChecked(True)
        update(False)
        assert review.isHidden() and not review.isChecked() and not window._collect_config().phone_vision_review
        update(True)
        assert not review.isHidden() and not window._collect_config().phone_vision_review
    monkeypatch.setattr(window, "_confirm_brain", lambda _: True)
    window.brain_switch.setValue(list(BRAIN_LABELS).index(model))
    review.click()
    assert window.brain_url_edit.isEnabled()
    assert all(part in window.vision_review_hint.text() for part in ("同一张图", "qwen3.5-9b", "原答", "联网权限"))
    window._toggle_run()
    wait_gui(lambda: window.start_btn.text() == "停止语音")
    assert window.config.phone_vision_review and not review.isEnabled() and review.isChecked()
    assert not window.config.phone_tools and not window.config.phone_web_search and not window.config.phone_reverse_search
    assert window.config.brain_model == model and bool(credentials) == (model in CLOUD_MODELS)
    window._safe_stop_runtime()
    wait_gui(lambda: not window._stopping)
    assert not review.isChecked() and not window.config.phone_vision_review and not window._collect_config().phone_vision_review
    assert window.brain_url_edit.isEnabled() == (model in LOCAL_MODELS)


@pytest.mark.parametrize("change", [
    {"gateway_phone_usb": False}, {"gateway_phone_usb": 1},
    {"phone_tools_consent": False}, {"phone_tools_consent": "true"}, {"phone_tools_consent": 1},
    {"phone_tools": 1}, {"phone_tools": "on"}, {"phone_tools": False}, {"omni_backend": "unknown"},
    {"brain_model": "wrong"}, {"brain_model": None},
    {"gateway_transcription_enabled": False}, {"gateway_transcription_enabled": 1},
])
def test_reject_unusable_or_non_boolean_permissions(change):
    """不同源的转写条件、非法大脑和形似布尔的参数不能静默降级。"""
    cfg = Config(gateway_phone_usb=True, phone_tools=True, phone_tools_consent=True)
    cfg.validate_phone_tools()
    with pytest.raises(ValueError):
        replace(cfg, **change).validate_phone_tools()


@pytest.mark.parametrize("service", ["gateway", "bailian"])
@pytest.mark.parametrize("model", BRAIN_LABELS)
def test_native_tool_activation_bound_to_approved_brain(host, credentials, monkeypatch, service, model):
    """走实际 Swift 请求、宿主授权及型号校验，模拟第二次启动和过期 UI。"""
    instance, events = host
    instance.backend.state = "external"
    starts = []
    monkeypatch.setattr(instance, "start", lambda: starts.append(instance.config))
    monkeypatch.setattr(instance, "background", lambda _: None)
    cloud = service == "bailian"
    if model in CLOUD_MODELS:
        with pytest.raises(ValueError):
            instance.command({"cmd": "brain", "model": model, "toolsConsent": True})
    instance.command({"cmd": "brain", "model": model, "consent": model in CLOUD_MODELS})
    changes = dict(omni_backend=service, gateway_phone_usb=True, gateway_transcription_enabled=not cloud,
                   phone_web_search=True, phone_tools=True, phone_tools_consent=True, brain_model="ignored")
    launch = dict(cmd="start", config=changes, consent=cloud, webConsent=True, toolsBrain=model)
    for bad in (None, 1, "true", False):
        with pytest.raises(ValueError, match="单独"):
            instance.command(dict(launch, toolsConsent=bad))
    with pytest.raises(ValueError, match="大脑已变化"):
        instance.command(dict(launch, toolsConsent=True, toolsBrain="stale"))
    with pytest.raises(ValueError, match="网页搜索"):
        instance.command(dict(launch, toolsConsent=True, webConsent=False))
    if cloud:
        with pytest.raises(ValueError, match="音画传输"):
            instance.command(dict(launch, toolsConsent=True, consent=False))
    assert not starts
    instance.command(dict(launch, toolsConsent=True))
    instance.start_thread.join(timeout=2)
    assert len(starts) == 1
    cfg = starts[0]
    assert cfg.phone_tools is cfg.phone_tools_consent is cfg.web_search_consent is True
    assert cfg.brain_model == model and cfg.bailian_consent == cloud
    assert bool(credentials) == (cloud or model in CLOUD_MODELS)
    instance.phase = "idle"
    with pytest.raises(ValueError, match="单独"):
        instance.command(launch)
    assert len(starts) == 1
    instance.command({"cmd": "hello"})
    kind, setup = events[-1]
    assert kind == "setup"
    assert not setup["config"]["phone_tools"] and not setup["config"]["phone_tools_consent"]
    assert setup["phoneToolsNotices"][service][model] == phone_tools_notice(model, service)


@pytest.mark.parametrize("cloud,mode", [
    (False, "reverse"), (False, "web"), (True, "reverse"), (True, "web"), (True, "image"),
])
def test_native_brand_scope_requires_this_launch_and_route(host, credentials, monkeypatch, cloud, mode):
    """品牌勾选不接受历史配置、错误渠道和伪布尔值。退出再启动只保留新确认的型号权限。"""
    instance, events = host
    instance.backend.state = "external"
    starts = []
    monkeypatch.setattr(instance, "start", lambda: starts.append(instance.config))
    monkeypatch.setattr(instance, "background", lambda _: None)
    changes = dict(gateway_phone_usb=True, gateway_transcription_enabled=not cloud,
                   omni_backend="bailian" if cloud else "gateway", brand_search_consent=True)
    changes[f"phone_{mode}_search"] = True
    packet = dict(cmd="start", config=changes, consent=cloud, brandConsent=True, brandMode=mode)
    packet[f"{mode}Consent"] = True
    for bad in ({"brandMode": ""}, {"brandMode": None}, {"brandMode": "web" if mode != "web" else "image"},
                {"brandConsent": "true"}, {"brandConsent": 1}, {"brandConsent": None}, {f"{mode}Consent": False}):
        with pytest.raises(ValueError, match="品牌"):
            instance.command(dict(packet, **bad))
    assert not starts
    instance.command(packet)
    instance.start_thread.join(timeout=2)
    assert len(starts) == 1 and starts[0].brand_search_consent and getattr(starts[0], f"{mode}_search_consent")
    instance.phase = "idle"
    instance.command({"cmd": "hello"})
    assert not events[-1][1]["config"]["brand_search_consent"]
    del packet["brandConsent"], packet["brandMode"]
    instance.command(packet)
    instance.start_thread.join(timeout=2)
    assert len(starts) == 2 and not starts[-1].brand_search_consent and getattr(starts[-1], f"{mode}_search_consent")


def test_brand_scope_requires_exact_search_and_device_permissions(monkeypatch):
    """环境变量、互斥选择和已有任务授权不能替代本次品牌确认。"""
    monkeypatch.setenv("JAC_BRAND_SEARCH_CONSENT", "1")
    assert not Config.load().brand_search_consent
    cfg = Config(gateway_phone_usb=True, gateway_consent_devices=True, phone_web_search=True,
                 web_search_consent=True, brand_search_consent=True)
    cfg.validate_phone_search()
    for change in [dict(brand_search_consent=1), dict(brand_search_consent="true"), dict(brand_search_consent=None),
                   dict(phone_web_search=False, web_search_consent=False), dict(gateway_consent_devices=False),
                   dict(omni_video_enabled=False), dict(omni_video_enabled=1),
                   dict(web_search_consent=False), dict(gateway_phone_usb=False), dict(gateway_transcription_enabled=False),
                   dict(image_search_consent=True), dict(phone_reverse_search=True, reverse_search_consent=True)]:
        with pytest.raises(ValueError):
            replace(cfg, **change).validate_phone_search()


def test_native_hidden_controls_never_create_a_task_channel():
    """退出手机或改为本地且不转写时，隐藏设置不能继续激活。"""
    cfg = Config(gateway_phone_usb=True, phone_tools=True, phone_tools_consent=True)
    for change in (dict(gateway_phone_usb=False), dict(gateway_transcription_enabled=False)):
        with pytest.raises(ValueError):
            settings_for_start(cfg, change, MODEL, False, tools_consent=True, tools_brain=MODEL)
        off = settings_for_start(cfg, dict(change, phone_tools=False), MODEL, False)
        assert not off.phone_tools and not off.phone_tools_consent


@pytest.mark.parametrize("service", ["gateway", "bailian"])
@pytest.mark.parametrize("model", BRAIN_LABELS)
def test_qt_separate_per_launch_consent(window, credentials, monkeypatch, service, model):
    """不查型号也可下达任务。两路分别说明传输、计费以及私有结果的播放边界。"""
    cloud = service == "bailian"
    assert not window.phone_tools_chk.isChecked()
    window.source_combo.setCurrentIndex(window.source_combo.findData(True))
    window.transcription_chk.setChecked(not cloud)
    window.voice_switch.setValue(int(cloud))
    window.search_combo.setCurrentIndex(window.search_combo.findData("off"))
    window.phone_tools_chk.setChecked(True)
    monkeypatch.setattr(window, "_confirm_brain", lambda _: True)
    window.brain_switch.setValue(list(BRAIN_LABELS).index(model))
    assert BRAIN_LABELS[model] in window.phone_tools_hint.text()
    assert window._collect_config().phone_tools and not window._collect_config().phone_tools_consent
    calls, reviews = [], []
    decisions = iter([gui.QMessageBox.No, gui.QMessageBox.Yes, gui.QMessageBox.No])

    def review(parent, title, body, buttons, default):
        """仅记录确认框，回到测试后核对，避免启动错误处理吞掉授权断言。"""
        reviews.append((title, body, default))
        calls.append("tools")
        return next(decisions)

    monkeypatch.setattr(window, "_confirm_cloud", lambda _: calls.append("voice") or True)
    monkeypatch.setattr(gui.QMessageBox, "question", review)
    window._toggle_run()
    assert not window.runtime.starts and "已取消启动" in window.notice.text()
    window._toggle_run()
    wait_gui(lambda: window.start_btn.text() == "停止语音")
    assert window.config.phone_tools_consent and not window.phone_tools_chk.isEnabled()
    assert not any((window.config.phone_web_search, window.config.phone_image_search, window.config.phone_reverse_search))
    window._update_status()
    assert ("本地任务" if model in LOCAL_MODELS else "云端任务") in window.privacy_label.text()
    window._safe_stop_runtime()
    wait_gui(lambda: not window._stopping)
    assert not window._collect_config().phone_tools_consent
    window._toggle_run()
    assert window.runtime.starts == 1 and calls == (["voice", "tools"] if cloud else ["tools"]) * 3
    assert bool(credentials) == (cloud or model in CLOUD_MODELS)
    assert len(reviews) == 3
    for title, body, default in reviews:
        assert default == gui.QMessageBox.No and "手机语音" in title
        assert body == phone_tools_notice(model, service)["body"]
        assert all(part in body for part in (model, "联网", "Mac 任务中心"))
        assert ("任务转写" in body and "多次调用" in body) == (model in CLOUD_MODELS)
        assert ("受限工具" in body and "单独授权" in body) == (model in LOCAL_MODELS)
        assert "价格、规格等时可自动联网" in body and "公开搜索可使用你问的检索词" in body
        assert "受限的物名、材质、品牌或已核对的型号" in body and "语音和搜图按各自的授权传输" in body
        assert ("时间、电量、CPU、内存、数据盘容量、开机时间和时长" in body and "只播报状态" in body) == cloud
        assert ("计费" in body) == (cloud or model in CLOUD_MODELS)


def test_qt_scope_follows_mobile_settings(window, monkeypatch):
    """手机资料仅预留给启用的本地大脑，切换云模型时原有范围清空。"""
    window.source_combo.setCurrentIndex(window.source_combo.findData(True))
    window.phone_tools_chk.setChecked(True)
    window.transcription_chk.setChecked(False)
    assert window.search_panel.isHidden() and not window._collect_config().phone_tools
    buttons = []

    def verify(dialog):
        """模拟只提供本次资料，检查禁用态不会意外提交。"""
        box = dialog.findChild(gui.QDialogButtonBox)
        ok = box.button(gui.QDialogButtonBox.Ok)
        buttons.append(ok.isEnabled())
        dialog.pasted.setPlainText("测试资料")
        if not ok.isEnabled():
            dialog.task.setPlainText("   ")
            assert not ok.isEnabled()
            dialog.task.setPlainText("生成提纲")
            assert ok.isEnabled()
            return gui.QDialog.Rejected
        return gui.QDialog.Accepted

    monkeypatch.setattr(gui.AssistantDialog, "exec", verify)
    monkeypatch.setattr(gui.BailianConfig, "load", lambda: SimpleNamespace(validate=lambda: None))
    monkeypatch.setattr(window, "_confirm_brain", lambda _: True)
    window._assistant_dialog()
    window.transcription_chk.setChecked(True)
    window._assistant_dialog()
    assert window.runtime.task_inputs["text"] == "测试资料"
    window.brain_switch.setValue(1)
    assert not window.runtime.task_inputs
    window._assistant_dialog()
    assert buttons == [False, True, False]
    window.source_combo.setCurrentIndex(window.source_combo.findData(False))
    assert window.search_panel.isHidden() and not window._collect_config().phone_tools


@pytest.mark.parametrize("cloud", [False, True])
def test_combined_qt_consent_cannot_reuse_search_or_tool_consent(window, credentials, monkeypatch, cloud):
    """交错接受和拒绝检索与任务授权，任何一步取消都不能提前启动或沿用上次同意。"""
    window.source_combo.setCurrentIndex(window.source_combo.findData(True))
    window.voice_switch.setValue(int(cloud))
    window.search_combo.setCurrentIndex(window.search_combo.findData("web"))
    window.phone_tools_chk.setChecked(True)
    monkeypatch.setattr(window, "_confirm_cloud", lambda _: True)
    prompts = []
    approvals = iter([True, False, False, True, True, True, False])

    def confirm(parent, title, body, buttons, default):
        """使用真实提示标题核对每轮的授权顺序。"""
        assert default == gui.QMessageBox.No
        assert "手机语音" in title
        prompts.append("tools")
        return gui.QMessageBox.Yes if next(approvals) else gui.QMessageBox.No

    def search(box):
        """在检索弹窗勾选附加核对。后续取消任务时也不能保留这个选择。"""
        prompts.append("search")
        assert "免费网页搜索" in box.text() and not box.checkBox().isChecked()
        box.checkBox().click()
        label = "允许本次检索" if next(approvals) else "取消"
        next(button for button in box.buttons() if button.text() == label).click()

    monkeypatch.setattr(gui.QMessageBox, "exec", search)
    monkeypatch.setattr(gui.QMessageBox, "question", confirm)
    window._toggle_run()
    window._toggle_run()
    assert not window.runtime.starts and prompts == ["search", "tools", "search"]
    window._toggle_run()
    wait_gui(lambda: window.start_btn.text() == "停止语音")
    assert window.config.phone_tools_consent and window.config.web_search_consent and window.config.brand_search_consent
    window._safe_stop_runtime()
    wait_gui(lambda: not window._stopping)
    window._toggle_run()
    assert window.runtime.starts == 1 and prompts[-4:] == ["search", "tools"] * 2


@pytest.mark.parametrize("cloud,mode", [
    (False, "reverse"), (False, "web"), (True, "reverse"), (True, "web"), (True, "image"),
])
def test_qt_brand_scope_can_be_omitted_on_restart(window, credentials, monkeypatch, cloud, mode):
    """完整走两次启动，首轮勾选、次轮不勾选，均保留同一种型号检索。"""
    window.source_combo.setCurrentIndex(window.source_combo.findData(True))
    window.voice_switch.setValue(int(cloud))
    window.search_combo.setCurrentIndex(window.search_combo.findData(mode))
    monkeypatch.setattr(window, "_confirm_cloud", lambda _: True)
    choices = iter((True, False))

    def confirm(box):
        """每次创建独立的未选中复选框，确认按钮保持相同语义。"""
        assert not box.checkBox().isChecked()
        if next(choices):
            box.checkBox().click()
        next(button for button in box.buttons() if button.text() == "允许本次检索").click()

    monkeypatch.setattr(gui.QMessageBox, "exec", confirm)
    for checked in (True, False):
        window._toggle_run()
        wait_gui(lambda: window.start_btn.text() == "停止语音")
        assert getattr(window.config, f"{mode}_search_consent") and window.config.brand_search_consent is checked
        window._safe_stop_runtime()
        wait_gui(lambda: not window._stopping)
        assert not window._collect_config().brand_search_consent


def test_qt_without_brand_notice_only_permits_model(window, monkeypatch):
    """旧说明没有品牌授权文案时，只允许用户确认原先的型号检索。"""
    window.source_combo.setCurrentIndex(window.source_combo.findData(True))
    window.search_notices["reverse"].pop("brand")

    def confirm(box):
        """确认当前方式，禁止出现没有说明文字的额外授权。"""
        assert box.checkBox() is None
        next(button for button in box.buttons() if button.text() == "允许本次检索").click()

    monkeypatch.setattr(gui.QMessageBox, "exec", confirm)
    cfg = window._collect_config()
    assert window._confirm_search(cfg, "reverse")
    assert cfg.reverse_search_consent and not cfg.brand_search_consent


def test_native_switch_rejects_late_file_staging(host, credentials):
    """更换任务大脑时清空上次资料，同时拦截排队串行命令中迟到的本地授权。"""
    from PySide6.QtCore import QCoreApplication
    instance, events = host
    instance.runtime.set_task_inputs({"text": "只供本地核对"})
    instance.command(dict(cmd="brain", model=CLOUD_MODELS[0], consent=True))
    assert not instance.runtime.task_inputs
    instance.background(dict(cmd="submit", text="", inputs={"text": "迟到的资料"}, model=MODEL))
    QCoreApplication.processEvents()
    assert not instance.runtime.task_inputs and events[-1][0] == "error"


@pytest.mark.parametrize("cloud,mode,scope", [
    (False, "off", "未开启联网查款"), (False, "reverse", "百度"), (False, "web", "仅向必应"),
    (True, "off", "未开启联网查款"), (True, "reverse", "百度"), (True, "image", "另行计费"),
])
def test_qt_mobile_view_tests_require_menu_and_current_frame(window, credentials, monkeypatch, cloud, mode, scope):
    """两路都用新画面。测试无权改动语音、检索、工具的同意，断流或重连不能重用旧图。"""
    window.resize(1100, 700)
    window.show()
    window.source_combo.setCurrentIndex(window.source_combo.findData(True))
    window.voice_switch.setValue(int(cloud))
    window.search_combo.setCurrentIndex(window.search_combo.findData(mode))
    monkeypatch.setattr(window, "_confirm_cloud", lambda _: True)
    def permit_search(box):
        """本次仅确认型号检索，即使启动测试也不得授予额外范围。"""
        assert mode != "off" and not box.checkBox().isChecked()
        next(button for button in box.buttons() if button.text() == "允许本次检索").click()

    monkeypatch.setattr(gui.QMessageBox, "exec", permit_search)
    requests = []
    monkeypatch.setattr(window.runtime, "test_phone_view", lambda key: requests.append(key) or key == "scene", raising=False)
    window._toggle_run()
    wait_gui(lambda: window._fresh_preview() and window.start_btn.text() == "停止语音")
    window._update_status()
    assert window.test_panel.isHidden() and not any(btn.isVisible() for btn in window.view_tests.values())
    assert "USB 后摄" in window.camera_hint.text() and "64 × 48" in window.camera_hint.text()
    before = replace(window.config)
    assert not before.brand_search_consent
    window._test_view("scene")
    assert not requests
    window.tests_btn.click()
    assert all(btn.isVisible() and btn.isEnabled() for btn in window.view_tests.values())
    assert scope in window.test_hint.text() and ("按用量计费" in window.test_hint.text()) == cloud
    assert ("手动测试可能另发一张图给百炼" in window.privacy_label.text()) == cloud
    assert ("开口帧" in window.privacy_label.text()) == cloud
    assert ("手动测试可能另发一张图给百炼并计费" in window.search_hint.text()) == cloud
    window.view_tests["scene"].click()
    assert "已提交" in window.notice.text()
    window.view_tests["model"].click()
    assert "尚未提交" in window.notice.text()
    assert requests == ["scene", "model"] and window.config == before
    client = window.runtime.omni_client
    frame = client.get_latest_frame
    monkeypatch.setattr(client, "get_latest_frame", lambda: None)
    window._pull_frame()
    window._update_status()
    assert window.video_label.pixmap().isNull() and "等待手机" in window.video_label.text()
    window._test_view("scene")
    assert requests == ["scene", "model"]
    monkeypatch.setattr(client, "get_latest_frame", frame)
    window._pull_frame()
    window._update_status()
    assert all(btn.isEnabled() for btn in window.view_tests.values())
    window.runtime.state = "reconnecting"
    window._pull_frame()
    window._update_status()
    assert window.video_label.pixmap().isNull() and not window.view_tests["model"].isEnabled()
    window._home()
    assert window.test_panel.isHidden()


def test_local_view_tests_explain_missing_transcription(window):
    """本机缺少视觉管线时说明具体开关，预览仍可见，不伪装成等待网络。"""
    window.show()
    window.source_combo.setCurrentIndex(window.source_combo.findData(True))
    window.transcription_chk.setChecked(False)
    window._toggle_run()
    wait_gui(lambda: window._fresh_preview())
    window.tests_btn.click()
    window._update_status()
    assert not window.view_tests["model"].isEnabled() and "本地转写与视觉问答" in window.test_hint.text()
    assert not window.video_label.pixmap().isNull()


@pytest.mark.parametrize("cloud", [False, True])
def test_native_view_commands_ignore_injected_media_and_permissions(host, credentials, cloud):
    """匿名管道只接受两种测试类型，切页或过期后拒绝，伪造联网选项不会进入运行时。"""
    instance, events = host
    service = "bailian" if cloud else "gateway"
    cfg = settings_for_start(instance.config, dict(gateway_phone_usb=True, omni_backend=service), MODEL, cloud)
    instance.config, instance.phase = cfg, "live"
    requests = []
    client = SimpleNamespace(stats=lambda: {}, get_latest_mic_level=lambda: 0., playing_now=lambda: False,
                             phone_usb=True, test_phone_view=lambda key: requests.append(key) or key == "model")
    runtime = instance.runtime
    runtime.running, runtime.state, runtime.omni_client = True, "ready", client
    packet = dict(cmd="testPhoneView", kind="model", reverseConsent=True, imageConsent=True, data="fake-image")
    try:
        instance.command(packet)
        assert not requests
        instance.frame_started = time.monotonic()
        instance.dispatch("_frame", (client, "fixture-frame"))
        instance.encoding = True
        instance.update()
        assert instance.last_state["testReady"] and "未开启联网" in instance.last_state["testHint"]
        instance.command(dict(packet, kind="scene"))
        assert "尚未提交" in events[-1][1]
        instance.command(packet)
        assert requests == ["scene", "model"] and "已提交" in events[-1][1]
        assert not cfg.reverse_search_consent and not cfg.image_search_consent and not cfg.phone_tools_consent
        for bad in ("photo", "url", None, []):
            instance.command(dict(packet, kind=bad))
        instance.config = replace(cfg, phone_reverse_search=True)
        instance.command(packet)
        instance.config = cfg
        instance.preview_at = time.monotonic() - 1.6
        instance.update()
        assert not instance.last_state["testReady"] and ("frame", "") in events
        instance.command(packet)
        instance.frame_started = time.monotonic()
        instance.command({"cmd":"page", "page":"tasks"})
        instance.command({"cmd":"page", "page":"home"})
        instance.dispatch("_frame", (client, "late"))
        instance.command(packet)
        assert ("frame", "late") not in events and requests == ["scene", "model"]
    finally:
        runtime.omni_client, runtime.running = None, False


def test_host_encodes_synthetic_frame_and_clears_on_reconnect(host):
    """通过真实编码线程和主线程管道回执检查完整帧比例及重连清屏，模拟源不访问 USB。"""
    import base64
    import cv2
    import numpy as np
    instance, events = host
    instance.config = replace(instance.config, gateway_phone_usb=True, gateway_consent_devices=True)
    runtime = instance.runtime
    runtime.running, runtime.state, instance.phase = True, "ready", "live"
    client = SimpleNamespace(stats=lambda: {}, get_latest_mic_level=lambda: 0., playing_now=lambda: False,
                             phone_usb=True, get_latest_frame=lambda: np.full((480, 640, 3), 93, dtype=np.uint8))
    runtime.omni_client = client
    try:
        instance.update()
        wait_gui(lambda: any(kind == "frame" for kind, _ in events))
        jpeg = next(payload for kind, payload in events if kind == "frame")
        frame = cv2.imdecode(np.frombuffer(base64.b64decode(jpeg), np.uint8), cv2.IMREAD_COLOR)
        assert frame.shape == (480, 640, 3) and instance.fresh_preview()
        client.get_latest_frame = lambda: None
        instance.update()
        wait_gui(lambda: ("frame", "") in events)
        assert not instance.fresh_preview()
        instance.frame_started = time.monotonic()
        instance.dispatch("_frame", (client, jpeg))
        assert instance.fresh_preview()
        runtime.state = "reconnecting"
        instance.update()
        assert ("frame", "") in events and not instance.fresh_preview()
    finally:
        runtime.omni_client, runtime.running = None, False


def task_snapshot():
    """生成独立轻量记录，模拟已交付、待补充、排队和执行中四种状态。"""
    records = [
        dict(task_id="complete", status="completed", request="完成的任务", answer="<b>已核对</b>", report="sample.md"),
        dict(task_id="queued", status="queued", request="排队中的任务"),
        dict(task_id="need", status="needs_input", request="待补充的任务", answer="请补充文件。"),
        dict(task_id="run", status="running", request="先核对资料", message="核对中", stage=2, plan=["读取", "核对"],
             budget=dict(used_calls=4, calls=20, used_seconds=12))]
    status = dict(active=1, queued=1, needs_input=1, paused=0, request=records[-1]["request"])
    controls = []
    manager = SimpleNamespace(ready=SimpleNamespace(is_set=lambda: True), error=None, thread=None,
                              list=lambda *, blocking: deepcopy(records) if not blocking else None,
                              overview=lambda: status, stop_computer_actions=lambda: None,
                              control=lambda task, action: controls.append((task, action)))
    return manager, status, controls


def test_task_center_selection_and_background_speech(window):
    """当前任务置顶，暂停和取消针对稳定编号，后台结果不会把正在输出的对话截成两段。"""
    manager, status, controls = task_snapshot()
    window.runtime.tasks = manager
    window.runtime.task_overview = lambda: status
    window.show()
    window._update_status()
    assert "3" in window.task_center_btn.text() and "先核对资料" in window.task_summary.text()
    window._append_reply("当前")
    window._append_task("completed", dict(managed=True, task_id="complete", answer="测试结果"))
    window._append_reply("对话")
    assert "当前对话" in window.console.toPlainText() and "测试结果" not in window.console.toPlainText()
    window.task_center_btn.click()
    dialog = window._task_window
    assert dialog.isVisible() and not dialog.isModal()
    assert dialog.selected() == "run" and "4/20" in dialog.metrics.text()
    assert "核对中" in dialog.detail.toPlainText()
    dialog.actions["pause"].click()
    wait_gui(lambda: not dialog.pending)
    dialog.items.setCurrentItem(dialog.items.topLevelItem(1))
    dialog.confirm_cancel = lambda record: record["task_id"] == "queued"
    dialog.actions["cancel"].click()
    wait_gui(lambda: not dialog.pending)
    assert controls == [("run", "pause"), ("queued", "cancel")]
    dialog.items.setCurrentItem(dialog.items.topLevelItem(3))
    assert dialog.selected() == "complete" and "<b>已核对</b>" in dialog.detail.toPlainText()
    assert dialog.actions["report"].isVisible() and not dialog.actions["pause"].isVisible()
    dialog.close()
    assert window._task_window is None


def test_parallel_task_summary_and_target(window):
    """长任务与短查询并行时汇总真实数量，查询完成后仍操作原先选中的任务。"""
    manager, status, controls = task_snapshot()
    records = manager.list(blocking=False)
    records.append(dict(task_id="weather", status="running", request="查一下明天的天气"))
    manager.list = lambda *, blocking: deepcopy(records)
    status.update(active=2, status="pausing")
    window.runtime.tasks = manager
    window.runtime.task_overview = manager.overview
    window.show()
    window._update_status()
    assert "4" in window.task_center_btn.text()
    assert window.task_summary.text().splitlines()[0] == "处理中 2 · 排队 1"
    assert window.task_center_btn.toolTip() == window.task_summary.toolTip() == "共 4 项，处理中 2、排队 1、待补充 1、已暂停 0"
    window._append_task("task_restored", {"id":"run"})
    assert window.task_center_btn.toolTip() == window.task_summary.toolTip() + "\n已恢复 1 项任务记录"
    window.task_center_btn.click()
    dialog = window._task_window
    assert "正在执行 2" in dialog.counts.text() and "全部 5" in dialog.counts.text()
    assert dialog.selected() == "run"
    dialog.items.setCurrentItem(dialog.items.topLevelItem(1))
    assert dialog.selected() == "weather"
    dialog.confirm_cancel = lambda record: record["task_id"] == "weather"
    dialog.actions["cancel"].click()
    wait_gui(lambda: not dialog.pending)
    assert controls == [("weather", "cancel")]
    records[-1].update(status="completed", answer="示例天气")
    status.update(active=1, status="running")
    dialog.refresh()
    window._update_status()
    assert dialog.selected() == "weather" and "示例天气" in dialog.detail.toPlainText()
    assert not dialog.actions["cancel"].isVisible() and "正在执行 1" in dialog.counts.text()
    assert "3" in window.task_center_btn.text() and "处理中 2" not in window.task_summary.text()
    status.update(active=0, queued=0, needs_input=1, paused=2)
    window._show_overview()
    assert "待补充 1、已暂停 2" in window.task_center_btn.toolTip()
    assert window.task_center_btn.accessibleDescription() == window.task_summary.toolTip()
    dialog.close()


def test_task_center_async_confirmation_rechecks_target(window, monkeypatch):
    """批准前任务内容突变时拒绝旧确认；写盘和锁争用期间不阻塞 Qt，也不丢原快照。"""
    manager, status, controls = task_snapshot()
    window.runtime.tasks = manager
    window.runtime.task_overview = manager.overview
    records = manager.list(blocking=False)
    records[-1]["action_request"] = {"digest": "shown", "detail": "已显示内容"}
    manager.list = lambda *, blocking: deepcopy(records)
    manager.lock = threading.RLock()
    manager.records = {"run": {"action_request": {"digest": "changed"}}}
    manager.approve_action = controls.append
    window._task_center()
    dialog = window._task_window
    assert dialog.selected() == "run"
    monkeypatch.setattr(dialog, "confirm_action", lambda item: item["digest"] == "shown")
    manager.list = lambda *, blocking: None
    with manager.lock:
        dialog.actions["approve"].click()
        dialog.refresh()
        assert dialog.pending and dialog.selected() == "run" and not dialog.actions["pause"].isEnabled()
    wait_gui(lambda: not dialog.pending)
    assert not controls and "操作已变化" in dialog.message.text()
    status.update(active=0, queued=0, paused=1, needs_input=0)
    window._update_status()
    assert "已暂停" in window.task_summary.text()
    dialog.close()


def test_native_task_summary_only_until_page_opened(host):
    """首页只取轻量状态，完整结果仅在用户进入后台任务页时发送。"""
    from PySide6.QtCore import QCoreApplication
    instance, events = host
    manager, status, _ = task_snapshot()
    instance.runtime.tasks = manager
    try:
        instance.tick = 4
        instance.update()
        assert events[-1] == ("taskOverview", status)
        instance.task_event("completed", dict(task_id="complete", managed=True, answer="未展示的结果"))
        QCoreApplication.processEvents()
        assert events[-1][0] == "notice" and "未展示的结果" not in str(events)
        instance.command({"cmd":"page", "page":"tasks"})
        instance.tick = 9
        instance.update()
        kind, records = events[-1]
        assert kind == "tasks" and [r["task_id"] for r in records] == ["run", "queued", "need", "complete"]
        assert records[-1]["answer"] == "<b>已核对</b>"
    finally:
        instance.runtime.tasks = None


def test_elapsed_seconds_never_enters_report_lock():
    """工作台只读已上行音频的时长，完整统计正在写入时仍能刷新。"""
    from src.omni.voice_client import VoiceClient
    from unittest.mock import Mock

    client = VoiceClient()
    client._lock = Mock()
    assert client.elapsed_seconds() == 0
    client._stats["chunks_sent"] = 93
    assert client.elapsed_seconds() == 93
    client._stats["audio_blocks_sent"] = 229
    assert client.elapsed_seconds() == 22
    assert not client._lock.mock_calls


def test_qt_hidden_preview_recovers_after_reconnect(window):
    """隐藏时停止取景，恢复时正在重连也能等到下一帧，过期图片和全量统计均不使用。"""
    from PySide6.QtTest import QTest

    window.show()
    window.source_combo.setCurrentIndex(window.source_combo.findData(True))
    window.runtime.state = "ready"
    window.runtime.start()
    client = window.runtime.omni_client
    client.stats = lambda: pytest.fail("不应读取完整统计")
    client.elapsed_seconds = lambda: 75
    wait_gui(window._fresh_preview)
    window._update_status()
    assert window.session_hint.text() == "01:15"
    window.hide()
    before = client.frame_reads
    assert not window.frame_timer.isActive() and not window._fresh_preview()
    QTest.qWait(300)
    assert client.frame_reads == before and window.runtime.running
    window.runtime.state = "reconnecting"
    window.show()
    window._update_status()
    assert not window._fresh_preview() and "重连" in window.test_hint.text()
    window.runtime.state = "ready"
    wait_gui(window._fresh_preview)
    assert client.frame_reads > before


def test_qt_can_stop_while_waiting_for_voice_start(window, monkeypatch):
    """模拟握手尚未返回，允许独立停止而不访问真实设备或重叠启动。"""
    started, release = threading.Event(), threading.Event()
    calls = []
    original_stop = window.runtime.stop

    def delayed_start(_):
        """模拟等待连接，仅在停止指令抵达后返回。"""
        calls.append("start")
        started.set()
        release.wait(4)

    def stop():
        """释放等待，保留停止与清理回调语义。"""
        release.set()
        original_stop()

    monkeypatch.setattr(window.runtime, "start", delayed_start)
    monkeypatch.setattr(window.runtime, "stop", stop)
    window.video_enabled_chk.setChecked(False)
    try:
        window.start_btn.click()
        wait_gui(started.is_set)
        assert window.start_btn.isEnabled() and "停止" in window.start_btn.text()
        window.start_btn.click()
        wait_gui(lambda: release.is_set() and not window._stopping)
        assert calls == ["start"] and window.start_btn.text() == "启动语音"
        assert "启动未完成" not in window.console.toPlainText()
    finally:
        release.set()


def test_qt_controls_and_panels_remain_live_during_task_save(window):
    """模拟任务落盘、记忆启动同时长时间占锁，紧急暂停、停止语音和面板切换均可响应。"""
    manager, _, _ = task_snapshot()
    lock, pause, stop_actions, memory = (threading.Event() for _ in range(4))
    workers = []

    def wait_for_release(event):
        """只在后台线程等待，若误在主线程执行则记录失败并立即返回。"""
        workers.append(threading.current_thread())
        event.set()
        if threading.current_thread() is not threading.main_thread():
            lock.wait(5)

    def load_memory():
        """使用内存快照模拟需要等待任务恢复锁的记忆服务。"""
        wait_for_release(memory)
        return SimpleNamespace(view=lambda: {})

    manager.control = lambda *_: wait_for_release(pause)
    manager.stop_computer_actions = lambda: wait_for_release(stop_actions)
    window.runtime.tasks = manager
    window.runtime.task_overview = manager.overview
    window.runtime.start_memory = load_memory
    window.show()
    window.runtime.start()
    wait_gui(window._fresh_preview)
    window.task_center_btn.click()
    dialog = window._task_window
    try:
        dialog.actions["pause"].click()
        wait_gui(pause.is_set)
        dialog.emergency.click()
        wait_gui(stop_actions.is_set)
        window.memory_btn.click()
        wait_gui(memory.is_set)
        assert threading.main_thread() not in workers
        assert dialog.pending and not dialog.emergency.isEnabled()
        dialog.hide()
        assert not dialog.timer.isActive()
        window.task_center_btn.click()
        assert dialog.isVisible() and dialog.timer.isActive()
        window.start_btn.click()
        wait_gui(lambda: not window._stopping and not window.runtime.running)
        assert dialog.pending and not lock.is_set()
    finally:
        lock.set()
    wait_gui(lambda: not dialog.pending and dialog.emergency.isEnabled() and window._memory_window is not None)
    remembered = window._memory_window
    assert remembered.isVisible() and not remembered.isModal()
    remembered.hide()
    assert not remembered.timer.isActive()
    remembered.close()
    dialog.close()


def test_native_hidden_avoids_snapshots_and_controls_do_not_queue_behind_memory(host):
    """模拟耗时资料命令堵住常规队列，验证控制队列、实时停止和非首页数据开销。"""
    instance, events = host
    manager, _, controls = task_snapshot()
    started, release = threading.Event(), threading.Event()
    reads = []

    def block_worker():
        """人为占住常规命令队列，直到测试断言完成。"""
        started.set()
        release.wait(6)

    instance.worker.submit(block_worker)
    wait_gui(started.is_set)
    runtime = instance.runtime
    runtime.tasks = manager
    runtime.running, runtime.state, instance.phase = True, "ready", "live"
    manager.list = lambda **_: reads.append("list")
    manager.overview = lambda: reads.append("overview")
    runtime.omni_client = SimpleNamespace(
        stats=lambda: reads.append("stats"), get_latest_mic_level=lambda: reads.append("meter"),
        playing_now=lambda: reads.append("play"), get_latest_frame=lambda: reads.append("frame"),
        elapsed_seconds=lambda: reads.append("time"), stop=lambda: None)
    try:
        instance.command({"cmd":"page", "page":"hidden"})
        for _ in range(12):
            instance.update()
        assert not reads and not instance.encoding
        assert [kind for kind, _ in events] == ["state"]
        instance.command({"cmd":"page", "page":"settings"})
        for _ in range(6):
            instance.update()
        assert reads and set(reads) == {"overview"}
        instance.command(dict(cmd="control", id="run", action="pause"))
        wait_gui(lambda: controls == [("run", "pause")])
        instance.command({"cmd":"stop"})
        wait_gui(lambda: instance.phase == "idle")
        assert not release.is_set() and not runtime.running
        assert ("notice", "已处理任务操作") in events and not any(kind == "saved" for kind, _ in events)
    finally:
        release.set()
        runtime.running, runtime.omni_client, runtime.tasks = False, None, None
