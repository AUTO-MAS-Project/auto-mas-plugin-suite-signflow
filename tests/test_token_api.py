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
"""核心插件代发的凭据端点：缺插件、参数错误、部分失败都要给出可读结论。"""

from __future__ import annotations

import asyncio

from _api_support import call_route, install_panel, routes_for
from signflow.api import (
    TokenLoginCancelIn,
    TokenLoginOpenIn,
    TokenLoginSendIn,
    TokenLoginSubmitIn,
    TokenPasswordLoginIn,
    TokenQrCheckIn,
    TokenQrCreateIn,
    TokenQrSaveIn,
    TokenRefreshIn,
    TokenStatusIn,
)


class _Missing:
    """未安装 Token 插件时的服务面：require 一律抛 PluginError。"""

    def get(self, name: str, default=None):
        """写锁服务始终由核心插件提供；缺失 Token 插件不影响写锁查询。"""

        if name == "signflow.community.writable":
            return lambda: ""
        return default

    def require(self, name: str):
        """模拟宿主未登记 Token 服务。"""

        from auto_mas_core import PluginError

        raise PluginError(f"服务未注册: {name}")


class _Services:
    """按服务名返回插件实例上的方法本身（与宿主注册形状一致）。"""

    def __init__(self, plugin: object) -> None:
        self._plugin = plugin

    def get(self, name: str, default=None):
        """写锁查询默认放行；Token 服务仍走 require。"""

        if name == "signflow.community.writable":
            return lambda: ""
        return default

    def require(self, name: str):
        """把服务名映射到插件方法，名字写错即报错。"""

        mapping = {
            "signflow.token": "credential_status",
            "signflow.token.refresh": "refresh_credential",
            "signflow.token.login": "open_login",
            "signflow.token.login.send": "send_login_code",
            "signflow.token.login.submit": "submit_login_code",
            "signflow.token.login.account_uid": "supports_account_uid",
            "signflow.token.login.cancel": "cancel_login",
            "signflow.token.qr.create": "create_qr_login",
            "signflow.token.qr.check": "check_qr_login",
            "signflow.token.qr.save": "save_qr_login",
            "signflow.token.password.login": "password_login",
        }
        method = getattr(self._plugin, mapping[name], None)
        if method is None:
            from auto_mas_core import PluginError

            raise PluginError(f"服务未注册: {name}")
        return method


class _Plugin:
    """Token 插件实例的替身：可预置返回值或异常。"""

    def __init__(
        self,
        *,
        status_result=None,
        refresh_result=None,
        open_result=None,
        send_result=None,
        submit_result=None,
        qr_create_result=None,
        qr_check_result=None,
        qr_save_result=None,
        password_result=None,
        supports_account_uid: bool = True,
        error=None,
        acquire_error=None,
    ) -> None:
        self._status_result = status_result
        self._refresh_result = refresh_result
        self._open_result = open_result or {}
        self._send_result = send_result or {}
        self._submit_result = submit_result or {}
        self._qr_create_result = qr_create_result or {}
        self._qr_check_result = qr_check_result or {}
        self._qr_save_result = qr_save_result or {}
        self._password_result = password_result or {}
        self._supports_account_uid = supports_account_uid
        self._error = error
        self._acquire_error = acquire_error
        self.submit_calls: list[tuple[str, str, str | None]] = []
        self.cancel_calls: list[str] = []
        self.qr_create_calls: list[str] = []
        self.qr_check_calls: list[tuple[str, str, str]] = []
        self.qr_save_calls: list[tuple[str, str, str]] = []
        self.password_calls: list[tuple[str, str, str]] = []

    async def credential_status(self, account_ids=None):
        """返回预置的状态盘点结果。"""

        if self._error is not None:
            raise self._error
        return self._status_result or ()

    async def refresh_credential(self, account_uid, fields=None):
        """返回预置的刷新结果。"""

        if self._error is not None:
            raise self._error
        return self._refresh_result or {}

    async def open_login(self, account_uid, phone):
        """返回预置的会话开启结果。"""

        if self._error is not None:
            raise self._error
        return self._open_result

    def supports_account_uid(self) -> bool:
        """返回预置的账号校验能力。"""

        return self._supports_account_uid

    async def send_login_code(self, session_id, verification=None, *, automatic=False):
        """返回预置的短信发送结果。"""

        if self._error is not None:
            raise self._error
        return self._send_result

    async def submit_login_code(self, session_id, code, account_uid=None):
        """返回预置的登录结果，并记录代发参数。"""

        self.submit_calls.append((session_id, code, account_uid))
        if self._error is not None:
            raise self._error
        return self._submit_result

    async def cancel_login(self, session_id):
        """记录会话关闭请求。"""

        self.cancel_calls.append(session_id)
        if self._error is not None:
            raise self._error

    async def create_qr_login(self, provider):
        """返回预置的二维码创建结果，并记录平台参数。"""

        self.qr_create_calls.append(provider)
        if self._acquire_error is not None:
            raise self._acquire_error
        if self._error is not None:
            raise self._error
        return self._qr_create_result

    async def check_qr_login(self, provider, ticket, device=""):
        """返回预置的二维码状态结果，并记录轮询参数。"""

        self.qr_check_calls.append((provider, ticket, device))
        if self._acquire_error is not None:
            raise self._acquire_error
        if self._error is not None:
            raise self._error
        return self._qr_check_result

    async def save_qr_login(self, account_uid, provider, credential):
        """返回预置的扫码保存结果，并记录写回参数。"""

        self.qr_save_calls.append((account_uid, provider, credential))
        if self._acquire_error is not None:
            raise self._acquire_error
        if self._error is not None:
            raise self._error
        return self._qr_save_result

    async def password_login(self, account_uid, phone, password):
        """返回预置的账密登录结果，并记录代发参数。"""

        self.password_calls.append((account_uid, phone, password))
        if self._acquire_error is not None:
            raise self._acquire_error
        if self._error is not None:
            raise self._error
        return self._password_result


_ACTIVE_SERVICES = None


def _patch(monkeypatch, services) -> None:
    """装上工具面板身份，并把服务表交给本次路由替身。"""

    global _ACTIVE_SERVICES
    _ACTIVE_SERVICES = services
    install_panel(monkeypatch, services)


def _routes():
    return routes_for(_ACTIVE_SERVICES)


async def query_token_status(payload: TokenStatusIn):
    return await call_route(_routes(), "query_token_status", body=payload.model_dump())


async def refresh_token_credential(payload: TokenRefreshIn):
    return await call_route(
        _routes(), "refresh_token_credential", body=payload.model_dump()
    )


async def open_token_login(payload: TokenLoginOpenIn):
    return await call_route(_routes(), "open_token_login", body=payload.model_dump())


async def send_token_login_code(payload: TokenLoginSendIn):
    return await call_route(
        _routes(), "send_token_login_code", body=payload.model_dump()
    )


async def submit_token_login_code(payload: TokenLoginSubmitIn):
    return await call_route(
        _routes(), "submit_token_login_code", body=payload.model_dump()
    )


async def cancel_token_login(payload: TokenLoginCancelIn):
    return await call_route(_routes(), "cancel_token_login", body=payload.model_dump())


async def create_token_qr(payload: TokenQrCreateIn):
    return await call_route(_routes(), "create_token_qr", body=payload.model_dump())


async def check_token_qr(payload: TokenQrCheckIn):
    return await call_route(_routes(), "check_token_qr", body=payload.model_dump())


async def save_token_qr(payload: TokenQrSaveIn):
    return await call_route(_routes(), "save_token_qr", body=payload.model_dump())


async def password_token_login(payload: TokenPasswordLoginIn):
    return await call_route(
        _routes(),
        "password_token_login",
        body={**payload.model_dump(), "password": payload.password.get_secret_value()},
    )


def test_status_reports_missing_plugin(monkeypatch) -> None:
    """Token 插件没装时提示未启用，而不是 500。"""

    _patch(monkeypatch, _Missing())

    result = asyncio.run(query_token_status(TokenStatusIn()))

    assert result.code == 400
    assert result.message == "Token 获取插件未启用"
    assert result.data == []


def test_status_returns_rows_without_plaintext(monkeypatch) -> None:
    """状态行原样透传，且结果里不该出现凭据原文。"""

    row = {
        "uid": "a",
        "name": "主号",
        "enabled": True,
        "items": [
            {
                "field": "SklandToken",
                "platform": "森空岛",
                "configured": True,
                "checked": True,
                "valid": True,
                "message": "凭据格式有效",
            }
        ],
    }
    _patch(monkeypatch, _Services(_Plugin(status_result=(row,))))

    result = asyncio.run(query_token_status(TokenStatusIn()))

    assert result.code == 200
    assert result.message == "共 1 个账号组"
    assert result.data == [row]


def test_status_passes_value_error_through(monkeypatch) -> None:
    """插件给出的可读原因原样回给调用方。"""

    _patch(monkeypatch, _Services(_Plugin(error=ValueError("账号组不存在"))))

    result = asyncio.run(query_token_status(TokenStatusIn()))

    assert result.code == 400
    assert result.message == "账号组不存在"


def test_status_hides_internal_error(monkeypatch) -> None:
    """未知异常只回一句通用结论，不泄露内部细节。"""

    _patch(monkeypatch, _Services(_Plugin(error=RuntimeError("boom"))))

    result = asyncio.run(query_token_status(TokenStatusIn()))

    assert result.code == 500
    assert result.message == "凭据状态盘点失败"


def test_refresh_marks_partial_when_one_platform_failed(monkeypatch) -> None:
    """有平台刷新失败时状态是 partial，逐项原因原样带出。"""

    payload = {
        "uid": "a",
        "items": [
            {
                "field": "SklandToken",
                "platform": "森空岛",
                "refreshed": False,
                "message": "森空岛凭据刷新失败: 上游拒绝请求",
            },
            {
                "field": "TaygedoToken",
                "platform": "塔吉多",
                "refreshed": True,
                "message": "凭据已更新",
            },
        ],
    }
    _patch(monkeypatch, _Services(_Plugin(refresh_result=payload)))

    result = asyncio.run(refresh_token_credential(TokenRefreshIn(accountUid="a")))

    assert result.code == 200
    assert result.status == "partial"
    assert result.uid == "a"
    assert result.message == "共刷新 2 项，失败 1 项"
    assert result.items == payload["items"]


def test_refresh_reports_success_without_failures(monkeypatch) -> None:
    """全部刷新成功时状态是 success。"""

    payload = {
        "uid": "a",
        "items": [
            {
                "field": "SklandToken",
                "platform": "森空岛",
                "refreshed": True,
                "message": "凭据已更新",
            }
        ],
    }
    _patch(monkeypatch, _Services(_Plugin(refresh_result=payload)))

    result = asyncio.run(refresh_token_credential(TokenRefreshIn(accountUid="a")))

    assert result.status == "success"
    assert result.message == "共刷新 1 项，失败 0 项"


def test_refresh_passes_value_error_through(monkeypatch) -> None:
    """账号不存在等可直接展示的原因原样上抛。"""

    _patch(
        monkeypatch,
        _Services(_Plugin(error=ValueError("该账号还没有可刷新的凭据"))),
    )

    result = asyncio.run(refresh_token_credential(TokenRefreshIn(accountUid="a")))

    assert result.code == 400
    assert result.message == "该账号还没有可刷新的凭据"


def test_refresh_reports_missing_plugin(monkeypatch) -> None:
    """刷新时 Token 插件不在也回未启用，而不是 500。"""

    _patch(monkeypatch, _Missing())

    result = asyncio.run(refresh_token_credential(TokenRefreshIn(accountUid="a")))

    assert result.code == 400
    assert result.message == "Token 获取插件未启用"


def test_login_open_returns_session_and_captcha_id(monkeypatch) -> None:
    """开窗成功后前端拿会话号与极验标识，手机号不回显。"""

    _patch(
        monkeypatch,
        _Services(
            _Plugin(open_result={"sessionId": "s1", "captchaId": "cid"}),
        ),
    )

    result = asyncio.run(
        open_token_login(TokenLoginOpenIn(accountUid="a", phone="13800000000"))
    )

    assert result.code == 200
    assert result.sessionId == "s1"
    assert result.captchaId == "cid"
    assert "13800000000" not in result.model_dump_json()


def test_login_open_reports_missing_plugin(monkeypatch) -> None:
    """Token 插件没装时开窗回未启用。"""

    _patch(monkeypatch, _Missing())

    result = asyncio.run(
        open_token_login(TokenLoginOpenIn(accountUid="a", phone="13800000000"))
    )

    assert result.code == 400
    assert result.message == "Token 获取插件未启用"


def test_login_open_rejects_outdated_token_plugin(monkeypatch) -> None:
    """旧 Token 没有账号校验能力时，必须在发码前提示升级。"""

    _patch(monkeypatch, _Services(_Plugin(supports_account_uid=False)))

    result = asyncio.run(
        open_token_login(TokenLoginOpenIn(accountUid="a", phone="13800000000"))
    )

    assert result.code == 400
    assert "版本过旧" in result.message
    assert "升级" in result.message


def test_login_open_rejects_plugin_without_account_uid_service(monkeypatch) -> None:
    """真正没有该服务的旧 Token 也不能落到 AttributeError。"""

    plugin = _Plugin()
    plugin.supports_account_uid = None
    _patch(monkeypatch, _Services(plugin))

    result = asyncio.run(
        open_token_login(TokenLoginOpenIn(accountUid="a", phone="13800000000"))
    )

    assert result.code == 400
    assert "版本过旧" in result.message


def test_login_send_marks_partial_when_auto_failed(monkeypatch) -> None:
    """自动验证没跑通时 sent=False，状态是 partial 而不是错误。"""

    _patch(
        monkeypatch,
        _Services(_Plugin(send_result={"sent": False, "message": "请完成人工验证"})),
    )

    result = asyncio.run(
        send_token_login_code(
            TokenLoginSendIn(sessionId="s1", automatic=True),
        )
    )

    assert result.code == 200
    assert result.status == "partial"
    assert result.sent is False
    assert result.message == "请完成人工验证"


def test_login_send_reports_success(monkeypatch) -> None:
    """短信发出后状态是 success。"""

    _patch(
        monkeypatch,
        _Services(_Plugin(send_result={"sent": True, "message": "短信已发送"})),
    )

    result = asyncio.run(
        send_token_login_code(
            TokenLoginSendIn(sessionId="s1", automatic=True),
        )
    )

    assert result.status == "success"
    assert result.sent is True


def test_login_send_passes_value_error_through(monkeypatch) -> None:
    """验证材料过期等可读原因原样上抛。"""

    _patch(monkeypatch, _Services(_Plugin(error=ValueError("请先完成人机验证"))))

    result = asyncio.run(send_token_login_code(TokenLoginSendIn(sessionId="s1")))

    assert result.code == 400
    assert result.message == "请先完成人机验证"


def test_login_submit_returns_saved_field(monkeypatch) -> None:
    """登录成功回账号 UID 与写回的字段名，不回显凭据。"""

    _patch(
        monkeypatch,
        _Services(
            _Plugin(
                submit_result={
                    "uid": "a",
                    "field": "KuroToken",
                    "message": "库街区凭据已保存",
                }
            )
        ),
    )

    result = asyncio.run(
        submit_token_login_code(TokenLoginSubmitIn(sessionId="s1", code="123456"))
    )

    assert result.code == 200
    assert result.uid == "a"
    assert result.field == "KuroToken"
    assert result.message == "库街区凭据已保存"


def test_login_submit_forwards_account_uid(monkeypatch) -> None:
    """提交阶段必须把当前账号 UID 传给 Token 插件做二次校验。"""

    plugin = _Plugin(
        submit_result={"uid": "a", "field": "KuroToken", "message": "库街区凭据已保存"}
    )
    _patch(monkeypatch, _Services(plugin))

    result = asyncio.run(
        submit_token_login_code(
            TokenLoginSubmitIn(sessionId="s1", code="123456", accountUid="a")
        )
    )

    assert result.code == 200
    assert plugin.submit_calls == [("s1", "123456", "a")]


def test_login_submit_rejects_outdated_token_plugin(monkeypatch) -> None:
    """旧 Token 只接收两个参数，提交时必须在调用前拦成可读提示。"""

    plugin = _Plugin(supports_account_uid=False)
    _patch(monkeypatch, _Services(plugin))

    result = asyncio.run(
        submit_token_login_code(
            TokenLoginSubmitIn(sessionId="s1", code="123456", accountUid="a")
        )
    )

    assert result.code == 400
    assert "版本过旧" in result.message
    assert plugin.submit_calls == []


def test_login_submit_hides_internal_error(monkeypatch) -> None:
    """未知异常只回一句通用结论。"""

    _patch(monkeypatch, _Services(_Plugin(error=RuntimeError("boom"))))

    result = asyncio.run(
        submit_token_login_code(TokenLoginSubmitIn(sessionId="s1", code="123456"))
    )

    assert result.code == 500
    assert result.message == "提交短信验证码失败"


def test_login_send_marks_session_expired(monkeypatch) -> None:
    """会话失效时带稳定标识，面板据此清掉旧会话并重新开窗。"""

    class _Expired(ValueError):
        """模拟门面的会话失效异常。"""

        code = "session_expired"

    _patch(
        monkeypatch, _Services(_Plugin(error=_Expired("短信登录已过期，请重新开始")))
    )

    result = asyncio.run(send_token_login_code(TokenLoginSendIn(sessionId="s1")))

    assert result.code == 400
    assert result.sessionExpired is True
    assert result.message == "短信登录已过期，请重新开始"


def test_login_submit_marks_session_expired(monkeypatch) -> None:
    """提交阶段会话失效同样带上失效标识。"""

    class _Expired(ValueError):
        """模拟门面的会话失效异常。"""

        code = "session_expired"

    _patch(
        monkeypatch, _Services(_Plugin(error=_Expired("短信登录已过期，请重新开始")))
    )

    result = asyncio.run(
        submit_token_login_code(TokenLoginSubmitIn(sessionId="s1", code="123456"))
    )

    assert result.code == 400
    assert result.sessionExpired is True


def test_login_cancel_releases_session(monkeypatch) -> None:
    """关闭短信登录窗口时把会话号转交给 Token 插件释放。"""

    plugin = _Plugin()
    _patch(monkeypatch, _Services(plugin))

    result = asyncio.run(cancel_token_login(TokenLoginCancelIn(sessionId="s1")))

    assert result.code == 200
    assert result.message == "短信登录会话已关闭"
    assert plugin.cancel_calls == ["s1"]


def test_login_cancel_reports_missing_plugin(monkeypatch) -> None:
    """未启用 Token 插件时关闭会话按失败返回，调用方可以忽略。"""

    _patch(monkeypatch, _Missing())

    result = asyncio.run(cancel_token_login(TokenLoginCancelIn(sessionId="s1")))

    assert result.code == 400
    assert result.message == "Token 获取插件未启用"


def test_qr_create_reports_missing_plugin(monkeypatch) -> None:
    """Token 插件未启用时扫码创建按未启用拒绝，核心不直连上游。"""

    _patch(monkeypatch, _Missing())

    result = asyncio.run(create_token_qr(TokenQrCreateIn(provider="skland")))

    assert result.code == 400
    assert result.status == "error"
    assert result.message == "Token 获取插件未启用"


def test_qr_create_returns_session(monkeypatch) -> None:
    """扫码会话字段原样透传，且不要求核心持有协议实现。"""

    plugin = _Plugin(
        qr_create_result={
            "ticket": "t1",
            "qr_url": "https://example.invalid/qr",
            "device": "d1",
        }
    )
    _patch(monkeypatch, _Services(plugin))

    result = asyncio.run(create_token_qr(TokenQrCreateIn(provider="skland")))

    assert result.code == 200
    assert result.ticket == "t1"
    assert result.qr_url == "https://example.invalid/qr"
    assert result.device == "d1"
    assert plugin.qr_create_calls == ["skland"]


def test_qr_create_keeps_acquire_status(monkeypatch) -> None:
    """插件给出的可读原因与状态码原样上抛，便于定位上游失败。"""

    from signflow_token.acquire import AcquireError

    _patch(
        monkeypatch,
        _Services(
            _Plugin(
                acquire_error=AcquireError("二维码创建失败，请稍后重试", status=500)
            )
        ),
    )

    result = asyncio.run(create_token_qr(TokenQrCreateIn(provider="miyoushe")))

    assert result.code == 500
    assert result.message == "二维码创建失败，请稍后重试"


def test_qr_create_hides_internal_error(monkeypatch) -> None:
    """未知异常只回通用结论。"""

    _patch(monkeypatch, _Services(_Plugin(error=RuntimeError("boom"))))

    result = asyncio.run(create_token_qr(TokenQrCreateIn(provider="skland")))

    assert result.code == 500
    assert result.message == "二维码创建失败，请稍后重试"


def test_qr_check_maps_status(monkeypatch) -> None:
    """轮询结果按契约映射，平台未返回的字段回空串。"""

    plugin = _Plugin(
        qr_check_result={
            "status": "ScanSuccess",
            "message": "已扫描",
            "scan_code": "code-1",
            "cookies_str": "a=b",
        }
    )
    _patch(monkeypatch, _Services(plugin))

    result = asyncio.run(
        check_token_qr(TokenQrCheckIn(provider="miyoushe", ticket="t1", device="d1"))
    )

    assert result.code == 200
    assert result.status == "ScanSuccess"
    assert result.message == "已扫描"
    assert result.scan_code == "code-1"
    assert result.cookies_str == "a=b"
    assert plugin.qr_check_calls == [("miyoushe", "t1", "d1")]


def test_qr_check_reports_missing_plugin(monkeypatch) -> None:
    """Token 插件未启用时轮询按未启用拒绝。"""

    _patch(monkeypatch, _Missing())

    result = asyncio.run(check_token_qr(TokenQrCheckIn(provider="skland", ticket="t1")))

    assert result.code == 400
    assert result.status == "error"
    assert result.message == "Token 获取插件未启用"


def test_qr_check_hides_internal_error(monkeypatch) -> None:
    """未知异常只回通用结论。"""

    _patch(monkeypatch, _Services(_Plugin(error=RuntimeError("boom"))))

    result = asyncio.run(check_token_qr(TokenQrCheckIn(provider="skland", ticket="t1")))

    assert result.code == 500
    assert result.status == "Error"
    assert result.message == "二维码状态查询失败，请稍后重试"


def test_qr_save_forwards_credential(monkeypatch) -> None:
    """扫码保存把账号、平台与凭据交给 Token 插件，不回显凭据原文。"""

    plugin = _Plugin(
        qr_save_result={"uid": "a", "field": "SklandToken", "message": "Token 已保存"}
    )
    _patch(monkeypatch, _Services(plugin))

    result = asyncio.run(
        save_token_qr(
            TokenQrSaveIn(accountUid="a", provider="skland", credential="secret-code")
        )
    )

    assert result.code == 200
    assert result.uid == "a"
    assert result.field == "SklandToken"
    assert result.message == "Token 已保存"
    assert plugin.qr_save_calls == [("a", "skland", "secret-code")]
    assert "secret-code" not in result.model_dump_json()


def test_qr_save_reports_missing_plugin(monkeypatch) -> None:
    """Token 插件未启用时保存按未启用拒绝。"""

    _patch(monkeypatch, _Missing())

    result = asyncio.run(
        save_token_qr(
            TokenQrSaveIn(accountUid="a", provider="skland", credential="secret-code")
        )
    )

    assert result.code == 400
    assert result.message == "Token 获取插件未启用"


def test_qr_save_keeps_acquire_status(monkeypatch) -> None:
    """账号不存在等业务错误原样透出。"""

    _patch(
        monkeypatch,
        _Services(_Plugin(error=ValueError("账号不存在"))),
    )

    result = asyncio.run(
        save_token_qr(
            TokenQrSaveIn(accountUid="a", provider="skland", credential="secret-code")
        )
    )

    assert result.code == 400
    assert result.message == "账号不存在"


def test_password_login_forwards_credentials(monkeypatch) -> None:
    """账密登录把账号、手机号与密码交给 Token 插件，不保存也不回显密码。"""

    plugin = _Plugin(
        password_result={
            "uid": "a",
            "field": "TaygedoToken",
            "message": "塔吉多 Token 已保存",
        }
    )
    _patch(monkeypatch, _Services(plugin))

    result = asyncio.run(
        password_token_login(
            TokenPasswordLoginIn(accountUid="a", phone="13800000000", password="pw")
        )
    )

    assert result.code == 200
    assert result.uid == "a"
    assert result.field == "TaygedoToken"
    assert result.message == "塔吉多 Token 已保存"
    assert plugin.password_calls == [("a", "13800000000", "pw")]
    assert "pw" not in result.model_dump_json()


def test_password_login_reports_missing_plugin(monkeypatch) -> None:
    """Token 插件未启用时账密登录按未启用拒绝。"""

    _patch(monkeypatch, _Missing())

    result = asyncio.run(
        password_token_login(
            TokenPasswordLoginIn(accountUid="a", phone="13800000000", password="pw")
        )
    )

    assert result.code == 400
    assert result.message == "Token 获取插件未启用"


def test_password_login_hides_internal_error(monkeypatch) -> None:
    """未知异常只回通用结论。"""

    _patch(monkeypatch, _Services(_Plugin(error=RuntimeError("boom"))))

    result = asyncio.run(
        password_token_login(
            TokenPasswordLoginIn(accountUid="a", phone="13800000000", password="pw")
        )
    )

    assert result.code == 500
    assert result.message == "塔吉多登录失败，请稍后重试"
