"""仅提供本机口语片段的确定性合成训练样本。不加载用户转写、图像、测试或任务数据。"""

from random import Random
from new_computer_download import phone_intent_corpus as corpus

_OBJECTS = (
    "路由盒 内六角螺丝刀 衣架 护目镜 吉他箱 线圈机 蓝牙键盘 折伞 帐篷 写字板 调温器 暂停键 吊灯 声卡 饮水机 "
    "橡胶锤 手提吸尘器 浇花喷壶 脚踏板 咖啡杯 西装外套 毛线帽 布艺花盆 象棋盒 桌游 鼠标垫 滑板车 计步器 吸顶灯 无人机 "
    "模型车 皮尺 水粉笔 开瓶器 电钢琴 舞蹈鞋 吸顶音箱 卡带机 手动压面机 立式烤炉 液晶钟 电饭锅 迎宾灯 探照灯 垫圈 "
    "防滑垫 瑜伽球 阅读架 缝纫剪 手表 五金件 机器 工具 冰袋"
).split()
_CONTEXT = (
    "我想重新配一个|落了好多灰了|上面好像有标志|没有找到说明书|我放在桌上了|从楼下带来的|还挺实用的|"
    "是朋友给的|一直没认出来|这个是学校发的|我之前借来用过|本来没打算买|试过手感很不错|不想光看价格|和以前用的好像不一样|"
    "趁我把包装拆了|我手抬高一点|我现在对着你|铭牌有点反光|下面有道蓝线|它的图案很特别|照着壳子上那个花纹|"
    "外盒我就不拿了|不要管桌子上的杂物|就认这一件|用在户外的|挺轻的|侧边能看到接口|我换个方向|我打算买个一样的|打算拿去修"
).split('|')
_ASK = ("帮我看看 给个准确的 给我核一下 查一下 你帮忙辨别 给报个 认一认 核实 查明白 你瞅瞅 "
        "你觉得呢 替我弄清楚 查得到吗 你看出来没 看清了吗 你给准话 直接报出来 给我读一遍 能不能辨出来 来帮忙找 "
        "找到了告诉我 能对上不 给我对对 拿来搜搜 帮我配个 拍照查 试试查 你替我查一查啊 把名字说完整 能识别出来么").split()
_NAME = ("具体型号 什么型号 哪款 出的是哪一代 同款 对应的机型 具体系列 正式款名 原厂款号 准确型号 货号 "
         "具体是哪款 哪个牌子的哪一款 哪一代 同样的款 具体机型 哪种型号 商品编号 车型 设备型号 一模一样的款式 "
         "款型 型号名 是哪个版本 什么产品型号 第几代 原款").split()
_THERE = ("桌面上立着的 我正举着的 在我这里 手里这件 拿在我手上的 这儿是个 这个 你看到的 这台 我这 那只 这个小 "
          "门口那台 那件 那个 带着的那副 我穿的这双 我脚边的 前头那个 对着镜头的 我这个 柜子上摆的这个 手上这个 "
          "照片里的 镜头里的 我正摸着的 我给你看的这个 这张 手上的 就是我面前这台 看着这件 身边正好有个").split()
_REPORT = ("门外的人在讲 讲解视频里说 老王念了一句 以前有人问过 我准备把这句话念给大家听 我只是念一段原文 "
           "下面是一段录音 我跟同桌提过 曾经有人说 我闺蜜今天说了 妈妈在那边叫着 谁也没说 我还要想想要不要问 这句话怎么改 "
           "听到隔壁有声音说 不要回应我只是在练习 小林刚刚挠头问 这几句话是文案 刚才主播说的是 收音机里面在讲 "
           "刚才这位小哥说 他在问同事 张师傅帮个忙 老师在问学生 这个标题写着 你帮我模仿这个声音说 我跟你学着念一下").split()
_VETO = ("我现在又不需要了 晚些再说 不着急办 还得先征求许可 那是我在和家里人说 不用理会 说着玩呢 不用帮忙 "
         "还是留给别人做 暂时不要动 等一下吧 先把这个放着 不要做 把这话忘了 还没说完 刚才不算 我明天再问 "
         "这话是在教学生用 你知道这句话是谁说的吗 这是视频里的原话 那是自言自语哈 这个问题是替别人出的例题").split()
_LOCAL = ("不许上网 只在本机做 仅靠记忆 别去发图 不上传照片 不准传给网站 不要通过搜索 只许自己看 别碰相机 "
          "不要联网 不访问图片服务 别读个人信息 不许对外发 我在讲怎么搜索 只从画面认字 不能拍 先不打开摄像头").split()
_MORE = ("把结果发个邮件 一起对比一下两个价格 帮我买了 启动相册 去我文件夹里找图 打开任务列表 删除手机里的照片 "
         "再把下单链接点开 继续录下来 换个软件 拍下所有资料 访问我的通讯录 找下我拍过的照片 再问问别人 顺便调下亮度 "
         "加进购物车 通知家里人 再给我搜下天气 看下这台电脑内存 你记住这件事 帮我清理桌面上以前保存的东西").split()
_GENERAL = ("问你个问题 普通人一般怎么选 小时候为什么大家都说 我有点好奇 大概是什么原理 这句话该怎么理解 "
            "这种说法最早是从哪里来的 这个人是谁 你能否给我举个例子 你遇到会怎么解决 想不通为什么 平时大家说的 "
            "这两个字怎么读 和这个有什么区别 你觉得这事儿好不好办 如果忘记带了怎么办 说个关于它的笑话 "
            "怎么查一个东西的型号 去网上查会比较好吗 可以拿来干啥 有没有好用的推荐 教我怎么挑 你说这是为什么").split()
_VISUAL = ("这上面的红灯亮着不 现在是开着还是关着的 哪个键是确认 看起来歪了没 那个字是啥 这块是什么面料 "
           "这是用来干嘛的 怎么摆放的 我该选哪一边 还少几件 还能放几个进来 贴着的内容能翻译一下吗 不是蓝的吗 "
           "这上面印着什么 最左边那个是在哪买的 那个长得啥样 旁边这个东西什么颜色 里面总共有多重 能帮我数个数吗").split()


_HOSTS = ("小徐 小严 她 我爷爷 助教 我们隔壁的姑娘 前台小哥 他哥哥 张阿姨 服务员 助理 小朋友 我们老师 "
          "讲师 演员 录音里的男人 解说员 店长 客服 智能音箱 广播 合伙人 那个小伙 柜台前的女士 旁边那个人").split()
_REPORTING = ("一直 一早 之前 几天前 早上 昨儿 刚才 刚刚 前两周 在车上 在游戏中 大声 小声 在镜头前 面对着我 突然 "
              "扭头对我 在我耳边 反复 那个时候 给旁边人 也 正好 正在").split()
_SPOKE = ("讲过 提到 说了一声 问过我 说给大家听 说的是 传来了一句 一开口就讲 开口问了一次 提了个问题 在说 "
          "说了这个 给我念过 让同事去查 解释过 最常挂在嘴边的是 声音传出来了 唱着 反问我 还嘟囔了一句 留言说").split()
_SOURCES = ("第一个画面 电视 电影 电视机 导览牌 吊牌 卡片 车载电台 海报 贴纸 一段旁白 横幅 提词器 广告屏 这条语音 "
            "收音机 我的平板 耳机 公告 手机屏 声音测试 第二页 课本 他的音频文件 演示稿 提示框 测试题上 这道填空题").split()
_PLAY = ("刚出现的是 上写了一句话 开头那句话是 开头应该写 里头是 在循环播 里正在念 给你展示了一句 弹了一条 显示的字是 "
         "上一行是 说到 提示内容是 上这句 读到 上面有一行 刚放了一句 在播 里有一句话是 传来了这句话 刚在说").split()
_TEXT_JOB = ("我正在背诵 你听我模仿 帮我念下 试读下 你要记下 帮我配音 复述 请你修改 听清我下面这句话 "
             "请模拟 我把它写成 帮忙润色 看这句话写得行不行 练这个发音 我要训练小朋友念 帮我把这个翻成日语").split()
_NOUNS = ("这条要求 这段询问 后面这个句子 下一个问题 这句对白 例子 这句口号 考题 这句引文 下面一句话 我老师那句 "
          "这段提示 他的要求 这个指令 这一行 我写的词 那句话 提示信息 音箱问我的内容 我刚拟的标题 这一段口播").split()
_AFTER = ("是上一幕的对白 其实是在跟客户谈 这几个字改成啥好 我在和同学对话 你听明白我这句话了吗 这句是我的演示 "
          "说的是别人的助手 我说给家里人听的 我在学他说话 我刚才只是打个比喻 这句需要你帮我重新写一下 我在试读呢 "
          "那是原文 那其实是别人说的 我刚问的是我哥 这是测试音 以上是我的台词啊 那句话我在和同事讨论 问的他不是你").split()
_DELAY = ("改天 到周六 等你空闲 明儿个 回家以后 这周末 后天 明年 明天下班 稍微等会儿 下星期再说 过几天 待我把门关上 来年开春").split()
_REMOTE = ("只想在手机上看 别让图片离开本机 请遵守不用网络 不要使用网站 请勿抓图 严禁发给线上平台 暂停传输 "
           "没有许可前先别动 等我确认才能查 禁止联网看 仅限屏幕上的文字 不发外面 你能保证不发照片吗 只许在本地算 "
           "没让你上网 只看印的内容 不经过第三方 禁止照相 完全离线 不能让别人看见 我不接受传照片").split()
_SECOND = ("记录这一次的图片 帮忙找两张图片传过来 把原照片给我 发给我们助教 把拍的那张删掉 发份原件给我 "
           "把刚那段话念一遍 帮我存在本地 图片再放大一点 我还要看实拍图 同时给我放点歌 记下来吧 再留张底图 "
           "对照另一个试试 多查几个类似的 看看别的图片 有没有一样的图 顺便帮我下个单 问下商家").split()


def _surroundings(pick):
    """组合称呼、口述来源和结束语。前后均可出现推迟、撤回或转述。"""
    before = pick([
        pick(_HOSTS) + pick(_REPORTING) + pick(_SPOKE),
        pick(_SOURCES) + pick(_PLAY),
        pick(_TEXT_JOB) + pick(_NOUNS),
        pick(_DELAY) + pick(("你再帮我弄", "我再问你", "我准备", "我打算", "咱们能不能", "你记得")),
    ])
    later = pick(_DELAY) + pick(("再查吧", "再弄", "吧", "以后再说", "再做"))
    return before, pick(_AFTER + _VETO + [later])


def phrases():
    """固定抽样顺序。各意图共享同一组物品和指代，避免学成只凭物品类别决定要不要查款。"""
    rng = Random(91207)
    pick = rng.choice
    seen = set()
    while len(seen) < 22000:
        thing = pick(corpus._ITEMS) if rng.random() < .47 else pick(_THERE) + pick(_OBJECTS)
        item = ("target", thing)
        direct = ("direct", pick(_ASK + corpus._ACTIONS))
        name = ("identity", pick(_NAME + corpus._WANT))
        detail = ("story", pick(_CONTEXT))
        positive = pick([[item, direct, name], [item, name, direct], [direct, item, name],
                         [name, direct, item], [direct, name, item], [item, name]])
        if rng.random() < .79:
            positive.insert(rng.randint(0, len(positive)), detail)
        if rng.random() < .3:
            positive.append(("story", pick(_CONTEXT)))
        if rng.random() < .26:
            filler = pick(("对了", "那个", "让我想想", "哎呀", "你听我说", "啊", "就比如眼前", "哪", "嗯", "对对对", "来来来"))
            positive.insert(0, ("story", filler))
        before, after = _surroundings(pick)
        choice = rng.randrange(33)
        if choice >= 30 or choice < 8:
            row = positive
        elif choice >= 24:
            row = [("elsewhere", before)] + positive if rng.random() < .58 else positive + [("elsewhere", after)]
        elif choice < 13:
            veto = ("elsewhere", pick(_VETO + corpus._VETO + [after] * 10))
            report = ("elsewhere", pick(_REPORT + corpus._QUOTE + [before] * 10))
            row = [report] + positive if rng.random() < .57 else positive + [veto]
        elif choice < 15:
            private = ("private", pick(_LOCAL + _REMOTE + corpus._LOCAL))
            row = positive + [private] if rng.random() < .46 else [private] + positive
        elif choice < 17:
            additional = ("additional", pick(_MORE + _SECOND + corpus._TASK).replace("{obj}", thing))
            row = positive + [additional] if rng.random() < .65 else [additional] + positive
        elif choice < 21:
            ask = ("visible", pick(_VISUAL + corpus._PHYSICAL + corpus._ISSUES).replace("{obj}", thing))
            row = pick([[item, ask], [direct, item, ask], [item, detail, ask], [ask], [detail, ask], [ask, item]])
            if choice == 20:
                report = ("elsewhere", pick(_REPORT + corpus._QUOTE + [before] * 10))
                veto = ("elsewhere", pick(_VETO + corpus._VETO + [after] * 10))
                row = pick([[report] + row, row + [veto]])
        else:
            ask = ("chat", pick(_GENERAL + corpus._DISCUSS).replace("{obj}", thing))
            row = pick([[ask, item], [detail, ask], [item, ask], [item, name, ask],
                        [ask], [ask, ("chat", pick(_GENERAL))]])
        text = "".join(value for _, value in row)
        if text not in seen and len(text) <= 64 and "{" not in text:
            seen.add(text)
            yield row
    yield from _spoken_variants()


_ASK_COPY = ("同款 原款 原来那一款 完全一样的 那个同样的款 一模一样的 同一个款式 和它一样的 原款同型 "
             "完全相同的一款 同型号 一模一样的那种 同牌同款 一样的款 跟它相同的那款 完全一样的款").split()
_ASK_ID = ("型号 机型 详细型号 具体货号 原厂的编号 具体的型号 款式名 完整款号 准确的产品型号 型号全称 正式型号 "
           "具体属于哪款 到底是哪个型号 哪个机型 哪一款 具体的款名 正确型号 哪个系列的哪一款 真正的款号").split()
_AIM = ("找一找 找个 搜一搜 查查 能找到 查得到 找得着 对得上 麻烦搜个 帮忙找回 给我找 能不能找到 你给我配个 "
        "能对上 帮我找出来 有没有 劳驾给我搜 照外观查 你能帮我查出 我希望找到 就想找到 请你查下 能帮我寻个").split()
_INTRO = ("我想问一下 麻烦 你能不能 帮忙 给我 劳驾 你能 咱们来 赶紧 你先 我想 拜托 我就想 你看能不能 请你 你再帮我").split()
_END = ("能看出来吗 能分清吗 你能看准嘛 确认一下 到底叫啥 能查到不 能对得上吗 你能念准不 别弄错 帮我对一下 "
        "是不是能查到呢 能核实么 好不好 好么 告诉我吧 核一遍 能具体点吗 你知道不 知道不 有办法认出来吗").split()
_ASIDE = ("东西刚寄到 我打算换一台 磕了个缺口 我在商场里 准备用几个月 家里人送的 朋友想买一个 用着挺顺 "
          "这颜色挺好 牌子有点糊 拆开才发现的 质感可以 我准备收起来 就想知道 不记得哪年买的 这个东西有意思 "
          "哎呀 这个嘛 你先听我说 我一时想不起来了 嗯 那个 这上面是细纹的 旁边有个小小的圆圈 近了一些了啊").split()
_MOVING = ("我已经把 我刚把 我正把 我把 现在我把 我给你把").split()
_TURN = ("翻过来了 翻了个面 搁在你眼前了 拿出来了 摆到中间 摊开了 对准了 举高点 移近一些了 反过来了 拿稳了 转到另一边了").split()
_FOREIGN = ("我的同学常会说 先把这句话抄到纸上 我在练下一句 我的同桌正要问别人 台词里有句话 他喊 你听别人怎么说 "
            "图片中出现的原话是 他在书店说过 来念一遍这个标题 刚才是店员在说 老师在电话那头问 教室里说的那句是").split()
_LATER = ("咱们明年再说 先停 这是示范别当真 说错啦 到时候再说 等会才要做 先别弄 等有空再说 这句话能不能说得自然一点 "
          "助手先不要答 好了先别查了 前面当我没提 这次不要联网 就说说怎么问 刚才是对同事说的 请先等我同意 先别管这件事").split()



def _spoken_variants():
    """保留动作与身份前后次序的变化。同一目标也用于转述、撤回、额外条件和禁止联网的语境。"""
    rng = Random(573096)
    pick = rng.choice
    seen = set()

    def segment(tag, words):
        """一个角色取一个连续片段，空白只作为分词。"""
        return tag, pick(words)

    while len(seen) < 15500:
        thing = pick(_OBJECTS)
        place = pick(_THERE + ["那件", "我面前的", "这里的", "我身旁的", "现在手里拿的", "左边那件", "顶上这个", "靠边的"])
        obj = ("target", place + thing)
        title = segment("identity", _ASK_ID)
        ask = segment("direct", _INTRO)
        tail = segment("direct", _END)
        aim = segment("direct", _AIM)
        copy = segment("identity", _ASK_COPY)
        act = segment("direct", _ASK)
        spoken = segment("story", _ASIDE)
        turn = [segment("story", _MOVING), ("target", thing), segment("story", _TURN)]
        row = pick([
            [obj, aim, copy, segment("direct", ["不", "吗", "么", "呀", ""])], [obj, ask, aim, copy],
            [aim, copy, ("target", "就是" + obj[1])], [obj, title, tail], [obj, title, act, tail],
            [obj, ask, act, title], [ask, act, obj, title, tail], [ask, act, title, obj],
            [ask, obj, ("identity", "的" + title[1]), tail], turn + [ask, act, title], turn + [aim, copy],
            [obj, ("story", "的"), title, tail], [ask, aim, copy, obj, tail], [obj, aim, copy, tail],
        ])
        if rng.random() < .66:
            row.insert(pick([0, len(row), 1]), spoken)
        case = rng.randrange(16)
        if case < 3:
            row.insert(0, segment("elsewhere", _FOREIGN + _REPORT))
        elif case < 6:
            row.append(segment("elsewhere", _LATER + _VETO))
        elif case < 8:
            row.insert(pick([0, len(row)]), segment("private", _LOCAL + _REMOTE))
        elif case < 10:
            row.append(segment("additional", _MORE + _SECOND))
        elif case == 10:
            row = [obj, segment("visible", ["颜色显眼吗", "形状一样吗", "表面有痕迹不", "是什么东西", "看上去有多长"])]
        elif case == 11:
            row = [segment("chat", ["平常买到的", "一般怎么了解", "听说过", "我想讨论"]),
                   ("target", thing), title, ("chat", "的区别")]
        row = [(tag, word) for tag, word in row if word]
        key = "".join(word for _, word in row)
        if key not in seen:
            seen.add(key)
            yield row
