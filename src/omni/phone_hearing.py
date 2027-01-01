"""在完整的本机读数请求中确认一次近音。首遍的指令、字段和数值不允许被复听补写。"""

import re
import unicodedata

# 只检查一个已出现在本机限定词或读数中的近音。不改动请求动词、对象归属、数字、品牌和网络查询。
_PART = re.compile(r"本[积鸡](?=的?(?:电池|电量|内存|磁盘|系统|硬盘|开机|处理器|cpu))|"
                   r"(?<=内存)[站战]用|(?<=处理器)[站战]用|(?<=cpu)[站战]用|"
                   r"(?<=本机)(?:点持|电持|点池)|(?<=电脑)(?:点持|电持|点池)")
_HOST = re.compile(r"本机|电脑|计算机|笔记本|mac")
_UNSAFE = re.compile(r"\d\s+\d|[<>…\x00-\x1f]|[“”‘’「」『』`\x22]")


def _plain(text):
    """只去除分词空格和句末标点。保留小数点、断句、否定、顺序和全部数字。"""
    if not isinstance(text, str) or not 6 <= len(text) <= 100 or _UNSAFE.search(text):
        return ""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text).lower()).rstrip("。!?")


def proposed_reading(first, *, overlap):
    """把近音候选送回完整只读解析，不能从相机、掌机、手机或普通讨论中创造设备授权。"""
    from .phone_plan import plan_turn
    plain = _plain(first)
    match = _PART.search(plain)
    if not match or _PART.search(plain, match.end()):
        return ""
    word = "本机" if match[0].startswith("本") else "占用" if match[0].endswith("用") else "电池"
    candidate = plain[:match.start()] + word + plain[match.end():]
    if not _HOST.search(candidate):
        return ""
    plan = plan_turn(candidate)
    if (not plan or plan.kind != "system" or overlap and plan.background
            or not set(plan.scope) <= {"battery", "battery_full", "cpu", "memory", "disk", "boot", "os_version"}):
        return ""
    return candidate


def confirms_reading(candidate, second):
    """复听必须保留原问全部条件，且有标点的真实转写也要签出同类、同字段、同交付方式。"""
    from .phone_plan import plan_turn
    if not candidate or _plain(second) != candidate:
        return False
    expected, heard = plan_turn(candidate), plan_turn(second)
    return bool(expected and heard and expected.kind == heard.kind == "system"
                and expected.scope == heard.scope and expected.background == heard.background)


_QUANTITY = re.compile(
    r"(?:本机|(?:这台)?(?:电脑|笔记本|计算机|mac))的?(?:内存|磁盘|硬盘|电池|电量)"
    r"(?:现在|目前)?(?:还有|剩下|还剩下?|是|剩余|可用|有)?多少(?:空间|可用空间|电|电量|g|gb)?[啊呢呀]?")


def quantity_question(first):
    """开头听成插拔时，后文必须独立构成一条询问本机余量的完整问题，不得产生新请求。"""
    from .phone_plan import plan_turn
    text = _plain(first)
    if not text.startswith("插一下") or not _QUANTITY.fullmatch(text[3:]):
        return ""
    plan = plan_turn(text[3:])
    if (not plan or plan.background or plan.kind != "system"
            or plan.scope not in {("memory",), ("disk",), ("battery",)}):
        return ""
    return text[3:]


def same_quantity_question(question, independent, second):
    """两份复听都须明确听到查询，且问题正文和首遍完全相同，不把条件、方法或记录权限带入。"""
    from .phone_plan import plan_turn
    if (not _QUANTITY.fullmatch(question) or _plain(independent) != "查一下" + question
            or _plain(second) != _plain(independent)):
        return False
    asked, heard = plan_turn(question), plan_turn(second)
    return bool(asked and heard and asked.kind == heard.kind == "system"
                and asked.scope == heard.scope and not asked.background and not heard.background)
