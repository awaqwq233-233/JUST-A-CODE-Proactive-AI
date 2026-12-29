"""俯拍手机背面的局部几何核对。相机布局只筛选参考图和排除矛盾版本，不能单独给出型号。"""

from dataclasses import dataclass
from itertools import permutations
import math
import re

import cv2
import numpy as np


# 先用外形找同类，最后一页按公开目录中实际出现的代号细查。任何网页原文都不能直接外发。
_BAR = "iPhone Pro 银色 背面 横向 相机平台"
_COLORS = {"浅蓝": "冰川蓝", "银": "银色", "橙": "橙色", "深蓝": "深蓝色", "红": "红色", "黑": "黑色"}
HANDSET_TERMS = frozenset({_BAR, "iPhone Pro 相机平台", "iPhone Pro 银色 一体 同色背板"}
                          | {f"iPhone Pro {name} 背面 实拍" for name in _COLORS.values()})
_PRO = re.compile(r"iPhone ([1-9][0-9]) Pro( Max)?")
_COLORS_IN_TITLE = (
    ("浅蓝", r"冰川蓝|冰蓝|浅蓝|天蓝|glacier|ice blue"),
    ("深蓝", r"深蓝|藏蓝|deep blue"), ("橙", r"橘色|橙色?|orange"),
    ("红", r"酒红|樱桃红|红色|burgundy"), ("黑", r"黑色|亮黑|black"), ("银", r"银色|silver"),
)


@dataclass(frozen=True)
class CameraBar:
    """相机台的相对跨度与玻璃区的粗色调，与裁剪尺寸及画面旋转无关。"""

    span: float
    tone: str

    @property
    def edition(self):
        """横向间距除以三颗主镜头的横向间距。透视可能混淆的中间区间不区分大小。"""
        if 2.02 <= self.span <= 2.36:
            return "Pro"
        if 2.49 <= self.span <= 2.72:
            return "Pro Max"
        return ""

    def queries(self):
        """同时保留不带颜色的竞争图集，避免偏色把候选限制在一个版本。"""
        if self.tone == "银":
            return _BAR, "iPhone Pro 相机平台"
        if self.tone in _COLORS:
            return f"iPhone Pro {_COLORS[self.tone]} 背面 实拍", _BAR
        return _BAR, "iPhone Pro 相机平台"


def _circles(gray):
    """从几个亮度截面找近圆的暗镜片及较小传感器。阴影连片、文字密集的图不参与。"""
    found = []
    short = min(gray.shape)
    for level in (52, 85, 123, 165):
        binary = cv2.threshold(gray, level, 255, cv2.THRESH_BINARY_INV)[1]
        contours, _ = cv2.findContours(binary, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        if len(contours) > 1600:
            continue
        for contour in contours:
            _, _, w, h = cv2.boundingRect(contour)
            if min(w, h) < max(5, short * .015, .72 * max(w, h)) or max(w, h) > .29 * short:
                continue
            radius = math.sqrt(cv2.contourArea(contour) / math.pi)
            if not .36 < radius / max(w, h) < .57:
                continue
            (x, y), outer = cv2.minEnclosingCircle(contour)
            if radius < .79 * outer or gray[round(y), round(x)] > level:
                continue
            center = complex(x, y)
            if all(abs(center - other) > radius * .6 for other, _ in found):
                found.append((center, radius))
                if len(found) > 40:
                    return []
    return found


def _tone(frame, origin, right, down):
    """从相机台下方取色，用远端暗传感器估计小幅色偏，避开标志、印字和高光。"""
    samples = []
    size = max(2, round(.18 * abs(down)))
    for x, y in ((.22, 2.2), (.5, 2.25), (.78, 2.2), (.24, 2.85), (.76, 2.85)):
        point = origin + x * right + y * down
        cx, cy = round(point.real), round(point.imag)
        if cx < size or cy < size or cy + size >= frame.shape[0] or cx + size >= frame.shape[1]:
            continue
        region = frame[cy - size:cy + size, cx - size:cx + size]
        samples.append(np.median(region, axis=(0, 1)))
    if len(samples) < 3:
        return ""
    color = np.median(samples, axis=0)
    if np.max(np.std(samples, axis=0)) > 36 or color.max() >= 253:
        return ""
    # 同一幅图中的加性色偏也落在低亮度中性区。传感器有反光、彩色外圈或超出画面时放弃修正。
    sensor = origin + right + down
    cx, cy = round(sensor.real), round(sensor.imag)
    k = max(1, round(.055 * abs(down)))
    if k <= cx <= frame.shape[1] - k and k <= cy <= frame.shape[0] - k:
        black = np.median(frame[cy - k:cy + k, cx - k:cx + k], axis=(0, 1))
        # 低照度下传感器暗部本身有少量色噪。只在背板两个通道几乎重合时尝试分离偏色。
        b, g, r = color
        if (black.max() < 65 and np.ptp(black) <= 20
                and b - g >= max(4, .025 * g) and b > r and r >= g - 1):
            color -= np.clip(black - np.median(black), -16, 16)
    b, g, r = color
    if b - r >= max(6, .05 * g) and b > g > r and g - r < .85 * (b - r):
        return "浅蓝" if g > 145 or (g > 95 and b - r < .19 * g) else "深蓝"
    if r - b > 42 and r > g + 18:
        return "橙" if g > b + 22 else "红"
    if max(b, g, r) - min(b, g, r) < 12:
        return "银" if g > 145 else "黑" if g < 68 else ""
    return ""


def camera_bar(image):
    """仅分析本机已裁切的一件实物。三个同径镜头和远端小传感器须同时匹配且布局唯一。"""
    if not isinstance(image, bytes) or not image.startswith(b"\xff\xd8") or len(image) > 256 * 1024:
        return None
    frame = cv2.imdecode(np.frombuffer(image, np.uint8), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
    if frame is None or frame.shape != (416, 512, 3):
        return None
    markers = _circles(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))
    big = [(point, radius) for point, radius in markers if radius >= .018 * min(frame.shape[:2])]
    matches = []
    for (a, r), (b, s) in permutations(big, 2):
        down, right = b - a, -1j * (b - a)
        if not .235 <= r / abs(down) <= .446 or abs(r - s) > .24 * r:
            continue
        for c, t in big:
            third = (c - a) / right
            if abs(third.real - .94) > .17 or abs(third.imag - .5) > .18 or abs(t - r) > .24 * r:
                continue
            for sensor, small in markers:
                offset = (sensor - b) / right
                if not (1.78 < offset.real < 2.95 and abs(offset.imag) < .36 and .24 < small / r < .69):
                    continue
                # 两个横向跨度在同一张图里一起缩放，消除轻度俯仰与非正方像素的影响。
                span = .93 * offset.real / third.real
                if not 1.96 <= span <= 2.77:
                    continue
                if matches:
                    return None
                matches.append(CameraBar(span, _tone(frame, a, sensor - b, down)))
    return matches[0] if matches else None


def pro_family(name):
    """横向全宽相机台只兼容采用这一设计的 Pro 系列，后续代际须在实时网页中出现。"""
    match = _PRO.fullmatch(name)
    return f"iPhone {match[1]} Pro" if match and int(match[1]) >= 17 else ""


def title_tone(title):
    """只提取唯一、明确的公开配色词，不把产品页面其他文字带入下一轮。"""
    tones = {tone for tone, pattern in _COLORS_IN_TITLE if re.search(pattern, title, re.I)}
    return next(iter(tones)) if len(tones) == 1 else ""


def refinement(bar, pages):
    """用多网站出现的规范产品名细查第三页，偏好与画面配色一致的候选。"""
    sites, tints = {}, {}
    for page in pages:
        for row in page or ():
            if family := pro_family(row.model):
                sites.setdefault(family, set()).add(row.site)
                if row.tone and row.tone == bar.tone:
                    tints.setdefault(family, set()).add(row.site)
    available = [name for name in sites if len(sites[name]) >= 2]
    if not available:
        return ""
    family = max(available, key=lambda name: (len(tints.get(name, ())), len(sites[name])))
    if bar.tone == "银" and len(sites[family]) >= 4:
        # 银色多代外形近似。图库已有大量同代图时，用原第三页配额交叉核对收录较少的相邻代。
        # 仍须两家独立公开站点明确给出该代号，不凭代数推测未出现的新款。
        alternatives = [name for name in available
                        if abs(int(name.split()[1]) - int(family.split()[1])) == 1
                        and len(sites[name]) * 2 <= len(sites[family])]
        if len(alternatives) == 1:
            family, = alternatives
    if bar.tone in _COLORS:
        return f"{family} {_COLORS[bar.tone]} 实拍"
    return f"{family} 背面 实拍"


def safe_refinement(query):
    """仅允许由两位代号和本机固定词重建的产品检索词。"""
    words = query.rsplit(" ", 2)
    return (len(words) == 3 and bool(words[0]) and pro_family(words[0]) == words[0]
            and words[1] in (*_COLORS.values(), "背面") and words[2] == "实拍")
