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
"""签到门面契约：跳过判据、凭据回写失败、完成日期标记与平台合流。

平台协议实现与凭据字段清单留在宿主，签到编排（账号遍历、并发、回写与完成
日期）已并入核心插件，这里用假门面只钉住插件自己的判断：哪些账号该跑、
凭据写回失败怎么呈现、什么时候记完成日期。真实的网络签到流程成本太高且
依赖账号，不在这里覆盖。
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

import pytest
import signflow.sign as sign_module
from auto_mas_core.host.utils import UTC8
from signflow.games import GameOption
from signflow.sign import SignFacade, all_enabled_platforms_signed

TODAY = datetime.now(tz=UTC8).strftime("%Y-%m-%d")


class _FakeProvider:
    """签到注册表条目里签到侧真正会用到的那几个字段。"""

    def __init__(
        self,
        token_field: str,
        log_name: str,
        *,
        platform_id: str | None = None,
        games: tuple[object, ...] = (),
    ) -> None:
        self.token_field = token_field
        self.log_name = log_name
        self.platform_id = platform_id or token_field
        self.games = games


class _FakeRun:
    """`run_provider` 的返回值形状。"""

    def __init__(
        self,
        *,
        results: list[dict[str, object]] | None = None,
        platforms: tuple[str, ...] = (),
        credential_updates: dict[str, str] | None = None,
    ) -> None:
        self.results = list(results or [])
        self.platforms = platforms
        self.credential_updates = dict(credential_updates or {})


class _FakeAccount:
    """账号门面投影；字段名与 CommunityAccount 一致。"""

    def __init__(
        self,
        uid: str,
        *,
        name: str = "主号",
        enabled: bool = True,
        tokens: dict[str, str] | None = None,
        last_signed_on: str = "",
        last_attempt_on: str = "",
        game_switches: dict[str, bool] | None = None,
        device_id: str = "",
        device_fp: str = "",
        coin_blocked_on: str = "",
    ) -> None:
        self.uid = uid
        self.name = name
        self.enabled = enabled
        self.tokens = dict(tokens or {})
        self.last_signed_on = last_signed_on
        self.last_attempt_on = last_attempt_on
        self.game_switches = dict(game_switches or {})
        self.device_id = device_id
        self.device_fp = device_fp
        self.coin_blocked_on = coin_blocked_on


class _FakeCommunity:
    """只实现签到用到的四个方法，写回落到自己的账本上而不是真配置。"""

    def __init__(self, accounts: list[_FakeAccount]) -> None:
        self._accounts = list(accounts)
        self.saved: list[tuple[str, str, str]] = []
        self.marked: list[str] = []
        self.attempted: list[str] = []
        self.save_error: Exception | None = None

    def accounts(self) -> tuple[_FakeAccount, ...]:
        return tuple(self._accounts)

    def account(self, account_uid: str) -> _FakeAccount | None:
        for item in self._accounts:
            if item.uid == account_uid:
                return item
        return None

    async def save_credential(self, account_uid: str, field: str, value: str) -> None:
        if self.save_error is not None:
            raise self.save_error
        self.saved.append((account_uid, field, value))
        # 真实写回会让下次投影读到新值，这里同步一份，收尾重读才走得通。
        target = self.account(account_uid)
        if target is not None:
            target.tokens[field] = value

    async def mark_signed(self, account_uid: str) -> None:
        self.marked.append(account_uid)

    async def mark_attempted(self, account_uid: str) -> None:
        self.attempted.append(account_uid)


def _install(
    monkeypatch: Any,
    providers: list[_FakeProvider],
    runs: dict[str, _FakeRun],
) -> list[tuple[str, str]]:
    """把门面依赖的注册表与执行器换成假实现，返回 provider 调用记录。"""

    calls: list[tuple[str, str, frozenset[str] | None]] = []

    async def fake_run(
        provider: _FakeProvider,
        token: str,
        *,
        account_name: str,
        account_uid: str,
        on_credential_update: Any = None,
        on_platforms_resolved: Any = None,
        coin_enabled: bool = False,
        coin_blocked_on: str = "",
        on_coin_blocked: Any = None,
        device_id: str = "",
        device_fp: str = "",
        enabled_games: frozenset[str] | None = None,
    ) -> _FakeRun:
        calls.append((provider.token_field, token, enabled_games))
        run = runs[provider.token_field]
        if on_platforms_resolved is not None:
            await on_platforms_resolved(run.platforms)
        if on_credential_update is not None:
            for field, value in run.credential_updates.items():
                try:
                    await on_credential_update(field, value)
                except RuntimeError:
                    # 真实执行器会吞掉回调里的写回异常，把它留给编排层的
                    # 收尾兜底；假执行器保持同一行为，否则测出来的是
                    # 「异常怎么冒泡」而不是「失败怎么被记录」。
                    continue
        return run

    monkeypatch.setattr(sign_module, "get_community_sign_providers", lambda: providers)
    monkeypatch.setattr(sign_module, "run_provider", fake_run)
    return calls


def test_skips_disabled_account(monkeypatch: Any) -> None:
    """停用的账号既不请求上游也不写回，避免给已关掉的账号发请求。"""

    community = _FakeCommunity(
        [_FakeAccount("uid-1", enabled=False, tokens={"SklandToken": "t"})]
    )
    calls = _install(
        monkeypatch,
        [_FakeProvider("SklandToken", "森空岛")],
        {"SklandToken": _FakeRun(platforms=("森空岛",))},
    )

    results = asyncio.run(SignFacade(community).run())

    assert results == []
    assert calls == []
    assert community.marked == []


def test_skips_account_signed_today_unless_forced(monkeypatch: Any) -> None:
    """自动签到跳过今日已签账号，手动签到（force）仍然重跑一遍。"""

    account = _FakeAccount("uid-1", tokens={"SklandToken": "t"}, last_signed_on=TODAY)
    community = _FakeCommunity([account])
    calls = _install(
        monkeypatch,
        [_FakeProvider("SklandToken", "森空岛")],
        {"SklandToken": _FakeRun(platforms=("森空岛",))},
    )

    assert asyncio.run(SignFacade(community).run()) == []
    assert calls == []

    asyncio.run(SignFacade(community).run(force=True))
    assert calls == [("SklandToken", "t", None)]


def test_cloud_genshin_reuses_miyoushe_cookie(monkeypatch: Any) -> None:
    """云原神没有独立凭据时，用本轮米游社 Cookie 换取临时凭据。"""

    cookie = "account_id=1; cookie_token=token"
    community = _FakeCommunity(
        [_FakeAccount("uid-1", tokens={"MiyousheToken": cookie})]
    )
    calls = _install(
        monkeypatch,
        [
            _FakeProvider("MiyousheToken", "米游社"),
            _FakeProvider("CloudGenshinToken", "云原神"),
        ],
        {
            "MiyousheToken": _FakeRun(platforms=("米游社",)),
            "CloudGenshinToken": _FakeRun(platforms=("米游社",)),
        },
    )

    asyncio.run(SignFacade(community).run())

    # 云原神拿到的必须是米游社 Cookie 原文，而不是空串。
    assert any(call[:2] == ("CloudGenshinToken", cookie) for call in calls)


def test_credential_save_failure_becomes_visible_result(monkeypatch: Any) -> None:
    """凭据刷新后写回失败要在结果里留一条，而不是只在日志里消失。"""

    community = _FakeCommunity([_FakeAccount("uid-1", tokens={"SklandToken": "old"})])
    community.save_error = RuntimeError("disk full")
    _install(
        monkeypatch,
        [_FakeProvider("SklandToken", "森空岛")],
        {
            "SklandToken": _FakeRun(
                platforms=("森空岛",), credential_updates={"SklandToken": "new"}
            )
        },
    )

    results = asyncio.run(SignFacade(community).run())

    assert community.saved == []
    failure = [
        item
        for item in results
        if str(item.get("reason") or "").startswith("刷新凭据已生成")
    ]
    assert len(failure) == 1
    assert failure[0]["status"] == "失败"
    assert failure[0]["game"] == "森空岛凭据"
    assert failure[0]["platform"] == "森空岛"
    assert failure[0]["account_uid"] == "uid-1"


def test_auto_failure_records_attempt_not_completion(monkeypatch: Any) -> None:
    """早上自动轮失败只记「今天试过」，不能把未完成写进签到完成日期。"""

    community = _FakeCommunity([_FakeAccount("uid-1", tokens={"SklandToken": "t"})])
    _install(
        monkeypatch,
        [_FakeProvider("SklandToken", "森空岛")],
        {
            "SklandToken": _FakeRun(
                results=[
                    {
                        "account": "主号/森空岛",
                        "account_uid": "uid-1",
                        "game": "明日方舟",
                        "platform": "森空岛",
                        "status": "失败",
                        "reason": "登录失效",
                    }
                ],
                platforms=("森空岛",),
            )
        },
    )

    asyncio.run(SignFacade(community).run())

    assert community.marked == []
    assert community.attempted == ["uid-1"]


def test_auto_attempt_today_skips_next_normal_run(monkeypatch: Any) -> None:
    """普通自动轮看到今天已尝试就跳过，避免反复请求；手动强制重签不受限。"""

    account = _FakeAccount("uid-1", tokens={"SklandToken": "t"}, last_attempt_on=TODAY)
    community = _FakeCommunity([account])
    calls = _install(
        monkeypatch,
        [_FakeProvider("SklandToken", "森空岛")],
        {"SklandToken": _FakeRun(platforms=("森空岛",))},
    )

    assert asyncio.run(SignFacade(community).run()) == []
    assert calls == []

    asyncio.run(SignFacade(community).run(force=True))
    assert calls == [("SklandToken", "t", None)]


def test_fallback_retry_ignores_attempt_marker_and_skips_pending(
    monkeypatch: Any,
) -> None:
    """兜底只重跑失败平台：今天试过可以再试，上次待验证的平台不重复请求。"""

    account = _FakeAccount(
        "uid-1",
        tokens={"SklandToken": "sk", "MiyousheToken": "mi"},
        last_attempt_on=TODAY,
    )
    community = _FakeCommunity([account])
    calls = _install(
        monkeypatch,
        [
            _FakeProvider("SklandToken", "森空岛"),
            _FakeProvider("MiyousheToken", "米游社"),
        ],
        {
            "SklandToken": _FakeRun(platforms=("森空岛",)),
            "MiyousheToken": _FakeRun(platforms=("米游社",)),
        },
    )

    asyncio.run(
        SignFacade(community).run(
            retry_failed=True,
            skip_platforms={"uid-1": {"森空岛"}},
        )
    )

    assert [call[0] for call in calls] == ["MiyousheToken"]
    assert community.marked == []
    assert community.attempted == ["uid-1"]


def test_fallback_retry_only_runs_requested_accounts(monkeypatch: Any) -> None:
    """一个账号失败不能捎带重跑当天无需补签（如全跳过）的其它账号。"""

    skipped_account = _FakeAccount(
        "uid-a", tokens={"SklandToken": "a"}, last_attempt_on=TODAY
    )
    failed_account = _FakeAccount(
        "uid-b", tokens={"MiyousheToken": "b"}, last_attempt_on=TODAY
    )
    community = _FakeCommunity([skipped_account, failed_account])
    calls = _install(
        monkeypatch,
        [
            _FakeProvider("SklandToken", "森空岛"),
            _FakeProvider("MiyousheToken", "米游社"),
        ],
        {
            "SklandToken": _FakeRun(
                results=[
                    {
                        "account_uid": "uid-a",
                        "platform": "森空岛",
                        "status": "跳过",
                    }
                ],
                platforms=("森空岛",),
            ),
            "MiyousheToken": _FakeRun(
                results=[
                    {
                        "account_uid": "uid-b",
                        "platform": "米游社",
                        "status": "成功",
                    }
                ],
                platforms=("米游社",),
            ),
        },
    )

    asyncio.run(
        SignFacade(community).run(
            retry_failed=True,
            retry_accounts={"uid-b"},
            previous_results=[
                {
                    "account_uid": "uid-a",
                    "platform": "森空岛",
                    "status": "跳过",
                },
                {
                    "account_uid": "uid-b",
                    "platform": "米游社",
                    "status": "失败",
                },
            ],
        )
    )

    assert [call[0] for call in calls] == ["MiyousheToken"]
    assert community.marked == ["uid-b"]
    assert community.attempted == []


def test_fallback_merges_previous_platforms_for_completion(
    monkeypatch: Any,
) -> None:
    """兜底跳过已完成平台后，仍按当天合并结果判断完成并保留旧结果。"""

    previous = [
        {
            "account": "主号/森空岛",
            "account_uid": "uid-1",
            "game": "明日方舟",
            "platform": "森空岛",
            "status": "成功",
            "reason": "",
        },
        {
            "account": "主号/米游社",
            "account_uid": "uid-1",
            "game": "原神",
            "platform": "米游社",
            "status": "失败",
            "reason": "网络错误",
        },
    ]
    account = _FakeAccount(
        "uid-1",
        tokens={"SklandToken": "sk", "MiyousheToken": "mi"},
        last_attempt_on=TODAY,
    )
    community = _FakeCommunity([account])
    calls = _install(
        monkeypatch,
        [
            _FakeProvider("SklandToken", "森空岛"),
            _FakeProvider("MiyousheToken", "米游社"),
        ],
        {
            "SklandToken": _FakeRun(
                results=[
                    {
                        "account_uid": "uid-1",
                        "platform": "森空岛",
                        "status": "成功",
                    }
                ],
                platforms=("森空岛",),
            ),
            "MiyousheToken": _FakeRun(
                results=[
                    {
                        "account": "主号/原神",
                        "account_uid": "uid-1",
                        "game": "原神",
                        "platform": "米游社",
                        "status": "成功",
                        "reason": "",
                    }
                ],
                platforms=("米游社",),
            ),
        },
    )

    results = asyncio.run(
        SignFacade(community).run(
            retry_failed=True,
            retry_accounts={"uid-1"},
            skip_platforms={"uid-1": {"森空岛"}},
            previous_results=previous,
        )
    )

    # 只重跑失败平台；另一平台的旧成功结果保留，合并后判为完成。
    assert [call[0] for call in calls] == ["MiyousheToken"]
    assert community.marked == ["uid-1"]
    assert community.attempted == []
    # 返回值只包含本轮实际请求的平台；旧平台结果留在原日报，由插件层合并保存。
    assert {(item["platform"], item["status"]) for item in results} == {
        ("米游社", "成功"),
    }


def test_fallback_keeps_unresolved_failure_across_platforms(
    monkeypatch: Any,
) -> None:
    """另一平台成功时，未解决的失败仍阻止账号被标成完成并留在报告里。"""

    previous = [
        {
            "account_uid": "uid-1",
            "platform": "森空岛",
            "status": "成功",
            "reason": "",
        },
        {
            "account_uid": "uid-1",
            "platform": "米游社",
            "status": "失败",
            "reason": "网络错误",
        },
    ]
    account = _FakeAccount(
        "uid-1",
        tokens={"SklandToken": "sk", "MiyousheToken": "mi"},
        last_attempt_on=TODAY,
    )
    community = _FakeCommunity([account])
    _install(
        monkeypatch,
        [
            _FakeProvider("SklandToken", "森空岛"),
            _FakeProvider("MiyousheToken", "米游社"),
        ],
        {
            "SklandToken": _FakeRun(platforms=("森空岛",)),
            "MiyousheToken": _FakeRun(
                results=[
                    {
                        "account_uid": "uid-1",
                        "platform": "米游社",
                        "status": "失败",
                        "reason": "仍然失败",
                    }
                ],
                platforms=("米游社",),
            ),
        },
    )

    results = asyncio.run(
        SignFacade(community).run(
            retry_failed=True,
            retry_accounts={"uid-1"},
            skip_platforms={"uid-1": {"森空岛"}},
            previous_results=previous,
        )
    )

    assert community.marked == []
    assert community.attempted == ["uid-1"]
    assert {(item["platform"], item["status"]) for item in results} == {
        ("米游社", "失败"),
    }


def test_fallback_returns_empty_when_no_account_has_work(monkeypatch: Any) -> None:
    """A 已签、B 无凭据可执行：兜底不产生新结果，调用方不得刷新报告或通知。"""

    signed = _FakeAccount(
        "uid-a",
        tokens={"SklandToken": "a"},
        last_signed_on=TODAY,
        last_attempt_on=TODAY,
    )
    empty = _FakeAccount("uid-b", tokens={}, last_attempt_on=TODAY)
    community = _FakeCommunity([signed, empty])
    calls = _install(
        monkeypatch,
        [_FakeProvider("SklandToken", "森空岛")],
        {"SklandToken": _FakeRun(platforms=("森空岛",))},
    )

    results = asyncio.run(
        SignFacade(community).run(
            retry_failed=True,
            retry_accounts={"uid-b"},
            previous_results=[
                {
                    "account_uid": "uid-a",
                    "platform": "森空岛",
                    "status": "成功",
                }
            ],
        )
    )

    assert results == []
    assert calls == []
    assert community.marked == []
    assert community.attempted == []


def test_auto_success_marks_completion_without_attempt(monkeypatch: Any) -> None:
    """全部平台完成后记签到日期，不再额外写尝试标记。"""

    community = _FakeCommunity([_FakeAccount("uid-1", tokens={"SklandToken": "t"})])
    _install(
        monkeypatch,
        [_FakeProvider("SklandToken", "森空岛")],
        {
            "SklandToken": _FakeRun(
                results=[
                    {
                        "account": "主号/森空岛",
                        "account_uid": "uid-1",
                        "game": "明日方舟",
                        "platform": "森空岛",
                        "status": "成功",
                        "reason": "",
                    }
                ],
                platforms=("森空岛",),
            )
        },
    )

    asyncio.run(SignFacade(community).run())

    assert community.marked == ["uid-1"]
    assert community.attempted == []


def test_forced_run_marks_signed_only_when_all_platforms_done(
    monkeypatch: Any,
) -> None:
    """手动签到只在全部平台完成后才记日期，失败时保留重试入口。"""

    community = _FakeCommunity([_FakeAccount("uid-1", tokens={"SklandToken": "t"})])
    _install(
        monkeypatch,
        [_FakeProvider("SklandToken", "森空岛")],
        {
            "SklandToken": _FakeRun(
                results=[
                    {
                        "account": "主号/森空岛",
                        "account_uid": "uid-1",
                        "game": "明日方舟",
                        "platform": "森空岛",
                        "status": "失败",
                        "reason": "登录失效",
                    }
                ],
                platforms=("森空岛",),
            )
        },
    )

    asyncio.run(SignFacade(community).run(force=True))
    assert community.marked == []


def test_forced_run_marks_signed_when_no_roles_skip_accompanies_success(
    monkeypatch: Any,
) -> None:
    """只绑方舟、两项都开：终末地确认无角色，不该让强制重签漏记今日完成。"""

    community = _FakeCommunity([_FakeAccount("uid-1", tokens={"SklandToken": "t"})])
    _install(
        monkeypatch,
        [_FakeProvider("SklandToken", "森空岛")],
        {
            "SklandToken": _FakeRun(
                results=[
                    {
                        "account": "主号/方舟(1)",
                        "account_uid": "uid-1",
                        "game": "明日方舟",
                        "platform": "森空岛",
                        "status": "成功",
                        "reason": "",
                    },
                    {
                        "account": "主号/终末地",
                        "account_uid": "uid-1",
                        "game": "终末地",
                        "platform": "森空岛",
                        "status": "跳过",
                        "reason": "没有可签到的角色（未绑定或该游戏已关闭）",
                    },
                ],
                platforms=("森空岛",),
            )
        },
    )

    asyncio.run(SignFacade(community).run(force=True))

    assert community.marked == ["uid-1"]


def test_all_skips_are_not_counted_as_signed() -> None:
    """整平台都是「跳过」时没有真正签到，不能记成当天已完成。"""

    results: list[dict[str, object]] = [
        {
            "account_uid": "uid-1",
            "platform": "森空岛",
            "status": "跳过",
        }
    ]

    assert not all_enabled_platforms_signed(
        results, account_uid="uid-1", enabled_platforms=["森空岛"]
    )


def test_channel_disabled_skip_does_not_block_platform_completion() -> None:
    """关闭某个渠道（如云原神）留下的跳过，不能否决同平台已成功的游戏。"""

    results: list[dict[str, object]] = [
        {
            "account_uid": "uid-1",
            "platform": "米游社",
            "game": "原神",
            "status": "成功",
        },
        {
            "account_uid": "uid-1",
            "platform": "米游社",
            "game": "云原神",
            "status": "跳过",
            "reason": "已关闭云原神的签到",
        },
    ]

    assert all_enabled_platforms_signed(
        results, account_uid="uid-1", enabled_platforms=["米游社"]
    )


def test_rows_without_uid_do_not_match_any_account() -> None:
    """没有账号 UID 的结果对不上任何账号：归一化必须补，否则强制重签会漏记。"""

    results: list[dict[str, object]] = [
        {"account": "主号/原神", "platform": "米游社", "status": "成功"}
    ]

    assert not all_enabled_platforms_signed(
        results, account_uid="uid-1", enabled_platforms=["米游社"]
    )


def test_no_configured_credential_yields_no_results(monkeypatch: Any) -> None:
    """账号存在但一个凭据都没填时直接跳过，不产生占位结果。"""

    community = _FakeCommunity([_FakeAccount("uid-1")])
    calls = _install(
        monkeypatch,
        [_FakeProvider("SklandToken", "森空岛")],
        {"SklandToken": _FakeRun(platforms=("森空岛",))},
    )

    assert asyncio.run(SignFacade(community).run()) == []
    assert calls == []


def test_all_enabled_platforms_signed_requires_every_platform() -> None:
    """完成判据按平台逐个核对，缺一条结果或任一条未完成都算没签完。"""

    results: list[dict[str, object]] = [
        {"account_uid": "uid-1", "platform": "森空岛", "status": "成功"},
        {"account_uid": "uid-1", "platform": "米游社", "status": "失败"},
        # 其它账号的结果不参与本账号判定。
        {"account_uid": "uid-2", "platform": "库街区", "status": "成功"},
    ]

    assert not all_enabled_platforms_signed(
        results, account_uid="uid-1", enabled_platforms=["森空岛", "米游社"]
    )
    assert all_enabled_platforms_signed(
        results, account_uid="uid-2", enabled_platforms=["库街区"]
    )
    # 一个平台都没跑过时不能算完成，否则会误记当天签到。
    assert not all_enabled_platforms_signed(
        results, account_uid="uid-1", enabled_platforms=[]
    )


def test_disabled_games_are_filtered_out_of_provider_run(monkeypatch: Any) -> None:
    """只把账号开启的游戏 ID 交给平台执行器，关闭的游戏不再发请求。"""

    provider = _FakeProvider(
        "MiyousheToken",
        "米游社",
        platform_id="miyoushe",
        games=(GameOption("hk4e_cn", "原神"), GameOption("nap_cn", "绝区零")),
    )
    account = _FakeAccount(
        "uid-1",
        tokens={"MiyousheToken": "cookie"},
        game_switches={"miyoushe:nap_cn": False},
    )
    calls = _install(
        monkeypatch,
        [provider],
        {"MiyousheToken": _FakeRun(platforms=("米游社",))},
    )

    asyncio.run(SignFacade(_FakeCommunity([account])).run())

    assert calls == [("MiyousheToken", "cookie", frozenset({"hk4e_cn"}))]


def test_all_games_disabled_skips_provider_entirely(monkeypatch: Any) -> None:
    """账号把某社区的游戏全关掉时，连凭据校验都不该发起。"""

    provider = _FakeProvider(
        "MiyousheToken",
        "米游社",
        platform_id="miyoushe",
        games=(GameOption("hk4e_cn", "原神"), GameOption("nap_cn", "绝区零")),
    )
    account = _FakeAccount(
        "uid-1",
        tokens={"MiyousheToken": "cookie"},
        game_switches={
            "miyoushe:hk4e_cn": False,
            "miyoushe:nap_cn": False,
        },
    )
    calls = _install(
        monkeypatch,
        [provider],
        {"MiyousheToken": _FakeRun(platforms=("米游社",))},
    )

    results = asyncio.run(SignFacade(_FakeCommunity([account])).run())

    assert results == []
    assert calls == []


def test_passes_coin_guard_and_device_fields_to_provider(monkeypatch: Any) -> None:
    """账号级熔断日期、设备字段与回写回调要传给平台执行器。"""

    captured: dict[str, Any] = {}

    async def fake_run(provider: _FakeProvider, token: str, **kwargs: Any) -> _FakeRun:
        captured.update(kwargs)
        return _FakeRun(platforms=("米游社",))

    monkeypatch.setattr(
        sign_module,
        "get_community_sign_providers",
        lambda: [_FakeProvider("MiyousheToken", "米游社", platform_id="miyoushe")],
    )
    monkeypatch.setattr(sign_module, "run_provider", fake_run)

    account = _FakeAccount(
        "uid-1",
        tokens={"MiyousheToken": "cookie"},
        device_id="device-id",
        device_fp="device-fp",
        coin_blocked_on=TODAY,
    )

    asyncio.run(SignFacade(_FakeCommunity([account])).run(force=True))

    assert captured["coin_blocked_on"] == TODAY
    assert captured["device_id"] == "device-id"
    assert captured["device_fp"] == "device-fp"
    assert callable(captured["on_coin_blocked"])


def test_provider_fan_out_is_bounded(monkeypatch: Any) -> None:
    """平台并发受信号量约束：账号再多也不会一轮把平台全部打满。"""
    providers = [_FakeProvider(f"Token{index}", f"平台{index}") for index in range(6)]
    tokens = {provider.token_field: "token" for provider in providers}
    community = _FakeCommunity([_FakeAccount("uid-1", tokens=tokens)])
    state = {"active": 0, "peak": 0}

    async def fake_run(provider: _FakeProvider, token: str, **kwargs: Any) -> _FakeRun:
        state["active"] += 1
        state["peak"] = max(state["peak"], state["active"])
        try:
            await asyncio.sleep(0.01)
        finally:
            state["active"] -= 1
        return _FakeRun(platforms=(provider.log_name,))

    monkeypatch.setattr(
        sign_module, "get_community_sign_providers", lambda: tuple(providers)
    )
    monkeypatch.setattr(sign_module, "run_provider", fake_run)

    asyncio.run(SignFacade(community).run())

    assert state["peak"] <= sign_module._MAX_CONCURRENT_PROVIDERS
    # 如果信号量写错成串行，peak 会是 1，这条能区分「限流」与「退化」。
    assert state["peak"] > 1


def test_run_rejects_concurrent_execution(monkeypatch: Any) -> None:
    """定时触发与手动签到撞车时，第二个请求快速失败，不并发跑同一批账号。"""

    gate = asyncio.Event()

    async def slow_run(provider: _FakeProvider, token: str, **kwargs: Any) -> _FakeRun:
        await gate.wait()
        return _FakeRun(
            results=[
                {
                    "account": "主号/Skland",
                    "account_uid": "uid-1",
                    "game": "森空岛",
                    "platform": "Skland",
                    "status": "成功",
                    "reward": "",
                    "reason": "",
                }
            ],
            platforms=("Skland",),
        )

    monkeypatch.setattr(
        sign_module,
        "get_community_sign_providers",
        lambda: [_FakeProvider("SklandToken", "森空岛")],
    )
    monkeypatch.setattr(sign_module, "run_provider", slow_run)

    facade = SignFacade(
        _FakeCommunity([_FakeAccount("uid-1", tokens={"SklandToken": "t"})])
    )

    async def scenario() -> None:
        first = asyncio.create_task(facade.run())
        await asyncio.sleep(0.05)
        with pytest.raises(ValueError, match="正在执行"):
            await facade.run()
        # 定时触发带 wait=True：排队等手头这轮跑完，而不是把今天让掉。
        waiter = asyncio.create_task(facade.run(wait=True))
        await asyncio.sleep(0.05)
        assert not waiter.done()
        gate.set()
        await first
        assert await waiter

    asyncio.run(scenario())


def test_fallback_keeps_pending_miyoushe_when_cloud_genshin_is_the_retry_channel(
    monkeypatch: Any,
) -> None:
    """早间米游社待验证、库街区和云原神失败：兜底只重试后两渠道，不冲掉待验证。"""

    previous = [
        {
            "account": "主号/原神",
            "account_uid": "uid-1",
            "game": "原神",
            "platform": "米游社",
            "status": "待验证",
            "reason": "需要人工验证",
        },
        {
            "account": "主号/云原神",
            "account_uid": "uid-1",
            "game": "云原神",
            "platform": "云原神",
            "status": "失败",
            "reason": "网络超时",
        },
        {
            "account": "主号/鸣潮",
            "account_uid": "uid-1",
            "game": "鸣潮",
            "platform": "库街区",
            "status": "失败",
            "reason": "网络超时",
        },
    ]
    account = _FakeAccount(
        "uid-1",
        tokens={"MiyousheToken": "cookie", "KuroToken": "kuro"},
        last_attempt_on=TODAY,
    )
    community = _FakeCommunity([account])
    calls = _install(
        monkeypatch,
        [
            _FakeProvider("MiyousheToken", "米游社", platform_id="miyoushe"),
            _FakeProvider("CloudGenshinToken", "云原神", platform_id="cloud_genshin"),
            _FakeProvider("KuroToken", "库街区", platform_id="kuro"),
        ],
        {
            "MiyousheToken": _FakeRun(platforms=("米游社",)),
            "CloudGenshinToken": _FakeRun(
                results=[
                    {
                        "account_uid": "uid-1",
                        "game": "云原神",
                        "platform": "云原神",
                        "status": "成功",
                    }
                ],
                platforms=("云原神",),
            ),
            "KuroToken": _FakeRun(
                results=[
                    {
                        "account_uid": "uid-1",
                        "game": "鸣潮",
                        "platform": "库街区",
                        "status": "成功",
                    }
                ],
                platforms=("库街区",),
            ),
        },
    )

    results = asyncio.run(
        SignFacade(community).run(
            retry_failed=True,
            retry_accounts={"uid-1"},
            skip_platforms={"uid-1": {"米游社"}},
            previous_results=previous,
        )
    )

    # 米游社渠道本身被跳过；云原神有独立渠道 ID，可以重跑但只产生自己的结果。
    assert [call[0] for call in calls] == ["CloudGenshinToken", "KuroToken"]
    assert {(row["platform"], row["status"]) for row in results} == {
        ("云原神", "成功"),
        ("库街区", "成功"),
    }
    assert community.marked == []
    assert community.attempted == ["uid-1"]


def test_fallback_ignores_history_for_platform_closed_today(monkeypatch: Any) -> None:
    """早间森空岛失败、晚间关闭它后库街区成功，不应再被旧失败阻止完成。"""

    previous = [
        {
            "account_uid": "uid-1",
            "platform": "森空岛",
            "status": "失败",
            "reason": "早间网络错误",
        },
        {
            "account_uid": "uid-1",
            "platform": "库街区",
            "status": "失败",
            "reason": "早间网络错误",
        },
    ]
    account = _FakeAccount(
        "uid-1",
        tokens={"SklandToken": "sk", "KuroToken": "kuro"},
        last_attempt_on=TODAY,
        game_switches={
            "skland:arknights": False,
            "skland:endfield": False,
        },
    )
    community = _FakeCommunity([account])
    calls = _install(
        monkeypatch,
        [
            _FakeProvider(
                "SklandToken",
                "森空岛",
                platform_id="skland",
                games=(GameOption("arknights", "明日方舟"),),
            ),
            _FakeProvider("KuroToken", "库街区", platform_id="kuro"),
        ],
        {
            "SklandToken": _FakeRun(platforms=("森空岛",)),
            "KuroToken": _FakeRun(
                results=[
                    {
                        "account_uid": "uid-1",
                        "platform": "库街区",
                        "status": "成功",
                    }
                ],
                platforms=("库街区",),
            ),
        },
    )

    results = asyncio.run(
        SignFacade(community).run(
            retry_failed=True,
            retry_accounts={"uid-1"},
            previous_results=previous,
        )
    )

    assert [call[0] for call in calls] == ["KuroToken"]
    assert community.marked == ["uid-1"]
    assert community.attempted == []
    assert {(row["platform"], row["status"]) for row in results} == {("库街区", "成功")}
