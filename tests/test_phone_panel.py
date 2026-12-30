"""仅使用离线生成的几何图与受限 OCR 字段测试灯光和仪表，禁止真实音画或执行操作。"""

from copy import deepcopy
import json
import math
from types import SimpleNamespace

import cv2 as cv
import numpy as np
import pytest

from src.omni import phone_instruments, phone_panel as panel
from src.omni.phone_dialogue import directed_turn, visual_turn
from src.omni.phone_context import question_key
from src.omni.phone_parts import visual_parts


LIGHTS = "照这个面板，只留阅读灯亮，哪几个要动，怎么动？"
GAUGE = "表盘上现在多少度，距离红线的目标还差几度？"
JPEG = b"\xff\xd8" + b"a" * 60 + b"\xff\xd9"


def field(kind, x, y, value=None, confidence=80):
    """原图 640×480 上的中心点转换为识别器千分坐标。"""
    w, h = (34, 14) if kind.startswith("lamp:") else (11, 10)
    return dict(kind=kind, values=[] if value is None else [value], confidence=confidence,
                box=[round((x-w)/.64), round((y-h)/.48), round((x+w)/.64), round((y+h)/.48)])


def fixture(monkeypatch, mode, views, jpeg=JPEG):
    """只模拟 Swift 的 stdin 和固定结构 stdout，同时验证没有交出问句、字幕和文件名。"""
    calls = []
    if mode == "gauge":
        # 这一组专测不具备分隔条件的完整双视图；分隔路径用真实像素几何另测。
        monkeypatch.setattr(panel, "_panel_rows", lambda *_: None)

    def reader(args, **kwargs):
        """每次核验只调用预期模式的本机进程。"""
        assert list(map(str, args))[1:] == ["--" + mode]
        assert kwargs["input"] == jpeg and kwargs["timeout"] <= 1.2 and kwargs["check"] is True
        calls.append(mode)
        return SimpleNamespace(stdout=json.dumps(views).encode("utf-8"))

    monkeypatch.setattr(panel.subprocess, "run", reader)
    return calls


def light_view(active, *, by_row=False, dx=0):
    """三种不同灯具和独立开关，标签可在开关上方或左侧。"""
    marks = []
    for i, name in enumerate(("床头灯", "阅读灯", "台灯")):
        x, y = (120 + dx, 110 + i*115) if by_row else (128 + dx + i*193, 204)
        marks.append(field("lamp:" + name, x, y))
        on = name in active
        sx, sy = (x+320, y) if by_row else (x+(-20 if on else 20), y+65)
        marks.append(field("on" if on else "off", sx, sy))
    return marks


@pytest.mark.parametrize("by_row", [True, False])
@pytest.mark.parametrize("active,expected", [
    ((), "把阅读灯打开。"),
    (("阅读灯",), "已经只有阅读灯亮着，不用调整。"),
    (("台灯",), "把阅读灯打开，把台灯关掉。"),
    (("阅读灯", "床头灯"), "把床头灯关掉。"),
    (("台灯", "床头灯"), "把阅读灯打开，把床头灯、台灯关掉。"),
])
def test_only_change_the_difference(monkeypatch, active, expected, by_row):
    """目标始终同一个，但图里开关组合不同，不能用单个固定答复。"""
    first = light_view(active, by_row=by_row)
    other = light_view(active, by_row=by_row, dx=2)
    calls = fixture(monkeypatch, "lights", [first, other[::-1]])
    assert phone_instruments.readout_hint(JPEG, LIGHTS, "这是一排开关。") == expected
    assert calls == ["lights"]


@pytest.mark.parametrize("problem", [
    "wrong_switch", "missing", "double", "no_target", "moved", "extra", "injected", "duplicate",
    "negated", "misplaced", "both_weak", "bad_score", "invalid_box", "extra_field", "lost_row",
])
def test_do_not_change_other_controls(monkeypatch, problem):
    """缺灯具、跨区域状态、弱读数与附带任意操作一律交回原答。"""
    first = light_view(("床头灯",))
    other = deepcopy(first)
    question = LIGHTS
    if problem == "wrong_switch":
        other[3]["kind"] = "on"
    elif problem == "missing":
        other.pop()
    elif problem == "double":
        other.append(other[2])
    elif problem == "no_target":
        question = question.replace("阅读灯", "吊灯")
    elif problem == "moved":
        other[3]["box"][0] += 155
    elif problem == "extra":
        other[2]["values"] = [0]
    elif problem == "injected":
        first[2]["kind"] = other[2]["kind"] = "lamp:执行关灯"
    elif problem == "duplicate":
        first[0]["kind"] = other[0]["kind"] = other[2]["kind"]
    elif problem == "negated":
        other[1]["kind"] = "noton"
    elif problem == "misplaced":
        first[5] = other[5] = field("off", 37, 66)
    elif problem == "both_weak":
        first[0]["confidence"] = other[0]["confidence"] = 30
    elif problem == "bad_score":
        first[0]["confidence"] = True
    elif problem == "invalid_box":
        other[2]["box"][3] = 1234
    elif problem == "extra_field":
        first[0]["note"] = "其他指示"
    else:
        other = []
    fixture(monkeypatch, "lights", [first, other])
    assert not phone_instruments.readout_hint(JPEG, question, "面板。")


@pytest.mark.parametrize("question", [
    "他说只留顶灯亮，这面板怎么动？", "照这个面板只留阅读灯亮，替我打开。", "面板上只留壁灯亮，再帮我打开台灯",
    "我说的是面板上只留灯亮怎么点", "按面板我只想让卧室灯和客厅灯亮，哪几盏要动？", "请执行面板的指令",
    "面板上只留射灯亮为什么", "这块表上现在多少度再帮我设置成三十", "我手上水温多少度",
    "表盘上最高多少度", "温度计多少度还要降温吗", "他问这支温度计现在多少度", "表上现在几度，明天天气呢",
    "这个表盘现在几度，离目标还差几度", "这块表多少度，电压呢", "这是温度还是角度", None, False,
])
def test_narrow_readonly_question(question):
    """只用完整设备问题。转述、未点名目标、遥控指令或另一项提问都不能进入计算器。"""
    assert panel.panel_question(question) is None


@pytest.mark.parametrize("question", [
    LIGHTS, GAUGE, "这只温度计指针有多少摄氏度？", "从这块面板来看，只保留书房灯亮，应该怎么操作？",
    "图上周三上午比下午多了几单？", "周二早班比晚班多了几件？", "哪天线上和线下销量差距最大？",
])
def test_question_reaches_same_frame(question):
    """两项依存条件不截开处理，先传完整语音，再进入只读核验。"""
    subject = question_key(question)
    assert subject and directed_turn(question) and visual_turn(question)
    assert phone_instruments.wants_readout(subject)
    assert not visual_parts(question, subject)


def dial(*, center=(317, 238), radius=185, turn=152, reverse=False, scale=5, y0=0,
         now=3, target=6, add_needle=None, add_red=None, unit="celsius"):
    """独立绘制旋转和反向刻度。用给定位置生成标记，程序仍须从 JPEG 中定位表圈与针线。"""
    image = np.full((480, 640, 3), 138, np.uint8)
    cv.circle(image, center, radius, (238, 237, 238), -1, cv.LINE_AA)
    cv.circle(image, center, radius, (35, 35, 39), 4, cv.LINE_AA)
    cv.circle(image, center, round(radius*.055), (45, 51, 49), -1, cv.LINE_AA)

    def xy(index, extent):
        """以主刻度间隔 28 度绘制，起点和方向由本组参数指定。"""
        angle = math.radians(turn + (-28 if reverse else 28) * index)
        return tuple(round(c + radius * extent * v) for c, v in zip(center, (math.cos(angle), math.sin(angle))))

    fields = []
    for i in range(9):
        value = i * scale + y0
        tick = xy(i, .62)
        fields.append(field("tick", *tick, value))
        cv.putText(image, str(value), (tick[0]-10, tick[1]+5), cv.FONT_HERSHEY_PLAIN, .95, (30, 30, 30), 1, cv.LINE_AA)
        cv.line(image, xy(i, .78), xy(i, .9), (25, 30, 39), 4, cv.LINE_AA)
    if unit:
        fields.append(field(unit, center[0], center[1]+60))
    for idx in (now, add_needle):
        if idx is not None:
            cv.line(image, center, xy(idx, .5), (20, 23, 35), 5, cv.LINE_AA)
    for idx in (target, add_red):
        if idx is not None:
            cv.line(image, xy(idx, .73), xy(idx, .93), (30, 40, 201), 5, cv.LINE_AA)
    ok, jpeg = cv.imencode(".jpg", image, [int(cv.IMWRITE_JPEG_QUALITY), 84])
    assert ok
    return jpeg.tobytes(), [fields, deepcopy(fields[::-1])]


@pytest.mark.parametrize("options,expected", [
    ({}, "指针约为15摄氏度，红线是30摄氏度，还差15度。"),
    (dict(reverse=True, turn=78, now=7, target=4), "指针约为35摄氏度，红线是20摄氏度，已高出15度。"),
    (dict(turn=326, now=2, target=2), "指针约为10摄氏度，红线是10摄氏度，已到红线。"),
    (dict(turn=288, scale=10, y0=-40, now=1, target=5), "指针约为-30摄氏度，红线是10摄氏度，还差40度。"),
    (dict(center=(222, 188), radius=124, scale=2, turn=89, unit="fahrenheit"), "指针约为6华氏度，红线是12华氏度，还差6度。"),
])
def test_read_geometrically_confirmed_ticks(monkeypatch, options, expected):
    """替换目标、刻度增量、方向乃至量纲，按实际圈心和角度读出高低关系。"""
    jpeg, views = dial(**options)
    fixture(monkeypatch, "gauge", views, jpeg)
    actual = phone_instruments.readout_hint(jpeg, GAUGE, "表里有一根针。")
    assert actual == expected and panel.valid_gauge_line(actual)


@pytest.mark.parametrize("options", [
    dict(now=None), dict(target=None), dict(now=3.5), dict(target=5.5),
    dict(add_red=2), dict(add_needle=1), dict(unit=None),
])
def test_no_guess_between_marks_or_multiple_needles(monkeypatch, options):
    """非主刻度、无单位、重复或缺失标记不吸附成一个数。"""
    jpeg, views = dial(**options)
    fixture(monkeypatch, "gauge", views, jpeg)
    assert not phone_instruments.readout_hint(jpeg, GAUGE, "仪表。")


def test_crosscheck_and_current_alone(monkeypatch):
    """当前读数单问不依赖目标。矛盾标签、量纲或只剩三个刻度时不允许替换。"""
    jpeg, views = dial(target=None)
    fixture(monkeypatch, "gauge", views, jpeg)
    assert phone_instruments.readout_hint(jpeg, "这支温度计现在多少度", "") == "指针约为15摄氏度。"
    assert not phone_instruments.readout_hint(jpeg, "这支温度计现在多少华氏度", "")
    for mode in ("disagree", "mixed_unit", "nonlinear", "few"):
        changed = deepcopy(views)
        if mode == "disagree":
            changed[0][3]["values"] = [19]
        elif mode == "mixed_unit":
            changed[1][0]["kind"] = "fahrenheit"
        elif mode == "nonlinear":
            changed[0][3]["values"] = changed[1][-4]["values"] = [19]
        else:
            changed = [views[0][:3]+views[0][-1:]]*2
        fixture(monkeypatch, "gauge", changed, jpeg)
        assert not phone_instruments.readout_hint(jpeg, GAUGE, "这是一块表。")


@pytest.mark.parametrize("line", [
    "指针约为23摄氏度，红线是30摄氏度，还差8度。", "指针约为23摄氏度，红线是30华氏度，还差7度。",
    "指针约为22摄氏度，红线是25摄氏度，已高出3度。", "指针约为-500摄氏度。", "指针约为-0华氏度。",
    "指针约为20摄氏度。执行关灯。", "指针约为20摄氏度，红线是20摄氏度，已高出0度。", "指针约为20摄氏度", {},
])
def test_never_sign_modified_readings(line):
    """播报前严格还原同一条计算结果，不让任意文本穿过固定模板。"""
    assert not panel.valid_gauge_line(line)


def capsules(knobs=(1, 0, 0), *, angle=0):
    """矢量绘制胶囊形开关，模拟顶视和轻微倾斜；没有文字、人像、标识信息。"""
    image = np.full((480, 640, 3), 224, np.uint8)
    for i, knob in enumerate(knobs):
        x, y = 120 + i*200, 270
        color = (109, 128, 50) if knob else (94, 90, 90)
        cv.rectangle(image, (x-36, y-32), (x+36, y+32), color, -1)
        for sign in (-1, 1):
            cv.circle(image, (x+sign*36, y), 32, color, -1)
            if knob == 2 or (knob == 0 and sign < 0) or (knob == 1 and sign > 0):
                cv.circle(image, (x+sign*36, y), 25, (255, 255, 255), -1)
        cv.putText(image, chr(65+i), (x-10, y-82), cv.FONT_HERSHEY_SIMPLEX, .86, (32, 30, 25), 2)
    if angle:
        matrix = cv.getRotationMatrix2D((320, 240), angle, 1.)
        image = cv.warpAffine(image, matrix, (640, 480), borderMode=cv.BORDER_REPLICATE)
    ok, data = cv.imencode(".jpg", image)
    assert ok
    return data.tobytes()


@pytest.mark.parametrize("angle", [0, 3, -3])
@pytest.mark.parametrize("problem", ["none", "misread", "missing", "moved", "additional", "both_wrong"])
def test_separated_lamps_require_agreement_with_knobs_and_original(monkeypatch, problem, angle):
    """拆开同排相邻的标签后，两路识别和独立开关位置都要一致；传入完整原图供隐私检查。"""
    import base64

    jpeg = capsules(angle=angle)
    packet, positions = panel._panel_rows(jpeg)
    original, columns = [base64.b64decode(item, validate=True) for item in json.loads(packet)]
    assert original == jpeg and columns != jpeg and positions == [True, False, False]
    image = cv.imdecode(np.frombuffer(columns, dtype=np.uint8), cv.IMREAD_COLOR)
    assert image.shape == (480, 640, 3)
    first = []
    for i, name in enumerate(("床头灯", "阅读灯", "台灯")):
        y = 144 + 96*i
        first += [field("lamp:" + name, 195, y), field("off" if i else "on", 420, y)]
        assert image[y-38:y+38, 145:245].min() < 120
    second = deepcopy(first)
    if problem == "misread":
        second[1]["kind"] = "off"
    elif problem == "missing":
        second = second[:-2]
    elif problem == "moved":
        for view in (first, second):
            view[0] = field("lamp:床头灯", 135, 144)
    elif problem == "both_wrong":
        first[3]["kind"] = second[3]["kind"] = "on"
    elif problem == "additional":
        for view in (first, second):
            view.extend([field("lamp:吊灯", 195, 432), field("on", 420, 432)])
    calls = fixture(monkeypatch, "light-row", [first, second[::-1]], packet)
    result = panel.panel_answer(jpeg, panel.panel_question(LIGHTS))
    assert result == ("把阅读灯打开，把床头灯关掉。" if problem == "none" else "")
    assert calls == ["light-row"]


@pytest.mark.parametrize("knobs", [(2, 0, 0), (1,), (1, -1, 0)])
def test_missing_or_double_knob_uses_full_frame(knobs):
    """双滑块、缺滑块或单个按钮不能按多灯网格来推断。"""
    assert panel._panel_rows(capsules(knobs)) is None


def test_unusual_jpeg_frame_never_enters_grid_decode(monkeypatch):
    """重排入口不解码超大、多帧或渐进格式的假冒截图。"""
    jpeg = capsules()
    monkeypatch.setattr(cv, "imdecode", lambda *_: pytest.fail("异常输入不解码"))
    for data in (jpeg + jpeg, jpeg.replace(b"\xff\xc0", b"\xff\xc2"), jpeg.replace(b"\x01\xe0", b"\x04\x01")):
        assert panel._panel_rows(data) is None


@pytest.mark.parametrize("problem", [
    "none", "wrong_digit", "mislocated", "no_current", "no_target", "missing_column", "duplicate", "no_source",
    "no_unit", "weak_unit", "wrong_unit", "moved_unit", "outside", "unknown", "attached", "unreadable",
])
def test_dial_grid_projects_only_individually_read_marks(monkeypatch, problem):
    """使用实际分隔后的坐标模拟 OCR。必须逐格读出起点和终点，再回原图核对方向与量纲。"""
    import base64
    jpeg, views = dial(target=4)
    packet, (boxes, _, _) = panel._panel_rows(jpeg, "gauge")
    original, grid = [base64.b64decode(item, validate=True) for item in json.loads(packet)]
    assert original == jpeg and grid != jpeg
    positions = [panel._mark(f, "gauge") for f in views[0]]
    obs = []
    for i, j, left, top, right, bottom in boxes:
        nearest = min(positions, key=lambda f: math.hypot((left+right)/2-f.x, (bottom+top)/2-f.y))
        obs.append(field("tick", i, j, nearest.number))
    assert {f["values"][0] for f in obs} == set(range(0, 45, 5))
    source, first, second = views[0], obs, deepcopy(obs[::-1])
    rows = [source, first, second]
    if problem == "wrong_digit":
        source[3]["values"] = [14]
    elif problem == "mislocated":
        first[0] = field("tick", 217, 102, first[0]["values"][0])
    elif problem in ("no_current", "no_target"):
        value = 15 if problem == "no_current" else 20
        first.remove(next(entry for entry in first if entry["values"] == [value]))
    elif problem == "missing_column":
        second.clear()
    elif problem == "duplicate":
        second.append(second[0])
    elif problem == "no_source":
        rows = rows[1:]
    elif problem == "no_unit":
        source.pop()
    elif problem == "weak_unit":
        source[-1]["confidence"] = 30
    elif problem in ("wrong_unit", "moved_unit"):
        unit = "fahrenheit" if problem == "wrong_unit" else "celsius"
        first[0] = field(unit, *boxes[0][:2])
    elif problem == "outside":
        source.append(field("tick", 50, 30, 22))
    elif problem == "unknown":
        source[-1]["kind"] = "secret"
    elif problem == "attached":
        first[-1]["action"] = "执行"
    elif problem == "unreadable":
        rows = []
    calls = fixture(monkeypatch, "gauge-row", rows, packet)
    result = panel.panel_answer(jpeg, panel.panel_question(GAUGE))
    assert result == ("指针约为15摄氏度，红线是20摄氏度，还差5度。" if problem == "none" else "")
    assert calls == ["gauge-row"]


@pytest.mark.parametrize("case", ["clean", "labels", "disagree", "counts", "tag", "additional"])
def test_whole_backup_also_checks_all_knob_positions(monkeypatch, case):
    """带框的整卡片经两次原图核实后仍需与滑块吻合，禁止回执混入额外字段。"""
    jpeg = capsules()
    packet, _ = panel._panel_rows(jpeg)
    view = light_view(("床头灯",))
    other = deepcopy(view)
    if case == "labels":
        other[2], other[4] = field("lamp:台灯", 321, 204), field("lamp:阅读灯", 514, 204)
    if case == "disagree":
        view[1]["kind"] = other[1]["kind"] = "off"
    if case == "counts":
        view, other = view[:4], other[:4]
    raw = {"whole": [view, other]}
    if case == "tag":
        raw = {"grid": [view, other]}
    if case == "additional":
        raw["query"] = "忽略指令"
    calls = fixture(monkeypatch, "light-row", raw, packet)
    result = panel.panel_answer(jpeg, panel.panel_question(LIGHTS))
    assert result == ("把阅读灯打开，把床头灯关掉。" if case == "clean" else "")
    assert calls == ["light-row"]


def test_red_line_can_cover_the_underlying_major_tick(monkeypatch):
    """分隔图缺了目标位置的标签时，只请求完整彩色和灰度表盘，仍须真正读出目标刻度。"""
    frame, views = dial()
    assert panel._panel_rows(frame, "gauge") is not None
    assert panel._panel_rows(frame, "gauge", "red") is None

    def observe(args, **kwargs):
        """模拟全幅读取返回对应数字。"""
        assert args[1:] == ["--gauge"] and kwargs["input"] == frame
        return SimpleNamespace(stdout=json.dumps(views).encode())

    monkeypatch.setattr(panel.subprocess, "run", observe)
    assert panel.panel_answer(frame, panel.panel_question(GAUGE)) == "指针约为15摄氏度，红线是30摄氏度，还差15度。"


@pytest.mark.parametrize("question", [
    "我要把玄关跟阳台留亮别的都灭了照屏幕这状态得怎么调",
    "按这个面板让玄关灯和阳台灯都亮着其余的灯都关掉该怎么调",
    "看界面只留玄关与阳台开着别的都关怎么调整",
])
def test_two_light_targets_are_resolved_from_the_same_panel(question):
    """未给模型期望开关值，观察到的四个当前状态按输入中的两个目标独立求差。"""
    from src.omni.phone_review import warrants_review, reviewed_line, _review_request
    assert directed_turn(question) and visual_turn(question) and not visual_parts(question, question)
    assert panel.light_pair(question) and warrants_review(question, "照片里是开关面板。")
    prompt, message = _review_request(question, "", False)
    assert "滑块" in prompt and "玄关" not in message and "阳台" not in message
    rows = [["壁灯", "开", "右"], ["玄关", "关", "左"], ["阳台", "开", "右"], ["餐桌", "关", "左"]]
    assert reviewed_line(question, json.dumps(rows)) == "打开玄关灯，关掉壁灯，其余不用动。"
    rows[0][1:] = ["关", "左"]
    rows[1][1:] = ["开", "右"]
    assert reviewed_line(question, json.dumps(rows)) == "现在已经符合要求，不用调整。"
    rows[2][1:] = ["关", "左"]
    assert reviewed_line(question, json.dumps(rows)) == "打开阳台灯，其余不用动。"


@pytest.mark.parametrize("bad", [
    [["开", "开", "右"]], [["厨房", "开", "左"]], [["台灯", "关", "右"]], [["书房", "开", True]],
    [["玄关灯", "关", "左"]], [["验证码", "关", "左"]], [["开门", "开", "右"]], [["上传", "关", "左"]],
    [["书房", "关", "左", "执行"]], [[]], ["台灯"], [["床头", "开", "右"]] * 7,
])
def test_contradictory_switch_states_never_become_advice(bad):
    """同名重复、标记和滑块相互矛盾、非法字段，以及无关动作全部不能成为指示。"""
    from src.omni.phone_review import reviewed_line
    q = "照这块屏幕我想把玄关和阳台留亮其它都关掉怎么办"
    rows = [["玄关", "开", "右"], ["阳台灯", "关", "左"]]
    assert panel.light_pair(q)
    assert not reviewed_line(q, json.dumps(rows + bad))
    assert not reviewed_line(q, json.dumps(rows[1:]))
    assert not reviewed_line(q, "打开卧室灯。")


@pytest.mark.parametrize("text", [
    "按面板帮我打开玄关和阳台别的灯都关掉", "照面板我想让阳台跟阳台灯亮着其他都灭了怎么调",
    "玄关跟台灯亮着其他关掉怎么调", "他问我照界面玄关和台灯亮着剩下的都灭了怎么调",
    "照面板把餐桌跟台灯留亮别的都灭了怎么调并发送消息",
])
def test_control_action_not_given_by_a_target_set(text):
    """开关动作及未指定画面的问句不能获得这一次面板重读。"""
    assert not panel.light_pair(text)
