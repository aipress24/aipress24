# Copyright (c) 2026, Abilian SAS & TCA
#
# SPDX-License-Identifier: AGPL-3.0-only

"""An avis d'enquête form reaches the server in one request (#0420).

Ticking a radio nested a second form inside the expert's answer form,
and the confirm button, outside the form, sent a native POST and an
htmx POST. The native one carried no answer; when Safari dropped the
htmx one, the answer was lost without a word. The journalist's ciblage
confirmation had the same button.

Both tests intercept the final request: nothing is written, so they run
against a production dump. They skip when the data they need is absent.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page, Request, Route

ROOT = Path(__file__).resolve().parents[3]
EXPERTS = (
    "erick+MarinellaDavi@agencetca.info",
    "erick+MeschthildHildeburg@agencetca.info",
)
_OPPORTUNITY = re.compile(r"^/wip/opportunities/(\d+)$")
_AVIS = re.compile(r"^/wip/avis-enquete/(\d+)/$")
ANSWER = "Nous pouvons contribuer à cette enquête."


def test_the_answer_is_sent_once_with_its_fields(
    page: Page,
    base_url: str,
    profiles: list[dict],
    login: Callable[[dict], None],
) -> None:
    url = _pending_opportunity(page, base_url, profiles, login)
    if url is None:
        pytest.skip("no pending avis d'enquête for the experts of #0420")
    _load_htmx(page)

    posts: list[tuple[bool, str]] = []

    def capture(route: Route, request: Request) -> None:
        if request.method != "POST":
            route.continue_()
            return
        posts.append(("hx-request" in request.headers, request.post_data or ""))
        route.fulfill(status=200, body="")

    page.route(url, capture)
    page.check("#oui")
    page.wait_for_selector("textarea[name=contribution]")
    assert page.locator("#avis-response-form").count() == 1, "nested forms"
    page.fill("textarea[name=contribution]", ANSWER)

    page.locator('button[name="action:confirm"]').dispatch_event("click")
    page.wait_for_timeout(1_000)

    [(_from_htmx, body)] = posts
    assert "reponse1=oui" in body
    assert "contribution=Nous+pouvons" in body


def test_the_ciblage_confirmation_is_sent_once(
    page: Page,
    base_url: str,
    profile: Callable[[str], dict],
    login: Callable[[dict], None],
) -> None:
    login(profile("PRESS_MEDIA"))
    url = _owned_avis_ciblage(page, base_url)
    if url is None:
        pytest.skip("the journalist owns no avis d'enquête")
    page.goto(url, wait_until="domcontentloaded")
    _load_htmx(page)
    experts = page.locator('#main input[type=checkbox][name^="expert:"]')
    if not experts.count():
        pytest.skip("no expert to target for this avis")

    # Select an expert, or send back the selection the session already holds:
    # either way the server answers with `#main`, swapped in.
    if page.locator("#send-ciblage-form").count():
        button = page.locator('input[name="action:update"]')
    else:
        experts.first.check()
        button = page.locator('input[name="action:add"]')
    with page.expect_response(lambda r: r.url == url and r.request.method == "POST"):
        button.click()
    page.wait_for_selector("#send-ciblage-form")
    page.wait_for_timeout(300)
    assert page.locator("#main").count() == 1, "nested #main"

    posts: list[tuple[bool, str]] = []

    def capture(route: Route, request: Request) -> None:
        if request.method != "POST":
            route.continue_()
            return
        posts.append(("hx-request" in request.headers, request.post_data or ""))
        route.fulfill(status=200, body="")

    page.route(url, capture)
    page.locator('button[name="action:confirm"]').dispatch_event("click")
    page.wait_for_timeout(1_000)

    [(from_htmx, body)] = posts
    assert not from_htmx
    assert "action%3Aconfirm" in body


def _owned_avis_ciblage(page: Page, base_url: str) -> str | None:
    """The ciblage URL of the first avis the journalist owns."""
    page.goto(f"{base_url}/wip/avis-enquete/", wait_until="domcontentloaded")
    hrefs = page.locator("a[href]").evaluate_all(
        "els => els.map(e => e.getAttribute('href'))"
    )
    for href in hrefs:
        m = _AVIS.match((href or "").split("?")[0])
        if m:
            return f"{base_url}/wip/avis-enquete/{m.group(1)}/ciblage"
    return None


def _pending_opportunity(
    page: Page, base_url: str, profiles: list[dict], login
) -> str | None:
    """The URL of an avis one of the experts has not answered yet."""
    for expert in (p for p in profiles if p["email"] in EXPERTS):
        login(expert)
        page.goto(f"{base_url}/wip/opportunities", wait_until="domcontentloaded")
        hrefs = page.locator("a[href]").evaluate_all(
            "els => els.map(e => e.getAttribute('href'))"
        )
        for href in dict.fromkeys(hrefs):
            if not _OPPORTUNITY.match(href or ""):
                continue
            url = f"{base_url}{href}"
            page.goto(url, wait_until="domcontentloaded")
            if page.locator("#avis-response-form").count():
                return url
    return None


def _load_htmx(page: Page) -> None:
    """htmx comes with the Vite bundle, which the suite blocks in dev."""
    if page.evaluate("window.htmx === undefined"):
        [bundle] = (ROOT / "vite" / "dist" / "assets").glob("index-*.js")
        page.add_script_tag(path=bundle, type="module")
        page.wait_for_function("window.htmx !== undefined")
        # Loaded after DOMContentLoaded, htmx waits for an event that has
        # already fired: have it process the page now.
        page.evaluate("htmx.process(document.body)")
