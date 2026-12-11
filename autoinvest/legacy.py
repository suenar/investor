"""Read the user's workbook without changing it; retain an immutable original."""
import hashlib
import json
import math
import shutil
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook

from .store import canonical, now_iso


def serial(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def import_excel(store, path):
    path = Path(path).resolve()
    body = path.read_bytes()
    sha = hashlib.sha256(body).hexdigest()
    with store.connect() as db:
        if db.execute("SELECT 1 FROM imports WHERE sha256=?", (sha,)).fetchone():
            return {"status": "already_imported", "sha256": sha}
    formulas = load_workbook(path, data_only=False)
    values = load_workbook(path, data_only=True)
    required = {"每月操作", "持仓与报价", "配置参数", "资产历史", "市场历史", "趋势图"}
    if not required.issubset(values.sheetnames):
        raise ValueError("工作簿结构不匹配；不会猜测列映射")
    hold = values["持仓与报价"]
    if [hold.cell(6, c).value for c in (1, 3, 5, 6)] != ["代码", "资产类别", "持有份额（填）", "最新价或净值（填）"]:
        raise ValueError("持仓表头发生变化，需要显式更新导入映射")
    as_of = values["每月操作"]["B3"].value
    if not isinstance(as_of, (datetime, date)):
        raise ValueError("估值日期缺失")
    positions, seen = [], set()
    for row in range(7, 26):
        cells = [hold.cell(row, col).value for col in range(1, 11)]
        if cells[0] is None:
            continue
        code = str(cells[0]).zfill(6)
        if len(code) != 6 or not code.isdigit() or code in seen:
            raise ValueError("持仓代码重复或错误: " + code)
        seen.add(code)
        quantity, price = cells[4], cells[5]
        for x in (quantity, price):
            if x is not None and (not isinstance(x, (int, float)) or not math.isfinite(x) or x < 0):
                raise ValueError("持仓数值无效: " + code)
        if quantity and price is None:
            raise ValueError("有份额却无历史价格: " + code)
        value = float(Decimal(str(quantity)) * Decimal(str(price))) if quantity is not None and price is not None else None
        positions.append({"code": code, "name": cells[1], "category": cells[2], "channel": cells[3],
                          "quantity": quantity, "historical_price": price, "historical_value": value,
                          "historical_premium": cells[7], "notes": cells[8], "historical_limit_cny": cells[9],
                          "source_row": row, "as_of": as_of.date().isoformat() if isinstance(as_of, datetime) else as_of.isoformat()})
    cash = values["每月操作"]["B4"].value
    if not isinstance(cash, (int, float)) or not math.isfinite(cash) or cash < 0:
        raise ValueError("现金余额无效")
    total = Decimal(str(cash)) + sum(Decimal(str(p["historical_value"])) for p in positions if p["historical_value"] is not None)
    cached_total = values["每月操作"]["E4"].value
    planned_cash = values["每月操作"]["B5"].value
    # E4 includes planned cash; the historical account snapshot does not.
    if cached_total is not None and abs(total + Decimal(str(planned_cash or 0)) - Decimal(str(cached_total))) > Decimal("0.01"):
        raise ValueError("历史资产无法与工作簿合计核对，停止导入")
    sheets = {}
    for sheet in values:
        sheets[sheet.title] = {"values": [[serial(c.value) for c in row] for row in sheet],
                               "formulas": {c.coordinate: c.value for row in formulas[sheet.title] for c in row if c.data_type == "f"}}
    raw = store.directory / "imports" / (sha + ".xlsx")
    raw.parent.mkdir(parents=True, exist_ok=True)
    if not raw.exists():
        shutil.copy2(path, raw)
    payload = {"filename": path.name, "as_of": positions[0]["as_of"], "cash_cny": cash,
               "planned_cash_cny": planned_cash, "total_cny": float(total), "positions": positions,
               "sheets": sheets, "template_path": str(raw.resolve()),
               "legacy_settings": {"premium_cap": values["配置参数"]["B3"].value}}
    with store.connect() as db:
        db.execute("INSERT INTO imports VALUES (?,?,?,?,?,?)", (sha, path.name, now_iso(), payload["as_of"],
                    str(raw.relative_to(store.directory)), canonical(payload)))
    if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        raise RuntimeError("导入期间原件发生变化，请重新检查")
    return {"status": "imported", "sha256": sha, "as_of": payload["as_of"], "positions": len(positions),
            "total_cny": float(total), "money_funds_cny": sum(p["historical_value"] or 0 for p in positions if p["category"] == "现金类")}
