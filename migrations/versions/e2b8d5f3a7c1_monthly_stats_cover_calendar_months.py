# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""monthly stats records cover calendar months

Revision ID: e2b8d5f3a7c1
Revises: d7a4c2e9f1b6
Create Date: 2026-12-14 10:00:00

Monthly records cover a calendar month and are dated by its 1st, so the
monthly rows dated on other days go.
"""

from __future__ import annotations

from alembic import op

# revision identifiers, used by Alembic.
revision = "e2b8d5f3a7c1"
down_revision = "d7a4c2e9f1b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "DELETE FROM sta_record "
        "WHERE duration = 'month' AND extract(day FROM date) <> 1"
    )


def downgrade() -> None:
    """The deleted rows were superseded: nothing to restore."""
