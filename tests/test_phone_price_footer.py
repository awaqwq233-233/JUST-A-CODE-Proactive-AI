"""从随身表格写入工具到已读文件，核对金额只写一次且不改变源资料的合计口径。"""

import copy
import json

import pytest

from src.brain.agent.office_output import read_csv_artifact
from src.brain.agent.summary_checks import price_footer
from src.brain.agent.table_tools import office_tables
from src.brain.agent.verification import validate_artifacts
from test_phone_delivery import temporary_tools


TASK = "把我提供的资料做成一张表格，列出物品、价格和合计。"
REPEATED = [["物品", "价格", "合计"], ["茶杯", 23, 78], ["水壶", 46, 78], ["餐碟", 9, 78]]


@pytest.mark.parametrize("suffix", ["xlsx", "csv"])
@pytest.mark.parametrize("unit", ["", "（元）"])
def test_one_real_footer_in_published_candidate(tmp_path, suffix, unit):
    """模型反复给出同一个总值时，用实际二进制回读验证列数、明细、表尾和重复调用。"""
    task = TASK.replace("一张表格", "一份" + suffix.upper() + "表格")
    tools = temporary_tools(tmp_path, task)
    rows = copy.deepcopy(REPEATED)
    rows[0][1] += unit
    name = "价格表." + suffix
    call = dict(name=name, rows_json=json.dumps(rows, ensure_ascii=False))
    result = json.loads(tools.execute("write_table", call))
    assert result["name"] == name
    assert json.loads(tools.execute("write_table", call)) == result
    data = tools.artifacts[name]
    expected = [row[:2] for row in rows] + [["合计", 78]]
    if suffix == "xlsx":
        assert office_tables(data, ".xlsx")["结果"] == expected
    else:
        table = read_csv_artifact(data)
        assert [table["headers"], *table["rows"]] == [list(map(str, row)) for row in expected]
    assert validate_artifacts(tools)["passed"]
    assert json.loads(call["rows_json"]) == rows and len(rows[0]) == 3


@pytest.mark.parametrize(("headers", "values", "expected"), [
    (["物品", "价格（元）"], [2.1, 4.2], 6.3),
    (["项目", "售价（人民币元）"], [1, 2, 3], 6),
    (["品名", "价格"], ["十二元", "九元"], "21元"),
    (["产品", "价格"], ["¥2.30", "5元"], "7.3元"),
])
def test_add_one_sum_only_with_unambiguous_currency(headers, values, expected):
    """普通明细用十进制定点复算，不把 2.1 加上 4.2 写成精度尾数。"""
    rows = [headers] + [[f"项目{i}", value] for i, value in enumerate(values)]
    before = copy.deepcopy(rows)
    assert price_footer(TASK, rows, {}) == rows + [["合计", expected]]
    assert rows == before


@pytest.mark.parametrize("modifier", [
    "不要加合计", "别做合计", "保留合计列", "原样", "含运费", "含税", "算上数量", "分组计算", "三列",
    "每件", "只说合计", "不需要合计", "折扣以后", "包含美元", "排除茶杯", "不计茶杯",
])
def test_do_not_rewrite_layout_or_scope(modifier):
    """有特别列、筛选或分组等意图时放弃规范化，不能推断单价乘数。"""
    assert price_footer(TASK + modifier, REPEATED, {}) is REPEATED


@pytest.mark.parametrize("criteria", [{"expected_rows": 3}, {"required_columns": ["物品", "合计"]}])
def test_keep_verified_plan_contract(criteria):
    """不能为了规范总计而违背明确的验收约束。"""
    assert price_footer(TASK, REPEATED, criteria) is REPEATED


@pytest.mark.parametrize("rows", [
    [["物品", "价格"], ["茶", 23], ["水", 46]],
    [["物品", "价格（元）"], ["合计", 9], ["水", 46]],
    [["物品", "价格（元）"], ["茶", 23], ["水", 46], ["来源", "甲"]],
    [["物品", "价格（元）"], ["茶", 23], ["水", 46], ["总计", 69]],
    [["物品", "价格（元）"], ["茶", "23美元"], ["水", 46]],
    [["物品", "价格（元）"], ["茶", "2.343"], ["水", 46]],
    [["物品", "单价（元）"], ["茶", 23], ["水", 46]],
    [["物品", "价格", "总计（元）"], ["茶", 23, 69], ["水", 46, 69]],
    [["物品", "价格", "合计"], ["茶", 23, 23], ["水", 46, 46]],
    [["物品", "价格", "备注"], ["茶", 23, 69], ["水", 46, 69]],
    [["物品", "价格", "合计"], ["茶", 23, ""], ["水", 46, 69]],
    [["物品", "价格（元）"], ["甲", "2 3"], ["乙", 46]],
    [["物品", "价格（元）"], ["甲", True], ["乙", 46]],
    [], None, "不合格",
])
def test_ambiguous_rows_are_not_silently_altered(rows):
    """字段不明、含注解或已写了合计行时交给原有工具检查。"""
    assert price_footer(TASK, rows, {}) is rows
    assert price_footer("整理物品和价格", rows, {}) is rows


def test_wrong_repeated_grand_total_never_replaces_good_draft(tmp_path):
    """同名重写一份错总数时要求修正，本任务中原有的正确草稿仍可读取。"""
    tools = temporary_tools(tmp_path, TASK)
    name = "价格表.xlsx"
    tools.execute("write_table", dict(name=name, rows_json=json.dumps(REPEATED)))
    before = tools.artifacts[name]
    wrong = [REPEATED[0]] + [[r[0], r[1], 79] for r in REPEATED[1:]]
    result = json.loads(tools.execute("write_table", dict(name=name, rows_json=json.dumps(wrong))))
    assert "合计与价格明细不符" in result["error"]
    assert tools.artifacts[name] == before
