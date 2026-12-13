"""用本机 SDK 构建 macOS 26+ 的 SwiftUI 工作台，无第三方包或联网步骤。"""
import hashlib
import os
from pathlib import Path
import platform
import plistlib
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / 'src/macos'
CACHE = ROOT / '.cache/gui/macos'


def supported():
    """仅在支持原生 Liquid Glass 的系统上尝试该入口。"""
    return sys.platform == 'darwin' and int(platform.mac_ver()[0].split('.')[0] or '0') >= 26


def build():
    """按源码、编译配置、架构及 SDK 做缓存，签名和离线自检成功后才发布。"""
    if not supported():
        raise RuntimeError('原生工作台要求 macOS 26 或更新版本')
    sdk = subprocess.check_output(['xcrun', '--sdk', 'macosx', '--show-sdk-version'], text=True).strip()
    if int(sdk.split('.')[0]) < 26:
        raise RuntimeError('请使用附带 macOS 26 或更新 SDK 的 Xcode Command Line Tools')
    arch = platform.machine()
    sources = sorted(SOURCES.glob('*.swift'))
    digest = hashlib.sha256((arch + sdk).encode())
    for source in [Path(__file__), *sources]:
        digest.update(source.name.encode())
        digest.update(source.read_bytes())
    target = CACHE / digest.hexdigest()[:20]
    relative = Path('JAC.app/Contents/MacOS/JAC')
    binary = target / relative
    if binary.is_file():
        return binary
    CACHE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=CACHE) as tmp:
        stage = Path(tmp) / 'stage'
        exe = stage / relative
        exe.parent.mkdir(parents=True)
        info = dict(CFBundleIdentifier='local.jac.workbench', CFBundleName='J.A.C.',
                    CFBundleDisplayName='J.A.C.', CFBundleExecutable='JAC', CFBundlePackageType='APPL',
                    CFBundleShortVersionString='1.0', CFBundleVersion='1', LSMinimumSystemVersion='26.0',
                    NSHighResolutionCapable=True, NSPrincipalClass='NSApplication',
                    CFBundleDevelopmentRegion='zh_CN', NSQuitAlwaysKeepsWindows=False,
                    NSCameraUsageDescription='为实时对话预览相机画面。', NSMicrophoneUsageDescription='为实时语音对话采集声音。')
        (exe.parents[1] / 'Info.plist').write_bytes(plistlib.dumps(info))
        subprocess.run(['xcrun', '--sdk', 'macosx', 'swiftc', '-parse-as-library', '-swift-version', '5',
                        '-target', f'{arch}-apple-macosx26.0', '-module-cache-path', str(CACHE / 'modules'),
                        *map(str, sources), '-o', str(exe)], check=True, timeout=240, cwd=ROOT)
        subprocess.run(['codesign', '--force', '--sign', '-', str(exe.parents[2])], check=True, timeout=30)
        subprocess.run([str(exe), '--check'], check=True, timeout=12)
        try:
            os.rename(stage, target)
        except OSError:
            if not binary.is_file():
                raise
    return binary


if __name__ == '__main__':
    print(build())
