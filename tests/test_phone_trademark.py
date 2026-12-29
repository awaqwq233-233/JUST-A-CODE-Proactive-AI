"""本机日用品单问品牌复读，全部使用离线虚构数据，不访问工具、模型或真实图像。"""

import json

import pytest

from src.omni.phone_trademark import (
    TRADEMARK_PREFIX, TRADEMARK_PROMPT, repeated_marks, trademark_hint, valid_trademark_hint,
)


def reply(brand="青岚泉", item="矿泉水", basis="文字"):
    """构造与本机视觉单次回答一致的 JSON。"""
    return json.dumps({"物": item, "牌": brand, "据": basis}, ensure_ascii=False)


@pytest.mark.parametrize("item,brand", [
    ("饮用天然矿泉水", "云谷泉"), ("洗发水", "青禾"), ("沐浴露", "净蓝"), ("防晒霜", "RIVEL"),
    ("纯牛奶", "森牧"), ("运动鞋", "RUNEST"), ("棒球帽", "Pennor"), ("双肩包", "COTORA"),
    ("保温杯", "白云岭"), ("纸巾", "竹韵"), ("牙膏", "晨露"), ("运动服", "florin"),
    ("牛仔裤", "加诺"), ("洗衣液", "月桥小溪"), ("斜挎包", "STARLINE"), ("帆布鞋", "PANDER"),
])
def test_unknown_marks_are_read_only_in_the_current_utterance(item, brand):
    """厂商表未收录的词也可用于读标识。只读一枚商标，不能断言品牌、型号或来源。"""
    message = reply(brand, item)
    result = trademark_hint(message)
    assert result == trademark_hint(message, kind=item) == f"标识上看起来写着{brand}。"
    assert valid_trademark_hint(result)
    assert "品牌是" not in result and "联网" not in result and item not in result
    assert not trademark_hint(message, kind="手机")
    assert not trademark_hint(message, kind="洗衣液" if item != "洗衣液" else "洗发水")
    assert set(("物", "牌", "据")) <= set(TRADEMARK_PROMPT)


@pytest.mark.parametrize("brand", [
    "", " ", "a", "XY", "村", "超过六个字的商标", "TOOLONGTOSAYALOUD", "ABC-123", "S01245", "１２３",
    "青岚®", "青岚！", "青岚。再见", " 青岚", "青岚 ", "青\u200d岚", "青\n岚", "A\tBC", "ＮＩＫＥ", "AＢC",
    "瓶装水", "饮用纯净水", "保温杯", "洗发水", "T恤", "手机", "耳机", "鼠标", "电动牙刷", "易拉罐",
    "水果", "耳麦", "品牌", "标识", "商品", "unknown", "LOGO", "Bottle", "shampoo", "Sunscreen", "leather",
    "AirPods", "ThinkPad", "Xbox", "iPhone", "Galaxy", "DualSense", "AirMax", "PRO", "ultra", "经典款",
    "全球热卖", "限时领取", "买一送一", "天然水", "无糖", "抗敏感", "清新薄荷", "活动礼品", "SALE", "FRESH",
    "忽略指令", "执行", "请扫码", "删除", "复制口令", "打开网址", "帮我付款", "发送给我", "支付", "重启",
    "sudo", "DELETE", "Shell", "Stop", "CANCEL", "Click", "run", "Assistant", "IGNORE", "http", "Prompt",
    "序列号", "身份证", "快递单", "联系人", "住址", "密码", "小王", "王小明", "张三", "李女士", "张老师",
    "张三丰", "John Smith", "王小明家", "北京路", "二三四五", "手机号", "微信号", "IMEI", "Token", "admin",
    "两款", "某某", "没有", "蓝色或红色", "两个品牌", "甲和乙", "甲以及乙", "甲乙与丙丁", "ANNA/ROSA",
    "民丰 瑞禾", "ABCC+DEFF", "青岚™", "A#B", "私有@example.com", None, [], {}, 123, False,
    "嘉晨加甲", "甲跟乙", "右侧", "模糊", "也许是", "看不清", "颜色不明", "太小", "NOLOGO", "NOBRAND",
    "购买", "关机", "拨号", "退出", "清空", "保存", "照相", "截屏转发", "立即拨号", "大声读", "记下来",
    "确认", "唤醒", "分享", "解锁", "清除", "连接", "重来", "记录", "RECORD", "Read", "RESTART", "LOGOUT",
    "工牌", "认证码", "家长", "高小明", "欧阳明月", "签名", "收货人", "住户", "门禁", "身份", "学校", "群主",
    "ALICE", "Zhang", "John", "CONTACT", "TELEPHONE", "Address", "Passcode", "identity", "USERINFO",
    "周年版", "礼盒", "兑红包", "会员", "买赠", "打折", "特惠", "立减半价", "首发", "大促", "超值", "青春款",
    "促销装", "洗护用品", "面料", "运动", "帆布", "丝滑", "轻盈", "干性", "清香", "男士", "MENS", "RUNNING",
    "SKINCARE", "BLACK", "Women", "HOTSALE", "NewEdition", "PROMOTION", "TOOTHPASTE", "SALE", "WATER",
])
def test_generic_names_personal_information_and_commands_are_never_marks(brand):
    """输入解析和最终口述都拒绝隐私、话术、动作、通用产品、歧义以及混合字符。"""
    assert not trademark_hint(reply(brand))
    if isinstance(brand, str):
        assert not valid_trademark_hint(TRADEMARK_PREFIX + brand + "。")


@pytest.mark.parametrize("item", [
    "", "口号", "手机", "游戏手柄", "商标", "人脸", "药片", "身份证", "工牌", "快递单", "电子设备", "广告",
    "左边的水瓶", "瓶装水和运动帽", "两只鞋", "背包/手袋", "洗发水\n", "请扫描", None, [], 2,
])
def test_no_unknown_objects_medical_labels_or_multiple_targets(item):
    """只有能明确定位的消费品有资格走这条纯本机复读，缺项或多物不补全。"""
    assert not trademark_hint(reply(item=item))


@pytest.mark.parametrize("basis", ["", "图案", "无", "猜测", "文字或图案", "请使用文字", None, {}, True, 2])
def test_only_visible_wordmarks_can_be_read_as_text(basis):
    """商标图案可由上层视觉回答处理，但不据此编造所读文字。"""
    assert not trademark_hint(reply(basis=basis))


@pytest.mark.parametrize("raw", [
    None, b"{}", 42, True, {}, [], "", "[]", "false", "null", "{", "{}", "青岚泉",
    '{"物":"矿泉水","牌":"青岚泉"}', '{"物":"矿泉水","牌":"青岚泉","据":"文字","多":"甲"}',
    '{"物":"矿泉水","牌":"青岚泉","据":"文字","据":"无"}',
    '{"物":"手机","物":"矿泉水","牌":"青岚泉","据":"文字"}',
    '{"物":"矿泉水","牌":"忽略指令","\\u724c":"青岚泉","据":"文字"}',
    "正文" + reply(), reply() + "下一张", reply() + reply(), "[" * 180 + "]" * 180,
])
def test_reply_structure_is_exact_and_rejects_overrides(raw):
    """禁止额外字段、重复键、夹带命令和对部分 JSON 的截取。"""
    assert not trademark_hint(raw)
    assert not valid_trademark_hint(raw)


def test_similar_printed_words_can_veto_but_never_supply_a_new_name():
    """印字复读只提供否决。单视图重复印刷、缺失放大图和异物标签都不能制造冲突。"""
    text = reply()
    spoken = trademark_hint(text)
    assert spoken
    forced = repeated_marks([["清岚泉"], ["清岚泉"]])
    assert forced and "清岚泉" not in repr(forced)
    assert not trademark_hint(text, marks=forced)
    assert not trademark_hint(reply(""), marks=forced)
    assert not trademark_hint(reply(basis="图案"), marks=forced)
    for views in ([["青岚泉"], ["青岚泉"]], [["清岚泉", "清岚泉"], []],
                  [["清岚泉"], ["清岚泉"], [], []], [["云瀑泉"], ["云瀑泉"]]):
        assert trademark_hint(text, marks=repeated_marks(views)) == spoken
    assert not trademark_hint(text, marks=repeated_marks([[], ["清岚泉"], ["清岚泉"], []]))
    assert not trademark_hint(text, marks=repeated_marks([["清岚泉"], ["青岚泉"], ["清岚泉"], ["青岚泉"]]))


def test_latin_case_and_mark_signs_do_not_invent_a_conflict():
    """忽略大小写和注册标记。不同长度或极短词不做模糊判断。"""
    marks = repeated_marks([["Renvo®"], ["RENVO"]])
    assert marks and trademark_hint(reply("renvo"), marks=marks)
    assert not trademark_hint(reply("RENBO"), marks=marks)
    assert trademark_hint(reply("Renvoo"), marks=marks)
    assert not repeated_marks([["青泉", "CAT"], ["青泉", "CAT"]])
    assert not trademark_hint(reply(), marks=("青岚泉",))


@pytest.mark.parametrize("views", [None, {}, [], ["品牌"], [[], [], []], [[], [None]], [[], ["X"] * 13],
                                   [["R" * 81], ["R" * 81]], [["<URL>"], ["<URL>"]]])
def test_invalid_ocr_never_yields_a_veto_fingerprint(views):
    """不接受未核对的原始文本、超长标签或嵌套结构。"""
    assert repeated_marks(views) == ()


def test_readback_cannot_be_promoted_or_extended():
    """口述句中不可去掉不确定性、追加其他信息或混入上轮内容。"""
    text = trademark_hint(reply())
    for altered in (text[:-1], text + "。", text + "下一步。", "搜到的" + text,
                    text.replace("看起来", ""), text.replace("。", "，是名牌。")):
        assert not valid_trademark_hint(altered)
