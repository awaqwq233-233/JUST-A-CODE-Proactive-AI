"""受限区县代表点。仅在导入时核对本地固定资料，不查询网络或用户位置。

GeoNames 行政区代表点，筛选、保留两位小数并与 yescallop/areacodes 对照。
https://www.geonames.org/ （CC BY 4.0 https://creativecommons.org/licenses/by/4.0/）
https://github.com/yescallop/areacodes （CC0）。快照、修改及重建方法见 docs/PHONE_REGIONS.md。
"""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path


TABLE = Path(__file__).with_suffix(".tsv")
SHA256 = "52c276b30d79de7a5fcf8e4cff6af8899d63dd9fcfc9f3889793fb8803289367"


@dataclass(frozen=True)
class Regions:
    """已核地点与仅可提示的名字分开。任意没有上级限定的区县名都不能拿来定位。"""

    points: dict
    labels: set
    parents: set

    def unresolved(self, name, cities, ambiguous):
        """只匹配完整公开地名。没有确认的上级或同省重名均需澄清，不能转交普通网页搜索。"""
        if name in cities or name in ambiguous:
            return ""
        if name in self.labels:
            return "请加上所属城市，报一下完整的区县名。"
        for i in range(2, len(name) - 1):
            parent = name[:i]
            if parent not in self.parents or name[i:] not in self.labels:
                continue
            if not name.endswith(("县", "市", "区", "旗")):
                return "请报完整区县名，带上县、市、区或旗。"
            if parent in cities and parent not in ambiguous and cities[parent].zone == "Asia/Shanghai":
                return f"这个区县还没有核准的预报点。可以改问{cities[parent].name}市区的天气。"
            return "还不能确定这个区县。请指定所属城市，也可以直接问市区天气。"
        if not self.points and name.endswith(("县", "区", "旗")):
            return "区县预报点暂不可用，可以改问市区天气。"
        return ""


def _prefixes(parents, columns):
    """只生成核准的限定词和同一行的完整省市组合。单个省名有歧义时可用地级市区分。"""
    short, province, town, city = parents
    allowed = [parents[int(i) - 1] for i in columns]
    if province != city:
        if "4" in columns:
            allowed.append(province + city)
        if "3" in columns and short != town:
            allowed.append(short + town)
    return allowed


def load_regions(city_type, existing, table=TABLE):
    """固定哈希后一次建表。文件缺失、损坏则停用扩展。已有城市的别名和坐标始终优先。"""
    empty = Regions({}, set(), set())
    try:
        with table.open("rb") as source:
            data = source.read(140_001).replace(b"\r\n", b"\n")
    except OSError:
        return empty
    if sha256(data).hexdigest() != SHA256:
        return empty
    points, labels, parents = {}, set(), set(existing)
    for line in data.decode("utf-8").splitlines():
        if line.startswith("#"):
            continue
        if line.startswith("?"):
            labels.add(line[1:])
            continue
        if line.startswith("@"):
            _, *group = line.split("\t")
            parents.update(name for name in group if name)
            parents.update(a + b for a in group[:2] for b in group[2:] if b)
            continue
        _, _, label, lat, lon, columns = line.split("\t")
        labels.add(label)
        aliases = [prefix + label for prefix in _prefixes(group, columns)]
        # 如“浙江义乌市”的市中心已在基础表中，不给同一地点再添另一套行政区坐标。
        if any(name in existing for name in aliases):
            continue
        if any(name in points for name in aliases):
            return empty
        # 普通地级市优先报“福州鼓楼区”。自治州的正式长名仍可用省简称缩短口播。
        canonical = group[2] + label if group[3].endswith("市") and "3" in columns else min(aliases, key=len)
        city = city_type(canonical, float(lat), float(lon))
        points.update(dict.fromkeys(aliases, city))
    # “建水”等缺后缀的简称只触发本地澄清，不作为获准的预报参数。
    labels.update({name[:-1] for name in labels if len(name) > 2 and name.endswith(("区", "县", "市", "旗"))})
    return Regions(points, labels, parents)
