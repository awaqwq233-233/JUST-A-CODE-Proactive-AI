"""单次语音查型号的匿名图搜图入口。授权与原始画面的隐私检查由调用方完成。"""

import asyncio
import json
import os
from pathlib import Path
import re
import signal
import tempfile
import unicodedata
from urllib.parse import urlsplit

from .phone_reverse_worker import valid_crop as _valid_crop

_ROOT = Path(__file__).resolve().parents[2]
_ACTIONS = _ROOT / '.cache/actions'
_WORKER = Path(__file__).with_name('phone_reverse_worker.py')
_TIMEOUT = 12
_STOP_TIMEOUT = 1.2
_MAX_REPLY = 16 * 1024
_HOST = re.compile(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}')


def _candidate(value, limit):
    """页面字段仅供调用方做词表核验，禁止输入额外控制符、片段标记或链接。"""
    if not isinstance(value, str) or len(value) > limit:
        return ''
    text = unicodedata.normalize('NFKC', value).strip()
    if len(text) > limit or re.search(r'[<>]|://|[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069]', text):
        return ''
    return text


def _result(data):
    """保留标题与出处站点，不传回原始查询参数、落地链接或浏览器状态。"""
    if not data or len(data) > _MAX_REPLY:
        return '', [], 'error'
    try:
        reply = json.loads(data)
    except (ValueError, RecursionError):
        return '', [], 'error'
    if not isinstance(reply, list) or len(reply) != 3:
        return '', [], 'error'
    summary, items, status = reply
    if status != 'ok':
        return '', [], status if status in ('miss', 'missing', 'cancelled', 'blocked') else 'error'
    if not isinstance(items, list) or len(items) > 12:
        return '', [], 'error'
    summary = re.sub(r'^图中可能是\s*', '', _candidate(summary, 90))
    rows = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get('url'), str):
            continue
        title = _candidate(item.get('title'), 180)
        try:
            source = urlsplit(item['url'])
        except ValueError:
            continue
        if (not title or source.scheme not in ('http', 'https') or len(source.netloc) > 253
                or not _HOST.fullmatch(source.netloc)):
            continue
        row = {'title': title, 'url': f'{source.scheme}://{source.netloc}/'}
        if row not in rows:
            rows.append(row)
    return summary, rows, 'ok' if summary or rows else 'miss'


async def _stop(process):
    """先通知本次子进程正常关闭 Chromium，失去响应时仅终止该子进程自己的进程组。"""
    if process.returncode is not None:
        return
    try:
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), _STOP_TIMEOUT)
        except TimeoutError:
            os.killpg(process.pid, signal.SIGKILL)
            await process.wait()
    except ProcessLookupError:
        await process.wait()


async def _run_once(jpeg, cancelled):
    """复用已安装的独立浏览器依赖，使用空临时目录、最小环境与内存管道执行一次检索。"""
    if cancelled():
        return '', [], 'cancelled'
    python = _ACTIONS / 'venv/bin/python'
    if not python.is_file() or not (_ACTIONS / 'browser.json').is_file() or not _WORKER.is_file():
        return '', [], 'missing'
    folder = tempfile.TemporaryDirectory(prefix='jac-reverse-')
    try:
        env = {'HOME': folder.name, 'TMPDIR': folder.name, 'PATH': '/usr/bin:/bin', 'LANG': 'en_US.UTF-8',
               'PLAYWRIGHT_BROWSERS_PATH': str(_ACTIONS / 'browsers')}
        process = await asyncio.create_subprocess_exec(
            str(python), '-I', '-B', str(_WORKER), cwd=_ROOT, env=env, start_new_session=True,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        pending = None
        try:
            if cancelled():
                return '', [], 'cancelled'
            pending = asyncio.create_task(process.communicate(jpeg))
            async with asyncio.timeout(_TIMEOUT):
                while not pending.done():
                    if cancelled():
                        return '', [], 'cancelled'
                    await asyncio.wait({pending}, timeout=0.08)
                data, _ = pending.result()
                if cancelled():
                    return '', [], 'cancelled'
                return _result(data) if process.returncode == 0 else ('', [], 'error')
        finally:
            await _stop(process)
            if pending is not None:
                if not pending.done():
                    pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
    finally:
        await asyncio.to_thread(folder.cleanup)


async def _lookup(jpeg, cancelled):
    """同一任务独占进程、管道和临时目录。多次取消只置一次停止标志，等回收完成后再向上抛取消。"""
    stopping = asyncio.Event()
    owner = asyncio.create_task(_run_once(jpeg, lambda: stopping.is_set() or cancelled()))
    try:
        return await asyncio.shield(owner)
    except asyncio.CancelledError:
        stopping.set()
        finished = asyncio.gather(owner, return_exceptions=True)
        while not finished.done():
            try:
                await asyncio.shield(finished)
            except asyncio.CancelledError:
                continue
        raise


async def reverse_image(jpeg, count, cancelled):
    """返回候选摘要、可核实标题及状态。只记录计数，不写页面、照片、词句与地址。"""
    if cancelled():
        return '', [], 'cancelled'
    if not _valid_crop(jpeg):
        return '', [], 'error'
    count(phone_reverse_attempts=1)
    try:
        result = await _lookup(jpeg, cancelled)
    except (OSError, TimeoutError):
        result = ('', [], 'error')
    count(**{'phone_reverse_' + result[2]: 1})
    return result
