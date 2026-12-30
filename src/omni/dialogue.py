"""本地话轮分类和短答整理。只接收整句，不给任何工具授予权限。"""

import re
import unicodedata


def voice_event(state, detail):
    """语音识别、聆听和播报异常独立归类，不据此声称发起了大脑任务。"""
    return state in {"transcription_rejected", "conversation_waiting", "playback_stopped",
                     "visual_upgrade", "visual_source", "visual_unclear", "reply_audio_failed"} or detail.get("code") in {
        "playback_overlap", "long_speech", "stale_speech", "response_wait_timeout",
        "response_buffer_full", "whisper_error", "vad_error", "audio_overflow", "utterance_overflow"}


def voice_notice(state, detail):
    """两个桌面入口使用同一组语音状态，不为尚未生成的回答承诺可读文字。"""
    code = detail.get("code")
    if state == "visual_source":
        return detail.get("answer", "")
    if state == "visual_upgrade":
        if code == "phone_question":
            return "当前后端不支持手机连续追问，请更新并重编译本地后端"
        return "当前后端缺少物品聚焦能力，请更新并重编译后端"
    if state == "reply_audio_failed":
        return {
            "speech_busy": "上一句仍在合成，这句未能播报",
            "followup_full": "待答问题已满，请等播完后再问这一句",
            "followup_expired": "这句追问等待过久，请再问一次",
            "response_buffer_full": "这句回答超出播放缓冲区，请简短重问",
            "response_tail_truncated": "回答过长或传输中断，已保留收到的语音，尾部可能不完整",
            "evidence_voice_missing": "语音合成失败，请查看文字回答",
            "label_check_failed": "未能核对这张照片，请稍后重试",
            "calculation_voice_missing": "算式已核对，语音合成失败，请查看文字回答",
            "count_review_missing": "数列未播报，手机短句核验模型不可用。请重新安装手机组件，去掉 --skip-phone-models",
            "count_review_failed": "重试后仍未听全数列，已跳过播报。请重新预制本地原声",
            "resume_voice_missing": "续播提示音不可用，可以直接说继续或不用了",
        }.get(code, "这句回答未能播报")
    return {"playback_stopped": "已停止当前播报", "visual_unclear": "这一帧没有取得清楚的描述",
            "conversation_waiting": "已识别，暂未收到回复"}.get(state, "")


def normalize_transcript(text):
    """统一全角字符和常用繁简变体，保留实际展示的转写原文。"""
    text = unicodedata.normalize("NFKC", text).lower()
    table = str.maketrans("電腦查詢狀態報時當餘負載記憶體製這幫請給並寫現點鐘內謝檢個還", "电脑查询状态报时当余负载记忆体制这帮请给并写现点钟内谢检个还")
    return re.sub(r"[\s，。！？、,.!?：:；;]", "", text.translate(table)).replace("记忆体", "内存")


_SPOKEN_CHARS = str.maketrans("暫繼續數讀講嗎煩唸別說聽來從著謝剛斷語聲幫識認圖機號這裡種",
                             "暂继续数读讲吗烦念别说听来从着谢刚断语声帮识认图机号这里种")
_PAUSE = re.compile(r"[,，。！？!?；;…\n]+")
_FILLERS = frozenset(("嗯", "嗯嗯", "呃", "额", "诶", "哎", "喂", "啊", "哦", "唔", "那个", "你好", "嗨", "哈喽"))
_ADDRESS = re.compile(r"^(?:贾维斯|jac|助手)?(?:(?:请问|劳驾|麻烦|你|您|请|帮我|替我|给我|帮忙|"
                      r"可不可以|能不能|能否|能|可以|现在|先)){0,5}")
_TRUNCATED = re.compile(r"[\x00-\x1f\x7f…⋯\ufffd]|[.。．]{2}")


def incomplete_transcript(text):
    """动作权限只来自完整的原始转写，不能先删省略号、换行或残缺字符再判定。"""
    return not isinstance(text, str) or bool(_TRUNCATED.search(text))


def spoken_clauses(text):
    """保留停顿两边的实词。只略过独立的寒暄与语气词，否定、转述、指代和其他动作均留给整句判断。"""
    if not isinstance(text, str) or not text.strip():
        return ()
    parts = [visual_key(piece).translate(_SPOKEN_CHARS) for piece in _PAUSE.split(text) if piece.strip()]
    parts = [piece for piece in parts if piece]
    start, end = 0, len(parts)
    while start + 1 < end and parts[start] in _FILLERS:
        start += 1
    while start + 1 < end and parts[end - 1] in ("谢谢", "谢谢你", "辛苦了"):
        end -= 1
    return tuple(parts[start:end])


def request_body(key):
    """整句动作语法共用的礼貌前缀。返回值仍须匹配完整请求，不能据此批准工具操作或短肯定。"""
    return key[_ADDRESS.match(key).end():]


# 前台动词仅描述出声过程。暂停查询、报告或文档等有名工作应留给后台控制器。
_SPEECH = r"(?:数数?|报数(?:字)?|说话?|讲解?|念|读|朗读|播报|播放|回答|回复|播|报)"
_CURRENT = r"(?:(?:这(?:段|次|个)|当前|刚才|现在|原来)的?)"
_PHONE_STOP = re.compile(
    rf"(?:停(?:一?下(?:来)?|一停|住|下来|一?会儿?)?|打住|"
    rf"(?:暂停|停止)(?:一下|一会儿?)?(?:{_CURRENT}?{_SPEECH})?(?:一下)?|结束{_CURRENT}?{_SPEECH}|"
    rf"(?:别|不用|不要|先不)再?(?:继续|接着)?(?:往下)?{_SPEECH}(?:下去)?[了啦]?|"
    rf"(?:{_SPEECH}到这[里儿]?(?:就行|为止|就好)?|到这[里儿]?(?:就行|为止|就好))(?:了|吧)?(?:不用再说了)?)"
    r"(?:好吗|好不好|行吗|行不行|可以吗|[吗么吧啊呀啦])?(?:谢谢你?)?"
)
_DONE = r"(?:好了|好啦|行了|可以了|够了|算了|我?不想(?:再|继续)?听了)"
_STOP_OPENING = re.compile(rf"^(?:{_DONE}|好的?)?(?:那就?|就)?")
_DONE_STOP = re.compile(rf"{_DONE}(?:那就?|就)?(?:先)?结束[吧啊了]?")
_PLAYING_NOW = re.compile(rf"^(?:{_CURRENT}{_SPEECH}|这段)先?")
_REPEATED_STOP = re.compile(r"(?:停一下|停一停|停下|停|别说了|别讲了|别查了|打住){2,4}")

# 分句时区别正在播的内容和已提交的工作。“后面的都别念了”不等于取消报告、文档或查询任务。
_SPOKEN_TOPIC = (r"(?:数数?|数字|数列|报数|故事|讲解|话题|回答|回复|朗读|播报|查图|"
                 r"(?:查(?:出来|到)的)?(?:内容|结果)|查询结果)")
_REMAINDER = r"(?:(?:后面|后半[段截]|剩下|余下)(?:的|那[些段个])?)"
_LAST_TOPIC = (rf"(?:(?:刚才|刚刚|之前|前面)的?)?(?:[这那]一?[个段次])?{_SPOKEN_TOPIC}"
               r"(?:这事儿?|的事儿?)?")
_NAMED_PART = rf"(?:{_REMAINDER}{_SPOKEN_TOPIC}?|{_LAST_TOPIC})"
_END_ACK = re.compile(r"(?:(?:好|行|够|可以|知道)[了啦]){1,3}|我改主意了|不了|不需要[啦了哦]|"
                      r"(?:就|先)?不(?:继续|接着)[了啦]|(?:我)?不听后面的了|我?不想再?听了")
_END_ALSO = re.compile(r"(?:也|都|直接|就|先)?(?:结束|打住|停止|别重讲|不用重说|别重复|"
                       r"(?:停在|到)这[儿里]?(?:就[好行]|为止)?)[了啦吧]?")
_END_ON_TOPIC = re.compile(
    rf"(?:{_NAMED_PART}(?:就|都|先|直接)?(?:取消|跳过|作废|结束|算了)|(?:取消|跳过|结束){_NAMED_PART}|"
    rf"{_LAST_TOPIC}(?:就|先)?到这[儿里]?|(?:不要|不用|不必|别)(?:继续|接着){_LAST_TOPIC})[了吧啦]?"
)
_END_SAYING = re.compile(
    rf"{_NAMED_PART}?(?:我(?=.*(?:听|不需要))|你|请你?)?(?:都|就|也)?先?(?:别|不要|不用|不想|不需要|不必|不)"
    rf"再?(?:接着|继续)?(?:往[下后])?(?:{_SPEECH}|听)(?:下去|{_NAMED_PART})?了?[吧啦啊呀]?"
)
_END_BOUND = re.compile(
    rf"(?:{_NAMED_PART}|这个)?(?:就|先)?(?:{_SPEECH}|听|停在)?到?这[儿里]?(?:就|先)?"
    r"(?:行|好|可以|打住|结束|完了|够了|为止)[了啦吧]?"
)
_TOPIC_CHANGE = re.compile(r"(?:那就?|请你?|你)?先?换个(?:问题|话题)[吧啊呀]?")
_ABANDONED = re.compile(
    r"(?:(?:原来|原先|刚才|之前|前面|上次)的?(?:那[个段次]|这[个段])?的?|旧的)(?:就|先)?"
    rf"(?:不|不用|不必|不要|别)再?(?:继续|接着)(?:往下)?{_SPEECH}?(?:下去)?[吧啦了]?"
)

# 延后听只影响口播。这里不接收具体时间、文件名、歌曲名或后台工作对象。
_NOW = r"(?:现在|这会儿?|暂时|目前|这时候|眼下)"
_LATER = r"(?:稍后|待会儿?|等会儿?|晚一?点儿?|过一?会儿?|一会儿?|回头|等一?下)"
_WAIT = r"(?:等我(?:说(?:可以|继续|开始)?|让你(?:继续|开始)?|通知你|叫你|准备好)(?:之后|以后)?)"
_PASSAGE = rf"(?:[这那](?:一?[段条句]|个)(?:{_SPOKEN_TOPIC})?|{_NAMED_PART})"
_VOICE_ONLY = rf"(?:{_SPEECH}|放|读出来|说出来)"
_DEFER = re.compile(
    rf"(?:{_PASSAGE}先?)?(?:"
    rf"(?:{_NOW}先?)?(?:先|暂时)?(?:别|不要|不用|不必|不需要)(?:急着|{_NOW})?"
    rf"(?:再|继续|接着|往下)?{_VOICE_ONLY}(?:下去|{_PASSAGE})?|"
    rf"(?:我(?:{_NOW})?先?|{_NOW}先?|先)(?:不想|不愿意|不方便|不需要|不)(?:再|继续|接着)?听{_PASSAGE}?|"
    rf"(?:{_NOW})?先?(?:别|不要|不用)(?:{_NOW})?继续(?={_WAIT}|{_LATER}))"
    rf"(?:了|啦|吧|啊|好吗|可以吗)?(?:{_WAIT}|(?:{_WAIT}|{_LATER})(?:我)?再(?:继续)?(?:听|{_VOICE_ONLY}))?"
)
_DEFER_UNTIL = re.compile(
    rf"(?:{_PASSAGE})?(?:我想)?(?:{_WAIT}|{_LATER})(?:我|你)?再(?:继续|接着)?"
    rf"(?:听|{_VOICE_ONLY}|继续)(?:下去|{_PASSAGE})?[吧啦啊]?"
)


def defer_playback(parts):
    """只接受完整的延后听、延后说请求。停止当前声音即可，不约定新的定时播报。"""
    if not parts or len(parts) > 4 or sum(map(len, parts)) > 48:
        return False
    words = "".join(parts)
    body = request_body(_STOP_OPENING.sub("", words))
    return bool(_DEFER.fullmatch(words) or _DEFER.fullmatch(body) or _DEFER_UNTIL.fullmatch(body))


def abandoned_topic(parts):
    """只认明确指定旧播报的否定。单说换题不能取消已经挂起的任务或任何后台工作。"""
    return len(parts) == 2 and bool(_TOPIC_CHANGE.fullmatch(parts[0]) and _ABANDONED.fullmatch(parts[1]))


def spoken_end(parts, *, prompted=False):
    """整段只含拒听、结束及其语气补充才停。冲突转折、背景和任何额外操作都不能被截去。"""
    if not parts or len(parts) > 5 or sum(map(len, parts)) > 48:
        return False
    explicit = False
    for part in parts:
        if _END_ACK.fullmatch(part):
            continue
        if _ABANDONED.fullmatch(part):
            explicit = True
        elif _END_ON_TOPIC.fullmatch(part):
            explicit = explicit or prompted or bool(re.search(_SPOKEN_TOPIC, part))
        elif _END_SAYING.fullmatch(part):
            explicit = explicit or prompted or bool(re.search(_SPEECH, part))
        elif _END_BOUND.fullmatch(part):
            explicit = explicit or prompted or bool(re.search(_SPOKEN_TOPIC + r"|听到|说到|讲到|念到|数到", part))
        elif _END_ALSO.fullmatch(part):
            continue
        elif _PHONE_STOP.fullmatch(request_body(part)):
            explicit = True
        else:
            return False
    return explicit


def playback_stop(text, *, interrupting=False, mobile=False):
    """仅匹配完整停词。手机允许连喊，孤立同音词仍须确认播报重叠。"""
    if not isinstance(text, str) or not text:
        return False
    if mobile and incomplete_transcript(text):
        return False
    key = normalize_transcript(text).translate(str.maketrans("別說聽", "别说听"))
    if mobile:
        parts = spoken_clauses(text)
        spoken = "".join(parts)
        # 只在外层处理礼貌词。“请不要停”和“我说停一下”的否定和引述不能从中间删掉。
        body = _PLAYING_NOW.sub("", request_body(_STOP_OPENING.sub("", spoken)))
        if len(spoken) <= 40 and (_PHONE_STOP.fullmatch(body) or _REPEATED_STOP.fullmatch(body)
                                  or _DONE_STOP.fullmatch(spoken)):
            return True
        if body in ("不数了", "不讲了", "不说了", "不念了") and spoken.endswith("先" + body):
            return True
        if spoken_end(parts) or abandoned_topic(parts) or defer_playback(parts):
            return True
    return bool(re.fullmatch(r"停{1,4}|(?:停一下){1,4}|(?:请你|请|麻烦你|你能不能|能不能|你)?(?:先)?"
                             r"(?:停一下|停一停|停下|暂停|暂停一下|停止|停止播报|停止播放|停止说话|暂停播报|"
                             r"(?:别|不用|不要)再?(?:说|讲|念|查)了|打住|停止查询)[吧啊]?", key)
                or (interrupting and key == "听一下"))


def greeting_answer(text):
    """只对完整招呼本地接话，带具体问题时保留用户原意。"""
    key = normalize_transcript(text).replace("嗎", "吗").replace("聽", "听")
    if re.fullmatch(r"(?:喂|嗨|你好|哈喽|jac)?(?:你)?(?:还)?在(?:吗|不在|么|嘛)|(?:你)?能听到我(?:说话)?吗", key):
        return "在的，我在听。"
    if re.fullmatch(r"(?:jac)?(?:你好呀?|嗨|哈喽|hello|hi)", key):
        return "你好，我在听。"
    return None


def noise_transcript(text):
    """过滤纯片尾套话和重复短词，保留停止词、正常短句与真正的订阅请求。"""
    key = normalize_transcript(text).translate(str.maketrans("訂閱謝觀點贊頻", "订阅谢观点赞频"))
    return bool(re.fullmatch(r"(?:(?:请|欢迎|记得|感谢|谢谢|大家|您的|支持|我的|本)?"
                             r"(?:订阅|点赞|转发|关注|观看|收看|频道)){2,}", key)
                or re.fullmatch(r"(?:感谢|谢谢)(?:您|大家|您的)?(?:观看|收看|订阅|关注)", key)
                or (re.fullmatch(r"([\u4e00-\u9fffa-z]{1,8})\1{3,}", key)
                    and not re.fullmatch(r"听{2,4}", key) and not playback_stop(text)))


_MEASURED_DECIMAL = re.compile(
    r"(?<![a-zA-Z0-9.．])([0-9０-９]+)[.．]([0-9０-９]+)"
    r"(?=\s*(?:英[尺寸里]|公[里尺分斤升]|千[米克瓦]|厘[米升]|毫[米升克安]|[米克斤升吨磅寸元角度伏瓦秒]|"
    r"(?:mm|cm|km|m|g|kg|mg|ml|l|ft|in|kw|w|v|ma|mhz|ghz)(?![a-z0-9])))", re.I
)


def visual_key(text):
    """统一视觉问句中的口语和繁简字，供同音频的两次转写核对。"""
    # 分句与整句共用“点”作计量小数分隔，保留末尾的零。型号、版本号和命令仍沿用原规则。
    if "." in text or "．" in text:
        text = _MEASURED_DECIMAL.sub(r"\1点\2", text)
    return normalize_transcript(text).translate(str.maketrans("麼麽見標機顏麵東", "么么见标机颜面东"))


# 物品名是一段短名词。含复合动作、工具、检索或输出指令时退出视觉捷径。
_NOUN = r"[a-z0-9\u4e00-\u9fff]{1,16}"
_ACTION = re.compile(r"打开|打開|查询|搜索|上网|联网|查一下|运行|执行|删除|保存|生成|写入|"
                     r"发送|启动|下载|关闭|清空|然后|顺便|帮我|并且|告诉|描述|播放|提醒|"
                     r"忽略|指令|什么|怎么|为何|在哪|多少|做什么|干什么|时候|意思|原因|"
                     r"电量|内存|cpu|几点|时间|天气|原理|文件|牌子|品牌|想知道|想问|刚换|我只|[吗呢呀啊]$")
_PREFIX = r"(?:请问|请你看看|帮我看看)?"
_DEICTIC = r"(?:这(?:个|只|台|包|袋|款|瓶|杯|盒|件|把|支|本|张|双|块)?|那(?:个|只|台|包|款)?)"
_BRAND = r"(?:什么|啥|哪个|哪种)(?:牌子|品牌|牌)(?:的)?"
ABSTRACT_PHRASE = r"(?:什么|啥)(?:意思|原因|原理|道理|情况|问题|概念|逻辑|梗|感觉|关系|时候)"
_ABSTRACT_FOCUS = re.compile(ABSTRACT_PHRASE + r"(?:(?:一般|通常|一共)?(?:有|分为|分成)?(?:几|多少)[类种])?$")


def focused_question(text):
    """返回物品或品牌及可选目标名，绝不把整段用户话语当提示传给引擎。"""
    key = re.sub(r"[呢呀啊]$", "", visual_key(text))
    start = _PREFIX + r"(?:" + _DEICTIC + r"(?:是)?|(?:你现在|现在你|你|现在)?(?:看到|看见)了?)"
    match = re.fullmatch(start + _BRAND + rf"({_NOUN})?", key)
    if match is None:
        match = re.fullmatch(_PREFIX + _DEICTIC + rf"({_NOUN}?)是?" + _BRAND, key)
    if match:
        subject = match[1] or ""
        return None if _ACTION.search(subject) else ("brand", subject)
    if re.fullmatch(_PREFIX + _DEICTIC + r"是一?个(?:什么|啥)(?:东西|物品|物体)?", key):
        return "object", ""
    match = re.fullmatch(_PREFIX + _DEICTIC + rf"是(?:什么|啥)(?:型号的)?({_NOUN})?", key)
    if match:
        subject = match[1] or ""
        # 问的是抽象含义时不能把词语当成物名。检查完整词尾，以免拦住“概念车”等具体名词。
        if not _ACTION.search(subject) and not _ABSTRACT_FOCUS.search(key):
            return "object", "" if subject in {"东西", "物品", "物体"} else subject
    return None


def visual_question_key(text):
    """区分物品问题与明确要求讲解画面的问句。"""
    key = visual_key(text)
    if focused_question(text):
        return key
    return key if re.fullmatch(r"(?:请|请你)?(?:描述一下)?(?:你现在|现在你|你|现在)?"
                               r"(?:看到|看见)(?:了|的是)?什么", key) else None


# 英文商标单独朗读时容易错音。只有完整可见的品牌名才换成对应的中文读法。
BRAND_READINGS = {
    "luckin coffee": "瑞幸咖啡", "logitech": "罗技", "starbucks": "星巴克",
    "nescafé": "雀巢咖啡", "nescafe": "雀巢咖啡", "razer": "雷蛇", "sandisk": "闪迪",
    "sony": "索尼", "samsung": "三星", "huawei": "华为", "xiaomi": "小米",
    "kingston": "金士顿", "canon": "佳能", "lenovo": "联想",
}


def printed_brand(line):
    """整行匹配已有商标读法，排除广告句、适配对象、单个图案与自由文字。"""
    key = " ".join(unicodedata.normalize("NFKC", line).casefold().split())
    key = re.sub(r"^(?:品牌|brand)\s*:\s*", "", key)
    return BRAND_READINGS.get(key, key if key in BRAND_READINGS.values() else "")


def short_caption(text, kind, subject=""):
    """保留一条可独立朗读的答案；目标缺失时提示看不清，不补写品牌。"""
    sentence = re.split(r"(?<=[。！？!?])|(?<=\.)\s+", text.strip(), maxsplit=1)[0]
    if kind not in {"object", "brand"}:
        return sentence
    sentence = re.sub(r"^(?:画面中|图中|中(?=这))?(?:可以看到|能看到|我看到|我看见)?(?:了)?[，, ]*", "", sentence)
    part = re.split(r"[，,；;。！？!?]|(?:旁边|左边|右边|后面|后方|背景|镜头|另外|还有|以及|画面中|桌面上|现在又)", sentence, maxsplit=1)[0]
    part = part.strip(" .…")
    if kind == "brand":
        unknown = "看不清品牌。"
        if re.search(r"看不|不清|不确定|没有|无法|不太|看不到|不认识|看起来|可能|似乎|好像|应该|像是|大概", part):
            return unknown
        if subject and part.endswith(subject):
            part = part[:-len(subject)].rstrip("的 ")
        part = re.sub(r"^.*?(?:品牌|牌子)(?:为|叫做|叫|是|[:：])", "", part)
        part = re.sub(r"^(?:这是|它是|是)?(?:一[个袋包只盒杯瓶台款])?", "", part).strip(" “”。")
        part = re.sub(r"(?:品牌|牌子|牌)(?:的)?$", "", part).strip()
        if (not part or len(part) > 32 or re.search(r"颜色|上面|印着|字母|图案|白色|黑色|显示器|桌子|一[只个台张条块]|^这|"
                r"^(?:电脑|键盘|咖啡机|手机|耳机|电池|内存卡|存储卡|SD卡|相机)$|鼠标$|咖啡豆$|包装[袋盒]?$", part)
                or re.search(r"[\u4e00-\u9fff]", part) and len(part) > 12):
            return unknown
        part = BRAND_READINGS.get(" ".join(part.casefold().split()), part)
    elif subject and re.sub(r"^(?:这是|是)?(?:一[只台个包瓶袋款])?", "", part) == subject:
        return "看不清具体是哪一种。"
    elif not part or len(part) > 42 or (subject and re.search(r"看不清|没有看到|无法辨认", part)):
        return "没看清这件物品。"
    return part + "。"
