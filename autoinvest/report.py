"""One report model feeds both the browser and the Excel exporter."""
from datetime import datetime, timedelta, timezone
import math
from .analytics import close_iopv_premium, nav_history, instrument_history
from .planning import DOMESTIC_ETF_CATEGORIES, current_plan, manual_prices, select_iopv, recommendation, valuation_price
from .providers import SHANGHAI
from .store import now_iso
from .config import ROOT
from .account import current_account, account_history, registry, CHANNELS, target_allocations, CATEGORIES, shared_target
from .allocation import allocation_rows, constrained_gaps
import json


def column(key, label, kind="text"):
    return {"key": key, "label": label, "type": kind}


def section(name, note, columns, rows):
    return {"name": name, "note": note, "columns": columns, "rows": rows}


def latest(store, kind, code, preferred=None):
    rows = store.observations(kind, code)
    if preferred and rows:
        newest=rows[-1]['_key']
        choices=[r for r in rows if r['_key']==newest and r['_provider']==preferred]
        if choices: return choices[-1]
    return rows[-1] if rows else None


def market_rows(store, config, now):
    rows = []
    instruments = registry(config)
    for code in config["collection"]["codes"]:
        lens_profile = latest(store, "profile", code)
        instrument = instruments.get(code, {})
        profile = lens_profile or instrument
        price_only = instrument.get('kind') == 'etf' and instrument.get('category') in DOMESTIC_ETF_CATEGORIES
        close = latest(store, "close_quote", code) or {}
        live = latest(store, "live_quote", code) or {}
        nav = latest(store, "nav", code, "qdiilens") or {}
        daily = latest(store, "daily_price", code) or {}
        use_daily=bool(daily.get('date') and daily['date']>(close.get('trading_date') or ''))
        close_price=daily.get('close') if use_daily else close.get('market_price',daily.get('close'))
        close_date=daily.get('date') if use_daily else close.get('trading_date',daily.get('date'))
        rules = (latest(store, "subscription", code) or {}).get("rules", [])
        history = nav_history(store, code)
        aligned = history[-1] if history else {}
        problems = []
        if not live and not close and not daily:
            problems.append("场外份额无二级市场报价" if profile.get("kind") == "otc" else "未取得场内价格")
        if not nav:
            problems.append("净值缺失")
        if nav and nav.get("published_at") is None:
            problems.append("披露时间未知")
        if not rules:
            problems.append("申购规则待核验")
        p = close_iopv_premium(close)
        close_pair,live_pair,observed=select_iopv(store,code,close,latest(store,'intraday_iopv',code),now)
        if close_pair:
            p=close_pair['premium']
        if observed and not live_pair:
            problems.append('盘中IOPV不同步或已过期')
        manual_sub=store.user_records('subscription:'+code)
        if p is None and profile.get("kind") == "etf" and not price_only:
            problems.append("缺少可核对的同步IOPV")
        if not lens_profile and profile.get('kind') == 'etf' and profile.get('category') not in ('中国股票','人民币债券',None):
            problems.append('QDII Lens 未覆盖该基金的自动 IOPV')
        timestamp = live.get("price_time") or close.get("market_price_time")
        if timestamp and datetime.now(timezone.utc) - datetime.fromisoformat(timestamp) > timedelta(days=4):
            problems.append("报价已超过4个自然日")
        comparison = [n for n in store.observations("nav", code) if n["_provider"] == "eastmoney" and n.get("date") == nav.get("date")]
        if comparison and nav.get("nav") is not None and abs(comparison[-1]["nav"] - nav["nav"]) > 0.00011:
            problems.append("净值来源冲突")
        rule_text = []
        status_names = {"open": "开放", "limited": "限额", "suspended": "暂停", "unknown": "未知"}
        actions = {"etf_create": "一级申购", "etf_redeem": "一级赎回", "subscribe": "场外申购", "redeem": "场外赎回", "recurring_invest": "定投", "convert_in": "转换转入"}
        for r in rules:
            limit = r.get("limit") or {}
            unit = {"shares": "份", "CNY": "元", "cny": "元", "USD": "美元"}.get(limit.get("unit"), limit.get("unit", ""))
            period = {"per_day": "每日", "per_transaction": "每笔"}.get(limit.get("period"), limit.get("period", ""))
            limit_text = f" {limit['amount']:,.0f}{unit}/{period}" if limit.get("amount") is not None else ""
            channel = r.get("channel") or {}
            channel_text = str(channel.get("name", "未知渠道")) + ("（渠道未核实）" if not channel.get("verified") else "")
            rule_text.append(channel_text + " " + actions.get(r["action"], r["action"]) + ":" + status_names.get(r["status"], r["status"]) + limit_text +
                             "（生效 " + str(r.get("effective_from") or "未知") + "）")
        rows.append({"code": code, "name": profile.get("name", code), "index": profile.get("index"),
                     "last_price": live.get("price"), "price_time": live.get("price_time"),
                     "close": close_price, "close_date": close_date,
                     "nav": nav.get("nav"), "nav_date": nav.get("date"), "nav_published_at": nav.get("published_at"),
                     "nav_observed_at": nav.get("provider_observed_at"), "nav_authority": nav.get("authority"),
                     "iopv": (close_pair or {}).get('iopv',close.get('iopv')), "iopv_time": (close_pair or {}).get('iopv_time',close.get('iopv_time')), "iopv_premium": p,
                     "live_iopv":(live_pair or observed or {}).get('iopv'),"live_iopv_time":(live_pair or observed or {}).get('iopv_time'),"live_iopv_price":(live_pair or observed or {}).get('price'),"live_iopv_price_time":(live_pair or observed or {}).get('price_time'),"live_iopv_premium":(live_pair or {}).get('premium'),"live_iopv_status":'同步' if live_pair else '待更新' if observed else '未取得',"iopv_source":(close_pair or {}).get('source'),"live_iopv_source":(live_pair or observed or {}).get('source') if (live_pair or observed or {}).get('manual') else 'QDII Lens' if observed or live_pair else None,
                     "close_iopv_price":(close_pair or {}).get('price'),"close_iopv_price_time":(close_pair or {}).get('price_time'),
                     "confirmed_subscription":({'open':'开放','limited':'限额','suspended':'暂停'}.get(manual_sub[-1]['status']) if manual_sub else None),"confirmed_limit":manual_sub[-1].get('limit') if manual_sub else None,"confirmed_subscription_time":manual_sub[-1]['observed_at'] if manual_sub else None,
                     "close_pair":close_pair,"live_pair":live_pair,"manual_subscription":manual_sub[-1] if manual_sub else None,
                     "manual_prices":manual_prices(store,code) if price_only else {},
                     "nav_premium": aligned.get("premium"), "nav_premium_date": aligned.get("date"),
                     "subscription": "；".join(rule_text) or "未接入，不能推断为开放或无限额",
                     "quality": "；".join(problems) or "当前字段通过检查", "first_seen_at": nav.get("_first_seen_at"),
                     "source_url": nav.get("_request_url"),
                     "last_price_source": live.get("source_url"), "close_source": daily.get('_request_url') if use_daily else close.get("_request_url") or daily.get("_request_url")})
    return rows


def build_report(store, config):
    snapshot = current_account(store)
    now=datetime.now(SHANGHAI); monthly=current_plan(store,now)
    cap=config['execution'].get('legacy_excel_premium_cap',.08)
    market = market_rows(store, config, now)
    by_code = {r["code"]: r for r in market}
    initial = config["initial_record"]
    baseline = snapshot["total_cny"] if snapshot else float(initial["total_cny"])
    baseline_date = snapshot["as_of"] if snapshot else initial["date"]
    positions, category_values, planning_categories = [], {}, {}
    valuation_fallbacks = 0
    instruments=registry(config)
    for p in (snapshot or {}).get("positions", []):
        m = by_code.get(p["code"], {})
        category=instruments.get(p['code'],{}).get('category') or p['category']
        is_cash = category == "现金类"
        otc = CHANNELS.get(p["channel"]) == "otc"
        price = m.get("nav") if otc else (m.get("last_price") or m.get("close"))
        day = m.get("nav_date") if otc else (m.get("price_time") or m.get("close_date"))
        if is_cash:
            price, day = p["historical_price"], p["as_of"]
        q = p["quantity"]
        value = (q * price if price is not None else None) if q else 0
        historical_value = p['historical_value'] or 0
        planning_price = valuation_price(m, 'otc' if otc else 'etf', now) if q and not is_cash else None
        planning_value = q * planning_price if planning_price is not None else historical_value
        if q and not is_cash and planning_price is None:
            valuation_fallbacks += 1
        category_values[category] = category_values.get(category, 0) + historical_value
        planning_categories[category] = planning_categories.get(category, 0) + planning_value
        positions.append({"code": p["code"], "name": p["name"], "category": category, "channel": p["channel"],
                          "quantity": q, "price": price, "value": value, "iopv_premium": m.get("iopv_premium"),
                          "price_date": day, "holdings_date": p["as_of"], "historical_value": p["historical_value"], "planning_value": planning_value,
                          "notes": "货基余额取自最后确认" if is_cash else "最新行情估值；份额取自最后确认",
                          "subscription": m.get("subscription"), "source_url": m.get("source_url")})
    cash = snapshot['cash_cny'] if snapshot else None
    if snapshot:
        category_values['现金类'] = category_values.get('现金类', 0) + cash
        planning_categories['现金类'] = planning_categories.get('现金类', 0) + cash
    overview_targets=dict(config['regions'],人民币债券=config['asset_targets']['bonds'],现金类=config['asset_targets']['cash'])
    allocation_overview=[dict(category=category,actual_weight=category_values.get(category,0)/baseline if snapshot and baseline else None,
                              target_weight=overview_targets[category]) for category in CATEGORIES]
    goals,constraints=allocation_rows(config,positions,planning_categories,value_key='planning_value')
    allocation = []
    estimated_total = None
    if snapshot and all(p['value'] is not None for p in positions):
        estimated_total = snapshot['cash_cny'] + sum(p['value'] for p in positions)
    planning_total=sum(planning_categories.values()) if snapshot else baseline
    gaps=constrained_gaps(goals,constraints,planning_total)
    # Cash funds can satisfy the reserve, but only confirmed bank/broker cash can be spent.
    reserve = planning_total * config['asset_targets']['cash'] if snapshot else None
    spendable = min(cash, max(0, planning_categories['现金类'] - reserve)) if snapshot else None
    assessments={}
    for goal in goals:
        label=goal['label'];code=goal['code']
        assessments[label]=recommendation(goal['category'],code,instruments.get(code,{}).get('kind'),by_code.get(code,{}),gaps.get(goal['pool'] or label,0),cap,monthly['basis'],now)
        if goal['inside']==0 or goal['bucket']=='美国股票':assessments[label]['status']='未设目标（其他持仓）'
        if not snapshot: assessments[label]['status']='待确认账户'
        if goal['role']=='shared_parent':
            assessments[label]['status']='共享类别目标';assessments[label]['detail']='只限制类别总额；建议金额见各候选标的'
    eligible={c:g for c,g in gaps.items() if assessments[c]['status']=='可纳入计划'}
    # A shared pool contributes its category gap only once, regardless of the
    # number of eligible candidates. This is an equal *current-month budget*
    # division, not a persistent fund allocation or an individual upper limit.
    for parent in (g for g in goals if g['role']=='shared_parent'):
        names=[g['label'] for g in goals if g['pool']==parent['label'] and assessments[g['label']]['status']=='可纳入计划']
        if names:
            for name in names:eligible[name]=gaps[parent['label']]/len(names)
    gap_sum = sum(eligible.values())
    budget = min(spendable, gap_sum) if snapshot else 0
    for goal in goals:
        category,weight=goal['label'],goal['weight']
        current = goal['current'] if snapshot else None
        result=assessments[category]
        plan = None
        if snapshot and goal['role']!='shared_parent':
            plan = math.floor(budget * eligible.get(category,0) / gap_sum * 100) / 100 if gap_sum else 0
        code=goal['code']
        kind=instruments.get(code,{}).get('kind')
        price=result['price']; status=result['status']
        shares=math.floor(plan/price/100)*100 if plan is not None and price and kind=='etf' and status=='可纳入计划' else 0 if plan is not None and kind=='etf' else None
        simulated=round(shares*price,2) if shares and price else (min(plan,result['limit']) if result['limit'] is not None else plan) if kind=='otc' and status=='可纳入计划' else 0 if plan is not None else None
        if status=='可纳入计划': status='预算不足' if not plan else '限额申购' if result['limit'] is not None and result['limit']<plan else '可申购' if kind=='otc' else '不足一手' if not shares else '可买（收盘参考）' if result['basis']=='close' else '可买（盘中参考）'
        allocation.append({"category": category, "weight": weight, "current": current,"inside_weight":goal['inside'],"bucket":goal['bucket'],
                           "actual_weight": current / planning_total if current is not None and planning_total else None,
                           "target": planning_total * weight if weight is not None else None, "gap": max(0, planning_total * weight - current) if current is not None and weight is not None and category!='现金类' else None if weight is None else 0,
                           "plan":plan,"code":code,"reference_price":price,"reference_date":result['time'],"simulated_shares":shares,"simulated_amount":simulated,"premium":result['premium'],"reason":result['detail'],
                           "status":status, "as_of": baseline_date,"allocation_role":goal['role']})
    history = account_history(store)
    settings = [{"name": "股票目标", "value": config["asset_targets"]["equity"], "unit": "总资产比例"},
                {"name": "债券目标", "value": config["asset_targets"]["bonds"], "unit": "总资产比例"},
                {"name": "现金目标", "value": config["asset_targets"]["cash"], "unit": "总资产比例"}]
    for name in CATEGORIES[:7]:
        settings.append({'name':name+'目标','value':config['regions'][name],'unit':'总资产比例'})
    settings.append({'name':'跨境ETF溢价上限','value':cap,'unit':'研究计划筛选比例'})
    settings.extend([{'name':'美国股票 · 标普500','value':config['us_split']['sp-500'],'unit':'美国股票内部比例','subclass':True},
                     {'name':'美国股票 · 纳指100','value':config['us_split']['nasdaq-100'],'unit':'美国股票内部比例','subclass':True}])
    for bucket,rows in target_allocations(config).items():
        if len(rows)>1:
            if shared_target(rows):
                settings.append({'name':bucket+' · 共享目标','value':None,'unit':'共用类别总比例：'+'、'.join(r['code'] for r in rows),'subclass':True})
            else:
                for row in rows:
                    settings.append({'name':bucket+' · '+row['code'],'value':row['weight'],'unit':bucket+'内部比例','subclass':True})
    for item in settings:
        item['value_type']='percent'
    trends = []
    for code in config['collection']['codes']:
        trends.extend(instrument_history(store,code,config['collection']['history_start']))
    sections = [
        section("每月操作", "按已确认的现金和持仓份额自动计算。持仓按可用行情估值，缺少有效行情时沿用确认市值。保留目标现金后，按溢价、行情时点与申购额度筛选标的，再分配缺口预算。", [column("category", "类别"), column('code','计划标的'),column('status','策略状态'),column('simulated_amount','建议金额','money'),column('simulated_shares','建议份额','number'),column('premium','对应IOPV溢价','percent'),column('reference_price','参考价或NAV','price'),column('reference_date','价格日期/时点'),column('reason','判断依据'),column("weight", "目标权重", "percent"), column("current", "计划估算市值", "money"), column("actual_weight", "估算权重", "percent"), column("target", "计划目标市值", "money"), column("gap", "低配缺口", "money"), column("plan", "分配预算", "money"), column("as_of", "账户日期")], allocation),
        section("持仓与报价", "编辑并确认账户可以更新份额、现金和货基余额。最新行情估值不自动写入资产历史。", [column("code", "代码"), column("name", "名称 / 账户"), column("category", "资产类别"), column("channel", "渠道"), column("quantity", "确认持有份额", "number"), column("price", "最新价或净值", "price"), column("value", "最新估算市值", "money"), column("iopv_premium", "收盘IOPV溢价", "percent"), column("price_date", "价格日期/时点"), column("holdings_date", "份额确认日期"), column("historical_value", "确认市值", "money"), column("notes", "备注"), column("source_url", "数据来源")], positions),
        section("配置参数", "总体和地区目标在前，各类别的内部拆分在后。目标比例用于分配账户可用现金。", [column("name", "参数"), column("value", "比例", "mixed"), column("unit", "口径")], settings),
        section("资产历史", "仅保存已确认快照。净入金为上次快照后实际外部转入减转出；收益率按期末入金简化，非严格TWR。", [column("date", "日期"), column("flow", "实际净转入", "money"), column("total", "期末总资产", "money"), column("us", "美国", "money"), column("jp", "日本", "money"), column("uk", "英国", "money"), column("de", "德国", "money"), column("fr", "法国", "money"), column("other", "其他海外", "money"), column("cn", "中国", "money"), column("bonds", "债券", "money"), column("cash", "现金类", "money"),column("invested","累计投入（含起始资产）","money"),column("period_gain","本期投资盈亏","money"),column("period_return","简化期间收益率","percent"),column("return_index","累计收益指数","number"),column("cumulative_gain","累计投资盈亏","money")], history),
        section("最新行情", "盘中最新价、前次收盘IOPV、同日收盘/NAV分别展示。NAV溢价为事后统计，不能用于当时下单。", [column("code", "代码"), column("name", "名称"), column("last_price", "盘中/最新成交价", "price"), column("price_time", "成交时点"), column("close", "正式收盘价", "price"), column("close_date", "收盘日期"), column("nav", "最新单位净值", "price"), column("nav_date", "净值日期"), column("nav_published_at", "官方披露时点"), column("nav_observed_at", "供应方首次获取"), column("iopv", "收盘IOPV", "price"), column("iopv_time", "IOPV时点"), column("iopv_premium", "收盘IOPV溢价", "percent"), column("nav_premium", "同日收盘/NAV溢价", "percent"), column("nav_premium_date", "NAV溢价对应日期"), column("subscription", "申赎状态与额度"), column("quality", "数据说明"), column("first_seen_at", "本地首次获取"), column("source_url", "净值来源接口"), column("last_price_source", "最新价来源"), column("close_source", "收盘来源")], market),
        section("趋势图", "全部跟踪标的；价格及净值各自首个有效值归一为100（不含分红再投资）。溢价仅在同日收盘与NAV均存在时计算。", [column("code", "代码"), column("date", "估值日期"), column("close", "同日收盘价", "price"), column("nav", "单位净值", "price"), column("premium", "事后NAV溢价", "percent"), column('price_index','价格指数（基期100）','number'),column('nav_index','NAV指数（基期100）','number'),column("basis", "计算口径"), column("available_at", "本地最早可用时间")], trends)
    ]
    allocation_section=sections[0]
    allocation_section['columns'].insert(10,column('inside_weight','类别内权重','percent'))
    allocation_section['note']+=' 独立比例按各基金目标拆分；共享目标只限制类别总额，本次计划预算在符合条件的候选间均分。未选中的同类持仓仍计入类别总额，不自动卖出。'
    market_section=next(s for s in sections if s['name']=='最新行情')
    market_section['columns'][4:4]=[column('live_iopv','盘中IOPV','price'),column('live_iopv_time','盘中IOPV时点'),column('live_iopv_price','对应报价','price'),column('live_iopv_price_time','对应报价时点'),column('live_iopv_premium','同步盘中溢价','percent'),column('live_iopv_status','盘中状态'),column('live_iopv_source','盘中来源'),column('iopv_source','收盘IOPV来源'),column('close_iopv_price','收盘IOPV对应价','price'),column('close_iopv_price_time','收盘IOPV对应价时点')]
    market_section['columns'] += [column('confirmed_subscription','手动申购状态'),column('confirmed_limit','手动剩余额度（元）','money'),column('confirmed_subscription_time','手动申购确认时间')]
    market_section['note']='盘中价格、IOPV各自带时间；不同步或过期时不计算实时溢价。收盘IOPV与事后NAV溢价分别展示。'
    history_section=next(s for s in sections if s['name']=='资产历史')
    history_section['columns'].append(column('valuation_basis','持仓估值口径'))
    if snapshot:
        basis_label = {'auto': '自动选取行情', 'close': '收盘参考', 'intraday': '盘中参考'}[monthly['basis']]
        allocation_section['note'] += (f" {monthly['month']} · 账户现金 {cash:,.2f} 元 · 可投入现金 {spendable:,.2f} 元"
                                       f" · 分配预算 {budget:,.2f} 元 · {basis_label}。")
        if valuation_fallbacks:
            allocation_section['note'] += f' {valuation_fallbacks} 个有持仓标的沿用确认市值。'
    else:
        allocation_section['note'] += ' 请先确认账户快照。'
    fx = store.observations("fx")
    fx_latest = {r["_code"]: r for r in fx}
    index = latest(store, "index", "NASDAQXNDX")
    return {"generated_at": now_iso(), "baseline": {"date": baseline_date, "total_cny": baseline,
            "cash_cny": (snapshot or {}).get("cash_cny"), "imported": bool(snapshot), "file": (snapshot or {}).get("filename"),"source":(snapshot or {}).get('source'),"estimated_total":estimated_total},
            "policy": config, "allocation_overview":allocation_overview,
            "monthly_plan":dict(monthly,planning_total=planning_total,cash=cash,cash_reserve=reserve,spendable_cash=spendable,
                                budget=budget,recommended=sum(r['simulated_amount'] or 0 for r in allocation)),
            "sections": sections, "fx": list(fx_latest.values()), "nasdaq_total_return": index,
            "runs": store.recent_runs(), "limitations": ["未接入标普500总回报序列", "官方NAV为第三方转载，披露时点缺失时不补造", "配置预算不构成交易指令；未实现逐笔交易成本、回测、严格TWR或XIRR"]}
