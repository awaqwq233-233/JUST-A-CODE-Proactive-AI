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
    r"用量|配料|多少|多长|多大|有没有|还[有剩].{1,6}没有|什么[颜色形状材质]|还是|在哪|哪[里边]|写的|"
    r"是不是.{1,18}|是.{1,18}的[吧吗呀呢]$")


_MARK_ASK = re.compile(
    r"(?:标志|标记|标识|图标|图案|商标|logo|徽标|标牌|印记|标签).{0,25}"
    r"(?:(?:认|辨|看)(?:一?下|出|出来|得出|认)?(?:是)?(?:哪家|哪一?个|什么)的?|"
    r"(?:帮我|替我|麻烦你?|请你?|你来)(?:认一?认|认|辨认|看看|看一?下|辨一?辨)(?:下|一下|这|这个|它的)?)"
    r"(?:牌子|厂牌|品牌|商标)[吧啊吗呢呀么]?$")
_MARK_MEANING = re.compile(
    r"(?:前头|前面|眼前|面前|路边|门口|墙上|地上|脚下|旁边|左边|右边|[这那]里)的?这[个块枚张处]"
    r"[一-鿿]{0,14}(?:标志|标识|路标|指示牌|标记|图案|图标|符号)(?:是什么意思|表示什么|代表什么)[呀啊吗呢]?$")
# 实际可见的朝向、接触、越界和对齐，以被观察物和另一处参照为准。
_ORIENTED = re.compile(
    r"(?:现在|目前|眼下|这会儿|这[一台根把副个]|我.{1,8}(?:推|挪|摆|放|移|调|立|拿|装)).{0,15}"
    r"(?:是|还|有|正)?(?:朝|对|冲|抵|靠|压|搭|顶|挡|插|垂|卡|贴|伸|露|探|超|盖|碰|指|越|挂|落)"
    r"(?:向|了|着|在|住|到|过|出|进|对|上)?[一-龥]{1,16}?(?:还是.{1,14}|没有|吗|没|呢)$")
_POSITIONED_TEXT = re.compile(
    r"(?:[左右][上下]角?|[左右]半边|左侧|右侧|正中间|顶端|底部|最[上下左右]).{0,22}"
    r"(?:字幕|外文|英文|日文|韩文|法文|[这那]一?行字|字母|单词).{0,6}(?:意思|含义|怎么读|怎么念)")
_STATE = re.compile(
    r"(?:我|[这那])(?:刚才?|现在|已经|把|[个只台件扇]){0,3}(?:抽屉|柜门|门|窗户?|箱子|盖子|盖板|拉链|瓶盖|盒子)"
    r"(?:我|现在|刚才|已经|到底|还|是|真的){0,4}(?:推到底|关好|盖好|扣好|合好|拧紧|拉上|锁好|关上|合上|盖上)了?"
    r"(?:没有|吗|没|没[有关好])[啊呀呢]?$")
_MARKED_CALENDAR = re.compile(
    r"(?:挂历|月历|日历|台历)(?:上|这页|那页|上面).{0,16}(?:圈|画|标|勾|划|框).{0,10}"
    r"(?:几[号日]|哪天|星期几|周几|礼拜几)(?:(?:那天|那一天|当天|又|是|还有|的){0,3}(?:星期几|周几|礼拜几|几号))?[啊呢]?$")


def observed_detail(text):
    """把已完成的物理动作、阅读和属性问题限定在当前视图，不把用户已做过的动作再执行一遍。"""
    if (not isinstance(text, str) or not 7 <= len(text) <= 80 or incomplete_transcript(text)
            or not re.fullmatch(r"[一-鿿0-9a-zA-Z，,。？！?!、 ]+", text)):
        return ""
    from .phone_scene_scope import _SENSITIVE, _NOT_ASKING, _EYE, ordinary_topic, withdraws_observation
    from .phone_view_only import _WRONG_SOURCE, view_only_question
    key = visual_key(text)
    translated = bool(_POSITIONED_TEXT.search(key))
    if (not 6 <= len(key) <= 64 or withheld(key) or withdraws_observation(key)
            or ordinary_topic(key) and not translated):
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
    if (translated or _STATE.search(body) or _MARKED_CALENDAR.search(body)
            or _MARK_ASK.search(body) or _MARK_MEANING.fullmatch(body)):
        return body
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
    r"(?:的|有|摆着|放着|那|这)?|[这那](?:一?|两|几)[个只件块双盏台层瓶把排支条盏对袋粒颗根枚片本张页]")
_OBSERVABLE = re.compile(
    r"(?:还|一共|总共)?(?:剩下?|还有|装着|放着|亮着|摆着|有)?(?:几|多少)[个只双张件台片块排支瓶根盏颗枚本条把格袋盒本层辆]|"
    r"(?:还有|有没有|有没|放着|装着|装了|看得见).{0,7}(?:吗|没有|没)|"
    r"(?:是|能|可以)?(?:拿来|用来|用做|用作|用以)?(?:干[嘛吗]|干什么|做什么|干啥|有什么用)(?:的|途|处)?[啊呀呢]?$|"
    r"(?:到底|究竟)?(?:是[啥什]|叫什么)(?:么|东西)?[啊呢呀]?$|"
    r"(?:是|在|[上下]沿).{0,10}还是.{0,9}(?:之间|一侧|那边|这一边)$|"
    r"(?:哪一?[个只件双块台片边端头把条层份]).{0,7}(?:更|比较|看着|看起来|最).{1,8}$")
_PLACED_FOR_LOOK = re.compile(
    r"^我(?:刚才|刚|现在|已经)?把(?:这|那)?[两二三四五六2-6][只件张块个杯包根条支双把瓶盒片本][一-鿿]{1,8}"
    r"(?:摆|放|排|铺|搁|叠|举)(?:在|到)?(?:一块儿?|一起|一排|一边|并排|桌上|镜头前)了?"
    r"(?=(?:请|麻烦|帮我|你){1,3}(?:看|瞧|瞅|比))")


_PRESENTED = re.compile(
    r"(?:我|刚刚?|我刚|已经|又|现在|刚才|新)(?:把.{1,10})?(?:[拿搬取放送提拉举推摆拖挪移轮转调立装排堆放找带])"
    r"(?:回|到|开|起|过|在|出来|近|远|到近处|到眼前|正|好|稳|好了|到一起|到这边)(?:来|去|了)?|"
    r"(?:你|替我|帮我|麻烦你?|给我)(?:看一?看|看下|瞧一?瞧|瞅一?眼|读一?下|数一?数|报一?下|报个|告诉我)|"
    r"(?:眼下|眼前|现在|刚才|你看).{0,9}(?:上边|里面|侧面|液面|水位|顶端|尖上|上沿|下沿)")
_LOCATE = re.compile(
    r"(?:找不到|找不着|在哪[里儿]?|掉哪|放哪|搁哪|看不清).{0,20}"
    r"(?:颜色|样子|位置|形状)(?:和|跟|还有|以及)(?:位置|样子|颜色|形状)[啊呗呢吧]?$")
_FOCUS_AFTER = re.compile(
    r"(?:有没有|有|还剩|长出|冒出)[一-龥]{1,9}(?:了吗|了没有|没|吗)(?:你|请|麻烦你?)?(?:看|瞧|瞅)我"
    r".{1,14}[这那]一?[条根件枝只棵片株个块瓶台把支颗盏粒][一-龥]{1,13}$")


_DIRECTED_CAMERA = re.compile(
    r"^(?:给你看|你看|看|瞧|看下|看看)?(?:我|镜头|我把镜头|摄像头|我把摄像头)"
    r"(?:这会儿?|现在|正|正在|已经|刚刚?){0,2}(?:对着|朝着|对准了?|拍着|拍的|拍到的|拍到)"
    r"(?=[这那一-鿿]{1,16})")
_SURFACE_QUERY = re.compile(
    r"(?:[这那](?:上头|上边|上面|里头|一?[盒箱袋瓶包张罐本件双台个只])|(?:标签|包装|说明书|牌子)上)"
    r".{0,16}(?:写的?|印的?|标的?|(?:说明|标签|标识|标牌|图标|提示|须知|说明书)[上中里]?)"
    r".{0,16}(?:多久|多长|何时|几[个天周年次]|哪[个天种里]|什么|多少|有没有说|能不能|可以吗|行吗)")
_OFFERED_DETAIL = re.compile(
    r"(?:是|像|看着像|看起来像).{1,9}的[吧吗嘛呢啊]$|"
    r"(?:哪个|哪一?处|哪一?块|哪里|哪儿|哪边).{0,12}(?:空着|亮着|开着|关着|缺着|坏了|没[有放人]|还有|能用|有空)|"
    r"(?:该|要|得|还需要)(?:往.{1,4})?(?:转|挪|移|旋转|移动|按|调|拧|翻|推|拨)(?:几|多少|哪一?[个边侧头格])|"
    r"(?:了没(?:有)?|有没(?:有)?|了?吗)(?:你|请你?|帮我|给我|麻烦你?){1,3}(?:看|瞧|瞅)(?:一?眼|一?下)$")


_PHYSICAL = re.compile(
    r"我(?:手[里上中背心腕]|[脚身]上|眼前|面前|(?:正?在|现在|刚才?)?[拿抓握拎捏举提穿戴搭]着?的?[这那])|"
    r"镜子里|镜头[中里前]|画面[中里上]|[上面](?:绣|印|画|刻|贴|沾|挂)(?:着|的|了)")
_APPEARANCE_TEST = re.compile(
    r"(?:了没(?:有)?|(整齐|明显|平整|干净|[平亮脏松紧齐歪搭])不\1)(?:[啊呀呢嘛吗]|你[看瞧瞅].{1,10})?$|"
    r"(?:你[看瞧瞅]|[看瞧瞅]一?[看瞧瞅]).{1,26}(?:还是|[吗没][啊呀呢]?$)")


def inferred_observation(text, key):
    """经整句问法确认后，让本地话题弥补不熟悉的实物名称。只允许读图，不写入任务或查图。"""
    from .phone_semantic import suggestion
    from .phone_scene_scope import _SENSITIVE, _NOT_ASKING
    from .phone_view_only import _LIMITED, _WRONG_SOURCE, local_view_required
    proposal = suggestion(text)
    if not proposal or not 7 <= len(key) <= 56 or proposal.abstain >= .52:
        return False
    # 当前相机动作是取景背景，不能把“请拍、去保存、点开”当成这种背景。指路只读图，不代点。
    camera = _DIRECTED_CAMERA.match(key)
    location = (camera and proposal.topic in {"task", "view"} and re.search(
        r"(?:到|去|在|从|往)(?:哪儿|哪里|哪边|哪一?个|什么地方)(?:能|能找|可以|有|找|看|按|点|取|拿|选)", key))
    surface = _SURFACE_QUERY.search(key)
    if not location and (proposal.topic != "view" or proposal.margin < .16 and not surface):
        return False
    anchor = camera or _VIEW_LEAD.match(key) or _VIEW_LOCATION.search(key) or _PLACED_FOR_LOOK.match(key) or _PRESENTED.search(key)
    choice = (re.match(r"^(?:我)?(?:看着|看到|看见|看起来)(?:有|还剩)[一两二三四五六七八九几0-9](?:个|台|只|处|辆|组|格|排)", key)
              and re.search(r"(?:能|该|要|可以|应该)(?:往|去|到|用|放|选)?(?:哪[儿里边个一档种]|几号)", key))
    relation = (location or choice or surface or _ORIENTED.search(key) or _FOCUS_AFTER.search(key)
                or (_PHYSICAL.search(key) and _APPEARANCE_TEST.search(key)
                    and not _LIMITED.search(key) and not local_view_required(text))
                or (anchor or key.startswith(("那边的", "这边的", "前方的", "前面的"))) and _OFFERED_DETAIL.search(key))
    # “挪到旁边”只说明摆放位置，“旁边有人说”仍是第三方叙述。
    guard = re.sub(r"(?<=[挪移放推])(?:到|往)旁边|往旁边(?=[挪移放推])", "到一侧", key)
    observed = key[camera.end():] if camera else key
    if (not (relation or anchor and (_OBSERVABLE.search(key) or _LOCATE.search(key)))
            or not re.fullmatch(r"[a-zA-Z0-9一-鿿，,。？！!?、 ]+", text)
            or withheld(key) or _SENSITIVE.search(key) or _NOT_ASKING.search(guard)
            or _EXCLUDE.search(observed) or _WRONG_SOURCE.search(key)
            or re.search(r"查|搜|网上|拍|录|型号|品牌|牌子|外发|传给|命令|文档|帮我做|帮我拿|"
                         r"等会|如果|假定|比方|示例|传图|别的|一般|通常|教程|天[气空]|电影|游戏里|"
                         r"后天|明天|前天|故事里|听说|说了|提过|老师|有人|节目|请教|解释|为什么", observed)):
        return False
    return True
