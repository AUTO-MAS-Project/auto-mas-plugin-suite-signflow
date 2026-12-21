#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2024-2025 DLmaster361
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as published
#   by the Free Software Foundation, either version 3 of the License, or
#   (at your option) any later version.

#   SignFlow is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty
#   of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
#   GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with SignFlow. If not, see <https://www.gnu.org/licenses/>.

#   Contact: DLmaster_361@163.com
"""本机工具面板接口的测试支承：构造 Request、面板身份与替身服务。

接口改为 `@plugin_route(..., local_tool=True)` 后，处理器只接收 `request`，
入参从 JSON 请求体解析；这里统一拼请求并装好面板挂载状态与凭据验签，测试
只需关心业务分支。
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from fastapi import Request
from signflow import api as api_module
from signflow.api import SignFlowRoutes

PLUGIN_ID = "signflow"
ACTIVATION = "activation-1"
PAGE = "workbench"
PROOF = "1700000000.signed"
LOCAL_HOST = "127.0.0.1"


def panel_headers(**overrides: str | None) -> dict[str, str]:
    """工具面板请求应带的身份与凭据头；传 None 可删掉某一项。"""

    headers: dict[str, str | None] = {
        "Origin": "http://127.0.0.1:36164",
        "X-Plugin-Ui-Provider": PLUGIN_ID,
        "X-Plugin-Ui-Activation": ACTIVATION,
        "X-Plugin-Ui-Page": PAGE,
        "X-MAS-Local-Tool": PROOF,
    }
    headers.update(overrides)
    return {key: value for key, value in headers.items() if value is not None}


def default_frontend() -> SimpleNamespace:
    """当前启用实例的挂载信息：声明 tools/workbench 绑定。"""

    return SimpleNamespace(
        activation_id=ACTIVATION,
        bindings=[SimpleNamespace(surface="tools", page=PAGE)],
    )


def make_request(
    method: str = "POST",
    path: str = "/api/plugin/signflow/test",
    *,
    json_body: Any = None,
    raw_body: bytes | None = None,
    headers: dict[str, str] | None = None,
    client: tuple[str, int] | None = (LOCAL_HOST, 54321),
) -> Request:
    """拼一个最小 Starlette Request；给了 json_body 就按 JSON 发送。"""

    body = (
        raw_body
        if raw_body is not None
        else (b"" if json_body is None else json.dumps(json_body).encode("utf-8"))
    )
    merged: dict[str, str] = {"host": "127.0.0.1:36164"}
    merged.update(headers or {})
    if body:
        merged.setdefault("content-type", "application/json")
        merged["content-length"] = str(len(body))

    async def receive() -> dict[str, object]:
        return {"type": "http.request", "body": body, "more_body": False}

    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": method,
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "root_path": "",
        "scheme": "http",
        "server": ("127.0.0.1", 36164),
        "client": client,
        "headers": [
            (key.lower().encode("latin-1"), value.encode("latin-1"))
            for key, value in merged.items()
        ],
    }
    return Request(scope, receive)


def install_panel(
    monkeypatch: Any,
    services: Any,
    *,
    mounted: Any = None,
) -> None:
    """把 api 模块看到的面板世界装好：服务表、挂载状态与本机工具凭据验签。

    `mounted` 是 `Plugin.mounted_frontend(name)` 的替身，缺省返回 tools 绑定的
    当前实例；验证挂载缺失时可传返回 None 或抛异常的函数。
    """

    mount = mounted if mounted is not None else (lambda name: default_frontend())
    monkeypatch.setattr(
        api_module,
        "Plugin",
        SimpleNamespace(services=services, mounted_frontend=mount),
    )
    monkeypatch.setattr(
        api_module,
        "authenticated_local_tool",
        lambda plugin, activation, page, proof: (
            plugin == PLUGIN_ID
            and activation == ACTIVATION
            and page == PAGE
            and proof == PROOF
        ),
    )


def routes_for(services: Any) -> SignFlowRoutes:
    """构造只带服务解析器的路由替身，等同于插件实例的本机接口面。"""

    routes = SignFlowRoutes()
    routes.services = services
    return routes


async def call_route(
    routes: SignFlowRoutes,
    name: str,
    *,
    body: Any = None,
    method: str = "POST",
    headers: dict[str, str] | None = None,
    raw_body: bytes | None = None,
    client: tuple[str, int] | None = (LOCAL_HOST, 54321),
) -> Any:
    """用工具面板身份调用一个路由方法并返回结果；异常由调用方断言。"""

    request = make_request(
        method,
        path=f"/api/plugin/signflow/{name}",
        json_body=body,
        raw_body=raw_body,
        headers=panel_headers(**(headers or {})),
        client=client,
    )
    return await getattr(routes, name)(request)
