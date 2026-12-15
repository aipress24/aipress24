# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""The organisation page reads the contacts of the organisation once."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import event

from app.enums import BWStatus
from app.flask.extensions import db
from app.models.auth import KYCProfile, User
from app.models.organisation import Organisation
from app.modules.bw.bw_activation.models import BusinessWall
from tests.c_e2e.conftest import make_authenticated_client

if TYPE_CHECKING:
    from flask import Flask
    from sqlalchemy.orm import Session

# The ORDER BY of the query that lists the Business Wall role holders.
CONTACTS_QUERY_MARK = (
    "ORDER BY aut_user.last_name, aut_user.first_name, bw_role_assignment.role_type"
)


def test_org_page_lists_contacts_once(app: Flask, db_session: Session):
    owner = User(email="orgq_owner@example.com", first_name="O", last_name="Q")
    owner.active = True
    profile = KYCProfile(contact_type="PRESSE")
    profile.show_contact_details = {}
    owner.profile = profile
    db_session.add_all([owner, profile])
    db_session.flush()
    org = Organisation(name="Org Queries")
    db_session.add(org)
    db_session.flush()
    bw = BusinessWall(
        bw_type="media",
        status=BWStatus.ACTIVE.value,
        owner_id=owner.id,
        payer_id=owner.id,
        organisation_id=org.id,
        name=org.name,
    )
    db_session.add(bw)
    db_session.flush()
    org.bw_id = bw.id
    org.bw_active = bw.bw_type
    owner.organisation_id = org.id
    db_session.commit()
    client = make_authenticated_client(app, owner)

    statements: list[str] = []

    def _capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(db.engine, "before_cursor_execute", _capture)
    try:
        response = client.get(f"/swork/organisations/{org.id}")
    finally:
        event.remove(db.engine, "before_cursor_execute", _capture)

    assert response.status_code == 200
    assert b"Contacts (1)" in response.data
    contact_queries = [s for s in statements if CONTACTS_QUERY_MARK in s]
    assert len(contact_queries) == 1, "\n\n".join(contact_queries)
