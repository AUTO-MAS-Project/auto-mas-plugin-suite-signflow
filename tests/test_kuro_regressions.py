#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as
#   published by the Free Software Foundation, either version 3 of the
#   License, or (at your option) any later version.

"""库街区 HTTP 分类、奖励中断与重复角色去重。"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
from signflow.protocols import kuro


def _role(game_id: str, server_id: str, role_id: str) -> dict[str, object]:
    return {
        "gameId": game_id,
        "serverId": server_id,
        "roleId": role_id,
        "roleName": f"角色{role_id}",
    }


class _Client:
    async def __aenter__(self) -> "_Client":
        return self

    async def __aexit__(self, *_args: object) -> bool:
        return False

    async def post(self, url: str, **kwargs: object):
        del kwargs
        raise AssertionError(f"unexpected network call: {url}")


def test_safe_json_classifies_http_status_before_parsing(monkeypatch: Any) -> None:
    """非 JSON 的 401/429/403 按认证/风控分类，不再退化为普通解析错误。"""

    del monkeypatch
    with pytest.raises(kuro._KuroAuthError, match="401"):
        kuro._safe_json(httpx.Response(401, text="<html>login required</html>"))
    with pytest.raises(kuro._KuroRiskError, match="429"):
        kuro._safe_json(httpx.Response(429, text=""))
    with pytest.raises(kuro._KuroRiskError):
        kuro._safe_json(httpx.Response(403, text="<html>captcha</html>"))
    with pytest.raises(kuro._KuroAuthError):
        kuro._safe_json(httpx.Response(403, text="<html>forbidden</html>"))
    # 200 的合法 JSON 仍然正常解析。
    assert kuro._safe_json(httpx.Response(200, json={"code": 200})) == {"code": 200}


def test_dedupe_keeps_distinct_servers_and_order() -> None:
    """同游戏同角色 ID 多条只留一条；不同服务器同 ID 保留且保序。"""

    roles = [
        _role("2", "s1", "a"),
        _role("2", "s2", "a"),
        _role("2", "s1", "a"),
        _role("3", "s1", "b"),
    ]

    deduped = kuro._deduplicate_kuro_roles(roles)

    assert [(item["gameId"], item["serverId"], item["roleId"]) for item in deduped] == [
        ("2", "s1", "a"),
        ("2", "s2", "a"),
        ("3", "s1", "b"),
    ]


def test_duplicate_role_records_sign_only_once(monkeypatch: Any) -> None:
    """重复角色记录只签到一次，结果也只出一条。"""

    async def fake_user_info(*_args: Any, **_kwargs: Any) -> dict[str, str]:
        return {"userId": "u1", "nickName": "主号"}

    async def fake_role_list(*_args: Any, **_kwargs: Any):
        return [
            _role("3", "s1", "r1"),
            _role("3", "s1", "r1"),
        ]

    sign_calls: list[tuple[str, str, str]] = []

    async def fake_do_sign(*args: Any, **_kwargs: Any) -> dict[str, object]:
        (
            _token,
            _dev,
            game_id,
            server_id,
            role_id,
            _uid,
            account,
            game_cfg,
        ) = args[:8]
        sign_calls.append((game_id, server_id, role_id))
        return {
            "account": account,
            "game": game_cfg["name"],
            "platform": "库街区",
            "status": "成功",
            "reward": "",
            "reason": "",
        }

    async def fake_community(**_kwargs: Any) -> dict[str, object]:
        return {"status": "成功", "reward": "", "reason": ""}

    async def no_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr(kuro, "_get_user_info", fake_user_info)
    monkeypatch.setattr(kuro, "_get_role_list", fake_role_list)
    monkeypatch.setattr(kuro, "_do_sign", fake_do_sign)
    monkeypatch.setattr(kuro, "_do_community_sign", fake_community)
    monkeypatch.setattr(kuro.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(kuro, "create_community_client", lambda **kwargs: _Client())

    results = asyncio.run(kuro.kuro_sign_in("token", enabled_games=frozenset({"3"})))

    assert sign_calls == [("3", "s1", "r1")]
    assert len(results) == 1
    assert results[0]["status"] == "成功"


def test_reward_auth_failure_keeps_sign_result_and_stops(monkeypatch: Any) -> None:
    """奖励查询 1513/风控不得降级为空奖励：保留签到结果并停止后续请求。"""

    counters = {"sign": 0, "reward": 0, "community": 0}

    async def fake_user_info(*_args: Any, **_kwargs: Any) -> dict[str, str]:
        return {"userId": "u1", "nickName": "主号"}

    async def fake_role_list(*_args: Any, **_kwargs: Any):
        return [
            _role("2", "s1", "r1"),
            _role("3", "s1", "r2"),
        ]

    async def fake_reward(*_args: Any, **_kwargs: Any) -> str:
        counters["reward"] += 1
        raise kuro._KuroAuthError("库街区用户信息异常（code=1513）")

    async def fake_community(**_kwargs: Any) -> dict[str, object]:
        counters["community"] += 1
        return {"status": "成功", "reward": "", "reason": ""}

    async def no_sleep(_delay: float) -> None:
        return None

    class _SignClient:
        async def __aenter__(self) -> "_SignClient":
            return self

        async def __aexit__(self, *_args: object) -> bool:
            return False

        async def post(self, url: str, **kwargs: object):
            del kwargs
            assert url == kuro.SIGN_URL
            counters["sign"] += 1
            return httpx.Response(200, json={"code": 200, "data": {}})

    monkeypatch.setattr(kuro, "_get_user_info", fake_user_info)
    monkeypatch.setattr(kuro, "_get_role_list", fake_role_list)
    monkeypatch.setattr(kuro, "_get_kuro_sign_reward", fake_reward)
    monkeypatch.setattr(kuro, "_do_community_sign", fake_community)
    monkeypatch.setattr(kuro.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(kuro, "create_community_client", lambda **kwargs: _SignClient())

    results = asyncio.run(
        kuro.kuro_sign_in("token", enabled_games=frozenset({"2", "3"}))
    )

    assert counters == {"sign": 1, "reward": 1, "community": 0}
    assert len(results) == 2
    first = results[0]
    # 本次已取得的签到结果不能被丢弃：合并行保留「游戏签到已完成」。
    assert "游戏签到已完成" in str(first["reason"])
    assert "未执行" in str(first["reason"])
    second = results[1]
    assert second["game"] == "鸣潮"
    assert second["status"] == "失败"
    assert "未执行" in str(second["reason"])


def test_reward_interruption_keeps_reward_from_sign_response(monkeypatch: Any) -> None:
    """奖励查询中断时保留签到回包已给的奖励，不再丢成空串。"""

    async def fake_user_info(*_args: Any, **_kwargs: Any) -> dict[str, str]:
        return {"userId": "u1", "nickName": "主号"}

    async def fake_role_list(*_args: Any, **_kwargs: Any):
        return [_role("2", "s1", "r1")]

    async def fake_reward(*_args: Any, **_kwargs: Any) -> str:
        raise kuro._KuroRiskError("库街区请求触发风控")

    async def fake_community(**_kwargs: Any) -> dict[str, object]:
        raise AssertionError("社区打卡不应执行")

    async def no_sleep(_delay: float) -> None:
        return None

    class _SignClient:
        async def __aenter__(self) -> "_SignClient":
            return self

        async def __aexit__(self, *_args: object) -> bool:
            return False

        async def post(self, url: str, **kwargs: object):
            del kwargs
            assert url == kuro.SIGN_URL
            return httpx.Response(
                200,
                json={
                    "code": 200,
                    "data": {"rewardName": "库洛币", "rewardCnt": 20},
                },
            )

    monkeypatch.setattr(kuro, "_get_user_info", fake_user_info)
    monkeypatch.setattr(kuro, "_get_role_list", fake_role_list)
    monkeypatch.setattr(kuro, "_get_kuro_sign_reward", fake_reward)
    monkeypatch.setattr(kuro, "_do_community_sign", fake_community)
    monkeypatch.setattr(kuro.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(kuro, "create_community_client", lambda **kwargs: _SignClient())

    results = asyncio.run(kuro.kuro_sign_in("token", enabled_games=frozenset({"2"})))

    assert len(results) == 1
    row = results[0]
    assert "游戏签到已完成" in str(row["reason"])
    assert "未执行" in str(row["reason"])
    details = row.get("details") or []
    game_detail = next(item for item in details if item.get("kind") == "game")
    assert game_detail["reward"] == "库洛币x20"


def test_empty_reward_query_keeps_sign_response_reward(monkeypatch: Any) -> None:
    """奖励记录查询返回空时保留签到回包奖励；非空结果优先。"""

    reward_results = iter(["", "星声x10"])

    async def fake_user_info(*_args: Any, **_kwargs: Any) -> dict[str, str]:
        return {"userId": "u1", "nickName": "主号"}

    async def fake_role_list(*_args: Any, **_kwargs: Any):
        return [_role("2", "s1", "r1"), _role("3", "s1", "r2")]

    async def fake_reward(*_args: Any, **_kwargs: Any) -> str:
        return next(reward_results)

    async def fake_community(**_kwargs: Any) -> dict[str, object]:
        return {"status": "成功", "reward": "", "reason": ""}

    async def no_sleep(_delay: float) -> None:
        return None

    class _SignClient:
        async def __aenter__(self) -> "_SignClient":
            return self

        async def __aexit__(self, *_args: object) -> bool:
            return False

        async def post(self, url: str, **kwargs: object):
            del kwargs
            assert url == kuro.SIGN_URL
            return httpx.Response(
                200,
                json={
                    "code": 200,
                    "data": {"rewardName": "星声", "rewardCnt": 10},
                },
            )

    monkeypatch.setattr(kuro, "_get_user_info", fake_user_info)
    monkeypatch.setattr(kuro, "_get_role_list", fake_role_list)
    monkeypatch.setattr(kuro, "_get_kuro_sign_reward", fake_reward)
    monkeypatch.setattr(kuro, "_do_community_sign", fake_community)
    monkeypatch.setattr(kuro.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(kuro, "create_community_client", lambda **kwargs: _SignClient())

    results = asyncio.run(
        kuro.kuro_sign_in("token", enabled_games=frozenset({"2", "3"}))
    )

    game_rewards = [
        next(
            item["reward"]
            for item in (row.get("details") or [])
            if item.get("kind") == "game"
        )
        for row in results
    ]
    # 空奖励查询不能擦掉回包奖励；非空查询结果优先。
    assert game_rewards == ["星声x10", "星声x10"]


def test_safe_json_non_dict_payload_follows_http_classification() -> None:
    """合法 JSON 但非对象时同样按 401/429/403 分类，不退化为普通错误。"""

    with pytest.raises(kuro._KuroAuthError, match="401"):
        kuro._safe_json(httpx.Response(401, json="安全验证"))
    with pytest.raises(kuro._KuroRiskError, match="429"):
        kuro._safe_json(httpx.Response(429, json=[]))
    with pytest.raises(kuro._KuroRiskError):
        kuro._safe_json(httpx.Response(403, json="安全验证"))
    with pytest.raises(kuro._KuroAuthError):
        kuro._safe_json(httpx.Response(403, json="forbidden"))
    with pytest.raises(ValueError, match="异常响应格式"):
        kuro._safe_json(httpx.Response(200, json=[]))
