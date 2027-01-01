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

"""游戏社区日常便笺采集：账号组到活动快照的消费层。

本模块由 AUTO-MAS 本体的 app/core/community/activity.py 整块迁移而来。迁移
只换了两处来源：账号投影、凭据字段名与代理统一走核心插件暴露的
`signflow.community` 门面；宿主配置变动信号由本插件自行订阅。缓存时长、
串行锁与失败降级语义与原实现保持一致，用户看不到行为差异。
"""

from __future__ import annotations

import asyncio
import traceback
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from time import monotonic
from typing import Any

import httpx
from auto_mas_core.utils import UTC8, format_exception_reason, get_logger

from .contracts import ActivityState, CommunityActivitySnapshot
from .provider import CommunityActivityProvider
from .roles import (
    ACTIVITY_COMMUNITY_DEFINITIONS,
    CommunityActivityProviderDefinition,
    CommunityActivityRole,
)
from .transport import CommunityActivityTransportError, collect_community_activity

__all__ = ["ActivityCollector"]

logger = get_logger("游戏社区活动")

_ACTIVITY_CACHE_SECONDS = 240.0
_ACTIVITY_RETRY_SECONDS = 30.0
type _ActivityCacheKey = tuple[int, str]


@dataclass(frozen=True)
class _ActivityCacheEntry:
    """单个账号组的便笺缓存条目。"""

    snapshots: tuple[CommunityActivitySnapshot, ...]
    expires_at: float


def _community() -> Any:
    """取核心插件的账号门面实例。

    宿主把方法包过一层 CallGate，require 拿到的是方法本身，要再调用一次
    才得到门面实例；这一步写错会拿到一个不可调用的包装对象。
    """

    from auto_mas_core import Plugin

    return Plugin.services.require("signflow.community")()


def _activity_cache_seconds(community: Any) -> float:
    """读取便笺缓存有效期：以核心插件配置为准，读不到时用本地默认值。

    缓存对象由本插件持有，但配置面在核心插件上；门面没提供读取方法时
    退回本地常量，保证旧核心与本插件混装时仍然能查便笺。
    """

    probe = getattr(community, "note_cache_ttl", None)
    if callable(probe):
        try:
            return float(probe())
        except Exception:
            pass
    return _ACTIVITY_CACHE_SECONDS


def _raw_token(account: Any, token_field: str) -> str:
    """读取账号投影里的凭据原文，缺字段时退回空串。

    与宿主 read_community_token 同语义：凭据原文只在进程内交给平台协议实现，
    不写日志、不进异常消息、不出现在返回值里。
    """

    tokens = getattr(account, "tokens", None)
    if not isinstance(tokens, dict):
        return ""
    return str(tokens.get(token_field, "") or "").strip()


class ActivityCollector:
    """游戏社区日常便笺的唯一采集入口，由便笺插件持有。

    对外只有 query / collect / failures 三个方法：query 带缓存与串行锁，是
    前端唯一入口；collect 真正发上游请求；failures 在整体失败时造出可展示的
    失败快照，避免接口把异常直接抛给前端。
    """

    __slots__ = (
        "_cache",
        "_invalidate",
        "_lifecycle",
        "_lock",
        "_revision",
        "_stopped",
        "_subscriptions",
    )

    def __init__(self) -> None:
        self._cache: dict[_ActivityCacheKey, _ActivityCacheEntry] = {}
        self._revision = 0
        self._lifecycle = 0
        self._stopped = False
        self._subscriptions: list[tuple[Any, dict[str, str]]] = []
        self._lock = asyncio.Lock()

        def invalidate(sender: object, event: object) -> None:
            """配置变动后清除快照，并作废尚未完成的旧查询。"""

            self._revision += 1
            self._cache.clear()

        # 信号机制在接收函数上记录订阅元数据；保留稳定函数，避免绑定方法不能写属性
        self._invalidate = invalidate

    # ──────────────── 配置信号 ────────────────

    def attach(self) -> None:
        """清空缓存，准备接收查询。

        账号数据已经搬到核心插件的账号文件里，宿主配置不再有
        `GameSign_Accounts` 节点可订阅；缓存按核心门面的变更代数分代，
        账号一改代数就变，旧缓存自然不会再命中。
        """

        self._disconnect_subscriptions()
        self._stopped = False
        self._lifecycle += 1
        self._invalidate(None, None)

    def detach(self) -> None:
        """解除全部配置信号订阅并清空缓存，保留当前代数供重挂接。"""

        self._disconnect_subscriptions()
        self._stopped = True
        self._lifecycle += 1
        self._invalidate(None, None)

    def _disconnect_subscriptions(self) -> None:
        for node, options in self._subscriptions:
            try:
                node.disconnect(self._invalidate, **options)
            except Exception as error:
                logger.warning(f"便笺缓存解订失败: {error}")
        self._subscriptions.clear()

    # ──────────────── 查询 ────────────────

    async def query(
        self,
        account_ids: Sequence[str] | None = None,
        *,
        proxy: str | httpx.Proxy | None = None,
    ) -> tuple[CommunityActivitySnapshot, ...]:
        """按账号缓存便笺；并发查询等待后仅补查尚未缓存的账号。"""

        # 调用方可能传一次性迭代器；跨重试复用前先固化，避免重选账号时被耗尽。
        requested_ids = None if account_ids is None else tuple(account_ids)
        if self._stopped:
            raise ValueError("日常便笺插件已停用，无法查询日常便笺")
        lifecycle = self._lifecycle
        async with self._lock:
            while True:
                if self._stopped or lifecycle != self._lifecycle:
                    raise ValueError("日常便笺插件已停用，本次查询已终止")
                try:
                    community = _community()
                except Exception as error:
                    raise ValueError(
                        "游戏社区核心插件未启用，无法查询日常便笺"
                    ) from error
                generation = community.revision()
                self._prune_cache(generation)
                selected_ids = tuple(
                    item.uid for item in self._selected_accounts(requested_ids)
                )
                now = monotonic()
                results: dict[str, tuple[CommunityActivitySnapshot, ...]] = {}
                missing_ids: list[str] = []
                for account_uid in selected_ids:
                    entry = self._cache.get((generation, account_uid))
                    if entry is not None and now < entry.expires_at:
                        results[account_uid] = entry.snapshots
                    else:
                        missing_ids.append(account_uid)
                if not missing_ids:
                    return tuple(item for uid in selected_ids for item in results[uid])
                revision = self._revision
                resolved_proxy = proxy if proxy is not None else community.proxy()
                try:
                    collected = await self.collect(missing_ids, proxy=resolved_proxy)
                except ValueError as error:
                    if self._query_aborted(lifecycle):
                        raise ValueError(
                            "日常便笺插件已停用，本次查询已终止"
                        ) from error
                    if self._revision_changed(community, generation, revision):
                        continue
                    raise
                except Exception as error:
                    if self._query_aborted(lifecycle):
                        raise ValueError(
                            "日常便笺插件已停用，本次查询已终止"
                        ) from error
                    if self._revision_changed(community, generation, revision):
                        continue
                    logger.warning(
                        format_exception_reason(
                            error,
                            stage="游戏社区日常查询失败",
                            include_message=False,
                        )
                    )
                    if error.__traceback__ is not None:
                        # 仅保留定位信息，避免异常原文、源码或局部变量泄露凭据
                        logger.warning(
                            "社区调用位置: "
                            + " -> ".join(
                                f"{frame.filename}:{frame.lineno} in {frame.name}"
                                for frame in traceback.extract_tb(error.__traceback__)
                            )
                        )
                    if self._revision_changed(community, generation, revision):
                        continue
                    if self._query_aborted(lifecycle):
                        raise ValueError(
                            "日常便笺插件已停用，本次查询已终止"
                        ) from error
                    collected = self.failures(missing_ids)
                    if not collected:
                        raise
                # 等待上游期间账号可能被删除、修改；旧响应不能进入新配置的缓存
                if self._query_aborted(lifecycle):
                    raise ValueError("日常便笺插件已停用，本次查询已终止")
                if self._revision_changed(community, generation, revision):
                    continue
                by_account: dict[str, list[CommunityActivitySnapshot]] = {
                    uid: [] for uid in missing_ids
                }
                for item in collected:
                    bucket = by_account.get(item.account_uid)
                    if bucket is not None:
                        bucket.append(item)
                completed_at = monotonic()
                for account_uid in missing_ids:
                    items = tuple(by_account[account_uid])
                    ttl = (
                        _ACTIVITY_RETRY_SECONDS
                        if any(
                            item.status not in ("success", "empty") for item in items
                        )
                        else _activity_cache_seconds(community)
                    )
                    self._cache[(generation, account_uid)] = _ActivityCacheEntry(
                        snapshots=items, expires_at=completed_at + ttl
                    )
                    results[account_uid] = items
                return tuple(item for uid in selected_ids for item in results[uid])

    def _query_aborted(self, lifecycle: int) -> bool:
        """停用或重新挂接会使旧生命周期里的在途查询终止，不能回填缓存。"""

        return self._stopped or lifecycle != self._lifecycle

    def _revision_changed(
        self, community: Any, generation: int, local_revision: int
    ) -> bool:
        """本地解订/失效或核心账号代数变化都使旧响应作废。"""

        if local_revision != self._revision:
            return True
        try:
            return _community().revision() != generation
        except Exception:
            # 核心门面不可读时不能把旧响应当作当前账号的结果；回到循环顶部
            # 再由既有的「未启用」错误路径报告。
            return True

    def _prune_cache(self, generation: int) -> None:
        """切换到新账号代数时清掉旧代条目，避免已删除账号快照滞留。"""

        current = monotonic()
        self._cache = {
            key: entry
            for key, entry in self._cache.items()
            if key[0] == generation and entry.expires_at > current
        }

    async def collect(
        self,
        account_ids: Sequence[str] | None = None,
        *,
        proxy: str | httpx.Proxy | None = None,
        max_concurrency: int = 4,
    ) -> tuple[CommunityActivitySnapshot, ...]:
        """逐账号逐平台查询日常；单平台失败只影响该平台自己的快照。"""

        community = _community()
        resolved_proxy = proxy if proxy is not None else community.proxy()
        snapshots: list[CommunityActivitySnapshot] = []
        for account in self._selected_accounts(account_ids):
            account_uid = account.uid
            account_name = str(account.name or "用户")
            if not account.enabled:
                continue
            # 设备字段只在米游社《绝区零》便笺签名时使用，读不到不影响其它游戏
            miyoushe_device_id = str(account.device_id or "")
            miyoushe_device_fp = str(account.device_fp or "")
            for definition in ACTIVITY_COMMUNITY_DEFINITIONS:
                try:
                    token_field = community.token_field(definition.platform)
                    token = _raw_token(account, token_field)
                except Exception:
                    for game in definition.games:
                        snapshots.append(
                            self._empty_game_snapshot(
                                account_uid=account_uid,
                                account_name=account_name,
                                definition=definition,
                                game=game,
                                status="failed",
                                reason="社区凭据无法读取",
                            )
                        )
                    continue
                if not token:
                    continue
                provider = CommunityActivityProvider(
                    platform=definition.platform,
                    raw_credential=token,
                    proxy=resolved_proxy,
                    # 便笺是只读服务，凭据轮换由核心的写操作负责。
                )
                try:
                    discovered = await provider.discover_roles(
                        account_uid=account_uid, account_name=account_name
                    )
                except Exception as error:
                    status, reason = self._failure_state(error)
                    logger.warning(
                        f"{account_name} {definition.platform}角色发现失败: {reason}"
                    )
                    for game in definition.games:
                        snapshots.append(
                            self._empty_game_snapshot(
                                account_uid=account_uid,
                                account_name=account_name,
                                definition=definition,
                                game=game,
                                status=status,
                                reason=reason,
                            )
                        )
                    continue
                capability = discovered.activity_capability
                if capability.status == "limited":
                    for game in definition.games:
                        game_roles = discovered.roles_for_game(game)
                        if not game_roles:
                            snapshots.append(
                                self._empty_game_snapshot(
                                    account_uid=account_uid,
                                    account_name=account_name,
                                    definition=definition,
                                    game=game,
                                )
                            )
                            continue
                        for role in game_roles:
                            snapshots.append(
                                self._empty_game_snapshot(
                                    account_uid=account_uid,
                                    account_name=account_name,
                                    definition=definition,
                                    game=game,
                                    status="limited",
                                    reason=capability.reason,
                                    role=role,
                                )
                            )
                    continue
                targets = self._targets_for_roles(
                    roles=discovered.roles,
                    account_uid=account_uid,
                    account_name=account_name,
                    miyoushe_device_id=miyoushe_device_id,
                    miyoushe_device_fp=miyoushe_device_fp,
                )
                queried: tuple[CommunityActivitySnapshot, ...] = ()
                if targets:
                    queried = await collect_community_activity(
                        targets, provider.request, max_concurrency=max_concurrency
                    )
                for game in definition.games:
                    game_snapshots = tuple(
                        item for item in queried if item.game == game
                    )
                    if game_snapshots:
                        snapshots.extend(game_snapshots)
                        continue
                    snapshots.append(
                        self._empty_game_snapshot(
                            account_uid=account_uid,
                            account_name=account_name,
                            definition=definition,
                            game=game,
                        )
                    )
        return tuple(snapshots)

    def failures(
        self,
        account_ids: Sequence[str] | None = None,
        *,
        reason: str = "游戏社区日常查询失败",
    ) -> tuple[CommunityActivitySnapshot, ...]:
        """整体失败时按「已配置凭据的账号 × 平台 × 游戏」造失败快照。

        读不到凭据的账号按「可能已配置」处理，宁可让用户看到失败提示，也不
        把账号从列表里静默抹掉。
        """

        community = _community()
        snapshots: list[CommunityActivitySnapshot] = []
        for account in self._selected_accounts(account_ids):
            if not account.enabled:
                continue
            account_name = str(account.name or "用户")
            for definition in ACTIVITY_COMMUNITY_DEFINITIONS:
                try:
                    token_field = community.token_field(definition.platform)
                    configured = bool(_raw_token(account, token_field))
                except Exception:
                    configured = True
                if not configured:
                    continue
                for game in definition.games:
                    snapshots.append(
                        self._empty_game_snapshot(
                            account_uid=account.uid,
                            account_name=account_name,
                            definition=definition,
                            game=game,
                            status="failed",
                            reason=reason,
                        )
                    )
        return tuple(snapshots)

    # ──────────────── 内部 ────────────────

    def _selected_accounts(self, account_ids: Sequence[str] | None) -> tuple[Any, ...]:
        """按账号组顺序取账号投影；指定了不存在的账号组时抛 ValueError。"""

        raw_ids = tuple(account_ids or ())
        requested_ids = {
            str(account_id).strip() for account_id in raw_ids if str(account_id).strip()
        }
        accounts = tuple(_community().accounts())
        if not raw_ids:
            return accounts
        if not requested_ids:
            # 非空但全是空白的筛选不能静默扩大成“全部账号”。
            raise ValueError("未找到指定的游戏社区账号组")
        selected = tuple(item for item in accounts if item.uid in requested_ids)
        if {item.uid for item in selected} != requested_ids:
            raise ValueError("未找到指定的游戏社区账号组")
        return selected

    def _failure_state(self, error: Exception) -> tuple[ActivityState, str]:
        """把角色发现阶段的异常归一成快照状态与用户可读原因。"""

        if isinstance(error, CommunityActivityTransportError):
            return error.status, error.reason
        if isinstance(error, ValueError):
            text = str(error)
            if any(token in text for token in ("风控", "限制", "非 JSON")):
                return "limited", "社区角色列表受到上游限制"
            return "unavailable", "社区角色列表响应无法识别"
        return "failed", "社区角色列表请求失败"

    def _empty_game_snapshot(
        self,
        *,
        account_uid: str,
        account_name: str,
        definition: CommunityActivityProviderDefinition,
        game: str,
        status: ActivityState = "empty",
        reason: str = "未发现已绑定角色",
        role: CommunityActivityRole | None = None,
    ) -> CommunityActivitySnapshot:
        """造一条不含任务明细的快照，用于空态与各类失败态。"""

        return CommunityActivitySnapshot(
            account=account_name,
            account_uid=account_uid,
            game=game,
            platform=definition.platform,
            status=status,
            reason=reason,
            updated_at=datetime.now(tz=UTC8).isoformat(),
            role_name=role.role_name if role is not None else "",
            role_uid=role.role_uid if role is not None else "",
            server=role.server if role is not None else "",
        )

    def _targets_for_roles(
        self,
        *,
        roles: Sequence[CommunityActivityRole],
        account_uid: str,
        account_name: str,
        miyoushe_device_id: str = "",
        miyoushe_device_fp: str = "",
    ) -> tuple[Any, ...]:
        """把已发现角色转成待查询目标；只有绝区零才带米游社设备签名。"""

        return tuple(
            role.to_target(
                account_uid=account_uid,
                account_name=account_name,
                device_id=(
                    miyoushe_device_id
                    if role.platform == "米游社" and role.game == "绝区零"
                    else ""
                ),
                device_fp=(
                    miyoushe_device_fp
                    if role.platform == "米游社" and role.game == "绝区零"
                    else ""
                ),
            )
            for role in roles
        )
