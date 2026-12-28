"""合并以图搜图的独立出处、公开缩略图近邻与本机布局。任何一行搜索摘要都不能独自决定型号。"""

from collections import defaultdict
from dataclasses import dataclass
import math
import re

from .phone_catalog import model_family, named_model
from .phone_evidence import product_source
from .phone_handset import pro_family

_FINISH = r"(?:冰川蓝|冰蓝|浅蓝|天蓝|深蓝|藏蓝|酒红|樱桃红|[红黄橙绿青蓝紫灰白银金黑])色?"
_FINISH_PAIR = re.compile(rf"{_FINISH}\s*[和与、]\s*{_FINISH}\s*(?:对比|比较)")
_SPECULATION = re.compile(r"爆料|猜测|传闻|预测|疑似|试产|网传|或将|有望|rumou?r|leak", re.I)


@dataclass(frozen=True, repr=False)
class Sources:
    """只保留已规范的候选及站点，不向下一轮、提示词或统计传递标题。"""

    hint: str = ""
    rows: tuple = ()


def verify_sources(summary, rows, kind):
    """区分搜索引擎猜测和独立网页，同站重复、无来源卡片、同文转载不能充当多站。"""
    hint = named_model(summary, kind) if isinstance(summary, str) and len(summary) <= 96 else ""
    if not isinstance(rows, (list, tuple)) or len(rows) > 48:
        return Sources(hint)
    result, used = [], set()
    for row in rows:
        source = product_source(row)
        if not source:
            continue
        site, title = source
        # 只讨论一个规范产品的同机型颜色对照，不能用型号间的对比、爆料和机壳顶替实机。
        title = _FINISH_PAIR.sub("配色", title)
        key = re.sub(r"[\W_]+", "", title.casefold())
        if key in used or _SPECULATION.search(title):
            continue
        name = named_model(title, kind)
        if name:
            used.add(key)
            result.append((name, site))
    return Sources(hint, tuple(result))


def _similar(pairs):
    """清除无效分数，跨站弱证据沿用保守的第二近邻下限。"""
    return [(row, score) for row, score in pairs
            if type(score) in (float, int) and math.isfinite(score) and .75 <= score <= 1.001]


def _bar_choices(bar, leaders, best, editions):
    """尺寸和两个代际各有多站支持时只列相近两款。不能区分时保留有依据的系列范围。"""
    ranked = sorted(leaders, key=lambda name: (-best[name], name))
    if len(ranked) == 2 and best[ranked[1]] + .035 >= best[ranked[0]] and bar.edition:
        suffix = " Max" if bar.edition == "Pro Max" else ""
        models = [family + suffix for family in ranked]
        if all(len(editions[model]) >= 2 for model in models):
            return "或".join(models), "photo_options"
    return "iPhone Pro", "photo_series"


def _bar_match(bar, pairs, sources, fallback):
    """先看相机台、配色与跨站图片能否锁定代际，再用间距核对版本，不抄摘要里的 Max。"""
    sites, shades, direct = defaultdict(set), defaultdict(set), defaultdict(set)
    best, editions = {}, defaultdict(set)
    for row, score in pairs:
        family = pro_family(row.model)
        if not family:
            continue
        sites[family].add(row.site)
        editions[row.model].add(row.site)
        best[family] = max(best.get(family, 0), score)
        if bar.tone and row.tone == bar.tone:
            shades[family].add(row.site)
    for name, site in sources.rows:
        if family := pro_family(name):
            direct[family].add(site)
            editions[name].add(site)
    supported = {family for family in direct if len(direct[family]) >= 2}
    peak = max(best.values(), default=0)
    # 强近邻仍需 .84。对几乎同分且配色或反搜有两站佐证的竞争款保留比较，避免轻微旋转翻转结论。
    leaders = {name for name in sites if len(sites[name]) >= 2 and (
        best[name] >= .84 or (peak >= .84 and best[name] + .035 >= peak
                              and (len(shades[name]) >= 2 or name in supported)))}
    colored = {name for name in leaders if bar.tone not in ("银", "黑") and len(shades[name]) >= 2
               and best[name] + .035 >= peak}
    # 没有强近邻时也须有两个独立反搜图源。任何单个搜索引擎的首条猜测都不算出处。
    if len(supported) == 1:
        family, = supported
        if (leaders and family not in leaders) or (colored and family not in colored):
            return "", "ambiguous"
    else:
        # 银白、黑色有多代同色，不能靠它们单独消除冲突。明显不同的机身色也需跨域图片证据。
        if len(colored) == 1 and not supported:
            family, = colored
        elif len(leaders) == 1 and not supported:
            family, = leaders
            # 出处较少的竞争款反而最像时，图库的收录数量不足以证明另一个代际。
            if best[family] < peak:
                return _bar_choices(bar, leaders, best, editions)
        elif len(leaders) > 1 and not supported and min(best[name] for name in leaders) + .035 >= peak:
            return _bar_choices(bar, leaders, best, editions)
        else:
            return ("", "ambiguous") if leaders or supported else ("", fallback if fallback == "error" else "miss")
    edition = bar.edition
    model = family + (" Max" if edition == "Pro Max" else "")
    if edition and len(editions[model]) >= 2:
        return model, "photo"
    return family, "photo_series"


def reconcile(photo, value, status, pairs, sources):
    """只有跨域证据能提升结论。有原始图源冲突时保留共同系列或放弃具体断言。"""
    valid = _similar(pairs)
    if photo.bar:
        return _bar_match(photo.bar, valid, sources, status)
    if not sources.rows:
        return value, status
    if photo.kind == "手柄" and status in ("photo_series", "ambiguous"):
        # 不允许一条“Xbox 无线手柄”摘要覆盖标准版、精英版或第三方的版式竞争。
        return value, status
    direct, near = defaultdict(set), defaultdict(set)
    for name, site in sources.rows:
        direct[name].add(site)
    for item, score in valid:
        if score >= .84:
            near[item.model].add(item.site)
    reliable = {name for name in direct if len(direct[name]) >= 2 or
                (name == sources.hint and near[name] and len(direct[name] | near[name]) >= 2)}
    if not reliable:
        return value, status
    if value and status == "photo":
        reliable.add(value)
    if len(reliable) == 1:
        name, = reliable
        if value and value != name and value != model_family(name):
            return "", "ambiguous"
        if value and status == "photo_series" and name not in near:
            return value, status
        # 手柄精英版和标准版高度近似，只有局部布局或本机高分近邻支持才晋级。
        if photo.kind == "手柄" and not value and name not in near:
            family = model_family(name)
            return (family, "photo_series") if family else ("", "ambiguous")
        return name, "photo"
    families = {model_family(model) for model in reliable}
    if len(families) == 1 and "" not in families:
        return next(iter(families)), "photo_series"
    return "", "ambiguous"
