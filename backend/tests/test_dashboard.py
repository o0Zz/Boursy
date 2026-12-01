import pytest

from boursy.universe import boursorama
from tests.test_boursorama import quote_page

ORACLE = quote_page("US68389X1054_ORCL", "ORCL", "NYSE", "[]", "ORACLE")


def test_dashboard_defaults_and_save(auth_client):
    assert auth_client.get("/api/dashboard").json() == {"items": [], "range": "1m"}
    body = {
        "items": [{"symbol": "MEDCL.PA", "name": "Medincell"}, {"symbol": "NVDA", "name": "NVDA"}],
        "range": "1w",
    }
    assert auth_client.put("/api/dashboard", json=body).json() == body
    assert auth_client.get("/api/dashboard").json() == body
    assert auth_client.put("/api/dashboard", json={**body, "range": "5y"}).status_code == 422


def test_settings_save_keeps_dashboard(auth_client):
    body = {"items": [{"symbol": "NVDA", "name": "Nvidia"}], "range": "2y"}
    auth_client.put("/api/dashboard", json=body)
    stale = auth_client.get("/api/settings").json()["settings"]
    stale["dashboard"] = {"items": [], "range": "1m"}
    assert auth_client.put("/api/settings", json=stale).status_code == 200
    assert auth_client.get("/api/dashboard").json() == body


@pytest.mark.parametrize("rng", ["1d", "2d", "3d", "1w", "2w", "1m", "2m", "6m", "1y", "2y"])
def test_chart_ranges(auth_client, rng):
    r = auth_client.get(f"/api/dashboard/chart/nvda?range={rng}")
    assert r.status_code == 200, r.text
    chart = r.json()
    assert chart["symbol"] == "NVDA" and chart["range"] == rng
    times = [p["time"] for p in chart["points"]]
    assert times and times == sorted(times)
    assert chart["last"] == chart["points"][-1]["value"]
    if rng in ("1d", "2d", "3d"):
        days = {t // 86400 for t in times}
        assert len(days) == int(rng[0])


def test_chart_bad_range_and_no_data(auth_client, provider):
    assert auth_client.get("/api/dashboard/chart/NVDA?range=5y").status_code == 422
    provider.fail.add("NOPE")
    assert auth_client.get("/api/dashboard/chart/NOPE").status_code == 422


def test_resolve_symbol_and_link(auth_client, monkeypatch):
    assert auth_client.post("/api/dashboard/resolve", json={"query": " medcl.pa "}).json() == {
        "symbol": "MEDCL.PA",
        "name": "Medincell",
    }
    monkeypatch.setattr(boursorama, "fetch_page", lambda url: ORACLE)
    r = auth_client.post("/api/dashboard/resolve", json={"query": "https://www.boursorama.com/cours/ORCL/"})
    assert r.json() == {"symbol": "ORCL", "name": "Oracle"}


def test_us_link_added_for_the_cto(auth_client, monkeypatch):
    monkeypatch.setattr(boursorama, "fetch_page", lambda url: ORACLE)
    r = auth_client.post("/api/stocks/from-link", json={"url": "https://www.boursorama.com/cours/ORCL/"})
    assert r.status_code == 201, r.text
    stock = r.json()
    assert (stock["symbol"], stock["exchange"], stock["currency"]) == ("ORCL", "XNYS", "USD")
    assert stock["pea_eligible"] is False
