"""本次连接的单款商品短期指代。只由已交付的独立查图结论建立，不从字幕、任务或旧原图恢复。"""

import asyncio
from dataclasses import dataclass
import re
import time
from weakref import ref


_MATERIAL = r"(?:玻璃|金属|塑料|塑胶|陶瓷|钛(?:合金|金属)?|不锈钢|铝(?:合金|金属)?|硅胶|橡胶|皮革|皮|织物)"
_ASK = re.compile(
    r"(?:请问|麻烦你?|请你?|我想知道|再|那(?:么)?|还有|顺便问一下|帮我|给我|替我|"
    r"上网|联网|查查|查一?下|查一查|看看|看一?下|搜一?下|查官网|(?:去|从)官网|核实一下){0,6}"
    r"(?P<prior>刚才|刚刚|方才)?(?:你?说的|查到的|识别的|那一?款|同一款)?"
    r"(?P<point>它|这(?:一?[个款台部件只副把])?|那[个台部件只副把])?"
    r"(?P<kind>手机|手表|手柄|耳机|音箱|相机|平板|电脑|设备|东西|产品)?的?"
    r"(?P<part>[\u4e00-\u9fff]{2,8}?)"
    r"(?P<ask>(?:到底|具体|主要)?(?:是用的?|是|用的|用的是|用了|采用的|采用的是|采用了|用)?"
    r"(?:(?:哪一?种|什么|啥)(?:样的)?(?:材料|材质|质地|用料|东西)?(?:做|制成|制作|造)?的?|"
    r"的?(?:材料|材质|用料|质地)(?:是啥|是什么|用的是什么|怎么样)?|"
    rf"是不是{_MATERIAL}(?:做的|制成的|的)?|{_MATERIAL}(?:做的|制成的|的)?(?:还是{_MATERIAL}的?|[吗么嘛])"
    r")[呢吗么呀啊吧呐嘛]{0,2}|[呢呐哪])"
)
_KINDS = {
    "后盖": {"手机", "平板", "手表"}, "边框": {"手机", "平板", "手表", "笔记本电脑"},
    "正面": {"手机", "平板"}, "机身": {"手机", "相机", "笔记本电脑", "平板"},
    "表壳": {"手表"}, "表镜": {"手表"}, "表背": {"手表"},
    "握把": {"手柄", "相机"}, "耳垫": {"耳机"}, "耳罩": {"耳机"}, "头带": {"耳机"},
    "网布": {"音箱"},
}


def _part(text, kind, material, frame):
    """完整问句只投影出一个部件。多物、多意图、转述、否定、许可条件、隐私或未知补语不拼接。"""
    from .dialogue import incomplete_transcript, visual_key
    from .phone_address import not_addressed
    from .phone_context import reported_speech
    from .phone_request import withheld
    from .phone_specs import part_name
    if (type(text) is not str or not re.fullmatch(r"[\u4e00-\u9fff ，。！？、,!?]{2,64}", text)
            or incomplete_transcript(text) or not_addressed(text) or reported_speech(text)):
        return ""
    key = visual_key(text)
    match = _ASK.fullmatch(key)
    if not match or withheld(key):
        return ""
    if not material and not re.search(r"材料|材质|质地|做|制|造|用|" + _MATERIAL, match["ask"]):
        return ""
    noun = "笔记本电脑" if match["kind"] == "电脑" else match["kind"]
    if noun not in {None, kind, "产品", "东西", "设备"}:
        return ""
    if not frame and not match["prior"] and match["point"] not in {None, "它"}:
        return ""
    name = part_name(match["part"])
    return name if name and (name == "外壳" or kind in _KINDS.get(name, ())) else ""


def _stamp(jpeg):
    """在工作线程计算中心区域显著边缘的方向和平均色，不跨轮保留像素、图片或元数据。"""
    from .phone_evidence import center_pixels
    if type(jpeg) is not bytes or not jpeg:
        return None
    frame = center_pixels(jpeg)
    if frame is None:
        return None
    import cv2
    import numpy as np
    patch = cv2.resize(frame, (64, 64), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    dx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, scale=1 / 8)
    dy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, scale=1 / 8)
    limit = max(3, float(np.percentile(np.maximum(abs(dx), abs(dy)), 82)))
    # 在左右各留四位空白，整行平移不会碰到相邻行。纯背景和无边缘的帧不能佐证同物。
    sides = tuple(int.from_bytes(np.packbits(np.pad(edge > limit, ((0, 0), (4, 4)))))
                  for edge in (dx, dy, -dx, -dy))
    weight = sum(x.bit_count() for x in sides)
    return (sides, weight, cv2.mean(patch)[:3]) if weight >= 32 else None


def _same(first, second):
    """仅容忍小幅整体平移。要求至少一半有向轮廓重叠，避免大面积同色桌面掩盖主体的变化。"""
    if not first or not second or max(abs(a - b) for a, b in zip(first[2], second[2])) > 28:
        return False
    for dx in range(-4, 5):
        for dy in range(-4, 5):
            shift = dx + 72 * dy
            shared = sum(((a >> shift if shift > 0 else a << -shift) & b).bit_count()
                         for a, b in zip(first[0], second[0]))
            if 4 * shared >= first[1] + second[1]:
                return True
    return False


def model_evidence(guard, answer):
    """部件追问与原声回放共用取证边界，只认有来源的单一公开型号和相符的物品类别。"""
    from .phone_evidence import Evidence
    from .phone_identity import identity_kind, verified_name
    from .phone_labels import LabelReading, valid_evidence
    if (guard.topic != "search" or guard.is_set() or guard.manual or guard.receipt_only or guard.work_plan
            or guard.product_followup or guard.product_position == "unclear" or not guard.playback_permissions()
            or type(answer) is not Evidence or answer.search not in {"model", "photo"}
            or type(answer.labels) is not LabelReading or answer.labels.status not in {"matched", "printed", "unclear"}
            or "model" in answer.labels or not valid_evidence(answer.text)):
        return None
    name = verified_name(answer.text)
    kind = identity_kind(name)
    return (name, kind) if kind and (not guard.product_kind or kind == guard.product_kind) else None


def model_presented(guard, label, line):
    """展示的整句必须是签发原句或按同一物品的附问与核对结果完整重建的复合回答。"""
    from .phone_product_question import detail_answer, joined_detail, spec_line
    if not isinstance(line, str) or not line:
        return False
    if line == label:
        return True
    question = guard.product_question
    if question and guard.product_spec:
        return line == spec_line(label, question, guard.product_spec)
    if question and guard.product_detail:
        if line == joined_detail(label, detail_answer(question, guard.product_detail)):
            return True
        # 云端整段属性原声已经按完整陈述校验过，不能套用本机的口语改写后再比较。
        intact = detail_answer(question, guard.product_detail, intact=True)
        return bool(intact and line == label + intact)
    return False


class _Access:
    """保留原访问条件。任一话轮发现失效就永久撤销，后续恢复开关不会续借这份身份。"""

    def __init__(self, permissions):
        """仅接收不取锁的权限检查，不捕获原话、语音或图片。"""
        self.access = permissions

    def __call__(self):
        """只读原始许可，不能调用已自然结束的旧语音的取消标志。"""
        try:
            if self.access and all(check() is True for check in self.access):
                return True
        except (AttributeError, TypeError, RuntimeError):
            pass
        self.access = ()
        return False


@dataclass(frozen=True, repr=False)
class _Model:
    """独立核验的型号、来源权限和物品类别。任务许可仅作同一实例对照，不能通过追问新增。"""

    name: str
    kind: str
    stamp: object
    allowed: _Access
    work: object
    until: float
    origin: int


@dataclass(frozen=True, repr=False, eq=False)
class _Request:
    """一次话轮领取一个部件，不保留转写，绝不能用于重放之前的图搜。"""

    model: _Model
    part: str

    @property
    def question(self):
        """用封闭词表重建问题，型号只用于本机选目录。"""
        return self.part + "是什么材质"

    def statement(self, spec):
        """从同款同部件的原始凭据恢复完整可读句。关联字段与未核实情况都有独立限定。"""
        from . import phone_specs
        name = self.model.name
        if spec is None:
            return "刚才的相似款是" + name + "。我还没核实" + self.part + "的具体材质。"
        scope = "按刚才相似款" + name + "的官方资料，"
        if phone_specs.checked(spec, name, self.question):
            return scope + spec.answer
        nearby = phone_specs.related_name(name, self.question)
        if nearby and phone_specs.checked(spec, name, nearby + "是什么材质"):
            return scope + spec.answer + self.part + "的材质没有单独说明。"
        return ""


class ProductTrail:
    """每次连接独有。话轮只按开口顺序替换，发出查询前、接收和准备发音时再次核对。"""

    def __init__(self):
        """序号使用单调时钟，旧任务和已挂起话轮不能把早先的产品重新写入。"""
        self._latest = 0
        self.clear()

    def clear(self):
        """换物、停播、断连或撤权后同步清空未交付凭据和所有下一问资格。"""
        self._current = self._pending = self._model = self._request = None
        self._material = False

    def expire(self):
        """45 秒从原型号建立时起算，连续追问不得延长原始许可。"""
        model = self._model or (self._pending[1] if self._pending else None)
        if model and (time.monotonic() >= model.until or not model.allowed()):
            self.clear()

    def follows(self, text, *, frame=True):
        """仅在本连接刚核实了型号时放行省略的部件问句，不凭单独的‘呢’唤醒。"""
        self.expire()
        return bool(self._model and _part(text, self._model.kind, self._material, frame))

    def repeat(self, guard, origin):
        """重听相同型号不会续期或更换跟进对象，询问更早的物品则撤下当前跟进资格。"""
        if guard.view_time <= self._latest:
            return
        self._latest = guard.view_time
        self.expire()
        if self._model is None or self._model.origin != origin:
            self.clear()
        else:
            self._current = self._pending = self._request = None

    def begin(self, guard, text, *, enabled, frame):
        """仅对当前最终用户问句签发。非承接的完整新问题立即清除旧物品。"""
        if guard.view_time <= self._latest:
            return False
        self._latest = guard.view_time
        self.expire()
        prior = self._model
        part = (prior and enabled and not guard.manual and not guard.is_set()
                and _part(text, prior.kind, self._material, frame))
        self.clear()
        self._current = ref(guard) if enabled and (frame or part) and not guard.manual and not guard.is_set() else None
        if not part or not guard.bind_validity(prior.allowed):
            return False
        from .phone_product_question import ProductQuestion
        self._model, self._material = prior, True
        self._request = guard.product_followup = _Request(prior, part)
        guard.product_question = ProductQuestion("", self._request.question, ("material",), "")
        return True

    def _owns(self, guard):
        """同一连接中的最新开口才有资格记录证据或继续取证。"""
        return self._current is not None and self._current() is guard and not guard.is_set()

    async def stage(self, guard, answer, jpeg, work):
        """只接收查图协程核对过的单一独立候选。收件箱、字幕、OCR 代号和外形建议不能写入。"""
        if (not self._owns(guard) or guard.product_position or not jpeg
                or not (identity := model_evidence(guard, answer))):
            return
        name, kind = identity
        stamp = await asyncio.to_thread(_stamp, jpeg)
        if self._owns(guard) and stamp is not None:
            from .phone_work import PhoneWork
            task = ref(work) if isinstance(work, PhoneWork) and work._alive() else None
            access = _Access(guard.playback_permissions())
            if guard.bind_validity(access):
                self._pending = answer.text, _Model(name, kind, stamp, access, task, time.monotonic() + 45, guard.view_time)

    def publish(self, guard, line):
        """只有该语音结论真正交给前台才开放追问。不能凭看似合法的同名字符串写入上下文。"""
        self.expire()
        if not self._pending or not self._owns(guard):
            return
        label, model = self._pending
        if not model.allowed() or not model_presented(guard, label, line):
            return
        self._pending = None
        self._model = model
        self._material = getattr(guard.product_question, "aspects", ()) == ("material",)

    async def resolve(self, guard, jpeg, work, *, authorized=None):
        """优先同型号的原厂直接字段。缺项只读同页相邻部件，再按独立任务许可补查公开资料。"""
        from . import phone_specs
        from .phone_receipt import receipt
        request = self._request
        if not request or request is not guard.product_followup or not self._owns(guard):
            return None
        self._request = None
        model, question = request.model, request.question

        def stopped():
            """查询权限只在本次用户请求生效，不允许转写重排、暂停或更换连接后再次扩权。"""
            return (not self._owns(guard) or guard.paused or guard.suspended or self._model is not model
                    or time.monotonic() >= model.until or not model.allowed())

        if stopped():
            return None
        if jpeg and not _same(model.stamp, await asyncio.to_thread(_stamp, jpeg)):
            if self._owns(guard):
                self.clear()
                if model.work and model.work() is work and work is not None:
                    work.observe(guard, "")
            return None
        if stopped():
            return None
        spec = None
        if phone_specs.eligible(model.name, question):
            spec = await phone_specs.lookup(model.name, question, should_stop=stopped)
        if stopped():
            return None
        if phone_specs.checked(spec, model.name, question):
            words = request.statement(spec)
            status = "completed"
        else:
            spec = phone_specs.related(model.name, question)
            words = request.statement(spec) if spec else ""
            if not words:
                spec = None
            status = "partial"
            if (model.work and model.work() is work and work is not None and work._alive()
                    and authorized and authorized() and not stopped()):
                query = model.name + " " + request.part + "材质"
                plan = work.plan("上网查一下" + query)
                if (plan and plan.kind == "web" and plan.scope == ("web", query)
                        and plan.lookup and not plan.prior and not plan.view and not stopped()):
                    extra = await work.run(plan, guard, active=lambda: authorized() and not stopped())
                    if extra.status == "queued":
                        if not guard.bind_validity(authorized):
                            return None
                        guard.receipt_only = True
                        words += "我在后台继续查" + request.part + "的材质。"
                        status = "queued"
            if not words:
                words = request.statement(None)
        if stopped():
            return None
        signed = receipt(status, words, public=True)
        if signed.cloud != words:
            return None
        guard.product_spec = spec
        return signed.cloud
