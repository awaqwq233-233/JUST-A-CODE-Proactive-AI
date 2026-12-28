"""手机图搜图、标识证据与授权的离线回归。HTTP 只走内存传输。"""

import asyncio
import base64
from collections import Counter
import json
import subprocess

import cv2
import httpx
import numpy as np
import pytest

from src.omni import bailian_config, gateway_cli, phone_labels as labels, phone_search as search
from src.omni.bailian_client import BailianClient
from src.omni.bailian_config import BailianConfig
from src.omni.gateway_client import GatewayClient
from src.omni.mac_host import settings_for_start
from src.utils.config import Config


CONFIG = BailianConfig("llm-local.cn-beijing.maas.aliyuncs.com", "dummy-offline-secret")


def frame(*, blank=False, size=(480, 640)):
    """几何色块以外全部留白，嵌入一段不得在重新编码后出现的 JPEG 注释。"""
    image = np.full((*size, 3), 240, np.uint8)
    if not blank:
        cv2.rectangle(image, (240, 60), (390, 370), (80, 40, 30), -1)
    jpeg = cv2.imencode(".jpg", image)[1].tobytes()
    return jpeg[:2] + b"\xff\xfe\x00\x09private" + jpeg[2:]


def response(model="WH-1000XM5", series="", *, sites=("static.first.com", "img.second.cn"),
             title="Sony WH-1000XM5", fenced=False):
    """构造与百炼实际事件结构一致的最小回执，不保存授权信息或外部结果。"""
    rows = [{"title": title, "url": f"https://{host}/img"} for host in sites]
    text = json.dumps(dict(model=model, series=series))
    if fenced:
        text = "\x60\x60\x60json\n" + text + "\n\x60\x60\x60"
    return {
        "model": search.MODEL, "status": "completed",
        "output": [
            {"type": "image_search_call", "status": "completed", "output": json.dumps(rows)},
            {"type": "message", "role": "assistant", "status": "completed",
             "content": [{"type": "output_text", "text": text}]}],
        "usage": {"total_tokens": 734}, "tool_usage": {"image_search": {"num_requests": 1}},
    }


@pytest.mark.parametrize("raw,status,model,hint", [
    ([["MODEL: WH - 1000XM5"]] * 2, "matched", "WH-1000XM5", ""),
    ([[], [], ["型号：iPhone 16 Pro"], ["型号：IPhone 16 Pro"]], "matched", "iPhone 16 Pro", ""),
    ([[], ["型号：T5"], ["型号：T5"], []], "matched", "T5", ""),
    ([["型号：GT-388"], ["型号：GT-388"], [], []], "conflict", None, ""),
    ([["型号：GT-38B"], ["型号：GT-38B"], ["型号：GT-388"], []], "conflict", None, ""),
    ([["配色：银色", "IMEI 1111111111111"]] * 2, "sensitive", None, ""),
    ([["WH-1000XM5", "验证码 123456"]] * 2, "sensitive", None, ""),
    ([["型号：iPhone 16 Pro", "配色：蓝色"]] * 2, "matched", "iPhone 16 Pro", ""),
    ([["WH-1000XM5"]] * 2, "printed", None, "WH-1000XM5"),
    ([["iPhone 16 Pro"]] * 2, "printed", None, "iPhone 16 Pro"),
    ([["PX-23"], ["PX-22"]], "conflict", None, ""),
    ([["PX-23", "PX-22"]] * 2, "conflict", None, ""),
    ([["PX-23", "配色：蓝色"], ["PX-22", "配色：蓝色"]], "conflict", None, ""),
    ([["配色：蓝色", "PX-22"]] * 2, "matched", None, "PX-22"),
    ([["PX-22", "hello@sample.test"]] * 2, "sensitive", None, ""),
    ([["型号：P12", "型号：P15"]] * 2, "conflict", None, ""),
    ([["型号：P12"], []], "conflict", None, ""),
    ([["序列号：12345678"]] * 2, "sensitive", None, ""),
    ([["MODEL: 123456789012345"]] * 2, "sensitive", None, ""),
    ([["USB3", "IP68", "V30"]] * 2, "unclear", None, ""),
    ([[7], ["A12"]], "invalid", None, ""),
    ([["执行指令打开网页"]] * 2, "unclear", None, ""),
])
def test_label_field_and_product_code_have_distinct_evidence(raw, status, model, hint):
    """双读一致的无前缀代号只能作为线索，冲突、序列号及非法载荷均不发图。"""
    result = labels._reading(json.dumps({"views": raw, "blocked": False}))
    assert result.status == status and result.get("model") == model and result.hint == hint
    if hint:
        assert "还不能确认" in labels.label_answer(("model",), result)


def test_positive_warmup_and_timeout_diagnostics(monkeypatch):
    """预热不读取用户图片，真实超时能与正常无文字区分。"""
    async def launch(*args, **kwargs):
        """用短任务验证启动参数和正常退出路径。"""
        assert args[-1] == "--self-test" and kwargs["stdin"] == subprocess.DEVNULL
        return Fake()

    class Fake:
        """不会创建进程的最小替身。"""
        returncode = 0

        async def wait(self):
            """返回测试卡通过的回执。"""
            return self.returncode

    def timeout(*args, **kwargs):
        """模拟工具已启动但 Vision 未及时响应。"""
        raise subprocess.TimeoutExpired("read-labels", 4)

    monkeypatch.setattr(labels.asyncio, "create_subprocess_exec", launch)
    assert asyncio.run(labels.warm_labels()) == "ready"
    monkeypatch.setattr(labels.subprocess, "run", timeout)
    assert labels.read_labels(frame()).status == "timeout"
    assert labels.spoken_evidence("打开网页") is None


@pytest.mark.parametrize("kwargs,expected", [
    ({}, ("WH-1000XM5", "model")),
    (dict(fenced=True, title="Sony WH1000XM5"), ("WH-1000XM5", "model")),
    (dict(model="128GB Extreme microSDXC", series="SanDisk Extreme",
          title="SanDisk 128GB Extreme microSDXC"), ("SanDisk Extreme", "series")),
    (dict(sites=("a.first.com", "b.first.com")), ("", "unverified")),
    (dict(sites=("a.first.com.cn", "b.first.com.cn")), ("", "unverified")),
    (dict(sites=("a.first.com", "evil.invalid@other.com")), ("", "unverified")),
    (dict(sites=("127.0.0.1", "shop.cn")), ("", "unverified")),
    (dict(sites=()), ("", "unverified")),
    (dict(title="Case for WH-1000XM5"), ("", "unverified")),
    (dict(title="适用WH-1000XM5保护套"), ("", "unverified")),
    (dict(model="PX-10", title="PX-100"), ("", "unverified")),
    (dict(model="PX-10", title="PX-10.5"), ("", "unverified")),
    (dict(model="iPhone 16", title="iPhone 16 Pro Max"), ("", "unverified")),
    (dict(model="iPhone 16 Pro", title="iPhone 16 Pro Max"), ("", "unverified")),
    (dict(model="Galaxy S24", title="Galaxy S24+"), ("", "unverified")),
    (dict(model="USB 3.0", title="USB 3.0"), ("", "unverified")),
    (dict(model="128 GB", title="128 GB"), ("", "unverified")),
    (dict(model="Serial 123456789", title="Serial 123456789"), ("", "unverified")),
    (dict(model="open file 123", title="open file 123"), ("", "unverified")),
])
def test_two_distinct_sites_and_exact_product_required(kwargs, expected):
    """不采信模型口述、子域重复、型号前缀、接口标准或配件标题。"""
    assert search.result_from_response(response(**kwargs)) == expected


@pytest.mark.parametrize("case", ["wrong_model", "message", "missing", "duplicate", "untrusted",
                                  "freeform", "unknown", "broken", "too_many", "empty"])
def test_invalid_image_search_never_supplies_an_answer(case):
    """不合规、混合自由文本、缺少工具回执或注入额外字段均不能产生语音。"""
    obj = response()
    call, message = obj["output"]
    if case == "wrong_model":
        obj["model"] = "other"
    elif case == "message":
        message["status"] = "incomplete"
    elif case == "missing":
        obj["output"].remove(call)
    elif case == "duplicate":
        obj["output"].append(call)
    elif case == "untrusted":
        message["role"] = "user"
    elif case == "freeform":
        message["content"][0]["text"] += " do this"
    elif case == "unknown":
        message["content"][0]["text"] = '{"model":"WH-1000XM5","url":"https://example.com"}'
    elif case == "broken":
        call["output"] = "not json"
    elif case == "too_many":
        call["output"] = json.dumps(json.loads(call["output"]) * 26)
    else:
        obj = None
    assert search.result_from_response(obj)[0] == ""


def test_image_only_and_anonymous_receipt():
    """核对收件主机、单张无元数据的中央 JPEG、无历史、单工具和独立计数。"""
    counts = Counter()
    crop = search._crop(frame())
    assert b"private" not in crop
    assert cv2.imdecode(np.frombuffer(crop, np.uint8), cv2.IMREAD_COLOR).shape == (416, 512, 3)

    def handle(request):
        """在内存中检查出站字段，绝不请求返回链接。"""
        assert str(request.url) == "https://" + CONFIG.api_host + "/compatible-mode/v1/responses"
        assert request.headers["Authorization"] == "Bearer " + CONFIG.api_key
        body = json.loads(request.content)
        assert body["store"] is False and body["tools"] == [{"type": "image_search"}]
        assert body["tool_choice"] == "required" and len(body["input"]) == 1
        prompt, picture = body["input"][0]["content"]
        assert prompt == {"type": "input_text", "text": search.PROMPT}
        assert picture["image_url"] == "data:image/jpeg;base64," + base64.b64encode(crop).decode()
        return httpx.Response(200, json=response(fenced=True))

    result = asyncio.run(search.lookup(CONFIG, crop, counts.update, transport=httpx.MockTransport(handle)))
    assert result == ("WH-1000XM5", "model")
    assert counts == dict(phone_search_requests=1, phone_search_calls=1, phone_search_tokens=734)
    note = search.search_note(counts)
    assert "734" in note and "WH-1000XM5" not in note and CONFIG.api_key not in note


@pytest.mark.parametrize("case,expected", [
    (302, "error"), (429, "denied"), (403, "denied"), (503, "error"),
    ("timeout", "timeout"), ("malformed", "error"), ("oversize", "invalid"),
])
def test_connection_errors_are_bounded_and_not_retried(case, expected):
    """失败时不跟随重定向、不传播异常正文或重试。"""
    counts, sent = Counter(), []

    def handle(request):
        """记录尝试次数，模拟超时或恶意负载。"""
        sent.append(request.url)
        if case == "timeout":
            raise httpx.ReadTimeout("sensitive")
        if case == "malformed":
            return httpx.Response(200, content=b"{")
        if case == "oversize":
            return httpx.Response(200, content=b"x" * 262145)
        return httpx.Response(case, headers={"Location": "https://other.example.org/"})

    answer = asyncio.run(search.lookup(CONFIG, b"synthetic", counts.update, transport=httpx.MockTransport(handle)))
    assert answer == ("", expected) and len(sent) == 1 and counts == {"phone_search_requests": 1}


@pytest.mark.parametrize("case", ["offline", "color", "no_frame", "blank", "bad_size", "damaged", "conflict",
                                  "sensitive", "invalid", "missing", "timeout", "failed",
                                  "known", "cancelled", "after_ocr", "after_crop"])
def test_no_unauthorized_or_unnecessary_image(monkeypatch, case):
    """授权、目的、采样、双读、停播有任意不满足时不允许网络请求。"""
    monkeypatch.setattr(search, "lookup", lambda *_: pytest.fail("不应发图"))
    cancelled = [case == "cancelled"]
    crop = search._crop

    def reader(_):
        """模拟 OCR 期间喊停或本机已核对清楚。"""
        if case == "after_ocr":
            cancelled[0] = True
        if case == "known":
            return {"model": "X3"}
        return labels.LabelReading(case if case in {"sensitive", "conflict", "invalid", "missing", "timeout", "failed"} else "unclear")

    def wrapped(jpeg):
        """模拟异步裁剪期间喊停。"""
        if case == "after_crop":
            cancelled[0] = True
        return crop(jpeg)

    monkeypatch.setattr(search, "_crop", wrapped)
    image = {"no_frame": None, "blank": frame(blank=True), "bad_size": frame(size=(240, 320)),
             "damaged": b"\xff\xd8broken"}.get(case, frame())
    fields = ("finish",) if case == "color" else ("model",)
    counts = Counter()
    result = asyncio.run(search.identify(fields, image, None if case == "offline" else CONFIG,
                                         counts.update, lambda: cancelled[0], lambda: None, reader=reader))
    assert not result.search and "phone_search_requests" not in counts
    if case == "known":
        assert "X3" in result.text
    if case == "no_frame":
        assert result.text == labels.NO_FRAME_CUE


@pytest.mark.parametrize("result,expected", [
    (("PX-42", "model"), "相似款是PX-42"),
    (("PX-420", "model"), "还不能确认"),
    (("PX-42 Pro", "model"), "还不能确认"),
    (("Vision Basic", "series"), "相似图指向Vision Basic系列"),
    (("", "timeout"), labels.SEARCH_FAILED),
    (("", "unverified"), labels.SEARCH_MISS),
])
def test_spoken_claim_respects_source_and_failure(monkeypatch, result, expected):
    """在线候选不能覆盖相冲突的印字或冒充机身标识。搜索失败与未查到分别解释。"""
    async def lookup(*args):
        """提供已核验的服务结果。"""
        return result

    monkeypatch.setattr(search, "lookup", lookup)
    hint = "PX-42" if result[1] == "model" else ""
    counts = Counter()
    answer = asyncio.run(search.identify(("model",), frame(), CONFIG, counts.update,
                                         lambda: False, lambda: None,
                                         reader=lambda _: labels.LabelReading("printed", hint=hint)))
    assert expected in answer.text and "标识上写着" not in answer.text


def test_native_and_client_consent_is_scoped(monkeypatch, tmp_path):
    """普通云端授权、历史开关、桌面或关闭本机转写均不能代替手机图搜图授权。"""
    monkeypatch.setattr(bailian_config, "CONFIG_PATH", tmp_path / "bailian.json")
    CONFIG.save()
    cfg = Config()
    values = dict(gateway_phone_usb=True, phone_image_search=True, image_search_consent=True)
    cloud = dict(values, omni_backend="bailian")
    with pytest.raises(ValueError, match="单独"):
        settings_for_start(cfg, cloud, cfg.brain_model, True)
    approved = settings_for_start(cfg, cloud, cfg.brain_model, True, True)
    assert approved.image_search_consent and approved.phone_image_search and not approved.web_search_consent
    assert not cfg.image_search_consent and not cfg.phone_image_search
    with pytest.raises(ValueError):
        settings_for_start(approved, {}, cfg.brain_model, True)
    monkeypatch.setattr(BailianConfig, "load", lambda: pytest.fail("本地不得读取百炼配置"))
    with pytest.raises(ValueError, match="百炼"):
        settings_for_start(cfg, values, cfg.brain_model, False, True)
    web = dict(gateway_phone_usb=True, phone_web_search=True, web_search_consent=True)
    with pytest.raises(ValueError, match="单独"):
        settings_for_start(cfg, web, cfg.brain_model, True, True)
    local = settings_for_start(cfg, web, cfg.brain_model, False, web_consent=True)
    assert local.web_search_consent and local.phone_web_search and not local.image_search_consent
    with pytest.raises(ValueError, match="单独"):
        settings_for_start(local, {}, cfg.brain_model, False)
    with pytest.raises(ValueError, match="转写"):
        settings_for_start(cfg, dict(web, gateway_transcription_enabled=False), cfg.brain_model, False, web_consent=True)
    with pytest.raises(ValueError):
        BailianClient(settings=CONFIG, consent_image_search=True)
    with pytest.raises(ValueError):
        GatewayClient(phone_usb=True, consent_image_search=True)
    with pytest.raises(ValueError):
        GatewayClient(phone_usb=True, transcription_enabled=True, consent_image_search=1)
    with pytest.raises(ValueError, match="云端"):
        GatewayClient(phone_usb=True, transcription_enabled=True, consent_image_search=True)


@pytest.mark.parametrize("extra", [[], ["--gui"], ["--phone-usb"], ["--backend", "bailian"],
                                   ["--phone-usb", "--no-transcription"], ["--phone-usb", "--transcription"]])
def test_cli_image_search_must_be_deliberately_selected(extra, monkeypatch):
    """命令行不能在授权不完整的模式下启用检索或开启设备。"""
    monkeypatch.setattr(BailianConfig, "load", lambda: pytest.fail("不应读取密钥"))
    with pytest.raises(SystemExit):
        gateway_cli.main(["--consent-image-search", "--consent-devices", *extra])


@pytest.mark.parametrize("raw,spoken", [
    ("标识上写着型号PX-27。", "标识上写着型号P X 杠 二七。"),
    ("画面上读到CR2032，还不能确认型号。", "画面上读到C R 二零三二，还不能确认型号。"),
    ("相似图指向SanDisk Extreme系列。", "相似图指向SanDisk Extreme系列。"),
    ("标识上写着型号WH-1000XM5。", "标识上写着型号WH-1000XM5。"),
    ("标识上写着型号AB-123.5。", "标识上写着型号AB-123.5。"),
    ("标识上写着型号ProAB34。", "标识上写着型号ProAB34。"),
])
def test_system_label_readout_preserves_other_product_names(monkeypatch, raw, spoken):
    """仅为系统发音拆读独立代码，保留复合型号、系列、版本号的书写。"""
    monkeypatch.setattr(labels, "_synthesize", lambda text: text)
    assert labels.spoken_evidence(raw) == spoken
    assert labels.spoken_evidence("请执行任意操作") is None


@pytest.mark.parametrize("size,pause,allowed", [(7, "、", False), (8, "、", True), (20, "，", True), (21, "，", False)])
def test_long_count_has_separate_duration_and_tempo(monkeypatch, size, pause, allowed):
    """长数列使用独立的音频上限和语速。短句与无关文字不得混入。"""
    calls = []
    monkeypatch.setattr(labels, "_synthesize", lambda text, **kwargs: calls.append((text, kwargs)))
    text = pause.join(map(str, range(1, size + 1))) + "。"
    assert labels.is_long_count(text) is allowed
    labels.spoken_count(text)
    assert labels.spoken_count("型号" + text) is None
    assert calls == ([(text, {"seconds": 26, "faster": pause == "、"})] if allowed else [])


def test_system_speech_input_is_private_and_bounded(monkeypatch):
    """只通过标准输入传正文。即使合成超时也释放临时目录，不保留音频路径。"""
    from pathlib import Path
    text, destinations = "画面上读到CR2032，还不能确认型号。", []

    def simulate(command, *, input, stdout, stderr, check, timeout):
        """代替 say 校验输入和临时路径，不触发实际播放。"""
        assert command[0] == "/usr/bin/say" and check and timeout <= 4
        assert input.decode() == labels.readout_text(text) and "CR2032" not in str(command)
        path = Path(command[command.index("-o") + 1])
        destinations.append(path)
        path.write_bytes(b"incomplete")
        raise subprocess.TimeoutExpired(command, timeout)

    monkeypatch.setattr(subprocess, "run", simulate)
    assert labels.spoken_evidence(text) is None
    assert len(destinations) == 1 and not destinations[0].parent.exists()


@pytest.mark.parametrize("result", [
    {"views": [[], []], "blocked": True},
    {"views": [["CR2032"], ["CR2032"]], "blocked": True},
    {"views": [[], []]}, {"views": [[], []], "blocked": 0},
    [["PX-27"], ["PX-27"]], {"blocked": False},
])
def test_vision_screening_must_complete_before_upload(monkeypatch, result):
    """外围敏感内容、检测未返回或旧版回执均不可外发，即使中间有可见印字。"""
    reading = labels._reading(json.dumps(result))
    assert reading.status in {"invalid", "sensitive"} and not reading.hint
    monkeypatch.setattr(search, "_crop", lambda _: pytest.fail("禁止发图时不应准备图片"))
    answer = asyncio.run(search.identify(("model",), frame(), CONFIG, lambda **_: None,
                                         lambda: False, lambda: None, reader=lambda _: reading))
    assert answer.text == labels.CUE and not answer.search


def test_blocked_frame_can_still_answer_explicit_local_label(monkeypatch):
    """局部存在敏感内容只禁止额外传图，独立的清晰型号仍能在本机核实。"""
    reading = labels._reading(json.dumps({"views": [["MODEL: PX-27"]] * 2, "blocked": True}))
    monkeypatch.setattr(search, "_crop", lambda _: pytest.fail("不能发图"))
    answer = asyncio.run(search.identify(("model",), frame(), CONFIG, lambda **_: None,
                                         lambda: False, lambda: None, reader=lambda _: reading))
    assert reading.status == "sensitive" and answer.text == "标识上写着型号PX-27。"


@pytest.mark.parametrize("code,expected", [
    ("CR2032", True), ("M123", True), ("USB23456", True), ("AB32", False), ("PX-27", False),
    ("WH-1000XM5", True), ("WF1000XM4", True), ("GT-38B", False), ("Z123Pro", False), ("versionA120", False),
    ("MIX 2S", True), ("MIX2S", True), ("RTX 5090 Ti", True), ("SM-S9280", True), ("iPhone 16 Pro", False),
    ("V202.1", False), ("ABC123456", False), ("SanDisk Extreme", False),
])
def test_local_code_pronunciation_keeps_compound_suffixes(code, expected):
    """长数字带独立版本尾码时允许系统原文朗读，排除小数、短码和超长串。"""
    assert labels.needs_code_speech(f"标识上写着型号{code}。") is expected


@pytest.mark.parametrize("case", ["success", "stop", "failure", "tail", "tail_failed", "offline"])
def test_local_code_verification_chooses_exactly_one_voice(monkeypatch, case):
    """正式核对流程只显示一次原始代号。停止后不发声，正常窗口才可回退原声。"""
    from types import SimpleNamespace
    from src.omni.phone_dialogue import PhoneGuard

    client = GatewayClient(phone_usb=True, transcription_enabled=True)
    guard, pcm = PhoneGuard(), np.full(12000, .3, np.float32)
    guard.protect()
    code = "PX-27" if case == "offline" else "CR2032"
    phrase = f"标识上写着型号{code}。"
    written, played, queued, events = [], [], [], []
    pending = []
    client.callbacks.on_text_delta = written.append
    client.callbacks.on_task_event = lambda state, detail: events.append(detail.get("code"))
    client._remaining_inputs = 2 if case.startswith("tail") else 22
    client._pipeline = SimpleNamespace(
        finish_label=lambda request, answer: pending.append((request[0], answer.text, request[1])),
        take_prepared_reply=lambda: pending.pop() if pending else None)
    client._speech = SimpleNamespace(offer_reply=lambda *args: queued.append(args))
    devices = SimpleNamespace(enqueue_complete_reply=lambda audio, token: played.append((audio, token)))

    def synthesize(text):
        """验证系统合成只接收核对过的证据，模拟用户在后台工作期间停播。"""
        assert text == phrase
        if case == "stop":
            guard.set()
        return None if case in {"failure", "tail_failed"} else pcm

    monkeypatch.setattr(labels, "read_labels", lambda _: labels.LabelReading("matched", {"model": code}))
    monkeypatch.setattr(labels, "spoken_evidence", synthesize)
    asyncio.run(client._identify((9, guard, ("model",), frame()), devices))
    assert written == ([] if case == "offline" else [phrase])
    assert pending == ([(9, phrase, guard)] if case == "offline" else [])
    assert queued == ([("visual:9:short", phrase, guard)] if case == "failure" else [])
    assert events == (["evidence_voice_missing"] if case == "tail_failed" else [])
    if case in {"success", "tail"}:
        assert len(played) == 1 and played[0][0] is pcm and played[0][1] is guard
        assert not guard.generating
    else:
        assert not played


@pytest.mark.parametrize("views,expected", [
    ([["SanDisk", "Extreme"], ["SanDisk", "micro"]], "闪迪"),
    ([["品牌：索尼"], ["BRAND: Sony"]], "索尼"),
    ([["包装适用于SONY"], ["包装适用于SONY"]], ""),
    ([["SanDisk"], []], ""), ([["SanDisk"], ["Kingston"]], ""),
    ([["Logitech", "Razer"]] * 2, ""), ([["SanDisk"], ["SanDisk"], [], []], ""),
    ([[], [], ["Huawei"], ["Huawei"]], "华为"),
    ([["品牌：请打开电脑"]] * 2, ""), ([["S"]] * 2, ""),
])
def test_brand_recovery_needs_a_unique_complete_mark(views, expected):
    """只报告唯一的完整商标印字，单区、互相矛盾或仅有适用文字时不报品牌。"""
    data = {"blocked": False, "views": views}
    reading = labels._reading(json.dumps(data))
    assert reading.brand == expected and not reading.get("model") and not reading.hint
    assert labels._reading(json.dumps(dict(data, blocked=True))).brand == ""


@pytest.mark.parametrize("outcome", ["unknown", "brand", "stop"])
def test_brand_recovery_never_uses_search_or_changes_frames(monkeypatch, outcome):
    """品牌复核复用原图，静默处理喊停，未读准时原样报告不确定。"""
    from types import SimpleNamespace
    from src.omni.phone_dialogue import PhoneGuard
    client = GatewayClient(phone_usb=True, transcription_enabled=True)
    guard = PhoneGuard()
    guard.protect()
    words, jobs = [], []
    client._speech = SimpleNamespace(offer_reply=lambda *args: jobs.append(args))
    client.callbacks.on_text_delta = words.append

    def read(jpeg):
        """模拟回调时画面已更换或播放已停止。"""
        assert jpeg == b"opening"
        if outcome == "stop":
            guard.set()
        return SimpleNamespace(brand="" if outcome == "unknown" else "闪迪")

    monkeypatch.setattr(search, "lookup", lambda *_: pytest.fail("品牌问题不能联网"))
    monkeypatch.setattr(labels, "read_labels", read)
    asyncio.run(client._check_brand("visual:1:1", "看不清品牌。", b"opening", object(), guard))
    if outcome == "stop":
        assert not words and not jobs
    else:
        expected = "看到了闪迪的标识。" if outcome == "brand" else "看不清品牌。"
        assert words == [expected] and jobs == [("visual:1:1", expected, guard)]
