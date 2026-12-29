#!/usr/bin/env python3
"""单独准备 LM Studio 的可选手机视觉模型。只写锁定资源，不启动服务或加载模型。"""

import argparse
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener


ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "phone-vision.lock.json"
# 固定完整清单，避免从被改动的 JSON 派生新路径、仓库、修订号、文件大小或摘要。
LOCK_SHA256 = "792c79f144aa818389d879dc55b3cca828818c497c7c1ccdece8c3ccd5533840"
MIRROR, OFFICIAL = "hf-mirror.com", "huggingface.co"
CHUNK = 1024 * 1024


def manifest():
    """先验证 UTF-8 清单再解释内容。允许不同平台检出时使用 CRLF 换行。"""
    text = LOCK.read_text(encoding="utf-8")
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != LOCK_SHA256:
        raise ValueError("phone-vision.lock.json 与安装器不匹配，请恢复同一版本的文件。")
    return json.loads(text)


def destination(spec):
    """只允许仓库外的 LM Studio 标准目录，从用户主目录起逐层拒绝软链接。"""
    path = Path.home().resolve()
    for name in (".lmstudio", "models", *spec["repository"].split("/")):
        path = path / name
        if path.is_symlink() or (path.exists() and not path.is_dir()) or path.is_relative_to(ROOT):
            raise ValueError("模型目标必须是仓库外的普通目录，不能借用软链接。")
    return path


def present(path, entry):
    """缺失才允许补装。已有硬链接按内容核验，拒绝软链接、特殊文件及字节不符的同名文件。"""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if stat.S_ISREG(info.st_mode) and info.st_size == entry["bytes"]:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for part in iter(lambda: stream.read(CHUNK), b""):
                digest.update(part)
        if digest.hexdigest() == entry["sha256"]:
            return True
    raise ValueError(f"{path.name} 类型、大小或 SHA-256 校验失败，未覆盖已有文件。")


class SecureRedirect(HTTPRedirectHandler):
    """只接受源站和其 HTTPS 文件分发域名，不传令牌、用户信息或自定义鉴权头。"""

    max_redirections = 6

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """禁止降级、跳转到其他服务或从官方回跳到镜像。"""
        url = urlsplit(newurl)
        host = url.hostname or ""
        official = host == OFFICIAL or host.endswith((".huggingface.co", ".hf.co"))
        mirror = req.origin_req_host == MIRROR and (host == MIRROR or host.endswith("." + MIRROR))
        if (url.scheme != "https" or url.username is not None or url.port not in (None, 443)
                or not (official or mirror)):
            raise ValueError("拒绝不在模型清单内的下载跳转")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(spec, name, part, *, mirror):
    """逐源重新下载。沿用系统代理和证书验证，限制响应长度，失败时不打印签名地址。"""
    entry = spec["files"][name]
    size = entry["bytes"]
    route = f"{spec['repository']}/resolve/{spec['revision']}/{name}"
    opener = build_opener(SecureRedirect())
    for host in ((MIRROR, OFFICIAL) if mirror else (OFFICIAL,)):
        print(f"[下载] {host}  {name}", flush=True)
        try:
            with opener.open(f"https://{host}/{route}", timeout=45) as response:
                if response.status != 200 or response.headers.get("Content-Length") not in (None, str(size)):
                    raise ValueError("模型响应长度或状态不符")
                received = 0
                with part.open("xb") as output:
                    while chunk := response.read(min(CHUNK, size - received + 1)):
                        received += len(chunk)
                        if received > size:
                            raise ValueError("下载内容超出清单大小")
                        output.write(chunk)
                        if received // (256 * CHUNK) > (received - len(chunk)) // (256 * CHUNK):
                            print(f"[下载] {received // CHUNK} / {size // CHUNK} MiB", flush=True)
            if present(part, entry):
                part.chmod(0o600)
                return
        except (OSError, HTTPException, ValueError):
            part.unlink(missing_ok=True)
    raise RuntimeError(f"{name} 下载或校验失败，可用 --reuse-from 指定已备好的离线目录。")


def reuse(source, part, entry):
    """复用明确指定的同名文件。同卷尽量硬链接，不能硬链接时复制并复验，不改原文件权限。"""
    try:
        info = source.lstat()
    except FileNotFoundError:
        raise ValueError(f"离线目录缺少 {source.name}，没有发起下载。") from None
    if not stat.S_ISREG(info.st_mode) or info.st_size != entry["bytes"]:
        raise ValueError(f"离线文件 {source.name} 类型或大小不符。")
    try:
        os.link(source, part, follow_symlinks=False)
    except OSError:
        with source.open("rb") as incoming, part.open("xb") as outgoing:
            shutil.copyfileobj(incoming, outgoing, CHUNK)
        part.chmod(0o600)
    if not present(part, entry):
        raise ValueError("离线模型复制不完整")


def install(*, dry_run=False, check=False, reuse_from=None, mirror=True):
    """先核验所有已有目标，再准备缺项。两份都合格才逐一原子发布，绝不覆盖并发创建的同名文件。"""
    if check and (dry_run or reuse_from is not None):
        raise ValueError("--check 仅校验已有目标，不能同时预演或指定复用目录。")
    spec = manifest()
    target = destination(spec)
    files = spec["files"]
    print(f"[phone-vision] {spec['model']}  ~/.lmstudio/models/{spec['repository']}")
    if dry_run:
        origin = "仅复用指定目录，不联网" if reuse_from is not None else (
            f"{MIRROR} → {OFFICIAL}" if mirror else OFFICIAL)
        print(f"[dry-run] {origin}  {spec['revision']}")
        for name, entry in files.items():
            print(f"  {name}  {entry['bytes']} 字节  SHA-256 {entry['sha256']}")
        print("[dry-run] 只补缺失文件，不启动或加载模型。")
        return
    missing = [name for name, entry in files.items() if not present(target / name, entry)]
    if check and missing:
        raise ValueError("缺少 " + "、".join(missing) + "。请先执行 --only phone-vision 安装。")
    if missing:
        source = None
        if reuse_from is not None:
            source = Path(reuse_from).expanduser()
            if source.is_symlink() or not source.is_dir() or source.resolve().is_relative_to(ROOT):
                raise ValueError("复用目录必须是仓库外的已有普通目录。")
        target.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".jac-vision-", dir=target) as work:
            staged = {}
            for index, name in enumerate(missing):
                part = Path(work) / f"part-{index}"
                if source is None:
                    fetch(spec, name, part, mirror=mirror)
                else:
                    reuse(source / name, part, files[name])
                staged[name] = part
            if destination(spec) != target:
                raise ValueError("模型目标目录已改变，安装中止。")
            # 下载可能持续很久。用户或另一安装器若在此期间补齐、替换或移除了资源，先重新核对整组。
            pending = [name for name, entry in files.items() if not present(target / name, entry)]
            if any(name not in staged for name in pending):
                raise ValueError("已有模型文件已被移除，请重新核验。")
            for name in pending:
                try:
                    os.link(staged[name], target / name, follow_symlinks=False)
                except FileExistsError:
                    if not present(target / name, files[name]):
                        raise ValueError("并发安装时目标发生变化，请重新校验。") from None
    print("[通过] 9B 权重和视觉投影的大小与 SHA-256 一致。尚未检查 LM Studio 加载状态。")


def run(**options):
    """命令行只报告校验结论，隐藏本机目录、代理凭据和临时下载地址。"""
    try:
        install(**options)
    except OSError:
        raise SystemExit("模型文件读写失败，请检查目录权限、硬链接支持和可用空间。") from None
    except (ValueError, RuntimeError) as error:
        raise SystemExit(str(error)) from None


def main():
    """提供与新机安装器一致的独立预演、校验、复用和下载入口。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="只预览清单和下载来源")
    parser.add_argument("--check", action="store_true", help="只核验已有文件")
    parser.add_argument("--reuse-from", help="仅复用该目录下的同名文件，禁止联网")
    parser.add_argument("--no-mirror", dest="mirror", action="store_false", help="只用官方源")
    run(**vars(parser.parse_args()))


if __name__ == "__main__":
    main()
