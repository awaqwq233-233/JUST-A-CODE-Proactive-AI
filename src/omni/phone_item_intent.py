"""整句解析实物查款。铺垫、所指、外观、诉求分别消耗，不能截下一段重新当指令。"""

import re


# 限定取景指代与实体词的组合。前置的铺垫必须明确不涉及拍摄、联网或披露许可。
_PLACE = (r"(?:我?的?(?:眼前|面前|手[里上中]|脚[上下边])|"
          r"(?:我|你)?(?:镜头|画面|照片|图)(?:里[面头]?|上|中|前)|"
          r"(?:架子|桌子?|桌面|柜子?|台子?|货架|床|墙|门|窗|沙发)(?:旁边?|顶上?|上面?|边上?|中间|下[方面]?)|"
          r"(?:正?前[面方]|对面|左边|右边|中间|旁边|正中间)|"
          r"我(?:现在|正|正在|刚刚?)?(?:拿|举|握|提|戴|穿|指|用)着|"
          r"(?:我|你)?(?:现在|正|正在)?(?:拍|看)到|(?:我|你)?(?:正|正在)?对着)")
_POINT = re.compile(rf"(?:(?:就?在)?{_PLACE}的?)?(?:[这那](?:一?[个台把块部件辆副只套根对双支款盏架张条])?)?")
_PART = (r"(?:前面|后面|正面|背面|底部|底下|侧面|顶部|外壳|外形|外观|轮廓|造型|样子|"
         r"鞋面|鞋舌|鞋底|表盘|表圈|镜头|机身|按键|标志|商标|标签|铭牌|瓶身|笔夹|车头|琴头|手柄)")
_EXTRA = re.compile(r"(?:门锁|车锁|锁|锁具|电缆|充电线|数据线|网线|电源线|转接线|耳机线|手表|钢笔|"
                    r"电动螺丝刀|螺丝刀|剃须刀|吹风机|折叠自行车|缝纫机|电动工具|"
                    r"洗碗机|净水器|除湿机|电动牙刷|榨汁杯|冲牙器|蒸汽熨斗|电动滑板车|电动自行车|"
                    r"手冲壶|手摇磨豆机|平衡车|电纸书|洗衣液|跑步机|筋膜枪|网球拍|羽毛球拍|滑雪镜)")
_STYLE = re.compile(r"(?:(?:新款?|旧款?|老式|小型?|大号|迷你|手持|便携式?|无线|有线|运动|智能|折叠式?|"
                    r"电动|蓝牙|黑色?|白色?|蓝色?|红色?|银色?|绿色?)的?){1,2}")
_SUBJECT = re.compile(r"[a-z0-9一-鿿]{1,18}")
_INTRO = re.compile(
    rf"(?:(?:先|现在|暂时)?(?:不(?:急着)?(?:下单|买|看价格)|(?:价格|价钱)(?:先)?不急)|"
    rf"(?:我)?把(?:[这那]?[辆把台个只]?{_PART}|(?:吉他|相机|手机|车|表)的?{_PART})"
    rf"(?:转过来|翻过来|对准镜头|对着镜头)了?|"
    r"我(?:刚才|刚刚)说(?:不查了|不用查了)现在(?:想想)?还是(?:帮我)?(?:查|搜)一?下|"
    r"不用(?:读|念)(?:上面?的?)?(?:标签|铭牌)(?=(?:直接)?(?:按|照|拿|用|根据)))")
# 只在完整正向动词之前接受方法或媒介，不能把“只在本机看”消掉。
_METHOD = re.compile(
    rf"(?:光?看|就凭|对着|照着?|按|凭|根据|拿|用|从)(?:(?:现在|你|我|已经|刚才|拍到|看见|看到){{1,3}}的?|"
    rf"这(?:个|张|幅)?)?(?:{_PART}|画面|图片?|照片|相片)(?!里|上(?!网)|中|前)")
_REQUEST = re.compile(r"(?:麻烦你?|请问|请你?|你能不能|能不能|可不可以|能否|你能|你|能|先|可以|直接|"
                      r"帮我|替我|给我|帮忙|顺便|到底|究竟|现在|再|去|上网|网上|联网)")
_CHECK = re.compile(r"(?:([找查搜认看比瞧辨])一?\1|"
                    r"(?:比对|对照|辨认|查找|确认|识别|搜索|查询|辨别|核对|认|看|查|搜|找|比)"
                    r"(?:个|一?下|得?出来?|得到|到|清楚)?)")
_WANT = re.compile(r"(?:(?:我)?(?:只|就|还)?想(?:要|知道|问一?下|弄清楚?|了解|确认)|"
                   r"(?:都|再)?(?:告诉我|说一?下|报一?下)|给我|就说)")
_EVIDENCE = re.compile(
    rf"(?:的?{_PART}(?:(?:挺|特别|很|比较|有点)(?:特殊|特别|少见|眼熟|独特|奇怪)的?|"
    r"(?:都|已经)?(?:磨花|磨掉|模糊|磨损|掉色|褪色|看不清|被挡住)了?|"
    r"(?:在|藏在)(?:底下|背面|侧面|底部|里面|后面))|"
    r"(?:跟|和)我(?:原来|以前|之前)用的(?:很像|一样|差不多)|"
    r"(?:的)?(?:商标|铭牌|标签|字|标志|型号)(?:看不清|掉了|不见了))")
_MODEL = re.compile(r"(?:(?:具体|准确|完整|详细|确切)?(?:产品|设备)?(?:机型|型号|款号|款名)|"
                    r"哪一?款(?:的)?|第?(?:哪一?|几)代(?:的?哪一?款)?|哪个系列的?哪一?款)")
_INQUIRY = re.compile(
    r"(?:它的?|的|到底|究竟|具体|准确|完整|确切|是|叫|属于|什么|啥|哪一?个|"
    r"(?:品牌|牌子|厂牌)(?:和|跟|以及|及|的)?|同款的?|这[个台把部块只])")
_END = re.compile(r"(?:(?:都|分别)?(?:是什么|是啥|叫啥|叫[什甚]么|想知道|告诉我|给我|说一?下|给我说说))?"
                  r"(?:就(?:行了?|够了?|可以了?|好))?(?:的|来着)?[呗啊呢吗嘛呀吧哈]?$")
_MARKER = re.compile(r"型号|款号|机型|款名|哪一?款|哪一?代|第几代")
_ASK = re.compile(r"什么|啥|哪|几代|请问|帮|能不能|能否|告诉我|查|搜|找|核对|比对|辨|识别|认|想知道|想弄清|[吗呢呗]")
# 不将引号、表格、路径、带控制字符的内容先清洗再批准。完整性/转述还要经入口复核。
_ILLEGAL = re.compile(r"[“”\"'‘’「」『』《》<>【】()（）:/\\@#$%=+\x00-\x1f]|[：；;]")


def _item(word, valid_subject):
    """实物名称只来自受控词表，禁止以形容词或量词本身充当实物。"""
    if not _SUBJECT.fullmatch(word) or word.startswith(("这", "那", "它")):
        return False
    if word == "表" or _EXTRA.fullmatch(word) or valid_subject("这个" + word):
        return True
    if style := _STYLE.match(word):
        noun = word[style.end():]
        return bool(noun and (_EXTRA.fullmatch(noun) or valid_subject("这个" + noun)))
    return False


def _lead(key, *, wish=False):
    """消耗可交换次序的礼貌语、看图方式和查证动作，限制循环次数且不跳过未知成分。"""
    for _ in range(10):
        match = _METHOD.match(key) or _REQUEST.match(key) or _CHECK.match(key) or (wish and _WANT.match(key))
        if not match:
            break
        key = key[match.end():]
    return key


def _end(key):
    """只有一个型号诉求，可以在之后补充同一个外形查证方式。"""
    if _END.fullmatch(key):
        return True
    if key.startswith(("我得", "我要", "我想")):
        # 说话人自己要配耗材只说明查款原因。委托代购、下单或查询其他商品都不能通过。
        return bool(re.fullmatch(r"我(?:得|要|想)按(?:机型|型号)去?(?:配|买|找)(?:配件|刷头|耗材|零件)", key))
    tail = _lead(key, wish=True)
    if tail == key:
        return False
    return bool(re.fullmatch(r"(?:(?:具体|完整|准确)?(?:型号|款号|机型))?(?:就行|就好)?[吧嘛呢呗啊]?", tail))


def _goal(key):
    """实体后可描述外观或无字原因。剩余部分必须是查证同一物品的完整问句。"""
    key = _EVIDENCE.sub("", key, count=1) if _EVIDENCE.match(key) else key
    key = re.sub(rf"^(?:的?(?:照片|图片|{_PART})|(?:还|也)?(?:能|可以)?(?:查|找|搜)到同款吗|(?:到底|具体)?是哪一?个版本)", "", key, count=1)
    key = _lead(key, wish=True)
    for _ in range(7):
        if field := _MODEL.match(key):
            return _end(key[field.end():])
        prefix = _INQUIRY.match(key)
        if not prefix:
            return False
        key = key[prefix.end():]
    return False


def contextual_model(text, key, valid_subject):
    """左侧交代取景或查证，右侧索要型号。原话仅作判断，不拿消去铺垫后的词串上网。"""
    if (not 5 <= len(key) <= 64 or not _MARKER.search(key) or not _ASK.search(key)
            or _ILLEGAL.search(text) or "序列号" in key or "按本地" in key
            or re.search(r"[这那]一?张表", key)
            or re.search(r"光看|就凭", key) and not re.search(r"搜|上网|联网|网上|帮我找一?下", key)):
        return False
    body = _INTRO.sub("", key, count=1) if _INTRO.match(key) else key
    left = _lead(body, wish=True)
    # “照我眼前这台机器的样子查”在实体两侧同时说明媒介。
    left = re.sub(r"^(?:拿|按|照着?|根据|用|把)(?=我|这|那|眼前|镜头|画面|桌|架|左|右|前)", "", left)
    head = _POINT.match(left)[0]
    noun = left[len(head):]
    if head:
        noun = re.sub(r"^我(?:正|正在|现在)?(?:举|拿|握|戴|穿|指)着的", "", noun)
    # 问句末尾的“哪一款某物”只可复用本次转向镜头的同一类实物。
    if not head and body != key and "镜头" in key:
        if post := re.fullmatch(r"是哪一?款(.{1,12})[吗呢吧]?", left.rstrip("吗呢吧")):
            return _item(post[1], valid_subject) and post[1][-2:] in key[:len(key) - len(body)]
    if not head and not re.match(r"^(?:请你?)?你?看", body):
        return False
    # 从问题分界往回验证名词，不在整句中搜索任意可识别名词。
    for split in range(1, min(len(noun), 19)):
        if _goal(noun[split:]) and _item(noun[:split], valid_subject):
            return True
    return False


_PRODUCT_ID = re.compile(
    r"型号|机型(?!号)|车型(?!号)|货号|款号|款名|同款|哪一?[款版]|叫(?:什么|啥)款|第?(?:哪一?|几)代|原款|哪一?个系列|"
    r"(?:商品|产品|原厂|套装|款式)编号|厂家.{0,6}(?:叫什么|起了?啥名)")
_HERE = re.compile(
    r"(?:眼前|面前|跟前|手上|手里|脚上|脚边|桌上|图里|画面|照片|外观|外形|机身|面板|[前背侧正]面|镜头|"
    r"这(?:玩意儿?|东西|一?面|边|儿|里)|[上下左右]面?那[只台个把辆]|我刚对准|给你看的是|"
    r"[这那](?:是|[一台部只支对顶件辆个副把块双款套盏条瓶张架本台种颗盒根]|[a-z]+)|"
    r"(?:我|你)(?:正|正在|现在)?(?:对着|指|拿|看见|看到|握|戴|穿|举|拍到))")
_IDENTIFY = re.compile(
    r"(?:具体|准确|确切|什么|啥)(?:机型|型号|款名|款号)|(?:能|帮我|你|替我|麻烦).{0,14}(?:确定|确认|认得|分辨|分清|对对图)|"
    r"(?:给我|找找|查查|看看|求个|想知道).{0,9}(?:哪代|哪款|哪一款|哪一?版|款名|款号|型号)|"
    r"(?:帮我|给我|麻烦|能不能|能否|能|你|我(?:还|就)?(?:想|要)|可以)(?:.{0,9})(?:认|查|找|看|报|搜|知道|问|弄清)|"
    r"(?:按|照|通过|凭|用|拿|根据|从).{1,12}(?:比对|对一对|查|找|搜|认)|"
    r"帮忙[查搜找]|查一?查|搜一?搜|(?:上网|网上)(?:查|搜|找|比对|核对)|(?:请你?|帮忙|麻烦你?)?(?:按|凭|根据).{1,9}(?:查|找|搜)|"
    r"(?:到底|究竟|具体|是|叫|属于)(?:什么|啥|哪一?[个款]|第几代)|(?:我想知道|我要|我问的是|告诉我).{1,12}(?:型号|机型|货号|同款)")
_BLOCK = re.compile(
    r"我自己|我来[查搜找]|自己来|不|没|勿|禁止|拒绝|别(?!的|致)|算了|当我|取消|暂停|停[停下止一]|放一放|"
    r"继续|接着|以后|条件|同意|允许|务必|保密|就[用在]|就这台设备上|只(?:根据|按|在|靠|凭|通过)|只是在|只有|"
    r"前天|昨天|明天|上回|上次|前一|上一|之前|先前|下回|有空|听见|听到|别人|隔壁|喊|"
    r"另外|顺带|顺手|再帮|再讲|再给|然后|一起查|还有|新闻|附件|账号|口头|回忆|只要|"
    r"内存|处理器|cpu|显卡型号|系统|进程|电脑的.{0,5}型号|电量|续航|容量|重量|材质|有啥用|功能|"
    r"翻成|练习(?:说|发音|口语|读)|这句话|那句话|仿照|代替|背诵|原样|把话|我想让|我让|笑话|改一?下|"
    r"^(?:哎|嘿|喂|那个)?(?:大哥|小[王李张周陈杨吴林黄马赵徐刘钱孙许胡何梁蔡郭杜白明刚红方郑高朱丁沈晓]|师傅|同学|老师|老板|店员)|"
    r"稍后|缓[缓一]|等我|[等等稍待]一?下|回头|以后再|下次|明天[再请]|先放|收回|先跳|先缓|先搁|"
    r"等.{0,8}(?:再|才)|再说吧|待会|之后再|改主意|刚才.{0,5}(?:问|说|拍|那)|上次|原先的|以前的|前一张|"
    r"说明书|标签上|铭牌上|先读|只读|只[看听能准用许凭需]|仅|光看|本机|本地|离线|保留在|上传|外传|"
    r"发送|传给|传到|上[传载]|发[到群给出]|邮[件箱]|存[图档进下为到]|截图|拍下来|录下|分享|手机上|应用里|"
    r"登录|机主|号码|序号|账号|住址|单号|住户|支付|口令|敏感|私[人密]|保密|授权|许可|隐私|位置|联系人|"
    r"打印|下载|生成|整理|复制|粘贴|记[一住下]|表格|清单|报告|提醒|闹钟|任务|下单|购买|订购|预订|"
    r"下单|帮我买|加购物车|价格|报价|多少钱|链接|参数|哪买|维修|保修|怎么用|打开|关闭|接着|顺便|"
    r"比较|对比|各自|两边|多个|所有|这些|那些|分别|这俩|哪两|哪几|[两三四五六七八九\d][台件支辆部只款块双套架]|"
    r"怎么说|怎么查|怎么搜|教我|方法|步骤|准确率|解释|为什么|为啥|通常|一般|什么叫|是什么意思|意思是|"
    r"讨论|哪种更|适合|推荐|发音|对话|翻译|改写|造句|打比方|举例|形容|故事|例句|说明一下|区别|"
    r"假[如设]|如果|要是|来自|朗读|引用|扮演|模拟|广播|电视[里中]|广告|收音机|视频|画里|写着|念出来|"
    r"(?:对|跟|和).{0,5}说|(?:他|她|同事|朋友|家人|有人|别人|顾客|店员|老师|同学).{0,5}(?:问|讲|说|喊|发)|"
    r"对方|你们|同事|别人|转述|回答[他她]|念给[他她]|问我|叫[你我]|(?:发来|收到)一?句|他[问说]|她[问说]|"
    r"(?:^|[呀啊])(?:哥|爸|妈|姐|叔|妹妹|孩子|小[一-鿿]|老[一-鿿])(?:你|帮|来|这|那|听)|"
    r"[\d]{5}|[a-z]{15}|[a-z]+[0-9]+[a-z0-9]{5}")
# 外观缺字与能否识别不是授权否定。只折叠固定短语，不消去后面的条件和第二项动作。
_NEUTRAL = re.compile(
    r"是不是|认不认识|看不看得出|认不认得|分不分得清|(?:看见|看清楚?|看到)没(?=你|能|按|凭|帮我)|"
    r"没(?:有)?(?:刻|写|印|标)字|(?:包装|盒子|箱子)(?:已经)?找不着了|"
    r"(?:照片|包装|盒子|箱子|商标|标牌)(?:已经|都)?(?:丢失|找不到)了|"
    r"能不能|可不可以|行不行|(?<=哪一款)不$|(?<=款名)不$|(?<=型号)不$|(?:我)?不(?:晓得|知道|记得|清楚)|"
    r"(?:我)?没(?:见过|看清|找到|留着|认出)|没有?(?:字样?|标志|标识|商标|铭牌|标签|包装|说明书)|"
    r"(?:看|认|分辨)不(?:清楚?|出来?)|挺?特别|识别|辨别|分辨")
_SKIP_SHOPPING = re.compile(
    r"^(?:哎|唉|诶|那)?(?:算了)?(?:你|先|暂时|现在)?(?:不用|不要|不必|别|不)(?:帮我|替我|给我)?"
    r"(?:问|看|比|找|搜|查|管)(?:一?下)?(?:价[格钱]?|报价|售价|折扣|优惠券?|平替|替代品|便宜的?)了?[啊呀哈]?"
    r"(?=(?:就|还是|只|请|麻烦|帮我|你|直接|现在){0,4}(?:拿|按|照|凭|根据|用|找|查|搜|认|上网|联网))")


_CLOSE_ID = re.compile(
    r"(?:(?:具体|完整|官方|详细|分别|都)?(?:全称|名称)?(?:是什么|是啥|怎么写|叫啥|是什么名字|哪一个|叫什么|"
    r"(?:告诉我|给我)(?:就行)?|读给我|说一?下|念给我|给我说说|说清楚|报给我|就行|就好|能确定吗)?)"
    r"(?:来着|了|的)?[啊呀吗呢吧呗嘛哈]{0,2}$")
_RESULT = re.compile(
    r"(?:你)?(?:能不能|能否|可不可以)(?:查|搜|找|看|认|确认|识别|分辨)(?:得?出来?|到|清楚)[啊呀呢]?$|"
    r"(?:你|帮我|麻烦你?|能不能|能否|能|给我|替我|再|先|拿|用|上网|在网上){0,4}"
    r"(?:(?:凭|按|照|根据)(?:它的|这个|这张)?(?:样子|外形|图片|外观|照片)(?:上网|去)?)?"
    r"(?:(?:[查找搜认看]|确认|确定|核实|辨认|识别|对照|核对)(?:一?下|(?:清楚|得?出来?|到)(?=吗|呢|给我|告诉我))|试试)"
    r"(?:给我|告诉我|就行)?[吗呢吧啊呗呀]?$")
_REASON_TAIL = re.compile(
    r"(?:我(?:才|就)?好(?:去)?(?:找|查|买|配)(?:备件|配件|手册|说明书|零件|耗材)|我回头告诉[他她]|"
    r"我(?:刚刚?|已经)(?:对准|转过来|翻过来|放好|摆正)了)$")
_CHANGE_ITEM = re.compile(
    r"^(?:暂时|现在|先)?(?:不|不用|别|不要)(?:先|再|去)?(?:找|看|管)"
    r"(?:那[台个把支根条只副件块])?([一-鿿]{1,10}?)了?[，,。！？!?]+")
_SNAP_SEARCH = re.compile(
    r"(?:请你|麻烦你|你|给我|帮我)拍一?张(?:照[片相]?|图)?(?=(?:帮我|替我|给我|按图|上网|去){0,3}"
    r"(?:搜|查|找)(?:[搜查找]|一?下)?(?:这[套只件个台]|同款|原款|产品|商品|套装|型号|款号|货号))")
_LAST_CHECK = re.compile(
    r"[啊呀嘛呢]?(?:请|你|能不能|可以|能|给我|帮我|帮忙|麻烦|用|从|按|根据|看|去|上网|联网){0,6}"
    r"(?:(?:板面|表面|侧面|外壳|正面|背面|这个)?(?:外观|外形|照片|画面|图案|图片)来?)?"
    r"(?:看一?下|查一?下|搜一?下|找一?下|查一?查|搜一?搜|比对一?下|核对一?下|确认一?下)"
    r"(?:(?:它的?)?(?:外壳|机身|面板|按键|镜头)(?:和(?:外壳|机身|面板|按键|镜头))?(?:位置|布局|样式|形状)?)?"
    r"[吗呢啊吧呗]?$")


def _closed_question(key, valid_subject):
    """最后一个型号字段必须完成本次问题，不能把后续动作或材质、读数等附加问题吞进查款。"""
    identities = list(_PRODUCT_ID.finditer(key))
    if not identities:
        return False
    last = identities[-1]
    tail = key[last.end():]
    if _CLOSE_ID.fullmatch(tail) or _LAST_CHECK.fullmatch(tail) or _RESULT.fullmatch(tail):
        return True
    if tail == "不" and re.search(r"(?:认得|能|看得出).{0,14}(?:机型|型号|款名|哪一?款)$", key[:-1]):
        return True
    if last[0].endswith(("款", "代")) and tail.endswith(("吗", "呢")):
        return _item(tail[:-1], valid_subject)
    return False


def inferred_model(text, key, valid_subject, *, distinct=False):
    """只有完整口语、当前实物与明确查款三者齐备才参考本地话题。任何外发仍须通过当前帧许可。"""
    from .phone_semantic import suggestion
    from .phone_request import withheld
    from .phone_view_only import _WRONG_SOURCE, view_only_question
    intent = suggestion(text)
    key = _REASON_TAIL.sub("", key)
    # 换物需要明确的停顿与另一件实物。只跳过否定的实物名称，不接受“不要查图、不要上传”等操作条件。
    if not distinct and intent and (old := _CHANGE_ITEM.match(text)) and _item(old[1], valid_subject):
        from .dialogue import visual_key
        next_item = visual_key(text[old.end():])
        if old[1] not in next_item and _HERE.search(next_item):
            key = next_item
    if (not intent or intent.topic != "model" or intent.margin < .06 or intent.abstain >= (.8 if distinct else .72)
            or not _PRODUCT_ID.search(key) or not _HERE.search(key) or not _IDENTIFY.search(key)
            or _ILLEGAL.search(text) or withheld(key) or view_only_question(text)
            or not _closed_question(key, valid_subject)):
        return False
    # 只消歧产品名里的录音二字、量词“只”及用户明确的提问开场，保留原句给其余检查。
    from .phone_target import _object_reference
    canonical = _object_reference(key.replace("录音笔", "笔").replace("我要问的是", "我想知道"))
    # 只用已授权的同一开口帧，不能由“拍一张”派发存图、重新拍摄或第二个任务。
    canonical = _SNAP_SEARCH.sub("按图", canonical)
    canonical = re.sub(r"(?<=[台个只的面])录音机(?=[啊嘛呢你能帮的搜查是])", "机器", canonical)
    canonical = re.sub(r"^小([白黄蓝红黑])盒", r"小型\1盒", canonical)
    canonical = re.sub(r"(?<=机型)不$", "", canonical)
    canonical = re.sub(r"(?<=[这那])只(?=用它的)", "件", canonical)
    if _WRONG_SOURCE.search(canonical):
        return False
    # 只有明确跳过购物行为、接着单独要求核实产品身份时，否定才只作用在购物上。
    # 开场之后的隐私或取消措辞仍须整句通过，不能把“不要搜同款”消掉。
    check = _NEUTRAL.sub("", _SKIP_SHOPPING.sub("", canonical, count=1))
    return not _BLOCK.search(check)


def separate_model_question(text):
    """旁人陈述后的独立查款只用当次完整原话的建议，要求新的寻址、实物指代和产品身份同时成立。"""
    from .phone_semantic import suggestion
    from .phone_refocus import independent_question
    from .phone_view_only import local_view_required
    intent = suggestion(text)
    if (not intent or intent.topic != "model" or intent.margin < .15 or intent.abstain >= .8
            or len(text) > 64 or local_view_required(text)):
        return False
    tail = independent_question(text)
    if not tail or not re.search(r"你|帮我|请你|麻烦你|给我|替我", tail):
        return False
    from .phone_dialogue import _item_subject
    return inferred_model(text, tail, _item_subject, distinct=True)
