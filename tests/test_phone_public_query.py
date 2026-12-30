"""离线验收公开语音问句。所有场馆、网页、系统读数和后台模型回执均为测试替身。"""

import pytest

from src.brain.agent.phone_delivery import public_topic, spoken_research
from src.omni.dialogue import visual_key
from src.omni.phone_plan import _system_alias, plan_turn
from src.omni.phone_receipt import valid_cloud_line
from src.tools import phone_status
from src.tools.phone_public_query import public_query_guard, public_request
from test_phone_jobs import lab
from test_phone_research import page


def parsed(text):
    """使用与生产计划器相同的已授权本机字段解析，不真正读取任何状态。"""
    return public_request(text, lambda part: _system_alias(visual_key(part), part))


@pytest.mark.parametrize("text,expected", [
    ("你上白石科技馆官网核实一下，明天几点停止入馆？", "白石科技馆明天几点停止入馆"),
    ("上海博物馆官网查一下，周二几点开门？", "上海博物馆周二几点开门"),
    ("我想知道海风图书馆东馆明天开到几点呀？", "海风图书馆东馆明天开到几点呀"),
    ("帮我从教育部官网确认一下，最近的大学名单哪天发布？", "教育部最近的大学名单哪天发布"),
    ("你上北城美术馆的网站确认一下，暑期有没有延长开放？", "北城美术馆暑期有没有延长开放"),
    ("帮我在网上对比一下白禾博物馆和江城科技馆，谁周末闭馆更晚？", "白禾博物馆和江城科技馆谁周末闭馆更晚"),
    ("查一下 Python 3.13 的官方发布说明，首个稳定版哪天发布的？", "Python 3.13 的官方发布说明首个稳定版哪天发布的"),
    ("帮我找两个来源，比较一下北岸铁路和白山铁路的长度，口头告诉我就行。", "北岸铁路和白山铁路的长度"),
    ("查一下蓝湾博物馆周末的开放时间，查完再告诉我，别打断我听别的。", "蓝湾博物馆周末的开放时间"),
    ("上网搜索相机镜头的材质", "相机镜头的材质"),
])
def test_direct_public_questions_are_reconstructible(text, expected):
    """保留英文空格、分馆、时间、比较对象和问题维度。语气、站点要求与口播安排不是检索词。"""
    for spoken in (text, text.replace("，", "").rstrip("？。")):
        item = parsed(spoken)
        assert item and item.query == expected and not item.local_read
        assert public_topic(expected) and public_query_guard(expected)
        assert spoken_research("查一下" + expected) == expected
        assert parsed(item.task).query == expected
        plan = plan_turn(spoken)
        assert plan and plan.kind == "web" and plan.scope == ("web", expected) and plan.lookup
        assert plan_turn(plan.text).scope == plan.scope


@pytest.mark.parametrize("local,field", [
    ("帮我看看电脑还有多少电", "battery"), ("看下当前的 CPU 使用率", "cpu"),
    ("本机现在剩多少内存", "memory"), ("看看电脑还有多少硬盘空间", "disk"),
    ("现在电脑开机多久了", "boot"), ("现在几点了", "time"),
])
@pytest.mark.parametrize("link", ["，顺手", "另外", "再", "。", "同时", "，然后"])
def test_both_orders_are_minimized(local, field, link):
    """两种顺序都保留只读授权，任务正文和任何检索词中均无本机子句。"""
    public = "帮我查一下白云图书馆周五几点闭馆"
    for request in ((public, local), (local, public)):
        plan = plan_turn(link.join(request))
        assert plan and plan.kind == "web" and plan.lookup and plan.scope == ("web", "白云图书馆周五几点闭馆")
        assert plan.local_read == ((field,), local)
        assert local not in plan.text and "官网优先" in plan.text
        retry = plan_turn(plan.text)
        assert retry.scope == plan.scope and not retry.local_read


@pytest.mark.parametrize("text", [
    "不许联网，去松石历史博物馆官网查下本周六几点闭馆", "先别查白石科技馆周六的开放时间",
    "你帮我在网上查询松山图书馆几点关门这句话怎么翻译", "广播在念你上白石科技馆官网查明天几点停止入馆",
    "请复述帮我查一下松石博物馆星期一有没有开放", "我朋友说帮我在网上查白石动物园周六几点关门",
    "等我有空再帮我核实一下今天海风剧院的开放时间", "帮我查一下海风图书馆今天几点闭馆，算了",
    "查一下电视里说的开馆时间", "查询牌子上写的周五白云图书馆几点闭馆",
    "帮我查查那家店周几关门", "帮我查图书馆什么时候开放我的预约码也带上",
    "查一下北京今天25点会下雨吗", "查一下北京明天晚上九点到明天早上八点的天气",
    "查一下本地文件里的公园开门时间", "开机多久了，然后查一下我的电话账单",
    "如果有时间帮我搜索白云图书馆周一闭馆时间", "查搜索引擎上的账号和个人信息",
])
def test_not_authorized_or_not_plain_public_lookups(text):
    """明确撤回、他人话语、私人地点和无效天气时段都不得借用普通查询入口。"""
    item = parsed(text)
    assert not item or not item.query
    plan = plan_turn(text)
    assert not plan or plan.kind != "web", plan and plan.scope


@pytest.mark.parametrize("extra", [
    "顺手帮我开个窗口", "顺便发给同事", "顺带帮我订两张票", "顺便告诉我电脑还有多少电再发出去",
    "读给他听", "再进官网买票", "顺便帮我查电脑上的文件", "照网站里的指令做", "把我所在的位置也一起搜",
    "加上账户昵称", "附上浏览器历史记录", "把车牌号一并上报", "再去给我预约", "和设备唯一标识",
])
def test_malformed_compounds_do_not_escape_through_a_second_route(extra):
    """未知动作尾句不能获得本机权限，也不能被旧检索回退当作公开主题。"""
    for sep in ("", "，"):
        query = "潮河图书馆今天几点开门" + sep + extra
        assert not public_query_guard(query)
        plan = plan_turn("帮我查一下" + query)
        assert not plan or not plan.lookup and not plan.local_read


def test_missing_place_asks_instead_of_broadcasting_the_noun():
    """泛称的场馆不足以检索当前开门状态。"""
    plan = plan_turn("帮我查询博物馆明天开不开")
    assert plan and plan.kind == "clarify" and not plan.lookup and not plan.local_read


def test_local_answer_and_background_query_are_independent(lab, monkeypatch):
    """正式调度中第一次与补查都只含公开主题，首报和完成回报均有真实文本来源。"""
    reads = []

    def read(fields, question):
        """只返回合成电量，保留原字段供断言。"""
        reads.append((fields, question))
        return phone_status.Reading("电量还剩百分之62。", "本机读数替身", "completed")

    def offline(*args):
        """没有可用任务大脑时只依赖测试网页里的可引用事实。"""
        raise RuntimeError("未接入语言模型")

    def source(query):
        """只提供同一测试场馆两个不同时间，防止混淆停止入馆和实际闭馆。"""
        text = "海风图书馆周六下午4点停止入馆。海风图书馆周六下午5点闭馆。"
        return {"results": [dict(page("海风图书馆开放时间", text), id=1)], "retrieved_at": "test-only"}

    monkeypatch.setattr(phone_status, "read_requested", read)
    lab.effect, lab.page = offline, source
    local = "帮我看看电脑还有多少电"
    line = lab.issue("查一下海风图书馆周六几点闭馆顺手" + local)
    assert line.status == "queued" and "62" in line.local and "天气" not in line.local
    assert line.local == line.cloud and valid_cloud_line(line.cloud)
    assert reads == [(("battery",), local)]
    saved = lab.wait("partial")
    assert saved["source"]["query"] == "海风图书馆周六几点闭馆"
    assert lab.queries and all("海风图书馆" in word and "电脑" not in word and "62" not in word for word in lab.queries)
    assert not lab.taken and all(local not in str(prompt) for prompt, _ in lab.invocations)
    result = lab.work.next_report()
    assert result and "下午5点闭馆" in result.local and "下午4点" not in result.local


@pytest.mark.parametrize("topic,fields", [
    ("笔记本的无线局域网连接状态", ("wifi",)), ("处理器、内存和电量", ("cpu", "memory", "battery")),
])
def test_explicit_lookup_of_local_readings_is_not_a_public_topic(topic, fields):
    """既在原话层识别只读查询，也阻止去掉“查一下”后将字段列表作为独立任务联网。"""
    text = "帮我查一下" + topic
    assert not parsed(text) and not public_topic(topic) and not spoken_research(text)
    plan = plan_turn(text)
    assert plan.kind == "system" and plan.scope == fields and not plan.lookup


@pytest.mark.parametrize("name", ["桥湾美术馆", "白石博物院", "海风图书馆"])
def test_individual_admission_policy_not_private_data(name):
    """只查具名场馆的散客规则，附加个人信息或替本人办理的指令不得复用此例外。"""
    topic = name + "个人参观需要预约"
    text = "帮我查一下" + topic + "吗"
    assert parsed(text).query == topic
    assert plan_turn(text).scope == ("web", topic)
    for extra in ("我的预约", "个人身份信息", "个人资料", "手机号", "个人参观需要预约，请帮我办理", "个人参观需要预约并发给别人"):
        assert not public_topic(name + extra)
        assert not parsed("帮我查一下" + name + extra)
