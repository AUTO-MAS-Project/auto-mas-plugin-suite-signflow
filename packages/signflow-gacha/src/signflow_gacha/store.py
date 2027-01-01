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
"""抽卡记录的本地存档。

一处存档一个 JSON 文件，落在宿主的 data 目录下，跟着用户的备份走，不混进
config：记录是纯数据，丢一份不如换一份，配置坏了却会让整个插件起不来。

多游戏共用这一个文件，靠每条记录自己的 `game` 字段区分，不按游戏拆文件：
拆开之后「全部游戏」视图要读好几个文件，跨游戏的条数与时间线还得在编排层
重新合流，而合并的代价只是一次 `item.game == game` 的过滤。

写入走宿主的 `write_file()`（同目录 .tmp + fsync + 原子替换），所以断电或
进程被杀时留下的是旧存档而不是半个 JSON。合并时按 `record_key` 覆盖去重，
同一抽卡记录重复读取多少次都只留一条。
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path

from auto_mas_core.utils import UTC8, get_logger
from pydantic import ValidationError

from .models import GachaRecord

__all__ = ["MAX_RECORDS", "GachaStore", "record_key"]

logger = get_logger("抽卡记录")

# 单账号抽卡记录上限。比这个数更大的存档先导出再分文件，插件不替用户
# 决定要丢掉哪些记录。
MAX_RECORDS = 200_000

STORE_VERSION = 1

# 版本迁移器：键是「读到的版本」，值把该版本的 payload 升到下一版。
# 目前只有 v1，还没有迁移器；将来加版本时在这里补一条，旧档就能原地升级，
# 不用让用户删档重来。
_MIGRATIONS: dict[int, Callable[[dict[str, object]], dict[str, object]]] = {}


def _upgrade(payload: dict[str, object]) -> dict[str, object]:
    """把旧档升到当前版本；比当前新时明确拒绝，避免写回抹掉新字段。"""

    raw_version = payload.get("version")
    version = raw_version if isinstance(raw_version, int) and raw_version >= 1 else 1
    if version > STORE_VERSION:
        raise ValueError(
            f"抽卡记录存档来自更新版本（v{version}），"
            f"当前插件只支持 v{STORE_VERSION}，请升级插件后再试"
        )
    while version < STORE_VERSION:
        migrate = _MIGRATIONS.get(version)
        if migrate is None:
            # 没有迁移器时按当前模型尽力读取：能认的记录照常出现，
            # 认不出的由 load() 逐条跳过并留备份，不因为版本号卡死。
            break
        payload = migrate(payload)
        version += 1
    return payload


def record_key(item: GachaRecord) -> tuple[str, str, str, str]:
    """记录的唯一性判据：同游戏、同 UID、同卡池、同记录编号。"""

    return item.game, item.playerUid, item.poolType, item.id


def _sort_key(item: GachaRecord) -> tuple[str, int, str]:
    """按时间倒序；同一秒内短 id 在前，保证排序稳定可比。"""

    return item.time, len(item.id), item.id


class GachaStore:
    """抽卡记录存档；只做读、写、合并，不判断权限也不发请求。"""

    __slots__ = ("_path", "_skipped", "_needs_backup", "_backup_path")

    def __init__(self, path: Path | None = None) -> None:
        """允许显式指定存档路径，测试与将来的多存档共用一份实现。"""

        self._path = path
        # 上一次 load() 跳过的坏记录数，供 merge() 在覆盖前留备份。
        self._skipped = 0
        # 已存在但无法完整读取的原件：写回前必须确认备份可读，否则保留原件。
        self._needs_backup = False
        self._backup_path: Path | None = None

    @property
    def path(self) -> Path:
        """存档路径；未显式指定时取宿主 data 目录下的插件命名空间。

        宿主目前没有「插件专属数据目录」的约定，这里按 `data/signflow/`
        建一个命名空间，既不会和本体文件重名，用户备份时也能整目录带走。
        """

        if self._path is not None:
            return self._path

        from auto_mas_core.host.core import Config

        return Config.data_path / "signflow" / "gacha.json"

    def _backup(self) -> Path | None:
        """把当前存档另存一份，返回备份路径；备份失败时返回 None。

        坏记录不能安静丢掉：先留一份带时间戳的原件，用户还能手工捞回来。
        """

        if not self.path.exists():
            return None
        try:
            stamp = datetime.now(UTC8).strftime("%Y%m%d-%H%M%S-%f")
            target = self.path.with_name(f"{self.path.name}.broken-{stamp}")
            shutil.copy2(self.path, target)
            if not self._backup_matches_source(target):
                return None
        except OSError:
            return None
        return target

    def _backup_matches_source(self, backup: Path) -> bool:
        """确认备份实际存在、可读且内容与当前原件一致。"""

        try:
            if not backup.is_file() or not self.path.is_file():
                return False
            return backup.read_bytes() == self.path.read_bytes()
        except OSError:
            return False

    def _ensure_backup(self) -> Path | None:
        """确保写回前有可读的旧档备份；已有已验证备份无需重复复制。"""

        if self._backup_path is not None and self._backup_matches_source(
            self._backup_path
        ):
            return self._backup_path
        backup = self._backup()
        if backup is None or not self._backup_matches_source(backup):
            return None
        self._backup_path = backup
        return backup

    def load(self) -> list[GachaRecord]:
        """读取全部记录；单条坏记录跳过，存档不存在时返回空列表。

        以前任意一条记录不合约束就会让整份存档读写双死：查询 400、合并也
        400，用户除了删文件没有别的出路。现在按条容错，坏记录计入
        ``_skipped``，由下一次合并前备份原件，再写成干净的一份。
        """

        from auto_mas_core.host.utils import io as _io

        self._skipped = 0
        self._needs_backup = False
        self._backup_path = None
        if not self.path.exists():
            return []
        try:
            payload = _io.read_dict_file(self.path)
        except _io.ConfigCorruptedError:
            # 连 JSON 都解析不了：尽量先留备份后按空档展示；但写回前仍会
            # 重新确认备份可读，失败就拒绝覆盖原件。
            self._needs_backup = True
            backup = self._ensure_backup()
            logger.warning(
                f"抽卡记录存档无法解析，已备份到 {backup.name if backup else '（备份失败）'}，本次按空档读取"
            )
            return []
        try:
            payload = _upgrade(payload)
        except ValueError:
            # 来自更新版本的存档不能按老模型读，更不能写回覆盖：
            # 先留一份原件，再把明确原因交给调用方。
            self._backup()
            raise
        raw = payload.get("records")
        if not isinstance(raw, list):
            self._needs_backup = True
            logger.warning(
                "抽卡记录存档结构损坏：records 字段不是列表，下次写回前会先备份原件"
            )
            return []

        records: list[GachaRecord] = []
        for item in raw:
            try:
                records.append(GachaRecord.model_validate(item))
            except ValidationError:
                # 不回显条目内容：损坏的存档里可能混着上一次手工编辑留下的文本。
                self._skipped += 1
        if self._skipped:
            self._needs_backup = True
            logger.warning(
                f"抽卡记录存档有 {self._skipped} 条记录无法识别，已跳过；下次写回前会先备份原件"
            )
        # 兼容旧档中混合的 T/空格时间：模型加载时已规范为空格，读取时
        # 同步按规范时间倒序，查询页的保底距离才不会沿用旧排序。
        records.sort(key=_sort_key, reverse=True)
        return records

    def write(self, records: Iterable[GachaRecord]) -> None:
        """整份覆盖写入，调用方负责先合并好。"""

        from auto_mas_core.host.utils import io as _io

        _io.write_file(
            self.path,
            {
                "version": STORE_VERSION,
                "records": [item.model_dump() for item in records],
            },
        )

    def merge(self, incoming: Iterable[GachaRecord]) -> int:
        """把新记录并入存档，返回新增条数。

        读、合、写在一处同步完成；调用方在事件循环里要用
        ``asyncio.to_thread`` 跑它，别让全量反序列化卡住宿主的其它插件。
        """

        existing = {record_key(item): item for item in self.load()}
        if self._needs_backup:
            # 写回会把坏记录或损坏结构抹掉，覆盖前必须确认备份真实可读。
            backup = self._ensure_backup()
            if backup is None:
                raise ValueError(
                    "抽卡记录存档无法完整读取，原件备份失败，已拒绝写回以保留原存档"
                )
            logger.warning(f"抽卡记录存档写回前已备份到 {backup.name}")
            self._skipped = 0
            self._needs_backup = False
        before = len(existing)
        for item in incoming:
            existing[record_key(item)] = item
        if len(existing) > MAX_RECORDS:
            raise ValueError("记录超过 20 万条，请先导出备份后分开管理")

        self.write(sorted(existing.values(), key=_sort_key, reverse=True))
        return len(existing) - before
