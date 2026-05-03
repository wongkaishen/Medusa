"""Browser-cookie3 harvesting and Playwright cookie injection.

Flow:
  1. After navigation, is_login_page() evaluates the DOM for login signals.
  2. If a login page is detected, harvest_cookies() pulls the user's live
     session cookies from their installed browser (Chrome → Firefox → Edge).
  3. inject_and_reload() adds those cookies to the Playwright context and
     reloads the page, effectively bypassing the login screen.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING
from urllib.parse import urlparse

if TYPE_CHECKING:
    from playwright.async_api import Page

log = logging.getLogger(__name__)

# JS heuristics that identify a login page without any network calls.
_LOGIN_DETECT_JS = """() => {
    // Password input is the strongest single signal.
    if (document.querySelectorAll('input[type="password"]').length > 0) return true;

    // Form whose action URL contains a login keyword.
    for (const form of document.querySelectorAll('form')) {
        if (/login|signin|sign-in|auth/i.test(form.getAttribute('action') || '')) return true;
    }

    // Login-flavoured text combined with an email/text input (weaker signal).
    const hasEntryField = document.querySelectorAll(
        'input[type="email"], input[type="text"]'
    ).length > 0;
    if (hasEntryField) {
        const body = (document.body?.innerText || '').toLowerCase();
        if (/sign[\\s-]?in|log[\\s-]?in|login/.test(body)) return true;
    }

    return false;
}"""


async def is_login_page(page: "Page") -> bool:
    """Return True if the current Playwright page looks like a login screen."""
    try:
        return bool(await page.evaluate(_LOGIN_DETECT_JS))
    except Exception:
        return False


def base_domain(url: str) -> str:
    """Extract 'example.com' from any URL (strips subdomain and port)."""
    host = urlparse(url).netloc.split(":")[0]
    parts = host.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def harvest_cookies(domain: str) -> list[dict]:
    """Return cookies for *domain* harvested from the user's installed browsers.

    Tries Chrome, Firefox, Edge, and Brave in that order.  Silently skips any
    browser whose profile cannot be read (locked DB, missing keychain, etc.).
    Returns an empty list when browser-cookie3 is not installed.
    """
    try:
        import browser_cookie3
    except ImportError:
        log.warning("browser-cookie3 not installed; skipping cookie harvest")
        return []

    loaders = [
        (name, getattr(browser_cookie3, name, None))
        for name in ("chrome", "firefox", "edge", "brave", "chromium")
    ]

    seen: set[tuple[str, str]] = set()
    result: list[dict] = []

    for browser_name, loader in loaders:
        if loader is None:
            continue
        try:
            cj = loader(domain_name=domain)
            for c in cj:
                c_domain = getattr(c, "domain", domain) or domain
                key = (c.name, c_domain)
                if key in seen:
                    continue
                seen.add(key)
                entry: dict = {
                    "name": c.name,
                    "value": c.value,
                    "domain": c_domain,
                    "path": getattr(c, "path", "/") or "/",
                    "secure": bool(getattr(c, "secure", False)),
                }
                # Preserve HttpOnly flag when the cookie jar exposes it.
                rest = getattr(c, "_rest", {})
                if isinstance(rest, dict) and "HttpOnly" in rest:
                    entry["httpOnly"] = True
                result.append(entry)
        except Exception as exc:
            log.debug("browser_cookie3 %s → %s: %s", browser_name, domain, exc)

    log.info("Harvested %d cookie(s) for %s", len(result), domain)
    return result


async def inject_and_reload(page: "Page", cookies: list[dict]) -> bool:
    """Add *cookies* to the Playwright context and reload the current page.

    Skips cookies missing name or value (Playwright rejects them).
    Returns True if the page is no longer detected as a login page after reload.
    """
    valid = [c for c in cookies if c.get("name") and c.get("value")]
    if not valid:
        log.warning("No valid cookies to inject")
        return False

    await page.context.add_cookies(valid)
    log.info("Injected %d cookie(s); reloading page", len(valid))
    await page.reload(wait_until="domcontentloaded")
    bypassed = not await is_login_page(page)
    if bypassed:
        log.info("Login bypass successful")
    else:
        log.warning("Login page still detected after cookie injection")
    return bypassed
