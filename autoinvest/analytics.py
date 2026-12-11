from datetime import datetime
import math
import pandas as pd


def premium(price, denominator):
    if price is None or denominator is None or denominator <= 0 or price <= 0:
        return None
    if not math.isfinite(price) or not math.isfinite(denominator):
        return None
    return price / denominator - 1


def close_iopv_premium(quote):
    if not quote or quote.get("freshness_status") != "fresh" or quote.get("quality_flags"):
        return None
    if quote.get("trading_status") != "trading" or not quote.get("market_price_time") or not quote.get("iopv_time"):
        return None
    if datetime.fromisoformat(quote["market_price_time"]) != datetime.fromisoformat(quote["iopv_time"]):
        return None
    return premium(quote.get("market_price"), quote.get("iopv"))


def nav_history(store, code, start=None):
    # Separate source versions; never concatenate different providers into a synthetic series.
    prices = [r for r in store.observations("daily_price", code)
              if r.get("quality") in ("fresh", "unverified_public_feed")]
    navs = store.observations("nav", code)
    if not prices or not navs:
        return []
    price_source = "qdiilens" if any(p["_provider"] == "qdiilens" for p in prices) else "tencent"
    nav_source = "qdiilens" if any(p["_provider"] == "qdiilens" for p in navs) else "eastmoney"
    pf = pd.DataFrame([p for p in prices if p["_provider"] == price_source and (not start or p["date"] >= start)])
    nf = pd.DataFrame([n for n in navs if n["_provider"] == nav_source])
    if pf.empty or nf.empty:
        return []
    frame = pf[["date", "close", "_first_seen_at"]].merge(nf[["date", "nav", "_first_seen_at"]],
            on="date", how="inner", suffixes=("_price", "_nav"), validate="one_to_one").sort_values("date")
    out = []
    for row in frame.to_dict("records"):
        p = premium(row["close"], row["nav"])
        if p is not None:
            out.append({"date": row["date"], "close": row["close"], "nav": row["nav"], "premium": p,
                        "basis": "same_date_close_nav_ex_post", "price_provider": price_source, "nav_provider": nav_source,
                        "available_at": max(row["_first_seen_at_price"], row["_first_seen_at_nav"])})
    return out


def instrument_history(store, code, start=None):
    """Outer union: OTC NAV-only series and ETF price-only dates are preserved."""
    prices=[r for r in store.observations('daily_price',code) if r.get('quality') in ('fresh','unverified_public_feed') and (not start or r['date']>=start)]
    navs=[r for r in store.observations('nav',code) if not start or r['date']>=start]
    def source(rows,preferred):
        return {r['date']:r for r in rows if r['_provider']==preferred} if any(r['_provider']==preferred for r in rows) else {r['date']:r for r in rows}
    p=source(prices,'qdiilens'); n=source(navs,'qdiilens'); out=[]
    p0=next((p[d]['close'] for d in sorted(p) if p[d].get('close')),None)
    n0=next((n[d]['nav'] for d in sorted(n) if n[d].get('nav')),None)
    for day in sorted(p.keys()|n.keys()):
        a,b=p.get(day,{}),n.get(day,{})
        x,y=a.get('close'),b.get('nav')
        out.append(dict(code=code,date=day,close=x,nav=y,premium=premium(x,y),price_index=x/p0*100 if x and p0 else None,nav_index=y/n0*100 if y and n0 else None,basis='same_date_close_nav_ex_post' if x and y else 'price_only' if x else 'nav_only',available_at=max(a.get('_first_seen_at',''),b.get('_first_seen_at',''))))
    return out
