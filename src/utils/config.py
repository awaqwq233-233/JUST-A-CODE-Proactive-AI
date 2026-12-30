"""工作台会话选项。百炼密钥独立保存在本机，云端授权仅限当前启动。"""
import os
from dataclasses import dataclass
from src.brain.model_config import BRAIN_LABELS, CLOUD_MODELS, LOCAL_MODELS, MODEL, SMALL_MODEL, local_endpoint


def phone_tools_notice(model, voice):
    """两套工作台共用授权范围，分别说明任务大脑和实时语音会接收的内容。"""
    label = BRAIN_LABELS[model]
    if model in CLOUD_MODELS:
        hint = f"{label} 可联网，按用量计费。任务转写和必要工具结果会发给百炼。"
        scope = ("任务转写、粘贴文字和必要工具结果会发给百炼，按用量计费，多步任务可能多次调用。"
                 "云端大脑不能读取本地文件、微信和长期记忆，也不能操作电脑。")
    else:
        hint = f"{label} 可联网。在「后台任务 → 任务与资料」选择资料和操作范围。"
        scope = "本地大脑可使用你为本次任务授权的资料和 Mac 受限工具。电脑操作仍需单独授权。"
        if model == SMALL_MODEL:
            scope += "请在 LM Studio 预先加载本地 9B。仅选择它处理任务不会启用 9B 看图复核，也不会自动改用 35B。"
        elif voice != "bailian":
            scope += "未勾选本次 9B 复核时，已加载且空闲的本机 35B 还会复核部分视觉提问的同一帧，不自动加载模型。"
    scope += ("\n\n问物品价格、规格等时可自动联网。公开搜索可使用你问的检索词，必要时到科普中国或相关机构官网核实。"
              "从画面只提取受限的物名、材质、品牌或已核对的型号作为关键词。语音和搜图按各自的授权传输。")
    if voice == "bailian":
        scope += ("\n\n百炼还可能收到公开查询的简答，以及你问到的时间、电量、CPU、内存、数据盘容量、开机时间和时长，用于同音色播报并计费。"
                  "涉及本机私有资料时只播报状态，正文请在 Mac 查看。")
    return dict(title="本次允许用手机语音下达任务？", hint=hint,
                body=f"由 Qwen · {label}（{model}）处理明确的语音任务。按需联网，任务请求和结果保存在 Mac 任务中心。\n\n" + scope)


@dataclass
class Config:
    """GUI 所有采集与会话参数只在下一次启动生效。"""

    # 保留字段便于兼容既有 Gateway 调用；旧后端值不再可启动。
    omni_enabled: bool = True
    omni_backend: str = "gateway"
    bailian_consent: bool = False
    phone_web_search: bool = False
    web_search_consent: bool = False
    phone_reverse_search: bool = False
    reverse_search_consent: bool = False
    phone_image_search: bool = False
    image_search_consent: bool = False
    gateway_url: str = "ws://127.0.0.1:8006"
    gateway_session_seconds: int = 240
    gateway_retry_limit: int = 3
    gateway_consent_devices: bool = False
    gateway_input_device: int | None = None
    gateway_output_device: int | None = None
    gateway_camera: int = 0
    gateway_phone_usb: bool = False
    omni_ref_audio: str = "voices/silverwalf_voice.wav"
    omni_fps: int = 5
    omni_video_enabled: bool = True
    omni_mic_gain: float = 1.0
    gateway_transcription_enabled: bool = True
    whisper_model_dir: str = os.path.expanduser("~/.cache/jac/models/whisper-small")
    gateway_brain_url: str = "http://127.0.0.1:12345"
    brain_model: str = MODEL
    phone_tools: bool = False
    phone_tools_consent: bool = False
    brand_search_consent: bool = False
    phone_vision_review: bool = False

    def validate_phone_vision_review(self):
        """同帧复核只用本次本机手机会话的转写和视频，不复用任务或检索授权。"""
        if self.phone_vision_review is False:
            return
        if (self.phone_vision_review is not True or self.omni_backend != "gateway"
                or self.gateway_phone_usb is not True or self.gateway_consent_devices is not True
                or self.gateway_transcription_enabled is not True or self.omni_video_enabled is not True):
            raise ValueError("9B 复核需要本地语音、USB 手机、设备授权、视频和本地转写")
        # 复核可以和云端任务大脑并用，单独检查本机地址，不实例化任务模型。
        if not local_endpoint(self.gateway_brain_url):
            raise ValueError("9B 复核需要本机 LM Studio 地址，例如 http://127.0.0.1:12345")

    def validate_phone_tools(self):
        """只接受本次独立授权的手机任务。百炼自行转写，本地路径须开启 Whisper。"""
        if self.phone_tools is False and self.phone_tools_consent is False:
            return
        if (self.phone_tools is not True or self.phone_tools_consent is not True
                or self.gateway_phone_usb is not True or self.omni_backend not in ("gateway", "bailian")):
            raise ValueError("请仅在 USB 手机语音中单独确认本次任务授权")
        if self.omni_backend == "gateway" and self.gateway_transcription_enabled is not True:
            raise ValueError("本地手机语音任务需要开启转写与视觉问答")
        if self.brain_model not in (*LOCAL_MODELS, *CLOUD_MODELS):
            raise ValueError("未知的任务大脑，请重新选择")
        if self.brain_model in LOCAL_MODELS and not local_endpoint(self.gateway_brain_url):
            raise ValueError("本机任务需要 LM Studio 回环地址，例如 http://127.0.0.1:12345")

    def validate_phone_search(self):
        """品牌核对仅可附加在本次已授权的唯一检索方式上，不单独开启传输。"""
        modes = self.phone_web_search, self.phone_reverse_search, self.phone_image_search
        if sum(bool(value) for value in modes) > 1:
            raise ValueError("型号检索只能选一种方式，请单独确认本次授权")
        consents = self.web_search_consent, self.reverse_search_consent, self.image_search_consent
        if self.brand_search_consent is not False and (
                self.brand_search_consent is not True or self.gateway_consent_devices is not True
                or self.omni_video_enabled is not True or not any(modes)
                or any(mode is not consent for mode, consent in zip(modes, consents))):
            raise ValueError("单问品牌时联网核对需单独勾选，并确认本次检索方式")
        for enabled, consent, label in ((self.phone_web_search, self.web_search_consent, "免费网页搜索"),
                                        (self.phone_reverse_search, self.reverse_search_consent, "百度识图与必应核对")):
            if enabled is False:
                continue
            if (enabled is not True or consent is not True or self.gateway_phone_usb is not True
                    or self.omni_backend not in ("gateway", "bailian")):
                raise ValueError(f"请仅在手机语音中单独确认本次{label}")
            if self.omni_backend == "gateway" and self.gateway_transcription_enabled is not True:
                raise ValueError("本地免费网页搜索需要开启转写与视觉问答")
        if self.phone_image_search is not False and (
                self.phone_image_search is not True or self.image_search_consent is not True
                or self.gateway_phone_usb is not True or self.omni_backend != "bailian"):
            raise ValueError("请仅在百炼手机语音中单独确认本次图搜图")

    @classmethod
    def load(cls, *, overrides=None):
        """先选择本次明确指定的偏好，再解析其余环境值。授权不属于可覆盖的偏好。"""
        def device(value):
            """空设备编号表示系统默认，零号设备须原样保留。"""
            return None if value in (None, "") else int(value)

        def enabled(value):
            """兼容原有环境开关和入口传入的布尔值。"""
            return str(value).lower() not in {"0", "false", "no", "off"}

        fields = {
            "omni_backend": ("OMNI_BACKEND", str),
            "gateway_url": ("JAC_GATEWAY_URL", str),
            "gateway_session_seconds": ("JAC_GATEWAY_SESSION_SECONDS", int),
            "gateway_retry_limit": ("JAC_GATEWAY_RETRY_LIMIT", int),
            "gateway_input_device": ("JAC_INPUT_DEVICE", device),
            "gateway_output_device": ("JAC_OUTPUT_DEVICE", device),
            "gateway_camera": ("JAC_CAMERA", int),
            "omni_ref_audio": ("OMNI_REF_AUDIO", str),
            "omni_fps": ("OMNI_FPS", int),
            "omni_video_enabled": ("OMNI_VIDEO_ENABLED", enabled),
            "omni_mic_gain": ("OMNI_MIC_GAIN", float),
            "gateway_transcription_enabled": ("JAC_TRANSCRIPTION_ENABLED", enabled),
            "whisper_model_dir": ("JAC_WHISPER_MODEL_DIR", str),
            "gateway_brain_url": ("JAC_BRAIN_URL", str),
        }
        overrides = {} if overrides is None else overrides
        if set(overrides) - fields.keys():
            raise ValueError("只能覆盖采集和连接偏好，不能覆盖授权或其他设置")
        config = cls()
        for name, (key, parse) in fields.items():
            if name not in overrides and key not in os.environ:
                continue
            value = overrides[name] if name in overrides else os.environ[key]
            try:
                setattr(config, name, parse(value))
            except (ValueError, TypeError, OverflowError):
                raise ValueError(f"请检查 {key} 设置") from None
        # 保留旧配置读取接口。正式入口只核对当前命令或界面的设备授权。
        config.gateway_consent_devices = os.environ.get("JAC_CONSENT_DEVICES", "0").lower() in {"1", "true", "yes", "on"}
        return config
