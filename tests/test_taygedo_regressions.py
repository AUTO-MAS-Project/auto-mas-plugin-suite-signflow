#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as
#   published by the Free Software Foundation, either version 3 of the
#   License, or (at your option) any later version.

"""塔吉多已签到判定、角色覆盖和鉴权恢复检查点。"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from signflow.protocols import taygedo


class _Client:
    async def __aenter__(self) -> "_Client":
        return self

    async def __aexit__(self, *_args: object) -> bool:
        return False


def test_error_message_containing_signed_substring_is_not_already_signed(
    monkeypatch: Any,
) -> None:
    """'签到过程中发生错误' 虽含三个字，code=500 仍是可重试失败。"""

    async def post(url: str, **kwargs: Any) -> httpx.Response:
        del url, kwargs
        return httpx.Response(
            200,
            json={"code": 500, "msg": "签到过程中发生错误，请稍后重试"},
        )

    client = _Client()
    client.post = post  # type: ignore[attr-defined]
    monkeypatch.setattr(taygedo, "create_community_client", lambda **kwargs: client)

    with pytest_raises_value_error("code=500"):
        asyncio.run(taygedo._submit_game_sign("access", "1256", "role-1", proxy=None))


def pytest_raises_value_error(match: str) -> Any:
    import pytest

    return pytest.raises(ValueError, match=match)


def test_real_already_signed_message_is_still_recognized() -> None:
    assert taygedo._is_already_signed("今日已签到，请勿重复签到")
    assert taygedo._is_already_signed("您已经签到过了")
    assert taygedo._is_already_signed("已经完成签到。")
    assert taygedo._is_already_signed("今天已经完成签到")
    assert not taygedo._is_already_signed("签到过程中发生错误，请稍后重试")
    assert not taygedo._is_already_signed("无法确认是否已经完成签到，请稍后重试")


def test_affirmative_substring_inside_uncertain_error_is_retryable(
    monkeypatch: Any,
) -> None:
    async def post(url: str, **kwargs: Any) -> httpx.Response:
        del url, kwargs
        return httpx.Response(
            200,
            json={"code": 500, "msg": "无法确认是否已经完成签到，请稍后重试"},
        )

    client = _Client()
    client.post = post  # type: ignore[attr-defined]
    monkeypatch.setattr(taygedo, "create_community_client", lambda **kwargs: client)

    with pytest_raises_value_error("code=500"):
        asyncio.run(taygedo._submit_game_sign("access", "1256", "role-1", proxy=None))


def test_partial_role_cards_backfill_only_missing_games(monkeypatch: Any) -> None:
    """主角色卡只有 A 时，B 空卡仍须查旧接口并补出 B 的角色。"""

    queried: list[str] = []

    async def get(url: str, **kwargs: Any) -> httpx.Response:
        if url == taygedo.GAME_RECORD_CARDS_URL:
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": [
                        {
                            "gameId": "1256",
                            "roleId": "a-role",
                            "roleName": "幻塔角色",
                        }
                    ],
                },
            )
        if url == taygedo.GAME_ROLES_URL:
            game_id = str(kwargs["params"]["gameId"])
            queried.append(game_id)
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": [{"roleId": f"role-{game_id}", "roleName": "B角色"}],
                },
            )
        raise AssertionError(f"unexpected {url}")

    client = _Client()
    client.get = get  # type: ignore[attr-defined]
    monkeypatch.setattr(taygedo, "create_community_client", lambda **kwargs: client)

    roles, complete = asyncio.run(
        taygedo._get_taygedo_game_roles_with_status(
            "access",
            "uid",
            "device",
            proxy=None,
            game_ids=("1256", "1289"),
        )
    )

    assert complete is True
    assert queried == ["1289"]
    assert {(role["gameId"], role["roleId"]) for role in roles} == {
        ("1256", "a-role"),
        ("1289", "role-1289"),
    }


def test_auth_retry_only_retries_failed_role_and_preserves_other_reward(
    monkeypatch: Any,
) -> None:
    """首轮 A 成功、B 401；续期后 A 不应再查询，即使它会超时。"""

    raw = '{"accessToken":"old-access","refreshToken":"old-refresh","uid":"u1","deviceId":"device"}'
    a_state_calls = 0
    b_state_calls = 0
    refresh_calls = 0
    community_calls = 0

    async def fake_refresh(
        raw_token: str, *, proxy: str | None = None
    ) -> dict[str, Any]:
        nonlocal refresh_calls
        del raw_token, proxy
        refresh_calls += 1
        return {
            "accessToken": "new-access",
            "refreshToken": "new-refresh",
            "uid": "u1",
            "deviceId": "device",
        }

    async def fake_sign_games(
        access_token: str,
        uid: str,
        device_id: str,
        account: str,
        *,
        proxy: str | None,
        roles: list[dict[str, str]] | None = None,
        lookup_complete: bool | None = None,
        enabled_games: frozenset[str] | None = None,
    ) -> list[dict[str, str]]:
        nonlocal a_state_calls, b_state_calls
        del access_token, uid, device_id, account, proxy, lookup_complete, enabled_games
        results = []
        for role in roles or []:
            if role["roleId"] == "A":
                a_state_calls += 1
                if a_state_calls > 1:
                    raise AssertionError("已成功的 A 不应在续期后被重查")
                results.append(
                    {
                        "account": f"A/A({role['roleId']})",
                        "game": "幻塔",
                        "platform": "塔吉多",
                        "status": "成功",
                        "reward": "A奖励",
                        "reason": "",
                    }
                )
            else:
                b_state_calls += 1
                if b_state_calls == 1:
                    results.append(
                        {
                            "account": f"B/B({role['roleId']})",
                            "game": "异环",
                            "platform": "塔吉多",
                            "status": "失败",
                            "reward": "",
                            "reason": "HTTP 401 Unauthorized",
                        }
                    )
                else:
                    results.append(
                        {
                            "account": f"B/B({role['roleId']})",
                            "game": "异环",
                            "platform": "塔吉多",
                            "status": "成功",
                            "reward": "B奖励",
                            "reason": "",
                        }
                    )
        return results

    async def fake_community(
        *_args: Any, **_kwargs: Any
    ) -> list[tuple[str, str, str, str]]:
        nonlocal community_calls
        community_calls += 1
        if community_calls == 1:
            return [("幻塔", "成功", "", "社区奖励")]
        raise AssertionError("已成功的社区任务不应在续期后重跑")

    async def fake_discover(*_args: Any, **_kwargs: Any):
        return (
            [
                {"gameId": "1256", "roleId": "A", "roleName": "A"},
                {"gameId": "1289", "roleId": "B", "roleName": "B"},
            ],
            True,
        )

    monkeypatch.setattr(taygedo, "refresh_taygedo_credential", fake_refresh)
    monkeypatch.setattr(taygedo, "_sign_taygedo_games", fake_sign_games)
    monkeypatch.setattr(taygedo, "_community_sign", fake_community)
    monkeypatch.setattr(taygedo, "_get_taygedo_game_roles_with_status", fake_discover)
    monkeypatch.setattr(taygedo, "TAYGEDO_COMMUNITY_IDS", ("1", "2"))

    results, _ = asyncio.run(
        taygedo.sign_taygedo(
            raw,
            enabled_games=frozenset({"1256", "1289"}),
        )
    )

    assert refresh_calls == 1
    assert a_state_calls == 1
    assert b_state_calls == 2
    assert community_calls == 1
    rows = {(row["account"], row["status"]): row for row in results}
    assert rows[("A/A(A)", "成功")]["reward"] == "A奖励、社区奖励"
    assert rows[("B/B(B)", "成功")]["reward"] == "B奖励"


def test_auth_retry_does_not_lose_first_success_when_other_stays_failed(
    monkeypatch: Any,
) -> None:
    """续期后的重试再失败时保留首轮成功项与新的失败说明。"""

    raw = '{"accessToken":"old-access","refreshToken":"old-refresh","uid":"u1","deviceId":"device"}'
    calls = {"A": 0, "B": 0}

    async def fake_refresh(
        raw_token: str, *, proxy: str | None = None
    ) -> dict[str, Any]:
        return {
            "accessToken": "new-access",
            "refreshToken": "new-refresh",
            "uid": "u1",
            "deviceId": "device",
        }

    async def fake_sign_games(*args: Any, **kwargs: Any) -> list[dict[str, str]]:
        roles = kwargs["roles"] or []
        results = []
        for role in roles:
            calls[role["roleId"]] += 1
            if role["roleId"] == "A":
                results.append(
                    {
                        "account": "A/A(A)",
                        "game": "幻塔",
                        "platform": "塔吉多",
                        "status": "成功",
                        "reward": "A奖励",
                        "reason": "",
                    }
                )
            else:
                results.append(
                    {
                        "account": "B/B(B)",
                        "game": "异环",
                        "platform": "塔吉多",
                        "status": "失败",
                        "reward": "",
                        "reason": "HTTP 401 Unauthorized"
                        if calls["B"] == 1
                        else "HTTP 503",
                    }
                )
        return results

    async def fake_community(
        *_args: Any, **_kwargs: Any
    ) -> list[tuple[str, str, str, str]]:
        return []

    async def fake_discover(*_args: Any, **_kwargs: Any):
        return (
            [
                {"gameId": "1256", "roleId": "A", "roleName": "A"},
                {"gameId": "1289", "roleId": "B", "roleName": "B"},
            ],
            True,
        )

    monkeypatch.setattr(taygedo, "refresh_taygedo_credential", fake_refresh)
    monkeypatch.setattr(taygedo, "_sign_taygedo_games", fake_sign_games)
    monkeypatch.setattr(taygedo, "_community_sign", fake_community)
    monkeypatch.setattr(taygedo, "_get_taygedo_game_roles_with_status", fake_discover)
    monkeypatch.setattr(taygedo, "TAYGEDO_COMMUNITY_IDS", ())

    results, _ = asyncio.run(
        taygedo.sign_taygedo(raw, enabled_games=frozenset({"1256", "1289"}))
    )

    assert calls == {"A": 1, "B": 2}
    assert len(results) == 2
    assert any(
        row["account"] == "A/A(A)" and row["status"] == "成功" for row in results
    )
    assert any(
        row["account"] == "B/B(B)" and row["status"] == "失败" for row in results
    )


def test_retry_merge_keeps_unresolved_failure_when_no_new_result() -> None:
    """未拿到新结果的鉴权失败项必须保留，不能被合并逻辑删除。"""

    previous_community = [("幻塔", "失败", "HTTP 401 Unauthorized", "")]
    previous_games = [
        {
            "account": "A/A(A)",
            "game": "幻塔",
            "platform": "塔吉多",
            "status": "成功",
            "reward": "A奖励",
            "reason": "",
        },
        {
            "account": "B/B(B)",
            "game": "异环",
            "platform": "塔吉多",
            "status": "失败",
            "reward": "",
            "reason": "HTTP 401 Unauthorized",
        },
    ]

    community, games = taygedo._merge_taygedo_retry_results(
        previous_community,
        previous_games,
        [],
        [],
        retry_all_roles=False,
    )

    assert community == previous_community
    assert games == previous_games


def test_cross_game_same_role_label_only_retries_actual_failed_game(
    monkeypatch: Any,
) -> None:
    """两款游戏同名同 roleId 时按 (gameId, roleId) 身份只重试失败的那一项。"""

    raw = '{"accessToken":"old-access","refreshToken":"old-refresh","uid":"u1","deviceId":"device"}'
    calls = {"1256": 0, "1289": 0}

    async def fake_refresh(
        raw_token: str, *, proxy: str | None = None
    ) -> dict[str, Any]:
        return {
            "accessToken": "new-access",
            "refreshToken": "new-refresh",
            "uid": "u1",
            "deviceId": "device",
        }

    async def fake_sign_games(*args: Any, **kwargs: Any) -> list[dict[str, str]]:
        roles = kwargs["roles"] or []
        rows = []
        for role in roles:
            game_id = role["gameId"]
            game_name = taygedo._taygedo_game_name(game_id, role.get("gameName"))
            calls[game_id] += 1
            if game_id == "1289" and calls[game_id] == 1:
                rows.append(
                    {
                        "account": "同名/同名(R)",
                        "game": game_name,
                        "platform": "塔吉多",
                        "status": "失败",
                        "reward": "",
                        "reason": "HTTP 401 Unauthorized",
                    }
                )
            else:
                rows.append(
                    {
                        "account": "同名/同名(R)",
                        "game": game_name,
                        "platform": "塔吉多",
                        "status": "成功",
                        "reward": f"{game_name}奖励",
                        "reason": "",
                    }
                )
        return rows

    async def fake_community(
        *_args: Any, **_kwargs: Any
    ) -> list[tuple[str, str, str, str]]:
        return []

    async def fake_discover(*_args: Any, **_kwargs: Any):
        return (
            [
                {"gameId": "1256", "roleId": "R", "roleName": "同名"},
                {"gameId": "1289", "roleId": "R", "roleName": "同名"},
            ],
            True,
        )

    monkeypatch.setattr(taygedo, "refresh_taygedo_credential", fake_refresh)
    monkeypatch.setattr(taygedo, "_sign_taygedo_games", fake_sign_games)
    monkeypatch.setattr(taygedo, "_community_sign", fake_community)
    monkeypatch.setattr(taygedo, "_get_taygedo_game_roles_with_status", fake_discover)
    monkeypatch.setattr(taygedo, "TAYGEDO_COMMUNITY_IDS", ())

    results, _ = asyncio.run(
        taygedo.sign_taygedo(raw, enabled_games=frozenset({"1256", "1289"}))
    )

    assert calls == {"1256": 1, "1289": 2}
    rows = {(row["game"], row["account"]): row for row in results}
    assert len(results) == 2
    assert rows[("幻塔", "同名/同名(R)")]["status"] == "成功"
    assert rows[("幻塔", "同名/同名(R)")]["reward"] == "幻塔奖励"
    assert rows[("异环", "同名/同名(R)")]["status"] == "成功"
    assert rows[("异环", "同名/同名(R)")]["reward"] == "异环奖励"


def test_role_rename_after_refresh_retries_by_role_id_not_display_name(
    monkeypatch: Any,
) -> None:
    """首轮 B 角色 401 后改名，续期重试仍按 (gameId, roleId) 找到并替换旧失败。"""

    raw = '{"accessToken":"old-access","refreshToken":"old-refresh","uid":"u1","deviceId":"device"}'
    calls = {"A": 0, "B": 0}

    async def fake_refresh(
        raw_token: str, *, proxy: str | None = None
    ) -> dict[str, Any]:
        return {
            "accessToken": "new-access",
            "refreshToken": "new-refresh",
            "uid": "u1",
            "deviceId": "device",
        }

    async def fake_sign_games(*args: Any, **kwargs: Any) -> list[dict[str, str]]:
        roles = kwargs["roles"] or []
        rows = []
        for role in roles:
            if role["roleId"] == "7":
                calls["B"] += 1
                rows.append(
                    {
                        "account": "乙/乙(7)",
                        "game": "异环",
                        "platform": "塔吉多",
                        "status": "失败",
                        "reward": "",
                        "reason": "HTTP 401 Unauthorized",
                        "_roleKey": "1289:7",
                    }
                )
            else:
                calls["A"] += 1
                rows.append(
                    {
                        "account": "甲/甲(6)",
                        "game": "幻塔",
                        "platform": "塔吉多",
                        "status": "成功",
                        "reward": "A奖励",
                        "reason": "",
                        "_roleKey": "1256:6",
                    }
                )
        return rows

    async def fake_community(
        *_args: Any, **_kwargs: Any
    ) -> list[tuple[str, str, str, str]]:
        return []

    discoveries = 0

    async def fake_discover(*_args: Any, **_kwargs: Any):
        nonlocal discoveries
        discoveries += 1
        b_name = "乙" if discoveries == 1 else "乙新"
        return (
            [
                {"gameId": "1256", "roleId": "6", "roleName": "甲"},
                {"gameId": "1289", "roleId": "7", "roleName": b_name},
            ],
            True,
        )

    original_sign = fake_sign_games

    async def fake_sign_second_attempt(
        *args: Any, **kwargs: Any
    ) -> list[dict[str, str]]:
        rows = await original_sign(*args, **kwargs)
        for row in rows:
            if row["_roleKey"] == "1289:7" and calls["B"] == 2:
                row["account"] = "乙新/乙新(7)"
                row["status"] = "成功"
                row["reward"] = "B奖励"
                row["reason"] = ""
        return rows

    monkeypatch.setattr(taygedo, "refresh_taygedo_credential", fake_refresh)
    monkeypatch.setattr(taygedo, "_sign_taygedo_games", fake_sign_second_attempt)
    monkeypatch.setattr(taygedo, "_community_sign", fake_community)
    monkeypatch.setattr(taygedo, "_get_taygedo_game_roles_with_status", fake_discover)
    monkeypatch.setattr(taygedo, "TAYGEDO_COMMUNITY_IDS", ())

    results, _ = asyncio.run(
        taygedo.sign_taygedo(raw, enabled_games=frozenset({"1256", "1289"}))
    )

    assert calls == {"A": 1, "B": 2}
    assert len(results) == 2
    by_game = {row["game"]: row for row in results}
    assert by_game["幻塔"]["account"] == "甲/甲(6)"
    assert by_game["幻塔"]["reward"] == "A奖励"
    assert by_game["异环"]["account"] == "乙新/乙新(7)"
    assert by_game["异环"]["status"] == "成功"
    assert by_game["异环"]["reward"] == "B奖励"
    assert all("_roleKey" not in row for row in results)


def test_dated_reward_table_never_borrows_another_day() -> None:
    """带日期字段的奖励表按日期精确取：指定日无匹配返回空，不按位置借。"""

    payload = {
        "items": [
            {"day": 1, "name": "A", "num": 1},
            {"day": 3, "name": "B", "num": 2},
        ]
    }

    assert taygedo._format_taygedo_rewards(payload, 0) == "A"
    assert taygedo._format_taygedo_rewards(payload, 1) == ""
    assert taygedo._format_taygedo_rewards(payload, 2) == "B×2"
    # 完全没有日期字段的旧表仍按位置取；越界返回空而不是拼全表。
    legacy = {"items": [{"name": "A"}, {"name": "B"}]}
    assert taygedo._format_taygedo_rewards(legacy, 1) == "B"
    assert taygedo._format_taygedo_rewards(legacy, 5) == ""


def test_cloud_duration_booleans_are_not_numbers(monkeypatch: Any) -> None:
    """时长字段给布尔值时按缺失处理，不得确认成功或显示 0。"""

    assert taygedo._to_optional_int(True) is None
    assert taygedo._to_optional_int(False) is None

    class _Client:
        async def __aenter__(self) -> "_Client":
            return self

        async def __aexit__(self, *_args: object) -> bool:
            return False

        async def post(self, url: str, **kwargs: object):
            del url, kwargs
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "result": {
                        "perDayFirstLoginGiveDuration": True,
                        "remainedDuration": False,
                    },
                },
            )

    monkeypatch.setattr(taygedo, "create_community_client", lambda **kwargs: _Client())

    duration = asyncio.run(taygedo.get_cloud_duration("t", "u", "d"))

    assert duration == {"gave": None, "remained": None}
    verified, completed, reason = taygedo._verify_cloud_duration(
        before=None,
        duration=duration,
    )

    assert verified is False
    assert completed is False
    assert "无法确认" in reason


def test_explicit_negative_sign_state_wins_over_later_fields() -> None:
    """todaySign="0" 立即判未签，不被后续版本字段的肯定值覆盖。"""

    assert taygedo._is_game_signed({"todaySign": "0", "signed": 1}) is False
    assert taygedo._is_game_signed({"todaySign": 0, "signed": "true"}) is False
    assert taygedo._is_game_signed({"todaySign": "false"}) is False
    assert taygedo._is_game_signed({"todaySign": "1"}) is True
    assert taygedo._is_game_signed({"signed": "yes"}) is True
