# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Ticket #0132 part 3 — « Accepter » a Sujet → create a Commande.

Workflow expected by Erick (2026-05-22) :

    Author publishes Sujet → arrives in target media's NEWSROOM/Sujets
    list. Rédac chef opens it, clicks « Accepter » → a Commande is
    materialised in NEWSROOM/Commandes (with the sujet's title and
    body, owned by the rédac chef who accepted, media_id pinned to
    their org). The sujet itself moves to ACCEPTED so it stops
    showing up as « new » and the action can't fire twice. The
    author gets a cloche + email notification so they know their
    proposal has been picked up.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

import sqlalchemy as sa
from svcs.flask import container

from app.flask.extensions import db
from app.logging import report_failure
from app.models.lifecycle import PublicationStatus
from app.modules.wip.models.newsroom.commande import Commande
from app.modules.wip.models.newsroom.sujet import Sujet
from app.modules.wip.redac_chef import is_redac_chef_of_org
from app.services.notifications import NotificationService

if TYPE_CHECKING:
    from sqlalchemy.engine import CursorResult

    from app.models.auth import User


# ── Pure decision helpers ───────────────────────────────────────────
#
# The acceptance flow has three pure pieces : the precondition check
# (org match + sujet status), the Commande field mapping from the
# sujet, and the « should we notify the author » skip rule. Each is
# extracted so the rules can be unit-tested at microsecond speed
# without a DB fixture. The rédac-chef check stays in the orchestrator
# below (it needs a DB lookup).


def validate_basic_acceptance(
    *,
    accepter_org_id: int | None,
    sujet_media_id: int | None,
    sujet_status: Any,
) -> None:
    """Raise `ValueError` if the basic preconditions for accepting a
    sujet aren't met. Doesn't cover the rédac-chef check — that's
    DB-coupled and lives in the orchestrator.

    Two rules :

    1. The accepter must belong to the target media organisation
       (`accepter.organisation_id == sujet.media_id`). Otherwise an
       outsider can hijack the sujet (security VULN-001 prequel).
    2. The sujet must be in PUBLIC status — a DRAFT sujet hasn't been
       offered yet, and an ARCHIVED one has already been accepted
       (or refused). Pin so the orchestrator can't fire twice.
    """
    if accepter_org_id != sujet_media_id:
        msg = (
            "User is not authorized to accept this sujet — must be a "
            "member of the target media organisation"
        )
        raise ValueError(msg)

    if sujet_status != PublicationStatus.PUBLIC:
        msg = f"Cannot accept sujet: not in PUBLIC status (got {sujet_status})"
        raise ValueError(msg)


def build_commande_payload(
    sujet: Sujet,
    accepter_id: int,
    date_parution_prevue: datetime | None = None,
) -> dict:
    """Map a sujet onto the field set for a new Commande row.

    Pure — no DB ; the orchestrator passes the result to
    `Commande(**payload)`. Encodes the business rules :

    - `owner_id` = `commanditaire_id` = the accepter: the owner of a
      commande is whoever places it (the rédac chef) ;
      `destinataire_id` = the sujet's author, who will write it.
    - `media_id` mirrors the sujet's: the accepter's own media, which
      is also the `publisher_id` (« Commande passée par »).
    - `brief` defaults to "" when the author didn't fill one (NOT
      NULL column on Commande).
    - `status = DRAFT` — the rédac chef tweaks it, then validates it.
    - `date_bouclage` defaults to the sujet's `date_parution_prevue`
      so the NOT-NULL column gets a sensible starting point ; the
      rédac chef can adjust it. `date_paiement` is left
      unset — it left the form with #0343, and inventing one would put
      a date nobody chose on the commande.
    - `date_parution_prevue` is left unset — the sujet proposal end date
      is not copied to the commande publication date, which will be
      entered when editing the commande.
    - Metadata ("genre", "section", "topic", "sector", "pays_zip_ville",
      "pays_zip_ville_detail") are copied from the sujet.
    """
    payload = {
        "owner_id": accepter_id,
        "commanditaire_id": accepter_id,
        "destinataire_id": sujet.owner_id,
        "media_id": sujet.media_id,
        "publisher_id": sujet.media_id,
        "titre": sujet.titre,
        "contenu": sujet.contenu,
        "brief": sujet.brief or "",
        "status": PublicationStatus.DRAFT,
        "date_limite_validite": sujet.date_limite_validite or "",
        "date_bouclage": sujet.date_parution_prevue or "",
        "genre": sujet.genre or "",
        "section": sujet.section or "",
        "topic": sujet.topic or "",
        "sector": sujet.sector or "",
        "pays_zip_ville": sujet.pays_zip_ville or "",
        "pays_zip_ville_detail": sujet.pays_zip_ville_detail or "",
    }
    if date_parution_prevue is not None:
        payload["date_parution_prevue"] = date_parution_prevue
    return payload


def is_notification_eligible(author: Any) -> bool:
    """Return True iff `author` should receive the acceptance cloche.

    Skips the anonymous / missing-author cases up-front so the
    orchestrator can return without touching the notification
    service."""
    if author is None:
        return False
    return not getattr(author, "is_anonymous", False)


# ── Orchestrators ───────────────────────────────────────────────────


def check_can_decide(sujet: Sujet, user: User) -> None:
    """Raise `ValueError` unless `user` may accept or refuse `sujet`.

    Only the rédac chef of the target media, and only a PUBLIC (received)
    sujet. Membership of the target media is required on top of
    `is_redac_chef_of_org`, which also admits a Business Wall manager
    from another organisation.
    """
    validate_basic_acceptance(
        accepter_org_id=user.organisation_id,
        sujet_media_id=sujet.media_id,
        sujet_status=sujet.status,
    )
    if not is_redac_chef_of_org(user, sujet.media_id):
        msg = (
            "User is not authorized to decide on this sujet — only the "
            "rédac chef of the target media may accept or refuse it"
        )
        raise ValueError(msg)


def accept_sujet_as_commande(
    sujet: Sujet,
    accepter: User,
    date_parution_prevue: datetime | None = None,
) -> Commande:
    """Materialise a Commande from `sujet`, move sujet to ACCEPTED.

    Args:
        sujet: the PUBLIC sujet to accept.
        accepter: the user accepting, who must pass `check_can_decide`.
        date_parution_prevue: optional publication date for the commande.

    Returns:
        the newly-created (and flushed) Commande row.

    Raises:
        ValueError: if the accepter isn't authorised, or the sujet isn't
            PUBLIC in the database — a concurrent acceptance or refusal
            got there first.
    """
    check_can_decide(sujet, accepter)
    _move_out_of_public(sujet, PublicationStatus.ACCEPTED)

    effective_date = date_parution_prevue or getattr(
        sujet, "date_parution_prevue", None
    )
    if effective_date is None:
        effective_date = datetime.now(UTC) + timedelta(days=7)

    payload = build_commande_payload(
        sujet, accepter.id, date_parution_prevue=effective_date
    )
    commande = Commande(**payload)
    db.session.add(commande)
    db.session.flush()
    return commande


def refuse_sujet(sujet: Sujet, refuser: User) -> None:
    """Refuse a received sujet — mark it REJECTED without creating a Commande.

    Same gate as acceptance (`check_can_decide`).

    Raises:
        ValueError: if the refuser isn't authorised or the sujet isn't
            PUBLIC in the database.
    """
    check_can_decide(sujet, refuser)
    _move_out_of_public(sujet, PublicationStatus.REJECTED)


def _move_out_of_public(sujet: Sujet, status: PublicationStatus) -> None:
    """Set `status` on `sujet` only if the database still holds it PUBLIC.

    The conditional update is the claim: of two concurrent decisions on
    one sujet, the second updates no row and is refused.
    """
    result = db.session.execute(
        sa.update(Sujet)
        .where(
            Sujet.id == sujet.id,
            Sujet.status == PublicationStatus.PUBLIC,
        )
        .values(status=status)
        .execution_options(synchronize_session=False)
    )
    if cast("CursorResult", result).rowcount != 1:
        msg = f"Cannot decide on sujet {sujet.id}: not in PUBLIC status any more"
        raise ValueError(msg)
    db.session.expire(sujet, ["status"])


def notify_author_of_sujet_acceptance(
    *,
    author: User,
    accepter: User,
    sujet_title: str,
    commande_url: str,
) -> None:
    """Post an in-app notification to the sujet author when the rédac
    chef accepts their proposal (ticket #0132 part 3).

    The mail side-effect lives in the route handler — this helper is
    in-app only so a flaky transport doesn't undo the state change.
    """
    if not is_notification_eligible(author):
        return
    try:
        message = (
            f"Votre sujet « {sujet_title} » a été accepté par {accepter.full_name}."
        )
        container.get(NotificationService).post(author, message, url=commande_url)
    except Exception as exc:
        report_failure("sujet acceptance: in-app notification failed", exc)


def notify_author_of_sujet_refusal(
    *,
    author: User,
    refuser: User,
    sujet_title: str,
    sujet_url: str,
) -> None:
    """Post an in-app notification to the sujet author when the rédac
    chef refuses their proposal (ticket #0225)."""
    if not is_notification_eligible(author):
        return
    try:
        message = f"Votre sujet « {sujet_title} » a été refusé par {refuser.full_name}."
        container.get(NotificationService).post(author, message, url=sujet_url)
    except Exception as exc:
        report_failure("sujet refusal: in-app notification failed", exc)
