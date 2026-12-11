"""User-confirmed settings and account snapshots; no market data changes balances."""
import copy
import json
import math
from datetime import date, datetime
from .config import ROOT, validate
from .providers import SHANGHAI

REGISTRY = json.loads((ROOT / 'config/instruments.json').read_text())
CATEGORIES = ['美国股票','日本股票','英国股票','德国股票','法国股票','其他海外','中国股票','人民币债券','现金类']
HISTORY_KEYS = ['us','jp','uk','de','fr','other','cn','bonds','cash']
CHANNELS = {'跨境场内':'etf','境内场内':'etf','场内ETF':'etf','场外QDII':'otc','场外基金':'otc','货币基金':'manual','现金类':'manual'}
DEFAULT_CANDIDATES={'美国股票 · 标普500':'513650','美国股票 · 纳指100':'513300','日本股票':'513800','英国股票':'539003','德国股票':'159561','法国股票':'513080','其他海外':'','中国股票':'159361','人民币债券':'511010'}
INDEX_CATEGORIES={'sp-500':'美国股票','nasdaq-100':'美国股票','topix':'日本股票','ftse-100':'英国股票','dax':'德国股票','cac-40':'法国股票','csi-a500':'中国股票','sse-5y-treasury':'人民币债券','csi-1-3y-treasury':'人民币债券','cdb-0-3y':'人民币债券'}
US_BUCKETS={'美国股票 · 标普500':'sp-500','美国股票 · 纳指100':'nasdaq-100'}
ACCOUNT_KINDS = ('account', 'account_undo')

def bucket_category(bucket):
    return '美国股票' if bucket in US_BUCKETS else bucket

def registry(config):
    result={code:dict(info) for code,info in REGISTRY.items()}
    for code,info in config.get('instruments',{}).items():
        result[code]=dict(result.get(code,{}),**info)
    for info in result.values():
        if info.get('index') in INDEX_CATEGORIES:
            info['category']=INDEX_CATEGORIES[info['index']]
    return result

def target_allocations(config):
    """Old single-candidate policies migrate to one 100% target per bucket."""
    candidates=dict(DEFAULT_CANDIDATES,**config.get('research_candidates',{}))
    explicit=config.get('target_allocations',{})
    return {bucket:copy.deepcopy(explicit[bucket]) if bucket in explicit else ([{'code':code,'weight':1.0}] if code else [])
            for bucket,code in candidates.items() if bucket in DEFAULT_CANDIDATES}

def shared_target(rows):
    """Null weights are an explicit shared-category target, not zero weights."""
    return bool(rows) and all(row.get('weight') is None for row in rows)

def match_bucket(info,bucket):
    return info.get('category')==bucket_category(bucket) and (bucket not in US_BUCKETS or info.get('index')==US_BUCKETS[bucket])

def undone_account_revisions(records):
    return {revision: event['saved_at'] for event in records for revision in event.get('undone_revisions', [])}


def active_account_records(records):
    undone = undone_account_revisions(records)
    return [record for record in records if 'undone_revisions' not in record and record['revision'] not in undone]


def latest_account(store, records):
    active = active_account_records(records)
    if active:
        return active[-1]
    old = store.latest_import()
    return dict(old, revision=0, flow=0, source='Excel导入') if old else None


def current_account(store):
    return latest_account(store, store.user_records(*ACCOUNT_KINDS))


def account_revision_history(store):
    records = store.user_records(*ACCOUNT_KINDS)
    undone = undone_account_revisions(records)
    imported = store.latest_import()
    fields = ('as_of', 'flow', 'total_cny', 'revision', 'saved_at')
    return {
        'revision': records[-1]['revision'] if records else 0,
        'baseline': {'as_of': imported['as_of'][:10], 'total_cny': imported['total_cny']} if imported else None,
        'records': [dict({key: record[key] for key in fields}, undone_at=undone.get(record['revision']))
                    for record in reversed(records) if 'undone_revisions' not in record],
    }


def undo_account(store, data):
    expected = data['revision']
    through = data['through_revision']
    if type(expected) is not int or type(through) is not int or through <= 0:
        raise ValueError('请选择要撤销的账户快照')
    records = store.user_records(*ACCOUNT_KINDS)
    if expected != (records[-1]['revision'] if records else 0):
        raise RuntimeError('账户记录已有变动，请重新打开快照记录后核对')
    revisions = [record['revision'] for record in active_account_records(records) if record['revision'] >= through]
    if not revisions or revisions[0] != through:
        raise ValueError('所选账户快照已撤销或不存在')
    # Removing a suffix preserves the period boundaries of the remaining cash flows.
    return store.save_user_record('account_undo', {'undone_revisions': revisions}, expected, related_kinds=('account',))


def effective_config(store, default):
    saved = store.user_records('policy')
    config = copy.deepcopy(saved[-1]['config'] if saved else default)
    # Persisted portfolio revisions own the watchlist, not service scheduling.
    # Operational changes in the startup configuration apply even to old revisions.
    codes=config['collection']['codes']
    config['collection']=dict(copy.deepcopy(default['collection']),codes=codes)
    config.pop('monthly_contribution_cny',None)
    config['execution']['premium_filter_enabled']=True
    account = current_account(store)
    instruments = config.setdefault('instruments', {})
    for p in (account or {}).get('positions', []):
        code = p['code']
        if p['category']!='现金类' and p.get('quantity') and code not in config['collection']['codes']:
            config['collection']['codes'].append(code)
        known=registry(config).get(code,{})
        if not known.get('category'):
            instruments[code] = dict(known,name=known.get('name',p['name']),kind=known.get('kind',CHANNELS.get(p['channel'],'etf')),category=p['category'])
    return config

def edit_state(store, default):
    saved = store.user_records('policy')
    config = saved[-1]['config'] if saved else default
    records = store.user_records(*ACCOUNT_KINDS)
    account = latest_account(store, records)
    return {'policy':dict(config,research_candidates=config.get('research_candidates',DEFAULT_CANDIDATES),target_allocations=target_allocations(config)),'policy_revision':saved[-1]['revision'] if saved else 0,
            'instruments':registry(effective_config(store,default)),'account':{k:account.get(k) for k in ('as_of','cash_cny','positions','revision','flow','source','total_cny')} if account else None,
            'account_revision':records[-1]['revision'] if records else 0,
            'categories':CATEGORIES,'channels':list(CHANNELS),'allocation_buckets':list(DEFAULT_CANDIDATES),'us_buckets':US_BUCKETS,'known_categories':{code:INDEX_CATEGORIES[info['index']] for code,info in REGISTRY.items() if info.get('index') in INDEX_CATEGORIES}}

def number(value, label, minimum=0):
    if isinstance(value,bool):
        raise ValueError(label+'必须为数字')
    n=float(value)
    if not math.isfinite(n) or (minimum is not None and n<minimum):
        raise ValueError(label+'数值无效')
    return n

def save_policy(store, default, data):
    existing = edit_state(store, default)
    config = copy.deepcopy(existing['policy'])
    for key in ('asset_targets','regions','us_split'):
        config[key] = {name:number(value,name) for name,value in data[key].items()}
    config['bond_range']=[number(v,'债券区间') for v in data['bond_range']]
    if set(config['regions']) != set(CATEGORIES[:7]):
        raise ValueError('股票地区类别不完整')
    config.pop('monthly_contribution_cny',None)
    config['execution']['premium_filter_enabled']=True
    if 'premium_cap' in data:
        config['execution']['legacy_excel_premium_cap']=number(data['premium_cap'],'溢价上限')
    instruments={}
    codes=[]
    for item in data['watchlist']:
        code=item['code'].strip(); kind=item['kind']; name=item['name'].strip()
        if len(code)!=6 or not code.isascii() or not code.isdigit() or kind not in ('etf','otc') or not name or len(name)>100 or (kind=='etf' and not code.startswith(('5','1'))):
            raise ValueError('标的名称或类型无效；场内ETF需为沪深基金代码')
        codes.append(code)
        base=existing['instruments'].get(code,{})
        if base and base['kind']!=kind:
            raise ValueError(code+' 产品类型与已核验资料不一致')
        known=INDEX_CATEGORIES.get(base.get('index'))
        category=item.get('category',base.get('category')) or None
        if known and category and known!=category:raise ValueError(code+' 应归入'+known)
        category=known or category
        if category and category not in CATEGORIES[:-1]:raise ValueError(code+' 的资产类别无效')
        instruments[code]=dict(base, name=name, kind=kind,category=category)
    if not codes or len(codes)>100:
        raise ValueError('请保留1–100个跟踪标的')
    config['collection']['codes']=codes
    config['instruments']=instruments
    if 'target_allocations' in data:
        groups=data['target_allocations']
        if set(groups)!=set(DEFAULT_CANDIDATES):raise ValueError('请完整提交各类别标的目标')
        used=set(); normalized={}
        for bucket,rows in groups.items():
            if not isinstance(rows,list) or len(rows)>100:raise ValueError(bucket+' 标的列表无效')
            shared=shared_target(rows)
            if rows and not shared and any(row.get('weight') is None for row in rows):raise ValueError(bucket+' 请统一选择共享目标或独立比例')
            normalized[bucket]=[]
            for row in rows:
                code=row['code']; weight=None if shared else number(row['weight'],'类别内比例')
                if code not in codes or code in used:raise ValueError(bucket+' 的标的必须在跟踪清单内且不能重复')
                if not match_bucket(instruments[code],bucket):raise ValueError(code+' 的资产类别或美国指数与 '+bucket+' 不匹配，请先核对跟踪清单')
                if not shared and not 0<weight<=1:raise ValueError(bucket+' 类别内比例必须大于0且不超过100%')
                used.add(code);normalized[bucket].append({'code':code,'weight':weight})
            if rows and not shared and abs(sum(x['weight'] for x in normalized[bucket])-1)>1e-8:raise ValueError(bucket+' 类别内比例合计必须为100%')
        config['target_allocations']=normalized
        config['research_candidates']={bucket:(rows[0]['code'] if rows else '') for bucket,rows in normalized.items()}
    elif 'research_candidates' in data:
        candidates=data['research_candidates']
        if set(candidates)!=set(DEFAULT_CANDIDATES) or any(c and c not in codes for c in candidates.values()):
            raise ValueError('模拟标的须在跟踪清单中，或留空')
        for key,index in [('美国股票 · 标普500','sp-500'),('美国股票 · 纳指100','nasdaq-100')]:
            if candidates[key] and instruments[candidates[key]].get('index')!=index:
                raise ValueError(key+' 的产品指数尚未核实或不匹配')
        config['research_candidates']=candidates
        config.pop('target_allocations',None)
    else:
        # Legacy settings clients never submitted split targets. Preserve explicit
        # splits, but don't manufacture new defaults from the read/edit response.
        saved=store.user_records('policy')
        if not saved or 'target_allocations' not in saved[-1]['config']:config.pop('target_allocations',None)
    validate(config)
    return store.save_user_record('policy', {'config':config}, data['revision'])

def snapshot_positions(data, config, day):
    seen=set(); positions=[]; instruments=registry(config or {})
    if len(data['positions'])>200: raise ValueError('标的过多')
    for p in data['positions']:
        code=p['code'].strip(); name=p['name'].strip(); category=p['category']; channel=p['channel']
        if len(code)!=6 or not code.isascii() or not code.isdigit() or code in seen or not name or len(name)>100 or category not in CATEGORIES or channel not in CHANNELS:
            raise ValueError('持仓代码、名称、分类或渠道无效/重复')
        if (category=='现金类') != (CHANNELS[channel]=='manual'):
            raise ValueError('货基/现金类应使用货币基金或现金类渠道')
        known=instruments.get(code,{})
        if known.get('category') and category!=known['category']:
            raise ValueError(code+' 的配置类别为 '+known['category']+'，请核对后保存')
        if CHANNELS[channel]=='etf' and not code.startswith(('5','1')):
            raise ValueError('场内ETF需为沪深基金代码')
        if known.get('kind') and known['kind']!=CHANNELS[channel]:
            raise ValueError(code+' 渠道与已核验产品类型不一致')
        q=number(p['quantity'],'持有份额'); price=number(p['price'],'确认单价')
        if q and not price: raise ValueError(code+' 有持仓却没有确认价格')
        seen.add(code)
        positions.append(dict(code=code,name=name,category=category,channel=channel,quantity=q,historical_price=price,
                              historical_value=q*price,as_of=day))
    return positions


def save_account(store, data, config=None):
    previous=current_account(store)
    day=date.fromisoformat(data['as_of']).isoformat()
    if day>datetime.now(SHANGHAI).date().isoformat() or (previous and day<previous['as_of'][:10]):
        raise ValueError('请选择不早于上次快照、且不晚于今天的日期')
    cash=number(data['cash_cny'],'银行/券商现金'); flow=number(data['flow'],'实际净入金',None)
    if not previous and flow!=0:
        raise ValueError('首期作为基准，净入金应为0')
    if previous and day==previous['as_of'][:10] and previous.get('revision',0)==0:
        raise ValueError('原Excel基准日保持不变，请选之后的日期')
    cash_only = data.get('cash_only') is True
    if cash_only and not previous:
        raise ValueError('请先保存完整账户快照')
    positions = previous['positions'] if cash_only else snapshot_positions(data, config, day)
    total=cash+sum(p['historical_value'] or 0 for p in positions)
    if not math.isfinite(total) or total<=0: raise ValueError('总资产必须为正数')
    source = '现金更新 · 沿用持仓估值' if cash_only else '网页手动确认'
    payload = dict(as_of=day,cash_cny=cash,flow=flow,total_cny=total,positions=positions,source=source,cash_only=cash_only)
    return store.save_user_record('account',payload,data['revision'],related_kinds=('account_undo',))

def account_history(store):
    imported=store.latest_import(); rows={}
    if imported:
        for row in imported['sheets']['资产历史']['values'][6:]:
            if row[0] and row[2] is not None:
                item=dict(zip(['date','flow','total']+HISTORY_KEYS,row[:12])); item['date']=item['date'][:10]; item['valuation_basis']='Excel 导入'; rows[item['date']]=item
    for rec in active_account_records(store.user_records(*ACCOUNT_KINDS)):
        vals={c:0 for c in CATEGORIES}
        for p in rec['positions']: vals[p['category']]+=p['historical_value'] or 0
        vals['现金类']+=rec['cash_cny']
        basis = '沿用持仓估值' if rec.get('cash_only') else '确认持仓估值'
        rows[rec['as_of']]=dict(date=rec['as_of'],flow=rec['flow'],total=rec['total_cny'],valuation_basis=basis,**dict(zip(HISTORY_KEYS,vals.values())))
    result=[]; invested=None; prior=None; index=100
    for day,row in sorted(rows.items()):
        flow=row['flow'] or 0; total=row['total']
        invested=total if invested is None else invested+flow
        gain=0 if prior is None else total-prior-flow
        rate=0 if prior is None else gain/prior if prior>0 else None
        index=index*(1+rate) if index is not None and rate is not None else None
        result.append(dict(row,invested=invested,period_gain=gain,period_return=rate,return_index=index,cumulative_gain=total-invested))
        prior=total
    return result
