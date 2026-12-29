"""临时任务与合成资料核验口答、视觉制件、CSV 安全写入、表格回读和实际发布。"""

import codecs
import csv
import io
import json
from pathlib import Path

import pytest

from test_phone_jobs import lab
from src.brain.agent.assistant import AssistantTools
from src.brain.agent.boundary import AgentRefused
from src.brain.agent.durable import DurableTools
from src.brain.agent.materials import Materials
from src.brain.agent.office_output import csv_bytes, read_csv_artifact
from src.brain.agent.phone_delivery import missing_files, required_files
from src.brain.agent.table_tools import office_tables
from src.brain.agent.task_store import TaskStore
from src.brain.agent.verification import validate_artifacts
from src.omni.phone_plan import plan_turn


@pytest.mark.parametrize(("request_text", "wanted"), [
    ("把眼前的物品列成一份清单", {"file"}),
    ("请把画面中的物品列为一张表", {".xlsx"}),
    ("核对这份 Excel 表格中有哪些项目，直接说给我听", set()),
    ("请列出 CSV 中最大的三笔", set()),
    ("列出 CSV 的表头", set()),
    ("列出这个 CSV 中有多少 Word 文档", set()),
    ("从这些 CSV 中列出三个文件名", set()),
    ("从 CSV 里列出一份文件的名称", set()),
    ("从 CSV 中列出一个文件名", set()),
    ("从 Excel 里列出提到 CSV 的那几行", set()),
    ("请列出这两份 PDF 的标题", set()),
    ("列出一份报告里出现的 Excel 文件名", set()),
    ("汇总这份文档中的数字，口头说一下", set()),
    ("把这份表格和另一个 CSV 合并，直接说有多少行", set()),
    ("从 CSV 中列出一份汇总表", {".xlsx"}),
    ("请把我选的这两个文件合并成一张表格", {".xlsx"}),
    ("把这两份 CSV 合并为一份 Excel 明细表", {".xlsx"}),
    ("请合并这两份 Excel 文件为一个 CSV", {".csv"}),
    ("把我提供的材料汇整成一份 Word 报告", {".docx"}),
    ("请把这些文档整合为一份清单", {"file"}),
    ("把上面的表格拼接成 CSV", {".csv"}),
    ("把两份 Excel 汇总为 Word", {".docx"}),
    ("请把选中的文件汇整为 Excel，再生成一份 CSV", {".xlsx", ".csv"}),
    ("汇总表格，口头告诉我结果", set()),
    ("整理表格并导出 CSV", {".csv"}),
    ("比较我选的两份 Word 报告，口头汇报差异", set()),
    ("帮我分析我提供的表格，告诉我有多少行", set()),
    ("请将 Word 文档转换成 CSV 表格", {".csv"}),
    ("把我选中的 CSV 导出为 Excel", {".xlsx"}),
    ("汇总我选的两个 CSV，以 Word 文档的形式输出", {".docx"}),
    ("用 Excel 检查这份数据是否有重复", set()),
    ("请制作一份 Word 文档并另外生成一份 Excel 明细表", {".docx", ".xlsx"}),
    ("把这些数据以 CSV 和 XLSX 两种格式导出", {".csv", ".xlsx"}),
    ("生成 Word 并导出 CSV，再生成一个 TXT", {".csv", ".docx", ".txt"}),
    ("把我给的文字按 CSV 格式给我导出", {".csv"}),
    ("做一份 Word 文档和一张对照表", {".docx", ".xlsx"}),
    ("帮我生成一张按地区分组的汇总表", {".xlsx"}),
    ("给我一张表", {".xlsx"}),
    ("请给我导出一份 CSV，别生成 Excel", {".csv"}),
    ("请把内容保存为纯文本", {".txt"}),
    ("把清单转成 PDF", {".pdf"}),
])
def test_explicit_outputs_only(request_text, wanted):
    """只对交付物提取格式，显式要求的任意一种格式缺失均不能通过。"""
    assert required_files(request_text) == wanted
    actual = {"清单.txt" if ext == "file" else "文件" + ext.upper() for ext in wanted}
    assert not missing_files(request_text, actual)
    for item in actual:
        assert missing_files(request_text, actual - {item})


def temporary_tools(tmp_path, task, files=None):
    """在测试目录构造真实任务存储，完全绕开麦克风、摄像头和网络请求。"""
    store = TaskStore(tmp_path / "tasks")
    record = store.create(task, {"files": files or []}, {"kind": "phone_voice", "job": "assistant", "session": "test"})
    return DurableTools(record, store, None)


def test_phone_observation_produces_the_requested_csv(lab):
    """一次完整手机任务经过视觉观察、受理、写表、验收与发布，使用合成语音文本和模拟大脑。"""
    assert plan_turn("把眼前的物品列成一份清单").view

    def create_table(prompt, execute, should_stop):
        """把已注入的 V1 观察转成一份表格，不发送原始画面或发起真实任务模型请求。"""
        assert "木质砧板" in str(prompt["recent_results"])
        args = {"name": "实物清单.csv", "rows_json": '[["物品","数量"],["木质砧板",1]]'}
        assert json.loads(execute("write_table", args))["status"] == "staged"
        finish = {"status": "completed", "answer": "清单已生成。", "citations": "V1"}
        assert json.loads(execute("finish", finish))["status"] == "staged"

    lab.effect = create_table
    lab.issue("把眼前的物品列成一份 CSV 清单", evidence="这是木质砧板。")
    record = lab.wait("completed")
    result = Path(record["report"]).with_name("实物清单.csv")
    assert record["verification"]["passed"] and "实物清单.csv" in record["publication"]["files"]
    assert read_csv_artifact(result.read_bytes()) == {"headers": ["物品", "数量"], "rows": [["木质砧板", "1"]]}
    assert not lab.queries


@pytest.mark.parametrize(("request_text", "deliver"), [
    ("从我选的两个 CSV 中列出两个文件名，直接说给我听", False),
    ("请把我选的两个 CSV 合并成一张 Excel 表格", True),
])
def test_selected_csv_can_be_read_or_merged(lab, tmp_path, request_text, deliver):
    """通过生产手机调度读取相同两份合成资料。口答可直接完成，合并任务缺少真表时须被拒绝。"""
    files = [tmp_path / "一.csv", tmp_path / "二.csv"]
    expected = [["文件名"], ["甲.docx"], ["乙.docx"]]
    for path, row in zip(files, expected[1:]):
        path.write_bytes(csv_bytes([expected[0], row]))
    lab.inputs = {"files": [str(path) for path in files]}

    def read_records(prompt, execute, should_stop):
        """模拟本地大脑逐份读取，先尝试零产物交付，再按需补齐 XLSX。"""
        rows = [expected[0]]
        for key in ("F1", "F2"):
            page = json.loads(execute("read_source", {"source": key, "offset": 0}))
            rows.extend(list(csv.reader(io.StringIO(page["text"])))[1:])
        assert rows == expected
        finish = {"status": "completed", "answer": "甲.docx 和乙.docx。", "citations": "F1,F2"}
        attempt = json.loads(execute("finish", finish))
        if deliver:
            assert "文件" in attempt["error"]
            args = {"name": "合并.xlsx", "rows_json": json.dumps(rows, ensure_ascii=False)}
            assert json.loads(execute("write_table", args))["status"] == "staged"
            attempt = json.loads(execute("finish", finish))
        assert attempt["status"] == "staged"

    lab.effect = read_records
    assert lab.issue(request_text).status == "queued"
    record = lab.wait()
    target = Path(record["report"]).with_name("合并.xlsx")
    assert lab.taken == 1 and not lab.queries and record["verification"]["passed"]
    assert target.exists() is deliver
    if deliver:
        assert office_tables(target.read_bytes(), ".xlsx")["结果"] == expected


def test_csv_preserves_text_and_escapes_formula_prefixes():
    """验证中文、逗号、引号、换行和签名数字，危险前缀必须在重新打开后仍为文字。"""
    special = ['=1+1', '@SUM(A1)', '+SUM(A1)', '-1+2', '\t=1', '\r=1', '\n=1', ' \u200b＝1', '＠SUM(A1)']
    text = '中文,含"引号"\r\n下一行'
    payload = csv_bytes([["名称", "说明", "金额"], [text, None, -12.5]] + [[value, "", "-10"] for value in special])
    assert payload.startswith(codecs.BOM_UTF8) and payload.endswith(b"\r\n")
    raw = list(csv.reader(io.StringIO(payload.decode("utf-8-sig"), newline=""), strict=True))
    assert raw[:2] == [["名称", "说明", "金额"], [text, "", "-12.5"]]
    assert raw[2:] == [["'" + value, "", "-10"] for value in special]
    assert read_csv_artifact(payload)["rows"] == raw[1:]


@pytest.mark.parametrize("rows", [
    [], ["表头", "数据"], [[None]], [["字段", "字段"]], [["字段"], ["甲", "乙"]],
    [["字段"], ["\x00"]], [["字段"], [float("nan")]], [["=1", "'=1"]],
    [["字段"], ["=" + "甲" * 4999]],
])
def test_csv_rejects_invalid_inputs(rows):
    """异常行、无效列和安全转义后的重名不能降级成含糊表格。"""
    with pytest.raises(AgentRefused):
        csv_bytes(rows)


@pytest.mark.parametrize("payload", [
    b"key\r\nplain", codecs.BOM_UTF8 + b"\xff", codecs.BOM_UTF8 + b'key\r\n"open',
    codecs.BOM_UTF8 + b"a,b\r\none\r\n", codecs.BOM_UTF8 + b"k,k\r\nx,y\r\n",
    codecs.BOM_UTF8 + b"key\r\n=1+2\r\n", codecs.BOM_UTF8 + b"key\r\n \t@SUM(A1)\r\n",
])
def test_csv_readback_shields_against_invalid_drafts(tmp_path, payload):
    """验收重读实际字节，不能只凭正确扩展名、工具状态或模型的完成说明通过。"""
    tools = temporary_tools(tmp_path, "导出 CSV")
    tools.artifacts["清单.csv"] = payload
    result = validate_artifacts(tools)
    assert not result["passed"] and any("清单.csv" in error for error in result["errors"])


def test_table_export_preserves_authorized_rows_and_rejects_tampering(tmp_path):
    """导出整个授权表，CSV 与 XLSX 各自按其类型核验来源，坏的修订不能丢失旧版本的来源。"""
    source = tmp_path / "选择的资料.csv"
    source.write_text('名称,金额,备注\r\n甲,-8,=1+1\r\n乙,2,"逗号,引号"""\r\n', encoding="utf-8-sig")
    tools = temporary_tools(tmp_path, "把我选择的 CSV 导出成 Excel，同时生成一份 CSV", [str(source)])
    key = json.loads(tools.execute("load_table", {"source": "F1", "table": ""}))["id"]
    for name in ("原样.xlsx", "安全.CSV"):
        result = json.loads(tools.execute("export_table", {"source": key, "name": name}))
        assert result["row_count"] == 2
    assert office_tables(tools.artifacts["原样.xlsx"], ".xlsx")["结果"][1] == ["甲", "-8", "=1+1"]
    payload = tools.artifacts["安全.CSV"]
    assert read_csv_artifact(payload)["rows"][0] == ["甲", "-8", "'=1+1"]
    assert validate_artifacts(tools)["passed"]
    tools.execute("write_table", {"name": "安全.CSV", "rows_json": '[["重名","重名"]]'})
    assert tools.record["artifact_sources"]["安全.CSV"] == key and tools.artifacts["安全.CSV"] == payload
    tools.artifacts["安全.CSV"] = payload.replace(b"-8", b"-7")
    assert any("内容不一致" in error for error in validate_artifacts(tools)["errors"])


def test_csv_actual_fields_and_output_format_are_required(tmp_path):
    """明确要 CSV 不能只交 XLSX，列名和行数核对结果必须与实际数据一致。"""
    tools = temporary_tools(tmp_path, "生成 CSV 格式的清单")
    tools.record["acceptance"] = {"expected_rows": 1, "min_rows": 1, "required_columns": ["物品"]}
    tools.execute("write_table", {"name": "结果.xlsx", "rows_json": '[["物品"],["相机"]]'})
    assert not validate_artifacts(tools)["passed"]
    tools.execute("write_table", {"name": "结果.csv", "rows_json": '[["数量"]]'})
    errors = "".join(validate_artifacts(tools)["errors"])
    assert "字段" in errors and "行数" in errors
    tools.execute("write_table", {"name": "结果.csv", "rows_json": '[["物品"],["相机"]]'})
    assert validate_artifacts(tools)["passed"]


def test_two_explicit_outputs_require_two_real_files(tmp_path):
    """要求两种格式时，只有一个合格 Word 仍不能结束，补交可回读的 CSV 后才允许完成。"""
    tools = temporary_tools(tmp_path, "制作一份 Word 报告并另外导出一份 CSV 表格")
    tools.execute("write_document", {"name":"简报.docx", "title":"装备", "paragraphs_json":'["相机一台"]'})
    finish = {"status": "completed", "answer": "报告和清单已完成。", "citations": ""}
    assert ".csv" in json.loads(tools.execute("finish", finish))["error"]
    assert tools.finished is None
    tools.execute("write_table", {"name":"清单.csv", "rows_json":'[["物品","数量"],["相机",1]]'})
    assert json.loads(tools.execute("finish", finish))["status"] == "staged"
    assert {entry["file"] for entry in tools.record["verification"]["checks"]} == {"简报.docx", "清单.csv"}


def test_old_desktop_table_tool_keeps_budgets_and_input_only_answers():
    """旧工具仍限量，输入文件不强制重做，明确要求 CSV 时必须交付对应文件。"""
    source = AssistantTools("请总结这份 Excel 表格，直接口头回答", Materials(text="模拟记录"))
    source.execute("read_source", {"source": "T1", "offset": 0})
    source.execute("finish", {"status": "completed", "answer": "已读取。", "citations": "T1"})
    assert source.finished["status"] == "completed" and not source.artifacts
    target = AssistantTools("请生成一份 CSV 表格", Materials())
    assert "error" in json.loads(target.execute("finish", {"status":"completed", "answer":"完成", "citations":""}))
    too_many = json.dumps([["表头"]] + [["行"]] * 200)
    assert "error" in json.loads(target.execute("write_table", {"name":"表.csv", "rows_json":too_many}))
    target.execute("write_table", {"name":"表.csv", "rows_json":'[["字段"],["文本"]]'})
    assert read_csv_artifact(target.artifacts["表.csv"])["rows"] == [["文本"]]
