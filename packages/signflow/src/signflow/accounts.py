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

"""账号与凭据门面：附属插件唯一的账号读取入口。

账号由本插件自己持有：`accounts_store.AccountsStore` 落一份带 DPAPI 加密
凭据的 JSON，宿主配置里不再保留 `GameSign_Accounts`。凭据字段名与平台注册表
来自本插件的 `providers` 模块，本模块只做投影，不复制第二份字段清单。凭据
原文只在本对象内传递，调用方不得写入日志、异常消息或前端响应。

写回也走这里：附属插件（签到、便笺）不读账号文件，凭据轮换与完成日期都经
`save_credential` / `mark_signed` 落盘。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from .accounts_store import (
    TOKEN_ATTRS,
    TOKEN_FIELDS,
    AccountRecord,
    AccountsStore,
    plain,
)
from .games import effective_switches, normalise_switches

__all__ = ["CommunityAccount", "CommunityFacade", "CredentialConflict"]

# 与宿主 `LastSignDate` 的时区保持一致；只用来取日期，不参与格式化展示。
_UTC8 = timezone(timedelta(hours=8))


class CredentialConflict(ValueError):
    """请求期间凭据已发生变化。"""

    status = 409


@dataclass(frozen=True)
class CommunityAccount:
    """一个游戏社区账号组的只读投影。

    ``tokens`` 是按宿主凭据字段名索引的原文映射；只允许在进程内交给
    平台协议实现，禁止序列化、打印或写入任何持久化载体。

    设备字段只在米游社《绝区零》便笺签名时使用，其它场景一律留空。
    """

    uid: str
    name: str
    enabled: bool
    tokens: dict[str, str] = field(repr=False)
    device_id: str = field(default="", repr=False)
    device_fp: str = field(default="", repr=False)
    # 最近一次签到日期（本地时区的 YYYY-MM-DD）。签到插件据此跳过今日已签的账号，
    # 与宿主 `LastSignDate.strftime("%Y-%m-%d")` 的判据保持同一形态。
    last_signed_on: str = ""
    # 最近一次自动签到尝试日期（YYYY-MM-DD）；只用于免重复与兜底判断，
    # 失败时不会写进 last_signed_on。
    last_attempt_on: str = ""
    # 米游币讨论区签到触发人机验证的日期；当天不再自动重试。
    coin_blocked_on: str = ""
    # 已展开的「平台:游戏」开关；未出现过的键视为开启。
    game_switches: dict[str, bool] = field(default_factory=dict, repr=False)

    def has_token(self, token_field: str) -> bool:
        """判断某个平台凭据是否已配置。"""

        return bool(self.tokens.get(token_field, ""))

    def game_enabled(self, platform_id: str, game_id: str) -> bool:
        """判断该账号下某社区游戏是否开启签到。"""

        return self.game_switches.get(f"{platform_id}:{game_id}", True)


class CommunityFacade:
    """附属插件共用的账号、平台与代理读取入口。

    实例由核心插件在 `provides_services` 中暴露为 `signflow.community`，
    附属插件通过 `requires` 依赖该服务名后再取用。
    """

    __slots__ = ("_note_cache_ttl", "_on_change", "_revision", "_store")

    def __init__(
        self,
        note_cache_ttl: Callable[[], float] | None = None,
        store: AccountsStore | None = None,
        *,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        """接收便笺缓存有效期的读取函数与账号存储，两者都可注入便于测试。

        `on_change` 在每次账号或凭据写入后同步调用，供核心插件合并调度工具页
        快照更新；回调异常不得影响账号读写本身。
        """

        self._note_cache_ttl = note_cache_ttl
        self._on_change = on_change
        self._store = store if store is not None else AccountsStore()
        self._revision = 0

    @property
    def store(self) -> AccountsStore:
        """返回本门面持有的账号存储，供插件启停时的迁移复用。"""

        return self._store

    def revision(self) -> int:
        """返回账号数据的变更代数，供附属插件做缓存失效。

        计数只在进程内有效，够用：账号改动都发生在同一进程的门面上，缓存
        本来也不跨进程。附属插件把代数放进缓存键，改完账号下一轮自然重查。
        """

        return self._revision

    def _bump(self) -> None:
        self._revision += 1
        if self._on_change is not None:
            try:
                self._on_change()
            except Exception:
                # 快照同步只是展示增强，不能因为回调故障让账号写入失败。
                pass

    def note_cache_ttl(self) -> float:
        """返回便笺缓存有效期（秒），供便笺插件统一按插件配置取用。

        配置未绑定（插件尚未启用）或取值异常时退回 240 秒；设置页已移除
        缓存项，默认值与核心配置保持一致，不能让读配置失败拖垮便笺查询。
        """

        if self._note_cache_ttl is None:
            return 240.0
        try:
            return float(self._note_cache_ttl())
        except Exception:
            return 240.0

    @property
    def capabilities(self):
        """通过 signflow.community 提供平台操作，不暴露内部模块或账号存储。"""
        from .capabilities import platform_capabilities

        return platform_capabilities()

    def token_fields(self) -> tuple[str, ...]:
        """返回宿主登记的全部凭据字段名，顺序与平台注册表一致。"""

        from .providers import PROVIDERS

        return tuple(provider.token_field for provider in PROVIDERS)

    def token_field(self, platform: str) -> str:
        """返回某个社区平台对应的凭据字段名。

        平台名未登记时抛出 `ValueError`，便于调用方直接回显给用户。
        """

        from .providers import PROVIDERS

        for provider in PROVIDERS:
            if provider.log_name == platform:
                return provider.token_field
        raise ValueError(f"未知社区平台：{platform}")

    def platforms(self) -> tuple[tuple[str, str], ...]:
        """返回（凭据字段名，平台显示名）的对照，顺序与平台注册表一致。

        附属插件需要把字段名翻成用户看得懂的平台名时走这里，不要自己写
        第二份对照表：注册表新增平台时这份对照自动跟着变。
        """

        from .providers import PROVIDERS

        return tuple(
            (provider.token_field, provider.log_name) for provider in PROVIDERS
        )

    def _project(self, record: AccountRecord) -> CommunityAccount:
        """把一条存储记录投影成对外账号，凭据原文留在进程内。"""

        fields = self.token_fields()
        return CommunityAccount(
            uid=record.uid,
            name=record.name,
            enabled=record.enabled,
            tokens={name: record.token(name) for name in fields},
            device_id=plain(record.miyoushe_device_id),
            device_fp=plain(record.miyoushe_device_fp),
            last_signed_on=record.signed_on(),
            last_attempt_on=record.attempted_on(),
            # 熔断只对当天有效；隔天自动失效，避免旧的待验证标记一直挂着。
            coin_blocked_on=(
                record.coin_blocked_on
                if record.coin_blocked_on == datetime.now(tz=_UTC8).strftime("%Y-%m-%d")
                else ""
            ),
            game_switches=effective_switches(record.game_switches),
        )

    def accounts(self) -> tuple[CommunityAccount, ...]:
        """按账号文件里的顺序返回全部社区账号的只读投影。"""

        return tuple(self._project(record) for record in self._store.load())

    def account(self, account_uid: str) -> CommunityAccount | None:
        """按账号组 uid 取单个投影；不存在时返回 `None`。"""

        target = str(account_uid).strip()
        if not target:
            return None
        for item in self.accounts():
            if item.uid == target:
                return item
        return None

    def proxy(self) -> str | None:
        """返回宿主当前配置的网络代理，未配置时为 `None`。"""

        from auto_mas_core.host.core import Config

        return Config.proxy

    async def save_credential(
        self,
        account_uid: str,
        field: str,
        value: str,
        *,
        expected: str | None = None,
    ) -> None:
        """把轮换后的凭据写回账号文件，不重置最近签到日期。

        与「用户改凭据」不同：签到或便笺刷新出来的 token 不是用户换的凭据，
        不该把当天已经记下的签到日期清掉。值没变时不重写文件，避免每次签到
        都把整份账号文件落一遍盘。

        `expected` 是发起刷新时读到的旧值。刷新等待上游响应期间，用户可能在
        账号页改掉或清空同一字段；此时写回会把用户的操作盖掉，所以比较和落盘
        放在存储锁内一次完成（`AccountsStore.update_token`），冲突时抛
        `CredentialConflict` 让调用方如实报告，而不是静默写回。
        """

        outcome = self._store.update_token(
            account_uid, field, str(value), expected=expected
        )
        if outcome == "missing":
            raise ValueError("账号不存在，无法保存凭据")
        if outcome == "conflict":
            raise CredentialConflict("凭据已在刷新期间被修改，本次结果未写回")
        if outcome == "saved":
            self._bump()

    async def mark_signed(self, account_uid: str) -> None:
        """记录账号最近一次签到日期为当前 UTC+8 时间。"""

        record = self._store.get(account_uid)
        if record is None:
            return
        self._store.upsert(record.with_signed_on(datetime.now(tz=_UTC8)))
        self._bump()

    async def mark_attempted(self, account_uid: str) -> None:
        """记录自动签到今日已尝试；失败时单独保存，不把尝试当完成。"""

        record = self._store.get(account_uid)
        if record is None:
            return
        self._store.upsert(record.with_attempt_on(datetime.now(tz=_UTC8)))
        self._bump()

    def mark_coin_blocked(self, account_uid: str, when: str) -> None:
        """原子记录米游币当日熔断日期；账号不存在时报错而不是静默忽略。"""

        outcome = self._store.update_coin_blocked(account_uid, when)
        if outcome == "missing":
            raise ValueError("账号不存在，无法保存米游币待验证状态")
        if outcome == "saved":
            self._bump()

    def create_account(self, name: str = "新账号") -> CommunityAccount:
        """新建一个空账号；uid 由插件生成，不再依赖宿主账号组。"""

        record = AccountRecord(
            uid=uuid4().hex, name=str(name or "").strip() or "新账号"
        )
        self._store.upsert(record)
        self._bump()
        return self._project(record)

    def update_account(
        self,
        account_uid: str,
        *,
        name: str | None = None,
        enabled: bool | None = None,
        tokens: dict[str, str] | None = None,
        device_id: str | None = None,
        device_fp: str | None = None,
        coin_blocked_on: str | None = None,
        games: dict[str, bool] | None = None,
    ) -> CommunityAccount:
        """改名、启停、改凭据或改各社区的游戏签到开关；未提供的字段保持原值。

        凭据传空串表示清除。字段名必须是平台注册表里的 `token_field`，否则
        直接报错——静默忽略会让页面以为保存成功，实际旧凭据还在用。
        ``coin_blocked_on`` 传空串表示用户已确认完成人机验证，立即解除当日熔断；
        传日期则用于测试或人工标记。

        ``games`` 传完整或部分「平台:游戏」开关都行：已知键覆盖原值，未出现的
        键保留原值；未知键报错，避免前端版本不一致时静默丢掉用户的选择。
        """

        record = self._store.get(account_uid)
        if record is None:
            raise ValueError("账号不存在")
        payload = record.model_dump()
        if name is not None:
            payload["name"] = str(name).strip() or record.name
        if enabled is not None:
            payload["enabled"] = bool(enabled)
        if device_id is not None:
            payload["miyoushe_device_id"] = str(device_id)
        if device_fp is not None:
            payload["miyoushe_device_fp"] = str(device_fp)
        if coin_blocked_on is not None:
            # 只保留日期部分；传空串表示用户已确认完成验证，立即解除熔断。
            payload["coin_blocked_on"] = str(coin_blocked_on).strip()[:10]
        if games is not None:
            merged = {**record.game_switches, **normalise_switches(games)}
            # 默认全部开启，因此只落盘关闭项；前端回传完整映射时，重新开启的游戏
            # 会以 True 覆盖旧值，再从差异里移除，避免文件越存越像全量快照。
            payload["game_switches"] = {
                key: enabled for key, enabled in merged.items() if not enabled
            }
        for field_name, value in (tokens or {}).items():
            if field_name not in TOKEN_FIELDS:
                raise ValueError(f"未知凭据字段：{field_name}")
            payload[TOKEN_ATTRS[field_name]] = str(value)
        updated = AccountRecord.model_validate(payload)
        self._store.upsert(updated)
        self._bump()
        return self._project(updated)

    def delete_account(self, account_uid: str) -> bool:
        """删除账号；删掉返回 `True`，本来就不存在返回 `False`。"""

        removed = self._store.remove(str(account_uid).strip())
        if removed:
            self._bump()
        return removed
