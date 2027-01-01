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
"""账号级游戏开关：清单与协议一致、默认开启、协议侧按开关过滤。"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from signflow.games import (
    GAME_CATALOG,
    effective_switches,
    enabled_game_ids,
    is_game_enabled,
    normalise_switches,
)
from signflow.protocols import kuro, miyoushe, skland, taygedo
from signflow.protocols.taygedo import _taygedo_community_ids_for_roles
from signflow.providers import (
    MIYOUSHE_PROVIDER,
    SKLAND_PROVIDER,
    TAYGEDO_PROVIDER,
    _skland_app_code,
    _taygedo_enabled_platforms,
    run_provider,
)
from signflow.results import build_skland_sign_results


def test_catalog_matches_protocol_game_ids() -> None:
    """展示清单不能和协议里的 game_biz / gameId 漂移。"""

    miyoushe_games = GAME_CATALOG["miyoushe"]
    assert [game.id for game in miyoushe_games] == list(miyoushe.GAME_CONFIG)
    # 展示名可以比协议名更完整（如补上「崩坏：」前缀），但别名不能为空。
    assert all(game.name for game in miyoushe_games)
    assert miyoushe_games[-1].name == "星布谷地"

    kuro_games = GAME_CATALOG["kuro"]
    assert [game.id for game in kuro_games] == list(kuro.GAME_CONFIG)
    assert [game.name for game in kuro_games] == [
        config["name"] for config in kuro.GAME_CONFIG.values()
    ]

    taygedo_games = GAME_CATALOG["taygedo"]
    assert [game.id for game in taygedo_games] == ["1256", "1289", "cloud"]
    assert taygedo_games[-1].name == "云异环"

    assert [game.id for game in GAME_CATALOG["skland"]] == [
        "arknights",
        "endfield",
    ]
    assert GAME_CATALOG["cloud_genshin"][0].id == "genshin"


def test_missing_switches_default_to_enabled() -> None:
    """老账号没有开关字段，或新游戏首次出现时，都应默认继续签到。"""

    assert is_game_enabled(None, "miyoushe", "hk4e_cn") is True
    assert is_game_enabled({}, "miyoushe", "hk4e_cn") is True
    assert is_game_enabled({"miyoushe:nap_cn": False}, "miyoushe", "hk4e_cn") is True
    assert is_game_enabled({"miyoushe:nap_cn": False}, "miyoushe", "nap_cn") is False


def test_effective_switches_contains_every_known_game() -> None:
    """前端拿到的是完整映射，不需要自己猜默认值。"""

    switches = effective_switches({"miyoushe:nap_cn": False})

    assert switches["miyoushe:nap_cn"] is False
    assert switches["miyoushe:hk4e_cn"] is True
    assert switches["kuro:3"] is True
    assert len(switches) == sum(len(games) for games in GAME_CATALOG.values())


def test_enabled_game_ids_filters_only_that_platform() -> None:
    switches = {
        "miyoushe:nap_cn": False,
        "miyoushe:hk4e_cn": False,
        "kuro:2": False,
    }

    assert enabled_game_ids(switches, "miyoushe") == frozenset(
        {"hkrpg_cn", "bh2_cn", "bh3_cn", "nxx_cn", "hyg_cn"}
    )
    assert enabled_game_ids(switches, "kuro") == frozenset({"3"})
    assert enabled_game_ids(switches, "taygedo") == frozenset({"1256", "1289", "cloud"})


def test_normalise_switches_rejects_unknown_keys() -> None:
    assert normalise_switches({"miyoushe:nap_cn": False}) == {"miyoushe:nap_cn": False}
    with pytest.raises(ValueError, match="未知签到游戏"):
        normalise_switches({"miyoushe:not-a-game": False})


def test_miyoushe_role_filter_uses_game_biz() -> None:
    roles = [
        {"game_biz": "hk4e_cn", "game_uid": "1"},
        {"game_biz": "nap_cn", "game_uid": "2"},
    ]

    assert miyoushe._filter_enabled_roles(roles, frozenset({"nap_cn"})) == [roles[1]]
    assert miyoushe._filter_enabled_roles(roles, None) == roles


def test_kuro_empty_token_only_reports_enabled_games() -> None:
    results = asyncio.run(kuro.kuro_sign_in("", enabled_games=frozenset({"3"})))

    assert [item["game"] for item in results] == ["鸣潮"]
    assert asyncio.run(kuro.kuro_sign_in("", enabled_games=frozenset())) == []


def test_kuro_reports_skip_when_no_signable_role(monkeypatch: Any) -> None:
    """查询成功但没有可签角色（未绑定或该游戏已关闭）时给「跳过」。"""

    async def fake_user_info(*_args: Any, **_kwargs: Any) -> dict[str, str]:
        return {"userId": "user-1", "nickName": "nick"}

    async def fake_role_list(*_args: Any, **_kwargs: Any) -> list[dict[str, str]]:
        return []

    monkeypatch.setattr(kuro, "_get_user_info", fake_user_info)
    monkeypatch.setattr(kuro, "_get_role_list", fake_role_list)

    results = asyncio.run(
        kuro.kuro_sign_in("token-value", enabled_games=frozenset({"3"}))
    )

    assert [(item["status"], item["game"]) for item in results] == [("跳过", "库街区")]
    assert "没有可签到的角色" in str(results[0]["reason"])


def test_kuro_query_error_still_reports_failure(monkeypatch: Any) -> None:
    """真正的角色查询错误仍然报失败，不能被「跳过」吃掉。"""

    async def fake_user_info(*_args: Any, **_kwargs: Any) -> dict[str, str]:
        return {"userId": "user-1", "nickName": "nick"}

    async def fake_role_list(*_args: Any, **_kwargs: Any) -> list[dict[str, str]]:
        return [{"gameId": "3", "_queryError": "接口超时"}]

    monkeypatch.setattr(kuro, "_get_user_info", fake_user_info)
    monkeypatch.setattr(kuro, "_get_role_list", fake_role_list)

    results = asyncio.run(
        kuro.kuro_sign_in("token-value", enabled_games=frozenset({"3"}))
    )

    assert [(item["status"], item["game"]) for item in results] == [("失败", "鸣潮")]
    assert "接口超时" in str(results[0]["reason"])


def test_miyoushe_reports_skip_when_bound_games_are_disabled(
    monkeypatch: Any,
) -> None:
    """米游社只开未绑定游戏时给「跳过」，而不是「未获取到可签到角色」。"""

    async def fake_roles(*_args: Any, **_kwargs: Any) -> list[dict[str, object]]:
        return [
            {
                "game_biz": "hk4e_cn",
                "region": "cn_gf01",
                "game_uid": "100000001",
                "nickname": "旅行者",
            }
        ]

    monkeypatch.setattr(miyoushe, "_get_game_roles", fake_roles)

    results = asyncio.run(
        miyoushe.miyoushe_sign_in(
            "stuid=100000001; cookie_token=token",
            coin_enabled=False,
            enabled_games=frozenset({"hyg_cn"}),
        )
    )

    assert [(item["status"], item["platform"]) for item in results] == [
        ("跳过", "米游社"),
    ]


def test_skland_app_code_follows_enabled_games() -> None:
    assert _skland_app_code(None) == "all"
    assert _skland_app_code(frozenset({"arknights", "endfield"})) == "all"
    assert _skland_app_code(frozenset({"arknights"})) == "arknights"
    assert _skland_app_code(frozenset({"endfield"})) == "endfield"
    with pytest.raises(ValueError, match="没有启用任何游戏"):
        _skland_app_code(frozenset())


def test_provider_rows_inherit_account_uid(monkeypatch: Any) -> None:
    """协议结果只认识别名/昵称：归一化要补账号 UID，完成判据才认得出这些行。"""

    async def fake_sign_in(*_args: Any, **_kwargs: Any) -> list[dict[str, object]]:
        return [
            {
                "account": "主号/原神",
                "game": "原神",
                "platform": "米游社",
                "status": "成功",
                "reward": "",
                "reason": "",
            }
        ]

    monkeypatch.setattr(miyoushe, "miyoushe_sign_in", fake_sign_in)

    run = asyncio.run(
        run_provider(
            MIYOUSHE_PROVIDER,
            "cookie",
            account_name="主号",
            account_uid="uid-1",
            enabled_games=frozenset({"hk4e_cn"}),
        )
    )

    assert [row["account_uid"] for row in run.results] == ["uid-1"]


def test_empty_platform_result_carries_account_uid(monkeypatch: Any) -> None:
    """平台没返回任何行时补的占位失败也要带账号 UID，别让它成为「别人的结果」。"""

    async def fake_sign_in(*_args: Any, **_kwargs: Any) -> list[dict[str, object]]:
        return []

    monkeypatch.setattr(miyoushe, "miyoushe_sign_in", fake_sign_in)

    run = asyncio.run(
        run_provider(
            MIYOUSHE_PROVIDER,
            "cookie",
            account_name="主号",
            account_uid="uid-1",
            enabled_games=frozenset({"hk4e_cn"}),
        )
    )

    assert [(row["status"], row["account_uid"]) for row in run.results] == [
        ("失败", "uid-1")
    ]


def test_skland_single_game_result_is_wrapped_for_normalisation() -> None:
    """只开一个游戏时，平铺结果要包成按游戏键组织的结构才能被归一化。

    协议层单游戏模式返回 `{"成功": [...], ...}`，`build_skland_sign_results` 只认
    `{"arknights": ..., "endfield": ...}`；少包这一层会把签到成功判成
    「未返回可识别的签到结果」。
    """

    flat = {
        "成功": ["a/终末地(1)"],
        "重复": [],
        "失败": [],
        "总计": 1,
        "奖励": {"a/终末地(1)": "100 玉"},
        "失败原因": {},
    }
    raw = skland.wrap_single_game_result("endfield", flat)

    assert set(raw) == {"endfield"}
    rows = build_skland_sign_results(raw, account_name="acc", account_uid="uid-1")
    assert [(row["status"], row["game"], row["reward"]) for row in rows] == [
        ("成功", "终末地", "100 玉"),
    ]


def _empty_skland_game() -> dict[str, object]:
    """协议层查询成功、但该游戏一个角色都没有时返回的结构。"""

    return {
        "成功": [],
        "重复": [],
        "失败": [],
        "总计": 0,
        "奖励": {},
        "失败原因": {},
    }


@pytest.mark.parametrize(
    ("enabled", "game_name"),
    [
        (frozenset({"arknights"}), "明日方舟"),
        (frozenset({"endfield"}), "终末地"),
    ],
)
def test_skland_empty_role_list_is_skip_not_failure(
    monkeypatch: Any, enabled: frozenset[str], game_name: str
) -> None:
    """只开 A、却只绑了 B：查询成功但空列表，必须是「跳过」而不是平台失败。

    两个方向都要覆盖：开关指向哪个游戏，查询的就是哪个游戏，回来的是正常空
    列表。平台汇总不能再补一条「未获取到可签到角色」。
    """

    app_code = next(iter(enabled))

    async def fake_sign_in(*_args: Any, **_kwargs: Any) -> dict[str, object]:
        return skland.wrap_single_game_result(app_code, _empty_skland_game())

    monkeypatch.setattr(skland, "skland_sign_in", fake_sign_in)

    run = asyncio.run(
        run_provider(
            SKLAND_PROVIDER,
            "cred",
            account_name="acc",
            account_uid="uid-1",
            enabled_games=enabled,
        )
    )

    assert [(item["status"], item["game"]) for item in run.results] == [
        ("跳过", game_name)
    ]
    assert "没有可签到的角色" in str(run.results[0]["reason"])


def test_skland_query_error_is_not_turned_into_skip() -> None:
    """真正的角色查询错误仍然是失败，不能被新的「跳过」吃掉。"""

    raw = skland.wrap_single_game_result(
        "arknights",
        {
            "成功": [],
            "重复": [],
            "失败": ["森空岛角色列表请求失败: HTTP 500"],
            "总计": 0,
            "奖励": {},
            "失败原因": {},
        },
    )

    rows = build_skland_sign_results(raw, account_name="acc", account_uid="uid-1")

    assert [(row["status"], row["game"]) for row in rows] == [("失败", "明日方舟")]
    assert "HTTP 500" in str(rows[0]["reason"])


def test_skland_all_mode_skips_only_the_game_without_roles() -> None:
    """all 模式下空的那个游戏单列「跳过」，另一侧的正常结果不受影响。"""

    raw = {
        "arknights": {
            "成功": ["a/方舟(1)"],
            "重复": [],
            "失败": [],
            "总计": 1,
            "奖励": {"a/方舟(1)": "300 玉"},
            "失败原因": {},
        },
        "endfield": _empty_skland_game(),
    }

    rows = build_skland_sign_results(raw, account_name="acc", account_uid="uid-1")

    assert [(row["status"], row["game"]) for row in rows] == [
        ("成功", "明日方舟"),
        ("跳过", "终末地"),
    ]


def test_taygedo_platforms_follow_game_switches() -> None:
    """关闭的渠道不参与结果归集：只开云异环时不该再冒出塔吉多。"""

    token = json.dumps(
        {
            "accessToken": "access-token",
            "uid": "uid-1",
            "cloudToken": "cloud-token",
            "cloudUserId": "cloud-uid",
        }
    )

    assert _taygedo_enabled_platforms(token, None) == ("塔吉多", "云异环")
    assert _taygedo_enabled_platforms(token, frozenset({"1256"})) == ("塔吉多",)
    assert _taygedo_enabled_platforms(token, frozenset({"cloud"})) == ("云异环",)
    assert _taygedo_enabled_platforms(token, frozenset({"1289", "cloud"})) == (
        "塔吉多",
        "云异环",
    )


def test_taygedo_community_filter_uses_role_game_ids() -> None:
    roles = [{"gameId": "1256"}, {"gameId": "1289"}]

    assert _taygedo_community_ids_for_roles(roles) == ("1", "2")
    assert _taygedo_community_ids_for_roles(
        roles, enabled_games=frozenset({"1289"})
    ) == ("2",)


def test_taygedo_runner_exception_only_reports_enabled_platforms(
    monkeypatch: Any,
) -> None:
    """执行器异常按当轮开关解析渠道，不得为已关闭云异环生成假失败。"""

    token = json.dumps(
        {
            "accessToken": "access-token",
            "refreshToken": "refresh-token",
            "uid": "uid-1",
            "cloudToken": "cloud-token",
            "cloudUserId": "cloud-uid",
        }
    )

    async def explode(*_args: Any, **_kwargs: Any) -> object:
        raise RuntimeError("executor crashed")

    monkeypatch.setattr(taygedo, "sign_taygedo", explode)

    community_only = asyncio.run(
        run_provider(
            TAYGEDO_PROVIDER,
            token,
            account_name="主号",
            account_uid="uid-1",
            enabled_games=frozenset({"1256"}),
        )
    )

    assert community_only.platforms == ("塔吉多",)
    assert [(row["platform"], row["status"]) for row in community_only.results] == [
        ("塔吉多", "失败")
    ]

    cloud_only = asyncio.run(
        run_provider(
            TAYGEDO_PROVIDER,
            token,
            account_name="主号",
            account_uid="uid-1",
            enabled_games=frozenset({"cloud"}),
        )
    )

    assert cloud_only.platforms == ("云异环",)
    assert [(row["platform"], row["status"]) for row in cloud_only.results] == [
        ("云异环", "失败")
    ]


class _FakeTaygedoResponse:
    status_code = 200

    def __init__(self, payload: dict[str, object]) -> None:
        self._payload = payload

    def json(self) -> dict[str, object]:
        return self._payload


class _FakeTaygedoClient:
    """记录角色查询用到的 gameId，用来确认没有把关闭的游戏塞回去。"""

    def __init__(self) -> None:
        self.queried: list[str] = []

    async def __aenter__(self) -> _FakeTaygedoClient:
        return self

    async def __aexit__(self, *_args: Any) -> bool:
        return False

    async def get(self, url: str, **kwargs: Any) -> _FakeTaygedoResponse:
        params = kwargs.get("params") or {}
        if url == taygedo.GAME_ROLES_URL:
            self.queried.append(str(params.get("gameId") or ""))
        return _FakeTaygedoResponse({"code": 0, "data": []})


def test_taygedo_role_discovery_only_queries_enabled_games(
    monkeypatch: Any,
) -> None:
    """角色发现在入口就按开启项收敛：关闭的游戏不发请求、不参与「是否查全」。"""

    client = _FakeTaygedoClient()
    monkeypatch.setattr(taygedo, "create_community_client", lambda **_kwargs: client)

    roles, complete = asyncio.run(
        taygedo._get_taygedo_game_roles_with_status(
            "token", "uid-1", "device-id", proxy=None, game_ids=("1256",)
        )
    )

    assert roles == []
    assert complete is True
    assert client.queried == ["1256"]


def test_taygedo_enabled_game_ids_follow_switches() -> None:
    assert taygedo._enabled_game_ids(None) is None
    assert taygedo._enabled_game_ids(frozenset({"1289"})) == ("1289",)
    assert taygedo._enabled_game_ids(frozenset({"cloud"})) == ()
