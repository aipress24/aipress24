# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

from __future__ import annotations

from arrow import now
from flask_sqlalchemy.session import Session
from sqlalchemy import false, func, select, true
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import scoped_session

from app.constants import LABEL_MODIFICATION_ORGANISATION, LOCAL_TZ
from app.flask.extensions import db
from app.flask.sqla import get_obj
from app.models.auth import User, clone_kycprofile, require_profile
from app.models.organisation import Organisation


def get_user_per_email(email: str) -> User | None:
    """Return the active, non-clone, non-deleted User with this email.

    The comparison is normalised on both sides: input is `strip()` +
    `lower()`-ed, and the column is matched via
    `lower(trim(User.email))` so legacy rows imported with stray
    whitespace still surface. Without `trim`, the lookup would silently
    miss e.g. " sf@abilian.com " in the DB.
    """
    email = email.strip().lower()
    if not email:
        return None
    if "@" not in email:
        return None
    stmt = select(User).where(
        User.active == true(),
        User.is_clone == false(),
        User.deleted_at.is_(None),
        func.lower(func.trim(User.email)) == email,
    )
    return db.session.scalar(stmt)


def _remove_organisational_roles(user: User) -> None:
    # Question: shall we remove all this:
    # for role in ("PRESS_MEDIA", "PRESS_RELATIONS",  "EXPERT", "ACADEMIC", "TRANSFORMER" ):
    user.remove_role("LEADER")


def _remove_user_organisation(user: User) -> None:
    previous_organisation = user.organisation
    if previous_organisation:
        _remove_organisational_roles(user)
        user.organisation_id = None


def _remove_user_profile_organisation(user: User) -> None:
    new_profile = clone_kycprofile(require_profile(user))
    new_profile.info_professionnelle["nom_adm"] = ""
    new_profile.info_professionnelle["nom_agence_rp"] = ""
    new_profile.info_professionnelle["nom_group_com"] = ""
    new_profile.info_professionnelle["nom_groupe_presse"] = ""
    new_profile.info_professionnelle["nom_media_instit"] = ""
    new_profile.info_professionnelle["nom_orga"] = ""
    new_profile.info_professionnelle["nom_media"] = []
    user.profile = new_profile


def _remove_role_assignment_organisation(user: User) -> None:
    previous_org = user.organisation
    if not previous_org:
        return
    from app.enums import EXTERNAL_ROLES
    from app.modules.bw.bw_activation.models import BusinessWall, RoleAssignment

    db_session = db.session

    bw_ids = list(
        db_session.scalars(
            select(BusinessWall.id).where(
                BusinessWall.organisation_id == previous_org.id
            )
        )
    )
    if bw_ids:
        db_session.execute(
            db.delete(RoleAssignment).where(
                RoleAssignment.user_id == user.id,
                RoleAssignment.business_wall_id.in_(bw_ids),
                RoleAssignment.role_type.notin_(EXTERNAL_ROLES),
            )
        )


def _set_user_organisation_id(user: User, org_id: int) -> None:
    user.organisation_id = org_id


def _set_user_profile_organisation(user: User, organisation: Organisation) -> None:
    new_profile = clone_kycprofile(require_profile(user))
    name = organisation.name
    # Use bw_type if available, or default to nom_orga
    bw_type = organisation.bw_active
    if bw_type:
        # new BW enum (BWType) of bw model
        match bw_type:
            case "media" | "corporate_media" | "union" | "micro":
                new_profile.info_professionnelle["nom_media"] = [name]
            case "pr":
                new_profile.info_professionnelle["nom_agence_rp"] = name
            case _:  # "academics"  "leaders_experts"  "transformers"
                new_profile.info_professionnelle["nom_orga"] = name
    else:
        new_profile.info_professionnelle["nom_orga"] = name
    user.profile = new_profile


def commit_session(db_session: scoped_session[Session]) -> str:
    """Commit the session with error handling.

    Note: This function should only be called at request boundaries (views/controllers),
    not inside utility functions. Utility functions should use flush() instead.
    """
    error = ""
    try:
        db_session.commit()
    except IntegrityError as e:
        db_session.rollback()
        error = str(e)
    return error


def flush_session(db_session: scoped_session[Session]) -> None:
    """Flush the session without committing.

    Use this in utility functions to make changes visible within the transaction
    without actually committing to the database. An `IntegrityError`
    propagates: the request's transaction cannot go on after it.
    """
    db_session.flush()


def _check_bw_owner_removal(user: User) -> str:
    """Check if the user is a BW owner and cannot be removed from their org."""
    org = user.organisation
    if org:
        from app.enums import BWStatus
        from app.modules.bw.bw_activation.models import BusinessWall

        # Query for an ACTIVE BusinessWall associated with this organisation
        # where the user is the owner
        stmt = select(BusinessWall).where(
            BusinessWall.organisation_id == org.id,
            BusinessWall.owner_id == user.id,
            BusinessWall.status == BWStatus.ACTIVE.value,
        )
        bw = db.session.execute(stmt).scalars().first()
        if bw:
            return (
                "L'utilisateur est Business Wall owner du BW de "
                "l'organisation et ne peut pas en être retiré."
            )
    return ""


def set_user_organisation(user: User, organisation: Organisation) -> str:
    """Change the user's Organisation with the provided one, adapting
    (some) KYC fields.

    Note: This function flushes but does NOT commit. The caller is responsible
    for committing at the request boundary.
    """
    db_session = db.session

    if error := _check_bw_owner_removal(user):
        return error

    _remove_user_organisation(user)
    _remove_user_profile_organisation(user)
    _set_user_organisation_id(user, organisation.id)
    user.organisation = organisation
    _set_user_profile_organisation(user, organisation)
    _mark_user_as_modified(user)
    db_session.merge(user)
    db_session.merge(organisation)
    flush_session(db_session)
    return ""


def _delete_organisation_from_db(
    db_session: scoped_session[Session], organisation: Organisation
) -> bool:
    """Attempt to delete organisation from database.

    Note: This uses flush to test if delete will succeed. The caller is
    responsible for committing at the request boundary.
    """
    try:
        db_session.delete(organisation)
        db_session.flush()
        return True
    except IntegrityError:
        # Probable cause : foreign key constraint violation, some Article or other item is
        # referenced by the Organisation
        db_session.rollback()
    return False


def _mark_organisation_as_deleted(
    db_session: scoped_session[Session], organisation: Organisation
) -> None:
    """Mark organisation as soft-deleted.

    Note: This flushes but does NOT commit. The caller is responsible
    for committing at the request boundary.
    """
    from app.modules.bw.bw_activation.models import clear_business_wall_mirror
    from app.signals import org_deactivated

    organisation.active = False

    # as a security, remove link to any remaining BW
    clear_business_wall_mirror(organisation)

    organisation.deleted_at = now(LOCAL_TZ)
    db_session.merge(organisation)
    db_session.flush()

    org_deactivated.send(organisation)


def gc_organisation(organisation: Organisation | None) -> bool:
    """If the provided Organisation is of type AUTO and has no member: delete it.

    Return True is deletion occured.
    """
    if not organisation or organisation.has_bw or len(organisation.members) > 0:
        return False

    # Check if ANY BusinessWall exists for this organization (even if org.bw_id is not set)
    from app.modules.bw.bw_activation.models import BusinessWall

    stmt = (
        select(func.count())
        .select_from(BusinessWall)
        .where(BusinessWall.organisation_id == organisation.id)
    )
    if (db.session.scalar(stmt) or 0) > 0:
        return False

    # AUTO organisation with zero member: delete it
    db_session = db.session
    if not _delete_organisation_from_db(db_session, organisation):
        _mark_organisation_as_deleted(db_session, organisation)
    return True


def gc_all_auto_organisations() -> int:
    """Garbage collect all inactive/AUTO Organisation with no member.

    Return True is deletion occured.
    """
    from app.modules.bw.bw_activation.models import BusinessWall

    db_session = db.session
    # Subquery to find all organisation IDs that have a BusinessWall
    bw_org_ids_stmt = select(BusinessWall.organisation_id).where(
        BusinessWall.organisation_id.is_not(None)
    )

    stmt = select(Organisation).where(
        Organisation.deleted_at.is_(None),
        Organisation.bw_id.is_(None),
        ~Organisation.members.any(),
        ~Organisation.id.in_(bw_org_ids_stmt),
    )
    empty_orgs = db_session.scalars(stmt)
    counter = 0
    for organisation in empty_orgs:
        if not _delete_organisation_from_db(db_session, organisation):
            _mark_organisation_as_deleted(db_session, organisation)
        counter += 1
    return counter


def _mark_user_as_modified(user: User) -> None:
    dt_now = now(LOCAL_TZ)
    user.modified_at = dt_now
    user.validated_at = dt_now
    user.validation_status = LABEL_MODIFICATION_ORGANISATION


def remove_user_organisation(user: User) -> str:
    """Remove user from their organisation.

    Note: This flushes but does NOT commit. The caller is responsible
    for committing at the request boundary.
    """
    db_session = db.session

    if error := _check_bw_owner_removal(user):
        return error

    _remove_role_assignment_organisation(user)
    _remove_user_organisation(user)
    _remove_user_profile_organisation(user)
    _mark_user_as_modified(user)
    db_session.merge(user)
    flush_session(db_session)
    return ""


def set_user_organisation_from_ids(user_id: int, org_id: int) -> str:
    """Change the user's Organisation with the provided one, adapting
    (some) KYC fields. Inputs are IDs.

    Note: This flushes but does NOT commit. The caller is responsible
    for committing at the request boundary.
    """
    user = get_obj(user_id, User)
    organisation = get_obj(org_id, Organisation)  # Fixed: was user_id
    db_session = db.session

    if error := _check_bw_owner_removal(user):
        return error

    _remove_user_organisation(user)
    _remove_user_profile_organisation(user)
    _set_user_organisation_id(user, organisation.id)
    user.organisation = organisation
    _set_user_profile_organisation(user, organisation)
    _mark_user_as_modified(user)
    db_session.merge(user)
    db_session.merge(organisation)
    flush_session(db_session)
    return ""


def toggle_org_active(org: Organisation) -> None:
    """Toggle organisation active status.

    Note: This flushes but does NOT commit. The caller is responsible
    for committing at the request boundary.
    """
    from app.signals import org_activated, org_deactivated

    db_session = db.session
    org.active = not org.active
    db_session.merge(org)
    db_session.flush()

    if org.active:
        org_activated.send(org)
    else:
        org_deactivated.send(org)


def merge_organisation(org: Organisation) -> None:
    """Merge organisation changes into session.

    Note: This flushes but does NOT commit. The caller is responsible
    for committing at the request boundary.
    """
    db_session = db.session
    db_session.merge(org)
    db_session.flush()


def delete_full_organisation(org: Organisation) -> str:
    """Full deletion or Organisation.

    step 1: check if organisation has an associated BusinessWall.
    step 2: remove users organisation link and their roles.
    step 3: mark organisation as deleted
    """
    # import here to avoid circular imports
    from app.modules.bw.bw_activation.models import BusinessWall

    db_session = db.session

    # Block deletion if ANY BusinessWall exists for this organization
    stmt = (
        select(func.count())
        .select_from(BusinessWall)
        .where(BusinessWall.organisation_id == org.id)
    )
    if (db.session.scalar(stmt) or 0) > 0:
        return (
            "L'organisation a un Business Wall associé et ne peut pas être supprimée. "
            "Veuillez d'abord supprimer le Business Wall."
        )

    # Step 2: Remove users organisation link and their roles
    current_members = org.members
    for user in current_members:
        _remove_organisational_roles(user)
        user.organisation_id = None
        _remove_user_profile_organisation(user)
        _mark_user_as_modified(user)
        db_session.merge(user)

    # Step 3: Mark organisation as deleted
    _mark_organisation_as_deleted(db_session, org)
    return ""
