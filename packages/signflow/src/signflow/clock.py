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

"""社区业务时钟：签到日、调度与报告统一使用 UTC+8。

游戏社区的每日刷新按北京时间计算；宿主所在时区可能不同，因此签到日期、
签到报告时间和调度器的「今天」都从这里取，避免主签到与兜底被算到两个业务日。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

UTC8 = timezone(timedelta(hours=8))


def local_now() -> datetime:
    """返回签到业务时区的当前时间（UTC+8）。"""

    return datetime.now(tz=UTC8)


def local_today() -> str:
    """返回签到业务时区的当天日期（YYYY-MM-DD）。"""

    return local_now().strftime("%Y-%m-%d")
