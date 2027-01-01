#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as
#   published by the Free Software Foundation, either version 3 of the
#   License, or (at your option) any later version.

"""云原神 HTTP 故障不得被静默降级为已完成跳过。"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from signflow.protocols import cloud_genshin

COOKIE = "stuid=100000001; cookie_token=token-value"


def _install(monkeypatch: Any, response: httpx.Response) -> None:
    def factory(**_kwargs: Any) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: response),
            trust_env=False,
        )

    monkeypatch.setattr(cloud_genshin, "create_community_client", factory)


def test_503_json_missing_retcode_is_failure_not_completed_skip(
    monkeypatch: Any,
) -> None:
    _install(
        monkeypatch,
        httpx.Response(503, json={"message": "Service Unavailable"}),
    )

    results = asyncio.run(
        cloud_genshin.cloud_genshin_sign_in(
            COOKIE,
            account_name="主号",
            account_uid="uid-1",
            proxy="",
        )
    )

    assert len(results) == 1
    result = results[0]
    assert result["status"] == "失败"
    assert result["status"] != "跳过"
    assert result.get("_completed") is not True
    assert result.get("_notification_only") is not True
    assert "503" in str(result["reason"])


def test_unknown_business_rejection_is_retryable_failure(monkeypatch: Any) -> None:
    """未被确认账号不可用的业务码不应被当成跳过并阻止重试。"""

    _install(
        monkeypatch,
        httpx.Response(
            200,
            json={"retcode": 9999, "message": "temporary upstream rejection"},
        ),
    )

    results = asyncio.run(
        cloud_genshin.cloud_genshin_sign_in(
            COOKIE,
            account_name="主号",
            account_uid="uid-1",
            proxy="",
        )
    )

    assert results[0]["status"] == "失败"
    assert results[0].get("_completed") is not True
