"""轻量桌面适配器的设备同意和启动失败状态测试，不打开设备。"""

import sys

import pytest

from src.omni import desktop_runtime as desktop
from src.utils.config import Config
from src.utils.context import SharedContext


@pytest.mark.skipif(sys.version_info[:2] != (3, 11), reason="生产 Gateway GUI 使用 Python 3.11")
@pytest.mark.parametrize("tools", [False, True])
@pytest.mark.parametrize("model", [desktop.MODEL, *desktop.CLOUD_MODELS])
def test_vision_review_is_local_and_independent(monkeypatch, tools, model):
    """复用正式构造器，拦截真实设备与网络。选 9B 不更换大脑也不签发检索权限。"""
    monkeypatch.setattr(desktop.GatewayClient, "start", lambda self, timeout: True)
    monkeypatch.setattr(desktop.GatewayClient, "stop", lambda self: None)
    monkeypatch.setattr(desktop.BailianConfig, "load", lambda: pytest.fail("不得读取真实凭据"))
    runtime = desktop.DesktopRuntime()
    runtime.brain_model = model
    cfg = Config(gateway_consent_devices=True, gateway_phone_usb=True, phone_vision_review=True,
                 gateway_brain_url="http://127.0.0.1:23456", brain_model=model, phone_tools=tools,
                 phone_tools_consent=tools)
    runtime.start(cfg)
    try:
        client = runtime.omni_client
        assert client.consent_vision_review and runtime.brain_model == client.brain_model == model
        assert client._reviewer.client.base_url == cfg.gateway_brain_url and client._reviewer.model == "qwen3.5-9b"
        assert not client.consent_web_search and not client.consent_reverse_search and not client.consent_brand_search
        assert bool(client.phone_work_factory) == tools
        assert runtime.memory is runtime.tasks is None
    finally:
        runtime.stop()


@pytest.mark.skipif(sys.version_info[:2] != (3, 11), reason="生产 Gateway GUI 使用 Python 3.11")
def test_desktop_requires_consent_without_constructing_client(monkeypatch):
    """未同意前不能构造客户端或访问设备。"""
    calls = []

    def forbidden(**kwargs):
        """未授权路径若构造客户端则立即失败。"""
        pytest.fail("未同意时构造了设备客户端")

    monkeypatch.setattr(desktop, "GatewayClient", forbidden)
    runtime = desktop.GatewayRuntime(SharedContext(), calls.append)
    runtime.start(Config(omni_enabled=True))
    assert calls == [False] and not runtime.running


@pytest.mark.skipif(sys.version_info[:2] != (3, 11), reason="生产 Gateway GUI 使用 Python 3.11")
def test_desktop_failed_start_stops_client_and_resets_state(monkeypatch):
    """启动失败后清理客户端，允许用户在 GUI 再次启动。"""
    created, states = [], []

    class FailedClient:
        """模拟不能进入 ready 的连接。"""

        def __init__(self, **kwargs):
            """保存停止计数，不打开任何硬件。"""
            self.stopped = False
            created.append(self)

        def start(self, timeout):
            """模拟初始化失败。"""
            return False

        def stop(self):
            """记录失败后的资源清理。"""
            self.stopped = True

    monkeypatch.setattr(desktop, "GatewayClient", FailedClient)
    runtime = desktop.DesktopRuntime(on_state_change=states.append)
    runtime.start(Config(omni_enabled=True, gateway_consent_devices=True))
    assert not runtime.running and not runtime.omni_mode
    assert created[0].stopped and runtime.omni_client is None
    assert states[-1] is False


def test_stop_voice_keeps_tasks_and_close_saves_after_devices():
    """停止语音不取消长任务；关闭程序先释放媒体，再等待任务保存。"""
    stopped = []
    class Client:
        """记录媒体关闭动作。"""
        def stop(self):
            """模拟关闭设备。"""
            stopped.append('devices')
    class Tasks:
        """模拟保存任务失败，设备必须已先释放。"""
        def close(self):
            """等待任务时媒体已经关闭，失败不冒充完整退出。"""
            assert stopped == ['devices']
            raise RuntimeError('任务尚在保存')
    runtime = desktop.DesktopRuntime()
    runtime.omni_client, runtime.tasks = Client(), Tasks()
    runtime.stop()
    assert runtime.omni_client is None
    with pytest.raises(RuntimeError, match='任务尚在保存'):
        runtime.close()


def test_config_gateway_defaults_and_environment(monkeypatch):
    """新路径默认连接本机且不同意设备，设备编号和轮换时间可配置。"""
    config = Config()
    assert config.omni_backend == "gateway" and not config.gateway_consent_devices
    monkeypatch.setenv("JAC_INPUT_DEVICE", "3")
    monkeypatch.setenv("JAC_OUTPUT_DEVICE", "1")
    monkeypatch.setenv("JAC_GATEWAY_SESSION_SECONDS", "60")
    loaded = Config.load()
    assert loaded.gateway_input_device == 3 and loaded.gateway_output_device == 1
    assert loaded.gateway_session_seconds == 60


def test_retired_backend_cannot_construct_any_client(monkeypatch):
    """旧配置须明确失败，不得回落到其他模型或隐式开启设备。"""
    def forbidden(**kwargs):
        """阻止旧配置构造媒体客户端。"""
        pytest.fail("旧配置触发了客户端构造")
    monkeypatch.setattr(desktop, "GatewayClient", forbidden)
    with pytest.raises(ValueError, match="已移除"):
        desktop.DesktopRuntime().start(Config(omni_backend="legacy", gateway_consent_devices=True))


def test_gui_parameters_reach_gateway_client(monkeypatch):
    """设备与采集参数真正传入生产客户端，而非只改变 GUI 显示。"""
    captured = {}
    class ReadyClient:
        """无需设备的已就绪客户端。"""
        def __init__(self, **kwargs):
            """保存传入的真实客户端参数。"""
            captured.update(kwargs)
        def start(self, timeout):
            """模拟完成启动。"""
            return True
        def stop(self):
            """无设备可释放。"""
    monkeypatch.setattr(desktop, "GatewayClient", ReadyClient)
    runtime = desktop.DesktopRuntime()
    runtime.start(Config(gateway_consent_devices=True, gateway_input_device=4,
        gateway_output_device=6, gateway_camera=2, omni_fps=8, omni_mic_gain=2.5,
        gateway_session_seconds=60, gateway_retry_limit=2, omni_video_enabled=False))
    assert (captured['input_device'], captured['output_device'], captured['camera']) == (4, 6, 2)
    assert (captured['video_fps'], captured['mic_gain'], captured['session_seconds'], captured['retry_limit']) == (8, 2.5, 60, 2)
    assert not captured['video_enabled']
    runtime.stop()


def test_callbacks_separate_reply_and_connection_state():
    """重连结束当前显示段，清除听说状态；文本不混入连接日志。"""
    runtime = desktop.DesktopRuntime()
    chunks, finishes = [], []
    runtime.text_callback = chunks.append
    runtime.reply_finished_callback = lambda: finishes.append(True)
    callbacks = desktop.DesktopCallbacks(runtime)
    callbacks.on_text_delta("你好")
    assert chunks == ["你好"]
    callbacks.on_audio_chunk(b"")
    assert runtime.context.is_speaking
    callbacks.on_state("reconnecting")
    assert runtime.state == "reconnecting" and finishes
    assert not runtime.context.is_listening and not runtime.context.is_speaking


def test_recognition_and_tool_progress_do_not_reset_running_brain():
    """语音质量提示及工具进度与任务生命周期分开，查询过程中保持忙碌状态。"""
    runtime = desktop.DesktopRuntime()
    events = []
    runtime.task_callback = lambda state, detail: events.append(state)
    callbacks = desktop.DesktopCallbacks(runtime)
    callbacks.on_task_event("running", {})
    for state in ("transcription_rejected", "conversation_waiting", "rejected", "tool_completed"):
        callbacks.on_task_event(state, {})
        assert runtime.context.is_thinking
    callbacks.on_task_event("completed", {"path": "report.md"})
    assert not runtime.context.is_thinking and events[-1] == "completed"
    for state in ("no_answer", "needs_input"):
        callbacks.on_task_event("running", {})
        callbacks.on_task_event(state, {})
        assert not runtime.context.is_thinking


@pytest.mark.parametrize("state", ["submitted", "partial", "failed"])
def test_local_terminal_status_releases_brain_busy(state):
    """本地动作终态释放 GUI 忙碌状态，派发通知仍保持忙碌。"""
    runtime = desktop.DesktopRuntime()
    runtime.task_callback = lambda *args: None
    callbacks = desktop.DesktopCallbacks(runtime)
    callbacks.on_task_event("running", {})
    callbacks.on_task_event("action_dispatched", {})
    assert runtime.context.is_thinking
    callbacks.on_task_event(state, {})
    assert not runtime.context.is_thinking


@pytest.mark.skipif(sys.version_info[:2] != (3, 11), reason="生产 Gateway GUI 使用 Python 3.11")
@pytest.mark.parametrize("cloud,mode", [
    (False, "reverse"), (False, "web"), (True, "reverse"), (True, "web"), (True, "image"),
])
@pytest.mark.parametrize("brand", [False, True])
def test_phone_session_keeps_files_memory_and_desktop_voice_separate(monkeypatch, cloud, mode, brand):
    """手机问答不消费桌面待交的文件或接收桌面记忆，语音用量单独进入原生日志。"""
    captured, logs, words = {}, [], []

    class Phone(desktop.BailianClient if cloud else desktop.GatewayClient):
        """保留真实客户端构造与授权校验，用空管线拦截桌面操作。"""

        def __init__(self, **kwargs):
            """两个构造器只读内存配置，不连接设备或网络。"""
            super().__init__(**kwargs)
            captured.update(kwargs)
            self._pipeline = object()

        def start(self, timeout):
            """跳过启动设备和连接服务。"""
            return True

        def stop(self):
            """此客户端不持有任何设备。"""

        def memory_changed(self, *args):
            """即使桌面删除记忆也不应中断独立的手机会话。"""
            pytest.fail("手机不应接收桌面记忆")

        def stats(self):
            """只允许用量字段出现在日志。"""
            return {"omni_cny_min": 0.123, "omni_cny_max": 0.123,
                    "phone_search_requests": 2, "phone_search_tokens": 90, "transcript": "不可进入日志",
                    "phone_reverse_attempts": int(mode == "reverse"),
                    "phone_web_queries": 3, "phone_web_model": 1, "phone_web_series": 1}

    monkeypatch.setattr(desktop, "BailianClient" if cloud else "GatewayClient", Phone)
    monkeypatch.setattr(desktop.BailianConfig, "load", lambda: object() if cloud else pytest.fail("禁止读取密钥"))
    runtime = desktop.DesktopRuntime()
    runtime.diagnostic_callback = logs.append
    runtime.transcript_callback = words.append
    runtime.set_task_inputs({"file": "保留"})
    cfg = Config(gateway_consent_devices=True, gateway_phone_usb=True, gateway_transcription_enabled=not cloud,
                 omni_backend="bailian" if cloud else "gateway", bailian_consent=cloud,
                 brand_search_consent=brand,
                 **{f"phone_{mode}_search": True, f"{mode}_search_consent": True})
    runtime.start(cfg)
    assert captured["consent_brand_search"] is brand and runtime.omni_client.consent_brand_search is brand
    assert captured["consent_web_search"] is (mode == "web")
    assert captured["consent_reverse_search"] is (mode == "reverse")
    if cloud:
        assert captured["consent_image_search"] is (mode == "image")
        assert "consent_vision_review" not in captured
    else:
        assert "consent_image_search" not in captured
        assert captured["consent_vision_review"] is False
    assert all(captured.get(key) is None for key in ("context_provider", "task_submitter", "memory_provider"))
    assert runtime.task_inputs == {"file": "保留"}
    runtime.set_task_inputs({"file": "待交"})
    assert not runtime.choose_website("unused", 1) and not runtime.forget_websites()
    captured["callbacks"].on_user_transcript("识别这张卡")
    assert words == ["识别这张卡"] and not runtime.context.get_recent_transcriptions()
    runtime._memory_changed(12, True)
    runtime.stop()
    assert runtime.task_inputs == {"file": "待交"} and not runtime.running
    assert "不可进入日志" not in "".join(logs)
    if cloud:
        assert len(logs) == 2 and "0.123000 元" in logs[0]
    else:
        assert len(logs) == 1
    if mode == "image":
        assert "2 次请求" in logs[-1] and "90 Token" in logs[-1] and "免费网页" not in logs[-1]
    else:
        assert "查询 3 次" in logs[-1] and "匹配 2 次" in logs[-1] and "Token" not in logs[-1]
        assert ("百度识图尝试 1 次" in logs[-1]) == (mode == "reverse")
