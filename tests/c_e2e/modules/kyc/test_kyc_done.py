# Copyright (c) 2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""The last step of the sign-up, which creates the account."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
import sqlalchemy as sa

from app.models.auth import Role, User
from app.services.sessions._models import Session as KycSession

if TYPE_CHECKING:
    from flask import Flask
    from flask.testing import FlaskClient
    from sqlalchemy.orm import Session

SESSION_ID = "kyc-done-test-session"


@pytest.fixture
def visitor(app: Flask, db_session: Session) -> FlaskClient:
    """An anonymous visitor whose answers wait on the summary page."""
    db_session.add(Role(name="PRESS_MEDIA"))
    answers = {
        "email": "new-member@example.com",
        "password_hash": "a-hash",
        "first_name": "Ada",
        "last_name": "Lovelace",
        "validation_gcu": True,
    }
    data = {"profile_id": "P002", "form_raw_results": answers}
    db_session.add(KycSession(session_id=SESSION_ID, _data=json.dumps(data)))
    db_session.commit()
    client = app.test_client()
    with client.session_transaction() as session:
        session["session_id"] = SESSION_ID
    return client


def _members(db_session: Session) -> list[str]:
    return list(
        db_session.scalars(sa.select(User.email).where(User.is_clone.is_(False)))
    )


def test_a_get_creates_no_account(visitor: FlaskClient, db_session: Session):
    response = visitor.get("/kyc/done")

    assert response.status_code == 405
    assert _members(db_session) == []


def test_the_account_is_created_and_the_answers_forgotten(
    visitor: FlaskClient, db_session: Session
):
    response = visitor.post("/kyc/done")

    assert response.status_code == 200
    assert _members(db_session) == ["new-member@example.com"]
    assert db_session.scalars(sa.select(KycSession)).all() == []
    summary = visitor.get("/kyc/validation")
    assert summary.status_code == 302
    assert summary.location.endswith("/kyc/profile")


def test_a_refused_account_does_not_show_the_database_error(
    visitor: FlaskClient, db_session: Session
):
    db_session.add(User(email="new-member@example.com"))
    db_session.commit()

    response = visitor.post("/kyc/done")

    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert "pas pu être enregistré" in page
    assert "INSERT" not in page
    assert "a-hash" not in page


def test_the_summary_validates_with_a_post(visitor: FlaskClient):
    page = visitor.get("/kyc/validation").get_data(as_text=True)

    assert 'method="post" action="/kyc/done"' in page
