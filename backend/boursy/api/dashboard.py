"""Dashboard page: a grid of price charts for any Yahoo symbols (US stocks included) over one time range.

Chart data is fetched from the provider on demand and cached briefly; it is not stored, so symbols
outside the watchlist cost nothing to the nightly jobs.
"""

import threading
import time
from datetime import timedelta

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from boursy.api.auth import current_user, require_user
from boursy.appconfig import ChartRange, DashboardParams, load_app_settings, save_app_settings
from boursy.data.provider import DataError
from boursy.db.models import Stock, User
from boursy.db.session import get_db
from boursy.timeutil import utcnow
from boursy.universe import boursorama

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"], dependencies=[Depends(require_user)])

# Last N trading sessions, 5-minute bars (10 calendar days back covers weekends and holidays).
SESSION_RANGES = {"1d": 1, "2d": 2, "3d": 3}
# Calendar lookback in days and bar interval.
CALENDAR_RANGES = {
    "1w": (7, "15m"),
    "2w": (14, "30m"),
    "1m": (31, "60m"),
    "2m": (62, "60m"),
    "6m": (183, "1d"),
    "1y": (366, "1d"),
    "2y": (731, "1d"),
}
CACHE_TTL_INTRADAY_S = 120
CACHE_TTL_DAILY_S = 900

_cache: dict[tuple[str, str], tuple[float, dict]] = {}
_cache_lock = threading.Lock()


def _closes(provider, symbol: str, days: int, interval: str) -> pd.Series:
    fetch = getattr(provider, "chart_closes", None)
    if fetch is None:
        raise HTTPException(status_code=503, detail=f"The {provider.name} data provider has no chart data")
    return fetch(symbol, utcnow().replace(tzinfo=None) - timedelta(days=days), interval)


def build_chart(provider, symbol: str, rng: str) -> dict:
    """Points for one chart. The change is measured from the previous session's close for 1d-3d,
    from the first point otherwise."""
    if rng in SESSION_RANGES:
        interval = "5m"
        closes = _closes(provider, symbol, 10, interval)
        sessions = sorted(set(closes.index.date))
        keep = sessions[-SESSION_RANGES[rng] :]
        before = closes[closes.index.date < keep[0]]
        closes = closes[closes.index.date >= keep[0]]
        base = float(before.iloc[-1]) if len(before) else float(closes.iloc[0])
    else:
        days, interval = CALENDAR_RANGES[rng]
        closes = _closes(provider, symbol, days, interval)
        base = float(closes.iloc[0])
    last = float(closes.iloc[-1])
    return {
        "symbol": symbol,
        "range": rng,
        "interval": interval,
        # Naive exchange-local timestamps read as UTC: the chart axis then shows local market hours.
        "points": [{"time": int(ts.timestamp()), "value": round(float(v), 6)} for ts, v in closes.items()],
        "last": last,
        "change_pct": (last / base - 1) * 100 if base else None,
    }


def cached_chart(provider, symbol: str, rng: str) -> dict:
    key = (symbol, rng)
    ttl = CACHE_TTL_DAILY_S if CALENDAR_RANGES.get(rng, (0, ""))[1] == "1d" else CACHE_TTL_INTRADAY_S
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    try:
        chart = build_chart(provider, symbol, rng)
    except DataError as exc:
        raise HTTPException(status_code=422, detail=f"No chart data for {symbol}: {exc}") from exc
    with _cache_lock:
        _cache[key] = (now, chart)
    return chart


@router.get("")
def get_dashboard(db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    return load_app_settings(db, user.id).dashboard.model_dump(mode="json")


@router.put("")
def put_dashboard(
    body: DashboardParams, db: Session = Depends(get_db), user: User = Depends(current_user)
) -> dict:
    cfg = load_app_settings(db, user.id)
    cfg.dashboard = body
    save_app_settings(db, user.id, cfg)
    return body.model_dump(mode="json")


class ResolveIn(BaseModel):
    query: str = Field(min_length=1, max_length=500, description="Boursorama link or Yahoo symbol")


@router.post("/resolve")
def resolve(body: ResolveIn, request: Request, db: Session = Depends(get_db)) -> dict:
    """Turn a Boursorama / BoursoBank link or a Yahoo symbol into a dashboard item, checking Yahoo has data."""
    query = body.query.strip()
    if "/" in query:
        try:
            listing = boursorama.resolve(query)
            symbol, name = listing.yahoo_symbol, listing.name
        except boursorama.LinkError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    else:
        symbol = query.upper()
        stock = db.scalar(select(Stock).where(Stock.symbol == symbol))
        name = stock.name if stock else symbol
    cached_chart(request.app.state.provider, symbol, "1m")
    return {"symbol": symbol, "name": name}


@router.get("/chart/{symbol}")
def chart(symbol: str, request: Request, rng: ChartRange = Query("1m", alias="range")) -> dict:
    return cached_chart(request.app.state.provider, symbol.upper(), rng)
