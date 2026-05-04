"""Playwright-based web unsubscribe navigator.

Called from the orchestrator commit stage for emails labeled ``web_unsub`` —
those with a clickable unsubscribe URL but no RFC 8058 machine-readable header.
"""
from __future__ import annotations

import asyncio
from typing import Callable


_CONFIRM_SELECTORS = [
    "button:has-text('Confirm Unsubscribe')",
    "button:has-text('Confirm unsubscribe')",
    "button:has-text('Yes, unsubscribe')",
    "button:has-text('Yes, Unsubscribe')",
    "button:has-text('Unsubscribe me')",
    "button:has-text('Unsubscribe Me')",
    "button:has-text('Unsubscribe')",
    "a:has-text('Confirm Unsubscribe')",
    "a:has-text('Confirm unsubscribe')",
    "a:has-text('Yes, unsubscribe')",
    "input[type='submit'][value*='nsubscribe' i]",
    "[type='submit']:has-text('Confirm')",
]


async def _navigate_and_unsub(
    url: str,
    log: Callable[[str], None],
    *,
    headless: bool = True,
) -> tuple[bool, str]:
    """Open *url* in a Playwright browser and attempt to confirm unsubscribe.

    Returns ``(ok, detail)`` where *detail* is a short reason string.
    Every navigation step is reported via *log*.
    """
    from medusa.browser.engine import BrowserEngine

    async with BrowserEngine(headless=headless) as engine:
        log(f"navigating → {url}")
        await engine.navigate(url, bypass_login=False, solve_captcha=False)

        title = await engine.title()
        current_url = engine.page.url
        log(f"page loaded — {title!r}")
        if current_url != url:
            log(f"redirected → {current_url}")

        page = engine.page
        for sel in _CONFIRM_SELECTORS:
            try:
                loc = page.locator(sel).first
                if await loc.count() > 0:
                    log(f"clicking [{sel}]")
                    await loc.click(timeout=5_000)
                    try:
                        await page.wait_for_load_state("networkidle", timeout=8_000)
                    except Exception:
                        pass
                    after_title = await engine.title()
                    after_url = page.url
                    log(f"post-click — {after_title!r} @ {after_url}")
                    return True, "clicked_confirm"
            except Exception:
                continue

        log("no confirm button found — page may auto-confirm on load")
        return True, "no_confirm_needed"


def run_web_unsub(
    url: str,
    log: Callable[[str], None],
    *,
    headless: bool = True,
) -> tuple[bool, str]:
    """Synchronous entry-point — spawns a fresh asyncio event loop.

    Safe to call from a non-async worker thread.
    Returns ``(ok, detail)``.
    """
    try:
        return asyncio.run(_navigate_and_unsub(url, log, headless=headless))
    except Exception as exc:
        log(f"browser error — {exc}")
        return False, f"error: {exc}"
