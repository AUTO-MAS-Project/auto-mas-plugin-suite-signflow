#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as
#   published by the Free Software Foundation, either version 3 of the
#   License, or (at your option) any later version.

"""便笺采集的账号代数失效、旧响应丢弃与缓存回收。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from signflow_notes import collector
from signflow_notes.collector import ActivityCollector


class _Community:
    def __init__(self) -> None:
        self._accounts = [
            SimpleNamespace(uid="old", enabled=True),
            SimpleNamespace(uid="new", enabled=True),
        ]
        self._revision = 1

    def revision(self) -> int:
        return self._revision

    def accounts(self) -> tuple[Any, ...]:
        return tuple(self._accounts)

    def proxy(self) -> None:
        return None

    def note_cache_ttl(self) -> float:
        return 240.0


def _snapshot(uid: str, status: str = "success") -> Any:
    return SimpleNamespace(account_uid=uid, status=status)


def test_late_result_for_changed_account_is_discarded_and_current_account_selected(
    monkeypatch: Any,
) -> None:
    community = _Community()
    community._accounts = [SimpleNamespace(uid="old", enabled=True)]
    monkeypatch.setattr(collector, "_community", lambda: community)
    gate = asyncio.Event()
    started = asyncio.Event()
    calls: list[tuple[str, ...]] = []

    async def fake_collect(
        self: ActivityCollector,
        account_ids: Any = None,
        *,
        proxy: Any = None,
        max_concurrency: int = 4,
    ) -> tuple[Any, ...]:
        del self, proxy, max_concurrency
        selected = tuple(account_ids or ())
        calls.append(selected)
        if len(calls) == 1:
            started.set()
            await gate.wait()
            return (_snapshot("old"),)
        return (_snapshot("new"),)

    monkeypatch.setattr(ActivityCollector, "collect", fake_collect)
    facade = ActivityCollector()

    async def scenario():
        task = asyncio.create_task(facade.query())
        await started.wait()
        # 等待旧采集期间账号被修改为另一个 UID。
        community._accounts = [SimpleNamespace(uid="new", enabled=True)]
        community._revision = 2
        gate.set()
        return await task

    result = asyncio.run(scenario())

    assert calls == [("old",), ("new",)]
    assert [item.account_uid for item in result] == ["new"]


def test_generator_account_filter_is_materialized_before_retry(
    monkeypatch: Any,
) -> None:
    """账号变化重试时不能耗尽一次性迭代器，把筛选悄悄扩大成全量。"""

    community = _Community()
    monkeypatch.setattr(collector, "_community", lambda: community)
    calls: list[tuple[str, ...]] = []

    async def fake_collect(
        self: ActivityCollector,
        account_ids: Any = None,
        *,
        proxy: Any = None,
        max_concurrency: int = 4,
    ) -> tuple[Any, ...]:
        del self, proxy, max_concurrency
        calls.append(tuple(account_ids or ()))
        if len(calls) == 1:
            community._revision += 1
        return tuple(_snapshot(uid) for uid in calls[-1])

    monkeypatch.setattr(ActivityCollector, "collect", fake_collect)

    result = asyncio.run(ActivityCollector().query(iter(["old"])))

    assert calls == [("old",), ("old",)]
    assert [item.account_uid for item in result] == ["old"]


def test_generation_change_prunes_history_and_detach_clears_cache(
    monkeypatch: Any,
) -> None:
    community = _Community()
    monkeypatch.setattr(collector, "_community", lambda: community)

    async def fake_collect(
        self: ActivityCollector,
        account_ids: Any = None,
        *,
        proxy: Any = None,
        max_concurrency: int = 4,
    ) -> tuple[Any, ...]:
        del self, proxy, max_concurrency
        return tuple(_snapshot(uid) for uid in (account_ids or ()))

    monkeypatch.setattr(ActivityCollector, "collect", fake_collect)
    facade = ActivityCollector()

    async def scenario():
        assert [item.account_uid for item in await facade.query(["old"])] == ["old"]
        assert {key[0] for key in facade._cache} == {1}
        community._revision = 2
        result = await facade.query(["new"])
        assert [item.account_uid for item in result] == ["new"]
        assert {key[0] for key in facade._cache} == {2}
        assert all(key[1] != "old" for key in facade._cache)
        facade.detach()
        assert facade._cache == {}

    asyncio.run(scenario())


def test_detach_during_inflight_query_stops_refill_and_new_attach_works(
    monkeypatch: Any,
) -> None:
    """停用后在途响应不能触发第二次采集或回填缓存；重新启用可正常查询。"""

    community = _Community()
    community._accounts = [SimpleNamespace(uid="old", enabled=True)]
    monkeypatch.setattr(collector, "_community", lambda: community)
    gate = asyncio.Event()
    started = asyncio.Event()
    calls = 0

    async def fake_collect(
        self: ActivityCollector,
        account_ids: Any = None,
        *,
        proxy: Any = None,
        max_concurrency: int = 4,
    ) -> tuple[Any, ...]:
        nonlocal calls
        del self, proxy, max_concurrency
        calls += 1
        if calls == 1:
            started.set()
            await gate.wait()
        return tuple(_snapshot(uid) for uid in (account_ids or ()))

    monkeypatch.setattr(ActivityCollector, "collect", fake_collect)
    facade = ActivityCollector()

    async def scenario():
        task = asyncio.create_task(facade.query())
        await started.wait()
        facade.detach()
        gate.set()
        with pytest.raises(ValueError, match="已终止"):
            await task
        assert calls == 1
        assert facade._cache == {}
        facade.attach()
        result = await facade.query()
        assert [item.account_uid for item in result] == ["old"]
        assert any(key[0] == community.revision() for key in facade._cache)

    asyncio.run(scenario())


def test_queued_query_across_detach_and_attach_aborts_without_collecting(
    monkeypatch: Any,
) -> None:
    """A 持锁查询时 B 已排队；停用并重挂接后放行 A，B 也不得跨生命周期执行。"""

    community = _Community()
    community._accounts = [SimpleNamespace(uid="old", enabled=True)]
    monkeypatch.setattr(collector, "_community", lambda: community)
    first_started = asyncio.Event()
    release_first = asyncio.Event()
    calls = 0

    async def fake_collect(
        self: ActivityCollector,
        account_ids: Any = None,
        *,
        proxy: Any = None,
        max_concurrency: int = 4,
    ) -> tuple[Any, ...]:
        nonlocal calls
        del self, proxy, max_concurrency
        calls += 1
        if calls == 1:
            first_started.set()
            await release_first.wait()
        return tuple(_snapshot(uid) for uid in (account_ids or ()))

    monkeypatch.setattr(ActivityCollector, "collect", fake_collect)
    facade = ActivityCollector()

    async def scenario():
        first = asyncio.create_task(facade.query())
        await first_started.wait()
        second = asyncio.create_task(facade.query())
        # 让 B 在 facade._lock 上排队。
        await asyncio.sleep(0)
        assert not second.done()
        facade.detach()
        facade.attach()
        release_first.set()
        for task in (first, second):
            with pytest.raises(ValueError, match="已终止"):
                await task
        assert calls == 1
        assert facade._cache == {}
        # 重挂接产生的新请求 C 正常采集并缓存。
        assert [item.account_uid for item in await facade.query()] == ["old"]
        assert calls == 2
        assert facade._cache

    asyncio.run(scenario())
