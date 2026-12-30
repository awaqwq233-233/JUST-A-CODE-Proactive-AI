"""手机两路同物部件问答。画面、原声、原厂目录、任务调度器均为合成输入。"""

import asyncio
from collections import OrderedDict
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import cv2
import numpy as np
import pytest

from src.brain.model_config import MODEL
from src.omni import bailian_client, bailian_prompt, phone_cloud, phone_specs, phone_web
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_evidence import Evidence
from src.omni.phone_labels import LabelReading
from src.omni.phone_product_followup import ProductTrail
from src.omni.phone_receipt import receipt, valid_cloud_line
from src.omni.phone_work import PhoneWork
from test_bailian import transcript
from test_bailian_prompt import Socket, answer, events, forbidden, hear, phone, replay
from test_bailian_work import begin
from test_phone_interrupt import decide, local_phone, render
from test_phone_product_question import _native_answer
from test_phone_specs import _client, _details, _html


_NAME = "iPhone 16 Pro"
_LABEL = "搜到的相似款是" + _NAME + "。"
_PART = "它的后盖是什么材质？"
_BODY = "采用融色玻璃背板设计，机身环绕弧形边沿钛金属边框"


def _photo(change=0):
    """纵横条纹代表明显不同的物品，编码质量不同代表同景重复压缩。"""
    frame = np.full((480, 640, 3), (183, 228, 192), np.uint8)
    for i in range(5):
        offset = 150 + 36 * i
        if change == 2:
            frame[offset:offset + 16, 125:510] = (92, 34, 37)
        else:
            frame[100:390, offset:offset + 16] = (51, 74, 84)
    return cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 84 if change == 1 else 92])[1].tobytes()


class _Session:
    """两路均走正式最终转写入口、任务许可、型号来源、生成请求和交付保护。"""

    def __init__(self, monkeypatch, cloud, *, body=_BODY, jobs=False):
        """替换所有产生外部调用的边界，不替换转写之后的分类、页面解析或来源签发。"""
        self.cloud, self.index, self.events, self.web = cloud, 0, [], []
        self.frame = _photo()
        self.manager = SimpleNamespace(submit=Mock(return_value="f" * 32))
        host = SimpleNamespace(brain_model=MODEL, start_tasks=lambda: self.manager, take_phone_inputs=forbidden)
        self.work = PhoneWork(host, cloud_voice=cloud) if jobs else None
        self.prompt = AsyncMock(return_value=np.full(1200, -.5, np.float32))
        if cloud:
            self.client = phone(consent_reverse_search=True, phone_work_factory=(lambda: self.work) if jobs else None)
            monkeypatch.setattr(self.client, "prompt_audio", self.prompt)
            self.pipe = replay(self.client)
            self.route = "consent_reverse_search"
        else:
            self.client, self.pipe, self.devices = local_phone(web=True)
            self.client._remaining_inputs = 45
            self.pipe.frame_at = lambda stamp: self.frame
            self.pipe.frame_permissions = self.client._frame_permissions
            self.pipe.phone_work = self.work
            if jobs:
                self.client.phone_work_factory = self.client._initial_work_factory = lambda: self.work
            self.route = "consent_web_search"
            monkeypatch.setattr(self.client, "_inspect_product", AsyncMock(return_value="背面看起来像玻璃。"))
            monkeypatch.setattr(self.client._native, "lookup", lambda _: None)
        self.trail = self.pipe.playback_history.products
        self.search = AsyncMock(return_value=Evidence(_LABEL, LabelReading("unclear"), "photo"))
        monkeypatch.setattr(phone_web, "identify_local", self.search)
        monkeypatch.setattr(phone_cloud, "identify", forbidden)
        monkeypatch.setattr(self.client.callbacks, "on_task_event",
                            lambda state, detail: self.events.append((state, detail)))
        document = _html(_details(_NAME + " Max", "采用陶瓷背板设计") + _details(_NAME, body))
        client = _client(document, self.web)
        monkeypatch.setattr(phone_specs, "WebSearchClient", lambda: client)
        monkeypatch.setattr(phone_specs, "_CACHE", OrderedDict())
        self.lookup = AsyncMock(wraps=phone_specs.lookup)
        monkeypatch.setattr(phone_specs, "lookup", self.lookup)

    async def say(self, words, *, early=True):
        """模拟过早或过迟的主声答复。核对取证线上模型猜的材质不能先于检索结果进入耳机。"""
        self.index += 1
        if self.cloud:
            item = f"turn-{self.index}"
            turn = await begin(self.pipe, item)
            turn.frame = self.frame
            self.guard = turn.guard
            if early:
                answer(self.pipe, item, "背面看起来像玻璃。", size=3600)
            self.pipe._transcription(transcript(item, words))
            if not early:
                answer(self.pipe, item, "背面看起来像玻璃。", size=3600)
            if turn.check:
                await turn.check
        else:
            decide(self.pipe, self.pipe._phone_started(), words)
            self.guard = self.pipe.response_guard
            self.client._poll_phone(self.devices)
            if self.client._phone_check:
                await self.client._phone_check
                self.client._poll_phone(self.devices)
        return self.guard

    def read(self):
        """从原生队列模拟回包，百炼则确认一次签发后的真实交付标记，拒绝混入未核准的原声。"""
        if self.cloud:
            line = self.prompt.await_args.args[0]
            assert bailian_prompt.permitted(line)
            if self.guard.product_followup:
                assert valid_cloud_line(line) and not bailian_prompt.permitted(str(line))
            np.testing.assert_array_equal(hear(self.pipe), -.5)
            assert not hear(self.pipe, 7200).any()
            return str(line)
        if self.guard.product_speech:
            return _native_answer(self.client, self.devices, self.guard).replace("十六", "16")
        speech = self.client._speech
        job = speech.next_input(True, 45)
        assert job and speech.active.cancellation is self.guard
        assert speech.text_delta(job["id"], job["text"])
        audio = np.full(24000, .25, np.float32)
        speech.audio(job["id"], audio)
        speech.event(dict(id=job["id"], state="completed", audio_samples=len(audio)))
        self.client._deliver_output("audio", audio, self.devices, self.guard, complete=True)
        np.testing.assert_array_equal(render(self.devices, len(audio)), audio)
        return job["text"]

    def close(self):
        """销毁连接及短时上下文。"""
        self.pipe._cancel_turns() if self.cloud else self.pipe.invalidate()


@pytest.mark.parametrize("cloud", [False, True])
@pytest.mark.parametrize("word", [_PART, "这个手机的背面是金属还是玻璃？", "帮我查查刚才那部手机的背板是什么做的",
                                  "请从官网查一下它的后盖是用什么做的？"])
def test_material_then_elliptical_frame_does_not_repeat_image(monkeypatch, cloud, word):
    """一轮型号和两轮材质实际只提交一次图片查询，第二个部件复用官方页且不复用第一个答案。"""
    async def run():
        """交替主声先到和晚到，画面重新压缩但主体不变。"""
        demo = _Session(monkeypatch, cloud)
        await demo.say("这个手机是什么型号")
        assert demo.read() == _LABEL
        assert demo.trail.follows(word) and not demo.trail.follows("那边框呢")
        assert not demo.trail.follows("它的背板是什么") and not demo.trail.follows("它的背面是什么颜色？")
        demo.frame = _photo(1)
        for text, part, detail in [(word, "后盖", "背板采用融色玻璃。"), ("那边框呢", "边框", "边框材质是钛金属。")]:
            guard = await demo.say(text, early=part == "边框")
            line = demo.read()
            assert line == "按刚才相似款" + _NAME + "的官方资料，" + detail
            assert phone_specs.checked(guard.product_spec, _NAME, part + "是什么材质")
            assert "http" not in line and "陶瓷" not in line
        assert demo.web == [("support.apple.com", "/zh-cn/108044")]
        assert [c.args for c in demo.lookup.await_args_list] == [(_NAME, "后盖是什么材质"), (_NAME, "边框是什么材质")]
        assert [d for s, d in demo.events if s == "visual_source"] == [
            {"answer": "原厂资料 · https://support.apple.com/zh-cn/108044"}] * 2
        demo.search.assert_awaited_once()
        demo.manager.submit.assert_not_called()
        demo.close()
        assert not demo.trail.follows(_PART)
    asyncio.run(run())


@pytest.mark.parametrize("cloud", [False, True])
@pytest.mark.parametrize("item", ["手柄", "耳机"])
def test_follow_the_hardware_and_only_answer_the_requested_part(monkeypatch, cloud, item):
    """多产品页、英文型号及品牌读法都必须先还原单款，再从匹配的原厂段落核实。"""
    async def run():
        """替换识图候选和模拟厂家页面，其他交付路径与手机一致。"""
        demo = _Session(monkeypatch, cloud)
        if item == "手柄":
            label = "搜到的相似款是Xbox Elite Wireless Controller Series 2。"
            name, question, part = "Xbox Elite Series 2", "这个手柄握把用的什么材料", "握把"
            heading = "XBOX Elite 无线控制器系列 2"
            document = _html("<p>环绕式硅胶握把</p><h2>其他商品</h2><p>尼龙握把</p>", heading, heading + " | XBOX")
            detail, url = "握把材质是硅胶。", "www.xbox.com"
        else:
            label = "搜到的相似款是索尼耳机，型号WH-1000XM5。"
            name, question, part = "索尼 耳机 WH-1000XM5", "它的耳罩材质是什么呢", "耳罩"
            heading = "舒适降噪LinkBuds S 双芯降噪旗舰WH-1000XM5"
            document = _html("<p>WH-1000XM5采用更新的外形，耳罩和头梁处的皮革选取了新设计的“柔软减压型皮革”材质，演示。</p>",
                             heading, heading + "——索尼2022耳机新品发布 为聆听生活带来更多选择")
            detail, url = "耳罩处用的是柔软减压型皮革。", "www.sony.com.cn"
        client = _client(document, demo.web)
        monkeypatch.setattr(phone_specs, "WebSearchClient", lambda: client)
        demo.search.return_value = Evidence(label, LabelReading("printed"), "model")
        await demo.say("这是什么型号")
        demo.read()
        assert demo.trail.follows(question) and not demo.trail.follows(_PART)
        guard = await demo.say(question)
        line = demo.read()
        assert "按刚才相似款" in line and line.endswith(detail)
        assert phone_specs.checked(guard.product_spec, name, part + "是什么材质")
        assert len(demo.web) == 1 and demo.web[0][0] == url
        demo.search.assert_awaited_once()
        demo.close()
    asyncio.run(run())


@pytest.mark.parametrize("cloud", [False, True])
@pytest.mark.parametrize("case", ["model", "part", "forged", "withdrawn"])
def test_only_correct_material_is_spoken_otherwise_research_needs_its_own_permission(monkeypatch, cloud, case):
    """错版、错部件、重建同文都不能冒充原厂凭据，原授权工厂被替换后也不准补查公共网页。"""
    async def run():
        """移除后续画面，确保无法沿用同帧观察。检索参数只允许规范型号和有限的部件词。"""
        from dataclasses import replace
        demo = _Session(monkeypatch, cloud, jobs=True)
        await demo.say("这是什么型号？")
        assert demo.read() == _LABEL
        demo.frame = None
        if case == "withdrawn":
            demo.client.phone_work_factory = lambda: demo.work

        async def unrelated(name, question, **kwargs):
            """向主链注入可独立通过校验但与本轮产品不相符的原始对象，或伪造的逐字段副本。"""
            assert name == _NAME and question == "后盖是什么材质"
            if case == "model":
                name += " Max"
            elif case == "part":
                question = "边框是什么材质"
            spec = await demo.lookup(name, question, **kwargs)
            assert phone_specs.checked(spec, name, question)
            return replace(spec) if case in {"forged", "withdrawn"} else spec

        monkeypatch.setattr(phone_specs, "lookup", unrelated)
        guard = await demo.say(_PART)
        line = demo.read()
        assert guard.product_spec is None and not any(k == "visual_source" for k, _ in demo.events)
        assert all(x not in line for x in ("钛金属", "玻璃", "陶瓷", "Max"))
        if case == "withdrawn":
            demo.manager.submit.assert_not_called()
            assert "还没核实后盖" in line
        else:
            assert guard.receipt_only and line == "我在后台继续查后盖的材质。"
            demo.manager.submit.assert_called_once()
            assert demo.manager.submit.call_args.args == ("上网查一下" + _NAME + " 后盖材质",)
        demo.close()
    asyncio.run(run())


@pytest.mark.parametrize("cloud", [False, True])
@pytest.mark.parametrize("correct", [False, True])
def test_current_appearance_answer_can_only_replace_missing_spec_for_the_same_part(monkeypatch, cloud, correct):
    """厂商缺字段且未启任务时，可以给出同图外观判断，不能把背板的回答当作前面板的材质。"""
    async def run():
        """主声只提到背面。后盖问句保留该轮音频，正面问句不能放行同一条音频。"""
        demo = _Session(monkeypatch, cloud, body="这款手机具有三个摄像头")
        await demo.say("这个手机是什么型号")
        assert demo.read() == _LABEL
        guard = await demo.say(_PART if correct else "它的前面板什么材质")
        assert guard.product_spec is None and not guard.receipt_only
        if cloud and correct:
            np.testing.assert_array_equal(hear(demo.pipe, 3600), .25)
            assert demo.prompt.await_count == 1 and not hear(demo.pipe, 7200).any()
        elif correct:
            assert demo.read() == "背面看起来像玻璃。"
        else:
            line = demo.read()
            assert "没核实正面" in line and "背面" not in line and "玻璃" not in line
        assert not any(s == "visual_source" for s, _ in demo.events)
        demo.manager.submit.assert_not_called()
        demo.close()
    asyncio.run(run())


@pytest.mark.parametrize("cloud", [False, True])
@pytest.mark.parametrize("jobs", [False, True])
def test_official_no_frame_field_names_separate_scope_and_falls_back_only_if_allowed(monkeypatch, cloud, jobs):
    """一体机身不能冒充边框。额外公开检索只用已核验的型号和指定部件，不能捎带转写、选中资料或照片。"""
    async def run():
        """走正式任务接单流程，在最终 submit 处截取参数，不连接任务模型。"""
        demo = _Session(monkeypatch, cloud, jobs=jobs, body="它采用铝金属一体成型设计，采用玻璃背板设计")
        await demo.say("这是什么型号？")
        assert demo.read() == _LABEL
        demo.frame = None
        guard = await demo.say("刚才那个手机的侧边框是什么材料？")
        line = demo.read()
        assert "机身采用铝金属一体成型设计。" in line and "边框的材质没有单独说明。" in line
        assert "边框材质是" not in line and "侧边框" not in line
        assert phone_specs.checked(guard.product_spec, _NAME, "机身是什么材质")
        assert not phone_specs.checked(guard.product_spec, _NAME, "边框是什么材质")
        assert demo.web == [("support.apple.com", "/zh-cn/108044")]
        if jobs:
            demo.manager.submit.assert_called_once()
            call = demo.manager.submit.call_args
            assert call.args == ("上网查一下" + _NAME + " 边框材质",)
            assert call.kwargs["inputs"] == {}
            source = call.kwargs["source"]
            assert source["query"] == _NAME + " 边框材质" and source["lookup"] and source["job"] == "web"
            assert not {"view_fact", "image", "audio", "subject"} & set(source)
            assert guard.receipt_only and "后台继续查" in line
        else:
            demo.manager.submit.assert_not_called()
            assert "后台" not in line
        demo.close()
    asyncio.run(run())


@pytest.mark.parametrize("cloud", [False, True])
@pytest.mark.parametrize("jobs", [False, True])
@pytest.mark.parametrize("case", ["frame", "expired", "revoked", "declined", "new", "changed", "quoted", "private"])
def test_followup_cannot_borrow_a_stale_or_withdrawn_product(monkeypatch, cloud, jobs, case):
    """换物、时间到期、撤权、转述、否定和复合动作均不允许查询老型号资料。"""
    async def run():
        """使用原会话保留的真实已交付记录，只改变本轮条件。"""
        demo = _Session(monkeypatch, cloud, jobs=jobs)
        await demo.say("这是哪款手机？")
        assert demo.read() == _LABEL
        phrase = _PART
        if case == "frame":
            demo.frame = _photo(2)
        elif case == "expired":
            from src.omni import phone_product_followup
            now = phone_product_followup.time.monotonic()
            monkeypatch.setattr(phone_product_followup, "time", SimpleNamespace(monotonic=lambda: now + 45.01))
        elif case == "revoked":
            setattr(demo.client, demo.route, False)
        else:
            phrase = {"declined": "不要联网，看一下它的后盖是什么材质",
                      "new": "换了一部手机，它的后盖是什么材质",
                      "changed": "这个手柄的外壳是什么材质",
                      "quoted": "他说它的后盖是什么材质",
                      "private": "它的后盖是什么材质，再念一下我的密码"}[case]
        await demo.say(phrase)
        if case == "revoked":
            setattr(demo.client, demo.route, True)
        if case in {"frame", "revoked", "expired", "new", "changed"}:
            assert not demo.trail.follows(_PART)
        demo.lookup.assert_not_awaited()
        assert not demo.web and not any(s == "visual_source" for s, _ in demo.events)
        demo.manager.submit.assert_not_called()
        demo.close()
    asyncio.run(run())


@pytest.mark.parametrize("cloud", [False, True])
@pytest.mark.parametrize("timing", ["lookup", "delivery"])
def test_revocation_between_request_and_playback_is_permanent(monkeypatch, cloud, timing):
    """查询或音频真正播放之前撤回最初的搜索授权，丢弃待交付短句。重新授权不能救回旧凭据。"""
    async def run():
        """把撤回动作放在验证通过后与出队前，测试声卡端的逐次判断。"""
        demo = _Session(monkeypatch, cloud, jobs=True)
        await demo.say("这是什么型号？")
        assert demo.read() == _LABEL
        query = demo.lookup
        if timing == "lookup":
            async def revoked(*args, **kwargs):
                """从模拟官网成功读到规格后撤回授权。"""
                data = await query(*args, **kwargs)
                assert phone_specs.checked(data, _NAME, "后盖是什么材质")
                setattr(demo.client, demo.route, False)
                return data
            monkeypatch.setattr(phone_specs, "lookup", revoked)
        guard = await demo.say(_PART)
        if timing == "delivery":
            setattr(demo.client, demo.route, False)
        assert guard.is_set()
        setattr(demo.client, demo.route, True)
        assert guard.is_set() and not demo.trail.follows(_PART)
        if cloud:
            assert not hear(demo.pipe, 4800).any()
        else:
            assert not demo.client._speech.next_input(True, 45)
            assert not render(demo.devices).any()
        if timing == "lookup":
            assert not any(s == "visual_source" for s, _ in demo.events)
        demo.manager.submit.assert_not_called()
        demo.close()
    asyncio.run(run())


@pytest.mark.parametrize("cloud", [False, True])
def test_previous_image_permission_still_required_for_generic_work_after_planning(monkeypatch, cloud):
    """已获受理计划也不能脱离上一轮的查图许可，普通任务不能把同物追问改道。"""
    async def run():
        """在模型识别和普通联网追问之间切换权限，重开权限不会让旧计划生效。"""
        demo = _Session(monkeypatch, cloud, jobs=True)
        await demo.say("查一下这手机是什么型号")
        assert demo.read() == _LABEL
        plan = demo.work.plan("那它多少钱")
        assert plan and plan.verified_prior and _NAME in plan.prior and plan.lookup
        setattr(demo.client, demo.route, False)
        assert (await demo.work.run(plan, PhoneGuard())).status == "failed"
        setattr(demo.client, demo.route, True)
        assert not demo.work.plan("那它多少钱")
        demo.manager.submit.assert_not_called()
        demo.close()
    asyncio.run(run())


@pytest.mark.parametrize("case", [
    "inactive", "unbound", "manual", "mismatch", "position", "nonvisual", "task", "delayed", "expired", "other",
    "conflict", "sensitive", "printed", "fake", "uncertain", "options", "hint", "suffix", "blank", "negative",
])
def test_only_the_independent_current_delivered_product_can_start_a_reference(case):
    """守卫、查图来源、候选和交付缺任一项，即使文本能单独通过口播检查也不能变成同物凭据。"""
    async def run():
        """分别破坏签发前提，绕过普通 UI 按钮和字幕直接注入假交付，保证旧凭据不可复活。"""
        trail = ProductTrail()
        guard = PhoneGuard()
        guard.topic = "search" if case != "nonvisual" else "visual"
        guard.manual = case == "manual"
        guard.product_position = "left" if case == "position" else ""
        guard.product_kind = "手表" if case == "mismatch" else "手机"
        guard.work_plan = object() if case == "task" else None
        if case != "unbound":
            assert guard.bind_validity(lambda: True)
        trail.begin(guard, "什么型号", enabled=case != "inactive", frame=True)
        status = "sensitive" if case == "sensitive" else "unclear"
        labels = LabelReading(status, {"model": "A123"} if case == "printed" else {})
        search = {"conflict": "conflict", "options": "photo_options", "hint": "appearance"}.get(case, "photo")
        label = _LABEL[:-1] + "，仅凭外形还不能确认。" if case == "uncertain" else _LABEL
        raw = SimpleNamespace(text=label, labels=labels, search=search)
        answer = raw if case == "fake" else Evidence(label, labels, search)
        await trail.stage(guard, answer, b"bad" if case == "blank" else _photo(), None)
        assert not trail.follows(_PART)
        if case == "expired":
            guard.set()
        if case == "delayed":
            trail.begin(PhoneGuard(), "换一个东西", enabled=True, frame=True)
        if case == "negative":
            trail.begin(PhoneGuard(), "不查了", enabled=False, frame=False)
        line = label + "继续读别的资料。" if case == "suffix" else label
        trail.publish(PhoneGuard() if case == "other" else guard, line)
        assert not trail.follows(_PART)
        assert not trail.begin(PhoneGuard(), _PART, enabled=True, frame=True)
    asyncio.run(run())


def test_uniform_table_shape_shift_expiry_and_independent_session(monkeypatch):
    """大面积同色桌面上的两个小物体不能仅凭背景继承身份，连续追问也不能刷新原始时限。"""
    from src.omni import phone_product_followup as product

    def scene(offset=0, changed=False):
        """模拟画面中央小圆物与方形轮廓，校验平移、重压缩和同色换物。"""
        image = np.full((480, 640, 3), 220, np.uint8)
        if changed:
            cv2.rectangle(image, (260, 190), (380, 290), (45, 45, 45), 12)
        else:
            cv2.circle(image, (320 + offset, 240), 64, (45, 45, 45), 12)
        return cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 71 if offset else 92])[1].tobytes()

    async def run(published):
        """暂停在发出结果之前或追问之后。到达原时限即同步撤销，不从外来守卫构造历史。"""
        mock_time = SimpleNamespace(monotonic=lambda: 10.0)
        monkeypatch.setattr(product, "time", mock_time)
        trail, guard = ProductTrail(), PhoneGuard()
        guard.topic = "search"
        guard.bind_validity(lambda: True)
        trail.begin(guard, "这个手机是什么型号", enabled=True, frame=True)
        await trail.stage(guard, Evidence(_LABEL, LabelReading("unclear"), "photo"), scene(), None)
        if published:
            trail.publish(guard, _LABEL)
            mock_time.monotonic = lambda: 54.99
            next_turn = PhoneGuard()
            assert trail.begin(next_turn, _PART, enabled=True, frame=True)
            assert not await ProductTrail().resolve(next_turn, scene(), None)
        mock_time.monotonic = lambda: 55.
        trail.expire()
        trail.publish(guard, _LABEL)
        assert not trail.follows(_PART) and not trail.follows("那边框呢")
        if published:
            assert not await trail.resolve(next_turn, scene(), None)

    original = product._stamp(scene())
    assert product._same(original, product._stamp(scene(16)))
    assert not product._same(original, product._stamp(scene(changed=True)))
    monkeypatch.setattr(phone_specs, "lookup", forbidden)
    asyncio.run(run(False))
    asyncio.run(run(True))


@pytest.mark.parametrize("first", ["这是什么型号", "这是什么型号，后盖是什么材质？"])
def test_official_voice_without_task_permission_is_bound_to_one_real_gate(monkeypatch, first):
    """只替换连接。查询会话和凭据须一致，不能凭同文重签、另一客户端、另一代口播标记或普通任务复用。"""
    async def run():
        """真实 prompt_audio 前后均检验同一条原厂材料、语音计量与音频输出。"""
        demo = _Session(monkeypatch, True)
        render_prompt = bailian_client.BailianClient.prompt_audio
        assert demo.client.phone_work_factory is None
        connections, records = [], []
        peer = phone(consent_reverse_search=True)

        def open_mock(settings):
            """给合规请求原样回复同音色，既不取密钥也不启真实网络。"""
            socket = Socket(events(records[-1][0], size=6000))
            connections.append(socket)
            return socket

        async def observe(line, gate):
            """在同一凭据有效期间，伪造内容和客户端都不得进入连接层。"""
            records.append((line, gate))
            if valid_cloud_line(line):
                assert phone_cloud.catalog_voice(demo.client, line, gate)
                duplicate = receipt("completed", str(line), public=True).cloud
                assert line == duplicate and line is not duplicate
                assert not await render_prompt(demo.client, duplicate, gate)
                assert not await render_prompt(demo.client, line, lambda: False)
                assert not await render_prompt(peer, line, gate)
                assert not await render_prompt(demo.client, str(line), gate)
                assert not await render_prompt(demo.client, receipt("queued", "已提交。", public=True).cloud, gate)
                # 即使内部误把不匹配的受理句绑到该凭据，部件和来源的原始核验仍须成立。
                owner = gate.catalog_owner
                original = owner._catalog
                swapped = receipt("completed", "边框和背板都采用陶瓷。", public=True).cloud
                owner._catalog = (swapped, *original[1:])
                assert not await render_prompt(demo.client, swapped, gate)
                owner._catalog = original
            pcm = await render_prompt(demo.client, line, gate)
            if valid_cloud_line(line):
                assert not await render_prompt(demo.client, line, gate)
            return pcm

        monkeypatch.setattr(demo.client, "prompt_audio", observe)
        monkeypatch.setattr(bailian_client, "open_socket", open_mock)
        for index, word in enumerate((first, _PART, "那边框呢", "刚才那部手机的前面板什么材质？")):
            if index == 3:
                demo.frame = None
            await demo.say(word)
            assert len(records) == len(connections) == index + 1
            line, gate = records[-1]
            assert connections[-1].closed
            assert connections[-1].sent[0]["session"]["instructions"].endswith(line)
            assert "apple.com" not in str(connections[-1].sent)
            np.testing.assert_array_equal(hear(demo.pipe, 6000), -.5)
            assert not hear(demo.pipe, 4800).any()
            if index or "材质" in first:
                assert valid_cloud_line(line)
                assert not await render_prompt(demo.client, line, gate)
                assert len(connections) == index + 1
            if index == 3:
                assert "我还没核实正面的具体材质" in line and "官方资料" not in line
        assert demo.client.stats()["cloud_prompt_verified"] == 4
        demo.close()
    asyncio.run(run())
