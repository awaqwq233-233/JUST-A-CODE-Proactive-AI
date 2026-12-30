"""多文件本机识别器按源码快照构建，安装时不依赖摄像头或真实图像。"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from new_computer_download import prepare_phone as setup
from src.omni import phone_labels as labels


def test_reader_manifest_covers_every_source():
    """安装器、运行时和缓存键使用完全相同的 Swift 编译单元。"""
    sources = labels.reader_sources()
    files = {source.name for source in labels.SOURCE_DIR.glob("*.swift")}
    assert len(files) == len(sources) and files == {name for name, _ in sources}
    assert "main.swift" in files
    digest = labels.reader_digest(sources)
    assert setup.LOCK["label_reader_sha256"] == digest
    assert labels.asset_dir().name == digest[:20]
    for i, (name, data) in enumerate(sources):
        changed = sources[:i] + ((name, data+b" "),) + sources[i+1:]
        assert labels.reader_digest(changed) != digest
    assert labels.reader_digest(reversed(sources)) != digest
    assert labels.reader_digest([("a", b"b"), ("c", b"d")]) != labels.reader_digest([("a", b"bc"), ("d", b"")])


def test_unlocked_reader_does_not_compile(monkeypatch, tmp_path):
    """任一功能的源码未随清单更新，旧版本缓存和编译器都不能被触碰。"""
    monkeypatch.setattr(labels, "ROOT", tmp_path)
    monkeypatch.setitem(setup.LOCK, "label_reader_sha256", "0"*64)
    monkeypatch.setattr(setup.subprocess, "run", lambda *a, **k: pytest.fail("错误摘要不能编译"))
    with pytest.raises(ValueError, match="哈希"):
        setup.prepare_labels()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("fail", ["compile", "probe", "empty", "none"])
def test_install_is_atomic_and_compiles_checked_snapshot(monkeypatch, tmp_path, fail):
    """即便编译或自检失败，已有旧程序也能保留；传给编译器的副本仅来自校验快照。"""
    sources = labels.reader_sources()
    monkeypatch.setattr(labels, "ROOT", tmp_path)
    original = labels.reader_sources
    snapshots = []

    def once():
        """限制安装期间对源目录的读取次数，发现校验后再次读取的问题。"""
        snapshots.append(True)
        return original()

    def run(args, **options):
        """检查编译目录和源文件，然后依次模拟错误输入及合成图片自检。"""
        if "swiftc" in args:
            files = [p for p in args if isinstance(p, Path) and p.suffix == ".swift"]
            assert [(p.name, p.read_bytes()) for p in files] == list(sources)
            assert all(p.parent == args[-1].parent and tmp_path in p.parents for p in files)
            assert options["check"] and args[-2] == "-o"
            if fail == "compile":
                raise OSError("模拟编译失败")
            args[-1].write_bytes(b"new")
        elif args[-1] == "--self-test":
            return SimpleNamespace(returncode=4 if fail == "probe" else 0, stdout=b"ok")
        else:
            assert options["input"] == b""
            return SimpleNamespace(returncode=2, stdout=b"bad" if fail == "empty" else b"")

    target = labels.asset_dir() / "read-labels"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"old")
    monkeypatch.setattr(labels, "reader_sources", once)
    monkeypatch.setattr(setup.subprocess, "run", run)
    if fail == "none":
        setup.prepare_labels()
    else:
        with pytest.raises(OSError if fail == "compile" else ValueError):
            setup.prepare_labels()
    assert snapshots == [True]
    assert target.read_bytes() == (b"new" if fail == "none" else b"old")
    assert list(target.parent.parent.iterdir()) == [target.parent]
