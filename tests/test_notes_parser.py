#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as
#   published by the Free Software Foundation, either version 3 of the
#   License, or (at your option) any later version.

"""便笺解析：招募完成态、制造站口径与数值解析健壮性。"""

from __future__ import annotations

from signflow_notes import parser
from signflow_notes.parser import parse_activity_snapshot


def _parse(payload: dict[str, object]):
    return parse_activity_snapshot(
        payload,
        account_uid="uid-1",
        account_name="主号",
        platform="森空岛",
        game="明日方舟",
        role={"name": "博士", "uid": "123"},
    )


def _resource(snapshot, name: str):
    return next(item for item in snapshot.resources if item["name"] == name)


def test_missing_recruit_state_future_finish_is_not_completed() -> None:
    snapshot = _parse(
        {
            "currentTs": 1000,
            "recruit": [{"finishTs": 1600}],
        }
    )

    recruit = _resource(snapshot, "公开招募")
    assert recruit["current"] == 0
    assert recruit["target"] == 1
    assert recruit["status"] != "招募已全部完成"
    assert "全部完成" not in recruit["status"]


def test_incomplete_recruit_without_finish_time_degrades_to_in_progress() -> None:
    snapshot = _parse(
        {
            "currentTs": 1000,
            "recruit": [
                {"state": 2, "finishTs": 1600},
                {"state": 2},
            ],
        }
    )

    recruit = _resource(snapshot, "公开招募")
    assert (recruit["current"], recruit["target"]) == (0, 2)
    assert recruit["status"] == "招募进行中"


def test_explicit_idle_state_still_counts_completed() -> None:
    snapshot = _parse(
        {
            "currentTs": 1000,
            "recruit": [{"state": 1, "finishTs": -1}],
        }
    )

    recruit = _resource(snapshot, "公开招募")
    assert (recruit["current"], recruit["target"]) == (1, 1)
    assert recruit["status"] == "招募已全部完成"


def test_non_object_recruit_slot_is_kept_as_unknown_in_denominator() -> None:
    snapshot = _parse(
        {
            "currentTs": 1000,
            "recruit": [{"state": 1}, None],
        }
    )

    recruit = _resource(snapshot, "公开招募")
    assert (recruit["current"], recruit["target"]) == (1, 2)
    assert recruit["status"] != "招募已全部完成"


def test_manufacture_invalid_formula_not_counted_and_not_declared_full() -> None:
    snapshot = _parse(
        {
            "currentTs": 1000,
            "building": {
                "manufactures": [
                    {
                        "formulaId": "valid",
                        "complete": 0,
                        "capacity": 10,
                        "weight": 1,
                    },
                    {
                        "formulaId": "missing",
                        "complete": 10,
                        "capacity": 10,
                        "weight": 1,
                    },
                ]
            },
            "manufactureFormulaInfoMap": {"valid": {"weight": 1}},
        }
    )

    manufacture = _resource(snapshot, "制造进度")
    assert (manufacture["current"], manufacture["target"]) == (0, 10)
    assert manufacture["status"] != "已满"
    missing = _resource(snapshot, "制造站数据")
    assert "1 个制造站缺少配方或进度信息" in missing["status"]


def test_manufacture_zero_station_capacity_cannot_offset_other_station() -> None:
    """单站容量//权重为零时整站排除，不能拿它的完成量抵消另一站缺口。"""

    snapshot = _parse(
        {
            "currentTs": 1000,
            "building": {
                "manufactures": [
                    {
                        "formulaId": "f1",
                        "complete": 0,
                        "capacity": 10,
                        "weight": 1,
                    },
                    {
                        "formulaId": "f2",
                        "complete": 10,
                        "capacity": 1,
                        "weight": 2,
                    },
                ]
            },
            "manufactureFormulaInfoMap": {
                "f1": {"weight": 1},
                "f2": {"weight": 2},
            },
        }
    )

    manufacture = _resource(snapshot, "制造进度")
    assert (manufacture["current"], manufacture["target"]) == (0, 10)
    assert manufacture["status"] != "已满"
    assert "1 个制造站缺少配方或进度信息" in _resource(snapshot, "制造站数据")["status"]


def _parse_genshin(root_extra: dict[str, object]):
    payload = {
        "data": {
            "daily_task": {
                "finished_task_num": 0,
                "total_task_num": 0,
                "is_extra_task_reward_received": False,
            },
            **root_extra,
        }
    }
    return parse_activity_snapshot(
        payload,
        account_uid="uid-1",
        account_name="主号",
        platform="米游社",
        game="原神",
        role={"name": "旅人", "uid": "1"},
    )


def _genshin_daily(snapshot):
    return next(item for item in snapshot.tasks if item["name"] == "每日委托")


def test_zero_daily_commissions_are_not_pending_reward() -> None:
    """0/0 且未领取时不得显示「奖励待领取」，保持进行中。"""

    snapshot = _parse_genshin({})

    daily = _genshin_daily(snapshot)
    assert (daily["completed"], daily["target"]) == (0, 0)
    assert daily["status"] == "进行中"


def test_completed_daily_commissions_still_offer_pending_reward() -> None:
    """完成后未领取仍提示待领取；已领取保持已领取。"""

    payload = {
        "data": {
            "daily_task": {
                "finished_task_num": 3,
                "total_task_num": 3,
                "is_extra_task_reward_received": False,
            }
        }
    }
    snapshot = parse_activity_snapshot(
        payload,
        account_uid="uid-1",
        account_name="主号",
        platform="米游社",
        game="原神",
    )
    assert _genshin_daily(snapshot)["status"] == "奖励待领取"

    payload["data"]["daily_task"]["is_extra_task_reward_received"] = True
    snapshot = parse_activity_snapshot(
        payload,
        account_uid="uid-1",
        account_name="主号",
        platform="米游社",
        game="原神",
    )
    assert _genshin_daily(snapshot)["status"] == "奖励已领取"


def test_overflow_numeric_string_degrades_instead_of_failing_snapshot() -> None:
    """单个溢出数字字符串只让对应项缺失，不能让整张便笺失败。"""

    assert parser._as_int("1e309") is None
    snapshot = _parse_genshin(
        {
            "remain_resin_discount_num": "1e309",
            "resin_discount_num_limit": 3,
        }
    )

    assert snapshot.status == "success"
    assert _genshin_daily(snapshot)["status"] == "进行中"
    assert not any(item["name"] == "周本减半次数" for item in snapshot.tasks)
