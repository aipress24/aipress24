# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""key sta_record by (date, duration, key)

Revision ID: d7a4c2e9f1b6
Revises: c5e2a7b3d9f4
Create Date: 2026-12-11 10:30:00

A record is the value of a metric over one window: a run that recomputes
the window updates it. Weekly records cover a calendar week and are dated
by its Monday, so the weekly rows dated on other days go.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "d7a4c2e9f1b6"
down_revision = "c5e2a7b3d9f4"
branch_labels = None
depends_on = None

PKEY = "sta_record_pkey"


def upgrade() -> None:
    op.execute(
        "DELETE FROM sta_record WHERE id NOT IN "
        "(SELECT max(id) FROM sta_record GROUP BY date, duration, key)"
    )
    op.execute(
        "DELETE FROM sta_record "
        "WHERE duration = 'week' AND extract(isodow FROM date) <> 1"
    )
    op.drop_constraint(PKEY, "sta_record", type_="primary")
    op.drop_column("sta_record", "id")
    op.create_primary_key(PKEY, "sta_record", ["date", "duration", "key"])


def downgrade() -> None:
    op.drop_constraint(PKEY, "sta_record", type_="primary")
    op.add_column(
        "sta_record",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
    )
    op.create_primary_key(PKEY, "sta_record", ["date", "duration", "key", "id"])
