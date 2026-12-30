"""公开球类竞赛的在场人数。限定运动、每队和同一时刻，名单、候补及观众数不适用。"""

import re
import unicodedata


_GAME = (r"室内排球|沙滩排球|排球|篮球|足球|手球|水球|冰球|曲棍球|垒球|棒球|"
         r"英式橄榄球|美式橄榄球|(?:三|3)人(?:制)?篮球|(?:五|5|七|7|十一|11)人制足球")
_TEAM = r"(?:每(?:一)?(?:支|个)?(?:球队|队伍|队|方)|一支球队|一队|一方)"
_PLAY = r"(?:同时|一起)?(?:上场|出场|在场上|在场)(?:比赛|打球)?"
_COUNT = r"(?:几|多少)(?:个人|人|名(?:球员|运动员|队员))"
_ASK = re.compile(
    rf"({_GAME})(?:正式)?(?:比赛|竞赛)?(?:时|中)?[,]?{_TEAM}"
    rf"(?:{_PLAY}(?:的?(?:球员|队员|运动员))?(?:有|是|为)?{_COUNT}|"
    rf"(?:同时)?(?:要|有|派|派出|需要)?{_COUNT}{_PLAY})[呢啊呀]?[?。]?"
)
_FIELD = r"([1-9]|[12]\d)(?:人|名(?:队员|球员|运动员))"
_QUALIFIER = re.compile(
    r"错误|不实|假设|有误|失效|作废|修正|争议|辟谣|误传|否认|不适用|不是|变更|曾经|过时|"
    r"过渡期|特殊情况|例外|除外|调整|临时|新规|青少年|少年组|儿童|校园|练习|测试题|示例|假如|如果|残奥|轮椅"
)


def team_subject(query):
    """仅接完整的公共赛制疑问，不给任意名字、额外操作或“个人资料”保留自由文本槽。"""
    if not isinstance(query, str) or len(query) > 44 or not query.isprintable():
        return ""
    text = unicodedata.normalize("NFKC", query).replace(" ", "")
    match = _ASK.fullmatch(text)
    return match[1] if match else ""


def team_queries(game):
    """第二轮先写运动本身以减少环境词歧义。赛制限定逐字保留，题外队名及人名无入口。"""
    if not re.fullmatch(_GAME, game):
        return ()
    if match := re.fullmatch(r"(.+?)(排球|足球|篮球|橄榄球)", game):
        alternate = f"{match[2]} {match[1]} 每队上场人数"
    else:
        alternate = game + "每队上场人数"
    return game + "比赛规则", alternate


def team_evidence(game, title, rows):
    """只认明示运动、每队和出场人数的独立原句，不能借标题把替补、双方合计或另一赛制当作答案。"""
    from .phone_research import _fold

    game = _fold(game)
    if not game or _QUALIFIER.search(title) or any(_QUALIFIER.search(text) for _, text in rows):
        return None
    # 标题与完整正文不得同时指向同类运动的另一种明确赛制。
    for label in re.findall(_GAME, title):
        if label != game and not (game.endswith(label) and title == label):
            return None
    lead = rf"(?:在)?{game}(?:正式)?(?:比赛|竞赛)?(?:中|时)?,?{_TEAM}"
    rule = re.compile(
        rf"{lead}(?:{_PLAY}(?:的?(?:球员|队员|运动员|人数))?(?:共|有|是|为|应为)?{_FIELD}|"
        rf"(?:同时|始终)?(?:有|应有|须有|必须有|派|派出)?{_FIELD}{_PLAY})"
    )
    matches = {}
    for raw, text in rows:
        if match := rule.fullmatch(text):
            size = match[1] or match[2]
            matches[size] = raw
        elif re.search(r"上场|在场|出场", text) and re.search(_FIELD, text):
            return None
    if len(matches) == 1:
        size, = matches
        return matches[size], "在场人数=" + size
    return None
