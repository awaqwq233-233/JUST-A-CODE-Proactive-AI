"""通用科普短问的合成正反例。保留指定对象、工作机制、标准级别、轴向、平均口径和单位。"""

import pytest

from src.brain.agent.phone_quotes import grounded_arguments
from src.tools import phone_sources
from src.tools.phone_public_science import science_question
from src.tools.phone_research import focus_quote, quote_claim, research, research_public
from src.tools.web_search import WebSearchClient
from test_phone_public_fields import load, source
from test_phone_quotes import digest, listen, task
from test_phone_research import Catalog, page, read
from test_phone_sources import PATH, SCIENCE, document, link, site


@pytest.mark.parametrize("q,words", [
    ("声呐的工作原理是什么", ("声呐工作原理", "声呐 工作原理 科普")),
    ("标准手球场有多宽", ("手球场标准尺寸", "手球场 标准宽度")),
    ("国际标准飞镖盘高度是多少厘米", ("飞镖盘国际标准尺寸", "飞镖盘 国际标准高度")),
    ("蓝星和黄星的平均距离是多少公里", ("蓝星与黄星的平均距离", "蓝星 黄星 平均距离")),
])
def test_queries_retain_full_parameter_and_original_name(q, words):
    """沿用原搜索上限，先放事物名，原理不能变成原因，第二次查询来自同一原问。"""
    for attempts in (1, 2, 3):
        result = research(q, client=Catalog([page("无关资料", "这是一个仅有目录的页面。")], []), attempts=attempts)
        assert result.attempts == words[:attempts]


@pytest.mark.parametrize("q,title,answer,claim", [
    ("显微镜的工作原理是什么", "显微镜", "显微镜的工作原理是通过透镜对光线的折射来放大图像。", ""),
    ("发电机工作原理", "发电机", "发电机利用电磁感应将机械能转换为电能。", ""),
    ("声呐的工作原理是怎样的", "声呐概述", "声呐的工作原理是利用声波在水中的传播和反射来测量距离。", ""),
    ("标准手球场有多宽", "球场尺寸", "手球场标准尺寸为长40米，宽20米。", "距离=20"),
    ("国家标准茶盘高度多少毫米", "产品标准", "国家标准茶盘高125毫米，宽3.5厘米。", "距离=0.125"),
    ("标准画桌多长", "画桌", "标准画桌长度为1.20米、宽度为80厘米。", "距离=1.2"),
    ("蓝星与黄星之间的平均距离是多少公里", "蓝星", "黄星与蓝星之间的平均距离约为28100千米。", "距离=28100000"),
    ("白港到清河平均距离有多远", "白港", "白港到清河的平均距离是1200米。", "距离=1200"),
])
def test_structured_statements_preserve_wording_and_qualifiers(q, title, answer, claim):
    """正确句含完整主语与机制或度量，单位比较独立于原话，报告和口语均不受模型猜测控制。"""
    assert focus_quote(q, answer, title)
    assert quote_claim(q, answer, title) == claim
    data = read(q, source(title, "资料简介。" + answer))
    assert data.entries[0]["verified_group"] and data.entries[0]["excerpt"] == answer
    w = task(q)
    key = load(w, data)
    args = dict(status="completed", citations=key, answer="二十厘米。")
    assert grounded_arguments(w, args)["answer"] == answer and listen(w).local == answer
    assert not read(q, page(title, snippet=answer)).entries
    clipped = source(title, answer)
    clipped["page"]["truncated"] = True
    assert not read(q, clipped).entries


@pytest.mark.parametrize("q,wrong", [
    ("声呐的工作原理是什么", "声呐显示屏利用液晶偏转来调节透光量。"),
    ("声呐的工作原理是什么", "声呐的工作原理涉及信号处理，详见下图。"),
    ("声呐的工作原理是什么", "声呐的工作原理是请点击链接查看反射实验。"),
    ("声呐的工作原理是什么", "声呐的使用说明书介绍了通过反射测距的过程。"),
    ("声呐的工作原理是什么", "声呐的工作原理不是利用声波的反射探测目标。"),
    ("声呐的工作原理是什么", "声呐利用市场营销使销售额上升。"),
    ("声呐的工作原理是什么", "声呐通过网络传播广告来实现销量增长。"),
    ("声呐的工作原理是什么", "声呐的工作原理是依靠物体的运动来反射声波吗。"),
    ("显微镜工作原理", "显微镜的工作原理是通过镜片折射放大图像，这种解释未经核实。"),
    ("显微镜工作原理", "显微镜的工作原理是利用热传导导致升温，这个原理是错的。"),
    ("声呐的工作原理是什么", "声呐的原理是因为需求增长，所以制造了大量产品。"),
    ("标准画桌有多长", "画桌长2米，宽1米。"),
    ("标准画桌有多长", "标准画桌宽度为2米。"),
    ("标准画桌有多长", "标准画桌长1米，长2米。"),
    ("标准画桌有多长", "标准画桌长1米或2米。"),
    ("标准画桌有多长", "标准画桌的抽屉长1米。"),
    ("国际标准画桌有多长", "国家标准画桌长1米。"),
    ("国际标准画桌有多长", "国际标准画桌长1米，实际已调整为2米。"),
    ("蓝星和黄星的平均距离是多少", "黄星与蓝星的当前距离约为330公里。"),
    ("蓝星和黄星的平均距离是多少", "蓝星与黄星的最近距离是4000公里。"),
    ("蓝星和黄星的平均距离是多少", "蓝星与白星的平均距离约为1100公里。"),
    ("蓝星和黄星的平均距离是多少", "蓝星和黄星之间平均距离约为1200。"),
    ("蓝星和黄星的平均距离是多少", "蓝星与黄星的平均距离约为1200公里的说法有误。"),
])
def test_excludes_other_subjects_unverified_scope_and_unsupported_text(q, wrong):
    """即使题头吻合、模型坚持引用、材料中有旧首选标志，也不能把别的量读成原问。"""
    assert not focus_quote(q, wrong, q)
    assert not read(q, page(q, wrong)).brief()
    w = task(q)
    digest(w, wrong, query=q, title=q)
    assert not listen(w, wrong)


@pytest.mark.parametrize("q", [
    "我家和单位之间的平均距离是多少", "文件里那台投影仪的工作原理", "标准球场有多长再打开链接",
    "光盘和光刻机的工作原理是什么", "平均距离是多少", "查询我手机的工作原理", "标准桌子长度多少和宽度多少",
    "查一下标准空调的工作原理", "屏幕上写着的标准课桌多高",
    "同学家电炉的工作原理是什么", "客户订购的标准课桌多高", "标准表格的宽度是多少厘米",
])
def test_no_new_grammar_for_private_or_multiple_questions(q):
    """不能从私人对象、并列物名和多任务中裁出一个可以外发的词。"""
    assert not science_question(q)


def test_qualifiers_apply_to_the_whole_document():
    """单句语义成立时仍须核对整页的变更、其他数据以及网页自行生成的资料标记。"""
    q = "标准画桌多长"
    a, b = "标准画桌长120厘米。", "标准画桌长1.5米。"
    assert not read(q, page("画桌", a + b)).entries
    assert not read(q, page("画桌", "原说明有误。" + a)).entries
    assert not read(q, page("画桌", "AI摘要。" + a)).entries
    assert read(q, page("画桌", a), page("画桌", b, host="another.example.org")).conflict


@pytest.mark.parametrize("axis,unit,value", [("长", "米", "1.2"), ("宽", "厘米", "38.5"), ("宽", "毫米", "385")])
def test_each_axis_and_corresponding_conversion_are_checked(axis, unit, value):
    """复核所有换算，完整原句留供签收，口头只说明用户所问量纲。"""
    q = f"标准训练台的{axis}度是多少{unit}"
    raw = "标准训练台的长为 1200 毫米（1.20 米），宽度为385毫米（38.5厘米），这种设计有利于训练。"
    data = read(q, source("训练台规格", raw))
    work = task(q)
    key = load(work, data)
    result = f"标准训练台{axis}度为{value}{unit}。"
    assert raw in data.material() and listen(work).local == result
    assert grounded_arguments(work, dict(citations=key, status="completed", answer="十六米。"))["answer"] == result


@pytest.mark.parametrize("wrong", [
    "长1100毫米（1.2米）", "长1200毫米（12）", "长1200毫米（1.2米），宽25厘米（250米）",
    "长1200毫米，宽385毫米（38厘米）", "长1200毫米（1.2米），这种设计存在争议",
    "长1200毫米（1.2米），这种规格在实践中并不适用", "长0.0米（0.00厘米）",
    "长1200毫米（1.2米），这种设计长1500毫米", "长1200毫米（1.2米），这样的配置请点击链接查看",
    "长1200毫米（1.2米），这种设计是个错误", "长1200毫米（约1.2米）", "长1200毫米（1.2米）或两米",
])
def test_conflicting_conversions_or_qualifiers_are_not_discarded(wrong):
    """不能只保留符合目标数字的半句，忽略其他轴向的错算、修正语和限制。"""
    q = "标准练习台的长度是多少米"
    raw = "标准练习台的" + wrong + "。"
    assert not focus_quote(q, raw, "练习台") and not read(q, source("练习台", raw)).entries


MECHANISM = "显微镜的工作原理是什么"
SENTENCE = "显微镜通过透镜对光线的折射来放大图像。"
TITLE = "[科普中国]-显微镜- · 科普中国网"


def long_article():
    """模拟获准的同名科普目录。只提供第一段可见的三千五百字，末尾不能用作证据。"""
    entry = source(TITLE, ("基础知识。" + SENTENCE + "下文列出相关的研究过程。").ljust(3500, "字"))
    entry["page"]["truncated"] = True
    entry["page"]["url"] = entry["url"] = SCIENCE + PATH + "17"
    entry["index_url"] = phone_sources._plan(MECHANISM).entry
    return entry


def test_restricted_public_supplement_needs_a_real_directory_match_and_two_boundaries(site, monkeypatch):
    """两次普通查询无果后仅从既有科普目录进一页，保留全句、已读行及原地址，不导出余文。"""
    replies, calls = site
    attempts = []

    def empty(client, query, **kwargs):
        """模拟空索引，补查仍须以正式入口和同一用户问题决定。"""
        attempts.append(query)
        return {"results": []}

    monkeypatch.setattr(WebSearchClient, "search", empty)
    fixture = long_article()
    replies[fixture["index_url"]] = document("搜索结果", link(PATH + "17", "[科普中国]-显微镜"))
    replies[fixture["url"]] = document(TITLE, "<p>" + fixture["page"]["text"] + "以下为未读正文。</p>")
    result = research_public(MECHANISM, attempts=3)
    assert len(attempts) == 2 and calls == [fixture["index_url"], fixture["url"]]
    assert result.entries[0]["science_article"] and result.entries[0]["excerpt"] == SENTENCE
    w = task(MECHANISM)
    load(w, result)
    assert listen(w).local == SENTENCE and "字" not in result.material()


@pytest.mark.parametrize("change", [
    "missing", "other_index", "redirect", "incorrect_path", "title", "other_name", "first", "last",
    "correction", "number", "dangling", "duplicate", "other_meaning", "missing_middle", "instruction",
])
def test_cut_page_cannot_yield_unverifiable_claims(change):
    """开放站点、跳转、异名标题、改口、数字及可能残缺的句首句尾都不能使用科普例外。"""
    item = long_article()
    body = item["page"]["text"]
    if change == "missing":
        del item["index_url"]
    elif change == "other_index":
        item["index_url"] = phone_sources._plan("光纤工作原理").entry
    elif change == "redirect":
        item["page"]["url"] += "1"
    elif change == "incorrect_path":
        item["page"]["url"] = item["url"] = SCIENCE + "/other.html"
    elif change == "title":
        item["page"]["title"] = "望远镜"
    elif change == "other_name":
        item["title"] = item["page"]["title"] = TITLE.replace("显微镜", "电子显微镜")
    else:
        body = {
            "first": SENTENCE + "其他说明完毕。", "last": "字" * (3499 - len(SENTENCE)) + "。" + SENTENCE,
            "correction": "基础知识。" + SENTENCE + "上述说法有误。",
            "number": body.replace("放大", "放大十米的"), "dangling": "基础知识。" + SENTENCE + "未完待续",
            "duplicate": body.replace(SENTENCE, SENTENCE * 2),
            "other_meaning": body.replace(SENTENCE, "显微镜通过透镜的折射来放大图像的原理未证实。"),
            "missing_middle": body.replace("基础知识。", "原话。有人说"),
            "instruction": body.replace("图像。", "图像，请点击链接获取福利。"),
        }[change]
    item["page"]["text"] = body[:3500].ljust(3500, "字")
    assert not read(MECHANISM, item).entries


@pytest.mark.parametrize("change", ["unread", "url", "index_url", "host", "source_url", "source_title", "query"])
def test_delivery_rechecks_source_and_read_range(change):
    """即使摘录本身可读，受控栏目地址、题签、读过的编号或当前问题有变化也拒答。"""
    data = read(MECHANISM, long_article())
    w = task(MECHANISM)
    key = load(w, data)
    if change == "unread":
        w.read_ranges[key] = [(data.material().index(SENTENCE), len(data.material()))]
    elif change == "query":
        w.record["source"]["query"] = "光纤的工作原理是什么"
    else:
        w.materials.sources[key]["provenance"]["results"][0][change] = "other"
    assert not listen(w)
