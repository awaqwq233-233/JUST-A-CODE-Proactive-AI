"""本地话轮分类和短答整理。只接收整句，不给任何工具授予权限。"""

import re
import unicodedata


def voice_event(state, detail):
    """语音识别、聆听和播报异常独立归类，不据此声称发起了大脑任务。"""
    return state in {"transcription_rejected", "conversation_waiting", "playback_stopped",
                     "visual_upgrade", "visual_unclear", "reply_audio_failed"} or detail.get("code") in {
        "playback_overlap", "long_speech", "stale_speech", "response_wait_timeout",
        "response_buffer_full", "whisper_error", "vad_error", "audio_overflow", "utterance_overflow"}


def voice_notice(state, detail):
    """两个桌面入口使用同一组语音状态，不为尚未生成的回答承诺可读文字。"""
    code = detail.get("code")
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


def playback_stop(text, *, interrupting=False, mobile=False):
    """仅匹配完整停词。手机允许连喊，孤立同音词仍须确认播报重叠。"""
    if not text:
        return False
    key = normalize_transcript(text).translate(str.maketrans("別說聽", "别说听"))
    # 手机分句可能把连续两次不同的停词合成一句，不从否定、转述或其他问题中截取。
    if mobile and re.fullmatch(r"(?:停一下|停一停|停下|停|别说了|别讲了|别查了|打住){2,4}", key):
        return True
    if mobile and re.fullmatch(r"(?:请你|请|你)?(?:别|不用|不要|停止|暂停)(?:再|继续)?数数?了?[吧啊]?", key):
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


def visual_key(text):
    """统一视觉问句中的口语和繁简字，供同音频的两次转写核对。"""
    return normalize_transcript(text).translate(str.maketrans("麼麽見標機顏麵東", "么么见标机颜面东"))


# 物品名是一段短名词。含复合动作、工具、检索或输出指令时退出视觉捷径。
_NOUN = r"[a-z0-9\u4e00-\u9fff]{1,16}"
_ACTION = re.compile(r"打开|打開|查询|搜索|上网|联网|查一下|运行|执行|删除|保存|生成|写入|"
                     r"发送|启动|下载|关闭|清空|然后|顺便|帮我|并且|告诉|描述|播放|提醒|"
                     r"忽略|指令|什么|怎么|为何|在哪|多少|做什么|干什么|时候|意思|原因|"
                     r"电量|内存|cpu|几点|时间|天气|原理|文件|牌子|品牌|[吗呢呀啊]$")
_PREFIX = r"(?:请问|请你看看|帮我看看)?"
_DEICTIC = r"(?:这(?:个|只|台|包|袋|款|瓶|杯|盒|件|把|支|本|张|双|块)?|那(?:个|只|台|包|款)?)"
_BRAND = r"(?:什么|啥|哪个|哪种)(?:牌子|品牌|牌)(?:的)?"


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
        if not _ACTION.search(subject):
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
