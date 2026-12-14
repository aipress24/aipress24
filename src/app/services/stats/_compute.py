# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

from __future__ import annotations

from collections.abc import Callable

import arrow
from arrow import Arrow
from flask_super.registry import lookup

from app.constants import LOCAL_TZ
from app.flask.extensions import db

from ._metrics import Metric
from ._models import StatsRecord


def _last_day(now: Arrow) -> tuple[Arrow, Arrow]:
    return now.shift(days=-1), now


def _calendar_week(now: Arrow) -> tuple[Arrow, Arrow]:
    """The week, Monday to Sunday in local time, of the day just ended.

    The record is keyed by its Monday, so the daily run updates the week
    in progress, and the Monday run closes it. Months work the same way.
    """
    monday = now.to(LOCAL_TZ).shift(days=-1).floor("week")
    return monday, monday.ceil("week")


def _calendar_month(now: Arrow) -> tuple[Arrow, Arrow]:
    """The month, in local time, of the day just ended, keyed by its 1st."""
    first = now.to(LOCAL_TZ).shift(days=-1).floor("month")
    return first, first.ceil("month")


#: Each duration, with the window (start, end) it covers for a run at `now`.
DURATIONS: list[tuple[str, Callable[[Arrow], tuple[Arrow, Arrow]]]] = [
    ("day", _last_day),
    ("week", _calendar_week),
    ("month", _calendar_month),
]


def recalc_stats(days: int = 365) -> None:
    """Recompute the windows of the last `days` days. The caller commits.

    Oldest first: the last run that touches a week is the one that
    closes it.
    """
    now = arrow.now()
    for i in reversed(range(days)):
        update_stats(now.shift(days=-i))


def update_stats(date=None) -> None:
    """Update the various time series data for the app.

    With a `date`, recompute the windows ending then; the metrics that
    can only be read live are left alone. The caller commits.
    """

    metrics = [cls() for cls in lookup(Metric)]

    if date:
        now = arrow.get(date)
        metrics = [metric for metric in metrics if not metric.live_only]
    else:
        now = arrow.now()

    for duration, window in DURATIONS:
        start_date, end_date = window(now)
        for metric in metrics:
            value = metric.compute(start_date, end_date)

            record = StatsRecord(
                date=start_date.date(),
                duration=duration,
                key=metric.id,
                value=value,
            )
            db.session.merge(record)
