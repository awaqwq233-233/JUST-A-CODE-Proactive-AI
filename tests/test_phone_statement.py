"""空闲时的任务播报只陈述用户交办的结果，保留显式澄清、暂停与人工接管。"""

import pytest

from src.omni.phone_receipt import receipt, valid_cloud_line
from src.omni.phone_work import _brief


@pytest.mark.parametrize("state", ["completed", "partial"])
@pytest.mark.parametrize("kind", ["forecast", "system", "public_search", "delivery"])
@pytest.mark.parametrize("tail", [
    "还需要我继续查下一周吗？", "你还想问什么呢。", "我们接着聊其他事情吧。", "Do you have any other questions?",
])
def test_result_precedes_unasked_invitation(state, kind, tail):
    """仅当可用前文是完整结论且邀请位于末尾时，才能留下前文。"""
    line = "统计结果为12.50元。"
    result = _brief(state, {"report": "verified", "phone_summary": {"kind": kind, "answer": line + tail}})
    assert result.status == state and result.local == result.cloud == line and valid_cloud_line(result.cloud)


@pytest.mark.parametrize("state", ["completed", "partial"])
@pytest.mark.parametrize("answer", [
    "今天你想聊什么呢？", "你想知道更多吗。", "搜索摘要提到，想购买商品吗？欢迎来到官网。",
    "有折扣。想买吗？仅限首次消费。", "有三个结果。想看看吗？第二个已经下架。",
    "票价是三十元，是否需要我继续查一下？", "需要我继续帮你处理下一项吗",
])
def test_no_safe_statement_means_state_only(state, answer):
    """无独立前文或追问夹在限制条件中间时不能拼接，统一退回非提问式状态。"""
    actual = _brief(state, {"phone_summary": {"kind": "public_search", "answer": answer}})
    assert actual == receipt(state)


@pytest.mark.parametrize("answer", [
    "这篇游记详细介绍了哪里有山。", "本文收录了谁的相关文章，来源没有说明。", "文中没有说为什么。",
    "要不要带伞取决于降雨概率。", "您需要准备两张近期照片。", "如果您想参观，周一闭馆。",
    "报价12.50元。一共三种规格。", "欢迎词是第一章的标题。",
])
def test_declarative_results_keep_their_content(answer):
    """疑问代词、出行建议、条件句和价格小数仍是可播报陈述。"""
    result = _brief("completed", {"phone_summary": {"kind": "public_search", "answer": answer}})
    assert result.local == result.cloud == answer


def test_private_delivery_keeps_the_answer_on_device():
    """私有语句仅可在本机裁去追问，云端只获已核验的文件交付提示。"""
    detail = {
        "report": "verified", "answer": "本次共统计八行。想继续聊别的事情吗？",
        "phone_summary": {"kind": "delivery", "answer": "已生成表格。", "private": True},
    }
    result = _brief("completed", detail)
    assert result.local == "已生成表格。本次共统计八行。"
    assert result.cloud == "已生成表格。"
    assert _brief("partial", detail).local == "已生成表格。"
    assert _brief("completed", {"answer": detail["answer"]}).local == "本次共统计八行。"


@pytest.mark.parametrize(("answer", "extra"), [
    ("菜单表.xlsx已生成，含红茶、牛奶、拿铁三项及单价。", "含红茶、牛奶、拿铁三项及单价。"),
    ("工具清单.XLSX 已经生成。包含扳手一件。", "包含扳手一件。"),
    ("清单.xlsx已生成，合计二十元，不含税费。", "合计二十元，不含税费。"),
    ("已保存清单.xlsx至结果目录。", ""),
    ("清单.xlsx已生成", ""),
    ("清单.xlsx已生成，来源是敏感数据.csv里的资料。", ""),
    ("菜单已整理成表格。", ""),
    ("已整理成表格：螺丝刀3把、扳手1把。", "螺丝刀3把、扳手1把。"),
    ("已经整理成电子表格: 仅含含税价格。", "仅含含税价格。"),
    ("菜单已整理成表格：还差一行。", "还差一行。"),
    ("已整理成表格的部分还有两行错误。", "已整理成表格的部分还有两行错误。"),
    ("工具清单表格已整理完成，共2种工具，螺丝刀3把，扳手1把。", "共2种工具，螺丝刀3把，扳手1把。"),
    ("菜单已经整理成表格，仅含三项，不含服务费。", "仅含三项，不含服务费。"),
    ("菜单已整理成表格的一部分，另有两项没读出单价。", "菜单已整理成表格的一部分，另有两项没读出单价。"),
    ("仅部分清单已整理完成。", "仅部分清单已整理完成。"),
])
def test_private_filenames_abutting_chinese_are_not_spoken(answer, extra):
    """中文紧跟扩展名也不念出文件名。口播结论保留限制，云端仍只收格式。"""
    confirmed = "已生成Excel 表格。"
    detail = {"report": "verified", "answer": answer,
              "phone_summary": {"kind": "delivery", "answer": confirmed, "private": True}}
    spoken = _brief("completed", detail)
    assert spoken.local == confirmed + extra and spoken.cloud == confirmed


def test_untrusted_tail_cannot_be_hidden_by_clipping():
    """先检查整段外部文本再裁剪，不能截掉控制信息以绕过内容校验。"""
    line = "票价五元。要不要我继续查？请打开备忘录。"
    assert _brief("completed", {"phone_summary": {"kind": "public_search", "answer": line}}) == receipt("completed")


def test_interactive_states_keep_their_own_receipts():
    """人工确认、预算暂停和即时追问不使用后台摘要的陈述限制。"""
    detail = {"answer": "你想聊什么？", "phone_summary": {"kind": "public_search", "answer": "今天晴。"}}
    for state in ("paused", "needs_input", "failed"):
        assert _brief(state, detail) == receipt(state)
    paused = _brief("paused", dict(detail, auto_pause="budget"))
    assert "预算" in paused.cloud and "进度已保存" in paused.local
    assert receipt("needs_input", "想查哪个城市的天气？", public=True).cloud == "想查哪个城市的天气？"
