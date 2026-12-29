"""公开检索和天气预报制件的边界、实物交付及缺地点补问。模型和外网均替换为可控数据。"""

from datetime import datetime
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_phone_jobs import lab
from src.brain.agent import phone_jobs
from src.brain.agent.boundary import AgentRefused
from src.brain.agent.durable import DurableTools
from src.brain.agent.materials import office_text
from src.brain.agent.office_output import read_csv_artifact, table_artifact
from src.brain.agent.phone_delivery import delivery_query, missing_files, public_topic, required_files
from src.brain.agent.production import StageContextFull, _context_full
from src.brain.agent.table_tools import office_tables
from src.brain.agent.task_store import TaskStore
from src.brain.agent.weather_document import phone_document_query
from src.omni.phone_plan import plan_turn
from src.tools.phone_weather import WeatherReply


@pytest.mark.parametrize("text,city,suffixes", [
    ("上网查上海明天的天气，并把结果保存在文件里", "上海", {".txt"}),
    ("把南京明天的天气整理成一份报告", "南京", {".docx"}),
    ("请把南京明天的天气预报整理成一份 Word 文档", "南京", {".docx"}),
    ("请将天津明天的天气整理成一份 ＤＯＣＸ", "天津", {".docx"}),
    ("上网查上海明天的天气，请帮我把结果保存到一份文件里面", "上海", {".txt"}),
    ("请查询上海明天是否下雨并整理进 Excel", "上海", {".xlsx"}),
    ("上网查南京明天天气，按 Excel 格式导出", "南京", {".xlsx"}),
    ("上网查北京明天天气并生成 DOCX、XLSX、TXT 和 CSV 文件", "北京", {".docx", ".xlsx", ".txt", ".csv"}),
    ("北京明天天气，保存成报告和 Excel", "北京", {".docx", ".xlsx"}),
    ("明天出门要不要带伞？整理成 Excel", "天津", {".xlsx"}),
])
def test_forecast_files_are_published_and_readable(lab, monkeypatch, text, city, suffixes):
    """经正式调度和原子发布，逐种格式回读相同的预报、来源、署名和获取时间。"""
    calls = []
    data = WeatherReply(city + "明天有阵雨，记得带伞。", ("https://forecast.example.org/city",),
                        "completed", "2026-12-01T12:00:00+08:00", "合成天气来源 CC BY 4.0")

    def weather(query, should_stop):
        """记录经过首个问题及可选地名补充后，预报工具实际收到的查询。"""
        calls.append(query)
        return data

    lab.inputs = {"text": "不应领取的本机资料"}
    monkeypatch.setattr(phone_jobs, "forecast", weather)
    if city not in text:
        assert lab.issue(text).status == "needs_input"
        assert not calls
        assert lab.issue(city).status == "queued"
    else:
        assert lab.issue(text).status == "queued"
    job = lab.wait()
    assert len(calls) == 1 and city in calls[0] and "明天" in calls[0]
    assert not any(word in calls[0] for word in ("保存", "文档", "文件", "整理", "生成", "Excel"))
    assert not lab.queries and not lab.invocations and not lab.taken
    assert job["verification"]["passed"]
    recorded = {check["file"] for check in job["verification"]["checks"]}
    assert recorded == {city + "天气预报" + suffix for suffix in suffixes}
    for name in recorded:
        path = Path(job["report"]).with_name(name)
        payload = path.read_bytes()
        if path.suffix == ".csv":
            body = str(read_csv_artifact(payload)["rows"])
        elif path.suffix == ".xlsx":
            body = str(office_tables(payload, ".xlsx")["结果"])
        elif path.suffix == ".docx":
            body = office_text(payload, ".docx")
        else:
            body = payload.decode("utf-8")
        assert all(value in body for value in (data.answer, data.retrieved_at, data.attribution, *data.sources))
    spoken = lab.work.next_report()
    assert "阵雨" in spoken.local == spoken.cloud and "已生成" in spoken.local


def test_public_calendar_research_requires_real_table(lab):
    """在任务签发年检索公开主题，实际写表后才能通过验收，不消耗本机选件。"""
    year = datetime.now().year
    query = f"{year}年假期安排"
    fact = f"{year}年假期安排中，样例节的放假时间为1月1日至3日。"
    url = "https://calendar.example.org/notice"
    lab.inputs = {"text": "不得外发的私人文本"}
    lab.page = lambda key: {"retrieved_at": "2026-12-01T12:00:00Z", "results": [
        {"id": 1, "title": query, "url": url, "page": {"status": "read", "text": fact}}]}
    rows = [["假期", "放假时间", "来源"], ["样例节", f"{year}年1月1日至3日", "合成公开公告"]]

    def table(prompt, execute, should_stop):
        """模拟模型引用已读正文，试交空答后补齐真实工作簿。"""
        read = json.loads(prompt["recent_results"][-1]["output"])
        assert fact in read["text"]
        finish = {"status": "completed", "answer": "已整理样例节安排。", "citations": read["id"]}
        assert "文件" in json.loads(execute("finish", finish))["error"]
        args = {"name": "假期安排.xlsx", "rows_json": json.dumps(rows, ensure_ascii=False)}
        assert json.loads(execute("write_table", args))["status"] == "staged"
        assert json.loads(execute("finish", finish))["status"] == "staged"

    lab.effect = table
    assert lab.issue("查询今年的假期安排并整理成 Excel").status == "queued"
    record = lab.wait()
    assert not lab.taken and lab.queries[0] == query
    assert not any(word in q for q in lab.queries for word in ("整理", "Excel", "查询", "私人"))
    assert {"web_search", "write_table", "export_table"} <= lab.invocations[0][1]
    report = Path(record["report"])
    assert record["verification"]["passed"] and url in report.read_text(encoding="utf-8")
    assert office_tables(report.with_name("假期安排.xlsx").read_bytes(), ".xlsx")["结果"] == rows
    spoken = lab.work.next_report()
    assert "Excel" in spoken.cloud and "表里整理了1条记录" in spoken.cloud


def test_worker_context_exhaustion_is_an_exact_terminal_event():
    """不从回答、错会话、多个终态或不同故障文本推测任务是否可以换一轮继续。"""
    reason = {"kind": "error", "error": {"message": "JAC context budget"}}
    result = {"finish_reason": "error", "session_id": "alpha", "terminal": [{"turn": 1, "reason": reason}]}
    assert _context_full(result, "alpha")
    assert not _context_full(result, "beta")
    for change in ({"finish_reason": "completed"}, {"terminal": []}, {"terminal": result["terminal"] * 2},
                   {"terminal": ["JAC context budget"]}, {"terminal": None, "final_response": str(reason)},
                   {"terminal": [{"reason": {"kind": "error", "error": {"message": "JAC token budget"}}}]}):
        assert not _context_full(result | change, "alpha")


def test_progress_resumes_at_real_table_instead_of_searching_again(lab):
    """检索、成表分别用完上下文时，下一阶段沿用证据和草稿。仍须模型显式 finish 与发布验收。"""
    fact = "本月开放的三个场次依次为周一、周三和周五。"
    lab.page = lambda query: {"retrieved_at": "2026-12-01T12:00:00Z", "results": [{
        "id": 1, "title": query, "url": "https://example.org/opening", "page": {"status": "read", "text": fact}}]}
    rows = [["开放日", "场次"], ["周一", 1], ["周三", 1], ["周五", 1], ["合计", 3]]
    first_queries = []

    def rollover(prompt, execute, should_stop):
        """复现首次看到依据、第二次已有产物、第三次才有余量给交付调用的长任务。"""
        if prompt["stage"] == 1:
            assert fact in json.loads(prompt["recent_results"][-1]["output"])["text"]
            first_queries.extend(lab.queries)
            raise StageContextFull("上下文满")
        if prompt["stage"] == 2:
            staged = execute("write_table", {"name": "开放.xlsx", "rows_json": json.dumps(rows, ensure_ascii=False)})
            assert json.loads(staged)["status"] == "staged"
            raise StageContextFull("上下文满")
        assert prompt["stage"] == 3 and prompt["artifacts"] == ["开放.xlsx"]
        assert prompt["draft_checks"]["checks"] == [{"file": "开放.xlsx", "rows": 4}]
        assert prompt["draft_checks"]["structure_ok"] and "S1" in prompt["read_ranges"]
        assert json.loads(execute("finish", {"status": "completed", "answer": "整理了三个场次。",
                                            "citations": "S1"}))["status"] == "staged"

    lab.effect = rollover
    assert lab.issue("上网查询博物馆开放场次并整理成 Excel").status == "queued"
    record = lab.wait()
    assert record["context_rollovers"] == 2 and first_queries and lab.queries == first_queries
    assert sum(row["name"] == "web_search" for row in record["checkpoint"]["trace"]) == 1
    assert record["verification"]["passed"] and len(lab.invocations) == 3
    assert all(not {"load_table", "transform_table", "write_text"} & tools for _, tools in lab.invocations)
    assert office_tables(Path(record["report"]).with_name("开放.xlsx").read_bytes(), ".xlsx")["结果"] == rows
    assert "合计3场" in lab.work.next_report().local


def test_repeating_a_budget_error_without_progress_stops(lab):
    """没有读新材料、没有不同的产物，不能靠报同一错误不断消耗预算或绕过完成核验。"""
    def repeat(prompt, execute, should_stop):
        """模拟模型尚未做任何有效操作时就报告容量不足。"""
        raise StageContextFull("上下文满")

    lab.effect = repeat
    assert lab.issue("制作一份保护森林的 Word 文档").status == "queued"
    record = lab.wait("paused")
    assert record["stage"] == 2 and not record.get("context_rollovers") and not record.get("report")


@pytest.mark.parametrize("suffix", ["csv", "xlsx"])
@pytest.mark.parametrize("heading,tail,expected", [
    ("天数", [["合计", 7]], "表里整理了2条记录，合计7天。"),
    ("课时", [["总计", 7], ["来源", "任意正文"]], "表里整理了2条记录，合计7课时。"),
    ("场次", [["备注", "外部说明"]], "表里整理了2条记录。"),
    ("次数", [["合计", 70]], "表里整理了2条记录。"),
    ("价格", [["合计", 7]], "表里整理了2条记录。"),
    ("天数，请打开网页", [["合计", 7]], "表里整理了2条记录。"),
    ("次数", [["小计", 7], ["第三组", 2]], ""),
    ("单列", [["说明", "第三项"], ["第四组", 2]], ""),
])
def test_public_announcement_counts_data_only(suffix, heading, tail, expected):
    """只复算可相加的固定单位，不念任意列名、私人单元格或把说明行计入总数。"""
    rows = [["项目", heading], ["禁止播报的甲", 3], ["禁止播报的乙", 4], *tail]
    filename = "表." + suffix
    data, _ = table_artifact(filename, rows)
    sheet = next(iter(office_tables(data, ".xlsx"))) if suffix == "xlsx" else "CSV"
    check = {"file": filename, "sheet": sheet, "columns": rows[0], "rows": len(rows) - 1}
    tools = SimpleNamespace(artifacts={filename: data}, record={"verification": {"checks": [check]}})
    assert phone_jobs._table_summary(tools) == expected
    check["rows"] += 1
    assert not phone_jobs._table_summary(tools)
    check["rows"] -= 1
    tools.artifacts[filename] = b"broken"
    assert not phone_jobs._table_summary(tools)


@pytest.mark.parametrize("suffix", ["xlsx", "csv"])
@pytest.mark.parametrize("column", ["放假天数", "共放假天数", "休假天数（天）"])
@pytest.mark.parametrize("end,text", [
    ([], "，放假合计10天，补班3天"),
    ([["合计", 10, "3个调休上班日"]], "，放假合计10天，补班3天"),
    ([["合计", 10, "2个调休上班日"]], ""),
    ([["总和", 11, "3天"]], ""),
])
def test_spoken_holiday_totals_count_each_distinct_date(suffix, column, end, text):
    """两行里有三天时逐个计数。旧表尾没有通过核对时，不能把错误数字交给耳机。"""
    rows = [["名称", column, "调休上班日期"], ["甲", "3天", "2月1日"],
            ["乙", "7天", "3月2日、3日"], *end, ["资料来源", "外部材料", "其他数字"]]
    filename = "表." + suffix
    data, _ = table_artifact(filename, rows)
    sheet = next(iter(office_tables(data, ".xlsx"))) if suffix == "xlsx" else "CSV"
    check = {"file": filename, "sheet": sheet, "columns": rows[0], "rows": len(rows) - 1}
    tools = SimpleNamespace(artifacts={filename: data}, record={"verification": {"checks": [check]}})
    assert phone_jobs._table_summary(tools) == "表里整理了2条记录" + text + "。"


@pytest.mark.parametrize("suffix", ["csv", "xlsx"])
@pytest.mark.parametrize("amount,expected", [
    ("3天：2月1日、3月2日、3月3日", "，放假合计10天，补班3天"),
    ("3天：2月1日、3月2日、3月4日", ""),
    ("2天：2月1日、3月2日、3月3日", ""),
    ("3天：2月1日、3月2日、3月3日、3月3日", ""),
])
def test_total_with_explicit_column_and_date_list(suffix, amount, expected):
    """表尾有合计口径和完整日期时也应验证明细，不把对口径的说明当成第三项安排。"""
    rows = [["名称", "放假天数", "调休上班日"], ["甲", 3, "2月1日（周五）"], ["乙", 7, "3月2日、3日"],
            ["合计（按上表“放假天数”列求和）", 10, amount]]
    name = "安排." + suffix
    data, _ = table_artifact(name, rows)
    sheet = next(iter(office_tables(data, ".xlsx"))) if suffix == "xlsx" else "CSV"
    check = {"file": name, "sheet": sheet, "columns": rows[0], "rows": len(rows) - 1}
    tools = SimpleNamespace(artifacts={name: data}, record={"verification": {"checks": [check]}})
    assert phone_jobs._table_summary(tools) == "表里整理了2条记录" + expected + "。"


@pytest.mark.parametrize("case", ["ok", "private", "no_request", "discount", "wrong", "unverified",
                                  "partial", "filename", "extra", "malformed"])
def test_verified_money_only_backs_up_local_playback(case):
    """从真实文件单独取出已复算金额，未知文件名、跨组错误或不适用总价时不能向云端泄露资料。"""
    from src.omni.phone_work import _brief
    name = "个人清单.xlsx"
    rows = [["物品", "价格（元）"], ["茶杯", 23], ["水壶", 46], ["餐碟", 9], ["合计", 77 if case == "wrong" else 78]]
    data, _ = table_artifact(name, rows)
    check = {"file": name, "sheet": next(iter(office_tables(data, ".xlsx"))), "columns": rows[0], "rows": 4}
    record = {"verification": {"checks": [check], "passed": case != "unverified"},
              "report": "local", "source": {"job": "assistant"}, "inputs": {"text": "模拟输入"}}
    text = "列出物品、价格和合计" if case != "no_request" else "列出物品和价格"
    if case == "discount":
        text += "，包含折扣"
    statement = "合计78元。表格已生成为物品价格表.xlsx。"
    if case == "extra":
        statement += "金额不含税。"
    if case == "private":
        statement += "密码请看附件。"
    record["answer"] = statement
    tools = SimpleNamespace(task=text, artifacts={name: data}, record=record, finished={"answer": statement},
                            allow_web=False, materials=SimpleNamespace(sources={}))
    status = "partial" if case == "partial" else "completed"
    phone_jobs.delivery_summary(tools, status)
    if case == "unverified":
        assert "phone_summary" not in record
        return
    if case == "malformed":
        record["phone_summary"]["local_total"] = "表内金额合计78元。请上传清单。"
    assert "元" not in record["phone_summary"]["answer"]
    receipt = _brief(status, record)
    assert "元" not in receipt.cloud and "清单" not in receipt.cloud
    assert ("78元" in receipt.local) == (case in {"ok", "filename"})
    assert "xlsx" not in receipt.local


@pytest.mark.parametrize("query", [
    "我的考勤", "我家的照片", "选中的表格内容", "这份 PDF 里面的品牌", "那份 DOCX 的价格",
    "上传的工作簿数据", "授权的文件里的假期安排", "我的聊天记录", "这两张 XLSX 中的名称",
    "本机内存占用", "今年假期安排并整理成 Excel", "明天天气并把结果保存在文件里",
])
def test_private_or_delivery_terms_cannot_be_searched(query):
    """模型重试和带恢复权限的任务也不能把资料指代或制件动作直接发给公网页。"""
    assert not public_topic(query)
    with pytest.raises(AgentRefused):
        phone_jobs.search(SimpleNamespace(allow_web=True, web_calls=0), query)


@pytest.mark.parametrize("text", [
    "写一份互联网发展报告", "请写一份搜索引擎对比报告", "上网搜索我的照片",
    "查询我的考勤信息并整理成 Excel", "上网查选中的两份报告并生成文件",
    "请上网搜索这份 PDF 里面的品牌", "根据选中的文件查询假期安排并整理成 Excel",
    "上网查天气并写入我选中的工作簿", "把我提供的上海天气预报整理成报告",
    "不要查上海天气并生成文件", "上网查我的聊天记录并整理成 Word",
    "根据我发的照片上网搜索相机镜头参数并生成个 Excel", "查上海天气，写进我的工作簿",
    "上网搜索我发的照片", "上网搜索今年的放假安排，存到我上传的表格中",
])
def test_local_material_or_unrelated_term_does_not_grant_lookup(text):
    """提及互联网、否定句或私有材料，不能直接授权普通网络查询或预报工具。"""
    plan = plan_turn(text)
    assert plan is None or not plan.lookup
    assert not delivery_query(text) and not phone_document_query(text)


@pytest.mark.parametrize("text,query", [
    ("帮我把今年的假期安排查一下再整理成 Excel", "今年的假期安排"),
    ("联网搜索今年的假期安排，给我一份表格", "今年的假期安排"),
    ("搜索 Canon EOS R50 规格，并把查询结果写进 Word 文档", "Canon EOS R50 规格"),
    ("上网查一查有哪些假期，并把查询结果写进 Word 文档", "有哪些假期"),
])
def test_lookup_phrasing_keeps_only_the_public_subject(text, query):
    """前置或后置的查找动作和连接词不混入检索词，英文产品名称的分隔符应保留。"""
    assert plan_turn(text).lookup
    assert delivery_query(text) == query


def test_camera_subject_is_not_a_request_for_live_images():
    """作为公共主题的相机部件既不触发拍照也不被误判为私人画面。"""
    assert public_topic("微单相机镜头的材质")
    assert plan_turn("上网搜索相机镜头的材质").kind == "web"
    plan = plan_turn("搜索相机镜头参数并制成 Excel")
    assert plan.lookup and not plan.view and not plan.prior
    # 实物型号由前台以图检索直接受理，不能重复派发一个不带图的后台查询。
    from src.omni.phone_dialogue import label_fields, visual_turn
    assert plan_turn("搜索镜头前的相机型号") is None
    assert label_fields("搜索镜头前的相机型号") == ("model",) and visual_turn("搜索镜头前的相机型号")
    assert not public_topic("镜头前的相机型号")


def test_report_and_spreadsheet_are_two_distinct_outputs():
    """格式明确的表格不能同时顶替用户单独要求的报告。"""
    text = "查询北京天气，保存成报告和 Excel"
    assert required_files(text) == {"file", ".xlsx"}
    assert missing_files(text, {"已生成.xlsx"})
    assert not missing_files(text, {"已生成.xlsx", "另一份.docx"})


def test_recovered_task_cannot_gain_forecast_permission(tmp_path, monkeypatch):
    """旧记录未签发联网或已经撤销权限时，天气报告入口也不能擅自向公网查询。"""
    store = TaskStore(tmp_path / "tasks")
    source = {"kind": "phone_voice", "session": "test", "job": "assistant", "lookup": False}
    job = store.create("查询南京天气，整理成 Word", source=source)
    monkeypatch.setattr(phone_jobs, "forecast", lambda *args, **kwargs: pytest.fail("不应联网"))
    tools = DurableTools(store.load(job["task_id"]), store, None)
    assert not tools.allow_web
    with pytest.raises(AgentRefused):
        phone_jobs.prepare(tools)
