"""百炼实时音色。复刻是独立的显式操作，普通启动只读本地选择。"""

import base64
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
import hashlib
from http.client import HTTPException, HTTPSConnection
import io
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import wave

from . import bailian_config
from .bailian_config import MODEL

DEFAULT_VOICE = "Tina"
REFERENCE = Path(__file__).resolve().parents[2] / "voices/silverwalf_voice.wav"
REFERENCE_SHA = "aa3efb4ea644df9c7aefaf9f3bc4a28fd76335a8a1c7c94c4beb9704cc6884e6"
ENDPOINT = "/api/v1/services/audio/tts/customization"
CONSENT = ("仅将项目内的 voices/silverwalf_voice.wav 上传到当前百炼业务空间，创建可重复使用的银狼音色。"
           "创建可能计费。请确认已获准在云端复刻此声音。不会开启麦克风或摄像头。")


@dataclass(frozen=True, repr=False)
class Selection:
    """空标识表示尚未创建，未确认的请求只能先查结果。"""

    voice: str = ""
    enabled: bool = False
    pending: bool = False

    def public(self):
        """只向界面提供状态和可执行的下一步，不发送专属音色 ID。"""
        if self.pending:
            return dict(label="Tina · 复刻待核对", action="recover", button="核对创建结果")
        if self.enabled:
            return dict(label="银狼 · 已复刻", action="default", button="切回 Tina")
        if self.voice:
            return dict(label="Tina", action="enable", button="使用银狼")
        return dict(label="Tina", action="create", button="创建并使用银狼…")


def _name(settings):
    """用业务空间、目标模型与固定音频摘要区分音色，凭据轮换不改变绑定。"""
    value = f"{settings.api_host}|{MODEL}|{REFERENCE_SHA}"
    return "jac" + hashlib.sha256(value.encode()).hexdigest()[:13]


def _path(settings):
    """将音色索引与 API Key 分开，切换空间后保留原空间的设置。"""
    return bailian_config.CONFIG_PATH.with_name(f"bailian-voice-{_name(settings)}.json")


def _matches(settings, voice):
    """校验专属名称及服务端生成的标识，拒绝其他音色和任意文本。"""
    return isinstance(voice, str) and bool(re.fullmatch(
        rf"qwen-omni-vc-{_name(settings)}-voice-[a-zA-Z0-9_-]{{1,96}}", voice))


def selection(settings):
    """仅读取当前空间的私有状态。损坏时先报错，避免静默改音色或重复创建。"""
    try:
        raw = json.loads(_path(settings).read_text(encoding="utf-8"))
        state = Selection(**raw)
        if (type(state.pending) is not bool or type(state.enabled) is not bool
                or (state.pending and state != Selection(pending=True))
                or (not state.pending and not _matches(settings, state.voice))):
            raise ValueError
        return state
    except FileNotFoundError:
        return Selection()
    except (OSError, ValueError, TypeError):
        raise ValueError("无法读取百炼音色配置，请检查本机 secrets 目录") from None


def selected_voice(settings):
    """进入会话时固定一次选择，基础音色不读取参考 WAV。"""
    state = selection(settings)
    return state.voice if state.enabled else DEFAULT_VOICE


def controls(settings):
    """按需构建两套工作台共用的无密钥状态；未保存凭据时不允许复刻。"""
    if not settings.api_key or not settings.api_host:
        return dict(label="Tina", action="", button="请先保存百炼配置")
    try:
        return selection(settings).public()
    except ValueError as error:
        return dict(label="配置异常", action="", button="暂不可用", message=str(error))


def manage(settings, action, consent):
    """给后台工作线程返回更新后的按钮状态和脱敏提示，不向窗口传递异常对象。"""
    try:
        if bailian_config.BailianConfig.load() != settings:
            raise ValueError("百炼配置已变化，请重新打开配置窗口")
        message = change(settings, action, consent=consent)
    except ValueError as error:
        message = str(error)
    except OSError:
        message = "无法读写音色配置或参考音，请检查文件权限并核对创建结果"
    return dict(controls(settings), message=message)


def _save(settings, state):
    """以仅本人可读写的临时文件原子发布，创建前先持久化待核对标记。"""
    path = _path(settings)
    handle = NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False)
    tmp = Path(handle.name)
    try:
        with handle:
            json.dump(asdict(state), handle)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def _exclusive(settings):
    """串行管理同一业务空间的创建和切换，进程退出后系统自动释放锁。"""
    path = _path(settings)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError("百炼音色正在处理中，请稍后核对结果") from None
        yield


def reference_wav():
    """只接受仓库已登记的单声道模板，校验将要发送的同一份内存数据。"""
    if REFERENCE.is_symlink() or not REFERENCE.is_file():
        raise ValueError("缺少已登记的银狼参考音")
    with REFERENCE.open("rb") as source:
        data = source.read(7_500_001)
    if hashlib.sha256(data).hexdigest() != REFERENCE_SHA:
        raise ValueError("银狼参考音校验不符，未上传")
    with wave.open(io.BytesIO(data), "rb") as reader:
        if (reader.getsampwidth() != 2 or reader.getnchannels() != 1 or reader.getframerate() < 24000
                or not 3 <= reader.getnframes() / reader.getframerate() <= 60):
            raise ValueError("银狼参考音格式不符合百炼要求")
    return data


class Rejected(ValueError):
    """服务端明确拒绝的请求不保留待核对标记。"""


def _forbidden_message(response):
    """仅识别已知的 403 错误码，不向界面转发服务端正文或账户信息。"""
    try:
        body = json.loads(response.read(16384))
    except (HTTPException, OSError, ValueError, RecursionError):
        body = None
    code = body.get("code") if isinstance(body, dict) else None
    if code == "AllocationQuota.FreeTierOnly":
        return ("百炼「免费额度用完即停」已拦截音色请求（HTTP 403）。请在电脑端百炼控制台"
                "「免费额度」查看 qwen-voice-enrollment。关闭该保护后，后续调用可能按量计费。")
    if code == "Model.AccessDenied":
        return ("百炼拒绝音色请求（HTTP 403）。请在该业务空间的「模型列表」核对 "
                "qwen-voice-enrollment 的模型调用权限及 API Key 授权范围。")
    return "百炼拒绝音色请求（HTTP 403）。请核对 qwen-voice-enrollment 的权限和额度。"


def _post(settings, fields):
    """只访问校验过的业务空间，禁重定向、自动重发和原始错误回显。"""
    settings.validate()
    payload = {"model": "qwen-voice-enrollment", "input": fields}
    if fields["action"] == "create":
        payload["parameters"] = {"voice_clone_mode": "normal", "skip_audio_process": False}
    try:
        with closing(HTTPSConnection(settings.api_host, timeout=35)) as client:
            client.request("POST", ENDPOINT, body=json.dumps(payload).encode("utf-8"),
                           headers={"Authorization": "Bearer " + settings.api_key, "Content-Type": "application/json"})
            with client.getresponse() as response:
                if response.status == 403:
                    raise Rejected(_forbidden_message(response))
                if response.status in (400, 401, 413, 422, 429):
                    raise Rejected(f"百炼拒绝音色请求（HTTP {response.status}），请检查权限、配额和音频要求")
                if response.status != 200:
                    raise HTTPException
                raw = response.read(262145)
                if len(raw) > 262144:
                    raise HTTPException
                output = json.loads(raw)["output"]
                if not isinstance(output, dict):
                    raise HTTPException
                return output
    except Rejected:
        raise
    except (HTTPException, OSError, KeyError, TypeError, ValueError):
        raise ValueError("未确认百炼音色请求结果，请核对创建结果，不会自动重传") from None


def _find(settings):
    """只匹配本模板和模型，分页异常时不冒险重建；不保存其他音色列表。"""
    for page in range(10):
        result = _post(settings, {"action": "list", "page_size": 100, "page_index": page})
        rows = result.get("voice_list")
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError("未能核对百炼音色列表")
        for row in rows:
            if row.get("target_model") == MODEL and _matches(settings, row.get("voice")):
                return row["voice"]
        if len(rows) < 100:
            return None
    raise ValueError("音色列表过长，未能完成核对")


def change(settings, action, *, consent=False):
    """执行一次显式操作。创建和恢复均不启动语音，切回 Tina 不删除云端资源。"""
    settings.validate()
    if action == "create" and consent is not True:
        raise ValueError("需单独同意上传已授权的参考音并创建云端音色")
    with _exclusive(settings):
        state = selection(settings)
        if action != state.public()["action"]:
            raise ValueError("音色状态已变化，请重新打开百炼配置")
        if action in ("enable", "default"):
            _save(settings, Selection(state.voice, action == "enable"))
        elif action == "recover":
            voice = _find(settings)
            if not voice:
                _path(settings).unlink()
                return "未查到对应音色，未上传。再次创建前请确认百炼控制台没有该记录。"
            _save(settings, Selection(voice, True))
        else:
            wav = reference_wav()
            voice = _find(settings)
            if not voice:
                encoded = base64.b64encode(wav).decode("ascii")
                if len(encoded) + 22 >= 10_000_000:
                    raise ValueError("参考音编码后超出百炼限制")
                _save(settings, Selection(pending=True))
                try:
                    response = _post(settings, {"action": "create", "target_model": MODEL,
                                                "preferred_name": _name(settings),
                                                "audio": {"data": "data:audio/wav;base64," + encoded}})
                except Rejected:
                    _path(settings).unlink()
                    raise
                voice = response.get("voice")
                if response.get("target_model") != MODEL or not _matches(settings, voice):
                    raise ValueError("百炼未确认目标模型和音色，请核对创建结果")
            _save(settings, Selection(voice, True))
        return "已切回 Tina，复刻音色仍保留" if action == "default" else "已选择银狼，下次启动百炼语音时生效"
