"""可选的手机视觉权重安装。只用临时主目录、几字节的模拟权重和内存 HTTP 响应。"""

import errno
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from urllib.request import Request

import pytest

from new_computer_download import prepare_phone_vision as setup


MODEL = "Qwen3.5-9B-Q4_K_M.gguf"
PROJECTION = "mmproj-Qwen3.5-9B-BF16.gguf"
ASSETS = {MODEL: b"GGUF-main", PROJECTION: b"GGUF-vision"}


def blocked(*args, **kwargs):
    """所有测试默认禁止真实网络与程序启动。"""
    pytest.fail("不应访问外部服务")


@pytest.fixture
def store(monkeypatch, tmp_path):
    """保留真实受限清单中的文件名和仓库，仅在内存中缩小数据与对应摘要。"""
    spec = setup.manifest()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(setup, "build_opener", blocked)
    monkeypatch.setattr(subprocess, "run", blocked)
    for name, content in ASSETS.items():
        spec["files"][name] = {"bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}
    monkeypatch.setattr(setup, "manifest", lambda: spec)
    return setup.destination(spec)


def seed(directory):
    """准备一份与模拟清单完整匹配的现有安装或离线源。"""
    directory.mkdir(parents=True, exist_ok=True)
    for name, data in ASSETS.items():
        (directory / name).write_bytes(data)
    return directory


def test_pinned_pair_and_modified_lock(monkeypatch, tmp_path):
    """两个资源必须来自同一提交；追加路径、换仓库或篡改摘要时在发起请求前失败。"""
    spec = setup.manifest()
    assert spec["model"] == "qwen3.5-9b"
    assert spec["repository"] == "lmstudio-community/Qwen3.5-9B-GGUF"
    assert spec["revision"] == "1379f25c6b505a3fc737bd7818cb09389cf807c1"
    assert set(spec["files"]) == set(ASSETS)
    assert [spec["files"][name]["bytes"] for name in ASSETS] == [5627044256, 921704480]
    lock = tmp_path / "lock.json"
    lock.write_bytes(setup.LOCK.read_text(encoding="utf-8").replace("\n", "\r\n").encode())
    monkeypatch.setattr(setup, "LOCK", lock)
    assert setup.manifest() == spec
    spec["files"]["../other"] = spec["files"][MODEL]
    lock.write_text(json.dumps(spec), encoding="utf-8")
    with pytest.raises(ValueError, match="清单|不匹配"):
        setup.manifest()


def test_stage_is_explicit_and_check_never_creates_directories(tmp_path):
    """默认 Gateway、all 和 phone 都不触发 9B，两个专用入口可离线预演和只读校验。"""
    def run(name, *args):
        """使用未安装过任何资源的临时用户目录，只允许预演、只读或触发参数错误。"""
        return subprocess.run([sys.executable, "-B", f"new_computer_download/{name}.py", *args],
                              cwd=setup.ROOT, env={**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)},
                              capture_output=True, text=True, timeout=12)

    for options in ([], ["--only", "all"], ["--only", "phone"]):
        result = run("setup_new_computer", *options, "--dry-run")
        assert result.returncode == 0 and "[phone-vision]" not in result.stdout
    for name, flags in (("setup_new_computer", ["--only", "phone-vision"]), ("prepare_phone_vision", [])):
        preview = run(name, *flags, "--dry-run", "--no-mirror")
        assert preview.returncode == 0 and setup.OFFICIAL in preview.stdout and setup.MIRROR not in preview.stdout
        assert all(filename in preview.stdout for filename in ASSETS)
        assert run(name, *flags, "--check").returncode != 0
        assert run(name, *flags, "--check", "--dry-run").returncode != 0
    assert run("setup_new_computer", "--only", "phone", "--dry-run", "--check").returncode != 0
    assert run("setup_new_computer", "--only", "phone-vision", "--dry-run", "--mirror", "https://example.org").returncode
    assert not (tmp_path / ".lmstudio").exists()


def test_existing_pair_and_hardlinks_are_untouched(store, tmp_path):
    """预置资源可完全离线复用，安装和自检都不得改已有文件或额外量化版本。"""
    store.mkdir(parents=True)
    source = seed(tmp_path / "weights")
    for name in ASSETS:
        os.link(source / name, store / name)
    (store / "other.gguf").write_bytes(b"unrelated")
    old = {p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes()) for p in store.iterdir()}
    setup.install(check=True)
    setup.install()
    assert old == {p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes()) for p in store.iterdir()}


@pytest.mark.parametrize("problem", ["size", "digest", "link", "broken", "directory"])
def test_mismatched_target_blocks_all_writes_and_downloads(store, tmp_path, problem):
    """任一已有目标冲突时，连另一份缺失的资源也不能先下载。"""
    store.mkdir(parents=True)
    path = store / PROJECTION
    if problem == "directory":
        path.mkdir()
    elif problem in {"link", "broken"}:
        path.symlink_to((seed(tmp_path / "weights") / PROJECTION) if problem == "link" else tmp_path / "absent")
    else:
        path.write_bytes(b"x" if problem == "size" else b"x" * len(ASSETS[PROJECTION]))
    before = path.lstat()
    for check in (True, False):
        with pytest.raises(ValueError, match="校验失败"):
            setup.install(check=check)
        assert path.lstat() == before and not (store / MODEL).exists()


def test_parent_link_and_repository_rejected(store, tmp_path, monkeypatch):
    """模型不可透过父目录链接落入其他路径，也不能装进代码仓库。"""
    link = Path.home() / ".lmstudio"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    link.symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(ValueError, match="软链接"):
        setup.install()
    assert not list(elsewhere.iterdir())
    link.unlink()
    monkeypatch.setattr(setup, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="仓库外"):
        setup.install()


@pytest.mark.parametrize("cross_volume", [False, True])
def test_explicit_offline_source_without_network(store, tmp_path, monkeypatch, cross_volume):
    """同卷优先复用硬链接，跨卷复制后再次核验。离线目录的其他文件绝不安装。"""
    source = seed(tmp_path / "preview")
    (source / "outside.py").write_text("ignored", encoding="utf-8")
    link = os.link

    def same_volume_only(src, dst, **kwargs):
        """只让离线源到暂存区跨设备，最终发布仍在同一目录。"""
        if cross_volume and Path(src).parent == source:
            raise OSError(errno.EXDEV, "different volume")
        link(src, dst, **kwargs)

    monkeypatch.setattr(setup.os, "link", same_volume_only)
    setup.install(reuse_from=source)
    setup.install(check=True)
    assert set(p.name for p in store.iterdir()) == set(ASSETS)
    for name, data in ASSETS.items():
        assert (source / name).read_bytes() == (store / name).read_bytes() == data
        assert (source / name).samefile(store / name) is not cross_volume


def test_missing_or_bad_offline_file_never_triggers_network(store, tmp_path):
    """第二份缺失、损坏或为软链接时，不发布第一份，也不悄悄转公网。"""
    source = seed(tmp_path / "offline")
    original = source / PROJECTION
    original.unlink()
    for data in (None, b"x" * len(ASSETS[PROJECTION]), "link"):
        if data == "link":
            original.unlink()
            original.symlink_to(seed(tmp_path / "another") / PROJECTION)
        elif data is not None:
            original.write_bytes(data)
        with pytest.raises(ValueError):
            setup.install(reuse_from=source)
        assert not store.exists() or not any(store.iterdir())


def response(payload, *, length=None, status=200):
    """构造完整、分块或错误的下载响应，所有字节仅存在于测试进程。"""
    result = io.BytesIO(payload)
    result.status = status
    result.headers = {} if length is None else {"Content-Length": str(length)}
    return result


@pytest.mark.parametrize("invalid", ["short", "long", "corrupt", "content_length", "range", "timeout"])
def test_mirror_failure_falls_back_to_the_pinned_official_file(store, monkeypatch, invalid):
    """镜像故障后从官方重新获取同一提交，仅下载缺失文件并清理临时内容。"""
    store.mkdir(parents=True)
    (store / MODEL).write_bytes(ASSETS[MODEL])
    calls, data = [], ASSETS[PROJECTION]

    def download(url, timeout):
        """第一次响应模拟故障，第二次以固定内容和正确长度返回。"""
        calls.append(url)
        assert timeout > 0
        if len(calls) == 2:
            return response(data, length=len(data))
        if invalid == "timeout":
            raise TimeoutError
        return {"short": response(data[:-1]), "long": response(data + b"x"), "corrupt": response(b"x" * len(data)),
                "content_length": response(data, length=1), "range": response(data, status=206)}[invalid]

    monkeypatch.setattr(setup, "build_opener", lambda *_: SimpleNamespace(open=download))
    setup.install()
    route = f"{setup.manifest()['repository']}/resolve/{setup.manifest()['revision']}/{PROJECTION}"
    assert calls == [f"https://{host}/{route}" for host in (setup.MIRROR, setup.OFFICIAL)]
    assert {path.name: path.read_bytes() for path in store.iterdir()} == ASSETS


def test_download_failure_is_private_and_never_publishes_half_a_pair(store, monkeypatch, capsys):
    """官方源失败也不能写入半套资源或在诊断中带出临时令牌。"""
    calls = []

    def download(url, timeout):
        """首个文件正确，第二个文件模拟带签名的不可用响应。"""
        calls.append(url)
        if url.endswith(MODEL):
            return response(ASSETS[MODEL])
        raise OSError("temporary-url?signature=secret-example")

    monkeypatch.setattr(setup, "build_opener", lambda *_: SimpleNamespace(open=download))
    with pytest.raises(SystemExit) as failed:
        setup.run(mirror=False)
    assert len(calls) == 2 and all(url.startswith("https://huggingface.co/") for url in calls)
    assert "secret-example" not in str(failed.value) + capsys.readouterr().out
    assert not any(store.iterdir())


@pytest.mark.parametrize("event", ["removed", "replaced"])
def test_user_changes_during_download_abort_before_publication(store, monkeypatch, event):
    """长下载期间用户替换或删除了另一份文件，不得把该状态标为安装完整。"""
    store.mkdir(parents=True)
    existing = store / MODEL
    existing.write_bytes(ASSETS[MODEL])

    def download(url, timeout):
        """在第二份资源准备期间模拟用户主动移除或修改第一份。"""
        assert url.endswith(PROJECTION)
        if event == "removed":
            existing.unlink()
        else:
            existing.write_bytes(b"changed")
        return response(ASSETS[PROJECTION])

    monkeypatch.setattr(setup, "build_opener", lambda *_: SimpleNamespace(open=download))
    with pytest.raises(ValueError):
        setup.install()
    assert not (store / PROJECTION).exists()
    assert not existing.exists() if event == "removed" else existing.read_bytes() == b"changed"


@pytest.mark.parametrize("same", [False, True])
def test_racing_publisher_cannot_be_overwritten(store, tmp_path, monkeypatch, same):
    """核验和发布之间出现的同名文件必须原样保留，只有内容完全一致才能直接复用。"""
    source = seed(tmp_path / "offline")
    link, path, seen = os.link, store / MODEL, []
    existing = ASSETS[MODEL] if same else b"do not replace"

    def concurrent_link(src, dst, **kwargs):
        """模拟另一安装器抢先发布自己的结果。"""
        if dst == path:
            path.write_bytes(existing)
            seen.append(path.stat().st_ino)
        link(src, dst, **kwargs)

    monkeypatch.setattr(setup.os, "link", concurrent_link)
    if same:
        setup.install(reuse_from=source)
        setup.install(check=True)
    else:
        with pytest.raises(ValueError):
            setup.install(reuse_from=source)
        assert not (store / PROJECTION).exists()
    assert path.read_bytes() == existing and seen == [path.stat().st_ino]


@pytest.mark.parametrize("url", [
    "http://huggingface.co/file", "https://example.org/file", "https://huggingface.co.invalid/file",
    "https://user:secret@huggingface.co/file", "https://huggingface.co:8123/file", "https://hf-mirror.com/file",
])
def test_redirect_cannot_change_security_boundary(url):
    """不允许从官方跳到镜像、非 HTTPS、用户信息、自定义端口或无关站点。"""
    request = Request("https://huggingface.co/repo")
    follow = setup.SecureRedirect().redirect_request
    with pytest.raises(ValueError):
        follow(request, None, 302, "", {}, url)
    assert follow(request, None, 302, "", {}, "https://cas-bridge.xethub.hf.co/file").get_method() == "GET"
