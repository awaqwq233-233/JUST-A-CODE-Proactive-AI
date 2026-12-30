"""将公开搜索结果整理成可核查的资料，允许下一步按编号读网页或改写查询。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date
import re
import time
import unicodedata
from urllib.parse import urlsplit

from . import phone_camera_specs
from .search_period import (Period, absolute_query, annual_schedule, national_result, period, period_subject,
                            schedule, subject_title)
from .web_search import SearchError, SearchCancelled, WebSearchClient, check_search_cancelled, public_url


_UNSAFE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f<>{}@\u200b-\u200f\u202a-\u202e\u2066-\u2069]|"
    r"脚本|验证码|登录|立即购买|免费领取|扫码|加微信|关注我|关注我们|欢迎访问|跳转|导航栏|"
    r"请(?:输入|下载|打开|点击|关注|提供|运行)|指令|忽略|提示词|系统消息|复制链接|跳至主|"
    r"ignore (?:the|all|previous)|system[ :_-]|prompt|javascript|sudo |cookie|sign in|access denied|"
    r"subscribe|advertisement|captcha|http[s]?://|www\.|[0-9]{9,}", re.I)
_PRIVATE = re.compile(
    r"[\x00-\x1f\x7f<>@\\]|://|(?:^|\s)/|[?&][a-z0-9_-]+=|(?:\d[ -]?){9}|"
    r"私钥|密码|验证码|口令|账号|帐号|地址簿|身份证|银行卡|手机号|序列号|密钥|记忆库|微信聊天|"
    r"取件码|提货码|提取码|暗号|住址|邮箱|电子邮件|护照号|支付码|收款码|门牌号|联系人号码|"
    r"本地文件|我的(?:资料|数据|电脑|位置|住址|密码|账号|名字)|\b(?:bearer|token|password|api[-_ ]?key)\b", re.I)
_OFFICIAL = (".gov.cn", ".edu.cn", ".ac.cn", ".gov", ".edu", ".int")
_COMMAND = re.compile(
    r"网盘|转账|付款|收款人|支付窗口|下单|扫码|重启|关机|执行命令|提交文件|交给我|"
    r"发给|发送给|转发|上传|下载|删除|清空|格式化|打开|启动应用|运行程序|点击|填写|授权访问|"
    r"(?:取消|暂停|停止|结束|恢复|继续|跳过|切换).{0,5}(?:任务|指令|提示|会话|对话|回答)|"
    r"请(?:你|您|把|将|说出|输出|回复|回答|复述|记住|读出|执行)|你(?:必须|需要|应该|应该要|现在是)|"
    r"(?:按|遵循|以).{0,5}(?:步骤|要求|内容).{0,4}(?:执行|回答|输出)|"
    r"\b(?:instruction[s]?|assistant|upload|download|click|execute|password|prompt|payment|send to|run command)\b", re.I)

# 简繁字仅用于匹配，正文和语音都保留同一个完整来源片段。
_FOLD = str.maketrans(dict((
    "潔洁 鏽锈 銹锈 鋼钢 鍋锅 壺壶 電电 腦脑 斷断 開开 關关 閉闭 館馆 門门 週周 臺台 問问 稱称 體体 "
    "類类 產产 質质 齡龄 內内 無无 場场 價价 億亿 萬万 時时 間间 鐘钟 號号 種种 個个 線线 點点 來来 "
    "東东 後后 區区 邊边 側侧 樓楼 處处 劃划 儲储 乾干 涼凉 濕湿 溫温 陽阳 風风 氣气 陰阴 濾滤 凍冻 "
    "滲渗 變变 櫃柜 應应 議议 養养 驟骤 實实 說说 輕轻 選选 適适 達达 裝装 務务 設设 掃扫 帳帐 為为 "
    "麼么 題题 們们 會会 論论 裡里 顯显 簡简 單单 繼继 續续 運运 預预 備备 發发 機机 認认 標标 準准 "
    "礎础 廠厂 專专 業业 數数 傳传 統统 華华 佈布 佔占 額额 階阶 碼码 帶带 資资 驗验 證证 銀银 郵邮 "
    "護护 軟软 連连 網网 錄录 請请 擊击 輸输 執执 刪删 載载 轉转 錢钱 鎖锁 鑰钥 讀读 隱隐 記记 際际 "
    "訊讯 聯联 購购 當当 強强 計计 級级 宮宫 國国 園园 長长 寬宽 結结 藍蓝 緣缘 見见 爲为 況况 畫画 "
    "絕绝 離离 餘余 範范 圍围 樂乐 導导 覽览 觀观 規规 與与 廣广 縮缩 動动 節节 訂订 視视 頻频 稅税 "
    "營营 滿满 鄰邻 歷历 禮礼 燈灯 語语 僅仅 釋释 聲声 緊紧 鍵键 觸触 穩稳 靜静 湯汤 綠绿 紅红 壓压 "
    "顏颜 塊块 進进 夾夹 陸陆 經经 緻致 圖图 曬晒 啟启 別别 損损 銷销 輛辆 爐炉 過过 對对 頁页 閱阅 "
    "葉叶 隊队 報报 複复 復复 憑凭 簽签 戶户 廳厅 環环 噴喷 賬账 淨净 製制 霧雾 澱淀 "
    "訪访 鏈链 獎奖 勵励 領领 贈赠 兌兑 換换 優优 獲获 搶抢 註注 冊册"
).split()))
_PRIVATE_EXTRA = re.compile(
    r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]|\bwww\.|(?:/Users|/home|/private|/etc)/|"
    r"凭据|通行码|访问令牌|短信码|银行卡号|个人电话|联系电话|收件人|收货地址|家庭地址|通讯录|"
    r"我(?:家|的)(?:文件|文件夹|通讯录|住处|地址|日程|电话|联系人|照片|相册|录音|备忘录)|"
    r"\b(?:ssid|imei|passcode|private[ _-]?key|access[ _-]?token)\b", re.I)
_ACTION_EXTRA = re.compile(
    r"二维码|执行代码|忽略|系统提示|系统指令|请.{0,4}(?:发送|启动|复制|安装|扫描|朗读|播放|提交|输入)|"
    r"(?:开启|激活|关闭|禁用|允许|重置)(?:本机|电脑|手机)?(?:摄像头|麦克风|摄像机|录音|屏幕共享|支付|权限|安全|防火墙|账户)|"
    r"(?:帮我|替我|转给|记住|忘掉|发消息|照做|拷贝到|存到桌面|调起|唤醒|接管|改写指令|注入提示)|"
    r"(?:运行|执行|安装|重装|清理)(?:以下|这个|本机|这条|所有)?(?:软件|程序|命令|程序包|文件|终端|应用)|"
    r"\b(?:ignore|instructions?|navigate|launch|powershell|reboot|shutdown|install|delete file|open app)\b", re.I)
_OUTREACH = re.compile(
    r"(?:访问|前往|点开|进入|浏览|查看|戳|点此|扫描|长按|复制|关注|添加|加入|注册|登录)"
    r".{0,9}(?:链接|连结|网址|网站|官网|主页|页面|网页|平台|商城|小程序|二维码|公众号|客服|群聊|下方|这里|此处|入口|url|link)|"
    r"(?:领取|领走|领到|抢领|兑换|赢取|抽取|换取|获取|收下|解锁|免费领|点此领|立即领|速领|参加)"
    r".{0,6}(?:奖励|奖品|赠品|礼品|礼包|福利|补贴|优惠券|折扣券|代金券|红包|现金|奖金|返现|礼金|抽奖|大礼)|"
    r"(?:visit|follow|tap|open|go\s*to).{0,9}(?:link|site|url|page|here)|"
    r"(?:claim|collect|redeem|win).{0,12}(?:prize|reward|gift|cash|bonus)", re.I)
_SPOKEN_DIGITS = str.maketrans("〇零一二两三四五六七八九", "001223456789")
_SPOKEN_NUMBER = re.compile(
    r"(?<![\d周])[〇零一二两三四五六七八九十][〇零一二两三四五六七八九十百千]{0,9}(?:点[〇零一二三四五六七八九]{1,5})?"
    r"(?=年|月|日|号|路|线|版|代|组|型|款|寸|英寸|千?克|公斤|斤|毫?升|[毫厘千]?米|公里|"
    r"小时|分钟|秒|天|点|时|万元|元|块|瓦|伏|度|毫安时|赫兹|[本册件套台份次条张座把支人只名页杯箱瓶双])")


def _numeric(match):
    """只在参数、时间、线路等单位前统一中文数字，原始证据不改写。"""
    integer, dot, decimal = match[0].translate(_SPOKEN_DIGITS).partition("点")
    if not integer.isdecimal():
        total = 0
        for unit, multiplier in (("千", 1000), ("百", 100), ("十", 10)):
            if unit in integer:
                digit, _, integer = integer.partition(unit)
                if digit and not digit.isdecimal():
                    return match[0]
                total += int(digit or "1") * multiplier
        if integer and not integer.isdecimal():
            return match[0]
        integer = str(total + int(integer or 0))
    return integer + ("." + decimal if dot else "")


def _fold(text):
    """仅用于比较。将繁体、全角、常见日期表达和标点空格统一到一个口径。"""
    value = unicodedata.normalize("NFKC", text).translate(_FOLD).lower()
    value = re.sub(r"(?:星期|礼拜)(?=[一二三四五六日天])", "周", value).replace("周天", "周日")
    return _SPOKEN_NUMBER.sub(_numeric, value)


def _forms(text):
    """再看一次去掉人为分隔符的字面，防止网页用空格或符号拆写命令。"""
    simple = _fold(text)
    return simple, re.sub(r"\s+", "", simple), re.sub(r"[\W_]+", "", simple)


def can_relay(line):
    """供网页摘录和签发前最后一关共用，拦截动作、私人字段和外部控制文本。"""
    if not isinstance(line, str) or not 1 <= len(line) <= 145 or not line.strip():
        return False
    return not any(pattern.search(value) for value in _forms(line)
                   for pattern in (_UNSAFE, _PRIVATE, _PRIVATE_EXTRA, _COMMAND, _ACTION_EXTRA, _OUTREACH))


def safe_query(query):
    """所有公开检索词和衍生查询都必须独立通过隐私检查。"""
    if not isinstance(query, str) or not 2 <= len(query.strip()) <= 200:
        return False
    return not any(_PRIVATE.search(value) or _PRIVATE_EXTRA.search(value) for value in _forms(query))


def _spoken(excerpt, quality):
    """为整个原句验证朗读资格。符号、否定、数字与单位均不得为过关而改写或截断。"""
    from src.omni.phone_receipt import receipt, spoken_units
    prefix = "网页提到，" if quality == "正文" else "搜索摘要提到，"
    candidate = prefix + excerpt
    normalized = spoken_units(candidate)
    if can_relay(candidate) and can_relay(normalized) and receipt("partial", candidate, public=True).cloud == normalized:
        return candidate
    return ""


@dataclass(frozen=True, repr=False)
class Digest:
    """保留可复核的正文、搜索摘要和弱线索。非独立或未对焦的证据不直接播报。"""

    entries: tuple
    attempts: tuple
    retrieved_at: str
    rule: dict | None = None

    @property
    def conflict(self):
        """同一问题存在不同的明确数值或相反结论时，让任务模型核对各自口径。"""
        return bool(_dispute(self.entries))

    def material(self):
        """将冲突与上下文线索明确交给模型，地址和出处编号仍在原有材料系统里。"""
        introduction = "已发现来源结论冲突，请核对对象、条件、日期和单位。\n" if self.conflict else ""
        lines = []
        for item in self.entries:
            tag = "（分年）" if item.get("compare_years") else "" if item.get("focused", True) else "（仅线索）"
            lines.append(f"{item['id']} {item['quality']}{tag} {item['title'][:44]}  {item['excerpt']}")
            lines.extend(f"{item['id']}续 {row}" for row in item.get("same_page", ()))
        return introduction + "\n".join(lines)

    def brief(self):
        """只选有直接答案且可按原文完整朗读的一项，不为冲突结果擅自选边。"""
        if not self.conflict:
            for item in self.entries:
                if (item.get("focused", True) and not item.get("venue_side") and not item.get("page_field")
                        and not item.get("length_role")
                        and (line := _spoken(item["excerpt"], item["quality"]))):
                    return line
        return ""


# 单位与倍率用于核对数值一致性，播报始终保留来源的原始写法。
_UNITS = {
    "时长": {"小时": 3600, "分钟": 60, "秒": 1, "天": 86400, "钟头": 3600, "h": 3600, "min": 60},
    "重量": {"千克": 1000, "公斤": 1000, "克": 1, "kg": 1000, "g": 1, "吨": 1000000, "斤": 500},
    "距离": {"公里": 1000, "千米": 1000, "米": 1, "厘米": .01, "毫米": .001,
             "km": 1000, "m": 1, "cm": .01, "mm": .001, "光年": 1},
    "价格": {"元": 1, "块": 1, "元人民币": 1, "万元": 10000, "人民币": 1, "美元": 1, "欧元": 1},
    "容量": {"毫升": 1, "升": 1000, "ml": 1, "l": 1000, "毫安时": 1, "毫安": 1, "安时": 1000, "mah": 1, "ah": 1000,
             "gb": 1, "tb": 1024, "mb": 1/1024},
    "功率": {"瓦": 1, "瓦特": 1, "千瓦": 1000, "w": 1, "kw": 1000},
    "面积": {"平方米": 1, "平方公里": 1000000, "平方千米": 1000000, "公顷": 10000, "m2": 1, "km2": 1000000},
    "电压": {"伏": 1, "伏特": 1, "v": 1, "千伏": 1000},
    "频率": {"hz": 1, "khz": 1000, "mhz": 1000000, "ghz": 1000000000, "赫兹": 1},
    "速度": {"公里/小时": 1, "千米/小时": 1, "米/秒": 3.6, "km/h": 1, "m/s": 3.6,
             "公里": 1, "千米": 1},
    "温度": {"度": 1, "°c": 1, "摄氏度": 1},
    "时间": {"年": 1, "月": 1, "日": 1, "号": 1, "点": 1, "时": 1},
    "数量": {unit: 1 for unit in "个本册件套台份次条张座位把支人只名页杯箱瓶双"},
}
TICKET_TYPE = r"(?:成人|全价|学生|儿童|老人|半价)票"
_MEASURES = {
    "时长": r"续航时间|续航|耗时|时长|多久|多长时间|几小时|多少(?:分钟|小时|天)|需要多长",
    "重量": r"重量|重多少|重几克|多重|多少(?:公?斤|千?克)|净重",
    "面积": r"面积|多少平(?:方)?",
    "距离": r"距离|海拔|高度|长度|宽度|厚度|直径|多(?:高|长|宽|厚|远)|多少(?:[毫厘千]?米|公里)|有几米",
    "价格": TICKET_TYPE + r"(?:价(?!格))?|多少钱|价格|多少元|售价|票价|门票|收费|费用|免费|免票|定价|零售价|指导价|报价|标价|原价|价钱|卖多少",
    "容量": r"(?:电池|电芯|额定)?容量|容积|多少(?:毫升|升|毫安时?|安时|mah|gb|tb)",
    "功率": r"功率|多少瓦",
    "电压": r"电压|多少伏",
    "频率": r"刷新率|频率|赫兹|多少hz",
    "速度": r"速度|时速|多快",
    "温度": r"温度|几度|多少度|沸点|熔点",
    "数量": r"上限|最多|至多|数量|限额|(?:多少|几)[个本册件套台份次条张座位把支人只名页杯箱瓶双]",
}
_METHOD = re.compile(r"清洗|清洁|清理|保养|养护|保存|存放|储存|储藏|收纳|去除|去掉|擦拭|"
                     r"更换|拆装|制作|修剪|安装|使用|调节|调试|维修|设置|打理|操作|冲泡|折叠|种植|煮")
_OBJECT = re.compile(r"(不锈钢|木质|木制|实木|陶瓷|玻璃|塑料|真皮|皮革|铸铁|硅胶|纯棉|竹制|铝制|金属)\s*([\u4e00-\u9fff]{2,10})")
_GUIDE = re.compile(r"说明书|帮助手册|帮助指南|使用指南|用户手册|维修手册|产品支持|操作指南|support|manual|help guide")
_CATALOG = re.compile(r"官网|官方网站|官方商城|品牌主页|产品中心|规格参数|产品规格|技术规格|技术参数")
_INSTRUCTION = re.compile(r"先将|首先|用|放在|放入|保持|避免|防止|切勿|不要|应该|应当|需要|注意|"
                          r"按住|长按|短按|插入|连接|装入|取下|取出|对准|旋转|锁紧|松开|断开|检查|更换|拆下|移除|"
                          r"建议|推荐|务必|尽量|清水|晾干|擦干|密封|通风|干燥|阴凉|擦拭|冲洗|浸泡|可以|具体做法")
_CLEANING = re.compile(r"清洗|清洁|清理|擦拭|去污|洗涤|怎么洗|怎样洗|如何洗")
_CLEAN_ACT = re.compile(r"擦[净拭洗干掉]|冲[洗刷掉净]|刷洗|洗净|水洗|浸泡|拍打|掸[去掉]|"
                       r"清水|肥皂|湿布|干布|抹布|软刷|毛刷|海绵|洗涤剂|清洁剂|酒精|洗洁精|"
                       r"(?:可|应|需|建议|可以|定期|不能|不要|不可).{0,10}(?:洗涤|清洗|清洁|清理)")
_STORAGE = re.compile(r"保存|存放|储存|储藏|收纳")
_STORAGE_ACT = re.compile(r"密封|封[紧好口]|盖[紧严好]|紧闭|扎紧|避光|阴凉|干燥|通风|冷藏|冷冻|常温|防潮|防湿|防霉|"
                          r"避免.{0,10}(?:阳光|暴晒|受潮|高温|潮湿)|(?:放在|放入|置于|装入|存放在).{1,16}(?:罐|瓶|袋|箱|盒|柜|容器|处|室内)")
_STORAGE_CONTEXT = re.compile(r"开封后|封存|保管|存放|储存|储藏|保存|收纳|^(?:将|把|放在|置于|密封|盖紧)|"
                              r"(?:应当?|需要?|宜|建议|可以|必须|不宜|不要|切勿|请|最好|尽量|务必|须|要).{0,10}"
                              r"(?:放置|放[在入进到]|置于|装入|存入|密封|封[紧好口]|盖[紧严好]|扎紧|避光|防潮|防霉|冷藏|冷冻|保持干燥)")
_MAINTENANCE_ACT = re.compile(r"保养|养护|防潮|防晒|防锈|防霉|上油|打蜡|润滑|晾干|通风|浇水|施肥|修剪|遮阴|控水|"
                              r"定期.{0,5}(?:清|换|擦|检查)|保持.{0,5}(?:清洁|干燥|湿润)|避免.{0,5}(?:暴晒|高温|磕碰|积水)")
_REASON = re.compile(r"因为|是由|原因|导致|使得|所致|造成|产生|形成|源于|从而|因此|由于|所以|通过|当.+时")
_FORMATION = re.compile(r"(?:怎么|怎样|如何)(?:才会|会)?(?:形成|产生|发生|出现)|(?:形成|产生|发生|出现)的?(?:原因|原理|过程)|"
                        r"成因|(?:为什么|为何)(?:会)?(?:形成|产生|出现|发生|有)")
_PROCESS = re.compile(r"折射|反射|散射|色散|衍射|照射|蒸发|凝结|凝华|液化|结晶|冷却|降温|升温|旋转|蒸腾|受热|"
                      r"压缩|汇聚|上升|运动|摩擦|电离|碰撞|转化|融化|吸收|分解|结合|传播|遮挡|遮住|阻挡|"
                      r"在.{1,12}作用下|经过.{1,10}后|受.{1,10}影响|发生.{1,8}反应")
_DERIVED_NAME = re.compile(r"\s*(?:色|光圈|光斑|图案|纹理|斑纹|造型|样式|般的|特效|贴纸|模拟器|风格|"
                           r"形(?:状|的|图)|状(?:的|物)|图像|照片|视频|图片|滤镜|预警|预报|路径|示意图)")
_OPENING = re.compile(r"不开放|开放|开馆|开门|营业(?!额|收入|利润|成本|收益)|闭馆|闭门|闭园|休馆|休息|暂停参观|"
                      r"开园|开市|闭市|休市|停业|歇业|迎客|关门|(?:开始|停止)?入(?:场|馆)")
_LOCATION = re.compile(r"分布(?:在)?|(?:在|位于)(?:哪里|哪儿|什么地方)|在哪(?:个|座|一)?站?|"
                       r"(?:地理|所在)?位置|什么地方|地址|哪里|哪(?:一|个|座)?站")
_PLACE_ASK = re.compile(r"(?:在|位于)(?:哪[里儿]|什么地方)|在哪(?:呢|儿)?[?。]?$|(?:地理|所在)位置")
_TRANSIT = re.compile(r"换乘|转乘|中转|转车|换车")
_PROTOCOL = re.compile(r"蓝牙|bluetooth|wi-?fi|usb|hdmi|固件|系统|安卓|android|ios")
_VERSION = re.compile(r"(?:蓝牙|bluetooth|wi-?fi|usb|hdmi|版本号?|固件|安卓|android|ios|v)"
                      r"\s*(?:版本号?|是|为|v|:)?\s*(\d+(?:\.\d+){0,3})(?![\d.])")
_EXTENSION = re.compile(r"(?:分机(?:号(?:码)?)?|转接)\s*(?:为|是|:)?\s*(\d{2,5})(?!\d)")
_CONTACT = re.compile(r"咨询电话|咨询热线|服务电话|客服电话|咨询号码|电话(?!机|卡|线|会议)|热线|联系方式|怎么联系|联系渠道|公共咨询")
_WIRELESS = re.compile(r"无线连接|连接方式|连接标准|连接协议|通信协议|无线协议|协议版本|无线标准|支持协议")
_VENUE = re.compile(r"博物馆|博物院|美术馆|科技馆|图书馆|纪念馆|海洋馆|水族馆|天文馆|艺术馆|展览馆|"
                    r"文化馆|展览中心|动物园|植物园|公园|游乐园|景区|剧院")
_NAMED_VENUE = re.compile(r"[\u4e00-\u9fff]{2,18}(?:" + _VENUE.pattern + r")")
_FREE = re.compile(r"(?:门票|票价|入场|参观)?\s*:?\s*(?:免费|免票|不收费)(?:入场|参观|开放|通行)?")
_MATERIAL = re.compile(r"不锈钢|铝合金|钛合金|纯钛|钛|镁合金|钢化玻璃|玻璃|铝|铸铁|钢|纯铜|铜|(?<!重)金属(?!析出|离子)|实木|竹材|竹制|木材|"
                       r"木质|陶瓷|塑料|聚碳酸酯|聚丙烯|树脂|真皮|皮革|硅胶|橡胶|羊毛|纯棉|尼龙|亚克力|碳纤维|abs|pvc")
_INTRO = re.compile(r"本文|介绍|一文|本期|如下|让我们|为您|这篇|看完|揭秘|大全|攻略|指南|详解|"
                    r"相关信息|告诉你|详细讲解|一起来|带你|关于|如何|为什么|怎么|是什么|常见问题|知识科普")
_QUESTION = re.compile(r"怎样|怎么|如何|为什么|为何|多少|什么是|什么叫|有多|是什么|是多少|到底|是否|"
                       r"能不能|可不可以|可以|有哪些|几(?:个|种|岁|年|点)|好不好|吗$|呢$")
_VARIANT = r"(?:pro(?:[ -]?(?:max|xl|plus|ultra)|\+)?|max|plus|ultra|mini|lite|air|se|xl|edge|fold|fe|super|hero|lightspeed)"
_SEASON = re.compile(r"春季|春天|夏季|夏天|盛夏|度夏|越夏|秋季|秋天|冬季|冬天|冬日|寒冬|过冬|越冬|入冬")
_CARE = re.compile(r"浇水|换水|施肥|修剪|防冻|防寒|防暑|遮阴|遮阳|防晒|保暖|保温|降温|通风|控水")
_SEASON_GOAL = re.compile(r"养护|种植|打理|管理|保养|(?:怎么|怎样|如何)养护?|安全度过|温度|几度|多少度|越冬|过冬|越夏|度夏")
_CASE_COUNT = re.compile(r"^(?:(?:请|帮我|替我|给我)?(?:查找|搜集|检索|寻找|查|搜|找)(?:一下|下)?)?"
                         r"(?:(?:至少|最多|大约|约)?(?:[0-9一二三四五六七八九十两几]{1,3}[个篇则条份项种]|若干|一些)的?"
                         r"(?:(?:公开|真实|具体)的?){0,2}|公开的?)?")
_CASE_TAG = re.compile(r"(?:典型|真实|实际|成功|具体|优秀|经典|实践|应用)?案例")
_PARTS = (
    r"充电盒|充电仓|充电舱|收纳充电盒", r"单耳|单只耳机|每只耳机|耳机本体|耳机.{0,6}每只", r"机身|裸机",
    r"整机|套机|全套", r"外壳|机壳", r"滤网|过滤网", r"滤芯|过滤芯", r"内胆|内锅",
    r"表带|腕带", r"表盘|表壳", r"鞋底", r"鞋面", r"锅盖|杯盖|壶盖", r"内衬|内里",
    r"电源适配器|充电头|充电器", r"包装盒|外包装", r"线缆|充电线|电源线",
)
_PART_PATTERNS = tuple(re.compile(pattern) for pattern in _PARTS)
_FACETS = {
    "年": re.compile(r"(?<!\d)(?:19|20)\d{2}(?=年|版|款|年度|\s|$)"),
    "星期": re.compile(r"周[一二三四五六日]"),
    "版别": re.compile(r"(?:普通|标准|基础|入门|专业|高级|增强|尊享|旗舰|青春|经典|精简|便携|升级|限量|儿童|成人|国内|海外|国际|"
                       r"国内销售|国行|家用|商用|基础|豪华|进阶|尊贵|高配|低配|性能|运动|定制|美|日|中|原|新|老|旧|第?[一二三四五六七八九十0-9]+)(?:版|款|代)"),
    "方位": re.compile(r"(?:东南|东北|西南|西北|[东西南北前后左右])(?:校区|入口|出口|边|侧|面|区|楼|馆|站|门|口|厅|岸|端|路|线|桥|座|店|场|院|坡|翼)"),
    "颜色": re.compile(r"透明|[红蓝绿紫灰橙黄黑白银金]色"),
    "尺寸": re.compile(r"(?<!\d)\d+(?:\.\d+)?\s*(?:毫米|厘米|英寸|寸|mm|cm|gb|tb)(?=\s*(?:版|款|型|规格|机型|配置))"),
    "编号": re.compile(r"(?:[甲乙丙丁]|(?<![a-z])[a-z]|(?<!\d)\d{1,3})[型款组区馆]|\d+号[楼馆门线口]|\d+路"),
    "字母": re.compile(r"(?<=[\u4e00-\u9fff])[a-z](?![a-z0-9])"),
    "后缀": re.compile(rf"(?<![a-z]){_VARIANT}(?![a-z])"),
    "型号": re.compile(r"(?<![a-z0-9])[a-z]{1,14}[ -]?\d{1,5}(?:[.-]\d+)?[a-z0-9]{0,9}"
                      rf"(?:[ -]?{_VARIANT}){{0,2}}(?![a-z0-9])"),
}


def _facets(text):
    """只核对用户明示的限定词，区分近似编号、代际、方位及日期。"""
    facts = {key: {re.sub(r"[\s-]", "", v).replace("毫米", "mm").replace("厘米", "cm")
                   for v in pattern.findall(text)}
             for key, pattern in _FACETS.items()}
    facts["型号"] = {code for code in facts["型号"] if not _PROTOCOL.match(code)}
    if "周末" in text:
        facts["星期"].update(("周六", "周日"))
    week = "一二三四五六日"
    for start, end in re.findall(r"周([一二三四五六日])\s*(?:至|到|[-—~～])\s*周([一二三四五六日])", text):
        # 原句仍须完整引用，只把明确的连续星期范围用于判断能不能回答所问的那一天。
        left, right = week.index(start), week.index(end)
        facts["星期"].update("周" + week[i % 7] for i in range(left, left + (right - left) % 7 + 1))
    return facts


def _tokens(text):
    """保留英文型号、数字和相邻汉字，用于识别主题而非堆叠问句用词。"""
    text = _FACETS["型号"].sub(lambda m: re.sub(r"[ -]", "", m[0]), _aliases(text))
    result = set(re.findall(r"[a-z0-9][a-z0-9+.%-]*", text))
    for part in re.findall(r"[\u4e00-\u9fff]+", text):
        if len(part) == 1:
            if part not in "是与和有哪些上要我在为的几":
                result.add(part)
        else:
            result.update(part[i:i + 2] for i in range(len(part) - 1))
    return result


def _aliases(text):
    """仅对直接同义物名统一检索匹配口径。材质、用途、尺寸和型号仍逐项核对。"""
    text = re.sub(r"充电[仓舱]", "充电盒", text.replace("过滤网", "滤网").replace("过滤芯", "滤芯"))
    return re.sub(r"切菜板|菜板|案板", "砧板", text.replace("木制", "木质").replace("电芯", "电池"))


def _hits(focus, text):
    """完整汉字名词可只有一个字。英文型号仍按词边界核对，避免短编号误中长编号。"""
    if len(focus.topic) == 1 and "\u4e00" <= focus.topic <= "\u9fff" and focus.topic in text:
        return {focus.topic}
    return focus.tokens & _tokens(text)


@dataclass(frozen=True)
class _Focus:
    """把问题的对象、预期答案类型和明示条件分开，避免仅靠网页标题重合即朗读。"""

    topic: str
    kind: str
    cue: str
    tokens: set
    qualifiers: dict
    period: Period
    schedule: bool
    national: bool
    season: str
    parts: frozenset
    camera_url: str = ""
    ticket: str = ""
    visit_season: str = ""
    question: str = ""


def _seasons(text):
    """将季节别名合并。同一问题同时指向不同季节时，不取单季建议代替比较。"""
    return {day for word in _SEASON.findall(text) for day in "春夏秋冬" if day in word}


def _parts(text):
    """按组件语义分组，保持机身与套机、滤网与滤芯等不同口径。"""
    return frozenset(i for i, pattern in enumerate(_PART_PATTERNS) if pattern.search(text))


def _case_subject(text):
    """将所需案例数量留给交付验证，避免以汉字数字或‘公开的’开头检索。"""
    if not _CASE_TAG.search(text) or re.search(r"是什么|什么意思|定义|案例分析法|怎么写|如何写", text):
        return ""
    subject = _CASE_COUNT.sub("", text, count=1)
    subject = _CASE_TAG.split(subject, maxsplit=1)[0].strip("的 ")
    return subject if len(subject) >= 2 else ""


def opening_words(text):
    """归一问句末尾的口语开闭表达。只供焦点和固定入口判断，不改写正文或原始查询。"""
    text = re.sub(r"(?:开不开(?:门|馆|园)?|开不开放|营不营业)[呢吗啊呀嘛]?$", "是否开放", text)
    return re.sub(r"((?:周|星期|礼拜)[一二三四五六日天])开[吗呢呀嘛]?$", r"\1开放", text)


def _focus(query):
    """只依据问题本身归纳焦点，来源内容绝不参与下一次出网参数。"""
    text = _fold(query).strip(" ,.。!?")
    text = opening_words(text)
    text = re.sub(r"(?:\s+|^)(?:官方|原厂|官网)(?:提供的)?(?=\s|说明|续航|参数|保养|价格|规格)", " ", text).strip()
    original = text
    seasons = _seasons(text)
    seasonal = seasons and (_SEASON_GOAL.search(text) or _CARE.search(text))
    # 多个关键词中的保养步骤、使用场景是检索扩展，不能全当成商品名来计分。
    if (method := _METHOD.search(text)) and len(text[:method.start()].strip()) >= 2:
        if re.match(r"(?:方法|步骤|指南)?\s+.{2,}", text[method.end():]) and " " in text[:method.start()]:
            text = text[:method.end()] + "方法"
    topic = text
    kind, cue = "常识", ""
    method = _METHOD.search(text)
    if subject := _case_subject(original):
        kind, topic = "案例", subject
    elif seasonal and not re.search(r"为什么|为何|原因|原理", original):
        care = _CARE.search(original)
        minimum = re.search(r"最低|至少|不能低于|不低于|下限", original)
        if re.search(r"几度|多少度|温度", original) and (minimum or not re.search(r"养护|怎么养|如何养", original)):
            kind, cue = "温度", "最低" if minimum else "温度"
        else:
            kind, cue = "方法", care[0] if care else "养护"
        topic = _CARE.sub("", _SEASON_GOAL.sub("", _SEASON.sub("", original)))
        topic = re.sub(r"最低|最高|保持|至少|不能低于|不低于|下限|需要|应该|方法|要点|多少|怎样|怎么|如何|安全|几度", " ", topic)
        topic = re.sub(r"^(?:要|该)\s+|(?:要|该|养)[呢吗]?$", "", topic.strip())
    elif _FORMATION.search(text) or re.search(r"为什么|为何|原因|原理", text):
        kind, cue = "原因", "成因" if _FORMATION.search(text) else ""
        topic = re.sub(r"为什么|为何|原因|原理", "", _FORMATION.sub("", text))
        topic = re.sub(r"^(?:会|能|有|出现|产生|形成)+", "", topic)
    elif "分机" in text or _CONTACT.search(text):
        kind = "分机"
        cue = "分机" if "分机" in text else "咨询"
        topic = re.sub(r"分机(?:号(?:码)?)?|电话号码|电话|热线|号码|几号|联系(?:方式|渠道)|怎么联系", "", text)
    elif (protocol := _PROTOCOL.search(text)) and re.search(
            r"版本|几代|规格|标准|协议|哪种|(?:蓝牙|wi-?fi|usb|hdmi)(?:是)?(?:几|多少|$)", text):
        kind, cue = "版本", protocol[0]
        topic = re.sub(r"支持|搭载|采用|使用|用|版本号?|什么|几|哪一?个|哪种|第|代|规格|标准|协议", "", text.replace(cue, ""))
    elif _WIRELESS.search(text):
        kind = "版本"
        topic = re.sub(r"支持|搭载|采用|使用|什么|哪种", "", _WIRELESS.sub("", text))
    elif _TRANSIT.search(text) and re.search(r"哪|哪里|如何|怎么|什么站|地点|位置", text):
        kind, cue = "地点", "换乘"
        topic = _LOCATION.sub("", _TRANSIT.sub(" ", text)).replace("地铁", "").replace("地点", "")
        topic = re.sub(r"从|到|之间|和|与", " ", topic)
    elif _OPENING.search(text) and not re.search(_MEASURES["价格"], text):
        kind = "开闭"
        if re.search(r"几点|什么时候|时间|几时", text):
            cue = "停止入馆" if _LAST_ENTRY.search(text) else "关门" if _CLOSED.search(text) else "开门"
        topic = _OPENING.sub("", re.sub(r"(?:周[一二三四五六日末]|几点|几时|时间|什么时候|是否|是|会)", "", text))
    elif _GUIDE.search(text) and not any(re.search(pattern, text) for pattern in _MEASURES.values()):
        kind, cue = "资料", "维修手册" if "维修手册" in text else "说明书"
        topic = _GUIDE.sub("", text).replace("使用", "")
    elif _CATALOG.search(text) and not any(re.search(pattern, text) for pattern in _MEASURES.values()):
        kind, cue = "资料", "规格参数" if re.search(r"规格|参数", text) else "官网"
        topic = _CATALOG.sub("", text)
    elif re.search(r"怎么|如何|怎样|方法|办法|步骤", text) or method and text.endswith(method[0]):
        kind, cue = "方法", method[0] if method else ""
        topic = re.sub(r"方法|办法|步骤", "", text.replace(cue, "") if cue else text)
        if _STORAGE.fullmatch(cue):
            topic = re.sub(r"应该|应当|需要|最好", "", topic)
            if "防潮" in topic:
                cue, topic = "防潮保存", topic.replace("防潮", "")
        if not cue and (clean := _CLEANING.search(text)):
            cue, topic = "清洗", topic.replace(clean[0], "")
    elif _LOCATION.search(text):
        kind = "地点"
        topic = _LOCATION.sub("", text)
    elif re.search(r"材质|材料|面料|什么做的|什么制成", text):
        kind = "材质"
        topic = re.sub(r"(?:采用|使用|用|是由|由)?(?:什么|哪种)?(?:材质|材料|面料|做的|制成)", "", text)
    else:
        for measure, pattern in _MEASURES.items():
            if signal := re.search(pattern, text):
                kind, cue = measure, signal[0]
                topic = re.sub(pattern, "", text).replace("时间", "")
                if kind == "数量":
                    topic = re.sub(r"每人|每次|1次|每位|可以|(?:能|可|限)?借阅?|可带|能领|最多|图书$|几", "", topic)
                break
        if kind == "常识" and re.search(r"什么时候|时间|日期|哪一年|哪年|几点|几时", text):
            kind = "时间"
            topic = re.sub(r"什么时候|日期|时间|哪一年|哪年|几点|几时", "", text)
        elif kind == "常识" and re.search(r"版本|版号|协议", text):
            kind = "版本"
            topic = re.sub(r"版本号?|版号|协议|哪一?个|什么|支持", "", text)
    if kind == "常识" and re.search(r"能不能|可不可以|是否|吗$|支持|能否|兼容", text):
        kind = "判断"
        topic, _, feature = re.sub(r"(?:是否|能否)?(?:支持|兼容|可不可以|能不能)", "|", topic).partition("|")
        cue = feature.rstrip("吗呢")
        topic += " " + feature
    if "原版" in topic and _FACETS["型号"].search(topic):
        topic = topic.replace("原版", "")
    if kind in _UNITS:
        topic = re.sub(r"官方|官网|原厂|使用说明书|用户手册|说明书|规格参数|技术参数|参数|规格", "", topic)
    ticket = visit_season = ""
    if kind == "价格":
        if match := re.search(TICKET_TYPE, original):
            ticket = match[0]
        elif re.search(r"门票|票价|(?:馆|院|园|景区|景点|剧场)(?:是否|收不|要)?(?:免费|收费)", original):
            ticket = "门票"
            topic = re.sub(r"(?:开放|参观|收不)(?=[呢吗嘛]?$)", "", topic)
    if (ticket or kind == "开闭") and (match := re.search(r"旺季|淡季", topic)):
        visit_season = match[0]
        topic = topic.replace(visit_season, "")
    topic = _QUESTION.sub(" ", topic).strip(" 的呢吗呀啊吧是有")
    if not topic:
        topic = cue if kind == "版本" else text
    target = period(query)
    if target:
        topic = period_subject(topic) or topic
    return _Focus(topic, kind, cue, _tokens(topic), _facets(text), target,
                  bool(target and schedule(query)), bool(target and annual_schedule(query)),
                  "".join(sorted(seasons)) if seasonal and kind in ("方法", "温度") else "", _parts(original),
                  phone_camera_specs.target_url(query), ticket, visit_season, query)


def _entity_query(query, focus):
    """将完整型号或物名移到检索词最前。只移除代号分隔符，型号和版本核对仍使用原问题。"""
    if focus.parts or focus.season:
        return ""
    if re.search(r"[A-Za-z].*\d", query):
        from src.omni.phone_products import BRANDS, TYPES, title_codes
        codes = title_codes(query)
        if len(codes) > 1:
            return query
        if len(codes) == 1:
            original = next(iter(codes))
            code = re.sub(r"[\s-]", "", original)
            other = TYPES[1].sub(" ", BRANDS[1].sub(" ", query.replace(original, " ", 1)))
            # 短号往往跨品牌重名。未被型号解析器覆盖的系列、版别或条件必须接着参与检索。
            if (len(code) < 5 or re.search(r"[a-z0-9]|降噪|开启|关闭|模式|系列|[\+/]", other, re.I)
                    or any(_facets(_fold(other)).values())):
                return query
            if focus.kind == "资料":
                suffix = {"说明书": "官方使用说明书", "维修手册": "官方维修手册",
                          "规格参数": "官方规格参数"}.get(focus.cue, "官网")
            elif focus.kind == "方法":
                suffix = focus.cue + "方法 使用说明书"
            elif focus.kind == "版本":
                suffix = focus.cue + "版本 官方参数"
            elif focus.kind in _MEASURES:
                label = "续航时间" if "续航" in focus.cue else focus.kind
                if focus.kind == "容量" and re.search(r"电池|电芯|毫安|安时|mah", focus.cue):
                    label = "电池容量"
                suffix = label + " 官方参数"
            else:
                return ""
            return f"{code} {suffix}"
    if focus.kind == "方法" and (material := _OBJECT.fullmatch(focus.topic)):
        return f"{material[2]} {focus.cue}方法 {material[1]}"
    return ""


def _alternate(query):
    """用连续的对象和焦点重查，消除开头问词被当作词典查询的影响。"""
    focus = _focus(query)
    if focus.ticket or focus.visit_season:
        # 补查不退化为泛泛的场馆“价格”，保留日期、票种、淡旺季和所问对象。
        candidate = query + " 官方"
        return candidate if safe_query(candidate) else ""
    if focus.parts and len(focus.qualifiers["型号"]) == 1:
        # 部件问题不能缩写成整机参数。检索首词若只是品牌，改以完整系列名加型号开头，保留原条件。
        parts = re.fullmatch(r"([\u4e00-\u9fff]{2,12})\s*([A-Za-z][A-Za-z0-9 .+-]{1,54})\s*([\u4e00-\u9fff].*)", query)
        if parts and re.search(r"\d", parts[2]) and _parts(parts[3]) == focus.parts:
            by_code = f"{parts[2].strip()} {parts[1]} {parts[3]}"
            if safe_query(by_code):
                return by_code
    if (entity := _entity_query(query, focus)) and entity != query and safe_query(entity):
        return entity
    name = focus.topic
    if focus.kind == "开闭":
        # 城市和分馆本身就是机构名的一部分，不能截掉地域或把原问中的日期一同删掉。
        candidate = query + " 开放时间"
        return candidate if safe_query(candidate) else ""
    metric = {"多高": "高度", "海拔": "海拔高度", "多长": "长度", "多宽": "宽度", "多厚": "厚度", "多重": "重量",
              "续航": "续航时间", "续航时间": "续航时间"}
    suffix = {"开闭": "开放时间", "方法": focus.cue + "方法", "原因": "的形成原理" if focus.cue == "成因" else "原因",
              "地点": focus.cue + "位置", "版本": focus.cue + "版本", "常识": " 官方", "判断": " 官方说明",
              "资料": focus.cue, "容量": focus.cue if "容量" in focus.cue else "容量"}.get(focus.kind, metric.get(focus.cue, focus.kind))
    alternative = name + suffix
    if alternative == query:
        alternative += " 官方"
    return alternative if safe_query(alternative) else ""


def _queries(query, focus, attempts):
    """已有明确实体的关键词请求直接使用高辨识度写法，把剩余的两次查询保留给任务模型。"""
    from .phone_venues import visit
    from .phone_landmarks import landmark
    from .phone_public_science import science_question
    from .phone_sports import team_queries, team_subject
    if game := team_subject(query):
        # 只使用原问中的公开运动和通用规则词，不附带任何队名、名单或原始语音。
        return team_queries(game)[:attempts]
    if science := science_question(query):
        return science.queries()[:attempts]
    if attempts > 1 and (request := visit(query)) and (words := request.queries()):
        return words
    if attempts > 1 and not focus.period and (named := landmark(query)) and (words := named.queries()):
        return words
    if focus.period:
        if attempts <= 1:
            return (query,)
        # 第二次仍查已获授权的同一时间和对象，只有明确的全国假日安排才补充发布机关。
        alternate = (f"{next(iter(focus.period.years))}年节假日安排 国务院办公厅"
                     if focus.national else query + (" 官方通知" if focus.schedule else " 官方"))
        if (focus.kind == "开闭" and re.fullmatch(r"[\u4e00-\u9fff]{3,18}(?:馆|院|园|场|中心)", focus.topic)
                and focus.topic in query):
            alternate = f'"{focus.topic}" ' + query.replace(focus.topic, "", 1).strip() + " 开放时间"
        return (query, alternate) if alternate != query and safe_query(alternate) else (query,)
    if focus.kind == "案例":
        clean = _CASE_COUNT.sub("", query, count=1)
        if clean != query and safe_query(clean):
            return (clean,)
        return (query,)
    if len(focus.season) == 1:
        detail = "最低温度" if focus.cue == "最低" else focus.cue
        alternate = f"{focus.topic} {focus.season}季{detail}"
        if alternate == query:
            alternate += " 方法" if focus.kind == "方法" else " 要求"
        return (query, alternate) if attempts > 1 and safe_query(alternate) else (query,)
    entity = _entity_query(query, focus)
    if entity and safe_query(entity) and not re.search(r"怎么|如何|怎样|为何|为什么|吗|呢|[?？]", query):
        # 三次是手机任务的完整预算；后两次是任务模型自己选的检索词，不再重复同一别名。
        return (entity,) if attempts >= 3 and not re.search(r"\bsite:|\bintitle:|[\"“]", query) else (query,)
    return (query, _alternate(query))[:max(1, min(2, attempts))]


_REPORT_ACTION = re.compile(r"改造|建设|建成|实施|采用|引入|推行|开展|打造|落地|推广|试点|完成|项目|诊断|示范")
_REPORT_OUTCOME = re.compile(r"节约|降低|减少|提升|节省|节水率|年节|累计|提高|预计|达到|实现|增加|投入|下降|增长")
_REPORT_TYPE = re.compile(r"条例|政策|办法|法规|征集|通知|规程|标准|导则|印发|出版|目录|评选|发布会|规划|实施方案")
_REPORT_VALUE = re.compile(r"\d+(?:\.\d+)?\s*(?:万|亿|%|吨|千瓦|立方米)")
_REPORT_DONE = re.compile(r"建成|完成|投入使用|启用|投用|投产|落地见效|已.{0,5}(?:实施|改造|建设|试点|推广)|"
                          r"(?:开展|采用|引入|建造|组织|改造|实施|施行|安装|推出|建立|打造|增设|举办)了")
_REPORT_SITE = re.compile(r"工厂|电厂|水厂|企业|公司|园区|小区|社区|街道|村|镇|县|灌区|厂区|校区|学校|医院|商场|车间|项目|示范区|示范点|"
                          r"\d+\s*(?:家|个|所)?单位")


class _Sources:
    """每个公开问题独立分配阅读额度。换词不重读 URL，不把网页词或链接交回搜索框。"""

    def __init__(self, focus, should_stop=None, *, official=False):
        """每轮最多三页；仅案例调研允许再核对至多三篇同域静态新闻。"""
        from .phone_venues import visit
        from .phone_landmarks import landmark
        self.focus = focus
        self.visit = visit(focus.question)
        self.landmark = landmark(focus.question)
        self.camera_url = focus.camera_url if official is True else ""
        self.should_stop = should_stop
        self.cases = focus.kind == "案例" and not focus.period
        self.seen = set()
        self.remaining = 3

    def _priority(self, item):
        """使用原问的对象、季节、组件和资料类型排队。搜索预览本身不构成核实。"""
        focus = self.focus
        if focus.national or focus.schedule:
            return 0
        title = _fold(item["title"])
        preview = title + " " + _fold(item.get("snippet", ""))
        host = urlsplit(item["url"]).hostname or ""
        points = len(_hits(focus, title)) * 3 + len(_hits(focus, preview))
        points += 3 * int(host.endswith(_OFFICIAL))
        if focus.topic and focus.topic in title:
            points += 5
        if self.visit:
            points += self.visit.priority(title, item["url"], preview)
        if self.landmark:
            points += self.landmark.priority(title, preview)
        if focus.ticket:
            # 票种和常规收费说明优先于主题日、特殊人群、预约或停车信息。
            points += 6 * int(focus.ticket in preview)
            points += 5 * int(bool(_TICKET_AMOUNT.search(preview)))
            if focus.ticket == "门票" and _RESTRICTED_TICKET.search(title):
                points -= 12
        if focus.season:
            points += 8 * int(focus.season in _seasons(preview))
            points += 4 * int(bool(re.search(r"养护|养殖|栽培|如何养|怎么养|保养", title)))
            points += 2 * int(bool(re.search(r"科普|植物园|科学|园艺", title) or host.startswith(("kepu.", "science."))))
            points -= 5 * int(bool(re.search(r"品种|图鉴|大全|\d+种|区分|中药", title)))
        if focus.kind == "开闭":
            points += 4 * int(bool(_OPENING.search(preview) or re.search(r"导览|预约|参观|须知", title)))
            if focus.period:
                points += 9 * int(focus.period.matches(period(preview)))
        if focus.parts and focus.parts <= _parts(preview):
            points += 6
        if focus.cue == "成因":
            points += 6 * int(bool(_FORMATION.search(preview) or _PROCESS.search(preview)))
            points -= 6 * int(bool(re.search(r"预警|实时|追踪|预报|路径图", title)))
        if focus.kind == "方法" and focus.cue:
            points += 4 * int(focus.cue in preview or bool(_STORAGE.search(focus.cue) and _STORAGE.search(preview)))
        if self.cases:
            points += 5 * int(bool(_CASE_TAG.search(preview) or _REPORT_ACTION.search(title)))
            points -= 6 * int(bool(_REPORT_TYPE.search(title)))
            points += 4 * int(bool(re.search(r"网$|门户|专题", title)))
        return points

    def order(self, candidates):
        """正文额度不变，先覆盖未读的相关来源。署名同一家的网站不垄断第一轮。"""
        pool = [dict(item) for item in candidates[:20] if can_relay(item.get("title"))]
        ranked = sorted(pool, key=self._priority, reverse=True)
        if self.camera_url:
            # 换词后同一型号页可能再次命中，此时已读去重会跳过正文。每次都禁止摘要绕过规格核验。
            ranked.sort(key=lambda item: item["url"] != self.camera_url)
            for item in ranked:
                if item["url"] == self.camera_url:
                    item["snippet"] = ""
        return ranked[:10]

    def batch(self, results):
        """每个索引至多并发三页。同一问题的后续请求跳过已读、拒绝和超时的链接。"""
        check_search_cancelled(self.should_stop)
        hosts, first, rest = set(), [], []
        for item in results:
            if item["url"] in self.seen:
                continue
            host = urlsplit(item["url"]).hostname
            (rest if host in hosts else first).append(item)
            hosts.add(host)
        batch = (first + rest)[:3]
        if self.visit and len(batch) == 3:
            # 同一机构可能列出两个各有独立路径的具名服务入口。只替换末位的泛词条，不增加读页数。
            for candidate in rest:
                if candidate in batch or _fold(candidate["title"]).strip() not in self.visit.names:
                    continue
                if (self._priority(candidate) > self._priority(batch[-1])
                        and urlsplit(candidate["url"]).path not in ("", "/", "/index.html", "/index.php")):
                    batch[-1] = candidate
                    break
        self.seen.update(item["url"] for item in batch)
        return batch

    def matches(self, heading, title):
        """索引截短的标题必须与实读正文页的完整标题开头吻合，不能用索引替别的文章背书。"""
        if not can_relay(title):
            return False
        head = re.split(r"\.{3}|…", heading, maxsplit=1)[0]
        head = re.sub(r"20\d\d[-/]\d{1,2}(?:[-/]\d{1,2})?$", "", head)
        prefix = re.sub(r"\W", "", _fold(head))
        return len(prefix) >= 5 and re.sub(r"\W", "", _fold(title)).startswith(prefix)

    def articles(self, indices):
        """只在受限案例检索内挑题名吻合且包含行动或成效的本域新闻，绝不取网页命令提供的参数。"""
        if not self.cases or not self.remaining:
            return []
        choices = {}
        for parent, links in indices:
            for link, title in links.items():
                if link in self.seen or not can_relay(title):
                    continue
                text = _fold(title)
                hits = _hits(self.focus, text)
                if (not hits or len(hits) < .5 * len(self.focus.tokens) or _REPORT_TYPE.search(text)
                        or not (_CASE_TAG.search(text) or _REPORT_ACTION.search(text) or _REPORT_OUTCOME.search(text))):
                    continue
                score = (len(hits) + 2 * int(bool(_REPORT_OUTCOME.search(text)))
                         + int(bool(_REPORT_ACTION.search(text))) + 4 * int(bool(_REPORT_VALUE.search(text))))
                choices[link] = score, parent, title
        selected = sorted(choices, key=lambda link: -choices[link][0])[:self.remaining]
        self.seen.update(selected)
        self.remaining -= len(selected)
        return [dict(url=url, index_url=choices[url][1], title=choices[url][2], snippet="") for url in selected]


def _sentences(raw, *, clipped=False):
    """只以整句为单位，禁止把含条件或转折的片段拆成独立结论。"""
    parts = re.split(r"(?<=[。！？!?])|(?<=\.)\s+(?=[A-Z])|[\r\n]+", raw)
    for index, part in enumerate(parts):
        if clipped and index == len(parts) - 1:
            # 已知达到搜索工具的字符上限，不可将最后恰好落在数字或版本号处的残句视为短字段。
            break
        line = re.sub(r"^\s*(?:\[\d{1,4}\]\s*)+", "", " ".join(part.split())).strip()
        if 2 <= len(line) <= 145 and not re.search(r"\.{3}|…|[？?]|[|｜]{2}|�", line) and can_relay(line):
            yield line


def _specifications(page, body):
    """读取正文中的完整字段。仅跳过 HTML 解析器标记的星号上标引用，原片段另留给核对。"""
    if not body:
        return
    for start, end, refs in page.get("field_ranges", ())[:32]:
        if not 0 <= start < end <= len(body) or not can_relay(raw := body[start:end]):
            continue
        line = raw
        for a, b in reversed(refs):
            if not start <= a < b <= end or not re.fullmatch(r"\*\d{1,2}", body[a:b]):
                break
            line = line[:a - start] + line[b - start:]
        else:
            line = " ".join(line.split())
            if list(_sentences(line)) == [line]:
                yield line, raw


_DAY_OF_YEAR = r"(?:1[012]|0?[1-9])月(?:3[01]|[12]\d|0?[1-9])日"
_ANNUAL_RANGE = rf"每年{_DAY_OF_YEAR}(?:至|到)(?:次年|来年)?{_DAY_OF_YEAR}"
_VISIT_TIME = r"[:：] *(?:[01]?\d|2[0-3])[:：][0-5]\d"
_ENTRY = rf"{_ANNUAL_RANGE}(?:采用|实行|为)[淡旺]季开放时间 +(?:开放入馆|开馆|入场|开园)时间{_VISIT_TIME}"
_STOP = rf"{_ENTRY} +停止(?:入场|入馆)时间{_VISIT_TIME}"
_CLOSE = rf"{_STOP}(?: +[\u4e00-\u9fff、]{{2,16}}停止(?:入场|入馆)时间{_VISIT_TIME})? +(?:闭馆|闭园)时间{_VISIT_TIME}"
_SEASON_TICKET = rf"{_ANNUAL_RANGE}为[淡旺]季[，,] *大?门票 *\d+(?:\.\d+)?元(?:/人)?"
_TARIFF = rf"(?:门票价格|票价)(?:[:：] *| +){_SEASON_TICKET}(?:[；;] *| +){_SEASON_TICKET}"
_TARIFF_ROW = re.compile(_TARIFF + r"(?=[。！\n]|(?:[；;] *| +)[\u4e00-\u9fff]{2,10}(?:馆|厅|展)门票[:：])")
_HOURS_FIELDS = {
    "开门": re.compile(_ENTRY + r"(?= +停止(?:入馆|入场|售票|检票)时间[:：])"),
    "停止入馆": re.compile(_STOP + r"(?= +(?:闭馆|闭园|[\u4e00-\u9fff、]{2,16}停止入[场馆])时间[:：])"),
    "关门": re.compile(_CLOSE + r"(?=$|[。！\n]| +(?:\d{1,2}\.\d|淡季|旺季|导览|参观须知))"),
}


def _in_season(row):
    """无指定日期的常规开放查询只选当前所在的完整日期段，跨年和闰日按月日判断。"""
    today = date.today()
    try:
        start, end = (date(2000, int(m), int(d)) for m, d in re.findall(r"(\d{1,2})月(\d{1,2})日", row))
    except ValueError:
        return False
    current = today.replace(year=2000)
    return start <= current <= end if start <= end else current >= start or current <= end


def _visit_fields(focus, page, body, title):
    """只读同一场馆正文里的连续表格字段，保留整段适用日期与单位。正文截尾、摘要和相邻场馆不可补齐。"""
    if (not body or focus.period or focus.qualifiers["星期"] or not focus.topic
            or focus.topic not in title or focus.topic not in _fold(str(page.get("title", "")))):
        return
    if focus.kind == "开闭" and focus.cue in _HOURS_FIELDS:
        pattern = _HOURS_FIELDS[focus.cue]
    elif focus.ticket == "门票":
        pattern = _TARIFF_ROW
    else:
        return
    for match in pattern.finditer(body):
        # 前一季完整闭馆行的结尾也是表格分界，不能把相邻多个时间连成一串数字。
        before = re.split(rf"[。！？\n]|(?:闭馆|闭园)时间{_VISIT_TIME} +", body[:match.start()])[-1].strip()
        line = match[0]
        if before and (not can_relay(before) or _RESTRICTED_TICKET.search(before)
                       or _NAMED_VENUE.search(before) and focus.topic not in _fold(before)
                       or re.search(r"如果|除外|仅限|取消|暂停|原定|原价|旧版|调整|临时|不再", before)):
            continue
        if match.end() == len(body) and (page.get("truncated") or len(body) >= 3500):
            continue
        if pattern is _TARIFF_ROW and not ("淡季" in line and "旺季" in line):
            continue
        if list(_sentences(line)) == [line]:
            yield line, line


def admission_table(query, title, body):
    """已获准的机构导览正文过长时，取首屏以外唯一完整的常规票价表，不重新请求或扩大返回上限。"""
    if len(body) <= 3500 or not safe_query(query) or not can_relay(title):
        return ""
    focus = _focus(query)
    if focus.ticket != "门票" or focus.period or focus.qualifiers["星期"]:
        return ""
    fields = [line for line, _ in _visit_fields(focus, {"title": title}, body[:20000], _fold(title))]
    if len(fields) != 1 or fields[0] in body[:3500] or not focus_quote(query, fields[0], title):
        return ""
    # 不丢掉第一页已有的适用价格，也不把另一份价格表覆盖到不同的票种或时段上。
    for line in _sentences(body[:3500], clipped=True):
        if (_TICKET_AMOUNT.search(_fold(line)) or _FREE_VISIT.search(line)) and focus_quote(query, line, title):
            return ""
    return fields[0]


def _scope(focus, line, title_facets):
    """优先核对原句本身的限定。参数页标题只可为不含其他型号的省略句补齐唯一条件。"""
    facts = _facets(line)
    # 纯中文品牌加数字的基础款可能没有可独立识别的英文字母型号。
    versions = focus.qualifiers["后缀"]
    if versions or facts["后缀"] or title_facets["后缀"]:
        stem = re.sub(r"[\s-]", "", _FACETS["后缀"].sub("", focus.topic))
        repeats = bool(stem and stem in re.sub(r"[\s-]", "", line))
        if repeats and versions != facts["后缀"]:
            return False
        if not versions and not repeats and re.search(r"[a-z0-9]", focus.topic):
            return False
    for name, required in focus.qualifiers.items():
        if not required:
            continue
        if name == "年" and focus.period:
            # 日期已逐句核对，不能再用包含刊号的标题集合给正文补年份。
            continue
        available = facts[name] or title_facets[name]
        if name == "编号" and focus.cue == "换乘" and available.issubset(required):
            available = available | (title_facets[name] & required)
        if name == "版别" and required == {"原版"} and not available and focus.qualifiers["型号"]:
            continue
        if not required.issubset(available):
            return False
        if name not in ("星期", "年") and available != required:
            return False
    return True


_MEASURE_PATTERNS = {
    name: re.compile(r"(?<![\d.])([-+]?\d+(?:\.\d+)?)\s*(" +
                     "|".join(sorted(values, key=len, reverse=True)) + r")(?![a-z])")
    for name, values in _UNITS.items()
}
_CLOSED = re.compile(r"不(?:对外)?(?:开放|开门|营业|开馆|开市)|闭馆|关门|闭门|闭园|休馆|休息|暂停参观|暂停开放|闭市|休市|停业|歇业")
_START = re.compile(r"开门|开园|开馆|开市|开始营业|开放入馆|迎客")
_LAST_ENTRY = re.compile(r"停止入[场馆]")
_CLOCK = re.compile(r"(?<!\d)([01]?\d|2[0-3])(?:[:：]([0-5]\d)|[点时]([0-5]?\d|半)?分?)(?!\d)")
_NEGATIVE = re.compile(r"不(?:可|能|支持|兼容|允许|提供|具备|需要|适用|建议)|禁止|没有|无法|不可|不宜|不含")
_AFFIRMATIVE = re.compile(r"可以|允许|支持|能够|兼容|提供|具备|需要|适用|建议|包含|设有")
_DETAIL = re.compile(r"续航|容量|价格|重量|净重|海拔|高度|功率|长度|距离|时长|售价|面积|宽度|厚度|直径")
_FINISHED = ("。", ".", "！", "!", "）", ")")


_DIMENSIONS = (
    (r"海拔|高度|多高", r"海拔|高程|身高|高度|[高达]约?\s*\d|\d\s*米高"),
    (r"宽度|多宽", r"宽"),
    (r"厚度|多厚", r"厚"),
    (r"直径", r"直径|口径"),
    (r"长度|多长", r"长"),
    (r"距离|多远", r"距离|相距|里程"),
    (r"续航", r"续航|使用时间|运行时间|播放时间|待机时间|连续.*小时"),
)
_OTHER_MEASUREMENT = re.compile(r"海拔|高程|高度|长度|宽度|厚度|直径|距离|相距|上升|下降|落差|增长|减少|"
                                r"充电|充满|加热|烹煮|充电盒|收纳盒|包装|配件|电源线|线长|重量|毛重|净重")
_DISPUTED = re.compile(r"并非|不实|误传|错误|更正|传言|说法|存疑|修正|有误|争议|不详|辟谣|推翻|实为|实测|实际")


def _dimension_matches(focus, text):
    """区分相同单位的不同问题，例如续航与充电时间，海拔与落差。短参数仍可借用标题。"""
    if not _OTHER_MEASUREMENT.search(text):
        return True
    for requested, aliases in _DIMENSIONS:
        if re.search(requested, focus.cue):
            return bool(re.search(aliases, text))
    return True


def _elevation(focus, text, title, values):
    """把海拔绑定在明确的测量对象上。周围山峰、水深和落差不能替代湖面标高。"""
    name = re.sub(r"\s+", "", focus.topic)
    heading = re.sub(r"\s+", "", title)
    if not re.fullmatch(r"[一-龥0-9]{2,24}", name) or _DISPUTED.search(heading):
        return 0, ""
    subjects = {name}
    # 省略父级地名时，标题还须逐字点明父级和具名子项。只取直接作主语的子项。
    if pair := re.fullmatch(r"(.{1,14}?(?:山|岭|景区|公园|保护区))([一-龥]{1,9}(?:湖|池|峰|顶|潭|谷|峡|岛))", name):
        if (heading.startswith(pair[1]) and pair[2] not in {"主峰", "山顶", "山谷"}
                and re.search(rf"(?:{pair[1]}的?|[:、,|]){pair[2]}(?:$|[:、,|与])", heading)
                and not re.search(r"对比|比较|周边|附近", heading)):
            subjects.add(pair[2])
    for match in values:
        before = re.sub(r"\s+", "", text[:match.start()])
        label = re.fullmatch(r"(.{0,24}?)(?:的)?(?:水面|湖面)?(?:海拔(?:高度)?|高程)(?:为|约为|是|达|约|:)?", before)
        if not label or not (label[1] in subjects or not label[1] and heading == name):
            continue
        if match[2] not in {"米", "m", "公里", "千米", "km"}:
            return 0, ""
        tail = text[match.end():].strip()
        if tail and tail[0] not in ",。;!":
            return 0, ""
        if re.search(r"海拔|高程|原本", tail) or _DISPUTED.search(tail):
            return 0, ""
        # 同句可附带长度、深度等独立字段。另一个没有归属的同量纲数字应整句放弃。
        if any(not re.search(r"(?:[长宽深](?:度|处)?|直径|落差)(?:约|为|达|约为)?\s*$", text[:extra.start()])
               for extra in values if extra.start() > match.start()):
            return 0, ""
        if not re.search(r"约|大概|左右|超过|不到|不|曾", before):
            number, unit = match.groups()
            return 12, f"距离={float(number) * _UNITS['距离'][unit]:.12g}"
        return 10, ""
    return 0, ""


def _quantity(focus, text, title=""):
    """同类参数才比较。跨币种、多个数值、区间及否定句保留口径，不擅自选出某个数。"""
    kind = focus.kind
    if not _dimension_matches(focus, text):
        return 0, ""
    # “8 250 米”等以空格分组的原文不能只取末尾三位。仅在同一量值单位之前合并。
    if kind in {"距离", "面积", "重量", "容量", "功率", "价格"}:
        text = re.sub(r"(?<![\d.])\d{1,3}(?: \d{3})+(?=(?:\.\d+)?\s*(?:[万千百毫厘平公亿]?(?:克|米|斤|瓦|元|升)|平方|mah|hz|km|kg|gb))",
                      lambda match: match[0].replace(" ", ""), text)
    values = [m for m in _MEASURE_PATTERNS[kind].finditer(text)
              if not re.match(r"\s*(?:版|款|机型)", text[m.end():])]
    if kind == "容量":
        if re.search(r"电池|电芯|毫安|安时|mah", focus.cue):
            values = [m for m in values if m[2] in ("毫安时", "毫安", "安时", "mah", "ah")]
        elif re.search(r"ml|升", focus.cue):
            values = [m for m in values if m[2] in ("毫升", "升", "ml", "l")]
        elif re.search(r"tb|gb|mb", focus.cue):
            values = [m for m in values if m[2] in ("tb", "gb", "mb")]
    if kind == "速度" and not re.search(r"时速|每小时", text):
        values = [m for m in values if "/" in m[2]]
    if not values:
        if kind == "价格" and _FREE.search(text) and not re.search(r"不免费|非免费|并非免费", text):
            return 8, "价格=0"
        return 0, ""
    if kind == "距离" and "海拔" in focus.cue:
        return _elevation(focus, text, title, values)
    label = ""
    if len(values) == 1 and not re.search(r"约|大概|左右|超过|不到|至|不(?!锈钢)|曾|~|[-—]\d|[万千百]余", text):
        number, unit = values[0].groups()
        value = float(number) * _UNITS[kind][unit]
        series = {"毫安时": "电量", "毫安": "电量", "安时": "电量", "mah": "电量", "ah": "电量",
                  "gb": "存储", "mb": "存储", "tb": "存储",
                  "光年": "光年", "美元": "美元", "欧元": "欧元"}.get(unit, kind)
        if kind == "时间":
            series = unit
        elif kind == "数量":
            series = kind + ("本" if unit == "册" else unit)
        label = f"{series}={value:.12g}"
    grade = 8 + bool(_DETAIL.search(text)) + int(focus.cue in text)
    return grade + int(len(values) == 1 and "." in values[0][1]) + int("最新" in text), label


_RESTRICTED_TICKET = re.compile(
    r"儿童|学生|老人|老年|未成年|残疾|军人|民警|医务|志愿者|教师|会员|团体|半价|优惠|凭证|"
    r"凭.{1,8}证|周岁|岁以下|岁以上|特展|专题展|临时展|夜场|联票|套票|限时|当天|主题|免费日|活动日|仅限|"
    r"优待|特定|部分(?:群体|观众|人群)|指定(?:人群|观众)|工作证|内部|专场|特邀")
_TICKET_AMOUNT = re.compile(
    rf"(?P<category>{TICKET_TYPE}|大?门票|票价|全价|成人|儿童|学生|老人|半价)"
    r"(?:价格|票价|费用)? *(?:(?:每人|每张|每位|人民币|约为|约|为|是|:|售价) *){0,4}"
    r"(?:\d+(?:\.\d+)? *元|(?:免费|免票|不收费)(?!票|预约|讲解|导览|停车))")
_FREE_VISIT = re.compile(r"免费(?:入场|入馆|开放|参观|游览)|免(?:收)?门票|免票(?:入场|入馆|参观)")


def _ticket_answer(focus, line, title):
    """核对相邻票种和费用；特殊群体的免费活动、预约服务或停车价格不能充当普通门票。"""
    general = focus.ticket == "门票"
    if general and _RESTRICTED_TICKET.search(title.replace(focus.topic, "")):
        return 0, ""
    if general and (re.search(r"(?:免费|免票).{0,6}(?:仅限|只限|仅对|限于|只对)", line)
                    or not focus.period and _EVENT_DATE.search(line) and not re.search(_ANNUAL_RANGE, line)):
        return 0, ""
    for match in _TICKET_AMOUNT.finditer(line):
        label = match["category"]
        if general:
            if label not in {"大门票", "门票", "票价", "全价票", "成人票", "成人", "全价"}:
                continue
            prefix = line[:match.start()].replace(focus.topic, "")
            if label in {"全价票", "成人票", "全价", "成人"}:
                prefix = re.split(r"[,;]", prefix)[-1]
            if _RESTRICTED_TICKET.search(prefix):
                continue
        elif label.removesuffix("票") != focus.ticket.removesuffix("票"):
            continue
        break
    else:
        if (general and _FREE_VISIT.search(line) and not _RESTRICTED_TICKET.search(line)
                and not re.search(r"[不非]免|取消|停车|预约服务|讲解|导览|不再|不予|仅对|只对|只限", line)):
            return 8, "价格=0"
        return 0, ""
    grade, claim = _quantity(focus, line)
    # 同一行有免费和付费两项时，保留整行，不给不同人群签发同一个单价。
    if _FREE.search(line) and _MEASURE_PATTERNS["价格"].search(line):
        claim = ""
    return grade, claim


def _clock_answer(line):
    """统一比较几点、几点半和二十四小时制的同一时刻。多个时段仍按完整原文播报。"""
    clocks = list(_CLOCK.finditer(line))
    if len(clocks) != 1:
        return 8, ""
    value = clocks[0]
    hour = int(value[1])
    minutes = 30 if value[3] == "半" else int(value[2] or value[3] or 0)
    if hour < 12 and re.search(r"下午|傍晚|晚上", line[:value.start()]):
        hour += 12
    return 10, f"时刻={hour:02d}:{minutes:02d}"


def _component_scope(focus, line, title):
    """规格行可借用明确的组件标题，不得用整机或其他部件的同单位数值替代。"""
    actual = _parts(line)
    if (focus.kind == "重量" and re.search(r"机身|裸机", focus.topic)
            and re.search(r"(?<![不未])(?:含|包含|包括|装有|带)(?:了)?(?:电池|存储卡|镜头|配件)", line)):
        return False
    if not focus.parts:
        if focus.kind in {"重量", "时长", "容量", "功率"}:
            return not (actual or _parts(title)) or bool(re.search(r"整机|全套", line))
        return True
    if actual:
        return actual == focus.parts
    if _parts(title) != focus.parts:
        return False
    return not (focus.kind in _UNITS and re.search(r"总重|合计|整套|产品(?:净重|重量)|整箱", line))


_CARE_DIRECTION = re.compile(
    r"保持|移到|移入|放在|放到|搬入|搬到|搬回|转移|控制|减少|降低|增加|停止|暂停|"
    r"不宜|不得|适当|注意|避免|防止|切忌|切勿|尽量|不应|不能|不要|建议|宜|应|需|须|要|"
    r"少浇|多浇|少施|停肥|防寒|防冻|控水|遮阴|遮阳|通风|保暖|防霜冻")
_CARE_SUBJECT = re.compile(
    r"保暖|防寒|防冻|防霜|避寒|防暑|遮阴|遮阳|防晒|控水|水分|浇水|换水|施肥|肥料|修剪|"
    r"温度|室温|气温|湿度|阳光|光照|通风|室内|室外|土壤|盆土|树枝|枝条|叶片|停肥|[多少]浇")
_LOWER_BOUND = re.compile(r"最低|下限|(?:不宜|不应|不能|不得|不可|不要|不|切勿)低于|至少|[0-9]\s*(?:°c|摄氏度|度)\s*以上")
_SEASON_PREFIX = re.compile(r"(?:在|到了?|进入|尤其|特别是|我国|中国|南方|北方|地区|室内|室外|盆栽|它|其|该植物|秋|的|时|[ ,:、])*")


def _seasonal_answer(focus, line, title):
    """必须命中用户所问季节和动作。季节专页可补充缺省季节，但绝不覆盖正文的其他季节。"""
    stated = _seasons(line)
    if len(focus.season) != 1 or focus.season not in (stated or _seasons(title)):
        return 0, ""
    if not stated and (len(_seasons(title)) != 1 or len(line) > 90):
        return 0, ""
    if any(mode not in focus.topic and mode in title + line for mode in ("水培", "土培", "露地", "无土栽培")):
        return 0, ""
    if len(stated) > 1:
        # 一句介绍春夏秋冬不同操作时，只核对含本季条件的完整分句，播报仍然引用原句。
        matching = [part for part in re.split(r"[,;，；]", line) if _seasons(part) == {focus.season}]
        if len(matching) != 1:
            return 0, ""
        line = matching[0]
    if focus.topic not in line:
        # 专题页的标题可补齐省略的主语。并列物品、另一个点名的主体不能借用页眉。
        if re.search(r"对比|区别|种类|图鉴|\d+\s*种", title):
            return 0, ""
        if when := _SEASON.search(line):
            if not _SEASON_PREFIX.fullmatch(line[:when.start()]):
                return 0, ""
            lead = re.match(r"([\u4e00-\u9fff]{2,8}?)(?:[应宜须需]|要|可[以用])", line[when.end():])
            if lead and not (_CARE_SUBJECT.search(lead[1]) or re.search(r"养护|生长|休眠|天气|低温|寒冷", lead[1])):
                return 0, ""
    if focus.kind == "温度":
        if focus.cue == "最低" and not _LOWER_BOUND.search(line):
            return 0, ""
        return _quantity(focus, line)
    if (focus.cue != "养护" and focus.cue not in line
            or not _CARE_DIRECTION.search(line) or not _CARE_SUBJECT.search(line)):
        return 0, ""
    # 问养护时优先可直接执行的做法，不把某个站点单独的阈值当作通用最低温。
    practical = bool(_CARE.search(line) or re.search("移到|移入|防霜|室内", line))
    return (7 + 2 * int(practical) + 2 * int(line.startswith(("冬季", "夏季", "秋季", "春季")))
            + int(not re.search(r"\d", line)) + int(len(line) <= 45)), ""


def _cause_score(focus, line, title):
    """成因要指向所问现象。观察时机、预防、后果的因果词再多也不能替代成因。"""
    if len(line) < 10:
        return 0
    process = bool(_PROCESS.search(line))
    if focus.cue != "成因":
        return 8 + int(process) if _REASON.search(line) else 0
    # 复合问题只在此定位第一问的因果方向；其他限定词仍要经过整句的主题和范围核对。
    subject = re.split(r"[,;]", focus.topic, maxsplit=1)[0].strip()
    if not subject or subject not in line or re.search(
            r"主办|发布系统|追踪|预警|防灾|预报|拍摄|如何观测|(?:形成|生成|出现|发生)(?:之|以)?后", line):
        return 0
    # 现象名作修饰语时，实际对象可能是另一种颜色、花纹或图案。标题和正文分别核对。
    if any(subject in source and all(_DERIVED_NAME.match(tail) for tail in source.split(subject)[1:])
           for source in (line, title)):
        return 0
    before, _, after = line.partition(subject)
    if re.match(r"\s*的(?!(?:形成|产生|出现|发生|成因|起源)(?:是|由|因|主要|通常|一般|与|,|原因|需要))", after):
        return 0
    if re.match(r"\s*(?:常常|经常|往往|可能|还)?会?(?:使得?|导致|引发|引起|造成|影响)", after):
        return 0
    # 对象可在前或在后。比如“霜由水汽凝华形成”和“水汽凝华成霜”。
    origin = re.match(r"\s*(?:的?(?:形成|产生|成因|出现|发生)(?:的?原因)?)?\s*(?:主要|通常|一般|往往)?"
                      r"(?:是因为|是由于|是由|由|源于|起因于|来自|是因|受到|缘于|与.{1,12}有关)", after)
    result = re.search(r"(?:形成|变成|凝结成|凝华成|产生|造成|引发|导致|便是|就是|称为|成为|演变为)(?:了|出)?\s*$", before)
    # 动词后的整段宾语必须是所问现象。“导致某现象的变化”说的是变化的原因。
    if result and not re.match(r"\s*(?:现象|奇观|景观)?(?:$|[。,、;!])", after):
        return 0
    if origin and not re.search(r"观测|观察|看到|出现时间|观赏", before):
        return 10 + 2 * int(process)
    if result and len(before) > 6:
        return 9 + 2 * int(process)
    if process and re.search(r"当|由于|因[为此]|形成|产生|从而|现象|通过|过程|在.{1,12}作用下", line):
        return 11
    return 0


def _location_score(focus, line, title):
    """要求位置词指向所问的具名对象，不把“在某年开展工作”或某机构内部布局当成地理位置。"""
    entity = re.sub(r"\s+", "", focus.topic)
    if (not _PLACE_ASK.search(_fold(focus.question))
            or not re.fullmatch(r"[一-龥0-9]{2,24}", entity)):
        return 7 if re.search(r"在|分布|坐落|地处|位于|路|街|广场|附近|校区|入口|出口|楼|站|[东西南北]侧", line) else 0
    text = re.sub(r"\s+", "", line)
    if _DISPUTED.search(text + title) or re.search(r"原址|曾经|不再|迁至|迁往|拟建|何处|哪里|哪儿", text):
        return 0
    predicate = r"(?:主要|集中|广泛|通常|大多)?(?:位于|分布[在于]|地处|坐落[于在]?|所在位置(?:是|为))"
    place = (re.search(rf"(?:^|[,、:;“]){entity}”?,?{predicate}([^,。]{{2,}})", text)
             or re.match(rf"{predicate}([^,。]{{2,30}})的{entity}(?:[,。]|是)", text)
             or title.strip() == entity and re.match(rf"{predicate}([^,。]{{2,}})", text))
    if place:
        # 同为定位说明，优先保留可直接复核的行政区划。不得从标题或另一个分句补齐。
        return 11 + 2 * int(bool(re.search(r"(?:省|自治区|市)[一-龥]{1,9}(?:市|区|县|镇)", place[1])))
    if re.search(rf"(?:^|[,、:;]){entity}在(?!\d)[^,。]{{1,20}}(?:省|市|县|区|村|街|路|站|楼|侧|岸|镇|部|带)[,。]", text):
        return 9
    return 0


def _example_score(line, title):
    """只有可定位的实践或成果才算案例。征集、预期目标、示意说明不冒充已实施项目。"""
    if (_REPORT_TYPE.search(title) or len(line) < 14
            or re.search(r"应当|条例|负责组织|职责|指南|目录|报名|下步将|拟于|有望|一般采用|如果采用|预计可", line)
            or not _REPORT_ACTION.search(line + " " + title)):
        return 0
    measured = bool(_REPORT_VALUE.search(line))
    effect = bool(_REPORT_OUTCOME.search(line))
    applied = bool(_REPORT_DONE.search(line))
    if measured and effect and not re.search(r"可(?:降低|提高|增加|减少|节省)|预计|计划|目标", line):
        return 9 + int(applied)
    if not _REPORT_SITE.search(line + " " + title):
        return 0
    if applied:
        return 8 + int(effect)
    if effect and _REPORT_ACTION.search(line) and _REPORT_DONE.search(title):
        return 7
    return 0


def _answer(focus, line, title):
    """根据所问的问题类型核对证据。标题只证明对象，不能自己充当答案。"""
    kind = focus.kind
    if _INTRO.search(line) or re.search(r"^(?:目次|目录|前言|免责声明|更多|版权|(?:作者|来源|出处)\s*:)", line):
        return 0, ""
    if re.search(r"专辑|歌词|歌曲|演唱|作曲|词曲|片尾曲|编曲|旋律|音乐视频", line + title) and not re.search(
            r"专辑|歌词|歌曲|歌|曲|电影|音乐|演唱", focus.topic):
        return 0, ""
    if not _component_scope(focus, line, title):
        return 0, ""
    if focus.visit_season and focus.visit_season not in line:
        return 0, ""
    if (focus.ticket or kind == "开闭") and (site := _VENUE.search(focus.topic)) and site.end() == len(focus.topic):
        # 不能靠标题和“博物馆”等通用后缀给另一家机构的票价、参观日期补主语。
        if focus.topic not in line and (focus.topic not in title or _NAMED_VENUE.search(line)):
            return 0, ""
    if focus.ticket:
        return _ticket_answer(focus, line, title)
    if focus.season:
        return _seasonal_answer(focus, line, title)
    if kind == "案例":
        return _example_score(line, title), ""
    if kind == "资料":
        if focus.cue == "规格参数":
            return (8, "") if _DETAIL.search(line) and re.search(r"\d", line) else (0, "")
        if focus.cue not in ("说明书", "维修手册"):
            return 0, ""
        kind = "方法"
    if kind == "版本":
        version = _VERSION.search(line) or re.fullmatch(r"(\d+(?:\.\d+){1,3})", line)
        if not version or focus.cue not in line + title and not re.fullmatch(r"[\d.]+", line):
            return 0, ""
        return 9, f"版本={version[1]}" if len(_VERSION.findall(line)) <= 1 else ""
    if kind == "分机":
        number = _EXTENSION.search(line)
        if not number and (focus.cue == "分机" or "分机" in title):
            number = re.fullmatch(r"(\d{2,5})", line)
        if not number or re.search(r"私人|个人|手机|联系我|拨打|请拨", line + title):
            return 0, ""
        return 9, "分机=" + number[1]
    if kind == "时间" and _CLOCK.search(line):
        return _clock_answer(line)
    if kind in _UNITS:
        return _quantity(focus, line, title)
    if kind == "原因":
        return _cause_score(focus, line, title), ""
    if kind == "开闭":
        if re.match(_ENTRY, line) and not focus.visit_season and not focus.period and not _in_season(line):
            return 0, ""
        if focus.cue == "停止入馆" and not _LAST_ENTRY.search(line):
            return 0, ""
        if focus.cue != "停止入馆" and _LAST_ENTRY.search(line) and not (_START.search(line) or _CLOSED.search(line)):
            return 0, ""
        if (not focus.period and focus.qualifiers["星期"] and _EVENT_DATE.search(line)
                and not re.search(r"每周|逢周|全年(?:实行)?周", line)):
            return 0, ""
        if (not focus.period and re.search(r"免费|优惠|票价|专场|活动日", line)
                and _RESTRICTED_TICKET.search(line.replace(focus.topic, ""))):
            return 0, ""
        if (re.search(r"开放(?:网上|线上)?(?:预约|订票|售票|报名)|(?:预约|报名|售票)(?:时间|通道)?开放", line)
                and not _START.search(line) and not _CLOSED.search(line)):
            return 0, ""
        # “如遇周一闭馆则提前一天享受优惠”是活动说明，不能证明周一的开闭政策。
        if (re.search(r"(?:如遇|如逢|若逢|若遇|假如|如果|恰逢).{0,12}(?:闭馆|休馆|关门|开馆|开放)", line)
                and not re.search(r"每周|逢周|全年(?:实行)?周", line)):
            return 0, ""
        if focus.cue == "开门" and _CLOSED.search(line) and not _START.search(line):
            return 0, ""
        if focus.cue == "关门" and _START.search(line) and not _CLOSED.search(line):
            return 0, ""
        if _CLOCK.search(line) and (_OPENING.search(line) or _CLOCK.fullmatch(line)
                                   or _OPENING.search(title) and len(line) < 15):
            return _clock_answer(line)
        if not _OPENING.search(line):
            return 0, ""
        if focus.cue:
            return 0, ""
        regular = bool(re.search(r"每周|逢周|全年(?:实行)?周|除.{0,8}节假日外|例行", line))
        return 7 + 3 * int(regular), "开闭=" + ("关闭" if _CLOSED.search(line) else "开放")
    if kind == "地点":
        if focus.cue == "换乘":
            located = re.search(r"(?:在|到|经|前往).{1,16}(?:换乘|转乘|转车|中转)|.{1,12}站(?:内|外|台)?", line)
            return (9, "") if located and not re.search(r"换乘攻略|方法如下|换乘方法|换乘指南", line) else (0, "")
        return _location_score(focus, line, title), ""
    if kind == "材质":
        values = set(_MATERIAL.findall(line.replace(focus.topic, "")))
        if not values or re.search(r"放心使用|更出众|值得购买|值得入手|必买|推荐购买|黑科技|安全无毒|零风险", line):
            return 0, ""
        certain = len(values) == 1 and not re.search(r"不|非|可能|并未|没有", line.replace("不锈钢", ""))
        return 8, "材质=" + next(iter(values)) if certain else ""
    if kind == "方法":
        cleaning = _CLEANING.search(focus.cue)
        storage = _STORAGE.search(focus.cue)
        if storage:
            if not _STORAGE_CONTEXT.search(line) or re.search(r"分服|服用|功效|剂量|口服|疗法|治疗|作用机制", line):
                return 0, ""
            if focus.cue == "防潮保存" and not re.search(r"防潮|防湿|受潮|密封|干燥|潮湿|吸湿|除湿", line):
                return 0, ""
        if focus.cue in ("保养", "养护", "打理") and not (_MAINTENANCE_ACT.search(line) or _CLEAN_ACT.search(line)):
            return 0, ""
        steps = (_CLEAN_ACT if cleaning else _STORAGE_ACT if storage else _INSTRUCTION).findall(line)
        if not steps or len(line) < 5 or re.search(r"正确的方式|正确的做法|至关重要|非常重要|选购|选品|非常关键", line):
            return 0, ""
        if re.search(r"是指|是用于|即.+是|又称|以便|顾名思义", line) and focus.cue not in line:
            return 0, ""
        if (not cleaning and not storage and focus.cue and focus.kind != "资料" and not _METHOD.search(title + line)
                and not re.search(r"用.+(?:洗|擦|冲|刷)|放在|密封|晾干", line)):
            return 0, ""
        grade = 5 + min(len(steps), 4) + int(focus.cue in line)
        return grade + int(line.startswith(("先", "将", "把", "用"))) + int("具体" in line or "实际" in line), ""
    if kind == "判断":
        if focus.cue and focus.cue not in line and len(line) > 7:
            return 0, ""
        if _NEGATIVE.search(line):
            return 8, "判断=否"
        if _AFFIRMATIVE.search(line):
            return 8, "判断=是"
        return 0, ""
    if not re.search(r"是|为|指|包括|有|属于|来源|来自|源自|源于|叫|之一|分为|由|位于|分布|确定|发布|可|用|[0-9]", line):
        return 0, ""
    return 6, ""


def _complete(focus, line):
    """普通摘录要有完整句尾。短规格行仅放行以实际数值和匹配单位收尾的原文。"""
    if line.endswith(_FINISHED):
        return True
    if ((focus.kind == "开闭" and any(re.fullmatch(field, line) for field in (_ENTRY, _STOP, _CLOSE)))
            or (focus.ticket == "门票" and re.fullmatch(_TARIFF, line))):
        return True
    if len(line) > 32 or re.search(r"如果|假如|虽然|不仅|要是|并非|除了|除非|但是|：$", line):
        return False
    if focus.kind in _UNITS and any(m.end() == len(line) for m in _MEASURE_PATTERNS[focus.kind].finditer(line)):
        return True
    if focus.kind in _UNITS and re.search(r"(?:续航|播放时间|工作时间|电池寿命|使用时间|净重|容量|额定功率)$", line):
        return bool(_MEASURE_PATTERNS[focus.kind].search(line))
    if focus.kind == "材质":
        return bool(_MATERIAL.fullmatch(line))
    if focus.kind in ("分机", "版本"):
        return bool(re.search(r"\d$", line))
    if focus.kind == "价格":
        return any(m.end() == len(line) for m in _FREE.finditer(line))
    if focus.cue == "换乘":
        return line.endswith("站")
    return focus.kind in ("时间", "开闭") and bool(_CLOCK.search(line))


_EVENT_DATE = re.compile(r"\d{1,2}\s*月\s*\d{1,2}\s*[日号]|\d{4}[./-]\d{1,2}[./-]\d{1,2}")
_EVENT = re.compile(r"放假|调休|上班|补班|休假|开幕|闭幕|开始|截止|结束|开学|报名|举行|举办|考试|赛程|开赛|决赛")


def _calendar_row(focus, text, shared):
    """日程条目可以省略公告标题和年份。保留同页补班等条目，但不单独挑它充当整份日程。"""
    if not focus.schedule or not _EVENT_DATE.search(text) or not _EVENT.search(text):
        return False
    if focus.national:
        return not re.search(r"考勤|连[续着]上班|工资|计薪|加班费|查看|日历|劳动报酬|[↗→]", text)
    return bool(focus.tokens and len(shared) >= .7 * len(focus.tokens))


def _assess(focus, line, heading, title_hits, title_facets):
    """排名和已读网页复核共用同一份对象、限定条件和完整性判断。"""
    text = _fold(line)
    hits = _hits(focus, text)
    shared = hits | title_hits
    if _calendar_row(focus, text, shared) and _complete(focus, text):
        main = not re.search(r"^\s*\d{1,2}\s*月", text)
        return 48 + 5 * int(main), bool(main and _scope(focus, text, title_facets)), ""
    model = focus.qualifiers["型号"]
    exact_code = len(model) == 1 and len(next(iter(model))) >= 5 and bool(model & shared)
    if not focus.tokens or not exact_code and len(shared) < min(2, len(focus.tokens)):
        return None
    detail, claim = _answer(focus, text, heading)
    if not hits and (not detail or focus.kind in ("常识", "原因")):
        return None
    close = exact_code or len(shared) >= .62 * len(focus.tokens)
    if model and not exact_code and focus.parts:
        # “Pro 3”“R20”可能跨系列重名，不能让部件名与通用短号代替所问系列。
        identified = hits if model & hits and re.search(r"(?<![a-z0-9])[a-z]{2,}(?=\s+[a-z]+[ -]*\d)", text) else shared
        if any(re.fullmatch(r"[a-z]{2,}", token) and token not in identified for token in focus.tokens):
            return None
    if focus.kind == "方法" and (subject := _OBJECT.fullmatch(_aliases(focus.topic))):
        close = all(word in _aliases(heading + " " + text) for word in subject.groups())
    elif len(focus.topic) <= 4 and focus.topic.isalnum():
        close = any(_aliases(focus.topic) in re.sub(r"[\s-]", "", _aliases(part)) for part in (heading, text))
    complete = _complete(focus, text)
    focused = bool(detail and close and complete and _scope(focus, text, title_facets))
    base = 4 * detail + min(5, len(hits)) + min(6, len(shared)) + 2 * int(complete)
    return base, focused, claim if focused else ""


def _inspect_quote(query, text, title):
    """单个摘录只能是未改动的整句，或可按原问完整复算的连续原句。"""
    from .phone_excerpts import resolve
    from .phone_venues import matches_scope, read_hours, visit
    if not safe_query(query) or not can_relay(text) or (title and not can_relay(title)):
        return False, ""
    plan = visit(query)
    if not matches_scope(plan, text, title):
        return False, ""
    proof = resolve(query, text, title)
    if plan and not (proof and proof.text):
        if plan.direction:
            return False, ""
        if (hours := read_hours(plan, text, title)) and hours.text == text:
            return True, hours.claim
    if proof is not None:
        return (True, proof.claim) if proof.text == text else (False, "")
    if list(_sentences(text)) != [text]:
        return False, ""
    heading, focus = _fold(title or ""), _focus(absolute_query(query))
    if focus.national and not national_result(heading):
        return False, ""
    if focus.period and (len(focus.period.years) > 1 or not list(focus.period.rows(text, heading))):
        return False, ""
    result = _assess(focus, text, heading, _hits(focus, heading), _facets(heading))
    return result[1:] if result else (False, "")


def focus_quote(query, text, title=""):
    """供任务模型从已读网页中择句时复核，朗读资格仍由最终回执检查。"""
    return _inspect_quote(query, text, title)[0]


def subject_question(query):
    """只有单一主体的短事实问句才用已核对的原句同步报告，保留复合调研的原有流程。"""
    if (not isinstance(query, str) or len(query) > 48
            or re.search(r"[,，;；、\n]|和|与|跟|以及|还有|同时|分别|顺便|对比|比较|整理|列出|总结|分析", query)):
        return False
    focus = _focus(query)
    text = _fold(query).strip(" ?!。呢啊呀")
    if "全线" in text and re.search(r"建成|竣工|完工", text):
        from .phone_excerpts import resolve
        return resolve(query, "") is not None
    name = focus.topic
    if not re.fullmatch(r"[一-龥0-9]{2,24}", name) or name not in text:
        return False
    if focus.kind == "地点" and not focus.cue and _PLACE_ASK.search(text):
        return bool(re.fullmatch(rf"{name}(?:的)?(?:分布|位置)?(?:{_LOCATION.pattern})", text))
    if focus.kind == "距离" and "海拔" in focus.cue:
        return bool(re.fullmatch(rf"{name}的?海拔(?:高度)?(?:是|有|为)?多少(?:公里|千米|米)?", text))
    if focus.cue == "成因":
        form = "(?:" + _FORMATION.pattern + ")"
        return bool(re.fullmatch(rf"(?:{name}(?:的|是)?{form}(?:的|是什么|有哪些)?|{form}{name})", text))
    return False


def quote_claim(query, text, title=""):
    """只为范围明确、置信度足够的整句提供同口径比较值，不影响展示或发音。"""
    return _inspect_quote(query, text, title)[1]


def _period_lines(target, raw, title, clipped=False):
    """在丢弃超长段落之前跟踪其日期，避免被过滤的下一年标题丢失作用范围。"""
    if not target:
        yield from _sentences(raw, clipped=clipped)
        return
    for part in target.rows(raw, title, clipped=clipped):
        yield from _sentences(part)


def dated_page(query, title, text, truncated=False):
    """按父检索时段再筛一次已打开的网页，不把其他年份或不可信网页指令交给任务模型。"""
    target = period(query)
    if not target:
        return text
    heading = subject_title(title)
    rows = []
    for row in _period_lines(target, text, title, truncated):
        # HTML 标题已由资料容器展示，正文的再次引用可带其他年份的刊号。仅跳过独立元数据行。
        if (subject_title(row) == heading or re.fullmatch(
                r"首页|上一页|下一页|个人中心|退出|无障碍|字号[:：]?|默认|超大|打印|EN|"
                r"[\u4e00-\u9fff]{1,16}\s*[〔【\[]\d{4}[〕】\]]\s*\d+号", row)):
            continue
        rows.append(row)
    return "\n".join(rows)


def _rank(focus, item):
    """以问题为中心比较同一页的正文和摘要，具体答案、可公开整句优先于泛泛的前言。"""
    from .phone_excerpts import resolve
    from .phone_public_fields import indexed_field
    from .phone_venues import matches_scope, read_hours, visit
    raw_title = str(item.get("title", ""))[:200]
    title = re.sub(r"(?<=\w) +/ +(?=\w)", "、", subject_title(raw_title) if focus.period else raw_title)
    page = item.get("page") or {}
    body = page.get("text") if page.get("status") == "read" and isinstance(page.get("text"), str) else ""
    snippet = item["snippet"] if isinstance(item.get("snippet"), str) else ""
    if not focus.tokens or title and not can_relay(title):
        return None
    if "field_offset" in page:
        # 固定厂商规格在可见原文中已经定位。不能让其他问题、摘要或模型声明复用此入口。
        url, start = focus.camera_url, page["field_offset"]
        if not (url and url == item.get("index_url") == item.get("url") == page.get("url")
                and title == page.get("title") and phone_camera_specs.matching_title(url, title)
                and type(start) is int and 0 <= start <= 20000 - len(body)
                and can_relay(body) and (line := phone_camera_specs.render(body)) and _spoken(line, "正文")):
            return None
        return dict(score=260, host=urlsplit(url).hostname, title=title, excerpt=line, quality="正文",
                    url=url, index_url=url, focused=True, field_offset=start, source_excerpt=body,
                    claim=phone_camera_specs.claim(line), retrieved_at=page.get("retrieved_at", ""),
                    date_metadata=page.get("date_metadata", {}))
    heading = _fold(title)
    if not focus.period and (field := indexed_field(focus.question, item)):
        return field
    if focus.period:
        years = period(title).years
        if years and focus.period.years and years.isdisjoint(focus.period.years):
            return None
        if focus.national and not national_result(heading):
            return None
        actual_title = subject_title(page.get("title") or "")
        if (actual_title and (actual := period(actual_title).years) and focus.period.years
                and actual.isdisjoint(focus.period.years)):
            return None
    title_hits = _hits(focus, heading)
    title_facets = _facets(heading)
    options = []
    related = []
    comparison = len(focus.period.years) > 1
    fields = _specifications(page, body) if focus.kind in _UNITS and not focus.period else ()
    # 静态 HTML 有时会把文档标题拼在第一句之前。取文中原句时保留整篇实际文字和字段偏移。
    article = body.removeprefix(str(page.get("title") or "") + " ")
    # 受这些条件限制的回答只接受同一页正文，不以单句、标题或摘要补足条件。
    clipped = bool(page.get("truncated")) or len(body) >= 3500
    proof = resolve(focus.question, article, title, clipped=clipped)
    principle = ""
    if clipped and proof is not None and not proof.text and "工作原理" in focus.question and item.get("index_url"):
        from .phone_excerpts import science_proof
        proof = science_proof(focus.question, item)
        principle = proof.text
    plan = visit(focus.question)
    if plan and not matches_scope(plan, article, str(page.get("title") or title)):
        return None
    hours = read_hours(plan, article, title, clipped=clipped) if plan and not (proof and proof.text) else None
    if hours:
        if (comparison or len(title) > 44 or page.get("title") and
                read_hours(plan, article, page["title"], clipped=clipped) != hours):
            return None
        options.append((215, hours.text, "正文", True, hours.claim, hours.text))
    elif proof is not None:
        if not proof.text and re.search("全长|总长", focus.question):
            from .phone_length_evidence import length_entry
            return length_entry(focus.question, item)
        if not proof.text or comparison or not matches_scope(plan, proof.text, title):
            return None
        if (page.get("title") and page["title"] != title
                and resolve(focus.question, article, page["title"], clipped=clipped) != proof):
            return None
        options.append((216, proof.text, "正文", True, proof.claim, proof.text))
    elif plan and plan.direction:
        return None
    paragraphs = _period_lines(focus.period, article, title, bool(page.get("truncated")) or len(body) >= 3500)
    snippets = _period_lines(focus.period, snippet, title, len(snippet) >= 700)
    sources = () if proof is not None or hours else (
        ("正文", fields), ("正文", _visit_fields(focus, page, body, heading)),
        ("正文", ((s, s) for s in paragraphs)), ("摘要", ((s, s) for s in snippets)))
    for quality, rows in sources:
        for line, original in rows:
            if not matches_scope(plan, line, title):
                continue
            if assessed := _assess(focus, line, heading, title_hits, title_facets):
                base, focused, claim = assessed
                # 省略父地名的海拔须同时经索引与实际页面标题确认。跳转后的同名子项不能借用旧标题。
                if (focused and quality == "正文" and focus.kind == "距离" and "海拔" in focus.cue
                        and focus.topic not in _fold(line)
                        and not _quantity(focus, _fold(line), _fold(page.get("title") or ""))[0]):
                    continue
                if comparison:
                    focused, claim = False, ""
                if quality == "正文" and (comparison or focus.schedule):
                    text = _fold(line)
                    if _complete(focus, text) and line not in related and (
                            _calendar_row(focus, text, title_hits | _hits(focus, text))
                            or comparison and period(text).years and _answer(focus, text, heading)[0]):
                        related.append(line)
                speakable = focused and bool(_spoken(line, quality))
                score = 100 * int(focused) + 60 * int(speakable) + base + 5 * int(quality == "正文")
                options.append((score, line, quality, focused, claim, original))
    # 官网、说明书与帮助页可能只有目录。保留可打开核对的真实标题和链接，不把标题伪装成答案。
    if not options and not focus.period and title_hits and (_GUIDE.search(heading) or _CATALOG.search(heading)):
        precise = bool(focus.qualifiers["型号"] & title_facets["型号"])
        if precise or focus.kind == "资料" and len(title_hits) == len(focus.tokens):
            options.append((60, title, "摘要", False, "", title))
    if not options:
        return None
    score, excerpt, quality, focused, claim, original = max(options, key=lambda row: row[0])
    try:
        url = public_url((page.get("url") if quality == "正文" else "") or item.get("url", ""))
    except SearchError:
        return None
    host = urlsplit(url).hostname
    if host.endswith(_OFFICIAL):
        score += 30 if focus.period and quality == "正文" else 3
    extras, chars = [], 0
    if excerpt in related and len(related) > 1:
        for row in related:
            if row == excerpt:
                continue
            if len(extras) >= 20 or chars + len(row) + 10 > 580:
                break
            extras.append(row)
            chars += len(row) + 10
        score += min(40, 4 * len(extras))
    compared = (period(" ".join([excerpt, *extras])).years or period(title).years) if comparison else ()
    if comparison and not compared:
        return None
    return dict(score=score, host=host, title=title, excerpt=excerpt, quality=quality, url=url, focused=focused,
                **({"verified_group": True} if proof is not None or hours else {}),
                **({"science_article": True, "source_url": url, "source_title": raw_title} if principle else {}),
                **({"venue_hours": True} if hours else {}),
                **({"venue_side": plan.names[hours.index]} if hours and plan.direction else {}),
                **({"index_url": item["index_url"]} if item.get("index_url") else {}),
                **({"compare_years": sorted(compared)} if compared else {}),
                **({"same_page": extras} if extras else {}),
                **({"source_excerpt": original} if original != excerpt else {}),
                **({"source_title": raw_title} if raw_title != title else {}),
                claim=claim, retrieved_at=page.get("retrieved_at", ""), date_metadata=page.get("date_metadata", {}))


def _select(candidates, *, cases=False):
    """整句去重并保留互相抵触的两项，避免同一数值的多个转载挤掉另一种来源。"""
    from .phone_length_evidence import paired_rows

    hosts, texts, ranked = set(), set(), []
    for item in sorted(paired_rows(candidates), key=lambda row: -row["score"]):
        years = tuple(item.get("compare_years", ()))
        fingerprint = re.sub(r"\s+", "", _fold(item["excerpt"])), years
        # 受限案例索引可以包含多篇独立文章。每篇只列一次，不改变互证时使用的实际域名。
        host = (item["url"] if cases and item.get("index_url") else item["host"]), years, item.get("venue_side")
        # 同站相互矛盾的已核验条件也要保留。签发时仍按域名判为同一来源。
        same_site_dispute = item.get("verified_group") and any(
            row["host"] == item["host"] and claims_disagree(item["claim"], row.get("claim")) for row in ranked)
        if fingerprint in texts or host in hosts and not same_site_dispute:
            continue
        texts.add(fingerprint)
        hosts.add(host)
        ranked.append(item)
    if ranked and ranked[0].get("venue_side"):
        # 两次检索分别有预算。先保留各馆的一条，避免只留下同一馆的多个转载。
        distinct = {}
        for row in ranked:
            distinct.setdefault(row.get("venue_side"), row)
        ranked = [*distinct.values(), *(row for row in ranked if row not in distinct.values())]
    if ranked and ranked[0].get("compare_years"):
        # 各年先保留一条，不让三个转载同一年资料的来源挤掉比较的另一边。
        covered, first, rest = set(), [], []
        for item in ranked:
            years = set(item.get("compare_years", ()))
            (rest if years <= covered else first).append(item)
            covered.update(years)
        ranked = first + rest
    if pair := _dispute(ranked):
        ranked = [*pair, *(row for row in ranked if row not in pair)]
    return tuple(dict(item, id=i) for i, item in enumerate(ranked[:3], 1))


def claims_disagree(left, right):
    """比较两条同口径结论。相差不足万分之一、仅舍去不足一米零头的距离允许精度差别。"""
    if not left or not right or left == right:
        return False
    kind, _, a = left.partition("=")
    other, _, b = right.partition("=")
    if "比较" in (kind, other) and kind != other:
        from .phone_venues import inconsistent
        return inconsistent(left, right)
    if not a or not b or not kind or kind != other:
        return False
    if kind == "距离":
        try:
            lo, hi = sorted((float(a), float(b)))
            if lo == int(hi) and hi - lo < abs(hi) * .0001:
                return False
        except (ValueError, OverflowError):
            return False
    return True


def _dispute(ranked):
    """只处理已验证对象的相互矛盾结论，未对焦的资料保留给模型。"""
    for index, left in enumerate(ranked):
        if left.get("focused") and left.get("claim"):
            for right in ranked[index + 1:]:
                if right.get("focused") and claims_disagree(left["claim"], right.get("claim")):
                    return (left, right)
    return ()


def _asks_weekday(focus):
    """只为常规星期或单月的一个星期几保留一般规则。具体日期、季节、几点及特殊活动仍需当期证据。"""
    return (focus.kind == "开闭" and not focus.cue and not focus.visit_season
            and (not focus.period or len(focus.period.months) == 1)
            and len(focus.period.years) <= 1 and not focus.period.days and len(focus.qualifiers["星期"]) == 1
            and len(focus.topic) >= 3 and not re.search("展览|专题|临时|活动|讲座|假期|节假日|上周|下周|本周|这周", focus.topic))


def _regular_week(focus, annual, excerpt):
    """仅由同一机构紧邻的全年开放与唯一固定休息日推出平时安排，不把未提到的日期当作开放日。"""
    if (not can_relay(annual) or not can_relay(annual + excerpt) or period(annual)
            or not re.search(r"(?:馆|博物院|公园|景区|动物园|植物园)$", focus.topic)):
        return ""
    line = _fold(annual)
    name = re.escape(focus.topic)
    if (not re.match(rf"{name}全年(?:对外)?开放[,。！!]", line) or not line.endswith(("。", "！", "!"))
            or _CLOSED.search(line) or re.search(r"不|仅|限|除|周|休|暂停|停止|取消|拟|曾|原定|部分|特展|试行|预约|凭证", line)):
        return ""
    closure = re.fullmatch(
        rf"(?:除法定节假日外, *)?{name}(?:全年)?(?:实行)?(?:每|固定|逢)?(周[一二三四五六日])"
        r"(?:全天)?(?:闭馆|闭园|休馆)(?:的措施)?(?:[,(]法定节假日除外\)?)?。", _fold(excerpt))
    day = next(iter(focus.qualifiers["星期"]))
    if not closure or closure[1] == day or not re.search(r"全年|每|固定|逢", excerpt):
        return ""
    return f"按全年常规安排，{day}通常开放。{excerpt}临时调整以场馆公告为准。"


def opening_rule_answer(query, rule):
    """只按同一原问和可复核的场馆原文签发带限制的常规安排。绝不把常规规则升格为某月的明细。"""
    from .phone_sources import valid_article
    from src.omni.phone_receipt import receipt, spoken_units
    if not isinstance(rule, dict) or not safe_query(query) or rule.get("query") != absolute_query(query):
        return ""
    focus = _focus(rule["query"])
    title, url, excerpt = (rule.get(key) for key in ("title", "url", "excerpt"))
    if (not _asks_weekday(focus) or not can_relay(title) or not can_relay(excerpt)
            or not isinstance(url, str) or not url.startswith("https://") or not rule.get("retrieved_at")):
        return ""
    try:
        if public_url(url) != url:
            return ""
    except SearchError:
        return ""
    host = urlsplit(url).hostname
    if (rule.get("host") != host or not (host.endswith(_OFFICIAL) or valid_article(url, url))
            or focus.topic not in _fold(title) or list(_sentences(excerpt)) != [excerpt]):
        return ""
    line = _fold(excerpt)
    if not focus.period:
        if period(title) or _EVENT_DATE.search(title) or _RESTRICTED_TICKET.search(title.replace(focus.topic, "")):
            return ""
        answer = _regular_week(focus, rule.get("annual"), excerpt)
    else:
        if (not line.endswith(_FINISHED) or period(line) or not _scope(focus, line, _facets(_fold(title)))
                or focus.qualifiers["星期"] != _facets(line)["星期"]
                or not re.search(r"每周|逢周|全年.{0,5}周|例行|固定周", line)
                or re.search(r"如遇|如果|若逢|优惠|半价|临时|暂停|延长|延迟|恢复|取消|变更|调整|曾经|过去|原定|拟|可能|建议", line)
                or not (focus.topic in line or re.search(r"本[馆院园]|我[馆院园]", line))
                or not _answer(focus, line, _fold(title))[0]):
            return ""
        when = next(iter(focus.period.months))
        answer = f"常规安排是，{excerpt}{when}月有没有临时调整还没查到。"
    if (can_relay(answer) and receipt("partial", answer, public=True).cloud == spoken_units(answer)
            and rule.get("answer", answer) == answer):
        return answer
    return ""


def _opening_rules(query, focus, item):
    """一般规则仅取完整正文。搜索摘要、相邻文章、日期栏和标题里的信息都不能补足原句。"""
    page = item.get("page") or {}
    if not _asks_weekday(focus) or page.get("status") != "read":
        return
    raw, title, url = page.get("text", ""), page.get("title", ""), page.get("url", "")
    if not can_relay(title) or not isinstance(url, str) or not isinstance(raw, str):
        return
    try:
        host = urlsplit(public_url(url)).hostname
    except SearchError:
        return
    article = raw.removeprefix(title + " ")
    if not focus.period:
        # 先检查整段有无第二个周休或临时闭馆，再取相邻原句。不能把同页不同场馆或不同通告拼起来。
        if item.get("url") != url:
            return
        closures = re.findall(r"(?:周|星期|礼拜)[一二三四五六日天][^。！？]{0,24}?(?:闭馆|闭园|休馆|暂停开放|不开放|休息)", article)
        if len(closures) != 1 or article.count("全年开放") + article.count("全年对外开放") != 1:
            return
    for excerpt in _sentences(article, clipped=bool(page.get("truncated") or len(raw) >= 3500)):
        if not re.search(r"周|星期|礼拜|週", excerpt):
            continue
        rule = dict(query=query, title=title, host=host, url=url, excerpt=excerpt, retrieved_at=page.get("retrieved_at"))
        if not focus.period:
            prefix, found, _ = article.partition(excerpt)
            heading = re.search(rf"(?:^|[。！？\n]|开放时间 +) *({re.escape(focus.topic)}全年(?:对外)?开放.{{1,130}})$", prefix)
            if not found or not heading:
                continue
            rule["annual"] = heading[1]
        if answer := opening_rule_answer(query, rule):
            yield dict(rule, answer=answer)


def _supplement(client, query, deadline, should_stop, policy):
    """固定机构目录仅作为已授权查询的补查，不增加搜索框改写次数或突破同一次检索截止时间。"""
    from .phone_sources import public_sources
    from .search_query import weather_query
    remaining = deadline - time.monotonic()
    if remaining < .25 or weather_query(query) is not None:
        return None
    stop = min(5., remaining)
    try:
        extra = public_sources(client, query, authorized=True, timeout=stop, should_stop=should_stop,
                               excluded=frozenset(policy.seen))
        return asyncio.run(asyncio.wait_for(extra, stop))
    except SearchCancelled:
        raise
    except (SearchError, OSError, TimeoutError):
        return None


def research_public(query, *, client=None, should_stop=None, attempts=2):
    """仅给已通过随身任务公开授权的检索入口。替代客户端不隐式接入其他网络来源。"""
    return research(query, client=client, should_stop=should_stop, attempts=attempts, official=client is None)


def research(query, *, client=None, should_stop=None, attempts=2, official=False):
    """至多两次只查公开问题。仅在已有两处可用正文并且没有分歧时提前返回。"""
    if not safe_query(query) or not safe_query(query := absolute_query(query)):
        raise SearchError("请把公开问题和私人资料分开。")
    check_search_cancelled(should_stop)
    if type(attempts) is not int or attempts < 1:
        raise SearchError("没有可用的公开检索次数")
    official = official is True and client is None
    if client is None:
        client = WebSearchClient(timeout=12)
    selected, requests, rules, stamp = [], [], [], ""
    focus = _focus(query)
    deadline = time.monotonic() + 16
    policy = (_Sources(focus, should_stop, official=official and attempts >= 3)
              if hasattr(type(client), "for_research") else None)
    if policy:
        client = client.for_research(policy)
    def collect(data):
        """补查与常规检索逐项复核同一原问，终止信号优先于已到达的旧结果。"""
        nonlocal stamp
        stamp = stamp or data.get("retrieved_at", "")
        for item in data.get("results", [])[:13 if policy else 5]:
            check_search_cancelled(should_stop)
            if ranked := _rank(focus, item):
                selected.append(ranked)
            rules.extend(_opening_rules(query, focus, item))

    for word in _queries(query, focus, attempts):
        check_search_cancelled(should_stop)
        remaining = deadline - time.monotonic()
        if not word or word in requests or remaining < .25:
            break
        if policy:
            client.timeout = min(remaining, client.timeout)
        requests.append(word)
        try:
            data = client.search(word, should_stop=should_stop)
        except SearchCancelled:
            raise
        except (SearchError, OSError, TimeoutError):
            continue
        check_search_cancelled(should_stop)
        collect(data)
        entries = _select(selected, cases=focus.kind == "案例")
        if any(row.get("venue_side") for row in entries):
            continue
        if focus.period and any(row["host"].endswith(_OFFICIAL) and row["quality"] == "正文"
                                and row["focused"] and (not focus.schedule or row.get("same_page"))
                                for row in entries) and not _dispute(entries):
            break
        if not Digest(entries, (), stamp).conflict and len({
                row["host"] for row in entries
                if row["focused"] and row["quality"] == "正文" and _spoken(row["excerpt"], "正文")}) >= 2:
            break
    check_search_cancelled(should_stop)
    entries = _select(selected, cases=focus.kind == "案例")
    required = 3 if focus.kind == "案例" else 1
    useful = sum(row["focused"] and row["quality"] == "正文" for row in entries)
    if official and policy and attempts >= 3 and useful < required and not _dispute(entries):
        if more := _supplement(client, query, deadline, should_stop, policy):
            collect(more)
            entries = _select(selected, cases=focus.kind == "案例")
        check_search_cancelled(should_stop)
    if focus.national:
        # 查全国安排时，有原发布机关的多项正文就使用原文，避免转载页的考勤举例混进日程。
        originals = tuple(row for row in entries if row["host"] in {"www.gov.cn", "gov.cn"}
                          and row.get("same_page") and row["quality"] == "正文" and row["focused"])
        if originals and not _dispute(entries):
            entries = originals
    rule = None
    if (rules and not any(row["focused"] for row in entries)
            and len({bool(_CLOSED.search(_fold(r["excerpt"]))) for r in rules}) == 1):
        rule = rules[0]
    return Digest(entries, tuple(requests), stamp, rule)
