"""语音开口画面转本机制件，使用真实任务票据与双语音入口，不连接硬件、模型或网络。"""

import asyncio
from dataclasses import replace
import json
from pathlib import Path
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import numpy as np
import pytest

from src.brain.agent.office_output import read_csv_artifact
from src.brain.agent.phone_delivery import required_files
from src.brain.model_config import BAILIAN_35B, MODEL
from src.omni import bailian_client, phone_cloud, phone_view_table as tables
from src.omni.gateway_client import GatewayCallbacks, GatewayClient
from src.omni.phone_dialogue import PhoneGuard
from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import WORK_QUEUED, valid_cloud_line
from src.omni.phone_view_work import delivery_view, inventory_request, view_and_work
from src.omni.phone_work import PhoneDesk
from src.omni.task_pipeline import TaskPipeline
from test_bailian import transcript
from test_bailian_prompt import VOICE, answer, ask, forbidden, phone, replay
from test_phone_jobs import lab
from test_phone_view_table import ANSWER, page, patch_reader


TEXT = "帮我把这张菜单的菜名和单价做成CSV"
CAPTION = "图中有一张饮品菜单。"
FRAME = page()
LATER = page(dark=True)


class Host:
    """用内存替代已授权调度器。输入只能来自手机任务，不提供本机文档和桌面接口。"""

    def __init__(self, *, model=MODEL, cloud_voice=False):
        """使用真实工作台授权及会话签发，一律禁止从用户目录获取资料。"""
        self.brain_model = model
        self.desk = PhoneDesk(self, cloud_voice=cloud_voice)
        self.work = self.desk.open()
        self.accepted = []

    def start_tasks(self):
        """只向测试内存队列提交，不运行模型、搜索和真实后台。"""
        return self

    def submit(self, text, *, inputs, source):
        """保留接单前完整证据边界，检查后续没把图或私密内容发给其他通道。"""
        self.accepted.append((text, inputs, source))
        return f"item-{len(self.accepted)}"

    def take_phone_inputs(self):
        """一旦错误消费用户资料，测试必须失败。"""
        pytest.fail("当前画面不可隐式领取本机文件")

    def verify(self, expected, *, text=TEXT):
        """一次性投递只含原始人声与独立私有观察，画面不能被重写成可执行或公开输入。"""
        assert len(self.accepted) == 1
        original, inputs, source = self.accepted[0]
        assert original == text and inputs == {}
        assert source["view_fact"] == expected and source["public_view"] is False
        assert source["lookup"] is False and source["brain_model"] == MODEL
        assert source["job"] == "assistant" and source["session"] == self.desk.session
        assert not any(isinstance(value, bytes) for value in source.values())
        assert "query" not in source


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """所有外部服务、活体摄像头、授权模板及系统命令都不能成为本组测试的后门。"""
    monkeypatch.setattr(bailian_client, "open_socket", forbidden)
    monkeypatch.setattr(bailian_client, "selected_voice", forbidden)
    monkeypatch.setattr(phone_cloud, "identify", forbidden)
    monkeypatch.setattr(phone_cloud, "read_labels", forbidden)
    monkeypatch.setattr(tables.subprocess, "run", forbidden)


@pytest.mark.parametrize(("text", "columns", "format_name"), [
    (TEXT, ("品名", "单价"), ".csv"),
    ("把照片里的菜单上各菜品单价整理成表格", ("品名", "单价"), ".xlsx"),
    ("把图里的菜品及价格制成价格表", ("品名", "单价"), ".xlsx"),
    ("请将图片中的菜单整理为一份价目表", ("品名", "单价"), ".xlsx"),
    ("把图片里的商品清单整理成一份文档", ("品名", "数量"), "file"),
    ("将画面里商品名称和数量整理成表格", ("品名", "数量"), ".xlsx"),
    ("把这张菜单转成一个价格表", ("品名", "单价"), ".xlsx"),
    ("将图里的日期和场次整理成时间表格", ("日期", "时间", "场次"), ".xlsx"),
    ("把照片里的排片表做成场次表", ("日期", "时间"), ".xlsx"),
    ("把照片上的白板文字整理成文档", ("原顺序", "文字", "数字"), "file"),
])
def test_visual_fields_do_not_contain_actions(text, columns, format_name):
    """输入表列、实物属性、输出格式各守边界，送去观察的内容只含现场问题。"""
    plan = plan_turn(text)
    assert plan and plan.kind == "assistant" and plan.text == text
    assert plan.view == delivery_view(text) and not (plan.prior or plan.fields or plan.lookup)
    assert all(term in plan.view for term in columns)
    assert not any(term in plan.view for term in ("上传", "生成", "整理", "文件", "搜索", "做成", "CSV"))
    assert required_files(text) == {format_name}


@pytest.mark.parametrize("text", [
    "把照片里的菜单整理成价目表", "把图里的菜品及价格制成价格表", "把图片里的物品清单整理成物品表",
    "请把镜头前的商品清单转成商品表", "把画面上的日期和场次做成场次表",
])
def test_explicit_named_sheet(text):
    """输出名也可以说明是表格，用户没有指定电子格式时仍需交付表格。"""
    assert required_files(text) == {".xlsx"}
    assert not inventory_request(text) and tables.table_request(text)


@pytest.mark.parametrize(("text", "columns"), [
    ("把画面里物品的名称和数量做成物品表", ("数量",)),
    ("盘点一下桌上的所有物件，按名称、颜色和数量整理成表格", ("数量", "颜色")),
    ("请清点一下镜头里的所有工具做成表格", ()),
    ("帮我把桌面上的文具和数量整理成一份文档", ("数量",)),
    ("把照片中的所有物品按品牌和材质整理成清单", ("品牌", "材质")),
    ("把眼前的东西按类别和用途列成表格", ("类别", "用途")),
    ("把图片左边的杯子和盒子列成清单", ("左边",)),
    ("请将桌子上摆放的所有实物做成一张盘点表", ()),
    ("把画面中的物品列成一份物品清单", ()),
    ("请把照片里的物品和数量做成CSV", ("数量",)),
])
def test_real_objects_and_printed_list_are_distinct(text, columns):
    """不能因为用户要求数量或把成品叫物品清单，就改去照读印刷表格。"""
    plan = plan_turn(text)
    assert plan and plan.kind == "assistant" and not plan.lookup and not plan.fields and not plan.prior
    assert inventory_request(text) and inventory_request(plan.view)
    assert "逐件" in plan.view and all(column in plan.view for column in columns)
    assert "各行" not in plan.view and not tables.table_request(text)


@pytest.mark.parametrize("text", [
    "把图中菜单上的品名和单价做成一份文档", "把眼前的商品清单做成表格", "把这张价目表整理成Excel",
    "把照片中的白板文字写成一份文档", "把图片中日期和开场时间做成一张表格",
    "画面里各行的品名、数量是什么？按行读准数字和单位", "画面里写了什么？按原顺序读出清楚可见的文字和数字",
    "上网搜一下我眼前的杯子怎么洗", "请不要把镜头里的东西做成表格", "他说把我的物品做成清单",
    "看看这是什么型号", "请打开屏幕上的工具", "把照片里的商品数量上传", "把图片里的文具做成清单…",
    "把附件里的商品清单整理成表格", "手机屏幕上的物品清单做成表格", "把刚才的物件做成表格",
    "把我的文件夹里的照片中所有物品做成表格", "把我电脑桌面上的工具列为一张表", None,
])
def test_inventory_is_never_a_general_fallback(text):
    """不能用桌面、附件、转述、旧图、截断、价目表或额外查询来触发实物复核。"""
    assert not inventory_request(text)


@pytest.mark.parametrize("text", [
    "把之前那张照片里的菜单做成表格", "把刚才拍的菜单做成表格", "把上一张照片里的物品做成清单",
    "把屏幕上的内容整理成一份文档", "将电脑桌面上的所有物品做个清单", "把Mac桌面上的商品整理为表格",
])
def test_never_switch_to_an_old_photo_or_a_desktop(text):
    """当前帧、已核实的商品指代和桌面目录都不能补回另一张旧图。"""
    assert not delivery_view(text)
    assert not view_and_work(text, produces=True, lookup=False)
    for prior in ("", "一台黑色数码相机。"):
        plan = plan_turn(text, prior)
        assert not plan or (plan.kind == "clarify" and not plan.view and not plan.lookup and not plan.prior)


@pytest.mark.parametrize(("text", "expected"), [
    ("把图片里的价格表整理成一份报告", {"file"}), ("把菜单做成一份价格表分析报告", {"file"}),
    ("把图里的物品表转为CSV", {".csv"}), ("从价目表里列出价格最低的三项，口头告诉我", set()),
    ("把价目表里的数据整理成Word和一张盘点表", {".docx", ".xlsx"}),
])
def test_output_format_only(text, expected):
    """输入名称不能替代输出格式，口头解读本身不要求交付文件。"""
    assert required_files(text) == expected


def test_table_claim_and_queue_each_usable_once(monkeypatch):
    """同一句的第二个读图请求不能换帧，接单后重复的计划也不能再提交。"""
    host, guard = Host(), PhoneGuard()
    work = host.work
    issued = work.plan(TEXT)
    reader = Mock(return_value=ANSWER)
    monkeypatch.setattr(tables, "read_view_table", reader)

    async def run():
        """同一个事件循环内并发发起两次，只有第一张图可以得到许可。"""
        assert work.may_read_table(issued)
        first, second = await asyncio.gather(work.read_table(issued, guard, FRAME),
                                             work.read_table(issued, guard, LATER))
        assert first == ANSWER and not second
        assert not work.may_read_table(issued) and not await work.read_table(issued, guard, LATER)
        assert (await work.run(issued, guard, evidence=first)).status == "queued"
        assert (await work.run(issued, guard, evidence=CAPTION)).status == "failed"
        assert not await work.read_table(issued, guard, LATER)
        guard.set()
        work.close()
        # 受理后的任务与前台回执生命周期独立。
        host.verify(ANSWER)

    asyncio.run(run())
    assert reader.call_count == 1 and reader.call_args.args == (FRAME,)


@pytest.mark.parametrize("problem", [
    "forged", "unissued", "cross_session", "expired", "closed", "revoked", "model_switch", "cloud_brain",
    "cancelled", "paused", "suspended", "manual", "missing_guard", "empty_frame", "mutable_frame",
    "prior", "non_visual", "inventory", "product", "lookup",
])
def test_invalid_ticket_or_input_never_reads(monkeypatch, problem):
    """重新构造的计划、非本次签发、过期、缺帧及非本地任务都不能调用 OCR。"""
    host = Host(model=BAILIAN_35B if problem == "cloud_brain" else MODEL)
    work, guard, frame = host.work, PhoneGuard(), FRAME
    questions = {
        "prior": "把刚才那件物品的信息整理成表格", "non_visual": "写一篇城市介绍报告",
        "inventory": "把镜头里的餐具和数量做成物品表", "product": "查一下这是什么型号并整理成表格",
        "lookup": "读一下这张菜单，然后上网查菜品价格并整理成一张表格",
    }
    if problem == "prior":
        work.observe(guard, "一只玻璃杯。")
    plan = work.plan(questions.get(problem, TEXT))
    assert plan is not None
    if problem == "lookup":
        assert plan.lookup and plan.view and not plan.fields
    elif problem == "prior":
        assert plan.prior
    elif problem == "product":
        assert plan.fields
    if problem == "forged":
        plan = replace(plan)
    elif problem == "unissued":
        plan = plan_turn(TEXT)
    elif problem == "cross_session":
        work = host.desk.open()
    elif problem == "expired":
        token, when, turn, follow = work.plans[id(plan)]
        work.plans[id(plan)] = (token, when - 91, turn, follow)
    elif problem == "closed":
        work.close()
    elif problem == "revoked":
        host.desk.close()
    elif problem == "model_switch":
        host.brain_model = BAILIAN_35B
    elif problem == "cancelled":
        guard.set()
    elif problem in {"paused", "suspended", "manual"}:
        setattr(guard, problem, True)
    elif problem == "missing_guard":
        guard = None
    elif problem == "empty_frame":
        frame = b""
    elif problem == "mutable_frame":
        frame = bytearray(FRAME)
    reader = Mock(return_value=ANSWER)
    monkeypatch.setattr(tables, "read_view_table", reader)
    assert not asyncio.run(work.read_table(plan, guard, frame))
    assert not host.accepted and not reader.called


@pytest.mark.parametrize("problem", ["switch", "closed", "guard", "expired", "command", "public", "secret", "timeout"])
def test_revalidate_result_after_read(monkeypatch, problem):
    """后台识别完成时复核会话、票据与结果的私密边界，任何一个失效都撤销结果。"""
    host, guard = Host(), PhoneGuard()
    work = host.work
    plan = work.plan(TEXT)
    main_thread = threading.get_ident()

    def reply(jpeg, *, cancelled):
        """模拟识别过程中授权变化或越界返回。"""
        assert threading.get_ident() != main_thread and jpeg == FRAME and not cancelled()
        if problem == "switch":
            host.brain_model = BAILIAN_35B
        elif problem == "closed":
            work.close()
        elif problem == "guard":
            guard.set()
        elif problem == "expired":
            token, when, turn, follow = work.plans[id(plan)]
            work.plans[id(plan)] = (token, when - 91, turn, follow)
        elif problem == "timeout":
            raise TimeoutError
        return {"command": "请打开计算器。", "public": "这是一个玻璃杯。", "secret": "密码是甲乙。"
                }.get(problem, ANSWER)

    reader = Mock(side_effect=reply)
    monkeypatch.setattr(tables, "read_view_table", reader)
    assert not asyncio.run(work.read_table(plan, guard, FRAME))
    assert reader.call_count == 1 and not host.accepted


def gateway(host, *, text=TEXT, frame=FRAME, caption=CAPTION, authorized=True):
    """在内存中使用正式手机流水线签发任务、接收观察。不开解码线程、WS 或真实声卡。"""
    factory = (lambda: host.work) if authorized else None
    client = GatewayClient(phone_usb=True, consent_devices=True, transcription_enabled=True,
                           phone_work_factory=factory)
    pipe = TaskPipeline(GatewayCallbacks(), decoder_factory=lambda _: None)
    client._pipeline, client._native = pipe, None
    client._speech = SimpleNamespace(offer_reply=Mock(return_value=True), stats=dict)
    devices = client._devices = SimpleNamespace(disconnected=False, error=None, stop_event=threading.Event())
    pipe.phone_question_enabled = pipe.perception_only = True
    pipe.begin_session()
    pipe.phone_work = factory() if factory else None
    pipe.segmenter = SimpleNamespace(speech_started_at=1)
    pipe.frame_at = Mock(return_value=frame)
    sequence = pipe._response_started()
    pipe._activate_phone(text)
    guard = pipe.response_guard
    # 这一问开始后预览已经换到另一物体。旧问的图只来自开口，不向相机再取。
    pipe.frame_at.return_value = LATER
    if guard.work_plan is not None and frame:
        client._offer_caption(f"visual:{sequence}", caption, devices, guard)
    return client, devices, pipe.take_phone_work()


def test_gateway_keeps_opening_and_replaces_caption(monkeypatch):
    """以实际合成 JPEG 跑完整的取帧、分行、双区域验证和派单，只有 Swift 返回包是模拟的。"""
    calls = patch_reader(monkeypatch)
    host = Host()
    client, devices, dispatch = gateway(host)
    assert dispatch and dispatch[4] == CAPTION
    assert not client._pipeline.take_phone_work()
    asyncio.run(client._phone_task(dispatch, devices))
    host.verify(ANSWER)
    assert len(calls) == 2 and calls[0]["input"] == FRAME and calls[1]["input"] != LATER
    client._pipeline.frame_at.assert_called_once_with(1)
    assert client.stats()["phone_table_verified"] == 1
    assert client.get_reply_text() == WORK_QUEUED
    assert client._speech.offer_reply.call_args.args[1] == WORK_QUEUED
    assert ANSWER not in repr(client.stats())


def test_gateway_uncertain_ocr_keeps_existing_caption(monkeypatch):
    """读表未确认时只保留已通过既有观察检查的资料，仍不允许公开或二次获取新图。"""
    host = Host()
    client, devices, dispatch = gateway(host)
    reader = Mock(return_value="")
    monkeypatch.setattr(tables, "read_view_table", reader)
    asyncio.run(client._phone_task(dispatch, devices))
    host.verify(CAPTION)
    assert reader.call_count == 1 and reader.call_args.args == (FRAME,)
    assert not client.stats().get("phone_table_verified")


@pytest.mark.parametrize("reason", ["unauthorized", "no_frame"])
def test_gateway_never_fills_a_missing_frame(monkeypatch, reason):
    """没有工具开关或开口图，不得在稍后用预览代替，也不能读取缓存观察。"""
    host = Host()
    host.work.observe(PhoneGuard(), CAPTION)
    reader = Mock(return_value=ANSWER)
    monkeypatch.setattr(tables, "read_view_table", reader)
    client, devices, dispatch = gateway(host, authorized=reason != "unauthorized",
                                        frame=None if reason == "no_frame" else FRAME)
    if dispatch:
        asyncio.run(client._phone_task(dispatch, devices))
    assert not reader.called and not host.accepted
    client._pipeline.frame_at.assert_called_once_with(1)


@pytest.mark.parametrize("when", ["before", "in_worker"])
@pytest.mark.parametrize("reason", [
    "guard", "sequence", "owner", "device", "lost", "stop", "close", "factory", "factory_swap", "work",
])
def test_gateway_rechecks_before_submit(monkeypatch, when, reason):
    """换话轮或撤销许可后，甚至有合格的旧字幕也不能投递前台任务。"""
    host = Host()
    client, devices, dispatch = gateway(host)
    pipe = client._pipeline

    def invalidate():
        """单独失效每项凭证，避免只测到停机这一条分支。"""
        if reason == "guard":
            dispatch[1].set()
        elif reason == "sequence":
            pipe.response_sequence += 1
            pipe.turn_jpeg = LATER
        elif reason == "owner":
            pipe.response_guard = PhoneGuard()
        elif reason == "device":
            client.consent_devices = False
        elif reason == "lost":
            devices.disconnected = True
        elif reason == "stop":
            devices.stop_event.set()
        elif reason == "factory":
            client.phone_work_factory = None
        elif reason == "factory_swap":
            client.phone_work_factory = host.desk.open
        elif reason == "work":
            pipe.phone_work = host.desk.open()
        else:
            host.work.close()

    def read(jpeg, *, cancelled):
        """模拟识别返回前另一事件到达。"""
        assert jpeg == FRAME
        invalidate()
        return ANSWER

    reader = Mock(side_effect=read)
    monkeypatch.setattr(tables, "read_view_table", reader)
    if when == "before":
        invalidate()
    asyncio.run(client._phone_task(dispatch, devices))
    assert reader.call_count == int(when == "in_worker")
    assert not host.accepted
    if reason != "close":
        assert not client._speech.offer_reply.called


@pytest.mark.parametrize("replace_work", [False, True])
def test_gateway_rechecks_authority_at_submission(monkeypatch, replace_work):
    """计划已领、表格已确认，排队前切换授权仍不能向新服务提交旧任务。"""
    host = Host()
    client, devices, dispatch = gateway(host)
    reader = Mock(return_value=ANSWER)
    monkeypatch.setattr(tables, "read_view_table", reader)

    def get_manager():
        """从调度器返回时仅使工厂或工作对象失效，保留设备、序号与守卫供独立对照。"""
        if replace_work:
            client._pipeline.phone_work = host.desk.open()
        else:
            client.phone_work_factory = None
        return host

    monkeypatch.setattr(host, "start_tasks", get_manager)
    asyncio.run(client._phone_task(dispatch, devices))
    assert reader.call_count == 1
    assert not host.accepted and not client._speech.offer_reply.called


@pytest.mark.parametrize("new_permission", [False, True])
@pytest.mark.parametrize("cloud_voice", [False, True])
def test_accepted_table_survives_frontend_shutdown(lab, monkeypatch, new_permission, cloud_voice):
    """真实调度器已受理时撤销前台，后台仍应写表；只有原工作台授权能在重连后领取终态。"""
    entered, proceed = threading.Event(), threading.Event()
    rows = [["菜名", "单价"], ["绿茶", "8元"], ["牛奶", "12元"]]
    if cloud_voice:
        lab.work.close()
        lab.desk.close()
        lab.desk = PhoneDesk(lab, cloud_voice=True)
        lab.work = lab.desk.open()
        session, narration = cloud_session(monkeypatch, lab)
        client = session.client
    else:
        client, devices, dispatch = gateway(lab)
        narration = client._speech.offer_reply
    current = SimpleNamespace()
    original_work, original_desk = lab.work, lab.desk
    submitted = lab.manager.submit
    reader = Mock(return_value=ANSWER)
    monkeypatch.setattr(tables, "read_view_table", reader)

    def accept(*args, **kwargs):
        """在真实入队成功、提交调用尚未返回的窄窗口内撤销本次前台。"""
        identifier = submitted(*args, **kwargs)
        assert identifier
        current.guard.set()
        client.phone_work_factory = None
        original_work.close()
        if new_permission:
            original_desk.close()
            lab.desk = PhoneDesk(lab, cloud_voice=cloud_voice)
        lab.work = lab.desk.open()
        return identifier

    async def submit_turn():
        """只在本次语音入口签发，连接重建后不把旧计划注入新的任务会话。"""
        if not cloud_voice:
            current.guard, current.plan = dispatch[1], dispatch[3]
            await client._phone_task(dispatch, devices)
            return
        try:
            turn = await ask(session, "menu", TEXT, frame=FRAME)
            current.guard, current.plan = turn.guard, turn.plan
            answer(session, "menu", CAPTION)
            await turn.check
        finally:
            session._cancel_turns()

    def write_table(prompt, execute, should_stop):
        """只替换模型推理，实际调用工具暂存、核对并发布可回读的 CSV。"""
        entered.set()
        assert proceed.wait(4) and not should_stop()
        evidence = str(prompt["recent_results"])
        assert "绿茶" in evidence and "12元" in evidence and CAPTION not in evidence
        create = {"name": "本次菜单.csv", "rows_json": json.dumps(rows, ensure_ascii=False)}
        assert json.loads(execute("write_table", create))["status"] == "staged"
        done = {"status": "completed", "answer": "本次菜单已整理好。", "citations": "V1"}
        assert json.loads(execute("finish", done))["status"] == "staged"

    lab.effect = write_table
    monkeypatch.setattr(lab.manager, "submit", accept)
    try:
        asyncio.run(submit_turn())
        assert entered.wait(2) and lab.manager.overview()["active"] == 1
        assert original_work.closed.is_set() and lab.work is not original_work
        assert not narration.called and not lab.work.next_report()
        assert not lab.work.may_read_table(current.plan) and reader.call_count == 1
    finally:
        proceed.set()
    record = lab.wait("completed")
    assert record["verification"]["passed"] and "本次菜单.csv" in record["publication"]["files"]
    actual = read_csv_artifact(Path(record["report"]).with_name("本次菜单.csv").read_bytes())
    assert actual == {"headers": rows[0], "rows": rows[1:]}
    assert len(lab.manager.list()) == len(lab.invocations) == 1 and not lab.queries and not lab.taken
    assert not original_work.next_report()
    report = lab.work.next_report()
    if new_permission:
        assert not report and not original_desk.next_report()
    else:
        assert report and report.status == "completed" and valid_cloud_line(report.cloud)
        assert "绿茶" not in report.cloud and "12元" not in report.cloud
        assert not lab.work.next_report()


def cloud_session(monkeypatch, host, *, authorized=True):
    """用协议事件回放已授权百炼的话轮。只提供内存音频，完全不建立连接。"""
    factory = (lambda: host.work) if authorized else None
    client = phone(phone_work_factory=factory)
    prompt = AsyncMock(return_value=np.full(1200, -.5, np.float32))
    monkeypatch.setattr(client, "prompt_audio", prompt)
    return replay(client), prompt


@pytest.mark.parametrize("early", [True, False])
def test_cloud_local_table_never_enters_prompt(monkeypatch, early):
    """百炼先出声或先转写，只有本机任务接收整表，辅助播报仅获得签发的公开受理句。"""
    host = Host(cloud_voice=True)
    session, prompt = cloud_session(monkeypatch, host)
    calls = patch_reader(monkeypatch)

    async def run():
        """两种到达顺序均重复发送最终转写，同时在首次转写后替换当前预览。"""
        try:
            await session._speech_started({"item_id": "menu"})
            session._committed({"item_id": "menu"})
            session._response_created({"id": "menu", "voice": VOICE})
            turn = session.turn
            turn.frame = FRAME
            if early:
                answer(session, "menu", CAPTION)
            session._transcription(transcript("menu", TEXT))
            assert turn.table_frame == FRAME and turn.frame is None
            turn.frame = LATER
            session._transcription(transcript("menu", TEXT))
            if not early:
                answer(session, "menu", CAPTION)
            await turn.check
            assert turn.table_frame is None
            host.verify(ANSWER)
            assert len(calls) == 2 and calls[0]["input"] == FRAME and calls[1]["input"] != LATER
            assert session.client.stats()["phone_table_verified"] == 1
            assert session.client.get_reply_text() == WORK_QUEUED
            assert prompt.await_count == 1
            line = prompt.await_args.args[0]
            assert valid_cloud_line(line) and line == WORK_QUEUED
            assert not any(part in repr(prompt.await_args) for part in [TEXT, ANSWER, CAPTION])
            assert not host.work.prior or ANSWER not in host.work.prior
        finally:
            session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("reason", [
    "unauthorized", "missing", "device", "cloud", "permission", "disconnect", "guard", "task_closed",
    "model_switch", "remote_brain", "non_final", "factory_swap", "work", "owner",
])
def test_cloud_checks_access_again_before_verifying(monkeypatch, reason):
    """授权缺失、变更、本轮未提交或画面丢失时不得读图或把私有资料交给任务大脑。"""
    host = Host(model=BAILIAN_35B if reason == "remote_brain" else MODEL, cloud_voice=True)
    session, prompt = cloud_session(monkeypatch, host, authorized=reason != "unauthorized")
    reader = Mock(return_value=ANSWER)
    monkeypatch.setattr(tables, "read_view_table", reader)

    async def run():
        """用本次话轮唯一响应号推进，转写和语音之间撤销一项授权。"""
        try:
            if reason == "non_final":
                await session._speech_started({"item_id": "menu"})
                session._committed({"item_id": "menu"})
                session._response_created({"id": "menu", "voice": VOICE})
                turn = session.turn
                turn.frame = FRAME
                session._transcription(dict(transcript("menu", TEXT), is_final=False))
                assert turn.plan is None and turn.table_frame is None
                return
            turn = await ask(session, "menu", TEXT, frame=None if reason == "missing" else FRAME)
            if reason == "device":
                session.client.consent_devices = False
            elif reason == "cloud":
                session.client.consent_cloud = False
            elif reason == "permission":
                session.client.phone_work_factory = None
            elif reason == "factory_swap":
                session.client.phone_work_factory = host.desk.open
            elif reason == "work":
                session.work = host.desk.open()
            elif reason == "owner":
                session.client._phone_session = object()
            elif reason == "disconnect":
                session.devices.stop_event.set()
            elif reason == "guard":
                turn.guard.set()
            elif reason == "task_closed":
                host.work.close()
            elif reason == "model_switch":
                host.brain_model = BAILIAN_35B
            answer(session, "menu", CAPTION)
            if turn.check:
                try:
                    await turn.check
                except asyncio.CancelledError:
                    assert reason in {"device", "cloud", "permission", "disconnect", "guard", "factory_swap", "work", "owner"}
                    assert turn.guard.is_set()
            assert not reader.called and not host.accepted
            assert ANSWER not in repr(prompt.await_args_list)
        finally:
            session._cancel_turns()

    asyncio.run(run())


@pytest.mark.parametrize("reason", ["factory_swap", "work"])
def test_cloud_rechecks_after_read_before_queue(monkeypatch, reason):
    """本机 OCR 进行时百炼授权被替换，原字幕与已核实读数都不能送往另一次会话。"""
    host = Host(cloud_voice=True)
    session, prompt = cloud_session(monkeypatch, host)

    def read(jpeg, *, cancelled):
        """模拟换工作台与读图结果同时到达，并刻意返回完整结果。"""
        assert jpeg == FRAME and not cancelled()
        if reason == "factory_swap":
            session.client.phone_work_factory = host.desk.open
        else:
            session.work = host.desk.open()
        return ANSWER

    reader = Mock(side_effect=read)
    monkeypatch.setattr(tables, "read_view_table", reader)

    async def run():
        """验证两种换绑都不会生成口头假回执或后台提交。"""
        try:
            turn = await ask(session, "menu", TEXT, frame=FRAME)
            answer(session, "menu", CAPTION)
            try:
                await turn.check
            except asyncio.CancelledError:
                assert turn.guard.is_set()
            assert reader.call_count == 1 and turn.table_frame is None
            assert not host.accepted and not prompt.called
        finally:
            session._cancel_turns()

    asyncio.run(run())
