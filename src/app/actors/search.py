"""Cron actor: catch-up search-index rebuild.

Live indexing happens via domain signals (see
``app.modules.search.receivers``), whose jobs are queued once the
request commits. This hourly job is a safety net for a job that was
lost (worker crash, broker error): it re-walks the database and makes
the public documents the whole index, in one writer commit that also
drops the documents no longer public. While it runs, live jobs find
the index locked and Dramatiq retries them.

Runs at HH:15 to avoid colliding with the reputation actor at HH:00.
"""

from __future__ import annotations

import time

from loguru import logger

from app.dramatiq.scheduler import crontab
from app.modules.search.cli import rebuild_index


@crontab("15 * * * *")
def rebuild_search_index() -> None:
    logger.info("cron: search rebuild starting")
    started = time.monotonic()
    counts = rebuild_index(show_progress=False)
    elapsed = time.monotonic() - started
    total = sum(counts.values())
    logger.info(
        "cron: search rebuild done in {:.1f}s — {} docs ({})",
        elapsed,
        total,
        counts,
    )
