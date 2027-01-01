#   AUTO-MAS: A Multi-Script, Multi-Config Management and Automation Software
#   Copyright © 2024-2025 DLmaster361
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file incorporates work covered by the following copyright and
#   permission notice:
#
#       nonebot-plugin-mystool Copyright © 2023-2025 Ljzd-PRO
#       https://github.com/Ljzd-PRO/nonebot-plugin-mystool
#
#       MYS_Game_Singin Copyright © 2023 GildedFlames
#       https://github.com/GildedFlames/MYS_Game_Singin
#
#       MihoyoBBSTools Copyright (c) 2021-2022 Womsxd (MIT License)
#       https://github.com/Womsxd/MihoyoBBSTools
#
#       A-game_checkin Copyright (c) 2025 yoshino-xiao7 (MIT License)
#       https://github.com/yoshino-xiao7/A-game_checkin

#   This file is part of AUTO-MAS.

#   AUTO-MAS is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as
#   published by the Free Software Foundation, either version 3 of
#   the License, or (at your option) any later version.

#   AUTO-MAS is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty of
#   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
#   GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with AUTO-MAS. If not, see <https://www.gnu.org/licenses/>.

#   Contact: DLmaster_361@163.com


import asyncio
import hashlib
import json
import random
import string
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Dict

import httpx
from auto_mas_core.host.core import Config
from auto_mas_core.host.utils import format_exception_reason, get_logger

from ..http import create_community_client

logger = get_logger("米游社签到任务")


# ==================== 常量 ====================

# 签到 API（对齐参考项目域名）
ROLES_URL = "https://api-takumi.mihoyo.com/binding/api/getUserGameRolesByCookie"
SIGN_URL = "https://api-takumi.mihoyo.com/event/luna/sign"
ZZZ_SIGN_URL = "https://act-nap-api.mihoyo.com/event/luna/zzz/sign"
ZZZ_INFO_URL = "https://act-nap-api.mihoyo.com/event/luna/zzz/info"
# 星布谷地在 api-takumi 上使用游戏专属的 /event/luna/hyg 路径。
PLANET_SIGN_URL = "https://api-takumi.mihoyo.com/event/luna/hyg/sign"
PLANET_INFO_URL = "https://api-takumi.mihoyo.com/event/luna/hyg/info"
HOME_URL = "https://api-takumi.mihoyo.com/event/luna/home"
INFO_URL = "https://api-takumi.mihoyo.com/event/luna/info"

# Passport Token 派生 API（对齐 MihoyoBBSTools 域名）
PASSPORT_COOKIE_URL = (
    "https://api-takumi.mihoyo.com/auth/api/getCookieAccountInfoBySToken"
)

# Passport App 扫码得到的 stoken 不能直接换取 cookie_token 时，用网页扫码
# 链路模拟一次「扫码 + 确认」，再从 Set-Cookie 取 web 凭据。
PASSPORT_WEB_CREATE_QR_URL = (
    "https://passport-api.mihoyo.com/account/ma-cn-passport/web/createQRLogin"
)
PASSPORT_APP_SCAN_QR_URL = (
    "https://passport-api.mihoyo.com/account/ma-cn-passport/app/scanQRLogin"
)
PASSPORT_APP_CONFIRM_QR_URL = (
    "https://passport-api.mihoyo.com/account/ma-cn-passport/app/confirmQRLogin"
)
PASSPORT_WEB_QUERY_QR_URL = (
    "https://passport-api.mihoyo.com/account/ma-cn-passport/web/queryQRLoginStatus"
)
PASSPORT_QR_SALT = "dDIQHbKOdaPaLuvQKVzUzqdeCaxjtaPV"

# DS 签名 Salt（对齐 MihoyoBBSTools）
SALT_WEB = "DlOUwIupfU6YespEUWDJmXtutuXV6owG"  # web 端 salt（游戏社区 GET 请求）
SALT_DATA = "t0qEgfub6cvueAPgR5m9aQWWVciEer7v"  # 有 body/query 的请求（x6）

# 验证码重试配置
CAPTCHA_MAX_RETRIES = 3
CAPTCHA_RETRY_DELAY = (6, 15)  # 秒，随机范围


@dataclass(frozen=True)
class MiyousheSessionCapabilities:
    """米游社会话的脱敏能力状态，不包含任何凭据值。"""

    has_uid: bool
    has_cookie_token: bool
    has_stoken: bool
    has_stoken_v2: bool
    has_mid: bool

    @property
    def activity_missing_fields(self) -> tuple[str, ...]:
        """返回实时便笺缺失的必要凭据字段名。"""

        missing = []
        if not self.has_stoken_v2:
            missing.append("stoken_v2")
        if not self.has_mid:
            missing.append("mid")
        return tuple(missing)

    @property
    def activity_ready(self) -> bool:
        """是否具备实时便笺所需的 v2 stoken 能力。"""

        return self.has_uid and not self.activity_missing_fields

    @property
    def activity_reason(self) -> str:
        """返回可展示但不含凭据值的受限原因。"""

        missing = self.activity_missing_fields
        if not self.has_uid:
            return "米游社凭据缺少 UID 字段"
        if not missing:
            return ""
        return f"米游社实时便笺需要完整的 {' 和 '.join(missing)}，当前凭据能力受限"


@dataclass(frozen=True)
class MiyousheSession:
    """一次米游社运行使用的内存会话。"""

    cookies: dict[str, str] = field(repr=False)
    uid: str
    device_id: str = field(repr=False)
    capabilities: MiyousheSessionCapabilities
    # 用户在「管理账号」里填写的设备指纹；为空时请求头不发送该字段。
    device_fp: str = field(default="", repr=False)


class _SignOutcome(tuple):
    """签到结果与刷新凭据的兼容返回值。

    新版调用方可继续解包为 ``(result, cookie)``；旧调用方读取
    ``outcome["status"]`` 时仍会得到签到结果字段。
    """

    def __new__(cls, result: dict[str, object], cookie: str):
        return super().__new__(cls, (result, cookie))

    def __getitem__(self, key):
        if isinstance(key, str):
            return super().__getitem__(0)[key]
        return super().__getitem__(key)

    def get(self, key, default=None):
        return super().__getitem__(0).get(key, default)


# 游戏配置（整合 MihoyoBBSTools 全部支持的游戏）
GAME_CONFIG = {
    "hk4e_cn": {
        "name": "原神",
        "act_id": "e202311201442471",
        "sign_url": SIGN_URL,
        "signgame": "hk4e",
        "extra_headers": {
            "x-rpc-signgame": "hk4e",
            "Origin": "https://act.mihoyo.com",
            "Referer": "https://act.mihoyo.com/",
        },
    },
    "hkrpg_cn": {
        "name": "星穹铁道",
        "act_id": "e202304121516551",
        "sign_url": SIGN_URL,
        "signgame": "",
        "extra_headers": {
            "Origin": "https://act.mihoyo.com",
            "Referer": "https://act.mihoyo.com/",
        },
    },
    "nap_cn": {
        "name": "绝区零",
        "act_id": "e202406242138391",
        "sign_url": ZZZ_SIGN_URL,
        "info_url": ZZZ_INFO_URL,
        "signgame": "zzz",
        "extra_headers": {
            "x-rpc-signgame": "zzz",
            "Origin": "https://act.mihoyo.com",
            "Referer": "https://act.mihoyo.com/",
            "Host": "act-nap-api.mihoyo.com",
        },
    },
    "bh2_cn": {
        "name": "崩坏学园2",
        "act_id": "e202203291431091",
        "sign_url": SIGN_URL,
        "signgame": "",
        "extra_headers": {
            "Origin": "https://act.mihoyo.com",
            "Referer": "https://act.mihoyo.com/",
        },
    },
    "bh3_cn": {
        "name": "崩坏3",
        "act_id": "e202306201626331",
        "sign_url": SIGN_URL,
        "signgame": "",
        "extra_headers": {
            "Origin": "https://act.mihoyo.com",
            "Referer": "https://act.mihoyo.com/",
        },
    },
    "nxx_cn": {
        "name": "未定事件簿",
        "act_id": "e202202251749321",
        "sign_url": SIGN_URL,
        "signgame": "",
        "extra_headers": {
            "Origin": "https://act.mihoyo.com",
            "Referer": "https://act.mihoyo.com/",
        },
    },
    "hyg_cn": {
        "name": "星布谷地",
        "act_id": "e202611241658231",
        "sign_url": PLANET_SIGN_URL,
        "info_url": PLANET_INFO_URL,
        "signgame": "hyg",
        "extra_headers": {
            "x-rpc-signgame": "hyg",
            "Origin": "https://act.mihoyo.com",
            "Referer": "https://act.mihoyo.com/",
        },
    },
}

# 通用请求头（对齐 MihoyoBBSTools 游戏社区 headers）
BASE_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://webstatic.mihoyo.com",
    "x-rpc-app_version": "2.99.1",
    "User-Agent": "Mozilla/5.0 (Linux; Android 12; Unspecified Device) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Version/4.0 Chrome/103.0.5060.129 Mobile Safari/537.36 "
    "miHoYoBBS/2.99.1",
    "x-rpc-client_type": "5",
    "Referer": "https://act.mihoyo.com/",
    "Accept-Encoding": "gzip, deflate",
    "Accept-Language": "zh-CN,en-US;q=0.8",
    "X-Requested-With": "com.mihoyo.hyperion",
    "x-rpc-channel": "miyousheluodi",
    "Connection": "keep-alive",
    "Content-Type": "application/json;charset=utf-8",
}


# ==================== 工具函数 ====================


class _RiskControlError(Exception):
    """风控异常：API 返回空响应或非 JSON 内容"""

    pass


class _MiyousheAuthenticationError(Exception):
    """角色接口明确拒绝当前登录会话，可尝试用可用凭据续期一次。"""

    pass


def _normalize_miyoushe_retcode(value: object) -> int | None:
    """解析明确的整数业务码；缺失、布尔值和非整数文本不默认成成功。"""

    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        negative = text.startswith("-")
        digits = text[1:] if negative else text
        if digits.isdigit():
            try:
                return int(text)
            except ValueError:
                return None
    return None


def _response_status(response: object) -> int:
    """读取 HTTP 状态；兼容测试替身只实现 text/json 的响应对象。"""

    value = getattr(response, "status_code", 200)
    return value if isinstance(value, int) else 200


def _response_ok(response: object) -> bool:
    """按 HTTP 状态判断是否成功；真实 httpx 响应有 is_success。"""

    explicit = getattr(response, "is_success", None)
    if isinstance(explicit, bool):
        return explicit
    return 200 <= _response_status(response) < 300


def _log_miyoushe_exception(stage: str, error: Exception) -> str:
    """按异常类型记录米游社失败，并返回安全的非空原因。"""

    expected = isinstance(
        error,
        (
            _RiskControlError,
            ValueError,
            httpx.HTTPError,
            TimeoutError,
            ConnectionError,
        ),
    )
    reason = format_exception_reason(
        error,
        stage=stage,
        include_message=expected,
    )
    if expected:
        logger.warning(reason)
    else:
        logger.exception(f"{stage}程序异常")
    return reason


def _safe_json_parse(response: httpx.Response) -> dict[str, object]:
    """安全解析 API 响应 JSON

    当响应为空或非 JSON 时（通常是风控拦截），抛出 _RiskControlError。

    Args:
        response: httpx 响应对象

    Returns:
        解析后的 JSON 字典

    Raises:
        _RiskControlError: 响应为空或非 JSON（疑似风控）
    """
    text = response.text.strip()
    if not text:
        raise _RiskControlError("API 返回空响应，疑似被风控")
    try:
        data = response.json()
    except ValueError as exc:
        raise _RiskControlError(
            f"API 返回非 JSON 内容，疑似被风控: {text[:100]}"
        ) from exc
    if not isinstance(data, dict):
        raise _RiskControlError("API 返回异常 JSON 格式，疑似被风控")
    return data


def _parse_cookie(cookie_str: str) -> Dict[str, str]:
    """解析 cookie 字符串为字典"""
    cookies: Dict[str, str] = {}
    for item in cookie_str.split(";"):
        item = item.strip()
        if "=" in item:
            key, value = item.split("=", 1)
            cookies[key.strip()] = value.strip()
    return cookies


def _build_cookie_str(cookies: Dict[str, str]) -> str:
    """将 cookie 字典序列化为字符串"""
    return "; ".join(f"{k}={v}" for k, v in cookies.items())


def merge_miyoushe_cookie_update(cookie: str, updated_cookie: str) -> str:
    """合并刷新结果，避免新增 Cookie 字段时丢失原始认证字段。"""
    current = _parse_cookie(cookie)
    refreshed = _parse_cookie(updated_cookie)
    if not refreshed:
        return cookie
    if not current:
        return updated_cookie

    merged = current.copy()
    for key, value in refreshed.items():
        if value:
            merged[key] = value
    return _build_cookie_str(merged)


def _generate_ds(body: str = "", query: str = "") -> str:
    """生成 DS (Dynamic Secret) 签名

    对齐 MihoyoBBSTools：游戏社区 GET 请求使用 SALT_WEB，
    POST 请求（有 body）使用 SALT_DATA。

    Args:
        body: 请求体 JSON 字符串
        query: URL 查询参数字符串

    Returns:
        DS 签名字符串，格式 "t,r,md5hash"
    """
    t = str(int(time.time()))
    r = "".join(random.choices(string.ascii_lowercase + string.digits, k=6))

    if body or query:
        salt = SALT_DATA
        raw = f"salt={salt}&t={t}&r={r}&b={body}&q={query}"
    else:
        salt = SALT_WEB
        raw = f"salt={salt}&t={t}&r={r}"

    md5_hash = hashlib.md5(raw.encode()).hexdigest()
    return f"{t},{r},{md5_hash}"


def _generate_device_id(cookie: str) -> str:
    """生成确定性 device_id

    优先以 cookie 中的米游社 UID（stuid 等）为种子，保证同一账号在
    token 刷新（cookie 串变化）后设备指纹保持稳定，避免触发风控；
    无法提取 UID 时退回以整个 cookie 串为种子。
    与 MihoyoBBSTools 的设备指纹策略一致。

    Args:
        cookie: cookie 字符串

    Returns:
        UUID 字符串
    """
    try:
        seed = _get_stuid(_parse_cookie(cookie)) or cookie
    except Exception:
        seed = cookie
    return str(uuid.uuid3(uuid.NAMESPACE_URL, seed))


def _get_stuid(cookies: Dict[str, str]) -> str:
    """从 cookie 中提取米游社 UID

    按优先级依次检查：stuid, stuid_v2, ltuid, account_id, login_uid,
    ltuid_v2, account_id_v2
    """
    for key in (
        "stuid",
        "stuid_v2",
        "ltuid",
        "account_id",
        "login_uid",
        "ltuid_v2",
        "account_id_v2",
    ):
        if key in cookies and cookies[key]:
            return cookies[key]
    return ""


def _ensure_uid_aliases(cookies: Dict[str, str], uid: str) -> None:
    """补全所有 UID 别名字段，确保 API 能识别

    米游社 API 可能检查 ltuid、account_id 等特定字段名，
    统一注入所有别名以最大程度兼容。
    """
    for key in ("stuid", "ltuid", "account_id", "login_uid"):
        if key not in cookies or not cookies[key]:
            cookies[key] = uid


def _ensure_auth_aliases(cookies: Dict[str, str]) -> None:
    """将 Passport v2 认证字段补齐为签到接口兼容的旧字段名。"""
    aliases = {
        "cookie_token_v2": "cookie_token",
        "stoken_v2": "stoken",
        "mid_v2": "mid",
        "ltmid_v2": "mid",
        "account_mid_v2": "mid",
    }
    for source, target in aliases.items():
        if not cookies.get(target) and cookies.get(source):
            cookies[target] = cookies[source]


def prepare_miyoushe_session(
    cookie: str,
    *,
    device_id: str = "",
    device_fp: str = "",
) -> MiyousheSession:
    """统一解析米游社 Cookie、认证别名、设备 ID 和脱敏能力。

    传入 ``device_id`` 时优先使用账号里持久化的值；为空才按 Cookie 派生。
    这样同一账号在 Cookie 轮换后仍保持同一设备身份，减少 signIn 被判定为
    新设备的概率。``device_fp`` 只在用户显式填写时随请求发送。
    """

    cookies = _parse_cookie(cookie)
    _ensure_auth_aliases(cookies)
    uid = _get_stuid(cookies)
    stoken = str(cookies.get("stoken") or "").strip()
    stoken_v2 = str(cookies.get("stoken_v2") or "").strip()
    capabilities = MiyousheSessionCapabilities(
        has_uid=bool(uid),
        has_cookie_token=bool(cookies.get("cookie_token")),
        has_stoken=bool(stoken),
        has_stoken_v2=bool(stoken_v2 or stoken.startswith("v2_")),
        has_mid=bool(cookies.get("mid")),
    )
    return MiyousheSession(
        cookies=cookies,
        uid=uid,
        device_id=str(device_id or "").strip() or _generate_device_id(cookie),
        capabilities=capabilities,
        device_fp=str(device_fp or "").strip(),
    )


def validate_miyoushe_cookie(cookie: str) -> None:
    """校验米游社凭据包含签到所需的 UID 和认证字段。"""

    session = prepare_miyoushe_session(cookie)
    if not session.capabilities.has_uid:
        raise ValueError("Cookie 缺少 UID 字段")
    if session.capabilities.has_cookie_token:
        return
    if session.capabilities.has_stoken and session.capabilities.has_mid:
        return
    if session.capabilities.has_stoken:
        raise ValueError("stoken Cookie 缺少 mid 字段")
    raise ValueError("Cookie 缺少认证字段 (cookie_token 或 stoken)")


# ==================== 网页扫码换取凭据 ====================


def _passport_qr_ds(body: str) -> str:
    """生成 Passport 网页扫码链路使用的 DS。"""

    timestamp = str(int(time.time()))
    nonce = str(random.randint(100000, 200000))
    digest = hashlib.md5(
        (f"salt={PASSPORT_QR_SALT}&t={timestamp}&r={nonce}&b={body}&q=").encode()
    ).hexdigest()
    return f"{timestamp},{nonce},{digest}"


def _passport_qr_headers(
    device_id: str,
    body: str,
    cookie: str = "",
) -> dict[str, str]:
    """构建与 Passport 网页扫码一致的请求头。"""

    headers = {
        "User-Agent": "Mozilla/5.0 miHoYoBBS/2.90.1 Capture/2.2.0",
        "Accept": "*/*",
        "Accept-Language": "zh-cn",
        "Content-Type": "application/json",
        "x-rpc-client_type": "2",
        "x-rpc-app_version": "2.90.1",
        "x-rpc-device_id": device_id,
        "x-rpc-device_name": "Xiaomi MI 6",
        "x-rpc-device_model": "MI 6",
        "x-rpc-sys_version": "12",
        "x-rpc-game_biz": "bbs_cn",
        "x-rpc-app_id": "bll8iq97cem8",
        "x-rpc-sdk_version": "2.90.1",
        "x-rpc-account_version": "2.90.1",
        "DS": _passport_qr_ds(body),
    }
    if cookie:
        headers["Cookie"] = cookie
    return headers


def _cookies_from_set_cookie(headers: object) -> dict[str, str]:
    """从响应头提取 Cookie 键值，不记录任何值。"""

    cookies: dict[str, str] = {}
    get_list = getattr(headers, "get_list", None)
    raw_headers = get_list("set-cookie") if callable(get_list) else []
    for raw in raw_headers:
        pair = str(raw).split(";", 1)[0]
        if "=" not in pair:
            continue
        key, value = pair.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key and value:
            cookies[key] = value
    return cookies


async def exchange_miyoushe_web_cookies(
    stoken: str,
    mid: str,
    stuid: str,
    device_id: str = "",
    proxy: str | None = None,
) -> dict[str, str]:
    """用 App 扫码 stoken 模拟网页扫码，换回 web Cookie。

    米游社 App 扫码返回的 stoken 不能稳定地直接调用
    ``getCookieAccountInfoBySToken``；官方网页登录链路仍可按
    「创建网页二维码 → 模拟 App 扫码/确认 → 查询状态」拿到
    Set-Cookie 中的 ``cookie_token_v2``。本函数只返回凭据字段，
    不写日志、不落盘。
    """

    device = device_id or _generate_device_id(stoken + mid)
    auth_cookie = f"stoken={stoken}; mid={mid}; stuid={stuid}"
    resolved_proxy = proxy if proxy is not None else Config.proxy

    async with create_community_client(proxy=resolved_proxy) as client:
        body = "{}"
        response = await client.post(
            PASSPORT_WEB_CREATE_QR_URL,
            headers=_passport_qr_headers(device, body),
            content=body,
            timeout=20.0,
        )
        payload = _safe_json_parse(response)
        data = payload.get("data") if isinstance(payload, dict) else None
        ticket = str(data.get("ticket") or "").strip() if isinstance(data, dict) else ""
        if payload.get("retcode") != 0 or not ticket:
            raise ValueError("网页扫码创建失败，未取得 ticket")

        for url, stage in (
            (PASSPORT_APP_SCAN_QR_URL, "模拟扫码"),
            (PASSPORT_APP_CONFIRM_QR_URL, "模拟确认"),
        ):
            body = json.dumps(
                {"ticket": ticket, "token_types": ["4"]},
                separators=(",", ":"),
            )
            response = await client.post(
                url,
                headers=_passport_qr_headers(device, body, auth_cookie),
                content=body,
                timeout=20.0,
            )
            payload = _safe_json_parse(response)
            if payload.get("retcode") != 0:
                raise ValueError(
                    f"网页扫码{stage}失败: {payload.get('message') or '未知错误'}"
                )

        for _ in range(5):
            body = json.dumps({"ticket": ticket}, separators=(",", ":"))
            response = await client.post(
                PASSPORT_WEB_QUERY_QR_URL,
                headers=_passport_qr_headers(device, body),
                content=body,
                timeout=20.0,
            )
            payload = _safe_json_parse(response)
            data = payload.get("data") if isinstance(payload, dict) else None
            status = str(data.get("status") or "") if isinstance(data, dict) else ""
            if status.lower() == "confirmed":
                cookies = _cookies_from_set_cookie(response.headers)
                token = cookies.get("cookie_token") or cookies.get("cookie_token_v2")
                if not token:
                    raise ValueError("网页扫码已确认，但响应未返回 cookie_token")
                return cookies
            await asyncio.sleep(1.0)

    raise ValueError("网页扫码确认超时")


# ==================== Token 派生 ====================


async def derive_miyoushe_cookie_token(
    stoken: str,
    mid: str,
    stuid: str,
    proxy: str | None = None,
) -> tuple[str, str]:
    """从 stoken_v2 + mid 派生 cookie_token

    调用 Passport API getCookieAccountInfoBySToken 获取 cookie_token。

    Args:
        stoken: stoken 值（v2 格式，v2_ 前缀）
        mid: v2 stoken 的配套 mid 字段
        stuid: 米游社 UID
        proxy: 代理地址

    Returns:
        (cookie_token, uid) 元组

    Raises:
        Exception: 派生失败时抛出
    """
    headers = BASE_HEADERS.copy()
    headers["x-rpc-device_id"] = _generate_device_id(stoken + mid)

    # stoken_v2 需要搭配 mid 和 stuid
    stoken_cookies = {
        "stoken": stoken,
        "mid": mid,
        "stuid": stuid,
    }

    resolved_proxy = proxy if proxy is not None else Config.proxy
    async with create_community_client(proxy=resolved_proxy) as client:
        response = await client.get(
            PASSPORT_COOKIE_URL,
            headers=headers,
            cookies=stoken_cookies,
            timeout=30.0,
        )
        rsp = _safe_json_parse(response)

    if rsp.get("retcode") != 0:
        raise ValueError(f"派生 cookie_token 失败: {rsp.get('message')}")

    data = rsp.get("data", {})
    cookie_token = data.get("cookie_token", "")
    uid = data.get("uid", "")
    if not cookie_token:
        raise ValueError("派生 cookie_token 失败: 返回数据无 cookie_token")

    logger.debug(f"成功从 stoken 派生 cookie_token, uid={uid}")
    return cookie_token, uid


# ==================== 签到主流程 ====================


def _filter_enabled_roles(
    roles: list[dict[str, object]],
    enabled_games: frozenset[str] | None,
) -> list[dict[str, object]]:
    """按账号的游戏开关过滤角色；`None` 表示清单内全部开启。"""

    if enabled_games is None:
        return list(roles)
    return [role for role in roles if str(role.get("game_biz") or "") in enabled_games]


async def miyoushe_sign_in(
    cookie: str,
    proxy: str | None = None,
    *,
    account_name: str = "",
    account_uid: str = "",
    on_credential_update: Callable[[str], Awaitable[None]] | None = None,
    coin_enabled: bool = False,
    coin_blocked_on: str = "",
    on_coin_blocked: Callable[[str], Awaitable[None]] | None = None,
    device_id: str = "",
    device_fp: str = "",
    enabled_games: frozenset[str] | None = None,
) -> list[dict[str, object]]:
    """米游社社区签到

    支持多种 cookie 认证策略：
    1. cookie_token + UID → 直接使用
    2. cookie_token_v2 + UID → 兼容 Passport/二维码登录凭据
    3. stoken_v2 + mid + UID → 派生 cookie_token 后使用
    4. stoken_v1 + UID → 暂不支持派生（需 mid），日志提示

    Args:
        cookie: cookie 字符串，至少包含 UID 字段 + (cookie_token 或 stoken)
        proxy: 代理地址
        account_name: AUTO-MAS 账号组别名
        account_uid: AUTO-MAS 账号组 UUID
        on_credential_update: 凭据被替换后的可选回写回调
        coin_enabled: 是否在同一次米游社签到内追加米游币讨论区签到
        coin_blocked_on: 米游币当天已触发人机验证的日期，命中时不再自动重试
        on_coin_blocked: 米游币触发人机验证后的状态回写回调
        device_id: 账号持久化的米游社设备 ID；为空时按 Cookie 派生
        device_fp: 账号持久化的米游社设备指纹；为空时不发送该请求头
        enabled_games: 只签这些 game_biz；`None` 表示清单内全部开启

    Returns:
        签到结果列表，每项包含 account, game, platform, status, reward, reason
    """
    results = []
    updated_cookie = ""

    async def report_credential_update() -> None:
        if on_credential_update is None or not updated_cookie:
            return
        try:
            await on_credential_update(updated_cookie)
        except Exception as e:
            _log_miyoushe_exception("米游社凭据回写失败", e)

    session = prepare_miyoushe_session(cookie, device_id=device_id, device_fp=device_fp)
    cookies = dict(session.cookies)
    stuid = session.uid
    device_id = session.device_id

    if not stuid:
        logger.warning("Cookie 缺少 UID 字段 (stuid/ltuid/account_id)")
        return [
            {
                "account": "未知/米游社",
                "game": "米游社",
                "platform": "米游社",
                "status": "失败",
                "reward": "",
                "reason": "Cookie 缺少 UID 字段",
            }
        ]

    # ---- 认证策略选择 ----
    effective_cookies = cookies.copy()

    if cookies.get("cookie_token") or cookies.get("cookie_token_v2"):
        # 策略 1/2: QR/Passport 可能只返回 cookie_token_v2。
        # 保留 v2 字段，同时补充旧字段供签到接口和旧配置兼容。
        if not cookies.get("cookie_token") and cookies.get("cookie_token_v2"):
            effective_cookies["cookie_token"] = cookies["cookie_token_v2"]
        logger.debug("使用 cookie_token/cookie_token_v2 + UID 认证")
    elif cookies.get("stoken") and cookies.get("mid"):
        # 策略 3: stoken_v2 + mid，优先走网页扫码链路换回整套 web Cookie。
        # 只补 cookie_token 不足以通过角色接口，必须同时带上 ltoken_v2、
        # ltuid_v2 等网页凭据。
        logger.info("缺少 cookie_token，尝试从 stoken 换取网页凭据")
        try:
            web_cookies = await exchange_miyoushe_web_cookies(
                cookies["stoken"],
                cookies["mid"],
                stuid,
                device_id=device_id,
                proxy=proxy,
            )
            effective_cookies.update(web_cookies)
            derived_token = web_cookies.get("cookie_token") or web_cookies.get(
                "cookie_token_v2"
            )
            if not derived_token:
                raise ValueError("网页凭据缺少 cookie_token")
            effective_cookies["cookie_token"] = derived_token
            _ensure_uid_aliases(effective_cookies, stuid)
            updated_cookie = _build_cookie_str(effective_cookies)
        except Exception:
            logger.info("网页扫码换取凭据失败，回退直接派生")
            try:
                derived_token, derived_uid = await derive_miyoushe_cookie_token(
                    cookies["stoken"],
                    cookies["mid"],
                    stuid,
                    proxy,
                )
                effective_cookies["cookie_token"] = derived_token
                if derived_uid:
                    _ensure_uid_aliases(effective_cookies, derived_uid)
                updated_cookie = _build_cookie_str(effective_cookies)
            except Exception as fallback_error:
                reason = _log_miyoushe_exception(
                    "从 stoken 派生 cookie_token 失败",
                    fallback_error,
                )
                return [
                    {
                        "account": f"{stuid}/米游社",
                        "game": "米游社",
                        "platform": "米游社",
                        "status": "失败",
                        "reward": "",
                        "reason": reason,
                    }
                ]
    elif cookies.get("stoken"):
        # 策略 4: stoken_v1 无 mid，无法派生
        logger.warning(
            "仅有 v1 stoken 但缺少 mid，无法派生 cookie_token，请补充完整 cookie"
        )
        return [
            {
                "account": f"{stuid}/米游社",
                "game": "米游社",
                "platform": "米游社",
                "status": "失败",
                "reward": "",
                "reason": "缺少 cookie_token 和 mid，无法完成认证",
            }
        ]
    else:
        logger.warning("Cookie 缺少认证字段 (cookie_token 或 stoken)")
        return [
            {
                "account": f"{stuid}/米游社",
                "game": "米游社",
                "platform": "米游社",
                "status": "失败",
                "reward": "",
                "reason": "Cookie 缺少认证字段 (cookie_token 或 stoken)",
            }
        ]

    # 补全 UID 别名
    _ensure_uid_aliases(effective_cookies, stuid)
    effective_cookie = _build_cookie_str(effective_cookies)

    # 获取游戏角色列表；已有 cookie_token 也可能已过期，显式认证拒绝时
    # 用同一凭据里的 stoken+mid 换票并重试一次，而不是立刻让整个账号失败。
    try:
        try:
            roles = await _get_game_roles(
                effective_cookie,
                proxy=proxy,
                device_id=device_id,
            )
        except _MiyousheAuthenticationError:
            refresh_cookies = _parse_cookie(effective_cookie)
            stoken_value = str(
                refresh_cookies.get("stoken") or refresh_cookies.get("stoken_v2") or ""
            ).strip()
            mid_value = str(refresh_cookies.get("mid") or "").strip()
            if not stoken_value or not mid_value:
                raise
            logger.warning("米游社角色接口认证失效，尝试用 stoken 刷新会话")
            try:
                new_token, new_uid = await derive_miyoushe_cookie_token(
                    stoken_value,
                    mid_value,
                    stuid,
                    proxy=proxy,
                )
            except Exception as refresh_error:
                raise _MiyousheAuthenticationError(
                    "米游社登录已过期，自动刷新失败，请重新登录获取凭据"
                ) from refresh_error
            if not str(new_token or "").strip():
                raise _MiyousheAuthenticationError(
                    "米游社登录已过期，自动刷新未取得新凭据，请重新登录"
                )
            effective_cookies["cookie_token"] = str(new_token).strip()
            if new_uid:
                _ensure_uid_aliases(effective_cookies, new_uid)
            effective_cookie = _build_cookie_str(effective_cookies)
            updated_cookie = effective_cookie
            roles = await _get_game_roles(
                effective_cookie,
                proxy=proxy,
                device_id=device_id,
            )
    except _RiskControlError:
        logger.warning("获取米游社游戏角色被风控")
        await report_credential_update()
        results.append(
            {
                "account": f"{stuid}/米游社",
                "game": "米游社",
                "platform": "米游社",
                "status": "风控",
                "reward": "",
                "reason": "账号被风控，接口返回异常",
            }
        )
        return results
    except _MiyousheAuthenticationError as e:
        reason = _log_miyoushe_exception("获取米游社游戏角色失败", e)
        await report_credential_update()
        results.append(
            {
                "account": f"{stuid}/米游社",
                "game": "米游社",
                "platform": "米游社",
                "status": "失败",
                "reward": "",
                "reason": str(e) or reason,
            }
        )
        return results
    except Exception as e:
        reason = _log_miyoushe_exception("获取米游社游戏角色失败", e)
        await report_credential_update()
        results.append(
            {
                "account": f"{stuid}/米游社",
                "game": "米游社",
                "platform": "米游社",
                "status": "失败",
                "reward": "",
                "reason": reason,
            }
        )
        return results

    if not roles:
        logger.warning("未找到米游社绑定的游戏角色")
        await report_credential_update()
        return results

    roles = _filter_enabled_roles(roles, enabled_games)
    if not roles:
        logger.info("米游社已关闭全部绑定游戏的签到")
        # 不提前 return：账号级的米游币签到还要照常执行，同时给关闭的渠道留一条
        # 「跳过」而不是让上层补成「未获取到可签到角色」。
        results.append(
            {
                "account": f"{stuid}/米游社",
                "game": "米游社",
                "platform": "米游社",
                "status": "跳过",
                "reward": "",
                "reason": "已关闭全部已绑定游戏的签到",
            }
        )

    # 逐游戏执行社区签到
    for index, role in enumerate(roles):
        game_biz = role.get("game_biz", "")
        region = role.get("region", "")
        game_uid = role.get("game_uid", "")
        nickname = role.get("nickname", "")

        game_cfg = GAME_CONFIG.get(game_biz)
        if not game_cfg:
            continue

        # account 格式: 别名/昵称(uid)
        account = (
            f"{nickname}/{nickname}({game_uid})" if game_uid else f"{nickname}/米游社"
        )

        # 检查今日是否已签到，并解析已签到日的奖励
        try:
            sign_info = await _fetch_miyoushe_sign_info(
                effective_cookie,
                game_cfg,
                region,
                game_uid,
                proxy=proxy,
                device_id=device_id,
            )
            is_signed = bool(sign_info and sign_info.get("is_sign"))
            if is_signed:
                sign_day = _parse_miyoushe_sign_day(
                    sign_info.get("total_sign_day") if sign_info else None
                )
                reward = (
                    await _fetch_miyoushe_sign_reward(
                        effective_cookie,
                        game_cfg,
                        sign_day,
                        proxy=proxy,
                        device_id=device_id,
                    )
                    if sign_day
                    else ""
                )
                results.append(
                    {
                        "account": account,
                        "game": game_cfg["name"],
                        "platform": "米游社",
                        "status": "已签到",
                        "reward": reward,
                        "reason": "",
                    }
                )
                logger.info(f"{account} {game_cfg['name']} 今日已签到")
                continue
        except _RiskControlError:
            results.append(
                {
                    "account": account,
                    "game": game_cfg["name"],
                    "platform": "米游社",
                    "status": "风控",
                    "reward": "",
                    "reason": "账号被风控，签到接口返回异常",
                }
            )
            logger.warning(f"{account} {game_cfg['name']} 账号被风控")
            continue
        except Exception as e:
            _log_miyoushe_exception("检查米游社签到状态失败", e)

        # 执行签到
        try:
            sign_result, refreshed_cookie = await _do_sign(
                effective_cookie,
                game_cfg,
                region,
                game_uid,
                account,
                proxy=proxy,
                device_id=device_id,
            )
            # 先用换票结果更新本轮会话，复查与奖励查询必须使用新 cookie；
            # 否则用已失效的旧票复查会误保留本应撤销的成功终态。
            if refreshed_cookie and refreshed_cookie != effective_cookie:
                effective_cookie = refreshed_cookie
                updated_cookie = refreshed_cookie
            if sign_result.get("status") in ("成功", "已签到"):
                try:
                    sign_info = await _fetch_miyoushe_sign_info(
                        effective_cookie,
                        game_cfg,
                        region,
                        game_uid,
                        proxy=proxy,
                        device_id=device_id,
                    )
                    # 只在复查明确返回未签到时撤销成功终态；网络错误等无法
                    # 确认的情况保留接口已明确给出的成功，不伪造否定结论。
                    signed_marker = (
                        sign_info.get("is_sign")
                        if isinstance(sign_info, dict)
                        else None
                    )
                    explicitly_unsigned = (
                        signed_marker is False
                        or signed_marker == 0
                        or (
                            isinstance(signed_marker, str)
                            and signed_marker.strip().lower() in {"0", "false", "no"}
                        )
                    )
                    if explicitly_unsigned:
                        logger.warning(
                            f"{account} {game_cfg['name']} 签到响应成功但复查未确认已签到"
                        )
                        sign_result = {
                            **sign_result,
                            "status": "失败",
                            "reward": "",
                            "reason": "签到接口返回成功，但复查确认今日尚未签到",
                        }
                    elif isinstance(sign_info, dict):
                        sign_day = _parse_miyoushe_sign_day(
                            sign_info.get("total_sign_day")
                        )
                        if sign_day:
                            reward = await _fetch_miyoushe_sign_reward(
                                effective_cookie,
                                game_cfg,
                                sign_day,
                                proxy=proxy,
                                device_id=device_id,
                            )
                            if reward:
                                sign_result["reward"] = reward
                except Exception as e:
                    logger.debug(f"解析{game_cfg['name']}签到奖励失败: {e}")
            results.append(sign_result)
        except _RiskControlError:
            results.append(
                {
                    "account": account,
                    "game": game_cfg["name"],
                    "platform": "米游社",
                    "status": "风控",
                    "reward": "",
                    "reason": "账号被风控，签到接口返回异常",
                }
            )
            logger.warning(f"{account} {game_cfg['name']} 签到时被风控")
        except Exception as e:
            reason = _log_miyoushe_exception(
                f"{game_cfg['name']}签到失败",
                e,
            )
            results.append(
                {
                    "account": account,
                    "game": game_cfg["name"],
                    "platform": "米游社",
                    "status": "失败",
                    "reward": "",
                    "reason": reason,
                }
            )

        # 间隔防风控（对齐 MihoyoBBSTools：随机 2-8 秒）
        if index < len(roles) - 1:
            await asyncio.sleep(random.uniform(2.0, 8.0))

    # 米游币签到是账号级可选阶段，复用本轮已刷新过的 Cookie，并且只影响自己的
    # 结果行；失败不能回滚或清空游戏签到结果。
    if coin_enabled:
        try:
            from .miyoushe_coin import run_miyoushe_coin_tasks

            coin_result = await run_miyoushe_coin_tasks(
                effective_cookie,
                account_name=account_name,
                account_uid=account_uid,
                proxy=proxy,
                device_id=device_id,
                device_fp=session.device_fp,
                coin_blocked_on=coin_blocked_on,
                on_coin_blocked=on_coin_blocked,
            )
        except Exception:
            logger.exception("米游币签到执行失败，已保留米游社游戏签到结果")
        else:
            if coin_result:
                results.insert(0, coin_result)

    await report_credential_update()

    return results


async def _get_game_roles(
    cookie: str,
    *,
    proxy: str | None = None,
    device_id: str = "",
) -> list[dict[str, object]]:
    """获取游戏角色列表

    兼容两种 API 返回结构：
    - 扁平结构: data.list 直接是角色数组
    - 嵌套结构: data.list[].list[] 是角色数组（按游戏分组）
    """
    headers = BASE_HEADERS.copy()
    headers["DS"] = _generate_ds()
    headers["x-rpc-device_id"] = device_id or _generate_device_id(cookie)

    resolved_proxy = proxy if proxy is not None else Config.proxy
    async with create_community_client(proxy=resolved_proxy) as client:
        response = await client.get(
            ROLES_URL,
            headers=headers,
            cookies=_parse_cookie(cookie),
            timeout=30.0,
        )
        response_status = _response_status(response)
        if response_status == 401:
            raise _MiyousheAuthenticationError("米游社登录状态已失效（HTTP 401）")
        rsp = _safe_json_parse(response)

    retcode = _normalize_miyoushe_retcode(rsp.get("retcode"))
    if retcode == -100:
        raise _MiyousheAuthenticationError("米游社登录状态已失效（业务码 -100）")
    if not _response_ok(response):
        raise ValueError(f"获取角色列表失败（HTTP {response_status}）")
    if retcode != 0:
        raise ValueError(f"获取角色列表失败: {rsp.get('message')}")

    data = rsp.get("data")
    data_list = data.get("list", []) if isinstance(data, dict) else []
    roles = []

    if not data_list:
        return roles

    # 判断数据结构：有 "list" 子键 = 嵌套，否则 = 扁平
    if "list" in data_list[0]:
        # 嵌套结构: data.list[].list[]
        for item in data_list:
            for role in item.get("list", []):
                if role.get("game_biz") in GAME_CONFIG:
                    roles.append(role)
    else:
        # 扁平结构: data.list[]
        for role in data_list:
            if role.get("game_biz") in GAME_CONFIG:
                roles.append(role)

    return roles


def _parse_miyoushe_sign_day(value: object) -> int:
    """把签到信息中的连续签到天数转成非负整数，无法解析时返回 0。"""

    try:
        parsed = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return parsed if parsed > 0 else 0


async def _fetch_miyoushe_sign_info(
    cookie: str,
    game_cfg: dict[str, object],
    region: str,
    uid: str,
    *,
    proxy: str | None = None,
    device_id: str = "",
) -> dict[str, object] | None:
    """获取米游社签到信息；业务失败返回 None，网络异常仍上抛。"""

    headers = BASE_HEADERS.copy()
    query = f"lang=zh-cn&act_id={game_cfg['act_id']}&region={region}&uid={uid}"
    headers["DS"] = _generate_ds(query=query)
    headers["x-rpc-device_id"] = device_id or _generate_device_id(cookie)
    headers.update(game_cfg.get("extra_headers", {}))

    url = f"{game_cfg.get('info_url', INFO_URL)}?{query}"

    resolved_proxy = proxy if proxy is not None else Config.proxy
    async with create_community_client(proxy=resolved_proxy) as client:
        response = await client.get(
            url,
            headers=headers,
            cookies=_parse_cookie(cookie),
            timeout=30.0,
        )
        rsp = _safe_json_parse(response)

    if rsp.get("retcode") != 0:
        return None

    sign_info = rsp.get("data")
    if not isinstance(sign_info, dict):
        return None
    return sign_info


async def _fetch_miyoushe_sign_reward(
    cookie: str,
    game_cfg: dict[str, object],
    sign_day: int,
    *,
    proxy: str | None = None,
    device_id: str = "",
) -> str:
    """按连续签到天数从 home 奖励列表解析今日奖励。"""

    if sign_day < 1:
        return ""

    query = f"lang=zh-cn&act_id={game_cfg['act_id']}"
    headers = BASE_HEADERS.copy()
    headers["DS"] = _generate_ds(query=query)
    headers["x-rpc-device_id"] = device_id or _generate_device_id(cookie)
    headers.update(game_cfg.get("extra_headers", {}))

    info_url = str(game_cfg.get("info_url", INFO_URL))
    base_url = info_url.rsplit("/", 1)[0] if info_url.endswith("/info") else None
    url = f"{base_url or HOME_URL}/home?{query}"

    try:
        resolved_proxy = proxy if proxy is not None else Config.proxy
        async with create_community_client(proxy=resolved_proxy) as client:
            response = await client.get(
                url,
                headers=headers,
                cookies=_parse_cookie(cookie),
                timeout=30.0,
            )
            rsp = _safe_json_parse(response)
    except Exception as e:
        logger.debug(f"获取{game_cfg['name']}签到奖励失败: {e}")
        return ""

    if rsp.get("retcode") != 0:
        return ""

    data = rsp.get("data")
    if not isinstance(data, dict):
        return ""

    awards = data.get("awards") or []
    if not isinstance(awards, list) or sign_day > len(awards):
        return ""

    award = awards[sign_day - 1]
    if not isinstance(award, dict):
        return ""

    name = award.get("name") or ""
    count = award.get("cnt", 1)
    if not name:
        return ""
    return f"{name}x{count}"


async def _do_sign(
    cookie: str,
    game_cfg: dict[str, object],
    region: str,
    uid: str,
    account: str = "",
    *,
    proxy: str | None = None,
    device_id: str = "",
) -> tuple[dict[str, object], str]:
    """执行签到（含验证码重试）

    当签到返回极验（Geetest）验证码时，自动重试最多 CAPTCHA_MAX_RETRIES 次。
    两次重试之间有随机延迟以防触发更严格的风控。

    Args:
        cookie: cookie 字符串
        game_cfg: 游戏配置
        region: 服务器区号
        uid: 游戏 UID
        account: 账号标识（如 nickname/nickname(uid)），为空时用 stuid 构造

    Returns:
        (签到结果, 实际生效的 cookie 字符串) 元组；
        cookie_token 过期被刷新后返回新 cookie，供同一轮后续游戏复用。
    """
    cookies = _parse_cookie(cookie)
    stuid = _get_stuid(cookies)
    if not account:
        account = f"{stuid}/{stuid}({uid})" if uid else f"{stuid}/米游社"

    body = json.dumps(
        {"act_id": game_cfg["act_id"], "region": region, "uid": uid},
        separators=(",", ":"),
    )
    sign_url = game_cfg["sign_url"]
    # 被 -100 拒绝过的 cookie_token 候选本轮不再使用，避免多个候选之间
    # 来回替换、重复提交已经确认失效的凭据。
    rejected_cookie_tokens: set[str] = set()

    for attempt in range(CAPTCHA_MAX_RETRIES + 1):
        headers = BASE_HEADERS.copy()
        headers["DS"] = _generate_ds(body=body)
        headers["x-rpc-device_id"] = device_id or _generate_device_id(cookie)
        headers.update(game_cfg.get("extra_headers", {}))

        resolved_proxy = proxy if proxy is not None else Config.proxy
        async with create_community_client(proxy=resolved_proxy) as client:
            response = await client.post(
                sign_url,
                headers=headers,
                content=body,
                cookies=cookies,
                timeout=30.0,
            )
        # 先看 HTTP 状态：非 2xx 的合法 JSON 错误体不能按缺失 retcode 猜成成功。
        response_status = _response_status(response)
        if not _response_ok(response) and response_status != 401:
            if response_status == 429:
                return _SignOutcome(
                    {
                        "account": account,
                        "game": game_cfg["name"],
                        "platform": "米游社",
                        "status": "风控",
                        "reward": "",
                        "reason": "签到接口请求过于频繁（HTTP 429）",
                    },
                    cookie,
                )
            logger.warning(
                f"{account} {game_cfg['name']} 签到接口请求失败（HTTP {response_status}）"
            )
            return _SignOutcome(
                {
                    "account": account,
                    "game": game_cfg["name"],
                    "platform": "米游社",
                    "status": "失败",
                    "reward": "",
                    "reason": f"签到接口请求失败（HTTP {response_status}）",
                },
                cookie,
            )

        if response_status == 401:
            # 401 可能来自网关拒绝，也可能是带 -100 业务体的会话过期；
            # 一律走受限认证恢复（不产生成功结果），有可用新凭据才重试。
            rsp: dict[str, object] = {}
            retcode: int | None = -100
            data: dict[str, object] = {}
        else:
            rsp = _safe_json_parse(response)
            retcode = _normalize_miyoushe_retcode(rsp.get("retcode"))
            raw_data = rsp.get("data")
            data = raw_data if isinstance(raw_data, dict) else {}

            if retcode is None:
                logger.warning(f"{account} {game_cfg['name']} 签到响应缺少有效业务码")
                return _SignOutcome(
                    {
                        "account": account,
                        "game": game_cfg["name"],
                        "platform": "米游社",
                        "status": "失败",
                        "reward": "",
                        "reason": "签到接口响应缺少有效状态码",
                    },
                    cookie,
                )

        # ---- 需要验证码（极验风控） ----
        # 必须早于成功结算：retcode=0 同时携带 gt/challenge 仍是待验证。
        if retcode != -100 and data.get("gt") and data.get("challenge"):
            if attempt < CAPTCHA_MAX_RETRIES:
                delay = random.uniform(*CAPTCHA_RETRY_DELAY)
                logger.warning(
                    f"{account} {game_cfg['name']} 触发验证码 "
                    f"(第 {attempt + 1}/{CAPTCHA_MAX_RETRIES} 次)，"
                    f"等待 {delay:.0f} 秒后重试"
                )
                await asyncio.sleep(delay)
                continue
            logger.warning(f"{account} {game_cfg['name']} 验证码重试耗尽，签到失败")
            return _SignOutcome(
                {
                    "account": account,
                    "game": game_cfg["name"],
                    "platform": "米游社",
                    "status": "风控",
                    "reward": "",
                    "reason": "触发极验验证码，重试次数耗尽",
                },
                cookie,
            )

        # ---- 成功 ----
        if retcode == 0:
            reward = ""
            award = data.get("award", {})
            if award:
                reward = f"{award.get('name', '')}x{award.get('cnt', 1)}"
            logger.info(f"{account} {game_cfg['name']} 签到成功")
            return _SignOutcome(
                {
                    "account": account,
                    "game": game_cfg["name"],
                    "platform": "米游社",
                    "status": "成功",
                    "reward": reward,
                    "reason": "",
                },
                cookie,
            )

        # ---- 已签到 ----
        if retcode != -100 and (
            retcode == -5003 or "请勿重复签到" in rsp.get("message", "")
        ):
            return _SignOutcome(
                {
                    "account": account,
                    "game": game_cfg["name"],
                    "platform": "米游社",
                    "status": "已签到",
                    "reward": "",
                    "reason": "",
                },
                cookie,
            )

        # ---- -100: cookie_token 过期，尝试多种方式恢复 ----
        if retcode == -100:
            parsed = _parse_cookie(cookie)
            has_stoken = "stoken" in parsed
            has_v2 = "cookie_token_v2" in parsed
            current_cookie_token = str(parsed.get("cookie_token") or "").strip()
            if current_cookie_token:
                rejected_cookie_tokens.add(current_cookie_token)

            refreshed = False

            # 方式 1: 用 stoken 派生新 cookie_token
            if has_stoken and "mid" in parsed and attempt < CAPTCHA_MAX_RETRIES:
                stuid = _get_stuid(parsed)
                logger.warning(
                    f"{account} {game_cfg['name']} cookie_token 过期，"
                    f"尝试用 stoken 刷新"
                )
                try:
                    new_token, new_uid = await derive_miyoushe_cookie_token(
                        parsed["stoken"],
                        parsed["mid"],
                        stuid,
                        proxy=proxy,
                    )
                    new_token_text = str(new_token or "").strip()
                    if new_token_text and new_token_text not in rejected_cookie_tokens:
                        parsed["cookie_token"] = new_token_text
                        if new_uid:
                            _ensure_uid_aliases(parsed, new_uid)
                        cookie = _build_cookie_str(parsed)
                        refreshed = True
                except Exception as e:
                    _log_miyoushe_exception("stoken 刷新失败", e)

            # 方式 2: 用 cookie_token_v2 替换 cookie_token
            if not refreshed and has_v2 and attempt < CAPTCHA_MAX_RETRIES:
                v2_candidate = str(parsed.get("cookie_token_v2") or "").strip()
                if v2_candidate and v2_candidate not in rejected_cookie_tokens:
                    logger.info(
                        f"{account} {game_cfg['name']} 尝试用 cookie_token_v2 替代"
                    )
                    parsed["cookie_token"] = v2_candidate
                    cookie = _build_cookie_str(parsed)
                    refreshed = True

            # 方式 3: 用 ltoken 替换 cookie_token
            if not refreshed and "ltoken" in parsed and attempt < CAPTCHA_MAX_RETRIES:
                ltoken_candidate = str(parsed.get("ltoken") or "").strip()
                if ltoken_candidate and ltoken_candidate not in rejected_cookie_tokens:
                    logger.info(f"{account} {game_cfg['name']} 尝试用 ltoken 替代")
                    parsed["cookie_token"] = ltoken_candidate
                    cookie = _build_cookie_str(parsed)
                    refreshed = True

            if refreshed:
                cookies = parsed.copy()
                await asyncio.sleep(random.uniform(1.0, 3.0))
                continue

            return _SignOutcome(
                {
                    "account": account,
                    "game": game_cfg["name"],
                    "platform": "米游社",
                    "status": "失败",
                    "reward": "",
                    "reason": "请登录后重试（cookie_token 过期，无可用替代 token）",
                },
                cookie,
            )

        # ---- retcode 1034：高频风控 ----
        if retcode == 1034:
            if attempt < CAPTCHA_MAX_RETRIES:
                delay = random.uniform(*CAPTCHA_RETRY_DELAY)
                logger.warning(
                    f"{account} {game_cfg['name']} 高频风控 (retcode=1034) "
                    f"(第 {attempt + 1}/{CAPTCHA_MAX_RETRIES} 次)，"
                    f"等待 {delay:.0f} 秒后重试"
                )
                await asyncio.sleep(delay)
                continue
            else:
                return _SignOutcome(
                    {
                        "account": account,
                        "game": game_cfg["name"],
                        "platform": "米游社",
                        "status": "风控",
                        "reward": "",
                        "reason": "高频风控 (retcode=1034)，重试次数耗尽",
                    },
                    cookie,
                )

        # ---- 其他失败 ----
        message = rsp.get("message", "未知错误")
        logger.warning(f"{account} {game_cfg['name']} 签到失败: {message}")
        return _SignOutcome(
            {
                "account": account,
                "game": game_cfg["name"],
                "platform": "米游社",
                "status": "失败",
                "reward": "",
                "reason": message,
            },
            cookie,
        )

    # 理论上不会到这里
    return _SignOutcome(
        {
            "account": account,
            "game": game_cfg["name"],
            "platform": "米游社",
            "status": "失败",
            "reward": "",
            "reason": "签到流程异常退出",
        },
        cookie,
    )
