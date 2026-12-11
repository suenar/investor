import fcntl
import json
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from urllib.parse import urlencode

from .providers import (Client, LENS, SHANGHAI, ecb_records, eastmoney_nav_records,
                        fred_records, lens_detail_records, lens_history_records, lens_nav_records,
                        tencent_history_records, tencent_quote_records)
from .store import now_iso
from .account import registry
from .providers import lens_snapshot_records


@contextmanager
def writer_lock(store):
    with (store.directory / "collector.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("已有采集任务正在运行")
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def collect(store, config, mode="daily", backfill=False, schedule_key=None):
    with writer_lock(store):
        ident = uuid.uuid4().hex
        with store.connect() as db:
            if schedule_key and db.execute("SELECT 1 FROM runs WHERE schedule_key=?", (schedule_key,)).fetchone():
                return {"status": "already_run", "schedule_key": schedule_key}
            db.execute("INSERT INTO runs(id,started_at,status,schedule_key) VALUES (?,?,?,?)",
                       (ident, now_iso(), "running", schedule_key))
        client, errors, successes, inserted = Client(store, config), [], [], 0

        def ingest(label, provider, url, parser, as_json=True, headers=None):
            nonlocal inserted
            try:
                data, raw = client.get(provider, url, as_json, headers)
                records = parser(data)
                inserted += store.put_many(records, raw)
                successes.append(label)
                return data
            except Exception as exc:
                errors.append({"task": label, "error": type(exc).__name__ + ": " + str(exc)[:220]})
                return None

        def ingest_nav_pages(code, start, end, crosscheck=False):
            nonlocal inserted
            try:
                page, seen_dates = 1, set()
                while True:
                    url = "https://api.fund.eastmoney.com/f10/lsjz?" + urlencode({"fundCode": code,
                          "pageIndex": page, "pageSize": 20, "startDate": start, "endDate": end})
                    document, raw = client.get("eastmoney", url, headers={"Referer": "https://fundf10.eastmoney.com/"})
                    records = eastmoney_nav_records(code, document)
                    dates = {r[2] for r in records}
                    if dates & seen_dates:
                        raise ValueError("净值分页重复，拒绝将不完整历史标为成功")
                    seen_dates.update(dates)
                    inserted += store.put_many(records, raw)
                    if crosscheck or page * 20 >= document["TotalCount"]:
                        break
                    page += 1
                    if page > 200:
                        raise ValueError("净值分页超出安全上限，缩小回补区间")
                successes.append(code + " 天天基金净值")
            except Exception as exc:
                errors.append({"task": code + " 天天基金净值", "error": type(exc).__name__ + ": " + str(exc)[:220]})

        try:
            codes = config["collection"]["codes"]
            catalog = ingest("基金目录", "qdiilens", LENS + "/funds",
                             lambda data: [("profile", r["code"], "profile", r) for r in data])
            profiles = {r["code"]: r for r in catalog or store.observations("profile") if "code" in r}
            start = config["collection"]["history_start"]
            if not backfill:
                start = max(start, (datetime.now(SHANGHAI).date() - timedelta(days=14)).isoformat())
            today = datetime.now(SHANGHAI).date().isoformat()
            listed = []
            instruments=registry(config)
            for code in codes:
                # OTC product kinds are explicit; code prefixes alone are insufficient.
                otc = profiles.get(code, instruments.get(code, {})).get("kind") == "otc"
                if not otc:
                    listed.append(code)
                def fallback_price():
                    symbol = ('sh' if code.startswith('5') else 'sz') + code
                    url = 'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?' + urlencode({'param': f'{symbol},day,{start},{today},640,'})
                    return ingest(code+' 日行情','tencent',url,lambda d,c=code:tencent_history_records(c,d,start))
                nav_ok=False
                if code in profiles:
                    if mode == "daily":
                        if not otc and ingest(code + " 历史", "qdiilens", LENS + "/funds/" + code + "/premium-history?range=all",
                               lambda d, c=code: lens_history_records(c, d, start)) is None:
                            fallback_price()
                        nav_ok=ingest(code + " 净值历史", "qdiilens", LENS + "/funds/" + code + "/nav-history",
                               lambda d, c=code: lens_nav_records(c, d, start)) is not None
                    ingest(code + " 详情", "qdiilens", LENS + "/funds/" + code,
                           lambda d, c=code: lens_detail_records(c, d))
                elif mode == "daily" and not otc:
                    fallback_price()
                if mode == "daily" and (not nav_ok or code in ("513650", "513300")):
                    ingest_nav_pages(code, start, today, crosscheck=nav_ok)
            symbols = [("sh" if c.startswith("5") else "sz") + c for c in listed]
            lens_codes=[c for c in listed if c in profiles]
            # The documented batch endpoint rejects unsupported fund codes.
            for offset in range(0,len(lens_codes),10):
                batch=lens_codes[offset:offset+10]
                ingest('QDII盘中IOPV快照','qdiilens',LENS+'/market/snapshots?'+urlencode({'codes':','.join(batch)}),lambda d,b=set(batch):lens_snapshot_records(d,b))
            if symbols:
                ingest("盘中最新价", "tencent", "https://qt.gtimg.cn/q=" + ",".join(symbols),
                       lambda d: tencent_quote_records(d, set(listed)), False)
            if mode == "daily":
                ingest("参考汇率", "ecb", "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml", ecb_records, False)
                ingest("纳指100总回报", "fred", "https://fred.stlouisfed.org/graph/fredgraph.csv?" +
                       urlencode({"id": "NASDAQXNDX", "cosd": config["collection"]["history_start"]}), fred_records, False)
        except Exception as exc:
            errors.append({"task": "采集流程", "error": str(exc)[:220]})
        finally:
            client.close()
            status = "ok" if not errors else ("partial" if successes else "failed")
            detail = {"inserted": inserted, "succeeded": successes, "errors": errors, "mode": mode}
            with store.connect() as db:
                db.execute("UPDATE runs SET finished_at=?,status=?,detail=? WHERE id=?",
                           (now_iso(), status, json.dumps(detail, ensure_ascii=False), ident))
        return dict(detail, id=ident, status=status)
