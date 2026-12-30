"""按字段、单位与关系组合口语预报。所有片段都必须有归属，只有完整匹配才能生成候选。"""

import re


CLOUD_SHARE = (r"(?:(?:天空|天上)?(?:云量|云彩|云层覆盖率|云层|云)(?:多不多|多吗|有多少)?"
               r",?(?:大概|大约|预计|约)?(?:占|有|覆盖|能占|会占|能有|会有)?(?:几成|多少成)(?:天空)?|"
               r"(?:天空|天上)(?:会有|有)?(?:几成|多少成)(?:云层|云彩|云))(?:呢|吗)?")


# 只在原句中的地点、日期、活动及询问意图已经全部验明后使用。没有通用的“跳过陌生词”。
_LEXICON = {
    "天气": "天气 天况", "气温": "气温 温度 空气温度 实际温度 实际气温", "体感": "体感 体感温度 体感气温",
    "最高": "最高 最高温度 最高温 最高气温 最热", "最低": "最低 最低温度 最低温 最低气温 最冷",
    "温差": "温差 昼夜差 昼夜温差 差", "冷": "凉快 冷 凉", "暖": "暖和 热 暖",
    "有雨": "下不下雨 下雨 赶上下雨 碰着雨 落雨 雨 降雨 有雨", "降水量": "降水 降水量 降雨量 雨量",
    "有雪": "下不下雪 有雪 降雪 下雪 雪", "雨夹雪": "雨夹雪", "雷阵雨": "雷阵雨", "有雾": "有雾 起雾 雾",
    "晴天": "晴天 晴 放晴 晴朗", "阴天": "阴天 阴", "云量": "天上云 云量 云",
    "概率": "概率 几率 可能性 有几成 几成 多少成", "风速": "风速", "风力": "风力 刮风 风 几级",
    "风向": "什么方向风 什么风 风向 刮哪边风 风从哪个方向吹过来 风往哪儿吹",
    "选项": "东风 西风 北风 南风 东南风 东北风 西南风 西北风",
    "湿度": "空气湿度 相对湿度 湿度 潮不潮", "紫外线": "太阳紫外线 紫外线指数 紫外线强度 紫外线", "能见度": "能见度",
    "米每秒": "米每秒 每秒几米 每秒多少米", "公里": "几公里 公里 千米", "毫米": "毫米 几毫米",
    "几度": "几度 多少摄氏度 多少度 有多少度",
    "一直": "一直 始终 全程 每个小时", "时段": "哪几个小时 哪几小时 哪些小时 哪些时段",
    "几点": "什么时候 几点", "时长": "时间 时段 占用", "排行": "哪个时候 哪个 哪一天 哪天",
    "高": "高 大", "低": "低 小", "变化": "变化 走势", "还是": "还是",
    "": "麻烦 具体 有 百分之几 多少 百分之多少 多大 多高 强不强 如何 怎样 怎么样 有多大 多强 有多少 "
        "什么 那一阵 那段 那几个小时 那时 是不是 会不会 会 能 要 是 吗 么 有没有 是有 有可能 可能 "
        "再 也 一块儿 都 分别 各 一些 还 另外 两项 两个时间段 和 跟 与 又 有没 还有 "
        "开始 下 吹 刮 得 下着 会有 估计 时候 能有 能到 到 从 里 更 比较 占 多 长 可能会 问那段",
}
_TERMS = {word: role for role, group in _LEXICON.items() for word in group.split()}
_WORD = re.compile("|".join(map(re.escape, sorted(_TERMS, key=len, reverse=True))))
_TYPES = {
    "气温": "气温多少度", "体感": "体感温度多少度", "湿度": "相对湿度多少", "紫外线": "紫外线指数多少",
    "最高": "最高温多少度", "最低": "最低温多少度", "温差": "温差多少度", "晴天": "是不是晴天",
    "阴天": "是不是阴天", "有雨": "有没有雨", "雨夹雪": "有没有雨夹雪", "有雾": "有没有雾",
    "雷阵雨": "有没有雷阵雨", "有雪": "有没有雪", "概率": "降水概率多少", "云量": "云量多少",
    "风速": "风速多少公里每小时", "风力": "风力几级", "风向": "风向如何", "能见度": "能见度多少",
    "排行 最高 高": "哪天最高温", "排行 最低 低": "哪天最低温", "排行 暖": "哪天更暖和", "排行 冷": "哪天更冷",
    "排行 气温 高": "哪个时段气温更高", "排行 气温 低": "哪个时段气温更低",
    "排行 概率 高": "哪个时段降水概率更高", "排行 概率 低": "哪个时段降水概率更低",
    "最高 最低": "最高温和最低温各多少度", "最高 最低 温差": "温差和高低温多少",
    "风速 米每秒": "风速多少米每秒", "天气 变化": "天气怎么变", "气温 变化": "逐时气温怎么变",
    "风向 风速": "风向和风速各如何", "风向 风力": "风向和风力几级", "几点 有雨": "几点下雨",
    "气温 体感": "气温和体感温度各多少度", "时长 还是 晴天 阴天": "晴和阴各几小时",
    "几点 最高": "几点气温最高", "几点 最低": "几点气温最低", "降水量 毫米": "降水量多少毫米",
}
_SKY = ("有雨", "有雪", "有雾", "晴天", "阴天", "雨夹雪", "雷阵雨")
for _sky in ("有雨", "有雪", "有雾", "晴天", "阴天"):
    _TYPES["时段 " + _sky] = "哪些小时" + _sky
    _TYPES["一直 " + _sky] = "每个小时都" + ("是" if _sky.endswith("天") else "") + _sky + "吗"
for _a in ("气温", "天气", "最高", "最低"):
    for _b in ("风速", "概率", "体感"):
        _head = _a + ("温" if _a in {"最高", "最低"} else "")
        _tail = {"概率": "降水概率", "体感": "体感温度"}.get(_b, _b)
        _TYPES.setdefault(_a + " " + _b, _head + "和" + _tail + "各如何")
_SIGNATURE = {frozenset(words.split()): value for words, value in _TYPES.items()}


def cloud_tenths(answer):
    """只换算本机云量模板内经过单位和范围验证的整数百分数，不改变其它数字和缺测提示。"""
    def render(match):
        """按一成等于百分之十保留一位小数，区间的两个端点分别换算。"""
        return "云量约" + "到".join(f"{int(v) / 10:g}成" for v in match.groups() if v is not None)

    return re.sub(r"云量约(\d{1,3})%(?:到(\d{1,3})%)?", render, answer)


def spoken_fields(text, dates, slots):
    """按原句提取所有指标。没有请求的风向选项不当主语，毫米、公里和米每秒不能跨量纲使用。"""
    text = re.sub(r"(?<=[雨雪雾上下])不$", "吗", text)
    if len(dates) == 2 or len(slots) == 2:
        text = re.sub(r"^(?:对比一下|比较一下|比一比|比)", "", text)
    elif re.fullmatch(CLOUD_SHARE, text):
        return "云量占几成"
    if re.fullmatch(r"(?:气温|温度)?(?:最低温度?|最低气温|最低)?(?:会|能)?(?:降|跌)?(?:到|至)?(?:零下|[0零]度以下)吗?", text):
        return "最低温低于0度吗"
    if re.fullmatch(r"(?:气温|温度)?(?:最高温度?|最高气温|最高)?(?:会|能)?(?:升)?(?:到|至)?零上吗?", text):
        return "最高温超过0度吗"
    seq = []
    while text:
        if not (hit := _WORD.match(text)):
            return ""
        if role := _TERMS[hit[0]]:
            seq.append(role)
        text = text[hit.end():]
    fields = set(seq)
    if "选项" in fields:
        return "风向如何" if fields == {"风向", "还是", "选项"} and seq.count("选项") == 2 else ""
    if "几度" in fields:
        # “风速几度”不是两项读数。度数须跟着明确的温度词，或独立成问。
        thermal = {"气温", "体感", "最低", "最高", "温差", "冷", "暖"}
        if any(i and seq[i - 1] not in thermal | {"几度"} for i, k in enumerate(seq) if k == "几度"):
            return ""
        if not fields.intersection(thermal - {"冷", "暖"}) or seq.count("几度") == 2:
            fields.add("气温")
        fields -= {"几度", "冷", "暖"}
    if "公里" in fields and "能见度" in fields:
        fields.remove("公里")
    if "概率" in fields:
        fields.discard("有雨")
    if "天气" in fields and fields.intersection(_SKY):
        fields.remove("天气")
    if fields.intersection({"最高", "最低", "温差"}):
        fields.discard("气温")
    if len(slots) == 2 and fields == {"温差"} and all(re.fullmatch(r"\d+点", s) for s in slots):
        return "哪个时段气温更高"
    topic = _SIGNATURE.get(frozenset(fields), "")
    if ("排行" in fields) != (len(dates) == 2 or len(slots) == 2):
        return ""
    if (len(dates) == 2 and (slots or not topic.startswith("哪天"))
            or len(slots) == 2 and not topic.startswith("哪个时段")
            or "变化" in fields and (not slots or "到" not in slots[0])
            or dates[0] == "现在" and fields.intersection({"最高", "最低", "温差", "概率", "降水量", "时长"})):
        return ""
    return topic
