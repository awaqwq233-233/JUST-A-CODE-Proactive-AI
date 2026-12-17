"""音色复刻和切换的隔离测试。HTTPS 完全由内存替身提供。"""

import base64
import json
import os

import pytest

from src.omni import bailian_config, bailian_voice as voice
from src.omni.bailian_config import BailianConfig, MODEL

CONFIG = BailianConfig("llm-voice.cn-beijing.maas.aliyuncs.com", "offline-key")
OTHER = BailianConfig("llm-other.ap-southeast-1.maas.aliyuncs.com", CONFIG.api_key)
IDENTIFIER = f"qwen-omni-vc-{voice._name(CONFIG)}-voice-20261217000000000-abcd"


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """只允许手写的 HTTPS 应答，断言端点、鉴权头、模型及正文范围。"""
    monkeypatch.setattr(bailian_config, "CONFIG_PATH", tmp_path / "secrets/bailian.json")
    CONFIG.save()
    requests, replies = [], []

    class Channel:
        """不创建 socket，不上传真实文件。"""
        def __init__(self, host, timeout):
            """只有已验证的业务空间允许访问。"""
            assert host == CONFIG.api_host and 0 < timeout < 60

        def request(self, method, path, body, headers):
            """保留内存请求用于核对创建和读取的差异。"""
            assert method == "POST" and path == "/api/v1/services/audio/tts/customization"
            assert headers["Authorization"] == "Bearer " + CONFIG.api_key
            assert CONFIG.api_key.encode() not in body and str(voice.REFERENCE).encode() not in body
            obj = json.loads(body)
            assert obj["model"] == "qwen-voice-enrollment"
            requests.append(obj)

        def getresponse(self):
            """按测试顺序返回一次响应，额外重试立即报错。"""
            self.status, self.data = replies.pop(0)
            if not self.status:
                raise TimeoutError(CONFIG.api_key)
            return self

        def read(self, limit):
            """按上限截断内存 JSON。"""
            return json.dumps(self.data).encode()[:limit]

        def __enter__(self):
            """模拟上下文管理器。"""
            return self

        def __exit__(self, *args):
            """释放虚拟连接。"""

        def close(self):
            """无需清理外部服务。"""

    monkeypatch.setattr(voice, "HTTPSConnection", Channel)
    return requests, replies


EMPTY = (200, {"output": {"voice_list": []}})
CREATED = (200, {"output": {"target_model": MODEL, "voice": IDENTIFIER}})
FOUND = (200, {"output": {"voice_list": [CREATED[1]["output"]]}})


def test_registration_switching_and_workspace(fake, monkeypatch):
    """校验模板、提交参数、状态隔离和切回预设，重开会话不上传模板。"""
    requests, replies = fake
    assert voice.selected_voice(CONFIG) == "Tina"
    replies.extend([EMPTY, CREATED])
    result = voice.manage(CONFIG, "create", True)
    assert result["action"] == "default" and IDENTIFIER not in str(result)
    assert [r["input"]["action"] for r in requests] == ["list", "create"]
    assert set(requests[0]["input"]) == {"action", "page_index", "page_size"}
    request = requests[1]
    assert request["parameters"] == {"voice_clone_mode": "normal", "skip_audio_process": False}
    args = request["input"]
    assert args["target_model"] == MODEL and len(args["preferred_name"]) <= 16
    media, encoded = args["audio"]["data"].split(",", 1)
    assert media == "data:audio/wav;base64" and base64.b64decode(encoded) == voice.reference_wav()
    index = voice._path(CONFIG)
    if os.name != "nt":
        assert index.stat().st_mode & 0o077 == 0
    assert all(x not in index.read_text() for x in (CONFIG.api_key, CONFIG.api_host, encoded[:128]))
    assert BailianConfig.load() == CONFIG
    assert voice.selected_voice(OTHER) == "Tina"
    assert voice.selected_voice(BailianConfig(CONFIG.api_host, "renewed-key")) == IDENTIFIER
    monkeypatch.setattr(voice, "reference_wav", lambda: pytest.fail("不应读模板"))
    voice.change(CONFIG, "default")
    assert voice.selected_voice(CONFIG) == "Tina"
    voice.change(CONFIG, "enable")
    assert voice.selected_voice(CONFIG) == IDENTIFIER
    with pytest.raises(ValueError, match="状态"):
        voice.change(CONFIG, "create", consent=True)
    assert len(requests) == 2


@pytest.mark.parametrize("consent", [None, False, 1, "true"])
def test_upload_needs_its_own_consent(fake, monkeypatch, consent):
    """未明确同意上传时，连参考文件和远端列表也不读。"""
    monkeypatch.setattr(voice, "reference_wav", lambda: pytest.fail("不应读模板"))
    with pytest.raises(ValueError, match="单独同意"):
        voice.change(CONFIG, "create", consent=consent)
    assert not fake[0]


def test_refuse_substituted_template_or_changed_credentials(fake, monkeypatch, tmp_path):
    """音频替换、空间变更和过期页面都无法把新内容发给百炼。"""
    path = tmp_path / "other.wav"
    path.write_bytes(b"private audio")
    monkeypatch.setattr(voice, "REFERENCE", path)
    with pytest.raises(ValueError, match="校验"):
        voice.change(CONFIG, "create", consent=True)
    OTHER.save()
    assert "配置已变化" in voice.manage(CONFIG, "create", True)["message"]
    assert not fake[0]


def test_existing_voice_reused_and_other_models_ignored(fake):
    """同名异模型和其他账户的名称不参与匹配。"""
    requests, replies = fake
    replies.append((200, {"output": {"voice_list": [
        {"voice": IDENTIFIER, "target_model": "other"},
        {"voice": "qwen-omni-vc-else-voice-00000", "target_model": MODEL},
        CREATED[1]["output"]]}}))
    voice.change(CONFIG, "create", consent=True)
    assert voice.selected_voice(CONFIG) == IDENTIFIER
    assert len(requests) == 1 and "audio" not in requests[0]["input"]


@pytest.mark.parametrize("bad", [(0, {}), (302, {}), (200, {}), (200, {"output": {"voice": IDENTIFIER}}),
                                  (200, {"output": {"voice": "../bad", "target_model": MODEL}})])
def test_uncertain_response_recovers_without_second_upload(fake, bad):
    """超时、重定向、缺字段和不匹配的返回值只可查询，不重放创建请求。"""
    requests, replies = fake
    replies.extend([EMPTY, bad, FOUND])
    result = voice.manage(CONFIG, "create", True)
    assert result["action"] == "recover" and CONFIG.api_key not in str(result)
    with pytest.raises(ValueError, match="状态"):
        voice.change(CONFIG, "create", consent=True)
    assert voice.manage(CONFIG, "recover", False)["action"] == "default"
    assert voice.selected_voice(CONFIG) == IDENTIFIER
    assert [r["input"]["action"] for r in requests] == ["list", "create", "list"]


def test_definite_rejection_and_corrupt_state(fake):
    """不透传服务端消息，损坏索引不导致再次创建。"""
    requests, replies = fake
    replies.extend([EMPTY, (403, {"message": CONFIG.api_key})])
    result = voice.manage(CONFIG, "create", True)
    assert "403" in result["message"] and CONFIG.api_key not in str(result)
    assert result["action"] == "create" and not voice._path(CONFIG).exists()
    voice._path(CONFIG).write_text('{"voice": "bad", "enabled":true}')
    assert not voice.controls(CONFIG)["action"]
    with pytest.raises(ValueError, match="音色配置"):
        voice.selected_voice(CONFIG)
    assert len(requests) == 2


def test_simultaneous_registration_refused(fake):
    """同一空间不能并发上传或在创建期间抢先清除待核对标记。"""
    with voice._exclusive(CONFIG):
        with pytest.raises(ValueError, match="正在处理"):
            voice.change(CONFIG, "create", consent=True)
    assert not fake[0]


@pytest.mark.parametrize("code, hint", [
    ("Model.AccessDenied", "模型列表"),
    ("AllocationQuota.FreeTierOnly", "免费额度用完即停"),
    ("Unknown.Rejection", "权限和额度"),
])
def test_enrollment_rejection_blocks_before_upload(fake, code, hint):
    """区分模型权限、免费额度保护与未知拒绝，列表拒绝时不上传模板或切换音色。"""
    requests, replies = fake
    replies.append((403, {"code": code, "message": CONFIG.api_key}))
    result = voice.manage(CONFIG, "create", True)
    assert hint in result["message"] and result["action"] == "create"
    assert ("按量计费" in result["message"]) == (code == "AllocationQuota.FreeTierOnly")
    assert "qwen-voice-enrollment" in result["message"] and CONFIG.api_key not in str(result)
    assert [r["input"]["action"] for r in requests] == ["list"]
    assert "audio" not in requests[0]["input"] and voice.selected_voice(CONFIG) == "Tina"
