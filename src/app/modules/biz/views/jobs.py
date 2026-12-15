# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Marketplace — Job offers views."""

from __future__ import annotations

from typing import cast

from flask import flash, g, redirect, render_template, request, url_for
from wtforms import (
    BooleanField,
    DateField,
    Form,
    IntegerField,
    SelectField,
    SelectMultipleField,
    StringField,
    TextAreaField,
    validators,
)

from app.flask.extensions import db
from app.flask.sqla import get_public_obj
from app.lib.urls import is_web_url
from app.lib.utils import strip_taxonomy_prefix
from app.models.auth import User
from app.models.lifecycle import PublicationStatus
from app.modules.biz import blueprint
from app.modules.biz.models import (
    ApplicationStatus,
    ContractType,
    JobOffer,
    MissionStatus,
)
from app.modules.biz.views._offers_common import (
    date_to_datetime,
    default_new_offer_status,
    emitter_org_id_for,
    euros_to_cents,
    get_user_application,
    handle_apply,
    list_applications,
    mark_filled,
    require_owner,
    update_application_status,
)
from app.modules.bw.bw_activation.models import PermissionType
from app.modules.kyc.dynform import CountrySelectField
from app.modules.kyc.ontology_loader import get_choices as get_ontology_choices
from app.modules.wip.pr_access import check_mission
from app.signals import marketplace_published
from app.ui.geoloc import offer_geoloc_label

# The employer opens a CV link the applicant typed: plain `http` is refused.
CV_URL_SCHEMES = frozenset({"https"})

_CONTRACT_CHOICES = [
    (ContractType.CDI.value, "CDI"),
    (ContractType.CDD.value, "CDD"),
    (ContractType.STAGE.value, "Stage"),
    (ContractType.APPRENTISSAGE.value, "Apprentissage"),
    (ContractType.FREELANCE.value, "Freelance"),
    (ContractType.DOCTORAL.value, "Convention doctorale"),
]

_MAX_SALARY_CENTS = 2**26


class JobOfferForm(Form):
    title = StringField(
        "Intitulé du poste",
        validators=[validators.InputRequired(), validators.Length(max=200)],
    )
    description = TextAreaField(
        "Description",
        validators=[validators.InputRequired(), validators.Length(min=20)],
    )
    statut = SelectField(
        "Statut",
        choices=[],
        validate_choice=False,
        validators=[validators.InputRequired(message="Veuillez choisir un statut.")],
    )
    domain_studient = SelectField(
        "Domaine d'application",
        choices=[],
        validate_choice=False,
        validators=[validators.Optional()],  # required conditionally below
    )
    type_emploi_pro_studient = SelectField(
        "Type d'emploi pro",
        choices=[],
        validate_choice=False,
        validators=[validators.Optional()],
    )
    niveau_etude = SelectField(
        "Niveau d'étude",
        choices=[],
        validate_choice=False,
        validators=[validators.Optional()],
    )
    matiere_etudiee = SelectMultipleField(
        "Matières étudiées",
        choices=[],
        validate_choice=False,
        validators=[validators.Optional()],
    )
    langues = SelectMultipleField(
        "Langues",
        choices=[],
        validate_choice=False,
        validators=[validators.Optional()],
    )
    domain_pro = SelectField(
        "Domaine d'application",
        choices=[],
        validate_choice=False,
        validators=[validators.Optional()],
    )
    type_emploi_pro_journaliste = SelectField(
        "Type d'emploi de Journaliste professionnel",
        choices=[],
        validate_choice=False,
        validators=[validators.Optional()],
    )
    competence_journalisme = SelectMultipleField(
        "Compétences en journalisme",
        choices=[],
        validate_choice=False,
        validators=[validators.Optional()],
    )
    type_emploi_pro_communicant = SelectField(
        "Types d'emplois de Communicants professionnels",
        choices=[],
        validate_choice=False,
        validators=[validators.Optional()],
    )
    competence_relation_presse = SelectMultipleField(
        "Compétences en Relations presse",
        choices=[],
        validate_choice=False,
        validators=[validators.Optional()],
    )
    type_emploi_pro_innovation = SelectField(
        "Types d'emploi dans l'innovation",
        choices=[],
        validate_choice=False,
        validators=[validators.Optional()],
    )
    competence_innovation = SelectMultipleField(
        "Compétences en innovation",
        choices=[],
        validate_choice=False,
        validators=[validators.Optional()],
    )
    remote_partial_time = BooleanField(
        "Télétravail à temps partiel possible", default=False
    )
    remote_full_time = BooleanField("Télétravail à temps plein possible", default=False)
    sector = SelectField(
        "Secteur d'activité",
        choices=[],
        validate_choice=False,
        validators=[validators.Optional()],
    )
    pays_zip_ville = CountrySelectField(
        name="pays_zip_ville",
        name2="pays_zip_ville_detail",
        label="Pays",
        id="pzv",
        id2="pzv_detail",
        label2="Code postal et ville",
        choices=[],
        validate_choice=False,
        readonly=0,
    )
    contract_type = SelectField(
        "Type de contrat",
        choices=_CONTRACT_CHOICES,
        default=ContractType.CDI.value,
    )
    full_time = BooleanField("Temps plein", default=True)
    remote_ok = BooleanField("Télétravail possible", default=False)

    salary_min = IntegerField(
        "Salaire min (€ brut/an)",
        validators=[
            validators.Optional(),
            validators.NumberRange(min=0, max=_MAX_SALARY_CENTS),
        ],
    )
    salary_max = IntegerField(
        "Salaire max (€ brut/an)",
        validators=[
            validators.Optional(),
            validators.NumberRange(min=0, max=_MAX_SALARY_CENTS),
        ],
    )
    starting_date = DateField(
        "Date de prise de poste", validators=[validators.Optional()]
    )
    ending_date = DateField("Date de fin de poste", validators=[validators.Optional()])
    partial_time = IntegerField("Temps partiel (%)", validators=[validators.Optional()])

    def validate_domain_studient(self, field):
        """Domaine d'application is required only for student offers."""
        if self.statut.data == "STATUT / Etudiant.e" and not field.data:
            msg = "Veuillez choisir un domaine d'application."
            raise validators.ValidationError(msg)

    def validate_domain_pro(self, field):
        """Domaine d'application is required only for professional offers."""
        if self.statut.data == "STATUT / Professionnel.le" and not field.data:
            msg = "Veuillez choisir un domaine d'application."
            raise validators.ValidationError(msg)


@blueprint.route("/jobs/new", methods=["GET", "POST"])
def jobs_new():
    user = cast(User, g.user)

    form = JobOfferForm(request.form)
    raw_statut_choices = cast(list, get_ontology_choices("type_job_statut"))
    statut_choices = [
        (val, strip_taxonomy_prefix(label)) for val, label in raw_statut_choices
    ]
    form.statut.choices = [("", "— Choisir un statut —"), *statut_choices]
    form.pays_zip_ville.choices = get_ontology_choices("country_pays")
    # #0230 — see missions_new: use the `field2` sub-dict so WTForms renders
    # optgroups instead of crashing on the dual-select {"field1", "field2"}.
    sector_choices = cast(dict, get_ontology_choices("multidual_secteurs_detail2"))
    form.sector.choices = sector_choices["field2"]
    domain_studient_choices = [
        (val, strip_taxonomy_prefix(label))
        for val, label in get_ontology_choices("type_job_studient_app")
    ]
    form.domain_studient.choices = [
        ("", "— Choisissez un domaine —"),
        *domain_studient_choices,
    ]
    form.type_emploi_pro_studient.choices = [
        ("", "— Choisissez un type d'emploi —"),
        *[
            (val, strip_taxonomy_prefix(label))
            for val, label in get_ontology_choices("type_job_studient")
        ],
    ]
    form.niveau_etude.choices = [
        ("", "— Choisissez un niveau —"),
        *[
            (val, strip_taxonomy_prefix(label))
            for val, label in get_ontology_choices("niveau_etude")
        ],
    ]
    form.matiere_etudiee.choices = [
        (val, label) for val, label in get_ontology_choices("matiere_etudiee")
    ]
    form.langues.choices = [
        (val, label) for val, label in get_ontology_choices("multi_langues")
    ]
    form.domain_pro.choices = [
        ("", "— Choisissez un domaine —"),
        *[
            (val, strip_taxonomy_prefix(label))
            for val, label in get_ontology_choices("domain_pro")
        ],
    ]
    form.type_emploi_pro_journaliste.choices = [
        ("", "— Choisissez un type d'emploi —"),
        *[
            (val, strip_taxonomy_prefix(label))
            for val, label in get_ontology_choices("type_emploi_pro_journaliste")
        ],
    ]
    form.competence_journalisme.choices = [
        (val, label) for val, label in get_ontology_choices("competence_journalisme")
    ]
    form.type_emploi_pro_communicant.choices = [
        ("", "— Choisissez un type d'emploi —"),
        *[
            (val, strip_taxonomy_prefix(label))
            for val, label in get_ontology_choices("type_emploi_pro_communicant")
        ],
    ]
    form.competence_relation_presse.choices = [
        (val, label)
        for val, label in get_ontology_choices("competence_relation_presse")
    ]
    form.type_emploi_pro_innovation.choices = [
        ("", "— Choisissez un type d'emploi —"),
        *[
            (val, strip_taxonomy_prefix(label))
            for val, label in get_ontology_choices("type_emploi_pro_innovation")
        ],
    ]
    form.competence_innovation.choices = [
        (val, label) for val, label in get_ontology_choices("competence_innovation")
    ]
    if request.method == "POST" and form.validate():
        contract_type = ContractType(form.contract_type.data or ContractType.CDI.value)

        # Check mission based on contract type
        match contract_type:
            case ContractType.STAGE:
                check_mission(user, PermissionType.INTERNSHIPS)
            case ContractType.APPRENTISSAGE:
                check_mission(user, PermissionType.APPRENTICESHIPS)
            case ContractType.DOCTORAL:
                check_mission(user, PermissionType.DOCTORAL)
            case _:
                pass

        emitter_org_id = emitter_org_id_for(user)

        job = JobOffer(
            title=form.title.data or "",
            description=form.description.data or "",
            statut=form.statut.data or "",
            domain_studient=[form.domain_studient.data]
            if form.domain_studient.data
            else [],
            type_emploi_pro_studient=[form.type_emploi_pro_studient.data]
            if form.type_emploi_pro_studient.data
            else [],
            niveau_etude=[form.niveau_etude.data] if form.niveau_etude.data else [],
            matiere_etudiee=form.matiere_etudiee.data or [],
            langues=form.langues.data or [],
            domain_pro=[form.domain_pro.data] if form.domain_pro.data else [],
            type_emploi_pro_journaliste=[form.type_emploi_pro_journaliste.data]
            if form.type_emploi_pro_journaliste.data
            else [],
            competence_journalisme=form.competence_journalisme.data or [],
            type_emploi_pro_communicant=[form.type_emploi_pro_communicant.data]
            if form.type_emploi_pro_communicant.data
            else [],
            competence_relation_presse=form.competence_relation_presse.data or [],
            type_emploi_pro_innovation=[form.type_emploi_pro_innovation.data]
            if form.type_emploi_pro_innovation.data
            else [],
            competence_innovation=form.competence_innovation.data or [],
            remote_partial_time=bool(form.remote_partial_time.data),
            remote_full_time=bool(form.remote_full_time.data),
            sector=form.sector.data or "",
            pays_zip_ville=form.pays_zip_ville.data or "",
            pays_zip_ville_detail=request.form.get("pays_zip_ville_detail", ""),
            contract_type=contract_type,
            full_time=bool(form.full_time.data),
            remote_ok=bool(form.remote_ok.data),
            partial_time=form.partial_time.data,
            salary_min=euros_to_cents(form.salary_min.data),
            salary_max=euros_to_cents(form.salary_max.data),
            starting_date=date_to_datetime(form.starting_date.data),
            ending_date=date_to_datetime(form.ending_date.data),
            # contact_email left empty on new offers; notifications
            # fall back to owner.email. Ref bug #0073 item 4.
            status=default_new_offer_status(),
            mission_status=MissionStatus.OPEN,
            owner_id=user.id,
            emitter_org_id=emitter_org_id,
        )
        db.session.add(job)
        db.session.commit()
        if job.status == PublicationStatus.PUBLIC:
            marketplace_published.send(job)
        msg = (
            "Offre d'emploi envoyée pour modération."
            if job.status.value == "pending"
            else "Offre d'emploi publiée."
        )
        flash(msg, "success")
        return redirect(url_for(".jobs_detail", id=job.id))

    return render_template(
        "pages/jobs/new.j2", form=form, title="Publier une offre d'emploi"
    )


def _format_job_detail_list(values: list[str]) -> str:
    """Join taxonomy values, strip their common prefix."""
    if not values:
        return ""
    return ", ".join(strip_taxonomy_prefix(str(v)) for v in values if v)


def _format_salary(value: int) -> str:
    return f"{int(value / 100):,}".replace(",", " ")


def _job_detail_fields(job: JobOffer) -> list[dict[str, str]]:
    """Return all populated JobOffer fields as (label, value) pairs."""
    fields: list[dict[str, str]] = []

    def add(label: str, value: str | None) -> None:
        if value:
            fields.append({"label": label, "value": value})

    if job.statut:
        add("Statut", strip_taxonomy_prefix(job.statut))

    if job.domain_studient:
        add("Domaine", _format_job_detail_list(job.domain_studient))
    if job.domain_pro:
        add("Domaine professionnel", _format_job_detail_list(job.domain_pro))

    # Student
    if job.type_emploi_pro_studient:
        add("Type d'emploi", _format_job_detail_list(job.type_emploi_pro_studient))

    # Pro journalist
    if job.type_emploi_pro_journaliste:
        add(
            "Type d'emploi journaliste",
            _format_job_detail_list(job.type_emploi_pro_journaliste),
        )
    if job.competence_journalisme:
        add(
            "Compétences en journalisme",
            _format_job_detail_list(job.competence_journalisme),
        )

    # Pro communication
    if job.type_emploi_pro_communicant:
        add(
            "Type d'emploi communicant",
            _format_job_detail_list(job.type_emploi_pro_communicant),
        )
    if job.competence_relation_presse:
        add(
            "Compétences en relations presse",
            _format_job_detail_list(job.competence_relation_presse),
        )

    # Pro innovation
    if job.type_emploi_pro_innovation:
        add(
            "Type d'emploi innovation",
            _format_job_detail_list(job.type_emploi_pro_innovation),
        )
    if job.competence_innovation:
        add(
            "Compétences en innovation",
            _format_job_detail_list(job.competence_innovation),
        )

    # Education, languages
    if job.niveau_etude:
        add("Niveau d'étude", _format_job_detail_list(job.niveau_etude))
    if job.matiere_etudiee:
        add("Matières étudiées", _format_job_detail_list(job.matiere_etudiee))
    if job.langues:
        add("Langues", _format_job_detail_list(job.langues))

    # Sector
    if job.sector:
        add("Secteur", job.sector)

    if job.contract_type:
        add("Contrat", job.contract_type.value)

    geo = offer_geoloc_label(job)
    if geo:
        add("Lieu", geo)

    if job.full_time:
        add("Temps de travail", "Temps plein")
    elif job.partial_time:
        add("Temps de travail", f"Temps partiel ({job.partial_time} %)")

    # Remote
    if job.remote_ok:
        add("Télétravail", "Possible")
    if job.remote_partial_time:
        add("Télétravail partiel", "Possible")
    if job.remote_full_time:
        add("Télétravail complet", "Possible")

    # Salary
    if job.salary_min or job.salary_max:
        if job.statut == "STATUT / Etudiant.e":
            period = "brut/mois"
        else:
            period = "brut/an"
        if job.salary_min and job.salary_max:
            s_min = _format_salary(job.salary_min)
            s_max = _format_salary(job.salary_max)
            value = f"{s_min} € — {s_max} €"
        elif job.salary_min:
            value = f"à partir de {_format_salary(job.salary_min)} €"
        else:
            value = f"jusqu'à {_format_salary(job.salary_max)} €"
        fields.append({"label": f"Salaire ({period})", "value": value})

    if job.starting_date:
        add("Prise de poste", job.starting_date.strftime("%d/%m/%Y"))
    if job.ending_date:
        add("Fin de poste", job.ending_date.strftime("%d/%m/%Y"))

    return fields


@blueprint.route("/jobs/<int:id>")
def jobs_detail(id: int):
    job = get_public_obj(id, JobOffer)
    user = cast(User, g.user)

    user_application = None
    if not user.is_anonymous and user.id != job.owner_id:
        user_application = get_user_application(job.id, user)

    return render_template(
        "pages/jobs/detail.j2",
        job=job,
        user_application=user_application,
        is_owner=(not user.is_anonymous and user.id == job.owner_id),
        title=job.title,
        detail_fields=_job_detail_fields(job),
    )


@blueprint.route("/jobs/<int:id>/apply", methods=["POST"])
def jobs_apply(id: int):
    job = get_public_obj(id, JobOffer)
    cv_url = (request.form.get("cv_url") or "").strip()
    if cv_url and not is_web_url(cv_url, schemes=CV_URL_SCHEMES):
        flash("Le lien vers votre CV doit commencer par https://.", "error")
        return redirect(url_for(".jobs_detail", id=job.id))
    return handle_apply(job, detail_endpoint=".jobs_detail", cv_url=cv_url)


@blueprint.route("/jobs/<int:id>/applications")
def jobs_applications(id: int):
    job = get_public_obj(id, JobOffer)
    require_owner(job)
    return render_template(
        "pages/jobs/applications.j2",
        job=job,
        applications=list_applications(job),
        title=f"Candidatures — {job.title}",
    )


@blueprint.route("/jobs/<int:id>/applications/<int:app_id>/select", methods=["POST"])
def jobs_application_select(id: int, app_id: int):
    job = get_public_obj(id, JobOffer)
    return update_application_status(
        job, app_id, ApplicationStatus.SELECTED, ".jobs_applications"
    )


@blueprint.route("/jobs/<int:id>/applications/<int:app_id>/reject", methods=["POST"])
def jobs_application_reject(id: int, app_id: int):
    job = get_public_obj(id, JobOffer)
    return update_application_status(
        job, app_id, ApplicationStatus.REJECTED, ".jobs_applications"
    )


@blueprint.route("/jobs/<int:id>/fill", methods=["POST"])
def jobs_fill(id: int):
    job = get_public_obj(id, JobOffer)
    return mark_filled(job, ".jobs_detail")
