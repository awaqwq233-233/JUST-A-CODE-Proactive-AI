"""随身公开资料补查的权限、可见标题、来源绑定、内容与取消边界。"""

import asyncio
from html import escape
from urllib.parse import unquote_plus, urlsplit

import pytest

from src.tools import phone_sources as sources
from src.tools.web_search import SearchCancelled, SearchError, WebSearchClient


SCIENCE = "https://www.kepuchina.cn"
WATER = "https://swj.beijing.gov.cn/swdt/ztzl/2021sjsrzgsz/21dxal/"
VISIT = "https://www.dpm.org.cn/Visit.html"
PATH = "/article/articleinfo?business_type=100&classify=0&ar_id="
GARDEN = "绿萝 冬季养护 越冬温度"
CASE_PATH = "202510/t20251021_12345.html"


def document(title, body):
    """所有网页均本地生成，不读取浏览器、密钥、真实网页或测试录音。"""
    return f"<html><head><title>{title}</title></head><body>{body}</body></html>".encode()


def link(href, name, attrs=""):
    """生成单个模拟可点击题名。"""
    return f'<a href="{escape(href)}" {attrs}>{name}</a>'


def article(name, topic="绿萝"):
    """生成带有明确主语的正文，数字仅供离线测试比较。"""
    return document(name + "- · 科普中国网", f"<p>{topic}的室内养护方法随季节变化，冬季要注意光照和室温。</p>"
                                            f"<p>{topic}需要维持适宜的生长条件，过冬时应避免室温持续偏低。</p>")


@pytest.fixture
def site(monkeypatch):
    """在唯一正式 HTTP 入口拦截全部流量。每个未登记地址都会让测试失败。"""
    calls = []
    responses = {}

    async def get(client, url, seconds, limit=512 * 1024, *, fixed=False, should_stop=None):
        """核对时限、禁止跳转标志和响应上限，然后模拟返回页面。"""
        assert type(client) is WebSearchClient and fixed and (0 < seconds <= 2.6 or seconds == 8)
        assert limit == 512 * 1024 and url.startswith("https://")
        calls.append(url)
        response = responses[url]
        if callable(response):
            return await response(url)
        if isinstance(response, Exception):
            raise response
        return response if isinstance(response, tuple) else (url, response, "text/html; charset=utf-8")

    monkeypatch.setattr(WebSearchClient, "_get", get)
    return responses, calls


def search(query, *, client=None, authorized=True, **options):
    """仅显式传入批准标记时调用，所有 HTTP 已由 site 替换。"""
    return asyncio.run(sources.public_sources(client or WebSearchClient(), query, authorized=authorized, **options))


@pytest.mark.parametrize("query,words", [
    (GARDEN, GARDEN), ("月季在冬季怎么养", "月季 冬季养护"), ("月季怎么过冬", "月季 过冬"),
    ("秋冬怎样养护龟背竹？", "龟背竹 秋冬养护"), ("光合作用是什么", "光合作用"),
    ("彩虹为什么会形成", "彩虹 形成"), ("潮汐如何产生", "潮汐 产生"),
    ("锂离子电池的工作原理", "锂离子电池 工作原理"), ("玻璃杯保温原理", "玻璃杯 保温 原理"),
    ("蜂蜜怎么储藏", "蜂蜜 储藏"), ("为什么兔子会冬眠", "兔子 冬眠"),
])
def test_only_bounded_public_keywords_are_rebuilt(query, words):
    """不同学科均只派发核准词，不能派发原始整句话、称谓和说话人的身份。"""
    plan = sources._plan(query)
    assert unquote_plus(plan.entry) == SCIENCE + "/search/index?search=" + words
    assert plan.source == "science"


@pytest.mark.parametrize("query", [
    "", None, "我的资料里写着绿萝怎么养", "户主张三的绿萝", "绿萝 13800000000", "绿萝 微信", "代码绿萝",
    "请我爸来养绿萝", "绿萝和月季", "收件地址 绿萝", "绿萝的保养照片", "绿萝 localhost", "绿萝 http://例子.中国",
    "绿萝#脚本", "绿萝@条件", "绿萝\x00成因", "绿萝\u202e猫", "绿萝 收件人", "绿萝的口令是冬季", "手机序列号",
    "这是什么型号", "这个是什么牌子", "搜一张绿萝的图片", "把电脑里的绿萝养护发给我", "绿萝 上传", "台北故宫博物院开放",
    "沈阳故宫周一开放", "故宫博物院今天的天气", "故宫博物院附近的温度", "北京今天会不会下雨", "电池型号",
    "用我的账户预约故宫博物院", "故宫博物院查联系人", "节水案例来自我的文件", "节水案例对方电话",
    "节水案例之后发给同事", "密码由植物光合作用构成", "天气", "怎么删除浏览记录", "通过视频找彩虹", "节水\t案例",
])
def test_unapproved_content_cannot_take_any_network_step(site, query):
    """隐私字段、图像、天气、错地、未知词与工具尾句一律不进入备用来源。"""
    _, calls = site
    assert search(query) is None and not calls


def test_network_is_closed_by_default_and_for_custom_clients(site):
    """用户明确授权、不带自定义网络组件的生产客户端是必要条件。"""
    class Alternative(WebSearchClient):
        """旧接入提供的其他传输不可突然访问备用服务。"""

    _, calls = site
    client = WebSearchClient()
    assert asyncio.run(sources.public_sources(client, GARDEN)) is None
    for granted in (False, 1, "是", None):
        assert search(GARDEN, authorized=granted) is None
    for other in (Alternative(), object(), WebSearchClient(transport=object()), WebSearchClient(resolver=object())):
        assert search(GARDEN, client=other) is None
    client._pictures = object()
    assert search(GARDEN, client=client) is None
    adapted = WebSearchClient()
    adapted.search = lambda _: {}
    assert search(GARDEN, client=adapted) is None
    for limit in (-1, 0., float("nan"), float("inf"), True, "5"):
        assert search(GARDEN, timeout=limit) is None
    assert not calls


def test_science_results_require_visible_topic_and_a_matching_real_page(site):
    """先排词不达意或视频链接，再读最相关两篇。图文小标不能替代题名，错配详情必须拒绝。"""
    responses, calls = site
    index = sources._plan(GARDEN).entry
    names = ["绿萝品种", "绿萝的冬季养护", "绿萝越冬温度", "绿萝温度与光照"]
    cards = [link(PATH + str(i), "图文") + link(PATH + str(i), word.replace("绿萝", "<em>绿</em>萝"))
             for i, word in enumerate(names, 1)]
    responses[index] = document("搜索", link(PATH + "8", "其他植物冬季养护") + "".join(cards))
    responses[SCIENCE + PATH + "2"] = article(names[1])
    responses[SCIENCE + PATH + "3"] = article("绿萝叶片生长速度")
    result = search(GARDEN)
    assert calls[0] == index and len(calls) == 3 and set(calls[1:]) == {SCIENCE + PATH + "2", SCIENCE + PATH + "3"}
    row, = result["results"]
    assert row["index_url"] == index and row["snippet"] == "" and result["provider"] == "www.kepuchina.cn"
    assert row["url"] == SCIENCE + PATH + "2" == row["page"]["url"]
    assert sources.valid_article(index, row["url"]) and row["page"]["status"] == "read"
    assert row["page"]["retrieved_at"] and row["page"]["passages"] and names[1] in row["title"]


def test_authoritative_visitor_information_never_sends_user_query(site):
    """日期、门票和开馆均只读取固定导览，保留法定例外并避免二次读取。"""
    responses, calls = site
    responses[VISIT] = document("导览 - 故宫博物院", "<p>参观人员应提前了解场馆的主要开放时间和入馆要求。</p>"
                                                 "<p>除法定节假日外，周一闭馆。临时变动以当天发布的公告为准。</p>")
    for query in ("故宫博物院 本月 周一开放", "北京故宫门票价格", "故宫2028年1月周三几点开门", "紫禁城如何预约"):
        row, = search(query)["results"]
        assert row["url"] == row["index_url"] == VISIT and sources.valid_article(VISIT, VISIT)
        assert "除法定节假日外，周一闭馆" in row["page"]["text"]
    assert search("故宫几点开放", excluded={VISIT}) is None
    assert calls == [VISIT] * 4


@pytest.mark.parametrize("prefix", ["./", "", urlsplit(WATER).path, WATER])
def test_water_directory_selects_only_same_site_article(site, prefix):
    """采用主管机构长期栏目，按可见题名发现同域正文；不固定实例、年份或文章编号。"""
    responses, calls = site
    heading = "工业节约用水典型案例交流"
    responses[WATER] = document("典型案例_北京市水务局",
                                link(prefix + CASE_PATH, heading) + link("202401/t20240120_2.html", "反诈典型案例"))
    responses[WATER + CASE_PATH] = document(heading + "_典型案例_北京市水务局",
                                          "<p>节水案例交流。</p><p>某工厂用生产环节的回水灌溉绿地，缓解用水压力。</p>"
                                          "<p>工业园区把再生水引入循环冷却管道，实现水资源多次利用。</p>")
    for question in ("三个公开的节水案例", "工业节约用水典型案例", "五个园区节水实例"):
        entry, = search(question)["results"]
        assert entry["url"] == WATER + CASE_PATH and entry["index_url"] == WATER
        assert sources.valid_article(WATER, WATER + CASE_PATH)
    assert calls == [WATER, WATER + CASE_PATH] * 3


@pytest.mark.parametrize("href", [
    "https://www.kepuchina.cn.evil.test" + PATH + "7", "https://www.kepuchina.cn@evil.test" + PATH + "7",
    "https://127.0.0.1" + PATH + "7", "//localhost" + PATH + "7", "http://www.kepuchina.cn" + PATH + "7",
    "/redirect?url=" + PATH + "7", "/api/" + PATH + "7", "/login/", "../" + PATH + "7", "javascript:alert(1)",
    PATH + "7&token=x", PATH + "7&ar_id=8", PATH + "7#secret", PATH + "7%20", PATH + "00075",
    PATH.replace("classify=0", "classify=2") + "7", PATH.replace("type=100", "type=101") + "7",
    PATH + "７", PATH + "-7", PATH + "7/..", PATH + "7\n", PATH + "7" * 16,
])
def test_reply_never_reads_untrusted_or_non_article_links(site, href):
    """站内跳转、视频、相对逃逸、多余参数和任意地址不构成读取授权。"""
    responses, calls = site
    index = sources._plan(GARDEN).entry
    responses[index] = document("搜索", link(href, "绿萝越冬温度"))
    assert search(GARDEN) is None and calls == [index]
    assert not sources.valid_article(index, href)


@pytest.mark.parametrize("anchor", [
    '<script>{}</script>', '<form>{}</form>', '<aside hidden>{}</aside>', '<div aria-hidden="true">{}</div>',
    '<div style="display: none">{}</div>', '<template>{}</template>', '<nav>{}</nav>',
    link(PATH + "5", "绿萝越冬", "onclick=\"alert('x')\""), link(PATH + "5", "绿萝越冬", "download"),
    link(PATH + "5", "绿萝越冬", 'href="https://x.test"'), link(PATH + "5", "绿萝请下载软件"),
    link(PATH + "5", "绿萝<span hidden>不要</span>越冬"), link(PATH + "5", '<span title="绿萝">活性</span>'),
    link(PATH + "5", "绿萝越冬")[:-4],
])
def test_hidden_controls_do_not_supply_a_topic_or_link(site, anchor):
    """不跟随不可见条目、脚本、控制词、提示属性或歧义标题。"""
    responses, calls = site
    index = sources._plan(GARDEN).entry
    responses[index] = document("搜索", anchor.format(link(PATH + "5", "绿萝越冬")))
    assert search(GARDEN) is None and calls == [index]


@pytest.mark.parametrize("problem", [
    "redirect", "mime", "charset", "overflow", "empty", "challenge", "wrong", "missing", "timeout", "failed",
])
def test_one_bad_detail_does_not_become_a_claim_or_hide_another_source(site, problem):
    """下游只接收已读正文。一个站点返回无关页、错误或验证码时不丢另一篇合法文章。"""
    responses, calls = site
    query = "彩虹为什么会形成"
    index = sources._plan(query).entry
    first, second = SCIENCE + PATH + "1", SCIENCE + PATH + "2"
    heading = "彩虹的形成"
    responses[index] = document("搜索", link(PATH + "1", heading) + link(PATH + "2", "彩虹有几种颜色"))
    valid = article(heading, "彩虹")
    responses[first] = {
        "redirect": (second, valid, "text/html"), "mime": (first, valid, "application/json"),
        "charset": valid + b"\xff", "overflow": valid + b"x" * (512 * 1024), "empty": b"",
        "challenge": document(heading, "访问验证" + "彩虹" * 30), "wrong": article("冰川的形成", "冰川"),
        "missing": article(heading, "冰川"), "timeout": TimeoutError(), "failed": SearchError("不可用"),
    }[problem]
    responses[second] = article("彩虹有几种颜色", "彩虹")
    row, = search(query)["results"]
    assert row["url"] == second and row["id"] == 1 and row["snippet"] == ""
    assert set(calls) == {index, first, second}


def test_recheck_only_accepts_the_exact_same_authorized_site(site):
    """复读限定固定站点与原有文章格式，搜索词多余参数和伪机构地址都不能扩大权限。"""
    index = sources._plan(GARDEN).entry
    page = SCIENCE + PATH + "8"
    for origin, article_url in [
        (VISIT, page), (WATER, page), (index, VISIT), (index, WATER + CASE_PATH),
        (VISIT, VISIT + "?q=x"), (VISIT + "/", VISIT), (WATER, WATER + "../" + CASE_PATH),
        (WATER, WATER + CASE_PATH.replace("20251021", "20250901")), (WATER, WATER + CASE_PATH + "?id=2"),
        (WATER, WATER + "./" + CASE_PATH), (WATER, WATER + CASE_PATH.replace("20251021", "20251039")),
        (WATER, "https://swj.beijing.gov.cn.evil.test/" + CASE_PATH), (WATER, "//swj.beijing.gov.cn/" + CASE_PATH),
        (index + "&email=example", page), (index + "&search=公开", page), (index + "%0a", page),
        (index.replace("search=", "q="), page), (SCIENCE + "/search/index?search=手机号", page),
        (index.replace("www.", "m."), page), (index, PATH + "8"), (None, page), (index, []), ("", ""),
    ]:
        assert not sources.valid_article(origin, article_url)
    responses, calls = site
    responses[page] = article("绿萝的温度")
    client = WebSearchClient()
    with pytest.raises(SearchError):
        client.read_article(index, page + "&hint=other")
    assert not calls
    assert client.read_article(index, page)["url"] == page and calls == [page]


def test_excluded_sources_are_not_repeated_or_counted_as_new_results(site):
    """已有正文让出位置；只有未归档的入口和新文章会被访问。"""
    responses, calls = site
    index = sources._plan(GARDEN).entry
    responses[index] = document("搜索", "".join(link(PATH + str(i), f"绿萝越冬第{i}篇") for i in range(1, 4)))
    responses[SCIENCE + PATH + "3"] = article("绿萝越冬第3篇")
    assert search(GARDEN, excluded={index}) is None and not calls
    row, = search(GARDEN, excluded={SCIENCE + PATH + "1", SCIENCE + PATH + "2"})["results"]
    assert row["url"] == SCIENCE + PATH + "3" and calls == [index, row["url"]]


@pytest.mark.parametrize("stage", ["start", "index", "pending", "done"])
def test_cancellation_propagates_and_leaves_no_pending_requests(site, stage):
    """同意失效时，入口、目录与详情回调都要撤销。正在 DNS 或流式读取的任务也要及时回收。"""
    responses, calls = site
    index = sources._plan(GARDEN).entry
    detail = SCIENCE + PATH + "9"
    revoked = [stage == "start"]
    released = []

    async def stop_after_index(url):
        """收到目录后立即撤权，下一跳不允许启动。"""
        revoked[0] = stage == "index"
        return url, document("搜索", link(PATH + "9", "绿萝养护")), "text/html"

    async def get_article(url):
        """分别模拟请求挂起期间撤权，以及结果已拿到未返回调用方时撤权。"""
        try:
            revoked[0] = True
            if stage == "pending":
                await asyncio.Event().wait()
            return url, article("绿萝养护"), "text/html"
        finally:
            released.append(url)

    responses[index], responses[detail] = stop_after_index, get_article

    async def run():
        """不得留下悬挂的搜索协程，也不能返回部分未获认可的资料。"""
        with pytest.raises(SearchCancelled):
            work = sources.public_sources(WebSearchClient(), GARDEN, authorized=True, should_stop=lambda: revoked[0])
            await asyncio.wait_for(work, timeout=.8)
        assert not [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]

    asyncio.run(run())
    assert calls == ([] if stage == "start" else [index] if stage == "index" else [index, detail])
    assert released == ([detail] if stage in ("pending", "done") else [])


def test_one_slow_page_cannot_discard_completed_evidence(site):
    """共用截止时间，阻塞的第二篇及时退出，已取得的第一篇仍有原始网址。"""
    responses, calls = site
    index = sources._plan(GARDEN).entry
    good, slow = SCIENCE + PATH + "1", SCIENCE + PATH + "2"
    responses[index] = document("搜索", link(PATH + "1", "绿萝养护") + link(PATH + "2", "绿萝越冬"))
    responses[good] = article("绿萝养护")
    cancelled = []

    async def stall(url):
        """仅由总预算控制退出。"""
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.append(url)

    responses[slow] = stall
    async def run():
        """外层任务也以同一时限兜底，内部必须在此之前交回已校验的第一篇。"""
        work = sources.public_sources(WebSearchClient(), GARDEN, authorized=True, timeout=.3)
        return await asyncio.wait_for(work, timeout=.3)

    row, = asyncio.run(run())["results"]
    assert row["url"] == good and cancelled == [slow] and len(calls) == 3


@pytest.mark.parametrize("query,public", [
    ("三角梅冬季养护", "三角梅 冬季养护"), ("发财树冬季浇水频率", "发财树 冬季 浇水 频率"),
    ("薄荷叶子发黄原因", "薄荷 叶子 发黄 原因"), ("植物的光合作用", "植物 光合作用"),
    ("不锈钢保温杯茶垢怎么清洗", "保温杯 不锈钢 茶垢 清洗"), ("厨房油污怎么去除", "油污 厨房 去除"),
    ("小苏打去除水垢", "小苏打 去除 水垢"), ("为什么柠檬酸能除垢", "柠檬酸 除垢"),
    ("两个社区垃圾分类案例", "垃圾分类 案例"), ("城市节能改造典型案例", "节能改造 案例"),
    ("五个生物多样性保护实例", "生物多样性保护 案例"), ("三个公开的海绵城市案例", "海绵城市 案例"),
])
def test_uniform_keyword_and_material_boundaries_for_household_science(query, public):
    """园艺、科学、清洁与环保关键词都能经过同一套复读校验；原始数量和说话语气不发送。"""
    plan = sources._plan(query)
    assert unquote_plus(plan.entry) == SCIENCE + "/search/index?search=" + public
    assert sources.valid_article(plan.entry, SCIENCE + PATH + "92836")


@pytest.mark.parametrize("query", [
    "王先生的三角梅冬季养护", "薄荷的家庭住址", "我的不锈钢保温杯茶垢怎么清洗", "硅胶塑料保温杯",
    "不锈钢茶杯保温杯", "水果刀和洗洁精", "酒精混合消毒液", "我们的节能改造项目资料",
    "生物多样性保护案例帮我写入文件", "项目甲社区垃圾分类典型案例", "我家的雨水利用情况",
])
def test_private_context_and_distinct_materials_cannot_be_silently_merged(site, query):
    """不能任意删去姓名、私人限定或第二种材质，再以保留下来的词替用户发起查询。"""
    assert search(query) is None and not site[1]


def test_supplement_flow_uses_actual_read_page_without_sending_raw_transcripts(site, monkeypatch):
    """模拟一次首轮无结果再补查，经过真实候选排序、期次限定和正文复读，未授权调用不触发。"""
    from src.tools import phone_research
    responses, calls = site

    def no_results(self, query, should_stop=None):
        """模拟首轮搜索无信息。"""
        raise SearchError("本轮没有相关条目")

    monkeypatch.setattr(WebSearchClient, "search", no_results)
    question = "三角梅怎么过冬"
    index = sources._plan(question).entry
    detail = SCIENCE + PATH + "4839"
    responses[index] = document("搜索", link(PATH + "4839", "<em>三</em>角梅冬季养护"))
    responses[detail] = document("三角梅冬季养护- · 科普中国网",
                                 "<p>园艺科普栏目介绍不同品种的生长环境。</p>"
                                 "<p>三角梅冬季应适当减少浇水，避免盆土积水。</p>"
                                 "<p>具体养护应按当地实际条件调整。</p>")
    assert not phone_research.research(question, attempts=3).entries
    assert not phone_research.research_public(question, attempts=3, client=WebSearchClient()).entries
    assert not calls
    digest = phone_research.research_public(question, attempts=3)
    assert calls == [index, detail]
    assert "减少浇水" in digest.brief()
    entry, = digest.entries
    assert entry["quality"] == "正文" and entry["index_url"] == index
    reopened = WebSearchClient().read_article(entry["index_url"], entry["url"])
    assert reopened["url"] == detail and entry["excerpt"] in reopened["text"]


def test_general_venue_rule_never_becomes_a_specific_month_announcement(site, monkeypatch):
    """普通休馆规则只作为带条件的补充，不能把通用政策当作当月的完整日期。"""
    from src.tools import phone_research
    responses, calls = site
    monkeypatch.setattr(WebSearchClient, "search", lambda *args, **kwargs: {"results": []})
    rule = "除法定节假日外，故宫博物院每周一闭馆。"
    responses[VISIT] = document("导览 - 故宫博物院", "<p>开放时间与购票须知。</p><p>" + rule +
                                "</p><p>参观人员应遵守展馆要求，合理安排参观时间。</p>")
    result = phone_research.research_public("故宫博物院 2028年11月 周一开放", attempts=3)
    assert calls == [VISIT] and not result.brief() and not result.entries
    assert result.rule["url"] == VISIT and result.rule["excerpt"] == rule
    assert "11月" in result.rule["answer"] and "临时" in result.rule["answer"]


@pytest.mark.parametrize("query", [
    "故宫博物院周一休息吗", "故宫开放时间和购票政策", "故宫怎么坐地铁", "紫禁城的门票在哪买",
    "北京故宫的票价是多少", "故宫博物院什么时候关门", "故宫博物院淡季门票多少钱", "故宫门票怎么买",
])
def test_visit_forms_are_not_an_address_or_a_booking_command(query):
    """参观咨询仅选择官方导览。公交、价格或闭馆信息均不构造含原始语音的 URL。"""
    plan = sources._plan(query)
    assert plan and plan.source == "visit" and plan.entry == VISIT and not plan.modifiers


@pytest.mark.parametrize("query", [
    "大明宫门票", "请你给我买故宫门票", "北京故宫博物院替我预约", "故宫附近地铁到我家怎么走",
    "台北故宫周末休息吗", "故宫博物院账号验证码", "故宫今天的天气和购票政策",
])
def test_visit_keywords_do_not_grant_actions_nearby_routes_or_other_venues(site, query):
    """不同场馆、出发地点、指定购买和用户身份信息不能误判为阅读机构导览。"""
    assert search(query) is None and not site[1]


@pytest.mark.parametrize("kind", ["challenge", "unknown", "hidden", "redirect", "encoding", "false-title"])
def test_rogue_index_or_hidden_markup_cannot_send_a_second_request(site, kind):
    """同一站点上的登录页、误跳页、伪造编码和隐藏题名都不足以签发下一跳。"""
    responses, calls = site
    index = sources._plan(GARDEN).entry
    anchor = link(PATH + "2", "绿萝养护")
    page = document("搜索", anchor)
    responses[index] = {
        "challenge": document("安全验证", anchor),
        "unknown": document("账户登录", anchor),
        "hidden": document("搜索", f'<section aria-hidden="TRUE">{anchor}</section>'),
        "redirect": (index + "&method=link", page, "text/html"),
        "encoding": (index, page, "text/html; charset=ISO-8859-1"),
        "false-title": document("搜索", '<a href="{}"><span style="visibility:hidden">绿萝</span>养护</a>'.format(PATH + "2")),
    }[kind]
    assert search(GARDEN) is None and calls == [index]


def test_cold_season_title_beats_unrelated_summer_articles(site):
    """指定季节时优先有明确条件的标题，不能只因主题相同就让其他季节抢占详情额度。"""
    responses, calls = site
    index = sources._plan("金钱树过冬").entry
    headings = ["金钱树夏季栽培", "金钱树春季养护", "金钱树冬季防寒", "金钱树的越冬管理"]
    responses[index] = document("搜索", "".join(link(PATH + str(i), title) for i, title in enumerate(headings, 1)))
    for i, title in enumerate(headings, 1):
        responses[SCIENCE + PATH + str(i)] = article(title, "金钱树")
    result = search("金钱树过冬")
    assert len(calls) == 3 and all(item["title"] in {name + "- · 科普中国网" for name in headings[2:]}
                                   for item in result["results"])


@pytest.mark.parametrize("query,expected", [
    ("咖啡豆开封后怎么储存", "咖啡豆 开封后 储存"), ("绿茶如何存放", "绿茶 存放"),
    ("大米保存防潮方法", "大米 保存 防潮"), ("谷物贮藏条件", "谷物 贮藏 条件"),
    ("可可粉的保存方法", "可可粉 保存"), ("为什么会打雷", "打雷 成因"),
    ("极光是怎么形成的", "极光 形成"), ("闪电为什么会出现", "闪电 出现"),
    ("霜花形成的原理", "霜花 形成 原理"), ("海市蜃楼出现原因", "海市蜃楼 出现 原因"),
])
def test_storage_and_science_are_reconstructed_only_as_keywords(query, expected):
    """封闭主题支持常见物品保存、现象形成。口头疑问语气不带出。"""
    plan = sources._plan(query)
    assert plan and unquote_plus(plan.entry) == SCIENCE + "/search/index?search=" + expected
    assert sources.valid_article(plan.entry, SCIENCE + PATH + "5")


@pytest.mark.parametrize("query", [
    "台风会发生吗", "双彩虹今天会出现吗", "什么地方出现海市蜃楼", "北京大雾出现原因",
    "周二雷雨", "明天会不会下雨", "本月会出现霜花", "降雨过程天气预报", "预报雾霾",
    "我家附近什么时候打雷", "此刻会下雪吗", "台风预警", "雷电出现的时间", "当前的大雾",
    "今天打雷的原因", "下雨", "我收藏的咖啡豆如何保存", "茶叶能不能治病", "过期咖啡还能喝吗",
])
def test_science_never_grants_weather_location_or_private_input(site, query):
    """不利用科学词命中为天气、家庭地点、隐私或医疗问题开启备用站点。"""
    assert search(query) is None and not site[1]
