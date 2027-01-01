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

"""签到编排：遍历账号、并发跑平台、回写凭据与完成日期。

本模块并入原 `signflow-sign` 包的实现：核心插件承担签到主功能后，账号门面
与签到执行不再跨插件调用。触发时机、结果落盘与通知仍由 AUTO-MAS 本体决定，
平台协议实现仍在宿主，本模块只负责「把已配置的平台跑完」。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime
from typing import Any

from auto_mas_core.host.utils import UTC8, get_logger

from .accounts import CommunityFacade, CredentialConflict
from .games import is_game_enabled
from .providers import (
    PROVIDERS,
    SignProvider,
    _resolve_taygedo_platforms,
    _taygedo_enabled_platforms,
    is_credential_configured,
    run_provider,
)

logger = get_logger("游戏社区签到")

# 与宿主 contracts.COMMUNITY_SIGN_SUCCESS_STATUSES 保持一致；插件不直接导入
# 宿主私有契约，判据集中在本模块，供完成日期标记使用。
SIGN_SUCCESS_STATUSES: tuple[str, ...] = ("成功", "已签到")

# 多账号签到时的并发上限：每个账号的各个平台互不依赖，但一次性把
# 「账号数 × 平台数」个请求同时打出去，既容易触发社区风控，也会让宿主
# 的日志与通知在一瞬间堆在一起。四个是经验值，先固定，不做成配置项。
_MAX_CONCURRENT_PROVIDERS = 4


def is_sign_completed(item: dict[str, object]) -> bool:
    """判断一条签到结果是否计入「已完成」。

    米游币等可选阶段失败时仍带 ``_optional``，只用于展示，不能阻塞
    同平台已经成功的游戏签到。

    「跳过」表示这条渠道没有可做的事（没有可签角色，或用户关掉了该渠道）：
    它不带奖励，也不能单独把平台算成已签到（见 `all_enabled_platforms_signed`），
    但同平台已经有成功项时不该再否决那一轮。
    """

    if bool(item.get("_optional")):
        return True
    status = str(item.get("status") or "").strip()
    if status in SIGN_SUCCESS_STATUSES:
        return True
    if status == "跳过":
        return True
    return bool(item.get("_completed"))


def _is_real_sign(item: dict[str, object]) -> bool:
    """有没有真正签到：成功/已签到或协议明确标了 ``_completed``。

    米游币这类可选阶段与「没有可签角色」的跳过都不算，避免整平台只有跳过时
    被误记成当天已签到。
    """

    if bool(item.get("_optional")):
        return False
    status = str(item.get("status") or "").strip()
    if status in SIGN_SUCCESS_STATUSES:
        return True
    return status != "跳过" and bool(item.get("_completed"))


def get_community_sign_providers() -> tuple[SignProvider, ...]:
    """返回本轮需要尝试的平台注册表，测试可替换。"""

    return PROVIDERS


def _community() -> Any:
    """取核心插件的账号门面实例。

    宿主把方法包过一层 CallGate，require 拿到的是方法本身，要再调用一次才
    得到门面实例；这一步写错会拿到一个不可调用的包装对象。
    """

    from auto_mas_core import Plugin

    return Plugin.services.require("signflow.community")()


def _raw_token(account: Any, token_field: str) -> str:
    """从账号投影里取凭据原文，取不到时返回空串。"""

    tokens = getattr(account, "tokens", None)
    if not isinstance(tokens, dict):
        return ""
    return str(tokens.get(token_field, "") or "")


def _provider_channels(
    provider: SignProvider,
    raw_token: str,
    enabled_games: frozenset[str] | None,
) -> tuple[str, ...]:
    """返回该执行器当前真正可运行的渠道 ID（与结果 platform 同一命名）。

    塔吉多一份凭据覆盖社区与云异环，必须结合当轮游戏开关；其它平台按
    注册表 resolver 取渠道，确保兜底跳过与结果归并认同一个标识。
    """

    if provider.token_field == "TaygedoToken":
        try:
            return _taygedo_enabled_platforms(raw_token, enabled_games)
        except Exception:
            return _resolve_taygedo_platforms(raw_token)
    resolver = getattr(provider, "resolve_platforms", None)
    if callable(resolver):
        try:
            resolved = tuple(resolver(raw_token))
            if resolved:
                return resolved
        except Exception:
            pass
    return (provider.log_name,) if provider else ()


def all_enabled_platforms_signed(
    results: list[dict[str, object]],
    *,
    account_uid: str,
    enabled_platforms: list[str],
) -> bool:
    """判断某账号本轮启用过的平台是否全部签到完成。

    成功判据只认本模块的 `is_sign_completed`，不在调用点另立一套；平台还要至少
    有一条真正的签到结果，否则「整平台跳过」（例如没有可签角色）会被当成已签到。
    """

    if not enabled_platforms:
        return False
    for platform in enabled_platforms:
        matched = [
            result
            for result in results
            if result.get("account_uid") == account_uid
            and result.get("platform") == platform
        ]
        if not matched:
            return False
        if not any(_is_real_sign(result) for result in matched):
            return False
        if not all(is_sign_completed(result) for result in matched):
            return False
    return True


class SignFacade:
    """签到执行的对外门面；实例由插件在 `provides_services` 中暴露。"""

    __slots__ = ("_accounts", "_running", "_coin_enabled")

    def __init__(
        self,
        accounts: CommunityFacade | None = None,
        coin_enabled: Callable[[], bool] | None = None,
    ) -> None:
        self._accounts = accounts
        self._coin_enabled = coin_enabled
        self._running = asyncio.Lock()

    def _facade(self) -> CommunityFacade:
        if self._accounts is None:
            self._accounts = _community()
        return self._accounts

    async def run(
        self,
        force: bool = False,
        *,
        wait: bool = False,
        retry_failed: bool = False,
        retry_accounts: set[str] | None = None,
        skip_platforms: dict[str, set[str]] | None = None,
        previous_results: list[dict[str, object]] | None = None,
    ) -> list[dict[str, object]]:
        """执行所有已配置平台的签到。

        定时触发与手动 `POST /sign/run` 可能同时到达；宿主原先对同一轮签到自己
        加了锁，插件接管后必须补上，否则同一账号会被并发签到、轮换凭据也会互相
        覆盖。手动请求只做快速失败；定时触发传 `wait=True` 排队等锁，否则用户
        恰好在定时点前手动签到一次，就会把当天自动签到直接推到明天。

        `retry_failed=True` 只由兜底补跑使用：忽略「今天已尝试」标记，但仍跳过
        今日已完成账号；`retry_accounts` 限定本次真正需要补跑的账号，避免一个账号
        失败捎带重跑其它无需重试的账号；`skip_platforms` 按账号列出本期已完成或
        仅剩人工处理项的平台，补跑时不再请求；`previous_results` 是本日较早一轮
        结果，用于按天合并完成判定并保留未解决项。
        """

        if wait:
            async with self._running:
                return await self._run(
                    force,
                    retry_failed=retry_failed,
                    retry_accounts=retry_accounts,
                    skip_platforms=skip_platforms,
                    previous_results=previous_results,
                )

        if self._running.locked():
            raise ValueError("游戏社区签到正在执行，请稍后重试")
        async with self._running:
            return await self._run(
                force,
                retry_failed=retry_failed,
                retry_accounts=retry_accounts,
                skip_platforms=skip_platforms,
                previous_results=previous_results,
            )

    async def _run(
        self,
        force: bool = False,
        *,
        retry_failed: bool = False,
        retry_accounts: set[str] | None = None,
        skip_platforms: dict[str, set[str]] | None = None,
        previous_results: list[dict[str, object]] | None = None,
    ) -> list[dict[str, object]]:
        """执行所有已配置平台的签到。

        平台由本地注册表驱动，协议实现仍由宿主的 provider 模块完成。同一账号
        的独立社区并发执行，适配器内部仍自行控制请求间隔和风控策略；凭据刷新
        结果优先即时回写，收尾阶段再统一兜底。
        """

        results: list[dict[str, object]] = []
        previous = (
            [item for item in previous_results if isinstance(item, dict)]
            if retry_failed and previous_results
            else []
        )
        today = datetime.now(tz=UTC8).strftime("%Y-%m-%d")
        community = self._facade()
        providers = get_community_sign_providers()

        for account in community.accounts():
            account_name = account.name or "默认账号"
            account_uid = str(account.uid)
            account_device_id = str(getattr(account, "device_id", "") or "")
            account_device_fp = str(getattr(account, "device_fp", "") or "")
            coin_blocked_on = str(getattr(account, "coin_blocked_on", "") or "")

            if not account.enabled:
                continue

            # 非强制模式：跳过今日已签到的账号。
            if not force and account.last_signed_on == today:
                logger.debug(f"[{account_name}] 今日已签到，跳过")
                continue
            # 普通自动轮每天最多尝试一次，失败也算尝试；兜底补跑不受此限，
            # 否则早上失败后晚上会被「今天已经试过」直接挡住。
            if (
                not force
                and not retry_failed
                and getattr(account, "last_attempt_on", "") == today
            ):
                logger.debug(f"[{account_name}] 今日已尝试过自动签到，跳过")
                continue
            # 兜底只补真正存在可重试失败的账号；没有可签角色（跳过）或只剩
            # 人工处理项的账号不应因为别的账号失败而被捎带重跑。
            if (
                not force
                and retry_failed
                and retry_accounts is not None
                and account_uid not in retry_accounts
            ):
                logger.debug(f"[{account_name}] 不在本次兜底补跑范围，跳过")
                continue
            skipped_platforms = set((skip_platforms or {}).get(account_uid, ()))

            tokens = {
                provider.token_field: _raw_token(account, provider.token_field)
                for provider in providers
            }
            runtime_tokens = dict(tokens)
            miyoushe_token = tokens.get("MiyousheToken", "")
            if is_credential_configured(miyoushe_token):
                # 云原神只在本轮从米游社 Cookie 换取临时凭据；旧字段继续作为
                # 没有米游社凭据时的兼容后备，不回写临时 token。
                runtime_tokens["CloudGenshinToken"] = miyoushe_token
            game_switches = getattr(account, "game_switches", None)
            enabled_by_platform = {
                provider.platform_id: frozenset(
                    game.id
                    for game in provider.games
                    if is_game_enabled(game_switches, provider.platform_id, game.id)
                )
                for provider in providers
            }
            required_platforms: list[str] = []
            skipped_provider_platforms: set[str] = set()
            for provider in providers:
                raw_runtime_token = runtime_tokens.get(provider.token_field, "")
                if not is_credential_configured(raw_runtime_token):
                    continue
                if provider.games and not enabled_by_platform[provider.platform_id]:
                    open_provider_platforms: tuple[str, ...] = ()
                else:
                    open_provider_platforms = _provider_channels(
                        provider,
                        raw_runtime_token,
                        (
                            enabled_by_platform[provider.platform_id]
                            if provider.games
                            else None
                        ),
                    )
                for platform in open_provider_platforms:
                    if platform not in required_platforms:
                        required_platforms.append(platform)
                if open_provider_platforms and set(open_provider_platforms).issubset(
                    skipped_platforms
                ):
                    skipped_provider_platforms.add(provider.token_field)

            configured = []
            disabled_providers: list[str] = []
            for provider in providers:
                if provider.token_field in skipped_provider_platforms:
                    logger.debug(
                        f"[{account_name}] 本期已处理或仅待人工验证，兜底跳过：{provider.log_name}"
                    )
                    continue
                if not is_credential_configured(
                    runtime_tokens.get(provider.token_field, "")
                ):
                    continue
                if provider.games and not enabled_by_platform[provider.platform_id]:
                    disabled_providers.append(provider.log_name)
                    continue
                configured.append(provider)
            if disabled_providers:
                logger.debug(
                    f"[{account_name}] 已关闭全部游戏的平台跳过："
                    f"{'、'.join(disabled_providers)}"
                )
            if not configured:
                continue

            account_result_start = len(results)
            credential_update_lock = asyncio.Lock()
            credential_update_failures: dict[str, str] = {}
            credential_update_platforms: dict[str, tuple[str, ...]] = {}

            async def save_credential_update(
                field: str,
                value: str,
                *,
                retry: bool,
            ) -> bool:
                """保存轮换凭据；提交失败时保留重试状态并返回可展示的原因。"""

                updated_token = str(value or "").strip()
                if not updated_token or updated_token == tokens.get(field, ""):
                    return True

                attempts = 2 if retry else 1
                for attempt in range(attempts):
                    try:
                        # 更新凭据不重置 LastSignDate；提交失败时事务回滚，可直接重试。
                        await community.save_credential(
                            account_uid,
                            field,
                            updated_token,
                            expected=tokens.get(field, ""),
                        )
                    except CredentialConflict:
                        # 用户在签到期间改了这个字段：保留用户的新值，不算失败。
                        logger.info(f"[{account_name}] {field}已被用户更新，保留新值")
                        return True
                    except Exception as error:
                        if attempt + 1 < attempts:
                            logger.warning(
                                f"[{account_name}] 保存{field}失败，将重试: "
                                f"{type(error).__name__}"
                            )
                            continue
                        reason = "刷新凭据已生成，但保存失败，请稍后重试或重新登录"
                        credential_update_failures[field] = reason
                        logger.warning(
                            f"[{account_name}] 保存{field}失败: {type(error).__name__}"
                        )
                        return False
                    else:
                        tokens[field] = updated_token
                        credential_update_failures.pop(field, None)
                        return True
                return False

            async def persist_credential_update(field: str, value: str) -> None:
                """在社区运行期间写穿轮换凭据，失败时交给收尾兜底。"""

                if not str(value or "").strip():
                    return
                async with credential_update_lock:
                    saved = await save_credential_update(field, value, retry=False)
                    if not saved:
                        # 让内置 provider 保留其既有收尾兜底，同时由本层记录失败状态。
                        raise RuntimeError(f"{field}凭据保存失败")

            async def persist_coin_blocked(when: str) -> None:
                """记录米游币当日熔断，避免后续轮次继续撞人机验证。"""

                try:
                    community.mark_coin_blocked(account_uid, when)
                except Exception as error:
                    logger.warning(
                        f"[{account_name}] 保存米游币待验证状态失败: "
                        f"{type(error).__name__}"
                    )

            # 不同社区互不依赖，按注册顺序并发执行，完成后仍按固定顺序合并结果。
            # 信号量只约束本账号这一轮：宿主对同一轮签到本来就有锁，跨账号并行
            # 由宿主决定，插件不额外串行化用户操作。
            provider_slots = asyncio.Semaphore(_MAX_CONCURRENT_PROVIDERS)
            coin_enabled = bool(self._coin_enabled()) if self._coin_enabled else False

            async def run_limited(provider: SignProvider) -> Any:
                async with provider_slots:
                    return await run_provider(
                        provider,
                        runtime_tokens[provider.token_field],
                        account_name=account_name,
                        account_uid=account_uid,
                        on_credential_update=persist_credential_update,
                        coin_enabled=coin_enabled,
                        coin_blocked_on=coin_blocked_on,
                        on_coin_blocked=persist_coin_blocked,
                        device_id=account_device_id,
                        device_fp=account_device_fp,
                        enabled_games=(
                            enabled_by_platform[provider.platform_id]
                            if provider.games
                            else None
                        ),
                    )

            provider_runs = await asyncio.gather(
                *(run_limited(provider) for provider in configured)
            )
            enabled_platforms: list[str] = []
            for provider, run in zip(configured, provider_runs):
                for platform in run.platforms:
                    if platform not in enabled_platforms:
                        enabled_platforms.append(platform)
                results.extend(run.results)
                for field, updated_token in run.credential_updates.items():
                    credential_update_platforms[field] = run.platforms or (
                        provider.log_name,
                    )
                    if not updated_token or updated_token == tokens.get(field, ""):
                        continue
                    # 收尾兜底写回前重读存量：签到期间该凭据可能已被其他链路（如
                    # 养成练度拉取）轮换写新；存量偏离本轮起点说明已有更新者，
                    # 保留新值，避免把可能已被服务作废的旧 token 覆盖回去。
                    fresh = community.account(account_uid)
                    if _raw_token(fresh, field) != tokens.get(field, ""):
                        logger.warning(
                            f"[{account_name}] {field}已在签到期间被其他链路更新，"
                            "跳过收尾回写"
                        )
                        continue
                    async with credential_update_lock:
                        await save_credential_update(field, updated_token, retry=True)

            for field, reason in credential_update_failures.items():
                platforms = credential_update_platforms.get(field, (field,))
                provider = next(
                    (item for item in configured if item.token_field == field),
                    None,
                )
                provider_name = provider.log_name if provider is not None else field
                results.extend(
                    {
                        "account": f"{account_name}/{platform}",
                        "account_uid": account_uid,
                        "game": f"{provider_name}凭据",
                        "platform": platform,
                        "status": "失败",
                        "reward": "",
                        "reason": reason,
                    }
                    for platform in platforms
                )

            current_account_results = results[account_result_start:]
            current_platforms = {
                str(item.get("platform") or "")
                for item in current_account_results
                if item.get("platform")
            }
            current_platforms.update(enabled_platforms)
            # 兜底按本日结果合并判断：本轮未重跑的平台沿用当天较早一轮结果，
            # 但只继承最新开关和凭据下仍然启用的渠道，避免已关闭平台的历史
            # 失败继续否决当天完成。
            if previous:
                previous_account_results = [
                    item
                    for item in previous
                    if str(item.get("account_uid") or "") == account_uid
                ]
                carried = [
                    item
                    for item in previous_account_results
                    if str(item.get("platform") or "") in required_platforms
                    and str(item.get("platform") or "") not in current_platforms
                ]
                account_results_for_check = carried + current_account_results
                check_platforms = list(
                    dict.fromkeys(
                        [
                            *required_platforms,
                            *current_platforms,
                            *enabled_platforms,
                        ]
                        + [
                            str(item.get("platform") or "")
                            for item in account_results_for_check
                            if item.get("platform")
                        ]
                    )
                )
            else:
                account_results_for_check = current_account_results
                check_platforms = list(
                    dict.fromkeys([*required_platforms, *enabled_platforms])
                )
            # 只有所有启用平台都真正完成才写「完成日期」；失败/待验证只写
            # 「今天已尝试」，让普通自动轮不重复请求、晚间兜底仍能补可重试的失败。
            all_platforms_signed = all_enabled_platforms_signed(
                account_results_for_check,
                account_uid=account_uid,
                enabled_platforms=check_platforms,
            )
            if all_platforms_signed:
                try:
                    # 多账号串行签到可能跨越 0 点，写入时重新取当前日期，
                    # 避免把新一天的签到记成旧日期导致次日误判。
                    await community.mark_signed(account_uid)
                except Exception as error:
                    logger.warning(f"[{account_name}] 保存签到完成日期失败: {error}")
            elif not force and (configured or required_platforms or skipped_platforms):
                mark_attempted = getattr(community, "mark_attempted", None)
                if callable(mark_attempted):
                    try:
                        await mark_attempted(account_uid)
                    except Exception as error:
                        logger.warning(
                            f"[{account_name}] 保存签到尝试日期失败: {error}"
                        )

        if not results:
            logger.info("没有配置任何社区平台")

        return results
