"""区分一句话里的旁人叙述和用户自己的追问。任何保留片段都不能再交给工具规划器。"""

import re

from .dialogue import incomplete_transcript, visual_key
from .phone_request import withheld


_SOURCE = re.compile(
    r"^(?:刚才|刚刚|刚|刚才听|我听)?(?:有个人|有人|旁边的人|[他她]们?|店[主员]|同[事学]|"
    r"老师|家里人|我?[爸妈哥弟姐妹]|我?朋友|人家|老板|店家|销售员?)"
    r"(?:刚才|刚|还|刚刚|一直|跟我|对我|想){0,3}(?:说|讲|觉得|问(?:我们|我)?|猜|管)([a-zA-Z0-9一-鿿]{2,24})[，,。？！?!]+")
_COMMAND = re.compile(
    r"你|您|请|麻烦|帮|让我|叫我|让[他她]|问问|试试|要我|"
    r"搜|上网|查|发|叫(?!(?:新款|旧款|老款|限量款|初代|[一二三四五六七八九]代)[，,。？！?!])|喊|听到|"
    r"看一?下|看看|念|朗读|读一|重复|复述|原话|转述|说的|照着|说完|"
    r"不|没|拒绝|别(?!的)|禁止|只有|只[能可用]|先|不要|撤[销回]|停[下一止]|等[等我一]|取消|"
    r"允许|许可|授权|同意|敏感|隐私|私[人密]|保密|离线|本地|上传|发给|账号|个人|地址|密码|手机号|"
    r"实名|姓名|邮箱|身份证|电话|车牌|二维码|验证码|支付|收件|单号|链接|文件|记录|[0-9]{5}|"
    r"如果|要是|假[如设]|等会儿|回头|以后|将来|下次|明天|等到|需要时|再来|改天|接着|继续|命令|指令|"
    r"写着|显示|旁白|电视里|屏幕|视频|新闻|广播|教我|抄|例句|引用|模仿|翻译|练习|如何|怎样")
_DIRECT = re.compile(
    r"^(?:那|现在|还是|不过|这回|这次|再|到底|先|就){0,2}(?:你(?:给我|能|来|看|帮我|瞧|瞅|拿|按|用|上网|数|认|找|觉得|说)|"
    r"你?帮我|请你|麻烦你|替我|给我|我(?:还|就)?想知道)")
_TOPIC = re.compile(
    r"(?:[这那]句(?:话)?里?的?)?(?P<term>[a-z0-9一-鿿]{1,9}?)(?:指(?:的?是)?(?:啥|什么)|"
    r"怎么(?:解释|理解)|(?:是在|是)?(?:说|夸|指|表达)(?:的?是)?什么|是什么(?:意思|含义)|什么意思)"
    r"(?:你?(?:给我)?(?:讲讲|解释一?下))?[呢啊吗]?$")


def independent_question(text):
    """有停顿的陈述后，必须出现新的寻址。来源中含动作、限制、引用嵌套时不拆。"""
    if (not isinstance(text, str) or not 9 <= len(text) <= 84
            or not re.fullmatch(r"[a-zA-Z0-9一-鿿，,。？！!?、 ]+", text)
            or not (source := _SOURCE.match(text)) or _COMMAND.search(source[0])
            or incomplete_transcript(text) or withheld(visual_key(text))):
        return ""
    tail = visual_key(text[source.end():])
    if not 5 <= len(tail) <= 52 or withheld(tail):
        return ""
    # 新指代与请求可以由一处停顿隔开，但第三人的命令不能借用后面一个简短的“对不对”。
    if _DIRECT.match(tail):
        return tail
    if re.match(r"^(?:就|按|从|凭|照着|对着).{2,16}?(?:你(?:看|说|觉得)|请你|帮我|麻烦你)", tail):
        return tail
    return ""


def discussing_words(text):
    """在转述后问一个刚刚说过的词，只给对话资格，引用本身不取得任何动作权限。"""
    if (not isinstance(text, str) or not 9 <= len(text) <= 84
            or not (source := _SOURCE.match(text)) or incomplete_transcript(text)):
        return False
    question = visual_key(text[source.end():])
    question = re.sub(r"^(?:我(?:还|也)?不(?:太)?(?:知道|明白|理解|懂)|我想问一下)", "", question)
    topic = _TOPIC.fullmatch(question)
    return bool(topic and topic["term"] in source[1] and not _COMMAND.search(topic["term"]))


def clarified_detail(text):
    """只问可见事实。涉及他人的判断不能预填答案，省略的计数对象须是前一句的完整问题。"""
    tail = independent_question(text)
    if not tail:
        return ""
    from .phone_scene_scope import _SENSITIVE, _NOT_ASKING
    if (_SENSITIVE.search(tail) or _NOT_ASKING.search(tail)
            or re.search(r"搜|拍|查|认一?下|型号|机型|牌子|品牌|同款|款号|读给|再说|别|不许|不想|不要|"
                         r"不用|不行|不必|不看|放弃|过会|原样|算了|下次|清空|关机|重启", tail)):
        return ""
    source = _SOURCE.match(text)[1]
    if re.fullmatch(r"你?(?:帮我|替我|给我)?数(?:一?数|一?下|一?遍|清楚)[吧啊呀吗]?", tail):
        if re.fullmatch(r"(?:面前|眼前|对面|旁边|镜头[里前]|画面[上中里]|[这那]).{1,12}"
                        r"(?:有几|有多少|几|多少)[个条支排层辆台件颗只扇把根][一-鿿]{1,6}", source):
            return "只看当前画面数一数" + source
    if re.fullmatch(r"你?(?:帮我|替我|给我)?看(?:看|一?下)(?:现在)?还有没有[啊吗]?", tail):
        mark = re.fullmatch(r"(镜头[里前]|画面[上中里]|眼前|面前)有(?:一?[点个条片块])?([一-鿿]{1,6})", source)
        if mark:
            return mark[1] + "现在还有没有" + mark[2]
    if (re.search(r"我(?:拿|举|指|手)|我[面眼]前|眼下|眼前|画面|[这那][个条根件块只张瓶支盒]", tail)
            and re.search(r"(?:什么|哪种|啥)(?:材料|材质|颜色|形状)|平行吗|歪[了着]?吗|对齐[了吗]|有几|多长|多少[张只条辆]", tail)):
        return tail
    return ""


_SURFACE = re.compile(r"(?:[纸板牌墙门字表瓶袋箱盒衣身页签]|卡片|机身|包装|标签|车身|底座|铭牌|表面|牌子)(?:上|里|的)")
_TEXT = re.compile(r"(?:第|最后|头|前|后|最[上下]|左边|右边|那|这)[一二三四五六七八九十两\d]*[行列排个段页]?的?"
                   r"(?:字|单词|字母|文字|符号|数字|拼音|拼写|内容)|写的|有字|印的|哪一?行|哪一?页")
_COMPLETED = re.compile(
    r"我(?:刚才|刚|才|已经|现在|刚刚|正|正在)?(?:把(?:手上|手里|面前)?(?:的|这|那|我|一|个|张|本|只|件|页|副|套|块|根){0,5}"
    r"(?:(?:背|挎|书|手提|双肩|单肩|旅行|公文|帆布|购物)?[包袋]|[工纸笔饭铅物药餐塑木铁鞋线礼]?[箱盒柜]|"
    r"菜单|食谱|菜谱|地图|报纸|杂志|图册|[书本纸]|册子|说明书|海报|手册|宣传页|折页|传单|图纸|票据)"
    r"(?:给|都|又)?(?:打|摊|翻|展|拆|掀|拉)开了|"
    r"(?:打|摊|翻|展|拆|掀|拉)开的(?:这|那)[本张页个只件幅]?(?:菜单|食谱|菜谱|地图|报纸|杂志|图册|书|册子|说明书|海报|手册|宣传页|折页|传单|图纸|票据))")
_FRESH_VIEW = re.compile(r"(?:[这那][一-鿿]{0,5}|[一-鿿]{1,4}色[这那]?[件套只个块台])(?:我)?(?:暂时|先)?(?:不用|不要|不必)看了?"
                         r"(?=我(?:现在|刚刚?)?把[一-鿿]{1,10}(?:拿|放|举|转|挪)(?:到|在)(?:你|镜头|摄像头|眼)前)")
_NO_LOOKUP = re.compile(
    r"^(?:(?:具体)?(?:型号|机型|牌子|品牌)(?:你)?(?:暂时|先)?(?:不必|不用|不要|别)(?:再|去|上网)?(?:找|认|查|搜)|"
    r"(?:先|你)?(?:不用|不必|别|不要)(?:再|去|上网)?(?:找|认|查|搜)(?:一?下)?(?:谁家出的|什么牌子|品牌|型号|机型|牌子|厂家))了?"
    r"(?=我(?:想|要)|帮我|你|看|瞧|请|只|就|给我|直接|说)")
_READ_INSTEAD = re.compile(
    r"(?P<body>.{4,38}?)(?:只|光|就|仅)(?:读|念)(?:出[来去]|一?下|上面的字)(?:给我)?(?:就[行好]|就可以)?"
    r"(?:不需要|不用|别|不要)(?:再|去|上网|联网){0,3}(?:认|查|识别|搜)(?:型号|机型|品牌|牌子)[了吧啊]?$")
_EXCLUDE = re.compile(
    r"同意|允许|许可|授权|拒绝|不同意|谁[让叫]|让我|[让叫]你|别管|不(?:要|想|能|让)[给看]|没(?:有)?[要让叫]|"
    r"电脑|硬盘|内存|蓝牙|无线网|进程|mac|cpu|电量|天气|预报|带伞|下雨|风力|气温|摄氏度|"
    r"拍|程序|应用|系统|本机|机型|型号|同款|款号|货号|生产商|品牌|在线|搜|查[价一找询下]|上网|"
    r"请勿|不要|不想|不让|不必|不需要|不准|不用|禁止|不许|别(?!的|字)|算了|稍后|先放|撤[回销]|收回|"
    r"另一[个项]任务|关掉|删除|邮件|地址|打印|命令|请[他她]|屏幕|桌面|窗口|文件|相册|聊天|"
    r"有人|别人|[他她]们?|人家|同事|朋友|老师|同学|小朋友|讲[过一]|让我|说[过的]|我听|为什么|如果|"
    r"原理|一般|通常|改写|翻译|故事|对话|请问.{1,12}怎么操作|[上昨前]次|昨天|下回|下次|以后|等我")
_DETAILS = re.compile(
    r"几[个张块只包根排行列]|有几|有字|上面|哪[一几]?[个种张条排行家]|是什么|是.{1,8}吗|"
    r"用量|配料|多少|多长|多大|有没有|还[有剩].{1,6}没有|什么[颜色形状材质]|还是|在哪|哪[里边]|写的")


def observed_detail(text):
    """把已完成的物理动作、阅读和属性问题限定在当前视图，不把用户已做过的动作再执行一遍。"""
    if (not isinstance(text, str) or not 7 <= len(text) <= 80 or incomplete_transcript(text)
            or not re.fullmatch(r"[一-鿿0-9a-zA-Z，,。？！?!、 ]+", text)):
        return ""
    from .phone_scene_scope import _SENSITIVE, _NOT_ASKING, _EYE, ordinary_topic, withdraws_observation
    from .phone_view_only import _WRONG_SOURCE, view_only_question
    key = visual_key(text)
    if not 6 <= len(key) <= 64 or withheld(key) or ordinary_topic(key) or withdraws_observation(key):
        return ""
    dismissed = _FRESH_VIEW.sub("", _NO_LOOKUP.sub("", key), count=1)
    reading = _READ_INSTEAD.fullmatch(dismissed)
    body = reading["body"] if reading else dismissed
    # “我把袋子打开了”只用于判断场景，去掉它以后仍须单独检查有没有操作、敏感字段或第二个意图。
    context = _COMPLETED.match(body)
    check = body[context.end():] if context else body
    if (not check or _SENSITIVE.search(check) or _EXCLUDE.search(check)
            or _WRONG_SOURCE.search(check) or _NOT_ASKING.search(check)):
        return ""
    if view_only_question(text):
        return ""
    if reading:
        if _SURFACE.search(body) and _TEXT.search(body):
            return "只读画面上指定文字" + re.sub(r"^(?:看一?下|瞧一?下|看看?|瞧瞧?)", "", body)
        return ""
    if context and _DETAILS.search(check):
        return body
    if key != body and _DETAILS.search(body) and (_EYE.search(body) or re.search(r"我这[件条根个只张块]", body)):
        return body
    if (_SURFACE.search(body) and _TEXT.search(body)
            and re.search(r"你(?:来|帮我)?[看瞧读念]|请你|帮我|给我|是(?:啥|什么)|写[的着]什么", body)):
        return body
    if ((object_name := _EYE.search(body)) and _DETAILS.search(body)
            and re.search(r"(?:你|麻烦|请)[看瞧].{1,12}[这那]", body[object_name.end():])):
        return body
    return ""


_VIEW_LEAD = re.compile(
    r"^(?:就|请你?|你|能不能|麻烦你?|给我|替我|帮我|帮忙|帮着|可以|先){0,4}"
    r"(?:看|瞅|瞧|数)(?:一?眼|一?看|一?下|一?瞧|一?瞅|一?数|一下子|一遍)")
_VIEW_LOCATION = re.compile(
    r"(?:我(?:的|手边|现在)?|就)?(?:眼前|面前|跟前|脚边|手里|手上|桌面?上|镜头[下里前]|画面[中里上])"
    r"(?:的|有|摆着|放着|那|这)?|[这那](?:一?|两|几)[个只件块双盏台层瓶把排支条盏对袋]")
_OBSERVABLE = re.compile(
    r"(?:还|一共|总共)?(?:剩下?|还有|装着|放着|亮着|摆着|有)?(?:几|多少)[个只双张件台片块排支瓶根盏颗枚本条把格袋盒本层辆]|"
    r"(?:还有|有没有|有没|放着|装着|装了|看得见).{0,7}(?:吗|没有|没)|"
    r"(?:是|能|可以)?(?:拿来|用来|用做|用作|用以)?(?:干[嘛吗]|干什么|做什么|干啥|有什么用)(?:的|途|处)?[啊呀呢]?$|"
    r"(?:哪一?[个只件双块台片边端头把条层份]).{0,7}(?:更|比较|看着|看起来|最).{1,8}$")
_PLACED_FOR_LOOK = re.compile(
    r"^我(?:刚才|刚|现在|已经)?把(?:这|那)?[两二三四五六2-6][只件张块个杯包根条支双把瓶盒片本][一-鿿]{1,8}"
    r"(?:摆|放|排|铺|搁|叠|举)(?:在|到)?(?:一块儿?|一起|一排|一边|并排|桌上|镜头前)了?"
    r"(?=(?:请|麻烦|帮我|你){1,3}(?:看|瞧|瞅|比))")


def inferred_observation(text, key):
    """经整句问法确认后，让本地话题弥补不熟悉的实物名称。只允许读图，不写入任务或查图。"""
    from .phone_semantic import suggestion
    from .phone_scene_scope import _SENSITIVE, _NOT_ASKING
    from .phone_view_only import _WRONG_SOURCE
    proposal = suggestion(text)
    if (not proposal or proposal.topic != "view" or proposal.margin < .16 or proposal.abstain >= .52
            or not 7 <= len(key) <= 56 or not _OBSERVABLE.search(key)
            or not (_VIEW_LEAD.match(key) or _VIEW_LOCATION.search(key) or _PLACED_FOR_LOOK.match(key))
            or not re.fullmatch(r"[a-zA-Z0-9一-鿿，,。？！!?、 ]+", text)
            or withheld(key) or _SENSITIVE.search(key) or _NOT_ASKING.search(key)
            or _EXCLUDE.search(key) or _WRONG_SOURCE.search(key)
            or re.search(r"查|搜|网上|拍|录|型号|品牌|牌子|外发|传给|命令|文档|帮我做|帮我拿|"
                         r"等会|如果|假定|比方|示例|传图|别的|一般|通常|教程|天[气空]|电影|游戏里|"
                         r"后天|明天|前天|故事里|听说|说了|提过|老师|有人|节目|请教|解释|为什么", key)):
        return False
    return True
