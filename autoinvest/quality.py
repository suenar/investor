import hashlib
from datetime import datetime, timedelta, timezone
from .config import validate


def check(store, config):
    validate(config)
    errors, warnings = [], []
    with store.connect() as db:
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            errors.append("SQLite integrity: " + integrity)
        if db.execute("PRAGMA foreign_key_check").fetchone():
            errors.append("Foreign key integrity failure")
        raw = db.execute("SELECT DISTINCT raw_path,sha256 FROM fetches").fetchall()
        counts = dict(db.execute("SELECT kind,count(*) FROM observations GROUP BY kind").fetchall())
    for row in raw:
        path = store.directory / row["raw_path"]
        if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]:
            errors.append("Raw response hash mismatch: " + row["raw_path"])
    for code in config["collection"]["codes"]:
        navs = store.observations("nav", code)
        if not navs:
            warnings.append(code + " NAV missing")
        for row in navs:
            if row.get("nav") is None or row["nav"] <= 0:
                errors.append(code + " NAV invalid")
        if navs and all(row.get("published_at") is None for row in navs):
            warnings.append(code + " 官方披露时点缺失，历史回补不能作当时可交易数据")
    runs = store.recent_runs()
    if not runs:
        warnings.append("尚未采集数据")
    elif runs[0]["status"] not in ("ok", "running"):
        warnings.append("最近一次采集为 " + runs[0]["status"])
    warnings.append("SP500 total-return series is not connected")
    return {"errors": errors, "warnings": warnings, "observations": counts, "raw_files_checked": len(raw)}
