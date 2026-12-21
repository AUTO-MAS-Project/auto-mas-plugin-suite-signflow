#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2024-2025 DLmaster361
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as published
#   by the Free Software Foundation, either version 3 of the License, or
#   (at your option) any later version.

#   SignFlow is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty of
#   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
#   GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with SignFlow. If not, see <https://www.gnu.org/licenses/>.

#   Contact: DLmaster_361@163.com
"""可选的 Cookie 获取插件：只暴露能力清单与“取回草稿”的接口。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from _api_support import call_route, install_panel, routes_for
from signflow.api import CookieAcquireIn

pytest.importorskip("auto_mas_core")


class _Services:
    """按服务名返回预设能力，模拟宿主 ServiceRegistry 的只读面。"""

    def __init__(self, *, cookie=None, fields=None) -> None:
        self._cookie = cookie
        self._fields = fields

    def get(self, name: str, default=None):
        if name == "signflow.cookie.fields":
            return (lambda: self._fields) if self._fields is not None else default
        if name == "signflow.cookie":
            return self._cookie
        if name == "signflow.token.capabilities":
            return lambda: {"SklandToken": ("refresh",)}
        if name in {"signflow.notes", "signflow.gacha", "signflow.token"}:
            return object()
        if name == "signflow.community.writable":
            return lambda: ""
        return default


_ACTIVE_SERVICES = None


def _patch(monkeypatch, services) -> None:
    """装上工具面板身份，并把服务表交给本次路由替身。"""

    global _ACTIVE_SERVICES
    _ACTIVE_SERVICES = services
    install_panel(monkeypatch, services)


async def get_metadata():
    return await call_route(routes_for(_ACTIVE_SERVICES), "get_metadata", method="GET")


async def acquire_cookie_value(payload: CookieAcquireIn):
    return await call_route(
        routes_for(_ACTIVE_SERVICES),
        "acquire_cookie_value",
        body=payload.model_dump(),
    )


def _acquire(field: str = "SklandToken"):
    return asyncio.run(acquire_cookie_value(CookieAcquireIn(field=field)))


def test_metadata_marks_cookie_ready_and_lists_supported_fields(monkeypatch) -> None:
    """只有装了获取插件且声明支持该字段时，凭据卡片才出现获取动作。"""

    _patch(
        monkeypatch,
        _Services(
            cookie=SimpleNamespace(acquire=lambda field: "cookie-value"),
            fields=["MiyousheToken"],
        ),
    )

    result = asyncio.run(get_metadata())

    by_field = {item.field: item for item in result.credentials}
    assert result.features["cookie"] == "ready"
    assert by_field["MiyousheToken"].actions == ["cookie"]
    assert by_field["SklandToken"].actions == ["refresh"]
    assert "cookie" not in by_field["KuroToken"].actions


def test_metadata_accepts_cookie_plugin_without_field_declaration(monkeypatch) -> None:
    """只装获取插件、没声明字段清单时，所有平台的凭据都保留入口。"""

    _patch(monkeypatch, _Services(cookie=lambda field: "cookie-value"))

    result = asyncio.run(get_metadata())

    assert all("cookie" in item.actions for item in result.credentials)


def test_acquire_cookie_requires_plugin(monkeypatch) -> None:
    """未安装获取插件时返回可读错误，不尝试自行抓取 Cookie。"""

    _patch(monkeypatch, _Services())

    result = _acquire()

    assert result.code == 400
    assert result.message == "Cookie 获取插件未启用"
    assert result.values == {}


def test_acquire_cookie_returns_draft_values(monkeypatch) -> None:
    """获取结果只回到当前弹窗的草稿，不在这里落盘。"""

    _patch(
        monkeypatch,
        _Services(cookie=SimpleNamespace(acquire=lambda field: f"value-for-{field}")),
    )

    result = _acquire("MiyousheToken")

    assert result.code == 200
    assert result.message == "Cookie 已获取"
    assert result.field == "MiyousheToken"
    assert result.values == {"MiyousheToken": "value-for-MiyousheToken"}


def test_acquire_cookie_only_returns_requested_field(monkeypatch) -> None:
    """单字段契约：插件顺带返回的其它有效凭据也不能混进本次响应。"""

    class _Cookie:
        def acquire(self, field: str):
            return {
                "SklandToken": "skland-cookie",
                "NotAField": "ignored",
                "KuroToken": "another-cookie",
            }

    _patch(monkeypatch, _Services(cookie=_Cookie()))

    result = _acquire("SklandToken")

    assert result.code == 200
    assert result.values == {"SklandToken": "skland-cookie"}


def test_acquire_cookie_supports_awaitable_service(monkeypatch) -> None:
    """获取动作可能来自异步插件，接口要等它返回。"""

    class _Cookie:
        async def acquire(self, field: str):
            return "async-cookie"

    _patch(monkeypatch, _Services(cookie=_Cookie()))

    result = _acquire()

    assert result.code == 200
    assert result.values == {"SklandToken": "async-cookie"}


def test_acquire_cookie_rejects_unknown_field(monkeypatch) -> None:
    """不认识的上游字段不转交给获取插件。"""

    _patch(monkeypatch, _Services(cookie=lambda field: "cookie-value"))

    result = _acquire("NotAField")

    assert result.code == 400


def test_acquire_cookie_maps_empty_result_to_readable_error(monkeypatch) -> None:
    """插件没取到值时给出可重试提示，不写回空凭据。"""

    _patch(monkeypatch, _Services(cookie=lambda field: "   "))

    result = _acquire()

    assert result.code == 400
    assert result.field == ""
    assert result.values == {}
    assert "未获取到该凭据" in result.message


def test_acquire_cookie_hides_plugin_exception_details(monkeypatch, caplog) -> None:
    """第三方异常可能带 Cookie 原文，既不回给面板也不写进日志。"""

    secret = "cookie=super-secret-value"

    def _fail(field: str):
        raise ValueError(f"解析失败：{secret}")

    _patch(monkeypatch, _Services(cookie=_fail))
    with caplog.at_level("WARNING", logger="SignFlow 社区 API"):
        result = _acquire()

    assert result.code == 500
    assert result.message == "获取 Cookie 失败，请稍后重试"
    assert secret not in result.message
    assert secret not in caplog.text

    def _crash(field: str):
        raise RuntimeError(f"boom {secret}")

    _patch(monkeypatch, _Services(cookie=_crash))
    with caplog.at_level("WARNING", logger="SignFlow 社区 API"):
        result = _acquire()
    assert result.code == 500
    assert result.message == "获取 Cookie 失败，请稍后重试"
    assert secret not in caplog.text


def test_metadata_ignores_non_callable_cookie_service(monkeypatch) -> None:
    """服务存在但不可调用时不能发布获取动作，否则按钮点下去必然失败。"""

    _patch(monkeypatch, _Services(cookie=SimpleNamespace(acquire="not-callable")))

    result = asyncio.run(get_metadata())

    assert result.features["cookie"] == "unavailable"
    assert all("cookie" not in item.actions for item in result.credentials)


def test_metadata_disables_cookie_when_fields_declaration_is_broken(
    monkeypatch,
) -> None:
    """字段声明异常或格式不对时不能退回「支持全部字段」。"""

    class _BrokenFields:
        def __call__(self):
            raise RuntimeError("boom")

    class _ServicesBroken(_Services):
        def get(self, name: str, default=None):
            if name == "signflow.cookie.fields":
                return _BrokenFields()
            return super().get(name, default)

    _patch(
        monkeypatch,
        _ServicesBroken(cookie=SimpleNamespace(acquire=lambda field: "cookie-value")),
    )
    result = asyncio.run(get_metadata())
    assert result.features["cookie"] == "unavailable"
    assert all("cookie" not in item.actions for item in result.credentials)
    assert _acquire().code == 500

    _patch(
        monkeypatch,
        _Services(
            cookie=SimpleNamespace(acquire=lambda field: "cookie-value"), fields=123
        ),
    )
    result = asyncio.run(get_metadata())
    assert result.features["cookie"] == "unavailable"
    assert _acquire().code == 500


def test_acquire_cookie_respects_declared_fields(monkeypatch) -> None:
    """声明只支持米游社时，直接请求森空岛也不能转交给获取插件。"""

    calls: list[str] = []

    def _acquire_stub(field: str):
        calls.append(field)
        return "cookie-value"

    _patch(
        monkeypatch,
        _Services(
            cookie=SimpleNamespace(acquire=_acquire_stub),
            fields=["MiyousheToken"],
        ),
    )

    result = _acquire("SklandToken")

    assert result.code == 400
    assert result.message == "Cookie 获取插件不支持该凭据"
    assert calls == []
