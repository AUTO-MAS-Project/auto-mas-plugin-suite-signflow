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

"""User-visible messages shared by the workbench, API and scheduled notifications."""


def text(key: str, fallback: str, **params: object) -> str:
    """Translate at render time through the host; use Chinese before its catalog is ready."""
    try:
        from auto_mas_core.host.core import I18n

        value = I18n.plugin_text("signflow", key)
    except Exception:
        value = ""
    if not value or value == f"plugins.signflow.{key}":
        value = fallback
    if params:
        try:
            value = value.format(**params)
        except (KeyError, IndexError, ValueError):
            return fallback.format(**params)
    return value
