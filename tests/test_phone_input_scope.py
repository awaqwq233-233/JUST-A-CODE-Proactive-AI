"""随身两路语音的资料与操作授权。只验派单及工具清单，不启动模型、微信或电脑操作。"""

import asyncio
from unittest.mock import Mock

import pytest

from src.brain.agent.durable import DurableTools
from src.brain.agent.phone_jobs import requested_chats
from src.brain.agent.task_store import TaskStore
from src.brain.model_config import CLOUD_MODELS, LOCAL_MODELS, MODEL, SMALL_MODEL
from src.omni.desktop_runtime import GatewayRuntime
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_work import PhoneDesk
from src.tools.wechat import explicit_chat_names


def session(inputs, *, model=MODEL, cloud_voice=False):
    """沿用真实领取与归还逻辑，将调度器替换为只记录提交参数的内存接收端。"""
    host = GatewayRuntime(context=object())
    host.brain_model = model
    host.set_task_inputs(inputs)
    host.start_tasks = Mock()
    host.start_tasks.return_value.submit.return_value = "synthetic"
    return PhoneDesk(host, cloud_voice=cloud_voice).open()


def ask(work, text):
    """通过话轮签发和一次性验签，不直接调用内部派单方法。"""
    plan = work.plan(text)
    assert plan and plan.kind == "assistant", text
    return asyncio.run(work.run(plan, PhoneGuard()))


def tool_specs(work, tmp_path):
    """仅在临时目录冻结受理参数并组装工具清单，无调度线程或工具调用。"""
    call = work.host.start_tasks.return_value.submit.call_args
    store = TaskStore(tmp_path / "tasks")
    record = store.create(*call.args, **call.kwargs)
    return {item["function"]["name"]: item["function"] for item in DurableTools(record, store, None).schemas()}


@pytest.mark.parametrize("cloud_voice", [False, True])
@pytest.mark.parametrize("text,keys,tool", [
    ("点击授权的应用中的按钮", ("apps",), "desktop"),
    ("在授权的应用里点击确认", ("apps",), "desktop"),
    ("点击授权的网站上的提交按钮", ("origins",), "browser"),
    ("在我授权的网站上点击确认", ("origins",), "browser"),
    ("在授权的目录里修改说明文件", ("workspace", "edit"), "stage_edit"),
    ("修改授权的文件里的错别字", ("workspace", "edit"), "stage_edit"),
    ("在授权的目录中执行测试", ("workspace", "runtimes"), "workspace_run_code"),
    ("请在授权的目录里运行测试", ("workspace", "runtimes"), "workspace_run_code"),
])
def test_only_requested_scope_reaches_task(tmp_path, cloud_voice, text, keys, tool):
    """语序不影响授权领取。无关资料留给下一项任务，其他操作权限不随之续用。"""
    actions = {"apps": ["org.example.synthetic"], "origins": ["https://example.invalid"],
               "workspace": str(tmp_path), "edit": True, "runtimes": ["python"]}
    materials = {"text": "无关文字", "files": ["未引用的合成附件.txt"], "directories": ["未引用的合成目录"]}
    work = session(dict(materials, actions=actions), cloud_voice=cloud_voice)
    assert ask(work, text).status == "queued"
    submit = work.host.start_tasks.return_value.submit
    assert submit.call_args.kwargs["inputs"] == {"actions": {key: actions[key] for key in keys}}
    assert work.host.task_inputs == materials
    specs = tool_specs(work, tmp_path)
    assert set(specs) & {"desktop", "browser", "stage_edit", "workspace_run_code", "web_search", "read_wechat"} == {tool}
    if tool == "workspace_run_code":
        assert specs[tool]["parameters"]["properties"]["runtime"]["enum"] == ["python"]
    assert ask(work, text).status == "needs_input"
    assert submit.call_count == 1 and work.host.task_inputs == materials
    assert ask(work, "整理我刚才选中的资料").status == "queued"
    assert submit.call_args.kwargs["inputs"] == materials and not work.host.task_inputs


@pytest.mark.parametrize("text", [
    "点击授权的应用中的按钮", "在授权的目录中执行测试", "在授权的目录里修改说明文件",
    "在授权的网站上查找标题", "在授权的目录里执行测试的方法", "在授权的网站上点击确认并修改授权的文件",
    "在授权的应用里点击率是多少", "点击授权的网站上的提交按钮的步骤是什么",
])
def test_missing_or_ambiguous_grant_never_consumes_text(text):
    """仅选目录不能编辑或运行，未授权应用和多目标也不能改按普通资料任务受理。"""
    inputs = {"actions": {"workspace": "合成目录", "edit": False, "runtimes": [],
                          "origins": ["https://example.invalid"]}, "text": "无关文字"}
    work = session(inputs)
    assert ask(work, text).status == "needs_input"
    work.host.start_tasks.return_value.submit.assert_not_called()
    assert work.host.task_inputs == inputs


@pytest.mark.parametrize("text", ["在授权的目录中执行测试的步骤是什么", "在授权的目录中执行测试的结果如何"])
def test_discussing_tests_does_not_issue_runtime_permission(text):
    """即使本地已选择可用的解释器，问步骤或结果也不能执行测试。"""
    inputs = {"actions": {"workspace": "合成目录", "runtimes": ["python"]}}
    work = session(inputs)
    assert ask(work, text).status == "needs_input"
    work.host.start_tasks.assert_not_called()
    assert work.host.task_inputs == inputs


def test_mixed_request_requires_explicit_material_and_grant():
    """同一句明确要求粘贴资料与应用操作时，任一缺失都不能代替另一项权限。"""
    text = "在授权的应用里输入我粘贴的文字"
    actions = {"apps": ["org.example.synthetic"]}
    for inputs in ({"text": "合成文字"}, {"actions": actions}):
        work = session(inputs)
        assert ask(work, text).status == "needs_input"
        work.host.start_tasks.return_value.submit.assert_not_called()
        assert work.host.task_inputs == inputs
    work = session({"text": "合成文字", "actions": actions})
    assert ask(work, text).status == "queued"
    assert work.host.start_tasks.return_value.submit.call_args.kwargs["inputs"] == {"text": "合成文字", "actions": actions}
    assert not work.host.task_inputs


@pytest.mark.parametrize("success", [False, True])
@pytest.mark.parametrize("change", ["none", "clear", "replace", "switch"])
def test_inflight_reservation_does_not_restore_stale_inputs(change, success):
    """模拟受理期间的清空、替换和模型切换，完成与异常路径均不能覆盖较新的选择。"""
    initial = {"text": "原资料", "actions": {"apps": ["org.example.synthetic"]}}
    work = session(initial)
    host = work.host

    def submit(*args, **kwargs):
        """在工作线程持有领取凭证期间模拟用户的后续操作。"""
        if change == "clear":
            host.set_task_inputs({})
        elif change == "replace":
            host.set_task_inputs({"text": "新资料"})
        elif change == "switch":
            host.select_brain(SMALL_MODEL)
        if not success:
            raise RuntimeError("合成受理失败")
        return "synthetic"

    host.start_tasks.return_value.submit.side_effect = submit
    ask(work, "点击授权的应用中的按钮")
    host.start_tasks.return_value.submit.assert_called_once()
    expected = {"none": {"text": "原资料"} if success else initial, "clear": {}, "replace": {"text": "新资料"}, "switch": {}}
    assert host.task_inputs == expected[change]


@pytest.mark.parametrize("cloud_voice", [False, True])
@pytest.mark.parametrize("model", LOCAL_MODELS)
@pytest.mark.parametrize("text", [
    "帮我把微信合成测试群的消息整理成表格", "帮我总结微信合成测试群里的消息",
    "将微信里合成测试群的聊天内容整理成表格", "把微信合成测试群中的已加载消息汇总成表格",
    "分析微信合成测试群内的消息",
])
def test_wechat_exact_scope_reaches_local_schema(tmp_path, model, cloud_voice, text):
    """前后置动词均只给本机开放唯一同名会话，不启用历史分页、外查或无关资料。"""
    work = session({"text": "无关文字"}, model=model, cloud_voice=cloud_voice)
    assert ask(work, text).status == "queued"
    assert work.host.task_inputs == {"text": "无关文字"}
    assert work.host.start_tasks.return_value.submit.call_args.kwargs["inputs"] == {}
    specs = tool_specs(work, tmp_path)
    assert specs["read_wechat"]["parameters"]["properties"]["chat"]["enum"] == ["合成测试群"]
    assert not set(specs) & {"read_wechat_history", "web_search", "read_web_page"}


@pytest.mark.parametrize("model", CLOUD_MODELS)
@pytest.mark.parametrize("text", [
    "帮我把微信合成测试群的消息整理成表格", "帮我总结微信合成测试群的消息",
    "整理我粘贴的微信合成群的消息", "把微信甲群和乙群的消息整理成表格",
    "把微信合成会话消息整理成表格", "在授权的文件里修改历史",
    "在授权的应用里输入我粘贴的文字", "在授权的目录里修改说明文件", "在授权的网站上查找标题",
])
def test_cloud_brain_cannot_receive_local_scope(model, text):
    """任务模型与语音线路的授权独立，拒绝在调度前完成，正文及会话名不交给云端任务。"""
    work = session({"text": "无关文字"}, model=model)
    result = ask(work, text)
    assert result.status == "needs_input" and "合成" not in result.cloud and "无关文字" not in result.cloud
    work.host.start_tasks.assert_not_called()
    assert work.host.task_inputs == {"text": "无关文字"}


@pytest.mark.parametrize("text", [
    "把微信甲群和乙群的消息整理成表格", "把微信合成群的聊天内容研究组里的消息整理成表格",
    "把微信合成群的消息整理功能写成报告", "总结微信合成群的消息通知功能", "把微信合成会话消息整理成表格",
])
def test_ambiguous_chat_is_not_silently_shortened(text):
    """拒绝把会话名内部的语法片段当成结尾，后置功能说明也不能签发授权。"""
    assert not requested_chats(text)
    work = session({"text": "无关文字"})
    assert ask(work, text).status == "needs_input"
    work.host.start_tasks.assert_not_called()


def test_wechat_names_with_message_words_remain_exact():
    """多处分界需要引号，含“聊天内容”的完整名称不能误指同前缀的群。"""
    assert explicit_chat_names("总结微信合成群的聊天内容研究组里的消息") == []
    assert explicit_chat_names("总结微信合成群的聊天内容研究组") == []
    assert explicit_chat_names("总结微信合成群的聊天内容整理组") == []
    assert explicit_chat_names("总结微信「合成群的聊天内容研究组」里的消息") == ["合成群的聊天内容研究组"]
    assert explicit_chat_names("总结微信聊天内容研究组里的消息") == ["聊天内容研究组"]


@pytest.mark.parametrize("text", ["整理我粘贴的微信合成群的消息", "写一份微信消息通知指南"])
def test_product_or_supplied_text_never_grants_wechat(tmp_path, text):
    """已有文字和产品介绍均不允许直接访问微信。"""
    work = session({"text": "合成文字"})
    assert ask(work, text).status == "queued"
    assert "read_wechat" not in tool_specs(work, tmp_path)
    assert bool(work.host.task_inputs) == ("粘贴" not in text)
