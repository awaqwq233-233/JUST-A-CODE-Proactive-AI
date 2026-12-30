"""直接从锁定提交和项目补丁验证原生连接交接。无需模型、网络或设备。"""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
ENGINE = json.loads((ROOT / "backend.lock.json").read_text(encoding="utf-8"))["repositories"]["engine"]
PATCH = ROOT / ENGINE["patch"]


def test_native_reuse_upgrade_preserves_previous_supported_patch():
    """原声、工具和视觉已装版可直接升级，不把当前版误当作旧补丁。"""
    known = ENGINE["previous_patch_sha256"]
    assert "faf5de407a5d889e59f27866454c69ff187ae4ca50f6f33d679bb48e2a80ad41" in known
    assert hashlib.sha256(PATCH.read_text(encoding="utf-8").encode("utf-8")).hexdigest() == ENGINE["patch_sha256"]
    assert "6bf753611b336cf8caa6eb169d57640a1cef91eab7712285c1049f39d37d7ae9" in known
    assert len(known) == len(set(known))
    assert hashlib.sha256(PATCH.read_bytes().strip()).hexdigest() not in known


@pytest.mark.parametrize("version", [0, True, 2, None, "1", 1.0])
def test_native_explain_requires_exact_version(version):
    """运行中的旧版可降级，建缓存和验证不能误把不匹配的握手当作新协议。"""
    from src.omni import realtime_protocol as protocol

    for capabilities in (None, [], {"phone_explain": version}):
        created = {"capabilities": capabilities}
        assert not protocol.phone_explain_supported(created)
        with pytest.raises(ValueError, match="phone_explain=1"):
            protocol.require_phone_explain(created)
    protocol.require_phone_explain({"capabilities": {"phone_explain": 1}})


@pytest.fixture(scope="module")
def session_probe(tmp_path_factory):
    """只取固定版本的会话管理器和传输头，在临时目录应用正式补丁并编译内存探针。"""
    engine = Path(os.environ.get("JAC_ENGINE_DIR") or ROOT.parent / "jac_gateway_backend/llama.cpp-omni")
    compiler = shutil.which("c++")
    if not compiler or sys.platform == "win32" or not (engine / ".git").exists():
        pytest.skip("原生回归需要 C++17 编译器和 JAC_ENGINE_DIR 指定的本地固定源码")
    temp = tmp_path_factory.mktemp("native-reuse")
    paths = ("tools/server/session.cpp", "tools/server/session.h", "vendor/cpp-httplib/httplib.h")
    # 不向远端取缺失的 Git 对象，也不接受本地替换过的提交。
    offline = dict(os.environ, GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1")
    for name in paths:
        target = temp / name
        target.parent.mkdir(parents=True, exist_ok=True)
        data = subprocess.check_output(
            ["git", "-C", str(engine), "show", f'{ENGINE["commit"]}:{name}'],
            timeout=5, env=offline,
        )
        target.write_bytes(data)
    subprocess.run(["git", "init", "--quiet"], cwd=temp, check=True)
    subprocess.run(["git", "apply", *(f"--include={name}" for name in paths), str(PATCH)], cwd=temp, check=True)
    # 测试只接管上下文的原子打断位，任何释放共享模型的行为均报错。
    (temp / "omni.h").write_text(
        "#include <atomic>\n#include <cstdlib>\n"
        "struct omni_context { std::atomic<bool> break_event{false}; };\n"
        "// 非拥有会话不可释放上下文。\ninline void omni_free(omni_context *) { std::abort(); }\n",
        encoding="utf-8",
    )
    # 只为探针开放私有构造器，读写、重入关闭和读帧内容仍由原库处理。
    header = temp / paths[-1]
    original = header.read_text(encoding="utf-8")
    friend = "  friend class WebSocketClient;\n\n  WebSocket("
    assert original.count(friend) == 1
    header.write_text(original.replace(friend, "  friend struct ReuseProbe;\n" + friend), encoding="utf-8")
    probe = temp / "probe"
    subprocess.run(
        [compiler, "-std=c++17", "-pthread", "-I.", "-Itools/server", "-Ivendor/cpp-httplib",
         paths[0], str(Path(__file__).with_name("native_session_probe.cpp").resolve()), "-o", str(probe)],
        cwd=temp, check=True, timeout=20,
    )
    return probe


@pytest.mark.parametrize("case", ["handoff", "timeout", "transport"])
def test_native_session_handoff(session_probe, case):
    """分别验证未释放时同代等待、超时保留原会话、关闭帧和普通帧不抢读。"""
    subprocess.run([str(session_probe), case], cwd=session_probe.parent, timeout=15, check=True)
