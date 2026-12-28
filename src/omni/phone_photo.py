"""离线照片编码和公开产品词粗筛。只有可外发的固定词条，向量和照片始终留在本机。"""

import base64
from dataclasses import dataclass
from functools import lru_cache
import json
import math
import subprocess

import numpy as np

from .phone_gamepad import GAMEPAD_TERMS, gamepad_queries
from .phone_handset import HANDSET_TERMS, CameraBar, camera_bar, safe_refinement
from .phone_labels import asset_dir
from .phone_models import cpu_session, model_files
from .phone_products import TYPES

# 每个条目是品类、固定检索词和本机分类描述。条目只能选择在哪一批图中比对，不能作为型号证据。
_FAMILIES = (
    ("手柄", "索尼游戏手柄", "PS5 Sony DualSense controller"),
    ("手柄", "DualSense Edge", "PS5 Sony DualSense Edge controller"),
    ("手柄", "DualShock 4 手柄", "PS4 Sony DualShock controller"),
    ("手柄", "Xbox 无线手柄", "Xbox wireless controller"),
    ("手柄", "Xbox Elite Series 2", "Xbox elite controller"),
    ("手柄", "Switch Pro 手柄", "Nintendo Switch Pro controller"),
    ("手柄", "Switch 2 Pro 手柄", "Nintendo Switch 2 Pro controller"),
    ("手柄", "SCUF 手柄", "SCUF controller for Xbox"),
    ("手柄", "SCUF Instinct Pro", "SCUF Instinct Pro controller"),
    ("手柄", "第三方游戏手柄", "third party gamepad for Xbox"),
    ("手柄", "第三方 Switch 手柄", "third party gamepad for Nintendo Switch"),
    ("手柄", "良值 Switch 手柄", "IINE Switch controller"),
    ("手柄", "八位堂手柄", "8BitDo wireless gamepad"),
    ("手柄", "八位堂 Pro 2", "8BitDo Pro 2 gamepad"),
    ("手柄", "八位堂 Pro 2 背面", "8BitDo Pro 2 wireless game controller back"),
    ("手柄", "八位堂 Ultimate 2C", "8BitDo Ultimate controller"),
    ("手柄", "盖世小鸡手柄", "GameSir gamepad for Xbox"),
    ("手柄", "GameSir G7 SE", "GameSir G7 SE gamepad"),
    ("手柄", "GameSir G7 HE", "GameSir G7 HE gamepad"),
    ("手柄", "ROG 雷切手柄", "Asus ROG Raikiri controller"),
    ("手柄", "雷蛇手柄", "Razer Wolverine controller gamepad"),
    ("手柄", "飞智游戏手柄", "Flydigi game controller"),
    ("手柄", "游戏手柄", "generic video game controller"),
    ("手机", "苹果 iPhone 手机 图赏", "Apple iPhone"),
    ("手机", "三星 Galaxy 手机 真机", "Samsung Galaxy phone"),
    ("手机", "Google Pixel 手机 图赏", "Google Pixel phone"),
    ("手机", "小米手机 实拍", "Xiaomi phone"),
    ("手机", "华为 Mate 手机 实拍", "Huawei smartphone"),
    ("手机", "OPPO 手机背面", "OPPO smartphone"),
    ("手机", "vivo 手机背面", "vivo smartphone"),
    ("手机", "手机背面", "other smartphone"),
    ("耳机", "头戴式耳机", "headphones"),
    ("耳机", "无线耳机", "wireless earbuds"),
    ("手表", "智能手表", "wrist watch"),
    ("鼠标", "电脑鼠标", "computer mouse"),
    ("键盘", "机械键盘", "computer keyboard"),
    ("相机", "数码相机", "digital camera"),
    ("音箱", "蓝牙音箱", "speaker"),
    ("麦克风", "麦克风", "microphone"),
    ("笔记本电脑", "笔记本电脑", "laptop"),
    ("平板", "平板电脑", "tablet computer"),
    ("", "", "person or face"), ("", "", "document or screenshot"), ("", "", "room"),
    ("", "", "remote control"), ("", "", "anything else"),
)
# 通用品类易混入壁纸和零件。先按系列筛选，再按镜头岛和相机排布找两组不同代际的实物图。
_ALBUMS = {
    "苹果 iPhone 手机 图赏": (
        ("iPhone X 真机", "Apple iPhone X older phone with vertically aligned cameras"),
        ("iPhone 11 实拍", "Apple iPhone 11"),
        ("iPhone 12 真机", "Apple iPhone 12"),
        ("iPhone 13 实拍", "Apple iPhone 13, two diagonal camera lenses"),
        ("iPhone 14 Pro 真机", "Apple iPhone 14 Pro with three cameras"),
        ("iPhone 15 Pro 真机", "Apple iPhone 15 Pro"),
        ("iPhone 16 实拍", "Apple iPhone 16 with two vertically stacked cameras"),
        ("iPhone 16 Pro 实拍", "Apple iPhone 16 Pro"),
        ("iPhone 17 Pro 真机", "Apple iPhone 17 Pro with a horizontal camera bar"),
    ),
    "Google Pixel 手机 图赏": (
        ("Google Pixel 4", "Google Pixel 3 or 4 phone, camera square in the corner"),
        ("Google Pixel 7", "Google Pixel 6 or 7 phone with full width camera bar"),
        ("Pixel 8 Pro 开箱", "Google Pixel 8 Pro full width camera bar"),
        ("Pixel 9 Pro 开箱", "Google Pixel 9 or 10 phone with distinct oval camera island"),
        ("Pixel 9 Pro Fold", "Google Pixel 9 Pro Fold smartphone"),
    ),
    "小米手机 实拍": (
        ("小米 MIX 2S", "Xiaomi MIX 2S ceramic smartphone fingerprint scanner on the back"),
        ("小米 MIX Fold", "Xiaomi MIX Fold"),
        ("小米 Ultra 手机 实拍", "Xiaomi 14 or 15 Ultra smartphone round camera island"),
        ("小米 14 真机", "Xiaomi 14 back square camera"),
        ("小米 10 实拍", "Xiaomi 10 smartphone"),
        ("红米手机 实拍", "Redmi smartphone"),
    ),
    "三星 Galaxy 手机 真机": (
        ("三星 Galaxy S10", "Samsung Galaxy S10 horizontal cameras"),
        ("三星 Galaxy S20", "Samsung Galaxy S20 rectangular camera unit"),
        ("三星 Galaxy S21", "Samsung Galaxy S21"),
        ("三星 Galaxy S22 Ultra", "Samsung Galaxy S22 Ultra"),
        ("三星 Galaxy S24 Ultra", "Samsung Galaxy S24 Ultra pen squared polished metal back four camera lenses"),
        ("三星 Galaxy Z Flip", "Samsung Galaxy Z Flip foldable phone"),
        ("三星 Galaxy Z Fold", "Samsung Galaxy Z Fold foldable phone"),
    ),
}
_DETAILS = tuple(entry for group in _ALBUMS.values() for entry in group)
# 背面往往没有厂商标识，优先找能对齐肩键、电池盖、背键位置的实物图。
_VIEWS = ("back of a video game controller", "front of a video game controller")
_REAR = {
    "八位堂 Pro 2": "8BitDo Pro 2 back view", "八位堂 Pro 2 背面": "8BitDo Pro 2 back view",
    "八位堂 Ultimate 2C": "8BitDo Ultimate 2C back",
    "索尼游戏手柄": "Sony DualSense controller back", "DualSense Edge": "DualSense Edge back",
    "DualShock 4 手柄": "DualShock 4 controller back",
    "Switch Pro 手柄": "Nintendo Switch Pro controller back",
    "Switch 2 Pro 手柄": "Nintendo Switch 2 Pro controller back",
    "Xbox 无线手柄": "Xbox Wireless Controller back", "Xbox Elite Series 2": "Xbox Elite Series 2 back",
}
_TERMS = (GAMEPAD_TERMS | HANDSET_TERMS | frozenset(TYPES[0].values()) | {term for _, term, _ in _FAMILIES if term}
          | {term for term, _ in _DETAILS} | set(_REAR.values()))
_PAIRS = (("Xbox 无线手柄", "Xbox Elite Series 2"), ("Switch Pro 手柄", "Switch 2 Pro 手柄"),
          ("索尼游戏手柄", "DualSense Edge"))
_PAD_BRANDS = {"SCUF 手柄": "SCUF ", "SCUF Instinct Pro": "SCUF ", "良值 Switch 手柄": "良值 ",
               "八位堂手柄": "八位堂 ", "八位堂 Pro 2": "八位堂 Pro 2", "八位堂 Pro 2 背面": "八位堂 Pro 2",
               "八位堂 Ultimate 2C": "八位堂 Ultimate ", "盖世小鸡手柄": "GameSir ",
               "GameSir G7 SE": "GameSir ", "GameSir G7 HE": "GameSir ",
               "ROG 雷切手柄": "ROG ", "雷蛇手柄": "Razer ", "飞智游戏手柄": "飞智"}


def check_family(queries, value, status):
    """图片粗分类只能否决外观近似的冲突款或缩小结论，不能把检索词提升为商品型号。"""
    if not value or not queries:
        return value, status
    top = queries[0]
    if ((top in _PAD_BRANDS and not value.startswith(_PAD_BRANDS[top]))
            or (top in ("第三方游戏手柄", "第三方 Switch 手柄")
                and value.startswith(("Xbox ", "Nintendo ", "Sony ")))):
        return "", "ambiguous"
    if (((top == "Xbox 无线手柄" or top in GAMEPAD_TERMS) and value == "Xbox Elite Series 2")
            or (top == "Xbox Elite Series 2" and value == "Xbox Wireless Controller")):
        return "Xbox 手柄", "photo_series"
    return value, status


def rear_queries(queries):
    """保留主检索词及一个竞争款，用背面视角补足跨语言来源，不增加请求总数。"""
    if not queries or queries[0] not in _REAR:
        return queries[:3]
    angle = _REAR[queries[0]]
    rival = next((_REAR[q] for q in queries[1:] if q in _REAR and _REAR[q] != angle), None)
    return (queries[0], angle, rival) if rival else (queries[0], angle)


def _vision(command, images):
    """跨进程只传一批内存 JPEG，不向子进程交付文件路径、标题、网址或用户原话。"""
    if not 1 <= len(images) <= 33 or any(not 0 < len(image) <= 256 * 1024 for image in images):
        raise ValueError("图像批次大小异常")
    data = json.dumps([base64.b64encode(image).decode("ascii") for image in images]).encode("ascii")
    response = subprocess.run([asset_dir() / "read-labels", command], input=data, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=6, check=True)
    results = json.loads(response.stdout)
    if not isinstance(results, list) or len(results) != len(images) - (command == "--compare"):
        raise ValueError("比对回执与输入不符")
    return results


def _unit(vectors):
    """返回单位向量。非有限、空或意外维数的输出不能进入相似度排序。"""
    if vectors.ndim != 2 or vectors.shape[1] != 768 or not np.isfinite(vectors).all():
        raise ValueError("视觉编码维度不符")
    length = np.sqrt((vectors * vectors).sum(axis=1, keepdims=True))
    if np.any(length <= 1e-8):
        raise ValueError("视觉编码为空")
    return vectors / length


@lru_cache(maxsize=1)
def _encoder():
    """首次获授权查图时载入，文本模型仅编码内置词表，随后释放，只保留视觉模型。"""
    from tokenizers import Tokenizer
    directory = model_files("visual_match")
    tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
    texts = [f"a photo of a {label}.".lower() for _, _, label in _FAMILIES]
    texts.extend(f"a photo of a {label}.".lower() for _, label in _DETAILS)
    texts.extend(f"a photo of a {label}." for label in _VIEWS)
    tokens = np.array([tokenizer.encode(text).ids for text in texts], dtype=np.int64)
    if tokens.shape != (len(texts), 64):
        raise ValueError("视觉词表维度不符")
    text_model = cpu_session(directory / "text_model_int8.onnx")
    features = _unit(text_model.run(["pooler_output"], {"input_ids": tokens})[0])
    del text_model, tokenizer
    return cpu_session(directory / "vision_model_int8.onnx"), features


def _encode(session, encoded):
    """使用锁定模型的 RGB、224 像素和均值方差，逐张推理避免大批内存和跨图量化干扰。"""
    data = base64.b64decode(encoded, validate=True)
    rgb = np.frombuffer(data, dtype=np.uint8).reshape(224, 224, 4)[:, :, :3]
    tensor = (rgb.astype(np.float32) / 127.5 - 1).transpose(2, 0, 1)[None]
    return _unit(session.run(["pooler_output"], {"pixel_values": tensor})[0])[0]


@dataclass(frozen=True, repr=False)
class Photo:
    """在一轮检索内持有中央实物和本地特征。不能用检索词替代视觉近邻。"""

    image: bytes
    kind: str
    queries: tuple
    vector: object = None
    bar: CameraBar | None = None

    def scores(self, thumbnails, cancelled):
        """对每个原始位置回传相似度，拒绝跳过坏图后错配到别的商品标题。"""
        return self.compare(thumbnails, cancelled)[0]

    def compare(self, thumbnails, cancelled):
        """只解码一次，给同一组图片的向量打分与局部布局校验共用有界像素。"""
        if self.vector is None:
            values = _vision("--compare", [self.image, *thumbnails])
            scores = [1 - distance * distance / 2 if type(distance) in (float, int) and 0 <= distance <= 2
                      else None for distance in values]
            return scores, None
        session, _ = _encoder()
        values = []
        pixels = _vision("--pixels", thumbnails)
        for raw in pixels:
            if cancelled():
                return [], None
            score = float((_encode(session, raw) * self.vector).sum()) if raw else None
            values.append(score if score is not None and math.isfinite(score) else None)
        return values, pixels


def _layout_override(image, kind, scores, best, target):
    """仅在手机、手柄近音冲突且类别和实物布局都有强证据时更换图库。型号仍须由网页核对。"""
    observed, query, _ = _FAMILIES[best]
    if {kind, observed} != {"手机", "手柄"} or scores[best] < .12:
        return None
    rival = max(scores[i] for i, (family, *_) in enumerate(_FAMILIES) if family == kind)
    if scores[best] < rival + .05:
        return None
    if query == "苹果 iPhone 手机 图赏":
        bar = camera_bar(image)
        if bar:
            return Photo(image, observed, bar.queries(), target, bar)
    if query == "Xbox 无线手柄" and scores[-1] > scores[-2] + .01:
        queries = gamepad_queries(image, (query,))
        if queries[0] in GAMEPAD_TERMS:
            return Photo(image, observed, queries, target)
    return None


def prepare(image, kind_hint, category):
    """无字单图也能选择要检索的图库。缺少可选模型时保留 Apple Vision 的品类和比对路径。"""
    kind = kind_hint if kind_hint in TYPES[0].values() else ""
    observed = category if category in TYPES[0].values() else ""
    try:
        session, words = _encoder()
        target = _encode(session, _vision("--pixels", [image])[0])
    except (ImportError, OSError, ValueError, subprocess.SubprocessError, TypeError, RuntimeError):
        kind = kind or observed
        fallback = {"手柄": ("索尼游戏手柄", "Xbox 无线手柄", "Switch Pro 手柄"),
                    "手机": ("手机背面", "苹果 iPhone 手机 图赏", "小米手机 实拍")}
        return Photo(image, kind, fallback.get(kind, (kind,) if kind else ()))
    scores = (words * target).sum(axis=1)
    order = np.argsort(-scores[:len(_FAMILIES)])
    best = order[0]
    if not kind:
        kind = _FAMILIES[best][0] if scores[best] >= .085 else ""
        kind = kind or observed
    elif alternate := _layout_override(image, kind, scores, best, target):
        return alternate
    queries = tuple(_FAMILIES[i][1] for i in order if _FAMILIES[i][0] == kind and _FAMILIES[i][1])
    if kind == "手机" and "苹果 iPhone 手机 图赏" in queries[:3]:
        bar = camera_bar(image)
        if bar:
            return Photo(image, kind, bar.queries(), target, bar)
    if queries and kind == "手柄":
        # 同款正反面走不同图集，但只占一次候选位置，留空位给其他外形相近的产品。
        if queries[0] in {"八位堂 Pro 2", "八位堂 Pro 2 背面"}:
            queries = (queries[0], *(q for q in queries[1:] if not q.startswith("八位堂 Pro 2")))
        # 让外壳相近的两款都能参与竞争，避免只在一款的搜索结果里挑一张最近的图片。
        for pair in _PAIRS:
            if queries[0] in pair:
                queries = tuple(dict.fromkeys((queries[0], *pair, *queries)))
                break
        if scores[-2] > scores[-1] + .01:
            queries = rear_queries(queries[:5])
        else:
            queries = gamepad_queries(image, queries)
    if queries and queries[0] in _ALBUMS:
        group = _ALBUMS[queries[0]]
        ordered = np.argsort(-scores[len(_FAMILIES):len(_FAMILIES) + len(_DETAILS)])
        queries = (queries[0], *(_DETAILS[i][0] for i in ordered if _DETAILS[i] in group))
    if not queries and kind:
        queries = (kind,)
    return Photo(image, kind, queries[:3], target)


def allowed_query(text):
    """只认本机词表或从公开资料规范化的产品代际，禁止发送 OCR 行、标题或原话。"""
    return isinstance(text, str) and bool(text) and (text in _TERMS or safe_refinement(text))
