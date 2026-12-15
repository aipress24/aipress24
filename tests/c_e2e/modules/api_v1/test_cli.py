# Copyright (c) 2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only
"""Integration tests for the ``flask api-token`` command group."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from flask import Flask
from sqlalchemy.orm import Session

from app.models.auth import User
from app.modules.api_v1.models import ApiToken
from app.modules.api_v1.tokens import issue_token


def _user(db_session: Session) -> User:
    user = User(email=f"cli-{uuid.uuid4().hex[:8]}@example.com", active=True)
    db_session.add(user)
    db_session.commit()
    return user


def _tokens_of(db_session: Session, user: User) -> list[ApiToken]:
    db_session.expire_all()
    stmt = sa.select(ApiToken).where(ApiToken.user_id == user.id)
    return list(db_session.scalars(stmt))


def test_issue_requires_explicit_scopes(app: Flask, db_session: Session) -> None:
    user = _user(db_session)

    result = app.test_cli_runner().invoke(
        args=["api-token", "issue", "--email", user.email]
    )

    assert result.exit_code != 0
    assert "--scopes" in result.output
    assert _tokens_of(db_session, user) == []


def test_issue_expires_by_default(app: Flask, db_session: Session) -> None:
    user = _user(db_session)

    result = app.test_cli_runner().invoke(
        args=["api-token", "issue", "--email", user.email, "--scopes", "read:content"]
    )

    assert result.exit_code == 0, result.output
    [token] = _tokens_of(db_session, user)
    assert token.scopes == ["read:content"]
    assert token.expires_at is not None
    assert token.is_usable()
    assert token.is_expired(datetime.now(UTC) + timedelta(days=91))


def test_list_shows_each_token_state(app: Flask, db_session: Session) -> None:
    user = _user(db_session)
    past = datetime.now(UTC) - timedelta(days=1)
    issue_token(db_session, user, "live", ["read:content"], None)
    issue_token(db_session, user, "old", ["read:content"], past)
    revoked, _ = issue_token(db_session, user, "gone", ["read:content"], None)
    revoked.revoked_at = past
    db_session.commit()

    result = app.test_cli_runner().invoke(
        args=["api-token", "list", "--email", user.email]
    )

    assert result.exit_code == 0, result.output
    states = {
        name: line
        for line in result.output.splitlines()
        for name in ("live", "old", "gone")
        if line.endswith(f":: {name}")
    }
    assert "[active]" in states["live"]
    assert "[expired]" in states["old"]
    assert "[revoked]" in states["gone"]


def test_list_prints_a_name_that_looks_like_markup(
    app: Flask, db_session: Session
) -> None:
    user = _user(db_session)
    issue_token(db_session, user, "acme [/x]", ["read:content"], None)
    db_session.commit()

    result = app.test_cli_runner().invoke(
        args=["api-token", "list", "--email", user.email]
    )

    assert result.exit_code == 0, result.output
    assert "acme [/x]" in result.output
