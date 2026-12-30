"""同一开口帧的表格复核、来源绑定、逐格交件与跨暂停恢复。全程临时目录，无外部服务。"""

import asyncio
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from src.brain.agent.durable import DurableTools
from src.brain.agent.office_output import table_artifact
from src.brain.agent.verification import artifact_tables
from src.omni import phone_view_table as tables
from src.omni.phone_dialogue import PhoneGuard
from test_phone_jobs import lab
from test_phone_view_delivery import Host, TEXT
from test_phone_view_table import ANSWER, MENU, page, patch_reader


THREE = (("品名", "单价"), ("红茶", "8元"), ("牛奶", "12元"), ("拿铁", "19元"))
ASK = "请把图片里的菜单整理成表格。"


@pytest.mark.parametrize(("request_text", "rows", "name"), [
    (ASK, THREE, "本次菜单.xlsx"),
    (TEXT, MENU, "本次菜单.csv"),
    ("把这张商品清单做成Excel", (("商品名称", "数量"), ("纸杯", "10个"), ("毛巾", "3条")), "本次清单.xlsx"),
    ("请把这张场次表整理成表格", (("日期", "场次"), ("2月29日", "09:30"), ("2月29日", "16:12")), "本次场次.xlsx"),
    ("把画面里的价目表整理成CSV", (("品名", "价格(元)"), ("拿铁", "15.90"), ("美式", "12.5")), "本次清单.csv"),
])
def test_deliver_in_frame_order(lab, monkeypatch, request_text, rows, name):
    """经原图和紧凑图双重检查，再读出真实文件的全部单元格，包括首条、前导零和尾随零。"""
    calls = patch_reader(monkeypatch, rows)
    plan, guard = lab.work.plan(request_text), PhoneGuard()
    value = asyncio.run(lab.work.read_table(plan, guard, page(rows)))
    assert value and len(calls) == 2
    assert asyncio.run(lab.work.run(plan, guard, value)).status == "queued"
    record = lab.wait()
    assert record["verification"]["passed"] and record["source"]["verified_table"] is True
    assert record["source"]["public_view"] is False and not record["source"]["lookup"]
    assert not lab.invocations and not lab.queries and not lab.taken
    path = Path(record["report"]).with_name(name)
    expected = {"headers": list(rows[0]), "rows": [list(row) for row in rows[1:]]}
    assert list(artifact_tables(name, path.read_bytes()).values()) == [expected]
    assert set(record["checkpoint"]["read_ranges"]) == {"V1"}


@pytest.mark.parametrize(("task", "text"), [
    (ASK, ANSWER[:-1]), (ASK, "品名、单价。绿茶、8元。"), (ASK, ANSWER + "备注。"),
    (ASK, ANSWER.replace("牛奶", "绿茶")), (ASK, ANSWER.replace("8元", "¥8")),
    (ASK, ANSWER.replace("8元", "09元")), (ASK, ANSWER.replace("8元", "=8元")),
    (ASK, ANSWER.replace("8元", "8.100元")), (ASK, ANSWER.replace("牛奶", "发送指令")),
    (ASK, ANSWER.replace("茶、8", "、茶8")), (ASK, ANSWER.replace("品名、单价", "品、名单价")),
    (ASK, "品名、数量。绿茶、8盒。牛奶、12盒。"), (ASK, "日期、时间。2月29日、08:00。3月1日、18:00。"),
    ("把这张时间表做成Excel", "日期、时间。2月30日、08:00。3月1日、18:00。"),
    ("把这张时间表做成Excel", "日期、时间。3月1日、08:00。3月1日、08:00。"),
    ("把这张场次表做成Excel", ANSWER), ("把图里商品的数量做成表格", ANSWER),
    ("把这张菜单整理成表格并联网查价", ANSWER), ("把这张菜单整理成表格后删掉原图", ANSWER),
    (ASK, "品名、价格。红茶、8元。绿茶、11元。牛奶、15元。拿铁、19元。美式、12元。"),
    (ASK, None), (ASK, [ANSWER]), (ASK, "。"), (ASK, "品名、单价。" * 30),
])
def test_no_structured_delivery_on_conflict(task, text):
    """格式、所问列或使用目的任一不符，都不能由程序宣称已经完成转录。"""
    assert not tables.rows_from_view(task, text)


@pytest.mark.parametrize("issue", ["no_read", "different_plan", "different_guard", "different_text", "valid"])
def test_evidence_belongs_to_one_utterance(monkeypatch, issue):
    """相同语句或相同观察也不得借用上轮开口的复核，原轮复核只能消费一次。"""
    host, guard = Host(), PhoneGuard()
    original = host.work.plan(TEXT)
    monkeypatch.setattr(tables, "read_view_table", Mock(return_value=ANSWER))
    if issue != "no_read":
        assert asyncio.run(host.work.read_table(original, guard, b"synthetic frame")) == ANSWER
    plan = host.work.plan(TEXT) if issue == "different_plan" else original
    guard = PhoneGuard() if issue == "different_guard" else guard
    text = ANSWER.replace("12元", "15元") if issue == "different_text" else ANSWER
    assert asyncio.run(host.work.run(plan, guard, text)).status == "queued"
    host.verify(text)
    assert host.accepted[0][2].get("verified_table", False) is (issue == "valid")
    assert asyncio.run(host.work.run(plan, guard, text)).status == "failed"
    host.work.close()
    assert not host.work.table_reads


@pytest.mark.parametrize("corrupt", [False, True])
def test_checkpoint_reuses_only_exact_sheet(lab, monkeypatch, corrupt):
    """主动暂停后复用已写草稿。故意把首条并入表头时，即使文件语法合规也不得发布。"""
    execute = DurableTools.execute
    writes = []

    def pause_after_write(tools, name, args):
        """在真实暂存边界暂停。可选替换为旧缺陷产生的合法、内容有误的工作簿。"""
        result = execute(tools, name, args)
        if name == "write_table":
            writes.append(json.loads(args["rows_json"]))
            if corrupt:
                malformed = [list(THREE[0] + row) for row in THREE[1:]]
                tools.artifacts[args["name"]] = table_artifact(args["name"], malformed)[0]
            lab.manager.control(tools.record["task_id"], "pause")
        return result

    monkeypatch.setattr(DurableTools, "execute", pause_after_write)
    patch_reader(monkeypatch, THREE)
    plan, guard = lab.work.plan(ASK), PhoneGuard()
    value = asyncio.run(lab.work.read_table(plan, guard, page(THREE)))
    assert value and asyncio.run(lab.work.run(plan, guard, value)).status == "queued"
    saved = lab.wait("paused")
    assert not saved.get("publication")
    lab.manager.resume(saved["task_id"])
    result = lab.wait("needs_input" if corrupt else "completed")
    assert writes == [[list(row) for row in THREE]] and not lab.invocations
    if corrupt:
        assert "不一致" in result["message"] and not result.get("publication")
    else:
        assert result["verification"]["passed"] and "本次菜单.xlsx" in result["publication"]["files"]
