#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as
#   published by the Free Software Foundation, either version 3 of the
#   License, or (at your option) any later version.

"""米游社网页扫码确认：仅缺 mid 时仍走 login_ticket 补全。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from signflow.protocols import miyoushe_qr as qr


def _install_qr(monkeypatch: Any, cookie_line: str, supplements: list[dict]) -> None:
    """把扫码确认链路的网络与补全替身装好，只保留待验证的补全判定。"""

    async def fake_supplement(cookie_parts: dict[str, str], proxy: object = None):
        supplements.append(dict(cookie_parts))
        cookie_parts["mid"] = "mid-from-ticket"

    async def fake_tokens(
        cookie_parts: dict[str, str], device: str, proxy: object = None
    ):
        return None

    class _Client:
        async def __aenter__(self) -> "_Client":
            return self

        async def __aexit__(self, *_args: object) -> bool:
            return False

        async def post(self, url: str, **kwargs: object):
            del url, kwargs
            return SimpleNamespace(
                json=lambda: {"retcode": 0, "data": {"status": "Confirmed"}}
            )

    monkeypatch.setattr(qr, "_supplement_stoken", fake_supplement)
    monkeypatch.setattr(qr, "_supplement_qr_tokens", fake_tokens)
    monkeypatch.setattr(
        qr, "_extract_cookies_from_headers", lambda resp, payload=None: cookie_line
    )
    monkeypatch.setattr(qr, "create_community_client", lambda **kwargs: _Client())


def test_confirmed_with_missing_mid_still_supplements_from_login_ticket(
    monkeypatch: Any,
) -> None:
    """已有 stoken_v2 但缺全部 mid 别名时，必须先补全再校验完整性。"""

    supplements: list[dict[str, str]] = []
    _install_qr(
        monkeypatch,
        "stoken_v2=v2-session; stuid=100000001; login_ticket=lt-value",
        supplements,
    )

    result = asyncio.run(qr.check_qr_status("ticket", "device", None))

    assert result["status"] == "Confirmed"
    assert len(supplements) == 1
    assert supplements[0].get("stoken_v2") == "v2-session"
    assert "mid=mid-from-ticket" in str(result["cookies_str"])
    assert "login_ticket" not in str(result["cookies_str"])


def test_confirmed_with_complete_v2_pair_skips_supplement(monkeypatch: Any) -> None:
    """stoken_v2 与 mid 齐备时不重复请求补全，直接确认。"""

    supplements: list[dict[str, str]] = []
    _install_qr(
        monkeypatch,
        "stoken_v2=v2-session; mid=mid-already; stuid=100000001",
        supplements,
    )

    result = asyncio.run(qr.check_qr_status("ticket", "device", None))

    assert result["status"] == "Confirmed"
    assert supplements == []
    assert "mid=mid-already" in str(result["cookies_str"])
