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
"""核心插件对外接口：附属插件的查询能力统一由本机工具网关代发。

便笺、抽卡、Token 与 Cookie 获取插件自己不开 HTTP 端点，本模块按服务名取用
它们的实现。接口全部用 `@plugin_route(..., local_tool=True)` 声明，宿主网关
负责本机来源、工具页绑定激活与 `X-MAS-Local-Tool` 短期证明校验，并为响应补
`Cache-Control: no-store`；本模块只补齐插件侧的挂载一致性检查、写锁校验与
请求体解析，不自行构造 Response，也不绕过网关。
"""

from __future__ import annotations

import json
from inspect import isawaitable
from typing import Any, TypeVar
from urllib.parse import urlsplit

from auto_mas_core import Plugin, PluginError, plugin_route
from auto_mas_core.execution_session import authenticated_local_tool
from auto_mas_core.utils import get_logger
from fastapi import HTTPException, Request
from pydantic import BaseModel, Field, SecretStr, ValidationError

from .clock import local_today
from .messages import text as _text

__all__ = ["SignFlowRoutes", "require_host_ui", "require_unlocked"]

logger = get_logger("SignFlow 社区 API")

_PLUGIN_ID = "signflow"
_LOCAL_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
_TOOL_PANEL_DENIED = "此接口只允许本机工具面板调用"
_LOCK_STATE_UNKNOWN = "无法确认配置锁定状态，请稍后重试"
_MOUNT_STATE_UNKNOWN = "无法确认插件面板挂载状态，请稍后重试"

_ModelT = TypeVar("_ModelT", bound=BaseModel)


class OutBase(BaseModel):
    """响应外壳：业务失败沿用 HTTP 200 + code 的旧契约，网关拒绝用 4xx/5xx。"""

    code: int = 200
    status: str = "success"
    message: str = Field(default_factory=lambda: _text("api.ok", "操作成功"))


# ──────────────── 本机工具面板鉴权与写锁 ────────────────


def _local_tool_proof_ok(activation: str, page: str, proof: str) -> bool:
    """核验面板属于当前启用实例的 tools 绑定页，且本机工具凭据有效。

    宿主网关按 `@plugin_route(local_tool=True)` 先做同样的校验；这里再核对
    一次，避免其它挂载形态或旧宿主下仅凭签名放行。读不到挂载状态必须拒绝
    （fail-closed），不能退回「只验签名」。
    """

    mounted = getattr(Plugin, "mounted_frontend", None)
    if not callable(mounted):
        raise HTTPException(
            status_code=503, detail=_text("api.mountUnavailable", _MOUNT_STATE_UNKNOWN)
        )
    try:
        frontend = mounted(_PLUGIN_ID)
    except HTTPException:
        raise
    except Exception as error:
        logger.opt(exception=True).warning("读取 SignFlow 面板挂载状态失败")
        raise HTTPException(
            status_code=503, detail=_text("api.mountUnavailable", _MOUNT_STATE_UNKNOWN)
        ) from error
    if frontend is None or activation != getattr(frontend, "activation_id", ""):
        return False
    bindings = getattr(frontend, "bindings", ()) or ()
    if not any(
        getattr(binding, "surface", "") == "tools"
        and getattr(binding, "page", "") == page
        for binding in bindings
    ):
        return False
    return bool(authenticated_local_tool(_PLUGIN_ID, activation, page, proof))


def require_host_ui(request: Request) -> None:
    """校验请求来自本机宿主工具面板，并带有有效的本机工具凭据。

    工具页用 `panel.requestLocal` 发请求，宿主会带上 `X-Plugin-Ui-*` 面板
    身份与 `X-MAS-Local-Tool` 短期凭据（Electron 签发给当前可见的工具窗口）。
    远程网页、本机其它程序以及不带凭据的普通 `panel.request` 都无法通过，
    从而挡住跨站页面和别的进程直接读写凭据与签到数据。
    """

    client = request.client
    if client is None or client.host not in _LOCAL_HOSTS:
        raise HTTPException(
            status_code=403, detail=_text("api.localOnly", "此接口只允许本机调用")
        )

    origin = request.headers.get("origin", "")
    if origin and urlsplit(origin).hostname not in _LOCAL_HOSTS:
        raise HTTPException(
            status_code=403, detail=_text("api.untrustedOrigin", "请求来源不受信任")
        )

    provider = request.headers.get("x-plugin-ui-provider", "")
    activation = request.headers.get("x-plugin-ui-activation", "")
    page = request.headers.get("x-plugin-ui-page", "")
    proof = request.headers.get("x-mas-local-tool", "")
    if (
        provider != _PLUGIN_ID
        or not activation
        or not page
        or not proof
        or not _local_tool_proof_ok(activation, page, proof)
    ):
        raise HTTPException(
            status_code=403, detail=_text("api.localPanelOnly", _TOOL_PANEL_DENIED)
        )


async def _write_lock_reason(services: Any) -> str:
    """读取核心插件报告的写锁原因，空串表示当前可写。

    写锁服务缺失或读取失败时按不可写处理（fail-closed）：本机证明只代表请求
    来自工具页，不代表配置可写，锁状态不确定时不能放行写操作。
    """

    get = getattr(services, "get", None)
    service = get("signflow.community.writable") if callable(get) else None
    if service is None:
        raise HTTPException(
            status_code=503, detail=_text("api.lockUnavailable", _LOCK_STATE_UNKNOWN)
        )
    try:
        reason = service()
        if isawaitable(reason):
            reason = await reason
    except HTTPException:
        raise
    except Exception as error:
        logger.opt(exception=True).warning("读取 SignFlow 写锁状态失败")
        raise HTTPException(
            status_code=503, detail=_text("api.lockUnavailable", _LOCK_STATE_UNKNOWN)
        ) from error
    return str(reason or "")


async def require_unlocked(services: Any) -> None:
    """写操作前确认插件设置与工具配置未被宿主锁定，锁定时返回 409。"""

    reason = await _write_lock_reason(services)
    if reason:
        raise HTTPException(status_code=409, detail=reason)


def _validation_message(error: ValidationError) -> str:
    """把 Pydantic 校验错误压成一句面板可直接展示的本地化提示。"""

    problems: list[str] = []
    for item in error.errors():
        location = item.get("loc") or ("",)
        field = ".".join(str(part) for part in location) or _text("api.body", "请求体")
        kind = str(item.get("type", ""))
        if kind == "missing":
            problems.append(
                _text("api.missingParameter", "缺少参数 {field}", field=field)
            )
        elif kind == "extra_forbidden":
            problems.append(
                _text("api.unknownParameter", "包含未知参数 {field}", field=field)
            )
        else:
            problems.append(
                _text("api.badParameter", "{field} 格式不正确", field=field)
            )
    unique = list(dict.fromkeys(problems))
    return _text(
        "api.invalidParameters",
        "请求参数不合法：{details}",
        details=_text("api.validationSeparator", "；").join(
            unique or [_text("api.checkBody", "请检查提交内容")]
        ),
    )


async def _json_body(
    request: Request, model: type[_ModelT], *, default: _ModelT | None = None
) -> _ModelT:
    """解析 JSON 请求体并用 Pydantic 模型校验，任何解析/校验失败统一回 400。

    没有请求体且给了默认值时返回默认值（例如 `/notes/query` 传空对象即可），
    其余情况按缺少请求体拒绝，避免把 FastAPI 的 422 暴露成另一种错误形状。
    """

    try:
        raw = await request.body()
    except Exception as error:
        raise HTTPException(
            status_code=400, detail=_text("api.bodyRead", "请求体读取失败")
        ) from error
    if not raw or not raw.strip():
        if default is not None:
            return default
        raise HTTPException(
            status_code=400, detail=_text("api.bodyMissing", "缺少请求体")
        )
    try:
        payload = json.loads(raw)
    except ValueError as error:
        raise HTTPException(
            status_code=400, detail=_text("api.bodyJson", "请求体不是有效的 JSON")
        ) from error
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=400, detail=_text("api.bodyObject", "请求体需为 JSON 对象")
        )
    try:
        return model.model_validate(payload)
    except ValidationError as error:
        raise HTTPException(
            status_code=400, detail=_validation_message(error)
        ) from error


# ──────────────── 请求与响应模型 ────────────────


class NotesQueryIn(BaseModel):
    """便笺查询入参。"""

    accountIds: list[str] | None = Field(
        default=None, description="账号组 UID 列表，留空表示全部已启用账号组"
    )


class NotesQueryOut(OutBase):
    """便笺查询结果。

    `data` 的每一项由便笺插件给出，字段是宿主快照的驼峰投影；
    `tasks` 与 `resources` 由宿主解析器按游戏自由扩展，因此这里
    不逐字段建模，避免插件跟着上游改写第三份字段清单。
    """

    data: list[dict[str, object]] = Field(default_factory=list)


class GachaQueryIn(BaseModel):
    """抽卡记录查询入参。"""

    game: str = Field(default="arknights", description="游戏标识，如 arknights")
    playerUid: str = Field(default="", description="游戏 UID，留空表示该游戏全部角色")
    pool: str = Field(default="", description="卡池类型，留空表示全部卡池")
    page: int = Field(default=1, ge=1, description="页码，从 1 开始")
    pageSize: int = Field(default=50, ge=1, le=200, description="每页条数")


class GachaQueryOut(OutBase):
    """抽卡记录查询结果。

    `data` 的每一项是一条抽卡记录，字段名沿用记录模型（与 BMASC 导出格式
    一致，便于以后导入导出）；保底统计在 `pools` 里，前端据此画卡池切换与
    「距上次六星」。
    """

    data: list[dict[str, object]] = Field(default_factory=list)
    total: int = 0
    players: list[str] = Field(default_factory=list)
    pools: list[dict[str, object]] = Field(default_factory=list)


class GachaFetchIn(BaseModel):
    """抽卡记录读取入参。

    不含任何授权材料：凭据一律由抽卡插件经账号门面从账号组取，接口只收
    账号组 UID，避免把 Token 塞进请求体后被日志或代理记录带走。
    """

    game: str = Field(default="arknights", description="游戏标识，如 arknights")
    accountUid: str = Field(default="", description="账号组 UID，读取其森空岛凭据")
    # 不在模型层设 min_length：空 UID 交给服务层抛 ValueError，前端才能
    # 收到和别的接口一致的 code/message，而不是 FastAPI 的 422 detail。
    playerUid: str = Field(max_length=120, description="游戏 UID")
    maxPages: int = Field(default=100, ge=1, le=500, description="单个卡池最多翻页数")


class GachaFetchOut(OutBase):
    """抽卡记录读取结果；有告警时 status 为 partial。"""

    added: int = 0
    fetched: int = 0
    warnings: list[str] = Field(default_factory=list)


class GachaGamesOut(OutBase):
    """已接通协议的游戏；前端据此决定哪些页签可用。"""

    games: list[str] = Field(default_factory=list)


class GameMetadata(BaseModel):
    """一张可单独开关的签到游戏卡片。"""

    id: str
    name: str


class CredentialMetadata(BaseModel):
    """一张凭据卡片的最小描述，不读取凭据原文。"""

    platformId: str
    field: str
    labelKey: str
    actions: list[str] = Field(default_factory=list)
    games: list[GameMetadata] = Field(default_factory=list)


class MetadataOut(OutBase):
    """面板启动时读取的平台与服务能力清单。"""

    credentials: list[CredentialMetadata] = Field(default_factory=list)
    features: dict[str, str] = Field(default_factory=dict)


class CookieAcquireIn(BaseModel):
    """获取 Cookie 的入参：只指定要补的凭据字段，不传账号或任何凭据。"""

    field: str = Field(min_length=1, max_length=64, description="凭据字段名")


class CookieAcquireOut(OutBase):
    """获取结果；values 写回「填入凭证」草稿，不直接落盘。"""

    field: str = ""
    values: dict[str, str] = Field(default_factory=dict)


class TokenStatusIn(BaseModel):
    """凭据状态盘点入参。"""

    accountIds: list[str] | None = Field(
        default=None, description="账号组 UID 列表，留空表示全部账号组"
    )


class TokenStatusOut(OutBase):
    """各账号的凭据状态。

    每一项只描述「配没配、格式对不对」，不含凭据原文：Token 从插件出到
    界面只会以状态码的形式出现，避免刷一次页面就把明文送到前端。
    """

    data: list[dict[str, object]] = Field(default_factory=list)


class TokenRefreshIn(BaseModel):
    """凭据刷新入参。

    不含任何授权材料：账号组 UID 定位账号，凭据由插件经账号门面从账号组取。
    """

    accountUid: str = Field(min_length=1, max_length=64, description="账号组 UID")
    fields: list[str] | None = Field(
        default=None, description="指定要刷新的凭据字段，留空表示全部已配置字段"
    )


class TokenRefreshOut(OutBase):
    """凭据刷新结果；单个平台失败不影响其它平台。"""

    uid: str = ""
    items: list[dict[str, object]] = Field(default_factory=list)


class TokenLoginOpenIn(BaseModel):
    """开启短信登录会话的入参。"""

    accountUid: str = Field(min_length=1, max_length=64, description="账号组 UID")
    phone: str = Field(min_length=11, max_length=11, description="中国大陆手机号")


class TokenLoginOpenOut(OutBase):
    """会话号与极验标识；手机号不回显。"""

    sessionId: str = ""
    captchaId: str = ""


class TokenLoginSendIn(BaseModel):
    """发送验证码的入参。

    `verification` 是极验页面回传的验证材料，`automatic=True` 时留空由插件
    自己过极验，此时需要先在配置里填好云码密钥。
    """

    sessionId: str = Field(min_length=1, max_length=128, description="会话号")
    verification: dict[str, str] | None = Field(
        default=None, description="极验验证材料；自动验证时留空"
    )
    automatic: bool = Field(default=False, description="是否由插件自动完成极验")


class TokenLoginSendOut(OutBase):
    """短信发送结果；未发出时 message 说明该怎么走人工验证。"""

    sent: bool = False
    sessionExpired: bool = Field(
        default=False, description="会话已过期，请重新 open 后再发送"
    )


class TokenLoginSubmitIn(BaseModel):
    """提交短信验证码的入参。"""

    sessionId: str = Field(min_length=1, max_length=128, description="会话号")
    code: str = Field(min_length=6, max_length=6, description="六位短信验证码")
    accountUid: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        description="当前账号组 UID；用于拒绝把会话提交到别的账号",
    )


class TokenLoginSubmitOut(OutBase):
    """登录结果；成功后凭据已写回账号组，不回显凭据原文。"""

    uid: str = ""
    field: str = ""
    sessionExpired: bool = Field(
        default=False, description="会话已过期，请重新发送验证码"
    )


class TokenLoginCancelIn(BaseModel):
    """关闭短信登录会话的入参。"""

    sessionId: str = Field(min_length=1, max_length=128, description="会话号")


class TokenLoginCancelOut(OutBase):
    """关闭会话的结果；会话不存在时同样按成功处理，重复关闭无副作用。"""


class TokenQrCreateIn(BaseModel):
    """创建扫码登录二维码的入参。"""

    provider: str = Field(min_length=1, max_length=32, description="skland 或 miyoushe")


class TokenQrCreateOut(OutBase):
    """二维码会话；二维码内容只用于本次登录。"""

    ticket: str = ""
    qr_url: str = ""
    device: str = ""


class TokenQrCheckIn(BaseModel):
    """轮询扫码状态。"""

    provider: str = Field(min_length=1, max_length=32)
    ticket: str = Field(min_length=1, max_length=512)
    device: str = Field(default="", max_length=256)


class TokenQrCheckOut(OutBase):
    """扫码状态；确认后按平台返回 scanCode 或完整 Cookie。"""

    status: str = ""
    scan_code: str = ""
    cookies_str: str = ""


class TokenQrSaveIn(BaseModel):
    """扫码确认后保存到指定社区账号。"""

    accountUid: str = Field(min_length=1, max_length=64)
    provider: str = Field(min_length=1, max_length=32)
    credential: str = Field(min_length=1)


class TokenPasswordLoginIn(BaseModel):
    """塔吉多账密登录；密码只用于本次换取凭据。"""

    accountUid: str = Field(min_length=1, max_length=64)
    phone: str = Field(min_length=1, max_length=128)
    password: SecretStr = Field(min_length=1, max_length=256)


class TokenCredentialOut(OutBase):
    """凭据已写回账号的结果，不回显凭据原文。"""

    uid: str = ""
    field: str = ""


class AccountOut(BaseModel):
    """账号的对外视图：只给凭据是否已配置，不回传任何凭据内容。"""

    uid: str
    name: str
    enabled: bool
    lastSignedOn: str = ""
    # 米游币讨论区签到触发人机验证的日期；前端据此展示「待验证」标记。
    coinBlockedOn: str = ""
    configured: list[str] = Field(default_factory=list)
    games: dict[str, bool] = Field(default_factory=dict)


class AccountsOut(OutBase):
    """账号列表。"""

    accounts: list[AccountOut] = Field(default_factory=list)


class AccountCreateIn(BaseModel):
    """新建账号入参；凭据随后由登录或手动填写补齐。"""

    name: str = ""


class AccountUpdateIn(BaseModel):
    """修改账号入参；未提供的字段保持原值，凭据传空串表示清除。"""

    # 账号 UID 随请求体传递：工具网关只按 (路径, 方法) 分派，不带路径参数。
    uid: str = Field(min_length=1, max_length=64, description="账号组 UID")
    name: str | None = None
    enabled: bool | None = None
    tokens: dict[str, str] | None = None
    deviceId: str | None = None
    deviceFp: str | None = None
    # 传空串表示用户已确认完成人机验证，立即解除米游币熔断。
    coinBlockedOn: str | None = None
    games: dict[str, bool] | None = None


class AccountDeleteIn(BaseModel):
    """删除账号入参。"""

    uid: str = Field(min_length=1, max_length=64, description="账号组 UID")


class AccountDeleteOut(OutBase):
    """删除结果。"""


class SignRunIn(BaseModel):
    """签到触发入参。"""

    force: bool = Field(default=False, description="强制签到：忽略今天已签过的记录")


class SignRunOut(OutBase):
    """一轮签到结果。"""

    results: list[dict[str, object]] = Field(default_factory=list)
    signed: int = Field(default=0, description="本轮新签到成功的条目数")
    skipped: int = Field(default=0, description="今日此前已签到的条目数")
    failed: int = Field(default=0, description="失败条目数")
    finishedAt: str | None = Field(default=None, description="本轮落盘时间（UTC+8）")


class SignResultOut(OutBase):
    """最近一次落盘的签到结果。"""

    finishedAt: str | None = None
    results: list[dict[str, object]] = Field(default_factory=list)


# ──────────────── 附属服务解析 ────────────────


def _service(services: Any, name: str, reason: str):
    """按服务名取附属插件的能力，缺失时同时给出可直接展示的原因。

    附属插件未安装或未启用属于正常状态（用户没装），不是错误，所以返回
    (None, 原因) 而不是抛异常，由调用方决定怎么回话。
    """

    require = getattr(services, "require", None)
    if not callable(require):
        return None, reason
    try:
        return require(name), ""
    except PluginError:
        return None, reason


def _service_available(services: Any, name: str) -> bool:
    """只读判断某个服务是否已注册，用于能力清单的 ready/unavailable 标记。"""

    get = getattr(services, "get", None)
    if not callable(get):
        return False
    try:
        return get(name) is not None
    except Exception:
        logger.opt(exception=True).warning("读取服务可用状态失败")
        return False


_TOKEN_UPGRADE_MESSAGE = "Token 获取插件版本过旧，请升级后再使用短信登录"


async def _token_supports_account_uid(services: Any) -> bool:
    """新版 Token 插件才提供账号归属校验能力；旧版必须提前拦截。"""

    service, _ = _service(services, "signflow.token.login.account_uid", "")
    if service is None:
        return False
    try:
        supported = service()
        if isawaitable(supported):
            supported = await supported
        return bool(supported)
    except Exception:
        logger.opt(exception=True).warning("检查 Token 插件账号校验能力失败")
        return False


def _gacha_service(services: Any, name: str):
    """按服务名取抽卡插件的能力。"""

    return _service(services, name, _text("api.gachaDisabled", "抽卡记录插件未启用"))


def _cookie_acquire(services: Any) -> tuple[object | None, int, str]:
    """解析 Cookie 获取服务；不可调用时与「未安装」分开报错。"""

    get = getattr(services, "get", None)
    service = get("signflow.cookie") if callable(get) else None
    if service is None:
        return None, 400, _text("api.cookieDisabled", "Cookie 获取插件未启用")
    acquire = getattr(service, "acquire", service)
    if not callable(acquire):
        return None, 500, _text("api.cookieUnavailable", "Cookie 获取插件不可用")
    return acquire, 0, ""


async def _cookie_capability(services: Any) -> tuple[set[str] | None, str]:
    """读取 Cookie 插件的有效字段集合。

    返回 `None` 表示插件没有声明字段清单，按契约默认支持全部凭据字段；返回空集
    表示声明不可用（读取异常或格式不对），此时不发布任何获取动作，也不允许调用
    获取接口，避免能力声明失效时意外扩展到所有平台。
    """

    from .providers import PROVIDERS

    allowed = {provider.token_field for provider in PROVIDERS}
    get = getattr(services, "get", None)
    service = get("signflow.cookie.fields") if callable(get) else None
    if service is None:
        return None, ""
    try:
        declared = service()
        if isawaitable(declared):
            declared = await declared
    except Exception as error:  # noqa: BLE001 - 第三方插件字段声明失败按不可用处理
        # 不记录第三方异常文本，避免把插件调试信息里的敏感内容带进日志。
        logger.warning(f"Cookie 获取插件字段清单读取失败：{error.__class__.__name__}")
        return set(), _text(
            "api.cookieFieldsUnavailable", "Cookie 获取插件字段清单不可用"
        )
    if not isinstance(declared, (list, tuple, set)):
        return set(), _text(
            "api.cookieFieldsUnavailable", "Cookie 获取插件字段清单不可用"
        )
    return {str(item) for item in declared} & allowed, ""


async def _token_actions(services: Any) -> dict[str, tuple[str, ...]]:
    """读取 Token 插件登记的动作表；旧插件没有该服务时返回空表。

    动作表只描述当前能做什么，不打开登录会话、不访问上游、不读凭据原文。
    缺少描述时页面只显示能确认支持的操作，既有接口仍可继续调用。
    """

    get = getattr(services, "get", None)
    service = get("signflow.token.capabilities") if callable(get) else None
    if service is None:
        return {}
    try:
        actions = service()
        if isawaitable(actions):
            actions = await actions
    except Exception:
        logger.opt(exception=True).warning("Token 能力清单读取失败")
        return {}
    if not isinstance(actions, dict):
        return {}
    normalized: dict[str, tuple[str, ...]] = {}
    for field, values in actions.items():
        if isinstance(values, (list, tuple, set)):
            normalized[str(field)] = tuple(str(value) for value in values)
    return normalized


def _community_facade(plugin: Any):
    """取核心插件的账号门面；核心自身未就绪时返回 `(None, 原因)`。"""

    accessor = getattr(plugin, "community", None)
    if callable(accessor):
        try:
            facade = accessor()
        except Exception:
            logger.opt(exception=True).warning("取社区账号门面失败")
            return None, _text("api.coreNotReady", "游戏社区核心插件未就绪")
        if facade is None:
            return None, _text("api.coreNotReady", "游戏社区核心插件未就绪")
        return facade, ""
    service, reason = _service(
        getattr(plugin, "services", None),
        "signflow.community",
        _text("api.coreDisabled", "游戏社区核心插件未启用"),
    )
    if service is None:
        return None, reason
    try:
        return service(), ""
    except Exception:
        logger.opt(exception=True).warning("取社区账号门面失败")
        return None, _text("api.coreNotReady", "游戏社区核心插件未就绪")


def _account_out(account) -> AccountOut:
    """把账号投影转成对外视图，凭据只暴露字段名。"""

    return AccountOut(
        uid=account.uid,
        name=account.name,
        enabled=account.enabled,
        lastSignedOn=account.last_signed_on,
        coinBlockedOn=getattr(account, "coin_blocked_on", ""),
        configured=sorted(name for name, value in account.tokens.items() if value),
        games=dict(getattr(account, "game_switches", {}) or {}),
    )


# ──────────────── 本机工具页路由 ────────────────


def _empty_sign_message(plugin: Any, force: bool) -> str:
    """空轮次不覆盖上一轮报告，也不把空结果当作成功。"""
    facade, reason = _community_facade(plugin)
    if facade is None:
        return _text("api.notRun", "未执行签到：{reason}", reason=reason)
    accounts = facade.accounts()
    if not accounts:
        return _text("api.addAccount", "请先添加社区账号并填写凭据")
    enabled = [account for account in accounts if account.enabled]
    if not enabled:
        return _text("api.allDisabled", "全部社区账号均已停用")
    configured = [account for account in enabled if any(account.tokens.values())]
    if not configured:
        return _text("api.noCredentials", "已启用的账号均未填写凭据")
    today = local_today()
    if not force and all(a.last_signed_on == today for a in configured):
        return _text("api.alreadyComplete", "今日已全部签到，如需重试请使用强制签到")
    return _text(
        "api.noResults", "本轮没有产生签到结果，请检查游戏开关、凭据和最近签到记录"
    )


class SignInBusy(ValueError):
    """已有一轮签到占用执行锁。"""


class SignFlowRoutes:
    """核心插件的本机工具页 HTTP 路由集合。

    宿主按 `collect_route_decls` 收集本类公开方法上的 `@plugin_route` 声明，
    由 `Plugin` 多继承后随插件启停挂载/卸载。方法只取 `self` 与 `request`
    两个参数，返回 Pydantic 模型或可 JSON 序列化的字典；响应统一由宿主网关
    补 `Cache-Control: no-store`，不自行构造 Response。
    """

    services: Any

    @plugin_route("/notes/query", methods=["POST"], local_tool=True)
    async def query_daily_notes(self, request: Request) -> NotesQueryOut:
        """按账号组查询游戏内日常便笺。"""

        require_host_ui(request)
        payload = await _json_body(request, NotesQueryIn, default=NotesQueryIn())

        service, reason = _service(
            self.services,
            "signflow.notes",
            _text("api.notesDisabled", "日常便笺插件未启用"),
        )
        if service is None:
            return NotesQueryOut(code=400, status="error", message=reason)

        try:
            # 服务本身就是协程方法，由宿主 CallGate 包住；这里直接 await 才能让
            # 便笺插件停用时等到在途查询结束，而不是拿到一个已经失效的门面。
            data = await service(payload.accountIds)
        except ValueError as error:
            # 账号组不存在等参数问题由宿主抛出，原样回给调用方便于定位。
            return NotesQueryOut(code=400, status="error", message=str(error))
        except Exception:
            logger.opt(exception=True).warning("日常便笺查询失败")
            return NotesQueryOut(
                code=500,
                status="error",
                message=_text("api.notesQuery", "日常便笺查询失败"),
            )

        return NotesQueryOut(
            message=_text("api.notesCount", "共 {count} 条日常便笺", count=len(data)),
            data=list(data),
        )

    @plugin_route("/metadata", methods=["GET"], local_tool=True)
    async def get_metadata(self, request: Request) -> MetadataOut:
        """返回稳定平台 ID、凭据字段与当前可用服务，不访问上游或凭据。"""

        require_host_ui(request)

        from .providers import PROVIDERS

        services = self.services
        actions = await _token_actions(services)
        acquire_cookie, _, _ = _cookie_acquire(services)
        cookie_fields, cookie_fields_error = await _cookie_capability(services)
        cookie_ready = acquire_cookie is not None and not cookie_fields_error
        if cookie_ready and cookie_fields is None:
            cookie_fields = {provider.token_field for provider in PROVIDERS}
        credentials = []
        for provider in PROVIDERS:
            field_actions = list(actions.get(provider.token_field, ()))
            if (
                cookie_ready
                and cookie_fields is not None
                and provider.token_field in cookie_fields
            ):
                field_actions.append("cookie")
            credentials.append(
                CredentialMetadata(
                    platformId=provider.platform_id,
                    field=provider.token_field,
                    labelKey=provider.label_key,
                    actions=field_actions,
                    games=[
                        GameMetadata(id=game.id, name=game.name)
                        for game in provider.games
                    ],
                )
            )
        features = {
            "notes": "ready"
            if _service_available(services, "signflow.notes")
            else "unavailable",
            "gacha": "ready"
            if _service_available(services, "signflow.gacha")
            else "unavailable",
            "token": "ready"
            if _service_available(services, "signflow.token")
            else "unavailable",
            "cookie": "ready" if cookie_ready else "unavailable",
        }
        return MetadataOut(
            message=_text("api.loadedMetadata", "能力清单已加载"),
            credentials=credentials,
            features=features,
        )

    @plugin_route("/cookie/acquire", methods=["POST"], local_tool=True)
    async def acquire_cookie_value(self, request: Request) -> CookieAcquireOut:
        """调用可选的 Cookie 获取插件，返回可填入账号草稿的凭据字段。

        宿主与核心插件不内置任何 Cookie 获取渠道；只有用户另装了提供
        signflow.cookie 服务的插件，这个接口与弹窗里的「获取 Cookie」按钮才可用。
        返回值只回给当前账号的草稿，用户确认保存前不会写进账号文件。
        """

        require_host_ui(request)
        await require_unlocked(self.services)
        payload = await _json_body(request, CookieAcquireIn)

        from .providers import PROVIDERS

        allowed = {provider.token_field for provider in PROVIDERS}
        field = str(payload.field or "").strip()
        if field not in allowed:
            return CookieAcquireOut(
                code=400,
                status="error",
                message=_text("api.unsupportedCredential", "不支持的凭据类型"),
            )

        acquire, error_code, error_message = _cookie_acquire(self.services)
        if acquire is None:
            return CookieAcquireOut(
                code=error_code, status="error", message=error_message
            )

        declared_fields, fields_error = await _cookie_capability(self.services)
        if fields_error:
            return CookieAcquireOut(code=500, status="error", message=fields_error)
        effective_fields = allowed if declared_fields is None else declared_fields
        if field not in effective_fields:
            return CookieAcquireOut(
                code=400,
                status="error",
                message=_text("api.cookieUnsupported", "Cookie 获取插件不支持该凭据"),
            )

        try:
            result = acquire(field)
            if isawaitable(result):
                result = await result
        except Exception as error:  # noqa: BLE001 - 第三方插件异常可能带凭据原文
            # 不返回、也不记录第三方异常的原文或 traceback：Cookie 插件解析失败时
            # 异常消息里可能夹带 Cookie/请求头，只能保留异常类型。
            logger.warning(f"获取 Cookie 失败：{error.__class__.__name__}")
            return CookieAcquireOut(
                code=500,
                status="error",
                message=_text("api.cookieFailed", "获取 Cookie 失败，请稍后重试"),
            )

        values: dict[str, str] = {}
        if isinstance(result, str):
            if result.strip():
                values[field] = result
        elif isinstance(result, dict):
            # 单字段契约：只接受本次请求的字段，避免插件顺带返回的其它凭据
            # 覆盖面板草稿里的值。
            value = result.get(field)
            if isinstance(value, str) and value.strip():
                values[field] = value
        else:
            return CookieAcquireOut(
                code=500,
                status="error",
                message=_text("api.cookieInvalidFormat", "Cookie 获取插件返回格式无效"),
            )
        if field not in values:
            return CookieAcquireOut(
                code=400,
                status="error",
                message=_text("api.credentialMissing", "未获取到该凭据，请稍后重试"),
            )

        return CookieAcquireOut(
            message=_text("api.cookieAcquired", "Cookie 已获取"),
            field=field,
            values=values,
        )

    @plugin_route("/gacha/games", methods=["GET"], local_tool=True)
    async def get_gacha_games(self, request: Request) -> GachaGamesOut:
        """返回抽卡插件已接通协议的游戏列表。"""

        require_host_ui(request)

        games_service, reason = _gacha_service(self.services, "signflow.gacha.games")
        if games_service is None:
            return GachaGamesOut(code=400, status="error", message=reason)

        try:
            games = await games_service()
        except Exception:
            logger.opt(exception=True).warning("抽卡游戏列表读取失败")
            return GachaGamesOut(
                code=500,
                status="error",
                message=_text("api.gachaList", "抽卡游戏列表读取失败"),
            )

        return GachaGamesOut(
            message=_text("api.gameCount", "共 {count} 个游戏已支持", count=len(games)),
            games=list(games),
        )

    @plugin_route("/gacha/query", methods=["POST"], local_tool=True)
    async def query_gacha_records(self, request: Request) -> GachaQueryOut:
        """查询已入库的抽卡记录，按游戏、角色与卡池筛选后分页。"""

        require_host_ui(request)
        payload = await _json_body(request, GachaQueryIn, default=GachaQueryIn())

        service, reason = _gacha_service(self.services, "signflow.gacha")
        if service is None:
            return GachaQueryOut(code=400, status="error", message=reason)

        try:
            result = await service(
                payload.game,
                player_uid=payload.playerUid,
                pool=payload.pool,
                page=payload.page,
                page_size=payload.pageSize,
            )
        except ValueError as error:
            # 存档损坏等本地问题由抽卡插件抛出，原样回给调用方便于定位。
            return GachaQueryOut(code=400, status="error", message=str(error))
        except Exception:
            logger.opt(exception=True).warning("抽卡记录查询失败")
            return GachaQueryOut(
                code=500,
                status="error",
                message=_text("api.gachaQuery", "抽卡记录查询失败"),
            )

        return GachaQueryOut(
            message=_text(
                "api.gachaCount", "共 {count} 条抽卡记录", count=result.get("total", 0)
            ),
            data=list(result.get("data") or []),
            total=int(result.get("total") or 0),
            players=list(result.get("players") or []),
            pools=list(result.get("pools") or []),
        )

    @plugin_route("/gacha/fetch", methods=["POST"], local_tool=True)
    async def fetch_gacha_records(self, request: Request) -> GachaFetchOut:
        """读取一个角色的抽卡记录并入库存档。

        只由用户点「获取记录」时调用一次：后端不排定时任务、不在启用时预热，
        也不在读取成功后自己再拉一轮。刷新列表请用 `/gacha/query`，它只读本地
        存档，不打上游接口。
        """

        require_host_ui(request)
        await require_unlocked(self.services)
        payload = await _json_body(request, GachaFetchIn)

        fetch_service, reason = _gacha_service(self.services, "signflow.gacha.fetch")
        if fetch_service is None:
            return GachaFetchOut(code=400, status="error", message=reason)

        try:
            result = await fetch_service(
                payload.game,
                account_uid=payload.accountUid,
                player_uid=payload.playerUid,
                max_pages=payload.maxPages,
            )
        except ValueError as error:
            # 凭据缺失、正在读取、暂未支持等都可直接展示给用户。
            return GachaFetchOut(code=400, status="error", message=str(error))
        except Exception:
            logger.opt(exception=True).warning("抽卡记录读取失败")
            return GachaFetchOut(
                code=500,
                status="error",
                message=_text("api.gachaFetch", "抽卡记录读取失败"),
            )

        warnings = list(result.get("warnings") or [])
        added = int(result.get("added") or 0)
        fetched = int(result.get("fetched") or 0)
        return GachaFetchOut(
            code=200,
            status="partial" if warnings else "success",
            message=_text(
                "api.gachaAdded",
                "读取 {fetched} 条，新增 {added} 条",
                fetched=fetched,
                added=added,
            ),
            added=added,
            fetched=fetched,
            warnings=warnings,
        )

    @plugin_route("/token/status", methods=["POST"], local_tool=True)
    async def query_token_status(self, request: Request) -> TokenStatusOut:
        """按账号组盘点各平台社区凭据的配置与格式状态。"""

        require_host_ui(request)
        payload = await _json_body(request, TokenStatusIn, default=TokenStatusIn())

        service, reason = _service(
            self.services,
            "signflow.token",
            _text("api.tokenDisabled", "Token 获取插件未启用"),
        )
        if service is None:
            return TokenStatusOut(code=400, status="error", message=reason)

        try:
            data = await service(payload.accountIds)
        except ValueError as error:
            return TokenStatusOut(code=400, status="error", message=str(error))
        except Exception:
            logger.opt(exception=True).warning("凭据状态盘点失败")
            return TokenStatusOut(
                code=500,
                status="error",
                message=_text("api.credentialStatus", "凭据状态盘点失败"),
            )

        return TokenStatusOut(
            message=_text("api.groupsCount", "共 {count} 个账号组", count=len(data)),
            data=list(data),
        )

    @plugin_route("/token/refresh", methods=["POST"], local_tool=True)
    async def refresh_token_credential(self, request: Request) -> TokenRefreshOut:
        """刷新指定账号组的社区凭据并写回。"""

        require_host_ui(request)
        await require_unlocked(self.services)
        payload = await _json_body(request, TokenRefreshIn)

        service, reason = _service(
            self.services,
            "signflow.token.refresh",
            _text("api.tokenDisabled", "Token 获取插件未启用"),
        )
        if service is None:
            return TokenRefreshOut(code=400, status="error", message=reason)

        try:
            result = await service(payload.accountUid, payload.fields)
        except ValueError as error:
            # 账号不存在、没有可刷新凭据等都可直接展示给用户。
            return TokenRefreshOut(code=400, status="error", message=str(error))
        except Exception:
            logger.opt(exception=True).warning("凭据刷新失败")
            return TokenRefreshOut(
                code=500,
                status="error",
                message=_text("api.credentialRefresh", "凭据刷新失败"),
            )

        items = list(result.get("items") or [])
        failed = [item for item in items if not item.get("refreshed")]
        return TokenRefreshOut(
            code=200,
            status="partial" if failed else "success",
            message=_text(
                "api.refreshed",
                "共刷新 {count} 项，失败 {failed} 项",
                count=len(items),
                failed=len(failed),
            ),
            uid=str(result.get("uid") or ""),
            items=items,
        )

    @plugin_route("/token/login/open", methods=["POST"], local_tool=True)
    async def open_token_login(self, request: Request) -> TokenLoginOpenOut:
        """为指定账号组开启一次库街区短信登录会话。"""

        require_host_ui(request)
        await require_unlocked(self.services)
        payload = await _json_body(request, TokenLoginOpenIn)

        service, reason = _service(
            self.services,
            "signflow.token.login",
            _text("api.tokenDisabled", "Token 获取插件未启用"),
        )
        if service is None:
            return TokenLoginOpenOut(code=400, status="error", message=reason)
        if not await _token_supports_account_uid(self.services):
            return TokenLoginOpenOut(
                code=400,
                status="error",
                message=_text("api.tokenUpgrade", _TOKEN_UPGRADE_MESSAGE),
            )

        try:
            result = await service(payload.accountUid, payload.phone)
        except ValueError as error:
            return TokenLoginOpenOut(code=400, status="error", message=str(error))
        except Exception:
            logger.opt(exception=True).warning("开启短信登录失败")
            return TokenLoginOpenOut(
                code=500,
                status="error",
                message=_text("api.smsOpen", "开启短信登录失败"),
            )

        return TokenLoginOpenOut(
            message=_text("api.smsVerify", "请完成人机验证后发送短信"),
            sessionId=str(result.get("sessionId") or ""),
            captchaId=str(result.get("captchaId") or ""),
        )

    @plugin_route("/token/login/send", methods=["POST"], local_tool=True)
    async def send_token_login_code(self, request: Request) -> TokenLoginSendOut:
        """发送短信验证码。自动验证没跑通时返回 sent=False 而不是报错。"""

        require_host_ui(request)
        await require_unlocked(self.services)
        payload = await _json_body(request, TokenLoginSendIn)

        service, reason = _service(
            self.services,
            "signflow.token.login.send",
            _text("api.tokenDisabled", "Token 获取插件未启用"),
        )
        if service is None:
            return TokenLoginSendOut(code=400, status="error", message=reason)
        if not await _token_supports_account_uid(self.services):
            return TokenLoginSendOut(
                code=400,
                status="error",
                message=_text("api.tokenUpgrade", _TOKEN_UPGRADE_MESSAGE),
            )

        try:
            result = await service(
                payload.sessionId, payload.verification, automatic=payload.automatic
            )
        except ValueError as error:
            return TokenLoginSendOut(
                code=400,
                status="error",
                message=str(error),
                sessionExpired=getattr(error, "code", "") == "session_expired",
            )
        except Exception:
            logger.opt(exception=True).warning("发送短信验证码失败")
            return TokenLoginSendOut(
                code=500,
                status="error",
                message=_text("api.smsSend", "发送短信验证码失败"),
            )

        sent = bool(result.get("sent"))
        return TokenLoginSendOut(
            code=200,
            status="success" if sent else "partial",
            message=str(result.get("message") or ""),
            sent=sent,
        )

    @plugin_route("/token/login/submit", methods=["POST"], local_tool=True)
    async def submit_token_login_code(self, request: Request) -> TokenLoginSubmitOut:
        """提交验证码；成功后库街区凭据已写回账号组。"""

        require_host_ui(request)
        await require_unlocked(self.services)
        payload = await _json_body(request, TokenLoginSubmitIn)

        service, reason = _service(
            self.services,
            "signflow.token.login.submit",
            _text("api.tokenDisabled", "Token 获取插件未启用"),
        )
        if service is None:
            return TokenLoginSubmitOut(code=400, status="error", message=reason)
        if not await _token_supports_account_uid(self.services):
            return TokenLoginSubmitOut(
                code=400,
                status="error",
                message=_text("api.tokenUpgrade", _TOKEN_UPGRADE_MESSAGE),
            )

        try:
            result = await service(payload.sessionId, payload.code, payload.accountUid)
        except ValueError as error:
            return TokenLoginSubmitOut(
                code=400,
                status="error",
                message=str(error),
                sessionExpired=getattr(error, "code", "") == "session_expired",
            )
        except Exception:
            logger.opt(exception=True).warning("提交短信验证码失败")
            return TokenLoginSubmitOut(
                code=500,
                status="error",
                message=_text("api.smsSubmit", "提交短信验证码失败"),
            )

        return TokenLoginSubmitOut(
            message=str(
                result.get("message") or _text("api.kuroSaved", "库街区凭据已保存")
            ),
            uid=str(result.get("uid") or ""),
            field=str(result.get("field") or ""),
        )

    @plugin_route("/token/login/cancel", methods=["POST"], local_tool=True)
    async def cancel_token_login(self, request: Request) -> TokenLoginCancelOut:
        """用户关闭短信登录窗口时立刻释放服务端会话。

        会话槽位与手机号不留在服务端等待自然过期；旧版 Token 插件没有这个
        服务，按失败返回，调用方忽略即可。
        """

        require_host_ui(request)
        await require_unlocked(self.services)
        payload = await _json_body(request, TokenLoginCancelIn)

        service, reason = _service(
            self.services,
            "signflow.token.login.cancel",
            _text("api.tokenDisabled", "Token 获取插件未启用"),
        )
        if service is None:
            return TokenLoginCancelOut(code=400, status="error", message=reason)
        try:
            await service(payload.sessionId)
        except Exception:
            logger.opt(exception=True).warning("关闭短信登录会话失败")
            return TokenLoginCancelOut(
                code=500,
                status="error",
                message=_text("api.smsClose", "关闭短信登录会话失败"),
            )
        return TokenLoginCancelOut(message=_text("api.smsClosed", "短信登录会话已关闭"))

    @plugin_route("/token/qr/create", methods=["POST"], local_tool=True)
    async def create_token_qr(self, request: Request) -> TokenQrCreateOut:
        """创建森空岛或米游社扫码登录二维码，由 Token 获取插件执行。

        扫码属于「获取凭据」能力：Token 获取插件未启用时明确拒绝，核心插件
        不直接调用上游协议，避免绕过受控插件门禁。
        """

        require_host_ui(request)
        await require_unlocked(self.services)
        payload = await _json_body(request, TokenQrCreateIn)

        service, reason = _service(
            self.services,
            "signflow.token.qr.create",
            _text("api.tokenDisabled", "Token 获取插件未启用"),
        )
        if service is None:
            return TokenQrCreateOut(code=400, status="error", message=reason)
        try:
            result = await service(payload.provider)
        except ValueError as error:
            return TokenQrCreateOut(
                code=int(getattr(error, "status", 400)),
                status="error",
                message=str(error),
            )
        except Exception as error:
            logger.warning("创建 Token 二维码失败: %s", type(error).__name__)
            return TokenQrCreateOut(
                code=500,
                status="error",
                message=_text("api.qrCreate", "二维码创建失败，请稍后重试"),
            )

        return TokenQrCreateOut(
            ticket=str(result.get("ticket") or ""),
            qr_url=str(result.get("qr_url") or ""),
            device=str(result.get("device") or ""),
        )

    @plugin_route("/token/qr/check", methods=["POST"], local_tool=True)
    async def check_token_qr(self, request: Request) -> TokenQrCheckOut:
        """轮询二维码状态；确认后按平台返回 scanCode 或完整 Cookie。"""

        require_host_ui(request)
        await require_unlocked(self.services)
        payload = await _json_body(request, TokenQrCheckIn)

        service, reason = _service(
            self.services,
            "signflow.token.qr.check",
            _text("api.tokenDisabled", "Token 获取插件未启用"),
        )
        if service is None:
            return TokenQrCheckOut(code=400, status="error", message=reason)
        try:
            result = await service(payload.provider, payload.ticket, payload.device)
        except ValueError as error:
            return TokenQrCheckOut(
                code=int(getattr(error, "status", 400)),
                status="Error",
                message=str(error),
            )
        except Exception as error:
            logger.warning("查询 Token 二维码状态失败: %s", type(error).__name__)
            return TokenQrCheckOut(
                code=500,
                status="Error",
                message=_text("api.qrStatus", "二维码状态查询失败，请稍后重试"),
            )

        return TokenQrCheckOut(
            status=str(result.get("status") or "Error"),
            message=str(result.get("message") or ""),
            scan_code=str(result.get("scan_code") or ""),
            cookies_str=str(result.get("cookies_str") or ""),
        )

    @plugin_route("/token/qr/save", methods=["POST"], local_tool=True)
    async def save_token_qr(self, request: Request) -> TokenCredentialOut:
        """把扫码确认后的凭据兑换并写入指定社区账号。"""

        require_host_ui(request)
        await require_unlocked(self.services)
        payload = await _json_body(request, TokenQrSaveIn)

        service, reason = _service(
            self.services,
            "signflow.token.qr.save",
            _text("api.tokenDisabled", "Token 获取插件未启用"),
        )
        if service is None:
            return TokenCredentialOut(code=400, status="error", message=reason)
        try:
            result = await service(
                payload.accountUid, payload.provider, payload.credential
            )
        except ValueError as error:
            return TokenCredentialOut(
                code=int(getattr(error, "status", 400)),
                status="error",
                message=str(error),
            )
        except Exception as error:
            logger.warning("保存 Token 扫码凭据失败: %s", type(error).__name__)
            return TokenCredentialOut(
                code=500,
                status="error",
                message=_text("api.tokenSave", "Token 保存失败，请稍后重试"),
            )
        return TokenCredentialOut(
            uid=str(result.get("uid") or ""),
            field=str(result.get("field") or ""),
            message=str(
                result.get("message") or _text("api.tokenSaved", "Token 已保存")
            ),
        )

    @plugin_route("/token/password/login", methods=["POST"], local_tool=True)
    async def password_token_login(self, request: Request) -> TokenCredentialOut:
        """用塔吉多账号密码换取凭据并写入账号；不保存密码。"""

        require_host_ui(request)
        await require_unlocked(self.services)
        payload = await _json_body(request, TokenPasswordLoginIn)

        service, reason = _service(
            self.services,
            "signflow.token.password.login",
            _text("api.tokenDisabled", "Token 获取插件未启用"),
        )
        if service is None:
            return TokenCredentialOut(code=400, status="error", message=reason)
        try:
            result = await service(
                payload.accountUid, payload.phone, payload.password.get_secret_value()
            )
        except ValueError as error:
            return TokenCredentialOut(
                code=int(getattr(error, "status", 400)),
                status="error",
                message=_text("api.credentialChanged", "凭据已变更，请重新登录")
                if getattr(error, "status", 400) == 409
                else _text("api.badLogin", "登录失败，请检查账号或密码"),
            )
        except Exception as error:
            logger.warning("塔吉多账密获取 Token 失败: %s", type(error).__name__)
            return TokenCredentialOut(
                code=500,
                status="error",
                message=_text("api.taygedoLogin", "塔吉多登录失败，请稍后重试"),
            )
        return TokenCredentialOut(
            uid=str(result.get("uid") or ""),
            field=str(result.get("field") or ""),
            message=str(
                result.get("message")
                or _text("api.taygedoSaved", "塔吉多 Token 已保存")
            ),
        )

    # ──────────────── 账号管理 ────────────────

    @plugin_route("/accounts", methods=["GET"], local_tool=True)
    async def list_accounts(self, request: Request) -> AccountsOut:
        """返回全部社区账号；凭据只报「已配置」不回报文。"""

        require_host_ui(request)

        facade, reason = _community_facade(self)
        if facade is None:
            return AccountsOut(code=400, status="error", message=reason)
        return AccountsOut(accounts=[_account_out(item) for item in facade.accounts()])

    @plugin_route("/accounts", methods=["POST"], local_tool=True)
    async def create_account(self, request: Request) -> AccountOut:
        """新建空账号，返回带 uid 的账号视图。"""

        require_host_ui(request)
        await require_unlocked(self.services)
        payload = await _json_body(request, AccountCreateIn, default=AccountCreateIn())

        facade, reason = _community_facade(self)
        if facade is None:
            raise HTTPException(status_code=400, detail=reason)
        try:
            account = facade.create_account(payload.name)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        return _account_out(account)

    @plugin_route("/accounts/update", methods=["POST"], local_tool=True)
    async def update_account(self, request: Request) -> AccountOut:
        """改名、启停或改凭据；账号不存在或凭据字段名不合法时回 400。"""

        require_host_ui(request)
        await require_unlocked(self.services)
        payload = await _json_body(request, AccountUpdateIn)

        facade, reason = _community_facade(self)
        if facade is None:
            raise HTTPException(status_code=400, detail=reason)
        try:
            account = facade.update_account(
                payload.uid,
                name=payload.name,
                enabled=payload.enabled,
                tokens=payload.tokens,
                device_id=payload.deviceId,
                device_fp=payload.deviceFp,
                coin_blocked_on=payload.coinBlockedOn,
                games=payload.games,
            )
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        return _account_out(account)

    @plugin_route("/accounts/delete", methods=["POST"], local_tool=True)
    async def delete_account(self, request: Request) -> AccountDeleteOut:
        """删除账号；不存在时回 400 而不是静默成功。"""

        require_host_ui(request)
        await require_unlocked(self.services)
        payload = await _json_body(request, AccountDeleteIn)

        facade, reason = _community_facade(self)
        if facade is None:
            raise HTTPException(status_code=400, detail=reason)
        if not facade.delete_account(payload.uid):
            raise HTTPException(
                status_code=400, detail=_text("api.accountNotFound", "账号不存在")
            )
        return AccountDeleteOut(message=_text("api.deleted", "已删除"))

    @plugin_route("/sign/run", methods=["POST"], local_tool=True)
    async def post_sign_run(self, request: Request) -> SignRunOut:
        """跑一轮签到并返回结果列表；落盘与通知由调用方决定。"""

        require_host_ui(request)
        await require_unlocked(self.services)
        payload = await _json_body(request, SignRunIn, default=SignRunIn())

        service, reason = _service(
            self.services,
            "signflow.sign",
            _text("api.coreDisabled", "游戏社区核心插件未启用"),
        )
        if service is None:
            return SignRunOut(code=400, status="error", message=reason)

        try:
            results = await service(force=payload.force)
            if not results:
                return SignRunOut(
                    message=_empty_sign_message(self, payload.force), results=[]
                )
        except SignInBusy as error:
            return SignRunOut(code=409, status="error", message=str(error))
        except ValueError as error:
            return SignRunOut(code=400, status="error", message=str(error))
        except Exception:
            logger.opt(exception=True).warning("社区签到失败")
            return SignRunOut(
                code=500,
                status="error",
                message=_text("api.signFailed", "社区签到失败"),
            )

        signed = sum(1 for item in results if item.get("status") == "成功")
        already_signed = sum(1 for item in results if item.get("status") == "已签到")
        skipped = sum(1 for item in results if item.get("status") == "跳过")
        pending = sum(1 for item in results if item.get("status") == "待验证")
        # 「失败」取剩余量：风控等非标准状态在面板上本来就按失败展示，这里跟着走，
        # 才能保证弹窗里的分档加起来等于结果总数。
        failed = max(0, len(results) - signed - already_signed - skipped - pending)
        # 跳过与待验证单列，和面板上的分档保持一致；否则弹窗里的数字加起来对不上总数。
        parts = [
            _text("tool.status.countSuccess", "成功 {count}", count=signed),
            _text("tool.status.countAlready", "已签到 {count}", count=already_signed),
        ]
        if skipped:
            parts.append(
                _text("tool.status.countSkipped", "跳过 {count}", count=skipped)
            )
        if pending:
            parts.append(
                _text("tool.status.countPending", "待验证 {count}", count=pending)
            )
        parts.append(_text("tool.status.countFailed", "失败 {count}", count=failed))
        # 每条结果带上本轮时间，前端按平台→账号→任务展示时不必各自猜时间。
        finished_at = ""
        reports = getattr(self, "_reports", None)
        payload = reports.load() if reports is not None else None
        if isinstance(payload, dict):
            finished_at = str(payload.get("finished_at") or "")
        stamped = [
            {**item, "time": item.get("time") or finished_at}
            for item in results
            if isinstance(item, dict)
        ]
        return SignRunOut(
            message=_text(
                "api.signComplete",
                "签到完成：{summary}",
                summary=_text("tool.status.listSeparator", "，").join(parts),
            ),
            results=stamped,
            signed=signed,
            skipped=already_signed,
            failed=failed,
            finishedAt=finished_at or None,
        )

    @plugin_route("/sign/result", methods=["GET"], local_tool=True)
    async def last_sign_result(self, request: Request) -> SignResultOut:
        """页面重开或宿主重启后仍能展示上一轮结果。"""

        require_host_ui(request)

        reports = getattr(self, "_reports", None)
        payload = reports.load() if reports is not None else None
        if payload is None:
            return SignResultOut(message=_text("api.noRecords", "暂无签到记录"))
        finished_at = str(payload.get("finished_at") or "") or None
        return SignResultOut(
            finishedAt=finished_at,
            results=[
                {**item, "time": item.get("time") or finished_at}
                for item in payload.get("results", [])
                if isinstance(item, dict)
            ],
        )
