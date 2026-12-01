"""Portfolios, positions, fills and valuation.

Each user has three portfolios at most: "paper" simulates the PEA, "live" is the real PEA and "cto" the real
compte-titres ordinaire. Both real ones are semi-automatic: the user places the orders and records fills.

Cash and P&L are in EUR. Prices, limits and stops are in the stock's own currency, converted with
the EUR rate at the time of the fill.
"""

from dataclasses import dataclass
from datetime import date

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from boursy.appconfig import AppSettings
from boursy.db.models import (
    CashMovement,
    EquitySnapshot,
    Portfolio,
    Position,
    Proposal,
    Stock,
    Trade,
)
from boursy.market import eur_per_unit, last_bar
from boursy.timeutil import utcnow

MODES = ("paper", "live", "cto")
NAMES = {"paper": "Paper (simulation)", "live": "PEA (live)", "cto": "CTO (live)"}


class TradingError(ValueError):
    pass


def is_pea(mode: str) -> bool:
    """The paper portfolio follows the PEA rules, since it simulates it."""
    return mode != "cto"


def may_hold(mode: str, stock: Stock) -> bool:
    return not is_pea(mode) or stock.pea_eligible


def get_portfolio(session: Session, user_id: int, mode: str) -> Portfolio | None:
    return session.scalar(select(Portfolio).where(Portfolio.user_id == user_id, Portfolio.mode == mode))


def create_portfolio(session: Session, user_id: int, mode: str, capital: float, today: date) -> Portfolio:
    pf = Portfolio(
        user_id=user_id, mode=mode, name=NAMES[mode], cash=capital, peak_value=capital, started_on=today
    )
    session.add(pf)
    session.flush()
    session.add(CashMovement(portfolio_id=pf.id, amount=capital, on=today, note="Starting capital"))
    session.commit()
    return pf


def is_untouched(session: Session, pf: Portfolio) -> bool:
    """True while the portfolio has no trade, position, proposal or cash movement besides its start."""
    for model in (Trade, Position, Proposal):
        if session.scalar(select(func.count(model.id)).where(model.portfolio_id == pf.id)):
            return False
    moves = session.scalar(select(func.count(CashMovement.id)).where(CashMovement.portfolio_id == pf.id))
    return moves <= 1


def apply_starting_capital(session: Session, pf: Portfolio, capital: float) -> bool:
    """Set a new starting capital on an untouched portfolio; return True when it changed."""
    if pf.cash == capital or not is_untouched(session, pf):
        return False
    pf.cash = pf.peak_value = capital
    start = session.scalar(select(CashMovement).where(CashMovement.portfolio_id == pf.id))
    if start is None:
        session.add(
            CashMovement(portfolio_id=pf.id, amount=capital, on=pf.started_on, note="Starting capital")
        )
    else:
        start.amount = capital
    # The curve so far only shows the old capital, flat.
    session.execute(delete(EquitySnapshot).where(EquitySnapshot.portfolio_id == pf.id))
    session.commit()
    return True


def ensure_portfolios(session: Session, user_id: int, cfg: AppSettings, today: date) -> list[Portfolio]:
    """Create the enabled portfolios that do not exist yet; return the enabled ones.

    A portfolio that exists but has not been used yet takes the configured starting capital.
    """
    out = []
    for mode, enabled, capital in (
        ("paper", cfg.portfolios.paper_enabled, cfg.portfolios.paper_capital),
        ("live", cfg.portfolios.live_enabled, cfg.portfolios.live_capital),
        ("cto", cfg.portfolios.cto_enabled, cfg.portfolios.cto_capital),
    ):
        pf = get_portfolio(session, user_id, mode)
        if pf is not None:
            apply_starting_capital(session, pf, capital)
        if not enabled:
            continue
        out.append(pf or create_portfolio(session, user_id, mode, capital, today))
    return out


def delete_portfolio(session: Session, pf: Portfolio) -> None:
    """Delete the portfolio with every trade, position, proposal and snapshot (children first)."""
    for model in (Trade, Proposal, EquitySnapshot, CashMovement):
        session.execute(delete(model).where(model.portfolio_id == pf.id))
    session.execute(delete(Position).where(Position.portfolio_id == pf.id))
    session.delete(pf)
    session.commit()


def reset_portfolio(session: Session, pf: Portfolio, capital: float, today: date) -> Portfolio:
    """Delete everything in the portfolio and start again."""
    user_id, mode = pf.user_id, pf.mode
    delete_portfolio(session, pf)
    return create_portfolio(session, user_id, mode, capital, today)


def open_positions(session: Session, pf: Portfolio) -> list[Position]:
    return list(
        session.scalars(
            select(Position)
            .where(Position.portfolio_id == pf.id, Position.status == "open")
            .order_by(Position.id)
        )
    )


def invested_capital(session: Session, pf: Portfolio, until: date | None = None) -> float:
    q = select(func.coalesce(func.sum(CashMovement.amount), 0.0)).where(CashMovement.portfolio_id == pf.id)
    if until:
        q = q.where(CashMovement.on <= until)
    return float(session.scalar(q))


@dataclass
class Valuation:
    value: float
    cash: float
    positions_value: float
    lines: list[dict]


def valuation(session: Session, pf: Portfolio) -> Valuation:
    lines = []
    total = 0.0
    for pos in open_positions(session, pf):
        stock = session.get(Stock, pos.stock_id)
        bar = last_bar(session, pos.stock_id)
        price = bar.close if bar else pos.avg_price
        fx = eur_per_unit(session, stock.currency)
        value = pos.qty * price * fx
        total += value
        lines.append(
            {
                "position": pos,
                "stock": stock,
                "price": price,
                "price_date": bar.date if bar else None,
                "value_eur": value,
                "fx": fx,
            }
        )
    return Valuation(pf.cash + total, pf.cash, total, lines)


def apply_buy(
    session: Session,
    pf: Portfolio,
    stock: Stock,
    qty: int,
    price: float,
    fees: float,
    day: date,
    source: str,
    stop: float,
    proposal: Proposal | None = None,
    note: str | None = None,
) -> Position:
    if qty <= 0 or price <= 0 or fees < 0:
        raise TradingError("Quantity and price must be positive, fees not negative")
    if not may_hold(pf.mode, stock):
        raise TradingError(f"{stock.symbol} is not PEA-eligible: record it in the CTO portfolio")
    fx = eur_per_unit(session, stock.currency)
    cost = qty * price * fx + fees
    pos = session.scalar(
        select(Position).where(
            Position.portfolio_id == pf.id, Position.stock_id == stock.id, Position.status == "open"
        )
    )
    if pos is None:
        pos = Position(
            portfolio_id=pf.id,
            stock_id=stock.id,
            qty=qty,
            avg_price=price,
            cost_eur=cost,
            opened_on=day,
            initial_stop=stop,
            stop=stop,
            highest_close=price,
        )
        session.add(pos)
        session.flush()
    else:
        pos.avg_price = (pos.avg_price * pos.qty + price * qty) / (pos.qty + qty)
        pos.qty += qty
        pos.cost_eur += cost
    pf.cash -= cost
    session.add(
        Trade(
            portfolio_id=pf.id,
            stock_id=stock.id,
            position_id=pos.id,
            proposal_id=proposal.id if proposal else None,
            side="buy",
            qty=qty,
            price=price,
            fees=fees,
            fx_rate=fx,
            executed_on=day,
            source=source,
            note=note,
        )
    )
    if proposal is not None:
        proposal.status, proposal.decided_at, proposal.position_id = "executed", utcnow(), pos.id
    return pos


def apply_sell(
    session: Session,
    pf: Portfolio,
    pos: Position,
    qty: int,
    price: float,
    fees: float,
    day: date,
    source: str,
    reason: str,
    proposal: Proposal | None = None,
    note: str | None = None,
) -> Trade:
    if qty <= 0 or price <= 0 or fees < 0:
        raise TradingError("Quantity and price must be positive, fees not negative")
    if qty > pos.qty:
        raise TradingError(f"Cannot sell {qty} shares, the position holds {pos.qty}")
    stock = session.get(Stock, pos.stock_id)
    fx = eur_per_unit(session, stock.currency)
    proceeds = qty * price * fx - fees
    cost_part = pos.cost_eur * qty / pos.qty
    pnl = proceeds - cost_part
    pos.cost_eur -= cost_part
    pos.qty -= qty
    pos.realized_pnl_eur += pnl
    if reason in ("exhaustion", "event_protection"):
        pos.half_sold = True
    if pos.qty == 0:
        pos.status, pos.closed_on, pos.exit_reason = "closed", day, reason
        pos.cost_eur = 0.0
    pf.cash += proceeds
    trade = Trade(
        portfolio_id=pf.id,
        stock_id=stock.id,
        position_id=pos.id,
        proposal_id=proposal.id if proposal else None,
        side="sell",
        qty=qty,
        price=price,
        fees=fees,
        fx_rate=fx,
        executed_on=day,
        source=source,
        realized_pnl_eur=round(pnl, 2),
        note=note,
    )
    session.add(trade)
    if proposal is not None:
        proposal.status, proposal.decided_at = "executed", utcnow()
    return trade


def record_cash(session: Session, pf: Portfolio, amount: float, day: date, note: str | None) -> None:
    if amount == 0:
        raise TradingError("Amount must not be zero")
    if pf.cash + amount < 0:
        raise TradingError("Not enough cash for this withdrawal")
    pf.cash += amount
    pf.peak_value += max(amount, 0)
    session.add(CashMovement(portfolio_id=pf.id, amount=amount, on=day, note=note))
    session.commit()


def snapshot_equity(session: Session, pf: Portfolio, day: date) -> Valuation:
    val = valuation(session, pf)
    row = session.get(EquitySnapshot, (pf.id, day))
    invested = invested_capital(session, pf, day)
    if row is None:
        session.add(
            EquitySnapshot(portfolio_id=pf.id, date=day, value=val.value, cash=val.cash, invested=invested)
        )
    else:
        row.value, row.cash, row.invested = val.value, val.cash, invested
    session.commit()
    return val
