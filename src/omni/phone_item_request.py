"""单件实物的品牌和型号问法。只判意图，原句、裁图和每条路径的许可仍由本轮管线核对。"""

import re

from .dialogue import incomplete_transcript, request_body, visual_key
from .phone_audience import separate_refusal


_NAME = r"(?:牌子|品牌|商标|厂牌|牌儿?|logo)"
_WHO = r"(?:哪一?家|谁家|哪个厂(?:家|商)?)"
_PRODUCED = r"(?:出品|生产|制造|做|造|出|产)的"
_BRAND = (rf"(?:(?:什么|啥|哪一?[个家种]?)?(?:运动|服装|汽车)?{_NAME}(?:{_PRODUCED})?"
          rf"|{_WHO}{_PRODUCED}|哪一?家的)")
_MODEL = (r"(?:(?:什么|啥|哪一?[个款种])?(?:产品|设备)?(?:型号|款号|机型)"
          r"|哪一?款|第?(?:哪一?|几)代)")
_JOIN = r"(?:以及|和|跟|及|的)?(?:具体|准确|完整)?"
_FIELD = re.compile(
    rf"的?(?:具体到?|准确|完整|确切)?(?:究竟|到底)?(?:是(?:一?[台只个款部种])?|像|属于|叫)?(?:具体|准确)?"
    rf"(?:(?P<both>{_BRAND}{_JOIN}{_MODEL}|{_MODEL}{_JOIN}{_BRAND})|"
    rf"(?P<model>{_MODEL})|(?P<brand>{_BRAND}))"
    rf"(?:(?:到底|究竟)?(?:是|叫)(?:什么|啥|哪一?个|{_WHO}))?的?(?:来着)?"
    r"(?:(?:都|分别)?(?:说一?下|说一?说|告诉我))?(?:行不行?|好不好|可以吗|[呢呀啊吗么嘛吧呗])?$"
)
_CHECK = (r"(?:告诉我|看一?眼|(?:比对|对照|比)(?:一?下)?图?|"
          r"(?:看一?看|瞧一?瞧|辨一?辨|认一?认|查一?查|搜一?搜|找一?找)|"
          r"(?:辨认|识别|分辨|确认|核实|判断|搜索|查找|看|瞧|认|辨|查|搜|找)"
          r"(?:得?出来?|清楚?|得到|到|一?下|一?个)?)")
_PREPARE = r"(?:麻烦你?|你|您|请你?)?(?:能不能|能否|可以|能)?(?:帮我|替我|给我|帮忙)?"
_BY_IMAGE = (r"(?:(?:按|用|根据|照着|看|从)(?:这张|这幅)?(?:照片|图片|外形|外观|样子|图))?"
             r"(?:(?:去|到)?(?:上网|网上|联网))?")
_ACTION = re.compile(rf"^{_PREPARE}(?:直接)?{_BY_IMAGE}{_CHECK}")
_AFTER = re.compile(rf"(?:(?:的|看|按|凭|根据)?(?:样子|外形|外观))?{_PREPARE}{_BY_IMAGE}{_CHECK}"
                    r"(?:看看?)?(?:它的?)?$")
_VERIFY = re.compile(rf"(?:(?:麻烦你?|请你?|帮我|给我|你能不能){_CHECK}[呢吗啊吧呗]?|你?能{_CHECK}[吗呢])$")
_SAME = re.compile(rf"{_PREPARE}{_BY_IMAGE}(?:搜|查|找)(?:一?下|一?[搜查找])?同款(?:图片?|照片)?(?:看看)?[吗吧呗]?$")
_REFINE = re.compile(r"(?:具体|准确|完整)?(?:型号|机型|款号)(?:说一?下|告诉我)[吧呗]?$")
_MISSING = (
    r"(?:机身|外壳|壳|包装|表面|笔杆)?(?:背面|正面|上面?|底部)?"
    r"(?:没有|没|无|看不到|看不见)(?:印着?|写着?|标着?|贴着?)?(?:任何|具体|明显的?)?"
    r"(?:字样?|文字|标识|商标|标志|logo|型号|铭牌|标签)"
)
_UNMARKED = re.compile(rf"{_MISSING}$")
_WITHOUT = re.compile(rf"{_MISSING}的")
_MARK = re.compile(r"(?:衣领|袖口|鞋面|机身|外壳|包装)?(?:上面?)?(?:有|印着|贴着|刻着)?"
                   r"(?:[这那一]?个)?(?:商标|标志|标识|车标|logo|[圆方]形?标)$")
_OPEN = re.compile(r"^(?:来|那就|那(?=请|帮我|我|你)|再)?(?:我?还?想(?:知道|问一?下)|请问|光说|就说)?")
_SHAPE = re.compile(r"^(?:直接)?(?:拿|拍|把|用|照着|对着)?(?:[跟和与](?:镜头里|图中|照片上)(?:外形|外观|样子)一样的)?")
_SELF = re.compile(r"^(?:请问|我?想问(?:一?下)?|我想知道|告诉我)?(?:你们?|您|这个助手|这个系统|这个软件)"
                   r"(?:自己|本身)?(?:是|叫|属于|用的|用)?的?(?=什么|啥|哪|谁家|型号|机型|款号|第?几代)")
_HOLD = re.compile(
    r"我(?:现在|正在|正|刚刚?)?(?:用?[左右]手|手[里中上])?"
    r"(?:(?:举|拿|握|捏|提|拎|托|端|夹|抓)(?:着|住|起来|起|在手[里上中])|指着)"
    r"(?:的|(?=[这那]))(?!(?:什么|啥|哪|具体|品牌|牌子|型号|机型|款号))(?=[a-z\u4e00-\u9fff])")
_UNFINISHED = re.compile(r"(?:[,，、;；:：]|和|跟|与|及|或者?|还有|加上|然后|分别|顺便|再帮我|但是|"
                         r"还有个|还想|我还要|以及|還有|與|還想|分別)[ 。！？.!?]*$")


def incomplete_item(text):
    """保留正常问号、句号和无标点的完整转写。并列连词或未闭合的停顿不能单独批准查图。"""
    if incomplete_transcript(text) or separate_refusal(text) or _UNFINISHED.search(text.rstrip()):
        return True
    # 人物自身不能作为商品。人物所持、穿戴的明确物件仍由原有单件语法判断。
    return bool(re.search(
        r"(?:[这那]个?|[里中上旁边]的?|哪[位个]|眼前的?)(?:位?(?:人|男生|女生|男人|女人|小孩|小朋友|路人)|人脸)"
        r"(?:本人|自己)?的?(?:到底|具体)?(?:是|叫|属于|能查到)?(?:什么|啥|哪一?个?)?(?:型号|款|机型|牌子|品牌)",
        visual_key(text)))


def holding_item(key):
    """明确的第一人称持物动作只表示此刻取景。是否单件、是否需要型号仍由原整句核验。"""
    return bool(_HOLD.search(key))


def assistant_identity(key):
    """“你是哪一款”询问助手，不能删掉人称后把镜头前的物品送去核验。"""
    return bool(_SELF.match(key))


def unmarked(key):
    """只有完整的物品外观描述才表示无标识；它不等同于请求读取或上传。"""
    return bool(re.search(_MISSING, key))


def _subject(left):
    """只在物品两侧消耗拍照、比图、辨认等正向动词。未知成分留给物名整串校验。"""
    left = request_body(_OPEN.sub("", left))
    left = _ACTION.sub("", left)
    left = _SHAPE.sub("", left)
    left = _UNMARKED.sub("", left)
    left = _MARK.sub("", left) or left
    left = _AFTER.sub("", left)
    if match := _HOLD.match(left):
        # 只在主语位置统一持物动词。方位、物品名、授权判定及原问仍使用未改写的文字。
        left = "我手里的" + left[match.end():]
    return _WITHOUT.sub("", left, count=1)


def item_request(key, valid_subject):
    """只接受单个受限物名和一个完整问题。无标记是外观描述，不能消去“不授权”等限制。"""
    if not key or len(key) > 64 or assistant_identity(key):
        return ""
    key = _UNMARKED.sub("", key)
    key = _VERIFY.sub("", key)
    explicit_model = _SAME.search(key)
    if not explicit_model and (tail := _REFINE.search(key)) and re.search(_MODEL, key[:tail.start()]):
        explicit_model = tail
    if explicit_model:
        key = key[:explicit_model.start()]
    if key.endswith("不") and re.search(r"能(?:不能)?(?:查|看|辨|认|搜)", key):
        key = key[:-1] + "吗"
    field = _FIELD.search(key)
    # “这是哪个厂牌的水壶”中的后置目标仍须与前面的指代合成一个合法名词，不能添加第二件商品。
    post = ""
    if not field:
        before, _, post = key.rpartition("的")
        field = _FIELD.search(before)
        post = re.sub(r"[啊呀呢吗]$", "", post)
    if not field or explicit_model and field["brand"]:
        return ""
    if field["brand"] and not re.search(r"什么|啥|哪|谁家|[吗呢呗]|帮我|查|搜|认|辨|确认|说一?下", key):
        return ""
    left = _subject(key[:field.start()])
    if not left and not post and explicit_model and field["model"]:
        return "model"
    if not left or not valid_subject(left + post):
        return ""
    return "brand" if field["brand"] else "model"
