"""Resolve a Boursorama / BoursoBank quote link (e.g. https://bourse.boursobank.com/cours/1rPMEDCL/)
into the fields needed to add a stock: Yahoo symbol, name, country and PEA eligibility.

The quote page carries an analytics data layer with the ISIN, the ticker, the market label and the
eligible accounts, which is more stable than the visible markup.
"""

import html
import json
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

ALLOWED_HOSTS = ("boursorama.com", "boursobank.com")
FETCH_TIMEOUT_S = 10.0
USER_AGENT = "Mozilla/5.0 (compatible; Boursy)"

# Boursorama market label (lowercased substring) -> Yahoo symbol suffix. Order matters: first match wins.
MARKET_SUFFIX = (
    ("paris", "PA"),
    ("amsterdam", "AS"),
    ("bruxelles", "BR"),
    ("brussels", "BR"),
    ("lisbon", "LS"),
    ("xetra", "DE"),
    ("milan", "MI"),
    ("madrid", "MC"),
    ("copenhag", "CO"),
    ("stockholm", "ST"),
    ("helsinki", "HE"),
    # US listings have no suffix on Yahoo. Not PEA-eligible: the watchlist refuses them, the dashboard takes them.
    ("nyse", ""),
    ("nasdaq", ""),
)


class LinkError(ValueError):
    """The link is not a supported Boursorama quote page, or the page could not be read."""


@dataclass(frozen=True)
class Listing:
    isin: str
    ticker: str
    name: str
    market: str
    eligibility: tuple[str, ...]
    is_tracker: bool

    @property
    def country(self) -> str:
        return self.isin[:2]

    @property
    def pea_eligible(self) -> bool:
        return "PEA" in self.eligibility

    @property
    def yahoo_symbol(self) -> str:
        label = self.market.lower()
        for needle, suffix in MARKET_SUFFIX:
            if needle in label:
                ticker = self.ticker.replace(" ", "-")
                return f"{ticker}.{suffix}" if suffix else ticker
        raise LinkError(f"Market {self.market!r} is not supported yet")


def check_url(url: str) -> str:
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not any(
        host == h or host.endswith("." + h) for h in ALLOWED_HOSTS
    ):
        raise LinkError("Not a Boursorama or BoursoBank link")
    if "/cours/" not in parts.path:
        raise LinkError("Not a quote page: the link should contain /cours/")
    return parts._replace(scheme="https").geturl()


def fetch_page(url: str) -> str:
    url = check_url(url)
    try:
        resp = httpx.get(
            url, follow_redirects=True, timeout=FETCH_TIMEOUT_S, headers={"User-Agent": USER_AGENT}
        )
    except httpx.HTTPError as exc:
        raise LinkError(f"Could not load the page: {exc}") from exc
    check_url(str(resp.url))  # redirects must stay on Boursorama
    if resp.status_code != 200:
        raise LinkError(f"Could not load the page (HTTP {resp.status_code})")
    return resp.text


def _field(page: str, key: str) -> str | None:
    m = re.search(rf'"{key}":("(?:[^"\\]|\\.)*"|\[[^\]]*\])', page)
    return m.group(1) if m else None


def parse_page(page: str) -> Listing:
    code_isin = _field(page, "fv_code_isin")
    if code_isin is None:
        raise LinkError("No quote found on this page")
    isin, _, ticker = json.loads(code_isin).partition("_")
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", isin) or not ticker:
        raise LinkError(f"Unexpected quote code {code_isin}")

    market = json.loads(_field(page, "fv_bourse_label") or '""')
    elig_raw = _field(page, "fv_eligibilite")
    eligibility = tuple(json.loads(elig_raw)) if elig_raw else ()
    symb = json.loads(_field(page, "fv_symb_societe") or '""')

    m = re.search(r'c-faceplate__company-link[^>]*title="Cours ([^"]+)"', page)
    name = html.unescape(m.group(1)).strip() if m else ticker
    if name.isupper():
        name = name.title()

    return Listing(
        isin=isin,
        ticker=ticker,
        name=name,
        market=market,
        eligibility=eligibility,
        is_tracker=symb.startswith("1rT"),  # Euronext Paris ETF codes
    )


def resolve(url: str) -> Listing:
    return parse_page(fetch_page(url))
