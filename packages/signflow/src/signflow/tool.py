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

"""工具页（TAG 页）入口：社区状态快照、TAG 与可回退的声明式操作。

宿主工具箱给每个工具插件一个页签，页签标题附带 `ToolEntry.compute_tag()` 的
结果。SignFlow 把社区概况写进工具配置的隐藏快照，TAG 与只读状态都只读这份
快照，不在读取时扫描账号文件、签到报告或启动签到任务；写快照由插件在账号、
签到与设置变化后主动完成。
"""

from __future__ import annotations

from typing import Annotated

from auto_mas_core import (
    ConfigGroup,
    TagItem,
    ToolEntry,
    Trigger,
    UiVisibility,
    Virtual,
    trigger,
    trigger_field,
    ui,
    virtual_field,
)
from pydantic import Field

from .clock import local_today

__all__ = [
    "ActionFields",
    "SignFlowTool",
    "SnapshotFields",
    "StatusFields",
    "local_today",
]


class SnapshotFields(ConfigGroup):
    """最近一次同步的社区状态快照（内部字段，不在工具页表单展示）。

    长期设置仍留在插件配置 `plugins/signflow.yaml`：停用插件会清空工具
    配置，重启用后再由插件写回一份最新快照，不会丢掉用户的签到计划。
    """

    Date: str = Field(default="", description="快照日期（YYYY-MM-DD）")
    Time: str = Field(default="08:00", description="每日签到时间（HH:MM）")
    AutoSign: bool = Field(default=True, description="是否启用每日自动签到")
    FallbackEnabled: bool = Field(default=True, description="是否启用兜底签到")
    FallbackTime: str = Field(default="22:00", description="兜底签到时间（HH:MM）")
    Accounts: int = Field(default=0, ge=0, description="社区账号总数")
    EnabledAccounts: int = Field(default=0, ge=0, description="启用中的社区账号数")
    SignedToday: int = Field(default=0, ge=0, description="今日已签到的启用账号数")
    LastRun: str = Field(default="", description="最近一轮签到完成时间")
    LastDate: str = Field(default="", description="最近一轮签到日期（YYYY-MM-DD）")
    LastStatus: str = Field(default="", description="最近一轮签到结果摘要")
    LastFailed: int = Field(default=0, ge=0, description="最近一轮失败项数")
    LastPending: int = Field(default=0, ge=0, description="最近一轮待验证项数")


class StatusFields(ConfigGroup):
    """工具页只读概况；自定义面板加载失败时回退表单也能看到当前状态。"""

    Summary: Virtual[str] = Field(default="", description="今日签到概况")
    Schedule: Virtual[str] = Field(default="", description="自动签到计划")
    LastRun: Virtual[str] = Field(default="", description="最近一轮签到结果")


class ActionFields(ConfigGroup):
    """工具页可执行操作；回退表单通过触发器按钮触发同一轮签到。"""

    RunSign: Trigger = trigger(
        timeout=1800,
        description="立即执行一轮社区签到",
    )


class SignFlowTool(ToolEntry):
    """SignFlow 在工具箱中暴露的配置与状态。"""

    Status: StatusFields = Field(
        default_factory=StatusFields,
        description="社区签到概况",
    )
    Actions: ActionFields = Field(
        default_factory=ActionFields,
        description="立即签到",
    )
    Snapshot: Annotated[SnapshotFields, ui(visibility=UiVisibility.HIDE)] = Field(
        default_factory=SnapshotFields,
        description="社区状态快照",
    )

    @virtual_field("ui.tag")
    def compute_tag(self) -> TagItem:
        """按快照生成页签 TAG；只读已有状态，不触发账号读取或签到任务。"""

        snapshot = self.Snapshot
        today = local_today()
        accounts = snapshot.Accounts
        enabled = snapshot.EnabledAccounts
        if accounts <= 0:
            return TagItem(text="未配置账号", color="default")
        if enabled <= 0:
            return TagItem(text="账号已停用", color="gray")
        signed = snapshot.SignedToday if snapshot.Date == today else 0
        # 最近一轮的失败与待验证优先于「今日已签到」：手动重签失败时账号可能
        # 早上已经签过一次，不能只显示绿色把这次异常盖掉。
        if snapshot.LastDate == today and snapshot.LastFailed > 0:
            return TagItem(text=f"签到异常 {snapshot.LastFailed}", color="red")
        if snapshot.LastDate == today and snapshot.LastPending > 0:
            return TagItem(text=f"待验证 {snapshot.LastPending}", color="orange")
        if signed >= enabled:
            return TagItem(text=f"已签到 {signed}/{enabled}", color="green")
        if not snapshot.AutoSign:
            return TagItem(text="自动签到已关闭", color="default")
        if signed > 0:
            return TagItem(text=f"已签到 {signed}/{enabled}", color="blue")
        return TagItem(text="今日待签到", color="blue")

    @virtual_field("Status.Summary")
    def compute_status_summary(self) -> str:
        """一句话说明当前签到进度。"""

        snapshot = self.Snapshot
        today = local_today()
        if snapshot.Accounts <= 0:
            return "尚未添加社区账号。"
        if snapshot.EnabledAccounts <= 0:
            return "所有社区账号均已停用。"
        signed = snapshot.SignedToday if snapshot.Date == today else 0
        summary = f"今日已签到 {signed}/{snapshot.EnabledAccounts} 个启用账号。"
        if snapshot.LastDate == today and snapshot.LastFailed > 0:
            summary += f"最近一轮有 {snapshot.LastFailed} 项失败。"
        elif snapshot.LastDate == today and snapshot.LastPending > 0:
            summary += f"最近一轮有 {snapshot.LastPending} 项待验证。"
        return summary

    @virtual_field("Status.Schedule")
    def compute_status_schedule(self) -> str:
        """说明自动签到计划，避免把「已关闭」误当成当天已签到。"""

        snapshot = self.Snapshot
        if not snapshot.AutoSign:
            return "自动签到已关闭。"
        summary = f"自动签到已启用，每天 {snapshot.Time} 执行。"
        if snapshot.FallbackEnabled and snapshot.FallbackTime > snapshot.Time:
            summary += f"兜底时间 {snapshot.FallbackTime}。"
        return summary

    @virtual_field("Status.LastRun")
    def compute_status_last_run(self) -> str:
        """展示最近一轮签到的时间与分档结果。"""

        snapshot = self.Snapshot
        if not snapshot.LastRun:
            return "尚未执行签到。"
        if snapshot.LastStatus:
            return f"{snapshot.LastRun}：{snapshot.LastStatus}"
        return snapshot.LastRun

    @trigger_field("Actions.RunSign")
    async def run_sign(self) -> None:
        """立即执行一轮社区签到；签到结束后由插件同步快照。"""

        from auto_mas_core import Plugin, PluginError

        try:
            sign_service = Plugin.services.require("signflow.sign")
        except PluginError as error:
            raise RuntimeError("SignFlow 核心插件尚未就绪，请稍后再试") from error
        await sign_service(force=True)
