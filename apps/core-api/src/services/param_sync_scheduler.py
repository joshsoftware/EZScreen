"""Background timer that imports new Param applicants automatically.

Every PARAM_SYNC_INTERVAL_MINUTES, for each published job imported from Param
with automatic import on, new applicants are queued into the normal resume
pipeline (param_import_service.sync_job). Runs in a daemon thread inside
core-api; a Postgres advisory lock makes sure only one core-api process runs
a sync at a time when several are deployed.
"""

from __future__ import annotations

import logging
import threading

from sqlalchemy import text

from src.config.settings import settings
from src.db.session import SessionLocal, engine

logger = logging.getLogger(__name__)

# Arbitrary constant identifying the Param sync advisory lock.
_ADVISORY_LOCK_KEY = 74_210_551
_FIRST_RUN_DELAY_SECONDS = 60

_stop = threading.Event()
_thread: threading.Thread | None = None


def run_sync_once() -> int:
    """One sync pass over every eligible job. Returns applicants queued."""
    from src.services import param_import_service

    if not settings.param_configured:
        return 0
    with engine.connect() as lock_conn:
        got_lock = lock_conn.execute(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": _ADVISORY_LOCK_KEY}
        ).scalar()
        if not got_lock:
            logger.info("Param sync skipped: another process is running it")
            return 0
        try:
            queued = 0
            db = SessionLocal()
            try:
                jobs = param_import_service.jobs_to_sync(db)
                for job in jobs:
                    try:
                        queued += param_import_service.sync_job(db, job)
                    except Exception:
                        db.rollback()
                        logger.exception("Param sync failed for job %s", job.id)
            finally:
                db.close()
            if jobs:
                logger.warning(
                    "Param sync: %s job(s) checked, %s new applicant(s) queued",
                    len(jobs),
                    queued,
                )
            return queued
        finally:
            lock_conn.execute(
                text("SELECT pg_advisory_unlock(:key)"), {"key": _ADVISORY_LOCK_KEY}
            )
            lock_conn.commit()


def _loop() -> None:
    interval = max(1, settings.param_sync_interval_minutes) * 60
    if _stop.wait(_FIRST_RUN_DELAY_SECONDS):
        return
    while not _stop.is_set():
        try:
            run_sync_once()
        except Exception:
            logger.exception("Param sync run failed")
        if _stop.wait(interval):
            return


def start() -> None:
    global _thread
    if not settings.param_auto_sync_enabled or not settings.param_configured:
        logger.info("Param auto sync not started (disabled or Param not configured)")
        return
    if _thread is not None and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="param-sync", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()
