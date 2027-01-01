#   AUTO-MAS: A Multi-Script, Multi-Config Management and Automation Software
#   Copyright © 2024-2025 DLmaster361
#   Copyright © 2025-2026 AUTO-MAS Team
#
#   This file incorporates API compatibility knowledge from the following
#   projects. Password login is adapted for one-time local use; SMS login is
#   intentionally not used here:
#       taygedo-auto-attendance Copyright © 2026 zzstar101
#       NTE-Auto-Sign Copyright © 2026 Candy-QAQ
#       https://github.com/zzstar101/taygedo-auto-attendance
#       https://github.com/Candy-QAQ/NTE-Auto-Sign
#
#   This file is part of AUTO-MAS.
#
#   AUTO-MAS is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as published
#   by the Free Software Foundation, either version 3 of the License, or
#   (at your option) any later version.
#
#   AUTO-MAS is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty of
#   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
#   GNU Affero General Public License for more details.
#
#   You should have received a copy of the GNU Affero General Public License
#   along with AUTO-MAS. If not, see <https://www.gnu.org/licenses/>.

"""塔吉多社区签到和云异环时长服务。

凭据字段支持两种形式：完整 JSON 对象，或只包含 refreshToken 的纯文本。
JSON 形式与公开参考项目的账号结构兼容，可选携带 cloudToken/cloudUserId。
账号密码只用于一次性换取 Token，不会写入本地配置；本模块不实现短信或未经验证的二维码登录。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import secrets
import string
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field

import httpx
from auto_mas_core.host.utils import format_exception_reason, get_logger
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

from ..http import create_community_client
from ..results import merge_community_sign_result

logger = get_logger("塔吉多社区")

TAYGEDO_BASE_URL = "https://bbs-api.tajiduo.com"
LAOHU_BASE_URL = "https://user.laohu.com"
REFRESH_TOKEN_URL = f"{TAYGEDO_BASE_URL}/usercenter/api/refreshToken"
USER_CENTER_LOGIN_URL = f"{TAYGEDO_BASE_URL}/usercenter/api/login"
GAME_ROLES_URL = f"{TAYGEDO_BASE_URL}/usercenter/api/v2/getGameRoles"
GAME_RECORD_CARDS_URL = f"{TAYGEDO_BASE_URL}/apihub/api/getGameRecordCard"
APP_SIGNIN_URL = f"{TAYGEDO_BASE_URL}/apihub/api/signin"
GAME_SIGNIN_STATE_URL = f"{TAYGEDO_BASE_URL}/apihub/awapi/signin/state"
GAME_SIGNIN_REWARDS_URL = f"{TAYGEDO_BASE_URL}/apihub/awapi/sign/rewards"
GAME_SIGNIN_URL = f"{TAYGEDO_BASE_URL}/apihub/awapi/sign"
CLOUD_USER_INFO_URL = "https://user.laohu.com/cloud/game/getUserInfo"

DEFAULT_GAME_ID = "1289"
TAYGEDO_GAME_IDS = ("1256", "1289")
TAYGEDO_GAME_NAMES = {
    "1256": "幻塔",
    "1289": "异环",
}
# 1257 未在已核对的角色卡响应中确认，暂不查询该游戏。
APP_VERSION = "1.1.0"
# 游戏角色列表接口使用 1.1.0；用户中心登录、刷新、角色卡和社区签到接口使用 1.2.5。
TAYGEDO_NATIVE_APP_VERSION = "1.2.5"
TAYGEDO_COMMUNITY_IDS = ("1", "2")
# 社区签到 ID 与已绑定游戏 ID 对应；未绑定的游戏不触发对应社区签到。
TAYGEDO_COMMUNITY_GAME_IDS = {
    "1": "1256",
    "2": "1289",
}
TAYGEDO_COMMUNITY_NAMES = {
    "1": "幻塔",
    "2": "异环",
}
APP_USER_AGENT = "okhttp/4.12.0"
TAYGEDO_LOGIN_APP_ID = "10551"
TAYGEDO_LOGIN_APP_VERSION = "1.2.5"
TAYGEDO_LOGIN_DS_SECRET = "pUds3dfMkl"

LAOHU_SECRET = "89155cc4e8634ec5b1b6364013b23e3e"
LAOHU_APP_ID = "10550"
LAOHU_CHANNEL_ID = "1"
LAOHU_VERSION_CODE = "17"
LAOHU_SDK_VERSION = "4.327.0"
LAOHU_DEVICE_MODEL = "Pixel 6"
LAOHU_DEVICE_SYS = "14"
LAOHU_USER_AGENT = (
    "LaohuSDK/4.327.0 (android os 14;mobile manufacturer Google; model Pixel 6)"
)
LAOHU_LOGIN_URL = f"{LAOHU_BASE_URL}/openApi/secureLogin"

CLOUD_APP_ID = "10597"
CLOUD_APP_KEY = "f1b7f11fc3774f898e387368cce4da04"
CLOUD_CHANNEL_ID = "9"
CLOUD_BID = "com.pwrd.cloud.yh.laohu"
CLOUD_SDK_VERSION = "1.34.0"
CLOUD_APP_VERSION = "1.1.0"


@dataclass
class _TaygedoRuntimeCredential:
    """跟踪一次调用内产生的凭据对象，确保运行期临时数据可清理。"""

    values: list[dict[str, object]] = field(default_factory=list)
    refresh_attempted: bool = False
    refresh_succeeded: bool = False
    credential_update_delivered: bool = False

    def track(self, credential: dict[str, object]) -> dict[str, object]:
        if not any(item is credential for item in self.values):
            self.values.append(credential)
        return credential

    def persistable(
        self,
        credential: dict[str, object],
        *,
        drop_access_token: bool = True,
    ) -> dict[str, object]:
        """复制可持久化快照，按调用方需要保留或移除 accessToken。"""

        self.track(credential)
        persisted = dict(credential)
        if drop_access_token:
            persisted.pop("accessToken", None)
        persisted.pop("_gameRoles", None)
        persisted.pop("_gameRolesComplete", None)
        return persisted

    def clear(self) -> None:
        """清理本次调用持有的可变凭据对象。"""

        for credential in self.values:
            credential.clear()
        self.values.clear()


def _is_expected_taygedo_exception(error: Exception) -> bool:
    """判断可预期的凭据、上游或网络失败。"""

    return isinstance(
        error,
        (ValueError, httpx.HTTPError, TimeoutError, ConnectionError),
    )


def _log_taygedo_exception(stage: str, error: Exception) -> str:
    """按异常类型记录塔吉多失败，并返回安全的非空原因。"""

    expected = _is_expected_taygedo_exception(error)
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


def parse_taygedo_credential(raw: str) -> dict[str, object]:
    """解析纯 refreshToken 或参考项目兼容的 JSON 凭据。"""

    text = str(raw or "").strip()
    if not text:
        return {}

    if text.startswith("{"):
        try:
            value = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError("塔吉多凭据 JSON 格式无效") from exc
        if not isinstance(value, dict):
            raise ValueError("塔吉多凭据必须是 JSON 对象")
        credential = dict(value)
    else:
        credential = {"refreshToken": text}

    aliases = {
        "refresh_token": "refreshToken",
        "access_token": "accessToken",
        "device_id": "deviceId",
        "cloud_token": "cloudToken",
        "cloud_user_id": "cloudUserId",
        "cloud_device_id": "cloudDeviceId",
        "role_name": "roleName",
    }
    for source, target in aliases.items():
        if target not in credential and credential.get(source) is not None:
            credential[target] = credential[source]

    for key in (
        "refreshToken",
        "accessToken",
        "uid",
        "deviceId",
        "gameId",
        "cloudToken",
        "cloudUserId",
        "cloudDeviceId",
        "cloudRemainingDuration",
        "roleName",
    ):
        if credential.get(key) is not None:
            credential[key] = str(credential[key]).strip()

    if isinstance(credential.get("roleIds"), str):
        credential["roleIds"] = [
            part.strip() for part in credential["roleIds"].split(",") if part.strip()
        ]

    # 丢弃不在已知游戏集合中的旧元数据，避免刷新凭据时复用未知角色名。
    if (
        credential.get("gameId") not in (None, "")
        and credential["gameId"] not in TAYGEDO_GAME_IDS
    ):
        credential.pop("gameId", None)
        credential.pop("roleName", None)
        credential.pop("roleIds", None)

    return credential


def validate_taygedo_credential(raw: str) -> dict[str, object]:
    """校验塔吉多及云异环凭据的本地字段完整性。"""

    credential = parse_taygedo_credential(raw)
    if not credential:
        raise ValueError("塔吉多凭据不能为空")

    has_community = bool(
        credential.get("refreshToken") or credential.get("accessToken")
    )
    has_cloud_token = bool(credential.get("cloudToken"))
    has_cloud_user = bool(credential.get("cloudUserId"))
    if has_cloud_token != has_cloud_user:
        raise ValueError("云异环凭据必须同时包含 cloudToken 和 cloudUserId")
    if not has_community and not has_cloud_token:
        raise ValueError(
            "塔吉多凭据缺少 refreshToken/accessToken 或 cloudToken/cloudUserId"
        )
    return credential


def serialize_taygedo_credential(credential: Mapping[str, object]) -> str:
    """以稳定、可再次导入的 JSON 保存凭据，不写入日志。"""

    persisted: dict[str, object] = {}
    for key in (
        "refreshToken",
        "accessToken",
        "uid",
        "deviceId",
        "gameId",
        "roleName",
        "cloudToken",
        "cloudUserId",
        "cloudDeviceId",
        "cloudRemainingDuration",
    ):
        value = credential.get(key)
        if value not in (None, ""):
            persisted[key] = str(value)
    role_ids = credential.get("roleIds")
    if isinstance(role_ids, list) and role_ids:
        persisted["roleIds"] = [str(item) for item in role_ids if str(item).strip()]
    return json.dumps(persisted, ensure_ascii=False, separators=(",", ":"))


async def login_taygedo_with_password(
    phone: str,
    password: str,
    *,
    existing_raw: str = "",
    device_id: str | None = None,
    proxy: str | None = None,
) -> dict[str, object]:
    """一次性使用账号密码换取塔吉多访问凭据，不保存密码。"""

    phone_value = str(phone or "").strip()
    password_value = str(password or "")
    if not phone_value:
        raise ValueError("塔吉多账号或手机号为空")
    if not password_value:
        raise ValueError("塔吉多密码为空")

    try:
        credential = parse_taygedo_credential(existing_raw)
    except ValueError:
        # 新登录成功后会覆盖旧凭据，旧的损坏 JSON 不应阻断重新登录。
        credential = {}
    login_device_id = str(
        device_id or credential.get("deviceId") or _stable_device_id(phone_value)
    ).strip()

    async with create_community_client(proxy=proxy) as client:
        laohu_token, laohu_user_id = await _laohu_password_login(
            client,
            phone_value,
            password_value,
            login_device_id,
        )
        user_center = await _user_center_login(
            client,
            laohu_token,
            laohu_user_id,
            login_device_id,
        )

    credential.update(
        {
            "accessToken": user_center["accessToken"],
            "refreshToken": user_center["refreshToken"],
            "uid": user_center["uid"],
            "deviceId": login_device_id,
            "gameId": credential.get("gameId") or DEFAULT_GAME_ID,
            # Laohu 登录凭据同时用于云异环每日首次登录时长查询。
            "cloudToken": laohu_token,
            "cloudUserId": laohu_user_id,
            "cloudDeviceId": login_device_id,
        }
    )
    try:
        return await _attach_role_name(credential, proxy=proxy)
    except Exception as exc:
        # 角色名只用于展示，不能让已获得的登录凭据丢失。
        logger.debug(f"塔吉多登录后角色信息获取跳过: {type(exc).__name__}")
        return credential


async def _laohu_password_login(
    client: httpx.AsyncClient,
    phone: str,
    password: str,
    device_id: str,
) -> tuple[str, str]:
    data = _laohu_android_base_params(device_id, str(int(time.time() * 1000)))
    data.update(
        {
            "password": _aes_base64_encode(password),
            "username": _aes_base64_encode(phone),
        }
    )
    response = await client.post(
        LAOHU_LOGIN_URL,
        headers={
            "content-type": "application/x-www-form-urlencoded;charset=UTF-8",
            "user-agent": LAOHU_USER_AGENT,
            "robot-auth-type": "2",
        },
        data=_signed_laohu_data(data),
        timeout=30.0,
    )
    payload = _read_json(response, "塔吉多账号密码登录")
    result = payload.get("result")
    user_id = ""
    token = ""
    if isinstance(result, dict):
        token = str(result.get("token") or "").strip()
        user_id = str(result.get("userId") or "").strip()
    if (
        not response.is_success
        or not _is_code(payload.get("code"), 0)
        or not token
        or not user_id
    ):
        raise _login_api_error("塔吉多账号密码登录", response, payload)
    return token, user_id


async def _user_center_login(
    client: httpx.AsyncClient,
    token: str,
    user_id: str,
    device_id: str,
) -> dict[str, str]:
    attempt = await _request_user_center_login(
        client,
        token,
        user_id,
        device_id,
        compat=False,
    )
    if (
        _is_code(attempt[1].get("code"), 1)
        and str(attempt[1].get("message") or attempt[1].get("msg") or "").strip()
        == "系统错误"
    ):
        compatible = await _request_user_center_login(
            client,
            token,
            user_id,
            device_id,
            compat=True,
        )
        if compatible[0].is_success and _is_code(compatible[1].get("code"), 0):
            attempt = compatible

    response, payload = attempt
    data = payload.get("data")
    if (
        not response.is_success
        or not _is_code(payload.get("code"), 0)
        or not isinstance(data, dict)
    ):
        raise _login_api_error("塔吉多用户中心登录", response, payload)
    access_token = str(data.get("accessToken") or "").strip()
    refresh_token = str(data.get("refreshToken") or "").strip()
    uid = str(data.get("uid") or "").strip()
    if not access_token or not refresh_token or not uid:
        raise ValueError("塔吉多用户中心登录未返回完整 Token")
    return {
        "accessToken": access_token,
        "refreshToken": refresh_token,
        "uid": uid,
    }


async def _request_user_center_login(
    client: httpx.AsyncClient,
    token: str,
    user_id: str,
    device_id: str,
    *,
    compat: bool,
) -> tuple[httpx.Response, dict[str, object]]:
    if compat:
        headers = {
            "authorization": "",
            "appversion": APP_VERSION,
            "platform": "android",
            "uid": "10000000",
            "deviceid": device_id,
            "content-type": "application/x-www-form-urlencoded",
            "user-agent": APP_USER_AGENT,
        }
    else:
        headers = {
            "accept": "application/json, text/plain, */*",
            "authorization": "",
            "appVersion": TAYGEDO_LOGIN_APP_VERSION,
            "platform": "android",
            "uid": "0",
            "debug-uid": "3",
            "deviceId": device_id,
            "ds": _make_login_ds(),
            "content-type": "application/x-www-form-urlencoded",
            "user-agent": APP_USER_AGENT,
        }
    response = await client.post(
        USER_CENTER_LOGIN_URL,
        headers=headers,
        data={
            "token": token,
            "userIdentity": user_id,
            "appId": TAYGEDO_LOGIN_APP_ID,
        },
        timeout=30.0,
    )
    return response, _read_json(response, "塔吉多用户中心登录")


def _laohu_android_base_params(device_id: str, timestamp: str) -> dict[str, str]:
    return {
        "adm": "",
        "appId": LAOHU_APP_ID,
        "bid": "com.pwrd.htassistant",
        "channelId": LAOHU_CHANNEL_ID,
        "deviceId": device_id,
        "deviceModel": LAOHU_DEVICE_MODEL,
        "deviceName": LAOHU_DEVICE_MODEL,
        "deviceSys": LAOHU_DEVICE_SYS,
        "deviceType": LAOHU_DEVICE_MODEL,
        "idfa": "",
        "mac": "",
        "sdkVersion": LAOHU_SDK_VERSION,
        "t": timestamp,
        "version": LAOHU_VERSION_CODE,
    }


def _signed_laohu_data(data: Mapping[str, str]) -> dict[str, str]:
    signed = dict(data)
    signed["sign"] = _md5_join(data, LAOHU_SECRET)
    return signed


def _aes_base64_encode(value: str) -> str:
    key = LAOHU_SECRET[-16:].encode("utf-8")
    cipher = AES.new(key, AES.MODE_ECB)
    return base64.b64encode(
        cipher.encrypt(pad(value.encode("utf-8"), AES.block_size))
    ).decode("ascii")


def _make_login_ds() -> str:
    timestamp = str(int(time.time()))
    alphabet = string.ascii_letters + string.digits
    nonce = "".join(secrets.choice(alphabet) for _ in range(8))
    signature = hashlib.md5(
        f"{timestamp}{nonce}{TAYGEDO_LOGIN_APP_VERSION}{TAYGEDO_LOGIN_DS_SECRET}".encode(
            "utf-8"
        )
    ).hexdigest()
    return f"{timestamp},{nonce},{signature}"


def _is_code(value: object, expected: int) -> bool:
    """兼容上游以数字或字符串返回状态码。"""

    return str(value).strip() == str(expected)


def _login_api_error(
    endpoint: str,
    response: httpx.Response,
    data: Mapping[str, object],
) -> ValueError:
    # 不带响应正文，防止上游错误内容回显用户身份或认证数据。
    return ValueError(f"{endpoint}失败（HTTP {response.status_code}）")


async def refresh_taygedo_credential(
    raw: str,
    *,
    proxy: str | None = None,
) -> dict[str, object]:
    """用已有 refreshToken 获取最新 accessToken，并返回可保存凭据。"""

    credential = parse_taygedo_credential(raw)
    refresh_token = str(credential.get("refreshToken") or "").strip()
    if not refresh_token:
        raise ValueError("塔吉多凭据缺少 refreshToken")
    request_device_id = str(
        credential.get("deviceId") or credential.get("cloudDeviceId") or ""
    ).strip()
    if not request_device_id:
        # 参考客户端会复用设备标识；旧的纯 refreshToken 凭据没有该字段时，
        # 用 refreshToken 派生稳定值，避免每天以不同设备发起刷新。
        request_device_id = _stable_device_id(refresh_token)

    cloud_token = str(credential.get("cloudToken") or "").strip()
    cloud_user_id = str(credential.get("cloudUserId") or "").strip()
    async with create_community_client(proxy=proxy) as client:
        response = await client.post(
            REFRESH_TOKEN_URL,
            headers={
                "accept": "application/json, text/plain, */*",
                "authorization": refresh_token,
                "deviceId": request_device_id,
                "appVersion": TAYGEDO_LOGIN_APP_VERSION,
                "platform": "android",
                "uid": str(credential.get("uid") or "0"),
                "debug-uid": "3",
                "ds": _make_login_ds(),
                "content-type": "application/x-www-form-urlencoded",
                "user-agent": APP_USER_AGENT,
            },
            timeout=30.0,
        )
        data: dict[str, object] | None = None
        try:
            data = _read_json(response, "塔吉多刷新 Token")
        except ValueError:
            if response.status_code not in (401, 402, 403):
                raise

        code = data.get("code") if data is not None else None
        refresh_rejected = response.status_code in (401, 402, 403) or any(
            _is_code(code, value) for value in (22, 401, 402, 403, 4011)
        )
        if (
            response.is_success
            and data is not None
            and _is_code(code, 0)
            and isinstance(data.get("data"), dict)
        ):
            refreshed = data["data"]
        elif refresh_rejected and cloud_token and cloud_user_id:
            # refreshToken 被明确拒绝时，复用登录时保存的老虎侧会话重建用户中心
            # Token；该路径不需要也不会持久化账号密码。
            refreshed = await _user_center_login(
                client,
                cloud_token,
                cloud_user_id,
                request_device_id,
            )
        elif data is None:
            raise ValueError(f"塔吉多刷新 Token 被拒绝（HTTP {response.status_code}）")
        else:
            raise _api_error("塔吉多刷新 Token", response, data)

    access_token = str(refreshed.get("accessToken") or "").strip()
    if not access_token:
        raise ValueError("塔吉多刷新接口未返回 accessToken")
    credential["accessToken"] = access_token
    # 已核对的刷新协议会成对返回 accessToken/refreshToken；缺少轮换后的
    # refreshToken 时不能继续保存旧值，否则下一次续期可能再次使用已消费令牌。
    refresh_token_value = str(
        refreshed.get("refreshToken") or refreshed.get("refresh_token") or ""
    ).strip()
    if not refresh_token_value:
        raise ValueError("塔吉多刷新接口未返回 refreshToken")
    credential["refreshToken"] = refresh_token_value
    if refreshed.get("uid") is not None:
        credential["uid"] = str(refreshed["uid"])
    credential.setdefault("gameId", DEFAULT_GAME_ID)
    if not str(credential.get("deviceId") or "").strip():
        credential["deviceId"] = request_device_id
    # 刷新只负责认证字段；角色发现由后续社区游戏任务链路统一完成，
    # 避免刷新阶段重复请求角色接口并污染持久化元数据。
    return credential


async def sign_taygedo(
    raw: str,
    *,
    proxy: str | None = None,
    on_credential_update: Callable[[str], Awaitable[None]] | None = None,
    enabled_games: frozenset[str] | None = None,
) -> tuple[list[dict[str, object]], dict[str, object]]:
    """执行一次塔吉多社区调用，并按刷新结果处理运行期访问 Token。"""

    runtime = _TaygedoRuntimeCredential()
    credential = runtime.track(parse_taygedo_credential(raw))
    try:
        results, effective_credential = await _run_taygedo(
            raw,
            credential,
            runtime=runtime,
            proxy=proxy,
            on_credential_update=on_credential_update,
            enabled_games=enabled_games,
        )
        persisted = runtime.persistable(
            effective_credential,
            # 刷新后的 accessToken 与轮换后的 refreshToken 成对保存；后续调用
            # 先复用当前会话，只有明确鉴权失败才再次触碰 refreshToken。
            drop_access_token=False,
        )
        if (
            runtime.refresh_succeeded
            and on_credential_update is not None
            and not runtime.credential_update_delivered
        ):
            try:
                await on_credential_update(serialize_taygedo_credential(persisted))
                runtime.credential_update_delivered = True
            except Exception as exc:
                _log_taygedo_exception("塔吉多凭据回写失败", exc)
        return results, persisted
    finally:
        runtime.clear()


async def _run_taygedo(
    raw: str,
    credential: dict[str, object],
    *,
    runtime: _TaygedoRuntimeCredential,
    proxy: str | None = None,
    on_credential_update: Callable[[str], Awaitable[None]] | None = None,
    enabled_games: frozenset[str] | None = None,
) -> tuple[list[dict[str, object]], dict[str, object]]:
    """执行塔吉多社区签到、应用内游戏日常任务和云异环时长查询。"""

    active_game_ids = frozenset(
        game_id
        for game_id in TAYGEDO_GAME_NAMES
        if enabled_games is None or game_id in enabled_games
    )
    cloud_enabled = enabled_games is None or "cloud" in enabled_games
    community_ids = tuple(
        community_id
        for community_id in TAYGEDO_COMMUNITY_IDS
        if TAYGEDO_COMMUNITY_GAME_IDS.get(community_id) in active_game_ids
    )

    refresh_error_reason: str | None = None

    async def publish_refreshed_credential(
        refreshed_credential: dict[str, object],
    ) -> None:
        """在刷新返回后立即写穿认证快照，避免取消窗口丢失轮换 Token。"""

        if on_credential_update is None:
            return
        serialized = serialize_taygedo_credential(
            runtime.persistable(
                refreshed_credential,
                drop_access_token=False,
            )
        )
        update_task = asyncio.ensure_future(on_credential_update(serialized))
        try:
            # 刷新 Token 的回写必须完成后才能允许外层取消；否则一次性
            # refreshToken 可能已被消费但新值尚未落盘。
            await asyncio.shield(update_task)
        except asyncio.CancelledError:
            await asyncio.gather(update_task, return_exceptions=True)
            raise
        except Exception as exc:
            _log_taygedo_exception("塔吉多凭据即时回写失败", exc)
            return
        runtime.credential_update_delivered = True

    if not _has_usable_taygedo_session(credential) and credential.get("refreshToken"):
        runtime.refresh_attempted = True
        try:
            credential = runtime.track(
                await refresh_taygedo_credential(raw, proxy=proxy)
            )
            runtime.refresh_succeeded = True
            await publish_refreshed_credential(credential)
        except Exception as exc:
            # 塔吉多 refreshToken 失效时仍继续查询同一凭据中的云异环时长。
            refresh_error_reason = _log_taygedo_exception(
                "塔吉多刷新 Token 失败",
                exc,
            )

    results: list[dict[str, object]] = []
    access_token = str(credential.get("accessToken") or "").strip()
    uid = str(credential.get("uid") or "").strip()
    device_id = str(credential.get("deviceId") or "").strip()
    if not device_id and uid:
        # 旧凭据可能只含 accessToken/uid；在本次运行内保持设备值稳定，
        # 后续有 refreshToken 时由 refresh_taygedo_credential 继续复用它。
        device_id = _stable_device_id(
            str(credential.get("refreshToken") or uid or access_token)
        )
        credential["deviceId"] = device_id
    account = str(credential.get("roleName") or uid or "未知用户")

    cloud_token = str(credential.get("cloudToken") or "").strip()
    cloud_user_id = str(credential.get("cloudUserId") or "").strip()
    cloud_account = account if account != "未知用户" else cloud_user_id
    cloud_before = _to_optional_int(credential.get("cloudRemainingDuration"))
    cloud_device_id = (
        str(
            credential.get("cloudDeviceId")
            or device_id
            or _stable_device_id(cloud_user_id)
        )
        if cloud_user_id
        else ""
    )
    cloud_enabled_in_round = bool(cloud_enabled and cloud_token and cloud_user_id)

    async def fetch_cloud_duration() -> tuple[
        dict[str, int | None] | None, Exception | None
    ]:
        """并发拉取云异环每日首登时长；异常交由主流程统一汇总为失败结果。"""

        # 云异环每日首次登录时长与两个签到接口互不依赖，并发发起以缩短等待时间。
        try:
            return (
                await get_cloud_duration(
                    cloud_token,
                    cloud_user_id,
                    cloud_device_id,
                    proxy=proxy,
                ),
                None,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            return None, exc

    cached_roles: list[dict[str, str]] | None = None
    cached_lookup_complete: bool | None = None

    async def run_taygedo_actions(
        action_access_token: str,
        action_uid: str,
        action_device_id: str,
        *,
        previous_community: list[tuple[str, str, str, str]] | None = None,
        previous_games: list[dict[str, str]] | None = None,
    ) -> tuple[list[tuple[str, str, str, str]], list[dict[str, str]]]:
        """执行社区和游戏日常动作；鉴权恢复时只重跑认证失败项。"""

        is_retry = previous_community is not None or previous_games is not None
        previous_community = previous_community or []
        previous_games = previous_games or []
        action_roles = cached_roles
        action_lookup_complete = (
            bool(cached_lookup_complete) if cached_roles is not None else None
        )
        if action_roles is None:
            try:
                (
                    action_roles,
                    action_lookup_complete,
                ) = await _get_taygedo_game_roles_with_status(
                    action_access_token,
                    action_uid,
                    action_device_id,
                    proxy=proxy,
                    # 角色发现的入口就按本轮开启项收敛，关闭的游戏不发请求、
                    # 也不会因为查询失败把「角色接口未查全」带给汇总。
                    game_ids=_enabled_game_ids(active_game_ids),
                )
            except Exception as exc:
                if is_retry:
                    # 二次角色发现失败时没有任何新的可替换结果，保留首轮
                    # 已结算成功与未恢复失败，不整体覆盖。
                    return list(previous_community), list(previous_games)
                role_failure_reason = _log_taygedo_exception(
                    "塔吉多角色发现失败",
                    exc,
                )
                community_results = [
                    (
                        TAYGEDO_COMMUNITY_NAMES[community_id],
                        "失败",
                        role_failure_reason,
                        "",
                    )
                    for community_id in community_ids
                ]
                game_results = (
                    [
                        {
                            "account": account,
                            "game": "应用内游戏",
                            "platform": "塔吉多",
                            "status": "失败",
                            "reward": "",
                            "reason": role_failure_reason,
                        }
                    ]
                    if active_game_ids
                    else []
                )
                return community_results, game_results

        action_community_ids = _taygedo_community_ids_for_roles(
            action_roles,
            enabled_games=active_game_ids,
        )

        def is_pending(status: str, reason: str) -> bool:
            return status not in ("成功", "已签到") and _taygedo_reason_is_auth_failure(
                reason
            )

        if is_retry:
            pending_community_names = {
                name
                for name, status, reason, _reward in previous_community
                if is_pending(status, reason)
            }
            pending_community_ids = tuple(
                community_id
                for community_id in action_community_ids
                if TAYGEDO_COMMUNITY_NAMES[community_id] in pending_community_names
            )
            pending_games = [
                item
                for item in previous_games
                if is_pending(
                    str(item.get("status") or ""),
                    str(item.get("reason") or ""),
                )
            ]
            retry_all_roles = any(
                item.get("game") == "应用内游戏" for item in pending_games
            )
            pending_game_keys = {
                (str(item.get("game") or ""), str(item.get("account") or ""))
                for item in pending_games
                if item.get("game") != "应用内游戏" and not item.get("_roleKey")
            }
            pending_role_ids = {
                str(item.get("_roleKey") or "")
                for item in pending_games
                if item.get("game") != "应用内游戏" and item.get("_roleKey")
            }
            pending_roles = (
                list(action_roles)
                if retry_all_roles
                else [
                    role
                    for role in action_roles
                    if _taygedo_role_identity(role) in pending_role_ids
                    or (
                        not pending_role_ids
                        and (
                            _taygedo_game_name(
                                str(role.get("gameId") or ""),
                                role.get("gameName"),
                            ),
                            _taygedo_role_account(role),
                        )
                        in pending_game_keys
                    )
                ]
            )
        else:
            pending_community_ids = action_community_ids
            pending_roles = list(action_roles)

        async def run_community() -> list[tuple[str, str, str, str]]:
            try:
                return await _community_sign(
                    action_access_token,
                    action_uid,
                    action_device_id,
                    community_ids=pending_community_ids,
                    proxy=proxy,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                failure_reason = _log_taygedo_exception("塔吉多社区签到异常", exc)
                if refresh_error_reason is not None:
                    failure_reason = f"{refresh_error_reason}; {failure_reason}"
                return [
                    (
                        TAYGEDO_COMMUNITY_NAMES[community_id],
                        "失败",
                        failure_reason,
                        "",
                    )
                    for community_id in pending_community_ids
                ]

        async def run_games() -> list[dict[str, str]]:
            if is_retry and not pending_roles:
                return []
            try:
                return await _sign_taygedo_games(
                    action_access_token,
                    action_uid,
                    action_device_id,
                    account,
                    proxy=proxy,
                    roles=pending_roles,
                    lookup_complete=action_lookup_complete,
                    enabled_games=active_game_ids,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                reason = _log_taygedo_exception("塔吉多应用内游戏日常任务异常", exc)
                return (
                    [
                        {
                            "account": account,
                            "game": "应用内游戏",
                            "platform": "塔吉多",
                            "status": "失败",
                            "reward": "",
                            "reason": reason,
                        }
                    ]
                    if active_game_ids and (not is_retry or pending_roles)
                    else []
                )

        # 社区与游戏日常互不依赖：同一次调用作用域内并发，TaskGroup 退出即保证两者都已收尾，
        # 也避免用裸 asyncio.create_task 留下脱离宿主管控的并发任务。
        async with asyncio.TaskGroup() as action_group:
            community_handle = (
                action_group.create_task(run_community())
                if pending_community_ids
                else None
            )
            game_handle = (
                action_group.create_task(run_games())
                if active_game_ids and (not is_retry or pending_roles)
                else None
            )
        community_results = community_handle.result() if community_handle else []
        game_results = game_handle.result() if game_handle else []
        if is_retry:
            community_results, game_results = _merge_taygedo_retry_results(
                previous_community,
                previous_games,
                community_results,
                game_results,
                retry_all_roles=retry_all_roles,
            )
        return community_results, game_results

    async def run_main_flow() -> None:
        """在云时长查询并发进行时完成社区与游戏签到的主流程。"""

        nonlocal credential, refresh_error_reason, access_token, uid
        nonlocal cached_roles, cached_lookup_complete

        if _has_usable_taygedo_session(credential):
            request_device_id = device_id or _stable_device_id(access_token)
            cached_roles = credential.pop("_gameRoles", None)
            cached_lookup_complete = credential.pop("_gameRolesComplete", None)
            if not isinstance(cached_roles, list):
                cached_roles = None

            # 社区签到和应用内游戏日常任务互不依赖，同时发起以减少整体等待时间。
            if community_ids or active_game_ids:
                community_results, game_results = await run_taygedo_actions(
                    access_token,
                    uid,
                    request_device_id,
                )
            else:
                # 只开了云异环：不碰塔吉多社区接口，云时长由独立任务完成。
                community_results, game_results = [], []

            # accessToken 过期时只恢复一次；只有明确鉴权失败才触碰 refreshToken。
            if (
                credential.get("refreshToken")
                and not runtime.refresh_attempted
                and _taygedo_actions_need_refresh(
                    community_results,
                    game_results,
                )
            ):
                runtime.refresh_attempted = True
                try:
                    refreshed_credential = await refresh_taygedo_credential(
                        raw,
                        proxy=proxy,
                    )
                    credential = runtime.track(refreshed_credential)
                    runtime.refresh_succeeded = True
                    await publish_refreshed_credential(credential)
                    access_token = str(credential.get("accessToken") or "").strip()
                    uid = str(credential.get("uid") or "").strip()
                    request_device_id = str(credential.get("deviceId") or "").strip()
                    if _has_usable_taygedo_session(credential):
                        if community_ids or active_game_ids:
                            community_results, game_results = await run_taygedo_actions(
                                access_token,
                                uid,
                                request_device_id or _stable_device_id(access_token),
                                previous_community=community_results,
                                previous_games=game_results,
                            )
                        else:
                            community_results, game_results = [], []
                except Exception as exc:
                    refresh_error_reason = _log_taygedo_exception(
                        "塔吉多鉴权恢复失败",
                        exc,
                    )

            combined_results: list[dict[str, object]] = [
                dict(item) for item in game_results
            ]
            for community_name, status, reason, reward in community_results:
                community_result: dict[str, object] = {
                    "account": account,
                    "game": community_name,
                    "platform": "塔吉多",
                    "status": status,
                    "reward": reward,
                    "reason": reason,
                }
                matched = [
                    index
                    for index, item in enumerate(combined_results)
                    if item.get("game") == community_name
                ]
                if not matched:
                    # 角色查询异常时保留社区诊断，不能因无法关联角色而隐藏失败。
                    combined_results.append(community_result)
                    continue
                for index in matched:
                    combined_results[index] = merge_community_sign_result(
                        combined_results[index],
                        community_result,
                        include_reward=index == matched[0],
                    )
            results.extend(combined_results)
        elif refresh_error_reason is not None:
            results.extend(
                {
                    "account": account,
                    "game": TAYGEDO_COMMUNITY_NAMES[community_id],
                    "platform": "塔吉多",
                    "status": "失败",
                    "reward": "",
                    "reason": refresh_error_reason,
                }
                for community_id in community_ids
            )
        elif access_token or credential.get("refreshToken"):
            results.extend(
                {
                    "account": account,
                    "game": TAYGEDO_COMMUNITY_NAMES[community_id],
                    "platform": "塔吉多",
                    "status": "失败",
                    "reward": "",
                    "reason": "刷新后缺少 uid 或 accessToken",
                }
                for community_id in community_ids
            )

    cloud_outcome: tuple[dict[str, int | None] | None, Exception | None] | None = None
    if cloud_enabled_in_round:
        try:
            async with asyncio.TaskGroup() as cloud_group:
                cloud_handle = cloud_group.create_task(fetch_cloud_duration())
                await run_main_flow()
        except BaseExceptionGroup as task_group_error:
            # 主流程异常按原样向上抛；TaskGroup 只负责保证云时长查询在同域内收尾。
            raise task_group_error.exceptions[0] from None
        cloud_outcome = cloud_handle.result()
    else:
        await run_main_flow()

    if cloud_outcome is not None:
        duration, cloud_error = cloud_outcome
        if cloud_error is not None:
            cloud_reason_text = _log_taygedo_exception(
                "云异环时长查询异常", cloud_error
            )
            results.append(
                {
                    "account": cloud_account,
                    "game": "云异环",
                    "platform": "云异环",
                    "status": "失败",
                    "reward": "",
                    "reason": cloud_reason_text,
                }
            )
        else:
            try:
                cloud_verified, cloud_completed, cloud_reason = _verify_cloud_duration(
                    before=cloud_before,
                    duration=duration,
                )
                cloud_already_claimed = (
                    duration.get("gave") is not None and duration["gave"] <= 0
                )
                if duration.get("remained") is not None:
                    credential["cloudRemainingDuration"] = str(duration["remained"])
                results.append(
                    {
                        "account": cloud_account,
                        "game": "云异环",
                        "platform": "云异环",
                        "status": (
                            "成功"
                            if cloud_verified
                            else "已签到"
                            if cloud_already_claimed
                            else "失败"
                        ),
                        # 返回剩余时长不等于确认了每日首登奖励；未确认时不把时长混入失败通知。
                        "reward": (
                            _format_duration(duration)
                            if cloud_verified or cloud_already_claimed
                            else ""
                        ),
                        "reason": cloud_reason,
                        "_completed": cloud_completed or cloud_already_claimed,
                    }
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                reason = _log_taygedo_exception("云异环时长查询异常", exc)
                results.append(
                    {
                        "account": cloud_account,
                        "game": "云异环",
                        "platform": "云异环",
                        "status": "失败",
                        "reward": "",
                        "reason": reason,
                    }
                )

    # 稳定角色键只在鉴权恢复合并期间使用，不进入公开结果或日报。
    for item in results:
        item.pop("_roleKey", None)
    return results, credential


def _has_usable_taygedo_session(credential: Mapping[str, object]) -> bool:
    """判断本次调用是否已有可直接使用的访问会话。"""

    return bool(
        str(credential.get("accessToken") or "").strip()
        and str(credential.get("uid") or "").strip()
    )


def _taygedo_reason_is_auth_failure(reason: str) -> bool:
    """只识别明确的会话失效提示，避免普通业务失败触发刷新。"""

    text = str(reason or "").lower()
    return any(
        marker in text
        for marker in (
            "http 401",
            "http 402",
            "http 403",
            "code=401",
            "code=402",
            "code=4011",
            "code=403",
            "auth_expired",
            "access token",
            "access_token",
            "业务码 4011",
            "token失效",
            "token 已失效",
            "令牌失效",
            "授权失效",
            "登录失效",
            "登录已过期",
            "未登录",
            "未授权",
            "invalid token",
            "unauthorized",
            "invalid_token",
        )
    )


def _taygedo_actions_need_refresh(
    community_results: list[tuple[str, str, str, str]],
    game_results: list[dict[str, str]],
) -> bool:
    """判断动作结果是否需要一次受控的 refreshToken 恢复。"""

    entries = [(status, reason) for _name, status, reason, _reward in community_results]
    entries.extend(
        (str(result.get("status", "")), str(result.get("reason", "")))
        for result in game_results
    )
    if not entries:
        return False
    # 社区与游戏请求并发执行；一项成功不能掩盖另一项已经明确失效的会话。
    return any(_taygedo_reason_is_auth_failure(reason) for _status, reason in entries)


def _enabled_game_ids(enabled_games: frozenset[str] | None) -> tuple[str, ...] | None:
    """把开关翻成按协议顺序排列的游戏 ID；`None` 表示不过滤。

    角色发现必须在入口就按本轮开启项收敛：等签到时才筛，关闭游戏的查询失败
    已经被写进 `lookup_complete`，照样会拖出一条「部分角色接口获取失败」。
    """

    if enabled_games is None:
        return None
    return tuple(game_id for game_id in TAYGEDO_GAME_IDS if game_id in enabled_games)


def _taygedo_role_account(role: Mapping[str, object]) -> str:
    """构造与游戏日常结果行一致的账号标签，供鉴权恢复时定位失败角色。"""

    role_id = str(role.get("roleId") or "")
    role_name = str(role.get("roleName") or role_id)
    return f"{role_name}/{role_name}({role_id})"


def _taygedo_role_identity(role: Mapping[str, object]) -> str:
    """角色任务稳定身份：同一游戏内按 roleId，不依赖可变的展示昵称。"""

    return f"{role.get('gameId') or ''}:{role.get('roleId') or ''}"


def _merge_taygedo_retry_results(
    previous_community: list[tuple[str, str, str, str]],
    previous_games: list[dict[str, str]],
    new_community: list[tuple[str, str, str, str]],
    new_games: list[dict[str, str]],
    *,
    retry_all_roles: bool,
) -> tuple[list[tuple[str, str, str, str]], list[dict[str, str]]]:
    """以首轮为底仅替换拿到新结果的待重试项；未恢复失败必须保留。"""

    def is_pending(status: str, reason: str) -> bool:
        return status not in ("成功", "已签到") and _taygedo_reason_is_auth_failure(
            reason
        )

    new_community_names = {item[0] for item in new_community}
    merged_community = [
        item
        for item in previous_community
        if not (is_pending(item[1], item[2]) and item[0] in new_community_names)
    ]

    def game_identity(item: Mapping[str, object]) -> tuple[str, ...]:
        role_key = str(item.get("_roleKey") or "")
        if role_key:
            return ("role", role_key)
        return (
            "label",
            str(item.get("game") or ""),
            str(item.get("account") or ""),
        )

    new_game_keys = {game_identity(item) for item in new_games}
    merged_games: list[dict[str, str]] = []
    for item in previous_games:
        pending = is_pending(
            str(item.get("status") or ""),
            str(item.get("reason") or ""),
        )
        if pending:
            if retry_all_roles and new_games:
                continue
            if game_identity(item) in new_game_keys:
                continue
        merged_games.append(item)
    return merged_community + new_community, merged_games + new_games


async def _sign_taygedo_games(
    access_token: str,
    uid: str,
    device_id: str,
    account: str,
    *,
    proxy: str | None,
    roles: list[dict[str, str]] | None = None,
    lookup_complete: bool | None = None,
    enabled_games: frozenset[str] | None = None,
) -> list[dict[str, str]]:
    """遍历塔吉多绑定游戏并执行每日游戏日常任务。"""

    if roles is None:
        roles, lookup_complete = await _get_taygedo_game_roles_with_status(
            access_token,
            uid,
            device_id,
            proxy=proxy,
            # 只查打开的游戏：关掉的游戏不发角色请求，也不参与「是否查全」。
            game_ids=_enabled_game_ids(enabled_games),
        )
    elif lookup_complete is None:
        lookup_complete = True
    assert lookup_complete is not None
    if enabled_games is not None:
        bound_roles = roles
        roles = [
            role for role in roles if str(role.get("gameId") or "") in enabled_games
        ]
        if not roles and bound_roles:
            # 绑定的角色都属于已关闭的游戏：关闭的渠道不该算失败。
            logger.info("塔吉多已关闭全部已绑定游戏的签到")
            return [
                {
                    "account": f"{account}/应用内游戏",
                    "game": "应用内游戏",
                    "platform": "塔吉多",
                    "status": "跳过",
                    "reward": "",
                    "reason": "已关闭全部已绑定游戏的签到",
                }
            ]
    if not roles:
        if lookup_complete:
            # 查询全部成功却没有可签角色：未绑定，或绑定的游戏已关闭。
            logger.info("塔吉多没有可签到的应用内游戏角色，跳过")
            return [
                {
                    "account": f"{account}/应用内游戏",
                    "game": "应用内游戏",
                    "platform": "塔吉多",
                    "status": "跳过",
                    "reward": "",
                    "reason": "没有可签到的角色（未绑定或该游戏已关闭）",
                }
            ]
        logger.warning("塔吉多游戏角色接口未完成，应用内游戏日常任务跳过")
        return [
            {
                "account": f"{account}/应用内游戏",
                "game": "应用内游戏",
                "platform": "塔吉多",
                "status": "失败",
                "reward": "",
                "reason": "游戏角色接口获取失败，无法确认应用内游戏日常任务",
            }
        ]

    async def sign_role(
        role: dict[str, str], client: httpx.AsyncClient
    ) -> dict[str, str]:
        game_id = role["gameId"]
        role_id = role["roleId"]
        game_name = _taygedo_game_name(game_id, role.get("gameName"))
        # 角色卡是本次结果的权威名称，不能继续沿用旧凭据中的异环别名。
        role_account = _taygedo_role_account(role)
        try:
            state_result, rewards_result = await asyncio.gather(
                _get_game_sign_state(
                    access_token,
                    game_id,
                    client=client,
                    proxy=proxy,
                ),
                _get_game_sign_rewards(
                    access_token,
                    game_id,
                    client=client,
                    proxy=proxy,
                ),
                return_exceptions=True,
            )
            if isinstance(state_result, BaseException):
                raise state_result
            if not isinstance(state_result, dict):
                raise ValueError("塔吉多游戏日常任务状态格式无效")
            state = state_result
            if isinstance(rewards_result, BaseException):
                if isinstance(rewards_result, asyncio.CancelledError):
                    raise rewards_result
                _log_taygedo_exception(
                    "塔吉多游戏日常任务奖励查询失败",
                    rewards_result,
                )
                reward_data: dict[str, object] = {}
            elif isinstance(rewards_result, dict):
                reward_data = rewards_result
            else:
                reward_data = {}

            days = _to_optional_int(state.get("days"))
            if _is_game_signed(state):
                status = "已签到"
                reward_day_index = days - 1 if days is not None else 0
            else:
                status = await _submit_game_sign(
                    access_token,
                    game_id,
                    role_id,
                    client=client,
                    proxy=proxy,
                )
                reward_day_index = days if days is not None else 0
            return {
                "account": role_account,
                "game": game_name,
                "platform": "塔吉多",
                "status": status,
                "_roleKey": _taygedo_role_identity(role),
                "reward": _format_taygedo_rewards(
                    reward_data,
                    reward_day_index,
                ),
                "reason": "",
            }
        except Exception as exc:
            reason = _log_taygedo_exception("塔吉多应用内游戏日常任务异常", exc)
            return {
                "account": role_account,
                "game": game_name,
                "platform": "塔吉多",
                "status": "失败",
                "_roleKey": _taygedo_role_identity(role),
                "reward": "",
                "reason": reason,
            }

    async with create_community_client(proxy=proxy) as client:
        results = list(
            await asyncio.gather(*(sign_role(role, client) for role in roles))
        )

    if not lookup_complete:
        results.append(
            {
                "account": f"{account}/应用内游戏",
                "game": "应用内游戏",
                "platform": "塔吉多",
                "status": "失败",
                "reward": "",
                "reason": "部分游戏角色接口获取失败，无法确认全部应用内游戏日常任务",
            }
        )
    return results


async def _get_taygedo_game_roles_with_status(
    access_token: str,
    uid: str,
    device_id: str,
    *,
    proxy: str | None,
    game_ids: tuple[str, ...] | None = None,
) -> tuple[list[dict[str, str]], bool]:
    """读取带游戏归属的角色卡，旧接口仅作为兼容回退。

    ``game_ids`` 给定时只查这些游戏：账号关掉的游戏不该再发角色请求，更不该把
    它的查询失败算进「角色接口是否查全」。
    """

    queried_game_ids = TAYGEDO_GAME_IDS if game_ids is None else game_ids
    async with create_community_client(proxy=proxy) as client:
        # 角色卡响应带有明确 gameId，是区分幻塔和异环的唯一可靠来源。
        try:
            response = await client.get(
                GAME_RECORD_CARDS_URL,
                params={"uid": uid},
                headers=_native_headers(
                    access_token,
                    uid,
                    device_id,
                ),
                timeout=30.0,
            )
            data = _read_json(response, "塔吉多游戏角色卡")
            raw_cards = data.get("data")
            if not _is_code(data.get("code"), 0):
                error = _api_error("塔吉多游戏角色卡", response, data)
                if _taygedo_reason_is_auth_failure(str(error)):
                    raise error
                raise ValueError("角色卡响应格式无效")
            if not _is_game_record_cards_payload(raw_cards):
                raise ValueError("角色卡响应格式无效")
            roles = [
                role
                for raw_role in _extract_role_records(raw_cards)
                if (role := _normalise_game_role(raw_role))
                and (game_ids is None or str(role.get("gameId") or "") in game_ids)
            ]
            covered_game_ids = {
                str(role.get("gameId") or "")
                for role in roles
                if str(role.get("gameId") or "") in queried_game_ids
            }
            missing_game_ids = tuple(
                game_id
                for game_id in queried_game_ids
                if game_id not in covered_game_ids
            )
            if not missing_game_ids:
                return _deduplicate_game_roles(roles), True
            # 主角色卡只覆盖部分游戏时，只为缺失的游戏回查旧接口，再把
            # 两边角色合并去重；不能因为任一游戏有有效角色就提前结束。
            legacy_roles, legacy_complete = await _query_taygedo_legacy_roles(
                client,
                access_token,
                uid,
                device_id,
                missing_game_ids,
                proxy=proxy,
            )
            return (
                _deduplicate_game_roles([*roles, *legacy_roles]),
                legacy_complete,
            )
        except Exception as exc:
            # 角色卡的明确鉴权失败不能被静默降级，否则社区签到成功时不会触发恢复。
            if _taygedo_reason_is_auth_failure(str(exc)):
                raise
            logger.debug(f"获取塔吉多游戏角色卡跳过: {type(exc).__name__}")

        return await _query_taygedo_legacy_roles(
            client,
            access_token,
            uid,
            device_id,
            queried_game_ids,
            proxy=proxy,
        )


async def _query_taygedo_legacy_roles(
    client: httpx.AsyncClient,
    access_token: str,
    uid: str,
    device_id: str,
    game_ids: tuple[str, ...],
    *,
    proxy: str | None,
) -> tuple[list[dict[str, str]], bool]:
    """按指定游戏查询旧角色接口；只把未查全的游戏标成失败。"""

    del proxy  # 客户端已经由调用方按代理创建，保留参数方便未来重试。
    roles: list[dict[str, str]] = []
    failed_game_ids: set[str] = set()

    async def load_roles(
        game_id: str,
    ) -> tuple[list[dict[str, str]], bool]:
        try:
            response = await client.get(
                GAME_ROLES_URL,
                params={"gameId": game_id},
                headers=_native_headers(
                    access_token,
                    uid,
                    device_id,
                    app_version=APP_VERSION,
                ),
                timeout=30.0,
            )
            data = _read_json(response, f"塔吉多角色({game_id})")
            if not _is_code(data.get("code"), 0):
                error = _api_error(f"塔吉多角色({game_id})", response, data)
                if _taygedo_reason_is_auth_failure(str(error)):
                    raise error
                return [], False
            # getGameRoles 的响应只返回 roleId/roleName，游戏归属由本次查询参数决定。
            roles = [
                role
                for raw_role in _extract_role_records(data.get("data"))
                if (
                    role := _normalise_game_role(
                        raw_role,
                        expected_game_id=game_id,
                    )
                )
            ]
            return roles, True
        except Exception as exc:
            # 保留明确的鉴权失败给上层的一次受控 refresh；普通单游戏失败继续部分回退。
            if _taygedo_reason_is_auth_failure(str(exc)):
                raise
            logger.debug(f"获取塔吉多游戏角色 {game_id} 跳过: {type(exc).__name__}")
            return [], False

    # 旧接口按请求参数返回角色；最终按游戏 ID 和角色 ID 去重，避免重复映射。
    role_batches = await asyncio.gather(*(load_roles(game_id) for game_id in game_ids))
    for game_id, (batch, query_ok) in zip(game_ids, role_batches):
        roles.extend(batch)
        if not query_ok:
            failed_game_ids.add(game_id)

    return _deduplicate_game_roles(roles), not failed_game_ids


def _is_game_record_cards_payload(value: object) -> bool:
    """判断角色卡响应是否是可解析的列表或包装对象。"""

    if isinstance(value, list):
        return True
    if not isinstance(value, dict):
        return False
    return any(
        key in value
        for key in (
            "gameId",
            "game_id",
            "gameID",
            "gameName",
            "bindRoleInfo",
            "roles",
            "cards",
            "list",
            "roleList",
            "data",
        )
    )


def _extract_role_records(
    value: object, fallback_game_id: str = ""
) -> list[dict[str, object]]:
    """兼容角色卡、roles、cards、list 和 bindRoleInfo 的返回结构。"""

    if isinstance(value, list):
        records: list[dict[str, object]] = []
        for item in value:
            records.extend(_extract_role_records(item, fallback_game_id))
        return records
    if not isinstance(value, dict):
        return []

    game_id = str(
        value.get("gameId")
        or value.get("game_id")
        or value.get("gameID")
        or fallback_game_id
    ).strip()
    records: list[dict[str, object]] = []
    bind_role = value.get("bindRoleInfo")
    if isinstance(bind_role, str):
        try:
            bind_role = json.loads(bind_role)
        except json.JSONDecodeError:
            bind_role = None
    if bind_role not in (None, ""):
        bind_records = _extract_role_records(bind_role, game_id)
        if game_id:
            # 角色卡的 gameId 是游戏归属的权威字段，不能被嵌套旧字段覆盖。
            for record in bind_records:
                record["gameId"] = game_id
        if value.get("gameName"):
            for record in bind_records:
                record.setdefault("gameName", value["gameName"])
        records.extend(bind_records)
    if any(value.get(key) not in (None, "") for key in ("roleId", "role_id", "roleID")):
        records.append({**value, "gameId": game_id})

    for key in ("roles", "cards", "list", "roleList", "data"):
        if key in value:
            child_records = _extract_role_records(value[key], game_id)
            if game_id:
                for record in child_records:
                    record["gameId"] = game_id
            records.extend(child_records)
    for key in ("roleInfo", "role"):
        if key in value:
            child_records = _extract_role_records(value[key], game_id)
            if game_id:
                for record in child_records:
                    record["gameId"] = game_id
            records.extend(child_records)
    return records


def _normalise_game_role(
    raw_role: Mapping[str, object],
    fallback_game_id: str = "",
    *,
    expected_game_id: str | None = None,
    require_reported_game_id: bool = False,
) -> dict[str, str] | None:
    reported_game_id = str(
        raw_role.get("gameId")
        or raw_role.get("game_id")
        or raw_role.get("gameID")
        or ""
    ).strip()
    if expected_game_id and reported_game_id and reported_game_id != expected_game_id:
        return None
    if require_reported_game_id and not reported_game_id:
        return None
    game_id = str(expected_game_id or reported_game_id or fallback_game_id).strip()
    role_id = str(
        raw_role.get("roleId")
        or raw_role.get("role_id")
        or raw_role.get("roleID")
        or ""
    ).strip()
    if game_id not in TAYGEDO_GAME_IDS or not role_id:
        return None
    role_name = next(
        (
            str(raw_role.get(key)).strip()
            for key in ("roleName", "role_name", "nickname", "characterName", "name")
            if raw_role.get(key) not in (None, "")
        ),
        "",
    )
    return {
        "gameId": game_id,
        # 角色卡的 gameName 是已确认响应中的展示来源；缺失时才使用安全回退。
        "gameName": _taygedo_game_name(game_id, raw_role.get("gameName")),
        "roleId": role_id,
        "roleName": role_name,
    }


def _taygedo_game_name(game_id: str, reported_name: object = "") -> str:
    """按已确认游戏 ID 返回稳定名称，未知 ID 才采用服务端名称。"""

    known_name = TAYGEDO_GAME_NAMES.get(game_id)
    if known_name:
        return known_name
    name = str(reported_name or "").strip()
    return name or f"游戏({game_id})"


def _deduplicate_game_roles(roles: list[dict[str, str]]) -> list[dict[str, str]]:
    # 只在同一 gameId 内去重；不同游戏即使角色 ID 相同也必须分别展示。
    seen: set[tuple[str, str]] = set()
    unique: list[dict[str, str]] = []
    for role in roles:
        game_id = role.get("gameId", "")
        role_id = role.get("roleId", "")
        key = (game_id, role_id)
        if not role_id or key in seen:
            continue
        seen.add(key)
        unique.append(role)
    return unique


def _reward_records(value: object) -> list[Mapping[str, object]]:
    """读取塔吉多奖励接口已确认的列表字段。"""

    if isinstance(value, Mapping):
        nested = value.get("data")
        if nested is not value:
            records = _reward_records(nested)
            if records:
                return records
        for key in ("rewards", "rewardList", "list", "items"):
            entries = value.get(key)
            if isinstance(entries, list):
                return [entry for entry in entries if isinstance(entry, Mapping)]
        return []
    if isinstance(value, list):
        return [entry for entry in value if isinstance(entry, Mapping)]
    return []


def _format_taygedo_rewards(payload: Mapping[str, object], day_index: int) -> str:
    """按签到日格式化塔吉多应用内游戏奖励。"""

    rewards = _reward_records(payload)
    if not rewards:
        return ""

    day = max(1, day_index + 1)
    dated = [
        reward
        for reward in rewards
        if any(
            _to_optional_int(reward.get(key)) == day
            for key in ("day", "days", "signDay")
        )
    ]
    has_date_fields = any(
        any(key in reward for key in ("day", "days", "signDay")) for reward in rewards
    )
    if has_date_fields:
        # 带日期字段的表按日期精确取；当天没有就返回空，不能按位置借别的日期。
        selected = dated
    else:
        # 只有完全不带日期字段的旧列表才允许按位置取一天，越界返回空。
        selected = [rewards[day - 1]] if 1 <= day <= len(rewards) else []
    parts: list[str] = []
    for reward in selected:
        name = next(
            (
                str(reward.get(key)).strip()
                for key in ("name", "rewardName", "goodsName", "itemName")
                if reward.get(key) not in (None, "")
            ),
            "",
        )
        if not name:
            continue
        raw_count = next(
            (
                reward.get(key)
                for key in ("num", "count", "quantity")
                if reward.get(key) not in (None, "")
            ),
            None,
        )
        count = None if isinstance(raw_count, bool) else _to_optional_int(raw_count)
        count_text = str(count if count is not None else 1)
        parts.append(name if count_text == "1" else f"{name}×{count_text}")
    return "、".join(parts)


def _format_community_reward(value: object) -> str:
    """格式化塔吉多社区签到返回的已确认奖励字段。"""

    if isinstance(value, Mapping) and isinstance(value.get("data"), Mapping):
        value = value["data"]
    if not isinstance(value, Mapping):
        return ""

    parts: list[str] = []
    for key, label in (("exp", "经验"), ("goldCoin", "金币")):
        raw_value = value.get(key)
        if isinstance(raw_value, bool) or raw_value in (None, ""):
            continue
        if isinstance(raw_value, (int, float, str)):
            parts.append(f"{label}{str(raw_value).strip()}")
    return "、".join(parts)


async def _get_game_sign_state(
    access_token: str,
    game_id: str,
    *,
    client: httpx.AsyncClient | None = None,
    proxy: str | None,
) -> dict[str, object]:
    if client is None:
        async with create_community_client(proxy=proxy) as owned_client:
            return await _get_game_sign_state(
                access_token,
                game_id,
                client=owned_client,
                proxy=proxy,
            )

    response = await client.get(
        GAME_SIGNIN_STATE_URL,
        params={"gameId": game_id},
        headers=_h5_headers(access_token),
        timeout=30.0,
    )
    data = _read_json(response, f"塔吉多游戏日常任务状态({game_id})")
    if not _is_code(data.get("code"), 0) or not isinstance(data.get("data"), dict):
        raise _api_error(f"塔吉多游戏日常任务状态({game_id})", response, data)
    return data["data"]


async def _get_game_sign_rewards(
    access_token: str,
    game_id: str,
    *,
    client: httpx.AsyncClient | None = None,
    proxy: str | None,
) -> dict[str, object]:
    """读取塔吉多应用内游戏签到奖励表。"""

    if client is None:
        async with create_community_client(proxy=proxy) as owned_client:
            return await _get_game_sign_rewards(
                access_token,
                game_id,
                client=owned_client,
                proxy=proxy,
            )

    response = await client.get(
        GAME_SIGNIN_REWARDS_URL,
        params={"gameId": game_id},
        headers=_h5_headers(access_token),
        timeout=30.0,
    )
    data = _read_json(response, f"塔吉多游戏日常任务奖励({game_id})")
    payload = data.get("data")
    if not _is_code(data.get("code"), 0) or not isinstance(payload, (dict, list)):
        raise _api_error(f"塔吉多游戏日常任务奖励({game_id})", response, data)
    # 已确认当前上游把整月奖励作为列表返回；统一包装为对象以复用解析层结构。
    if isinstance(payload, list):
        return {"items": payload}
    return payload


def _is_game_signed(state: Mapping[str, object]) -> bool:
    """读取不同版本接口返回的“今日已签到”字段。"""

    for key in (
        "todaySign",
        "todaySigned",
        "isSign",
        "isSigned",
        "signed",
        "alreadySigned",
    ):
        value = state.get(key)
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return value != 0
        if isinstance(value, str):
            text = value.strip().lower()
            if text in {"0", "false", "no", ""}:
                # 显式否定优先于其它版本字段的肯定值，不能继续看后面的键。
                return False
            if text in {"1", "true", "yes", "signed", "already"}:
                return True
    return False


async def _submit_game_sign(
    access_token: str,
    game_id: str,
    role_id: str,
    *,
    client: httpx.AsyncClient | None = None,
    proxy: str | None,
) -> str:
    if client is None:
        async with create_community_client(proxy=proxy) as owned_client:
            return await _submit_game_sign(
                access_token,
                game_id,
                role_id,
                client=owned_client,
                proxy=proxy,
            )

    response = await client.post(
        GAME_SIGNIN_URL,
        headers={
            **_h5_headers(access_token),
            "content-type": "application/x-www-form-urlencoded",
        },
        data={"gameId": game_id, "roleId": role_id},
        timeout=30.0,
    )
    data = _read_json(response, f"塔吉多游戏日常任务({game_id})")
    message = str(data.get("msg") or data.get("message") or "").strip()
    if _is_code(data.get("code"), 0):
        return "成功"
    if str(data.get("code")) == "5052" or _is_already_signed(message):
        return "已签到"
    raise _api_error(f"塔吉多游戏日常任务({game_id})", response, data)


def _native_headers(
    access_token: str,
    uid: str,
    device_id: str,
    *,
    app_version: str = TAYGEDO_NATIVE_APP_VERSION,
) -> dict[str, str]:
    headers = {
        "accept": "application/json, text/plain, */*",
        "authorization": access_token,
        "uid": uid,
        "deviceid": device_id,
        "appversion": app_version,
        "platform": "android",
        "user-agent": APP_USER_AGENT,
    }
    # 旧版角色列表不携带 DS；角色卡与社区打卡使用 1.2.5 原生签名。
    if app_version == TAYGEDO_NATIVE_APP_VERSION:
        headers["ds"] = _make_login_ds()
    return headers


def _h5_headers(access_token: str) -> dict[str, str]:
    return {
        "accept": "application/json",
        "authorization": access_token,
        "origin": "https://webstatic.tajiduo.com",
        "referer": "https://webstatic.tajiduo.com/",
        "user-agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 Tajiduo/1.2.2",
    }


async def get_cloud_duration(
    cloud_token: str,
    cloud_user_id: str,
    device_id: str,
    *,
    proxy: str | None = None,
) -> dict[str, int | None]:
    """查询云异环时长，不调用短信登录或领取接口。"""

    params = {
        "appId": CLOUD_APP_ID,
        "deviceId": device_id,
        "deviceType": "Pixel 8",
        "deviceName": "Pixel 8",
        "t": str(int(time.time())),
        "channelId": CLOUD_CHANNEL_ID,
        "deviceModel": "Pixel 8",
        "deviceSys": "14",
        "version": CLOUD_APP_VERSION,
        "sdkVersion": CLOUD_SDK_VERSION,
        "network": "wifi",
        "bid": CLOUD_BID,
        "provider": "0",
        "idfa": "",
        "userId": cloud_user_id,
        "token": cloud_token,
    }
    params["sign"] = _md5_join(params, CLOUD_APP_KEY)

    async with create_community_client(proxy=proxy) as client:
        response = await client.post(
            CLOUD_USER_INFO_URL,
            headers={
                "content-type": "application/x-www-form-urlencoded",
                "user-agent": "okhttp/3.12.1",
            },
            data=params,
            timeout=30.0,
        )
    data = _read_json(response, "云异环时长")
    if not _is_code(data.get("code"), 0) or not isinstance(data.get("result"), dict):
        raise _api_error("云异环时长", response, data)
    result = data["result"]
    return {
        "gave": _to_optional_int(result.get("perDayFirstLoginGiveDuration")),
        "remained": _to_optional_int(result.get("remainedDuration")),
    }


def _verify_cloud_duration(
    *,
    before: int | None,
    duration: Mapping[str, int | None],
) -> tuple[bool, bool, str]:
    """验证云异环每日首登时长，避免把用户消耗误判为签到成功。"""

    gave = duration.get("gave")
    remained = duration.get("remained")
    if gave is None or remained is None:
        return False, False, "服务端未返回完整时长，无法确认每日首登奖励"

    if gave <= 0:
        return False, True, "今日未检测到新增的每日首登时长"
    if before is None:
        # 首次运行没有历史快照时，服务端明确返回 gave > 0 已足以确认本次赠送。
        # 后续运行仍必须校验剩余时长的增长量，避免用户自行消耗被误判为成功。
        return (
            True,
            True,
            "",
        )

    delta = remained - before
    if delta > 0:
        # 服务端的 gave 表示本次首登奖励；剩余时长可能在查询前后被用户消耗，
        # 因此只要求快照确实增长，不再要求增量必须与奖励值严格相等。
        return True, True, ""
    if delta == 0:
        return False, True, "剩余时长未增加，无法确认每日首登奖励"
    return False, True, f"剩余时长减少 {abs(delta)} 分钟，未确认每日首登奖励"


async def _attach_role_name(
    credential: dict[str, object],
    *,
    proxy: str | None,
) -> dict[str, object]:
    access_token = str(credential.get("accessToken") or "").strip()
    uid = str(credential.get("uid") or "").strip()
    if not access_token or not uid:
        return credential

    device_id = str(credential.get("deviceId") or _stable_device_id(access_token))
    roles, lookup_complete = await _get_taygedo_game_roles_with_status(
        access_token,
        uid,
        device_id,
        proxy=proxy,
    )
    credential["_gameRoles"] = roles
    credential["_gameRolesComplete"] = lookup_complete
    # 角色查询失败或只返回部分结果时保留旧元数据，避免一次异常请求
    # 破坏下次调用仍可用的游戏映射。
    if not lookup_complete:
        return credential
    if not roles:
        if lookup_complete:
            credential.pop("gameId", None)
            credential.pop("roleName", None)
            credential.pop("roleIds", None)
        return credential
    first = next((role for role in roles if role.get("roleName")), roles[0])
    credential.pop("gameId", None)
    credential.pop("roleName", None)
    credential.pop("roleIds", None)
    credential["gameId"] = first["gameId"]
    if first.get("roleName"):
        credential["roleName"] = first["roleName"]
    if first.get("roleId"):
        credential["roleIds"] = [first["roleId"]]
    return credential


def _taygedo_community_ids_for_roles(
    roles: list[dict[str, str]] | None,
    *,
    enabled_games: frozenset[str] | None = None,
) -> tuple[str, ...]:
    """按已绑定游戏 ID 与账号开关过滤需要签到的塔吉多社区。"""

    if not roles:
        return ()
    game_ids = {
        str(role.get("gameId") or "")
        for role in roles
        if enabled_games is None or str(role.get("gameId") or "") in enabled_games
    }
    return tuple(
        community_id
        for community_id in TAYGEDO_COMMUNITY_IDS
        if TAYGEDO_COMMUNITY_GAME_IDS.get(community_id) in game_ids
    )


async def _community_sign(
    access_token: str,
    uid: str,
    device_id: str,
    *,
    community_ids: tuple[str, ...] = TAYGEDO_COMMUNITY_IDS,
    proxy: str | None,
) -> list[tuple[str, str, str, str]]:
    """并发执行塔吉多应用内签到（随已绑定游戏附带触发）。"""

    async with create_community_client(proxy=proxy) as client:

        async def sign_community(community_id: str) -> tuple[str, str, str, str]:
            community_name = TAYGEDO_COMMUNITY_NAMES.get(community_id, community_id)
            try:
                response = await client.post(
                    APP_SIGNIN_URL,
                    headers={
                        **_native_headers(
                            access_token,
                            uid,
                            device_id,
                            app_version=TAYGEDO_NATIVE_APP_VERSION,
                        ),
                        "content-type": "application/x-www-form-urlencoded",
                    },
                    data={"communityId": community_id},
                    timeout=30.0,
                )
                data = _read_json(response, f"{community_name}签到")
                message = str(data.get("msg") or data.get("message") or "").strip()
                reward = _format_community_reward(data.get("data"))
                if _is_code(data.get("code"), 0):
                    return community_name, "成功", "", reward
                if _is_already_signed(message):
                    return community_name, "已签到", "", reward
                return (
                    community_name,
                    "失败",
                    message or f"HTTP {response.status_code}",
                    "",
                )
            except Exception as exc:
                reason = _log_taygedo_exception(
                    f"{community_name}签到异常",
                    exc,
                )
                return community_name, "失败", reason, ""

        return list(
            await asyncio.gather(
                *(sign_community(community_id) for community_id in community_ids)
            )
        )


def _read_json(response: httpx.Response, endpoint: str) -> dict[str, object]:
    try:
        data = response.json()
    except (ValueError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"{endpoint}返回了无效 JSON（HTTP {response.status_code}）"
        ) from exc
    if not isinstance(data, dict):
        raise ValueError(f"{endpoint}返回格式无效（HTTP {response.status_code}）")
    return data


def _api_error(
    endpoint: str, response: httpx.Response, data: Mapping[str, object]
) -> ValueError:
    message = str(data.get("msg") or data.get("message") or "请求失败").strip()
    code = data.get("code", "unknown")
    return ValueError(
        f"{endpoint}失败（HTTP {response.status_code}，code={code}）：{message}"
    )


def _is_already_signed(message: str) -> bool:
    """只认完整、无歧义的已签到肯定模板；不做无边界子串匹配。

    业务码 0/5052 已由调用方按协议单独处理；这里只给文案兜底，宁可把
    不确定文案当可重试失败，也不能把“无法确认是否已经完成签到”判成完成。
    """

    text = str(message or "").strip().rstrip("。.!！;；")
    return text in {
        "已签到",
        "已经签到",
        "已经签到过了",
        "您已经签到过了",
        "您今天已经签到过了",
        "您今日已经签到过了",
        "今日已签到",
        "今天已签到",
        "今日已经签到",
        "今天已经签到",
        "请勿重复签到",
        "无需重复签到",
        "今日已签到，请勿重复签到",
        "今天已签到，请勿重复签到",
        "已完成签到",
        "已经完成签到",
        "今日已完成签到",
        "今日已经完成签到",
        "今天已完成签到",
        "今天已经完成签到",
    }


def _format_duration(duration: Mapping[str, int | None]) -> str:
    parts = []
    gave = duration.get("gave")
    remained = duration.get("remained")
    if gave is not None and gave > 0:
        parts.append(f"每日首登{gave}分钟")
    if remained is not None:
        parts.append(f"剩余{remained}分钟")
    return ",".join(parts) or "时长查询成功"


def _to_int(value: object) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _to_optional_int(value: object) -> int | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _stable_device_id(seed: str) -> str:
    digest = hashlib.sha256(str(seed).encode("utf-8")).hexdigest().upper()
    return digest[:32]


def _md5_join(data: Mapping[str, str], secret: str) -> str:
    values = "".join(str(data[key]) for key in sorted(data))
    return hashlib.md5(f"{values}{secret}".encode("utf-8")).hexdigest()
