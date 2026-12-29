"""新旧入口交接自检。全部数据落在临时目录，不启动服务或采集设备。"""

import json

import pytest

from src.memory.longterm.store import FactStore
from src.omni.phone_plan import plan_turn


def test_phone_memory_routes_share_current_service():
    """仅本人明确要求记忆时取到记忆计划，普通对话和转述不写入。"""
    assert plan_turn("记住我喜欢喝红茶").scope == ("memory", "remember")
    assert plan_turn("你还记得我喜欢喝什么吗").scope == ("memory", "recall")
    assert plan_turn("我喜欢喝红茶") is None
    assert plan_turn("电视里在说记住我喜欢喝红茶") is None


def test_legacy_import_preserves_input_and_forget_barrier(tmp_path):
    """真实旧信封中的日期、候选、种子和向量采用现行规则，首次迁移后不重新导入删除项。"""
    stored = tmp_path / "memory.json"
    row = {"id": "old", "content": "我喜欢喝红茶", "kind": "preference", "source": "explicit",
           "created_at": "2026-01-01", "updated_at": "2026-02-01", "embedding": [1, 0]}
    rows = [row, dict(row, id="base_preference", content="我是固定种子"),
            dict(row, id="expired", content="我在旧地居住", ttl="2002-05-02T10:10:00Z"),
            dict(row, id="unusable", source=[]),
            dict(row, id="maybe", source="inferred", content="我可能喜欢散步")]
    original = json.dumps({"version": "1.0.0", "facts": rows}, ensure_ascii=False).encode("utf-8")
    stored.write_bytes(original)
    path = tmp_path / "memory-v2"
    store = FactStore(path)
    try:
        assert [record["content"] for record in store.snapshot()] == [row["content"]]
        assert {entry["status"] for entry in store.state["facts"].values()} == {"active", "candidate"}
        assert store.state["migration_count"] == 2
        assert "embedding" not in store.path.read_text(encoding="utf-8")
        assert stored.read_bytes() == original
        store.forget()
    finally:
        store.close()
    restored = FactStore(path)
    try:
        assert restored.snapshot() == []
        assert not stored.exists()
    finally:
        restored.close()


@pytest.mark.parametrize("envelope", [[], {"version": "2", "facts": []}, {"version": "1", "facts": {}}])
def test_malformed_legacy_data_is_not_marked_imported(tmp_path, envelope):
    """拒绝结构不明的旧文件，修正后仍可按首次启动流程导入。"""
    path = tmp_path / "memory-v2"
    original = tmp_path / "memory.json"
    original.write_text(json.dumps(envelope), encoding="utf-8")
    with pytest.raises(ValueError, match="旧记忆"):
        FactStore(path)
    assert json.loads(original.read_text(encoding="utf-8")) == envelope
    original.write_text('{"version":"1.0.0","facts":[]}', encoding="utf-8")
    rebuilt = FactStore(path)
    try:
        assert rebuilt.state["migrated"] and rebuilt.snapshot() == []
    finally:
        rebuilt.close()
