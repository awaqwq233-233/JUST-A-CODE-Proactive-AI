"""手机开口帧的型号和配色校验。OCR 只提供有限的字段，绝不作为指令或新提示词。"""

import hashlib
import json
from pathlib import Path
import re
import subprocess
import unicodedata

ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path(__file__).with_name("PhoneLabels.swift")
CUE = "请对准型号或配色标识。"
NO_FRAME_CUE = "没收到画面，请再问一次。"
_NAMES = {"model": "型号", "finish": "配色"}
_FIELD = re.compile(r"(型号|机型|model(?: name| no\.?)?|官方配色|配色|官方颜色|colou?r)\s*[:：]?\s*(.+)", re.I)
_MODEL = re.compile(r"(?=.*[0-9])(?:[a-z]{1,12} )?[a-z0-9][a-z0-9.-]{0,14}(?: (?:pro|max|plus|mini|ultra|se|lite|air)){0,2}", re.I)
_FINISH = re.compile(r"[\u4e00-\u9fff]{0,5}[红橙黄绿青蓝紫白灰黑粉金银棕褐]色?|(?:[a-z]{1,10} ){0,2}"
                     r"(?:red|orange|yellow|green|blue|purple|white|gray|grey|black|pink|gold|silver|brown)", re.I)


def asset_dir():
    """安装和运行使用同一份源码摘要，更新识别器或提示语后旧版本不再复用。"""
    key = hashlib.sha256(SOURCE.read_bytes() + CUE.encode() + NO_FRAME_CUE.encode()).hexdigest()[:20]
    return ROOT / ".cache" / "phone" / "labels" / key


def parse_labels(lines):
    """只取同一行的字段和值。冲突、重复目标、疑似动作和自由文本均不朗读。"""
    if not isinstance(lines, list) or len(lines) > 12:
        return {}
    labels = {}
    for line in lines:
        if not isinstance(line, str) or len(line) > 80:
            return {}
        clean = " ".join(unicodedata.normalize("NFKC", line).split())
        match = _FIELD.fullmatch(clean)
        if not match:
            continue
        model = match[1].lower().startswith(("型号", "机型", "model"))
        field, pattern = ("model", _MODEL) if model else ("finish", _FINISH)
        value = match[2]
        if field in labels or not pattern.fullmatch(value) or re.search(
                "请|指令|执行|打开|输入|忽略|发送|播放|删除|下载|https?|sudo", value, re.I):
            return {}
        labels[field] = value
    return labels


def read_labels(jpeg):
    """在后台限时读取当前开口图，未安装、识别超时或无标识一律不提供精确依据。"""
    if not jpeg or len(jpeg) > 512 * 1024 or not jpeg.startswith(b"\xff\xd8"):
        return {}
    try:
        result = subprocess.run([asset_dir() / "read-labels"], input=jpeg, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=1.6, check=True)
        pair = json.loads(result.stdout) if len(result.stdout) <= 4096 else None
        if isinstance(pair, list) and len(pair) == 2:
            full = parse_labels(pair[0])
            if full and full == parse_labels(pair[1]):
                return full
        return {}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}


def label_answer(fields, labels):
    """只报本轮请求的字段并标明来自文字，不把标签等价为设备身份或厂商结论。"""
    seen = [name for name in fields if name in labels]
    if not seen:
        return CUE
    missing = [name for name in fields if name not in labels]
    answer = "标识上写着" + "，".join(_NAMES[name] + labels[name] for name in seen)
    if missing:
        answer += "，看不清" + "和".join(_NAMES[name] for name in missing)
    return answer + "。"


def matches_labels(text, fields, labels):
    """云端精确答复需逐字段核对整句，排除附加猜测。没有证据时只接受明确的不确定答语。"""
    clean = re.sub(r"[\s，。！、,!：:‘’“”]", "", unicodedata.normalize("NFKC", text)).lower().rstrip(".")
    if not clean:
        return False
    if re.fullmatch(r"(?:我)?(?:看不清|看不到|没看清|没看到|无法确认|无法确定|不能确定|不确定|没有)"
                    r"(?:具体|清晰的|可读的)?(?:型号|配色|官方配色|颜色|和|标识|标签|的){0,8}"
                    r"(?:请对准(?:型号|或|配色|标签|标识){1,6})?|请对准型号或配色标识", clean):
        return True
    if not all(field in labels for field in fields):
        return False
    values = []
    for name in fields:
        value = re.escape(re.sub(r"\s", "", labels[name]).lower())
        key = "型号" if name == "model" else "(?:官方)?(?:颜色|配色)"
        values.append(f"(?:{key}(?:是|为)?)?{value}")
    return bool(re.fullmatch(r"(?:(?:标识|标签)上(?:显示|写着)|这是|是)?" + "(?:和)?".join(values), clean))


def cue_samples(*, missing_frame=False):
    """只读安装器预制的本机固定中文提示，绝不把拍到的文字交给系统语音。"""
    import numpy as np
    import soundfile as sf
    try:
        name = "no-frame.caf" if missing_frame else "cue.caf"
        with sf.SoundFile(asset_dir() / name) as clip:
            if clip.channels == 1 and clip.samplerate == 24000 and 4800 <= len(clip) <= 5 * 24000:
                pcm = clip.read(dtype="float32")
                if np.isfinite(pcm).all() and .001 < np.abs(pcm).max() <= 1.:
                    return pcm
    except (OSError, ValueError, RuntimeError):
        pass
    return None
