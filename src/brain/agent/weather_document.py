"""识别前置天气问句和后置制件要求。桌面原有单日 Word 路径单独核对交付位置。"""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
from uuid import uuid4
from zoneinfo import ZoneInfo

from src.tools.search_query import WeatherQuery, normalized_query, weather_query
from src.tools.province_forecast import PROVINCES
from .boundary import AgentRefused, open_directory
from .materials import read_bytes
from .phone_delivery import split_delivery


def document_query(request):
    """完整匹配一次天气查询加 Word 交付，保留其他复合目标给原有任务路由。"""
    text = re.sub(r"[\s，,。]", "", normalized_query(request))
    match = re.fullmatch(
        r"(?:请|帮我|请帮我)?(?:联网|上网)?(?:查询|查一下|搜索|查找|查)(.{2,30}?天气(?:预报)?)"
        r"(?:然后|并且|并|再)?(?:把结果|将结果|把查询结果)?(?:保存|写|生成|制作|创建|整理)"
        r"(?:成|为|到|在|一份|一个|入|进)*(桌面(?:上的?|的)?)?(?:一份|一个)?"
        r"(Word|DOCX|可编辑文档|味的)(?:的)?(?:文档|文当|文件|报告)?(?:里|中)?"
        r"(?:你自己创建一个(?:Word|DOCX|味的)(?:文档)?)?", text, re.I)
    if not match:
        return None
    query, desktop, form = match.groups()
    weather = weather_query(query)
    if weather is None or weather.offset is None:
        return None
    return query, weather, bool(desktop), form


_REPORT_WORDS = re.compile(
    r"保存|整理|汇总|制作|创建|新建|生成|导出|输出|另存|制成|记录|编辑|分别|同时|然后|并且|另外|以及|一份|一张|一个|"
    r"预报|天气|结果|查询|数据|内容|资料|文字|格式|形式|纯文本|文本|文档|文件|报告|清单|表格|工作簿|工作表|明细表|"
    r"word|docx|excel|xlsx|csv|txt|给我|电子表格|按照?|[把将它存放写做给为列转成一份个张在的里到中去面内进至入并再也和及与另出表下吧可新以用、,，。;；.\s]", re.I)


def phone_document_query(request):
    """手机只从完整地名与时间问题生成报告，不把额外动作、路径或资料当成预报要求。"""
    from src.tools.phone_weather import _parse, weather_request
    old = document_query(request)
    if old and weather_request(old[0]):
        return old
    parts = split_delivery(request)
    if not parts or _REPORT_WORDS.sub("", parts[1]):
        return None
    head = re.sub(r"^(?:请你?|帮我|给我|麻烦你?|先){0,4}(?:把|将)", "", parts[0])
    head = re.sub(r"^(上网|联网)?(?:找一下|找找|找|查找)", "查询", head)
    head = re.sub(r"是否(?=下雨|下雪|降雨|降温|升温)", "是否会", head)
    head = re.sub(r"(?<!未来)(?<!接下来)(?<![一二三四五六七两\d])([2-7二三四五六七两]天)(?=的?天气)", r"未来\1", head)
    parsed = _parse(head)
    if not parsed:
        return None
    where = "" if weather_request(parsed.query) == ("weather_city",) else parsed.place
    return parsed.query, WeatherQuery(where, None), False, ""


def report_followup(request, location):
    """补地名时只重建已核对的预报问题，保留最初请求的交付动作与格式。"""
    from src.tools.phone_weather import weather_followup
    document = phone_document_query(request)
    if not document or document[1].location:
        return None
    parts = split_delivery(request)
    query = weather_followup(document[0], location)
    if not parts or not query:
        return None
    restored = f"查询{query}，{parts[1]}"
    return restored if phone_document_query(restored) else None


def forecast_excerpt(data, location, target):
    """只引用同段明确地区、完整日期和温度的可读预报，排除多日混合或历史年份。"""
    date_pattern = r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日|(\d{4})-(\d{2})-(\d{2})"
    for item in data.get('results', []):
        page = item.get('page', {})
        if page.get('status') != 'read':
            continue
        excerpts = []
        for part in page.get('passages', []):
            quote = part.get('text', '')
            if (not 5 <= len(quote) <= 240 or quote not in page.get('text', '')
                    or location.removesuffix('市') not in quote or not re.search(r'\d\s*(?:℃|°C|摄氏度)', quote, re.I)):
                continue
            dates = re.findall(date_pattern, quote)
            if not dates or not all((int(year or iso_year or target.year), int(month or iso_month), int(day or iso_day))
                                    == (target.year, target.month, target.day)
                                    for year, month, day, iso_year, iso_month, iso_day in dates):
                continue
            # 无年份时须另有同年的页面日期依据，抓取时间不能证明预报年份。
            if not any(parts[0] or parts[3] for parts in dates) and str(target.year) not in str(page.get('date_metadata', {})):
                continue
            excerpts.append(quote)
            if data.get('provider') != 'www.weather.com.cn' or len(excerpts) >= 30:
                break
        if excerpts:
            return excerpts, page.get('url') or item['url']
    return None


def prepare_weather_document(tools, request):
    """在原任务权限内最多检索一次，断点复用同日结果，失败或含混时给出具体原因。"""
    query, weather, desktop, form = request
    record = tools.record
    if form == '味的' and record.get('confirmed_document_format') != 'Word':
        return '未听清文档格式。若要 Word，请在任务中心的“补充资料”中输入 Word，继续同一任务。'
    if not weather.location:
        return '请补充要查询的地区。'
    if not tools.allow_web or record.get('source', {}).get('memory_refs'):
        return '本任务含私有资料或缺少公网查询权限，请单独发布天气查询。'
    if record.get('notes') or record.get('action_scope'):
        return '请将带额外资料或电脑操作的要求与天气摘录分开发布。'
    zone = ZoneInfo('Asia/Shanghai')
    issued = datetime.fromtimestamp(record['created_at'], zone).date()
    if issued != datetime.now(zone).date():
        return '原请求的相对日期已跨日，请用新的日期重新发布天气任务。'
    target = issued + timedelta(days=weather.offset)
    # 旧版可能已查询“海南省今天天气”。只复用授权地区和相对日期完全相同的已读结果。
    page = result = None
    for entry in reversed(tools.trace):
        prior_query = entry.get('arguments', {}).get('query', '')
        if (entry['name'] == 'web_search' and entry['status'] == 'completed'
                and weather_query(prior_query) == weather):
            prior = json.loads(entry['output'])
            if prior.get('id') in tools.materials.sources:
                cached = json.loads(tools.materials.sources[prior['id']]['text'])
                result = forecast_excerpt(cached, weather.location, target)
                if result or weather.location not in PROVINCES or cached.get('provider') not in {'cn.bing.com', 'www.bing.com'}:
                    page = prior
                    break
                # 老版本缓存的搜索首页缺少预报，改用已登记的官方省页；旧证据继续保留。
                from .task_store import digest
                tools.reuse.pop(digest({'name': 'web_search', 'arguments': entry['arguments']}), None)
    if page is None:
        page = json.loads(tools.execute('web_search', {'query': query}))
        if 'error' in page:
            return '天气查询未取得来源：' + page['error']
        result = forecast_excerpt(json.loads(tools.materials.sources[page['id']]['text']), weather.location, target)
    if not result:
        return f'已查询一次，来源中没有可核验的{weather.location}{target.isoformat()}预报。可以改查具体城市，或另发任务整理指定预报来源。'
    excerpts, url = result
    title = weather.location + '天气预报'
    draft = json.loads(tools.execute('write_document', {'name': title + '.docx', 'title': title,
        'paragraphs_json': json.dumps([target.isoformat(), *excerpts, '来源：' + url], ensure_ascii=False)}))
    if 'error' in draft:
        return 'Word 生成失败：' + draft['error']
    answer = '已将核验到的预报原文和来源保存到任务结果目录。'
    evidence = tools.materials.add('文档引用的预报摘录', '\n'.join(excerpts),
                                   {'kind': 'forecast_excerpt', 'inputs': [page['id']], 'url': url})
    for offset in range(0, tools.materials.sources[evidence]['length'], 1200):
        tools._record_read(tools.materials.read(evidence, offset, 1200))
    tools.finished = {'status': 'completed', 'answer': answer, 'citations': [evidence]}
    if desktop:
        tools.finished['desktop_weather_document'] = title + '.docx'
    return None


def deliver_weather_word(directory, name, data, task_id, verify_only=False):
    """在指定桌面原子增建任务独有的 Word；重试时按原文件核对，绝不覆盖已有文件。"""
    if not directory or not re.fullmatch(r'jac-[0-9a-f]{32}', task_id) or not re.fullmatch(r'[\w .-]{1,40}天气预报\.docx', name):
        raise AgentRefused('缺少可用的桌面交付位置或文件名')
    destination = Path(directory) / (name[:-5] + '-' + task_id[4:12] + '.docx')
    if verify_only:
        if read_bytes(destination) != data:
            raise AgentRefused('既有桌面副本与本任务不符，请核对后另存')
        return destination
    parent = open_directory(directory)
    temporary = '.jac-word-' + uuid4().hex
    try:
        fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=parent)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temporary, destination.name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
            except FileExistsError:
                pass
            os.fsync(parent)
        finally:
            os.unlink(temporary, dir_fd=parent)
    finally:
        os.close(parent)
    if read_bytes(destination) != data:
        raise AgentRefused('桌面同名文件内容与本任务不同')
    return destination
