"""能力清单：稳定平台 ID、可选动作与附属服务状态。"""

from __future__ import annotations

import asyncio

import pytest
from _api_support import call_route, install_panel, routes_for

pytest.importorskip("auto_mas_core")


class _Services:
    """按服务名返回预设能力，模拟宿主 ServiceRegistry 的只读面。"""

    def __init__(
        self,
        *,
        notes=True,
        gacha=True,
        token=True,
        actions=None,
        cookie=False,
        cookie_fields=None,
    ):
        self._available = {
            "signflow.notes": notes,
            "signflow.gacha": gacha,
            "signflow.token": token,
            "signflow.cookie": cookie,
        }
        self._actions = actions
        self._cookie_fields = cookie_fields

    def get(self, name: str, default=None):
        if name == "signflow.token.capabilities":
            return (lambda: self._actions) if self._actions is not None else default
        if name == "signflow.cookie.fields":
            return (
                (lambda: self._cookie_fields)
                if self._cookie_fields is not None
                else default
            )
        if name in self._available and self._available[name]:
            return object()
        return default


_ACTIVE_SERVICES = None


def _patch(monkeypatch, services) -> None:
    """装上工具面板身份，并把服务表交给本次路由替身。"""

    global _ACTIVE_SERVICES
    _ACTIVE_SERVICES = services
    install_panel(monkeypatch, services)


async def get_metadata():
    """按新形态调用能力清单端点：面板身份 + 本机凭据。"""

    return await call_route(routes_for(_ACTIVE_SERVICES), "get_metadata", method="GET")


def test_metadata_reports_stable_ids_and_token_actions(monkeypatch) -> None:
    """凭据卡片按稳定 ID 出，动作来自 Token 插件而不是前端硬编码。"""

    _patch(
        monkeypatch,
        _Services(actions={"SklandToken": ("refresh",), "KuroToken": ("smsLogin",)}),
    )

    result = asyncio.run(get_metadata())

    assert result.code == 200
    by_field = {item.field: item for item in result.credentials}
    assert by_field["SklandToken"].platformId == "skland"
    assert by_field["SklandToken"].labelKey == "panel.platform.skland"
    assert by_field["SklandToken"].actions == ["refresh"]
    assert by_field["KuroToken"].actions == ["smsLogin"]
    assert by_field["MiyousheToken"].actions == []
    assert [game.id for game in by_field["MiyousheToken"].games] == [
        "hk4e_cn",
        "hkrpg_cn",
        "nap_cn",
        "bh2_cn",
        "bh3_cn",
        "nxx_cn",
        "hyg_cn",
    ]
    assert by_field["MiyousheToken"].games[-1].name == "星布谷地"
    assert [game.id for game in by_field["CloudGenshinToken"].games] == ["genshin"]
    assert result.features == {
        "notes": "ready",
        "gacha": "ready",
        "token": "ready",
        "cookie": "unavailable",
    }


def test_metadata_hides_actions_when_token_plugin_is_old(monkeypatch) -> None:
    """旧 Token 插件没有能力服务时仍报告 ready，但动作留空。"""

    _patch(monkeypatch, _Services(actions=None))

    result = asyncio.run(get_metadata())

    assert result.features["token"] == "ready"
    assert all(item.actions == [] for item in result.credentials)


def test_metadata_marks_missing_companions_unavailable(monkeypatch) -> None:
    """附属插件缺失只影响对应功能区，平台卡片仍然可读。"""

    _patch(monkeypatch, _Services(notes=False, gacha=False, token=False))

    result = asyncio.run(get_metadata())

    assert result.features == {
        "notes": "unavailable",
        "gacha": "unavailable",
        "token": "unavailable",
        "cookie": "unavailable",
    }
    assert len(result.credentials) == 5
