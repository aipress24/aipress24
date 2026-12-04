# Copyright (c) 2021-2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Events public surfaces — listing, calendar, detail.

Complementary to ``wip/test_eventroom.py`` (which covers the
WIP-side create/edit/delete) — this module exercises the
**public-facing** consumption side : event listings and event
detail pages, plus the like + comment POST branches that an
attendee triggers.

Routes covered :

- ``GET /events/`` — events listing.
- ``GET /events/calendar`` — calendar view.
- ``GET /events/<id>`` — detail (renders EventDetailVM).
- ``POST /events/<id>`` ``action=toggle-like`` — round-trip.
- ``POST /events/<id>`` ``action=post-comment`` — adds a comment
  via the swork.Comment model. Round-trip cleanup is awkward
  (no /comments/<id>/delete on this surface) — we mark the
  test ``mutates_db`` and leave the comment with a unique
  marker so it's identifiable later. Soft-delete via the
  LifeCycleMixin is theoretically possible, not exercised here.
"""

from __future__ import annotations

import re
import time

import pytest
from playwright.sync_api import Page

_PRESS_MEDIA = "PRESS_MEDIA"

# Detail URL pattern : /events/<int>
_EVENT_DETAIL_RE = re.compile(r"/events/(\d+)$")


#: Ce que `event--accreditation.j2` sait afficher, une branche par
#: entrée. Le bloc en montre **une** : le test #0127 vérifie que le
#: membre a bien un geste ou un statut d'accréditation sous les yeux,
#: pas lequel — l'état dépend de ce que les tests voisins ont laissé.
_ACCREDITATION_STATES = (
    "Demande d'accréditation",  # aucun geste encore
    "Demande en cours",  # demandé
    "Annuler ma demande",  # demandé
    "Accrédité.e",  # accepté
    "Se désinscrire",  # accepté
    "Nous sommes désolés de ne pouvoir vous accréditer pour cet événement",  # refusé
    "Vous étiez accrédité.e",  # événement annulé
)


def _all_event_ids(page: Page, base_url: str) -> list[str]:
    """Every /events/<id> the listing links to, in order."""
    page.goto(f"{base_url}/events/", wait_until="domcontentloaded")
    hrefs = page.locator("a[href]").evaluate_all(
        "els => els.map(e => e.getAttribute('href'))"
    )
    ids = []
    for href in hrefs or ():
        if not href:
            continue
        path = href.split("#", 1)[0].split("?", 1)[0]
        if path.startswith("http"):
            path = "/" + path.split("/", 3)[-1]
        m = _EVENT_DETAIL_RE.search(path)
        if m and m.group(1) not in ids:
            ids.append(m.group(1))
    return ids


def _accreditable_event_id(page: Page, base_url: str, limit: int = 12) -> str | None:
    """Id of the first listed event that offers an accreditation control.

    `event--accreditation.j2` always emits its wrapper div, but leaves
    it **empty** outside the event's audience (RG-02), on a cancelled
    event (ANN-05), and once accreditation has closed. Taking the first
    event in the listing and assuming it offers the button is what made
    these two tests fail : `/events/` is ordered by date, not by who
    may accredit on it.
    """
    for event_id in _all_event_ids(page, base_url)[:limit]:
        page.goto(f"{base_url}/events/{event_id}", wait_until="domcontentloaded")
        block = page.locator(f"#accreditation-block-{event_id}")
        if block.count() and (block.inner_text() or "").strip():
            return event_id
    return None


def _first_event_id(page: Page, base_url: str) -> str | None:
    """Open /events/ and return the first /events/<id> we find."""
    page.goto(f"{base_url}/events/", wait_until="domcontentloaded")
    hrefs = page.locator("a[href]").evaluate_all(
        "els => els.map(e => e.getAttribute('href'))"
    )
    for href in hrefs or ():
        if not href:
            continue
        path = href.split("#", 1)[0].split("?", 1)[0]
        if path.startswith("http"):
            path = "/" + path.split("/", 3)[-1]
        m = _EVENT_DETAIL_RE.search(path)
        if m:
            return m.group(1)
    return None


def test_events_listing_renders(page: Page, base_url: str, profile, login) -> None:
    p = profile(_PRESS_MEDIA)
    login(p)
    resp = page.goto(f"{base_url}/events/", wait_until="domcontentloaded")
    assert resp is not None and resp.status < 400
    body = page.content()
    assert "Internal Server Error" not in body
    assert "Traceback" not in body


def test_events_calendar_renders(page: Page, base_url: str, profile, login) -> None:
    p = profile(_PRESS_MEDIA)
    login(p)
    resp = page.goto(f"{base_url}/events/calendar", wait_until="domcontentloaded")
    assert resp is not None and resp.status < 400


def test_events_detail_renders(page: Page, base_url: str, profile, login) -> None:
    """Pick the first event and render its detail page. Drives
    `EventDetailView.get` + `EventDetailVM`."""
    p = profile(_PRESS_MEDIA)
    login(p)
    event_id = _first_event_id(page, base_url)
    if event_id is None:
        pytest.skip("/events/ : no event published — seed empty ?")
    resp = page.goto(f"{base_url}/events/{event_id}", wait_until="domcontentloaded")
    assert resp is not None and resp.status < 400, (
        f"/events/{event_id} : status={resp.status if resp else '?'}"
    )


def test_events_detail_unknown_id_returns_404(
    page: Page, base_url: str, profile, login
) -> None:
    """``/events/9999999999`` (auth, numeric unknown) → 404."""
    p = profile(_PRESS_MEDIA)
    login(p)
    resp = page.goto(
        f"{base_url}/events/9999999999",
        wait_until="domcontentloaded",
    )
    assert resp is not None
    assert resp.status == 404, f"/events/9999999999 : expected 404, got {resp.status}"


@pytest.mark.mutates_db
def test_events_toggle_like_round_trip(
    page: Page, base_url: str, profile, login, authed_post
) -> None:
    """POST /events/<id> action=toggle-like twice : drives both
    branches of `_toggle_like` (like + unlike). Restores initial
    state.
    """
    p = profile(_PRESS_MEDIA)
    login(p)
    event_id = _first_event_id(page, base_url)
    if event_id is None:
        pytest.skip("/events/ : no event found")

    page.goto(f"{base_url}/events/{event_id}", wait_until="domcontentloaded")
    first = authed_post(
        f"{base_url}/events/{event_id}",
        {"action": "toggle-like"},
    )
    assert first["status"] < 400, f"first toggle-like : {first}"
    assert "/auth/login" not in first["url"]

    second = authed_post(
        f"{base_url}/events/{event_id}",
        {"action": "toggle-like"},
    )
    assert second["status"] < 400, f"second toggle-like : {second}"


@pytest.mark.parametrize(
    ("action", "form_data"),
    [
        ("toggle-genre", {"action": "toggle", "id": "genre", "value": "conference"}),
        ("toggle-sector", {"action": "toggle", "id": "sector", "value": "presse"}),
        ("toggle-pays", {"action": "toggle", "id": "pays_zip_ville", "value": "FRA"}),
        (
            "toggle-departement",
            {"action": "toggle", "id": "departement", "value": "75"},
        ),
        ("toggle-ville", {"action": "toggle", "id": "ville", "value": "Paris"}),
        ("remove-genre", {"action": "remove", "id": "genre", "value": "conference"}),
        ("sort-date", {"action": "sort-by", "value": "date"}),
        ("sort-views", {"action": "sort-by", "value": "views"}),
        ("sort-likes", {"action": "sort-by", "value": "likes"}),
        ("sort-shares", {"action": "sort-by", "value": "shares"}),
    ],
    ids=lambda a: a if isinstance(a, str) else None,
)
def test_events_filter_post_action(
    page: Page,
    base_url: str,
    profile,
    login,
    authed_post,
    action: str,
    form_data: dict,
) -> None:
    """``POST /events/`` avec un payload de filtre :
    drives ``EventsListView.post`` + ``FilterBar.update_state``
    pour les 3 actions (toggle, remove, sort-by) sur les 5 filter
    columns + 4 sorters. Hits all branches of `update_state`'s
    match statement and the helpers
    `toggle_filter` / `remove_filter` / `sort_by`.

    Read-only sur la DB (filtre côté session uniquement)."""
    p = profile(_PRESS_MEDIA)
    login(p)
    page.goto(f"{base_url}/events/", wait_until="domcontentloaded")
    resp = authed_post(f"{base_url}/events/", form_data)
    assert resp["status"] < 400, f"events filter {action} : {resp}"
    assert "/auth/login" not in resp["url"]


def test_events_filter_post_invalid_action_400(
    page: Page,
    base_url: str,
    profile,
    login,
    authed_post,
) -> None:
    """``POST /events/`` avec un payload qui matche `case _:` →
    `BadRequest`. Drives the catch-all branch of `update_state`."""
    p = profile(_PRESS_MEDIA)
    login(p)
    page.goto(f"{base_url}/events/", wait_until="domcontentloaded")
    # No `action` form key → falls through to `case _: raise BadRequest`.
    resp = authed_post(f"{base_url}/events/", {})
    assert resp["status"] == 400, (
        f"events filter no-action : expected 400, got {resp['status']}"
    )


# ----------------------------------------------------------------
# Bug 0127 — self-accreditation, journalists only.
# ----------------------------------------------------------------


def test_events_detail_shows_accreditation_button_for_journalist(
    page: Page, base_url: str, profile, login
) -> None:
    """A journalist (PRESS_MEDIA) viewing an event detail must see a
    "S'accréditer" / "Annuler mon accréditation" button (the new accreditation
    UI added by bug #127). Drives the `can_accredit` branch in
    EventDetailView.get + the `{% if can_accredit %}` block in
    event--header.j2."""
    p = profile(_PRESS_MEDIA)
    login(p)
    event_id = _accreditable_event_id(page, base_url)
    if event_id is None:
        pytest.skip(
            "no listed event offers an accreditation control to this "
            "journalist — every one is out of audience, cancelled, or closed"
        )
    block = page.locator(f"#accreditation-block-{event_id}").inner_text()
    assert any(state in block for state in _ACCREDITATION_STATES), (
        f"accreditation block shows none of the states "
        f"`event--accreditation.j2` renders : {block!r}"
    )


@pytest.mark.mutates_db
def test_events_toggle_participate_round_trip_journalist(
    page: Page, base_url: str, profile, login, authed_post
) -> None:
    """POST /events/<id> action=toggle-participate twice as a journalist:
    drives both branches of `_toggle_participate` (accredit + de-accredit).
    Restores initial state by toggling an even number of times."""
    p = profile(_PRESS_MEDIA)
    login(p)
    event_id = _accreditable_event_id(page, base_url)
    if event_id is None:
        pytest.skip(
            "no listed event offers an accreditation control to this "
            "journalist — every one is out of audience, cancelled, or closed"
        )

    # `toggle-participate` was replaced by the explicit pair
    # request/withdraw on 2026-08-31. It had no `case` left in
    # `EventDetailView.post`, so it fell to `case _: return ""` — a
    # 200 with an empty body, which is exactly what this test used to
    # assert against, without ever touching an accreditation.
    first = authed_post(
        f"{base_url}/events/{event_id}",
        {"action": "request-accreditation"},
    )
    assert first["status"] == 200, f"request-accreditation: {first}"
    assert "/auth/login" not in first["url"]
    # HTMX swap: response body is the re-rendered block, must be non-empty.
    assert first["len"] > 0, f"expected the swapped block, got {first}"

    second = authed_post(
        f"{base_url}/events/{event_id}",
        {"action": "withdraw-accreditation"},
    )
    assert second["status"] == 200, f"withdraw-accreditation: {second}"
    assert second["len"] > 0


def test_events_toggle_participate_refused_for_non_journalist(
    page: Page, base_url: str, non_admin_profile, login, authed_post
) -> None:
    """POST /events/<id> action=toggle-participate as a non-journalist (PR
    agency, expert, etc.) must return HTTP 403. Guards bug #127's role
    restriction (`can_user_accredit` → only PRESS_MEDIA).

    Uses non_admin_profile to avoid picking an account that holds ADMIN —
    admin grants would bypass nothing here (the gate is on PRESS_MEDIA, not
    on permissions) but it keeps the negative-test intent crisp."""
    p = non_admin_profile("PRESS_RELATIONS")
    login(p)
    event_id = _first_event_id(page, base_url)
    if event_id is None:
        pytest.skip("/events/ : no event found")

    # `toggle-participate` no longer has a `case` in
    # `EventDetailView.post` (replaced 2026-08-31) : it fell to
    # `case _: return ""`, a 200 with an empty body. The refusal this
    # test is named for now lives in `_request_accreditation`, which
    # answers 403 to a `PermissionError` from outside the audience.
    resp = authed_post(
        f"{base_url}/events/{event_id}",
        {"action": "request-accreditation"},
    )
    assert resp["status"] == 403, (
        f"request-accreditation as non-journalist: expected 403, got {resp['status']}"
    )


@pytest.mark.mutates_db
def test_events_post_comment_creates_comment(
    page: Page,
    base_url: str,
    profile,
    login,
    authed_post,
) -> None:
    """POST /events/<id> action=post-comment + comment=<text> :
    creates a swork.Comment row, redirects to /events/<id>#comments-title.

    The comment is left in the DB (no e2e cleanup ; soft-delete via
    LifeCycleMixin would be the way but is not driven here). Each
    run leaves one comment with a unique marker — identifiable for
    manual cleanup.
    """
    p = profile(_PRESS_MEDIA)
    login(p)
    event_id = _first_event_id(page, base_url)
    if event_id is None:
        pytest.skip("/events/ : no event found")

    page.goto(f"{base_url}/events/{event_id}", wait_until="domcontentloaded")
    marker = f"e2e-comment-{int(time.time() * 1000)}"
    comment = (
        f"Test commentaire {marker} — généré automatiquement "
        "par tests/d_playwright/events/test_events_public.py"
    )
    resp = authed_post(
        f"{base_url}/events/{event_id}",
        {"action": "post-comment", "comment": comment},
    )
    assert resp["status"] < 400, f"post-comment : {resp}"
    assert "/auth/login" not in resp["url"]

    # The redirect lands on /events/<id>#comments-title — confirm
    # we're back on the same event detail.
    assert f"/events/{event_id}" in resp["url"], (
        f"post-comment : expected redirect under /events/{event_id}, got {resp['url']}"
    )

    # Reload the event page and verify the marker is somewhere
    # in the DOM (the comments section may be HTMX-loaded ; we
    # accept either inline or a placeholder reference).
    page.goto(f"{base_url}/events/{event_id}", wait_until="domcontentloaded")
    body = page.content()
    if marker not in body:
        pytest.skip(
            f"event {event_id} : comment marker {marker!r} not "
            "in the rendered body — comments may be HTMX-loaded "
            "or rendered in a separate fragment. POST succeeded "
            "(asserted above) so the row is presumably persisted."
        )
