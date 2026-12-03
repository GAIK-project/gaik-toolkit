"""Video search: the API only reads the shared index."""

from __future__ import annotations

import pytest
from api.routers import video_search
from fastapi import FastAPI
from fastapi.testclient import TestClient


class _Store:
    """Records each keyword search; the tests use no other part of the store."""

    def __init__(self) -> None:
        self.limits: list[int] = []

    def search_keyword(self, query: str, *, top_k: int, filters: dict | None):
        self.limits.append(top_k)
        return []


@pytest.fixture
def store(monkeypatch) -> _Store:
    fake = _Store()
    monkeypatch.setattr(video_search, "_get_store", lambda: fake)
    monkeypatch.setattr(video_search, "_get_embedder", lambda: None)
    return fake


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(video_search.router, prefix="/video-search")
    return TestClient(app)


def test_the_only_route_that_is_not_a_read_is_the_search() -> None:
    # Every visitor sees the same index: a route that writes or clears it would
    # be open to anyone with an account. The search is a POST for its form fields.
    not_reads = {
        (method, route.path)
        for route in video_search.router.routes
        for method in route.methods
        if method not in {"GET", "HEAD"}
    }
    assert not_reads == {("POST", "/search")}


def test_the_index_cannot_be_cleared_or_written_over_http(client, store) -> None:
    assert client.delete("/video-search/clear").status_code == 404
    response = client.post(
        "/video-search/ingest/stream",
        files={"file": ("made-up.srt", b"1\n00:00:00,000 --> 00:00:02,000\nHello\n")},
        data={"video_title": "Made up", "video_id": "an-indexed-video"},
    )
    assert response.status_code == 404
    assert store.limits == []


@pytest.mark.parametrize("kind", ["play", "thumbnail"])
def test_a_media_link_goes_only_to_a_request_the_proxy_marked_signed_in(
    client, monkeypatch, kind
) -> None:
    issued: list[str] = []

    def fake_link(video_id: str, filename: str, *, label: str) -> dict:
        issued.append(filename)
        return {"url": "https://storage.test/signed", "expires_in": 900}

    monkeypatch.setattr(video_search, "generate_presigned_url", fake_link)
    path = f"/video-search/videos/an-indexed-video/{kind}"

    assert client.get(path).status_code == 401
    assert client.get(path, headers={"x-gaik-signed-in": "0"}).status_code == 401
    assert issued == []

    response = client.get(path, headers={"x-gaik-signed-in": "1"})
    assert response.status_code == 200
    assert response.json()["url"] == "https://storage.test/signed"
    assert len(issued) == 1


class _Lock:
    """Counts how deep the store's lock is held."""

    def __init__(self) -> None:
        self.held = 0

    def __enter__(self):
        self.held += 1
        return self

    def __exit__(self, *exc) -> None:
        self.held -= 1


class _Conn:
    """Records each statement with whether the store's lock was held, and the ends."""

    def __init__(self, lock: _Lock, rows: list[dict], fail: bool = False) -> None:
        self.lock = lock
        self.rows = rows
        self.fail = fail
        self.events: list[str] = []

    def execute(self, sql: str):
        self.events.append("execute locked" if self.lock.held else "execute unlocked")
        if self.fail:
            raise RuntimeError("relation does not exist")
        return self

    def fetchall(self) -> list[dict]:
        return self.rows

    def commit(self) -> None:
        self.events.append("commit locked" if self.lock.held else "commit unlocked")


class _ConnStore:
    def __init__(self, rows: list[dict], fail: bool = False) -> None:
        self._lock = _Lock()
        self.conn = _Conn(self._lock, rows, fail)
        self.rolled_back = 0

    def _get_conn(self) -> _Conn:
        return self.conn

    def _rollback_quietly(self) -> None:
        self.rolled_back += 1

    def count(self) -> int:
        return 3


def test_the_video_list_reads_under_the_store_lock_and_ends_its_transaction(
    client, monkeypatch
) -> None:
    fake = _ConnStore([{"video_id": "v1", "video_title": "Brushing", "segment_count": 3}])
    monkeypatch.setattr(video_search, "_get_store", lambda: fake)

    response = client.get("/video-search/videos")

    assert response.status_code == 200
    assert response.json()[0]["video_id"] == "v1"
    assert fake.conn.events == ["execute locked", "commit locked"]
    assert fake._lock.held == 0


def test_the_status_count_reads_under_the_store_lock_and_ends_its_transaction(
    client, monkeypatch
) -> None:
    fake = _ConnStore([{"cnt": 1}])
    monkeypatch.setattr(video_search, "_get_store", lambda: fake)

    body = client.get("/video-search/status").json()

    assert body["database_connected"] is True
    assert body["total_videos"] == 1
    assert fake.conn.events == ["execute locked", "commit locked"]


def test_a_failed_read_rolls_the_store_connection_back(client, monkeypatch) -> None:
    fake = _ConnStore([], fail=True)
    monkeypatch.setattr(video_search, "_get_store", lambda: fake)

    assert client.get("/video-search/videos").status_code == 500
    assert fake.rolled_back == 1
    assert fake._lock.held == 0


def test_a_connection_whose_own_rollback_fails_is_rolled_back_too(client, monkeypatch) -> None:
    # _get_conn rolls back a failed transaction itself; when that rollback fails, the
    # connection left behind must be dropped as after a failed read.
    fake = _ConnStore([])

    def broken_conn():
        raise RuntimeError("rollback failed")

    fake._get_conn = broken_conn
    monkeypatch.setattr(video_search, "_get_store", lambda: fake)

    assert client.get("/video-search/videos").status_code == 500
    assert fake.rolled_back == 1
    assert fake._lock.held == 0
