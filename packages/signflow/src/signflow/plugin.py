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

"""SignFlow 核心插件实例。"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from types import SimpleNamespace

from auto_mas_core import ToolDecl, ToolPlugin, config_manager, plugin_route
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

from .accounts import CommunityFacade
from .api import require_host_ui
from .api import router as community_router
from .config import SignFlowConfig
from .reports import ReportStore
from .schedule import SignScheduler, fallback_after_sign
from .sign import SignFacade
from .tool import SignFlowTool, SnapshotFields, local_today

# 快照同步失败或工具配置尚未创建时的重试间隔（秒），连续失败按倍数退避到此上限。
# 宿主在 on_enable 之后才通过 system_enable 创建 ToolEntry，首次启用时会短暂重试。
_SNAPSHOT_RETRY_SECONDS = 2.0
_SNAPSHOT_RETRY_MAX_SECONDS = 30.0


class SignSettingsIn(BaseModel):
    """工作台保存签到设置时的请求体，字段名与面板 JSON 一致。"""

    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool
    time: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    fallback_enabled: StrictBool = Field(alias="fallbackEnabled")
    fallback_time: str = Field(
        alias="fallbackTime", pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
    )


def _settings_error_message(error: ValidationError) -> str:
    """把 Pydantic 校验错误翻成面板可直接展示的中文提示。"""

    problems: list[str] = []
    for item in error.errors():
        location = item.get("loc") or ("",)
        field = str(location[-1])
        kind = str(item.get("type", ""))
        if kind == "extra_forbidden":
            problems.append(f"包含未知设置项 {field}")
        elif kind == "missing":
            problems.append(f"缺少设置项 {field}")
        elif field == "time":
            problems.append("签到时间需为 HH:MM")
        elif field == "fallbackTime":
            problems.append("兜底时间需为 HH:MM")
        elif field in {"enabled", "fallbackEnabled"}:
            problems.append(f"{field} 需为布尔值")
        else:
            problems.append(f"{field or '设置内容'} 格式不正确")
    unique = list(dict.fromkeys(problems))
    return "签到设置不合法：" + "；".join(unique or ["请检查提交内容"])


def _display_time(value: str) -> str:
    """把报告里的 ISO 时间压成工作台展示用的 `YYYY-MM-DD HH:MM`。"""

    return value.replace("T", " ")[:16]


def _is_retryable_failure(item: dict[str, object]) -> bool:
    """这条结果是否属于可自动重试的失败；待验证、跳过与可选阶段不算。"""

    if bool(item.get("_optional")):
        # 米游币等可选阶段失败不阻塞必做签到，也不应单独触发兜底重跑。
        return False
    status = str(item.get("status") or "").strip()
    return status not in {"成功", "已签到", "跳过", "待验证"}


def _report_counts(results: object) -> tuple[int, int, int, int, int]:
    """统计最近一轮成功、已签到、跳过、待验证与失败项数；未知状态归失败。"""

    counts = {"成功": 0, "已签到": 0, "跳过": 0, "待验证": 0, "失败": 0}
    if isinstance(results, list):
        for item in results:
            status = str(item.get("status", "")) if isinstance(item, dict) else ""
            if status in counts:
                counts[status] += 1
            else:
                counts["失败"] += 1
    return (
        counts["成功"],
        counts["已签到"],
        counts["跳过"],
        counts["待验证"],
        counts["失败"],
    )


class Plugin(ToolPlugin):
    """游戏社区核心插件。

    核心插件承担签到主功能：账号、凭据与平台协议门面，签到编排也在这里。
    便笺采集在 `signflow-notes` 附属插件，本插件不再转发宿主便笺实现。

    插件以工具插件身份接入宿主：工具箱里一个 SignFlow 页签（页签标题带状态
    TAG），所有社区信息与操作都收进工具页的单页工作台，不再提供插件设置页
    或独立的整页界面。长期签到计划仍存插件配置，工具配置只放状态快照与
    立即签到触发器，停用插件清空工具配置时不会丢掉用户的计划。
    """

    config_class = SignFlowConfig
    tool_type_key = "signflow"
    decl = ToolDecl(tool_class=SignFlowTool)

    # 附属插件不自己开 HTTP 端点：宿主只认插件自有前缀，前端也只需要记住
    # 一个 /api/plugin/signflow。便笺等查询能力由本插件代发，插件被停用时
    # 仍能返回一条用户看得懂的失败原因。
    api_router = APIRouter()
    api_router.include_router(community_router)

    # 附属插件（便笺 / 抽卡 / Token）以服务名依赖本插件，未启用时无法启用。
    # 一个能力一个服务名：附属插件只声明自己真正要用的那一个，接口面越小越不容易被误用。
    provides_services = {
        "signflow.community": "community",
        "signflow.sign": "run_sign_in",
    }

    def __init__(self, config=None, record=None):
        """初始化核心插件，预先持有唯一的账号门面与签到门面实例。"""

        super().__init__(config=config, record=record)
        self._snapshot_event = asyncio.Event()
        self._snapshot_task: asyncio.Task[None] | None = None
        self._facade = CommunityFacade(
            self._note_cache_ttl,
            # 账号与凭据的每次写入都合并触发一次工具页快照更新。
            on_change=self._request_snapshot_sync,
        )
        self._sign = SignFacade(
            self._facade,
            # 设置页已移除「签到米游币」开关，米游币签到固定启用。
            coin_enabled=lambda: True,
        )
        self._reports = ReportStore()
        self._scheduler = SignScheduler(self)
        # 同一插件的签到轮次（手动/定时/启动/兜底）串行执行，且报告合并与读取
        # 都在锁内完成：兜底等锁后必须看到手动轮的最新结果，未被本轮请求的
        # 账号/平台也不能被整表覆盖。
        self._run_lock = asyncio.Lock()

    def sign_settings(self) -> SimpleNamespace:
        """返回签到调度设置；无配置时视为关闭，避免测试或预览环境自动跑签到。"""

        settings = getattr(self.config, "Sign", None)
        if settings is None:
            return SimpleNamespace(
                enabled=False,
                time="08:00",
                notify=False,
                run_on_startup=False,
                fallback_enabled=False,
                fallback_time="22:00",
            )
        fallback_time = str(getattr(settings, "FallbackTime", "22:00"))
        fallback_enabled = bool(getattr(settings, "FallbackEnabled", True))
        if not fallback_after_sign(settings.Time, fallback_time):
            # 旧配置或手工改坏的组合（兜底不晚于主签到）按关闭处理，
            # 与调度器保持一致；工作台读取到的也是这个有效值。
            fallback_enabled = False
        return SimpleNamespace(
            enabled=settings.Enabled,
            time=settings.Time,
            notify=settings.Notify,
            run_on_startup=bool(getattr(settings, "RunOnStartup", True)),
            fallback_enabled=fallback_enabled,
            fallback_time=fallback_time,
        )

    def _note_cache_ttl(self) -> float:
        """读取便笺缓存有效期（秒），未配置时默认 240 秒。

        便笺缓存由 `signflow-notes` 持有，缓存策略属于内部配置；设置页已
        移除该项，核心仍按配置值经门面转交，保证旧配置可兼容读取。
        """

        cache = getattr(self.config, "Cache", None)
        return float(getattr(cache, "ActivityTtlSeconds", 240))

    def community(self) -> CommunityFacade:
        """返回社区账号与凭据门面，供附属插件取用。

        门面是无状态只读投影，每次调用返回同一实例，避免附属插件各自
        复制一份账号字段清单。
        """

        return self._facade

    def _today_report_results(self) -> list[dict[str, object]]:
        """只取今天的最近一轮结果；报告缺失或过期时返回空列表。"""

        report = self._load_report()
        if not isinstance(report, dict):
            return []
        finished = str(report.get("finished_at") or "")
        if not finished.startswith(local_today()):
            return []
        results = report.get("results")
        if not isinstance(results, list):
            return []
        return [item for item in results if isinstance(item, dict)]

    def _save_round_results(self, results: list[dict[str, object]]) -> None:
        """把本轮结果与本日已有报告按账号/平台合并后落盘。

        普通自动轮可能只请求新增账号或补跑账号；未在本次请求里的账号/平台沿用
        本日较早一轮结果，避免整表替换把其它账号的记录冲掉。同一账号同一平台
        在本轮有结果时，用本轮结果替换旧结果。
        """

        latest = self._load_report()
        merged = list(results)
        if isinstance(latest, dict):
            finished = str(latest.get("finished_at") or "")
            old = latest.get("results")
            if finished.startswith(local_today()) and isinstance(old, list):

                def _key(item: dict[str, object]) -> tuple[str, str]:
                    uid = str(item.get("account_uid") or "")
                    platform = str(item.get("platform") or "")
                    if platform:
                        return (uid, platform)
                    return ("", str(item.get("account") or ""))

                current_keys = {
                    _key(item) for item in results if isinstance(item, dict)
                }
                kept = [
                    item
                    for item in old
                    if isinstance(item, dict) and _key(item) not in current_keys
                ]
                merged = kept + merged
        self._reports.save(merged)

    def _fallback_plan(
        self,
    ) -> tuple[bool, set[str], dict[str, set[str]]]:
        """计算兜底是否需要补跑、补跑哪些账号、跳过哪些平台。

        成功以 `last_signed_on` 为准；今天尝试过但失败的账号，只有在最近一轮
        存在可重试的必做失败时才补跑。仅「待验证」（需人工处理）、「跳过」（没有
        可签角色）或只有可选阶段失败的账号不自动重试，也不会因为其它账号失败被
        捎带重跑。需要补跑的账号里，已经完成的平台或仅剩人工处理项的平台会跳过，
        存在可重试失败的平台照常重试（同一平台的可选待验证项由既有熔断机制避免
        重复请求）。
        """

        facade = getattr(self, "_facade", None)
        if facade is None:
            # 测试或预览环境没有账号门面时按「需要补跑」处理，宁可多跑一轮。
            return True, set(), {}
        today = local_today()
        unsigned = [
            item
            for item in facade.accounts()
            if bool(getattr(item, "enabled", False))
            and getattr(item, "last_signed_on", "") != today
        ]
        if not unsigned:
            return False, set(), {}
        results = self._today_report_results()
        need = False
        retry_accounts: set[str] = set()
        skip: dict[str, set[str]] = {}
        for item in unsigned:
            uid = str(getattr(item, "uid", ""))
            mine = [
                result
                for result in results
                if str(result.get("account_uid") or "") == uid
            ]
            if not mine:
                # 今天还没尝试过（或没有报告）：兜底照常补跑。
                need = True
                retry_accounts.add(uid)
                continue
            retry_platforms = {
                str(result.get("platform") or "")
                for result in mine
                if _is_retryable_failure(result)
            }
            retry_platforms.discard("")
            if not retry_platforms:
                continue
            need = True
            retry_accounts.add(uid)
            report_platforms = {
                str(result.get("platform") or "")
                for result in mine
                if str(result.get("platform") or "")
            }
            skipped = report_platforms - retry_platforms
            if skipped:
                skip[uid] = skipped
        return need, retry_accounts, skip

    def has_unsigned_today(self) -> bool:
        """当天是否还有需要兜底补跑的启用账号。"""

        return self._fallback_plan()[0]

    async def run_sign_in(
        self,
        force: bool = False,
        *,
        wait: bool = False,
        retry_failed: bool = False,
    ) -> list[dict[str, object]]:
        """执行一轮社区签到。

        本插件持有账号与签到编排，页面、调度与外部调用都经这个方法触发；
        结果列表由调用方决定落盘与展示形式。`wait` 只给定时触发用：排队等
        手头那轮跑完，而不是把当天这次机会直接让掉。`retry_failed` 只给兜底
        补跑使用：忽略今日已尝试标记，跳过已完成或仅剩人工处理的平台，只重跑
        存在可重试必做失败的账号。

        同一插件的签到轮次由 `_run_lock` 串行化；兜底在拿到锁后才重新计算补跑
        计划并读取最新日报，期间手动轮已完成时直接静默结束，不再用旧日报覆盖
        新结果，也不发送重复通知。
        """

        from auto_mas_core.host.core import ChangeGate

        run_lock = getattr(self, "_run_lock", None)
        if run_lock is None:
            run_lock = asyncio.Lock()
            self._run_lock = run_lock

        async def _execute() -> list[dict[str, object]]:
            if wait:
                await run_lock.acquire()
            else:
                if run_lock.locked():
                    raise ValueError("游戏社区签到正在执行，请稍后重试")
                await run_lock.acquire()
            try:
                sign_kwargs: dict[str, object] = {}
                if retry_failed and not force:
                    _, retry_accounts, skip_platforms = self._fallback_plan()
                    if not retry_accounts:
                        # 等锁期间当天签到已被手动轮完成：本轮不请求、不写报告、
                        # 不触发通知，保留最新成功结果。
                        return []
                    previous_results = self._today_report_results()
                    sign_kwargs = {
                        "retry_failed": True,
                        "retry_accounts": retry_accounts,
                        "skip_platforms": skip_platforms,
                        "previous_results": previous_results,
                    }
                results = await self._sign.run(force=force, wait=wait, **sign_kwargs)
                if results:
                    self._save_round_results(results)
                # 结果落盘后再同步快照，TAG 与最近签到摘要才会带上这一轮。
                if not await self._sync_tool_snapshot():
                    self._request_snapshot_sync()
                return results
            finally:
                run_lock.release()

        # 旧宿主 SDK 还没有插件工作准入时保持原行为，避免配套升级顺序让签到
        # 整体不可用；配套宿主提供后，只登记这一轮实际签到（含排队等锁），
        # 不把常驻调度循环算作工作，宿主排空时据此等待这一轮结束。
        plugin_operation = getattr(ChangeGate, "plugin_operation", None)
        if plugin_operation is None:
            return await _execute()
        async with plugin_operation():
            return await _execute()

    async def on_enable(self) -> None:
        """插件启用时把宿主账号与签到开关搬进来。

        账号只搬一次：迁完落 `.migrated` 标记，用户之后在插件里增删账号不会
        被旧配置覆盖。签到/通知/启动开关也只在首次接管时继承宿主旧值，避免
        用户原来关掉的自动签到被重新打开，或宿主与插件同时各跑一条签到链。
        """

        from .handoff import apply_host_handoff
        from .migrate import migrate_host_accounts

        await super().on_enable()

        if await apply_host_handoff(self):
            from auto_mas_core.host.utils import get_logger

            get_logger("游戏社区").info("已从宿主配置接管签到与通知开关")

        count = migrate_host_accounts(self._facade.store)
        if count:
            from auto_mas_core.host.utils import get_logger

            get_logger("游戏社区").info(f"已从宿主配置迁移 {count} 个社区账号")
        self._scheduler.start()
        if self._snapshot_task is None or self._snapshot_task.done():
            self._snapshot_task = asyncio.get_running_loop().create_task(
                self._snapshot_loop(), name="signflow-tool-snapshot"
            )
        self._request_snapshot_sync()

    async def on_disable(self) -> None:
        """停用、卸载与拆卸都先停掉后台任务，再交给宿主收尾。"""

        await self._stop_snapshot_worker()
        await self._scheduler.stop()
        await super().on_disable()

    async def on_unload(self) -> None:
        """卸载前同样收掉后台任务，避免宿主进程里留下孤儿任务。"""

        await self._stop_snapshot_worker()
        await self._scheduler.stop()
        await super().on_unload()

    async def on_teardown(self) -> None:
        """拆卸前兜底取消后台任务；重复调用是幂等的。"""

        await self._stop_snapshot_worker()
        await self._scheduler.stop()
        await super().on_teardown()

    async def on_fail_cleanup(self, during, lifecycle_context, exc) -> None:
        """启用/停用中途失败时收掉已启动的调度与快照任务，避免孤儿循环继续签到。"""

        await self._stop_snapshot_worker()
        await self._scheduler.stop()

    # ── 工具页（TAG 页）快照 ────────────────────────────────────────────

    def _tool_entry(self) -> SignFlowTool | None:
        """取当前启用的 SignFlow 工具配置实例；首次启用时可能尚未创建。"""

        for item in self.instances():
            if isinstance(item, SignFlowTool):
                return item
        return None

    def _request_snapshot_sync(self) -> None:
        """合并请求一次后台快照同步；没有事件对象时（测试替身）静默跳过。"""

        event = getattr(self, "_snapshot_event", None)
        if event is not None:
            event.set()

    async def _stop_snapshot_worker(self) -> None:
        """取消并等待快照后台任务结束；生命周期钩子重复调用时保持幂等。"""

        task = self._snapshot_task
        self._snapshot_task = None
        if task is None or task.done():
            return
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

    async def _snapshot_loop(self) -> None:
        """等待合并后的同步请求；工具配置未创建或写入失败时退避重试到成功。"""

        from auto_mas_core.host.utils import get_logger

        failures = 0
        while True:
            await self._snapshot_event.wait()
            self._snapshot_event.clear()
            # 账号保存与签到落盘可能连着触发多次，合并成一次写入，避免重复通知前端。
            await asyncio.sleep(0.12)
            self._snapshot_event.clear()
            while True:
                try:
                    synced = await self._sync_tool_snapshot()
                except asyncio.CancelledError:
                    raise
                except Exception as error:  # noqa: BLE001 - 同步失败不能让循环退出
                    synced = False
                    get_logger("游戏社区").opt(exception=True).warning(
                        f"同步工具页签到状态异常：{error}"
                    )
                if synced:
                    failures = 0
                    break
                failures += 1
                # 首次启用时 ToolEntry 在 on_enable 之后才创建；写入失败也按退避继续重试，
                # 避免一次超时后 TAG 长期停在旧状态。新的同步请求会提前唤醒。
                delay = min(
                    _SNAPSHOT_RETRY_SECONDS * (2 ** min(failures - 1, 4)),
                    _SNAPSHOT_RETRY_MAX_SECONDS,
                )
                try:
                    await asyncio.wait_for(self._snapshot_event.wait(), timeout=delay)
                    self._snapshot_event.clear()
                except asyncio.TimeoutError:
                    pass

    def _load_report(self) -> dict[str, object] | None:
        """安全读取最近一轮签到报告，供快照取时间与分档统计。"""

        reports = getattr(self, "_reports", None)
        load = getattr(reports, "load", None)
        if not callable(load):
            return None
        try:
            report = load()
        except Exception:
            return None
        return report if isinstance(report, dict) else None

    def _snapshot_values(self) -> dict[str, object] | None:
        """按当前账号、签到设置与最近报告计算快照字段。"""

        facade = getattr(self, "_facade", None)
        if facade is None:
            return None
        accounts = facade.accounts()
        settings = self.sign_settings()
        today = local_today()
        enabled = [item for item in accounts if item.enabled]
        values: dict[str, object] = {
            "Date": today,
            "Time": settings.time,
            "AutoSign": bool(settings.enabled),
            "FallbackEnabled": bool(getattr(settings, "fallback_enabled", True)),
            "FallbackTime": str(getattr(settings, "fallback_time", "22:00")),
            "Accounts": len(accounts),
            "EnabledAccounts": len(enabled),
            "SignedToday": sum(1 for item in enabled if item.last_signed_on == today),
            "LastRun": "",
            "LastDate": "",
            "LastStatus": "",
            "LastFailed": 0,
            "LastPending": 0,
        }
        report = self._load_report()
        if report is not None:
            finished_at = str(report.get("finished_at") or "")
            values["LastRun"] = _display_time(finished_at)
            values["LastDate"] = finished_at[:10]
            successful, already, skipped, pending, failed = _report_counts(
                report.get("results")
            )
            values["LastFailed"] = failed
            values["LastPending"] = pending
            parts = [
                f"{label} {count}"
                for label, count in (
                    ("成功", successful),
                    ("已签到", already),
                    ("跳过", skipped),
                    ("待验证", pending),
                    ("失败", failed),
                )
                if count
            ]
            values["LastStatus"] = "，".join(parts)
        return values

    async def _sync_tool_snapshot(self) -> bool:
        """把最新快照写入工具配置；无工具配置实例或写入失败时返回 False。

        快照在配置事务内重新计算，避免事务外读到的旧账号/旧报告覆盖刚写入的新状态。
        工具配置被宿主锁定时不写入，由后续变更事件再刷新。
        """

        try:
            entry = self._tool_entry()
            if entry is None:
                return False
            if getattr(entry, "is_locked", False):
                # 锁定期间不能写入，但也不能当作已同步：返回 False 让后台快照
                # 循环保留退避重试，解锁后把旧 TAG 补上。
                return False
            async with config_manager.transaction():
                values = self._snapshot_values()
                if values is None:
                    return False
                if entry.Snapshot.model_dump() == values:
                    return True
                cold = SignFlowTool(Snapshot=SnapshotFields(**values))
                await entry.update(cold, check_visibility=False)
        except Exception as error:
            from auto_mas_core.host.utils import get_logger

            get_logger("游戏社区").opt(exception=True).warning(
                f"同步工具页签到状态失败：{error}"
            )
            return False
        return True

    # ── 工作台签到设置接口 ────────────────────────────────────────────────

    def _require_config(self) -> SignFlowConfig:
        """取已激活的插件配置；未注入时返回可读错误，避免写坏宿主配置。"""

        config = getattr(self, "config", None)
        if not isinstance(config, SignFlowConfig):
            raise HTTPException(status_code=503, detail="SignFlow 插件配置尚未就绪")
        return config

    def _sign_settings_payload(self) -> dict[str, object]:
        """把持久化签到设置投影成工作台使用的 camelCase 结构。"""

        settings = self._require_config().Sign
        fallback_time = str(getattr(settings, "FallbackTime", "22:00"))
        fallback_enabled = bool(getattr(settings, "FallbackEnabled", True))
        if not fallback_after_sign(settings.Time, fallback_time):
            fallback_enabled = False
        return {
            "enabled": bool(settings.Enabled),
            "time": str(settings.Time),
            "fallbackEnabled": fallback_enabled,
            "fallbackTime": fallback_time,
        }

    @plugin_route("/settings", methods=["GET"], local_tool=True)
    async def get_sign_settings(self, request: Request) -> dict[str, object]:
        """读取工作台签到设置。"""

        require_host_ui(request)
        return {
            "code": 200,
            "status": "success",
            "message": "",
            "data": self._sign_settings_payload(),
        }

    @plugin_route("/settings", methods=["POST"], local_tool=True)
    async def update_sign_settings(self, request: Request) -> dict[str, object]:
        """保存工作台签到设置到插件配置，并刷新调度与工具页 TAG。"""

        require_host_ui(request)
        config = self._require_config()
        if getattr(config, "is_locked", False):
            raise HTTPException(status_code=409, detail="签到设置已锁定，暂时无法修改")
        try:
            raw = await request.json()
        except ValueError as error:
            raise HTTPException(
                status_code=400, detail="签到设置不是有效的 JSON"
            ) from error
        try:
            payload = SignSettingsIn.model_validate(raw)
        except ValidationError as error:
            raise HTTPException(
                status_code=400, detail=_settings_error_message(error)
            ) from error
        if payload.fallback_enabled and payload.fallback_time <= payload.time:
            raise HTTPException(status_code=400, detail="兜底时间需晚于签到时间")
        cold = SignFlowConfig.model_validate(
            {
                "Sign": {
                    "Enabled": payload.enabled,
                    "Time": payload.time,
                    "FallbackEnabled": payload.fallback_enabled,
                    "FallbackTime": payload.fallback_time,
                }
            }
        )
        try:
            async with config_manager.transaction():
                await config.update(cold, check_visibility=False)
        except ValueError as error:
            # 校验与写入之间配置被锁住时按冲突处理，不能把内部异常兜成 500。
            if "锁定" in str(error):
                raise HTTPException(
                    status_code=409, detail="签到设置已锁定，暂时无法修改"
                ) from error
            raise
        # 新的时间/启停立即生效：叫醒调度循环重算下一次触发时间。
        scheduler = getattr(self, "_scheduler", None)
        notify = getattr(scheduler, "notify_settings_changed", None)
        if callable(notify):
            notify()
        if not await self._sync_tool_snapshot():
            self._request_snapshot_sync()
        return {
            "code": 200,
            "status": "success",
            "message": "签到设置已保存",
            "data": self._sign_settings_payload(),
        }
