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
"""向专项插件提供森空岛绑定和干员练度，凭据及平台请求留在 SignFlow。"""

from __future__ import annotations

import time
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256

from .accounts import CommunityFacade, CredentialConflict
from .protocols import skland

_SUCCESS_TTL = 300
_FAILURE_TTL = 60
Snapshot = tuple[dict[str, object], int]


@dataclass
class _Entry:
    expires: float
    snapshot: Snapshot | None


@dataclass
class _AccountCache:
    fingerprint: bytes
    roles: dict[str, str] = field(default_factory=dict)
    roles_expire: float = 0
    progress: dict[str, _Entry] = field(default_factory=dict)
    failures: dict[str, float] = field(default_factory=dict)
    history: dict[str, Snapshot] = field(default_factory=dict)


def _is_arknights_binding(entry: dict[str, object]) -> bool:
    """仅在缺少游戏分组时排除终末地角色。明日方舟分组也会返回空 roles。"""

    return not (
        entry.get("roleId")
        or entry.get("role_id")
        or isinstance(entry.get("roles"), list)
    )


def _roles(bindings: list[dict[str, object]]) -> dict[str, str]:
    """只取游戏 UID，不能把 userId 当游戏 UID。"""

    result = {}
    for entry in bindings:
        uid = str(entry.get("uid") or "").strip()
        if uid.isascii() and uid.isdecimal():
            name = entry.get("nickName") or entry.get("nickname") or entry.get("name")
            result[uid] = str(name or "").strip() or uid
    return result


def _rows(value: object) -> list[dict]:
    return (
        [item for item in value if isinstance(item, dict)]
        if isinstance(value, list)
        else []
    )


def _progression(payload: dict[str, object]) -> dict[str, object]:
    """只保留养成需要的字段，排除玩家资料、仓库和其他无关数据。"""

    chars = []
    for char in _rows(payload.get("chars")):
        if not char.get("charId"):
            continue
        item = {
            k: char[k]
            for k in ("charId", "evolvePhase", "level", "mainSkillLvl")
            if k in char
        }
        for key, fields in (
            ("skills", ("id", "specializeLevel")),
            ("equip", ("id", "level", "locked")),
        ):
            item[key] = [
                {k: row[k] for k in fields if k in row} for row in _rows(char.get(key))
            ]
        chars.append(item)
    if not chars:
        raise ValueError("森空岛没有返回干员练度")
    return {"chars": chars}


class ArknightsService:
    """与签到共用会话锁和凭据存储。账号被替换或删除后不再沿用旧快照。"""

    def __init__(self, facade: CommunityFacade):
        self._facade = facade
        self._field = facade.token_field("森空岛")
        self._cache: dict[str, _AccountCache] = {}

    def _credential(self, uid: str) -> str:
        account = self._facade.account(uid)
        return account.tokens.get(self._field, "") if account else ""

    def _account_cache(self, uid: str, raw: str) -> _AccountCache:
        fingerprint = sha256(raw.encode()).digest()
        cache = self._cache.get(uid)
        if cache is None or cache.fingerprint != fingerprint:
            cache = self._cache[uid] = _AccountCache(fingerprint)
        return cache

    async def _fetch(
        self, uid: str, raw: str, cache: _AccountCache, game_uid: str = ""
    ) -> Snapshot | None:
        """调用方已持有签到锁。轮换签名后先比较并回写，再查询绑定及练度。"""

        proxy = self._facade.proxy()
        async with skland.create_skland_client(proxy=proxy) as client:
            device_id = await skland.get_cached_device_id(proxy, client=client)
            credential = await skland.prepare_skland_session_credential(
                client, raw, device_id
            )
            credential = await skland.refresh_skland_session_credential(
                client, credential, device_id
            )
            current = skland.serialize_skland_credential({**credential})
            if current != raw:
                await self._facade.save_credential(
                    uid, self._field, current, expected=raw
                )
                cache.fingerprint = sha256(current.encode()).digest()
            if (
                not game_uid
                or cache.roles_expire <= time.monotonic()
                or game_uid not in cache.roles
            ):
                entries = await skland.fetch_skland_bindings(
                    client,
                    cred=credential["cred"],
                    sign_token=credential["token"],
                    app_code="arknights",
                    ungrouped_filter=_is_arknights_binding,
                    device_id=device_id,
                    proxy=proxy,
                )
                cache.roles = _roles(entries)
                cache.roles_expire = (
                    time.monotonic() + _SUCCESS_TTL if cache.roles else 0
                )
                cache.progress = {
                    k: v for k, v in cache.progress.items() if k in cache.roles
                }
                cache.failures = {
                    k: v for k, v in cache.failures.items() if k in cache.roles
                }
                cache.history = {
                    k: v for k, v in cache.history.items() if k in cache.roles
                }
            snapshot = None
            if game_uid and game_uid in cache.roles:
                payload = await skland.fetch_skland_player_info(
                    client,
                    cred=credential["cred"],
                    sign_token=credential["token"],
                    uid=game_uid,
                    device_id=device_id,
                    proxy=proxy,
                )
                snapshot = (_progression(payload), int(time.time()))
        if self._credential(uid) != current:
            raise CredentialConflict("查询期间账号已变更")
        return snapshot

    async def roles(self) -> list[dict[str, str]]:
        """单组凭据失效不影响其余账号的角色选择。"""

        result = []
        for account in self._facade.accounts():
            uid = account.uid
            async with skland.skland_sign_lock:
                raw = self._credential(uid)
                if not raw:
                    self._cache.pop(uid, None)
                    continue
                cache = self._account_cache(uid, raw)
                if cache.roles_expire <= time.monotonic():
                    try:
                        await self._fetch(uid, raw, cache)
                    except Exception:
                        continue
                result.extend(
                    {"account_uid": uid, "game_uid": key, "name": name}
                    for key, name in cache.roles.items()
                )
        return result

    async def progression(
        self,
        account_uid: str,
        game_uid: str,
        *,
        force: bool = False,
        fallback_to_cached: bool = False,
    ) -> Snapshot | None:
        """预览缓存五分钟，失败一分钟后可重试。仅手动刷新允许回退。"""

        if not game_uid.isascii() or not game_uid.isdecimal():
            return None
        async with skland.skland_sign_lock:
            raw = self._credential(account_uid)
            if not raw:
                self._cache.pop(account_uid, None)
                return None
            cache = self._account_cache(account_uid, raw)
            previous = cache.progress.get(game_uid)
            now = time.monotonic()
            if not force and previous and previous.expires > now:
                return deepcopy(previous.snapshot)
            if not force and cache.failures.get(game_uid, 0) > now:
                # 失败退避只缓存「本轮无法刷新」，禁止借历史成功快照延长旧值寿命。
                return None
            try:
                snapshot = await self._fetch(account_uid, raw, cache, game_uid)
            except Exception:
                current = self._credential(account_uid)
                if (
                    not current
                    or sha256(current.encode()).digest() != cache.fingerprint
                ):
                    self._cache.pop(account_uid, None)
                    return None
                snapshot = None
            if game_uid not in cache.roles and cache.roles_expire > time.monotonic():
                return None
            completed_at = time.monotonic()
            if snapshot is not None:
                cache.progress[game_uid] = _Entry(completed_at + _SUCCESS_TTL, snapshot)
                cache.history[game_uid] = snapshot
                cache.failures.pop(game_uid, None)
                return deepcopy(snapshot)

            # 失败缓存与历史成功快照分开保存；手动回退只授权本次调用，
            # 不修改原成功 TTL，也不让后续普通查询继续自续旧值。
            cache.failures[game_uid] = completed_at + _FAILURE_TTL
            if fallback_to_cached and game_uid in cache.roles:
                historical = cache.history.get(game_uid)
                if historical is not None:
                    # 仍在成功 TTL 内的有效缓存保持原到期时间，供随后普通
                    # 查询读取；已过期的历史副本只交给本次显式回退。
                    return deepcopy(historical)
            cache.progress.pop(game_uid, None)
            return None
