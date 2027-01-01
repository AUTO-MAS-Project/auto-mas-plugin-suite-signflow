#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2024-2025 DLmaster361
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as
#   published by the Free Software Foundation, either version 3 of the
#   License, or (at your option) any later version.

#   SignFlow is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty of
#   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
#   GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with SignFlow. If not, see <https://www.gnu.org/licenses/>.

#   Contact: DLmaster_361@163.com
"""米游币签到的风控熔断、1034 诊断、请求头契约与仅签到行为。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from signflow.accounts import CommunityFacade
from signflow.accounts_store import AccountsStore
from signflow.protocols import miyoushe_coin as coin

TODAY = "2026-12-13"
COOKIE = "stuid=100000001; cookie_token=token; stoken=v2_token; mid=mid"


class _FakeSession:
    """只暴露 `_BbsClient` 与能力检查需要的字段。"""

    def __init__(
        self,
        *,
        has_cookie_token: bool = True,
        has_stoken: bool = True,
        has_stoken_v2: bool = True,
        has_mid: bool = True,
        device_fp: str = "",
    ) -> None:
        self.cookies = {
            "cookie_token": "token",
            "stoken": "v2_token",
            "mid": "mid",
        }
        self.uid = "100000001"
        self.device_id = "device-id"
        self.device_fp = device_fp
        self.capabilities = SimpleNamespace(
            has_cookie_token=has_cookie_token,
            has_stoken=has_stoken,
            has_stoken_v2=has_stoken_v2,
            has_mid=has_mid,
        )


class _FakeHttpClient:
    """替身 HTTP 客户端：固定返回一份响应，并记录请求。"""

    def __init__(self, response: Any) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []

    async def request(self, method: str, url: str, **kwargs: Any) -> Any:
        self.calls.append({"method": method, "url": url, **kwargs})
        return self.response

    async def aclose(self) -> None:
        return None


class _FakeResponse:
    def __init__(
        self,
        payload: dict[str, Any],
        headers: dict[str, str] | None = None,
        *,
        status_code: int = 200,
    ) -> None:
        self.status_code = status_code
        self.headers = headers or {}
        self._payload = payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request("GET", "https://bbs-api.miyoushe.com")
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}",
                request=request,
                response=httpx.Response(self.status_code, request=request),
            )

    def json(self) -> dict[str, Any]:
        return self._payload


class _SequenceHttpClient:
    """按顺序返回预设响应的替身客户端，用来核对重试次数。"""

    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.calls = 0

    async def request(self, method: str, url: str, **kwargs: Any) -> Any:
        self.calls += 1
        return self.responses.pop(0)

    async def aclose(self) -> None:
        return None


def test_run_skips_network_when_blocked_today(monkeypatch: Any) -> None:
    """命中当日熔断后不再请求 signIn，直接返回待验证。"""

    monkeypatch.setattr(coin, "_today", lambda: TODAY)
    result = asyncio.run(coin.run_miyoushe_coin_tasks(COOKIE, coin_blocked_on=TODAY))

    assert result is not None
    assert result["status"] == "待验证"
    assert "已暂停自动重试" in str(result["reason"])


def test_1034_marks_blocked_and_keeps_diagnostics(monkeypatch: Any) -> None:
    """1034 只记录脱敏诊断，并回写当日熔断日期。"""

    monkeypatch.setattr(coin, "_today", lambda: TODAY)
    monkeypatch.setattr(
        coin, "prepare_miyoushe_session", lambda *args, **kwargs: _FakeSession()
    )

    class _FakeBbsClient:
        async def __aenter__(self) -> object:
            return object()

        async def __aexit__(self, *args: object) -> bool:
            return False

    async def fake_run_tasks(client: object) -> tuple[str, str, str]:
        raise coin.VerificationRequired(
            "需要验证",
            endpoint="/apihub/app/api/signIn",
            upstream_message="",
            aigis_present=False,
        )

    monkeypatch.setattr(coin, "_BbsClient", lambda *args, **kwargs: _FakeBbsClient())
    monkeypatch.setattr(coin, "_run_tasks", fake_run_tasks)

    blocked: list[str] = []

    async def on_blocked(when: str) -> None:
        blocked.append(when)

    result = asyncio.run(
        coin.run_miyoushe_coin_tasks(COOKIE, on_coin_blocked=on_blocked)
    )

    assert result is not None
    assert result["status"] == "待验证"
    assert blocked == [TODAY]
    assert "endpoint=/apihub/app/api/signIn" in str(result["reason"])
    assert "retcode=1034" in str(result["reason"])


def test_1034_across_midnight_records_current_business_day(monkeypatch: Any) -> None:
    """23:59 开始的任务跨零点才触发 1034，熔断日期应写新一天。"""

    days = iter(["2027-01-01", "2027-01-02"])
    monkeypatch.setattr(coin, "_today", lambda: next(days))
    monkeypatch.setattr(
        coin, "prepare_miyoushe_session", lambda *args, **kwargs: _FakeSession()
    )

    class _FakeBbsClient:
        async def __aenter__(self) -> object:
            return object()

        async def __aexit__(self, *args: object) -> bool:
            return False

    async def fake_run_tasks(client: object) -> tuple[str, str, str]:
        raise coin.VerificationRequired(
            "需要验证",
            endpoint="/apihub/app/api/signIn",
            upstream_message="",
            aigis_present=False,
        )

    monkeypatch.setattr(coin, "_BbsClient", lambda *args, **kwargs: _FakeBbsClient())
    monkeypatch.setattr(coin, "_run_tasks", fake_run_tasks)
    blocked: list[str] = []

    async def on_blocked(when: str) -> None:
        blocked.append(when)

    result = asyncio.run(
        coin.run_miyoushe_coin_tasks(COOKIE, on_coin_blocked=on_blocked)
    )

    assert result is not None and result["status"] == "待验证"
    assert blocked == ["2027-01-02"]


def test_missing_token_capability_fails_before_network(monkeypatch: Any) -> None:
    """既没有 cookie_token 也没有 stoken_v2 时给出明确的凭据原因。"""

    monkeypatch.setattr(
        coin,
        "prepare_miyoushe_session",
        lambda *args, **kwargs: _FakeSession(
            has_cookie_token=False, has_stoken_v2=False
        ),
    )
    result = asyncio.run(coin.run_miyoushe_coin_tasks(COOKIE))

    assert result is not None
    assert result["status"] == "失败"
    assert "cookie_token" in str(result["reason"])


def test_headers_align_with_discussion_app_and_include_device_fp() -> None:
    """signIn 请求头补齐讨论区应用标识，并只在填写时发送设备指纹。"""

    client = object.__new__(coin._BbsClient)
    client._session = _FakeSession(device_fp="fp-123")
    client._cookie = "stuid=100000001"

    headers = client._headers("{}")

    assert headers["x-rpc-verify_key"] == "bll8iq97cem8"
    assert headers["x-rpc-csm_source"] == "discussion"
    assert headers["x-rpc-app_id"] == "bll8iq97cem8"
    assert headers["x-rpc-h265_supported"] == "1"
    assert headers["x-rpc-device_fp"] == "fp-123"
    assert headers["Content-Type"] == "application/json; charset=UTF-8"


def test_1034_response_records_aigis_type_without_ticket(monkeypatch: Any) -> None:
    """1034 诊断只记录挑战类型，不把 session_id 等票据写进日志。"""

    response = _FakeResponse(
        {"retcode": 1034, "message": "", "data": None},
        {"x-rpc-aigis": json.dumps({"mmt_type": 1, "session_id": "secret-ticket"})},
    )
    http_client = _FakeHttpClient(response)
    monkeypatch.setattr(coin, "create_community_client", lambda **kwargs: http_client)

    async def scenario() -> coin.VerificationRequired:
        async with coin._BbsClient(_FakeSession()) as client:
            with pytest.raises(coin.VerificationRequired) as info:
                await client.request("/apihub/app/api/signIn", payload={"gids": "2"})
        return info.value

    error = asyncio.run(scenario())

    assert error.endpoint == "/apihub/app/api/signIn"
    assert error.retcode == 1034
    assert error.aigis_present is True
    assert error.aigis_mmt_type == "1"
    assert "secret-ticket" not in error.diagnostics()


def test_task_plan_only_keeps_forum_sign_in() -> None:
    """服务端仍下发旧任务时也只保留讨论区签到，阅读/点赞/分享不再执行。"""

    definitions = {
        "missions": [
            {"mission_key": "continuous_sign", "threshold": 1},
            {"mission_key": "view_post_0", "threshold": 3},
            {"mission_key": "post_up_0", "threshold": 3},
            {"mission_key": "share_post_0", "threshold": 1},
        ]
    }
    states = {
        "states": [
            {
                "mission_key": "continuous_sign",
                "happened_times": 0,
                "is_get_award": False,
            },
            {
                "mission_key": "view_post_0",
                "happened_times": 1,
                "is_get_award": False,
            },
            {
                "mission_key": "post_up_0",
                "happened_times": 0,
                "is_get_award": True,
            },
        ]
    }

    assert coin.build_task_plan(definitions, states) == {"continuous_sign": 1}


def test_run_tasks_only_requests_forum_sign_in(monkeypatch: Any) -> None:
    """执行阶段只调用讨论区签到，不再刷帖子、点赞或分享。"""

    calls: list[tuple[str, Any]] = []
    state_reads = 0

    class _FakeBbsClient:
        async def request(self, path: str, *, payload: Any = None) -> dict[str, Any]:
            nonlocal state_reads
            calls.append((path, payload))
            if path.startswith("/apihub/wapi/getMissions"):
                return {
                    "missions": [
                        {"mission_key": "continuous_sign", "threshold": 1},
                    ]
                }
            if path.startswith("/apihub/wapi/getUserMissionsState"):
                state_reads += 1
                done = state_reads > 1
                return {
                    "states": [
                        {
                            "mission_key": "continuous_sign",
                            "happened_times": 1 if done else 0,
                            "is_get_award": False,
                        }
                    ],
                    "already_received_points": 10 if done else 0,
                }
            if path == "/apihub/app/api/signIn":
                return {}
            raise AssertionError(f"不应请求 {path}")

    async def no_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr(coin.asyncio, "sleep", no_sleep)

    status, reward, reason = asyncio.run(coin._run_tasks(_FakeBbsClient()))

    assert status == "成功"
    assert reward == "新增 10 米游币"
    assert reason == ""
    assert calls == [
        ("/apihub/wapi/getMissions?point_sn=myb", None),
        ("/apihub/wapi/getUserMissionsState?point_sn=myb", None),
        ("/apihub/app/api/signIn", {"gids": "2"}),
        ("/apihub/wapi/getUserMissionsState?point_sn=myb", None),
    ]


def test_account_store_persists_and_clears_coin_blocked_on(tmp_path: Any) -> None:
    """账号级熔断日期只落盘日期，用户清除后立即恢复为空。"""

    store = AccountsStore(tmp_path / "accounts.json")
    facade = CommunityFacade(store=store)
    account = facade.create_account("主号")
    today = coin._today()
    facade.update_account(account.uid, tokens={"MiyousheToken": "cookie-secret"})

    blocked = facade.update_account(account.uid, coin_blocked_on=today)
    assert blocked.coin_blocked_on == today
    assert store.get(account.uid).coin_blocked_on == today
    assert store.get(account.uid).token("MiyousheToken") == "cookie-secret"

    facade.mark_coin_blocked(account.uid, "")
    assert store.get(account.uid).coin_blocked_on == ""

    stale = facade.update_account(account.uid, coin_blocked_on="2000-01-01")
    assert stale.coin_blocked_on == ""
    assert store.get(account.uid).coin_blocked_on == "2000-01-01"

    cleared = facade.update_account(account.uid, coin_blocked_on="")
    assert cleared.coin_blocked_on == ""
    assert store.get(account.uid).coin_blocked_on == ""


def _bbs_client_with(http_client: Any) -> Any:
    client = object.__new__(coin._BbsClient)
    client._session = _FakeSession()
    client._cookie = COOKIE
    client._client = http_client
    return client


def test_read_requests_retry_server_errors(monkeypatch: Any) -> None:
    """读取类 GET 遇到 5xx 会退避重试，拿到 200 就正常返回。"""

    async def no_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr(coin.asyncio, "sleep", no_sleep)
    http = _SequenceHttpClient(
        [
            _FakeResponse({"retcode": 0}, status_code=502),
            _FakeResponse({"retcode": 0}, status_code=503),
            _FakeResponse({"retcode": 0, "data": {"ok": True}}),
        ]
    )
    client = _bbs_client_with(http)

    data = asyncio.run(client.request("/apihub/wapi/getMissions?point_sn=myb"))

    assert http.calls == 3
    assert data == {"ok": True}


def test_sign_in_is_not_replayed_on_server_error(monkeypatch: Any) -> None:
    """写请求不重放 5xx：重复 signIn 只会放大风控。"""

    async def no_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr(coin.asyncio, "sleep", no_sleep)
    http = _SequenceHttpClient([_FakeResponse({}, status_code=500)])
    client = _bbs_client_with(http)

    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(client.request("/apihub/app/api/signIn", payload={"gids": "2"}))

    assert http.calls == 1


def test_sign_in_is_not_replayed_after_read_timeout(monkeypatch: Any) -> None:
    """写请求第一次已被服务端处理但客户端读超时，也不能自动再 POST。"""

    class _TimeoutClient:
        def __init__(self) -> None:
            self.calls = 0

        async def request(self, method: str, url: str, **kwargs: Any) -> Any:
            del method, url, kwargs
            self.calls += 1
            raise httpx.ReadTimeout("server processed but response timed out")

        async def aclose(self) -> None:
            return None

    http = _TimeoutClient()
    client = _bbs_client_with(http)

    with pytest.raises(httpx.ReadTimeout):
        asyncio.run(client.request("/apihub/app/api/signIn", payload={"gids": "2"}))

    assert http.calls == 1
