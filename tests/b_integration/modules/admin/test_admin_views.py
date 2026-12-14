# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Unit tests for admin views."""

from __future__ import annotations

from datetime import date, timedelta

import arrow

from app.constants import LOCAL_TZ
from app.modules.admin.views._dashboard import PERIODS, Widget
from app.services.stats._models import StatsRecord


class TestWidget:
    """Test Widget class behavior."""

    def test_widget_id_combines_metric_and_duration(self):
        widget = Widget("count_contents", "Contenus", "blue", PERIODS["week"])
        assert widget.id == "count_contents-week"
        assert widget.label == "Contenus (#) / semaine"

    def test_daily_charts_cover_the_last_30_days(self, db_session):
        today = arrow.now(LOCAL_TZ).date()
        db_session.add_all(
            StatsRecord(
                date=today - timedelta(days=age),
                duration="day",
                key="count_contents",
                value=age,
            )
            for age in (1, 29, 31)
        )
        db_session.flush()

        widget = Widget("count_contents", "Contenus", "blue", PERIODS["day"])

        assert widget.get_data()["datasets"][0]["data"] == [29, 1]

    def test_monthly_charts_go_back_to_the_origin(self, db_session):
        db_session.add_all(
            StatsRecord(date=day, duration="month", key="count_contents", value=1)
            for day in (date(2024, 1, 1), date(2026, 11, 1))
        )
        db_session.flush()

        widget = Widget("count_contents", "Contenus", "blue", PERIODS["month"])

        assert widget.get_data()["labels"] == ["01/2024", "11/2026"]

    def test_widget_get_data_returns_chart_structure(self, db_session):
        """Test Widget.get_data returns chart-compatible structure."""
        widget = Widget("count_contents", "Contenus", "blue", PERIODS["day"])
        result = widget.get_data()
        assert "labels" in result
        assert "datasets" in result
