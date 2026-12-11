import copy
import hashlib
import json
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from autoinvest.analytics import close_iopv_premium, nav_history
from autoinvest.config import load_config, validate
from autoinvest.legacy import import_excel
from autoinvest.providers import Client, ecb_records, lens_history_records, lens_nav_records, eastmoney_nav_records, tencent_history_records
from autoinvest.report import build_report
from autoinvest.scheduler import due_job
from autoinvest.server import create_app
from autoinvest.store import Store
from zoneinfo import ZoneInfo


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "database")


@pytest.fixture
def raw(store):
    return store.record_fetch("qdiilens", "https://example.invalid/test-fixture", b"synthetic unit-test fixture", 200)


def test_weight_validation_and_no_execution():
    config = load_config()
    assert sum(config["regions"].values()) == pytest.approx(config["asset_targets"]["equity"])
    for mutation in [lambda c: c["regions"].update(美国股票=.30),
                     lambda c: c["asset_targets"].update(bonds=.09, cash=.41),
                     lambda c: c["execution"].update(enabled=True),
                     lambda c: c["asset_targets"].update(cash=float('nan'))]:
        broken = copy.deepcopy(config)
        mutation(broken)
        with pytest.raises(ValueError):
            validate(broken)


def test_raw_integrity_idempotence_and_revisions(store, raw):
    row = ("nav", "513650", "2025-01-02", {"date": "2025-01-02", "nav": 2.0})
    assert store.put_many([row], raw) == 1
    assert store.put_many([row], raw) == 0
    changed = (*row[:3], {"date": "2025-01-02", "nav": 2.1})
    assert store.put_many([changed], raw) == 1
    assert store.observations("nav")[0]["nav"] == 2.1
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM observations").fetchone()[0] == 2
    assert store.observations("nav", cutoff="2025-01-01T00:00:00+08:00") == []
    with pytest.raises(ValueError):
        store.observations("nav", cutoff="2025-01-01T00:00:00")


def test_same_date_join_does_not_shift_nav(store, raw):
    store.put_many([
        ("daily_price", "513650", "2025-01-02", {"date": "2025-01-02", "close": 2.0, "quality": "fresh"}),
        ("daily_price", "513650", "2025-01-03", {"date": "2025-01-03", "close": 3.0, "quality": "fresh"}),
        ("nav", "513650", "2025-01-02", {"date": "2025-01-02", "nav": 2.0})], raw)
    history = nav_history(store, "513650")
    assert len(history) == 1
    assert history[0]["premium"] == 0
    assert history[0]["date"] == "2025-01-02"


def test_iopv_rejects_different_times_and_stale():
    q = {"market_price": 1.1, "iopv": 1, "freshness_status": "fresh", "trading_status": "trading",
         "market_price_time": "2025-01-02T15:00:00+08:00", "iopv_time": "2025-01-02T15:00:00+08:00"}
    assert close_iopv_premium(q) == pytest.approx(.1)
    q["iopv_time"] = "2025-01-01T15:00:00+08:00"
    assert close_iopv_premium(q) is None
    q["iopv_time"] = q["market_price_time"]
    q["freshness_status"] = "stale"
    assert close_iopv_premium(q) is None


def test_reject_adjusted_prices():
    doc = {"code": 0, "data": {"sh513650": {"qfqday": [["2025-01-02", "1", "1", "1", "1", "1"]]}}}
    with pytest.raises(ValueError, match="unadjusted"):
        tencent_history_records("513650", doc, "2025-01-01")


def test_future_duplicate_and_negative_data():
    row = {"trading_date": "2025-01-02", "close_price": 1, "nav": 1, "nav_valuation_date": "2025-01-02"}
    with pytest.raises(ValueError, match="duplicate"):
        lens_history_records("513650", [row, row], "2024-01-01")
    with pytest.raises(ValueError, match="future"):
        lens_history_records("513650", [dict(row, trading_date="2999-01-01")], "2024-01-01")
    with pytest.raises(ValueError, match="numeric"):
        lens_history_records("513650", [dict(row, close_price=-1)], "2024-01-01")


def test_nav_null_response_is_a_failure():
    with pytest.raises(ValueError, match="NAV missing"):
        eastmoney_nav_records("513650", {"Data": None, "ErrCode": 0})
    with pytest.raises(ValueError, match="numeric"):
        lens_nav_records("513650", [{"valuation_date": "2025-01-02", "nav": float("nan")}], "2024-01-01")


def test_versions_are_visible_only_after_first_seen(store, raw):
    raw["fetched_at"] = "2025-01-03T00:00:00+00:00"
    store.put_many([("nav", "513650", "2025-01-02", {"date": "2025-01-02", "nav": 1})], raw)
    revised = dict(raw, fetched_at="2025-01-05T00:00:00+00:00")
    store.put_many([("nav", "513650", "2025-01-02", {"date": "2025-01-02", "nav": 2})], revised)
    assert store.observations("nav", cutoff="2025-01-04T00:00:00+00:00")[0]["nav"] == 1
    assert store.observations("nav")[0]["nav"] == 2


def test_ecb_direction():
    body = b'<root><Cube time="2025-01-02"><Cube currency="USD" rate="2"/><Cube currency="CNY" rate="14"/></Cube></root>'
    rows = ecb_records(body)
    usd = next(r[3] for r in rows if r[1] == "USD/CNY")
    assert usd["rate"] == 7


def test_mock_data_rejected_and_raw_saved(store, monkeypatch):
    import httpx
    c = Client(store, load_config())
    response = httpx.Response(200, json={"data": [], "meta": {"is_mock": True}}, request=httpx.Request("GET", "https://example.invalid"))
    monkeypatch.setattr(c.http, "get", lambda *a, **kw: response)
    with pytest.raises(ValueError, match="mock"):
        c.get("qdiilens", "https://example.invalid")
    with store.connect() as db:
        assert db.execute("SELECT is_mock FROM fetches").fetchone()[0] == 1
    assert store.observations("nav") == []
    c.close()


def test_schedule_restart_lunch_and_weekend():
    cfg = load_config()
    at = datetime(2026, 12, 2, 12, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    job = due_job(at, cfg, set())
    assert job == ("daily", "2026-12-02 daily 08:30")
    assert due_job(at, cfg, {job[1]}) is None
    wk = datetime(2026, 12, 5, 10, 0, tzinfo=at.tzinfo)
    assert due_job(wk, cfg, {"2026-12-05 daily 08:30"}) is None


def test_hourly_schedule_anchors_to_sessions_and_old_policy(store):
    from autoinvest.account import effective_config
    cfg=load_config(); old=copy.deepcopy(cfg);old['collection']['market_poll_seconds']=300
    store.save_user_record('policy',{'config':old},0)
    cfg=effective_config(store,cfg);assert cfg['collection']['market_poll_seconds']==3600
    keys={'2026-12-02 daily 08:30'}
    for hh,mm in [(9,30),(10,30),(11,30),(13,0),(14,0),(15,0)]:
        now=datetime(2026,12,2,hh,mm,tzinfo=ZoneInfo('Asia/Shanghai'))
        job=due_job(now,cfg,keys);assert job==('intraday',f'intraday 2026-12-02 {hh:02}:{mm:02} / 3600')
        keys.add(job[1]);assert due_job(now,cfg,keys) is None
    ten=datetime(2026,12,2,10,0,tzinfo=ZoneInfo('Asia/Shanghai'))
    assert due_job(ten,cfg,keys) is None


def test_server_read_only_and_offline_report(store):
    with TestClient(create_app(store, load_config(), scheduler=False)) as client:
        assert client.get("/").status_code == 200
        assert client.get("/api/health").json()["execution_enabled"] is False
        report = client.get("/api/report").json()
        assert len(report["sections"]) == 6
        assert any(section['name']=='最新行情' for section in report['sections'])
        assert report["baseline"]["imported"] is False
        assert client.post("/api/refresh").status_code == 403
        assert client.post("/api/refresh", headers={"X-AutoInvest-Request": "1", "Origin": "https://untrusted.invalid"}).status_code == 403
        assert client.get("/api/export.xlsx?report_id=missing").status_code == 404


def test_frontend_assets_are_versioned_and_fixed_until_restart(store,monkeypatch):
    from autoinvest import UI_PROTOCOL
    app=create_app(store,load_config(),scheduler=False)
    with TestClient(app) as client:
        health=client.get('/api/health').json();v=health['asset_version'];assert health['market_poll_seconds']==3600
        page=client.get('/');assert f'/static/app.js?v={v}' in page.text and 'no-store' in page.headers['Cache-Control']
        js=client.get('/static/app.js');assert 'no-store' in js.headers['Cache-Control']
        report=client.get('/api/report');assert report.json()['ui_protocol']==UI_PROTOCOL and report.json()['asset_version']==v and 'no-store' in report.headers['Cache-Control']
        settings=client.get('/api/settings');assert settings.json()['asset_version']==v
        stale={'X-AutoInvest-Request':'1','Origin':'http://testserver','X-AutoInvest-UI':str(UI_PROTOCOL),'X-AutoInvest-Assets':'old'}
        assert client.put('/api/plan',headers=stale,json={}).status_code==409
        assert client.put('/api/plan',headers=dict(stale,**{'X-AutoInvest-Assets':v}),json={}).status_code==400
        original=Path.read_bytes
        monkeypatch.setattr(Path,'read_bytes',lambda p: original(p)+b'\n/* next revision */' if p.name=='app.js' else original(p))
        assert client.get('/static/app.js').content==js.content
        assert client.get('/api/health').json()['restart_required'] is True
        assert client.put('/api/plan',headers=dict(stale,**{'X-AutoInvest-Assets':v}),json={}).status_code==409
        with TestClient(create_app(store,load_config(),scheduler=False)) as next_client:
            assert next_client.get('/api/health').json()['asset_version']!=v
            assert next_client.get('/api/health').json()['restart_required'] is False


def test_import_preserves_synthetic_workbook_and_account_totals(store, tmp_path):
    path = tmp_path / "synthetic-portfolio.xlsx"
    book = Workbook()
    monthly = book.active
    monthly.title = "每月操作"
    monthly["B3"] = datetime(2025, 1, 2)
    monthly["B4"] = 1200
    monthly["B5"] = 100
    monthly["E4"] = 1800
    holdings = book.create_sheet("持仓与报价")
    for column, header in {1: "代码", 3: "资产类别", 5: "持有份额（填）", 6: "最新价或净值（填）"}.items():
        holdings.cell(6, column, header)
    holdings.append(["513650", "示例ETF", "美国股票", "跨境场内", 100, 3])
    holdings.append(["900001", "示例货币基金", "现金类", "货币基金", 200, 1])
    book.create_sheet("配置参数")["B3"] = 0.08
    book.create_sheet("资产历史")["A1"] = "=1+1"
    book.create_sheet("市场历史")
    book.create_sheet("趋势图")
    book.save(path)

    before = hashlib.sha256(path.read_bytes()).hexdigest()
    result = import_excel(store, path)
    assert result["total_cny"] == pytest.approx(1700)
    assert result["money_funds_cny"] == pytest.approx(200)
    assert import_excel(store, path)["status"] == "already_imported"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    assert store.latest_import()["sheets"]["资产历史"]["formulas"] == {"A1": "=1+1"}
    report = build_report(store, load_config())
    allocation = report["sections"][0]["rows"]
    assert sum(r["current"] for r in allocation) == pytest.approx(result["total_cny"])
    assert next(r for r in allocation if r["category"] == "现金类")["current"] == pytest.approx(1400)


def test_policy_and_account_confirmed_versions_survive_restart(store):
    from autoinvest.account import REGISTRY
    cfg=load_config(); headers={'X-AutoInvest-Request':'1'}
    policy=dict(revision=0,confirmed=True,asset_targets={'equity':.50,'bonds':.15,'cash':.35},regions=cfg['regions'],us_split=cfg['us_split'],bond_range=[.1,.2],monthly_contribution_cny=25000,watchlist=[{'code':'511160','name':'国债ETF','kind':'etf'}])
    with TestClient(create_app(store,cfg,scheduler=False)) as client:
        assert client.put('/api/settings',json=dict(policy,confirmed=False),headers=headers).status_code==400
        assert client.put('/api/settings',json=dict(policy,asset_targets={'equity':.50,'bonds':.15,'cash':.40}),headers=headers).status_code==422
        assert client.put('/api/settings',json=policy,headers=headers).status_code==200
        assert client.put('/api/settings',json=policy,headers=headers).status_code==409
        first=dict(revision=0,confirmed=True,as_of='2025-01-01',cash_cny=500,flow=0,positions=[dict(code='513650',name='ETF',category='美国股票',channel='跨境场内',quantity=100,price=5)])
        saved=client.put('/api/account',json=first,headers=headers);assert saved.status_code==200,saved.text
        later=dict(first,revision=saved.json()['revision'],as_of='2025-02-01',cash_cny=600,flow=100,positions=[dict(first['positions'][0],price=6)])
        second=client.put('/api/account',json=later,headers=headers);assert second.status_code==200,second.text
        assert client.put('/api/account',json=later,headers=headers).status_code==409
    reopened=Store(store.directory)
    with TestClient(create_app(reopened,cfg,scheduler=False)) as client:
        report=client.get('/api/report').json()
        assert report['policy']['asset_targets']['bonds']==.15
        assert set(report['policy']['collection']['codes'])=={'513650','511160'}
        assert report['baseline']['total_cny']==1200
        history=next(s['rows'] for s in report['sections'] if s['name']=='资产历史')
        assert len(history)==2 and history[-1]['cumulative_gain']==100
        assert history[-1]['period_return']==pytest.approx(.1)
        allocation=report['sections'][0]['rows']
        assert all(r['plan']==0 for r in allocation)
        assert client.get('/favicon.ico').status_code==204


def test_undo_account_revisions_restores_history_and_rejects_stale_edits(store):
    headers = {'X-AutoInvest-Request': '1'}
    config = load_config()
    first = dict(revision=0, confirmed=True, as_of='2025-01-01', cash_cny=100000, flow=0, positions=[])

    def asset_history(client):
        sections = client.get('/api/report').json()['sections']
        return next(section['rows'] for section in sections if section['name'] == '资产历史')

    with TestClient(create_app(store, config, scheduler=False)) as client:
        def save(account):
            response = client.put('/api/account', json=account, headers=headers)
            assert response.status_code == 200, response.text
            return response.json()['revision']

        starting_revision = save(first)
        error = dict(first, revision=starting_revision, as_of='2025-02-01', flow=35518.9)
        deposit = save(error)
        withdrawal = save(dict(error, revision=deposit, flow=-35518.9))
        assert asset_history(client)[-1]['flow'] == -35518.9

        undo_last = dict(confirmed=True, revision=withdrawal, through_revision=withdrawal)
        assert client.post('/api/account/undo', json=undo_last).status_code == 403
        assert client.post('/api/account/undo', json=dict(undo_last, confirmed=False), headers=headers).status_code == 400
        response = client.post('/api/account/undo', json=undo_last, headers=headers)
        assert response.status_code == 200, response.text
        undo_revision = response.json()['revision']
        assert asset_history(client)[-1]['flow'] == 35518.9
        assert client.post('/api/account/undo', json=undo_last, headers=headers).status_code == 409
        assert client.put('/api/account', json=dict(error, revision=withdrawal), headers=headers).status_code == 409
        settings = client.get('/api/settings').json()
        assert settings['account']['revision'] == deposit
        assert settings['account_revision'] == undo_revision

        later = save(dict(error, revision=undo_revision, as_of='2025-03-01', flow=-35518.9))
        undo_range = dict(confirmed=True, revision=later, through_revision=deposit)
        response = client.post('/api/account/undo', json=undo_range, headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()['revision'] > later

    with TestClient(create_app(Store(store.directory), config, scheduler=False)) as client:
        versions = client.get('/api/account/history').json()['records']
        assert [row['revision'] for row in versions] == [later, withdrawal, deposit, starting_revision]
        assert [bool(row['undone_at']) for row in versions] == [True, True, True, False]
        rows = asset_history(client)
        assert [row['date'] for row in rows] == [first['as_of']]
        assert rows[0]['invested'] == first['cash_cny']
        assert rows[0]['cumulative_gain'] == 0


def test_refresh_reports_busy_without_starting_duplicate(store):
    from autoinvest.collect import writer_lock
    with TestClient(create_app(store,load_config(),scheduler=False)) as client, writer_lock(store):
        result=client.post('/api/refresh',headers={'X-AutoInvest-Request':'1'})
        assert result.status_code==202 and result.json()['status']=='running'


def test_research_plan_respects_us_split_and_cash_budget(store, raw):
    from autoinvest.account import save_account
    from autoinvest.planning import save_plan, month_now, manual_quote
    from datetime import timedelta,time
    from autoinvest.providers import SHANGHAI
    cfg=load_config()
    save_account(store,dict(revision=0,as_of='2025-01-01',cash_cny=90000,flow=0,positions=[{'code':'513300','name':'纳指','category':'美国股票','channel':'跨境场内','quantity':1000,'price':10}]))
    now=datetime.now(SHANGHAI); previous=now.date()-timedelta(days=1)
    while previous.weekday()>=5: previous-=timedelta(days=1)
    close=datetime.combine(previous,time(15),SHANGHAI)
    manual_quote(store,cfg,dict(code='513650',basis='close',revision=0,observed_at=close.isoformat(),source='synthetic',price=2.1,iopv=2))
    save_plan(store,dict(month=month_now(),amount=0,basis='close',revision=0))
    r=build_report(store,cfg)
    rows=r['sections'][0]['rows']; sp=next(x for x in rows if x['category']=='美国股票 · 标普500'); nd=next(x for x in rows if x['category']=='美国股票 · 纳指100')
    assert sp['target']==pytest.approx(12000) and nd['target']==pytest.approx(8000)
    assert nd['plan']==0 and sp['plan']<=19000
    assert sp['simulated_shares']%100==0 and sp['simulated_amount']<=sp['plan']
    assert sum(x['plan'] for x in rows)<=60000
    assert sp['status']=='可买（收盘参考）'
    manual_quote(store,cfg,dict(code='513650',basis='close',revision=store.user_records('iopv:513650')[-1]['revision'],observed_at=close.isoformat(),source='synthetic',price=2.2,iopv=2))
    sp=next(x for x in build_report(store,cfg)['sections'][0]['rows'] if x['category']=='美国股票 · 标普500')
    assert sp['status']=='溢价过高' and sp['simulated_amount']==0


def test_monthly_plan_revalues_holdings_and_uses_confirmed_cash_without_monthly_input(store, monkeypatch):
    from autoinvest import planning, report
    from autoinvest.account import save_account

    class MarketClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromisoformat('2026-12-07T10:50:00+08:00').astimezone(tz)

    monkeypatch.setattr(planning, 'datetime', MarketClock)
    monkeypatch.setattr(report, 'datetime', MarketClock)
    config = load_config()
    headers = {'X-AutoInvest-Request': '1'}
    account = dict(revision=0, as_of='2025-01-01', cash_cny=10000, flow=0, positions=[
        dict(code='513300', name='纳指ETF', category='美国股票', channel='跨境场内', quantity=1000, price=10),
    ])
    first = save_account(store, account)
    # An old scenario must never become new spending cash.
    store.save_user_record('plan:2026-12', dict(amount=2000, basis='intraday', account_revision=first), 0)

    with TestClient(create_app(store, config, scheduler=False)) as client:
        initial = client.get('/api/report').json()
        assert initial['monthly_plan']['basis'] == 'auto'
        assert initial['monthly_plan']['planning_total'] == 20000
        assert initial['monthly_plan']['spendable_cash'] == 4000

        quote_time = '2026-12-07T10:49:00+08:00'
        raw = store.record_fetch('tencent', 'https://example.invalid/synthetic-plan', b'synthetic')
        store.put_many([
            ('live_quote', '513300', quote_time, dict(price=12.5, price_time=quote_time)),
            ('live_quote', '159361', quote_time, dict(price=1.05, price_time=quote_time)),
        ], raw)
        refreshed = client.get('/api/report').json()
        estimates = refreshed['monthly_plan']
        assert refreshed['baseline']['total_cny'] == 20000
        assert estimates['planning_total'] == 22500
        assert estimates['cash'] == 10000 and estimates['spendable_cash'] == 3250
        allocation = refreshed['sections'][0]['rows']
        assert next(row for row in allocation if row['code'] == '513300')['current'] == 12500
        assert next(row for row in allocation if row['code'] == '159361')['status'] == '可买（盘中参考）'
        assert 0 < estimates['recommended'] <= estimates['budget'] <= estimates['spendable_cash']

        change = dict(revision=first, as_of='2025-02-01', cash_only=True, cash_cny=12000, flow=2000, confirmed=True)
        response = client.put('/api/account', json=change, headers=headers)
        assert response.status_code == 200, response.text
        assert client.put('/api/account', json=change, headers=headers).status_code == 409
        updated = client.get('/api/report').json()
        assert updated['monthly_plan']['planning_total'] == 24500
        assert updated['monthly_plan']['spendable_cash'] == 4650
        assert updated['baseline']['total_cny'] == 22000
        history = next(section['rows'] for section in updated['sections'] if section['name'] == '资产历史')
        assert history[-1]['flow'] == 2000 and history[-1]['valuation_basis'] == '沿用持仓估值'
        assert store.user_records('account')[-1]['positions'] == store.user_records('account')[0]['positions']

        settings = dict(basis='close', revision=0, confirmed=True)
        assert client.put('/api/plan', json=dict(settings, confirmed=False), headers=headers).status_code == 400
        assert client.put('/api/plan', json=dict(settings, amount=2000), headers=headers).status_code == 422
        assert client.put('/api/plan', json=settings, headers=headers).status_code == 200
        assert client.put('/api/plan', json=settings, headers=headers).status_code == 409
    reopened = Store(store.directory)
    assert planning.current_plan(reopened, datetime.fromisoformat('2027-01-01T09:30:00+08:00'))['basis'] == 'close'


def test_monthly_plan_explains_why_saved_intraday_iopv_does_not_fill_close_basis(store, monkeypatch):
    from autoinvest import planning, report
    from autoinvest.account import save_account

    class MarketClock(datetime):
        at = '2026-12-07T10:50:00+08:00'

        @classmethod
        def now(cls, tz=None):
            return cls.fromisoformat(cls.at).astimezone(tz)

    monkeypatch.setattr(planning, 'datetime', MarketClock)
    monkeypatch.setattr(report, 'datetime', MarketClock)
    config = load_config()
    save_account(store, dict(revision=0, as_of='2025-01-01', cash_cny=100000, flow=0, positions=[]))
    plan_revision = planning.save_plan(store, dict(month='2026-12', amount=0, basis='close', revision=0))
    quote = dict(code='513800', source='synthetic', price=1.4, iopv=1.5)
    intraday_revision = planning.manual_quote(store, config, dict(
        quote, basis='intraday', revision=0, observed_at='2026-12-07T10:49:00+08:00'))

    def japan_row():
        sections = build_report(store, config)['sections']
        return next(row for row in sections[0]['rows'] if row['code'] == '513800')

    row = japan_row()
    assert row['status'] == '待更新IOPV'
    assert '已有盘中 IOPV' in row['reason'] and '收盘参考' in row['reason']
    assert row['premium'] is None

    close_revision = planning.manual_quote(store, config, dict(
        quote, basis='close', revision=intraday_revision, observed_at='2026-12-04T15:00:00+08:00'))
    row = japan_row()
    assert row['status'] == '可买（收盘参考）'
    assert row['reference_date'] == '2026-12-04T15:00:00+08:00'

    intraday_plan = planning.save_plan(store, dict(month='2026-12', amount=0, basis='intraday', revision=plan_revision))
    row = japan_row()
    assert row['status'] == '可买（盘中参考）'
    assert row['reference_date'] == '2026-12-07T10:49:00+08:00'
    planning.save_plan(store, dict(basis='auto', revision=intraday_plan))
    planning.manual_quote(store, config, dict(quote, price=1.8, basis='intraday', revision=close_revision,
                                            observed_at='2026-12-07T10:50:00+08:00'))
    assert japan_row()['status'] == '溢价过高'
    MarketClock.at = '2026-12-07T11:01:00+08:00'
    assert japan_row()['status'] == '可买（收盘参考）'


def test_domestic_etf_monthly_plan_uses_latest_matching_price_without_iopv(store, monkeypatch):
    from autoinvest import planning, report
    from autoinvest.account import save_account

    class MarketClock(datetime):
        at = '2026-12-07T11:05:00+08:00'

        @classmethod
        def now(cls, tz=None):
            return cls.fromisoformat(cls.at).astimezone(tz)

    monkeypatch.setattr(planning, 'datetime', MarketClock)
    monkeypatch.setattr(report, 'datetime', MarketClock)
    config = load_config()
    save_account(store, dict(revision=0, as_of='2025-01-01', cash_cny=100000, flow=0, positions=[]))
    plan = dict(month='2026-12', amount=0, basis='intraday', revision=0, confirmed=True)
    tencent = store.record_fetch('tencent', 'https://example.invalid/synthetic-quote', b'synthetic quote')

    def automatic_quote(at, price):
        store.put_many([('live_quote', '159361', at, dict(price=price, price_time=at))], tencent)

    automatic_quote('2026-12-07T10:41:03+08:00', 1.08)
    store.put_many([('daily_price', '159361', '2026-12-04', dict(close=1.07, date='2026-12-04'))], tencent)

    with TestClient(create_app(store, config, scheduler=False)) as client:
        headers = {'X-AutoInvest-Request': '1'}
        plan_revision = client.put('/api/plan', json=plan, headers=headers).json()['revision']

        def quote_response(**overrides):
            quote = dict(code='159361', basis='intraday', revision=0, confirmed=True, source='synthetic',
                         price=1.12, observed_at='2026-12-07T11:04:00+08:00')
            return client.put('/api/manual-quote', json=dict(quote, **overrides), headers=headers)

        def china_row():
            rows = client.get('/api/report').json()['sections'][0]['rows']
            return next(row for row in rows if row['code'] == '159361')

        assert china_row()['status'] == '待更新价格'
        assert '超过 10 分钟' in china_row()['reason']
        assert quote_response(code='513650').status_code == 422

        legacy = quote_response(iopv=1.25, observed_at='2026-12-07T11:02:00+08:00')
        assert legacy.status_code == 200, legacy.text
        assert china_row()['reference_date'] == '2026-12-07T11:02:00+08:00'

        saved = quote_response(price=1.13)
        assert saved.status_code == 200, saved.text
        revision = saved.json()['revision']
        row = china_row()
        assert row['status'] == '可买（盘中参考）'
        assert row['reference_price'] == 1.13 and row['premium'] is None
        assert '手动录入' in row['reason']
        assert client.get('/api/settings').json()['manual_quotes']['159361']['price']['revision'] == revision
        assert quote_response().status_code == 409
        older = quote_response(revision=revision, observed_at='2026-12-07T11:01:00+08:00')
        assert older.status_code == 200, older.text
        assert china_row()['reference_price'] == 1.13

        automatic_quote('2026-12-07T11:04:45+08:00', 1.15)
        assert china_row()['reference_price'] == 1.15
        MarketClock.at = '2026-12-07T11:15:00+08:00'
        assert china_row()['status'] == '待更新价格'

        assert client.put('/api/plan', json=dict(plan, basis='close', revision=plan_revision), headers=headers).status_code == 200
        assert china_row()['reference_price'] == 1.07
        close = quote_response(basis='close', revision=older.json()['revision'], price=1.06,
                               observed_at='2026-12-04T15:00:00+08:00')
        assert close.status_code == 200, close.text
        row = china_row()
        assert row['status'] == '可买（收盘参考）'
        assert row['reference_price'] == 1.06 and row['reference_date'] == '2026-12-04T15:00:00+08:00'


def test_intraday_snapshot_rejects_morning_iopv_at_afternoon(store,raw):
    from autoinvest.planning import intraday_premium
    from autoinvest.providers import lens_snapshot_records
    now=datetime.fromisoformat('2026-12-02T14:15:00+08:00')
    q=dict(price=1.07,iopv=1,price_time='2026-12-02T14:14:59+08:00',iopv_time='2026-12-02T09:30:00+08:00',premium_basis='iopv',stale=False,trading_status='trading')
    records=lens_snapshot_records({'items':[{'code':'513650','intraday':q}]},{'513650'})
    assert store.put_many(records,raw)==1
    assert intraday_premium(store.observations('intraday_iopv','513650')[0],now) is None
    assert intraday_premium(dict(q,iopv_time=q['price_time']),now)==pytest.approx(.07)


def test_trend_history_preserves_otc_nav_only(store,raw):
    from autoinvest.analytics import instrument_history
    store.put_many([('nav','017641','2025-01-01',{'date':'2025-01-01','nav':1}),('nav','017641','2025-01-02',{'date':'2025-01-02','nav':1.1})],raw)
    history=instrument_history(store,'017641');assert len(history)==2
    assert history[-1]['nav_index']==pytest.approx(110) and history[-1]['premium'] is None


def test_manual_subscription_cap_and_confirmation(store,raw):
    from autoinvest.account import save_account
    from autoinvest.planning import month_now
    from autoinvest.providers import SHANGHAI
    cfg=load_config();headers={'X-AutoInvest-Request':'1'};now=datetime.now(SHANGHAI)
    save_account(store,dict(revision=0,as_of='2025-01-01',cash_cny=100000,flow=0,positions=[]))
    store.put_many([('nav','539003',now.date().isoformat(),dict(date=now.date().isoformat(),nav=1.4))],raw)
    with TestClient(create_app(store,cfg,scheduler=False)) as client:
        assert client.put('/api/plan',json=dict(month=month_now(),amount=0,basis='close',revision=0,confirmed=True),headers=headers).status_code==200
        def uk():return next(x for x in client.get('/api/report').json()['sections'][0]['rows'] if x['category']=='英国股票')
        assert uk()['status']=='待确认申购' and uk()['simulated_amount']==0
        q=dict(code='539003',basis='subscription',revision=0,status='limited',limit=100,observed_at=now.isoformat(),source='synthetic',confirmed=True)
        assert client.put('/api/manual-quote',json=dict(q,confirmed=False),headers=headers).status_code==400
        assert client.put('/api/manual-quote',json=q,headers=headers).status_code==200
        assert uk()['status']=='限额申购' and uk()['simulated_amount']==100


def test_multi_fund_targets_validate_and_preserve_parent_budget(store,raw):
    from autoinvest.account import save_account,registry,DEFAULT_CANDIDATES
    from autoinvest.planning import save_plan,month_now
    from autoinvest.providers import SHANGHAI
    cfg=load_config();headers={'X-AutoInvest-Request':'1'};today=datetime.now(SHANGHAI).date().isoformat()
    save_account(store,dict(revision=0,as_of='2025-01-01',cash_cny=90000,flow=0,positions=[
        dict(code='511010',name='5年国债',category='人民币债券',channel='境内场内',quantity=500,price=10),
        dict(code='159650',name='国开行',category='人民币债券',channel='境内场内',quantity=500,price=10)]))
    save_plan(store,dict(month=month_now(),amount=0,basis='close',revision=0))
    for code in ['511010','511160']:
        store.put_many([('daily_price',code,today,dict(date=today,close=10,quality='fresh'))],raw)
    with TestClient(create_app(store,cfg,scheduler=False)) as client:
        state=client.get('/api/settings').json();p=state['policy'];groups=p['target_allocations']
        assert groups['人民币债券']==[{'code':'511010','weight':1.0}]
        watch=[dict(code=c,name=registry(cfg)[c]['name'],kind=registry(cfg)[c]['kind'],category=registry(cfg)[c]['category']) for c in cfg['collection']['codes']]
        groups['人民币债券']=[{'code':'511010','weight':.6},{'code':'511160','weight':.4}]
        payload=dict(revision=0,confirmed=True,asset_targets=p['asset_targets'],regions=p['regions'],us_split=p['us_split'],bond_range=p['bond_range'],watchlist=watch,target_allocations=groups)
        wrong=copy.deepcopy(payload);wrong['target_allocations']['人民币债券'][1]['weight']=.3
        assert client.put('/api/settings',json=wrong,headers=headers).status_code==422
        wrong=copy.deepcopy(payload);wrong['target_allocations']['人民币债券'][1]['code']='513650'
        assert client.put('/api/settings',json=wrong,headers=headers).status_code==422
        bad=copy.deepcopy(payload);bad['target_allocations']['人民币债券'][1]['code']='511010'
        assert client.put('/api/settings',json=bad,headers=headers).status_code==422
        saved=client.put('/api/settings',json=payload,headers=headers);assert saved.status_code==200,saved.text
        result=client.get('/api/report').json();rows=result['sections'][0]['rows'];bonds=[x for x in rows if x['bucket']=='人民币债券']
        overview=result['allocation_overview'];bond_overview=next(r for r in overview if r['category']=='人民币债券')
        assert bond_overview['actual_weight']==pytest.approx(.1) and bond_overview['target_weight']==pytest.approx(.2)
        assert sum(r['actual_weight'] for r in overview)==pytest.approx(1) and sum(r['target_weight'] for r in overview)==pytest.approx(1)
        settings=result['sections'][2]['rows']
        assert [r['name'] for r in settings if r.get('subclass')]==['美国股票 · 标普500','美国股票 · 纳指100','人民币债券 · 511010','人民币债券 · 511160']
        assert all(r.get('subclass') for r in settings[-4:])
        assert sum(r['current'] for r in rows)==pytest.approx(100000)
        assert sum(r['weight'] for r in rows)==pytest.approx(1)
        assert [r['weight'] for r in bonds]==pytest.approx([.12,.08,0])
        assert [r['current'] for r in bonds]==[5000,0,5000]
        assert [r['target'] for r in bonds]==pytest.approx([12000,8000,0])
        assert sum(r['plan'] for r in bonds)<=10000
        assert all(r['status']!='待更新IOPV' for r in bonds)
        assert sum(r['simulated_amount'] for r in bonds)<=10000
    with TestClient(create_app(Store(store.directory),cfg,scheduler=False)) as client:
        assert client.get('/api/settings').json()['policy']['target_allocations']['人民币债券']==groups['人民币债券']


def test_classification_known_and_custom_watchlist(store):
    from autoinvest.account import registry,save_account
    cfg=load_config();headers={'X-AutoInvest-Request':'1'}
    assert registry(cfg)['511160']['category']=='人民币债券'
    with TestClient(create_app(store,cfg,scheduler=False)) as client:
        state=client.get('/api/settings').json();p=state['policy'];watch=[dict(code=c,name=registry(cfg)[c]['name'],kind=registry(cfg)[c]['kind'],category=registry(cfg)[c]['category']) for c in cfg['collection']['codes']]
        # Synthetic code deliberately used only in the isolated test; no network call.
        watch.append(dict(code='599999',name='测试基金',kind='etf',category='人民币债券'))
        p['target_allocations']['人民币债券']=[dict(code='511010',weight=.5),dict(code='599999',weight=.5)]
        data=dict(revision=0,confirmed=True,asset_targets=p['asset_targets'],regions=p['regions'],us_split=p['us_split'],bond_range=p['bond_range'],watchlist=watch,target_allocations=p['target_allocations'])
        result=client.put('/api/settings',json=data,headers=headers);assert result.status_code==200,result.text
        assert client.get('/api/settings').json()['instruments']['599999']['category']=='人民币债券'
        account=dict(revision=0,confirmed=True,as_of='2025-01-01',cash_cny=1000,flow=0,positions=[dict(code='599999',name='测试基金',category='中国股票',channel='境内场内',quantity=1,price=1)])
        assert client.put('/api/account',json=account,headers=headers).status_code==422
        account['positions'][0]['category']='人民币债券'
        assert client.put('/api/account',json=account,headers=headers).status_code==200


def test_shared_category_target_has_one_cap_and_no_individual_weights(store,raw):
    from autoinvest.account import save_account,registry
    from autoinvest.planning import save_plan,month_now
    from autoinvest.providers import SHANGHAI
    cfg=load_config();headers={'X-AutoInvest-Request':'1'};today=datetime.now(SHANGHAI).date().isoformat()
    save_account(store,dict(revision=0,as_of='2025-01-01',cash_cny=90000,flow=0,positions=[
        dict(code='511010',name='5年国债',category='人民币债券',channel='境内场内',quantity=500,price=10),
        dict(code='159650',name='国开债',category='人民币债券',channel='境内场内',quantity=500,price=10)]))
    save_plan(store,dict(month=month_now(),amount=0,basis='close',revision=0))
    # Only the second candidate has a usable quote at first.
    store.put_many([('daily_price','511160',today,dict(date=today,close=10,quality='fresh'))],raw)
    with TestClient(create_app(store,cfg,scheduler=False)) as client:
        p=client.get('/api/settings').json()['policy'];watch=[dict(code=c,name=registry(cfg)[c]['name'],kind=registry(cfg)[c]['kind'],category=registry(cfg)[c]['category']) for c in cfg['collection']['codes']]
        groups=p['target_allocations'];groups['人民币债券']=[dict(code='511010',weight=None),dict(code='511160',weight=None)]
        payload=dict(revision=0,confirmed=True,asset_targets=p['asset_targets'],regions=p['regions'],us_split=p['us_split'],bond_range=p['bond_range'],watchlist=watch,target_allocations=groups)
        bad=copy.deepcopy(payload);bad['target_allocations']['人民币债券'][0]['weight']=.5
        assert client.put('/api/settings',json=bad,headers=headers).status_code==422
        response=client.put('/api/settings',json=payload,headers=headers);assert response.status_code==200,response.text
        def bonds():return [r for r in client.get('/api/report').json()['sections'][0]['rows'] if r['bucket']=='人民币债券']
        parent,a,b=bonds();assert parent['allocation_role']=='shared_parent' and parent['weight']==.2 and parent['target']==20000 and parent['current']==10000
        assert all(r['weight'] is None and r['target'] is None and r['current'] is None and r['inside_weight'] is None for r in [a,b])
        assert a['simulated_amount']==0 and b['plan']==10000 and b['simulated_amount']==10000
        store.put_many([('daily_price','511010',today,dict(date=today,close=10,quality='fresh'))],raw)
        parent,a,b=bonds();assert [a['plan'],b['plan']]==[5000,5000]
        assert sum(r['simulated_amount'] or 0 for r in [parent,a,b])<=10000
        report=client.get('/api/report').json();all_rows=report['sections'][0]['rows']
        assert sum(r['weight'] or 0 for r in all_rows)==pytest.approx(1) and sum(r['current'] or 0 for r in all_rows)==100000
        shared=next(r for r in report['sections'][2]['rows'] if r['name']=='人民币债券 · 共享目标');assert shared['value'] is None
    with TestClient(create_app(Store(store.directory),cfg,scheduler=False)) as client:
        assert client.get('/api/settings').json()['policy']['target_allocations']['人民币债券']==groups['人民币债券']
