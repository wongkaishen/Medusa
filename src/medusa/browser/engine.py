"""Playwright browser engine with optional stealth patching."""
from __future__ import annotations

import logging
import os
from typing import Any

from playwright.async_api import async_playwright, Browser, Page

log = logging.getLogger(__name__)

# JS that collects visible interactive elements into a compact list.
_DOM_SNAPSHOT_JS = """() => {
    const els = [...document.querySelectorAll(
        'input:not([type=hidden]), textarea, button, select'
    )].filter(el => {
        if (el.offsetParent === null) return false;
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
    }).slice(0, 60);

    return els.map((el, i) => {
        const a = {};
        ['id','name','type','aria-label','placeholder','value','role'].forEach(k => {
            const v = el.getAttribute(k);
            if (v) a[k] = v.slice(0, 80);
        });
        return {
            idx: i + 1,
            tag: el.tagName.toLowerCase(),
            attrs: a,
            text: (el.textContent || '').trim().slice(0, 60),
        };
    });
}"""


class BrowserEngine:
    """Async context manager wrapping a Playwright Chromium browser.

    navigate() runs three auto-recovery steps in order:
      1. Login bypass  — injects harvested browser cookies when a login wall is detected.
      2. CAPTCHA solve — calls CapSolver API (CAPSOLVER_API_KEY) up to 3 times.
         Raises CaptchaManualRequired if all attempts fail; callers should catch
         this and surface captcha_manual.CaptchaManualScreen to the user.
    """

    def __init__(self, *, headless: bool = True, stealth: bool = True):
        self.headless = headless
        self.stealth = stealth
        self._playwright = None
        self._browser: Browser | None = None
        self.page: Page | None = None

    async def __aenter__(self) -> "BrowserEngine":
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(headless=self.headless)
        self.page = await self._browser.new_page()
        if self.stealth:
            from playwright_stealth import Stealth
            await Stealth().apply_stealth_async(self.page)
        return self

    async def __aexit__(self, *_: Any) -> None:
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()

    async def navigate(
        self,
        url: str,
        *,
        timeout: int = 30_000,
        bypass_login: bool = True,
        solve_captcha: bool = True,
    ) -> None:
        """Navigate to *url* with optional login bypass and CAPTCHA auto-solving.

        Args:
            bypass_login:  Harvest the user's browser cookies and inject them when
                           a login page is detected (requires browser-cookie3).
            solve_captcha: Call CapSolver API to solve any CAPTCHA widget present.
                           Reads CAPSOLVER_API_KEY from the environment.
                           Raises CaptchaManualRequired after 3 failed attempts.
        """
        await self.page.goto(url, wait_until="domcontentloaded", timeout=timeout)

        # Step 1 — login bypass via harvested browser cookies
        if bypass_login:
            from medusa.browser.cookie_jar import (
                base_domain, harvest_cookies, inject_and_reload, is_login_page,
            )
            if await is_login_page(self.page):
                domain = base_domain(url)
                log.info("Login page detected on %s — harvesting cookies for %s", url, domain)
                cookies = harvest_cookies(domain)
                if cookies:
                    await inject_and_reload(self.page, cookies)
                else:
                    log.warning("No cookies harvested for %s; login page remains", domain)

        # Step 2 — CAPTCHA auto-solve
        if solve_captcha:
            api_key = os.getenv("CAPSOLVER_API_KEY", "").strip()
            if api_key:
                from medusa.browser.captcha import solve
                # CaptchaManualRequired propagates to the caller when all retries
                # are exhausted — surface captcha_manual.CaptchaManualScreen there.
                await solve(self.page, api_key)
            else:
                log.debug("CAPSOLVER_API_KEY not set; skipping CAPTCHA auto-solve")

    async def dom_snapshot(self) -> str:
        """Return a compact numbered list of visible interactive elements."""
        elements: list[dict] = await self.page.evaluate(_DOM_SNAPSHOT_JS)
        lines: list[str] = []
        for el in elements:
            attr_parts = [f'{k}="{v}"' for k, v in el["attrs"].items()]
            if el["text"] and el["text"] not in (el["attrs"].get("value", ""),):
                attr_parts.append(f'text="{el["text"]}"')
            body = ", ".join(attr_parts) if attr_parts else "(no attributes)"
            lines.append(f"[{el['idx']}] {el['tag']}: {body}")
        return "\n".join(lines)

    async def click_selector(self, selector: str, *, timeout: int = 10_000) -> None:
        await self.page.wait_for_selector(selector, timeout=timeout)
        await self.page.click(selector)

    async def fill_selector(self, selector: str, text: str, *, timeout: int = 10_000) -> None:
        await self.page.wait_for_selector(selector, timeout=timeout)
        await self.page.fill(selector, text)

    async def press_key(self, key: str) -> None:
        await self.page.keyboard.press(key)

    async def title(self) -> str:
        return await self.page.title()
