# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

from __future__ import annotations

import datetime as dt

from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class StatsRecord(Base):
    """The value of a metric over one window, dated by the window's start."""

    __tablename__ = "sta_record"

    date: Mapped[dt.date] = mapped_column(primary_key=True)
    duration: Mapped[str] = mapped_column(default="day", primary_key=True)
    key: Mapped[str] = mapped_column(primary_key=True)
    value: Mapped[float]
