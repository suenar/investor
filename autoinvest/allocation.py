"""Expand portfolio goals into index buckets and optional per-fund targets."""
from .account import registry, target_allocations, bucket_category, US_BUCKETS, shared_target


def allocation_rows(config, positions, category_values, *, value_key='historical_value'):
    """Return mutually exclusive rows and nested buy-only gap constraints.

    A single candidate retains the historical category-level allocation. With
    several candidates, each fund has its own target; other holdings count
    toward the parent category but are not automatically sold or assigned a goal.
    """
    instruments=registry(config)
    allocations=target_allocations(config)
    weights=dict(config['regions'],人民币债券=config['asset_targets']['bonds'],现金类=config['asset_targets']['cash'])
    us_weight=weights.pop('美国股票')
    buckets={k:us_weight*config['us_split'][i] for k,i in US_BUCKETS.items()}
    buckets.update(weights)
    by_bucket={k:{} for k in buckets};unknown_us=0
    for p in positions:
        category=p['category'];key=category; value=p[value_key] or 0
        if category=='美国股票':
            index=instruments.get(p['code'],{}).get('index')
            key=next((k for k,i in US_BUCKETS.items() if i==index),None)
            if key is None:
                unknown_us+=value;continue
        if key in by_bucket:
            by_bucket[key][p['code']]=by_bucket[key].get(p['code'],0)+value
    rows=[];constraints=[];us_children=[]
    def append(label,bucket,weight,current,code=None,inside=None,role='normal',pool=None):
        rows.append(dict(label=label,bucket=bucket,category=bucket_category(bucket),weight=weight,current=current,code=code,inside=inside,role=role,pool=pool))
        if bucket in US_BUCKETS and role!='shared_candidate':us_children.append(label)
    for bucket,weight in buckets.items():
        funds=by_bucket[bucket]
        total=sum(funds.values()) if bucket in US_BUCKETS else category_values.get(bucket,0)
        selected=allocations.get(bucket,[])
        if len(selected)<=1:
            append(bucket,bucket,weight,total,selected[0]['code'] if selected else None)
            continue
        if shared_target(selected):
            # The parent holds the sole allocation weight and current value.
            # Child rows are execution candidates only, so report totals do not
            # count the same holdings or target twice.
            append(bucket,bucket,weight,total,role='shared_parent')
            for s in selected:append(f'{bucket} · {s["code"]}',bucket,None,None,s['code'],role='shared_candidate',pool=bucket)
            continue
        keys=[];selected_total=0
        for s in selected:
            code=s['code']; label=f'{bucket} · {code}';value=funds.get(code,0)
            append(label,bucket,weight*s['weight'],value,code,s['weight'])
            selected_total+=value;keys.append(label)
        remaining=total-selected_total
        if remaining>1e-8:append(f'{bucket} · 其他持仓',bucket,0,remaining,inside=0)
        constraints.append((weight,total,keys))
    if unknown_us>0:append('美国股票 · 未分类','美国股票',0,unknown_us)
    constraints.append((us_weight,category_values.get('美国股票',0),us_children))
    return rows,constraints


def constrained_gaps(rows,constraints,total):
    gaps={r['label']:max(0,total*r['weight']-r['current']) for r in rows if r['category']!='现金类' and r['role']!='shared_candidate'}
    for weight,current,keys in constraints:
        gap=sum(gaps[k] for k in keys)
        if gap:
            scale=min(1,max(0,total*weight-current)/gap)
            for k in keys:gaps[k]*=scale
    return gaps
