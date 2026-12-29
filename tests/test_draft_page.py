"""仅从本任务的内存草稿读取最新版本，覆盖正式工具、修订、检查点恢复和无关路径。"""
import json

import pytest

from src.brain.agent.boundary import AgentRefused
from src.brain.agent.durable import DurableTools
from src.brain.agent.office_output import docx_bytes, draft_page, table_artifact
from src.brain.agent.task_store import TaskStore, digest


@pytest.mark.parametrize("suffix", ["xlsx", "csv", "docx", "txt"])
def test_page_combines_back_to_original_chinese(suffix):
    """使用同一偏移协议分页，Office 以文本投影返回，CSV 去掉 UTF-8 字节顺序标记。"""
    name = "课程清单." + suffix
    line = "机器学习与图像分析" * 180
    if suffix in {"xlsx", "csv"}:
        data, _ = table_artifact(name, [["课程名", "课时"], ["甲", 3], ["乙", 6], ["总计", 9]])
    elif suffix == "docx":
        data = docx_bytes("计划", [line, "结课。"])
    else:
        data = line.encode("utf-8")
    part = draft_page({name: data}, name, 0)
    assert len(part["text"]) == min(1200, part["length"]) and part["offset"] == 0
    second = draft_page({name: data}, name, len(part["text"]))
    joined = part["text"] + second["text"]
    assert len(joined) == second["length"] == part["length"] and not joined.startswith("\ufeff")
    if suffix in {"xlsx", "csv"}:
        assert "课时" in joined and "总计" in joined and "9" in joined
    else:
        assert line in joined and second["text"]
    assert not draft_page({name: data}, name, len(joined))["text"]


@pytest.mark.parametrize("name", ["../草稿.txt", "./草稿.txt", "C:\\草稿.txt", "http://example.invalid/文档.docx",
                                  "/tmp/表格.xlsx", "其他任务/表格.xlsx", "不支持.html", "", "表格.xlsx\n", None])
def test_page_rejects_paths_even_if_key_matches(name):
    """即使检查点放入了非常规名称，也不能充当路径参数。"""
    with pytest.raises(AgentRefused):
        draft_page({name: b"x"}, name, 0)


@pytest.mark.parametrize("offset", [True, -1, None, 1.5, "1"])
def test_offset_is_bounded_to_nonnegative_integers(offset):
    """偏移不能倒读、布尔转换或截断小数。"""
    with pytest.raises(AgentRefused):
        draft_page({"表.csv": b""}, "表.csv", offset)


@pytest.mark.parametrize("name", ["通知.txt", "统计.xlsx", "统计.csv", "通知.docx"])
def test_page_cannot_borrow_missing_files(tmp_path, monkeypatch, name):
    """磁盘上即使存在同名文件也不读取，损坏数据交由原任务修订。"""
    monkeypatch.chdir(tmp_path)
    (tmp_path / name).write_text("仅磁盘可见", encoding="utf-8")
    with pytest.raises(AgentRefused, match="未找到"):
        draft_page({}, name, 0)
    with pytest.raises(AgentRefused, match="草稿格式异常"):
        draft_page({name: b"\xff\xfe"}, name, 0)


@pytest.mark.parametrize("suffix", ["csv", "xlsx", "txt"])
@pytest.mark.parametrize("legacy", [True, False])
def test_draft_revisions_invalidate_old_pages_after_restart(tmp_path, suffix, legacy):
    """读过的首屏须随同名表格修订或文本追加而改变，旧版无版本缓存也不能盖住新内容。"""
    store = TaskStore(tmp_path / "tasks")
    record = store.create("帮我准备课程清单", {}, {"kind": "phone_voice", "job": "assistant", "session": "offline"})
    tools = DurableTools(record, store, None)
    filename = "课程." + suffix
    page = {"name": filename, "offset": 0}
    signature = digest({"name": "read_artifact", "arguments": page})

    def stage(value):
        """走实际工具写入，不能替换已有检查。"""
        if suffix == "txt":
            output = tools.execute("write_text", {"name": filename, "content": value})
        else:
            rows = json.dumps([["课程", "课时"], ["语文", value]], ensure_ascii=False)
            output = tools.execute("write_table", {"name": filename, "rows_json": rows})
        assert json.loads(output)["status"] == "staged"

    stage("旧版")
    assert "旧版" in json.loads(tools.execute("read_artifact", page))["text"]
    assert filename in tools.reuse[signature]["artifacts"]
    stage("新版")
    if legacy:
        tools.reuse[signature].pop("artifacts")
        tools.save()
    resumed = DurableTools(store.load(record["task_id"]), store, None)
    actual = json.loads(resumed.execute("read_artifact", page))
    assert "新版" in actual["text"] and ("旧版" in actual["text"]) == (suffix == "txt")
    count = len(resumed.trace)
    assert json.loads(resumed.execute("read_artifact", page)) == actual
    assert len(resumed.trace) == count and not resumed.read_ranges and not resumed.finished
