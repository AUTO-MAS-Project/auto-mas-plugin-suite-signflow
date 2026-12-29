"""Keep notifications, API messages and the existing workbench on one host locale."""

import json
from importlib.resources import files
from string import Formatter
from unittest.mock import AsyncMock

import pytest
from auto_mas_core.host.core import I18n
from auto_mas_core.notify import Notify
from signflow.api import NotesQueryOut, _empty_sign_message
from signflow.schedule import SignScheduler


def catalog(locale):
    path = files("signflow") / "i18n" / f"{locale}.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("locale", "default", "title", "summary", "status"),
    [
        ("zh-CN", "操作成功", "游戏社区签到", "共 1 条，失败 1 条", "失败"),
        ("en-US", "Done.", "Game community check-in", "Total: 1; failed: 1", "Failed"),
        (
            "ja-JP",
            "完了しました。",
            "ゲームコミュニティのチェックイン",
            "全 1 件、失敗 1 件",
            "失敗",
        ),
    ],
)
@pytest.mark.asyncio
async def test_api_and_dispatched_notification_use_current_locale(
    monkeypatch, locale, default, title, summary, status
):
    messages = catalog(locale)
    monkeypatch.setattr(
        I18n, "plugin_text", lambda name, key: messages[f"plugins.{name}.{key}"]
    )
    send = AsyncMock()
    monkeypatch.setattr(Notify, "send_global", send)

    # Codes, raw provider text and user data (including braces) are not rewritten.
    assert NotesQueryOut().model_dump() == {
        "code": 200,
        "status": "success",
        "message": default,
        "data": [],
    }
    reason = "原始 service error {0}"
    assert _empty_sign_message(object(), False).startswith(
        messages["plugins.signflow.api.notRun"].split("{reason}")[0]
    )
    rows = [
        {"platform": "External", "account": "原名", "status": "失败", "reason": reason}
    ]
    await SignScheduler(None)._notify(rows)
    send.assert_awaited_once()
    payload = send.await_args.args[0]
    assert payload.title == title
    assert payload.text.splitlines()[0] == summary
    assert "External · 原名 · " + status in payload.text
    assert reason in payload.text
    assert rows[0]["status"] == "失败"


def test_all_shipped_locales_use_same_message_parameters():
    def shape(data):
        return {
            key: sorted(
                field
                for _, field, _, _ in Formatter().parse(value)
                if field is not None
            )
            for key, value in data.items()
            if key.startswith(
                ("plugins.signflow.api.", "plugins.signflow.notification.")
            )
        }

    reference = shape(catalog("zh-CN"))
    assert reference
    for other in ("en-US", "ja-JP"):
        assert shape(catalog(other)) == reference
