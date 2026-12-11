# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

from __future__ import annotations

from typing import Any

import arrow
from flask_super.registry import lookup

from app.flask.extensions import db

from ._metrics import Metric
from ._models import StatsRecord

DURATIONS: list[tuple[str, dict[str, Any]]] = [
    ("day", {"days": -1}),
    ("week", {"weeks": -1}),
    ("month", {"months": -1}),
]


def update_stats(date=None) -> None:
    """Update the various time series data for the app.

    With a `date`, recompute the windows ending then; the metrics that
    can only be read live are left alone.
    """

    metrics = [cls() for cls in lookup(Metric)]

    if date:
        now = arrow.get(date)
        metrics = [metric for metric in metrics if not metric.live_only]
    else:
        now = arrow.now()

    for duration, shift in DURATIONS:
        end_date = now
        start_date = now.shift(**shift)
        for metric in metrics:
            value = metric.compute(start_date, end_date)

            record = StatsRecord(
                date=start_date.date(),
                duration=duration,
                key=metric.id,
                value=value,
            )
            db.session.merge(record)

    db.session.commit()
