"""Account-funded plans and user-confirmed quote inputs."""
from datetime import datetime, timedelta, time
from .account import number, registry
from .providers import SHANGHAI
from .analytics import premium, close_iopv_premium


DOMESTIC_ETF_CATEGORIES = ('中国股票', '人民币债券')


def month_now(now=None):
    return (now or datetime.now(SHANGHAI)).strftime('%Y-%m')


def current_plan(store, now=None):
    rows = store.user_records('plan_settings')
    return dict(month=month_now(now), basis=rows[-1]['basis'] if rows else 'auto',
                revision=rows[-1]['revision'] if rows else 0)


def save_plan(store, data):
    basis = data['basis']
    if basis not in ('auto', 'close', 'intraday'):
        raise ValueError('请选择有效的行情口径')
    if data.get('amount') not in (None, 0):
        raise ValueError('计划金额来自已确认账户现金，请更新账户现金余额')
    return store.save_user_record('plan_settings', {'basis': basis}, data['revision'])


def manual_quote(store, config, data):
    code=data['code']
    if code not in config['collection']['codes']: raise ValueError('请选择已跟踪标的')
    instrument=registry(config).get(code,{})
    kind=instrument.get('kind')
    dt=datetime.fromisoformat(data['observed_at'])
    if dt.tzinfo is None: raise ValueError('行情时间必须带时区')
    dt=dt.astimezone(SHANGHAI); now=datetime.now(SHANGHAI)
    if dt>now or dt.date()<now.date()-timedelta(days=7): raise ValueError('请录入最近7日且不晚于当前的行情时间')
    source=data['source'].strip()
    if not source or len(source)>120: raise ValueError('请输入券商或行情来源')
    basis=data['basis']
    if basis=='subscription':
        if kind!='otc' or data['status'] not in ('open','limited','suspended'): raise ValueError('仅场外基金可录入申购状态')
        limit=number(data['limit'],'剩余申购额度') if data['status']=='limited' else None
        payload=dict(code=code,status=data['status'],limit=limit,observed_at=dt.isoformat(),source=source)
        return store.save_user_record('subscription:'+code,payload,data['revision'])
    if kind!='etf' or basis not in ('close','intraday'): raise ValueError('仅场内ETF可录入价格或IOPV')
    if dt.weekday()>=5 or (basis=='close' and dt.time()!=time(15,0)) or (basis=='intraday' and not in_session(dt)):
        raise ValueError('请填写交易日盘中时间；收盘快照须为15:00')
    price=number(data['price'],'价格')
    if not price: raise ValueError('价格必须为正数')
    payload=dict(code=code,basis=basis,price=price,price_time=dt.isoformat(),source=source,manual=True)
    if instrument.get('category') in DOMESTIC_ETF_CATEGORIES and 'iopv' not in data:
        return store.save_user_record('price:'+code,payload,data['revision'])
    iopv=number(data.get('iopv'),'IOPV') if data.get('iopv') is not None else None
    if not iopv: raise ValueError('IOPV必须为正数')
    payload.update(iopv=iopv,iopv_time=dt.isoformat())
    return store.save_user_record('iopv:'+code,payload,data['revision'])


def manual_records(store, config):
    result={}
    for code in config['collection']['codes']:
        a=store.user_records('iopv:'+code); b=store.user_records('subscription:'+code)
        c=store.user_records('price:'+code)
        result[code]=dict(iopv=a[-1] if a else None,subscription=b[-1] if b else None,price=c[-1] if c else None)
    return result


def manual_prices(store, code):
    # Reuse the price in earlier manual IOPV records for domestic ETF plans.
    quotes = store.user_records('price:'+code, 'iopv:'+code)
    return {quote['basis']: quote for quote in sorted(quotes, key=lambda quote: quote['price_time'])}


def in_session(dt):
    return dt.weekday()<5 and (time(9,30)<=dt.time()<time(11,30) or time(13)<=dt.time()<time(15))


def intraday_premium(q, now):
    if not q or (not q.get('manual') and (q.get('stale') is not False or q.get('trading_status')!='trading' or q.get('premium_basis')!='iopv')): return None
    try:
        a=datetime.fromisoformat(q['price_time']).astimezone(SHANGHAI); b=datetime.fromisoformat(q['iopv_time']).astimezone(SHANGHAI)
        if not in_session(now) or not in_session(a) or not in_session(b) or a.date()!=now.date() or b.date()!=now.date(): return None
        if abs((a-b).total_seconds())>60 or not 0<=(now-a).total_seconds()<=600 or not 0<=(now-b).total_seconds()<=600: return None
        return premium(q.get('price'),q.get('iopv'))
    except (ValueError,TypeError,KeyError): return None


def select_iopv(store, code, close, live, now):
    manual=store.user_records('iopv:'+code)
    closes=[]
    if close_iopv_premium(close) is not None:
        closes.append(dict(price=close['market_price'],iopv=close['iopv'],price_time=close['market_price_time'],iopv_time=close['iopv_time'],source='QDII Lens 收盘',manual=False,premium=close_iopv_premium(close)))
    for q in manual:
        if q['basis']=='close': closes.append(dict(q,premium=premium(q['price'],q['iopv'])))
    close_pair=max(closes,key=lambda q:(q['price_time'],bool(q.get('manual')),q.get('revision',0)),default=None)
    intradays=[live] if live else []
    last_live=next((q for q in reversed(manual) if q.get('basis')=='intraday'),None)
    if last_live: intradays.append(last_live)
    valid=[dict(q,premium=intraday_premium(q,now)) for q in intradays if intraday_premium(q,now) is not None]
    live_pair=max(valid,key=lambda q:(q['price_time'],bool(q.get('manual'))),default=None)
    observed=max(intradays,key=lambda q:q.get('price_time') or '',default=None)
    return close_pair,live_pair,observed


def etf_price(market, basis, now):
    intraday = basis == 'intraday'
    automatic = dict(price=market.get('last_price' if intraday else 'close'),
                     price_time=market.get('price_time' if intraday else 'close_date'))
    manual = market.get('manual_prices', {}).get(basis)
    available = []
    paired = market.get('live_pair' if intraday else 'close_pair')
    for quote in (automatic, paired, manual):
        if not quote or not quote['price'] or not quote['price_time']:
            continue
        timestamp = datetime.fromisoformat(quote['price_time'])
        if intraday and timestamp.tzinfo is None:
            continue
        local_time = timestamp.astimezone(SHANGHAI) if timestamp.tzinfo else timestamp.replace(tzinfo=SHANGHAI)
        if local_time <= now:
            available.append((local_time, quote))
    return max(available, key=lambda item: (item[0] if intraday else item[0].date(), bool(item[1].get('manual'))),
               default=(None, None))


def valuation_price(market, kind, now):
    if kind == 'otc':
        day = market.get('nav_date')
        if day and 0 <= (now.date() - datetime.fromisoformat(day).date()).days <= 4:
            return market.get('nav')
        return None

    if in_session(now):
        at, quote = etf_price(market, 'intraday', now)
        if quote and (now-at).total_seconds() <= 600:
            return quote['price']
    at, quote = etf_price(market, 'close', now)
    if quote and (now.date()-at.date()).days <= 4:
        return quote['price']
    return None


def recommendation(category, code, kind, market, gap, cap, basis, now):
    """Return explicit eligibility prior to budget allocation; no broker action."""
    if basis == 'auto':
        if kind == 'etf':
            intraday = recommendation(category, code, kind, market, gap, cap, 'intraday', now)
            if intraday['status'] not in ('待更新IOPV', '待更新价格'):
                return intraday
        basis = 'close'
    result=dict(status='可纳入计划',price=None,time=None,premium=None,limit=None,detail='',basis=basis)
    def stop(status,detail=''):
        return dict(result,status=status,detail=detail)
    if category=='现金类': return stop('保留现金')
    if gap<=0: return stop('已达目标')
    if not code: return stop('暂停','未指定标的')
    if kind=='otc':
        result.update(price=market.get('nav'),time=market.get('nav_date'))
        sub=market.get('manual_subscription') or {}
        if not result['price'] or not result['time'] or (now.date()-datetime.fromisoformat(result['time']).date()).days>4: return stop('待更新净值')
        if not sub or sub['observed_at'][:10]!=now.date().isoformat(): return stop('待确认申购','请核对本人渠道的当日剩余额度')
        if sub['status']=='suspended' or sub.get('limit')==0: return stop('暂停申购')
        return dict(result,limit=sub.get('limit'),detail='手动确认申购：'+sub['source'])
    if kind!='etf': return stop('暂停','标的类型未知')
    cross=category not in DOMESTIC_ETF_CATEGORIES
    if cross:
        pair=market.get('live_pair') if basis=='intraday' else market.get('close_pair')
        if not pair:
            if basis=='close':
                detail='收盘参考需要同步行情。'
                if market.get('live_iopv') is not None:
                    detail+='已有盘中 IOPV，仍需收盘行情。'
                return stop('待更新IOPV',detail+'请录入最近交易日 15:00 的收盘价和 IOPV。')
            if not in_session(now):
                return stop('待更新IOPV','本月使用盘中参考。盘中 IOPV 仅在交易时段有效。')
            if market.get('live_iopv_time'):
                return stop('待更新IOPV','本月使用盘中参考。已有盘中 IOPV 已过期或与价格时点不同步，请更新同一时点的数据。')
            return stop('待更新IOPV','本月使用盘中参考。请录入同一时点的盘中价格和 IOPV，数据须在 10 分钟内。')
        dt=datetime.fromisoformat(pair['price_time']).astimezone(SHANGHAI)
        if basis=='close' and (not 0<=(now-dt).total_seconds()<=4*86400 or (market.get('close_date') or '')>dt.date().isoformat()):
            return stop('待更新IOPV','已保存的收盘 IOPV 已过期，请录入最近交易日 15:00 的收盘价和 IOPV。')
        result.update(price=pair['price'],time=pair['price_time'],premium=pair['premium'],detail=('盘中' if basis=='intraday' else '收盘')+' · '+str(pair.get('source') if isinstance(pair.get('source'),str) else 'QDII Lens'))
        if pair['premium']>cap+1e-12: return stop('溢价过高',result['detail'])
    else:
        dt, quote = etf_price(market, basis, now)
        basis_label = '盘中' if basis=='intraday' else '收盘'
        if not quote:
            return stop('待更新价格', f'尚无{basis_label}价格，请采集最新数据或手动录入。')
        result.update(price=quote['price'], time=quote['price_time'])
        if basis=='intraday':
            if not in_session(now):
                return stop('待更新价格', '盘中价格仅在交易时段有效。')
            if (now-dt).total_seconds()>600:
                return stop('待更新价格', f"最新盘中价格为 {dt:%m-%d %H:%M:%S}，已超过 10 分钟。")
        elif (now.date()-dt.date()).days>4:
            return stop('待更新价格', f"最新收盘价格为 {dt:%m-%d}，已超过 4 个自然日。")
        source = ' · 手动录入（'+quote['source']+'）' if quote.get('manual') else ''
        result['detail'] = '境内ETF · '+basis_label+'参考价'+source
    return result
