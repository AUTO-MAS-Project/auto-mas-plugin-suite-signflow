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
"""核心插件对外接口：附属插件的查询能力统一由本插件代发。

便笺、抽卡、Token 与 Cookie 获取插件自己不开 HTTP 端点，本模块按服务名取用
它们的实现。这样前端只需要认识核心插件一个前缀，附属插件被停用时这里会明确
告知原因，而不是留下一个 404 让调用方猜。
"""

from __future__ import annotations

from inspect import isawaitable
from urllib.parse import urlsplit

from auto_mas_core import Plugin, PluginError
from auto_mas_core.host.models_schema import OutBase
from auto_mas_core.host.utils import get_logger
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from pydantic import BaseModel, Field

__all__ = ["require_host_ui", "router"]

router = APIRouter(prefix="/api/plugin/signflow", tags=["游戏社区"])

logger = get_logger("SignFlow 社区 API")

_PLUGIN_ID = "signflow"
_LOCAL_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


def require_host_ui(request: Request) -> None:
    """校验写请求确实来自本机宿主界面。

    宿主桥转发 `panel.request` 时会带上 `X-Plugin-Ui-Provider/Activation/Page`，
    但宿主自己的页面不发这些头，所以这里只做「带了就必须自洽」的校验：来源端口
    不是本机、Origin 不是本机、面板身份指向别的插件，或只给了部分头，一律拒绝。
    这样既不打断现有页面，也挡掉跨站页面与本机其它程序顺手调用写接口。
    """

    client = request.client
    if client is None or client.host not in _LOCAL_HOSTS:
        raise HTTPException(status_code=403, detail="此接口只允许本机调用")

    origin = request.headers.get("origin", "")
    if origin and urlsplit(origin).hostname not in _LOCAL_HOSTS:
        raise HTTPException(status_code=403, detail="请求来源不受信任")

    provider = request.headers.get("x-plugin-ui-provider", "")
    activation = request.headers.get("x-plugin-ui-activation", "")
    page = request.headers.get("x-plugin-ui-page", "")
    if provider and provider != _PLUGIN_ID:
        raise HTTPException(status_code=403, detail="面板身份与插件不符")
    if not provider and (activation or page):
        raise HTTPException(status_code=403, detail="缺少面板身份")


# 读写接口都挂来源校验：只读接口虽然不改数据，但会带出便笺、抽卡记录和
# 凭据状态，仍然只该由本机页面调用。宿主页面用 fetch 直调、不带
# X-Plugin-Ui-* 头，所以 require_host_ui 对「没有头但来源是本机」放行。
_readable = [Depends(require_host_ui)]
_writable = [Depends(require_host_ui)]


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


@router.post(
    "/notes/query",
    summary="查询日常便笺",
    response_model=NotesQueryOut,
    dependencies=_readable,
)
async def query_daily_notes(
    payload: NotesQueryIn = Body(...),
) -> NotesQueryOut:
    """按账号组查询游戏内日常便笺。"""

    try:
        notes = Plugin.services.require("signflow.notes")
    except PluginError:
        return NotesQueryOut(
            code=400,
            status="error",
            message="日常便笺插件未启用",
        )

    try:
        # 服务本身就是协程方法，由宿主 CallGate 包住；这里直接 await 才能让
        # 便笺插件停用时等到在途查询结束，而不是拿到一个已经失效的门面。
        data = await notes(payload.accountIds)
    except ValueError as error:
        # 账号组不存在等参数问题由宿主抛出，原样回给调用方便于定位。
        return NotesQueryOut(code=400, status="error", message=str(error))
    except Exception:
        logger.opt(exception=True).warning("日常便笺查询失败")
        return NotesQueryOut(code=500, status="error", message="日常便笺查询失败")

    return NotesQueryOut(message=f"共 {len(data)} 条日常便笺", data=list(data))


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


def _service(name: str, reason: str):
    """按服务名取附属插件的能力，缺失时同时给出可直接展示的原因。

    附属插件未安装或未启用属于正常状态（用户没装），不是错误，所以返回
    (None, 原因) 而不是抛异常，由调用方决定怎么回话。
    """

    try:
        return Plugin.services.require(name), ""
    except PluginError:
        return None, reason


_TOKEN_UPGRADE_MESSAGE = "Token 获取插件版本过旧，请升级后再使用短信登录"


async def _token_supports_account_uid() -> bool:
    """新版 Token 插件才提供账号归属校验能力；旧版必须提前拦截。"""

    service, _ = _service("signflow.token.login.account_uid", "")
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


def _gacha_service(name: str):
    """按服务名取抽卡插件的能力。"""

    return _service(name, "抽卡记录插件未启用")


def _cookie_acquire() -> tuple[object | None, int, str]:
    """解析 Cookie 获取服务；不可调用时与「未安装」分开报错。"""

    service = Plugin.services.get("signflow.cookie")
    if service is None:
        return None, 400, "Cookie 获取插件未启用"
    acquire = getattr(service, "acquire", service)
    if not callable(acquire):
        return None, 500, "Cookie 获取插件不可用"
    return acquire, 0, ""


async def _cookie_capability() -> tuple[set[str] | None, str]:
    """读取 Cookie 插件的有效字段集合。

    返回 `None` 表示插件没有声明字段清单，按契约默认支持全部凭据字段；返回空集
    表示声明不可用（读取异常或格式不对），此时不发布任何获取动作，也不允许调用
    获取接口，避免能力声明失效时意外扩展到所有平台。
    """

    from .providers import PROVIDERS

    allowed = {provider.token_field for provider in PROVIDERS}
    service = Plugin.services.get("signflow.cookie.fields")
    if service is None:
        return None, ""
    try:
        declared = service()
        if isawaitable(declared):
            declared = await declared
    except Exception as error:  # noqa: BLE001 - 第三方插件字段声明失败按不可用处理
        # 不记录第三方异常文本，避免把插件调试信息里的敏感内容带进日志。
        logger.warning(f"Cookie 获取插件字段清单读取失败：{error.__class__.__name__}")
        return set(), "Cookie 获取插件字段清单不可用"
    if not isinstance(declared, (list, tuple, set)):
        return set(), "Cookie 获取插件字段清单不可用"
    return {str(item) for item in declared} & allowed, ""


async def _token_actions() -> dict[str, tuple[str, ...]]:
    """读取 Token 插件登记的动作表；旧插件没有该服务时返回空表。

    动作表只描述当前能做什么，不打开登录会话、不访问上游、不读凭据原文。
    缺少描述时页面只显示能确认支持的操作，既有接口仍可继续调用。
    """

    service = Plugin.services.get("signflow.token.capabilities")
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


@router.get(
    "/metadata",
    summary="读取面板能力清单",
    response_model=MetadataOut,
    dependencies=_readable,
)
async def get_metadata() -> MetadataOut:
    """返回稳定平台 ID、凭据字段与当前可用服务，不访问上游或凭据。"""

    from .providers import PROVIDERS

    actions = await _token_actions()
    acquire_cookie, _, _ = _cookie_acquire()
    cookie_fields, cookie_fields_error = await _cookie_capability()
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
                    GameMetadata(id=game.id, name=game.name) for game in provider.games
                ],
            )
        )
    features = {
        "notes": "ready"
        if Plugin.services.get("signflow.notes") is not None
        else "unavailable",
        "gacha": "ready"
        if Plugin.services.get("signflow.gacha") is not None
        else "unavailable",
        "token": "ready"
        if Plugin.services.get("signflow.token") is not None
        else "unavailable",
        "cookie": "ready" if cookie_ready else "unavailable",
    }
    return MetadataOut(
        message="能力清单已加载", credentials=credentials, features=features
    )


class CookieAcquireIn(BaseModel):
    """获取 Cookie 的入参：只指定要补的凭据字段，不传账号或任何凭据。"""

    field: str = Field(min_length=1, max_length=64, description="凭据字段名")


class CookieAcquireOut(OutBase):
    """获取结果；values 写回「填入凭证」草稿，不直接落盘。"""

    field: str = ""
    values: dict[str, str] = Field(default_factory=dict)


@router.post(
    "/cookie/acquire",
    summary="通过 Cookie 获取插件获取凭据",
    response_model=CookieAcquireOut,
    dependencies=_writable,
)
async def acquire_cookie_value(
    payload: CookieAcquireIn = Body(...),
) -> CookieAcquireOut:
    """调用可选的 Cookie 获取插件，返回可填入账号草稿的凭据字段。

    宿主与核心插件不内置任何 Cookie 获取渠道；只有用户另装了提供
    signflow.cookie 服务的插件，这个接口与弹窗里的「获取 Cookie」按钮才可用。
    返回值只回给当前账号的草稿，用户确认保存前不会写进账号文件。
    """

    from .providers import PROVIDERS

    allowed = {provider.token_field for provider in PROVIDERS}
    field = str(payload.field or "").strip()
    if field not in allowed:
        return CookieAcquireOut(code=400, status="error", message="不支持的凭据类型")

    acquire, error_code, error_message = _cookie_acquire()
    if acquire is None:
        return CookieAcquireOut(code=error_code, status="error", message=error_message)

    declared_fields, fields_error = await _cookie_capability()
    if fields_error:
        return CookieAcquireOut(code=500, status="error", message=fields_error)
    effective_fields = allowed if declared_fields is None else declared_fields
    if field not in effective_fields:
        return CookieAcquireOut(
            code=400, status="error", message="Cookie 获取插件不支持该凭据"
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
            code=500, status="error", message="获取 Cookie 失败，请稍后重试"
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
            code=500, status="error", message="Cookie 获取插件返回格式无效"
        )
    if field not in values:
        return CookieAcquireOut(
            code=400, status="error", message="未获取到该凭据，请稍后重试"
        )

    return CookieAcquireOut(
        message="Cookie 已获取",
        field=field,
        values=values,
    )


@router.get(
    "/gacha/games",
    summary="查询已支持的抽卡游戏",
    response_model=GachaGamesOut,
    dependencies=_readable,
)
async def get_gacha_games() -> GachaGamesOut:
    """返回抽卡插件已接通协议的游戏列表。"""

    games_service, reason = _gacha_service("signflow.gacha.games")
    if games_service is None:
        return GachaGamesOut(code=400, status="error", message=reason)

    try:
        games = await games_service()
    except Exception:
        logger.opt(exception=True).warning("抽卡游戏列表读取失败")
        return GachaGamesOut(code=500, status="error", message="抽卡游戏列表读取失败")

    return GachaGamesOut(message=f"共 {len(games)} 个游戏已支持", games=list(games))


@router.post(
    "/gacha/query",
    summary="查询抽卡记录",
    response_model=GachaQueryOut,
    dependencies=_readable,
)
async def query_gacha_records(payload: GachaQueryIn = Body(...)) -> GachaQueryOut:
    """查询已入库的抽卡记录，按游戏、角色与卡池筛选后分页。"""

    service, reason = _gacha_service("signflow.gacha")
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
        return GachaQueryOut(code=500, status="error", message="抽卡记录查询失败")

    return GachaQueryOut(
        message=f"共 {result.get('total', 0)} 条抽卡记录",
        data=list(result.get("data") or []),
        total=int(result.get("total") or 0),
        players=list(result.get("players") or []),
        pools=list(result.get("pools") or []),
    )


@router.post(
    "/gacha/fetch",
    summary="读取抽卡记录",
    response_model=GachaFetchOut,
    dependencies=_writable,
)
async def fetch_gacha_records(payload: GachaFetchIn = Body(...)) -> GachaFetchOut:
    """读取一个角色的抽卡记录并入库存档。

    只由用户点「获取记录」时调用一次：后端不排定时任务、不在启用时预热，
    也不在读取成功后自己再拉一轮。刷新列表请用 `/gacha/query`，它只读本地
    存档，不打上游接口。
    """

    fetch_service, reason = _gacha_service("signflow.gacha.fetch")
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
        return GachaFetchOut(code=500, status="error", message="抽卡记录读取失败")

    warnings = list(result.get("warnings") or [])
    added = int(result.get("added") or 0)
    fetched = int(result.get("fetched") or 0)
    return GachaFetchOut(
        code=200,
        status="partial" if warnings else "success",
        message=f"读取 {fetched} 条，新增 {added} 条",
        added=added,
        fetched=fetched,
        warnings=warnings,
    )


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


@router.post(
    "/token/status",
    summary="盘点凭据状态",
    response_model=TokenStatusOut,
    dependencies=_readable,
)
async def query_token_status(payload: TokenStatusIn = Body(...)) -> TokenStatusOut:
    """按账号组盘点各平台社区凭据的配置与格式状态。"""

    service, reason = _service("signflow.token", "Token 获取插件未启用")
    if service is None:
        return TokenStatusOut(code=400, status="error", message=reason)

    try:
        data = await service(payload.accountIds)
    except ValueError as error:
        return TokenStatusOut(code=400, status="error", message=str(error))
    except Exception:
        logger.opt(exception=True).warning("凭据状态盘点失败")
        return TokenStatusOut(code=500, status="error", message="凭据状态盘点失败")

    return TokenStatusOut(message=f"共 {len(data)} 个账号组", data=list(data))


@router.post(
    "/token/refresh",
    summary="刷新凭据",
    response_model=TokenRefreshOut,
    dependencies=_writable,
)
async def refresh_token_credential(
    payload: TokenRefreshIn = Body(...),
) -> TokenRefreshOut:
    """刷新指定账号组的社区凭据并写回。"""

    service, reason = _service("signflow.token.refresh", "Token 获取插件未启用")
    if service is None:
        return TokenRefreshOut(code=400, status="error", message=reason)

    try:
        result = await service(payload.accountUid, payload.fields)
    except ValueError as error:
        # 账号不存在、没有可刷新凭据等都可直接展示给用户。
        return TokenRefreshOut(code=400, status="error", message=str(error))
    except Exception:
        logger.opt(exception=True).warning("凭据刷新失败")
        return TokenRefreshOut(code=500, status="error", message="凭据刷新失败")

    items = list(result.get("items") or [])
    failed = [item for item in items if not item.get("refreshed")]
    return TokenRefreshOut(
        code=200,
        status="partial" if failed else "success",
        message=f"共刷新 {len(items)} 项，失败 {len(failed)} 项",
        uid=str(result.get("uid") or ""),
        items=items,
    )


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
    password: str = Field(min_length=1, max_length=256)


class TokenCredentialOut(OutBase):
    """凭据已写回账号的结果，不回显凭据原文。"""

    uid: str = ""
    field: str = ""


@router.post(
    "/token/login/open",
    summary="开启短信登录",
    response_model=TokenLoginOpenOut,
    dependencies=_writable,
)
async def open_token_login(payload: TokenLoginOpenIn = Body(...)) -> TokenLoginOpenOut:
    """为指定账号组开启一次库街区短信登录会话。"""

    service, reason = _service("signflow.token.login", "Token 获取插件未启用")
    if service is None:
        return TokenLoginOpenOut(code=400, status="error", message=reason)
    if not await _token_supports_account_uid():
        return TokenLoginOpenOut(
            code=400, status="error", message=_TOKEN_UPGRADE_MESSAGE
        )

    try:
        result = await service(payload.accountUid, payload.phone)
    except ValueError as error:
        return TokenLoginOpenOut(code=400, status="error", message=str(error))
    except Exception:
        logger.opt(exception=True).warning("开启短信登录失败")
        return TokenLoginOpenOut(code=500, status="error", message="开启短信登录失败")

    return TokenLoginOpenOut(
        message="请完成人机验证后发送短信",
        sessionId=str(result.get("sessionId") or ""),
        captchaId=str(result.get("captchaId") or ""),
    )


@router.post(
    "/token/login/send",
    summary="发送短信验证码",
    response_model=TokenLoginSendOut,
    dependencies=_writable,
)
async def send_token_login_code(
    payload: TokenLoginSendIn = Body(...),
) -> TokenLoginSendOut:
    """发送短信验证码。自动验证没跑通时返回 sent=False 而不是报错。"""

    service, reason = _service("signflow.token.login.send", "Token 获取插件未启用")
    if service is None:
        return TokenLoginSendOut(code=400, status="error", message=reason)
    if not await _token_supports_account_uid():
        return TokenLoginSendOut(
            code=400, status="error", message=_TOKEN_UPGRADE_MESSAGE
        )

    try:
        result = await service(
            payload.sessionId, payload.verification, automatic=payload.automatic
        )
    except ValueError as error:
        return TokenLoginSendOut(code=400, status="error", message=str(error))
    except Exception:
        logger.opt(exception=True).warning("发送短信验证码失败")
        return TokenLoginSendOut(code=500, status="error", message="发送短信验证码失败")

    sent = bool(result.get("sent"))
    return TokenLoginSendOut(
        code=200,
        status="success" if sent else "partial",
        message=str(result.get("message") or ""),
        sent=sent,
    )


@router.post(
    "/token/login/submit",
    summary="提交短信验证码",
    response_model=TokenLoginSubmitOut,
    dependencies=_writable,
)
async def submit_token_login_code(
    payload: TokenLoginSubmitIn = Body(...),
) -> TokenLoginSubmitOut:
    """提交验证码；成功后库街区凭据已写回账号组。"""

    service, reason = _service("signflow.token.login.submit", "Token 获取插件未启用")
    if service is None:
        return TokenLoginSubmitOut(code=400, status="error", message=reason)
    if not await _token_supports_account_uid():
        return TokenLoginSubmitOut(
            code=400, status="error", message=_TOKEN_UPGRADE_MESSAGE
        )

    try:
        result = await service(payload.sessionId, payload.code, payload.accountUid)
    except ValueError as error:
        return TokenLoginSubmitOut(code=400, status="error", message=str(error))
    except Exception:
        logger.opt(exception=True).warning("提交短信验证码失败")
        return TokenLoginSubmitOut(
            code=500, status="error", message="提交短信验证码失败"
        )

    return TokenLoginSubmitOut(
        message=str(result.get("message") or "库街区凭据已保存"),
        uid=str(result.get("uid") or ""),
        field=str(result.get("field") or ""),
    )


@router.post(
    "/token/qr/create",
    summary="创建社区扫码登录",
    response_model=TokenQrCreateOut,
    dependencies=_writable,
)
async def create_token_qr(payload: TokenQrCreateIn = Body(...)) -> TokenQrCreateOut:
    """创建森空岛或米游社扫码登录二维码，只返回本次会话所需信息。"""

    facade, reason = _community_facade()
    if facade is None:
        return TokenQrCreateOut(code=400, status="error", message=reason)
    provider = str(payload.provider or "").strip().lower()
    if provider not in ("skland", "miyoushe"):
        return TokenQrCreateOut(code=400, status="error", message="不支持的扫码平台")

    try:
        if provider == "skland":
            from .protocols import skland

            result = await skland.create_skland_qr_login(proxy=facade.proxy())
        else:
            from .protocols import miyoushe_qr

            result = await miyoushe_qr.create_qr_login(proxy=facade.proxy())
    except ValueError as error:
        return TokenQrCreateOut(code=400, status="error", message=str(error))
    except Exception as error:
        logger.warning("创建 Token 二维码失败: %s", type(error).__name__)
        return TokenQrCreateOut(
            code=500, status="error", message="二维码创建失败，请稍后重试"
        )

    if not isinstance(result, dict):
        return TokenQrCreateOut(
            code=500, status="error", message="二维码服务返回格式无效"
        )
    error_message = str(result.get("error") or "").strip()
    if error_message:
        return TokenQrCreateOut(
            code=500, status="error", message="二维码创建失败，请稍后重试"
        )
    if not all(
        isinstance(result.get(key), str) and result[key]
        for key in ("ticket", "qr_url", "device")
    ):
        return TokenQrCreateOut(
            code=500, status="error", message="二维码服务返回数据不完整"
        )
    return TokenQrCreateOut(
        ticket=result["ticket"],
        qr_url=result["qr_url"],
        device=result["device"],
    )


@router.post(
    "/token/qr/check",
    summary="轮询社区扫码状态",
    response_model=TokenQrCheckOut,
    dependencies=_writable,
)
async def check_token_qr(payload: TokenQrCheckIn = Body(...)) -> TokenQrCheckOut:
    """轮询二维码状态；确认后按平台返回 scanCode 或完整 Cookie。"""

    facade, reason = _community_facade()
    if facade is None:
        return TokenQrCheckOut(code=400, status="error", message=reason)
    provider = str(payload.provider or "").strip().lower()
    if provider not in ("skland", "miyoushe"):
        return TokenQrCheckOut(code=400, status="error", message="不支持的扫码平台")

    try:
        if provider == "skland":
            from .protocols import skland

            result = await skland.check_skland_qr_status(
                payload.ticket, payload.device, proxy=facade.proxy()
            )
        else:
            from .protocols import miyoushe_qr

            result = await miyoushe_qr.check_qr_status(
                payload.ticket, payload.device, proxy=facade.proxy()
            )
    except ValueError as error:
        return TokenQrCheckOut(code=400, status="Error", message=str(error))
    except Exception as error:
        logger.warning("查询 Token 二维码状态失败: %s", type(error).__name__)
        return TokenQrCheckOut(
            code=500, status="Error", message="二维码状态查询失败，请稍后重试"
        )

    if not isinstance(result, dict):
        return TokenQrCheckOut(
            code=500, status="Error", message="二维码状态响应格式无效"
        )
    status = str(result.get("status") or "Error")
    message = str(result.get("message") or result.get("error") or "")
    scan_code = result.get("scan_code")
    cookies_str = result.get("cookies_str")
    return TokenQrCheckOut(
        status=status,
        message=message,
        scan_code=scan_code if isinstance(scan_code, str) else "",
        cookies_str=cookies_str if isinstance(cookies_str, str) else "",
    )


@router.post(
    "/token/qr/save",
    summary="保存扫码得到的社区凭据",
    response_model=TokenCredentialOut,
    dependencies=_writable,
)
async def save_token_qr(payload: TokenQrSaveIn = Body(...)) -> TokenCredentialOut:
    """把扫码确认后的凭据兑换并写入指定社区账号。"""

    facade, reason = _community_facade()
    if facade is None:
        return TokenCredentialOut(code=400, status="error", message=reason)
    account = facade.account(payload.accountUid)
    if account is None:
        return TokenCredentialOut(code=400, status="error", message="账号不存在")
    provider = str(payload.provider or "").strip().lower()

    try:
        if provider == "skland":
            from .protocols import skland

            serialized = await skland.finalize_skland_qr_login(
                payload.credential, proxy=facade.proxy()
            )
            skland.validate_skland_credential(serialized)
            field = "SklandToken"
        elif provider == "miyoushe":
            from .protocols import miyoushe

            miyoushe.validate_miyoushe_cookie(payload.credential)
            serialized = payload.credential
            field = "MiyousheToken"
        else:
            return TokenCredentialOut(
                code=400, status="error", message="不支持的扫码平台"
            )
    except ValueError as error:
        return TokenCredentialOut(code=400, status="error", message=str(error))
    except Exception as error:
        logger.warning("保存 Token 扫码凭据失败: %s", type(error).__name__)
        return TokenCredentialOut(
            code=500, status="error", message="Token 保存失败，请稍后重试"
        )

    try:
        facade.update_account(account.uid, tokens={field: serialized})
    except ValueError as error:
        return TokenCredentialOut(code=400, status="error", message=str(error))
    return TokenCredentialOut(uid=account.uid, field=field, message="Token 已保存")


@router.post(
    "/token/password/login",
    summary="塔吉多账密获取 Token",
    response_model=TokenCredentialOut,
    dependencies=_writable,
)
async def password_token_login(
    payload: TokenPasswordLoginIn = Body(...),
) -> TokenCredentialOut:
    """用塔吉多账号密码换取凭据并写入账号；不保存密码。"""

    facade, reason = _community_facade()
    if facade is None:
        return TokenCredentialOut(code=400, status="error", message=reason)
    account = facade.account(payload.accountUid)
    if account is None:
        return TokenCredentialOut(code=400, status="error", message="账号不存在")

    try:
        from .protocols import taygedo

        credential = await taygedo.login_taygedo_with_password(
            payload.phone,
            payload.password,
            existing_raw=account.tokens.get("TaygedoToken", ""),
            proxy=facade.proxy(),
        )
        serialized = taygedo.serialize_taygedo_credential(credential)
        taygedo.validate_taygedo_credential(serialized)
        facade.update_account(account.uid, tokens={"TaygedoToken": serialized})
    except ValueError as error:
        return TokenCredentialOut(code=400, status="error", message=str(error))
    except Exception as error:
        logger.warning("塔吉多账密获取 Token 失败: %s", type(error).__name__)
        return TokenCredentialOut(
            code=500, status="error", message="塔吉多登录失败，请稍后重试"
        )
    return TokenCredentialOut(
        uid=account.uid, field="TaygedoToken", message="塔吉多 Token 已保存"
    )


# ──────────────── 账号管理 ────────────────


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

    name: str | None = None
    enabled: bool | None = None
    tokens: dict[str, str] | None = None
    deviceId: str | None = None
    deviceFp: str | None = None
    # 传空串表示用户已确认完成人机验证，立即解除米游币熔断。
    coinBlockedOn: str | None = None
    games: dict[str, bool] | None = None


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


class SignResultOut(OutBase):
    """最近一次落盘的签到结果。"""

    finishedAt: str | None = None
    results: list[dict[str, object]] = Field(default_factory=list)


def _community_facade():
    """取核心插件的账号门面；核心自身未注册时返回 `(None, 原因)`。"""

    service, reason = _service("signflow.community", "游戏社区核心插件未启用")
    if service is None:
        return None, reason
    try:
        return service(), ""
    except Exception:
        logger.opt(exception=True).warning("取社区账号门面失败")
        return None, "游戏社区核心插件未就绪"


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


@router.get(
    "/accounts",
    summary="列出社区账号",
    response_model=AccountsOut,
    dependencies=_readable,
)
async def list_accounts() -> AccountsOut:
    """返回全部社区账号；凭据只报「已配置」不回报文。"""

    facade, reason = _community_facade()
    if facade is None:
        return AccountsOut(code=400, status="error", message=reason)
    return AccountsOut(accounts=[_account_out(item) for item in facade.accounts()])


@router.post(
    "/accounts",
    summary="新建社区账号",
    response_model=AccountOut,
    dependencies=_writable,
)
async def create_account(payload: AccountCreateIn = Body(...)) -> AccountOut:
    """新建空账号，返回带 uid 的账号视图。"""

    facade, reason = _community_facade()
    if facade is None:
        return AccountOut(
            code=400, status="error", message=reason, uid="", name="", enabled=False
        )
    account = facade.create_account(payload.name)
    return _account_out(account)


@router.patch(
    "/accounts/{account_uid}",
    summary="修改社区账号",
    response_model=AccountOut,
    dependencies=_writable,
)
async def update_account(
    account_uid: str, payload: AccountUpdateIn = Body(...)
) -> AccountOut:
    """改名、启停或改凭据；凭据字段名不合法时回 400。"""

    facade, reason = _community_facade()
    if facade is None:
        return AccountOut(
            code=400, status="error", message=reason, uid="", name="", enabled=False
        )
    try:
        account = facade.update_account(
            account_uid,
            name=payload.name,
            enabled=payload.enabled,
            tokens=payload.tokens,
            device_id=payload.deviceId,
            device_fp=payload.deviceFp,
            coin_blocked_on=payload.coinBlockedOn,
            games=payload.games,
        )
    except ValueError as error:
        return AccountOut(
            code=400,
            status="error",
            message=str(error),
            uid=account_uid,
            name="",
            enabled=False,
        )
    return _account_out(account)


@router.delete(
    "/accounts/{account_uid}",
    summary="删除社区账号",
    response_model=AccountDeleteOut,
    dependencies=_writable,
)
async def delete_account(account_uid: str) -> AccountDeleteOut:
    """删除账号；不存在时回 404 语义的 400 而不是静默成功。"""

    facade, reason = _community_facade()
    if facade is None:
        return AccountDeleteOut(code=400, status="error", message=reason)
    if not facade.delete_account(account_uid):
        return AccountDeleteOut(code=400, status="error", message="账号不存在")
    return AccountDeleteOut(message="已删除")


@router.post(
    "/sign/run",
    summary="执行一轮签到",
    response_model=SignRunOut,
    dependencies=_writable,
)
async def run_sign_in(payload: SignRunIn = Body(default=SignRunIn())) -> SignRunOut:
    """跑一轮签到并返回结果列表；落盘与通知由调用方决定。"""

    service, reason = _service("signflow.sign", "游戏社区核心插件未启用")
    if service is None:
        return SignRunOut(code=400, status="error", message=reason)

    try:
        results = await service(force=payload.force)
    except ValueError as error:
        return SignRunOut(code=400, status="error", message=str(error))
    except Exception:
        logger.opt(exception=True).warning("社区签到失败")
        return SignRunOut(code=500, status="error", message="社区签到失败")

    signed = sum(1 for item in results if item.get("status") == "成功")
    already_signed = sum(1 for item in results if item.get("status") == "已签到")
    skipped = sum(1 for item in results if item.get("status") == "跳过")
    pending = sum(1 for item in results if item.get("status") == "待验证")
    # 「失败」取剩余量：风控等非标准状态在面板上本来就按失败展示，这里跟着走，
    # 才能保证弹窗里的分档加起来等于结果总数。
    failed = max(0, len(results) - signed - already_signed - skipped - pending)
    # 跳过与待验证单列，和面板上的分档保持一致；否则弹窗里的数字加起来对不上总数。
    parts = [f"成功 {signed}", f"已签到 {already_signed}"]
    if skipped:
        parts.append(f"跳过 {skipped}")
    if pending:
        parts.append(f"待验证 {pending}")
    parts.append(f"失败 {failed}")
    return SignRunOut(
        message="签到完成：" + "，".join(parts),
        results=list(results),
        signed=signed,
        skipped=already_signed,
        failed=failed,
    )


@router.get(
    "/sign/result",
    summary="读取最近一次签到结果",
    response_model=SignResultOut,
    dependencies=_readable,
)
async def last_sign_result() -> SignResultOut:
    """页面重开或宿主重启后仍能展示上一轮结果。"""

    from .reports import ReportStore

    payload = ReportStore().load()
    if payload is None:
        return SignResultOut(message="暂无签到记录")
    return SignResultOut(
        finishedAt=str(payload.get("finished_at") or "") or None,
        results=[
            dict(item) for item in payload.get("results", []) if isinstance(item, dict)
        ],
    )
