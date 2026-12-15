# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Recording sent invitations leaves the transaction to the view."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.models.auth import User
from app.models.parrainage_email_log import ParrainageEmailLog
from app.modules.swork.views.parrainage import (
    get_user_parrainage_sent_count,
    record_parrainage_emails,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


def test_recording_invitations_does_not_commit(db_session: Session):
    user = User(email="parrain-log@example.com", first_name="P", last_name="L")
    db_session.add(user)
    db_session.flush()
    user_id = user.id

    savepoint = db_session.begin_nested()
    record_parrainage_emails(user_id, ["a@example.com", "b@example.com"])
    assert get_user_parrainage_sent_count(user_id) == 2
    savepoint.rollback()

    assert db_session.query(ParrainageEmailLog).filter_by(user_id=user_id).count() == 0
