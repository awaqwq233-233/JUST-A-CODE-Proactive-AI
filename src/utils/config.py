"""工作台会话选项。百炼密钥独立保存在本机，云端授权仅限当前启动。"""
import os
from dataclasses import dataclass
from src.brain.model_config import MODEL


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

    def validate_phone_search(self):
        """两个语音后端共用免费核对，云端可以单独改选付费图搜图。"""
        if sum(bool(value) for value in (self.phone_web_search, self.phone_reverse_search, self.phone_image_search)) > 1:
            raise ValueError("型号检索只能选一种方式，请单独确认本次授权")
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
    def load(cls):
        """读取 Gateway 环境变量；保留有效的 OMNI 采集设置命名。"""
        return cls(
            omni_backend=os.environ.get("OMNI_BACKEND", "gateway"),
            gateway_url=os.environ.get("JAC_GATEWAY_URL", "ws://127.0.0.1:8006"),
            gateway_session_seconds=int(os.environ.get("JAC_GATEWAY_SESSION_SECONDS", "240")),
            gateway_retry_limit=int(os.environ.get("JAC_GATEWAY_RETRY_LIMIT", "3")),
            gateway_consent_devices=os.environ.get("JAC_CONSENT_DEVICES", "0").lower() in {"1", "true", "yes", "on"},
            gateway_input_device=int(os.environ["JAC_INPUT_DEVICE"]) if os.environ.get("JAC_INPUT_DEVICE") else None,
            gateway_output_device=int(os.environ["JAC_OUTPUT_DEVICE"]) if os.environ.get("JAC_OUTPUT_DEVICE") else None,
            gateway_camera=int(os.environ.get("JAC_CAMERA", "0")),
            omni_ref_audio=os.environ.get("OMNI_REF_AUDIO", "voices/silverwalf_voice.wav"),
            omni_fps=int(os.environ.get("OMNI_FPS", "5")),
            omni_video_enabled=os.environ.get("OMNI_VIDEO_ENABLED", "1").lower() not in {"0", "false", "no", "off"},
            omni_mic_gain=float(os.environ.get("OMNI_MIC_GAIN", "1.0")),
            gateway_transcription_enabled=os.environ.get("JAC_TRANSCRIPTION_ENABLED", "1").lower() not in {"0", "false", "no", "off"},
            whisper_model_dir=os.environ.get("JAC_WHISPER_MODEL_DIR", os.path.expanduser("~/.cache/jac/models/whisper-small")),
            gateway_brain_url=os.environ.get("JAC_BRAIN_URL", "http://127.0.0.1:12345"),
        )
