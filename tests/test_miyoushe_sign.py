#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as
#   published by the Free Software Foundation, either version 3 of the
#   License, or (at your option) any later version.

"""米游社签到成功判定、角色查询续期与相同凭据不重放。"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from signflow.protocols import miyoushe

GAME = miyoushe.GAME_CONFIG["hk4e_cn"]
COOKIE = "stuid=100000001; cookie_token=token"


def _install(monkeypatch: Any, handler: Any) -> None:
    def factory(**_kwargs: Any) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(handler), trust_env=False
        )

    monkeypatch.setattr(miyoushe, "create_community_client", factory)


def _sign_call(
    monkeypatch: Any,
    response: httpx.Response,
) -> tuple[dict[str, object], int]:
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        assert request.method == "POST"
        calls += 1
        return response

    _install(monkeypatch, handler)
    result, _ = asyncio.run(
        miyoushe._do_sign(
            COOKIE,
            GAME,
            "cn_gf01",
            "100000001",
            "旅行者/原神",
            proxy=None,
            device_id="device",
        )
    )
    return result, calls


@pytest.mark.parametrize(
    ("status_code", "payload", "expected_status"),
    [
        (401, {"message": "Unauthorized"}, "失败"),
        (429, {"message": "Too Many Requests"}, "风控"),
        (200, {"retcode": 0, "data": {"gt": "g", "challenge": "c"}}, "风控"),
    ],
)
def test_error_and_challenge_responses_are_not_success(
    monkeypatch: Any,
    status_code: int,
    payload: dict[str, object],
    expected_status: str,
) -> None:
    """HTTP 错误体缺失 retcode、429 与 retcode=0 的验证码都不能报成功。"""

    monkeypatch.setattr(miyoushe, "CAPTCHA_MAX_RETRIES", 0)
    result, calls = _sign_call(monkeypatch, httpx.Response(status_code, json=payload))

    assert calls == 1
    assert result["status"] == expected_status
    assert result["status"] not in ("成功", "已签到")


def test_explicit_retcode_zero_without_challenge_is_success(monkeypatch: Any) -> None:
    result, calls = _sign_call(
        monkeypatch,
        httpx.Response(
            200,
            json={
                "retcode": 0,
                "data": {"award": {"name": "原石", "cnt": 60}},
            },
        ),
    )

    assert calls == 1
    assert result["status"] == "成功"
    assert result["reward"] == "原石x60"


def test_string_zero_retcode_is_recognized_as_success(monkeypatch: Any) -> None:
    result, _ = _sign_call(
        monkeypatch,
        httpx.Response(
            200,
            json={
                "retcode": "0",
                "data": {"award": {"name": "原石", "cnt": 60}},
            },
        ),
    )

    assert result["status"] == "成功"


def test_recheck_explicitly_unsigned_downgrades_success(monkeypatch: Any) -> None:
    """签到响应成功但复查明确 is_sign=false 时不得保留成功终态。"""

    signed = False

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal signed
        if request.url.path == "/binding/api/getUserGameRolesByCookie":
            return httpx.Response(
                200,
                json={
                    "retcode": 0,
                    "data": {
                        "list": [
                            {
                                "game_biz": "hk4e_cn",
                                "region": "cn_gf01",
                                "game_uid": "100000001",
                                "nickname": "旅行者",
                            }
                        ]
                    },
                },
            )
        if request.url.path == "/event/luna/sign" and request.method == "POST":
            return httpx.Response(
                200,
                json={
                    "retcode": 0,
                    "data": {"award": {"name": "原石", "cnt": 60}},
                },
            )
        if request.url.path == "/event/luna/info":
            return httpx.Response(
                200,
                json={
                    "retcode": 0,
                    "data": {
                        "is_sign": signed,
                        "total_sign_day": 1 if signed else 0,
                    },
                },
            )
        raise AssertionError(f"unexpected {request.method} {request.url}")

    _install(monkeypatch, handler)
    results = asyncio.run(
        miyoushe.miyoushe_sign_in(
            COOKIE,
            coin_enabled=False,
            enabled_games=frozenset({"hk4e_cn"}),
        )
    )

    assert [item["status"] for item in results] == ["失败"]
    assert "复查" in str(results[0]["reason"])


@pytest.mark.parametrize("first_mode", ["http401", "retcode_minus_100"])
def test_expired_cookie_token_with_stoken_refreshes_and_retries_roles(
    monkeypatch: Any, first_mode: str
) -> None:
    """已有失效 cookie_token 时角色查询也应用 stoken+mid 续期一次并继续。"""

    role_calls = 0
    signed = False
    sign_cookie = ""

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal role_calls, signed, sign_cookie
        path = request.url.path
        cookie_header = request.headers.get("cookie", "")
        if path == "/binding/api/getUserGameRolesByCookie":
            role_calls += 1
            if "cookie_token=old-token" in cookie_header:
                if first_mode == "http401":
                    return httpx.Response(401, json={"message": "Unauthorized"})
                return httpx.Response(
                    200, json={"retcode": -100, "message": "登录失效"}
                )
            assert "cookie_token=new-token" in cookie_header
            return httpx.Response(
                200,
                json={
                    "retcode": 0,
                    "data": {
                        "list": [
                            {
                                "game_biz": "hk4e_cn",
                                "region": "cn_gf01",
                                "game_uid": "100000001",
                                "nickname": "旅行者",
                            }
                        ]
                    },
                },
            )
        if path == "/event/luna/info":
            return httpx.Response(
                200,
                json={
                    "retcode": 0,
                    "data": {
                        "is_sign": signed,
                        "total_sign_day": 1 if signed else 0,
                    },
                },
            )
        if path == "/event/luna/home":
            return httpx.Response(
                200,
                json={
                    "retcode": 0,
                    "data": {"awards": [{"name": "原石", "cnt": 60}]},
                },
            )
        if path == "/event/luna/sign" and request.method == "POST":
            signed = True
            sign_cookie = cookie_header
            return httpx.Response(
                200,
                json={
                    "retcode": 0,
                    "data": {"award": {"name": "原石", "cnt": 60}},
                },
            )
        raise AssertionError(f"unexpected {request.method} {request.url}")

    _install(monkeypatch, handler)
    derive = AsyncMock(return_value=("new-token", "100000001"))
    monkeypatch.setattr(miyoushe, "derive_miyoushe_cookie_token", derive)
    updates: list[str] = []

    async def on_update(raw: str) -> None:
        updates.append(raw)

    results = asyncio.run(
        miyoushe.miyoushe_sign_in(
            "stuid=100000001; cookie_token=old-token; stoken_v2=v2-session; mid=mid-1",
            on_credential_update=on_update,
            coin_enabled=False,
            enabled_games=frozenset({"hk4e_cn"}),
        )
    )

    assert role_calls == 2
    derive.assert_awaited_once_with("v2-session", "mid-1", "100000001", proxy=None)
    assert [item["status"] for item in results] == ["成功"]
    assert results[0]["reward"] == "原石x60"
    assert "cookie_token=new-token" in sign_cookie
    assert updates and "cookie_token=new-token" in updates[-1]


def test_same_expired_v2_cookie_token_is_posted_only_once(monkeypatch: Any) -> None:
    """解析阶段已把 v2 复制给旧字段，-100 后不能把同一个失效值再重试。"""

    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"retcode": -100, "message": "登录失效"})

    _install(monkeypatch, handler)

    result, _ = asyncio.run(
        miyoushe._do_sign(
            "stuid=100000001; cookie_token=expired-v2; cookie_token_v2=expired-v2",
            GAME,
            "cn_gf01",
            "100000001",
            "旅行者/原神",
            proxy=None,
            device_id="device",
        )
    )

    assert calls == 1
    assert result["status"] == "失败"


def test_sign_refresh_rechecks_with_new_cookie_before_deciding_success(
    monkeypatch: Any,
) -> None:
    """签到中换票后，复查和奖励查询必须使用新 cookie，而不是旧票。"""

    signed = False
    post_count = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal signed, post_count
        path = request.url.path
        cookie_header = request.headers.get("cookie", "")
        if path == "/binding/api/getUserGameRolesByCookie":
            return httpx.Response(
                200,
                json={
                    "retcode": 0,
                    "data": {
                        "list": [
                            {
                                "game_biz": "hk4e_cn",
                                "region": "cn_gf01",
                                "game_uid": "100000001",
                                "nickname": "旅行者",
                            }
                        ]
                    },
                },
            )
        if path == "/event/luna/sign" and request.method == "POST":
            post_count += 1
            if "cookie_token=old-token" in cookie_header:
                return httpx.Response(
                    200, json={"retcode": -100, "message": "登录失效"}
                )
            assert "cookie_token=new-token" in cookie_header
            signed = True
            return httpx.Response(
                200,
                json={
                    "retcode": 0,
                    "data": {"award": {"name": "原石", "cnt": 60}},
                },
            )
        if path == "/event/luna/info":
            # 使用旧票复查只能看到未签到，使用新票复查才确认成功。
            visible_signed = signed and "cookie_token=new-token" in cookie_header
            return httpx.Response(
                200,
                json={
                    "retcode": 0,
                    "data": {
                        "is_sign": visible_signed,
                        "total_sign_day": 1 if visible_signed else 0,
                    },
                },
            )
        if path == "/event/luna/home":
            assert "cookie_token=new-token" in cookie_header
            return httpx.Response(
                200,
                json={
                    "retcode": 0,
                    "data": {"awards": [{"name": "原石", "cnt": 60}]},
                },
            )
        raise AssertionError(f"unexpected {request.method} {request.url}")

    _install(monkeypatch, handler)
    derive = AsyncMock(return_value=("new-token", "100000001"))
    monkeypatch.setattr(miyoushe, "derive_miyoushe_cookie_token", derive)
    monkeypatch.setattr(miyoushe.asyncio, "sleep", AsyncMock())
    updates: list[str] = []

    async def on_update(raw: str) -> None:
        updates.append(raw)

    results = asyncio.run(
        miyoushe.miyoushe_sign_in(
            "stuid=100000001; cookie_token=old-token; stoken=v2-session; mid=mid-1",
            on_credential_update=on_update,
            coin_enabled=False,
            enabled_games=frozenset({"hk4e_cn"}),
        )
    )

    assert post_count == 2
    assert [item["status"] for item in results] == ["成功"]
    assert results[0]["reward"] == "原石x60"
    assert "cookie_token=new-token" in updates[-1]


def test_rejected_cookie_candidates_cycle_is_bounded(monkeypatch: Any) -> None:
    """A、B 两枚候选各被拒一次后停止，不能 A→B→A 反复重放。"""

    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"retcode": -100, "message": "登录失效"})

    _install(monkeypatch, handler)
    monkeypatch.setattr(miyoushe.asyncio, "sleep", AsyncMock())

    result, _ = asyncio.run(
        miyoushe._do_sign(
            "stuid=100000001; cookie_token=A; cookie_token_v2=A; ltoken=B",
            GAME,
            "cn_gf01",
            "100000001",
            "旅行者/原神",
            proxy=None,
            device_id="device",
        )
    )

    assert calls == 2
    assert result["status"] == "失败"


def test_auth_rejection_takes_precedence_over_captcha_retry(
    monkeypatch: Any,
) -> None:
    """-100 同时带 gt/challenge 时先按认证失效处理，不重放验证码请求。"""

    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={
                "retcode": -100,
                "data": {"gt": "g", "challenge": "c"},
                "message": "请勿重复签到",
            },
        )

    _install(monkeypatch, handler)
    monkeypatch.setattr(miyoushe, "CAPTCHA_MAX_RETRIES", 2)
    monkeypatch.setattr(miyoushe.asyncio, "sleep", AsyncMock())

    result, _ = asyncio.run(
        miyoushe._do_sign(
            "stuid=100000001; cookie_token=only-candidate",
            GAME,
            "cn_gf01",
            "100000001",
            "旅行者/原神",
            proxy=None,
            device_id="device",
        )
    )

    assert calls == 1
    assert result["status"] == "失败"


def test_http_401_with_retcode_minus_100_can_refresh_and_succeed(
    monkeypatch: Any,
) -> None:
    """签到 POST 的 401/-100 仍进入受限换票路径，不丢原有续期能力。"""

    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        cookie_header = request.headers.get("cookie", "")
        if "cookie_token=old-token" in cookie_header:
            return httpx.Response(
                401, json={"retcode": -100, "message": "Unauthorized"}
            )
        assert "cookie_token=new-token" in cookie_header
        return httpx.Response(
            200,
            json={"retcode": 0, "data": {"award": {"name": "原石", "cnt": 60}}},
        )

    _install(monkeypatch, handler)
    derive = AsyncMock(return_value=("new-token", "100000001"))
    monkeypatch.setattr(miyoushe, "derive_miyoushe_cookie_token", derive)
    monkeypatch.setattr(miyoushe.asyncio, "sleep", AsyncMock())

    result, cookie = asyncio.run(
        miyoushe._do_sign(
            "stuid=100000001; cookie_token=old-token; stoken=v2-session; mid=mid-1",
            GAME,
            "cn_gf01",
            "100000001",
            "旅行者/原神",
            proxy=None,
            device_id="device",
        )
    )

    assert calls == 2
    assert result["status"] == "成功"
    assert "cookie_token=new-token" in cookie
