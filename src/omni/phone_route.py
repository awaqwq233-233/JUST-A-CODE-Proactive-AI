"""本机核对普通换乘问句是否与当前线路图有关。既不定位，也不发起联网导航。"""

import base64
import json
import re
import subprocess

from .phone_labels import asset_dir


_STOP = r"[\u4e00-\u9fff]{2,8}?"
_CHANGE = r"(?:换乘|换车|转车|转乘|换|转)"
_WHERE = rf"(?:要|应该|需要|得|该)?(?:从|在|到)?哪(?:一|个)?站{_CHANGE}"
_WHICH = rf"(?:然后|再|要|改|接着)?{_CHANGE}(?:到|上)?哪(?:一)?(?:条|号)线"
_PAIR = re.compile(
    rf"(?:请问)?从({_STOP})(?:坐到|乘到|去|到)({_STOP})(?:途中|中途|路上)?(?:{_WHERE}{_WHICH}|{_WHICH}{_WHERE})[呀啊呢]?"
)
_EXCLUDE = re.compile(
    r"我|你|咱|他|她|谁|这|那|哪|家里|公司|学校里|单位的|位置|附近|当前|现在|今天|明天|昨天|上次|刚才|"
    r"这里|换乘|换车|转车|地铁站|线路|本站|起点|终点|出发|乘车|坐车|导航|打车|最快|时间|票价|实时|"
    r"不|别|请|假设|如果|执行|取消|暂停|继续|拍照|打开|上传|发送|搜索|联网|提醒|记录|查|说|问|读|忽略|指令|命令"
)
_LABEL = r"[\u4e00-\u9fffA-Za-z0-9]{1,7}线"
_RESULT = re.compile(
    rf"(?:在|到)?({_STOP})站(?:{_CHANGE})?[，,。]?(?:从{_LABEL})?(?:{_CHANGE}(?:到|上)?)?({_LABEL})[。.]?"
)


def transfer_stops(question: str) -> tuple[str, str] | None:
    """仅处理同一句同时指名两站、询问换车站及线路的短问，不推断当前位置或私人地点。"""
    if not isinstance(question, str) or not 10 <= len(question) <= 42 or not (match := _PAIR.fullmatch(question)):
        return None
    start, end = (name.removesuffix("站") if len(name) > 2 else name for name in match.groups())
    if (start == end or any(_EXCLUDE.search(name) or name.endswith("线") or re.search("到|坐|去", name)
                             for name in (start, end))):
        return None
    return start, end


def matching_diagram(jpeg: bytes, stops: tuple[str, str], choice: tuple[str, str] | None = None) -> bool:
    """原图和灰度图需同时匹配起终点。另有争议的换乘答复还需验证交点、站名和终点线路。"""
    if (type(jpeg) is not bytes or not 32 <= len(jpeg) <= 256 * 1024
            or not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9")):
        return False
    packet = {"stops": stops, "image": base64.b64encode(jpeg).decode("ascii")}
    mode = "--route-proof"
    if choice is not None:
        if (not isinstance(choice, tuple) or len(choice) != 2 or not all(isinstance(v, str) for v in choice)
                or not re.fullmatch(_STOP, choice[0]) or not re.fullmatch(_LABEL, choice[1])
                or choice[0] in stops or any(_EXCLUDE.search(v) for v in choice)):
            return False
        packet["choice"] = choice
        mode = "--route-check"
    payload = json.dumps(packet).encode("ascii")
    try:
        result = subprocess.run([asset_dir() / "read-labels", mode], input=payload,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=1.15, check=True)
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    return result.stdout == b"true"


def transfer_answer(question, stops, caption, second, *, jpeg=None):
    """在工作线程只复核一句完整的换车结论。站名冲突时必须由同一原图的线路几何独立证实。"""
    from .phone_review import reviewed_line
    if not isinstance(second, str) or len(second) > 42:
        return ""
    answer = second.strip()
    match = _RESULT.fullmatch(answer)
    if (not match or match[1] in stops or _EXCLUDE.search(match[1]) or _EXCLUDE.search(match[2])
            or re.search(r"无法|不能|可能|大概|应该|猜|没有|还需|疑似|并非|未确认|不知道|或|未知|某|几|第一个", answer)):
        return ""
    candidate = reviewed_line(question, answer, caption)
    if not candidate or transfer_stops(question) != stops:
        return ""
    if "站" in caption and match[1] + "站" not in caption and not re.search(r"不清|不知道|无法|没能|不确定", caption):
        if jpeg is None or not matching_diagram(jpeg, stops, match.groups()):
            return ""
    return candidate
