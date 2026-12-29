"""手机两路共用的本机证据校验。此模块没有联网入口。"""

import asyncio
from dataclasses import dataclass
import re
import unicodedata
from urllib.parse import urlsplit

from .phone_labels import CUE, NO_FRAME_CUE, LabelReading, label_answer
from .phone_products import Product, product_code

ACCESSORY = re.compile(r"\b(?:for|case|cover|protector|compatible|replacement|repair|adapter)\b"
                        r"|适用|替换|保护套|手机壳|保护壳|维修|配件|兼容|耳罩|收纳盒", re.I)
_VARIANTS = re.compile(r"^[\s-]*(?:pro|max|ultra|plus|mini|lite|air|se|ti|super|fe|hero|lightspeed|edge|xl|fold|x|s)(?![a-z])"
                       r"|\s*\+", re.I)


def searchable(labels):
    """外发使用最后一次筛查的目标帧。空白产品有空 Product，缺失对象表示冲突或未通过筛查。"""
    if (not isinstance(labels, LabelReading) or labels.status not in {"unclear", "matched", "printed"}
            or "model" in labels or not isinstance(labels.product, Product)):
        return False
    code = labels.product.code
    if type(code) is not str or type(labels.hint) is not str or (code and not product_code(code)):
        return False
    return not labels.hint or (re.sub(r"[\s-]", "", labels.hint).casefold() == re.sub(r"[\s-]", "", code).casefold()
                               and bool(code))


@dataclass(frozen=True, repr=False)
class Evidence:
    """整句仅由本机模板和通过校验的字段构建，声音与界面共用。"""

    text: str
    labels: dict
    search: str = ""

    def needs_model(self, fields):
        """只为明确询问过的型号开放检索。必须先拿到本地隐私检查的有效回执。"""
        return "model" in fields and searchable(self.labels)


async def first_read(fields, jpeg, count, cancelled, reader):
    """一次异步本地识别，同时准备断网、未授权和无需联网时的回答。"""
    if not jpeg:
        return Evidence(NO_FRAME_CUE, {})
    if cancelled():
        return Evidence(CUE, {})
    labels = await asyncio.to_thread(reader, jpeg)
    status = getattr(labels, "status", "matched" if labels else "unclear")
    count(**{"phone_ocr_" + status: 1})
    return Evidence(label_answer(fields, labels), labels)


def center_pixels(jpeg):
    """只接受手机固定尺寸、有内容的开口画面，保留中央区域供本机判断。"""
    import cv2
    import numpy as np
    if not jpeg or len(jpeg) > 512 * 1024 or not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9"):
        return None
    frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
    if frame is None or frame.shape != (480, 640, 3):
        return None
    center = frame[32:-32, 64:-64]
    if cv2.cvtColor(center, cv2.COLOR_BGR2GRAY).std() < 3:
        return None
    return center


def cloud_crop(jpeg):
    """额外图搜图专用。重新编码中央像素去掉元数据。"""
    import cv2
    center = center_pixels(jpeg)
    if center is None:
        return None
    ok, data = cv2.imencode(".jpg", center, [cv2.IMWRITE_JPEG_QUALITY, 92])
    return data.tobytes() if ok and data.nbytes <= 256 * 1024 else None


def product_source(entry):
    """只从结果提取标题与去重用域名，不访问远端链接，拒绝缺失或不规范的资料。"""
    if not isinstance(entry, dict):
        return None
    url, title = entry.get("url"), entry.get("title")
    if not isinstance(url, str) or len(url) > 2048 or not isinstance(title, str) or not 0 < len(title) <= 512:
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
        if (parts.scheme not in {"http", "https"} or not host or parts.username is not None or parts.port
                or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,24}", host)):
            return None
    except ValueError:
        return None
    name = unicodedata.normalize("NFKC", title).replace("‑", "-").replace("–", "-")
    if ACCESSORY.search(name):
        return None
    labels = host.split(".")
    suffix = ".".join(labels[-2:])
    domain = ".".join(labels[-3:]) if suffix in {"com.cn", "com.au", "co.uk", "co.jp", "co.kr"} else suffix
    return domain, name


def mentions(value, title, *, series=False):
    """按完整型号核对，拒绝把 Pro、Max、带小数的版本等匹配成基础款。"""
    terms = re.split(r"[\s-]+", value)
    pattern = r"(?<![a-z0-9.])" + r"[\s-]*".join(map(re.escape, terms)) + r"(?![a-z0-9]|\.\d)"
    match = re.search(pattern, title, re.I)
    if match and (series or not _VARIANTS.match(title[match.end():])):
        return True
    # 品牌和系列之间有时夹有容量，如 SanDisk 128GB Extreme。
    return series and all(re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", title, re.I)
                          for term in terms)
