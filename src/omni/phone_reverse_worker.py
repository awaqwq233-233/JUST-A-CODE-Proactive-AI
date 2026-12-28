"""仅为单次查型号加载百度识图官方网页，所有页面文字都视为不可信的候选证据。"""
import asyncio
import json
from pathlib import Path
import re
import signal
import sys
from urllib.parse import urlsplit

_URL = 'https://graph.baidu.com/pcpage/index?tpl_from=pc'
_GRAPH = 'graph.baidu.com'
_STATIC = frozenset({
    'mms-static.cdn.bcebos.com', 'mms-graph.cdn.bcebos.com', 's1.bdstatic.com',
    'psstatic.cdn.bcebos.com', 'wappass.baidu.com', 'dlswbr.baidu.com', 'miaowu.baidu.com',
})
_HOSTS = _STATIC | {_GRAPH, 'miao.baidu.com'}
_CHALLENGE = re.compile(r'安全验证|请完成验证|请登录后|请先登录|验证码|访问过于频繁|访问异常|人机验证|拖动滑块|captcha', re.I)
_RESULT = re.compile(r'^https://graph\.baidu\.com/s(?:\?|$)')
_MAX_IMAGE = 256 * 1024
_HEADER = bytes.fromhex('ffd8ffe000104a46494600010100000100010000')
# 仅读取页面上可见的候选词和原始出处标题，不访问图源、商店、缩略图和其他链接。
_EXTRACT = """() => {
  const text = (e, length) => e && e.getClientRects().length ? e.innerText.trim().slice(0,length) : '';
  const rows = [];
  for (const a of document.querySelectorAll('.graph-same-list-item a[href]')) {
    const title = text(a.querySelector('.graph-same-list-title'), 180);
    if (title && !a.username && !a.password) rows.push({title, url: a.origin + '/'});
    if (rows.length === 12) break;
  }
  return [text(document.querySelector('.graph-guess-word'), 90), rows];
}"""


def valid_crop(jpeg):
    """只放行 cloud_crop 的 512×416 基线 JFIF。拒绝附加元数据、夹带第二张图或原始相机帧。"""
    if (not isinstance(jpeg, bytes) or not 0 < len(jpeg) <= _MAX_IMAGE
            or not jpeg.startswith(_HEADER) or not jpeg.endswith(b'\xff\xd9')):
        return False
    pos = len(_HEADER)
    for marker in (0xdb, 0xdb, 0xc0, 0xc4, 0xc4, 0xc4, 0xc4, 0xda):
        if jpeg[pos:pos+2] != bytes((0xff, marker)):
            return False
        size = int.from_bytes(jpeg[pos+2:pos+4], 'big')
        if size < 2 or pos + size + 2 >= len(jpeg) - 2:
            return False
        if marker == 0xc0 and jpeg[pos+4:pos+10] != b'\x08\x01\xa0\x02\x00\x03':
            return False
        pos += size + 2
    return not re.search(rb'\xff[^\x00]', jpeg[pos:-2])


def permitted(url, method, kind):
    """按公开上传表单、页面与脚本区分来源，拒绝任意地址、弹窗和第三方加载。"""
    if not isinstance(url, str) or len(url) > 8192 or re.search(r'[\x00-\x20\\]', url):
        return False
    try:
        parts = urlsplit(url)
        if parts.scheme != 'https' or parts.netloc not in _HOSTS:
            return False
        if parts.netloc == _GRAPH:
            if method == 'POST':
                return parts.path == '/upload' and kind in ('xhr', 'fetch')
            return method == 'GET' and kind == 'document' and (url == _URL or parts.path == '/s')
        if parts.netloc == 'miao.baidu.com':
            return method in ('POST', 'OPTIONS') and parts.path == '/abdr'
        return method == 'GET' and kind in ('script', 'stylesheet', 'font')
    except ValueError:
        return False


class _Guard:
    """单个无痕页的一次性上传额度。搜索结果永不参与下一次导航。"""

    def __init__(self):
        """隔离同一进程内不同查询的状态。"""
        self.ready = self.uploaded = self.blocked = False
        self.requests = 0

    async def route(self, route):
        """拦截不相关资源，只允许官网自己的第一次文件提交。"""
        req = route.request
        allowed = not self.blocked and permitted(req.url, req.method, req.resource_type)
        if allowed:
            self.requests += 1
            allowed = self.requests <= 64
        if allowed and req.method == 'POST':
            if urlsplit(req.url).netloc == _GRAPH:
                allowed = self.ready and not self.uploaded
                if allowed:
                    self.uploaded = True
            else:
                # 只保留官网初始化的校验请求，不向静态资源或校验服务提交文件。
                content_type = req.headers.get('content-type', '').lower()
                allowed = ('multipart' not in content_type and 'image/' not in content_type and
                           len(req.post_data_buffer or b'') <= 32768)
        if not allowed and req.resource_type == 'document':
            self.blocked = True
        if not allowed:
            await route.abort()
        else:
            await route.continue_()

    def response(self, response):
        """响应需要验证、登录或限流时停止后继网络请求。"""
        if response.status in (401, 403, 429):
            self.blocked = True

    async def checked(self, page):
        """只识别需人工操作的页面，不点验证按钮，不处理验证码。"""
        if not self.blocked:
            self.blocked = (bool(_CHALLENGE.search(await page.title()))
                            or await page.get_by_text(_CHALLENGE).first.is_visible())
        return self.blocked


async def _upload_status(response):
    """只取回执的验证、错误状态，跳转太快而旧页面被回收时以官网实际结果页为准。"""
    if response.status in (401, 403, 429):
        return 'blocked'
    if not response.ok:
        return 'error'
    try:
        payload = await response.json()
    except Exception:
        return None
    if isinstance(payload, dict) and payload.get('status') not in (None, 0, '0'):
        if payload.get('status') in (1009, '1009') or _CHALLENGE.search(str(payload.get('msg'))):
            return 'blocked'
        return 'error'
    return None


async def query(page, guard, jpeg):
    """通过官网相机控件选择内存文件，等到图源呈现或网站明确拒绝。"""
    await page.goto(_URL, wait_until='domcontentloaded')
    if await guard.checked(page):
        return '', [], 'blocked'
    await page.locator('.graph-d20-search-wrapper-camera').click()
    picker = page.locator('input.general-upload-file')
    await picker.wait_for(state='visible')
    if await guard.checked(page):
        return '', [], 'blocked'
    async with page.expect_response(re.compile(r'^https://graph\.baidu\.com/upload(?:\?|$)')) as receipt:
        guard.ready = True
        await picker.set_input_files({'name': 'photo.jpg', 'mimeType': 'image/jpeg', 'buffer': jpeg})
    status = await _upload_status(await receipt.value)
    if guard.blocked:
        return '', [], 'blocked'
    if status:
        return '', [], status
    # 上传成功后由官网进入图源页，不读取或重放上传回执中的签名跳转链接。
    await page.wait_for_url(_RESULT, wait_until='domcontentloaded')
    for _ in range(16):
        if await guard.checked(page):
            return '', [], 'blocked'
        if await page.locator('.graph-same-list-title').count():
            break
        await asyncio.sleep(0.1)
    if not guard.uploaded or guard.blocked or not _RESULT.match(page.url):
        return '', [], 'blocked'
    summary, rows = await page.evaluate(_EXTRACT)
    return summary, rows, 'ok' if summary or rows else 'miss'


async def search(jpeg, channel):
    """运行单次不持久化的浏览器，拒绝来自系统代理、登录态、插件与下载的副作用。"""
    from playwright.async_api import async_playwright
    guard = _Guard()
    rules = 'MAP * ~NOTFOUND, ' + ', '.join('EXCLUDE ' + h for h in sorted(_HOSTS))
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            channel=channel, headless=True, chromium_sandbox=True, timeout=4000,
            args=['--no-proxy-server', '--disable-quic', '--host-resolver-rules=' + rules],
        )
        page = None
        try:
            ctx = await browser.new_context(accept_downloads=False, service_workers='block', locale='zh-CN')
            ctx.set_default_timeout(3500)
            await ctx.route('**/*', guard.route)
            await ctx.route_web_socket('**/*', lambda socket: socket.close())
            page = await ctx.new_page()
            page.on('response', guard.response)
            async with asyncio.timeout(8):
                return await query(page, guard, jpeg)
        except Exception:
            # 导航失败、页面改版、挑战页等都不透出包含会话参数的异常。
            if page and not page.is_closed():
                try:
                    async with asyncio.timeout(0.3):
                        await guard.checked(page)
                except Exception:
                    pass
            return '', [], 'blocked' if guard.blocked else 'error'
        finally:
            await browser.close()


async def run(jpeg):
    """只读既有安装阶段指定的浏览器频道，取消时仍优先正常退出浏览器。"""
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    channel = json.loads(Path('.cache/actions/browser.json').read_text(encoding='utf-8'))['channel']
    if channel not in ('chrome', None):
        return '', [], 'missing'
    return await search(jpeg, channel)


def main():
    """图像与结果仅用匿名管道传输，错误信息不包含网址、图像和页面文本。"""
    jpeg = sys.stdin.buffer.read(_MAX_IMAGE + 1)
    if not valid_crop(jpeg):
        return '', [], 'error'
    try:
        return asyncio.run(run(jpeg))
    except (ImportError, FileNotFoundError, KeyError, ValueError):
        return '', [], 'missing'
    except asyncio.CancelledError:
        return '', [], 'cancelled'
    except Exception:
        return '', [], 'error'


if __name__ == '__main__':
    print(json.dumps(main(), ensure_ascii=False))
