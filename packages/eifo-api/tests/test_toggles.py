"""mifal's toggle contract (docs/toggles.md): every endpoint and error code."""

from __future__ import annotations

import logging
from collections.abc import Iterator

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from eifo_api.security import SESSION_COOKIE
from eifo_api.toggles import ToggleConfig, client_ip, is_on
from eifo_api.toggles.config import parse_networks
from eifo_core.models import FeatureToggle, User
from eifo_core.settings import Settings

ADMIN = "admin-token-0123456789"
SMOKE = "smoke-token-0123456789"
PROXY = "10.0.0.1"
TESTER_IP = "203.0.113.9"
OTHER_IP = "198.51.100.7"
BASE = "/__mifal"
AUTH = {"Authorization": f"Bearer {ADMIN}"}
SMOKE_AUTH = {"Authorization": f"Bearer {SMOKE}"}


def configure(app: FastAPI, *, trusted: str = "10.0.0.0/8") -> None:
    app.state.toggle_config = ToggleConfig(
        admin_token=ADMIN, smoke_token=SMOKE, trusted_proxies=parse_networks(trusted)
    )


def at(app: FastAPI, peer: str) -> TestClient:
    return TestClient(app, base_url="https://testserver", client=(peer, 50000))


@pytest.fixture
def api(app: FastAPI) -> Iterator[TestClient]:
    configure(app)
    with at(app, TESTER_IP) as client:
        yield client


def set_state(api: TestClient, name: str, state: str) -> None:
    assert api.put(f"{BASE}/toggles/{name}", json={"state": state}, headers=AUTH).status_code == 200


def add_tester(api: TestClient, ip: str = TESTER_IP) -> None:
    body = {"testers": [{"ip": ip, "label": "me"}]}
    assert api.put(f"{BASE}/testers", json=body, headers=AUTH).status_code == 200


def request_from(app: FastAPI, peer: str, headers: dict[str, str] | None = None) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return Request({"type": "http", "app": app, "client": (peer, 1), "headers": raw})


class TestAuth:
    ENDPOINTS = (
        ("GET", "/toggles"),
        ("PUT", "/toggles/x"),
        ("GET", "/toggles/x/history"),
        ("GET", "/testers"),
        ("PUT", "/testers"),
        ("GET", "/whoami"),
    )

    @pytest.mark.parametrize(("method", "path"), ENDPOINTS)
    @pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nope"}, SMOKE_AUTH])
    def test_a_missing_or_wrong_token_is_401(
        self, api: TestClient, method: str, path: str, headers: dict[str, str]
    ) -> None:
        response = api.request(method, BASE + path, headers=headers, json={})
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        assert response.headers["cache-control"] == "no-store"

    @pytest.mark.parametrize(("method", "path"), ENDPOINTS)
    def test_an_unset_admin_token_refuses_everyone(
        self, app: FastAPI, method: str, path: str
    ) -> None:
        app.state.toggle_config = ToggleConfig(admin_token="")
        with at(app, TESTER_IP) as client:
            for headers in ({}, {"Authorization": "Bearer "}, {"Authorization": "Bearer x"}):
                response = client.request(method, BASE + path, headers=headers, json={})
                assert response.status_code == 401

    def test_the_contract_is_never_cached(self, api: TestClient) -> None:
        assert api.get(f"{BASE}/toggles", headers=AUTH).headers["cache-control"] == "no-store"


class TestToggles:
    def test_upsert_creates_a_toggle_that_is_off(self, api: TestClient) -> None:
        response = api.put(
            f"{BASE}/toggles/feat-1",
            json={"description": "first", "ticket": 12},
            headers={**AUTH, "X-Mifal-Actor": "barak"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["name"] == "feat-1"
        assert (body["state"], body["description"]) == ("off", "first")
        assert (body["ticket"], body["pr"], body["changed_by"]) == (12, None, "barak")

    def test_listing_is_sorted_by_name(self, api: TestClient) -> None:
        for name in ("b", "a"):
            api.put(f"{BASE}/toggles/{name}", json={}, headers=AUTH)
        names = [t["name"] for t in api.get(f"{BASE}/toggles", headers=AUTH).json()]
        assert names == ["a", "b"]

    def test_history_records_state_and_description_changes_newest_first(
        self, api: TestClient
    ) -> None:
        api.put(f"{BASE}/toggles/t", json={}, headers=AUTH)
        api.put(
            f"{BASE}/toggles/t", json={"state": "testers"}, headers={**AUTH, "X-Mifal-Actor": "x"}
        )
        api.put(f"{BASE}/toggles/t", json={"state": "testers"}, headers=AUTH)  # no change
        api.put(f"{BASE}/toggles/t", json={"description": "why"}, headers=AUTH)
        history = api.get(f"{BASE}/toggles/t/history", headers=AUTH).json()
        assert [(h["from_state"], h["to_state"]) for h in history] == [
            ("testers", "testers"),
            ("off", "testers"),
            (None, "off"),
        ]
        assert history[0]["description"] == "why"
        assert history[1]["by"] == "x"

    def test_ticket_and_pr_can_be_set_and_cleared(self, api: TestClient) -> None:
        api.put(f"{BASE}/toggles/t", json={"ticket": 1, "pr": 2}, headers=AUTH)
        body = api.put(f"{BASE}/toggles/t", json={"pr": None}, headers=AUTH).json()
        assert (body["ticket"], body["pr"]) == (1, None)

    def test_history_of_an_unknown_toggle_is_404(self, api: TestClient) -> None:
        assert api.get(f"{BASE}/toggles/nope/history", headers=AUTH).status_code == 404

    @pytest.mark.parametrize(
        ("name", "body"),
        [
            ("t", {"state": "maybe"}),
            ("t", {"description": "x" * 2001}),
            ("t", {"ticket": "abc"}),
            ("-bad", {}),
            ("a" * 101, {}),
        ],
    )
    def test_an_invalid_name_or_body_is_422(
        self, api: TestClient, name: str, body: dict[str, object]
    ) -> None:
        assert api.put(f"{BASE}/toggles/{name}", json=body, headers=AUTH).status_code == 422
        assert api.get(f"{BASE}/toggles", headers=AUTH).json() == []


class TestTesters:
    def test_put_replaces_the_list_and_get_returns_it(self, api: TestClient) -> None:
        first = {"testers": [{"ip": "1.1.1.1", "label": "a"}, {"ip": "2001:db8::1", "label": "b"}]}
        assert api.put(f"{BASE}/testers", json=first, headers=AUTH).status_code == 200
        second = {"testers": [{"ip": " 1.1.1.1 ", "label": "renamed"}]}
        put = api.put(f"{BASE}/testers", json=second, headers=AUTH)
        assert put.json() == [{"ip": "1.1.1.1", "label": "renamed"}]
        assert api.get(f"{BASE}/testers", headers=AUTH).json() == put.json()

    def test_an_invalid_ip_is_422_and_changes_nothing(self, api: TestClient) -> None:
        add_tester(api, "1.1.1.1")
        body = {"testers": [{"ip": "2.2.2.2"}, {"ip": "not-an-ip"}]}
        assert api.put(f"{BASE}/testers", json=body, headers=AUTH).status_code == 422
        assert api.put(f"{BASE}/testers", json={"nope": 1}, headers=AUTH).status_code == 422
        assert [t["ip"] for t in api.get(f"{BASE}/testers", headers=AUTH).json()] == ["1.1.1.1"]


class TestWhoami:
    def test_the_peer_when_it_is_not_a_proxy(self, api: TestClient) -> None:
        response = api.get(f"{BASE}/whoami", headers={**AUTH, "X-Forwarded-For": "9.9.9.9"})
        assert response.json() == {"ip": TESTER_IP}

    def test_the_forwarded_client_behind_a_trusted_proxy(self, app: FastAPI) -> None:
        configure(app)
        with at(app, PROXY) as client:
            headers = {**AUTH, "X-Forwarded-For": f"6.6.6.6, {OTHER_IP}, 10.0.0.2"}
            assert client.get(f"{BASE}/whoami", headers=headers).json() == {"ip": OTHER_IP}


class TestSession:
    def test_the_smoke_token_from_a_tester_gets_a_working_non_admin_session(
        self, api: TestClient
    ) -> None:
        add_tester(api)
        response = api.post(f"{BASE}/session", headers=SMOKE_AUTH)
        assert response.status_code == 200
        body = response.json()
        assert response.headers["cache-control"] == "no-store"
        assert body["cookie"]["name"] == SESSION_COOKIE
        api.cookies.set(SESSION_COOKIE, body["cookie"]["value"])
        me = api.get("/api/v1/me")
        assert me.status_code == 200
        assert me.json()["csrf_token"] == body["csrf_token"]
        assert me.json()["is_admin"] is False
        # Administrators' routes answer a non-administrator with 404.
        assert api.get("/api/v1/admin/members").status_code == 404

    def test_the_smoke_user_is_reused(
        self, api: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        add_tester(api)
        for _ in range(2):
            assert api.post(f"{BASE}/session", headers=SMOKE_AUTH).status_code == 200
        with session_factory() as db:
            users = db.query(User).all()
        assert [(u.auth_subject, u.email) for u in users] == [("mifal-smoke", None)]

    @pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nope"}, AUTH])
    def test_a_bad_token_is_401_even_for_a_tester(
        self, api: TestClient, headers: dict[str, str]
    ) -> None:
        add_tester(api)
        assert api.post(f"{BASE}/session", headers=headers).status_code == 401

    def test_an_unset_smoke_token_refuses_everyone(self, app: FastAPI) -> None:
        app.state.toggle_config = ToggleConfig(admin_token=ADMIN, smoke_token="")
        with at(app, TESTER_IP) as client:
            body = {"testers": [{"ip": TESTER_IP}]}
            assert client.put(f"{BASE}/testers", json=body, headers=AUTH).status_code == 200
            assert client.post(f"{BASE}/session").status_code == 401
            empty = {"Authorization": "Bearer "}
            assert client.post(f"{BASE}/session", headers=empty).status_code == 401

    def test_an_ip_off_the_list_is_403(self, api: TestClient) -> None:
        add_tester(api, OTHER_IP)
        assert api.post(f"{BASE}/session", headers=SMOKE_AUTH).status_code == 403

    def test_a_forged_forwarded_header_from_an_untrusted_peer_is_ignored(
        self, api: TestClient
    ) -> None:
        add_tester(api, OTHER_IP)
        headers = {**SMOKE_AUTH, "X-Forwarded-For": OTHER_IP}
        assert api.post(f"{BASE}/session", headers=headers).status_code == 403

    def test_every_use_is_logged_with_the_ip_and_never_the_token(
        self, api: TestClient, caplog: pytest.LogCaptureFixture
    ) -> None:
        add_tester(api)
        with caplog.at_level(logging.WARNING, logger="eifo.toggles"):
            api.post(f"{BASE}/session", headers={"Authorization": "Bearer wrong"})
            api.post(f"{BASE}/session", headers=SMOKE_AUTH)
        text = caplog.text
        assert text.count(TESTER_IP) == 2
        assert SMOKE not in text
        assert "wrong" not in text
        assert ADMIN not in text


class TestIsOn:
    def test_off_testers_and_on(self, api: TestClient, app: FastAPI) -> None:
        add_tester(api)
        for name, state in (("o", "off"), ("t", "testers"), ("n", "on")):
            set_state(api, name, state)
        mine = request_from(app, TESTER_IP)
        other = request_from(app, OTHER_IP)
        assert [is_on(mine, n) for n in ("o", "t", "n", "missing")] == [False, True, True, False]
        assert [is_on(other, n) for n in ("o", "t", "n", "missing")] == [False, False, True, False]

    def test_the_tester_is_found_behind_a_trusted_proxy(
        self, api: TestClient, app: FastAPI
    ) -> None:
        add_tester(api)
        set_state(api, "t", "testers")
        forwarded = {"x-forwarded-for": TESTER_IP}
        assert is_on(request_from(app, PROXY, forwarded), "t")
        assert not is_on(request_from(app, "192.0.2.1", forwarded), "t")

    def test_the_table_refuses_an_unknown_state(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as db:
            db.add(FeatureToggle(name="odd", state="weird"))
            with pytest.raises(IntegrityError):
                db.commit()


class TestClientIp:
    def test_garbage_in_the_chain_falls_back_to_the_peer(self, app: FastAPI) -> None:
        request = request_from(app, PROXY, {"x-forwarded-for": "1.2.3.4, junk"})
        assert client_ip(request, parse_networks("10.0.0.0/8")) == PROXY

    def test_an_all_trusted_chain_gives_its_first_hop(self, app: FastAPI) -> None:
        request = request_from(app, PROXY, {"x-forwarded-for": "10.1.1.1, 10.2.2.2"})
        assert client_ip(request, parse_networks("10.0.0.0/8")) == "10.1.1.1"

    def test_no_header_gives_the_proxy_itself(self, app: FastAPI) -> None:
        assert client_ip(request_from(app, PROXY), parse_networks("10.0.0.0/8")) == PROXY


class TestEnvironment:
    def test_the_three_variables_are_read(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MIFAL_ADMIN_TOKEN", "a")
        monkeypatch.setenv("MIFAL_SMOKE_TOKEN", "s")
        monkeypatch.setenv("MIFAL_TRUSTED_PROXIES", "10.0.0.0/8, 127.0.0.1")
        config = ToggleConfig.from_env()
        assert (config.admin_token, config.smoke_token) == ("a", "s")
        assert [str(n) for n in config.trusted_proxies] == ["10.0.0.0/8", "127.0.0.1/32"]

    def test_unset_means_closed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for name in ("MIFAL_ADMIN_TOKEN", "MIFAL_SMOKE_TOKEN", "MIFAL_TRUSTED_PROXIES"):
            monkeypatch.delenv(name, raising=False)
        assert ToggleConfig.from_env() == ToggleConfig()

    def test_the_app_reads_them_when_it_is_built(
        self, monkeypatch: pytest.MonkeyPatch, settings: Settings
    ) -> None:
        from eifo_api.app import create_app

        monkeypatch.setenv("MIFAL_ADMIN_TOKEN", ADMIN)
        app = create_app(settings)
        try:
            with at(app, TESTER_IP) as client:
                assert client.get(f"{BASE}/toggles", headers=AUTH).status_code == 200
        finally:
            app.state.engine.dispose()


class TestFeaturesEndpoint:
    def test_lists_what_is_on_for_the_caller(self, api: TestClient, app: FastAPI) -> None:
        add_tester(api)
        for name, state in (("o", "off"), ("t", "testers"), ("n", "on")):
            set_state(api, name, state)
        response = api.get("/api/v1/features")
        assert response.json() == {"features": ["n", "t"]}
        assert response.headers["cache-control"] == "no-store"
        # No ``with``: the application's lifespan can only run once.
        stranger = at(app, OTHER_IP)
        assert stranger.get("/api/v1/features").json() == {"features": ["n"]}

    def test_nothing_is_on_by_default(self, api: TestClient) -> None:
        assert api.get("/api/v1/features").json() == {"features": []}

    def test_it_answers_anonymous_callers_of_a_members_only_instance(
        self, api: TestClient, app: FastAPI
    ) -> None:
        set_state(api, "n", "on")
        app.state.settings.members_only = True
        assert api.get("/api/v1/titles").status_code == 401
        assert api.get("/api/v1/features").json() == {"features": ["n"]}
