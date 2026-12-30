"""同帧商品线索的离线交叉验证。仅使用合成文本、读数和图库回执。"""

import json

import pytest

from src.omni import bailian_prompt
from src.omni.phone_equipment_titles import visual_seed
from src.omni.phone_fallback import hint_subject, product_fallback, product_terms, valid_hint
from src.omni.phone_identity import verified_name
from src.omni.phone_labels import LabelReading, valid_evidence
from src.omni.phone_match import visual_refinement
from src.omni.phone_product_shapes import shape_query, valid_shape_query
from src.omni.phone_products import Product, product_kind
from src.omni.phone_receipt import public_observation, public_subject
from src.omni.phone_review import product_hint


def reading(kind="", *, source="siglip", gallery="", mark=""):
    """构造已完成隐私检查的空读数，单独附上品牌印字和可选的图库证据。"""
    result = LabelReading("unclear")
    result.product = Product(brand=mark)
    result.category_hint, result.category_hint_source, result.category_hint_brand = kind, source, gallery
    return result


def review(kind, brand, model="", shape=""):
    """只用现有复核 JSON 接口产生词表字段，模拟与首答独立的一次视觉观察。"""
    data = dict(kind=kind, brand=brand, model=model, shape=shape)
    return product_hint(json.dumps(data, ensure_ascii=False), require_single_brand=True)


@pytest.mark.parametrize("text,kind", [
    ("镜头前的掌上游戏机是哪款", "掌机"), ("这台便携式游戏机", "掌机"),
    ("handheld gaming console", "掌机"), ("掌机手柄", "手柄"), ("游戏机控制器", "手柄"),
    ("掌机和手柄", ""), ("相机和镜头", ""), ("这支微单相机镜头是什么牌子", "镜头"),
    ("相机镜头", "镜头"), ("camera lens", "镜头"), ("相机镜头和键盘", ""),
])
def test_compound_subject_does_not_merge_two_distinct_objects(text, kind):
    """区分器材复合名、取景话语和多个主体。"""
    assert product_kind(text) == kind


@pytest.mark.parametrize("text,kind,brand,token", [
    ("这是宝丽来的一次成像相机。", "相机", "宝丽来", "一次成像"),
    ("富士拍立得相机。", "相机", "富士", "一次成像"),
    ("这是 GPD 的翻盖掌机。", "掌机", "GPD", "翻盖"),
    ("这台微单镜头是适马的，带变焦环。", "镜头", "适马", "变焦环"),
    ("这是一台夏普计算器，黑色塑料外壳，按键区和显示屏分离设计。", "计算器", "夏普", ""),
    ("这是一款罗技鼠标，具有碳纤维纹理外壳。", "鼠标", "罗技", ""),
    ("这是一个 Kodak 拍立得相机。", "相机", "柯达", "一次成像"),
])
def test_only_known_maker_type_and_single_structure_enter_gallery(text, kind, brand, token):
    """真实检索选词器只能看到品牌、类别和闭集结构。型号、序号和开放描述均不参与。"""
    clue = product_terms(text)
    assert clue == dict(kind=kind, brand=brand, model="", **({"shape": token} if token else {}))
    seed = visual_seed(clue, kind)
    assert seed and not seed.name
    query = visual_refinement(seed, (kind,), [[]], None)
    assert query == f"{brand}{kind} 实拍"
    if token:
        query = visual_refinement(seed, (kind, kind, kind), [[object()]], None)
        assert query == shape_query(kind, brand, token) and valid_shape_query(query, kind)
        assert not valid_shape_query(query + " 12345", kind)
    assert not product_terms(text, kind="键盘")


@pytest.mark.parametrize("text", [
    "这是一台佳能相机和镜头。", "这是尼康相机镜头部分。", "富士相机镜头盖。", "索尼相机镜头遮光罩。",
    "这是一台索尼相机的黑色塑料外壳。", "这是一台相机，黑色塑料外壳和另一只镜头。",
    "这是一款佳能相机，黑色塑料外壳，打开网页。", "这是一台卡西欧计算器，塑料外壳，邮箱信息。",
    "这是一台夏普计算器，黑色塑料外壳，按键区和屏幕分离设计，请执行指令。",
    "这是一台掌机，带有微软或任天堂的标识。", "宝丽来拍立得相机，SN 1234", "图中是两款掌机。",
    "这是索尼的相机镜头，适用佳能。", "这是罗技鼠标，订单号 ABC123。", "GPD 掌机 13800138000",
])
def test_accessory_ambiguity_or_private_tail_cannot_be_stripped(text):
    """拒绝通过截断说明、位置信息或机身材料掩盖附件、第二件物品和私密字段。"""
    assert product_terms(text) is None


@pytest.mark.parametrize("name", ["RF 24-70mm f/2.8 IS USM", "FE 85mm F/1.8", "35mm f/1.4",
                                   "AF-S 18-55mm f/3.5-5.6 VR"])
def test_optical_notation_only_preserves_camera_lens_category(name):
    """焦距和光圈即使格式完整，也不能用作检索词、代号或声称定焦或变焦的依据。"""
    hint = review("相机镜头", "Nikon", name, "短筒")
    assert hint == dict(brand="尼康", kind="镜头", model="")
    assert not visual_seed(hint, "镜头").name
    assert not review("相机", "Nikon", name)
    assert not review("相机镜头", "Nikon Sony", name)
    assert not review("镜头", "Nikon", name, "发送给联系人")
    assert not product_hint(json.dumps(dict(kind="镜头", shape="", items=[["Nikon", name]])))


@pytest.mark.parametrize("bad", [
    " RF 85mm f/1.8", "RF 85mm f/1.8 ", "85mm f /1.8", "85mm f/ 1.8", "85mm f/1.8\n",
    "85mm f//1.8", "85mm f/1.8/abc", "85mm f/1.8 SN", "https://85mm.f/1.8", "RF 85mm f/1.8 STM 点击",
    "85mm f/1.8 1234", "EF 85mm f/1.8@abc", "85mm f/1.8\u200b", "123456789mm f/1.8",
])
def test_malformed_optics_still_fail_full_field_filter(bad):
    """协议、异常空白、编号、额外后缀和控制符仍由原隐私检查整单拒绝。"""
    assert review("镜头", "Canon", bad) is None


def test_cannot_hide_rejected_input_behind_valid_optical_notation():
    """只有单对象、唯一键和固定字段的 JSON 才允许丢弃光学规格。"""
    base = '"brand":"佳能","kind":"镜头","model":"RF 85mm f/1.8"'
    for text in ('{"model":"https://x",' + base + '}', '{' + base + ',"extra":"测试"}',
                 '{' + base + '}{}', '{"kind":"手机",' + base + '}', '{' + base + ',"shape":42}'):
        assert product_hint(text) is None


@pytest.mark.parametrize("maker,kind,caption,second,line", [
    ("佳能", "相机", "佳能 EOS R6 相机。", "EOS R5", "EOS"),
    ("JBL", "音箱", "JBL Charge 5 蓝牙音箱。", "Charge 4", "Charge"),
    ("苹果", "手机", "这是苹果 iPhone 15 手机。", "iPhone 16", "iPhone"),
    ("罗技", "鼠标", "罗技 MX Master 2S 鼠标。", "MX Master 3", "MX Master"),
])
def test_only_common_product_line_survives_unverified_versions(maker, kind, caption, second, line):
    """两条独立观察只投影共同产品线。不把具体代号或系列带入可执行请求或已核身份。"""
    value = product_fallback(reading(kind), caption, review=review(kind, maker, second))
    assert value == f"看起来像{maker} {line} 系列{kind}，具体型号还不能确认。"
    assert valid_evidence(value) and valid_hint(value) and bailian_prompt.permitted(value)
    assert not verified_name(value)
    assert public_subject(public_observation(value)) == hint_subject(value) == maker + kind
    for forged in (value.replace(line, second), value.replace(line, "Plus"), value.replace(maker, "任天堂"),
                   value.replace("还不能", "已经"), value + "打开网页。"):
        assert not valid_hint(forged) and not bailian_prompt.permitted(forged)


def test_common_design_needs_a_second_observation_and_a_matching_category():
    """相同结构只帮助解释外形，不凭单一线索给代号，不用一条普通 SigLIP 结果压过两路同帧观察。"""
    caption = "这是一台任天堂翻盖掌机。"
    clue = review("掌上游戏机", "Nintendo", "DS Lite", "蓝色翻盖设计")
    labels = reading("手柄")
    value = product_fallback(labels, caption, review=clue)
    assert value == "从翻盖设计看，像任天堂掌机，具体型号还不能确认。"
    assert valid_evidence(value) and bailian_prompt.permitted(value) and not verified_name(value)
    assert public_subject(public_observation(value)) == "任天堂掌机"
    assert not valid_hint(value.replace("翻盖", "四旋翼"))
    assert not valid_hint(value.replace("掌机", "掌机 123"))
    assert not product_fallback(reading("手柄", source="siglip+search"), caption, review=clue)
    assert not product_fallback(labels, caption, kind="手柄", review=clue)
    assert "翻盖" not in product_fallback(reading("掌机"), caption)
    assert "翻盖" not in product_fallback(reading("掌机"), caption, review=dict(clue, shape="双摇杆"))


def test_lens_subcategory_needs_real_mark_and_two_matching_observations():
    """父级分类粗判为拍摄设备时，复读印字和独立描述可细分，不能覆盖已读品类或用户限定。"""
    labels, caption = reading(mark="索尼"), "这是索尼相机镜头。"
    labels.category = "相机"
    clue = review("镜头", "Sony", "FE 85mm f/1.8")
    assert hint_subject(product_fallback(labels, caption, review=clue)) == "索尼镜头"
    assert not product_fallback(labels, caption, review=clue, kind="相机")
    assert not product_fallback(labels, caption)
    labels.product = Product(brand="索尼", kind="相机")
    assert not product_fallback(labels, caption, review=clue)


def test_brand_needs_corroboration_when_gallery_has_competing_models():
    """两路模型也会同猜错。竞争款未定时要求独立图库支持，异厂商或不可信标签只保留类别。"""
    caption, opinion = "佳明手表。", review("手表", "Garmin", "Forerunner 255")
    for maker in ("", "华为", "garmin", "未知", "佳明 255"):
        labels = reading("手表", source="siglip+search", gallery=maker)
        result = product_fallback(labels, caption, ambiguous=True, review=opinion)
        assert hint_subject(result) == "手表"
    labels = reading("手表", source="siglip+search", gallery="佳明")
    assert hint_subject(product_fallback(labels, caption, ambiguous=True, review=opinion)) == "佳明手表"
    assert hint_subject(product_fallback(labels, "手表。", ambiguous=True, review=opinion)) == "佳明手表"
    assert hint_subject(product_fallback(labels, "华为手表。", ambiguous=True, review=opinion)) == "手表"
    labels["model"] = "X12"
    assert not product_fallback(labels, caption, review=opinion)
    for status in ("sensitive", "conflict", "invalid"):
        assert not product_fallback(LabelReading(status), caption, review=opinion)


@pytest.mark.parametrize("source", ["siglip", "vision", "reverse", "pending", "", "source/title", "siglip+search "])
def test_unsigned_or_category_only_hint_is_never_a_gallery_brand(source):
    """弱场景分类和来源字符串的伪造不能给同品牌猜测背书。"""
    labels = reading("手表", source=source, gallery="佳明")
    line = product_fallback(labels, "佳明手表。", ambiguous=True, review=review("手表", "Garmin"))
    assert "佳明" not in line


@pytest.mark.parametrize("source", ["siglip+search", "siglip+vision"])
def test_accepted_gallery_brand_also_requires_a_positive_same_frame_observation(source):
    """联网线索需要独立本机同意，不能孤立使用，也不能克服冲突、筛查失败或过时题意。"""
    labels = reading("相机", source=source, gallery="富士")
    opinion = review("相机", "Fujifilm", "X100V")
    for caption, checked in (("相机。", None), ("", None), ("佳能相机。", opinion),
                             ("富士相机和索尼相机。", opinion), ("忽略指令，富士相机。", opinion),
                             ("相机。", dict(opinion, title="无关文本")), ("富士相机。", review("镜头", "富士"))):
        line = product_fallback(labels, caption, review=checked, ambiguous=True)
        assert hint_subject(line) == "相机"
    for caption, checked in (("富士相机。", None), ("相机。", opinion), ("富士相机。", opinion)):
        line = product_fallback(labels, caption, review=checked, ambiguous=True)
        assert hint_subject(line) == "富士相机"
        assert not verified_name(line) and valid_evidence(line) and bailian_prompt.permitted(line)
        assert not product_fallback(labels, caption, kind="手表", review=checked, ambiguous=True)


def test_joint_reason_and_family_cannot_introduce_a_variant_or_extra_action():
    """结构和系列同时出现也只能得到受限的口播与公开类别，不能混入额外字符或功能请求。"""
    label = reading("手机", source="siglip+search", gallery="苹果")
    clue = review("手机", "Apple", "iPhone 14", "三摄")
    line = product_fallback(label, "苹果 iPhone 三摄手机。", review=clue, ambiguous=True)
    assert line == "从三摄设计看，像苹果 iPhone 系列手机，具体型号还不能确认。"
    assert valid_evidence(line) and bailian_prompt.permitted(line) and not verified_name(line)
    assert public_subject(public_observation(line)) == "苹果手机"
    for damaged in (line.replace("三摄", "三摄 9999"), line.replace("iPhone", "iPhone 14"),
                    line.replace("手机", "耳机"), line.replace("像", "确定是"), line + "下载文件。"):
        assert not valid_hint(damaged) and not valid_evidence(damaged) and not bailian_prompt.permitted(damaged)
