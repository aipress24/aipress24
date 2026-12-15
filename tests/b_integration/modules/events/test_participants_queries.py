# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""The participants of an event load with what their cards read."""

from __future__ import annotations

from typing import TYPE_CHECKING

import arrow
from sqlalchemy import event as sa_event

from app.enums import AccreditationStatus
from app.flask.extensions import db
from app.models.auth import KYCProfile, User
from app.models.lifecycle import PublicationStatus
from app.models.organisation import Organisation
from app.modules.events.models import Accreditation, EventPost
from app.modules.events.services import get_participants

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


def test_participant_cards_take_bounded_queries(db_session: Session):
    organiser = User(email="participants-organiser@example.com")
    db_session.add(organiser)
    db_session.flush()
    event = EventPost(title="Salon", owner=organiser)
    event.status = PublicationStatus.PUBLIC
    event.start_datetime = arrow.utcnow().shift(days=7)
    event.end_datetime = arrow.utcnow().shift(days=7, hours=3)
    db_session.add(event)
    db_session.flush()
    for i in range(12):
        org = Organisation(name=f"Participant org {i}")
        profile = KYCProfile(contact_type="PRESSE", profile_label="Journaliste")
        profile.show_contact_details = {}
        user = User(email=f"participant-{i}@example.com", last_name=f"P{i:02}")
        user.organisation = org
        user.profile = profile
        db_session.add_all([org, profile, user])
        db_session.flush()
        db_session.add(
            Accreditation(
                event_id=event.id,
                user_id=user.id,
                status=AccreditationStatus.ACCEPTED,
            )
        )
    db_session.flush()
    db_session.expire_all()

    statements: list[str] = []

    def _capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    sa_event.listen(db.engine, "before_cursor_execute", _capture)
    try:
        participants = get_participants(event, order_by=User.last_name)
        for user in participants:  # what event--participants.j2 reads
            _ = user.full_name
            _ = user.job_title
            _ = user.organisation and user.organisation.name
    finally:
        sa_event.remove(db.engine, "before_cursor_execute", _capture)

    assert len(participants) == 12
    assert len(statements) < 6, "\n\n".join(statements)
