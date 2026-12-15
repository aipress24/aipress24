# Copyright (c) 2025-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""The admin relink computes the same organisation mirror as the write
paths: an organisation copies its ACTIVE wall and nothing else."""

from __future__ import annotations

from app.enums import BWStatus, BWType
from app.models.auth import User
from app.models.organisation import Organisation
from app.modules.admin.views.relink_bws import _relink_bws
from app.modules.bw.bw_activation.models import BusinessWall


def _linked_wall(session, *, status: str, email: str) -> BusinessWall:
    owner = User(email=email, active=True)
    session.add(owner)
    session.flush()
    org = Organisation(name=f"Org {email}")
    session.add(org)
    session.flush()
    owner.organisation_id = org.id
    wall = BusinessWall(
        name=f"BW {email}",
        bw_type=BWType.MEDIA.value,
        status=BWStatus.ACTIVE.value,
        owner_id=owner.id,
        payer_id=owner.id,
        organisation_id=org.id,
    )
    session.add(wall)
    session.flush()
    wall.mirror_on_organisation()
    wall.status = status
    wall.mirror_on_organisation()
    session.commit()
    return wall


def _mirror(session, wall: BusinessWall) -> tuple:
    org = session.get(Organisation, wall.organisation_id)
    return org.bw_id, org.bw_active, org.bw_name


def test_relink_finds_nothing_to_fix_after_the_write_paths(fresh_db, app):
    session = fresh_db.session
    active = _linked_wall(
        session, status=BWStatus.ACTIVE.value, email="up@press.example"
    )
    suspended = _linked_wall(
        session, status=BWStatus.SUSPENDED.value, email="down@press.example"
    )

    summary = _relink_bws()

    assert summary["fixed_org_bw"] == 0
    assert summary["stale_orgs"] == 0
    assert _mirror(session, active) == (active.id, "media", "BW up@press.example")
    assert _mirror(session, suspended) == (None, None, "")
