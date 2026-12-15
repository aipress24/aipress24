# Copyright (c) 2021-2024, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar

from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.sql import Select

if TYPE_CHECKING:
    from sqlalchemy.sql.elements import ColumnElement

from app.flask.lib.pywire import WiredComponent
from app.models.mixins import Addressable


class BaseList(WiredComponent):
    """Base class for filterable, searchable list components.

    Subclasses must implement `get_base_statement()` and `context()`.
    Searching is open either way round: implement `search_clause()` and
    let `apply_search()` below drive it, or override `apply_search()`
    and ignore `search_clause()` entirely.
    """

    search: str = ""
    filter_states: dict

    filters: ClassVar[list[Filter]] = []

    _attrs: ClassVar = ["search", "filter_states"]

    def __init__(self, id=None) -> None:
        super().__init__(id or "")
        self.filter_states = {}
        self.init_filter_states()

    def init_filter_states(self) -> None:
        self.filters = self.get_filters()  # type: ignore[misc, ty:invalid-attribute-access]
        for filter in self.filters:
            filter_id = filter.id
            if filter_id not in self.filter_states:
                self.filter_states[filter_id] = {
                    str(i): False for i in range(len(filter.options))
                }

    def make_stmt(self) -> Select:
        stmt = self.get_base_statement()
        stmt = self.apply_search(stmt)
        stmt = self.apply_filters(stmt)
        return stmt

    def get_base_statement(self) -> Select:
        raise NotImplementedError

    def apply_search(self, stmt: Select) -> Select:
        search = self.search.strip()
        if not search:
            return stmt

        m = re.search(r"([0-9][0-9][0-9][0-9][0-9])", search)
        if m:
            zip_code = m.group(1)
            search = search.replace(zip_code, "").strip()
            stmt = stmt.where(_addressable_column(stmt, "zip_code") == zip_code)

        if search:
            stmt = stmt.where(self.search_clause(search))

        return stmt

    def search_clause(self, search: str) -> ColumnElement[bool]:
        """Return a SQLAlchemy filter clause for the search term.

        Reached only through `apply_search` above, so a subclass that
        overrides `apply_search` never implements it — which is why this
        is a hook and not an abstract method.
        """
        raise NotImplementedError

    def get_filters(self) -> list[Filter]:
        return []

    def apply_filters(self, stmt: Select) -> Select:
        for filter in self.filters:
            state = self.filter_states.get(filter.id)
            if state is None:
                state = {str(i): False for i in range(len(filter.options))}
                self.filter_states[filter.id] = state
            stmt = filter.apply(stmt, state)

        return stmt

    def get_active_filters(self) -> list[dict[str, str | FilterOption]]:
        active_filters: list[dict[str, str | FilterOption]] = []
        for filter in self.filters:
            state = self.filter_states.get(filter.id)
            if state is None:
                continue
            for i, option_value in enumerate(filter.options):
                if state.get(str(i)):
                    active_filters.append(
                        {
                            "filter_id": filter.id,
                            "filter_label": filter.label,
                            "option_value": option_value,
                        }
                    )
        return active_filters

    def action_apply_filters(self) -> None:
        """Triggered by wire:click on checkboxes to refresh the component."""
        # the component will rerender after method call

    def action_remove_filter(self, filter_id: str, option_value: str) -> None:
        if filter_id in self.filter_states:
            filter_obj = next((f for f in self.filters if f.id == filter_id), None)
            if filter_obj:
                found_index = -1
                for i, opt in enumerate(filter_obj.options):
                    if str(opt) == option_value:
                        found_index = i
                        break
                if found_index != -1:
                    self.filter_states[filter_id][str(found_index)] = False


@dataclass(frozen=True, order=True)
class FilterOption:
    """Class to replace simple option strings in Filter when a code is also required."""

    option: str
    code: str = field(default="", compare=False)

    def __str__(self) -> str:
        return self.option


class Filter:
    """Base class for list filters.

    Subclasses must define:
    - id: Unique identifier for this filter
    - label: Display label for the filter
    - selector: Either a string (attribute name) or callable returning filter value
    - apply(stmt, state): Apply filter to SQLAlchemy statement
    """

    id: str
    label: str
    options: list[str | FilterOption] = []  # noqa: RUF012 - intentionally mutable for subclass override

    def __init__(self, objects: list[Any] | None = None) -> None:
        # Only initialize if no class-level options defined
        if type(self).options is Filter.options:
            self.options = []
        if not objects:
            return

        if (selector := getattr(self, "selector", None)) is None:
            return

        match selector:
            case str():
                self.options = sorted({getattr(o, selector) for o in objects})
            case Callable():
                values: set[Any] = {selector(obj) for obj in objects}
                self.options = [opt for opt in sorted(values) if opt]
            case _:
                msg = f"Invalid selector: {selector}"
                raise TypeError(msg)

    def apply(self, stmt: Select, state: dict[str, bool]) -> Select:
        """Apply this filter to the statement. Override in subclasses."""
        raise NotImplementedError

    def active_options(self, state: dict[str, bool]) -> list[str | FilterOption]:
        return [self.options[i] for i in range(len(state)) if state[str(i)]]


class FilterByCity(Filter):
    """Filter by city for Addressable objects."""

    id = "city"
    label = "Ville"

    def selector(self, obj: Any) -> str:
        if isinstance(obj, Addressable):
            return str(obj.city)
        return ""

    def apply(self, stmt: Select, state: dict[str, bool]) -> Select:
        active_options = self.active_options(state)
        if active_options:
            return stmt.where(_addressable_column(stmt, "city").in_(active_options))
        return stmt


class FilterByDept(Filter):
    """Filter by department code for Addressable objects."""

    id = "dept"
    label = "Département"

    def selector(self, obj: Any) -> str:
        if isinstance(obj, Addressable):
            return str(obj.dept_code)
        return ""

    def apply(self, stmt: Select, state: dict[str, bool]) -> Select:
        active_options = self.active_options(state)
        if active_options:
            column = _addressable_column(stmt, "dept_code")
            return stmt.where(column.in_(active_options))
        return stmt


def _addressable_column(stmt: Select, name: str) -> InstrumentedAttribute:
    """Column `name` of the Addressable model that `stmt` selects.

    `Addressable` is an unmapped mixin: its own attributes are not columns
    of any table, so a clause must name the mapped model's copy.
    """
    return getattr(stmt.column_descriptions[0]["entity"], name)
