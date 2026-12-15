# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Shared view models and helper classes for events views."""

from __future__ import annotations

import datetime as dt
from typing import cast

import arrow
import sqlalchemy as sa
import webargs
from arrow import Arrow
from attr import define
from sqlalchemy import Select, or_, select
from sqlalchemy.orm import selectinload

from app.flask.extensions import db
from app.flask.lib.view_model import ViewModel
from app.flask.sqla import get_multi
from app.models.auth import User
from app.models.comment import Comment
from app.models.lifecycle import PublicationStatus
from app.modules.events.components.opening_hours import opening_hours
from app.modules.events.models import EventPost
from app.modules.events.services import get_participants
from app.services.comments import get_comment_object_id
from app.ui.geoloc import offer_geoloc_label

# =============================================================================
# View Models
# =============================================================================


@define
class EventListVM(ViewModel):
    """View model for event list items."""

    def extra_attrs(self) -> dict:
        event = cast("EventPost", self._model)
        start_date = event.start_datetime
        if not start_date:
            msg = f"Event {event.id} has no start_datetime"
            raise ValueError(msg)

        if event.published_at:
            age = event.published_at.humanize(locale="fr")
        else:
            age = ""

        return {
            "age": age,
            "date": arrow.get(start_date.date()),
            "author": event.owner,
            "likes": event.like_count,
            "replies": event.comment_count,
            "views": event.view_count,
            # `is_accredited` n'est **pas** ici : la carte le lit
            # elle-même dans `EventCardVM`, parce qu'elle est aussi
            # rendue sans passer par ce view model (Business Wall d'une
            # organisation). L'y calculer une seconde fois ne servirait
            # qu'à faire croire que c'est de là qu'elle vient.
        }


@define
class EventDetailVM(ViewModel):
    """View model for event detail page."""

    def extra_attrs(self) -> dict:
        event = cast("EventPost", self._model)

        if event.published_at:
            age = event.published_at.humanize(locale="fr")
        else:
            age = "(not set)"

        participants: list[User] = get_participants(
            event, order_by=(User.last_name, User.first_name)
        )

        # Convert Arrow dates to datetime for opening_hours function
        start_dt = (
            getattr(event.start_datetime, "datetime", event.start_datetime)
            if event.start_datetime
            else None
        )
        end_dt = (
            getattr(event.end_datetime, "datetime", event.end_datetime)
            if event.end_datetime
            else None
        )
        opening = opening_hours(start_dt, end_dt) if start_dt and end_dt else ""

        return {
            "age": age,
            "author": event.owner,
            "likes": event.like_count,
            "replies": event.comment_count,
            "views": event.view_count,
            "participants": participants,
            "opening": opening,
            "country_zip_city": offer_geoloc_label(event),
            "comments": self.get_comments(),
        }

    def get_comments(self) -> list[Comment]:
        """Get comments for this event."""
        event = cast("EventPost", self._model)
        stmt = (
            sa.select(Comment)
            .where(
                Comment.object_id == get_comment_object_id(event),
                Comment.deleted_at.is_(None),
            )
            .options(selectinload(Comment.owner))
            .order_by(Comment.created_at.desc())
        )
        return list(db.session.scalars(stmt))


# =============================================================================
# URL arguments
# =============================================================================


def _date_argument(fmt: str) -> webargs.fields.Str:
    """An optional date argument in arrow format `fmt`, empty when absent."""

    def parses(value: str) -> None:
        if not value:
            return
        try:
            arrow.get(value, fmt)
        except (arrow.parser.ParserError, ValueError) as e:
            msg = f"Not a date in the {fmt} format: {value!r}"
            raise webargs.ValidationError(msg) from e

    return webargs.fields.Str(load_default="", validate=parses)


MONTH_ARGUMENT = _date_argument("YYYY-MM")
DAY_ARGUMENT = _date_argument("YYYY-MM-DD")


# =============================================================================
# Helper Classes
# =============================================================================


class DateFilter:
    """Date filter for event queries."""

    today: Arrow
    day: Arrow | None
    month: Arrow
    month_start: Arrow
    month_end: Arrow
    filter_on: str

    def __init__(self, args: dict) -> None:
        self.today = arrow.get(arrow.now().date())
        self.day = None
        self.filter_on = ""

        if args["day"]:
            self.day = arrow.get(args["day"])
            self.month_start = self.day.replace(day=1)
            self.filter_on = "day"
        elif args["month"]:
            self.month_start = arrow.get(f"{args['month']}-01")
            self.filter_on = "month"
        else:
            self.month_start = arrow.get(self.today).replace(day=1)

        self.month = self.month_start
        self.month_end = self.month_start.shift(months=1)

    def apply(self, stmt) -> Select:
        from sqlalchemy import and_

        match self.filter_on:
            case "day" if self.day:
                stmt = stmt.where(
                    and_(
                        EventPost.start_datetime < self.day.shift(days=1),
                        EventPost.end_datetime >= self.day,
                    )
                )
            case "month":
                stmt = stmt.where(
                    and_(
                        EventPost.start_datetime < self.month_end,
                        EventPost.end_datetime >= self.month_start,
                    )
                )
            case _:
                stmt = stmt.where(
                    or_(
                        EventPost.start_datetime >= self.today,
                        EventPost.end_datetime >= self.today,
                    )
                ).limit(30)
        return stmt


@define(init=False)
class Calendar:
    """Calendar data for event list sidebar.

    Can also be used to build detailed calendar cells for the full calendar view
    via the `build_cells()` static method.
    """

    month: Arrow
    cells: list[dict]
    next_month: str
    prev_month: str
    num_weeks: int

    def __init__(self, month: Arrow) -> None:
        self.month = month
        self.cells = []

        today = arrow.now().date()
        month_start, month_end = month.span("month")
        start_date = month_start.shift(weeks=-1, weekday=0)
        end_date = month_end.shift(weeks=0, weekday=6)

        stmt = (
            select(EventPost)
            .where(
                or_(
                    EventPost.start_datetime >= month_start,
                    EventPost.end_datetime >= month_start,
                )
            )
            .where(
                or_(
                    EventPost.start_datetime < month_end,
                    EventPost.end_datetime < month_end,
                )
            )
            .where(EventPost.status == PublicationStatus.PUBLIC)
            .order_by(EventPost.start_datetime)
            .options(selectinload(EventPost.owner))
        )

        events = list(get_multi(EventPost, stmt))

        self.cells = self.build_cells(
            events, start_date, end_date, today, include_details=False
        )
        self.prev_month = month_start.shift(months=-1).format("YYYY-MM")
        self.next_month = month_start.shift(months=1).format("YYYY-MM")
        self.num_weeks = (end_date - start_date).days // 7

    @staticmethod
    def build_cells(
        events: list[EventPost],
        start_date: Arrow,
        end_date: Arrow,
        today: dt.date,
        *,
        include_details: bool = False,
    ) -> list[dict]:
        """Build calendar cells for a date range.

        Args:
            events: List of events to display
            start_date: Start of the date range
            end_date: End of the date range (exclusive for iteration)
            today: Today's date for highlighting
            include_details: If True, include event details (title, time) for events
                starting on each day. If False, count events spanning each day.

        Returns:
            List of cell dicts with keys:
            - date: Arrow date for the cell
            - is_today: Whether this is today
            - events: (if include_details) List of {title, time} for events starting this day
            - num_events: (if not include_details) Count of events spanning this day
        """
        cells = []
        # Iterate over days, excluding the end_date itself
        for day in list(Arrow.range("day", start_date, end_date))[:-1]:
            cell: dict = {
                "date": day,
                "is_today": day.date() == today,
            }

            if include_details:
                # List events that START on this day (for calendar page).
                # Bug 0131: format `time` as HH:MM (was rendering HH:MM:SS via
                # str(datetime.time)), and surface `id` + ISO datetime so the
                # template can build a real link and a valid <time datetime>.
                cell["events"] = [
                    {
                        "id": event.id,
                        "title": event.title,
                        "time": event.start_datetime.format("HH:mm"),
                        "datetime": event.start_datetime.format("YYYY-MM-DDTHH:mm"),
                    }
                    for event in events
                    if event.start_datetime
                    and event.start_datetime.date() == day.date()
                ]
            else:
                # Count events that SPAN this day (for sidebar)
                num_events = 0
                for event in events:
                    if (
                        event.start_datetime
                        and event.end_datetime
                        and event.start_datetime.date()
                        <= day.date()
                        <= event.end_datetime.date()
                    ):
                        num_events += 1
                cell["num_events"] = num_events

            cells.append(cell)
        return cells
