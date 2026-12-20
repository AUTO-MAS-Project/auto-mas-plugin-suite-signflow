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
"""工具页（TAG 页）：状态快照、签到设置接口与回退操作。"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
from types import SimpleNamespace
from typing import ClassVar

import pytest
from auto_mas_core import TagItem, ToolPlugin, UiVisibility
from fastapi import HTTPException
from signflow import plugin as plugin_module
from signflow.accounts import CommunityAccount, CommunityFacade
from signflow.accounts_store import AccountsStore
from signflow.config import SignFlowConfig
from signflow.plugin import Plugin
from signflow.tool import SignFlowTool, SnapshotFields, local_today

TODAY = local_today()


def _tool(**snapshot: object) -> SignFlowTool:
    """按当天日期构造工具配置；未给出的快照字段用「刚初始化」的默认值。"""

    values: dict[str, object] = {
        "Date": TODAY,
        "AutoSign": True,
        "Accounts": 2,
        "EnabledAccounts": 2,
        "SignedToday": 0,
    }
    values.update(snapshot)
    return SignFlowTool(Snapshot=SnapshotFields(**values))


def _tag_text(tool: SignFlowTool) -> tuple[str, str]:
    tag = tool.compute_tag()
    assert isinstance(tag, TagItem)
    return tag.text, tag.color


class _FakeConfig(SignFlowConfig):
    """记录 update 调用的配置替身；只接收并保存 Sign 组。"""

    updates: ClassVar[list[tuple[SignFlowConfig, bool]]] = []

    async def update(self, other, *, check_visibility: bool = True) -> None:
        assert isinstance(other, SignFlowConfig)
        type(self).updates.append((other, check_visibility))
        for name in other.model_fields_set:
            setattr(self, name, getattr(other, name))


class _Request:
    """最小请求替身：只提供设置接口会用到的 JSON 读取。"""

    def __init__(self, payload: object = None, *, broken_json: bool = False) -> None:
        self._payload = payload
        self._broken_json = broken_json

    async def json(self) -> object:
        if self._broken_json:
            raise ValueError("bad json")
        return self._payload


def _make_plugin(config: SignFlowConfig | None = None) -> Plugin:
    """绕过宿主接线直接构造插件；设置接口与快照方法不需要运行时。"""

    plugin = object.__new__(Plugin)
    plugin.config = config if config is not None else SignFlowConfig()
    plugin._snapshot_event = asyncio.Event()
    plugin._snapshot_task = None
    return plugin


@pytest.fixture(autouse=True)
def _no_host_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """设置接口另测来源校验；其余用例不依赖真实 HTTP 请求头。"""

    monkeypatch.setattr(plugin_module, "require_host_ui", lambda request: None)


def test_plugin_declares_tool_entry() -> None:
    """核心插件是 ToolPlugin，工具类型键与签到工具配置类保持稳定。"""

    assert issubclass(Plugin, ToolPlugin)
    assert Plugin.tool_type_key == "signflow"
    assert Plugin.decl.tool_class is SignFlowTool


def test_tag_before_any_account() -> None:
    """没有社区账号时不误报今日待签到。"""

    assert _tag_text(_tool(Accounts=0, EnabledAccounts=0)) == ("未配置账号", "default")
    assert _tag_text(_tool(Accounts=2, EnabledAccounts=0)) == ("账号已停用", "gray")


def test_tag_today_progress() -> None:
    """今日进度按启用账号数展示，全部完成才转绿。"""

    assert _tag_text(_tool(SignedToday=0)) == ("今日待签到", "blue")
    assert _tag_text(_tool(SignedToday=1)) == ("已签到 1/2", "blue")
    assert _tag_text(_tool(SignedToday=2)) == ("已签到 2/2", "green")


def test_tag_ignores_stale_snapshot_progress() -> None:
    """快照日期不是今天时，旧签到数不能算作今天的进度。"""

    assert _tag_text(_tool(Date="2000-01-01", SignedToday=2)) == (
        "今日待签到",
        "blue",
    )


def test_tag_today_failure_beats_signed_state() -> None:
    """手动重签失败时，即使账号早上已签到也要提示异常。"""

    assert _tag_text(_tool(SignedToday=2, LastDate=TODAY, LastFailed=1)) == (
        "签到异常 1",
        "red",
    )


def test_tag_pending_verification_is_orange() -> None:
    """待验证单列橙色；既有失败又有待验证时以失败优先。"""

    assert _tag_text(_tool(LastDate=TODAY, LastPending=1)) == ("待验证 1", "orange")
    assert _tag_text(_tool(LastDate=TODAY, LastFailed=1, LastPending=1)) == (
        "签到异常 1",
        "red",
    )
    assert _tag_text(_tool(SignedToday=2, LastDate=TODAY, LastPending=1)) == (
        "待验证 1",
        "orange",
    )


def test_tag_ignores_yesterday_failure() -> None:
    """昨天失败的记录不能挂到今天的状态上。"""

    assert _tag_text(_tool(LastDate="2000-01-01", LastFailed=2)) == (
        "今日待签到",
        "blue",
    )


def test_tag_auto_sign_disabled() -> None:
    """关闭自动签到时给出中性提示；当天已签完仍显示进度。"""

    assert _tag_text(_tool(AutoSign=False)) == ("自动签到已关闭", "default")
    assert _tag_text(_tool(AutoSign=False, SignedToday=2)) == ("已签到 2/2", "green")


def test_status_fields_are_readable_snapshot_only() -> None:
    """回退声明式表单展示的三句话都只取自快照，不触发任务。"""

    empty = _tool(Accounts=0, EnabledAccounts=0, AutoSign=False)
    assert empty.compute_status_summary() == "尚未添加社区账号。"
    assert empty.compute_status_schedule() == "自动签到已关闭。"
    assert empty.compute_status_last_run() == "尚未执行签到。"

    running = _tool(
        Accounts=2,
        EnabledAccounts=2,
        SignedToday=1,
        Time="08:30",
        LastRun="2026-12-19 08:30",
        LastStatus="成功 1，失败 1",
    )
    assert running.compute_status_summary() == "今日已签到 1/2 个启用账号。"
    assert running.compute_status_schedule() == (
        "自动签到已启用，每天 08:30 执行。兜底时间 22:00。"
    )
    assert running.compute_status_last_run() == "2026-12-19 08:30：成功 1，失败 1"
    no_fallback = _tool(
        Accounts=2,
        EnabledAccounts=2,
        Time="08:30",
        FallbackEnabled=False,
    )
    assert no_fallback.compute_status_schedule() == "自动签到已启用，每天 08:30 执行。"


def test_status_summary_reports_current_round_anomalies() -> None:
    """失败/待验证不能只藏在 TAG 里，回退表单的状态句也要说清楚。"""

    failed = _tool(SignedToday=1, LastDate=TODAY, LastFailed=2)
    assert failed.compute_status_summary() == (
        "今日已签到 1/2 个启用账号。最近一轮有 2 项失败。"
    )
    pending = _tool(SignedToday=1, LastDate=TODAY, LastPending=1)
    assert pending.compute_status_summary() == (
        "今日已签到 1/2 个启用账号。最近一轮有 1 项待验证。"
    )
    # 昨天的异常不能污染今天的摘要。
    stale = _tool(SignedToday=1, LastDate="2000-01-01", LastFailed=2, LastPending=1)
    assert stale.compute_status_summary() == "今日已签到 1/2 个启用账号。"


def test_run_sign_trigger_calls_sign_service(monkeypatch: pytest.MonkeyPatch) -> None:
    """回退表单的「立即签到」按钮经服务名调用核心签到。"""

    from auto_mas_core import Plugin as host_plugin

    calls: list[bool] = []

    class _SignService:
        async def __call__(self, *, force: bool = False) -> None:
            calls.append(force)

    class _Services:
        def require(self, name: str):
            assert name == "signflow.sign"
            return _SignService()

    monkeypatch.setattr(host_plugin, "services", _Services(), raising=False)

    asyncio.run(SignFlowTool().run_sign())

    assert calls == [True]


def test_settings_round_trip_persists_to_plugin_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """工作台保存签到设置写回插件配置，并请求刷新工具页 TAG。"""

    _FakeConfig.updates = []
    plugin = _make_plugin(_FakeConfig())

    @asynccontextmanager
    async def _transaction():
        yield

    monkeypatch.setattr(
        plugin_module, "config_manager", SimpleNamespace(transaction=_transaction)
    )

    initial = asyncio.run(plugin.get_sign_settings(_Request()))
    assert initial == {
        "code": 200,
        "status": "success",
        "message": "",
        "data": {
            "enabled": True,
            "time": "08:00",
            "fallbackEnabled": True,
            "fallbackTime": "22:00",
        },
    }

    saved = asyncio.run(
        plugin.update_sign_settings(
            _Request(
                {
                    "enabled": False,
                    "time": "09:30",
                    "fallbackEnabled": False,
                    "fallbackTime": "21:30",
                }
            )
        )
    )

    assert saved["message"] == "签到设置已保存"
    assert saved["data"] == {
        "enabled": False,
        "time": "09:30",
        "fallbackEnabled": False,
        "fallbackTime": "21:30",
    }
    assert plugin.config.Sign.Enabled is False
    assert plugin.config.Sign.Time == "09:30"
    assert plugin.config.Sign.FallbackEnabled is False
    assert plugin.config.Sign.FallbackTime == "21:30"
    # 未出现在设置面板里的开关保持原值，不随保存被重置。
    assert plugin.config.Sign.Notify is True
    assert plugin.config.Sign.RunOnStartup is True
    assert len(_FakeConfig.updates) == 1
    patch, check_visibility = _FakeConfig.updates[0]
    assert check_visibility is False
    assert patch.model_fields_set == {"Sign"}
    assert patch.Sign.model_fields_set == {
        "Enabled",
        "Time",
        "FallbackEnabled",
        "FallbackTime",
    }
    assert plugin._snapshot_event.is_set()


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (
            {
                "enabled": True,
                "time": "25:00",
                "fallbackEnabled": True,
                "fallbackTime": "22:00",
            },
            "签到时间需为 HH:MM",
        ),
        (
            {
                "enabled": True,
                "time": "08:00",
                "fallbackEnabled": True,
                "fallbackTime": "24:00",
            },
            "兜底时间需为 HH:MM",
        ),
        (
            {
                "enabled": True,
                "time": "22:00",
                "fallbackEnabled": True,
                "fallbackTime": "08:00",
            },
            "兜底时间需晚于签到时间",
        ),
        (
            {
                "enabled": True,
                "time": "08:00",
                "fallbackEnabled": True,
                "fallbackTime": "22:00",
                "unknown": 1,
            },
            "包含未知设置项 unknown",
        ),
        (
            {
                "enabled": "yes",
                "time": "08:00",
                "fallbackEnabled": True,
                "fallbackTime": "22:00",
            },
            "enabled 需为布尔值",
        ),
        (
            {
                "enabled": True,
                "time": "08:00",
                "fallbackEnabled": True,
                "fallbackTime": "22:00",
                "notify": True,
            },
            "包含未知设置项 notify",
        ),
        (
            {"enabled": True, "time": "08:00", "fallbackEnabled": True},
            "缺少设置项 fallbackTime",
        ),
    ],
)
def test_settings_reject_invalid_payload(
    payload: dict[str, object], message: str
) -> None:
    """非法设置返回可读的 400，不能把坏值写进插件配置。"""

    _FakeConfig.updates = []
    plugin = _make_plugin(_FakeConfig())

    with pytest.raises(HTTPException) as raised:
        asyncio.run(plugin.update_sign_settings(_Request(payload)))

    assert raised.value.status_code == 400
    assert message in raised.value.detail
    assert _FakeConfig.updates == []


def test_settings_reject_broken_json() -> None:
    """请求体不是 JSON 时给 400，而不是让宿主网关兜成 500。"""

    plugin = _make_plugin(_FakeConfig())

    with pytest.raises(HTTPException) as raised:
        asyncio.run(plugin.update_sign_settings(_Request(broken_json=True)))

    assert raised.value.status_code == 400
    assert "不是有效的 JSON" in raised.value.detail


def test_settings_routes_require_local_tool_proof() -> None:
    """工作台设置接口走本机工具面板证明，普通 GET/POST 不能改签到设置。"""

    from app.plugin.http import collect_route_decls

    routes = {
        (decl.path, decl.methods): decl.local_tool
        for decl in collect_route_decls(_make_plugin())
    }

    assert routes[("/settings", ("GET",))] is True
    assert routes[("/settings", ("POST",))] is True


def test_settings_reject_locked_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """插件配置被宿主锁定时保存返回 409，不能硬写。"""

    class _LockedConfig(_FakeConfig):
        @property
        def is_locked(self) -> bool:
            return True

    _FakeConfig.updates = []
    plugin = _make_plugin(_LockedConfig())

    with pytest.raises(HTTPException) as raised:
        asyncio.run(
            plugin.update_sign_settings(
                _Request(
                    {
                        "enabled": True,
                        "time": "08:00",
                        "fallbackEnabled": True,
                        "fallbackTime": "22:00",
                    }
                )
            )
        )

    assert raised.value.status_code == 409
    assert "锁定" in raised.value.detail
    assert _FakeConfig.updates == []


def test_settings_map_lock_race_to_conflict(monkeypatch: pytest.MonkeyPatch) -> None:
    """校验后、写入前被锁住时同样返回 409，而不是让宿主兜成 500。"""

    class _RacingConfig(_FakeConfig):
        async def update(self, other, *, check_visibility: bool = True) -> None:
            raise ValueError("配置已锁定, 无法修改")

    plugin = _make_plugin(_RacingConfig())

    @asynccontextmanager
    async def _transaction():
        yield

    monkeypatch.setattr(
        plugin_module, "config_manager", SimpleNamespace(transaction=_transaction)
    )

    with pytest.raises(HTTPException) as raised:
        asyncio.run(
            plugin.update_sign_settings(
                _Request(
                    {
                        "enabled": True,
                        "time": "08:00",
                        "fallbackEnabled": True,
                        "fallbackTime": "22:00",
                    }
                )
            )
        )

    assert raised.value.status_code == 409


def test_settings_save_wakes_scheduler(monkeypatch: pytest.MonkeyPatch) -> None:
    """保存新的时间/启停后要立刻叫醒调度循环，否则改时间要等旧闹钟。"""

    _FakeConfig.updates = []
    plugin = _make_plugin(_FakeConfig())
    woke: list[bool] = []
    plugin._scheduler = SimpleNamespace(
        notify_settings_changed=lambda: woke.append(True)
    )

    @asynccontextmanager
    async def _transaction():
        yield

    monkeypatch.setattr(
        plugin_module, "config_manager", SimpleNamespace(transaction=_transaction)
    )

    asyncio.run(
        plugin.update_sign_settings(
            _Request(
                {
                    "enabled": True,
                    "time": "09:30",
                    "fallbackEnabled": True,
                    "fallbackTime": "22:00",
                }
            )
        )
    )

    assert woke == [True]


def test_settings_check_host_ui(monkeypatch: pytest.MonkeyPatch) -> None:
    """设置接口沿用面板身份校验，非本机页面不能改签到时间。"""

    def _deny(request: object) -> None:
        raise HTTPException(status_code=403, detail="此接口只允许本机调用")

    monkeypatch.setattr(plugin_module, "require_host_ui", _deny)
    plugin = _make_plugin(_FakeConfig())

    with pytest.raises(HTTPException) as raised:
        asyncio.run(plugin.get_sign_settings(_Request()))

    assert raised.value.status_code == 403


def _account(enabled: bool, signed_on: str = "", uid: str = "uid") -> CommunityAccount:
    return CommunityAccount(
        uid=uid,
        name="账号",
        enabled=enabled,
        tokens={},
        last_signed_on=signed_on,
    )


class _Facade:
    """账号门面替身：返回固定账号或抛出存储异常。"""

    def __init__(
        self,
        accounts: tuple[CommunityAccount, ...] = (),
        error: Exception | None = None,
    ):
        self._accounts = accounts
        self._error = error

    def accounts(self) -> tuple[CommunityAccount, ...]:
        if self._error is not None:
            raise self._error
        return self._accounts


def _snapshot_plugin(monkeypatch: pytest.MonkeyPatch) -> Plugin:
    """注入假账号/报告与签到设置，验证快照计算与写入。"""

    plugin = _make_plugin(_FakeConfig())
    plugin._snapshot_event = asyncio.Event()
    plugin._facade = _Facade((_account(True, TODAY), _account(True), _account(False)))
    plugin._reports = SimpleNamespace(
        load=lambda: {
            "finished_at": f"{TODAY}T09:30:00",
            "results": [
                {"status": "成功"},
                {"status": "待验证"},
                {"status": "失败"},
            ],
        }
    )
    plugin.sign_settings = lambda: SimpleNamespace(
        enabled=True,
        time="09:30",
        notify=True,
        run_on_startup=False,
        fallback_enabled=True,
        fallback_time="21:45",
    )
    return plugin


def test_has_unsigned_today_counts_only_enabled_accounts() -> None:
    """兜底只看启用账号里有没有当天尚未签到的，停用账号不触发补跑。"""

    plugin = _make_plugin(_FakeConfig())
    plugin._facade = _Facade((_account(True, TODAY), _account(False)))
    assert plugin.has_unsigned_today() is False

    plugin._facade = _Facade((_account(True, TODAY), _account(True)))
    assert plugin.has_unsigned_today() is True

    plugin._facade = _Facade(())
    assert plugin.has_unsigned_today() is False


def test_has_unsigned_today_assumes_pending_without_facade() -> None:
    """没有账号门面的测试/预览环境宁可多跑一轮，也不静默跳过兜底。"""

    plugin = _make_plugin(_FakeConfig())
    assert plugin.has_unsigned_today() is True


def test_legacy_late_sign_time_disables_default_fallback() -> None:
    """旧配置只有晚于默认兜底的签到时间时，不展示一个永远不会执行的兜底。"""

    legacy = SignFlowConfig.model_validate({"Sign": {"Time": "23:00"}})
    assert legacy.Sign.FallbackEnabled is False
    assert legacy.Sign.FallbackTime == "22:00"

    explicit = SignFlowConfig.model_validate(
        {"Sign": {"Time": "23:00", "FallbackEnabled": True, "FallbackTime": "22:00"}}
    )
    assert explicit.Sign.FallbackEnabled is True

    normal = SignFlowConfig.model_validate({"Sign": {"Time": "08:00"}})
    assert normal.Sign.FallbackEnabled is True


def _report_plugin(results: list[dict[str, object]], finished: str = "") -> Plugin:
    plugin = _make_plugin(_FakeConfig())
    plugin._facade = _Facade((_account(True),))
    payload = {
        "finished_at": finished or f"{TODAY}T08:00:00",
        "results": results,
    }
    plugin._reports = SimpleNamespace(load=lambda: payload)
    return plugin


def test_fallback_plan_only_retries_retryable_failures() -> None:
    """待验证/跳过不自动重试；有可重试失败时只跳过待验证平台。"""

    pending_only = _report_plugin(
        [{"account_uid": "uid", "platform": "森空岛", "status": "待验证"}]
    )
    assert pending_only._fallback_plan() == (False, set(), {})
    assert pending_only.has_unsigned_today() is False

    skipped_only = _report_plugin(
        [{"account_uid": "uid", "platform": "森空岛", "status": "跳过"}]
    )
    assert skipped_only._fallback_plan() == (False, set(), {})

    optional_only = _report_plugin(
        [
            {
                "account_uid": "uid",
                "platform": "米游社",
                "status": "失败",
                "_optional": True,
            }
        ]
    )
    # 米游币等可选阶段失败不应单独触发兜底。
    assert optional_only._fallback_plan() == (False, set(), {})

    mixed = _report_plugin(
        [
            {"account_uid": "uid", "platform": "森空岛", "status": "待验证"},
            {"account_uid": "uid", "platform": "米游社", "status": "失败"},
        ]
    )
    assert mixed._fallback_plan() == (True, {"uid"}, {"uid": {"森空岛"}})
    assert mixed.has_unsigned_today() is True

    # 必做失败与可选待验证在同一平台：不能把该平台整块跳过，只重试失败平台。
    same_platform = _report_plugin(
        [
            {"account_uid": "uid", "platform": "米游社", "status": "失败"},
            {
                "account_uid": "uid",
                "platform": "米游社",
                "status": "待验证",
                "_optional": True,
            },
            {"account_uid": "uid", "platform": "森空岛", "status": "成功"},
        ]
    )
    assert same_platform._fallback_plan() == (
        True,
        {"uid"},
        {"uid": {"森空岛"}},
    )

    stale = _report_plugin(
        [{"account_uid": "uid", "platform": "森空岛", "status": "失败"}],
        finished="2000-01-01T08:00:00",
    )
    # 过期报告不能证明今天尝试过；未签到账号仍需兜底。
    assert stale._fallback_plan() == (True, {"uid"}, {})


def test_run_sign_in_fallback_passes_skip_platforms() -> None:
    """兜底补跑把待验证平台清单传给签到门面，普通调用不带这些参数。"""

    plugin = _report_plugin(
        [
            {"account_uid": "uid", "platform": "森空岛", "status": "待验证"},
            {"account_uid": "uid", "platform": "米游社", "status": "失败"},
        ]
    )
    plugin._reports = SimpleNamespace(
        load=plugin._reports.load, save=lambda results: None
    )
    captured: list[dict[str, object]] = []

    class _Sign:
        async def run(
            self,
            force: bool = False,
            *,
            wait: bool = False,
            retry_failed: bool = False,
            retry_accounts: set[str] | None = None,
            skip_platforms: dict[str, set[str]] | None = None,
            previous_results: list[dict[str, object]] | None = None,
        ):
            captured.append(
                {
                    "force": force,
                    "wait": wait,
                    "retry_failed": retry_failed,
                    "retry_accounts": retry_accounts,
                    "skip_platforms": skip_platforms,
                    "previous_results": previous_results,
                }
            )
            return []

    async def _sync() -> bool:
        return True

    plugin._sign = _Sign()
    plugin._sync_tool_snapshot = _sync

    asyncio.run(plugin.run_sign_in(wait=True, retry_failed=True))

    assert captured == [
        {
            "force": False,
            "wait": True,
            "retry_failed": True,
            "retry_accounts": {"uid"},
            "skip_platforms": {"uid": {"森空岛"}},
            "previous_results": [
                {"account_uid": "uid", "platform": "森空岛", "status": "待验证"},
                {"account_uid": "uid", "platform": "米游社", "status": "失败"},
            ],
        }
    ]

    captured.clear()
    asyncio.run(plugin.run_sign_in(wait=True))
    assert captured == [
        {
            "force": False,
            "wait": True,
            "retry_failed": False,
            "retry_accounts": None,
            "skip_platforms": None,
            "previous_results": None,
        }
    ]


def test_fallback_plan_only_selects_accounts_with_retryable_failure() -> None:
    """A 全跳过、B 失败时只补跑 B；A 不应因为别处失败被捎带查询。"""

    plugin = _make_plugin(_FakeConfig())
    plugin._facade = _Facade(
        (
            _account(True, uid="uid-a"),
            _account(True, uid="uid-b"),
            _account(True, TODAY, uid="uid-c"),
        )
    )
    payload = {
        "finished_at": f"{TODAY}T08:00:00",
        "results": [
            {"account_uid": "uid-a", "platform": "森空岛", "status": "跳过"},
            {"account_uid": "uid-b", "platform": "米游社", "status": "失败"},
            {"account_uid": "uid-c", "platform": "森空岛", "status": "成功"},
        ],
    }
    plugin._reports = SimpleNamespace(load=lambda: payload)
    assert plugin._fallback_plan() == (True, {"uid-b"}, {})


def test_report_merge_keeps_other_accounts_results() -> None:
    """本轮只更新 B 时，保存报告不能丢掉同日 A 的旧结果。"""

    plugin = _make_plugin(_FakeConfig())
    old = [
        {"account_uid": "uid-a", "platform": "森空岛", "status": "跳过"},
        {"account_uid": "uid-b", "platform": "米游社", "status": "失败"},
    ]
    saved: list[dict[str, object]] = []
    plugin._reports = SimpleNamespace(
        load=lambda: {"finished_at": f"{TODAY}T08:00:00", "results": old},
        save=lambda results: saved.extend(results),
    )

    plugin._save_round_results(
        [{"account_uid": "uid-b", "platform": "米游社", "status": "成功"}]
    )

    assert {
        (item["account_uid"], item["platform"], item["status"]) for item in saved
    } == {
        ("uid-a", "森空岛", "跳过"),
        ("uid-b", "米游社", "成功"),
    }


def test_report_merge_replaces_only_run_platform() -> None:
    """同账号重跑某平台时用新结果替换旧失败，其它平台旧结果保留。"""

    plugin = _make_plugin(_FakeConfig())
    old = [
        {"account_uid": "uid-1", "platform": "森空岛", "status": "成功"},
        {"account_uid": "uid-1", "platform": "米游社", "status": "失败"},
    ]
    saved: list[dict[str, object]] = []
    plugin._reports = SimpleNamespace(
        load=lambda: {"finished_at": f"{TODAY}T08:00:00", "results": old},
        save=lambda results: saved.extend(results),
    )

    plugin._save_round_results(
        [{"account_uid": "uid-1", "platform": "米游社", "status": "成功"}]
    )

    assert {(item["platform"], item["status"]) for item in saved} == {
        ("森空岛", "成功"),
        ("米游社", "成功"),
    }


def test_fallback_noop_after_manual_completes_does_not_overwrite() -> None:
    """等锁期间手动轮已完成当天签到：兜底静默返回，不请求也不覆盖报告。"""

    plugin = _make_plugin(_FakeConfig())
    plugin._facade = _Facade((_account(True, TODAY),))
    plugin._reports = SimpleNamespace(
        load=lambda: {
            "finished_at": f"{TODAY}T08:00:00",
            "results": [{"account_uid": "uid", "platform": "森空岛", "status": "成功"}],
        },
        save=lambda results: (_ for _ in ()).throw(AssertionError("不应保存旧结果")),
    )

    class _NeverRun:
        async def run(self, *args, **kwargs):
            raise AssertionError("当天已签完不应再请求签到")

    async def _sync() -> bool:
        return True

    plugin._sign = _NeverRun()
    plugin._sync_tool_snapshot = _sync

    assert asyncio.run(plugin.run_sign_in(wait=True, retry_failed=True)) == []


def test_fallback_empty_round_does_not_save_report() -> None:
    """A 已签、B 未配置服务：兜底拿到空结果时不刷新日报、不触发通知。"""

    plugin = _make_plugin(_FakeConfig())
    plugin._facade = _Facade(
        (
            _account(True, TODAY, uid="uid-a"),
            _account(True, uid="uid-b"),
        )
    )
    saved: list[dict[str, object]] = []
    plugin._reports = SimpleNamespace(
        load=lambda: {
            "finished_at": f"{TODAY}T08:00:00",
            "results": [
                {"account_uid": "uid-a", "platform": "森空岛", "status": "成功"}
            ],
        },
        save=lambda results: saved.extend(results),
    )
    captured: dict[str, object] = {}

    class _Sign:
        async def run(
            self,
            force: bool = False,
            *,
            wait: bool = False,
            retry_failed: bool = False,
            retry_accounts: set[str] | None = None,
            skip_platforms: dict[str, set[str]] | None = None,
            previous_results: list[dict[str, object]] | None = None,
        ):
            captured.update(
                {
                    "retry_failed": retry_failed,
                    "retry_accounts": retry_accounts,
                    "previous_results": previous_results,
                }
            )
            return []

    async def _sync() -> bool:
        return True

    plugin._sign = _Sign()
    plugin._sync_tool_snapshot = _sync

    assert asyncio.run(plugin.run_sign_in(wait=True, retry_failed=True)) == []
    assert captured["retry_failed"] is True
    assert captured["retry_accounts"] == {"uid-b"}
    assert saved == []


def test_snapshot_values_count_enabled_accounts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """快照按「启用账号的当天完成数」统计，报告只提供最近一轮分档。"""

    plugin = _snapshot_plugin(monkeypatch)

    values = plugin._snapshot_values()

    assert values is not None
    assert values["Date"] == TODAY
    assert values["Time"] == "09:30"
    assert values["AutoSign"] is True
    assert values["FallbackEnabled"] is True
    assert values["FallbackTime"] == "21:45"
    assert values["Accounts"] == 3
    assert values["EnabledAccounts"] == 2
    assert values["SignedToday"] == 1
    assert values["LastRun"] == f"{TODAY} 09:30"
    assert values["LastDate"] == TODAY
    assert values["LastStatus"] == "成功 1，待验证 1，失败 1"
    assert values["LastFailed"] == 1
    assert values["LastPending"] == 1


class _Entry(SignFlowTool):
    """真实工具配置子类：绕过宿主激活，只记录 update 写入。"""

    writes: ClassVar[list[tuple[SignFlowTool, bool]]] = []

    async def update(self, other, *, check_visibility: bool = True) -> None:
        assert isinstance(other, SignFlowTool)
        type(self).writes.append((other, check_visibility))
        for name in other.model_fields_set:
            setattr(self, name, getattr(other, name))


def test_snapshot_write_updates_tool_tag(monkeypatch: pytest.MonkeyPatch) -> None:
    """快照写入隐藏字段后，宿主读取的 TAG 立刻变成最新状态。"""

    plugin = _snapshot_plugin(monkeypatch)
    entry = _Entry()
    _Entry.writes = []
    calls = 0

    @asynccontextmanager
    async def _transaction():
        yield

    monkeypatch.setattr(
        plugin_module, "config_manager", SimpleNamespace(transaction=_transaction)
    )
    plugin._extension_runtime = SimpleNamespace(instances=lambda: (entry,))
    original_sync = plugin._sync_tool_snapshot

    async def scenario() -> None:
        nonlocal calls
        assert await original_sync() is True
        calls += 1
        assert _tag_text(entry) == ("签到异常 1", "red")
        assert entry.compute_status_summary() == (
            "今日已签到 1/2 个启用账号。最近一轮有 1 项失败。"
        )
        # 快照未变化时第二次同步不再写工具配置，避免无谓的界面刷新。
        assert await original_sync() is True
        calls += 1

    asyncio.run(scenario())

    assert calls == 2
    assert len(_Entry.writes) == 1
    assert _Entry.writes[0][1] is False


def test_snapshot_failure_is_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    """账号存储读失败只记日志，不能让签到成功后的收尾报错。"""

    plugin = _snapshot_plugin(monkeypatch)
    plugin._facade = _Facade(error=RuntimeError("账号文件损坏"))

    assert asyncio.run(plugin._sync_tool_snapshot()) is False


def test_snapshot_loop_retries_until_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """一次同步失败或工具配置未就绪后要继续退避重试，不能永久停在旧 TAG。"""

    plugin = _make_plugin()
    attempts: list[int] = []
    done = asyncio.Event()

    async def _flaky_sync() -> bool:
        attempts.append(len(attempts) + 1)
        if len(attempts) >= 3:
            done.set()
            return True
        return False

    plugin._sync_tool_snapshot = _flaky_sync
    monkeypatch.setattr(plugin_module, "_SNAPSHOT_RETRY_SECONDS", 0.01)
    monkeypatch.setattr(plugin_module, "_SNAPSHOT_RETRY_MAX_SECONDS", 0.02)

    async def scenario() -> None:
        task = asyncio.create_task(plugin._snapshot_loop())
        try:
            plugin._request_snapshot_sync()
            await asyncio.wait_for(done.wait(), 3)
            assert len(attempts) == 3
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    asyncio.run(scenario())


def test_snapshot_skips_locked_tool_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    """工具配置被锁定时不写入快照，也不能把锁冲突当成同步失败反复刷日志。"""

    plugin = _snapshot_plugin(monkeypatch)
    entry = _Entry()
    _Entry.writes = []
    monkeypatch.setattr(type(entry), "is_locked", property(lambda self: True))

    @asynccontextmanager
    async def _transaction():
        yield

    monkeypatch.setattr(
        plugin_module, "config_manager", SimpleNamespace(transaction=_transaction)
    )
    plugin._extension_runtime = SimpleNamespace(instances=lambda: (entry,))

    # 锁定期间不写入，但返回 False 让快照循环继续退避重试，解锁后补写 TAG。
    assert asyncio.run(plugin._sync_tool_snapshot()) is False
    assert _Entry.writes == []


def test_fail_cleanup_stops_scheduler_and_snapshot_worker() -> None:
    """启用中途失败时宿主只调 on_fail_cleanup，必须收掉已启动的后台任务。"""

    plugin = _make_plugin()
    stopped: list[bool] = []

    async def _stop_scheduler() -> None:
        stopped.append(True)

    plugin._scheduler = SimpleNamespace(stop=_stop_scheduler)

    async def scenario() -> None:
        plugin._snapshot_task = asyncio.create_task(asyncio.sleep(60))
        await plugin.on_fail_cleanup(None, None, RuntimeError("启用失败"))
        assert plugin._snapshot_task is None
        assert stopped == [True]

    asyncio.run(scenario())


def test_snapshot_worker_stop_is_idempotent() -> None:
    """停用、卸载、拆卸重复调用都能安全收掉快照后台任务。"""

    plugin = _make_plugin()

    async def scenario() -> None:
        plugin._snapshot_task = asyncio.create_task(asyncio.sleep(60))
        await plugin._stop_snapshot_worker()
        assert plugin._snapshot_task is None
        await plugin._stop_snapshot_worker()

    asyncio.run(scenario())


def test_facade_change_callback_is_not_fatal(tmp_path) -> None:
    """账号写入触发快照回调；回调故障不能拖垮账号创建。"""

    seen: list[str] = []

    def _on_change() -> None:
        seen.append("changed")

    facade = CommunityFacade(
        store=AccountsStore(tmp_path / "accounts.json"), on_change=_on_change
    )
    facade.create_account("主号")
    assert seen == ["changed"]

    def _broken() -> None:
        raise RuntimeError("回调故障")

    facade = CommunityFacade(
        store=AccountsStore(tmp_path / "broken.json"), on_change=_broken
    )
    created = facade.create_account("备用")
    assert created.name == "备用"


def test_sign_group_is_hidden_from_plugin_settings() -> None:
    """签到设置只留在工具页工作台，插件设置页不再重复展示 Sign 分组。"""

    for name in ("Sign", "Cache", "Handoff"):
        markers = SignFlowConfig.model_fields[name].metadata
        assert any(
            getattr(marker, "visibility", None) is UiVisibility.HIDE
            for marker in markers
        ), name
