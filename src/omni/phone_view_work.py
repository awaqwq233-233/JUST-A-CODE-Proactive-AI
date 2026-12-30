"""根据同一话轮中先观察、再交办的两个动作生成只读视图问题。"""

import re

from .dialogue import incomplete_transcript, visual_key
from .phone_context import question_key, reported_speech

# “桌面”在 Mac 上也可能是目录，必须由摆放或物件词确认这里是现实桌面。
_LOCATION = re.compile(r"画面[中里上]?|镜头(?:前|里|中|下|对准|正对|拍到)|(?:照片|图片?)(?:[里中上]|[左右下][边侧半方部]|[左右][上下]角)|"
                       r"(?:我|咱)?(?:面前|眼前|手[里上]|拿着|握着|举着|身边|跟前|脚边|戴着|穿着)|正对着")
_SURFACE = re.compile(r"(?:桌[上边]|桌(?:子|面)上|台面上|架子上|货架上|地板上|地上|书架上|柜子里)(?:摆|放|堆|搁|长|躺|"
                      r"[这那](?:一?[批组排堆盒包]|些)(?:实物|物品|工具|器具|东西|杯|瓶|玩具|零件|餐具|文具|书|盒))")
_POINT = re.compile(r"[这那](?:一?[件辆台把张株根套双棵盆块支只瓶罐包盒条本幅盏枚盘]|个).{1,16}")
_ACTUAL = re.compile(r"看看|看我|看下|看一眼|看一下|认一下|认认|识别|辨认|分辨|读一?下|是什么|是啥|叫什么|长什么样")
_BLOCK = re.compile(r"上传|截图|截屏|附[件图]|文件夹|盘符|路径|网页上|服务器|相册|剪贴板|"
                    r"(?:电脑|本机|应用|mac|系统|当前|软件|windows|手机)(?:上|里|的)?(?:桌面|屏幕|窗口|界面)|"
                    r"屏幕(?:上|中|里|显示)|窗口(?:中|里|显示)|桌面(?:上|中|里)?.{0,16}(?:图标|程序|目录|游戏|窗口|软件|快捷方式|应用)|"
                    r"订单|聊天|邮箱|工号|学号|住址|门牌|身份证|姓名|号码|密码|账户|单号|标签号码|"
                    r"我的(?:名字|账户|照片)|刚才|刚刚|上一?[次张个轮]|之前|先前|刚拍|我给你|说过|我发的|"
                    r"打开|发给|提到|发送|转发|附件|[“”<>]")
_WORK = re.compile(r"[,，;；。!?？]?\s*(?:然后|接着|再|而且|并且|并|再去|顺便|还要|同时|之后)?"
                   r"(?:替我|给我|帮我|请你?|帮忙|为我|你)?(?:去|到)?"
                   r"(?P<verb>网上|上网|联网|查一下|查查|查下|查询|搜索|搜一下|搜搜|搜下|查阅|"
                   r"导出|另存|保存|存成|存到|整理(?:成|为)|制作|做成|生成|制成|写成|汇总成|写[个一份])")
_LIVE = re.compile(r"(?:去|在|从)?(?:网上|上网|联网|互联网|官网|网页|网络)|搜索|检索|搜一下|搜一搜|查阅")
_SEARCH = re.compile(r"^(?:查一下|查查|查下|查询|查找|搜一下|搜搜|查阅).{0,12}"
                     r"(?:教程|保养|养护|清洗|清洁|维修|说明书|做法|用法|入门|参数|价格|资料|评测|官方|产地)")
_WRITE = re.compile(r"导出|另存|保存|存成|存到|整理(?:成|为)|制作|做成|生成|制成|写成|汇总成|文件|报告|表格|助手|文章|文档")
_LEAD = re.compile(r"^(?:请你?|麻烦你?|你能不能|能不能|能否|能|可以|你|我想让你|给我|替我|帮我|帮忙|先){0,5}"
                   r"(?:把|将|看|提取|分辨|认|辨认|读|识别|分析|列|数|清点|盘点|统计|对着|根据|按照|照着|我|眼前|[这那]|图中|"
                   r"镜头|画面|图里|图上|图片|照片|手[里上]|正对着|桌面上|桌上|桌子上|面前)")
_SCENE = re.compile(r"桌子上|(?:桌面|台面|柜子|架子|货架|书架|地板)上(?:的|摆|放|陈列)|"
                    r"桌上(?:的|摆|放|看到)|眼前|面前|手[上里]|(?:镜头|摄像头)(?:前|对着|下|里|中|看到)|"
                    r"[这那](?:一?[张本块页份])(?:图片?|照片|菜单|价目表|价格表|清单|时刻表|课程表|排班表|海报|招牌|纸|白板|单子|卡片)")
_SEEN = re.compile(r"物[件品体料]|实物|东西|文具|工具|零件|器具|食材|玩具|摆件|元件|餐具|商品|瓶|盒|书籍|书本|"
                   r"用品|杯子|配件|水果|蔬菜|零食|食物|电子产品|电器|设备|衣服|衣物|容器|日用品")
_WRITING = re.compile(r"文字|文本|写的|写了|字句|标语|说明|内容|标题|海报|字样|标着|白板|黑板|路牌|字迹|原文|原话|"
                      r"台词|广告牌|公告|通告|招牌|纸上的字|上面的字|图上的字|里面的字")
_TABLE = re.compile(r"菜单|餐单|饮品单|菜名|价目|价签|价格表|单价|报价|费用|(?<![物用])品名|标价|价格|菜品|每一项多少钱|"
                    r"(?:商品|购物|物料|物品|库存|采购)?清单|列表|表格|表上|各行|每行|逐行")
_SCHEDULE = re.compile(r"日期|时间表|时刻|排班|排期表|排片表|日程表|课程表|发车|场次|安排表|班次|时间和|开始时间")
_OUTPUT = re.compile(r"导出|另存|保存|存[为成到]|整理|制作|做[成份个张]?|生成|列[成为]|制成|写成|汇总|转[为成]|转换|制[为作]")
_NO_VIEW = re.compile(r"型号|机型|同款|搜图|款号|哪一?款|几代|资料里的|示例|样稿|想象|虚构|假设|"
                      r"不要|(?<!分)别(?:把|做)|先不|不必|不需要|不用|禁止|取消|算了|复述|假如|比如|如果")
_DETAILS = ("数量", "颜色", "材质", "品牌", "用途", "位置", "形状", "大小", "类别")


def _source(text):
    """只解析当前实景的来源。实物可以整理成文档，桌面上的文档本身不属于相机输入。"""
    if (not isinstance(text, str) or not 6 <= len(text) <= 160 or incomplete_transcript(text)
            or reported_speech(text)):
        return "", ""
    key = visual_key(text)
    source = _OUTPUT.split(key, 1)[0]
    if (_BLOCK.search(key) or _NO_VIEW.search(key) or not _LEAD.match(key)
            or re.search(r"(?:桌面|桌上|桌子上).{0,18}(?:文件|文档|资料|目录|图标|照片|图片)", source)):
        return "", ""
    return key, source


def _inventory(key, source):
    """只认逐件观察，区分图中实物、印刷表格和制件格式，不从列名反推许可。"""
    if (not (_LOCATION.search(source) or _SCENE.search(source) or _SURFACE.search(source))
            or _TABLE.search(source) or _SCHEDULE.search(source) or _WRITING.search(source)
            or _LIVE.search(key) or _SEARCH.search(key) or not _SEEN.search(source)):
        return False
    return bool(any(name in key for name in _DETAILS) or _OUTPUT.search(key)
                or re.search("全部|所有|分类|清点|盘点|清单|逐[一件]|各个|每个|都有哪些|有哪些|有几|多少", key))


def inventory_request(question: str) -> bool:
    """识别当前取景的实物清点及其只读观察提示。不能用来签发制件、查图或读取资料。"""
    key, source = _source(question)
    return bool(key and _inventory(key, source))


def delivery_view(text):
    """为当前画面交付保留具体栏目，省掉文件动词和格式。输出只作为本轮模型的观察目标。"""
    key, source = _source(text)
    if (not key or _LIVE.search(key) or not (
            _LOCATION.search(source) or _SCENE.search(source) or _SURFACE.search(source))):
        return ""
    # 只使用现实方位和固定列名，避免摄入文件路径、指令、身份信息及交付动词。
    place = re.findall(r"左上角|右上角|左下角|右下角|左边|右边|左侧|右侧|上半部|下半部|最上面|最下面", key)
    region = "画面" + (place[0] if len(set(place)) == 1 else "里")
    if _SCHEDULE.search(source):
        columns = ["日期", "时间"]
        columns.extend(name for name in ("地点", "场次", "车次", "班次", "课程", "活动", "项目", "票价") if name in key)
        return f"{region}有哪些安排？请按行读出对应的{'、'.join(columns)}"
    if _TABLE.search(source):
        columns = ["品名", "单价"] if re.search(r"菜|饮品单|价|费|元|钱", key) else ["品名"]
        columns.extend(name for name in ("数量", "单位", "规格", "小计", "合计") if name in key)
        if len(columns) == 1 and re.search(r"清单|列表", source):
            columns.append("数量")
        return f"{region}各行的{'、'.join(columns)}是什么？按行读准数字和单位"
    if _inventory(key, source):
        from .phone_inventory import inventory_scope
        columns = [name for name in _DETAILS if name in key]
        if not columns and "分类" in key:
            columns.append("类别")
        detail = "和各自的" + "、".join(columns) if columns else ""
        return f"{region}有哪些{inventory_scope(source)}？请逐件列出名称{detail}"
    if _WRITING.search(source):
        return f"{region}写了什么？按原顺序读出清楚可见的文字和数字"
    return ""


def view_and_work(text, *, produces, lookup):
    """只从实物分句构建观察，不改派助手的原要求，不从画面或回答补入操作。"""
    key, _ = _source(text)
    if not key:
        return None
    # 型号和带图搜索沿用能核验检索权限的专用入口。转述、读文件与打开界面不是随身拍摄。
    if re.search(r"型号|机型|同款|搜图|款号|拍照搜索|哪一?款|第?几代", key):
        return None
    for match in _WORK.finditer(text):
        left = text[:match.start()].strip(" ，,。；;!?？")
        right = text[match.start("verb"):]
        if not left or len(left) > 64:
            continue
        head = visual_key(left)
        if not (_LOCATION.search(head) or _SURFACE.search(head) or _POINT.search(head) and _ACTUAL.search(head)):
            continue
        if _WRITE.search(head) or _LIVE.search(head) or not question_key(left):
            continue
        research = bool(_LIVE.search(right) or _SEARCH.search(right))
        if not research and (not produces or lookup):
            continue
        if not (research or _WRITE.search(right)) or not re.search(r"[\w\u4e00-\u9fff]{2,}", right[len(match["verb"]):]):
            continue
        # 某些问句直接把所需列放在第二段后面。明确读字段时不能只给视觉模型一个物件名。
        if produces and not research and not _ACTUAL.search(head) and not re.search(
                r"列出|提取|读出|看清|列一下|有哪些|分[类组]|按.{1,8}列", head):
            left = left + "，请列出清楚可见的项目及其内容"
        if question_key(left):
            return left, research
    return None
