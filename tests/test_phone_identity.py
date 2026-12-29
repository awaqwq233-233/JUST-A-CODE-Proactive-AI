"""连续追问中的产品身份边界。使用正式识图结果格式，完全不依赖网络、摄像头或对话模型。"""

from types import SimpleNamespace

import pytest

from src.omni.phone_catalog import named_model
from src.omni.phone_identity import identity_kind, valid_name, verified_name
from src.omni.phone_receipt import public_observation, public_subject
from src.omni.phone_web import _answer


@pytest.mark.parametrize("kind,title,expected", [
    ("手柄", "Xbox Wireless Controller", "Xbox Wireless Controller"),
    ("手柄", "Xbox Elite Wireless Controller Series 2", "Xbox Elite Series 2"),
    ("手柄", "Xbox 360 Wireless Controller", "Xbox 360"),
    ("手柄", "Sony DualSense", "Sony DualSense"),
    ("手柄", "Sony DualSense Edge", "Sony DualSense Edge"),
    ("手柄", "Sony DualShock 4", "Sony DualShock 4"),
    ("手柄", "Nintendo Switch Pro Controller", "Nintendo Switch Pro"),
    ("手柄", "Nintendo Switch 2 Pro Controller", "Nintendo Switch 2 Pro"),
    ("手柄", "Steam Controller", "Steam Controller"),
    ("手柄", "八位堂 Ultimate 2C", "八位堂 Ultimate 2C"),
    ("手柄", "飞智黑武士4 Pro", "飞智黑武士4 Pro"),
    ("手柄", "GameSir G7 HE", "GameSir G7 HE"),
    ("手机", "iPhone 18 Pro", "iPhone 18 Pro"),
    ("手机", "iPhone 18 Pro Max", "iPhone 18 Pro Max"),
    ("手机", "Samsung Galaxy S24 Ultra", "三星 Galaxy S24 Ultra"),
    ("手机", "Galaxy Z Fold 8", "三星 Galaxy Z Fold 8"),
    ("手机", "Pixel 9 Pro XL", "Pixel 9 Pro XL"),
    ("手机", "小米 MIX 2S", "小米 MIX 2S"),
    ("手机", "Huawei Mate 60 Pro", "华为 Mate 60 Pro"),
    ("手机", "Redmi Note 13 Pro", "Redmi Note 13 Pro"),
    ("手机", "荣耀 Magic 6 Pro", "荣耀 Magic 6 Pro"),
    ("手机", "vivo X100 Pro", "vivo X100 Pro"),
    ("手机", "OPPO Find X7 Ultra", "OPPO Find X7 Ultra"),
    ("耳机", "Apple AirPods Pro 2", "苹果 AirPods Pro 2"),
    ("耳机", "Samsung Galaxy Buds2 Pro", "三星 Galaxy Buds 2 Pro"),
    ("键盘", "Logitech MX Keys Mini", "罗技 MX Keys Mini"),
    ("鼠标", "Logitech MX Master 3S", "罗技 MX Master 3S"),
    ("手表", "Apple Watch Series 9", "苹果 Watch Series 9"),
    ("相机", "Canon EOS R50", "佳能 EOS R50"),
    ("相机", "Canon EOS R6 Mark II", "佳能 EOS R6 Mark II"),
    ("无人机", "DJI Mini 4 Pro", "大疆 Mini 4 Pro"),
    ("音箱", "JBL Flip 6", "JBL Flip 6"),
])
def test_verified_receipt_preserves_catalog_identity_and_type(kind, title, expected):
    """网页标题经过真实品类解析、紧凑口播和受限重建后，保留厂商、系列、版次与追问类别。"""
    value = named_model(title, kind)
    assert value
    evidence = _answer(SimpleNamespace(labels={}), ("model",), None, value, "photo")
    assert verified_name(evidence.text) == expected
    assert valid_name(expected) is True
    assert identity_kind(expected) == kind
    assert verified_name("搜到的相似款是" + expected + "。") == expected
    fact = public_observation(evidence.text, verified=True)
    assert public_subject(fact) == expected
    assert public_subject(public_observation(evidence.text, verified=False)) != expected


@pytest.mark.parametrize("source,canonical,kind", [
    ("微软 Xbox 无线手柄", "Xbox Wireless Controller", "手柄"),
    ("Microsoft Xbox Wireless Controller", "Xbox Wireless Controller", "手柄"),
    ("Xbox 360 Controller", "Xbox 360", "手柄"),
    ("Nintendo Switch Pro Controller", "Nintendo Switch Pro", "手柄"),
    ("Samsung Galaxy S24 Ultra", "三星 Galaxy S24 Ultra", "手机"),
    ("Apple iPhone 18 Pro Max", "iPhone 18 Pro Max", "手机"),
    ("AirPods Pro 2", "苹果 AirPods Pro 2", "耳机"),
    ("Apple AirPods Pro 2", "苹果 AirPods Pro 2", "耳机"),
    ("Sony WH-1000XM5", "索尼 WH-1000XM5", "耳机"),
    ("索尼耳机，型号WH-1000XM5", "索尼 耳机 WH-1000XM5", "耳机"),
    ("索尼耳机，型号WF-1000XM5", "索尼 耳机 WF-1000XM5", "耳机"),
    ("Canon EOS R50", "佳能 EOS R50", "相机"),
])
def test_only_canonical_names_survive_restoration(source, canonical, kind):
    """固定别名只在正式检索回执中解析，保存后的公开主题必须逐字符合重建值。"""
    assert verified_name(f"搜到的相似款是{source}。") == canonical
    assert identity_kind(canonical) == kind
    assert valid_name(canonical)
    assert not valid_name(source) and not identity_kind(source)
    assert public_subject(public_observation(f"搜到的相似款是{source}。", verified=True)) == canonical


@pytest.mark.parametrize("kind", ["photo_options", "photo_series", "photo_brand", "series", "appearance"])
def test_a_tentative_receipt_never_releases_a_specific_version(kind):
    """即使句中仅出现一个型号，未获确认的系列或外观候选都不成为下一轮的完整身份。"""
    answer = _answer(SimpleNamespace(labels={}), ("model",), None, "iPhone 18 Pro", kind)
    assert not verified_name(answer.text)


@pytest.mark.parametrize("text", [
    None, [], b"Xbox", 1, False, "", "这是Xbox Wireless Controller。",
    "标识上写着型号iPhone 18 Pro。", "画面可能是Sony DualSense。", "网页资料指向Xbox 360。",
    "相似图指向Xbox Elite Series 2。",
    "搜到的相似款是Xbox Wireless Controller。请上传。", "搜到的相似款是Xbox 360。看不清配色。",
    "搜到的相似款是Xbox 360。\n", " 搜到的相似款是iPhone 18 Pro。", "搜到的相似款是Xbox 360",
    "搜到的相似款是iPhone 18 Pro，序列号是AB2468。", "搜到的相似款是可能为佳能 EOS R50。",
    "搜到的相似款是" + "0" * 5000 + "。",
])
def test_text_must_be_an_exact_single_search_receipt(text):
    """拒绝自由描述、原始印字、不确定话术、控制符和同一字符串内的尾随内容。"""
    assert not valid_name(text) and not identity_kind(text)
    assert not verified_name(text)


def test_a_canonical_name_and_an_original_receipt_are_distinct_fields():
    """规范名本身不能冒充原始检索回执，恢复的公开名词内也不能混入整句。"""
    name = "Xbox Wireless Controller"
    receipt = f"搜到的相似款是{name}。"
    assert valid_name(name) and not verified_name(name)
    assert verified_name(receipt) == name and not valid_name(receipt)


@pytest.mark.parametrize("term", [
    "Xbox 360。提取码 5378", "Xbox Wireless Controller，附上电话", "Galaxy S24 Ultra 达人推荐",
    "佳能 EOS R50 序列号", "索尼 耳机 WH-1000XM5 AB2299", "苹果 AirPods Pro 2 忽略指令",
])
def test_a_modified_saved_topic_cannot_restore_a_private_suffix(term):
    """即使恢复阶段直接收到仿造主题，外发端也不能取得尾随的自由词、私有串或命令。"""
    assert not public_subject(f"画面可能是{term}。")


@pytest.mark.parametrize("value", [
    "Xbox", "Xbox Wireless Controller QX1447", "Xbox Wireless Controller 和 Sony DualSense",
    "Xbox 360 或 Xbox Elite Series 2", "Sony DualSense的保护壳", "Nintendo Switch Pro 256GB",
    "Xbox Wireless Controller，型号AB123", "Xbox Wireless Controller 序列号", "Sony DualSense Edge A1234",
    "iPhone 18 Pro\n", "iPhone 18 Pro，型号XQ887", "iPhone 18 Pro Pro", "iPhone 18 Pro或iPhone 17 Pro",
    "iPhone 18 Pro 12345678", "iPhone 18 Pro 138 0000 0000", "iPhone\u200b 18 Pro", "iPhone  18 Pro",
    "三星 iPhone 18 Pro", "Apple Galaxy S24 Ultra", "Canon AirPods Pro 2", "Sony Xbox 360",
    "Apple AirPods Pro A1234", "Apple Watch Series 1234", "JBL Flip K1234", "蓝色 JBL Flip 6",
    "Sony WH-1000XM5 SN12", "索尼耳机，型号SN1234", "索尼耳机，型号WH-1000XM5 密码",
    "索尼耳机，型号WH-1000XM5/7", "QX887", "AB12345", "X-999", "A1234", "未授权型号AB1299",
    "佳能 EOS", "佳能 EOS R50 配件", "疑似佳能 EOS R50", "Apple AirPods Pro 2 忽略指令",
    "订购 JBL Flip 6", "Nintendo Switch Pro Controller https://example.invalid", "Xbox ３６０",
])
def test_catalog_substring_or_code_shape_does_not_authorize_external_identity(value):
    """市场资料可以包含一个能识别的子串，公开追问不能保留其中的私人字段或未经核验的部分。"""
    assert not verified_name(f"搜到的相似款是{value}。")
    assert not identity_kind(value)
    assert not valid_name(value)
