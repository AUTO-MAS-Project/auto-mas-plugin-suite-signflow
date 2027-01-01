#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2024-2025 DLmaster361
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file incorporates work covered by the following copyright and
#   permission notice:
#
#       nonebot-plugin-mystool Copyright © 2023-2025 Ljzd-PRO
#       https://github.com/Ljzd-PRO/nonebot-plugin-mystool
#
#       Better-MAS-Tools Copyright © 2026 Lance0174 (AGPL-3.0-or-later)
#       https://github.com/Lance0174/Better-MAS-Tools
#
#       MihoyoBBSTools Copyright (c) 2021-2022 Womsxd (MIT License)
#       https://github.com/Womsxd/MihoyoBBSTools

#   This file is part of SignFlow.

"""米游社米游币签到（SignFlow 核心签到内的可选阶段）。

米游币签到属于账号级社区任务，不依赖任何游戏角色：只完成「讨论区签到」。
经确认，阅读帖子、点赞帖子、分享帖子不再产生有效收益，也不再发起对应请求；
任务中心只用于读取签到任务定义和完成状态。

本模块只由 :mod:`signflow.protocols.miyoushe` 在米游社签到流程内调用，
不注册独立 provider、不参与社区签到调度。只输出可展示文案，不记录 Cookie、
响应正文、验证票据或设备指纹。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import secrets
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta, timezone

import httpx
from auto_mas_core.host.core import Config
from auto_mas_core.host.utils import format_exception_reason, get_logger

from ..http import create_community_client
from .miyoushe import SALT_DATA, MiyousheSession, prepare_miyoushe_session

logger = get_logger("米游币签到")

_BBS_API = "https://bbs-api.miyoushe.com"
# 无 body 的 GET 使用米游社 App 内置盐；带 body 的请求沿用米游社模块的数据盐。
_BBS_SALT = "9c7b896d7483e9070b27c55f1959c4d5"
_BBS_APP_VERSION = "2.117.0"
# 米游社 App 讨论区链路统一使用 okhttp UA；浏览器式 UA 会与 x-rpc-* 头
# 形成不一致的客户端指纹。
_BBS_UA = "okhttp/4.9.3"

_TASK_LABELS: dict[str, str] = {
    "continuous_sign": "讨论区签到",
}
_SIGN_GIDS = ("2", "5", "6", "8")
_MAX_TASK_COUNT = 20

# 网络抖动/上游 5xx 的最多尝试次数与退避秒数。4xx 与业务 retcode 不重试。
_REQUEST_ATTEMPTS = 3
_REQUEST_BACKOFF = (1.0, 2.5)

_RESULT_GAME = "米游币签到"
_RESULT_PLATFORM = "米游社"


class VerificationRequired(ValueError):
    """上游要求人机验证；本适配器不自动过验证，交由用户手动处理。

    只记录定位问题所需的脱敏信息：出错端点、retcode、上游 message 是否存在、
    是否带 ``x-rpc-aigis`` 挑战头以及挑战类型。不保存 session_id、challenge、
    validate 等验证票据，也不保存完整响应正文。
    """

    def __init__(
        self,
        message: str,
        *,
        endpoint: str = "",
        retcode: int = 1034,
        upstream_message: str = "",
        data_keys: tuple[str, ...] = (),
        aigis_present: bool = False,
        aigis_mmt_type: str = "",
    ) -> None:
        super().__init__(message)
        self.endpoint = endpoint
        self.retcode = retcode
        self.upstream_message = upstream_message
        self.data_keys = data_keys
        self.aigis_present = aigis_present
        self.aigis_mmt_type = aigis_mmt_type

    def diagnostics(self) -> str:
        """返回可写入日志/结果的脱敏诊断串，不包含任何票据或 Cookie。"""

        parts = [f"endpoint={self.endpoint or '未知'}", f"retcode={self.retcode}"]
        if self.upstream_message:
            parts.append(f"message={self.upstream_message[:80]}")
        parts.append("aigis=有" if self.aigis_present else "aigis=无")
        if self.aigis_mmt_type:
            parts.append(f"mmt_type={self.aigis_mmt_type[:32]}")
        if self.data_keys:
            parts.append("data_keys=" + ",".join(self.data_keys[:6]))
        return "；".join(parts)


def _today() -> str:
    """返回米游社业务日期（UTC+8）的 YYYY-MM-DD。"""

    return datetime.now(tz=timezone(timedelta(hours=8))).strftime("%Y-%m-%d")


def _progress_count(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _positive_threshold(value: object) -> int | None:
    count = _progress_count(value)
    if count is None or count < 1 or count > _MAX_TASK_COUNT:
        return None
    return count


def _extract_definitions(payload: object) -> list:
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, Mapping):
        raise ValueError("米游社任务定义格式异常")
    merged: list = []
    for group in ("missions", "more_missions"):
        items = payload.get(group)
        if isinstance(items, list):
            merged.extend(items)
    return merged


def _extract_states(payload: object) -> list:
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, Mapping):
        raise ValueError("米游社任务状态格式异常")
    items = payload.get("states")
    if not isinstance(items, list):
        raise ValueError("米游社任务状态格式异常")
    return items


def build_task_plan(definitions: object, states: object) -> dict[str, int]:
    """按任务定义与完成状态计算讨论区签到的剩余次数。

    只保留 ``continuous_sign``；服务端即使仍下发阅读、点赞、分享任务，
    也不会进入计划或触发对应请求。
    """

    definition_items = _extract_definitions(definitions)
    state_items = _extract_states(states)

    progress: dict[str, tuple[int | None, bool]] = {}
    for item in state_items:
        if not isinstance(item, Mapping):
            continue
        key = str(item.get("mission_key") or "")
        if key not in _TASK_LABELS:
            continue
        progress[key] = (
            _progress_count(item.get("happened_times")),
            bool(item.get("is_get_award")),
        )

    plan: dict[str, int] = {}
    for item in definition_items:
        if not isinstance(item, Mapping):
            continue
        key = str(item.get("mission_key") or "")
        if key not in _TASK_LABELS or key in plan:
            continue
        threshold = _positive_threshold(item.get("threshold"))
        if threshold is None:
            continue
        happened, claimed = progress.get(key, (None, False))
        happened = happened or 0
        plan[key] = 0 if claimed else max(0, threshold - happened)
    return plan


def _generate_ds(body: str = "") -> str:
    stamp = str(int(time.time()))
    nonce = str(100001 + secrets.randbelow(100000))
    if body:
        raw = f"salt={SALT_DATA}&t={stamp}&r={nonce}&b={body}&q="
    else:
        raw = f"salt={_BBS_SALT}&t={stamp}&r={nonce}"
    digest = hashlib.md5(raw.encode()).hexdigest()
    return f"{stamp},{nonce},{digest}"


class _BbsClient:
    """一次米游币签到运行使用的米游社 App 端会话。"""

    def __init__(self, session: MiyousheSession, *, proxy: str | None = None) -> None:
        self._session = session
        self._cookie = "; ".join(
            f"{key}={value}"
            for key, value in session.cookies.items()
            if key != "login_ticket"
        )
        self._client = create_community_client(
            proxy=proxy if proxy is not None else Config.proxy
        )

    async def __aenter__(self) -> "_BbsClient":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self._client.aclose()

    def _headers(self, body: str) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Encoding": "gzip",
            "Content-Type": "application/json; charset=UTF-8",
            "User-Agent": _BBS_UA,
            "x-rpc-app_version": _BBS_APP_VERSION,
            "x-rpc-client_type": "2",
            "x-rpc-device_id": self._session.device_id,
            "x-rpc-device_model": "Mi 10",
            "x-rpc-device_name": "Xiaomi Mi 10",
            "x-rpc-sys_version": "12",
            "x-rpc-channel": "miyousheluodi",
            "x-rpc-h265_supported": "1",
            # 与米游社 App 讨论区链路对齐的固定应用标识。
            "x-rpc-verify_key": "bll8iq97cem8",
            "x-rpc-csm_source": "discussion",
            "x-rpc-app_id": "bll8iq97cem8",
            "Referer": "https://app.mihoyo.com",
            "DS": _generate_ds(body),
            "Cookie": self._cookie,
        }
        if self._session.device_fp:
            headers["x-rpc-device_fp"] = self._session.device_fp
        return headers

    async def _send(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: str,
        *,
        idempotent: bool,
    ) -> httpx.Response:
        """发送请求；仅幂等读取对网络错误与 5xx 做重试。

        重复 POST `signIn` 在服务端已处理但客户端读超时时无法区分是否送达，
        自动重放只会增加重复请求与风控概率；写请求因此只发送一次。读取任务
        定义/状态这类 GET 才做满 3 次退避重试。
        """

        attempts = _REQUEST_ATTEMPTS if idempotent else 1
        last_error: Exception | None = None
        for attempt in range(attempts):
            try:
                response = await self._client.request(
                    method,
                    url,
                    headers=headers,
                    content=body or None,
                    timeout=25.0,
                )
            except httpx.TransportError as error:
                last_error = error
                if attempt + 1 >= attempts:
                    raise
                if idempotent:
                    await asyncio.sleep(_REQUEST_BACKOFF[attempt])
                continue
            if idempotent and response.status_code >= 500 and attempt + 1 < attempts:
                await asyncio.sleep(_REQUEST_BACKOFF[attempt])
                continue
            response.raise_for_status()
            return response
        if last_error is not None:
            raise last_error
        raise RuntimeError("米游社请求重试耗尽")

    async def request(
        self,
        path: str,
        *,
        payload: Mapping[str, object] | None = None,
    ) -> Mapping[str, object]:
        body = (
            "" if payload is None else json.dumps(dict(payload), separators=(",", ":"))
        )
        method = "POST" if payload is not None else "GET"
        try:
            response = await self._send(
                method,
                f"{_BBS_API}{path}",
                self._headers(body),
                body,
                idempotent=payload is None,
            )
            raw = response.json()
        except httpx.HTTPError:
            raise
        except ValueError as error:
            raise ValueError("米游社接口返回非 JSON 内容，疑似被风控") from error

        if not isinstance(raw, Mapping):
            raise ValueError("米游社接口返回格式异常")

        retcode = int(raw.get("retcode") or 0)
        if retcode in (0, 1008):
            data = raw.get("data")
            return data if isinstance(data, Mapping) else {}
        if retcode == 1034:
            aigis = str(response.headers.get("x-rpc-aigis") or "")
            mmt_type = ""
            if aigis:
                try:
                    parsed = json.loads(aigis)
                except ValueError:
                    parsed = None
                if isinstance(parsed, Mapping):
                    mmt_type = str(parsed.get("mmt_type") or "")
            data = raw.get("data")
            data_keys = (
                tuple(sorted(str(key) for key in data.keys()))
                if isinstance(data, Mapping)
                else ()
            )
            raise VerificationRequired(
                "触发米游社人机验证，请在米游社 App 手动完成验证后重试",
                endpoint=path.split("?", 1)[0],
                upstream_message=str(raw.get("message") or raw.get("msg") or ""),
                data_keys=data_keys,
                aigis_present=bool(aigis),
                aigis_mmt_type=mmt_type,
            )

        message = str(raw.get("message") or raw.get("msg") or "未知错误")
        raise ValueError(f"米游社接口返回错误（retcode={retcode}）：{message}")


async def _sign_in_forums(client: _BbsClient, count: int) -> None:
    for gid in _SIGN_GIDS[:count]:
        try:
            await client.request("/apihub/app/api/signIn", payload={"gids": gid})
        except VerificationRequired:
            raise
        except ValueError as error:
            logger.info(f"讨论区 {gid} 签到跳过：{error}")
        await asyncio.sleep(random.uniform(0.8, 1.6))


async def _run_tasks(client: _BbsClient) -> tuple[str, str, str]:
    definitions = await client.request("/apihub/wapi/getMissions?point_sn=myb")
    before = await client.request("/apihub/wapi/getUserMissionsState?point_sn=myb")
    remaining = build_task_plan(definitions, before)

    if not remaining:
        raise ValueError("未获取到米游币讨论区签到任务定义，请稍后重试")

    if not any(remaining.values()):
        return "已签到", "今日讨论区已签到", ""

    sign_count = int(remaining.get("continuous_sign", 0))
    if sign_count > 0:
        # 任务状态读取和 signIn 原本只隔几十毫秒；加入 1-3 秒随机等待，
        # 让请求节奏更接近人工操作。
        delay = random.uniform(1.0, 3.0)
        logger.info(f"讨论区签到前等待 {delay:.1f} 秒")
        await asyncio.sleep(delay)

    await _sign_in_forums(client, sign_count)

    after = await client.request("/apihub/wapi/getUserMissionsState?point_sn=myb")
    leftover = build_task_plan(definitions, after)

    before_points = _progress_count(before.get("already_received_points")) or 0
    after_points = _progress_count(after.get("already_received_points")) or 0
    gained = max(0, after_points - before_points)

    unfinished = [label for key, label in _TASK_LABELS.items() if leftover.get(key)]
    if unfinished:
        return "失败", "", "未完成：" + "、".join(unfinished)

    reward = f"新增 {gained} 米游币" if gained else "讨论区签到完成"
    return "成功", reward, ""


def _build_result(
    *,
    account_name: str,
    account_uid: str = "",
    status: str,
    reward: str = "",
    reason: str = "",
) -> dict[str, object]:
    """构造并入米游社签到结果链的单行结果。"""

    return {
        "account": f"{account_name}/米游社",
        "account_uid": account_uid,
        "game": _RESULT_GAME,
        "platform": _RESULT_PLATFORM,
        "status": status,
        "reward": reward,
        "reason": reason,
        "_optional": True,
    }


async def run_miyoushe_coin_tasks(
    cookie: str,
    *,
    account_name: str = "",
    account_uid: str = "",
    proxy: str | None = None,
    device_id: str = "",
    device_fp: str = "",
    coin_blocked_on: str = "",
    on_coin_blocked: Callable[[str], Awaitable[None]] | None = None,
) -> dict[str, object] | None:
    """执行米游币签到并返回一条可选签到结果。

    凭据不含 stoken（只有 cookie_token）时无法访问任务中心，直接跳过并记录
    日志，不产出失败行，避免影响每天的签到完成判定。

    ``coin_blocked_on`` 是账号级当日熔断日期：命中当天时直接返回「待验证」，
    不再请求 ``signIn``，避免每次定时任务都重复撞风控。真正触发 1034 时会先
    调用 ``on_coin_blocked`` 持久化日期，再返回同一条提示。适配器不会自动
    过验证、打码或轮换代理，验证必须由用户在米游社 App 内完成。
    """

    name = account_name or "米游社"
    today = _today()
    if coin_blocked_on and coin_blocked_on == today:
        logger.info(f"[{name}] 今日米游币签到已触发人机验证，跳过自动重试")
        return _build_result(
            account_name=name,
            account_uid=account_uid,
            status="待验证",
            reason=(
                "今日米游币讨论区签到已触发人机验证，已暂停自动重试。"
                "请到米游社 App 完成社区签到/验证后，在账号管理里清除"
                "「米游币待验证」标记再签到。"
            ),
        )

    try:
        session = prepare_miyoushe_session(
            cookie, device_id=device_id, device_fp=device_fp
        )
    except Exception as error:
        reason = format_exception_reason(
            error, stage="米游社凭据解析", include_message=True
        )
        return _build_result(
            account_name=name,
            account_uid=account_uid,
            status="失败",
            reason=reason,
        )

    if not session.capabilities.has_stoken:
        logger.info(f"[{name}] 米游社凭据不含 stoken，跳过米游币签到")
        return None
    if (
        not session.capabilities.has_cookie_token
        and not session.capabilities.has_stoken_v2
    ):
        return _build_result(
            account_name=name,
            account_uid=account_uid,
            status="失败",
            reason="米游社凭据缺少 cookie_token 或 stoken_v2，无法执行米游币签到",
        )
    if session.capabilities.has_stoken_v2 and not session.capabilities.has_mid:
        return _build_result(
            account_name=name,
            account_uid=account_uid,
            status="失败",
            reason="米游社凭据缺少 mid，无法执行米游币签到",
        )

    logger.info(f"[{name}] 开始米游币签到")

    try:
        async with _BbsClient(session, proxy=proxy) as client:
            status, reward, reason = await _run_tasks(client)
    except VerificationRequired as error:
        diagnostics = error.diagnostics()
        logger.warning(f"[{name}] 米游币讨论区签到触发人机验证（{diagnostics}）")
        # 任务可能跨北京时间零点：熔断日期按触发验证时的业务日计算，
        # 不能沿用任务入口的旧日期，否则新一天不会命中熔断。
        blocked_day = _today()
        if on_coin_blocked is not None:
            try:
                await on_coin_blocked(blocked_day)
            except Exception:
                logger.exception(f"[{name}] 记录米游币待验证状态失败")
        return _build_result(
            account_name=name,
            account_uid=account_uid,
            status="待验证",
            reason=(
                "米游币讨论区签到触发人机验证，已暂停今日自动重试。"
                "请到米游社 App 完成社区签到/验证，再在账号管理里清除"
                f"「米游币待验证」标记后重试。（{diagnostics}）"
            ),
        )
    except httpx.HTTPError as error:
        reason = format_exception_reason(
            error, stage="米游币签到网络请求", include_message=True
        )
        logger.warning(f"[{name}] {reason}")
        return _build_result(
            account_name=name,
            account_uid=account_uid,
            status="失败",
            reason=reason,
        )
    except ValueError as error:
        logger.warning(f"[{name}] 米游币签到失败: {error}")
        return _build_result(
            account_name=name,
            account_uid=account_uid,
            status="失败",
            reason=str(error),
        )
    except Exception:
        logger.exception(f"[{name}] 米游币签到执行异常")
        return _build_result(
            account_name=name,
            account_uid=account_uid,
            status="失败",
            reason="米游币签到内部异常，详情见日志",
        )

    logger.info(f"[{name}] 米游币签到结束：{status} {reward} {reason}".strip())
    return _build_result(
        account_name=name,
        account_uid=account_uid,
        status=status,
        reward=reward,
        reason=reason,
    )
