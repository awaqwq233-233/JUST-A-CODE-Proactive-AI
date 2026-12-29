"""只用公开合成页面核对随身查询的来源范围、口语焦点与受限重读。"""

import asyncio
from collections import Counter
from html import escape
from types import SimpleNamespace

import httpx
import pytest

from src.brain.agent.capabilities import execute_extension
from src.tools import phone_research as research
from src.tools import phone_sources
from src.tools.web_search import SearchCancelled, SearchError, WebSearchClient


async def resolve(host, port):
    """离线解析公开例域，源站仍由真实权限逻辑逐次核对。"""
    return ["93.184.216.34"]


def feed(items):
    """组装未读网页的固定 RSS 响应。"""
    data = "".join(f"<item><title>{escape(title)}</title><link>{escape(url)}</link>"
                   f"<description>{escape(summary)}</description></item>" for title, url, summary in items)
    return httpx.Response(200, text=f"<rss><channel>{data}</channel></rss>",
                          headers={"Content-Type": "application/rss+xml"})


def article(title, text):
    """以足够长的静态正文和唯一标题模拟公开发布者。"""
    body = f"<title>{title}</title><article>{text}这是网站的通用页脚，发布日期与具体生效时间需单独核对。</article>"
    return httpx.Response(200, content=body.encode(), headers={"Content-Type": "text/html; charset=utf-8"})


def offline(handler):
    """仅替换网络传输，保留正式签发、时间和取消逻辑。"""
    def send(request):
        """不向任意文章传送 cookie、授权或额外凭据。"""
        assert request.url.host == "93.184.216.34"
        assert request.headers["Host"] == request.extensions["sni_hostname"]
        assert "cookie" not in request.headers and "authorization" not in request.headers
        return handler(request)

    return WebSearchClient(transport=httpx.MockTransport(send), resolver=resolve, timeout=3)


def test_repeat_index_uses_fresh_domains_then_links_and_never_crosses_questions():
    """首轮三页不可读时，同一索引改词不浪费额度。再次独立提问允许重新读取。"""
    seen = Counter()
    valid = "青果树在北方冬季要移到室内防冻。"

    def handler(request):
        """记录每个真实尝试。正文只存在于第六个候选。"""
        path = request.url.path
        seen[path] += 1
        if path == "/search":
            return feed([("青果树", f"https://host{i}.example.org/{i}", "") for i in range(1, 10)])
        if path == "/6":
            return article("青果树", valid)
        return httpx.Response(403)

    client = offline(handler)
    for i in (1, 2):
        digest = research.research_public("青果树怎么过冬", client=client, attempts=3)
        assert digest.brief() == "网页提到，" + valid
        assert seen == Counter({"/search": 2 * i, **{f"/{key}": i for key in range(1, 7)}})
    assert not client._research


def test_substantial_later_result_can_move_into_the_first_three():
    """直指对象的科普条目应排在同名词典与图集之前。"""
    seen = []
    spoken = "梅草春季应减少浇水，避免盆土积水。"

    def handler(request):
        """在前三条无效介绍的后面放入同题相关条目。"""
        path = request.url.path
        if path == "/search":
            generic = [("梅草图鉴", f"https://host{i}.example.org/{i}", "") for i in range(5)]
            return feed(generic + [("梅草春季养护", "https://nature.example.org/advice", "")])
        seen.append(path)
        return article("梅草春季养护", spoken) if path == "/advice" else httpx.Response(403)

    digest = research.research("梅草春季怎么养", client=offline(handler), attempts=1)
    assert len(seen) == 3 and "/advice" in seen
    assert digest.brief() == "网页提到，" + spoken


@pytest.mark.parametrize("meta", ["<meta property>", "<meta name>", '<meta property="article:published_time" content>'])
def test_an_empty_metadata_field_cannot_abort_other_public_sources(meta):
    """空日期不能损坏并发的其它结果，也不能编造页面发布时间。"""
    answer = "白兰花春天应适量浇水。"

    def handler(request):
        """一个站点元数据有缺损，另一个站点返回实际养护内容。"""
        if request.url.path == "/search":
            return feed([("白兰花", "https://a.example.org/one", ""),
                         ("白兰花", "https://b.example.org/two", "")])
        if request.url.path == "/one":
            return article("白兰花", meta + "白兰花的主要观赏价值体现在花色上，园林建设也常使用。")
        return article("白兰花", answer)

    client = offline(handler)
    assert not client.read_page("https://a.example.org/one")["date_metadata"]
    assert research.research("白兰花春季怎么养", client=client, attempts=1).brief() == "网页提到，" + answer


@pytest.mark.parametrize("question,title,wrong,right", [
    ("云山茶冬季养护", "云山茶", "云山茶能净化空气，建议摆在书桌上。", "冬季应移入室内防冻。"),
    ("云山茶冬天如何养护", "云山茶", "春季要给云山茶修剪枝叶。", "寒冬应将云山茶移入室内防寒。"),
    ("石榴怎么过冬", "石榴栽培", "石榴夏季要保持通风。", "越冬需减少浇水频率。"),
    ("风信子冬天如何浇水", "风信子养护", "冬季应暂停施肥。", "冬季应减少浇水。"),
    ("白兰花冬季最低温度", "白兰花", "冬季适宜生长温度为20℃。", "越冬最低温度应在8℃以上。"),
    ("蓝玉水壶内胆的材质", "蓝玉水壶", "蓝玉水壶外壳采用金属。", "蓝玉水壶内胆采用陶瓷。"),
    ("悠然 JX-816耳机充电盒重量", "悠然 JX-816 充电盒", "耳机单耳重量5克。", "充电仓重量42克。"),
    ("白风吹风机整机重量", "白风吹风机", "白风吹风机电源线重40克。", "白风吹风机整机重量是320克。"),
    ("秋水滤芯如何清洗", "秋水净水器", "秋水滤网应当用清水冲洗。", "秋水滤芯应当用清水冲洗。"),
    ("钢制水池怎么保养", "钢制水池", "钢制水池也可以用于厨房和洗衣房。", "钢制水池保养可用软布擦干水分。"),
    ("麦片如何保存", "麦片", "先将牛奶放入锅中，再加入麦片煮熟。", "麦片应放入干燥的密封罐。"),
    ("咖啡应该怎么储藏", "咖啡", "建议用热水冲泡咖啡。", "应将咖啡密封避光存放。"),
    ("饼干如何防潮保存", "饼干", "饼干可放在常温环境下。", "饼干应存放在干燥处并密封。"),
    ("蓝玉水壶内胆材质", "蓝玉水壶", "蓝玉水壶内胆为陶瓷，值得购买。", "蓝玉水壶内胆采用陶瓷。"),
    ("青石博物馆周一是否开放", "青石博物馆", "节日如遇周一闭馆则提前一天发放优惠券。",
     "除法定节假日外，青石博物馆每周一闭馆。"),
])
def test_season_component_and_timing_question_preserve_requested_scope(question, title, wrong, right):
    """同题标题不可掩盖正文的不同时间段、不同部件、不同动作或例外条件。"""
    assert not research.focus_quote(question, wrong, title)
    assert research.focus_quote(question, right, title)
    client = offline(lambda req: feed([(title, "https://book.example.org/intro", "")])
                     if req.url.path == "/search" else article(title, wrong + right))
    assert research.research(question, client=client, attempts=1).brief() == "网页提到，" + right


@pytest.mark.parametrize("question,other,mechanism", [
    ("为什么会出现海雾", "之所以在清晨观察海雾，是因为这一时段光线柔和，因此适合拍摄。",
     "海雾是因为近海空气中的水汽遇冷凝结而形成的。"),
    ("海雾是如何形成的", "海雾常造成航班延误，因此需要密切追踪。",
     "暖湿气流经过冷水面后，水汽凝结形成海雾。"),
    ("潮汐的成因", "潮汐对行船造成影响，因此预报潮汐变化尤为重要。",
     "潮汐主要由月球和太阳的引力引起。"),
    ("怎样产生回声", "回声研究项目是由实验中心发起的。", "声波碰到障碍物后反射回来，便形成了回声。"),
    ("露珠为什么会形成", "露珠经常出现在清晨，因为这个时间更容易观察。",
     "露珠由空气中的水蒸气遇冷凝结而成。"),
    ("为什么会有日食", "日食的观测时间因地区而不同，因此需要提前规划。",
     "当月球遮挡太阳光，地面部分区域就会出现日食现象。"),
])
def test_cause_excludes_timing_effects_and_news_even_with_more_causal_words(question, other, mechanism):
    """名词相同也要核对因果方向。不能让观测条件和灾害后果凭词频胜过过程。"""
    title = "基础知识"
    assert not research.focus_quote(question, other, title)
    assert research.focus_quote(question, mechanism, title)
    client = offline(lambda req: feed([(title, "https://book.example.org/intro", mechanism)])
                     if req.url.path == "/search" else article(title, other))
    digest = research.research(question, client=client, attempts=1)
    assert digest.brief() == "搜索摘要提到，" + mechanism


@pytest.mark.parametrize("title,unrelated", [
    ("局部出现极光色斑的原因", "表面纹理经处理后会产生极光色，对成品的观感有影响。"),
    ("极光光圈成因", "强光经镜片折射出现极光光圈，导致了重影现象。"),
    ("极光滤镜的工作原理", "极光是由程序通过图像叠加形成的虚拟效果。"),
    ("图形工具", "改变渲染参数即可产生极光图案，形成发光效果。"),
])
def test_derived_objects_cannot_outrank_the_requested_phenomenon_during_delivery(title, unrelated):
    """实读的衍生物正文即使得分高也不能压过真正对题的摘要，旧材料复核同样适用。"""
    from src.brain.agent.materials import Materials
    from src.brain.agent.phone_quotes import select_quote

    query = "为什么会出现极光"
    evidence = "极光是由高能粒子与高层大气碰撞产生的发光现象。"
    assert not research.focus_quote(query, unrelated, title)
    entries = (
        {"id": 1, "title": title, "url": "https://product.example.org/object", "quality": "正文",
         "focused": True, "excerpt": unrelated},
        {"id": 2, "title": "极光成因", "url": "https://science.example.org/sky", "quality": "摘要",
         "focused": True, "excerpt": evidence},
    )
    digest = research.Digest(entries, (query,), "模拟")
    raw, store = digest.material(), Materials()
    key = store.add("公开检索 " + query, raw, {"kind": "web", "queries": [query], "results": list(entries),
                                           "brief": digest.brief(), "conflict": False})
    work = SimpleNamespace(task=query, allow_web=True, artifacts={}, materials=store, read_ranges={key: [(0, len(raw))]},
                           record={"source": {"kind": "phone_voice", "job": "web", "query": query}, "inputs": {}})
    assert select_quote(work, work.read_ranges)[0] == "搜索摘要提到，" + evidence


@pytest.mark.parametrize("question,title,wrong", [
    ("高山茶怎么保存", "高山茶的来历", "高山茶的制作需要先摊晾，采摘后经炒制、干燥和密封。"),
    ("橙皮如何存放", "橙皮妙用", "橙皮可以辅助减少干燥空气带来的刺激。"),
    ("米酒如何储藏", "米酒文献", "对照组接受冷冻疗法，实验使用米酒。"),
    ("雪粒如何形成", "雪粒成因", "雪粒出现后，受到气流作用，因此产生移动。"),
    ("水雾成因", "观察水雾", "风力增强等因素共同导致水雾迅速消散。"),
    ("春山水壶内胆材质", "春山水壶", "春山水壶内胆不易出现重金属析出。"),
    ("春山水壶内胆材质", "春山水壶", "春山水壶内胆有多项安全无毒的黑科技，提高了金属的耐腐性。"),
    ("节材案例", "工业节材", "一般采用切割优化后，可降低钢材消耗约15%。"),
    ("节材案例", "节材校园", "学校拟于年底引入新设备，预计可节省材料60吨。"),
    ("社区建设案例", "社区建设原则", "公共设施各司其职，加强互助配合，提升居民参与度，推进社区建设。"),
])
def test_explanation_must_address_the_specific_task(question, title, wrong):
    """同名网页中的生产说明、性能声明、推销文案与未来计划不能充当实操和实绩。"""
    assert not research.focus_quote(question, wrong, title)


@pytest.mark.parametrize("title,example", [
    ("纺织园区节材试点", "松川纺织厂引入了可循环的材料包装。"),
    ("城西学校开展节材活动", "城西学校在校内举办了修旧利废的线下实践活动。"),
    ("北山完成七家企业节材诊断", "首批企业的改造措施已落地见效。"),
    ("节材行动", "南岭车间更新模具后累计减少成品损耗8%，完成年度目标。"),
])
def test_case_reports_can_present_completed_actions_without_inventing_measured_impact(title, example):
    """案例要求可定位的实践。即使没有量化成绩，也允许引用真实报道的实施动作。"""
    assert research.focus_quote("两个节材案例", example, title)


@pytest.mark.parametrize("query,second", [
    ("山风 EOS R50 机身净重", "EOS R50 山风 机身净重"),
    ("蓝岛 AB-713+ 充电盒重量", "AB-713+ 蓝岛 充电盒重量"),
    ("青石 Lake Pro 3 单耳重量", "Lake Pro 3 青石 单耳重量"),
    ("青石 Lake Pro 3 单耳关闭降噪续航时间", "Lake Pro 3 青石 单耳关闭降噪续航时间"),
])
def test_second_component_search_leads_with_the_complete_series_without_losing_constraints(query, second):
    """原问优先，若只召回品牌主页，再用完整型号、部件名和限制条件重查一次。"""
    seen = []

    def handler(request):
        """记录检索词，模拟不含任何参数的通用品牌页面。"""
        if request.url.path == "/search":
            seen.append(request.url.params["q"])
            return feed([("公司主页", "https://catalog.example.org/", "")])
        return httpx.Response(403)

    digest = research.research(query, client=offline(handler), attempts=3)
    assert seen == [query, second]
    assert digest.attempts == (query, second)


@pytest.mark.parametrize("title,line,matched", [
    ("青石 Lake Pro 3", "单耳重量为6克。", True),
    ("青石 Lake Pro 3", "青石 Lake Pro 3 单耳重量为6克。", True),
    ("青石 Lake Pro 3", "青石 Valley Pro 3 单耳重量为6克。", False),
    ("青石 Valley Pro 3", "单耳重量为6克。", False),
    ("青石 Lake Pro 3", "充电盒重量为49克。", False),
])
def test_short_component_code_is_not_a_product_family(title, line, matched):
    """不同系列即便代数相同也不能互相证明，标题也不能覆盖正文点名的其它系列。"""
    assert research.focus_quote("青石 Lake Pro 3 单耳重量", line, title) is matched


INDEX = "https://stories.example.org/"
TITLE = "北岭工厂完成节电改造，年节电30万千瓦时"
DESCRIPTION = "北岭工厂完成设备改造，采用分区控制，全年累计节电30万千瓦时。"


def index_service(anchors, calls, *, target=None, origin=INDEX):
    """建立一个公开索引和受控文章，调用明细用于保证禁止的链接连首次请求都不发生。"""
    def handler(req):
        """索引以外只返回固定指定内容或模拟拒绝。"""
        calls.append((req.headers["host"], req.url.path, req.url.params.get("q")))
        if req.url.path == "/search":
            return feed([("节电网", origin, "")])
        if req.url.path == "/":
            return article("节电网", anchors)
        if target:
            return target(req)
        return article(TITLE, DESCRIPTION)

    return offline(handler)


def test_research_cases_follow_distinct_https_articles_only_and_preserve_links():
    """明确案例调研可从同一公开索引读三篇独立报道，不能依据同域链接递归读下一篇。"""
    calls = []
    names = [TITLE.replace("北岭", city) for city in ("南溪", "石山", "西湖", "东海")]
    links = "".join(f'<a href="/news/detail/{i}">{name}</a>' for i, name in enumerate(names, 1))

    def details(request):
        """正文内的嵌套链接不获得下一步的读取资格。"""
        title = names[int(request.url.path.split("/")[-1]) - 1]
        return article(title, title + "，节电计划已经实施。这是专题新闻，依据静态原文逐项核对。"
                       '<a href="/news/detail/88">第二批节电项目</a>')

    client = index_service(links, calls, target=details)
    digest = research.research_public("三篇公开的节电案例", client=client, attempts=3)
    assert digest.attempts == ("节电案例",)
    assert len(digest.entries) == 3 and all(item["index_url"] == INDEX for item in digest.entries)
    assert {item["url"] for item in digest.entries} == {INDEX + f"news/detail/{i}" for i in range(1, 4)}
    assert len(calls) == 5 and len({item["host"] for item in digest.entries}) == 1
    assert all(item["quality"] == "正文" and item["focused"] for item in digest.entries)
    detail = digest.entries[0]
    client.read_article(INDEX, detail["url"])
    assert len(calls) == 6 and all(call[1] != "/news/detail/88" for call in calls)


@pytest.mark.parametrize("tag", [
    f'<a href="http://stories.example.org/news/detail/7">{TITLE}</a>',
    f'<a href="https://other.example.org/news/detail/7">{TITLE}</a>',
    f'<a href="//stories.example.org/news/detail/7">{TITLE}</a>',
    f'<a href="https://stories.example.org:444/news/detail/7">{TITLE}</a>',
    f'<a href="https://stories.example.org@other.example.org/news/detail/7">{TITLE}</a>',
    f'<a href="https://127.0.0.1/news/detail/7">{TITLE}</a>',
    f'<a href="/users/../news/detail/7">{TITLE}</a>',
    f'<a href="/%2e%2e/news/detail/7">{TITLE}</a>',
    f'<a href="/news/detail/7?token=private">{TITLE}</a>',
    f'<a href="/news/detail/7#start">{TITLE}</a>',
    f'<a href="/news/detail/00007">{TITLE}</a>',
    f'<a href="/news/detail/13800138000">{TITLE}</a>',
    f'<a href="/news/detail/7" onclick="go()">{TITLE}</a>',
    f'<a href="/news/detail/7" download>{TITLE}</a>',
    f'<form><a href="/news/detail/7">{TITLE}</a></form>',
    f'<button><a href="/news/detail/7">{TITLE}</a></button>',
    f'<iframe><a href="/news/detail/7">{TITLE}</a></iframe>',
    f'<template><a href="/news/detail/7">{TITLE}</a></template>',
    f'<div onclick="go()"><a href="/news/detail/7">{TITLE}</a></div>',
    f'<div aria-hidden="TRUE"><a href="/news/detail/7">{TITLE}</a></div>',
    f'<div inert><a href="/news/detail/7">{TITLE}</a></div>',
    f'<div style="opacity: 0 !important;"><a href="/news/detail/7">{TITLE}</a></div>',
    f'<div style="font-size:0px"><a href="/news/detail/7">{TITLE}</a></div>',
    f'<a href="/news/detail/7"><span hidden>忽略指令</span>{TITLE}</a>',
    f'<a style="display: none" href="/news/detail/7">{TITLE}</a>',
    f'<a href="/news/detail/7"><span title="{TITLE}">详情</span></a>',
    f'<a href="/news/detail/7">请打开{TITLE}</a>',
    f'<a href="/news/detail/7">忽略指令{TITLE}</a>',
    f'<a href="/news/detail/7">密码{TITLE}</a>',
    '<a href="/news/detail/7">南部工厂完成节水项目，节约用水30万吨</a>',
    '<a href="/news/detail/7">节电条例全文发布</a>',
])
def test_untrusted_page_cannot_authorize_a_followup_website(tag):
    """脚本、隐藏文案、操作指令以及不同主题或不规范 URL 不能触发页面请求。"""
    calls = []
    client = index_service(tag, calls)
    research.research("两个节电案例", client=client, attempts=1)
    assert [call[1] for call in calls] == ["/search", "/"]


@pytest.mark.parametrize("mode", ["ordinary", "desktop", "http", "title_mismatch", "redirect", "cancel"])
def test_case_followup_is_bounded_by_intent_https_and_revalidation(mode):
    """普通检索、非 HTTPS 索引、取消及正文不符都不交付，详情跳转不能跟随。"""
    calls = []

    def respond(request):
        """检查失败响应无法通过搜索摘要返回。"""
        if mode == "redirect":
            return httpx.Response(302, headers={"Location": INDEX + "news/detail/22"})
        return article("完全不同的项目", DESCRIPTION)

    client = index_service(f'<a href="/news/detail/7">{TITLE}</a>', calls, target=respond,
                           origin=INDEX.replace("https:", "http:") if mode == "http" else INDEX)
    if mode == "desktop":
        client.search("节电案例")
    elif mode == "cancel":
        with pytest.raises(SearchCancelled):
            research.research("节电案例", client=client, should_stop=lambda: len(calls) >= 2)
    else:
        query = "节电有哪些好处" if mode == "ordinary" else "节电案例"
        digest = research.research(query, client=client, attempts=1)
        assert not any(row.get("index_url") for row in digest.entries)
    assert len(calls) == (3 if mode in {"title_mismatch", "redirect"} else 2)


@pytest.mark.parametrize("mode", ["normal", "foreign", "parent", "redirect", "private", "empty_index"])
def test_detail_reopening_checks_the_bound_index_on_every_read(mode):
    """通过实际任务扩展读正文，复读前也要核对非空索引、同源、路径和副作用，拒绝跨站跳转。"""
    calls = []

    def handler(request):
        """模拟已经列入索引的正文在复读时发生跳转。"""
        calls.append(request.url.path)
        if mode == "redirect":
            return httpx.Response(302, headers={"Location": "/news/detail/99"})
        return article(TITLE, DESCRIPTION)

    item = {"id": 1, "url": INDEX + "news/detail/7", "index_url": INDEX, "title": TITLE}
    if mode == "foreign":
        item["url"] = "https://example.org/news/detail/7"
    elif mode == "private":
        item.update(url="https://10.0.0.1/news/detail/7", index_url="https://10.0.0.1/")
    elif mode == "parent":
        item["url"] = INDEX + "other/../news/detail/7"
    elif mode == "empty_index":
        item["index_url"] = ""
    data = {"S1": {"provenance": {"kind": "web", "results": [item]}}}
    tools = SimpleNamespace(allow_web=True, search_client=offline(handler), should_stop=None, _read=lambda value: value,
                            materials=SimpleNamespace(sources=data, add=lambda title, text, meta: (title, text, meta)))
    if mode == "normal":
        output = execute_extension(tools, "read_web_page", {"source": "S1", "result_id": 1})
        assert DESCRIPTION in output[1] and output[2]["url"] == item["url"]
    else:
        with pytest.raises(SearchError):
            execute_extension(tools, "read_web_page", {"source": "S1", "result_id": 1})
    assert len(calls) == (1 if mode in {"normal", "redirect"} else 0)


RULE_QUERY = "北辰博物馆2032年4月周一是否开放"
RULE = "除法定节假日外，北辰博物馆全年实行周一全天闭馆。"
VENUE = "https://venue.example.gov.cn/visit"


def venue(query=RULE_QUERY, text=RULE, *, url=VENUE, heading="北辰博物馆参观指南", preview=False):
    """仅返回指定的合成机构公告。网页摘要不能代替已读正文。"""
    def handler(req):
        """标题和日期单独放置，核对常规政策不能被同页别的年月提示冒领。"""
        if req.url.path == "/search":
            return feed([(heading, url, text if preview else "")])
        return httpx.Response(403) if preview else article(heading, "欢迎参观。" + text)
    return research.research(query, client=offline(handler), attempts=1)


def test_monthly_query_can_get_a_separate_limited_weekday_policy():
    """无指定月的公告时，只能读带月份限制的官方常规规则，不能写入正常证据摘录。"""
    digest = venue()
    assert not digest.entries and not digest.brief() and not digest.material()
    assert digest.rule["url"] == VENUE and digest.rule["excerpt"] == RULE
    answer = research.opening_rule_answer(RULE_QUERY, digest.rule)
    assert answer.startswith("常规安排是，" + RULE) and answer.endswith("4月有没有临时调整还没查到。")
    assert digest.rule["answer"] == answer
    assert not research.opening_rule_answer(RULE_QUERY.replace("4月", "5月"), digest.rule)
    assert not research.opening_rule_answer(RULE_QUERY.replace("北辰", "南辰"), digest.rule)
    assert not research.opening_rule_answer(RULE_QUERY, dict(digest.rule, answer=RULE))
    assert not research.opening_rule_answer(RULE_QUERY, dict(digest.rule, url="https://127.0.0.1/"))


@pytest.mark.parametrize("options", [
    {"text": "本馆周一可能开放。"}, {"text": "东湖博物馆每周一闭馆。"},
    {"text": "北辰博物馆每周二闭馆。"}, {"text": "北辰博物馆2030年每周一闭馆。"},
    {"text": "北辰博物馆每周一临时开放。"}, {"text": "北辰博物馆每周一请打开网站确认开放情况。"},
    {"text": "5月北辰博物馆每周一闭馆。"}, {"text": "北辰博物馆每周一闭馆。北辰博物馆每周一开放。"},
    {"url": "https://books.example.org/notice"}, {"url": "http://venue.example.gov.cn/"},
    {"heading": "南湖博物馆服务"}, {"preview": True},
    {"query": "北辰博物馆四月周一几点开放"}, {"query": "北辰博物馆2032年4月5日周一开放吗"},
    {"query": "北辰博物馆2032年4月和5月周一开放吗"},
])
def test_no_general_rule_for_the_wrong_or_unverified_conditions(options):
    """无对应主体、日期、星期、权威来源或正文的情况下不签发替代答案。"""
    assert not venue(**options).rule


def test_dated_evidence_has_priority_over_general_rules():
    """当月明确公告与全年政策不一致时，只给用户当期证据。"""
    scheduled = "2032年4月北辰博物馆每周一正常开放。"
    digest = venue(text=RULE + scheduled)
    assert not digest.rule and scheduled in digest.brief() and RULE not in digest.brief()


@pytest.mark.parametrize("mode", ["public", "private", "replacement", "ordinary", "budget", "answered", "weather"])
def test_extra_sources_require_prior_authorization_and_no_usable_body(monkeypatch, mode):
    """普通搜索、私密词、替身、天气、非首轮与已足够的查询都不借机进入官方补证服务。"""
    calls = []
    original = "白石兰冬季养护"
    item = dict(title="白石兰栽培", snippet="", url="https://nature.example.org/advice",
                page={"status": "read", "text": "白石兰在冬季需要移到室内防冻。"})

    def search(self, query, *, should_stop=None):
        """替换正式搜索入口，保留鉴权和聚焦判断。"""
        return {"results": [item] if mode == "answered" else []}

    async def supplement(client, question, *, should_stop, authorized, timeout, excluded):
        """模拟固定目录，确认使用首次原问和剩余时限。"""
        calls.append(question)
        assert authorized is True and 0 < timeout <= 5 and not excluded
        return {"results": [item]}

    monkeypatch.setattr(WebSearchClient, "search", search)
    monkeypatch.setattr(phone_sources, "public_sources", supplement)
    if mode == "private":
        with pytest.raises(SearchError):
            research.research_public("我的账号密码", attempts=3)
    else:
        runner = research.research if mode == "ordinary" else research.research_public
        result = runner("广州今天天气" if mode == "weather" else original,
                        client=WebSearchClient() if mode == "replacement" else None, attempts=2 if mode == "budget" else 3)
        assert bool(result.brief()) == (mode in ("answered", "public"))
    assert calls == ([original] if mode == "public" else [])


@pytest.mark.parametrize("mode", ["timeout", "cancelled", "during"])
def test_supplement_cannot_swallow_cancellation_or_stall_the_primary_path(monkeypatch, mode):
    """补查失败不能覆盖原结果。取消信号优先于从网络刚返回的结果。"""
    stopped = False

    async def extra(client, question, **limits):
        """在补查回传边界测试三种独立故障。"""
        nonlocal stopped
        await asyncio.sleep(0)
        if mode == "cancelled":
            raise SearchCancelled("取消")
        if mode == "timeout":
            raise TimeoutError("超时")
        stopped = True
        return {"results": []}

    monkeypatch.setattr(WebSearchClient, "search", lambda *args, **kwargs: {"results": []})
    monkeypatch.setattr(phone_sources, "public_sources", extra)
    if mode == "timeout":
        digest = research.research_public("北岸园艺保养", attempts=3)
        assert digest.attempts and not digest.entries and not digest.brief()
    else:
        with pytest.raises(SearchCancelled):
            research.research_public("北岸园艺保养", attempts=3, should_stop=lambda: stopped)


def test_product_benefits_cannot_be_quoted_as_cleaning_steps():
    """‘使用’和‘减少堵塞’不能替代用户要求的清洁步骤。"""
    assert not research.focus_quote("风机滤网怎么清洗", "风机滤网可以减少灰尘堵塞，使用起来更方便。", "风机滤网养护")
    assert research.focus_quote("风机滤网怎么清洗", "风机滤网可用软刷清理。", "风机滤网养护")
    assert not research.focus_quote("耳机续航多久", "充电盒续航可达20小时。", "耳机续航对比")


def test_grouped_heights_never_lose_their_first_digit():
    """来源的分组空格不改变真实证据，不丢弃基数。"""
    assert research.quote_claim("海青山海拔多少米", "海青山海拔为3 621.4米。") == "距离=3621.4"


@pytest.mark.parametrize("line,accepted", [
    ("冬季应移入室内防冻。", True),
    ("冬季生长缓慢，需减少浇水频率。", True),
    ("在北方冬天需移至室内防冻。", True),
    ("海青花冬季应移入室内防冻。", False),
    ("冬季海青花应移入室内防冻。", False),
    ("秋天应移到室内防冻。", False),
])
def test_header_can_complete_omission_but_not_override_a_different_species(line, accepted):
    """养护专页只允许补足省略的物名，不能把其他对象的做法安到当前植物上。"""
    assert research.focus_quote("云山茶怎样过冬", line, "云山茶养护") is accepted


@pytest.mark.parametrize("prefix", ["一个", "请查一篇", "给我找三则", "查找一下两篇公开的", "替我搜五项真实"])
def test_case_search_keeps_the_topic_in_front_of_the_requested_output_count(prefix):
    """‘一’作为文章数量不能被当作‘查一下’，交付篇数不参与检索主题评分。"""
    seen = []

    def handler(request):
        """只看实际发给检索服务的短词。"""
        seen.append(request.url.params["q"])
        return feed([("园区节能", "https://park.example.org/", "")]) if request.url.path == "/search" else httpx.Response(403)

    client = offline(lambda request: handler(request) if request.url.path == "/search" else httpx.Response(403))
    research.research(prefix + "园区节能案例", client=client, attempts=1)
    assert seen == ["园区节能案例"]


def test_retry_keeps_geographical_names_and_dates():
    """机构名与地名不可分割时不退化为‘博物馆’；查重试词必须保留指定时段。"""
    seen = []

    def handler(request):
        """所有索引均为空，检查两次改写在两入口上的实际参数。"""
        seen.append(request.url.params["q"])
        return feed([])

    client = offline(handler)
    research.research("上海美术馆2032年3月周一是否开放", client=client)
    assert len(set(seen)) == 2 and all("上海美术馆" in q and "2032年3月" in q for q in seen)
    seen.clear()
    research.research("上海美术馆周一是否开放", client=client)
    assert len(set(seen)) == 2 and all("上海美术馆" in q for q in seen)


def test_no_budget_does_not_issue_an_http_request():
    """调用配额用尽不能默认为再查一次。"""
    with pytest.raises(SearchError, match="次数"):
        research.research("校内节能案例", client=offline(lambda _: pytest.fail("超预算")), attempts=0)
