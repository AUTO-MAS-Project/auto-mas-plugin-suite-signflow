#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2025-2026 AUTO-MAS Team

"""抽卡翻页失败时的部分结果保留。"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import httpx
from signflow_gacha import arknights as gacha_arknights


def test_second_page_timeout_keeps_first_page_records(monkeypatch) -> None:
    """第二页超时不能让第一页已成功解析的记录一起消失。"""

    monkeypatch.setattr(
        gacha_arknights,
        "_role_tokens",
        AsyncMock(return_value=("account-token", "role-token")),
    )
    monkeypatch.setattr(gacha_arknights, "_PAGE_INTERVAL", 0)
    history_calls = 0

    async def fake_api_data(client, url, **kwargs):
        nonlocal history_calls
        del client
        if url == gacha_arknights._HISTORY_URL:
            history_calls += 1
            if history_calls == 1:
                return {
                    "list": [
                        {
                            "gachaTs": "1700000000",
                            "seqId": "first-page",
                            "pos": 1,
                            "charId": "char_1",
                            "charName": "六星",
                            "rarity": 5,
                            "poolName": "测试池",
                        }
                    ],
                    "hasMore": True,
                }
            raise httpx.ReadTimeout("second page timeout")
        if url == gacha_arknights._CATEGORY_URL:
            return [{"id": "pool-1"}]
        return {}

    monkeypatch.setattr(gacha_arknights, "_api_data", fake_api_data)

    async def scenario():
        async with httpx.AsyncClient(
            cookies={"ak-user-center": "session"}, trust_env=False
        ) as client:
            return await gacha_arknights.fetch_arknights(
                client, "credential", "1001", max_pages=3
            )

    records, warnings = asyncio.run(scenario())

    assert [item.id for item in records] == ["first-page"]
    assert warnings == ["明日方舟卡池 pool-1 读取未完成"]
    assert history_calls == 2


def test_empty_page_with_has_more_keeps_partial_and_warns(monkeypatch) -> None:
    """空批次却声明 hasMore 是异常分页，不能变成无告警的空成功。"""

    monkeypatch.setattr(
        gacha_arknights,
        "_role_tokens",
        AsyncMock(return_value=("account-token", "role-token")),
    )
    monkeypatch.setattr(gacha_arknights, "_PAGE_INTERVAL", 0)
    history_calls = 0

    async def fake_api_data(client, url, **kwargs):
        nonlocal history_calls
        del client
        if url == gacha_arknights._HISTORY_URL:
            history_calls += 1
            if history_calls == 1:
                return {
                    "list": [
                        {
                            "gachaTs": "1700000000",
                            "seqId": "first-page",
                            "pos": 1,
                            "charId": "char_1",
                            "charName": "六星",
                            "rarity": 5,
                            "poolName": "测试池",
                        }
                    ],
                    "hasMore": True,
                }
            return {"list": [], "hasMore": True}
        if url == gacha_arknights._CATEGORY_URL:
            return [{"id": "pool-1"}]
        return {}

    monkeypatch.setattr(gacha_arknights, "_api_data", fake_api_data)

    async def scenario():
        async with httpx.AsyncClient(
            cookies={"ak-user-center": "session"}, trust_env=False
        ) as client:
            return await gacha_arknights.fetch_arknights(
                client, "credential", "1001", max_pages=3
            )

    records, warnings = asyncio.run(scenario())

    assert [item.id for item in records] == ["first-page"]
    assert warnings == ["明日方舟卡池 pool-1 读取未完成"]
    assert history_calls == 2
