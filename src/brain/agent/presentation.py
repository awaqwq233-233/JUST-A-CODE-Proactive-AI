"""仅创建与回读本任务的中文 PPTX 草稿。文件关系、版式和字体由程序定义，模型只提交文字。"""

import io
import json
import re
import unicodedata
import zipfile
import zlib
from xml.etree import ElementTree as ET

from .boundary import AgentRefused
from .office_output import archive_bytes, archive_xml, clean_text


MAX_SLIDES = 8
MAX_CHARACTERS = 600
_NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}
_DECL = " ".join(f'xmlns:{key}="{url}"' for key, url in _NS.items())
_GROUP = ('<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
          '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
          '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>')
_COLORS = {"dk1": "112F3A", "lt1": "FFFFFF", "dk2": "214954", "lt2": "F6F7F2",
           "accent1": "007863", "accent2": "86E5C0", "accent3": "F5B66B", "accent4": "437B86",
           "accent5": "CCE7DB", "accent6": "E26B51", "hlink": "12618B", "folHlink": "704991"}
_FONTS = '<a:latin typeface="Arial"/><a:ea typeface="Microsoft YaHei"/><a:cs typeface="Arial"/>'


def _line(value, limit, role):
    """单行文字不截断，拒绝空行、不可见控制符及 Office 无法写入的非法码点。"""
    if (not isinstance(value, str) or not any(ch.isalnum() for ch in value)
            or any(unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"}
                   or ord(ch) in {0xFFFE, 0xFFFF} for ch in value)):
        raise AgentRefused(f"{role}须为非空单行文字，不可含控制符")
    if len(value.strip()) > limit:
        raise AgentRefused(f"{role}超过 {limit} 字，请精简后重写")
    return value.strip()


def _slides(values):
    """限定总篇幅和每个版位，按输入顺序生成，首页计入总数。"""
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_SLIDES:
        raise AgentRefused(f"演示文稿须为 1–{MAX_SLIDES} 页的数组，首页计入总页数")
    slides, titles = [], set()
    total = 0
    for index, item in enumerate(values, 1):
        if not isinstance(item, dict) or set(item) != {"title", "points"}:
            raise AgentRefused(f"第{index}页只接受 title 和 points 两个字段")
        title = _line(item["title"], 24, f"第{index}页标题")
        if title.casefold() in titles:
            raise AgentRefused(f"第{index}页标题重复，请区分各页主题")
        titles.add(title.casefold())
        if not isinstance(item["points"], list) or not 1 <= len(item["points"]) <= 4:
            raise AgentRefused(f"第{index}页 points 须为 1–4 条文字的数组")
        points = [_line(p, 32, f"第{index}页第{i}条") for i, p in enumerate(item["points"], 1)]
        total += len(title) + sum(map(len, points))
        slides.append({"title": title, "points": points})
    if total > MAX_CHARACTERS:
        raise AgentRefused(f"演示文稿共 {total} 字，全文请控制在 {MAX_CHARACTERS} 字以内")
    return slides


def _relationships(items):
    """只生成已知内部部件的相对关系，用户和网页不能提供路径。"""
    rels = "".join(f'<Relationship Id="rId{i}" Type="{_NS["r"]}/{kind}" Target="{path}"/>'
                   for i, (kind, path) in enumerate(items, 1))
    return f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{rels}</Relationships>'


def _theme():
    """统一母版色板与字体，简体中文明确使用 Windows 微软雅黑，西文使用 Arial。"""
    colors = "".join(f'<a:{key}><a:srgbClr val="{value}"/></a:{key}>' for key, value in _COLORS.items())
    fonts = "".join(f'<a:{kind}Font>{_FONTS}<a:font script="Hans" typeface="Microsoft YaHei"/></a:{kind}Font>'
                    for kind in ("major", "minor"))
    fill = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    lines = "".join(f'<a:ln w="{width}">{fill}<a:prstDash val="solid"/></a:ln>' for width in (6350, 12700, 19050))
    effects = '<a:effectStyle><a:effectLst/></a:effectStyle>' * 3
    return (f'<a:theme xmlns:a="{_NS["a"]}" name="青墨"><a:themeElements>'
            f'<a:clrScheme name="青墨">{colors}</a:clrScheme><a:fontScheme name="中文">{fonts}</a:fontScheme>'
            f'<a:fmtScheme name="简报"><a:fillStyleLst>{fill * 3}</a:fillStyleLst><a:lnStyleLst>{lines}</a:lnStyleLst>'
            f'<a:effectStyleLst>{effects}</a:effectStyleLst><a:bgFillStyleLst>{fill * 3}</a:bgFillStyleLst>'
            '</a:fmtScheme></a:themeElements></a:theme>')


def _shape(index, role, x, y, width, height, color, *, text=None, size=20, bold=False, geometry="rect"):
    """960×540 磅的固定安全区域转换到 EMU，所有正文都是可编辑的 DrawingML 文字。"""
    transform = (f'<a:xfrm><a:off x="{x * 12700}" y="{y * 12700}"/>'
                 f'<a:ext cx="{width * 12700}" cy="{height * 12700}"/></a:xfrm>')
    fill = f'<a:solidFill><a:srgbClr val="{color}"/></a:solidFill>'
    body = ""
    if text is not None:
        body = ('<p:txBody><a:bodyPr wrap="none" lIns="0" tIns="0" rIns="0" bIns="0" anchor="ctr">'
                '<a:noAutofit/></a:bodyPr><a:lstStyle/><a:p><a:pPr algn="l"><a:buNone/></a:pPr><a:r>'
                f'<a:rPr lang="zh-CN" altLang="en-US" sz="{size * 100}" b="{int(bold)}">{fill}{_FONTS}</a:rPr>'
                f'<a:t>{clean_text(text)}</a:t></a:r><a:endParaRPr lang="zh-CN"/></a:p></p:txBody>')
        fill = '<a:noFill/>'
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{index}" name="{role}"/><p:cNvSpPr txBox="{int(bool(body))}"/>'
            f'<p:nvPr/></p:nvSpPr><p:spPr>{transform}<a:prstGeom prst="{geometry}"><a:avLst/></a:prstGeom>'
            f'{fill}<a:ln><a:noFill/></a:ln></p:spPr>{body}</p:sp>')


def _slide(slide, page, count):
    """首页反白，正文页浅底。按实际条目数量分配垂直空间，不自动加页或缩小到不可读。"""
    cover = page == 1
    bg, ink, accent, rule = (("112F3A", "FFFFFF", "86E5C0", "365662") if cover
                             else ("F6F7F2", "112F3A", "007863", "CFDAD5"))
    shapes = []

    def add(*args, **kwargs):
        """每张幻灯片内按绘制顺序分配唯一的形状编号。"""
        shapes.append(_shape(len(shapes) + 2, *args, **kwargs))

    add("Page", 60, 34, 100, 30, accent, text=f"{page:02d}   /   {count:02d}", size=15, bold=True)
    add("Track", 150, 48, 660, 2, rule)
    add("Progress", 150, 48, 660 * page // count, 2, accent)
    for i, h in enumerate((10, 19, 28)):
        add(f"Mark {i}", 852 + 17 * i, 63 - h, 10, h, accent if i != 2 else "EC9A50")
    add("Title", 59, 98 if cover else 82, 844, 64, ink, text=slide["title"], size=32, bold=True)
    points = slide["points"]
    start, step = {1: (272, 0), 2: (224, 106), 3: (196, 95), 4: (177, 76)}[len(points)]
    for i, point in enumerate(points):
        y = start + i * step + (16 if cover else 0)
        if i:
            add(f"Divider {i}", 60, y - (step - 48) // 2, 840, 1, rule)
        if len(points) == 1:
            add("Accent", 60, y + 6, 5, 36, accent)
        else:
            add(f"Index {i}", 60, y, 42, 48, accent, text=f"{i + 1:02d}", size=16, bold=True)
        add(f"Point {i}", 115 if len(points) > 1 else 87, y, 785, 48, ink, text=point, size=22)
    return (f'<p:sld {_DECL}><p:cSld><p:bg><p:bgPr><a:solidFill><a:srgbClr val="{bg}"/></a:solidFill>'
            f'</p:bgPr></p:bg><p:spTree>{_GROUP}{"".join(shapes)}</p:spTree></p:cSld>'
            '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>')


def _parts(slides):
    """生成完整的演示文稿、母版、空白布局、主题和逐页双向引用，不含外部资源或可执行部件。"""
    targets = [f"slides/slide{i}.xml" for i in range(1, len(slides) + 1)]
    types = {"presentation.xml": "presentation.main", "slideMasters/slideMaster1.xml": "slideMaster",
             "slideLayouts/slideLayout1.xml": "slideLayout", **{name: "slide" for name in targets}}
    overrides = "".join(f'<Override PartName="/ppt/{name}" ContentType="application/vnd.openxmlformats-'
                        f'officedocument.presentationml.{kind}+xml"/>' for name, kind in types.items())
    ids = "".join(f'<p:sldId id="{256 + i}" r:id="rId{2 + i}"/>' for i in range(len(slides)))
    tree = f'<p:spTree>{_GROUP}</p:spTree>'
    files = {
        "[Content_Types].xml": (
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>'
            f'{overrides}</Types>'),
        "_rels/.rels": _relationships([("officeDocument", "ppt/presentation.xml")]),
        "ppt/presentation.xml": (
            f'<p:presentation {_DECL}><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/>'
            f'</p:sldMasterIdLst><p:sldIdLst>{ids}</p:sldIdLst><p:sldSz cx="12192000" cy="6858000" type="screen16x9"/>'
            '<p:notesSz cx="6858000" cy="9144000"/></p:presentation>'),
        "ppt/_rels/presentation.xml.rels": _relationships(
            [("slideMaster", "slideMasters/slideMaster1.xml")] + [("slide", name) for name in targets]),
        "ppt/theme/theme1.xml": _theme(),
        "ppt/slideMasters/slideMaster1.xml": (
            f'<p:sldMaster {_DECL}><p:cSld>{tree}</p:cSld>'
            '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" '
            'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
            '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>'
            '<p:txStyles><p:titleStyle/><p:bodyStyle/><p:otherStyle/></p:txStyles></p:sldMaster>'),
        "ppt/slideMasters/_rels/slideMaster1.xml.rels": _relationships(
            [("slideLayout", "../slideLayouts/slideLayout1.xml"), ("theme", "../theme/theme1.xml")]),
        "ppt/slideLayouts/slideLayout1.xml": (
            f'<p:sldLayout {_DECL} type="blank" preserve="1"><p:cSld name="空白">{tree}</p:cSld>'
            '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>'),
        "ppt/slideLayouts/_rels/slideLayout1.xml.rels": _relationships(
            [("slideMaster", "../slideMasters/slideMaster1.xml")]),
    }
    for i, (name, slide) in enumerate(zip(targets, slides), 1):
        files["ppt/" + name] = _slide(slide, i, len(slides))
        files[f"ppt/slides/_rels/slide{i}.xml.rels"] = _relationships([("slideLayout", "../slideLayouts/slideLayout1.xml")])
    return files


def read_presentation(data):
    """仅回读本程序的暂存稿。以演示顺序读取标题和正文，再核对全部部件、关系与可见版式。"""
    try:
        if not isinstance(data, bytes) or len(data) > 1024 * 1024:
            raise AgentRefused("演示文稿格式异常或超过限制")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if (len(entries) > 9 + MAX_SLIDES * 2 or len(set(archive.namelist())) != len(entries)
                    or sum(part.file_size for part in entries) > 1024 * 1024
                    or any(part.flag_bits & 1 or part.compress_type not in (0, 8) for part in entries)):
                raise AgentRefused("演示文稿存在重复、加密或超限部件")
            parts = {part.filename: archive.read(part) for part in entries}
        if any(b"<!" in value or b"\0" in value for value in parts.values()):
            raise AgentRefused("演示文稿包含不允许的 XML 声明")
        root = ET.fromstring(parts["ppt/presentation.xml"])
        sequence = root.findall("p:sldIdLst/p:sldId", _NS)
        if not 1 <= len(sequence) <= MAX_SLIDES:
            raise AgentRefused("演示文稿页数异常")
        slides = []
        for page in range(1, len(sequence) + 1):
            xml = ET.fromstring(parts[f"ppt/slides/slide{page}.xml"])
            lines = {}
            for shape in xml.findall("p:cSld/p:spTree/p:sp", _NS):
                name = shape.find("p:nvSpPr/p:cNvPr", _NS).get("name")
                lines[name] = shape.findtext("p:txBody/a:p/a:r/a:t", namespaces=_NS)
            slides.append({"title": lines["Title"], "points": [v for k, v in lines.items() if k.startswith("Point ")]})
        slides = _slides(slides)
        # 同模板的关系、形状顺序、字号、页码及全部文字必须可复现。损坏、遮盖或外部部件都不能发布。
        if parts != {name: archive_xml(xml) for name, xml in _parts(slides).items()}:
            raise AgentRefused("演示文稿的页面、关系或版式与草稿不符")
        return slides
    except AgentRefused:
        raise
    except (ValueError, OSError, AttributeError, LookupError, RuntimeError, ET.ParseError,
            zipfile.BadZipFile, zlib.error) as error:
        raise AgentRefused("演示文稿不可读取，请重写草稿") from error


def presentation_bytes(slides):
    """按规范化的页稿生成文件，并立即逐页核对，避免失败的修订替换之前的成功草稿。"""
    expected = _slides(slides)
    data = archive_bytes(_parts(expected))
    if read_presentation(data) != expected:
        raise AgentRefused("演示文稿正文回读不一致")
    return data


def stage_presentation(tools, name, slides_json):
    """只允许输出简单新文件名与有界的文字页稿；页数以用户原话为准，不接受模型改写。"""
    from .phone_delivery import requested_slide_count, required_files
    if ".pptx" not in required_files(tools.task):
        raise AgentRefused("本次没有明确要求生成演示文稿")
    if (not isinstance(name, str) or not re.fullmatch(r"[\w\- ]{1,60}\.(?i:pptx)", name)
            or name[:-5].strip() != name[:-5]):
        raise AgentRefused("请使用简单的 .pptx 文件名，不允许目录或系统保留名")
    normalized = unicodedata.normalize("NFKC", name).casefold()
    if re.fullmatch(r"con|prn|aux|nul|com[1-9]|lpt[1-9]", normalized[:-5]):
        raise AgentRefused("请避开 Windows 系统保留名")
    if any(old != name and unicodedata.normalize("NFKC", old).casefold() == normalized for old in tools.artifacts):
        raise AgentRefused("文件名与已有草稿冲突，修订请使用原文件名")
    if not isinstance(slides_json, str) or len(slides_json) > 12000:
        raise AgentRefused("演示文稿参数超长，请精简")

    def distinct_fields(pairs):
        """重复字段会使预期页稿与实际显示内容不同，不能默许以末项替换。"""
        item = dict(pairs)
        if len(item) != len(pairs):
            raise AgentRefused("演示文稿存在重复字段")
        return item

    try:
        slides = _slides(json.loads(slides_json, object_pairs_hook=distinct_fields))
        expected = requested_slide_count(tools.task)
    except (ValueError, RecursionError) as error:
        raise AgentRefused("请核对 slides_json 和所需页数。" + str(error)[:100]) from error
    if expected is not None and len(slides) != expected:
        raise AgentRefused(f"需要总共 {expected} 页，含首页，当前是 {len(slides)} 页")
    result = tools._stage(name, presentation_bytes(slides), name[-4:])
    return {**result, "pages": len(slides)}
