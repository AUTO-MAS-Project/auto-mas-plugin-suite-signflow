#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2024-2025 DLmaster361
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as
#   published by the Free Software Foundation, either version 3 of
#   the License, or (at your option) any later version.

#   SignFlow is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty
#   of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
#   GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with SignFlow. If not, see <https://www.gnu.org/licenses/>.

#   Contact: DLmaster_361@163.com

"""附属插件可通过社区服务使用的平台操作清单。"""

from types import SimpleNamespace

from .accounts import CredentialConflict
from .http import create_community_client
from .protocols import cloud_genshin, kuro, miyoushe, miyoushe_qr, skland, taygedo


def platform_capabilities() -> SimpleNamespace:
    """每次向服务调用者提供独立的操作集合，不传递模块引用。"""
    return SimpleNamespace(
        create_community_client=create_community_client,
        credential_conflict=CredentialConflict,
        cloud_genshin=SimpleNamespace(
            validate_cloud_genshin_token=cloud_genshin.validate_cloud_genshin_token,
        ),
        kuro=SimpleNamespace(
            BBS_HEADERS=kuro.BBS_HEADERS,
            kuro_request_headers=kuro._kuro_request_headers,
            create_community_client=kuro.create_community_client,
            validate_kuro_credential=kuro.validate_kuro_credential,
        ),
        miyoushe=SimpleNamespace(
            BASE_HEADERS=miyoushe.BASE_HEADERS,
            ROLES_URL=miyoushe.ROLES_URL,
            SALT_DATA=miyoushe.SALT_DATA,
            derive_miyoushe_cookie_token=miyoushe.derive_miyoushe_cookie_token,
            merge_miyoushe_cookie_update=miyoushe.merge_miyoushe_cookie_update,
            prepare_miyoushe_session=miyoushe.prepare_miyoushe_session,
            validate_miyoushe_cookie=miyoushe.validate_miyoushe_cookie,
        ),
        miyoushe_qr=SimpleNamespace(
            check_qr_status=miyoushe_qr.check_qr_status,
            create_qr_login=miyoushe_qr.create_qr_login,
        ),
        skland=SimpleNamespace(
            SKLAND_BINDING_URL=skland.SKLAND_BINDING_URL,
            SklandAuthenticationError=skland.SklandAuthenticationError,
            build_skland_signed_headers=skland.build_skland_signed_headers,
            check_skland_qr_status=skland.check_skland_qr_status,
            create_skland_qr_login=skland.create_skland_qr_login,
            finalize_skland_qr_login=skland.finalize_skland_qr_login,
            get_cached_device_id=skland.get_cached_device_id,
            parse_skland_credential=skland.parse_skland_credential,
            prepare_skland_session_credential=skland.prepare_skland_session_credential,
            refresh_skland_session_credential=skland.refresh_skland_session_credential,
            serialize_skland_credential=skland.serialize_skland_credential,
            validate_skland_credential=skland.validate_skland_credential,
        ),
        taygedo=SimpleNamespace(
            login_taygedo_with_password=taygedo.login_taygedo_with_password,
            refresh_taygedo_credential=taygedo.refresh_taygedo_credential,
            serialize_taygedo_credential=taygedo.serialize_taygedo_credential,
            validate_taygedo_credential=taygedo.validate_taygedo_credential,
        ),
    )
