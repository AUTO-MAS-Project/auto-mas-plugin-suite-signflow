#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2024-2025 DLmaster361
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as
#   published by the Free Software Foundation, either version 3 of
#   the License, or (at your option) any later version.

#   SignFlow is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty
#   of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
#   GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with SignFlow. If not, see <https://www.gnu.org/licenses/>.

#   Contact: DLmaster_361@163.com
"""写接口守卫：只放行本机来源，面板身份要么不带、要么自洽。"""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from signflow.api import require_host_ui, router
from starlette.requests import Request


def _request(
    *,
    client: tuple[str, int] | None = ("127.0.0.1", 54321),
    headers: dict[str, str] | None = None,
) -> Request:
    """按需拼一个最小 scope，只覆盖守卫会读的字段。"""

    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/plugin/signflow/token/refresh",
            "headers": [
                (key.lower().encode(), value.encode())
                for key, value in (headers or {}).items()
            ],
            "client": client,
        }
    )


def test_remote_client_is_rejected() -> None:
    """非本机来源一律拒绝，避免后端被局域网内其它机器调用。"""

    with pytest.raises(HTTPException) as error:
        require_host_ui(_request(client=("192.168.1.20", 50000)))

    assert error.value.status_code == 403


def test_local_request_without_headers_passes() -> None:
    """宿主页面本身不发面板头，不能因为缺头就把现有页面挡掉。"""

    require_host_ui(_request())


def test_foreign_origin_is_rejected() -> None:
    """跨站页面即使打到本机也要拒绝。"""

    with pytest.raises(HTTPException):
        require_host_ui(_request(headers={"Origin": "https://example.com"}))


def test_loopback_origin_passes() -> None:
    """本机前端（含 Vite 代理）换端口仍属本机，放行。"""

    require_host_ui(_request(headers={"Origin": "http://127.0.0.1:5173"}))


def test_other_plugin_identity_is_rejected() -> None:
    """面板身份指向别的插件时拒绝，防止跨插件误用写端点。"""

    with pytest.raises(HTTPException):
        require_host_ui(_request(headers={"X-Plugin-Ui-Provider": "signflow-token"}))


def test_partial_panel_headers_are_rejected() -> None:
    """只带 Page/Activation 却不带 Provider，说明调用方不是宿主桥。"""

    with pytest.raises(HTTPException):
        require_host_ui(_request(headers={"X-Plugin-Ui-Page": "gamesign"}))


def test_complete_panel_identity_passes() -> None:
    """宿主桥转发的完整身份可以放行。"""

    require_host_ui(
        _request(
            headers={
                "X-Plugin-Ui-Provider": "signflow",
                "X-Plugin-Ui-Activation": "activation",
                "X-Plugin-Ui-Page": "gamesign",
            }
        )
    )


def test_all_routes_carry_the_guard() -> None:
    """读写端点都要挂守卫，防止以后加路由时漏掉。"""

    guarded = {
        route.path
        for route in router.routes
        if any(
            getattr(item.dependency, "__name__", "") == "require_host_ui"
            for item in route.dependencies
        )
    }

    assert guarded == {
        "/api/plugin/signflow/metadata",
        "/api/plugin/signflow/notes/query",
        "/api/plugin/signflow/gacha/games",
        "/api/plugin/signflow/gacha/query",
        "/api/plugin/signflow/gacha/fetch",
        "/api/plugin/signflow/token/status",
        "/api/plugin/signflow/token/refresh",
        "/api/plugin/signflow/token/login/open",
        "/api/plugin/signflow/token/login/send",
        "/api/plugin/signflow/token/login/submit",
        "/api/plugin/signflow/token/qr/create",
        "/api/plugin/signflow/token/qr/check",
        "/api/plugin/signflow/token/qr/save",
        "/api/plugin/signflow/token/password/login",
        "/api/plugin/signflow/accounts",
        "/api/plugin/signflow/accounts/{account_uid}",
        "/api/plugin/signflow/sign/run",
        "/api/plugin/signflow/sign/result",
        "/api/plugin/signflow/cookie/acquire",
    }
