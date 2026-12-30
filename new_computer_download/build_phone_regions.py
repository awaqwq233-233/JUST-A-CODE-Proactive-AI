"""离线重建天气区县代表点。仅处理三个本机固定快照。下载地址、许可与更新步骤见 docs/PHONE_REGIONS.md。"""

import argparse
from collections import defaultdict
from hashlib import sha256
from math import asin, cos, radians, sin, sqrt
from pathlib import Path
import re
import zipfile


HASHES = {
    "CN.zip": "4ba5f70c6dac0945fcfcf00b183181a7b3c205043e9e7648f14728bb57b86f51",
    "alt.zip": "48a7b502115b56519857275165a2dfca799cff1fde6059569384dc4a42367ee7",
    "2025.txt": "73520f533c8e3f1aadb3bb55166656a491fb1e7703b2e2172e5694ec8845bab0",
}
NOTICE = """# GeoNames https://www.geonames.org/ CC BY 4.0 https://creativecommons.org/licenses/by/4.0/
# 2026-12-30 https://download.geonames.org/export/dump/CN.zip https://download.geonames.org/export/dump/alternatenames/CN.zip
# J.A.C. 筛选中文地名、核对上级、保留行政区代表点至两位小数。无定位精度保证。
# yescallop/areacodes https://github.com/yescallop/areacodes/tree/325ae56384fd00cb7debd1889e6118449d11e66b
# 2025 年名称与代码核对。CC0 https://creativecommons.org/publicdomain/zero/1.0/
# @地级代码前缀 省简称 省全称 地市简称 地市全称。?名称仅供澄清。
# 区县代码 GeoNames编号 名称 纬度 经度 允许的上级列序号（从1起）
"""
_CLASS = {"xian": "县", "county": "县", "zizhixian": "县", "qu": "区", "district": "区", "shi": "市",
          "city": "市", "qi": "旗", "banner": "旗", "zizhiqi": "旗", "xinqu": "区", "tequ": "区", "kuangqu": "区"}
_TARGET = Path(__file__).resolve().parents[1] / "src/tools/phone_regions.tsv"


def _trusted(root, name):
    """先校验固定内容，再解析。拒绝超大、缺失或已轮换的上游包。"""
    path = root / name
    digest = sha256()
    with path.open("rb") as src:
        if path.stat().st_size > 40_000_000:
            raise ValueError(f"{name} 大小异常")
        for block in iter(lambda: src.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != HASHES[name]:
        raise ValueError(f"{name} 与指定版本不符")
    return path


def _records(root, name, fields):
    """只流式读取指定文件，不解压到磁盘。两份 GeoNames 源的列定义各自独立。"""
    with zipfile.ZipFile(_trusted(root, name)) as source:
        if sorted(source.namelist()) != ["CN.txt", "readme.txt"] or source.getinfo("CN.txt").file_size > 150_000_000:
            raise ValueError("GeoNames 文件结构异常")
        with source.open("CN.txt") as stream:
            for line in stream:
                row = line.decode("utf-8").rstrip("\r\n").split("\t")
                if len(row) != fields or not row[0].isdigit():
                    raise ValueError(f"{name} 列定义异常")
                yield row


def _areas(root):
    """六位代码复原完整上级。所有区县参与冲突核对，包括没有可用坐标的记录。"""
    names = dict(line.split() for line in _trusted(root, "2025.txt").read_text("utf-8").splitlines())
    regions, prefixes, blocked = {}, defaultdict(set), defaultdict(set)
    for code, name in names.items():
        if code.endswith("00"):
            for end in range(2, len(name) + 1):
                prefixes[name[:end]].add(code)
            continue
        province = names[code[:2] + "0000"]
        city = names.get(code[:4] + "00", province if province.endswith("市") else "")
        regions[code] = (province, city, name)
        for full in {province, city}:
            for end in range(2, len(full) + 1):
                blocked[full[:end] + name].add(code)
    return regions, prefixes, blocked


def _places(root):
    """读取行政区和驻地。明确历史、口头、限期别名一律不作现名，缺少语言标记的单独核对。"""
    rows = {r[0]: r for r in _records(root, "CN.zip", 19)
            if r[8] == "CN" and r[7] in {"ADM1", "ADM2", "ADM3", "PPLA3"}}
    zh, other = defaultdict(set), defaultdict(set)
    for a in _records(root, "alt.zip", 10):
        if a[1] not in rows or any(a[6:]) or not re.fullmatch(r"[一-鿿]{2,32}", a[3]):
            continue
        if a[2] in {"zh", "zh-CN", "zh-Hans"}:
            zh[a[1]].add(a[3])
        elif not a[2]:
            other[a[1]].add(a[3])
    return rows, zh, other


def _distance(a, b):
    """同一来源的远距离异常筛查。大圆距离单位为千米，不以最近的驻地替换行政代表点。"""
    x, y, z, w = map(radians, map(float, a[4:6] + b[4:6]))
    value = sin((x-z)/2)**2 + cos(x) * cos(z) * sin((y-w)/2)**2
    return 12742 * asin(sqrt(min(1, value)))


def _unique(values):
    """只接受唯一候选，不按条目顺序、人口或更新时间择一。"""
    values = set(values)
    return next(iter(values)) if len(values) == 1 else ""


def _select(root, regions):
    """用省名、地市代码和名称、区县全名共同定位。缺少独立地市层级、冲突或距离异常的点不发布。"""
    rows, zh, other = _places(root)
    provinces = {r[10]: zh[r[0]] for r in rows.values() if r[7] == "ADM1"}
    cities = {tuple(r[10:12]): r for r in rows.values() if r[7] == "ADM2"}
    seats, divisions = defaultdict(list), defaultdict(list)
    for r in rows.values():
        if r[7] == "PPLA3":
            seats[tuple(r[10:12])].append(r)
    for code, (_, _, label) in regions.items():
        divisions[label].append(code)
    possible, omitted = defaultdict(list), set(divisions)
    for record in rows.values():
        if record[7] != "ADM3":
            continue
        gid, key = record[0], tuple(record[10:12])
        parent = cities.get(key)
        endings = ("县", "区", "市", "旗")
        typed = {word for word in zh[gid] if word.endswith(endings)}
        omitted.update(typed)
        # 无中文语言标记时只接受同一条行政区记录的精确全名，且必须有四位地市代码及明确类型。
        kind = _CLASS.get(record[2].split()[-1].lower())
        if not zh[gid] and kind and len(key[1]) == 4:
            typed = {s for s in other[gid] if s.endswith(endings)}
        label = _unique(typed)
        if (not label or not parent or not all(key) or gid != record[12] or record[17] != "Asia/Shanghai"
                or parent[17] != record[17] or kind and not label.endswith(kind)):
            continue
        if (not 17 <= float(record[4]) <= 54 or not 73 <= float(record[5]) <= 136 or _distance(record, parent) > 200):
            continue
        for code in divisions.get(label, ()):
            province, city, _ = regions[code]
            short = re.sub(r"[省市]$|(?:壮族|回族|维吾尔)?自治区$", "", province)
            if short not in provinces.get(key[0], ()) or not city:
                continue
            names = zh[parent[0]]
            # 直辖市的 GeoNames 地市层是内部编号，要求省名和重复地市名都明确相同。
            if city == province:
                if city not in names:
                    continue
            elif code[:4] != key[1] or not (city in names or city.endswith("市") and names == {city[:-1]}):
                continue
            town = _unique(n for n in names if city.startswith(n) and n != city)
            roman = re.sub("(?i) (xian|zizhixian|shi|qu|qi|county|district|city|banner)$", "", record[2])
            references = zh[gid] | {label, roman, record[2]}
            nearby = [s for s in seats[key] if s[12] == gid or not s[12] and
                      references.intersection(zh[s[0]] | {s[1], s[2]} | set(s[3].split(",")))]
            if any(_distance(record, s) > 30 for s in nearby):
                continue
            possible[code].append(((short, province, town, city), record))
    return {k: v[0] for k, v in possible.items() if len(v) == 1}, omitted


def build(root):
    """导出可复现的 UTF-8 表。上级有歧义的简称禁止派发，未入选的地名只剩澄清用途。"""
    regions, prefixes, blocked = _areas(root)
    rows, omitted = _select(root, regions)
    groups, lines = {}, [NOTICE]
    for code, (parents, record) in sorted(rows.items()):
        label = regions[code][2]
        columns = "".join(str(i + 1) for i, name in enumerate(parents)
                          if name and name not in parents[:i] and len(prefixes[name]) == 1
                          and blocked[name + label] == {code})
        if not columns:
            continue
        if code[:4] not in groups:
            groups[code[:4]] = parents
            lines.append("\t".join(("@" + code[:4], *parents)) + "\n")
        elif groups[code[:4]] != parents:
            raise ValueError("同一地市上级不一致")
        point = [f"{float(v):.2f}" for v in record[4:6]]
        lines.append("\t".join((code, record[0], label, *point, columns)) + "\n")
        omitted.discard(label)
    lines.extend("?" + word + "\n" for word in sorted(omitted))
    return "".join(lines).encode("utf-8")


def main():
    """默认只做离线逐字节核对。只有显式指定新的目标路径才导出，避免覆盖已有资料。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="本地 CN.zip、alt.zip、2025.txt 所在目录")
    parser.add_argument("--output", type=Path, help="另存到尚不存在的文件")
    args = parser.parse_args()
    data = build(args.source)
    if args.output:
        with args.output.open("xb") as output:
            output.write(data)
    elif _TARGET.read_bytes().replace(b"\r\n", b"\n") != data:
        raise ValueError("与仓库版本不符")
    print(f"{len(data)} bytes, SHA256 {sha256(data).hexdigest()}")


if __name__ == "__main__":
    main()
