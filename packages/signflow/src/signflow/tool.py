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

"""工具页（TAG 页）入口：社区状态快照、TAG 与可回退的声明式操作。

宿主工具箱给每个工具插件一个页签，页签标题附带 `ToolEntry.compute_tag()` 的
结果。SignFlow 把社区概况写进工具配置的隐藏快照，TAG 与只读状态都只读这份
快照，不在读取时扫描账号文件、签到报告或启动签到任务；写快照由插件在账号、
签到与设置变化后主动完成。

签到计划（自动签到开关、每日签到时间与兜底设置）直接放在工具配置的 `Sign`
分组里：宿主工具页为它生成声明式表单，自定义工作台也通过 `panel.values`
读取、经宿主保存队列写回，插件只负责把这份设置同步给调度器与插件配置镜像。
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
from .config import SignFields

__all__ = [
    "ActionFields",
    "SignFlowTool",
    "SnapshotFields",
    "StatusFields",
    "local_today",
]


def _text(key: str, fallback: str, **params: object) -> str:
    """读取插件词表；宿主词表未就绪或缺少翻译时退回中文文案。

    TAG 与虚拟字段是同步只读投影，宿主在工具列表与工具页读取它们时不带
    HTTP 请求上下文之外的翻译参数，因此直接读当前请求语言快照。单元测试
    与纯插件环境没有宿主词表快照时返回完整键，此时用内置中文兜底，避免
    界面出现裸键。
    """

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
            return fallback
    return value


class SnapshotFields(ConfigGroup):
    """最近一次同步的社区状态快照（内部字段，不在工具页表单展示）。

    长期设置仍留在工具配置的 `Sign` 分组与插件配置 `plugins/signflow.yaml`
    镜像中：停用插件会清空工具配置，重启用后再由插件从镜像写回签到计划，
    不会丢掉用户的签到设置与签到计划。
    """

    Date: str = Field(default="", description="快照日期（YYYY-MM-DD）")
    Accounts: int = Field(default=0, ge=0, description="社区账号总数")
    EnabledAccounts: int = Field(default=0, ge=0, description="启用中的社区账号数")
    SignedToday: int = Field(default=0, ge=0, description="今日已签到的启用账号数")
    LastRun: str = Field(default="", description="今日签到报告完成时间")
    LastDate: str = Field(default="", description="今日签到报告日期（YYYY-MM-DD）")
    # 报告分档计数按机器可读的数字保存，展示文案在读取时按当前语言生成，
    # 避免把中文摘要固化进快照与工具配置。
    LastSuccessful: int = Field(default=0, ge=0, description="今日签到报告成功项数")
    LastAlready: int = Field(default=0, ge=0, description="今日签到报告已签到项数")
    LastSkipped: int = Field(default=0, ge=0, description="今日签到报告跳过项数")
    LastPending: int = Field(default=0, ge=0, description="今日签到报告待验证项数")
    LastFailed: int = Field(default=0, ge=0, description="今日签到报告失败项数")


class StatusFields(ConfigGroup):
    """工具页只读概况；自定义面板加载失败时回退表单也能看到当前状态。"""

    Summary: Virtual[str] = Field(default="", description="今日签到概况")
    Schedule: Virtual[str] = Field(default="", description="自动签到计划")
    LastRun: Virtual[str] = Field(default="", description="今日签到结果")


class ActionFields(ConfigGroup):
    """工具页可执行操作；回退表单通过触发器按钮触发同一轮签到。"""

    RunSign: Trigger = trigger(
        timeout=1800,
        description="立即执行一轮社区签到",
    )


class SignFlowTool(ToolEntry):
    """SignFlow 在工具箱中暴露的配置与状态。"""

    Sign: SignFields = Field(
        default_factory=SignFields,
        description="每日签到调度",
    )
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
            return TagItem(
                text=_text("tool.tag.noAccounts", "未配置账号"), color="default"
            )
        if enabled <= 0:
            return TagItem(text=_text("tool.tag.disabled", "账号已停用"), color="gray")
        signed = snapshot.SignedToday if snapshot.Date == today else 0
        # 最近一轮的失败与待验证优先于「今日已签到」：手动重签失败时账号可能
        # 早上已经签过一次，不能只显示绿色把这次异常盖掉。
        if snapshot.LastDate == today and snapshot.LastFailed > 0:
            return TagItem(
                text=_text(
                    "tool.tag.failed", "签到异常 {count}", count=snapshot.LastFailed
                ),
                color="red",
            )
        if snapshot.LastDate == today and snapshot.LastPending > 0:
            return TagItem(
                text=_text(
                    "tool.tag.pending", "待验证 {count}", count=snapshot.LastPending
                ),
                color="orange",
            )
        if signed >= enabled:
            return TagItem(
                text=_text(
                    "tool.tag.signed",
                    "已签到 {signed}/{enabled}",
                    signed=signed,
                    enabled=enabled,
                ),
                color="green",
            )
        if not self.Sign.Enabled:
            return TagItem(
                text=_text("tool.tag.autoOff", "自动签到已关闭"), color="default"
            )
        if signed > 0:
            return TagItem(
                text=_text(
                    "tool.tag.signed",
                    "已签到 {signed}/{enabled}",
                    signed=signed,
                    enabled=enabled,
                ),
                color="blue",
            )
        return TagItem(text=_text("tool.tag.todo", "今日待签到"), color="blue")

    @virtual_field("Status.Summary")
    def compute_status_summary(self) -> str:
        """一句话说明当前签到进度。"""

        snapshot = self.Snapshot
        today = local_today()
        if snapshot.Accounts <= 0:
            return _text("tool.status.noAccounts", "尚未添加社区账号。")
        if snapshot.EnabledAccounts <= 0:
            return _text("tool.status.allDisabled", "所有社区账号均已停用。")
        signed = snapshot.SignedToday if snapshot.Date == today else 0
        summary = _text(
            "tool.status.signedToday",
            "今日已签到 {signed}/{enabled} 个启用账号。",
            signed=signed,
            enabled=snapshot.EnabledAccounts,
        )
        if snapshot.LastDate == today:
            # 报告是当日按账号/平台合并后的结果，文案按「今日」表述；
            # 失败与待验证同时存在时两项都要列出，不能只显示失败。
            parts: list[str] = []
            if snapshot.LastFailed > 0:
                parts.append(
                    _text(
                        "tool.status.failedPart",
                        "{count} 项失败",
                        count=snapshot.LastFailed,
                    )
                )
            if snapshot.LastPending > 0:
                parts.append(
                    _text(
                        "tool.status.pendingPart",
                        "{count} 项待验证",
                        count=snapshot.LastPending,
                    )
                )
            if parts:
                summary += _text(
                    "tool.status.issues",
                    "今日有 {parts}。",
                    parts=_text("tool.status.listSeparator", "，").join(parts),
                )
        return summary

    @virtual_field("Status.Schedule")
    def compute_status_schedule(self) -> str:
        """说明自动签到计划，避免把「已关闭」误当成当天已签到。"""

        sign = self.Sign
        if not sign.Enabled:
            return _text("tool.status.autoOff", "自动签到已关闭。")
        summary = _text(
            "tool.status.autoOn",
            "自动签到已启用，每天 {time} 执行。",
            time=sign.Time,
        )
        if sign.FallbackEnabled and sign.FallbackTime > sign.Time:
            summary += _text(
                "tool.status.fallback",
                "兜底时间 {time}。",
                time=sign.FallbackTime,
            )
        return summary

    @virtual_field("Status.LastRun")
    def compute_status_last_run(self) -> str:
        """展示最近一轮签到的时间与分档结果。"""

        snapshot = self.Snapshot
        if not snapshot.LastRun:
            return _text("tool.status.neverRun", "尚未执行签到。")
        parts = [
            _text(key, fallback, count=count)
            for key, fallback, count in (
                (
                    "tool.status.countSuccess",
                    "成功 {count}",
                    snapshot.LastSuccessful,
                ),
                (
                    "tool.status.countAlready",
                    "已签到 {count}",
                    snapshot.LastAlready,
                ),
                ("tool.status.countSkipped", "跳过 {count}", snapshot.LastSkipped),
                (
                    "tool.status.countPending",
                    "待验证 {count}",
                    snapshot.LastPending,
                ),
                ("tool.status.countFailed", "失败 {count}", snapshot.LastFailed),
            )
            if count
        ]
        if not parts:
            return snapshot.LastRun
        return _text(
            "tool.status.lastRun",
            "{run}：{status}",
            run=snapshot.LastRun,
            status=_text("tool.status.listSeparator", "，").join(parts),
        )

    @trigger_field("Actions.RunSign")
    async def run_sign(self) -> None:
        """立即执行一轮社区签到；签到结束后由插件同步快照。"""

        from auto_mas_core import Plugin, PluginError

        try:
            sign_service = Plugin.services.require("signflow.sign")
        except PluginError as error:
            raise RuntimeError(
                _text("tool.status.notReady", "SignFlow 核心插件尚未就绪，请稍后再试")
            ) from error
        await sign_service(force=True)
