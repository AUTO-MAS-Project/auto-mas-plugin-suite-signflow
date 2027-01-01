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
#   of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See
#   the GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with SignFlow. If not, see <https://www.gnu.org/licenses/>.

#   Contact: DLmaster_361@163.com

"""旧宿主账号快照的迁移用例：明确状态、失败可恢复与幂等。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from signflow import migrate as migrate_module
from signflow.accounts_store import AccountsStore
from signflow.migrate import (
    MIGRATION_COMPLETED,
    MIGRATION_NO_SOURCE,
    MIGRATION_READ_FAILED,
    MIGRATION_SKIPPED,
    MIGRATION_WRITE_FAILED,
    migrate_host_accounts,
    migration_marker,
)

SNAPSHOT = {
    "uid-1": {
        "GameSignAccount": {
            "Name": "主账号",
            "Enabled": True,
            "LastSignDate": "2026-11-30T08:00:00+08:00",
            "SklandToken": "DPAPI:AAAA",
            "KuroToken": "plain-kuro",
            "MiyousheDeviceId": "device-1",
        }
    },
    "uid-2": {"GameSignAccount": {"Name": "备用", "Enabled": False}},
}


def _config(tmp_path: Path) -> object:
    return SimpleNamespace(config_path=tmp_path)


def test_reads_yaml_snapshot_without_decrypting_ciphertext(tmp_path: Path) -> None:
    import yaml

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "game_sign_accounts.yaml").write_text(
        yaml.safe_dump(SNAPSHOT), encoding="utf-8"
    )
    store = AccountsStore(tmp_path / "accounts.json")

    result = migrate_host_accounts(store, config=_config(config_dir))
    assert result.status == MIGRATION_COMPLETED
    assert result.count == 2
    assert result.error == ""

    records = {record.uid: record for record in store.load()}
    assert set(records) == {"uid-1", "uid-2"}
    assert records["uid-1"].name == "主账号"
    assert records["uid-1"].last_signed_on == "2026-11-30T08:00:00+08:00"
    # 快照里的密文原样接管，避免二次加密
    assert records["uid-1"].skland_token.ciphertext() == "DPAPI:AAAA"
    assert records["uid-1"].kuro_token.plaintext() == "plain-kuro"
    assert records["uid-2"].enabled is False
    assert migration_marker(store).exists()


def test_reads_legacy_json_and_skips_after_marker(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "GameSignAccounts.json").write_text(
        json.dumps(SNAPSHOT, ensure_ascii=False), encoding="utf-8"
    )
    store = AccountsStore(tmp_path / "accounts.json")

    first = migrate_host_accounts(store, config=_config(config_dir))
    assert first.status == MIGRATION_COMPLETED
    assert first.count == 2
    # 删空账号后再次启动不能复活旧账号
    store.save([])
    again = migrate_host_accounts(store, config=_config(config_dir))
    assert again.status == MIGRATION_SKIPPED
    assert again.count == 0


def test_missing_snapshot_writes_nothing(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    store = AccountsStore(tmp_path / "accounts.json")

    result = migrate_host_accounts(store, config=_config(config_dir))
    assert result.status == MIGRATION_NO_SOURCE
    assert result.count == 0
    assert not store.path.exists()
    assert not migration_marker(store).exists()


def test_corrupt_snapshot_is_read_failed_not_empty(tmp_path: Path) -> None:
    """旧快照损坏不能被当成「没有旧账号」，要明确回报读取失败且不写标记。"""

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "GameSignAccounts.json").write_text("{broken", encoding="utf-8")
    store = AccountsStore(tmp_path / "accounts.json")

    result = migrate_host_accounts(store, config=_config(config_dir))
    assert result.status == MIGRATION_READ_FAILED
    assert result.failed is True
    assert "GameSignAccounts.json" in result.error
    assert not store.path.exists()
    assert not migration_marker(store).exists()

    # 修复文件后重试即可完成迁移，不会被失败污染
    (config_dir / "GameSignAccounts.json").write_text(
        json.dumps(SNAPSHOT, ensure_ascii=False), encoding="utf-8"
    )
    retried = migrate_host_accounts(store, config=_config(config_dir))
    assert retried.status == MIGRATION_COMPLETED
    assert retried.count == 2


def test_empty_snapshot_file_is_read_failed(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "game_sign_accounts.yaml").write_text("", encoding="utf-8")
    store = AccountsStore(tmp_path / "accounts.json")

    result = migrate_host_accounts(store, config=_config(config_dir))
    assert result.status == MIGRATION_READ_FAILED
    assert not migration_marker(store).exists()


class _BrokenCollection:
    def items(self):
        raise RuntimeError("collection unavailable")


def test_collection_read_error_is_read_failed(tmp_path: Path) -> None:
    config = SimpleNamespace(
        ToolsConfig=SimpleNamespace(GameSign_Accounts=_BrokenCollection()),
        config_path=tmp_path,
    )
    store = AccountsStore(tmp_path / "accounts.json")

    result = migrate_host_accounts(store, config=config)
    assert result.status == MIGRATION_READ_FAILED
    assert "读取宿主账号集合失败" in result.error
    assert not migration_marker(store).exists()


def test_collection_read_error_does_not_fall_back_to_stale_snapshot(
    tmp_path: Path,
) -> None:
    """宿主集合存在但读失败时不能用旧快照复活账号或写完成标记。"""

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "GameSignAccounts.json").write_text(
        json.dumps(SNAPSHOT, ensure_ascii=False), encoding="utf-8"
    )
    config = SimpleNamespace(
        ToolsConfig=SimpleNamespace(GameSign_Accounts=_BrokenCollection()),
        config_path=config_dir,
    )
    store = AccountsStore(tmp_path / "accounts.json")

    result = migrate_host_accounts(store, config=config)

    assert result.status == MIGRATION_READ_FAILED
    assert not store.path.exists()
    assert not migration_marker(store).exists()


def test_write_failure_leaves_no_marker_and_can_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "GameSignAccounts.json").write_text(
        json.dumps(SNAPSHOT, ensure_ascii=False), encoding="utf-8"
    )
    store = AccountsStore(tmp_path / "accounts.json")

    def broken_save(self, records):
        raise OSError("disk full")

    monkeypatch.setattr(AccountsStore, "save", broken_save)
    failed = migrate_host_accounts(store, config=_config(config_dir))
    assert failed.status == MIGRATION_WRITE_FAILED
    assert failed.failed is True
    assert "写入账号文件失败" in failed.error
    assert not migration_marker(store).exists()

    monkeypatch.undo()
    retried = migrate_host_accounts(store, config=_config(config_dir))
    assert retried.status == MIGRATION_COMPLETED
    assert retried.count == 2


def test_persisted_count_mismatch_is_write_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """落盘后回读数量对不上时不能写完成标记。"""

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "GameSignAccounts.json").write_text(
        json.dumps(SNAPSHOT, ensure_ascii=False), encoding="utf-8"
    )
    store = AccountsStore(tmp_path / "accounts.json")
    original_save = AccountsStore.save

    def partial_save(self, records):
        original_save(self, list(records)[:1])

    monkeypatch.setattr(AccountsStore, "save", partial_save)
    result = migrate_host_accounts(store, config=_config(config_dir))
    assert result.status == MIGRATION_WRITE_FAILED
    assert "回读不一致" in result.error
    assert not migration_marker(store).exists()
    assert not store.path.exists()
    monkeypatch.undo()
    assert migrate_host_accounts(store, config=_config(config_dir)).count == 2
    assert "device-1" not in store.path.read_text(encoding="utf-8")


def test_existing_accounts_read_failure_is_read_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AccountsStore(tmp_path / "accounts.json")

    def broken_load(self):
        raise ValueError("corrupt accounts file")

    monkeypatch.setattr(AccountsStore, "load", broken_load)
    result = migrate_host_accounts(store, config=_config(tmp_path))
    assert result.status == MIGRATION_READ_FAILED
    assert "读取已有账号文件失败" in result.error
    assert not migration_marker(store).exists()


def test_marker_write_failure_still_reports_completion_with_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """账号文件已确认落盘时，标记写失败只告警，不误报迁移失败。"""

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "GameSignAccounts.json").write_text(
        json.dumps(SNAPSHOT, ensure_ascii=False), encoding="utf-8"
    )
    store = AccountsStore(tmp_path / "accounts.json")

    class _UnwritableMarker:
        def exists(self) -> bool:
            return False

        def write_text(self, *args, **kwargs):
            raise OSError("read-only")

    monkeypatch.setattr(
        migrate_module, "migration_marker", lambda _store: _UnwritableMarker()
    )
    result = migrate_host_accounts(store, config=_config(config_dir))
    assert result.status == MIGRATION_COMPLETED
    assert result.count == 2
    assert "迁移标记写入失败" in result.error
    assert len(store.load()) == 2
