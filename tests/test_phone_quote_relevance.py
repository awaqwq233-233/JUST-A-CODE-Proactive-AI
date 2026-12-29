"""离线复核公开资料回执的相关性。视图、查询和网页都是内存中的合成资料。"""

import pytest

from test_phone_quotes import digest, listen, page, task
from src.brain.agent.phone_quotes import public_summary


def visual_task(name, question, term):
    """保留本轮已读的受限物名与首查，模拟观察后继续查询同一物体的任务。"""
    work = task(question)
    fact = f"画面可能是{name}。"
    work.record["source"].update(job="assistant", lookup=True, public_view=True,
                                 view_fact=fact, view_query=f"{name} {term}")
    work.materials.add("当前观察", fact, {"kind": "phone_view"}, "V1")
    work.read_ranges["V1"] = [(0, len(fact))]
    return work


@pytest.mark.parametrize("model", [False, True])
@pytest.mark.parametrize("quality", ["摘要", "正文"])
@pytest.mark.parametrize("name,question,term,advice", [
    ("绿萝", "镜头里这盆花先认一下，然后去网上查查它怎么过冬。", "冬季养护 越冬温度", "冬季应减少浇水频率。"),
    ("吊兰", "这是什么植物，再帮我查查它冬天怎么养。", "冬季养护", "冬天要搬入室内防寒。"),
    ("毛巾", "看看手里这件东西，再上网查清洗步骤。", "清洁方法", "可以用清水冲洗干净。"),
])
def test_keep_observed_subject_with_an_elliptical_reply(model, quality, name, question, term, advice):
    """回答省略主语时，先说候选物名，再完整播读已标明来源类型的做法。"""
    work = visual_task(name, question, term)
    key = digest(work, advice, quality=quality, title=name + term)
    reply = listen(work, "我觉得这是仙人球。" if model else None)
    prefix = "搜索摘要提到，" if quality == "摘要" else ""
    assert reply.local == reply.cloud == f"看起来像{name}。" + prefix + advice
    assert work.finished["citations"] == ["V1", key]


@pytest.mark.parametrize("invalid", ["unread", "uncited", "different", "private", "unrelated"])
def test_no_unverified_subject_can_be_attached_to_advice(invalid):
    """画面未读全、未引用、被替换、不再公开或查询的是另一物品，均不能拼接两项资料。"""
    work = visual_task("绿萝", "先认一下这盆花，再上网查它如何过冬。", "冬季养护")
    if invalid == "unrelated":
        work.record["source"]["view_query"] = "吊兰 冬季养护"
    title = "吊兰冬季养护" if invalid == "unrelated" else "绿萝冬季养护"
    key = digest(work, "冬季要注意保暖，减少浇水。", title=title)
    if invalid == "unread":
        work.read_ranges["V1"] = [(0, 3)]
    if invalid == "different":
        work.record["source"]["view_fact"] = "画面可能是月季。"
    if invalid == "private":
        work.record["source"]["public_view"] = False
    assert listen(work, "查到了。", [key] if invalid == "uncited" else ["V1", key]) is None


def test_whole_subject_and_quote_must_fit_together():
    """单句能播、加上主语就超长时，换用下一句，保留主语和末尾条件。"""
    work = visual_task("绿萝", "这盆是什么，查查怎么过冬。", "冬季养护")
    first = "冬季要减少浇水次数，" + "并注意避免积水" * 14 + "。"
    short = "冬季应移入室内防寒。"
    assert len(first) <= 112 < len("看起来像绿萝。" + first)
    digest(work, first, short, title="绿萝冬季养护")
    assert listen(work, first).local == "看起来像绿萝。" + short


def test_named_advice_does_not_repeat_the_visual_subject():
    """可直接听清对象的完整原句只说一次物名。"""
    work = visual_task("绿萝", "这盆花怎么过冬，查一下。", "冬季养护")
    line = "绿萝冬季应适当减少浇水。"
    page(work, line, title="绿萝养护")
    assert listen(work).local == line


@pytest.mark.parametrize("model", [True, False])
@pytest.mark.parametrize("origin", ["正文", "摘要", "网页"])
@pytest.mark.parametrize("question,aside,explanation", [
    ("为什么会出现彩虹", "之所以多在傍晚观察，是因为形成彩虹需要合适的角度（下文讲解）。",
     "彩虹是光学现象，当阳光照射水滴时，光线被折射和反射，形成彩色光弧。"),
    ("海雾是怎么形成的", "海雾是由多种因素造成的，具体过程见下文。",
     "海雾是由暖湿空气经过较冷的海面，水汽凝结形成的。"),
    ("霜花的形成原理", "霜花是由环境条件变化引起的，详见下图。",
     "霜花是由水汽在寒冷的物体表面凝华形成的。"),
])
def test_explanations_take_priority_over_time_and_cross_references(model, origin, question, aside, explanation):
    """即使首选项或模型首句选了观察时机、图文指代，也优先读能独立说明成因的原句。"""
    work = task(question)
    if origin == "网页":
        page(work, aside + explanation, title=question)
    else:
        digest(work, aside, explanation, quality=origin, title=question)
    prefix = "搜索摘要提到，" if origin == "摘要" else ""
    assert listen(work, aside if model else None).local == prefix + explanation


def test_better_wording_cannot_promote_an_uncited_source():
    """只引用了指向下文的句子时，不能改读未被引用的解释，也不剪掉指代。"""
    work = task("海雾是怎么形成的")
    line = "海雾是由暖湿空气遇冷凝结形成的，详见下图。"
    key = page(work, line)
    page(work, "暖湿空气降温后凝结成许多小水滴，从而形成海雾。")
    assert listen(work, line, [key]).local == line


def test_forecast_summary_is_not_replaced_by_a_web_quote():
    """已有时间地点明确的天气回执时，保留原预报，避免把公开网页的另一时段插入其中。"""
    work = task("明天海城的天气")
    forecast = {"kind": "forecast", "answer": "海城明天上午多云，午后有雨。"}
    work.record["phone_summary"] = forecast.copy()
    key = page(work, "海城今天的天气为晴。")
    work.finished = {"status": "completed", "citations": [key], "answer": "海城今天的天气为晴。"}
    public_summary(work)
    assert work.record["phone_summary"] == forecast


_DRY = "开封后的干果应密封放在阴凉干燥的地方，避开阳光直射和有明显气味的物品"
_COLD = ("若需临时保存（最多5天），可选择密封后 冷藏 （4℃以下），但需注意："
         "冷藏仅延缓水分流失，无法完全避免氧化，且取出后需要充分回温，减少包装袋表面水汽凝结的影响。")


@pytest.mark.parametrize("origin", ["正文", "摘要", "网页"])
@pytest.mark.parametrize("mode", ["冷藏", "冷冻"])
@pytest.mark.parametrize("query,model", [("干果如何防潮保存", True), ("如何保存干果", False)])
def test_optional_storage_branch_keeps_the_whole_first_instruction(origin, mode, query, model):
    """普通保存问句可用已核验且独立的常温方案，保留原条件、注意事项、来源及证据全文。"""
    work = task(query)
    raw = _DRY + "；" + _COLD.replace("冷藏", mode)
    title = "干果的保存方法"
    assert len(raw) > 112
    if origin == "网页":
        key = page(work, raw, title=title)
    else:
        key = digest(work, raw, quality=origin, title=title)
    reply = listen(work, raw if model else None)
    prefix = "搜索摘要提到，" if origin == "摘要" else ""
    assert reply.local == reply.cloud == prefix + _DRY + "。"
    assert raw in work.materials.sources[key]["text"] and work.finished["citations"] == [key]


@pytest.mark.parametrize("old,new", [
    ("若需临时保存", "但只有在短期保存时"),
    ("若需临时保存", "上述保存方法仅限于"),
    ("若需临时保存", "除非临时保存"),
    ("可选择", "必须选择"),
    ("但需注意：冷藏", "但需注意：上述方法"),
    ("减少包装袋表面水汽凝结的影响", "上述方法并不适用于潮湿地区"),
    ("减少包装袋表面水汽凝结的影响", "但密封后仍必须转入其他容器"),
    ("减少包装袋表面水汽凝结的影响", "但前者在夏天有较高的变质风险"),
    ("减少包装袋表面水汽凝结的影响", "密封放在阴凉处照样可能发霉"),
    ("避免氧化", "避免氧化※"),
    ("避免氧化", "避免氧化；仅限冬季"),
    ("避免氧化", "避免氧化，点击确认"),
    ("开封后的", "网传开封后的"),
    ("开封后的干果", "开封后的茶叶"),
])
def test_storage_qualifiers_and_unsafe_content_never_disappear(old, new):
    """不把修正、例外、回指、别的物品、额外分支或无法签发的文本藏在省略处。"""
    work = task("干果如何防潮保存")
    raw = (_DRY + "；" + _COLD).replace(old, new)
    assert len(raw) > 112
    page(work, raw, title="干果的保存方法")
    assert listen(work, _DRY + "。") is None


@pytest.mark.parametrize("query", ["干果如何冷藏保存", "干果如何防潮保存，能放冰箱吗", "开封后的干果能保存多久"])
def test_storage_question_about_temperature_or_duration_needs_that_branch(query):
    """关注低温、时限或复合条件时，不能把常温做法当作完整答复。"""
    work = task(query)
    page(work, _DRY + "；" + _COLD, title="干果的保存方法")
    assert listen(work) is None


@pytest.mark.parametrize("origin", ["正文", "摘要"])
def test_short_storage_quote_keeps_all_its_conditions(origin):
    """能够完整签发的原句仍保留备选方法、温度和期限。"""
    work = task("干果怎么保存")
    raw = _DRY + "；若需临时保存（最多5天），可选择密封后冷藏（4℃以下）。"
    digest(work, raw, quality=origin, title="干果的保存方法")
    assert listen(work).local.endswith(raw)


@pytest.mark.parametrize("state", ["unread", "uncited", "unfocused"])
def test_partial_storage_text_never_qualifies_as_a_complete_source(state):
    """只读到第一段或缺少原始整句引用时，即使第一段有用也不能播出。"""
    work = task("干果如何防潮保存")
    raw = _DRY + "；" + _COLD
    key = digest(work, raw, title="干果的保存方法", focused=state != "unfocused")
    if state == "unread":
        work.read_ranges[key] = [(0, work.materials.sources[key]["text"].index("；"))]
    assert listen(work, _DRY + "。", [] if state == "uncited" else [key]) is None
