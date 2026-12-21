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
"""工具页接口守卫：仅带本机工具凭据的面板请求放行，写接口还需配置未锁定。

路由统一用 `@plugin_route(..., local_tool=True)` 声明，宿主网关负责本机来源、
工具页绑定激活与 `X-MAS-Local-Tool` 短期证明；这里锁住两层约定：处理器里
仍要再调 `require_host_ui`（fail-closed，含挂载状态一致性），写接口还要调
`require_unlocked`（锁状态读不到时按不可写处理）。
"""

from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from signflow import api as api_module
from signflow.api import SignFlowRoutes, require_host_ui, require_unlocked
from starlette.requests import Request

_ACTIVATION = "activation-1"
_PAGE = "workbench"
_PROOF = "1700000000.signed"
_DENIED = "此接口只允许本机工具面板调用"
_LOCK_UNKNOWN = "无法确认配置锁定状态，请稍后重试"
_MOUNT_UNKNOWN = "无法确认插件面板挂载状态，请稍后重试"

_READABLE = {
    ("POST", "/notes/query"),
    ("GET", "/metadata"),
    ("GET", "/gacha/games"),
    ("POST", "/gacha/query"),
    ("POST", "/token/status"),
    ("GET", "/accounts"),
    ("GET", "/sign/result"),
}
_WRITABLE = {
    ("POST", "/cookie/acquire"),
    ("POST", "/gacha/fetch"),
    ("POST", "/token/refresh"),
    ("POST", "/token/login/open"),
    ("POST", "/token/login/send"),
    ("POST", "/token/login/submit"),
    ("POST", "/token/login/cancel"),
    ("POST", "/token/qr/create"),
    ("POST", "/token/qr/check"),
    ("POST", "/token/qr/save"),
    ("POST", "/token/password/login"),
    ("POST", "/accounts"),
    ("POST", "/accounts/update"),
    ("POST", "/accounts/delete"),
    ("POST", "/sign/run"),
}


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


def _panel_headers(**overrides: str | None) -> dict[str, str]:
    """完整的工具面板身份与凭据请求头，测试按需覆盖或删除单项。"""

    headers: dict[str, str | None] = {
        "X-Plugin-Ui-Provider": "signflow",
        "X-Plugin-Ui-Activation": _ACTIVATION,
        "X-Plugin-Ui-Page": _PAGE,
        "X-MAS-Local-Tool": _PROOF,
    }
    headers.update(overrides)
    return {key: value for key, value in headers.items() if value is not None}


def _frontend(
    *,
    activation: str = _ACTIVATION,
    bindings: list[SimpleNamespace] | None = None,
) -> SimpleNamespace:
    """当前启用实例的挂载信息，默认声明 tools/workbench 绑定。"""

    return SimpleNamespace(
        activation_id=activation,
        bindings=bindings
        if bindings is not None
        else [SimpleNamespace(surface="tools", page=_PAGE)],
    )


class _Services:
    """只暴露 get/require 的服务表替身，供写锁与能力查询使用。"""

    def __init__(self, services: dict[str, object] | None = None) -> None:
        self._services = services or {}

    def get(self, name: str, default: object = None) -> object:
        return self._services.get(name, default)

    def require(self, name: str) -> object:
        service = self._services.get(name)
        if service is None:
            from auto_mas_core import PluginError

            raise PluginError(f"服务未注册: {name}")
        return service


def _install(
    monkeypatch: pytest.MonkeyPatch,
    *,
    frontend: SimpleNamespace | None | str = "default",
    proof_ok: bool = True,
    services: dict[str, object] | None = None,
) -> list[tuple[str, str, str, str]]:
    """替换宿主单例与凭据校验，返回凭据校验收到的参数记录。"""

    seen: list[tuple[str, str, str, str]] = []

    def mounted(name: str) -> SimpleNamespace | None:
        assert name == "signflow"
        return _frontend() if frontend == "default" else frontend

    def authenticate(plugin: str, activation: str, page: str, proof: str) -> bool:
        seen.append((plugin, activation, page, proof))
        return proof_ok

    monkeypatch.setattr(
        api_module,
        "Plugin",
        SimpleNamespace(services=_Services(services), mounted_frontend=mounted),
    )
    monkeypatch.setattr(api_module, "authenticated_local_tool", authenticate)
    return seen


def test_remote_client_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """非本机来源一律拒绝，避免后端被局域网内其它机器调用。"""

    _install(monkeypatch)
    with pytest.raises(HTTPException) as error:
        require_host_ui(
            _request(
                client=("192.168.1.20", 50000),
                headers=_panel_headers(),
            )
        )

    assert error.value.status_code == 403
    assert error.value.detail == "此接口只允许本机调用"


def test_local_request_without_panel_proof_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """本机来源但没有任何面板凭据（例如普通 fetch 或远程网页）不予放行。"""

    seen = _install(monkeypatch)
    with pytest.raises(HTTPException) as error:
        require_host_ui(_request())

    assert error.value.status_code == 403
    assert error.value.detail == _DENIED
    assert seen == []


def test_foreign_origin_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """跨站页面即使打到本机也要拒绝。"""

    _install(monkeypatch)
    with pytest.raises(HTTPException) as error:
        require_host_ui(_request(headers=_panel_headers(Origin="https://example.com")))

    assert error.value.status_code == 403
    assert error.value.detail == "请求来源不受信任"


def test_loopback_origin_with_proof_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    """本机前端（含 Vite 代理）换端口仍属本机，带有效凭据时放行。"""

    _install(monkeypatch)
    require_host_ui(_request(headers=_panel_headers(Origin="http://127.0.0.1:5173")))


def test_other_plugin_identity_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """面板身份指向别的插件时拒绝，防止跨插件误用接口。"""

    seen = _install(monkeypatch)
    with pytest.raises(HTTPException) as error:
        require_host_ui(
            _request(
                headers=_panel_headers(**{"X-Plugin-Ui-Provider": "signflow-token"})
            )
        )

    assert error.value.status_code == 403
    assert error.value.detail == _DENIED
    assert seen == []


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({"X-Plugin-Ui-Page": _PAGE}, id="page-only"),
        pytest.param({"X-Plugin-Ui-Activation": _ACTIVATION}, id="activation-only"),
        pytest.param({"X-Plugin-Ui-Provider": "signflow"}, id="provider-only"),
        pytest.param(
            {
                "X-Plugin-Ui-Provider": "signflow",
                "X-Plugin-Ui-Activation": _ACTIVATION,
                "X-Plugin-Ui-Page": _PAGE,
            },
            id="missing-proof",
        ),
    ],
)
def test_incomplete_panel_identity_is_rejected(
    monkeypatch: pytest.MonkeyPatch, headers: dict[str, str]
) -> None:
    """面板身份缺项或不带本机凭据时拒绝，且不调用凭据校验。"""

    seen = _install(monkeypatch)
    with pytest.raises(HTTPException) as error:
        require_host_ui(_request(headers=headers))

    assert error.value.status_code == 403
    assert error.value.detail == _DENIED
    assert seen == []


def test_invalid_proof_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """凭据签名或时间戳不通过时拒绝，并确认校验参数与宿主网关一致。"""

    seen = _install(monkeypatch, proof_ok=False)
    with pytest.raises(HTTPException) as error:
        require_host_ui(_request(headers=_panel_headers()))

    assert error.value.status_code == 403
    assert error.value.detail == _DENIED
    assert seen == [("signflow", _ACTIVATION, _PAGE, _PROOF)]


def test_complete_panel_identity_with_proof_passes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """宿主工具页转发的完整身份与有效凭据放行。"""

    seen = _install(monkeypatch)
    require_host_ui(_request(headers=_panel_headers()))

    assert seen == [("signflow", _ACTIVATION, _PAGE, _PROOF)]


def test_unmounted_plugin_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """插件未启用或面板尚未挂载时不接受任何凭据。"""

    seen = _install(monkeypatch, frontend=None)
    with pytest.raises(HTTPException) as error:
        require_host_ui(_request(headers=_panel_headers()))

    assert error.value.status_code == 403
    assert error.value.detail == _DENIED
    assert seen == []


def test_missing_mount_lookup_capability_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """宿主取不到挂载查询能力时 fail-closed 回 503，不退回「只验签名」。"""

    seen: list[tuple[str, str, str, str]] = []

    def authenticate(plugin: str, activation: str, page: str, proof: str) -> bool:
        seen.append((plugin, activation, page, proof))
        return True

    monkeypatch.setattr(api_module, "Plugin", SimpleNamespace(services=_Services()))
    monkeypatch.setattr(api_module, "authenticated_local_tool", authenticate)

    with pytest.raises(HTTPException) as error:
        require_host_ui(_request(headers=_panel_headers()))

    assert error.value.status_code == 503
    assert error.value.detail == _MOUNT_UNKNOWN
    assert seen == []


def test_mount_lookup_failure_is_rejected_with_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """读取挂载状态抛异常时同样 503 拒绝，不把异常兜成放行。"""

    def broken(name: str) -> SimpleNamespace | None:
        raise RuntimeError("mount lookup failed")

    monkeypatch.setattr(
        api_module,
        "Plugin",
        SimpleNamespace(services=_Services(), mounted_frontend=broken),
    )
    monkeypatch.setattr(api_module, "authenticated_local_tool", lambda *args: True)

    with pytest.raises(HTTPException) as error:
        require_host_ui(_request(headers=_panel_headers()))

    assert error.value.status_code == 503
    assert error.value.detail == _MOUNT_UNKNOWN


def test_page_outside_tools_bindings_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """页面不在 manifest 的 tools 绑定中（例如旧社区页名）时拒绝。"""

    seen = _install(monkeypatch)
    with pytest.raises(HTTPException) as error:
        require_host_ui(
            _request(headers=_panel_headers(**{"X-Plugin-Ui-Page": "gamesign"}))
        )

    assert error.value.status_code == 403
    assert error.value.detail == _DENIED
    assert seen == []


def test_non_tools_binding_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """即使页面名存在，只有 tools 绑定页可调用本机工具接口。"""

    seen = _install(
        monkeypatch,
        frontend=_frontend(bindings=[SimpleNamespace(surface="settings", page=_PAGE)]),
    )
    with pytest.raises(HTTPException) as error:
        require_host_ui(_request(headers=_panel_headers()))

    assert error.value.status_code == 403
    assert error.value.detail == _DENIED
    assert seen == []


def test_stale_activation_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """重载后旧 activation 的凭据不能借用当前启用实例。"""

    seen = _install(monkeypatch)
    with pytest.raises(HTTPException) as error:
        require_host_ui(
            _request(
                headers=_panel_headers(**{"X-Plugin-Ui-Activation": "activation-old"})
            )
        )

    assert error.value.status_code == 403
    assert error.value.detail == _DENIED
    assert seen == []


def test_real_host_mount_and_proof_follow_host_format(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """用真实宿主挂载清单与宿主签名器生成的凭据走通守卫，确认两边格式一致。"""

    from hmac import digest
    from pathlib import Path
    from time import time

    import signflow
    from app.core import local_control_auth
    from app.plugin.calls import CallGate
    from app.plugin.frontend import MountedFrontend

    package = Path(signflow.__file__).resolve().parent
    mounted = MountedFrontend.load(
        package,
        "signflow",
        None,
        None,
        CallGate(),
        **(
            {"tool": True}
            if "tool" in inspect.signature(MountedFrontend.load).parameters
            else {}
        ),
    )
    assert mounted is not None and mounted.diagnostics == []
    monkeypatch.setattr(local_control_auth, "_control_token", "host-test-secret")
    monkeypatch.setattr(
        api_module,
        "Plugin",
        SimpleNamespace(
            services=_Services(),
            mounted_frontend=lambda name: mounted if name == "signflow" else None,
        ),
    )
    # 使用宿主真实的签名校验，而不是测试替身；凭据按宿主格式手工签发。
    monkeypatch.setattr(
        api_module,
        "authenticated_local_tool",
        local_control_auth.authenticated_local_tool,
    )
    issued = str(int(time()))
    payload = "\n".join(
        ("local-tool-v1", "signflow", mounted.activation_id, _PAGE, issued)
    ).encode()
    proof = issued + "." + digest(b"host-test-secret", payload, "sha256").hex()
    headers = _panel_headers(
        **{
            "X-Plugin-Ui-Activation": mounted.activation_id,
            "X-MAS-Local-Tool": proof,
        }
    )
    require_host_ui(_request(headers=headers))

    # 真实清单只登记了 tools/workbench：旧页面或过期激活都不能借用。
    with pytest.raises(HTTPException) as error:
        require_host_ui(
            _request(headers=_panel_headers(**{"X-Plugin-Ui-Page": "gamesign"}))
        )
    assert error.value.status_code == 403
    with pytest.raises(HTTPException) as error:
        require_host_ui(
            _request(
                headers=_panel_headers(**{"X-Plugin-Ui-Activation": "activation-stale"})
            )
        )
    assert error.value.status_code == 403


def test_write_lock_reason_blocks_writes() -> None:
    """插件配置锁定时写接口返回 409 与可读原因。"""

    reason = "签到设置已锁定，暂时无法修改"
    services = _Services({"signflow.community.writable": lambda: reason})
    with pytest.raises(HTTPException) as error:
        asyncio.run(require_unlocked(services))

    assert error.value.status_code == 409
    assert error.value.detail == reason


def test_async_write_lock_service_blocks_writes() -> None:
    """异步写锁服务同样生效（插件按同步或异步实现都能接入）。"""

    async def locked() -> str:
        return "工具配置已锁定，暂时无法修改"

    services = _Services({"signflow.community.writable": locked})
    with pytest.raises(HTTPException) as error:
        asyncio.run(require_unlocked(services))

    assert error.value.status_code == 409
    assert error.value.detail == "工具配置已锁定，暂时无法修改"


def test_unlocked_writes_pass() -> None:
    """写锁服务返回空串时写接口放行。"""

    services = _Services({"signflow.community.writable": lambda: ""})
    asyncio.run(require_unlocked(services))


def test_missing_write_lock_service_rejects_writes() -> None:
    """写锁服务缺失时 fail-closed 回 503，不能放行写操作。"""

    with pytest.raises(HTTPException) as error:
        asyncio.run(require_unlocked(_Services({})))

    assert error.value.status_code == 503
    assert error.value.detail == _LOCK_UNKNOWN


def test_write_lock_lookup_failure_returns_503() -> None:
    """写锁状态读取异常时返回 503，不把内部异常兜成 500 或放行。"""

    def broken() -> str:
        raise RuntimeError("boom")

    services = _Services({"signflow.community.writable": broken})
    with pytest.raises(HTTPException) as error:
        asyncio.run(require_unlocked(services))

    assert error.value.status_code == 503
    assert error.value.detail == _LOCK_UNKNOWN


def _declared_routes() -> list[tuple[str, tuple[str, ...], bool, object]]:
    """收集 SignFlowRoutes 上每个 @plugin_route 声明的 (路径, 方法, local_tool, 处理器)。"""

    declared: list[tuple[str, tuple[str, ...], bool, object]] = []
    for name in dir(SignFlowRoutes):
        if name.startswith("_"):
            continue
        handler = getattr(SignFlowRoutes, name)
        for decl in getattr(handler, "__plugin_routes__", ()):
            declared.append(
                (
                    decl.path,
                    tuple(method.upper() for method in decl.methods),
                    bool(decl.local_tool),
                    handler,
                )
            )
    return declared


def test_all_routes_require_panel_proof_and_writes_require_unlock() -> None:
    """全部路由声明为 local_tool 且在处理器内自检；写端点还须校验配置锁。

    宿主网关对 `local_tool=True` 做来源/挂载/签名校验并补 no-store，但写锁要由
    插件自己查：这里既核对声明表，也静态核对每个处理器是否调用了守卫。
    """

    readable: set[tuple[str, str]] = set()
    writable: set[tuple[str, str]] = set()
    for path, methods, local_tool, handler in _declared_routes():
        assert local_tool is True, f"{methods} {path} 未声明 local_tool"
        source = inspect.getsource(handler)
        assert "require_host_ui(request)" in source, f"{methods} {path} 缺少凭据守卫"
        for method in methods:
            key = (method, path)
            if "await require_unlocked(self.services)" in source:
                writable.add(key)
            else:
                readable.add(key)

    assert readable == _READABLE
    assert writable == _WRITABLE


def test_all_declared_routes_are_unique_and_avoid_ui_prefix() -> None:
    """同 (路径, 方法) 只能声明一次，且不得占用宿主保留的 /ui 前缀。"""

    keys = [
        (path, method)
        for path, methods, _, _ in _declared_routes()
        for method in methods
    ]

    assert len(keys) == len(set(keys))
    assert not [
        path
        for path, _, _, _ in _declared_routes()
        if path == "/ui" or path.startswith("/ui/")
    ]
