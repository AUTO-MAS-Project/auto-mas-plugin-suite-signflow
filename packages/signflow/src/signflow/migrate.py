#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2024-2025 DLmaster361
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as published by
#   the Free Software Foundation, either version 3 of the License, or
#   (at your option) any later version.

#   SignFlow is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty of
#   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
#   GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with SignFlow. If not, see <https://www.gnu.org/licenses/>.

#   Contact: DLmaster_361@163.com

"""把宿主遗留的社区账号搬到插件账号文件。

两条来源都要认：一是宿主配置里的 `GameSign_Accounts` 集合（旧版宿主），二是
宿主配置目录下的 `game_sign_accounts.yaml` / `GameSignAccounts.json` 快照（新版
宿主删掉账号节点后，旧用户的数据只剩这两个文件）。只做一次性搬运：迁完写
`.migrated` 标记，之后即使用户在插件里删空账号，也不会把旧账号搬回来。

迁移结果明确区分「跳过 / 无来源 / 读取失败 / 写入失败 / 完成」：读取或落盘失败
时不写完成标记并返回可诊断摘要，下次启用会重新尝试，不会把失败静默成「没有旧账号」。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .accounts_store import TOKEN_FIELDS, AccountRecord, AccountsStore, plain

__all__ = [
    "MIGRATION_COMPLETED",
    "MIGRATION_NO_SOURCE",
    "MIGRATION_READ_FAILED",
    "MIGRATION_SKIPPED",
    "MIGRATION_WRITE_FAILED",
    "MigrationResult",
    "migrate_host_accounts",
    "migration_marker",
]

MIGRATION_MARKER = "accounts.migrated"
LEGACY_ACCOUNT_FILES = ("game_sign_accounts.yaml", "GameSignAccounts.json")

MIGRATION_SKIPPED = "skipped"
MIGRATION_NO_SOURCE = "no-source"
MIGRATION_READ_FAILED = "read-failed"
MIGRATION_WRITE_FAILED = "write-failed"
MIGRATION_COMPLETED = "completed"


@dataclass(frozen=True)
class MigrationResult:
    """一次迁移的结果；`error` 只在失败或需要告警时携带摘要，不含凭据。"""

    status: str
    count: int = 0
    error: str = ""

    @property
    def failed(self) -> bool:
        return self.status in (MIGRATION_READ_FAILED, MIGRATION_WRITE_FAILED)


def migration_marker(store: AccountsStore) -> Path:
    """返回迁移标记文件路径，与账号文件同目录。"""

    return store.path.with_name(MIGRATION_MARKER)


def _isoformat(value: object) -> str:
    """把宿主 `LastSignDate` 转成 ISO 字符串，转不了就留空。"""

    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        return value.strip()
    return ""


def _read_accounts(config: object) -> tuple[list[AccountRecord], str]:
    """把宿主账号组投影成插件记录；读取失败时返回错误摘要。"""

    tools = getattr(config, "ToolsConfig", None)
    collection = getattr(tools, "GameSign_Accounts", None)
    if collection is None:
        return [], ""

    try:
        items = list(collection.items())
    except Exception as error:
        return [], f"读取宿主账号集合失败: {type(error).__name__}"

    records: list[AccountRecord] = []
    for raw_uid, entry in items:
        group = getattr(entry, "GameSignAccount", None)
        if group is None:
            continue
        record = AccountRecord(
            uid=str(raw_uid),
            name=str(getattr(group, "Name", "") or "账号 1"),
            enabled=bool(getattr(group, "Enabled", True)),
            last_signed_on=_isoformat(getattr(group, "LastSignDate", None)),
            miyoushe_device_id=plain(getattr(group, "MiyousheDeviceId", "")),
            miyoushe_device_fp=plain(getattr(group, "MiyousheDeviceFp", "")),
        )
        for field in TOKEN_FIELDS:
            record = record.with_token(field, plain(getattr(group, field, "")))
        records.append(record)
    return records, ""


def _read_legacy_file(config: object) -> tuple[list[AccountRecord], str]:
    """读宿主配置目录里的账号快照；文件不存在视为无来源，损坏时返回错误摘要。"""

    config_path = getattr(config, "config_path", None)
    if config_path is None:
        return [], ""
    root = Path(config_path)
    read_error = ""
    for name in LEGACY_ACCOUNT_FILES:
        path = root / name
        if not path.exists():
            continue
        try:
            text = path.read_text(encoding="utf-8")
            if path.suffix == ".json":
                payload: Any = json.loads(text)
            else:
                import yaml

                payload = yaml.safe_load(text)
        except Exception as error:
            read_error = f"旧账号快照 {name} 读取失败: {type(error).__name__}"
            continue
        if not isinstance(payload, dict):
            read_error = f"旧账号快照 {name} 内容无效"
            continue
        records = _records_from_payload(payload)
        if records:
            return records, ""
    return [], read_error


def _records_from_payload(payload: Any) -> list[AccountRecord]:
    """把 `{uid: {"GameSignAccount": {...}}}` 快照投影成插件记录。"""

    if not isinstance(payload, dict):
        return []
    source = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    records: list[AccountRecord] = []
    for raw_uid, entry in source.items():
        group = entry.get("GameSignAccount") if isinstance(entry, dict) else None
        if not isinstance(group, dict):
            continue
        record = AccountRecord(
            uid=str(raw_uid),
            name=str(group.get("Name") or "账号 1"),
            enabled=bool(group.get("Enabled", True)),
            last_signed_on=_isoformat(group.get("LastSignDate")),
            miyoushe_device_id=str(group.get("MiyousheDeviceId") or ""),
            miyoushe_device_fp=str(group.get("MiyousheDeviceFp") or ""),
        )
        for field in TOKEN_FIELDS:
            record = record.with_token(field, str(group.get(field) or ""))
        records.append(record)
    return records


def migrate_host_accounts(
    store: AccountsStore, *, config: object | None = None
) -> MigrationResult:
    """执行一次迁移，返回明确状态与搬过来的账号数。

    已有迁移标记或账号文件非空时不动任何数据；宿主既没有账号集合也没有可用
    旧快照时返回无来源，避免在纯新装环境下写空文件。落盘后回读核对数量，
    确认写入成功才写完成标记；标记写失败只告警，账号文件非空本身也是幂等条件。
    """

    marker = migration_marker(store)
    if marker.exists():
        return MigrationResult(MIGRATION_SKIPPED)
    try:
        existing = store.load()
    except Exception as error:
        return MigrationResult(
            MIGRATION_READ_FAILED,
            0,
            f"读取已有账号文件失败: {type(error).__name__}",
        )
    if existing:
        return MigrationResult(MIGRATION_SKIPPED)

    if config is None:
        from auto_mas_core.host.core import Config

        config = Config

    records, read_error = _read_accounts(config)
    if not records:
        legacy_records, legacy_error = _read_legacy_file(config)
        if legacy_records:
            records, read_error = legacy_records, ""
        else:
            read_error = read_error or legacy_error
    if not records:
        if read_error:
            return MigrationResult(MIGRATION_READ_FAILED, 0, read_error)
        return MigrationResult(MIGRATION_NO_SOURCE)

    try:
        store.save(records)
    except Exception as error:
        return MigrationResult(
            MIGRATION_WRITE_FAILED,
            0,
            f"写入账号文件失败: {type(error).__name__}",
        )
    try:
        persisted = store.load()
    except Exception as error:
        return MigrationResult(
            MIGRATION_WRITE_FAILED,
            0,
            f"账号文件回读失败: {type(error).__name__}",
        )
    if len(persisted) < len(records):
        return MigrationResult(
            MIGRATION_WRITE_FAILED,
            0,
            f"账号落盘数量不一致（期望 {len(records)}，实际 {len(persisted)}）",
        )

    marker_warning = ""
    try:
        marker.write_text(
            datetime.now().isoformat(timespec="seconds"), encoding="utf-8"
        )
    except OSError as error:
        # 账号文件非空本身也是幂等条件，标记写失败只告警：下次启用会按账号文件跳过。
        marker_warning = f"迁移标记写入失败: {type(error).__name__}"
    return MigrationResult(MIGRATION_COMPLETED, len(records), marker_warning)
