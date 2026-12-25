"""Fetch checks a blocking archive before any official request; recovery remains on merge."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from auto_mas_core import Plugin
from signflow_gacha import arknights
from signflow_gacha.gacha import GachaFacade
from signflow_gacha.models import GachaRecord
from signflow_gacha.store import GachaStore


class _Community:
    def __init__(self):
        self.requests = []
        self.empty = False
        self.pause_uid = None
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.capabilities = SimpleNamespace(
            skland=SimpleNamespace(
                parse_skland_credential=lambda _: {"oauthToken": "synthetic-oauth"}
            ),
            create_community_client=self._client,
        )

    def account(self, account_uid):
        return SimpleNamespace(tokens={"SklandToken": "synthetic-token"})

    def token_field(self, platform):
        return "SklandToken"

    def proxy(self):
        return None

    def _client(self, proxy):
        assert proxy is None
        return httpx.AsyncClient(
            transport=httpx.MockTransport(self._request), trust_env=False
        )

    async def _request(self, request):
        url = str(request.url.copy_with(query=None))
        self.requests.append(url)
        if url in (arknights._GRANT_URL, arknights._ROLE_TOKEN_URL):
            return httpx.Response(200, json={"status": 0, "data": {"token": "fixture"}})
        if url == arknights._ROLE_LOGIN_URL:
            return httpx.Response(
                200,
                json={"code": 0},
                headers={"set-cookie": "ak-user-center=fixture; Path=/"},
            )
        if url == arknights._CATEGORY_URL:
            return httpx.Response(200, json={"code": 0, "data": [{"id": "1"}]})
        assert url == arknights._HISTORY_URL
        uid = request.url.params["uid"]
        cursor = request.url.params.get("gachaTs")
        if uid == self.pause_uid and not cursor:
            self.started.set()
            await self.release.wait()
        if self.empty:
            page = {"list": [], "hasMore": False}
        else:
            timestamp = 1_767_240_000 if not cursor else 1_767_230_000
            page = {
                "list": [
                    {
                        "gachaTs": timestamp,
                        "pos": 1,
                        "seqId": "first" if not cursor else "second",
                        "charName": "fixture",
                        "rarity": 3,
                    }
                ],
                "hasMore": not cursor,
            }
        return httpx.Response(200, json={"code": 0, "data": page})


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    community = _Community()
    registry = SimpleNamespace(require=lambda name: lambda: community)
    monkeypatch.setattr(Plugin, "services", registry, raising=False)
    path = tmp_path / "gacha.json"
    facade = GachaFacade(GachaStore(path))
    backup_calls = []
    original = GachaStore._backup

    def backup(store):
        backup_calls.append(store.path)
        return original(store)

    monkeypatch.setattr(GachaStore, "_backup", backup)
    return facade, community, path, backup_calls


def _fetch(facade):
    return asyncio.run(
        facade.fetch("arknights", account_uid="fixture", player_uid="1001")
    )


def _old_record():
    return GachaRecord(
        game="arknights",
        playerUid="1001",
        id="previous",
        poolType="1",
        name="fixture",
        rarity=4,
        time="2026-01-01 12:00:00",
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"version": 1, "records": {"old": "preserve-marker"}},
        {"version": 1, "records": None},
        {"version": 1, "old": "preserve-marker"},
        {},
    ],
)
def test_blocking_records_shape_stops_before_official_http(fixture, payload):
    facade, community, path, backups = fixture
    path.write_text(json.dumps(payload), encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(ValueError) as error:
        _fetch(facade)
    assert path.read_bytes() == before
    assert community.requests == []
    assert "data/signflow/gacha.json" in str(error.value)
    assert backups == []


@pytest.mark.parametrize("initial", ["missing", "empty", "valid", "damaged-entry"])
def test_nonblocking_archives_still_merge_and_preserve_existing(fixture, initial):
    facade, community, path, backups = fixture
    if initial != "missing":
        records = [] if initial == "empty" else [_old_record().model_dump()]
        if initial == "damaged-entry":
            records.append({"invalid": "previous unrecognized entry"})
        path.write_text(
            json.dumps({"version": 1, "records": records}), encoding="utf-8"
        )
    assert _fetch(facade) == (2, 2, [])
    assert len(community.requests) == 6
    old_count = int(initial in ("valid", "damaged-entry"))
    assert facade.query("arknights")["total"] == 2 + old_count
    assert len(backups) == int(initial == "damaged-entry")


@pytest.mark.parametrize("original", [b"{ invalid json", b"null", b"[]"])
def test_syntax_error_keeps_one_backup_when_records_are_merged(fixture, original):
    facade, community, path, backups = fixture
    path.write_bytes(original)
    assert _fetch(facade) == (2, 2, [])
    assert len(community.requests) == 6
    assert len(backups) == 1
    archived = list(path.parent.glob("gacha.json.broken-*"))
    assert len(archived) == 1
    assert archived[0].read_bytes() == original
    assert facade.query("arknights")["total"] == 2


@pytest.mark.parametrize("original", [b"{ invalid json", b"null", b"[]"])
def test_syntax_error_without_new_records_does_not_backup_or_write(fixture, original):
    facade, community, path, backups = fixture
    path.write_bytes(original)
    community.empty = True
    assert _fetch(facade) == (0, 0, [])
    assert len(community.requests) == 5
    assert backups == []
    assert path.read_bytes() == original


def test_unsupported_new_version_preserves_existing_backup_and_no_requests(fixture):
    facade, community, path, backups = fixture
    original = b'{"version":99,"records":[]}'
    path.write_bytes(original)
    with pytest.raises(ValueError):
        _fetch(facade)
    assert path.read_bytes() == original
    assert len(backups) == 1
    assert [p.read_bytes() for p in path.parent.glob("gacha.json.broken-*")] == [
        original
    ]
    assert community.requests == []


def test_other_account_merge_during_fetch_is_not_overwritten(fixture):
    facade, community, path, backups = fixture

    async def run():
        community.pause_uid = "1001"
        first = asyncio.create_task(
            facade.fetch("arknights", account_uid="a", player_uid="1001")
        )
        await asyncio.wait_for(community.started.wait(), timeout=5)
        second = await facade.fetch("arknights", account_uid="b", player_uid="1002")
        community.release.set()
        assert await first == (2, 2, [])
        assert second == (2, 2, [])

    asyncio.run(run())
    result = facade.query("arknights")
    assert result["total"] == 4
    assert set(result["players"]) == {"1001", "1002"}
    assert backups == []


def test_missing_account_keeps_credential_error_precedence(fixture):
    facade, community, path, backups = fixture
    community.account = lambda _: None
    original = b'{"version":1,"records":null}'
    path.write_bytes(original)
    with pytest.raises(ValueError) as expected:
        facade._credential("fixture")
    with pytest.raises(ValueError) as error:
        _fetch(facade)
    assert str(error.value) == str(expected.value)
    assert community.requests == []
    assert backups == []
    assert path.read_bytes() == original


def test_archive_changed_during_pagination_is_rechecked_before_merge(fixture):
    facade, community, path, backups = fixture
    path.write_bytes(b'{"version":1,"records":[]}')
    injected = b'{"version":1,"records":{"old":"preserve-marker"}}'

    async def run():
        community.pause_uid = "1001"
        task = asyncio.create_task(
            facade.fetch("arknights", account_uid="a", player_uid="1001")
        )
        await asyncio.wait_for(community.started.wait(), timeout=5)
        path.write_bytes(injected)
        community.release.set()
        with pytest.raises(ValueError, match="data/signflow/gacha.json"):
            await task

    asyncio.run(run())
    assert len(community.requests) == 6
    assert path.read_bytes() == injected
    assert backups == []
