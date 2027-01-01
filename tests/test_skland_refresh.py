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
    failure_text = " ".join(result["arknights"]["失败"])
    assert "重新登录" in failure_text
