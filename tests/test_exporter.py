"""Opt-in real exporter test, separate from portable offline core tests."""
import os
from pathlib import Path
import pytest
from openpyxl import load_workbook
from autoinvest.exporter import export_xlsx


@pytest.mark.skipif(os.environ.get("AUTOINVEST_TEST_EXPORT") != "1", reason="requires local Codex spreadsheet runtime")
def test_export_preserves_text_numbers_and_dates(tmp_path):
    report = {"generated_at": "2026-01-01T00:00:00+00:00", "baseline": {"date": "2025-12-31"}, "sections": [
        {"name": "趋势图", "note": "Synthetic test values, not market data.",
         "columns": [{"key":"code","label":"代码","type":"text"},
                     {"key":"date","label":"日期","type":"text"},
                     {"key":"price_time","label":"时点","type":"text"},
                     {"key":"premium","label":"比例","type":"percent"}],
         "rows": [{"code":"017641","date":"2025-12-31","price_time":"2025-12-31T15:00:00+08:00","premium":0.0123}]},
        {"name":"资产历史","note":"Synthetic test history", "columns":[{"key":"date","label":"日期","type":"text"},{"key":"total","label":"总资产","type":"money"},{"key":"invested","label":"累计投入","type":"money"},{"key":"cumulative_gain","label":"累计盈亏","type":"money"}],
         "rows":[{"date":"2025-11-30","total":100,"invested":100,"cumulative_gain":0},{"date":"2025-12-31","total":160,"invested":150,"cumulative_gain":10}]}]}
    path = export_xlsx(report, tmp_path / "test.xlsx")
    wb = load_workbook(path, data_only=True)
    sheet = wb["趋势图"]
    assert sheet["A6"].value == "017641"
    assert sheet["B6"].value.date().isoformat() == "2025-12-31"
    assert sheet["C6"].value == "2025-12-31T15:00:00+08:00"
    assert sheet["D6"].value == .0123
    assert len(wb['资产历史']._charts)==2
    with pytest.raises(FileExistsError):
        export_xlsx(report, path)
