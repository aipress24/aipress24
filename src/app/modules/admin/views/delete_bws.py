# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Admin view to delete all Business Walls."""

from __future__ import annotations

import stripe
from flask import flash, redirect, render_template, request, url_for
from sqlalchemy import update
from stripe import StripeError

from app.flask.extensions import db
from app.logging import warn
from app.models.auth import User
from app.models.organisation import Organisation
from app.modules.admin import blueprint
from app.modules.bw.bw_activation.models import BusinessWall
from app.modules.bw.bw_activation.models.subscription import (
    Subscription,
    SubscriptionStatus,
)
from app.services.stripe.utils import load_stripe_api_key


class StripeCancellationError(Exception):
    """Some linked Stripe subscriptions could not be cancelled."""


def _cancel_stripe_subscriptions() -> int:
    """Cancel every Stripe subscription still linked to a local BusinessWall.

    A cancelled subscription is marked `cancelled`, so a later attempt skips
    it. Raises `StripeCancellationError` when any of them cannot be
    cancelled, Stripe being unconfigured included: the walls must not be
    deleted while Stripe may still bill for them.

    Returns the number of cancelled subscriptions.
    """
    subscriptions = db.session.scalars(
        db.select(Subscription).where(
            Subscription.stripe_subscription_id.is_not(None),
            Subscription.status != SubscriptionStatus.CANCELLED.value,
        )
    ).all()
    if not subscriptions:
        return 0
    if not load_stripe_api_key():
        msg = (
            f"Stripe n'est pas configuré : {len(subscriptions)} abonnement(s) "
            "lié(s) ne peuvent pas être résiliés."
        )
        raise StripeCancellationError(msg)

    failed: list[str] = []
    for sub in subscriptions:
        try:
            stripe.Subscription.delete(sub.stripe_subscription_id)
        except StripeError as e:
            warn(
                f"Failed to cancel Stripe subscription {sub.stripe_subscription_id!r} "
                f"for BW {sub.business_wall_id}: {e}"
            )
            failed.append(str(sub.stripe_subscription_id))
            continue
        sub.status = SubscriptionStatus.CANCELLED.value

    if failed:
        msg = f"Abonnements Stripe non résiliés : {', '.join(failed)}."
        raise StripeCancellationError(msg)
    return len(subscriptions)


def _remove_all_bw() -> int:
    """Remove all Business Walls and clear related user/org fields.

    Mirrors the logic in scripts/remove_all_bw.py, with the addition of
    cancelling linked Stripe subscriptions first.

    Returns the number of BusinessWall records deleted.
    """
    bw_count = db.session.query(BusinessWall).count()
    if bw_count == 0:
        return 0

    # 1. Cancel linked Stripe subscriptions; any failure stops here
    _cancel_stripe_subscriptions()

    # 2. Clear selected_bw_id for all users
    db.session.execute(update(User).values(selected_bw_id=None))

    # 3. Clear BW-related fields on all organisations
    db.session.execute(
        update(Organisation).values(
            bw_id=None,
            bw_active=None,
            bw_name="",
        )
    )

    # 4. Delete all BusinessWall records (cascade handles associated data)
    db.session.query(BusinessWall).delete()

    db.session.commit()
    return bw_count


@blueprint.route("/delete-bws", methods=["GET", "POST"])
def delete_bws():
    """Confirmation page for deletion."""
    bw_count = db.session.query(BusinessWall).count()

    if request.method == "POST":
        try:
            deleted = _remove_all_bw()
        except StripeCancellationError as e:
            # Keep the subscriptions already cancelled marked as such.
            db.session.commit()
            flash(f"Aucun Business Wall supprimé. {e}", "error")
            return redirect(url_for("admin.delete_bws"))
        if deleted:
            flash(
                f"{deleted} Business Wall(s) and associated data have been deleted.",
                "success",
            )
        else:
            flash("No Business Wall records found. Nothing to delete.", "info")
        return redirect(url_for("admin.dashboard"))

    return render_template(
        "admin/pages/delete_bws.j2",
        title="Delete Business Walls",
        bw_count=bw_count,
    )
