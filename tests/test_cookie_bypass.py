"""Tests for browser cookie harvesting and login-page bypass."""
from __future__ import annotations

import pytest

from medusa.browser.engine import BrowserEngine
from medusa.browser import cookie_jar


# ── Login page detection ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_is_login_page_password_input():
    async with BrowserEngine(headless=True, stealth=False) as engine:
        await engine.page.set_content(
            '<html><body><form><input type="password" name="pwd"/></form></body></html>'
        )
        assert await cookie_jar.is_login_page(engine.page) is True


@pytest.mark.asyncio
async def test_is_login_page_signin_text_with_email():
    async with BrowserEngine(headless=True, stealth=False) as engine:
        await engine.page.set_content(
            '<html><body><p>Sign in to continue</p>'
            '<input type="email" name="email"/></body></html>'
        )
        assert await cookie_jar.is_login_page(engine.page) is True


@pytest.mark.asyncio
async def test_is_login_page_normal_page():
    async with BrowserEngine(headless=True, stealth=False) as engine:
        await engine.page.set_content(
            '<html><body><h1>Welcome to the dashboard</h1>'
            '<p>Your account is active.</p></body></html>'
        )
        assert await cookie_jar.is_login_page(engine.page) is False


# ── base_domain helper ────────────────────────────────────────────────────────

def test_base_domain_strips_subdomain():
    assert cookie_jar.base_domain("https://mail.google.com/inbox") == "google.com"


def test_base_domain_plain():
    assert cookie_jar.base_domain("https://example.com/path?q=1") == "example.com"


# ── harvest_cookies (mocked browser_cookie3) ─────────────────────────────────

def test_harvest_cookies_returns_deduplicated(monkeypatch):
    """harvest_cookies merges results from multiple browsers and deduplicates."""
    from unittest.mock import MagicMock

    # Build two fake cookie objects that look like http.cookiejar.Cookie
    def _make_cookie(name, value, domain):
        c = MagicMock()
        c.name = name
        c.value = value
        c.domain = domain
        c.path = "/"
        c.secure = False
        c._rest = {}
        return c

    fake_chrome_jar = [_make_cookie("session", "abc123", ".example.com")]
    fake_firefox_jar = [
        _make_cookie("session", "abc123", ".example.com"),  # duplicate — should be dropped
        _make_cookie("pref", "dark", ".example.com"),
    ]

    fake_bc3 = MagicMock()
    fake_bc3.chrome.return_value = fake_chrome_jar
    fake_bc3.firefox.return_value = fake_firefox_jar
    fake_bc3.edge.return_value = []
    fake_bc3.brave.return_value = []
    fake_bc3.chromium.return_value = []

    monkeypatch.setitem(__import__("sys").modules, "browser_cookie3", fake_bc3)

    cookies = cookie_jar.harvest_cookies("example.com")
    names = [c["name"] for c in cookies]
    assert "session" in names
    assert "pref" in names
    assert names.count("session") == 1, "duplicate session cookie should be dropped"


# ── Full navigate → login detected → cookies injected → bypass ───────────────

@pytest.mark.asyncio
async def test_navigate_injects_cookies_on_login_page(monkeypatch):
    """
    Simulates the full bypass flow:
      - First load returns a login page (password input).
      - harvest_cookies is mocked to return a fake session cookie.
      - After inject_and_reload the route serves a normal page.
      - Asserts the page is no longer a login page.
    """
    call_count = {"n": 0}

    async with BrowserEngine(headless=True, stealth=False) as engine:
        async def route_handler(route):
            call_count["n"] += 1
            if call_count["n"] == 1:
                # First visit: login wall
                await route.fulfill(
                    content_type="text/html",
                    body='<html><body><input type="password" name="pwd"/></body></html>',
                )
            else:
                # After cookie injection: authenticated page
                await route.fulfill(
                    content_type="text/html",
                    body='<html><body><h1>Dashboard</h1></body></html>',
                )

        await engine.page.route("http://fake-login.test/", route_handler)

        monkeypatch.setattr(
            cookie_jar,
            "harvest_cookies",
            lambda domain: [
                {"name": "session_id", "value": "tok_bypass", "domain": "fake-login.test",
                 "path": "/", "secure": False}
            ],
        )

        await engine.navigate("http://fake-login.test/", bypass_login=True)

        # Page loaded twice: initial login wall + reload after injection.
        assert call_count["n"] == 2
        # After bypass the page should no longer be a login screen.
        assert not await cookie_jar.is_login_page(engine.page)


@pytest.mark.asyncio
async def test_navigate_skips_injection_on_normal_page(monkeypatch):
    """harvest_cookies must NOT be called when the page is not a login page."""
    harvested = {"called": False}

    async with BrowserEngine(headless=True, stealth=False) as engine:
        await engine.page.route(
            "http://fake-normal.test/",
            lambda route: route.fulfill(
                content_type="text/html",
                body='<html><body><h1>Home</h1></body></html>',
            ),
        )

        def _spy(domain):
            harvested["called"] = True
            return []

        monkeypatch.setattr(cookie_jar, "harvest_cookies", _spy)
        await engine.navigate("http://fake-normal.test/", bypass_login=True)

        assert not harvested["called"], "harvest_cookies should not run on a non-login page"
