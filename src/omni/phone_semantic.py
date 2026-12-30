"""同轮语义建议。只在本机处理已确认的短转写，不看图、不读记忆、不装载声音或任务模型。"""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import lru_cache
import re

import numpy as np

from .dialogue import incomplete_transcript, visual_key
from .phone_models import cpu_session, model_files
from . import phone_roles


TOPICS = ("model", "brand", "view", "abstain", "ordinary", "task", "device", "weather")
WIDTH = 512
SCALE = 4096
# 领域词只有 0.1 的输入幅度。是否取景和外发另由原句、隐私检查及本次授权逐项复核。
_MARKS = tuple(re.compile(r) for r in (
    r"型号|机型|款号|货号|车型|款名|哪一?款|哪一?代|第几代|哪个系列|哪个版本|同款",
    r"品牌|厂牌|商标|牌子|logo|谁家|哪家",
    r"这[台件条只瓶辆块部副把双枚支对盏款个款盒顶]|那[台件条只瓶辆块部副把双枚支对盏款个盒顶]",
    r"镜头|画面|照片|外观|外形|眼前|面前|[手脚]上|手里|手中|我(?:正|在)?(?:拿|举|指|握|戴)",
    r"识别|认[个出一下得认]|看[一下看]|分辨|辨[认别]|比[对一比]",
    r"联网|上网|网上|搜|查询|查[一查看个下找]|核对|检索|对照|比对|找[一同个下]",
    r"别(?!的|[字处人])|不(?:要|许|准|能|让|用|必|会|查|问|拍|看|找|想|需要)|禁|没[让说]",
    r"算了|当我|不问了|别[猜说]|跳过|取消|停一?下|撤回|改主意|我自己",
    r"原话|台词|举例|说什么|翻译|造句|说这|刚才说|模仿|朗读|如果|有人|他们|人家|[他她]说|问我",
    r"只|单凭|光看|外传|上传|传[给到出]|隐私|本地",
    r"我想|我问|麻烦|帮我|请|给我|你[看能帮]|能不能|告诉我",
    r"一般|通常|为什么|为啥|常见|由来|区别|什么意思|代表|怎么说|如何|原理|概念|一定",
    r"还是|多[少大重长]|[有哪]几|几[行颗只口排张个]|几个|总共|还剩|在哪|哪边|有啥|有什么|能看",
    r"材料|文字|字母|位置|状态|表面|样子|图案|有多|颜色|材质|重量|是什么|干嘛|干什么|写的",
    r"系统|本机|这台电脑|cpu|内存|进程|硬盘|系统盘|充电|电池|电量|现在几点|mac|电脑",
    r"天气|温度|气温|气象|预报|度|气候|雨|雪|紫外线|风|湿度|带伞|出门",
    r"早上|早晨|上午|明[晚早天儿]|后天|晚上|周[一二三四五六日末]|下周|傍晚|今天|下午|今晚",
    r"保存|文档|打开|取消|记住|记[一住下个]|后台|创建|文件|报告|给[他她]|申请|处理|安排|搜索结果|任务|写一",
))


FEATURES = WIDTH + len(_MARKS)
_BOUND = ContextVar("phone_semantic", default=None)


@dataclass(frozen=True)
class Proposal:
    """话题、相对次选的差值和旁白分数。任何分数都不等于获得工具许可。"""

    source: str = field(repr=False)
    topic: str
    margin: float
    abstain: float
    references: phone_roles.References | None = field(default=None, repr=False)


class Encoder:
    """沿用记忆模块的固定中文编码器权重，不实例化 Chroma，也不保留输入或向量。"""

    def __init__(self, folder):
        """调用方已核对资源大小、摘要及布置目录。训练与推理均为 CPU 单句输入。"""
        from tokenizers import Tokenizer
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.session = cpu_session(folder / "model_int8.onnx", threads=2)
        self.inputs = tuple(item.name for item in self.session.get_inputs())

    def encode(self, key):
        """本轮只前向计算一次。返回特征和词元对原文的偏移，不把话轮写入实例。"""
        sentence = self.tokenizer.encode(key)
        if sentence.overflowing or not 3 <= len(sentence.ids) <= 128:
            raise ValueError("口语句子长度不适用")
        values = dict(input_ids=sentence.ids, attention_mask=sentence.attention_mask, token_type_ids=sentence.type_ids)
        feeds = {name: np.asarray([values[name]], dtype=np.int64) for name in self.inputs}
        out = self.session.run(None, feeds)[0]
        return out, sentence.offsets

    def features(self, text, *, encoded=None):
        """CLS 按句归一化，与领域标志拼接。截断或非正常输出没有分类结果。"""
        key = visual_key(text)
        out = self.encode(key)[0] if encoded is None else encoded
        vector = out[0, 0] if out.ndim == 3 else out[0]
        norm = np.linalg.norm(vector)
        if vector.shape != (WIDTH,) or not np.isfinite(norm) or norm < 1e-7:
            raise ValueError("口语特征无效")
        cues = np.asarray([bool(mark.search(key)) for mark in _MARKS], dtype=np.float64)
        return np.concatenate((vector / norm, cues * .1))


class Classifier:
    """话题与撤回、旁白分开拟合。模型只给出封闭类别与分数，不创作工具参数。"""

    def __init__(self, folder):
        """只读定长有符号整数包，不加载 Python 对象、外部图或可执行代码。"""
        raw = (folder / "intent.i16").read_bytes()
        shape = (FEATURES + 1, len(TOPICS))
        if len(raw) != shape[0] * shape[1] * 2:
            raise ValueError("口语分类参数大小不符")
        self.weights = np.frombuffer(raw, dtype="<i2").reshape(shape).astype(np.float64) / SCALE
        self.encoder = Encoder(folder)
        try:
            self.roles = phone_roles.parameters(folder, WIDTH, SCALE)
        except (OSError, ValueError, KeyError):
            self.roles = None

    def predict(self, text):
        """保留原句用于当次逐字核对，旁白分数不参加话题排名。"""
        key = visual_key(text)
        if self.roles is None:
            vector = self.encoder.features(text)
        else:
            encoded, offsets = self.encoder.encode(key)
            vector = self.encoder.features(text, encoded=encoded)
        scores = np.einsum("i,ij->j", vector, self.weights[:-1]) + self.weights[-1]
        if not np.isfinite(scores).all():
            raise ValueError("口语分类结果无效")
        index = TOPICS.index("abstain")
        abstain = float(scores[index])
        scores[index] = -np.inf
        second, first = scores.argsort()[-2:]
        refs = None
        if self.roles is not None and TOPICS[first] == "model" and encoded.ndim == 3:
            try:
                refs = phone_roles.references(encoded[0], offsets, len(key), self.roles)
            except ValueError:
                # 异常偏移只禁用本次的片段补充，整句话题与原有授权仍能独立工作。
                pass
        return Proposal(text, TOPICS[first], float(scores[first] - scores[second]), abstain, refs)


@lru_cache(maxsize=1)
def _classifier():
    """每个进程只装一次锁定资源。跳过手机模型安装时保留原有短句和工具语法。"""
    try:
        return Classifier(model_files("phone_intent"))
    except Exception:
        return None


def propose(text):
    """工作线程在取得正式转写后调用，不能在音频回调、队列锁或事件主线程上加载和推理。"""
    if (not isinstance(text, str) or incomplete_transcript(text) or not 8 <= len(text) <= 100
            or not re.fullmatch(r"[一-鿿a-zA-Z0-9 ，,。！？?!、.]+", text) or not 7 <= len(visual_key(text)) <= 64):
        return None
    try:
        classifier = _classifier()
        return classifier.predict(text) if classifier else None
    except Exception:
        # 单句故障仍走原始对话路径，不重试、不换服务。
        return None


@contextmanager
def bind(proposal):
    """只绑定一次同步裁决。异步工作即使继承上下文也只能看到已清空的槽位。"""
    active = [proposal]
    token = _BOUND.set(active)
    try:
        yield
    finally:
        active[0] = None
        _BOUND.reset(token)


def suggestion(text):
    """不接受改写后的句子、来自模型的指令或上一个话轮的候选。"""
    active = _BOUND.get()
    proposed = active[0] if active else None
    return proposed if proposed and text == proposed.source else None
