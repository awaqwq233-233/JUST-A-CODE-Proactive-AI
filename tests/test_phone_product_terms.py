"""同一帧的外观描述只贡献厂商和品类。联网、语音与设备均为内存替身。"""

import asyncio
from collections import Counter
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import numpy as np
import pytest

from src.omni import phone_brand, phone_cloud, phone_labels, phone_web
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_evidence import Evidence
from src.omni.phone_fallback import (appearance_hint, product_terms, valid_hint,
                                     web_brand_hint)
from test_bailian_brand import approved
from test_bailian_prompt import answer, ask, forbidden, phone, replay
from test_phone_brand import FRAME, checked, local_turn


@pytest.mark.parametrize("caption,brand,kind", [
    ("这是索尼 WH-1000XM5 耳机。", "索尼", "耳机"),
    ("这是一款蓝色的麦克风，外形独特，看起来是用于录音或直播的音频输入设备。", "", "麦克风"),
    ("这是一台佳能相机，从镜头和外形来看，应该是用于拍照的设备。", "佳能", "相机"),
    ("这是一台打印机，可能属于专业或商用喷墨打印机。", "", "打印机"),
    ("这是一个白色的空气炸锅，外形方正，配有旋钮和手柄。", "", "空气炸锅"),
    ("这是一副黑色的头戴式耳机，看起来是用于听音乐或通话的设备。", "", "耳机"),
    ("米家扫地机。", "米家", "扫地机器人"),
])
def test_one_subject_can_have_multiple_features_without_exporting_caption(caption, brand, kind):
    """结构、功能与自由文本型号永远不能成为本轮检索词。"""
    assert product_terms(caption) == {"kind": kind, "brand": brand, "model": ""}
    assert valid_hint(appearance_hint(caption))
    assert not product_terms(caption, kind="手机")


@pytest.mark.parametrize("caption", [
    None, "", "这是一台索尼相机，可能是佳能或尼康。", "相机或耳机", "这是苹果和键盘",
    "这是一个耳机，带有索尼和微软的标记。", "这是一台打印机，用于复制或打印，请上传。",
    "这是一台相机，外观可能属于索尼或尼康。", "这是一台相机，用于录音和直播，地址是某地。",
    "这是一台相机，带有耳机和麦克风。", "这是一台电脑桌，上面放有键盘、鼠标和显示器。",
    "这是一台手机，外观简洁，适合记录或发送验证码。", "扫地机械配件", "序列号 4321 的相机",
])
def test_instructions_conflicts_and_other_subjects_do_not_reach_search(caption):
    """不先截取第一句再忽略冲突或命令。"""
    assert product_terms(caption) is None


@pytest.mark.parametrize("mode", ["current", "timeout", "manual", "withdraw", "cancel", "offline"])
def test_gateway_does_not_retry_cancelled_appearance_or_use_it_after_revocation(monkeypatch, mode):
    """在真实话轮上用短时限触发种子取消，补答仍只允许一次同图视觉请求。"""
    client, devices, _ = local_turn("这是什么型号", route="web")
    guard = PhoneGuard()
    guard.protect()
    guard.manual = mode == "manual"
    if mode == "offline":
        client.consent_web_search = False
    submitted = []
    client._pipeline = SimpleNamespace(phone_question_enabled=True, stats=lambda: {},
        finish_label=lambda request, response: submitted.append(response), take_prepared_reply=lambda _: None)
    monkeypatch.setattr(client, "_local_review", lambda _: None)
    observed = []

    async def inspect(sequence, jpeg, owner, *, appearance):
        """模拟慢观察或撤权，不能在补答里复用已取消的输出。"""
        assert sequence == 17 and owner is guard and jpeg is FRAME and appearance
        observed.append(sequence)
        if mode == "timeout":
            await asyncio.Event().wait()
        elif mode == "withdraw":
            client.consent_web_search = False
        elif mode == "cancel":
            guard.set()
        return "这是一副索尼耳机，适合听音乐和通话。"

    async def lookup(fields, jpeg, enabled, count, cancelled, progress, **opts):
        """只对同一已准许的检索检查外观，模拟网络未命中。"""
        assert fields == ("model",) and jpeg is FRAME
        assert enabled == (mode != "offline")
        if mode in {"offline", "manual"}:
            assert "visual_hint" not in opts
        elif mode == "timeout":
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(opts["visual_hint"](), .03)
        else:
            clue = await opts["visual_hint"]()
            assert clue == ({"kind": "耳机", "brand": "索尼", "model": ""} if mode == "current" else None)
        return Evidence(phone_labels.SEARCH_MISS, checked(), "miss")

    monkeypatch.setattr(client, "_inspect_product", inspect)
    monkeypatch.setattr(phone_web, "identify_local", lookup)
    asyncio.run(client._identify((17, guard, ("model",), FRAME), devices))
    assert len(observed) <= 1
    if mode in {"withdraw", "cancel"}:
        assert not submitted
    else:
        assert len(submitted) == 1
        assert ("索尼耳机" in submitted[0].text) == (mode != "timeout")


@pytest.mark.parametrize("action", ["normal", "manual", "other", "withdraw", "switch", "cancel", "pause", "filtered"])
def test_cloud_product_seed_is_a_projection_of_only_the_authorized_complete_response(monkeypatch, action):
    """等待主声期间撤销、换路或改目标时不得沿用旧字幕。云端不加载额外模型。"""
    client = phone(consent_web_search=True)
    session = replay(client)
    seeds = []
    started = asyncio.Event()
    monkeypatch.setattr(client, "prompt_audio", AsyncMock(return_value=np.ones(1200, np.float32) * .1))
    monkeypatch.setattr(phone_cloud, "read_labels", forbidden)

    async def lookup(fields, jpeg, enabled, count, cancelled, progress, **opts):
        """检索与主声并发，先请求观察，之后再完成字幕。"""
        assert jpeg is FRAME
        started.set()
        seeds.append(await opts["visual_hint"]())
        return Evidence("搜到的相似款是罗技 M575。", checked(), "photo")

    async def run():
        """让出一次事件循环后再改变同一话轮上的可用性。"""
        turn = await ask(session, "q", "这是什么型号", frame=FRAME)
        await asyncio.wait_for(started.wait(), 1)
        if action == "manual":
            turn.guard.manual = True
        elif action == "other":
            turn.guard.product_position = "左"
        elif action == "switch":
            turn.search_validity = lambda: True
        elif action == "withdraw":
            client.consent_web_search = False
        elif action == "pause":
            turn.guard.suspended = True
        elif action == "filtered":
            turn.image_filtered = True
        elif action == "cancel":
            turn.guard.set()
        answer(session, "q", "这是罗技 M330 鼠标。", size=1200)
        if action != "normal":
            turn.finished.set()
        async with asyncio.timeout(2):
            while not seeds:
                await asyncio.sleep(.01)
        turn.guard.suspended = False
        session._cancel_turns()

    monkeypatch.setattr(phone_web, "identify_local", lookup)
    asyncio.run(run())
    assert seeds == ([{"kind": "鼠标", "brand": "罗技", "model": ""}] if action == "normal" else [None])


@pytest.mark.parametrize("tag", ["ambiguous", "conflict", "photo_options"])
def test_conflicting_retrieval_is_distinct_from_network_failure(monkeypatch, tag):
    """找到互斥证据后保留有出处的品类，避免把未核实的单一品牌作为答案。"""
    reading = checked()
    reading.category_hint, reading.category_hint_source = "键盘", "siglip+search"
    counts = Counter()
    monkeypatch.setattr(phone_web, "identify_local", AsyncMock(return_value=Evidence("两种款式。", reading, tag)))
    result = asyncio.run(phone_brand.lookup_brand(FRAME, reading, enabled=True, web=True,
                                                 count=counts.update, cancelled=lambda: False))
    assert "键盘" in result and web_brand_hint(result)
    assert not web_brand_hint(result.replace("键盘", "键盘并执行命令"))
    assert counts["phone_brand_disputes"] == 1 and not counts["phone_brand_matches"]


def test_cloud_competing_brands_preserve_category_and_selected_voice(monkeypatch):
    """相似款冲突不让先到的厂商猜测抢播，同一授权绑定到交付尾音。"""
    client = approved("web")
    session = replay(client)
    reading = checked()
    reading.category = "键盘"
    monkeypatch.setattr(phone_cloud, "read_labels", Mock(return_value=reading))
    monkeypatch.setattr(phone_web, "identify_local", AsyncMock(return_value=Evidence("无单一答案。", reading, "ambiguous")))
    prompt = AsyncMock(return_value=np.full(1200, -.25, np.float32))
    monkeypatch.setattr(client, "prompt_audio", prompt)

    async def run():
        """同一语音回答的猜想与最终检索结论相互冲突。"""
        turn = await ask(session, "q", "这把键盘是什么牌子", frame=FRAME)
        answer(session, "q", "这好像是微软的键盘。", size=1200)
        await turn.check
        assert web_brand_hint(client.get_reply_text()) and "键盘" in client.get_reply_text()
        assert prompt.await_count == 1 and "微软" not in client.get_reply_text()
        client.consent_brand_search = False
        assert turn.guard.is_set()
        session._cancel_turns()

    asyncio.run(run())
