"""手机百炼的开口图与播放保护。所有判定仅限当前连接。"""

import asyncio
import re
import time
import unicodedata

import numpy as np

from . import bailian_prompt, bailian_protocol
from .dialogue import visual_key
from .phone_brand import brand_question
from .phone_context import quoted_product_request, reported_speech
from .phone_dialogue import PhoneGuard, directed_turn, label_fields, matches_calculation, number_answer, visual_turn
from .phone_fallback import (brand_hint, product_fallback, product_terms, spoken_brand_hint, valid_brand_hint,
                             visual_hint, web_brand_hint)
from .phone_interrupt import MAX_HOLD
from .phone_labels import (CUE, NO_FRAME_CUE, SEARCH_CUE, SEARCH_FAILED, SEARCH_MISS, TARGET_CUE, WEB_FAILED, LabelReading,
                           label_answer, matches_labels, read_labels, valid_evidence)
from .phone_playback_history import ShortAudioBudget, append_compact
from .phone_products import BRANDS, matches, product_kind
from .phone_receipt import _PRIVATE, _sensitive, failure, observation, receipt, valid_cloud_line
from .phone_recall import NO_RECALL
from .phone_search import identify
from .phone_target import target_frame, target_position
from .phone_task_language import draft_query


# 长回复备足 1.28 秒可提前起播，慢包沿用声卡的 150 ms 起播上限。
PREBUFFER_SAMPLES = 24000 * 1280 // 1000
# 只压掉异常的数字静音前缀，保留起音前最后 150 毫秒。首个有效样本之后不再触碰节奏。
_PREROLL = 24000 * 150 // 1000
_PCM_STEP = 1 / 32768
# 未听部分包括已经进声卡的余音。每条最多约 8.6 MB 浮点 PCM，已消费部分不再占暂存额度。
MAX_UNHEARD_SAMPLES = 90 * 24000
MAX_REPLY_SECONDS = 120
# 从同款核对返回算起，准备型号短句也消耗这个窗口。挂起或重试不重置等待期限。
_DETAIL_WINDOW = 5.
_NO_MODEL = frozenset((CUE, SEARCH_FAILED, SEARCH_MISS, WEB_FAILED))
_UNCERTAIN = re.compile(r"不确定|不太确定|看不[到清出]|看得不|不知道|不明显|不清楚|不清晰|不容易|"
                        r"没看[到清出]|没(?:有|法)|未(?:能|见|发现)|无法|不能|难以|认不[出清]|辨认不出")
_BRAND_DETAIL = re.compile(r"[红蓝绿黄紫黑白灰粉橙金银棕]色|[单双三四]摄|摇杆|按键|接口|轮廓|形状|"
                           r"金属|塑料|玻璃|皮革|木质|圆形|长方|折叠|纹理|外形像|看起来像")
_BRAND_GUESS = re.compile(r"可能|也许|或许|大概|猜|疑似|貌似|似乎|好像|应该|不一定|未必|不敢|"
                          r"不(?:是|像)|未确认|模糊|或者|还是|仿制|兼容|适配|配件|[？?]")
_VALUE = r"(?:0|[1-9][0-9]{0,4})(?:\.[0-9]{1,3})?"
_YEAR = r"(?:19|20)[0-9]{2}年"
_DATE = r"(?:[1-9]|1[0-2])月(?:[1-9]|[12][0-9]|3[01])日"
_EVENT = r"(?:发货|寄件|出库|签收|收货|购买|下单|付款|生产|到期)日期"
_CLOCK = r"(?:[0-9]|1[0-9]|2[0-3])点(?:零[1-9]分|[1-5][0-9]分)?"
_DAY = rf"(?:周[一二三四五六日末]|工作日|(?:{_YEAR})?{_DATE})"
_HOURS = rf"{_CLOCK}到{_CLOCK}"
_READOUT = {
    "size": rf"标签上的尺寸是{_VALUE}乘{_VALUE}(?:厘米|毫米)。",
    "ruler": rf"按物体和尺子在同一平面估算，长约{_VALUE}(?:厘米|毫米)。",
    "room": rf"仪表显示的室温是-?{_VALUE}摄氏度。",
    "water": rf"仪表(?:显示的室温是-?{_VALUE}摄氏度|上标的是室温)，不能据此确定水温。",
    "schedule": (rf"(?:表上写着，{_DAY}(?:不开放|{_CLOCK}(?:开始|结束)开放|的开放时段是{_HOURS}(?:、{_HOURS}){{0,3}})"
                 rf"|(?:按表上安排(?:来得及)?|来不及了|到时还不能进，{_CLOCK}开始开放)，{_DAY}{_CLOCK}停止入场)。"),
}


def _valid_readout(text, question):
    """答句必须与提问所选的单一字段匹配。对照尺寸单位、指针和红线、测量边界及日期口径。"""
    from .phone_instruments import _DAYS, readout_kind
    kind = readout_kind(question)
    from . import phone_geometry
    if kind in phone_geometry.KINDS:
        return phone_geometry.valid_geometry(kind, text, question)
    if kind == "indicators":
        from .phone_indicators import valid_indicator_line
        return valid_indicator_line(text, question)
    if kind == "pickup":
        from .phone_pickup import valid_pickup_line
        return valid_pickup_line(text, question)
    if kind == "scale":
        from .phone_scale import valid_scale_line
        return valid_scale_line(text, question)
    if kind == "portions":
        from .phone_labeled_quantity import valid_labeled_total
        return valid_labeled_total(text, question)
    if kind == "convert":
        # 仅复算同帧首答给出的数值，不把换算结果当成第二次图像识别凭据。
        from .phone_conversion import valid_conversion_line
        return valid_conversion_line(text, question)
    if kind == "panel":
        from .phone_panel import panel_question, valid_gauge_line
        panel = panel_question(question)
        return (panel is not None and panel.mode == "gauge" and valid_gauge_line(text)
                and bool(panel.target) == ("红线" in text)
                and (not panel.unit or (panel.unit == "celsius") == ("摄氏度" in text)))
    if kind == "chart":
        from .phone_chart import valid_chart_line
        return valid_chart_line(text, question)
    if kind == "dial":
        from .phone_dial import valid_dial_line
        return valid_dial_line(text, question)
    if kind == "share":
        from .phone_ruler import valid_share_line
        return valid_share_line(text, question)
    if kind == "fit":
        from .phone_fit import valid_fit_line
        return valid_fit_line(text, question)
    if kind in ("cm", "mm"):
        if not text.endswith("厘米。" if kind == "cm" else "毫米。"):
            return False
        kind = "size"
    if kind in _READOUT:
        return bool(re.fullmatch(_READOUT[kind], text))
    if label := _DAYS.get(kind.removesuffix("_year")):
        if kind.endswith("_year") and re.fullmatch(rf"图里的{_YEAR}是新品标注，不能据此确定{label[:2]}年份。", text):
            return True
        # 相近日期只有明确说明所问字段缺失时才可以作为补充，不能拿发货日冒充签收日。
        data = re.fullmatch(rf"图上标的({_EVENT})是{_YEAR}{_DATE}(?:，没读到({_EVENT}))?。", text)
        return bool(data and (data[2] or data[1]) == label)
    return False


def _readout_line(text, question):
    """只签本机核验器可重建的有限字段，不允许把自由转写、指令或整张表的文字送去补读。"""
    if type(text) is not str or not 1 <= len(text) <= 112 or not _valid_readout(text, question):
        return None
    signed = receipt("completed", text, public=True)
    return signed.cloud if signed.cloud == text else None


def _same_readout(line, caption):
    """等值读法保留实时原声。仅消去明确的字段引导语，绝不忽略小数点、单位、否定和限定词。"""
    if bailian_prompt.matches(line, caption):
        return True
    value = unicodedata.normalize("NFKC", caption).strip()
    if line.startswith("标签上的尺寸是"):
        value = re.sub(r"^(?:(?:这张)?标签上?的?)?(?:尺寸(?:是|为))?", "", value)
        value = re.sub("(?i)cm", "厘米", re.sub("(?i)mm", "毫米", value))
        value = re.sub(r"(厘米|毫米)(?=\s*[xX×*乘].*\1[。.!！]?$)", "", value)
        value = re.sub(r"(?<=\d)\s*[xX×*]\s*(?=\d)", "乘", value)
        return bailian_prompt.matches(line.removeprefix("标签上的尺寸是"), value)
    if line.startswith("仪表显示的室温是") and "水温" not in line:
        value = re.sub(r"^(?:当前|现在|这里的|仪表显示的)?(?:室内温度|室温)(?:是|为)?", "", value)
        value = re.sub(r"°[Cc]", "摄氏度", value)
        return bailian_prompt.matches(line.removeprefix("仪表显示的室温是"), value)
    if line.startswith("表上写着，"):
        value = re.sub(r"^(?:表上写着|时间表上显示),?", "", value)
        value = re.sub(r"^(?:星期|礼拜)", "周", value)
        value = re.sub(r"(?:开门|开馆|开始营业)(?=[。.!！]?$)", "开始开放", value)
        value = re.sub(r"(?:关门|闭馆|结束营业)(?=[。.!！]?$)", "结束开放", value)
        return bailian_prompt.matches(line.removeprefix("表上写着，"), value)
    if line.startswith("图上标的"):
        return bailian_prompt.matches(line.removeprefix("图上标的"), value.removeprefix("单据上的"))
    return False


def readout_voice(client, text, gate):
    """临时补读资格只属于正在验证的本次话轮、原音色和同一份回执，不能拿同文另开语音。"""
    owner = getattr(gate, "readout_owner", None)
    return (type(owner) is CloudReply and owner.client is client and owner._readout_gate is gate
            and gate.playback is owner.guard and owner.readout_line is text and valid_cloud_line(text)
            and not owner.cancelled() and owner.guard.preparing() and not owner.handles_task
            and not owner.guard.manual and owner.complete and owner._view_access is not None
            and owner._view_access in owner.guard.playback_permissions()
            and _valid_readout(str(text), owner.recall_question))


def catalog_voice(client, text, gate):
    """只有取证协程正交付的同一份原厂回执可以单独合成。重签同文、跨客户端与重复调用均无权复用。"""
    owner = getattr(gate, "catalog_owner", None)
    if (type(owner) is not CloudReply or owner.client is not client or owner._catalog_gate is not gate
            or not owner._catalog or gate.playback is not owner.guard or owner.cancelled()):
        return False
    line, access, spec, question, request = owner._catalog
    if (line is not text or not valid_cloud_line(text) or owner.guard.product_spec is not spec
            or owner.guard.product_question is not question or owner.search_validity is not access
            or owner.guard.product_followup is not request or owner.guard.receipt_only
            or not access or not access() or not (client.consent_web_search or client.consent_reverse_search)):
        return False
    if request is not None:
        from .phone_product_followup import _Request
        return (type(request) is _Request and question is not None and request.question == question.view
                and request.model.allowed() and line == request.statement(spec))
    from .phone_product_question import spec_line
    return valid_evidence(owner.label_evidence) and line == spec_line(owner.label_evidence, question, spec)


def _answered_brand(line, kind):
    """必须能归到同一品牌。否定、候选和只知道品类不算答出，单独不确定型号不影响清晰商标。"""
    hint = visual_hint(line)
    names = matches(BRANDS, line) | matches(BRANDS, hint)
    category = product_kind(line)
    if len(names) > 1 or (kind and category and category != kind) or _BRAND_GUESS.search(line):
        return False
    if names:
        return bool(hint) or not _UNCERTAIN.search(line)
    # 明确说出一个未收录的商标时也可保留主声。只作免传图判定，不拿这个名字发起查询。
    claim = re.search(r"(?:品牌|牌子|商标)(?:是|叫做?|为)[“”\s]*([a-zA-Z]{2,24}|[\u4e00-\u9fff]{2,8})[”\s。.!！]*$", line)
    return bool(claim and not (_UNCERTAIN.search(line) or product_kind(claim[1])
                              or _BRAND_DETAIL.search(claim[1]) or re.search(r"未知|不详|看|清晰|颜色|图案", claim[1])))


def _brand_detail(jpeg, kind):
    """只在本机复查一次，印字、类别与隐私筛查结果都绑定同一帧。"""
    reading = read_labels(jpeg, web_products=True)
    return reading, brand_hint(reading, jpeg, kind=kind)

# “我说”“我没有”“今天”和停词后都可能接视觉追问。只筛选更具体的否定、转述、行程和集体招呼。
_BACKGROUND = (
    "别停", "不要停", "不用停", "不必停", "你别停", "你不要停", "请别停", "请不要停", "请你别停", "请你不要停",
    "我没说", "我没有说", "他喊", "她喊", "有人喊", "他说过", "她说过", "他说了", "她说了",
    "你先走", "你先去", "我先走", "我们先走", "我们先去", "我们一起去", "我已经到", "我已经走", "我们已经到", "我们已经走",
    "请各位", "大家好", "欢迎大家", "各位游客", "各位朋友",
) + tuple(day + part for day in ("昨天", "今天", "明天", "后天") for part in ("早", "晚", "上午", "中午", "下午"))
_INCOMPLETE = frozenset(phrase[:n] for phrase in _BACKGROUND for n in range(1, len(phrase)))
_VIEW_WORDS = re.compile(r"这|那|它|看|画面|场景|镜头|拍|描述|介绍|颜色|配色|型号|品牌|牌子|第几|标志|标识|上面|手里")
_QUESTION = re.compile(r"哪|什么|怎么|多少|几|谁|请问|帮我|麻烦|具体|官方|吗|呢|啥|换")
_PREVIEW_CHARS = str.maketrans("們別說場鏡頭號嗎沒過經歡遊邊側間讀籤", "们别说场镜头号吗没过经欢游边侧间读签")
_ENDPOINT = r"[零一二三四五六七八九十0-9]{1,3}"
# 只在独立问句开头匹配，不能从“不需要我继续…”中截出“要我继续…”。
_BOUNDARY = r"(?:^|(?<=[。!?,.;:、]))"
_REQUEST = r"(?:还)?(?:要不要|需不需要|是否需要|要|需要)(?:我)?"
_CONTINUE = r"(?:继续|接着)"
_ENDING = r"(?:吗|呢|\?)[。?!.]*$"
_CONTENT = r"(?:(?:刚才|之前)(?:的|那一?[个段篇])|[这那]一?[个段篇])(?:内容|讲解|话题|故事|介绍|说明|解释)"
_SPEAK = r"(?:说|讲解|讲|念|读|介绍|解释)"
_REPLY_QUESTION = re.compile(
    rf"{_BOUNDARY}(?:[你您]?{_REQUEST}{_CONTINUE}(?:{_SPEAK}(?:下去|{_CONTENT}|故事)?|{_CONTENT}(?:{_CONTINUE}?{_SPEAK})?)?"
    rf"|{_CONTENT}{_REQUEST}{_CONTINUE}{_SPEAK}?){_ENDING}"
)
_SEARCH_QUESTION = re.compile(
    rf"{_BOUNDARY}{_REQUEST}{_CONTINUE}(?:查询?|找|搜索?)(?:(?:刚才|之前)(?:的|那个))?"
    rf"(?:具体)?(?:型号|机型|同款){_ENDING}"
)
_COUNT_QUESTION = re.compile(
    rf"{_BOUNDARY}{_REQUEST}(?:从刚才停下的地方)?{_CONTINUE}"
    rf"(?:从(?P<start>{_ENDPOINT})(?:开始)?)?(?P<direction>往下|往上|往回|倒)?"
    rf"数数?(?:到(?P<end>{_ENDPOINT}))?(?:下去)?{_ENDING}"
)
_RESUME_QUESTIONS = {"count": _COUNT_QUESTION, "reply": _REPLY_QUESTION, "search": _SEARCH_QUESTION}
_RESUME_CHARS = str.maketrans("還從數繼續著嗎兩两〇說講剛題機詢個內號", "还从数继续着吗二二零说讲刚题机询个内号")


class PhoneImagePreview:
    """只供本轮待发图使用。中间转写不交付、不判停、不启动回复。"""

    def __init__(self):
        """仅保留规则命中的固定词头、事件标识和音频时钟，不缓存整句草稿。"""
        self.prefix = self.first_ms = None
        self.events = set()
        self.possible = self.confirmed = False

    def note(self, event, sent_ms):
        """用整份快照覆盖草稿。要求词组完整，且已确认或至少前两字在不同音频包间保持一致。"""
        text, stash = event.get("text"), event.get("stash")
        index, event_id = event.get("content_index"), event.get("event_id")
        if (type(index) is not int or index != 0 or not isinstance(event_id, str)
                or not 0 < len(event_id) <= 256 or not isinstance(text, str) or not isinstance(stash, str)
                or len(text) + len(stash) > 96 or len(self.events) >= 32):
            self.possible = self.confirmed = False
            self.prefix = None
            return
        if event_id in self.events:
            return
        self.events.add(event_id)
        stable = visual_key(text).translate(_PREVIEW_CHARS)
        key = stable + visual_key(stash).translate(_PREVIEW_CHARS)
        complete = key.startswith(_BACKGROUND)
        # 同景的初稿像旁白时，再按两路共用的整句规则保护定位、纠正和读短字的问法。
        self.possible = (complete or key in _INCOMPLETE) and not (
            _VIEW_WORDS.search(key) or _QUESTION.search(key) or (complete and visual_turn(key)))
        prefix = key[:2] if self.possible else None
        if self.prefix != prefix:
            self.first_ms = sent_ms
        self.prefix = prefix
        self.confirmed = self.possible and complete and (stable.startswith(_BACKGROUND) or sent_ms > self.first_ms)


class CloudReply:
    """持有一条语音问题的响应和待播声音，只有未挂起的前台话轮可以交付。"""

    def __init__(self, client, devices, previous, item_id, protected, *, work=None):
        """新话轮不复用旧声音。跨问只传递同景判断用的时间和视角标记。"""
        self.client, self.devices = client, devices
        self.item_id = item_id
        self.deadline = self.watchdog = self.response_id = None
        self.overlap = self.committed = self.complete = False
        self.response_cancelled = self.superseded = False
        self.reply_incomplete = self.reply_failed = self.failure_eligible = False
        self.failure_access = None
        self.stop_targets = frozenset()
        self.guard = PhoneGuard()
        self.visual = self.visual_without_frame = False
        self.waiting = True
        self.fields = ()
        self.detail_audio = None
        self._detail_until = 0.
        self.recall_question = ""
        self.recall_missing = False
        self.work, self.plan = work, None
        self.products = self.work_allowed = None
        self._catalog = self._catalog_gate = None
        self.plan_failed = self.caption_invalid = False
        self.observation_pending = False
        self.foreground = None
        self.label_evidence = ""
        self.calculation = ""
        self.frame = self.brand_frame = self.view = None
        self.table_frame = None
        self.readout_frame = self.readout_line = self._readout_gate = self._view_access = None
        self.brand_question = self.brand_search = self.brand_narration = False
        self._brand_at_opening = getattr(client, "consent_brand_search", False) is True
        self.search_validity = None
        if item_id and client.phone_usb:
            # 在收到开口时定下可用路线。最终转写只会收窄资格，不能把旧图改投另一服务。
            self._bind_search_route()
            if callable(access := getattr(client, "view_validity", None)):
                self._view_access = access(devices)
            if callable(access := getattr(client, "voice_validity", None)):
                self.failure_access = access(devices)
        self.image_withheld = self.image_filtered = False
        self.local_view_only = False
        self.audio = []
        self._short_audio = ShortAudioBudget()
        self._positive = self._negative = self._long_silence = False
        self.samples = 0
        self.last_audio = self.response_limit = 0.
        self.truncated = False
        self.spoken = self.pending_text = ""
        self.resume_topic = self.resume_tail = self.resume_sequence = ""
        self.voice_item = None
        self.audible = self.voice_invalid = self.audio_done = self.transcript_done = False
        self.text_source = None
        self.overflow = self.checked = False
        self.check = self.notice = self.pending_narration = None
        self.finished = asyncio.Event()
        self.last_visual = previous.last_visual if previous else 0.
        self.last_view = previous.last_view if previous else None
        self.protected = protected or (client.phone_usb and time.monotonic() - self.last_visual < 3)

    def wait_for_transcript(self, on_timeout, *, completed=False):
        """句末最多等三秒，响应完成后最多再等 400 ms。消息乱序不能延长原定时限。"""
        loop = asyncio.get_running_loop()
        end = loop.time() + (.4 if completed else 3.)
        if self.deadline is not None:
            if self.deadline.when() <= end:
                return
            self.cancel_deadline()
        self.deadline = loop.call_at(end, on_timeout, self)

    def cancel_deadline(self):
        """只清理本输入项的计时器，避免迟到事件解锁其他话轮。"""
        if self.deadline is not None:
            self.deadline.cancel()
            self.deadline = None

    def close(self):
        """立刻撤销本项的暂存和已排队音频，回收只属于本问题的后台工作。"""
        self.cancel_deadline()
        if self.watchdog:
            self.watchdog.cancel()
        self.guard.set()
        if self.check is not None and not self.check.done():
            self.check.cancel()
        self.frame = self.brand_frame = self.notice = self.pending_narration = self.detail_audio = None
        self.readout_frame = self.readout_line = self._readout_gate = self._view_access = None
        self.failure_access = None
        self._detail_until = 0.
        self.label_evidence = self.recall_question = ""
        self.table_frame = None
        self.audio.clear()
        self.spoken = self.pending_text = self.resume_tail = ""

    def keep_stop_only(self, earlier):
        """后问先确认时销毁旧问素材。只等原期限内的停词，作用范围冻结在旧问之前。"""
        if self.superseded or not self.waiting:
            return
        self.superseded = True
        self.stop_targets = frozenset(earlier)
        self.guard.set()
        self.frame = self.brand_frame = self.table_frame = None
        self.recall_question = ""
        self.audio.clear()
        self.spoken = self.pending_text = self.resume_tail = ""

    @property
    def recalling(self):
        """回问旧物只允许已播过的原声或缺记录提示，两者都不接收当前画面的自动回答。"""
        return self.guard.replay_copy is not None or self.guard.repeat_model is not None or self.recall_missing

    @property
    def handles_task(self):
        """任务规划失败也必须压住自动回复，不能把模型猜测当成工具回执。"""
        return self.plan is not None or self.plan_failed

    @property
    def needs_caption(self):
        """只有当前图的普通视觉短答会被作为资料，不采用未经核验的型号。"""
        return ((self.work is not None or self.brand_frame is not None or self.guard.answer_copy is not None)
                and self.visual and not (self.fields or self.visual_without_frame))

    def limit_view(self, text):
        """本轮强本地限制只能收紧。已进入实时连接的开口帧不能撤回，不再追加检索、制件或读数补发。"""
        from .phone_view_only import local_view_required
        if self.local_view_only:
            return True
        if not self.client.phone_usb or not local_view_required(text):
            return False
        self.local_view_only = True
        self.search_validity = self._view_access = None
        self.brand_search = self.brand_question = False
        self.brand_frame = self.table_frame = self.readout_frame = None
        self.client.count(phone_local_view_only=1, phone_local_limit_after_send=int(self.frame is not None))
        return True

    def plan_task(self, text, *, uncertain_order=False):
        """只给共享服务输入确认的人声文字。同步部分仅分类，不读文件、不联网、不分派。"""
        # 引用上一件物品制件时只允许原句交给共享规划器，是否有可用观察仍由该连接的工作会话核实。
        if self.limit_view(text) or reported_speech(text) and not (draft_query(text) or quoted_product_request(text)):
            return
        try:
            if uncertain_order:
                # 上一条转写还没到，或本项已有更晚的开口。不能拿工作台上最近入库的另一项猜目标。
                clarify = getattr(self.work, "clarify_pending", None)
                if callable(clarify) and (plan := clarify(text)) is not None:
                    self.plan = plan
                    return
            self.plan = self.work.plan(text)
        except Exception:
            self.plan_failed = True
            self.client.count(phone_work_plan_failed=1)

    def _brand_allowed(self):
        """复核本次启动的专属授权及原始输入状态。没有新能力的客户端默认不传图。"""
        stopped = getattr(self.devices, "stop_event", None)
        allowed = getattr(self.client, "_brand_allowed", None)
        active = getattr(self.client, "_devices", None)
        return (getattr(self.client, "consent_brand_search", False) is True and callable(allowed)
                and allowed() is True and (active is None or active is self.devices)
                and (self.search_validity is None or self.search_validity())
                and not self.cancelled() and not self.guard.manual and not self.handles_task
                and not (self.image_filtered or self.image_withheld or self.superseded)
                and not getattr(self.devices, "disconnected", False) and not getattr(self.devices, "error", None)
                and not (stopped is not None and stopped.is_set()))

    def _bind_search_route(self, *, brand=False):
        """只记录本轮已同意的查询路径。是否约束声卡取决于稍后答案是否真的来自联网。"""
        factory = getattr(self.client, "search_validity", None)
        self.search_validity = factory(self.devices, brand=brand) if callable(factory) else None
        return self.search_validity is not None

    def confirm_brand(self, text):
        """整句分类和发图分开。单问品牌即使缺图也不准猜，更不准借用上一问的开口图。"""
        if self.limit_view(text) or getattr(self.client, "consent_brand_search", False) is not True or "\ufffd" in text:
            return
        self.brand_question = brand_question(text)
        if not self.brand_question:
            return
        if (type(self.frame) is not bytes or not 4 < len(self.frame) <= bailian_protocol.MAX_IMAGE_BYTES
                or not self.frame.startswith(b"\xff\xd8") or not self.frame.endswith(b"\xff\xd9")):
            self.frame = None
            return
        self.brand_search = (self._brand_at_opening and self.search_validity is not None and self._brand_allowed()
                             and target_position(text) != "unclear"
                             and self._bind_search_route(brand=True))

    def confirm_readout(self, text, frame):
        """只保留已绑定、已送主连接的单一视觉问题原帧。转述、隐私、操作和其他通道均不借用。"""
        if (not self._view_access or not self.visual or self.recall_question != text or not self.committed
                or self.guard.manual or self.guard.submitted or self.handles_task or self.recalling or self.fields
                or self.image_withheld or self.image_filtered or self.brand_frame is not None or self.superseded
                or type(frame) is not bytes or not 4 < len(frame) <= bailian_protocol.MAX_IMAGE_BYTES
                or not frame.startswith(b"\xff\xd8") or not frame.endswith(b"\xff\xd9")
                or not 1 <= len(text) <= 100 or reported_speech(text) or "\ufffd" in text
                or _PRIVATE.search(re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)))
                or re.search(r"指令|姓名|电话|证件|订单号|二维码", text)):
            return
        try:
            from .phone_instruments import wants_readout
            from .phone_panel import panel_question
            if (panel := panel_question(text)) and panel.mode != "gauge":
                return
            if wants_readout(text) and self.guard.bind_validity(self._view_access):
                self.readout_frame = frame
        except (ImportError, ValueError, RuntimeError):
            self.client.count(phone_readout_errors=1)

    def pending_readout(self):
        """只为明确的短读数等主响应结束。超过暂存窗口或字幕不可信时永久回到原声，不再追补。"""
        if self.readout_frame is None:
            return False
        if (self.samples <= 12 * 24000 and not self.guard.submitted and not self.response_cancelled
                and not self.overflow and not self.voice_invalid and not self.caption_invalid
                and (not self.complete or self.transcript_done and self.audible and self.audio and self.spoken)):
            return True
        self.readout_frame = None
        return False

    def classify(self, text):
        """播放期间只放行明确的问句、纠正和招呼。插话识别失败时不触碰其他回答。"""
        self.limit_view(text)
        if self.guard.product_followup:
            if not self.search_validity or not self.guard.bind_validity(self.search_validity):
                return False
            self.fields, self.visual = ("material",), True
            self.last_visual, self.last_view = time.monotonic(), self.view
            return True
        if (self.image_withheld or self.protected) and not self.handles_task and not directed_turn(text):
            self.client.count(phone_background_ignored=1)
            if self.frame is not None:
                self.client.count(phone_background_images_sent=1)
            return False
        if not self.client.phone_usb:
            return True
        if self.plan is not None:
            self.visual = bool(self.plan.view or self.plan.fields)
            self.fields = self.plan.fields
            text = self.plan.view or text
        elif not self.plan_failed:
            self.visual = self.brand_question or bool(text and visual_turn(text))
            self.fields = label_fields(text) if text and not self.local_view_only else ()
            if (not self.fields and self.visual and not self.guard.manual and self.frame is not None
                    and self.search_validity and self.search_validity()):
                from .phone_product_question import product_question
                if pair := product_question(text):
                    self.guard.product_question = pair
                    self.fields, text = ("model",), pair.target
        self.last_view = self.view if self.visual and self.frame is not None else None
        # 预览中的“那”“这”只防止过早省图，最终转写不能据此把普通承接语判成缺图。
        # 对有停顿的复合追问，末句明确需要画面时仍拦截缺图猜测，不据此发起检索。
        needs_view = False
        if self.image_filtered and text and not self.visual and not self.handles_task:
            parts = re.split(r"[，。！？,!?；;]+", text.rstrip("。！？!? "))
            needs_view = len(parts) > 1 and visual_turn(parts[-1])
        self.visual_without_frame = self.frame is None and (self.visual or bool(needs_view))
        if self.image_filtered and self.visual_without_frame:
            self.client.count(phone_images_filter_misses=1)
        self.last_visual = time.monotonic() if self.visual else 0.
        # 印字补答会替换整段语音。和材质、读数等一起提问时，不得用一句品牌覆盖已答出的其他内容。
        if (not self.local_view_only and self.visual and self.frame and not self.fields and not self.handles_task
                and self.client.consent_devices is True and self.client.consent_cloud is True
                and (self.brand_question or brand_question(text))):
            self.brand_frame = self.frame
        if "model" in self.fields or self.brand_frame is not None:
            self.guard.product_kind = product_kind(text)
            self.guard.product_position = target_position(text)
        if not self.brand_search and "model" not in self.fields:
            self.search_validity = None
        if not self.fields:
            if self.plan and self.visual and self.frame and not (self.image_filtered or self.image_withheld):
                from .phone_work import PhoneWork
                if isinstance(self.work, PhoneWork) and self.work.may_read_table(self.plan):
                    self.table_frame = self.frame
            self.frame = None
        return True

    def pending_brand(self):
        """独立授权时等齐同一语音项后判断品牌，避免把先到的颜色或半句当答案。其余保留原流式策略。"""
        if self.brand_frame is None:
            return False
        line = self.without_offer(self.spoken)
        if not (self.voice_invalid or self.overflow or self.caption_invalid or self.response_cancelled):
            if self.brand_search:
                if not self.complete and self.samples <= 12 * 24000:
                    return True
                # 主声正常结束却完全没有可听内容。只有开口时已获准并仍然有效的单问品牌
                # 才沿原图复核。听得到但缺字幕的回答不能当作空白，更不能据此重发图片。
                if self.complete and not self.audible and self._brand_allowed() and self.guard.preparing():
                    return True
                if (self.complete and self.transcript_done and self.audible and self.audio and line
                        and not _answered_brand(line, self.guard.product_kind)):
                    return True
                self.brand_frame = None
                return False
            category = product_kind(line)
            informative = (matches(BRANDS, line) or _BRAND_DETAIL.search(line)
                           or category and category != self.guard.product_kind)
            if not informative:
                if self.complete:
                    if self.transcript_done and self.audible and len(line) <= 64 and _UNCERTAIN.search(line):
                        return True
                elif (self.samples < PREBUFFER_SAMPLES
                      or self.samples < 6 * 24000 and (not line or len(line) <= 64 and _UNCERTAIN.search(line))):
                    return True
        self.brand_frame = None
        return False

    @property
    def streaming_reply(self):
        """只有确认后的手机长答与已绑定响应号的明确长数列可流式保留。核对和工具语音仍须整句。"""
        count_ready = (self.guard.long_count and self.committed and bool(self.item_id and self.response_id)
                       and not self.guard.manual and not self.superseded)
        return (self.client.phone_usb and not self.waiting and not self.fields and not self.handles_task
                and not self.calculation and not self.visual_without_frame and self.brand_frame is None
                and not self.check and (self.guard.topic != "count" or count_ready) and not self.overflow)

    def ordinary_answer(self, bound, numeric):
        """只有已绑定的原生普通问答才可使用通用失声处理。算式、视觉、控制与任务各走原通路。"""
        return (bound and not numeric and not self.visual and not self.recalling
                and not self.guard.manual and self.streaming_reply)

    @property
    def missing_answer(self):
        """只认已终结的普通主答。正在等待、已有补句、主动撤销与另有超限告警的回答不能重报。"""
        return (self.complete and self.guard.cloud_reply and not self.truncated and not self.overflow
                and not self.reply_failed and not self.cancelled() and (self.reply_incomplete or not self.audible))

    def confirm_ordinary(self):
        """转写迟到也按相同的开头判定。仅在确认属于普通问答后处理这份最多十二秒的暂存。"""
        self.guard.cloud_reply = True
        if self.audio:
            pcm = self.audio[0] if len(self.audio) == 1 else np.concatenate(self.audio)
            self.audio.clear()
            self.samples = 0
            pcm = self._ordinary_head(pcm)
            self.audio.append(pcm)
            self.samples = len(pcm)

    def _ordinary_head(self, pcm):
        """保留极弱的起伏波形。仅裁首次发声前超过预缓冲时长的全零或一位量化噪声。"""
        low, high = float(pcm.min()), float(pcm.max())
        if not (self._positive or self._negative):
            silent = max(high, -low) <= _PCM_STEP
            if self._long_silence and silent:
                return None
            if self._long_silence or self.samples + len(pcm) > PREBUFFER_SAMPLES:
                first = len(pcm) if silent else int(np.argmax(np.abs(pcm) > _PCM_STEP))
                if self._long_silence or self.samples + first > PREBUFFER_SAMPLES:
                    self._long_silence = True
                    keep = max(0, _PREROLL - first)
                    self.audio = [np.concatenate(self.audio)[-keep:].copy()] if keep else []
                    self.samples = keep
                    if first > _PREROLL:
                        pcm = pcm[first - _PREROLL:].copy()
        self._positive |= high > _PCM_STEP
        self._negative |= low < -_PCM_STEP
        # 原有视觉、工具及续接上文证据阈值不变。这里仅决定是否保留普通主答的弱声音频。
        self.audible = max(high, -low) > .001 or self._positive and self._negative
        return pcm

    def _stage_stream(self, pcm):
        """按样本总量限制暂存。相邻小包分级合并，单个短包仍可立即播放，满额后不再拼接后续片段。"""
        total = self.guard.submitted + self.samples
        room = min(MAX_UNHEARD_SAMPLES + self.guard.consumed, MAX_REPLY_SECONDS * 24000) - total
        if room <= 0:
            return True
        cut = len(pcm) > room
        if cut:
            # 不让短切片继续引用超限的整块内存。
            pcm = pcm[:room].copy()
        if not self.samples and self.guard.suspended:
            # 插话先于首块交付时，余音还没有 submitted 游标；有实际样本才保护到断点的最长期限。
            self.guard.protect(seconds=MAX_HOLD, visual=self.guard.visual)
        self.samples += len(pcm)
        append_compact(self.audio, pcm)
        return cut

    def stage(self, pcm):
        """手机待转写和待核验的短答共用一个十二秒预算。普通长答只在需要封口时返回真。"""
        self.last_audio = time.monotonic()
        if self.guard.cloud_reply and not self.audible:
            pcm = self._ordinary_head(pcm)
            if pcm is None:
                return False
        elif self.client.phone_usb and not self.audible:
            self.audible = bool(np.abs(pcm).max() > .001)
        if self.streaming_reply:
            return self._stage_stream(pcm)
        short = self.waiting or self.fields or self.handles_task
        limit, packets = (12, 128) if short else (30, 384)
        compact = self.client.phone_usb and short
        if (self.overflow or self.samples + len(pcm) > limit * 24000
                or (not self._short_audio.accept(self.samples, pcm) if compact else len(self.audio) >= packets)):
            self.overflow = True
            self.audio.clear()
            return False
        self.samples += len(pcm)
        if compact:
            append_compact(self.audio, pcm)
        else:
            self.audio.append(pcm)
        return False

    def note_voice_item(self, event):
        """仅接收同一输出项且未结束的声音或字幕。兼容无项号的旧事件，但不能混用。"""
        key = event.get("item_id"), event.get("output_index"), event.get("content_index")
        audio = event["type"] in ("response.audio.delta", "response.audio.done")
        if ((key != (None, None, None) and not bailian_prompt.valid_part(key))
                or (self.voice_item is not None and self.voice_item != key)
                or (self.audio_done if audio else self.transcript_done)):
            self.voice_invalid = True
            return False
        self.voice_item = key
        if audio:
            self.audio_done = event["type"].endswith(".done")
        else:
            self.transcript_done = event["type"].endswith(".done")
        return True

    def finish_voice(self, response):
        """核对完成回执中的语音项。长答只保留句尾，短答必须整句一致才能给算式或查图作证。"""
        short = self.waiting or self.fields or self.calculation or self.needs_caption
        if not (short or self.resume_topic) or not response.get("output"):
            return
        if (self.client.phone_usb and (self.waiting or self.brand_search)
                and not (self.spoken or self.resume_tail or self.audible) and self._empty_audio_item(response)):
            return
        actual = bailian_prompt.final_transcript(response, self.voice_item, self.spoken if short else None,
                                                 limit=512 if short else 8192)
        if not actual or (not short and self.resume_tail and not bailian_prompt.matches(
                self.resume_tail, actual[-64:])):
            self.voice_invalid = True
            return
        if short:
            self.spoken = actual
            self.transcript_done = True
        self.resume_tail = actual[-64:]

    def _empty_audio_item(self, response):
        """只认同一输出项的完整空音轨。另一个 ID、多个片段或缺失字段仍按语音校验失败处理。"""
        if not self.voice_item or not bailian_prompt.valid_part(self.voice_item):
            return False
        match response.get("output"):
            case [{"id": identity, "content": [{"type": "audio", "transcript": ""}]} as item]:
                return (self.voice_item == (identity, 0, 0) and item.get("role", "assistant") == "assistant"
                        and item.get("status", "completed") == "completed")
            case _:
                return False

    def reject_voice(self):
        """撤销的只是主连接生成的音频。保留本输入的转写期限、开口图和独立核验结果。"""
        self.detail_audio = None
        self.response_cancelled = self.complete = self.voice_invalid = True
        self.audio.clear()
        self.samples = 0
        self.overflow = False
        self.spoken = self.pending_text = self.resume_tail = ""
        self.finished.set()

    def note_spoken(self, kind, text):
        """核对语音专属字幕，文字通道不能为另一段音频作证。"""
        if self.waiting or self.resume_topic:
            if kind == "response.audio_transcript.done":
                if self.resume_tail and not bailian_prompt.matches(self.resume_tail, text[-64:]):
                    self.voice_invalid = True
                self.resume_tail = text[-64:]
            elif kind == "response.audio_transcript.delta":
                self.resume_tail = (self.resume_tail + text)[-64:]
        if not (self.waiting or self.fields or self.calculation or self.needs_caption):
            return
        if kind == "response.audio_transcript.done":
            if self.spoken and self.spoken.strip() != text.strip():
                self.voice_invalid = True
            self.spoken = text
        elif kind == "response.audio_transcript.delta":
            self.spoken += text
        if len(self.spoken) > 512:
            if self.needs_caption and not self.handles_task:
                # 长讲解仍可流式播放，只是不适合作为下一项任务的观察短句。
                self.caption_invalid = True
            else:
                self.overflow = True
            self.spoken = ""

    def caption(self):
        """只取来源一致、非静音且已完整结束的语音字幕，不把纯文字或局部增量作为观察结果。"""
        if self.readout_line is not None:
            return self.label_evidence if self.guard.submitted and not self.cancelled() else ""
        if (not self.needs_caption or not self.complete or not self.transcript_done or not self.audible
                or self.overflow or self.caption_invalid or self.voice_invalid or self.response_cancelled):
            return ""
        return observation(self.without_offer(self.spoken))

    def observe(self, *, reset=False):
        """先清旧指代，再为当前物品写入至多一次独立证据或完整观察。任务回执不能替代画面。"""
        if self.work is None or self.cancelled():
            return
        if reset:
            self.observation_pending = True
            text = ""
        elif not self.observation_pending or self.guard.paused or self.guard.suspended:
            return
        else:
            self.observation_pending = False
            text = self.label_evidence or self.caption()
            if not text:
                return
        try:
            self.work.observe(self.guard, text)
        except Exception:
            self.client.count(phone_work_observe_failed=1)

    def cancelled(self):
        """停播、会话关闭和用户停止均禁止后续传输或交付。"""
        return self.guard.is_set() or self.client._stop.is_set()

    def release(self, *, complete=False):
        """合并已排队短块，保留首包流式播放和声卡的单一 FIFO。整句到齐时不再等待预缓冲。"""
        if self.overflow:
            self.guard.set()
            self.client.count(phone_reply_overflow=1)
            self.client.callbacks.on_task_event("reply_audio_failed", {"code": "response_buffer_full"})
        if self.cancelled():
            return
        if not self.waiting and self.pending_text:
            self.client.deliver_text(self.pending_text)
            self.pending_text = ""
        # 先到的静音留在原有总样本预算内。出现有效声音再按原位置整批放出，纯静音不能冒充回答。
        if self.audio and (self.audible or not self.guard.cloud_reply):
            pcm = self.audio[0] if len(self.audio) == 1 else np.concatenate(self.audio)
            self.audio.clear()
            self.samples = 0
            if self.guard.answer_copy is not None:
                self.guard.answer_copy.append(pcm)
            self.devices.enqueue_task_output(pcm, self.guard)
            self.client.callbacks.on_audio_chunk(pcm.tobytes())
            self.client.count(cloud_audio_samples=len(pcm))
        if not self.waiting and (complete or self.guard.submitted >= PREBUFFER_SAMPLES):
            self.devices.release_prebuffer(self.guard)

    def deliver_notice(self, text, pcm, name, *, caption=True):
        """已核实的同音色短句服从同一队列与撤销标记，不另开播放器。"""
        if self.cancelled():
            return
        marker = self.guard.progress_marker() if name == "phone_search_notice" else self.guard
        if not marker or marker.is_set():
            return
        if marker is not self.guard and self.search_validity and not marker.bind_validity(self.search_validity):
            return
        if caption:
            self.client.deliver_text(text)
        if pcm is None:
            self.client.count(**{name + "_missing": 1})
            if name == "phone_calculation":
                self.client.callbacks.on_task_event("reply_audio_failed", {"code": "calculation_voice_missing"})
            elif name in ("phone_label_evidence", "phone_work_reply", "phone_work_report"):
                self.client.callbacks.on_task_event("reply_audio_failed", {"code": "evidence_voice_missing"})
            elif name != "phone_reply_notice":
                self.client.callbacks.on_task_event("visual_unclear", {})
        else:
            self.devices.enqueue_complete_reply(pcm, marker)
            if (marker is self.guard and marker.answer_copy is not None
                    and name in ("phone_label_evidence", "phone_visual_recall")):
                receipt = marker.model_receipt if name == "phone_label_evidence" else marker.repeat_model
                if text is self.readout_line or receipt is not None and receipt.caption == text:
                    marker.answer_copy.append(pcm)
            self.client.callbacks.on_audio_chunk(pcm.tobytes())
            self.client.count(**{name + "_samples": len(pcm)})

    def _discard_primary(self):
        """替代语音已获准出队，才清除原声和字幕的整份暂存。"""
        self.audio.clear()
        self.pending_text = self.spoken = self.resume_tail = ""
        self.overflow = False

    def deliver_pending_notice(self):
        """此前已合成的补查结果也要在实际出队时复核授权。被撤回时原始答复仍能完整交付。"""
        notice, self.notice = self.notice, None
        if self.readout_line is not None and notice[0] is self.readout_line:
            self.label_evidence = observation(self.readout_line)
        if self.guard.product_spec and notice[2] == "phone_label_evidence" and not self.cancelled():
            from .phone_product_question import spec_notice
            spec_notice(self.client.callbacks, self.guard.product_spec)
        if self.brand_narration:
            self.brand_narration = False
            line = notice[0]
            if web_brand_hint(line):
                # 暂存期间撤回可以保留原声。交付后只撤销这段补答，不能从中途换成另一个声音。
                if not self.search_validity or not self._brand_allowed():
                    return
                if not self.guard.bind_validity(self.search_validity):
                    return
            self.client.count(phone_brand_hints=1)
            self.label_evidence = observation(line)
            self.caption_invalid = True
            self._discard_primary()
        # 失声已有专门事件，保留原本可读的字幕，不把提示当作答案或再次报告同一错误。
        self.deliver_notice(*notice, caption=notice[2] != "phone_reply_notice")

    def _offer_parts(self, text):
        """只拆出主回复末尾明确指向同一断点的续问，正文和问句采用同一条校验规则。"""
        question = _RESUME_QUESTIONS.get(self.resume_topic)
        if not question:
            return text, ""
        value = "".join(unicodedata.normalize("NFKC", text).translate(_RESUME_CHARS).split())
        match = question.search(value)
        if not match:
            return text, ""
        if self.resume_topic == "count" and (
                match["start"] or match["end"] or match["direction"] in ("倒", "往回", "往上")):
            if not self.resume_sequence:
                return text, ""
            sequence = self.resume_sequence.rstrip("。").split("、")
            start, end = sequence[0], sequence[-1]
            expected = number_answer(f"从{match['start'] or start}数到{match['end'] or end}")
            if (expected != self.resume_sequence
                    or (match["direction"] in ("倒", "往回") and int(start) <= int(end))
                    or (match["direction"] == "往上" and int(start) >= int(end))):
                return text, ""
        return value[:match.start()], match[0]

    def without_offer(self, text):
        """供算式、型号与物品观察核验的正文不包含已确认的续问。"""
        return self._offer_parts(text)[0]

    def asked_to_resume(self):
        """有声且实际字幕可信才登记这一句续问。回声核对不保存前面的答案。"""
        self.guard.inline_cue = (self._offer_parts(self.resume_tail)[1]
                                 if self.audible and not self.voice_invalid else "")
        return bool(self.guard.inline_cue)

    def _calculation_ready(self):
        """接纳完整的核算结果，可带同一断点的确认问句，绝不能夹带续数或其他断言。"""
        return (self.complete and self.audible and not self.voice_invalid and not self.overflow and self.audio
                and matches_calculation(self.without_offer(self.spoken), self.calculation))

    async def verify_calculation(self, pump):
        """给实时原声先答机会。超时才请求同音色补句，迟到的正确原声仍可抢先交付。"""
        pending = []
        pcm = None
        try:
            if not self.complete:
                try:
                    async with asyncio.timeout(.85):
                        await self.finished.wait()
                except TimeoutError:
                    pass
            if self.cancelled():
                return
            if not self._calculation_ready():
                fallback = asyncio.create_task(self.client.prompt_audio(self.calculation, self.cancelled))
                pending.append(fallback)
                if not self.complete:
                    primary = asyncio.create_task(self.finished.wait())
                    pending.append(primary)
                    await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                if not self._calculation_ready():
                    pcm = await fallback
                    if pcm is None and not self.complete:
                        try:
                            async with asyncio.timeout(.5):
                                await self.finished.wait()
                        except TimeoutError:
                            pass
            if self.cancelled():
                return
            if self._calculation_ready():
                self.pending_text = self.spoken
                self.client.count(phone_calculation_verified=1)
            else:
                self.notice = (self.calculation, pcm, "phone_calculation")
                self.pending_text = self.spoken = self.resume_tail = ""
                self.audio.clear()
                self.overflow = False
                self.client.count(phone_calculation_fallback=1)
            self.checked = True
            pump()
        finally:
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)

    def _accept_evidence_voice(self, answer):
        """联网证据要求整句一致，包括相似款或系列的限定。普通标签可按已有逐字段规则核对。"""
        if (not self.complete or self.overflow or self.voice_invalid or not self.audible
                or not self.audio or not self.spoken):
            return False
        exact = bailian_prompt.matches(answer.text, self.spoken)
        verified = (not answer.search and matches_labels(self.spoken, self.fields, answer.labels)
                    and (answer.text == CUE or not matches_labels(self.spoken, self.fields, {})))
        if not exact and not verified:
            return False
        self.client.count(phone_label_verified=1)
        self.pending_text = answer.text if exact else self.spoken
        return True

    async def _catalog_reply(self, line):
        """在型号和原厂部件核对通过之后，绑定本轮签发对象与原查询许可。任务接单提示不能使用此通道。"""
        self._catalog = (line, self.search_validity, self.guard.product_spec, self.guard.product_question,
                         self.guard.product_followup)
        return await self._narrate(line, "phone_label_evidence")

    async def _narrate(self, text, name, answer=None, *, cancelled=None):
        """插话期间只存已核实的短句。用户拒绝时无需支付一次未请求的播报，也不会重新查图。"""
        cancelled = cancelled or self.cancelled
        gate = bailian_prompt.NarrationGuard(cancelled, self.guard)
        if self._catalog and self._catalog[0] is text:
            gate.catalog_owner = self
            self._catalog_gate = gate
        if self.readout_line is not None and text is self.readout_line:
            gate.readout_owner = self
            self._readout_gate = gate
        try:
            pcm = None if gate() else await self.client.prompt_audio(text, gate)
        except Exception:
            # 播报通道异常不能被外层当成查图失败，取消任务仍直接向外传播。
            self.client.count(cloud_prompt_errors=1)
            pcm = None
        finally:
            if self._catalog_gate is gate:
                self._catalog_gate = gate.catalog_owner = None
            if self._readout_gate is gate:
                self._readout_gate = gate.readout_owner = None
        if cancelled():
            return None
        if gate.deferred:
            self.pending_narration = text, name
            return None
        if pcm is None and answer is not None and self._accept_evidence_voice(answer):
            return None
        if pcm is None and name == "phone_label_evidence":
            self.client.count(phone_evidence_failed=1)
        return text, pcm, name

    async def _may_start(self):
        """插话期间等待恢复或撤销，避免在候选尚未决定时发起外部查询或新工具步骤。"""
        while not self.cancelled() and (self.guard.suspended or self.guard.paused):
            self.foreground = asyncio.Event()
            await self.foreground.wait()
            self.foreground = None
        return not self.cancelled()

    async def _work_reply(self, evidence=""):
        """仅向已授权的本机任务服务交付计划和独立观察资料，再用签发的公开回执生成同音色回复。"""
        if self.plan_failed:
            return await self._narrate(failure().cloud, "phone_work_reply")
        if self.needs_caption:
            if not self.complete:
                try:
                    async with asyncio.timeout(12):
                        await self.finished.wait()
                except TimeoutError:
                    # 截止时若正在插话，继续收取同一响应，等前台决定后再核对已经到达的字幕。
                    if not await self._may_start():
                        return None
                    if not self.complete:
                        self.client.count(phone_work_caption_timeout=1)
            evidence = self.caption()
            if self.table_frame is not None and await self._may_start():
                try:
                    if rows := await self.work.read_table(self.plan, self.guard, self.table_frame):
                        evidence = rows
                        self.client.count(phone_table_verified=1)
                finally:
                    self.table_frame = None
            if not evidence:
                self.client.count(phone_work_no_caption=1)
                return await self._narrate(CUE, "phone_label_cue")
        if not await self._may_start():
            return None
        # 组合任务随后会用回执替换原声。只在投递前记录已认可的同图资料，后续插话能直接引用。
        self.observe()
        self.client.count(phone_work_dispatched=1)
        # 一次性计划在 run 开始时即被消费。准备接单和已经接单这两个窗口都只能撤回提示，
        # 不能把它保存成能再次执行的断点。此前等图、核对或等用户决定的阶段仍可以恢复。
        # 系统即时读数和澄清也只属于这一问。用户接着补地点或改问另一项状态时不再询问是否重读。
        if getattr(self.plan, "background", False) is True or getattr(self.plan, "kind", "") in {"system", "clarify"}:
            self.guard.receipt_only = True
        try:
            receipt = await self.work.run(self.plan, self.guard, evidence=evidence)
        except asyncio.CancelledError:
            # 新问题已撤回这句提示，调度器的线程仍依原标记在提交前检查，已受理的工作不受影响。
            if self.guard.receipt_only and self.guard.is_set():
                return None
            raise
        if self.cancelled():
            return None
        if not valid_cloud_line(receipt.cloud):
            self.client.count(phone_work_invalid_receipt=1)
            return await self._narrate(failure().cloud, "phone_work_reply")
        if getattr(receipt, "status", "") == "queued":
            # 只撤回接单的提示，已交给调度器的任务与最终结果独立于当前语音。
            self.guard.receipt_only = True
            if self.guard.suspended:
                self.guard.set()
                return None
        return await self._narrate(receipt.cloud, "phone_work_reply")

    def _same_view_hint(self, answer):
        """未命中时只取同一张图的受限观察。更细的厂商或类别优先，冲突时不能猜品牌或型号。"""
        if (self.fields != ("model",) or answer.text not in _NO_MODEL or answer.search == "conflict"
                or getattr(answer.labels, "status", None) in ("conflict", "sensitive", "invalid")):
            return ""
        return product_fallback(answer.labels, self._product_caption(), kind=self.guard.product_kind,
                                ambiguous=answer.search == "ambiguous", search=answer.search)

    def _product_caption(self):
        """只读本题完整且有原声的视觉回答。手动测试和指定局部不能借用全景主声。"""
        if (self.guard.manual or self.guard.product_position or not self.complete or not self.transcript_done
                or not self.audible or not self.audio or self.overflow or self.voice_invalid or self.response_cancelled):
            return ""
        return self.without_offer(self.spoken)

    async def _product_terms(self):
        """优先复用正在生成的同帧回答。只把受限产品词提供给已获授权的图集，不请求新模型。"""
        access = self.search_validity

        def current():
            """字幕完成期间可能撤权、断线或切换检索方式，不允许事后借用另一项同意。"""
            return (access is not None and self.search_validity is access and access()
                    and not self.cancelled() and not self.guard.manual and not self.guard.product_position
                    and not self.guard.paused and not self.guard.suspended and not self.image_filtered
                    and not self.image_withheld and not self.superseded)

        if not current():
            return None
        if not self.complete:
            try:
                await asyncio.wait_for(self.finished.wait(), timeout=1.5)
            except TimeoutError:
                return None
        if not current():
            return None
        return product_terms(self._product_caption(), kind=self.guard.product_kind)

    def _verified_model(self, answer):
        """只给同轮型号字段或独立检索的单一相似款标注来源。普通字幕、系列、候选和品牌线索均不算。"""
        if ("model" not in self.fields or answer.search == "conflict" or not self.label_evidence
                or self.label_evidence != answer.text):
            return False
        if answer.labels.get("model"):
            return label_answer(self.fields, answer.labels) == answer.text
        return answer.search in ("model", "photo") and answer.text.startswith("搜到的相似款是")

    async def debug_model(self, frame, access):
        """调试按钮的帧不进入主话轮，不等待自动回复或生成进度提示。型号和检索授权仍走同一核验流程。"""
        self.frame, self.fields = frame, ("model",)
        self.waiting, self.complete = False, True
        self.search_validity = access
        return await self._verify(None)

    async def _verify_readout(self):
        """一次同帧复核。失败或等值保留原声，确认有冲突后只允许交付核验句，即使补声失败。"""
        caption = self.without_offer(self.spoken)
        self.pending_text = self.spoken
        try:
            from .phone_instruments import readout_hint
            if (not self.guard.preparing() or not caption.strip() or len(caption) > 512
                    or _sensitive(unicodedata.normalize("NFKC", caption))
                    or re.search(r"[\x00-\x1f\ufffd]|姓名|电话|证件|二维码|订单号|付款码", caption)):
                return None
            self.client.count(phone_readout_checks=1)
            answer = await asyncio.wait_for(
                asyncio.to_thread(readout_hint, self.readout_frame, self.recall_question, caption), 1.5)
            if self.cancelled() or not self.guard.preparing() or not (line := _readout_line(answer, self.recall_question)):
                return None
            self.client.count(phone_instrument_readings=1)
            if _same_readout(line, caption):
                return None
        except Exception:
            self.client.count(phone_readout_errors=1)
            return None
        finally:
            self.readout_frame = None
        self.readout_line = line
        return await self._narrate(line, "phone_label_evidence")

    async def _verify_brand(self):
        """可辨认的同帧商标优先。明确授权时才尝试单次补查，失败保留原声的有效线索。"""
        frame, self.brand_frame = self.brand_frame, None
        if not self.audible:
            # 只在实际开始复核时绑定一次。挂起期间接收多包音频不能给声卡回调反复添加同一授权判断。
            if (not self.brand_search or not self._brand_allowed() or not self.guard.preparing()
                    or not self.search_validity or not self.guard.bind_validity(self.search_validity)):
                return None
            # 完整语音字幕已答出唯一厂商，只用原音色补读受限名称，不把字幕交给搜图服务。
            if self.transcript_done and (answer := spoken_brand_hint(self.spoken, kind=self.guard.product_kind)):
                return await self._brand_voice(answer)
        try:
            if self.guard.product_position:
                frame = await target_frame(frame, self.guard.product_position, self.client.count,
                                           self.cancelled, reader=read_labels)
            if not frame or self.cancelled():
                return None
            self.client.count(phone_brand_checks=1)
            reading, line = await asyncio.to_thread(_brand_detail, frame, self.guard.product_kind)
        except Exception:
            self.client.count(phone_brand_errors=1)
            return None
        if self.brand_search and not matches(BRANDS, line):
            primary = self.without_offer(self.spoken)
            found = ""
            if (isinstance(reading, LabelReading) and reading.status in {"unclear", "matched", "printed"}
                    and not (reading.brand or getattr(reading.product, "brand", "") or reading.get("model"))
                    and await self._may_start() and self._brand_allowed() and self.guard.preparing()):
                from .phone_brand import lookup_brand
                from .phone_partial import brand_view
                try:
                    # 只用本轮已完整交付的同图字幕。局部选区不借用全景，不增加一次模型请求。
                    view = brand_view(self._product_caption(), prior=primary if self.audible else line)
                    found = await lookup_brand(
                        frame, reading, enabled=self.client.consent_brand_search, count=self.client.count,
                        cancelled=self._brand_cancelled, web=self.client.consent_web_search,
                        reverse=self.client.consent_reverse_search,
                        settings=self.client.search_settings if self.client.consent_image_search else None,
                        kind=self.guard.product_kind, visual_hint=self._product_terms, view=view)
                except Exception:
                    self.client.count(phone_brand_search_errors=1)
            if web_brand_hint(found) and self._brand_allowed():
                line = found
            elif self.audible and (matches(BRANDS, primary) or product_kind(primary) or _BRAND_DETAIL.search(primary)
                                   or not _UNCERTAIN.search(primary)):
                return None
        if not valid_brand_hint(line) or self.cancelled():
            if not self.audible and self.brand_search and self._brand_allowed() and self.guard.preparing():
                # 与有线索时的同音色短句互斥。不得为同一条失败的短句再发一次合成。
                return await self._narrate(CUE, "phone_label_cue", cancelled=self._brand_cancelled)
            return None
        return await self._brand_voice(line)

    def _brand_cancelled(self):
        """撤权或换连接同样终止后续请求。已经发出的查询可在短暂插话时完成，但不抢播。"""
        return not self._brand_allowed()

    async def _brand_voice(self, line):
        """保留原始音频直到同音色替代确实可用，挂起后仅续读已核对短句。"""
        cancelled = self._brand_cancelled if web_brand_hint(line) else self.cancelled
        result = await self._narrate(line, "phone_label_evidence", cancelled=cancelled)
        self.brand_narration = (self.pending_narration is not None
                                or bool(result and (result[1] is not None or not self.audible)))
        if not self.brand_narration:
            return None
        return result

    async def _material_reply(self):
        """同物追问只在本机选择公开资料。无结果时仅保留同帧通过材质外观校验的完整原声。"""
        from .phone_specs import matches_part
        if not self.products or not await self._may_start():
            return None
        frame, self.frame = self.frame, None
        line = await self.products.resolve(self.guard, frame, self.work, authorized=self.work_allowed)
        if self.cancelled():
            return None
        if valid_cloud_line(line) and (self.guard.product_spec or self.guard.receipt_only):
            if self.guard.product_spec is not None:
                self.client.count(phone_spec_verified=1)
            if not self.guard.receipt_only:
                return await self._catalog_reply(line)
            return await self._narrate(line, "phone_label_evidence")
        if frame and not (self.image_filtered or self.image_withheld):
            if not self.complete:
                try:
                    async with asyncio.timeout(3):
                        await self.finished.wait()
                except TimeoutError:
                    pass
            self._collect_detail()
            if (self.detail_audio and not self.cancelled()
                    and matches_part(self.guard.product_followup.part, self.detail_audio[0])):
                self.pending_text = self.detail_audio[0]
                self.detail_audio = None
                return None
            self.detail_audio = None
        if valid_cloud_line(line) and not self.cancelled():
            return await self._catalog_reply(line)
        return await self._narrate(CUE, "phone_label_cue")

    async def _verify(self, pump):
        """最终转写到达即并行核对开口图。证据充分时优先保留与之逐字相符的云端原声。"""
        if self.guard.repeat_model is not None:
            return await self._narrate(self.guard.repeat_model.caption, "phone_visual_recall")
        if self.recall_missing:
            return await self._narrate(NO_RECALL, "phone_visual_recall_miss")
        if self.guard.product_followup:
            return await self._material_reply()
        if self.visual_without_frame:
            self.client.count(phone_visual_no_frame=1)
            return await self._narrate(NO_FRAME_CUE, "phone_no_frame_cue")
        if self.readout_frame is not None:
            return await self._verify_readout()
        if self.brand_frame is not None:
            return await self._verify_brand()
        if self.handles_task and not self.fields:
            return await self._work_reply()
        signal = asyncio.Event()
        access = self.search_validity

        def search_cancelled():
            """原图筛查和等待提示都可能让出执行权，恢复时不能借用新一轮的授权。"""
            return self.cancelled() or bool(access and not access())

        async def progress():
            """检索耗时才安排一次提示，排到本轮时如果已有结果就省略。"""
            if pump is None:
                return
            await signal.wait()
            if search_cancelled() or self.guard.paused or self.guard.suspended:
                return
            gate = bailian_prompt.NarrationGuard(search_cancelled, self.guard)
            pcm = await self.client.prompt_audio(SEARCH_CUE, gate)
            if pcm is not None and not search_cancelled() and not self.guard.paused and not self.guard.suspended:
                self.notice = (SEARCH_CUE, pcm, "phone_search_notice")
                pump()

        prompt = asyncio.create_task(progress())
        try:
            frame, self.frame = self.frame, None
            if self.guard.product_position and frame:
                # 核验必须先看本次完整开口图。指定区域不可用时不能偷换成中央物品。
                frame = await target_frame(frame, self.guard.product_position, self.client.count, self.cancelled)
                if self.cancelled():
                    return None
                if frame is None:
                    unclear = self.guard.product_position == "unclear"
                    # 仅景深或序号无法裁切时，保留本次已送主声的只读附答。筛查失败、缺图或
                    # 另一轮的内容不得复用，不重新取图，也不向图搜服务发送任何东西。
                    if (unclear and self.guard.product_question and access and not self.handles_task
                            and not (self.guard.manual or self.image_filtered or self.image_withheld)):
                        if not self.guard.bind_validity(access):
                            return None
                        self._detail_until = time.monotonic() + _DETAIL_WINDOW
                        if not self.complete and not self.guard.paused and not self.guard.suspended:
                            try:
                                async with asyncio.timeout(3):
                                    await self.finished.wait()
                            except TimeoutError:
                                pass
                        if self.cancelled():
                            return None
                    cue = TARGET_CUE if unclear else CUE
                    return await self._narrate(cue, "phone_label_cue")
            if (access or self.handles_task) and not await self._may_start():
                return None
            online = bool(access and access())
            if online and (self.client.consent_web_search or self.client.consent_reverse_search):
                from .phone_web import identify_local
                answer = await identify_local(self.fields, frame, True, self.client.count, search_cancelled,
                                              signal.set, kind_hint=self.guard.product_kind,
                                              reverse=self.client.consent_reverse_search, visual_hint=self._product_terms)
            else:
                search = self.client.search_settings if online and self.client.consent_image_search else None
                answer = await identify(self.fields, frame, search, self.client.count,
                                        search_cancelled if online else self.cancelled, signal.set, reader=read_labels)
            # 印字未触网时仍可照常回答。联网线索包括匹配的主声和调试播报，必须一直保护到尾音。
            if online and (answer.search or getattr(answer.labels, "category_hint_source", "") in {
                    "reverse", "siglip+search"}):
                if not self.guard.bind_validity(access):
                    return None
            if self.cancelled():
                return None
            if online and self.products and self.fields == ("model",) and not self.handles_task:
                from .phone_playback_history import stage_model
                stage_model(self.guard, answer)
                if self.client.consent_web_search or self.client.consent_reverse_search:
                    task = self.work if self.work_allowed and self.work_allowed() else None
                    await self.products.stage(self.guard, answer, frame, task)
                    if search_cancelled():
                        return None
            if (online and self.guard.product_question and not self.handles_task
                    and (self.client.consent_web_search or self.client.consent_reverse_search)
                    and not self.guard.manual and not self.guard.paused and not self.guard.suspended):
                from .phone_product_question import manufacturer, spec_line
                spec = await manufacturer(answer, self.guard.product_question,
                                          lambda: search_cancelled() or self.guard.paused or self.guard.suspended)
                if search_cancelled():
                    return None
                if spec and (line := spec_line(answer.text, self.guard.product_question, spec)):
                    self.label_evidence = observation(answer.text)
                    self.guard.product_spec = spec
                    self.client.count(phone_spec_verified=1)
                    # 按原音色一次读完合并的短答。原查询中只有独立型号可用作之后的物品指代。
                    return await self._catalog_reply(line)
            # 已有确切候选时并行准备型号语音与同图附答，避免串行等完两段。拒绝复核的图不得借此附答。
            if (self.guard.product_question and not self.handles_task and not self.guard.manual
                    and getattr(answer.labels, "status", None) not in {"sensitive", "invalid"}):
                self._detail_until = time.monotonic() + _DETAIL_WINDOW
            # 只剩通用提示时，给同图原声一个短窗口提供品牌和品类。
            generic = self.fields == ("model",) and answer.text in _NO_MODEL
            if (not self.complete and (generic or not answer.search and not self.handles_task)
                    and not self.guard.paused and not self.guard.suspended):
                try:
                    async with asyncio.timeout(3):
                        await self.finished.wait()
                except TimeoutError:
                    pass
            if self.cancelled():
                return None
            if hint := self._same_view_hint(answer):
                prompt.cancel()
                self.client.count(phone_label_visual_hint=1)
                # 保留完整的“还不能确认”限定，绝不能把原声中的型号猜测交给任务或下一问。
                self.label_evidence = observation(hint)
                if self.handles_task and self.label_evidence:
                    return await self._work_reply(self.label_evidence)
                if not self.handles_task and bailian_prompt.matches(hint, self.spoken):
                    self.pending_text = hint
                    return None
                return await self._narrate(hint, "phone_label_evidence")
            if (self.work is not None or self.products) and valid_evidence(answer.text) and answer.text not in bailian_prompt.FIXED:
                self.label_evidence = observation(answer.text)
                if self.handles_task:
                    # 组合任务的续播主题仍为“回答”。型号核验来源单独交给下一问使用。
                    self.guard.verified_view = self._verified_model(answer)
            if self.handles_task:
                prompt.cancel()
                if not self.label_evidence:
                    cue = answer.text if answer.text in bailian_prompt.FIXED else CUE
                    return await self._narrate(cue, "phone_label_cue")
                return await self._work_reply(answer.text)
            # 网络核对与实时语音并行。搜索结果是额外线索，不能用原声中的猜测代读。
            if self._accept_evidence_voice(answer):
                return None
            name = "phone_label_cue" if answer.text == CUE else "phone_label_evidence"
            result = await self._narrate(answer.text, name, answer)
            if result or self.pending_narration:
                self.client.count(phone_label_blocked=1)
            return result
        finally:
            prompt.cancel()
            await asyncio.gather(prompt, return_exceptions=True)

    @property
    def accepting_detail(self):
        """等续查决定时仍可接收同一响应号的在途整句。受原有断点寿命与十二秒上限约束，不延长恢复后的等待。"""
        return bool(self.pending_narration and self._detail_until and not self.complete and not self.cancelled())

    async def _finish_detail(self):
        """给尚未到齐的原声留出剩余时间。窗口结束直接交付型号，已到齐的有效原声仍可使用。"""
        remaining = self._detail_until - time.monotonic()
        if not self.complete and not self.overflow and not self.voice_invalid and not self.cancelled():
            if remaining > 0:
                try:
                    async with asyncio.timeout(remaining):
                        await self.finished.wait()
                except TimeoutError:
                    pass
            if not self.complete and not self.cancelled():
                self.client.count(phone_product_detail_timeouts=1)
        self._collect_detail()

    def _collect_detail(self):
        """只复用同轮已核对的整段原声，不能剪词，更不能把任意视觉文字送去二次合成。"""
        from .phone_product_question import detail_answer
        question = self.guard.product_question
        if (question is None or self.handles_task or self.guard.manual or not self.complete
                or not self.transcript_done or not self.audible or not self.audio
                or self.overflow or self.caption_invalid or self.voice_invalid or self.response_cancelled
                or self.samples > 15 * 24000 or self.cancelled()):
            return
        if line := detail_answer(question, self.spoken, intact=True):
            self.detail_audio = line, np.concatenate(self.audio)

    def _join_detail(self, replacement):
        """按同一断点交付型号短答及已收到的属性原声，末尾只附带一次续问。"""
        if self.detail_audio is None or not replacement:
            return replacement
        extra, clip = self.detail_audio
        self.detail_audio = None
        line, pcm, name = replacement
        if (not valid_evidence(line) or name not in {"phone_label_evidence", "phone_label_cue"}
                or self.voice_invalid or self.response_cancelled or self.cancelled()):
            return replacement
        self.client.count(phone_product_details=1)
        if (name == "phone_label_evidence" and self.guard.model_receipt
                and self.guard.model_receipt.caption == line):
            # 只为当前复合答复核实完整展示内容。历史仅记录独立型号，不收录属性声音。
            self.guard.product_detail = extra
        if pcm is None:
            # 已拿到真实的附问原声时，补读失效也不丢失这段有用的回答。
            self.client.count(phone_product_detail_only=1)
            self.client.callbacks.on_task_event("reply_audio_failed", {"code": "evidence_voice_missing"})
            return line + extra, clip, name
        gap = np.zeros(2880, dtype=np.float32)
        if line in _NO_MODEL or line == TARGET_CUE:
            return extra + line, np.concatenate((clip, gap, pcm)), name
        return line + extra, np.concatenate((pcm, gap, clip)), name

    async def verify(self, pump):
        """替换不可信的原声和字幕。换物不取消已确认的旧问，停播与断开仍能撤销。"""
        try:
            if self.pending_narration and self.brand_narration:
                line, _ = self.pending_narration
                self.pending_narration = None
                replacement = await self._brand_voice(line)
            elif self.pending_narration:
                replacement = await self._narrate(*self.pending_narration)
            else:
                replacement = await self._verify(pump)
        except Exception:
            if self.handles_task:
                # 回执丢失也不能重试有副作用的任务，更不能直接转述自动回答或私有错误。
                self.client.count(phone_work_errors=1)
                replacement = await self._narrate(failure().cloud, "phone_work_reply")
            else:
                self.client.count(phone_label_errors=1)
                self.client.callbacks.on_task_event("reply_audio_failed", {"code": "label_check_failed"})
                replacement = (CUE, None, "phone_label_cue")
        else:
            if replacement and self._detail_until:
                # 上游可能在补句合成时、等待续查决定时才送齐。附答校验异常不能抹掉已有的型号音频。
                try:
                    await self._finish_detail()
                except Exception:
                    self.client.count(phone_product_detail_errors=1)
        if self.cancelled():
            if self.guard.receipt_only and self.guard.suspended and not self.client._stop.is_set():
                # 接单确认比插话迟到时，当前协程退出后移除刚才为它保留的临时断点。
                asyncio.get_running_loop().call_soon(pump)
            return
        self.checked = True
        self.notice = self._join_detail(replacement)
        if replacement:
            self.pending_narration = None
        if self.handles_task or ((replacement or self.pending_narration) and not self.brand_narration
                                 and not (self.pending_narration and self._detail_until)):
            self._discard_primary()
        pump()
