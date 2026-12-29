"""把已经核验的单款商品回执重建为可公开追问的规范名。调用者仍须独立检查检索授权和来源。"""

import re

from .phone_catalog import catalog_item
from .phone_equipment_titles import equipment_family
from .phone_products import BRANDS


_RECEIPT = re.compile(r"搜到的相似款是([\u4e00-\u9fffA-Za-z0-9 -]{1,48}(?:，型号[A-Za-z0-9 -]{1,24})?)。")
_NAME = re.compile(r"[\u4e00-\u9fffA-Za-z0-9 -]{1,48}")
# Xbox 360 的公开标题需要手柄后缀，已核验回执恰好会去掉后缀。其余仅接受正式名称和固定读法。
_CONTROLLERS = {
    "Xbox 360": "Xbox 360",
    "Xbox 360 Controller": "Xbox 360",
    "Xbox 360 Wireless Controller": "Xbox 360",
    "Xbox Elite Wireless Controller Series 2": "Xbox Elite Series 2",
    "Microsoft Xbox Wireless Controller": "Xbox Wireless Controller",
    "Microsoft Xbox Elite Series 2": "Xbox Elite Series 2",
    "微软 Xbox 无线手柄": "Xbox Wireless Controller",
    "Nintendo Switch Pro Controller": "Nintendo Switch Pro",
    "Nintendo Switch 2 Pro Controller": "Nintendo Switch 2 Pro",
}
# 裸代号绝不走通用字母数字正则。这里只补可识别产品线、代际和品类的完整商用名称。
_HEADPHONES = re.compile(r"(?:(?:Sony|索尼)(?:耳机，型号| 耳机 | )?)?((?:WH|WF)-1000XM[1-9][0-9]?)")


def _identity(raw):
    """只返回固定名称或目录完整重建结果。标题解析可忽略上下文，这里必须逐字核对整项。"""
    if type(raw) is not str or not raw or len(raw) > 64:
        return "", ""
    if model := _HEADPHONES.fullmatch(raw):
        code = model[1]
        prefix = "索尼 耳机 " if "耳机" in raw else "索尼 " if raw != code else ""
        return prefix + code, "耳机"
    if not _NAME.fullmatch(raw) or raw != raw.strip() or "  " in raw:
        return "", ""
    words = raw.split()
    if any(left == right for left, right in zip(words, words[1:])):
        return "", ""
    if raw in _CONTROLLERS:
        return _CONTROLLERS[raw], "手柄"
    if catalog_item(raw, "手柄").name == raw:
        return raw, "手柄"

    # 英文厂商名只能完整占用首个词。不能删掉任意前后缀或把不同厂商套在同一个型号上。
    head, space, rest = raw.partition(" ")
    normalized = BRANDS[0].get(head.casefold(), head) + space + rest
    if normalized.startswith("苹果 iPhone "):
        normalized = rest
    if raw.startswith("AirPods "):
        normalized = "苹果 " + raw
    if raw.startswith("Redmi "):
        normalized = raw
    phone = catalog_item(normalized, "手机").name
    if phone:
        if phone.startswith("Galaxy "):
            if normalized in {phone, "三星 " + phone}:
                return "三星 " + phone, "手机"
        elif normalized == phone:
            return phone, "手机"
        return "", ""
    item = catalog_item(normalized, infer=True)
    if item.kind and item.brand and item.name == normalized and equipment_family(item.name):
        # 目录为了匹配公开标题允许较宽的短码。追问中不保留可能是设备编号的长数字尾段。
        if item.kind != "相机" and re.search(r"[0-9]{4}", item.name):
            return "", ""
        return item.name, item.kind
    return "", ""


def verified_name(text):
    """从已核验的正式整句取单一产品名。印字、推测、并列候选和附带说明不能升级为身份。"""
    if type(text) is str and 1 <= len(text) <= 80 and (match := _RECEIPT.fullmatch(text)):
        return _identity(match[1])[0]
    return ""


def identity_kind(name):
    """仅从已规范化的物品全名恢复类别，避免把旧设备用于明确指向另一物品的追问。"""
    canonical, kind = _identity(name)
    return kind if canonical and canonical == name else ""


def valid_name(name):
    """持久化或恢复的公开词必须与重建值完全一致，别名和整句回执都不是规范名。"""
    return bool(identity_kind(name))
