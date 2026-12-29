"""固定检索与网页 DNS 的有界资源、失败恢复和公网校验回归，全程用内存替身。"""

import asyncio
from collections import Counter
import socket
import threading
import time

import httpx
import pytest

from src.tools import web_search as search


def records(*addresses):
    """保持系统 IPv4 流式解析返回结构，不进行实际网络连接。"""
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (addr, 443)) for addr in addresses]


@pytest.fixture
def resolver(monkeypatch):
    """各测试独占限额和地址表，确保先释放所有受控 DNS 线程再恢复全局状态。"""
    monkeypatch.setattr(search, "_DNS_PENDING", {})
    monkeypatch.setattr(search, "_DNS_CACHE", {})
    monkeypatch.setattr(search, "_DNS_TIMEOUT", .25)
    monkeypatch.setattr(search, "DNS_SLOTS", threading.BoundedSemaphore(4))
    monkeypatch.setattr(search, "_LATE_SLOTS", threading.BoundedSemaphore(4))
    monkeypatch.setattr(search, "_INDEX_SLOTS", threading.BoundedSemaphore(len(search._INDEX_HOSTS)))
    monkeypatch.setattr(search, "_IMAGE_SLOTS", threading.BoundedSemaphore(4))
    calls = Counter()
    gate = threading.Event()

    def setup(blocked=(), handler=None):
        """只阻塞指定主机，允许独立检查固定入口是否能继续解析。"""
        def lookup(host, port, family, type):
            """记录系统查询，并模拟超时、混合地址和故障恢复。"""
            assert family == socket.AF_INET and type == socket.SOCK_STREAM
            calls[host] += 1
            if host in blocked:
                gate.wait(4)
            if handler:
                return handler(host, calls[host])
            return records("93.184.216.34")

        monkeypatch.setattr(socket, "getaddrinfo", lookup)
        return gate, calls

    yield setup
    gate.set()
    deadline = time.monotonic() + 1
    while search._DNS_PENDING and time.monotonic() < deadline:
        time.sleep(.005)
    assert not search._DNS_PENDING


async def wait_for(condition):
    """仅等待已控制的线程握手，不假设线程在某个固定毫秒内启动。"""
    async with asyncio.timeout(1):
        while not condition():
            await asyncio.sleep(.002)


def test_saturated_pages_cannot_starve_search_images_or_weather(resolver):
    """连续第三方网页卡住时，普通搜索、图搜、缩略图和天气仍具有独立可用的解析。"""
    pages = [f"p{i}.example.org" for i in range(4)]
    gate, calls = resolver(pages)

    def respond(request):
        """HTTP 目标仍是公网站点核验得到的 IP，Host、TLS 与无凭证规则不变。"""
        assert request.url.host == "93.184.216.34"
        assert request.headers["host"] == request.extensions["sni_hostname"]
        assert "authorization" not in request.headers and "cookie" not in request.headers
        if request.url.path == "/search":
            return httpx.Response(200, text='<rss><channel><item><title>test</title>'
                                  '<link>https://example.com/ok</link></item></channel></rss>',
                                  headers={"Content-Type": "text/xml"})
        if request.url.path == "/images/search":
            return httpx.Response(200, text="images", headers={"Set-Cookie": "id=hidden", "Content-Type": "text/html"})
        return httpx.Response(200, content=b"\xff\xd8\xff\xd9", headers={"Content-Type": "image/jpeg"})

    async def run():
        """让旧查询先占满普通池，并与独立的入口请求并存。"""
        waiting = [asyncio.create_task(search.resolve_public(host, 443)) for host in pages]
        await wait_for(lambda: len(calls) == 4)
        for task in waiting:
            task.cancel()
        await asyncio.gather(*waiting, return_exceptions=True)
        assert len(search._DNS_PENDING) == 4
        client = search.WebSearchClient(transport=httpx.MockTransport(respond))
        async with client.image_batch() as batch:
            output = await asyncio.gather(
                client.rss_results("普通查询", "cn.bing.com"),
                batch.image_index("公共图片", "cn.bing.com"),
                batch.image_thumbnail("https://tse2.mm.bing.net/th?id=OIP.0123456789abcdef&pid=15.1"),
                search.resolve_public("www.bing.com", 443), search.resolve_public("api.open-meteo.com", 443),
            )
        assert output[0][0]["title"] == "test" and output[1] == b"images" and output[2].startswith(b"\xff\xd8")
        assert calls["cn.bing.com"] == 1 and calls["tse2.mm.bing.net"] == 1
        gate.set()
        await wait_for(lambda: not search._DNS_PENDING)
        assert await search.resolve_public("resumed.example.org", 443)

    asyncio.run(run())


def test_timed_out_workers_have_bounded_replacements(resolver, monkeypatch):
    """卡住的系统调用不提前放回名额，超时后只允许等量且有上限的替补。"""
    monkeypatch.setattr(search, "_DNS_TIMEOUT", .09)
    pages = [f"slow{i}.example.org" for i in range(10)]
    gate, calls = resolver(pages)

    async def run():
        """两批各四个解析实际未返回，第三批不能再创建系统线程。"""
        for start in (0, 4):
            results = await asyncio.gather(*(search.resolve_public(host, 443) for host in pages[start:start+4]),
                                            return_exceptions=True)
            assert all(isinstance(error, search.SearchError) and "超时" in str(error) for error in results)
        with pytest.raises(search.SearchError, match="繁忙"):
            await search.resolve_public(pages[8], 443)
        assert not calls[pages[8]] and len(search._DNS_PENDING) == 8
        assert await search.resolve_public("ts4.mm.bing.net", 443)
        assert await search.resolve_public("cn.bing.com", 443)
        gate.set()
        await wait_for(lambda: not search._DNS_PENDING)
        assert await search.resolve_public(pages[8], 443)
        assert (pages[8], 443) not in search._DNS_CACHE

    asyncio.run(run())


@pytest.mark.parametrize("host,port", [
    ("www.bing.com", 80), ("www.bing.com.example.org", 443), ("tse5.mm.bing.net", 443),
    ("tse1.mm.bing.net.example.org", 443), ("api.met.no.example.org", 443), ("example.org", 443),
])
def test_only_fixed_https_endpoints_are_cached(resolver, host, port):
    """不向仿冒主机、未知分片及 HTTP 端口借用固定名额或跨请求复用结果。"""
    _, calls = resolver()
    assert search._dns_slots(host, port) is search.DNS_SLOTS
    for _ in range(2):
        assert asyncio.run(search.resolve_public(host, port)) == ["93.184.216.34"]
    assert calls[host] == 2 and not search._DNS_CACHE


def test_one_waiter_cancelled_and_other_keeps_its_resolution(resolver):
    """并发同域合并，取消单个等待者不会令另一个请求得到损坏或空白地址。"""
    host = "cn.bing.com"
    gate, calls = resolver([host])

    async def run():
        """相同 DNS 记录先后由不同等待者取得，列表修改不会污染共享缓存。"""
        first = asyncio.create_task(search.resolve_public(host, 443))
        second = asyncio.create_task(search.resolve_public(host, 443))
        await wait_for(lambda: calls[host])
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        gate.set()
        addresses = await second
        addresses[0] = "127.0.0.1"

    asyncio.run(run())
    assert asyncio.run(search.resolve_public(host, 443)) == ["93.184.216.34"]
    assert calls[host] == 1


@pytest.mark.parametrize("unsafe", ["127.0.0.1", "192.168.0.1", "169.254.169.254", "224.0.0.1", "::1", "bad"])
def test_fixed_hosts_still_reject_mixed_dns_after_ttl(resolver, unsafe):
    """缓存期后重新核验所有地址，拒绝混合私网和错误响应，再次恢复时可以重试。"""
    def handler(host, nth):
        """依次返回正常结果、混合结果、临时错误和新公网地址。"""
        if nth == 2:
            return records("93.184.216.34", unsafe)
        if nth == 3:
            raise socket.gaierror("temporary failure")
        return records("93.184.216.34" if nth == 1 else "8.8.8.8")

    _, calls = resolver(handler=handler)
    host = "www.bing.com"
    assert asyncio.run(search.resolve_public(host, 443)) == ["93.184.216.34"]
    search._DNS_CACHE[(host, 443)].expires = 0
    for _ in range(2):
        with pytest.raises(search.SearchError):
            asyncio.run(search.resolve_public(host, 443))
    assert asyncio.run(search.resolve_public(host, 443)) == ["8.8.8.8"] and calls[host] == 4


def test_connect_failure_evicts_only_the_failing_endpoint(resolver):
    """网络切换导致固定 IP 不可达时，下一个请求重解该主机，其他域名仍用各自结果。"""
    def handler(host, nth):
        """第二次解析模拟新网络的另一地址。"""
        return records("93.184.216.34" if nth == 1 else "8.8.8.8")

    def respond(request):
        """首次连接失败，第二次必须使用重验得到的 IP。"""
        if request.url.host == "93.184.216.34":
            raise httpx.ConnectTimeout("failed")
        assert request.url.host == "8.8.8.8" and request.headers["host"] == "cn.bing.com"
        return httpx.Response(200, text="ok", headers={"Content-Type": "text/html"})

    _, calls = resolver(handler=handler)
    client = search.WebSearchClient(transport=httpx.MockTransport(respond))
    asyncio.run(search.resolve_public("www.bing.com", 443))
    with pytest.raises(search.SearchError):
        asyncio.run(client.image_index("图片", "cn.bing.com"))
    assert asyncio.run(client.image_index("图片", "cn.bing.com")) == b"ok"
    assert asyncio.run(search.resolve_public("www.bing.com", 443)) == ["93.184.216.34"]
    assert calls == {"cn.bing.com": 2, "www.bing.com": 1}


def test_late_lookup_is_not_cached_and_can_retry(resolver, monkeypatch):
    """已经超时的系统调用返回时释放工作名额，不再将旧地址提供给后续检索。"""
    host = "cn.bing.com"
    gate, calls = resolver([host])
    monkeypatch.setattr(search, "_DNS_TIMEOUT", .07)

    async def run():
        """验证及时结束等待、实际返回后允许重试、第二次正常缓存。"""
        with pytest.raises(search.SearchError, match="超时"):
            await search.resolve_public(host, 443)
        gate.set()
        await wait_for(lambda: not search._DNS_PENDING)
        assert not search._DNS_CACHE
        assert await search.resolve_public(host, 443) == ["93.184.216.34"]
        assert calls[host] == 2

    asyncio.run(run())


def test_thread_start_failure_releases_slot(resolver, monkeypatch):
    """系统拒绝创建线程时原子撤销在途记录，入口仍可重试。"""
    _, calls = resolver()
    host = "api.met.no"

    def blocked(worker):
        """只阻断联网 DNS 守护线程的创建。"""
        assert worker.name == "jac-search-dns"
        raise RuntimeError("no threads")

    with monkeypatch.context() as edit:
        edit.setattr(threading.Thread, "start", blocked)
        with pytest.raises(search.SearchError, match="解析失败"):
            asyncio.run(search.resolve_public(host, 443))
    assert not search._DNS_PENDING and not search._DNS_CACHE
    assert asyncio.run(search.resolve_public(host, 443)) and calls[host] == 1


def test_saturated_thumbnails_cannot_starve_index(resolver):
    """四个图片分片全卡住时，文字搜索和原始图片索引仍能各自取得地址。"""
    blocked = [f"tse{i}.mm.bing.net" for i in range(1, 5)]
    gate, calls = resolver(blocked)

    async def run():
        """所有分片实际开始解析后才请求搜索入口。"""
        tasks = [asyncio.create_task(search.resolve_public(host, 443)) for host in blocked]
        await wait_for(lambda: len(calls) == 4)
        assert await search.resolve_public("cn.bing.com", 443)
        assert await search.resolve_public("www.bing.com", 443)
        gate.set()
        assert all(await asyncio.gather(*tasks))

    asyncio.run(run())
