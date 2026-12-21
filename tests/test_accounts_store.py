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

"""账号文件与宿主账号迁移的单元测试。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from signflow.accounts import CommunityFacade
from signflow.accounts_store import AccountRecord, AccountsStore
from signflow.migrate import migrate_host_accounts, migration_marker

UTC8 = timezone(timedelta(hours=8))


def _record(uid: str = "acc-1", token: str = "skland-token") -> AccountRecord:
    return AccountRecord(uid=uid, name="主账号", SklandToken=token)


def test_store_roundtrip_encrypts_tokens(tmp_path):
    store = AccountsStore(tmp_path / "accounts.json")
    store.save([_record()])

    raw = (tmp_path / "accounts.json").read_text(encoding="utf-8")
    assert "skland-token" not in raw
    assert "DPAPI:" in raw

    loaded = store.load()
    assert [item.uid for item in loaded] == ["acc-1"]
    assert loaded[0].token("SklandToken") == "skland-token"
    assert loaded[0].token("KuroToken") == ""


def test_store_refuses_to_overwrite_partial_corruption(tmp_path):
    path = tmp_path / "accounts.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "accounts": [
                    {"uid": "good", "name": "A", "SklandToken": "plain"},
                    {"uid": "", "name": "无 id"},
                    "not-a-dict",
                ],
            }
        ),
        encoding="utf-8",
    )

    before = path.read_bytes()
    with pytest.raises(ValueError, match="损坏"):
        AccountsStore(path).upsert(_record())
    assert path.read_bytes() == before


def test_store_backs_up_corrupt_file(tmp_path):
    path = tmp_path / "accounts.json"
    path.write_text("{ broken", encoding="utf-8")

    with pytest.raises(ValueError, match="损坏"):
        AccountsStore(path).load()
    backups = list(tmp_path.glob("accounts.json.broken-*"))
    assert len(backups) == 1


def test_store_upsert_and_remove(tmp_path):
    store = AccountsStore(tmp_path / "accounts.json")
    store.save([_record("a"), _record("b")])

    store.upsert(_record("a", token="new"))
    assert store.get("a").token("SklandToken") == "new"

    assert store.remove("b") is True
    assert store.remove("b") is False
    assert [item.uid for item in store.load()] == ["a"]


def test_store_writes_backup_before_replacing(tmp_path):
    path = tmp_path / "accounts.json"
    store = AccountsStore(path)
    store.save([_record("a", token="old")])
    store.save([_record("a", token="new")])

    backup = path.with_name(path.name + ".bak")
    assert backup.exists()
    assert "old" not in backup.read_text(encoding="utf-8")


class _FakeGroup:
    def __init__(self) -> None:
        self.Name = "宿主账号"
        self.Enabled = True
        self.LastSignDate = datetime(2026, 12, 1, 8, 0, tzinfo=UTC8)
        self.SklandToken = "host-skland"
        self.MiyousheToken = ""
        self.CloudGenshinToken = ""
        self.KuroToken = "host-kuro"
        self.TaygedoToken = ""
        self.MiyousheDeviceId = "device-id"
        self.MiyousheDeviceFp = "device-fp"


class _FakeCollection:
    def __init__(self) -> None:
        self._items = [("host-uid", SimpleNamespace(GameSignAccount=_FakeGroup()))]

    def items(self):
        return list(self._items)


def _config() -> SimpleNamespace:
    return SimpleNamespace(
        ToolsConfig=SimpleNamespace(GameSign_Accounts=_FakeCollection())
    )


def test_migrate_copies_host_accounts(tmp_path):
    store = AccountsStore(tmp_path / "accounts.json")

    result = migrate_host_accounts(store, config=_config())
    assert result.count == 1

    record = store.get("host-uid")
    assert record is not None
    assert record.name == "宿主账号"
    assert record.token("SklandToken") == "host-skland"
    assert record.token("KuroToken") == "host-kuro"
    assert record.signed_on() == "2026-12-01"
    assert migration_marker(store).exists()


def test_migrate_is_idempotent_and_respects_user_deletes(tmp_path):
    store = AccountsStore(tmp_path / "accounts.json")
    migrate_host_accounts(store, config=_config())

    store.remove("host-uid")
    assert migrate_host_accounts(store, config=_config()).count == 0
    assert store.load() == []


def test_migrate_skips_when_store_already_has_accounts(tmp_path):
    store = AccountsStore(tmp_path / "accounts.json")
    store.save([_record("local")])

    assert migrate_host_accounts(store, config=_config()).count == 0
    assert [item.uid for item in store.load()] == ["local"]


def test_facade_projects_store_and_tracks_revision(tmp_path):
    store = AccountsStore(tmp_path / "accounts.json")
    facade = CommunityFacade(store=store)
    store.save([_record()])

    account = facade.account("acc-1")
    assert account is not None
    assert account.name == "主账号"
    assert account.tokens["SklandToken"] == "skland-token"
    assert account.last_signed_on == ""

    before = facade.revision()
    import asyncio

    asyncio.run(facade.save_credential("acc-1", "SklandToken", "rotated"))
    assert facade.revision() == before + 1
    assert facade.account("acc-1").tokens["SklandToken"] == "rotated"

    asyncio.run(facade.mark_signed("acc-1"))
    assert facade.account("acc-1").last_signed_on == datetime.now(tz=UTC8).strftime(
        "%Y-%m-%d"
    )


def test_facade_save_credential_unknown_account_raises(tmp_path):
    facade = CommunityFacade(store=AccountsStore(tmp_path / "accounts.json"))

    with pytest.raises(ValueError, match="账号不存在"):
        import asyncio

        asyncio.run(facade.save_credential("missing", "SklandToken", "x"))


def test_facade_create_update_delete(tmp_path):
    """账号增删改都落盘，路径与代数同步变化。"""

    store = AccountsStore(tmp_path / "accounts.json")
    facade = CommunityFacade(store=store)

    created = facade.create_account("小号")
    assert created.name == "小号"
    assert created.uid and store.get(created.uid) is not None

    updated = facade.update_account(
        created.uid,
        name="大号",
        enabled=False,
        tokens={"KuroToken": "kuro-token"},
        device_id="dev",
    )
    assert updated.name == "大号"
    assert updated.enabled is False
    assert updated.tokens["KuroToken"] == "kuro-token"
    assert updated.device_id == "dev"
    assert store.get(created.uid).token("KuroToken") == "kuro-token"

    assert facade.delete_account(created.uid) is True
    assert store.load() == []


def test_facade_update_rejects_unknown_token_field(tmp_path):
    """凭据字段名拼错时要报错，不能假装保存成功。"""

    facade = CommunityFacade(store=AccountsStore(tmp_path / "accounts.json"))
    account = facade.create_account()

    with pytest.raises(ValueError, match="未知凭据字段"):
        facade.update_account(account.uid, tokens={"NotAToken": "x"})


def test_facade_updates_game_switches_and_keeps_defaults(tmp_path):
    """游戏开关按差异落盘；没提交的键继续沿用原值，未知键直接报错。"""

    store = AccountsStore(tmp_path / "accounts.json")
    facade = CommunityFacade(store=store)
    account = facade.create_account("主号")

    assert account.game_switches["miyoushe:hk4e_cn"] is True

    updated = facade.update_account(account.uid, games={"miyoushe:nap_cn": False})
    assert updated.game_switches["miyoushe:nap_cn"] is False
    assert updated.game_switches["miyoushe:hk4e_cn"] is True
    assert store.get(account.uid).game_switches == {"miyoushe:nap_cn": False}

    facade.update_account(account.uid, games={"kuro:3": False})
    assert store.get(account.uid).game_switches == {
        "miyoushe:nap_cn": False,
        "kuro:3": False,
    }

    # 前端保存的是完整映射；重新打开一个游戏时应从差异里移除，而不是留下 True。
    updated = facade.update_account(account.uid, games={"miyoushe:nap_cn": True})
    assert updated.game_switches["miyoushe:nap_cn"] is True
    assert store.get(account.uid).game_switches == {"kuro:3": False}

    with pytest.raises(ValueError, match="未知签到游戏"):
        facade.update_account(account.uid, games={"miyoushe:not-a-game": False})


def test_store_upsert_is_atomic_under_concurrency(tmp_path):
    """并发写入不能互相覆盖：读-改-写必须整段持锁。

    旧实现 `load()` 与 `save()` 各自加锁，两个线程交错时会用旧快照覆盖对方刚写
    的账号。签到期间刷新凭据与 UI 改账号正是这种并发场景。
    """

    from concurrent.futures import ThreadPoolExecutor

    store = AccountsStore(tmp_path / "accounts.json")

    def write(index: int) -> None:
        store.upsert(_record(f"acc-{index:02d}"))

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(write, range(24)))

    assert {record.uid for record in store.load()} == {
        f"acc-{index:02d}" for index in range(24)
    }


def test_update_token_skips_stale_refresh_result(tmp_path):
    """比较写入：凭据在刷新期间被改过时拒绝写回，并保留用户的新值。"""

    store = AccountsStore(tmp_path / "accounts.json")
    store.save([_record(uid="acc-1", token="old")])

    assert (
        store.update_token("acc-1", "SklandToken", "rotated", expected="old") == "saved"
    )
    assert store.load()[0].token("SklandToken") == "rotated"

    assert (
        store.update_token("acc-1", "SklandToken", "stale", expected="old")
        == "conflict"
    )
    assert store.load()[0].token("SklandToken") == "rotated"

    assert store.update_token("acc-1", "SklandToken", "rotated") == "unchanged"
    assert store.update_token("missing", "SklandToken", "x") == "missing"


def test_save_credential_raises_conflict_when_value_changed(tmp_path):
    """门面层把存储冲突翻译成明确的异常，调用方据此如实报告。"""

    import asyncio

    from signflow.accounts import CredentialConflict

    facade = CommunityFacade(AccountsStore(tmp_path / "accounts.json"))
    account = facade.create_account("主号")
    facade.update_account(account.uid, tokens={"SklandToken": "user-new"})

    with pytest.raises(CredentialConflict):
        asyncio.run(
            facade.save_credential(
                account.uid, "SklandToken", "new", expected="refresh-started-with"
            )
        )

    assert facade.account(account.uid).tokens["SklandToken"] == "user-new"
