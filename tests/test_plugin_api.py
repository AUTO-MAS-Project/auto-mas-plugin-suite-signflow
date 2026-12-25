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
"""核心插件代发端点：附属插件缺失与参数错误都要给出可读结论。"""

from __future__ import annotations

import asyncio

import pytest
from _api_support import call_route, install_panel, routes_for
from fastapi import HTTPException
from signflow.api import NotesQueryIn, SignFlowRoutes, SignRunIn

# 宿主 `provides_services` 注册的是插件实例上的方法本身（`CallGate.wrap` 包过的
# 那个），所以 `require(...)` 返回的就是可调用的协程方法，代发端点直接 await 它。
# 替身必须按这个形状写，否则测出来的不是真实调用链。


class _Missing:
    """未安装便笺插件时的服务面：require 抛 PluginError。"""

    def get(self, name: str, default=None):
        """写锁服务始终由核心插件提供；缺失便笺插件不影响写锁查询。"""

        if name == "signflow.community.writable":
            return lambda: ""
        return default

    def require(self, name: str):
        """模拟宿主未登记 signflow.notes。"""

        from auto_mas_core import PluginError

        raise PluginError(f"服务未注册: {name}")


class _Facade:
    """按插件实例方法的行为返回预置结果或抛出预置异常。"""

    def __init__(self, *, snapshots=None, error=None):
        self._snapshots = snapshots
        self._error = error

    async def snapshots(self, account_ids=None):
        """复现 NotesFacade.snapshots 的成功或失败行为。"""

        if self._error is not None:
            raise self._error
        return self._snapshots or ()


class _Plugin:
    """便笺插件实例替身：query_notes() 是协程方法，直接被代发端点调用。"""

    def __init__(self, facade):
        self._facade = facade

    async def query_notes(self, account_ids=None):
        """对应 provides_services 里登记的 query_notes 方法。"""

        return await self._facade.snapshots(account_ids)


class _Services:
    """只认识 signflow.notes 的服务面。"""

    def __init__(self, *args, **kwargs):
        self._plugin = _Plugin(_Facade(*args, **kwargs))

    def get(self, name: str, default=None):
        """写锁查询默认放行；便笺服务仍走 require。"""

        if name == "signflow.community.writable":
            return lambda: ""
        return default

    def require(self, name: str):
        """返回宿主会给出的可调用对象，而不是门面本身。"""

        assert name == "signflow.notes"
        return self._plugin.query_notes


_ACTIVE_SERVICES = None


def _patch_services(monkeypatch, services):
    """装上工具面板身份，并把服务表交给本次路由替身。"""

    global _ACTIVE_SERVICES
    _ACTIVE_SERVICES = services
    install_panel(monkeypatch, services)


async def query_daily_notes(payload: NotesQueryIn | None = None):
    """按新形态调用便笺查询端点：JSON 请求体 + 面板身份。"""

    body = (payload if payload is not None else NotesQueryIn()).model_dump()
    return await call_route(
        routes_for(_ACTIVE_SERVICES), "query_daily_notes", body=body
    )


async def post_sign_run(payload: SignRunIn | None = None):
    """调用签到触发端点；方法名与 Plugin.run_sign_in 错开，避免覆盖内部编排。"""

    body = (payload if payload is not None else SignRunIn()).model_dump()
    return await call_route(routes_for(_ACTIVE_SERVICES), "post_sign_run", body=body)


def _declared_routes() -> list[tuple[str, tuple[str, ...], bool]]:
    """收集 SignFlowRoutes 上所有 @plugin_route 声明。"""

    declared: list[tuple[str, tuple[str, ...], bool]] = []
    for name in dir(SignFlowRoutes):
        if name.startswith("_"):
            continue
        for decl in getattr(getattr(SignFlowRoutes, name), "__plugin_routes__", ()):
            declared.append((decl.path, tuple(decl.methods), bool(decl.local_tool)))
    return declared


def test_missing_notes_plugin_reports_disabled(monkeypatch):
    """便笺插件未启用时返回 400 与可读原因，而不是 404 或 500。"""

    _patch_services(monkeypatch, _Missing())

    result = asyncio.run(query_daily_notes(NotesQueryIn()))

    assert result.code == 400
    assert result.status == "error"
    assert result.message == "日常便笺插件未启用"
    assert result.data == []


def test_invalid_account_reports_host_message(monkeypatch):
    """账号组不存在时把宿主的中文原因回给调用方。"""

    _patch_services(
        monkeypatch, _Services(error=ValueError("未找到指定的游戏社区账号组"))
    )

    result = asyncio.run(query_daily_notes(NotesQueryIn(accountIds=["missing"])))

    assert result.code == 400
    assert result.message == "未找到指定的游戏社区账号组"


def test_unexpected_failure_hides_details(monkeypatch):
    """非参数类异常只回通用文案，不把堆栈或上游正文带给前端。"""

    _patch_services(
        monkeypatch, _Services(error=RuntimeError("上游返回了内部地址 10.0.0.1"))
    )

    result = asyncio.run(query_daily_notes(NotesQueryIn()))

    assert result.code == 500
    assert result.message == "日常便笺查询失败"
    assert "10.0.0.1" not in result.message


def test_success_returns_camel_case_rows(monkeypatch):
    """成功分支原样透传便笺插件的驼峰投影，并回报条数。"""

    _patch_services(
        monkeypatch,
        _Services(snapshots=({"account": "主号", "accountUid": "uid-1"},)),
    )

    result = asyncio.run(query_daily_notes(NotesQueryIn()))

    assert result.code == 200
    assert result.message == "共 1 条日常便笺"
    assert result.data == [{"account": "主号", "accountUid": "uid-1"}]


def test_invalid_json_body_is_rejected_with_400(monkeypatch):
    """请求体不是合法 JSON 时回 400，不落到 500 也不静默按空入参处理。"""

    _patch_services(monkeypatch, _Services())

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            call_route(
                routes_for(_ACTIVE_SERVICES),
                "query_daily_notes",
                raw_body=b"{not-json",
            )
        )

    assert error.value.status_code == 400
    assert error.value.detail == "请求体不是有效的 JSON"


def test_non_object_json_body_is_rejected_with_400(monkeypatch):
    """请求体是数组等非对象 JSON 时回 400。"""

    _patch_services(monkeypatch, _Services())

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            call_route(
                routes_for(_ACTIVE_SERVICES),
                "query_daily_notes",
                raw_body=b"[1, 2]",
            )
        )

    assert error.value.status_code == 400
    assert error.value.detail == "请求体需为 JSON 对象"


def test_invalid_field_value_is_rejected_with_400(monkeypatch):
    """字段类型不符合模型时回 400 并带中文原因。"""

    _patch_services(monkeypatch, _Services())

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            call_route(
                routes_for(_ACTIVE_SERVICES),
                "query_daily_notes",
                body={"accountIds": "not-a-list"},
            )
        )

    assert error.value.status_code == 400
    assert "accountIds" in error.value.detail


def test_missing_body_on_required_endpoint_is_rejected_with_400(monkeypatch):
    """没有默认值的端点缺少请求体时回 400。"""

    _patch_services(monkeypatch, _Services())

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            call_route(
                routes_for(_ACTIVE_SERVICES),
                "acquire_cookie_value",
                raw_body=b"",
            )
        )

    assert error.value.status_code == 400
    assert error.value.detail == "缺少请求体"


class _SignService:
    """签到服务的替身：门面实例方法，被代发端点 await。"""

    def __init__(self, results):
        self._results = results

    async def __call__(self, force=False):
        del force
        return list(self._results)


class _SignServices:
    """只认识 signflow.sign 的服务面。"""

    def __init__(self, results):
        self._run = _SignService(results)

    def get(self, name: str, default=None):
        """写锁查询默认放行，签到服务仍走 require。"""

        if name == "signflow.community.writable":
            return lambda: ""
        return default

    def require(self, name: str):
        assert name == "signflow.sign"
        return self._run


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("zh-CN", "游戏社区签到正在执行，请稍后重试"),
        ("en-US", "A community check-in is already running. Try again later."),
        (
            "ja-JP",
            "コミュニティのチェックインを実行中です。しばらくしてから再試行してください。",
        ),
        (None, "游戏社区签到正在执行，请稍后重试"),
    ],
)
@pytest.mark.asyncio
async def test_manual_sign_while_busy_uses_request_locale(
    monkeypatch, locale, expected
):
    import json
    from importlib.resources import files

    from auto_mas_core.host.core import I18n
    from signflow.plugin import Plugin

    messages = (
        json.loads((files("signflow") / "i18n" / f"{locale}.json").read_text("utf-8"))
        if locale
        else {}
    )
    monkeypatch.setattr(
        I18n,
        "plugin_text",
        lambda name, key: messages.get(
            f"plugins.{name}.{key}", f"plugins.{name}.{key}"
        ),
    )
    plugin = object.__new__(Plugin)
    plugin._run_lock = asyncio.Lock()
    services = _SignServices([])
    services._run = plugin.run_sign_in
    _patch_services(monkeypatch, services)

    async with plugin._run_lock:
        result = await post_sign_run()
        assert plugin._run_lock.locked()
    assert (result.code, result.status, result.message) == (409, "error", expected)


def test_sign_run_message_does_not_drop_skipped_rows(monkeypatch):
    """弹窗文案要和面板分档一致：跳过、待验证单列，数字能对上总数。"""

    _patch_services(
        monkeypatch,
        _SignServices(
            [
                {"status": "成功"},
                {"status": "已签到"},
                {"status": "跳过"},
                {"status": "待验证"},
                {"status": "失败"},
            ]
        ),
    )

    result = asyncio.run(post_sign_run(SignRunIn()))

    assert result.message == "签到完成：成功 1，已签到 1，跳过 1，待验证 1，失败 1"
    assert (result.signed, result.skipped, result.failed) == (1, 1, 1)


def test_sign_run_message_hides_empty_categories(monkeypatch):
    """没有跳过/待验证的轮次不额外加尾巴，保持原来的短文案。"""

    _patch_services(
        monkeypatch, _SignServices([{"status": "成功"}, {"status": "失败"}])
    )

    result = asyncio.run(post_sign_run(SignRunIn()))

    assert result.message == "签到完成：成功 1，已签到 0，失败 1"


def test_sign_run_message_counts_non_standard_status_as_failure(monkeypatch):
    """风控等非标准状态要归到失败，否则弹窗数字加起来对不上总数。"""

    _patch_services(
        monkeypatch,
        _SignServices([{"status": "成功"}, {"status": "风控"}]),
    )

    result = asyncio.run(post_sign_run(SignRunIn()))

    assert result.message == "签到完成：成功 1，已签到 0，失败 1"


def test_legacy_page_route_is_removed():
    """社区信息只在工具页工作台呈现，不再保留脱离宿主的整页或设置页入口。"""

    paths = {path for path, _, _ in _declared_routes()}

    assert "/page" not in paths
    assert "/settings" not in paths


def test_plugin_routes_avoid_the_reserved_ui_prefix():
    """宿主把 `/ui` 前缀留给 manifest 资源，插件路由占用它会装载失败。"""

    paths = [path for path, _, _ in _declared_routes()]

    assert not [path for path in paths if path == "/ui" or path.startswith("/ui/")]


def test_all_routes_are_declared_as_local_tools():
    """面板只拿得到本机工具凭据：所有路由都要声明 local_tool=True。"""

    declared = _declared_routes()

    assert declared
    assert all(local_tool for _, _, local_tool in declared)


def test_sign_run_handler_does_not_shadow_plugin_sign_service() -> None:
    """HTTP 端点不能叫 run_sign_in，否则会盖住 Plugin 自身的签到服务方法。"""

    assert not hasattr(SignFlowRoutes, "run_sign_in")
    assert hasattr(SignFlowRoutes, "post_sign_run")
