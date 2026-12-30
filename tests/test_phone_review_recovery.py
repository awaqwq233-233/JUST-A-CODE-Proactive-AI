"""一次慢图不能让相邻的新问题跳过复核。只用本机桩，无需真实图片、等待或模型。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from src.omni import phone_review as review


JPEG = b"\xff\xd8" + b"anonymous image" * 4 + b"\xff\xd9"
GOOD = SimpleNamespace(content="一张凳子。", tool_calls=[])


def _probe(monkeypatch, replies, loaded=review.VISION_MODEL):
    """隔离墙钟和异步时钟。每次复核必须独立核对当前实例，禁止从前一题重用输出。"""
    now = SimpleNamespace(time=105.0)
    monkeypatch.setattr(review, "time", SimpleNamespace(monotonic=lambda: now.time))
    client = SimpleNamespace(require_loaded_model=Mock(return_value=loaded), acomplete=AsyncMock(side_effect=replies))
    return now, review.LocalReview("", client=client, dedicated=True)


def _inspect(reader, text="还剩几张凳子？"):
    """模拟用户完成一条新的独立提问。"""
    return asyncio.run(reader.inspect(JPEG, text, lambda: False))


@pytest.mark.parametrize("fault", [TimeoutError(), review.BrainError(), ValueError(), OSError()])
def test_one_failure_must_not_skip_the_next_question(monkeypatch, fault):
    """慢帧、格式错误和单次回环故障都只影响本题，没有重复询问和积压。"""
    now, reader = _probe(monkeypatch, [fault, GOOD, fault, GOOD])
    for _ in range(2):
        assert not _inspect(reader, "箱子里面能看见什么")
        assert not reader.busy and reader.next_attempt <= now.time
        assert _inspect(reader) == GOOD.content
    assert reader.client.require_loaded_model.call_count == reader.client.acomplete.await_count == 4
    assert "箱子" not in str(reader.client.acomplete.await_args)


def test_interruption_does_not_consume_retry_budget(monkeypatch):
    """即便暂停状态刚解除，客户端取消异常也不能把后来的新问题当作连续故障。"""
    _, reader = _probe(monkeypatch, [review.BrainCancelled(), TimeoutError(), GOOD])
    assert not _inspect(reader) and not _inspect(reader)
    assert _inspect(reader) == GOOD.content


def test_consecutive_errors_back_off_and_recover(monkeypatch):
    """连续失败时暂缓频繁连回环，成功后重置次数。"""
    now, reader = _probe(monkeypatch, [TimeoutError(), TimeoutError(), TimeoutError(), GOOD, TimeoutError(), GOOD])
    assert not _inspect(reader) and not _inspect(reader)
    assert reader.next_attempt == now.time + 3
    assert not _inspect(reader)
    assert reader.client.acomplete.await_count == 2
    now.time += 3
    assert not _inspect(reader)
    assert reader.next_attempt == now.time + 12
    assert not _inspect(reader)
    assert reader.client.acomplete.await_count == 3
    now.time += 12
    assert _inspect(reader) == GOOD.content
    assert not _inspect(reader)
    assert _inspect(reader) == GOOD.content


def test_missing_service_is_not_a_slow_answer(monkeypatch):
    """回环服务未就绪时仍按原限频，探测恢复前不传原帧。"""
    now, reader = _probe(monkeypatch, [GOOD])
    reader.client.require_loaded_model.side_effect = [review.BrainError(), review.VISION_MODEL]
    assert not _inspect(reader)
    assert reader.next_attempt == now.time + 12
    now.time += 9
    assert not _inspect(reader)
    reader.client.acomplete.assert_not_awaited()
    now.time += 3
    assert _inspect(reader) == GOOD.content
