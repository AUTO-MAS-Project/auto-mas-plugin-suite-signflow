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

"""签到调度的纯逻辑：下一次触发时间与通知正文。"""

from __future__ import annotations

import asyncio
import inspect
from datetime import datetime

import pytest
from signflow.schedule import (
    SignScheduler,
    format_report,
    next_scheduled_run,
    parse_sign_time,
    seconds_until_next_run,
)


def test_parse_sign_time_reads_hh_mm() -> None:
    assert parse_sign_time("07:30") == (7, 30)
    assert parse_sign_time(" 23:59 ") == (23, 59)


@pytest.mark.parametrize("value", ["", "8:00", "24:00", "abc", None])
def test_parse_sign_time_falls_back_to_default(value: str | None) -> None:
    assert parse_sign_time(value) == (8, 0)


def test_seconds_until_next_run_same_day() -> None:
    now = datetime(2026, 1, 1, 7, 0)
    assert seconds_until_next_run(now, "08:00") == 3600


def test_seconds_until_next_run_when_time_already_passed() -> None:
    now = datetime(2026, 1, 1, 9, 0)
    assert seconds_until_next_run(now, "08:00") == 23 * 3600


def test_seconds_until_next_run_at_exact_time_waits_a_day() -> None:
    now = datetime(2026, 1, 1, 8, 0, 0)
    assert seconds_until_next_run(now, "08:00") == 86400


def test_next_scheduled_run_prefers_fallback_between_runs() -> None:
    """主签到已过、兜底还在当天时，本次应等兜底。"""

    now = datetime(2026, 1, 1, 10, 0)
    assert next_scheduled_run(now, "08:00", "22:00", True) == (12 * 3600, "fallback")


def test_next_scheduled_run_uses_main_before_fallback() -> None:
    now = datetime(2026, 1, 1, 7, 0)
    assert next_scheduled_run(now, "08:00", "22:00", True) == (3600, "main")


def test_next_scheduled_run_returns_main_after_fallback_passed() -> None:
    """兜底也过了之后，下一次是明天的主签到。"""

    now = datetime(2026, 1, 1, 23, 0)
    assert next_scheduled_run(now, "08:00", "22:00", True) == (9 * 3600, "main")


def test_next_scheduled_run_ignores_fallback_at_or_before_sign() -> None:
    """兜底必须晚于主签到；配成更早的时间不能把兜底变成每天第一轮。"""

    now = datetime(2026, 1, 1, 7, 0)
    assert next_scheduled_run(now, "08:00", "07:30", True) == (3600, "main")
    assert next_scheduled_run(now, "08:00", "08:00", True) == (3600, "main")
    assert next_scheduled_run(now, "08:00", "23:30", False) == (3600, "main")


def test_format_report_summarises_success_and_failure() -> None:
    text = format_report(
        [
            {"platform": "森空岛", "account": "主号", "status": "已签到", "reason": ""},
            {
                "platform": "库街区",
                "account": "主号",
                "status": "失败",
                "reason": "登录过期",
            },
        ]
    )

    assert "共 2 条，失败 1 条" in text
    assert "森空岛 · 主号 · 已签到" in text
    assert "库街区 · 主号 · 失败：登录过期" in text


def test_format_report_without_rows() -> None:
    assert format_report([]) == "本轮没有需要签到的社区账号。"


def test_format_report_lists_pending_separately() -> None:
    """待验证单列出来，不能因为别的平台都成功就写「全部完成」。"""

    text = format_report(
        [
            {"platform": "森空岛", "account": "主号", "status": "成功", "reason": ""},
            {
                "platform": "米游社",
                "account": "主号/米游社",
                "status": "待验证",
                "reason": "需要人机验证",
            },
        ]
    )

    assert "共 2 条，待验证 1 条，其余完成" in text
    assert "米游社 · 主号/米游社 · 待验证：需要人机验证" in text


def test_format_report_counts_pending_alongside_failure() -> None:
    text = format_report(
        [
            {
                "platform": "库街区",
                "account": "主号",
                "status": "失败",
                "reason": "登录过期",
            },
            {
                "platform": "米游社",
                "account": "主号/米游社",
                "status": "待验证",
                "reason": "需要人机验证",
            },
        ]
    )

    assert "共 2 条，失败 1 条，待验证 1 条" in text


class _IdlePlugin:
    """只提供调度器需要的两件事：签到设置与（不会被调用的）签到入口。"""

    def sign_settings(self):
        from types import SimpleNamespace

        return SimpleNamespace(enabled=False, time="08:00", notify=False)

    async def run_sign_in(
        self,
        force: bool = False,
        *,
        wait: bool = False,
        retry_failed: bool = False,
    ):
        raise AssertionError("关闭自动签到时不应触发签到")


def test_scheduler_starts_loop_and_stop_cancels_it() -> None:
    """循环由调度器自己持有：启停成对，停两次也安全。"""

    async def scenario() -> None:
        scheduler = SignScheduler(_IdlePlugin())
        scheduler.start()
        handle = scheduler._handle
        assert isinstance(handle, asyncio.Task)
        assert handle.get_name() == "signflow-daily-sign"
        assert not handle.done()
        await scheduler.stop()
        assert handle.cancelled() or handle.done()
        await scheduler.stop()

    asyncio.run(scenario())


def test_scheduler_does_not_hold_host_background_tasks() -> None:
    """常驻任务挂进宿主任务组会让停用/重载永远被判「仍有后台任务在运行」。"""

    source = inspect.getsource(SignScheduler)
    assert "background_tasks" not in source


def test_scheduler_queues_behind_a_manual_run_instead_of_skipping_today(
    monkeypatch,
) -> None:
    """定时触发撞上手动签到时排队等锁，不能把当天这次机会推到明天。

    回归 #10 审查意见：手动签到占着锁时，定时循环若直接失败并重算下一个定时
    点，今天已经过点就只剩明天；这里断言定时触发确实带着 wait=True 去排队。
    """

    calls: list[bool] = []

    class _DuePlugin:
        def sign_settings(self):
            from types import SimpleNamespace

            return SimpleNamespace(enabled=True, time="08:00", notify=False)

        async def run_sign_in(
            self,
            force: bool = False,
            *,
            wait: bool = False,
            retry_failed: bool = False,
        ):
            calls.append(wait)
            return []

    monkeypatch.setattr("signflow.schedule.seconds_until_next_run", lambda *_: 0)
    monkeypatch.setattr(
        "signflow.schedule.local_now", lambda: datetime(2026, 1, 1, 8, 0, 1)
    )

    async def scenario() -> None:
        scheduler = SignScheduler(_DuePlugin())
        scheduler.start()
        await asyncio.sleep(0.05)
        await scheduler.stop()

    asyncio.run(scenario())
    assert calls == [True]


def test_scheduler_settings_change_recomputes_next_run(monkeypatch) -> None:
    """保存新的签到时间后立刻重算下一次触发，不再睡到旧闹钟。"""

    calls: list[bool] = []
    seen: list[str] = []
    state = {"time": "09:30"}

    class _ReconfiguredPlugin:
        def sign_settings(self):
            from types import SimpleNamespace

            return SimpleNamespace(enabled=True, time=state["time"], notify=False)

        async def run_sign_in(
            self,
            force: bool = False,
            *,
            wait: bool = False,
            retry_failed: bool = False,
        ):
            calls.append(wait)
            return []

    def _delay(now, value):
        seen.append(value)
        # 第一次按旧时间睡；保存新时间后立即到点。
        return 3600 if len(seen) == 1 else 0

    monkeypatch.setattr(
        "signflow.schedule.local_now", lambda: datetime(2026, 1, 1, 9, 30, 1)
    )
    monkeypatch.setattr("signflow.schedule.seconds_until_next_run", _delay)

    async def scenario() -> None:
        scheduler = SignScheduler(_ReconfiguredPlugin())
        scheduler.start()
        try:
            await asyncio.sleep(0.05)
            assert calls == []
            state["time"] = "08:00"
            scheduler.notify_settings_changed()
            for _ in range(200):
                if calls:
                    break
                await asyncio.sleep(0.01)
            assert calls == [True]
            # 新的时间确实传进了重算逻辑，而不是沿用旧时间。
            assert seen[:2] == ["09:30", "08:00"]
        finally:
            await scheduler.stop()

    asyncio.run(scenario())


def test_scheduler_stop_waits_for_running_round(monkeypatch) -> None:
    """停用/停止时等在途一轮签到跑完，不能直接取消造成半轮无报告。"""

    entered = asyncio.Event()
    release = asyncio.Event()
    finished = asyncio.Event()

    class _BusyPlugin:
        def sign_settings(self):
            from types import SimpleNamespace

            return SimpleNamespace(enabled=True, time="08:00", notify=False)

        async def run_sign_in(
            self,
            force: bool = False,
            *,
            wait: bool = False,
            retry_failed: bool = False,
        ):
            entered.set()
            await release.wait()
            finished.set()
            return []

    monkeypatch.setattr("signflow.schedule.seconds_until_next_run", lambda *_: 0)
    monkeypatch.setattr(
        "signflow.schedule.local_now", lambda: datetime(2026, 1, 1, 8, 0, 1)
    )

    async def scenario() -> None:
        scheduler = SignScheduler(_BusyPlugin())
        scheduler.start()
        try:
            await asyncio.wait_for(entered.wait(), 2)
            stopping = asyncio.create_task(scheduler.stop())
            await asyncio.sleep(0.05)
            assert not stopping.done()
            assert not finished.is_set()
            release.set()
            await asyncio.wait_for(stopping, 2)
            assert finished.is_set()
            assert scheduler._handle is None
            await scheduler.stop()
        finally:
            release.set()

    asyncio.run(scenario())


def test_scheduler_runs_once_on_startup_when_enabled() -> None:
    """启动触发只在启用且 RunOnStartup 打开时跑一次，停用后取消。"""

    calls: list[bool] = []

    class _StartupPlugin:
        def sign_settings(self):
            from types import SimpleNamespace

            return SimpleNamespace(
                enabled=True, time="08:00", notify=False, run_on_startup=True
            )

        async def run_sign_in(
            self,
            force: bool = False,
            *,
            wait: bool = False,
            retry_failed: bool = False,
        ):
            calls.append(wait)
            return []

    async def scenario() -> None:
        scheduler = SignScheduler(_StartupPlugin())
        scheduler.start()
        startup = scheduler._startup
        assert isinstance(startup, asyncio.Task)
        assert startup.get_name() == "signflow-startup-sign"
        await asyncio.sleep(0.05)
        assert startup.done()
        await scheduler.stop()

    asyncio.run(scenario())
    assert calls == [True]


def test_scheduler_does_not_start_when_disabled_even_if_run_on_startup() -> None:
    """关闭自动签到后，旧宿主的启动开关不能把签到重新拉起来。"""

    calls: list[bool] = []

    class _DisabledPlugin:
        def sign_settings(self):
            from types import SimpleNamespace

            return SimpleNamespace(
                enabled=False, time="08:00", notify=False, run_on_startup=True
            )

        async def run_sign_in(
            self,
            force: bool = False,
            *,
            wait: bool = False,
            retry_failed: bool = False,
        ):
            calls.append(wait)
            return []

    async def scenario() -> None:
        scheduler = SignScheduler(_DisabledPlugin())
        scheduler.start()
        assert scheduler._startup is None
        await scheduler.stop()

    asyncio.run(scenario())
    assert calls == []


def test_scheduler_fallback_skips_when_everything_is_signed(monkeypatch) -> None:
    """兜底到点时当天都已签完，就安静跳过，不为了兜底而重复签到。"""

    calls: list[bool] = []

    class _FallbackPlugin:
        unsigned = False

        def sign_settings(self):
            from types import SimpleNamespace

            return SimpleNamespace(
                enabled=True,
                time="08:00",
                notify=False,
                fallback_enabled=True,
                fallback_time="22:00",
            )

        def has_unsigned_today(self) -> bool:
            return self.unsigned

        async def run_sign_in(
            self,
            force: bool = False,
            *,
            wait: bool = False,
            retry_failed: bool = False,
        ):
            calls.append(wait)
            return []

    monkeypatch.setattr(
        "signflow.schedule.local_now", lambda: datetime(2026, 1, 1, 22, 0, 1)
    )

    async def scenario() -> None:
        plugin = _FallbackPlugin()
        scheduler = SignScheduler(plugin)
        scheduler.start()
        await asyncio.sleep(0.05)
        await scheduler.stop()
        assert calls == []

        plugin.unsigned = True
        scheduler = SignScheduler(plugin)
        scheduler.start()
        await asyncio.sleep(0.05)
        await scheduler.stop()
        assert calls == [True]

    asyncio.run(scenario())


def test_scheduler_catches_fallback_after_main_crosses_fallback_time(
    monkeypatch,
) -> None:
    """主签到耗时跨过兜底时刻后，同一业务日内仍要补做一次兜底检查。"""

    calls: list[str] = []
    clock = {"now": datetime(2026, 1, 1, 21, 59, 0)}
    unsigned = {"value": True}
    plan = {"count": 0}

    class _CrossingPlugin:
        def sign_settings(self):
            from types import SimpleNamespace

            return SimpleNamespace(
                enabled=True,
                time="21:59",
                notify=False,
                fallback_enabled=True,
                fallback_time="22:00",
            )

        def has_unsigned_today(self) -> bool:
            return unsigned["value"]

        async def run_sign_in(
            self,
            force: bool = False,
            *,
            wait: bool = False,
            retry_failed: bool = False,
        ):
            calls.append(clock["now"].strftime("%H:%M"))
            if len(calls) == 1:
                # 主签到结束时已经跨过 22:00。
                clock["now"] = datetime(2026, 1, 1, 22, 1, 0)
            return []

    def _plan(*_args):
        plan["count"] += 1
        return (0, "main") if plan["count"] == 1 else (3600, "main")

    monkeypatch.setattr("signflow.schedule.local_now", lambda: clock["now"])
    monkeypatch.setattr("signflow.schedule.next_scheduled_run", _plan)

    # 缩短循环里的 1 秒防空转等待，避免测试白等。
    original_wait = SignScheduler._wait

    async def _fast_wait(self, seconds):
        # 只缩短防空转的 1 秒等待；长等待保留，避免测试里提前触发下一轮。
        if seconds <= 1:
            return await original_wait(self, min(seconds, 0.01))
        return await original_wait(self, seconds)

    monkeypatch.setattr(SignScheduler, "_wait", _fast_wait)

    async def scenario() -> None:
        scheduler = SignScheduler(_CrossingPlugin())
        scheduler.start()
        try:
            for _ in range(100):
                if calls:
                    break
                await asyncio.sleep(0.01)
            # 留出时间让主签到后的兜底检查跑完。
            await asyncio.sleep(0.12)
        finally:
            await scheduler.stop()

    asyncio.run(scenario())
    assert calls == ["21:59", "22:01"]

    # 当天已经全部签完时，跨过兜底时刻也只安静跳过。
    calls.clear()
    clock["now"] = datetime(2026, 1, 1, 21, 59, 0)
    unsigned["value"] = False
    plan["count"] = 0
    asyncio.run(scenario())
    assert calls == ["21:59"]


def test_scheduler_startup_does_not_run_when_stopped_before_start(monkeypatch) -> None:
    """start() 后立刻 stop() 时，尚未开始的启动签到不能再被发起。"""

    calls: list[bool] = []

    class _StartupPlugin:
        def sign_settings(self):
            from types import SimpleNamespace

            return SimpleNamespace(
                enabled=True,
                time="08:00",
                notify=False,
                run_on_startup=True,
            )

        async def run_sign_in(
            self,
            force: bool = False,
            *,
            wait: bool = False,
            retry_failed: bool = False,
        ):
            calls.append(wait)
            return []

    async def scenario() -> None:
        scheduler = SignScheduler(_StartupPlugin())
        scheduler.start()
        await scheduler.stop()

    asyncio.run(scenario())
    assert calls == []


class _WaitingPlugin:
    """启用自动签到但下一次触发还早，用于确认空闲等待不占宿主工作。"""

    def sign_settings(self):
        from types import SimpleNamespace

        return SimpleNamespace(enabled=True, time="08:00", notify=False)

    async def run_sign_in(
        self,
        force: bool = False,
        *,
        wait: bool = False,
        retry_failed: bool = False,
    ):
        raise AssertionError("未到触发时间不应签到")


def _require_plugin_operation():
    from auto_mas_core.host.core import ChangeGate

    if not hasattr(ChangeGate, "plugin_operation"):
        pytest.skip("宿主尚未提供 ChangeGate.plugin_operation，需要配套宿主版本")
    return ChangeGate


class _LegacyChangeGate:
    """模拟尚未提供 plugin_operation 的旧宿主接口。"""


def test_run_sign_in_falls_back_when_host_lacks_plugin_operation(monkeypatch) -> None:
    """旧宿主无法登记工作时不阻断签到；接入配套宿主后由上层用例验证排空。"""

    from types import SimpleNamespace

    import auto_mas_core.host.core as host_core
    from signflow.plugin import Plugin

    monkeypatch.setattr(host_core, "ChangeGate", _LegacyChangeGate)
    saved: list[dict[str, object]] = []

    class _Sign:
        async def run(self, force: bool = False, *, wait: bool = False):
            assert force is True
            assert wait is False
            return [{"platform": "测试平台", "account": "主号", "status": "成功"}]

    plugin = object.__new__(Plugin)
    plugin._sign = _Sign()
    plugin._reports = SimpleNamespace(save=lambda results: saved.extend(results))

    results = asyncio.run(plugin.run_sign_in(force=True))

    assert results == [{"platform": "测试平台", "account": "主号", "status": "成功"}]
    assert saved == results


def test_scheduler_idle_timer_is_not_registered_as_host_work(monkeypatch) -> None:
    """常驻定时循环在等待下一轮时不能被宿主当成正在执行的工作。"""

    gate = _require_plugin_operation()
    monkeypatch.setattr("signflow.schedule.seconds_until_next_run", lambda *_: 60)

    async def scenario() -> None:
        scheduler = SignScheduler(_WaitingPlugin())
        scheduler.start()
        try:
            await asyncio.sleep(0.01)
            gate.begin("test-sign-scheduler", "wait")
            assert gate.is_drained
        finally:
            if gate.active is not None:
                gate.abort("test-sign-scheduler")
            await scheduler.stop()

    asyncio.run(scenario())


def test_scheduler_timed_round_registers_host_plugin_operation(monkeypatch) -> None:
    """定时触发的一轮实际签到要登记给宿主排空，空闲循环本身不登记。"""

    gate = _require_plugin_operation()
    from types import SimpleNamespace

    from auto_mas_core.host.core import TaskAdmissionClosed
    from signflow.plugin import Plugin

    entered = asyncio.Event()
    release = asyncio.Event()
    saved = asyncio.Event()
    delay = {"seconds": 0.0}

    class _TimedSign:
        async def run(self, force: bool = False, *, wait: bool = False):
            assert wait is True
            entered.set()
            await release.wait()
            return [
                {
                    "platform": "测试平台",
                    "account": "主号",
                    "status": "已签到",
                    "reason": "",
                }
            ]

    plugin = object.__new__(Plugin)
    plugin._sign = _TimedSign()
    plugin._reports = SimpleNamespace(save=lambda results: saved.set())
    plugin.sign_settings = lambda: SimpleNamespace(
        enabled=True, time="08:00", notify=False, run_on_startup=False
    )
    monkeypatch.setattr(
        "signflow.schedule.seconds_until_next_run", lambda *_: delay["seconds"]
    )
    monkeypatch.setattr(
        "signflow.schedule.local_now", lambda: datetime(2026, 1, 1, 8, 0, 1)
    )

    async def scenario() -> None:
        scheduler = SignScheduler(plugin)
        scheduler.start()
        try:
            await asyncio.wait_for(entered.wait(), 2)
            delay["seconds"] = 60
            gate.begin("test-sign-scheduler", "wait")
            assert not gate.is_drained
            with pytest.raises(TaskAdmissionClosed):
                async with gate.plugin_operation():
                    pass
            release.set()
            await asyncio.wait_for(saved.wait(), 2)
            for _ in range(200):
                if gate.is_drained:
                    break
                await asyncio.sleep(0.01)
            assert gate.is_drained
        finally:
            release.set()
            if gate.active is not None:
                gate.abort("test-sign-scheduler")
            await scheduler.stop()

    asyncio.run(scenario())
