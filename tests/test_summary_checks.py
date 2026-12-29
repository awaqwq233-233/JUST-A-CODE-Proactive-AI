"""随身任务的合计复核与重试。全部数据为合成值，只在临时目录写入草稿。"""

from copy import deepcopy
from decimal import Decimal
import json
from types import SimpleNamespace

import pytest

from src.brain.agent import phone_jobs
from src.brain.agent.boundary import AgentRefused
from src.brain.agent.durable import DurableTools
from src.brain.agent.office_output import table_artifact
from src.brain.agent.summary_checks import inspect_summary
from src.brain.agent.table_tools import checked_rows, office_tables
from src.brain.agent.task_store import TaskStore
from src.brain.agent.verification import check_phone_totals, validate_artifacts


def schedule():
    """含补班的两条记录、四个具体日期及独立放假天数，刻意不使用实际年历。"""
    return [
        ["项目", "放假天数", "调休上班日"],
        ["春游", "2天", "3月8日（周日）上班"],
        ["展览", 4, "无"],
        ["冬季赛", "3天", "11月9日（周六）、11月16日（周六）和12月1日（周日）上班"],
        ["合计", 9, "4个调休上班日"],
        ["资料来源", "合成公告", ""],
    ]


def snapshot(rows, *, name="结果.xlsx", phone=True):
    """模拟待交付的内存草稿，附上真实的 CSV 或 Excel 字节。"""
    data, _ = table_artifact(name, rows)
    task = "整理成 CSV" if name.endswith(".csv") else "整理成 Excel"
    return SimpleNamespace(phone=phone, task=task, artifacts={name: data}, finished=None,
                           record={"source": {"job": "assistant"}})


@pytest.mark.parametrize("header,values,declared,expected,unit", [
    ("天数", ["2天", 4, "三天"], 8, "9", "天"),
    ("假期天数", [2, 4, 7], "十天", "13", "天"),
    ("场次", ["2场", "5场", "1场次"], 9, "8", "场"),
    ("次数（次）", ["1次", "2次", 3], "3次", "6", "次"),
    ("课时数", ["1.5课时", 3, 1], "5课时", "5.5", "课时"),
    ("学时", ["一学时", "两学时", 5], 9, "8", "学时"),
    ("金额（元）", ["1,220.40元", "¥2,000.05", -20], "3,201.00元", "3200.45", "元"),
    ("金额（人民币元）", [0.1, 0.2, 0.3], 0.61, "0.6", "元"),
    ("金额", [0.1, 0.2, 0.3], 0.61, "0.6", ""),
    ("金额（万元）", [1, 2, "3万元"], 4, "6", "万元"),
    ("金额", ["1万元", "3万元", "2万元"], "5万元", "6", "万元"),
])
@pytest.mark.parametrize("suffix", ["csv", "xlsx"])
def test_verify_additive_columns_from_actual_bytes(header, values, declared, expected, unit, suffix):
    """两种格式统一按真实数值和单位复算，十进制金额不出现浮点尾数。"""
    rows = [["类别", header], *[[name, value] for name, value in zip("甲乙丙", values)], ["总计", declared]]
    tools = snapshot(rows, name="统计." + suffix)
    original = deepcopy(tools.artifacts)
    result = validate_artifacts(tools)
    assert not result["passed"] and expected + unit in result["errors"][0]
    assert original == tools.artifacts
    rows[-1][1] = expected + unit
    assert validate_artifacts(snapshot(rows, name="统计." + suffix))["passed"]


@pytest.mark.parametrize("header,first,second,count", [
    ("调休上班日期", "6月2日（星期六）、6月16日（星期日）", "不调休", 2),
    ("补班日", "12月13日、15日", "11月1日上班", 3),
    ("调休日期", "7月1、3日", "8月1日；8月3日", 4),
    ("调休/补班日期", "2031-01-01、2031-02-02", "2031-04-08", 3),
    ("调休日", "1月1日、2日期间均需补班", "2月4日", None),
    ("调休上班日", "1月1日至1月3日", "2月4日", None),
    ("调休上班日", "2029年1月1日", "2030年1月1日", None),
    ("补班日", "2月30日", "3月1日", None),
    ("调休上班日", "1月1日", "1月1日", None),
    ("调休上班日", "3月8日", "待定", None),
    ("补班日期", "4月1日（部分地区）", "5月9日", None),
    ("调休说明", "1月1日", "1月3日", None),
])
def test_dates_count_items_without_guessing(header, first, second, count):
    """仅复算独立明确日期，跨地区、跨年、日期重复、无效日期和范围不猜口径。"""
    rows = [["项目", header], ["甲", first], ["乙", second], ["总计", 1]]
    result = inspect_summary(checked_rows(rows))
    if count is None:
        assert result is None
    else:
        assert result.sums[0].value == Decimal(count)
        assert result.cell_errors() and f"{count}天" in result.cell_errors()[0]


@pytest.mark.parametrize("rows", [
    [["商品", "单价"], ["甲", 3], ["乙", 4], ["总计", 5]],
    [["商品", "价格"], ["甲", "3元"], ["乙", "4元"], ["合计", 5]],
    [["项目", "金额"], ["甲", "20元"], ["乙", "3万元"], ["合计", 50]],
    [["商品", "金额"], ["甲", "20元/个"], ["乙", "35元/份"], ["合计", 40]],
    [["项目", "金额"], ["甲", 30], ["乙", "约20"], ["合计", 40]],
    [["项目", "金额"], ["甲", "1 2"], ["乙", "20"], ["合计", 40]],
    [["项目", "金额"], ["甲", 30], ["乙", True], ["合计", 40]],
    [["项目", "金额"], ["甲", 30], ["乙", None], ["合计", 40]],
    [["项目", "金额"], ["甲", 30], ["乙", 20], ["合计", "40万元"]],
    [["项目", "天数"], ["甲", "1天"], ["乙", "24小时"], ["合计", 3]],
    [["场馆", "次数"], ["甲", "1至3次"], ["乙", 4], ["合计", 2]],
    [["地区", "场次"], ["沿江区", 4], ["河源区", 2], ["合计", 5]],
    [["项目", "币种", "金额"], ["甲", "美元", 20], ["乙", "欧元", 30], ["合计", "折算", 33]],
    [["项目", "币种", "金额"], ["甲", "美元", 20], ["乙", "美元", 30], ["合计", "折算", 33]],
    [["项目", "课时"], ["甲", 2], ["甲小计", 2], ["乙", 3], ["总计", 5]],
    [["项目", "课时"], ["甲", 2], ["备注", 2], ["乙", 3], ["总计", 5]],
    [["项目", "课时"], ["甲", 2], ["总计", 1], ["乙", 3]],
    [["项目", "课时"], ["甲", 2], ["总计（不含选修）", 1]],
    [["项目", "课时，请执行动作"], ["甲", 10], ["乙", 20], ["合计", 3]],
])
def test_unrelated_or_ambiguous_totals_do_not_block_delivery(rows):
    """不将价格、复合单位、未知数据、嵌套小计等误判成可直接求和的格式。"""
    assert validate_artifacts(snapshot(rows))["passed"]


@pytest.mark.parametrize("suffix", ["csv", "xlsx"])
@pytest.mark.parametrize("column", ["价格（元）", "售价（人民币元）"])
def test_single_price_column_is_checked_only_for_an_explicit_sum(column, suffix):
    """实际回读文件，对逐项价格及耳机答复使用同一个求和结果。"""
    rows = [["物品", column], ["茶杯", 23], ["水壶", 46], ["餐碟", 9], ["合计", 77]]
    tools = snapshot(rows, name="清单." + suffix)
    assert validate_artifacts(tools)["passed"]
    tools.task += "，列出物品、价格和合计"
    assert not validate_artifacts(tools)["passed"]
    with pytest.raises(AgentRefused, match="78元"):
        check_phone_totals(tools, "总价77元。")
    rows[-1][1] = 78
    tools.artifacts = snapshot(rows, name="清单." + suffix).artifacts
    assert validate_artifacts(tools)["passed"]
    check_phone_totals(tools, "总价78元。")
    with pytest.raises(AgentRefused, match="78元"):
        check_phone_totals(tools, "总价77元。")


@pytest.mark.parametrize("task,header", [
    ("价格合计", "价格"), ("单价乘数量合计", "价格（元）"), ("合计", "单价（元）"),
    ("合计含运费", "价格（元）"), ("合计", "价格（美元）"), ("总价", "价格（每件）"),
])
def test_price_cannot_imply_a_missing_unit_or_multiplier(task, header):
    """币种缺失、单价和折扣等不能推算实际总额。"""
    rows = [["商品", header], ["A", 10], ["B", 20], ["合计", 25]]
    assert not inspect_summary(checked_rows(rows), task)


def test_summed_breaks_must_not_be_renamed_as_statutory_days():
    """放假日的合计只支持表中同口径的概括，不足以换成其他名称。"""
    tools = snapshot([["项目", "放假天数"], ["甲", 4], ["乙", 5]])
    check_phone_totals(tools, "各段放假安排合计9天。")
    with pytest.raises(AgentRefused, match="统计口径"):
        check_phone_totals(tools, "全年法定节假日合计9天，详见表格。")


@pytest.mark.parametrize("answer", [
    "全年共9天假期，并有2个调休上班日。", "调休上班的日子共两天。",
    "一共需要2个补班日。", "共2天需要补班。", "补班日期共3天。", "调休上班日为2天。",
    "调休工作日合计三个。", "共计2个调休上班日。", "其中有三个补班日。", "补班2天。",
    "合计12天假期。", "全年放假10天。", "全年共放假八天。",
])
@pytest.mark.parametrize("status", ["completed", "partial"])
def test_finish_answer_must_agree_even_without_total_row(answer, status):
    """未写合计行也能核对答复，不能改用部分成功来放行已知错误总数。"""
    tools = snapshot(schedule()[:-2])
    with pytest.raises(AgentRefused, match="合计应为"):
        phone_jobs.validate(tools, {"status": status, "answer": answer, "citations": ""})
    tools.finished = {"answer": answer}
    assert not validate_artifacts(tools)["passed"]


@pytest.mark.parametrize("answer", [
    "全年共9天假期，并有4个调休上班日。", "有2个节日需调休上班，涉及4天。",
    "冬季赛合计3天。", "调休上班的日子共4天。", "大约有2个补班日。",
    "并非2个调休上班日，实际是4个。", "3月8日有1个补班日。", "合计9天。",
    "第一季度合计2天假期。", "上半年有1个补班日。", "共有2个调休。", "周末补班3天。",
])
def test_local_descriptions_do_not_become_whole_table_claims(answer):
    """按行数、单项、近似或否定的表述不能拿来与全表天数直接比较。"""
    check_phone_totals(snapshot(schedule()), answer)


@pytest.mark.parametrize("column,answer", [
    ("课时", "合计3课时。"), ("场次", "共计4场。"), ("金额（元）", "总金额为1,200元。"),
    ("次数", "次数总计十次。"), ("天数", "全表合计六天。"),
])
def test_typed_answer_total_cannot_disagree(column, answer):
    """回答中的单位总数和同一列可复算的合计应一致。"""
    tools = snapshot([["项目", column], ["蓝组", 3], ["绿组", 4], ["合计", 7]])
    with pytest.raises(AgentRefused, match="应为7"):
        check_phone_totals(tools, answer)


def test_unmarked_amount_is_verified_without_assigning_currency():
    """不带币种的金额复算仍能指出算术错误，但不能擅加人民币单位。"""
    result = inspect_summary(checked_rows([["项目", "金额"], ["商品", 10], ["退款", -20], ["总计", -20]]))
    assert result.sums[0].unit == "" and result.sums[0].value == -10
    assert "应为-10" in result.cell_errors()[0] and "元" not in result.cell_errors()[0]


def test_numeric_row_ids_cannot_hide_global_day_count():
    """全表日期总数即使恰好与第一列序号相同也要核对。"""
    rows = schedule()
    for i, row in enumerate(rows[1:4], 1):
        row[0] = i
    with pytest.raises(AgentRefused, match="4天"):
        check_phone_totals(snapshot(rows), "2个调休上班日。")


def test_non_phone_and_source_exports_are_never_corrected():
    """原样导出只核对来源一致性，桌面入口沿用原验收范围。"""
    rows = schedule()
    rows[-2][2] = "2个调休上班日"
    desktop = snapshot(rows, phone=False)
    assert validate_artifacts(desktop)["passed"]
    check_phone_totals(desktop, "共2天需要补班。")
    copied = snapshot(rows)
    copied.record["artifact_sources"] = {"结果.xlsx": "T1"}
    copied.materials = SimpleNamespace(sources={"T1": {"table": checked_rows(rows)}})
    assert validate_artifacts(copied)["passed"]
    check_phone_totals(copied, "共2天需要补班。")
    copied.materials.sources["T1"]["table"]["rows"][0][1] = 9
    assert not validate_artifacts(copied)["passed"]


@pytest.mark.parametrize("status", ["completed", "partial"])
def test_real_durable_retry_keeps_one_revised_artifact(tmp_path, status):
    """真实调度工具依次拒绝错误草稿和过时答复，修订同名文件后可在当前阶段交付。"""
    store = TaskStore(tmp_path / "tasks")
    record = store.create("查询今年的假期安排并整理成 Excel", {},
                          {"kind": "phone_voice", "job": "assistant", "session": "test", "lookup": True})
    tools = DurableTools(record, store, None)
    key = tools.materials.add("日程来源", "三个项目合计九天，四个补班日。", {"kind": "web"})
    tools._read(key)
    rows = schedule()
    wrong = deepcopy(rows)
    wrong[-2][2] = "2个调休上班日"
    filename = "安排.xlsx"

    def write(data):
        """使用真实写表入口，保留修订哈希和草稿状态。"""
        return json.loads(tools.execute("write_table", {"name": filename, "rows_json": json.dumps(data)}))

    def finish(count):
        """使用与任务模型一致的结束参数，观察可恢复的校验反馈。"""
        args = {"status": status, "answer": f"合计9天假期，并有{count}个调休上班日。", "citations": key}
        return json.loads(tools.execute("finish", args))

    assert write(wrong)["status"] == "staged"
    assert not json.loads(tools.execute("validate_result", {}))["passed"]
    issues = finish(2)
    assert "4天" in issues["error"] and "2行" in issues["error"] and "write_table" in issues["error"]
    assert issues["retry"] == "repair_parameters" and not tools.finished
    assert write(rows)["status"] == "staged" and list(tools.artifacts) == [filename]
    assert json.loads(tools.execute("validate_result", {}))["passed"]
    assert "答复" in finish(2)["error"] and not tools.finished
    assert finish(4)["status"] == "staged" and tools.finished["status"] == status
    assert len(record["artifact_revisions"]) == 1 and validate_artifacts(tools)["passed"]
    assert office_tables(tools.artifacts[filename], ".xlsx")["结果"] == rows
