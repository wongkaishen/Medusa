"""Playwright + AI DOM navigation smoke test: navigate google.com and search 'cat'."""
from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from medusa.browser.engine import BrowserEngine
from medusa.browser.dom_navigator import AiDomNavigator


@pytest.mark.asyncio
async def test_google_search_cat():
    """
    Real Playwright browser loads google.com; mock LLM returns the known selector
    for Google's search box. Verifies:
      1. Playwright + stealth launches and navigates successfully.
      2. AiDomNavigator calls the LLM with a DOM snapshot and uses its selector.
      3. The search input is filled with 'cat' and submitted.
      4. The result page title contains 'cat'.
    """
    llm = MagicMock()
    # Mock returns Google's stable search-input selector on first call.
    llm.complete.return_value = json.dumps({
        "selector": "[name='q']",
        "reasoning": "Google's search textarea/input always carries name='q'.",
    })

    async with BrowserEngine(headless=True, stealth=True) as engine:
        await engine.navigate("https://www.google.com")

        # Accept any cookie/consent overlay that Google may show.
        try:
            consent = engine.page.locator(
                "button:has-text('Accept all'), button:has-text('Reject all'), "
                "button:has-text('I agree'), button:has-text('Agree')"
            )
            await consent.first.click(timeout=4_000)
        except Exception:
            pass  # No consent page in this region — fine.

        nav = AiDomNavigator(engine, llm)

        # AI finds the selector from the DOM snapshot, then Playwright fills it.
        await nav.fill("main search input box", "cat")

        # Confirm the value landed in the input.
        value = await engine.page.input_value("[name='q']")
        assert value == "cat", f"Expected 'cat' in search box, got {value!r}"

        # Submit and wait for the result page.
        await engine.press_key("Enter")
        await engine.page.wait_for_load_state("domcontentloaded", timeout=15_000)

        title = await engine.title()
        assert "cat" in title.lower(), f"Expected 'cat' in page title, got {title!r}"

    # The LLM was actually called with a real DOM snapshot.
    assert llm.complete.called
    user_msg = llm.complete.call_args.kwargs.get("user", "")
    assert "DOM snapshot" in user_msg, "LLM prompt should contain the DOM snapshot"
