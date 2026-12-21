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

"""平台协议契约探针：平台实现已在插件内，入口函数不能被改名或删掉。"""

from __future__ import annotations

import inspect

import pytest
from signflow import providers
from signflow.protocols import cloud_genshin, kuro, miyoushe, skland, taygedo


def _param_names(function: object) -> list[str]:
    return list(inspect.signature(function).parameters)


def test_local_protocols_expose_sign_entrypoints() -> None:
    """入口不仅存在，参数名与顺序也是调用方和回调依赖的契约。"""

    assert _param_names(skland.skland_sign_in) == [
        "token",
        "app_code",
        "proxy",
        "on_credential_update",
    ]
    assert _param_names(miyoushe.miyoushe_sign_in) == [
        "cookie",
        "proxy",
        "account_name",
        "account_uid",
        "on_credential_update",
        "coin_enabled",
        "coin_blocked_on",
        "on_coin_blocked",
        "device_id",
        "device_fp",
        "enabled_games",
    ]
    assert _param_names(miyoushe.merge_miyoushe_cookie_update) == [
        "cookie",
        "updated_cookie",
    ]
    assert _param_names(kuro.kuro_sign_in) == ["token", "proxy", "enabled_games"]
    assert _param_names(taygedo.sign_taygedo) == [
        "raw",
        "proxy",
        "on_credential_update",
        "enabled_games",
    ]
    assert _param_names(taygedo.parse_taygedo_credential) == ["raw"]
    assert _param_names(taygedo.validate_taygedo_credential) == ["raw"]
    assert _param_names(taygedo.serialize_taygedo_credential) == ["credential"]
    assert _param_names(cloud_genshin.cloud_genshin_sign_in) == [
        "token",
        "account_name",
        "account_uid",
        "proxy",
    ]


def test_protocol_entrypoints_are_async_where_callers_await() -> None:
    for function in (
        skland.skland_sign_in,
        miyoushe.miyoushe_sign_in,
        kuro.kuro_sign_in,
        taygedo.sign_taygedo,
        cloud_genshin.cloud_genshin_sign_in,
    ):
        assert inspect.iscoroutinefunction(function)


def test_protocols_no_longer_import_host_modules() -> None:
    """平台实现必须自包含；再出现 app.* 依赖说明移植漏了。"""

    import inspect

    for module in (skland, miyoushe, kuro, taygedo, cloud_genshin):
        source = inspect.getsource(module)
        assert "from app." not in source
        assert "import app." not in source


@pytest.mark.parametrize(
    "module_name",
    ["skland", "miyoushe", "miyoushe_qr", "kuro", "taygedo", "cloud_genshin"],
)
def test_registry_covers_every_platform_module(module_name: str) -> None:
    import importlib

    module = importlib.import_module(f"signflow.protocols.{module_name}")
    assert module.__name__.startswith("signflow.protocols.")


def test_registry_token_fields() -> None:
    assert set(providers.PROVIDERS_BY_TOKEN_FIELD) == {
        "SklandToken",
        "MiyousheToken",
        "CloudGenshinToken",
        "KuroToken",
        "TaygedoToken",
    }
    assert providers.PROVIDERS_BY_TOKEN_FIELD == {
        provider.token_field: provider for provider in providers.PROVIDERS
    }
    assert len(providers.PROVIDERS_BY_TOKEN_FIELD) == len(providers.PROVIDERS)


def test_provider_registry_entries_are_wired_to_their_protocol() -> None:
    """每个平台注册项的执行器必须真的接到对应协议模块，而不是空壳占位。"""

    expected = {
        "skland": "from .protocols import skland",
        "miyoushe": "from .protocols import miyoushe",
        "cloud_genshin": "from .protocols import cloud_genshin",
        "kuro": "from .protocols import kuro",
        "taygedo": "from .protocols import taygedo",
    }
    platform_ids = [provider.platform_id for provider in providers.PROVIDERS]
    assert sorted(platform_ids) == sorted(expected)
    for provider in providers.PROVIDERS:
        assert callable(provider.runner)
        assert callable(provider.resolve_platforms)
        assert callable(provider.error_game)
        assert provider.games == providers.GAME_CATALOG[provider.platform_id]
        source = inspect.getsource(provider.runner)
        assert expected[provider.platform_id] in source
