"""无字产品图的离线粗筛词表。这里只选要检索的公开图集，不能提供型号证据。"""

from .phone_products import BRANDS, matches


# 只列产品类别、外形和产品线，不枚举任何一代的商品编号。候选版本来自本轮的公开索引。
EQUIPMENT = (
    ("耳机", "索尼头戴降噪耳机", "Sony noise cancelling headphones"),
    ("耳机", "Bose 头戴耳机", "Bose QuietComfort headphones"),
    ("耳机", "森海塞尔耳机", "Sennheiser studio headphones"),
    ("耳机", "苹果头戴耳机", "Apple AirPods Max"),
    ("耳机", "Beats 耳机", "Beats headphones"),
    ("耳机", "JBL 耳机", "JBL headphones"),
    ("耳机", "铁三角耳机", "Audio Technica headphones"),
    ("耳机", "苹果 AirPods 耳机", "Apple AirPods"),
    ("耳机", "华为 FreeBuds 耳机", "Huawei Freebuds"),
    ("耳机", "三星 Galaxy Buds 耳机", "Samsung Galaxy Buds"),
    ("耳机", "索尼真无线耳机", "Sony WF wireless earbuds"),
    ("耳机", "骨传导耳机", "bone conduction headset"),
    ("鼠标", "罗技 MX Master 鼠标", "Logitech MX Master ergonomic mouse"),
    ("鼠标", "罗技游戏鼠标", "Logitech gaming mouse"),
    ("鼠标", "雷蛇游戏鼠标", "Razer gaming mouse"),
    ("鼠标", "罗技轨迹球鼠标", "Logitech trackball mouse"),
    ("鼠标", "微软鼠标", "Microsoft Surface mouse"),
    ("鼠标", "苹果无线鼠标", "Apple Magic Mouse"),
    ("鼠标", "罗技 MX Anywhere 鼠标", "Logitech MX Anywhere mouse"),
    ("鼠标", "赛睿游戏鼠标", "SteelSeries gaming mouse"),
    ("鼠标", "垂直鼠标", "vertical ergonomic mouse"),
    ("鼠标", "无线办公鼠标", "wireless office mouse"),
    ("相机", "佳能 EOS 相机", "Canon EOS camera"),
    ("相机", "尼康单反相机", "Nikon digital SLR camera"),
    ("相机", "尼康微单相机", "Nikon mirrorless camera"),
    ("相机", "索尼微单相机", "Sony mirrorless camera"),
    ("相机", "富士数码相机", "Fujifilm compact camera"),
    ("相机", "徕卡相机", "Leica camera"),
    ("相机", "松下 Lumix 相机", "Panasonic Lumix camera"),
    ("相机", "奥林巴斯相机", "Olympus camera"),
    ("相机", "理光 GR 相机", "Ricoh GR camera"),
    ("相机", "GoPro Hero 运动相机", "GoPro Hero action camera"),
    ("相机", "大疆 Osmo Action 相机", "DJI Osmo Action camera"),
    ("相机", "影石全景相机", "Insta360 camera"),
    ("相机", "拍立得相机", "instant camera"),
    ("镜头", "相机镜头", "single camera lens"),
    ("无人机", "航拍无人机", "quadcopter drone"),
    ("无人机", "折叠无人机", "small folded drone"),
    ("无人机", "大疆 Mini 无人机", "DJI Mini drone"),
    ("无人机", "大疆 Mavic 无人机", "DJI Mavic drone"),
    ("无人机", "大疆 Air 无人机", "DJI Air drone"),
    ("无人机", "大疆穿越机", "DJI Avata drone"),
    ("无人机", "大疆航拍无人机", "DJI drone with camera gimbal"),
    ("麦克风", "USB 电容麦克风", "USB condenser microphone on stand"),
    ("麦克风", "Blue Yeti 麦克风", "Blue Yeti microphone"),
    ("麦克风", "罗德麦克风", "Rode microphone"),
    ("麦克风", "舒尔麦克风", "Shure microphone"),
    ("麦克风", "HyperX 麦克风", "HyperX microphone"),
    ("麦克风", "雷蛇麦克风", "Razer microphone"),
    ("麦克风", "大疆无线麦克风", "DJI wireless microphone"),
    ("音箱", "便携音箱", "portable wireless Bluetooth speaker"),
    ("音箱", "JBL 蓝牙音箱", "JBL portable bluetooth speaker"),
    ("音箱", "索尼蓝牙音箱", "Sony wireless speaker"),
    ("音箱", "Bose 音箱", "Bose speaker"),
    ("音箱", "马歇尔音箱", "Marshall speaker"),
    ("音箱", "智能音箱", "smart speaker"),
    ("音箱", "苹果 HomePod 音箱", "Apple Homepod"),
    ("键盘", "无线键盘", "wireless keyboard"),
    ("键盘", "罗技 MX Keys 键盘", "Logitech MX Keys keyboard"),
    ("键盘", "苹果键盘", "Apple Magic keyboard"),
    ("键盘", "Keychron 机械键盘", "Keychron mechanical keyboard"),
    ("键盘", "Cherry 机械键盘", "Cherry keyboard"),
    ("键盘", "雷蛇机械键盘", "Razer keyboard"),
    ("键盘", "罗技键盘", "Logitech keyboard"),
    ("手表", "苹果智能手表", "Apple Watch"),
    ("手表", "卡西欧手表", "Casio digital watch"),
    ("手表", "佳明手表", "Garmin sports watch"),
    ("手表", "华为手表", "Huawei smart watch"),
    ("手环", "运动手环", "fitness tracker band"),
    ("笔记本电脑", "苹果笔记本电脑", "Apple MacBook"),
    ("笔记本电脑", "联想 ThinkPad 笔记本电脑", "Lenovo ThinkPad laptop"),
    ("平板", "苹果平板电脑", "Apple iPad"),
    ("摄像头", "电脑摄像头", "webcam"),
    ("路由器", "无线路由器", "wireless router"),
    ("充电宝", "移动电源", "power bank"),
    ("存储卡", "存储卡", "SD memory card"),
    ("硬盘", "固态硬盘", "solid state drive"),
    ("电池", "电池", "battery"),
    ("显卡", "独立显卡", "computer graphics card"),
    ("显示器", "电脑显示器", "computer monitor"),
    ("打印机", "打印机", "computer printer"),
    ("投影仪", "家用投影仪", "projector"),
    ("电视机", "电视机", "television"),
    ("吹风机", "吹风机", "hair dryer"),
    ("吹风机", "戴森吹风机", "Dyson hair dryer"),
    ("剃须刀", "电动剃须刀", "electric shaver"),
    ("电动牙刷", "电动牙刷", "electric toothbrush"),
    ("咖啡机", "意式咖啡机", "espresso machine"),
    ("咖啡机", "胶囊咖啡机", "capsule coffee maker"),
    ("吸尘器", "无线吸尘器", "cordless handheld vacuum cleaner"),
    ("吸尘器", "戴森吸尘器", "Dyson vacuum cleaner"),
    ("扫地机器人", "扫地机器人", "robot vacuum cleaner"),
    ("洗地机", "洗地机", "wet dry floor cleaner"),
    ("空气净化器", "空气净化器", "air purifier"),
    ("空气炸锅", "空气炸锅", "air fryer"),
    ("电钻", "充电电钻", "cordless power drill"),
    ("电动螺丝刀", "电动螺丝刀", "electric screwdriver"),
    ("计算器", "科学计算器", "scientific calculator"),
    # 负例只能压低无关的相似度，不能产生外发检索词。
    ("", "", "plant or flower"), ("", "", "pet or animal"), ("", "", "food or drink"),
    ("", "", "bottle or cup"), ("", "", "toy"), ("", "", "bag, shoe or clothing"),
    ("", "", "book or paper"), ("", "", "furniture"), ("", "", "landscape or building"),
)

# 品牌词只从固定图集取得。实拍和商品页背景不同，可分别比较，不增加三页上限。
_BRANDED = frozenset(term for _, term, _ in EQUIPMENT if term and matches(BRANDS, term))
PHOTO_TERMS = frozenset(term + " 实拍" for term in _BRANDED)


def equipment_queries(ranked):
    """主体形态优先。与大类相近的厂商词用于找实拍参考图，保留一个竞争图集。"""
    if not ranked:
        return ()
    best = ranked[0][1]
    terms = [term for term, score in ranked if score >= max(.085, best - .04)]
    branded = next((term for term, score in ranked if score >= max(.10, best - .02)
                    and term in _BRANDED), "")
    if not branded:
        return tuple(terms[:3])
    # 最高分若只是类别、且多家厂商外形都相近，优先测试不同品牌，避免三页里两页重复同家。
    choices = {}
    for term, score in ranked:
        if term in _BRANDED and score >= max(.10, best - .02):
            choices.setdefault(frozenset(matches(BRANDS, term)), term)
    if ranked[0][0] not in _BRANDED and len(choices) >= 3:
        return tuple(choices.values())[:3]
    rival = next((term for term in terms if term != branded), "")
    return tuple(filter(None, (branded, rival, branded + " 实拍")))
