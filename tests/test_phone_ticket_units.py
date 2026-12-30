"""公开门票的每人读法不能让普通斜杠文本绕过原回执核验。"""
import pytest

from src.omni.phone_receipt import spoken_units


@pytest.mark.parametrize("price,spoken", [
    ("学生票20元/人。", "学生票20元每人。"),
    ("成人票 60 元 / 人，另收服务费。", "成人票 60元每人，另收服务费。"),
    ("淡季10.5元／人次", "淡季10.5元每人次"),
    ("门票30元/人天（半价票15元/人）", "门票30元每人天（半价票15元每人）"),
    ("40元/人，儿童票20元/人。", "40元每人，儿童票20元每人。"),
])
def test_fare_unit_is_bound_to_amount(price, spoken):
    """保留票种、条件、多个独立金额与次日限定。"""
    assert spoken_units(price) == spoken


@pytest.mark.parametrize("line", [
    "元/人物", "资料/人群", "目录/元/人", "人员50元/人员档案", "月份10元/人.pdf",
    "20元/人民币", "30元/人/天", "12元/人.html", "20元/人_备注", "20元/人@example.cn",
])
def test_arbitrary_slash_is_not_a_ticket(line):
    """金额附近的文件、缩写和继续嵌套的单位保持原样。"""
    assert spoken_units(line) == line
