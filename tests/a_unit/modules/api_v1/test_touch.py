# Copyright (c) 2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only
"""The last-used stamp of an API token is written at most once per period."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.modules.api_v1.models import ApiToken
from app.modules.api_v1.security import LAST_USED_RESOLUTION, touch

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def test_a_never_used_token_is_stamped() -> None:
    token = ApiToken()

    assert touch(token, NOW) is True
    assert token.last_used_at == NOW


def test_a_recent_stamp_is_kept() -> None:
    recent = NOW - LAST_USED_RESOLUTION + timedelta(seconds=1)
    token = ApiToken(last_used_at=recent)

    assert touch(token, NOW) is False
    assert token.last_used_at == recent


def test_an_old_stamp_is_renewed() -> None:
    token = ApiToken(last_used_at=NOW - LAST_USED_RESOLUTION)

    assert touch(token, NOW) is True
    assert token.last_used_at == NOW


def test_a_naive_stamp_is_read_as_utc() -> None:
    recent = (NOW - timedelta(seconds=1)).replace(tzinfo=None)
    token = ApiToken(last_used_at=recent)

    assert touch(token, NOW) is False
