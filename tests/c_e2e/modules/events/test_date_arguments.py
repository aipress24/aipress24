# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""A malformed month or day in the URL is a client error, not a crash."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from app.models.auth import User
from tests.c_e2e.conftest import make_authenticated_client

if TYPE_CHECKING:
    from flask import Flask
    from sqlalchemy.orm import Session


@pytest.fixture
def client(app: Flask, db_session: Session):
    user = User(email="events-dates@example.com", first_name="E", last_name="D")
    user.active = True
    db_session.add(user)
    db_session.commit()
    return make_authenticated_client(app, user)


@pytest.mark.parametrize(
    "url",
    [
        "/events/calendar?month=nonsense",
        "/events/?month=2026-13",
        "/events/?day=yesterday",
    ],
)
def test_malformed_date_is_refused(client, url: str):
    assert client.get(url).status_code == 422


@pytest.mark.parametrize(
    "url",
    [
        "/events/calendar?month=2026-03",
        "/events/?month=2026-03",
        "/events/?day=2026-03-14",
    ],
)
def test_well_formed_date_is_served(client, url: str):
    assert client.get(url).status_code == 200
