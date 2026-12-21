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

"""SignFlow 核心插件自有配置。"""

from __future__ import annotations

from typing import Annotated

from auto_mas_core import ConfigGroup, PluginConfig, UiVisibility, ui
from auto_mas_core.host.config import legacy
from pydantic import Field, model_validator


def legacy_fields(cls, data):
    """只转换本模型声明的旧键，同时存在时以新键为准。"""
    if not isinstance(data, dict):
        return data
    values = dict(data)
    for field in cls.model_fields:
        old = "".join(part.capitalize() for part in field.split("_"))
        if old in values:
            values.setdefault(field, values.pop(old))
    return values


class CacheFields(ConfigGroup):
    """日常便签缓存策略（内部设置，不在插件设置页展示）。"""

    _normalize_keys = model_validator(mode="before")(classmethod(legacy_fields))

    activity_ttl_seconds: Annotated[
        int,
        legacy(group="Cache", name="activity_ttl_seconds"),
        legacy(group="Cache", name="ActivityTtlSeconds"),
    ] = Field(
        default=240,
        ge=30,
        le=3600,
        description="日常便签缓存有效期（秒）",
    )


class SignFields(ConfigGroup):
    """每日社区签到的调度设置。"""

    _normalize_keys = model_validator(mode="before")(classmethod(legacy_fields))

    enabled: Annotated[
        bool, legacy(group="Sign", name="enabled"), legacy(group="Sign", name="Enabled")
    ] = Field(
        default=True,
        description="启用每日自动签到",
    )
    miyoushe_coin: Annotated[
        bool,
        ui(visibility=UiVisibility.HIDE),
        legacy(group="Sign", name="miyoushe_coin"),
        legacy(group="Sign", name="MiyousheCoin"),
    ] = Field(
        default=True,
        description="签到米游币（仅讨论区签到）；固定启用，保留字段以兼容旧配置",
    )
    run_on_startup: Annotated[
        bool,
        legacy(group="Sign", name="run_on_startup"),
        legacy(group="Sign", name="RunOnStartup"),
    ] = Field(
        default=True,
        description="应用启动并启用插件后立即执行一次签到",
    )
    time: Annotated[
        str, legacy(group="Sign", name="time"), legacy(group="Sign", name="Time")
    ] = Field(
        default="08:00",
        pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$",
        description="每日签到时间（HH:MM）",
    )
    fallback_enabled: Annotated[
        bool,
        legacy(group="Sign", name="fallback_enabled"),
        legacy(group="Sign", name="FallbackEnabled"),
    ] = Field(
        default=True,
        description="到兜底时间仍有账号未签到时补跑一轮",
    )
    fallback_time: Annotated[
        str,
        legacy(group="Sign", name="fallback_time"),
        legacy(group="Sign", name="FallbackTime"),
    ] = Field(
        default="22:00",
        pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$",
        description="兜底签到时间（HH:MM），仅在当天仍有账号未签到时触发",
    )
    notify: Annotated[
        bool, legacy(group="Sign", name="notify"), legacy(group="Sign", name="Notify")
    ] = Field(
        default=True,
        description="签到完成后发送通知",
    )

    @model_validator(mode="after")
    def _disable_legacy_invalid_fallback(self) -> SignFields:
        """旧配置缺少兜底字段、且默认兜底时间不晚于已有签到时间时关闭兜底。

        升级前保存的 `time: "23:00"` 会拿到默认的 `fallback_time: "22:00"`；
        若不处理，调度器会忽略它，但工作台与回退状态仍会显示一个永远不会执行
        的兜底计划。只在两个兜底字段都没有被显式配置时才自动关闭，避免掩盖
        用户手工写出的无效组合。
        """

        explicit = self.model_fields_set
        if (
            "fallback_enabled" not in explicit
            and "fallback_time" not in explicit
            and self.fallback_time <= self.time
        ):
            self.fallback_enabled = False
        return self


# 用户可编辑的签到计划字段；`miyoushe_coin` 是兼容旧配置的隐藏字段，不参与
# 工具配置与插件配置镜像之间的同步，避免把旧值来回搬运。
SIGN_FIELD_NAMES: tuple[str, ...] = (
    "enabled",
    "time",
    "fallback_enabled",
    "fallback_time",
    "notify",
    "run_on_startup",
)


def sign_fields_values(fields: SignFields) -> dict[str, object]:
    """把签到计划分组投影成字段字典，用于镜像比较与冷态构造。"""

    return {name: getattr(fields, name) for name in SIGN_FIELD_NAMES}


def is_default_sign_fields(fields: SignFields) -> bool:
    """签到计划是否仍全部为默认值；用于判断工具配置是否需要从镜像播种。"""

    defaults = SignFields()
    return all(
        getattr(fields, name) == getattr(defaults, name) for name in SIGN_FIELD_NAMES
    )


class HandoffFields(ConfigGroup):
    """从旧宿主接管时的一次性交接状态。

    这些标记只用于避免重复搬运，不属于用户可编辑的业务设置；隐藏处理，
    但仍随插件配置持久化，停用再启用不会重新覆盖用户已经做过的选择。
    """

    _normalize_keys = model_validator(mode="before")(classmethod(legacy_fields))

    switches_applied: Annotated[
        bool,
        legacy(group="Handoff", name="switches_applied"),
        legacy(group="Handoff", name="SwitchesApplied"),
    ] = Field(
        default=False,
        description="旧宿主签到与通知开关是否已交接",
    )


class SignFlowConfig(PluginConfig):
    """SignFlow 核心插件的持久化配置。"""

    _normalize_keys = model_validator(mode="before")(classmethod(legacy_fields))

    # 便笺缓存由 signflow-notes 持有，有效期属于内部策略；设置页不再展示
    # 「社区数据缓存」分组，默认 240 秒，由门面转交给便笺插件。
    cache: Annotated[CacheFields, ui(visibility=UiVisibility.HIDE)] = Field(
        default_factory=CacheFields,
        description="日常便签缓存策略",
    )
    # 签到计划的编辑真源是工具配置的 `sign` 分组（工具页表单与工作台共同
    # 读写，走宿主保存队列）；这一分组只作停用清空工具配置后的恢复镜像，
    # 由插件在 `pre_disable` 与运行期同步时写回，因此不在插件设置页展示。
    sign: Annotated[SignFields, ui(visibility=UiVisibility.HIDE)] = Field(
        default_factory=SignFields,
        description="每日签到调度",
    )
    handoff: Annotated[HandoffFields, ui(visibility=UiVisibility.HIDE)] = Field(
        default_factory=HandoffFields,
        description="旧宿主配置接管状态",
    )
