"""Lecture des réponses des fournisseurs. Les exemples JSON sont de vraies réponses relevées le 17/12/2026."""
import json
from datetime import datetime, timedelta, timezone

import httpx
import pandas as pd
import pytest

from app.data import binance, yahoo
from app.data.base import DataError, NotFound, RateLimited
from app.data.service import decode, encode

from .fakes import walk

KLINES = [[1797465600000, "44038.32000000", "45363.00000000", "43869.14000000", "45107.17000000", "4923.70505000", 1797479999999, "220443779.88017640", 971671, "2919.57911000", "130719363.73134970", "0"],
          [1797480000000, "45107.17000000", "45338.25000000", "44922.97000000", "45222.96000000", "3117.48977000", 1797494399999, "140645726.57856370", 527572, "1951.61075000", "88049264.35709960", "0"],
          [1797494400000, "45222.96000000", "45295.59000000", "44795.89000000", "45140.58000000", "1953.91012000", 1797508799999, "87963616.62944000", 364446, "976.60466000", "43973995.62964900", "0"]]
TICKER = {"symbol": "BTCUSDT", "lastPrice": "45144.97000000", "openPrice": "44032.08000000", "quoteVolume": "1463339963.48714860", "openTime": 1797415989001, "closeTime": 1797502389001}
CHART = {"chart": {"result": [{"meta": {
    "currency": "EUR", "symbol": "MC.PA", "exchangeName": "PAR", "fullExchangeName": "Paris", "instrumentType": "EQUITY", "firstTradeDate": 946886400, "regularMarketTime": 1797501314,
    "hasPrePostMarketData": False, "gmtoffset": 3600, "timezone": "CET", "exchangeTimezoneName": "Europe/Paris", "regularMarketPrice": 360.9, "regularMarketChangePercent": 0.895,
    "chartPreviousClose": 357.7, "priceHint": 2, "currentTradingPeriod": {k: {"timezone": "CET", "start": a, "end": b, "gmtoffset": 3600} for k, a, b in (
        ("pre", 1797494400, 1797494400), ("regular", 1797494400, 1797525000), ("post", 1797525000, 1797525000))},
    "dataGranularity": "1d", "range": "2d", "validRanges": ["1d", "5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "ytd", "max"]},
    "timestamp": [1797408000, 1797494400], "indicators": {"quote": [{"open": [365.04998779296875, 359.45001220703125], "low": [357.1499938964844, 357.95001220703125],
        "close": [357.70001220703125, 360.8999938964844], "volume": [873286, 111742], "high": [366.1499938964844, 362.8999938964844]}],
        "adjclose": [{"adjclose": [357.70001220703125, 360.8999938964844]}]}}], "error": None}}
NOW = datetime.fromtimestamp(1797502218, tz=timezone.utc)


@pytest.fixture
def at(monkeypatch):
    def set_(t):
        monkeypatch.setattr(binance, "utcnow", lambda: t)
        monkeypatch.setattr(yahoo, "utcnow", lambda: t)
    set_(NOW)
    return set_


def client(handler):
    return httpx.Client(base_url="https://test", transport=httpx.MockTransport(handler))


def test_binance_ecarte_la_bougie_en_cours(at):
    b = binance.BinanceProvider(client(lambda r: httpx.Response(200, json=KLINES)))
    cs = b.candles("BTCUSDT", "4h", 3)
    assert len(cs.df) == 2 and cs.df["close"].iloc[-1] == 45222.96  # la troisième n'est pas terminée
    assert cs.quote.price == 45140.58 and cs.quote.realtime


def test_binance_cours_date(at):
    b = binance.BinanceProvider(client(lambda r: httpx.Response(200, json=TICKER)))
    at(datetime.fromtimestamp(1797502390, tz=timezone.utc))
    q = b.quote("BTCUSDT")
    assert q.price == 45144.97 and q.as_of.timestamp() == pytest.approx(1797502389.001) and q.price / q.prev_close - 1 == pytest.approx(0.02527, abs=1e-4)


@pytest.mark.parametrize("code,exc", [(429, RateLimited), (418, RateLimited), (400, NotFound), (451, DataError), (500, DataError)])
def test_binance_erreurs(at, code, exc):
    b = binance.BinanceProvider(client(lambda r: httpx.Response(code, json={}, headers={"retry-after": "7"})))
    with pytest.raises(exc) as e:
        b.quote("BTCUSDT")
    if exc is RateLimited:
        assert e.value.retry_after == 7


def test_binance_decouverte_filtre(at):
    at(datetime.fromtimestamp(1797502400, tz=timezone.utc))
    rows = [TICKER | {"symbol": s, "quoteVolume": v} for s, v in (("ETHUSDT", "9"), ("BTCUSDT", "99"), ("USDCUSDT", "999"), ("BTCEUR", "99"), ("DEADUSDT", "0"))]
    b = binance.BinanceProvider(client(lambda r: httpx.Response(200, json=rows)))
    assert [a.symbol for a in b.discover()] == ["BTCUSDT", "ETHUSDT"]


def test_kraken(at):
    t = int(NOW.timestamp()) // 14400 * 14400
    rows = [[t - 14400, "1", "3", "0.5", "2", "1.5", "10", 5], [t, "2", "2.5", "1.9", "2.2", "2", "4", 2]]
    k = binance.KrakenProvider(client(lambda r: httpx.Response(200, json={"error": [], "result": {"XBTUSDT": rows, "last": t}})))
    cs = k.candles("BTCUSDT", "4h", 10)
    assert len(cs.df) == 1 and cs.df["volume"].iloc[0] == 10 and cs.quote.price == 2.2
    k = binance.KrakenProvider(client(lambda r: httpx.Response(200, json={"error": ["EQuery:Unknown asset pair"]})))
    with pytest.raises(NotFound):
        k.quote("BTCUSDT")


@pytest.fixture
def yf_json(monkeypatch):
    """Remplace uniquement le transport réseau de yfinance : toute son analyse reste exécutée."""
    from yfinance.data import YfData

    class R:
        status_code, text, url = 200, "ok", "https://query1.finance.yahoo.com"

        def __init__(self, d):
            self.d = d

        def json(self):
            return json.loads(json.dumps(self.d))

        def raise_for_status(self):
            pass
    box = {"d": CHART}
    monkeypatch.setattr(YfData, "get", lambda self, url, params=None, timeout=30: R(box["d"]))
    monkeypatch.setattr(YfData, "cache_get", lambda self, url, params=None, timeout=30: R(box["d"]))
    import yfinance as yf
    monkeypatch.setattr(yf.Ticker, "_get_ticker_tz", lambda self, *a, **k: "Europe/Paris", raising=False)
    return box


def test_yahoo_cours_differe_et_bougie_en_cours(at, yf_json):
    cs = yahoo.YahooProvider().candles("MC.PA", "1d", 5)
    q = cs.quote
    assert q.price == 360.9 and q.currency == "EUR" and not q.realtime and q.market_open
    assert q.age_seconds == pytest.approx(904, abs=1)  # quinze minutes de retard, constatées et non supposées
    assert len(cs.df) == 1 and cs.df["close"].iloc[0] == pytest.approx(357.70001)
    assert str(cs.df.index[0]) == "2026-12-16 00:00:00+00:00"  # date locale de la séance
    assert q.price / q.prev_close - 1 == pytest.approx(0.00895, abs=1e-4)


def test_yahoo_bougie_gardee_apres_la_cloture(at, yf_json):
    at(datetime.fromtimestamp(1797525000, tz=timezone.utc) + timedelta(hours=1))
    cs = yahoo.YahooProvider().candles("MC.PA", "1d", 5)
    assert len(cs.df) == 2 and cs.quote.market_open is False


def test_yahoo_limite_de_requetes(monkeypatch):
    import yfinance as yf
    from yfinance.exceptions import YFRateLimitError

    def boom(*a, **k):
        raise YFRateLimitError()
    monkeypatch.setattr(yf.Ticker, "history", boom)
    with pytest.raises(RateLimited):
        yahoo.YahooProvider().quote("AAPL")


def test_requetes_de_decouverte_valides(monkeypatch):
    """Les filtres du screener sont vérifiés par yfinance dès leur construction."""
    import yfinance as yf
    seen = []
    monkeypatch.setattr(yf, "screen", lambda q, **k: seen.append(q) or {"quotes": [{"symbol": "MC.PA", "quoteType": "EQUITY", "currency": "EUR", "regularMarketPrice": 360.9,
                        "averageDailyVolume3Month": 500000, "longName": "LVMH", "regularMarketTime": 1797501314, "marketState": "REGULAR"}]})
    y = yahoo.YahooProvider()
    y.limiter.rate = 1e6
    for r in yahoo.REGIONS:
        assert y.discover_region(r)[0].turnover == pytest.approx(360.9 * 500000)
    assert all(n in yf.PREDEFINED_SCREENER_QUERIES for n in yahoo.STOCK_SCREENS + yahoo.ETF_SCREENS)


def test_cache_des_bougies_sans_perte():
    df = walk("CACHE", "1d", 800)
    pd.testing.assert_frame_equal(decode(encode(df)), df, check_freq=False, check_index_type=False)


def test_yahoo_division(monkeypatch):
    import yfinance as yf
    idx = pd.DatetimeIndex(["2026-12-10", "2026-12-14"]).tz_localize("America/New_York")
    monkeypatch.setattr(yf.Ticker, "history", lambda self, **k: pd.DataFrame({"Close": [1, 1], "Stock Splits": [3.0, 2.0]}, index=idx))
    y = yahoo.YahooProvider()
    assert y.split_ratio("X", datetime(2026, 12, 12, tzinfo=timezone.utc)) == 2.0
    assert y.split_ratio("X", datetime(2026, 12, 15, tzinfo=timezone.utc)) == 1.0
