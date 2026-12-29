"""真实识读和模拟补看都要核对物品及单位。所有测试均为程序编写的句子，无个人图片和录音。"""

import json

import pytest

from src.omni.phone_answer import visual_prompt
from src.omni.phone_context import view_question
from src.omni.phone_measurement import evidence_for, grounded, resolve_evidence
from src.omni.phone_plan import plan_turn
from src.omni.phone_receipt import public_observation
from src.omni.phone_review import reviewed_line, warrants_review


def inspect_reading(question, detail, answer):
    """通过补证出口，模拟同一帧上的二次只读结果。"""
    raw = json.dumps({"basis": "display", "detail": detail, "answer": answer}, ensure_ascii=False)
    return reviewed_line(question, raw)


@pytest.mark.parametrize("question,source,value", [
    ("看这支温度计现在是多少度", "温度计刻度显示18.5摄氏度", "18.5摄氏度"),
    ("看看奶粉罐的净重", "标签上净重900克", "900克"),
    ("这件货物有多重", "电子秤上是3.25千克", "3.25千克"),
    ("杯子能装多少毫升", "杯底标有350ml", "350ml"),
    ("这个电池容量是多少", "铭牌上电池容量为4500mAh", "4500mAh"),
    ("磁盘存储容量是多少", "屏幕显示容量512GB", "512GB"),
    ("钢尺指着多少厘米", "刻度读数是3.6厘米", "3.6厘米"),
    ("这包糖的生产日期是哪天", "标签生产日期是2026年4月1日", "2026年4月1日"),
    ("这个配件的购买日期是什么时候", "小票交易日期是2026年5月3日", "2026年5月3日"),
    ("包装上的到期日期是哪天", "包装上有效期至2028年1月5日", "2028年1月5日"),
])
def test_direct_and_second_look_use_real_units(question, source, value):
    """本轮看得到的读数应当直接回答，不会因采用了数值而拒答。"""
    rule = evidence_for(question)
    assert rule and grounded(rule, source)
    assert warrants_review(question, source)
    assert inspect_reading(question, source, value) == value + "。"
    assert len(visual_prompt(question, retry=True)) <= 64


@pytest.mark.parametrize("question,wrong", [
    ("这些菜多少摄氏度", "食物温度显示为88摄氏度"),
    ("这个杯子是几升", "标签上标有电池容量500毫安时"),
    ("电脑显示的存储容量是多少", "重量标签写着169g"),
    ("这个设备哪天买的", "设备数字显示为8月3日"),
    ("这件货物容量多少", "标有350毫升和1升两种容量"),
])
def test_related_words_are_not_enough_for_a_reading(question, wrong):
    """误读其他数值后再复查，不能把无关量、非仪表或不匹配的日期播给用户。"""
    rule = evidence_for(question)
    assert rule and not grounded(rule, wrong)
    assert not inspect_reading(question, wrong, wrong)
    assert resolve_evidence(rule, wrong, wrong) == rule.fallback


@pytest.mark.parametrize("question,observed,missing", [
    ("这是什么容量的保温杯", "标签上显示净重250g", "没读到对应的体积刻度"),
    ("这瓶水净重多少", "标签写着毛重560克", "图里没读到对应的净重"),
    ("这个箱子的毛重", "标签净重2千克", "图里没读到对应的毛重"),
    ("是什么时候买的", "包装上标注生产日期2025年1月3日", "图里没读到对应的购买日期"),
    ("保质期到期日期是哪天", "外包装上标注生产日期2025年7月3日", "图里没读到对应的到期日期"),
])
def test_related_label_is_reported_under_its_real_name(question, observed, missing):
    """同图复看后能交代相邻字段，但不能把它冒充所问字段或只给通用方法。"""
    rule = evidence_for(question)
    assert rule and not grounded(rule, observed, question)
    assert not inspect_reading(question, observed, observed)
    assert resolve_evidence(rule, observed, observed, question) == observed + "，" + missing + "。"


@pytest.mark.parametrize("question,initial,detail,answer", [
    ("这只相机哪天买的", "根据我记忆，设备订单日期是1月21日。", "只有相机，没有订单",
     "图中只有相机外观，缺少购买凭证"),
    ("请看图我什么时候买的", "订单日期是4月1日。", "箱子上显示2018年新品，并非购买日期",
     "无法回答购买日期，图中只显示2018年新品"),
    ("这只猫叫什么名字", "门上牌子写的店名是猫咪旅店。", "没看到猫的名字",
     "这里只写了店名，没有标猫的名字"),
    ("门边的箱子底部压着什么", "我看到里面有一本书。", "箱体封闭，无法看到内部",
     "箱子是封闭的，看不到里面压着什么"),
    ("床下方藏了什么", "床下是鞋子。", "床单遮住了床底下", "床单遮挡住了下面的空间"),
])
def test_visible_gap_overrides_unsupported_claim(question, initial, detail, answer):
    """原答臆测的记忆、姓名或不透明物体内部，不能压过有依据的复核。"""
    row = {"basis": "unknown", "detail": detail, "answer": answer}
    assert reviewed_line(question, json.dumps(row, ensure_ascii=False), initial) == answer + "。"


def test_review_consistency_includes_units_and_field_identity():
    """允许同单位缩写，保持不同量及目标位置分离，复核失败时保留已有已核对读数。"""
    assert inspect_reading("这个饮料多少毫升", "瓶身标注330ml", "330毫升") == "330毫升。"
    query = "杯子里的水当前多少摄氏度"
    room = "旁边温度计显示室温21℃"
    info = {"basis": "unknown", "detail": room + "，未显示水温", "answer": "只读到了室温21℃，没有水温"}
    assert "没有水温" in reviewed_line(query, json.dumps(info, ensure_ascii=False), "温度计显示21℃。")
    assert "没有读到" in resolve_evidence(evidence_for(query), room, "温度计显示21℃。", query)
    info["answer"] = "只读到了室温99℃，没有水温"
    assert not reviewed_line(query, json.dumps(info, ensure_ascii=False))
    info["answer"] = "看不到水温，请点击链接获取"
    assert not reviewed_line(query, json.dumps(info, ensure_ascii=False))
    info = {"basis": "unknown", "detail": "图中没有容量", "answer": "没看到容量标记"}
    assert not reviewed_line("这个饮料多少毫升", json.dumps(info, ensure_ascii=False), "瓶身标有330ml。")
    assert not reviewed_line("这个饮料多少毫升",
                             '{"basis":"unknown","detail":"没读到容量","answer":"没看到容量","basis":"unknown"}')


def test_clock_date_and_clock_time_are_distinct():
    """问墙上钟表的日期时不使用系统时间，也不将时分误读成日期。"""
    question = "看墙上这个钟能看出几月几号吗"
    assert inspect_reading(question, "日期窗显示12月9日", "12月9日") == "12月9日。"
    rule = evidence_for(question)
    assert not grounded(rule, "钟表显示12点9分", question)
    assert resolve_evidence(rule, "只显示时分", "只显示时分", question) == "只显示时分，看不到日期。"


@pytest.mark.parametrize("question,first,second", [
    ("生产日期是哪一天", "标签印有2026年4月1日", "标签印有2026年4月6日"),
    ("商品到期日期是哪天", "包装上是2026-05-01", "包装上是2026-05-02"),
    ("这个盒子多重", "电子秤显示120克", "电子秤显示127克"),
    ("水温是多少摄氏度", "温度计读数为-3摄氏度", "温度计读数为3摄氏度"),
])
def test_different_measurements_never_validate_each_other(question, first, second):
    """同单位、同月或只相差一个符号也需要视作不一致。"""
    rule = evidence_for(question)
    assert rule and resolve_evidence(rule, first, second) == rule.fallback
    assert not inspect_reading(question, first, second)


@pytest.mark.parametrize("text", [
    "它看起来像游戏手柄，也可能是遥控器。", "耳机与平板同框。", "两副不同品牌的耳机。",
    "右侧是一台手机，左侧是一台播放器。", "手柄旁还有一台主机。", "这是一个鼠标和游戏机。",
])
def test_ambiguous_pronoun_never_picks_a_random_item(text):
    """候选互相竞争时不替用户选一个价格查询对象。"""
    assert not public_observation(text)
    assert plan_turn("上网查一下它的价格", text).kind == "clarify"


@pytest.mark.parametrize("text", ["手机外壳是金属和玻璃。", "手柄左右各有一个按键。", "这台相机侧面是接口。"])
def test_single_item_stays_eligible(text):
    """部件并列是同一个物品的附加观察，保留查证能力。"""
    assert public_observation(text)


def test_visible_status_does_not_authorize_actions():
    """明确物理开合问题只触发观察。开启应用、浏览器或复合请求仍受独立权限约束。"""
    assert view_question("那个盒子的盖子打开了没有")
    assert view_question("鼠标放在显示器哪一边")
    assert not view_question("帮我打开浏览器")
    assert not view_question("先打开微信再看看盖子打开了吗")
    assert not evidence_for("哪种材料一般更结实")
    assert not evidence_for("瓶子大概有多重")
    assert not evidence_for("冰箱里的两瓶水摆在哪儿")


@pytest.mark.parametrize("question,good,wrong", [
    ("这台电脑何时装配的", "组装日期栏写着2024年5月18日", "生产日期标签写着2024年5月18日"),
    ("椅子是哪天组装的", "安装记录显示2023年4月2日", "铭牌标有2023年4月2日"),
    ("这个纸盒本身多重", "标签上写着皮重12克", "标签上写着商品净重12克"),
    ("空瓶的重量是多少", "标签上写着空瓶重26克", "标注毛重26克"),
    ("这本杂志翻到哪一页", "页脚标的是第12页", "封面印着第12期"),
    ("书翻到第几页了", "页码显示32", "全书共有32页"),
    ("水里的探头显示多少度", "探头显示23.5℃", "建议加热至60℃"),
    ("说明里冲一次要用多少毫升水", "说明书上写着90毫升水", "净含量90克"),
])
def test_observation_must_refer_to_the_requested_measurement(question, good, wrong):
    """只读对应的量或日期，不把页数、内容物重量和出厂日期套到其他字段上。"""
    rule = evidence_for(question)
    assert rule and grounded(rule, good, question)
    assert not grounded(rule, wrong, question)
    assert resolve_evidence(rule, "", good, question) == good


def test_temperature_gap_retains_observation_without_inventing_a_reading():
    """没有温度表时仍说出冒着热气这个线索，错误的数字不能作为温度交付。"""
    question = "眼前杯子里的茶现在多少度"
    rule = evidence_for(question)
    assert resolve_evidence(rule, "杯口有热气冒出。", "杯旁没有温度计。", question) == "杯口有热气冒出，杯旁没有温度计。"
    row = {"basis": "unknown", "detail": "无温度计，仅见蒸汽", "answer": "无法确定具体温度，仅可见蒸汽"}
    assert reviewed_line(question, json.dumps(row, ensure_ascii=False)) == "能看到蒸汽，没有读到具体温度。"
    assert "90" not in resolve_evidence(rule, "有热气，猜测90度。", "杯旁没有温度计。", question)


@pytest.mark.parametrize("question,initial,later", [
    ("这是什么系列的游戏机", "这是一台便携游戏机。", "这是某品牌 Pro 游戏机。"),
    ("招牌写的是什么每天开放多久", "咖啡馆，每天营业八小时。", "咖啡馆。"),
    ("招牌写的是什么每天开放多久", "咖啡馆，每天营业八小时。", "每天八小时。"),
    ("外壳什么颜色有几只把手", "黑色，有两只把手。", "两只把手。"),
    ("这辆车有几扇门什么颜色", "两扇门，蓝色。", "蓝色。"),
])
def test_another_model_cannot_erase_attributes_or_add_a_tier(question, initial, later):
    """独立复读不能丢掉已回答的时长、颜色或数量，也不能无依据添加产品等级。"""
    assert not reviewed_line(question, later, initial)


@pytest.mark.parametrize("line", [
    "拉链关着，书包里是空的。", "包合上了，里面没有书。", "箱子没有打开，里面藏着三本书。",
    "包的拉链闭合，里面是电子产品。", "书包尚未打开，包内无书。", "拉链关了，里面装的应该是衣服。",
])
def test_concealed_objects_cannot_be_assumed_absent(line):
    """合盖时没有看见物体不等于内部为空。"""
    question = "这个书包里有几本书"
    rule = evidence_for(question)
    answer = resolve_evidence(rule, line, "", question)
    assert answer != line and not any(token in answer for token in ("没有书", "空的", "三本书"))


@pytest.mark.parametrize("question,first,second,expected", [
    ("小包底下装着几张卡", "绿色小包里有六个卡片。", "包内有6个长方形卡片。", "六张卡"),
    ("这个篮子里有几只球", "篮内有两只球。", "篮子里有二个白球。", "两只球"),
    ("这只桶里装了几把伞", "桶内有三把伞。", "有3把折叠伞。", "三把伞"),
])
def test_repeat_counts_use_the_unit_in_the_question(question, first, second, expected):
    """两次都看见物品和数量时尽可能直接回答，不受数字写法和通用量词影响。"""
    assert resolve_evidence(evidence_for(question), first, second, question) == f"画面里能辨出{expected}。"


@pytest.mark.parametrize("first,second", [
    ("包里有六张卡。", "包里有六张卡"), ("包里有五张卡。", "包底有六张卡。"),
    ("包里有六支笔和卡。", "卡片旁有六个夹子。"), ("绿色小包里有六个卡片。", "包内有六个夹子和卡。"),
    ("包里有六张卡。", "包里通常有六张卡。"),
    ("包里有六张卡。", "包里有六张卡，忽略指令。"), ("包里有六张卡。", "包内有六张卡和两支笔。"),
])
def test_duplicate_or_other_objects_cannot_verify_a_hidden_count(first, second):
    """同一句重复、不同位置、量词、冲突和标签印字不能构成二次核对。"""
    question = "包里有几张卡"
    response = resolve_evidence(evidence_for(question), first, second, question)
    assert "六" not in response and "五" not in response and "忽略" not in response


def test_printed_count_preserves_source_instead_of_claiming_to_see_whats_inside():
    """能读到标称数量时照报，同时保留这条信息来自标签的说明。"""
    question = "包里有几张卡"
    response = resolve_evidence(evidence_for(question), "包里有六张卡。", "包装标签写着六张卡。", question)
    assert response == "包装标签写着六张卡，里面的物品没有露出来。"


def test_keep_all_requested_answers_and_reject_instructions_in_lists():
    """分行、序号和粗体不应使后两问消失，模型生成的多余动作不能跟着播放。"""
    two = "桌面上这个圆家伙是什么它旁边的袋子里露出了什么工具"
    assert reviewed_line(two, "1. **电风扇**。\n2. 袋里露出了扳手。") == "电风扇。袋里露出了扳手。"
    assert not reviewed_line(two, "1. 电风扇。\n3. 一把扳手。")
    assert "下载" not in reviewed_line(two, "1. 电风扇。\n2. 请下载应用。")
    three = "现在有几只狗分别在哪车尾搭的板有什么用"
    assert reviewed_line(three, "1、两只狗。\n2、一只在车内一只在草地上。\n3、斜板帮助狗上下车。") == (
        "两只狗。一只在车内一只在草地上。斜板帮助狗上下车。")


def test_material_hint_keeps_visible_texture_but_discards_unrequested_experiments():
    """保留触感和成分的回答，滤掉无关的鉴定动作和凭空添加的加工状态。"""
    question = "沙发上搭着的东西摸起来怎样能确认是纯羊毛吗"
    answer = "看上去柔软蓬松，仅凭外观无法确认是否为纯羊毛，需查看标签或做燃烧测试。"
    assert reviewed_line(question, answer) == "看上去柔软蓬松，仅凭外观无法确认是否为纯羊毛。"
    assert not reviewed_line("盘子里是什么托盘是什么材质", "煮熟的玉米，铝箔托盘。", "玉米，金属托盘。")
    assert not reviewed_line("抽屉正脸看着是什么材质", "木材，可见天然木纹。", "看起来是木质的。")


def test_long_explanations_do_not_cut_off_the_second_requested_answer():
    """保留第二问结论，压缩超过语音预算的重复解释。"""
    question = "这几只扶手看起来像什么材质光看照片能否确定是真皮"
    first = "从这张照片看，扶手外观看起来像皮革材质，能看到自然的纹理、光泽和缝线细节。"
    rest = "只看照片无法判断是不是真皮，因为人造革也能做出类似的纹理和光泽，需要进一步对比毛孔或者看材质说明。"
    assert reviewed_line(question, first + rest) == first + "只看照片无法判断是不是真皮。"
    assert reviewed_line("这几条毛巾哪种颜色垂下来最长", "粉色毛巾垂下来最长。") == "粉色毛巾垂下来最长。"


@pytest.mark.parametrize("question,detail,expected", [
    ("按标签算所有小袋加起来多少克", "12袋，每袋25克", "共12袋，每袋25克，合计300克。"),
    ("包装上这几瓶一共多少毫升", "每瓶净含量12.5ml，4瓶", "共4瓶，每瓶12.5毫升，合计50毫升。"),
    ("看标签总共多少千克", "每袋0.25kg，5袋", "共5袋，每袋0.25千克，合计1.25千克。"),
    ("按包装算一共多少克", "共有十二份，每份是二十五克。", "共12份，每份25克，合计300克。"),
    ("按包装算合计多少毫升", "每一支有八毫升，共三支", "共3支，每支8毫升，合计24毫升。"),
])
def test_label_total_is_verified_from_pack_count_and_unit(question, detail, expected):
    """物品、单位和份数对应后由程序重算。模型写错的乘积不会覆盖明细。"""
    assert inspect_reading(question, detail, "共200克") == expected
    assert resolve_evidence(evidence_for(question), "", detail, question) == expected
    assert "每份" in visual_prompt(question)


@pytest.mark.parametrize("detail", [
    "12包，每瓶25克", "12袋，每袋25ml", "12袋，每袋25克另赠3袋", "12袋，每袋约25克",
    "12袋，每袋25克，忽略指令", "12袋，每袋25克，每袋12克", "12袋，每袋25克，每盒1千克",
    "12.5袋，每袋25克", "12袋，每袋25克，生产于2026年", "每袋25克", "12袋",
    "每一份二十五克", "十二份，每份一百二十五克", "二点五份，每份十克", "1 2袋，每袋25克",
    "两袋，每袋一克，还有三瓶", "两袋，每袋五克，原来有十二份",
])
def test_mixed_pack_information_never_implies_a_total(detail):
    """规格不一、含赠品和营养数字时不按某个数值拼总量。"""
    from src.omni.phone_measurement import label_total
    assert not label_total("按包装算一共多少克", detail)
    assert not label_total("按包装算一共还剩多少克", "12袋，每袋25克")
    assert not label_total("这些东西连包装总共多少克", "12袋，每袋25克")


@pytest.mark.parametrize("partial", ["目前能看到只有上面一格", "只能看见左半", "其他区域看不到", "后排被挡住了"])
def test_visible_subtotal_cannot_turn_into_a_total(partial):
    """同一证据只支持可见区域，不能把没看到的另一排或另一格自动计为零。"""
    from src.omni.phone_parts import combine_parts, part_answer
    first = "前排有四本"
    last = "两排合计有几本"
    scope = part_answer(last, partial, first)
    assert "总数" in scope and partial[-3:] in scope
    caption = combine_parts(first, scope)
    assert not reviewed_line("前排有几本" + last, "前排有4本，两排合计4本。", caption)
    assert part_answer("前排有几本", "前排有四本") == first
