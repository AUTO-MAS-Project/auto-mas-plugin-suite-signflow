#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2024-2025 DLmaster361
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as
#   published by the Free Software Foundation, either version 3 of
#   the License, or (at your option) any later version.

#   SignFlow is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty of
#   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
#   GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with SignFlow. If not, see <https://www.gnu.org/licenses/>.

#   Contact: DLmaster_361@163.com
"""明日方舟角色绑定、练度缓存与凭据交接。"""

import asyncio
from unittest.mock import AsyncMock

import pytest
from signflow.accounts import CommunityFacade
from signflow.accounts_store import AccountRecord, AccountsStore
from signflow.arknights import ArknightsService
from signflow.protocols import skland


@pytest.fixture
def arknights(tmp_path, monkeypatch):
    store = AccountsStore(tmp_path / "accounts.json")
    store.upsert(AccountRecord(uid="one", SklandToken="old"))
    facade = CommunityFacade(store=store)
    monkeypatch.setattr(CommunityFacade, "proxy", lambda self: None)
    monkeypatch.setattr(skland, "create_skland_client", lambda **kwargs: AsyncMock())
    monkeypatch.setattr(
        skland, "get_cached_device_id", AsyncMock(return_value="device")
    )
    monkeypatch.setattr(
        skland, "prepare_skland_session_credential", AsyncMock(return_value={})
    )
    monkeypatch.setattr(
        skland,
        "refresh_skland_session_credential",
        AsyncMock(return_value={"cred": "fixture", "token": "token"}),
    )
    monkeypatch.setattr(skland, "serialize_skland_credential", lambda value: "rotated")
    monkeypatch.setattr(
        skland,
        "fetch_skland_binding_payload",
        AsyncMock(
            return_value={
                "data": {
                    "bindingList": [
                        {"uid": "123", "nickName": "A", "userId": "321"},
                        {"userId": "111"},
                        {"uid": "222", "roles": []},
                    ]
                }
            }
        ),
    )
    monkeypatch.setattr(
        skland,
        "fetch_skland_player_info",
        AsyncMock(
            return_value={
                "profile": "private",
                "chars": [
                    {
                        "charId": "char_1",
                        "level": 9,
                        "other": "private",
                        "skills": [{"id": "s", "specializeLevel": 2, "extra": 1}],
                    }
                ],
            }
        ),
    )
    return ArknightsService(facade), facade


def test_role_and_progression_only_expose_bound_game_data(arknights):
    service, facade = arknights
    facade.store.upsert(AccountRecord(uid="bad", SklandToken="invalid"))
    skland.prepare_skland_session_credential.side_effect = [
        {},
        ValueError("invalid"),
        {},
    ]
    assert asyncio.run(service.roles()) == [
        {"account_uid": "one", "game_uid": "123", "name": "A"}
    ]
    assert facade.account("one").tokens["SklandToken"] == "rotated"
    assert asyncio.run(service.progression("one", "321")) is None
    skland.fetch_skland_player_info.assert_not_awaited()
    skland.prepare_skland_session_credential.side_effect = None
    payload, when = asyncio.run(service.progression("one", "123"))
    assert payload == {
        "chars": [
            {
                "charId": "char_1",
                "level": 9,
                "skills": [{"id": "s", "specializeLevel": 2}],
                "equip": [],
            }
        ]
    }
    assert skland.fetch_skland_player_info.await_args.kwargs["uid"] == "123"
    payload.clear()
    assert asyncio.run(service.progression("one", "123"))[0]["chars"]
    skland.fetch_skland_player_info.assert_awaited_once()


def test_grouped_arknights_binding_with_empty_roles_keeps_progression(arknights):
    service, _ = arknights
    skland.fetch_skland_binding_payload.return_value = {
        "data": {
            "list": [
                {
                    "appCode": "arknights",
                    "bindingList": [{"uid": "123", "nickName": "A", "roles": []}],
                },
                {"appCode": "endfield", "bindingList": [{"uid": "456", "roles": []}]},
            ]
        }
    }

    assert asyncio.run(service.progression("one", "123", force=True))
    assert asyncio.run(service.roles()) == [
        {"account_uid": "one", "game_uid": "123", "name": "A"}
    ]
    assert asyncio.run(service.progression("one", "456")) is None


def test_manual_fallback_does_not_allow_execution_with_stale_data(arknights):
    service, facade = arknights
    snapshot = asyncio.run(service.progression("one", "123"))
    assert snapshot
    skland.fetch_skland_player_info.side_effect = ValueError("offline")
    assert (
        asyncio.run(
            service.progression("one", "123", force=True, fallback_to_cached=True)
        )
        == snapshot
    )
    assert asyncio.run(service.progression("one", "123")) == snapshot
    assert asyncio.run(service.progression("one", "123", force=True)) is None
    assert asyncio.run(service.progression("one", "123")) is None
    assert skland.fetch_skland_player_info.await_count == 3


def test_replaced_credentials_cannot_use_previous_results(arknights):
    service, facade = arknights
    assert asyncio.run(service.progression("one", "123"))

    async def replace(*args, **kwargs):
        await facade.save_credential("one", "SklandToken", "replacement")
        return {"chars": [{"charId": "late"}]}

    skland.fetch_skland_player_info.side_effect = replace
    assert (
        asyncio.run(
            service.progression("one", "123", force=True, fallback_to_cached=True)
        )
        is None
    )
    assert facade.account("one").tokens["SklandToken"] == "replacement"
    facade.delete_account("one")
    assert asyncio.run(service.progression("one", "123")) is None
    assert asyncio.run(service.roles()) == []


def test_changed_credential_during_rotation_is_never_overwritten(arknights):
    service, facade = arknights

    async def rotate(*args):
        assert skland.skland_sign_lock.locked()
        await facade.save_credential("one", "SklandToken", "new")
        return {"cred": "late", "token": "late"}

    skland.refresh_skland_session_credential.side_effect = rotate
    assert asyncio.run(service.roles()) == []
    assert facade.account("one").tokens["SklandToken"] == "new"
    skland.fetch_skland_binding_payload.assert_not_awaited()


def test_manual_fallback_does_not_renew_stale_snapshot_past_success_ttl(
    arknights, monkeypatch
) -> None:
    """一次手动回退只授权当次；成功 TTL 过后普通失败不得再返回旧练度。"""

    from signflow import arknights as module

    now = [1000.0]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    service, _ = arknights
    snapshot = asyncio.run(service.progression("one", "123"))
    assert snapshot
    skland.fetch_skland_player_info.side_effect = ValueError("offline")
    now[0] += module._SUCCESS_TTL + 1

    assert (
        asyncio.run(
            service.progression("one", "123", force=True, fallback_to_cached=True)
        )
        == snapshot
    )
    # 普通查询在失败退避期、退避结束后反复失败都只能得到 None，不续旧值。
    assert asyncio.run(service.progression("one", "123")) is None
    now[0] += module._FAILURE_TTL + 1
    assert asyncio.run(service.progression("one", "123")) is None
    now[0] += module._FAILURE_TTL + 1
    assert asyncio.run(service.progression("one", "123")) is None
    assert skland.fetch_skland_player_info.await_count == 4
