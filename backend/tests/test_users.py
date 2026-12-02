import pytest
from sqlalchemy import select

from boursy.db.models import AppConfig, Portfolio
from boursy.db.session import init_db, new_session
from boursy.scheduler.jobs import run_trading
from boursy.users import check_password, hash_password
from tests.conftest import PASSWORD
from tests.helpers import store_bars, uptrend_with_pullback
from tests.test_trading import D0


@pytest.fixture
def session(tmp_path):
    init_db(f"sqlite:///{(tmp_path / 't.db').as_posix()}")
    s = new_session()
    yield s
    s.close()


def login(client, username, password):
    client.post("/api/auth/logout")
    return client.post("/api/auth/login", json={"username": username, "password": password})


def add_alice(client):
    r = client.post("/api/users", json={"username": "Alice", "password": "alice-pass-1"})
    assert r.status_code == 201, r.text
    return r.json()


def test_password_hash():
    h = hash_password("secret-123")
    assert h.startswith("scrypt$") and check_password("secret-123", h)
    assert not check_password("secret-124", h) and not check_password("x", "")


def test_users_are_isolated(auth_client):
    owner_settings = auth_client.get("/api/settings").json()["settings"]
    owner_settings["portfolios"].update({"live_enabled": True, "live_capital": 5000})
    assert auth_client.put("/api/settings", json=owner_settings).status_code == 200
    alice = add_alice(auth_client)
    assert alice["username"] == "alice" and alice["is_admin"] is False
    assert (
        auth_client.post("/api/users", json={"username": "alice", "password": "another-1"}).status_code == 422
    )

    assert login(auth_client, "alice", "wrong").status_code == 401
    assert login(auth_client, "ALICE", "alice-pass-1").status_code == 200
    assert {p["mode"] for p in auth_client.get("/api/portfolios").json()} == {"paper"}  # her own, default
    assert auth_client.get("/api/portfolios/live").status_code == 404  # not the owner's
    assert auth_client.get("/api/settings").json()["settings"]["portfolios"]["live_enabled"] is False
    assert auth_client.get("/api/users").status_code == 403
    assert auth_client.get("/api/server-settings").status_code == 403
    assert auth_client.post("/api/system/run/trading").status_code == 403
    assert auth_client.get("/api/system/jobs").status_code == 403
    assert len(auth_client.get("/api/stocks").json()) == 26  # the watchlist is shared

    r = auth_client.post("/api/auth/password", json={"current": "nope", "new": "alice-pass-2"})
    assert r.status_code == 403
    assert (
        auth_client.post("/api/auth/password", json={"current": "alice-pass-1", "new": "short"}).status_code
        == 422
    )
    assert auth_client.post(
        "/api/auth/password", json={"current": "alice-pass-1", "new": "alice-pass-2"}
    ).json()
    assert login(auth_client, "alice", "alice-pass-2").status_code == 200


def test_trading_runs_for_each_user(auth_client, settings):
    add_alice(auth_client)
    s = new_session()
    from boursy.db.models import Stock

    store_bars(s, s.scalar(select(Stock).where(Stock.symbol == "SAN.PA")), uptrend_with_pullback(D0))
    s.close()
    msg = run_trading(settings, D0)
    assert "owner paper" in msg and "alice paper" in msg
    owner_props = auth_client.get("/api/proposals?mode=paper").json()
    assert len(owner_props) == 1
    login(auth_client, "alice", "alice-pass-1")
    alice_props = auth_client.get("/api/proposals?mode=paper").json()
    assert len(alice_props) == 1 and alice_props[0]["id"] != owner_props[0]["id"]
    assert auth_client.get(f"/api/proposals/{owner_props[0]['id']}").status_code == 404
    assert auth_client.post(f"/api/proposals/{owner_props[0]['id']}/reject", json={}).status_code == 404


def test_admin_manages_users(auth_client):
    alice = add_alice(auth_client)
    me = auth_client.get("/api/auth/me").json()
    assert (
        auth_client.patch(f"/api/users/{me['id']}", json={"is_admin": False}).status_code == 422
    )  # last admin
    assert auth_client.delete(f"/api/users/{me['id']}").status_code == 422  # self
    assert (
        auth_client.patch(f"/api/users/{alice['id']}", json={"password": "reset-pass-1"}).status_code == 200
    )
    login(auth_client, "alice", "reset-pass-1")
    auth_client.get("/api/portfolios")  # creates her paper portfolio
    login(auth_client, "owner", PASSWORD)
    assert auth_client.delete(f"/api/users/{alice['id']}").json() == {"ok": True}
    s = new_session()
    assert s.scalar(select(Portfolio).where(Portfolio.user_id == alice["id"])) is None
    assert s.scalar(select(AppConfig).where(AppConfig.user_id == alice["id"])) is None
    s.close()
    assert [u["username"] for u in auth_client.get("/api/users").json()] == ["owner"]


def test_server_settings_keep_secrets(auth_client):
    data = auth_client.get("/api/server-settings").json()
    assert data["secrets"]["smtp_password"] == {"saved": False, "env": False}
    server = {**data["server"], "smtp_host": "smtp.test", "smtp_password": "s3cret", "ntfy_token": None}
    r = auth_client.put("/api/server-settings", json=server).json()
    assert r["server"]["smtp_password"] == "" and r["secrets"]["smtp_password"]["saved"] is True
    assert auth_client.get("/api/settings").json()["env"]["smtp"] is True
    kept = auth_client.put("/api/server-settings", json={**r["server"], "smtp_password": None}).json()
    assert kept["secrets"]["smtp_password"]["saved"] is True
    cleared = auth_client.put("/api/server-settings", json={**r["server"], "smtp_password": ""}).json()
    assert cleared["secrets"]["smtp_password"]["saved"] is False


def test_first_start_sets_up_the_admin(client):
    assert client.get("/api/auth/setup").json() == {"needed": True}
    # The placeholder admin has no password: nobody can sign in with it.
    assert client.post("/api/auth/login", json={"username": "admin", "password": ""}).status_code in (
        401,
        422,
    )
    assert client.post("/api/auth/setup", json={"username": "Me", "password": "short"}).status_code == 422
    me = client.post("/api/auth/setup", json={"username": "Me", "password": PASSWORD}).json()
    assert (me["username"], me["is_admin"]) == ("me", True)
    assert client.get("/api/auth/me").json()["username"] == "me"  # logged in
    assert client.get("/api/auth/setup").json() == {"needed": False}
    again = client.post("/api/auth/setup", json={"username": "mallory", "password": "mallory-pass"})
    assert again.status_code == 422
    assert login(client, "me", PASSWORD).status_code == 200


def test_sessions_end_on_delete_and_password_change(auth_client, client_factory):
    alice = add_alice(auth_client)
    other = client_factory()  # alice's second device
    assert login(other, "alice", "alice-pass-1").status_code == 200

    # A password reset by an admin ends her sessions.
    auth_client.patch(f"/api/users/{alice['id']}", json={"password": "reset-pass-1"})
    assert other.get("/api/auth/me").status_code == 401
    assert login(other, "alice", "reset-pass-1").status_code == 200

    # Her own change keeps the current session and ends the others.
    third = client_factory()
    login(third, "alice", "reset-pass-1")
    assert other.post("/api/auth/password", json={"current": "reset-pass-1", "new": "alice-pass-3"}).json()
    assert other.get("/api/auth/me").status_code == 200
    assert third.get("/api/auth/me").status_code == 401

    # Deleted, then a new user: the old cookie does not open the new account, and ids are not reused.
    assert auth_client.delete(f"/api/users/{alice['id']}").status_code == 200
    carol = auth_client.post(
        "/api/users", json={"username": "carol", "password": "carol-pass-1", "is_admin": True}
    )
    assert carol.json()["id"] != alice["id"]
    assert other.get("/api/auth/me").status_code == 401


def test_notification_targets_are_checked(auth_client):
    cfg = auth_client.get("/api/settings").json()["settings"]
    for bad in ({"ntfy_topic": "other/../x"}, {"mail_to": "a@b.c, evil@x.y"}, {"mail_to": "nope"}):
        r = auth_client.put("/api/settings", json={**cfg, "notify": {**cfg["notify"], **bad}})
        assert r.status_code == 422, bad
    ok = {"ntfy_topic": "boursy-Abc_123", "mail_to": "me@example.org"}
    assert (
        auth_client.put("/api/settings", json={**cfg, "notify": {**cfg["notify"], **ok}}).status_code == 200
    )


def test_reset_with_capital_sticks(auth_client):
    auth_client.get("/api/portfolios")
    r = auth_client.post("/api/portfolios/paper/reset", json={"confirm": "paper", "capital": 5000})
    assert r.json()["cash"] == 5000
    assert auth_client.get("/api/portfolios/paper").json()["cash"] == 5000
