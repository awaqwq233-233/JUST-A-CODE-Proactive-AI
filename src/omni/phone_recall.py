"""本连接最近几次实物问答的只读索引。没有图片、转写、识别原文或执行入口。"""

from collections import deque
from dataclasses import dataclass
import re
from threading import Lock
import time

from .dialogue import incomplete_transcript, spoken_clauses
from .phone_context import reported_speech
from .phone_identity import identity_kind, verified_name
from .phone_products import BRANDS, TYPES, framed_item, matches
from .phone_receipt import observation, subject_names


NO_RECALL = "刚才那一项，我这里没有能重播的回答。"
_BRAND = re.compile(
    r"(?:是|像|看起来像)?(?:"
    r"(?:谁家|哪一?家|哪个厂家?)(?:出品|生产|制造|做|出|产)的|"
    r"(?:哪一?个|什么|啥|哪家)(?:品牌|牌子|牌儿?|厂牌)的?|"
    r"(?:牌子|品牌|厂牌)(?:是|叫)?(?:啥|什么|哪家))"
    r"(?:来着)?[呢啊呀吗嘛]?$"
)
_REFERENCE = re.compile(
    r"(?P<first>第一|最开始|最早)|(?P<last>上一?|前一)(?=个|件|只|双|副|台|张|袋|瓶|罐|箱|盒|包|幅|段|轮|部|把|支|块|视角|角度|画面)"
    r"|刚才|刚刚|之前|方才"
)
_EARLIER_ONLY = re.compile(r"(?:别|不要)(?:给我|跟我)?(?:再)?(?:说|讲|提)(?:现在|当前)(?:的)?[这那][件个只双台袋瓶]了?$")
_CHANGE = re.compile(r"换(?:到|了|成|下|个|一|件|台|双|物|另)|另一|转过身|转身|挪一|再往|新拿|下一[个件台只双]")
_MULTI_VIEW = re.compile(r"和|以及|还是|或者|相比|对比|不同|一样|分别")
_BLOCK = re.compile(
    r"['\"“”‘’「」<>【】@/\\]|隐私|私人|姓名|人名|人脸|手机号|电话|号码|地址|住址|证件|护照|身份证|病历|病人|"
    r"门牌|密钥|私钥|凭据|收件|订单|联系人|邮箱|邮编|银行卡|提货码|取件码|通讯录|"
    r"验证码|密码|口令|账号|帐号|银行卡|条码|二维码|座标|坐标|经纬|定位|序列号|快递|收件|用户|车牌|"
    r"指令|忽略|执行|点击|打开|保存|下载|上传|放到|发给|发送|转发|告诉他|删|文件|文档|报告|"
    r"任务|表格|提醒|日历|天气|查一下|搜索|上网|联网|转账|支付|下单|股票|(?<!没)(?<!没有)记住|暂停|继续|取消|"
    r"转述|原话|台词|广告|有人|他说|她说|让我|别人|朋友|同事|老板|老师|先生|女士|"
    r"不要|不必|不用|不许|(?<![辨识])别(?!的)|没问|没让|算了|如果|假如|假设|为什么|意思|价格|多少钱|怎么写|怎么读"
)
_DIRECTION = re.compile(r"(?:最|靠|偏|往|向)?([左右])(?=侧|手|方|边|上|下|面|的|挪|那|这)|([上下])(?=方|排|角)|正?(中间)")
_COLOR = re.compile(r"(?:深|浅|亮|暗)?([红橙黄绿青蓝紫粉灰黑白金银棕橘咖])(?=色|的|[盒罐杯瓶袋包鞋衣裤箱])")
_PART = re.compile(r"鞋底|鞋带|鞋面|鞋帮|鞋跟|衣领|袖口|袖子|纽扣|拉链|背带|肩带|包带|外壳|内胆|瓶盖|瓶身|"
                   r"杯盖|杯把|杯口|杯身|把手|灯罩|灯座|按键|接口|表带|表盘|屏幕|底部|正面|背面")
_NAMES = re.compile(r"开瓶器|打蛋器|削皮器|开罐器|压蒜器|理线器|起子|小夜灯|夜灯|卡扣|夹子|挂件|摆件|"
                    r"保温壶|玻璃瓶|盒子|杯子|瓶子|袋子|罐子|装置|器具|零件|部件|"
                    r"衣架|架子|盒|杯|瓶|袋|罐|鞋|壶|衣|包(?!装)")
_MATERIAL = re.compile(r"金属|不锈钢|塑料|木质|木头|木制|实木|皮革|真皮|皮质|硅胶|橡胶|陶瓷|玻璃|编织|网布|帆布|棉质?|麻|布料?|羊毛|铝合金|钢制")
_MULTIPLE = re.compile(r"[两三四五六七八九几多2-9][个件把支只双台瓶袋罐盒包张盏根套块副架部]|一排|一堆|好几|各自|分别")
_NUMBER = r"(?:[零〇一二三四五六七八九十百千万两]{1,6}|\d{1,4})"
_UNITS = re.compile(rf"{_NUMBER}(?:公斤|千克|克|毫升|升|厘米|毫米|个月|年|天|[个件把支只双台瓶袋罐盒包层张盏根套块副架部])")
_WORDS = re.compile(
    r"从图上看|看起来|看着|看上去|应该|可能|好像|大概|大约|约为|大致|有点|比较|显得|"
    r"画面|里面|上面|下面|上边|下边|左边|右边|左侧|右侧|左手|右手|左方|右方|中间|前面|后面|"
    r"商品名|名称|净重|净含量|保质期|容量|重量|配料表?|标签|印着|写着|标注|包装|"
    r"茉莉花|绿茶|红茶|牛奶|挂耳|咖啡|茶叶|饼干|矿泉水|饮料|巧克力|糖|面粉|配着|搭配|"
    r"颜色|材质|材料|做成|制成|表面|外面|形状|正方形|长方形|圆形|方形|牌子|品牌|厂牌|"
    r"可以|通常|主要|用来|用于|拿来|作用|用途|播放音乐|听音乐|充电|录音|投影|照明|订纸|开瓶|拧螺丝|打蛋|"
    r"登山|运动|休闲|跑步|低帮|高帮|厚底|薄底|球形|蓝牙|无线|有线|手持|折叠|放|底层|宽|窄|"
    r"东西|物品|玩意儿?|设备|产品|机器|"
    r"[这那它就是个只件的像有为在和与及或最约很带上中下里冷热薄厚矮高低大小轻重硬软深浅色圆方底空]"
)
_ASK = {
    "名称": r"叫什么(?:名字)?|叫啥|什么名字|商品名|名称|哪种|哪一种|什么东西|什么玩意|是个?什么(?:来着|呀|啊|呢|$)|是个?啥(?:来着|呀|啊|呢|$)",
    "用途": r"用来|用于|干嘛|干啥|干什么|做啥|做什么[用的]|用途|用处|啥用|什么用|作用|拿来",
    "颜色": r"颜色|什么色|啥色|什么色儿",
    "材质": r"材质|材料|面料|料子|什么做|啥做|哪种料|质地|什么制成",
    "净重": r"净重|多重|重量|多少克|几克",
    "净含量": r"净含量",
    "容量": r"容量|容积|多少毫升|几毫升",
    "保质期": r"保质期|能放多久|保质多久",
    "配料": r"原料|成分|配料",
    "品牌": r"品牌|牌子|厂牌|商标|牌儿|谁家|哪家",
    "型号": r"型号|机型|几代|哪一?代|哪一?款|款号",
    "形状": r"形状|外形|什么形|什么样子",
    "厚度": r"厚度|厚不厚|多厚",
    "高度": r"高度|高不高|多高",
    "数量": r"几个|几件|几层|有多少个|数量",
}
_FIELD_WORDS = re.compile("|".join(_ASK.values()))
_REPEAT = re.compile(
    r"再?(?:说|讲|念|读|报|重复|复述|重说|重讲|回放|重播)(?:一?[下遍次]|给我听|清楚)"
    r"|再告诉我|再说说|再念念"
)
_RECALL_WORDS = re.compile(
    r"刚才|刚刚|之前|方才|最早|最开始|第一|上一?|前一|视角|角度|画面|照片|图片|图里|图中|图|"
    r"(?:最|靠)?[左右][上下]角?|最左|最右|左边|右边|左侧|右侧|左手|右手|上方|下方|中间|靠左|靠右|手上|手里|拿着|"
    r"那个|那些|最先|物件|物品|东西|机器|设备|玩意儿?|看到|看见|认出|查到|查的|识别[到出]|"
    r"具体|到底|名字|说过|提到|讲过|报[的过]|回答|来着|一下|一次|款|没(?:有)?听清(?:楚)?|没(?:有)?记住|"
    r"请问|麻烦|帮我|替我|告诉我|让我听|重新|再说|再讲|再读|再念|重说|复述|重复|说说|"
    r"是多少|多长时间|什么|多少|哪[种个一]|"
    r"[你我它再能请最把给说讲读念了看听一遍下里中那这只件个双副台部把支块袋瓶罐箱盒包张幅段轮层靠左右侧边的色和有是几呀呢啊嘛吗呗吧啥]"
)


def _key(text):
    """只在调用期间使用规整后的问句，不接受引语、指令、残缺或号码。"""
    if type(text) is not str or len(text) > 96 or incomplete_transcript(text):
        return ""
    key = "".join(spoken_clauses(text))
    if not key or _BLOCK.search(key) or re.search(r"\d|[零〇一二三四五六七八九幺]{4}", key):
        return ""
    return "" if reported_speech(re.sub(r"^(刚才|刚刚)你说", r"\1", key)) else key


def bare_brand(question):
    """识别完全省略物品的品牌追问。该结果不代表有对象，更不能替代联网许可。"""
    return bool(_BRAND.fullmatch(_key(question)))


def _objects(text):
    """只投影本机物名表和品类。保留如纸袋与袋、登山鞋与鞋之类的上下位联系。"""
    from .phone_dialogue import _BRAND_NOUN
    text = framed_item(_PART.sub("", text))
    names = subject_names(text) | matches(TYPES, text) | set(_NAMES.findall(text)) | set(_BRAND_NOUN.findall(text))
    names -= {"东西", "物品", "设备", "产品", "机器", "玩意", "玩意儿"}
    names.update(name[0] for name in tuple(names) if name in {"瓶子", "袋子", "罐子", "杯子", "盒子", "鞋子"})
    return frozenset(names)


def _directions(text):
    """只记可核对的方位，不保留地址或地理信息。"""
    return frozenset("".join(hit) for hit in _DIRECTION.findall(text))


def _fields(text):
    """将同义问法投影到观察属性，不将价格、操作或任务转成物品属性。"""
    found = {name for name, pattern in _ASK.items() if re.search(pattern, text)}
    if len(found) > 1 and not re.search(r"叫什么|商品名|名称", text):
        found.discard("名称")
    return frozenset(found)


def _only_recall(key, names):
    """去掉已识别的物品、属性和复述虚词后必须没有剩余意图，不能把任务或不明对象当成旧答。"""
    rest = _REPEAT.sub("", _COLOR.sub("", key))
    for term in sorted(names, key=len, reverse=True):
        rest = rest.replace(term, "")
    return not _RECALL_WORDS.sub("", _FIELD_WORDS.sub("", _PART.sub("", rest)))


def _request(question):
    """整句仅指向此前物品或观察，排除转述、换物、否定、任务及拼接指令。"""
    if type(question) is not str or len(question) > 96 or incomplete_transcript(question):
        return None
    key = _key(_EARLIER_ONLY.sub("", "".join(spoken_clauses(question))))
    ref = _REFERENCE.search(key)
    if not ref or _CHANGE.search(key) or len(_REFERENCE.findall(key)) != 1:
        return None
    fields = _fields(key)
    if _MULTI_VIEW.search(key) and len(fields) < 2:
        return None
    repeat = _REPEAT.search(key)
    if not repeat and (not fields or not re.search(r"说一?遍|告诉我|说说|再说|重复|复述|来着|什么|啥|哪|几|多少|呢|再讲|听清|记住", key)):
        return None
    names = _objects(key)
    return (key, ref, names, fields) if _only_recall(key, names) else None


def recall_request(question):
    """缺记录时仍识别明确回问。单说第一件可能是当前画面的顺序，普通复述不指定视觉对象。"""
    request = _request(question)
    if request is None:
        return False
    key, ref, names, fields = request
    if ref["first"] == "第一" and not (_REPEAT.search(key) or re.search(r"来着|你说|之前|提到|说过", key)):
        return False
    return bool(names or fields - {"名称"} or _PART.search(key) or _DIRECTION.search(key)
                or re.search(r"画面|照片|视角|图里|图中|物品|东西|工具|(?:这|那|一|上)[个件只双台袋瓶罐盒部把支]", key))


def _safe_observation(answer):
    """原话将由调用者原样回放，故整段须能由安全物名、描述词与短带单位量构成，不能只删敏感片段。"""
    if (type(answer) is not str or not 1 <= len(answer) <= 96 or incomplete_transcript(answer)
            or observation(answer) != answer.strip()):
        return ""
    if name := verified_name(answer):
        return identity_kind(name) + "型号"
    line = "".join(spoken_clauses(answer))
    if _BLOCK.search(line) or re.search(r"[零〇一二三四五六七八九幺]{4}|[0-9]{5}", line):
        return ""
    rest = _UNITS.sub("", line)
    for term in sorted(_objects(line) | matches(BRANDS, line), key=len, reverse=True):
        rest = rest.replace(term.lower(), "")
    for token in (_PART, _COLOR, _MATERIAL, _WORDS):
        rest = token.sub("", rest)
    return line if not rest else ""


@dataclass(frozen=True, slots=True, repr=False)
class _View:
    """只有固定物名、方位、属性和原答句的外部引用；没有转写、答句、图像或地理位置。"""
    stamp: float
    group: int
    names: frozenset
    sides: frozenset
    colors: frozenset
    parts: frozenset
    fields: frozenset
    properties: frozenset
    tag: object

    @classmethod
    def unavailable(cls, stamp, previous):
        """只占一个无内容的顺序位置，防止第一件被拒绝后同类第二件自动递补。"""
        empty = frozenset()
        return cls(stamp, previous.group + 1 if previous else 1, empty, empty, empty, empty, empty, empty, None)


def _describe(question, key, line, previous, active, stamp, tag):
    """同一对象的属性追问继承其定位。换物、移位、新名词或新观察不能借用旧物的特征。"""
    names = _objects(key)
    observed = _objects(line)
    places = _directions(key) or _directions(line)
    colors = frozenset(_COLOR.findall(key))
    parts = frozenset(_PART.findall(key))
    fields = set(_fields(line))
    requested = _fields(key)
    if _COLOR.search(line):
        fields.add("颜色")
    if _MATERIAL.search(line):
        fields.add("材质")
    if re.search(rf"{_NUMBER}(?:克|公斤|千克)", line):
        fields.add("净重")
    if re.search(rf"{_NUMBER}(?:毫升|升)", line):
        fields.add("容量")
    if "净含量" in requested and fields & {"净重", "容量"}:
        fields.add("净含量")
    if matches(BRANDS, line):
        fields.add("品牌")
    if observed and not parts:
        fields.add("名称")
        if "用途" in requested:
            fields.add("用途")
    if re.search("厚|薄", line):
        fields.add("厚度")
    if re.search("高|低|矮", line):
        fields.add("高度")
    if "数量" in requested and _UNITS.search(line):
        fields.add("数量")
    if not fields:
        return None
    follow = (active and previous and not _CHANGE.search(key) and "名称" not in requested
              and not (places and previous.sides and places.isdisjoint(previous.sides))
              and not (colors and previous.colors and colors.isdisjoint(previous.colors))
              and not (names and previous.names and names.isdisjoint(previous.names)))
    if follow:
        names = names or previous.names
        places = places or previous.sides
        colors = colors or previous.colors
    if not parts and "配料" not in requested:
        # 询问“键盘左边的东西”，实物是答句里的音箱，键盘仅作定位。
        if re.search(r"(?:左|右)(?:边|侧)(?:放着|立着|摆着|的)", key):
            names = frozenset()
        names |= observed
    if parts and not names:
        names = observed
    if (_MULTIPLE.search(line) or _MULTIPLE.search(key) and not places
            or _MULTI_VIEW.search(line) and len(observed) > 1 and not parts and "配料" not in requested):
        names = frozenset()
    if not parts and not colors:
        colors = frozenset(_COLOR.findall(line))
    properties = frozenset((part, field) for clause in spoken_clauses(question) for part in _PART.findall(clause)
                           for field in _fields(clause) if field in fields)
    group = previous.group + int(not follow) if previous else 1
    return _View(stamp, group, names, places, colors, parts, frozenset(fields), properties, tag)


class ViewRecall:
    """连接内最多八段、九十秒；不创建工作线程，读写仅持有本实例的内存锁。"""

    def __init__(self, *, clock=None):
        """每个连接单独创建实例。测试可以注入单调时钟。"""
        self._clock = clock
        self._items = deque(maxlen=8)
        self._lock = Lock()
        self._current = self._missing_model = False

    def _remove_oldest(self):
        """连同索引一起清空旧音频。上一话轮仍可能持有同一份副本，不能只丢队列引用。"""
        from .phone_playback_history import HeardReply, _ModelReceipt
        item = self._items.popleft()
        if type(item.tag) in (HeardReply, _ModelReceipt):
            item.tag.drop()

    def _expire(self):
        """按原答时间淘汰，查找与重播不延长寿命。"""
        from .phone_playback_history import _ModelReceipt
        now = time.monotonic() if self._clock is None else self._clock()
        while self._items and now - self._items[0].stamp >= 90:
            self._remove_oldest()
        # 型号凭据比普通观察短。保留空位置，不能把更早的同类物品顶替为刚才那一件。
        for item in self._items:
            if type(item.tag) is _ModelReceipt and item.tag.published and not item.tag.current():
                item.tag.drop()
        return now

    def expire(self):
        """即使用户不再问上一件物品，仍按原答时间释放引用。"""
        with self._lock:
            self._expire()

    def clear(self):
        """连接结束、撤权或换路时释放调用者的全部引用。"""
        with self._lock:
            while self._items:
                self._remove_oldest()
            self._current = self._missing_model = False

    def remember(self, question, answer, tag, *, missing_model=False):
        """只收录已答完的可回放观察。不受理的回答也不能让上一物品成为新的默认指代。"""
        key = _key(question)
        is_view = (key and not re.search("播放|关闭|启动|重启|录音(?!笔|机)|朗读文件|付款|网页|网盘", key)
                   and (_fields(key) or re.search(r"这|那|它|哪|什么|啥|拍|看|图|画面|镜头|手里|眼前|还是|吗|呢", key)))
        line = _safe_observation(answer) if is_view and tag is not None else ""
        with self._lock:
            stamp = self._expire()
            previous = self._items[-1] if self._items else None
            item = _describe(question, key, line, previous, self._current, stamp, tag) if line else None
            self._current = bool(item)
            self._missing_model = missing_model and not item
            if len(self._items) == self._items.maxlen:
                self._remove_oldest()
            self._items.append(item or _View.unavailable(stamp, previous))
            return self._current

    def recent_object(self):
        """仅最新成功观察中有实物才允许承接无主语的问题。"""
        with self._lock:
            self._expire()
            return bool(self._current and self._items and self._items[-1].names)

    def recent_subject(self, tag, caption):
        """只把同一播放凭证对应的封闭词表线索交给本机会话，不返回原话、图像或更早一件物品。"""
        sides, colors = _directions(caption), frozenset(_COLOR.findall(caption))
        with self._lock:
            self._expire()
            item = self._items[-1] if self._current and self._items else None
            if (not item or item.tag is not tag or not item.names
                    or len(item.sides) > 1 or len(item.colors) > 1
                    or sides and sides != item.sides or colors and colors != item.colors):
                return None
            return item.names, next(iter(item.sides), ""), next(iter(item.colors), "")

    def find(self, question):
        """先锁定回问的那件物品，再限定属性。不能因该件没有答案就退回相似物品。"""
        request = _request(question)
        if request is None:
            return None
        key, ref, names, fields = request
        sides = _directions(key)
        colors, parts = set(_COLOR.findall(key)), set(_PART.findall(key))
        with self._lock:
            self._expire()
            # 新物品没有核实出型号时，“刚才那台”不能跳回旧物。明确问第一台或上一台仍按位置找。
            previous = self._missing_model and (ref["first"] or ref["last"])
            if not self._items or not (self._current or previous):
                return None
            group = self._items[-1].group
            if ref["first"]:
                group = 1
            elif ref["last"]:
                group = max(1, group - 1)
            elif names or sides or colors:
                group = None
            for item in reversed(self._items):
                if group is not None and item.group != group:
                    continue
                if names and names.isdisjoint(item.names) or sides and not sides <= item.sides:
                    continue
                if _MULTI_VIEW.search(key) and not names <= item.names:
                    continue
                if colors and item.colors and colors.isdisjoint(item.colors):
                    continue
                if colors and not item.colors and group is None and self._items[0].group != self._items[-1].group:
                    continue
                group = item.group
                if not fields <= item.fields or not parts <= item.parts:
                    continue
                if not parts and (names or sides) and fields and item.parts - {"正面", "背面"}:
                    continue
                if parts and len(item.parts) > 1 and any(
                        (part, field) not in item.properties for part in parts for field in fields):
                    continue
                return item.tag
        return None
