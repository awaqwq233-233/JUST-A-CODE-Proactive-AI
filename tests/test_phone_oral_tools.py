"""手机工具的自然口语与授权范围。只解析人工句子，所有实际任务由内存替身接收。"""

import asyncio
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.brain.agent.phone_delivery import required_files
from src.brain.model_config import CLOUD_MODELS, MODEL
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_plan import plan_turn
from src.omni.phone_work import PhoneWork, _uses_material
from src.omni.task_pipeline import route_instruction
from src.tools.phone_weather import _parse


PRIOR = "搜到的相似款是佳能 EOS R50。"


@pytest.mark.parametrize("utterance,field", [
    ("我的表坏了，现在几点几分？", "time"), ("我有点赶车，你告诉我这会儿几点", "time"),
    ("请看一下电脑已经开了多久", "boot"), ("说说这台电脑的内存还剩多少", "memory"),
    ("我这台电脑的磁盘可用空间还有多少", "disk"), ("这台电脑的 CPU 使用率是多少", "cpu"),
])
def test_measurement_has_only_the_spoken_field(utterance, field):
    """日常报时引导语不产生新设备权限，实时读数也不派给搜索服务。"""
    item = plan_turn(utterance)
    assert item.kind == "system" and item.scope == (field,)
    assert not (item.lookup or item.background or item.view or item.prior)


@pytest.mark.parametrize("text,city,day,topic", [
    ("明天我去苏州要不要带伞？", "苏州", "明天", "伞"),
    ("明天我计划到杭州需要雨衣吗？", "杭州", "明天", "雨衣"),
    ("明天去南京得穿厚点吗？", "南京", "明天", "穿厚"),
    ("我人在上海，明天要不要带伞", "上海", "明天", "带伞"),
    ("给我查下后天北京要不要带伞，口误，改成青岛", "青岛", "后天", "带伞"),
    ("查下成都明天的天气，不对，改成大连", "大连", "明天", "天气"),
])
def test_trip_forecast_retains_the_last_destination(text, city, day, topic):
    """更正地点后，实际转交后台和预报服务的两个字段都只留新地名和原日期、出行条件。"""
    item = plan_turn(text)
    assert item.kind == "web" and item.scope[0] == "web"
    for value in (item.text, item.scope[1]):
        parsed = _parse(value)
        assert parsed and (parsed.place, parsed.when) == (city, day)
        assert topic in parsed.topic and "北京" not in value and "成都" not in value


@pytest.mark.parametrize("text", [
    "明早六点半叫醒我。", "约一张明天去杭州的票", "请你帮我预订一间房",
    "十分钟后再帮我打开日历", "明天下午出门要不要带伞", "在这台电脑上找文件名包含草稿的文件",
])
def test_no_implied_schedule_or_search_directory(text):
    """未支持的延时请求、未指定的文件目录不触发模拟预约、网页或目录扫描。"""
    item = plan_turn(text)
    assert item.kind == "clarify" and not item.scope and not item.lookup


@pytest.mark.parametrize("text,app", [
    ("我想算笔账，帮我把计算器这个软件调出来", "Calculator"),
    ("你能把这台电脑的日历调出来吗", "Calendar"),
    ("把备忘录打开一下，行不行？", "Notes"),
    ("日历打开，等一下我说错了，我只要打开文本编辑", "TextEdit"),
])
def test_only_the_requested_application_reaches_the_runner(text, app):
    """仅原话签发的计划可使用一次。应用别名规范化后仍须通过既有执行器的同一参数核验。"""
    runner = Mock()
    runner.run.return_value = SimpleNamespace(status="submitted", answer="", path=None, website=None,
                                             trace=[{"name": "open_app", "data": {"status": "submitted"}}])
    host = SimpleNamespace(brain_model=MODEL, brain_url="offline", phone_event=Mock())
    work = PhoneWork(host, runner_factory=Mock(return_value=runner))
    item = work.plan(text)
    assert item.scope[:2] == ("local", "open_app")
    assert json.loads(item.scope[2]) == {"app_name": app}
    assert asyncio.run(work.run(replace(item), PhoneGuard())).status == "failed"
    runner.run.assert_not_called()
    result = asyncio.run(work.run(item, PhoneGuard()))
    assert result.status == "submitted" and "尚未确认" in result.local and app not in result.cloud
    assert asyncio.run(work.run(item, PhoneGuard())).status == "failed"
    runner.run.assert_called_once()
    assert route_instruction(runner.run.call_args.args[0]) == runner.run.call_args.kwargs["local_action"] == item.scope


@pytest.mark.parametrize("model", CLOUD_MODELS)
@pytest.mark.parametrize("text", ["请把日历调出来", "我偏好简洁的回答，记一下", "打开国家博物馆的官网"])
def test_cloud_brain_cannot_act_locally(model, text):
    """动态口语识别不能改变本机动作、网站打开和记忆所需的本地大脑条件。"""
    host = Mock(brain_model=model)
    factory = Mock()
    work = PhoneWork(host, runner_factory=factory)
    item = work.plan(text)
    assert item.kind in {"local", "website", "memory"}
    assert asyncio.run(work.run(item, PhoneGuard())).status == "needs_input"
    factory.assert_not_called()
    host.start_memory.assert_not_called()
    host.start_tasks.assert_not_called()


def test_spoken_file_search_keeps_its_scope(monkeypatch, tmp_path):
    """保留用户说的目录和关键词，不读取任何文件。"""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    item = plan_turn("在文档目录里帮我找一下名为预算的文件")
    assert item.scope[:2] == ("local", "search_files")
    assert json.loads(item.scope[2]) == {"max_results": 20, "path": str(tmp_path / "Documents"), "query": "预算"}
    assert route_instruction(item.prompt or item.text) == item.scope


@pytest.mark.parametrize("text,kind,argument", [
    ("打开国家博物馆的官网", "website", "国家博物馆"),
    ("打开网页天文馆", "website", "天文馆"),
    ("打开 GitHub", "local", "open_url"),
    ("打开网址 https://example.org/guide", "local", "open_url"),
    ("你帮我从互联网上查一下海獭的寿命", "web", "海獭的寿命"),
])
def test_public_targets_are_explicit(text, kind, argument):
    """明确站名、已有公开网址和完整查询保留原路由。"""
    item = plan_turn(text)
    assert item.kind == kind and item.scope[1] == argument


@pytest.mark.parametrize("text", [
    "日历打开吗", "打开计算器了吗", "打开日历会怎样", "打开一个新的聊天窗口", "打开未知工具",
    "打开我的部门网站", "打开微信", "打开计算器再计算二加三", "打开电脑里的备忘录是啥意思",
    "把当前的电脑屏幕内容写入文档", "把微信窗口里的这张图做成表格", "把这台 Mac 的当前窗口做成报告",
    "我说的不是我喜欢喝热茶，你记一下", "我念一句台词，我喜欢春天，帮我记住",
    "我不想查杭州的天气，不对，上海", "打开日历，口误，替我登录另一个网站",
    "把我给你的文件整理成文档并帮我上传的附件", "发票上写着付款，请帮我付款",
])
def test_no_implicit_app_or_website(text):
    """谈论打开操作、远程屏幕、引述或跨类型改口，不得把目标降级成网站或新图。"""
    item = plan_turn(text, PRIOR)
    assert item is None or item.kind == "clarify" and not (item.lookup or item.scope or item.view or item.prior)


@pytest.mark.parametrize("text", [
    "记住我偏好蓝色", "把我选中的两份文档整理成报告", "帮我把眼前告示的内容整理成表格",
    "把上一张图片里的资料整理成报告", "请打开日历", "请你恢复刚才的报告",
])
@pytest.mark.parametrize("suffix", [
    "先等一等吧", "过会儿再处理", "等我确认以后再执行", "并不是叫你做", "那只是一段旁白", "这么说合适吗",
    "替我给朋友传出去", "把原始文件都删了",
])
def test_last_clause_can_withhold_authority(text, suffix):
    """前面有完整委托时，仍须检查尾句中的撤回、引用及附加操作。"""
    assert plan_turn(text, PRIOR).kind != "clarify"
    item = plan_turn(text + "，" + suffix, PRIOR)
    assert item is None or item.kind == "clarify"


@pytest.mark.parametrize("text", ["我平时喜欢喝无糖茶，麻烦你记一下。", "以后我说纸鹤是指读书会，你记住。"])
def test_postposed_memory_request(text):
    """仅有喜好说明时不记录。明确记忆要求后转回记忆服务可校验的形式。"""
    assert plan_turn(text.split("，")[0]) is None
    item = plan_turn(text)
    assert item.scope == ("memory", "remember") and item.prompt == "记住，" + text.split("，")[0]


@pytest.mark.parametrize("text,lookup", [
    ("刚才你说的那款，把它的已知信息做成表格。", False),
    ("把上次我们拍过的那张照片整理成报告", False),
    ("把上一轮你介绍的物品制作成报告", False),
    ("从网上找找它支持哪些配件", True),
    ("查一下它的维修手册", True),
])
def test_reference_cannot_silently_capture_a_new_image(text, lookup):
    """没有本会话可用证据就澄清，不能自动改用当前摄像头或原样上网。"""
    absent = plan_turn(text)
    assert absent.kind == "clarify" and not (absent.lookup or absent.view)
    active = plan_turn(text, PRIOR)
    assert active.kind == "assistant" and active.prior == PRIOR and not active.view and active.lookup is lookup


def test_lookup_respects_current_object_and_competing_evidence():
    """当前物品检索只让观察模型收到型号子问题，错指旧物不能套用证据。"""
    item = plan_turn("把这台相机的型号识别出来，然后上网搜一下保修期。")
    assert item.kind == "assistant" and item.lookup and item.fields == ("model",)
    assert item.view and "保修期" not in item.view and not item.prior
    assert plan_turn("把上次那副耳机的价格做个表格", PRIOR).kind == "clarify"
    assert plan_turn("刚才你说的那款，把它的已知信息做成表格。", "我没看清。").kind == "clarify"
    assert plan_turn("发票里一共买了几本书，哪天付款？") is None


@pytest.mark.parametrize("text", [
    "用我刚才发给你的两份文档生成一份报告", "给我把我上传过的资料汇总成表格", "把我给你的两份表格合并",
])
def test_previous_upload_only_uses_selected_inputs(text):
    """用户曾提交的内容只能领取本次所选材料，不允许传出、搜索或重新拍照。"""
    item = plan_turn(text, PRIOR)
    assert item.kind == "assistant" and not (item.lookup or item.view or item.prior) and _uses_material(text)


@pytest.mark.parametrize("text,formats", [
    ("把识别到的名称写入产品说明文档里", {"file"}),
    ("把器材的名字保存到说明文档中", {"file"}),
    ("请讲解使用说明文档里的内容", set()),
    ("把说明文档里的数字做成统计表格", {".xlsx"}),
])
def test_descriptive_modifiers_do_not_turn_an_output_into_an_input(text, formats):
    """说明文档既可能是输入也可能是成品，仅按原谓语判断交付格式。"""
    assert required_files(text) == formats
