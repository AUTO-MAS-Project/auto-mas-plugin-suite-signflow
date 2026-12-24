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

"""每日社区签到的调度：算下一次触发时间、跑一轮、汇总通知。"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from .clock import local_now
from .messages import text as _text

if TYPE_CHECKING:
    from .plugin import Plugin

logger = logging.getLogger("signflow.schedule")

DEFAULT_SIGN_TIME = "08:00"
DEFAULT_FALLBACK_TIME = "22:00"
_TIME_FORMAT = "%H:%M"
# 停用/重载时最多等在途签到这么久；超时后强制取消，避免上游卡死拖住宿主停用。
_STOP_WAIT_SECONDS = 30.0


def parse_sign_time(value: str | None) -> tuple[int, int]:
    """把 HH:MM 配置解析成时、分；非法值退回默认时间并留日志。"""

    text = (value or "").strip()
    try:
        parsed = datetime.strptime(text, _TIME_FORMAT)
    except ValueError:
        logger.warning(
            f"签到时间配置无法识别（{text or '空'}），本轮按 {DEFAULT_SIGN_TIME} 处理"
        )
        parsed = datetime.strptime(DEFAULT_SIGN_TIME, _TIME_FORMAT)
    return parsed.hour, parsed.minute


def seconds_until_next_run(now: datetime, value: str | None) -> float:
    """距离下一次触发还有多少秒；正好踩点也算下一次（避免同分钟重复触发）。"""

    hour, minute = parse_sign_time(value)
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


def fallback_after_sign(sign_time: str | None, fallback_time: str | None) -> bool:
    """兜底时间是否晚于主签到；早于或等于主签到不构成补跑。"""

    return parse_sign_time(fallback_time or DEFAULT_FALLBACK_TIME) > parse_sign_time(
        sign_time
    )


def is_time_reached(now: datetime, value: str | None) -> bool:
    """当前时刻（按分钟）是否已经到达目标 HH:MM。"""

    hour, minute = parse_sign_time(value)
    return (now.hour, now.minute) >= (hour, minute)


def next_scheduled_run(
    now: datetime,
    sign_time: str | None,
    fallback_time: str | None,
    fallback_enabled: bool,
) -> tuple[float, str]:
    """返回下一次触发还要等多久，以及这次是主签到还是兜底。

    主签到与兜底各算下一次 HH:MM，取更早的那个；两者同一时刻时先按主签到
    处理，兜底不会再额外触发一轮。兜底是否真的执行由调用方按当天未签账号
    判断，这里只负责算出时刻。``now`` 与 ``sign_time``/``fallback_time`` 必须
    使用同一业务时钟（UTC+8）。
    """

    main_delay = seconds_until_next_run(now, sign_time)
    if not fallback_enabled:
        return main_delay, "main"
    # 兜底只负责「主签到之后还没签完」的补跑；早于或等于主签到时间没有意义，
    # 否则会在每天主签到之前先跑一轮，把兜底变成真正的主签到。
    if not fallback_after_sign(sign_time, fallback_time):
        return main_delay, "main"
    fallback_delay = seconds_until_next_run(now, fallback_time)
    if fallback_delay < main_delay:
        return fallback_delay, "fallback"
    return main_delay, "main"


def format_report(results: Iterable[Mapping[str, object]]) -> str:
    """把签到结果压成通知正文：一行一个平台，失败项单独标出。"""

    rows = list(results)
    if not rows:
        return _text("notification.empty", "本轮没有需要签到的社区账号。")

    labels = {
        "成功": "panel.sign.ok",
        "已签到": "panel.result.already",
        "待验证": "panel.sign.pending",
        "跳过": "panel.sign.skipped",
        "失败": "panel.sign.failed",
    }
    lines: list[str] = []
    failed = 0
    pending = 0
    for row in rows:
        status = str(row.get("status") or "")
        if status == "失败":
            failed += 1
        elif status == "待验证":
            pending += 1
        reason = str(row.get("reason") or "").strip()
        head = " · ".join(
            part
            for part in (
                str(row.get("platform") or ""),
                str(row.get("account") or ""),
                _text(labels[status], status) if status in labels else status,
            )
            if part
        )
        lines.append(
            _text("notification.detail", "{head}：{reason}", head=head, reason=reason)
            if reason
            else head
        )
    if failed:
        summary = _text(
            "notification.failed",
            "共 {total} 条，失败 {failed} 条",
            total=len(rows),
            failed=failed,
        )
    elif pending:
        summary = _text(
            "notification.pending",
            "共 {total} 条，待验证 {pending} 条，其余完成",
            total=len(rows),
            pending=pending,
        )
    else:
        summary = _text(
            "notification.complete", "共 {total} 条，全部完成", total=len(rows)
        )
    # 待验证（如米游币触发人机验证）与失败分开计数，但不从标题里丢掉。
    if failed and pending:
        summary = _text(
            "notification.withPending",
            "{summary}，待验证 {pending} 条",
            summary=summary,
            pending=pending,
        )
    return f"{summary}\n" + "\n".join(lines)


class SignScheduler:
    """插件自有每日循环；随插件启用起、停用止。

    循环刻意不挂宿主的背景任务组：宿主拆卸前会 `drain(timeout=0)` 等组内任务
    结束且不会主动取消，常驻的循环会让「停用 / 重载 / 卸载」永远被判定为
    「插件仍有后台任务在运行」。因此这里自己持有任务句柄，停用时取消。
    """

    def __init__(self, plugin: Plugin) -> None:
        self._plugin = plugin
        self._handle: asyncio.Task[None] | None = None
        self._startup: asyncio.Task[None] | None = None
        # 设置变更与停止都通过同一个事件打断等待，循环据此重算下一次触发时间。
        self._wake = asyncio.Event()
        self._stopping = False
        # 当天已处理过的兜底（业务日期|兜底时间）；主签到跨过兜底时刻后靠它补一次。
        self._fallback_done_key = ""

    def start(self) -> None:
        """启用时挂起每日循环；已有循环在跑时不重复启动。"""

        if self._handle is not None and not self._handle.done():
            return
        self._stopping = False
        self._wake.clear()
        self._handle = asyncio.get_running_loop().create_task(
            self._loop(), name="signflow-daily-sign"
        )
        settings = self._plugin.sign_settings()
        if getattr(settings, "enabled", False) and getattr(
            settings, "run_on_startup", False
        ):
            self._startup = asyncio.get_running_loop().create_task(
                self._run_startup(), name="signflow-startup-sign"
            )

    def notify_settings_changed(self) -> None:
        """签到设置保存后叫醒循环，让新的时间或启停立刻生效。"""

        if not self._stopping:
            self._wake.set()

    async def stop(self) -> None:
        """停用/重载前结束循环与启动签到；在途签到先跑完再退出。"""

        self._stopping = True
        self._wake.set()
        handles = [
            handle
            for handle in (self._handle, self._startup)
            if handle is not None and not handle.done()
        ]
        self._handle = None
        self._startup = None
        if not handles:
            return
        try:
            # 不直接取消：一轮签到可能已签完部分账号，硬中断会留下半轮结果。
            await asyncio.wait_for(
                asyncio.gather(*handles, return_exceptions=True),
                timeout=_STOP_WAIT_SECONDS,
            )
        except asyncio.TimeoutError:
            logger.warning(
                f"停止自动签到等待超过 {_STOP_WAIT_SECONDS:.0f} 秒，强制取消"
            )
            for handle in handles:
                handle.cancel()
            await asyncio.gather(*handles, return_exceptions=True)

    async def _wait(self, seconds: float) -> bool:
        """等待到点、设置变更或停止；返回是否应继续下一轮。"""

        if self._stopping:
            return False
        try:
            await asyncio.wait_for(self._wake.wait(), timeout=max(0.0, seconds))
        except asyncio.TimeoutError:
            return not self._stopping
        return False

    def _fallback_active(self, settings: object) -> bool:
        """当前设置下兜底是否有效：开关打开且兜底时刻晚于主签到。"""

        return bool(
            getattr(settings, "fallback_enabled", False)
        ) and fallback_after_sign(
            getattr(settings, "time", DEFAULT_SIGN_TIME),
            getattr(settings, "fallback_time", DEFAULT_FALLBACK_TIME),
        )

    async def _fallback_needed(self) -> bool:
        """到兜底时是否还有启用账号未签到；读取失败按需要补跑处理。"""

        checker = getattr(self._plugin, "has_unsigned_today", None)
        try:
            return bool(checker()) if callable(checker) else True
        except Exception as error:  # noqa: BLE001 - 状态读取失败按需补跑
            logger.warning(f"读取今日未签到状态失败，按补跑处理：{error}")
            return True

    async def _run_startup(self) -> None:
        """启动签到只跑一次，失败进日志，不阻塞插件启用。"""

        # start() 与 stop() 可能在同一轮事件循环里紧挨着发生：任务真正开始前
        # 已经停用或关闭时，不能再新发起一轮签到。
        if self._stopping:
            return
        settings = self._plugin.sign_settings()
        if not settings.enabled or not getattr(settings, "run_on_startup", False):
            return
        try:
            results = await self._plugin.run_sign_in(wait=True)
            if self._plugin.sign_settings().notify and results:
                await self._notify(results)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - 启动签到是旁路
            logger.error(f"启动签到失败：{error}")

    async def _loop(self) -> None:
        while not self._stopping:
            try:
                # 在读取设置前清事件：读完到开始等待之间保存的设置不会丢唤醒。
                self._wake.clear()
                settings = self._plugin.sign_settings()
                if not settings.enabled:
                    # 关闭时轮询等待，设置保存会立即唤醒并重新判断。
                    await self._wait(60)
                    continue
                now = local_now()
                fallback_time = str(
                    getattr(settings, "fallback_time", DEFAULT_FALLBACK_TIME)
                )
                fallback_active = self._fallback_active(settings)
                # 主签到耗时过长、通知阻塞或宿主休眠跨过了兜底时刻：主签到结束后
                # 仍在同一业务日内时，先补一次兜底检查，别把当天兜底直接跳到明天。
                if fallback_active and is_time_reached(now, fallback_time):
                    key = f"{now:%Y-%m-%d}|{fallback_time}"
                    if self._fallback_done_key != key:
                        self._fallback_done_key = key
                        if self._stopping:
                            break
                        if await self._fallback_needed():
                            results = await self._plugin.run_sign_in(
                                wait=True, retry_failed=True
                            )
                            if settings.notify and results:
                                await self._notify(results)
                        await self._wait(1)
                        continue
                if fallback_active:
                    delay, kind = next_scheduled_run(
                        now, settings.time, fallback_time, True
                    )
                else:
                    delay = seconds_until_next_run(now, settings.time)
                    kind = "main"
                if not await self._wait(delay):
                    # 被设置变更或停止唤醒：回到开头按最新设置重算下一次触发时间。
                    continue
                if self._stopping:
                    break
                settings = self._plugin.sign_settings()
                if not settings.enabled:
                    continue
                now = local_now()
                fallback_time = str(
                    getattr(settings, "fallback_time", DEFAULT_FALLBACK_TIME)
                )
                fallback_active = self._fallback_active(settings)
                if kind == "fallback":
                    if not fallback_active:
                        continue
                    key = f"{now:%Y-%m-%d}|{fallback_time}"
                    if self._fallback_done_key == key:
                        await self._wait(1)
                        continue
                    # 等待期间系统时钟被回调或未真正到达目标时间：重新计算等待，
                    # 避免提前执行兜底。
                    if not is_time_reached(now, fallback_time):
                        continue
                    self._fallback_done_key = key
                    # 兜底到点只补当天还没签完的账号；都签完了就安静跳过。
                    if not await self._fallback_needed():
                        await self._wait(1)
                        continue
                elif not is_time_reached(now, settings.time):
                    # 主签到同理：被设置变更提前唤醒或时钟回调时不能抢先执行。
                    continue
                if kind == "fallback":
                    results = await self._plugin.run_sign_in(
                        wait=True, retry_failed=True
                    )
                else:
                    results = await self._plugin.run_sign_in(wait=True)
                if settings.notify and results:
                    await self._notify(results)
                # 同一天重复触发时 run_sign_in 会自行跳过已签账号，这里只兜底防止空转。
                await self._wait(1)
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - 循环要活着，错误进日志
                logger.error(f"自动签到循环异常，60 秒后重试：{error}")
                await self._wait(60)

    async def _notify(self, results: list[dict[str, object]]) -> None:
        """签到完成后走宿主通知；通知失败只记日志，不影响签到结果。"""

        from auto_mas_core.notify import Notify, NotifyPayload

        try:
            await Notify.send_global(
                NotifyPayload(
                    title=_text("notification.title", "游戏社区签到"),
                    text=format_report(results),
                ),
                include_system=True,
            )
        except Exception as error:  # noqa: BLE001 - 通知是旁路
            logger.warning(f"游戏社区签到通知发送失败：{error}")
