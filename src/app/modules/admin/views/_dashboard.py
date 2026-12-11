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

WIDGETS = [
    {
        "metric": "count_new_users",
        "duration": "day",
        "label": "Nouveaux utilisateurs (#) / jour",
        "color": "crimson",
    },
    {
        "metric": "logged_in_users",
        "duration": "day",
        "label": "Utilisateurs connectés (#) / jour",
        "color": "royalblue",
    },
    {
        "metric": "count_articles",
        "duration": "day",
        "label": "Articles créés (#) / jour",
        "color": "seagreen",
    },
    {
        "metric": "count_articles",
        "duration": "week",
        "label": "Articles créés (#) / semaine",
        "color": "seagreen",
    },
    {
        "metric": "count_communiques",
        "duration": "day",
        "label": "Communiqués créés (#) / jour",
        "color": "darkorange",
    },
    {
        "metric": "count_communiques",
        "duration": "week",
        "label": "Communiqués créés (#) / semaine",
        "color": "darkorange",
    },
    {
        "metric": "count_events",
        "duration": "day",
        "label": "Événements créés (#) / jour",
        "color": "mediumpurple",
    },
    {
        "metric": "count_events",
        "duration": "week",
        "label": "Événements créés (#) / semaine",
        "color": "mediumpurple",
    },
    {
        "metric": "count_sujets",
        "duration": "day",
        "label": "Sujets créés (#) / jour",
        "color": "teal",
    },
    {
        "metric": "count_sujets",
        "duration": "week",
        "label": "Sujets créés (#) / semaine",
        "color": "teal",
    },
    {
        "metric": "count_contents",
        "duration": "day",
        "label": "Tous contenus créés (#) / jour",
        "color": "steelblue",
    },
    {
        "metric": "count_contents",
        "duration": "week",
        "label": "Tous contenus créés (#) / semaine",
        "color": "steelblue",
    },
]


@define
class Widget:
    metric: str
    duration: str
    label: str
    color: str

    @property
    def id(self) -> str:
        return f"{self.metric}-{self.duration}"

    def get_data(self):
        stmt = (
            select(StatsRecord)
            .where(StatsRecord.key == self.metric)
            .where(StatsRecord.duration == self.duration)
            .order_by(StatsRecord.date)
        )
        records = db.session.scalars(stmt).all()

        labels = []
        data = []
        now = arrow.now(LOCAL_TZ)
        one_year_ago = now.shift(years=-1).date()
        for record in records:
            if record.date < one_year_ago:
                continue
            labels.append(record.date.strftime("%d/%m/%Y"))
            data.append(record.value)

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
