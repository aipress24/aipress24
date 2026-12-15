# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

from __future__ import annotations

from datetime import datetime
from typing import Any

from arrow import Arrow
from attr import frozen
from case_convert import kebab_case
from flask import current_app
from markupsafe import Markup, escape
from wtforms.fields.core import Field
from wtforms.form import Form

from app.flask.lib.wtforms.fields.display import DisplayField
from app.flask.lib.wtforms.fields.rich_select import RichSelectField
from app.flask.lib.wtforms.fields.rich_text import RichTextField
from app.services.html_sanitize import sanitize_html

# language=jinja2
FORM_TEMPLATE = """
{% if form.errors %}
    <div class="alert alert-error">Erreurs dans le formulaire</div>

    <ul class="errors">
        {% for field_name, field_errors in form.errors|dictsort if field_errors %}
            {% for error in field_errors %}
                <li>{{ form[field_name].label }}: {{ error }}</li>
            {% endfor %}
        {% endfor %}
    </ul>
{% endif %}

<form
    class="aip-form flex flex-col space-y-6 divide-y divide-gray-200"
    action="{{ renderer.action_url }}"
    method="post"
    enctype="multipart/form-data"
>
  {% if model %}
    <input type="hidden" name="id" value="{{ model.id }}"/>
  {% endif %}

  {% if publisher_text %}
    <div class="pt-4 pb-2">
      <p class="text-base font-medium text-gray-900">{{ publisher_text }}</p>
    </div>
  {% endif %}

  {% for group in groups %}
    {{ renderer.render_group(group) }}
  {% endfor %}

  <div class="pt-5">
    <div class="flex justify-end">
      <button
          name="_action" value="cancel" type="submit"
          class="button ~neutral">
        Annuler
      </button>

      <button
          name="_action" value="submit" type="submit"
          class="ml-4 button ~info @high">
        Enregistrer
      </button>
    </div>
  </div>
</form>
"""

# language=jinja2
GROUP_TEMPLATE = """
  <div class="flex flex-col py-6 space-y-6">
    {% if group.label %}
      <h3 class="text-2xl mt-4 leading-6 font-medium text-gray-900">{{ group.label }}</h3>
    {% endif %}

    <div class="grid grid-cols-1 gap-y-6 gap-x-4 sm:grid-cols-6">
      {% for field in group.fields %}
        {{ renderer.render_field(field) }}
      {% endfor %}
    </div>
  </div>
"""

# language=html
FIELD_TEMPLATE = """
{% if errors %}
    {% set error_class = "text-red-500" %}
{% else %}
    {% set error_class = "" %}
{% endif %}

<div class="sm:col-span-{{ width }}">
  {% if label %}
  <label for="{{ id }}" class="dui-label">
    <span class="aui-label-text {{error_class}}">{{ label }}</span>
    {% if errors %}
        <div class="text-red-500 text-sm">{{ errors[0] }}</div>
    {% endif %}
  </label>
  {% endif %}

  <div class="rounded-md shadow-sm">
    {{ field }}
  </div>

  {% if description %}
    <p class="mt-1 text-sm text-gray-500">{{ description }}</p>
  {% endif %}
</div>
"""

#
# mode=view
#

# language=jinja2
FORM_VIEW_TEMPLATE = """
<div class="aip-form flex flex-col space-y-6 divide-y divide-gray-200">
  {% for group in groups %}
    {{ renderer.render_group(group) }}
  {% endfor %}

  <div class="pt-5">
    <div class="flex justify-end">
      <a href=".."
          class="button ~neutral">
        Retour
      </a>
    </div>
  </div>
</div>
"""

# language=jinja2
GROUP_VIEW_TEMPLATE = """
  <div class="flex flex-col py-6 space-y-6">
    {% if group.label %}
      <h3 class="text-2xl mt-4 leading-6 font-medium text-gray-900">{{ group.label }}</h3>
    {% endif %}

    <div class="grid grid-cols-1 gap-y-6 gap-x-4 sm:grid-cols-6">
      {% for field in group.fields %}
        {{ renderer.render_field(field) }}
      {% endfor %}
    </div>
  </div>
"""

# language=html
FIELD_VIEW_TEMPLATE = """
<div class="sm:col-span-{{ width }}">
  {% if label %}
  <label for="{{ id }}" class="dui-label">
    <span class="aui-label-text">{{ label }}</span>
  </label>
  {% endif %}

  <div class="rounded-md shadow-sm">
    {{ field }}
  </div>

  {% if description %}
    <p class="mt-1 text-sm text-gray-500">{{ description }}</p>
  {% endif %}
</div>
"""


FIELD_CLASS_MAP = {
    "default": "dui-input dui-input-bordered w-full",
    "select": "dui-select dui-select-bordered w-full",
    "date-time": (
        "shadow-sm focus:ring-indigo-500 focus:border-indigo-500 block w-full"
        " sm:text-sm border-gray-300 rounded-md"
    ),
    "date": (
        "shadow-sm focus:ring-indigo-500 focus:border-indigo-500 block w-full"
        " sm:text-sm border-gray-300 rounded-md"
    ),
    # "text-area": "rich-text",
}

DEFAULT_WIDTH = 6


def _format_publisher_label(name: str, prefix: str = "Publié pour le compte de") -> str:
    """Pure : wrap an organisation name in the standard publisher header.

    Centralising the format string keeps the publisher header
    consistent across the branches of `FormRenderer`.
    """
    return f'{prefix} "{name}"'


@frozen
class FormRenderer:
    form: Form
    model: Any = None
    mode: str = "view"
    action_url: str = ""

    _type = "ignore"

    def render(self) -> Markup:
        groups = self.get_groups()

        if self.mode == "view":
            template = current_app.jinja_env.from_string(FORM_VIEW_TEMPLATE)
        else:
            template = current_app.jinja_env.from_string(FORM_TEMPLATE)

        publisher_text = ""
        prefix = "Publié pour le compte de"

        if hasattr(self.form, "publisher_label_prefix"):
            prefix = self.form.publisher_label_prefix

        from flask import g

        # Bug #0135 : the « Publié pour le compte de X » header must
        # reflect the model's own publisher (the client an
        # agency-member published *for*), not the editing user's own
        # organisation. Falling back to the user's context is only
        # correct when creating a brand-new model (no publisher
        # chosen yet). Cf. `render_field` at the « publisher_id »
        # branch which already follows `model.publisher` in view mode.
        model_publisher = getattr(self.model, "publisher", None) if self.model else None
        if model_publisher is not None:
            publisher_text = _format_publisher_label(
                model_publisher.bw_name or model_publisher.name,
                prefix=prefix,
            )
        elif g and hasattr(g, "user") and g.user:
            from app.modules.bw.bw_activation.user_utils import (
                get_selected_business_wall_for_user,
            )

            # A form that publishes for its author's own organisation
            # (an article) ignores the Business Wall the user manages.
            for_own_org = getattr(self.form, "publishes_for_own_organisation", False)
            if not for_own_org and getattr(g.user, "is_managing_another_bw", False):
                bw = get_selected_business_wall_for_user(g.user)
                if bw:
                    publisher_text = _format_publisher_label(bw.name, prefix=prefix)
            else:
                own_org = getattr(g.user, "organisation", None)
                if own_org:
                    publisher_text = _format_publisher_label(
                        own_org.bw_name or own_org.name,
                        prefix=prefix,
                    )

        ctx = {
            "groups": groups,
            "form": self.form,
            "model": self.model,
            "renderer": self,
            "publisher_text": publisher_text,
        }
        return Markup(template.render(**ctx).strip())

    def render_group(self, group) -> str:
        if self.mode == "view":
            template = current_app.jinja_env.from_string(GROUP_VIEW_TEMPLATE)
        else:
            template = current_app.jinja_env.from_string(GROUP_TEMPLATE)
        ctx = {
            "group": group,
            "renderer": self,
        }
        return Markup(template.render(**ctx).strip())

    def render_field(self, field: Field) -> str:
        field_type_key = kebab_case(field.__class__.__name__)
        if field_type_key == "country-select-field":
            class_ = FIELD_CLASS_MAP["default"]
        else:
            if field_type_key not in FIELD_CLASS_MAP:
                field_type_key = "default"
            class_ = FIELD_CLASS_MAP[field_type_key]
        if field.errors:
            class_ += " input-error"

        if self.mode == "view":
            field_str = escape(self._view_value(field))
        else:
            field_str = field(**{"class": class_})

        if field.render_kw:
            width = field.render_kw.get("width", DEFAULT_WIDTH)
        else:
            width = DEFAULT_WIDTH

        if field_type_key == "country-select-field":
            ctx = {
                "id": field.id,
                "label": field.label.text,
                "field_name": field.name,
                "field": field,
                "errors": field.errors,
                "width": width,
                "description": field.description or "",
            }
        else:
            ctx = {
                "id": field.id,
                "label": field.label.text,
                "field_name": field.name,
                "field": Markup(field_str),
                "errors": field.errors,
                "width": width,
                "description": field.description or "",
            }

        if self.mode == "view":
            template = current_app.jinja_env.from_string(FIELD_VIEW_TEMPLATE)
        else:
            template = current_app.jinja_env.from_string(FIELD_TEMPLATE)
        return Markup(template.render(**ctx).strip())

    def get_groups(self):
        groups_spec = getattr(self.form, "groups", {})
        groups = []
        for group_id, _group in groups_spec.items():
            group = _group.copy()
            group["id"] = group_id
            group["fields"] = []
            for field_id in _group["fields"]:
                group["fields"].append(self.form[field_id])
            groups.append(group)
        return groups

    def _view_value(self, field: Field) -> str:
        """What `field` reads as in view mode."""
        model = self.model
        match field:
            case Field(name="media_id"):
                # do display the actual name of the related media
                if model and hasattr(model, "media_name"):
                    return model.media_name
                return model.media.name if model and model.media else ""
            case Field(name="publisher_id"):
                # Bug 0129: render publisher org name, not the raw FK id.
                publisher = getattr(model, "publisher", None)
                return (publisher.bw_name or publisher.name or "") if publisher else ""
            case Field(name="destinataire_id"):
                # #0362: name the journalist a commande is addressed to.
                destinataire = getattr(model, "destinataire", None)
                return destinataire.full_name if destinataire else ""
            case DisplayField():
                return field._value()
            case RichTextField():
                return sanitize_html(field.data)
            case RichSelectField(choices=choices):
                # A stored code reads as its label.
                pairs: list[tuple[str, str]] = choices or []
                labels = dict(pairs)
                return self.render_field_value(labels.get(field.data, field.data))
            case _:
                return self.render_field_value(field.data)

    def render_field_value(self, value: Any):
        match value:
            case None:
                return ""
            case bool():
                return "Oui" if value else "Non"
            case str():
                return value
            case datetime():
                return value.strftime("%d/%m/%Y à %H:%M")
            case Arrow():
                return value.strftime("%d/%m/%Y à %H:%M")
            case _:
                return str(value)
