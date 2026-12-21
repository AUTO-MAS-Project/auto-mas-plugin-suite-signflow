#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2024-2025 DLmaster361
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as published
#   by the Free Software Foundation, either version 3 of the License, or
#   (at your option) any later version.

#   SignFlow is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty of
#   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
#   GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with SignFlow. If not, see <https://www.gnu.org/licenses/>.

#   Contact: DLmaster_361@163.com
"""旧宿主签到开关交接：保留用户选择，避免重复签到与通知。"""

from __future__ import annotations

from types import SimpleNamespace

from signflow.config import SignFields, SignFlowConfig
from signflow.handoff import (
    HANDOFF_APPLIED,
    HANDOFF_FAILED,
    HANDOFF_SKIPPED,
    apply_host_handoff,
    host_handoff_payload,
)


def _host(
    *,
    enabled: bool = True,
    notify: bool = True,
    run_on_startup: bool = False,
) -> SimpleNamespace:
    """模拟宿主 `ToolsConfig.GameSign` 的最小字段面。"""

    return SimpleNamespace(
        Enabled=enabled,
        NotifyEnabled=notify,
        RunOnStartup=run_on_startup,
    )


def _host_config(**kwargs) -> SimpleNamespace:
    """模拟宿主根配置：`ToolsConfig.GameSign` 下面才是开关。"""

    return SimpleNamespace(ToolsConfig=SimpleNamespace(GameSign=_host(**kwargs)))


def test_defaults_follow_host_switches() -> None:
    """插件仍是默认值时，签到、通知和启动触发都继承宿主旧值。"""

    payload = host_handoff_payload(
        _host(enabled=False, notify=False, run_on_startup=True),
        SignFields(),
    )

    assert payload["sign"] == {
        "enabled": False,
        "notify": False,
        "run_on_startup": True,
    }
    assert payload["handoff"]["switches_applied"] is True


def test_user_changed_switch_is_not_overwritten() -> None:
    """插件里已经改过的字段保留用户选择，只补尚未改动的字段。"""

    # 显式传入的字段视为用户已选择；enabled 未显式改过才继承宿主 False。
    current = SignFields(notify=False, run_on_startup=False)
    payload = host_handoff_payload(
        _host(enabled=False, notify=True, run_on_startup=True),
        current,
    )

    assert payload["sign"] == {
        "enabled": False,
    }


def test_explicit_true_run_on_startup_is_not_treated_as_default() -> None:
    """旧配置显式保存过 run_on_startup=True 时，不能因新默认也是 True 就被宿主覆盖。"""

    # 构造时显式传入，模拟旧配置里确实保存过这个字段（model_fields_set 含它）。
    current = SignFields(run_on_startup=True)
    payload = host_handoff_payload(
        _host(enabled=True, notify=True, run_on_startup=False),
        current,
    )

    assert "run_on_startup" not in payload["sign"]


def test_explicit_true_switches_are_not_treated_as_default() -> None:
    """显式保存过 enabled=True / notify=True 时，即使等于默认值也不能被宿主覆盖。"""

    current = SignFields(enabled=True, notify=True)
    payload = host_handoff_payload(
        _host(enabled=False, notify=False, run_on_startup=False),
        current,
    )

    assert payload["sign"] == {"run_on_startup": False}


def test_custom_time_does_not_block_switch_handoff() -> None:
    """只改签到时间不应阻止签到开关的交接。"""

    current = SignFields(time="09:30")
    payload = host_handoff_payload(
        _host(enabled=False, notify=False, run_on_startup=False),
        current,
    )

    assert payload["sign"] == {
        "enabled": False,
        "notify": False,
        "run_on_startup": False,
    }


def test_apply_handoff_marks_only_once() -> None:
    """首次启用写入交接标记；再次启用不再覆盖用户后来改的值。"""

    import asyncio

    seen: list[SignFlowConfig] = []

    class _FakeConfig(SignFlowConfig):
        async def update(self, patch, *, check_visibility=True):
            seen.append(patch)
            self.sign = patch.sign
            self.handoff = patch.handoff

    plugin = SimpleNamespace(config=_FakeConfig())

    async def scenario() -> None:
        first = await apply_host_handoff(
            plugin, config=_host_config(enabled=False, notify=False)
        )
        assert first.status == HANDOFF_APPLIED
        assert first.applied is True
        second = await apply_host_handoff(
            plugin, config=_host_config(enabled=True, notify=True)
        )
        assert second.status == HANDOFF_SKIPPED
        assert second.applied is False

    asyncio.run(scenario())

    assert len(seen) == 1
    assert plugin.config.sign.enabled is False
    assert plugin.config.sign.notify is False
    assert plugin.config.handoff.switches_applied is True


def test_apply_handoff_failure_is_reported_and_unmarked() -> None:
    """配置更新失败时返回失败摘要、不写标记，启用流程据此暂停自动调度。"""

    import asyncio

    class _FailingConfig(SignFlowConfig):
        async def update(self, patch, *, check_visibility=True):
            raise RuntimeError("config update rejected")

    plugin = SimpleNamespace(config=_FailingConfig())

    result = asyncio.run(
        apply_host_handoff(plugin, config=_host_config(enabled=False, notify=False))
    )

    assert result.status == HANDOFF_FAILED
    assert result.applied is False
    assert result.failed is True
    assert "RuntimeError" in result.error
    assert "config update rejected" in result.error
    assert plugin.config.handoff.switches_applied is False


def test_apply_handoff_without_plugin_config_is_skipped() -> None:
    import asyncio

    result = asyncio.run(
        apply_host_handoff(
            SimpleNamespace(config=None),
            config=_host_config(enabled=False, notify=False),
        )
    )
    assert result.status == HANDOFF_SKIPPED
    assert result.error == ""
