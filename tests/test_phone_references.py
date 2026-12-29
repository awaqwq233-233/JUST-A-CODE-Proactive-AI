"""公网制件回归。网页、快照和模型输出都在内存构造。"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.brain.agent.boundary import AgentRefused
from src.brain.agent.capabilities import REGISTRY
from src.brain.agent.durable import DurableTools, _rollover_limit
from src.brain.agent.materials import Materials, office_text
from src.brain.agent.office_output import docx_bytes
from src.brain.agent.phone_references import (
    check_references, needed_links, references, report_preview, search_progress, wants_links, with_sources,
)
from src.brain.agent.production import StageContextFull
from test_phone_jobs import lab


def research():
    """创建只有公开资料选择的语音调研，使用真实快照和已读区间。"""
    task = "替我搜三篇公开的节水案例，再写一份带链接的调研报告给我。"
    record = {"source": {"kind": "phone_voice", "job": "assistant", "lookup": True}, "inputs": {}}
    return SimpleNamespace(task=task, allow_web=True, materials=Materials(), read_ranges={}, phone=True,
                           web_calls=3, artifacts={}, record=record)


def entry(work, endpoint, *, title="节水技术", content="按需灌溉可减少无效用水。", kind="web_page", **changes):
    """在材料中写入一份可单独截断、降为摘要或标为不相干的记录。"""
    info = {"kind": kind, "url": endpoint}
    if kind == "web":
        info["results"] = [{"quality": "正文", "id": 1, "excerpt": content, "title": title,
                            "url": endpoint, "focused": True, **changes}]
    else:
        info.update(changes)
    key = work.materials.add(title, content, info)
    work.read_ranges[key] = [[0, len(content)]]
    return key


@pytest.mark.parametrize("endpoint", [
    "http://example.org/post", "file:///tmp/index", "https://127.0.0.1/abc", "https://u:p@example.org/post",
    "https://example.org/a?redirect=https%3A%2F%2Fexample.org", "https://example.org/api?api_key=foo",
    "https://example.org/form?email=name%40example.org", "https://example.org/?%2574oken=value",
    "https://example.org/report?access_token=foo", "https://example.org/a%00b", "https://example.org/?sessionId=xx",
    "https://example.org/post%253Cimg%253E", "https://example.org/%25%32%35%32%33?sigNature=abc",
])
def test_ineligible_url_is_never_written(endpoint):
    """只附对本次调研有用的普通公开原文，拒绝凭据、邮件、跳转和编码后的控制字符。"""
    work = research()
    entry(work, endpoint)
    assert not references(work)
    assert with_sources(work, "报告", ["正文"]) == ["正文"]
    with pytest.raises(AgentRefused):
        with_sources(work, "报告", ["正文 " + endpoint])


def test_read_excerpt_is_distinct_from_snippet_and_partial():
    """一条完整的聚焦正文摘录能支撑链接，截半句、摘要、空条目和未读页都不能。"""
    work = research()
    entry(work, "https://example.org/source", kind="web")
    entry(work, "https://example.org/source#other")
    entry(work, "https://example.org/b", kind="web", quality="摘要")
    entry(work, "https://example.org/c", kind="web", focused=False)
    partial = entry(work, "https://example.org/d")
    work.read_ranges[partial] = [[0, 4], [5, 10]]
    empty = entry(work, "https://example.org/e", kind="web")
    del work.read_ranges[empty]
    assert [r["url"] for r in references(work)] == ["https://example.org/source"]
    progress = search_progress(work)
    assert progress["required_links"] == 3 and progress["remaining_searches"] == 0
    assert progress["pages"][-1]["read_source_offset"] == 4
    assert progress["read_sources"][0]["source"] == "S1"
    assert _rollover_limit(work) == 5
    assert not wants_links("做一份调研报告，不需要附链接")


@pytest.mark.parametrize("changes", ["input", "memory", "notes", "lookup", "file", "private", "web"])
def test_only_authorized_public_research_can_attach(changes):
    """授权变化、用户附件或旧任务补充资料不得被提升为公开链接。"""
    work = research()
    entry(work, "https://example.org/static")
    if changes == "input":
        work.record["inputs"] = {"text": "私人输入"}
    elif changes == "memory":
        work.record["source"]["memory_refs"] = ["讲解口味"]
    elif changes == "notes":
        work.record["notes"] = ["这次不要引用网页"]
    elif changes == "lookup":
        work.record["source"]["lookup"] = False
    elif changes == "file":
        work.materials.paths["F1"] = Path("selected")
    elif changes == "private":
        entry(work, "https://example.org/secret", kind="file")
    else:
        work.allow_web = False
    assert not references(work)


def test_reopen_report_rejects_missing_or_forged_address():
    """重开实际 Word，判定三个不同来源，不靠模型自报数量或先前的伪链接。"""
    work = research()
    assert needed_links(work.task) == 3
    assert needed_links("写三篇带出处的报告") == 1
    assert needed_links("查询五项实例，附上两条原文链接") == 2
    args = {"status": "completed", "answer": "三项案例已整理。"}
    for idx in range(3):
        entry(work, f"https://example.org/pages/{idx}", kind="web")
    for body in ("见 https://example.org/pages/99", "www.forged.invalid", "见 https://example.org/pages/1?token=private"):
        with pytest.raises(AgentRefused):
            with_sources(work, "报告", [body])
    work.artifacts["汇总.docx"] = docx_bytes("报告", ["正文", "https://example.org/pages/0"] * 3)
    with pytest.raises(AgentRefused):
        check_references(work, args)
    check_references(work, {**args, "status": "partial"})
    body = with_sources(work, "报告", ["正文", "https://example.org/pages/0"])
    work.artifacts["汇总.docx"] = docx_bytes("报告", body)
    data = office_text(work.artifacts["汇总.docx"], ".docx")
    assert data.count("https://") == 3
    assert report_preview(work) == [{"file": "汇总.docx", "verified_links": 3,
                                     "paragraph_starts": ["报告", "正文", "参考来源", "1. 节水技术", "2. 节水技术"]}]
    check_references(work, args)
    with pytest.raises(AgentRefused):
        check_references(work, {**args, "answer": "另一篇 https://example.org/new"})


def test_public_schema_isolation():
    """最后一次搜索后只剩已知结果编号，注册表和其他任务仍可产生新编号。"""
    work = research()
    entry(work, "https://example.org/doc", kind="web")
    work.record["brain_model"] = ""
    tools = object.__new__(DurableTools)
    tools.__dict__.update(vars(work))
    options = {s["function"]["name"]: s["function"]["parameters"] for s in tools.schemas()}
    assert "web_search" not in options
    params = options["read_web_page"]["properties"]
    assert params["source"]["enum"] == ["S1"] and params["result_id"]["enum"] == [1]
    assert "enum" not in REGISTRY["read_web_page"].parameters["source"]
    tools.web_calls = 1
    assert any(s["function"]["name"] == "web_search" for s in tools.schemas())


def test_real_workflow_resumes_from_verified_report(lab):
    """模拟调研在写文档后耗尽上下文，下一轮无需重新发网络请求。"""
    url = "https://example.org/irrigation"
    fact = "试验灌区实施了农业节水改造，按土壤湿度控制灌溉，年节水320吨。"
    lab.page = lambda query: {"retrieved_at": "2026-12-01T12:00:00Z", "results": [{
        "id": 1, "title": query, "url": url, "page": {"status": "read", "text": fact}}]}
    calls = []

    def review(prompt, execute, should_stop):
        """直接依据受控回执撰写并验收，不能自行提供来源。"""
        if prompt["stage"] == 1:
            calls.extend(lab.queries)
            draft = {"name": "节水.docx", "title": "灌溉", "paragraphs_json": json.dumps([fact], ensure_ascii=False)}
            assert json.loads(execute("write_document", draft))["status"] == "staged"
            raise StageContextFull("上下文满")
        report, = prompt["draft_checks"]["word_data_not_instructions"]
        assert report["verified_links"] == 1 and fact in report["paragraph_starts"]
        result = execute("finish", {"status": "completed", "answer": "查到了一例。", "citations": "S1"})
        assert json.loads(result)["status"] == "staged"

    lab.effect = review
    assert lab.issue("搜一篇农业节水案例，再写一份带链接的报告").status == "queued"
    record = lab.wait()
    assert calls == lab.queries and calls and record["verification"]["passed"]
    assert url in office_text(Path(record["report"]).with_name("节水.docx").read_bytes(), ".docx")
