from datetime import date

import pytest
from sqlalchemy import select

from boursy.appconfig import AppSettings, load_app_settings, save_app_settings
from boursy.db.models import AIReview, EquitySnapshot, Position, Proposal, Trade
from boursy.db.session import init_db, new_session
from boursy.scheduler.jobs import run_trading
from boursy.trading.engine import run_day
from boursy.trading.portfolio import TradingError, apply_buy, ensure_portfolios, get_portfolio, valuation
from boursy.universe.seed import make_stock
from tests.helpers import add_bar, store_bars, uptrend_with_pullback

OWNER = 1  # the first user, created by the migrations
D0 = date(2026, 11, 10)  # Tuesday: buy setup on the close
D1 = date(2026, 11, 11)
D2 = date(2026, 11, 12)
D3 = date(2026, 11, 13)


@pytest.fixture
def session(tmp_path):
    init_db(f"sqlite:///{(tmp_path / 't.db').as_posix()}")
    s = new_session()
    yield s
    s.close()


def paper_setup(session, capital=10_000.0, **overrides):
    cfg = AppSettings.model_validate({"portfolios": {"paper_capital": capital}, **overrides})
    save_app_settings(session, OWNER, cfg)
    stock = make_stock("SAN.PA", "Sanofi", "FR", "core")
    session.add(stock)
    session.commit()
    store_bars(session, stock, uptrend_with_pullback(D0))
    pf = ensure_portfolios(session, OWNER, cfg, D0)[0]
    return cfg, stock, pf


def test_paper_buy_fill_then_stop(session):
    cfg, stock, pf = paper_setup(session)
    report = run_day(session, pf, cfg, D0)
    assert len(report.proposals) == 1
    prop = report.proposals[0]
    assert (prop.side, prop.rule, prop.status, prop.ai_status) == ("buy", "pullback", "pending", "not_used")
    assert prop.valid_until == D1
    assert prop.stop_price < prop.limit_price
    assert prop.qty > 0 and prop.risk_eur <= 0.02 * 10_000 + 0.01

    # Next session opens below the limit: filled at the open.
    limit = prop.limit_price
    add_bar(session, stock, D1, limit - 0.5, limit + 1, limit - 1, limit + 0.5)
    report = run_day(session, pf, cfg, D1)
    assert report.fills and report.fills[0].startswith("bought")
    session.refresh(prop)
    assert prop.status == "executed"
    pos = session.scalar(select(Position).where(Position.portfolio_id == pf.id))
    assert pos.status == "open" and pos.qty == prop.qty and pos.avg_price == pytest.approx(limit - 0.5)
    fee = cfg.fees.fee(prop.qty * (limit - 0.5))
    assert pf.cash == pytest.approx(10_000 - prop.qty * (limit - 0.5) - fee)

    # The session after gaps below the stop: the resting stop order fills at the open.
    stop = pos.stop
    add_bar(session, stock, D2, stop - 2, stop - 1, stop - 3, stop - 2.5)
    report = run_day(session, pf, cfg, D2)
    session.refresh(pos)
    assert pos.status == "closed" and pos.exit_reason == "stop_loss"
    sell = session.scalar(select(Trade).where(Trade.side == "sell"))
    assert sell.price == pytest.approx(stop - 2) and sell.realized_pnl_eur < 0
    assert pf.cash == pytest.approx(valuation(session, pf).value)
    # Re-entry cooldown and snapshots for the three days.
    assert session.scalar(select(Proposal).where(Proposal.created_on == D2, Proposal.side == "buy")) is None
    assert len(session.scalars(select(EquitySnapshot)).all()) == 3


def test_paper_unfilled_buy_expires(session):
    cfg, stock, pf = paper_setup(session)
    prop = run_day(session, pf, cfg, D0).proposals[0]
    high = prop.limit_price + 5
    add_bar(session, stock, D1, high, high + 1, high - 1, high)  # never trades down to the limit
    report = run_day(session, pf, cfg, D1)
    session.refresh(prop)
    assert prop.status == "expired" and report.expired == 1
    assert pf.cash == 10_000


def test_kill_switch_blocks_buys(session):
    cfg, stock, pf = paper_setup(session)
    pf.peak_value = 20_000  # value 10 000 is 50 % below the peak
    session.commit()
    report = run_day(session, pf, cfg, D0)
    assert report.kill_switch_triggered and pf.kill_switch
    assert report.proposals == []


def test_binary_event_blocks_growth_buy(session):
    from boursy.db.models import StockEvent

    cfg, stock, pf = paper_setup(session)
    stock.bucket = "growth"
    session.add(StockEvent(stock_id=stock.id, date=D2, kind="trial", title="Phase 3 readout", binary=True))
    session.commit()
    report = run_day(session, pf, cfg, D0)
    assert report.proposals == []
    assert "Phase 3" in report.skipped["SAN.PA"]


class FakeAnalyst:
    enabled = True

    def __init__(self, session, verdict="confirm", score=7.5, fail=False):
        self.session, self.verdict, self.score, self.fail = session, verdict, score, fail
        self.calls = 0

    def review_signal(self, session, stock, reasons, today):
        self.calls += 1
        if self.fail:
            return None
        r = AIReview(
            stock_id=stock.id,
            task="signal_review",
            backend="api",
            model="m",
            score=self.score,
            verdict=self.verdict,
            summary="checked",
        )
        session.add(r)
        session.flush()
        return r


def test_ai_confirm_veto_and_unavailable(session):
    cfg, stock, pf = paper_setup(session)
    report = run_day(session, pf, cfg, D0, FakeAnalyst(session, "veto", 3))
    assert report.proposals == [] and "AI veto" in report.skipped["SAN.PA"]

    report = run_day(session, pf, cfg, D0, FakeAnalyst(session, "confirm", 7.5))
    assert report.proposals[0].ai_status == "confirmed"
    assert any("AI score 7.5" in r for r in report.proposals[0].reasons)

    session.delete(report.proposals[0])
    session.commit()
    report = run_day(session, pf, cfg, D0, FakeAnalyst(session, fail=True))
    assert report.proposals[0].ai_status == "unavailable"


def test_live_workflow_through_the_api(auth_client, settings):
    from boursy.db.models import Stock

    s = new_session()
    stock = s.scalar(select(Stock).where(Stock.symbol == "SAN.PA"))
    store_bars(s, stock, uptrend_with_pullback(D0))
    r = auth_client.get("/api/settings")
    cfg = r.json()["settings"]
    cfg["portfolios"].update({"paper_enabled": False, "live_enabled": True, "live_capital": 10_000})
    assert auth_client.put("/api/settings", json=cfg).status_code == 200

    msg = run_trading(settings, D0)
    assert "live" in msg
    props = auth_client.get("/api/proposals?mode=live&status=pending").json()
    assert len(props) == 1
    p = props[0]
    assert p["side"] == "buy" and p["symbol"] == "SAN.PA"
    detail = auth_client.get(f"/api/proposals/{p['id']}").json()
    assert "After the buy, place a stop order" in detail["note"]

    # Partial fill confirmed by the user.
    qty = max(1, p["qty"] - 1)
    r = auth_client.post(
        f"/api/proposals/{p['id']}/fill",
        json={"qty": qty, "price": p["limit_price"], "fees": 4.5, "date": D1.isoformat()},
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "executed"
    assert auth_client.post(f"/api/proposals/{p['id']}/reject", json={}).status_code == 409

    ov = auth_client.get("/api/portfolios/live").json()
    assert len(ov["positions"]) == 1 and ov["positions"][0]["qty"] == qty
    assert ov["cash"] == pytest.approx(10_000 - qty * p["limit_price"] - 4.5)

    # Manual sell of one share, deposit, journal.
    r = auth_client.post(
        "/api/portfolios/live/trades",
        json={
            "symbol": "SAN.PA",
            "side": "sell",
            "qty": 1,
            "price": p["limit_price"] + 2,
            "fees": 1,
            "date": D2.isoformat(),
        },
    )
    assert r.status_code == 201, r.text
    assert (
        auth_client.post("/api/portfolios/live/cash", json={"amount": 500, "note": "top-up"}).status_code
        == 201
    )
    journal = auth_client.get("/api/portfolios/live/trades").json()
    assert [t["side"] for t in journal] == ["sell", "buy"]
    assert journal[0]["realized_pnl_eur"] is not None
    csv_text = auth_client.get("/api/portfolios/live/trades.csv").text
    assert csv_text.startswith("date;symbol") and "SAN.PA" in csv_text
    assert auth_client.get("/api/portfolios/live").json()["invested"] == 10_500

    # Stop edit and kill-switch reset.
    pos_id = auth_client.get("/api/portfolios/live").json()["positions"][0]["id"]
    assert (
        auth_client.patch(f"/api/portfolios/live/positions/{pos_id}", json={"stop": 100}).json()["stop"]
        == 100
    )
    assert auth_client.post("/api/portfolios/live/kill-switch/reset").json()["kill_switch"] is False

    # Reset needs the confirmation word.
    assert auth_client.post("/api/portfolios/live/reset", json={"confirm": "nope"}).status_code == 422
    s.close()


def test_reject_and_watchlist_research(auth_client, settings):
    from boursy.db.models import Stock

    s = new_session()
    stock = s.scalar(select(Stock).where(Stock.symbol == "SAN.PA"))
    store_bars(s, stock, uptrend_with_pullback(D0))
    run_trading(settings, D0)  # paper portfolio, enabled by default
    p = auth_client.get("/api/proposals?mode=paper").json()[0]
    r = auth_client.post(f"/api/proposals/{p['id']}/reject", json={"reason": "not convinced"})
    assert r.json()["status"] == "rejected" and "not convinced" in r.json()["note"]
    san = next(x for x in auth_client.get("/api/stocks").json() if x["symbol"] == "SAN.PA")
    assert san["last_signal"]["side"] == "buy" and san["trend"] == "up"
    s.close()
    pf = get_portfolio(new_session(), OWNER, "paper")
    assert pf is not None


def test_new_starting_capital_applies_until_first_use(session):
    cfg = AppSettings.model_validate({"portfolios": {"paper_capital": 200}})
    pf = ensure_portfolios(session, OWNER, cfg, D0)[0]
    session.add(EquitySnapshot(portfolio_id=pf.id, date=D0, value=200, cash=200, invested=200))
    session.commit()

    cfg.portfolios.paper_capital = 10_000
    cfg.portfolios.paper_enabled = False
    assert ensure_portfolios(session, OWNER, cfg, D1) == []  # applied even while turned off
    assert pf.cash == pf.peak_value == 10_000
    assert valuation(session, pf).value == 10_000
    assert session.scalar(select(EquitySnapshot).where(EquitySnapshot.portfolio_id == pf.id)) is None

    stock = make_stock("SAN.PA", "Sanofi", "FR", "core")
    session.add(stock)
    session.flush()
    session.add(
        Proposal(
            portfolio_id=pf.id,
            stock_id=stock.id,
            side="buy",
            qty=1,
            limit_price=1,
            created_on=D1,
            valid_until=D1,
            rule="trend_pullback",
        )
    )
    session.commit()
    cfg.portfolios.paper_capital = 500
    ensure_portfolios(session, OWNER, cfg, D2)
    assert pf.cash == 10_000  # used portfolio: change it with a cash movement or a restart


def test_cto_takes_what_the_pea_cannot_hold(session):
    cfg = AppSettings.model_validate(
        {
            "portfolios": {
                "paper_capital": 10_000,
                "live_enabled": True,
                "live_capital": 10_000,
                "cto_enabled": True,
                "cto_capital": 10_000,
            }
        }
    )
    save_app_settings(session, OWNER, cfg)
    san = make_stock("SAN.PA", "Sanofi", "FR", "core")
    orcl = make_stock("ORCL", "Oracle", "US", "core")
    session.add_all([san, orcl])
    session.commit()
    assert (orcl.exchange, orcl.currency, orcl.pea_eligible) == ("XNYS", "USD", False)
    for stock in (san, orcl):
        store_bars(session, stock, uptrend_with_pullback(D0))
    assert len(ensure_portfolios(session, OWNER, cfg, D0)) == 3  # twins come with the trading loop
    pfs = {pf.mode: pf for pf in ensure_portfolios(session, OWNER, cfg, D0, create_twins=True)}
    assert set(pfs) == {"paper", "live", "cto", "live_sim", "cto_sim"}

    live = run_day(session, pfs["live"], cfg, D0)
    cto = run_day(session, pfs["cto"], cfg, D0)
    assert [p.snapshot["symbol"] for p in live.proposals] == ["SAN.PA"]
    assert [p.snapshot["symbol"] for p in cto.proposals] == ["ORCL"]
    assert cto.proposals[0].note.startswith("After the buy")
    assert cfg.fees_for("cto").cap_pct is None and cfg.fees_for("live").cap_pct == 0.005

    with pytest.raises(TradingError, match="not PEA-eligible"):
        apply_buy(session, pfs["live"], orcl, 1, 100, 0, D1, "manual", 90)
    apply_buy(session, pfs["cto"], san, 1, 100, 0, D1, "manual", 90)  # a CTO may hold anything


def test_post_close_runs_pea_then_us_job_runs_cto(auth_client, settings):
    from boursy.scheduler.jobs import PEA_MODES, run_trading

    s = new_session()
    cfg = load_app_settings(s, OWNER)
    cfg.portfolios.cto_enabled = True
    save_app_settings(s, OWNER, cfg)
    s.close()
    assert "cto" not in run_trading(settings, D0, PEA_MODES)
    assert run_trading(settings, D0, ("cto",)).startswith("owner cto:")


def test_twin_follows_the_proposals_the_user_ignores(auth_client, settings):
    """The user keeps a falling stock; the twin sells it. Repeated sells are notified once."""
    from boursy.db.models import Notification, Stock
    from boursy.scheduler.jobs import midday

    s = new_session()
    stock = s.scalar(select(Stock).where(Stock.symbol == "SAN.PA"))
    store_bars(s, stock, uptrend_with_pullback(D0))
    close = valuation_price(s, stock)
    cfg = auth_client.get("/api/settings").json()["settings"]
    cfg["portfolios"].update({"paper_enabled": False, "live_enabled": True, "live_capital": 10_000})
    cfg["risk"]["max_buys_per_day"] = 0
    assert auth_client.put("/api/settings", json=cfg).status_code == 200
    r = auth_client.post(
        "/api/portfolios/live/trades",
        json={"symbol": "SAN.PA", "side": "buy", "qty": 10, "price": close, "date": D0.isoformat()},
    )
    assert r.status_code == 201, r.text

    # The twin is copied on the first run: same cash, same position, nothing to compare yet.
    run_trading(settings, D0)
    pfs = {p["mode"]: p for p in auth_client.get("/api/portfolios").json()}
    assert pfs["live_sim"]["twin_of"] == "live" and pfs["live_sim"]["simulated"]
    assert pfs["live_sim"]["value"] == pfs["live"]["value"]
    assert pfs["live_sim"]["positions"][0]["qty"] == 10
    assert auth_client.post("/api/portfolios/live_sim/cash", json={"amount": 5}).status_code == 422

    # The stock falls through its stop and stays there: one sell proposal per session for both.
    low = close * 0.8
    for day in (D1, D2, D3):
        s.rollback()  # drop the read snapshot before writing
        add_bar(s, stock, day, low, low, low, low)
        run_trading(settings, day)
        low *= 0.95
    sells = auth_client.get("/api/proposals?mode=live").json()
    assert [p["status"] for p in sells if p["side"] == "sell"].count("expired") >= 1
    s.rollback()
    notes = s.scalars(select(Notification).where(Notification.kind == "proposal")).all()
    assert len(notes) == 1  # the same sell, proposed again after each expiry, is notified once

    # The twin sold at the open after the first proposal; the user still holds.
    twin = auth_client.get("/api/portfolios/live_sim").json()
    assert twin["positions"] == []
    assert len(auth_client.get("/api/portfolios/live").json()["positions"]) == 1
    cmp = auth_client.get("/api/portfolios/live/comparison").json()
    assert cmp["since"] == D0.isoformat()
    assert cmp["strategy"]["gain"] > cmp["mine"]["gain"]
    assert [pt["time"] for pt in cmp["series"]] == [d.isoformat() for d in (D0, D1, D2, D3)]
    assert cmp["series"][0]["strategy"] == 0
    assert auth_client.get("/api/portfolios/live_sim/comparison").json() == cmp

    # A deposit goes to both; restarting the twin copies the real portfolio again.
    assert auth_client.post("/api/portfolios/live/cash", json={"amount": 500}).status_code == 201
    assert auth_client.get("/api/portfolios/live_sim").json()["invested"] == 10_500
    r = auth_client.post("/api/portfolios/live_sim/reset", json={"confirm": "live_sim"})
    assert r.status_code == 200, r.text
    assert len(auth_client.get("/api/portfolios/live_sim").json()["positions"]) == 1
    assert midday(settings, None) == "0 alerts"  # no quote provider, and never an alert for the twin
    s.close()


def valuation_price(s, stock) -> float:
    from boursy.market import last_bar

    return last_bar(s, stock.id).close
