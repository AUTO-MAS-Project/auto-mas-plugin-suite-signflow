#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2024-2025 DLmaster361
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as
#   published by the Free Software Foundation, either version 3 of
#   the License, or (at your option) any later version.

#   SignFlow is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty of
#   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
#   GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with SignFlow. If not, see <https://www.gnu.org/licenses/>.

#   Contact: DLmaster_361@163.com

"""最近一次签到结果的落盘，页面重开与重启后还能看到上一轮。"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

logger = logging.getLogger("signflow.reports")

# 与签到业务日一致：记录时间固定按 UTC+8 输出，工具页按同一天判断失败/待验证。
_UTC8 = timezone(timedelta(hours=8))


class ReportStore:
    """只保留最近一轮；文件损坏时按「没有记录」处理，不阻断签到。"""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        """延迟取宿主数据目录：测试可以注入临时路径，不依赖宿主 Config。"""

        if self._path is None:
            from auto_mas_core.host.core import Config

            self._path = Config.data_path / "signflow" / "last_sign.json"
        return self._path

    def load(self) -> dict[str, object] | None:
        """读取上一轮结果；不存在或读不懂都返回 None。"""

        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as error:
            logger.warning(f"签到结果文件无法读取（{self.path}）：{error}")
            return None
        if not isinstance(payload, dict) or not isinstance(
            payload.get("results"), list
        ):
            return None
        return payload

    def save(self, results: list[dict[str, object]]) -> dict[str, object]:
        """写入本轮结果，返回落盘内容供接口直接回传。"""

        payload: dict[str, object] = {
            "finished_at": datetime.now(tz=_UTC8).isoformat(timespec="seconds"),
            "results": results,
        }
        path = self.path
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".json.tmp")
            temp.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(temp, path)
        except OSError as error:
            logger.warning(f"签到结果写入失败（{path}）：{error}")
        return payload
