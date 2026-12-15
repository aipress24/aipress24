# Copyright (c) 2025-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Mails about a BW subscription's payments: the dunning reminder for a
failed payment (finances-02 §B) and the reminder of a trial's end."""

from __future__ import annotations

from typing import TYPE_CHECKING

from loguru import logger

from app.flask.extensions import db
from app.models.auth import User
from app.modules.bw.bw_activation.subscription_lifecycle import SUBSCRIPTION_GRACE_DAYS
from app.services.emails import BWPaymentFailedMail, BWTrialEndingMail

if TYPE_CHECKING:
    from datetime import datetime

    from app.modules.bw.bw_activation.models import Subscription


def notify_bw_payment_failed(sub: Subscription) -> None:
    """Send a dunning reminder to the BW owner.

    Best-effort: returns quietly on any missing data. Callers should still
    guard against transport errors (the webhook wraps this in try/except so
    a mail failure never blocks event processing).
    """
    recipient = _owner_and_bw_name(sub)
    if recipient is None:
        return
    owner, bw_name = recipient
    mail = BWPaymentFailedMail(
        sender="contact@aipress24.com",
        recipient=owner.email,
        sender_mail="contact@aipress24.com",
        bw_name=bw_name,
        grace_days=SUBSCRIPTION_GRACE_DAYS,
    )
    mail.send()
    logger.info(f"dunning mail sent to {owner.email} for BW {sub.business_wall_id}")


def notify_bw_trial_ending(sub: Subscription, trial_end: datetime) -> None:
    """Remind the BW owner that the trial ends on `trial_end`.

    Same contract as `notify_bw_payment_failed`.
    """
    recipient = _owner_and_bw_name(sub)
    if recipient is None:
        return
    owner, bw_name = recipient
    mail = BWTrialEndingMail(
        sender="contact@aipress24.com",
        recipient=owner.email,
        sender_mail="contact@aipress24.com",
        bw_name=bw_name,
        trial_end=trial_end.strftime("%d/%m/%Y"),
    )
    mail.send()
    logger.info(f"trial reminder sent to {owner.email} for BW {sub.business_wall_id}")


def _owner_and_bw_name(sub: Subscription) -> tuple[User, str] | None:
    """The owner of the subscription's BW, with a mail address, and the BW's
    name; None when either is missing."""
    bw = sub.business_wall
    if bw is None or not bw.owner_id:
        return None
    owner = db.session.get(User, bw.owner_id)
    if owner is None or not owner.email:
        return None
    return owner, getattr(bw, "name_safe", None) or bw.name or "votre Business Wall"
