"""手机单帧反向检索的离线契约。只用合成画面、模拟网络和本地测试子进程。"""

import asyncio
from collections import Counter
import json
import signal
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import cv2
import numpy as np
import pytest

from src.omni import phone_reverse as reverse, phone_reverse_worker as worker
from src.omni.phone_evidence import cloud_crop


def photo():
    """生成有内容的 USB 规格相机帧，使用生产裁切路径。"""
    frame = np.zeros((480, 640, 3), np.uint8)
    frame[45:320, 140:440] = 183
    raw = cv2.imencode('.jpg', frame)[1].tobytes()
    return raw, cloud_crop(raw)


def test_only_metadata_free_single_center_frame_is_eligible(monkeypatch):
    """原始相机帧、附带位置元数据、拼图、无效输入与取消均不启动子进程。"""
    raw, crop = photo()
    assert worker.valid_crop(crop)
    lookup = AsyncMock()
    monkeypatch.setattr(reverse, '_lookup', lookup)
    counts = Counter()
    for data in (raw, b'', None, crop[:24], crop + crop, crop + b'X' * 262144,
                 crop[:20] + b'\xff\xe1\x00\x06Exif' + crop[20:],
                 crop[:-2] + b'\xff\xfe\x00\x05GPS\xff\xd9'):
        assert asyncio.run(reverse.reverse_image(data, counts.update, lambda: False)) == ('', [], 'error')
    assert asyncio.run(reverse.reverse_image(crop, counts.update, lambda: True)) == ('', [], 'cancelled')
    lookup.assert_not_awaited()
    assert not counts


def test_origin_only_evidence_preserves_variant_and_discards_active_content():
    """保留原机型后缀与独立出处，地址路径、跟踪参数和不可信控制字符不得返回。"""
    row = {'url': 'https://example.org/article?session=private', 'title': 'Brand 24 Pro Max'}
    bad = [{'url': url, 'title': 'outside'} for url in (
        'javascript:void(0)', 'https://host@safe.example/', 'http://127.0.0.1/', 'https://[bad/',
        'https://user:pass@site.org/', 'https://example.org:9443/', 'data:text/plain,abc',
    )]
    entries = [row, dict(row), {'url': 'http://second.org/', 'title': 'Brand 24 Pro'},
               {**row, 'title': 'bad\u202etitle'}, {**row, 'title': '<script>'}, *bad]
    data = json.dumps(['图中可能是Brand 24 Pro Max', entries, 'ok']).encode()
    assert reverse._result(data) == ('Brand 24 Pro Max', [
        {'title': 'Brand 24 Pro Max', 'url': 'https://example.org/'},
        {'title': 'Brand 24 Pro', 'url': 'http://second.org/'},
    ], 'ok')
    assert reverse._result(b'["", [], "ok"]') == ('', [], 'miss')
    assert reverse._result(b'["bogus", [], "blocked"]') == ('', [], 'blocked')
    for malformed in (b'', b'invalid', b'{}', b'["", {}, "ok"]', b'x' * 17000,
                      json.dumps(['title', [row] * 13, 'ok']).encode()):
        assert reverse._result(malformed) == ('', [], 'error')


def test_allowlist_no_external_results_download_or_credentialed_urls():
    """按精确主机与用途限制表单、结果页及静态资源，拦住非 HTTPS 和第三方地址。"""
    assert worker.permitted(worker._URL, 'GET', 'document')
    assert worker.permitted('https://graph.baidu.com/s?tn=pc', 'GET', 'document')
    assert worker.permitted('https://s1.bdstatic.com/app.js', 'GET', 'script')
    allowed = 'https://graph.baidu.com/upload'
    assert worker.permitted(allowed, 'POST', 'xhr')
    for target in ('http://graph.baidu.com/upload', 'https://graph.baidu.com:8443/upload',
                   'https://guest@graph.baidu.com/upload', 'https://graph.baidu.com.other.org/upload',
                   'https://graph.baidu.com/upload/extra', 'https://s1.bdstatic.com/upload',
                   'https://graph.baidu.com\n/upload', 'https://[', 'file:///etc/passwd'):
        assert not worker.permitted(target, 'POST', 'xhr')
    assert not worker.permitted(allowed, 'GET', 'document')
    assert not worker.permitted('https://example.com/article', 'GET', 'document')
    assert not worker.permitted('https://s1.bdstatic.com/thumbnail.png', 'GET', 'image')


def test_exactly_one_upload_and_no_second_file_to_sdk():
    """选择文件之前、首次提交之后和触发限流后均阻止再次传图。"""
    async def allowed(guard, url, content_type):
        """模拟 Playwright 的请求路由，不向网络发送文件。"""
        request = SimpleNamespace(url=url, method='POST', resource_type='xhr',
                                  headers={'content-type': content_type}, post_data_buffer=b'')
        route = SimpleNamespace(request=request, continue_=AsyncMock(), abort=AsyncMock())
        await guard.route(route)
        assert route.continue_.await_count + route.abort.await_count == 1
        return bool(route.continue_.await_count)

    async def check():
        """在同一会话里连续模拟授权前后、重复提交与站点限流。"""
        graph = 'https://graph.baidu.com/upload'
        sdk = 'https://miao.baidu.com/abdr'
        guard = worker._Guard()
        assert not await allowed(guard, graph, 'multipart/form-data')
        guard.ready = True
        assert await allowed(guard, graph, 'multipart/form-data')
        assert not await allowed(guard, graph, 'multipart/form-data')
        assert not await allowed(guard, sdk, 'image/jpeg')
        assert not await allowed(guard, sdk, 'multipart/form-data')
        assert await allowed(guard, sdk, 'application/json')
        guard.response(SimpleNamespace(status=429))
        assert not await allowed(guard, sdk, 'application/json')
        assert guard.blocked

    asyncio.run(check())


def test_challenge_never_opens_file_picker_or_retries():
    """实际验证页面与回执验证均停止；快速跳转回收的响应体允许检查官方结果页。"""
    page = SimpleNamespace(goto=AsyncMock(), title=AsyncMock(return_value='百度安全验证'))
    assert asyncio.run(worker.query(page, worker._Guard(), b'')) == ('', [], 'blocked')
    for code, payload, status in [
        (200, {'status': 1009}, 'blocked'), (200, {'status': 3, 'msg': '请先登录'}, 'blocked'),
        (403, {}, 'blocked'), (429, {}, 'blocked'), (500, {}, 'error'),
        (200, {'status': 0}, None), (200, {'status': 17}, 'error'),
    ]:
        receipt = SimpleNamespace(status=code, ok=code == 200, json=AsyncMock(return_value=payload))
        assert asyncio.run(worker._upload_status(receipt)) == status
    expired = SimpleNamespace(status=200, ok=True, json=AsyncMock(side_effect=ValueError()))
    assert asyncio.run(worker._upload_status(expired)) is None


def dummy_worker(monkeypatch, tmp_path, *, hang=False):
    """用当前解释器模拟已安装的隔离浏览器环境，检查输入通道和环境隔离。"""
    python = tmp_path / 'venv/bin/python'
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)
    (tmp_path / 'browser.json').write_text('{}')
    script = tmp_path / 'worker.py'
    script.write_text(
        'import os, sys, time\n'
        'assert sys.flags.isolated and sys.dont_write_bytecode and len(sys.argv) == 1\n'
        'assert "UNRELATED_KEY" not in os.environ and os.environ["HOME"] == os.environ["TMPDIR"]\n'
        'assert sys.stdin.buffer.read().startswith(bytes.fromhex("ffd8"))\n'
        + ('time.sleep(30)\n' if hang else 'print(\'["Sample Pro", [], "ok"]\')\n')
    )
    monkeypatch.setattr(reverse, '_ACTIONS', tmp_path)
    monkeypatch.setattr(reverse, '_WORKER', script)
    monkeypatch.setattr(reverse.tempfile, 'tempdir', str(tmp_path))
    monkeypatch.setenv('UNRELATED_KEY', 'synthetic')


def test_one_shot_child_results_and_missing_install(monkeypatch, tmp_path):
    """缺失环境明确返回；启用时只记录次数，成功后清理空白配置目录。"""
    crop = photo()[1]
    counts = Counter()
    monkeypatch.setattr(reverse, '_ACTIONS', tmp_path)
    assert asyncio.run(reverse.reverse_image(crop, counts.update, lambda: False))[2] == 'missing'
    dummy_worker(monkeypatch, tmp_path)
    counts.clear()
    assert asyncio.run(reverse.reverse_image(crop, counts.update, lambda: False)) == ('Sample Pro', [], 'ok')
    assert counts == {'phone_reverse_attempts': 1, 'phone_reverse_ok': 1}
    assert not list(tmp_path.glob('jac-reverse-*'))


@pytest.mark.parametrize('mode', ['cancel', 'timeout', 'task'])
def test_cleanup_on_cancellation_or_timeout(monkeypatch, tmp_path, mode):
    """中断和超时均结束该次独立进程，外层任务取消仍按 asyncio 语义向上传递。"""
    dummy_worker(monkeypatch, tmp_path, hang=True)
    monkeypatch.setattr(reverse, '_TIMEOUT', 0.25)

    async def stop():
        """让模拟子进程开始读取文件后取消。"""
        event = asyncio.Event()
        task = asyncio.create_task(reverse.reverse_image(photo()[1], Counter().update, event.is_set))
        await asyncio.sleep(0.06)
        if mode == 'task':
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            if mode == 'cancel':
                event.set()
            assert (await task)[2] == ('cancelled' if mode == 'cancel' else 'error')

    asyncio.run(stop())
    assert not list(tmp_path.glob('jac-reverse-*'))


def test_repeated_cancel_waits_for_worker_pipes_and_profile(monkeypatch, tmp_path):
    """慢进程忽略 SIGTERM，轮询连续取消也要等待强制终止、管道回收及配置目录清理。"""
    dummy_worker(monkeypatch, tmp_path)
    (tmp_path / 'worker.py').write_text(
        'import pathlib, signal, sys, time\n'
        'signal.signal(signal.SIGTERM, signal.SIG_IGN)\n'
        'sys.stdin.buffer.read()\n'
        'pathlib.Path(__file__).with_name("ready").touch()\n'
        'time.sleep(5)\n'
    )
    monkeypatch.setattr(reverse, '_STOP_TIMEOUT', 0.24)
    spawn, offload = asyncio.create_subprocess_exec, asyncio.to_thread
    children = []

    async def launch(*args, **kwargs):
        """保留本测试独占的子进程对象，避免断言失败时遗留进程。"""
        child = await spawn(*args, **kwargs)
        children.append(child)
        return child

    async def exercise():
        """在回收进程及回收目录的两个窗口分别重复发取消信号。"""
        cleaning = asyncio.Event()
        release = asyncio.Event()

        async def delay_cleanup(callback):
            """在目录清理完成之前留出一个可控的取消窗口。"""
            cleaning.set()
            await release.wait()
            return await offload(callback)

        monkeypatch.setattr(asyncio, 'create_subprocess_exec', launch)
        monkeypatch.setattr(asyncio, 'to_thread', delay_cleanup)
        baseline = asyncio.all_tasks()
        task = asyncio.create_task(reverse.reverse_image(photo()[1], Counter().update, lambda: False))
        try:
            async with asyncio.timeout(3):
                while not (tmp_path / 'ready').is_file():
                    await asyncio.sleep(0.01)
                while not cleaning.is_set():
                    task.cancel()
                    await asyncio.sleep(0.05)
                assert children[0].returncode == -signal.SIGKILL
                task.cancel()
                await asyncio.sleep(0.02)
                assert not task.done() and list(tmp_path.glob('jac-reverse-*'))
                release.set()
                with pytest.raises(asyncio.CancelledError):
                    await task
                assert not list(tmp_path.glob('jac-reverse-*'))
                assert not (asyncio.all_tasks() - baseline)
        finally:
            release.set()
            for child in children:
                if child.returncode is None:
                    child.kill()
                await child.wait()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(exercise())
