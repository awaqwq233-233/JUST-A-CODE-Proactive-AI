"""独立设备排障与安装兼容入口。所有设备均为内存替身，不采集真实音视频。"""

import sys
from unittest.mock import MagicMock, Mock, call

import numpy as np
import pytest

import mic_check
from new_computer_download import setup_new_computer as installer
from src.capture import camera


@pytest.mark.parametrize(("module", "option"), [(mic_check, "--input-device"), (camera, "--camera")])
def test_no_device_before_explicit_consent_or_on_invalid_args(monkeypatch, module, option):
    """不带授权、授权缩写、错误编号和帮助页均不得加载设备。"""
    diagnose = Mock(side_effect=AssertionError("unexpected device access"))
    monkeypatch.setattr(module, "diagnose", diagnose)
    for arguments, code in (([], 2), (["--consent"], 2), (["--help"], 0),
                            (["--consent-devices", option, "-1"], 2)):
        with pytest.raises(SystemExit) as stopped:
            module.main(arguments)
        assert stopped.value.code == code
    diagnose.assert_not_called()


@pytest.mark.parametrize(("level", "overflow", "exit_code", "fragment"), [
    (0.02, False, 0, "采集到声音"),
    (0.0, False, 1, "接近静音"),
    (0.02, True, 1, "缓冲溢出"),
    (float("nan"), False, 1, "采样值异常"),
])
def test_mic_uses_gateway_format_and_checks_levels(monkeypatch, capsys, level, overflow, exit_code, fragment):
    """检查真实桌面输入参数，静音、溢出与无效采样不能误报通过。"""
    sd = MagicMock()
    info = {"name": "模拟输入", "max_input_channels": 1, "default_samplerate": 48000}
    sd.query_devices.side_effect = [[info], info]
    stream = sd.InputStream.return_value
    read = stream.__enter__.return_value.read
    read.return_value = (np.full((4800, 1), level, dtype=np.float32), overflow)
    monkeypatch.setitem(sys.modules, "sounddevice", sd)

    assert mic_check.main(["--consent-devices", "--input-device", "3"]) == exit_code
    sd.InputStream.assert_called_once_with(device=3, samplerate=48000, channels=1,
                                           dtype="float32", blocksize=4800)
    assert read.call_args_list == [call(4800)] * (40 if np.isfinite(level) else 1)
    stream.__exit__.assert_called_once()
    assert fragment in capsys.readouterr().out


def test_camera_retries_only_selected_device_and_releases(monkeypatch):
    """首次授权稍晚时不扫描其他摄像头，并在窗口退出时释放两次打开的资源。"""
    cv = MagicMock()
    first, second = Mock(), Mock()
    first.isOpened.return_value = False
    second.isOpened.return_value = True
    second.read.return_value = (True, np.ones((2, 2, 3), dtype=np.uint8))
    cv.VideoCapture.side_effect = [first, second]
    cv.waitKey.return_value = ord("q")
    monkeypatch.setitem(sys.modules, "cv2", cv)
    monkeypatch.setattr(camera, "time", Mock())

    assert camera.main(["--consent-devices", "--camera", "2"]) == 0
    assert cv.VideoCapture.call_args_list == [call(2), call(2)]
    for capture in (first, second):
        capture.release.assert_called_once()
    cv.imshow.assert_called_once()
    cv.destroyAllWindows.assert_called_once()
    cv.imwrite.assert_not_called()


def test_camera_failure_does_not_display_or_retain_old_frame(monkeypatch):
    """断流时及时关闭预览，不将最后一张图展示成实时画面。"""
    cv = MagicMock()
    capture = cv.VideoCapture.return_value
    capture.isOpened.return_value = True
    capture.read.side_effect = [(True, np.ones((2, 2, 3), dtype=np.uint8)), (False, None)]
    cv.waitKey.return_value = -1
    cv.getWindowProperty.return_value = 1
    monkeypatch.setitem(sys.modules, "cv2", cv)
    assert camera.main(["--consent-devices"]) == 1
    cv.VideoCapture.assert_called_once_with(0)
    cv.imshow.assert_called_once()
    cv.destroyAllWindows.assert_called_once()
    capture.release.assert_called_once()


@pytest.mark.parametrize("mode", ["gateway", "m0", "all", "pip", "verify"])
def test_installer_compatibility_modes_route_only_to_gateway(monkeypatch, mode):
    """保留旧命令名，但始终委派给现行 Gateway 安装器。"""
    step = Mock(return_value=True)
    monkeypatch.setattr(installer, "step_m0", step)
    monkeypatch.setattr(installer, "subprocess", Mock(side_effect=AssertionError("legacy venv")))
    monkeypatch.setattr(sys, "argv", ["setup_new_computer.py", "--only", mode, "--dry-run"])
    with pytest.raises(SystemExit) as stopped:
        installer.main()
    assert stopped.value.code == 0
    assert not installer.subprocess.mock_calls
    step.assert_called_once()
    assert step.call_args.args[0].dry_run is True


@pytest.mark.parametrize(("mode", "expected"), [
    ("system", "系统级依赖"), ("ffmpeg", "PyAV"),
    ("external", "外部模型服务"),
])
def test_maintenance_preview_is_offline_and_never_creates_a_venv(monkeypatch, tmp_path, capsys, mode, expected):
    """独立维护入口仍可预览，禁止创建环境、启动命令或导入模型。"""
    directory = tmp_path / ".venv"
    commands = Mock()
    monkeypatch.setattr(installer, "PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(installer, "subprocess", commands)
    monkeypatch.setattr(sys, "argv", ["setup_new_computer.py", "--only", mode, "--dry-run"])
    installer.main()
    output = capsys.readouterr().out
    assert expected in output and "成功" in output and "异常" not in output
    assert not commands.mock_calls and not directory.exists()


@pytest.mark.parametrize("command", ["memory", "embed"])
@pytest.mark.parametrize("skip", [True, False])
def test_memory_alias_prepares_only_locked_environment(command, skip, monkeypatch):
    """显式预览只进入现有记忆环境，跳过参数不能被兼容别名绕过。"""
    install = Mock()
    monkeypatch.setattr(installer, "install_memory", install)
    monkeypatch.setattr(sys, "argv", ["setup_new_computer.py", "--only", command, "--dry-run", "--no-mirror"]
                        + (["--skip-embed"] if skip else []))
    installer.main()
    if skip:
        install.assert_not_called()
    else:
        install.assert_called_once_with(mirror=installer.OFFICIAL_PIP_INDEX, dry_run=True)


def test_missing_decoder_fails_without_downloading(monkeypatch, tmp_path):
    """找不到 Gateway 时旧解码入口只给提示，不能另装依赖或虚报成功。"""
    monkeypatch.setattr(installer, "PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(installer, "subprocess", Mock())
    monkeypatch.setattr(sys, "argv", ["setup_new_computer.py", "--only", "ffmpeg"])
    with pytest.raises(SystemExit) as stopped:
        installer.main()
    assert stopped.value.code == 1 and not installer.subprocess.mock_calls and not list(tmp_path.iterdir())
