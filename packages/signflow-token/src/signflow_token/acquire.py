#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2024-2025 DLmaster361
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as
#   published by the Free Software Foundation, either version 3 of the
#   License, or (at your option) any later version.

#   SignFlow is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty
#   of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
#   GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with SignFlow. If not, see <https://www.gnu.org/licenses/>.

#   Contact: DLmaster_361@163.com
"""Token 获取门面：扫码与账密换取凭据。

扫码（森空岛、米游社）与塔吉多账密登录属于「获取凭据」能力，和库街区短信
登录一样由本插件持有；核心插件只保留账号、签到与工作台，API 层对这几条
路径只做鉴权与转发。上游协议复用 `signflow.protocols`，本插件不复制第二份
实现，凭据写回统一走核心插件的 `save_credential`。
"""

from __future__ import annotations

from typing import Any

from .community import capabilities as _capabilities

__all__ = ["AcquireError", "AcquireFacade"]

_QR_PROVIDERS = ("skland", "miyoushe")


class AcquireError(ValueError):
    """获取凭据失败；`status` 供核心 API 映射响应码，消息可直接展示。"""

    def __init__(self, message: str, *, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def _community() -> Any:
    """取核心插件的账号门面实例。

    宿主把方法包过一层 CallGate，require 拿到的是方法本身，要再调用一次
    才得到门面实例。
    """

    from auto_mas_core import Plugin

    return Plugin.services.require("signflow.community")()


def _qr_provider(value: str) -> str:
    """把扫码平台收敛成稳定标识；不支持的平台直接回给用户。"""

    provider = str(value or "").strip().lower()
    if provider not in _QR_PROVIDERS:
        raise AcquireError("不支持的扫码平台")
    return provider


class AcquireFacade:
    """扫码登录与塔吉多账密登录的唯一入口，由 Token 插件暴露为服务。"""

    __slots__ = ()

    async def create_qr(self, provider: str) -> dict[str, object]:
        """创建森空岛或米游社扫码登录二维码，只返回本次会话所需信息。"""

        name = _qr_provider(provider)
        proxy = _community().proxy()
        if name == "skland":
            skland = _capabilities().skland

            result = await skland.create_skland_qr_login(proxy=proxy)
        else:
            miyoushe_qr = _capabilities().miyoushe_qr

            result = await miyoushe_qr.create_qr_login(proxy=proxy)

        if not isinstance(result, dict):
            raise AcquireError("二维码服务返回格式无效", status=500)
        if str(result.get("error") or "").strip():
            raise AcquireError("二维码创建失败，请稍后重试", status=500)
        if not all(
            isinstance(result.get(key), str) and result[key]
            for key in ("ticket", "qr_url", "device")
        ):
            raise AcquireError("二维码服务返回数据不完整", status=500)
        return {
            "ticket": result["ticket"],
            "qr_url": result["qr_url"],
            "device": result["device"],
        }

    async def check_qr(
        self, provider: str, ticket: str, device: str = ""
    ) -> dict[str, object]:
        """轮询二维码状态；确认后按平台返回 scanCode 或完整 Cookie。"""

        name = _qr_provider(provider)
        proxy = _community().proxy()
        if name == "skland":
            skland = _capabilities().skland

            result = await skland.check_skland_qr_status(ticket, device, proxy=proxy)
        else:
            miyoushe_qr = _capabilities().miyoushe_qr

            result = await miyoushe_qr.check_qr_status(ticket, device, proxy=proxy)

        if not isinstance(result, dict):
            raise AcquireError("二维码状态响应格式无效", status=500)
        scan_code = result.get("scan_code")
        cookies_str = result.get("cookies_str")
        return {
            "status": str(result.get("status") or "Error"),
            "message": str(result.get("message") or result.get("error") or ""),
            "scan_code": scan_code if isinstance(scan_code, str) else "",
            "cookies_str": cookies_str if isinstance(cookies_str, str) else "",
        }

    async def save_qr(
        self, account_uid: str, provider: str, credential: str
    ) -> dict[str, object]:
        """把扫码确认后的凭据兑换并写入指定社区账号。"""

        community = _community()
        account = community.account(account_uid)
        if account is None:
            raise AcquireError("账号不存在")
        name = _qr_provider(provider)
        proxy = community.proxy()

        if name == "skland":
            skland = _capabilities().skland

            serialized = await skland.finalize_skland_qr_login(credential, proxy=proxy)
            skland.validate_skland_credential(serialized)
            field = "SklandToken"
        else:
            miyoushe = _capabilities().miyoushe

            miyoushe.validate_miyoushe_cookie(credential)
            serialized = credential
            field = "MiyousheToken"

        await community.save_credential(
            account.uid, field, serialized, expected=account.tokens.get(field, "")
        )
        return {"uid": account.uid, "field": field, "message": "Token 已保存"}

    async def password_login(
        self, account_uid: str, phone: str, password: str
    ) -> dict[str, object]:
        """用塔吉多账号密码换取凭据并写入账号；不保存密码。"""

        community = _community()
        account = community.account(account_uid)
        if account is None:
            raise AcquireError("账号不存在")

        taygedo = _capabilities().taygedo

        credential = await taygedo.login_taygedo_with_password(
            phone,
            password,
            existing_raw=account.tokens.get("TaygedoToken", ""),
            proxy=community.proxy(),
        )
        serialized = taygedo.serialize_taygedo_credential(credential)
        taygedo.validate_taygedo_credential(serialized)
        await community.save_credential(
            account.uid,
            "TaygedoToken",
            serialized,
            expected=account.tokens.get("TaygedoToken", ""),
        )
        return {
            "uid": account.uid,
            "field": "TaygedoToken",
            "message": "塔吉多 Token 已保存",
        }
