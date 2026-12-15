# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""The organisations directory reads each organisation's Business Wall
through `Organisation.bw_id`, in a bounded number of queries."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import event

from app.enums import BWStatus
from app.flask.extensions import db
from app.models.auth import User
from app.models.organisation import Organisation
from app.modules.bw.bw_activation.models import BusinessWall
from app.modules.swork.components.organisations_list import OrganisationsList

if TYPE_CHECKING:
    from flask import Flask
    from sqlalchemy.orm import Session


def _payer(db_session: Session) -> User:
    user = User(email="orglist_bw@example.com", first_name="O", last_name="L")
    db_session.add(user)
    db_session.flush()
    return user


def _bw(db_session: Session, org: Organisation, user: User, name: str, **kw):
    bw = BusinessWall(
        organisation_id=org.id,
        bw_type="media",
        status=BWStatus.ACTIVE.value,
        owner_id=user.id,
        payer_id=user.id,
        name=name,
        **kw,
    )
    db_session.add(bw)
    db_session.flush()
    return bw


def test_building_the_directory_takes_bounded_queries(app: Flask, db_session: Session):
    user = _payer(db_session)
    for i in range(12):
        org = Organisation(name=f"Bounded {i:02}", bw_active="media")
        db_session.add(org)
        db_session.flush()
        org.bw_id = _bw(db_session, org, user, f"BW {i:02}").id
    db_session.flush()
    db_session.expire_all()

    statements: list[str] = []

    def _capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    with app.test_request_context():
        org_list = OrganisationsList()
        event.listen(db.engine, "before_cursor_execute", _capture)
        try:
            entries = org_list.get_orgs()
        finally:
            event.remove(db.engine, "before_cursor_execute", _capture)

    assert len({e.organisation.id for e in entries}) == 12
    assert len(statements) < 5, "\n\n".join(statements)


def test_directory_entry_uses_the_wall_the_organisation_points_to(
    app: Flask, db_session: Session
):
    user = _payer(db_session)
    org = Organisation(name="Two Walls", bw_active="media")
    db_session.add(org)
    db_session.flush()
    now = datetime.now(UTC)
    current = _bw(db_session, org, user, "Current Wall", created_at=now)
    _bw(db_session, org, user, "Newer Stray Wall", created_at=now + timedelta(1))
    org.bw_id = current.id
    db_session.flush()

    with app.test_request_context():
        entries = OrganisationsList().get_orgs()

    walls = {e.business_wall.name for e in entries if e.organisation.id == org.id}
    assert walls == {"Current Wall"}
