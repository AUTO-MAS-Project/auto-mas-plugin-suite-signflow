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

"""SignFlow 配置交接与跨插件服务的关键行为。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from auto_mas_core.notify import Notify
from signflow.accounts import CommunityFacade, CredentialConflict
from signflow.accounts_store import AccountRecord, AccountsStore
from signflow.config import SignFlowConfig
from signflow.schedule import SignScheduler
from signflow_notes import collector
from signflow_token import acquire


def test_preserve_legacy_fields_and_write_only_snake_case():
    cfg = SignFlowConfig.build(
        payload={
            "Sign": {
                "Enabled": True,
                "enabled": False,
                "Time": "12:30",
                "RunOnStartup": False,
            },
            "Handoff": {"SwitchesApplied": True},
        }
    )
    asyncio.run(cfg.activate())
    saved = cfg.model_dump(mode="json", context={"audience": "persist"})
    assert cfg.sign.time == "12:30"
    assert saved["sign"]["enabled"] is False
    assert saved["sign"]["run_on_startup"] is False
    assert "Sign" not in saved and "Time" not in saved["sign"]
    assert SignFlowConfig.model_validate(saved).handoff.switches_applied


def test_late_qr_response_does_not_overwrite_new_token(tmp_path, monkeypatch):
    store = AccountsStore(tmp_path / "accounts.json")
    store.upsert(AccountRecord(uid="one", SklandToken="old"))
    facade = CommunityFacade(store=store)

    async def exchange(*args, **kwargs):
        await facade.save_credential("one", "SklandToken", "new")
        return "late"

    skland = SimpleNamespace(
        finalize_skland_qr_login=exchange, validate_skland_credential=lambda _: None
    )
    monkeypatch.setattr(acquire, "_community", lambda: facade)
    monkeypatch.setattr(
        acquire, "_capabilities", lambda: SimpleNamespace(skland=skland)
    )
    with pytest.raises(CredentialConflict):
        asyncio.run(acquire.AcquireFacade().save_qr("one", "skland", "fixture"))
    assert store.get("one").token("SklandToken") == "new"


def test_notes_cannot_write_back_rotated_credentials(tmp_path, monkeypatch):
    store = AccountsStore(tmp_path / "accounts.json")
    store.upsert(AccountRecord(uid="one", SklandToken="old"))
    before = store.path.read_bytes()
    facade = CommunityFacade(store=store)
    monkeypatch.setattr(collector, "_community", lambda: facade)
    calls = []

    async def discover(provider, **kwargs):
        calls.append(provider.platform)
        if provider.on_credential_update:
            await provider.on_credential_update("rotated")
        return SimpleNamespace(
            activity_capability=SimpleNamespace(status="ready"), roles=()
        )

    monkeypatch.setattr(collector.CommunityActivityProvider, "discover_roles", discover)
    asyncio.run(collector.ActivityCollector().collect())
    assert calls == ["森空岛"]
    assert store.path.read_bytes() == before


def test_notify_includes_system_channel(monkeypatch):
    send = AsyncMock()
    monkeypatch.setattr(Notify, "send_global", send)
    asyncio.run(SignScheduler(SimpleNamespace())._notify([{"status": "成功"}]))
    assert send.await_args.kwargs["include_system"] is True
