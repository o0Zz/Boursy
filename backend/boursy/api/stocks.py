"""Stock universe, bars and indicators."""

import math
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from boursy.api.auth import current_user, require_user
from boursy.data.provider import DataError
from boursy.data.service import load_bars
from boursy.db.models import AIReview, Portfolio, Position, Proposal, Stock, StockEvent, Trade, User
from boursy.db.session import get_db
from boursy.indicators.core import INDICATOR_COLUMNS, compute_all, snapshot, trend_label
from boursy.timeutil import to_iso_utc, utcnow
from boursy.trading.portfolio import TWIN_OF
from boursy.universe import boursorama
from boursy.universe.seed import make_stock

router = APIRouter(prefix="/api/stocks", tags=["stocks"], dependencies=[Depends(require_user)])

# Enough history for SMA200 to be defined on the latest bar.
SUMMARY_BARS = 260
# Extra bars loaded before the requested window so indicators are warmed up.
WARMUP_BARS = 250


def stock_out(stock: Stock) -> dict:
    return {
        "symbol": stock.symbol,
        "name": stock.name,
        "country": stock.country,
        "exchange": stock.exchange,
        "currency": stock.currency,
        "bucket": stock.bucket,
        "pea_eligible": stock.pea_eligible,
        "active": stock.active,
        "notes": stock.notes,
        "last_full_refresh": to_iso_utc(stock.last_full_refresh),
        "last_error": stock.last_error,
    }


def research(session: Session, stock: Stock, user_id: int) -> dict:
    """Latest AI score, the user's last signal and holdings, next event, for the watchlist."""
    review = session.scalar(
        select(AIReview)
        .where(AIReview.stock_id == stock.id, AIReview.ok.is_(True), AIReview.score.is_not(None))
        .order_by(AIReview.id.desc())
        .limit(1)
    )
    prop = session.scalar(
        select(Proposal)
        .join(Portfolio, Portfolio.id == Proposal.portfolio_id)
        .where(Proposal.stock_id == stock.id, Portfolio.user_id == user_id)
        .order_by(Proposal.id.desc())
        .limit(1)
    )
    event = session.scalar(
        select(StockEvent)
        .where(StockEvent.stock_id == stock.id, StockEvent.date >= utcnow().date())
        .order_by(StockEvent.date)
        .limit(1)
    )
    held = session.scalars(
        select(Portfolio.mode)
        .join(Position, Position.portfolio_id == Portfolio.id)
        .where(
            Position.stock_id == stock.id,
            Position.status == "open",
            Portfolio.user_id == user_id,
            Portfolio.mode.not_in(TWIN_OF),  # the twin's holdings are not the user's
        )
    ).all()
    return {
        "ai": (
            {
                "score": review.score,
                "summary": review.summary,
                "task": review.task,
                "date": to_iso_utc(review.created_at),
            }
            if review
            else None
        ),
        "last_signal": (
            {"side": prop.side, "rule": prop.rule, "date": prop.created_on.isoformat(), "status": prop.status}
            if prop
            else None
        ),
        "next_event": (
            {"date": event.date.isoformat(), "kind": event.kind, "title": event.title, "binary": event.binary}
            if event
            else None
        ),
        "held_in": sorted(set(held)),
    }


def summarize(session: Session, stock: Stock, user_id: int) -> dict:
    raw = load_bars(session, stock.id, limit=SUMMARY_BARS)
    extra = research(session, stock, user_id)
    if raw.empty:
        return {**stock_out(stock), **extra, "snapshot": None, "trend": "n/a"}
    snap = snapshot(compute_all(raw), raw)
    return {**stock_out(stock), **extra, "snapshot": snap, "trend": trend_label(snap)}


def get_stock_or_404(session: Session, symbol: str) -> Stock:
    stock = session.scalar(select(Stock).where(Stock.symbol == symbol.upper()))
    if stock is None:
        raise HTTPException(status_code=404, detail=f"Unknown stock {symbol}")
    return stock


@router.get("")
def list_stocks(db: Session = Depends(get_db), user: User = Depends(current_user)) -> list[dict]:
    stocks = db.scalars(select(Stock).order_by(Stock.bucket, Stock.name)).all()
    return [summarize(db, s, user.id) for s in stocks]


class StockIn(BaseModel):
    symbol: str = Field(min_length=3, max_length=32)
    name: str = Field(min_length=1, max_length=128)
    country: str = Field(min_length=2, max_length=2)
    bucket: Literal["core", "growth"]


@router.post("", status_code=201)
def add_stock(body: StockIn, db: Session = Depends(get_db)) -> dict:
    if db.scalar(select(Stock).where(Stock.symbol == body.symbol.upper())):
        raise HTTPException(status_code=409, detail="Stock already exists")
    try:
        stock = make_stock(body.symbol, body.name, body.country, body.bucket)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    db.add(stock)
    db.commit()
    return stock_out(stock)


class LinkIn(BaseModel):
    url: str = Field(min_length=10, max_length=500)


@router.post("/from-link", status_code=201)
def add_stock_from_link(body: LinkIn, request: Request, db: Session = Depends(get_db)) -> dict:
    """Add a stock from a Boursorama / BoursoBank quote link."""
    try:
        listing = boursorama.resolve(body.url)
        symbol = listing.yahoo_symbol
    except boursorama.LinkError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if db.scalar(select(Stock).where(Stock.symbol == symbol)):
        raise HTTPException(status_code=409, detail=f"{listing.name} ({symbol}) is already in the watchlist")
    bucket = "core" if listing.is_tracker else "growth"
    exchange = "XNAS" if "nasdaq" in listing.market.lower() else None
    try:
        stock = make_stock(symbol, listing.name, listing.country, bucket, exchange)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    # Boursorama knows the eligible accounts; a US listing is never PEA-eligible.
    stock.pea_eligible = listing.pea_eligible and stock.currency != "USD"

    today = utcnow().date()
    try:
        request.app.state.provider.daily_bars(symbol, today - timedelta(days=14), today)
    except DataError as exc:
        raise HTTPException(status_code=422, detail=f"No Yahoo data for {symbol}: {exc}") from exc
    db.add(stock)
    db.commit()
    return stock_out(stock)


class StockPatch(BaseModel):
    active: bool | None = None
    bucket: Literal["core", "growth"] | None = None
    notes: str | None = None


@router.patch("/{symbol}")
def update_stock(symbol: str, body: StockPatch, db: Session = Depends(get_db)) -> dict:
    stock = get_stock_or_404(db, symbol)
    for key, value in body.model_dump(exclude_unset=True).items():
        setattr(stock, key, value)
    db.commit()
    return stock_out(stock)


@router.get("/{symbol}")
def get_stock(symbol: str, db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    return summarize(db, get_stock_or_404(db, symbol), user.id)


def _clean(value: float) -> float | None:
    return None if value is None or math.isnan(value) else round(float(value), 6)


@router.get("/{symbol}/bars")
def get_bars(symbol: str, days: int = Query(365, ge=20, le=3000), db: Session = Depends(get_db)) -> dict:
    """Adjusted daily bars with indicators for the last `days` trading days."""
    stock = get_stock_or_404(db, symbol)
    raw = load_bars(db, stock.id, limit=days + WARMUP_BARS)
    if raw.empty:
        return {"symbol": stock.symbol, "bars": []}
    ind = compute_all(raw).tail(days)
    cols = ["open", "high", "low", "close", *INDICATOR_COLUMNS]
    bars = [
        {"time": d.isoformat(), "volume": int(row["volume"]), **{c: _clean(row[c]) for c in cols}}
        for d, row in ind.iterrows()
    ]
    return {"symbol": stock.symbol, "currency": stock.currency, "bars": bars}


@router.get("/{symbol}/trades")
def stock_trades(
    symbol: str, db: Session = Depends(get_db), user: User = Depends(current_user)
) -> list[dict]:
    """The user's fills on this stock in each of their portfolios, for the chart markers."""
    stock = get_stock_or_404(db, symbol)
    rows = db.execute(
        select(Trade, Portfolio.mode)
        .join(Portfolio, Portfolio.id == Trade.portfolio_id)
        .where(Trade.stock_id == stock.id, Portfolio.user_id == user.id, Portfolio.mode.not_in(TWIN_OF))
        .order_by(Trade.executed_on)
    ).all()
    return [
        {
            "date": t.executed_on.isoformat(),
            "side": t.side,
            "qty": t.qty,
            "price": t.price,
            "mode": mode,
            "realized_pnl_eur": t.realized_pnl_eur,
        }
        for t, mode in rows
    ]
