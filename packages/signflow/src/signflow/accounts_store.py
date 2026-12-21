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

"""插件自有的账号存储。

账号从宿主的 `GameSign_Accounts` 迁出后落在这里：一份带 DPAPI 加密凭据的
JSON 文件，路径固定在宿主数据目录的 `signflow/accounts.json`。这样卸载或
停用插件不会带走账号，宿主清掉 `GameSign` 配置节点也不会影响插件读取。

若任一记录损坏，备份并拒绝覆盖原件。写入先落临时文件再 `os.replace`，避免半截文件。
"""

from __future__ import annotations

import json
import os
import shutil
import threading
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Callable

from auto_mas_core import encrypted
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .config import legacy_fields

__all__ = [
    "TOKEN_FIELDS",
    "AccountRecord",
    "AccountsStore",
    "plain",
]

# 与 `providers.PROVIDERS` 的 token_field 一一对应。放在存储层是为了让账号文件
# 的字段集合稳定：平台注册表增删平台时，旧文件里多出来的字段按 `extra="ignore"`
# 丢弃，缺失的字段按空串补，不需要写迁移脚本。
TOKEN_FIELDS: tuple[str, ...] = (
    "SklandToken",
    "MiyousheToken",
    "CloudGenshinToken",
    "KuroToken",
    "TaygedoToken",
)


TOKEN_ATTRS = {
    "SklandToken": "skland_token",
    "MiyousheToken": "miyoushe_token",
    "CloudGenshinToken": "cloud_genshin_token",
    "KuroToken": "kuro_token",
    "TaygedoToken": "taygedo_token",
}


def plain(value: Any) -> str:
    """把加密字段还原成明文；已是明文或为空时原样返回。"""

    if value is None:
        return ""
    decrypt = getattr(value, "plaintext", None)
    if callable(decrypt):
        try:
            return str(decrypt() or "")
        except Exception:
            return ""
    return str(value)


class AccountRecord(BaseModel):
    """账号文件里的一条记录。

    凭据字段用宿主的 `encrypted()` 标记，序列化后是 `DPAPI:<base64>`；内存里
    是 `EncryptedValue`，经 `plain()` 取明文。账号 id 沿用宿主账号组的 uuid，
    这样迁移前后 `account_uid` 不变，抽卡存档等按 uid 索引的数据无需改动。
    """

    model_config = ConfigDict(extra="ignore", validate_default=True)

    _normalize_keys = model_validator(mode="before")(classmethod(legacy_fields))

    uid: str = ""
    name: str = "账号 1"
    enabled: bool = True
    # ISO 8601 字符串，带时区；空串等价于「从未签到」。
    last_signed_on: str = ""
    # 最近一次自动签到尝试的 ISO 8601 时间；失败时不再写入 last_signed_on，
    # 仅用它保证普通自动轮每天最多尝试一次，并让兜底区分「尝试过」与「已完成」。
    last_attempt_on: str = ""
    miyoushe_device_id: Annotated[str, encrypted()] = ""
    miyoushe_device_fp: Annotated[str, encrypted()] = ""
    # 米游币讨论区签到触发人机验证的日期（YYYY-MM-DD）。当天只记录一次并停止
    # 自动重试，等用户在官方 App 完成验证、手动清除标记后再恢复。
    coin_blocked_on: str = ""
    # 只保存用户改过的差异；缺失键按开启处理，见 `games.effective_switches`。
    game_switches: dict[str, bool] = Field(default_factory=dict)

    skland_token: Annotated[str, encrypted()] = ""
    miyoushe_token: Annotated[str, encrypted()] = ""
    cloud_genshin_token: Annotated[str, encrypted()] = ""
    kuro_token: Annotated[str, encrypted()] = ""
    taygedo_token: Annotated[str, encrypted()] = ""

    def token(self, field: str) -> str:
        """取某个凭据字段的明文；未登记字段返回空串。"""

        if field not in TOKEN_FIELDS:
            return ""
        return plain(getattr(self, TOKEN_ATTRS[field], ""))

    def with_token(self, field: str, value: str) -> "AccountRecord":
        """返回替换了某个凭据字段的新记录。

        走 `model_validate` 而不是 `model_copy(update=...)`：后者不跑校验，
        明文会绕过 `encrypted()` 的加密步骤直接落到内存里。
        """

        payload = self.model_dump()
        payload[TOKEN_ATTRS[field]] = str(value)
        return type(self).model_validate(payload)

    def signed_on(self) -> str:
        """返回最近签到日期（YYYY-MM-DD），解析失败时为空串。"""

        if not self.last_signed_on:
            return ""
        try:
            return datetime.fromisoformat(self.last_signed_on).strftime("%Y-%m-%d")
        except ValueError:
            return ""

    def with_signed_on(self, when: datetime) -> "AccountRecord":
        """返回最近签到日期换成 `when` 的新记录。"""

        payload = self.model_dump()
        payload["last_signed_on"] = when.isoformat()
        return type(self).model_validate(payload)

    def attempted_on(self) -> str:
        """返回最近一次自动签到尝试日期（YYYY-MM-DD），解析失败时为空串。"""

        if not self.last_attempt_on:
            return ""
        try:
            return datetime.fromisoformat(self.last_attempt_on).strftime("%Y-%m-%d")
        except ValueError:
            return ""

    def with_attempt_on(self, when: datetime) -> "AccountRecord":
        """返回最近尝试时间换成 `when` 的新记录。"""

        payload = self.model_dump()
        payload["last_attempt_on"] = when.isoformat()
        return type(self).model_validate(payload)


class AccountsStore:
    """账号文件的读写入口，线程内串行。"""

    __slots__ = ("_lock", "_path")

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        """账号文件路径；未显式指定时落在宿主数据目录下。"""

        if self._path is not None:
            return self._path
        from auto_mas_core.host.core import Config

        return Config.data_path / "signflow" / "accounts.json"

    def load(self) -> list[AccountRecord]:
        """读取全部账号；文件缺失时返回空列表，损坏时拒绝覆盖原件。"""

        with self._lock:
            return self._load_unlocked()

    def _load_unlocked(self) -> list[AccountRecord]:
        path = self.path
        if not path.exists():
            return []
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                if payload.get("version", 1) != 1:
                    raise ValueError
                payload = payload["accounts"]
            if not isinstance(payload, list):
                raise ValueError
            records = [AccountRecord.model_validate(item) for item in payload]
            ids = {record.uid.strip() for record in records}
            if "" in ids or len(ids) != len(records):
                raise ValueError
            return records
        except (KeyError, TypeError, ValueError):
            self._backup()
            raise ValueError("社区账号文件损坏，请检查原件或恢复备份") from None

    def save(self, records: list[AccountRecord]) -> None:
        """原子写入全部账号，保留上一份为 `.bak`。"""

        with self._lock:
            self._load_unlocked()
            self._save_unlocked(records)

    def _save_unlocked(self, records: list[AccountRecord]) -> None:
        path = self.path
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            try:
                shutil.copy2(path, path.with_name(path.name + ".bak"))
            except OSError:
                pass
        payload = {
            "version": 1,
            "accounts": [json.loads(record.model_dump_json()) for record in records],
        }
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(tmp, path)

    def _backup(self) -> None:
        """把损坏的文件挪到带时间戳的副本，保留现场便于排查。"""

        path = self.path
        if not path.exists():
            return
        stamp = path.stat().st_mtime_ns
        target = path.with_name(f"{path.name}.broken-{stamp}")
        if target.exists():
            return
        try:
            shutil.copy2(path, target)
        except OSError:
            return

    def get(self, account_uid: str) -> AccountRecord | None:
        """按 uid 取单条记录；不存在时返回 `None`。"""

        target = str(account_uid).strip()
        if not target:
            return None
        for record in self.load():
            if record.uid == target:
                return record
        return None

    def _mutate(self, change: Callable[[list[AccountRecord]], bool]) -> bool:
        """在同一把锁内完成「读 - 改 - 写」，避免并发写丢更新。

        `load()` 与 `save()` 各自加锁，拼起来并不是原子操作：签到期间刷新凭据、
        UI 同时改账号时会互相覆盖。这里改成整段持锁，`change` 返回是否要落盘。
        """

        with self._lock:
            records = self._load_unlocked()
            if not change(records):
                return False
            self._save_unlocked(records)
            return True

    def upsert(self, record: AccountRecord) -> None:
        """按 uid 覆盖或追加一条记录。"""

        def apply(records: list[AccountRecord]) -> bool:
            for index, existing in enumerate(records):
                if existing.uid == record.uid:
                    records[index] = record
                    break
            else:
                records.append(record)
            return True

        self._mutate(apply)

    def remove(self, account_uid: str) -> bool:
        """删除一条记录；删到了返回 `True`。"""

        def apply(records: list[AccountRecord]) -> bool:
            remaining = [item for item in records if item.uid != account_uid]
            if len(remaining) == len(records):
                return False
            records[:] = remaining
            return True

        return self._mutate(apply)

    def update_token(
        self,
        account_uid: str,
        field: str,
        value: str,
        *,
        expected: str | None = None,
    ) -> str:
        """按账号与字段写回凭据，返回 `saved` / `unchanged` / `conflict` / `missing`。

        `expected` 给定时做比较写入：只有当前值仍是这次刷新开始时读到的旧值才落盘。
        刷新等待上游响应期间，用户可能在账号页改掉或清空同一字段；先读后写的比较
        必须与落盘在同一把锁内完成，否则迟到的刷新结果会盖掉用户刚保存的新值。
        """

        outcome = {"result": "missing"}

        def apply(records: list[AccountRecord]) -> bool:
            for index, record in enumerate(records):
                if record.uid != account_uid:
                    continue
                current = record.token(field)
                if expected is not None and current != expected:
                    outcome["result"] = "conflict"
                    return False
                if current == value:
                    outcome["result"] = "unchanged"
                    return False
                records[index] = record.with_token(field, value)
                outcome["result"] = "saved"
                return True
            return False

        self._mutate(apply)
        return str(outcome["result"])

    def update_coin_blocked(self, account_uid: str, when: str) -> str:
        """原子更新账号的米游币熔断日期，返回 `saved` / `unchanged` / `missing`。

        签到期间其他平台可能同时刷新凭据；和 `update_token` 一样，读取、修改与
        落盘必须在同一把锁内完成，否则会把并发写回的新凭据覆盖回旧值。
        """

        target = str(account_uid).strip()
        normalized = str(when or "").strip()[:10]
        outcome = {"result": "missing"}

        def apply(records: list[AccountRecord]) -> bool:
            for index, record in enumerate(records):
                if record.uid != target:
                    continue
                if record.coin_blocked_on == normalized:
                    outcome["result"] = "unchanged"
                    return False
                payload = record.model_dump()
                payload["coin_blocked_on"] = normalized
                records[index] = type(record).model_validate(payload)
                outcome["result"] = "saved"
                return True
            return False

        self._mutate(apply)
        return str(outcome["result"])
