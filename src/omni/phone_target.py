"""只在已确认的型号问题内定位目标。视野选择本身不授予检索或外发权限。"""

import asyncio
import re

from .dialogue import visual_key
from .phone_labels import read_labels


_MULTIPLE = re.compile(
    r"多个|这些|那些|所有|各自|两边|左右两|上下两|这俩|那俩|对比|一共|各是|都是什么|"
    r"[几二两三四五六七八九2-9][台款部只件种把个副块辆双]|第[一二三四五六七八九0-9]+[台部只把件个款]"
)
_PLACE = (
    r"(?:(?:就|在)?(?:我(?:的)?(?:面前|眼前|手里|手上)|我(?:正|在)?(?:拿|举|握|戴|穿)着?|手里拿着?|"
    r"镜头[里中前]|画面[里中]|(?:图|照片|图片)[里中上]|桌(?:子|面)?上|旁边|前面|后面|"
    r"(?:最|靠)?(?:[左右](?:手边|边|侧|面|方|[上下]角?)|[上下](?:边|面|方|排))|中间|正中)(?:的|面)?)"
)


def normalize_target(key):
    """只规整正向的取景指代及问法，否定、转述、引用、操作和额外目的保留给整句语法拒绝。"""
    key = re.sub(r"^(?:那就|再|换一?[件台个只部双辆]|这次|我说的是|我是问|我问的是|我指的是)(?=我|这|那|[左右上下旁]|帮我|镜头|画面)", "", key)
    key = re.sub(r"^(?:麻烦|帮忙)(?=帮我|给我|搜|查|识别|找)", "", key)
    key = re.sub(r"^(?:你能不能|能不能|你能|你可以|能|可以)?(?:根据|看|按|凭)(?:这[个张件台只部]?)?(?:外观|外形|照片|图片|图)"
                 r"(?=帮我|给我|搜|查|识别|找|看出|告诉我)", "", key)
    key = re.sub(rf"^{_PLACE}(?=这|那|它)", "", key)
    key = re.sub(rf"^{_PLACE}(?=是|哪|什么|啥|型号|机型)", "这个", key)
    key = re.sub(rf"^{_PLACE}(?=一?[台件只个部双辆])", "这", key)
    key = re.sub(rf"^{_PLACE}(?=[a-z\u4e00-\u9fff]{{1,12}}的?(?:是什么|是啥|是哪|的型号))", "", key)
    key = re.sub(r"^(这|那)([个台只部件双辆]?)(?:它)?(?:给我|帮我)?(?:找|搜|查)(?:一下)?(?:个)?同款", r"\1\2的同款", key)
    key = re.sub(r"^(这|那)([个台只部件双辆]?)有(?:没有)?同款", r"\1\2的同款", key)
    key = re.sub(r"(?<=[个台部只件辆双])它(?=是|的|什么|哪)", "", key)
    key = re.sub(r"(?:能)?(?:认|看|分辨)得?出来?(?=是?哪一?款|是?什么型号)", "", key)
    key = re.sub(r"哪(?:台|部|种)(?=机型|型号)", "哪个", key)
    key = re.sub(r"^([这那])(?:几|[二两三四五六七八九2-9])(?=[台部只件个款把种双辆])", r"\1", key)
    return re.sub(r"^([这那])些(?=.{0,12}(?:型号|机型))", r"\1个", key)


_SIDES = {
    "left": re.compile(r"左(?:手边|边|侧|面|上角?|下角?|方)|最左"),
    "right": re.compile(r"右(?:手边|边|侧|面|上角?|下角?|方)|最右"),
    "top": re.compile(r"上(?:边|面|方|排)|最上|[左右]上角?"),
    "bottom": re.compile(r"下(?:边|面|方|排)|最下|[左右]下角?"),
}

# 二维裁切不能表达景深、从某一侧起数或多行多列中的序号。这些指代只用于退回澄清。
DEPTH_POSITION = r"(?:(?:最|靠|更)?[前后](?:面|方|边|头|排)|(?:最|靠|更)[前后]|远处|近处)"
_OBSERVATION = re.compile(r"(?:我|眼镜|镜头|相机|摄像头|画面)的?正?(?:前(?:面|方|头|边)|面前)")
_AMBIGUOUS = re.compile(
    rf"旁边|靠窗|[前后]排|(?:从|由|往)?[左右上下里外前后](?:边|面)?(?:起|数第)|"
    rf"第[零一二两三四五六七八九十0-9]{{1,3}}(?:排|行|列|层|号)|"
    rf"(?:倒数|最后)一?[台部只把件个款双副]|{DEPTH_POSITION}的?(?:这|那|第)|"
    rf"(?:最|靠|更)[前后](?:面|边|方|头)?的"
)
_PARTS = (r"(?:拇指键|侧键|按键|镜头孔|摄像头|按钮|旋钮|推子|拨杆|孔|螺丝|接口|卡扣|支脚|"
          r"轱辘|轮子|滚轮|滚筒|把手|开关|灯|小孔|插槽|声道|摇杆|镜头|标志|标识|键帽|拨片|图案)")
_ON_OBJECT = re.compile(
    rf"([这那][个只块台件把张套条辆部副架支瓶双][一-鿿]{{1,10}}?)的?"
    rf"(?:[左右][上下]角|两边|两侧|[左右]侧|[上下]面)(?:各|还|都)?(?:有|带着?|印着?|装着?|长着?|是)"
    rf"(?=(?:[一二两三四五六七八九十\d]?[颗个组只排根枚条道]?)(?:小|大|圆形|黑色|红色|白色)?{_PARTS})")
_PICK_ONE = re.compile(
    r"^(?:[这那]里?有?)?[两二三四五六七八九2-9][只台把件块个部辆双][一-鿿]{1,9}?"
    r"(?:我|你)?只(?:想|需要|要)?(?:查|认|找|拍|搜|看)(?:一?下)?"
    r"(?=(?:[上下](?:边|面|方)|[左右](?:侧|边|面|手边|[上下]角))(?:的)?[这那]一?[个只台件把部辆块双])")


def _object_reference(key):
    """把零件和数量归入商品外观，保留用户指定的裁剪方向以及仍有歧义的其他目标。"""
    key = _ON_OBJECT.sub(r"\1有", key)
    # “我旁边这个”以佩戴者为参照。“杯子旁边那个”仍需空间定位，不能发出整幅画面。
    key = re.sub(r"我(?:的)?旁边(?=的?这一?[台把件个辆只部张套艘副])", "我身边", key)
    key = re.sub(r"(有)好几种(?=(?:外形|款式|样子|长得)(?:都|看着|挺|很|几乎|太){0,3}(?:相似|像|一样))", r"\1类似款", key)
    key = re.sub(rf"[两二三四五六七八九2-9]个(?={_PARTS})", "", key)
    key = re.sub(r"(?:品牌|牌子)(?:和|及|跟|以及)?(?:具体|完整)?型号(?:都|分别)是什么", "型号是什么", key)
    key = re.sub(r"(?:照片|相片|图画|图片|盒子|包装|机身|铭牌|纸|卡片)(?:的)?上面(?=的)", "图中", key)
    # 数量修饰的是物件上的印字，不能把“印了几个字母”误作多个待检索的商品。
    key = re.sub(r"((?:印|刻|写|标)(?:着|有|了))几个(?=字母|汉字|英文字母|符号|字符)", r"\1一些", key)
    # 多物品中只选一个轴向目标。前面还有方向或其他位置关系时，保留原歧义。
    pick = _PICK_ONE.match(key)
    if pick and not any(p.search(pick[0]) for p in (*_SIDES.values(), _AMBIGUOUS)):
        return key[pick.end():]
    return key


def target_position(text):
    """只接受画面轴向，不把“我手上”、产品方位词或并列物品当画面中央的目标。"""
    key = visual_key(text).translate(str.maketrans("邊側兩個臺這幾種輛頭鏡攝", "边侧两个台这几种辆头镜摄"))
    # 明指拍摄角度以及一件商品上的部件数量，不把“从背面这个角度”或“两个侧键”算第二个目标。
    key = re.sub(r"(?:从|看|按)[前后]面这(?:一?个)?角度", "按外观", key)
    key = _object_reference(key)
    if (_MULTIPLE.search(key) or ("分别" in key and not re.search("配色|官方颜色", key))
            or _AMBIGUOUS.search(_OBSERVATION.sub("", key))):
        return "unclear"
    sides = [name for name, pattern in _SIDES.items() if pattern.search(key)]
    if ({"left", "right"} <= set(sides) or {"top", "bottom"} <= set(sides)
            or len(sides) > 1 and not re.search(r"[左右][上下]角?", key)):
        return "unclear"
    return "-".join(sides)


def _crop(jpeg, position):
    """仅从原有可检索中央区域选半幅或四分之一，等比例缩放并补中性灰边，剥掉元数据。"""
    import cv2
    import numpy as np
    from .phone_evidence import center_pixels
    pixels = center_pixels(jpeg)
    if pixels is None:
        return None
    height, width = pixels.shape[:2]
    if "left" in position:
        pixels = pixels[:, :width // 2]
    elif "right" in position:
        pixels = pixels[:, width // 2:]
    if "top" in position:
        pixels = pixels[:height // 2]
    elif "bottom" in position:
        pixels = pixels[height // 2:]
    if cv2.cvtColor(pixels, cv2.COLOR_BGR2GRAY).std() < 3:
        return None
    h, w = pixels.shape[:2]
    scale = min(width / w, height / h)
    w, h = round(w * scale), round(h * scale)
    frame = np.full((480, 640, 3), 127, np.uint8)
    x, y = (640 - w) // 2, (480 - h) // 2
    frame[y:y+h, x:x+w] = cv2.resize(pixels, (w, h), interpolation=cv2.INTER_LINEAR)
    ok, data = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
    return data.tobytes() if ok and data.nbytes <= 256 * 1024 else None


async def target_frame(jpeg, position, count, cancelled, *, reader=None):
    """先查未经裁切的全图。人脸、二维码、敏感文字、故障、撤销均不能降级到局部或全图搜索。"""
    if not position:
        return jpeg if not cancelled() else None
    if position not in {"left", "right", "top", "bottom", "left-top", "left-bottom", "right-top", "right-bottom"}:
        count(phone_target_ambiguous=1)
        return None
    if cancelled() or not jpeg:
        return None
    original = await asyncio.to_thread(reader or read_labels, jpeg)
    if cancelled():
        return None
    if (getattr(original, "status", None) not in {"unclear", "matched", "printed"}
            or getattr(original, "regions_safe", False) is not True):
        count(phone_target_blocked=1)
        return None
    crop = await asyncio.to_thread(_crop, jpeg, position)
    if cancelled():
        return None
    count(**{"phone_target_selected" if crop else "phone_target_empty": 1})
    return crop
