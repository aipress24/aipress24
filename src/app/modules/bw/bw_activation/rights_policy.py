# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Cession de droits — policy helpers (MVP v0).

See `local-notes/specs/cession-droits-mvp.md`. Central helpers
consumed both from the publishing hook (snapshot) and from the wire
purchase route (eligibility gate).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import sqlalchemy as sa

from app.enums import BWStatus, BWType
from app.flask.extensions import db
from app.modules.bw.bw_activation.models.business_wall import BusinessWall

if TYPE_CHECKING:
    from app.models.auth import User
    from app.modules.wire.models import Post


DEFAULT_POLICY: dict[str, Any] = {
    "option": "all_subscribed",
    "media_ids": [],
}

_VALID_OPTIONS = {"all_subscribed", "whitelist", "blacklist", "none"}

# BW types that hold reproduction rights on their content, and set the
# policy its sales follow:
# - `media`: the publisher of staff-produced articles.
# - `micro`: a journalist-in-micro-entreprise, per the platform CGV the
#   rights holder of their own production (#0112).
# - `news_agency`: the agency employing the journalists (#0421).
#
# Taken from `BWType` rather than spelled as bare strings: these values
# are matched against `BusinessWall.bw_type` in SQL, so a rename on the
# enum that these tuples did not follow would close the cession gate for
# every media, silently and with a green suite.
RIGHTS_HOLDER_BW_TYPES: tuple[str, ...] = (
    BWType.MEDIA.value,
    BWType.MICRO.value,
    BWType.NEWS_AGENCY.value,
)

# BW types that may buy a licence. A separate list: a news agency sells
# its content without being a buyer.
_BUYER_BW_TYPES: tuple[str, ...] = (BWType.MEDIA.value, BWType.MICRO.value)


def normalise_policy(raw: dict[str, Any] | None) -> dict[str, Any]:
    """What a stored policy means — decided here and nowhere else.

    An absent policy, and one carrying an option outside
    `_VALID_OPTIONS`, both mean the pre-MVP default: every subscribed
    media may buy. `media_ids` come back as strings, which is what the
    evaluator compares against.

    Both readers go through this. `is_eligible_for_cession` used to
    read `post.rights_sales_snapshot` raw and hand the unchecked option
    straight to `evaluate_cession_policy`, whose fallback arm *granted*
    the purchase — so a typo'd or pre-MVP snapshot authorised a rights
    sale by a route this validation never covered.
    """
    if not raw or raw.get("option") not in _VALID_OPTIONS:
        return dict(DEFAULT_POLICY)
    return {
        "option": raw["option"],
        "media_ids": [str(x) for x in raw.get("media_ids", [])],
    }


def get_policy(bw: BusinessWall | None) -> dict[str, Any]:
    """Return the BW's current policy, falling back to `all_subscribed`.

    A BW with no explicit configuration preserves the pre-MVP behaviour
    (every subscribed media can buy cessions on its content).
    """
    return normalise_policy(None if bw is None else bw.rights_sales_policy)


def snapshot_policy_for(bw: BusinessWall | None) -> dict[str, Any]:
    """Freeze the BW's current policy for writing onto a Post."""
    return get_policy(bw)


def evaluate_cession_policy(option: str, buyer_bw_id: str, media_ids: set[str]) -> bool:
    """Pure policy evaluator : given the post's frozen `option`, the
    buyer's BW id, and the set of authorised media ids, decide
    whether the buyer is authorised.

    The match arms :
    - `all_subscribed` → True (every subscribed buyer authorised)
    - `whitelist` → buyer_bw_id must be in media_ids
    - `blacklist` → buyer_bw_id must NOT be in media_ids
    - `none` → False (nobody authorised)
    - unrecognised → False

    The last arm used to return True, which meant an option this
    function did not recognise *authorised* a rights sale. Callers now
    pass an option `normalise_policy` has already checked, so the arm is
    unreachable from production — and where it is reachable at all, a
    policy nobody can read is not grounds for granting a licence.

    Extracted from `is_eligible_for_cession` so the rule is
    unit-testable without a DB session."""
    match option:
        case "all_subscribed":
            return True
        case "whitelist":
            return buyer_bw_id in media_ids
        case "blacklist":
            return buyer_bw_id not in media_ids
        case "none":
            return False
        case _:
            return False


def is_eligible_for_cession(user: User | None, post: Post) -> bool:
    """Can `user` buy a reproduction licence on `post`?

    Rules:
    - The user must have an active BW of type ``media`` or
      ``micro`` (see `_BUYER_BW_TYPES`).
    - The Post's frozen policy must authorise that BW.
    - A Null snapshot (pre-MVP content) is treated as ``all_subscribed``.
    """
    if user is None or user.is_anonymous:
        return False

    buyer_bw = _buyer_media_bw_for(user)
    if buyer_bw is None:
        return False

    snapshot = normalise_policy(post.rights_sales_snapshot)
    media_ids = set(snapshot["media_ids"])

    return evaluate_cession_policy(snapshot["option"], str(buyer_bw.id), media_ids)


def _buyer_media_bw_for(user: User) -> BusinessWall | None:
    """Return the user's active buyer BW (media or micro)."""
    org_id = user.organisation_id
    if org_id is None:
        return None
    stmt = (
        sa.select(BusinessWall)
        .where(BusinessWall.organisation_id == org_id)
        .where(BusinessWall.bw_type.in_(_BUYER_BW_TYPES))
        .where(BusinessWall.status == BWStatus.ACTIVE.value)
        .limit(1)
    )
    return db.session.scalars(stmt).first()


def _collect_candidate_org_ids(post: Post) -> list[int]:
    """Pure helper : given a Post, return the ordered list of
    organisation ids that *could* hold the rights on that post.

    Priority order (preserved verbatim from the original SQL
    query) :
    1. `post.publisher_id` (explicit publisher)
    2. `post.media_id` (the media the post was filed under)
    3. `post.owner.organisation_id` (the user-org link)

    Each candidate is appended only when non-None. Duplicates are
    preserved (the SQL `in_` clause naturally deduplicates ;
    keeping list semantics here makes the priority order
    observable).

    Extracted from `emitter_bw_for_post` so the candidate-
    collection logic is unit-testable without a DB session."""
    candidate_org_ids = [
        org_id for org_id in (post.publisher_id, post.media_id) if org_id is not None
    ]
    owner = post.owner
    if owner is not None and owner.organisation_id is not None:
        candidate_org_ids.append(owner.organisation_id)
    return candidate_org_ids


def emitter_bw_for_post(post: Post) -> BusinessWall | None:
    """Return the BW of the org that emitted a given Post, if any.

    Priority: `post.publisher` (explicit), then `post.media`, then the
    BW tied to the Post owner's organisation. Returns None if no
    rights-holder BW (`RIGHTS_HOLDER_BW_TYPES`) can be resolved — the caller
    should treat that as ``all_subscribed`` (the default).
    """
    candidate_org_ids = _collect_candidate_org_ids(post)
    if not candidate_org_ids:
        return None

    stmt = (
        sa.select(BusinessWall)
        .where(BusinessWall.organisation_id.in_(candidate_org_ids))
        .where(BusinessWall.bw_type.in_(RIGHTS_HOLDER_BW_TYPES))
        .where(BusinessWall.status == BWStatus.ACTIVE.value)
        .limit(1)
    )
    return db.session.scalars(stmt).first()
