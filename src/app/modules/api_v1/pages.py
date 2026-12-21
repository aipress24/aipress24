# Copyright (c) 2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only
"""Web pages to manage API keys: one's own, and everybody's for admins.

They are added to the preferences and admin blueprints, which bring their
access checks and menus, rather than defined there: those modules may not
depend on the API.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, ClassVar, cast

import sqlalchemy as sa
from flask import (
    Flask,
    Response,
    current_app,
    flash,
    g,
    has_request_context,
    make_response,
    redirect,
    render_template,
    request,
)
from flask.views import MethodView
from flask_security.decorators import auth_required
from loguru import logger
from werkzeug import Response as WerkzeugResponse
from werkzeug.exceptions import NotFound

from app.flask.extensions import db
from app.flask.lib.nav import nav
from app.flask.routing import url_for
from app.logging import report_failure
from app.models.auth import User
from app.modules.admin import blueprint as admin_blueprint
from app.modules.preferences import blueprint as preferences_blueprint
from app.services.emails import ApiKeyCreatedMail

from .models import ApiToken
from .tokens import (
    LIFETIMES,
    MAX_NAME_LENGTH,
    MEMBER_SCOPES,
    TokenRefusedError,
    active_tokens,
    issue_member_token,
    revoke_token,
)

CONTACT = "contact@aipress24.com"


class ApiKeysView(MethodView):
    """Clés d'API."""

    # A key outlives the session that creates it: ask for the password again
    # when the login is not recent.
    decorators: ClassVar[list] = [
        auth_required(
            "session",
            within=lambda: current_app.config.get("SECURITY_FRESHNESS", timedelta(0)),
        )
    ]

    def get(self) -> Response:
        return _render_keys()

    def post(self) -> Response:
        user = cast("User", g.user)
        try:
            token, secret = issue_member_token(
                db.session,
                user,
                request.form.get("name", ""),
                request.form.getlist("scopes"),
                request.form.get("days", type=int),
            )
        except TokenRefusedError as exc:
            return _render_keys(error=str(exc))
        db.session.commit()
        logger.info("API key {} issued by user {}", token.id, user.id)
        _alert_owner(user, token)
        return _render_keys(secret=secret)


def _alert_owner(user: User, token: ApiToken) -> None:
    """Tell the member by email, in case they did not create the key themselves."""
    expires_at = token.expires_at
    mail = ApiKeyCreatedMail(
        sender=CONTACT,
        sender_mail=CONTACT,
        recipient=user.email,
        key_name=token.name,
        scopes=[MEMBER_SCOPES[scope] for scope in token.scopes],
        expires_on=f"{expires_at:%d/%m/%Y}" if expires_at else "",
        keys_url=url_for("preferences.api_keys", _external=True),
    )
    try:
        mail.send()
    except Exception as exc:
        # The key exists, and its secret can only be shown now.
        report_failure(f"Alert for API key {token.id} not sent", exc)


def _render_keys(secret: str = "", error: str = "") -> Response:
    response = make_response(
        render_template(
            "api_v1/api_keys.j2",
            title="Clés d'API",
            tokens=active_tokens(db.session, cast("User", g.user)),
            member_scopes=MEMBER_SCOPES,
            lifetimes=LIFETIMES,
            max_name_length=MAX_NAME_LENGTH,
            secret=secret,
            error=error,
            form=request.form,
        ),
        422 if error else 200,
    )
    response.cache_control.no_store = True
    return response


@preferences_blueprint.post("/api-keys/revoke-all")
@nav(hidden=True)
def revoke_all_api_keys() -> WerkzeugResponse:
    """Revoke every key of the member."""
    tokens = active_tokens(db.session, cast("User", g.user))
    for token in tokens:
        revoke_token(token)
    db.session.commit()
    logger.info("{} API keys revoked by user {}", len(tokens), g.user.id)
    flash("Toutes vos clés sont révoquées.")
    return redirect(url_for("preferences.api_keys"))


@preferences_blueprint.post("/api-keys/<int:token_id>/revoke")
@nav(hidden=True)
def revoke_api_key(token_id: int) -> WerkzeugResponse:
    """Revoke one of the member's own keys."""
    _revoke(ApiToken.id == token_id, ApiToken.user_id == g.user.id)
    return redirect(url_for("preferences.api_keys"))


@admin_blueprint.get("/api-keys")
@nav(parent="index", icon="key", label="Clés d'API")
def api_keys() -> str:
    """Every active key."""
    return render_template(
        "api_v1/admin_api_keys.j2",
        title="Clés d'API actives",
        tokens=active_tokens(db.session),
    )


@admin_blueprint.post("/api-keys/<int:token_id>/revoke")
@nav(hidden=True)
def admin_revoke_api_key(token_id: int) -> WerkzeugResponse:
    """Revoke anybody's key."""
    _revoke(ApiToken.id == token_id)
    return redirect(url_for("admin.api_keys"))


def remind_of_keys(_app: Flask, user: User, **_kwargs: Any) -> None:
    """After a password change, recall the keys that still act for the member."""
    # `flask users change_password` has nobody to show a message to.
    if not has_request_context():
        return
    count = len(active_tokens(db.session, user))
    if count:
        flash(
            f"Vos clés d'API restent valables ({count}). En cas de doute, "
            "révoquez-les dans Préférences, « Clés d'API »."
        )


def _revoke(*criteria: sa.ColumnElement[bool]) -> None:
    token = db.session.scalar(sa.select(ApiToken).where(*criteria))
    if token is None:
        raise NotFound
    revoke_token(token)
    db.session.commit()
    logger.info("API key {} revoked by user {}", token.id, g.user.id)
    flash("La clé est révoquée.")


preferences_blueprint.add_url_rule(
    "/api-keys", view_func=ApiKeysView.as_view("api_keys")
)
