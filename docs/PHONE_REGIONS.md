# 手机天气的区县地名表

手机天气只接受用户明确说出的地点。区县预报按公开行政区代表点取样，不能代表具体街道、住址、机场、山区或全县各处的实际天气。地点核对在本机完成，不访问定位、通信录或在线地理编码。预报服务沿用既有授权和字段，只接收公开坐标、气象列和必要的时间参数。

## 来源和许可

[区县索引](../src/tools/phone_regions.tsv) 来自 [GeoNames](https://www.geonames.org/)，数据使用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 许可。J.A.C. 筛选中国行政区及中文名称、核对上下级和同名冲突、删除不符合条件的点，将经纬度保留至两位小数。保留数据表头中的来源、许可和修改说明。GeoNames 未为本项目背书。字段定义及许可见 [GeoNames 数据说明](https://download.geonames.org/export/dump/readme.txt) 和 [类型表](https://www.geonames.org/export/codes.html)。

行政区名和六位代码还核对了 [yescallop/areacodes 的 2025 年表](https://github.com/yescallop/areacodes/blob/325ae56384fd00cb7debd1889e6118449d11e66b/data/2025.txt)。[该版本的来源说明](https://github.com/yescallop/areacodes/blob/325ae56384fd00cb7debd1889e6118449d11e66b/README.md) 列出国家地名信息库，仓库采用 [CC0 1.0](https://github.com/yescallop/areacodes/blob/325ae56384fd00cb7debd1889e6118449d11e66b/LICENSE)。行政区划表只核对名称和隶属关系，不提供天气坐标。合成后的索引继续保留 GeoNames 署名和 CC BY 4.0 许可。

## 离线构建

常规使用只需仓库内的 UTF-8 表。两个 GeoNames 归档的上游文件都叫 `CN.zip`，来自不同目录。复现时需将第二个文件保存在本机为 `alt.zip`，不要解压覆盖第一个。2026-12-30 取得的 GeoNames 归档会随上游轮换，链接并不永久指向这一版。表中摘要按原始字节计算。

| 本机文件 | 上游下载入口 | SHA-256 |
|---|---|---|
| `CN.zip` | [GeoNames 中国地名](https://download.geonames.org/export/dump/CN.zip) | `4ba5f70c6dac0945fcfcf00b183181a7b3c205043e9e7648f14728bb57b86f51` |
| `alt.zip` | [GeoNames 中国别名](https://download.geonames.org/export/dump/alternatenames/CN.zip) | `48a7b502115b56519857275165a2dfca799cff1fde6059569384dc4a42367ee7` |
| `2025.txt` | [区划代码固定快照](https://raw.githubusercontent.com/yescallop/areacodes/325ae56384fd00cb7debd1889e6118449d11e66b/data/2025.txt) | `73520f533c8e3f1aadb3bb55166656a491fb1e7703b2e2172e5694ec8845bab0` |

维护人员把三份已有文件放在本机忽略目录下。下例使用 `output/regions-source`。在项目根目录运行[整理程序](../new_computer_download/build_phone_regions.py)，默认只读上游快照，逐字节核对仓库索引。脚本只用 Python 标准库，无联网或自动更新行为。

```sh
.cache/m0/venv/bin/python new_computer_download/build_phone_regions.py output/regions-source
```

需要检查新表时可显式指定尚不存在的输出文件，脚本拒绝覆盖已有文件。

```sh
.cache/m0/venv/bin/python new_computer_download/build_phone_regions.py output/regions-source --output output/regions-next.tsv
```

当前表为 119,925 字节，按 LF 换行计算的 SHA-256 为 `52c276b30d79de7a5fcf8e4cff6af8899d63dd9fcfc9f3889793fb8803289367`。运行时将 CRLF 归一为 LF。缺失或校验不符时停用扩展，保留既有城市表。复查入口见 [phone_regions.py](../src/tools/phone_regions.py)。

## 匹配与限制

- 采用 GeoNames 的 `ADM3` 行政代表点，按 `ADM1` 和 `ADM2` 复核层级。首选有明确中文语言标记且没有历史、口头或日期限制的名称。只有缺少中文标签、行政类型明确、地市代码和全名与区划表同时吻合时，才用未标语言的中文全名。多种标明有效的中文全称冲突时不任选一条。
- 地市和区县重名按完整层级排查，缺坐标的区县也参加消歧。只有核准的上级限定词与区县全名才能选择坐标。“南京鼓楼区”和“徐州鼓楼区”可以分别查询。“江苏鼓楼区”、未带上级的区县名、部分旧名和缺后缀的简称只作本地澄清。已识别城市但没有可用区县点时，可以请用户明确改问市区，不能自动改查市区。
- 仅收录时区一致且为 `Asia/Shanghai` 的记录。地市代表点距离超过 200 千米或同级资料中可匹配的 `PPLA3` 驻地距离超过 30 千米时略过。这两个距离仅用于排掉明显冲突，行政代表点与驻地并非同一概念，也没有逐点核验边界。由此会漏掉部分面积较大的行政区和时区标注不同的地区。
- 2025 年名录中有 2,845 个县级代码，筛选出 2,166 行，其中与基础表重叠的 16 行仍使用原城市。新增 2,150 个代表点、12,428 种带上级的地名写法。另有以 `?` 开头的无坐标名称，只可提示澄清。年份差异、旧称、城市中心和行政区中心的差距仍有影响，不等同全国覆盖或坐标准确率。
- 更新时先核对来源和许可，替换整理程序中的上游摘要和版本说明，另存新表，检查区划增删、异常移动、同名冲突及无坐标记录。确认差异后同步表、运行时摘要与回归基线。不要把上游压缩包、原始语音和个人地名记录加入仓库。

回归覆盖固定表、同名与改口、跨区比较、澄清、缺测和内存 HTTP 预报，不能替代真人复测。

```sh
.cache/m0/venv/bin/python -m pytest --no-cov tests/test_phone_regions.py
```
