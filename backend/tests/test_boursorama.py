import pytest

from boursy.universe import boursorama
from boursy.universe.boursorama import LinkError, check_url, parse_page


def quote_page(code_isin: str, symb: str, market: str, eligibility: str, title: str) -> str:
    """Minimal copy of the parts of a Boursorama quote page the parser reads."""
    return (
        f'<a class="c-faceplate__company-link" href="/cours/{symb}/" title="Cours {title}">x</a>'
        f'<script>var dl = {{"fv_code_isin":"{code_isin}","fv_symb_societe":"{symb}",'
        f'"fv_eligibilite":{eligibility},"fv_bourse_label":"{market}"}};</script>'
    )


MEDCL = quote_page("FR0004065605_MEDCL", "1rPMEDCL", "Euronext Paris", '["PEAPME","PEA"]', "MEDINCELL")
WPEA = quote_page(
    "IE0002XZSHO1_WPEA",
    "1rTWPEA",
    "Euronext Paris",
    '["PEA"]',
    "iShares MSCI World Swap PEA UCITS ETF EUR (Acc)",
)
MERCK = quote_page("DE0006599905_MRK", "1zMRK", "XETRA", "[]", "MERCK")
BAYER = quote_page("DE000BAY0017_BAYN", "1zBAYN", "XETRA", "[]", "BAYER")


def test_parse_stock():
    listing = parse_page(MEDCL)
    assert listing.isin == "FR0004065605"
    assert listing.yahoo_symbol == "MEDCL.PA"
    assert listing.name == "Medincell"
    assert listing.country == "FR"
    assert listing.pea_eligible and not listing.is_tracker


def test_parse_tracker_keeps_name_case():
    listing = parse_page(WPEA)
    assert listing.yahoo_symbol == "WPEA.PA"
    assert listing.name.startswith("iShares MSCI World")
    assert listing.country == "IE" and listing.pea_eligible and listing.is_tracker


def test_parse_other_market():
    listing = parse_page(MERCK)
    assert listing.yahoo_symbol == "MRK.DE"
    assert not listing.pea_eligible


def test_unsupported_market():
    page = quote_page("JP3633400001_7203", "7203", "TOKYO", "[]", "TOYOTA")
    with pytest.raises(LinkError, match="not supported"):
        parse_page(page).yahoo_symbol  # noqa: B018


def test_page_without_quote():
    with pytest.raises(LinkError):
        parse_page("<html>nothing here</html>")


@pytest.mark.parametrize(
    "url",
    [
        "https://bourse.boursobank.com/cours/1rPMEDCL/",
        "https://www.boursorama.com/bourse/trackers/cours/1rTWPEA/",
        "  http://boursorama.com/cours/1rPMEDCL/ ",
    ],
)
def test_check_url_accepts_quote_links(url):
    assert check_url(url).startswith("https://")


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/cours/1rPMEDCL/",
        "https://boursorama.com.evil.example/cours/x/",
        "file:///etc/passwd",
        "https://www.boursorama.com/bourse/actualites/",
    ],
)
def test_check_url_rejects_other_links(url):
    with pytest.raises(LinkError):
        check_url(url)


def test_add_from_link(auth_client, monkeypatch):
    monkeypatch.setattr(boursorama, "fetch_page", lambda url: WPEA)
    r = auth_client.post(
        "/api/stocks/from-link", json={"url": "https://bourse.boursobank.com/cours/1rTWPEA/"}
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["symbol"] == "WPEA.PA" and body["bucket"] == "core" and body["pea_eligible"]

    again = auth_client.post(
        "/api/stocks/from-link", json={"url": "https://bourse.boursobank.com/cours/1rTWPEA/"}
    )
    assert again.status_code == 409


def test_add_from_link_seeded_stock_conflicts(auth_client, monkeypatch):
    monkeypatch.setattr(boursorama, "fetch_page", lambda url: MEDCL)
    r = auth_client.post(
        "/api/stocks/from-link", json={"url": "https://bourse.boursobank.com/cours/1rPMEDCL/"}
    )
    assert r.status_code == 409


def test_add_from_link_without_yahoo_data(auth_client, monkeypatch, provider):
    provider.fail.add("BAYN.DE")
    monkeypatch.setattr(boursorama, "fetch_page", lambda url: BAYER)
    r = auth_client.post("/api/stocks/from-link", json={"url": "https://bourse.boursobank.com/cours/1zBAYN/"})
    assert r.status_code == 422 and "BAYN.DE" in r.json()["detail"]


def test_add_from_bad_link(auth_client):
    r = auth_client.post("/api/stocks/from-link", json={"url": "https://example.com/cours/x/"})
    assert r.status_code == 422
