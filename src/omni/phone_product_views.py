"""单件设备的外形与用途细分。仅在本轮图库选择阶段使用，不产生型号或厂商证据。"""

from .phone_products import BRANDS


# 家用摄像头、电脑摄像头等会共用类别名。保留用途词，避免检索被另一类常见外观占满。
_SHAPES = {
    "键盘": (("游戏键盘", "gaming keyboard"), ("机械键盘", "mechanical keyboard"),
           ("无线办公键盘", "wireless office keyboard"), ("便携折叠键盘", "folding keyboard")),
    "打印机": (("激光打印机", "laser printer"), ("喷墨打印机", "inkjet printer"),
            ("照片打印机", "photo printer"), ("多功能打印机", "multifunction printer")),
    "摄像头": (("电脑摄像头", "webcam"), ("家用监控摄像头", "home surveillance camera"),
            ("户外监控摄像头", "outdoor security camera"), ("云台摄像头", "pan tilt camera")),
    "吸尘器": (("无线吸尘器", "cordless stick vacuum cleaner"), ("桶式吸尘器", "industrial vacuum cleaner"),
            ("车载吸尘器", "handheld car vacuum cleaner")),
    "显卡": (("双风扇显卡", "graphics card with two fans"), ("三风扇显卡", "graphics card with three fans")),
    "路由器": (("无线路由器", "wireless router"), ("企业路由器", "rack mount router"),
            ("分布式路由器", "mesh wifi router")),
    "硬盘": (("固态硬盘", "solid state drive"), ("机械硬盘", "hard disk drive"),
           ("移动硬盘", "external hard drive"), ("M.2 固态硬盘", "M.2 NVMe SSD")),
    "剃须刀": (("旋转式剃须刀", "rotary shaver"), ("往复式剃须刀", "foil shaver")),
    "镜头": (("长焦镜头", "telephoto lens"), ("定焦镜头", "prime lens"), ("变焦镜头", "zoom lens")),
    "投影仪": (("家用投影仪", "home theater projector"), ("便携投影仪", "portable projector")),
    "显示器": (("曲面显示器", "curved monitor"), ("电竞显示器", "gaming monitor"),
            ("办公显示器", "desktop monitor")),
}

# 同一品类下的多家厂商相互竞争。只有通用词和厂商名，不放商品代号或外部标题。
_MAKERS = {
    "键盘": ("mechanical keyboard", "logitech razer microsoft dell hp cherry keychron steelseries corsair rapoo lenovo"),
    "打印机": ("printer", "canon hp brother epson lenovo pantum samsung ricoh"),
    "摄像头": ("security camera", "hikvision dahua ezviz tp-link xiaomi nest"),
    "吸尘器": ("cordless vacuum cleaner", "dyson philips xiaomi dreame lg samsung bosch midea"),
    "显卡": ("graphics card", "nvidia amd asus msi gigabyte"),
    "路由器": ("wifi router", "tp-link tenda netgear xiaomi huawei d-link asus"),
    "硬盘": ("ssd", "samsung sandisk kingston seagate"),
    "剃须刀": ("electric shaver", "philips panasonic braun xiaomi"),
    "镜头": ("camera lens", "canon nikon sony sigma tamron leica fujifilm"),
    "投影仪": ("projector", "benq epson xgimi sony nec xiaomi"),
    "显示器": ("computer monitor", "samsung lg dell asus lenovo benq aoc viewsonic"),
    "手环": ("fitness tracker", "fitbit huawei xiaomi honor garmin samsung"),
    "平板": ("tablet computer", "apple samsung huawei lenovo xiaomi microsoft"),
    "笔记本电脑": ("laptop", "apple dell hp asus lenovo acer msi huawei"),
    "充电宝": ("power bank", "anker xiaomi huawei samsung philips"),
    "电视机": ("television", "lg samsung sony tcl hisense xiaomi"),
    "吹风机": ("hair dryer", "dyson philips panasonic xiaomi dreame"),
    "洗地机": ("wet dry floor cleaner", "tineco dreame roborock bissell dyson"),
    "扫地机器人": ("robot vacuum cleaner", "ecovacs roborock dreame xiaomi samsung"),
    "空气净化器": ("air purifier", "dyson philips xiaomi panasonic midea"),
    "空气炸锅": ("air fryer", "philips midea xiaomi panasonic"),
}


def _prompts(kind):
    """只为指定品类建立用途词和固定厂商词。输出分别用于检索和本机编码。"""
    subject, makers = _MAKERS[kind]
    for query, title in _SHAPES.get(kind, ((kind, subject),)):
        yield query, title, ""
    for alias in makers.split():
        brand = BRANDS[0][alias]
        yield brand + kind, f"{alias} {subject}", brand


PRODUCT_VIEWS = {kind: tuple(_prompts(kind)) for kind in _MAKERS}
PRODUCT_TERMS = frozenset(query for group in PRODUCT_VIEWS.values() for query, _, _ in group)


def select_views(kind, queries, scores):
    """优先看用途图库，同时检索外形接近的不同厂商。只返回固定词，仍受每轮三页限制。"""
    options = PRODUCT_VIEWS.get(kind, ())
    if not options or len(scores) != len(options):
        return queries
    order = sorted(range(len(options)), key=scores.__getitem__, reverse=True)
    shapes = [i for i in order if not options[i][2] and scores[i] >= .085]
    if not shapes:
        return queries
    best = scores[shapes[0]]
    makers = [options[i][0] for i in order if options[i][2] and scores[i] >= max(.10, best - .018,
                                                                                 scores[order[0]] - .025)]
    related = [options[i][0] for i in shapes[1:] if scores[i] >= best - .012]
    terms = (options[shapes[0]][0], *makers[:2], *related[:1], *queries)
    return tuple(dict.fromkeys(terms))[:3]
