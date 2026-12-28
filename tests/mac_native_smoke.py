"""显式桌面验收。只运行 SwiftUI 测试目标，匿名管道接真实宿主，不接入任务、云端或设备。"""
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QTimer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.omni import bailian_config, bailian_voice, mac_host
from src.utils.config import Config


def build_preview(directory):
    """每次由当前工作台源码构建测试目标，避免复用过期或其他版本的可执行文件。"""
    executable = directory / 'JACPreview'
    cache = ROOT / '.cache/gui/macos/modules'
    cache.mkdir(parents=True, exist_ok=True)
    subprocess.run(['xcrun', '--sdk', 'macosx', 'swiftc', '-parse-as-library', '-swift-version', '5',
                    '-D', 'NATIVE_PREVIEW', '-target', f'{platform.machine()}-apple-macosx26.0',
                    '-module-cache-path', str(cache), *map(str, sorted((ROOT / 'src/macos').glob('*.swift'))),
                    str(ROOT / 'tests/NativePreview.swift'), '-o', str(executable)],
                   check=True, cwd=ROOT, timeout=240)
    return executable


class SmokeHost(mac_host.MacHost):
    """屏蔽业务入口和设备枚举，验证握手、三个模型的授权回执及退出。"""

    def background(self, msg):
        """只返回合成设备列表，不启动恢复调度或长期记忆。"""
        if msg['cmd'] == 'devices':
            self.event.emit('devices', [{'id':0, 'name':'模拟输出', 'input':False, 'output':True}])

    def command(self, msg):
        """测试进程仅可访问配置验证、导航、模型选择和正常退出。"""
        assert msg['cmd'] in {'hello', 'page', 'brain', 'quit', 'devices', 'localURL', 'credentials', 'voiceSelection'}
        if msg['cmd'] == 'voiceSelection':
            assert msg['action'] == 'enable' and not msg.get('consent')
        if msg['cmd'] == 'quit':
            self.requested_quit = True
        super().command(msg)


def main():
    """在临时配置中运行真实 SwiftUI 进程并检查完整退出确认。"""
    app = QCoreApplication([])
    directory = ROOT / 'output/m1/brain-preview'
    directory.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=directory) as tmp, patch.object(bailian_config, 'CONFIG_PATH', Path(tmp) / 'fake.json'), \
            patch.object(mac_host, 'load_profile', return_value={'verify_sha': True}):
        settings = bailian_config.BailianConfig('llm-test.cn-beijing.maas.aliyuncs.com', 'dummy')
        settings.save()
        identifier = f"qwen-omni-vc-{bailian_voice._name(settings)}-voice-offline"
        bailian_voice._save(settings, bailian_voice.Selection(identifier))
        executable = build_preview(Path(tmp))
        host = SmokeHost(Config(), auto_probe=False)
        host.process.setWorkingDirectory(tmp)
        host.requested_quit = False
        QTimer.singleShot(28000, host.process.terminate)
        with patch.object(bailian_voice, "_post", side_effect=AssertionError("预览不允许联网")):
            status = host.run(executable)
        assert not status and host.closed and host.requested_quit and host.process.exitCode() == 0, (
            status, host.closed, host.requested_quit, host.process.exitCode(), host.phase)
        assert bailian_voice.selected_voice(settings) == identifier
        assert host.runtime.brain_model == 'qwen/qwen4-35b-a3b' and host.runtime.omni_client is None
        assert host.runtime.tasks is None and host.runtime.memory is None
        captures = [Path(tmp) / f'mac-{i}.png' for i in range(10)]
        assert all(image.is_file() and image.stat().st_size > 0 for image in captures)
        for image in captures:
            image.replace(directory / image.name)
        print("原生界面、本机双向管道、两路手机检索、模型和音色切换、10 个视图和异步退出通过")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
