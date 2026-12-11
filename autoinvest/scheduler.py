import asyncio
import logging
from datetime import datetime, time, timedelta
from .collect import collect, writer_lock
from .providers import SHANGHAI

log = logging.getLogger(__name__)


def due_job(now, config, completed_keys):
    day, clock = now.strftime("%Y-%m-%d"), now.strftime("%H:%M")
    # Catch up only the most recent due slot after restart, not every missed polling period.
    slots = [s for s in config["collection"]["daily_times"] if s <= clock]
    if slots:
        key = day + " daily " + slots[-1]
        if key not in completed_keys:
            return "daily", key
    if now.weekday() < 5:
        period = config["collection"]["market_poll_seconds"]
        # Anchor to the opening of each trading session, not Unix-hour buckets:
        # for hourly polling this gives 09:30/10:30/11:30 and 13:00/14:00/15:00.
        for start,end in [(time(9,30),time(11,30)),(time(13),time(15))]:
            if start<=now.time().replace(second=0,microsecond=0)<=end:
                opening=datetime.combine(now.date(),start,tzinfo=now.tzinfo)
                slot=opening+timedelta(seconds=(int((now-opening).total_seconds())//period)*period)
                key=f"intraday {slot:%Y-%m-%d %H:%M} / {period}"
                if key not in completed_keys:
                    return "intraday", key
    return None


async def scheduler_loop(store, config):
    while True:
        current = config() if callable(config) else config
        # A process interrupted mid-run cannot keep its lock. Record it as
        # interrupted and release its schedule key for a safe retry.
        try:
            with writer_lock(store), store.connect() as db:
                db.execute("UPDATE runs SET status='interrupted',finished_at=?,schedule_key=NULL WHERE status='running'", (datetime.now(SHANGHAI).isoformat(),))
        except RuntimeError:
            pass
        with store.connect() as db:
            keys = {r[0] for r in db.execute("SELECT schedule_key FROM runs WHERE schedule_key IS NOT NULL")}
        due = due_job(datetime.now(SHANGHAI), current, keys)
        if due:
            mode, key = due
            try:
                await asyncio.to_thread(collect, store, current, mode=mode, schedule_key=key)
            except RuntimeError as exc:
                log.info('Collection deferred: %s',exc)
            except Exception:
                log.exception("Scheduled collection failed")
        await asyncio.sleep(20)
