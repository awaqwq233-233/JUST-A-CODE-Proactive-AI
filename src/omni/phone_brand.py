"""单问品牌时的可选补查。型号授权不自动包含此用途，任何路径都先核验当前目标和同帧隐私筛查。"""

import asyncio
import re

from .dialogue import request_body, spoken_clauses, visual_key
from .phone_context import reported_speech
from .phone_dialogue import _item_subject, label_fields
from .phone_item_request import incomplete_item, item_request
from .phone_equipment_titles import equipment_family
from .phone_fallback import competing_brand_hint, competing_category, line_brand_hint, similar_brand, web_brand_hint
from .phone_evidence import searchable
from .phone_labels import LabelReading, valid_evidence
from .phone_products import BRANDS, TYPES, product_code

_ASK = re.compile(r"(?:什么|啥|哪(?:种|家|一?个)?)(?:牌子|品牌|商标|牌(?=的|$))|"
                  r"(?:品牌|牌子|商标|logo)(?:是|叫|为|看得出是)?(?:什么|啥|哪家|哪一个)", re.I)
_REJECT = re.compile(r"[\x00-\x1f…⋯\ufffd]|[.。]{2}|[。！？!?].*\w|(?<![识辨分鉴])别|不要|不用|不会|没让|不许|(?<!能)不能|算了|拒绝|只看|仅凭|不联网|不要联网|"
                     r"并且|然后|接着|顺便|多个|几个|哪些|这些|那些|[二两三四五六七八九2-9][个只台件款把部]|"
                     r"各自|分别|对比|一起|和|与|或|比较|型号|机型|款号|同款|哪一?款|第?(?:哪一?|几)代|"
                     r"[“”「」‘’<>]|http|序列|验证码|地址|姓名|密码|证件", re.I)
_HELD_BRAND = re.compile(
    r"我(?:现在|正|正在)?(?:拎|拿|提|背|举|戴|穿|握|抱|捧)(?:着)?的"
    r"([这那]一?[个台只件部支双副条把块顶瓶][a-z0-9一-鿿]{1,10}?)"
    r"(?:你|您|请你?|麻烦你?)?(?:只要|只需|只|就)?(?:告诉我|帮我认一?下|帮我看看|给我报一?下)"
    r"(?:它的|它是什么|是哪个|是什么)?(?:牌子|品牌)(?:就(?:够了?|行了?|好)|即可)?[吧啊呀]?"
)
_SUBJECT = re.compile(r"^(?:搜到的相似款是|相似图指向|网页资料指向)([^，。？！？!?；;]{1,68})(?:，[^。]{1,40})?。$")
_ADDRESS = re.compile(r"^(?:请问|想问(?:一下)?|我想问(?:一下)?|问一下|告诉我|我想知道)?"
                      r"(?:你|您|你们|这个助手|这个系统|这个软件)(?:自己|本身)?(?:是|叫|属于|用的|用)?(?:的)?(?=什么|啥|哪|品牌|商标|牌子)")
_REAL_ITEM = re.compile(
    r"(?:眼前|镜头(?:里|前|中)|我手上|我手里|桌上|画面中)?(?:的)?"
    r"[这那](?:一?[只个瓶罐双支盒包台袋杯件顶根张条块片套辆副把款本])?([a-z\u4e00-\u9fff]{1,12}?)"
    r"(?:的)?(?:是)?什么型号(?:的)?[呢啊呀吗]?$")
_GOODS = re.compile(r"logo|标志|商标|东西|商品|物品|产品|衣服|衣裳|裙子|裙|鞋子?|裤子|口红|唇膏|粉底|面霜|防晒霜|"
                    r"面膜|包包|皮包|挎包|手袋|香水|水|矿泉水|苏打水|饮料|汽水|果汁|咖啡|茶|饼干|零食|洗面奶|洗洁精|牛奶|纸巾")


def brand_question(text):
    """完整验证单目标品牌问句。仅复用型号语法作边界判断，替换后的内容从不派发或传到检索服务。"""
    if incomplete_item(text) or not 3 <= len(text) <= 90 or reported_speech(text) or _REJECT.search(text):
        return False
    key = re.sub(r"logo(?=是(?:什么|啥|哪个)(?:品牌|牌子))", "标志", visual_key(text))
    if _REJECT.search(key) or _ADDRESS.match(key):
        return False
    if intent := item_request("".join(spoken_clauses(text)), _item_subject):
        return intent == "brand"
    if held := _HELD_BRAND.fullmatch(key):
        # 允许省掉“什么”。被拿着的必须是一个已有语法能确认的实物，不能夹进转述或另一条命令。
        return bool(re.fullmatch(r"[a-zA-Z0-9一-鿿，,。？！!? ]+", text) and _item_subject(held[1]))
    if len(_ASK.findall(key)) != 1:
        return False
    query = _ASK.sub("什么型号", key)
    query = re.sub(r"的什么型号(?=[呢啊呀吗]?$)", "是什么型号", query)
    query = re.sub(r"什么型号的(?=[呢啊呀吗]?$)", "什么型号", query)
    if label_fields(query) == ("model",):
        return True
    body = request_body(query)
    body = re.sub(r"^(?:请你?|你能不能|你能|你可以|你能帮我|麻烦你?|帮我|给我|看图|看一下|看看){0,4}"
                  r"(?:识别|认|判断|辨认|分辨)(?:一下|下|一认)?", "", body)
    if body.startswith("是什么型号") and re.search("看图|看这张图", key):
        body = "这" + body
    body = re.sub(r"^(?:我想看|看看|看一下|看下|认一下|请问|麻烦你|你看){1,2}(?=[这那]|眼前|镜头|我手)", "", body)
    if label_fields(body) == ("model",):
        return True
    if goods := _REAL_ITEM.fullmatch(body):
        from .phone_receipt import everyday_object
        return bool(_GOODS.fullmatch(goods[1]) or everyday_object(goods[1]))
    return False


class BrandFocus(str):
    """本机只读追问的固定物名。打断后沿用原答复的有效期，不为追问签发新的检索许可。"""

    def __new__(cls, subject, clip):
        """传给本机识图的只有词表短语，许可检查保留在客户端。"""
        value = super().__new__(cls, subject)
        value.current = clip.current
        return value


def brand_focus(history):
    """从已播完的同一物品提取位置、颜色和单一名称，不能把原答复中的自由文本填进提示。"""
    from .phone_dialogue import _brand_noun
    clip = history.latest
    if not clip or not clip.current() or history.index is None:
        return None
    facts = history.index.recent_subject(clip, clip.caption)
    if not facts:
        return None
    names, side, color = facts
    # “黑盒子”是外观线索。只有原答复实际认出了具体器件，才用它消解盒、盒子这样的泛称。
    observed = _brand_noun(clip.caption, "")
    if observed and observed in names and observed not in {"盒", "盒子", "箱", "箱子"}:
        names = names - {"盒", "盒子", "箱", "箱子"}
    names = {name for name in names if not any(name != other and name in other for other in names)}
    if len(names) != 1:
        return None
    noun, = names
    direction = {"左": "左边", "右": "右边", "上": "上方", "下": "下方", "中间": "中间"}.get(side, "")
    if side and not direction:
        return None
    target = direction + (color + "色" if color else "") + noun
    for phrase in (target + "上的品牌标识", target + "的品牌", target):
        if len(phrase.encode("utf-8")) <= 48:
            return BrandFocus(phrase, clip)
    return None


def _shared_brand(value, kind):
    """多个外形近似的候选只能投影出确实共有的厂商。两个裸码不够，绝不凭字母猜品牌。"""
    options = value.split("或")
    if not 1 <= len(options) <= 2:
        return ""
    if all(re.fullmatch(r"iPhone \d{1,2} Pro(?: Max)?(?:系列)?", candidate) for candidate in options):
        return similar_brand("iPhone", kind=kind)
    if len(options) != 2:
        return ""
    first, second = options
    brand, _, code = first.partition(" ")
    if (brand in BRANDS[0].values() and all(product_code(candidate)
            and product_code(candidate.partition(" ")[0]) for candidate in (code, second))):
        return similar_brand(brand, kind=kind)
    result = similar_brand(first, kind=kind)
    return result if result and result == similar_brand(second, kind=kind) else ""


def _subject(evidence, kind, *, visual_hint_only=False):
    """只接收已有查图器签发的相似商品结果，不把无依据的识别、印字或推断当作联网证据。"""
    if evidence.search not in {"photo", "photo_brand", "photo_series", "photo_options", "model", "series", "appearance"}:
        return ""
    match = _SUBJECT.fullmatch(evidence.text)
    if not match:
        return ""
    if evidence.search == "photo_brand" and (answer := line_brand_hint(match[1], kind=kind)):
        return answer if valid_evidence(evidence.text) else ""
    if any(equipment_family(part.removesuffix("系列")) for part in match[1].split("或")):
        if not valid_evidence(evidence.text):
            return ""
        # 原生粗分类可能把鼠标认成手机。仅在没有点名或印字约束、已核实单一产品线时沿用其品类。
        if visual_hint_only and evidence.search in {"photo", "photo_series"}:
            kind = ""
    if evidence.search == "photo_options":
        return _shared_brand(match[1], kind)
    return similar_brand(match[1], kind=kind)


async def lookup_brand(jpeg, reading, *, enabled, count, cancelled, web=False, reverse=False,
                       settings=None, kind="", progress=None, visual_hint=None, view=None):
    """只在品牌专属授权和恰好一项可用检索方式下补查。复用同一张裁图、原筛查和所有原有查询限制。"""
    if (enabled is not True or type(web) is not bool or type(reverse) is not bool
            or sum((web, reverse, settings is not None)) != 1 or cancelled()
            or not isinstance(jpeg, bytes) or not 4 < len(jpeg) <= 512 * 1024 or not jpeg.startswith(b"\xff\xd8")
            or not jpeg.endswith(b"\xff\xd9") or not searchable(reading) or reading.brand or reading.product.brand):
        return ""
    printed_kind = getattr(reading.product, "kind", "")
    kinds = (kind, reading.category, printed_kind)
    if any(type(value) is not str for value in kinds):
        return ""
    observed = set(kinds) - {""}
    if len(observed) > 1 or not observed <= set(TYPES[0].values()):
        return ""

    def checked_frame(frame):
        """只准复用调用者已审核的原帧。换图必须重新开始一次独立话轮。"""
        return reading if frame is jpeg else LabelReading("invalid")

    def notify():
        """有可用的同音色提示时才提示，取消后不得重新唤起旧轮。"""
        if progress and not cancelled():
            progress()

    try:
        if cancelled():
            return ""
        from .phone_partial import BrandView, brand_detail
        # 不把首答、已读标签或复核内容传给图库投票。只在原有单问品牌权限下取回本轮受限结论。
        votes = []
        support = votes.append if type(view) is BrandView and not kind and not printed_kind else None
        count(phone_brand_searches=1)
        async with asyncio.timeout(20):
            if settings is None:
                from .phone_web import identify_local
                result = await identify_local(("model",), jpeg, True, count, cancelled, notify, reader=checked_frame,
                                              kind_hint=kind, reverse=reverse, visual_hint=visual_hint,
                                              on_brand_support=support)
            else:
                from .phone_search import identify
                result = await identify(("model",), jpeg, settings, count, cancelled, notify, reader=checked_frame)
        if cancelled():
            return ""
        visual_only = bool(reading.category and not (kind or printed_kind or reading.product.code)
                           and result.labels is reading)
        if answer := _subject(result, next(iter(observed), ""), visual_hint_only=visual_only):
            count(phone_brand_matches=1)
            return answer
        if len(votes) == 1 and not cancelled():
            detail = brand_detail(result.labels, view, votes[0], result.search)
            if web_brand_hint(detail) and not cancelled():
                if detail == competing_category(votes[0].kind):
                    count(phone_brand_disputes=1)
                else:
                    count(phone_brand_matches=1)
                return detail
        if not cancelled() and result.search in {"ambiguous", "conflict", "photo_options"}:
            # 没有搜到与搜到互斥的结果必须区分，否则第一轮随口猜的厂商可能覆盖后续反证。
            count(phone_brand_disputes=1)
            return competing_brand_hint(result.labels, kind=kind)
    except (OSError, ValueError, TypeError, RuntimeError, AttributeError):
        # 补查不可用时原线索仍应播出。任务取消由上层统一处理，不转成失败答复。
        count(phone_brand_search_errors=1)
    return ""
