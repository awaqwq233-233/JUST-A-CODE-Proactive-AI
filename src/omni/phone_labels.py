"""手机开口帧的型号和配色校验。OCR 只提供有限的字段，绝不作为指令或新提示词。"""

import asyncio
import hashlib
import json
from pathlib import Path
import re
import subprocess
import unicodedata

from .phone_fallback import valid_brand_hint, valid_hint

ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path(__file__).with_name("PhoneLabels.swift")
CUE = "这张图里，我还没分辨出你问的细节。"
TARGET_CUE = "请把要查的那一件放在画面中央，再问一次。"
NO_FRAME_CUE = "没收到画面，请再问一次。"
SEARCH_CUE = "我查一下相似款。"
SEARCH_MISS = "我查了相似款，还没分出具体型号。"
SEARCH_FAILED = "图搜图暂时不可用，稍后再试吧。"
WEB_FAILED = "网页搜索暂时不可用，稍后再试吧。"
_NAMES = {"model": "型号", "finish": "配色"}
_FIELD = re.compile(r"(型号|机型|model(?: name| no\.?)?|官方配色|配色|官方颜色|colou?r)\s*[:：]?\s*(.+)", re.I)
_MODEL = re.compile(r"(?=.*[0-9])(?:[a-z]{1,12} )?[a-z0-9][a-z0-9.-]{0,14}(?: (?:pro|max|plus|mini|ultra|se|lite|air)){0,2}", re.I)
_FINISH = re.compile(r"[\u4e00-\u9fff]{0,5}[红橙黄绿青蓝紫白灰黑粉金银棕褐]色?|(?:[a-z]{1,10} ){0,2}"
                     r"(?:red|orange|yellow|green|blue|purple|white|gray|grey|black|pink|gold|silver|brown)", re.I)


def asset_dir():
    """识别器按源码摘要隔离，与两种语音服务的音色缓存相互独立。"""
    key = hashlib.sha256(SOURCE.read_bytes()).hexdigest()[:20]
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
        value = re.sub(r"\s*[-‐‑–]\s*", "-", match[2]) if model else match[2]
        if field in labels or not pattern.fullmatch(value) or re.search(r"\d{8}", value) or re.search(
                r"请|指令|执行|打开|输入|忽略|发送|播放|删除|下载|https?|sudo|imei|serial|password|\bsn\b", value, re.I):
            return {}
        labels[field] = value
    return labels


class LabelReading(dict):
    """只让有字段名的读数作为精确依据。无字段名的产品印字单独降级为线索。"""

    def __init__(self, status, labels=None, hint=""):
        """状态供本机统计，文字只在本轮使用。"""
        super().__init__(labels or {})
        self.status, self.hint, self.brand = status, hint, ""
        self.category = ""
        self.product = None
        self.regions_safe = False
        self.trademark_words = ()


def _printed_codes(lines):
    """保留各个独立代号供冲突核对，避免把多个候选当成无字的可上传图片。"""
    found = []
    for raw in lines:
        value = " ".join(unicodedata.normalize("NFKC", raw).split())
        if re.search(r"型号|机型|model|SN\b|serial|IMEI|[/:@]|指令|序列号|密码", value, re.I):
            continue
        if re.search(r"\d{7}|^(?:USB|HDMI|CAT|DDR|IP)\d|^(?:A|V|U)\d{1,2}$", value, re.I):
            continue
        if re.fullmatch(r"(?=[A-Z0-9-]*\d)[A-Z]{1,5}-?\d{1,5}[A-Z][A-Z0-9-]{0,6}|"
                        r"[A-Z]{1,5}-\d{2,5}|[A-Z]{1,3}\d{2,4}|"
                        r"(?i:(?:iPhone|iPad|AirPods|Pixel|Galaxy|Redmi|Xiaomi|OPPO|vivo|Mate|ThinkPad)"
                        r" (?:[A-Z]|Pro )?\d{1,3}(?:S|T)?(?: (?:Pro|Max|Plus|Ultra|Mini|SE|Air)){0,2})", value):
            found.append(value)
    return found


def _agreed(values):
    """至少两个区域逐字相同。小字复读时至少有一个放大视图支持，大小写差异不算冲突。"""
    present = [v for v in values if v]
    if len(present) < 2 or (len(values) == 4 and not any(values[2:])):
        return ""
    return present[0] if len({v.casefold() for v in present}) == 1 else ""


def _reading(stdout):
    """正常字号核对两次，小字再核对两次。多物、矛盾或敏感行不触发额外联网。"""
    data = json.loads(stdout) if len(stdout) <= 8192 else None
    if not isinstance(data, dict) or type(data.get("blocked")) is not bool:
        return LabelReading("invalid")
    views = data.get("views")
    if (not isinstance(views, list) or len(views) not in (2, 4) or any(
            not isinstance(lines, list) or len(lines) > 12 or any(
                not isinstance(line, str) or len(line) > 80 for line in lines) for lines in views)):
        return LabelReading("invalid")
    reading = _fields(views, data["blocked"])
    if reading.status in {"unclear", "matched", "printed"}:
        from .dialogue import printed_brand
        from .phone_products import TYPES, blocked_view, mark_conflict, printed_product
        reading.regions_safe = not blocked_view(views)
        brands = [[name for line in lines if (name := printed_brand(line))] for lines in views]
        if all(len(names) <= 1 for names in brands):
            reading.brand = _agreed([names[0] if names else "" for names in brands])
        if "model" not in reading:
            reading.product = printed_product(views, _agreed)
            if reading.product is not None:
                from .phone_trademark import repeated_marks
                reading.trademark_words = repeated_marks(views)
            elif reading.brand and (not reading.regions_safe or mark_conflict(views, reading.brand)):
                # 同框多厂牌、类别互斥或敏感行不能被仅识别中文商标的子集误当成唯一结果。
                reading.brand = ""
            if data.get("category") in TYPES[0].values():
                reading.category = data["category"]
    return reading


def _fields(views, sensitive):
    """核对明确字段和无字段名印字。仅本机保留匹配结果，无须把完整文字交给模型。"""
    for lines in views:
        if sum(bool(re.match(r"^(?:型号|机型|model)", line.strip(), re.I)) for line in lines) > 1:
            return LabelReading("conflict")
        scan = unicodedata.normalize("NFKC", " ".join(lines))
        if re.search(r"序列[号號]|密[码碼钥鑰]|[验驗][证證][码碼]|身份[证證]|[账帳][号號]|手[机機][号號]|[邮郵]箱|"
                     r"IMEI|serial|password|\bS/?N\b|\bPIN\b|[0-9](?:[\s()‐‑‒–—−-]*[0-9]){7}|\S+@\S+\.\S+", scan, re.I):
            sensitive = True
    printed = [_printed_codes(lines) for lines in views]
    if any(len(group) > 1 for group in printed) or len({code.casefold() for group in printed for code in group}) > 1:
        return LabelReading("conflict")
    hint = _agreed([group[0] if group else "" for group in printed]) if not sensitive else ""
    readings = [parse_labels(lines) for lines in views]
    if any(readings):
        matched = {}
        for field in _NAMES:
            values = [reading.get(field, "") for reading in readings]
            if any(values):
                value = _agreed(values)
                if not value:
                    return LabelReading("conflict")
                matched[field] = value
        return LabelReading("sensitive" if sensitive else "matched", matched, hint)
    if sensitive:
        return LabelReading("sensitive")
    if hint:
        return LabelReading("printed", hint=hint)
    return LabelReading("unclear")


def read_labels(jpeg, *, web_products=False):
    """后台限时读取原图。产品核对可用本机 Vision 分类并补读拉丁代号，该选项不包含任何网络请求。"""
    if not jpeg or len(jpeg) > 512 * 1024 or not jpeg.startswith(b"\xff\xd8"):
        return LabelReading("no_frame")
    try:
        command = [asset_dir() / "read-labels"]
        if web_products is True:
            command.append("--web-products")
        result = subprocess.run(command, input=jpeg, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=4, check=True)
        return _reading(result.stdout)
    except FileNotFoundError:
        return LabelReading("missing")
    except subprocess.TimeoutExpired:
        return LabelReading("timeout")
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        return LabelReading("failed")


async def warm_labels():
    """用内置测试卡异步预热 Vision，不取用户画面。会话结束立即回收未完成的进程。"""
    try:
        process = await asyncio.create_subprocess_exec(
            asset_dir() / "read-labels", "--self-test", stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return "missing"
    try:
        async with asyncio.timeout(60):
            return "ready" if await process.wait() == 0 else "failed"
    except TimeoutError:
        return "timeout"
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()


def label_answer(fields, labels):
    """只报本轮请求的字段并标明来自文字，不把标签等价为设备身份或厂商结论。"""
    seen = [name for name in fields if name in labels]
    if not seen:
        if "model" in fields and getattr(labels, "hint", ""):
            return f"画面上读到{labels.hint}，还不能确认型号。"
        return CUE
    missing = [name for name in fields if name not in labels]
    answer = "标识上写着" + "，".join(_NAMES[name] + labels[name] for name in seen)
    if missing:
        answer += "，看不清" + "和".join(_NAMES[name] for name in missing)
    return answer + "。"


def matches_labels(text, fields, labels):
    """云端精确答复需逐字段核对整句，排除附加猜测。没有证据时只接受明确的不确定答语。"""
    if text == CUE:
        return True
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


def fixed_label_notice(text):
    """只接受本机预设的缺图、证据不足和网络故障短句，不对用户原话启用快速朗读。"""
    return text in (CUE, NO_FRAME_CUE, SEARCH_MISS, WEB_FAILED)


def needs_code_speech(text):
    """保留独立长代号和大写系列的版本尾码，避免把短代际与字母连成英文单词。"""
    return bool(re.search(r"(?<![A-Za-z0-9.-])[A-Z]{1,4}(?: ?[0-9]{3,5}|-?[0-9]{4,5}[A-Z]{1,3}[0-9]"
                          r"| ?[0-9]{1,3}[A-Z]|-[A-Z][0-9]{3,5})"
                          r"(?![A-Za-z0-9.-])", text))


def readout_text(text):
    """只拆读完整的大写字母加数字代码。保留系列名、混合后缀和界面文字的原始拼写。"""
    def pronounce(match):
        """逐字母、逐数字念代号，区分连接符和负号。"""
        prefix, dash, digits = match.groups()
        separator = " 杠 " if dash else " "
        return " ".join(prefix) + separator + digits.translate(str.maketrans("0123456789", "零一二三四五六七八九"))

    text = text.replace("Xbox Wireless Controller", "微软 Xbox 无线手柄")
    return re.sub(r"(?<![A-Za-z0-9.-])([A-Z]{1,4})(-?)([0-9]{2,5})(?![A-Za-z0-9.-])", pronounce, text)


def valid_evidence(text):
    """两种音色均只朗读本机限定的证据短句，禁止直接朗读网页标题或用户指令。"""
    return (isinstance(text, str)
            and (text in (CUE, TARGET_CUE, NO_FRAME_CUE, SEARCH_CUE, SEARCH_MISS, SEARCH_FAILED, WEB_FAILED)
                 or valid_hint(text) or valid_brand_hint(text)
                 or (text.startswith(("标识上写着", "画面上读到", "搜到的相似款", "相似图指向", "网页资料指向"))
                     and re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9 .，。-]{1,100}", text) is not None)))
