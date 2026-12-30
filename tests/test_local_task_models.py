"""本机两种模型的真实生产配置、资料授权和专属复查不相互替代。"""
import io
import json
from types import SimpleNamespace

import httpx
import pytest

from src.brain.agent import runner
from src.brain.agent.boundary import AgentRefused
from src.brain.agent.production import HarnessBrain, JACBrainTaskRunner
from src.brain.agent.profile import build_patch
from src.brain.agent.task_store import TaskStore
from src.brain.lm_studio import BrainError, LMStudioClient
from src.brain.model_config import BAILIAN_35B, BRAIN_LABELS, LOCAL_MODELS, MODEL, SMALL_MODEL
from src.omni.gateway_client import GatewayClient
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_work import PhoneDesk
from src.utils.config import Config, phone_tools_notice


def inventory(key, instance, *, context=12544, effort="off", tools=True):
    """构造回环原生清单，主键、运行时 ID、上下文和工具能力分别可变。"""
    return {"models": [{"key": key, "capabilities": {"vision": True, "trained_for_tool_use": tools,
                        "reasoning": {"allowed_options": [effort]}}, "loaded_instances": [
                            {"id": instance, "config": {"context_length": context}}]}]}


@pytest.mark.parametrize("state", ["loaded", "wrong-key", "wrong-id", "tools", "reasoning", "missing", "small-context"])
def test_9b_production_requires_matching_instance_and_capability(monkeypatch, state):
    """同机同时加载不同型号或同名别名均不能导致选错模型。"""
    data = inventory(MODEL if state == "wrong-key" else SMALL_MODEL, MODEL if state == "wrong-id" else SMALL_MODEL,
                     context=2048 if state == "small-context" else 12544, effort="high" if state == "reasoning" else "off",
                     tools=state != "tools")
    data["models"] = inventory(MODEL, MODEL, effort="high")["models"] + ([] if state == "missing" else data["models"])

    def open_models(url, timeout):
        """只允许读取精确的本机清单，未选中的模型不能收到请求。"""
        assert url == "http://127.0.0.1:12345/api/v1/models" and 0 < timeout <= 5
        return io.BytesIO(json.dumps(data).encode())

    monkeypatch.setattr(runner, "build_opener", lambda _: SimpleNamespace(open=open_models))
    monkeypatch.setenv("JAC_BRAIN_REASONING_EFFORT", "high")
    brain = JACBrainTaskRunner(model=SMALL_MODEL).brain
    assert brain.model == SMALL_MODEL and HarnessBrain().context_reader() == 12544
    direct = LMStudioClient(model=SMALL_MODEL, transport=httpx.MockTransport(lambda _: httpx.Response(200, json=data)))
    if state == "loaded":
        assert brain.context_reader() == 12544
    else:
        with pytest.raises(AgentRefused):
            brain.context_reader()
    if state in {"loaded", "small-context"}:
        assert direct.require_loaded_model() == SMALL_MODEL
    else:
        with pytest.raises(BrainError):
            direct.require_loaded_model()


def test_production_9b_config_does_not_change_the_default_or_independent_probe(monkeypatch):
    """工作台插件只放行选定实例，独立比较协议、环境变量和默认 35B 不变。"""
    monkeypatch.setenv("JAC_BRAIN_REASONING_EFFORT", "xhigh")
    assert Config().brain_model == MODEL and LOCAL_MODELS == (MODEL, SMALL_MODEL)
    assert list(BRAIN_LABELS)[0] == MODEL
    assert LMStudioClient(model=SMALL_MODEL).payload([], 0, 100)["reasoning_effort"] == "none"
    assert LMStudioClient().payload([], 0, 100)["reasoning_effort"] == "xhigh"
    server = SimpleNamespace(server_port=12345, token="test-token")
    assert runner.child_environment(None, server, 12544, model=SMALL_MODEL)["JAC_BRAIN_REASONING_EFFORT"] == "off"
    assert runner.child_environment(None, server, 12544)["JAC_BRAIN_REASONING_EFFORT"] == "xhigh"
    with pytest.raises(ValueError):
        build_patch(12544, model=SMALL_MODEL)
    with pytest.raises(AgentRefused):
        runner.loaded_context(target=BAILIAN_35B)
    patch = build_patch(12544, model=SMALL_MODEL, plugin="production_plugin.mjs")
    provider = patch[-1]["insert"][0]["config"]["providers"]
    assert list(provider) == ["jac-local"]
    assert [entry["id"] for entry in provider["jac-local"]["models"]] == [SMALL_MODEL]


@pytest.mark.parametrize("model", LOCAL_MODELS)
def test_local_task_store_persists_model_and_denies_remote_address(tmp_path, model):
    """回环地址检查适用于两种本地任务，重新打开任务仍可查到原选择。"""
    config = Config(gateway_phone_usb=True, gateway_transcription_enabled=True, phone_tools=True,
                    phone_tools_consent=True, brain_model=model)
    config.validate_phone_tools()
    config.gateway_brain_url = "https://example.invalid"
    with pytest.raises(ValueError, match="回环"):
        config.validate_phone_tools()
    store = TaskStore(tmp_path / "tasks")
    record = store.create("把资料里的物品做成表格", {"text": "合成清单"}, {"kind": "gui", "brain_model": model})
    assert store.load(record["task_id"])["brain_model"] == model
    with pytest.raises(AgentRefused):
        store.create("模拟指令", {}, {"kind": "gui", "brain_model": "qwen3.5-9b:2"})


@pytest.mark.parametrize("dedicated", [False, True])
def test_9b_review_needs_separate_consent_and_yields_to_tasks(dedicated):
    """任务许可不自动授权同帧复查。显式同机共用时后台任务优先，安静后仍能复查。"""
    state = {"active": False, "queued": 0}
    host = SimpleNamespace(brain_model=SMALL_MODEL, task_overview=lambda: state)
    desk = PhoneDesk(host)
    work = desk.open()
    client = GatewayClient(phone_usb=True, consent_devices=True, transcription_enabled=True, brain_model=SMALL_MODEL,
                           consent_vision_review=dedicated, phone_work_factory=desk.open)
    client._devices = SimpleNamespace(disconnected=False)
    client._pipeline = SimpleNamespace(phone_work=work, frame_permissions=client._frame_permissions)
    try:
        guard = PhoneGuard()
        guard.frame_permissions = client._frame_permissions()
        assert ("review" in guard.frame_permissions) is dedicated
        assert (client._local_review(guard) is not None) is dedicated
        state["active"] = True
        assert client._local_review(guard) is None
        state.update(active=False, queued=2)
        assert client._local_review(guard) is None
        state["queued"] = 0
        assert (client._local_review(guard) is not None) is dedicated
        host.brain_model = MODEL
        assert not work.local_vision_available()
        assert "不会启用 9B 看图复核" in phone_tools_notice(SMALL_MODEL, "gateway")["body"]
    finally:
        work.close()
        desk.close()
