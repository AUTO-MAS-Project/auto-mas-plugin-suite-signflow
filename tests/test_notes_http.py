#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as
#   published by the Free Software Foundation, either version 3 of the
#   License, or (at your option) any later version.

"""社区 HTTP 传输：DoH 缓存失效后先回退系统 DNS 直连。"""

from __future__ import annotations

import asyncio
import time

import httpx
from signflow_notes.http import CommunityHTTPTransport


class _DirectTransport:
    """替身直连传输：按预置异常顺序响应，并记录调用。"""

    def __init__(self, outcomes: list[object]) -> None:
        self.outcomes = list(outcomes)
        self.calls: list[str] = []

    async def handle_async_request(self, request: httpx.Request):
        self.calls.append("direct")
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _request(host: str = "api.example.com") -> httpx.Request:
    return httpx.Request("GET", f"https://{host}/note")


def test_stale_doh_cache_retries_direct_before_doh() -> None:
    """缓存 IP 连接失败先清缓存走系统 DNS 直连，不能直接再问 DoH。"""

    transport = CommunityHTTPTransport(None)
    transport._resolved["api.example.com"] = ("203.0.113.9", time.monotonic() + 300)
    doh_calls: list[str] = []

    async def fake_send(request: httpx.Request, address: str) -> httpx.Response:
        doh_calls.append(address)
        raise httpx.ConnectError("stale cached ip", request=request)

    transport._send_to_address = fake_send  # type: ignore[method-assign]
    response = httpx.Response(200, json={"ok": True})
    transport._transport = _DirectTransport([response])  # type: ignore[assignment]

    result = asyncio.run(transport.handle_async_request(_request()))

    assert result is response
    assert doh_calls == ["203.0.113.9"]
    assert transport._transport.calls == ["direct"]
    assert "api.example.com" not in transport._resolved


def test_direct_failure_after_stale_cache_falls_back_to_doh() -> None:
    """直连也失败时才重新走 DoH，成功地址写回缓存。"""

    transport = CommunityHTTPTransport(None)
    transport._resolved["api.example.com"] = ("203.0.113.9", time.monotonic() + 300)
    send_outcomes: list[object] = [
        httpx.ConnectError("stale cached ip", request=_request()),
        httpx.Response(200, json={"ok": True}),
    ]
    sent_addresses: list[str] = []

    async def fake_send(request: httpx.Request, address: str) -> httpx.Response:
        sent_addresses.append(address)
        outcome = send_outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    transport._send_to_address = fake_send  # type: ignore[method-assign]
    transport._transport = _DirectTransport(  # type: ignore[assignment]
        [httpx.ConnectError("direct also failed", request=_request())]
    )

    async def fake_resolve(hostname: str):
        assert hostname == "api.example.com"
        return [("203.0.113.10", time.monotonic() + 60)]

    transport._resolve = fake_resolve  # type: ignore[method-assign]

    result = asyncio.run(transport.handle_async_request(_request()))

    assert result.status_code == 200
    assert sent_addresses == ["203.0.113.9", "203.0.113.10"]
    assert transport._transport.calls == ["direct"]
    assert transport._resolved["api.example.com"][0] == "203.0.113.10"
