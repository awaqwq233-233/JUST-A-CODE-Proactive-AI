"""把本机视觉观察映射为少量预置结构词。只选检索页，不充当型号证据。"""

import re

from .phone_products import BRANDS, TYPES


# 只允许在能区分款式的对应品类里使用。词表外的自由描述和外观颜色均不外发。
_FEATURES = {
    "打印机": ("六色墨仓", "四色墨仓", "外置墨仓", "黑白激光", "彩色激光"),
    "洗地机": ("环形手柄", "双滚刷", "双滚筒", "折叠手柄"),
    "空气炸锅": ("双旋钮", "双抽屉", "透明视窗"),
    "空气净化器": ("圆形屏幕", "塔式"),
    "扫地机器人": ("集尘基站", "双边刷", "双圆拖布"),
    "摄像头": ("球形云台", "双目", "三目", "双摄", "卡片式"),
    "手表": ("矩形表盘", "圆形表盘", "双表冠", "旋转表圈"),
    "显示器": ("三脚支架", "超宽曲面"),
    "剃须刀": ("三刀头", "双刀头", "五刀头"),
    "吸尘器": ("双滚刷", "双吸头", "滚筒"),
    "手环": ("硅胶腕带", "胶囊形"),
    "路由器": ("四天线", "双天线", "六天线", "八天线"),
    "键盘": ("矮轴", "全尺寸", "旋钮", "分体", "便携折叠"),
    "笔记本电脑": ("下沉式转轴", "双屏", "可翻转"),
    "镜头": ("短筒", "白色镜筒", "内变焦", "定焦", "变焦", "变焦环", "伸缩镜筒", "移轴", "鱼眼"),
    "相机": ("一次成像", "方形机身", "前置屏幕", "双镜头", "翻转屏", "取景窗"),
    "掌机": ("翻盖", "滑盖", "双摇杆", "可拆卸手柄", "竖屏", "横屏"),
    "计算器": ("太阳能板", "双行显示", "单行显示", "打印纸卷", "大按键", "数字键盘"),
    "手柄": ("双摇杆", "单摇杆", "彩色按键", "背键"),
    "手机": ("单摄", "双摄", "三摄", "折叠屏", "翻盖"),
    "无人机": ("四旋翼", "六旋翼", "八旋翼", "折叠机臂", "保护圈"),
    "鼠标": ("侧滚轮", "双滚轮", "轨迹球", "垂直握持", "蜂窝外壳"),
}
_ALIASES = {
    "单环手柄": "环形手柄", "环形把手": "环形手柄", "环形握把": "环形手柄",
    "6色墨仓": "六色墨仓", "4色墨仓": "四色墨仓", "六色墨仓式": "六色墨仓",
    "四色墨仓式": "四色墨仓", "六个墨仓": "六色墨仓", "四个墨仓": "四色墨仓",
    "圆形OLED屏": "圆形屏幕", "下沉转轴": "下沉式转轴", "可视窗": "透明视窗",
    "圆角矩形表盘": "矩形表盘", "四根天线": "四天线", "四外置天线": "四天线",
    "三旋转刀头": "三刀头", "双旋钮控制": "双旋钮", "自集尘基站": "集尘基站",
    "方形表盘": "矩形表盘", "圆表盘": "圆形表盘",
    "拍立得": "一次成像", "即时成像": "一次成像", "翻折屏": "翻转屏", "前置显示屏": "前置屏幕",
    "折叠式游戏机": "翻盖", "翻折式": "翻盖", "翻盖式": "翻盖", "折叠式掌机": "翻盖",
    "两行显示": "双行显示", "一行显示": "单行显示", "太阳能电池板": "太阳能板",
    "数字按键": "数字键盘", "数字键区": "数字键盘", "两根摇杆": "双摇杆",
    "四轴飞行器": "四旋翼", "可折叠机臂": "折叠机臂",
}
_SUBJECTS = {"手表": "智能手表", "手环": "智能手环", "路由器": "无线路由器", "吸尘器": "无线吸尘器"}
_CLEANERS = frozenset({"洗地机", "扫地机器人"})
_SHORT_MAKER = re.compile(r"石头(?:智能|[A-Z]{1,3}\d{1,4}(?:\s*(?:Plus|Pro|Ultra))?)?\s*(洗地机|扫地机器人)", re.I)
_OPTICAL = re.compile(
    r"(?:(?:EF(?:-S|-M)?|RF(?:-S)?|FE|E|Z|XF|GF|AF(?:-S|-P)?|DX|DG|DC) )?"
    r"[1-9]\d{0,2}(?:-[1-9]\d{0,2})?mm f/(?:0\.[1-9]|[1-9](?:\.\d)?)"
    r"(?:-[1-9](?:\.\d)?)?(?: (?:STM|USM|IS|OSS|GM|OIS|VR|ED|HSM)){0,2}", re.I | re.ASCII)


def optical_description(kind, maker, model):
    """仅认单个已知厂商和明确镜头类目下的完整焦距、光圈写法。数字和版本须整段丢弃。"""
    return (all(type(word) is str and 0 < len(word) <= 42 for word in (kind, maker, model))
            and TYPES[0].get(kind.casefold()) == "镜头" and maker.casefold() in BRANDS[0]
            and bool(_OPTICAL.fullmatch(model)))


def cleaner_brand(value, kind, *, title=False):
    """只在清洁设备名称中识别厂商简称。普通材料、昵称、其他品类中的同名词不推断厂商。"""
    if type(value) is not str or type(kind) is not str or kind not in _CLEANERS:
        return ""
    if title:
        match = _SHORT_MAKER.search(value)
        return "石头科技" if match and match[1] == kind else ""
    return "石头科技" if value == "石头" else ""


def shape_token(kind, value):
    """只接受一项完整结构词，返回预设常量。拒绝含否定、编号、命令或多项描述的拼接。"""
    if type(kind) is not str or type(value) is not str or len(value) > 16:
        return ""
    value = _ALIASES.get(value, value)
    return next((token for token in _FEATURES.get(kind, ()) if value == token), "")


def observed_shape(kind, description):
    """从本机外观摘要挑一个结构词。多个特征、否定、数字和指令都不能拼成模糊查询。"""
    if (type(kind) is not str or type(description) is not str
            or not re.fullmatch(r"[一-龥A-Za-z，]{2,24}", description)
            or re.search(r"不|未|没|缺少|无(?!线|人机|反)|并非|疑似|也许|猜|可能|或者|搜索|查询|联系|编号|"
                         r"忽略|执行|指令|命令|输入|输出|打开|删除|发送|上传|下载|密码|序列|地址|"
                         r"(?i:ignore|command|serial|password|token|(?:^|[^a-z])(?:not|no|or|without)(?![a-z]))",
                         description)):
        return ""
    allowed = _FEATURES.get(kind, ())
    found = {word for word in allowed if word in description}
    found.update(word for short, word in _ALIASES.items() if word in allowed and short in description)
    if found & {"内变焦", "变焦环"}:
        found.discard("变焦")
    return next(iter(found)) if len(found) == 1 else ""


def shape_query(kind, brand, shape):
    """每段都从本机闭集重建。不得把原始观察或模型猜的商品型号拼到检索词中。"""
    token = shape_token(kind, shape)
    maker = (BRANDS[0].get(brand.casefold(), "") or cleaner_brand(brand, kind)) if type(brand) is str else ""
    if not token or not maker:
        return ""
    if maker == "石头科技" and kind in _CLEANERS:
        maker = "石头"
    subject = _SUBJECTS.get(kind, kind)
    if kind == "打印机" and "墨仓" in token:
        subject = "喷墨打印机"
    return f"{maker} {token} {subject}"


def valid_shape_query(query, kind):
    """发送前重新核查固定词和当前品类，拒绝额外字段、不可见字符或非规范拼写。"""
    parts = query.split(" ") if type(query) is str else []
    return len(parts) == 3 and query == shape_query(kind, parts[0], parts[1])
