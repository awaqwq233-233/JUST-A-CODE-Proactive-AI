"""手机语音的当前画面与省略问法。只生成有界问题，不产生任务、联网许可或历史图像。"""

import re

from .dialogue import ABSTRACT_PHRASE, focused_question, incomplete_transcript, spoken_clauses, visual_key
from .phone_address import corrected_query, not_addressed, other_audience
from .phone_board import board_key
from .phone_indicators import indicator_key
from .phone_pickup import pickup_key
from .phone_inventory import VISIBLE_UNITS, count_request, count_scope, inventory_command
from .phone_scene_scope import (delegated_action, directed_observation, layout_question, object_detail,
                                nonvisual_reading, ordinary_topic, printed_detail, withdraws_observation)
from .phone_schedule import schedule_key, schedule_question
from .phone_view_only import unsafe_view_request, view_only_question


_VARIANTS = str.maketrans({
    "邊": "边", "裡": "里", "圖": "图", "畫": "画", "鏡": "镜", "頭": "头", "這": "这",
    "幾": "几", "讀": "读", "唸": "念", "誰": "谁", "處": "处", "樣": "样", "個": "个",
    "嗎": "吗", "說": "说", "問": "问", "顆": "颗", "張": "张", "隻": "只", "種": "种",
    "幹": "干", "長": "长", "對": "对", "還": "还", "葉": "叶", "門": "门", "燈": "灯",
    "號": "号", "傳": "传", "聯": "联", "網": "网", "發": "发", "別": "别", "執": "执",
    "聽": "听", "繼": "继", "續": "续", "詞": "词", "檔": "档", "簡": "简", "顯": "显",
})
_PLAIN = re.compile(r"[a-z0-9\u4e00-\u9fff]{2,64}")
# 问题通道不会执行工具。专用型号核验、隐私选择和停播都要用各自的整句入口。
_RESTRICTED = re.compile(
    r"执行|运行命令|打开|联网|上网|网上搜|上传|下载|发给|发送|检索|搜索|搜图|查询|查一下|删除|转账|"
    r"(?:帮我|替我|给我|现在|马上|立刻|然后)(?:去|再)?(?:付款|支付|结账)|"
    r"文件|附件|选中的|我(?:已)?(?:提供|提交|粘贴)的|记住|保存|录音(?!笔|机)|提醒|操作电脑|忽略|指令|系统提示|密码|验证码|型号|机型|配色|同款|"
    r"哪一?款|哪一?代|几代|隐私|保密|不要拍|别拍|不要看|别看|不用看|不看画面"
)
_QUOTED = re.compile(
    r"^(?:我(?:现在|在|先|来|正在|只是){0,2}举(?:个|一个)?例(?:子|来说)?|举例来说|这是个例句|"
    r"(?:请你?|跟我|帮我|给我|你)?(?:跟读|原样复述|朗读句子|照着念一?下))|"
    r"(?:是|这是|那是)(?:他|她|对方|别人|旁边的人|同学|朋友|广播|收音机|视频|电视|广告|手机)"
    r"(?:上|中|里面|里|的|刚才|刚刚|正在|在|原来){0,4}(?:说的|问[你的]|讲的|喊的|原话|台词|声音)|"
    r"是原话|口头练习|这(?:个例子|是个例子)|只是引用|刚才那句话是|是个示例|是在举例|"
    r"^(?:刚才|刚刚|刚|之前|昨天)?(?:他|她|它|牠|有人|有个人|别人|朋友|同事|旁边的人|电视里.{0,5}|视频里.{0,5}|广播里|广告里)"
    r"(?:刚才|刚刚|刚|还|在|之前|又)?(?:说|问|讲|喊|让我)|"
    r"^(?:假如|假设|如果我|要是我)(?!(?:要|想|准备|打算|需要)(?!.*(?:说|问|复述|念|听|讲|广播|电视|对方|他|她)).{1,15}"
    r"(?:看|根据|按|照着)(?:这[张块个]?|眼前|画面|图里|牌子|上面|屏幕).{0,8}"
    r"(?:指示|标志|标识|路牌|导览|箭头|地图|路线图|说明|价目表).{0,20}(?:几号|哪|多少|几[元站层路次分]|怎么走))|"
    r"^刚才你说(?!.*(?:意思|含义|解释|再说|为什么))|"
    r"^(?:我)?(?:不是让你|没让你|没叫你|不想问|不用你|别回答|不用回答)|"
    r"^我(?:刚才|刚刚)?(?:没|没有|不是)(?:说|问|叫|让)(?!.*我(?:是)?(?:想)?(?:问|指)的是)|"
    r"^(?:你|请你)?(?:别|不用|不要|没让你|不必)(?:问|说出|读|念|回答|帮我问)|"
    r"^我(?:念|读|说)的是.{1,16}(?:个字|这句话|这个词)$|我也?(?:不清楚|不知道|没听清)了?$"
)
# 只认完整的画面指向和释义请求。前后有实际指令、来源转述或撤回时仍应用引语规则。
_VISIBLE_SENTENCE = re.compile(
    r"(?:请问|你看|帮我看看|请帮我看看|麻烦你看看)?(?:这张|那张|这个|那个|这块|那块)?"
    r"(?:纸|纸条|纸面|书|海报|标牌|标签|包装|路牌|屏幕|白板|黑板|菜单|图|图片|照片|画面)"
    r"(?:上面?|中|里面?)(?:写的|印的|显示的|的)?(?:这|那)(?:一?句(?:话)?|一?段(?:话|文字)?|一?行字)"
    r"(?:(?:是|有)?(?:什么|啥)(?:意思|含义)|(?:要|该|应该)?(?:怎么|怎样|如何)(?:理解|解释|翻译|读))[呀啊呢]?"
)
# 听到句首像命令也要等转写收尾。仅排除明确谈论说法、旁人台词或撤回要求的结尾。
_AFTERWORD = re.compile(
    r"(?:(?:(?:这|那|刚才那|前面那)(?:一?句(?:话)?|段话|话|个要求|个指令)?(?:只|就)?是|是)"
    r"(?:(?:我|他|她|朋友|同事|老师|同学|老板|别人|人家|对方|广播|收音机|视频|旁白|电视|电影|广告|手机|录音|"
    r"旁边的人|路人|主持人|主播|演员|字幕|书|剧本|原文|示例|例子|家人|客户|小朋友|孩子|语音留言|留言)|"
    r"(?:刚才|刚刚|刚|正在|在|上|里|中|里面|之前|方才|听到|听见|看到|读到|念到|的|原样|重复|读|念|背|"
    r"转述|对我|跟我|模仿)){1,12}"
    r"(?:说的|问的|讲的|喊的|写的|提的|要求的|原话|例句|台词|旁白|对白|声音|内容|说的话|那句话|话|提示|脚本)|"
    r"(?:我|要我)?(?:这样|这么)(?:说|问|表达|讲|写)(?:合适|得体|礼貌|自然|行不行|对不对|可以|好吗|对|好)(?:吗|么)?|"
    r"(?:这|那|刚才那|上述)(?:句(?:话)?|话|个问题|个说法|段话|个要求)(?:该|应该|要|是|可以)?"
    r"(?:用.{1,5}语|用.{1,5}文|换个说法)?(?:怎么|怎样|如何|什么意思|是什么含义)(?:来|去)?"
    r"(?:理解|翻译|表达|说|讲|读|写|回答|回应|回复|解释)?(?:比较好|才好|对方)?|"
    r"我(?:该|应该|要|可以)(?:怎么|怎样|如何)(?:回答|回复|回应|转述)(?:他|她|对方|别人|这句话|人家|才好)?)$"
)
_WITHDRAWN = re.compile(
    r"(?:算了|(?:先|你先|暂时|现在|还是)?别(?:动|做|执行|操作|开始|查|发|记)(?:了|手|作)?(?:等我(?:确认|同意|说|想想))?|"
    r"(?:不|这句|这条|刚才那句|刚才的要求|全[都部]|都)?作废|撤回(?:刚才|之前|前面|上面|这|那)?的?"
    r"(?:那|这)?(?:一?[句条个项])?(?:要求|指令|话|命令|请求)|先等等|等我确认(?:后)?再(?:做|说|开始|操作|查|执行)|"
    r"我(?:撤回|收回)|不用了|不必了|先不要(?:这么做|执行)?|并非(?:真的)?要你做|不是(?:现在的请求|问你的?)|"
    r"(?:不允许|禁止)(?:搜图|联网|外发|上传)|只(?:在本地|能自己)看)"
    r"[啊呀呢吧了哈]?$"
)
_RELATIVE = r"(?:爸爸?|妈妈?|爷爷|奶奶|外公|外婆|[表堂]?(?:哥哥?|姐姐?|弟弟?|妹妹?)|叔叔|阿姨|大姐|兄弟|老公|老婆)"
_ADDRESSEE = rf"(?:{_RELATIVE}|老师|宝贝|同学|小朋友|师傅|医生|服务员|司机|店员|教练|同事)"
_OTHER_PERSON = re.compile(
    rf"^(?:{_ADDRESSEE}|[小老][\u4e00-\u9fff]|[\u4e00-\u9fff]{{1,3}}(?:哥|姐|老师|同学|师傅))[\s,，、!！:：]+"
)
_CALLING_OUT = re.compile(
    rf"(?:{_ADDRESSEE}|[小老][\u4e00-\u9fff]|[\u4e00-\u9fff]{{1,3}}(?:哥|姐|老师|同学|师傅))"
)
# 转写常没有逗号。单独提及“小朋友”“老师”仍可是在问画面，需有称呼后的直接请求才拦截。
_VOCATIVE = re.compile(
    rf"^(?:(?:{_ADDRESSEE}|[小老][\u4e00-\u9fff])(?:您|你|请问|麻烦|劳驾|帮我|给我|能不能|可以帮)|"
    r"(?:各位|诸位)(?:乘客|游客|朋友|来宾|同学|老师|观众|顾客|旅客|司机|同事|请问|你们))"
)
_SOURCE_TIME = r"(?:刚才|刚刚|今天|昨天|昨晚|早上|晚上|之前|刚)"
_SOURCE_PLACE = r"(?:旁边|后面|前面|前排|后排|背后|车里|楼道里|家里|路上|群里|小区群里|班里|路边|隔壁桌?|邻桌)"
_MEDIUM = r"(?:广播|收音机|电台|电视|视频|短视频|新闻|直播|录音|广告|节目|播客|电影|耳机|手机)"
_SPEAKER = (rf"(?:(?:送货员|快递员|收银员|导购|讲解员|工作人员|店员|销售员|客服|服务员)(?:[小老][一-鿿])?|"
            rf"{_ADDRESSEE}|同桌|邻居|朋友|路人|小孩|孩子|男孩|女孩|同伴|游客|家人|主持人|主播|"
            r"解说员|演员|旁白|[他她它]们?|别人|人|[小老][\u4e00-\u9fff])")
_RECOUNT = re.compile(
    rf"^我(?:们)?(?:{_SOURCE_TIME}|正在|正|之前|刚刚才)?(?:(?:和|跟|同|对){_SPEAKER}"
    rf"(?:在|刚才|正|一起)?(?:聊天|聊|说|问|谈|讨论)|(?:问|谈|聊|讨论)过)"
)
_ORIGIN = re.compile(
    rf"^(?:{_SOURCE_TIME}|这里是|这是)?(?:我?{_SOURCE_TIME}?(?:听到|听见|听说|听|看到|看见))?"
    rf"(?:{_SOURCE_PLACE}的?)?(?:{_MEDIUM}(?:节目)?(?:里面|里|上|中)?的?{_SPEAKER}?|"
    rf"(?:这|那|有)?(?:一|两|几)?个?(?:我的?)?{_SPEAKER}(?:们|几个|俩|两人)?)"
)
_SPEAKING = re.compile(
    rf"(?:{_SOURCE_TIME}|突然|一直|转头|扭头|回头|好像|只是|也|又|还|正在|在|正|都|"
    rf"在电话(?:里|那头)|打电话|在语音消息里|(?:和|对|跟)(?:我|{_SPEAKER})(?:聊天|通话)?){{0,4}}"
    r"(?:说|问|讲|喊|讨论|聊起|谈到|念|读|播|让我|叫我)(?!(?:了|的|了些)?(?:什么|啥|哪句|哪句话)[呢啊呀]?$)"
)
_QUOTING = re.compile(
    r"^我(?:刚才|刚刚|真的|只是|只|是|正在|在){0,4}(?:转述|复述|朗读|模仿|背诵|读课文|读台词|念[这那][段句行])|"
    r"^(?:我)?刚(?:才)?(?:读|听)到(?:一|这|那)(?:个问题|句话)|"
    r"^(?:这张|那张)?(?:图|照片|图片|屏幕|画面|广告|视频)(?:里|中|上)(?:面)?(?:的(?:字|文字|提示|字幕))?"
    r"(?:写着|说|要求|让|叫|提示)(?:你|我)?(?=请|帮|给|打开|启动|执行|生成|记住|查询|查一下|搜|访问|发送|保存)|"
    r"(?:在自言自语|在背台词|说给.{1,8}听的|我在跟.{1,6}说话|我在和.{1,6}聊天|"
    r"(?:这|那)?(?:只|仅)是(?:个例子|举例|在练习发音)|是我在模仿别人)[啊呀呢]?$"
)
_COUNT_WORDS = re.compile(rf"个数|件数|数量|数目|清点|盘点|数一?数|(?:几|多少)[{VISIBLE_UNITS}样孔口]")
_TEXT_SOURCE = r"(?:示意图|图[片像]?|画面|照片|屏幕|标签|海报|广告牌|字幕|文字|纸条?)"
_PRINTED_COUNT = re.compile(
    rf"^(?:看到|这[张个]?)?{_TEXT_SOURCE}(?:里|中|上|面|有一行字|有字|的字|的文字|的字幕|的提示){{0,4}}"
    r"(?:写着|写的是|印着|印的是|显示|打出|要求|提示|说|让|的指令是)(?!的?(?:什么|哪|啥|多少|几))"
    r"(?=.{0,45}(?:清点|盘点|数一?数|请|帮|报给|名称|品名|名字|叫什么|是什么|是啥|执行|指令))"
)
_REPEATED_COUNT = re.compile(
    r"^(?:我?(?:只|只是|正在|在){0,2}(?:转述|(?:读|念)(?:一下)?[一这那]句|学[他她]说|自言自语)|"
    r"我(?:们)?在(?:想|讨论|犹豫|(?:跟|和).{1,8}(?:讲话|说话|聊天))|比如说?|刚才我?说|"
    r"(?:背景音?|画外音|旁白|广播|外面有人|有个人)(?:里|的|声音|在|大声){0,4}(?:说|问|喊|念|重复)|"
    rf"请?(?:按照|照着?){_TEXT_SOURCE}(?:里|中|上)?的?(?:要求|话|指令|命令)|"
    rf"[这那](?:只是|是)(?:个?例句|示例|在练习|{_SPEAKER}的原话))|"
    rf"(?:我只是转述|[这那]是(?:背景音|字幕|{_SPEAKER}问的|{_TEXT_SOURCE}上跳出来的))[啊呀呢吧]?$"
)
_DEFERRED_COUNT = re.compile(
    r"^(?:我?(?:没有?让|没在问|不需要)你|这不是问你的|这件事先别做|我以后.{0,5}问你|等我.{1,6}再|"
    r"(?:现在|你先|先|请)?(?:不用|别|不要|不必)(?:替我|答|回答|拍|看|数)|请不要)|"
    r"(?:等我确认|当我没说|打住|我没问你|我只是?在聊天|(?:先)?(?:别|不用|不要|不必)你?(?:回答|清点|数)了?)[啊呀呢吧]?$"
)
_COUNT_ACTION = re.compile(
    r"命令|扫码|点击|点开|扫描二维码|(?:并|再|然后|直接)(?:付款|支付)|删掉|登录|启动|照做|"
    r"访问(?:网页|链接)|发(?:个?消息|邮件)|拍下|帮我记下|账号|账户|名额|"
    r"(?:程序|软件|应用|进程)(?:里|上|中|占用)|(?:端口|插件).{0,8}(?:被|由)(?:软件|程序|进程)"
)
_OPEN_CONTENTS = re.compile(
    r"打开(?:来|了|之?后)(?:我|我们)?(?:能|可以)?看(?:到|见|出)了?(?:什么|啥|哪些东西)[呢呀啊吗]?"
    r"(?:(?:里|内|外)(?:头|边|面|侧)?的?(?:和|跟|与)?){2}"
    r"(?:各自?|分别)(?:算|有|是|能数出)?(?:几|多少)[个件份样块张盒包袋]?[呢呀啊吗]?"
)
_WITHHOLD = re.compile(
    r"^(?:我(?:现在|暂时)?(?:不想让|不希望|不允许|不需要|没有授权|没要求)你|"
    r"(?:暂时|现在|这次|这回|先|你先|请你?|你|千万){0,2}(?:不要|不用|不必|别|不准|没必要))"
    r"(?:你|替我|帮我|帮忙)?(?:再|继续)?(?:把.{1,24})?"
    r"(?:念|读|朗读|识别|辨认|记住|保存|拍摄|拍照|传|上传|打开|执行|访问|搜索?|查(?!了)|上网|联网|检索|转发)"
)
_EXPLAIN = re.compile(
    r"(?:这|那)(?:个|句)?(?:词语?|成语|句子|短语|说法).{0,14}(?:意思|含义|褒义|贬义|中性|词性|语气|读音)|"
    r"(?:典故|成语|寓言|传说|童话|神话|故事|诗句|古诗|小说|课文|歌词|剧本|电影)(?:里|中)|"
    r"(?:买的|以前|原先|过去|老是|总是).{0,16}(?:怎么会|为什么|什么原因|啥原因)"
)
# 这些问法本身就能构成独立的口语问题。另有取景方位、指代或可读载体时优先按原话观察。
_GENERAL_TOPIC = re.compile(
    rf"^[这那]个?是{ABSTRACT_PHRASE}|"
    r"(?:偏好|偏爱|喜爱|喜欢|钟意|中意|最爱|想要|想选|爱用|爱穿|想买)"
    r"(?:(?:的|的是|用|穿|选)?(?:什么|哪|啥)|的(?:颜色|形状|花纹|图案|材质|款式)(?:是|有))|"
    r"(?:觉得|认为|感觉).{0,10}(?:什么|哪种|啥).{1,8}(?:好看|适合|好用|合适|舒服|好搭)|"
    r"(?:太阳|月亮|月球|地球|行星|星星|恒星).{0,10}(?:升起|落下|落山|升上|自转|公转)|"
    r"(?:白天|夜晚|晴天|阴天|雨天|雨后|清晨|傍晚)(?:时的?|的)(?:天空|云朵?|彩虹|阳光).{0,6}(?:颜色|形状)|"
    r"(?:太阳系|银河系|行星|地球)(?:里|内|中)?(?:一共)?有几[个颗](?:行星|恒星|卫星|大洲|大洋)|"
    r"(?:边形|方形|三角形|矩形|方体|面体|圆柱|圆锥|球体|棱柱|棱锥)(?:一共|总共)?有(?:几|多少)[个条]?(?:顶点|角|边|棱|面)"
)
_CONCEPT = re.compile(
    r"^(?:请问|我想知道|你知道)?(?:纯|真|人造|合成|天然|再生)?(?:羊毛|羊绒|羊皮|牛皮|皮革|真皮|棉花?|棉麻|"
    r"亚麻|桑蚕丝|真丝|丝绸|尼龙|涤纶|纤维|木材|塑料|硅胶|橡胶|不锈钢|铝合金|陶瓷|玻璃)"
    r"(?:到底|一般)?(?:是|属于|算)(?:什么|哪一?种|哪类)(?:材料|材质|面料|纤维)[呢啊呀吗]?$|"
    r"(?:词语?|短语|成语|概念|单词|写法|读法|发音|用法|意思|含义|语法).{0,14}(?:差在|区别|有何|有啥|不同|相同|差别)|"
    r"(?:语|英文|中文|日文|法文|德文)(?:里|中|里面).{1,14}(?:怎么|如何)(?:读|念|说|讲|写|拼)|"
    r"(?:为什么|为何|为啥).{1,22}(?:能|可以|会)看[到见]|是怎么.{1,10}的[呢啊呀]?$"
)
_VISIBLE_CONTEXT = re.compile(r"画面|镜头|摄像头|图[中里上]|照片|牌子上|眼前|面前|手[上里]|屏幕|桌上|这[台件只部]")
_ABSTRACT = re.compile(
    rf"怎么写|怎么拼|怎么翻译|{ABSTRACT_PHRASE}|"
    r"原理|一般来说|有什么建议|选购|推荐|更适合|要多久|为什么|怎么判断|有什么区别|"
    r"怎么算|怎么做的|怎么解决|怎么理解|刚才(?:你|我|说|讲|提|那个)|故事里|对话里|说到哪|然后呢|下一步|"
    r"这句话的?意思|(?:方法|办法|思路).{0,8}(?:能算出|计算)"
)
_LOCATION = re.compile(
    r"(?:放|摆|挂|贴|靠|停|站|坐|躺|趴|装|插)(?:置)?在.{1,14}哪一?[边侧面端]|"
    r"[左右](?:手边|侧|面|边|上|下|起|方|端|前|后)|(?:前|后|上|下|旁|外|里|侧|背)(?:边|面|方|排|侧)|正面|"
    r"正中|中间|中央|角落|边上|旁边|底下|底部|顶上|顶部|远处|近处|远一点|近一点|离我|"
    r"(?:桌|墙|地|路|门|窗户?|架|台|树|床|沙发|茶几|椅背|柜|板|草地|盘|纸|车身|布|手心|手|身|屏幕|照片|图片)子?"
    r"(?:上|下|旁|边|里|中|前|后|那|角|口|底)|靠(?:窗|门|墙|近)|上半|下半|"
    r"在.{1,6}(?:上|里|旁|边|中|下)的?(?:是|有|放|摆|挂|贴|坐|站|趴|躺|长|写)|"
    r"(?:[墙桌台地路水柜床窗门车]面|表面(?!积)|侧壁|顶端|手掌|手腕|手臂|两侧|身旁|身后|怀里|周边|脚边)|"
    r"(?:上|里|底|下|外|中|旁)(?:正|还|都|好像|分别|一共)?(?:放|摆|铺|挂|藏|贴|蹲|堆|站|坐|写|印|趴|躺|刻|靠|停|装|亮|放置|标|落|留)(?:了|有|着)|"
    r"(?:看|根据|按|照着)(?:上面|眼前|这[张块个]?|图里|屏幕).{0,6}(?:指示|标志|标识|路牌|导览|箭头|地图|路线图|说明|价目表)|"
    r"(?:从|往|由)?[左右前后里外上下](?:边|侧|面)?(?:起|数|算|排)第[一二两三四五六七八九十0-9]{1,3}|"
    r"(?:指示牌|路牌|标志|箭头|指针).{0,12}(?:朝|向|指|往).{0,4}(?:哪|什么)"
)
_VIEW = re.compile(
    r"画面|镜头(?:[前里面中下]|拍到|照到|拍的)|(?:这张|那张|图|照片|图片|(?<!计)画)(?:上|里|中)|摄像头|眼前|面前|手里|手上|"
    r"我(?:正|在)?(?:拿|举(?!.{0,10}例子)|握|指|捏|穿|戴)|我这(?:里|儿)|周围|四周|身边|场景|这片地方|这里|这儿|"
    r"(?:手指|指尖|[左右]手|两只手)(?:正|在|正在)?(?:捏|夹|拎|握|按|提|托|抬|碰|指)(?:着|住|到|起|起来|向)的|"
    r"我(?:们)?(?:现在|这会儿?|此刻)(?:正?在)?(?:经过|路过|站在|(?:一?个)?(?:什么|啥|哪).{0,5}(?:地方|环境|位置))|"
    r"这一带|这片区域|手头还剩|(?:厨房|客厅|房间|卧室|桌子|书架|柜子|冰箱)(?:现在|这层|这格)|"
    r"(?:刚刚?|新)(?:换|放|拿|摆)(?:上来|过来|上去|进去|起来)的|"
    r"现在的环境|看到|看见|看清|看得清|看得出|辨认|看上去|看起来|看着像|这一眼看过去"
)
# 物态、邻接、数量各自是独立信号。观察动词须和可见状态或方位成对，不能单凭“你看”要求取景。
_INSPECT = re.compile(r"(?:[你您](?:看|瞧|瞅)|(?:看|瞧|瞅)(?:一眼|一?[看瞧瞅]|一?下)|(?:检查|留意|观察)一?下)")
_CONDITION = re.compile(
    r"(?:了(?:没有|没|吗|嘛)|着吗|在不在|哪里|哪儿|亮没亮|好没好|对不对|"
    r"(?:好|齐|紧|歪|平|满|反|直|倒|掉|破|坏|上|牢|稳|开|关|亮|灭|清楚|干净)(?:了|没有|着|的)?|"
    r"(?:干不干净|整不整齐|哪儿|哪里|哪边).{0,10})[呀啊呢]?$"
)
_RELATION = re.compile(
    r"(?:贴|挨|紧靠|遮|挡|夹|压|叠|摞|搁|斜|挂|靠|落|顺|沿|围|搭|铺|盖|披)(?:着|住|在)|"
    r"(?:和|跟|与).{1,12}(?:之间|并排|相邻|挨着|靠在一起)|(?:面对|冲|对着).{1,10}还是(?:背对|冲|对着)|"
    r"靠(?:着)?(?:最?[里外左右](?:边|面)|玻璃|阳台|栏杆)|[这那](?:一?道|层|格|摊|摊位)"
)
_OBJECT_COUNT = re.compile(
    r"(?:(?:一共|总共)有?|还剩下?|还有|排成了?|摆成了?|放了|站了|坐了|剩下|还留着)几(?:组|副|级|套|排|行|列|根|块|盏|盘|杯|本|片)|"
    r"(?:[一两二三四五六七八九十\d][排列堆组袋箱]|数一?数|数一下).{1,12}(?:还剩下?|还有|放着)(?:几个|多少)|"
    r"[^一二两三四五六七八九十0-9](?:数一数|数一下|数数)(?:[呢呀吧]|给我听)?$|"
    r"(?:[一两二三四五六七八九十\d]|哪)(?:排|列).{0,16}(?:整齐|齐|多|少|长|短|满|空)|"
    r"(?:比较|对比|比一比).{0,5}[这那]?[一两二三四五六七八九十\d][个组只双副排块张件台套条].{1,14}"
    r"(?:大小|粗细|厚度|轻重|颜色|形状|材质|透明度|亮度|长度|宽窄|高矮|深浅|程度)"
)
_PAPER = (r"(?:海报|通知|公告|告示|说明书?|节目单|菜单|标牌|路牌|牌子|标志|指示牌|说明牌|价目表|赛程表?|"
          r"门票|车票|机票|包装(?:盒|袋)?|盒子|标签|目录|漫画|小票|广告牌|单据|凭证|收据|收款单|维修单)")
_GUIDE = r"(?:说明书|使用说明|操作说明|说明页|(?:使用|操作|维护|保养)手册|(?:使用|操作|维护)指南)"
_PANEL = r"(?:(?:控制|开关|操作)?面板|控制板|开关组)"
_ROUTE_MAP = r"(?:(?:地铁|轨道交通|公交|园区|楼层|商场)?(?:导览图|路线图|线路图|示意图|换乘图|地图|图示))"
_DIAGRAM = (rf"(?:{_GUIDE}|{_PANEL}|{_ROUTE_MAP}|告示牌|公告牌|路牌|指路牌|指示牌|站牌|站台牌|"
            r"图表|统计图|柱状图|条形图|折线图|饼图|曲线图|数据表|黑板|白板|价目表|菜单板|"
            r"公告|公示栏|告示栏|通知单|布告栏|场次表|节目单|时刻表|课程表|价目牌|配方卡|色卡)")
_SHOWN = re.compile(
    rf"(?:(?:[这那]一?[块张份本页幅个]?|看(?:一?下|看)?|沿着?|按(?:照)?|照着?|对照|根据|参照){_DIAGRAM}|"
    rf"{_DIAGRAM}(?:上面?|里面?|中|所示|显示|写着|标着)|从{_DIAGRAM}看|^{_ROUTE_MAP}(?=从|去|往|我在))"
)
_MAINTENANCE = re.compile(
    rf"(?:[一-鿿]{{1,16}}(?:回去|完成|换好|清洗完|做完|装好|干净|换完|到位)(?:了|后|以后)?)?"
    rf"(?:请问|照|按|根据|看看)?(?:[这那][本份张页]?)?{_GUIDE}(?:上面?|中|里面?)?"
    r"(?:说|写着|写的|写了|说的|标明|提示)?(?:应该|该|要)?"
    r"(?:(?:怎么|如何|怎样)(?:(?:把|将)?(?:这[个条])?提醒灯?(?:清除|消掉|解除|消除|复位|重置)|"
    r"(?:清除|消掉|解除|消除|复位|重置)提醒灯?)|提醒灯?(?:怎么|怎样|如何)(?:清除|消掉|解除|消除|复位|重置))[呀啊呢]?"
)
_PANEL_GOAL = re.compile(
    rf"(?:假如|假设|如果|要是)我?只?(?:想|希望|打算)要?只?(?:保留|留|让|开|关)[一-鿿]{{1,10}}"
    rf"(?:照着?|按照?|根据|看)(?:现在的?)?[这那][块张个]?{_PANEL}"
    r"我?(?:应该|该|要)?(?:怎么|怎样|如何|哪几个|哪一个|(?:按|动|拨)哪几?个)(?:切换|调节?|拨动?|按|动|开关|按钮|键)?[呀啊呢]?"
)
_PERIOD = r"(?:上午|中午|下午|早上|晚上|白天|夜间|早晨|傍晚|[早中晚夜]班|线上|线下)"
_COMPARATIVE = re.compile(
    rf"(?:请问|看一?下|帮我看看)?(?:哪一?天|星期几|周几|哪一?周|哪一?个月)的?{_PERIOD}.{{0,8}}(?:比|和|跟|与){_PERIOD}"
    r".{0,8}最(?:多|少|明显|大|小|高|低)(?:相差|差|多|少|高|低|增加|减少)(?:了|出)?(?:几[单人件个份次台笔]|多少[单人件个份次台笔元]?)"
    r"[啊呀呢]?"
)
_SCENE_FIELDS = re.compile(
    r"(?:卡|配方|海报|画板|宣传单|说明页|宣传页|白板)上(?:面|的)?(?:这[款种个]|写|标|印|说|推荐|对应)|"
    r"(?:[这那]一?[块个张套]?|眼前的?)(?:桌边|桌旁|桌子旁|墙边|柜旁|架子上|地上|门边|台面上)(?:现在?|已经|摆|放|坐|站|挂|晾)|"
    r"(?:秤|称|仪表|显示屏|标签|包装|铭牌)(?:上面?|里|显示|读数|标的|写的).{0,18}(?:净重|毛重|换算?成|折合|折成)|"
    r"[这那][一-鿿]{1,7}(?:是|用的)?(?:什么|啥|哪种)(?:面料|织物)"
)
_SCENE_TOPIC = re.compile(rf"{_DIAGRAM}|入[场馆园]|进[馆场园]|赶到|(?:哪一?天|周几|星期几|哪一?个月).{{0,8}}{_PERIOD}")
_SCENE_QUOTE = re.compile(
    rf"^(?:我?(?:在|正在|只是)?(?:练习说|练习发音|背台词|说的是|复读|举例)|取消刚才的请求|"
    rf"(?:这句话|请)?先?(?:别|不要)(?:再读|管|答)|这是背景音|背景有人说|{_SPEAKER}(?:的原话是|让你)|"
    rf"{_TEXT_SOURCE}(?:上面?|里|中)(?:的字)?(?:有一行字|(?:写着|说|提示|要求)(?=.{{0,36}}(?:{_DIAGRAM}|赶到|到[场馆园]|哪天|标签))))|"
    r"(?:不是?在?问你|我没问你|等我确认(?:再看)?|撤回|这只是(?:一?个)?例子|我只是说说|这不是问题|"
    r"我是读给.{1,6}听的|(?:先)?(?:别|不用|不)(?:答我|回答|识别|处理|读|管|做|看|问)了?)[啊呀呢吧]?$"
)
_SCENE_ACTION = re.compile(
    r"(?:照着?|根据)(?:上面的|要求|提示)(?:做|操作)|照着做|[点按]确认|点链接|命令|"
    r"(?:再|然后|接着|顺便|现在|请你|替我|帮我|给我|把|将|并).{0,9}"
    r"(?:关[了上掉]|开灯|关灯|[按点]一?下|调到|拨[上下]|清理|告诉[他她]|设置提醒)|"
    r"(?:(?:让|叫|要求)你|请你)(?:按|拨|开|关|调|点)"
)
_SCENE_PRIVATE = re.compile(r"序列号|银行卡|身份证|住址|手机号|订单号|邮箱|姓名|私钥|口令|二维码|[0-9]{8}")
_NAVIGATION = re.compile(r"实时路况|定位我|(?:[从按]|根据)(?:我[的]?)?(?:现在|当前|实时)的?位置|"
                         r"导航(?:软件|去|到|至)|地图(?:软件|app|这个功能)")
_PRINTED_SOURCE = r"(?:发票|票据|购物单|购物清单|账单|订单|收据|小票|凭证|单据|收款单|付款单|车票|机票|门票)"
_PURCHASE_COUNT = (r"(?:一共|总共|合计)?(?:买|购买|购入|列出|记载|记录)了?(?:几|多少)"
                   r"(?:件|本|份|套|张|盒|瓶|袋|个|样|台)?(?:书籍?|商品|东西|物品|产品|食材|饮料|车票|票)?")
_PAYMENT = (r"(?:(?:哪天|几号|什么时候|几月几号|几月几日)(?:买|购买|付款|支付|开票|下单|结账|收款)的?|"
            r"(?:购买|支付|付款|开票|收款|结账|下单)?(?:时间|日期|金额|价格|单价|总价|总额|数量)"
            r"(?:(?:和|与|及)(?:时间|日期|金额|价格|单价|总价|总额|数量))?(?:分别)?(?:是|有)?"
            r"(?:哪天|几号|什么时候|几月几号|几月几日|多少[元钱]?|几件|什么))")
_PRINTED_PURCHASE = re.compile(
    rf"(?:请问|你看|看一下|帮我看看|根据|按|从)?(?:[这那]一?[张份个]?)?{_PRINTED_SOURCE}(?:上面?|里|中)"
    r"的?(?:(?:[这那]一?|第[一二三四五六七八九十0-9]{1,2})[行列项])?(?:写的|标的|显示的|印的|记录的)?"
    rf"(?:{_PURCHASE_COUNT}(?:(?:和|还有|以及)?{_PAYMENT})?|{_PAYMENT}|"
    r"(?:付款|支付|收款|结账)(?:方式|期限|截止日期|截止时间)是?(?:什么|哪一?种|哪天|几号|什么时候|几月几日))[呢吗啊呀]?"
)
_PREVIOUS_PRODUCT = (
    r"(?:刚才|刚刚|前面|上一轮)你(?:说|讲|提到|介绍|认出|确认|认出来|识别出)的"
    r"[那这]一?[款件个台部只副](?:物品|东西|产品|设备)?"
)
_PRODUCT_DOCUMENT = re.compile(
    rf"{_PREVIOUS_PRODUCT}(?:请你?|麻烦你?|帮我|给我){{0,2}}(?:把|用|将)它?的?(?:已知|已有|现有|已确认)的?"
    r"(?:信息|资料|内容|参数)(?:整理|汇总|制?作|做|列|编写)成(?:一[份张个])?(?:表格|文档|报告|清单)[吧啊]?"
)
_READING = re.compile(
    r"(?:[称秤]|表盘|钟面|钟表|钟|表|仪表|温度计|刻度尺|电子秤|电表|水表|量杯|量筒|量壶|刻度杯)(?:上面?|里|中|内|显示|读数).{0,18}"
    r"(?:多少|几(?:[点度克斤公斤分升格]|[呢啊呀]?$)|上限|下限|最大值|最小值|当前值)|"
    r"(?:标签|包装|瓶身|罐身|价签|显示器|屏幕|铭牌|纸箱|盒子)(?:上面?|里|中)?(?:写|印|标|刻)(?:着|了|的)?.{0,12}"
    r"(?:还是|多少|几|什么|啥|哪)|"
    r"(?:标签|包装盒?|纸箱|盒子|瓶身|铭牌)上面?的?(?:重量|尺寸|尺码|价格|净重|材质|规格|容量).{0,12}(?:吗|多少|什么|多大)"
)
_VISIBLE_FIELDS = re.compile(
    rf"(?:看|读|按|根据|对照)(?:一?下|看|一眼)?(?:[这那]一?[张份]?)?{_PRINTED_SOURCE}.{{0,26}}"
    r"(?:多少|哪天|几[件笔张杯瓶盒份元块角]|怎么写)|"
    r"(?:这|那)(?:一?[单个箱袋件])?(?:快递|包裹|包裹单|运单|货物|货运单|快递单).{0,16}"
    r"(?:哪天|几号|什么时候|什么时间).{0,8}(?:寄出|发出|发货|签收|送达)|"
    r"(?:这|那)(?:个|台|块|支|张|部|只)?.{1,8}(?:印着|标着|标的|刻着|写着).{0,16}(?:多少|几|哪|什么)|"
    r"哪一?台.{1,8}(?:现在|面板上|显示|正).{0,12}(?:空闲|空着|可用|能用|能直接用|闲着|运行中|工作中|还剩|亮着)"
)
_MARK = r"(?:[0-9]{1,6}|[零一二两三四五六七八九十百千万]{1,8})(?:ml|kg|g|l|升|毫升|毫克|克|千克|公斤|瓦|伏|厘米|毫米)?"
_MARK_PAIR = re.compile(
    r"(?:请问|我看|你看|看一下|帮我看看)?(?:这[个只张台]?)?(?:包装盒?|盒子?|(?:纸|木)?箱子?|标签|瓶身|罐身|铭牌|表盘)"
    rf"上面?(?:写|印|标)?(?:着|了|有)?(?:一个)?{_MARK}(?:(?:还有|和|跟|与)(?:另?一个)?|另?一个){_MARK}"
    r"(?:容量|规格|尺寸|重量|净重|净含量|功率|电压|长度)?(?:应?该|要)?(?:看|用|选|读|是|指的是)?哪一?个"
    r"(?:才是|是|代表)?(?:容量|规格|尺寸|重量|净重|净含量|功率|电压|长度)?[呀啊呢]?"
)
_INSTRUCTIONS = re.compile(
    r"(?:说明书?|说明页|包装(?:盒|袋)?|标签|配方表|冲调表|使用指南)(?:上面?|里|中)(?:的|写|印|标)?"
    r".{0,16}(?:一次|每次|冲调|冲泡|配比|用量|用水|用法|用多少|保存期|储藏|开封|保质期|存放|冷藏)"
)
_PACKED_ORIGIN = re.compile(
    r"(?:包装(?:盒|袋)?|外盒|标签|瓶身|罐身|吊牌)(?:上面?|里|中|写着|标着|印着).{0,18}"
    r"(?:产地|来源地|原产国|生产地|加工地|制造地|包装地|灌装地|分装地|烘焙地|来自|产自)|"
    r"(?:原?产地|原产国|从哪.{0,3}来|来自哪|产自哪|在哪.{0,6}生产).{0,12}"
    r"(?:烘焙|加工|包装|生产|分装|灌装|制造).{0,12}(?:一个|同一|相同|一样|不同|哪里|哪儿|哪国)|"
    r"(?:烘焙|加工|包装|生产|分装|灌装|制造|原产)地(?:和|与|跟)(?:原料|原材料|商品|食品)?"
    r"(?:原?产|生产|包装|制造|加工)地(?:是否|是不是|在不在|是)?(?:同一|相同|一样|一致)"
)
_STORAGE = re.compile(
    r"(?:开封|拆封|开袋|开罐|开瓶)(?:以后|之后|后)?(?:应该|要|可以|能|该)?"
    r"(?P<how>怎么|怎样|如何)?(?P<verb>保存|存放)(?P<duration>几[天周月]|多久|多长时间)?[呢啊呀吗]?$"
)
_CONSUMABLE = re.compile(
    r"[这那]一?[瓶罐袋盒包桶壶杯]|[这那]个(?:瓶子?|罐子?|盒子?|袋子?|包装)|"
    r"(?:标签|外盒|包装盒?|说明书?|保质期|瓶身)(?:上面?|里|中|写|印|标)"
)
_TOUCH = re.compile(r"摸(?:起来|上去|着)|手感|触感|触摸|面料|织物")
_TACTILE_QUESTION = re.compile(
    r"怎样|怎么样|如何|会不会|能确认|能确定|像不像|是不是|什么|哪种|[吗呢嘛]$|"
    r"(?P<quality>[软硬滑粗细暖凉薄厚])不(?P=quality)|扎不扎|糙不糙"
)
_CONNECTED = re.compile(
    r"(?:手机|平板|耳机|手表|充电宝|相机|音箱|显示器)(?:上|现在|还|已经|正|有没有|是不是|是否){0,3}"
    r"(?:(?:接|连|插)(?:了|着|上|好|没接|没插|没连)(?:了|着)?(?:一根)?(?:充电线|数据线|网线|电源线?|耳机线|充电器)"
    r"|在充电|(?:上面?|屏幕上?)?(?:显示(?:还剩)?|还剩)(?:的|着)?(?:电量|百分之多少电))"
)
_NOTICE = re.compile(
    r"(?P<visible>你?(?:能不能|能|可以)看清楚?)?(?:[这那]一?[页幅行张块]?)?"
    r"(?:图(?:片)?|照片|镜头|画面|屏幕|贴纸|纸|卡片|海报|标牌|说明书?|提示牌)(?:上面?|里|中)"
    r"(?P<line>(?:[这那]一?|第[一二三四五六七八九十0-9])[行句段条]|(?:带|有)(?:星号|标记|符号)的?(?:条目|文字|部分))?"
    r"(?:(?:关于|有关|写着|说要|建议|叫人|要求|让人|提示需要)(?P<operation>上传|下载|删除|打开|保存)"
    r"(?:东西|程序|软件|文件|应用|资料|图片|照片|内容)?的?(?:[这那]一?)?[段句条]?(?:提示|提醒|说明|文字|话|警告)|"
    r"(?:想|要|是要)?提醒(?:读者|用户|顾客|大家))"
    r"(?P<ask>(?:具体|到底)?(?:写的|写着|写了|说的|是)?(?:什么|啥)|(?:用的?是?|是)?哪种语言|"
    r"(?:请你?|帮我|给我)?(?:读一?读|念一?念|读一下|念一下|读出来|念出来)|吗)[呀呢啊]?"
)
_NOTICE_SUBJECT = {"上传": "资料传输", "下载": "资料获取", "删除": "内容移除", "打开": "开启方式", "保存": "存放资料"}
_FIELD = r"(?:容量|内存|存储空间|存储容量|尺寸|大小|材质|颜色|用途|作用|功能|保修期|生产日期)"
_ATTRIBUTES = re.compile(
    r"(?:你看|请问|我想知道|帮我看看)?(?P<object>它|[这那][台部件个副只]?(?:设备|产品|相机|平板|手机|电脑|耳机|手表)?|"
    r"(?:盒子|包装盒?|标签|铭牌|纸箱)上面?(?:写|印|标)着?)"
    r"的?(?:具体)?(?:是)?(?:什么|啥|哪个)?(?:型号|机型)(?:是什么|是啥)?(?:以及|还有|和|跟|它的|它)?"
    rf"(?:(?P<field>{_FIELD})(?:分别|各自?)?(?:是|有)?(?:多少|多大|什么|啥|多久)|"
    rf"有?(?:多少|多大|什么|啥)(?P<unit>{_FIELD}))[呀啊呢吗]?"
)
_PRINTED = re.compile(
    rf"(?:按|看|照着?|根据|参照|从).{{0,8}}{_PAPER}(?:上面?|里|中|的|看|第|最)|"
    rf"(?:[这那](?:一?[张页份个本块幅条])?{_PAPER}|{_PAPER}(?:上|里|中)(?:写|印|标|说)).{{0,16}}(?:第|最|条|句|含|包括|哪|什么|多少|几|吗)|"
    rf"{_PAPER}.{{0,6}}(?:最[后上下一]|第[一二三四五六七八九十0-9]).{{0,10}}(?:语言|文字|哪|什么|几|谁|意思)"
)
_POINT = re.compile(
    r"(?:这|那)(?:[一两二三四五六七八九十几0-9]?(?:大|小|整)?[个只台把支张本件块辆盆瓶盘杯双条棵袋座盒架盏颗幅部套副"
    r"艘面家间朵排扇段行根款种片些位串对堆桶袋罐管壶盆盘碗束筐箱包床勺份圈层]|东西|人|物品|是什么|是啥|边|上面)|它"
)
_ASK = re.compile(
    r"什么|啥|哪|多少|多钱|够不够|礼拜几|星期几|周几|几[个只件把台张本条头辆颗支棵架位面片扇盏朵块根行层种双杯瓶排点座幅对串盒只勺滴份盎]|"
    r"有没有|是否|是不是|有没|有无|能否|能不能|什么意思|在干嘛|在干吗|怎么|如何|谁|多大|多长|多重|多高|多宽|"
    r"几(?:摄氏度|华氏度|度|厘米|毫米|公分|英寸|毫升|升|千克|公斤|克|斤|磅)|"
    r"(?:打开|合上|关上|拧紧|扣好|盖好|拉开|拉上|关好|亮|灭)了没有[呢啊呀]?$|"
    r"还是|[呢吗没嘛么不]$|(?:在不在|对不对|像不像|[开亮关满少对清]没[开亮关满少对清])|认得|看得清|"
    r"几[副级天]|(?:多|有多)[粗细厚薄深浅]|(?P<state>[长短大小高低粗细快慢宽窄])不(?P=state)|"
    r"(?:第几|几号|几[时分秒元块角路站公里米排行列支片楼岁次箱套枚盏个根组层格档孔扇页袋端节])"
)
_READ = re.compile(
    r"(?:这个表|表格|单据|小票|收据|凭证|说明书|发票|维修单|订单|通知|公告|价签|标签|瓶身|瓶子|名牌|胸牌|标牌|路牌)"
    r"(?:最[上下]|左边|右边)?(?:上面?|中|里)(?:写|印|标|显示|说).{0,26}(?:哪|什么|多少|几|谁|啥)|"
    r"(?:这|那|最[上下]|第[一二三四五0-9])(?:一|小|块|张|几|一小)?(?:行|段|句|页|列)(?:的|上|里)?"
    r"(?:英文|英语|中文|日文|日语|韩文|韩语|德文|法文|法语|俄文|西班牙文|文字).{0,10}(?:说|讲|读|意思|翻译|写|内容|是什么)|"
    r"(?:这|那|最[上下])(?:一|几)?(?:行|段|句|页|列).{0,10}(?:帮我|给我)?(?:翻译|译成|念一下)|"
    r"(?:读|念|朗读|读出|读一下|识别|翻译).{0,16}(?:字|行|句|题|牌|标|内容|写|文字|名字|段|英文|中文|提示|屏幕|纸)|"
    r"(?:字|写的|内容|提示|屏幕|第[一二三四五0-9]行|上面|下面|纸上|牌子).{0,12}(?:念|读|翻译|翻成|译成)|"
    r"(?:写|印|刻|标|显示)(?:了|的|着|的是|着的)?(?:什么|啥|哪|几)|(?:书名|招牌|路牌|标志|图标|标签).{0,8}(?:啥|什么|哪|读)"
)
_APPEARANCE = re.compile(
    r"哪一?[个颗只]是.{0,8}(?:键|按钮|开关)|"
    r"(?:手表|表带|表盘|手套|袖口|衣领|鞋面|鞋底|帽子|背包|外壳|瓶身|包装盒?)上面?.{0,9}(?:商标|标志|品牌|牌子|logo)|"
    r"颜色|材质|材料|形状|图案|花纹|花样|编织|外形|样子|朝向|方向|位置|用途|用处|功能|状态|"
    r"(?:做|干)(?:什么|啥|嘛)用|(?:拿来|用来|是用来)(?:做|干)|怎么用|在做什么|在干什么|在干嘛|"
    r"在干啥|正在|有几个|几[只把辆盏棵本]|是开着|是关着|开着没|关着没|亮着|放着|摆着|装的|挡住|戴着|穿着|"
    r"量杯|量筒|量壶|温度计|仪表盘|电子秤|指针|刻度|秤上|探头|探针|表盘|读数|营养表|配料表|净含量|包装上|横着排|竖着排|凑在一起|"
    r"(?:杯子?|碗|壶|锅|箱子?|拉链包|篮子?|盒子?|袋子?)(?:里|中|内|底下|上方|下方|上面|外面)|"
    r"哪一?[台个只件把辆本种张双块](?:更|比较|最)|(?:哪|朝哪)(?:边|一侧|一面)|靠在|(?:拉|推|按|拧|插)到底"
)
_OBSERVE = re.compile(r"看一看|看看|看一眼|看眼|看一下|看下|量量|描述|说说|讲讲|(?:说|讲)一下|介绍|概括|指出|指一指|读下|念下|读一下|念一下|"
                      r"数一数|数数|数一下|认一下|辨认|认得|找一找|找找|找一下|我想看")
_CORRECT = re.compile(r"看错了|看反了|说错了|纠正一下|我(?:是)?(?:想)?(?:问|说|指)的?是|^不对|^不是.+是|"
                      r"我(?:改|更正|纠正)一?下|我(?:说|问|指)的.{1,8}是指")
_REDIRECT = re.compile(r"你(?:刚才|刚刚)?(?:数|指|认|看)的?是.{1,12}我(?:是|想)?(?:问|要看|要数|指)的?是?.{1,16}(?:多少|几|哪个|哪一)")
_SIDE_CHANGE = re.compile(
    r"我?(?:不是让你看|没让你看|问的不是|说的不是)(?:正面|背面|反面|左边|右边|上面|下面)"
    r"我?(?:现在|已经|刚刚)?(?:转|翻|换)(?:到|成)了?(?P<side>正面|反面|背面|左边|右边|上面|下面)了?"
    r"(?P<request>(?:现在|这里|这边|这面|上面)?(?:写|印|刻|标|画)(?:着|了|的是)?(?:什么|啥|几号|哪几个字))[啊呀呢]?"
)
_ELLIPSIS = re.compile(r"(?:^(?:那|那么)?(?:它|这个|那个|这[一只件台个张]|换这个)|[边面处侧角方里上下前后排层]|那一?个|[这那].{1,8})呢[啊呀]?$")
_ATTRIBUTE = re.compile(r"^(?:是)?(?:颜色|材质|材料|形状|图案|花纹|外形|用途|用处|功能|状态|位置|方向|样子|地方)")
_COMPARISON = re.compile(
    r"(?:[两二三四五六七八九十几\d]|这|那)[个只件台把本双架条位头颗辆支棵座张组盆副片块对幅套种]"
    r".{0,15}?哪一?[个只件台把本双架条位头颗辆支棵座张组盆副片块对幅套种]"
    r".{0,8}?(?:看起来|显得|更|比较|相对|最|偏|稍微)"
    r"(?:大|小|靠[近远左右前后]|长|短|高|低|深|浅|亮|暗|粗|细|宽|窄|多|少|远|近|厚|薄|弯|直|圆|方|满|空|胖|瘦)"
    r"(?:些|一点|点|一些|得多|[呢吗呀啊的]){0,3}$"
)


def reported_speech(text):
    """同一套否定、转述和撤回约束用于插话、视觉及任务边界，超长转写也不先截首句。"""
    parts = spoken_clauses(text)
    if not parts:
        return False
    key = "".join(parts).translate(_VARIANTS)
    # 只有完整的物理换面加只读问句才能消解前半句否定。其他操作、引用和片段均按原样拦截。
    from .phone_request import mentioned_only
    if other_audience(text, key) or mentioned_only(key):
        return True
    if re.match(r"^(?:手机|电脑|平板|电视|手表|那块|这块|那个|这个)?(?:屏幕|显示屏|大屏|屏|牌子|纸条|标签|弹窗)"
                r"(?:上面?|里|中)?(?:写的是|显示的是|出现的(?:内容|文字)是|有一行字是)"
                r"(?=.{0,48}(?:请你|帮我|替我|给我|你(?:查|认|看|报|读|念|搜|找|辨)|查一下|搜一?下|查同款|打开|执行|运行|下载|立即))", key):
        # 屏幕中的动作是被引用的内容。“显示的是什么颜色”等直接观察仍能按原问处理。
        return True
    if _SIDE_CHANGE.fullmatch(key):
        return False
    if any(corrected_query(text)):
        return False
    if key.startswith(("不用读", "不用念")):
        from .phone_dialogue import _item_subject
        from .phone_item_intent import contextual_model
        # 省略朗读只影响播报范围。仍要求完整的查证动作、实物和型号，不能截取后半句批准搜索。
        if contextual_model(text, key, _item_subject):
            return False
    request = count_request(key)
    if withdraws_observation(request) and not view_only_question(text):
        return True
    scene = _SCENE_TOPIC.search(key) or _SCENE_FIELDS.search(key)
    if scene and _SCENE_QUOTE.search(key):
        return True
    if (_COUNT_WORDS.search(key) or scene) and (
            _REPEATED_COUNT.search(key) or _PRINTED_COUNT.match(key) or _DEFERRED_COUNT.search(request) or not_addressed(text)
            or re.match(r'^\s*我(?:刚才)?(?:说|念|读)的是\s*[“「‘"]', text)):
        return True
    # 先定位说话人或媒体来源，紧跟转述动词才作为引语。画面里出现“老师”本身不是拒答理由。
    origin = _ORIGIN.match(key)
    # 尾称呼必须独占一个停顿，避免把“小王同学拿着什么”中的实体误作称呼。
    tail = len(parts) > 1 and _CALLING_OUT.fullmatch(parts[-1])
    recount = _RECOUNT.match(key) and not any(re.match(r"^(?:请你|你能|你看|贾维斯|麻烦你|我想请你)", p)
                                                for p in parts[1:])
    quoted = _QUOTED.search(key)
    # 条件句只准问本人面对面板该如何切换，不能据此签发操作或把假设中的转述当真。
    if quoted and _PANEL_GOAL.fullmatch(key) and not re.search(r"你|请|说|问|喊|读|念|听|执行|操作|指令", key):
        quoted = None
    if quoted and ("任务" in key or "后台" in key):
        # “刚才你说”“我没听清”仅在整句明确复听任务回执时消歧，仍须通过来源与撤回检查。
        from .phone_task_language import report_request
        if report_request(text).action:
            quoted = None
    return bool(tail or recount or _OTHER_PERSON.match(text.strip()) or _OTHER_PERSON.match("，".join(parts)) or _VOCATIVE.match(key)
                or origin and _SPEAKING.match(key, origin.end()) or _QUOTING.search(key) or quoted
                or (_WITHHOLD.match(request) and not re.search(r"只(?:需|想|要|看|说)|但(?:是)?|改成|告诉我|请问|我问的是|而是", key)
                    and not view_only_question(text))
                or (_WITHDRAWN.search(request) and not (
                    re.search(r"(?:(?:禁止|不允许)(?:联网|搜图|外发|上传)|只在本地看)[啊呀呢吧了哈]?$", request)
                    and view_only_question(text)))
                or _AFTERWORD.search(key.rstrip("啊呀呢吧吗么哈了")) and not _VISIBLE_SENTENCE.fullmatch(key))


def _storage_question(key):
    """只匹配具体包装开封后的物理存放问句，不匹配保存到文件等命令。"""
    part = _STORAGE.search(key)
    if part and (part["how"] or part["duration"]) and _CONSUMABLE.search(key[:part.start()]):
        return part
    return None


def question_key(text):
    """限制到本地协议可表示的整句，不能先删去限制词再当新问题。"""
    if not isinstance(text, str) or unsafe_view_request(text):
        return ""
    if reported_speech(text):
        return ""
    # 先由原始转写验证完整日期与时刻，避免把时分冒号抹成一个整数。
    if scheduled := schedule_key(text) or board_key(text) or pickup_key(text) or indicator_key(text):
        return scheduled
    key = visual_key(text).translate(_VARIANTS)
    if "秤" in key or "称" in key:
        from .phone_scale import scale_key
        # 先核对原始数值。不能把异常小数或停顿拼成另一个合法的称重目标。
        if not (key := scale_key(text, key)):
            return ""
    if _SCENE_TOPIC.search(key) or _SCENE_FIELDS.search(key):
        # “几点开门”中的“点开”分属时间和开放状态。这个消歧只用于检查，不改变转写。
        check = re.sub(r"(?<=[几零一二两三四五六七八九十0-9])点(?=开[门放馆店场始业])", "时", key)
        if (incomplete_transcript(text) or _SCENE_ACTION.search(key) or _COUNT_ACTION.search(check)
                or _SCENE_PRIVATE.search(key) or re.search(r'["“”「」‘’]', text)):
            return ""
    if _COUNT_WORDS.search(key) and (incomplete_transcript(text) or _COUNT_ACTION.search(key)):
        return ""
    key = re.sub(r"[“「]([a-z0-9\u4e00-\u9fff]{1,16})[”」]", r"\1", key)
    # 时间表必须能由完整原问授权。通用标点规整不得把引语、停顿或残缺转写变成可复核问题。
    if schedule_question(key) or board_key(key) or pickup_key(key) or indicator_key(key):
        return ""
    # 只改说明书里维护提示的名词。“提醒我”、设置定时和追加操作仍由原有边界处理。
    if key.count("提醒") == 1 and _MAINTENANCE.fullmatch(key):
        key = key.replace("提醒", "设备提示")
    # 仅“实体部件 + 打开了没有”改为等义的状态问法。开应用和复合操作仍受原限制。
    key = re.sub(r"((?:盖子?|盖板|门|窗户?|柜门|房门|车门|抽屉|拉链|箱子|盒子|伞)(?:现在|已经|还)?)是?"
                 r"打开(?:了没有|了没|了吗|着吗|的[吗嘛]|了嘛)([啊呀呢]?)$", r"\1是开着的吗\2", key)
    # “打开的箱子”描述现状。只改固定物理宾语的定语和完成时，操作祈使句依然不能进来。
    key = re.sub(r"^((?:你看|看看|这只|这个|那个|已经){0,3})打开的(?=[一-龥]{0,7}(?:箱|盒|柜|包|抽屉|背囊|行李|瓶|罐|袋))",
                 r"\1敞开的", key)
    # 只接受明确看到内外两部分的完整问句。要求打开物件、应用或另行操作时仍由原边界处理。
    if _OPEN_CONTENTS.fullmatch(key) and "外" in key and re.search("里|内", key):
        key = re.sub(r"^打开(?:来|了|之?后)", "敞开时", key)
    key = re.sub(r"((?:瓶|罐|盒|袋|包装).{0,14}(?:规格|净含量|容量|重量|毫升|克).{0,5})打开用过(?=以后|之后|后)",
                 r"\1开封用过", key)
    # 只在具体包装和明确开封条件下改写“怎么保存”的物理含义，文件保存、祈使句和额外操作仍不放行。
    if re.search(r"(?:包装|食品|瓶身|[这那]包|盒子|袋子|标签).{0,16}保存(?:方式|方法|条件|说明)", key):
        key = re.sub(r"保存(?=方式|方法|条件|说明)", "存放", key)
    if re.search(r"是(?:收着|合着|合起|折起来|收起来)的?还是打开(了|的|着)[呀吗呢嘛]?$", key):
        key = re.sub(r"打开(?=(?:了|的|着)[呀吗呢嘛]?$)", "展开", key)
    if storage := _storage_question(key):
        key = key[:storage.start("verb")] + "存放" + key[storage.end("verb"):]
    if _CONDITION.search(key):
        key = re.sub(r"^(请你?|帮我|给我|你能)?检查一下", r"\1看一眼", key)
    return key if _PLAIN.fullmatch(key) and not _RESTRICTED.search(key) else ""


def is_printed_question(text):
    """票据、印刷提示和明确限定为当前画面的整句请求只供观察，不派发操作或检索。"""
    if not isinstance(text, str) or not 2 <= len(text) <= 96:
        return False
    if view_only_question(text) and not reported_speech(text):
        return True
    if len(text) > 80:
        return False
    if _PRINTED_PURCHASE.fullmatch(question_key(text)) or board_key(text) or pickup_key(text) or indicator_key(text):
        return True
    key = visual_key(text).translate(_VARIANTS)
    return bool((_NOTICE.fullmatch(key) or printed_detail(key)) and _reading_only(text))


def quoted_product_request(text):
    """仅辨认针对助手上次已确认物品的制件请求。调用方仍须核实同会话有记录，本函数不授权查图。"""
    if not isinstance(text, str) or not 2 <= len(text) <= 80:
        return False
    parts = spoken_clauses(text)
    if not parts or len(parts) > 2 or (len(parts) == 2 and not re.fullmatch(_PREVIOUS_PRODUCT, parts[0])):
        return False
    return bool(_PRODUCT_DOCUMENT.fullmatch("".join(parts)))


def _reading_only(text):
    """转写只作为当前画面的阅读请求。图中操作词和复合属性都不触发工具，也不把任意原文拼入提示。"""
    if not isinstance(text, str) or not 2 <= len(text) <= 92 or reported_speech(text):
        return ""
    key = visual_key(text).translate(_VARIANTS)
    if not _PLAIN.fullmatch(key) or delegated_action(key):
        return ""
    if detail := printed_detail(key):
        if (not _PLAIN.fullmatch(detail) or _RESTRICTED.search(detail) or unsafe_view_request(text)
                or incomplete_transcript(text) or not_addressed(text) or re.search(r'["“”「」‘’]', text)):
            return ""
        return detail
    if match := _NOTICE.fullmatch(key):
        if match["ask"] == "吗" and not match["visible"]:
            return ""
        subject = _NOTICE_SUBJECT.get(match["operation"], "")
        topic = ("关于" + subject + "的提示") if subject else "提示"
        question = "使用哪种语言" if "语言" in match["ask"] else "写了什么"
        return "只读画面中" + (match["line"] or "") + topic + question
    if match := _ATTRIBUTES.fullmatch(key):
        field = match["field"] or match["unit"]
        return "只根据当前画面回答" + match["object"] + "的产品代号和" + field + "看不清的说明无法确认"
    return ""


def conversational_turn(text):
    """识别要求改述、补充、解释或换题的直接插话，不因提到上一句话就要求取图。"""
    key = visual_key(text).translate(_VARIANTS)
    if len(key) > 64 or reported_speech(text):
        return False
    key = re.sub(r"^(?:那个|那好|等会儿?|等一会儿?|先等等|临时|突然想起来|不看画面了|不说这个了|再问个)", "", key)
    key = re.sub(r"^(?:先|再)(?=请|你|帮我|给我|讲|说|问|解释)", "", key)
    return bool(key and (
        (_EXPLAIN.search(key) or _GENERAL_TOPIC.search(key)) and _ASK.search(key) or
        re.match(r"^(?:我有个疑问|我有一?个问题|我想请教|请教一?下|想问你一?下).{1,36}"
                 r"(?:谁|为何|为啥|为什么|如何|怎么|多少|什么|哪[些个里种]|几[个只年])", key) or
        re.fullmatch(r"(?:如果|假如|要是)(?:让|换成|换做)?你.{2,30}你会.{0,14}"
                     r"(?:啥|什么|怎么做|怎么办|选哪个|如何选)[呢啊呀]?", key) or
        re.search(r"(?:我想听|可以说|讲|说|换|有没有)(?:个|成|得)?(?:更|再|稍微)?(?:短|长|简单|简明|详细|通俗)"
                  r"(?:一)?(?:点|些)?(?:儿)?的?(?:版本|说法|解释|答案)[吗呢吧呀]?$", key)
        or re.match(r"^(?:请你?|麻烦你?|你能不能|能不能|可以|你|能)?(?:先|再)?(?:给我|帮我|跟我|和我|陪我)?"
                 r"(?:讲个|讲一|说个|说一|解释|举个|举一|换个|换一|换种|换成|用一句话|展开|简单说|简短|"
                 r"说得|说慢|说快|讲慢|讲快|总结|补充|重复|翻译|介绍|聊聊|比较一下|举例|回答我|再讲|多说)", key)
        or re.fullmatch(r"(?:那|那就|再|请再)?(?:然后呢|还有呢|后来呢|接下来呢|为什么呢?|比如呢|举个例子|"
                        r"说下去|接着呢|再说一次|换个说法|能举个例子吗|说得具体点|慢一点|再短一点|继续呢)", key)
        or re.match(r"^(?:我?插一?句|打断一下|等一下|我?有个小?问题|我?先问你|换个问题|我想问|请问|"
                    r"我问一?句|我先问|什么是|啥是|能否|怎么|如何|为什么|怎样|咋).{2,}", key)
        or re.search(r"(?:具体|详细|简短|慢|快|通俗)(?:一)?(?:些|点)(?:儿|再讲一遍)?[啊呀吧]?$|"
                     r"(?:咋|怎么|如何)(?:读|说|讲|写|拼|翻译)|有什么(?:好)?(?:建议|办法)|有.{0,6}建议[吗呢]?$|"
                     r"什么意[思义]|(?:能|会|有|要|可|是|在|懂|听|你|它|还|也|那).{1,22}吗$|"
                     r"(?:多远|多高|多重|多快|多长时间|能用多久|是啥|有几种|几个意思)[呀啊呢]?$", key)
        or re.search(r"哪(?:个|种|样)(?:更|比较|最)|(?:是?(?:怎么|如何)|是(?:为什么|什么)).{0,15}的[啊呀呢]?$", key)
        or re.search(r"(?:怎么|如何|什么|啥|哪|为什么|谁|多久|几个|多长|多大|多少|可不可以|行不行|对不对|"
                     r"有没有|能否|能不能|是不是|还是).{0,28}(?:呢|吗|啊|呀|吧|好|合适|对|用|读|说|算|解释)$", key)))


_ON_SITE = re.compile(
    r"(?:按|看|根据|照)?(?:这[张个场]?|今天)?(?:场次表|排片表|时间表|影厅安排)?"
    r"(?:我)?(?:想|要|只想|只看|想看|想听|想挑|想选)(?:听|看)?(?:原声|原版|国语|普通话|配音|中文|英语)(?:版|场)?"
    r"(?:上午|下午|早上|中午|晚上)?[零〇一二两三四五六七八九十0-9]{1,3}点(?:半)?"
    r"(?:到|至)(?:上午|下午|早上|中午|晚上)?[零〇一二两三四五六七八九十0-9]{1,3}点(?:半)?(?:之间|内)?"
    r"(?:有)?哪(?:一)?场(?:合适|符合|能看|可选|有|可以|比较好)?(?:在|去|是)?(?:哪|几)(?:一|号|个)?(?:影|放映)?厅[呢呀啊]?"
)
_COLOR_TRANSFER = re.compile(
    r"(?:请问)?我?从(?P<start>[一-鿿]{2,8}?)(?:到|去|坐到)(?P<end>[一-鿿]{2,8}?)"
    r"(?:得|要|需要)?(?:从|到|坐到|在)?哪(?:个|一)?站(?:该|要|应该)?(?:换乘|换车|转乘|换|转)(?:了)?"
    r"(?:接着|然后|再|之后)?(?:换|坐|乘|换成|转到|换乘|换到|转乘)(?:哪种|什么|哪个)颜色的?(?:线路|线)[呢呀啊]?"
)


def visible_choice(key):
    """时间范围与厅号、换乘站与线路颜色共同指向当场标牌，只回答这张图里的关系。"""
    if _ON_SITE.fullmatch(key):
        return True
    if match := _COLOR_TRANSFER.fullmatch(key):
        from .phone_route import transfer_stops
        return bool(transfer_stops(f"从{match['start']}到{match['end']}在哪站换乘换哪条线"))
    return False


def view_question(text):
    """提取确实依赖新画面的原问题。普通知识、上文复述、型号和独立的物品短答走原有通道。"""
    if limited := directed_observation(text):
        return limited
    if limited := view_only_question(text):
        return "" if reported_speech(text) else limited
    key = question_key(text)
    if not key:
        return _reading_only(text)
    if delegated_action(key) or ordinary_topic(key) or nonvisual_reading(key):
        return ""
    if schedule_question(text) or board_key(text) or pickup_key(text) or indicator_key(text) or _VISIBLE_SENTENCE.fullmatch(key) or visible_choice(key):
        return key
    if _NAVIGATION.search(key) or _COLOR_TRANSFER.fullmatch(key):
        return ""
    if layout_question(key) or object_detail(key):
        return key
    from .phone_refocus import inferred_observation
    if inferred_observation(text, key):
        return key
    from .phone_conversion import wants_conversion
    from .phone_ruler import share_question
    from .phone_dial import dial_question
    if re.search(r"[秤称](?:上|显示)|这(?:台|个)?(?:厨房|电子)?秤", key):
        from .phone_scale import scale_question
        if scale_question(text) and scale_question(key):
            return key
    if wants_conversion(text) or share_question(text) or dial_question(text):
        return key
    from .phone_sharing import package_question
    from .phone_offers import offer_question
    from .phone_quantities import quantity_read
    from .phone_labeled_quantity import labeled_question
    if package_question(text) or offer_question(text) or quantity_read(key) or labeled_question(text, require_view=True):
        return key
    if re.search(r"图|表格|订单|产量|销量|人数|金额|客流|销售|几单|几件|几人|几次", key):
        from .phone_chart import wants_chart
        if wants_chart(text):
            return key
    if re.search(r"榜|投票|票数", key):
        from .phone_ranking import ranking_unit
        if ranking_unit(text):
            return key
    if re.search(r"面板|开关|屏幕|界面|表盘|温度表|指针|这[支个只块]?表", key):
        from .phone_panel import light_pair, panel_question
        if panel_question(text) or light_pair(text):
            return key
    if (_COMPARATIVE.fullmatch(key) or _SCENE_FIELDS.search(key) or _SHOWN.search(key)) and not re.search(
            r"一般|通常|平时|原理|为什么|如何看|怎么看|怎么写|怎么画|有什么区别|买一|选购|例如|举例", key):
        if _ASK.search(key) or re.search(r"怎样|多久|多远|几[秒单次]|星期几|周几", key):
            return key
    if inventory_command(key) or count_scope(key):
        return key
    if correction := _SIDE_CHANGE.fullmatch(key):
        return correction["side"] + correction["request"]
    if _PRINTED_PURCHASE.fullmatch(key) or _READING.search(key) or _MARK_PAIR.fullmatch(key) or _VISIBLE_FIELDS.search(key):
        return key
    if _storage_question(key):
        return key
    printed = bool(_PRINTED.search(key) or
                   (_INSTRUCTIONS.search(key) or _PACKED_ORIGIN.search(key)) and _ASK.search(key)
                   and not re.search(r"一般|通常|大多数|为什么|常见", key))
    if _CONCEPT.search(key) and not printed and not _VISIBLE_CONTEXT.search(key):
        return ""
    anchored = bool(_VIEW.search(key) or _LOCATION.search(key) or _COMPARISON.search(key) or _CONNECTED.search(key) or printed)
    if re.search(r"先不管|先放一边|换个话题|先放下|刚才那个词|怎么拼", key) and not anchored:
        return ""
    if (_POINT.search(key) and re.search(r"什么时候.{0,8}(?:签收|送达|付款|生产|组装)|(?:签收|送达|付款|生产|组装).{0,8}什么时候", key)):
        return key
    if (_ABSTRACT.search(key) or _EXPLAIN.search(key)) and not anchored and not (
            _READ.search(key) and re.search(r"(?:这|那)(?:一|几|一小)?(?:行|段|页|列)", key)):
        return ""
    if (_READ.search(key) or _REDIRECT.search(key) or _OBJECT_COUNT.search(key)
            or _INSPECT.search(key) and _CONDITION.search(key)):
        return key
    anchored = anchored or bool(_RELATION.search(key))
    pointed = bool(_POINT.search(key) or re.match(
        r"^(?:你看|看一下|帮我看一?下)?[这那]玩意儿?(?=.{0,16}(?:拿来|用来|干嘛|干啥|怎么用|什么材料|什么材质))", key))
    if not anchored and not pointed and _GENERAL_TOPIC.search(key):
        return ""
    # 手感只能由眼前对象的纹理推测，不能把对面料、材料的常识提问当作用户在指向实物。
    if (anchored or pointed) and _TOUCH.search(key) and _TACTILE_QUESTION.search(key):
        return key
    appearance = bool(_APPEARANCE.search(key))
    correction = bool(_CORRECT.search(key))
    if not (anchored or pointed or appearance):
        return ""
    if _ELLIPSIS.search(key) or (correction and (anchored or pointed)):
        return key
    if _OBSERVE.search(key) and (anchored or pointed or appearance):
        return key
    if not _ASK.search(key):
        return ""
    # “这是什么颜色”不可把属性当作需要识别品牌的物品名。
    focus = focused_question(key)
    if focus and not (anchored or _ATTRIBUTE.match(focus[1])):
        return ""
    if not anchored and not pointed and re.search(r"一般|原理|买|(?<!这是)哪种|有几种|几种颜色|有什么作用|正常吗", key):
        return ""
    from .phone_scene_scope import conversational_subject
    if conversational_subject(text, key):
        return ""
    if anchored or pointed or appearance and not re.match(r"^(?:什么|哪种|为什么|怎么|如何)", key):
        return key
    return ""


def view_aspect(question):
    """只记用户正在问的属性类型；不保存物体名称、图像、识别结果和搜索请求。"""
    for pattern, aspect in (
        ("颜色|色的|什么色", "是什么颜色"),
        ("材质|材料|什么做的", "是什么材质"),
        ("形状|外形", "是什么形状"),
        ("图案|花纹", "有什么图案"),
        ("做什么用|干什么用|用途|用处|拿来做|怎么用|如何使用", "是做什么用的"),
        ("干什么|干嘛|干啥|做什么|动作", "在做什么"),
        ("翻译|译成", "写了什么请翻译成中文"),
        ("读|念|写着|写的|印着|刻着", "写了什么"),
        ("有几|多少|数一数|数一下", "有几个"),
    ):
        if re.search(pattern, question):
            return aspect
    return "是什么"


def resolve_view(key, aspect):
    """仅对缺谓语的指代问句补用户刚问过的属性，明确的新问题、方向与纠正优先。"""
    if not key:
        return ""
    question = key
    if _CORRECT.search(key):
        # 只处理同一次请求中的正向纠正，整句已在 question_key 做过限制检查。
        question = re.split(r"我(?:是)?(?:想)?(?:问|说|指)的?是|我想知道|^不是.{1,16}?是", key)[-1] or key
    if _ELLIPSIS.search(question) or _CORRECT.search(key):
        target = re.sub(r"呢[啊呀]?$", "", question)
        if not _ASK.search(target) and not _OBSERVE.search(target) and not _APPEARANCE.search(target):
            target = re.sub(r"^那(?=[左右前后中上下远近]|这个)", "", target)
            question = target + (aspect or "是什么")
    return question if _PLAIN.fullmatch(question) else key
