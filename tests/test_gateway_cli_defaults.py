"""统一语音入口的偏好与单次授权回归。全部使用合成环境，不启动硬件、窗口或服务。"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import main
from src.omni import desktop_runtime, gateway_cli as cli
from src.utils.config import Config


def forbidden(*args, **kwargs):
    """硬件、凭据、窗口或意外客户端调用都应在测试内立即失败。"""
    pytest.fail("意外访问真实服务、客户端、窗口或设备")


@pytest.fixture(autouse=True)
def preferences(monkeypatch):
    """给定和程序默认值不同的桌面偏好，旧授权不得成为本次许可。"""
    values = dict(
        OMNI_BACKEND="gateway", OMNI_REF_AUDIO="voices/测试模板.wav",
        OMNI_FPS="8", OMNI_MIC_GAIN="2.5", OMNI_VIDEO_ENABLED="off",
        JAC_INPUT_DEVICE="6", JAC_OUTPUT_DEVICE="4", JAC_CAMERA="2",
        JAC_GATEWAY_URL="ws://127.0.0.1:8077", JAC_GATEWAY_SESSION_SECONDS="60",
        JAC_GATEWAY_RETRY_LIMIT="2", JAC_WHISPER_MODEL_DIR="models/local",
        JAC_TRANSCRIPTION_ENABLED="0", JAC_BRAIN_URL="http://127.0.0.1:12777",
        JAC_CONSENT_DEVICES="1", JAC_CONSENT_CLOUD="1", JAC_PHONE_TOOLS_CONSENT="1",
    )
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(cli, "request_camera_permission", forbidden)
    monkeypatch.setattr(cli, "GatewayClient", forbidden)
    monkeypatch.setattr(cli, "BailianClient", forbidden)
    monkeypatch.setattr(cli.BailianConfig, "load", forbidden)
    monkeypatch.setattr(cli.protocol, "load_audio", forbidden)
    return values


@pytest.mark.parametrize("args", [[], ["--gateway", "--gui"]])
def test_regular_launch_reaches_desktop_client(monkeypatch, tmp_path, args):
    """从无参启动经原生工作台分流、模拟点击启动，到桌面客户端保留同一份设置。"""
    import gui
    from new_computer_download import prepare_macos
    from src.omni import mac_host

    reference = tmp_path / "自定义参考.wav"
    reference.touch()
    monkeypatch.setenv("OMNI_REF_AUDIO", str(reference))
    monkeypatch.delenv("JAC_GUI", raising=False)
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    monkeypatch.setattr(prepare_macos, "supported", lambda: True)
    monkeypatch.setattr(prepare_macos, "build", lambda: "synthetic")
    monkeypatch.setattr(gui, "QApplication", SimpleNamespace(setHighDpiScaleFactorRoundingPolicy=forbidden))
    received = []
    monkeypatch.setattr(mac_host, "run_native", lambda config, path: received.append(config))
    assert main.main(args) == 0
    config, = received
    assert not config.gateway_consent_devices and not config.bailian_consent
    assert not config.phone_tools_consent and not config.brand_search_consent
    assert not config.web_search_consent and not config.reverse_search_consent and not config.image_search_consent
    assert Path(config.omni_ref_audio) == reference
    captured = {}

    def client(**kwargs):
        """截获桌面最终媒体参数，保留启动和正常停止流程。"""
        captured.update(kwargs)
        return SimpleNamespace(start=lambda timeout: True, stop=lambda: None)

    monkeypatch.setattr(desktop_runtime, "GatewayClient", client)
    monkeypatch.setattr(desktop_runtime, "BailianClient", forbidden)
    runtime = desktop_runtime.DesktopRuntime()
    runtime.start(mac_host.settings_for_start(config, {}, config.brain_model, False))
    runtime.stop()
    assert captured["ref_audio_path"] == reference
    assert (captured["input_device"], captured["output_device"], captured["camera"]) == (6, 4, 2)
    assert (captured["mic_gain"], captured["video_fps"], captured["video_enabled"]) == (2.5, 8, False)
    assert (captured["session_seconds"], captured["retry_limit"]) == (60, 2)
    assert captured["url"] == "ws://127.0.0.1:8077" and captured["brain_url"] == "http://127.0.0.1:12777"
    assert not captured["transcription_enabled"] and captured["whisper_model_dir"] == "models/local"


@pytest.mark.parametrize("fresh", [True, False])
def test_qt_entry_defaults_and_cloud_reauthorization(monkeypatch, preferences, fresh):
    """模拟 Qt 分流至窗口构造，验证新机默认值和百炼每次启动仍需重新授权。"""
    import gui
    from new_computer_download import prepare_macos

    if fresh:
        for key in preferences:
            monkeypatch.delenv(key, raising=False)
        args = []
    else:
        monkeypatch.setenv("OMNI_BACKEND", "bailian")
        args = ["--gui", "--phone-usb", "--consent-devices", "--consent-cloud"]
    window = Mock()
    monkeypatch.setattr(prepare_macos, "supported", lambda: False)
    monkeypatch.setattr(gui, "QApplication", Mock())
    monkeypatch.setattr(gui, "MainWindow", window)
    assert main.main(args) == 0
    config, = window.call_args.args
    assert not config.gateway_consent_devices and not config.bailian_consent
    if fresh:
        assert config == Config(omni_ref_audio=str(cli.ROOT / "voices/silverwalf_voice.wav"))
    else:
        assert config.omni_backend == "bailian" and config.gateway_phone_usb and config.omni_video_enabled
        assert config.gateway_input_device is None and config.gateway_output_device == 4
        assert config.omni_mic_gain == 2.5


def test_gui_explicit_overrides_include_zero_and_false(monkeypatch):
    """界面参数优先于环境，零值和关闭开关生效，收到的设备许可仍须本次重新取得。"""
    import gui
    received = []
    monkeypatch.setattr(gui, "run_gui", received.append)
    monkeypatch.setenv("OMNI_BACKEND", "bailian")
    monkeypatch.setenv("JAC_TRANSCRIPTION_ENABLED", "1")
    monkeypatch.setenv("OMNI_VIDEO_ENABLED", "1")
    assert main.main(["--gui", "--backend", "gateway", "--voice", "new.wav", "--input-device", "0",
                      "--output-device", "0", "--camera", "0", "--mic-gain", "1", "--no-video",
                      "--session-seconds", "90", "--retry-limit", "0", "--fps", "5", "--no-transcription",
                      "--url", "ws://localhost:8765", "--brain-url", "http://localhost:8766",
                      "--whisper-model-dir", "alt", "--consent-devices"]) == 0
    config, = received
    assert config == Config(omni_ref_audio=str(Path.cwd() / "new.wav"), gateway_input_device=0, gateway_output_device=0,
                            omni_video_enabled=False, gateway_session_seconds=90, gateway_retry_limit=0,
                            gateway_transcription_enabled=False, gateway_url="ws://localhost:8765",
                            gateway_brain_url="http://localhost:8766", whisper_model_dir="alt")


def terminal(monkeypatch, *args, cloud=False):
    """捕获终端参数，客户端构造时即停止，避免启动会话或写出报告。"""
    class Captured(Exception):
        """终端传参的隔离边界。"""

    def client(**kwargs):
        """用异常携带启动参数，不运行客户端。"""
        raise Captured(kwargs)

    monkeypatch.setattr(cli, "BailianClient" if cloud else "GatewayClient", client)
    if cloud:
        monkeypatch.setattr(cli.BailianConfig, "load", lambda: SimpleNamespace(validate=lambda: None))
    with pytest.raises(Captured) as captured:
        cli.main(list(args))
    return captured.value.args[0]


def test_local_voice_and_device_follow_preparation(monkeypatch, tmp_path):
    """从任意工作目录启动时，环境参考音与预制工具同样相对项目根目录解析。"""
    monkeypatch.chdir(tmp_path)
    initial = terminal(monkeypatch, "--consent-devices")
    assert initial["ref_audio_path"] == cli.ROOT / Config.load().omni_ref_audio
    assert (initial["input_device"], initial["output_device"], initial["mic_gain"]) == (6, 4, 2.5)
    assert not initial["video_enabled"] and not initial["transcription_enabled"]
    assert initial["whisper_model_dir"] == Path("models/local")
    override = terminal(monkeypatch, "--consent-devices", "--phone-usb", "--voice", "custom.wav",
                        "--output-device", "0", "--mic-gain", "0.5", "--transcription")
    assert override["ref_audio_path"] == tmp_path / "custom.wav" and override["input_device"] is None
    assert (override["output_device"], override["mic_gain"]) == (0, .5)
    assert override["phone_usb"] and override["video_enabled"] and override["transcription_enabled"]
    assert not override["consent_web_search"] and not override["consent_reverse_search"]


def test_cloud_retains_output_without_receiving_local_voice(monkeypatch):
    """配置百炼只预选服务，显式同意后沿用耳机和增益，不把本地参考音交给百炼。"""
    monkeypatch.setenv("OMNI_BACKEND", "bailian")
    selected = terminal(monkeypatch, "--phone-usb", "--consent-devices", "--consent-cloud", cloud=True)
    assert selected["input_device"] is None and selected["video_enabled"]
    assert (selected["output_device"], selected["mic_gain"]) == (4, 2.5)
    assert "ref_audio_path" not in selected and "whisper_model_dir" not in selected
    assert not selected["consent_image_search"] and not selected["consent_reverse_search"]
    assert "consent_vision_review" not in selected


def test_dedicated_review_is_explicit_and_independent(monkeypatch):
    """终端重复启动不沿用上次复核或搜索授权，旧环境变量也不能代为同意。"""
    args = ["--phone-usb", "--consent-devices", "--transcription"]
    monkeypatch.setenv("JAC_PHONE_VISION_REVIEW", "1")
    active = terminal(monkeypatch, *args, "--consent-vision-review")
    assert active["consent_vision_review"] is True
    assert not active["consent_web_search"] and not active["consent_reverse_search"]
    assert terminal(monkeypatch, *args)["consent_vision_review"] is False


@pytest.mark.parametrize("args", [
    ["--phone-usb", "--consent-devices"], ["--phone-usb", "--transcription"],
    ["--consent-devices", "--transcription"],
    ["--phone-usb", "--transcription", "--consent-devices", "--gui"],
    ["--phone-usb", "--transcription", "--consent-devices", "--backend", "bailian", "--consent-cloud"],
    ["--phone-usb", "--transcription", "--consent-devices", "--brain-url", "http://example.invalid"],
])
def test_reject_unavailable_review_before_io(monkeypatch, args):
    """授权缺项、跨端和非本机地址均须在凭据和设备初始化前拦截。"""
    monkeypatch.setenv("JAC_TRANSCRIPTION_ENABLED", "1")
    with pytest.raises(SystemExit) as result:
        cli.main([*args, "--consent-vision-review"])
    assert result.value.code == 2


def test_bad_preferences_do_not_mask_explicit_values(monkeypatch):
    """损坏的旧编号、增益和帧率都能用本次参数修复，USB 手机忽略旧桌面输入。"""
    for name in ("JAC_INPUT_DEVICE", "JAC_OUTPUT_DEVICE", "OMNI_MIC_GAIN", "OMNI_FPS"):
        monkeypatch.setenv(name, "invalid")
    selected = terminal(monkeypatch, "--consent-devices", "--phone-usb",
                        "--output-device", "0", "--mic-gain", "1.2", "--fps", "6")
    assert selected["input_device"] is None and selected["output_device"] == 0
    assert selected["mic_gain"] == 1.2 and selected["video_fps"] == 6


@pytest.mark.parametrize("field", ["bailian_consent", "gateway_consent_devices", "web_search_consent",
                                   "phone_tools_consent", "brand_search_consent", "reverse_search_consent",
                                   "image_search_consent", "phone_vision_review"])
def test_permission_is_not_a_preference(field):
    """配置覆盖接口禁止加入授权字段。"""
    with pytest.raises(ValueError, match="授权"):
        Config.load(overrides={field: True})


@pytest.mark.parametrize("args", [[], ["--transcription"], ["--no-transcription"]])
def test_replay_must_opt_into_transcription(monkeypatch, args):
    """文件回放即使继承桌面转写偏好也只按本次明确选项转写。"""
    monkeypatch.setenv("JAC_TRANSCRIPTION_ENABLED", "1")
    monkeypatch.setattr(cli.protocol, "load_audio", lambda path: cli.np.zeros(32, dtype="<f4"))
    selected = terminal(monkeypatch, "--input-file", "mock.wav", *args)
    assert selected["transcription_enabled"] is ("--transcription" in args)
    assert "device_factory" in selected and not selected["video_enabled"]


@pytest.mark.parametrize("key,value,args", [
    ("OMNI_BACKEND", "gateway", []),
    ("OMNI_BACKEND", "bailian", ["--consent-devices"]),
    ("OMNI_BACKEND", "legacy", ["--consent-devices"]),
    ("JAC_TRANSCRIPTION_ENABLED", "1", ["--consent-devices", "--phone-usb", "--consent-web-search"]),
    ("OMNI_VIDEO_ENABLED", "1", ["--consent-devices", "--phone-usb", "--no-video"]),
    ("JAC_INPUT_DEVICE", "0", ["--consent-devices", "--phone-usb", "--input-device", "0"]),
    ("OMNI_MIC_GAIN", "nan", ["--consent-devices"]),
    ("OMNI_FPS", "11", ["--consent-devices"]),
    ("JAC_GATEWAY_RETRY_LIMIT", "-1", ["--consent-devices"]),
    ("JAC_OUTPUT_DEVICE", "invalid", ["--consent-devices"]),
])
def test_reject_missing_consent_conflicts_and_bad_preferences(monkeypatch, key, value, args):
    """无效配置、显式冲突和未授权均在读取凭据或打开设备前拦截。"""
    monkeypatch.setenv(key, value)
    with pytest.raises(SystemExit) as error:
        cli.main(args)
    assert error.value.code == 2
