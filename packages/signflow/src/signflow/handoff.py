#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2024-2025 DLmaster361
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as published
#   by the Free Software Foundation, either version 3 of the License, or
#   (at your option) any later version.

#   SignFlow is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty of
#   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
#   GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with SignFlow. If not, see <https://www.gnu.org/licenses/>.

#   Contact: DLmaster_361@163.com

"""旧宿主签到开关与触发方式的交接。

账号迁移只解决“签到哪几个账号”；如果宿主原来的 `GameSign.Enabled` 或
`NotifyEnabled` 是关闭的，插件仍按自己的默认值启动，就会把用户明确关掉的
自动签到或通知重新打开。更糟的是宿主与插件同时各跑一条签到链，形成重复
请求和重复通知。

本模块只在第一次启用时搬一次：插件设置里已经改动过的字段保留用户选择，
其余字段沿用宿主旧值。搬完写 `Handoff.SwitchesApplied`，停用再启用不会
再把用户后来的选择覆盖回去。
"""

from __future__ import annotations

from typing import Any

from .config import SignFields

__all__ = ["apply_host_handoff", "host_handoff_payload"]


def _host_sign_settings(config: object | None) -> Any | None:
    """读取旧宿主的 `ToolsConfig.GameSign`；没有该节点时返回 `None`。"""

    if config is None:
        try:
            from auto_mas_core.host.core import Config

            config = Config
        except Exception:
            return None
    tools = getattr(config, "ToolsConfig", None)
    return getattr(tools, "GameSign", None)


def _host_value(host: object, *names: str, default: object) -> object:
    """按候选字段名读取宿主配置，兼容不同小版本的命名。"""

    for name in names:
        if hasattr(host, name):
            return getattr(host, name)
    return default


def host_handoff_payload(host: object, current: SignFields | None) -> dict[str, object]:
    """按宿主旧值与插件当前值生成一次性交接补丁。

    只搬用户尚未在插件里改过的字段：如果插件配置里某个值与默认值不同，
    说明用户已经在插件设置里做过选择，保留该选择。时间字段没有宿主对应项，
    永远不在这里改写。
    """

    defaults = SignFields()
    current = current if isinstance(current, SignFields) else defaults

    sign: dict[str, object] = {}
    if current.Enabled == defaults.Enabled:
        sign["Enabled"] = bool(_host_value(host, "Enabled", default=True))
    if current.Notify == defaults.Notify:
        sign["Notify"] = bool(
            _host_value(host, "NotifyEnabled", "Notify", default=True)
        )
    # RunOnStartup 的默认值在本版由关闭改为开启。旧配置只要显式保存过该字段，
    # 即使值恰好等于新默认（True）也算用户选择，不能被旧宿主的 False 覆盖。
    startup_explicit = "RunOnStartup" in getattr(current, "model_fields_set", set())
    if not startup_explicit and current.RunOnStartup == defaults.RunOnStartup:
        sign["RunOnStartup"] = bool(_host_value(host, "RunOnStartup", default=True))

    return {
        "Sign": sign,
        "Handoff": {"SwitchesApplied": True},
    }


async def apply_host_handoff(plugin: object, *, config: object | None = None) -> bool:
    """首次启用时把宿主签到开关接到插件配置；已交接或宿主无配置时不动。

    返回 `True` 表示本次写入了交接标记，供启用日志使用。
    """

    plugin_config = getattr(plugin, "config", None)
    if plugin_config is None:
        return False

    handoff = getattr(plugin_config, "Handoff", None)
    if handoff is not None and bool(getattr(handoff, "SwitchesApplied", False)):
        return False

    host = _host_sign_settings(config)
    if host is None:
        return False

    payload = host_handoff_payload(host, getattr(plugin_config, "Sign", None))
    try:
        await plugin_config.update(  # type: ignore[attr-defined]
            type(plugin_config).model_validate(payload),
            check_visibility=False,
        )
    except Exception:
        # 交接失败不能让插件启用失败，但也不能写标记：下次启用会再试。
        return False
    return True
