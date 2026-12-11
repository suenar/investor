import json
import os
from datetime import date, time
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def data_dir():
    return Path(os.environ.get("AUTOINVEST_DATA_DIR", ROOT / "data")).expanduser().resolve()


def validate(config):
    def weights(values, expected, label):
        nums = [Decimal(str(x)) for x in values]
        if any(not x.is_finite() or x < 0 or x > 1 for x in nums):
            raise ValueError(label + " 权重必须在 0–1 之间")
        if abs(sum(nums) - Decimal(str(expected))) > Decimal("0.00000001"):
            raise ValueError(label + " 权重合计错误")
    a = config["asset_targets"]
    if set(a) != {"equity", "bonds", "cash"}:
        raise ValueError("资产类别必须为 equity/bonds/cash")
    weights(a.values(), 1, "资产类别")
    weights(config["regions"].values(), a["equity"], "股票地区")
    weights(config["us_split"].values(), 1, "美国指数")
    if set(config["us_split"]) != {"sp-500", "nasdaq-100"}:
        raise ValueError("美国指数必须包含 sp-500/nasdaq-100")
    low, high = config["bond_range"]
    if not 0 <= low <= a["bonds"] <= high <= 1:
        raise ValueError("债券目标超出配置区间")
    if config["execution"]["enabled"]:
        raise ValueError("此项目不支持真实交易")
    date.fromisoformat(config["initial_record"]["date"])
    for key in ("total_cny",):
        val = Decimal(config["initial_record"][key])
        if not val.is_finite() or val <= 0:
            raise ValueError("初始资产必须为正数")
    cap=Decimal(str(config['execution'].get('legacy_excel_premium_cap',.08)))
    if not cap.is_finite() or not 0<=cap<=1:
        raise ValueError('溢价上限必须在0–100%之间')
    c = config["collection"]
    date.fromisoformat(c["history_start"])
    for slot in c["daily_times"]:
        time.fromisoformat(slot)
    if len(c["codes"]) != len(set(c["codes"])) or any(len(x) != 6 or not x.isdigit() for x in c["codes"]):
        raise ValueError("基金代码必须为唯一的六位字符串")
    if 'target_allocations' in config:
        from .account import DEFAULT_CANDIDATES, registry, match_bucket, shared_target
        groups=config['target_allocations']; known=registry(config); used=set()
        if not isinstance(groups,dict) or not set(groups)<=set(DEFAULT_CANDIDATES):raise ValueError('类别内标的设置无效')
        for bucket,rows in groups.items():
            if not isinstance(rows,list):raise ValueError(bucket+' 标的列表无效')
            shared=shared_target(rows)
            if rows and not shared:
                if any(r.get('weight') is None for r in rows):raise ValueError(bucket+' 不允许混合共享目标和独立比例')
                weights([r['weight'] for r in rows],1,bucket+' 类别内')
            for r in rows:
                code=r['code']
                if (not shared and Decimal(str(r['weight']))<=0) or code in used or code not in c['codes'] or not match_bucket(known.get(code,{}),bucket):
                    raise ValueError(bucket+' 标的重复、比例为零或分类不匹配')
                used.add(code)
    if c["market_poll_seconds"] < 300 or c["request_interval_seconds"] < 0.5:
        raise ValueError("采集间隔过短")
    return config


def load_config(path=None):
    path = Path(path or os.environ.get("AUTOINVEST_CONFIG", ROOT / "config/portfolio.json"))
    return validate(json.loads(path.read_text(encoding="utf-8")))
