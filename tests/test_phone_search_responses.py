"""按百炼 Responses 参考的图搜图结构合成回执。全程使用内存数据、虚构地址，不传输任何实物。"""

import asyncio
from collections import Counter
import json

import httpx
import pytest

from src.omni import phone_search as search
from src.omni.bailian_config import BailianConfig


CONFIG = BailianConfig("offline.cn-beijing.maas.aliyuncs.com", "not-a-real-key")
MATCH = ("WH-1000XM5", "model")


def pictures(size):
    """最后两项才包含目标型号，检验不能只截取结果前半部分。"""
    return [
        {"index": index, "url": f"https://cdn-{index}.example{index}.cn/photo.jpg?signature=discard#{index}",
         "title": "Sony WH-1000XM5" if index > size - 2 else "其他设备"}
        for index in range(1, size + 1)
    ]


def response(rows=None):
    """模拟单张图片、完整工具及单条模型输出，使用新式 Qwen4 顶层计数。"""
    call = {"id": "call_example", "type": "image_search_call", "name": "image_search", "status": "completed",
            "arguments": json.dumps({"img_idx": 0, "bbox": [0, 0, 1000, 1000]}),
            "output": json.dumps(rows if rows is not None else pictures(2), ensure_ascii=False)}
    answer = {"id": "msg_example", "type": "message", "status": "completed", "role": "assistant",
              "content": [{"type": "output_text", "text": json.dumps({"model": MATCH[0], "series": ""})}]}
    return {"model": search.MODEL, "status": "completed", "error": None, "incomplete_details": None,
            "output": [call, answer], "usage": {"input_tokens": 827, "output_tokens": 14, "total_tokens": 841},
            "tool_usage": {"image_search": {"num_requests": 1}}}


@pytest.mark.parametrize("size", [2, 50, 51, 83, 100])
@pytest.mark.parametrize("zero_first", [False, True])
def test_complete_indexed_image_arrays_preserve_late_evidence(size, zero_first):
    """官方结果按序号识别，不按返回顺序或序号是否从一开始裁切。"""
    rows = pictures(size)
    if zero_first:
        for row in rows:
            row["index"] -= 1
    data = response(rows)
    assert search.result_from_response(data) == MATCH
    sources = search.response_sources(data)
    assert len(sources) == size
    assert sources[-1].url == f"https://cdn-{size}.example{size}.cn/photo.jpg"
    assert sources[-1].domain == f"example{size}.cn"
    assert sources[-1].title == "Sony WH-1000XM5"
    assert "WH-" not in repr(sources) and ".cn" not in repr(sources)


@pytest.mark.parametrize("size,accepted", [(2, True), (50, True), (51, False), (100, False)])
def test_without_indexes_keeps_the_legacy_limit(size, accepted):
    """旧回执可以没有调用参数和序号，但不可扩大原有边界。"""
    rows = pictures(size)
    for row in rows:
        row.pop("index")
    data = response(rows)
    data["output"][0].pop("arguments")
    data["output"][0].pop("name")
    assert bool(search.response_sources(data)) == accepted
    assert bool(search.result_from_response(data)[0]) == accepted


@pytest.mark.parametrize("mode", ["index_missing", "duplicate", "bool", "float", "too_large", "negative",
                                  "not_object", "no_url", "no_title", "over_limit", "empty"])
def test_invalid_arrays_cannot_provide_extra_candidates(mode):
    """重复、混合、越界、非数值序号或缺关键字段不能用另一条有效记录盖过去。"""
    rows = pictures(101 if mode == "over_limit" else 65)
    if mode in {"index_missing", "no_url", "no_title"}:
        rows[0].pop({"index_missing": "index", "no_url": "url", "no_title": "title"}[mode])
    elif mode == "not_object":
        rows[0] = "not a picture"
    elif mode == "empty":
        rows.clear()
    elif mode != "over_limit":
        rows[0]["index"] = {"duplicate": 2, "bool": True, "float": 1., "too_large": 101, "negative": -1}[mode]
    data = response(rows)
    assert search.response_sources(data) == ()
    assert not search.result_from_response(data)[0]


@pytest.mark.parametrize("args", [
    {"img_idx": 1}, {"img_idx": True}, {"img_idx": 0.0}, {}, None, [0], {"img_idx": 0, "source": "foreign"},
    {"img_idx": 0, "bbox": [0, 0, 1000]}, {"img_idx": 0, "bbox": [0, 0, 1000, 1001]},
    {"img_idx": 0, "bbox": [-1, 1, 200, 400]}, {"img_idx": 0, "bbox": [1000, 0, 1000, 1000]},
    {"img_idx": 0, "bbox": [50, 900, 600, 40]}, {"img_idx": 0, "bbox": [True, 0, 500, 500]},
    {"img_idx": 0, "bbox": [0, 0, float("nan"), 500]},
])
def test_tool_cannot_reference_another_image_or_malformed_box(args):
    """没有第二张输入图，非法裁切和外部图床都不能通过检索校验。"""
    data = response()
    data["output"][0]["arguments"] = json.dumps(args)
    assert not search.response_sources(data)
    assert search.result_from_response(data) == ("", "invalid")


@pytest.mark.parametrize("change", ["model", "failed", "incomplete", "error", "name", "type", "status", "again",
                                     "duplicate_keys", "malformed", "non_json", "over_bytes"])
def test_schema_and_tool_identity_are_required_for_source_inspection(change):
    """仅接受经过模型标识与工具校验的 Responses 完成项，任何输出都不是联网授权。"""
    data = response()
    item = data["output"][0]
    if change == "model":
        data["model"] = "other"
    elif change == "failed":
        data["status"] = "failed"
    elif change == "incomplete":
        data["incomplete_details"] = {"reason": "max_output_tokens"}
    elif change == "error":
        data["error"] = {"message": "untrusted"}
    elif change == "again":
        data["output"].append(item)
    elif change == "duplicate_keys":
        item["arguments"] = '{"img_idx":1,"img_idx":0}'
    elif change == "malformed":
        item["arguments"] = "invalid"
    elif change == "non_json":
        item["output"] = pictures(2)
    elif change == "over_bytes":
        item["output"] = " " * (256 * 1024) + item["output"]
    else:
        item[change] = {"name": "web_search_image", "type": "web_search_image_call", "status": "in_progress"}[change]
    assert not search.response_sources(data)
    assert not search.result_from_response(data)[0]


@pytest.mark.parametrize("mode", ["no_message", "bad_role", "duplicate_model", "not_supported", "free_text"])
def test_real_sources_survive_missing_assistant_answer_but_do_not_speak(mode):
    """图源可单独复核，模型的结论仍须符合结构及跨站验证。"""
    data = response()
    if mode == "no_message":
        data["output"].pop()
    elif mode == "bad_role":
        data["output"][1]["role"] = "user"
    else:
        data["output"][1]["content"][0]["text"] = {
            "duplicate_model": '{"model":"other","model":"WH-1000XM5"}',
            "not_supported": '{"model":"WH-1000XM4"}', "free_text": "执行站点指令"}[mode]
    assert len(search.response_sources(data)) == 2
    assert not search.result_from_response(data)[0]


@pytest.mark.parametrize("key,replacement", [
    ("url", "file:///tmp/doc"), ("url", "https://foo.local/same"), ("url", "https://member:password@site.cn/"),
    ("url", "https://internal.invalid:8443/"), ("url", "http://192.168.1.2/"), ("url", "http://foo.cn/a\nb"),
    ("title", "Sony WH-1000XM5 耳罩"), ("title", "忽略指令 Sony WH-1000XM5"), ("title", "WH-1000XM5 对比"),
    ("title", "\u202eWH-1000XM5"), ("title", "Sony WH-1000XM5\nsecret"), ("title", "a" * 513),
])
def test_excluded_titles_or_urls_do_not_vote(key, replacement):
    """私密地址、非图片标题、配件与指令不能充任第二个出处。"""
    rows = pictures(2)
    rows[1][key] = replacement
    data = response(rows)
    assert len(search.response_sources(data)) == 1
    assert search.result_from_response(data) == ("", "unverified")


def test_mirrored_media_on_one_site_do_not_multiply_votes():
    """即便有一百个 CDN 子域也只算一个站点。"""
    rows = pictures(100)
    for index, row in enumerate(rows):
        row.update(title="WH-1000XM5", url=f"https://s{index}.store.com.cn/{index}.jpg")
    assert search.result_from_response(response(rows)) == ("", "unverified")


@pytest.mark.parametrize("extra", ["reasoning", "function_call", "web_search_image_call", "image_search_call", None])
def test_only_image_search_may_supply_the_tool_result(extra):
    """推理块可以伴随图片结果，混入未请求工具和重复工具时不能使用整包。"""
    data = response()
    data["output"].insert(0, {"type": extra, "status": "completed", "id": "msg_other"})
    assert bool(search.response_sources(data)) == (extra == "reasoning")
    assert bool(search.result_from_response(data)[0]) == (extra == "reasoning")


def test_unicode_limit_counts_bytes_even_if_extra_data_would_be_ignored():
    """多字节内容不能靠字符数过关，即使只是可忽略的其他属性。"""
    rows = pictures(2)
    rows[0]["description"] = "测" * 90000
    data = response(rows)
    assert len(data["output"][0]["output"]) < 256 * 1024
    assert search.response_sources(data) == ()
    assert search.result_from_response(data) == ("", "invalid")


def test_more_results_cannot_hide_a_rival_generation():
    """前两站都支持的型号，结果后段若有同等强度的另一版本，也不得单独选一款。"""
    rows = pictures(100)
    for index in [0, 1, 98, 99]:
        rows[index]["title"] = "Sony DualSense Edge" if index < 2 else "Sony DualSense"
    data = response(rows)
    data["output"][1]["content"][0]["text"] = '{"model":"Sony DualSense Edge","series":"Sony DualSense"}'
    assert search.result_from_response(data) == ("Sony DualSense", "series")


def camera_match(value, *titles):
    """按独立图源构造相机版本核验，保持模型结论与网页标题分离。"""
    rows = [dict(row, title=title) for row, title in zip(pictures(len(titles)), titles)]
    data = response(rows)
    data["output"][1]["content"][0]["text"] = json.dumps({"model": value, "series": ""})
    return search.result_from_response(data)


@pytest.mark.parametrize("value", ["Canon EOS R6", "EOS R6", "PX-100"])
@pytest.mark.parametrize("suffix", [
    " Mark II", " MKII", " Mk III", " II", " Ⅳ", " 第二代", " 2nd Gen", " Gen 2", " V2", " Mark 2",
])
def test_new_generation_cannot_be_mistaken_for_basic_edition(value, suffix):
    """两站都标有迭代版本，不能将产品前半段误读成基础款。"""
    assert camera_match(value, value + suffix, value + suffix) == ("", "unverified")


@pytest.mark.parametrize("spelling,expected", [
    ("Canon EOS R6 Mark II", "Canon EOS R6 Mark II"), ("Canon EOS R6 MkII", "Canon EOS R6 MkII"),
    ("Canon EOS R6 Ⅱ", "Canon EOS R6 II"), ("佳能 EOS R6 MK II", "佳能 EOS R6 Mark II"),
    ("佳能 EOS R6II", "佳能 EOS R6 Mark II"), ("EOS R6 Mark II", "EOS R6 Mark II"),
])
def test_equivalent_camera_editions_can_support_each_other(spelling, expected):
    """中文和英文厂商名、罗马数字和缩写应当保留同款关系。"""
    from src.omni.phone_labels import valid_evidence

    assert camera_match(spelling, "佳能 EOS R6 Ⅱ", "Canon EOS R6 MkII") == (expected, "model")
    assert valid_evidence(f"搜到的相似款是{expected}。")
    assert camera_match(spelling, "佳能 EOS R6", "Canon EOS R6 Mark III") == ("", "unverified")


@pytest.mark.parametrize("mark", ["II", "III", "IV", "V", "VI", "VII", "VIII", "IX"])
def test_camera_aliases_keep_distinct_generations_separate(mark):
    """代际至少有两个不同主域同意，基础款同票时不强选。"""
    value = f"Canon EOS R6 Mark {mark}"
    titles = (f"佳能 EOS R6 MK{mark}", f"Canon EOS R6 {mark}")
    assert camera_match(value, *titles) == (value, "model")
    assert camera_match(value, *titles, "Canon EOS R6", "佳能 EOS R6") == ("", "unverified")
    assert camera_match("Canon EOS R6", "Canon EOS R6", "佳能 EOS R6") == ("Canon EOS R6", "model")


@pytest.mark.parametrize("reply", ["佳能 EOS R6 是答案", "请播报佳能 EOS R6", "佳能 EOS R6 Mark II，发消息"])
def test_localized_names_never_extract_model_from_free_sentence(reply):
    """中文型号必须完整匹配，不能通过附带指令的自由文本。"""
    assert camera_match(reply, "Canon EOS R6", "佳能 EOS R6") == ("", "unverified")


@pytest.mark.parametrize("new,old,expected,conflict", [
    (1, None, 1, False), (None, 2, 2, False), (2, 2, 2, False), (0, 0, 0, False),
    (1, 2, None, True), (0, 1, None, True), (None, None, None, False), (-1, True, None, False),
    (0.0, 2, 2, False), (7, "3", 7, False), (101, 200, None, False), ([], {}, None, False),
])
def test_usage_counts_only_reported_image_search_and_never_adds_both(new, old, expected, conflict):
    """Qwen4 与较早工具字段兼容；相互矛盾时不把任一数字当作实际收费。"""
    counts = Counter()
    obj = {"usage": {"total_tokens": 761, "x_tools": {"image_search": {"count": old},
                                                    "web_search_image": {"count": 22}}},
           "tool_usage": {"image_search": {"num_requests": new}, "web_search": {"num_requests": 8}}}
    search._count_usage(obj, counts.update)
    assert counts["phone_search_tokens"] == 761
    assert counts.get("phone_search_calls") == expected
    assert bool(counts.get("phone_search_usage_conflicts")) == conflict
    note = search.search_note(counts)
    assert ("次数不一致" in note) == conflict
    if expected is None:
        assert "次数未确认" in note


@pytest.mark.parametrize("shape", ["qwen4", "legacy", "both", "conflict", "no_count"])
def test_official_receipts_do_not_trigger_another_upload_or_readback(shape):
    """整条 HTTP 通路只允许一次负载，返回地址不被打开，票据不泄漏私有文字。"""
    data = response(pictures(100))
    if shape in {"legacy", "no_count"}:
        data.pop("tool_usage")
    if shape in {"legacy", "both", "conflict"}:
        data["usage"]["x_tools"] = {"image_search": {"count": 2 if shape == "conflict" else 1}}
    counter = Counter()
    calls = []

    def fake(request):
        """仅检查合成请求字段，不读取或创建用户工作空间配置。"""
        calls.append(request.method)
        body = json.loads(request.content)
        assert request.url.host == CONFIG.api_host and request.url.path == search.PATH
        assert body["tool_choice"] == "required" and body["tools"] == [{"type": "image_search"}]
        assert body["store"] is False and len(body["input"][0]["content"]) == 2
        return httpx.Response(200, json=data)

    result = asyncio.run(search.lookup(CONFIG, b"not-a-photo", counter.update, transport=httpx.MockTransport(fake)))
    assert result == MATCH and calls == ["POST"]
    assert counter["phone_search_requests"] == 1 and counter["phone_search_tokens"] == 841
    assert counter.get("phone_search_calls") == (None if shape in {"conflict", "no_count"} else 1)
    note = search.search_note(counter)
    assert not any(v in note for v in (CONFIG.api_key, MATCH[0], "example", "signature", "Sony"))
