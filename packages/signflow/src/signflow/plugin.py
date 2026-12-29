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

from auto_mas_core import ToolDecl, ToolPlugin, config_manager

from .accounts import CommunityFacade
from .api import SignFlowRoutes, SignInBusy
from .arknights import ArknightsService
from .config import (
    SignFields,
    SignFlowConfig,
    is_default_sign_fields,
    sign_fields_values,
)
from .messages import text as _text
from .reports import ReportStore
from .schedule import SignScheduler, fallback_after_sign
from .sign import SignFacade
from .tool import SignFlowTool, SnapshotFields, local_today

# 快照同步失败或工具配置尚未创建时的重试间隔（秒），连续失败按倍数退避到此上限。
# 宿主在 on_enable 之后才通过 system_enable 创建 ToolEntry，首次启用时会短暂重试。
_SNAPSHOT_RETRY_SECONDS = 2.0
_SNAPSHOT_RETRY_MAX_SECONDS = 30.0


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


class Plugin(SignFlowRoutes, ToolPlugin):
    """游戏社区核心插件。

    核心插件承担签到主功能：账号、凭据与平台协议门面，签到编排也在这里。
    便笺采集在 `signflow-notes` 附属插件，本插件不再转发宿主便笺实现。

    插件以工具插件身份接入宿主：工具箱里一个 SignFlow 页签（页签标题带状态
    TAG），所有社区信息与操作都收进工具页的单页工作台，不提供插件设置页或
    独立的整页界面。签到计划（自动签到开关、签到时间与兜底设置）放在工具
    配置的 `sign` 分组，由宿主工具页表单与工作台共同读写；插件配置里的
    `sign` 分组只作停用清空工具配置时的恢复镜像。工具页写接口由
    `SignFlowRoutes` 以 `@plugin_route(..., local_tool=True)` 声明，统一
    经受宿主网关校验，不再自建动态路由。
    """

    config_class = SignFlowConfig
    tool_type_key = "signflow"
    decl = ToolDecl(tool_class=SignFlowTool)

    # 附属插件（便笺 / 抽卡 / Token）以服务名依赖本插件，未启用时无法启用。
    # 一个能力一个服务名：附属插件只声明自己真正要用的那一个，接口面越小越不容易被误用。
    provides_services = {
        "signflow.community": "community",
        "signflow.community.writable": "write_lock_reason",
        "signflow.skland.roles": "skland_roles",
        "signflow.skland.progression": "skland_progression",
        "signflow.sign": "run_sign_in",
    }

    # 工具页路由按需取用附属插件能力；这些插件都是可选安装，缺失时路由返回
    # 可读的失败原因而不影响核心签到与工作台其他页签。声明为 wants 后宿主
    # 能登记降级原因，也满足跨插件服务必须在 requires/wants 声明的约定。
    wants = (
        "signflow.notes",
        "signflow.gacha",
        "signflow.gacha.fetch",
        "signflow.gacha.games",
        "signflow.cookie",
        "signflow.cookie.fields",
        "signflow.token",
        "signflow.token.refresh",
        "signflow.token.capabilities",
        "signflow.token.login",
        "signflow.token.login.send",
        "signflow.token.login.submit",
        "signflow.token.login.cancel",
        "signflow.token.login.account_uid",
        "signflow.token.qr.create",
        "signflow.token.qr.check",
        "signflow.token.qr.save",
        "signflow.token.password.login",
    )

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
        self._arknights = ArknightsService(self._facade)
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
        # 工具配置实例是否已就绪并完成首次播种；播种前以插件配置镜像为准，
        # 避免宿主刚建出的默认工具配置在同步前盖掉用户关掉的自动签到。
        self._sign_entry_seeded = False
        # 工具配置 sign 分组的信号接收器（普通闭包，需强引用防止被回收）。
        self._sign_signal_receiver = None

    def _sign_fields_source(self) -> SignFields | None:
        """取签到计划设置的当前真源。

        首次播种完成前以插件配置镜像为准（宿主刚创建的工具配置还是默认值）；
        播种完成后以工具配置 `sign` 分组为准，工具配置暂时缺失或未锁定时再
        退回插件配置镜像。测试替身没有工具配置实例时也直接读镜像。
        """

        if getattr(self, "_sign_entry_seeded", False):
            entry = self._tool_entry()
            if entry is not None:
                return entry.sign
        config = getattr(self, "config", None)
        settings = getattr(config, "sign", None) if config is not None else None
        return settings if isinstance(settings, SignFields) else None

    def sign_settings(self) -> SimpleNamespace:
        """返回签到调度设置；无配置时视为关闭，避免测试或预览环境自动跑签到。"""

        settings = self._sign_fields_source()
        if settings is None:
            return SimpleNamespace(
                enabled=False,
                time="08:00",
                notify=False,
                run_on_startup=False,
                fallback_enabled=False,
                fallback_time="22:00",
            )
        fallback_time = str(settings.fallback_time)
        fallback_enabled = bool(settings.fallback_enabled)
        if not fallback_after_sign(settings.time, fallback_time):
            # 旧配置或手工改坏的组合（兜底不晚于主签到）按关闭处理，
            # 与调度器保持一致；工作台读取到的也是这个有效值。
            fallback_enabled = False
        return SimpleNamespace(
            enabled=bool(settings.enabled),
            time=str(settings.time),
            notify=bool(settings.notify),
            run_on_startup=bool(settings.run_on_startup),
            fallback_enabled=fallback_enabled,
            fallback_time=fallback_time,
        )

    def _note_cache_ttl(self) -> float:
        """读取便笺缓存有效期（秒），未配置时默认 240 秒。

        便笺缓存由 `signflow-notes` 持有，缓存策略属于内部配置；设置页已
        移除该项，核心仍按配置值经门面转交，保证旧配置可兼容读取。
        """

        cache = getattr(self.config, "cache", None)
        return float(getattr(cache, "activity_ttl_seconds", 240))

    def community(self) -> CommunityFacade:
        """返回社区账号与凭据门面，供附属插件取用。

        门面是无状态只读投影，每次调用返回同一实例，避免附属插件各自
        复制一份账号字段清单。
        """

        return self._facade

    async def skland_roles(self) -> list[dict[str, str]]:
        """列出已绑定的明日方舟角色，只提供账号组标识、游戏 UID 和昵称。"""

        return await self._arknights.roles()

    async def skland_progression(
        self,
        account_uid: str,
        game_uid: str,
        *,
        force: bool = False,
        fallback_to_cached: bool = False,
    ) -> tuple[dict[str, object], int] | None:
        """返回指定角色的干员练度及采集时间，执行前强刷默认不回退。"""

        return await self._arknights.progression(
            account_uid, game_uid, force=force, fallback_to_cached=fallback_to_cached
        )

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
                    raise SignInBusy(
                        _text("api.signInBusy", "游戏社区签到正在执行，请稍后重试")
                    )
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

        from auto_mas_core.host.utils import get_logger

        logger = get_logger("游戏社区")
        # 重新启用时宿主会新建默认工具配置：重置播种标记，并先订阅 sign 分组
        # 的变更信号，用户在工具页改完设置就能立刻叫醒调度器与同步循环。
        self._sign_entry_seeded = False
        self._connect_sign_signal()
        handoff = await apply_host_handoff(self)
        if handoff.applied:
            logger.info("已从宿主配置接管签到与通知开关")
        elif handoff.failed:
            # 交接失败时插件里还是新默认（自动签到默认开启），此时启动调度会按
            # 新默认误开签到；暂停本次自动调度并保留可诊断摘要，下次启用会重试。
            logger.warning(
                f"接管宿主签到开关失败（{handoff.error}），本次不自动启动签到调度"
            )

        migration = migrate_host_accounts(self._facade.store)
        if migration.count:
            logger.info(f"已从宿主配置迁移 {migration.count} 个社区账号")
        if migration.error:
            logger.warning(f"社区账号迁移未完全成功：{migration.error}")
        if not handoff.failed and not migration.failed:
            self._scheduler.start()
        if self._snapshot_task is None or self._snapshot_task.done():
            self._snapshot_task = asyncio.get_running_loop().create_task(
                self._snapshot_loop(), name="signflow-tool-snapshot"
            )
        self._request_snapshot_sync()

    async def pre_disable(self) -> None:
        """停用前把工具配置的签到计划写回插件配置镜像。

        宿主停用插件时先撤工具类型、级联删除工具配置，再到 `on_disable`；
        那时已经读不到工具配置实例。因此趁实例还在，把工作台改过的签到计划
        收进插件配置镜像，下次启用再播种回新建的工具配置。
        """

        try:
            await self._sync_sign_settings()
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - 收尾失败不阻断停用
            from auto_mas_core.host.utils import get_logger

            get_logger("游戏社区").opt(exception=True).warning(
                f"停用前保存签到计划失败：{error}"
            )
        self._disconnect_sign_signal()
        await super().pre_disable()

    async def on_disable(self) -> None:
        """停用、卸载与拆卸都先停掉后台任务，再交给宿主收尾。"""

        try:
            await self._release_background_tasks()
        finally:
            await super().on_disable()

    async def on_unload(self) -> None:
        """卸载前同样收掉后台任务，避免宿主进程里留下孤儿任务。"""

        try:
            await self._release_background_tasks()
        finally:
            await super().on_unload()

    async def on_teardown(self) -> None:
        """拆卸前兜底取消后台任务；重复调用是幂等的。"""

        try:
            await self._release_background_tasks()
        finally:
            await super().on_teardown()

    async def on_fail_cleanup(self, during, lifecycle_context, exc) -> None:
        """启用/停用中途失败时收掉已启动的调度与快照任务，避免孤儿循环继续签到。"""

        await self._release_background_tasks()

    async def _release_background_tasks(self) -> None:
        """集中、可重入地停止插件自己持有的后台任务。

        快照任务与签到调度单独收尾：任一步抛错仍继续停掉其余任务，只记日志，
        避免一个收尾异常漏掉另一个任务；生命周期钩子再用 try/finally 保证父类
        收尾一定执行。两项停止本身都可重复调用（句柄先置空再等待）。

        常驻循环有意不挂宿主背景任务组：宿主拆卸前会以 `drain(timeout=0)`
        等组内任务结束且不主动取消，常驻循环会让停用/重载/卸载永远被判定为
        「插件仍有后台任务在运行」；真正的签到轮次已通过 `plugin_operation`
        登记给宿主，这里只负责实例私有任务的收尾。
        """

        from auto_mas_core.host.utils import get_logger

        self._disconnect_sign_signal()
        steps: list[tuple[str, object]] = [("快照", self._stop_snapshot_worker)]
        scheduler = getattr(self, "_scheduler", None)
        stop_scheduler = getattr(scheduler, "stop", None)
        if callable(stop_scheduler):
            steps.append(("签到调度", stop_scheduler))
        for label, stop in steps:
            try:
                await stop()  # type: ignore[operator]
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - 收尾失败不阻断其余清理
                get_logger("游戏社区").opt(exception=True).warning(
                    f"停止{label}后台任务失败：{error}"
                )

    # ── 工具页（TAG 页）快照 ────────────────────────────────────────────

    def _tool_entry(self) -> SignFlowTool | None:
        """取当前启用的 SignFlow 工具配置实例；首次启用时可能尚未创建。"""

        for item in self.instances():
            if isinstance(item, SignFlowTool):
                return item
        return None

    def write_lock_reason(self) -> str:
        """返回当前写接口被宿主锁定的原因；未锁定时为空串。

        工具页写接口由 `SignFlowRoutes` 以 `@plugin_route(..., local_tool=True)`
        声明，宿主网关只校验本机来源、工具页绑定与短期证明，并在锁定时仍照常
        转发；配置锁由插件写端点经 `require_unlocked` 自行检查，这里统一给出
        插件配置镜像与工具配置的锁定原因。
        """

        if getattr(getattr(self, "config", None), "is_locked", False):
            return "签到设置已锁定，暂时无法修改"
        entry = self._tool_entry()
        if entry is not None and getattr(entry, "is_locked", False):
            return "工具配置已锁定，暂时无法修改"
        return ""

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
                    synced = await self._sync_tool_state()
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
        """按当前账号与最近报告计算快照字段；签到计划由工具配置 sign 分组提供。"""

        facade = getattr(self, "_facade", None)
        if facade is None:
            return None
        accounts = facade.accounts()
        today = local_today()
        enabled = [item for item in accounts if item.enabled]
        values: dict[str, object] = {
            "date": today,
            "accounts": len(accounts),
            "enabled_accounts": len(enabled),
            "signed_today": sum(1 for item in enabled if item.last_signed_on == today),
            "last_run": "",
            "last_date": "",
            "last_successful": 0,
            "last_already": 0,
            "last_skipped": 0,
            "last_failed": 0,
            "last_pending": 0,
        }
        report = self._load_report()
        if report is not None:
            finished_at = str(report.get("finished_at") or "")
            values["last_run"] = _display_time(finished_at)
            values["last_date"] = finished_at[:10]
            successful, already, skipped, pending, failed = _report_counts(
                report.get("results")
            )
            values["last_successful"] = successful
            values["last_already"] = already
            values["last_skipped"] = skipped
            values["last_pending"] = pending
            values["last_failed"] = failed
        return values

    async def _sync_tool_snapshot(self) -> bool:
        """把最新快照写入工具配置；无工具配置实例或写入失败时返回 False。

        快照在配置事务内重新计算，并在事务内重新取当前的 ToolEntry：重载可能
        在等待事务期间替换实例，用事务前的旧实例写入会丢更新或写到失效对象。
        写入后再次核对实例仍是当前实例，被替换时返回 False 让循环对新实例重试。
        工具配置被宿主锁定时不写入，由后续变更事件再刷新。
        """

        try:
            async with config_manager.transaction():
                entry = self._tool_entry()
                if entry is None:
                    return False
                if getattr(entry, "is_locked", False):
                    # 锁定期间不能写入，但也不能当作已同步：返回 False 让后台快照
                    # 循环保留退避重试，解锁后把旧 TAG 补上。
                    return False
                values = self._snapshot_values()
                if values is None:
                    return False
                if entry.snapshot.model_dump() == values:
                    return True
                cold = SignFlowTool(snapshot=SnapshotFields(**values))
                await entry.update(cold, check_visibility=False)
                if self._tool_entry() is not entry:
                    # 事务期间实例被替换：本次写入落在旧实例上，返回 False 重试。
                    return False
        except Exception as error:
            from auto_mas_core.host.utils import get_logger

            get_logger("游戏社区").opt(exception=True).warning(
                f"同步工具页签到状态失败：{error}"
            )
            return False
        return True

    def _mirror_sign_fields(self) -> SignFields | None:
        """取插件配置里的签到计划镜像；未注入或类型不符时返回 None。"""

        config = getattr(self, "config", None)
        settings = getattr(config, "sign", None) if config is not None else None
        return settings if isinstance(settings, SignFields) else None

    def _on_sign_settings_changed(self, sender: object, event: object) -> None:
        """工具页改了签到计划：叫醒调度器重算触发时间，并让镜像尽快落盘。

        信号在配置事务提交阶段派发，这里只做轻量唤醒，不在信号回调里再开
        配置事务；把工具配置写回插件配置镜像交给后台同步循环完成。
        """

        scheduler = getattr(self, "_scheduler", None)
        notify = getattr(scheduler, "notify_settings_changed", None)
        if callable(notify):
            notify()
        self._request_snapshot_sync()

    def _connect_sign_signal(self) -> None:
        """订阅工具配置 sign 分组的运行期变更；重复调用幂等。

        宿主信号以弱引用注册接收者，普通闭包可以附加过滤包装；用实例属性
        强引用接收器，避免闭包在订阅后被回收。测试替身没有宿主配置环境时
        忽略订阅失败，快照循环仍会按变更事件刷新。
        """

        if getattr(self, "_sign_signal_receiver", None) is not None:
            return
        plugin = self

        def receiver(sender: object, event: object) -> None:
            plugin._on_sign_settings_changed(sender, event)

        try:
            SignFlowTool.connect(receiver, phase="runtime", group="sign")
        except Exception as error:  # noqa: BLE001 - 宿主未就绪时不影响启用
            from auto_mas_core.host.utils import get_logger

            get_logger("游戏社区").opt(exception=True).warning(
                f"订阅签到设置变更信号失败：{error}"
            )
            return
        self._sign_signal_receiver = receiver

    def _disconnect_sign_signal(self) -> None:
        """取消签到设置变更订阅；重复调用幂等。"""

        receiver = getattr(self, "_sign_signal_receiver", None)
        self._sign_signal_receiver = None
        if receiver is None:
            return
        try:
            SignFlowTool.disconnect(receiver, phase="runtime", group="sign")
        except Exception as error:  # noqa: BLE001 - 收尾失败不阻断停用
            from auto_mas_core.host.utils import get_logger

            get_logger("游戏社区").opt(exception=True).warning(
                f"取消签到设置变更订阅失败：{error}"
            )

    async def _sync_sign_settings(self) -> bool:
        """在工具配置 sign 分组与插件配置镜像之间同步签到计划。

        工具配置的 `sign` 是用户编辑的唯一入口，插件配置的 `sign` 只是停用
        清空工具配置后的恢复镜像：首次拿到工具配置实例时，若它仍是默认值而
        镜像里存着用户改过的计划，就从镜像播种；之后每次同步把工具配置的值
        写回镜像。工具配置缺失或被锁定返回 False 让循环稍后重试；插件配置被
        锁定时只跳过镜像写入，不阻塞工具页本身。
        """

        try:
            async with config_manager.transaction():
                entry = self._tool_entry()
                if entry is None:
                    return False
                if getattr(entry, "is_locked", False):
                    return False
                current = sign_fields_values(entry.sign)
                mirror = self._mirror_sign_fields()
                if not getattr(self, "_sign_entry_seeded", False):
                    if (
                        mirror is not None
                        and is_default_sign_fields(entry.sign)
                        and not is_default_sign_fields(mirror)
                    ):
                        cold = SignFlowTool(
                            sign=SignFields(**sign_fields_values(mirror))
                        )
                        await entry.update(cold, check_visibility=False)
                        if self._tool_entry() is not entry:
                            return False
                        current = sign_fields_values(entry.sign)
                    self._sign_entry_seeded = True
                config = getattr(self, "config", None)
                if isinstance(config, SignFlowConfig) and not getattr(
                    config, "is_locked", False
                ):
                    if mirror is None or sign_fields_values(mirror) != current:
                        cold_config = SignFlowConfig.model_validate({"sign": current})
                        await config.update(cold_config, check_visibility=False)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - 同步失败由循环退避重试
            from auto_mas_core.host.utils import get_logger

            get_logger("游戏社区").opt(exception=True).warning(
                f"同步签到计划设置失败：{error}"
            )
            return False
        return True

    async def _sync_tool_state(self) -> bool:
        """一次同步签到计划镜像与工具页状态快照；任一失败返回 False 供重试。"""

        settings_synced = await self._sync_sign_settings()
        snapshot_synced = await self._sync_tool_snapshot()
        return settings_synced and snapshot_synced
