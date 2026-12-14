# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Dashboard helpers for admin views."""

from __future__ import annotations

import arrow
from attr import define
from sqlalchemy import select

from app.constants import LOCAL_TZ
from app.flask.extensions import db
from app.services.stats._models import StatsRecord


@define(frozen=True)
class Period:
    """A choice of the dashboard selector: which records, over how long."""

    duration: str
    label: str
    unit: str
    span: str
    #: How far back from today the charts go; None for since the origin.
    lookback: dict[str, int] | None
    date_format: str


PERIODS = {
    "day": Period("day", "Jour", "jour", "30 derniers jours", {"days": -30}, "%d/%m"),
    "week": Period(
        "week",
        "Semaine",
        "semaine",
        "52 dernières semaines",
        {"weeks": -52},
        "%d/%m/%Y",
    ),
    "month": Period("month", "Mois", "mois", "Depuis l'origine", None, "%m/%Y"),
}
DEFAULT_PERIOD = "day"

#: (metric, label, color) of each chart, in the order shown.
METRICS = [
    ("count_new_users", "Nouveaux utilisateurs", "crimson"),
    ("logged_in_users", "Utilisateurs connectés", "royalblue"),
    ("count_articles", "Articles créés", "seagreen"),
    ("count_communiques", "Communiqués créés", "darkorange"),
    ("count_events", "Événements créés", "mediumpurple"),
    ("count_sujets", "Sujets créés", "teal"),
    ("count_contents", "Tous contenus créés", "steelblue"),
]


def widgets_for(period: Period) -> list[Widget]:
    """One chart per metric, over `period`."""
    return [Widget(metric, name, color, period) for metric, name, color in METRICS]


@define
class Widget:
    metric: str
    name: str
    color: str
    period: Period

    @property
    def id(self) -> str:
        return f"{self.metric}-{self.period.duration}"

    @property
    def label(self) -> str:
        return f"{self.name} (#) / {self.period.unit}"

    def get_data(self):
        period = self.period
        stmt = (
            select(StatsRecord)
            .where(StatsRecord.key == self.metric)
            .where(StatsRecord.duration == period.duration)
            .order_by(StatsRecord.date)
        )
        if period.lookback is not None:
            since = arrow.now(LOCAL_TZ).shift(**period.lookback).date()
            stmt = stmt.where(StatsRecord.date >= since)
        records = db.session.scalars(stmt).all()

        labels = [record.date.strftime(period.date_format) for record in records]
        data = [record.value for record in records]

        datasets = [
            {
                "label": self.label,
                "backgroundColor": self.color,
                "borderColor": self.color,
                "data": data,
            }
        ]
        return {
            "labels": labels,
            "datasets": datasets,
        }
