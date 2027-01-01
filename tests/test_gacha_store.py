#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2024-2025 DLmaster361
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as
#   published by the Free Software Foundation, either version 3 of
#   the License, or (at your option) any later version.

#   SignFlow is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty
#   of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
#   GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with SignFlow. If not, see <https://www.gnu.org/licenses/>.

#   Contact: DLmaster_361@163.com
"""抽卡记录存档：去重、倒序、上限与非破坏性读取。"""

from __future__ import annotations

import json

import pytest
import signflow_gacha.store as store_module
from signflow_gacha.gacha import GachaFacade
from signflow_gacha.models import GachaRecord
from signflow_gacha.store import GachaStore, record_key


def _record(**overrides: object) -> GachaRecord:
    """造一条合法记录；默认值取明日方舟的一条六星。"""

    payload: dict[str, object] = {
        "game": "arknights",
        "playerUid": "1001",
        "id": "1",
        "poolType": "1",
        "name": "能天使",
        "rarity": 6,
        "time": "2026-01-01 12:00:00",
    }
    payload.update(overrides)
    return GachaRecord.model_validate(payload)


def test_merge_counts_only_new_records(tmp_path) -> None:
    """同一记录读取两次只留一条，第二次新增数为零。"""

    store = GachaStore(tmp_path / "gacha.json")
    assert store.merge([_record()]) == 1
    assert store.merge([_record()]) == 0
    assert len(store.load()) == 1


def test_merge_sorts_by_time_desc(tmp_path) -> None:
    """存档按时间倒序落盘，前端第一页看到的就是最近一抽。"""

    store = GachaStore(tmp_path / "gacha.json")
    store.merge([_record(id="1", time="2026-01-01 12:00:00")])
    store.merge([_record(id="2", time="2026-01-02 12:00:00")])

    assert [item.id for item in store.load()] == ["2", "1"]


def test_record_key_covers_game_uid_pool_and_id() -> None:
    """判据是四项组合：换任一维度都不该被当成同一条。"""

    base = _record()
    assert record_key(base) == ("arknights", "1001", "1", "1")
    assert record_key(_record(poolType="2")) != record_key(base)
    assert record_key(_record(playerUid="1002")) != record_key(base)


def test_merge_rejects_oversized_archive(tmp_path, monkeypatch) -> None:
    """超过上限时拒绝写入，避免用户还不知情就被丢掉一部分记录。"""

    monkeypatch.setattr(store_module, "MAX_RECORDS", 1)
    store = GachaStore(tmp_path / "gacha.json")

    with pytest.raises(ValueError, match="导出备份"):
        store.merge([_record(id="1"), _record(id="2")])


def test_load_returns_empty_when_archive_missing(tmp_path) -> None:
    """没有存档就是没有记录，不建空文件也不报错。"""

    assert GachaStore(tmp_path / "gacha.json").load() == []


def test_load_skips_corrupted_entry(tmp_path) -> None:
    """坏条目按条跳过；整份存档不再因为一条脏数据读写双死。"""

    path = tmp_path / "gacha.json"
    path.write_text(
        json.dumps(
            {"version": 1, "records": [{"game": "arknights"}, _record().model_dump()]}
        ),
        encoding="utf-8",
    )

    store = GachaStore(path)
    assert [item.id for item in store.load()] == ["1"]


def test_load_skips_unknown_field(tmp_path) -> None:
    """多出来的字段让该条失效，但不牵连同档的其它记录。"""

    path = tmp_path / "gacha.json"
    payload = {**_record().model_dump(), "extra": "x"}
    path.write_text(json.dumps({"version": 1, "records": [payload]}), encoding="utf-8")

    store = GachaStore(path)
    assert store.load() == []


def test_load_backs_up_broken_json(tmp_path) -> None:
    """JSON 语法坏档先留备份，再按空档继续，用户还能手工捞回原件。"""

    path = tmp_path / "gacha.json"
    path.write_text("{ not json", encoding="utf-8")

    store = GachaStore(path)
    assert store.load() == []
    backups = list(tmp_path.glob("gacha.json.broken-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{ not json"


def test_merge_backs_up_before_dropping_bad_records(tmp_path) -> None:
    """写回会抹掉坏记录，覆盖前必须留一份原件。"""

    path = tmp_path / "gacha.json"
    path.write_text(
        json.dumps({"version": 1, "records": [{"game": "arknights"}]}),
        encoding="utf-8",
    )

    store = GachaStore(path)
    assert store.merge([_record()]) == 1
    backups = list(tmp_path.glob("gacha.json.broken-*"))
    assert len(backups) == 1
    assert [item.id for item in store.load()] == ["1"]


def test_load_accepts_archive_without_version(tmp_path) -> None:
    """更早的存档没写 version：按 v1 尽力读取，不因为缺字段整份拒绝。"""

    path = tmp_path / "gacha.json"
    path.write_text(json.dumps({"records": [_record().model_dump()]}), encoding="utf-8")

    assert [item.id for item in GachaStore(path).load()] == ["1"]


def test_load_rejects_newer_archive_and_keeps_backup(tmp_path) -> None:
    """来自更新版本的存档不能按老模型读，更不能写回覆盖：拒绝并留原件。"""

    path = tmp_path / "gacha.json"
    path.write_text(json.dumps({"version": 99, "records": []}), encoding="utf-8")
    store = GachaStore(path)

    with pytest.raises(ValueError, match="更新版本"):
        store.load()
    assert list(tmp_path.glob("gacha.json.broken-*"))


def test_merge_refuses_corrupt_structure_when_backup_fails(
    tmp_path, monkeypatch
) -> None:
    """records 非列表是结构损坏，备份失败时必须拒绝写回并保留原字节。"""

    path = tmp_path / "gacha.json"
    original = json.dumps({"version": 1, "records": {}})
    path.write_text(original, encoding="utf-8")
    store = GachaStore(path)
    assert store.load() == []
    monkeypatch.setattr(GachaStore, "_backup", lambda self: None)

    with pytest.raises(ValueError, match="备份失败"):
        store.merge([_record()])

    assert path.read_text(encoding="utf-8") == original
    assert list(tmp_path.glob("gacha.json.broken-*")) == []


def test_merge_refuses_invalid_entry_archive_when_backup_fails(
    tmp_path, monkeypatch
) -> None:
    """个别坏记录也不能在备份失败时被新记录静默覆盖。"""

    path = tmp_path / "gacha.json"
    original = json.dumps({"version": 1, "records": [{"game": "arknights"}]})
    path.write_text(original, encoding="utf-8")
    store = GachaStore(path)
    assert store.load() == []
    monkeypatch.setattr(GachaStore, "_backup", lambda self: None)

    with pytest.raises(ValueError, match="备份失败"):
        store.merge([_record()])

    assert path.read_text(encoding="utf-8") == original
    assert list(tmp_path.glob("gacha.json.broken-*")) == []


def test_merge_refuses_broken_json_when_backup_fails(tmp_path, monkeypatch) -> None:
    path = tmp_path / "gacha.json"
    path.write_text("{ not json", encoding="utf-8")
    store = GachaStore(path)
    monkeypatch.setattr(GachaStore, "_backup", lambda self: None)
    assert store.load() == []

    with pytest.raises(ValueError, match="备份失败"):
        store.merge([_record()])

    assert path.read_text(encoding="utf-8") == "{ not json"


def test_merge_writes_after_verified_backup_of_corrupt_structure(
    tmp_path, monkeypatch
) -> None:
    path = tmp_path / "gacha.json"
    original = {"version": 1, "records": {}}
    path.write_text(json.dumps(original), encoding="utf-8")
    store = GachaStore(path)
    assert store.load() == []
    real_backup = store._backup
    calls = 0

    def counted_backup(instance):
        nonlocal calls
        calls += 1
        return real_backup()

    monkeypatch.setattr(GachaStore, "_backup", counted_backup)

    assert store.merge([_record()]) == 1
    backups = list(tmp_path.glob("gacha.json.broken-*"))
    assert len(backups) == 1
    assert calls == 1
    assert json.loads(backups[0].read_text(encoding="utf-8")) == original
    assert [item.id for item in store.load()] == ["1"]


def test_mixed_time_separators_are_normalized_and_sorted(tmp_path) -> None:
    """旧档混合 T/空格时间：加载时统一表示并按真实时间倒序。"""

    path = tmp_path / "gacha.json"

    def raw(record_id: str, time_text: str, rarity: int) -> dict[str, object]:
        return {
            "game": "arknights",
            "playerUid": "1001",
            "id": record_id,
            "poolType": "1",
            "name": "能天使",
            "rarity": rarity,
            "time": time_text,
        }

    # 直接写入混合分隔符的原始存档，模拟旧版本落盘的数据。
    payload = {
        "version": 1,
        "records": [
            raw("1", "2026-01-01 18:00:00", 5),
            raw("2", "2026-01-01T09:00:00", 6),
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    store = GachaStore(path)

    loaded = store.load()

    # 修复前 T 的码位大于空格，T09:00 的六星会被排到 18:00 之前。
    assert [item.id for item in loaded] == ["1", "2"]
    assert all("T" not in item.time for item in loaded)
    # 倒序修复后同日六星排在 18:00 之后，保底距离恢复为真实的 1。
    pools = GachaFacade(store).query("arknights")["pools"]
    assert pools[0]["sinceTop"] == 1
