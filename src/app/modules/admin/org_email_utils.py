# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

from __future__ import annotations

from uuid import UUID

from app.models.organisation import Organisation

from .invitations import (
    cancel_invitation_users,
    emails_invited_to_organisation,
    invite_users,
)
from .utils import get_user_per_email, remove_user_organisation, set_user_organisation


def remove_members_emails(org: Organisation, mails_to_remove: set[str]) -> list[str]:
    """Remove members from organisation by emails; return the refusals."""
    errors = []
    for member in org.members:
        if member.email.lower() not in mails_to_remove:
            continue
        if error := remove_user_organisation(member):
            errors.append(f"{member.email} : {error}")
    return errors


def add_members_emails(org: Organisation, mails_to_add: set[str]) -> list[str]:
    """Add members to organisation by emails; return the refusals."""
    errors = []
    for mail in mails_to_add:
        user = get_user_per_email(mail)
        if not user:
            continue
        if error := set_user_organisation(user, org):
            errors.append(f"{user.email} : {error}")
    return errors


def change_members_emails(
    org: Organisation,
    raw_mails: str,
    remove_only: bool = False,
    never_remove: str | list[str] | None = None,
) -> list[str]:
    """Update organisation members by emails; return the refusals."""
    updated_mails = set(raw_mails.lower().split())

    if never_remove:
        if isinstance(never_remove, str):
            never_remove = [never_remove]
        keep_mails: set[str] = {m.lower() for m in never_remove}
    else:
        keep_mails = set()

    current_emails: set[str] = {u.email.lower() for u in org.members}

    mails_to_remove = {
        m for m in current_emails if m not in updated_mails and m not in keep_mails
    }
    errors = remove_members_emails(org, mails_to_remove)

    if remove_only:
        return errors

    mails_to_add = {m for m in updated_mails if m not in current_emails}
    return errors + add_members_emails(org, mails_to_add)


def change_invitations_emails(
    org: Organisation, raw_mails: str, bw_id: UUID | None = None
) -> None:
    new_mails = list(set(raw_mails.split()))  # keep mail case
    new_mails_lower = {m.lower() for m in new_mails}
    current_invitations = emails_invited_to_organisation(org.id)
    canceled = [m for m in current_invitations if m.lower() not in new_mails_lower]
    cancel_invitation_users(canceled, org.id)
    if new_mails:
        invite_users(new_mails, org.id, bw_id=bw_id)
