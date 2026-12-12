"""A state-changing request from outside the pod names its user (utils/caller.py)."""

import asyncio

import pytest
from api.utils.caller import NO_USER, NamedUserMiddleware
from fastapi import FastAPI
from fastapi.testclient import TestClient

OUTSIDE = ("10.128.4.17", 40312)
USER = "6f1c2b9e-0000-4000-8000-000000000001"


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(NamedUserMiddleware)

    @app.api_route("/run", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def run():
        return {"ran": True}

    return app


def _client(client=OUTSIDE) -> TestClient:
    return TestClient(_app(), client=client)


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_a_state_changing_request_from_outside_the_pod_without_a_user_is_refused(method):
    response = _client().request(method, "/run")
    assert response.status_code == 401
    assert response.json() == {"detail": NO_USER}


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_a_state_changing_request_that_names_its_user_runs(method):
    response = _client().request(method, "/run", headers={"x-gaik-user": USER})
    assert response.status_code == 200
    assert response.json() == {"ran": True}


def test_a_read_needs_no_user():
    assert _client().get("/run").status_code == 200


@pytest.mark.parametrize("value", ["", "   ", "a b", "x" * 65, "../admin", "u1,u2"])
def test_a_user_header_that_is_no_account_id_is_refused(value):
    response = _client().post("/run", headers={"x-gaik-user": value})
    assert response.status_code == 401


def test_two_user_headers_are_refused():
    sent = []

    async def call():
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/run",
            "client": OUTSIDE,
            "headers": [(b"x-gaik-user", b"u1"), (b"x-gaik-user", b"u2")],
        }

        async def inner(scope, receive, send):
            raise AssertionError("the request reached the app")

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        await NamedUserMiddleware(inner)(scope, receive, send)

    asyncio.run(call())
    assert sent[0]["status"] == 401


@pytest.mark.parametrize("host", ["127.0.0.1", "::1"])
def test_a_call_from_inside_the_pod_runs_without_a_user(host):
    assert _client(client=(host, 51000)).post("/run").status_code == 200


def test_a_request_with_no_known_peer_is_from_outside():
    sent = []

    async def call():
        scope = {"type": "http", "method": "POST", "path": "/run", "client": None, "headers": []}

        async def inner(scope, receive, send):
            raise AssertionError("the request reached the app")

        async def send(message):
            sent.append(message)

        await NamedUserMiddleware(inner)(scope, None, send)

    asyncio.run(call())
    assert sent[0]["status"] == 401


def test_the_refused_request_body_is_not_read():
    read = []

    async def call():
        scope = {"type": "http", "method": "POST", "path": "/run", "client": OUTSIDE, "headers": []}

        async def receive():
            read.append(1)
            return {"type": "http.request", "body": b"x", "more_body": False}

        async def send(message):
            pass

        await NamedUserMiddleware(lambda *a: None)(scope, receive, send)

    asyncio.run(call())
    assert read == []


def test_the_deployment_can_turn_the_check_off(monkeypatch):
    monkeypatch.setenv("DEMO_API_NEEDS_USER", "0")
    assert _client().post("/run").status_code == 200


def test_the_demo_api_holds_the_check_on_its_routes():
    """The real app, called from outside the pod: a run without a user never starts."""
    from api.main import app

    client = TestClient(app, client=OUTSIDE)
    assert client.post("/classify", json={}).status_code == 401
    assert client.delete("/rag/collection/abc").status_code == 401
    assert client.post("/ai-act-screening/check", json={}).status_code == 401
    assert client.get("/health").status_code == 200
    named = client.post("/ai-act-screening/check", json={}, headers={"x-gaik-user": USER})
    assert named.status_code != 401
