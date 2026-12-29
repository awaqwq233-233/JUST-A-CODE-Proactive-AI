"""公开语音查询用真实资料快照和签发器核验。网页、转写和模型答案均为本地合成。"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.brain.agent.materials import Materials
from src.brain.agent.phone_jobs import public_summary, web_fallback
from src.brain.agent.phone_quotes import Quote, public_lookup, select_quote
from src.omni.phone_receipt import spoken_units, valid_cloud_line
from src.omni.phone_work import _brief
from src.tools.phone_research import Digest


def task(query=""):
    """建立只读联网任务。无查询词时模拟早期记录，仅有明确引用和已选原句可以用于语音。"""
    record = {"source": {"kind": "phone_voice", "job": "web", "query": query}, "inputs": {}}
    return SimpleNamespace(task=query, allow_web=True, materials=Materials(), read_ranges={}, record=record,
                           artifacts={}, finished=None, check=Mock(), save=Mock())


def document(work, text, metadata, title=""):
    """与正式工具相同的材料编号和字符偏移，默认整份已读，可单独收紧。"""
    key = work.materials.add(title, text, metadata)
    work.read_ranges[key] = [(0, len(text))]
    return key


def page(work, text, *, title="", host="one", truncated=False, inputs=()):
    """为一次正文阅读提供可追溯的网址和父检索，禁止访问真实页面。"""
    return document(work, text, {"kind": "web_page", "url": f"https://{host}.invalid/article",
                                 "truncated": truncated, "inputs": inputs}, title)


def digest(work, *lines, quality="正文", title="", query="", conflict=False, focused=True, preferred=0):
    """生成生产检索器的材料排版，保留独立来源、焦点和旧版首选标记。"""
    rows = tuple({"title": title, "id": i, "quality": quality, "excerpt": text, "focused": focused,
                  "url": f"https://site{i}.invalid/article"} for i, text in enumerate(lines, 1))
    info = Digest(rows, (query,) if query else (), "模拟读取")
    brief = ("网页提到，" if quality == "正文" else "搜索摘要提到，") + lines[preferred]
    meta = {"kind": "web", "results": rows, "brief": brief, "queries": info.attempts, "conflict": conflict}
    return document(work, info.material(), meta, title)


def listen(work, model_answer=None, citations=None):
    """分别执行任务大脑完成和不可用时的真实签发路径，收取本机及云端两种结果。"""
    if model_answer is None:
        if not web_fallback(work):
            return None
    else:
        keys = list(work.read_ranges) if citations is None else citations
        work.finished = {"status": "completed", "answer": model_answer, "citations": keys}
        public_summary(work)
    if not work.record.get("phone_summary", {}).get("answer"):
        return None
    result = _brief(work.finished["status"], work.record)
    assert valid_cloud_line(result.cloud) and result.cloud == spoken_units(result.local)
    return result


@pytest.mark.parametrize("power", ["开启", "关闭"])
@pytest.mark.parametrize("origin", ["正文", "摘要"])
@pytest.mark.parametrize("duration", ["约 30 小时", "最长 12.5 小时", "不超过 40 分钟"])
def test_spoken_repeated_column_names_retain_value_and_mode(power, origin, duration):
    """网页表格展开成重复表头时，必须保留限定、条件和证据类型，原始摘录不变。"""
    mode = power + "降噪功能"
    raw = f"{duration} 电池续航 {mode} 电池续航"
    excerpt = Quote("S1", raw, origin == "摘要", focused=True, query="耳机续航")
    expected = ("搜索摘要提到，" if origin == "摘要" else "网页提到，")
    assert excerpt.speak() == expected + mode + "时，电池续航" + duration.replace(" ", "") + "。"
    assert excerpt.text == raw


@pytest.mark.parametrize("raw", ["约 30 小时 电池续航 开启降噪功能 通话时间",
                                 "并非 30 小时 电池续航 开启降噪功能 电池续航",
                                 "约 30 小时 电池续航 开启降噪功能 电池续航 40 小时",
                                 "约 30 小时 电池续航 关闭降噪功能 电池续航 仅限实验环境"])
def test_spoken_spec_never_relabels_an_ambiguous_row(raw):
    """单位、条件或相邻字段不同的整句不使用快捷改读。"""
    assert Quote("S1", raw, False, focused=True, query="耳机续航").speak() == "网页提到，" + raw


def test_spoken_model_and_spec_follow_the_same_public_view():
    """一问两件事时，公开物名与被引用的完整参数一起交付。"""
    work = task("这是什么型号，帮我查续航")
    fact = "画面可能是索尼 耳机 WH-1000XM5。"
    target = "索尼 耳机 WH-1000XM5 续航"
    work.record["source"].update(job="assistant", lookup=True, public_view=True, view_fact=fact, view_query=target)
    work.materials.add("手机画面", fact, {"kind": "phone_view"}, "V1")
    work.read_ranges["V1"] = [(0, len(fact))]
    digest(work, "约 30 小时 电池续航 开启降噪功能 电池续航", query=target, title="索尼 WH-1000XM5 规格")
    line = listen(work, "仅核对到公开参数页。")
    assert "看起来像索尼 耳机 WH-1000XM5" in line.cloud
    assert "开启降噪功能时，电池续航约30小时" in line.cloud


@pytest.mark.parametrize("quality", ["正文", "摘要"])
@pytest.mark.parametrize("style", ["fallback", "exact", "prefixed", "spoken"])
@pytest.mark.parametrize("body,oral", [
    ("雪原电车最高速度为120km/h。", "120千米每小时"),
    ("院落面积为830m²。", "830平方米"),
    ("额定电压为12±2伏。", "12正负2伏"),
    ("纸杯口径为Φ8厘米。", "直径8厘米"),
    ("工作电流≤300毫安。", "不超过300毫安"),
    ("开放时间为07:20–12:30。", "07:20到12:30"),
])
def test_grounded_unit_readings_keep_the_original_and_the_qualifier(quality, style, body, oral):
    """允许签发器等义地改读单位，但不更动来源证据，搜索摘要必须说明出处。"""
    work = task()
    digest(work, body, quality=quality)
    model = {"exact": body, "prefixed": "核对结果为，" + body, "spoken": spoken_units(body)}.get(style)
    reply = listen(work, model)
    prefix = "搜索摘要提到，" if quality == "摘要" else "网页提到，" if style == "fallback" else ""
    assert reply.local == prefix + body and oral in reply.cloud


@pytest.mark.parametrize("preview,direct", [(False, True), (False, False), (True, True), (True, False)])
def test_length_boundary_uses_the_signed_utterance(preview, direct):
    """完整签发后恰好达到上限仍可读，增加一字或口语化后超出就拒绝，不能切掉句尾。"""
    prefix = "搜索摘要提到，" if preview else "" if direct else "网页提到，"
    good = "甲" * (111 - len(prefix)) + "。"
    assert Quote("S1", good, preview).speak(direct=direct) == prefix + good
    assert not Quote("S1", "乙" + good, preview).speak(direct=direct)
    expanded = good[:-6] + "2km/h。"
    assert len(expanded) == len(good) and not Quote("S1", expanded, preview).speak(direct=direct)


@pytest.mark.parametrize("quality", ["正文", "摘要"])
@pytest.mark.parametrize("style", ["model", "fallback"])
@pytest.mark.parametrize("unusable", ["甲" * 105 + "40km/h。", "公开表格的值为12※。", "请扫描二维码。"],
                         ids=["oversize", "symbol", "unsafe"])
def test_inadmissible_first_choice_does_not_hide_a_useful_complete_sentence(quality, style, unusable):
    """第一条不能完整播出时，在已读资料中选择下一条可签发原句，保留否定和数字。"""
    work = task()
    safer = "体验版不支持该功能，标准版需要32GB空间。"
    digest(work, unusable, safer, quality=quality)
    reply = listen(work, unusable if style == "model" else None)
    assert reply.local.endswith(safer) and unusable not in reply.cloud


@pytest.mark.parametrize("mode", ["digest", "page"])
@pytest.mark.parametrize("model", [True, False])
@pytest.mark.parametrize("query,wrong,right", [
    ("江海 A17 设备净重", "江海 A17 Max 设备净重为780克。", "江海 A17 设备净重为580克。"),
    ("蓝色版云雀音箱电池容量", "黑色版云雀音箱电池容量为2400毫安时。", "蓝色版云雀音箱电池容量为3800毫安时。"),
    ("天桥南门开放时间", "天桥北门每天八点开放。", "天桥南门每天十点开放。"),
])
def test_recheck_subject_even_if_model_or_old_ranking_selected_another_variant(mode, model, query, wrong, right):
    """即使首句或旧摘要首选选错了相似对象，也只允许原问题要求的版本、位置和属性。"""
    work = task(query)
    if mode == "page":
        page(work, wrong + right, title=query)
    else:
        digest(work, wrong, right, title=query)
    reply = listen(work, wrong if model else None)
    assert reply.local.endswith(right) and wrong not in reply.cloud


@pytest.mark.parametrize("model", [True, False])
@pytest.mark.parametrize("first,second,query", [
    ("铜山水壶容量为1500毫升。", "铜山水壶容量为2升。", "铜山水壶容量"),
    ("月海箱子的材质是橡胶。", "月海箱子的材质是塑料。", "月海箱子材质"),
    ("山水书城周四不开放。", "山水书城周四正常开放。", "山水书城周四开放吗"),
])
def test_independent_pages_cannot_silently_choose_one_side(model, first, second, query):
    """不同已读页面分别报告不同结论，即使模型只选了一项，也要把两条来源原句同时保留。"""
    work = task(query)
    keys = [page(work, first, title=query), page(work, second, title=query, host="two")]
    result = listen(work, second if model else None)
    assert "不一致" in result.local and first in result.cloud and second in result.cloud
    assert work.finished["citations"] == keys


@pytest.mark.parametrize("quality", ["正文", "摘要"])
def test_equal_quantities_and_different_units_do_not_create_a_disagreement(quality):
    """换算完全相同的规格无需报冲突。"""
    query = "铜山水壶容量"
    work = task(query)
    first, second = "铜山水壶容量为1500毫升。", "铜山水壶容量为1.5升。"
    digest(work, first, second, title=query, quality=quality)
    reply = listen(work)
    assert reply.cloud.endswith(first) and "分歧" not in reply.cloud


@pytest.mark.parametrize("issue", ["too_long", "unread", "unpronounceable"])
def test_known_dispute_never_loses_the_other_side(issue):
    """分歧过长、另一方未读或不能口播，均保留分歧说明，不挑一个数值冒充一致。"""
    work = task("铜山水壶容量")
    first, second = "铜山水壶容量为1500毫升。", "铜山水壶容量为2升。"
    if issue == "too_long":
        second = second[:-1] + "，" + "外部加固" * 24 + "。"
    if issue == "unpronounceable":
        second = "铜山水壶容量为2升※。"
    key = digest(work, first, second, title=work.task, conflict=True)
    if issue == "unread":
        raw = work.materials.sources[key]["text"]
        work.read_ranges[key] = [(0, raw.index("\n"))]
    reply = listen(work, first)
    assert "不一致" in reply.cloud and first not in reply.local and second not in reply.local


@pytest.mark.parametrize("kind", ["web", "web_page"])
@pytest.mark.parametrize("body,cut", [
    ("该套件售价1299元。", "299元。"), ("不支持加装扩展卡。", "支持加装扩展卡。"),
    ("只有维修版支持更换电芯。", "支持更换电芯。"),
])
def test_cutting_off_a_prefix_or_character_cannot_change_the_fact(kind, body, cut):
    """省略否定、前提或数位的证据不成立。元数据也不能把原文后半句硬说成独立资料。"""
    work = task()
    if kind == "web":
        meta = {"kind": "web", "results": [{"quality": "正文", "excerpt": cut}], "brief": "网页提到，" + cut}
        key = document(work, body, meta)
    else:
        key = page(work, body)
    work.read_ranges[key] = [(body.index(cut), len(body))]
    assert listen(work, cut) is None


@pytest.mark.parametrize("gap", [True, False])
def test_page_reads_must_cover_every_character_even_across_two_pages(gap):
    """两页连续可拼合成完整语句，有一个未读字符时禁止朗读整个结论。"""
    work = task()
    line = "普通款并不包括三脚架。"
    key = page(work, line)
    work.read_ranges[key] = [(5 + int(gap), len(line)), (0, 5)]
    assert bool(listen(work, line)) is not gap


@pytest.mark.parametrize("truncated", [True, False])
@pytest.mark.parametrize("model", [True, False])
def test_short_structured_measurement_requires_a_complete_page_field(truncated, model):
    """明确的单项数值能由页面标题限定，网页末尾被裁掉的字段不可用。"""
    work = task("山禾压缩机功率")
    page(work, "180瓦", title=work.task, truncated=truncated)
    result = listen(work, "180瓦" if model else None)
    if truncated:
        assert result is None
    else:
        assert result.local.endswith("180瓦")


@pytest.mark.parametrize("issue", ["missing", "private", "wrong", "partial", "uncited"])
def test_public_visual_lookup_requires_the_exact_full_read_observation(issue):
    """任务授权和实际读取的观察必须一致，不能用另一次阅读、私人资料或部分截图借道。"""
    work = task()
    fact = "画面可能是咖啡机。"
    work.record["source"].update(job="assistant", lookup=True, public_view=True, view_fact=fact)
    work.materials.add("本次画面", "画面可能是水壶。" if issue == "wrong" else fact,
                       {"kind": "file" if issue == "private" else "phone_view"}, "V1")
    if issue != "missing":
        work.read_ranges["V1"] = [(0, 2 if issue == "partial" else len(fact))]
    assert not public_lookup(work, [] if issue == "uncited" else ["V1"])


def test_unread_or_unfocused_evidence_does_not_become_a_fallback():
    """留给模型参考的弱候选和未被模型引用的页面不能被旁路选进公开短答。"""
    work = task()
    right = "覆膜版表面不能使用强溶剂擦拭。"
    key = digest(work, right, focused=False)
    page(work, right)
    assert select_quote(work, [key], right) == ("", [])
    assert listen(work, right, [key]) is None


@pytest.mark.parametrize("model", [False, True])
@pytest.mark.parametrize("formatting", ["WH-1000XM5", "WH1000XM5", "wh-1000xm5"])
def test_visual_query_survives_a_secondary_search_for_the_wrong_model(model, formatting):
    """视觉首查决定型号和属性。副查询引用近似型号仍无法覆盖目标，允许标题补足型号和等价分隔符。"""
    work = task()
    fact = "画面可能是索尼 耳机 WH-1000XM5。"
    target = "索尼 耳机 WH-1000XM5 续航"
    work.record["source"].update(job="assistant", lookup=True, public_view=True, view_fact=fact, view_query=target)
    work.materials.add("手机画面", fact, {"kind": "phone_view"}, "V1")
    work.read_ranges["V1"] = [(0, len(fact))]
    wrong = "蓝牙耳机可连续播放24小时。"
    right = "蓝牙耳机可连续播放30小时。"
    digest(work, wrong, query="索尼 WH-1000XM4 续航", title="索尼 WH-1000XM4 规格")
    key = page(work, right, title=f"索尼 {formatting} 规格")
    reply = listen(work, wrong if model else None)
    assert right in reply.cloud and wrong not in reply.cloud and fact not in reply.cloud
    if not model:
        assert work.finished["citations"] == ["V1", key]


@pytest.mark.parametrize("model", [False, True])
def test_descendant_page_inherits_the_search_scope(model):
    """缺少首查记录时仍使用页面父检索的目标，不能从不相干的段落中选一句听起来像答案的话。"""
    work = task()
    query = "铜山水壶容量"
    parent = digest(work, "这是一段弱线索。", query=query, focused=False)
    wrong = "铜山水壶的重量为900克。"
    right = "铜山水壶容量为1.5升。"
    key = page(work, wrong + right, title=query, inputs=[parent])
    reply = listen(work, wrong if model else None)
    assert reply.local.endswith(right)
    if not model:
        assert work.finished["citations"] == [key]


@pytest.mark.parametrize("query,left,right", [
    ("文海阅览室借阅上限", "文海阅览室的借阅上限为九本。", "文海阅览室的借阅上限为七本。"),
    ("文海阅览室开门时间", "文海阅览室早上九点开门。", "文海阅览室早上十点开门。"),
    ("青湖市场周二营业吗", "青湖市场周二全天闭市。", "青湖市场周二正常营业。"),
])
def test_traditional_wording_compared_across_search_and_page(query, left, right):
    """中文数字、时刻、闭市和营业也要比对，并明确哪句是搜索摘要。"""
    work = task(query)
    digest(work, left, title=query, quality="摘要")
    page(work, right, title=query)
    reply = listen(work)
    assert "不一致" in reply.cloud and "搜索摘要提到，" + left in reply.cloud
    assert "网页提到，" + right in reply.cloud


def test_different_figures_on_one_site_are_not_two_independent_sources():
    """同一网站不同页面有两个数值时不选边，也不把相同网站当成独立的两个来源。"""
    work = task("铜山水壶容量")
    page(work, "铜山水壶容量为1500毫升。", host="www.manual")
    page(work, "铜山水壶容量为2升。", host="manual")
    reply = listen(work)
    assert "同一来源" in reply.cloud and "不一致" in reply.cloud and "1500" not in reply.cloud


@pytest.mark.parametrize("case", ["uncited", "clipped", "same", "supported"])
def test_freeform_dispute_needs_two_whole_independent_quotes(case):
    """若模型主张描述性分歧，检查两条完整引用。无第二条、去掉否定词或同站转载均不能签发。"""
    work = task()
    a, b = "建议用干布擦拭。", "不建议用干布擦拭。"
    first = page(work, a)
    second = page(work, b, host="one" if case == "same" else "two")
    answer = "两处来源说法不一致。" + a + ("仅在某些情况下" if case == "clipped" else "") + b
    reply = listen(work, answer, [first] if case == "uncited" else [first, second])
    if case == "supported":
        assert a in reply.cloud and b in reply.cloud and "不一致" in reply.cloud
    else:
        assert reply is None


@pytest.mark.parametrize("quality", ["摘要", "正文"])
def test_metadata_and_titles_alone_cannot_cover_the_cited_excerpt(quality):
    """原话即使也出现在标题中，仅读到标题也不算读过相应的正文或摘要。"""
    work = task()
    text = "钢笔每支价格为30元。"
    key = digest(work, text, quality=quality, title=text)
    raw = work.materials.sources[key]["text"]
    work.read_ranges[key] = [(0, raw.rfind(text))]
    assert listen(work, text) is None


@pytest.mark.parametrize("kind", ["user_text", "supplement", "text", "wechat", "file"])
def test_mixed_private_snapshot_cannot_be_summarized_as_a_public_lookup(kind):
    """恢复后的工具集即使遗留网页开关，也不能把夹带私有材料的工作误签为纯公开查询。"""
    work = task()
    line = "普通款表面为金属。"
    digest(work, line)
    document(work, "本机信息。", {"kind": kind})
    assert not public_lookup(work)
    assert listen(work, line) is None


@pytest.mark.parametrize("kind", ["web", "web_page"])
@pytest.mark.parametrize("scenario", ["contradictory", "same", "unread", "clipped", "other"])
def test_omitted_evidence_can_veto_a_disputed_figure_but_cannot_be_quoted(kind, scenario):
    """防止任务模型避开矛盾页面只读一方，也不能把未引、未读或不同问题的材料念出来。"""
    work = task("铜山水壶容量")
    line = "铜山水壶容量为1500毫升。"
    key = page(work, line)
    other = {"same": "铜山水壶容量为1.5升。", "other": "铜山水壶的重量为720克。"}.get(scenario, "铜山水壶容量为2升。")
    if kind == "web":
        omitted = digest(work, other, title=work.task)
    else:
        omitted = page(work, other, title=work.task, host="two")
    if scenario == "unread":
        work.read_ranges.pop(omitted)
    elif scenario == "clipped":
        work.read_ranges[omitted] = [(1, len(work.materials.sources[omitted]["text"]))]
    result = listen(work, line, [key])
    if scenario == "contradictory":
        assert result is None and work.record["phone_summary"]["answer"] == ""
    else:
        assert result.local == line and other not in result.cloud
    assert work.finished["citations"] == [key]


@pytest.mark.parametrize("answer", [
    "搜索摘要的证据不足。", "没查到可信的说明。", "还未找到可用信息。", "官方没有证实，暂时无法确认。",
    "本次调查不能确定。", "暂时找不到能交叉核实的出处。", "还不确定两项规格指向同一款。"
])
def test_model_abstention_cannot_be_turned_into_a_definite_report(answer):
    """模型声明证据不足时不能偷偷改说旧的肯定结论。"""
    work = task("铜山水壶容量")
    digest(work, "铜山水壶容量为1500毫升。", title=work.task)
    assert listen(work, answer) is None


_MEASURED = ("陈思：两市公布 青杉桥长度包括东侧引桥 "
             "而本次公布的青杉桥长度数据890.65米是包含东侧引桥的长度，不是主桥长度。")
_SHORT = "本次公布的青杉桥长度为890.65米，包含东侧引桥的长度，不是主桥长度。"


@pytest.mark.parametrize("kind", ["page", "正文", "摘要"])
@pytest.mark.parametrize("model", ["原话", "改写", "无模型"])
@pytest.mark.parametrize("question,original,expected", [
    ("青杉桥长度", _MEASURED, _SHORT),
    ("曙光新城面积", "方淼：双方确认 曙光新城面积包括配套区域 而本次公布的曙光新城面积数据3000平方米是包含配套区域的面积，不是套内面积。",
     "本次公布的曙光新城面积为3000平方米，包含配套区域的面积，不是套内面积。"),
    ("清水楼周一开放吗", "除法定节假日外， 清水楼全年实行周一全天闭馆的措施。",
     "除法定节假日外，清水楼全年实行周一全天闭馆。"),
    ("为什么会出现海雾", "海雾，又称平流雾，简称雾，是海上的一种自然现象，当暖湿空气经过较冷的水面，因温度降低而发生凝结，形成小水滴。",
     "海雾是海上的一种自然现象，当暖湿空气经过较冷的水面，因温度降低而发生凝结，形成小水滴。"),
])
def test_verified_facts_are_spoken_directly_from_the_full_reading(kind, model, question, original, expected):
    """已读原句才能重排，摘要保留标识，模型错误改写与原始证据都不进入简化规则。"""
    work = task(question)
    if kind == "page":
        key = page(work, original, title=question)
    else:
        key = digest(work, original, quality=kind, title=question)
    before = work.materials.sources[key]["text"]
    reply = listen(work, {"原话": original, "改写": "肯定开放，门票是1234元，长度为78米。"}.get(model))
    assert reply.local == ("搜索摘要提到，" if kind == "摘要" else "") + expected
    assert work.materials.sources[key]["text"] == before and original in before
    assert work.finished["citations"] == [key]


@pytest.mark.parametrize("value,expected", [("约", "约为"), ("不超过", "不超过"), ("不足", "不足")])
def test_measurement_keeps_the_original_bound(value, expected):
    """即使量值带范围词，也不能丢掉量词、精度或范围说明。"""
    work = task("青杉桥长度")
    page(work, _MEASURED.replace("890.65", value + "890.65"), title=work.task)
    assert listen(work).local == _SHORT.replace("为890.65", expected + "890.65")


@pytest.mark.parametrize("before,after", [
    ("陈思", "未经证实"), ("陈思", "假设"), ("陈思", "辟谣"), ("陈思", "旧版"),
    ("陈思", "网传"), ("陈思", "演示"), ("陈思", "仅限测试"),
    ("两市公布", "2023年公布"), ("包括东侧引桥", "包括西侧引桥"),
    ("青杉桥长度包括", "青杉桥宽度包括"), ("本次公布的", "本次拟公布的"),
    ("不是主桥长度", "不是主桥长度，且只在冬季适用"),
])
def test_a_heading_with_extra_scope_or_uncertainty_is_not_a_removable_byline(before, after):
    """不把未复现的年份、范围、限定、否定和不确定性当成重复署名剪掉。"""
    work = task("青杉桥长度")
    raw = _MEASURED.replace(before, after)
    page(work, raw, title=work.task)
    reply = listen(work, _SHORT)
    assert reply is None or reply.local.endswith(raw)


@pytest.mark.parametrize("question,body", [
    ("青山 A20 价格", "青山 A20 仅在试售期为1299元，不含运费。"),
    ("2026年青杉桥长度", "2026年青杉桥长度为850米。"),
    ("清水楼周一开放吗", "仅限预约成功的访客，清水楼周一下午不开放。"),
])
def test_numbers_negative_qualifiers_and_brand_are_not_rephrased_by_model(question, body):
    """无可信模板的正文逐字保留年、版本、否定或条件，不让模型口中的新数字覆盖证据。"""
    work = task(question)
    digest(work, body, title=question)
    assert listen(work, "2027年青山 A20 Lite 只需899元，周一上午不开门。").local == body


@pytest.mark.parametrize("reason", ["unread", "uncited", "mixed", "private"])
def test_compression_never_makes_ineligible_sources_public(reason):
    """即使能识别标题结构，也不可以仅凭后半段、私人混合材料或未引的整句播报。"""
    work = task("青杉桥长度")
    raw = _MEASURED.replace("陈思", "我的密码") if reason == "private" else _MEASURED
    key = page(work, raw, title=work.task)
    if reason == "unread":
        work.read_ranges[key] = [(raw.index("本次"), len(raw))]
    if reason == "mixed":
        document(work, "合成备注。", {"kind": "user_text"})
    assert listen(work, _SHORT, [] if reason == "uncited" else [key]) is None


@pytest.mark.parametrize("omitted", [False, True])
def test_negated_measurement_scope_does_not_hide_a_conflicting_value(omitted):
    """后半句否定的是另一种测量范围，不能因此跳过前半句两个明确值的比较。"""
    work = task("青杉桥长度")
    first = page(work, _MEASURED, title=work.task)
    other = page(work, "青杉桥长度为880米。", title=work.task, host="second")
    result = listen(work, _SHORT, [first] if omitted else [first, other])
    if omitted:
        assert result is None
    else:
        assert "不一致" in result.local and "880米" in result.local and "890.65米" in result.local


def test_editorial_fragment_does_not_hide_the_clear_same_value():
    """有两个相同的已读测量结果时，优先直接原句，避免把采访标题当成答复的一部分。"""
    work = task("青杉桥长度")
    plain = "青杉桥长度为890.65米。"
    digest(work, "编辑整理：多地发布 " + plain, plain, title=work.task)
    assert listen(work).local == plain


@pytest.mark.parametrize("query,tail,short", [
    ("云影是如何形成的", "分为线状、点状、片状三种形态。", "分为三种形态。"),
    ("为什么会出现云影", "由东至西呈浅蓝、蓝、深蓝 3种颜色。", "由东至西呈3种颜色。"),
    ("为什么会出现云影", "分为线状、点状、片状四种形态。", ""),
    ("为什么会出现云影", "分为线状、点状、线状三种形态。", ""),
    ("为什么会出现云影", "分为线状、点状、片状等形态。", ""),
    ("为什么会出现云影", "分为线状、点状、片状三种形态，阴天除外。", ""),
    ("云影如何形成，有哪些形态", "分为线状、点状、片状三种形态。", ""),
])
def test_pure_cause_condenses_only_an_explicit_matching_enumeration(query, tail, short):
    """只有不问清单且项目、总数一致，才在末尾只读分类总数，不能删例外或方位。"""
    work = task(query)
    cause = "云影是自然界的一种现象，当云层遮住太阳光时，地面形成阴影，"
    digest(work, cause + tail, quality="摘要", title=query)
    assert listen(work).local == "搜索摘要提到，" + cause + (short or tail)


@pytest.mark.parametrize("query", ["青杉桥长度是谁公布的", "青杉桥长度的来源", "青杉桥长度何时发布"])
def test_byline_is_evidence_if_the_question_includes_attribution(query):
    """询问机构、日期、发布人时不删掉报道里的署名或发布方。"""
    work = task(query)
    page(work, _MEASURED, title=query)
    reply = listen(work)
    assert reply is None or reply.local.endswith(_MEASURED)
