#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as
#   published by the Free Software Foundation, either version 3 of the
#   License, or (at your option) any later version.

"""森空岛续期端点、即时凭据回写与部分成功检查点。"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from unittest.mock import AsyncMock

import httpx
from signflow.protocols import skland


def _credential(*, oauth: str = "", token: str = "old-token") -> str:
    payload = {"token": token, "cred": "cred-1", "userId": "user-1"}
    if oauth:
        payload["oauthToken"] = oauth
    return skland.serialize_skland_credential(payload)


def _binding_payload() -> dict[str, object]:
    return {
        "code": 0,
        "data": {
            "list": [
                {
                    "appCode": "arknights",
                    "bindingList": [
                        {
                            "uid": "123",
                            "nickName": "A",
                            "gameId": "1001",
                            "channelName": "官服",
                        }
                    ],
                },
                {
                    "appCode": "endfield",
                    "bindingList": [
                        {
                            "uid": "e1",
                            "gameName": "终末地",
                            "channelName": "官服",
                            "roles": [
                                {
                                    "roleId": "r1",
                                    "serverId": "s1",
                                    "nickname": "E",
                                }
                            ],
                        }
                    ],
                },
            ]
        },
    }


def _install(monkeypatch: Any, handler: Any) -> httpx.AsyncClient:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False)
    monkeypatch.setattr(skland, "_create_skland_client", lambda *a, **k: client)
    monkeypatch.setattr(
        skland, "get_cached_device_id", AsyncMock(return_value="device")
    )
    monkeypatch.setattr(skland, "_sync_skland_time", AsyncMock())
    monkeypatch.setattr(skland, "_update_skland_time", lambda *a, **k: None)
    monkeypatch.setattr(skland, "SKLAND_SIGN_INTERVAL", 0)
    return client


def test_expired_binding_refreshes_cred_only_and_persists_before_next_timeout(
    monkeypatch: Any,
) -> None:
    """绑定接口 401 只用 cred 无签名续期；后续查询超时也不丢新凭据。"""

    requests: list[httpx.Request] = []
    binding_count = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal binding_count
        requests.append(request)
        if request.url.path == "/api/v1/auth/refresh":
            return httpx.Response(200, json={"code": 0, "data": {"token": "new-token"}})
        if request.url.path == "/api/v1/game/player/binding":
            binding_count += 1
            if binding_count == 1:
                return httpx.Response(401, json={"code": 401, "message": "未登录"})
            raise httpx.ReadTimeout("second binding timeout")
        raise AssertionError(f"unexpected request {request.method} {request.url}")

    _install(monkeypatch, handler)
    updates: list[str] = []

    async def on_update(raw: str) -> None:
        updates.append(raw)

    result = asyncio.run(
        skland.skland_sign_in(
            _credential(oauth="oauth-1"),
            app_code="arknights",
            on_credential_update=on_update,
        )
    )

    refresh_requests = [
        request for request in requests if request.url.path == "/api/v1/auth/refresh"
    ]
    assert len(refresh_requests) == 1
    refresh = refresh_requests[0]
    assert refresh.method == "GET"
    assert str(refresh.url) == "https://zonai.skland.com/api/v1/auth/refresh"
    assert refresh.headers["cred"] == "cred-1"
    assert "token" not in refresh.headers
    assert "sign" not in refresh.headers
    assert "timestamp" not in refresh.headers
    # 第二次绑定查询已经超时，但新凭据在续期成功时已经即时写穿。
    assert len(updates) == 1
    assert skland.parse_skland_credential(updates[0])["token"] == "new-token"
    assert result["arknights"]["成功"] == []
    assert result["arknights"]["失败"]


def test_all_mode_retries_only_interrupted_game_and_keeps_arknights_reward(
    monkeypatch: Any,
) -> None:
    """方舟成功后终末地 401：续期只重跑终末地，方舟奖励不丢失不重复。"""

    counts = {"refresh": 0, "ar_get": 0, "ar_post": 0, "ef_post": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/auth/refresh":
            counts["refresh"] += 1
            return httpx.Response(200, json={"code": 0, "data": {"token": "new-token"}})
        if path == "/api/v1/game/player/binding":
            return httpx.Response(200, json=_binding_payload())
        if path == "/api/v1/game/attendance" and request.method == "GET":
            counts["ar_get"] += 1
            return httpx.Response(200, json={"code": 0, "data": {"records": []}})
        if path == "/api/v1/game/attendance":
            counts["ar_post"] += 1
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "awards": [{"resource": {"name": "合成玉"}, "count": 100}]
                    },
                },
            )
        if path == "/web/v1/game/endfield/attendance":
            counts["ef_post"] += 1
            if counts["ef_post"] == 1:
                return httpx.Response(401, json={"code": 401, "message": "未登录"})
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "awardIds": [{"id": "a1"}],
                        "resourceInfoMap": {"a1": {"name": "玉", "count": 3}},
                    },
                },
            )
        raise AssertionError(f"unexpected request {request.method} {request.url}")

    _install(monkeypatch, handler)
    updates: list[str] = []
    result = asyncio.run(
        skland.skland_sign_in(
            _credential(oauth="oauth-1"),
            app_code="all",
            on_credential_update=lambda raw: _collect_update(updates, raw),
        )
    )

    assert counts == {"refresh": 1, "ar_get": 1, "ar_post": 1, "ef_post": 2}
    assert result["arknights"]["成功"] == ["A/A(123)"]
    assert result["arknights"]["奖励"]["A/A(123)"] == "合成玉×100"
    assert result["endfield"]["成功"] == ["E/E(r1)"]
    assert result["endfield"]["奖励"]["E/E(r1)"] == "玉×3"
    assert len(updates) == 1
    assert skland.parse_skland_credential(updates[0])["token"] == "new-token"


async def _collect_update(updates: list[str], raw: str) -> None:
    updates.append(raw)


def test_role_level_auth_failure_retries_only_failed_role(monkeypatch: Any) -> None:
    """同一游戏 A 角色成功后 B 角色 401：续期只重试 B，A 的奖励仍在。"""

    binding = {
        "code": 0,
        "data": {
            "list": [
                {
                    "appCode": "arknights",
                    "bindingList": [
                        {
                            "uid": "123",
                            "nickName": "A",
                            "gameId": "1001",
                            "channelName": "官服",
                        },
                        {
                            "uid": "456",
                            "nickName": "B",
                            "gameId": "1002",
                            "channelName": "官服",
                        },
                    ],
                }
            ]
        },
    }
    counts = {"refresh": 0, "a_post": 0, "b_post": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/auth/refresh":
            counts["refresh"] += 1
            return httpx.Response(200, json={"code": 0, "data": {"token": "new-token"}})
        if path == "/api/v1/game/player/binding":
            return httpx.Response(200, json=binding)
        if path == "/api/v1/game/attendance" and request.method == "GET":
            return httpx.Response(200, json={"code": 0, "data": {"records": []}})
        if path == "/api/v1/game/attendance":
            body = json.loads(request.content)
            if body["uid"] == "123":
                counts["a_post"] += 1
                reward = "A奖励"
            else:
                counts["b_post"] += 1
                if counts["b_post"] == 1:
                    return httpx.Response(401, json={"code": 401, "message": "未登录"})
                reward = "B奖励"
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {"awards": [{"resource": {"name": reward}, "count": 1}]},
                },
            )
        raise AssertionError(f"unexpected request {request.method} {request.url}")

    _install(monkeypatch, handler)

    result = asyncio.run(
        skland.skland_sign_in(_credential(oauth="oauth-1"), app_code="arknights")
    )

    assert counts == {"refresh": 1, "a_post": 1, "b_post": 2}
    assert result["arknights"]["成功"] == ["A/A(123)", "B/B(456)"]
    assert result["arknights"]["奖励"] == {
        "A/A(123)": "A奖励×1",
        "B/B(456)": "B奖励×1",
    }


def test_refresh_failure_keeps_partial_success_and_readable_relogin_reason(
    monkeypatch: Any,
) -> None:
    """cred-only 续期失败且无 OAuth 时保留已成功角色并提示重新登录。"""

    binding = {
        "code": 0,
        "data": {
            "list": [
                {
                    "appCode": "arknights",
                    "bindingList": [
                        {
                            "uid": "123",
                            "nickName": "A",
                            "gameId": "1001",
                            "channelName": "官服",
                        },
                        {
                            "uid": "456",
                            "nickName": "B",
                            "gameId": "1002",
                            "channelName": "官服",
                        },
                    ],
                }
            ]
        },
    }

    async def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/auth/refresh":
            return httpx.Response(404, text="not found")
        if path == "/api/v1/game/player/binding":
            return httpx.Response(200, json=binding)
        if path == "/api/v1/game/attendance" and request.method == "GET":
            return httpx.Response(200, json={"code": 0, "data": {"records": []}})
        if path == "/api/v1/game/attendance":
            if json.loads(request.content)["uid"] == "123":
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {
                            "awards": [{"resource": {"name": "合成玉"}, "count": 100}]
                        },
                    },
                )
            return httpx.Response(401, json={"code": 401, "message": "未登录"})
        raise AssertionError(f"unexpected request {request.method} {request.url}")

    _install(monkeypatch, handler)

    result = asyncio.run(
        skland.skland_sign_in(
            _credential(token="old-token"),
            app_code="arknights",
        )
    )

    assert result["arknights"]["成功"] == ["A/A(123)"]
    assert result["arknights"]["奖励"] == {"A/A(123)": "合成玉×100"}
    assert result["arknights"]["失败"] == ["B/B(456)"]
    failure_text = result["arknights"]["失败原因"]["B/B(456)"]
    assert "重新登录" in failure_text


def test_endfield_binding_reorder_does_not_repost_completed_role(
    monkeypatch: Any,
) -> None:
    """续期后绑定列表重排，已完成角色仍按稳定身份跳过，不重复 POST。"""

    binding_round = 0
    counts = {"A": 0, "B": 0, "refresh": 0}

    def binding(a_first: bool) -> dict[str, object]:
        roles = [
            {"roleId": "role-a", "serverId": "s1", "nickname": "A"},
            {"roleId": "role-b", "serverId": "s1", "nickname": "B"},
        ]
        if not a_first:
            roles.reverse()
        return {
            "code": 0,
            "data": {
                "list": [
                    {
                        "appCode": "endfield",
                        "bindingList": [
                            {
                                "uid": "e1",
                                "gameName": "终末地",
                                "channelName": "官服",
                                "roles": roles,
                            }
                        ],
                    }
                ]
            },
        }

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal binding_round
        if request.url.path == "/api/v1/auth/refresh":
            counts["refresh"] += 1
            return httpx.Response(200, json={"code": 0, "data": {"token": "new"}})
        if request.url.path == "/api/v1/game/player/binding":
            binding_round += 1
            return httpx.Response(200, json=binding(binding_round == 1))
        if request.url.path == "/web/v1/game/endfield/attendance":
            role_id = request.headers["sk-game-role"].split("_")[1]
            name = "A" if role_id == "role-a" else "B"
            counts[name] += 1
            if name == "B" and counts[name] == 1:
                return httpx.Response(401, json={"code": 401, "message": "未登录"})
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "awardIds": [{"id": "x"}],
                        "resourceInfoMap": {"x": {"name": name, "count": 1}},
                    },
                },
            )
        raise AssertionError(f"unexpected {request.method} {request.url}")

    _install(monkeypatch, handler)
    result = asyncio.run(
        skland.skland_sign_in(_credential(oauth="oauth-1"), app_code="endfield")
    )

    assert counts == {"A": 1, "B": 2, "refresh": 1}
    game = result["endfield"]
    assert game["成功"] == ["A/A(role-a)", "B/B(role-b)"]
    assert game["重复"] == []
    assert game["总计"] == 2


def test_endfield_role_disappearing_after_refresh_is_not_silently_dropped(
    monkeypatch: Any,
) -> None:
    """未完成角色在续期后的绑定列表消失，也必须留下失败而不是假成功。"""

    binding_round = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal binding_round
        if request.url.path == "/api/v1/auth/refresh":
            return httpx.Response(200, json={"code": 0, "data": {"token": "new"}})
        if request.url.path == "/api/v1/game/player/binding":
            binding_round += 1
            roles = [
                {"roleId": "role-a", "serverId": "s1", "nickname": "A"},
            ]
            if binding_round == 1:
                roles.append({"roleId": "role-b", "serverId": "s1", "nickname": "B"})
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "list": [
                            {
                                "appCode": "endfield",
                                "bindingList": [
                                    {
                                        "uid": "e1",
                                        "gameName": "终末地",
                                        "channelName": "官服",
                                        "roles": roles,
                                    }
                                ],
                            }
                        ]
                    },
                },
            )
        if request.url.path == "/web/v1/game/endfield/attendance":
            role_id = request.headers["sk-game-role"].split("_")[1]
            if role_id == "role-b":
                return httpx.Response(401, json={"code": 401, "message": "未登录"})
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "awardIds": [{"id": "x"}],
                        "resourceInfoMap": {"x": {"name": "A奖励", "count": 1}},
                    },
                },
            )
        raise AssertionError(f"unexpected {request.method} {request.url}")

    _install(monkeypatch, handler)
    result = asyncio.run(
        skland.skland_sign_in(_credential(oauth="oauth-1"), app_code="endfield")
    )

    game = result["endfield"]
    assert game["总计"] == 2
    assert game["成功"] == ["A/A(role-a)"]
    assert game["失败"] == ["B/B(role-b)"]
    assert "绑定" in game["失败原因"]["B/B(role-b)"]


def test_concurrent_attendance_auth_error_keeps_confirmed_duplicate_checkpoint(
    monkeypatch: Any,
) -> None:
    """A 已确认签到、B 状态查询 401：续期后 A 不再查询也不 POST。"""

    binding = {
        "code": 0,
        "data": {
            "list": [
                {
                    "appCode": "arknights",
                    "bindingList": [
                        {
                            "uid": "123",
                            "nickName": "A",
                            "gameId": "1001",
                            "channelName": "官服",
                        },
                        {
                            "uid": "456",
                            "nickName": "B",
                            "gameId": "1002",
                            "channelName": "官服",
                        },
                    ],
                }
            ]
        },
    }
    counts = {"a_get": 0, "b_get": 0, "a_post": 0, "b_post": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/auth/refresh":
            return httpx.Response(200, json={"code": 0, "data": {"token": "new"}})
        if path == "/api/v1/game/player/binding":
            return httpx.Response(200, json=binding)
        if path == "/api/v1/game/attendance" and request.method == "GET":
            uid = request.url.params["uid"]
            if uid == "123":
                counts["a_get"] += 1
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {"records": [{"ts": 1_700_000_000}]},
                    },
                )
            counts["b_get"] += 1
            if counts["b_get"] == 1:
                return httpx.Response(401, json={"code": 401, "message": "未登录"})
            return httpx.Response(200, json={"code": 0, "data": {"records": []}})
        if path == "/api/v1/game/attendance":
            body = json.loads(request.content)
            if body["uid"] == "123":
                counts["a_post"] += 1
            else:
                counts["b_post"] += 1
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {"awards": [{"resource": {"name": "奖励"}, "count": 1}]},
                },
            )
        raise AssertionError(f"unexpected {request.method} {request.url}")

    _install(monkeypatch, handler)
    monkeypatch.setattr(skland, "_skland_time", lambda: 1_700_000_100)
    result = asyncio.run(
        skland.skland_sign_in(_credential(oauth="oauth-1"), app_code="arknights")
    )

    # A 的状态查询只做一次；续期后不再查也不提交。
    assert counts["a_get"] == 1
    assert counts["a_post"] == 0
    assert counts["b_post"] == 1
    game = result["arknights"]
    assert game["重复"] == ["A/A(123)"]
    assert game["成功"] == ["B/B(456)"]


def test_renewal_failure_attributes_remaining_roles_individually(
    monkeypatch: Any,
) -> None:
    """A 成功后续期失败，B/C 均应有独立失败终态与重登原因。"""

    binding = {
        "code": 0,
        "data": {
            "list": [
                {
                    "appCode": "arknights",
                    "bindingList": [
                        {
                            "uid": "1",
                            "nickName": "A",
                            "gameId": "1001",
                            "channelName": "官服",
                        },
                        {
                            "uid": "2",
                            "nickName": "B",
                            "gameId": "1002",
                            "channelName": "官服",
                        },
                        {
                            "uid": "3",
                            "nickName": "C",
                            "gameId": "1003",
                            "channelName": "官服",
                        },
                    ],
                }
            ]
        },
    }
    posts = {"a": 0, "b": 0, "c": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/auth/refresh":
            return httpx.Response(404, text="not found")
        if path == "/api/v1/game/player/binding":
            return httpx.Response(200, json=binding)
        if path == "/api/v1/game/attendance" and request.method == "GET":
            return httpx.Response(200, json={"code": 0, "data": {"records": []}})
        if path == "/api/v1/game/attendance":
            uid = json.loads(request.content)["uid"]
            key = {"1": "a", "2": "b", "3": "c"}[uid]
            posts[key] += 1
            if uid == "2":
                return httpx.Response(401, json={"code": 401, "message": "未登录"})
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {"awards": [{"resource": {"name": "奖励"}, "count": 1}]},
                },
            )
        raise AssertionError(f"unexpected {request.method} {request.url}")

    _install(monkeypatch, handler)
    result = asyncio.run(
        skland.skland_sign_in(_credential(token="old"), app_code="arknights")
    )

    game = result["arknights"]
    assert posts == {"a": 1, "b": 1, "c": 0}
    assert game["成功"] == ["A/A(1)"]
    assert game["失败"] == ["B/B(2)", "C/C(3)"]
    assert game["总计"] == 3
    for label in ("B/B(2)", "C/C(3)"):
        assert "重新登录" in game["失败原因"][label]


def test_endfield_same_display_label_on_different_servers_keeps_two_failures(
    monkeypatch: Any,
) -> None:
    """身份键不同但昵称和 roleId 相同的两个角色失败终态都要保留。"""

    binding_round = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal binding_round
        if request.url.path == "/api/v1/auth/refresh":
            return httpx.Response(404, text="not found")
        if request.url.path == "/api/v1/game/player/binding":
            binding_round += 1
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "list": [
                            {
                                "appCode": "endfield",
                                "bindingList": [
                                    {
                                        "uid": "e1",
                                        "gameName": "终末地",
                                        "channelName": "官服",
                                        "roles": [
                                            {
                                                "roleId": "r2",
                                                "serverId": "s1",
                                                "nickname": "A",
                                            },
                                            {
                                                "roleId": "r1",
                                                "serverId": "s1",
                                                "nickname": "B",
                                            },
                                            {
                                                "roleId": "r1",
                                                "serverId": "s2",
                                                "nickname": "B",
                                            },
                                        ],
                                    }
                                ],
                            }
                        ]
                    },
                },
            )
        if request.url.path == "/web/v1/game/endfield/attendance":
            role_tag = request.headers["sk-game-role"]
            if role_tag.startswith("3_r2_"):
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {
                            "awardIds": [{"id": "x"}],
                            "resourceInfoMap": {"x": {"name": "A奖励", "count": 1}},
                        },
                    },
                )
            return httpx.Response(401, json={"code": 401, "message": "未登录"})
        raise AssertionError(f"unexpected {request.method} {request.url}")

    _install(monkeypatch, handler)
    result = asyncio.run(
        skland.skland_sign_in(_credential(token="old"), app_code="endfield")
    )

    game = result["endfield"]
    assert game["总计"] == 3
    assert game["成功"] == ["A/A(r2)"]
    assert len(game["失败"]) == 2
    assert all(label.startswith("B/B(r1)") for label in game["失败"])
    assert len(set(game["失败"])) == 2
    for label in game["失败"]:
        assert "重新登录" in game["失败原因"][label]


def test_duplicate_role_identity_in_refreshed_bindings_is_processed_once(
    monkeypatch: Any,
) -> None:
    """续期后的角色清单重复同一身份键，只查一次、只提交一次且总计一致。"""

    binding_round = 0
    counts = {"A_post": 0, "B_post": 0, "refresh": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal binding_round
        if request.url.path == "/api/v1/auth/refresh":
            counts["refresh"] += 1
            return httpx.Response(200, json={"code": 0, "data": {"token": "new"}})
        if request.url.path == "/api/v1/game/player/binding":
            binding_round += 1
            role_a = {"roleId": "a", "serverId": "s1", "nickname": "A"}
            role_b = {"roleId": "b", "serverId": "s1", "nickname": "B"}
            roles = [role_a, role_b] if binding_round == 1 else [role_a, role_b, role_b]
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "list": [
                            {
                                "appCode": "endfield",
                                "bindingList": [
                                    {
                                        "uid": "e1",
                                        "gameName": "终末地",
                                        "channelName": "官服",
                                        "roles": roles,
                                    }
                                ],
                            }
                        ]
                    },
                },
            )
        if request.url.path == "/web/v1/game/endfield/attendance":
            role_id = request.headers["sk-game-role"].split("_")[1]
            key = "A_post" if role_id == "a" else "B_post"
            counts[key] += 1
            if role_id == "b" and counts[key] == 1:
                return httpx.Response(401, json={"code": 401, "message": "未登录"})
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "awardIds": [{"id": "x"}],
                        "resourceInfoMap": {"x": {"name": role_id, "count": 1}},
                    },
                },
            )
        raise AssertionError(f"unexpected {request.method} {request.url}")

    _install(monkeypatch, handler)
    result = asyncio.run(
        skland.skland_sign_in(_credential(oauth="oauth-1"), app_code="endfield")
    )

    assert counts == {"A_post": 1, "B_post": 2, "refresh": 1}
    game = result["endfield"]
    assert game["总计"] == 2
    assert len(game["成功"]) == 2
    assert len(game["重复"]) == 0
    assert len(game["失败"]) == 0
    assert len(game["成功"]) + len(game["重复"]) + len(game["失败"]) == game["总计"]
