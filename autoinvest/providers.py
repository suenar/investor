"""Public data adapters. Contract validation precedes normalization."""
import csv
import io
import math
import re
import time
import xml.etree.ElementTree as ET
import urllib.request
import urllib.error
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

SHANGHAI = ZoneInfo("Asia/Shanghai")
LENS = "https://qdiilens.com/v1"


def number(value, positive=False):
    if value is None or value == "" or value == "--" or value == ".":
        return None
    result = float(value)
    if not math.isfinite(result) or (positive and result <= 0):
        raise ValueError("invalid numeric value: " + str(value))
    return result


def valid_date(value):
    parsed = date.fromisoformat(value)
    if parsed > datetime.now(SHANGHAI).date():
        raise ValueError("source date is in the future: " + value)
    return value


class Client:
    def __init__(self, store, config):
        self.store, self.config = store, config["collection"]
        self.http = httpx.Client(timeout=self.config["timeout_seconds"], follow_redirects=True,
                                 headers={"User-Agent": "PortfolioTrace/0.1 personal research"})
        self.last_request = 0.0

    def close(self):
        self.http.close()

    def get(self, provider, url, as_json=True, headers=None):
        if provider == "fred":
            # FRED's CDN timed out with httpx on the target host; the public urllib
            # request was verified separately. Preserve the same audit/retry policy.
            for attempt in range(self.config["retry_count"] + 1):
                try:
                    time.sleep(self.config["request_interval_seconds"])
                    request = urllib.request.Request(url)
                    with urllib.request.urlopen(request, timeout=25) as response:
                        body = response.read()
                        raw = self.store.record_fetch(provider, response.url, body, response.status)
                    return body, raw
                except Exception as exc:
                    self.store.record_fetch(provider, url, error=type(exc).__name__ + ": " + str(exc))
                    if attempt == self.config["retry_count"]:
                        raise
                    time.sleep(2 ** attempt)
        for attempt in range(self.config["retry_count"] + 1):
            time.sleep(max(0, self.config["request_interval_seconds"] - (time.monotonic() - self.last_request)))
            self.last_request = time.monotonic()
            try:
                response = self.http.get(url, headers=headers)
            except httpx.RequestError as error:
                self.store.record_fetch(provider, url, error=str(error))
                if attempt == self.config["retry_count"]:
                    raise
                time.sleep(2 ** attempt)
                continue
            error = None if response.is_success else "HTTP " + str(response.status_code)
            data = None
            if response.is_success and as_json:
                try:
                    data = response.json()
                except ValueError:
                    error = "response is not JSON"
            raw = self.store.record_fetch(provider, str(response.url), response.content, response.status_code,
                                         error, data.get("meta") if isinstance(data, dict) else None)
            if response.status_code in (429, 500, 502, 503, 504) and attempt < self.config["retry_count"]:
                try:
                    delay = min(30, max(1, float(response.headers.get("Retry-After", 2 ** attempt))))
                except ValueError:
                    delay = 2 ** attempt
                time.sleep(delay)
                continue
            response.raise_for_status()
            if error:
                raise ValueError(error)
            if provider == "qdiilens":
                if not isinstance(data, dict) or data.get("meta", {}).get("is_mock") is not False:
                    raise ValueError("QDII Lens missing is_mock=false; rejected")
                if "data" not in data:
                    raise ValueError("QDII Lens envelope changed")
                data = data["data"]
            return (data if as_json else response.content), raw


def lens_history_records(code, history, start):
    if not isinstance(history, list) or not history:
        raise ValueError("empty or invalid history response")
    records, seen = [], set()
    for row in history:
        day = valid_date(row["trading_date"])
        if day in seen:
            raise ValueError("duplicate trading date")
        seen.add(day)
        if day < start:
            continue
        price, nav = number(row.get("close_price"), True), number(row.get("nav"), True)
        quality = row.get("quality_status", "unknown")
        if price is not None:
            records.append(("daily_price", code, day, {"date": day, "close": price, "currency": "CNY",
                            "adjustment": "none", "quality": quality, "source_url": "https://gu.qq.com"}))
        nd = row.get("nav_valuation_date")
        if nav is not None and nd:
            valid_date(nd)
            records.append(("nav", code, nd, {"date": nd, "nav": nav, "currency": "CNY",
                            "published_at": None, "provider_observed_at": None,
                            "authority": "official_republished", "source_url": "http://eid.csrc.gov.cn/fund/"}))
        # Historical IOPV has only a day label, not independently verified timestamps.
        # Preserve source values; do not manufacture synchronized quote times.
        records.append(("premium_source", code, day, row))
    return records


def lens_detail_records(code, detail):
    if detail["fund"]["code"] != code:
        raise ValueError("fund code mismatch")
    rows = [("profile", code, "profile", detail["fund"])]
    quote = detail.get("quote")
    if quote:
        valid_date(quote["trading_date"])
        if quote["price_basis"] != "close":
            raise ValueError("close endpoint returned different basis")
        number(quote.get("market_price"), True)
        number(quote.get("iopv"), True)
        rows.append(("close_quote", code, quote["trading_date"], quote))
    nav = detail.get("nav")
    if nav and nav.get("nav") is not None and nav.get("nav_valuation_date"):
        day = valid_date(nav["nav_valuation_date"])
        rows.append(("nav", code, day, {"date": day, "nav": number(nav["nav"], True), "currency": "CNY",
                     "published_at": nav.get("nav_published_at"), "provider_observed_at": nav.get("nav_observed_at"),
                     "authority": "official_republished", "source_url": (nav.get("source") or {}).get("url")}))
    rows.append(("subscription", code, "current", {"rules": detail.get("rules", [])}))
    for event in detail.get("events", []):
        rows.append(("event", code, event["id"], event))
    return rows


def lens_snapshot_records(document, codes):
    """Store provider-reported times verbatim; strategy validates synchronization later."""
    items=document['items']; rows=[]; seen=set()
    for item in items:
        code=item['code']
        if code not in codes or code in seen: raise ValueError('unexpected or duplicate snapshot code')
        seen.add(code)
        q=item.get('intraday')
        if q and q.get('price_time'):
            for key in ('price_time','iopv_time'):
                if q.get(key) and datetime.fromisoformat(q[key]).tzinfo is None: raise ValueError('snapshot timestamp requires timezone')
            price=number(q.get('price'),True); iopv=number(q.get('iopv'),True)
            rows.append(('intraday_iopv',code,q['price_time'],dict(q,price=price,iopv=iopv)))
        close=item.get('close')
        if close:
            valid_date(close['trading_date'])
            if close.get('price_basis')=='close' and close.get('code')==code:
                rows.append(('close_quote',code,close['trading_date'],close))
    if not seen: raise ValueError('empty snapshot')
    return rows


def lens_nav_records(code, history, start):
    if not isinstance(history, list) or not history:
        raise ValueError("NAV history empty or contract changed")
    rows, seen = [], set()
    for row in history:
        day = valid_date(row["valuation_date"])
        if day in seen:
            raise ValueError("duplicate NAV date")
        seen.add(day)
        nav = number(row.get("nav"), True)
        if nav is not None and day >= start:
            rows.append(("nav", code, day, {"date": day, "nav": nav, "currency": "CNY", "published_at": None,
                        "provider_observed_at": None, "authority": "official_republished",
                        "source_url": "http://eid.csrc.gov.cn/fund/"}))
    return rows


def tencent_history_records(code, document, start):
    symbol = ("sh" if code.startswith("5") else "sz") + code
    if document.get("code") != 0:
        raise ValueError("Tencent returned error")
    # Deliberately require unadjusted day; never accept qfqday/hfqday.
    rows = document["data"][symbol].get("day")
    if not rows:
        raise ValueError("unadjusted daily history missing")
    result = []
    today = datetime.now(SHANGHAI).date().isoformat()
    for row in rows:
        day = valid_date(row[0])
        if day < start or day >= today:
            continue  # A current-day kline may still be forming.
        op, close, high, low, volume = map(float, row[1:6])
        if min(op, close, low) <= 0 or high < max(op, close, low) or low > min(op, close) or volume < 0:
            raise ValueError("OHLC invariant failed")
        result.append(("daily_price", code, day, {"date": day, "open": op, "close": close, "high": high,
                      "low": low, "volume_lots": volume, "currency": "CNY", "adjustment": "none",
                      "quality": "unverified_public_feed", "source_url": "https://gu.qq.com"}))
    return result


def tencent_quote_records(body, expected):
    result = []
    for symbol, value in re.findall(r'v_((?:sh|sz)\d{6})="([^"]*)";', body.decode("gb18030")):
        fields = value.split("~")
        if len(fields) < 34 or fields[2] not in expected:
            continue
        code = fields[2]
        if symbol[2:] != code:
            raise ValueError("quote symbol mismatch")
        stamp = datetime.strptime(fields[30], "%Y%m%d%H%M%S").replace(tzinfo=SHANGHAI)
        valid_date(stamp.date().isoformat())
        price = number(fields[3], True)
        result.append(("live_quote", code, stamp.isoformat(), {"price": price, "price_time": stamp.isoformat(),
                      "currency": "CNY", "basis": "last_trade", "iopv": None,
                      "source_url": "https://qt.gtimg.cn/q=" + symbol,
                      "quality": "unverified_public_feed"}))
    if not result:
        raise ValueError("Tencent quote contract changed or no data")
    return result


def eastmoney_nav_records(code, document):
    if document.get("ErrCode") not in (0, None):
        raise ValueError("Eastmoney error: " + str(document.get("ErrMsg")))
    rows = (document.get("Data") or {}).get("LSJZList")
    if not rows:
        raise ValueError("NAV missing")
    out = []
    for r in rows:
        day = valid_date(r["FSRQ"])
        nav = number(r.get("DWJZ"), True)
        if nav is not None:
            out.append(("nav", code, day, {"date": day, "nav": nav, "currency": "CNY", "published_at": None,
                        "provider_observed_at": None, "authority": "third_party_republished",
                        "source_url": "https://fundf10.eastmoney.com/jjjz_" + code + ".html"}))
    return out


def ecb_records(body):
    root = ET.fromstring(body)
    out = []
    for cube in root.iter():
        if "time" not in cube.attrib:
            continue
        day = valid_date(cube.attrib["time"])
        rates = {x.attrib["currency"]: number(x.attrib["rate"], True) for x in cube if "currency" in x.attrib}
        rates["EUR"] = 1.0
        if "CNY" not in rates:
            raise ValueError("ECB CNY missing")
        for currency in ("USD", "EUR", "JPY", "GBP"):
            if currency in rates:
                pair = currency + "/CNY"
                out.append(("fx", pair, day, {"date": day, "base": currency, "quote": "CNY",
                            "rate": rates["CNY"] / rates[currency], "basis": "ECB_reference_cross_rate",
                            "source_url": "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"}))
    if not out:
        raise ValueError("ECB response has no rates")
    return out


def fred_records(body):
    reader = csv.DictReader(io.StringIO(body.decode("utf-8-sig")))
    if reader.fieldnames != ["observation_date", "NASDAQXNDX"]:
        raise ValueError("FRED contract changed")
    out = []
    for row in reader:
        value = number(row["NASDAQXNDX"], True)
        day = valid_date(row["observation_date"])
        if value is not None:
            out.append(("index", "NASDAQXNDX", day, {"date": day, "level": value, "currency": "USD",
                        "return_type": "gross_total_return", "source_url": "https://fred.stlouisfed.org/series/NASDAQXNDX"}))
    return out
