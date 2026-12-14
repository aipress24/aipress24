# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Admin home and dashboard views."""

from __future__ import annotations

from flask import abort, redirect, render_template, request, url_for

from app.flask.lib.nav import nav
from app.modules.admin import blueprint
from app.modules.admin.views._dashboard import DEFAULT_PERIOD, PERIODS, widgets_for

__all__ = ["dashboard", "index"]


@blueprint.route("/")
@nav(icon="cog", label="Admin")
def index():
    """Admin home - redirect to dashboard."""
    return redirect(url_for("admin.dashboard"))


@blueprint.route("/dashboard")
@nav(
    parent="index",
    icon="gauge",
    label="Tableau de bord",
)
def dashboard():
    """Admin dashboard: one chart per metric, by day, week or month."""
    period = PERIODS.get(request.args.get("period", DEFAULT_PERIOD))
    if period is None:
        abort(404)
    return render_template(
        "admin/pages/dashboard.j2",
        title="Tableau de bord",
        periods=PERIODS,
        period=period,
        widgets=widgets_for(period),
    )
