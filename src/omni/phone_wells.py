"""在已获准的单帧上核对规则模具的空槽数，需求只参加最后的算术。"""

from dataclasses import dataclass
import re
import struct

from .dialogue import incomplete_transcript


_FRAME = (480, 640, 3)
_SOF = b"\xff\xc0\x00\x11\x08" + struct.pack(">HHB", *_FRAME)
_PREFIX = r"(?:请)?(?:帮我|给我)?(?:看看|看下|看一下|数数|数一下|数一数)?"
_TRAY = (r"(?:(?:眼前|面前|手里|手上|图上|图里|图中|照片里|这里)的?)?这一?[个只张块副]?"
         r"(?:圆孔|硅胶|金属|蛋糕|纸杯蛋糕|蛋挞|烘焙|玛芬|马芬|松饼|冰球|冰块|巧克力|布丁)?"
         r"(?:烤盘|托盘|模具|模盘|模子|烤模|凹槽板|制冰盒|冰格|冰模|蛋托|蛋盘)")
_FIELDS = {"位": "空位", "位置": "空位", "空位": "空位", "槽": "空槽", "槽位": "空槽",
           "凹槽": "空槽", "格": "空格", "格子": "空格", "孔": "空孔", "坑": "空坑", "洞": "空洞"}
_FIELD = "(?:" + "|".join(_FIELDS) + ")"
_COUNT = re.compile(
    rf"{_PREFIX}{_TRAY}(?:上|里|里面|上面)?(?:总共|一共|总计|现在|还)?(?:有|还有|剩下|剩)?"
    rf"(?:多少|几)个?(?:空着的|空的|空)?(?P<field>{_FIELD})[呢啊呀]?")
_NUM = r"(?:[1-9][0-9]?|[一二两三四五六七八九十]{1,3})"
_UNIT = r"[个件颗枚粒只块杯份支根片]"
_ITEM = (r"(?:小|迷你|圆|纸杯)?(?:蛋糕|布丁|面包|点心|玛芬|马芬|松饼|饼干|蛋挞|巧克力|鸡蛋|蛋|冰块|冰球|"
         r"汤圆|丸子|馒头|杯子|杯|瓶子|瓶|球|珠子|零件|东西)")
_NEED = (rf"(?:我)?(?:有|想要?|要|需要|打算|准备)?(?:一炉|一次|一盘)?(?:烤|放下?|摆|装|做|插|排)?"
         rf"(?P<number>{_NUM})(?P<unit>{_UNIT})(?P<item>{_ITEM})?")
_ONE_EACH = (rf"(?:(?:每一?|[一1])(?P=unit)(?P=item)?(?:占|用|需要)[一1]个?(?P<field>{_FIELD})"
             rf"|(?:每一?|[一1])个?(?P<reverse>{_FIELD})(?:放|装|摆|烤)?[一1](?P=unit))")
_ASK = (rf"(?:够不够用?|够用吗|够吗|够放吗|能放下吗|放得下吗)"
        rf"(?:(?:够的话|不够的话)?还(?:剩下?|空着?|差|多)(?:几|多少)个?(?P<tail>{_FIELD})?)?[呢吗呀啊]?")
_CAPACITY = tuple(re.compile(_PREFIX + pattern) for pattern in (
    _NEED + _ONE_EACH + _TRAY + _ASK, _TRAY + _NEED + _ONE_EACH + _ASK))


@dataclass(frozen=True)
class _Question:
    """只保留原问的槽位名称与用户明确指定的一对一需求。"""

    field: str
    need: int = 0

    def answer(self, total: int) -> str:
        """按可见空位回答，避免将位置数量推广到体积、尺寸或其他物理条件。"""
        seen = f"能看到{total}个{self.field}"
        if not self.need:
            return seen + "。"
        spare = total - self.need
        result = f"够，还空{spare}个" if spare > 0 else f"不够，还差{-spare}个" if spare else "刚好够，没有空位"
        return f"{seen}，需要{self.need}个，{result}。"


def _request(question: str) -> _Question | None:
    """整句必须直接问当前单盘。带其他动作、含混数字和非一对一的需求留给原路径。"""
    if (not isinstance(question, str) or not 5 <= len(question) <= 80 or incomplete_transcript(question)
            or not re.fullmatch(r"[一-龥0-9 ,，、。?？!！]+", question)
            or re.search(r"[0-9一二两三四五六七八九十][ ,，、。?？!！]+[0-9一二两三四五六七八九十]", question)):
        return None
    key = re.sub(r"[ ,，、。?？!！]", "", question)
    if count := _COUNT.fullmatch(key):
        return _Question(_FIELDS[count["field"]])
    for pattern in _CAPACITY:
        if match := pattern.fullmatch(key):
            from .phone_count_review import _positive
            need = _positive(match["number"])
            field = _FIELDS[match["field"] or match["reverse"]]
            if need and (not match["tail"] or _FIELDS[match["tail"]] == field):
                return _Question(field, need)
    return None


def wants_wells(question: str) -> bool:
    """仅判问题适用性。接收线程不解码、不提取图像特征。"""
    return _request(question) is not None


def valid_wells(text: str, question: str) -> bool:
    """复读前核对可能的阵列规模、原问的单位、需求、结论和差额。"""
    form = _request(question)
    if not form or not isinstance(text, str) or len(text) > 70:
        return False
    prefix = re.match(r"能看到([1-9][0-9]{0,2})个", text)
    if not prefix:
        return False
    total = int(prefix[1])
    return (6 <= total <= 120 and any(total % n == 0 and n <= total // n <= 41 for n in range(2, 11))
            and text == form.answer(total))


def wells_answer(jpeg: bytes, question: str) -> str:
    """仅接收单张基线 JPEG，像素算法不读取问句、目标数量或已有答复。"""
    form = _request(question)
    if (not form or not isinstance(jpeg, bytes) or not 256 <= len(jpeg) <= 256 * 1024
            or not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9")
            or jpeg.count(b"\xff\xd8") != 1 or jpeg.count(b"\xff\xd9") != 1 or jpeg.count(b"\xff\xc0") != 1
            or re.search(rb"\xff[\xc1-\xc3\xc5-\xc7\xc9-\xcb\xcd-\xcf]", jpeg)
            or _SOF not in jpeg):
        return ""
    try:
        import cv2
        import numpy as np
        from .phone_well_grid import empty_well_shape
    except ImportError:
        return ""
    try:
        image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
        if image is None or image.shape != _FRAME:
            return ""
        shape = empty_well_shape(image)
        return form.answer(shape[0] * shape[1]) if shape else ""
    except (cv2.error, ValueError, ArithmeticError):
        return ""
