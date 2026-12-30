"""轻量桌面运行时；Gateway 路径不导入旧 Whisper/YOLO/PyAudio 栈。"""

from contextlib import contextmanager
from pathlib import Path
import sys
import threading

from .gateway_client import GatewayClient, GatewayCallbacks, ROOT
from .bailian_client import BailianClient
from .bailian_config import BailianConfig
from .bailian_usage import cost_note
from .dialogue import voice_event
from src.utils.context import SharedContext
from src.brain.model_config import MODEL, LOCAL_MODELS, CLOUD_MODELS


def phone_notices():
    """两端共用本机复核与外部检索说明，各项授权互相独立。"""
    from .phone_search import CONSENT
    from .phone_web import REVERSE_CONSENT, WEB_CONSENT
    return {
        "review": dict(label="本次用 9B 复核画面",
                       hint="需在本机 LM Studio 预先加载 qwen3.5-9b，回答可能稍慢。",
                       body="只复核你开口时的同一张图。沿用本机 LM Studio 地址，只用已加载的 qwen3.5-9b。"
                            "未加载、忙碌或超时保留原答。不自动加载，不切换任务大脑，不增加联网权限。"),
        "cloud": "语音问答在本机和百炼都检测到开口时尝试发送一张手机画面，旁人讲话也可能触发。"
                 "手动测试画面也可能单独向百炼发送当前一张图。"
                 "为保持音色一致，续播提示、算式、品牌、型号和已授权的任务短答可能另发给百炼合成并计费。",
        "reverse": dict(label="百度识图＋必应", title="本次允许向百度发送图片并用必应核对？", body=REVERSE_CONSENT,
                        brand="单问品牌且本机难辨时，也向百度传图、用必应核对",
                        hint="语音或手动测试查型号时向百度识图发送一张去除元数据的中央裁剪图。必应只收产品词，公开图片在 Mac 比对。"),
        "web": dict(label="仅必应", title="本次允许免费网页搜索？", body=WEB_CONSENT,
                    brand="单问品牌且本机难辨时，也向必应发送产品词",
                    hint="仅向必应发送受限产品词，不向必应传图。公开图片在 Mac 比对。"),
        "image": dict(label="百炼图搜图（另计费）", title="本次允许百炼图搜图？", body=CONSENT,
                      brand="单问品牌且本机难辨时，也向百炼传图搜索（另计费）",
                      hint="语音或手动测试问型号时，额外向百炼发送所选画面的中央区域，按用量另计费。"),
        "off": dict(label="关闭联网搜索", hint="语音和手动测试问型号时均不额外联网搜图。"),
    }


class DesktopCallbacks(GatewayCallbacks):
    """桥接 Gateway 状态、原生音频与独立的对话文本。"""

    def __init__(self, runtime):
        """持有当前运行时和共享上下文。"""
        self.runtime = runtime

    def on_state(self, state, info=None):
        """显示重连状态，在异常时恢复 GUI 可启动状态。"""
        print(f"[{self.runtime.voice_name}] {state}" + ("（采集暂停）" if state == "reconnecting" else ""))
        self.runtime.state = state
        if state in {"connecting", "reconnecting", "closed", "error"}:
            self.runtime.finish_reply()
        ctx = self.runtime.context
        if state in {"connecting", "reconnecting", "closed", "error", "ready"}:
            ctx.is_listening = ctx.is_speaking = ctx.is_thinking = False
        if state == "error":
            self.runtime.running = False
            self.runtime.omni_mode = False
            self.runtime.notify(False)

    def on_listen(self):
        """同步聆听状态灯。"""
        self.runtime.finish_reply()
        self.runtime.context.is_listening = True
        self.runtime.context.is_speaking = False

    def on_audio_chunk(self, pcm_bytes):
        """同步原生音频播放状态灯。"""
        self.runtime.context.is_speaking = True
        self.runtime.context.is_listening = False

    def on_text_delta(self, text):
        """将回复增量交给独立文本回调，终端调用保留标准输出。"""
        if self.runtime.text_callback:
            self.runtime.text_callback(text)
        else:
            print(text, end="", flush=True)

    def on_error(self, error):
        """打印不含原始媒体的异常类型。"""
        message = f"[{self.runtime.voice_name}] 错误：{error}"
        if self.runtime.diagnostic_callback:
            self.runtime.diagnostic_callback(message)
        else:
            print(message)

    def on_user_transcript(self, text):
        """仅缓存确认的用户原话，独立投递至 GUI，不混入助手增量。"""
        if self.runtime.voice_name == "Gateway" and not getattr(self.runtime.omni_client, "phone_usb", False):
            self.runtime.context.push_transcription(text)
        if self.runtime.transcript_callback:
            self.runtime.transcript_callback(text)
        else:
            print(f"\n[bo s s] {text}", flush=True)

    def on_task_event(self, state, detail):
        """同步大脑进度和真实报告；错误不宣称任务已完成。"""
        if detail.get("managed") and getattr(self.runtime.omni_client, "phone_usb", False):
            pass  # 后台进度不能盖住当前的聆听、思考与播报状态。
        elif state == "running":
            self.runtime.context.is_thinking = True
        elif state in ("completed", "submitted", "partial", "failed", "no_answer", "needs_input", "deferred", "error", "cancelled", "paused"):
            self.runtime.context.is_thinking = False
        if self.runtime.task_callback:
            self.runtime.task_callback(state, detail)
        else:
            source = "语音" if voice_event(state, detail) else "大脑"
            value = detail.get("path") or detail.get("answer") or detail.get("code", "")
            print(f"\n[{source}] {state}：{value}", flush=True)


class GatewayRuntime:
    """独立 Gateway 桌面适配器，生命周期由 GUI 控制。"""

    def __init__(self, context=None, on_state_change=None):
        """绑定上下文，不访问网络或设备。"""
        self.context, self.on_state_change = context or SharedContext(), on_state_change
        self.state = "stopped"
        self.voice_name = "Gateway"
        self.text_callback = self.reply_finished_callback = None
        self.transcript_callback = self.task_callback = None
        self.diagnostic_callback = None
        self.running = self.omni_mode = False
        self.omni_client = None
        self.task_inputs = {}
        self.application_closing = threading.Event()
        self.tasks = None
        self.brain_url = "http://127.0.0.1:12345"
        self.brain_model = MODEL
        self._assistant_lock = threading.RLock()
        self._inputs_lock = threading.Lock()
        self._phone_desk, self._overview = None, {}
        self.memory = None

    def start_memory(self):
        """应用级记忆生命周期独立于语音；构造只启动后台，不等待磁盘或模型。"""
        with self._assistant_lock:
            if self.application_closing.is_set():
                raise RuntimeError('程序正在退出')
            if self.memory is None:
                from src.memory.longterm.service import MemoryService
                self.memory = MemoryService(base_url=self.brain_url, on_event=self._memory_event,
                                            on_change=self._memory_changed)
            return self.memory

    def _memory_event(self, state, detail):
        """记忆事件不改变任务忙碌状态；通过已有信号送往界面。"""
        if self.task_callback:
            self.task_callback(state, detail)

    def _memory_changed(self, revision, invalidated):
        """更正删除后清除旧用户上下文，并要求语音客户端刷新已注入事实。"""
        if invalidated:
            with self.context._lock:
                self.context._transcriptions.clear()
        client = self.omni_client
        if not getattr(client, "phone_usb", False) and hasattr(client, "memory_changed"):
            client.memory_changed(revision, invalidated)

    def _memory_context(self):
        """初始化仅注入版本化有效记忆，防止旧转写在删除后重新进入提示。"""
        return self.memory.bootstrap() if self.memory else ''

    def notify(self, running):
        """向 GUI 发布启动/停止结果。"""
        if self.on_state_change:
            self.on_state_change(running)

    def start(self, config):
        """按本次授权只构造一个语音客户端；手机工具与摄像、付费音画及搜图分别授权。"""
        if config.omni_backend not in {"gateway", "bailian"}:
            raise ValueError("旧 MiniCPM 后端已移除，请选择本地 Gateway 或百炼")
        if self.omni_client is not None:
            raise RuntimeError("上一客户端尚未释放，请先停止")
        if sys.version_info[:2] != (3, 11):
            self.notify(False)
            raise RuntimeError("方案 B Gateway GUI 必须使用 Python 3.11 环境")
        if not config.gateway_consent_devices:
            print("[Gateway] 请先授权使用设备并戴好耳机。")
            self.notify(False)
            return
        cloud = config.omni_backend == "bailian"
        if cloud and not config.bailian_consent:
            raise ValueError("请先明确同意向百炼发送本次会话的音画")
        config.validate_phone_search()
        config.validate_phone_tools()
        config.validate_phone_vision_review()
        if config.brain_model != self.brain_model:
            raise ValueError("大脑选择已变化，请在工作台重新确认")
        self.voice_name = "百炼" if cloud else "Gateway"
        media = dict(callbacks=DesktopCallbacks(self), phone_usb=config.gateway_phone_usb,
                     consent_web_search=config.phone_web_search, consent_reverse_search=config.phone_reverse_search,
                     consent_brand_search=config.brand_search_consent,
                     consent_devices=True, input_device=config.gateway_input_device,
                     output_device=config.gateway_output_device, camera=config.gateway_camera,
                     video_fps=config.omni_fps, video_enabled=config.omni_video_enabled,
                     mic_gain=config.omni_mic_gain, session_seconds=config.gateway_session_seconds,
                     retry_limit=config.gateway_retry_limit)
        try:
            if config.phone_tools:
                from .phone_work import PhoneDesk
                self._phone_desk = PhoneDesk(self, cloud_voice=cloud)
                media["phone_work_factory"] = self._phone_desk.open
            if cloud:
                self.omni_client = BailianClient(settings=BailianConfig.load(), consent_cloud=True,
                                                 consent_image_search=config.phone_image_search, **media)
            else:
                self.brain_url = config.gateway_brain_url
                self.omni_client = GatewayClient(
                    url=config.gateway_url, ref_audio_path=ROOT / Path(config.omni_ref_audio),
                    context_provider=None if config.gateway_phone_usb else self._memory_context,
                    transcription_enabled=config.gateway_transcription_enabled,
                    consent_vision_review=config.phone_vision_review,
                    whisper_model_dir=config.whisper_model_dir, brain_url=config.gateway_brain_url,
                    brain_model=self.brain_model,
                    task_submitter=None if config.gateway_phone_usb else self.accept_voice_task,
                    memory_provider=None if config.gateway_phone_usb else self.start_memory, **media)
            self.running = self.omni_mode = True
            if not self.omni_client.start(timeout=180):
                self.stop()
                return
            pipeline = self._desktop_pipeline()
            if pipeline:
                pipeline.set_task_inputs(self.task_inputs)
                self.task_inputs = {}
            self.notify(True)
        except Exception:
            self.stop()
            raise

    def stop(self):
        """关闭客户端和设备，保留外部 Gateway/Worker/Metal 后端。"""
        self.running = self.omni_mode = False
        desk, self._phone_desk = self._phone_desk, None
        if desk:
            desk.close()
        self.finish_reply()
        client = self.omni_client
        if client:
            client.stop()
            if self.omni_client is client:
                self.omni_client = None
                cloud = self.voice_name == "百炼"
                web = (getattr(client, "consent_web_search", False) is True
                       or getattr(client, "consent_reverse_search", False) is True)
                image = getattr(client, "consent_image_search", False) is True
                stats = client.stats() if cloud or web or image else {}
                if cloud and (note := cost_note(stats)):
                    (self.diagnostic_callback or print)(f"[百炼] {note}")
                if web:
                    from .phone_web import web_search_note
                    (self.diagnostic_callback or print)(web_search_note(stats))
                elif image:
                    from .phone_search import search_note
                    (self.diagnostic_callback or print)(search_note(stats))
        self.state = "stopped"
        self.context.is_listening = self.context.is_speaking = self.context.is_thinking = False
        self.notify(False)

    def finish_reply(self):
        """结束一段模型文本，GUI 回调负责排队到主线程。"""
        if self.reply_finished_callback:
            self.reply_finished_callback()

    def _desktop_pipeline(self):
        """隔离桌面直接派发与手机工具会话。手机资料只能由已授权任务入口按需领取。"""
        client = self.omni_client
        return None if getattr(client, "phone_usb", False) else getattr(client, "_pipeline", None)

    def choose_website(self, token, index):
        """把 GUI 选择交回当前管线验证，不在桌面线程打开候选 URL。"""
        pipeline = self._desktop_pipeline()
        return bool(pipeline and pipeline.choose_website(token, index))

    def forget_websites(self):
        """缓存清理由后台任务完成，不在 Qt 主线程读取缓存。"""
        pipeline = self._desktop_pipeline()
        return bool(pipeline and pipeline.forget_websites())

    def set_task_inputs(self, inputs):
        """仅为下一项任务保留资料，切换模型时清除，避免带入另一条路径。"""
        pipeline = self._desktop_pipeline()
        if pipeline:
            pipeline.set_task_inputs(inputs)
        else:
            with self._inputs_lock:
                self.task_inputs = inputs

    @contextmanager
    def reserve_phone_inputs(self, *, actions_only=False):
        """仅操作时保留未引用的资料。受理失败原样归还，用户重新选择、清空或换大脑后不覆盖。"""
        empty = {}
        with self._inputs_lock:
            inputs, model = self.task_inputs, self.brain_model
            if inputs:
                self.task_inputs = empty
        restore = inputs
        try:
            yield {"actions": inputs.get("actions")} if actions_only else inputs
            # 一次授权不跨任务续用，未使用的资料仍可由之后的明确请求领取。
            restore = {k: v for k, v in inputs.items() if k != "actions"} if actions_only else {}
        finally:
            with self._inputs_lock:
                if restore and self.task_inputs is empty and model == self.brain_model:
                    self.task_inputs = restore

    def test_phone_view(self, kind):
        """二级测试菜单不创建新设备，只向同一在听会话提交两种固定请求。"""
        client = self.omni_client
        test = getattr(client, "test_phone_view", None)
        return bool(kind in ("scene", "model") and self.running and getattr(client, "phone_usb", False)
                    and callable(test) and test(kind))

    def task_overview(self):
        """展示现有后台任务，不因一次 UI 刷新启动模型或等待任务落盘。"""
        if self.tasks:
            overview = self.tasks.overview()
            if overview is not None:
                self._overview = overview
        return dict(self._overview)

    def phone_event(self, state, detail):
        """即时工具和记忆结果仅展示在本机，语音由签发的短回执统一提供。"""
        DesktopCallbacks(self).on_task_event(state, detail)

    def select_brain(self, model):
        """GUI 确认后立即切换新任务的模型，已提交任务仍绑定原模型。"""
        if model not in LOCAL_MODELS:
            if model not in CLOUD_MODELS:
                raise ValueError("未知的大脑模型")
            BailianConfig.load().validate()
        if model != self.brain_model:
            self.set_task_inputs({})
            self.brain_model = model

    def start_tasks(self):
        """建立与语音独立的任务管理器，允许不打开设备时恢复和执行任务。"""
        with self._assistant_lock:
            if self.application_closing.is_set():
                raise RuntimeError("程序正在关闭")
            if self.tasks is None:
                from src.brain.agent.task_manager import TaskManager
                from src.brain.agent.task_store import TaskStore
                from src.brain.agent.durable import DurableTaskRunner
                from PySide6.QtCore import QStandardPaths
                store = TaskStore()
                self.tasks = TaskManager(store, DurableTaskRunner(store, memory_provider=self.start_memory,
                    brain_config=lambda: (self.brain_model, self.brain_url),
                    desktop_directory=QStandardPaths.writableLocation(QStandardPaths.DesktopLocation)), self._managed_event)
            self.tasks.start()
        return self.tasks

    def _managed_event(self, state, detail):
        """完成通知始终到GUI；原生播报只交给当前仍有效的语音管线。"""
        desk = self._phone_desk
        if desk is not None:
            desk.event(state, detail)
        if state == "stage_status":
            return
        detail = {key: value for key, value in detail.items()
                  if key not in ('phone_session', 'phone_summary', 'phone_revision')}
        DesktopCallbacks(self).on_task_event(state, detail)
        pipeline = self._desktop_pipeline()
        if pipeline:
            pipeline.deliver_managed(state, detail)

    def accept_voice_task(self, text, inputs=None, source=None):
        """仅接受语音管线已核验的完整任务，不重新解析或扩大原句授权。"""
        return self._submit_selected(text, inputs, source or {'kind': 'voice'}, self.brain_model)

    def _submit_selected(self, text, inputs, source, model):
        """锁定提交时的具体型号，云端不接收任何长期记忆引用。"""
        source = dict(source, brain_model=model)
        if model in CLOUD_MODELS:
            source.pop('memory_refs', None)
        return self.start_tasks().submit(text, inputs, source)

    def submit_task(self, text, inputs=None, *, expected_model=None, on_receipt=None):
        """返回是否已投递到记忆队列。可选回执在真正受理后才传 None，拒绝时传原因。"""
        selected = inputs if inputs is not None else self.task_inputs
        model = self.brain_model
        if expected_model is not None and expected_model != model:
            raise ValueError("任务模型已变化，请重新核对")
        memory = self.start_memory()

        def after_memory(result):
            """记忆请求直接交付；其它文字任务保留原授权范围并送入持久任务管理器。"""
            if self.application_closing.is_set():
                if on_receipt:
                    on_receipt('程序正在退出，未确认任务受理。')
                return
            if result.get('handled'):
                if on_receipt:
                    if result.get('status') == 'failed':
                        on_receipt('记忆服务未完成本次请求，请核对后再试。')
                        return
                    on_receipt(None)
                self._memory_event('memory_answer', {'managed': True, 'answer': result.get('answer', '')})
                return
            try:
                self._submit_selected(text, selected, {'kind': 'gui', 'memory_refs': [
                    {'id': fact['id'], 'revision': fact['revision']} for fact in result.get('facts', [])]}, model)
            except Exception as error:
                if on_receipt:
                    on_receipt(str(error))
                else:
                    DesktopCallbacks(self).on_task_event('rejected', {'answer': str(error)})
            else:
                if on_receipt:
                    on_receipt(None)
        try:
            from .task_pipeline import route_task
            memory.offer(text, {'kind': 'gui', 'task': model in CLOUD_MODELS or bool(route_task(text))}, after_memory)
            self.task_inputs = {}
            return True
        except Exception as error:
            if on_receipt:
                raise
            DesktopCallbacks(self).on_task_event('rejected', {'answer': str(error)})
            return False

    def cancel_task(self):
        """无编号的取消只撤回前台单步操作及其播报。后台任务必须通过任务编号单独控制。"""
        pipeline = self._desktop_pipeline()
        if pipeline:
            if pipeline.on_invalidate:
                pipeline.on_invalidate()
            if pipeline.busy:
                pipeline.invalidate()
                pipeline.begin_session()

    def close(self):
        """关闭应用先释放媒体，再保存并停止任务调度；重开时自动恢复安全任务。"""
        self.application_closing.set()
        self.stop()
        if self.tasks:
            self.tasks.close()
        if self.memory:
            self.memory.close()


class DesktopRuntime(GatewayRuntime):
    """桌面只启动所选的语音客户端，显式文字任务仍独立运行。"""
