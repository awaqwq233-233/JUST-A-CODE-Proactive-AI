"""以合成资料验证手机交办、可编辑 PPTX、原话页数和私有草稿交付。全程不调用模型或网络。"""

import asyncio
import hashlib
import io
import json
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock
from xml.etree import ElementTree as ET
import zipfile

import numpy as np
import pytest

from test_bailian_prompt import answer, ask, forbidden, phone, replay
from test_phone_jobs import lab
from src.brain.agent.boundary import AgentRefused
from src.brain.agent.durable import DurableTools
from src.brain.agent.materials import EXTENSIONS
from src.brain.agent.office_output import draft_page
from src.brain.agent.phone_delivery import delivery_query, missing_files, requested_slide_count, required_files
from src.brain.agent.phone_jobs import _claims_delivery
from src.brain.agent.presentation import presentation_bytes, read_presentation
from src.brain.agent.task_store import TaskStore
from src.brain.agent.verification import validate_artifacts
from src.omni import bailian_client, phone_cloud, phone_web
from src.omni.phone_plan import plan_turn
from src.omni.phone_work import _brief, _topics
from src.omni.task_pipeline import TaskPipeline, Utterance


ORDER = "交给你个任务，做一份四页的读书会演示文稿，弄好提醒我。"
PAGES = [
    {"title": "读书会里的三次换位", "points": ["同读一段故事，换一个角度再看。"]},
    {"title": "先跟着人物走一遍", "points": ["默读两分钟，圈出人物做决定的那句。", "每个人找一处细节。"]},
    {"title": "作者把什么留给了读者？", "points": ["留心动作与停顿。", "补上一句旁白。", "比较前后感受。"]},
    {"title": "把问题留到下次见面", "points": ["各写一句话。", "两人互换。", "按主题分组。", "投票选章节。"]},
]
NAME = "读书会.pptx"


def _tools(tmp_path, order=ORDER, *, phone=True):
    """借用真实任务持久层，仅在本例临时目录里读写检查点。"""
    store = TaskStore(tmp_path / "tasks")
    source = {"kind": "phone_voice", "job": "assistant", "session": "test"} if phone else {}
    return DurableTools(store.create(order, {}, source), store, None)


def _stage(execute, slides=PAGES, name=NAME):
    """只提供文件名和 JSON 页稿，检验正式接口的返回字段。"""
    args = {"name": name, "slides_json": json.dumps(slides, ensure_ascii=False)}
    return json.loads(execute("write_presentation", args))


@pytest.mark.parametrize("order, pages", [
    (ORDER, 4), ("给你一项工作，帮我制作５页幻灯片。", 5), ("给我准备一份三页的读书会PPT", 3),
    ("帮我做一份项目复盘 PowerPoint，一共八页", 8), ("你帮我生成一个四页的PPTX文件。", 4),
    ("请把选中的十页 PDF 文件总结成三页幻灯片", 3), ("把第4页的内容写成两张幻灯片", 2),
    ("根据选中的文档做成4页PPT，第一页是开场，第二页讲计划", 4),
    ("生成一份关于 Excel 基础的演示文稿。", None), ("把这些内容以 PowerPoint 格式输出", None),
    ("做一份PPT，第一页介绍一下主题。", None),
    ("帮我做个读书会PPT，做个3页就行", 3), ("请给我准备演示文稿，页数定在四页", 4),
    ("做四张关于街景的幻灯片", 4), ("帮我做PPT，算上封面总共七页", 7),
])
def test_spoken_presentation(order, pages):
    """新稿、来源页数和序数分开判定，保留原问题与完成后提醒，默认不联网。"""
    plan = plan_turn(order)
    assert plan and plan.kind == "assistant" and plan.background and not plan.lookup and not plan.view
    assert _topics(plan) == {"演示文稿"}
    assert required_files(order) == {".pptx"}
    assert requested_slide_count(order) == pages
    assert missing_files(order, {"稿件.docx"}) and not missing_files(order, {NAME})


@pytest.mark.parametrize("order", [
    "做12页的PPT", "制作一份九页的幻灯片", "帮我做一份零页演示文稿", "出一份三到五页的PPT",
    "给我做四页PPT，总共三页", "做一份至少四页的PPT", "生成一个50页的演示文稿",
    "帮我做个PPT，六到七页就好", "做不低于四页的PPT", "给我准备四页读书会的PPT，至少5页",
    "帮我做个PPT，5页以内", "制作一份四页PPT，封面单独算", "帮我做一份PPT，10页就好",
])
def test_invalid_or_uncertain_slide_counts_require_clarification(order):
    """未能落实的页数在提交之前提示，不能截断或私下猜一个页数。"""
    with pytest.raises(ValueError, match="页"):
        requested_slide_count(order)
    plan = plan_turn(order)
    assert plan and plan.kind == "clarify" and "页" in plan.prompt


@pytest.mark.parametrize("order", [
    "你能做PPT吗？", "你会做幻灯片吗", "我想学做PPT", "教我做 PPT。", "做PPT需要哪些工具",
    "做PPT的流程是什么", "你能做多长的PPT", "制作PPT是不是很累", "帮我写一份演示文稿大纲",
    "帮我生成一个PPT的讲稿", "给我做一份幻灯片的逐字稿", "不要制作PPT",
    "帮我看看画面里这张幻灯片上写了什么", "请介绍一下 PowerPoint 的使用方法",
])
def test_mentions_do_not_authorize_slides(order):
    """讨论、教程、讲稿、否定和看图绝不自动变为文件生成任务。"""
    assert ".pptx" not in required_files(order)
    assert plan_turn(order) is None


def test_other_formats_and_input_sources():
    """文件角色独立。交付新稿不增加已有 PPTX 附件读取权限，也不把联网请求附带的格式外发。"""
    assert ".pptx" not in EXTENSIONS
    assert required_files("给我做一份介绍PPT的Word文档") == {".docx"}
    order = "先做一份 5 页的 Word 报告和一份4页的演示文稿"
    assert requested_slide_count(order) == 4 and required_files(order) == {".docx", ".pptx"}
    assert missing_files(order, {NAME}) and missing_files(order, {"稿件.docx"})
    assert plan_turn("根据我选中的PPT总结第一页的内容").kind == "clarify"
    assert plan_turn("把选中的文档和眼前物品做成三页PPT").kind == "clarify"
    assert plan_turn("根据选中的文件上网查资料，然后做三页PPT").kind == "clarify"
    public = "上网查一下太阳系，做一份四页的演示文稿"
    assert plan_turn(public).lookup and delivery_query(public) == "太阳系"


def test_presentation_parts_fonts_and_independent_text_reading():
    """以标准 XML 阅读器按主文件关系回读，核查可编辑文字、中文字体、尺寸、内链和已转义文本。"""
    pages = [*PAGES, {"title": "A & B 的比较", "points": ["<a:br/> 是普通文字", "预算 < 800，人数 > 5"]}]
    data = presentation_bytes(pages)
    assert read_presentation(data) == pages
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        assert package.testzip() is None
        for name in package.namelist():
            part = ET.fromstring(package.read(name))
            if name.endswith(".rels"):
                assert all(rel.get("TargetMode") is None for rel in part)
        root = ET.fromstring(package.read("ppt/presentation.xml"))
        size = root.find("{*}sldSz")
        assert (size.get("cx"), size.get("cy")) == ("12192000", "6858000")
        rels = ET.fromstring(package.read("ppt/_rels/presentation.xml.rels"))
        paths = {rel.get("Id"): "ppt/" + rel.get("Target") for rel in rels}
        ids = root.findall("{*}sldIdLst/{*}sldId")
        assert len(ids) == len(pages)
        for i, item in enumerate(ids):
            path = paths[item.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")]
            slide = ET.fromstring(package.read(path))
            lines = [line.text for line in slide.findall(".//{*}r/{*}t")]
            assert pages[i]["title"] in lines and all(value in lines for value in pages[i]["points"])
            fonts = [node.get("typeface") for node in slide.findall(".//{*}rPr/{*}ea")]
            assert fonts == ["Microsoft YaHei"] * len(lines)
            assert not slide.findall(".//{*}pic")


@pytest.mark.parametrize("wrong", [
    [], {}, None, PAGES * 3, [PAGES[0], PAGES[0]], [{"title": "空白", "points": []}],
    [{"title": "标题", "points": "不是数组"}], [{"title": "标题", "points": ["要点"] * 5}],
    [{"title": "标题", "points": [42]}], [{"title": "标题", "points": ["　 "]}],
    [{"title": "标题", "points": ["第一行\n第二行"]}], [{"title": "标题", "points": ["要点"], "path": "/tmp"}],
    [{"title": "标题", "points": ["要点" + "\x00"]}], [{"title": "标题", "points": ["双向符号\u202e"]}],
    [{"title": "长" * 25, "points": ["要点"]}], [{"title": "标题", "points": ["长" * 33]}],
    [{"title": f"第{i}章", "points": ["字" * 32] * 4} for i in range(5)],
])
def test_unfit_content_cannot_be_silently_truncated(wrong):
    """不通过空稿、溢出、额外字段、控制字符及过长提交。"""
    with pytest.raises(AgentRefused):
        presentation_bytes(wrong)


@pytest.mark.parametrize("problem", ["external", "macro", "hidden", "order", "missing", "oversized"])
def test_damaged_or_altered_packages_cannot_pass_review(tmp_path, problem):
    """即使扩展名和正文正常，也必须校验外链、可见性、顺序、布局及体积。"""
    source = presentation_bytes(PAGES)
    with zipfile.ZipFile(io.BytesIO(source)) as original:
        parts = {name: original.read(name) for name in original.namelist()}
    if problem == "external":
        name = "ppt/slides/_rels/slide1.xml.rels"
        parts[name] = parts[name].replace(b'Target="', b'TargetMode="External" Target="https://example.invalid/')
    elif problem == "macro":
        parts["ppt/vbaProject.bin"] = b"unused"
    elif problem == "hidden":
        name = "ppt/slides/slide1.xml"
        parts[name] = parts[name].replace(b"<p:sld ", b'<p:sld show="0" ')
    elif problem == "order":
        name = "ppt/presentation.xml"
        parts[name] = parts[name].replace(b'r:id="rId2"', b'r:id="rId4"')
    elif problem == "missing":
        del parts["ppt/slideLayouts/slideLayout1.xml"]
    else:
        parts["ppt/theme/theme1.xml"] = b" " * (1024 * 1024)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as broken:
        for name, content in parts.items():
            broken.writestr(name, content)
    tools = _tools(tmp_path)
    tools.artifacts[NAME] = buf.getvalue()
    with pytest.raises(AgentRefused):
        draft_page(tools.artifacts, NAME, 0)
    assert not validate_artifacts(tools)["passed"]


@pytest.mark.parametrize("bad_name", [
    "../文稿.pptx", "试验.docx", "a.ppt", "NUL.pptx", "COM8.pptx", "COM¹.pptx", "LPT².pptx", " .pptx",
])
def test_presentation_names_and_arguments_are_restricted(tmp_path, bad_name):
    """名称只指向任务私有草稿，不能操作路径、伪扩展名或系统文件名。"""
    tools = _tools(tmp_path)
    assert "error" in _stage(tools.execute, name=bad_name)
    raw = '[{"title":"新稿","title":"重复","points":["要点"]}]'
    assert "重复字段" in tools.execute("write_presentation", {"name": NAME, "slides_json": raw})
    assert not tools.artifacts and not tools.record.get("action_scope")


def test_presentation_filename_cannot_collide_on_another_platform(tmp_path):
    """Windows 和默认 macOS 文件系统不区分大小写，同一名称修订必须使用精确原名。"""
    tools = _tools(tmp_path)
    name = NAME.upper()
    assert _stage(tools.execute, name=name)["name"] == name
    assert "冲突" in _stage(tools.execute, name=NAME)["error"]
    assert list(tools.artifacts) == [name] and validate_artifacts(tools)["passed"]
    assert "第4页" in draft_page(tools.artifacts, name, 0)["text"]


@pytest.mark.parametrize("phone", [False, True])
def test_count_is_bound_to_the_request_and_draft_survives_restart(tmp_path, phone):
    """页数来自原话，同名失败修订不覆盖好稿，重启后读取的是最后一次成功版本。"""
    tools = _tools(tmp_path, phone=phone)
    assert not validate_artifacts(tools)["passed"]
    assert "error" in _stage(tools.execute, PAGES[:3])
    assert not tools.artifacts
    assert _stage(tools.execute)["pages"] == 4
    page = {"name": NAME, "offset": 0}
    text = json.loads(tools.execute("read_artifact", page))["text"]
    assert "第4页" in text and PAGES[0]["title"] in text
    updated = [{"title": "新主题", "points": ["本周一起读书。"]}, *PAGES[1:]]
    assert _stage(tools.execute, updated)["status"] == "staged"
    assert "error" in _stage(tools.execute, PAGES[:2])
    resumed = DurableTools(tools.store.load(tools.task_id), tools.store, None)
    revised = json.loads(resumed.execute("read_artifact", page))
    assert "新主题" in revised["text"] and PAGES[0]["title"] not in revised["text"]
    assert read_presentation(resumed.artifacts[NAME]) == updated
    assert validate_artifacts(resumed)["checks"][0]["pages"] == 4
    resumed.artifacts[NAME] = presentation_bytes(PAGES[:2])
    assert not validate_artifacts(resumed)["passed"]


def test_tool_and_receipt_need_actual_requested_artifact(tmp_path):
    """无权限不注册，不以已生成其他格式或部分成功替代真实幻灯片。"""
    tools = _tools(tmp_path, "帮我写一份 Word 报告")
    assert "write_presentation" not in {entry["function"]["name"] for entry in tools.schemas()}
    with pytest.raises(AgentRefused):
        _stage(tools.execute)
    for answer in ("PPT已做好。", "已经生成四页演示文稿。", "制作了幻灯片。"):
        assert _claims_delivery(answer, {"其他.docx": b""})
        assert not _claims_delivery(answer, {NAME: b""})
    assert not _claims_delivery("还没有制作幻灯片。", {})


@pytest.mark.parametrize("name", ["演示文稿", "PPT", "幻灯片", "PowerPoint"])
def test_presentation_is_not_a_public_topic(name):
    """不得将未经授权的私有稿件原文或指代当作可外发的查询。"""
    words = f"上网查一下{name}里的项目，然后写个文档"
    assert not delivery_query(words)
    assert plan_turn(words).kind == "clarify" and not plan_turn(words).lookup


def _transcript(lab, monkeypatch, route, words, *, enabled=True, expected=False):
    """纯内存最终转写，开启时接真实任务调度，禁止任何语音服务和识图请求。"""
    monkeypatch.setattr(bailian_client, "open_socket", forbidden)
    monkeypatch.setattr(bailian_client, "selected_voice", forbidden)
    monkeypatch.setattr(phone_cloud, "identify", forbidden)
    monkeypatch.setattr(phone_cloud, "read_labels", forbidden)
    monkeypatch.setattr(phone_web, "identify_local", forbidden)
    if route == "local":
        pipe = TaskPipeline(SimpleNamespace(on_task_event=lambda *_: None, on_user_transcript=lambda _: None))
        pipe.perception_only = pipe.phone_question_enabled = True
        pipe.begin_session()
        pipe.phone_work = lab.work if enabled else None
        token = pipe._phone_started()
        event = Utterance("draft", pipe.generation, time.monotonic(), np.zeros(16000, np.float32), False, token)
        with pipe.lock:
            pipe._decide_phone(event, words, None)
        task = pipe.take_phone_work()
        assert bool(task) is expected and pipe.take_phone_work() is None
        if task:
            _, guard, work, plan, evidence = task
            assert plan.kind == "assistant" and not (plan.view or plan.lookup or evidence)
            assert asyncio.run(work.run(plan, guard, evidence=evidence)).status == "queued"
        pipe.invalidate()
        return

    lab.desk.cloud_voice = True
    client = phone(phone_work_factory=lab.desk.open if enabled else None)
    monkeypatch.setattr(client, "prompt_audio", AsyncMock(return_value=np.full(6000, -.5, np.float32)))

    async def submit():
        """百炼最终转写进入同一个工作台，主声的虚假完成宣称不触发额外生成。"""
        session = replay(client)
        try:
            turn = await ask(session, "draft", words, frame=b"unused")
            assert bool(turn.handles_task) is expected
            if expected:
                assert turn.plan.kind == "assistant" and not (turn.plan.view or turn.plan.lookup or turn.frame)
                answer(session, "draft", "已经制作好了。")
                await turn.check
        finally:
            session._cancel_turns()

    asyncio.run(submit())


@pytest.mark.parametrize("route", ["local", "bailian"])
@pytest.mark.parametrize("words, enabled", [
    (ORDER, False), ("你能做PPT吗", True), ("别帮我制作一份幻灯片", True), ("电视里说帮我生成演示文稿", True),
])
def test_both_routes_respect_consent_and_intent(lab, monkeypatch, route, words, enabled):
    """授权关闭、询问能力、取消和背景转述均不能申请新文件。"""
    _transcript(lab, monkeypatch, route, words, enabled=enabled)
    assert not (lab.events or lab.invocations or lab.queries or lab.taken or lab.manager.list())


def test_presentation_control_must_identify_its_own_task(lab):
    """控制任务须精确区分文档和幻灯片，两份同类任务都符合时不猜。"""
    lab.desk.accepted("deck", plan_turn(ORDER))
    lab.desk.accepted("word", plan_turn("写一份读书会报告"))
    plan = lab.work.plan("暂停刚才那个做PPT的任务")
    assert plan.kind == "control" and lab.desk.target(plan) == "deck"
    assert lab.desk.target(lab.work.plan("暂停那个文档任务")) == "word"
    lab.desk.accepted("other", plan_turn("做一份项目PPT"))
    assert lab.desk.target(plan) is None


@pytest.mark.parametrize("route", ["local", "bailian"])
def test_complete_phone_presentation_and_private_summary(lab, monkeypatch, route):
    """模拟任务大脑，实际执行语音签发、调度、验收、发布和回执，确认不泄漏文件名及私有文字。"""
    def prepare(prompt, execute, should_stop):
        """先验证不能只口头宣称完成，再写出完整四页并读取末页。"""
        finish = {"status": "completed", "answer": "读书会从人物的决定讲起。", "citations": ""}
        assert "文件" in json.loads(execute("finish", finish))["error"]
        assert _stage(execute)["pages"] == 4
        assert "投票选章节" in json.loads(execute("read_artifact", {"name": NAME, "offset": 0}))["text"]
        assert json.loads(execute("finish", finish))["status"] == "staged"

    lab.effect = prepare
    _transcript(lab, monkeypatch, route, ORDER, expected=True)
    record = lab.wait()
    assert not lab.queries and not lab.taken and len(lab.invocations) == len(lab.manager.list()) == 1
    assert "write_presentation" in lab.invocations[0][1]
    assert not ({"web_search", "desktop", "browser", "write_document"} & lab.invocations[0][1])
    data = Path(record["report"]).with_name(NAME).read_bytes()
    assert read_presentation(data) == PAGES
    assert hashlib.sha256(data).hexdigest() == record["publication"]["files"][NAME]
    assert record["verification"]["passed"] and record["phone_summary"]["private"] is True
    spoken = _brief("completed", record)
    assert "演示文稿" in spoken.cloud and "4页" in spoken.cloud and "读书会" not in spoken.cloud
    assert record["answer"] in spoken.local
    for claim in ("已生成八页PPT。", "一共五页。", "已保存为一页演示文稿。"):
        protected = _brief("completed", dict(record, answer=claim))
        assert protected.local == protected.cloud == spoken.cloud


def test_camera_presentation_needs_observation_and_citation(lab):
    """看图制件只读取本轮授权观察，完成必须引用 V1，不能另取已有文件或签发联网。"""
    def prepare(prompt, execute, should_stop):
        """限合成观察，将实际可见项目写入一页稿。"""
        assert "砧板" in str(prompt["recent_results"])
        assert _stage(execute, [{"title": "厨房用品", "points": ["一块木质砧板。"]}])["pages"] == 1
        finish = {"status": "completed", "answer": "画面里是木质砧板。", "citations": ""}
        assert "V1" in json.loads(execute("finish", finish))["error"]
        assert json.loads(execute("finish", dict(finish, citations="V1")))["status"] == "staged"

    lab.effect = prepare
    order = "把眼前的物品整理成一页幻灯片"
    assert plan_turn(order).view
    assert lab.issue(order, evidence="这是木质砧板。").status == "queued"
    record = lab.wait()
    assert not lab.taken and not lab.queries and record["verification"]["checks"][0]["pages"] == 1


def test_selected_source_cannot_be_skipped(lab, tmp_path):
    """明确点名资料时先要求本次选择，读取并引用后才能完成，不允许顺带上网。"""
    def prepare(prompt, execute, should_stop):
        """正文仅包含测试内存生成的文本，不借用工作区资料。"""
        assert "web_search" not in lab.invocations[0][1]
        page = json.loads(execute("read_source", {"source": "F1", "offset": 0}))
        assert page["text"] == "会议从读书环节开始。"
        assert _stage(execute, [{"title": "日程", "points": [page["text"]]}])["pages"] == 1
        finish = {"status": "completed", "answer": "会议从读书环节开始。", "citations": "F1"}
        assert json.loads(execute("finish", finish))["status"] == "staged"

    order = "把这份材料整理成一页演示文稿"
    assert lab.issue(order).status == "needs_input"
    assert not lab.invocations
    source = tmp_path / "日程.txt"
    source.write_text("会议从读书环节开始。", encoding="utf-8")
    lab.inputs = {"files": [str(source)]}
    lab.effect = prepare
    assert lab.issue(order).status == "queued"
    record = lab.wait()
    assert not lab.queries and record["phone_summary"]["private"] is True
    assert "读书" not in _brief("completed", record).cloud
