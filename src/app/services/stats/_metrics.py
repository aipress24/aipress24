# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

from __future__ import annotations

import arrow
from arrow import Arrow
from flask_super.registry import register
from sqlalchemy import false, func, select

from app.flask.extensions import db
from app.models.auth import User
from app.models.content import BaseContent
from app.modules.wip.models import Article, Communique, Event, Sujet


class Metric:
    """Base class for something that can be measured."""

    id: str
    #: The value can only be read at the end of its window, not for a
    #: past one: `update_stats` skips it when given a date.
    live_only: bool = False

    def compute(self, start_date: Arrow, end_date: Arrow) -> float:
        return 0


@register
class ActiveUsers(Metric):
    id = "active_users"


@register
class ActiveOrganisations(Metric):
    id = "active_organisations"


@register
class CountNewUsers(Metric):
    """Sign-ups, as the admin list of new users counts them: no clones."""

    id = "count_new_users"

    def compute(self, start_date, end_date) -> float:
        stmt = (
            select(func.count())
            .select_from(User)
            .where(User.is_clone == false())
            .where(User.submited_at >= arrow.get(start_date))
            .where(User.submited_at <= arrow.get(end_date))
        )
        return float(db.session.scalar(stmt) or 0)


@register
class LoggedInUsers(Metric):
    """Users who signed in during the window, each counted once.

    Only the latest sign-in is stored (`current_login_at`): at the end of
    the window, every user who signed in during it has their latest
    sign-in in it. For a past window, those who signed in again since
    would be missed, hence `live_only`. A session restored from the
    remember-me cookie is not a sign-in.
    """

    id = "logged_in_users"
    live_only = True

    def compute(self, start_date, end_date) -> float:
        stmt = (
            select(func.count())
            .select_from(User)
            .where(User.is_clone == false())
            .where(User.current_login_at >= arrow.get(start_date).datetime)
            .where(User.current_login_at <= arrow.get(end_date).datetime)
        )
        return float(db.session.scalar(stmt) or 0)


@register
class CountArticles(Metric):
    id = "count_articles"

    def compute(self, start_date, end_date) -> float:
        start = arrow.get(start_date)
        end = arrow.get(end_date)

        stmt = (
            select(func.count())
            .where(Article.created_at >= start)
            .where(Article.created_at <= end)
        )
        return float(db.session.scalar(stmt) or 0)


@register
class CountCommuniques(Metric):
    id = "count_communiques"

    def compute(self, start_date, end_date) -> float:
        start = arrow.get(start_date)
        end = arrow.get(end_date)

        stmt = (
            select(func.count())
            .where(Communique.created_at >= start)
            .where(Communique.created_at <= end)
        )
        return float(db.session.scalar(stmt) or 0)


@register
class CountEvents(Metric):
    id = "count_events"

    def compute(self, start_date, end_date) -> float:
        start = arrow.get(start_date)
        end = arrow.get(end_date)

        stmt = (
            select(func.count())
            .where(Event.created_at >= start)
            .where(Event.created_at <= end)
        )
        return float(db.session.scalar(stmt) or 0)


@register
class CountSujets(Metric):
    id = "count_sujets"

    def compute(self, start_date, end_date) -> float:
        start = arrow.get(start_date)
        end = arrow.get(end_date)

        stmt = (
            select(func.count())
            .where(Sujet.created_at >= start)
            .where(Sujet.created_at <= end)
        )
        return float(db.session.scalar(stmt) or 0)


@register
class CountContents(Metric):
    id = "count_contents"

    def compute(self, start_date, end_date) -> float:
        start = arrow.get(start_date)
        end = arrow.get(end_date)

        stmt = (
            select(func.count())
            .where(BaseContent.created_at >= start)
            .where(BaseContent.created_at <= end)
        )
        return float(db.session.scalar(stmt) or 0)
