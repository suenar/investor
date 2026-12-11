import asyncio
import hashlib
import json
import logging
import tempfile
import uuid
import threading
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .collect import collect, writer_lock
from .config import ROOT, data_dir, load_config
from .exporter import export_xlsx
from .report import build_report
from .scheduler import scheduler_loop
from .store import Store, canonical
from .account import account_revision_history, effective_config, edit_state, save_policy, save_account, undo_account, registry
from .planning import current_plan, save_plan, manual_quote, manual_records
from . import __version__, UI_PROTOCOL


def create_app(store=None, config=None, scheduler=True):
    store, config = store or Store(data_dir()), config or load_config()
    snapshots, jobs = {}, set()
    snapshot_lock = threading.Lock()
    # Snapshot the frontend at process startup. Editing code on disk cannot pair
    # a newer browser script with older imported Python modules in a live server.
    static_dir=Path(__file__).with_name('static')
    asset_types={'style.css':'text/css','app.js':'application/javascript','editor.js':'application/javascript'}
    assets={name:(static_dir/name).read_bytes() for name in asset_types}
    html_source=(static_dir/'index.html').read_bytes()
    asset_version=hashlib.sha256(html_source+b''.join(assets.values())).hexdigest()[:16]
    html=html_source.decode('utf-8').replace('__ASSET_VERSION__',asset_version).replace('__APP_VERSION__',__version__)
    def source_revision():
        files=sorted([*Path(__file__).parent.glob('*.py'),*Path(__file__).parent.glob('*.mjs'),*static_dir.glob('*'),*(ROOT/'config').glob('*.json')])
        digest=hashlib.sha256()
        for path in files:
            if path.is_file():
                digest.update(str(path.relative_to(ROOT)).encode());digest.update(path.read_bytes())
        return digest.hexdigest()
    startup_revision=source_revision()
    def restart_required():
        try:return source_revision()!=startup_revision
        except OSError:return True
    version_fields={'ui_protocol':UI_PROTOCOL,'app_version':__version__,'asset_version':asset_version}

    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(scheduler_loop(store, lambda: effective_config(store, config))) if scheduler and config["collection"]["scheduler_enabled"] else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            if jobs:
                await asyncio.gather(*jobs, return_exceptions=True)

    app = FastAPI(title="PortfolioTrace", version=__version__, lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
    @app.middleware('http')
    async def disable_stale_cache(request,call_next):
        response=await call_next(request)
        if request.url.path=='/' or request.url.path.startswith(('/api/','/static/')):
            response.headers['Cache-Control']='no-store, no-cache, must-revalidate'
        return response

    @app.get('/static/{name}')
    def static_asset(name:str):
        if name not in assets: raise HTTPException(404)
        return Response(assets[name],media_type=asset_types[name])

    @app.get("/")
    def home():
        return Response(html,media_type='text/html')

    @app.get("/api/health")
    def health():
        current=effective_config(store,config)['collection']
        return {"status": "ok", "execution_enabled": False, "scheduler_enabled": scheduler and current["scheduler_enabled"],"market_poll_seconds":current['market_poll_seconds'],"daily_times":current['daily_times'],"restart_required":restart_required(),**version_fields}

    @app.get("/api/report")
    def report():
        value = dict(build_report(store, effective_config(store, config)),restart_required=restart_required(),**version_fields)
        ident = hashlib.sha256(canonical(value).encode()).hexdigest()[:24]
        with snapshot_lock:
            snapshots[ident] = value
            while len(snapshots) > 8:
                snapshots.pop(next(iter(snapshots)))
        return dict(value, report_id=ident)

    async def run_refresh():
        try:
            await asyncio.to_thread(collect, store, effective_config(store, config))
        except Exception:
            logging.exception("Manual refresh failed")

    def local_write(request):
        if request.headers.get("x-autoinvest-request") != "1":
            raise HTTPException(403, "缺少本地请求标识")
        origin = request.headers.get("origin")
        if origin and origin.rstrip("/") != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "只接受同源请求")
        # Reject browser edits made from a stale page after a backend restart.
        if origin or request.headers.get('x-autoinvest-ui'):
            if request.headers.get('x-autoinvest-ui')!=str(UI_PROTOCOL) or request.headers.get('x-autoinvest-assets')!=asset_version:
                raise HTTPException(409,'页面版本已变化，请重新加载后再保存')
            if restart_required():raise HTTPException(409,'本地代码已更新，请重启服务后再保存')

    @app.get('/api/settings')
    def settings():
        effective=effective_config(store,config)
        return dict(edit_state(store, config),instruments=registry(effective),monthly_plan=current_plan(store),manual_quotes=manual_records(store,effective),active_codes=effective['collection']['codes'],restart_required=restart_required(),**version_fields)

    @app.put('/api/plan')
    async def update_plan(request: Request):
        local_write(request); data=await request.json()
        if data.get('confirmed') is not True: raise HTTPException(400,'请确认后保存')
        try: return {'revision':save_plan(store,data)}
        except RuntimeError as e: raise HTTPException(409,str(e))
        except (ValueError,TypeError,KeyError,ArithmeticError) as e: raise HTTPException(422,str(e))

    @app.put('/api/manual-quote')
    async def update_manual_quote(request: Request):
        local_write(request); data=await request.json()
        if data.get('confirmed') is not True: raise HTTPException(400,'请确认后保存')
        try: return {'revision':manual_quote(store,effective_config(store,config),data)}
        except RuntimeError as e: raise HTTPException(409,str(e))
        except (ValueError,TypeError,KeyError,ArithmeticError) as e: raise HTTPException(422,str(e))

    @app.put('/api/settings')
    async def update_settings(request: Request):
        local_write(request)
        data=await request.json()
        if data.get('confirmed') is not True: raise HTTPException(400,'请确认后保存')
        try:
            return {'revision':save_policy(store, config, data)}
        except RuntimeError as e:
            raise HTTPException(409,str(e))
        except (ValueError, TypeError, KeyError, ArithmeticError) as e:
            raise HTTPException(422,str(e))

    @app.put('/api/account')
    async def update_account(request: Request):
        local_write(request)
        data=await request.json()
        if data.get('confirmed') is not True: raise HTTPException(400,'请确认后保存')
        try:
            return {'revision':save_account(store, data,effective_config(store,config))}
        except RuntimeError as e:
            raise HTTPException(409,str(e))
        except (ValueError, TypeError, KeyError, ArithmeticError) as e:
            raise HTTPException(422,str(e))

    @app.get('/api/account/history')
    def account_revisions():
        return dict(account_revision_history(store), restart_required=restart_required(), **version_fields)

    @app.post('/api/account/undo')
    async def rollback_account(request: Request):
        local_write(request)
        data = await request.json()
        if not isinstance(data, dict) or data.get('confirmed') is not True:
            raise HTTPException(400, '请确认后撤销')
        try:
            return {'revision': undo_account(store, data)}
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        except (ValueError, TypeError, KeyError) as e:
            raise HTTPException(422, str(e))

    @app.get('/favicon.ico', include_in_schema=False)
    def favicon():
        return Response(status_code=204)

    @app.post("/api/refresh", status_code=202)
    async def refresh(request: Request):
        local_write(request)
        if jobs:
            return {"status":"running"}
        try:
            with writer_lock(store):
                pass
        except RuntimeError:
            return {"status":"running"}
        task = asyncio.create_task(run_refresh())
        jobs.add(task)
        task.add_done_callback(jobs.discard)
        return {"status": "accepted"}

    @app.get("/api/export.xlsx")
    def export(report_id: str):
        with snapshot_lock:
            report = snapshots.get(report_id)
        if report is None:
            raise HTTPException(404, "快照已过期，请刷新页面后导出")
        with tempfile.TemporaryDirectory(prefix="autoinvest-download-") as directory:
            try:
                path = export_xlsx(report, Path(directory) / "report.xlsx")
                body = path.read_bytes()
            except RuntimeError as exc:
                raise HTTPException(503, str(exc))
        return Response(body, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": 'attachment; filename="PortfolioTrace-research.xlsx"'})

    return app
