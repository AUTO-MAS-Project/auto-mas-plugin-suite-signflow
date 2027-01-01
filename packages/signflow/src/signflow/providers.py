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

"""社区签到平台注册表与执行器。

平台协议实现仍在 AUTO-MAS 本体（`app.tools.common.community.providers`），
本模块只经 `signflow.protocols` 里的本地平台实现
调用它们，不复制第二份协议实现。

注册表放在插件内的原因：宿主的签到注册表没有经 SDK 暴露，而「一轮签到该跑
哪些平台、每个平台用哪个账号字段」属于社区业务本身，不是平台协议细节。
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import httpx
from auto_mas_core.host.core import Config
from auto_mas_core.host.utils import format_exception_reason, get_logger

from .games import GAME_CATALOG, GameOption
from .results import build_skland_sign_results

logger = get_logger("游戏社区签到")

CredentialUpdateCallback = Callable[[str, str], Awaitable[None]]
CoinBlockedCallback = Callable[[str], Awaitable[None]]
PlatformResolver = Callable[[str], tuple[str, ...]]
ErrorGameResolver = Callable[[str], str]
ProviderRunner = Callable[..., Awaitable["ProviderRun"]]

TAYGEDO_PLATFORM = "塔吉多"
TAYGEDO_CLOUD_PLATFORM = "云异环"


@dataclass
class ProviderRun:
    """一个平台提供商的单次执行结果。

    ``platforms`` 是本轮**实际尝试**的渠道：账号把某个渠道的游戏全关掉后，这里
    不该再出现它，否则结果归集会为关闭的渠道补一条「没有可签到角色」的失败。
    `None` 表示执行器没有判断能力，交给调用方按凭据推断（`resolve_platforms`）。
    """

    results: list[dict[str, object]] = field(default_factory=list)
    platforms: tuple[str, ...] | None = None
    credential_updates: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class SignProvider:
    """签到平台的稳定标识、账号字段、日志名与执行入口。"""

    platform_id: str
    label_key: str
    token_field: str
    log_name: str
    runner: ProviderRunner
    resolve_platforms: PlatformResolver
    error_game: ErrorGameResolver
    games: tuple[GameOption, ...] = ()


def is_credential_configured(raw_token: object) -> bool:
    """判断凭据是否非空，不对平台有效性作结论。"""

    text = raw_token if isinstance(raw_token, str) else str(raw_token or "")
    return bool(text.strip())


def _fallback_platform(provider: SignProvider) -> tuple[str, ...]:
    """并发回调可能在结果补齐之前到达，此时先按单平台投影。"""

    return (TAYGEDO_PLATFORM,) if provider.token_field == "TaygedoToken" else ()


async def _capture(
    updates: dict[str, str],
    on_credential_update: CredentialUpdateCallback | None,
    token_field: str,
    raw_token: str,
) -> None:
    """收下平台刷新的新凭据，并按平台字段即时写回账号。"""

    updates[token_field] = raw_token
    if on_credential_update is not None:
        await on_credential_update(token_field, raw_token)


# ---------------------------------------------------------------------------
# 平台执行器：协议实现在宿主，这里只负责参数、回调与结果形态。
# ---------------------------------------------------------------------------


def _skland_app_code(enabled_games: frozenset[str] | None) -> str:
    """森空岛协议只接受单游戏或 all，这里把开关集合翻成对应模式。"""

    selected = (
        enabled_games
        if enabled_games is not None
        else frozenset(game.id for game in GAME_CATALOG["skland"])
    )
    if {"arknights", "endfield"}.issubset(selected):
        return "all"
    if "endfield" in selected:
        return "endfield"
    if "arknights" in selected:
        return "arknights"
    raise ValueError("森空岛没有启用任何游戏")


def _skipped_platform_result(
    *,
    account_name: str,
    game: str,
    platform: str,
    reason: str,
) -> dict[str, object]:
    """游戏全部关闭时的占位结果。

    关闭的渠道绝不能补成「未获取到可签到角色」：用户主动关掉的东西不该出现在
    失败里，否则每天都会收到一条假失败。
    """

    return {
        "account": f"{account_name}/{game}",
        "game": game,
        "platform": platform,
        "status": "跳过",
        "reward": "",
        "reason": reason,
    }


async def _run_skland_provider(
    token: str,
    account_name: str,
    account_uid: str,
    on_credential_update: CredentialUpdateCallback | None,
    *,
    enabled_games: frozenset[str] | None = None,
) -> ProviderRun:
    from .protocols import skland

    selected = (
        enabled_games
        if enabled_games is not None
        else frozenset(game.id for game in GAME_CATALOG["skland"])
    )
    if not selected:
        return ProviderRun(
            results=[
                _skipped_platform_result(
                    account_name=account_name,
                    game="森空岛",
                    platform="森空岛",
                    reason="已关闭全部游戏的签到",
                )
            ],
            platforms=("森空岛",),
        )
    app_code = _skland_app_code(selected)

    updates: dict[str, str] = {}

    async def capture(raw_token: str) -> None:
        await _capture(updates, on_credential_update, "SklandToken", raw_token)

    raw_result = await skland.skland_sign_in(
        token,
        app_code=app_code,
        proxy=getattr(Config, "proxy", None),
        on_credential_update=capture,
    )
    return ProviderRun(
        results=build_skland_sign_results(
            raw_result, account_name=account_name, account_uid=account_uid
        ),
        platforms=("森空岛",),
        credential_updates=updates,
    )


async def _run_miyoushe_provider(
    token: str,
    account_name: str,
    account_uid: str,
    on_credential_update: CredentialUpdateCallback | None,
    *,
    coin_enabled: bool = False,
    coin_blocked_on: str = "",
    on_coin_blocked: CoinBlockedCallback | None = None,
    device_id: str = "",
    device_fp: str = "",
    enabled_games: frozenset[str] | None = None,
) -> ProviderRun:
    from .protocols import miyoushe

    updates: dict[str, str] = {}
    updated_token = token

    async def capture(candidate: str) -> None:
        nonlocal updated_token
        updated_token = miyoushe.merge_miyoushe_cookie_update(token, candidate)
        await _capture(updates, on_credential_update, "MiyousheToken", updated_token)

    results = await miyoushe.miyoushe_sign_in(
        token,
        account_name=account_name,
        account_uid=account_uid,
        on_credential_update=capture,
        coin_enabled=coin_enabled,
        coin_blocked_on=coin_blocked_on,
        on_coin_blocked=on_coin_blocked,
        device_id=device_id,
        device_fp=device_fp,
        enabled_games=enabled_games,
    )
    updates.setdefault("MiyousheToken", updated_token)
    return ProviderRun(
        results=list(results), platforms=("米游社",), credential_updates=updates
    )


async def _run_cloud_genshin_provider(
    token: str,
    account_name: str,
    account_uid: str,
    on_credential_update: CredentialUpdateCallback | None,
    *,
    enabled_games: frozenset[str] | None = None,
) -> ProviderRun:
    from .protocols import cloud_genshin

    if enabled_games is not None and "genshin" not in enabled_games:
        return ProviderRun(
            results=[
                _skipped_platform_result(
                    account_name=account_name,
                    game="云原神",
                    platform="云原神",
                    reason="已关闭云原神的签到",
                )
            ],
            platforms=("云原神",),
        )

    results = await cloud_genshin.cloud_genshin_sign_in(
        token, account_name=account_name, account_uid=account_uid
    )
    return ProviderRun(results=list(results), platforms=("云原神",))


async def _run_kuro_provider(
    token: str,
    account_name: str,
    account_uid: str,
    on_credential_update: CredentialUpdateCallback | None,
    *,
    enabled_games: frozenset[str] | None = None,
) -> ProviderRun:
    from .protocols import kuro

    results = await kuro.kuro_sign_in(token, enabled_games=enabled_games)
    return ProviderRun(results=list(results), platforms=("库街区",))


async def _run_taygedo_provider(
    token: str,
    account_name: str,
    account_uid: str,
    on_credential_update: CredentialUpdateCallback | None,
    *,
    enabled_games: frozenset[str] | None = None,
) -> ProviderRun:
    from .protocols import taygedo

    taygedo.validate_taygedo_credential(token)
    updates: dict[str, str] = {}
    before = taygedo.serialize_taygedo_credential(
        taygedo.parse_taygedo_credential(token)
    )

    async def capture(raw_token: str) -> None:
        await _capture(updates, on_credential_update, "TaygedoToken", raw_token)

    community_results, runtime_credential = await taygedo.sign_taygedo(
        token,
        proxy=getattr(Config, "proxy", None),
        on_credential_update=capture,
        enabled_games=enabled_games,
    )
    # 平台实现可能自己刷新了运行时凭据却没走回调，收尾兜底一次，失败重试仍能用。
    final_token = taygedo.serialize_taygedo_credential(runtime_credential)
    if final_token != before:
        updates["TaygedoToken"] = final_token
    return ProviderRun(
        results=list(community_results),
        platforms=_taygedo_enabled_platforms(token, enabled_games),
        credential_updates=updates,
    )


# ---------------------------------------------------------------------------
# 平台解析与注册表
# ---------------------------------------------------------------------------


def _has_any(payload: dict[str, object], *field_names: str) -> bool:
    return any(field_name in payload for field_name in field_names)


def _resolve_taygedo_platforms(raw_token: str) -> tuple[str, ...]:
    """按凭据字段判断账号该签哪个平台，而不是按账号名猜。"""

    try:
        payload = json.loads(raw_token)
    except (json.JSONDecodeError, TypeError):
        return (TAYGEDO_PLATFORM,)
    if not isinstance(payload, dict):
        return (TAYGEDO_PLATFORM,)

    platforms: list[str] = []
    if _has_any(
        payload, "refreshToken", "refresh_token", "accessToken", "access_token"
    ):
        platforms.append(TAYGEDO_PLATFORM)
    if _has_any(payload, "cloudToken", "cloud_token") and _has_any(
        payload, "cloudUserId", "cloud_user_id"
    ):
        platforms.append(TAYGEDO_CLOUD_PLATFORM)
    return tuple(platforms) or (TAYGEDO_PLATFORM,)


def _taygedo_error_game(raw_token: str) -> str:
    return " / ".join(_resolve_taygedo_platforms(raw_token))


def _taygedo_enabled_platforms(
    raw_token: str,
    enabled_games: frozenset[str] | None,
) -> tuple[str, ...]:
    """按账号开关与凭据判断本轮实际执行的渠道。

    塔吉多社区与云异环共用一份凭据，但开关是分开的：只关云异环时仍然只该报
    社区结果，只开云异环时也不该给社区补「没有可签到角色」。
    """

    from .protocols import taygedo

    configured = _resolve_taygedo_platforms(raw_token)
    game_ids: set[str] = set(taygedo.TAYGEDO_GAME_IDS)
    if enabled_games is not None:
        game_ids &= set(enabled_games)
    cloud_enabled = enabled_games is None or "cloud" in enabled_games
    return tuple(
        platform
        for platform, active in (
            (TAYGEDO_PLATFORM, bool(game_ids)),
            (TAYGEDO_CLOUD_PLATFORM, cloud_enabled),
        )
        if active and platform in configured
    )


def _single_platform(platform: str) -> PlatformResolver:
    return lambda raw_token: (platform,)


def _platform_error_game(platform: str) -> ErrorGameResolver:
    return lambda raw_token: platform


SKLAND_PROVIDER = SignProvider(
    platform_id="skland",
    label_key="panel.platform.skland",
    token_field="SklandToken",
    log_name="森空岛",
    runner=_run_skland_provider,
    resolve_platforms=_single_platform("森空岛"),
    error_game=_platform_error_game("森空岛"),
    games=GAME_CATALOG["skland"],
)
MIYOUSHE_PROVIDER = SignProvider(
    platform_id="miyoushe",
    label_key="panel.platform.miyoushe",
    token_field="MiyousheToken",
    log_name="米游社",
    runner=_run_miyoushe_provider,
    resolve_platforms=_single_platform("米游社"),
    error_game=_platform_error_game("米游社"),
    games=GAME_CATALOG["miyoushe"],
)
CLOUD_GENSHIN_PROVIDER = SignProvider(
    platform_id="cloud_genshin",
    label_key="panel.platform.cloudGenshin",
    token_field="CloudGenshinToken",
    log_name="云原神",
    runner=_run_cloud_genshin_provider,
    resolve_platforms=_single_platform("云原神"),
    error_game=_platform_error_game("云原神"),
    games=GAME_CATALOG["cloud_genshin"],
)
KURO_PROVIDER = SignProvider(
    platform_id="kuro",
    label_key="panel.platform.kuro",
    token_field="KuroToken",
    log_name="库街区",
    runner=_run_kuro_provider,
    resolve_platforms=_single_platform("库街区"),
    error_game=_platform_error_game("库街区"),
    games=GAME_CATALOG["kuro"],
)
TAYGEDO_PROVIDER = SignProvider(
    platform_id="taygedo",
    label_key="panel.platform.taygedo",
    token_field="TaygedoToken",
    log_name="塔吉多",
    runner=_run_taygedo_provider,
    resolve_platforms=_resolve_taygedo_platforms,
    error_game=_taygedo_error_game,
    games=GAME_CATALOG["taygedo"],
)

PROVIDERS: tuple[SignProvider, ...] = (
    SKLAND_PROVIDER,
    MIYOUSHE_PROVIDER,
    CLOUD_GENSHIN_PROVIDER,
    KURO_PROVIDER,
    TAYGEDO_PROVIDER,
)
PROVIDERS_BY_TOKEN_FIELD = {provider.token_field: provider for provider in PROVIDERS}


def _empty_platform_result(
    provider: SignProvider, account_name: str, account_uid: str, platform: str
) -> dict[str, object]:
    return {
        "account": account_name,
        "account_uid": account_uid,
        "game": "",
        "platform": platform,
        "status": "失败",
        "reward": "",
        "reason": "未获取到可签到角色",
        "_notification_only": True,
    }


def _normalize_result(
    item: object, account_name: str, account_uid: str
) -> dict[str, object]:
    """把协议原始结果翻译成统一字段。

    ``account_uid`` 必须落到每一条结果上：完成判据按账号过滤，协议实现只认识别名/
    昵称，没带 uid 的行会被当成别的账号而漏掉，强制重签就会漏记当天完成。
    """

    raw = dict(item) if isinstance(item, dict) else {}
    account = str(raw.get("account") or account_name)
    role, role_uid = _split_role_label(account)
    result = {
        "account": account,
        "account_uid": str(raw.get("account_uid") or account_uid),
        "game": str(raw.get("game") or ""),
        "platform": str(raw.get("platform") or ""),
        "status": str(raw.get("status") or "失败"),
        "reward": str(raw.get("reward") or ""),
        "reason": str(raw.get("reason") or ""),
        # 角色名与角色 UID 独立给前端展示；协议缺失时按「别名/角色名(角色ID)」标签尽力解析。
        "role": str(raw.get("role") or role),
        "roleUid": str(raw.get("roleUid") or role_uid),
    }
    # 详情分项（如库街区游戏签到 + 社区任务）原样带给前端，不能压平成一条原因。
    raw_details = raw.get("details")
    if isinstance(raw_details, list) and raw_details:
        result["details"] = [
            {
                "kind": "community" if detail.get("kind") == "community" else "game",
                "status": str(detail.get("status") or "失败"),
                "reward": str(detail.get("reward") or ""),
                "reason": str(detail.get("reason") or ""),
            }
            for detail in raw_details
            if isinstance(detail, dict)
        ]
    # 可选任务（如米游币）失败不能拉低游戏签到的完成判据，宿主靠这个标记区分；
    # optional 是对外公开字段，_optional 保留给既有调用方兼容。
    if raw.get("_optional") or raw.get("optional"):
        result["optional"] = True
        result["_optional"] = True
    return result


def _split_role_label(account: str) -> tuple[str, str]:
    """从「别名/角色名(角色ID)」形式的展示标签里尽力拆出角色名与角色 UID。

    协议只保证 account 标签给人看，解析失败时返回空串，不造角色信息。
    """

    text = str(account or "")
    if "/" not in text:
        return "", ""
    tail = text.rsplit("/", 1)[1].strip()
    match = re.match(r"^(.*?)\((\d+)\)$", tail)
    if not match:
        return tail or "", ""
    return match.group(1).strip(), match.group(2)


def _decorate_provider_run(
    provider: SignProvider,
    account_name: str,
    account_uid: str,
    run: ProviderRun,
    platforms: tuple[str, ...],
) -> list[dict[str, object]]:
    results = [
        _normalize_result(item, account_name, account_uid) for item in run.results
    ]
    covered = {str(item.get("platform") or "") for item in results}
    for platform in platforms:
        if platform and platform not in covered:
            results.append(
                _empty_platform_result(provider, account_name, account_uid, platform)
            )
    return results


_CREDENTIAL_MESSAGE_MARKERS = (
    "token",
    "cookie",
    "凭据",
    "登录",
    "风控",
    "请求",
    "接口",
    "网络",
    "offline",
    "timeout",
    "超时",
)


def _is_expected_provider_exception(error: Exception) -> bool:
    """平台自己拒绝凭据、请求失败属预期；只有代码缺陷才该打完整堆栈。"""

    if isinstance(error, (ValueError, httpx.HTTPError, TimeoutError, ConnectionError)):
        return True
    if isinstance(error, RuntimeError):
        message = str(error).lower()
        return any(marker in message for marker in _CREDENTIAL_MESSAGE_MARKERS)
    return False


def _failure_results(
    provider: SignProvider,
    account_name: str,
    account_uid: str,
    raw_token: str,
    reason: str,
    platforms: tuple[str, ...],
) -> list[dict[str, object]]:
    games = platforms
    return [
        {
            "account": f"{account_name}/{game}",
            "account_uid": account_uid,
            "game": game,
            "platform": game,
            "status": "失败",
            "reward": "",
            "reason": reason,
        }
        for game in games
    ]


def _failure_platforms(
    provider: SignProvider,
    raw_token: str,
    enabled_games: frozenset[str] | None,
    resolved: tuple[str, ...] | None,
) -> tuple[str, ...]:
    """按当轮开关解析异常落到哪些渠道；空集合有效，解析失败才回退。"""

    if provider.token_field == "TaygedoToken":
        try:
            return _taygedo_enabled_platforms(raw_token, enabled_games)
        except Exception:
            pass
    if resolved is not None:
        return resolved
    fallback = _fallback_platform(provider)
    if fallback:
        return fallback
    try:
        return (provider.error_game(raw_token),)
    except Exception:
        return ()


async def run_provider(
    provider: SignProvider,
    token: str,
    *,
    account_name: str,
    account_uid: str,
    on_credential_update: CredentialUpdateCallback | None = None,
    coin_enabled: bool = False,
    coin_blocked_on: str = "",
    on_coin_blocked: CoinBlockedCallback | None = None,
    device_id: str = "",
    device_fp: str = "",
    enabled_games: frozenset[str] | None = None,
) -> ProviderRun:
    """执行一个平台的签到，把平台异常翻成结果，不让一条失败带垮整轮。"""

    try:
        resolved: tuple[str, ...] | None = provider.resolve_platforms(token)
    except Exception:
        resolved = _fallback_platform(provider) or None

    runner_kwargs: dict[str, object] = {"enabled_games": enabled_games}
    if provider.platform_id == MIYOUSHE_PROVIDER.platform_id:
        runner_kwargs["coin_enabled"] = coin_enabled
        runner_kwargs["coin_blocked_on"] = coin_blocked_on
        runner_kwargs["on_coin_blocked"] = on_coin_blocked
        runner_kwargs["device_id"] = device_id
        runner_kwargs["device_fp"] = device_fp

    try:
        run = await provider.runner(
            token,
            account_name,
            account_uid,
            on_credential_update,
            **runner_kwargs,
        )
    except Exception as error:
        expected = _is_expected_provider_exception(error)
        reason = format_exception_reason(
            error, stage=f"{provider.log_name}社区签到失败", include_message=expected
        )
        logger.opt(exception=error).error(
            f"[{account_name}] {provider.log_name}社区签到失败：{reason}"
        )
        failure_platforms = _failure_platforms(
            provider,
            token,
            enabled_games,
            resolved,
        )
        return ProviderRun(
            results=_failure_results(
                provider,
                account_name,
                account_uid,
                token,
                reason,
                failure_platforms,
            ),
            platforms=failure_platforms,
        )

    # 执行器能判断本轮实际跑哪些渠道时以它为准（例如塔吉多按游戏开关拆社区与云异环）；
    # 返回 None 才按凭据推断，避免给关掉的渠道补一条「没有可签到角色」。
    platforms = (
        run.platforms
        if run.platforms is not None
        else (resolved or _fallback_platform(provider))
    )
    return ProviderRun(
        results=_decorate_provider_run(
            provider, account_name, account_uid, run, platforms
        ),
        platforms=platforms,
        credential_updates=run.credential_updates,
    )
