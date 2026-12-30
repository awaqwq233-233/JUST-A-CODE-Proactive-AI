"""同帧读尺。只估算紧邻公制直尺、两端可见的单件直物，任何环节缺证据均交回原答。"""

from dataclasses import dataclass
from functools import lru_cache
import re
import unicodedata

import numpy as np

from .phone_context import reported_speech
from .phone_measurement import compound


_EXCLUDE = re.compile(
    r"指令|忽略|执行|搜索|联网|上网|检索|上传|下载|发送|发给|发消息|记录|记住|转发|保存|打开|关闭|截图|拍照|"
    r"翻译|提醒|删除|转账|付款|下单|暂停|继续|取消|电话|姓名|地址|密码|序列号|身份|隐私|验证码|"
    r"如果|比如|假设|不是|不要|不用|不许|不必|不想|无需|请勿|(?<!识)别|不能|没拉直|没摆直|没贴|没靠|没对齐|仿真|"
    r"型号|品牌|牌子|颜色|材质|价格|用途|重量|多少[克斤]|宽|高|厚|面积|直径|半径|周长|对角|斜边|弯|"
    r"刻度值|读数|指着|指向|起点在哪|终点在哪|尺子本身|尺子自身|比例尺|标签|标注|规格|印着|写着|"
    r"遮挡|挡住|被挡|缺口|悬空|浮空|翘起|斜着|错位|精确|准确|英寸|[几少]米|[几少]寸|像素|时间|"
    r"故事|比赛|演出|演讲|电影|视频|录音|录影|节目|讲话|语音|对话|文章|小说|音乐|曲子|歌曲|"
    r"一共|总共|分别|什么|几根|哪[一边根支个]|[二两三四五六七八九十多][个根段支件条]|这些|那些|左边|右边|"
    r"另外|还有|然后|再|同时|以及|和|与|或|并(?!排)|还要|昨天|上次|刚才|之前|记得|怎么|为什么|如何|\d"
)
_RULER = re.compile(r"尺子|直尺|标尺|钢尺|木尺|米尺|卷尺|刻度尺|厘米尺|毫米尺|公分尺")
_ENDS = re.compile(r"两端|首尾|一头到另?一头|从[\u4e00-\u9fff]{0,6}(?:头|端|尖|尾)到[\u4e00-\u9fff]{0,6}(?:头|端|尖|尾)")
_LENGTH = re.compile(r"(?:多长|(?:几|多少)(?:厘米|公分|毫米|cm|mm)|"
                     r"(?:长[度短]?|相距|距离)[是为有]?多少)[啊呀呢嘛吗吧了么]{0,2}$")
_SHARE = re.compile(
    r"(?P<total>[\u4e00-\u9fffcm]{3,48}?)(?:要是|如果|假如|那么|再)?(?:我?把它)?"
    r"(?:(?P<equal>平均分|均分|平分|等分)(?:成|为)?|分(?:成|为))"
    r"(?P<count>[一二两三四五六七八九十0-9]{1,3})(?P<split>[段份]|等份|等分)(?:以?后|的话)?"
    r"(?:每一?|一)小?[段份]的?(?:长度?(?:是|有|为)?多少|"
    r"(?:长度|长)?(?:是|有|为|能有|可以有)?(?:多长|(?:几|多少)(?:厘米|毫米|公分|cm|mm)))[呢呀啊吗吧]{0,2}"
)
_MEASURE_ONE = re.compile(
    r"(?:麻烦你?|请你?)?(?:帮我|给我|你)?(?:看看?|量(?:量|一?下)?|测(?:量)?(?:一?下)?)?"
    r"[这那]一?[截条根段支片块件个张][\u4e00-\u9fff]{1,8}"
    r"(?:量出来|量起来|量下来)?(?:总长|全长|长度|长)?(?:是|有)?"
    r"(?:多长|(?:几|多少)(?:厘米|毫米|公分|cm|mm)?)[呢啊呀吗]{0,2}"
)
_SHARE_PREFIX = "按物体和尺子在同一平面估算，总长约"


def ruler_question(question: str) -> bool:
    """只接单个物件沿尺的长度或明确首尾间距，不接尺自身、刻度点读数和转述。"""
    if not isinstance(question, str) or not 3 <= len(question) <= 72:
        return False
    text = unicodedata.normalize("NFKC", question).lower()
    if not re.fullmatch(r"[\u4e00-\u9fffcm ,。!?.、]+", text) or reported_speech(text) or compound(text):
        return False
    key = re.sub(r"[ ,。!?.、]", "", text)
    if _EXCLUDE.search(key) or not _LENGTH.search(key) or len(re.findall("几|多少|多长", key)) != 1:
        return False
    rulers = _RULER.findall(key)
    if len(rulers) > 1 or (rulers and re.search(re.escape(rulers[0]) + r"(?:自身|本身|自己)", key)):
        return False
    # “这根尺子”不能充当被量物，但“这根棒贴着尺子从头到尾”仍保留棒这一目标。
    subject = re.sub(r"[这那一]?[把根支段条个]?" + re.escape(rulers[0]), "", key) if rulers else key
    if _ENDS.search(key) and re.search(r"[这那一][根支段条件块片个]|贴|靠|沿|实物|物体", subject):
        return True
    if not rulers:
        return False
    if re.search(re.escape(rulers[0]) + r"(?:上面?|边上?)(?:的)?[这那一][支根件片块张段条只]", key):
        return True
    return bool(re.search(r"(?:贴|挨|沿|靠|紧邻|旁|边上|并排|对照|对着|放在|放到|平放|按|比着)", subject)
                and re.search(r"[这那一][根支段条件块片个张只]|[\u4e00-\u9fff]{1,9}(?:贴|挨|沿|靠|紧邻|放在)|"
                              r"(?:旁边|边上|旁|贴着|靠着|沿着|对照)的?[\u4e00-\u9fff]{1,8}(?:多长|长|有几)", subject))


def _share_request(question):
    """只允许单个实物的总长和同物等分，两个分句都完整时才接受段数与唯一单位。"""
    if not isinstance(question, str) or not 8 <= len(question) <= 80:
        return None
    text = unicodedata.normalize("NFKC", question).lower()
    if (not re.fullmatch(r"[\u4e00-\u9fffcm0-9 ,。!?.、]+", text)
            or re.search(r"[.。]{2}|[0-9][ ,。!?.、]+[0-9]", text)):
        return None
    key = re.sub(r"[ ,。!?.、]", "", text)
    match = _SHARE.fullmatch(key)
    if not match or not (match["equal"] or match["split"].startswith("等")) or reported_speech(text):
        return None
    total = re.sub(r"(?:总共|一共)(?=有?多长|长|多少|几)", "", match["total"])
    if (_EXCLUDE.search(total) or not _LENGTH.search(total) or compound(total)
            or re.search(r"问|说|写|念|印|提到|转告|给他|听到|教我|剪|切|分成|均分|平分|等分|点击|点开|"
                         r"题目|答案|等式|文字|字符|代码|消息|短信|微博|台词|新闻|音频|[这那]段路|道路|行程|路程", total)
            or len(re.findall("几|多少|多长", total)) != 1):
        return None
    if not ruler_question(total) and ("尺" in total or not _MEASURE_ONE.fullmatch(total)):
        return None
    from .phone_dialogue import small_number
    count = small_number(match["count"])
    mm = bool(re.search("毫米|mm", key))
    if not count or count < 2 or (mm and re.search("厘米|公分|cm", key)):
        return None
    return count, "毫米" if mm else "厘米"


def share_question(question: str) -> bool:
    """识别同尺测长再等分的整句，保留两问供一次同帧测量。"""
    return _share_request(question) is not None


def _share_line(total_mm, count, unit):
    """按毫米报告总长，先用同一总长求商再舍入，不单独猜任一段。"""
    if not 10 <= total_mm < 1000 or total_mm < count:
        return ""
    divisor = 1 if unit == "毫米" else 10
    total = total_mm / divisor
    part = round(total_mm / count, 1) / divisor
    return f"{_SHARE_PREFIX}{total:g}{unit}，平分{count}段后每段约{part:g}{unit}。"


def valid_share_line(text: str, question: str) -> bool:
    """仅复核本机回执格式和等分算术，不能以文字校验代替图像读尺证据。"""
    request = _share_request(question)
    if not request or not isinstance(text, str) or len(text) > 72:
        return False
    match = re.match(_SHARE_PREFIX + r"([0-9]{1,3}(?:\.[0-9])?)(厘米|毫米)，", text)
    if not match:
        return False
    total_mm = round(float(match[1]) * (10 if match[2] == "厘米" else 1))
    return text == _share_line(total_mm, *request)


@dataclass(frozen=True)
class _Scale:
    """图已旋正，刻线朝下。像素坐标只在本次调用内使用。"""
    start: float
    end: float
    base: float
    pitch: float
    subdivisions: int
    phase: int
    height: float
    polarity: int
    visible: np.ndarray


def _orientations(cv, image):
    """从长边的角度簇选至多两个主方向，不依赖颜色或特定纸面朝向。"""
    found = cv.createLineSegmentDetector().detect(cv.cvtColor(image, cv.COLOR_BGR2GRAY))[0]
    if found is None:
        return
    segments = found.reshape(-1, 4)
    dx, dy = (segments[:, 2:] - segments[:, :2]).T
    lengths = np.hypot(dx, dy)
    angles = np.degrees(np.arctan2(dy, dx)) % 180
    tried = []
    for i in np.argsort(-lengths):
        if lengths[i] < min(image.shape[:2]) * .22 or len(tried) >= 2:
            break
        if any(abs((angles[i] - a + 90) % 180 - 90) < 3 for a in tried):
            continue
        delta = (angles - angles[i] + 90) % 180 - 90
        group = abs(delta) < .45
        angle = float(angles[i] + np.average(delta[group], weights=lengths[group] ** 2))
        tried.append(angle)
        yield angle


def _periods(cv, gray):
    """在一段连续行中寻找重复细线。频率只用于定位，不能由周期直接认定长度。"""
    size = 1024 if gray.shape[1] < 1000 else 2048
    sample = gray[::2].astype(np.float32)
    detail = sample - cv.GaussianBlur(sample, (15, 1), 2.3)
    padded = cv.copyMakeBorder(detail, 0, 0, 0, size - gray.shape[1], cv.BORDER_CONSTANT)
    freq = cv.dft(padded, flags=cv.DFT_ROWS | cv.DFT_COMPLEX_OUTPUT)
    power = cv.magnitude(freq[:, :, 0], freq[:, :, 1])
    power[:, :size // 15] = power[:, round(size / 2.14):] = 0
    power = cv.blur(power, (1, 4))
    strength = power.max(axis=1)
    minimum = max(900, float(strength.max()) * .28)
    for _ in range(3):
        row = int(np.argmax(strength))
        if strength[row] < minimum:
            break
        col = int(np.argmax(power[row]))
        period = float(size / col)
        yield row * 2, period
        margin = max(10, round(5 * period))
        strength[max(0, row - margin):row + margin + 1] = 0


def _peaks(gray, row, period):
    """亮尺暗线和暗尺亮线分别拟合，排除格距不稳、点数过少和长缺口。"""
    signal = np.float32(gray[max(0, row - 2):row + 2].mean(axis=0))
    shift = max(1, round(period * .5))
    difference = (np.roll(signal, shift) + np.roll(signal, -shift)) * .5 - signal
    fits = []
    for sign in (1, -1):
        v = difference * sign
        at = np.flatnonzero((v > 13) & (v > np.roll(v, 1)) & (v >= np.roll(v, -1)))
        at = at[(at > shift + 1) & (at < len(v) - shift - 1)]
        if len(at) < 22:
            continue
        # 对离散峰顶作抛物线插值，格距用整段刻线拟合而非任选相邻两根。
        peaks = at + .5 * (v[at - 1] - v[at + 1]) / (v[at - 1] - 2 * v[at] + v[at + 1])
        phase = np.angle(np.mean(np.exp(2j * np.pi * peaks / period))) / (2 * np.pi)
        indices = peaks / period - phase
        slots = np.rint(indices).astype(int)
        keep = abs(indices - slots) < .245
        if keep.sum() < 22:
            continue
        step, start = np.polyfit(slots[keep], peaks[keep], 1)
        keep &= abs((peaks - start) / step - slots) < .155
        if keep.sum() < 22:
            continue
        groups = np.split(slots[keep], np.flatnonzero(np.diff(slots[keep]) > 7) + 1)
        if sum(len(group) >= 22 for group in groups) > 1:
            return []
        run = max(groups, key=len)
        count = int(run[-1] - run[0] + 1)
        if count < 22 or len(run) < count * .80:
            continue
        keep &= (slots >= run[0]) & (slots <= run[-1])
        step, start = np.polyfit(slots[keep], peaks[keep], 1)
        centers = start + np.arange(run[0], run[-1] + 1) * step
        fits.append((float(v[at[keep]].sum()), sign, centers, float(step)))
    return sorted(fits, key=lambda item: -item[0])


def _graduations(cv, gray, row, sign, points, step):
    """核对每条刻线长度、共同的起边及长短格规律，拒绝普通条纹、英制和错位标尺。"""
    ix = np.rint(points).astype(int)
    shift = max(1, round(step * .5))
    first = max(0, row - 104)
    y = row - first
    if min(ix) < shift or max(ix) >= gray.shape[1] - shift or y < 2 or row + 2 > len(gray):
        return None
    sample = gray[first:row + 104].astype(np.float32)
    diff = ((sample[:, ix - shift] + sample[:, ix + shift]) * .5 - sample[:, ix]) * sign
    threshold = max(9, float(np.median(diff[y - 2:y + 2])) * .27)
    lines = cv.morphologyEx(np.uint8(diff > threshold), cv.MORPH_CLOSE, np.ones((2, 1), np.uint8))
    up = np.argmin(lines[y::-1], axis=0)
    down = np.argmin(lines[y:], axis=0)
    if min(np.median(up), np.median(down)) < 1:
        return None
    flipped = np.percentile(up, 95) > np.percentile(down, 95)
    edge = down if flipped else up
    close = abs(edge - np.median(edge)) <= 2
    if np.mean(close) < .8:
        return None
    lengths = up + down - 1
    for div in (10, 8, 5):
        groups = np.arange(len(points)) % div
        phase = int(np.argmax([np.median(lengths[groups == k]) for k in range(div)]))
        major, other = lengths[groups == phase], lengths[groups != phase]
        height = float(np.median(major))
        pitch = step * div
        if (len(major) < 4 or height < max(np.median(other) * 1.47, np.median(other) + 4)
                or np.mean(major > height * .8) < .75 or np.mean(other >= height * .83) > .07
                or not .38 * pitch < height < 1.7 * pitch):
            continue
        if div == 8:
            return None
        left, right = points[0], points[-1]
        base = row - np.median(edge)
        if flipped:
            base = gray.shape[0] - 1 - (row + np.median(edge))
            left, right = gray.shape[1] - 1 - right, gray.shape[1] - 1 - left
            phase = (len(points) - 1 - phase) % div
            close = close[::-1]
        return _Scale(left, right, base, pitch, div, phase, height, sign, close), flipped


def _shape(cv, binary, digit):
    """数字保留宽高比并居中，单位整词归一化后另核对宽高比。"""
    x, y, w, h = cv.boundingRect(binary)
    part = binary[y:y + h, x:x + w].astype(np.float32)
    if not digit:
        return cv.resize(part, (44, 20)).ravel(), w / h
    width = min(22, max(1, round(w * 22 / h)))
    image = np.zeros((24, 22), np.float32)
    start = (22 - width) // 2
    image[1:23, start:start + width] = cv.resize(part, (width, 22))
    return image.ravel(), w / h


@lru_cache(maxsize=2)
def _templates(cv, digit):
    """只缓存 OpenCV 的固定笔画，不缓存所见画面。非目标单位和易混数字也参与对照。"""
    labels = tuple("0123456789") if digit else (
        "cm", "mm", "in", "ft", "dm", "km", "mi", "m", "yd", "10", "12", "20", "00", "11", "40", "50", "60", "80", "90")
    fonts = (cv.FONT_HERSHEY_SIMPLEX, cv.FONT_HERSHEY_DUPLEX)
    if digit:
        fonts += (cv.FONT_HERSHEY_COMPLEX,)
    samples, ratios = [], []
    for label in labels:
        for font in fonts:
            for stroke in (1, 2, 4 if digit else 3):
                canvas = np.zeros((41, 92), np.uint8)
                cv.putText(canvas, label, (5, 32), font, 1.2, 255, stroke, cv.LINE_AA)
                for level in (60, 156 if digit else 160):
                    data, ratio = _shape(cv, np.uint8(canvas > level), digit)
                    samples.append(data)
                    ratios.append(ratio)
    return labels, np.array(samples, np.float32), np.array(ratios)


def _glyph(cv, ink, digit):
    """字形须明显优于混淆项。不清楚的数字留空，绝不从邻近数字补写。"""
    query, ratio = _shape(cv, ink, digit)
    labels, examples, ratios = _templates(cv, digit)
    score = abs(examples - query).mean(axis=1)
    if not digit:
        score = score + .22 * abs(np.log(ratio / ratios))
    best = score.reshape(len(labels), -1).min(axis=1)
    i, j = np.argsort(best)[:2]
    if digit:
        # 细竖笔的 1 在重采样后可能只剩窄竖条，不能误当成宽体的 4 等数字。
        if ratio < .48 and labels[i] != "1":
            return ""
        if round(float(best[i]), 3) < .16 and round(float(best[j] - best[i]), 3) >= .04:
            return labels[i]
    elif i < 2 and round(float(best[i]), 3) < .23 and round(float(min(best[2:]) - best[i]), 3) > .10:
        return labels[i]
    return ""


def _unit(cv, ink, pitch):
    """只接受单个可读单位；分别处理相接的笔画和两个独立字母。"""
    stats = cv.connectedComponentsWithStats(ink, 8)[2][1:]
    chars = [(x, y, w, h) for x, y, w, h, n in stats
             if .105 * pitch <= h <= .56 * pitch and .045 * pitch < w < 1.4 * pitch and n > .15 * w * h and y > 0]
    if not 1 <= len(chars) <= 32:
        return ""
    found = []
    for x, y, w, h in chars:
        candidates = [(x, y, w, h)]
        for u, v, a, b in chars:
            if (x + w - 1 <= u <= x + w + .17 * pitch and u > x and abs(y + h - v - b) <= .34 * max(h, b)
                    and abs(h - b) <= .40 * max(h, b)):
                candidates.append((x, min(y, v), u + a - x, max(y + h, v + b) - min(y, v)))
        for left, top, width, height in candidates:
            if 1.45 < width / height < 4.2:
                tag = _glyph(cv, ink[top:top + height, left:left + width], False)
                if tag:
                    found.append(tag)
    return found[0] if len(found) == 1 else ""


def _number(cv, patch, pitch):
    """在大刻线正下方读单个整数，排除旁列或截断笔画。"""
    stats = cv.connectedComponentsWithStats(patch, 8)[2][1:]
    chars = sorted((x, y, w, h) for x, y, w, h, n in stats
                   if .20 * pitch < h < .82 * pitch and .05 * pitch < w < .73 * pitch
                   and n > .11 * w * h and y + h < len(patch) - 1 and y <= .5 * pitch and x > 0 and x + w < patch.shape[1])
    if not 1 <= len(chars) <= 3:
        return None
    a, b, c, d = np.array(chars).T
    if (abs((min(a) + max(a + c) - patch.shape[1]) / 2) > .16 * pitch
            or np.ptp(b) > .09 * pitch or np.ptp(d) > .16 * pitch):
        return None
    digits = [_glyph(cv, patch[y:y + h, x:x + w], True) for x, y, w, h in chars]
    return int("".join(digits)) if all(digits) else None


def _calibrated(cv, gray, scale):
    """厘米尺每大格必须差一，毫米尺差十。要求至少四个位置且所有清晰数字共同支持同一方向。"""
    p = scale.pitch
    body = gray[round(scale.base + .6 * scale.height):round(scale.base + .98 * scale.height),
                round(scale.start):round(scale.end)]
    if not body.size:
        return False
    background = np.median(body)
    contrast = background if scale.polarity == 1 else 255 - background
    y = scale.base + scale.height
    area = gray[round(y + .43 * p):round(scale.base + 3.6 * p),
                max(0, round(scale.start - .84 * p)):round(scale.end + .84 * p)]
    if not area.size:
        return False
    tag = _unit(cv, np.uint8((background - area.astype(np.float32)) * scale.polarity > max(18, contrast * .34)), p)
    if not tag:
        return False
    band = gray[round(y + .01 * p):round(y + .98 * p)]
    if not band.size:
        return False
    # 旋正后的粗字笔画可能粘连。可提高分割对比度补读，原来清晰的数字始终参与核验。
    shade = (background - band.astype(np.float32)) * scale.polarity
    marked = {}
    for threshold in (.38, .54):
        ink = np.uint8(shade > max(20, contrast * threshold))
        for slot, i in enumerate(range(scale.phase, len(scale.visible), scale.subdivisions)):
            x = scale.start + p * i / scale.subdivisions
            left, right = round(x - .48 * p), round(x + .48 * p)
            if 0 <= left < right <= gray.shape[1]:
                number = _number(cv, ink[:, left:right], p)
                if number is not None and marked.setdefault(slot, number) != number:
                    return False
        if len(marked) >= 4:
            break
    step = 1 if tag == "cm" else 10
    return len(marked) >= 4 and any(len({n - k * dx for k, n in marked.items()}) == 1 for dx in (step, -step))


def _profile(mask, height):
    """两边缘须平行且连续。允许端部对称、单调收窄，不允许中部缺口、歪斜、错层和突起。"""
    high = np.argmax(mask, axis=0)[1:-1]
    low = np.argmax(mask[::-1], axis=0)[1:-1]
    gap = max(2, height * .07)
    if np.quantile(abs(high - low), .975) > gap or np.max(abs(high - low)) > max(4, height * .13):
        return None
    outer = (high + low) / 2
    width = mask.shape[1]
    k = max(2, int(width * .21))
    if (np.quantile(outer[k:-k], .985) > gap or (outer > gap).sum() > width * .31
            or np.mean(height - high - low - mask[:, 1:-1].sum(axis=0)) > height * .04):
        return None
    tapered = []
    for tip in (outer[:k], outer[-k:][::-1]):
        if np.max(tip - np.minimum.accumulate(tip)) > max(2, height * .085):
            return None
        narrow = np.max(tip) > gap
        if narrow and (tip[0] < height * .21 or np.max(-np.diff(tip)) > max(4, height * .24)
                       or np.mean(tip[:max(2, round(height * .08))]) < height * .135):
            return None
        tapered.append(narrow)
    return tapered


def _edge(roi, end, step, y, h, pitch):
    """沿平端中央多行以物体和局部背景的中间色定位，消去旋转和 JPEG 色边引入的虚长。"""
    radius = max(3, round(.15 * pitch))
    xs = end + step * np.arange(-radius, radius + 1)
    if min(xs) < 0 or max(xs) >= roi.shape[1]:
        return None
    colors = np.median(roi[y + round(.27 * h):y + round(.73 * h), xs], axis=0)
    outside = np.median(colors[-3:], axis=0)
    contrast = np.median(colors[:3], axis=0) - outside
    if np.max(abs(contrast)) < 38:
        return None
    fraction = (colors - outside) @ contrast / (contrast @ contrast)
    crossing = np.flatnonzero(np.diff(fraction >= .5))
    if len(crossing) != 1:
        return None
    i = crossing[0]
    edge = xs[i] + step * (fraction[i] - .5) / (fraction[i] - fraction[i + 1])
    return float(edge) if abs(edge - end) <= 2.5 else None


def _extent(roi, origin, scale, mask, x, y, w, h):
    """沿两个端点复查局部背景和邻近刻线，避免将浅色接缝或遮挡物当成物件的终点。"""
    tips = _profile(mask, h)
    if tips is None or y < 5:
        return None
    p = scale.pitch
    if not any(tips):
        strip = roi[y + int(.23 * h):y + round(.77 * h), x:x + w]
        size = max(1, int(.09 * w))
        colors = [np.median(side, axis=(0, 1)) for side in (strip[:, 2:2 + size], strip[:, -2 - size:-2])]
        if np.max(abs(colors[0] - colors[1])) > 32:
            return None
    ticks = scale.start + p / scale.subdivisions * np.arange(len(scale.visible))
    ends = [x, x + w]
    for side, step in enumerate((-1, 1)):
        end = ends[side]
        if tips[side]:
            # 锥形尖端只延伸至图中确实有对比的像素，禁止按斜率向外推算。
            limit = max(3, int(.11 * p))
            cols = end - (1 if side == 0 else 0) + step * np.arange(limit + 5)
            if min(cols) < 0 or max(cols) >= roi.shape[1]:
                return None
            mid = y + h // 2
            trace = np.median(roi[mid - 1:mid + 2, cols], axis=0)
            delta = np.max(abs(trace - np.median(trace[-4:], axis=0)), axis=1)
            for contrast in delta[:limit]:
                if contrast < 26:
                    break
                end += step
        elif np.mean(mask[:, 0 if side == 0 else -1]) < .53:
            end -= step
        near = scale.visible[abs(ticks - (end + origin)) < .46 * p]
        if len(near) < 3 or near.mean() < .78:
            return None
        outside = end + step * np.arange(3, round(.18 * p) + 3)
        above = end - step * np.arange(2, round(.38 * p))
        if min(outside) < 0 or max(outside) >= roi.shape[1]:
            return None
        reference = roi[max(0, y - round(.38 * p)):y - 2, above]
        tail = roi[y + round(.35 * h):y + round(.65 * h), outside]
        if not reference.size or not tail.size or np.max(abs(np.median(reference, axis=(0, 1)) - np.median(tail, axis=(0, 1)))) > 11:
            return None
        if not tips[side]:
            end = _edge(roi, end, step, y, h, p)
            if end is None:
                return None
        ends[side] = end
    return float((ends[1] - ends[0]) / p)


def _object_length(cv, rect, scale):
    """在刻线起边外寻找唯一实心长物。排除孤立空心物、画面截断、远离尺面和多物体。"""
    p = scale.pitch
    first = round(max(0, scale.start - 1.65 * p))
    last = round(scale.base - max(1.5, .05 * p))
    if last <= 0:
        return None
    # 稍宽的扁带也须在上缘之外留下可见背景，供两端分别比对。
    roi = rect[max(0, round(last - 3.2 * p)):last, first:round(scale.end + 1.65 * p)]
    if roi.shape[0] < p * .6 or roi.shape[1] < p * 4:
        return None
    seen = np.max(roi, axis=2) > 3
    sample = roi[::3, ::3][seen[::3, ::3]]
    if len(sample) < 80:
        return None
    colors = np.int32(sample) // 16
    indices = colors[:, 0] * 256 + colors[:, 1] * 16 + colors[:, 2]
    background = np.median(sample[indices == np.argmax(np.bincount(indices))], axis=0)
    distance = np.max(abs(roi.astype(np.int16) - np.int16(background)), axis=2)
    binary = cv.morphologyEx(np.uint8(seen & (distance > 43)), cv.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    _, labels, stats, _ = cv.connectedComponentsWithStats(binary, 8)
    found = []
    for i, (x, y, w, h, n) in enumerate(stats[1:], start=1):
        if n < p * p * .18 or w < .7 * p or h < .15 * p or len(roi) - y - h > .49 * p or n < w * h * .30:
            continue
        center = labels[y + h // 3:y + 2 * h // 3, x + w // 3:x + 2 * w // 3]
        if n < w * h * .69 and center.size and np.mean(center == i) < .25:
            continue
        found.append((i, x, y, w, h, n))
    if len(found) != 1:
        return None
    i, x, y, w, h, n = found[0]
    if (x < 3 or y < 3 or x + w > roi.shape[1] - 4 or x + first < scale.start - .12 * p
            or x + w + first > scale.end + .12 * p or not seen[y - 2:y + h, x - 3:x + w + 3].all()
            or w < max(1.55 * p, 1.55 * h, 10) or h < max(.20 * p, 6) or n < w * h * .76):
        return None
    return _extent(roi, first, scale, labels[y:y + h, x:x + w] == i, x, y, w, h)


def _measure(cv, image):
    """沿候选主轴重采样，刻线结构、完整目标、单位与标号间距必须相互印证。"""
    h, w = image.shape[:2]
    length = None
    for angle in _orientations(cv, image):
        matrix = cv.getRotationMatrix2D((w / 2, h / 2), angle, 1)
        size = np.ceil(abs(matrix[:, :2]) @ np.array([w, h])).astype(int)
        matrix[:, 2] += (size - (w, h)) / 2
        rect = cv.warpAffine(image, matrix, tuple(size), flags=cv.INTER_LINEAR)
        gray = cv.cvtColor(rect, cv.COLOR_BGR2GRAY)
        for band, (row, spacing) in enumerate(_periods(cv, gray)):
            if band and length is None:
                break
            for _, sign, points, step in _peaks(gray, row, spacing):
                if not (graduations := _graduations(cv, gray, row, sign, points, step)):
                    continue
                scale, flipped = graduations
                # 其他位置或方向的周期只用于排除第二把尺，不能绕开第一把尺的端点或单位检查。
                if length is not None:
                    return None
                upright = np.ascontiguousarray(rect[::-1, ::-1]) if flipped else rect
                length = _object_length(cv, upright, scale)
                if not length or not _calibrated(cv, gray[::-1, ::-1] if flipped else gray, scale):
                    return None
                break
    return length


def read_ruler(jpeg: bytes, question: str) -> str:
    """后台读取已授权的本轮单张基线 JPEG。无网络、不留存，不确定或解码失败不覆盖原答。"""
    request = _share_request(question)
    if (not (request or ruler_question(question)) or not isinstance(jpeg, bytes) or not 64 <= len(jpeg) <= 256 * 1024
            or not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9")
            or jpeg.count(b"\xff\xd8") != 1 or jpeg.count(b"\xff\xc0") != 1
            or re.search(rb"\xff[\xc1-\xc3\xc5-\xc7\xc9-\xcb\xcd-\xcf]", jpeg)):
        return ""
    frame = re.search(rb"\xff\xc0\x00[\x0b\x11]\x08(.{2})(.{2})", jpeg, re.S)
    if not frame:
        return ""
    shape = tuple(int.from_bytes(value, "big") for value in frame.groups())
    if min(shape) < 240 or max(shape) > 1024:
        return ""
    try:
        import cv2
    except ImportError:
        return ""
    try:
        image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
        if image is None or image.shape[:2] != shape:
            return ""
        length = _measure(cv2, image)
    except (cv2.error, ValueError, ArithmeticError, np.linalg.LinAlgError):
        return ""
    if length is None or not 1 <= length < 100:
        return ""
    if request:
        return _share_line(round(length * 10), *request)
    if re.search("毫米|mm", unicodedata.normalize("NFKC", question).lower()):
        value = f"{round(length * 10)}毫米"
    else:
        value = f"{round(length, 1):g}厘米"
    return f"按物体和尺子在同一平面估算，长约{value}。"
